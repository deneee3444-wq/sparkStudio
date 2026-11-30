#!/usr/bin/env python3
"""
Antigravity Tarzı Yerel Kodlama Ajanı (genSparkAI.py Tabanlı)
- Sıfırdan proje inşa eder veya klasördeki mevcut projeyi anlar ve düzenler.
- Sadece çalıştırıldığı klasör (WORKSPACE) içinde çalışır.
- Kredi bittiğinde biten hesapları atlayarak genspark_hesaplar.txt'deki sıradaki aktif hesaba geçer.
- Tekrar döngüsü ve hız sınırı korumalıdır.
"""

import os
import re
import sys
import json
import time
import copy
import subprocess
from typing import List, Dict, Optional, Tuple

import genSparkAI as gs

WORKSPACE_DIR = os.path.realpath(os.getcwd())
PROTECTED_FILES = {"genSparkAI.py", "antigravity_agent.py", "genspark_hesaplar.txt"}

# Kredisi biten veya giriş yapılamayan hesapları tekrar denememek için hafızada tutar
EXHAUSTED_EMAILS = set()


def safe_path(rel_or_abs_path: str) -> str:
    target = os.path.realpath(os.path.join(WORKSPACE_DIR, rel_or_abs_path))
    if not (target == WORKSPACE_DIR or target.startswith(WORKSPACE_DIR + os.sep)):
        raise PermissionError(f"Güvenlik Engeli: '{rel_or_abs_path}' çalışma klasörü dışındadır!")
    return target


def get_next_valid_session() -> Tuple[object, str, int]:
    """
    genspark_hesaplar.txt içindeki hesapları kontrol ederken daha önce kredisi bitmiş
    (EXHAUSTED_EMAILS içindeki) hesapları hiç denemeden atlar.
    Aktif hesap bulamazsa sıfırdan yeni hesap açar.
    """
    target_files = [gs.ACCOUNTS_FILE, gs.FLASK_ACCOUNTS_FILE]
    seen_emails = set()

    for acc_file in target_files:
        if os.path.exists(acc_file):
            try:
                with open(acc_file, "r", encoding="utf-8") as f:
                    lines = [l.strip() for l in f if l.strip() and ":" in l]
                for line in reversed(lines):
                    parts = line.split(":", 1)
                    email, pwd = parts[0].strip(), parts[1].strip()
                    if email in seen_emails or email in EXHAUSTED_EMAILS:
                        continue
                    seen_emails.add(email)
                    print(f"[*] Sıradaki hesap deneniyor: {email}...")
                    res = gs.login_existing_account(email, pwd)
                    if res:
                        sess, bal = res
                        if bal > 0:
                            print(f"[+] Aktif hesaba geçildi! Kalan Bakiye: {bal} Kredi")
                            return sess, email, bal
                        else:
                            print(f"[!] {email} hesabının kredisi bitmiş (0 Kredi), atlanıyor.")
                            EXHAUSTED_EMAILS.add(email)
                    else:
                        print(f"[-] {email} hesabına giriş başarısız, atlanıyor.")
                        EXHAUSTED_EMAILS.add(email)
            except Exception as e:
                print(f"[!] Hesap dosyası okuma hatası: {e}")

    print("[*] Aktif hesap kalmadı. Sıfırdan yeni hesap açılıyor...")
    return gs.create_and_login_genspark_account(password=gs.DEFAULT_PASSWORD)


# ==============================================================================
#  ANTIGRAVITY TARZI ARAÇLAR (TOOLS)
# ==============================================================================
def tool_project_tree(path: str = ".") -> str:
    """Tüm proje dosya ağacını tek seferde gösterir."""
    try:
        target = safe_path(path)
        ignore_dirs = {".git", "__pycache__", "node_modules", ".venv", "venv", ".idea", ".vscode"}
        lines = []
        for root, dirs, files in os.walk(target):
            dirs[:] = sorted([d for d in dirs if d not in ignore_dirs])
            level = os.path.relpath(root, target).count(os.sep)
            indent = "  " * (0 if root == target else level + 1)
            if root != target:
                lines.append(f"{'  ' * level}📁 {os.path.basename(root)}/")
            for f in sorted(files):
                if f.endswith((".pyc", ".pyo")):
                    continue
                size = os.path.getsize(os.path.join(root, f))
                lines.append(f"{indent}📄 {f} ({size} B)")
            if len(lines) > 200:
                lines.append("... (200+ dosya, daha fazlası için alt klasörleri listele)")
                break
        return "\n".join(lines) if lines else "(Klasör boş)"
    except Exception as e:
        return f"Hata: {e}"


