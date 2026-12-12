# 🛡️ ETAP Akıllı Kilit — Güvenlik Takip ve Sertleştirme Listesi

Bu belge, **ETAP Akıllı Kilit & Mobil Yönetim Sistemi** üzerinde bugüne kadar yapılan (`✅ Yapıldı`) ve önümüzdeki aşamalarda yapılacak (`⬜ Yapılacak`) tüm güvenlik iyileştirmelerini sade ve anlaşılır bir dille özetler.

* **Güncel Sürüm:** `v0.9.0` (Temel katman + Faz 1 tamamlandı)
* **Otomatik Test Durumu:** `15 / 15` güvenlik ve sistem testi geçiyor (`tests/test_system.py`)

---

## 📊 Genel İlerleme Özeti

| Aşama | Hedef Sürüm | Durum | Kısa Özet |
| :--- | :---: | :---: | :--- |
| **Temel Güvenlik Katmanı** | `v0.8.0` | ✅ Yapıldı | Oturum bileti, ilk hız sınırı, şifre özetleme ve acil PIN kapısı |
| **Faz 1: Sunucu, Web & Altyapı** | `v0.9.0` | ✅ Yapıldı | Sahte IP engeli, PBKDF2 zırhı, gizli `/api/boards`, XSS/CSP ve WebSocket koruması |
| **Faz 2: Kripto TOTP, QR & Güncelleme** | `v0.10.0` | ⬜ Yapılacak | Kırılamaz acil kod, okul içinden imzalı QR ve Render'dan mühürlü güncelleme |
| **Faz 3: Pardus Tahta İçi Zırh** | `v0.11.0` | ⬜ Yapılacak | Tahta içi dosya izinleri, kendini dirilten kilit ve denetim günlüğü |
| **Operasyonel & Yayın Adımları** | — | ⚙️ Bekliyor | Render şifre ayarları, GitHub'a yükleme ve depoyu Gizli (Private) yapma |

---

## ✅ 1. Temel Güvenlik Katmanı (`v0.8.0` — Tamamlandı)

| Durum | Güvenlik Önlemi | Ne İşe Yarar? (Anlaşılır Açıklama) | İlgili Dosya / Alan |
| :---: | :--- | :--- | :--- |
| ✅ Yapıldı | **İmzalı İdare Oturum Bileti (`X-Admin-Token`)** | İdare girişi yapıldığında telefon tarayıcısı şifreyi hafızasında saklamaz; bunun yerine sunucudan 30 dakikalık mühürlü geçici bir bilet alır. Çıkış tuşuna basıldığında bu bilet sunucuda anında iptal edilir. | `server/main.py`, `app.js` |
| ✅ Yapıldı | **Hayalet Tahta Temizleme Yetkisi** | Çevrimdışı tahta kayıtlarını temizleme düğmesi herkese açık olmaktan çıkarıldı; yalnızca giriş yapmış İdare kullanıcısı çalıştırabilir. | `server/main.py` (`/api/boards/cleanup`) |
| ✅ Yapıldı | **5 Hatalı Denemede 5 Dakika Kilit** | Şifreyi deneme yanılma yoluyla bulmaya çalışan biri 5 kez üst üste yanlış şifre girerse, sistem 5 dakika boyunca o kişinin isteklerini reddeder (`HTTP 429`). | `server/main.py` (`RateLimiter`) |
| ✅ Yapıldı | **Tahmin Edilemez Dosya İndirme Linki** | İdareden tahtaya dosya gönderilirken dosya adresine uzun ve rastgele kriptolu bir kod verilir (`15 dk` sonra otomatik silinir); yabancılar linki tahmin edip dosyayı indiremez. | `server/main.py` (`/api/files/send`) |
| ✅ Yapıldı | **Acil Durum PIN Sekmesi Kapısı** | Telefondaki "PIN" (internetsiz geçici kod) sekmesi ilk açılışta gizli kalır; ortak Öğretmen PIN'ini doğrulamayan kişi bu ekranı göremez. | `index.html`, `app.js`, `/api/teacher/verify` |
| ✅ Yapıldı | **Tarayıcı Güvenlik Başlıkları** | Sistemin başka siteler içinde gizli çerçeve (`iframe`) olarak açılmasını ve dosya türlerinin tarayıcıyı kandırarak çalıştırılmasını engeller. | `server/main.py` |
| ✅ Yapıldı | **İsteğe Bağlı Tahta Kapı Parolası (`BOARD_API_KEY`)** | İstenirse sunucu ile akıllı tahtalar arasına özel bir gizli parola konabilir; parolayı bilmeyen yabancı cihazlar sunucuya sahte tahta gibi bağlanamaz. | `server/config.py`, `client-tahta/config.ini` |
| ✅ Yapıldı | **Tahta İçi Yerel Şifre Özetleme** | Tahtanın kendi içindeki `config.ini` dosyasında yazılı olan öğretmen ve yönetici şifreleri açık metin yerine geri döndürülemez kriptolu özet olarak saklanır. | `client-tahta/kilit_ekrani.py` |

