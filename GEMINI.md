# ETAP Akıllı Kilit & Mobil Yönetim Sistemi — Proje Hafızası

Bu dosya, projenin bağlamını ve alınan mimari kararları yeni sohbet oturumlarına aktarmak için oluşturulmuştur.

## 📌 Proje Özeti & Özellikler
Pardus ETAP yüklü akıllı tahtalar için geliştirilen hibrit kilit, uzaktan yönetim ve anons sistemi:
1. **Online Mod (Normal):** Telefon 4.5G ile Render'daki Docker sunucusuna bağlanır, QR okutulunca tahta dokunulmadan otomatik açılır.
2. **Offline Mod (Yedek/Acil & Güvenlik):** İnternet kesilirse tahtadaki dokunmatik ekrana Öğretmen PIN kodu (`1234`) veya 30 saniyelik dinamik TOTP kodu girilerek açılır; art arda hatalı PIN denemelerine karşı geçici kilitleme (brute-force koruması) içerir.
3. **Müdür Anons Sistemi:** İdareden gelen acil duyurular tahtanın en üstünde **mavi ışıklı kayan bant (LED Marquee Ticker)** olarak akar; masaüstü açıkken de ayrı duyuru penceresi gösterebilir.
4. **Sınıf Tanımlama:** Tahtadaki ayarlar butonundan yetkili şifresiyle sınıf adı (Örn: `9-A`) kolayca değiştirilebilir.
5. **Müdür / İdare Mobil Paneli (`v1.2.0` – `v1.3.0`):**
   * Okuldaki tahtaların anlık çevrimiçi/çevrimdışı ve kilit durumunu gösteren **Canlı Tahta Filo Panosu**.
   * Tek tıkla toplu işlemler (**Tüm Tahtaları Kilitle / Aç / Kapat - Güç Kes**).
   * Uzaktan anlık **Canlı Ekran Görüntüsü Alma** (`📸 Ekranı Gör`).
   * Mobil panelden merkezi **Okul/Kurum Adı** değiştirme (`server/data/settings.json`) ve tüm tahtalara anında senkronizasyon.
6. **Klon İmaj Koruması / Anti-Cloning (`v1.3.1`):**
   * Fiziksel ağ kartı MAC adresleri (`/sys/class/net/*/address`, `uuid.getnode()`) + BIOS/Anakart DMI parmak izi (`hardware_elements`) ile Clonezilla/DD klon disk imajlarını ilk açılışta otomatik algılayıp benzersiz `etap-<8hex>` ID üretir.
   * Eski klonlanmış/çakışan `etap-57435795` kimliği kara listeye alınmıştır; güncelleme/açılış sırasında otomatik temizlenip yeni donanım ID'si atanır.
   * Tahta Ayarlar penceresinde donanım kimliği görüntülenir ve **"🔄 Kimliği Yenile"** butonu ile tek dokunuşla yenilenebilir.
7. **Paketleme & Tek Tıkla / Merkezi Güncelleme (`v0.4.0`):**
   * `build_deb_package.py` ile saf Python `.deb` paketi üretimi (`tahta-kilit_0.5.0_all.deb` ve `tahta-kilit.deb`).
   * **Merkezi Uzaktan Güncelleme:** Mobil Müdür Panelinden **"🔄 Tüm Tahtaları Güncelle"** (`POST /api/bulk/update`) veya her tahtanın kartındaki **"🔄 Güncelle"** (`POST /api/board/update`) butonuyla tüm tahtalar aynı anda güncellenebilir; panelde her tahtanın kurulu sürümü (`v0.5.0`) ve canlı güncelleme yüzdesi görünür.
   * **Kilit Ekranında Canlı Güncelleme & Otomatik Kontrol:** Güncelleme sırasında kilit ekranında **"Sistem Güncelleniyor..."** ilerleme kartı (`UpdateProgressOverlayWidget`) — masaüstü açıksa sağ üstte kompakt bant (`DesktopUpdateBanner`) — gösterilir ve işlem bitince uygulama kendini yeniden başlatır. Tahtalar kilitliyken açılışta (25 sn sonra) ve 30 dakikada bir GitHub `version.json` üzerinden daha yeni sürüm kontrolü (`is_newer_version`) yapıp otomatik güncellenir.
   * Terminalden `sudo tahta-kilit-guncelle` (`guncelle.sh`) veya tahta Ayarlar menüsünden GitHub üzerinden canlı güncelleme (`version.json`).