def tool_read_file(path: str, start_line: int = 1, end_line: int = 500) -> str:
    """Dosyayı okur. 500 satıra kadar tek seferde, daha uzunsa parça parça okur."""
    try:
        target = safe_path(path)
        if not os.path.isfile(target):
            return f"Hata: '{path}' dosyası bulunamadı."
        with open(target, "r", encoding="utf-8", errors="replace") as f:
            lines = f.readlines()
        total = len(lines)
        start = max(1, int(start_line))
        end = min(total, int(end_line))
        if start > total:
            return f"Bilgi: Dosya toplam {total} satır."
        selected = lines[start - 1 : end]
        numbered = [f"{i}: {line.rstrip()}" for i, line in enumerate(selected, start=start)]
        header = f"--- {path} (Satır {start}-{end} / Toplam {total}) ---\n"
        return header + "\n".join(numbered)
    except Exception as e:
        return f"Hata: {e}"


def tool_search_files(query: str, path: str = ".") -> str:
    """Projedeki tüm dosyalarda metin/fonksiyon arar."""
    try:
        target = safe_path(path)
        results = []
        ignore_dirs = {".git", "__pycache__", "node_modules", ".venv", "venv"}
        for root, dirs, files in os.walk(target):
            dirs[:] = [d for d in dirs if d not in ignore_dirs]
            for fname in files:
                fpath = os.path.join(root, fname)
                rel = os.path.relpath(fpath, WORKSPACE_DIR)
                try:
                    with open(fpath, "r", encoding="utf-8", errors="ignore") as f:
                        for idx, line in enumerate(f, 1):
                            if query.lower() in line.lower():
                                results.append(f"{rel}:{idx}: {line.strip()[:120]}")
                                if len(results) >= 40:
                                    return "\n".join(results) + "\n... (40+ eşleşme)"
                except Exception:
                    pass
        return "\n".join(results) if results else f"'{query}' için eşleşme bulunamadı."
    except Exception as e:
        return f"Hata: {e}"


def tool_write_file(path: str, content: str) -> str:
    """Yeni dosya oluşturur veya mevcut dosyanın tamamını yazar."""
    try:
        if os.path.basename(path) in PROTECTED_FILES:
            return f"Güvenlik Engeli: '{path}' sistem dosyasıdır, üzerine yazılamaz."
        target = safe_path(path)
        os.makedirs(os.path.dirname(target), exist_ok=True)
        with open(target, "w", encoding="utf-8") as f:
            f.write(content)
        return f"Başarılı: '{path}' yazıldı ({len(content)} karakter)."
    except Exception as e:
        return f"Hata: {e}"


def tool_replace_in_file(path: str, old_text: str, new_text: str) -> str:
    """Uzun dosyalarda sadece ilgili kod bloğunu değiştirir."""
    try:
        if os.path.basename(path) in PROTECTED_FILES:
            return f"Güvenlik Engeli: '{path}' sistem dosyasıdır, değiştirilemez."
        target = safe_path(path)
        if not os.path.isfile(target):
            return f"Hata: '{path}' bulunamadı."
        with open(target, "r", encoding="utf-8") as f:
            content = f.read()
        if old_text not in content:
            return f"Hata: '{path}' içinde belirtilen 'old_text' birebir bulunamadı."
        if content.count(old_text) > 1:
            return f"Hata: 'old_text' dosyada birden fazla kez geçiyor. Daha uzun/benzersiz bir blok ver."
        new_content = content.replace(old_text, new_text, 1)
        with open(target, "w", encoding="utf-8") as f:
            f.write(new_content)
        return f"Başarılı: '{path}' güncellendi."
    except Exception as e:
        return f"Hata: {e}"


