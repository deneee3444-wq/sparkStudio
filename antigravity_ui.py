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
MAX_ACTIONS = 8           # tek yanıttaki en fazla araç çağrısı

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

# Genspark compressed-history / turn sızıntısı temizleme regexleri
COMPRESSED_HIST_RE = re.compile(r"<compressed-history>.*?</compressed-history>", re.S | re.I)
COMPRESSED_HIST_OPEN_RE = re.compile(r"<compressed-history>.*", re.S | re.I)
TURN_RE = re.compile(r"<turn\s+role=\"[^\"]*\">.*?(?:</turn>|$)", re.S | re.I)
TURN_TAG_RE = re.compile(r"</?turn[^>]*>", re.I)
SYS_LEAK_RE = re.compile(
    r"(?:You are (?:GPT|Claude|Gemini|a large language model)[^\n]{0,200}\n?"
    r"|Knowledge cutoff:[^\n]*\n?"
    r"|Current date:[^\n]*\n?"
    r"|Image input capabilities:[^\n]*\n?"
    r"|You can access realtime search and other tools[^\n]*\n?)",
    re.I
)

# UI oturum iş durumu takibi (Claude Code sessionMemoryCompact benzeri)
_UI_STATE = {
    "modified_files": [],
    "read_files": [],
    "errors": [],
    "goal": "",
    "compact_count": 0,
}


def reset_history():
    S.history = [
        {"role": "user", "content": SYSTEM_TMPL.replace("__WS__", WORKSPACE)},
        {"role": "assistant", "content": "Anlaşıldı. Çalışma klasöründe hazırım."},
    ]
    S.plan = None
    _UI_STATE["modified_files"].clear()
    _UI_STATE["read_files"].clear()
    _UI_STATE["errors"].clear()
    _UI_STATE["goal"] = ""
    _UI_STATE["compact_count"] = 0


def _track_ui_action(call: dict, out: str):
    tool = call.get("tool", "")
    args = call.get("args") or {}
    path = args.get("path")
    if tool in ("write_file", "replace_in_file") and path:
        if path not in _UI_STATE["modified_files"]:
            _UI_STATE["modified_files"].append(path)
    elif tool == "read_file" and path:
        if path not in _UI_STATE["read_files"]:
            _UI_STATE["read_files"].append(path)
            if len(_UI_STATE["read_files"]) > 12:
                _UI_STATE["read_files"] = _UI_STATE["read_files"][-12:]
    elif tool == "run_command" and ("Hata" in out or "error" in out.lower()):
        cmd = str(args.get("command", ""))[:60]
        _UI_STATE["errors"].append(cmd)
        if len(_UI_STATE["errors"]) > 5:
            _UI_STATE["errors"] = _UI_STATE["errors"][-5:]


def _build_ui_state_text() -> str:
    parts = []
    if _UI_STATE["goal"]:
        parts.append(f"Asıl Hedef: {_UI_STATE['goal']}")
    if _UI_STATE["modified_files"]:
        parts.append(f"Değiştirilen Dosyalar: {', '.join(_UI_STATE['modified_files'][-12:])}")
    if _UI_STATE["read_files"]:
        parts.append(f"Okunan Dosyalar: {', '.join(_UI_STATE['read_files'][-8:])}")
    if _UI_STATE["errors"]:
        parts.append(f"Son Hatalar: {'; '.join(_UI_STATE['errors'][-3:])}")
    if S.plan and isinstance(S.plan, dict):
        items = S.plan.get("items") or []
        plan_lines = [f"  - [{it.get('status', 'pending')}] {it.get('title', '')}" for it in items[:10]]
        if plan_lines:
            parts.append("Görev Planı:\n" + "\n".join(plan_lines))
    return "\n".join(parts)


def clean_reply(text: str) -> str:
    """Model çıktısından sızıntıları (compressed-history, turn etiketleri, vb.) temizler."""
    text = COMPRESSED_HIST_RE.sub("", text)
    text = COMPRESSED_HIST_OPEN_RE.sub("", text)
    text = TURN_RE.sub("", text)
    text = TURN_TAG_RE.sub("", text)
    text = SYS_LEAK_RE.sub("", text)
    parts = re.split(r"(\[ACTION\].*?\[/ACTION\])", text, flags=re.S)
    for i in range(0, len(parts), 2):
        parts[i] = EMPTY_RE.sub("", LEAK_RE.sub("", parts[i]))
    text = "".join(parts)
    text = re.sub(r"\n{4,}", "\n\n", text)
    return text.strip()