8. **Akıllı Canlı İzleme, Önizleme Duvarı & Tıklanabilir Duyurular (`v0.5.0`):**
   * **Canlı İzleme & Önizleme Duvarı:** Müdür panelinde tekil tahta için **Smart Diff** destekli **`🔴 Canlı İzle`** (`POST /api/board/screenshot` — `720px / kalite 55`, 1.8 sn) ve tüm filo için 2 sütunlu **`📺 Önizleme Duvarı`** (`POST /api/boards/thumbnails` — `320px / kalite 40`, 9 sn) eklenmiştir; değişmeyen karelerde `0 KB` aktarılır ve sekme değişimi / arka plan / 3 dakika zaman aşımıyla kota korunur.
   * **Tıklanabilir Duyurular:** İdare duyuruyla web bağlantısı (`link_url`, `link_label`) gönderebilir; masaüstü açıkken ortada `AnnouncementModalDialog` ve sağ alt kilit butonunun üstünde kalıcı `DesktopAnnouncementWidget`, kilitliyken üst bantta ve kaplama katmanında tıklanınca kilit açılınca otomatik açılan bağlantı desteği yer alır.
   * **Ergonomik Mobil Arayüz:** Ana gezinmede 3 sekme (`Öğretmen`, `PIN`, `İdare`), İdare içinde 2'li hap segment (`Canlı Tahtalar`, `Toplu Yönetim & Duyuru`), Öğretmen sekmesinde 1B Alt Çekmece (`#boardPickerSheet`) ve 4 satırlık sade düzen bulunur.
9. **Yönetici Masaüstüne Dosya Gönderme (`v0.6.0`):**
   * İdare panelindeki **`📁 Masaüstüne Dosya Gönder`** kartından telefonda seçilen `PDF`, `PPTX`, `DOCX`, `XLSX`, `MP3/WAV`, görsel veya küçük video dosyaları (`MP4/WEBM/MKV/MOV` — maks. `25 MB`) tek tahtaya veya tüm okula aktarılabilir.
   * Sunucu 64 KB akışlı yüklemeyi (`POST /api/files/send` → `GET /api/files/download/{file_id}`) `server/data/uploads/` içinde 15 dk TTL + maks. 10 dosya otomatik temizliğiyle yönetir.
   * Tahta istemcisi (`FileDownloadThread`) dosyayı Pardus `~/Masaüstü` / `~/Desktop` klasörüne mevcut dosyaları ezmeden (`dosya (1).pdf`) indirir ve `open_after` seçiliyse hemen (veya kilit açılınca) açar.
10. **İdare Şifre Kapısı, İdareden PIN Değiştirme & Kalıcı Kurum Adı (`v0.7.0`):**
   * Mobil **İdare** sekmesi açılışta şifre giriş kapısı (`#adminLoginGate`, `POST /api/admin/verify`) ile korunur ve tarayıcı `localStorage` içinde idare PIN'ini açık bırakmaz; giriş sonrası **`🔒 Çıkış`** butonuyla oturum kapatılabilir.
   * **İdare → Toplu Yönetim & Duyuru** içinde **`🔐 PIN & Güvenlik Ayarları`** kartı (`POST /api/settings/pins`) yer alır; Öğretmen PIN ve İdare PIN (4–8 rakam) değiştirilip `server/data/settings.json` içinde saklanır, yeni Öğretmen PIN bağlı tahtalara canlı (`update_teacher_pin`) iletilir.
   * Tahta istemcisi ve sunucu WebSocket el sıkışması (`school_name` + `school_name_custom`, `load_config()` çoklu dosya koruması) sayesinde Render uykusundan/yeniden başlatmadan veya istemci yeniden açılışından sonra özelleştirilmiş kurum adı varsayılan MEB adına geri dönmez; ilk bağlanan tahta sunucuyu otomatik iyileştirir (self-healing).
