#!/usr/bin/env python3
"""
Genspark AI - Çoklu Model Destekli Terminal Sohbet & Otomatik Hesap Motoru
=============================================================================
Dosya: genSparkAI_models.py

Özellikler:
- Genspark önyüzündeki resmi 36 model + Mixture-of-Agents (MoA) tam desteği
- Anthropic (Claude Opus, Sonnet, Haiku), OpenAI (GPT-6.1, GPT-6, GPT-5.6),
  Google (Gemini 4 Argon, Gemini 3.8 Flash), xAI (Grok 4.7, 4.6), DeepSeek,
  Xiaomi, Zhipu, Kimi, Meta, MiniMax ve NVIDIA modelleri
- Sıfırdan TempMailNinja + Opus 4.7 CAPTCHA çözücü ile otomatik hesap açma
- Mevcut 'genspark_hesaplar.txt' hesaplarını anında hızlı girişle yeniden kullanma
- Kredi bitene kadar kesintisiz sohbet, bittiğinde otomatik yeni hesaba geçiş
- Sohbet anında model değiştirme (/model), arama aç/kapa (/search), bakiye sorgulama (/balance)
- PROXY_MODE desteği (0: Doğrudan, 1: Proxy)
"""

import os
import re
import sys
import time
import json
import base64
import random
import string
import ssl
import threading
import uuid
import datetime
import mimetypes
import shlex
from typing import Generator, Optional, List, Dict, Tuple

# Windows konsol UTF-8 desteği
if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

import requests as py_requests
from curl_cffi import requests as cffi_requests
from curl_cffi.curl import CurlOpt
import websocket

# ==============================================================================
#  SABİTLER VE PROXY AYARLARI
# ==============================================================================
GENSPARK_HOST = "https://www.genspark.ai"
DEFAULT_PASSWORD = "Password123!"
ACCOUNTS_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "genspark_hesaplar.txt")
FLASK_ACCOUNTS_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "flask", "genspark_hesaplar.txt")

# Proxy Ayarı: 0 -> Kapalı (Doğrudan bağlantı), 1 -> Açık (Proxy üzerinden)
PROXY_MODE = int(os.environ.get("PROXY_MODE", 1))
PROXY_URL = os.environ.get("PROXY_URL", "http://tghpxuwn:dxrsnpsyz3df@198.23.243.226:6361")

def get_proxies() -> Optional[Dict[str, str]]:
    """PROXY_MODE aktif ise curl_cffi ve requests proxy sözlüğü döner."""
    if PROXY_MODE == 1 and PROXY_URL:
        return {"http": PROXY_URL, "https": PROXY_URL}
    return None

# PixelBunny AI (Opus 4.7 Captcha Motoru)
PB_API_KEY = "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJpc3MiOiJzdXBhYmFzZSIsInJlZiI6ImVzbmRocGFzb3hyd3p4cHpqbGZnIiwicm9sZSI6ImFub24iLCJpYXQiOjE3NzIzNDgxNjgsImV4cCI6MjA4NzkyNDE2OH0.cStXgyUmRDoaIctjoH4aNL2DUjjcnZLn_7VFNyEbdzE"
PB_BASE_URL = "https://esndhpasoxrwzxpzjlfg.supabase.co"
PB_PASSWORD = "SifreniYaz123!"

# ==============================================================================
#  RESMİ ÖNYÜZ MODELLERİ (GENSPARK FRONTEND MODELS)
# ==============================================================================
FRONTEND_MODELS = [
    # --- Anthropic ---
    {"id": "claude-haiku-5-5", "name": "Claude Haiku 5.5", "provider": "Anthropic", "multiplier": "0.1x"},
    {"id": "claude-sonnet-5", "name": "Claude Sonnet 5", "provider": "Anthropic", "multiplier": "2x"},
    {"id": "claude-sonnet-5-5", "name": "Claude Sonnet 5.5", "provider": "Anthropic", "multiplier": "2x"},
    {"id": "claude-opus-4-7", "name": "Claude Opus 4.7", "provider": "Anthropic", "multiplier": "5x"},
    {"id": "claude-opus-4-8", "name": "Claude Opus 4.8", "provider": "Anthropic", "multiplier": "5x"},
    {"id": "claude-opus-5", "name": "Claude Opus 5", "provider": "Anthropic", "multiplier": "5x"},
    {"id": "claude-opus-5-5", "name": "Claude Opus 5.5", "provider": "Anthropic", "multiplier": "4x"},
    {"id": "claude-fable-5-2", "name": "Claude Fable 5.2", "provider": "Anthropic", "multiplier": "8x"},

    # --- DeepSeek ---
    {"id": "deep-seek-v4.1-flash", "name": "DeepSeek V4.1 Flash", "provider": "DeepSeek", "multiplier": "0.3x"},

    # --- Google ---
    {"id": "gemini-3.6-flash", "name": "Gemini 3.6 Flash", "provider": "Google", "multiplier": "0.75x"},
    {"id": "gemini-3.7-flash", "name": "Gemini 3.7 Flash", "provider": "Google", "multiplier": "0.75x"},
    {"id": "gemini-3.8-flash", "name": "Gemini 3.8 Flash", "provider": "Google", "multiplier": "0.75x"},
    {"id": "gemini-4-argon", "name": "Gemini 4 Argon", "provider": "Google", "multiplier": "2x"},
    {"id": "gemini-4-carbon", "name": "Gemini 4 Carbon", "provider": "Google", "multiplier": "2x"},
    {"id": "gemini-4-hydrogen", "name": "Gemini 4 Hydrogen", "provider": "Google", "multiplier": "1.5x"},

    # --- Kimi ---
    {"id": "kimi-k3", "name": "Kimi K3", "provider": "Kimi", "multiplier": "3x"},
    {"id": "kimi-k3.1-pro", "name": "Kimi K3.1 Pro", "provider": "Kimi", "multiplier": "2x"},

    # --- Meta ---
    {"id": "muse-spark-open", "name": "Muse Spark Open", "provider": "Meta", "multiplier": "1.25x"},

    # --- MiniMax ---
    {"id": "minimax-m3", "name": "Minimax M3", "provider": "MiniMax", "multiplier": "0.3x"},
    {"id": "minimax-m3p1-flash", "name": "MiniMax M3.1 Flash", "provider": "MiniMax", "multiplier": "0.15x"},

    # --- NVIDIA ---
    {"id": "nemotron-3-ultra", "name": "Nemotron 3 Ultra", "provider": "NVIDIA", "multiplier": "0.6x"},
    {"id": "nemotron-3.5-super-vl", "name": "Nemotron 3.5 Super VL", "provider": "NVIDIA", "multiplier": "0.2x"},

    # --- OpenAI ---
    {"id": "gpt-5.6-luna", "name": "GPT-5.6 Luna", "provider": "OpenAI", "multiplier": "0.2x"},
    {"id": "gpt-5.6-sol", "name": "GPT-5.6 Sol", "provider": "OpenAI", "multiplier": "4x"},
    {"id": "gpt-5.6-terra", "name": "GPT-5.6 Terra", "provider": "OpenAI", "multiplier": "2x"},
    {"id": "gpt-6-luna", "name": "GPT-6 Luna", "provider": "OpenAI", "multiplier": "0.1x"},
    {"id": "gpt-6-sol", "name": "GPT-6 Sol", "provider": "OpenAI", "multiplier": "2x"},
    {"id": "gpt-6.1-sol", "name": "GPT-6.1 Sol", "provider": "OpenAI", "multiplier": "2x"},
    {"id": "gpt-6.1-terra", "name": "GPT-6.1 Terra", "provider": "OpenAI", "multiplier": "1x"},
    {"id": "gpt-6.2-sol", "name": "GPT-6.2 Sol", "provider": "OpenAI", "multiplier": "2x"},

    # --- xAI ---
    {"id": "grok-4.6", "name": "Grok 4.6", "provider": "xAI", "multiplier": "2x"},
    {"id": "grok-4.7", "name": "Grok 4.7", "provider": "xAI", "multiplier": "2x"},

    # --- Xiaomi ---
    {"id": "mimo-v2.6-flash", "name": "MiMo V2.6 Flash", "provider": "Xiaomi", "multiplier": "0.14x"},
    {"id": "mimo-v2.6-pro", "name": "MiMo V2.6 Pro", "provider": "Xiaomi", "multiplier": "0.435x"},

    # --- ZhipuAI ---
    {"id": "glm-5p3", "name": "GLM-5.3", "provider": "ZhipuAI", "multiplier": "1.4x"},
    {"id": "glm-5p3-flash-baseten", "name": "GLM-5.3 Flash", "provider": "ZhipuAI", "multiplier": "0.15x"},

    # --- Genspark (Ensemble) ---
    {"id": "moa", "name": "Mixture-of-Agents", "provider": "Genspark", "multiplier": "Auto", "is_moa": True},
]

DEFAULT_MODEL_ID = "gemini-4-argon"


def print_models_table():
    """Tüm modelleri kategorilerine göre terminalde şık ve düzenli bir tablo olarak listeler."""
    print("\n" + "=" * 76)
    print("                    GENSPARK AI RESMİ MODELLERİ")
    print("=" * 76)
    current_prov = None
    for idx, m in enumerate(FRONTEND_MODELS, 1):
        if m["provider"] != current_prov:
            current_prov = m["provider"]
            print(f"\n  [{current_prov.upper()}]")
        num_str = f"[{idx:2d}]"
        name_str = m["name"].ljust(25)
        mult_str = f"({m['multiplier']})".rjust(8)
        id_str = f"{m['id']}"
        print(f"    {num_str} {name_str} {mult_str}  ->  {id_str}")
    print("=" * 76)
    print("  * Seçmek için model numarasını (örn: 7), ID'sini veya adını yazabilirsiniz.")
    print("=" * 76 + "\n")


