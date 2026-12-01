#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Spark Agent IDE — genSparkAI.py tabanlı, Antigravity tarzı yerel web arayüzü
Kullanım:  python antigravity_ui.py [--dir PROJE_KLASORU] [--port 8765] [--browser]
(genSparkAI.py ile aynı klasörde olmalı. Varsayılan çalışma klasörü: komutu çalıştırdığın klasör)
"""
import argparse, base64, difflib, json, locale, os, re, secrets, shutil, signal, subprocess, sys
import threading, time, uuid, webbrowser
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import parse_qs, urlparse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import genSparkAI as gs

# ==============================================================================
#  AYARLAR
# ==============================================================================
WORKSPACE = os.path.realpath(os.getcwd())
TOKEN = secrets.token_urlsafe(18)
RATE_PER_MIN = 5          # Genspark ücretsiz hesap sınırı 6/dk -> güvenli pay
MAX_STEPS = 60            # tek görevde en fazla model turu
MAX_ACTIONS = 8           # tek yanıttaki en fazla araç çağrısı
KEEP_RECENT_MSGS = 10     # son 5 turu (10 mesaj) dokunulmadan koru
SOFT_PRUNE_CHARS = 55000  # Tier 1: deterministik eski araç çıktısı budama eşiği
HARD_COMPACT_CHARS = 110000  # Tier 2: LLM özetleme + sıkıştırma karakter eşiği
HARD_COMPACT_MSGS = 56    # Tier 2: LLM özetleme + sıkıştırma mesaj eşiği

HIDDEN_FILES = {"genspark_hesaplar.txt", "captcha_challenge.jpg"}
PROTECTED_FILES = {"genSparkAI.py", "antigravity_agent.py", "antigravity_ui.py", "genspark_hesaplar.txt"}
IGNORE_DIRS = {".git", "__pycache__", "node_modules", ".venv", "venv", ".idea", ".vscode",
               "dist", "build", ".next", ".mypy_cache", ".pytest_cache"}
DANGEROUS = re.compile(r"(rm\s+-rf|rmdir\s+/s|del\s+/[sfq]|format\s+[a-z]:|shutdown|mkfs|reg\s+delete|"
                       r"Remove-Item.*-Recurse|git\s+push|git\s+reset\s+--hard|pip\s+uninstall)", re.I)


class Stopped(Exception):
    pass


# ==============================================================================
#  OLAY YOLU (SSE) VE DURUM
# ==============================================================================
class EventBus:
    def __init__(self):
        self.events: List[dict] = []
        self.cond = threading.Condition()

    def emit(self, type_: str, **data):
        with self.cond:
            ev = {"seq": len(self.events) + 1, "type": type_, "ts": time.time(), **data}
            self.events.append(ev)
            self.cond.notify_all()

    def wait(self, after: int, timeout: float = 15.0) -> List[dict]:
        with self.cond:
            if len(self.events) <= after:
                self.cond.wait(timeout)
            return self.events[after:]


BUS = EventBus()
emit = BUS.emit


class AgentState:
    def __init__(self):
        self.session = None
        self.email = ""
        self.balance: Optional[int] = None
        self.model = gs.find_model(gs.DEFAULT_MODEL_ID) or gs.FRONTEND_MODELS[0]
        self.history: List[Dict[str, str]] = []
        self.running = False
        self.stop = False
        self.auto_approve = False
        self.connecting = False
        self.exhausted = set()
        self.approvals: Dict[str, dict] = {}
        self.changes: Dict[str, dict] = {}
        self.req_times: Dict[str, List[float]] = {}
        self.plan: Optional[dict] = None
        self.notes: List[str] = []
        self.proc = None
        self.sess_lock = threading.Lock()


S = AgentState()
GRAVITY_STATE_FILE = os.path.join(WORKSPACE, "gravity_state.json")


def load_gravity_state() -> dict:
    if os.path.exists(GRAVITY_STATE_FILE):
        try:
            with open(GRAVITY_STATE_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return {"active_account": {}, "ui_settings": {}, "active_session_id": "", "sessions": []}


def save_gravity_state(data: dict):
    try:
        with open(GRAVITY_STATE_FILE, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
    except Exception:
        pass


def set_status(state: str, text: str = ""):
    emit("status", state=state, text=text)


# ==============================================================================
#  YOL GÜVENLİĞİ / DOSYA YARDIMCILARI
# ==============================================================================
def safe_path(p: str) -> str:
    p = (p or ".").strip().strip("\"'")
    target = os.path.realpath(os.path.join(WORKSPACE, p))
    a, b = os.path.normcase(target), os.path.normcase(WORKSPACE)
    if not (a == b or a.startswith(b + os.sep)):
        raise PermissionError(f"Güvenlik engeli: '{p}' çalışma klasörü dışında.")
    return target


def rel(target: str) -> str:
    return os.path.relpath(target, WORKSPACE).replace("\\", "/")


def is_hidden(target: str) -> bool:
    return os.path.basename(target) in HIDDEN_FILES


def read_text(target: str) -> Tuple[str, bool, bytes]:
    raw = open(target, "rb").read()
    text = raw.decode("utf-8", errors="replace")
    crlf = "\r\n" in text
    return text.replace("\r\n", "\n"), crlf, raw


def write_text(target: str, text: str, crlf: bool = False):
    os.makedirs(os.path.dirname(target), exist_ok=True)
    data = (text.replace("\n", "\r\n") if crlf else text).encode("utf-8")
    with open(target, "wb") as f:
        f.write(data)


def trunc(s: str, n: int) -> str:
    return s if len(s) <= n else s[:n] + f"\n... [{len(s) - n} karakter kısaltıldı]"


def make_diff(old: Optional[str], new: str, ctx: int = 3, limit: int = 1500) -> Dict[str, Any]:
    a = old.splitlines() if old else []
    b = new.splitlines() if new else []
    sm = difflib.SequenceMatcher(None, a, b, autojunk=False)
    added = removed = 0
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag != "equal":
            removed += i2 - i1
            added += j2 - j1
    hunks, total, truncated = [], 0, False
    for group in sm.get_grouped_opcodes(ctx):
        lines = []
        for tag, i1, i2, j1, j2 in group:
            if tag == "equal":
                for k in range(i2 - i1):
                    lines.append([" ", i1 + k + 1, j1 + k + 1, a[i1 + k]])
            else:
                for k in range(i1, i2):
                    lines.append(["-", k + 1, None, a[k]])
                for k in range(j1, j2):
                    lines.append(["+", None, k + 1, b[k]])
        if total + len(lines) > limit:
            lines = lines[: max(0, limit - total)]
            truncated = True
        total += len(lines)
        hunks.append({"o": group[0][1] + 1, "n": group[0][3] + 1, "lines": lines})
        if truncated:
            break
    return {"added": added, "removed": removed, "is_new": old is None, "hunks": hunks, "truncated": truncated}


def record_change(target: str, original: Optional[bytes]):
    rp = rel(target)
    if rp not in S.changes:
        S.changes[rp] = {"original": original}


def file_diff(rp: str) -> Optional[Dict[str, Any]]:
    info = S.changes.get(rp)
    if not info:
        return None
    orig = info["original"]
    old_text = None if orig is None else orig.decode("utf-8", errors="replace").replace("\r\n", "\n")
    t = os.path.join(WORKSPACE, rp)
    cur = read_text(t)[0] if os.path.isfile(t) else ""
    d = make_diff(old_text, cur)
    d["path"] = rp
    return d


def changes_summary() -> List[dict]:
    out = []
    for rp in list(S.changes.keys()):
        d = file_diff(rp)
        if not d or (d["added"] == 0 and d["removed"] == 0 and not d["is_new"]):
            S.changes.pop(rp, None)
            continue
        out.append({"path": rp, "added": d["added"], "removed": d["removed"], "is_new": d["is_new"]})
    return out


def revert_change(rp: str):
    info = S.changes.get(rp)
    if not info:
        return
    t = safe_path(rp)
    if info["original"] is None:
        if os.path.isfile(t):
            os.remove(t)
    else:
        os.makedirs(os.path.dirname(t), exist_ok=True)
        with open(t, "wb") as f:
            f.write(info["original"])
    S.changes.pop(rp, None)
    S.notes.append(f"Kullanıcı '{rp}' dosyasındaki değişiklikleri geri aldı.")
    emit("file_changed", path=rp, reverted=True)


# ==============================================================================
#  ARAÇLAR
# ==============================================================================
def fail(msg: str) -> dict:
    return {"ok": False, "out": msg, "summary": msg[:80]}


def tool_project_tree(path: str = ".") -> dict:
    root = safe_path(path)
    if not os.path.isdir(root):
        return fail(f"Hata: '{path}' bir klasör değil.")
    lines, count = [], [0]

    def walk(d: str, depth: int):
        if count[0] >= 300:
            return
        try:
            entries = sorted(os.listdir(d), key=lambda e: (not os.path.isdir(os.path.join(d, e)), e.lower()))
        except OSError:
            return
        for e in entries:
            if count[0] >= 300:
                return
            full = os.path.join(d, e)
            if os.path.isdir(full):
                if e in IGNORE_DIRS:
                    continue
                lines.append("  " * depth + e + "/")
                count[0] += 1
                if depth < 6:
                    walk(full, depth + 1)
            else:
                if e in HIDDEN_FILES or e.endswith((".pyc", ".pyo")):
                    continue
                lines.append("  " * depth + f"{e} ({os.path.getsize(full)} B)")
                count[0] += 1

    walk(root, 0)
    if count[0] >= 300:
        lines.append("... (300+ öğe; alt klasörü hedefleyerek tekrar dene)")
    return {"ok": True, "out": "\n".join(lines) or "(klasör boş)", "summary": f"{count[0]} öğe"}


def tool_read_file(path: str, start_line: int = 1, end_line: int = 400) -> dict:
    t = safe_path(path)
    if is_hidden(t) or not os.path.isfile(t):
        return fail(f"Hata: '{path}' dosyası bulunamadı.")
    text, _, raw = read_text(t)
    if b"\0" in raw[:8000]:
        return fail(f"Hata: '{path}' ikili (binary) dosya.")
    lines = text.split("\n")
    total = len(lines)
    start = max(1, int(start_line))
    end = min(total, int(end_line))
    if start > total:
        return fail(f"Dosya toplam {total} satır; başlangıç ({start}) aşıyor.")
    body, size = [], 0
    for i in range(start, end + 1):
        ln = f"{i}: {lines[i - 1]}"
        size += len(ln) + 1
        if size > 24000:
            end = i - 1
            break
        body.append(ln)
    head = f"--- {path} (satır {start}-{end} / toplam {total}) ---"
    tailmsg = f"\n[Devamı için start_line={end + 1} kullan]" if end < total else ""
    return {"ok": True, "out": head + "\n" + "\n".join(body) + tailmsg, "summary": f"{start}–{end} / {total} satır"}


def tool_search_files(query: str, path: str = ".") -> dict:
    root = safe_path(path)
    q = str(query).lower()
    results = []
    files_iter = []
    if os.path.isfile(root):
        files_iter = [(os.path.dirname(root), [], [os.path.basename(root)])]
    else:
        files_iter = os.walk(root)
    for r, dirs, files in files_iter:
        dirs[:] = [d for d in dirs if d not in IGNORE_DIRS]
        for fn in files:
            if fn in HIDDEN_FILES:
                continue
            fp = os.path.join(r, fn)
            try:
                if os.path.getsize(fp) > 2_000_000:
                    continue
                with open(fp, "r", encoding="utf-8", errors="ignore") as f:
                    for idx, line in enumerate(f, 1):
                        if q in line.lower():
                            results.append(f"{rel(fp)}:{idx}: {line.strip()[:140]}")
                            if len(results) >= 40:
                                return {"ok": True, "out": "\n".join(results) + "\n... (40+ eşleşme)", "summary": "40+ eşleşme"}
            except Exception:
                pass
    out = "\n".join(results) if results else f"'{query}' için eşleşme yok."
    return {"ok": True, "out": out, "summary": f"{len(results)} eşleşme"}


def tool_write_file(path: str, content: str) -> dict:
    t = safe_path(path)
    if os.path.basename(t) in PROTECTED_FILES:
        return fail(f"Güvenlik engeli: '{path}' sistem dosyası, yazılamaz.")
    if os.path.isdir(t):
        return fail(f"Hata: '{path}' bir klasör.")
    content = str(content).replace("\r\n", "\n")
    old_text, crlf, raw = (None, False, None)
    if os.path.isfile(t):
        old_text, crlf, raw = read_text(t)
    record_change(t, raw)
    write_text(t, content, crlf)
    d = make_diff(old_text, content)
    n = len(content.splitlines())
    return {"ok": True, "out": f"Başarılı: '{path}' yazıldı ({n} satır).", "diff": d, "path": rel(t),
            "summary": f"{'yeni dosya' if old_text is None else 'güncellendi'} · {n} satır"}


def tool_replace_in_file(path: str, old_text: str, new_text: str, replace_all: bool = False) -> dict:
    t = safe_path(path)
    if os.path.basename(t) in PROTECTED_FILES:
        return fail(f"Güvenlik engeli: '{path}' sistem dosyası, değiştirilemez.")
    if not os.path.isfile(t):
        return fail(f"Hata: '{path}' bulunamadı.")
    text, crlf, raw = read_text(t)
    old_text = str(old_text).replace("\r\n", "\n")
    new_text = str(new_text).replace("\r\n", "\n")
    if not old_text:
        return fail("Hata: old_text boş olamaz.")
    cnt = text.count(old_text)
    if cnt == 0:
        first = next((l for l in old_text.splitlines() if l.strip()), "")
        hint = ""
        if first:
            for i, l in enumerate(text.split("\n"), 1):
                if first.strip() in l:
                    hint = f" İlk satır {i}. satırda var ama blok birebir uyuşmuyor (girinti/boşluk farkı olabilir); read_file ile kontrol et."
                    break
        return fail(f"Hata: old_text '{path}' içinde birebir bulunamadı.{hint}")
    if cnt > 1 and not replace_all:
        return fail(f"Hata: old_text {cnt} kez geçiyor. Daha benzersiz bir blok ver veya replace_all=true kullan.")
    record_change(t, raw)
    new_content = text.replace(old_text, new_text) if replace_all else text.replace(old_text, new_text, 1)
    write_text(t, new_content, crlf)
    d = make_diff(text, new_content)
    return {"ok": True, "out": f"Başarılı: '{path}' güncellendi (+{d['added']} −{d['removed']}).", "diff": d,
            "path": rel(t), "summary": f"+{d['added']} −{d['removed']}"}


def kill_tree(p):
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(p.pid)], capture_output=True)
        else:
            os.killpg(os.getpgid(p.pid), signal.SIGKILL)
    except Exception:
        try:
            p.kill()
        except Exception:
            pass


def decode_out(raw: bytes) -> str:
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode(locale.getpreferredencoding(False), "replace")


def tool_run_command(command: str, timeout: int = 60) -> dict:
    command = str(command).strip()
    if not command:
        return fail("Hata: komut boş.")
    timeout = max(5, min(int(timeout), 300))
    danger = bool(DANGEROUS.search(command))
    if not S.auto_approve:
        aid = uuid.uuid4().hex[:8]
        ev = threading.Event()
        S.approvals[aid] = {"event": ev, "ok": False, "danger": danger}
        emit("approval", id=aid, command=command, danger=danger)
        set_status("waiting", "Komut onayı bekleniyor…")
        while not ev.wait(0.4):
            if S.stop:
                S.approvals.pop(aid, None)
                emit("approval_done", id=aid, ok=False)
                raise Stopped()
        if not S.approvals.pop(aid, {"ok": False})["ok"]:
            return {"ok": False, "out": "Kullanıcı komutu reddetti.", "summary": "reddedildi"}
    emit("term_start", command=command)
    set_status("tool", f"Komut çalışıyor: {command[:60]}")
    env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUNBUFFERED="1")
    kw = {} if os.name == "nt" else {"start_new_session": True}
    p = subprocess.Popen(command, shell=True, cwd=WORKSPACE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                         stdin=subprocess.DEVNULL, env=env, **kw)
    S.proc = p
    buf: List[str] = []

    def reader():
        for raw in iter(p.stdout.readline, b""):
            buf.append(decode_out(raw))

    th = threading.Thread(target=reader, daemon=True)
    th.start()
    all_out, start, timed_out = [], time.time(), False

    def flush():
        items = buf[:]
        del buf[:len(items)]
        if items:
            txt = "".join(items)
            all_out.append(txt)
            emit("term", text=txt)

    while True:
        time.sleep(0.25)
        flush()
        if p.poll() is not None and not th.is_alive():
            break
        if S.stop:
            kill_tree(p)
            break
        if time.time() - start > timeout:
            timed_out = True
            kill_tree(p)
            break
    th.join(1.5)
    flush()
    try:
        code = p.wait(3)
    except Exception:
        code = None
    S.proc = None
    emit("term_end", code=code, timed_out=timed_out)
    if S.stop:
        raise Stopped()
    out = "".join(all_out)
    head = f"Zaman aşımı ({timeout}s), işlem sonlandırıldı." if timed_out else f"Çıkış kodu: {code}"
    if timed_out:
        head += " (Sunucu gibi sürekli çalışan komutlar zaman aşımında kapatılır.)"
    return {"ok": (code == 0 and not timed_out), "out": head + "\n" + out[-4000:],
            "summary": "zaman aşımı" if timed_out else f"çıkış kodu {code}"}


def tool_plan(steps: List[str], done: int = 0) -> dict:
    steps = [str(s) for s in (steps or [])][:20]
    try:
        done = int(done)
    except Exception:
        done = 0
    prev = S.plan or {"steps": [], "done": 0}
    same = 0
    for a, b in zip(prev["steps"][:prev["done"]], steps):
        if a != b:
            break
        same += 1
    done = max(0, min(max(done, same), len(steps)))
    S.plan = {"steps": steps, "done": done}
    emit("plan", steps=steps, done=done)
    return {"ok": True, "out": "Görev listesi güncellendi.", "summary": f"{done}/{len(steps)}"}


def finish_plan():
    p = S.plan
    if p and p.get("steps") and p.get("done", 0) < len(p["steps"]):
        S.plan = {"steps": p["steps"], "done": len(p["steps"])}
        emit("plan", steps=p["steps"], done=len(p["steps"]))


TOOLS = {
    "project_tree": tool_project_tree, "read_file": tool_read_file, "search_files": tool_search_files,
    "write_file": tool_write_file, "replace_in_file": tool_replace_in_file,
    "run_command": tool_run_command, "plan": tool_plan,
}


def execute_tool(call: dict) -> dict:
    name = call.get("tool")
    args = call.get("args") or {}
    fn = TOOLS.get(name)
    if not fn:
        return fail(f"Bilinmeyen araç: {name}")
    if not isinstance(args, dict):
        return fail("Hata: args bir JSON nesnesi olmalı.")
    try:
        return fn(**args)
    except Stopped:
        raise
    except TypeError as e:
        return fail(f"Geçersiz argüman: {e}")
    except PermissionError as e:
        return fail(str(e))
    except Exception as e:
        return fail(f"Hata: {e}")


def display_args(args: Any) -> Any:
    if not isinstance(args, dict):
        return {}
    out = {}
    for k, v in args.items():
        out[k] = f"<{len(v)} karakter>" if isinstance(v, str) and len(v) > 200 else v
    return out


# ==============================================================================
#  SİSTEM TALİMATI / AYRIŞTIRMA / GEÇMİŞ YÖNETİMİ
# ==============================================================================
SYSTEM_TMPL = """Sen otonom bir yazılım geliştirme ajanısın (Antigravity tarzı). Çalışma klasörü: __WS__
Sadece bu klasörde çalışırsın. Kullanıcıya "hangi dosya/satır" diye sorma; kendin keşfet.
Sıfırdan proje de kurabilirsin, klasördeki mevcut projeyi de düzenleyebilirsin.

