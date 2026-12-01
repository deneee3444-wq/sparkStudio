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


COMPRESSED_RE = re.compile(r"<compressed-history>.*?</compressed-history>\s*", re.S)


def strip_compressed_history(text: str) -> str:
    return COMPRESSED_RE.sub("", text).strip()


def filter_compressed_stream(raw: str) -> Tuple[str, bool]:
    cleaned = COMPRESSED_RE.sub("", raw)
    open_idx = cleaned.find("<compressed-history>")
    if open_idx != -1:
        return cleaned[:open_idx], True
    for k in range(min(19, len(cleaned)), 0, -1):
        if "<compressed-history>".startswith(cleaned[-k:]):
            return cleaned[:-k], False
    return cleaned, False


def parse_action(text: str) -> Optional[dict]:
    text = strip_compressed_history(text)
    match = re.search(r"\[ACTION\]\s*(\{.*?\})\s*\[/ACTION\]", text, re.DOTALL)
    if not match:
        return None
    try:
        return json.loads(match.group(1))
    except json.JSONDecodeError:
        return None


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
    current_prompt = prompt

    while True:
        try:
            print(f"\n[{model_id}]: ", end="", flush=True)
            raw_reply = ""
            reply = ""
            shown = 0
            loop_detected = False

            for chunk in gs.chat_with_genspark(
                state["session"],
                user_prompt=current_prompt,
                history=history,
                model_id=model_id,
                enable_search=False,
            ):
                raw_reply += chunk
                reply, in_compressed = filter_compressed_stream(raw_reply)
                if in_compressed:
                    continue
                if len(reply) > shown:
                    print(reply[shown:], end="", flush=True)
                    shown = len(reply)

                # 1. Araç bloğu kapandığı an akışı kes
                if "[/ACTION]" in reply:
                    break

                # 2. Ardışık tekrar döngüsü koruması
                if len(reply) > 60 and re.search(r"(.{2,45})\1{4,}$", reply):
                    print("\n[!] Model tekrar döngüsüne girdi, otomatik düzeltilip tekrar deneniyor...")
                    loop_detected = True
                    break

            reply = strip_compressed_history(reply)
            print()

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

            return reply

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


def compact_history_if_needed(history: List[Dict], keep_recent: int = 10, max_chars: int = 90000):
    n = len(history)
    if n <= 2 + keep_recent:
        return
    total_chars = sum(len(m.get("content", "")) for m in history if isinstance(m.get("content"), str))
    if total_chars <= max_chars and n <= 50:
        return
    cutoff = n - keep_recent
    for i in range(2, cutoff):
        c = history[i].get("content", "")
        if not isinstance(c, str):
            continue
        if len(c) > 1500 and "[TOOL_RESULT]" in c:
            history[i]["content"] = c[:600] + "\n...[eski araç çıktısı kısaltıldı]...\n" + c[-400:]
    total_chars = sum(len(m.get("content", "")) for m in history if isinstance(m.get("content"), str))
    if total_chars > max_chars or n > 50:
        middle = history[2:cutoff]
        files = []
        for m in middle:
            for act in re.finditer(r'"path"\s*:\s*"([^"]+)"', m.get("content", "")):
                if act.group(1) not in files:
                    files.append(act.group(1))
        summary = "Önceki adımlar özetlendi. İşlenen dosyalar: " + (", ".join(files[-20:]) if files else "yok")
        history[2:cutoff] = [
            {"role": "user", "content": f"[ÖNCEKİ KONUŞMA ÖZETİ]\n{summary}"},
            {"role": "assistant", "content": "Özet alındı, devam ediyorum."},
        ]


def main():
    print("=" * 65)
    print("  ANTIGRAVITY YEREL KODLAMA AJANI (genSparkAI Tabanlı)")
    print(f"  Çalışma Klasörü: {WORKSPACE_DIR}")
    print("=" * 65)

    model = gs.select_model_interactive()
    session, email, balance = get_next_valid_session()
    state = {"session": session, "email": email}

    history: List[Dict] = [
        {"role": "user", "content": SYSTEM_PROMPT},
        {"role": "assistant", "content": "Anlaşıldı. Çalışma klasöründe hazırım. Sıfırdan proje oluşturabilir veya mevcut projeyi düzenleyebilirim."},
    ]

    print(f"\n[+] Hazır! Aktif Hesap: {email} ({balance} Kredi) | Model: {model['name']}")
    print("    Çıkmak için 'exit', model değiştirmek için '/m', geçmişi sıfırlamak için '/c' yazın.\n")

    while True:
        try:
            user_input = input(f"\n[Sen | {model['name']}]: ").strip()
            if not user_input:
                continue
            if user_input.lower() in ["exit", "quit", "q"]:
                break
            if user_input.lower() == "/c":
                history = history[:2]
                print("[+] Sohbet geçmişi temizlendi.")
                continue
            if user_input.lower().startswith("/m"):
                model = gs.select_model_interactive(current_model=model)
                continue

            current_prompt = user_input
            for step in range(20):
                compact_history_if_needed(history)
                reply = ask_with_auto_failover(state, current_prompt, history, model["id"])

                history.append({"role": "user", "content": current_prompt})
                history.append({"role": "assistant", "content": reply})

                action_call = parse_action(reply)
                if not action_call:
                    break

                print(f"\n[*] Araç: {action_call.get('tool')} -> {action_call.get('args')}")
                tool_output = execute_tool(action_call)
                print(f"[+] Çıktı ({len(tool_output)} karakter) modele gönderiliyor...")

                current_prompt = f"[TOOL_RESULT]\n{tool_output}\n[/TOOL_RESULT]\nBu sonuca göre devam et veya görevi tamamla."

        except (KeyboardInterrupt, EOFError):
            print("\nÇıkılıyor...")
            break


if __name__ == "__main__":
    main()