def tool_run_command(command: str) -> str:
    """Sadece WORKSPACE_DIR içinde terminal komutu çalıştırır."""
    ans = input(f"\n[ONAY] Ajan komutu çalıştırmak istiyor:\n  > {command}\nİzin verilsin mi? (E/h): ").strip().lower()
    if ans not in ["", "e", "evet", "y", "yes"]:
        return "Kullanıcı komutu reddetti."
    try:
        res = subprocess.run(
            command,
            shell=True,
            cwd=WORKSPACE_DIR,
            capture_output=True,
            text=True,
            timeout=60,
            encoding="utf-8",
            errors="replace",
        )
        out = (res.stdout or "") + ("\n[STDERR]\n" + res.stderr if res.stderr else "")
        return f"Çıkış Kodu: {res.returncode}\n{out[:3000]}"
    except Exception as e:
        return f"Komut hatası: {e}"


# ==============================================================================
#  SİSTEM TALİMATI VE ARAÇ AYRIŞTIRICI
# ==============================================================================
SYSTEM_PROMPT = f"""Sen Antigravity tarzında çalışan otonom bir yazılım geliştirme ajanısın.
Çalışma Klasörün: {WORKSPACE_DIR}
Sadece bu klasör içinde çalışabilirsin. (genSparkAI.py ve antigravity_agent.py senin çalışma dosyalarındır, onlara dokunma.)

Kullanıcı senden sıfırdan bir proje yapmanı isteyebilir veya klasördeki mevcut bir projeyi düzenlemeni isteyebilir.
Kullanıcıya asla "hangi dosya, hangi satır" diye sorma; kendin `project_tree` ve `search_files` ile bul, `read_file` ile oku, `write_file` veya `replace_in_file` ile düzenle ve gerekirse `run_command` ile test et.

Araç çağırmak için yanıtının içine SADECE geçerli bir JSON içeren [ACTION] bloğu ekle:

[ACTION]
{{"tool": "arac_adi", "args": {{"parametre": "deger"}}}}
[/ACTION]

Araçlar:
1. project_tree: {{"path": "."}} -> Tüm proje klasör ve dosya yapısını görür.
2. read_file: {{"path": "dosya.py", "start_line": 1, "end_line": 500}} -> Dosyayı okur.
3. search_files: {{"query": "aranacak", "path": "."}} -> Dosyalarda metin/fonksiyon arar.
4. write_file: {{"path": "yeni_klasor/dosya.py", "content": "..."}} -> Yeni dosya/klasör oluşturur veya üzerine yazar.
5. replace_in_file: {{"path": "dosya.py", "old_text": "eski kod", "new_text": "yeni kod"}} -> Dosyada kısmi değişiklik yapar.
6. run_command: {{"command": "python app.py"}} -> Terminal komutu çalıştırır.

Kurallar:
- Her adımda sadece BİR [ACTION] bloğu kullan.
- Görev tamamen bittiğinde [ACTION] kullanmadan kullanıcıya Türkçe özet ver.
"""


def _repair_json(raw: str) -> Optional[dict]:
    """Basit JSON hatalarını (sondaki virgül, ekstra metin) onarmayı dener."""
    fixed = re.sub(r",\s*([}\]])", r"\1", raw)
    try:
        obj = json.loads(fixed, strict=False)
        if isinstance(obj, dict):
            return obj
    except Exception:
        pass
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


def parse_action_checked(text: str) -> Tuple[Optional[dict], Optional[str]]:
    """[ACTION] bloğunu ayrıştırır; (action_dict, error_msg) döner."""
    cleaned = gs.strip_compressed_history_leak(text)
    match = re.search(r"\[ACTION\]\s*(.*?)\s*\[/ACTION\]", cleaned, re.DOTALL)
    if not match:
        if "[ACTION]" in cleaned and "[/ACTION]" not in cleaned:
            return None, "Bir [ACTION] bloğu kapanmadan kesildi. İçeriği daha küçük parçalara böl."
        return None, None
    raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", match.group(1).strip())
    try:
        obj = json.loads(raw, strict=False)
        if isinstance(obj, dict) and obj.get("tool"):
            return obj, None
        return None, 'Bir [ACTION] bloğunda "tool" alanı yok.'
    except json.JSONDecodeError as e:
        repaired = _repair_json(raw)
        if repaired and repaired.get("tool"):
            return repaired, None
        return None, f"Bir [ACTION] bloğundaki JSON geçersiz ({e}). Tek bir geçerli JSON nesnesi yaz."


def parse_action(text: str) -> Optional[dict]:
    act, _ = parse_action_checked(text)
    return act


