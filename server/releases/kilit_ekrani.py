#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
TAHTA KİLİT (Etkileşimli Tahta Kilit Uygulaması) — v1.1
Geliştirici: MERCAN ROBOTİK (mercanrobotik)
Pardus ETAP üzerinde tam ekran kiosk kilidi, dinamik QR kod, dokunmatik PIN
ve mavi ışıklı müdür duyuru bandını yönetir.
"""

import sys
import os
import time
import json
import re
import configparser
import asyncio
import hashlib
import hmac
import uuid
import subprocess
import webbrowser
from urllib.parse import urlparse
from datetime import datetime
import qrcode
from PIL import Image, ImageDraw

try:
    import websockets
except ImportError:
    websockets = None

from PyQt6.QtCore import Qt, QTimer, QThread, pyqtSignal, QTime, QDate, QProcess, QEvent, QRectF, QPointF, QLockFile, QStandardPaths
from PyQt6.QtGui import QRegion
from PyQt6.QtGui import (
    QFont, QPixmap, QImage, QKeyEvent, QColor, QIcon,
    QPainter, QPainterPath, QLinearGradient, QRadialGradient, QPen, QBrush, QFontMetrics
)
from PyQt6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
    QLabel, QPushButton, QGridLayout, QLineEdit, QDialog, QInputDialog,
    QMessageBox, QFrame, QGraphicsDropShadowEffect, QProgressBar, QSizePolicy
)

APP_NAME = "Tahta Kilit"
APP_SUBTITLE = "Etkileşimli Tahta Kilit Uygulaması"
DEVELOPER_NAME = "MERCAN ROBOTİK"
APP_VERSION = "v0.12.1"
DEFAULT_SCHOOL_NAME = "T.C. MİLLÎ EĞİTİM BAKANLIĞI — ETKİLEŞİMLİ TAHTA SİSTEMİ"
DEFAULT_TEACHER_PIN = "1234"

SAFE_APT_PACKAGE_RE = re.compile(r"^[a-z0-9][a-z0-9+.\-]{0,63}$")
DANGEROUS_CMD_PATTERNS = [
    re.compile(r"\brm\s+-[a-zA-Z]*r[a-zA-Z]*f|\brm\s+-[a-zA-Z]*f[a-zA-Z]*r", re.IGNORECASE),
    re.compile(r"\bmkfs(\.[a-z0-9]+)?\b", re.IGNORECASE),
    re.compile(r"\bdd\s+if=", re.IGNORECASE),
    re.compile(r":\(\)\s*\{"),
    re.compile(r"/etc/shadow|/etc/sudoers", re.IGNORECASE),
    re.compile(r"\bchmod\s+-R\s+777\s+/|\bchown\s+-R\s+.*\s+/\s*$", re.IGNORECASE),
    re.compile(r">\s*/dev/(sd|nvme|hd|vd|mmcblk)", re.IGNORECASE),
    re.compile(r"(curl|wget)\b.*\|\s*(ba)?sh\b", re.IGNORECASE),
    re.compile(r"\b(sudo|su|passwd|visudo|chpasswd)\b", re.IGNORECASE),
    re.compile(r"\b(shutdown|poweroff|halt)\b|\binit\s+[06]\b", re.IGNORECASE),
]


def is_dangerous_command(cmd: str) -> bool:
    """Tehlikeli sistem/kabuk komutlarını istemci tarafında da engeller."""
    text = (cmd or "").strip()
    if not text:
        return True
    return any(pat.search(text) for pat in DANGEROUS_CMD_PATTERNS)

# Platforma duyarlı kalıcı ayar dizinleri
if sys.platform == "win32":
    WIN_PROGRAMDATA = os.environ.get("ProgramData", "C:\\ProgramData")
    WIN_APPDATA = os.environ.get("APPDATA", os.path.expanduser("~\\AppData\\Roaming"))
    SYSTEM_CONFIG_DIR = os.path.join(WIN_PROGRAMDATA, "TahtaKilit")
    USER_CONFIG_DIR = os.path.join(WIN_APPDATA, "TahtaKilit")
else:
    SYSTEM_CONFIG_DIR = "/etc/etap-smartlock"
    USER_CONFIG_DIR = os.path.expanduser("~/.config/etap-smartlock")

SYSTEM_CONFIG_PATH = os.path.join(SYSTEM_CONFIG_DIR, "config.ini")
USER_CONFIG_PATH = os.path.join(USER_CONFIG_DIR, "config.ini")

# PyInstaller tek parça .exe veya standart .py çalışma dizini
if getattr(sys, "frozen", False):
    BASE_DIR = getattr(sys, "_MEIPASS", os.path.dirname(sys.executable))
    EXE_DIR = os.path.dirname(sys.executable)
else:
    BASE_DIR = os.path.dirname(os.path.abspath(__file__))
    EXE_DIR = BASE_DIR

LOCAL_CONFIG_PATH = os.path.join(EXE_DIR, "config.ini")


def get_asset_path(filename: str) -> str:
    """Görsel ve ikon dosyalarının tam yolunu döner (PyInstaller, Pardus /opt ve Windows uyumlu)."""
    candidates = [
        os.path.join(BASE_DIR, "assets", filename),
        os.path.join(EXE_DIR, "assets", filename),
        os.path.join("/opt/etap-smartlock/assets", filename),
        os.path.join(os.environ.get("ProgramFiles", "C:\\Program Files"), "Tahta Kilit", "assets", filename) if sys.platform == "win32" else "",
    ]
    for c in candidates:
        if c and os.path.exists(c):
            return c
    return os.path.join(BASE_DIR, "assets", filename)


class LocalLockoutGuard:
    """Yerel yönetici doğrulama ekranları için kaba kuvvet deneme sınırı uygular (3 hata: 30 sn, 5 hata: 180 sn)."""
    def __init__(self):
        self.failed_attempts = 0
        self.lockout_until = 0.0

    def remaining_seconds(self, now: float = None) -> int:
        curr = time.time() if now is None else float(now)
        if self.lockout_until > curr:
            return max(1, int(self.lockout_until - curr))
        return 0

    def is_locked(self, now: float = None) -> bool:
        return self.remaining_seconds(now=now) > 0

    def record_failure(self, now: float = None) -> int:
        curr = time.time() if now is None else float(now)
        self.failed_attempts += 1
        if self.failed_attempts >= 5:
            self.lockout_until = curr + 180
            return 180
        if self.failed_attempts >= 3:
            self.lockout_until = curr + 30
            return 30
        return 0

    def record_success(self):
        self.failed_attempts = 0
        self.lockout_until = 0.0


def hash_local_secret(plain: str) -> str:
    """Yerel PIN ve yönetici şifrelerini config.ini içinde geri döndürülemez SHA-256 özete çevirir."""
    clean = (plain or "").strip()
    if clean.startswith("sha256$") and len(clean) == 71:
        return clean
    digest = hashlib.sha256(f"etap-local-v1:{clean}".encode("utf-8")).hexdigest()
    return f"sha256${digest}"


def verify_local_secret(entered: str, stored: str) -> bool:
    """Girilen PIN/şifreyi hash veya geriye dönük düz metin kayıtla sabit zamanlı doğrular."""
    clean_entered = (entered or "").strip()
    clean_stored = (stored or "").strip()
    if not clean_entered or not clean_stored:
        return False
    if clean_stored.startswith("sha256$"):
        return hmac.compare_digest(hash_local_secret(clean_entered), clean_stored)
    return hmac.compare_digest(clean_entered, clean_stored)


def get_config_search_paths():
    """Tüm olası konfigürasyon yollarını öncelik sırasıyla döner."""
    return [
        USER_CONFIG_PATH,
        SYSTEM_CONFIG_PATH,
        LOCAL_CONFIG_PATH
    ]


def load_config():
    config = configparser.ConfigParser()

    existing_paths = [p for p in get_config_search_paths() if os.path.exists(p)]
    if existing_paths:
        existing_paths.sort(key=lambda p: os.path.getmtime(p), reverse=True)
        for p in existing_paths:
            try:
                config.read(p, encoding="utf-8")
                print(f"[CONFIG] En guncel dosyadan yuklendi: {p}")
                break
            except Exception as e:
                print(f"[CONFIG] Okuma hatasi [{p}]: {e}")

    if "GENEL" not in config:
        config["GENEL"] = {}

    default_tpin_hash = hash_local_secret(DEFAULT_TEACHER_PIN)
    def _is_default_tpin(val: str) -> bool:
        return (not val) or val in (DEFAULT_TEACHER_PIN, default_tpin_hash)

    # En yeni dosya varsayılan kurum adı veya PIN taşıyorsa (örn. paket güncellemesi sonrası),
    # diğer kalıcı ayar dosyalarındaki özelleştirilmiş değerleri koru
    curr_school = str(config["GENEL"].get("okul_adi", "")).strip()
    curr_tpin = str(config["GENEL"].get("ogretmen_pin", "")).strip()
    if len(existing_paths) > 1 and (
        not curr_school or curr_school == DEFAULT_SCHOOL_NAME
        or _is_default_tpin(curr_tpin)
    ):
        for p in existing_paths[1:]:
            alt_cfg = configparser.ConfigParser()
            try:
                alt_cfg.read(p, encoding="utf-8")
                if "GENEL" not in alt_cfg:
                    continue
                alt_school = str(alt_cfg["GENEL"].get("okul_adi", "")).strip()
                if (not curr_school or curr_school == DEFAULT_SCHOOL_NAME) and alt_school and alt_school != DEFAULT_SCHOOL_NAME:
                    config["GENEL"]["okul_adi"] = alt_school
                    curr_school = alt_school
                    print(f"[CONFIG] Ozellestirilmis kurum adi korundu [{p}]: {alt_school}")
                alt_tpin = str(alt_cfg["GENEL"].get("ogretmen_pin", "")).strip()
                if _is_default_tpin(curr_tpin) and not _is_default_tpin(alt_tpin):
                    config["GENEL"]["ogretmen_pin"] = alt_tpin
                    curr_tpin = alt_tpin
                    print(f"[CONFIG] Ozellestirilmis ogretmen PIN korundu [{p}]")
            except Exception:
                pass

    defaults = {
        "sinif_adi": "9-A",
        "okul_adi": DEFAULT_SCHOOL_NAME,
        "sunucu_ws_url": "wss://etap-smaart-lock.onrender.com/ws/board/",
        "ogretmen_pin": hash_local_secret(DEFAULT_TEACHER_PIN),
        "yonetici_sifre": hash_local_secret("admin123"),
        "cihaz_id": "",
        "hardware_elements": "",
        "tahta_anahtar": "",
        "totp_secret": ""
    }
    for k, v in defaults.items():
        if k not in config["GENEL"] or not str(config["GENEL"][k]).strip():
            config["GENEL"][k] = v

    # Eski sürümlerden kalan düz metin şifreleri SHA-256 özetine yükselt
    migrated_plain = False
    for secret_key in ("ogretmen_pin", "yonetici_sifre"):
        val = str(config["GENEL"].get(secret_key, "")).strip()
        if val and not (val.startswith("sha256$") and len(val) == 71):
            config["GENEL"][secret_key] = hash_local_secret(val)
            migrated_plain = True

    if migrated_plain and existing_paths:
        try:
            save_config(config)
        except Exception:
            pass

    return config


# -------------------------------------------------------------
# 🛡️ Donanım Tabanlı Kimlik ve Klon Koruma (Anti-Cloning)
# -------------------------------------------------------------
BLACKLISTED_DEVICE_IDS = {"etap-57435795"}


def get_hardware_fingerprint_info():
    """
    Fiziksel donanıma özgü (disk klonlansa bile her tahtada farklı olan) bileşenleri toplar:
    1. Fiziksel Ağ Arayüzleri (MAC adresleri) - Gerçek PCI/USB aygıtları öncelikli
    2. Python uuid.getnode (Sistem 48-bit MAC donanım adresi)
    3. BIOS / Anakart UUID ve Seri Numaraları (Linux DMI sysfs)
    4. Windows MachineGuid (Windows test ortamları için)
    
    Dönüş:
    (primary_dev_id, list_of_hardware_elements, signature_hash)
    """
    elements = []
    macs = []

    # 1. Linux sysfs: Gerçek fiziksel ağ kartlarının MAC adresleri (/sys/class/net/*)
    net_dir = "/sys/class/net"
    if os.path.isdir(net_dir):
        try:
            for iface in sorted(os.listdir(net_dir)):
                # Sanal ve döngüsel ağ kartlarını atla
                if iface.startswith(("lo", "docker", "veth", "br-", "virbr", "tun", "tap", "wg", "dummy")):
                    continue
                iface_dir = os.path.join(net_dir, iface)
                addr_file = os.path.join(iface_dir, "address")
                if os.path.isfile(addr_file):
                    try:
                        with open(addr_file, "r", encoding="utf-8") as f:
                            mac = f.read().strip().lower()
                        if mac and mac not in ("00:00:00:00:00:00", "ff:ff:ff:ff:ff:ff") and len(mac.split(":")) == 6:
                            # 'device' symlink varsa bu gerçek bir anakart/PCI/USB aygıtıdır
                            is_phys = os.path.exists(os.path.join(iface_dir, "device"))
                            elements.append(f"MAC:{iface}:{mac}")
                            macs.append((is_phys, iface, mac))
                    except Exception:
                        pass
        except Exception:
            pass

    # 2. Standart uuid.getnode (Platformlar arası kararlı MAC)
    try:
        node = uuid.getnode()
        node_mac = ':'.join(f'{(node >> i) & 0xff:02x}' for i in range(40, -8, -8)).lower()
        if node_mac and node_mac not in ("00:00:00:00:00:00", "ff:ff:ff:ff:ff:ff"):
            elements.append(f"NODE_MAC:{node_mac}")
            if not macs:
                macs.append((True, "node", node_mac))
    except Exception:
        pass

    # 3. Linux DMI / BIOS / Anakart Seri No ve UUID (Pardus ETAP)
    dmi_files = [
        ("dmi_uuid", "/sys/class/dmi/id/product_uuid"),
        ("dmi_prod_serial", "/sys/class/dmi/id/product_serial"),
        ("dmi_board_serial", "/sys/class/dmi/id/board_serial")
    ]
    for key, path in dmi_files:
        if os.path.isfile(path):
            try:
                with open(path, "r", encoding="utf-8") as f:
                    val = f.read().strip()
                if val and val.lower() not in ("none", "default string", "to be filled by o.e.m.", "0", "empty"):
                    elements.append(f"{key}:{val}")
            except Exception:
                pass

    # 4. Windows MachineGuid (Windows geliştirme ortamı testi için)
    if sys.platform == "win32":
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Cryptography") as k:
                guid, _ = winreg.QueryValueEx(k, "MachineGuid")
                if guid:
                    elements.append(f"WIN_GUID:{guid}")
        except Exception:
            pass

    # Öncelikli donanım belirteci: Gerçek fiziksel donanım MAC adresi
    macs.sort(key=lambda x: (not x[0], x[1]))
    if macs:
        primary_token = macs[0][2]
    elif elements:
        primary_token = elements[0]
    else:
        # Son çare: Rastgele kalıcı token
        primary_token = str(uuid.uuid4())
        elements.append(f"FALLBACK:{primary_token}")

    full_signature = "|".join(elements)
    sig_hash = hashlib.sha256(full_signature.encode("utf-8")).hexdigest()
    dev_hash = hashlib.sha256(f"ETAP-{primary_token}".encode("utf-8")).hexdigest()[:8]
    dev_id = f"etap-{dev_hash}"

    return dev_id, elements, sig_hash


def get_device_id(config, force_regenerate=False):
    """
    Her tahta için fiziksel donanıma bağlı, benzersiz ve kalıcı cihaz kimliğini döner.
    
    🛡️ Klon Koruma (Anti-Cloning):
    - Aynı disk imajı 50 tahtaya klonlansa bile, her tahtanın fiziksel ağ kartı (MAC)
      farklı olduğu için klonlama anında tespit edilir ve tahtaya benzersiz yeni bir ID atanır.
    - Eski sürümlerden veya imajdan kalan çakışan 'etap-57435795' ID'si anında temizlenir ve yenilenir.
    """
    if "GENEL" not in config:
        config["GENEL"] = {}

    curr_id, elements, curr_sig_hash = get_hardware_fingerprint_info()
    saved_id = config.get("GENEL", "cihaz_id", fallback="").strip()
    saved_hw_elements = config.get("GENEL", "hardware_elements", fallback="").strip()

    # 1. Eski çakışan ID kontrolü veya boş ID
    is_blacklisted = (saved_id in BLACKLISTED_DEVICE_IDS) or (not saved_id)

    # 2. Klonlama tespiti:
    # Kayıtlı bir donanım listesi varsa ve mevcut donanımların HİÇBİRİ ile eşleşmiyorsa,
    # bu disk imajı başka bir fiziksel tahtaya klonlanmış demektir!
    is_clone_detected = False
    if saved_hw_elements and not is_blacklisted and not force_regenerate:
        saved_elem_set = set(e.strip() for e in saved_hw_elements.split(",") if e.strip())
        curr_elem_set = set(elements)
        if not (saved_elem_set & curr_elem_set):
            is_clone_detected = True
            print(f"[ANTI-CLONE] ⚠️ Klon disk imajı tespit edildi! Eski Tahta ID: '{saved_id}' iptal ediliyor.")

    if is_blacklisted or is_clone_detected or force_regenerate:
        final_id = curr_id
        config.set("GENEL", "cihaz_id", final_id)
        config.set("GENEL", "hardware_elements", ",".join(elements))
        save_config(config)
        print(f"[DONANIM] Benzersiz cihaz kimliği oluşturuldu ve kaydedildi: {final_id}")
        return final_id

    # Normal durum: Aynı fiziksel tahtada yeniden başlatma
    # hardware_elements henüz yazılmamışsa kaydet
    if not saved_hw_elements:
        config.set("GENEL", "hardware_elements", ",".join(elements))
        save_config(config)

    return saved_id


def save_config(config):
    """
    Ayarları kalıcı olarak TÜM erişilebilir konfigürasyon yollarına (/etc, ~/.config, yerel) kaydeder.
    Böylece tahta yeniden başlatılsa bile yeni isim ve okul adı asla kaybolmaz; şifreler daima hashli saklanır.
    """
    if "GENEL" in config:
        for secret_key in ("ogretmen_pin", "yonetici_sifre"):
            raw_val = str(config["GENEL"].get(secret_key, "")).strip()
            if raw_val and not (raw_val.startswith("sha256$") and len(raw_val) == 71):
                config["GENEL"][secret_key] = hash_local_secret(raw_val)

    saved_any = False
    target_paths = [
        SYSTEM_CONFIG_PATH,
        USER_CONFIG_PATH,
        LOCAL_CONFIG_PATH
    ]

    for p in target_paths:
        try:
            d = os.path.dirname(p)
            if d and not os.path.exists(d):
                os.makedirs(d, exist_ok=True)
            with open(p, "w", encoding="utf-8") as f:
                config.write(f)
            try:
                os.chmod(p, 0o600)
            except Exception:
                pass
            saved_any = True
            print(f"[CONFIG] Kaydedildi: {p}")
        except Exception:
            pass

    return saved_any


# -------------------------------------------------------------
# 📡 Arka Plan WebSocket İstemci İş Parçacığı (Thread)
# -------------------------------------------------------------
class WebSocketClientThread(QThread):
    signal_status = pyqtSignal(bool)           # True = Çevrimiçi, False = Çevrimdışı
    signal_command = pyqtSignal(dict)          # Sunucudan gelen kilit/duyuru komutları

    def __init__(self, ws_url: str, device_id: str, board_name: str, school_name: str = "", board_key: str = ""):
        super().__init__()
        self.raw_ws_url = ws_url.rstrip("/")
        self.device_id = device_id
        self.board_name = board_name
        self.school_name = (school_name or "").strip()
        self.board_key = (board_key or "").strip()
        self.running = True
        self.ws = None
        self.loop = None
        self._build_url()

    def _build_url(self):
        import urllib.parse
        encoded_name = urllib.parse.quote(self.board_name)
        encoded_ver = urllib.parse.quote(APP_VERSION)
        encoded_school = urllib.parse.quote(self.school_name or "")
        url = (
            f"{self.raw_ws_url}/{self.device_id}"
            f"?name={encoded_name}&version={encoded_ver}&school_name={encoded_school}"
        )
        if self.board_key:
            url += f"&key={urllib.parse.quote(self.board_key)}"
        self.ws_url = url

    def update_school_name_param(self, school_name: str):
        self.school_name = (school_name or "").strip()
        self._build_url()

    def run(self):
        if not websockets:
            self.signal_status.emit(False)
            return

        asyncio.run(self.connect_loop())

    async def connect_loop(self):
        self.loop = asyncio.get_running_loop()
        while self.running:
            self._build_url()
            try:
                async with websockets.connect(self.ws_url, ping_interval=20, ping_timeout=10) as ws:
                    self.ws = ws
                    self.signal_status.emit(True)
                    while self.running:
                        try:
                            msg_text = await asyncio.wait_for(ws.recv(), timeout=1.0)
                            data = json.loads(msg_text)
                            self.signal_command.emit(data)
                        except asyncio.TimeoutError:
                            continue
                        except (websockets.ConnectionClosed, Exception):
                            break
                    self.ws = None
            except Exception:
                self.ws = None
                self.signal_status.emit(False)
                for _ in range(6):
                    if not self.running:
                        break
                    await asyncio.sleep(0.5)

    def send_name_update(self, new_name: str) -> bool:
        """Açık olan WebSocket bağlantısı üzerinden isim güncellemesi gönderir (bağlantı kopmaz)."""
        self.board_name = new_name
        self._build_url()
        if self.ws and self.loop and self.loop.is_running():
            try:
                payload = json.dumps({"action": "update_name", "name": new_name})
                asyncio.run_coroutine_threadsafe(self.ws.send(payload), self.loop)
                print(f"[WS] Isim guncellemesi gonderildi: {new_name}")
                return True
            except Exception as e:
                print(f"[WS] Isim gonderme hatasi: {e}")
        return False

    def send_screenshot_response(self, request_id: str, b64_img: str, frame_hash: str = "", unchanged: bool = False) -> bool:
        """Sunucuya çekilen anlık ekran görüntüsünü (JPEG Base64 veya Smart Diff boş yanıt) iletir."""
        if self.ws and self.loop and self.loop.is_running():
            try:
                payload = json.dumps({
                    "action": "screenshot_response",
                    "request_id": request_id,
                    "image": b64_img,
                    "frame_hash": frame_hash,
                    "unchanged": unchanged,
                    "timestamp": time.time()
                })
                asyncio.run_coroutine_threadsafe(self.ws.send(payload), self.loop)
                return True
            except Exception as e:
                print(f"[WS] Ekran goruntusu gonderme hatasi: {e}")
        return False

    def send_status_update(self, status: str, detail: str = "") -> bool:
        """Sunucuya tahtanın güncel durumunu (locked, unlocked, updating) ve detayını iletir."""
        if self.ws and self.loop and self.loop.is_running():
            try:
                payload = json.dumps({
                    "action": "status_update",
                    "status": status,
                    "detail": detail,
                    "version": APP_VERSION
                })
                asyncio.run_coroutine_threadsafe(self.ws.send(payload), self.loop)
                return True
            except Exception as e:
                print(f"[WS] Durum gonderme hatasi: {e}")
        return False

    def send_json_payload(self, data: dict) -> bool:
        """Sunucuya genel amaçlı JSON WebSocket mesajı gönderir."""
        if self.ws and self.loop and self.loop.is_running():
            try:
                asyncio.run_coroutine_threadsafe(self.ws.send(json.dumps(data, ensure_ascii=False)), self.loop)
                return True
            except Exception as e:
                print(f"[WS] Mesaj gonderme hatasi: {e}")
        return False

    def stop(self):
        self.running = False
        if self.ws and self.loop and self.loop.is_running():
            try:
                asyncio.run_coroutine_threadsafe(self.ws.close(), self.loop)
            except Exception:
                pass
        try:
            if self.isRunning():
                self.quit()
                self.wait(1500)
        except Exception:
            pass


# -------------------------------------------------------------
# 🔊 Sesli Uyarı ve Bildirim Zili
# -------------------------------------------------------------
def play_alert_sound():
    """Müdür duyurusu geldiğinde dikkat çeken hoş bir melodi çalar."""
    if sys.platform == "win32":
        try:
            import winsound
            winsound.Beep(784, 150)  # G5
            time.sleep(0.04)
            winsound.Beep(1046, 280) # C6
            return
        except Exception:
            pass

    for cmd in [
        ["canberra-gtk-play", "-i", "message"],
        ["paplay", "/usr/share/sounds/freedesktop/stereo/complete.oga"],
        ["paplay", "/usr/share/sounds/freedesktop/stereo/bell.oga"],
    ]:
        try:
            res = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=3)
            if res.returncode == 0:
                return
        except Exception:
            pass

    try:
        wav_path = "/tmp/etap_chime.wav"
        if not os.path.exists(wav_path):
            import wave, math, struct
            sr = 22050
            dur = 0.45
            with wave.open(wav_path, "w") as wf:
                wf.setparams((1, 2, sr, int(sr * dur), "NONE", "not compressed"))
                for i in range(int(sr * dur)):
                    t = float(i) / sr
                    freq = 659.25 if t < 0.18 else 880.0
                    decay = max(0.0, 1.0 - (t / dur))
                    val = int(math.sin(2.0 * math.pi * freq * t) * 16383 * decay)
                    wf.writeframes(struct.pack("<h", val))
        subprocess.Popen(["aplay", "-q", wav_path], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception:
        pass


# -------------------------------------------------------------
# 🌐 Web Tarayıcısı Yardımcısı
# -------------------------------------------------------------
def open_browser_url(url: str):
    """Verilen URL'yi sistemin varsayılan web tarayıcısında (Pardus / Linux / Windows) açar."""
    if not url:
        return
    url = url.strip()
    parsed = urlparse(url)
    if "://" in url or parsed.scheme:
        if parsed.scheme.lower() not in ("http", "https"):
            return
    else:
        url = "https://" + url
    try:
        if sys.platform != "win32":
            subprocess.Popen(["xdg-open", url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        else:
            webbrowser.open(url)
    except Exception:
        try:
            webbrowser.open(url)
        except Exception:
            pass


# -------------------------------------------------------------
# 📁 Uzaktan Masaüstüne Dosya Alma & Açma Yardımcıları
# -------------------------------------------------------------
def derive_http_base_url(ws_url: str) -> str:
    """WebSocket adresinden (wss://.../ws/board) HTTP taban URL'sini (https://...) üretir."""
    parsed = urlparse((ws_url or "").strip())
    if not parsed.netloc:
        return ""
    if parsed.scheme == "wss":
        http_scheme = "https"
    elif parsed.scheme == "ws":
        http_scheme = "http"
    elif parsed.scheme in ("http", "https"):
        http_scheme = parsed.scheme
    else:
        http_scheme = "https"
    return f"{http_scheme}://{parsed.netloc}"


def is_trusted_download_url(download_path: str, server_ws_url: str) -> str:
    """Yalnızca yapılandırılmış kendi okul sunucusuna ait /api/files/download/ yollarını kabul eder."""
    clean_path = (download_path or "").strip()
    base_url = derive_http_base_url(server_ws_url)
    if not clean_path or not base_url:
        return ""
    if clean_path.startswith("/api/files/download/"):
        return f"{base_url}{clean_path}"
    parsed_dl = urlparse(clean_path)
    parsed_base = urlparse(base_url)
    if (
        parsed_dl.scheme.lower() == parsed_base.scheme.lower()
        and parsed_dl.netloc.lower() == parsed_base.netloc.lower()
        and parsed_dl.path.startswith("/api/files/download/")
    ):
        return clean_path
    return ""


def generate_totp_code(secret: str, timestamp: float = None, digits: int = 4, period: int = 30) -> str:
    """RFC 6238 HMAC-SHA256 standardıyla zaman tabanlı tek kullanımlık PIN üretir."""
    if not secret:
        return ""
    ts = time.time() if timestamp is None else float(timestamp)
    counter = int(ts) // period
    msg = counter.to_bytes(8, "big")
    digest = hmac.new(secret.encode("utf-8"), msg, hashlib.sha256).digest()
    offset = digest[-1] & 0x0F
    code_int = int.from_bytes(digest[offset:offset + 4], "big") & 0x7FFFFFFF
    return str(code_int % (10 ** digits)).zfill(digits)


def verify_totp_code(entered: str, secret: str, timestamp: float = None, window: int = 1, digits: int = 4, period: int = 30) -> bool:
    """Girilen TOTP kodunu ±window periyot toleransıyla sabit zamanlı doğrular."""
    clean = (entered or "").strip()
    if not clean or not secret or not clean.isdigit():
        return False
    base_ts = time.time() if timestamp is None else float(timestamp)
    for delta in range(-window, window + 1):
        candidate = generate_totp_code(secret, timestamp=base_ts + (delta * period), digits=digits, period=period)
        if candidate and hmac.compare_digest(clean, candidate):
            return True
    return False


def sign_qr_timestamp(board_id: str, ts: int, secret: str) -> str:
    """Tahta QR kodu için zaman damgalı HMAC-SHA256 imza üretir."""
    return hmac.new(secret.encode("utf-8"), f"qr:{board_id}:{ts}".encode("utf-8"), hashlib.sha256).hexdigest()[:16]


def check_lockscreen_pin(entered_pin: str, totp_secret: str, yonetici_sifre: str, timestamp: float = None) -> bool:
    """Tahta dokunmatik PIN ekranı doğrulaması: yalnızca gizli TOTP kodu veya yerel yönetici şifresi kabul edilir (sabit 1234 / ogretmen_pin asla açmaz)."""
    clean = (entered_pin or "").strip()
    if not clean:
        return False
    if totp_secret and verify_totp_code(clean, totp_secret, timestamp=timestamp):
        return True
    if verify_local_secret(clean, yonetici_sifre):
        return True
    return False


def get_user_desktop_dir() -> str:
    """Pardus Linux (~/Masaüstü / xdg-user-dir) veya Windows Masaüstü klasörünü bulur."""
    home = os.path.expanduser("~")
    if sys.platform != "win32":
        try:
            out = subprocess.check_output(
                ["xdg-user-dir", "DESKTOP"],
                text=True,
                stderr=subprocess.DEVNULL,
                timeout=2,
            ).strip()
            if out and os.path.normpath(out) != os.path.normpath(home):
                os.makedirs(out, exist_ok=True)
                return out
        except Exception:
            pass

    try:
        qt_desktop = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DesktopLocation)
        if qt_desktop and os.path.normpath(qt_desktop) != os.path.normpath(home):
            os.makedirs(qt_desktop, exist_ok=True)
            return qt_desktop
    except Exception:
        pass

    tr_desktop = os.path.join(home, "Masaüstü")
    en_desktop = os.path.join(home, "Desktop")
    chosen = tr_desktop if (sys.platform != "win32" and os.path.isdir(tr_desktop)) else en_desktop
    os.makedirs(chosen, exist_ok=True)
    return chosen


def resolve_unique_desktop_path(desktop_dir: str, filename: str) -> str:
    """Aynı isimli dosyayı ezmemek için güvenli ve çakışmasız tam masaüstü dosya yolu üretir."""
    base = os.path.basename((filename or "").replace("\\", "/")).strip()
    cleaned = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", base)
    stem, ext = os.path.splitext(cleaned)
    stem = stem.strip(" .") or "dosya"
    ext = re.sub(r'[^A-Za-z0-9.]', "", ext)
    max_stem = max(1, 120 - len(ext))
    stem = stem[:max_stem]

    candidate = os.path.join(desktop_dir, f"{stem}{ext}")
    counter = 1
    while os.path.exists(candidate):
        candidate = os.path.join(desktop_dir, f"{stem} ({counter}){ext}")
        counter += 1
    return candidate


def open_local_file(file_path: str):
    """Masaüstüne kaydedilen yerel dosyayı varsayılan uygulama ile açar."""
    if not file_path or not os.path.exists(file_path):
        return
    try:
        if sys.platform == "win32":
            os.startfile(file_path)
        else:
            subprocess.Popen(["xdg-open", file_path], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception as e:
        print(f"[FILE] Dosya acma hatasi: {e}")


class FileDownloadThread(QThread):
    """Yönetici panelinden gönderilen dosyayı arka planda parçalar halinde masaüstüne indirir."""
    progress_changed = pyqtSignal(int, str)
    finished_ok = pyqtSignal(str, str, bool)
    failed = pyqtSignal(str, str)

    MAX_DOWNLOAD_BYTES = 30 * 1024 * 1024  # 30 MB emniyet sınırı

    def __init__(self, download_url: str, dest_dir: str, filename: str, open_after: bool = False, board_key: str = "", parent=None):
        super().__init__(parent)
        self.download_url = download_url
        self.dest_dir = dest_dir
        self.filename = filename
        self.open_after = bool(open_after)
        self.board_key = (board_key or "").strip()

    def run(self):
        import urllib.request
        dest_path = ""
        part_path = ""
        try:
            os.makedirs(self.dest_dir, exist_ok=True)
            dest_path = resolve_unique_desktop_path(self.dest_dir, self.filename)
            part_path = dest_path + ".part"

            headers = {"User-Agent": f"TahtaKilitFileClient/{APP_VERSION}"}
            if self.board_key:
                headers["X-Board-Key"] = self.board_key

            req = urllib.request.Request(
                self.download_url,
                headers=headers
            )
            with urllib.request.urlopen(req, timeout=30) as resp:
                total_header = resp.headers.get("Content-Length")
                total_bytes = int(total_header) if total_header and total_header.isdigit() else 0
                if total_bytes > self.MAX_DOWNLOAD_BYTES:
                    raise ValueError("Dosya boyutu güvenlik sınırını (30 MB) aşıyor.")

                downloaded = 0
                last_reported_pct = -10
                with open(part_path, "wb") as out_f:
                    while True:
                        chunk = resp.read(65536)
                        if not chunk:
                            break
                        downloaded += len(chunk)
                        if downloaded > self.MAX_DOWNLOAD_BYTES:
                            raise ValueError("Dosya boyutu güvenlik sınırını (30 MB) aşıyor.")
                        out_f.write(chunk)

                        if total_bytes > 0:
                            pct = min(99, int((downloaded * 100) / total_bytes))
                            if pct - last_reported_pct >= 5:
                                last_reported_pct = pct
                                self.progress_changed.emit(pct, f"{self.filename} (%{pct})")
                        elif downloaded == len(chunk):
                            self.progress_changed.emit(50, f"{self.filename} indiriliyor...")

            os.replace(part_path, dest_path)
            saved_name = os.path.basename(dest_path)
            self.progress_changed.emit(100, f"{saved_name} hazır")
            self.finished_ok.emit(dest_path, saved_name, self.open_after)
        except Exception as e:
            if part_path and os.path.exists(part_path):
                try:
                    os.remove(part_path)
                except Exception:
                    pass
            self.failed.emit(self.filename, str(e))


# -------------------------------------------------------------
# 📢 Kilit Ekranı İçine Gömülü Duyuru Katmanı (In-Window Overlay)
# -------------------------------------------------------------
class AnnouncementOverlayWidget(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.duration_left = 45
        self.link_url = ""
        self.link_label = ""
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.tick)
        self.init_ui()
        self.hide()

    def init_ui(self):
        self.setStyleSheet("background: rgba(4, 10, 22, 0.85);")
        layout = QVBoxLayout(self)
        layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.setContentsMargins(20, 20, 20, 20)

        self.frame = QFrame()
        self.frame.setFixedSize(700, 420)
        self.frame.setStyleSheet("""
            QFrame {
                background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #0b1930, stop:1 #112240);
                border: 2.5px solid #38bdf8;
                border-radius: 24px;
            }
        """)
        glow = QGraphicsDropShadowEffect(self.frame)
        glow.setBlurRadius(50)
        glow.setColor(QColor(56, 189, 248, 190))
        glow.setOffset(0, 4)
        self.frame.setGraphicsEffect(glow)

        frame_layout = QVBoxLayout(self.frame)
        frame_layout.setContentsMargins(35, 26, 35, 25)
        frame_layout.setSpacing(14)

        header = QHBoxLayout()
        icon = QLabel("📢")
        icon.setFont(QFont("Segoe UI Emoji", 26))
        icon.setStyleSheet("border: none; background: transparent;")
        header.addWidget(icon)

        title = QLabel("MÜDÜR / İDARE DUYURUSU")
        title.setFont(QFont("Segoe UI", 16, QFont.Weight.ExtraBold))
        title.setStyleSheet("color: #38bdf8; letter-spacing: 1.5px; border: none; background: transparent;")
        header.addWidget(title)
        header.addStretch()

        btn_close_top = QPushButton("✕")
        btn_close_top.setFixedSize(36, 36)
        btn_close_top.setFont(QFont("Segoe UI", 14, QFont.Weight.Bold))
        btn_close_top.setStyleSheet("""
            QPushButton {
                background: rgba(255, 255, 255, 0.08);
                color: #94a3b8;
                border: 1px solid rgba(255, 255, 255, 0.1);
                border-radius: 18px;
            }
            QPushButton:hover { background: #ef4444; color: white; border-color: #ef4444; }
        """)
        btn_close_top.clicked.connect(self.close_announcement)
        header.addWidget(btn_close_top)
        frame_layout.addLayout(header)

        self.msg_label = QLabel("")
        self.msg_label.setFont(QFont("Segoe UI", 16, QFont.Weight.DemiBold))
        self.msg_label.setStyleSheet("""
            color: #ffffff;
            background: rgba(7, 16, 32, 0.8);
            border: 1px solid rgba(56, 189, 248, 0.2);
            border-radius: 16px;
            padding: 18px;
            line-height: 1.45;
        """)
        self.msg_label.setWordWrap(True)
        self.msg_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        frame_layout.addWidget(self.msg_label, 1)

        # Varsa Bağlantı Butonu
        self.btn_link = QPushButton("🌐 Bağlantıyı Aç")
        self.btn_link.setFixedHeight(44)
        self.btn_link.setFont(QFont("Segoe UI", 12, QFont.Weight.Bold))
        self.btn_link.setStyleSheet("""
            QPushButton {
                background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #0284c7, stop:1 #2563eb);
                color: #ffffff;
                border-radius: 12px;
                border: 1px solid rgba(255, 255, 255, 0.25);
            }
            QPushButton:hover { background: #0284c7; }
        """)
        self.btn_link.clicked.connect(self.on_link_clicked)
        self.btn_link.hide()
        frame_layout.addWidget(self.btn_link)

        bottom = QHBoxLayout()
        self.lbl_countdown = QLabel("⏱️ 45 saniye sonra kendiliğinden kapanır")
        self.lbl_countdown.setFont(QFont("Segoe UI", 11))
        self.lbl_countdown.setStyleSheet("color: #94a3b8; border: none; background: transparent;")
        bottom.addWidget(self.lbl_countdown)
        bottom.addStretch()

        btn_dismiss = QPushButton("Tamam / Kapat")
        btn_dismiss.setFixedSize(140, 42)
        btn_dismiss.setFont(QFont("Segoe UI", 12, QFont.Weight.Bold))
        btn_dismiss.setStyleSheet("""
            QPushButton {
                background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #0284c7, stop:1 #0369a1);
                color: #ffffff;
                border-radius: 12px;
                border: 1px solid rgba(255, 255, 255, 0.2);
            }
            QPushButton:hover { background: #0284c7; }
            QPushButton:pressed { background: #075985; }
        """)
        btn_dismiss.clicked.connect(self.close_announcement)
        bottom.addWidget(btn_dismiss)
        frame_layout.addLayout(bottom)

        layout.addWidget(self.frame)

    def show_announcement(self, message: str, duration_sec: int = 45, link_url: str = "", link_label: str = ""):
        self.msg_label.setText(message)
        self.duration_left = duration_sec
        self.link_url = (link_url or "").strip()
        self.link_label = (link_label or "").strip()

        if self.link_url:
            self.btn_link.setText(f"🌐 {self.link_label}" if self.link_label else "🌐 Bağlantıyı Aç (Kilit Açılınca Açar)")
            self.btn_link.setStyleSheet("""
                QPushButton {
                    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #0284c7, stop:1 #2563eb);
                    color: #ffffff;
                    border-radius: 12px;
                    border: 1px solid rgba(255, 255, 255, 0.25);
                }
                QPushButton:hover { background: #0284c7; }
            """)
            self.btn_link.show()
        else:
            self.btn_link.hide()

        self.lbl_countdown.setText(f"⏱️ {self.duration_left} saniye sonra kendiliğinden kapanır")
        if self.parent():
            self.setGeometry(0, 0, self.parent().width(), self.parent().height())
        self.show()
        self.raise_()
        self.timer.stop()
        self.timer.start(1000)

    def on_link_clicked(self):
        if not self.link_url:
            return
        parent_window = self.window()
        if hasattr(parent_window, "is_locked") and parent_window.is_locked:
            parent_window.pending_open_url = self.link_url
            self.btn_link.setText("✅ Bağlantı Kaydedildi (Kilit Açılınca Açılacak)")
            self.btn_link.setStyleSheet("""
                QPushButton {
                    background: #059669;
                    color: white;
                    border-radius: 12px;
                    border: 1px solid rgba(255, 255, 255, 0.4);
                }
            """)
        else:
            open_browser_url(self.link_url)

    def close_announcement(self):
        self.timer.stop()
        self.hide()

    def tick(self):
        self.duration_left -= 1
        if self.duration_left <= 0:
            self.close_announcement()
        else:
            self.lbl_countdown.setText(f"⏱️ {self.duration_left} saniye sonra kendiliğinden kapanır")


# -------------------------------------------------------------
# 📢 Masaüstü Açıkken Ortada Açılan Modern İdare Duyuru Kutusu (Popup)
# -------------------------------------------------------------
class AnnouncementModalDialog(QDialog):
    def __init__(self, message: str, duration_sec: int = 45, link_url: str = "", link_label: str = "", parent=None):
        super().__init__(parent)
        self.setWindowTitle("İdare Duyurusu — Tahta Kilit")
        self.setWindowFlags(
            Qt.WindowType.WindowStaysOnTopHint |
            Qt.WindowType.FramelessWindowHint |
            Qt.WindowType.Tool
        )
        self.duration_left = duration_sec
        self.link_url = (link_url or "").strip()
        self.link_label = (link_label or "").strip()
        self.setFixedSize(680, 420 if self.link_url else 380)
        self.setStyleSheet("background-color: #0b1930; border-radius: 24px;")

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        self.frame = QFrame()
        self.frame.setStyleSheet("""
            QFrame {
                background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #0b1930, stop:1 #112240);
                border: 3px solid #38bdf8;
                border-radius: 24px;
            }
        """)
        frame_layout = QVBoxLayout(self.frame)
        frame_layout.setContentsMargins(35, 26, 35, 25)
        frame_layout.setSpacing(14)

        header = QHBoxLayout()
        icon = QLabel("📢")
        icon.setFont(QFont("Segoe UI Emoji", 26))
        icon.setStyleSheet("border: none; background: transparent;")
        header.addWidget(icon)

        title = QLabel("MÜDÜR / İDARE DUYURUSU")
        title.setFont(QFont("Segoe UI", 16, QFont.Weight.ExtraBold))
        title.setStyleSheet("color: #38bdf8; letter-spacing: 1.5px; border: none; background: transparent;")
        header.addWidget(title)
        header.addStretch()

        btn_close_top = QPushButton("✕")
        btn_close_top.setFixedSize(36, 36)
        btn_close_top.setFont(QFont("Segoe UI", 14, QFont.Weight.Bold))
        btn_close_top.setStyleSheet("""
            QPushButton {
                background: rgba(255, 255, 255, 0.08);
                color: #94a3b8;
                border: 1px solid rgba(255, 255, 255, 0.1);
                border-radius: 18px;
            }
            QPushButton:hover { background: #ef4444; color: white; border-color: #ef4444; }
        """)
        btn_close_top.clicked.connect(self.close_dialog)
        header.addWidget(btn_close_top)
        frame_layout.addLayout(header)

        msg_label = QLabel(message)
        msg_label.setFont(QFont("Segoe UI", 16, QFont.Weight.DemiBold))
        msg_label.setStyleSheet("""
            color: #ffffff;
            background: rgba(7, 16, 32, 0.78);
            border: 1px solid rgba(56, 189, 248, 0.2);
            border-radius: 16px;
            padding: 18px;
            line-height: 1.45;
        """)
        msg_label.setWordWrap(True)
        msg_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        frame_layout.addWidget(msg_label, 1)

        # Varsa Bağlantı Butonu
        if self.link_url:
            btn_text = f"🌐 {self.link_label}" if self.link_label else "🌐 Bağlantıyı Tarayıcıda Aç"
            btn_link = QPushButton(btn_text)
            btn_link.setFixedHeight(44)
            btn_link.setFont(QFont("Segoe UI", 12, QFont.Weight.Bold))
            btn_link.setStyleSheet("""
                QPushButton {
                    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #0284c7, stop:1 #2563eb);
                    color: white;
                    border: 1px solid rgba(255, 255, 255, 0.3);
                    border-radius: 12px;
                }
                QPushButton:hover { background: #0284c7; }
                QPushButton:pressed { background: #1d4ed8; }
            """)
            btn_link.clicked.connect(self.on_link_clicked)
            frame_layout.addWidget(btn_link)

        bottom = QHBoxLayout()
        self.lbl_countdown = QLabel(f"⏱️ {self.duration_left} saniye sonra kendiliğinden kapanır")
        self.lbl_countdown.setFont(QFont("Segoe UI", 11))
        self.lbl_countdown.setStyleSheet("color: #94a3b8; border: none; background: transparent;")
        bottom.addWidget(self.lbl_countdown)
        bottom.addStretch()

        btn_dismiss = QPushButton("Tamam / Kapat")
        btn_dismiss.setFixedSize(140, 42)
        btn_dismiss.setFont(QFont("Segoe UI", 12, QFont.Weight.Bold))
        btn_dismiss.setStyleSheet("""
            QPushButton {
                background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #0284c7, stop:1 #0369a1);
                color: #ffffff;
                border-radius: 12px;
                border: 1px solid rgba(255, 255, 255, 0.2);
            }
            QPushButton:hover { background: #0284c7; }
            QPushButton:pressed { background: #075985; }
        """)
        btn_dismiss.clicked.connect(self.close_dialog)
        bottom.addWidget(btn_dismiss)
        frame_layout.addLayout(bottom)

        layout.addWidget(self.frame)

        self.timer = QTimer(self)
        self.timer.timeout.connect(self.tick)
        self.timer.start(1000)

    def on_link_clicked(self):
        open_browser_url(self.link_url)

    def show_centered_on_screen(self):
        screen = QApplication.primaryScreen()
        if screen:
            geo = screen.geometry()
            x = geo.x() + (geo.width() - self.width()) // 2
            y = geo.y() + (geo.height() - self.height()) // 2
            self.move(x, y)
        self.show()
        self.raise_()
        self.activateWindow()

    def close_dialog(self):
        self.timer.stop()
        self.hide()
        self.close()

    def tick(self):
        self.duration_left -= 1
        if self.duration_left <= 0:
            self.close_dialog()
        else:
            self.lbl_countdown.setText(f"⏱️ {self.duration_left} saniye sonra kendiliğinden kapanır")


# -------------------------------------------------------------
# 📢 Masaüstü Sabit Kilit Üstü Duyuru Kartı (Persistent Bottom-Right Widget)
# -------------------------------------------------------------
class DesktopAnnouncementWidget(QWidget):
    """Masaüstü açıkken sağ alt köşede 'Tahtayı Kilitle' butonunun hemen üstünde duran sabit duyuru kartı"""
    def __init__(self, message: str, duration_sec: int = 120, link_url: str = "", link_label: str = "", parent=None):
        super().__init__(parent)
        self.duration_left = duration_sec
        self.link_url = (link_url or "").strip()
        self.link_label = (link_label or "").strip()
        self.raw_message = message

        self.setWindowFlags(
            Qt.WindowType.WindowStaysOnTopHint |
            Qt.WindowType.FramelessWindowHint |
            Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setFixedWidth(360)
        self.setMinimumHeight(140 if self.link_url else 110)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)

        self.frame = QFrame()
        self.frame.setStyleSheet("""
            QFrame {
                background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #0b1930, stop:1 #112240);
                border: 2px solid #38bdf8;
                border-radius: 16px;
            }
        """)
        shadow = QGraphicsDropShadowEffect(self.frame)
        shadow.setBlurRadius(24)
        shadow.setColor(QColor(56, 189, 248, 150))
        shadow.setOffset(0, 3)
        self.frame.setGraphicsEffect(shadow)

        fl = QVBoxLayout(self.frame)
        fl.setContentsMargins(14, 10, 14, 10)
        fl.setSpacing(6)

        # Üst Başlık Satırı
        header = QHBoxLayout()
        header.setSpacing(6)
        icon = QLabel("📢")
        icon.setFont(QFont("Segoe UI Emoji", 13))
        header.addWidget(icon)

        title = QLabel("İDARE DUYURUSU")
        title.setFont(QFont("Segoe UI", 11, QFont.Weight.ExtraBold))
        title.setStyleSheet("color: #38bdf8; letter-spacing: 0.8px; border: none; background: transparent;")
        header.addWidget(title)

        header.addStretch()

        self.lbl_timer = QLabel(f"{self.duration_left}s")
        self.lbl_timer.setFont(QFont("Segoe UI", 9, QFont.Weight.Bold))
        self.lbl_timer.setStyleSheet("color: #94a3b8; border: none; background: transparent;")
        header.addWidget(self.lbl_timer)

        btn_close = QPushButton("✕")
        btn_close.setFixedSize(22, 22)
        btn_close.setFont(QFont("Segoe UI", 10, QFont.Weight.Bold))
        btn_close.setStyleSheet("""
            QPushButton {
                background: rgba(255, 255, 255, 0.1);
                color: #94a3b8;
                border: none;
                border-radius: 11px;
            }
            QPushButton:hover { background: #ef4444; color: white; }
        """)
        btn_close.clicked.connect(self.close_card)
        header.addWidget(btn_close)
        fl.addLayout(header)

        # Duyuru Metni
        self.lbl_msg = QLabel(message)
        self.lbl_msg.setFont(QFont("Segoe UI", 11, QFont.Weight.Medium))
        self.lbl_msg.setStyleSheet("color: #f8fafc; border: none; background: transparent;")
        self.lbl_msg.setWordWrap(True)
        self.lbl_msg.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        fl.addWidget(self.lbl_msg, 1)

        # Varsa Bağlantı Butonu
        if self.link_url:
            btn_text = f"🌐 {self.link_label}" if self.link_label else "🌐 Bağlantıyı Aç"
            self.btn_open = QPushButton(btn_text)
            self.btn_open.setFixedHeight(34)
            self.btn_open.setFont(QFont("Segoe UI", 10, QFont.Weight.Bold))
            self.btn_open.setStyleSheet("""
                QPushButton {
                    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #0284c7, stop:1 #2563eb);
                    color: white;
                    border: 1px solid rgba(255,255,255,0.25);
                    border-radius: 9px;
                }
                QPushButton:hover { background: #0284c7; }
                QPushButton:pressed { background: #1d4ed8; }
            """)
            self.btn_open.clicked.connect(self.on_link_clicked)
            fl.addWidget(self.btn_open)

        layout.addWidget(self.frame)
        self.adjustSize()

        self.timer = QTimer(self)
        self.timer.timeout.connect(self.tick)
        self.timer.start(1000)

    def on_link_clicked(self):
        open_browser_url(self.link_url)

    def position_above_relock(self, relock_widget=None):
        self.adjustSize()
        screen = QApplication.primaryScreen()
        if screen:
            avail = screen.availableGeometry()
            # Ekranın sağ alt köşesi, relock butonunun hemen üstü
            x = avail.x() + avail.width() - self.width() - 12
            if relock_widget is not None and relock_widget.isVisible():
                y = relock_widget.frameGeometry().top() - self.height() - 10
            else:
                y = avail.y() + avail.height() - self.height() - 110
            y = max(avail.y() + 10, y)
            self.move(x, y)

    def close_card(self):
        self.timer.stop()
        self.hide()
        self.close()

    def tick(self):
        self.duration_left -= 1
        if self.duration_left <= 0:
            self.close_card()
        else:
            self.lbl_timer.setText(f"{self.duration_left}s")


# -------------------------------------------------------------
# 📢 Mavi Işıklı Gerçek Kayan Bant Bileşeni (LED Marquee Ticker)
# -------------------------------------------------------------
class BlueBannerTicker(QFrame):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(52)
        self.setStyleSheet("""
            QFrame {
                background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #0369a1, stop:0.5 #0284c7, stop:1 #0369a1);
                border-bottom: 2px solid #38bdf8;
            }
        """)

        glow = QGraphicsDropShadowEffect(self)
        glow.setBlurRadius(22)
        glow.setColor(QColor(56, 189, 248, 210))
        glow.setOffset(0, 2)
        self.setGraphicsEffect(glow)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(24, 0, 24, 0)
        layout.setSpacing(14)

        self.icon_label = QLabel("📢 CANLI İDARE DUYURUSU")
        self.icon_label.setFont(QFont("Segoe UI", 11, QFont.Weight.ExtraBold))
        self.icon_label.setStyleSheet("""
            color: #0f172a;
            background: #fef08a;
            padding: 4px 12px;
            border-radius: 8px;
            border: none;
        """)
        layout.addWidget(self.icon_label)

        self.text_label = QLabel("")
        self.text_label.setFont(QFont("Segoe UI", 13, QFont.Weight.Bold))
        self.text_label.setStyleSheet("color: #ffffff; background: transparent; border: none;")
        layout.addWidget(self.text_label, 1)

        self.btn_link = QPushButton("🌐 Bağlantıyı Aç")
        self.btn_link.setFont(QFont("Segoe UI", 10, QFont.Weight.Bold))
        self.btn_link.setFixedHeight(34)
        self.btn_link.setStyleSheet("""
            QPushButton {
                background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #0284c7, stop:1 #2563eb);
                color: white;
                border: 1px solid rgba(255, 255, 255, 0.35);
                border-radius: 9px;
                padding: 4px 16px;
            }
            QPushButton:hover { background: #0284c7; }
        """)
        self.btn_link.clicked.connect(self._on_link_clicked)
        self.btn_link.hide()
        layout.addWidget(self.btn_link)

        self.raw_message = ""
        self.scroll_buffer = ""
        self.scroll_pos = 0
        self.link_url = ""
        self.link_label = ""

        self.timer_scroll = QTimer(self)
        self.timer_scroll.timeout.connect(self._scroll_step)

        self.timer_close = QTimer(self)
        self.timer_close.timeout.connect(self.stop_banner)

        self.hide()

    def show_message(self, message: str, duration_sec: int = 60, link_url: str = "", link_label: str = ""):
        self.raw_message = message.strip()
        self.link_url = (link_url or "").strip()
        self.link_label = (link_label or "").strip()

        if self.link_url:
            self.btn_link.setText(f"🌐 {self.link_label}" if self.link_label else "🌐 Bağlantıyı Aç")
            self.btn_link.setStyleSheet("""
                QPushButton {
                    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #0284c7, stop:1 #2563eb);
                    color: white;
                    border: 1px solid rgba(255, 255, 255, 0.35);
                    border-radius: 9px;
                    padding: 4px 16px;
                }
                QPushButton:hover { background: #0284c7; }
            """)
            self.btn_link.show()
        else:
            self.btn_link.hide()

        unit = f"   ★ {self.raw_message}   •   "
        self.scroll_buffer = unit * 4
        self.scroll_pos = 0
        self.text_label.setText(self.scroll_buffer[:110])
        self.show()
        self.timer_scroll.start(110)
        self.timer_close.stop()
        self.timer_close.start(duration_sec * 1000)

    def _on_link_clicked(self):
        if not self.link_url:
            return
        parent_window = self.window()
        if hasattr(parent_window, "is_locked") and parent_window.is_locked:
            parent_window.pending_open_url = self.link_url
            self.btn_link.setText("✅ Bağlantı Kaydedildi (Kilit Açılınca Açılacak)")
            self.btn_link.setStyleSheet("""
                QPushButton {
                    background: #059669;
                    color: white;
                    border: 1px solid rgba(255, 255, 255, 0.4);
                    border-radius: 9px;
                    padding: 4px 16px;
                }
            """)
        else:
            open_browser_url(self.link_url)

    def _scroll_step(self):
        if not self.scroll_buffer:
            return
        self.scroll_pos = (self.scroll_pos + 1) % (len(self.scroll_buffer) // 2)
        self.text_label.setText(self.scroll_buffer[self.scroll_pos:self.scroll_pos + 110])

    def stop_banner(self):
        self.timer_scroll.stop()
        self.hide()


# -------------------------------------------------------------
# 🔄 Sürüm Karşılaştırma & Canlı GitHub Güncelleme İşçisi (Worker Thread)
# İlerleme durumunu, indirme yüzdesini ve hataları canlı yayınlar.
# -------------------------------------------------------------
def parse_version_tuple(ver_str: str) -> tuple:
    """'v0.4.0' veya '0.4.0-beta' gibi sürüm metinlerini karşılaştırılabilir demete çevirir."""
    if not ver_str:
        return (0,)
    clean = ver_str.strip().lstrip("vV")
    parts = []
    for p in clean.split("."):
        digits = ""
        for ch in p:
            if ch.isdigit():
                digits += ch
            else:
                break
        parts.append(int(digits) if digits else 0)
    return tuple(parts) if parts else (0,)


def is_newer_version(remote_ver: str, local_ver: str) -> bool:
    """Uzak sürüm numarası yerel sürümden daha yeniyse True döner."""
    return parse_version_tuple(remote_ver) > parse_version_tuple(local_ver)


class UpdateWorkerThread(QThread):
    progress_changed = pyqtSignal(int, str)
    finished_success = pyqtSignal(str)
    failed_error = pyqtSignal(str)
    update_started = pyqtSignal(str)
    already_up_to_date = pyqtSignal(str)

    def __init__(self, only_if_newer: bool = False, server_ws_url: str = "", board_key: str = "", totp_secret: str = ""):
        super().__init__()
        self.only_if_newer = only_if_newer
        self.server_ws_url = (server_ws_url or "").strip()
        self.board_key = (board_key or "").strip()
        self.totp_secret = (totp_secret or "").strip()

    def run(self):
        import urllib.request
        import json
        import py_compile
        import subprocess
        import tempfile

        try:
            # 1. Aşama: Sürüm Kontrolü (%20) — Önce Render sunucusu, yoksa GitHub yedek
            if not self.only_if_newer:
                self.progress_changed.emit(20, "🌐 Güncelleme sunucusuna bağlanılıyor...")

            base_http = derive_http_base_url(self.server_ws_url)
            remote_version = APP_VERSION
            version_fetched = False
            expected_sha256 = ""
            expected_hmac = ""
            use_primary_server = False
            code_url = ""

            if base_http:
                try:
                    ver_headers = {"User-Agent": f"TahtaKilitUpdater/{APP_VERSION}", "Cache-Control": "no-cache"}
                    if self.board_key:
                        ver_headers["X-Board-Key"] = self.board_key
                    req_srv = urllib.request.Request(f"{base_http}/api/client/version", headers=ver_headers)
                    with urllib.request.urlopen(req_srv, timeout=10) as resp:
                        v_data = json.loads(resp.read().decode("utf-8"))
                        if v_data.get("version") and v_data.get("sha256"):
                            remote_version = str(v_data["version"]).strip()
                            expected_sha256 = str(v_data["sha256"]).strip().lower()
                            expected_hmac = str(v_data.get("hmac_sig") or "").strip().lower()
                            dl_path = str(v_data.get("download_path") or "/api/client/download").strip()
                            if dl_path.startswith("/api/client/"):
                                code_url = f"{base_http}{dl_path}"
                                version_fetched = True
                                use_primary_server = True
                except Exception:
                    pass

            cache_bust = f"?t={int(time.time())}"
            if not use_primary_server:
                version_url = f"https://raw.githubusercontent.com/mercanogretmen-dev/etap-smaart-lock/main/version.json{cache_bust}"
                req_ver = urllib.request.Request(version_url, headers={"User-Agent": f"TahtaKilitUpdater/{APP_VERSION}", "Cache-Control": "no-cache"})
                try:
                    with urllib.request.urlopen(req_ver, timeout=10) as resp:
                        v_data = json.loads(resp.read().decode("utf-8"))
                        remote_version = v_data.get("version", APP_VERSION)
                        version_fetched = True
                except Exception:
                    pass
                code_url = f"https://raw.githubusercontent.com/mercanogretmen-dev/etap-smaart-lock/main/client-tahta/kilit_ekrani.py{cache_bust}"

            if self.only_if_newer:
                if not version_fetched or not is_newer_version(remote_version, APP_VERSION):
                    self.already_up_to_date.emit(APP_VERSION)
                    return

            self.update_started.emit(remote_version)

            # 2. Aşama: Yeni Kodları İndirme (%50)
            self.progress_changed.emit(50, f"📥 Yeni sürüm kodları indiriliyor ({remote_version})...")
            code_headers = {"User-Agent": f"TahtaKilitUpdater/{APP_VERSION}", "Cache-Control": "no-cache"}
            if use_primary_server and self.board_key:
                code_headers["X-Board-Key"] = self.board_key
            req_code = urllib.request.Request(code_url, headers=code_headers)
            with urllib.request.urlopen(req_code, timeout=15) as resp:
                new_code = resp.read()

            if len(new_code) < 30000 or b"class LockScreenWindow" not in new_code:
                raise ValueError("İndirilen güncelleme paketi eksik veya bozuk!")

            # 2.1 Bütünlük (SHA-256) ve Dijital İmza (HMAC) Doğrulaması
            actual_sha256 = hashlib.sha256(new_code).hexdigest().lower()
            if expected_sha256 and not hmac.compare_digest(actual_sha256, expected_sha256):
                raise ValueError("Güncelleme SHA-256 bütünlük doğrulaması başarısız!")

            if expected_hmac:
                candidate_keys = [k for k in (self.board_key, self.totp_secret) if k]
                if candidate_keys:
                    msg_bytes = f"{remote_version}:{actual_sha256}".encode("utf-8")
                    sig_valid = any(
                        hmac.compare_digest(
                            hmac.new(k.encode("utf-8"), msg_bytes, hashlib.sha256).hexdigest().lower(),
                            expected_hmac,
                        )
                        for k in candidate_keys
                    )
                    if not sig_valid:
                        raise ValueError("Güncelleme dijital imza doğrulaması başarısız!")

            # 3. Aşama: Kod Doğrulama (%75)
            self.progress_changed.emit(75, "🔍 Kod güvenliği ve sözdizimi doğrulanıyor...")
            compile(new_code, "<string>", "exec")

            # 4. Aşama: Dosya Yazma (%90)
            self.progress_changed.emit(90, "📁 Sistem dosyaları yenileniyor...")
            target_file = None
            if sys.platform != "win32" and os.path.exists("/opt/etap-smartlock/kilit_ekrani.py"):
                target_file = "/opt/etap-smartlock/kilit_ekrani.py"
            else:
                target_file = os.path.abspath(__file__)

            written = False
            try:
                tmp_target = target_file + ".tmp"
                with open(tmp_target, "wb") as f:
                    f.write(new_code)
                os.replace(tmp_target, target_file)
                written = True
            except PermissionError:
                if sys.platform != "win32":
                    helper_bin = "/usr/local/bin/tahta-kilit-self-update"
                    if os.path.exists(helper_bin):
                        try:
                            res_sudo = subprocess.run(
                                ["sudo", "-n", helper_bin],
                                capture_output=True,
                                text=True,
                                timeout=35,
                            )
                            if res_sudo.returncode == 0:
                                written = True
                        except Exception:
                            pass
                if not written and sys.platform != "win32":
                    tmp_f = ""
                    try:
                        with tempfile.NamedTemporaryFile(prefix="etap_upd_", suffix=".py", delete=False) as tf:
                            tf.write(new_code)
                            tmp_f = tf.name
                        res = subprocess.run(["pkexec", "cp", tmp_f, target_file], capture_output=True, timeout=20)
                        if res.returncode == 0:
                            written = True
                    finally:
                        if tmp_f and os.path.exists(tmp_f):
                            try:
                                os.remove(tmp_f)
                            except Exception:
                                pass
                if not written:
                    raise PermissionError(f"'{target_file}' dizinine doğrudan yazma izni yok! Terminalden 'sudo tahta-kilit-guncelle' çalıştırabilirsiniz.")

            # 5. Aşama: Derleme & Yerel Depo Senkronizasyonu (%98)
            try:
                py_compile.compile(target_file)
            except Exception:
                pass

            for repo_cand in [os.path.expanduser("~/etap-smaart-lock"), os.path.expanduser("~/.etap-smaart-lock"), "/opt/etap-smartlock-repo"]:
                if os.path.isdir(os.path.join(repo_cand, ".git")):
                    try:
                        subprocess.run(["git", "fetch", "origin", "main"], cwd=repo_cand, capture_output=True, timeout=8)
                        subprocess.run(["git", "reset", "--hard", "origin/main"], cwd=repo_cand, capture_output=True, timeout=8)
                    except Exception:
                        pass

            self.progress_changed.emit(100, f"✅ Güncelleme tamamlandı! ({remote_version})")
            self.finished_success.emit(f"Sürüm {remote_version} başarıyla kuruldu! Kilit ekranı yenileniyor...")

        except Exception as e:
            err = str(e)
            if "timed out" in err or "urlopen error" in err:
                err = "İnternet bağlantısı kurulamadı. Lütfen tahtanın internetini kontrol edin."
            self.failed_error.emit(err)


class PardusUpdateThread(QThread):
    """Pardus APT kontrol, güncelleme ve paket kurma/kaldırma işlerini canlı ilerleme ile arka planda yürütür."""
    status_ready = pyqtSignal(dict)
    progress_update = pyqtSignal(dict)

    def __init__(self, mode: str, packages: list = None):
        super().__init__()
        self.mode = (mode or "check").strip().lower()
        self.packages = [str(p).strip().lower() for p in (packages or []) if str(p).strip()]

    @staticmethod
    def _detect_apt_phase(mode: str, elapsed_sec: int, last_pct: int) -> tuple:
        """Çalışan apt-get/dpkg süreçlerinden canlı aşama ve yüzde tahmini üretir (root yardımcı değişikliği gerektirmez)."""
        phase_msg = "Pardus güncelleme işlemi hazırlanıyor..."
        pct = max(last_pct, 10)
        try:
            ps_res = subprocess.run(
                ["ps", "-eo", "args="],
                capture_output=True,
                text=True,
                timeout=3,
                stdin=subprocess.DEVNULL,
            )
            lines = (ps_res.stdout or "").lower()
            if "dpkg --" in lines or "\ndpkg " in lines or "unpack" in lines or "configure" in lines:
                phase_msg = "Paketler sisteme kuruluyor / yapılandırılıyor (dpkg)..."
                pct = max(last_pct, 80)
            elif "apt-get" in lines and ("upgrade" in lines or "install" in lines or "remove" in lines):
                phase_msg = "Paketler indiriliyor ve hazırlanıyor (apt-get)..."
                pct = max(last_pct, 45)
            elif "apt-get update" in lines:
                phase_msg = "Depo paket listeleri yenileniyor (apt-get update)..."
                pct = max(last_pct, 20 if mode != "check" else 35)
            elif "apt list" in lines:
                phase_msg = "Güncellenebilir paketler listeleniyor..."
                pct = max(last_pct, 75)
        except Exception:
            pass
        # Aynı aşamada uzun sürüyorsa %95'i geçmeden hafif ilerleme hissi ver
        if pct < 95 and elapsed_sec > 0 and elapsed_sec % 15 == 0:
            pct = min(95, pct + 3)
        return pct, phase_msg

    def run(self):
        if sys.platform == "win32":
            self.status_ready.emit({
                "state": "error",
                "mode": self.mode,
                "count": 0,
                "packages": [],
                "reboot_required": False,
                "ok": False,
                "progress_pct": 0,
                "progress_msg": "Yalnızca Linux/Pardus üzerinde çalışır.",
                "elapsed_sec": 0,
                "output": "Pardus APT modülü yalnızca Linux/Pardus akıllı tahtalarda çalışır.",
            })
            return

        helper = "/usr/local/bin/tahta-kilit-pardus-update"
        if not os.path.exists(helper):
            self.status_ready.emit({
                "state": "error",
                "mode": self.mode,
                "count": 0,
                "packages": [],
                "reboot_required": False,
                "ok": False,
                "progress_pct": 0,
                "progress_msg": "Root yardımcı betiği eksik.",
                "elapsed_sec": 0,
                "output": "Root yardımcı betiği bulunamadı (/usr/local/bin/tahta-kilit-pardus-update). Lütfen .deb v0.12.0 kurunuz.",
            })
            return

        if self.mode in ("install", "remove"):
            if not self.packages or any(not SAFE_APT_PACKAGE_RE.match(p) for p in self.packages):
                self.status_ready.emit({
                    "state": "error",
                    "mode": self.mode,
                    "count": 0,
                    "packages": [],
                    "reboot_required": False,
                    "ok": False,
                    "progress_pct": 0,
                    "progress_msg": "Geçersiz paket adı reddedildi.",
                    "elapsed_sec": 0,
                    "output": "Geçersiz paket adı reddedildi.",
                })
                return
            cmd = ["sudo", "-n", helper, self.mode, *self.packages]
            timeout_sec = 600
        elif self.mode in ("check", "upgrade"):
            cmd = ["sudo", "-n", helper, self.mode]
            timeout_sec = 600 if self.mode == "upgrade" else 150
        else:
            self.status_ready.emit({
                "state": "error",
                "mode": self.mode,
                "ok": False,
                "progress_pct": 0,
                "progress_msg": f"Bilinmeyen mod: {self.mode}",
                "elapsed_sec": 0,
                "output": f"Bilinmeyen Pardus işlem modu: {self.mode}",
            })
            return

        start_ts = time.time()
        last_pct = 5
        active_state = "checking" if self.mode == "check" else "upgrading"
        proc = None
        try:
            proc = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                stdin=subprocess.DEVNULL,
            )
            self.progress_update.emit({
                "state": active_state,
                "mode": self.mode,
                "progress_pct": 10,
                "progress_msg": "Pardus işlemi başlatıldı...",
                "elapsed_sec": 0,
            })

            while proc.poll() is None:
                elapsed = int(time.time() - start_ts)
                if elapsed >= timeout_sec:
                    try:
                        proc.kill()
                    except Exception:
                        pass
                    self.status_ready.emit({
                        "state": "error",
                        "mode": self.mode,
                        "ok": False,
                        "progress_pct": last_pct,
                        "progress_msg": "Zaman aşımına uğradı.",
                        "elapsed_sec": elapsed,
                        "output": f"Pardus {self.mode} işlemi zaman aşımına uğradı ({timeout_sec} sn).",
                    })
                    return
                last_pct, phase_msg = self._detect_apt_phase(self.mode, elapsed, last_pct)
                self.progress_update.emit({
                    "state": active_state,
                    "mode": self.mode,
                    "progress_pct": last_pct,
                    "progress_msg": phase_msg,
                    "elapsed_sec": elapsed,
                })
                time.sleep(2.5)

            raw_stdout, raw_stderr = proc.communicate(timeout=10)
            elapsed_total = int(time.time() - start_ts)
            raw_out = (raw_stdout or "").strip()
            parsed = {}
            if raw_out:
                try:
                    parsed = json.loads(raw_out.splitlines()[-1])
                except Exception:
                    parsed = {}
            ok = bool(parsed.get("ok", proc.returncode == 0))
            state = "done" if ok else "error"
            self.status_ready.emit({
                "state": state,
                "mode": self.mode,
                "ok": ok,
                "count": parsed.get("count", 0),
                "packages": parsed.get("packages") or [],
                "reboot_required": bool(parsed.get("reboot_required", False)),
                "progress_pct": 100 if ok else last_pct,
                "progress_msg": "Tamamlandı ✅" if ok else "İşlem hata ile sonuçlandı ⚠️",
                "elapsed_sec": elapsed_total,
                "output": (parsed.get("output") or raw_stderr or raw_out or ("Tamamlandı" if ok else "İşlem başarısız"))[:4000],
            })
        except Exception as exc:
            if proc and proc.poll() is None:
                try:
                    proc.kill()
                except Exception:
                    pass
            self.status_ready.emit({
                "state": "error",
                "mode": self.mode,
                "ok": False,
                "progress_pct": last_pct,
                "progress_msg": "Pardus işlem hatası ⚠️",
                "elapsed_sec": int(time.time() - start_ts),
                "output": f"Pardus işlem hatası: {exc}",
            })


class RemoteExecThread(QThread):
    """Tek tahtada hazır güvenli sistem komutlarını veya normal yetkili serbest komutu yürütür."""
    result_ready = pyqtSignal(dict)

    def __init__(self, request_id: str, preset: str = "", command: str = ""):
        super().__init__()
        self.request_id = request_id
        self.preset = (preset or "").strip()
        self.command = (command or "").strip()

    @staticmethod
    def _clip(txt: str, limit: int = 16000) -> str:
        if not txt:
            return ""
        if len(txt) <= limit:
            return txt
        return txt[:limit] + "\n...(çıktı 16 KB ile sınırlandı)..."

    def run(self):
        t0 = time.time()
        stdout_s = ""
        stderr_s = ""
        exit_code = 1

        try:
            if self.preset == "reboot":
                if sys.platform == "win32":
                    stderr_s = "Yeniden başlatma komutu yalnızca Pardus Linux tahtalarda çalışır."
                    exit_code = 1
                else:
                    res = subprocess.run(
                        ["sudo", "-n", "/usr/local/bin/tahta-kilit-pardus-update", "reboot"],
                        capture_output=True,
                        text=True,
                        timeout=15,
                        stdin=subprocess.DEVNULL,
                    )
                    stdout_s = res.stdout or "Tahta yeniden başlatılıyor..."
                    stderr_s = res.stderr or ""
                    exit_code = res.returncode
            elif self.preset:
                preset_map = {
                    "disk": ["df", "-h"],
                    "memory": ["/bin/sh", "-c", "free -h && echo '---' && uptime"],
                    "network": ["ip", "-br", "a"],
                    "os_info": ["cat", "/etc/os-release"],
                    "service_status": ["systemctl", "--user", "status", "tahta-kilit.service", "--no-pager"],
                }
                if sys.platform == "win32":
                    stdout_s = f"[Windows Önizleme] Hazır komut: {self.preset}"
                    exit_code = 0
                elif self.preset in preset_map:
                    res = subprocess.run(
                        preset_map[self.preset],
                        capture_output=True,
                        text=True,
                        timeout=20,
                        stdin=subprocess.DEVNULL,
                    )
                    stdout_s = res.stdout or ""
                    stderr_s = res.stderr or ""
                    exit_code = res.returncode
                else:
                    stderr_s = f"Bilinmeyen hazır komut: {self.preset}"
                    exit_code = 2
            elif self.command:
                if len(self.command) > 256 or is_dangerous_command(self.command):
                    stderr_s = "Bu komut tahta güvenlik politikası tarafından reddedildi!"
                    exit_code = 126
                elif sys.platform == "win32":
                    stderr_s = "Uzaktan serbest uçbirim yalnızca Linux/Pardus akıllı tahtalarda çalışır."
                    exit_code = 1
                else:
                    res = subprocess.run(
                        ["/bin/bash", "-c", self.command],
                        capture_output=True,
                        text=True,
                        timeout=20,
                        stdin=subprocess.DEVNULL,
                    )
                    stdout_s = res.stdout or ""
                    stderr_s = res.stderr or ""
                    exit_code = res.returncode
            else:
                stderr_s = "Çalıştırılacak komut boş."
                exit_code = 2
        except subprocess.TimeoutExpired:
            stderr_s = "Komut 20 saniye zaman aşımına uğradı."
            exit_code = 124
        except Exception as exc:
            stderr_s = f"Komut çalıştırma hatası: {exc}"
            exit_code = 1

        self.result_ready.emit({
            "action": "remote_exec_result",
            "request_id": self.request_id,
            "stdout": self._clip(stdout_s),
            "stderr": self._clip(stderr_s),
            "exit_code": int(exit_code),
            "duration_ms": int((time.time() - t0) * 1000),
        })


# -------------------------------------------------------------
# 🔄 Uzaktan / Otomatik Güncelleme Kilit Ekranı Katmanı (Overlay)
# Kilit ekranı üzerinde "Sistem Güncelleniyor..." ilerleme kartını gösterir.
# -------------------------------------------------------------
class UpdateProgressOverlayWidget(QWidget):
    def __init__(self, parent):
        super().__init__(parent)
        self.lock_window = parent
        self.init_ui()
        self.hide()

    def init_ui(self):
        self.setStyleSheet("background: rgba(4, 10, 22, 0.92);")
        layout = QVBoxLayout(self)
        layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.setContentsMargins(20, 20, 20, 20)

        card = QFrame()
        card.setFixedSize(560, 300)
        card.setStyleSheet("""
            QFrame {
                background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #102542, stop:1 #09152b);
                border: 2.5px solid #38bdf8;
                border-radius: 22px;
            }
        """)
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(30, 24, 30, 24)
        card_layout.setSpacing(12)

        icon_lbl = QLabel("🔄")
        icon_lbl.setFont(QFont("Segoe UI Emoji", 34))
        icon_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        icon_lbl.setStyleSheet("border: none; background: transparent;")
        card_layout.addWidget(icon_lbl)

        self.lbl_title = QLabel("Sistem Güncelleniyor...")
        self.lbl_title.setFont(QFont("Segoe UI", 18, QFont.Weight.ExtraBold))
        self.lbl_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_title.setStyleSheet("color: #f8fafc; border: none; background: transparent;")
        card_layout.addWidget(self.lbl_title)

        self.lbl_msg = QLabel("GitHub üzerinden yeni sürüm hazırlanıyor...")
        self.lbl_msg.setFont(QFont("Segoe UI", 11, QFont.Weight.DemiBold))
        self.lbl_msg.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_msg.setWordWrap(True)
        self.lbl_msg.setStyleSheet("color: #7dd3fc; border: none; background: transparent;")
        card_layout.addWidget(self.lbl_msg)

        prog_row = QHBoxLayout()
        prog_row.setSpacing(12)

        self.progress_bar = QProgressBar()
        self.progress_bar.setFixedHeight(16)
        self.progress_bar.setTextVisible(False)
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(10)
        self.progress_bar.setStyleSheet("""
            QProgressBar {
                background: #060f1e;
                border: 1.5px solid #334155;
                border-radius: 8px;
            }
            QProgressBar::chunk {
                background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #0284c7, stop:1 #38bdf8);
                border-radius: 7px;
            }
        """)
        prog_row.addWidget(self.progress_bar, 1)

        self.lbl_pct = QLabel("%10")
        self.lbl_pct.setFont(QFont("Segoe UI", 11, QFont.Weight.Bold))
        self.lbl_pct.setFixedWidth(48)
        self.lbl_pct.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.lbl_pct.setStyleSheet("color: #38bdf8; border: none; background: transparent;")
        prog_row.addWidget(self.lbl_pct)

        card_layout.addLayout(prog_row)

        self.lbl_note = QLabel("Lütfen tahtayı kapatmayınız; işlem bitince kilit ekranı otomatik yeniden başlatılacaktır.")
        self.lbl_note.setFont(QFont("Segoe UI", 9))
        self.lbl_note.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_note.setWordWrap(True)
        self.lbl_note.setStyleSheet("color: #94a3b8; border: none; background: transparent;")
        card_layout.addWidget(self.lbl_note)

        layout.addWidget(card)

    def show_updating(self, title_text: str = "Sistem Güncelleniyor...", msg: str = "Bağlantı kuruluyor..."):
        self.lbl_title.setText(title_text)
        self.lbl_title.setStyleSheet("color: #f8fafc; border: none; background: transparent;")
        self.lbl_msg.setText(msg)
        self.lbl_msg.setStyleSheet("color: #7dd3fc; border: none; background: transparent;")
        self.progress_bar.setValue(10)
        self.lbl_pct.setText("%10")
        self.setGeometry(0, 0, self.lock_window.width(), self.lock_window.height())
        self.show()
        self.raise_()

    def update_progress(self, percent: int, msg: str):
        self.progress_bar.setValue(percent)
        self.lbl_pct.setText(f"%{percent}")
        self.lbl_msg.setText(msg)

    def show_success(self, msg: str):
        self.progress_bar.setValue(100)
        self.lbl_pct.setText("%100")
        self.lbl_title.setText("✅ Güncelleme Tamamlandı")
        self.lbl_title.setStyleSheet("color: #34d399; border: none; background: transparent;")
        self.lbl_msg.setText(msg)
        self.lbl_msg.setStyleSheet("color: #a7f3d0; border: none; background: transparent;")

    def show_error(self, err: str):
        self.lbl_title.setText("⚠️ Güncelleme Başarısız")
        self.lbl_title.setStyleSheet("color: #f87171; border: none; background: transparent;")
        self.lbl_msg.setText(err)
        self.lbl_msg.setStyleSheet("color: #fca5a5; border: none; background: transparent;")

    def hide_overlay(self):
        self.hide()


class DesktopUpdateBanner(QWidget):
    """Masaüstü açıkken uzaktan güncelleme tetiklendiğinde sağ üstte çıkan kompakt bilgi bandı."""
    def __init__(self):
        super().__init__(None)
        self.setWindowFlags(
            Qt.WindowType.WindowStaysOnTopHint |
            Qt.WindowType.FramelessWindowHint |
            Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.init_ui()

    def init_ui(self):
        self.setFixedSize(360, 108)
        root = QVBoxLayout(self)
        root.setContentsMargins(6, 6, 6, 6)

        card = QFrame()
        card.setStyleSheet("""
            QFrame {
                background: #0b1930;
                border: 2px solid #38bdf8;
                border-radius: 14px;
            }
        """)
        cl = QVBoxLayout(card)
        cl.setContentsMargins(14, 10, 14, 10)
        cl.setSpacing(6)

        self.lbl_title = QLabel("🔄 Sistem Güncelleniyor...")
        self.lbl_title.setFont(QFont("Segoe UI", 10, QFont.Weight.Bold))
        self.lbl_title.setStyleSheet("color: #f8fafc; border: none; background: transparent;")
        cl.addWidget(self.lbl_title)

        self.lbl_msg = QLabel("Yeni sürüm indiriliyor...")
        self.lbl_msg.setFont(QFont("Segoe UI", 9))
        self.lbl_msg.setStyleSheet("color: #7dd3fc; border: none; background: transparent;")
        cl.addWidget(self.lbl_msg)

        self.progress_bar = QProgressBar()
        self.progress_bar.setFixedHeight(8)
        self.progress_bar.setTextVisible(False)
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(10)
        self.progress_bar.setStyleSheet("""
            QProgressBar { background: #060f1e; border: 1px solid #334155; border-radius: 4px; }
            QProgressBar::chunk { background: #38bdf8; border-radius: 3px; }
        """)
        cl.addWidget(self.progress_bar)
        root.addWidget(card)

    def show_top_right(self, title: str, msg: str):
        self.lbl_title.setText(title)
        self.lbl_title.setStyleSheet("color: #f8fafc; border: none; background: transparent;")
        self.lbl_msg.setText(msg)
        self.progress_bar.setValue(10)
        screen = QApplication.primaryScreen()
        if screen:
            geo = screen.availableGeometry()
            self.move(geo.right() - self.width() - 18, geo.top() + 18)
        self.show()
        self.raise_()

    def update_progress(self, percent: int, msg: str):
        self.progress_bar.setValue(percent)
        self.lbl_msg.setText(f"%{percent} — {msg}")

    def show_success(self, msg: str, title: str = "✅ Güncelleme Tamamlandı"):
        self.progress_bar.setValue(100)
        self.lbl_title.setText(title)
        self.lbl_title.setStyleSheet("color: #34d399; border: none; background: transparent;")
        self.lbl_msg.setText(msg)

    def show_error(self, err: str, title: str = "⚠️ Güncelleme Hatası"):
        self.lbl_title.setText(title)
        self.lbl_title.setStyleSheet("color: #f87171; border: none; background: transparent;")
        self.lbl_msg.setText(err)


# -------------------------------------------------------------
# ⚙️ Kilit Ekranı İçine Gömülü Ayarlar Katmanı (In-Window Overlay)
# Sınıf Adı, Okul Adı ve Sunucu Adresi hem klavye hem dokunmatikle değiştirilebilir.
# -------------------------------------------------------------
class SettingsOverlayWidget(QWidget):
    def __init__(self, parent):
        super().__init__(parent)
        self.lock_window = parent
        self.active_input = None
        self.init_ui()
        self.hide()

    def init_ui(self):
        self.setStyleSheet("background: rgba(4, 10, 22, 0.88);")
        layout = QVBoxLayout(self)
        layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.setContentsMargins(20, 15, 20, 15)

        card = QFrame()
        card.setFixedSize(740, 625)
        card.setStyleSheet("""
            QFrame {
                background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #0b1930, stop:1 #0f2240);
                border: 2.5px solid #38bdf8;
                border-radius: 22px;
            }
        """)

        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(30, 20, 30, 20)
        card_layout.setSpacing(8)

        # Başlık ve Kapat Butonu
        header = QHBoxLayout()
        icon = QLabel("⚙️")
        icon.setFont(QFont("Segoe UI Emoji", 22))
        icon.setStyleSheet("border: none; background: transparent;")
        header.addWidget(icon)

        title = QLabel("TAHTA KİLİT — SİSTEM, OKUL VE SINIF AYARLARI")
        title.setFont(QFont("Segoe UI", 14, QFont.Weight.ExtraBold))
        title.setStyleSheet("color: #38bdf8; letter-spacing: 1px; border: none; background: transparent;")
        header.addWidget(title)
        header.addStretch()

        btn_close = QPushButton("✕")
        btn_close.setFixedSize(34, 34)
        btn_close.setFont(QFont("Segoe UI", 13, QFont.Weight.Bold))
        btn_close.setStyleSheet("""
            QPushButton {
                background: rgba(255, 255, 255, 0.08);
                color: #94a3b8;
                border: 1px solid rgba(255, 255, 255, 0.1);
                border-radius: 17px;
            }
            QPushButton:hover { background: #ef4444; color: white; border-color: #ef4444; }
        """)
        btn_close.clicked.connect(self.hide_overlay)
        header.addWidget(btn_close)
        card_layout.addLayout(header)

        # 1. Sınıf / Tahta Adı
        lbl_b = QLabel("🖥️ Sınıf / Tahta Adı (Seçmek için kutuya dokunun veya Tab tuşuna basın):")
        lbl_b.setFont(QFont("Segoe UI", 10, QFont.Weight.Bold))
        lbl_b.setStyleSheet("color: #e2e8f0; border: none; background: transparent;")
        card_layout.addWidget(lbl_b)

        self.input_board = QLineEdit()
        self.input_board.setFont(QFont("Segoe UI", 13, QFont.Weight.Bold))
        self.input_board.setFixedHeight(40)
        self.input_board.installEventFilter(self)
        card_layout.addWidget(self.input_board)

        # 2. Okul / Kurum Adı
        lbl_s = QLabel("🏫 Okul / Kurum Adı (Mobil Müdür Panelinden Merkezi Güncellenir):")
        lbl_s.setFont(QFont("Segoe UI", 10, QFont.Weight.Bold))
        lbl_s.setStyleSheet("color: #e2e8f0; border: none; background: transparent;")
        card_layout.addWidget(lbl_s)

        self.input_school = QLineEdit()
        self.input_school.setFont(QFont("Segoe UI", 12, QFont.Weight.DemiBold))
        self.input_school.setFixedHeight(40)
        self.input_school.setToolTip("Okul adı telefon uygulamasındaki Müdür Paneli üzerinden tüm tahtalara tek tıkla gönderilir.")
        self.input_school.installEventFilter(self)
        card_layout.addWidget(self.input_school)

        # 3. Sunucu WebSocket URL & Tahta Güvenlik Anahtarı (Yan yana kompakt yerleşim)
        url_key_row = QHBoxLayout()
        url_key_row.setSpacing(10)

        url_col = QVBoxLayout()
        url_col.setSpacing(4)
        lbl_u = QLabel("🌐 Sunucu WebSocket Adresi:")
        lbl_u.setFont(QFont("Segoe UI", 10, QFont.Weight.Bold))
        lbl_u.setStyleSheet("color: #cbd5e1; border: none; background: transparent;")
        url_col.addWidget(lbl_u)

        self.input_url = QLineEdit()
        self.input_url.setFont(QFont("Segoe UI", 10))
        self.input_url.setFixedHeight(36)
        self.input_url.installEventFilter(self)
        url_col.addWidget(self.input_url)
        url_key_row.addLayout(url_col, 3)

        key_col = QVBoxLayout()
        key_col.setSpacing(4)
        lbl_k = QLabel("🔑 Tahta Anahtarı (İsteğe Bağlı):")
        lbl_k.setFont(QFont("Segoe UI", 10, QFont.Weight.Bold))
        lbl_k.setStyleSheet("color: #cbd5e1; border: none; background: transparent;")
        key_col.addWidget(lbl_k)

        self.input_board_key = QLineEdit()
        self.input_board_key.setFont(QFont("Segoe UI", 10))
        self.input_board_key.setFixedHeight(36)
        self.input_board_key.setPlaceholderText("Render BOARD_API_KEY")
        self.input_board_key.installEventFilter(self)
        key_col.addWidget(self.input_board_key)
        url_key_row.addLayout(key_col, 2)

        card_layout.addLayout(url_key_row)

        self.inputs_list = [self.input_board, self.input_school, self.input_url, self.input_board_key]
        self.active_input = self.input_board
        self._update_input_styles()

        # Dokunmatik Sanal Klavye (Tahta Üzerinde Kolay Sınıf & Okul Adı Yazımı İçin)
        kb_frame = QFrame()
        kb_frame.setStyleSheet("background: rgba(7, 16, 32, 0.82); border: 1px solid #334155; border-radius: 14px; padding: 4px;")
        kb_layout = QVBoxLayout(kb_frame)
        kb_layout.setContentsMargins(8, 6, 8, 6)
        kb_layout.setSpacing(5)

        rows = [
            ["1", "2", "3", "4", "5", "6", "7", "8", "9", "0", "-", "."],
            ["A", "B", "C", "Ç", "D", "E", "F", "G", "Ğ", "H", "I", "İ"],
            ["J", "K", "L", "M", "N", "O", "Ö", "P", "R", "S", "Ş", "T"],
            ["U", "Ü", "V", "Y", "Z", "/", ":", "_"],
        ]
        for r_idx, r in enumerate(rows):
            row_layout = QHBoxLayout()
            row_layout.setSpacing(4)
            for ch in r:
                b = QPushButton(ch)
                b.setFixedHeight(32)
                b.setFont(QFont("Segoe UI", 10, QFont.Weight.Bold))
                b.setStyleSheet("""
                    QPushButton {
                        background: #1e293b; color: #f8fafc;
                        border: 1px solid #475569; border-radius: 7px;
                    }
                    QPushButton:pressed { background: #38bdf8; color: #0f172a; }
                """)
                b.clicked.connect(lambda _, c=ch: self._append_char(c))
                row_layout.addWidget(b)

            if r_idx == 3:
                btn_space = QPushButton("␣ BOŞLUK")
                btn_space.setFixedHeight(32)
                btn_space.setFont(QFont("Segoe UI", 10, QFont.Weight.Bold))
                btn_space.setStyleSheet("""
                    QPushButton {
                        background: #334155; color: #38bdf8;
                        border: 1px solid #38bdf8; border-radius: 7px;
                    }
                    QPushButton:pressed { background: #38bdf8; color: #0f172a; }
                """)
                btn_space.clicked.connect(lambda: self._append_char(" "))
                row_layout.addWidget(btn_space, 2)

            kb_layout.addLayout(row_layout)

        action_row = QHBoxLayout()
        action_row.setSpacing(6)
        for preset in ["9-A", "9-B", "10-A", "11-A", "12-A"]:
            pb = QPushButton(preset)
            pb.setFixedHeight(32)
            pb.setFont(QFont("Segoe UI", 10, QFont.Weight.Bold))
            pb.setStyleSheet("""
                QPushButton {
                    background: rgba(56, 189, 248, 0.15); color: #38bdf8;
                    border: 1px solid rgba(56, 189, 248, 0.35); border-radius: 7px;
                }
                QPushButton:pressed { background: #38bdf8; color: #0f172a; }
            """)
            pb.clicked.connect(lambda _, p=preset: self.input_board.setText(p))
            action_row.addWidget(pb)

        btn_bs = QPushButton("⌫ Sil")
        btn_bs.setFixedHeight(32)
        btn_bs.setFont(QFont("Segoe UI", 10, QFont.Weight.Bold))
        btn_bs.setStyleSheet("""
            QPushButton { background: #f59e0b; color: #0f172a; border-radius: 7px; border: none; }
            QPushButton:pressed { background: #d97706; }
        """)
        btn_bs.clicked.connect(self._backspace_char)
        action_row.addWidget(btn_bs)

        btn_clr = QPushButton("Temizle")
        btn_clr.setFixedHeight(32)
        btn_clr.setFont(QFont("Segoe UI", 10, QFont.Weight.Bold))
        btn_clr.setStyleSheet("""
            QPushButton { background: #ef4444; color: #ffffff; border-radius: 7px; border: none; }
            QPushButton:pressed { background: #dc2626; }
        """)
        btn_clr.clicked.connect(self._clear_active)
        action_row.addWidget(btn_clr)

        kb_layout.addLayout(action_row)
        card_layout.addWidget(kb_frame)

        # Cihaz ID ve Donanım Bilgisi (Klon Korumalı Benzersiz Kimlik)
        hw_info_box = QHBoxLayout()
        hw_info_box.setSpacing(8)
        self.lbl_dev_info = QLabel(f"🆔 Cihaz Kimliği: {self.lock_window.cihaz_id} (Fiziksel Donanıma Özgü)")
        self.lbl_dev_info.setFont(QFont("Segoe UI", 9, QFont.Weight.Bold))
        self.lbl_dev_info.setStyleSheet("color: #38bdf8; border: none; background: transparent;")
        hw_info_box.addWidget(self.lbl_dev_info, 1)

        self.btn_regen_id = QPushButton("🔄 Kimliği Yenile")
        self.btn_regen_id.setFixedHeight(28)
        self.btn_regen_id.setFont(QFont("Segoe UI", 9, QFont.Weight.Bold))
        self.btn_regen_id.setStyleSheet("""
            QPushButton {
                background: rgba(56, 189, 248, 0.15); color: #38bdf8;
                border: 1px solid rgba(56, 189, 248, 0.4); border-radius: 6px; padding: 0 8px;
            }
            QPushButton:hover { background: #38bdf8; color: #0f172a; }
        """)
        self.btn_regen_id.setToolTip("Tahtanın fiziksel ağ kartını yeniden tarayarak benzersiz yeni bir ID üretir.")
        self.btn_regen_id.clicked.connect(self.regenerate_device_id)
        hw_info_box.addWidget(self.btn_regen_id)
        card_layout.addLayout(hw_info_box)

        # Bilgi Notu & Canlı Durum
        self.lbl_status = QLabel("💡 Not: Sınıf adı bu tahtaya özeldir. Okul adı ise telefondaki Müdür Panelinden tüm tahtalara tek tıkla gönderilir.")
        self.lbl_status.setFont(QFont("Segoe UI", 10))
        self.lbl_status.setStyleSheet("color: #94a3b8; border: none; background: transparent;")
        card_layout.addWidget(self.lbl_status)

        # Görsel İlerleme Çubuğu (Güncelleme esnasında gösterilir)
        self.progress_bar = QProgressBar()
        self.progress_bar.setFixedHeight(12)
        self.progress_bar.setTextVisible(False)
        self.progress_bar.setStyleSheet("""
            QProgressBar {
                background: #060f1e;
                border: 1px solid #334155;
                border-radius: 6px;
            }
            QProgressBar::chunk {
                background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #0284c7, stop:1 #38bdf8);
                border-radius: 5px;
            }
        """)
        self.progress_bar.hide()
        card_layout.addWidget(self.progress_bar)

        # Butonlar
        btn_box = QHBoxLayout()
        btn_box.setSpacing(10)

        self.btn_save = QPushButton("💾 Kaydet (Enter)")
        self.btn_save.setFixedHeight(42)
        self.btn_save.setFont(QFont("Segoe UI", 11, QFont.Weight.Bold))
        self.btn_save.setStyleSheet("""
            QPushButton {
                background: #10b981;
                color: #ffffff;
                border-radius: 12px;
                border: none;
            }
            QPushButton:hover { background: #059669; }
            QPushButton:pressed { background: #047857; }
        """)
        self.btn_save.clicked.connect(self.save_settings)
        btn_box.addWidget(self.btn_save, 2)

        self.btn_update = QPushButton("🔄 Güncelle (GitHub)")
        self.btn_update.setFixedHeight(42)
        self.btn_update.setFont(QFont("Segoe UI", 11, QFont.Weight.Bold))
        self.btn_update.setStyleSheet("""
            QPushButton {
                background: #2563eb;
                color: #ffffff;
                border-radius: 12px;
                border: none;
            }
            QPushButton:hover { background: #1d4ed8; }
            QPushButton:pressed { background: #1e40af; }
        """)
        self.btn_update.clicked.connect(self.trigger_update)
        btn_box.addWidget(self.btn_update, 2)

        self.btn_cancel = QPushButton("İptal (Esc)")
        self.btn_cancel.setFixedHeight(42)
        self.btn_cancel.setFont(QFont("Segoe UI", 11, QFont.Weight.Bold))
        self.btn_cancel.setStyleSheet("""
            QPushButton {
                background: rgba(255, 255, 255, 0.08);
                color: #cbd5e1;
                border-radius: 12px;
                border: 1px solid rgba(255, 255, 255, 0.1);
            }
            QPushButton:hover { background: rgba(255, 255, 255, 0.15); color: #fff; }
        """)
        self.btn_cancel.clicked.connect(self.hide_overlay)
        btn_box.addWidget(self.btn_cancel, 1)

        card_layout.addLayout(btn_box)
        layout.addWidget(card)

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Type.MouseButtonPress:
            if obj in self.inputs_list:
                self.active_input = obj
                self._update_input_styles()
        return super().eventFilter(obj, event)

    def _update_input_styles(self):
        active_css = """
            QLineEdit {
                background: #060f1e;
                color: #ffffff;
                border: 2.5px solid #38bdf8;
                border-radius: 10px;
                padding: 0 14px;
            }
        """
        inactive_css = """
            QLineEdit {
                background: #060f1e;
                color: #94a3b8;
                border: 1.5px solid #334155;
                border-radius: 10px;
                padding: 0 14px;
            }
        """
        for inp in self.inputs_list:
            inp.setStyleSheet(active_css if inp == self.active_input else inactive_css)

    def _append_char(self, ch: str):
        target = self.active_input or self.input_board
        target.setText(target.text() + ch)

    def _backspace_char(self):
        target = self.active_input or self.input_board
        t = target.text()
        if t:
            target.setText(t[:-1])

    def _clear_active(self):
        target = self.active_input or self.input_board
        target.clear()

    def handle_key_event(self, event: QKeyEvent):
        """Ana pencereden yakalanan fiziksel klavye tuşlarını doğrudan aktif kutuya yazar."""
        key = event.key()
        if key == Qt.Key.Key_Escape:
            self.hide_overlay()
            return
        if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.save_settings()
            return
        if key in (Qt.Key.Key_Tab, Qt.Key.Key_Down):
            idx = self.inputs_list.index(self.active_input) if self.active_input in self.inputs_list else 0
            self.active_input = self.inputs_list[(idx + 1) % len(self.inputs_list)]
            self._update_input_styles()
            return
        if key == Qt.Key.Key_Up:
            idx = self.inputs_list.index(self.active_input) if self.active_input in self.inputs_list else 0
            self.active_input = self.inputs_list[(idx - 1) % len(self.inputs_list)]
            self._update_input_styles()
            return
        if key == Qt.Key.Key_Backspace:
            self._backspace_char()
            return
        if key == Qt.Key.Key_Delete:
            self._clear_active()
            return

        text = event.text()
        if text and len(text) == 1 and text.isprintable():
            self._append_char(text)

    def show_settings(self):
        self.input_board.setText(self.lock_window.sinif_adi)
        self.input_school.setText(self.lock_window.okul_adi)
        self.input_url.setText(self.lock_window.sunucu_url)
        if hasattr(self, "input_board_key"):
            self.input_board_key.setText(self.lock_window.tahta_anahtar)
        if hasattr(self, "lbl_dev_info"):
            self.lbl_dev_info.setText(f"🆔 Cihaz Kimliği: {self.lock_window.cihaz_id} (Fiziksel Donanıma Özgü)")
        self.active_input = self.input_board
        self._update_input_styles()
        self.lbl_status.setText("💡 Not: Sınıf adı bu tahtaya özeldir. Okul adı ise telefondaki Müdür Panelinden tüm tahtalara tek tıkla gönderilir.")
        self.lbl_status.setStyleSheet("color: #94a3b8; border: none; background: transparent;")
        self.setGeometry(0, 0, self.lock_window.width(), self.lock_window.height())
        self.show()
        self.raise_()

    def regenerate_device_id(self):
        """Tahtanın fiziksel ağ kartını yeniden tarayıp yeni bir cihaz kimliği üretir."""
        new_id = get_device_id(self.lock_window.cfg, force_regenerate=True)
        self.lock_window.cihaz_id = new_id
        if hasattr(self, "lbl_dev_info"):
            self.lbl_dev_info.setText(f"🆔 Cihaz Kimliği: {new_id} (Yenilendi)")
        if hasattr(self.lock_window, "lbl_dev_header") and self.lock_window.lbl_dev_header:
            self.lock_window.lbl_dev_header.setText(f"🆔 {new_id}")
        self.lock_window.generate_qr()
        if hasattr(self.lock_window, "ws_thread") and self.lock_window.ws_thread:
            self.lock_window.ws_thread.device_id = new_id
            self.lock_window.ws_thread._build_url()
        self.lbl_status.setText(f"✅ Yeni Cihaz Kimliği atandı: {new_id}")
        self.lbl_status.setStyleSheet("color: #38bdf8; font-weight: bold; border: none; background: transparent;")

    def hide_overlay(self):
        self.hide()
        if self.lock_window.is_locked:
            self.lock_window._ensure_keyboard_grab()

    def save_settings(self):
        new_name = self.input_board.text().strip() or "9-A"
        new_school = self.input_school.text().strip() or "T.C. MİLLÎ EĞİTİM BAKANLIĞI — ETKİLEŞİMLİ TAHTA SİSTEMİ"
        new_url = self.input_url.text().strip()
        new_board_key = self.input_board_key.text().strip() if hasattr(self, "input_board_key") else None
        self.lock_window.apply_new_settings(new_name, new_url, new_school, new_board_key=new_board_key)
        self.lbl_status.setText("✅ Ayarlar başarıyla kaydedildi ve uygulandı!")
        self.lbl_status.setStyleSheet("color: #34d399; font-weight: bold; border: none; background: transparent;")
        QTimer.singleShot(600, self.hide_overlay)

    def trigger_update(self):
        self.btn_update.setEnabled(False)
        self.btn_save.setEnabled(False)
        self.btn_cancel.setEnabled(False)
        self.progress_bar.show()
        self.progress_bar.setValue(10)
        self.lbl_status.setText("🔄 GitHub ile bağlantı kuruluyor, lütfen bekleyiniz...")
        self.lbl_status.setStyleSheet("color: #38bdf8; font-weight: bold; border: none; background: transparent;")

        self.update_thread = UpdateWorkerThread(
            only_if_newer=False,
            server_ws_url=getattr(self.lock_window, "sunucu_url", ""),
            board_key=getattr(self.lock_window, "tahta_anahtar", ""),
            totp_secret=getattr(self.lock_window, "totp_secret", ""),
        )
        self.update_thread.progress_changed.connect(self._on_update_progress)
        self.update_thread.finished_success.connect(self._on_update_success)
        self.update_thread.failed_error.connect(self._on_update_error)
        self.update_thread.start()

    def _on_update_progress(self, percent: int, msg: str):
        self.progress_bar.setValue(percent)
        self.lbl_status.setText(msg)

    def _on_update_success(self, msg: str):
        self.progress_bar.setValue(100)
        self.lbl_status.setText(f"🎉 {msg}")
        self.lbl_status.setStyleSheet("color: #34d399; font-weight: bold; border: none; background: transparent;")
        QTimer.singleShot(1800, self._restart_application)

    def _on_update_error(self, err: str):
        self.progress_bar.hide()
        self.btn_update.setEnabled(True)
        self.btn_save.setEnabled(True)
        self.btn_cancel.setEnabled(True)
        self.lbl_status.setText(f"❌ {err}")
        self.lbl_status.setStyleSheet("color: #ef4444; font-weight: bold; border: none; background: transparent;")

    def _restart_application(self):
        self.lock_window.restart_application()


# -------------------------------------------------------------
# 🛡️ Kilit Ekranı İçine Gömülü Yönetici Çıkış Katmanı (Ctrl+Shift+Q)
# -------------------------------------------------------------
class AdminExitOverlayWidget(QWidget):
    def __init__(self, parent):
        super().__init__(parent)
        self.lock_window = parent
        self.init_ui()
        self.hide()

    def init_ui(self):
        self.setStyleSheet("background: rgba(4, 10, 22, 0.90);")
        layout = QVBoxLayout(self)
        layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.setContentsMargins(20, 20, 20, 20)

        card = QFrame()
        card.setFixedSize(560, 480)
        card.setStyleSheet("""
            QFrame {
                background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #1e1b2e, stop:1 #0b1629);
                border: 2.5px solid #ef4444;
                border-radius: 22px;
            }
        """)

        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(32, 24, 32, 24)
        card_layout.setSpacing(12)

        header = QHBoxLayout()
        icon = QLabel("🛡️")
        icon.setFont(QFont("Segoe UI Emoji", 26))
        icon.setStyleSheet("border: none; background: transparent;")
        header.addWidget(icon)

        title = QLabel("TAHTA KİLİT — YÖNETİCİ ÇIKIŞI")
        title.setFont(QFont("Segoe UI", 15, QFont.Weight.ExtraBold))
        title.setStyleSheet("color: #f87171; letter-spacing: 1.5px; border: none; background: transparent;")
        header.addWidget(title)
        header.addStretch()

        btn_close = QPushButton("✕")
        btn_close.setFixedSize(36, 36)
        btn_close.setFont(QFont("Segoe UI", 14, QFont.Weight.Bold))
        btn_close.setStyleSheet("""
            QPushButton {
                background: rgba(255, 255, 255, 0.08);
                color: #94a3b8;
                border: 1px solid rgba(255, 255, 255, 0.1);
                border-radius: 18px;
            }
            QPushButton:hover { background: #ef4444; color: white; }
        """)
        btn_close.clicked.connect(self.hide_overlay)
        header.addWidget(btn_close)
        card_layout.addLayout(header)

        desc = QLabel("Kilit uygulamasını tamamen kapatmak için yönetici şifresini girin (Klavyeden veya dokunmatik tuşlarla):")
        desc.setFont(QFont("Segoe UI", 11))
        desc.setStyleSheet("color: #cbd5e1; border: none; background: transparent;")
        desc.setWordWrap(True)
        card_layout.addWidget(desc)

        self.input_pwd = QLineEdit()
        self.input_pwd.setEchoMode(QLineEdit.EchoMode.Password)
        self.input_pwd.setFont(QFont("Segoe UI", 16, QFont.Weight.Bold))
        self.input_pwd.setFixedHeight(48)
        self.input_pwd.setPlaceholderText("Yönetici şifresi...")
        self.input_pwd.setStyleSheet("""
            QLineEdit {
                background: #060f1e;
                color: #ffffff;
                border: 2.5px solid #ef4444;
                border-radius: 12px;
                padding: 0 16px;
                letter-spacing: 4px;
            }
        """)
        card_layout.addWidget(self.input_pwd)

        # Dokunmatik Sanal Klavye (Tüm Karakterler)
        pad_frame = QFrame()
        pad_frame.setStyleSheet("background: rgba(7, 16, 32, 0.85); border: 1px solid #334155; border-radius: 14px; padding: 4px;")
        pad_layout = QVBoxLayout(pad_frame)
        pad_layout.setContentsMargins(8, 6, 8, 6)
        pad_layout.setSpacing(5)

        row1 = QHBoxLayout()
        row1.setSpacing(4)
        for ch in ["1", "2", "3", "4", "5", "6", "7", "8", "9", "0"]:
            b = QPushButton(ch)
            b.setFixedHeight(34)
            b.setFont(QFont("Segoe UI", 11, QFont.Weight.Bold))
            b.setStyleSheet("""
                QPushButton { background: #1e293b; color: #fff; border: 1px solid #475569; border-radius: 7px; }
                QPushButton:pressed { background: #ef4444; color: #fff; }
            """)
            b.clicked.connect(lambda _, c=ch: self._append_char(c))
            row1.addWidget(b)
        pad_layout.addLayout(row1)

        row2 = QHBoxLayout()
        row2.setSpacing(4)
        for ch in ["a", "b", "c", "d", "e", "f", "g", "h", "i", "j", "k", "l", "m"]:
            b = QPushButton(ch)
            b.setFixedHeight(32)
            b.setFont(QFont("Segoe UI", 10, QFont.Weight.Bold))
            b.setStyleSheet("""
                QPushButton { background: #1e293b; color: #e2e8f0; border: 1px solid #334155; border-radius: 6px; }
                QPushButton:pressed { background: #ef4444; color: #fff; }
            """)
            b.clicked.connect(lambda _, c=ch: self._append_char(c))
            row2.addWidget(b)
        pad_layout.addLayout(row2)

        row3 = QHBoxLayout()
        row3.setSpacing(4)
        for ch in ["n", "o", "p", "r", "s", "t", "u", "v", "y", "z", "_", ".", "-"]:
            b = QPushButton(ch)
            b.setFixedHeight(32)
            b.setFont(QFont("Segoe UI", 10, QFont.Weight.Bold))
            b.setStyleSheet("""
                QPushButton { background: #1e293b; color: #e2e8f0; border: 1px solid #334155; border-radius: 6px; }
                QPushButton:pressed { background: #ef4444; color: #fff; }
            """)
            b.clicked.connect(lambda _, c=ch: self._append_char(c))
            row3.addWidget(b)
        pad_layout.addLayout(row3)

        row4 = QHBoxLayout()
        row4.setSpacing(8)
        btn_bs = QPushButton("⌫ Sil")
        btn_bs.setFixedHeight(32)
        btn_bs.setFont(QFont("Segoe UI", 10, QFont.Weight.Bold))
        btn_bs.setStyleSheet("QPushButton { background: #f59e0b; color: #0f172a; border-radius: 7px; border: none; font-weight: bold; }")
        btn_bs.clicked.connect(self._backspace_char)
        row4.addWidget(btn_bs, 1)

        btn_clr = QPushButton("Temizle")
        btn_clr.setFixedHeight(32)
        btn_clr.setFont(QFont("Segoe UI", 10, QFont.Weight.Bold))
        btn_clr.setStyleSheet("QPushButton { background: #475569; color: #fff; border-radius: 7px; border: none; }")
        btn_clr.clicked.connect(self.input_pwd.clear)
        row4.addWidget(btn_clr, 1)
        pad_layout.addLayout(row4)

        card_layout.addWidget(pad_frame)

        self.lbl_error = QLabel("")
        self.lbl_error.setFont(QFont("Segoe UI", 11, QFont.Weight.Bold))
        self.lbl_error.setStyleSheet("color: #ef4444; border: none; background: transparent;")
        self.lbl_error.setAlignment(Qt.AlignmentFlag.AlignCenter)
        card_layout.addWidget(self.lbl_error)

        btn_box = QHBoxLayout()
        btn_box.setSpacing(12)

        btn_exit = QPushButton("🛑 Kilit Ekranını Kapat (Enter)")
        btn_exit.setFixedHeight(45)
        btn_exit.setFont(QFont("Segoe UI", 12, QFont.Weight.Bold))
        btn_exit.setStyleSheet("""
            QPushButton {
                background: #ef4444;
                color: white;
                border-radius: 12px;
                border: none;
            }
            QPushButton:hover { background: #dc2626; }
            QPushButton:pressed { background: #b91c1c; }
        """)
        btn_exit.clicked.connect(self.verify_exit)
        btn_box.addWidget(btn_exit, 2)

        btn_cancel = QPushButton("İptal (Esc)")
        btn_cancel.setFixedHeight(45)
        btn_cancel.setFont(QFont("Segoe UI", 12, QFont.Weight.Bold))
        btn_cancel.setStyleSheet("""
            QPushButton {
                background: rgba(255, 255, 255, 0.08);
                color: #cbd5e1;
                border-radius: 12px;
                border: 1px solid rgba(255, 255, 255, 0.1);
            }
            QPushButton:hover { background: rgba(255, 255, 255, 0.15); color: #fff; }
        """)
        btn_cancel.clicked.connect(self.hide_overlay)
        btn_box.addWidget(btn_cancel, 1)

        card_layout.addLayout(btn_box)
        layout.addWidget(card)

    def _append_char(self, ch: str):
        self.lbl_error.clear()
        self.input_pwd.setText(self.input_pwd.text() + ch)

    def _backspace_char(self):
        self.lbl_error.clear()
        t = self.input_pwd.text()
        if t:
            self.input_pwd.setText(t[:-1])

    def handle_key_event(self, event: QKeyEvent):
        key = event.key()
        if key == Qt.Key.Key_Escape:
            self.hide_overlay()
            return
        if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.verify_exit()
            return
        if key == Qt.Key.Key_Backspace:
            self._backspace_char()
            return
        if key == Qt.Key.Key_Delete:
            self.input_pwd.clear()
            return

        text = event.text()
        if text and len(text) == 1 and text.isprintable():
            self._append_char(text)

    def show_prompt(self):
        self.input_pwd.clear()
        if not hasattr(self, "lockout_guard"):
            self.lockout_guard = LocalLockoutGuard()
        rem = self.lockout_guard.remaining_seconds()
        if rem > 0:
            self.lbl_error.setText(f"⏳ Çok fazla hatalı deneme! {rem} sn bekleyiniz.")
        else:
            self.lbl_error.clear()
        self.setGeometry(0, 0, self.lock_window.width(), self.lock_window.height())
        self.show()
        self.raise_()
        self.input_pwd.setFocus()

    def hide_overlay(self):
        self.hide()
        if self.lock_window.is_locked:
            self.lock_window._ensure_keyboard_grab()

    def verify_exit(self):
        if not hasattr(self, "lockout_guard"):
            self.lockout_guard = LocalLockoutGuard()
        rem = self.lockout_guard.remaining_seconds()
        if rem > 0:
            self.lbl_error.setText(f"⏳ Çok fazla hatalı deneme! {rem} sn bekleyiniz.")
            self.input_pwd.clear()
            return

        pwd = self.input_pwd.text().strip()
        if verify_local_secret(pwd, self.lock_window.yonetici_sifre):
            self.lockout_guard.record_success()
            self.lock_window.is_locked = False
            try:
                self.lock_window.releaseKeyboard()
            except Exception:
                pass
            QApplication.quit()
        else:
            lock_sec = self.lockout_guard.record_failure()
            if lock_sec > 0:
                self.lbl_error.setText(f"⏳ Çok fazla hatalı deneme! {lock_sec} sn kilitlendi.")
            else:
                self.lbl_error.setText("❌ Hatalı yönetici şifresi!")
            self.input_pwd.clear()


# -------------------------------------------------------------
# ⚙️ Ayarlar Öncesi Yönetici Doğrulama Katmanı
# -------------------------------------------------------------
class AdminSettingsAuthOverlayWidget(QWidget):
    def __init__(self, parent):
        super().__init__(parent)
        self.lock_window = parent
        self.init_ui()
        self.hide()

    def init_ui(self):
        self.setStyleSheet("background: rgba(4, 10, 22, 0.90);")
        layout = QVBoxLayout(self)
        layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.setContentsMargins(20, 20, 20, 20)

        card = QFrame()
        card.setFixedSize(580, 490)
        card.setStyleSheet("""
            QFrame {
                background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #0b1e38, stop:1 #061122);
                border: 2.5px solid #38bdf8;
                border-radius: 22px;
            }
        """)

        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(32, 24, 32, 24)
        card_layout.setSpacing(10)

        header = QHBoxLayout()
        icon = QLabel("⚙️")
        icon.setFont(QFont("Segoe UI Emoji", 24))
        icon.setStyleSheet("border: none; background: transparent;")
        header.addWidget(icon)

        title = QLabel("YÖNETİCİ DOĞRULAMA")
        title.setFont(QFont("Segoe UI", 15, QFont.Weight.ExtraBold))
        title.setStyleSheet("color: #38bdf8; letter-spacing: 1.5px; border: none; background: transparent;")
        header.addWidget(title)
        header.addStretch()

        btn_close = QPushButton("✕")
        btn_close.setFixedSize(36, 36)
        btn_close.setFont(QFont("Segoe UI", 14, QFont.Weight.Bold))
        btn_close.setStyleSheet("""
            QPushButton {
                background: rgba(255, 255, 255, 0.08);
                color: #94a3b8;
                border: 1px solid rgba(255, 255, 255, 0.1);
                border-radius: 18px;
            }
            QPushButton:hover { background: #ef4444; color: white; }
        """)
        btn_close.clicked.connect(self.hide_overlay)
        header.addWidget(btn_close)
        card_layout.addLayout(header)

        desc = QLabel("Sistem, okul ve sınıf ayarlarına erişmek için yetkili şifresini giriniz:")
        desc.setFont(QFont("Segoe UI", 11))
        desc.setStyleSheet("color: #cbd5e1; border: none; background: transparent;")
        desc.setWordWrap(True)
        card_layout.addWidget(desc)

        self.input_pwd = QLineEdit()
        self.input_pwd.setEchoMode(QLineEdit.EchoMode.Password)
        self.input_pwd.setFont(QFont("Segoe UI", 16, QFont.Weight.Bold))
        self.input_pwd.setFixedHeight(46)
        self.input_pwd.setPlaceholderText("Yönetici şifresini giriniz...")
        self.input_pwd.setStyleSheet("""
            QLineEdit {
                background: #060f1e;
                color: #ffffff;
                border: 2.5px solid #38bdf8;
                border-radius: 12px;
                padding: 0 16px;
                letter-spacing: 3px;
            }
        """)
        card_layout.addWidget(self.input_pwd)

        pad_frame = QFrame()
        pad_frame.setStyleSheet("background: rgba(7, 16, 32, 0.85); border: 1px solid #334155; border-radius: 14px; padding: 4px;")
        pad_layout = QVBoxLayout(pad_frame)
        pad_layout.setContentsMargins(8, 6, 8, 6)
        pad_layout.setSpacing(5)

        # 1. Satır: Rakamlar
        row1 = QHBoxLayout()
        row1.setSpacing(4)
        for ch in ["1", "2", "3", "4", "5", "6", "7", "8", "9", "0"]:
            b = QPushButton(ch)
            b.setFixedHeight(34)
            b.setFont(QFont("Segoe UI", 11, QFont.Weight.Bold))
            b.setStyleSheet("""
                QPushButton { background: #1e293b; color: #fff; border: 1px solid #475569; border-radius: 7px; }
                QPushButton:pressed { background: #38bdf8; color: #0f172a; }
            """)
            b.clicked.connect(lambda _, c=ch: self._append_char(c))
            row1.addWidget(b)
        pad_layout.addLayout(row1)

        # 2. Satır: Harfler (A - M)
        row2 = QHBoxLayout()
        row2.setSpacing(4)
        for ch in ["a", "b", "c", "d", "e", "f", "g", "h", "i", "j", "k", "l", "m"]:
            b = QPushButton(ch)
            b.setFixedHeight(32)
            b.setFont(QFont("Segoe UI", 10, QFont.Weight.Bold))
            b.setStyleSheet("""
                QPushButton { background: #1e293b; color: #e2e8f0; border: 1px solid #334155; border-radius: 6px; }
                QPushButton:pressed { background: #38bdf8; color: #0f172a; }
            """)
            b.clicked.connect(lambda _, c=ch: self._append_char(c))
            row2.addWidget(b)
        pad_layout.addLayout(row2)

        # 3. Satır: Harfler (N - Z) ve Karakterler
        row3 = QHBoxLayout()
        row3.setSpacing(4)
        for ch in ["n", "o", "p", "r", "s", "t", "u", "v", "y", "z", "_", ".", "-"]:
            b = QPushButton(ch)
            b.setFixedHeight(32)
            b.setFont(QFont("Segoe UI", 10, QFont.Weight.Bold))
            b.setStyleSheet("""
                QPushButton { background: #1e293b; color: #e2e8f0; border: 1px solid #334155; border-radius: 6px; }
                QPushButton:pressed { background: #38bdf8; color: #0f172a; }
            """)
            b.clicked.connect(lambda _, c=ch: self._append_char(c))
            row3.addWidget(b)
        pad_layout.addLayout(row3)

        # 4. Satır: Sil ve Temizle
        row4 = QHBoxLayout()
        row4.setSpacing(8)
        btn_bs = QPushButton("⌫ Sil")
        btn_bs.setFixedHeight(32)
        btn_bs.setFont(QFont("Segoe UI", 10, QFont.Weight.Bold))
        btn_bs.setStyleSheet("QPushButton { background: #f59e0b; color: #0f172a; border-radius: 7px; border: none; font-weight: bold; }")
        btn_bs.clicked.connect(self._backspace_char)
        row4.addWidget(btn_bs, 1)

        btn_clr = QPushButton("Temizle")
        btn_clr.setFixedHeight(32)
        btn_clr.setFont(QFont("Segoe UI", 10, QFont.Weight.Bold))
        btn_clr.setStyleSheet("QPushButton { background: #475569; color: #fff; border-radius: 7px; border: none; }")
        btn_clr.clicked.connect(self.input_pwd.clear)
        row4.addWidget(btn_clr, 1)
        pad_layout.addLayout(row4)

        card_layout.addWidget(pad_frame)

        self.lbl_error = QLabel("")
        self.lbl_error.setFont(QFont("Segoe UI", 11, QFont.Weight.Bold))
        self.lbl_error.setStyleSheet("color: #ef4444; border: none; background: transparent;")
        self.lbl_error.setAlignment(Qt.AlignmentFlag.AlignCenter)
        card_layout.addWidget(self.lbl_error)

        btn_box = QHBoxLayout()
        btn_box.setSpacing(12)

        btn_login = QPushButton("⚙️ Ayarları Aç (Enter)")
        btn_login.setFixedHeight(44)
        btn_login.setFont(QFont("Segoe UI", 11, QFont.Weight.Bold))
        btn_login.setStyleSheet("""
            QPushButton {
                background: #0284c7;
                color: white;
                border-radius: 11px;
                border: none;
            }
            QPushButton:hover { background: #0369a1; }
            QPushButton:pressed { background: #075985; }
        """)
        btn_login.clicked.connect(self.verify_auth)
        btn_box.addWidget(btn_login, 2)

        btn_cancel = QPushButton("İptal (Esc)")
        btn_cancel.setFixedHeight(44)
        btn_cancel.setFont(QFont("Segoe UI", 11, QFont.Weight.Bold))
        btn_cancel.setStyleSheet("""
            QPushButton {
                background: rgba(255, 255, 255, 0.08);
                color: #cbd5e1;
                border-radius: 11px;
                border: 1px solid rgba(255, 255, 255, 0.1);
            }
            QPushButton:hover { background: rgba(255, 255, 255, 0.15); color: #fff; }
        """)
        btn_cancel.clicked.connect(self.hide_overlay)
        btn_box.addWidget(btn_cancel, 1)

        card_layout.addLayout(btn_box)
        layout.addWidget(card)

    def _append_char(self, ch: str):
        self.lbl_error.clear()
        self.input_pwd.setText(self.input_pwd.text() + ch)

    def _backspace_char(self):
        self.lbl_error.clear()
        t = self.input_pwd.text()
        if t:
            self.input_pwd.setText(t[:-1])

    def handle_key_event(self, event: QKeyEvent):
        key = event.key()
        if key == Qt.Key.Key_Escape:
            self.hide_overlay()
            return
        if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.verify_auth()
            return
        if key == Qt.Key.Key_Backspace:
            self._backspace_char()
            return
        if key == Qt.Key.Key_Delete:
            self.input_pwd.clear()
            return

        text = event.text()
        if text and len(text) == 1 and text.isprintable():
            self._append_char(text)

    def show_prompt(self):
        self.input_pwd.clear()
        self.lbl_error.clear()
        self.setGeometry(0, 0, self.lock_window.width(), self.lock_window.height())
        self.show()
        self.raise_()
        self.input_pwd.setFocus()

    def hide_overlay(self):
        self.hide()
        if self.lock_window.is_locked:
            self.lock_window._ensure_keyboard_grab()

    def verify_auth(self):
        if not hasattr(self, "lockout_guard"):
            self.lockout_guard = LocalLockoutGuard()
        rem = self.lockout_guard.remaining_seconds()
        if rem > 0:
            self.lbl_error.setText(f"⏳ Çok fazla hatalı deneme! {rem} sn bekleyiniz.")
            self.input_pwd.clear()
            return

        pwd = self.input_pwd.text().strip()
        if verify_local_secret(pwd, self.lock_window.yonetici_sifre):
            self.lockout_guard.record_success()
            self.hide_overlay()
            if hasattr(self.lock_window, "settings_overlay") and self.lock_window.settings_overlay:
                self.lock_window.settings_overlay.show_settings()
        else:
            lock_sec = self.lockout_guard.record_failure()
            if lock_sec > 0:
                self.lbl_error.setText(f"⏳ Çok fazla hatalı deneme! {lock_sec} sn kilitlendi.")
            else:
                self.lbl_error.setText("❌ Hatalı yönetici şifresi!")
            self.input_pwd.clear()


# -------------------------------------------------------------
# ✨ Özel Vektörel Çizim Bileşenleri (Sıfır Piksel Kırılması & Gerçek Buzlu Cam)
# Qt QSS border-radius kırılmalarını önlemek için QPainter Antialiasing kullanılır.
# -------------------------------------------------------------
class AmbientBackgroundWidget(QWidget):
    """Arka planda modern siber-uzay ışık küreleri (Aurora), devre yolları (Circuit Traces) ve filigran deseni çizer."""
    def __init__(self, parent=None):
        super().__init__(parent)
        self._watermark_pix = None
        wm_path = get_asset_path("mercan_robotik_icon.png")
        if os.path.exists(wm_path):
            self._watermark_pix = QPixmap(wm_path)
        # Performans: Desenli arka plan bir kez çizilip önbelleğe alınır.
        # Kenar ışık animasyonu her karede yalnızca bu hazır görüntüyü kopyalar (düşük CPU).
        self._bg_cache = None

    def resizeEvent(self, event):
        self._bg_cache = None
        super().resizeEvent(event)

    def paintEvent(self, event):
        if self._bg_cache is None or self._bg_cache.size() != self.size():
            self._bg_cache = QPixmap(self.size())
            cache_painter = QPainter(self._bg_cache)
            self._paint_scene(cache_painter)
            cache_painter.end()
        painter = QPainter(self)
        painter.drawPixmap(event.rect(), self._bg_cache, event.rect())

    def _paint_scene(self, painter):
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        w, h = float(self.width()), float(self.height())

        # 1. Derin Gece Mavisi / Siber Uzay Ana Gradyan
        bg_grad = QLinearGradient(0, 0, w, h)
        bg_grad.setColorAt(0.0, QColor(4, 10, 22))
        bg_grad.setColorAt(0.35, QColor(9, 22, 44))
        bg_grad.setColorAt(0.70, QColor(13, 30, 56))
        bg_grad.setColorAt(1.0, QColor(5, 12, 26))
        painter.fillRect(self.rect(), bg_grad)

        # 2. Yumuşak Aurora Işık Küreleri (Buzlu camın arkasından parlayan derinlik ışıkları)
        orb1 = QRadialGradient(QPointF(w * 0.25, h * 0.50), max(w, h) * 0.42)
        orb1.setColorAt(0.0, QColor(14, 165, 233, 72))
        orb1.setColorAt(0.45, QColor(2, 132, 199, 28))
        orb1.setColorAt(1.0, QColor(14, 165, 233, 0))
        painter.fillRect(self.rect(), orb1)

        orb2 = QRadialGradient(QPointF(w * 0.76, h * 0.48), max(w, h) * 0.40)
        orb2.setColorAt(0.0, QColor(255, 86, 67, 60))
        orb2.setColorAt(0.45, QColor(225, 29, 72, 22))
        orb2.setColorAt(1.0, QColor(255, 86, 67, 0))
        painter.fillRect(self.rect(), orb2)

        orb3 = QRadialGradient(QPointF(w * 0.50, h * 0.16), max(w, h) * 0.32)
        orb3.setColorAt(0.0, QColor(56, 189, 248, 48))
        orb3.setColorAt(1.0, QColor(56, 189, 248, 0))
        painter.fillRect(self.rect(), orb3)

        # 3. Modern Geometrik Teknoloji Ağı (Tech Grid)
        step = 56
        grid_pen = QPen(QColor(125, 211, 252, 14), 1.0)
        painter.setPen(grid_pen)
        for x in range(0, int(w) + step, step):
            painter.drawLine(x, 0, x, int(h))
        for y in range(0, int(h) + step, step):
            painter.drawLine(0, y, int(w), y)

        # Diyagonal Siber Işık Çizgileri (Buzlu cam arkasında kırılma etkisi yaratır)
        diag_pen = QPen(QColor(56, 189, 248, 12), 1.2)
        painter.setPen(diag_pen)
        for offset in range(-int(h), int(w) + int(h), step * 3):
            painter.drawLine(offset, 0, offset + int(h * 0.65), int(h))

        # 4. Siber Devre Yolları (Circuit Traces) — Logodaki devre hatlarıyla uyumlu
        circuit_pen_cyan = QPen(QColor(56, 189, 248, 42), 1.8)
        circuit_pen_coral = QPen(QColor(255, 94, 77, 38), 1.8)
        traces = [
            # Sol üst ve alt devre hatları (Turkuaz)
            (circuit_pen_cyan, [(0, h * 0.18), (w * 0.08, h * 0.18), (w * 0.13, h * 0.25), (w * 0.22, h * 0.25)]),
            (circuit_pen_cyan, [(0, h * 0.82), (w * 0.10, h * 0.82), (w * 0.15, h * 0.74), (w * 0.26, h * 0.74)]),
            (circuit_pen_cyan, [(w * 0.32, h * 0.12), (w * 0.38, h * 0.18), (w * 0.46, h * 0.18)]),
            # Sağ üst ve alt devre hatları (Mercan)
            (circuit_pen_coral, [(w, h * 0.20), (w * 0.91, h * 0.20), (w * 0.86, h * 0.28), (w * 0.76, h * 0.28)]),
            (circuit_pen_coral, [(w, h * 0.80), (w * 0.89, h * 0.80), (w * 0.84, h * 0.72), (w * 0.72, h * 0.72)]),
            (circuit_pen_coral, [(w * 0.66, h * 0.86), (w * 0.60, h * 0.80), (w * 0.52, h * 0.80)]),
        ]
        for pen, pts in traces:
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            path = QPainterPath()
            path.moveTo(pts[0][0], pts[0][1])
            for px, py in pts[1:]:
                path.lineTo(px, py)
            painter.drawPath(path)
            # Devre uçlarında parlayan halka düğümler
            end_x, end_y = pts[-1]
            painter.setBrush( QColor(10, 23, 44, 220))
            painter.drawEllipse(QPointF(end_x, end_y), 4.5, 4.5)

        # Kesişim noktalarında mikro parıltılar
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(56, 189, 248, 35))
        for x in range(step, int(w), step * 2):
            for y in range(step, int(h), step * 2):
                painter.drawEllipse(QPointF(x, y), 2.0, 2.0)

        # 5. Arka Plan Köşe Filigranı (Buzlu camın altında hafif teknoloji amblemi)
        if self._watermark_pix and not self._watermark_pix.isNull():
            painter.save()
            painter.setOpacity(0.055)
            wm_sz = int(min(w, h) * 0.52)
            scaled_wm = self._watermark_pix.scaled(
                wm_sz, wm_sz,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation
            )
            painter.drawPixmap(int(w * 0.50 - wm_sz / 2), int(h * 0.50 - wm_sz / 2), scaled_wm)
            painter.restore()


class ArchitecturalBar(QFrame):
    """Üst ve alt bilgi bantları için tam genişlikte, düz (flat) ve modern mimari cam bar."""
    def __init__(self, position="top", parent=None):
        super().__init__(parent)
        self.position = position  # "top" veya "bottom"
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        w, h = float(self.width()), float(self.height())

        # Düz koyu mimari cam dolgu
        bg_grad = QLinearGradient(0, 0, w, 0)
        bg_grad.setColorAt(0.0, QColor(5, 12, 25, 232))
        bg_grad.setColorAt(0.5, QColor(9, 20, 40, 222))
        bg_grad.setColorAt(1.0, QColor(5, 12, 25, 232))
        painter.fillRect(self.rect(), bg_grad)

        # İnce teknolojik sınır çizgisi (Turkuaz -> Gümüş -> Mercan geçişli düz çizgi)
        line_grad = QLinearGradient(0, 0, w, 0)
        line_grad.setColorAt(0.0, QColor(56, 189, 248, 130))
        line_grad.setColorAt(0.5, QColor(255, 255, 255, 55))
        line_grad.setColorAt(1.0, QColor(255, 86, 67, 130))
        painter.setPen(QPen(QBrush(line_grad), 1.2))
        if self.position == "top":
            painter.drawLine(0, int(h) - 1, int(w), int(h) - 1)
        else:
            painter.drawLine(0, 0, int(w), 0)


class VerticalDivider(QWidget):
    """Üst ve alt bardaki bölümleri birbirinden ayıran zarif dikey düz çizgi."""
    def __init__(self, height_px=26, parent=None):
        super().__init__(parent)
        self.setFixedSize(2, height_px)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)

    def paintEvent(self, event):
        painter = QPainter(self)
        h = float(self.height())
        grad = QLinearGradient(0, 0, 0, h)
        grad.setColorAt(0.0, QColor(148, 163, 184, 0))
        grad.setColorAt(0.5, QColor(148, 163, 184, 90))
        grad.setColorAt(1.0, QColor(148, 163, 184, 0))
        painter.fillRect(QRectF(0.0, 0.0, 1.2, h), grad)


class FlatBarSegment(QLabel):
    """Üst ve alt barda oval çerçeve yerine düz (flat), alt/sol ince ışıklı çizgiye sahip modern bilgi bölümü."""
    def __init__(
        self,
        text="",
        accent_color=QColor(56, 189, 248, 210),
        bg_tint=QColor(56, 189, 248, 20),
        text_color=QColor(241, 245, 249),
        pad_x=12,
        pad_y=5,
        show_bottom_bar=True,
        parent=None
    ):
        super().__init__(text, parent)
        self.accent_color = accent_color
        self.bg_tint = bg_tint
        self.text_color = text_color
        self.show_bottom_bar = show_bottom_bar
        self.setContentsMargins(pad_x, pad_y, pad_x, pad_y)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setStyleSheet(f"color: {self.text_color.name()}; background: transparent; border: none;")

    def set_segment_colors(self, accent_color: QColor, bg_tint: QColor, text_color: QColor):
        self.accent_color = accent_color
        self.bg_tint = bg_tint
        self.text_color = text_color
        self.setStyleSheet(f"color: {self.text_color.name()}; background: transparent; border: none;")
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        w, h = float(self.width()), float(self.height())

        if self.bg_tint.alpha() > 0:
            painter.fillRect(QRectF(0, 0, w, h), self.bg_tint)

        if self.show_bottom_bar and self.accent_color.alpha() > 0:
            painter.fillRect(QRectF(0, h - 2.5, w, 2.5), self.accent_color)

        super().paintEvent(event)


class FrostedPillLabel(QLabel):
    """Orta kart içindeki bilgi şeridi için QPainter Antialiasing ile pürüzsüz buzlu cam etiket."""
    def __init__(
        self,
        text="",
        bg_color=QColor(255, 255, 255, 16),
        border_color=QColor(255, 255, 255, 42),
        text_color=QColor(241, 245, 249),
        radius=11.0,
        pad_x=14,
        pad_y=6,
        parent=None
    ):
        super().__init__(text, parent)
        self.bg_color = bg_color
        self.border_color = border_color
        self.text_color = text_color
        self.radius = radius
        self.setContentsMargins(pad_x, pad_y, pad_x, pad_y)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setStyleSheet(f"color: {self.text_color.name()}; background: transparent; border: none;")

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(1.0, 1.0, self.width() - 2.0, self.height() - 2.0)
        r = min(self.radius, rect.height() / 2.0)
        path = QPainterPath()
        path.addRoundedRect(rect, r, r)
        painter.fillPath(path, self.bg_color)
        painter.setPen(QPen(self.border_color, 1.25))
        painter.drawPath(path)
        super().paintEvent(event)


class FrostedGlassCard(QFrame):
    """Pürüzsüz (Anti-aliased) oval köşeli gerçek Buzlu Cam (Glassmorphism) kart bileşeni."""
    def __init__(self, accent_color=QColor(56, 189, 248, 95), radius=26.0, parent=None):
        super().__init__(parent)
        self.accent_color = accent_color
        self.radius = radius
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        rect = QRectF(1.5, 1.5, self.width() - 3.0, self.height() - 3.0)
        path = QPainterPath()
        path.addRoundedRect(rect, self.radius, self.radius)

        # Buzlu Cam Yarı Saydam İç Dolgu
        fill_grad = QLinearGradient(rect.topLeft(), rect.bottomRight())
        fill_grad.setColorAt(0.0, QColor(255, 255, 255, 24))
        fill_grad.setColorAt(0.35, QColor(20, 38, 68, 145))
        fill_grad.setColorAt(1.0, QColor(9, 20, 38, 175))
        painter.fillPath(path, fill_grad)

        # Üst Cam Yansıma Şeridi (Specular Highlight)
        top_shine_rect = QRectF(rect.left() + 18, rect.top() + 1.0, rect.width() - 36, 1.2)
        shine_grad = QLinearGradient(top_shine_rect.topLeft(), top_shine_rect.topRight())
        shine_grad.setColorAt(0.0, QColor(255, 255, 255, 0))
        shine_grad.setColorAt(0.5, QColor(255, 255, 255, 95))
        shine_grad.setColorAt(1.0, QColor(255, 255, 255, 0))
        painter.fillRect(top_shine_rect, shine_grad)

        # Pürüzsüz Vektörel Cam Kenarlık (Sıfır piksel kırılması)
        border_grad = QLinearGradient(rect.topLeft(), rect.bottomRight())
        border_grad.setColorAt(0.0, QColor(255, 255, 255, 68))
        border_grad.setColorAt(0.5, self.accent_color)
        border_grad.setColorAt(1.0, QColor(255, 255, 255, 25))
        painter.setPen(QPen(QBrush(border_grad), 1.5))
        painter.drawPath(path)



class SmoothQrFrame(QFrame):
    """QR Kod için pürüzsüz anti-aliased yuvarlak köşeli beyaz kart."""
    def __init__(self, radius=22.0, parent=None):
        super().__init__(parent)
        self.radius = radius
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(2.0, 2.0, self.width() - 4.0, self.height() - 4.0)
        path = QPainterPath()
        path.addRoundedRect(rect, self.radius, self.radius)
        painter.fillPath(path, QColor(255, 255, 255, 252))
        painter.setPen(QPen(QColor(56, 189, 248, 150), 2.0))
        painter.drawPath(path)


class FrostedPinCapsule(QLabel):
    """PIN noktalarını veya uyarı mesajını pürüzsüz buzlu cam kapsül içinde vektörel çizer."""
    def __init__(self, text="○ ○ ○ ○", parent=None):
        super().__init__(text, parent)
        self.mode = "normal"
        self.pin_length = 0
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)

    def set_mode_and_length(self, mode: str, pin_length: int):
        self.mode = mode
        self.pin_length = pin_length
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)

        rect = QRectF(1.5, 1.5, self.width() - 3.0, self.height() - 3.0)
        radius = rect.height() / 2.0
        path = QPainterPath()
        path.addRoundedRect(rect, radius, radius)

        if self.mode == "error":
            painter.fillPath(path, QColor(127, 29, 29, 110))
            painter.setPen(QPen(QColor(248, 113, 113, 190), 1.6))
        elif self.mode == "active":
            painter.fillPath(path, QColor(8, 18, 36, 155))
            painter.setPen(QPen(QColor(56, 189, 248, 160), 1.5))
        else:
            painter.fillPath(path, QColor(8, 18, 36, 130))
            painter.setPen(QPen(QColor(255, 255, 255, 45), 1.3))
        painter.drawPath(path)

        txt = self.text()
        if "○" in txt or "●" in txt:
            total_dots = max(4, self.pin_length)
            spacing = 32.0 if self.width() > 300 else 28.0
            total_w = (total_dots - 1) * spacing
            start_x = self.width() / 2.0 - total_w / 2.0
            cy = self.height() / 2.0

            for i in range(total_dots):
                cx = start_x + i * spacing
                if i < self.pin_length:
                    # Yanan parlak mavi/mercan nokta
                    glow = QRadialGradient(QPointF(cx, cy), 12.0)
                    glow.setColorAt(0.0, QColor(56, 189, 248, 255))
                    glow.setColorAt(0.65, QColor(56, 189, 248, 190))
                    glow.setColorAt(1.0, QColor(56, 189, 248, 0))
                    painter.setPen(Qt.PenStyle.NoPen)
                    painter.setBrush(glow)
                    painter.drawEllipse(QPointF(cx, cy), 12.0, 12.0)

                    painter.setBrush(QColor(240, 249, 255))
                    painter.drawEllipse(QPointF(cx, cy), 5.8, 5.8)
                else:
                    # Boş buzlu cam halka
                    painter.setBrush(QColor(255, 255, 255, 15))
                    painter.setPen(QPen(QColor(148, 163, 184, 125), 1.6))
                    painter.drawEllipse(QPointF(cx, cy), 5.8, 5.8)
        else:
            painter.setPen(QColor(252, 165, 165) if self.mode == "error" else QColor(248, 250, 252))
            painter.setFont(QFont("DejaVu Sans", 14, QFont.Weight.ExtraBold))
            painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, txt)