---

## ✅ 2. Faz 1: Sunucu, Web & Altyapı Sertleştirmesi (`v0.9.0` — Tamamlandı)

| Durum | Güvenlik Önlemi | Ne İşe Yarar? (Anlaşılır Açıklama) | İlgili Dosya / Alan |
| :---: | :--- | :--- | :--- |
| ✅ Yapıldı | **Sahte IP Hilesini Engelleme (`TRUSTED_PROXY_COUNT`)** | Saldırganlar isteğin başına uydurma IP adresleri yazıp 5 denemelik kilit kuralını aşabiliyordu. Sunucu artık dışarıdan yazılan sahte başa değil, Render'ın mühürlediği gerçek gönderen IP'ye bakar. | `server/main.py`, `server/config.py` |
| ✅ Yapıldı | **Genel Acil Fren (Global Hız Sınırı)** | Saldırgan yüzlerce farklı IP/bilgisayar kullanarak şifre denemeye kalksa bile, sistem genel toplamda 25 hatalı denemeye ulaşınca otomatik kilitlenir ve belleği şişirmez. | `server/main.py` (`RateLimiter`) |
| ✅ Yapıldı | **Banka Standardı Şifre Zırhı (`PBKDF2-HMAC-SHA256`)** | Eski hızlı şifreleme yerine, her şifre için ayrı rastgele tuz üreten ve `200.000` tur karıştıran ağır kriptolu yapıya geçildi; şifre dosyası çalınsa bile kırılması imkânsıza yakın hale geldi. | `server/main.py` (`hash_secret`) |
| ✅ Yapıldı | **Güçlü Alfanümerik İdare Şifresi** | İdare şifresi artık 4–8 rakamla sınırlı değil; `Okul2026!#` gibi harf, rakam ve işaretlerden oluşan 4–32 karakterlik güçlü parolalar tanımlanabilir. | `server/main.py`, `index.html`, `app.js` |
| ✅ Yapıldı | **Tahta Listesini Yabancılara Kapatma (`/api/boards`)** | Okuldaki sınıfların adlarını, kimlik numaralarını ve hangi tahtanın açık/kilitli olduğunu gösteren liste artık halka açık değil; yalnızca doğrulanmış Öğretmen (`X-Teacher-Token`) veya İdare görebilir. | `server/main.py`, `app.js` |
| ✅ Yapıldı | **API Haritasını (`/docs`) Gizleme** | Dışarıdan gelen birinin sunucudaki tüm komut yollarını tek sayfada görmesini sağlayan geliştirici dokümantasyon sayfaları (`/docs`, `/redoc`) yayında tamamen kapatıldı. | `server/main.py`, `server/config.py` |
| ✅ Yapıldı | **İdare Panelinde Kötü Amaçlı Kod (XSS) Temizliği** | Tahta isimleri içine gizli JavaScript kodu yerleştirip müdürün oturumunu çalma ihtimali tamamen ortadan kaldırıldı; ekrana basılan tüm isim ve görseller güvenli metin/görsel kontrolünden geçer. | `server/static/app.js` |
| ✅ Yapıldı | **QR Kütüphanesini Kendi Sunucumuza Alma** | Karekod okuyucu dosyası dışarıdaki yabancı siteden (`unpkg.com`) çekilmek yerine doğrudan kendi sunucumuza (`/vendor/`) alındı; hem dış tehlikelere kapandı hem de MEB ağında sorunsuz çalışır. | `server/static/vendor/`, `index.html`, `sw.js` |
| ✅ Yapıldı | **Katı Site İçi Güvenlik Duvarı (`CSP` & Dar CORS)** | Tarayıcıya *"Yalnızca kendi sunucumdan gelen güvenli kodları çalıştır"* talimatı verildi; diğer sitelerin yetkili istek göndermesini açan riskli CORS ayarı düzeltildi. | `server/main.py` |
| ✅ Yapıldı | **WebSocket PIN Sızıntısını Kesme & Bağlantı Limiti** | Kapı parolası (`BOARD_API_KEY`) olmayan bağlantılarda sunucu artık tahtaya "Hoş geldin" derken yanında güncel Öğretmen PIN'ini göndermez; ayrıca geçersiz tahta isimleri ve yüzlerce sahte bağlantı açıp sunucuyu kilitleme saldırıları reddedilir. | `server/main.py` (`websocket_board_endpoint`) |
| ✅ Yapıldı | **Sunucu Kutusu, Şablon & İpucu Temizliği** | Docker sunucusu yönetici (`root`) yerine kısıtlı `appuser` kullanıcısıyla çalıştırıldı; `render.yaml`'daki açık varsayılan şifreler ve tahtadaki `(admin123)` ipucu yazısı silindi; `v0.9.0` `.deb` paketi hazırlandı. | `Dockerfile`, `render.yaml`, `kilit_ekrani.py`, `build_deb_package.py` |

