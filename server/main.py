import asyncio
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import sys
import time
import uuid
from collections import defaultdict, deque
from urllib.parse import urlparse
from typing import Dict, List, Optional
from fastapi import Body, FastAPI, Request, WebSocket, WebSocketDisconnect, HTTPException, status, UploadFile, File, Form
from fastapi.responses import FileResponse
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

CURRENT_DIR = os.path.dirname(os.path.abspath(__file__))
if CURRENT_DIR not in sys.path:
    sys.path.insert(0, CURRENT_DIR)

DATA_DIR = os.path.join(CURRENT_DIR, "data")
os.makedirs(DATA_DIR, exist_ok=True)
SETTINGS_FILE = os.path.join(DATA_DIR, "settings.json")
AUDIT_LOG_FILE = os.path.join(DATA_DIR, "audit.log")
UPLOAD_DIR = os.path.join(DATA_DIR, "uploads")
os.makedirs(UPLOAD_DIR, exist_ok=True)
RELEASES_DIR = os.path.join(CURRENT_DIR, "releases")

MAX_UPLOAD_BYTES = 25 * 1024 * 1024  # 25 MB
UPLOAD_TTL_SECONDS = 900  # 15 dakika
MAX_STORED_UPLOADS = 10
DEFAULT_SCHOOL_NAME = "T.C. MİLLÎ EĞİTİM BAKANLIĞI — ETKİLEŞİMLİ TAHTA SİSTEMİ"
ALLOWED_FILE_EXTENSIONS = {
    ".pdf", ".ppt", ".pptx", ".doc", ".docx", ".xls", ".xlsx",
    ".mp3", ".wav", ".ogg", ".m4a", ".mp4", ".webm", ".mkv", ".mov",
    ".jpg", ".jpeg", ".png", ".txt",
}


def validate_file_magic_bytes(ext: str, header: bytes) -> bool:
    """Yüklenen dosyanın ilk baytlarının belirtilen uzantıyla uyumlu olup olmadığını doğrular."""
    if not header:
        return False
    e = (ext or "").lower()
    if e == ".pdf":
        return header.startswith(b"%PDF-")
    if e == ".png":
        return header.startswith(b"\x89PNG\r\n\x1a\n")
    if e in (".jpg", ".jpeg"):
        return header.startswith(b"\xff\xd8\xff")
    if e in (".docx", ".pptx", ".xlsx"):
        return header.startswith((b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08"))
    if e in (".doc", ".ppt", ".xls"):
        return header.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1")
    if e == ".mp3":
        return header.startswith(b"ID3") or (len(header) >= 2 and header[0] == 0xFF and (header[1] & 0xE0) == 0xE0)
    if e == ".wav":
        return len(header) >= 12 and header[:4] == b"RIFF" and header[8:12] == b"WAVE"
    if e == ".ogg":
        return header.startswith(b"OggS")
    if e in (".mp4", ".m4a", ".mov"):
        return len(header) >= 12 and (
            b"ftyp" in header[4:12]
            or (e == ".mov" and header[4:8] in (b"moov", b"mdat", b"wide", b"free"))
        )
    if e in (".webm", ".mkv"):
        return header.startswith(b"\x1a\x45\xdf\xa3")
    if e == ".txt":
        return b"\x00" not in header
    return False


def sanitize_filename(name: str) -> str:
    """Kullanıcı dosya adından yol traversal ve geçersiz karakterleri temizler (maks. 120 karakter)."""
    base = os.path.basename((name or "").replace("\\", "/")).strip()
    cleaned = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", base)
    stem, ext = os.path.splitext(cleaned)
    stem = stem.strip(" .") or "dosya"
    ext = re.sub(r'[^A-Za-z0-9.]', "", ext.lower())
    max_stem_len = max(1, 120 - len(ext))
    return f"{stem[:max_stem_len]}{ext}"

try:
    from . import config
except ImportError:
    import config

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("ETAP-Server")

_enable_docs = getattr(config, "ENABLE_API_DOCS", False)
app = FastAPI(
    title="ETAP Akıllı Kilit & Mobil Yönetim Sistemi",
    version="0.12.1",
    docs_url="/docs" if _enable_docs else None,
    redoc_url="/redoc" if _enable_docs else None,
    openapi_url="/openapi.json" if _enable_docs else None,
)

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

REMOTE_EXEC_PRESETS = {
    "disk": {"label": "💾 Disk Kullanımı", "desc": "df -h"},
    "memory": {"label": "🧠 RAM & CPU", "desc": "free -h && uptime"},
    "network": {"label": "🌐 Ağ & IP Bilgisi", "desc": "ip -br a"},
    "os_info": {"label": "🐧 Pardus Sürümü", "desc": "cat /etc/os-release"},
    "service_status": {"label": "🛡️ Kilit Servis Durumu", "desc": "systemctl --user status tahta-kilit.service"},
    "reboot": {"label": "🔄 Tahtayı Yeniden Başlat", "desc": "Root yardımcısı ile güvenli yeniden başlatma"},
}


def validate_package_list(raw_packages) -> List[str]:
    """Pardus APT paket adlarını enjeksiyona karşı doğrular (1-10 adet)."""
    if isinstance(raw_packages, str):
        tokens = [t.strip() for t in re.split(r"[\s,]+", raw_packages) if t.strip()]
    elif isinstance(raw_packages, list):
        tokens = [str(t).strip() for t in raw_packages if str(t).strip()]
    else:
        tokens = []

    if not tokens or len(tokens) > 10:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="En az 1, en fazla 10 geçerli paket adı giriniz!"
        )
    cleaned: List[str] = []
    for pkg in tokens:
        low = pkg.lower()
        if not SAFE_APT_PACKAGE_RE.match(low):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Geçersiz veya güvensiz paket adı: '{pkg}'"
            )
        if low not in cleaned:
            cleaned.append(low)
    return cleaned


def is_dangerous_command(cmd: str) -> bool:
    text = (cmd or "").strip()
    if not text:
        return True
    return any(pat.search(text) for pat in DANGEROUS_CMD_PATTERNS)

# CORS izinleri (ALLOWED_ORIGINS ortam değişkeni ile sınırlandırılabilir)
_raw_origins = getattr(config, "ALLOWED_ORIGINS", "*").strip()
_cors_origins = ["*"] if (not _raw_origins or _raw_origins == "*") else [o.strip() for o in _raw_origins.split(",") if o.strip()]
app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins,
    allow_credentials=(_cors_origins != ["*"]),
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def security_and_cache_headers_middleware(request: Request, call_next):
    """HTTP güvenlik başlıklarını ekler ve mobil arayüzde önbellek çakışmasını önler."""
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Permissions-Policy"] = "geolocation=(), microphone=()"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; "
        "script-src 'self' 'unsafe-inline'; "
        "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
        "font-src 'self' https://fonts.gstatic.com; "
        "img-src 'self' data: blob:; "
        "connect-src 'self'; "
        "frame-ancestors 'none'; "
        "base-uri 'self'; "
        "form-action 'self'"
    )

    path = request.url.path or "/"
    if path == "/" or path.endswith((".html", ".js", ".css")):
        response.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
    return response


# -------------------------------------------------------------
# 🛡️ Kriptografik Özetleme, Hız Sınırı & Oturum Token Güvenliği
# -------------------------------------------------------------
PBKDF2_ITERATIONS = 200_000


def _legacy_sha256_secret(plain: str) -> str:
    """Eski tek turlu sha256$ özetleri ve deterministik token imza anahtarı üretimi."""
    digest = hashlib.sha256(f"{config.SECRET_SALT}:{plain}".encode("utf-8")).hexdigest()
    return f"sha256${digest}"


def hash_secret(plain: str) -> str:
    """PIN / şifreyi rastgele tuzlu PBKDF2-HMAC-SHA256 özete çevirir."""
    salt = secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac(
        "sha256",
        plain.encode("utf-8"),
        f"{config.SECRET_SALT}:{salt}".encode("utf-8"),
        PBKDF2_ITERATIONS,
    ).hex()
    return f"pbkdf2_sha256${PBKDF2_ITERATIONS}${salt}${dk}"


def verify_secret(plain: str, expected: str) -> bool:
    """Sabit zamanlı (timing-safe) olarak PBKDF2, eski sha256$ veya düz metin şifreyi doğrular."""
    if not expected:
        return False
    if expected.startswith("pbkdf2_sha256$"):
        parts = expected.split("$")
        if len(parts) != 4:
            return False
        try:
            iterations = int(parts[1])
        except ValueError:
            return False
        salt, stored_dk = parts[2], parts[3]
        if iterations < 10_000 or not salt or not stored_dk:
            return False
        dk = hashlib.pbkdf2_hmac(
            "sha256",
            plain.encode("utf-8"),
            f"{config.SECRET_SALT}:{salt}".encode("utf-8"),
            iterations,
        ).hex()
        return hmac.compare_digest(dk, stored_dk)
    if expected.startswith("sha256$"):
        return hmac.compare_digest(_legacy_sha256_secret(plain), expected)
    return hmac.compare_digest(plain, expected)


class RateLimiter:
    """IP ve global kapsama (admin / teacher) göre kaba kuvvet saldırılarını engeller."""
    MAX_ATTEMPTS = 5
    WINDOW_SECONDS = 300
    LOCKOUT_SECONDS = 300
    GLOBAL_MAX_ATTEMPTS = 25
    GLOBAL_WINDOW_SECONDS = 300
    GLOBAL_LOCKOUT_SECONDS = 300
    MAX_TRACKED_KEYS = 2000

    def __init__(self):
        self.failures: Dict[tuple, List[float]] = defaultdict(list)
        self.blocked_until: Dict[tuple, float] = {}
        self.global_failures: Dict[str, List[float]] = defaultdict(list)
        self.global_blocked_until: Dict[str, float] = {}

    def reset(self):
        self.failures.clear()
        self.blocked_until.clear()
        self.global_failures.clear()
        self.global_blocked_until.clear()

    def _prune_stale(self, now: float):
        if len(self.failures) > self.MAX_TRACKED_KEYS:
            cutoff = now - self.WINDOW_SECONDS
            stale_keys = [k for k, ts_list in list(self.failures.items()) if not ts_list or ts_list[-1] <= cutoff]
            for k in stale_keys:
                self.failures.pop(k, None)
        if len(self.blocked_until) > self.MAX_TRACKED_KEYS:
            expired = [k for k, until in list(self.blocked_until.items()) if until <= now]
            for k in expired:
                self.blocked_until.pop(k, None)

    def is_blocked(self, ip: str, scope: str) -> tuple:
        now = time.time()
        g_until = self.global_blocked_until.get(scope, 0.0)
        if g_until > now:
            return True, max(1, int(g_until - now))
        if scope in self.global_blocked_until:
            del self.global_blocked_until[scope]

        key = (ip, scope)
        until = self.blocked_until.get(key, 0.0)
        if until > now:
            return True, max(1, int(until - now))
        if key in self.blocked_until:
            del self.blocked_until[key]
        return False, 0

    def record_failure(self, ip: str, scope: str) -> int:
        now = time.time()
        self._prune_stale(now)

        key = (ip, scope)
        cutoff = now - self.WINDOW_SECONDS
        recent = [t for t in self.failures[key] if t > cutoff]
        recent.append(now)
        self.failures[key] = recent

        g_cutoff = now - self.GLOBAL_WINDOW_SECONDS
        g_recent = [t for t in self.global_failures[scope] if t > g_cutoff]
        g_recent.append(now)
        self.global_failures[scope] = g_recent

        lock_sec = 0
        if len(recent) >= self.MAX_ATTEMPTS:
            self.blocked_until[key] = now + self.LOCKOUT_SECONDS
            self.failures[key] = []
            lock_sec = max(lock_sec, self.LOCKOUT_SECONDS)

        if len(g_recent) >= self.GLOBAL_MAX_ATTEMPTS:
            self.global_blocked_until[scope] = now + self.GLOBAL_LOCKOUT_SECONDS
            self.global_failures[scope] = []
            lock_sec = max(lock_sec, self.GLOBAL_LOCKOUT_SECONDS)

        return lock_sec

    def record_success(self, ip: str, scope: str):
        key = (ip, scope)
        self.failures.pop(key, None)
        self.blocked_until.pop(key, None)