ARAÇ FORMATI (yanıtına şu blokları yaz; içeride tek bir geçerli JSON nesnesi olsun):
[ACTION]
{"tool": "araç_adı", "args": {...}}
[/ACTION]

Araçlar:
- project_tree {"path": "."}
- read_file {"path": "a.py", "start_line": 1, "end_line": 400}
- search_files {"query": "metin", "path": "."}
- write_file {"path": "klasor/yeni.py", "content": "..."}  (yeni dosya / tam yeniden yazma)
- replace_in_file {"path": "a.py", "old_text": "...", "new_text": "..."}  (old_text dosyada TAM ve TEK olmalı)
- run_command {"command": "python app.py", "timeout": 60}
- plan {"steps": ["adım 1", "adım 2"], "done": 0}  (görev listesini kullanıcıya gösterir; done = biten adım sayısı)

Kurallar:
1. Birbirinden bağımsız birden çok [ACTION] bloğunu aynı yanıtta yazabilirsin (örn. 3 dosyayı birden oku, birkaç yeni dosya yaz). Bir sonucun çıktısına bağlı adımı aynı yanıtta yazma. Son [ACTION]'dan sonra hiçbir şey yazma, sonuçları bekle.
2. Sonuçlar [TOOL_RESULT]...[/TOOL_RESULT] olarak sana gelir. Sonuç UYDURMA.
3. Küçük değişiklikler için replace_in_file kullan; dosyayı gereksiz yere baştan yazma. Uzun dosyaları parça parça oku.
4. Büyük işlerde ilk yanıtta plan aracıyla kısa bir görev listesi göster, ilerledikçe done'ı güncelle.
5. {"action": ...} gibi başka JSON, boş {} veya tekrar eden metin üretme. Sadece yukarıdaki format.
6. Değişiklikten sonra mümkünse run_command ile test et.
7. Görev bitince [ACTION] YAZMADAN kullanıcıya Türkçe kısa bir özet ver.
8. genSparkAI.py, antigravity_ui.py, genspark_hesaplar.txt sistem dosyalarıdır; dokunma.
"""

ACTION_RE = re.compile(r"\[ACTION\](.*?)\[/ACTION\]", re.S)
LEAK_RE = re.compile(r'\{\s*"action"\s*:\s*"[^"]*"[^{}]*\}')
EMPTY_RE = re.compile(r"(?:\{\}){2,}")
LOOP_EMPTY = re.compile(r"(?:\{\}){6,}$")
LOOP_GEN = re.compile(r"([^\n]{6,60}?)\1{4,}$")
RATE_RE = re.compile(r"tasks too quickly|tasks per minute", re.I)


def reset_history():
    S.history = [
        {"role": "user", "content": SYSTEM_TMPL.replace("__WS__", WORKSPACE)},
        {"role": "assistant", "content": "Anlaşıldı. Çalışma klasöründe hazırım."},
    ]
    S.plan = None


COMPRESSED_RE = re.compile(r"<compressed-history>.*?</compressed-history>\s*", re.S)
_COMP_OPEN = "<compressed-history>"


def strip_compressed_history(text: str) -> str:
    """Tamamlanmış <compressed-history>...</compressed-history> bloklarını temizler."""
    return COMPRESSED_RE.sub("", text).strip()


def filter_compressed_stream(raw: str) -> Tuple[str, bool]:
    """
    Akış sırasında gelen <compressed-history>...</compressed-history> bloklarını ve
    açık/kısmi etiketleri süzer.
    Dönüş: (temiz_metin, şu_an_compressed_bloğu_içinde_mi)
    """
    cleaned = COMPRESSED_RE.sub("", raw)
    open_idx = cleaned.find(_COMP_OPEN)
    if open_idx != -1:
        return cleaned[:open_idx], True
    # Parçalı '<compressed-history>' etiketi geliyorsa kuyruğu beklet
    for k in range(min(len(_COMP_OPEN) - 1, len(cleaned)), 0, -1):
        if _COMP_OPEN.startswith(cleaned[-k:]):
            return cleaned[:-k], False
    return cleaned, False


def clean_reply(text: str) -> str:
    text = strip_compressed_history(text)
    parts = re.split(r"(\[ACTION\].*?\[/ACTION\])", text, flags=re.S)
    for i in range(0, len(parts), 2):
        parts[i] = EMPTY_RE.sub("", LEAK_RE.sub("", parts[i]))
    return "".join(parts)


def visible_text(reply: str) -> str:
    return clean_reply(reply).split("[ACTION]")[0].strip()


def parse_actions(text: str) -> Tuple[List[dict], List[str]]:
    actions, errors = [], []
    for m in ACTION_RE.finditer(text):
        raw = m.group(1).strip()
        raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw)
        try:
            obj = json.loads(raw, strict=False)
        except Exception as e:
            errors.append(f"Bir [ACTION] bloğundaki JSON geçersiz ({e}). Tek bir geçerli JSON nesnesi yaz.")
            continue
        if isinstance(obj, dict) and obj.get("tool"):
            actions.append(obj)
        else:
            errors.append('Bir [ACTION] bloğunda "tool" alanı yok.')
    if text.count("[ACTION]") > text.count("[/ACTION]"):
        errors.append("Bir [ACTION] bloğu kapanmadan kesildi. İçeriği daha küçük parçalara böl (write_file + replace_in_file).")
    return actions, errors


def detect_loop(text: str) -> bool:
    t = text[-500:]
    if LOOP_EMPTY.search(t):
        return True
    m = LOOP_GEN.search(t)
    return bool(m and len(set(m.group(1))) >= 3)


def shrink_assistant(text: str) -> str:
    def rep(m):
        try:
            obj = json.loads(m.group(1).strip(), strict=False)
            a = obj.get("args", {})
            for k, v in list(a.items()):
                if isinstance(v, str) and len(v) > 240:
                    a[k] = f"<{len(v)} karakter — geçmişte kısaltıldı>"
            return "[ACTION]" + json.dumps(obj, ensure_ascii=False) + "[/ACTION]"
        except Exception:
            return m.group(0)
    return ACTION_RE.sub(rep, text)


def _history_chars(h: List[Dict[str, str]]) -> int:
    return sum(len(m.get("content", "")) for m in h if isinstance(m.get("content"), str))


def _prune_tool_result(text: str) -> str:
    """Eski [TOOL_RESULT] mesajlarını körlemesine kesmek yerine araç tipine göre akıllıca budar."""
    if len(text) <= 1200 or not text.lstrip().startswith("[TOOL_RESULT]"):
        return text if len(text) <= 4000 else text[:2000] + "\n...[kısaltıldı]...\n" + text[-1200:]

    # read_file çıktılarını dosya başlığını koruyarak temizle (observation masking)
    def _mask_read(m):
        header = m.group(1)
        body = m.group(2)
        if len(body) <= 600:
            return m.group(0)
        return f"{header}\n[Önceki read_file çıktısı temizlendi ({len(body)} karakter) — gerekirse read_file ile tekrar oku]"

    pruned = re.sub(
        r"(--- [^\n]+ ---)\n(.*?)(?=\n\[\d+\] |\n\[/TOOL_RESULT\]|\Z)",
        _mask_read,
        text,
        flags=re.S,
    )
    if len(pruned) > 2200:
        pruned = pruned[:1100] + "\n...[eski araç çıktısı kısaltıldı]...\n" + pruned[-700:]
    return pruned


def _deterministic_summary(middle: List[Dict[str, str]]) -> str:
    """LLM özetleme başarısız olursa deterministik yapılandırılmış özet üretir."""
    user_goals, files_touched, cmds_run = [], [], []
    for m in middle:
        c = m.get("content", "")
        if not isinstance(c, str):
            continue
        if m.get("role") == "user" and not c.lstrip().startswith("[TOOL_RESULT]"):
            user_goals.append(c.strip()[:300])
        elif m.get("role") == "assistant":
            for act_m in ACTION_RE.finditer(c):
                try:
                    obj = json.loads(act_m.group(1).strip(), strict=False)
                    t = obj.get("tool", "")
                    a = obj.get("args", {}) if isinstance(obj.get("args"), dict) else {}
                    if t in ("write_file", "replace_in_file", "read_file") and a.get("path"):
                        entry = f"{t}: {a['path']}"
                        if entry not in files_touched:
                            files_touched.append(entry)
                    elif t == "run_command" and a.get("command"):
                        cmds_run.append(a["command"][:120])
                except Exception:
                    pass
    parts = ["<context-summary>"]
    if user_goals:
        parts.append("Kullanıcı İstekleri:\n- " + "\n- ".join(user_goals[-5:]))
    if files_touched:
        parts.append("İşlenen Dosyalar:\n- " + "\n- ".join(files_touched[-25:]))
    if cmds_run:
        parts.append("Çalıştırılan Komutlar:\n- " + "\n- ".join(cmds_run[-10:]))
    if S.plan:
        steps = S.plan.get("steps", [])
        done = S.plan.get("done", 0)
        parts.append(f"Mevcut Plan ({done}/{len(steps)} tamamlandı):\n- " + "\n- ".join(steps))
    parts.append("</context-summary>")
    return "\n\n".join(parts)


def _llm_summarize_turns(middle: List[Dict[str, str]]) -> str:
    """Orta geçmişi LLM ile yoğun, yüksek sadakatli bir bağlam özetine sıkıştırır."""
    transcript_parts = []
    for m in middle:
        role = m.get("role", "user").upper()
        c = m.get("content", "")
        if not isinstance(c, str):
            continue
        if role == "ASSISTANT":
            c = shrink_assistant(c)
        else:
            c = _prune_tool_result(c)
        transcript_parts.append(f"[{role}]\n{c[:2500]}")
    transcript = "\n\n".join(transcript_parts)
    if len(transcript) > 60000:
        transcript = transcript[:25000] + "\n...[aradaki turlar kısaltıldı]...\n" + transcript[-30000:]

    plan_info = ""
    if S.plan:
        plan_info = f"\nMevcut Görev Planı ({S.plan.get('done', 0)}/{len(S.plan.get('steps', []))}): {S.plan.get('steps', [])}\n"

    prompt = (
        "Aşağıdaki kodlama ajanı konuşma geçmişini, ajanın kaldığı yerden hiçbir önemli detayı kaybetmeden "
        "devam edebilmesi için yoğun ve yapılandırılmış bir Türkçe teknik özete sıkıştır.\n"
        "Mutlaka şunları koru:\n"
        "1. Kullanıcının ana hedefi ve kuralları\n"
        "2. Oluşturulan/düzenlenen/okunan dosya yolları ve önemli sembol/fonksiyon adları\n"
        "3. Bulunan hatalar, kök nedenler, alınan mimari kararlar ve test sonuçları\n"
        "4. Kalan adımlar ve sıradaki iş\n"
        "Sadece özeti yaz, [ACTION] bloğu yazma.\n"
        f"{plan_info}\n--- GEÇMİŞ ---\n{transcript}"
    )
    ensure_session()
    throttle()
    chunks = []
    for ch in gs.chat_with_genspark(
        S.session,
        user_prompt=prompt,
        history=[],
        model_id=S.model["id"],
        enable_search=False,
    ):
        if S.stop:
            raise Stopped()
        chunks.append(ch)
    summary = strip_compressed_history("".join(chunks)).strip()
    if len(summary) < 80:
        raise RuntimeError("Özet çok kısa")
    return f"<context-summary>\n{summary}\n</context-summary>"


def compact_history(force: bool = False):
    """
    Antigravity / Claude Code tarzı kademeli bağlam yönetimi:
    - Tier 0: Son KEEP_RECENT_MSGS (10) mesajı dokunulmadan korur.
    - Tier 1 (>SOFT_PRUNE_CHARS): Eski araç çıktılarını (read_file vb.) akıllıca maskeler/budar.
    - Tier 2 (>HARD_COMPACT_CHARS veya >HARD_COMPACT_MSGS veya force): Orta turları LLM ile özetleyip sıkıştırır.
    """
    h = S.history
    n = len(h)
    if n <= 2 + KEEP_RECENT_MSGS:
        return

    cutoff = n - KEEP_RECENT_MSGS
    total_chars = _history_chars(h)

    # Tier 1: Deterministik eski araç çıktısı budama
    if force or total_chars > SOFT_PRUNE_CHARS:
        for i in range(2, cutoff):
            c = h[i].get("content")
            if not isinstance(c, str):
                continue
            if h[i].get("role") == "assistant":
                h[i]["content"] = shrink_assistant(c)
            else:
                h[i]["content"] = _prune_tool_result(c)
        total_chars = _history_chars(h)

    # Tier 2: LLM destekli bağlam özetleme (kompaksiyon)
    if force or total_chars > HARD_COMPACT_CHARS or n > HARD_COMPACT_MSGS:
        middle = h[2:cutoff]
        if len(middle) < 4:
            return
        before_chars = total_chars
        emit("notice", level="info", text=f"Bağlam sıkıştırılıyor ({len(middle)} eski mesaj özetleniyor)…")
        try:
            summary = _llm_summarize_turns(middle)
        except Stopped:
            raise
        except Exception as e:
            emit("notice", level="warn", text=f"LLM özetleme atlandı ({e}), yapılandırılmış özet kullanılıyor.")
            summary = _deterministic_summary(middle)

        compacted_pair = [
            {"role": "user", "content": f"[ÖNCEKİ KONUŞMA ÖZETİ — Otomatik Bağlam Sıkıştırma]\n{summary}"},
            {"role": "assistant", "content": "Önceki adımların özeti ve mevcut durum alındı. Kaldığımız yerden devam ediyorum."},
        ]
        S.history = h[:2] + compacted_pair + h[cutoff:]
        after_chars = _history_chars(S.history)
        emit("notice", level="info", text=f"Bağlam sıkıştırıldı: {n} -> {len(S.history)} mesaj ({before_chars // 1000}K -> {after_chars // 1000}K karakter).")


# ==============================================================================
#  OTURUM / HESAP YÖNETİMİ
# ==============================================================================
def next_valid_session(extra_skip=()):
    seen = set()
    st = load_gravity_state()
    last_email = (st.get("active_account") or {}).get("email", "")
    candidates = []
    for acc_file in (gs.ACCOUNTS_FILE, gs.FLASK_ACCOUNTS_FILE):
        if not os.path.exists(acc_file):
            continue
        try:
            with open(acc_file, "r", encoding="utf-8") as f:
                lines = [l.strip() for l in f if l.strip() and ":" in l]
        except Exception as e:
            emit("notice", level="warn", text=f"Hesap dosyası okunamadı: {e}")
            continue
        for line in lines:
            email, pwd = [x.strip() for x in line.split(":", 1)]
            if email not in seen:
                seen.add(email)
                candidates.append((email, pwd))
    if last_email:
        idx = next((i for i, c in enumerate(candidates) if c[0] == last_email), None)
        if idx is not None:
            candidates = candidates[idx:]
    candidates = [c for c in candidates if c[0] not in S.exhausted and c[0] not in extra_skip]
    for email, pwd in candidates:
        emit("notice", level="info", text=f"Hesap deneniyor: {email}")
        res = gs.login_existing_account(email, pwd)
        if not res:
            emit("notice", level="warn", text=f"{email} girişi başarısız, atlanıyor.")
            S.exhausted.add(email)
            continue
        sess, bal = res
        if bal > 0:
            return sess, email, bal
        emit("notice", level="warn", text=f"{email} kredisi bitmiş, atlanıyor.")
        S.exhausted.add(email)
    emit("notice", level="info", text="Kayıtlı aktif hesap kalmadı → yeni hesap açılıyor (1-2 dk sürebilir, ayrıntılar terminalde)…")
    res = gs.create_and_login_genspark_account(password=gs.DEFAULT_PASSWORD)
    if not res or len(res) < 3 or not res[0] or not res[1]:
        raise RuntimeError("Yeni hesap oluşturulamadı veya giriş yapılamadı.")
    try:
        save_account_if_missing(res[1], gs.DEFAULT_PASSWORD)
    except Exception as e:
        emit("notice", level="warn", text=f"Yeni hesap listeye eklenemedi: {e}")
    S.exhausted.discard(res[1])
    return res


def save_account_if_missing(email, pwd):
    path = gs.ACCOUNTS_FILE
    raw = ""
    if os.path.exists(path):
        with open(path, "r", encoding="utf-8") as f:
            raw = f.read()
        known = [l.split(":", 1)[0].strip() for l in raw.splitlines() if ":" in l]
        if email in known:
            return
    prefix = "\n" if raw and not raw.endswith("\n") else ""
    with open(path, "a", encoding="utf-8") as f:
        f.write(prefix + f"{email}:{pwd}\n")
    emit("notice", level="info", text=f"Yeni hesap listenin sonuna eklendi: {email}")


def apply_session(sess, email, bal):
    S.session, S.email, S.balance = sess, email, bal
    st = load_gravity_state()
    st["active_account"] = {"email": email, "balance": bal, "last_login_at": time.strftime("%Y-%m-%dT%H:%M:%S")}
    save_gravity_state(st)
    emit("account", email=email, balance=bal)
    emit("notice", level="ok", text=f"Aktif hesap: {email} ({bal} kredi)")


def ensure_session():
    if S.session:
        return
    with S.sess_lock:
        if S.session:
            return
        S.connecting = True
        set_status("connecting", "Hesap hazırlanıyor…")
        try:
            apply_session(*next_valid_session())
        finally:
            S.connecting = False
            set_status("idle", "Hazır" if S.session else "Hesap yok")


def failover(reason: str):
    emit("notice", level="warn", text=f"{S.email}: {reason}. Sıradaki hesaba geçiliyor (sohbet geçmişi korunuyor)…")
    S.exhausted.add(S.email)
    set_status("switching", "Hesap değiştiriliyor…")
    with S.sess_lock:
        apply_session(*next_valid_session())


def refresh_balance():
    try:
        b = gs.get_account_balance(S.session)
    except Exception:
        b = None
    if b is not None:
        S.balance = b
        emit("account", email=S.email, balance=b)
        if b <= 10:
            emit("notice", level="warn", text=f"Kalan kredi düşük: {b}")


def wait_seconds(sec: float, text: str):
    until = time.time() + sec
    emit("wait", until=until, text=text)
    set_status("waiting", text)
    try:
        while time.time() < until:
            if S.stop:
                raise Stopped()
            time.sleep(0.4)
    finally:
        emit("wait_end")


def throttle():
    while True:
        now = time.time()
        ts = [t for t in S.req_times.get(S.email, []) if now - t < 60]
        S.req_times[S.email] = ts
        if len(ts) < RATE_PER_MIN:
            ts.append(now)
            return
        wait_seconds(max(1.0, 60 - (now - ts[0]) + 1), "Hız sınırı (6 görev/dk) — bekleniyor")


# ==============================================================================
#  MODEL AKIŞI
# ==============================================================================
def make_attachments(raw_files: List[dict]) -> List[dict]:
    prepared = []
    upload_dir = Path(__file__).resolve().parent / ".agent_uploads"
    upload_dir.mkdir(exist_ok=True)
    for i, item in enumerate(raw_files or [], 1):
        data_url = str(item.get("data") or item.get("url") or "")
        if "," not in data_url or not data_url.startswith("data:"):
            continue
        header, encoded = data_url.split(",", 1)
        try:
            content = base64.b64decode(encoded, validate=False)
        except Exception as e:
            raise ValueError(f"Ek dosyası okunamadı: {e}")
        if len(content) > 15 * 1024 * 1024:
            raise ValueError("Ek dosyaları 15 MB'dan küçük olmalı")
        name = os.path.basename(str(item.get("name") or f"ek_{i}")) or f"ek_{i}"
        path = upload_dir / f"{uuid.uuid4().hex}_{name}"
        path.write_bytes(content)
        try:
            prepared.append(gs.prepare_attachment(S.session, str(path), chip_id=i))
        finally:
            try:
                path.unlink()
            except OSError:
                pass
    return prepared


def stream_once(prompt: str, raw_files: Optional[List[dict]] = None) -> Tuple[str, bool]:
    raw_reply, reply, shown, pending, comp_notified, next_prog, looped = "", "", 0, False, False, 1500, False
    attachments = make_attachments(raw_files or [])
    gen = gs.chat_with_genspark(S.session, user_prompt=prompt, history=S.history,
                                model_id=S.model["id"], enable_search=True,
                                attachments=attachments)
    try:
        for chunk in gen:
            if S.stop:
                raise Stopped()
            raw_reply += chunk
            reply, in_compressed = filter_compressed_stream(raw_reply)
            if in_compressed:
                if not comp_notified:
                    comp_notified = True
                    set_status("thinking", f"{S.model['name']} bağlamı işliyor…")
                continue
            elif comp_notified:
                comp_notified = False
                set_status("thinking", f"{S.model['name']} düşünüyor…")

            idx = reply.find("[ACTION]")
            if idx == -1:
                limit = len(reply)
                for k in range(min(8, len(reply)), 0, -1):
                    if "[ACTION]".startswith(reply[-k:]):
                        limit = len(reply) - k
                        break
            else:
                limit = idx
                if not pending:
                    pending = True
                    emit("tool_pending")
                if len(reply) > next_prog:
                    emit("tool_progress", chars=len(reply) - idx)
                    next_prog = len(reply) + 1500
            if limit > shown:
                emit("delta", text=reply[shown:limit])
                shown = limit
            last = reply.rfind("[/ACTION]")
            if last != -1:
                tail = reply[last + 9:].strip()
                if tail and not tail.startswith("[ACTION]") and not "[ACTION]".startswith(tail):
                    reply = reply[:last + 9]
                    break
            if len(reply) > 60 and detect_loop(reply):
                looped = True
                break
    finally:
        try:
            gen.close()
        except Exception:
            pass
    reply = strip_compressed_history(reply)
    return reply, looped


def ask_model(prompt: str, raw_files: Optional[List[dict]] = None) -> str:
    cur, loop_retries, net_retries, empty_retries = prompt, 0, 0, 0
    while True:
        if S.stop:
            raise Stopped()
        ensure_session()
        throttle()
        set_status("thinking", f"{S.model['name']} düşünüyor…")
        emit("assistant_start")
        try:
            reply, looped = stream_once(cur, raw_files)
        except gs.CreditExhaustedError:
            emit("assistant_reset")
            failover("kredi tükendi")
            continue
        except Stopped:
            emit("assistant_reset")
            raise
        except Exception as e:
            emit("assistant_reset")
            msg = str(e)
            net_retries += 1
            if net_retries > 3:
                raise
            if net_retries >= 2 and ("401" in msg or "403" in msg):
                failover("oturum/Cloudflare engeli")
            else:
                emit("notice", level="warn", text=f"İstek hatası: {msg[:160]} — yeniden deneniyor ({net_retries}/3)")
                time.sleep(4)
            continue

        if looped:
            emit("assistant_reset")
            loop_retries += 1
            if loop_retries > 3:
                raise RuntimeError("Model art arda tekrar döngüsüne girdi. Sağ üstten başka bir model seçip tekrar dene.")
            emit("notice", level="warn", text=f"Model bozuk/tekrarlı çıktı üretti, yeniden deneniyor ({loop_retries}/3)…")
            cur = prompt + ("\n\n(UYARI: Önceki yanıtında boş '{}' veya tekrar eden bozuk çıktı ürettin. "
                            "SADECE geçerli [ACTION]...[/ACTION] blokları veya düz Türkçe özet yaz.)")
            time.sleep(2)
            continue

        if len(reply) < 500 and RATE_RE.search(reply):
            emit("assistant_reset")
            S.req_times[S.email] = [time.time()] * RATE_PER_MIN
            wait_seconds(25, "Genspark hız sınırı uyardı — bekleniyor")
            continue

        if not reply.strip():
            emit("assistant_reset")
            empty_retries += 1
            if empty_retries > 2:
                raise RuntimeError("Model boş yanıt döndürdü.")
            emit("notice", level="warn", text="Boş yanıt geldi, yeniden deneniyor…")
            time.sleep(2)
            continue

        final = clean_reply(reply)
        emit("assistant_end", text=visible_text(reply))
        refresh_balance()
        return final


# ==============================================================================
#  AJAN DÖNGÜSÜ
# ==============================================================================
def run_tool_with_events(call: dict) -> str:
    tid = uuid.uuid4().hex[:8]
    name = call.get("tool")
    emit("tool_start", id=tid, tool=name, args=display_args(call.get("args")))
    set_status("tool", f"Araç: {name}")
    res = execute_tool(call)
    emit("tool_result", id=tid, ok=res["ok"], summary=res.get("summary", ""), output=trunc(res["out"], 2500),
         diff=res.get("diff"), path=res.get("path"))
    if res.get("diff"):
        emit("file_changed", path=res["path"])
    return trunc(res["out"], 24000)


def run_agent(user_text: str, raw_files: Optional[List[dict]] = None):
    S.running, S.stop = True, False
    emit("run_start")
    try:
        ensure_session()
        prompt = user_text
        for _ in range(MAX_STEPS):
            compact_history()
            reply = ask_model(prompt, raw_files)
            raw_files = []
            S.history.append({"role": "user", "content": prompt})
            S.history.append({"role": "assistant", "content": reply})
            actions, errors = parse_actions(reply)
            if not actions and not errors:
                finish_plan()
                break
            results = []
            for i, a in enumerate(actions[:MAX_ACTIONS], 1):
                if S.stop:
                    raise Stopped()
                results.append(f"[{i}] {a.get('tool')}\n{run_tool_with_events(a)}")
            for e in errors:
                results.append("HATA: " + e)
                emit("notice", level="warn", text=e)
            prompt = ("[TOOL_RESULT]\n" + "\n\n".join(results) +
                      "\n[/TOOL_RESULT]\nSonuçlara göre devam et; görev bittiyse [ACTION] yazmadan kısa özet ver.")
        else:
            emit("notice", level="warn", text=f"{MAX_STEPS} adım sınırına ulaşıldı. Devam etmesi için 'devam et' yaz.")
    except Stopped:
        emit("notice", level="warn", text="Kullanıcı tarafından durduruldu.")
    except Exception as e:
        emit("notice", level="error", text=f"Hata: {e}")
    finally:
        S.running = False
        set_status("idle", "Hazır")
        emit("run_end")


def boot():
    try:
        ensure_session()
    except Exception as e:
        emit("notice", level="error", text=f"Hesap hazırlanamadı: {e}  (Sağ üstten 'Hesap' ile tekrar dene)")


# ==============================================================================
#  HTTP SUNUCUSU
# ==============================================================================
class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code: int, data: bytes, ctype: str):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _json(self, obj: Any, code: int = 200):
        self._send(code, json.dumps(obj, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

    def _auth(self, qs) -> bool:
        return self.headers.get("X-Token") == TOKEN or qs.get("t", [""])[0] == TOKEN

    def do_GET(self):
        u = urlparse(self.path)
        qs = parse_qs(u.query)
        p = u.path
        try:
            if p == "/":
                self._send(200, HTML.replace("__TOKEN__", TOKEN).encode("utf-8"), "text/html; charset=utf-8")
                return
            if not self._auth(qs):
                self._json({"error": "yetkisiz"}, 403)
                return
            q = lambda k, d="": qs.get(k, [d])[0]
            if p == "/api/gravity_state":
                self._json(load_gravity_state())
            elif p == "/api/state":
                self._json({"workspace": WORKSPACE, "name": os.path.basename(WORKSPACE) or WORKSPACE,
                            "model": S.model["id"], "email": S.email, "balance": S.balance,
                            "running": S.running, "auto_approve": S.auto_approve,
                            "models": [{k: m.get(k, "") for k in ("id", "name", "provider", "multiplier")} for m in gs.FRONTEND_MODELS]})
            elif p == "/api/ls":
                d = safe_path(q("path", "."))
                items = []
                for e in sorted(os.listdir(d), key=lambda e: (not os.path.isdir(os.path.join(d, e)), e.lower())):
                    full = os.path.join(d, e)
                    isdir = os.path.isdir(full)
                    if e in HIDDEN_FILES or (isdir and e in IGNORE_DIRS) or e.endswith((".pyc", ".pyo")):
                        continue
                    items.append({"name": e, "path": rel(full), "dir": isdir})
                self._json({"items": items})
            elif p == "/api/file":
                t = safe_path(q("path"))
                if is_hidden(t) or not os.path.isfile(t):
                    self._json({"error": "dosya yok"}, 404)
                    return
                if os.path.getsize(t) > 2_000_000:
                    self._json({"binary": True, "content": "", "error": ""})
                    return
                text, crlf, raw = read_text(t)
                if b"\0" in raw[:8000]:
                    self._json({"binary": True, "content": ""})
                else:
                    self._json({"content": text, "crlf": crlf, "binary": False})
            elif p == "/api/changes":
                self._json({"items": changes_summary()})
            elif p == "/api/diff":
                d = file_diff(q("path"))
                self._json(d if d else {"error": "değişiklik yok"}, 200 if d else 404)
            elif p == "/api/events":
                self._sse(qs)
            else:
                self._json({"error": "bulunamadı"}, 404)
        except PermissionError as e:
            self._json({"error": str(e)}, 403)
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as e:
            try:
                self._json({"error": str(e)}, 500)
            except Exception:
                pass

    def _sse(self, qs):
        after = int(self.headers.get("Last-Event-ID") or qs.get("after", ["0"])[0] or 0)
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "close")
        self.end_headers()
        try:
            while True:
                evs = BUS.wait(after, 15)
                if not evs:
                    self.wfile.write(b": ping\n\n")
                    self.wfile.flush()
                    continue
                for ev in evs:
                    self.wfile.write(f"id: {ev['seq']}\ndata: {json.dumps(ev, ensure_ascii=False)}\n\n".encode("utf-8"))
                    after = ev["seq"]
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
            return

    def do_POST(self):
        u = urlparse(self.path)
        qs = parse_qs(u.query)
        if not self._auth(qs):
            self._json({"error": "yetkisiz"}, 403)
            return
        try:
            n = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(n) or b"{}")
            p = u.path
            if p == "/api/send":
                text = (body.get("text") or "").strip()
                raw_files = body.get("files") or []
                if not isinstance(raw_files, list):
                    return self._json({"error": "geçersiz dosya listesi"}, 400)
                if not text and not raw_files:
                    return self._json({"error": "boş mesaj"}, 400)
                if not text:
                    text = "Ekli dosyaları incele ve içeriklerini özetle."
                if S.running or S.connecting:
                    return self._json({"error": "Ajan şu an meşgul"}, 409)
                if text.lower() == "/compact":
                    def _do_compact():
                        S.running, S.stop = True, False
                        emit("run_start")
                        try:
                            compact_history(force=True)
                        except Exception as e:
                            emit("notice", level="error", text=f"Sıkıştırma hatası: {e}")
                        finally:
                            S.running = False
                            set_status("idle", "Hazır")
                            emit("run_end")
                    threading.Thread(target=_do_compact, daemon=True).start()
                    return self._json({"ok": True})
                if S.notes:
                    text = "[Kullanıcı notu: " + " ".join(S.notes) + "]\n" + text
                    S.notes.clear()
                names = [str(f.get("name") or "dosya") for f in raw_files if isinstance(f, dict)]
                shown_text = (body.get("text") or "").strip()
                if names:
                    shown_text = (shown_text + "\n" if shown_text else "") + "📎 " + ", ".join(names)
                emit("user_msg", text=shown_text)
                threading.Thread(target=run_agent, args=(text, raw_files), daemon=True).start()
                self._json({"ok": True})
            elif p == "/api/stop":
                S.stop = True
                if S.proc:
                    kill_tree(S.proc)
                self._json({"ok": True})
            elif p == "/api/approve":
                a = S.approvals.get(body.get("id"))
                if a:
                    a["ok"] = bool(body.get("ok"))
                    a["event"].set()
                    emit("approval_done", id=body.get("id"), ok=a["ok"])
                self._json({"ok": True})
            elif p == "/api/model":
                m = gs.find_model(str(body.get("id", "")))
                if m:
                    S.model = m
                self._json({"ok": bool(m)})
            elif p == "/api/auto":
                S.auto_approve = bool(body.get("value"))
                if S.auto_approve:
                    for _id, _a in list(S.approvals.items()):
                        _a["ok"] = True
                        _a["event"].set()
                        emit("approval_done", id=_id, ok=True)
                st = load_gravity_state()
                settings = st.get("ui_settings") if isinstance(st.get("ui_settings"), dict) else {}
                settings["auto_approve"] = S.auto_approve
                st["ui_settings"] = settings
                save_gravity_state(st)
                self._json({"ok": True, "auto_approve": S.auto_approve})
            elif p == "/api/reset":
                if S.running:
                    return self._json({"error": "Önce ajanı durdur"}, 409)
                reset_history()
                emit("reset")
                self._json({"ok": True})
            elif p == "/api/accept":
                S.changes.pop(body.get("path", ""), None)
                emit("file_changed", path=body.get("path", ""), accepted=True)
                self._json({"ok": True})
            elif p == "/api/revert":
                revert_change(body.get("path", ""))
                self._json({"ok": True})
            elif p in ("/api/accept_all", "/api/revert_all"):
                for rp in list(S.changes.keys()):
                    if p == "/api/revert_all":
                        revert_change(rp)
                    else:
                        S.changes.pop(rp, None)
                        emit("file_changed", path=rp, accepted=True)
                self._json({"ok": True})
            elif p == "/api/save":
                t = safe_path(body.get("path", ""))
                if is_hidden(t):
                    return self._json({"error": "yasak"}, 403)
                write_text(t, str(body.get("content", "")), bool(body.get("crlf")))
                emit("file_changed", path=rel(t))
                self._json({"ok": True})
            elif p == "/api/mkdir":
                t = safe_path(body.get("path", ""))
                if is_hidden(t):
                    return self._json({"error": "yasak"}, 403)
                os.makedirs(t, exist_ok=True)
                emit("file_changed", path=rel(t))
                self._json({"ok": True})
            elif p == "/api/delete":
                t = safe_path(body.get("path", ""))
                if is_hidden(t) or t == WORKSPACE:
                    return self._json({"error": "yasak"}, 403)
                if os.path.isdir(t):
                    shutil.rmtree(t)
                elif os.path.exists(t):
                    os.remove(t)
                emit("file_changed", path=rel(t))
                self._json({"ok": True})
            elif p == "/api/gravity_state":
                if isinstance(body, dict):
                    cur = load_gravity_state()
                    cur.update(body)
                    save_gravity_state(cur)
                self._json({"ok": True})
            elif p == "/api/reset_accounts":
                S.exhausted.clear()
                _st = load_gravity_state()
                _aa = _st.get("active_account")
                if isinstance(_aa, dict):
                    _aa["email"] = ""
                    _aa["balance"] = 0
                    save_gravity_state(_st)
                S.session = None
                S.email = ""
                S.balance = 0
                S.req_times.clear()
                emit("notice", level="info", text="Hesap listesi sıfırlandı, baştan okunacak.")
                self._json({"ok": True})
            elif p == "/api/switch":
                if S.running or S.connecting:
                    return self._json({"error": "Ajan meşgul"}, 409)

                def manual_switch():
                    try:
                        failover("kullanıcı hesap değiştirdi")
                    except Exception as e:
                        emit("notice", level="error", text=f"Hesap değiştirilemedi: {e}")
                    finally:
                        set_status("idle", "Hazır")
                threading.Thread(target=manual_switch, daemon=True).start()
                self._json({"ok": True})
            else:
                self._json({"error": "bulunamadı"}, 404)
        except PermissionError as e:
            self._json({"error": str(e)}, 403)
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as e:
            try:
                self._json({"error": str(e)}, 500)
            except Exception:
                pass


# ==============================================================================
#  ARAYÜZ (HTML / CSS / JS)
# ==============================================================================
HTML = Path(__file__).with_name("antigravity_ui.html").read_text(encoding="utf-8")


# ==============================================================================
#  BAŞLATMA
# ==============================================================================
def main():
    global WORKSPACE
    ap = argparse.ArgumentParser(description="Spark Agent IDE")
    ap.add_argument("--dir", help="Çalışma klasörü (varsayılan: mevcut klasör)")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--browser", action="store_true", help="(varsayılan zaten açık)")
    ap.add_argument("--no-browser", action="store_true", help="Tarayıcıyı otomatik açma")
    a = ap.parse_args()
    if a.dir:
        d = os.path.realpath(a.dir)
        if not os.path.isdir(d):
            sys.exit(f"Klasör bulunamadı: {d}")
        WORKSPACE = d
    os.chdir(WORKSPACE)
    st = load_gravity_state()
    settings = st.get("ui_settings") if isinstance(st.get("ui_settings"), dict) else {}
    S.auto_approve = bool(settings.get("auto_approve", False))
    reset_history()

    srv, port = None, a.port
    for port in range(a.port, a.port + 20):
        try:
            srv = ThreadingHTTPServer(("0.0.0.0", port), Handler)
            break
        except OSError:
            continue
    if not srv:
        sys.exit("Boş port bulunamadı.")
    srv.daemon_threads = True
    url = f"http://0.0.0.0:{port}/"
    print("=" * 62)
    print("  SPARK AGENT IDE")
    print(f"  Çalışma klasörü : {WORKSPACE}")
    print(f"  Adres           : {url}")
    print("  Kapatmak için bu pencerede Ctrl+C")
    print("=" * 62)
    threading.Thread(target=boot, daemon=True).start()
    if not a.no_browser:
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\nKapatılıyor...")
        S.stop = True
        srv.shutdown()


if __name__ == "__main__":
    main()
