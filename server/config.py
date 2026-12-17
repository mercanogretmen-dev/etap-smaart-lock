import os

# Ortak Öğretmen PIN Kodu (Varsayılan: 1234 - Değiştirilebilir)
TEACHER_PIN = os.getenv("TEACHER_PIN", "1234")

# Müdür / İdare Giriş PIN Kodu (Varsayılan: 9999 - Değiştirilebilir)
ADMIN_PIN = os.getenv("ADMIN_PIN", "9999")

# QR Kod Güvenlik Gizli Anahtarı
SECRET_SALT = os.getenv("SECRET_SALT", "etap-super-secret-salt-2026")

# Dinamik QR Kod geçerlilik süresi (Saniye)
QR_VALIDITY_SECONDS = int(os.getenv("QR_VALIDITY_SECONDS", "45"))

# Merkezi Okul / Kurum Adı (İsteğe bağlı ortam değişkeni sabitlemesi)
SCHOOL_NAME = os.getenv("SCHOOL_NAME", "").strip()

# Akıllı Tahta WebSocket Kimlik Doğrulama Anahtarı (İsteğe bağlı — doluysa tahtalarda aynı değer gerekir)
BOARD_API_KEY = os.getenv("BOARD_API_KEY", "").strip()

# İzin Verilen CORS Kökenleri (Virgülle ayrılmış URL'ler veya '*')
ALLOWED_ORIGINS = os.getenv("ALLOWED_ORIGINS", "*").strip()

# Üretimde Swagger/OpenAPI Dokümantasyonunu Gizle (Geliştirme için 'true' yapılabilir)
ENABLE_API_DOCS = os.getenv("ENABLE_API_DOCS", "false").strip().lower() == "true"

# Güvenilen Reverse Proxy Sayısı (Render için 1: X-Forwarded-For sondan indeks)
TRUSTED_PROXY_COUNT = max(0, int(os.getenv("TRUSTED_PROXY_COUNT", "1")))

# WebSocket Eşzamanlı Bağlantı Sınırları (DoS Koruması)
MAX_WS_CONNECTIONS = int(os.getenv("MAX_WS_CONNECTIONS", "200"))
MAX_WS_PER_IP = int(os.getenv("MAX_WS_PER_IP", "50"))

# Faz 2: RFC 6238 Kriptografik TOTP Gizli Tohumu & QR Zorunluluğu Politikası
TOTP_SECRET = os.getenv("TOTP_SECRET", "").strip()
REQUIRE_QR_FOR_UNLOCK = os.getenv("REQUIRE_QR_FOR_UNLOCK", "false").strip().lower() == "true"

# Faz 4 (v0.12.0): Uzaktan Uçbirim & Program Kurucu 2FA Politikası (Varsayılan Kapalı)
ENABLE_REMOTE_EXEC = os.getenv("ENABLE_REMOTE_EXEC", "false").strip().lower() == "true"
REMOTE_EXEC_PIN = os.getenv("REMOTE_EXEC_PIN", "").strip()
EXEC_TOKEN_TTL_SECONDS = max(60, int(os.getenv("EXEC_TOKEN_TTL_SECONDS", "300")))