rate_limiter = RateLimiter()
revoked_admin_tokens: Dict[str, float] = {}


class SecurityAuditLogger:
    """Güvenlik olaylarını bellekte (son 250 kayıt) ve audit.log dosyasında saklar."""
    def __init__(self, log_path: str, maxlen: int = 250):
        self.log_path = log_path
        self.events = deque(maxlen=maxlen)

    def record(self, event: str, ip: str = "-", detail: str = "", level: str = "INFO"):
        entry = {
            "ts": int(time.time()),
            "iso": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime()),
            "level": level,
            "event": event,
            "ip": ip or "-",
            "detail": detail,
        }
        self.events.append(entry)
        log_msg = f"[AUDIT] {event} | ip={entry['ip']} | {detail}"
        if level == "WARNING":
            logger.warning(log_msg)
        else:
            logger.info(log_msg)
        try:
            with open(self.log_path, "a", encoding="utf-8") as af:
                af.write(json.dumps(entry, ensure_ascii=False) + "\n")
        except Exception:
            pass

    def recent(self, limit: int = 50) -> List[dict]:
        lim = max(1, min(250, int(limit)))
        return list(reversed(list(self.events)))[:lim]


audit_logger = SecurityAuditLogger(AUDIT_LOG_FILE)


def get_client_ip(request: Request) -> str:
    trusted_proxies = getattr(config, "TRUSTED_PROXY_COUNT", 1)
    forwarded = request.headers.get("x-forwarded-for", "").strip()
    if trusted_proxies > 0 and forwarded:
        parts = [p.strip() for p in forwarded.split(",") if p.strip()]
        if parts:
            idx = max(0, len(parts) - trusted_proxies)
            return parts[idx]
    if request.client and request.client.host:
        return request.client.host
    return "unknown"

# -------------------------------------------------------------
# 📡 Canlı Tahta WebSocket Yöneticisi (Connection Manager)
# -------------------------------------------------------------
class BoardConnectionManager:
    def __init__(self):
        # board_id (benzersiz cihaz kimliği) -> WebSocket
        self.active_connections: Dict[str, WebSocket] = {}
        # board_id -> son görülme zamanı (timestamp)
        self.board_last_seen: Dict[str, float] = {}
        # board_id -> kilit durumu ("locked" veya "unlocked")
        self.board_status: Dict[str, str] = {}
        # board_id -> sınıf/tahta görünen adı (Örn: "9-A")
        self.board_names: Dict[str, str] = {}
        # board_id -> istemci sürümü (Örn: "v0.4.0")
        self.board_versions: Dict[str, str] = {}
        # board_id -> canlı güncelleme/durum detay mesajı
        self.board_update_msg: Dict[str, str] = {}
        # board_id -> bağlantı istemci IP adresi
        self.board_ips: Dict[str, str] = {}
        # Merkezi Okul / Kurum Adı ve PIN Ayarları (Tüm bağlı tahtalara yayınlanır)
        self.school_name: str = DEFAULT_SCHOOL_NAME
        self.school_name_custom: bool = False
        self.teacher_pin_custom: bool = False
        self.admin_pin_custom: bool = False
        self.teacher_pin_hash: str = ""
        self.admin_pin_hash: str = ""
        self.require_qr_for_unlock: Optional[bool] = None
        self.load_settings()
        # Bekleyen ekran görüntüsü yanıtları (request_id -> asyncio.Future)
        self.pending_screenshots: Dict[str, asyncio.Future] = {}
        # Bekleyen uzaktan uçbirim yanıtları (request_id -> asyncio.Future)
        self.pending_execs: Dict[str, asyncio.Future] = {}
        # Tahta bazlı son Pardus APT güncelleme/paket durumu (board_id -> dict)
        self.board_pardus_info: Dict[str, dict] = {}
        # Sunucuda tutulan aktif duyuru (yeni bağlanan tahtalara da iletilir)
        self.active_announcement: Optional[dict] = None
        # Geçici olarak masaüstüne gönderilen dosyalar (file_id -> metadata)
        self.uploaded_files: Dict[str, dict] = {}

    def cleanup_expired_uploads(self):
        """Süresi (15 dk) dolmuş veya saklama limitini aşan en eski yükleme dosyalarını temizler."""
        now = time.time()
        expired_ids = [
            f_id for f_id, info in list(self.uploaded_files.items())
            if (now - info.get("created_at", 0) > UPLOAD_TTL_SECONDS)
            or not os.path.isfile(info.get("path", ""))
        ]
        for f_id in expired_ids:
            info = self.uploaded_files.pop(f_id, None)
            if info and info.get("path") and os.path.isfile(info["path"]):
                try:
                    os.remove(info["path"])
                except Exception:
                    pass

        while len(self.uploaded_files) > MAX_STORED_UPLOADS:
            oldest_id = min(
                self.uploaded_files.keys(),
                key=lambda k: self.uploaded_files[k].get("created_at", 0)
            )
            info = self.uploaded_files.pop(oldest_id, None)
            if info and info.get("path") and os.path.isfile(info["path"]):
                try:
                    os.remove(info["path"])
                except Exception:
                    pass

    def load_settings(self):
        """Kalıcı ayarları (okul adı, öğretmen/idare PIN) settings.json ve ortam değişkenlerinden yükler."""
        data = {}
        if os.path.exists(SETTINGS_FILE):
            try:
                with open(SETTINGS_FILE, "r", encoding="utf-8") as f:
                    data = json.load(f) or {}
            except Exception as e:
                logger.error(f"Ayarlar okunamadı: {e}")

        env_school = getattr(config, "SCHOOL_NAME", "").strip()
        if env_school:
            self.school_name = env_school
            self.school_name_custom = True
        else:
            saved_name = str(data.get("school_name", "")).strip()
            if saved_name:
                self.school_name = saved_name
                self.school_name_custom = bool(data.get("school_name_custom")) or (saved_name != DEFAULT_SCHOOL_NAME)
            else:
                self.school_name = DEFAULT_SCHOOL_NAME
                self.school_name_custom = False

        saved_teacher_hash = str(data.get("teacher_pin_hash", "")).strip()
        saved_teacher_pin = str(data.get("teacher_pin", "")).strip()
        if saved_teacher_hash:
            self.teacher_pin_hash = saved_teacher_hash
            self.teacher_pin_custom = bool(data.get("teacher_pin_custom", True))
        elif saved_teacher_pin:
            config.TEACHER_PIN = saved_teacher_pin
            self.teacher_pin_hash = hash_secret(saved_teacher_pin)
            self.teacher_pin_custom = bool(data.get("teacher_pin_custom", True))
        else:
            self.teacher_pin_hash = ""
            self.teacher_pin_custom = False

        saved_admin_hash = str(data.get("admin_pin_hash", "")).strip()
        saved_admin_pin = str(data.get("admin_pin", "")).strip()
        if saved_admin_hash:
            self.admin_pin_hash = saved_admin_hash
            self.admin_pin_custom = bool(data.get("admin_pin_custom", True))
        elif saved_admin_pin:
            config.ADMIN_PIN = saved_admin_pin
            self.admin_pin_hash = hash_secret(saved_admin_pin)
            self.admin_pin_custom = bool(data.get("admin_pin_custom", True))
        else:
            self.admin_pin_hash = ""
            self.admin_pin_custom = False

        if isinstance(data.get("require_qr_for_unlock"), bool):
            self.require_qr_for_unlock = bool(data["require_qr_for_unlock"])
        else:
            self.require_qr_for_unlock = None

    def check_teacher_pin(self, pin: str) -> bool:
        clean = (pin or "").strip()
        if not clean:
            return False
        if self.teacher_pin_custom and self.teacher_pin_hash:
            return verify_secret(clean, self.teacher_pin_hash)
        return verify_secret(clean, config.TEACHER_PIN)

    def check_admin_pin(self, pin: str) -> bool:
        clean = (pin or "").strip()
        if not clean:
            return False
        if self.admin_pin_custom and self.admin_pin_hash:
            return verify_secret(clean, self.admin_pin_hash)
        return verify_secret(clean, config.ADMIN_PIN)

    def get_admin_key_material(self) -> str:
        if self.admin_pin_custom and self.admin_pin_hash:
            return self.admin_pin_hash
        return _legacy_sha256_secret(config.ADMIN_PIN)

    def get_teacher_key_material(self) -> str:
        if self.teacher_pin_custom and self.teacher_pin_hash:
            return self.teacher_pin_hash
        return _legacy_sha256_secret(config.TEACHER_PIN)

    def save_settings(self):
        """Okul adı ve özelleştirilmiş PIN özetlerini settings.json içine kalıcı kaydeder (düz metin yazmaz)."""
        payload = {
            "school_name": self.school_name,
            "school_name_custom": self.school_name_custom,
        }
        if self.teacher_pin_custom:
            if not self.teacher_pin_hash:
                self.teacher_pin_hash = hash_secret(config.TEACHER_PIN)
            payload["teacher_pin_hash"] = self.teacher_pin_hash
            payload["teacher_pin_custom"] = True
        if self.admin_pin_custom:
            if not self.admin_pin_hash:
                self.admin_pin_hash = hash_secret(config.ADMIN_PIN)
            payload["admin_pin_hash"] = self.admin_pin_hash
            payload["admin_pin_custom"] = True
        if self.require_qr_for_unlock is not None:
            payload["require_qr_for_unlock"] = bool(self.require_qr_for_unlock)

        try:
            with open(SETTINGS_FILE, "w", encoding="utf-8") as f:
                json.dump(payload, f, ensure_ascii=False, indent=2)
        except Exception as e:
            logger.error(f"Ayarlar kaydedilemedi: {e}")

    def is_qr_required_for_unlock(self) -> bool:
        if self.require_qr_for_unlock is not None:
            return bool(self.require_qr_for_unlock)
        return bool(getattr(config, "REQUIRE_QR_FOR_UNLOCK", False))

    def save_qr_policy(self, enabled: bool):
        self.require_qr_for_unlock = bool(enabled)
        self.save_settings()

    def save_school_name(self, name: str, custom: bool = True):
        self.school_name = name.strip()
        self.school_name_custom = bool(custom)
        self.save_settings()

    async def connect(
        self,
        board_id: str,
        websocket: WebSocket,
        name: Optional[str] = None,
        version: Optional[str] = None,
        client_ip: str = "",
    ):
        await websocket.accept()
        self.active_connections[board_id] = websocket
        self.board_last_seen[board_id] = time.time()
        self.board_status[board_id] = "locked"
        self.board_names[board_id] = name or self.board_names.get(board_id, board_id)
        self.board_versions[board_id] = version or self.board_versions.get(board_id, "")
        self.board_update_msg.pop(board_id, None)
        if client_ip:
            self.board_ips[board_id] = client_ip
        logger.info(f"🟢 Tahta bağlandı: [{board_id}] ('{self.board_names[board_id]}') (Toplam bağlı: {len(self.active_connections)})")

    def update_name(self, board_id: str, new_name: str):
        old_name = self.board_names.get(board_id, board_id)
        self.board_names[board_id] = new_name
        logger.info(f"✏️ Tahta adı güncellendi: [{board_id}] '{old_name}' -> '{new_name}'")

    def disconnect(self, board_id: str, websocket: Optional[WebSocket] = None):
        if board_id in self.active_connections:
            # SADECE ayrılan websocket o anki aktif websocket ise sil (yeniden bağlanma çakışmalarını önler)
            if websocket is None or self.active_connections.get(board_id) == websocket:
                del self.active_connections[board_id]
                if board_id in self.board_status:
                    del self.board_status[board_id]
                if board_id in self.board_last_seen:
                    del self.board_last_seen[board_id]
                self.board_versions.pop(board_id, None)
                self.board_update_msg.pop(board_id, None)
                self.board_ips.pop(board_id, None)
                self.board_pardus_info.pop(board_id, None)
                logger.info(f"🔴 Tahta ayrıldı ve listeden temizlendi: [{board_id}]")
            else:
                logger.info(f"ℹ️ [{board_id}] için eski bir soket kapandı, mevcut aktif soket korunuyor.")

    def is_connected(self, board_id: str) -> bool:
        return board_id in self.active_connections

    def find_board(self, identifier: str) -> Optional[str]:
        """Hem cihaz ID'sine (etap-xxx) hem de sınıf adına ('9-A') göre aktif tahtayı bulur"""
        if identifier in self.active_connections:
            return identifier
        for b_id, name in self.board_names.items():
            if name.strip().lower() == identifier.strip().lower() and b_id in self.active_connections:
                return b_id
        return None

    async def send_to_board(self, board_id: str, message: dict) -> bool:
        if board_id in self.active_connections:
            try:
                ws = self.active_connections[board_id]
                await ws.send_text(json.dumps(message))
                return True
            except Exception as e:
                logger.error(f"Mesaj gönderme hatası [{board_id}]: {e}")
                self.disconnect(board_id)
                return False
        return False

    async def broadcast_all(self, message: dict) -> int:
        success_count = 0
        disconnected = []
        for board_id, ws in list(self.active_connections.items()):
            try:
                await ws.send_text(json.dumps(message))
                success_count += 1
            except Exception:
                disconnected.append(board_id)
        for b_id in disconnected:
            self.disconnect(b_id)
        return success_count

    def get_online_boards(self, online_only: bool = True) -> List[dict]:
        boards = []
        if online_only:
            target_ids = list(self.active_connections.keys())
        else:
            target_ids = list(set(list(self.active_connections.keys()) + list(self.board_last_seen.keys())))

        for b_id in target_ids:
            boards.append({
                "id": b_id,
                "name": self.board_names.get(b_id, b_id),
                "status": self.board_status.get(b_id, "locked"),
                "online": b_id in self.active_connections,
                "last_seen": int(self.board_last_seen.get(b_id, time.time())),
                "version": self.board_versions.get(b_id, ""),
                "update_msg": self.board_update_msg.get(b_id, ""),
                "pardus_info": self.board_pardus_info.get(b_id, {}),
            })
        return boards

    def cleanup_offline(self) -> int:
        removed = 0
        all_ids = set(list(self.board_last_seen.keys()) + list(self.board_names.keys()))
        for b_id in all_ids:
            if b_id not in self.active_connections:
                if b_id in self.board_last_seen:
                    del self.board_last_seen[b_id]
                if b_id in self.board_names:
                    del self.board_names[b_id]
                if b_id in self.board_status:
                    del self.board_status[b_id]
                self.board_versions.pop(b_id, None)
                self.board_update_msg.pop(b_id, None)
                self.board_ips.pop(b_id, None)
                self.board_pardus_info.pop(b_id, None)
                removed += 1
        return removed


