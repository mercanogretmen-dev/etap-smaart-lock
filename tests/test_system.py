"""
ETAP Akıllı Kilit & Mobil Yönetim Sistemi — Otomatik Test ve Doğrulama Paketi
"""

import os
import sys
import time
import asyncio
import unittest

if sys.platform == "win32":
    try:
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    except Exception:
        pass

from starlette.testclient import TestClient

# Sunucu dizinini sys.path'e ekle
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from server.main import app, manager, rate_limiter
import server.config as config


class TestEtapSmartLockSystem(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)
        rate_limiter.reset()
        # Her test öncesi bağlantı yöneticisini temizle
        manager.active_connections.clear()
        manager.board_status.clear()
        manager.board_last_seen.clear()
        manager.board_names.clear()
        manager.board_versions.clear()
        manager.board_update_msg.clear()
        manager.active_announcement = None
        manager.uploaded_files.clear()

    # -------------------------------------------------------------------------
    # 1. Statik Dosyalar (PWA Web Arayüzü) Testi
    # -------------------------------------------------------------------------
    def test_01_static_web_interface(self):
        """Mobil web arayüzünün (HTML, CSS, JS) başarıyla sunulduğunu doğrular."""
        res_index = self.client.get("/")
        self.assertEqual(res_index.status_code, 200)
        self.assertIn("Tahta Kilit", res_index.text)
        self.assertIn("/vendor/html5-qrcode.min.js", res_index.text)
        self.assertNotIn("unpkg.com", res_index.text)
        self.assertIn("selectedBoardTrigger", res_index.text)
        self.assertIn("boardPickerSheet", res_index.text)
        self.assertIn("teacherBoardGrid", res_index.text)
        self.assertIn("teacherPinToggleBtn", res_index.text)
        self.assertIn("btnToggleLiveWatch", res_index.text)
        self.assertIn("btnTogglePreviewWall", res_index.text)
        self.assertIn("adminFileInput", res_index.text)
        self.assertIn("btnSendFile", res_index.text)
        self.assertIn("adminLoginGate", res_index.text)
        self.assertIn("adminProtectedContent", res_index.text)
        self.assertIn("newTeacherPin", res_index.text)
        self.assertIn("newAdminPin", res_index.text)
        self.assertIn("btnUpdatePins", res_index.text)
        self.assertIn("offlinePinGate", res_index.text)
        self.assertIn("offlineTotpContent", res_index.text)
        self.assertIn("provisionBoardKey", res_index.text)
        self.assertIn("btnProvisionKey", res_index.text)
        self.assertIn("btnSyncExistingKey", res_index.text)
        self.assertIn("boardKeyStatusBadge", res_index.text)
        self.assertIn("v0.12.1", res_index.text)
        self.assertIn("pardusBoardModal", res_index.text)
        self.assertIn("pardusProgressBar", res_index.text)
        self.assertIn("remoteExecModal", res_index.text)
        self.assertEqual(res_index.headers.get("X-Content-Type-Options"), "nosniff")
        self.assertEqual(res_index.headers.get("X-Frame-Options"), "DENY")
        self.assertIn("default-src 'self'", res_index.headers.get("Content-Security-Policy", ""))
        self.assertNotIn("customBoardInput", res_index.text)
        self.assertNotIn("boardSelect", res_index.text)

        res_vendor = self.client.get("/vendor/html5-qrcode.min.js")
        self.assertEqual(res_vendor.status_code, 200)
        self.assertIn("Html5Qrcode", res_vendor.text)

        res_css = self.client.get("/style.css")
        self.assertEqual(res_css.status_code, 200)

        res_js = self.client.get("/app.js")
        self.assertEqual(res_js.status_code, 200)
        self.assertIn("fetchOnlineBoards", res_js.text)
        self.assertIn("openBoardPickerSheet", res_js.text)
        self.assertIn("selectTeacherBoard", res_js.text)
        self.assertIn("toggleLiveWatch", res_js.text)
        self.assertIn("togglePreviewWall", res_js.text)
        self.assertIn("sendFileToBoards", res_js.text)
        self.assertIn("verifyAdminLogin", res_js.text)
        self.assertIn("sendPinUpdate", res_js.text)
        self.assertIn("verifyOfflineTabAccess", res_js.text)
        self.assertIn("adminSessionToken", res_js.text)
        self.assertIn("provisionBoardKeyToAll", res_js.text)
        self.assertIn("computeTotpCode", res_js.text)
        self.assertNotIn("7919", res_js.text)

        # PWA Manifest & Service Worker & İkon testleri
        res_manifest = self.client.get("/manifest.json")
        self.assertEqual(res_manifest.status_code, 200)
        self.assertIn("Tahta Kilit", res_manifest.text)

        res_sw = self.client.get("/sw.js")
        self.assertEqual(res_sw.status_code, 200)
        self.assertIn("Service-Worker-Allowed", res_sw.headers)

        res_icon = self.client.get("/icons/icon-192.png")
        self.assertEqual(res_icon.status_code, 200)

    # -------------------------------------------------------------------------
    # 2. Yetkilendirme & Güvenlik PIN Kontrolleri Testi
    # -------------------------------------------------------------------------
    def test_02_auth_pin_validation(self):
        """Öğretmen ve Müdür PIN doğrulamalarının güvenliğini test eder."""
        # Hatalı öğretmen PIN'i ile kilit açma denemesi
        res = self.client.post("/api/unlock", json={"board_id": "9-A", "pin": "0000"})
        self.assertEqual(res.status_code, 401)
        self.assertIn("Hatalı Öğretmen PIN", res.json()["detail"])

        # Hatalı öğretmen PIN'i ile kilitleme denemesi
        res = self.client.post("/api/lock", json={"board_id": "9-A", "pin": "9999"})
        self.assertEqual(res.status_code, 401)

        # Doğru PIN ama çevrimdışı tahta
        res = self.client.post("/api/unlock", json={"board_id": "Bilinmeyen-Tahta", "pin": config.TEACHER_PIN})
        self.assertEqual(res.status_code, 404)
        self.assertIn("çevrimdışı", res.json()["detail"])

        # Hatalı idare/müdür PIN'i ile anons denemesi
        res = self.client.post("/api/broadcast", json={
            "admin_pin": "1234",  # Öğretmen PIN'i müdür anonsunda çalışmamalı
            "target": "all",
            "message": "Duyuru"
        })
        self.assertEqual(res.status_code, 401)
        self.assertIn("Hatalı Müdür/İdare Giriş Kodu", res.json()["detail"])

        # Boş duyuru metni engelleme
        res = self.client.post("/api/broadcast", json={
            "admin_pin": config.ADMIN_PIN,
            "target": "all",
            "message": "   "
        })
        self.assertEqual(res.status_code, 400)
        self.assertIn("boş olamaz", res.json()["detail"])

        # Tehlikeli URL şeması engelleme (javascript:, file:, data:)
        res = self.client.post("/api/broadcast", json={
            "admin_pin": config.ADMIN_PIN,
            "target": "all",
            "message": "Güvenlik testi",
            "link_url": "javascript:alert(1)"
        })
        self.assertEqual(res.status_code, 400)
        self.assertIn("Geçersiz bağlantı adresi", res.json()["detail"])

    # -------------------------------------------------------------------------
    # 3. Canlı WebSocket ve Tahta Kilit / Anons Akışı Testi
    # -------------------------------------------------------------------------
    def test_03_websocket_live_board_lifecycle(self):
        """Tahtanın canlı WebSocket bağlantısını, kilit açma/kapama ve anons akışını test eder."""
        board_id = "10-B"

        # Yetkisiz /api/boards erişimi reddedilmeli; geçerli öğretmen bileti ile açılmalı
        self.assertEqual(self.client.get("/api/boards").status_code, 401)
        teacher_tok = self.client.post("/api/teacher/verify", json={"pin": config.TEACHER_PIN}).json()["token"]
        t_headers = {"X-Teacher-Token": teacher_tok}

        # Henüz tahta bağlı değilken liste boş olmalı
        res = self.client.get("/api/boards", headers=t_headers)
        self.assertEqual(res.status_code, 200)
        self.assertEqual(len(res.json()["boards"]), 0)

        # Tahta WebSocket üzerinden sunucuya bağlanır
        with self.client.websocket_connect(f"/ws/board/{board_id}") as websocket:
            # 1. Hoş geldin mesajı kontrolü
            welcome_msg = websocket.receive_json()
            self.assertEqual(welcome_msg.get("action"), "welcome")
            self.assertEqual(welcome_msg.get("board_id"), board_id)

            # 2. Tahtalar listesinde çevrimiçi görünmeli
            res = self.client.get("/api/boards", headers=t_headers)
            boards = res.json()["boards"]
            self.assertEqual(len(boards), 1)
            self.assertEqual(boards[0]["id"], board_id)
            self.assertTrue(boards[0]["online"])
            self.assertEqual(boards[0]["status"], "locked")

            # 3. Öğretmen telefonundan kilit açma emri gönderir
            res_unlock = self.client.post("/api/unlock", json={
                "board_id": board_id,
                "pin": config.TEACHER_PIN
            })
            self.assertEqual(res_unlock.status_code, 200)
            self.assertTrue(res_unlock.json()["success"])

            # Tahtaya kilit açma emri anında düşmeli
            board_cmd = websocket.receive_json()
            self.assertEqual(board_cmd.get("action"), "unlock")
            self.assertEqual(board_cmd.get("by"), "teacher")

            # Tahta durumu 'unlocked' olarak güncellenmeli
            res = self.client.get("/api/boards", headers=t_headers)
            self.assertEqual(res.json()["boards"][0]["status"], "unlocked")

            # 4. Öğretmen telefonundan kilitleme emri gönderir
            res_lock = self.client.post("/api/lock", json={
                "board_id": board_id,
                "pin": config.TEACHER_PIN
            })
            self.assertEqual(res_lock.status_code, 200)

            # Tahtaya kilitle emri düşmeli
            board_cmd = websocket.receive_json()
            self.assertEqual(board_cmd.get("action"), "lock")

            # 5. Müdür bey duyuru yayını gönderir (Hedef: Belirli tahta)
            res_bc_single = self.client.post("/api/broadcast", json={
                "admin_pin": config.ADMIN_PIN,
                "target": board_id,
                "message": "Öğretmenler odasında toplantı vardır.",
                "duration_sec": 45
            })
            self.assertEqual(res_bc_single.status_code, 200)

            # Tahta anons mesajını almalı
            banner_cmd = websocket.receive_json()
            self.assertEqual(banner_cmd.get("action"), "banner_message")
            self.assertEqual(banner_cmd.get("message"), "Öğretmenler odasında toplantı vardır.")
            self.assertEqual(banner_cmd.get("duration_sec"), 45)

            # 6. Müdür bey tüm okula ('all') anons geçer (Bağlantı linki ile)
            res_bc_all = self.client.post("/api/broadcast", json={
                "admin_pin": config.ADMIN_PIN,
                "target": "all",
                "message": "İyi dersler dileriz.",
                "duration_sec": 30,
                "link_url": "https://eba.gov.tr",
                "link_label": "EBA'ya Git"
            })
            self.assertEqual(res_bc_all.status_code, 200)
            banner_all_cmd = websocket.receive_json()
            self.assertEqual(banner_all_cmd.get("action"), "banner_message")
            self.assertEqual(banner_all_cmd.get("message"), "İyi dersler dileriz.")
            self.assertEqual(banner_all_cmd.get("link_url"), "https://eba.gov.tr")
            self.assertEqual(banner_all_cmd.get("link_label"), "EBA'ya Git")

            # 6.1 Aktif duyuruları temizleme testi
            res_clear = self.client.post("/api/broadcast/clear", json={
                "admin_pin": config.ADMIN_PIN,
                "target": "all"
            })
            self.assertEqual(res_clear.status_code, 200)
            clear_cmd = websocket.receive_json()
            self.assertEqual(clear_cmd.get("action"), "clear_announcement")

            # 7. Tahtadan ping gönderilir -> pong yanıtı dönmeli
            websocket.send_json({"action": "ping"})
            pong_msg = websocket.receive_json()
            self.assertEqual(pong_msg.get("action"), "pong")

            # 7.1 Canlı isim güncelleme testi (WebSocket kesilmeden ad değiştirme)
            websocket.send_json({"action": "update_name", "name": "10-B Yeni Şube"})
            update_ack = websocket.receive_json()
            self.assertEqual(update_ack.get("action"), "name_updated")
            self.assertEqual(update_ack.get("name"), "10-B Yeni Şube")
            self.assertEqual(manager.board_names[board_id], "10-B Yeni Şube")

            # 8. Güç kapatma (Power off / Shutdown) testi
            res_power = self.client.post("/api/poweroff", json={
                "board_id": board_id,
                "pin": config.TEACHER_PIN
            })
            self.assertEqual(res_power.status_code, 200)
            power_cmd = websocket.receive_json()
            self.assertEqual(power_cmd.get("action"), "poweroff")

        # 9. WebSocket oturumu kapandıktan sonra tahta çevrimdışı görünmeli
        self.assertFalse(manager.is_connected(board_id))

        # 10. Çevrimdışı hayalet kayıtları temizleme testi
        res_cleanup = self.client.post("/api/boards/cleanup", json={"admin_pin": config.ADMIN_PIN})
        self.assertEqual(res_cleanup.status_code, 200)
        self.assertNotIn(board_id, manager.board_names)

    # -------------------------------------------------------------------------
    # 4. Çevrimdışı RFC 6238 HMAC-SHA256 TOTP Senkronizasyon Testi
    # -------------------------------------------------------------------------
    def test_04_totp_offline_algorithm_sync(self):
        """Sunucu ile tahta Python istemcisinin gizli tohumlu 4 haneli RFC 6238 HMAC-SHA256 TOTP kodunu birebir ürettiğini doğrular."""
        import importlib.util
        from server.main import generate_totp_code as srv_totp, verify_totp_code as srv_verify

        spec = importlib.util.spec_from_file_location(
            "kilit_ekrani_totp",
            os.path.join(PROJECT_ROOT, "client-tahta", "kilit_ekrani.py")
        )
        mod_kilit = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod_kilit)

        secret = "etap-test-totp-secret-2026"
        test_timestamps = [
            1730910000,
            1730910015,
            1730910029,
            1730910030,
            1730910059,
            1730910060,
            2000000000
        ]

        for ts in test_timestamps:
            s_code = srv_totp(secret, timestamp=ts)
            c_code = mod_kilit.generate_totp_code(secret, timestamp=ts)
            self.assertEqual(len(c_code), 4, f"TOTP 4 haneli olmalı: {c_code}")
            self.assertTrue(c_code.isdigit())
            self.assertEqual(s_code, c_code, f"Sunucu ve tahta TOTP eşleşmedi! ts: {ts}")
            self.assertTrue(mod_kilit.verify_totp_code(s_code, secret, timestamp=ts))
            self.assertTrue(srv_verify(c_code, secret, timestamp=ts))

        # Aynı 30 sn penceresinde aynı kod üretilmeli
        base_t = 1730910000
        self.assertEqual(srv_totp(secret, timestamp=base_t), srv_totp(secret, timestamp=base_t + 25))
        # ±30 sn saat sapması toleransı çalışmalı
        self.assertTrue(mod_kilit.verify_totp_code(srv_totp(secret, timestamp=base_t), secret, timestamp=base_t + 30, window=1))
        # Farklı tohumla aynı zaman diliminde farklı kod üretilmeli
        self.assertNotEqual(srv_totp(secret, timestamp=base_t), srv_totp("farkli-tohum", timestamp=base_t))

    def test_05_single_instance_lock(self):
        """QLockFile mekanizmasının çift oturum açılışını engellediğini doğrular."""
        import tempfile
        from PyQt6.QtCore import QLockFile

        lock_path = os.path.join(tempfile.gettempdir(), "tahta_kilit_unittest.lock")
        if os.path.exists(lock_path):
            try:
                os.remove(lock_path)
            except Exception:
                pass

        lock1 = QLockFile(lock_path)
        lock1.setStaleLockTime(5000)
        self.assertTrue(lock1.tryLock(100), "Birinci kilit başarıyla alınmalı")

        # İkinci kopya kilidi alamamalı (çift açılış engeli)
        lock2 = QLockFile(lock_path)
        lock2.setStaleLockTime(5000)
        self.assertFalse(lock2.tryLock(50), "İkinci kilit engellenmeli!")

        # Birinci kilit bırakıldığında ikinci kopya alabilmeli
        lock1.unlock()
        self.assertTrue(lock2.tryLock(100), "İlk kilit serbest kaldığında yeni kilit alınabilmeli")
        lock2.unlock()

    # -------------------------------------------------------------------------
    # 6. Merkezi Kurum/Okul Adı Yönetimi ve Canlı Yayın Testi
    # -------------------------------------------------------------------------
    def test_06_centralized_school_settings(self):
        """Telefondan okul adının değiştirilip bağlı tüm tahtalara yayınlandığını test eder."""
        # 1. Mevcut okul adını çekme
        res_get = self.client.get("/api/settings/school")
        self.assertEqual(res_get.status_code, 200)
        self.assertIn("school_name", res_get.json())

        # 2. Yetkisiz istek denemesi
        res_unauth = self.client.post("/api/settings/school", json={
            "admin_pin": "wrong_pin",
            "school_name": "Test Anadolu Lisesi"
        })
        self.assertEqual(res_unauth.status_code, 401)

        # 3. Boş okul adı denemesi
        res_empty = self.client.post("/api/settings/school", json={
            "admin_pin": config.ADMIN_PIN,
            "school_name": "   "
        })
        self.assertEqual(res_empty.status_code, 400)

        # 4. Canlı tahta bağlıyken güncelleme ve yayın kontrolü
        board_id = "11-C"
        with self.client.websocket_connect(f"/ws/board/{board_id}") as websocket:
            # Hoş geldin mesajı içinde okul adı gelmeli
            welcome = websocket.receive_json()
            self.assertEqual(welcome.get("action"), "welcome")
            self.assertIn("school_name", welcome)

            # İdare telefondan okul adını günceller
            new_name = "ŞEHİT AHMET ALAN ANADOLU LİSESİ"
            res_update = self.client.post("/api/settings/school", json={
                "admin_pin": config.ADMIN_PIN,
                "school_name": new_name
            })
            self.assertEqual(res_update.status_code, 200)
            self.assertEqual(res_update.json()["school_name"], new_name)

            # Tahtaya WebSocket'ten update_school_name emri düşmeli
            ws_school_msg = websocket.receive_json()
            self.assertEqual(ws_school_msg.get("action"), "update_school_name")
            self.assertEqual(ws_school_msg.get("school_name"), new_name)

            # Tekrar GET yapıldığında yeni ad dönmeli
            res_after = self.client.get("/api/settings/school")
            self.assertEqual(res_after.json()["school_name"], new_name)

    # -------------------------------------------------------------------------
    # 7. Toplu Yönetim (Bulk Lock/Unlock/Poweroff) ve Canlı Ekran Görüntüsü Testi
    # -------------------------------------------------------------------------
    def test_07_bulk_actions_and_live_screenshot(self):
        """Müdür panelinden toplu kilit/kapatma ve canlı ekran görüntüsü akışını doğrular."""
        # 1. Yetkisiz toplu kilit denemesi
        res_unauth = self.client.post("/api/bulk/lock", json={"admin_pin": "wrong"})
        self.assertEqual(res_unauth.status_code, 401)

        # 2. İki tahta canlı bağlanır (9-A ve 10-A)
        with self.client.websocket_connect("/ws/board/9-A") as ws1:
            ws1.receive_json()  # welcome
            with self.client.websocket_connect("/ws/board/10-A") as ws2:
                ws2.receive_json()  # welcome

                # 3. Toplu Kilitleme
                res_bulk_lock = self.client.post("/api/bulk/lock", json={"admin_pin": config.ADMIN_PIN})
                self.assertEqual(res_bulk_lock.status_code, 200)
                self.assertEqual(res_bulk_lock.json()["count"], 2)

                cmd1 = ws1.receive_json()
                cmd2 = ws2.receive_json()
                self.assertEqual(cmd1.get("action"), "lock")
                self.assertEqual(cmd2.get("action"), "lock")

                # 4. Toplu Kilit Açma
                res_bulk_unlock = self.client.post("/api/bulk/unlock", json={"admin_pin": config.ADMIN_PIN})
                self.assertEqual(res_bulk_unlock.status_code, 200)
                self.assertEqual(res_bulk_unlock.json()["count"], 2)

                cmd1 = ws1.receive_json()
                cmd2 = ws2.receive_json()
                self.assertEqual(cmd1.get("action"), "unlock")
                self.assertEqual(cmd2.get("action"), "unlock")

                # 5. Toplu Kapatma (Poweroff)
                res_bulk_power = self.client.post("/api/bulk/poweroff", json={"admin_pin": config.ADMIN_PIN})
                self.assertEqual(res_bulk_power.status_code, 200)
                self.assertEqual(res_bulk_power.json()["count"], 2)

                cmd1 = ws1.receive_json()
                cmd2 = ws2.receive_json()
                self.assertEqual(cmd1.get("action"), "poweroff")
                self.assertEqual(cmd2.get("action"), "poweroff")

                # 6. Canlı Ekran Görüntüsü Alma Testi
                # Çevrimdışı tahta için 404 dönmeli
                res_shot_offline = self.client.post("/api/board/screenshot", json={
                    "admin_pin": config.ADMIN_PIN,
                    "board_id": "Bilinmeyen-Tahta"
                })
                self.assertEqual(res_shot_offline.status_code, 404)

                # Canlı bağlı 9-A tahtası için ekran görüntüsü isteği
                orig_send = manager.send_to_board
                async def mock_send_with_screenshot_reply(b_id, msg):
                    if msg.get("action") == "take_screenshot":
                        req_id = msg.get("request_id")
                        fut = manager.pending_screenshots.get(req_id)
                        if fut and not fut.done():
                            fut.set_result({
                                "action": "screenshot_response",
                                "request_id": req_id,
                                "image": "data:image/jpeg;base64,/9j/4AAQSkZJRg==",
                                "timestamp": time.time()
                            })
                    return await orig_send(b_id, msg)

                manager.send_to_board = mock_send_with_screenshot_reply
                try:
                    res_shot = self.client.post("/api/board/screenshot", json={
                        "admin_pin": config.ADMIN_PIN,
                        "board_id": "9-A"
                    })
                    self.assertEqual(res_shot.status_code, 200)
                    self.assertTrue(res_shot.json()["success"])
                    self.assertEqual(res_shot.json()["board_id"], "9-A")
                    self.assertIn("data:image/jpeg;base64", res_shot.json()["image"])
                finally:
                    manager.send_to_board = orig_send

    # -------------------------------------------------------------------------
    # 8. Donanım Parmak İzi & Klon Koruma (Anti-Cloning) Testi
    # -------------------------------------------------------------------------
    def test_08_hardware_id_generation_and_anti_clone(self):
        """Klon imajlarda benzersiz ID üretimini ve çakışma korumasını doğrular."""
        import configparser
        import importlib.util

        spec = importlib.util.spec_from_file_location(
            "kilit_ekrani",
            os.path.join(PROJECT_ROOT, "client-tahta", "kilit_ekrani.py")
        )
        mod_kilit = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod_kilit)

        # Test esnasında yerel disk dosyalarını kirletmemek için save_config'i mock'la
        orig_save = mod_kilit.save_config
        mod_kilit.save_config = lambda c: True

        try:
            get_hardware_fingerprint_info = mod_kilit.get_hardware_fingerprint_info
            get_device_id = mod_kilit.get_device_id
            BLACKLISTED_DEVICE_IDS = mod_kilit.BLACKLISTED_DEVICE_IDS

            # 1. Donanım parmak izi fonksiyonu format kontrolü
            curr_id, elements, sig_hash = get_hardware_fingerprint_info()
            self.assertTrue(curr_id.startswith("etap-"))
            self.assertEqual(len(curr_id), 13)  # 'etap-' (5) + 8 hex hanesi
            self.assertTrue(len(elements) > 0)
            self.assertEqual(len(sig_hash), 64)

            # 2. Kara listedeki 'etap-57435795' kimliğinin otomatik temizlenmesi
            cfg_blacklisted = configparser.ConfigParser()
            cfg_blacklisted.add_section("GENEL")
            cfg_blacklisted.set("GENEL", "cihaz_id", "etap-57435795")
            clean_id = get_device_id(cfg_blacklisted)
            self.assertNotIn(clean_id, BLACKLISTED_DEVICE_IDS)
            self.assertEqual(clean_id, curr_id)
            self.assertEqual(cfg_blacklisted.get("GENEL", "cihaz_id"), curr_id)
            self.assertTrue(len(cfg_blacklisted.get("GENEL", "hardware_elements")) > 0)

            # 3. Aynı tahtada kalıcılık (Değişmeme) testi
            persisted_id = get_device_id(cfg_blacklisted)
            self.assertEqual(persisted_id, clean_id)

            # 4. Klonlama tespiti (Başka bir fiziksel tahtadan alınan imaj)
            cfg_cloned = configparser.ConfigParser()
            cfg_cloned.add_section("GENEL")
            cfg_cloned.set("GENEL", "cihaz_id", "etap-aabbccdd")
            cfg_cloned.set("GENEL", "hardware_elements", "MAC:eth0:00:11:22:33:44:55,DMI:FAKE-OTHER-BOARD")

            healed_id = get_device_id(cfg_cloned)
            self.assertNotEqual(healed_id, "etap-aabbccdd", "Klon imaj eski tahtanın ID'sini taşımamalı!")
            self.assertEqual(healed_id, curr_id, "Klon imaj bu tahtanın kendi donanım ID'sini almalı!")
            self.assertEqual(cfg_cloned.get("GENEL", "cihaz_id"), curr_id)
        finally:
            mod_kilit.save_config = orig_save

    # -------------------------------------------------------------------------
    # 9. Merkezi Uzaktan Güncelleme & Sürüm Karşılaştırma Testi (v0.4.0)
    # -------------------------------------------------------------------------
    def test_09_remote_and_bulk_update_api(self):
        """Tekli ve toplu uzaktan güncelleme uç noktalarını, sürüm bilgisini ve sürüm karşılaştırmayı test eder."""
        import importlib.util

        # 1. İstemci sürüm karşılaştırma fonksiyonlarını doğrula (0.x geliştirme serisi)
        spec = importlib.util.spec_from_file_location(
            "kilit_ekrani_v04",
            os.path.join(PROJECT_ROOT, "client-tahta", "kilit_ekrani.py")
        )
        mod_kilit = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod_kilit)

        self.assertEqual(mod_kilit.parse_version_tuple("v0.4.0"), (0, 4, 0))
        self.assertTrue(mod_kilit.is_newer_version("v0.4.0", "v0.3.1"))
        self.assertTrue(mod_kilit.is_newer_version("v0.5.0", "v0.4.0"))
        self.assertTrue(mod_kilit.is_newer_version("v0.10.0", "v0.4.0"))
        self.assertFalse(mod_kilit.is_newer_version("v0.4.0", "v0.4.0"))
        self.assertFalse(mod_kilit.is_newer_version("v0.3.1", "v0.4.0"))

        # 2. Hatalı PIN ile toplu ve tekli güncelleme 401 dönmeli
        res_unauth_bulk = self.client.post("/api/bulk/update", json={"admin_pin": "0000"})
        self.assertEqual(res_unauth_bulk.status_code, 401)
        res_unauth_single = self.client.post("/api/board/update", json={"board_id": "9-A", "admin_pin": "0000"})
        self.assertEqual(res_unauth_single.status_code, 401)

        # Çevrimdışı tahta için tekli güncelleme 404 dönmeli
        res_offline = self.client.post("/api/board/update", json={"board_id": "Yok-Tahta", "admin_pin": config.ADMIN_PIN})
        self.assertEqual(res_offline.status_code, 404)

        # 3. İki tahta WebSocket üzerinden sürüm bilgisiyle bağlanır
        with self.client.websocket_connect("/ws/board/etap-upd-1?name=9-A&version=v0.3.1") as ws1:
            ws1.receive_json()  # welcome
            with self.client.websocket_connect("/ws/board/etap-upd-2?name=10-B&version=v0.4.0") as ws2:
                ws2.receive_json()  # welcome

                admin_tok = self.client.post("/api/admin/verify", json={"admin_pin": config.ADMIN_PIN}).json()["token"]
                a_headers = {"X-Admin-Token": admin_tok}

                # Tahta listesinde sürüm bilgileri dönmeli
                res_boards = self.client.get("/api/boards", headers=a_headers)
                self.assertEqual(res_boards.status_code, 200)
                boards_map = {b["id"]: b for b in res_boards.json()["boards"]}
                self.assertEqual(boards_map["etap-upd-1"]["version"], "v0.3.1")
                self.assertEqual(boards_map["etap-upd-2"]["version"], "v0.4.0")

                # Toplu güncelleme komutu
                res_bulk = self.client.post("/api/bulk/update", json={"admin_pin": config.ADMIN_PIN})
                self.assertEqual(res_bulk.status_code, 200)
                self.assertTrue(res_bulk.json()["success"])
                self.assertEqual(res_bulk.json()["count"], 2)

                cmd1 = ws1.receive_json()
                cmd2 = ws2.receive_json()
                self.assertEqual(cmd1.get("action"), "update_client")
                self.assertEqual(cmd2.get("action"), "update_client")

                # İstemci canlı ilerleme bildirimi gönderir -> /api/boards'a yansımalı
                ws1.send_json({
                    "action": "status_update",
                    "status": "updating",
                    "detail": "%50 - Yeni sürüm kodları indiriliyor...",
                    "version": "v0.3.1"
                })
                res_updating = self.client.get("/api/boards", headers=a_headers)
                upd_map = {b["id"]: b for b in res_updating.json()["boards"]}
                self.assertEqual(upd_map["etap-upd-1"]["status"], "updating")
                self.assertEqual(upd_map["etap-upd-1"]["update_msg"], "%50 - Yeni sürüm kodları indiriliyor...")

                # Tekli tahta güncelleme komutu ('9-A' sınıf adına göre)
                res_single = self.client.post("/api/board/update", json={
                    "board_id": "9-A",
                    "admin_pin": config.ADMIN_PIN
                })
                self.assertEqual(res_single.status_code, 200)
                self.assertEqual(res_single.json()["board_id"], "etap-upd-1")
                cmd_single = ws1.receive_json()
                self.assertEqual(cmd_single.get("action"), "update_client")

    # -------------------------------------------------------------------------
    # 10. Akıllı Canlı İzleme (Smart Diff), Önizleme Duvarı & Sürüm Uyumu (v0.5.0)
    # -------------------------------------------------------------------------
    def test_10_live_watch_diff_and_thumbnails_wall(self):
        """Yöntem 1 (Smart Diff), Yöntem 2 (/api/boards/thumbnails) ve v0.5.0 sürüm uyumunu test eder."""
        import importlib.util
        import json as _json

        # 1. Hatalı PIN ile /api/boards/thumbnails 401 dönmeli
        res_unauth = self.client.post("/api/boards/thumbnails", json={"admin_pin": "0000"})
        self.assertEqual(res_unauth.status_code, 401)

        # 2. 2 bağlı tahta ile Smart Diff & Toplu Thumbnail testleri
        orig_send = manager.send_to_board

        async def mock_send_smart_frames(b_id, msg):
            if msg.get("action") == "take_screenshot":
                req_id = msg.get("request_id")
                fut = manager.pending_screenshots.get(req_id)
                if fut and not fut.done():
                    last_h = msg.get("last_hash", "")
                    if last_h == "abc123" or (b_id == "t1" and last_h == "h1"):
                        fut.set_result({
                            "action": "screenshot_response",
                            "request_id": req_id,
                            "image": "",
                            "frame_hash": last_h,
                            "unchanged": True,
                            "timestamp": time.time(),
                        })
                    else:
                        fut.set_result({
                            "action": "screenshot_response",
                            "request_id": req_id,
                            "image": "data:image/jpeg;base64,/9j/liveframe",
                            "frame_hash": f"hash_{b_id}",
                            "unchanged": False,
                            "timestamp": time.time(),
                        })
            return await orig_send(b_id, msg)

        with self.client.websocket_connect("/ws/board/t1?name=9-A&version=v0.5.0") as ws1:
            ws1.receive_json()  # welcome
            with self.client.websocket_connect("/ws/board/t2?name=10-B&version=v0.5.0") as ws2:
                ws2.receive_json()  # welcome
                manager.send_to_board = mock_send_smart_frames
                try:
                    # A) Yöntem 1 Smart Diff testi (width=720, quality=55, last_hash="abc123")
                    res_diff = self.client.post("/api/board/screenshot", json={
                        "admin_pin": config.ADMIN_PIN,
                        "board_id": "t1",
                        "width": 720,
                        "quality": 55,
                        "last_hash": "abc123",
                    })
                    self.assertEqual(res_diff.status_code, 200)
                    diff_data = res_diff.json()
                    self.assertTrue(diff_data["success"])
                    self.assertTrue(diff_data["unchanged"])
                    self.assertEqual(diff_data["frame_hash"], "abc123")
                    self.assertEqual(diff_data["image"], "")

                    ws1_cmd = ws1.receive_json()
                    self.assertEqual(ws1_cmd.get("action"), "take_screenshot")
                    self.assertEqual(ws1_cmd.get("width"), 720)
                    self.assertEqual(ws1_cmd.get("quality"), 55)
                    self.assertEqual(ws1_cmd.get("last_hash"), "abc123")

                    # B) Yöntem 2 Toplu Önizleme Duvarı testi (t1 unchanged, t2 yeni kare)
                    res_wall = self.client.post("/api/boards/thumbnails", json={
                        "admin_pin": config.ADMIN_PIN,
                        "width": 320,
                        "quality": 40,
                        "hashes": {"t1": "h1"},
                    })
                    self.assertEqual(res_wall.status_code, 200)
                    wall_data = res_wall.json()
                    self.assertTrue(wall_data["success"])
                    self.assertEqual(wall_data["count"], 2)
                    self.assertTrue(wall_data["thumbnails"]["t1"]["unchanged"])
                    self.assertEqual(wall_data["thumbnails"]["t1"]["image"], "")
                    self.assertFalse(wall_data["thumbnails"]["t2"]["unchanged"])
                    self.assertTrue(wall_data["thumbnails"]["t2"]["image"].startswith("data:image/jpeg;base64,"))

                    w_cmd1 = ws1.receive_json()
                    w_cmd2 = ws2.receive_json()
                    self.assertEqual(w_cmd1.get("width"), 320)
                    self.assertEqual(w_cmd1.get("quality"), 40)
                    self.assertEqual(w_cmd2.get("width"), 320)
                    self.assertEqual(w_cmd2.get("quality"), 40)
                finally:
                    manager.send_to_board = orig_send

        # 3. version.json ve istemci APP_VERSION uyumu (v0.12.1)
        with open(os.path.join(PROJECT_ROOT, "version.json"), "r", encoding="utf-8") as vf:
            ver_json = _json.load(vf)
        self.assertEqual(ver_json.get("version"), "v0.12.1")

        spec = importlib.util.spec_from_file_location(
            "kilit_ekrani_v012",
            os.path.join(PROJECT_ROOT, "client-tahta", "kilit_ekrani.py")
        )
        mod_kilit = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod_kilit)
        self.assertEqual(mod_kilit.APP_VERSION, "v0.12.1")
        self.assertEqual(ver_json.get("version"), mod_kilit.APP_VERSION)

    # -------------------------------------------------------------------------
    # 11. Yönetici Panelinden Tahta Masaüstüne Dosya Gönderme Testi (v0.6.0)
    # -------------------------------------------------------------------------
    def test_11_admin_file_push_to_desktop(self):
        """Yönetici dosya yükleme (POST /api/files/send), indirme (GET /api/files/download/{id}) ve istemci yardımcılarının güvenliğini test eder."""
        import importlib.util
        import tempfile
        import shutil

        # 1. Hatalı PIN ile 401 dönmeli
        res_unauth = self.client.post(
            "/api/files/send",
            data={"admin_pin": "0000", "target": "all", "open_after": "false"},
            files={"file": ("ders.pdf", b"%PDF-1.4", "application/pdf")},
        )
        self.assertEqual(res_unauth.status_code, 401)

        # 2. Çevrimdışı tekil hedef için 404 dönmeli
        res_offline = self.client.post(
            "/api/files/send",
            data={"admin_pin": config.ADMIN_PIN, "target": "Yok-Tahta", "open_after": "false"},
            files={"file": ("ders.pdf", b"%PDF-1.4", "application/pdf")},
        )
        self.assertEqual(res_offline.status_code, 404)

        uploaded_id = None
        pdf_bytes = b"%PDF-1.4\n1 0 obj << /Type /Catalog >> endobj\n%%EOF"
        try:
            with self.client.websocket_connect("/ws/board/file-b1?name=9-A&version=v0.6.0") as ws:
                ws.receive_json()  # welcome

                # 3. Yasaklı uzantı (.exe) 400 ile engellenmeli
                res_bad_ext = self.client.post(
                    "/api/files/send",
                    data={"admin_pin": config.ADMIN_PIN, "target": "9-A", "open_after": "false"},
                    files={"file": ("zararli.exe", b"MZ...", "application/octet-stream")},
                )
                self.assertEqual(res_bad_ext.status_code, 400)
                self.assertIn("Desteklenmeyen dosya türü", res_bad_ext.json()["detail"])

                # 4. Geçerli PDF yükleme + open_after=true
                res_ok = self.client.post(
                    "/api/files/send",
                    data={"admin_pin": config.ADMIN_PIN, "target": "9-A", "open_after": "true"},
                    files={"file": ("sinav_programi.pdf", pdf_bytes, "application/pdf")},
                )
                self.assertEqual(res_ok.status_code, 200)
                payload = res_ok.json()
                self.assertTrue(payload["success"])
                self.assertEqual(payload["filename"], "sinav_programi.pdf")
                self.assertEqual(payload["size_bytes"], len(pdf_bytes))
                self.assertEqual(payload["count"], 1)
                uploaded_id = payload["file_id"]

                # Tahta WebSocket bildirimini almalı
                file_cmd = ws.receive_json()
                self.assertEqual(file_cmd.get("action"), "receive_file")
                self.assertEqual(file_cmd.get("file_id"), uploaded_id)
                self.assertEqual(file_cmd.get("filename"), "sinav_programi.pdf")
                self.assertEqual(file_cmd.get("download_path"), f"/api/files/download/{uploaded_id}")
                self.assertIs(file_cmd.get("open_after"), True)

                # Tahta GET indirme uç noktasından birebir aynı baytları çekebilmeli
                res_dl = self.client.get(file_cmd["download_path"])
                self.assertEqual(res_dl.status_code, 200)
                self.assertEqual(res_dl.content, pdf_bytes)
        finally:
            if uploaded_id and uploaded_id in manager.uploaded_files:
                info = manager.uploaded_files.pop(uploaded_id, None)
                if info and info.get("path") and os.path.isfile(info["path"]):
                    try:
                        os.remove(info["path"])
                    except Exception:
                        pass

        # 5. İstemci yardımcıları doğrulaması
        spec = importlib.util.spec_from_file_location(
            "kilit_ekrani_v012_file",
            os.path.join(PROJECT_ROOT, "client-tahta", "kilit_ekrani.py")
        )
        mod_kilit = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod_kilit)
        self.assertEqual(mod_kilit.APP_VERSION, "v0.12.1")
        self.assertEqual(
            mod_kilit.derive_http_base_url("wss://etap-smaart-lock.onrender.com/ws/board/"),
            "https://etap-smaart-lock.onrender.com"
        )
        self.assertEqual(
            mod_kilit.derive_http_base_url("ws://192.168.1.25:8000/ws/board"),
            "http://192.168.1.25:8000"
        )

        tmp_desk = tempfile.mkdtemp(prefix="etap_desk_")
        try:
            p1 = mod_kilit.resolve_unique_desktop_path(tmp_desk, "../ders.pdf")
            self.assertEqual(os.path.basename(p1), "ders.pdf")
            with open(p1, "wb") as f:
                f.write(b"1")
            p2 = mod_kilit.resolve_unique_desktop_path(tmp_desk, "ders.pdf")
            self.assertEqual(os.path.basename(p2), "ders (1).pdf")
        finally:
            shutil.rmtree(tmp_desk, ignore_errors=True)

    # -------------------------------------------------------------------------
    # 12. İdare Giriş Doğrulama & İdareden PIN Değiştirme Testi (v0.7.0)
    # -------------------------------------------------------------------------
    def test_12_admin_verify_and_pin_update(self):
        """POST /api/admin/verify ve POST /api/settings/pins uç noktalarını canlı WebSocket senkronizasyonuyla test eder."""
        from server.main import DEFAULT_SCHOOL_NAME

        orig_teacher_pin = config.TEACHER_PIN
        orig_admin_pin = config.ADMIN_PIN
        orig_school_name = manager.school_name
        orig_school_custom = manager.school_name_custom
        orig_tp_custom = manager.teacher_pin_custom
        orig_ap_custom = manager.admin_pin_custom
        orig_tp_hash = manager.teacher_pin_hash
        orig_ap_hash = manager.admin_pin_hash

        try:
            # 1. İdare giriş kapısı doğrulaması
            res_bad = self.client.post("/api/admin/verify", json={"admin_pin": "0000"})
            self.assertEqual(res_bad.status_code, 401)
            self.assertIn("Hatalı Müdür/İdare Giriş Kodu", res_bad.json()["detail"])

            res_ok = self.client.post("/api/admin/verify", json={"admin_pin": orig_admin_pin})
            self.assertEqual(res_ok.status_code, 200)
            self.assertTrue(res_ok.json()["success"])
            self.assertTrue(res_ok.json().get("token"))

            # 2. PIN değiştirme validasyonları
            res_unauth = self.client.post("/api/settings/pins", json={
                "current_admin_pin": "0000",
                "new_teacher_pin": "5678"
            })
            self.assertEqual(res_unauth.status_code, 401)

            res_empty = self.client.post("/api/settings/pins", json={
                "current_admin_pin": orig_admin_pin
            })
            self.assertEqual(res_empty.status_code, 400)

            res_invalid = self.client.post("/api/settings/pins", json={
                "current_admin_pin": orig_admin_pin,
                "new_teacher_pin": "ab1"
            })
            self.assertEqual(res_invalid.status_code, 400)

            # 3. Canlı tahta bağlıyken Öğretmen + İdare PIN güncellemesi
            with self.client.websocket_connect("/ws/board/pin-b1?name=12-A&version=v0.8.0") as ws1:
                welcome1 = ws1.receive_json()
                self.assertEqual(welcome1.get("action"), "welcome")
                self.assertIn("teacher_pin_custom", welcome1)
                self.assertIn("school_name_custom", welcome1)

                res_upd = self.client.post("/api/settings/pins", json={
                    "current_admin_pin": orig_admin_pin,
                    "new_teacher_pin": "5678",
                    "new_admin_pin": "8888"
                })
                self.assertEqual(res_upd.status_code, 200)
                upd_data = res_upd.json()
                self.assertTrue(upd_data["success"])
                self.assertTrue(upd_data["teacher_pin_updated"])
                self.assertTrue(upd_data["admin_pin_updated"])
                self.assertEqual(upd_data["boards_synced"], 1)
                self.assertTrue(upd_data.get("token"))

                # Tahta WebSocket üzerinden yeni Öğretmen PIN bildirimini almalı
                pin_cmd = ws1.receive_json()
                self.assertEqual(pin_cmd.get("action"), "update_teacher_pin")
                self.assertEqual(pin_cmd.get("teacher_pin"), "5678")

                # Eski şifreler reddedilmeli, yeniler kabul edilmeli
                self.assertEqual(
                    self.client.post("/api/unlock", json={"board_id": "12-A", "pin": orig_teacher_pin}).status_code,
                    401
                )
                res_unlock_new = self.client.post("/api/unlock", json={"board_id": "12-A", "pin": "5678"})
                self.assertEqual(res_unlock_new.status_code, 200)
                self.assertEqual(ws1.receive_json().get("action"), "unlock")

                self.assertEqual(
                    self.client.post("/api/admin/verify", json={"admin_pin": orig_admin_pin}).status_code,
                    401
                )
                self.assertEqual(
                    self.client.post("/api/admin/verify", json={"admin_pin": "8888"}).status_code,
                    200
                )

                # Kalıcılık kontrolü (manager.load_settings simülasyonu — hash üzerinden doğrulanmalı)
                config.TEACHER_PIN = "0000"
                config.ADMIN_PIN = "0000"
                manager.teacher_pin_hash = ""
                manager.admin_pin_hash = ""
                manager.load_settings()
                self.assertTrue(manager.check_teacher_pin("5678"))
                self.assertTrue(manager.check_admin_pin("8888"))
                self.assertFalse(manager.check_teacher_pin("0000"))
                self.assertFalse(manager.check_admin_pin("0000"))

                # Test amacıyla PIN RAM durumu:
                # 1) BOARD_API_KEY boşken düz metin teacher_pin sızmamalı
                config.TEACHER_PIN = "5678"
                with self.client.websocket_connect("/ws/board/pin-b2?name=12-B&version=v0.9.0") as ws2:
                    welcome2 = ws2.receive_json()
                    self.assertEqual(welcome2.get("teacher_pin"), "")
                    self.assertIs(welcome2.get("teacher_pin_custom"), True)

                # 2) BOARD_API_KEY ile doğrulanmış tahtada ise senkronize edilmeli
                orig_bkey = config.BOARD_API_KEY
                config.BOARD_API_KEY = "sync-key-test"
                try:
                    with self.client.websocket_connect("/ws/board/pin-b3?name=12-C&version=v0.9.0&key=sync-key-test") as ws3:
                        welcome3 = ws3.receive_json()
                        self.assertEqual(welcome3.get("teacher_pin"), "5678")
                        self.assertIs(welcome3.get("teacher_pin_custom"), True)
                finally:
                    config.BOARD_API_KEY = orig_bkey
        finally:
            config.TEACHER_PIN = orig_teacher_pin
            config.ADMIN_PIN = orig_admin_pin
            manager.school_name = orig_school_name if orig_school_name else DEFAULT_SCHOOL_NAME
            manager.school_name_custom = orig_school_custom
            manager.teacher_pin_custom = orig_tp_custom
            manager.admin_pin_custom = orig_ap_custom
            manager.teacher_pin_hash = orig_tp_hash
            manager.admin_pin_hash = orig_ap_hash
            manager.save_settings()
            rate_limiter.reset()

    # -------------------------------------------------------------------------
    # 13. Kurum Adının Sunucu Yeniden Başlangıcında & İstemcide Kalıcılığı (v0.7.0)
    # -------------------------------------------------------------------------
    def test_13_school_name_persistence_across_restart(self):
        """Sunucu varsayılan kurum adıyla yeniden başlasa dahi tahtadaki özel kurum adının sıfırlanmadığını doğrular."""
        import importlib.util
        import json as _json
        import shutil
        import tempfile
        from server.main import DEFAULT_SCHOOL_NAME, SETTINGS_FILE

        orig_school_name = manager.school_name
        orig_school_custom = manager.school_name_custom
        orig_tp_custom = manager.teacher_pin_custom
        orig_ap_custom = manager.admin_pin_custom

        try:
            # 1. Sunucunun Render uykusu / temiz kurulum sonrası varsayılan kurum adıyla açılmasını simüle et
            with open(SETTINGS_FILE, "w", encoding="utf-8") as sf:
                _json.dump({"school_name": DEFAULT_SCHOOL_NAME}, sf, ensure_ascii=False, indent=2)
            manager.load_settings()
            self.assertEqual(manager.school_name, DEFAULT_SCHOOL_NAME)
            self.assertFalse(manager.school_name_custom)

            # 2. Daha önce özel kurum adı kaydedilmiş bir tahta bağlandığında sunucu kendini iyileştirmeli
            custom_school = "Atatürk Anadolu Lisesi"
            with self.client.websocket_connect(
                f"/ws/board/school-b1?name=9-B&version=v0.7.0&school_name={custom_school}"
            ) as ws1:
                welcome1 = ws1.receive_json()
                self.assertEqual(welcome1.get("action"), "welcome")
                self.assertEqual(welcome1.get("school_name"), custom_school)
                self.assertIs(welcome1.get("school_name_custom"), True)
                self.assertEqual(manager.school_name, custom_school)
                self.assertTrue(manager.school_name_custom)

                res_school = self.client.get("/api/settings/school")
                self.assertEqual(res_school.status_code, 200)
                self.assertEqual(res_school.json()["school_name"], custom_school)

                # İkinci tahta (henüz kendi adı varsayılan olsa bile) iyileştirilen gerçek adı almalı
                with self.client.websocket_connect("/ws/board/school-b2?name=9-C&version=v0.7.0") as ws2:
                    welcome2 = ws2.receive_json()
                    self.assertEqual(welcome2.get("school_name"), custom_school)
                    self.assertIs(welcome2.get("school_name_custom"), True)

            # 3. İstemci load_config() çoklu ayar dosyası koruma testi
            spec = importlib.util.spec_from_file_location(
                "kilit_ekrani_v07_cfg",
                os.path.join(PROJECT_ROOT, "client-tahta", "kilit_ekrani.py")
            )
            mod_kilit = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod_kilit)

            tmp_dir = tempfile.mkdtemp(prefix="etap_cfg_")
            orig_usr = mod_kilit.USER_CONFIG_PATH
            orig_sys = mod_kilit.SYSTEM_CONFIG_PATH
            orig_loc = mod_kilit.LOCAL_CONFIG_PATH
            try:
                usr_ini = os.path.join(tmp_dir, "user_config.ini")
                sys_ini = os.path.join(tmp_dir, "sys_config.ini")
                loc_ini = os.path.join(tmp_dir, "missing_config.ini")

                with open(usr_ini, "w", encoding="utf-8") as f:
                    f.write(f"[GENEL]\nokul_adi = {custom_school}\nogretmen_pin = 5678\n")
                # Eski mtime ver
                os.utime(usr_ini, (time.time() - 3600, time.time() - 3600))

                with open(sys_ini, "w", encoding="utf-8") as f:
                    f.write(f"[GENEL]\nokul_adi = {mod_kilit.DEFAULT_SCHOOL_NAME}\nogretmen_pin = 1234\n")
                # Yeni mtime ver (ör. paket güncellemesi simülasyonu)
                now_ts = time.time()
                os.utime(sys_ini, (now_ts, now_ts))

                mod_kilit.USER_CONFIG_PATH = usr_ini
                mod_kilit.SYSTEM_CONFIG_PATH = sys_ini
                mod_kilit.LOCAL_CONFIG_PATH = loc_ini

                loaded = mod_kilit.load_config()
                self.assertEqual(loaded.get("GENEL", "okul_adi"), custom_school)
                self.assertTrue(loaded.get("GENEL", "ogretmen_pin").startswith("sha256$"))
                self.assertTrue(mod_kilit.verify_local_secret("5678", loaded.get("GENEL", "ogretmen_pin")))
            finally:
                mod_kilit.USER_CONFIG_PATH = orig_usr
                mod_kilit.SYSTEM_CONFIG_PATH = orig_sys
                mod_kilit.LOCAL_CONFIG_PATH = orig_loc
                shutil.rmtree(tmp_dir, ignore_errors=True)
        finally:
            manager.school_name = DEFAULT_SCHOOL_NAME if not orig_school_name else orig_school_name
            manager.school_name_custom = orig_school_custom
            manager.teacher_pin_custom = orig_tp_custom
            manager.admin_pin_custom = orig_ap_custom
            manager.save_settings()

    # -------------------------------------------------------------------------
    # 14. v0.8.0 Güvenlik Sertleştirme Doğrulama Testi
    # -------------------------------------------------------------------------
    def test_14_security_hardening_v080(self):
        """Rate limit, SHA-256 hash saklama, oturum token/iptal, cleanup yetkisi, BOARD_API_KEY ve istemci hash göçünü test eder."""
        import importlib.util
        import json as _json
        import shutil
        import tempfile
        from server.main import DEFAULT_SCHOOL_NAME, SETTINGS_FILE

        orig_teacher_pin = config.TEACHER_PIN
        orig_admin_pin = config.ADMIN_PIN
        orig_board_key = config.BOARD_API_KEY
        orig_school_name = manager.school_name
        orig_school_custom = manager.school_name_custom
        orig_tp_custom = manager.teacher_pin_custom
        orig_ap_custom = manager.admin_pin_custom
        orig_tp_hash = manager.teacher_pin_hash
        orig_ap_hash = manager.admin_pin_hash

        try:
            # 1. Brute-force hız sınırı (Rate Limiting): 5 hatalı denemede 429 dönmeli
            rate_limiter.reset()
            for _ in range(4):
                r_fail = self.client.post("/api/admin/verify", json={"admin_pin": "1111"})
                self.assertEqual(r_fail.status_code, 401)
            r_5th = self.client.post("/api/admin/verify", json={"admin_pin": "1111"})
            self.assertEqual(r_5th.status_code, 429)
            r_6th = self.client.post("/api/admin/verify", json={"admin_pin": orig_admin_pin})
            self.assertEqual(r_6th.status_code, 429)
            rate_limiter.reset()

            # 2. İdare Token & Yetkisiz Cleanup koruması & Çıkışta Token İptali
            self.assertEqual(self.client.post("/api/boards/cleanup").status_code, 401)

            res_login = self.client.post("/api/admin/verify", json={"admin_pin": orig_admin_pin})
            self.assertEqual(res_login.status_code, 200)
            token = res_login.json().get("token")
            self.assertTrue(token and len(token) > 20)

            res_cleanup_ok = self.client.post(
                "/api/boards/cleanup",
                headers={"X-Admin-Token": token},
                json={}
            )
            self.assertEqual(res_cleanup_ok.status_code, 200)

            res_logout = self.client.post("/api/admin/logout", headers={"X-Admin-Token": token})
            self.assertEqual(res_logout.status_code, 200)
            self.assertEqual(
                self.client.post("/api/boards/cleanup", headers={"X-Admin-Token": token}, json={}).status_code,
                401
            )

            # 3. settings.json dosyasında düz metin şifre kesinlikle bulunmamalı (SHA-256 hash)
            res_login2 = self.client.post("/api/admin/verify", json={"admin_pin": orig_admin_pin})
            tok2 = res_login2.json()["token"]
            res_pin_upd = self.client.post(
                "/api/settings/pins",
                headers={"X-Admin-Token": tok2},
                json={"new_teacher_pin": "4321", "new_admin_pin": "7777"}
            )
            self.assertEqual(res_pin_upd.status_code, 200)

            with open(SETTINGS_FILE, "r", encoding="utf-8") as sf:
                raw_json_text = sf.read()
                saved_json = _json.loads(raw_json_text)
            self.assertNotIn("teacher_pin", saved_json)
            self.assertNotIn("admin_pin", saved_json)
            self.assertNotIn("4321", raw_json_text)
            self.assertNotIn("7777", raw_json_text)
            self.assertTrue(saved_json.get("teacher_pin_hash", "").startswith("pbkdf2_sha256$"))
            self.assertTrue(saved_json.get("admin_pin_hash", "").startswith("pbkdf2_sha256$"))

            # 4. Öğretmen TOTP kapısı doğrulama uç noktası (/api/teacher/verify)
            self.assertEqual(self.client.post("/api/teacher/verify", json={"pin": "0000"}).status_code, 401)
            self.assertEqual(self.client.post("/api/teacher/verify", json={"pin": "4321"}).status_code, 200)

            # 5. WebSocket BOARD_API_KEY doğrulaması & Kriptografik Dosya İndirme Token uzunluğu
            config.BOARD_API_KEY = "mercan-secret-board-key"
            with self.assertRaises(Exception):
                with self.client.websocket_connect("/ws/board/sec-b1?name=Test") as ws_denied:
                    ws_denied.receive_json()

            uploaded_id = None
            try:
                with self.client.websocket_connect(
                    "/ws/board/sec-b2?name=9-D&version=v0.8.0&key=mercan-secret-board-key"
                ) as ws_ok:
                    w = ws_ok.receive_json()
                    self.assertEqual(w.get("action"), "welcome")

                    tok3 = self.client.post("/api/admin/verify", json={"admin_pin": "7777"}).json()["token"]
                    res_file = self.client.post(
                        "/api/files/send",
                        headers={"X-Admin-Token": tok3},
                        data={"target": "all", "open_after": "false"},
                        files={"file": ("notlar.pdf", b"%PDF-1.4 test", "application/pdf")},
                    )
                    self.assertEqual(res_file.status_code, 200)
                    uploaded_id = res_file.json()["file_id"]
                    self.assertGreaterEqual(len(uploaded_id), 24)
            finally:
                if uploaded_id and uploaded_id in manager.uploaded_files:
                    info = manager.uploaded_files.pop(uploaded_id, None)
                    if info and info.get("path") and os.path.isfile(info["path"]):
                        try:
                            os.remove(info["path"])
                        except Exception:
                            pass

            # 6. İstemci tarafı yerel hash & düz metinden otomatik geçiş (config.ini)
            spec = importlib.util.spec_from_file_location(
                "kilit_ekrani_v08_sec",
                os.path.join(PROJECT_ROOT, "client-tahta", "kilit_ekrani.py")
            )
            mod_kilit = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod_kilit)

            h = mod_kilit.hash_local_secret("gizliSifre99")
            self.assertTrue(h.startswith("sha256$"))
            self.assertTrue(mod_kilit.verify_local_secret("gizliSifre99", h))
            self.assertFalse(mod_kilit.verify_local_secret("yanlis", h))

            tmp_sec = tempfile.mkdtemp(prefix="etap_sec_cfg_")
            orig_usr = mod_kilit.USER_CONFIG_PATH
            orig_sys = mod_kilit.SYSTEM_CONFIG_PATH
            orig_loc = mod_kilit.LOCAL_CONFIG_PATH
            try:
                tmp_ini = os.path.join(tmp_sec, "config.ini")
                with open(tmp_ini, "w", encoding="utf-8") as f:
                    f.write("[GENEL]\nogretmen_pin = 2468\nyonetici_sifre = gizliAdmin42\n")
                mod_kilit.USER_CONFIG_PATH = tmp_ini
                mod_kilit.SYSTEM_CONFIG_PATH = os.path.join(tmp_sec, "missing_sys.ini")
                mod_kilit.LOCAL_CONFIG_PATH = os.path.join(tmp_sec, "missing_loc.ini")

                migrated_cfg = mod_kilit.load_config()
                with open(tmp_ini, "r", encoding="utf-8") as f:
                    disk_text = f.read()
                self.assertNotIn("2468", disk_text)
                self.assertNotIn("gizliAdmin42", disk_text)
                self.assertIn("sha256$", disk_text)
                self.assertTrue(mod_kilit.verify_local_secret("2468", migrated_cfg.get("GENEL", "ogretmen_pin")))
                self.assertTrue(mod_kilit.verify_local_secret("gizliAdmin42", migrated_cfg.get("GENEL", "yonetici_sifre")))
            finally:
                mod_kilit.USER_CONFIG_PATH = orig_usr
                mod_kilit.SYSTEM_CONFIG_PATH = orig_sys
                mod_kilit.LOCAL_CONFIG_PATH = orig_loc
                shutil.rmtree(tmp_sec, ignore_errors=True)
        finally:
            config.TEACHER_PIN = orig_teacher_pin
            config.ADMIN_PIN = orig_admin_pin
            config.BOARD_API_KEY = orig_board_key
            manager.school_name = DEFAULT_SCHOOL_NAME if not orig_school_name else orig_school_name
            manager.school_name_custom = orig_school_custom
            manager.teacher_pin_custom = orig_tp_custom
            manager.admin_pin_custom = orig_ap_custom
            manager.teacher_pin_hash = orig_tp_hash
            manager.admin_pin_hash = orig_ap_hash
            manager.save_settings()
            rate_limiter.reset()

    # -------------------------------------------------------------------------
    # 15. Faz 1 Güvenlik Sertleştirme Testi (v0.9.0)
    # -------------------------------------------------------------------------
    def test_15_phase1_security_hardening_v090(self):
        """Swagger gizleme, proxy IP spoofing engeli, global hız sınırı, /api/boards yetkisi, PBKDF2, alfanümerik İdare şifresi, XSS ve WS sınırlarını doğrular."""
        import json as _json
        from server.main import DEFAULT_SCHOOL_NAME, SETTINGS_FILE, hash_secret, verify_secret

        orig_teacher_pin = config.TEACHER_PIN
        orig_admin_pin = config.ADMIN_PIN
        orig_school_name = manager.school_name
        orig_school_custom = manager.school_name_custom
        orig_tp_custom = manager.teacher_pin_custom
        orig_ap_custom = manager.admin_pin_custom
        orig_tp_hash = manager.teacher_pin_hash
        orig_ap_hash = manager.admin_pin_hash

        try:
            # 1. Üretimde /docs, /redoc ve /openapi.json kapalı olmalı
            self.assertEqual(self.client.get("/docs").status_code, 404)
            self.assertEqual(self.client.get("/redoc").status_code, 404)
            self.assertEqual(self.client.get("/openapi.json").status_code, 404)

            # 2. X-Forwarded-For spoofing koruması: İlk değer değişse bile sondaki gerçek proxy IP yakalanmalı
            rate_limiter.reset()
            for i in range(4):
                res_spoof = self.client.post(
                    "/api/admin/verify",
                    headers={"X-Forwarded-For": f"10.0.0.{i + 1}, 203.0.113.9"},
                    json={"admin_pin": "wrong"}
                )
                self.assertEqual(res_spoof.status_code, 401)
            res_blocked = self.client.post(
                "/api/admin/verify",
                headers={"X-Forwarded-For": "172.16.99.99, 203.0.113.9"},
                json={"admin_pin": "wrong"}
            )
            self.assertEqual(res_blocked.status_code, 429)

            # 3. Dağıtık farklı gerçek IP'lerden gelen denemelerde global limit (25 deneme -> 429)
            rate_limiter.reset()
            for i in range(24):
                r_dist = self.client.post(
                    "/api/teacher/verify",
                    headers={"X-Forwarded-For": f"198.51.100.{i + 1}"},
                    json={"pin": "0000"}
                )
                self.assertEqual(r_dist.status_code, 401)
            r_global_block = self.client.post(
                "/api/teacher/verify",
                headers={"X-Forwarded-For": "198.51.100.250"},
                json={"pin": "0000"}
            )
            self.assertEqual(r_global_block.status_code, 429)
            rate_limiter.reset()

            # 4. GET /api/boards yetkilendirme (anonim 401, X-Teacher-Token ve X-Admin-Token 200)
            self.assertEqual(self.client.get("/api/boards").status_code, 401)
            t_res = self.client.post("/api/teacher/verify", json={"pin": orig_teacher_pin})
            self.assertEqual(t_res.status_code, 200)
            t_tok = t_res.json().get("token")
            self.assertTrue(t_tok)
            self.assertEqual(self.client.get("/api/boards", headers={"X-Teacher-Token": t_tok}).status_code, 200)

            a_tok = self.client.post("/api/admin/verify", json={"admin_pin": orig_admin_pin}).json()["token"]
            self.assertEqual(self.client.get("/api/boards", headers={"X-Admin-Token": a_tok}).status_code, 200)

            # 5. PBKDF2-HMAC-SHA256 tuzlu özet & Alfanümerik İdare şifresi
            h1 = hash_secret("Okul2026!#")
            h2 = hash_secret("Okul2026!#")
            self.assertTrue(h1.startswith("pbkdf2_sha256$200000$"))
            self.assertNotEqual(h1, h2, "Her PBKDF2 özetlemede farklı rastgele tuz kullanılmalı")
            self.assertTrue(verify_secret("Okul2026!#", h1))
            self.assertFalse(verify_secret("YanlisSifre", h1))

            res_alpha = self.client.post(
                "/api/settings/pins",
                headers={"X-Admin-Token": a_tok},
                json={"new_admin_pin": "Okul2026!#"}
            )
            self.assertEqual(res_alpha.status_code, 200)
            self.assertEqual(self.client.post("/api/admin/verify", json={"admin_pin": "Okul2026!#"}).status_code, 200)

            with open(SETTINGS_FILE, "r", encoding="utf-8") as sf:
                saved = _json.load(sf)
            self.assertTrue(saved.get("admin_pin_hash", "").startswith("pbkdf2_sha256$"))

            # 6. Mobil app.js içinde DOM XSS temizliği ve görsel URI doğrulaması
            with open(os.path.join(PROJECT_ROOT, "server", "static", "app.js"), "r", encoding="utf-8") as af:
                js_src = af.read()
            self.assertIn("isSafeImageDataUri", js_src)
            fleet_start = js_src.index("function renderAdminBoardFleet")
            fleet_end = js_src.index("function togglePreviewWall")
            fleet_body = js_src[fleet_start:fleet_end]
            self.assertNotIn("onclick=", fleet_body)
            self.assertNotIn(".innerHTML = `", fleet_body)

            # 7. Geçersiz board_id WebSocket reddedilmeli
            with self.assertRaises(Exception):
                with self.client.websocket_connect("/ws/board/bad$id") as ws_bad:
                    ws_bad.receive_json()
        finally:
            config.TEACHER_PIN = orig_teacher_pin
            config.ADMIN_PIN = orig_admin_pin
            manager.school_name = DEFAULT_SCHOOL_NAME if not orig_school_name else orig_school_name
            manager.school_name_custom = orig_school_custom
            manager.teacher_pin_custom = orig_tp_custom
            manager.admin_pin_custom = orig_ap_custom
            manager.teacher_pin_hash = orig_tp_hash
            manager.admin_pin_hash = orig_ap_hash
            manager.save_settings()
            rate_limiter.reset()

    # -------------------------------------------------------------------------
    # 16. Faz 2 Güvenlik Sertleştirme Testi (v0.10.0)
    # -------------------------------------------------------------------------
    def test_16_phase2_security_hardening_v0100(self):
        """RFC 6238 TOTP, imzalı QR doğrulama & REQUIRE_QR_FOR_UNLOCK, provision-key, Render imzalı güncelleme ve dosya magic-bytes/URL kilidini doğrular."""
        import hashlib
        import hmac as _hmac
        import importlib.util
        from server.main import get_totp_secret, sign_qr_timestamp

        orig_board_key = config.BOARD_API_KEY
        orig_require_qr = config.REQUIRE_QR_FOR_UNLOCK
        orig_totp_secret = config.TOTP_SECRET

        spec = importlib.util.spec_from_file_location(
            "kilit_ekrani_v010_p2",
            os.path.join(PROJECT_ROOT, "client-tahta", "kilit_ekrani.py")
        )
        mod_kilit = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod_kilit)

        uploaded_ids = []
        try:
            # 1. /api/teacher/verify doğrulanmış öğretmene totp_secret vermeli
            t_res = self.client.post("/api/teacher/verify", json={"pin": config.TEACHER_PIN})
            self.assertEqual(t_res.status_code, 200)
            totp_sec = t_res.json().get("totp_secret")
            self.assertTrue(totp_sec and totp_sec == get_totp_secret())

            a_tok = self.client.post("/api/admin/verify", json={"admin_pin": config.ADMIN_PIN}).json()["token"]

            # 2. Tek Tıkla Tahta Anahtarı & TOTP Dağıtımı (POST /api/bulk/provision-key) & Durum Rozeti
            self.assertEqual(self.client.get("/api/settings/board-key-status").status_code, 401)
            res_ks_empty = self.client.get("/api/settings/board-key-status", headers={"X-Admin-Token": a_tok})
            self.assertEqual(res_ks_empty.status_code, 200)
            self.assertFalse(res_ks_empty.json()["configured"])

            self.assertEqual(
                self.client.post("/api/bulk/provision-key", json={"board_key": "kisa"}).status_code,
                401
            )
            self.assertEqual(
                self.client.post(
                    "/api/bulk/provision-key",
                    headers={"X-Admin-Token": a_tok},
                    json={"board_key": "kisa"}
                ).status_code,
                400
            )

            with self.client.websocket_connect("/ws/board/etap-p2-1?name=9-F&version=v0.10.0") as ws1:
                w1 = ws1.receive_json()
                self.assertEqual(w1.get("action"), "welcome")
                # BOARD_API_KEY kapalıyken welcome üzerinden totp_secret sızmamalı
                self.assertEqual(w1.get("totp_secret"), "")

                res_prov = self.client.post(
                    "/api/bulk/provision-key",
                    headers={"X-Admin-Token": a_tok},
                    json={"board_key": "mercan-gizli-anahtar-2026", "sync_totp": True}
                )
                self.assertEqual(res_prov.status_code, 200)
                self.assertEqual(res_prov.json()["count"], 1)
                prov_cmd = ws1.receive_json()
                self.assertEqual(prov_cmd.get("action"), "provision_security")
                self.assertEqual(prov_cmd.get("board_key"), "mercan-gizli-anahtar-2026")
                self.assertEqual(prov_cmd.get("totp_secret"), totp_sec)

                # 3. İmzalı QR Doğrulaması & REQUIRE_QR_FOR_UNLOCK Politikası
                now_ts = int(time.time())
                valid_sig = sign_qr_timestamp("etap-p2-1", now_ts, totp_sec)
                res_qr_ok = self.client.post("/api/unlock", json={
                    "board_id": "etap-p2-1",
                    "pin": config.TEACHER_PIN,
                    "qr_token": f"{now_ts}.{valid_sig}"
                })
                self.assertEqual(res_qr_ok.status_code, 200)
                self.assertEqual(ws1.receive_json().get("action"), "unlock")

                # Sahte imza veya süresi dolmuş QR -> 403
                res_qr_bad = self.client.post("/api/unlock", json={
                    "board_id": "etap-p2-1",
                    "pin": config.TEACHER_PIN,
                    "qr_token": f"{now_ts}.0000deadbeef"
                })
                self.assertEqual(res_qr_bad.status_code, 403)

                old_ts = now_ts - 120
                old_sig = sign_qr_timestamp("etap-p2-1", old_ts, totp_sec)
                res_qr_exp = self.client.post("/api/unlock", json={
                    "board_id": "etap-p2-1",
                    "pin": config.TEACHER_PIN,
                    "qr_token": f"{old_ts}.{old_sig}"
                })
                self.assertEqual(res_qr_exp.status_code, 403)

                # REQUIRE_QR_FOR_UNLOCK=True iken QR olmadan kilit açma 403 dönmeli
                config.REQUIRE_QR_FOR_UNLOCK = True
                res_no_qr = self.client.post("/api/unlock", json={
                    "board_id": "etap-p2-1",
                    "pin": config.TEACHER_PIN
                })
                self.assertEqual(res_no_qr.status_code, 403)
                config.REQUIRE_QR_FOR_UNLOCK = False

                # 4. Dosya Güvenliği: .zip reddi, Magic-Bytes kontrolü, BOARD_API_KEY ile indirme
                res_zip = self.client.post(
                    "/api/files/send",
                    headers={"X-Admin-Token": a_tok},
                    data={"target": "etap-p2-1", "open_after": "false"},
                    files={"file": ("arsiv.zip", b"PK\x03\x04...", "application/zip")},
                )
                self.assertEqual(res_zip.status_code, 400)

                res_fake_pdf = self.client.post(
                    "/api/files/send",
                    headers={"X-Admin-Token": a_tok},
                    data={"target": "etap-p2-1", "open_after": "false"},
                    files={"file": ("sahte.pdf", b"NOT_A_REAL_PDF_CONTENT", "application/pdf")},
                )
                self.assertEqual(res_fake_pdf.status_code, 400)
                self.assertIn("uyuşmuyor", res_fake_pdf.json()["detail"])

                # Geçerli PDF yükle -> BOARD_API_KEY aktifken anahtarsız indirme 401, anahtarlı 200
                pdf_bytes = b"%PDF-1.4\n1 0 obj << >> endobj\n"
                res_pdf = self.client.post(
                    "/api/files/send",
                    headers={"X-Admin-Token": a_tok},
                    data={"target": "etap-p2-1", "open_after": "false"},
                    files={"file": ("duyuru.pdf", pdf_bytes, "application/pdf")},
                )
                self.assertEqual(res_pdf.status_code, 200)
                f_id = res_pdf.json()["file_id"]
                uploaded_ids.append(f_id)
                ws1.receive_json()  # receive_file

                config.BOARD_API_KEY = "mercan-gizli-anahtar-2026"
                self.assertEqual(self.client.get(f"/api/files/download/{f_id}").status_code, 401)
                self.assertEqual(
                    self.client.get(
                        f"/api/files/download/{f_id}",
                        headers={"X-Board-Key": "mercan-gizli-anahtar-2026"}
                    ).status_code,
                    200
                )

                # 5. Render İstemci Güncelleme Uç Noktaları (/api/client/version & /api/client/download)
                self.assertEqual(self.client.get("/api/client/version").status_code, 401)
                res_cver = self.client.get(
                    "/api/client/version",
                    headers={"X-Board-Key": "mercan-gizli-anahtar-2026"}
                )
                self.assertEqual(res_cver.status_code, 200)
                ver_info = res_cver.json()
                self.assertEqual(ver_info["version"], "v0.12.1")

                res_cdl = self.client.get(
                    ver_info["download_path"],
                    headers={"X-Board-Key": "mercan-gizli-anahtar-2026"}
                )
                self.assertEqual(res_cdl.status_code, 200)
                actual_sha = hashlib.sha256(res_cdl.content).hexdigest()
                self.assertEqual(actual_sha, ver_info["sha256"])
                expected_hmac = _hmac.new(
                    b"mercan-gizli-anahtar-2026",
                    f"{ver_info['version']}:{actual_sha}".encode("utf-8"),
                    hashlib.sha256
                ).hexdigest()
                self.assertEqual(expected_hmac, ver_info["hmac_sig"])

                # 5.1 BOARD_API_KEY sunucuda tanımlıyken board_key="" ile mevcut anahtarı eşitleme & maskeli durum
                res_ks_set = self.client.get("/api/settings/board-key-status", headers={"X-Admin-Token": a_tok})
                self.assertEqual(res_ks_set.status_code, 200)
                self.assertTrue(res_ks_set.json()["configured"])
                self.assertEqual(res_ks_set.json()["masked"], "merc****26")

                res_sync_existing = self.client.post(
                    "/api/bulk/provision-key",
                    headers={"X-Admin-Token": a_tok},
                    json={"board_key": "", "sync_totp": True}
                )
                self.assertEqual(res_sync_existing.status_code, 200)
                sync_cmd = ws1.receive_json()
                self.assertEqual(sync_cmd.get("action"), "provision_security")
                self.assertEqual(sync_cmd.get("board_key"), "mercan-gizli-anahtar-2026")
                self.assertEqual(sync_cmd.get("totp_secret"), totp_sec)

            # 6. İstemci URL kilidi harici domainleri reddetmeli, kendi sunucusunu kabul etmeli
            ws_srv = "wss://etap-smaart-lock.onrender.com/ws/board/"
            self.assertEqual(
                mod_kilit.is_trusted_download_url("/api/files/download/abc123", ws_srv),
                "https://etap-smaart-lock.onrender.com/api/files/download/abc123"
            )
            self.assertEqual(
                mod_kilit.is_trusted_download_url("https://etap-smaart-lock.onrender.com/api/files/download/abc123", ws_srv),
                "https://etap-smaart-lock.onrender.com/api/files/download/abc123"
            )
            self.assertEqual(mod_kilit.is_trusted_download_url("https://evil.example/api/files/download/abc", ws_srv), "")
            self.assertEqual(mod_kilit.is_trusted_download_url("https://evil.example/zararli.exe", ws_srv), "")

            # 7. v0.10.2 Regresyon: Sabit '1234' tahta PIN ekranında ASLA açmamalı (TOTP yokken dahi)
            admin_hash = mod_kilit.hash_local_secret("admin123")
            self.assertFalse(mod_kilit.check_lockscreen_pin("1234", "", admin_hash))
            self.assertFalse(mod_kilit.check_lockscreen_pin("1234", totp_sec, admin_hash))
            valid_totp = mod_kilit.generate_totp_code(totp_sec, timestamp=1730910000)
            self.assertTrue(mod_kilit.check_lockscreen_pin(valid_totp, totp_sec, admin_hash, timestamp=1730910000))
            self.assertTrue(mod_kilit.check_lockscreen_pin("admin123", "", admin_hash))
        finally:
            config.BOARD_API_KEY = orig_board_key
            config.REQUIRE_QR_FOR_UNLOCK = orig_require_qr
            config.TOTP_SECRET = orig_totp_secret
            for fid in uploaded_ids:
                info = manager.uploaded_files.pop(fid, None)
                if info and info.get("path") and os.path.isfile(info["path"]):
                    try:
                        os.remove(info["path"])
                    except Exception:
                        pass
            rate_limiter.reset()

    # -------------------------------------------------------------------------
    # 17. Faz 3 Pardus İzin Kilidi, Watchdog, Yerel Brute-Force & Audit Log Testi (v0.11.0)
    # -------------------------------------------------------------------------
    def test_17_phase3_security_hardening_v0110(self):
        """LocalLockoutGuard, os.system temizliği, Pardus chmod/systemd/DontVTSwitch ve Audit Log API'sini doğrular."""
        import importlib.util
        from server.main import audit_logger

        spec = importlib.util.spec_from_file_location(
            "kilit_ekrani_v011_p3",
            os.path.join(PROJECT_ROOT, "client-tahta", "kilit_ekrani.py")
        )
        mod_kilit = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod_kilit)

        # 1. Yerel Yönetici Ekranları Kaba Kuvvet Koruması (LocalLockoutGuard)
        guard = mod_kilit.LocalLockoutGuard()
        t0 = 1700000000.0
        self.assertEqual(guard.record_failure(now=t0), 0)
        self.assertEqual(guard.record_failure(now=t0 + 1), 0)
        self.assertEqual(guard.record_failure(now=t0 + 2), 30)
        self.assertTrue(guard.is_locked(now=t0 + 10))
        self.assertFalse(guard.is_locked(now=t0 + 33))
        self.assertEqual(guard.record_failure(now=t0 + 34), 30)
        self.assertEqual(guard.record_failure(now=t0 + 35), 180)
        self.assertTrue(guard.is_locked(now=t0 + 100))
        guard.record_success()
        self.assertFalse(guard.is_locked(now=t0 + 100))

        # 2. kilit_ekrani.py içinde os.system() kalmamalı ve save_config 0o600 kullanmalı
        with open(os.path.join(PROJECT_ROOT, "client-tahta", "kilit_ekrani.py"), "r", encoding="utf-8") as kf:
            client_src = kf.read()
        self.assertNotIn("os.system(", client_src)
        self.assertIn("os.chmod(p, 0o600)", client_src)
        self.assertIn("LocalLockoutGuard", client_src)

        # 3. kur_pardus.sh ve build_deb_package.py içinde chmod 777/666 olmamalı; systemd & DontVTSwitch olmalı
        for rel_path in ("client-tahta/kur_pardus.sh", "build_deb_package.py"):
            with open(os.path.join(PROJECT_ROOT, rel_path), "r", encoding="utf-8") as f:
                txt = f.read()
            self.assertNotIn("chmod -R 777", txt, f"{rel_path} içinde chmod -R 777 kalmamalı")
            self.assertNotIn("chmod 666", txt, f"{rel_path} içinde chmod 666 kalmamalı")
            self.assertIn("chmod 640", txt)
            self.assertIn("Restart=always", txt)
            self.assertIn("DontVTSwitch", txt)

        # 4. Sunucu Audit Log API yetkisi ve olay kaydı
        self.assertEqual(self.client.get("/api/admin/audit-logs").status_code, 401)
        self.client.post("/api/admin/verify", json={"admin_pin": "yanlis-sifre"})
        a_tok = self.client.post("/api/admin/verify", json={"admin_pin": config.ADMIN_PIN}).json()["token"]

        res_logs = self.client.get("/api/admin/audit-logs?limit=20", headers={"X-Admin-Token": a_tok})
        self.assertEqual(res_logs.status_code, 200)
        logs = res_logs.json().get("logs", [])
        self.assertTrue(len(logs) >= 2)
        event_names = [item["event"] for item in logs]
        self.assertIn("auth_admin_fail", event_names)
        self.assertIn("auth_admin_success", event_names)
        self.assertTrue(len(audit_logger.recent(5)) >= 2)
        rate_limiter.reset()

    # -------------------------------------------------------------------------
    # 18. Pardus Sistem Güncelleme, Güvenli Program Kurucu & 2FA Uçbirim (v0.12.0)
    # -------------------------------------------------------------------------
    def test_18_pardus_updates_and_remote_exec_v0120(self):
        """Pardus check/upgrade akışını, 2FA X-Exec-Token kapısını, paket beyaz listesini ve yasaklı komut reddini doğrular."""
        import importlib.util
        import importlib.machinery
        import json
        from server.main import generate_totp_code, get_totp_secret, audit_logger

        spec = importlib.util.spec_from_file_location(
            "kilit_ekrani_v012_p4",
            os.path.join(PROJECT_ROOT, "client-tahta", "kilit_ekrani.py")
        )
        mod_kilit = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod_kilit)

        loader_p = importlib.machinery.SourceFileLoader(
            "pardus_helper_v012",
            os.path.join(PROJECT_ROOT, "client-tahta", "tahta-kilit-pardus-update")
        )
        spec_p = importlib.util.spec_from_loader("pardus_helper_v012", loader_p)
        mod_pardus = importlib.util.module_from_spec(spec_p)
        spec_p.loader.exec_module(mod_pardus)

        # 1. İstemci & Root yardımcı paket / tehlikeli komut doğrulaması
        self.assertEqual(mod_pardus.validate_packages(["vlc", "gimp"]), ["vlc", "gimp"])
        with self.assertRaises(ValueError):
            mod_pardus.validate_packages(["vlc;rm"])
        self.assertTrue(mod_kilit.is_dangerous_command("rm -rf /"))
        self.assertTrue(mod_kilit.is_dangerous_command("sudo cat /etc/shadow"))
        self.assertFalse(mod_kilit.is_dangerous_command("ls -la ~/Masaüstü"))

        # 2. Kurulum & .deb paketleyicide tahta-kilit-self-update ve tahta-kilit-pardus-update olmalı
        for rel_path in ("client-tahta/kur_pardus.sh", "build_deb_package.py"):
            with open(os.path.join(PROJECT_ROOT, rel_path), "r", encoding="utf-8") as f:
                txt = f.read()
            self.assertIn("tahta-kilit-self-update", txt)
            self.assertIn("tahta-kilit-pardus-update", txt)
            self.assertIn("/etc/sudoers.d/tahta-kilit", txt)

        a_tok = self.client.post("/api/admin/verify", json={"admin_pin": config.ADMIN_PIN}).json()["token"]
        orig_enable = config.ENABLE_REMOTE_EXEC
        orig_exec_pin = config.REMOTE_EXEC_PIN
        rate_limiter.reset()

        try:
            # 3. Varsayılan olarak kapalıyken (ENABLE_REMOTE_EXEC=false) tüm exec/paket uç noktaları 403 vermeli
            config.ENABLE_REMOTE_EXEC = False
            res_status_off = self.client.get("/api/admin/exec/status", headers={"X-Admin-Token": a_tok})
            self.assertEqual(res_status_off.status_code, 200)
            self.assertFalse(res_status_off.json()["enabled"])

            res_unlock_off = self.client.post(
                "/api/admin/exec/unlock",
                headers={"X-Admin-Token": a_tok},
                json={"exec_pin": "any", "totp": "0000"}
            )
            self.assertEqual(res_unlock_off.status_code, 403)

            res_exec_off = self.client.post(
                "/api/board/exec",
                headers={"X-Admin-Token": a_tok},
                json={"board_id": "etap-p4-1", "preset": "disk"}
            )
            self.assertEqual(res_exec_off.status_code, 403)

            res_pkg_off = self.client.post(
                "/api/board/pardus-packages",
                headers={"X-Admin-Token": a_tok},
                json={"board_id": "etap-p4-1", "operation": "install", "packages": "vlc"}
            )
            self.assertEqual(res_pkg_off.status_code, 403)

            # 4. Aktif edildikten sonra 2FA (REMOTE_EXEC_PIN + TOTP) doğrulaması
            config.ENABLE_REMOTE_EXEC = True
            config.REMOTE_EXEC_PIN = "SuperExec!2026"
            valid_totp = generate_totp_code(get_totp_secret())

            # Hatalı PIN veya hatalı TOTP -> 401
            self.assertEqual(
                self.client.post(
                    "/api/admin/exec/unlock",
                    headers={"X-Admin-Token": a_tok},
                    json={"exec_pin": "yanlis", "totp": valid_totp}
                ).status_code,
                401
            )
            self.assertEqual(
                self.client.post(
                    "/api/admin/exec/unlock",
                    headers={"X-Admin-Token": a_tok},
                    json={"exec_pin": "SuperExec!2026", "totp": "0000" if valid_totp != "0000" else "9999"}
                ).status_code,
                401
            )

            # Geçerli 2FA -> X-Exec-Token
            res_unlock_ok = self.client.post(
                "/api/admin/exec/unlock",
                headers={"X-Admin-Token": a_tok},
                json={"exec_pin": "SuperExec!2026", "totp": valid_totp}
            )
            self.assertEqual(res_unlock_ok.status_code, 200)
            exec_tok = res_unlock_ok.json()["exec_token"]
            self.assertTrue(len(exec_tok) > 20)

            with self.client.websocket_connect("/ws/board/etap-p4-1?name=12-D&version=v0.12.0") as ws:
                _ = ws.receive_text()  # welcome

                # 5. Pardus Check & Upgrade + WS durum bildirimi -> /api/boards içinde görünmeli
                res_chk = self.client.post(
                    "/api/board/pardus-updates/check",
                    headers={"X-Admin-Token": a_tok},
                    json={"board_id": "etap-p4-1"}
                )
                self.assertEqual(res_chk.status_code, 200)
                chk_cmd = json.loads(ws.receive_text())
                self.assertEqual(chk_cmd["action"], "pardus_check_updates")

                ws.send_text(json.dumps({
                    "action": "pardus_update_status",
                    "state": "upgrading",
                    "mode": "upgrade",
                    "progress_pct": 45,
                    "progress_msg": "Paketler indiriliyor ve hazırlanıyor (apt-get)...",
                    "elapsed_sec": 32,
                }))
                ws.send_text(json.dumps({
                    "action": "pardus_update_status",
                    "state": "done",
                    "mode": "check",
                    "count": 3,
                    "packages": ["vlc/stable 3.0", "gimp/stable 2.10", "firefox-esr/stable 115"],
                    "reboot_required": True,
                    "progress_pct": 100,
                    "progress_msg": "Tamamlandı",
                    "elapsed_sec": 48,
                    "ok": True,
                    "output": "3 paket güncellenebilir"
                }))

                res_upg = self.client.post(
                    "/api/bulk/pardus-updates/upgrade",
                    headers={"X-Admin-Token": a_tok},
                    json={}
                )
                self.assertEqual(res_upg.status_code, 200)
                self.assertEqual(json.loads(ws.receive_text())["action"], "pardus_run_upgrade")

                # 6. Güvenli Paket Kurulumu vs Komut Enjeksiyonu
                res_bad_pkg = self.client.post(
                    "/api/board/pardus-packages",
                    headers={"X-Admin-Token": a_tok, "X-Exec-Token": exec_tok},
                    json={"board_id": "etap-p4-1", "operation": "install", "packages": "vlc; id"}
                )
                self.assertEqual(res_bad_pkg.status_code, 400)

                res_good_pkg = self.client.post(
                    "/api/bulk/pardus-packages",
                    headers={"X-Admin-Token": a_tok, "X-Exec-Token": exec_tok},
                    json={"operation": "install", "packages": "vlc, gimp"}
                )
                self.assertEqual(res_good_pkg.status_code, 200)
                pkg_cmd = json.loads(ws.receive_text())
                self.assertEqual(pkg_cmd["action"], "pardus_manage_packages")
                self.assertEqual(pkg_cmd["packages"], ["vlc", "gimp"])

                # 7. Uzaktan Uçbirim: tehlikeli komut reddi + güvenli hazır/serbest komut yanıtı
                res_danger = self.client.post(
                    "/api/board/exec",
                    headers={"X-Admin-Token": a_tok, "X-Exec-Token": exec_tok},
                    json={"board_id": "etap-p4-1", "command": "rm -rf /"}
                )
                self.assertEqual(res_danger.status_code, 400)

                orig_send = manager.send_to_board

                async def mock_send_exec(board_id: str, message: dict) -> bool:
                    if message.get("action") == "remote_exec" and message.get("request_id"):
                        req_id = message["request_id"]
                        fut = manager.pending_execs.pop(req_id, None)
                        if fut and not fut.done():
                            fut.set_result({
                                "action": "remote_exec_result",
                                "request_id": req_id,
                                "stdout": "Filesystem Size Used Avail\nmerhaba",
                                "stderr": "",
                                "exit_code": 0,
                                "duration_ms": 14,
                            })
                        return True
                    return await orig_send(board_id, message)

                manager.send_to_board = mock_send_exec
                try:
                    res_preset = self.client.post(
                        "/api/board/exec",
                        headers={"X-Admin-Token": a_tok, "X-Exec-Token": exec_tok},
                        json={"board_id": "etap-p4-1", "preset": "disk"}
                    )
                    self.assertEqual(res_preset.status_code, 200)
                    self.assertEqual(res_preset.json()["exit_code"], 0)
                    self.assertIn("Filesystem", res_preset.json()["stdout"])

                    res_free = self.client.post(
                        "/api/board/exec",
                        headers={"X-Admin-Token": a_tok, "X-Exec-Token": exec_tok},
                        json={"board_id": "etap-p4-1", "command": "echo merhaba"}
                    )
                    self.assertEqual(res_free.status_code, 200)
                    self.assertIn("merhaba", res_free.json()["stdout"])
                finally:
                    manager.send_to_board = orig_send

            # Audit log içinde remote_exec ve pardus_packages kayıtlarını doğrula
            events = [e["event"] for e in audit_logger.recent(30)]
            self.assertIn("remote_exec", events)
            self.assertIn("remote_exec_blocked", events)
            self.assertIn("pardus_packages_bulk", events)
        finally:
            config.ENABLE_REMOTE_EXEC = orig_enable
            config.REMOTE_EXEC_PIN = orig_exec_pin
            rate_limiter.reset()

    # -------------------------------------------------------------------------
    # 19. Tekil İdare Kilidi/Kapatma, Kategori Menüsü & QR-Zorunlu Bayrağı Testi
    # -------------------------------------------------------------------------
    def test_19_admin_single_board_controls_and_qr_policy(self):
        """İdare tekil lock/unlock/poweroff uç noktalarını, require_qr_for_unlock bayrağını ve 4'lü kategori menüsünü doğrular."""
        import json

        # 1. HTML kategori menüsü ve QR-zorunlu bildirim öğeleri
        res_index = self.client.get("/")
        self.assertEqual(res_index.status_code, 200)
        for marker in (
            "adminManageSec-bulk",
            "adminManageSec-comms",
            "adminManageSec-pardus",
            "adminManageSec-settings",
            "qrOnlyUnlockNotice",
            "adminQrPolicyToggle",
        ):
            self.assertIn(marker, res_index.text)

        # 2. Yetkisiz çağrılar 401 dönmeli
        self.assertEqual(self.client.post("/api/board/lock", json={"board_id": "x"}).status_code, 401)
        self.assertEqual(self.client.post("/api/board/unlock", json={"board_id": "x"}).status_code, 401)
        self.assertEqual(self.client.post("/api/board/poweroff", json={"board_id": "x"}).status_code, 401)
        self.assertEqual(self.client.post("/api/settings/qr-policy", json={"require_qr_for_unlock": True}).status_code, 401)

        orig_qr = config.REQUIRE_QR_FOR_UNLOCK
        orig_mgr_qr = manager.require_qr_for_unlock
        rate_limiter.reset()
        try:
            manager.require_qr_for_unlock = None
            config.REQUIRE_QR_FOR_UNLOCK = False
            self.assertFalse(self.client.get("/api/settings/school").json().get("require_qr_for_unlock"))

            config.REQUIRE_QR_FOR_UNLOCK = True
            self.assertTrue(self.client.get("/api/settings/school").json().get("require_qr_for_unlock"))

            a_tok = self.client.post("/api/admin/verify", json={"admin_pin": config.ADMIN_PIN}).json()["token"]

            # İdare panelinden canlı aç/kapa (Render yeniden başlatmadan)
            res_pol_off = self.client.post(
                "/api/settings/qr-policy",
                headers={"X-Admin-Token": a_tok},
                json={"require_qr_for_unlock": False}
            )
            self.assertEqual(res_pol_off.status_code, 200)
            self.assertFalse(self.client.get("/api/settings/school").json().get("require_qr_for_unlock"))

            res_pol_on = self.client.post(
                "/api/settings/qr-policy",
                headers={"X-Admin-Token": a_tok},
                json={"require_qr_for_unlock": True}
            )
            self.assertEqual(res_pol_on.status_code, 200)
            self.assertTrue(self.client.get("/api/settings/school").json().get("require_qr_for_unlock"))

            with self.client.websocket_connect("/ws/board/etap-adm-1?name=10-A&version=v0.12.1") as ws:
                _ = ws.receive_text()

                # REQUIRE_QR_FOR_UNLOCK=true olsa da İdare tekil aç/kilitle/kapat yapabilmeli
                res_u = self.client.post(
                    "/api/board/unlock",
                    headers={"X-Admin-Token": a_tok},
                    json={"board_id": "etap-adm-1"}
                )
                self.assertEqual(res_u.status_code, 200)
                self.assertEqual(json.loads(ws.receive_text())["action"], "unlock")

                res_l = self.client.post(
                    "/api/board/lock",
                    headers={"X-Admin-Token": a_tok},
                    json={"board_id": "etap-adm-1"}
                )
                self.assertEqual(res_l.status_code, 200)
                self.assertEqual(json.loads(ws.receive_text())["action"], "lock")

                res_p = self.client.post(
                    "/api/board/poweroff",
                    headers={"X-Admin-Token": a_tok},
                    json={"board_id": "etap-adm-1"}
                )
                self.assertEqual(res_p.status_code, 200)
                self.assertEqual(json.loads(ws.receive_text())["action"], "poweroff")
        finally:
            config.REQUIRE_QR_FOR_UNLOCK = orig_qr
            manager.require_qr_for_unlock = orig_mgr_qr
            rate_limiter.reset()


if __name__ == "__main__":
    unittest.main(verbosity=2)