class FrostedGlassButton(QPushButton):
    """Gerçek Buzlu Cam (Frosted Glass) dokunmatik tuş bileşeni — cep telefonu tuş takımı oranlarında ve sıfır piksel kırılmalı."""
    def __init__(self, text: str, variant: str = "number", font_pt: int = 23, parent=None):
        super().__init__(text, parent)
        self.variant = variant  # "number", "clear", "unlock", "header"
        self.font_pt = font_pt
        self.hovered = False
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def enterEvent(self, event):
        self.hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self.hovered = False
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)

        rect = QRectF(1.5, 1.5, self.width() - 3.0, self.height() - 3.0)
        if self.variant == "header":
            radius = 6.0
        else:
            # Cep telefonu arama tuş takımı oranlarında pürüzsüz kavis
            radius = min(rect.width(), rect.height()) * 0.32
        path = QPainterPath()
        path.addRoundedRect(rect, radius, radius)

        pressed = self.isDown()

        # Buzlu Cam Dolgu & İnce Cam Kenarlık
        fill_grad = QLinearGradient(rect.topLeft(), rect.bottomRight())
        if self.variant == "unlock":
            if pressed:
                fill_grad.setColorAt(0.0, QColor(16, 185, 129, 160))
                fill_grad.setColorAt(1.0, QColor(5, 150, 105, 180))
            elif self.hovered:
                fill_grad.setColorAt(0.0, QColor(52, 211, 153, 95))
                fill_grad.setColorAt(1.0, QColor(16, 185, 129, 65))
            else:
                fill_grad.setColorAt(0.0, QColor(52, 211, 153, 62))
                fill_grad.setColorAt(1.0, QColor(16, 185, 129, 36))
            border_color = QColor(110, 231, 183, 140 if self.hovered else 110)
            text_color = QColor(236, 253, 245)
        elif self.variant == "clear":
            if pressed:
                fill_grad.setColorAt(0.0, QColor(244, 63, 94, 160))
                fill_grad.setColorAt(1.0, QColor(225, 29, 72, 180))
            elif self.hovered:
                fill_grad.setColorAt(0.0, QColor(251, 113, 133, 95))
                fill_grad.setColorAt(1.0, QColor(244, 63, 94, 60))
            else:
                fill_grad.setColorAt(0.0, QColor(255, 94, 77, 60))
                fill_grad.setColorAt(1.0, QColor(225, 29, 72, 34))
            border_color = QColor(253, 164, 175, 140 if self.hovered else 100)
            text_color = QColor(255, 241, 242)
        elif self.variant == "header":
            if pressed or self.hovered:
                fill_grad.setColorAt(0.0, QColor(56, 189, 248, 48))
                fill_grad.setColorAt(1.0, QColor(14, 165, 233, 28))
                border_color = QColor(125, 211, 252, 110)
            else:
                fill_grad.setColorAt(0.0, QColor(255, 255, 255, 14))
                fill_grad.setColorAt(1.0, QColor(255, 255, 255, 6))
                border_color = QColor(255, 255, 255, 36)
            text_color = QColor(226, 232, 240)
        else:
            if pressed:
                fill_grad.setColorAt(0.0, QColor(56, 189, 248, 130))
                fill_grad.setColorAt(1.0, QColor(14, 165, 233, 95))
                border_color = QColor(125, 211, 252, 210)
            elif self.hovered:
                fill_grad.setColorAt(0.0, QColor(255, 255, 255, 52))
                fill_grad.setColorAt(1.0, QColor(56, 189, 248, 30))
                border_color = QColor(125, 211, 252, 140)
            else:
                fill_grad.setColorAt(0.0, QColor(255, 255, 255, 30))
                fill_grad.setColorAt(1.0, QColor(255, 255, 255, 12))
                border_color = QColor(255, 255, 255, 65)
            text_color = QColor(248, 250, 252)

        painter.fillPath(path, fill_grad)

        # Üst İnce Cam Parıltısı (Specular highlight)
        shine = QLinearGradient(rect.topLeft(), rect.bottomLeft())
        shine.setColorAt(0.0, QColor(border_color.red(), border_color.green(), border_color.blue(), 130))
        shine.setColorAt(0.5, QColor(border_color.red(), border_color.green(), border_color.blue(), 60))
        shine.setColorAt(1.0, QColor(border_color.red(), border_color.green(), border_color.blue(), 20))
        painter.setPen(QPen(QBrush(shine), 1.4))
        painter.drawPath(path)

        # Metin Çizimi
        painter.setPen(text_color)
        weight = QFont.Weight.Bold
        painter.setFont(QFont("DejaVu Sans", self.font_pt, weight))
        painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, self.text())