def execute_tool(call: dict) -> str:
    name = call.get("tool")
    args = call.get("args", {})
    if name == "project_tree":
        return tool_project_tree(**args)
    elif name == "read_file":
        return tool_read_file(**args)
    elif name == "search_files":
        return tool_search_files(**args)
    elif name == "write_file":
        return tool_write_file(**args)
    elif name == "replace_in_file":
        return tool_replace_in_file(**args)
    elif name == "run_command":
        return tool_run_command(**args)
    return f"Bilinmeyen araç: {name}"


# ==============================================================================
#  KESİNTİSİZ SOHBET & OTOMATİK HESAP DEĞİŞİMİ
# ==============================================================================
def ask_with_auto_failover(state: dict, prompt: str, history: List[Dict], model_id: str) -> str:
    loop_retries = 0
    leak_retries = 0
    current_prompt = prompt

    while True:
        try:
            print(f"\n[{model_id}]: ", end="", flush=True)
            reply = ""
            loop_detected = False
            leak_detected = False

            for chunk in gs.chat_with_genspark(
                state["session"],
                user_prompt=current_prompt,
                history=history,
                model_id=model_id,
                enable_search=False,
            ):
                print(chunk, end="", flush=True)
                reply += chunk

                # 0. Genspark <compressed-history> / <turn> sızıntısı tespiti
                if gs.has_compressed_history_leak(reply):
                    print("\n[!] Geçmiş sızıntısı (<compressed-history>) tespit edildi, temizlenip sıkıştırılıyor...")
                    leak_detected = True
                    break

                # 1. Araç bloğu kapandığı an akışı kes
                if "[/ACTION]" in reply:
                    break

                # 2. Ardışık tekrar döngüsü koruması
                if len(reply) > 60 and re.search(r"(.{2,45})\1{4,}$", reply):
                    print("\n[!] Model tekrar döngüsüne girdi, otomatik düzeltilip tekrar deneniyor...")
                    loop_detected = True
                    break

            print()

            if leak_detected:
                leak_retries += 1
                cleaned = gs.strip_compressed_history_leak(reply)
                if leak_retries <= 2:
                    history[:] = auto_compact_history(history, state, model_id, force=True)
                    current_prompt = (
                        prompt
                        + "\n\n(UYARI: Önceki yanıtında <compressed-history> veya <turn> gibi iç sistem etiketleri sızdırdın. "
                        "Bunları ASLA yazma. SADECE geçerli bir [ACTION]...[/ACTION] bloğu veya düz Türkçe özet yaz.)"
                    )
                    time.sleep(1.5)
                    continue
                return cleaned or "Model üst üste geçmiş sızıntısı ürettiği için bu adım atlandı."

            # Tekrar döngüsü olduysa görevi durdurma, uyararak tekrar dene
            if loop_detected:
                loop_retries += 1
                if loop_retries <= 3:
                    current_prompt = (
                        prompt
                        + "\n\n(UYARI: Önceki yanıtında '{}' veya tekrar eden bozuk çıktı ürettin. "
                        "Lütfen SADECE geçerli bir [ACTION]...[/ACTION] bloğu veya düz Türkçe özet yaz.)"
                    )
                    time.sleep(2)
                    continue
                return "Model üst üste tekrar döngüsüne girdiği için bu adım atlandı."

            # 3. Dakika başı 6 görev hız sınırı kontrolü
            if "starting tasks too quickly" in reply or "6 tasks per minute" in reply:
                print("[!] Hız sınırına takıldı (6 görev/dk). 15 saniye beklenip tekrar deneniyor...")
                time.sleep(15)
                continue

            return gs.strip_compressed_history_leak(reply)

        except gs.CreditExhaustedError:
            print(f"\n[!] {state['email']} hesabının kredisi tükendi! Sıradaki aktif hesaba geçiliyor...")
            EXHAUSTED_EMAILS.add(state["email"])
            new_sess, new_email, new_bal = get_next_valid_session()
            state["session"] = new_sess
            state["email"] = new_email
            print(f"[+] Yeni hesap aktif ({new_email} | {new_bal} Kredi). Kaldığımız yerden devam ediliyor...\n")

        except Exception as e:
            print(f"\n[!] İstek hatası: {e}")
            raise