manager = BoardConnectionManager()


def _sign_admin_token_payload(payload_str: str) -> str:
    key = f"{config.SECRET_SALT}:{manager.get_admin_key_material()}".encode("utf-8")
    return hmac.new(key, payload_str.encode("utf-8"), hashlib.sha256).hexdigest()


def create_admin_session_token(ttl_seconds: int = 1800) -> str:
    """İdare paneli için imzalı geçici oturum bileti (varsayılan 30 dk) üretir."""
    exp_ts = int(time.time()) + ttl_seconds
    nonce = secrets.token_urlsafe(12)
    payload_str = f"{exp_ts}.{nonce}"
    sig = _sign_admin_token_payload(payload_str)
    return f"{payload_str}.{sig}"


def _cleanup_revoked_tokens():
    now = time.time()
    expired = [tok for tok, exp in list(revoked_admin_tokens.items()) if exp <= now]
    for tok in expired:
        revoked_admin_tokens.pop(tok, None)


def extract_admin_token(request: Request) -> str:
    tok = (request.headers.get("x-admin-token") or "").strip()
    if tok:
        return tok
    auth_hdr = (request.headers.get("authorization") or "").strip()
    if auth_hdr.lower().startswith("bearer "):
        return auth_hdr[7:].strip()
    return ""


def verify_admin_session_token(token: str) -> bool:
    clean = (token or "").strip()
    if not clean:
        return False
    _cleanup_revoked_tokens()
    if clean in revoked_admin_tokens:
        return False
    parts = clean.split(".")
    if len(parts) != 3:
        return False
    exp_str, nonce, sig = parts
    try:
        exp_ts = int(exp_str)
    except ValueError:
        return False
    if exp_ts < time.time() or not nonce:
        return False
    expected_sig = _sign_admin_token_payload(f"{exp_str}.{nonce}")
    return hmac.compare_digest(sig, expected_sig)


def revoke_admin_session_token(token: str):
    clean = (token or "").strip()
    if not clean:
        return
    _cleanup_revoked_tokens()
    exp_ts = time.time() + 1800
    parts = clean.split(".")
    if len(parts) == 3:
        try:
            exp_ts = max(exp_ts, int(parts[0]))
        except ValueError:
            pass
    revoked_admin_tokens[clean] = exp_ts


revoked_exec_tokens: Dict[str, float] = {}


def _sign_exec_token_payload(payload_str: str) -> str:
    exec_pin = getattr(config, "REMOTE_EXEC_PIN", "").strip()
    key = f"{config.SECRET_SALT}:exec:{exec_pin}".encode("utf-8")
    return hmac.new(key, payload_str.encode("utf-8"), hashlib.sha256).hexdigest()


def create_exec_session_token(ttl_seconds: Optional[int] = None) -> tuple:
    """Uzaktan uçbirim ve paket kurulumu için kısa ömürlü (varsayılan 5 dk) 2FA oturum bileti üretir."""
    ttl = ttl_seconds if ttl_seconds is not None else getattr(config, "EXEC_TOKEN_TTL_SECONDS", 300)
    exp_ts = int(time.time()) + max(60, int(ttl))
    nonce = secrets.token_urlsafe(12)
    payload_str = f"{exp_ts}.{nonce}"
    sig = _sign_exec_token_payload(payload_str)
    return f"{payload_str}.{sig}", max(60, int(ttl))


def extract_exec_token(request: Request) -> str:
    return (request.headers.get("x-exec-token") or "").strip()


def verify_exec_session_token(token: str) -> bool:
    clean = (token or "").strip()
    if not clean:
        return False
    now = time.time()
    for t, exp in list(revoked_exec_tokens.items()):
        if exp <= now:
            revoked_exec_tokens.pop(t, None)
    if clean in revoked_exec_tokens:
        return False
    parts = clean.split(".")
    if len(parts) != 3:
        return False
    exp_str, nonce, sig = parts
    try:
        exp_ts = int(exp_str)
    except ValueError:
        return False
    if exp_ts < now or not nonce:
        return False
    expected_sig = _sign_exec_token_payload(f"{exp_str}.{nonce}")
    return hmac.compare_digest(sig, expected_sig)


def revoke_exec_session_token(token: str):
    clean = (token or "").strip()
    if not clean:
        return
    exp_ts = time.time() + 600
    parts = clean.split(".")
    if len(parts) == 3:
        try:
            exp_ts = max(exp_ts, int(parts[0]))
        except ValueError:
            pass
    revoked_exec_tokens[clean] = exp_ts


def require_exec_auth(request: Request):
    """Özellik açık mı + geçerli 5 dk imzalı X-Exec-Token var mı kontrol eder."""
    if not getattr(config, "ENABLE_REMOTE_EXEC", False):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Uzaktan Uçbirim & Program Kurucu sunucu ayarlarından devre dışı (ENABLE_REMOTE_EXEC=false)."
        )
    if not getattr(config, "REMOTE_EXEC_PIN", "").strip():
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Sunucuda REMOTE_EXEC_PIN ortam değişkeni tanımlı değil."
        )
    tok = extract_exec_token(request)
    if tok and verify_exec_session_token(tok):
        return
    audit_logger.record("exec_auth_fail", get_client_ip(request), "Geçersiz veya süresi dolmuş X-Exec-Token", level="WARNING")
    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Uçbirim yetki süresi dolmuş veya geçersiz! Lütfen Uçbirim Şifresi + 4 haneli TOTP kodunu tekrar doğrulayın."
    )


def _raise_if_blocked(ip: str, scope: str):
    blocked, retry_sec = rate_limiter.is_blocked(ip, scope)
    if blocked:
        mins = max(1, (retry_sec + 59) // 60)
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"Çok fazla hatalı deneme! Güvenlik nedeniyle {mins} dakika bekleyiniz ({retry_sec} sn).",
            headers={"Retry-After": str(retry_sec)},
        )


def _sign_teacher_token_payload(payload_str: str) -> str:
    key = f"{config.SECRET_SALT}:teacher:{manager.get_teacher_key_material()}".encode("utf-8")
    return hmac.new(key, payload_str.encode("utf-8"), hashlib.sha256).hexdigest()


def create_teacher_session_token(ttl_seconds: int = 86400 * 7) -> str:
    """Öğretmen paneli için imzalı oturum bileti (varsayılan 7 gün) üretir."""
    exp_ts = int(time.time()) + ttl_seconds
    nonce = secrets.token_urlsafe(12)
    payload_str = f"{exp_ts}.{nonce}"
    sig = _sign_teacher_token_payload(payload_str)
    return f"{payload_str}.{sig}"


def extract_teacher_token(request: Request) -> str:
    return (request.headers.get("x-teacher-token") or "").strip()


def verify_teacher_session_token(token: str) -> bool:
    clean = (token or "").strip()
    if not clean:
        return False
    parts = clean.split(".")
    if len(parts) != 3:
        return False
    exp_str, nonce, sig = parts
    try:
        exp_ts = int(exp_str)
    except ValueError:
        return False
    if exp_ts < time.time() or not nonce:
        return False
    expected_sig = _sign_teacher_token_payload(f"{exp_str}.{nonce}")
    return hmac.compare_digest(sig, expected_sig)


def require_teacher_auth(request: Request, pin: Optional[str] = None):
    token = extract_teacher_token(request)
    if token and verify_teacher_session_token(token):
        return

    ip = get_client_ip(request)
    _raise_if_blocked(ip, "teacher")
    if pin and manager.check_teacher_pin(pin):
        rate_limiter.record_success(ip, "teacher")
        return

    if token and not pin:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Öğretmen oturumu geçersiz veya süresi dolmuş! Lütfen PIN kodunuzu girin."
        )

    lock_sec = rate_limiter.record_failure(ip, "teacher")
    if lock_sec:
        audit_logger.record("rate_limit_blocked", ip, "scope=teacher", level="WARNING")
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Çok fazla hatalı öğretmen PIN denemesi! 5 dakika geçici engel uygulandı.",
            headers={"Retry-After": str(lock_sec)},
        )
    audit_logger.record("auth_teacher_fail", ip, "Hatalı Öğretmen PIN denemesi", level="WARNING")
    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Hatalı Öğretmen PIN Kodu!"
    )


def require_board_read_auth(request: Request):
    """Tahta listesini okumak için geçerli Öğretmen veya İdare oturumu ister."""
    admin_tok = extract_admin_token(request)
    if admin_tok and verify_admin_session_token(admin_tok):
        return
    teacher_tok = extract_teacher_token(request)
    if teacher_tok and verify_teacher_session_token(teacher_tok):
        return
    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Tahta listesini görmek için Öğretmen veya İdare girişi gereklidir."
    )


def require_admin_auth(request: Request, admin_pin: Optional[str] = None):
    token = extract_admin_token(request)
    if token and verify_admin_session_token(token):
        return

    ip = get_client_ip(request)
    _raise_if_blocked(ip, "admin")
    if admin_pin and manager.check_admin_pin(admin_pin):
        rate_limiter.record_success(ip, "admin")
        return

    if token and not admin_pin:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="İdare oturumu geçersiz veya süresi dolmuş! Lütfen tekrar giriş yapın."
        )

    lock_sec = rate_limiter.record_failure(ip, "admin")
    if lock_sec:
        audit_logger.record("rate_limit_blocked", ip, "scope=admin", level="WARNING")
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Çok fazla hatalı İdare PIN denemesi! 5 dakika geçici engel uygulandı.",
            headers={"Retry-After": str(lock_sec)},
        )
    audit_logger.record("auth_admin_fail", ip, "Yetkisiz İdare isteği", level="WARNING")
    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Hatalı Müdür/İdare Giriş Kodu!"
    )


