FROM python:3.11-slim

WORKDIR /app

# Sistem bağımlılıkları ve Python ayarları
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Uygulama kodlarını ve statik dosyaları kopyala
COPY . .

# Güvenlik: Uygulamayı root olmayan kullanıcı ile çalıştır
RUN adduser --disabled-password --gecos "" appuser \
    && mkdir -p /app/data/uploads \
    && chown -R appuser:appuser /app

USER appuser

EXPOSE 8000

CMD ["sh", "-c", "uvicorn main:app --host 0.0.0.0 --port ${PORT:-8000}"]