# ==============================================================================
#  CLAUDE CODE / AIDER TARZI PROFESYONEL CONTEXT YÖNETİM SİSTEMİ
# ==============================================================================
# Karakter→Token oranı: Türkçe+kod karışık içerik için ~3 karakter ≈ 1 token
CHARS_PER_TOKEN = 3
# Genspark backend'inin <compressed-history> sıkıştırmasını tetiklemeyen güvenli sınır
MAX_CONTEXT_TOKENS = 12000
MAX_CONTEXT_CHARS = MAX_CONTEXT_TOKENS * CHARS_PER_TOKEN  # ~36000 karakter
# Tool çıktıları bu limitin üzerindeyse geçmişe kırpılarak eklenir
TOOL_OUTPUT_MAX_CHARS = 4000
# Özet tetikleme eşiği: toplam karakterler bu sınırı aşınca auto-compact çalışır
COMPACT_TRIGGER_RATIO = 0.75  # %75'inde (~9000 token / ~27000 karakter) tetiklenir
# Son kaç mesaj çifti (user+assistant) her zaman aynen korunur
KEEP_RECENT_PAIRS = 3  # Son 3 tur = 6 mesaj

# Aktif oturumdaki iş takip durumu
_session_state = {
    "modified_files": [],      # Değiştirilen dosyalar listesi
    "read_files": [],          # Okunan dosyalar (en son 10)
    "key_decisions": [],       # Önemli kararlar
    "errors_encountered": [],  # Karşılaşılan hatalar ve çözümleri
    "current_goal": "",        # Mevcut hedef
    "total_steps_done": 0,     # Toplam tamamlanan adım
    "compact_count": 0,        # Kaç kez compact yapıldı
}