---

## 🔜 3. Faz 2: Kriptografik TOTP, İmzalı QR & İmzalı Güncelleme (Yapılacak)

| Durum | Güvenlik Önlemi | Ne İşe Yarar? (Anlaşılır Açıklama) | İlgili Dosya / Alan |
| :---: | :--- | :--- | :--- |
| ⬜ Yapılacak | **Gizli Anahtarlı Gerçek TOTP (Açık `7919` Formülünü Kaldırma)** | Şu an 30 saniyelik acil kod herkese açık bir formülle hesaplanıyor; kaynak kodu okuyan biri şifreyi üretebilir. Banka uygulaması standardı (RFC 6238) ve yalnızca okula özel gizli anahtar (`TOTP_SECRET`) ile kod üretimi sadece doğrulanmış öğretmen telefonuna verilecek. | `app.js`, `kilit_ekrani.py`, `server/main.py` |
| ⬜ Yapılacak | **Zaman Damgalı & İmzalı QR Kod Doğrulaması** | Tahtadaki QR kod 45 saniyede bir kriptografik imza üretecek. İdare isterse "Sadece QR ile Aç" kuralını açarak PIN bilinse bile sınıfın içine girip kamerayla QR okutmadan evden tahta açılmasını engelleyebilecek. | `kilit_ekrani.py`, `server/main.py`, `app.js` |
| ⬜ Yapılacak | **Güncellemelerin GitHub Yerine Render'dan Dağıtılması** | Tahtalar yeni sürümleri artık GitHub yerine doğrudan kendi Render sunucunuzdan indirecek. Böylece GitHub deponuzu dışarıya tamamen kapatıp **Private (Gizli)** yapabileceksiniz. | `server/main.py`, `kilit_ekrani.py` |
| ⬜ Yapılacak | **Dijital Mühürlü Güncelleme (SHA-256 + Ed25519)** | Tahtalar otomatik güncelleme indirirken dosyanın parmak izini ve yalnızca sizdeki dijital mührü kontrol edecek; 1 harf bile değiştirilmiş sahte bir güncelleme dosyası asla çalıştırılmayacak. | `kilit_ekrani.py` (`UpdateWorkerThread`) |
| ⬜ Yapılacak | **Dosya Gönderme & İndirme Zinciri Kilidi** | Tahta, yalnızca kendi okul sunucunuzdan gelen dosya indirme adreslerini kabul edecek; yabancı linklerden dosya indirmeyecek. Ayrıca sunucu yüklenen dosyanın gerçek içeriğini (magic bytes) kontrol edecek. | `kilit_ekrani.py`, `server/main.py` |

---

## 🔜 4. Faz 3: Pardus Tahta İçi Fiziksel Kilit & Sistem Zırhı (Yapılacak)

