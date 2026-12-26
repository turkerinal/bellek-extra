"""Tur 2 sentez (A1, A2, A3, A5, A6) gerçek hata yolu regresyon testleri."""

import http.server
import json
import os
import signal
import stat
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from test_denetim import Ortam
from test_yonlendirici import SahteOC, SahteTG, ayar, oturum

from yonlendirici import ayar as A
from yonlendirici.bot import Bot, komut_calistir, son_komut
from yonlendirici.opencode import OpenCodeHata, _maskele
from yonlendirici.telegram import Telegram, TelegramHata


class _YerelTG:
    """Gerçek yerel HTTP sunucusu (ThreadingHTTPServer) ile sahte Telegram Bot API."""

    def __init__(self, handler_fn):
        self._handler_fn = handler_fn
        self.istekler: list[tuple[str, dict]] = []
        self._kilit = threading.Lock()
        dis = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                n = int(self.headers.get("Content-Length", "0"))
                ham = self.rfile.read(n).decode("utf-8") if n else "{}"
                veri = json.loads(ham)
                yontem = self.path.rsplit("/", 1)[-1]
                with dis._kilit:
                    dis.istekler.append((yontem, veri))
                kod, yanit = dis._handler_fn(yontem, veri)
                govde = json.dumps(yanit).encode("utf-8")
                self.send_response(kod)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(govde)))
                self.end_headers()
                self.wfile.write(govde)

            def log_message(self, *a):
                pass

        self._srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.taban = f"http://127.0.0.1:{self._srv.server_address[1]}"
        self._t = threading.Thread(target=self._srv.serve_forever, daemon=True)
        self._t.start()

    def kapat(self):
        self._srv.shutdown()
        self._srv.server_close()