# -------------------------------------------------------------
# 🔒 Ana Kilit Ekranı Penceresi (TAHTA KİLİT v1.1 Modern Kiosk)
# -------------------------------------------------------------
class LockScreenWindow(QMainWindow):
    QUOTES = [
        '💡 "Hayatta en hakiki mürşit ilimdir, fendir." — M. Kemal Atatürk',
        '💡 "Eğitimdir ki, bir milleti ya özgür, bağımsız, şanlı, yüksek bir topluluk halinde yaşatır..." — M. Kemal Atatürk',
        '💡 "Bilim ve teknoloji, geleceği inşa eden en güçlü anahtardır." — Mercan Robotik',
        '💡 "Bir ulusun çağdaş ülkeler düzeyine erişebilmesi; eğitim ve öğretimin kaliteli ve bilimsel yöntemlerle yürütülmesi ile ancak mümkün olabilir."',
    ]

    def __init__(self):
        super().__init__()
        self.cfg = load_config()
        self.cihaz_id = get_device_id(self.cfg)
        self.sinif_adi = self.cfg.get("GENEL", "sinif_adi", fallback="9-A")
        self.okul_adi = self.cfg.get("GENEL", "okul_adi", fallback="T.C. MİLLÎ EĞİTİM BAKANLIĞI — ETKİLEŞİMLİ TAHTA SİSTEMİ")
        self.sunucu_url = self.cfg.get("GENEL", "sunucu_ws_url", fallback="wss://etap-smaart-lock.onrender.com/ws/board/")
        self.ogretmen_pin = self.cfg.get("GENEL", "ogretmen_pin", fallback=hash_local_secret(DEFAULT_TEACHER_PIN))
        self.yonetici_sifre = self.cfg.get("GENEL", "yonetici_sifre", fallback=hash_local_secret("admin123"))
        self.tahta_anahtar = self.cfg.get("GENEL", "tahta_anahtar", fallback="").strip()
        self.totp_secret = self.cfg.get("GENEL", "totp_secret", fallback="").strip()

        self.entered_pin = ""
        self.is_locked = True
        self.qr_seconds_left = 30
        self.quote_index = 0
        self.failed_pin_attempts = 0
        self.lockout_until = 0.0
        self.lockout_timer = None

        self.announcement_overlay = None
        self.settings_overlay = None
        self.admin_settings_auth_overlay = None
        self.admin_exit_overlay = None
        self.update_overlay = None
        self.desktop_announcement_dlg = None
        self.desktop_announcement_card = None
        self.desktop_update_banner = None
        self.pending_open_url = None
        self.pending_open_file = None
        self.current_announcement = None
        self.is_updating = False
        self.remote_update_thread = None
        self.file_download_threads = []

        self.init_ui()
        self.init_network()
        self.setup_kiosk_security()

        # Otomatik arka plan güncelleme kontrolü (ilk kontrol 25 sn sonra, ardından 30 dk'da bir)
        QTimer.singleShot(25000, self.check_auto_update)
        self.timer_auto_update = QTimer(self)
        self.timer_auto_update.timeout.connect(self.check_auto_update)
        self.timer_auto_update.start(30 * 60 * 1000)

    def init_ui(self):
        self.setWindowTitle(f"{APP_NAME} — {DEVELOPER_NAME}")
        icon_path = get_asset_path("tahta_kilit_icon.png")
        if os.path.exists(icon_path):
            self.setWindowIcon(QIcon(icon_path))

        # Tam Ekran Kiosk Pencere Özellikleri (Windows+D & görev çubuğu korumalı)
        self.setWindowFlags(
            Qt.WindowType.WindowStaysOnTopHint |
            Qt.WindowType.FramelessWindowHint |
            Qt.WindowType.BypassWindowManagerHint
        )
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.NoContextMenu)

        # Ekran boyutuna göre duyarlı (responsive) ölçekleme:
        # Hem 1280x720 / 1366x768 sanal makine ekranlarına hem de 1920x1080 akıllı tahtaya tam sığar!
        screen = QApplication.primaryScreen()
        sw = screen.geometry().width() if screen else 1920
        sh = screen.geometry().height() if screen else 1080
        compact = (sw < 1500 or sh < 860)

        top_bar_h = 56 if compact else 68
        footer_h = 44 if compact else 52
        body_margin_x = 24 if compact else 50
        body_margin_y = 14 if compact else 24
        body_spacing = 22 if compact else 40
        qr_box_size = 188 if compact else 228
        clock_pt = 34 if compact else 44
        # Konforlu, dokunmatik dostu büyük buton oranları (Phone Dialer)
        numpad_w = 94 if compact else 114
        numpad_h = 62 if compact else 76
        numpad_spacing_x = 12 if compact else 16
        numpad_spacing_y = 10 if compact else 13
        logo_w = 220 if compact else 260
        logo_h = 60 if compact else 74

        # Ana Düzen — Ambiyans Işık Küreleri (Aurora) ve Geometrik Teknoloji Desenli Arka Plan
        main_widget = AmbientBackgroundWidget()
        main_widget.setObjectName("MainRoot")
        self.setCentralWidget(main_widget)
        main_layout = QVBoxLayout(main_widget)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(0)

        # -------------------------------------------------------------
        # 1. En Üst: Mavi Işıklı Gerçek Kayan Duyuru Bandı (LED Ticker)
        # -------------------------------------------------------------
        self.banner = BlueBannerTicker(self)
        main_layout.addWidget(self.banner)

        # -------------------------------------------------------------
        # 2. Üst Kurumsal Bar: Oval çerçevesiz, düz (Flat Architectural HUD) ve dikey ayraçlı modern tasarım
        # -------------------------------------------------------------
        top_bar = ArchitecturalBar(position="top")
        top_bar.setFixedHeight(top_bar_h)
        top_layout = QHBoxLayout(top_bar)
        top_layout.setContentsMargins(18 if compact else 28, 0, 18 if compact else 28, 0)
        top_layout.setSpacing(12 if compact else 16)

        # Sol: Tahta Kilit Amblemi + Marka Başlığı
        icon_dim = 38 if compact else 44
        self.lbl_app_icon = QLabel()
        self.lbl_app_icon.setFixedSize(icon_dim, icon_dim)
        self.lbl_app_icon.setStyleSheet("border: none; background: transparent;")
        if os.path.exists(icon_path):
            self.lbl_app_icon.setPixmap(
                QPixmap(icon_path).scaled(
                    icon_dim, icon_dim,
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation
                )
            )
        top_layout.addWidget(self.lbl_app_icon)

        brand_col = QVBoxLayout()
        brand_col.setSpacing(0)
        brand_col.setAlignment(Qt.AlignmentFlag.AlignVCenter)
        lbl_brand_title = QLabel("TAHTA <span style='color:#ff5643;'>KİLİT</span>")
        lbl_brand_title.setFont(QFont("DejaVu Sans", 13 if compact else 15, QFont.Weight.ExtraBold))
        lbl_brand_title.setStyleSheet("color: #f8fafc; letter-spacing: 0.8px; border: none; background: transparent;")
        lbl_brand_sub = QLabel("ETKİLEŞİMLİ TAHTA KİLİT")
        lbl_brand_sub.setFont(QFont("DejaVu Sans", 7 if compact else 8, QFont.Weight.Bold))
        lbl_brand_sub.setStyleSheet("color: #94a3b8; letter-spacing: 0.5px; border: none; background: transparent;")
        brand_col.addWidget(lbl_brand_title)
        brand_col.addWidget(lbl_brand_sub)
        top_layout.addLayout(brand_col)

        top_layout.addWidget(VerticalDivider(height_px=28 if compact else 34))

        # Sınıf Bölümü (Oval kutu yerine düz mimari şerit + alt turkuaz vurgu çizgisi)
        self.lbl_class = FlatBarSegment(
            f"🖥️ {self.sinif_adi}",
            accent_color=QColor(56, 189, 248, 230),
            bg_tint=QColor(56, 189, 248, 22),
            text_color=QColor(255, 255, 255),
            pad_x=14,
            pad_y=8,
            show_bottom_bar=True
        )
        self.lbl_class.setFont(QFont("DejaVu Sans", 13 if compact else 15, QFont.Weight.ExtraBold))
        top_layout.addWidget(self.lbl_class)

        top_layout.addWidget(VerticalDivider(height_px=28 if compact else 34))

        # Orta: Kurumsal Okul Adı (Tamamen çerçevesiz, düz ve ferah tipografi)
        self.lbl_school = QLabel(f"🏫  {self.okul_adi}")
        self.lbl_school.setFont(QFont("DejaVu Sans", 10 if compact else 11, QFont.Weight.Bold))
        self.lbl_school.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_school.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.lbl_school.setMinimumWidth(140)
        self.lbl_school.setStyleSheet("color: #f1f5f9; letter-spacing: 0.4px; border: none; background: transparent;")
        top_layout.addWidget(self.lbl_school, 1)

        top_layout.addWidget(VerticalDivider(height_px=28 if compact else 34))

        # Sağ: Cihaz ID (Düz, çerçevesiz teknik etiket)
        self.lbl_dev_header = QLabel(f"🆔 {self.cihaz_id}")
        self.lbl_dev_header.setFont(QFont("DejaVu Sans", 9 if compact else 10, QFont.Weight.Bold))
        self.lbl_dev_header.setStyleSheet("color: #94a3b8; border: none; background: transparent; padding: 0 4px;")
        top_layout.addWidget(self.lbl_dev_header)

        top_layout.addWidget(VerticalDivider(height_px=28 if compact else 34))

        # Bağlantı Durumu (Düz mimari gösterge + alt durum şeridi)
        self.lbl_status = FlatBarSegment(
            "● Çevrimdışı (PIN)",
            accent_color=QColor(248, 113, 113, 220),
            bg_tint=QColor(239, 68, 68, 22),
            text_color=QColor(252, 165, 165),
            pad_x=12,
            pad_y=8,
            show_bottom_bar=True
        )
        self.lbl_status.setFont(QFont("DejaVu Sans", 10 if compact else 11, QFont.Weight.Bold))
        top_layout.addWidget(self.lbl_status)

        btn_settings = FrostedGlassButton("⚙️", variant="header", font_pt=13 if compact else 14)
        btn_settings.setFixedSize(36 if compact else 40, 36 if compact else 40)
        btn_settings.clicked.connect(self.open_settings)
        top_layout.addWidget(btn_settings)

        main_layout.addWidget(top_bar)

        # -------------------------------------------------------------
        # 3. Orta Gövde: İki Pürüzsüz Vektörel Buzlu Cam Kart (FrostedGlassCard)
        # Oval köşeler QPainter Antialiasing ile çizildiği için piksel kırılması %0'dır!
        # -------------------------------------------------------------
        body = QWidget()
        body.setStyleSheet("background: transparent;")
        body_layout = QHBoxLayout(body)
        body_layout.setContentsMargins(body_margin_x, body_margin_y, body_margin_x, body_margin_y)
        body_layout.setSpacing(body_spacing)

        # === SOL BUZLU CAM KART (Dijital Saat, Tarih, Logolu QR Kod & Canlı Geri Sayım Çubuğu) ===
        left_card = FrostedGlassCard(accent_color=QColor(56, 189, 248, 95), radius=26.0)

        left_box = QVBoxLayout(left_card)
        left_box.setContentsMargins(24, 16 if compact else 24, 24, 16 if compact else 24)
        left_box.setSpacing(6 if compact else 10)
        left_box.setAlignment(Qt.AlignmentFlag.AlignCenter)

        # Dijital Saat
        self.lbl_clock = QLabel("10:00:00")
        self.lbl_clock.setFont(QFont("DejaVu Sans", clock_pt, QFont.Weight.ExtraBold))
        self.lbl_clock.setStyleSheet("color: #ffffff; letter-spacing: 2px; border: none; background: transparent;")
        left_box.addWidget(self.lbl_clock, alignment=Qt.AlignmentFlag.AlignCenter)

        # Tarih
        self.lbl_date = QLabel("8 Kasım 2026, Pazar")
        self.lbl_date.setFont(QFont("DejaVu Sans", 12 if compact else 14, QFont.Weight.Bold))
        self.lbl_date.setStyleSheet("color: #7dd3fc; margin-bottom: 4px; border: none; background: transparent;")
        left_box.addWidget(self.lbl_date, alignment=Qt.AlignmentFlag.AlignCenter)

        # QR Kod Pürüzsüz Çerçevesi (SmoothQrFrame)
        qr_frame = SmoothQrFrame(radius=22.0)
        qr_frame.setFixedSize(qr_box_size + 22, qr_box_size + 22)
        qr_layout = QVBoxLayout(qr_frame)
        qr_layout.setContentsMargins(11, 11, 11, 11)
        self.qr_display_size = qr_box_size
        self.lbl_qr = QLabel()
        self.lbl_qr.setFixedSize(qr_box_size, qr_box_size)
        self.lbl_qr.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_qr.setStyleSheet("border: none; background: transparent;")
        qr_layout.addWidget(self.lbl_qr)
        left_box.addWidget(qr_frame, alignment=Qt.AlignmentFlag.AlignCenter)

        # QR Kod Canlı 30 Sn İlerleme Çubuğu (Progress Bar)
        self.qr_progress = QProgressBar()
        self.qr_progress.setRange(0, 30)
        self.qr_progress.setValue(30)
        self.qr_progress.setTextVisible(False)
        self.qr_progress.setFixedSize(qr_box_size + 22, 7)
        self.qr_progress.setStyleSheet("""
            QProgressBar {
                background-color: rgba(255, 255, 255, 0.08);
                border: 1px solid rgba(255, 255, 255, 0.15);
                border-radius: 3px;
            }
            QProgressBar::chunk {
                background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #38bdf8, stop:1 #ff5643);
                border-radius: 3px;
            }
        """)
        left_box.addWidget(self.qr_progress, alignment=Qt.AlignmentFlag.AlignCenter)

        self.lbl_qr_timer = QLabel("🔄 Güvenlik QR kodu 30 sn içinde yenilenecek")
        self.lbl_qr_timer.setFont(QFont("DejaVu Sans", 9 if compact else 10, QFont.Weight.DemiBold))
        self.lbl_qr_timer.setStyleSheet("color: #cbd5e1; border: none; background: transparent;")
        left_box.addWidget(self.lbl_qr_timer, alignment=Qt.AlignmentFlag.AlignCenter)

        qr_hint = FrostedPillLabel(
            "📱 Tahta Kilit Mobil Uygulaması ile Okutun",
            bg_color=QColor(56, 189, 248, 36),
            border_color=QColor(125, 211, 252, 95),
            text_color=QColor(224, 242, 254),
            radius=13.0,
            pad_x=16,
            pad_y=5
        )
        qr_hint.setFont(QFont("DejaVu Sans", 10 if compact else 11, QFont.Weight.Bold))
        left_box.addWidget(qr_hint, alignment=Qt.AlignmentFlag.AlignCenter)

        body_layout.addWidget(left_card, 1)

        # === SAĞ BUZLU CAM KART (Yeni Tahta Kilit Logosu + Vektörel PIN Kapsülü + Cep Telefonu Oranlı Tuş Takımı) ===
        right_card = FrostedGlassCard(accent_color=QColor(255, 94, 77, 90), radius=26.0)

        right_box = QVBoxLayout(right_card)
        right_box.setContentsMargins(26, 16 if compact else 24, 26, 16 if compact else 24)
        right_box.setSpacing(0)
        right_box.setAlignment(Qt.AlignmentFlag.AlignCenter)

        # Yeni Şeffaf Tahta Kilit Tipografi Logosu ("Interactive Board Lock" kaldırıldı)
        logo_banner_path = get_asset_path("tahta_kilit_logo.png")
        if os.path.exists(logo_banner_path):
            lbl_tk_logo = QLabel()
            lbl_tk_logo.setFixedSize(logo_w, logo_h)
            lbl_tk_logo.setAlignment(Qt.AlignmentFlag.AlignCenter)
            lbl_tk_logo.setStyleSheet("border: none; background: transparent;")
            lbl_tk_logo.setPixmap(
                QPixmap(logo_banner_path).scaled(
                    logo_w, logo_h,
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation
                )
            )
            right_box.addWidget(lbl_tk_logo, alignment=Qt.AlignmentFlag.AlignCenter)
        else:
            pin_title = QLabel("TAHTA KİLİT")
            pin_title.setFont(QFont("DejaVu Sans", 16, QFont.Weight.ExtraBold))
            pin_title.setStyleSheet("color: #f1f5f9; border: none; background: transparent;")
            right_box.addWidget(pin_title, alignment=Qt.AlignmentFlag.AlignCenter)

        # 1. Ferah Ayrım: Logo ile PIN alanı arası
        right_box.addSpacing(14 if compact else 20)

        pin_desc = QLabel("LÜTFEN PIN GİRİNİZ")
        pin_desc.setFont(QFont("DejaVu Sans", 10 if compact else 11, QFont.Weight.Bold))
        pin_desc.setStyleSheet("color: #94a3b8; letter-spacing: 1.8px; border: none; background: transparent;")
        right_box.addWidget(pin_desc, alignment=Qt.AlignmentFlag.AlignCenter)

        # 2. Küçük Ayrım: Başlık ile Kapsül arası
        right_box.addSpacing(8 if compact else 11)

        # Pürüzsüz Buzlu Cam PIN Kapsülü (FrostedPinCapsule)
        pin_w = numpad_w * 3 + numpad_spacing_x * 2
        self.pin_display = FrostedPinCapsule("○ ○ ○ ○")
        self.pin_display.setFixedSize(pin_w, 48 if compact else 54)
        self.pin_display.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._set_pin_display_style("normal")
        right_box.addWidget(self.pin_display, alignment=Qt.AlignmentFlag.AlignCenter)

        # 3. Belirgin ve Estetik Ayrım: Giriş Kapsülü ile Tuş Takımı arası
        right_box.addSpacing(18 if compact else 24)

        # Cep Telefonu Arama Görünümü (Phone Dialer) Oranlarında Geniş Buzlu Cam Tuş Takımı
        numpad_grid = QGridLayout()
        numpad_grid.setHorizontalSpacing(numpad_spacing_x)
        numpad_grid.setVerticalSpacing(numpad_spacing_y)

        buttons = [
            ("1", 0, 0), ("2", 0, 1), ("3", 0, 2),
            ("4", 1, 0), ("5", 1, 1), ("6", 1, 2),
            ("7", 2, 0), ("8", 2, 1), ("9", 2, 2),
            ("SİL", 3, 0), ("0", 3, 1), ("AÇ ✓", 3, 2),
        ]

        for text, row, col in buttons:
            if text == "AÇ ✓":
                btn = FrostedGlassButton(text, variant="unlock", font_pt=14 if compact else 16)
                btn.clicked.connect(self.verify_pin)
            elif text == "SİL":
                btn = FrostedGlassButton(text, variant="clear", font_pt=14 if compact else 16)
                btn.clicked.connect(self.clear_pin)
            else:
                btn = FrostedGlassButton(text, variant="number", font_pt=23 if compact else 26)
                btn.clicked.connect(lambda _, t=text: self.append_pin(t))

            btn.setFixedSize(numpad_w, numpad_h)
            numpad_grid.addWidget(btn, row, col)

        right_box.addLayout(numpad_grid)
        body_layout.addWidget(right_card, 1)

        main_layout.addWidget(body, 1)

        # -------------------------------------------------------------
        # 4. Alt Bilgi Bandı (Footer): Oval çerçevesiz, düz (Flat Architectural) ve dikey ayraçlı modern alt bar
        # -------------------------------------------------------------
        footer_bar = ArchitecturalBar(position="bottom")
        footer_bar.setFixedHeight(footer_h)
        footer_layout = QHBoxLayout(footer_bar)
        footer_layout.setContentsMargins(18 if compact else 28, 0, 18 if compact else 28, 0)
        footer_layout.setSpacing(12 if compact else 16)

        # Sol: Günün Sözü (Esnek boyut — ekranı asla sağa doğru taşırmaz!)
        self.lbl_quote = QLabel(self.QUOTES[0])
        self.lbl_quote.setFont(QFont("DejaVu Sans", 9 if compact else 10, QFont.Weight.DemiBold))
        self.lbl_quote.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.lbl_quote.setMinimumWidth(120)
        self.lbl_quote.setStyleSheet("color: #cbd5e1; border: none; background: transparent;")
        footer_layout.addWidget(self.lbl_quote, 1)

        footer_layout.addWidget(VerticalDivider(height_px=24 if compact else 28))

        # Orta-Sağ: Geliştirici MERCAN ROBOTİK Amblemi & Kimliği (Düz, çerçevesiz mimari görünüm)
        dev_badge = QWidget()
        dev_badge.setStyleSheet("background: transparent; border: none;")
        dev_layout = QHBoxLayout(dev_badge)
        dev_layout.setContentsMargins(4, 0, 4, 0)
        dev_layout.setSpacing(7)

        mr_icon_path = get_asset_path("mercan_robotik_icon.png")
        mr_dim = 26 if compact else 30
        if os.path.exists(mr_icon_path):
            lbl_mr_icon = QLabel()
            lbl_mr_icon.setFixedSize(mr_dim, mr_dim)
            lbl_mr_icon.setStyleSheet("border: none; background: transparent;")
            lbl_mr_icon.setPixmap(
                QPixmap(mr_icon_path).scaled(
                    mr_dim, mr_dim,
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation
                )
            )
            dev_layout.addWidget(lbl_mr_icon)

        lbl_dev_brand = QLabel("Geliştirici: <b style='color:#38bdf8;'>MERCAN</b> <b style='color:#ff5643;'>ROBOTİK</b>")
        lbl_dev_brand.setFont(QFont("DejaVu Sans", 9 if compact else 10))
        lbl_dev_brand.setStyleSheet("color: #e2e8f0; border: none; background: transparent;")
        dev_layout.addWidget(lbl_dev_brand)
        footer_layout.addWidget(dev_badge)

        footer_layout.addWidget(VerticalDivider(height_px=24 if compact else 28))

        # Sağ: 🛡️ ET Güvenliği Aktif ve v1.1 Sürüm Bölümü (Oval kutu yerine düz mimari şerit)
        self.lbl_et_security = FlatBarSegment(
            "🛡️ ET Güvenliği Aktif",
            accent_color=QColor(52, 211, 153, 210),
            bg_tint=QColor(16, 185, 129, 20),
            text_color=QColor(110, 231, 183),
            pad_x=10,
            pad_y=6,
            show_bottom_bar=True
        )
        self.lbl_et_security.setFont(QFont("DejaVu Sans", 9 if compact else 10, QFont.Weight.ExtraBold))
        footer_layout.addWidget(self.lbl_et_security)

        footer_layout.addWidget(VerticalDivider(height_px=24 if compact else 28))

        lbl_version = FlatBarSegment(
            APP_VERSION,
            accent_color=QColor(56, 189, 248, 210),
            bg_tint=QColor(56, 189, 248, 18),
            text_color=QColor(125, 211, 252),
            pad_x=10,
            pad_y=6,
            show_bottom_bar=True
        )
        lbl_version.setFont(QFont("DejaVu Sans", 9 if compact else 10, QFont.Weight.ExtraBold))
        footer_layout.addWidget(lbl_version)

        main_layout.addWidget(footer_bar)

        # -------------------------------------------------------------
        # 5. Zamanlayıcılar (Saat, QR Geri Sayım ve Günün Sözü)
        # -------------------------------------------------------------
        self.timer_clock = QTimer(self)
        self.timer_clock.timeout.connect(self.update_clock_and_qr_countdown)
        self.timer_clock.start(1000)
        self.update_clock()

        self.generate_qr()

        # 6. Kilit Ekranına Gömülü Katmanlar (Asla arkada açılmaz ve görev çubuğunu tetiklemez!)
        self.announcement_overlay = AnnouncementOverlayWidget(self)
        self.announcement_overlay.hide()

        self.settings_overlay = SettingsOverlayWidget(self)
        self.settings_overlay.hide()

        self.admin_settings_auth_overlay = AdminSettingsAuthOverlayWidget(self)
        self.admin_settings_auth_overlay.hide()

        self.admin_exit_overlay = AdminExitOverlayWidget(self)
        self.admin_exit_overlay.hide()

        self.update_overlay = UpdateProgressOverlayWidget(self)
        self.update_overlay.hide()

    def _set_pin_display_style(self, mode: str = "normal"):
        if hasattr(self, "pin_display") and isinstance(self.pin_display, FrostedPinCapsule):
            self.pin_display.set_mode_and_length(mode, len(self.entered_pin))

    # -------------------------------------------------------------
    # 🛡️ Kiosk Modu & Öğrenci Güvenlik Koruması (ET Güvenliği)
    # -------------------------------------------------------------
    def setup_kiosk_security(self):
        """Pardus ETAP üzerinde öğrencilerin kilit ekranını aşmasını engelleyen güvenlik koruması."""
        self.kiosk_watchdog = QTimer(self)
        self.kiosk_watchdog.timeout.connect(self.enforce_kiosk_watchdog)
        self.kiosk_watchdog.start(1000)

    def _ensure_keyboard_grab(self):
        if self.is_locked and self.isVisible():
            try:
                self.grabKeyboard()
            except Exception:
                pass

    def enforce_kiosk_watchdog(self):
        if self.is_locked:
            if self.isMinimized() or not self.isVisible():
                self.restore_kiosk_fullscreen()
            else:
                self.raise_()
                self._ensure_keyboard_grab()

    def show_kiosk_fullscreen(self):
        """Tam ekran kiosk modunu ekran çözünürlüğüne birebir sığacak şekilde başlatır ve klavyeyi kilitler."""
        screen = QApplication.primaryScreen()
        if screen:
            geo = screen.geometry()
            self.setFixedSize(geo.width(), geo.height())
            self.setGeometry(geo)
            self.move(geo.x(), geo.y())
        self.show()
        self.raise_()
        self.activateWindow()
        self._ensure_keyboard_grab()
        QTimer.singleShot(150, self._ensure_keyboard_grab)
        for overlay in [self.announcement_overlay, self.settings_overlay, self.admin_settings_auth_overlay, self.admin_exit_overlay, self.update_overlay]:
            if overlay:
                overlay.setGeometry(0, 0, self.width(), self.height())

    def restore_kiosk_fullscreen(self):
        if not self.is_locked:
            return
        self.show_kiosk_fullscreen()

    def changeEvent(self, event):
        if event.type() == QEvent.Type.WindowStateChange and self.is_locked:
            if self.isMinimized() or not (self.windowState() & Qt.WindowState.WindowFullScreen):
                QTimer.singleShot(10, self.restore_kiosk_fullscreen)
        super().changeEvent(event)

    def _fit_school_label_font(self):
        if not hasattr(self, "lbl_school") or not self.lbl_school:
            return
        avail_w = max(160, self.lbl_school.width() - 28)
        text = self.lbl_school.text()
        for pt in [12, 11, 10, 9, 8]:
            f = QFont("DejaVu Sans", pt, QFont.Weight.Bold)
            from PyQt6.QtGui import QFontMetrics
            if QFontMetrics(f).horizontalAdvance(text) <= avail_w:
                self.lbl_school.setFont(f)
                return
        self.lbl_school.setFont(QFont("DejaVu Sans", 8, QFont.Weight.Bold))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit_school_label_font()
        for overlay in [
            getattr(self, "announcement_overlay", None),
            getattr(self, "settings_overlay", None),
            getattr(self, "admin_settings_auth_overlay", None),
            getattr(self, "admin_exit_overlay", None),
            getattr(self, "update_overlay", None)
        ]:
            if overlay:
                overlay.setGeometry(0, 0, self.width(), self.height())

    # -------------------------------------------------------------
    # 🕒 Saat, Canlı QR Geri Sayım & Logolu Dinamik QR Kod
    # -------------------------------------------------------------
    def update_clock(self):
        now = datetime.now()
        self.lbl_clock.setText(now.strftime("%H:%M:%S"))
        gunler = ["Pazartesi", "Salı", "Çarşamba", "Perşembe", "Cuma", "Cumartesi", "Pazar"]
        aylar = ["Ocak", "Şubat", "Mart", "Nisan", "Mayıs", "Haziran", "Temmuz", "Ağustos", "Eylül", "Ekim", "Kasım", "Aralık"]
        gun_str = gunler[now.weekday()]
        ay_str = aylar[now.month - 1]
        self.lbl_date.setText(f"{now.day} {ay_str} {now.year}, {gun_str}")

    def update_clock_and_qr_countdown(self):
        self.update_clock()
        self.qr_seconds_left -= 1
        if self.qr_seconds_left <= 0:
            self.generate_qr()
            self.qr_seconds_left = 30
            # Her 30 saniyede bir alt bardaki özdeyişi de sıradakiyle değiştir
            self.quote_index = (self.quote_index + 1) % len(self.QUOTES)
            self.lbl_quote.setText(self.QUOTES[self.quote_index])

        self.qr_progress.setValue(self.qr_seconds_left)
        self.lbl_qr_timer.setText(f"🔄 Güvenlik QR kodu {self.qr_seconds_left} sn içinde yenilenecek")

    def generate_qr(self):
        import urllib.parse
        encoded_name = urllib.parse.quote(self.sinif_adi)
        ts = int(time.time())
        qr_key = self.totp_secret or self.tahta_anahtar
        qr_content = f"etap://unlock?board={self.cihaz_id}&name={encoded_name}&t={ts}"
        if qr_key:
            sig = sign_qr_timestamp(self.cihaz_id, ts, qr_key)
            qr_content += f"&sig={sig}"

        qr = qrcode.QRCode(
            version=1,
            error_correction=qrcode.constants.ERROR_CORRECT_H,
            box_size=8,
            border=2,
        )
        qr.add_data(qr_content)
        qr.make(fit=True)
        img = qr.make_image(fill_color="#09152b", back_color="white").convert("RGBA")

        # QR kodun tam ortasına küçük Tahta Kilit amblemini yerleştir
        icon_path = get_asset_path("tahta_kilit_icon.png")
        if os.path.exists(icon_path):
            try:
                logo = Image.open(icon_path).convert("RGBA")
                qr_w, qr_h = img.size
                logo_size = int(qr_w * 0.22)
                logo = logo.resize((logo_size, logo_size), Image.Resampling.LANCZOS)
                # Beyaz çerçeveli altlık
                pad = 6
                bg_box = Image.new("RGBA", (logo_size + pad * 2, logo_size + pad * 2), (255, 255, 255, 255))
                pos_bg = ((qr_w - bg_box.width) // 2, (qr_h - bg_box.height) // 2)
                pos_logo = ((qr_w - logo_size) // 2, (qr_h - logo_size) // 2)
                img.paste(bg_box, pos_bg)
                img.paste(logo, pos_logo, logo)
            except Exception:
                pass

        data = img.tobytes("raw", "RGBA")
        qim = QImage(data, img.size[0], img.size[1], QImage.Format.Format_RGBA8888)
        target_sz = getattr(self, "qr_display_size", 215)
        self.lbl_qr.setPixmap(
            QPixmap.fromImage(qim).scaled(
                target_sz, target_sz,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation
            )
        )

    # -------------------------------------------------------------
    # 🔢 PIN Numpad İşlemleri
    # -------------------------------------------------------------
    def _format_pin_dots(self) -> str:
        n = len(self.entered_pin)
        if n == 0:
            return "○ ○ ○ ○"
        if n <= 4:
            return " ".join(["●"] * n + ["○"] * (4 - n))
        return " ".join(["●"] * n)

    def append_pin(self, digit: str):
        if time.time() < self.lockout_until:
            return
        if len(self.entered_pin) < 8:
            self.entered_pin += digit
            self._set_pin_display_style("active")
            self.pin_display.setText(self._format_pin_dots())

    def clear_pin(self):
        if time.time() < self.lockout_until:
            return
        self.entered_pin = ""
        self._set_pin_display_style("normal")
        self.pin_display.setText("○ ○ ○ ○")

    def _start_lockout(self, seconds: int):
        """Öğrenci deneme yanılma saldırılarına karşı geçici kilitleme uygular."""
        self.lockout_until = time.time() + seconds
        self.entered_pin = ""
        self._set_pin_display_style("error")
        self._update_lockout_display()
        if not hasattr(self, "lockout_timer") or not self.lockout_timer:
            self.lockout_timer = QTimer(self)
            self.lockout_timer.timeout.connect(self._update_lockout_display)
        self.lockout_timer.start(1000)

    def _update_lockout_display(self):
        rem = max(0, int(self.lockout_until - time.time()))
        if rem > 0:
            mins = rem // 60
            secs = rem % 60
            self._set_pin_display_style("error")
            if mins > 0:
                self.pin_display.setText(f"⏳ {mins:02d}:{secs:02d} BEKLEYİN")
            else:
                self.pin_display.setText(f"⏳ {secs:02d}s BEKLEYİN")
        else:
            if hasattr(self, "lockout_timer") and self.lockout_timer:
                self.lockout_timer.stop()
            self.lockout_until = 0.0
            self.entered_pin = ""
            self._set_pin_display_style("normal")
            self.pin_display.setText("○ ○ ○ ○")

    def verify_pin(self):
        if time.time() < self.lockout_until:
            return

        # Güvenlik Koruması: Sabit '1234' ve ogretmen_pin geri dönüşü tamamen kaldırıldı!
        # Yalnızca gizli anahtarlı RFC 6238 TOTP kodu veya yerel yönetici şifresi açar.
        if check_lockscreen_pin(self.entered_pin, self.totp_secret, self.yonetici_sifre):
            self.failed_pin_attempts = 0
            self.lockout_until = 0.0
            self.clear_pin()
            self.unlock_board(by="Dinamik PIN")
        else:
            self.failed_pin_attempts += 1
            if self.failed_pin_attempts >= 5:
                self._start_lockout(180)  # 5 hatalı denemede 3 dakika bloke
            elif self.failed_pin_attempts >= 3:
                self._start_lockout(30)   # 3 hatalı denemede 30 saniye bloke
            else:
                self._set_pin_display_style("error")
                self.pin_display.setText("HATALI PIN")
                QTimer.singleShot(1000, self.clear_pin)

    # -------------------------------------------------------------
    # 🔓 Kilit Aç / 🔒 Kilitle Kontrolü
    # -------------------------------------------------------------
    def unlock_board(self, by: str = "Uzaktan"):
        self.is_locked = False
        try:
            self.releaseKeyboard()
        except Exception:
            pass
        if hasattr(self, "announcement_overlay") and self.announcement_overlay:
            self.announcement_overlay.hide()
        self.hide()

        self.show_floating_relock_button()

        # Eğer kilit ekranındayken bağlantıya tıklanmışsa, kilit açılınca otomatik tarayıcıda aç
        if hasattr(self, "pending_open_url") and self.pending_open_url:
            url_to_open = self.pending_open_url
            self.pending_open_url = None
            QTimer.singleShot(600, lambda: open_browser_url(url_to_open))

        # Eğer yönetici otomatik açılsın seçeneğiyle masaüstüne dosya gönderdiyse, kilit açılınca aç
        if getattr(self, "pending_open_file", None):
            path_to_open = self.pending_open_file
            self.pending_open_file = None
            QTimer.singleShot(700, lambda p=path_to_open: open_local_file(p))

        # Eğer aktif bir duyuru varsa, masaüstünde sağ altta kilit butonunun üstünde sabit kartı göster
        if hasattr(self, "current_announcement") and self.current_announcement:
            ann = self.current_announcement
            ann_age = time.time() - ann.get("timestamp", 0)
            ann_dur = ann.get("duration_sec", 120)
            if ann_age < ann_dur:
                rem_dur = max(10, int(ann_dur - ann_age))
                self.show_desktop_announcement_card(
                    ann.get("message", ""),
                    rem_dur,
                    link_url=ann.get("link_url", ""),
                    link_label=ann.get("link_label", "")
                )

    def lock_board(self):
        self.is_locked = True
        if hasattr(self, "relock_btn") and self.relock_btn:
            self.relock_btn.hide()
        if hasattr(self, "desktop_announcement_dlg") and self.desktop_announcement_dlg:
            try:
                self.desktop_announcement_dlg.close_dialog()
            except Exception:
                pass
        if hasattr(self, "desktop_announcement_card") and self.desktop_announcement_card:
            try:
                self.desktop_announcement_card.close_card()
            except Exception:
                pass
        self.show_kiosk_fullscreen()

    def show_floating_relock_button(self):
        """Masaüstü açıkken sağ alt köşede duran 'Tahtayı Kilitle' butonu"""
        if hasattr(self, "relock_btn") and self.relock_btn:
            self.relock_btn.show()
            return

        self.relock_btn = QPushButton("🔒 Tahtayı Kilitle")
        self.relock_btn.setWindowFlags(Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.Tool)
        self.relock_btn.setStyleSheet("""
            QPushButton {
                background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #ff5e4d, stop:1 #dc2626);
                color: white;
                font-weight: bold;
                padding: 10px 18px;
                border-radius: 10px;
                border: 1.5px solid #fca5a5;
                font-size: 13px;
            }
            QPushButton:hover { background: #dc2626; }
        """)
        self.relock_btn.clicked.connect(self.lock_board)

        screen_geo = QApplication.primaryScreen().geometry()
        self.relock_btn.move(screen_geo.width() - 180, screen_geo.height() - 75)
        self.relock_btn.show()

    # -------------------------------------------------------------
    # 📡 Ağ ve WebSocket Olayları
    # -------------------------------------------------------------
    def init_network(self):
        self.ws_thread = WebSocketClientThread(
            self.sunucu_url,
            self.cihaz_id,
            self.sinif_adi,
            school_name=self.okul_adi,
            board_key=self.tahta_anahtar
        )
        self.ws_thread.signal_status.connect(self.on_network_status_change)
        self.ws_thread.signal_command.connect(self.on_server_command)
        self.ws_thread.start()

    def on_network_status_change(self, is_online: bool):
        if is_online:
            self.lbl_status.setText("● Çevrimiçi")
            if isinstance(self.lbl_status, FlatBarSegment):
                self.lbl_status.set_segment_colors(
                    accent_color=QColor(52, 211, 153, 220),
                    bg_tint=QColor(16, 185, 129, 22),
                    text_color=QColor(110, 231, 183)
                )
        else:
            self.lbl_status.setText("● Çevrimdışı (PIN)")
            if isinstance(self.lbl_status, FlatBarSegment):
                self.lbl_status.set_segment_colors(
                    accent_color=QColor(248, 113, 113, 220),
                    bg_tint=QColor(239, 68, 68, 22),
                    text_color=QColor(252, 165, 165)
                )

    def on_server_command(self, data: dict):
        action = data.get("action")
        if action == "welcome":
            incoming_school = (data.get("school_name") or "").strip()
            school_is_custom = bool(data.get("school_name_custom", False))
            if incoming_school and (school_is_custom or self.okul_adi == DEFAULT_SCHOOL_NAME):
                self.update_school_name(incoming_school)
            incoming_tpin = str(data.get("teacher_pin") or "").strip()
            if incoming_tpin and bool(data.get("teacher_pin_custom", False)):
                self.update_teacher_pin(incoming_tpin)
            incoming_totp = str(data.get("totp_secret") or "").strip()
            if incoming_totp:
                self.update_security_provisioning(totp_secret=incoming_totp)
        elif action == "provision_security":
            new_key = str(data.get("board_key") or "").strip()
            new_totp = str(data.get("totp_secret") or "").strip()
            self.update_security_provisioning(board_key=new_key, totp_secret=new_totp)
        elif action == "update_school_name":
            new_school = data.get("school_name", "").strip()
            if new_school:
                self.update_school_name(new_school)
        elif action == "update_teacher_pin":
            new_pin = str(data.get("teacher_pin", "")).strip()
            if new_pin:
                self.update_teacher_pin(new_pin)
        elif action == "unlock":
            self.unlock_board(by="Mobil Uygulama")
        elif action == "lock":
            self.lock_board()
        elif action == "poweroff":
            self.handle_poweroff()
        elif action == "take_screenshot":
            request_id = data.get("request_id", "")
            width = data.get("width", 960)
            quality = data.get("quality", 72)
            last_hash = data.get("last_hash", "")
            self.capture_and_send_screenshot(request_id, width=width, quality=quality, last_hash=last_hash)
        elif action == "update_client":
            self.start_remote_update(by=data.get("by", "Yönetici"), only_if_newer=False)
        elif action == "banner_message":
            msg = data.get("message", "")
            duration = data.get("duration_sec", 120)
            link_url = data.get("link_url", "")
            link_label = data.get("link_label", "")
            self.show_announcement(msg, duration, link_url=link_url, link_label=link_label)
        elif action == "clear_announcement":
            self.clear_announcements()
        elif action == "receive_file":
            self.start_file_receive(data)
        elif action == "pardus_check_updates":
            self.start_pardus_task("check")
        elif action == "pardus_run_upgrade":
            self.start_pardus_task("upgrade")
        elif action == "pardus_manage_packages":
            op = str(data.get("operation", "install")).strip().lower()
            pkgs = data.get("packages") or []
            if op in ("install", "remove") and isinstance(pkgs, list):
                self.start_pardus_task(op, pkgs)
        elif action == "remote_exec":
            req_id = str(data.get("request_id", "")).strip()
            preset = str(data.get("preset") or "").strip()
            command = str(data.get("command") or "").strip()
            if req_id:
                self.start_remote_exec(req_id, preset=preset, command=command)

    def start_pardus_task(self, mode: str, packages: list = None):
        """Pardus APT kontrol/güncelleme/paket işini arka planda başlatır."""
        if getattr(self, "pardus_worker", None) and self.pardus_worker.isRunning():
            return
        if getattr(self, "ws_thread", None):
            self.ws_thread.send_json_payload({
                "action": "pardus_update_status",
                "state": "checking" if mode == "check" else "upgrading",
                "mode": mode,
            })
        self.pardus_worker = PardusUpdateThread(mode=mode, packages=packages or [])
        self.pardus_worker.progress_update.connect(self._on_pardus_task_done)
        self.pardus_worker.status_ready.connect(self._on_pardus_task_done)
        self.pardus_worker.start()

    def _on_pardus_task_done(self, status_payload: dict):
        payload = {"action": "pardus_update_status"}
        payload.update(status_payload or {})
        if getattr(self, "ws_thread", None):
            self.ws_thread.send_json_payload(payload)

    def start_remote_exec(self, request_id: str, preset: str = "", command: str = ""):
        """Sunucudan gelen tekil uçbirim komutunu arka planda yürütür."""
        worker = RemoteExecThread(request_id=request_id, preset=preset, command=command)
        if not hasattr(self, "_exec_workers"):
            self._exec_workers = []
        self._exec_workers.append(worker)

        def _done(res: dict):
            if getattr(self, "ws_thread", None):
                self.ws_thread.send_json_payload(res)
            try:
                self._exec_workers.remove(worker)
            except ValueError:
                pass

        worker.result_ready.connect(_done)
        worker.start()

    # -------------------------------------------------------------
    # 🔄 Merkezi Uzaktan & Otomatik Güncelleme Kontrolü
    # -------------------------------------------------------------
    def restart_application(self):
        """Tek örnek kilidini kaldırıp güncellenmiş uygulamayı temiz şekilde yeniden başlatır."""
        self.is_locked = False
        try:
            self.releaseKeyboard()
        except Exception:
            pass
        if getattr(self, "desktop_update_banner", None):
            try:
                self.desktop_update_banner.hide()
            except Exception:
                pass
        if hasattr(QApplication.instance(), "_single_instance_lock"):
            try:
                QApplication.instance()._single_instance_lock.unlock()
            except Exception:
                pass
        QProcess.startDetached(sys.executable, sys.argv)
        QApplication.quit()

    def check_auto_update(self):
        """Tahta kilitli ve boştayken GitHub üzerinden daha yeni sürüm olup olmadığını sessizce denetler."""
        if self.is_locked and not self.is_updating:
            self.start_remote_update(by="Otomatik", only_if_newer=True)

    def _show_update_ui(self, title: str, msg: str):
        if self.is_locked and getattr(self, "update_overlay", None):
            self.update_overlay.show_updating(title, msg)
        else:
            if not getattr(self, "desktop_update_banner", None):
                self.desktop_update_banner = DesktopUpdateBanner()
            self.desktop_update_banner.show_top_right(title, msg)

    def _hide_update_ui(self):
        if getattr(self, "update_overlay", None):
            self.update_overlay.hide_overlay()
        if getattr(self, "desktop_update_banner", None):
            self.desktop_update_banner.hide()

    def start_remote_update(self, by: str = "Yönetici", only_if_newer: bool = False):
        """Uzaktan yönetici komutuyla veya otomatik sürüm algılamasıyla güncellemeyi başlatır."""
        if self.is_updating:
            return
        self.is_updating = True

        if not only_if_newer:
            self._show_update_ui("Sistem Güncelleniyor...", "GitHub üzerinden yeni sürüm hazırlanıyor...")
            if getattr(self, "ws_thread", None):
                self.ws_thread.send_status_update("updating", "Güncelleme başlatıldı...")

        self.remote_update_thread = UpdateWorkerThread(
            only_if_newer=only_if_newer,
            server_ws_url=self.sunucu_url,
            board_key=self.tahta_anahtar,
            totp_secret=self.totp_secret,
        )
        self.remote_update_thread.update_started.connect(self._on_auto_update_started)
        self.remote_update_thread.progress_changed.connect(self._on_remote_update_progress)
        self.remote_update_thread.finished_success.connect(self._on_remote_update_success)
        self.remote_update_thread.failed_error.connect(self._on_remote_update_error)
        self.remote_update_thread.already_up_to_date.connect(self._on_already_up_to_date)
        self.remote_update_thread.start()

    def _on_auto_update_started(self, remote_version: str):
        overlay_vis = getattr(self, "update_overlay", None) and self.update_overlay.isVisible()
        banner_vis = getattr(self, "desktop_update_banner", None) and self.desktop_update_banner.isVisible()
        if not overlay_vis and not banner_vis:
            self._show_update_ui(
                f"Otomatik Güncelleme ({remote_version})",
                "Yeni sürüm bulundu, indiriliyor..."
            )
            if getattr(self, "ws_thread", None):
                self.ws_thread.send_status_update("updating", f"Otomatik güncelleme ({remote_version})")

    def _on_remote_update_progress(self, percent: int, msg: str):
        if getattr(self, "update_overlay", None) and self.update_overlay.isVisible():
            self.update_overlay.update_progress(percent, msg)
        elif getattr(self, "desktop_update_banner", None) and self.desktop_update_banner.isVisible():
            self.desktop_update_banner.update_progress(percent, msg)
        if getattr(self, "ws_thread", None):
            self.ws_thread.send_status_update("updating", f"%{percent} - {msg}")

    def _on_remote_update_success(self, msg: str):
        if getattr(self, "update_overlay", None) and self.update_overlay.isVisible():
            self.update_overlay.show_success(msg)
        elif getattr(self, "desktop_update_banner", None) and self.desktop_update_banner.isVisible():
            self.desktop_update_banner.show_success(msg)
        if getattr(self, "ws_thread", None):
            self.ws_thread.send_status_update("locked", "Yeniden başlatılıyor...")
        QTimer.singleShot(1600, self.restart_application)

    def _on_remote_update_error(self, err: str):
        if getattr(self, "update_overlay", None) and self.update_overlay.isVisible():
            self.update_overlay.show_error(err)
            QTimer.singleShot(4000, self._hide_update_ui)
        elif getattr(self, "desktop_update_banner", None) and self.desktop_update_banner.isVisible():
            self.desktop_update_banner.show_error(err)
            QTimer.singleShot(4000, self._hide_update_ui)
        self.is_updating = False
        if getattr(self, "ws_thread", None):
            curr_status = "locked" if self.is_locked else "unlocked"
            self.ws_thread.send_status_update(curr_status, "")

    def _on_already_up_to_date(self, _ver: str):
        self.is_updating = False

    def capture_and_send_screenshot(self, request_id: str, width: int = 960, quality: int = 72, last_hash: str = ""):
        """Müdür panelinin talebiyle parametreli & Smart Diff destekli ekran görüntüsü çeker."""
        try:
            import base64
            from PyQt6.QtCore import QBuffer, QIODevice
            screen = QApplication.primaryScreen()
            if not screen:
                return

            width = max(160, min(1280, int(width)))
            quality = max(20, min(85, int(quality)))
            transform_mode = (
                Qt.TransformationMode.FastTransformation
                if width <= 400
                else Qt.TransformationMode.SmoothTransformation
            )

            # grabWindow(0) kök X11 penceresini çeker (arkada masaüstü açık olsa bile!)
            pix = screen.grabWindow(0)
            if pix.width() > width:
                pix = pix.scaledToWidth(width, transform_mode)

            buf = QBuffer()
            buf.open(QIODevice.OpenModeFlag.WriteOnly)
            pix.save(buf, "JPEG", quality)
            raw_bytes = buf.data().data()
            buf.close()

            frame_hash = hashlib.md5(raw_bytes).hexdigest()[:12]
            if last_hash and frame_hash == last_hash:
                if hasattr(self, "ws_thread") and self.ws_thread:
                    self.ws_thread.send_screenshot_response(request_id, "", frame_hash=frame_hash, unchanged=True)
                return

            b64_data = "data:image/jpeg;base64," + base64.b64encode(raw_bytes).decode("ascii")
            if hasattr(self, "ws_thread") and self.ws_thread:
                self.ws_thread.send_screenshot_response(request_id, b64_data, frame_hash=frame_hash, unchanged=False)
        except Exception as e:
            print(f"[SCREENSHOT] Yakalama hatası: {e}")

    def update_school_name(self, new_school: str):
        """Sunucudan veya telefondan gelen merkezi okul/kurum adını uygular ve kaydeder."""
        if not new_school or new_school.strip() == self.okul_adi:
            return
        self.okul_adi = new_school.strip()
        self.cfg.set("GENEL", "okul_adi", self.okul_adi)
        save_config(self.cfg)
        self.lbl_school.setText(f"🏫 {self.okul_adi}")
        self._fit_school_label_font()
        if hasattr(self, "settings_overlay") and self.settings_overlay:
            self.settings_overlay.input_school.setText(self.okul_adi)
        if hasattr(self, "ws_thread") and self.ws_thread:
            self.ws_thread.update_school_name_param(self.okul_adi)

    def update_teacher_pin(self, new_pin: str):
        """Sunucudan veya idare panelinden gelen yeni Öğretmen PIN kodunu hashleyip kaydeder."""
        clean_pin = (new_pin or "").strip()
        if not re.fullmatch(r"\d{4,8}", clean_pin):
            return
        hashed_pin = hash_local_secret(clean_pin)
        if hashed_pin == self.ogretmen_pin:
            return
        self.ogretmen_pin = hashed_pin
        self.cfg.set("GENEL", "ogretmen_pin", self.ogretmen_pin)
        save_config(self.cfg)

    def update_security_provisioning(self, board_key: str = "", totp_secret: str = ""):
        """Sunucudan gelen gizli tahta anahtarını ve TOTP tohumunu kalıcı olarak kaydeder."""
        changed = False
        clean_key = (board_key or "").strip()
        clean_totp = (totp_secret or "").strip()

        if clean_key and clean_key != self.tahta_anahtar:
            self.tahta_anahtar = clean_key
            self.cfg.set("GENEL", "tahta_anahtar", clean_key)
            if hasattr(self, "ws_thread") and self.ws_thread:
                self.ws_thread.board_key = clean_key
                self.ws_thread._build_url()
            changed = True

        if clean_totp and clean_totp != self.totp_secret:
            self.totp_secret = clean_totp
            self.cfg.set("GENEL", "totp_secret", clean_totp)
            changed = True

        if changed:
            save_config(self.cfg)
            self.generate_qr()

    def show_announcement(self, message: str, duration_sec: int = 120, link_url: str = "", link_label: str = ""):
        play_alert_sound()
        self.current_announcement = {
            "message": message,
            "duration_sec": duration_sec,
            "link_url": link_url,
            "link_label": link_label,
            "timestamp": time.time()
        }
        self.banner.show_message(message, duration_sec, link_url=link_url, link_label=link_label)

        if self.is_locked:
            if hasattr(self, "announcement_overlay") and self.announcement_overlay:
                self.announcement_overlay.show_announcement(message, duration_sec, link_url=link_url, link_label=link_label)
        else:
            # 1. Ortada dikkat çekici popup aç
            if hasattr(self, "desktop_announcement_dlg") and self.desktop_announcement_dlg:
                try:
                    self.desktop_announcement_dlg.close_dialog()
                except Exception:
                    pass
            self.desktop_announcement_dlg = AnnouncementModalDialog(
                message, duration_sec, link_url=link_url, link_label=link_label, parent=None
            )
            self.desktop_announcement_dlg.show_centered_on_screen()

            # 2. Sağ alttaki 'Tahtayı Kilitle' butonunun hemen üstünde sabit kart göster
            self.show_desktop_announcement_card(message, duration_sec, link_url=link_url, link_label=link_label)

    def show_desktop_announcement_card(self, message: str, duration_sec: int = 120, link_url: str = "", link_label: str = ""):
        """Masaüstü açıkken sağ alt köşede kilit butonunun hemen üstünde duran sabit duyuru kartı"""
        if hasattr(self, "desktop_announcement_card") and self.desktop_announcement_card:
            try:
                self.desktop_announcement_card.close_card()
            except Exception:
                pass
        self.desktop_announcement_card = DesktopAnnouncementWidget(
            message, duration_sec, link_url=link_url, link_label=link_label, parent=None
        )
        self.desktop_announcement_card.position_above_relock(getattr(self, "relock_btn", None))
        self.desktop_announcement_card.show()

    def clear_announcements(self):
        """Tüm açık duyuru bileşenlerini temizler."""
        self.current_announcement = None
        self.pending_open_url = None
        if hasattr(self, "banner"):
            self.banner.stop_banner()
        if hasattr(self, "announcement_overlay") and self.announcement_overlay:
            self.announcement_overlay.close_announcement()
        if hasattr(self, "desktop_announcement_dlg") and self.desktop_announcement_dlg:
            try:
                self.desktop_announcement_dlg.close_dialog()
            except Exception:
                pass
        if hasattr(self, "desktop_announcement_card") and self.desktop_announcement_card:
            try:
                self.desktop_announcement_card.close_card()
            except Exception:
                pass

    def start_file_receive(self, data: dict):
        """Sunucudan gelen yönetici dosya gönderimini yalnızca kendi sunucusundan masaüstüne indirir."""
        download_path = (data.get("download_path") or "").strip()
        filename = (data.get("filename") or "dosya").strip()
        open_after = bool(data.get("open_after", False))
        if not download_path:
            return

        full_url = is_trusted_download_url(download_path, self.sunucu_url)
        if not full_url:
            print(f"[FILE] Güvensiz veya harici indirme adresi reddedildi: {download_path}")
            return

        dest_dir = get_user_desktop_dir()
        if not self.is_locked:
            if not getattr(self, "desktop_update_banner", None):
                self.desktop_update_banner = DesktopUpdateBanner()
            self.desktop_update_banner.show_top_right("📥 İdare Dosya Gönderiyor", f"{filename} (%0)")

        worker = FileDownloadThread(full_url, dest_dir, filename, open_after=open_after, board_key=self.tahta_anahtar, parent=self)
        worker.progress_changed.connect(self._on_file_progress)
        worker.finished_ok.connect(self._on_file_received)
        worker.failed.connect(self._on_file_failed)
        worker.finished.connect(lambda w=worker: self._cleanup_file_thread(w))
        self.file_download_threads.append(worker)
        worker.start()

    def _cleanup_file_thread(self, worker):
        try:
            if worker in self.file_download_threads:
                self.file_download_threads.remove(worker)
        except Exception:
            pass

    def _on_file_progress(self, percent: int, msg: str):
        if not self.is_locked:
            if not getattr(self, "desktop_update_banner", None):
                self.desktop_update_banner = DesktopUpdateBanner()
            if not self.desktop_update_banner.isVisible():
                self.desktop_update_banner.show_top_right("📥 İdare Dosya Gönderiyor", msg)
            self.desktop_update_banner.update_progress(percent, msg)

    def _on_file_received(self, saved_path: str, filename: str, open_after: bool):
        play_alert_sound()
        if not self.is_locked:
            if not getattr(self, "desktop_update_banner", None):
                self.desktop_update_banner = DesktopUpdateBanner()
            if not self.desktop_update_banner.isVisible():
                self.desktop_update_banner.show_top_right("📁 İdare Dosya Gönderdi", filename)
            self.desktop_update_banner.show_success(
                f"Masaüstüne kaydedildi: {filename}",
                title="📁 İdare Dosya Gönderdi",
            )
            QTimer.singleShot(6000, self._hide_update_ui)
            if open_after:
                QTimer.singleShot(300, lambda p=saved_path: open_local_file(p))
        else:
            self.banner.show_message(f"📁 Masaüstüne dosya gönderildi: {filename}", 25)
            if open_after:
                self.pending_open_file = saved_path

    def _on_file_failed(self, filename: str, err: str):
        print(f"[FILE] İndirme hatası ({filename}): {err}")
        if not self.is_locked:
            if not getattr(self, "desktop_update_banner", None):
                self.desktop_update_banner = DesktopUpdateBanner()
            if not self.desktop_update_banner.isVisible():
                self.desktop_update_banner.show_top_right("⚠️ Dosya İndirme Hatası", filename)
            self.desktop_update_banner.show_error(
                f"{filename}: {err}",
                title="⚠️ Dosya İndirilemedi",
            )
            QTimer.singleShot(5000, self._hide_update_ui)

    def handle_poweroff(self):
        """Tahtanın gücünü kapatır (shutdown)."""
        dlg = QDialog(self)
        dlg.setWindowFlags(Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.FramelessWindowHint | Qt.WindowType.Dialog)
        dlg.setStyleSheet("background: #0b1930; border: 2px solid #ef4444; border-radius: 20px; padding: 25px;")
        l = QVBoxLayout(dlg)
        icon = QLabel("🔌")
        icon.setFont(QFont("Segoe UI Emoji", 40))
        icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        l.addWidget(icon)
        t = QLabel("Etkileşimli Tahta Kapatılıyor...")
        t.setFont(QFont("Segoe UI", 20, QFont.Weight.Bold))
        t.setStyleSheet("color: #f87171;")
        t.setAlignment(Qt.AlignmentFlag.AlignCenter)
        l.addWidget(t)
        sub = QLabel("Sistem gücü kesiliyor, lütfen bekleyiniz.")
        sub.setFont(QFont("Segoe UI", 12))
        sub.setStyleSheet("color: #94a3b8;")
        sub.setAlignment(Qt.AlignmentFlag.AlignCenter)
        l.addWidget(sub)
        dlg.show()
        QApplication.processEvents()

        QTimer.singleShot(1800, self.execute_poweroff_command)

    def execute_poweroff_command(self):
        if sys.platform == "win32":
            subprocess.Popen(["shutdown", "/s", "/t", "2"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        else:
            for cmd in (["systemctl", "poweroff"], ["shutdown", "-h", "now"], ["poweroff"]):
                try:
                    res = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5)
                    if res.returncode == 0:
                        break
                except Exception:
                    continue

    # -------------------------------------------------------------
    # ⚙️ Ayarlar (In-Window Katman)
    # -------------------------------------------------------------
    def open_settings(self):
        self.clear_pin()
        if hasattr(self, "admin_settings_auth_overlay") and self.admin_settings_auth_overlay:
            self.admin_settings_auth_overlay.show_prompt()
        elif hasattr(self, "settings_overlay") and self.settings_overlay:
            self.settings_overlay.show_settings()

    def apply_new_settings(self, new_board: str, new_url: str, new_school: str = None, new_board_key: str = None):
        old_url = self.sunucu_url
        old_key = self.tahta_anahtar

        self.sinif_adi = new_board
        self.sunucu_url = new_url
        if new_school is not None and new_school.strip():
            self.okul_adi = new_school.strip()
        if new_board_key is not None:
            self.tahta_anahtar = new_board_key.strip()
            self.cfg.set("GENEL", "tahta_anahtar", self.tahta_anahtar)

        self.cfg.set("GENEL", "sinif_adi", self.sinif_adi)
        self.cfg.set("GENEL", "okul_adi", self.okul_adi)
        self.cfg.set("GENEL", "sunucu_ws_url", self.sunucu_url)
        save_config(self.cfg)

        self.lbl_class.setText(f"🖥️ {self.sinif_adi}")
        self.lbl_school.setText(f"🏫 {self.okul_adi}")
        self._fit_school_label_font()
        self.generate_qr()

        if new_url != old_url or self.tahta_anahtar != old_key:
            if hasattr(self, "ws_thread") and self.ws_thread:
                self.ws_thread.stop()
            self.init_network()
        else:
            updated = False
            if hasattr(self, "ws_thread") and self.ws_thread:
                self.ws_thread.update_school_name_param(self.okul_adi)
                updated = self.ws_thread.send_name_update(self.sinif_adi)
            if not updated:
                if hasattr(self, "ws_thread") and self.ws_thread:
                    self.ws_thread.stop()
                self.init_network()

    # -------------------------------------------------------------
    # 🛑 Sistem Tuşlarını Engelleme & Doğrudan Klavye Yönlendirme
    # -------------------------------------------------------------
    def keyPressEvent(self, event: QKeyEvent):
        if not self.is_locked:
            super().keyPressEvent(event)
            return

        if hasattr(self, "settings_overlay") and self.settings_overlay and self.settings_overlay.isVisible():
            self.settings_overlay.handle_key_event(event)
            return

        if hasattr(self, "admin_settings_auth_overlay") and self.admin_settings_auth_overlay and self.admin_settings_auth_overlay.isVisible():
            self.admin_settings_auth_overlay.handle_key_event(event)
            return

        if hasattr(self, "admin_exit_overlay") and self.admin_exit_overlay and self.admin_exit_overlay.isVisible():
            self.admin_exit_overlay.handle_key_event(event)
            return

        if (event.modifiers() == (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier) 
            and event.key() == Qt.Key.Key_Q):
            if hasattr(self, "admin_exit_overlay") and self.admin_exit_overlay:
                self.admin_exit_overlay.show_prompt()
            return

        key = event.key()
        text = event.text()
        if key in [Qt.Key.Key_0, Qt.Key.Key_1, Qt.Key.Key_2, Qt.Key.Key_3, Qt.Key.Key_4,
                   Qt.Key.Key_5, Qt.Key.Key_6, Qt.Key.Key_7, Qt.Key.Key_8, Qt.Key.Key_9]:
            digit_char = text if (text and text.isdigit()) else chr(ord('0') + (key - Qt.Key.Key_0))
            self.append_pin(digit_char)
            return

        if text and len(text) == 1 and text.isalnum():
            self.append_pin(text)
            return

        if key in [Qt.Key.Key_Return, Qt.Key.Key_Enter]:
            self.verify_pin()
            return

        if key == Qt.Key.Key_Backspace:
            if len(self.entered_pin) > 0:
                self.entered_pin = self.entered_pin[:-1]
                self._set_pin_display_style("active" if self.entered_pin else "normal")
                self.pin_display.setText(self._format_pin_dots())
            return
        if key == Qt.Key.Key_Delete:
            self.clear_pin()
            return

        event.ignore()

    def closeEvent(self, event):
        if self.is_locked:
            event.ignore()
        else:
            try:
                self.releaseKeyboard()
            except Exception:
                pass
            event.accept()


# -------------------------------------------------------------
# 🚀 Başlatıcı
# -------------------------------------------------------------
def main():
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setOrganizationName(DEVELOPER_NAME)

    # 🔒 Çift Açılış Koruması (Single Instance Mutex / Lock)
    # Sistemin yeniden başlaması, oturum kurtarma veya çift tıklama durumunda
    # 2. kopyanın açılmasını, ekranların üst üste binmesini ve karekod çakışmasını KESİN olarak engeller.
    temp_dir = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.TempLocation)
    user_identifier = os.environ.get("USER", os.environ.get("USERNAME", "etapadmin"))
    lock_file_path = os.path.join(temp_dir, f"tahta_kilit_{user_identifier}.lock")
    lock_file = QLockFile(lock_file_path)
    lock_file.setStaleLockTime(10000)  # 10 saniye sonra ölü kilitleri otomatik temizle

    if not lock_file.tryLock(150):
        lock_info = lock_file.getLockInfo()
        other_pid = lock_info[1] if lock_info and len(lock_info) > 1 else "Bilinmiyor"
        print(f"⚠️ [{APP_NAME}] Zaten çalışan bir oturum mevcut (PID: {other_pid})!")
        print("💡 Ekranların çakışmaması ve karekodun yanıp sönmemesi için 2. kopya güvenle durduruldu.")
        sys.exit(0)

    # Lock nesnesini çöp toplayıcıdan (GC) korumak için app nesnesine iliştir
    app._single_instance_lock = lock_file

    window = LockScreenWindow()
    window.show_kiosk_fullscreen()
    exit_code = app.exec()

    try:
        lock_file.unlock()
    except Exception:
        pass
    sys.exit(exit_code)


if __name__ == "__main__":
    main()