def visible_text(reply: str) -> str:
    return clean_reply(reply).split("[ACTION]")[0].strip()


def _try_repair_json(raw: str) -> Optional[dict]:
    """Basit JSON sözdizimi hatalarını (sondaki virgül vb.) onarmayı dener."""
    # Trailing comma temizle: ,} veya ,]
    fixed = re.sub(r",\s*([}\]])", r"\1", raw)
    try:
        obj = json.loads(fixed, strict=False)
        if isinstance(obj, dict):
            return obj
    except Exception:
        pass
    # Birden fazla JSON nesnesi veya ekstra metin varsa ilk geçerli nesneyi al
    try:
        dec = json.JSONDecoder(strict=False)
        idx = raw.find("{")
        if idx != -1:
            obj, _ = dec.raw_decode(raw, idx)
            if isinstance(obj, dict):
                return obj
    except Exception:
        pass
    return None


def parse_actions(text: str) -> Tuple[List[dict], List[str]]:
    cleaned = clean_reply(text)
    actions, errors = [], []
    for m in ACTION_RE.finditer(cleaned):
        raw = m.group(1).strip()
        raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw)
        raw = re.sub(r"</?(?:compressed-history|turn)[^>]*>", "", raw, flags=re.I)
        obj = None
        last_err = None
        try:
            obj = json.loads(raw, strict=False)
        except Exception as e:
            last_err = e
            obj = _try_repair_json(raw)
        if obj is None:
            errors.append(f"Bir [ACTION] bloğundaki JSON geçersiz ({last_err}). Tek bir geçerli JSON nesnesi yaz.")
            continue
        if isinstance(obj, dict) and obj.get("tool"):
            actions.append(obj)
        else:
            errors.append('Bir [ACTION] bloğunda "tool" alanı yok.')
    if cleaned.count("[ACTION]") > cleaned.count("[/ACTION]"):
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


def _ui_fallback_summary(old_msgs: List[Dict]) -> str:
    """Model özeti başarısız olursa yapısal mekanik özet üretir."""
    actions_done = []
    user_reqs = []
    for msg in old_msgs:
        role = msg.get("role", "")
        c = str(msg.get("content", ""))
        if role == "user" and not c.startswith("[TOOL_RESULT]"):
            user_reqs.append(c[:200])
        elif role == "assistant":
            for m in ACTION_RE.finditer(c):
                try:
                    obj = json.loads(m.group(1).strip(), strict=False)
                    t = obj.get("tool", "?")
                    a = obj.get("args") or {}
                    detail = a.get("path") or a.get("query") or str(a.get("command", ""))[:50] or ""
                    actions_done.append(f"- {t}: {detail}")
                except Exception:
                    pass
    parts = []
    if user_reqs:
        parts.append("Kullanıcı İstekleri:\n" + "\n".join(f"• {r}" for r in user_reqs[-4:]))
    if actions_done:
        parts.append("Yapılan İşlemler:\n" + "\n".join(actions_done[-12:]))
    state_txt = _build_ui_state_text()
    if state_txt:
        parts.append("Durum:\n" + state_txt)
    return "\n\n".join(parts) if parts else "Önceki adımlarda proje dosyaları üzerinde çalışıldı."