def require_poweroff_auth(request: Request, pin: Optional[str] = None):
    admin_tok = extract_admin_token(request)
    if admin_tok and verify_admin_session_token(admin_tok):
        return
    teacher_tok = extract_teacher_token(request)
    if teacher_tok and verify_teacher_session_token(teacher_tok):
        return

    ip = get_client_ip(request)
    _raise_if_blocked(ip, "teacher")
    _raise_if_blocked(ip, "admin")
    if pin and (manager.check_teacher_pin(pin) or manager.check_admin_pin(pin)):
        rate_limiter.record_success(ip, "teacher")
        rate_limiter.record_success(ip, "admin")
        return

    lock_sec = rate_limiter.record_failure(ip, "teacher")
    if lock_sec:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Çok fazla hatalı PIN denemesi! 5 dakika geçici engel uygulandı.",
            headers={"Retry-After": str(lock_sec)},
        )
    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Hatalı PIN Kodu! Tahtayı kapatmak için yetkili şifresi gereklidir."
    )


# -------------------------------------------------------------
# 📩 API İstek Modelleri
# -------------------------------------------------------------
class UnlockRequest(BaseModel):
    board_id: str
    pin: Optional[str] = ""
    qr_token: Optional[str] = None

class LockRequest(BaseModel):
    board_id: str
    pin: Optional[str] = ""

class PoweroffRequest(BaseModel):
    board_id: str
    pin: Optional[str] = ""

class TeacherVerifyRequest(BaseModel):
    pin: str

class BroadcastRequest(BaseModel):
    admin_pin: Optional[str] = ""
    target: str  # "all" veya belirli bir "board_id" (örn: "9-A")
    message: str
    duration_sec: int = 120  # Ekranda kaç saniye aksın
    link_url: Optional[str] = None
    link_label: Optional[str] = None

class BroadcastClearRequest(BaseModel):
    admin_pin: Optional[str] = ""
    target: str = "all"

class SchoolSettingsRequest(BaseModel):
    admin_pin: Optional[str] = ""
    school_name: str


class QrPolicyRequest(BaseModel):
    require_qr_for_unlock: bool
    admin_pin: Optional[str] = ""

class ScreenshotRequest(BaseModel):
    board_id: str
    admin_pin: Optional[str] = ""
    width: int = 960
    quality: int = 72
    last_hash: Optional[str] = None

class ThumbnailsRequest(BaseModel):
    admin_pin: Optional[str] = ""
    width: int = 320
    quality: int = 40
    hashes: Dict[str, str] = {}

class BulkActionRequest(BaseModel):
    admin_pin: Optional[str] = ""

class BoardUpdateRequest(BaseModel):
    board_id: str
    admin_pin: Optional[str] = ""

class AdminVerifyRequest(BaseModel):
    admin_pin: str

class PinUpdateRequest(BaseModel):
    current_admin_pin: Optional[str] = ""
    new_teacher_pin: Optional[str] = None
    new_admin_pin: Optional[str] = None


class ProvisionKeyRequest(BaseModel):
    admin_pin: Optional[str] = ""
    board_key: Optional[str] = ""
    sync_totp: bool = True


class ExecUnlockRequest(BaseModel):
    exec_pin: str
    totp: str


class PardusPackageRequest(BaseModel):
    board_id: str
    operation: str = "install"  # "install" | "remove"
    packages: str


class BulkPardusPackageRequest(BaseModel):
    operation: str = "install"
    packages: str


class RemoteExecRequest(BaseModel):
    board_id: str
    preset: Optional[str] = None
    command: Optional[str] = None


# -------------------------------------------------------------
# 🔐 RFC 6238 Kriptografik TOTP & İmzalı QR Doğrulama Yardımcıları
# -------------------------------------------------------------
def get_totp_secret() -> str:
    """Okula özel gizli TOTP tohumunu döner (TOTP_SECRET yoksa SECRET_SALT üzerinden deterministik türetir)."""
    env_secret = getattr(config, "TOTP_SECRET", "").strip()
    if env_secret:
        return env_secret
    return hashlib.sha256(f"etap-totp-v2:{config.SECRET_SALT}".encode("utf-8")).hexdigest()[:32]


def generate_totp_code(secret: str, timestamp: Optional[float] = None, digits: int = 4, period: int = 30) -> str:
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


def verify_totp_code(entered: str, secret: str, timestamp: Optional[float] = None, window: int = 1, digits: int = 4, period: int = 30) -> bool:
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


def verify_qr_token(board_id: str, qr_token: str) -> bool:
    """Telefondan gelen t.sig biçimli QR token'ını süre ve kriptografik imza açısından doğrular."""
    clean = (qr_token or "").strip()
    if "." not in clean:
        return False
    ts_str, sig = clean.split(".", 1)
    try:
        ts_val = int(ts_str)
    except ValueError:
        return False
    if not sig:
        return False

    validity = max(10, int(getattr(config, "QR_VALIDITY_SECONDS", 45)))
    if abs(time.time() - ts_val) > validity:
        return False

    secrets_to_try = [get_totp_secret()]
    bkey = getattr(config, "BOARD_API_KEY", "").strip()
    if bkey:
        secrets_to_try.append(bkey)

    for sec in secrets_to_try:
        expected = sign_qr_timestamp(board_id, ts_val, sec)
        if hmac.compare_digest(sig, expected):
            return True
    return False


def _require_board_key_http(request: Request):
    """BOARD_API_KEY tanımlıysa HTTP isteklerinde X-Board-Key veya ?key= doğrulaması yapar."""
    required_key = getattr(config, "BOARD_API_KEY", "").strip()
    if not required_key:
        return
    provided = (
        request.headers.get("x-board-key")
        or request.query_params.get("key")
        or ""
    ).strip()
    if not provided or not hmac.compare_digest(provided, required_key):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Yetkisiz tahta anahtarı!"
        )

# -------------------------------------------------------------
# 🌐 WebSocket Uç Noktası (Pardus ETAP Tahtaları Buraya Bağlanır)
# -------------------------------------------------------------
@app.websocket("/ws/board/{board_id}")
async def websocket_board_endpoint(websocket: WebSocket, board_id: str, name: Optional[str] = None):
    client_ip = get_client_ip(websocket)
    if not re.fullmatch(r"[A-Za-z0-9._-]{1,64}", board_id or ""):
        audit_logger.record("ws_rejected", client_ip, f"Geçersiz board_id: {board_id}", level="WARNING")
        logger.warning(f"🚫 Geçersiz tahta kimliği ile WebSocket reddedildi: [{board_id}]")
        await websocket.close(code=1008, reason="Geçersiz tahta kimliği")
        return

    required_key = getattr(config, "BOARD_API_KEY", "").strip()
    if required_key:
        provided_key = (
            websocket.query_params.get("key")
            or websocket.headers.get("x-board-key")
            or ""
        ).strip()
        if not provided_key or not hmac.compare_digest(provided_key, required_key):
            audit_logger.record("ws_rejected", client_ip, f"Yetkisiz tahta anahtarı: {board_id}", level="WARNING")
            logger.warning(f"🚫 Yetkisiz WebSocket tahta bağlantı denemesi reddedildi: [{board_id}]")
            await websocket.close(code=1008, reason="Yetkisiz tahta anahtarı")
            return
    max_ws = getattr(config, "MAX_WS_CONNECTIONS", 200)
    max_per_ip = getattr(config, "MAX_WS_PER_IP", 50)
    if board_id not in manager.active_connections and len(manager.active_connections) >= max_ws:
        logger.warning(f"🚫 Maksimum WebSocket bağlantı limiti aşıldı ({max_ws}): [{board_id}]")
        await websocket.close(code=1008, reason="Bağlantı limiti aşıldı")
        return
    same_ip_count = sum(
        1 for b_id, ip_val in manager.board_ips.items()
        if b_id != board_id and ip_val == client_ip and b_id in manager.active_connections
    )
    if same_ip_count >= max_per_ip:
        logger.warning(f"🚫 IP başına WebSocket limiti aşıldı ({client_ip}): [{board_id}]")
        await websocket.close(code=1008, reason="Bağlantı limiti aşıldı")
        return

    raw_q_name = re.sub(r"[\x00-\x1f\x7f]", "", (websocket.query_params.get("name") or "")).strip()[:64]
    raw_arg_name = re.sub(r"[\x00-\x1f\x7f]", "", (name or "")).strip()[:64]
    query_version = re.sub(r"[\x00-\x1f\x7f]", "", (websocket.query_params.get("version") or "")).strip()[:32]
    query_school = re.sub(r"[\x00-\x1f\x7f]", "", (websocket.query_params.get("school_name") or "")).strip()[:140]
    initial_name = raw_q_name or raw_arg_name or board_id
    await manager.connect(board_id, websocket, initial_name, version=query_version, client_ip=client_ip)
    try:
        # Sunucu Render vb. yeniden başlatmadan varsayılan kurum adıyla açıldıysa,
        # bağlanan tahtadaki kayıtlı gerçek kurum adını sunucuya otomatik geri yükle
        if (
            not manager.school_name_custom
            and query_school
            and query_school != DEFAULT_SCHOOL_NAME
        ):
            manager.save_school_name(query_school, custom=True)
            logger.info(f"🏫 Kurum adı tahta bildiriminden geri yüklendi: '{query_school}'")

        # Güvenlik: Korumasız WebSocket el sıkışmalarında düz metin öğretmen PIN'i sızdırma
        sync_teacher_pin = (
            config.TEACHER_PIN
            if (required_key and manager.teacher_pin_custom and manager.check_teacher_pin(config.TEACHER_PIN))
            else ""
        )

        # Tahtaya ilk bağlantı onayı ve merkezi okul/PIN durumunu gönder
        await websocket.send_text(json.dumps({
            "action": "welcome",
            "board_id": board_id,
            "name": manager.board_names.get(board_id, initial_name),
            "school_name": manager.school_name,
            "school_name_custom": manager.school_name_custom,
            "teacher_pin": sync_teacher_pin,
            "teacher_pin_custom": manager.teacher_pin_custom,
            "totp_secret": get_totp_secret() if required_key else "",
            "message": f"Bağlantı kuruldu: {manager.board_names.get(board_id, initial_name)}"
        }))

        # Varsa süresi dolmamış aktif duyuruyu yeni bağlanan tahtaya da ilet
        if manager.active_announcement:
            ann_age = time.time() - manager.active_announcement.get("timestamp", 0)
            ann_dur = manager.active_announcement.get("duration_sec", 120)
            if ann_age < ann_dur:
                replay_payload = dict(manager.active_announcement)
                replay_payload["duration_sec"] = max(10, int(ann_dur - ann_age))
                await websocket.send_text(json.dumps(replay_payload))

        while True:
            # Tahtadan gelen kalp atışı (heartbeat) ve durum bildirimleri
            data_text = await websocket.receive_text()
            if len(data_text.encode("utf-8")) > 1_500_000:
                logger.warning(f"🚫 Aşırı büyük WebSocket mesajı yoksayıldı: [{board_id}]")
                continue
            try:
                msg = json.loads(data_text)
                action = msg.get("action")
                manager.board_last_seen[board_id] = time.time()

                if action == "status_update":
                    manager.board_status[board_id] = msg.get("status", "locked")
                    if "detail" in msg:
                        manager.board_update_msg[board_id] = str(msg.get("detail", ""))
                    if msg.get("version"):
                        manager.board_versions[board_id] = str(msg["version"])
                elif action == "update_name":
                    new_name = msg.get("name", "").strip()
                    if new_name:
                        manager.update_name(board_id, new_name)
                        await websocket.send_text(json.dumps({
                            "action": "name_updated",
                            "name": new_name
                        }))
                elif action == "screenshot_response":
                    req_id = msg.get("request_id")
                    if req_id and req_id in manager.pending_screenshots:
                        future = manager.pending_screenshots.pop(req_id, None)
                        if future and not future.done():
                            future.set_result(msg)
                elif action == "pardus_update_status":
                    raw_pkgs = msg.get("packages")
                    pkgs_list = [str(p)[:180] for p in raw_pkgs[:50]] if isinstance(raw_pkgs, list) else []
                    raw_count = msg.get("count")
                    raw_pct = msg.get("progress_pct")
                    raw_elapsed = msg.get("elapsed_sec")
                    prev_info = manager.board_pardus_info.get(board_id, {})
                    new_state = str(msg.get("state", "idle"))[:40]
                    is_live_tick = new_state in ("checking", "upgrading")
                    manager.board_pardus_info[board_id] = {
                        "state": new_state,
                        "mode": str(msg.get("mode", prev_info.get("mode", "")))[:20],
                        "count": int(raw_count) if isinstance(raw_count, int) else (prev_info.get("count", 0) if is_live_tick else len(pkgs_list)),
                        "packages": prev_info.get("packages", []) if (is_live_tick and not pkgs_list) else pkgs_list,
                        "reboot_required": bool(msg.get("reboot_required", prev_info.get("reboot_required", False))),
                        "progress_pct": max(0, min(100, int(raw_pct))) if isinstance(raw_pct, (int, float)) else (100 if new_state == "done" else prev_info.get("progress_pct", 0)),
                        "progress_msg": str(msg.get("progress_msg", ""))[:160],
                        "elapsed_sec": max(0, int(raw_elapsed)) if isinstance(raw_elapsed, (int, float)) else 0,
                        "output": str(msg.get("output", prev_info.get("output", "") if is_live_tick else ""))[:4000],
                        "ok": msg.get("ok"),
                        "updated_at": int(time.time()),
                    }
                elif action == "remote_exec_result":
                    req_id = msg.get("request_id")
                    if req_id and req_id in manager.pending_execs:
                        future = manager.pending_execs.pop(req_id, None)
                        if future and not future.done():
                            future.set_result(msg)
                elif action == "ping":
                    await websocket.send_text(json.dumps({"action": "pong", "time": time.time()}))
            except json.JSONDecodeError:
                pass

    except WebSocketDisconnect:
        manager.disconnect(board_id, websocket)
    except Exception as e:
        logger.error(f"WebSocket istisnası [{board_id}]: {e}")
        manager.disconnect(board_id, websocket)

