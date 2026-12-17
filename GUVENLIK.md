# 🛡️ ETAP Akıllı Kilit — Güvenlik Takip ve Sertleştirme Listesi

Bu belge, **ETAP Akıllı Kilit & Mobil Yönetim Sistemi** üzerinde bugüne kadar yapılan (`✅ Yapıldı`) ve önümüzdeki aşamalarda yapılacak (`⬜ Yapılacak`) tüm güvenlik iyileştirmelerini sade ve anlaşılır bir dille özetler.

* **Güncel Sürüm:** `v0.11.0` (Temel katman + Faz 1 + Faz 2 + Faz 3 tamamlandı)
* **Otomatik Test Durumu:** `17 / 17` güvenlik ve sistem testi geçiyor (`tests/test_system.py`)

---

## 📊 Genel İlerleme Özeti

| Aşama | Hedef Sürüm | Durum | Kısa Özet |
| :--- | :---: | :---: | :--- |
| **Temel Güvenlik Katmanı** | `v0.8.0` | ✅ Yapıldı | Oturum bileti, ilk hız sınırı, şifre özetleme ve acil PIN kapısı |
| **Faz 1: Sunucu, Web & Altyapı** | `v0.9.0` | ✅ Yapıldı | Sahte IP engeli, PBKDF2 zırhı, gizli `/api/boards`, XSS/CSP ve WebSocket koruması |
| **Faz 2: Kripto TOTP, QR & Güncelleme** | `v0.10.0` – `v0.10.3` | ✅ Yapıldı | Kırılamaz 4 haneli acil kod (`1234` geri dönüşü kapalı), okul içinden imzalı QR, tek tıkla anahtar dağıtımı/eşitleme ve Render'dan mühürlü güncelleme |
| **Faz 3: Pardus Tahta İçi Zırh** | `v0.11.0` | ✅ Yapıldı | Tahta içi dosya izinleri, yerel yönetici kilidi, kendini dirilten watchdog ve denetim günlüğü |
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

## ✅ 3. Faz 2: Kriptografik TOTP, İmzalı QR & İmzalı Güncelleme (`v0.10.0` — Tamamlandı)

| Durum | Güvenlik Önlemi | Ne İşe Yarar? (Anlaşılır Açıklama) | İlgili Dosya / Alan |
| :---: | :--- | :--- | :--- |
| ✅ Yapıldı | **Gizli Anahtarlı Gerçek TOTP (Açık `7919` & Sabit `1234` Kaldırıldı)** | Açık matematik formülü ve `totp_secret` yokken devreye giren sabit `1234` geri dönüşü tamamen silindi (`v0.10.2`); yalnızca gizli tohumlu 4 haneli RFC 6238 TOTP veya yerel yönetici şifresi tahtayı açabilir. | `app.js`, `kilit_ekrani.py`, `server/main.py` |
| ✅ Yapıldı | **Zaman Damgalı & İmzalı QR Kod Doğrulaması** | Tahtadaki QR kod 45 saniyede bir kriptografik imza üretir ve sunucu bunu doğrular; istenirse Render'dan `REQUIRE_QR_FOR_UNLOCK=true` açılarak okul dışında QR okutmadan kilit açma kapatılabilir. | `kilit_ekrani.py`, `server/main.py`, `app.js` |
| ✅ Yapıldı | **Tek Tıkla Tahta Anahtarı & TOTP Dağıtımı** | İdare panelindeki yeni kartla sınıfları tek tek gezmeden tüm bağlı tahtalara gizli `tahta_anahtar` ve `totp_secret` kalıcı olarak gönderilip kaydedilir; sonrasında Render'da `BOARD_API_KEY` güvenle açılabilir. | `server/main.py`, `index.html`, `app.js`, `kilit_ekrani.py` |
| ✅ Yapıldı | **Güncellemelerin GitHub Yerine Render'dan Dağıtılması** | Tahtalar yeni sürümleri artık GitHub yerine doğrudan kendi Render sunucunuzdan (`/api/client/version` & `/api/client/download`) çeker; böylece GitHub deposu güvenle **Private** yapılabilir. | `server/main.py`, `server/releases/`, `kilit_ekrani.py` |
| ✅ Yapıldı | **Dijital Mühürlü Güncelleme (SHA-256 + HMAC & `tempfile`)** | Tahtalar indirdiği güncelleme kodunun SHA-256 bütünlüğünü ve HMAC dijital imzasını doğrular; sabit `/tmp` yolu yerine güvenli `tempfile` kullanır. | `kilit_ekrani.py` (`UpdateWorkerThread`) |
| ✅ Yapıldı | **Dosya İçeriği Doğrulaması (Magic Bytes)** | Yalnızca dosya uzantısına bakmak yerine yüklenen dosyanın ilk baytlarından gerçek türü (PDF, PNG, JPEG, Office, medya vb.) doğrulanır; sahte uzantılı dosyalar reddedilir. | `server/main.py` (`validate_file_magic_bytes`) |
| ✅ Yapıldı | **Dosya İndirme Adresinde Tahta Anahtarı Kontrolü** | `BOARD_API_KEY` aktif olduğunda `/api/files/download/{file_id}` uç noktası da tahtalardan `X-Board-Key` doğrulaması ister. | `server/main.py`, `client-tahta/kilit_ekrani.py` |
| ✅ Yapıldı | **Tahtada Sunucu Adresi Kilidi (`is_trusted_download_url`)** | Tahta yalnızca kendi kayıtlı Render sunucusundan gelen `/api/files/download/` yollarını kabul eder; harici web adreslerinden dosya indirmez. | `client-tahta/kilit_ekrani.py` |
| ✅ Yapıldı | **`.zip` Arşiv Kısıtlaması** | İçinde çalıştırılabilir/tehlikeli içerik taşınmasını önlemek için `.zip` uzantısı dosya gönderme listesinden çıkarıldı. | `server/main.py`, `server/static/index.html` |