def compact_history(force: bool = False):
    """
    Claude Code + Aider tarzı akıllı geçmiş sıkıştırma (UI versiyonu).
    1. Eski mesajlardaki büyük ACTION args ve tool sonuçlarını kırpar
    2. Genspark backend'inin <compressed-history> tetiklemesini önlemek için ~28K karakter veya 20 mesajda özetler
    3. Sistem promptu (ilk 2 mesaj) ve son 6 mesaj her zaman aynen korunur
    """
    h = S.history
    n = len(h)
    if n <= 4:
        return

    # Adım 1: Eski mesajlardaki büyük içerikleri kırp (son 6 mesaj hariç)
    for i in range(2, max(2, n - 6)):
        c = h[i]["content"]
        if not isinstance(c, str):
            continue
        if h[i]["role"] == "assistant":
            c = shrink_assistant(c)
        elif len(c) > 1600:
            c = c[:800] + "\n...[geçmişte kısaltıldı]...\n" + c[-500:]
        h[i]["content"] = c

    # Adım 2: Toplam karakter/mesaj kontrolü (Genspark sunucu sıkıştırma sınırının altında kal)
    total_chars = sum(len(str(m.get("content", ""))) for m in h)
    if force or total_chars > 28000 or n > 20:
        keep_recent = 6  # Son 3 tur (6 mesaj) aynen korunur
        if n <= 2 + keep_recent:
            return
        old_msgs = h[2:-keep_recent]
        if not old_msgs:
            return

        # Özetlenecek metni hazırla
        summary_parts = []
        for msg in old_msgs:
            role = "KULLANICI" if msg.get("role") == "user" else "AJAN"
            content = str(msg.get("content", ""))
            if len(content) > 1000:
                content = content[:500] + "\n[...]\n" + content[-500:]
            summary_parts.append(f"[{role}]: {content}")
        summary_input = "\n---\n".join(summary_parts)
        if len(summary_input) > 10000:
            summary_input = summary_input[:5000] + "\n[...orta bölüm atlandı...]\n" + summary_input[-5000:]

        state_txt = _build_ui_state_text()
        summary_reply = ""
        if S.session is not None:
            try:
                compact_prompt = (
                    "Aşağıdaki kodlama ajanı sohbet geçmişini KISA ve YAPISAL özetle (maks 500 kelime). "
                    "[ACTION] bloğu YAZMA. Sadece şunları maddeler halinde yaz:\n"
                    "1. Asıl hedef\n2. Değiştirilen/okunan dosyalar ve ne yapıldığı\n"
                    "3. Karşılaşılan hatalar ve çözümleri\n4. Kaldığımız yer ve sıradaki adım\n\n"
                    f"Mevcut Durum:\n{state_txt}\n\nGeçmiş:\n{summary_input}"
                )
                for chunk in gs.chat_with_genspark(
                    S.session,
                    user_prompt=compact_prompt,
                    history=[],
                    model_id=S.model["id"],
                    enable_search=False,
                ):
                    summary_reply += chunk
                summary_reply = clean_reply(summary_reply)
                summary_reply = re.sub(r"\[ACTION\].*?\[/ACTION\]", "", summary_reply, flags=re.S).strip()
            except Exception:
                summary_reply = ""

        if len(summary_reply) < 40:
            summary_reply = _ui_fallback_summary(old_msgs)

        _UI_STATE["compact_count"] += 1
        compact_msg = {
            "role": "user",
            "content": (
                f"[BAĞLAM ÖZETİ #{_UI_STATE['compact_count']}] "
                f"(Önceki {len(old_msgs)} mesaj sıkıştırıldı — kaldığın yerden devam et)\n\n"
                f"{summary_reply}\n\n"
                + (f"İş Durumu:\n{state_txt}" if state_txt else "")
            ),
        }
        compact_ack = {
            "role": "assistant",
            "content": "Anlaşıldı. Önceki bağlamı ve iş durumunu aldım, kaldığım yerden devam ediyorum.",
        }

        new_h = h[:2] + [compact_msg, compact_ack] + h[-keep_recent:]
        new_chars = sum(len(str(m.get("content", ""))) for m in new_h)
        saved_tokens = max(0, (total_chars - new_chars) // 3)
        emit("notice", level="info", text=f"⚡ Auto-compact #{_UI_STATE['compact_count']}: {n} → {len(new_h)} mesaj | ~{saved_tokens} token tasarruf")
        S.history = new_h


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


LEAK_PREFIXES = ("<compressed-history", "<turn", "</compressed-history", "</turn")


def _safe_delta_limit(reply: str, raw_limit: int) -> int:
    """Akış sırasında <compressed-history> veya <turn> etiketi başlangıcını UI'ya sızdırmamak için bekletir."""
    tail = reply[:raw_limit]
    lt = tail.rfind("<")
    if lt != -1 and raw_limit - lt <= 22:
        frag = tail[lt:].lower()
        if any(p.startswith(frag) or frag.startswith(p) for p in LEAK_PREFIXES):
            return lt
    return raw_limit


def stream_once(prompt: str, raw_files: Optional[List[dict]] = None) -> Tuple[str, bool, bool]:
    reply, shown, pending, next_prog, looped, leaked = "", 0, False, 1500, False, False
    attachments = make_attachments(raw_files or [])
    gen = gs.chat_with_genspark(S.session, user_prompt=prompt, history=S.history,
                                model_id=S.model["id"], enable_search=True,
                                attachments=attachments)
    try:
        for chunk in gen:
            if S.stop:
                raise Stopped()
            reply += chunk

            # compressed-history / turn sızıntısı tespiti — anında kes
            if "<compressed-history>" in reply or "<turn role=" in reply or "</turn>" in reply:
                leaked = True
                break

            idx = reply.find("[ACTION]")
            if idx == -1:
                limit = len(reply)
                for k in range(min(8, len(reply)), 0, -1):
                    if "[ACTION]".startswith(reply[-k:]):
                        limit = len(reply) - k
                        break
                limit = _safe_delta_limit(reply, limit)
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
    return reply, looped, leaked


def ask_model(prompt: str, raw_files: Optional[List[dict]] = None) -> str:
    cur, loop_retries, net_retries, empty_retries, leak_retries = prompt, 0, 0, 0, 0
    while True:
        if S.stop:
            raise Stopped()
        ensure_session()
        throttle()
        set_status("thinking", f"{S.model['name']} düşünüyor…")
        emit("assistant_start")
        try:
            reply, looped, leaked = stream_once(cur, raw_files)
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

        if leaked:
            emit("assistant_reset")
            leak_retries += 1
            cleaned = clean_reply(reply)
            if leak_retries <= 2:
                emit("notice", level="warn", text=f"⚡ Geçmiş sızıntısı (<compressed-history>) engellendi, bağlam sıkıştırılıp yeniden deneniyor ({leak_retries}/2)…")
                compact_history(force=True)
                cur = prompt + ("\n\n(UYARI: Önceki yanıtında <compressed-history> veya <turn> gibi iç sistem etiketleri sızdırdın. "
                                "Bunları ASLA yazma. SADECE geçerli [ACTION]...[/ACTION] blokları veya düz Türkçe özet yaz.)")
                time.sleep(1.5)
                continue
            if cleaned:
                emit("assistant_end", text=visible_text(cleaned))
                refresh_balance()
                return cleaned
            raise RuntimeError("Model üst üste geçmiş sızıntısı (<compressed-history>) üretti.")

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

        final = clean_reply(reply)
        if not final.strip():
            emit("assistant_reset")
            empty_retries += 1
            if empty_retries > 2:
                raise RuntimeError("Model boş yanıt döndürdü.")
            emit("notice", level="warn", text="Boş yanıt geldi, yeniden deneniyor…")
            time.sleep(2)
            continue

        emit("assistant_end", text=visible_text(final))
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
    _track_ui_action(call, res.get("out", ""))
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
        if not _UI_STATE["goal"]:
            _UI_STATE["goal"] = user_text[:200]
        prompt = user_text
        json_retries = 0
        recent_sigs = []
        while not S.stop:
            compact_history()
            reply = ask_model(prompt, raw_files)
            raw_files = []
            actions, errors = parse_actions(reply)
            if not actions and errors:
                json_retries += 1
                if json_retries <= 2:
                    emit("notice", level="warn", text=f"{errors[0]} Hatalı yanıt geçmişe eklenmedi, yeniden deneniyor ({json_retries}/2).")
                    prompt = (prompt + f"\n\n(ÖNEMLİ DÜZELTME: Önceki yanıtındaki [ACTION] JSON'ı geçersizdi: {errors[0]}. "
                              "Lütfen SADECE geçerli JSON içeren [ACTION]...[/ACTION] bloğu yaz.)")
                    continue
            json_retries = 0
            S.history.append({"role": "user", "content": prompt})
            S.history.append({"role": "assistant", "content": reply})
            if not actions and not errors:
                finish_plan()
                break
            results = []
            step_sigs = []
            for i, a in enumerate(actions[:MAX_ACTIONS], 1):
                if S.stop:
                    raise Stopped()
                step_sigs.append(f"{a.get('tool')}:{json.dumps(a.get('args', {}), sort_keys=True, ensure_ascii=False)}")
                results.append(f"[{i}] {a.get('tool')}\n{run_tool_with_events(a)}")
            for e in errors:
                results.append("HATA: " + e)
                emit("notice", level="warn", text=e)
            sig = "|".join(step_sigs)
            recent_sigs.append(sig)
            if len(recent_sigs) > 4:
                recent_sigs.pop(0)
            stuck_note = ""
            if len(recent_sigs) == 4 and len(set(recent_sigs)) == 1 and sig:
                stuck_note = "\n(UYARI: Aynı işlemi arka arkaya 4 kez tekrarladın. Farklı bir yaklaşım dene veya görev bittiyse [ACTION] olmadan özet ver.)"
            prompt = ("[TOOL_RESULT]\n" + "\n\n".join(results) +
                      "\n[/TOOL_RESULT]\nSonuçlara göre devam et; görev bittiyse [ACTION] yazmadan kısa özet ver." + stuck_note)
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