# -------------------------------------------------------------
# 📱 Mobil REST API Uç Noktaları (Öğretmen ve Müdür Telefonu)
# -------------------------------------------------------------
@app.get("/api/boards")
async def list_boards(request: Request, online_only: bool = True):
    """Sadece çevrimiçi olan veya tüm akıllı tahtaları listeler (Yetkili Öğretmen / İdare gerektirir)"""
    require_board_read_auth(request)
    return {
        "success": True,
        "boards": manager.get_online_boards(online_only=online_only)
    }

@app.post("/api/boards/cleanup")
async def cleanup_boards(request: Request, req: Optional[BulkActionRequest] = Body(default=None)):
    """Çevrimdışı kalan eski/hayalet tahta kayıtlarını temizler (Yalnızca İdare yetkisi)"""
    require_admin_auth(request, req.admin_pin if req else "")
    count = manager.cleanup_offline()
    return {
        "success": True,
        "message": f"{count} adet çevrimdışı tahta kaydı temizlendi."
    }

@app.post("/api/teacher/verify")
async def verify_teacher_pin(req: TeacherVerifyRequest, request: Request):
    """Öğretmen PIN doğrulaması (Tahta listesi & TOTP sekmesi erişim kontrolü için)"""
    require_teacher_auth(request, req.pin)
    return {
        "success": True,
        "token": create_teacher_session_token(ttl_seconds=86400 * 7),
        "totp_secret": get_totp_secret(),
        "expires_in": 86400 * 7,
        "message": "Öğretmen doğrulandı."
    }

@app.post("/api/unlock")
async def unlock_board(req: UnlockRequest, request: Request):
    """Öğretmen telefonundan kilidi açma isteği"""
    require_teacher_auth(request, req.pin)

    # 2. Tahtayı bul (cihaz ID'si veya sınıf adıyla)
    target_id = manager.find_board(req.board_id)
    if not target_id or not manager.is_connected(target_id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"'{req.board_id}' isimli tahta şu anda çevrimdışı! (İnterneti veya kilit programı kapalı olabilir)"
        )

    # 2.1 İmzalı QR doğrulaması ve isteğe bağlı yalnızca-QR politikası
    qr_tok = (req.qr_token or "").strip()
    if qr_tok:
        if not verify_qr_token(target_id, qr_tok):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="QR kod geçersiz veya süresi dolmuş! Lütfen tahtadaki güncel QR kodu tekrar okutun."
            )
    elif manager.is_qr_required_for_unlock():
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Bu okulda kilit açmak için tahtadaki güncel QR kodu okutmanız gereklidir!"
        )

    # 3. Tahtaya WebSocket üzerinden kilit açma emri gönder
    board_name = manager.board_names.get(target_id, target_id)
    sent = await manager.send_to_board(target_id, {
        "action": "unlock",
        "by": "teacher",
        "timestamp": time.time()
    })

    if sent:
        manager.board_status[target_id] = "unlocked"
        audit_logger.record("board_unlock", get_client_ip(request), f"board={target_id} ({board_name})")
        return {
            "success": True,
            "teacher_token": create_teacher_session_token(ttl_seconds=86400 * 7),
            "totp_secret": get_totp_secret(),
            "message": f"{board_name} tahtasının kilidi başarıyla açıldı! 🔓"
        }
    else:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Tahtaya kilit açma sinyali iletilemedi."
        )

@app.post("/api/lock")
async def lock_board(req: LockRequest, request: Request):
    """Öğretmen telefonundan dersi bitirip tahtayı kilitleme isteği"""
    require_teacher_auth(request, req.pin)

    target_id = manager.find_board(req.board_id)
    if not target_id or not manager.is_connected(target_id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"'{req.board_id}' tahtası çevrimdışı."
        )

    board_name = manager.board_names.get(target_id, target_id)
    sent = await manager.send_to_board(target_id, {
        "action": "lock",
        "by": "teacher",
        "timestamp": time.time()
    })

    if sent:
        manager.board_status[target_id] = "locked"
        audit_logger.record("board_lock", get_client_ip(request), f"board={target_id} ({board_name})")
        return {
            "success": True,
            "teacher_token": create_teacher_session_token(ttl_seconds=86400 * 7),
            "totp_secret": get_totp_secret(),
            "message": f"{board_name} tahtası kilitlendi! 🔒"
        }
    else:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Kilit komutu iletilemedi."
        )

@app.post("/api/poweroff")
async def poweroff_board(req: PoweroffRequest, request: Request):
    """Öğretmen veya İdare tarafından tahtayı tamamen kapatma (shutdown) emri"""
    require_poweroff_auth(request, req.pin)

    target_id = manager.find_board(req.board_id)
    if not target_id or not manager.is_connected(target_id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"'{req.board_id}' tahtası çevrimdışı."
        )

    board_name = manager.board_names.get(target_id, target_id)
    sent = await manager.send_to_board(target_id, {
        "action": "poweroff",
        "by": "remote_user",
        "timestamp": time.time()
    })

    if sent:
        return {
            "success": True,
            "message": f"'{board_name}' tahtasına kapatma emri iletildi. Tahta kapanıyor... 🔌"
        }
    else:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Kapatma sinyali iletilemedi."
        )

@app.post("/api/broadcast")
async def broadcast_announcement(req: BroadcastRequest, request: Request):
    """Müdür / İdare tarafından mavi ışıklı kayan bant duyurusu ve web bağlantısı gönderme"""
    require_admin_auth(request, req.admin_pin)

    if not req.message.strip():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Duyuru metni boş olamaz!"
        )

    normalized_url = ""
    raw_url = (req.link_url or "").strip()
    if raw_url:
        parsed = urlparse(raw_url)
        if "://" in raw_url or parsed.scheme:
            if parsed.scheme.lower() not in ("http", "https"):
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Geçersiz bağlantı adresi! Yalnızca http:// veya https:// desteklenir."
                )
            normalized_url = raw_url
        else:
            normalized_url = f"https://{raw_url}"

    payload = {
        "action": "banner_message",
        "message": req.message.strip(),
        "link_url": normalized_url,
        "link_label": (req.link_label or "").strip(),
        "duration_sec": req.duration_sec,
        "timestamp": time.time()
    }

    if req.target == "all":
        manager.active_announcement = payload
        count = await manager.broadcast_all(payload)
        return {
            "success": True,
            "message": f"Duyuru açık olan {count} tahtaya başarıyla iletildi! 📢"
        }
    else:
        target_id = manager.find_board(req.target)
        if not target_id or not manager.is_connected(target_id):
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"'{req.target}' tahtası şu anda çevrimdışı."
            )
        sent = await manager.send_to_board(target_id, payload)
        if sent:
            board_name = manager.board_names.get(target_id, target_id)
            return {
                "success": True,
                "message": f"Duyuru '{board_name}' tahtasına başarıyla iletildi!"
            }
        else:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Duyuru tahtaya iletilemedi."
            )

@app.post("/api/broadcast/clear")
async def clear_broadcast_announcement(req: BroadcastClearRequest, request: Request):
    """Müdür / İdare tarafından tahtalardaki aktif duyuruları temizleme"""
    require_admin_auth(request, req.admin_pin)

    payload = {
        "action": "clear_announcement",
        "timestamp": time.time()
    }
    manager.active_announcement = None

    if req.target == "all":
        count = await manager.broadcast_all(payload)
        return {
            "success": True,
            "message": f"Aktif duyurular açık olan {count} tahtadan temizlendi! 🧹"
        }
    else:
        target_id = manager.find_board(req.target)
        if not target_id or not manager.is_connected(target_id):
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"'{req.target}' tahtası şu anda çevrimdışı."
            )
        sent = await manager.send_to_board(target_id, payload)
        if sent:
            board_name = manager.board_names.get(target_id, target_id)
            return {
                "success": True,
                "message": f"Aktif duyuru '{board_name}' tahtasından temizlendi! 🧹"
            }
        else:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Temizleme komutu iletilemedi."
            )

@app.get("/api/settings/school")
async def get_school_settings():
    """Tüm tahtalarda görüntülenen okul/kurum adını ve yalnızca-QR politikasını döndürür"""
    return {
        "success": True,
        "school_name": manager.school_name,
        "require_qr_for_unlock": manager.is_qr_required_for_unlock(),
    }


@app.post("/api/settings/qr-policy")
async def update_qr_policy(req: QrPolicyRequest, request: Request):
    """İdare panelinden öğretmenler için 'Yalnızca QR Kod ile Kilit Açma' politikasını canlı değiştirir."""
    require_admin_auth(request, req.admin_pin)
    manager.save_qr_policy(req.require_qr_for_unlock)
    enabled = manager.is_qr_required_for_unlock()
    audit_logger.record("qr_policy_updated", get_client_ip(request), f"require_qr_for_unlock={enabled}")
    msg = (
        "Yalnızca QR Kod ile kilit açma AÇILDI! 📷 (Öğretmenler sadece QR okutarak açıp kendi tahtasını kilitleyebilir)"
        if enabled
        else "Yalnızca QR Kod zorunluluğu KAPATILDI! 🔓 (Öğretmenler listeden sınıf seçip de açabilir)"
    )
    return {
        "success": True,
        "require_qr_for_unlock": enabled,
        "message": msg,
    }

@app.post("/api/settings/school")
async def update_school_settings(req: SchoolSettingsRequest, request: Request):
    """Müdür tarafından kurum adını değiştirir ve tüm bağlı tahtalara anında yayınlar"""
    require_admin_auth(request, req.admin_pin)

    name = req.school_name.strip()
    if not name:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Okul / Kurum adı boş olamaz!"
        )

    manager.save_school_name(name)
    count = await manager.broadcast_all({
        "action": "update_school_name",
        "school_name": name,
        "timestamp": time.time()
    })

    return {
        "success": True,
        "school_name": name,
        "message": f"Okul adı '{name}' olarak güncellendi ve {count} bağlı tahtaya anında iletildi! 🏫"
    }