def estimate_tokens(text: str) -> int:
    """Metin uzunluğundan yaklaşık token sayısı tahmin eder."""
    return max(1, len(text) // CHARS_PER_TOKEN)


def estimate_history_tokens(history: List[Dict]) -> int:
    """Tüm geçmişin yaklaşık token sayısını hesaplar."""
    total_chars = sum(len(m.get("content", "")) for m in history)
    return total_chars // CHARS_PER_TOKEN


def truncate_tool_output(output: str, max_chars: int = TOOL_OUTPUT_MAX_CHARS) -> str:
    """
    Büyük tool çıktılarını akıllıca kırpar.
    İlk ve son bölümleri korur, ortayı atlar.
    """
    if len(output) <= max_chars:
        return output
    half = max_chars // 2
    return (
        output[:half]
        + f"\n\n[... {len(output) - max_chars} karakter kırpıldı ({estimate_tokens(output)} → ~{estimate_tokens(output[:half] + output[-half:])} token) ...]\n\n"
        + output[-half:]
    )


def track_tool_action(action_call: dict, tool_output: str):
    """Tool çağrısı sonucunu session state'e kaydet (dosya değişiklikleri vb.)."""
    tool = action_call.get("tool", "")
    args = action_call.get("args", {})

    if tool == "write_file":
        path = args.get("path", "?")
        if path not in _session_state["modified_files"]:
            _session_state["modified_files"].append(path)
    elif tool == "replace_in_file":
        path = args.get("path", "?")
        if path not in _session_state["modified_files"]:
            _session_state["modified_files"].append(path)
    elif tool == "read_file":
        path = args.get("path", "?")
        if path not in _session_state["read_files"]:
            _session_state["read_files"].append(path)
            if len(_session_state["read_files"]) > 10:
                _session_state["read_files"] = _session_state["read_files"][-10:]
    elif tool == "run_command":
        cmd = args.get("command", "?")
        if "Hata" in tool_output or "error" in tool_output.lower():
            _session_state["errors_encountered"].append(
                f"Komut '{cmd[:60]}' hata döndürdü"
            )
            if len(_session_state["errors_encountered"]) > 5:
                _session_state["errors_encountered"] = _session_state["errors_encountered"][-5:]

    _session_state["total_steps_done"] += 1


def build_state_summary() -> str:
    """Mevcut iş durumunun kısa özetini oluşturur."""
    parts = []
    if _session_state["current_goal"]:
        parts.append(f"Hedef: {_session_state['current_goal']}")
    if _session_state["modified_files"]:
        parts.append(f"Değiştirilen dosyalar: {', '.join(_session_state['modified_files'][-8:])}")
    if _session_state["read_files"]:
        parts.append(f"Son okunan dosyalar: {', '.join(_session_state['read_files'][-5:])}")
    if _session_state["errors_encountered"]:
        parts.append(f"Son hatalar: {'; '.join(_session_state['errors_encountered'][-3:])}")
    parts.append(f"Toplam tamamlanan adım: {_session_state['total_steps_done']}")
    parts.append(f"Compact sayısı: {_session_state['compact_count']}")
    return "\n".join(parts)


def auto_compact_history(history: List[Dict], state: dict, model_id: str, force: bool = False) -> List[Dict]:
    """
    Claude Code tarzı otomatik geçmiş sıkıştırma.

    Strateji:
    1. System prompt (ilk 2 mesaj) HER ZAMAN korunur
    2. Son KEEP_RECENT_PAIRS çift mesaj aynen korunur
    3. Aradaki mesajlar modelin kendisine özetletilir
    4. Özetin başına mevcut iş durumu (session_state) eklenir
    """
    total_chars = sum(len(m.get("content", "")) for m in history)
    trigger_chars = int(MAX_CONTEXT_CHARS * COMPACT_TRIGGER_RATIO)

    if not force and total_chars < trigger_chars and len(history) <= 20:
        return history  # Henüz compact gerekmez

    print(f"\n[⚡ AUTO-COMPACT] Context {total_chars // CHARS_PER_TOKEN} token (~{total_chars} karakter) → sıkıştırılıyor...")

    # System prompt mesajları (ilk 2)
    system_msgs = history[:2]
    # Korunacak son mesajlar
    recent_count = KEEP_RECENT_PAIRS * 2  # 3 çift = 6 mesaj
    if len(history) <= len(system_msgs) + recent_count:
        return history  # Yeterince mesaj yok, compact gereksiz

    recent_msgs = history[-recent_count:]
    # Özetlenecek orta bölüm
    middle_msgs = history[2:-recent_count]

    if not middle_msgs:
        return history

    # Özetlenecek bölümü metin olarak hazırla
    summary_input_parts = []
    for msg in middle_msgs:
        role_label = "KULLANICI" if msg["role"] == "user" else "AJAN"
        content = msg.get("content", "")
        # Çok uzun içerikleri kısalt (özet için)
        if len(content) > 1500:
            content = content[:750] + "\n[...kırpıldı...]\n" + content[-750:]
        summary_input_parts.append(f"[{role_label}]: {content}")

    summary_text = "\n---\n".join(summary_input_parts)
    # Özet girdisini de makul boyutta tut
    if len(summary_text) > 12000:
        summary_text = summary_text[:6000] + "\n\n[... orta bölüm kırpıldı ...]\n\n" + summary_text[-6000:]

    # Modelden özet iste
    compact_prompt = f"""Aşağıdaki sohbet geçmişini KISA ve YAPISAL olarak özetle. 
Bu özet, bir kodlama ajanının kaldığı yerden devam etmesi için yeterli olmalı.

ÖZETİN İÇERMESİ GEREKENLER:
1. Kullanıcının asıl hedefi/görevi
2. Şimdiye kadar yapılan değişiklikler (hangi dosyalar, ne değişti)
3. Karşılaşılan sorunlar ve çözümleri
4. Mevcut durum (nerede kaldık, sırada ne var)

KISITLAMALAR:
- Maksimum 800 kelime
- [ACTION] bloğu KULLANMA
- Sadece düz metin özet yaz

Mevcut İş Durumu:
{build_state_summary()}

Özetlenecek Sohbet Geçmişi:
{summary_text}"""

    try:
        summary_reply = ""
        for chunk in gs.chat_with_genspark(
            state["session"],
            user_prompt=compact_prompt,
            history=[],  # Özet için boş geçmiş kullan
            model_id=model_id,
            enable_search=False,
        ):
            summary_reply += chunk

        # Özetten [ACTION] bloklarını temizle (güvenlik)
        summary_reply = re.sub(r"\[ACTION\].*?\[/ACTION\]", "", summary_reply, flags=re.DOTALL).strip()

        if len(summary_reply) < 50:
            # Özet çok kısa/boşsa fallback
            summary_reply = _fallback_summary(middle_msgs)

    except Exception as e:
        print(f"[!] Özet oluşturma hatası: {e}. Fallback özet kullanılıyor...")
        summary_reply = _fallback_summary(middle_msgs)

    _session_state["compact_count"] += 1

    # Yeni sıkıştırılmış geçmişi oluştur
    compact_msg = {
        "role": "user",
        "content": f"[SİSTEM - BAĞLAM ÖZETİ #{_session_state['compact_count']}]\n"
                   f"Aşağıdaki özet, önceki {len(middle_msgs)} mesajın sıkıştırılmış halidir. "
                   f"Bu bilgilere dayanarak kaldığın yerden devam et.\n\n"
                   f"--- ÖZET BAŞLANGIÇ ---\n{summary_reply}\n--- ÖZET BİTİŞ ---\n\n"
                   f"İş Durumu:\n{build_state_summary()}"
    }
    compact_ack = {
        "role": "assistant",
        "content": "Anlaşıldı. Önceki bağlamı okudum, kaldığım yerden devam ediyorum."
    }

    new_history = system_msgs + [compact_msg, compact_ack] + recent_msgs

    new_chars = sum(len(m.get("content", "")) for m in new_history)
    saved_tokens = (total_chars - new_chars) // CHARS_PER_TOKEN
    print(f"[✓ COMPACT TAMAMLANDI] {len(history)} mesaj → {len(new_history)} mesaj | ~{saved_tokens} token tasarruf edildi")

    return new_history


def _fallback_summary(messages: List[Dict]) -> str:
    """Model özet üretemezse basit mekanik özet oluşturur."""
    tool_actions = []
    user_requests = []

    for msg in messages:
        content = msg.get("content", "")
        if msg["role"] == "user":
            # Tool sonuçlarını atla
            if not content.startswith("[TOOL_RESULT]"):
                user_requests.append(content[:200])
        elif msg["role"] == "assistant":
            # Action bloklarını çıkar
            actions = re.findall(r'\[ACTION\].*?"tool":\s*"(\w+)".*?"args":\s*(\{.*?\})', content, re.DOTALL)
            for tool_name, args_str in actions:
                try:
                    args = json.loads(args_str)
                    if tool_name in ("write_file", "replace_in_file"):
                        tool_actions.append(f"- {tool_name}: {args.get('path', '?')}")
                    elif tool_name == "read_file":
                        tool_actions.append(f"- {tool_name}: {args.get('path', '?')}")
                    elif tool_name == "run_command":
                        tool_actions.append(f"- {tool_name}: {args.get('command', '?')[:60]}")
                except Exception:
                    pass

    summary_parts = []
    if user_requests:
        summary_parts.append("Kullanıcı İstekleri:\n" + "\n".join(f"• {r}" for r in user_requests[-5:]))
    if tool_actions:
        summary_parts.append("Yapılan İşlemler:\n" + "\n".join(tool_actions[-10:]))

    return "\n\n".join(summary_parts) if summary_parts else "Önceki adımlarda proje üzerinde çeşitli okuma/yazma/düzenleme işlemleri yapıldı."


def reset_session_state():
    """Oturum state'ini sıfırlar (/c komutu için)."""
    _session_state["modified_files"].clear()
    _session_state["read_files"].clear()
    _session_state["key_decisions"].clear()
    _session_state["errors_encountered"].clear()
    _session_state["current_goal"] = ""
    _session_state["total_steps_done"] = 0
    _session_state["compact_count"] = 0


def main():
    print("=" * 65)
    print("  ANTIGRAVITY YEREL KODLAMA AJANI (genSparkAI Tabanlı)")
    print(f"  Çalışma Klasörü: {WORKSPACE_DIR}")
    print("  Context Yönetimi: Claude Code / Aider Tarzı Auto-Compact")
    print("=" * 65)

    model = gs.select_model_interactive()
    session, email, balance = get_next_valid_session()
    state = {"session": session, "email": email}

    history: List[Dict] = [
        {"role": "user", "content": SYSTEM_PROMPT},
        {"role": "assistant", "content": "Anlaşıldı. Çalışma klasöründe hazırım. Sıfırdan proje oluşturabilir veya mevcut projeyi düzenleyebilirim."},
    ]

    print(f"\n[+] Hazır! Aktif Hesap: {email} ({balance} Kredi) | Model: {model['name']}")
    print(f"    Max Context: ~{MAX_CONTEXT_TOKENS} token | Auto-Compact: %{int(COMPACT_TRIGGER_RATIO*100)}'de tetiklenir")
    print("    Çıkmak için 'exit', model değiştirmek için '/m', geçmişi sıfırlamak için '/c' yazın.\n")

    while True:
        try:
            # Context durumunu göster
            current_tokens = estimate_history_tokens(history)
            token_pct = int((current_tokens / MAX_CONTEXT_TOKENS) * 100)
            token_bar = f"[{'█' * (token_pct // 5)}{'░' * (20 - token_pct // 5)}] {token_pct}%"

            user_input = input(f"\n[Sen | {model['name']} | ctx:{token_bar}]: ").strip()
            if not user_input:
                continue
            if user_input.lower() in ["exit", "quit", "q"]:
                break
            if user_input.lower() == "/c":
                history = history[:2]
                reset_session_state()
                print("[+] Sohbet geçmişi ve iş durumu tamamen temizlendi.")
                continue
            if user_input.lower() == "/compact":
                print("[*] Manuel compact tetikleniyor...")
                history = auto_compact_history(history, state, model["id"])
                continue
            if user_input.lower() == "/status":
                print(f"\n[📊 Context Durumu]")
                print(f"  Mesaj sayısı: {len(history)}")
                print(f"  Tahmini token: ~{current_tokens} / {MAX_CONTEXT_TOKENS}")
                print(f"  Kullanım: %{token_pct}")
                print(f"\n[🔧 İş Durumu]")
                print(f"  {build_state_summary()}")
                continue
            if user_input.lower().startswith("/m"):
                model = gs.select_model_interactive(current_model=model)
                continue

            # İlk kullanıcı mesajından hedefi yakala
            if _session_state["total_steps_done"] == 0 and not _session_state["current_goal"]:
                _session_state["current_goal"] = user_input[:200]

            current_prompt = user_input
            json_retries = 0
            recent_sigs = []
            while True:  # Görev bitene veya kullanıcı durdurana kadar kesintisiz çalış
                # AUTO-COMPACT: Her adımda kontrol et
                history = auto_compact_history(history, state, model["id"])

                reply = ask_with_auto_failover(state, current_prompt, history, model["id"])
                action_call, json_err = parse_action_checked(reply)

                if json_err and not action_call:
                    json_retries += 1
                    if json_retries <= 2:
                        print(f"\n[!] {json_err} Hatalı yanıt geçmişe eklenmedi, yeniden deneniyor ({json_retries}/2).")
                        current_prompt = (
                            current_prompt
                            + f"\n\n(ÖNEMLİ DÜZELTME: Önceki yanıtındaki [ACTION] JSON'ı geçersizdi: {json_err}. "
                            "Lütfen SADECE geçerli JSON içeren [ACTION]...[/ACTION] bloğu yaz.)"
                        )
                        continue

                json_retries = 0
                # Tool sonuçlarını geçmişe eklerken kırp
                history.append({"role": "user", "content": truncate_tool_output(current_prompt, TOOL_OUTPUT_MAX_CHARS + 2000)})
                history.append({"role": "assistant", "content": reply})

                if not action_call:
                    break

                print(f"\n[*] Araç: {action_call.get('tool')} -> {action_call.get('args')}")
                tool_output = execute_tool(action_call)

                # Tool sonucunu session state'e kaydet
                track_tool_action(action_call, tool_output)

                # Tool çıktısını kırparak sonraki prompt'a ekle
                truncated_output = truncate_tool_output(tool_output, TOOL_OUTPUT_MAX_CHARS)
                print(f"[+] Çıktı ({len(tool_output)} karakter{' → kırpıldı' if len(truncated_output) < len(tool_output) else ''}) modele gönderiliyor...")

                sig = f"{action_call.get('tool')}:{json.dumps(action_call.get('args', {}), sort_keys=True, ensure_ascii=False)}"
                recent_sigs.append(sig)
                if len(recent_sigs) > 4:
                    recent_sigs.pop(0)
                stuck_note = ""
                if len(recent_sigs) == 4 and len(set(recent_sigs)) == 1:
                    stuck_note = "\n(UYARI: Aynı işlemi arka arkaya 4 kez tekrarladın. Farklı bir yaklaşım dene veya görevi tamamla.)"

                current_prompt = f"[TOOL_RESULT]\n{truncated_output}\n[/TOOL_RESULT]\nBu sonuca göre devam et veya görevi tamamla.{stuck_note}"

        except (KeyboardInterrupt, EOFError):
            print("\nÇıkılıyor...")
            break


if __name__ == "__main__":
    main()