---

## ✅ 4. Faz 3: Pardus Tahta İçi Fiziksel Kilit & Sistem Zırhı (`v0.11.0` — Tamamlandı)

| Durum | Güvenlik Önlemi | Ne İşe Yarar? (Anlaşılır Açıklama) | İlgili Dosya / Alan |
| :---: | :--- | :--- | :--- |
| ✅ Yapıldı | **`chmod 777` / `666` Dosya İzni Açığını Kapatma** | Tahta açıkken standart kullanıcının (öğrencinin) `/opt/etap-smartlock` ve `/etc/etap-smartlock/config.ini` dosyalarını düzenlemesini, silmesini veya `sudo` güncellemesine komut sızdırmasını engeller; dosyalar yalnızca `root`'a kilitlenir (`755/644` ve `640/600`). | `kur_pardus.sh`, `build_deb_package.py`, `kilit_ekrani.py` |
| ✅ Yapıldı | **Yerel Yönetici Ekranlarına Deneme Kilidi (`LocalLockoutGuard`)** | Tahta üzerindeki Ayarlar ve `Ctrl+Shift+Q` (Çıkış) şifre pencerelerine de tıpkı ana kilit ekranı gibi 3 hatalı denemede 30 sn, 5 hatalı denemede 3 dk geçici bekleme kilidi eklendi. | `client-tahta/kilit_ekrani.py` |
| ✅ Yapıldı | **Kendini Dirilten Kilit (`systemd` Watchdog)** | Biri görev yöneticisinden veya terminalden kilit programını zorla kapatsa (`pkill`) bile, Pardus sistem gözcüsü (`tahta-kilit.service`, `Restart=always`) uygulamayı 2 saniye içinde otomatik yeniden başlatır. | `kur_pardus.sh`, `build_deb_package.py` |
| ✅ Yapıldı | **Klavye Konsol Kaçışını Engelleme (`DontVTSwitch`) & Güvenli Komutlar** | Xorg `DontVTSwitch` yapılandırmasıyla `Ctrl+Alt+F1..F6` siyah komut ekranına geçerek kilidi aşma yolu kapatıldı; `kilit_ekrani.py` içindeki tüm `os.system` çağrıları güvenli `subprocess` çağrılarına dönüştürüldü. | `kur_pardus.sh`, `build_deb_package.py`, `kilit_ekrani.py` |
| ✅ Yapıldı | **Güvenlik Olay Günlüğü (`SecurityAuditLogger`)** | Hatalı şifre denemeleri, `429` engelleri, yetkisiz WebSocket redleri, kilit açma/kapama ve şifre değişiklikleri tarih-saat ve gerçek IP ile `audit.log` ve `GET /api/admin/audit-logs` üzerinde kayıt altına alınır. | `server/main.py` |