@app.post("/api/admin/verify")
async def verify_admin_login(req: AdminVerifyRequest, request: Request):
    """Mobil İdare Paneli giriş şifresini doğrular ve geçici imzalı oturum bileti verir"""
    ip = get_client_ip(request)
    _raise_if_blocked(ip, "admin")
    if not manager.check_admin_pin(req.admin_pin):
        lock_sec = rate_limiter.record_failure(ip, "admin")
        if lock_sec:
            audit_logger.record("rate_limit_blocked", ip, "scope=admin_login", level="WARNING")
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Çok fazla hatalı İdare PIN denemesi! 5 dakika geçici engel uygulandı.",
                headers={"Retry-After": str(lock_sec)},
            )
        audit_logger.record("auth_admin_fail", ip, "Hatalı İdare giriş denemesi", level="WARNING")
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Hatalı Müdür/İdare Giriş Kodu!"
        )
    rate_limiter.record_success(ip, "admin")
    audit_logger.record("auth_admin_success", ip, "İdare girişi başarılı")
    return {
        "success": True,
        "token": create_admin_session_token(ttl_seconds=1800),
        "expires_in": 1800,
        "message": "İdare girişi doğrulandı."
    }


@app.post("/api/admin/logout")
async def logout_admin_session(request: Request):
    """Mevcut idare ve varsa uçbirim oturum biletlerini sunucuda iptal eder"""
    token = extract_admin_token(request)
    if token:
        revoke_admin_session_token(token)
    exec_tok = extract_exec_token(request)
    if exec_tok:
        revoke_exec_session_token(exec_tok)
    return {
        "success": True,
        "message": "İdare oturumu güvenli şekilde sonlandırıldı."
    }


@app.get("/api/admin/audit-logs")
async def get_admin_audit_logs(request: Request, limit: int = 50):
    """Son güvenlik denetim olaylarını döndürür (Yalnızca İdare yetkisi)."""
    require_admin_auth(request)
    return {
        "success": True,
        "logs": audit_logger.recent(limit=limit),
    }


@app.post("/api/settings/pins")
async def update_security_pins(req: PinUpdateRequest, request: Request):
    """İdare panelinden Öğretmen PIN ve/veya İdare PIN kodlarını günceller"""
    require_admin_auth(request, req.current_admin_pin)

    new_teacher = (req.new_teacher_pin or "").strip()
    new_admin = (req.new_admin_pin or "").strip()

    if not new_teacher and not new_admin:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="En az bir yeni PIN kodu giriniz!"
        )

    if new_teacher and not re.fullmatch(r"\d{4,8}", new_teacher):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Öğretmen PIN kodu 4 ile 8 hane arasında sadece rakamlardan oluşmalıdır!"
        )
    if new_admin and not re.fullmatch(r"[\x21-\x7e]{4,32}", new_admin):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="İdare şifresi 4 ile 32 karakter arasında olmalı ve boşluk içermemelidir!"
        )

    teacher_updated = False
    admin_updated = False
    boards_synced = 0

    if new_teacher:
        config.TEACHER_PIN = new_teacher
        manager.teacher_pin_hash = hash_secret(new_teacher)
        manager.teacher_pin_custom = True
        teacher_updated = True
        boards_synced = await manager.broadcast_all({
            "action": "update_teacher_pin",
            "teacher_pin": new_teacher,
            "timestamp": time.time(),
        })

    if new_admin:
        config.ADMIN_PIN = new_admin
        manager.admin_pin_hash = hash_secret(new_admin)
        manager.admin_pin_custom = True
        admin_updated = True

    manager.save_settings()
    audit_logger.record(
        "pins_updated",
        get_client_ip(request),
        f"teacher_updated={teacher_updated}, admin_updated={admin_updated}",
    )

    msg_parts = []
    if teacher_updated:
        msg_parts.append(f"Öğretmen PIN güncellendi ({boards_synced} tahtaya senkronize edildi)")
    if admin_updated:
        msg_parts.append("İdare PIN güncellendi")

    return {
        "success": True,
        "teacher_pin_updated": teacher_updated,
        "admin_pin_updated": admin_updated,
        "boards_synced": boards_synced,
        "token": create_admin_session_token(ttl_seconds=1800),
        "message": " ve ".join(msg_parts) + "! 🔐"
    }

# -------------------------------------------------------------
# 📸 Uzaktan Canlı Ekran Görüntüsü & Önizleme Duvarı API'leri
# -------------------------------------------------------------
async def _fetch_board_frame(
    target_id: str,
    width: int,
    quality: int,
    last_hash: str = "",
    timeout: float = 7.0,
) -> dict:
    """Tek bir tahtadan WebSocket üzerinden akıllı ekran görüntüsü (Smart Diff destekli) ister."""
    request_id = str(uuid.uuid4())[:8]
    loop = asyncio.get_running_loop()
    future = loop.create_future()
    manager.pending_screenshots[request_id] = future

    try:
        sent = await manager.send_to_board(target_id, {
            "action": "take_screenshot",
            "request_id": request_id,
            "width": width,
            "quality": quality,
            "last_hash": last_hash,
            "timestamp": time.time(),
        })
        if not sent:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Tahtaya ekran görüntüsü alma emri iletilemedi."
            )

        try:
            return await asyncio.wait_for(future, timeout=timeout)
        except asyncio.TimeoutError:
            raise HTTPException(
                status_code=status.HTTP_504_GATEWAY_TIMEOUT,
                detail="Tahtadan ekran görüntüsü zamanında alınamadı (zaman aşımı)."
            )
    finally:
        manager.pending_screenshots.pop(request_id, None)


@app.post("/api/board/screenshot")
async def get_board_screenshot(req: ScreenshotRequest, request: Request):
    """Müdür / İdare panelinden tahtanın canlı ekran görüntüsünü (Smart Diff destekli) çeker"""
    require_admin_auth(request, req.admin_pin)

    target_id = manager.find_board(req.board_id)
    if not target_id or not manager.is_connected(target_id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"'{req.board_id}' tahtası şu anda çevrimdışı! (Kilit uygulaması veya internet kapalı olabilir)"
        )

    width = max(240, min(1280, req.width))
    quality = max(25, min(85, req.quality))
    result = await _fetch_board_frame(
        target_id,
        width=width,
        quality=quality,
        last_hash=(req.last_hash or "").strip(),
        timeout=7.0,
    )
    return {
        "success": True,
        "board_id": req.board_id,
        "name": manager.board_names.get(target_id, req.board_id),
        "image": result.get("image", ""),
        "unchanged": bool(result.get("unchanged", False)),
        "frame_hash": str(result.get("frame_hash", "")),
        "timestamp": result.get("timestamp", time.time()),
    }


@app.post("/api/boards/thumbnails")
async def get_boards_thumbnails(req: ThumbnailsRequest, request: Request):
    """Müdür Önizleme Duvarı için bağlı tüm tahtalardan hafif küçük kareleri toplu ve Smart Diff ile ister"""
    require_admin_auth(request, req.admin_pin)

    width = max(160, min(480, req.width))
    quality = max(20, min(65, req.quality))
    connected_ids = list(manager.active_connections.keys())

    async def _grab_one(b_id: str):
        try:
            res = await _fetch_board_frame(
                b_id,
                width=width,
                quality=quality,
                last_hash=str(req.hashes.get(b_id, "") or "").strip(),
                timeout=4.0,
            )
            return b_id, {
                "unchanged": bool(res.get("unchanged", False)),
                "image": res.get("image", ""),
                "frame_hash": str(res.get("frame_hash", "")),
                "timestamp": res.get("timestamp", time.time()),
            }
        except Exception:
            return b_id, None

    results = await asyncio.gather(*[_grab_one(b_id) for b_id in connected_ids])
    thumbnails = {b_id: data for b_id, data in results if data is not None}
    return {
        "success": True,
        "thumbnails": thumbnails,
        "count": len(thumbnails),
    }

# -------------------------------------------------------------
# ⚡ Toplu Yönetim API'leri (Tüm Tahtaları Kilitle / Aç / Kapat)
# -------------------------------------------------------------
@app.post("/api/bulk/lock")
async def bulk_lock_boards(req: BulkActionRequest, request: Request):
    """Müdür panelinden açık olan tüm tahtaları tek tıkla kilitler"""
    require_admin_auth(request, req.admin_pin)

    count = await manager.broadcast_all({
        "action": "lock",
        "by": "admin",
        "timestamp": time.time()
    })
    for b_id in manager.active_connections:
        manager.board_status[b_id] = "locked"

    return {
        "success": True,
        "count": count,
        "message": f"Bağlı olan {count} adet akıllı tahta başarıyla kilitlendi! 🔒"
    }

@app.post("/api/bulk/unlock")
async def bulk_unlock_boards(req: BulkActionRequest, request: Request):
    """Müdür panelinden tüm tahtaların kilidini topluca açar"""
    require_admin_auth(request, req.admin_pin)

    count = await manager.broadcast_all({
        "action": "unlock",
        "by": "admin",
        "timestamp": time.time()
    })
    for b_id in manager.active_connections:
        manager.board_status[b_id] = "unlocked"

    return {
        "success": True,
        "count": count,
        "message": f"Bağlı olan {count} adet akıllı tahtanın kilidi başarıyla açıldı! 🔓"
    }

@app.post("/api/bulk/poweroff")
async def bulk_poweroff_boards(req: BulkActionRequest, request: Request):
    """Müdür panelinden açık olan tüm tahtaları tamamen kapatır (shutdown)"""
    require_admin_auth(request, req.admin_pin)

    count = await manager.broadcast_all({
        "action": "poweroff",
        "by": "admin",
        "timestamp": time.time()
    })

    return {
        "success": True,
        "count": count,
        "message": f"Bağlı olan {count} adet tahtaya kapatma (güç kesme) emri gönderildi! 🔌"
    }

@app.post("/api/bulk/update")
async def bulk_update_boards(req: BulkActionRequest, request: Request):
    """Müdür panelinden açık olan tüm tahtalara tek tıkla uzaktan güncelleme komutu gönderir"""
    require_admin_auth(request, req.admin_pin)

    count = await manager.broadcast_all({
        "action": "update_client",
        "by": "admin",
        "timestamp": time.time()
    })
    for b_id in manager.active_connections:
        manager.board_status[b_id] = "updating"
        manager.board_update_msg[b_id] = "Güncelleme başlatıldı..."

    return {
        "success": True,
        "count": count,
        "message": f"Bağlı olan {count} adet tahtaya uzaktan güncelleme emri gönderildi! 🔄"
    }

@app.post("/api/board/update")
async def update_single_board(req: BoardUpdateRequest, request: Request):
    """Müdür panelinden seçili tek bir tahtaya uzaktan güncelleme komutu gönderir"""
    require_admin_auth(request, req.admin_pin)

    target_id = manager.find_board(req.board_id)
    if not target_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"'{req.board_id}' tahtası şu anda çevrimdışı."
        )

    sent = await manager.send_to_board(target_id, {
        "action": "update_client",
        "by": "admin",
        "timestamp": time.time()
    })
    if not sent:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Tahtaya güncelleme komutu iletilemedi."
        )

    manager.board_status[target_id] = "updating"
    manager.board_update_msg[target_id] = "Güncelleme başlatıldı..."

    return {
        "success": True,
        "board_id": target_id,
        "message": f"'{manager.board_names.get(target_id, target_id)}' tahtasına uzaktan güncelleme komutu gönderildi! 🔄"
    }


@app.post("/api/board/lock")
async def admin_lock_single_board(req: BoardUpdateRequest, request: Request):
    """İdare panelinden seçili tek bir tahtayı kilitler."""
    require_admin_auth(request, req.admin_pin)
    target_id = manager.find_board(req.board_id)
    if not target_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"'{req.board_id}' tahtası şu anda çevrimdışı.")
    sent = await manager.send_to_board(target_id, {"action": "lock", "by": "admin", "timestamp": time.time()})
    if not sent:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Tahtaya kilitleme komutu iletilemedi.")
    board_name = manager.board_names.get(target_id, target_id)
    manager.board_status[target_id] = "locked"
    audit_logger.record("board_lock", get_client_ip(request), f"admin board={target_id} ({board_name})")
    return {"success": True, "board_id": target_id, "message": f"'{board_name}' tahtası kilitlendi! 🔒"}