| Durum | Güvenlik Önlemi | Ne İşe Yarar? (Anlaşılır Açıklama) | İlgili Dosya / Alan |
| :---: | :--- | :--- | :--- |
| ⬜ Yapılacak | **`chmod 777` / `666` Dosya İzni Açığını Kapatma** | Tahta açıkken standart kullanıcının (öğrencinin) program dosyalarını ve şifre ayar dosyasını düzenlemesini, silmesini veya `sudo` güncellemesine zararlı komut sızdırmasını engeller; dosyalar yalnızca sistem yöneticisine (`root`) kilitlenir. | `kur_pardus.sh`, `build_deb_package.py`, `kilit_ekrani.py` |
| ⬜ Yapılacak | **Yerel Yönetici Ekranlarına Deneme Kilidi** | Tahta üzerindeki Ayarlar ve `Ctrl+Shift+Q` (Çıkış) şifre pencerelerine de tıpkı ana kilit ekranı gibi 3 ve 5 hatalı denemede geçici bekleme kilidi eklenecek. | `client-tahta/kilit_ekrani.py` |
| ⬜ Yapılacak | **Kendini Dirilten Kilit (`systemd` Watchdog)** | Biri görev yöneticisinden veya terminalden kilit programını zorla kapatsa (`pkill`) bile, Pardus sistem gözcüsü uygulamayı saniyeler içinde otomatik yeniden başlatacak. | `kur_pardus.sh`, `build_deb_package.py` |
| ⬜ Yapılacak | **Klavye Konsol Kaçışını Engelleme (`DontVTSwitch`) & Güvenli Komutlar** | `Ctrl+Alt+F1..F6` tuşlarıyla siyah Linux komut ekranına geçerek kilidi aşma yolu kapatılacak; Python içindeki ham kabuk komutları (`os.system`) güvenli çağrılara dönüştürülecek. | `kur_pardus.sh`, `kilit_ekrani.py` |
| ⬜ Yapılacak | **Güvenlik Olay Günlüğü (Audit Log)** | Hatalı şifre denemeleri, 429 engelleri, yetkisiz tahta bağlantı girişimleri ve şifre değişiklikleri tarih-saat ve gerçek IP ile düzenli kayıt altına alınacak. | `server/main.py` |

---

## ⚙️ 5. Operasyonel & Yayın Kontrol Listesi (Render / GitHub / Okul)

| Durum | Yapılacak İşlem | Ne İşe Yarar? (Anlaşılır Açıklama) | Nereden Yapılır? |
| :---: | :--- | :--- | :--- |
| ⬜ Yapılacak | **Render Environment Değişkenlerini Doğrulama** | `ADMIN_PIN` (güçlü parola), `TEACHER_PIN`, `SCHOOL_NAME` ve uzun rastgele bir `SECRET_SALT` değeri girilerek sunucu yeniden başlasa bile şifre ve okul adının kalıcı olması sağlanır. | Render Dashboard → Environment |
| ✅ Yapıldı | **`v0.9.0` Güncellemesini GitHub / Render'a Gönderme** | Tamamlanan Faz 1 güvenlik sertleştirmelerini canlı sunucuya ve mobil telefon paneline yayınlar. | Git Push (`main` + tag `v0.9.0`) |
| ⬜ Yapılacak | **Render `ALLOWED_ORIGINS` Kısıtlaması (İsteğe Bağlı)** | Sunucunun yalnızca sizin resmi web adresinizden (`https://etap-smaart-lock.onrender.com`) gelen web arayüzü isteklerini kabul etmesini sağlar. | Render Dashboard → Environment |
| ⬜ Yapılacak | **Tahtalar Güncellenince `BOARD_API_KEY` Açma** | Okuldaki tüm tahtalar yeni sürüme geçtikten sonra tahtalara ve Render'a aynı gizli kapı parolası tanımlanır; yabancı cihazlar sahte tahta gibi bağlanamaz. | Render Environment + Tahta `config.ini` |
| ⬜ Yapılacak | **GitHub Deposunu `Private` (Gizli) Yapma** | **Faz 2** tamamlanıp tüm tahtalar güncellemeyi Render'dan almaya başladıktan sonra kaynak kodların herkese açık görünmesi tamamen kapatılır. | GitHub Repository → Settings |