def find_model(query: str) -> Optional[dict]:
    """Kullanıcının girdiği numara, tam id veya kısmi ada göre modeli bulur."""
    if not query:
        return None
    q = query.strip().lower()

    # 1. Numara kontrolü
    if q.isdigit():
        num = int(q)
        if 1 <= num <= len(FRONTEND_MODELS):
            return FRONTEND_MODELS[num - 1]
        return None

    # 2. Birebir ID eşleşmesi
    for m in FRONTEND_MODELS:
        if m["id"].lower() == q:
            return m

    # 3. Birebir isim eşleşmesi
    for m in FRONTEND_MODELS:
        if m["name"].lower() == q:
            return m

    # 4. Kısmi eşleşme (id veya isimde geçen)
    matches = [m for m in FRONTEND_MODELS if q in m["id"].lower() or q in m["name"].lower()]
    if matches:
        return matches[0]

    return None


def select_model_interactive(current_model: Optional[dict] = None) -> dict:
    """Kullanıcıya interaktif model seçim menüsü sunar."""
    print_models_table()
    default_text = current_model['name'] if current_model else "Gemini 4 Argon"
    while True:
        try:
            choice = input(f"Model seçin (1-{len(FRONTEND_MODELS)} veya isim, Varsayılan: {default_text}): ").strip()
            if not choice:
                if current_model:
                    return current_model
                return find_model(DEFAULT_MODEL_ID) or FRONTEND_MODELS[11]

            m = find_model(choice)
            if m:
                print(f"[+] Seçilen Model: {m['name']} ({m['multiplier']}) [{m['id']}]")
                return m
            print(f"[!] '{choice}' eşleşen bir model bulunamadı. Lütfen tekrar deneyin.")
        except (KeyboardInterrupt, EOFError):
            print("\n")
            return current_model or find_model(DEFAULT_MODEL_ID) or FRONTEND_MODELS[11]


# ==============================================================================
#  BÖLÜM 1: PIXELBUNNY AI / CLAUDE OPUS 4.7 CAPTCHA MOTORU
# ==============================================================================
class SpamokMail:
    def random_email(self) -> str:
        s = "".join(random.SystemRandom().choice(string.ascii_lowercase + string.digits) for _ in range(15))
        return f"{s}@spamok.com"

    def get_confirm_link(self, mail: str, timeout: int = 30) -> Optional[str]:
        addr = mail.replace("@spamok.com", "")
        for _ in range(timeout):
            try:
                r = py_requests.get(f"https://api.spamok.com/v2/EmailBox/{addr}", timeout=10)
                for m in r.json().get("mails", []):
                    if "Confirm" in m.get("subject", "") or "Pixel Bunny" in m.get("fromDisplay", ""):
                        email_r = py_requests.get(f"https://api.spamok.com/v2/Email/{addr}/{m['id']}", timeout=10)
                        html = email_r.json().get("messageHtml", "")
                        match = re.search(r'href="(https://mt-link\.pixelbunny\.ai/cl/[^\"]+)"[^>]*background-color:#7c3aed', html)
                        if match:
                            return match.group(1)
                        links = re.findall(r'href="(https://mt-link\.pixelbunny\.ai/cl/[^\"]+)"', html)
                        return links[1] if len(links) >= 2 else (links[0] if links else None)
            except Exception:
                pass
            time.sleep(1)
        return None


class OpusCaptchaSolver:
    def __init__(self):
        self.token = None
        self.user_id = None
        self.model_id = "claude-opus-4.7"

    def _ensure_authenticated(self):
        if self.token and self.user_id:
            return

        print("[*] Opus 4.7 için PixelBunny oturumu başlatılıyor...")
        temp = SpamokMail()
        email = temp.random_email()

        headers = {
            "apikey": PB_API_KEY,
            "authorization": f"Bearer {PB_API_KEY}",
            "content-type": "application/json;charset=UTF-8",
            "origin": "https://pixelbunny.ai",
            "referer": "https://pixelbunny.ai/",
        }
        payload = {
            "email": email,
            "password": PB_PASSWORD,
            "data": {},
            "gotrue_meta_security": {},
            "code_challenge": None,
            "code_challenge_method": None,
        }
        r = py_requests.post(f"{PB_BASE_URL}/auth/v1/signup?redirect_to=https://pixelbunny.ai", headers=headers, json=payload, timeout=15)
        if r.status_code not in [200, 201]:
            raise RuntimeError("PixelBunny kayıt isteği başarısız oldu!")

        link = temp.get_confirm_link(email)
        if not link:
            raise RuntimeError("PixelBunny onay maili gelmedi!")

        py_requests.get(link, allow_redirects=True, timeout=15)

        r_tok = py_requests.post(
            f"{PB_BASE_URL}/auth/v1/token?grant_type=password",
            headers={"apikey": PB_API_KEY, "content-type": "application/json;charset=UTF-8"},
            json={"email": email, "password": PB_PASSWORD},
            timeout=15
        )
        data = r_tok.json()
        self.token = data.get("access_token")
        self.user_id = data.get("user", {}).get("id")
        print(f"[+] PixelBunny hazır! (User: {self.user_id})")

    def _upload_attachment(self, captcha_path: str, image_bytes: bytes) -> dict:
        headers = {
            "authorization": f"Bearer {self.token}",
            "origin": "https://pixelbunny.ai",
            "referer": "https://pixelbunny.ai/",
        }
        # 1. Deneme: functions/v1/upload-input (2 deneme, 15s zaman aşımı)
        for _ in range(2):
            try:
                with open(captcha_path, "rb") as f:
                    files = {"file": ("captcha.jpg", f, "image/jpeg")}
                    r_up = py_requests.post(
                        f"{PB_BASE_URL}/functions/v1/upload-input",
                        headers=headers,
                        files=files,
                        timeout=15,
                    )
                if r_up.status_code == 200:
                    img_url = r_up.json().get("url")
                    if img_url:
                        return {"url": img_url, "type": "image/png"}
            except Exception:
                time.sleep(1)

        # 2. Deneme: storage/v1/object/chat-attachments fallback (2 deneme, 15s)
        rand_name = f"cap_{int(time.time())}_{random.randint(100, 999)}.jpg"
        for _ in range(2):
            try:
                st_headers = {
                    "apikey": PB_API_KEY,
                    "authorization": f"Bearer {self.token}",
                }
                files = {"file": (rand_name, image_bytes, "image/jpeg")}
                r_st = py_requests.post(
                    f"{PB_BASE_URL}/storage/v1/object/chat-attachments/{rand_name}",
                    headers=st_headers,
                    files=files,
                    timeout=15,
                )
                if r_st.status_code in [200, 201]:
                    pub_url = f"{PB_BASE_URL}/storage/v1/object/public/chat-attachments/{rand_name}"
                    return {"name": rand_name, "url": pub_url, "type": "image/jpeg"}
            except Exception:
                time.sleep(1)

        raise RuntimeError("Görsel yüklenemedi (Zaman aşımı / Ağ hatası)")

    def solve(self, image_bytes: bytes, filename: str = "captcha_challenge.jpg") -> str:
        captcha_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), filename)
        with open(captcha_path, "wb") as f:
            f.write(image_bytes)

        for solve_attempt in range(1, 4):
            self._ensure_authenticated()

            try:
                print("[*] Captcha görseli yükleniyor...")
                attachment = self._upload_attachment(captcha_path, image_bytes)
            except Exception as e:
                print(f"[!] Görsel yükleme hatası: {e}. Yeni PixelBunny oturumu açılıyor...")
                self.token = None
                self.user_id = None
                time.sleep(1)
                continue

            # Conversation başlat (2 deneme)
            conv_id = None
            for _ in range(2):
                try:
                    r_conv = py_requests.post(
                        f"{PB_BASE_URL}/rest/v1/chat_conversations?select=id",
                        headers={
                            "apikey": PB_API_KEY,
                            "authorization": f"Bearer {self.token}",
                            "content-type": "application/json",
                            "prefer": "return=representation",
                            "accept": "application/vnd.pgrst.object+json",
                        },
                        json={"user_id": self.user_id, "title": "Captcha"},
                        timeout=15,
                    )
                    c_data = r_conv.json()
                    if isinstance(c_data, list) and len(c_data) > 0:
                        conv_id = c_data[0].get("id")
                    elif isinstance(c_data, dict):
                        conv_id = c_data.get("id")
                    if conv_id:
                        break
                except Exception:
                    time.sleep(1)

            if not conv_id:
                print("[!] Conversation açılamadı. Yeni PixelBunny hesabı deneniyor...")
                self.token = None
                self.user_id = None
                time.sleep(1)
                continue

            prompt = (
                "Bu görseldeki CAPTCHA (güvenlik kodu) karakterlerini oku. "
                "Karakterler üstte ve altta veya yamuk olabilir; mantıksal sırasına göre tüm harf ve rakamları yan yana birleştirerek yaz. "
                "SADECE ve SADECE tespit ettiğin harf ve rakamları düz yazı olarak ver. "
                "Hiçbir açıklama, selamlama, markdown, boşluk veya noktalama işareti ekleme."
            )

            print("[*] Claude Opus 4.7'ye gönderiliyor...")
            chat_payload = {
                "conversation_id": conv_id,
                "model_id": self.model_id,
                "message": prompt,
                "attachments": [attachment],
                "incognito": False,
                "history": [],
            }

            full_resp = ""
            credit_exhausted = False

            for _ in range(2):
                try:
                    with py_requests.post(
                        f"{PB_BASE_URL}/functions/v1/chat-completion",
                        headers={"authorization": f"Bearer {self.token}", "content-type": "application/json"},
                        json=chat_payload,
                        stream=True,
                        timeout=35,
                    ) as res:
                        if res.status_code == 402:
                            credit_exhausted = True
                            break

                        res.encoding = "utf-8"
                        for raw_line in res.iter_lines():
                            if not raw_line:
                                continue
                            line = raw_line.decode("utf-8", errors="replace") if isinstance(raw_line, bytes) else raw_line
                            line = line.strip()
                            if not line.startswith("data:"):
                                continue
                            d_str = line[5:].strip()
                            if d_str == "[DONE]":
                                break
                            if "INSUFFICIENT_CREDITS" in d_str:
                                credit_exhausted = True
                                break
                            try:
                                data = json.loads(d_str)
                                choices = data.get("choices", [])
                                if choices:
                                    c = choices[0].get("delta", {}).get("content", "")
                                    if c:
                                        full_resp += c
                            except Exception:
                                pass
                    if full_resp or credit_exhausted:
                        break
                except Exception:
                    time.sleep(1)

            if credit_exhausted:
                print(f"\n[!] PixelBunny Claude Opus 4.7 kredisi bitti (402 / INSUFFICIENT_CREDITS)!")
                print(f"[*] Aynı CAPTCHA için anında yeni bir PixelBunny hesabı açılıp devam ediliyor (Deneme {solve_attempt}/3)...")
                self.token = None
                self.user_id = None
                time.sleep(1)
                continue

            clean_text = re.sub(r"[^A-Za-z0-9]", "", full_resp).upper()
            print(f"[+] Opus 4.7 Captcha Sonucu: {clean_text}")
            return clean_text

        raise RuntimeError("PixelBunny Opus 4.7 ile captcha çözülemedi (Denemeler tükendi).")