11. **Güvenlik Sertleştirme (`v0.8.0`):**
   * **Şifre Özetleme (SHA-256):** Sunucu `server/data/settings.json` içinde ve tahta `config.ini` içinde tüm PIN ve yönetici şifreleri düz metin yerine tuzlanmış `sha256$...` özet olarak saklanır (`hmac.compare_digest` ile sabit zamanlı doğrulama).
   * **Kaba Kuvvet Koruması (Rate Limiting):** Sunucu `/api/unlock`, `/api/lock`, `/api/poweroff`, `/api/admin/verify`, `/api/teacher/verify` ve İdare PIN doğrulamalarında IP+kapsam başına 5 hatalı denemede 5 dakikalık geçici engel (HTTP `429`) uygular.
   * **İmzalı İdare Oturum Token'ı (`X-Admin-Token`):** `/api/admin/verify` 30 dakikalık HMAC imzalı token verir; her istekte şifre ağda tekrar gönderilmez, `/api/admin/logout` ile sunucuda iptal edilir; `/api/boards/cleanup` yetki korumasına alındı.
   * **Ek Sertleştirmeler:** İsteğe bağlı `BOARD_API_KEY` (`tahta_anahtar`) WebSocket kimlik doğrulaması, `ALLOWED_ORIGINS` CORS yapılandırması, `X-Content-Type-Options: nosniff` & `X-Frame-Options: DENY` güvenlik başlıkları, dosya indirme için `secrets.token_urlsafe(24)` ve mobil **PIN** sekmesi için Öğretmen doğrulama kapısı (`POST /api/teacher/verify`).
12. **Faz 1 Güvenlik Sertleştirme (`v0.9.0`):**
   * **PBKDF2-HMAC-SHA256 & Alfanümerik İdare Şifresi:** Sunucu şifre özetlemesi rastgele 16 bayt tuzlu `pbkdf2_sha256` (200.000 tur) formatına yükseltildi; İdare şifresinde 4–32 karakter alfanümerik/sembol desteği eklendi.
   * **Proxy-Güvenli IP Tespiti & Global Hız Sınırı:** `X-Forwarded-For` spoofing açığı kapatılarak güvenilir proxy indeksinden (`TRUSTED_PROXY_COUNT`) gerçek IP okunur; dağıtık saldırılara karşı kapsam başına global 25 deneme sınırı uygulanır.
   * **Yetkili `/api/boards` & `X-Teacher-Token`:** Tahta listesi anonim erişime kapatıldı (`X-Teacher-Token` veya `X-Admin-Token` zorunlu); Swagger (`/docs`, `/redoc`, `/openapi.json`) üretimde gizlendi.
   * **Mobil DOM XSS, Yerel QR Kütüphanesi & WebSocket Zırhı:** `renderAdminBoardFleet` tamamen güvenli DOM API'sine çevrildi, `html5-qrcode.min.js` `/vendor/` altına yerelleştirildi, katı `Content-Security-Policy` eklendi, `welcome` mesajından düz metin `teacher_pin` sızıntısı kaldırıldı (`BOARD_API_KEY` aktif değilse boş), Docker non-root kullanıcıya geçirildi.