@app.post("/api/board/unlock")
async def admin_unlock_single_board(req: BoardUpdateRequest, request: Request):
    """İdare panelinden seçili tek bir tahtanın kilidini açar (REQUIRE_QR_FOR_UNLOCK'tan etkilenmez)."""
    require_admin_auth(request, req.admin_pin)
    target_id = manager.find_board(req.board_id)
    if not target_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"'{req.board_id}' tahtası şu anda çevrimdışı.")
    sent = await manager.send_to_board(target_id, {"action": "unlock", "by": "admin", "timestamp": time.time()})
    if not sent:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Tahtaya kilit açma komutu iletilemedi.")
    board_name = manager.board_names.get(target_id, target_id)
    manager.board_status[target_id] = "unlocked"
    audit_logger.record("board_unlock", get_client_ip(request), f"admin board={target_id} ({board_name})")
    return {"success": True, "board_id": target_id, "message": f"'{board_name}' tahtasının kilidi açıldı! 🔓"}


@app.post("/api/board/poweroff")
async def admin_poweroff_single_board(req: BoardUpdateRequest, request: Request):
    """İdare panelinden seçili tek bir tahtayı kapatır (shutdown)."""
    require_admin_auth(request, req.admin_pin)
    target_id = manager.find_board(req.board_id)
    if not target_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"'{req.board_id}' tahtası şu anda çevrimdışı.")
    sent = await manager.send_to_board(target_id, {"action": "poweroff", "by": "admin", "timestamp": time.time()})
    if not sent:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Tahtaya kapatma komutu iletilemedi.")
    board_name = manager.board_names.get(target_id, target_id)
    audit_logger.record("board_poweroff", get_client_ip(request), f"admin board={target_id} ({board_name})")
    return {"success": True, "board_id": target_id, "message": f"'{board_name}' tahtasına kapatma emri gönderildi! ⏻"}


# -------------------------------------------------------------
# 🐧 Pardus Sistem Güncelleme, Güvenli Program Kurucu & 2FA Uçbirim
# -------------------------------------------------------------
@app.post("/api/board/pardus-updates/check")
async def check_single_board_pardus_updates(req: BoardUpdateRequest, request: Request):
    """Seçili tek bir tahtada Pardus APT güncelleme kontrolü başlatır."""
    require_admin_auth(request, req.admin_pin)
    target_id = manager.find_board(req.board_id)
    if not target_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"'{req.board_id}' tahtası şu anda çevrimdışı.")

    sent = await manager.send_to_board(target_id, {"action": "pardus_check_updates", "timestamp": time.time()})
    if not sent:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Tahtaya kontrol komutu iletilemedi.")

    prev = manager.board_pardus_info.get(target_id, {})
    manager.board_pardus_info[target_id] = {**prev, "state": "checking", "mode": "check", "updated_at": int(time.time())}
    return {
        "success": True,
        "board_id": target_id,
        "message": f"'{manager.board_names.get(target_id, target_id)}' tahtasında Pardus güncelleme kontrolü başlatıldı 📦"
    }


@app.post("/api/bulk/pardus-updates/check")
async def check_bulk_pardus_updates(request: Request, req: Optional[BulkActionRequest] = Body(default=None)):
    """Bağlı tüm tahtalarda Pardus APT güncelleme kontrolü başlatır."""
    require_admin_auth(request, req.admin_pin if req else None)
    count = await manager.broadcast_all({"action": "pardus_check_updates", "timestamp": time.time()})
    now_ts = int(time.time())
    for b_id in list(manager.active_connections.keys()):
        prev = manager.board_pardus_info.get(b_id, {})
        manager.board_pardus_info[b_id] = {**prev, "state": "checking", "mode": "check", "updated_at": now_ts}
    return {
        "success": True,
        "count": count,
        "message": f"Bağlı {count} tahtada Pardus güncelleme kontrolü başlatıldı 📦"
    }


@app.post("/api/board/pardus-updates/upgrade")
async def upgrade_single_board_pardus(req: BoardUpdateRequest, request: Request):
    """Seçili tek bir tahtada Pardus sistem güncellemelerini arka planda uygular."""
    require_admin_auth(request, req.admin_pin)
    target_id = manager.find_board(req.board_id)
    if not target_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"'{req.board_id}' tahtası şu anda çevrimdışı.")

    sent = await manager.send_to_board(target_id, {"action": "pardus_run_upgrade", "timestamp": time.time()})
    if not sent:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Tahtaya güncelleme komutu iletilemedi.")

    prev = manager.board_pardus_info.get(target_id, {})
    manager.board_pardus_info[target_id] = {**prev, "state": "upgrading", "mode": "upgrade", "updated_at": int(time.time())}
    audit_logger.record("pardus_upgrade", get_client_ip(request), f"board={target_id}")
    return {
        "success": True,
        "board_id": target_id,
        "message": f"'{manager.board_names.get(target_id, target_id)}' tahtasında Pardus güncellemeleri başlatıldı ⬆️"
    }


@app.post("/api/bulk/pardus-updates/upgrade")
async def upgrade_bulk_pardus(request: Request, req: Optional[BulkActionRequest] = Body(default=None)):
    """Bağlı tüm tahtalarda Pardus sistem güncellemelerini başlatır."""
    require_admin_auth(request, req.admin_pin if req else None)
    count = await manager.broadcast_all({"action": "pardus_run_upgrade", "timestamp": time.time()})
    now_ts = int(time.time())
    for b_id in list(manager.active_connections.keys()):
        prev = manager.board_pardus_info.get(b_id, {})
        manager.board_pardus_info[b_id] = {**prev, "state": "upgrading", "mode": "upgrade", "updated_at": now_ts}
    audit_logger.record("pardus_upgrade_bulk", get_client_ip(request), f"count={count}")
    return {
        "success": True,
        "count": count,
        "message": f"Bağlı {count} tahtada Pardus sistem güncellemesi başlatıldı ⬆️"
    }


@app.get("/api/admin/exec/status")
async def get_remote_exec_status(request: Request):
    """Uzaktan uçbirim ve paket kurucu politikasının durumunu ve hazır komut listesini döner."""
    require_admin_auth(request)
    exec_tok = extract_exec_token(request)
    presets = [
        {"id": k, "label": v["label"], "desc": v["desc"]}
        for k, v in REMOTE_EXEC_PRESETS.items()
    ]
    return {
        "success": True,
        "enabled": bool(getattr(config, "ENABLE_REMOTE_EXEC", False)),
        "pin_configured": bool(getattr(config, "REMOTE_EXEC_PIN", "").strip()),
        "ttl_seconds": int(getattr(config, "EXEC_TOKEN_TTL_SECONDS", 300)),
        "unlocked": bool(exec_tok and verify_exec_session_token(exec_tok)),
        "presets": presets,
    }


@app.post("/api/admin/exec/unlock")
async def unlock_remote_exec(req: ExecUnlockRequest, request: Request):
    """REMOTE_EXEC_PIN + anlık 4 haneli TOTP doğrulayarak 5 dakikalık X-Exec-Token verir."""
    require_admin_auth(request)
    if not getattr(config, "ENABLE_REMOTE_EXEC", False):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Uzaktan Uçbirim & Program Kurucu kapalı (ENABLE_REMOTE_EXEC=false)."
        )
    expected_pin = getattr(config, "REMOTE_EXEC_PIN", "").strip()
    if not expected_pin:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Sunucuda REMOTE_EXEC_PIN ortam değişkeni tanımlı değil."
        )

    ip = get_client_ip(request)
    _raise_if_blocked(ip, "exec_unlock")

    entered_pin = (req.exec_pin or "").strip()
    entered_totp = (req.totp or "").strip()
    pin_ok = bool(entered_pin) and hmac.compare_digest(entered_pin, expected_pin)
    totp_ok = verify_totp_code(entered_totp, get_totp_secret())

    if not (pin_ok and totp_ok):
        lock_sec = rate_limiter.record_failure(ip, "exec_unlock")
        audit_logger.record("exec_unlock_fail", ip, "Hatalı Uçbirim şifresi veya TOTP kodu", level="WARNING")
        if lock_sec:
            audit_logger.record("rate_limit_blocked", ip, "scope=exec_unlock", level="WARNING")
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Çok fazla hatalı uçbirim doğrulama denemesi! 5 dakika bekleyiniz.",
                headers={"Retry-After": str(lock_sec)},
            )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Hatalı Uçbirim Şifresi veya 4 haneli TOTP kodu!"
        )

    rate_limiter.record_success(ip, "exec_unlock")
    tok, ttl = create_exec_session_token()
    audit_logger.record("exec_unlock_success", ip, f"5 dk uçbirim yetkisi açıldı (ttl={ttl}s)")
    return {
        "success": True,
        "exec_token": tok,
        "expires_in": ttl,
        "message": f"Uçbirim & Program Kurucu {ttl // 60} dakika süreyle açıldı! 🔓"
    }


@app.post("/api/board/pardus-packages")
async def manage_single_board_packages(req: PardusPackageRequest, request: Request):
    """Seçili tek bir tahtaya doğrulanmış APT paketlerini kurar veya kaldırır (2FA X-Exec-Token zorunlu)."""
    require_admin_auth(request)
    require_exec_auth(request)

    op = (req.operation or "").strip().lower()
    if op not in ("install", "remove"):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Geçersiz paket işlemi (install/remove).")

    pkgs = validate_package_list(req.packages)
    target_id = manager.find_board(req.board_id)
    if not target_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"'{req.board_id}' tahtası şu anda çevrimdışı.")

    sent = await manager.send_to_board(target_id, {
        "action": "pardus_manage_packages",
        "operation": op,
        "packages": pkgs,
        "timestamp": time.time(),
    })
    if not sent:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Tahtaya paket komutu iletilemedi.")

    prev = manager.board_pardus_info.get(target_id, {})
    manager.board_pardus_info[target_id] = {**prev, "state": "upgrading", "mode": op, "updated_at": int(time.time())}
    audit_logger.record("pardus_packages", get_client_ip(request), f"board={target_id} op={op} pkgs={','.join(pkgs)}")
    return {
        "success": True,
        "board_id": target_id,
        "operation": op,
        "packages": pkgs,
        "message": f"'{manager.board_names.get(target_id, target_id)}' tahtasında '{' '.join(pkgs)}' ({op}) başlatıldı 📦"
    }


@app.post("/api/bulk/pardus-packages")
async def manage_bulk_packages(req: BulkPardusPackageRequest, request: Request):
    """Bağlı tüm tahtalara doğrulanmış APT paketlerini kurar veya kaldırır (2FA X-Exec-Token zorunlu)."""
    require_admin_auth(request)
    require_exec_auth(request)

    op = (req.operation or "").strip().lower()
    if op not in ("install", "remove"):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Geçersiz paket işlemi (install/remove).")

    pkgs = validate_package_list(req.packages)
    count = await manager.broadcast_all({
        "action": "pardus_manage_packages",
        "operation": op,
        "packages": pkgs,
        "timestamp": time.time(),
    })
    now_ts = int(time.time())
    for b_id in list(manager.active_connections.keys()):
        prev = manager.board_pardus_info.get(b_id, {})
        manager.board_pardus_info[b_id] = {**prev, "state": "upgrading", "mode": op, "updated_at": now_ts}
    audit_logger.record("pardus_packages_bulk", get_client_ip(request), f"count={count} op={op} pkgs={','.join(pkgs)}")
    return {
        "success": True,
        "count": count,
        "operation": op,
        "packages": pkgs,
        "message": f"Bağlı {count} tahtada '{' '.join(pkgs)}' ({op}) başlatıldı 📦"
    }


