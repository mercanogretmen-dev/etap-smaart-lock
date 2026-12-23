#!/usr/bin/env bash
# ==============================================================================
# TAHTA KİLİT — USB / Tek Tıkla Güvenli .deb Kurulum & Eski Sürüm Yükseltme Betiği
# Geliştirici: MERCAN ROBOTİK
# Kullanım: tahta-kilit_0.12.0_all.deb ile aynı klasöre koyup çalıştırın:
#   bash kur_deb.sh
# ==============================================================================

set -e

# Root yetkisi yoksa otomatik olarak sudo ile yeniden başlat
if [ "$EUID" -ne 0 ]; then
    exec sudo bash "$0" "$@"
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

# Aynı klasördeki .deb dosyasını bul
DEB_FILE=""
if [ -f "$SCRIPT_DIR/tahta-kilit_0.12.0_all.deb" ]; then
    DEB_FILE="$SCRIPT_DIR/tahta-kilit_0.12.0_all.deb"
else
    DEB_FILE="$(ls -1t "$SCRIPT_DIR"/tahta-kilit*.deb 2>/dev/null | head -n 1 || true)"
fi

if [ -z "$DEB_FILE" ] || [ ! -f "$DEB_FILE" ]; then
    echo "❌ HATA: Bu klasörde tahta-kilit .deb paketi bulunamadı!"
    echo "   Aranan dizin: $SCRIPT_DIR"
    echo "   Lütfen tahta-kilit_0.12.0_all.deb dosyasını bu betikle aynı klasöre kopyalayın."
    exit 1
fi

echo "========================================================"
echo "🚀 TAHTA KİLİT KURULUMU BAŞLIYOR"
echo "   Paket: $(basename "$DEB_FILE")"
echo "========================================================"

# 1. Eski bozuk prerm betiğini temizle (dpkg'nin kendini öldürmesini önler)
echo "🧹 1/4: Eski kaldırma betiği (prerm) temizleniyor..."
rm -f /var/lib/dpkg/info/tahta-kilit.prerm

# 2. Çalışan eski kilit ekranını güvenli şekilde kapat
echo "🛑 2/4: Çalışan eski kilit ekranı durduruluyor..."
pkill -9 -f '/opt/etap-smartlock/[k]ilit_ekrani.py' 2>/dev/null || true
rm -f /tmp/tahta_kilit_*.lock /tmp/tahta_kilit*.lock 2>/dev/null || true

# 3. Askıda kalmış veya eski tahta-kilit paket kaydını kaldır (config.ini korunur)
echo "🗑️ 3/4: Eski paket kaydı kaldırılıyor (ayarlarınız korunur)..."
dpkg --remove --force-remove-reinstreq tahta-kilit 2>/dev/null || true
dpkg --configure -a 2>/dev/null || true

# 4. Yeni .deb paketini kur
echo "📦 4/4: Yeni paket kuruluyor..."
apt install -y --allow-downgrades "$DEB_FILE"

echo ""
echo "========================================================"
echo "✅ KURULUM BAŞARIYLA TAMAMLANDI!"
echo "🔄 Yeni korumaların (watchdog & DontVTSwitch) devreye"
echo "   girmesi için tahtayı yeniden başlatmanız önerilir."
echo "========================================================"