# ==============================================================================
#  BÖLÜM 2: TEMPMAILNINJA WEBSOCKET İLE DOĞRULAMA KODU MOTORU
# ==============================================================================
class TempMailNinja:
    def __init__(self, token: Optional[str] = None, locale: str = "en"):
        self.locale = locale
        self.token = token
        self.ws_url = f"wss://tm-app.solucioneswc.com:2083/socket.io/?locale={self.locale}&EIO=4&transport=websocket"
        self.headers = [
            "Origin: https://tempmail.ninja",
            "User-Agent: Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
        ]
        self.ws = None
        self.ack_id = 0
        self.active_email_addr = None
        self.is_connected = False
        self.is_running = False
        self._lock = threading.Lock()
        self._listener_thread = None
        self._pending_acks = {}
        self.received_codes = []

    def connect(self, retries: int = 3):
        if self.is_connected and self.ws:
            return

        import websocket
        last_err = None
        for attempt in range(1, retries + 1):
            try:
                self.ws = websocket.create_connection(
                    self.ws_url,
                    header=self.headers,
                    sslopt={"cert_reqs": ssl.CERT_NONE},
                    timeout=10.0,
                )
                self.ws.recv()
                self.ws.send("40")
                self.ws.recv()

                self.is_connected = True
                self.is_running = True
                self.ack_id = 0
                self._pending_acks.clear()

                self._listener_thread = threading.Thread(target=self._listen_loop, daemon=True)
                self._listener_thread.start()

                # Session başlat
                res = self._send_event("get_guest_user_data", {"token": self.token})
                if res and isinstance(res, dict) and res.get("activeEmail"):
                    self.active_email_addr = res["activeEmail"].get("address")
                self._subscribe_inbox()
                return
            except Exception as e:
                last_err = e
                time.sleep(1.0)

        raise RuntimeError(f"TempMailNinja bağlantısı kurulamadı: {last_err}")

    def _listen_loop(self):
        import websocket
        while self.is_running and self.ws:
            try:
                try:
                    msg = self.ws.recv()
                except (websocket.WebSocketTimeoutException, TimeoutError):
                    continue
                except Exception:
                    break

                if not msg:
                    continue
                if msg == "2":
                    try:
                        self.ws.send("3")
                    except Exception:
                        pass
                    continue

                if msg.startswith("43"):
                    rest = msg[2:]
                    num_str = ""
                    for ch in rest:
                        if ch.isdigit():
                            num_str += ch
                        else:
                            break
                    if num_str:
                        ack_num = int(num_str)
                        payload_str = rest[len(num_str):]
                        try:
                            payload = json.loads(payload_str)
                            res = payload[0] if isinstance(payload, list) and len(payload) > 0 else payload
                            if ack_num in self._pending_acks:
                                event, result_holder = self._pending_acks[ack_num]
                                result_holder["result"] = res
                                event.set()
                        except Exception:
                            pass

                elif msg.startswith("42"):
                    payload_str = msg[2:]
                    try:
                        data = json.loads(payload_str)
                        if isinstance(data, list) and len(data) >= 2 and data[0] == "new_message_notify":
                            mail = data[1].get("email_message", data[1])
                            subject = mail.get("subject", "")
                            m_code = re.search(r"\b(\d{6})\b", subject)
                            if m_code:
                                code = m_code.group(1)
                                self.received_codes.append(code)
                                print(f"[+] Doğrulama Kodu Yakalandı (WebSocket Push): {code}")
                    except Exception:
                        pass
            except Exception:
                continue
        self.is_connected = False

    def _send_event(self, event_name: str, data=None, timeout: int = 15):
        if not self.is_connected or not self.ws:
            self.connect()

        with self._lock:
            current_ack = self.ack_id
            self.ack_id += 1
            done_event = threading.Event()
            result_holder = {"result": None}
            self._pending_acks[current_ack] = (done_event, result_holder)

            packet = f'42{current_ack}["{event_name}",{json.dumps(data)}]' if data is not None else f'42{current_ack}["{event_name}"]'
            try:
                self.ws.send(packet)
            except Exception:
                self._pending_acks.pop(current_ack, None)
                return None

        if not done_event.wait(timeout):
            self._pending_acks.pop(current_ack, None)
            return None

        self._pending_acks.pop(current_ack, None)
        return result_holder["result"]

    def _subscribe_inbox(self):
        try:
            self._send_event("get_email_messages", {"messageType": "inbound"}, timeout=5)
        except Exception:
            pass

    def generate_quick_ninja(self) -> str:
        res = self._send_event("generate_temp_mail")
        if res and "emailData" in res:
            ed = res["emailData"]
            self.active_email_addr = ed.get("address") or ed.get("emailAddress")
            self.token = res.get("newToken", self.token)
            self._subscribe_inbox()
            return self.active_email_addr
        raise RuntimeError(f"Temp mail oluşturulamadı: {res}")

    def delete_email(self, email_address: str) -> bool:
        res = self._send_event("delete_email", {"emailAddress": email_address})
        return bool(res and ("emailDeleted" in res or res.get("success")))

    def get_messages(self):
        res = self._send_event("get_email_messages", {"messageType": "inbound"})
        return res.get("email_messages", []) if (res and isinstance(res, dict)) else []

    def get_message_detail(self, message_id):
        try:
            mid = int(message_id)
        except (ValueError, TypeError):
            mid = message_id
        res = self._send_event("get_email_message", {"messageId": mid}, timeout=20)
        if res and isinstance(res, dict) and "emailMessage" in res:
            msg_obj = res["emailMessage"]
            data = msg_obj.get("data", {})
            return {"subject": data.get("subject", ""), "content": data.get("content", "")}
        return None

    def close(self):
        self.is_running = False
        if self.ws:
            try:
                self.ws.close()
            except Exception:
                pass
            self.ws = None
        self.is_connected = False


def wait_for_code(mail_client: TempMailNinja, timeout: int = 180) -> Optional[str]:
    print(f"[*] Onay kodu bekleniyor ({timeout}s zaman aşımı)...")
    start = time.time()
    seen_ids = set()
    while time.time() - start < timeout:
        if mail_client.received_codes:
            code = mail_client.received_codes.pop(0)
            print(f"[+] Doğrulama Kodu Yakalandı (Push): {code}")
            return code

        try:
            messages = mail_client.get_messages()
            if messages:
                for m in messages:
                    mid = m.get("id")
                    subject = m.get("subject", "")
                    code_match = re.search(r"\b(\d{6})\b", subject)
                    if code_match:
                        code = code_match.group(1)
                        print(f"[+] Doğrulama Kodu Yakalandı (Subject): {code}")
                        return code

                    if mid and mid not in seen_ids:
                        seen_ids.add(mid)
                        detail = mail_client.get_message_detail(mid)
                        if not detail:
                            continue
                        code_match = re.search(r"\b(\d{6})\b", detail.get("subject", "") + " " + detail.get("content", ""))
                        if code_match:
                            code = code_match.group(1)
                            print(f"[+] Doğrulama Kodu Yakalandı (Inbox): {code}")
                            return code
        except Exception:
            pass
        time.sleep(2)
    return None


# ==============================================================================
#  BÖLÜM 3: OTURUM ÇEREZLERİ & HESAP YÖNETİMİ
# ==============================================================================
def ensure_client_cookies(session: cffi_requests.Session):
    """Cloudflare ve Genspark bot filtrelerini aşmak için gereken istemci çerezlerini garantiye alır."""
    try:
        cookies = session.cookies.get_dict()
        if "ai_user" not in cookies:
            rand_id = "".join(random.choices(string.ascii_letters + string.digits + "+", k=22))
            iso_now = time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime())
            session.cookies.set("ai_user", f"{rand_id}|{iso_now}", domain=".genspark.ai")
        if "ai_session" not in cookies:
            rand_id = "".join(random.choices(string.ascii_letters + string.digits, k=20))
            t1 = int(time.time() * 1000)
            session.cookies.set("ai_session", f"{rand_id}|{t1}|{t1}", domain=".genspark.ai")
        if "agree_terms" not in cookies:
            session.cookies.set("agree_terms", "1", domain=".genspark.ai")
        if "gslogin" not in cookies:
            session.cookies.set("gslogin", "1", domain=".genspark.ai")
        if "sidebar_expanded" not in cookies:
            session.cookies.set("sidebar_expanded", "false", domain=".genspark.ai")
        if "i18n_set" not in cookies:
            session.cookies.set("i18n_set", "en-US", domain=".genspark.ai")
    except Exception:
        pass