@app.post("/api/board/exec")
async def execute_remote_board_command(req: RemoteExecRequest, request: Request):
    """Seçili tek bir tahtada hazır veya güvenli serbest uçbirim komutu çalıştırır (2FA X-Exec-Token zorunlu)."""
    require_admin_auth(request)
    require_exec_auth(request)

    target_id = manager.find_board(req.board_id)
    if not target_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"'{req.board_id}' tahtası şu anda çevrimdışı.")

    preset = (req.preset or "").strip() or None
    command = (req.command or "").strip() or None

    if preset and command:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Aynı anda hem hazır komut hem serbest komut gönderilemez.")
    if not preset and not command:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Çalıştırılacak bir komut seçiniz veya yazınız.")

    if preset:
        if preset not in REMOTE_EXEC_PRESETS:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Geçersiz hazır komut: {preset}")
    else:
        if len(command) > 256:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Serbest komut en fazla 256 karakter olabilir.")
        if is_dangerous_command(command):
            audit_logger.record("remote_exec_blocked", get_client_ip(request), f"board={target_id} cmd={command[:80]}", level="WARNING")
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Bu komut güvenlik politikası tarafından engellendi!")

    req_id = f"exec_{int(time.time() * 1000)}_{uuid.uuid4().hex[:6]}"
    loop = asyncio.get_running_loop()
    future = loop.create_future()
    manager.pending_execs[req_id] = future

    sent = await manager.send_to_board(target_id, {
        "action": "remote_exec",
        "request_id": req_id,
        "preset": preset,
        "command": command,
        "timestamp": time.time(),
    })
    if not sent:
        manager.pending_execs.pop(req_id, None)
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Tahtaya komut iletilemedi.")

    desc = f"preset={preset}" if preset else f"cmd={command[:100]}"
    audit_logger.record("remote_exec", get_client_ip(request), f"board={target_id} {desc}")

    try:
        res_msg = await asyncio.wait_for(future, timeout=25.0)
        return {
            "success": True,
            "board_id": target_id,
            "board_name": manager.board_names.get(target_id, target_id),
            "stdout": str(res_msg.get("stdout", "")),
            "stderr": str(res_msg.get("stderr", "")),
            "exit_code": int(res_msg.get("exit_code", 0)),
            "duration_ms": int(res_msg.get("duration_ms", 0)),
        }
    except asyncio.TimeoutError:
        manager.pending_execs.pop(req_id, None)
        raise HTTPException(
            status_code=status.HTTP_504_GATEWAY_TIMEOUT,
            detail="Tahtadan komut yanıtı zaman aşımına uğradı (25 sn)."
        )


@app.get("/api/settings/board-key-status")
async def get_board_key_status(request: Request):
    """Render Environment üzerinde BOARD_API_KEY tanımlı olup olmadığını maskeli olarak döner."""
    require_admin_auth(request)
    bkey = getattr(config, "BOARD_API_KEY", "").strip()
    if bkey:
        masked = f"{bkey[:4]}****{bkey[-2:]}" if len(bkey) >= 6 else "****"
    else:
        masked = ""
    return {
        "success": True,
        "configured": bool(bkey),
        "masked": masked,
    }


@app.post("/api/bulk/provision-key")
async def bulk_provision_board_key(req: ProvisionKeyRequest, request: Request):
    """Bağlı tüm tahtalara gizli BOARD_API_KEY (tahta_anahtar) ve TOTP tohumunu tek tıkla dağıtır."""
    require_admin_auth(request, req.admin_pin)

    server_key = getattr(config, "BOARD_API_KEY", "").strip()
    clean_key = (req.board_key or "").strip() or server_key
    if not re.fullmatch(r"[\x21-\x7e]{8,64}", clean_key):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Tahta anahtarı 8 ile 64 karakter arasında olmalı ve boşluk içermemelidir!"
        )

    totp_sec = get_totp_secret() if req.sync_totp else ""
    count = await manager.broadcast_all({
        "action": "provision_security",
        "board_key": clean_key,
        "totp_secret": totp_sec,
        "timestamp": time.time(),
    })

    if server_key and clean_key == server_key:
        msg = f"{count} bağlı tahtaya mevcut sunucu anahtarı ve TOTP tohumu eşitlendi! ✅"
    else:
        msg = f"{count} bağlı tahtaya gizli anahtar ve TOTP tohumu kaydedildi! Şimdi Render Environment → BOARD_API_KEY alanına bu anahtarı girebilirsiniz."

    return {
        "success": True,
        "count": count,
        "message": msg,
    }


def _resolve_release_files() -> tuple:
    """Sunucu üzerindeki istemci sürüm/kod dosyalarının yollarını bulur (server/releases öncelikli)."""
    rel_ver = os.path.join(RELEASES_DIR, "version.json")
    rel_code = os.path.join(RELEASES_DIR, "kilit_ekrani.py")
    if os.path.isfile(rel_ver) and os.path.isfile(rel_code):
        return rel_ver, rel_code

    root_dir = os.path.dirname(CURRENT_DIR)
    fallback_ver = os.path.join(root_dir, "version.json")
    fallback_code = os.path.join(root_dir, "client-tahta", "kilit_ekrani.py")
    return fallback_ver, fallback_code


@app.get("/api/client/version")
async def get_client_release_info(request: Request):
    """Tahta istemcisi için Render üzerinden SHA-256 ve HMAC imzalı sürüm bilgisini döner."""
    _require_board_key_http(request)
    ver_path, code_path = _resolve_release_files()
    if not os.path.isfile(ver_path) or not os.path.isfile(code_path):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Sunucuda istemci güncelleme paketi bulunamadı."
        )

    try:
        with open(ver_path, "r", encoding="utf-8") as vf:
            ver_data = json.load(vf) or {}
        with open(code_path, "rb") as cf:
            code_bytes = cf.read()
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Sürüm dosyası okunamadı: {e}"
        )

    sha256_hex = hashlib.sha256(code_bytes).hexdigest()
    hmac_key = getattr(config, "BOARD_API_KEY", "").strip() or get_totp_secret()
    ver_str = str(ver_data.get("version", "")).strip()
    hmac_sig = hmac.new(
        hmac_key.encode("utf-8"),
        f"{ver_str}:{sha256_hex}".encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()

    return {
        "success": True,
        "version": ver_str,
        "sha256": sha256_hex,
        "size_bytes": len(code_bytes),
        "hmac_sig": hmac_sig,
        "download_path": "/api/client/download",
    }


@app.get("/api/client/download")
async def download_client_release(request: Request):
    """Tahta istemcisi için doğrulanmış güncel kilit_ekrani.py dosyasını indirir."""
    _require_board_key_http(request)
    _, code_path = _resolve_release_files()
    if not os.path.isfile(code_path):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Güncelleme dosyası bulunamadı."
        )
    return FileResponse(
        code_path,
        filename="kilit_ekrani.py",
        media_type="text/x-python",
    )

# -------------------------------------------------------------
# 📁 Yönetici Panelinden Tahta Masaüstüne Dosya Gönderme API'leri
# -------------------------------------------------------------
@app.post("/api/files/send")
async def send_file_to_boards(
    request: Request,
    admin_pin: Optional[str] = Form(""),
    target: str = Form("all"),
    open_after: bool = Form(False),
    file: UploadFile = File(...),
):
    """Telefondan yüklenen PDF/Office/medya dosyasını hedef tahtaların masaüstüne aktarır."""
    require_admin_auth(request, admin_pin)

    target_id = None
    if target == "all":
        if len(manager.active_connections) == 0:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Şu anda bağlı çevrimiçi akıllı tahta bulunmuyor."
            )
    else:
        target_id = manager.find_board(target)
        if not target_id or not manager.is_connected(target_id):
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"'{target}' tahtası şu anda çevrimdışı."
            )

    safe_name = sanitize_filename(file.filename or "")
    ext = os.path.splitext(safe_name)[1].lower()
    if ext not in ALLOWED_FILE_EXTENSIONS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Desteklenmeyen dosya türü! İzin verilenler: PDF, PPTX, DOCX, XLSX, MP3, MP4 vb."
        )

    manager.cleanup_expired_uploads()

    file_id = secrets.token_urlsafe(24)
    disk_path = os.path.join(UPLOAD_DIR, f"{file_id}_{safe_name}")
    total_bytes = 0

    try:
        first_chunk_checked = False
        with open(disk_path, "wb") as out_f:
            while True:
                chunk = await file.read(65536)
                if not chunk:
                    break
                if not first_chunk_checked:
                    first_chunk_checked = True
                    if not validate_file_magic_bytes(ext, chunk[:64]):
                        out_f.close()
                        if os.path.isfile(disk_path):
                            os.remove(disk_path)
                        raise HTTPException(
                            status_code=status.HTTP_400_BAD_REQUEST,
                            detail="Dosya içeriği uzantısıyla uyuşmuyor! Güvenlik nedeniyle reddedildi."
                        )
                total_bytes += len(chunk)
                if total_bytes > MAX_UPLOAD_BYTES:
                    out_f.close()
                    if os.path.isfile(disk_path):
                        os.remove(disk_path)
                    raise HTTPException(
                        status_code=413,
                        detail="Dosya boyutu en fazla 25 MB olabilir!"
                    )
                out_f.write(chunk)
    except HTTPException:
        raise
    except Exception as e:
        if os.path.isfile(disk_path):
            try:
                os.remove(disk_path)
            except Exception:
                pass
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Dosya sunucuya kaydedilemedi: {e}"
        )
    finally:
        await file.close()

    if total_bytes == 0:
        if os.path.isfile(disk_path):
            os.remove(disk_path)
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Boş dosya gönderilemez!"
        )

    manager.uploaded_files[file_id] = {
        "file_id": file_id,
        "filename": safe_name,
        "path": disk_path,
        "size_bytes": total_bytes,
        "created_at": time.time(),
    }
    manager.cleanup_expired_uploads()

    ws_payload = {
        "action": "receive_file",
        "file_id": file_id,
        "filename": safe_name,
        "size_bytes": total_bytes,
        "download_path": f"/api/files/download/{file_id}",
        "open_after": bool(open_after),
        "timestamp": time.time(),
    }

    if target == "all":
        count = await manager.broadcast_all(ws_payload)
        if count == 0:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Şu anda bağlı çevrimiçi akıllı tahta bulunmuyor."
            )
        msg = f"'{safe_name}' dosyası {count} tahtanın masaüstüne gönderildi! 📁"
    else:
        sent = await manager.send_to_board(target_id, ws_payload)
        if not sent:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Dosya bildirimi tahtaya iletilemedi."
            )
        count = 1
        board_name = manager.board_names.get(target_id, target_id)
        msg = f"'{safe_name}' dosyası '{board_name}' tahtasının masaüstüne gönderildi! 📁"

    return {
        "success": True,
        "file_id": file_id,
        "filename": safe_name,
        "size_bytes": total_bytes,
        "count": count,
        "message": msg,
    }


@app.get("/api/files/download/{file_id}")
async def download_uploaded_file(file_id: str, request: Request):
    """Tahtaların masaüstüne kaydetmek üzere geçici dosyayı indirir (BOARD_API_KEY aktifse doğrular)."""
    _require_board_key_http(request)
    if not re.fullmatch(r"[A-Za-z0-9_-]+", file_id or ""):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Dosya bulunamadı.")

    manager.cleanup_expired_uploads()
    info = manager.uploaded_files.get(file_id)
    if not info or not os.path.isfile(info.get("path", "")):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Dosya bulunamadı veya indirme süresi doldu."
        )

    return FileResponse(
        info["path"],
        filename=info["filename"],
        media_type="application/octet-stream",
    )

# -------------------------------------------------------------
# 📂 Statik Dosyalar & PWA (Manifest & Service Worker)
# -------------------------------------------------------------
STATIC_DIR = os.path.join(CURRENT_DIR, "static")

@app.get("/manifest.json")
async def get_manifest():
    return FileResponse(os.path.join(STATIC_DIR, "manifest.json"), media_type="application/manifest+json")

@app.get("/sw.js")
async def get_service_worker():
    response = FileResponse(os.path.join(STATIC_DIR, "sw.js"), media_type="application/javascript")
    response.headers["Service-Worker-Allowed"] = "/"
    response.headers["Cache-Control"] = "no-cache"
    return response

if os.path.exists(STATIC_DIR):
    app.mount("/", StaticFiles(directory=STATIC_DIR, html=True), name="static")