13. **Faz 2 Güvenlik Sertleştirme (`v0.10.0` / `v0.10.1`):**
   * **RFC 6238 HMAC-SHA256 TOTP:** Açık `7919` formülü kaldırıldı; `TOTP_SECRET` (yoksa `SECRET_SALT` tabanlı deterministik tohum) ile 4 haneli standart TOTP kodu (`v0.10.1` ile hızlı giriş için 6'dan 4 haneye çekildi) yalnızca doğrulanmış öğretmene ve yetkili tahtaya verilir.
   * **İmzalı QR Doğrulaması & Politika:** `generate_qr()` içine zaman damgalı `&t=...&sig=...` eklendi; `/api/unlock` imzayı doğrular ve `REQUIRE_QR_FOR_UNLOCK=true` iken QR olmadan açmayı engeller.
   * **Tek Tıkla Tahta Anahtarı Dağıtımı:** İdare panelindeki **Tahta Anahtarı & TOTP Dağıtımı** kartı (`POST /api/bulk/provision-key`) tüm bağlı tahtalara `tahta_anahtar` ve `totp_secret` yazar; ardından Render `BOARD_API_KEY` aktifleştirilebilir.
   * **Render Üzerinden İmzalı Güncelleme & Dosya Kilidi:** `/api/client/version` ve `/api/client/download` ile SHA-256 + HMAC imzalı dağıtım (`server/releases/`), güvenli `tempfile`, `.zip` kaldırma, `validate_file_magic_bytes`, `/api/files/download` için `BOARD_API_KEY` kontrolü ve tahtada `is_trusted_download_url()` eklendi.

14. **Faz 3 Güvenlik Sertleştirme (`v0.11.0`):**
   * **Pardus İzin Kilidi & Watchdog:** `chmod 777/666` kaldırıldı (`/opt/etap-smartlock` root-only, `config.ini` `640/600`); `systemd` kullanıcı servisi (`Restart=always, RestartSec=2`) ve Xorg `DontVTSwitch` eklendi.
   * **Yerel Brute-Force Kilidi & Güvenli Alt Süreçler:** `LocalLockoutGuard` (3 hata: 30 sn, 5 hata: 180 sn) Ayarlar & `Ctrl+Shift+Q` yönetici ekranlarına eklendi; `os.system` çağrıları `subprocess` ile değiştirildi.
   * **Güvenlik Olay Günlüğü:** `SecurityAuditLogger` (`server/data/audit.log`) ve `GET /api/admin/audit-logs` eklendi.
   * **Kilitli Klasörde Uzaktan Güncelleme:** Parametresiz `tahta-kilit-self-update` root yardımcısı ve kısıtlı `/etc/sudoers.d/tahta-kilit` izni eklendi.

15. **Pardus Sistem Güncelleme, Güvenli Program Kurucu & 2FA Uzaktan Uçbirim (`v0.12.0`):**
   * **Pardus Güncelleme Modülü:** `tahta-kilit-pardus-update` root yardımcısıyla tekil/toplu `check` ve etkileşimsiz `upgrade` + İdare panelinde tahta bazlı paket rozetleri & detay modalı.
   * **Güvenli Program Kurucu (`apt-get install/remove`):** 1–10 adet `^[a-z0-9][a-z0-9+.\-]{0,63}$` doğrulamalı paket kurma/kaldırma (tek tahta veya tüm okul).
   * **5 Katmanlı Uzaktan Uçbirim:** Varsayılan kapalı (`ENABLE_REMOTE_EXEC=false`), `REMOTE_EXEC_PIN` + 4 haneli TOTP ile 5 dk geçerli `X-Exec-Token` (`POST /api/admin/exec/unlock`), hazır komutlar + normal kullanıcı yetkili/kara listeli tekil serbest uçbirim (`POST /api/board/exec`), `SecurityAuditLogger` kaydı.

## 📂 Dosya Yapısı
* `server/`: FastAPI + WebSockets sunucusu (`main.py`, `config.py`, `data/settings.json`), `Dockerfile` ve `static/` altında mobil telefon arayüzü (PWA/QR okuyucu, `manifest.json`, `sw.js`, mobil ikonlar).
* `client-tahta/`: PyQt6 tam ekran kiosk kilit ekranı (`kilit_ekrani.py`), varsayılan şablon ayarları (`config.ini` — boş `cihaz_id`), Pardus kurulum betiği (`kur_pardus.sh`) ve görseller (`assets/`).
* `build_deb_package.py`, `guncelle.sh`, `kaldir_pardus.sh`, `version.json`: Saf Python Debian (`.deb`) paketleyici, hızlı güncelleme/kaldırma betikleri ve GitHub sürüm bildirimi.
* `tests/test_system.py`: Sunucu API/WebSocket, güvenlik sertleştirmeleri (Faz 1 & Faz 2: RFC 6238 TOTP, imzalı QR, `provision-key`, Render imzalı güncelleme, magic-bytes & URL kilidi, PBKDF2, global/proxy-güvenli rate limit, `X-Teacher-Token` & `/api/boards` yetkisi, `X-Admin-Token`, `BOARD_API_KEY`, DOM XSS/CSP/Swagger gizleme), idare giriş kapısı ve PIN yönetimi, kurum adı kalıcılığı (self-healing), toplu işlem, canlı izleme/Smart Diff, önizleme duvarı, masaüstüne dosya gönderme, klon koruma (anti-clone) ve merkezi/otomatik güncelleme doğrulamalarını içeren 16 otomatik test.
* `docker-compose.yml`: Yerel Docker testi için.
* `render.yaml`: Render.com ücretsiz bulut dağıtımı için.
* `KULLANIM_KILAVUZU.md`: Adım adım test, kullanım ve iOS/Android PWA mobil kurulum kılavuzu.
* `MEB_VE_RENDER_NOTLARI.md`: Render 15 dk uyku/kota optimizasyonu (cron-job.org) ve MEB Fatih ağı SSL/filtre rehberi.

## 🏷️ Versiyon Takibi, Sürümleme Kuralı & Kararlı Sürümler (Git)
* **Sürümleme Kuralı (`0.x` Serisi):** Kullanıcı açıkça tam kararlı `v1.0.0` sürümüne geçilmesini isteyene kadar tüm özellik sürümleri **`0.x` geliştirme/ön-yayın serisinde** artırılarak ilerler (`v0.4.0` -> `v0.5.0` -> `v0.6.0` -> `v0.7.0` -> `v0.8.0` -> `v0.9.0` -> `v0.10.0` -> `v0.10.1` -> `v0.10.2` -> `v0.10.3` -> `v0.11.0` -> `v0.12.0`).
* **`v0.12.0` (Güncel Geliştirme Sürümü):** Pardus Sistem Güncelleme Modülü, Güvenli APT Program Kurucu ve 2FA Korumalı Tekil Uzaktan Uçbirim (`tahta-kilit-pardus-update`, `X-Exec-Token`, `REMOTE_EXEC_PIN` + TOTP), `tahta-kilit_0.12.0_all.deb` paketi ve 18/18 geçen test paketi.
* **`v0.11.0` (Önceki Geliştirme Sürümü — Etiket / Tag) — Commit `9917cac`:** Faz 3 Güvenlik Sertleştirme (`chmod 777/666` kaldırma, `LocalLockoutGuard` yerel yönetici brute-force kilidi, `systemd` watchdog, Xorg `DontVTSwitch`, `os.system` -> `subprocess` temizliği, `SecurityAuditLogger` & `GET /api/admin/audit-logs`, `tahta-kilit-self-update`), `tahta-kilit_0.11.0_all.deb` paketi ve 17/17 geçen test paketi.
* **`v0.10.3` (Önceki Geliştirme Sürümü — Etiket / Tag) — Commit `5427165`:** İdare paneline `GET /api/settings/board-key-status` durum rozeti, `📋 Kopyala` ve mevcut `BOARD_API_KEY` eşitleme butonu; tahta `SettingsOverlayWidget` içine `🔑 Tahta Anahtarı` kutusu eklendi.
* **`v0.10.2` (Önceki Geliştirme Sürümü — Etiket / Tag) — Commit `4f1c50b`:** `kilit_ekrani.py` `verify_pin()` içindeki `ogretmen_pin` (`1234`) geri dönüşü kaldırılarak `check_lockscreen_pin()` yalnızca RFC 6238 TOTP veya yerel yönetici şifresini kabul edecek şekilde sertleştirildi; `tahta-kilit_0.10.2_all.deb` ve `server/releases/` senkronize edildi.
* **`v0.10.1` (Önceki Geliştirme Sürümü — Etiket / Tag) — Commit `346f462`:** RFC 6238 HMAC-SHA256 TOTP hızlı tahta girişi için 4 haneye düşürüldü; `tahta-kilit_0.10.1_all.deb` ve `server/releases/` senkronize edildi; 16/16 test geçiyor.
* **`v0.10.0` (Önceki Geliştirme Sürümü — Etiket / Tag) — Commit `4bf1708`:** Faz 2 Güvenlik Sertleştirme (RFC 6238 gizli tohumlu TOTP, zaman damgalı imzalı QR + `REQUIRE_QR_FOR_UNLOCK`, `POST /api/bulk/provision-key` tek tıkla tahta anahtarı dağıtımı, Render `/api/client/version` & `/api/client/download` SHA-256 + HMAC imzalı güncelleme, `.zip` kaldırma + magic-bytes + `is_trusted_download_url`), `tahta-kilit_0.10.0_all.deb` paketi ve 16/16 geçen test paketi.
* **`v0.9.0` (Önceki Geliştirme Sürümü — Etiket / Tag) — Commit `2128bc4`:** Faz 1 Güvenlik Sertleştirme (`PBKDF2-HMAC-SHA256`, 4-32 karakter alfanümerik İdare şifresi, `TRUSTED_PROXY_COUNT` proxy-güvenli IP + global RateLimiter, `X-Teacher-Token` + yetkili `/api/boards`, DOM XSS temizliği, yerel `/vendor/html5-qrcode.min.js`, CSP, `/docs` gizleme, düz metin `teacher_pin` WS sızıntısı kesimi, WS bağlantı limiti, non-root Docker, `render.yaml` gizli temizliği), `tahta-kilit_0.9.0_all.deb` paketi ve 15/15 geçen test paketi.
* **`v0.8.0` (Önceki Geliştirme Sürümü — Etiket / Tag) — Commit `8f3c7ff`:** Kapsamlı Güvenlik Sertleştirme (`settings.json` ve `config.ini` SHA-256 hash, IP bazlı RateLimiter HTTP 429, 30 dk imzalı `X-Admin-Token` & logout iptali, `POST /api/boards/cleanup` koruması, `BOARD_API_KEY` WebSocket doğrulaması, `secrets.token_urlsafe(24)` dosya indirme, TOTP sekmesi `/api/teacher/verify` erişim kapısı, HTTP güvenlik başlıkları), `tahta-kilit_0.8.0_all.deb` paketi ve 14/14 geçen test paketi.
* **`v0.7.0` (Önceki Geliştirme Sürümü — Etiket / Tag) — Commit `03498e3`:** Mobil İdare paneli şifre kapısı (`POST /api/admin/verify`), İdareden Öğretmen/İdare PIN değiştirme ve canlı senkronizasyon (`POST /api/settings/pins`), sunucu yeniden başlatmasında ve istemci açılışında kalıcı Kurum Adı koruması (`school_name_custom` self-healing + çoklu `load_config()`), `tahta-kilit_0.7.0_all.deb` paketi ve 13/13 geçen test paketi.
* **`v0.6.0` (Önceki Geliştirme Sürümü — Etiket / Tag) — Commit `44d158c`:** Yönetici Masaüstüne Dosya Gönderme (`POST /api/files/send`, `GET /api/files/download/{file_id}`, `FileDownloadThread`, Türkçe `~/Masaüstü` desteği, çakışmasız kayıt ve opsiyonel otomatik açma), `tahta-kilit_0.6.0_all.deb` paketi ve 11/11 geçen test paketi.
* **`v0.5.0` (Önceki Geliştirme Sürümü — Etiket / Tag) — Commit `451ac31`:** Akıllı `🔴 Canlı İzle` (`720px`, Smart Diff, 3 dk kota koruması), çoklu `📺 Önizleme Duvarı` (`POST /api/boards/thumbnails`, `320px`), tıklanabilir bağlantılı duyurular ve masaüstü sabit kilit üstü kart (`DesktopAnnouncementWidget`), 1B alt çekmeceli 4 satırlık öğretmen ekranı, `tahta-kilit_0.5.0_all.deb` paketi ve 10/10 geçen test paketi.
* **`v0.4.0` (Önceki Geliştirme Sürümü — Etiket / Tag):** Sürüm numarası `0.x` serisine geçirildi; Merkezi Uzaktan Güncelleme (`/api/bulk/update`, `/api/board/update`), mobil panelde sürüm rozeti ve canlı güncelleme yüzdesi, kilit ekranında `UpdateProgressOverlayWidget` ve masaüstünde `DesktopUpdateBanner`, açılışta ve 30 dakikada bir otomatik arka plan sürüm kontrolü, `tahta-kilit_0.4.0_all.deb` paketi ve 9/9 geçen test paketi.
* **`v1.3.1` (Önceki Etiket / Tag) — Commit `3e4e367`:** Fiziksel MAC + DMI donanım parmak izi ile Klon İmaj Koruması (Anti-Cloning), `etap-57435795` kara liste temizliği, Ayarlar ekranında `"🔄 Kimliği Yenile"`, canlı ekran görüntüsü (`v1.3.0`), toplu müdür yönetimi (`v1.2.0`–`v1.3.0`) ve 8/8 geçen test paketi.
* **`v1.0.0-stable` (Etiket / Tag) & `stable-v1.0` (Dal / Branch):** Commit `ab744e0` — Kiosk güvenliği (`BypassWindowManagerHint`), dahili katmanlar (Ayarlar, Yönetici Çıkışı, Duyuru), fiziksel + dokunmatik klavye desteği, masaüstü açıkken müdür duyuru penceresi ve iOS/Android PWA mobil arayüzünün tam çalışır, test edilmiş ilk kararlı sürümü.
* **Yerel Yedek Arşivi:** `backups/etap-smart-lock-v1.0.0-stable.zip`
* **İlk Kararlı Sürüme Geri Dönme Komutu:** `git checkout v1.0.0-stable` veya `git reset --hard v1.0.0-stable`