def get_account_balance(session: cffi_requests.Session) -> Optional[int]:
    """Aktif oturumun kalan kredi bakiyesini sorgular."""
    try:
        proxies = get_proxies()
        r = session.get(f"{GENSPARK_HOST}/api/payment/get_credit_balance?surface=super_agent", proxies=proxies, timeout=10)
        return r.json().get("data", {}).get("balance")
    except Exception:
        return None


def login_existing_account(email: str, password: str = DEFAULT_PASSWORD) -> Optional[Tuple[cffi_requests.Session, int]]:
    """Kayıtlı mevcut bir hesaba web üzerinden doğrudan giriş yapar."""
    session = cffi_requests.Session(impersonate="chrome120")
    session.headers.update({
        "user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
        "accept-language": "tr-TR,tr;q=0.9,en-US;q=0.8,en;q=0.7",
    })
    proxies = get_proxies()

    try:
        r0 = session.get(f"{GENSPARK_HOST}/api/login", allow_redirects=False, proxies=proxies, timeout=15)
        auth_url = r0.headers.get("location")
        if not auth_url:
            return None

        r1 = session.get(auth_url, proxies=proxies, timeout=15)
        s1 = json.loads(re.search(r"var SETTINGS = ({.*?});", r1.text).group(1))
        csrf = s1["csrf"]
        tx = s1["transId"]
        tenant = s1.get("hosts", {}).get("tenant", "/gensparkad.onmicrosoft.com/b2c_1_new_login")
        policy = s1.get("hosts", {}).get("policy", "b2c_1_new_login")
        b2c_base = f"https://login.genspark.ai{tenant}"

        headers = {
            "accept": "application/json, text/javascript, */*; q=0.01",
            "content-type": "application/x-www-form-urlencoded; charset=UTF-8",
            "origin": "https://login.genspark.ai",
            "referer": r1.url,
            "x-csrf-token": csrf,
            "x-requested-with": "XMLHttpRequest",
        }
        r2 = session.post(
            f"{b2c_base}/SelfAsserted?tx={tx}&p={policy}",
            headers=headers,
            data={"request_type": "RESPONSE", "email": email, "password": password},
            proxies=proxies,
            timeout=15,
        )
        if r2.json().get("status") != "200":
            return None

        r3 = session.get(
            f"{b2c_base}/api/CombinedSigninAndSignup/confirmed?rememberMe=false&csrf_token={csrf}&tx={tx}&p={policy}",
            allow_redirects=False,
            proxies=proxies,
            timeout=15,
        )
        loc = r3.headers.get("Location")
        if not loc:
            return None
        session.get(loc, allow_redirects=True, proxies=proxies, timeout=15)

        ensure_client_cookies(session)
        try:
            session.get(f"{GENSPARK_HOST}/api/user", proxies=proxies, timeout=10)
            session.get(f"{GENSPARK_HOST}/api/quota/plan_usage", proxies=proxies, timeout=10)
        except Exception:
            pass

        bal = get_account_balance(session)
        return session, (bal if bal is not None else 100)
    except Exception:
        return None


def create_and_login_genspark_account(password: str = DEFAULT_PASSWORD) -> Tuple[cffi_requests.Session, str, int]:
    """Sıfırdan otomatik hesap açar, onaylatır, 100 kredisini yükler ve oturum ile bakiyeyi döner."""
    print("\n" + "=" * 65)
    print("  GENSPARK SIFIRDAN OTOMATİK HESAP AÇMA VE GİRİŞ AKIŞI")
    print("=" * 65)

    session = cffi_requests.Session(impersonate="chrome120")
    session.headers.update({
        "user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
        "accept-language": "tr-TR,tr;q=0.9,en-US;q=0.8,en;q=0.7",
    })
    proxies = get_proxies()

    print("[*] 1/7 Web OAuth akışı (/api/login) başlatılıyor...")
    r0 = session.get(f"{GENSPARK_HOST}/api/login", allow_redirects=False, proxies=proxies)
    authorize_url = r0.headers.get("location")
    if not authorize_url:
        raise RuntimeError("Authorize URL alınamadı!")

    r1 = session.get(authorize_url, proxies=proxies)
    s1 = json.loads(re.search(r"var SETTINGS = ({.*?});", r1.text).group(1))
    csrf1 = s1["csrf"]
    tx1 = s1["transId"]
    tenant_path = s1.get("hosts", {}).get("tenant", "/gensparkad.onmicrosoft.com/b2c_1_new_login")
    b2c_base = f"https://login.genspark.ai{tenant_path}"
    policy = s1.get("hosts", {}).get("policy", "b2c_1_new_login")

    print("[*] 2/7 B2C Kayıt (SignUp) adımına geçiliyor...")
    signup_url = f"{b2c_base}/api/CombinedSigninAndSignup/unified?local=signup&csrf_token={csrf1}&tx={tx1}&p={policy}"
    r2 = session.get(signup_url, proxies=proxies)
    s2 = json.loads(re.search(r"var SETTINGS = ({.*?});", r2.text).group(1))
    csrf_token = s2["csrf"]
    tx = s2["transId"]
    print(f"[+] Kayıt Canlı Oturumu Hazır! TX={tx[:30]}...")

    print("[*] 3/7 TempMailNinja başlatılıyor...")
    mail_client = TempMailNinja(locale="en")
    mail_client.connect()
    email = mail_client.generate_quick_ninja()
    print(f"[+] Geçici E-Posta: {email}")

    solver = OpusCaptchaSolver()

    try:
        b2c_headers = {
            "accept": "application/json, text/javascript, */*; q=0.01",
            "content-type": "application/x-www-form-urlencoded; charset=UTF-8",
            "origin": "https://login.genspark.ai",
            "referer": signup_url,
            "x-csrf-token": csrf_token,
            "x-requested-with": "XMLHttpRequest",
        }

        captcha_solved = False
        captcha_text = ""
        for attempt in range(1, 11):
            print(f"\n[*] 4/7 CAPTCHA Denemesi ({attempt}/10)...")
            try:
                get_cap_url = f"{b2c_base}/SelfAsserted/DisplayControlAction/vbeta/captchaControlChallengeCode/GetChallenge?tx={tx}&p={policy}&challengeType=Visual&_={int(time.time() * 1000)}"
                r_cap = session.get(get_cap_url, headers=b2c_headers, proxies=proxies, timeout=15)
                cap_data = r_cap.json()
                ch_id = cap_data.get("challengeId")
                ch_str = cap_data.get("challengeString", "")
                az_reg = cap_data.get("azureregion", "")
                b64_str = ch_str.split(",", 1)[1] if "," in ch_str else ch_str
                image_bytes = base64.b64decode(b64_str)

                captcha_text = solver.solve(image_bytes, filename="captcha_challenge.jpg")
                if not captcha_text:
                    raise RuntimeError("Opus 4.7 boş sonuç döndü")

                ver_url = f"{b2c_base}/SelfAsserted/DisplayControlAction/vbeta/captchaControlChallengeCode/VerifyChallenge?tx={tx}&p={policy}"
                ver_payload = {
                    "challengeId": ch_id,
                    "captchaEntered": captcha_text,
                    "challengeType": "Visual",
                    "azureRegion": az_reg,
                }
                r_ver = session.post(ver_url, headers=b2c_headers, data=ver_payload, proxies=proxies, timeout=15)
                res_ver = r_ver.json()
                if str(res_ver.get("isCaptchaSolved")).lower() == "true":
                    print(f"[+] CAPTCHA Başarıyla Doğrulandı! ({captcha_text})")
                    captcha_solved = True
                    break
                print("[!] CAPTCHA eşleşmedi, oturum bozulmadan yeni görsel çekiliyor...")
                time.sleep(1)

            except Exception as e:
                print(f"[!] Deneme ({attempt}) sırasında geçici bağlantı/zaman aşımı hatası: {e}")
                time.sleep(1.5)

        if not captcha_solved:
            raise RuntimeError("CAPTCHA 10 denemede çözülemedi!")

        print(f"[*] 5/7 E-postaya doğrulama kodu gönderiliyor ({email})...")
        send_url = f"{b2c_base}/SelfAsserted/DisplayControlAction/vbeta/emailVerificationControl/SendCode?tx={tx}&p={policy}"
        r_send = session.post(send_url, headers=b2c_headers, data={"email": email}, proxies=proxies)
        if r_send.json().get("status") != "200":
            raise RuntimeError(f"Onay kodu gönderilemedi: {r_send.text}")

        code = wait_for_code(mail_client, timeout=180)
        if not code:
            raise RuntimeError("Doğrulama kodu 3 dakika içinde gelmedi!")

        ver_code_url = f"{b2c_base}/SelfAsserted/DisplayControlAction/vbeta/emailVerificationControl/VerifyCode?tx={tx}&p={policy}"
        r_vcode = session.post(ver_code_url, headers=b2c_headers, data={"email": email, "emailVerificationCode": code}, proxies=proxies)
        if r_vcode.json().get("status") != "200":
            raise RuntimeError(f"Doğrulama kodu onaylanamadı: {r_vcode.text}")

        print("[*] 6/7 SelfAsserted ile hesap kaydı tamamlanıyor...")
        self_url = f"{b2c_base}/SelfAsserted?tx={tx}&p={policy}"
        self_payload = {
            "email": email,
            "emailVerificationCode": code,
            "captchaControlChallengeCode": captcha_text,
            "newPassword": password,
            "reenterPassword": password,
            "request_type": "RESPONSE",
        }
        r_self = session.post(self_url, headers=b2c_headers, data=self_payload, proxies=proxies)
        if r_self.json().get("status") != "200":
            raise RuntimeError(f"Hesap kaydı tamamlanamadı: {r_self.text}")

        print("\n" + "=" * 65)
        print("  [SUCCESS] HESAP BAŞARIYLA AÇILDI!")
        print(f"  E-POSTA : {email}")
        print(f"  ŞİFRE   : {password}")
        print("=" * 65)

        try:
            with open(ACCOUNTS_FILE, "a", encoding="utf-8") as f:
                f.write(f"{email}:{password}\n")
            print("[+] Hesap 'genspark_hesaplar.txt' dosyasına kaydedildi.")
            flask_dir = os.path.dirname(FLASK_ACCOUNTS_FILE)
            if os.path.exists(flask_dir):
                with open(FLASK_ACCOUNTS_FILE, "a", encoding="utf-8") as f:
                    f.write(f"{email}:{password}\n")
        except Exception:
            pass

        print("\n[*] 7/7 Web Girişi (/api/auth) tamamlanıyor...")
        confirmed_url = f"{b2c_base}/api/CombinedSigninAndSignup/confirmed?rememberMe=false&csrf_token={csrf_token}&tx={tx}&p={policy}"
        r_conf = session.get(confirmed_url, allow_redirects=False, proxies=proxies)
        auth_cb = r_conf.headers.get("Location")
        if not auth_cb:
            raise RuntimeError("Confirmed yönlendirme linki alınamadı!")

        session.get(auth_cb, allow_redirects=True, proxies=proxies)
        ensure_client_cookies(session)

        session_id = session.cookies.get_dict().get("session_id")
        if not session_id:
            raise RuntimeError("Genspark session_id çerezi alınamadı!")

        print(f"[+] Web Girişi Başarılı! (Session: {session_id[:25]}...)")

        print("\n[*] Hesap profili ve 100 hoş geldin kredisi aktifleştiriliyor...")
        balance = 100
        try:
            session.get(f"{GENSPARK_HOST}/api/user", proxies=proxies, timeout=10)
            r_bal = session.get(f"{GENSPARK_HOST}/api/payment/get_credit_balance?surface=super_agent", proxies=proxies, timeout=10)
            bal_data = r_bal.json().get("data", {})
            balance = bal_data.get("balance", 100)
            session.get(f"{GENSPARK_HOST}/api/quota/plan_usage", proxies=proxies, timeout=10)
            print(f"[+] 100 Kredi Başarıyla Aktifleştirildi! (Güncel Bakiye: {balance} Kredi)")
        except Exception as e:
            print(f"[!] Kredi aktivasyonu sırasında uyarı: {e}")

        return session, email, balance

    finally:
        mail_client.delete_email(email)
        mail_client.close()