---

## ✅ 4.1. Faz 4: Pardus Güncelleme, Güvenli Program Kurucu & 2FA Uzaktan Uçbirim (`v0.12.0` — Tamamlandı)

| Durum | Güvenlik Önlemi | Ne İşe Yarar? (Anlaşılır Açıklama) | İlgili Dosya / Alan |
| :---: | :--- | :--- | :--- |
| ✅ Yapıldı | **Varsayılan Kapalı Uçbirim Politikası (`ENABLE_REMOTE_EXEC`)** | Uzaktan Uçbirim ve Program Kurucu Render üzerinde açıkça açılmadıkça (`ENABLE_REMOTE_EXEC=true`) tamamen kilitlidir (`HTTP 403`). | `server/config.py`, `server/main.py` |
| ✅ Yapıldı | **2. Seviye Süper Şifre + 4 Haneli TOTP Kilidi (`X-Exec-Token`)** | İdare oturumu tek başına yetmez; uçbirim veya program kurmak için ayrı `REMOTE_EXEC_PIN` + anlık 4 haneli TOTP doğrulamasıyla 5 dakikalık geçici bilet (`X-Exec-Token`) gerekir (brute-force kilitli). | `server/main.py`, `server/static/app.js` |
| ✅ Yapıldı | **Beyaz Listeli Root APT Yardımcıları (`tahta-kilit-pardus-update`)** | Pardus güncellemeleri, `install/remove` paket kurulumu (sıkı paket adı regex doğrulaması) ve yeniden başlatma sabit parametreli `root` betiğinden geçer; serbest uçbirim ise yalnızca normal kullanıcı yetkisiyle tek tahtada çalışır. | `client-tahta/tahta-kilit-pardus-update`, `kur_pardus.sh`, `build_deb_package.py` |
| ✅ Yapıldı | **Yıkıcı Komut Engeli & 16 KB / 20 sn Sınırı** | `rm -rf /`, `mkfs`, `dd if=`, `sudo`, `su`, `passwd`, `curl \| sh` gibi tehlikeli kalıplar hem sunucu hem tahta tarafında reddedilir; tüm işlemler `SecurityAuditLogger` ile loglanır. | `server/main.py`, `client-tahta/kilit_ekrani.py` |

---

## ⚙️ 5. Operasyonel & Yayın Kontrol Listesi (Render / GitHub / Okul)

| Durum | Yapılacak İşlem | Ne İşe Yarar? (Anlaşılır Açıklama) | Nereden Yapılır? |
| :---: | :--- | :--- | :--- |
| ✅ Yapıldı | **Render Environment Değişkenlerini Doğrulama** | `ADMIN_PIN` (güçlü parola), `TEACHER_PIN`, `SCHOOL_NAME` ve uzun rastgele bir `SECRET_SALT` değeri girilerek sunucu yeniden başlasa bile şifre ve okul adının kalıcı olması sağlandı (`BOARD_API_KEY` şimdilik boş). | Render Dashboard → Environment |
| ✅ Yapıldı | **`v0.9.0` Güncellemesini GitHub / Render'a Gönderme** | Tamamlanan Faz 1 güvenlik sertleştirmelerini canlı sunucuya ve mobil telefon paneline yayınlar. | Git Push (`main` + tag `v0.9.0`) |
| ⬜ Yapılacak | **Render `ALLOWED_ORIGINS` Kısıtlaması (İsteğe Bağlı)** | Sunucunun yalnızca sizin resmi web adresinizden (`https://etap-smaart-lock.onrender.com`) gelen web arayüzü isteklerini kabul etmesini sağlar. | Render Dashboard → Environment |
| ⬜ Yapılacak | **Tahtalar Güncellenince `BOARD_API_KEY` Açma** | Okuldaki tüm tahtalar yeni sürüme geçtikten sonra tahtalara ve Render'a aynı gizli kapı parolası tanımlanır; yabancı cihazlar sahte tahta gibi bağlanamaz. | Render Environment + Tahta `config.ini` |
| ⬜ Yapılacak | **GitHub Deposunu `Private` (Gizli) Yapma** | **Faz 2** tamamlanıp tüm tahtalar güncellemeyi Render'dan almaya başladıktan sonra kaynak kodların herkese açık görünmesi tamamen kapatılır. | GitHub Repository → Settings |