class A1CalistirVeMaskeleTest(Ortam):
    oc_sinifi = SahteOC

    def setUp(self):
        super().setUp()
        self.ayar["komut_dogrudan_calistir"] = True  # bu sınıf eski doğrudan çalıştırma yolunu sınar
        self.vault = Path(self.tmp.name) / "bellek_vault"
        self.vault.mkdir()
        self.proje = Path(self.tmp.name) / "proje-x"
        self.proje.mkdir()
        self.ayar["dizinler"] = [str(self.vault)]
        self.calisan = []
        self.bot.komut_calistir = lambda k, d, s, **_: (self.calisan.append((k, d)), (0, "ok"))[1]
        self.cevaplar = []
        self.tg.cevapla = lambda cid, metin=None: self.cevaplar.append(metin)
        self.tg.dugme_kaldir = lambda chat, mid: None

    def _bekle_hepsi(self):
        son = time.time() + 5
        while time.time() < son and any(t.is_alive() for t in self.bot.izleyiciler):
            for t in list(self.bot.izleyiciler):
                t.join(0.1)

    def test_a1_yanlis_veya_eksik_dizin_fail_closed_vaulta_dusmez(self):
        # 1) Var olmayan dizin: komut_calistir asla çağrılmaz ve dizinler[0] (vault) kullanılmaz
        self.oc.oturum("ses_cat")["location"] = {"directory": "/tmp/yok-dizin-9999"}
        kayit = {"sid": "ses_cat", "mesaj_id": "m1", "metin": "x", "mid": 5, "durum_mid": None,
                 "gonderim_ms": 0, "basla": time.time()}
        self.assertTrue(self.bot._yanit_teslim(kayit, "```bash\nrm -rf dist\n```", "succeeded", "a1"))
        m = self.tg.giden[-1]
        self.assertIn("(yok-dizin-9999)", m["dugmeler"][0][0]["text"])
        self.bot.geri_cagri({"id": "c1", "data": m["dugmeler"][0][0]["callback_data"], "from": {"id": 7},
                             "message": {"message_id": m["id"], "chat": {"id": 42}}})
        self._bekle_hepsi()
        self.assertEqual(self.calisan, [])
        self.assertTrue(any("doğrulanamadı" in g["metin"] for g in self.tg.giden))

        # 2) Düğme oluşturulurken oc.oturum hata verirse de fail-closed (dizinler[0]'a düşmez)
        self.oc.oturum = lambda sid: (_ for _ in ()).throw(OpenCodeHata("kapali"))
        kayit2 = {"sid": "ses_cat", "mesaj_id": "m2", "metin": "x", "mid": 6, "durum_mid": None,
                  "gonderim_ms": 0, "basla": time.time()}
        self.assertTrue(self.bot._yanit_teslim(kayit2, "```bash\necho test\n```", "succeeded", "a2"))
        m2 = self.tg.giden[-1]
        self.bot.geri_cagri({"id": "c2", "data": m2["dugmeler"][0][0]["callback_data"], "from": {"id": 7},
                             "message": {"message_id": m2["id"], "chat": {"id": 42}}})
        self._bekle_hepsi()
        self.assertEqual(self.calisan, [])

    def test_a1_sabitlenen_dizin_tiklamada_opencode_dusse_de_korunur_ve_dugmede_gorunur(self):
        self.oc.oturum("ses_cat")["location"] = {"directory": str(self.proje)}
        kayit = {"sid": "ses_cat", "mesaj_id": "m1", "metin": "x", "mid": 5, "durum_mid": None,
                 "gonderim_ms": 0, "basla": time.time()}
        self.assertTrue(self.bot._yanit_teslim(kayit, "```bash\ngit status\n```", "succeeded", "a1"))
        m = self.tg.giden[-1]
        self.assertEqual(m["dugmeler"][0][0]["text"], "▶ Çalıştır (proje-x)")

        # Tıklama anında oc.oturum hata verse bile düğme anında sabitlenen proje-x kullanılır (vault değil)
        eski_oturum = self.oc.oturum
        self.oc.oturum = lambda sid: (_ for _ in ()).throw(OpenCodeHata("geçici hata"))
        try:
            self.bot.geri_cagri({"id": "c1", "data": m["dugmeler"][0][0]["callback_data"], "from": {"id": 7},
                                 "message": {"message_id": m["id"], "chat": {"id": 42}}})
            self._bekle_hepsi()
        finally:
            self.oc.oturum = eski_oturum
        self.assertEqual(self.calisan, [("git status", str(self.proje))])

    def test_a1_komut_kaydinda_mesaj_id_zorunlu(self):
        bid = self.bot.bekleyen_ekle({"tur": "komut", "oturum": "ses_cat", "komut": "echo ok",
                                      "dizin": str(self.proje)})
        self.bot.geri_cagri({"id": "c1", "data": f"c|{bid}|r", "from": {"id": 7},
                             "message": {"message_id": 50, "chat": {"id": 42}}})
        self._bekle_hepsi()
        self.assertEqual(self.calisan, [])
        # Kimliksiz kayıt hâlâ reddedilir (fail-closed); agy #4a: kullanıcıya "yeniden dokunun" denir, kayıt kalır.
        self.assertIn("Düğme hazırlanıyor; bir saniye sonra yeniden dokunun.", self.cevaplar)
        self.assertIn(bid, self.durum.v["bekleyen"])

    def test_a1_son_komut_kontrol_ve_bidi_karakterlerini_reddeder(self):
        self.assertIsNone(son_komut("```bash\necho ok\rrm -rf /\n```"))
        self.assertIsNone(son_komut("```bash\necho \x1b[31mtehlike\x1b[0m\n```"))
        self.assertIsNone(son_komut("```bash\necho \x00gizli\n```"))
        self.assertIsNone(son_komut("```bash\necho \u202eabc\n```"))
        self.assertIsNone(son_komut("```bash\necho \u2066abc\n```"))
        self.assertEqual(son_komut("```bash\necho a\n\techo b\n```"), "echo a\n\techo b")

    def test_a1_sinirli_okuyucu_20mb_ve_surec_grubu_oldurme(self):
        # Gerçek 20 MB çıktı bombası: 64 KiB + başlık sınırında kalır ve son kısım (TAIL_OK) korunur
        kod, cikti = komut_calistir(
            'python3 -c \'import sys; sys.stdout.write("A"*20_000_000); sys.stdout.write("TAIL_OK")\'',
            str(self.proje), 20,
        )
        self.assertEqual(kod, 0)
        self.assertLessEqual(len(cikti), 66 * 1024)
        self.assertIn("TAIL_OK", cikti)
        self.assertIn("64 KB", cikti)

        # Zaman aşımında arka plandaki alt süreçle birlikte süreç grubu öldürülür
        kod2, cikti2 = komut_calistir("sleep 30 & echo $!; wait", str(self.proje), 0.3)
        self.assertIsNone(kod2)
        self.assertIn("zaman aşımı", cikti2)
        pid = int(cikti2.strip().splitlines()[0])

        def surec_olu_mu(p: int) -> bool:
            try:
                os.kill(p, 0)
            except ProcessLookupError:
                return True
            try:
                st = Path(f"/proc/{p}/status").read_text(encoding="utf-8")
            except OSError:
                return True
            # PID 1'in zombi toplamadığı konteyner/sandbox ad alanlarında öldürülen süreç Z (zombie) olur
            return "\nState:\tZ" in st or st.startswith("State:\tZ")

        olu = False
        for _ in range(25):
            if surec_olu_mu(pid):
                olu = True
                break
            time.sleep(0.02)
        self.assertTrue(olu, f"arka plan süreç {pid} zaman aşımında öldürülmedi")

    def test_a1_gercek_alt_surecte_gizli_veri_maskeleme(self):
        self.bot.komut_calistir = komut_calistir
        self.oc.oturum("ses_cat")["location"] = {"directory": str(self.proje)}
        sirlar = [
            "MIIEowIBAAKCAQEASecretPemBodyLine1234567890",
            "sk-" + "ant-api03-abcdef1234567890XYZ",
            "sk-proj-1234567890abcdef123456",
            "gh" + "p_1234567890abcdefghij123456",
            "github" + "_pat_1234567890_abcdefghijklmno",
            "AIzaSyDummyKey1234567890abcdefghijk",
            "AKIA" + "IOSFODNN7EXAMPLE",
            "xo" + "xb-1234567890-abcdef12345",
            "123456789" + ":AAHf3k9_-abcdefghijklmnopqrstuvwxyz",
            "eyJhbGciOiJIUzI1NiJ9" + ".eyJzdWIiOiIxMjM0NTY3ODkwIn0.dummysignature12345",
            "supersecret99",
            "my_secret_pass",
        ]
        (self.proje / "sir.txt").write_text("\n".join([
            "-----BEGIN RSA " + "PRIVATE KEY-----",
            "MIIEowIBAAKCAQEASecretPemBodyLine1234567890",
            "-----END RSA PRIVATE KEY-----",
            "sk-" + "ant-api03-abcdef1234567890XYZ",
            "sk-proj-1234567890abcdef123456",
            "gh" + "p_1234567890abcdefghij123456",
            "github" + "_pat_1234567890_abcdefghijklmno",
            "AIzaSyDummyKey1234567890abcdefghijk",
            "AKIA" + "IOSFODNN7EXAMPLE",
            "xo" + "xb-1234567890-abcdef12345",
            "123456789" + ":AAHf3k9_-abcdefghijklmnopqrstuvwxyz",
            "eyJhbGciOiJIUzI1NiJ9" + ".eyJzdWIiOiIxMjM0NTY3ODkwIn0.dummysignature12345",
            "MY_API_KEY=supersecret99",
            "DB_PASSWORD=my_secret_pass",
            "TOKEN_LIMIT=128000",
        ]) + "\n", encoding="utf-8")
        kayit = {"sid": "ses_cat", "mesaj_id": "m1", "metin": "x", "mid": 5, "durum_mid": None,
                 "gonderim_ms": 0, "basla": time.time()}
        self.assertTrue(self.bot._yanit_teslim(kayit, "```bash\ncat sir.txt\n```", "succeeded", "a1"))
        m = self.tg.giden[-1]
        self.bot.geri_cagri({"id": "c1", "data": m["dugmeler"][0][0]["callback_data"], "from": {"id": 7},
                             "message": {"message_id": m["id"], "chat": {"id": 42}}})
        self._bekle_hepsi()

        tum_tg = "\n".join(g["metin"] for g in self.tg.giden)
        tum_oc = "\n".join(metin for _, metin in self.oc.gonderilen)
        for sir in sirlar:
            self.assertNotIn(sir, tum_tg, f"Telegram çıktısına sızdı: {sir}")
            self.assertNotIn(sir, tum_oc, f"OpenCode çıktısına sızdı: {sir}")
        # Yalnız sayısal değerler gizli sayılmaz
        self.assertIn("TOKEN_LIMIT=128000", tum_tg)
        self.assertIn("TOKEN_LIMIT=128000", tum_oc)
        self.assertEqual(_maskele("MAX_TOKENS=4096"), "MAX_TOKENS=4096")