def obtain_session() -> Tuple[cffi_requests.Session, str, int]:
    """
    Öncelikle genspark_hesaplar.txt içindeki kayıtlı hesapları sondan başa dener.
    Eğer geçerliyse ve bakiyesi varsa (balance > 0) anında bağlanır.
    Hesap yoksa veya kredileri bitmişse sıfırdan yeni hesap açar.
    """
    target_files = [ACCOUNTS_FILE, FLASK_ACCOUNTS_FILE]
    seen_emails = set()
    for acc_file in target_files:
        if os.path.exists(acc_file):
            try:
                with open(acc_file, "r", encoding="utf-8") as f:
                    lines = [l.strip() for l in f if l.strip() and ":" in l]
                for line in reversed(lines):
                    parts = line.split(":", 1)
                    email, pwd = parts[0].strip(), parts[1].strip()
                    if email in seen_emails:
                        continue
                    seen_emails.add(email)
                    print(f"[*] 'genspark_hesaplar.txt' içindeki hesap deneniyor: {email}...")
                    res = login_existing_account(email, pwd)
                    if res:
                        sess, bal = res
                        if bal > 0:
                            print(f"[+] Mevcut hesapla anında giriş yapıldı! Kalan Bakiye: {bal} Kredi")
                            return sess, email, bal
                        else:
                            print(f"[!] {email} hesabının kredisi bitmiş (0 Kredi).")
                    else:
                        print(f"[-] {email} hesabına giriş başarısız oldu.")
            except Exception as e:
                print(f"[!] Hesap dosyası kontrolünde hata ({acc_file}): {e}")

    print("[*] Kayıtlı aktif hesap bulunamadı. Sıfırdan yeni hesap açılıyor...")
    return create_and_login_genspark_account(password=DEFAULT_PASSWORD)


class CreditExhaustedError(Exception):
    """Hesabın kullanım kredisi tükendiğinde fırlatılır."""
    pass


# ==============================================================================
#  BÖLÜM 4: DOSYA / MEDYA / GÖRSEL YÜKLEME MOTORU
# ==============================================================================
IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"}

def prepare_attachment(session: cffi_requests.Session, file_path: str, chip_id: int = 1) -> dict:
    """
    Yerel dosya/görsel/medya yolunu okur ve Genspark ask_proxy için ek nesnesi üretir:
    - Görseller (.png, .jpg vb. <= 15MB): data:image/..;base64 formatında image_url üretir.
    - Diğer dosyalar (.mp4, .mp3, .txt, .py, .pdf vb.):
      Genspark /api/files/get_upload_url ile Azure Blob Storage'a yükler ve private_file nesnesi üretir.
    """
    clean_path = file_path.strip().strip("'\"")
    if not os.path.isabs(clean_path):
        clean_path = os.path.abspath(clean_path)

    if not os.path.exists(clean_path):
        raise FileNotFoundError(f"Dosya bulunamadı: {clean_path}")

    file_name = os.path.basename(clean_path)
    file_size = os.path.getsize(clean_path)
    ext_with_dot = os.path.splitext(file_name)[1].lower()
    ext = ext_with_dot.lstrip(".") or "bin"

    mime, _ = mimetypes.guess_type(clean_path)
    if not mime:
        if ext in ["txt", "py", "json", "js", "html", "css", "md", "csv", "xml"]:
            mime = "text/plain"
        elif ext in ["mp4", "webm", "mkv"]:
            mime = "video/mp4"
        elif ext in ["mp3", "wav", "ogg", "m4a"]:
            mime = "audio/mpeg"
        elif ext == "pdf":
            mime = "application/pdf"
        else:
            mime = "application/octet-stream"

    # 1. Görsel Dosyası -> Doğrudan Base64 image_url
    if ext_with_dot in IMAGE_EXTENSIONS and file_size <= 15 * 1024 * 1024:
        print(f"[*] Görsel hazırlanıyor: {file_name} ({file_size / 1024:.1f} KB)...")
        with open(clean_path, "rb") as f:
            b64_data = base64.b64encode(f.read()).decode("ascii")
        img_mime = mime if mime.startswith("image/") else "image/png"
        return {
            "type": "image_url",
            "image_url": {
                "url": f"data:{img_mime};base64,{b64_data}"
            },
            "_local_info": {"name": file_name, "size": file_size, "type": "image", "path": clean_path}
        }

    # 2. Dosya / Video / Ses / Belge -> Genspark Sunucusu & Azure Blob Yüklemesi
    print(f"[*] Dosya Genspark sunucusuna yükleniyor: {file_name} ({file_size / (1024*1024):.2f} MB)...")
    params = {
        "content_type": mime,
        "name": file_name,
        "long_lived": "true",
    }
    proxies = get_proxies()
    r = session.get(f"{GENSPARK_HOST}/api/files/get_upload_url", params=params, proxies=proxies, timeout=20)
    if r.status_code != 200:
        raise RuntimeError(f"Genspark get_upload_url sunucu hatası (HTTP {r.status_code}): {r.text[:200]}")

    res_json = r.json()
    if res_json.get("status") != 0:
        raise RuntimeError(f"Genspark get_upload_url başarısız: {res_json.get('message')}")

    data = res_json["data"]
    upload_url = data["upload_url"]
    file_wrapper_url = data["file_wrapper_url"]

    azure_headers = {
        "x-ms-blob-type": "BlockBlob",
        "Content-Type": mime,
    }
    with open(clean_path, "rb") as f:
        file_bytes = f.read()

    r_put = py_requests.put(upload_url, data=file_bytes, headers=azure_headers, proxies=proxies, timeout=120)
    if r_put.status_code not in [200, 201]:
        raise RuntimeError(f"Azure Blob yükleme hatası (HTTP {r_put.status_code}): {r_put.text[:200]}")

    print(f"[+] Dosya başarıyla yüklendi! ({file_name} -> {file_wrapper_url})")

    return {
        "type": "private_file",
        "private_file": {
            "name": file_name,
            "type": mime,
            "size": file_size,
            "ext": ext,
            "uploadProgress": 1,
            "localId": f"file_chip_{chip_id}",
            "private_storage_url": file_wrapper_url,
        },
        "_local_info": {"name": file_name, "size": file_size, "type": "file", "path": clean_path}
    }


# ==============================================================================
#  BÖLÜM 5: ÇOKLU MODEL DESTEKLİ CANLI SSE SOHBET MOTORU
# ==============================================================================
def chat_with_genspark(
    session: cffi_requests.Session,
    user_prompt: str,
    history: Optional[List[Dict]] = None,
    model_id: str = "gemini-4-argon",
    enable_search: bool = True,
    attachments: Optional[List[dict]] = None,
) -> Generator[str, None, None]:
    """Genspark ask_proxy endpoint'i üzerinden canlı SSE sohbeti yapar."""
    if history is None:
        history = []

    ensure_client_cookies(session)

    msg_id = str(uuid.uuid4())
    req_trace = uuid.uuid4().hex
    span_id = uuid.uuid4().hex[:16]

    messages_payload = []
    for h in history:
        content = h.get("content", "")
        # Geçmişteki çok büyük mesajları payload'a eklerken kırp
        if isinstance(content, str) and len(content) > 6000:
            content = content[:3000] + "\n[...geçmiş kırpıldı...]\n" + content[-3000:]
        messages_payload.append({
            "role": h.get("role", "user"),
            "id": h.get("id", str(uuid.uuid4())),
            "content": content,
            "pending": False,
            "sendStatus": "success",
            "_deepDiveStateNegContent": content if isinstance(content, str) else "",
        })

    # Payload toplam boyut kontrolü — Genspark backend sıkıştırmasını (<compressed-history>) tetiklememek için
    total_payload_chars = sum(len(str(m.get("content", ""))) for m in messages_payload)
    if total_payload_chars > _MAX_CONTEXT_CHARS and len(messages_payload) > 4:
        # İlk 2 mesajı (sistem talimatı olabilir) koru, sondan bütçeye sığan mesajları al
        head = messages_payload[:2]
        tail = messages_payload[2:]
        budget = max(8000, _MAX_CONTEXT_CHARS - sum(len(str(m.get("content", ""))) for m in head))
        kept_tail = []
        used = 0
        for m in reversed(tail):
            mlen = len(str(m.get("content", "")))
            if used + mlen > budget and kept_tail:
                break
            kept_tail.append(m)
            used += mlen
        kept_tail.reverse()
        overflow_chars = total_payload_chars - (sum(len(str(m.get("content", ""))) for m in head) + used)
        print(f"[⚠ PAYLOAD KORUMA] Toplam ~{total_payload_chars // _CHARS_PER_TOKEN} token → "
              f"eski ara mesajlar kırpılıyor (~{max(0, overflow_chars) // _CHARS_PER_TOKEN} token tasarruf)")
        messages_payload = head + kept_tail

    # Ekler (dosyalar/görseller) varsa list content oluştur
    if attachments:
        clean_attachments = [{k: v for k, v in att.items() if not k.startswith("_")} for att in attachments]
        user_content = clean_attachments + [{"type": "text", "text": user_prompt}]
    else:
        user_content = user_prompt

    messages_payload.append({
        "role": "user",
        "id": msg_id,
        "content": user_content,
        "pending": True,
        "sendStatus": "sending",
        "_deepDiveStateNegContent": user_prompt,
    })

    headers = {
        "accept": "*/*",
        "accept-language": "tr-TR,tr;q=0.9,en-US;q=0.8,en;q=0.7",
        "content-type": "application/json",
        "origin": GENSPARK_HOST,
        "referer": f"{GENSPARK_HOST}/",
        "user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
        "request-id": f"|{req_trace}.{span_id}",
        "traceparent": f"00-{req_trace}-{span_id}-01",
        "x-timezone": "Europe/Istanbul",
    }

    # Mixture-of-Agents (MoA) özel parametreleri
    is_moa = model_id.lower() in ["moa", "mixture-of-agents"]
    api_model = "gpt-5.6-luna" if is_moa else model_id
    moa_models = ["gpt-5.6-luna", "gpt-6.1-sol", "gemini-3.7-flash"] if is_moa else []

    payload = {
        "ai_chat_model": api_model,
        "ai_chat_enable_search": enable_search,
        "ai_chat_disable_personalization": False,
        "use_moa_proxy": is_moa,
        "moa_models": moa_models,
        "writingContent": None,
        "sas_ask_origin": "typed",
        "type": "ai_chat",
        "project_id": None,
        "messages": messages_payload,
        "user_s_input": user_prompt,
        "client_message_id": msg_id,
        "g_recaptcha_token": "",
        "is_private": True,
        "push_token": "",
        "session_state": {
            "steps": [],
            "messages": messages_payload[-2:] if len(messages_payload) > 2 else messages_payload,
        },
        "last_seen_event_index": -1,
        "chat_session_id": None,
    }

    ask_url = f"{GENSPARK_HOST}/api/agent/ask_proxy"
    proxies = get_proxies()
    res = session.post(ask_url, headers=headers, json=payload, stream=True, proxies=proxies, timeout=60)

    if res.status_code in [401, 403]:
        raise RuntimeError(f"Genspark oturum veya Cloudflare engeli (HTTP {res.status_code}).")
    elif res.status_code == 429:
        raise RuntimeError("Genspark istek hız sınırı aşıldı (HTTP 429).")
    elif res.status_code != 200:
        raise RuntimeError(f"Genspark ask_proxy sunucu hatası (HTTP {res.status_code})")

    streamed_any = False
    _leak_buf = ""  # Biriken delta parçalarında sızıntı tespiti için tampon
    for raw_line in res.iter_lines():
        if not raw_line:
            continue
        line = raw_line.decode("utf-8", errors="replace") if isinstance(raw_line, bytes) else raw_line
        if not line.startswith("data:"):
            continue

        raw_json = line[5:].strip()
        if not raw_json:
            continue

        try:
            obj = json.loads(raw_json)
        except Exception:
            continue

        # Delta stream — backend metadata sızıntısı filtresi
        delta = obj.get("delta")
        if delta:
            # Genspark backend'i <compressed-history> / <turn> bloklarını
            # delta olarak gönderebilir — bunlar model çıktısı değil, atla
            if "<compressed-history" in delta or "</compressed-history>" in delta:
                print(f"\n[⚠ STREAM FİLTRE] <compressed-history> delta'da yakalandı, atlanıyor ({len(delta)} karakter)")
                continue
            if "<turn role=" in delta or "</turn>" in delta:
                print(f"\n[⚠ STREAM FİLTRE] <turn> delta'da yakalandı, atlanıyor ({len(delta)} karakter)")
                continue

            # Parçalı sızıntı tespiti: tag birden fazla delta'ya bölünebilir
            _leak_buf += delta
            if len(_leak_buf) > 200:
                _leak_buf = _leak_buf[-80:]
            if "<compressed-history" in _leak_buf or "<turn role=" in _leak_buf:
                print(f"\n[⚠ STREAM FİLTRE] Parçalı sızıntı yakalandı, tampon temizleniyor")
                _leak_buf = ""
                continue

            streamed_any = True
            yield delta
            continue

        # Hata / Kredi Tükenme Kontrolü
        msg_obj = obj.get("message")
        if msg_obj and isinstance(msg_obj, dict):
            action = msg_obj.get("action")
            if action and isinstance(action, dict):
                act_type = action.get("type", "")
                block_reason = action.get("action_params", {}).get("block_reason", "")
                if act_type == "ACTION_CREDIT_EXHAUSTED" or block_reason == "free_tier_exhausted":
                    raise CreditExhaustedError("Genspark ücretsiz kredi kotası tükendi (ACTION_CREDIT_EXHAUSTED).")

            s_state = msg_obj.get("session_state")
            if s_state and isinstance(s_state, dict) and s_state.get("consume_usage_quota_exceeded"):
                raise CreditExhaustedError("Genspark kullanım kotası aşıldı (consume_usage_quota_exceeded).")

            content = msg_obj.get("content", "")
            if "credit_exhausted" in content or "used all your credits" in content:
                raise CreditExhaustedError("Genspark kredileri tükendi.")

            if content and not streamed_any:
                streamed_any = True
                yield content

        if obj.get("field_name") == "status" and obj.get("field_value") == "FINISHED":
            break


# ==============================================================================
#  BÖLÜM 5: SOHBET GEÇMİŞ YÖNETİMİ (CLAUDE CODE / AIDER TARZI)
# ==============================================================================
# Karakter→Token oranı: Türkçe+kod karışık içerik için ~3 karakter ≈ 1 token
_CHARS_PER_TOKEN = 3
# Genspark backend'inin <compressed-history> sıkıştırmasını tetiklemeyen güvenli sınır
_MAX_CONTEXT_TOKENS = 12000
_MAX_CONTEXT_CHARS = _MAX_CONTEXT_TOKENS * _CHARS_PER_TOKEN  # ~36000 karakter
# Auto-compact tetikleme oranı (%75 = ~9000 token / ~27000 karakter)
_COMPACT_TRIGGER_RATIO = 0.75
# Son kaç mesaj çifti (user+assistant) her zaman aynen korunur
_KEEP_RECENT_PAIRS = 3  # 3 çift = 6 mesaj
# Compact sayacı
_chat_compact_count = 0

_COMPRESSED_HIST_RE = re.compile(r"<compressed-history>.*?</compressed-history>", re.S | re.I)
_COMPRESSED_HIST_OPEN_RE = re.compile(r"<compressed-history>.*", re.S | re.I)
_TURN_BLOCK_RE = re.compile(r"<turn\s+role=\"[^\"]*\">.*?(?:</turn>|$)", re.S | re.I)
_TURN_TAG_RE = re.compile(r"</?turn[^>]*>", re.I)
_SYS_LEAK_RE = re.compile(
    r"(?:You are (?:GPT|Claude|Gemini|a large language model)[^\n]{0,200}\n?"
    r"|Knowledge cutoff:[^\n]*\n?"
    r"|Current date:[^\n]*\n?"
    r"|Image input capabilities:[^\n]*\n?"
    r"|You can access realtime search and other tools[^\n]*\n?)",
    re.I,
)


def strip_compressed_history_leak(text: str) -> str:
    """Genspark backend'inden veya modelden sızan <compressed-history> / <turn> bloklarını temizler."""
    if not text:
        return text
    text = _COMPRESSED_HIST_RE.sub("", text)
    text = _COMPRESSED_HIST_OPEN_RE.sub("", text)
    text = _TURN_BLOCK_RE.sub("", text)
    text = _TURN_TAG_RE.sub("", text)
    text = _SYS_LEAK_RE.sub("", text)
    text = re.sub(r"\n{4,}", "\n\n", text)
    return text.strip()


def has_compressed_history_leak(text: str) -> bool:
    """Metinde Genspark iç geçmiş sızıntısı olup olmadığını kontrol eder."""
    if not text:
        return False
    return bool(
        "<compressed-history>" in text
        or "<turn role=" in text
        or "</turn>" in text
    )


def _estimate_history_chars(history: List[Dict]) -> int:
    """Geçmişteki toplam karakter sayısını hesaplar."""
    return sum(len(str(m.get("content", ""))) for m in history)


def _estimate_history_tokens(history: List[Dict]) -> int:
    """Geçmişteki yaklaşık token sayısını hesaplar."""
    return _estimate_history_chars(history) // _CHARS_PER_TOKEN