class A2TelegramAkisTest(unittest.TestCase):
    def test_a2_offset_isleden_sonra_kaydedilir_zehirli_guncelleme_ve_dur_istegi(self):
        with tempfile.TemporaryDirectory() as td:
            yol = Path(td) / "durum.json"
            durum = A.Durum(yol)
            durum.v.update(chat_id=42, user_id=7)
            durum.kaydet()

            u1 = {"update_id": 10, "message": {"message_id": 1, "chat": {"id": 42, "type": "private"},
                                               "from": {"id": 7}, "text": "/aktif"}}
            u2 = {"update_id": 11, "message": {"message_id": 2, "chat": {"id": 42, "type": "private"},
                                               "from": {"id": 7}, "text": "/aktif"}}

            # 1) isle(u1) sırasında çökme (SystemExit): offset ilerlememiş olmalı
            class TG1(SahteTG):
                def guncellemeler(self, offset):
                    return [u1, u2]

            bot1 = Bot(TG1(), SahteOC([]), ayar(dizinler=[td]), durum, uyku=lambda s: None, izleme_aralik=0)
            bot1.isle = lambda u: (_ for _ in ()).throw(SystemExit(1))
            with self.assertRaises(SystemExit):
                bot1.calistir()
            self.assertEqual(A.Durum(yol).v["offset"], 0)

            # 2) isle(u1) normal Exception fırlatırsa yakalanır, offset ilerler (zehirli döngü olmaz);
            #    bu arada dur_istegi set edilirse u2 işlenmez.
            durum2 = A.Durum(yol)
            tg2 = TG1()
            bot2 = Bot(tg2, SahteOC([]), ayar(dizinler=[td]), durum2, uyku=lambda s: None, izleme_aralik=0)
            islenenler = []

            def zehirli(u):
                islenenler.append(u["update_id"])
                bot2.dur_istegi.set()
                raise RuntimeError("zehirli guncelleme")

            bot2.isle = zehirli
            bot2.calistir()
            self.assertEqual(islenenler, [10])
            disk = A.Durum(yol)
            self.assertEqual(disk.v["offset"], 11)
            self.assertIn(10, disk.v["islenen_guncellemeler"])
            self.assertTrue(any("hata oluştu" in g["metin"] for g in tg2.giden))

    def test_a2_sinirli_200_defter_yinelenen_update_id_atlar(self):
        with tempfile.TemporaryDirectory() as td:
            durum = A.Durum(Path(td) / "durum.json")
            durum.v.update(chat_id=42, user_id=7)
            oc = SahteOC([oturum("ses_cat", "Cat", 1)])
            tg = SahteTG()
            bot = Bot(tg, oc, ayar(dizinler=[td]), durum, uyku=lambda s: None, izleme_aralik=0)
            durum.v["asistan_sid"] = "ses_cat"

            for uid in range(1, 206):
                bot.isle({"update_id": uid, "message": {"message_id": uid, "chat": {"id": 42, "type": "private"},
                                                        "from": {"id": 7}, "text": "/aktif"}})
            self.assertEqual(len(durum.v["islenen_guncellemeler"]), 200)
            self.assertEqual(durum.v["islenen_guncellemeler"][0], 6)
            self.assertEqual(durum.v["islenen_guncellemeler"][-1], 205)

            onceki_giden = len(tg.giden)
            # 205 zaten işlendi → yinelenen teslim atlanır
            bot.isle({"update_id": 205, "message": {"message_id": 205, "chat": {"id": 42, "type": "private"},
                                                    "from": {"id": 7}, "text": "/aktif"}})
            self.assertEqual(len(tg.giden), onceki_giden)

    def test_a2_gercek_http_429_retry_after_giden_kilidi_ve_duzenle_kisaltma(self):
        kilit = threading.Lock()
        durum_map = {"mod": "429", "sayac": 0, "sirali": [], "mid": 0}

        def handler(yontem, veri):
            if yontem == "sendMessage":
                with kilit:
                    mod = durum_map["mod"]
                    durum_map["sayac"] += 1
                    n = durum_map["sayac"]
                if mod == "429" and n <= 2:
                    return 429, {"ok": False, "description": "Too Many Requests", "parameters": {"retry_after": 0.15}}
                if mod == "429_uzun":
                    return 429, {"ok": False, "description": "Too Many Requests", "parameters": {"retry_after": 25}}
                if mod == "429_kes":
                    return 429, {"ok": False, "description": "Too Many Requests", "parameters": {"retry_after": 10}}
                if mod == "es_zamanli":
                    time.sleep(0.03)
                    with kilit:
                        durum_map["sirali"].append(veri["text"][0])
                        durum_map["mid"] += 1
                        mid = durum_map["mid"]
                    return 200, {"ok": True, "result": {"message_id": mid}}
                with kilit:
                    durum_map["mid"] += 1
                    mid = durum_map["mid"]
                return 200, {"ok": True, "result": {"message_id": mid}}
            if yontem == "editMessageText":
                return 200, {"ok": True, "result": True}
            return 200, {"ok": True, "result": []}

        srv = _YerelTG(handler)
        try:
            dur = threading.Event()
            tg = Telegram("123456:ABCDEF_ghijklm", dur_istegi=dur, taban=srv.taban)

            # 1) HTTP 429 retry_after=0.15 iki kez, 3. denemede 200 OK
            t0 = time.monotonic()
            idler = tg.gonder(42, "merhaba")
            gecen = time.monotonic() - t0
            self.assertEqual(len(idler), 1)
            self.assertEqual(durum_map["sayac"], 3)
            self.assertGreaterEqual(gecen, 0.25)

            # 2) retry_after > 15 sn → beklemeden TelegramHata(retry_after=25.0)
            durum_map["mod"] = "429_uzun"
            durum_map["sayac"] = 0
            t0 = time.monotonic()
            with self.assertRaises(TelegramHata) as c:
                tg.gonder(42, "uzun")
            self.assertLess(time.monotonic() - t0, 1.0)
            self.assertEqual(c.exception.retry_after, 25.0)
            self.assertEqual(durum_map["sayac"], 1)

            # 3) HTTP 429 beklemesi dur_istegi ile hemen kesilir
            durum_map["mod"] = "429_kes"
            durum_map["sayac"] = 0
            z = threading.Timer(0.1, dur.set)
            z.start()
            t0 = time.monotonic()
            try:
                with self.assertRaises(TelegramHata) as c2:
                    tg.gonder(42, "kes")
            finally:
                z.cancel()
            self.assertLess(time.monotonic() - t0, 1.0)
            self.assertEqual(c2.exception.retry_after, 10.0)

            # 4) İki eşzamanlı 3 parçalı gönderim birbirine karışmaz (giden kilidi)
            dur.clear()
            durum_map["mod"] = "es_zamanli"
            durum_map["sirali"] = []
            t1 = threading.Thread(target=lambda: tg.gonder(42, "A" * 10000))
            t2 = threading.Thread(target=lambda: tg.gonder(42, "B" * 10000))
            t1.start()
            t2.start()
            t1.join(5)
            t2.join(5)
            self.assertIn(durum_map["sirali"], [["A", "A", "A", "B", "B", "B"], ["B", "B", "B", "A", "A", "A"]])

            # 5) duzenle() 6000 karakterlik metni ≤4000 UTF-16 birimine kesip "… (kısaltıldı)" ekler
            tg.duzenle(42, 1, "X" * 6000)
            duz_istek = [v for y, v in srv.istekler if y == "editMessageText"][-1]
            self.assertLessEqual(len(duz_istek["text"].encode("utf-16-le")) // 2, 4000)
            self.assertTrue(duz_istek["text"].endswith("… (kısaltıldı)"))
        finally:
            srv.kapat()


class A3DurumDayaniklilikTest(unittest.TestCase):
    def test_a3_bak_dizin_fsync_ic_ice_dogrulama_ve_tek_kurtarma_bildirimi(self):
        with tempfile.TemporaryDirectory() as td:
            yol = Path(td) / "durum.json"
            fsync_cagrilar = []
            asil_dizin_fsync = A._dizin_fsync

            def izle(dizin):
                fsync_cagrilar.append(dizin)
                return asil_dizin_fsync(dizin)

            with mock.patch.object(A, "_dizin_fsync", side_effect=izle):
                d = A.Durum(yol)
                d.v.update(chat_id=42, user_id=7, offset=10, sayac=3, asistan_sid="ses_cat",
                           mesaj_oturum={"100": "ses_cat"}, bekleyen={"1": {"tur": "izin"}},
                           izlenen={"m1": {"sid": "ses_cat", "mesaj_id": "m1", "metin": "x", "mid": 5,
                                           "durum_mid": None, "gonderim_ms": 0, "basla": time.time()}})
                d.kaydet()
                d.v["offset"] = 11
                d.kaydet()

            self.assertTrue(any(x == Path(td) for x in fsync_cagrilar))
            bak = yol.with_name("durum.json.bak")
            self.assertTrue(bak.is_file())
            self.assertEqual(stat.S_IMODE(bak.stat().st_mode), 0o600)
            self.assertEqual(json.loads(bak.read_text(encoding="utf-8"))["offset"], 10)

            # (a) Kesik JSON, (b) iç içe şema hataları: hepsinde çökmeden .bak'ten kurtarır
            bozuklar = [
                "{",
                json.dumps({"mesaj_oturum": {"bad": "s1"}, "bekleyen": None, "sayac": "x"}),
                json.dumps({"offset": True, "asistan_sid": 5, "izlenen": {"m1": "bozuk"}}),
            ]
            for icerik in bozuklar:
                yol.write_text(icerik, encoding="utf-8")
                kurt = A.Durum(yol)
                self.assertEqual(kurt.v["chat_id"], 42)
                self.assertEqual(kurt.v["user_id"], 7)
                self.assertEqual(kurt.v["offset"], 10)
                self.assertIsNotNone(kurt.kurtarma_notu)
                self.assertTrue(list(Path(td).glob("durum.json.bozuk-*")))

            # Bot açılınca sahibe kurtarma bildirimini YALNIZ BİR KEZ gönderir
            tg = SahteTG()
            sayac = {"n": 0}

            def gunc(offset):
                sayac["n"] += 1
                if sayac["n"] >= 2:
                    bot.dur_istegi.set()
                return []

            tg.guncellemeler = gunc
            bot = Bot(tg, SahteOC([oturum("ses_cat", "Cat", 1)]), ayar(dizinler=[td]), kurt,
                      uyku=lambda s: time.sleep(0.01), izleme_aralik=0)
            bot.calistir()
            for th in list(bot.izleyiciler):
                th.join(2)
            self.assertEqual(sum("kurtarıldı" in g["metin"] for g in tg.giden), 1)
            self.assertIsNone(kurt.kurtarma_notu)

            # Hem durum.json hem durum.json.bak bozuksa boş durumla başlar
            yol.write_text('{"offset": "bad"}', encoding="utf-8")
            bak.write_text('{"mesaj_oturum": {"x": 1}}', encoding="utf-8")
            bos = A.Durum(yol)
            self.assertIsNone(bos.v["chat_id"])
            self.assertEqual(bos.v["offset"], 0)
            self.assertIsNone(bos.kurtarma_notu)


class A5KapanisVeKomutTest(Ortam):
    def test_a5_sigterm_60sn_kesinti_beklemesini_hemen_keser(self):
        class DaimaBozukTG(SahteTG):
            def guncellemeler(self, offset):
                raise TelegramHata("getUpdates: HTTP 502 Bad Gateway", kod=502)

        bot = Bot(DaimaBozukTG(), self.oc, self.ayar, self.durum)
        bot.izlemeleri_surdur = lambda: 0
        # 60 sn geri çekilme adımına hızlı ulaş, o adımda gerçek dur_istegi.wait(60) çalışsın
        gercek_bekle = bot._bekle
        girildi = threading.Event()

        def hizli_sonra_gercek(sn):
            if sn >= 60:
                girildi.set()
                gercek_bekle(sn)

        bot.uyku = hizli_sonra_gercek
        eski = signal.getsignal(signal.SIGTERM)
        zamanlayici = None

        def tetikle():
            if girildi.wait(2.0):
                time.sleep(0.1)
                os.kill(os.getpid(), signal.SIGTERM)

        tetik_t = threading.Thread(target=tetikle, daemon=True)
        try:
            tetik_t.start()
            t0 = time.monotonic()
            bot.calistir()
            gecen = time.monotonic() - t0
        finally:
            tetik_t.join(2)
            signal.signal(signal.SIGTERM, eski)
        self.assertTrue(girildi.is_set())
        self.assertLess(gecen, 2.0, "SIGTERM 60 sn Telegram kesinti beklemesini kesmedi")
        self.assertTrue(bot.dur_istegi.is_set())

    def test_ag_hatasinda_yoklama_arasi_kisa_kalir(self):
        class KopukTG(SahteTG):
            def guncellemeler(self, offset):
                raise TelegramHata("getUpdates: ağ hatası (URLError)")

        bot = Bot(KopukTG(), self.oc, self.ayar, self.durum)
        bot.izlemeleri_surdur = lambda: 0
        bot._arka_planda = lambda *a, **k: None
        bot._sinyal_kur = lambda: None
        beklemeler = []

        def uyku(sn):
            beklemeler.append(sn)
            if len(beklemeler) >= 8:
                bot.dur_istegi.set()

        bot.uyku = uyku
        bot.calistir()
        self.assertEqual(beklemeler, [1, 2, 4, 5, 5, 5, 5, 5])

    def test_a5_dur_istegi_izleyici_uykusunu_hemen_keser(self):
        bot = Bot(self.tg, self.oc, self.ayar, self.durum, izleme_aralik=30.0)
        kayit = {"sid": "ses_cat", "mesaj_id": "m1", "metin": "x", "mid": 5, "durum_mid": None,
                 "gonderim_ms": 0, "basla": time.time()}
        t = threading.Thread(target=bot.izle, args=(kayit,), daemon=True)
        t.start()
        time.sleep(0.1)
        self.assertTrue(t.is_alive())
        t0 = time.monotonic()
        bot.dur_istegi.set()
        t.join(2.0)
        gecen = time.monotonic() - t0
        self.assertFalse(t.is_alive(), "izleyici uykusu dur_istegi ile kesilmedi")
        self.assertLess(gecen, 1.0)

    def test_a5_komutlari_kaydet_ilk_basarili_getupdates_sonrasi_yeniden_denenir(self):
        set_sayisi = [0]
        poll_sayisi = [0]

        class BaslangicBozukTG(SahteTG):
            def cagir(self, yontem, **param):
                if yontem == "setMyCommands":
                    set_sayisi[0] += 1
                    if set_sayisi[0] == 1:
                        raise TelegramHata("setMyCommands: ağ hatası (URLError)")
                return super().cagir(yontem, **param)

            def guncellemeler(self, offset):
                poll_sayisi[0] += 1
                if poll_sayisi[0] == 1:
                    raise TelegramHata("getUpdates: ağ hatası")
                if poll_sayisi[0] >= 3:
                    bot.dur_istegi.set()
                return []

        bot = Bot(BaslangicBozukTG(), self.oc, self.ayar, self.durum, uyku=lambda s: None, izleme_aralik=0)
        bot.calistir()
        # 1. başlangıç başarısız, 2. ilk başarılı getUpdates sonrası başarılı, 3. poll'da tekrar çağrılmaz
        self.assertEqual(set_sayisi[0], 2)



if __name__ == "__main__":
    unittest.main()