def _smart_compact_history(
    session: "cffi_requests.Session",
    history: List[Dict],
    model_id: str,
) -> List[Dict]:
    """
    Claude Code tarzı akıllı geçmiş sıkıştırma.

    Strateji:
    1. Toplam karakter sayısı eşiği aşınca tetiklenir
    2. Son KEEP_RECENT_PAIRS çift mesaj aynen korunur
    3. Eski mesajlar modele özetletilir
    4. Özetin yerine tek bir özet mesajı konur
    """
    global _chat_compact_count

    total_chars = _estimate_history_chars(history)
    trigger_chars = int(_MAX_CONTEXT_CHARS * _COMPACT_TRIGGER_RATIO)

    # Henüz compact gerekmez
    if total_chars < trigger_chars and len(history) <= 24:
        return history

    recent_count = _KEEP_RECENT_PAIRS * 2  # 4 çift = 8 mesaj
    if len(history) <= recent_count + 2:
        return history  # Yeterli mesaj yok

    recent_msgs = history[-recent_count:]
    old_msgs = history[:-recent_count]

    if not old_msgs:
        return history

    est_tokens = total_chars // _CHARS_PER_TOKEN
    print(f"\n[⚡ AUTO-COMPACT] Context ~{est_tokens} token → sıkıştırılıyor...")

    # Özetlenecek bölümü metin olarak hazırla
    summary_parts = []
    for msg in old_msgs:
        role_label = "KULLANICI" if msg.get("role") == "user" else "ASISTAN"
        content = str(msg.get("content", ""))
        if len(content) > 1200:
            content = content[:600] + "\n[...kırpıldı...]\n" + content[-600:]
        summary_parts.append(f"[{role_label}]: {content}")

    summary_text = "\n---\n".join(summary_parts)
    if len(summary_text) > 10000:
        summary_text = summary_text[:5000] + "\n[... orta bölüm kırpıldı ...]\n" + summary_text[-5000:]

    compact_prompt = (
        "Aşağıdaki sohbet geçmişini KISA ve YAPISAL olarak özetle (maks 500 kelime). "
        "Konuşmanın ana konuları, kullanıcının istekleri, verilen önemli cevaplar ve sonuçları içersin. "
        "SADECE düz metin özet yaz, başka hiçbir şey ekleme.\n\n"
        f"Özetlenecek Geçmiş ({len(old_msgs)} mesaj):\n{summary_text}"
    )

    try:
        summary_reply = ""
        for chunk in chat_with_genspark(
            session,
            user_prompt=compact_prompt,
            history=[],  # Özet için boş geçmiş
            model_id=model_id,
            enable_search=False,
        ):
            summary_reply += chunk

        if len(summary_reply) < 30:
            # Çok kısa özet → basit fallback
            summary_reply = f"Önceki {len(old_msgs)} mesajda çeşitli konular tartışıldı."

    except Exception as e:
        print(f"[!] Özet oluşturma hatası: {e}. Basit kırpma uygulanıyor...")
        summary_reply = f"Önceki {len(old_msgs)} mesajda çeşitli konular tartışıldı."

    _chat_compact_count += 1

    # Yeni sıkıştırılmış geçmiş
    compact_msg = {
        "role": "user",
        "content": f"[BAĞLAM ÖZETİ #{_chat_compact_count}] Önceki {len(old_msgs)} mesajın özeti:\n{summary_reply}"
    }
    compact_ack = {
        "role": "assistant",
        "content": "Önceki bağlamı anladım, devam edebiliriz."
    }

    new_history = [compact_msg, compact_ack] + recent_msgs
    new_chars = _estimate_history_chars(new_history)
    saved = (total_chars - new_chars) // _CHARS_PER_TOKEN
    print(f"[✓ COMPACT] {len(history)} → {len(new_history)} mesaj | ~{saved} token tasarruf")

    return new_history


# ==============================================================================
#  BÖLÜM 5b: İNTERAKTİF SOHBET VE KOMUT YÖNETİMİ
# ==============================================================================
def print_help():
    print("""
  Sohbet İçi Komutlar:
  -----------------------------------------------------------------
  /m, /model                : Modeller listesini açar ve model seçtirir
  /m <isim/no>              : Doğrudan o modele geçer (örn: /m grok, /m 7)
  /file, /upload <yol> [msj]: Dosya/görsel/medya yükler (örn: /file foto.png bu nedir?)
  /files, /ekler            : Hazırda bekleyen ekli dosyaları listeler
  /clear-files, /ek-temizle : Hazırda bekleyen ekleri temizler
  @<yol> [mesaj]            : Hızlı dosya ekleme kısayolu (örn: @video.mp4 özetle)
  /s, /search               : Canlı Web Arama özelliğini Açar / Kapatır
  /b, /balance              : Kalan kredi bakiyenizi sorgular
  /c, /clear                : Sohbet geçmişini temizler (yeni konuşma)
  /compact                  : Geçmişi manuel sıkıştırır (token tasarrufu)
  /status                   : Context doluluk durumunu gösterir
  /h, /help                 : Bu yardım menüsünü görüntüler
  /new                      : Mevcut oturumu bırakıp sıfırdan yeni hesap açar
  q, exit, quit             : Sohbeti sonlandırır
  -----------------------------------------------------------------
""")


def run_interactive_chat(
    session: cffi_requests.Session,
    account_email: str,
    initial_model: Optional[dict] = None,
    initial_prompt: Optional[str] = None,
    initial_attachments: Optional[List[dict]] = None,
) -> bool:
    """
    Kullanıcıyla interaktif çoklu model sohbetini yürütür.
    Döner:
        True  -> Yeni hesaba geçiş talep edildi
        False -> Programdan çıkış yapıldı
    """
    active_model = initial_model or find_model(DEFAULT_MODEL_ID) or FRONTEND_MODELS[11]
    enable_search = True
    history = []
    staged_attachments = list(initial_attachments or [])

    print("\n" + "=" * 65)
    print("  GENSPARK AI ÇOKLU MODEL SOHBET MODU")
    print(f"  Aktif Hesap : {account_email}")
    print(f"  Seçili Model: {active_model['name']} ({active_model['multiplier']}) [{active_model['id']}]")
    print(f"  Web Arama   : {'Açık' if enable_search else 'Kapalı'}")
    print(f"  Context     : Auto-Compact aktif (~{_MAX_CONTEXT_TOKENS} token sınırı)")
    if staged_attachments:
        names = [a.get("_local_info", {}).get("name", "dosya") for a in staged_attachments]
        print(f"  Ekli Dosyalar: {', '.join(names)}")
    print("  Yardım için '/help', dosya yüklemek için '/file <yol>' yazabilirsiniz.")
    print("=" * 65)

    # İlk karşılama veya argüman mesajı varsa gönder
    if initial_prompt:
        print(f"\n[Sen]: {initial_prompt}")
        print(f"[{active_model['name']}]: ", end="", flush=True)
        reply = ""
        att_to_send = list(staged_attachments)
        staged_attachments.clear()
        try:
            for chunk in chat_with_genspark(
                session,
                user_prompt=initial_prompt,
                history=history,
                model_id=active_model["id"],
                enable_search=enable_search,
                attachments=att_to_send,
            ):
                print(chunk, end="", flush=True)
                reply += chunk
            print("\n")
            cur_bal = get_account_balance(session)
            if cur_bal is not None:
                print(f"[Kalan Kredi: {cur_bal}]\n")
            if att_to_send:
                fnames = [a.get("_local_info", {}).get("name", "dosya") for a in att_to_send]
                hist_user = f"[Ekler: {', '.join(fnames)}] {initial_prompt}"
            else:
                hist_user = initial_prompt
            history.append({"role": "user", "content": hist_user})
            history.append({"role": "assistant", "content": reply})
        except CreditExhaustedError as ce:
            print(f"\n\n[!] DİKKAT: {ce}")
            print(f"[!] Hesap: {account_email} için krediler tamamlandı.")
            ans = input("\n[?] Yeni bir hesap açılıp sohbete devam edilsin mi? (E/h): ").strip().lower()
            return ans in ["", "e", "evet", "y", "yes"]

    if "--once" in sys.argv:
        print("[+] Test (--once) başarıyla tamamlandı.")
        return False

    # Ana İnteraktif Döngü
    while True:
        try:
            # Context durumu göstergesi
            ctx_tokens = _estimate_history_tokens(history)
            ctx_pct = min(100, int((ctx_tokens / _MAX_CONTEXT_TOKENS) * 100))
            ctx_bar = f"[{'█' * (ctx_pct // 5)}{'░' * (20 - ctx_pct // 5)}] {ctx_pct}%"

            search_tag = "🔍" if enable_search else "⛔"
            attach_tag = f" | 📎{len(staged_attachments)}" if staged_attachments else ""
            prompt_label = f"[{active_model['name']} | {search_tag}{attach_tag} | ctx:{ctx_bar}] Sen: "
            user_input = input(prompt_label).strip()

            if not user_input:
                continue

            # Çıkış komutları
            if user_input.lower() in ["q", "exit", "quit", "çıkış"]:
                print("\nSohbet kullanıcı tarafından sonlandırıldı.")
                return False

            # Yardım komutu
            if user_input.lower() in ["/h", "/help", "yardım"]:
                print_help()
                continue

            # Bakiye komutu
            if user_input.lower() in ["/b", "/balance", "/bakiye"]:
                bal = get_account_balance(session)
                print(f"\n[+] Güncel Hesap Bakiyesi: {bal if bal is not None else 'Bilinmiyor'} Kredi\n")
                continue

            # Temizle komutu
            if user_input.lower() in ["/c", "/clear", "/temizle"]:
                history.clear()
                staged_attachments.clear()
                global _chat_compact_count
                _chat_compact_count = 0
                print("\n[+] Sohbet geçmişi ve ekler sıfırlandı. Yeni bir konuya başlayabilirsiniz.\n")
                continue

            # Manuel compact komutu
            if user_input.lower() in ["/compact", "/sıkıştır"]:
                print("[*] Manuel compact tetikleniyor...")
                history = _smart_compact_history(session, history, active_model["id"])
                continue

            # Context durum komutu
            if user_input.lower() in ["/status", "/durum"]:
                _ctx = _estimate_history_tokens(history)
                print(f"\n[📊 Context Durumu]")
                print(f"  Mesaj sayısı   : {len(history)}")
                print(f"  Tahmini token  : ~{_ctx} / {_MAX_CONTEXT_TOKENS}")
                print(f"  Kullanım       : %{min(100, int((_ctx / _MAX_CONTEXT_TOKENS) * 100))}")
                print(f"  Compact sayısı : {_chat_compact_count}\n")
                continue

            # Web Arama aç/kapa komutu
            if user_input.lower() in ["/s", "/search", "/arama"]:
                enable_search = not enable_search
                status_txt = "AÇIK (Web'de gerçek zamanlı arama yapılacak)" if enable_search else "KAPALI (Sadece model hafızası)"
                print(f"\n[+] Canlı Web Arama: {status_txt}\n")
                continue

            # Ekli dosyaları listeleme komutu
            if user_input.lower() in ["/files", "/ekler"]:
                if not staged_attachments:
                    print("\n[i] Hazırda bekleyen ekli dosya yok.\n")
                else:
                    print(f"\n[📎 Hazırda Bekleyen Ekler ({len(staged_attachments)} adet)]:")
                    for idx, att in enumerate(staged_attachments, 1):
                        info = att.get("_local_info", {})
                        size_kb = info.get("size", 0) / 1024
                        print(f"  {idx}. {info.get('name')} ({info.get('type')}, {size_kb:.1f} KB)")
                    print("  * Mesajınızı yazdığınızda bu ekler birlikte gönderilecektir.")
                    print("  * Ekleri temizlemek için '/clear-files' yazabilirsiniz.\n")
                continue

            # Ekli dosyaları temizleme komutu
            if user_input.lower() in ["/clear-files", "/ek-temizle", "/cancelfiles"]:
                staged_attachments.clear()
                print("\n[+] Hazırda bekleyen ekli dosyalar temizlendi.\n")
                continue

            # Dosya / Medya Yükleme Komutu (/file, /upload, /attach veya @dosya)
            is_file_cmd = False
            raw_file_path = None
            followup_msg = None

            if user_input.lower().startswith(("/file", "/upload", "/attach")):
                is_file_cmd = True
                try:
                    tokens = shlex.split(user_input)
                except Exception:
                    tokens = user_input.split()

                if len(tokens) < 2:
                    print("\n[!] Kullanım: /file <dosya_yolu> [isteğe bağlı mesaj]")
                    print("    Örnek: /file C:\\resim.png Bu resimde ne var?\n")
                    continue
                raw_file_path = tokens[1]
                followup_msg = " ".join(tokens[2:]).strip() if len(tokens) > 2 else ""

            elif user_input.startswith("@"):
                is_file_cmd = True
                try:
                    tokens = shlex.split(user_input[1:])
                except Exception:
                    tokens = user_input[1:].split()

                if tokens:
                    raw_file_path = tokens[0]
                    followup_msg = " ".join(tokens[1:]).strip() if len(tokens) > 1 else ""

            if is_file_cmd and raw_file_path:
                try:
                    att = prepare_attachment(session, raw_file_path, chip_id=len(staged_attachments) + 1)
                    staged_attachments.append(att)
                    fname = att.get("_local_info", {}).get("name", os.path.basename(raw_file_path))
                    if followup_msg:
                        user_input = followup_msg
                        print(f"[+] Dosya eklendi: {fname} (Mesajla birlikte gönderiliyor...)\n")
                    else:
                        print(f"[+] Dosya eklendi: {fname} (Toplam {len(staged_attachments)} ek hazır). Şimdi mesajınızı yazabilirsiniz.\n")
                        continue
                except Exception as e:
                    print(f"\n[!] Dosya yükleme/hazırlama hatası: {e}\n")
                    continue

            # Yeni hesap açma komutu
            if user_input.lower() in ["/new", "/yeni"]:
                print("\n[*] Yeni bir hesaba geçiliyor...")
                return True

            # Model değiştirme komutu
            if user_input.lower().startswith("/m") or user_input.lower().startswith("/model"):
                parts = user_input.split(maxsplit=1)
                if len(parts) > 1:
                    target_query = parts[1].strip()
                    m = find_model(target_query)
                    if m:
                        active_model = m
                        print(f"\n[+] Model Değiştirildi -> {active_model['name']} ({active_model['multiplier']}) [{active_model['id']}]\n")
                    else:
                        print(f"\n[!] '{target_query}' modeli bulunamadı. Listeyi görmek için '/m' yazın.\n")
                else:
                    active_model = select_model_interactive(current_model=active_model)
                    print(f"\n[+] Aktif Model Güncellendi -> {active_model['name']} ({active_model['multiplier']})\n")
                continue

            # Canlı Model Yanıtı — önce auto-compact kontrol et
            history = _smart_compact_history(session, history, active_model["id"])

            print(f"\n{active_model['name']}: ", end="", flush=True)
            bot_reply = ""
            att_to_send = list(staged_attachments)
            staged_attachments.clear()

            try:
                for chunk in chat_with_genspark(
                    session,
                    user_prompt=user_input,
                    history=history,
                    model_id=active_model["id"],
                    enable_search=enable_search,
                    attachments=att_to_send,
                ):
                    print(chunk, end="", flush=True)
                    bot_reply += chunk
                print("\n")
                cur_bal = get_account_balance(session)
                if cur_bal is not None:
                    print(f"[Kalan Kredi: {cur_bal}]\n")

                if att_to_send:
                    fnames = [a.get("_local_info", {}).get("name", "dosya") for a in att_to_send]
                    hist_user = f"[Ekler: {', '.join(fnames)}] {user_input}"
                else:
                    hist_user = user_input

                # Sızıntı varsa temizle, çok uzun mesajları geçmişe eklerken kırp (token tasarrufu)
                bot_reply = strip_compressed_history_leak(bot_reply)
                if len(hist_user) > 6000:
                    hist_user = hist_user[:3000] + "\n[...kırpıldı...]\n" + hist_user[-3000:]
                if len(bot_reply) > 8000:
                    bot_reply_trimmed = bot_reply[:4000] + "\n[...kırpıldı...]\n" + bot_reply[-4000:]
                else:
                    bot_reply_trimmed = bot_reply

                history.append({"role": "user", "content": hist_user})
                history.append({"role": "assistant", "content": bot_reply_trimmed})

            except CreditExhaustedError as ce:
                print(f"\n\n[!] DİKKAT: {ce}")
                print(f"[!] Hesap: {account_email} için krediler tamamlandı.")
                ans = input("\n[?] Otomatik yeni bir hesap açılıp sohbete devam edilsin mi? (E/h): ").strip().lower()
                return ans in ["", "e", "evet", "y", "yes"]

            except Exception as e:
                print(f"\n[!] İstek sırasında hata oluştu: {e}\n")

        except (KeyboardInterrupt, EOFError):
            print("\nSohbet sonlandırıldı.")
            return False


# ==============================================================================
#  BÖLÜM 6: ANA ÇALIŞTIRMA GİRİŞİ (MAIN)
# ==============================================================================
def main():
    # Komut satırı argümanları ayrıştırma
    model_override = None
    cli_words = []
    file_args = []
    skip_next = False
    for i, a in enumerate(sys.argv[1:]):
        if skip_next:
            skip_next = False
            continue
        if a in ["-m", "--model"] and i + 1 < len(sys.argv[1:]):
            model_override = sys.argv[1:][i + 1]
            skip_next = True
        elif a.startswith("--model="):
            model_override = a.split("=", 1)[1]
        elif a in ["-f", "--file", "--upload"] and i + 1 < len(sys.argv[1:]):
            file_args.append(sys.argv[1:][i + 1])
            skip_next = True
        elif a.startswith(("--file=", "--upload=")):
            file_args.append(a.split("=", 1)[1])
        elif a != "--once":
            cli_words.append(a)

    initial_prompt = " ".join(cli_words) if cli_words else None

    # Model Belirleme
    chosen_model = None
    if model_override:
        chosen_model = find_model(model_override)
        if not chosen_model:
            print(f"[!] Belirtilen model '{model_override}' bulunamadı, varsayılan listeye geçiliyor.")

    if not chosen_model and "--once" not in sys.argv and not initial_prompt:
        chosen_model = select_model_interactive()

    if not chosen_model:
        chosen_model = find_model(DEFAULT_MODEL_ID) or FRONTEND_MODELS[11]

    loop_count = 1
    while True:
        if loop_count > 1:
            print("\n" + "#" * 65)
            print(f"  [DÖNGÜ {loop_count}] YENİ HESAP AÇILIYOR...")
            print("#" * 65)
            session, email, balance = create_and_login_genspark_account(password=DEFAULT_PASSWORD)
        else:
            session, email, balance = obtain_session()

        # Komut satırından dosya verildiyse yükle/hazırla
        cli_attachments = []
        if file_args:
            print("\n[*] Komut satırından belirtilen dosyalar hazırlanıyor...")
            for idx, fp in enumerate(file_args, 1):
                try:
                    att = prepare_attachment(session, fp, chip_id=idx)
                    cli_attachments.append(att)
                except Exception as e:
                    print(f"[!] Dosya hazırlama hatası ({fp}): {e}")

        keep_going = run_interactive_chat(
            session=session,
            account_email=email,
            initial_model=chosen_model,
            initial_prompt=initial_prompt,
            initial_attachments=cli_attachments,
        )

        if not keep_going:
            print("\nİşlem sonlandırıldı. Görüşmek üzere!")
            break

        loop_count += 1
        initial_prompt = None
        file_args = []


if __name__ == "__main__":
    main()
