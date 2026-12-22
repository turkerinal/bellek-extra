import copy
import io
import json
import os
import stat
import tempfile
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

_ILK_DURUM = tempfile.TemporaryDirectory()
os.environ["BELLEK_SERVIS_DURUM"] = _ILK_DURUM.name

from bellek_servis import ayar as A, eylem  # noqa: E402
from bellek_servis.denetim import Denetci  # noqa: E402
from bellek_servis.servis import birim_metinleri, tur  # noqa: E402

ZINCIR = ["opencode", "claude:sonnet", "agy"]  # teşhis varsayılan kapalı; onu sınayan testler açar
SIMDI = datetime(2026, 1, 2, tzinfo=timezone.utc)


class Sahte:
    def __init__(self):
        self.cagrilar = []
        self.aktif = "active"
        self.doktor = {"errors": [], "warnings": []}
        self.dusen_cli = set()

    def __call__(self, a, cwd=None, sure=0):
        self.cagrilar.append(a)
        if a[0] == "systemctl":
            if a[2] == "is-enabled":
                return 0, "enabled\n", ""
            if a[2] == "is-active":
                return 0, self.aktif, ""
            return 0, "", ""
        k = a[1]
        if k == "doctor":
            return 0, json.dumps(self.doktor), ""
        if k == "senkron":
            return 0, '{"otomatik": false}', ""
        if k == "gece":
            return 0, '{"enabled": false}', ""
        if k == "hata":
            return 0, "[]", ""
        if k == "backup":
            Path(a[a.index("--out") + 1]).write_text("x")
        if k == "devret":
            if a[a.index("--to") + 1] in self.dusen_cli:
                return 1, "", "kota"
            return 0, '{"ok": true, "result": "neden bulundu"}', ""
        return 0, "{}", ""


class Tur(unittest.TestCase):
    def setUp(self):
        self.s = Sahte()
        ayar = {**copy.deepcopy(A.VARSAYILAN), "teshis_zinciri": list(ZINCIR)}
        ayar["birimler"] = ["x.service"]
        self.d = Denetci(ayar, self.s, SIMDI)
        self.durum = A.durum_oku()
        self.giden = []

    def kos(self, t=1000000.0, gider=True):
        return tur(self.d, self.durum, lambda m: self.giden.append(m) or gider, saat=t, yerel_saat=0)

    def test_saglikliyken_sessiz(self):
        self.kos()
        self.assertEqual(self.giden, [])

    def test_onar_bildir_bir_kez_teshis_duzeldi(self):
        self.s.aktif = "failed"
        self.kos(1000000)
        self.assertIn("yeniden başlatıldı", self.giden[-1])
        self.kos(1000900)
        self.assertIn("neden bulundu", self.giden[-1])
        self.kos(1001800)
        self.assertEqual(len(self.giden), 2)
        self.assertEqual(sum("restart" in c for c in self.s.cagrilar), 1)
        self.s.aktif = "active"
        self.kos(1002700)
        # 2 turluk düzelme histerezisi: ilk sağlıklı turda henüz "Düzeldi" gitmez.
        self.assertEqual(len(self.giden), 2)
        self.kos(1003600)
        self.assertIn("Düzeldi", self.giden[-1])

    def test_teshis_zinciri(self):
        self.s.dusen_cli = {"opencode"}
        self.assertIn("claude:sonnet", eylem.teshis(self.d, [{"metin": "m"}]))
        self.s.dusen_cli = {"opencode", "claude", "agy"}
        self.assertIn("alınamadı", eylem.teshis(self.d, [{"metin": "m"}]))

    def test_gonderilemeyen_bildirim_kaybolmaz(self):
        self.s.doktor = {"errors": ["indeks bozuk"], "warnings": []}
        self.kos(gider=False)
        self.s.doktor = {"errors": [], "warnings": []}
        self.kos(1000900)
        self.assertIn("indeks bozuk", self.giden[-1])
        self.assertEqual(self.durum["kuyruk"], [])

    def test_denetim_cokerse_hata(self):
        self.s.doktor = None
        self.d.calis = lambda a, cwd=None, sure=0: (127, "", "yok")
        self.assertTrue(any(x["anahtar"] == "denetim:doktor" for x in self.d.hepsi()))


class DenetimDuzeltmeleri(unittest.TestCase):
    def _denetci(self, calis, simdi=SIMDI, **ayar_ek):
        ayar = {**copy.deepcopy(A.VARSAYILAN), "teshis_zinciri": list(ZINCIR)}
        ayar["birimler"] = ["x.service"]
        ayar.update(ayar_ek)
        return Denetci(ayar, calis, simdi)

    def test_onar_senkron_otomatik_bayragi_kullanir(self):
        cagrilar = []

        def calis(a, cwd=None, sure=0):
            cagrilar.append(a)
            return 0, "ok", ""

        d = self._denetci(calis)
        ok, not_ = eylem.onar(d, "senkron")
        self.assertTrue(ok)
        self.assertIn("senkron", not_)
        self.assertEqual(cagrilar[0][1:], ["sync", "--otomatik"])

    def test_doktor_ayni_koklu_hatalari_yutmaz(self):
        s = Sahte()
        s.doktor = {
            "errors": [
                "doğrulanmamış not: a.md",
                "doğrulanmamış not: b.md",
            ],
            "warnings": [],
        }
        d = self._denetci(s)
        bulgular = d.doktor()
        self.assertEqual(len(bulgular), 1)
        self.assertIn("a.md", bulgular[0]["metin"])
        self.assertIn("b.md", bulgular[0]["metin"])

        with tempfile.TemporaryDirectory() as td, mock.patch.object(A, "DURUM_DIZINI", Path(td)):
            durum = A.durum_oku()
            giden = []
            tur(d, durum, lambda m: giden.append(m) or True, saat=1000000.0, yerel_saat=0)
            self.assertTrue(giden)
            self.assertIn("a.md", giden[0])
            self.assertIn("b.md", giden[0])

    def test_senkron_kritik_sozluk_duzgun_bicimlenir(self):
        def calis(a, cwd=None, sure=0):
            return 0, json.dumps({
                "otomatik": True,
                "art_arda_hata": 4,
                "kritik": {"hata": "push zaman asimi", "art_arda_hata": 4, "ilk_hata": "2026-01-01T00:00:00Z"},
                "son": {"hata": "push zaman asimi"},
            }), ""

        d = self._denetci(calis)
        bulgular = d.senkron()
        self.assertEqual(len(bulgular), 1)
        self.assertIn("push zaman asimi", bulgular[0]["metin"])
        self.assertNotIn("{'", bulgular[0]["metin"])
        self.assertEqual(bulgular[0]["onarim"], "senkron")

    def test_gece_naive_ts_ve_gecikme(self):
        def calis(a, cwd=None, sure=0):
            return 0, json.dumps({
                "enabled": True,
                "last_run": {"ok": True, "ts": "2025-12-31T00:00:00"},
            }), ""

        d = self._denetci(calis, simdi=datetime(2026, 1, 2, 12, 0, tzinfo=timezone.utc), gece_azami_saat=36)
        bulgular = d.gece()
        self.assertEqual(len(bulgular), 1)
        self.assertEqual(bulgular[0]["anahtar"], "gece")
        self.assertEqual(bulgular[0]["onarim"], "gece")

    def test_motor_hatalari_liste_degilse_denetim_hatasi(self):
        def calis(a, cwd=None, sure=0):
            if a[0] == "systemctl":
                return 0, "disabled\n", ""
            if a[1] == "hata":
                return 0, '{"hata": "sozluk"}', ""
            if a[1] == "doctor":
                return 0, '{"errors": [], "warnings": []}', ""
            return 0, '{"otomatik": false, "enabled": false}', ""

        d = self._denetci(calis)
        bulgular = d.hepsi()
        self.assertTrue(any(b["anahtar"] == "denetim:motor_hatalari" for b in bulgular))

    def test_birimler_systemctl_erisim_hatasi_sessiz_gecilmez(self):
        def dbus_hatasi(a, cwd=None, sure=0):
            if a[0] == "systemctl":
                return 1, "", "Failed to connect to bus: No such file or directory\n"
            return 0, '{"errors": [], "warnings": [], "otomatik": false, "enabled": false}', ""

        d = self._denetci(dbus_hatasi)
        with self.assertRaises(RuntimeError):
            d.birimler()
        self.assertTrue(any(b["anahtar"] == "denetim:birimler" for b in d.hepsi()))

        def birim_yok(a, cwd=None, sure=0):
            if a[0] == "systemctl":
                return 1, "", "Failed to get unit file state for x.service: No such file or directory\n"
            return 0, "{}", ""

        self.assertEqual(self._denetci(birim_yok).birimler(), [])

        def devre_disi(a, cwd=None, sure=0):
            return 1, "disabled\n", ""

        self.assertEqual(self._denetci(devre_disi).birimler(), [])

    def test_yedekle_yerel_gun_ve_canary_hatasinda_mevcut_arsiv_korunur(self):
        with tempfile.TemporaryDirectory() as td, mock.patch.object(A, "DURUM_DIZINI", Path(td)):
            canary_ok = True

            def calis(a, cwd=None, sure=0):
                if a[1] == "backup":
                    Path(a[a.index("--out") + 1]).write_text("yeni-arsiv", encoding="utf-8")
                    return 0, "", ""
                if a[1] == "canary":
                    return (0, "", "") if canary_ok else (12, "", "doctor failed")
                return 0, "{}", ""

            # UTC'de hâlâ 2026-01-02 22:00 iken yerel gün 2026-01-03
            d = self._denetci(calis, simdi=datetime(2026, 1, 2, 22, 0, tzinfo=timezone.utc), yedek_adet=7)
            self.assertIsNone(eylem.yedekle(d, gun="2026-01-03"))
            hedef = Path(td) / "yedek" / "bellek-20260103.tar.gz"
            self.assertTrue(hedef.is_file())
            self.assertFalse((Path(td) / "yedek" / "bellek-20260102.tar.gz").exists())
            hedef.write_text("saglam-arsiv", encoding="utf-8")

            canary_ok = False
            hata = eylem.yedekle(d, gun="2026-01-03")
            self.assertIsNotNone(hata)
            self.assertIn("canary", hata)
            self.assertEqual(hedef.read_text(encoding="utf-8"), "saglam-arsiv")
            self.assertEqual(list((Path(td) / "yedek").glob("*.tmp")), [])

    def test_yeni_kasada_az_kayit_yedegi_dusurmez_dusen_denetim_dusurur(self):
        def dene(rc, sonuc):
            def calis(a, cwd=None, sure=0):
                if a[1] == "backup":
                    Path(a[a.index("--out") + 1]).write_text("arsiv", encoding="utf-8")
                    return 0, "", ""
                return rc, json.dumps(sonuc), ""
            with tempfile.TemporaryDirectory() as td, mock.patch.object(A, "DURUM_DIZINI", Path(td)):
                hata = eylem.yedekle(self._denetci(calis), gun="2026-01-03")
                return hata, (Path(td) / "yedek" / "bellek-20260103.tar.gz").is_file()

        gecen, yok, dusen = ({"check": "x", "ok": ok} for ok in (True, None, False))
        self.assertEqual(dene(14, {"exit_code": 14, "spots": [gecen, yok], "error": "anlamlı değil"}), (None, True))
        for rc, sonuc in ((14, {"exit_code": 14, "spots": [gecen, dusen], "error": "spot başarısız"}),
                          (14, {"exit_code": 14, "error": "ayrıntı yok"}),
                          (12, {"exit_code": 12, "spots": [gecen], "error": "doctor"})):
            hata, var = dene(rc, sonuc)
            self.assertIn(sonuc["error"], hata)
            self.assertFalse(var)

    def test_telegram_uzun_mesaji_parcalar_ve_yonlendirmeyi_reddeder(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td)
            (p / "token").write_text("123456:ABCDEF_ghijklm\n", encoding="utf-8")
            (p / "durum.json").write_text(json.dumps({"chat_id": 42}), encoding="utf-8")
            ayar = {**copy.deepcopy(A.VARSAYILAN), "teshis_zinciri": list(ZINCIR)}
            ayar["telegram_ayar"] = str(p)
            ayar["telegram_durum"] = str(p / "durum.json")

            gonderilen = []

            class Yanit(io.BytesIO):
                def __enter__(self):
                    return self

                def __exit__(self, *a):
                    self.close()

            def sahte_ac(req, timeout=0):
                veri = json.loads(req.data.decode("utf-8"))
                gonderilen.append(veri["text"])
                return Yanit(b'{"ok": true}')

            uzun = "\n".join(f"satir-{i:04d} " + ("a" * 40) for i in range(200))
            self.assertTrue(eylem.telegram(ayar, uzun, ac=sahte_ac))
            self.assertGreaterEqual(len(gonderilen), 3)
            self.assertTrue(all(len(x) <= 3900 for x in gonderilen))
            self.assertEqual("\n".join(gonderilen), uzun)

            # Yönlendirme işleyicisi token sızıntısını engellemek için None döndürür.
            yon = eylem._YonlendirmeYok()
            self.assertIsNone(yon.redirect_request(None, None, 302, "Found", {}, "https://evil.example/"))

    def test_kuyruk_parcalama_ve_kismi_basarida_cift_gonderim_yok(self):
        with tempfile.TemporaryDirectory() as td, mock.patch.object(A, "DURUM_DIZINI", Path(td)):
            s = Sahte()
            d = self._denetci(s)
            durum = A.durum_oku()
            durum["gunluk"] = "1970-01-12"
            durum["kuyruk"] = ["A" * 2000, "B" * 2000, "C" * 2000]
            giden = []

            def kismi_bildir(m):
                giden.append(m)
                return len(giden) == 1  # İlk parça gider, ikinci başarısız olur

            tur(d, durum, kismi_bildir, saat=1000000.0, yerel_saat=0)
            self.assertEqual(len(giden), 2)
            self.assertIn("A" * 2000, giden[0])
            self.assertEqual(durum["kuyruk"], ["B" * 2000, "C" * 2000])

            # Sonraki turda yalnız B ve C gider; A tekrar gönderilmez.
            giden2 = []
            tur(d, durum, lambda m: giden2.append(m) or True, saat=1000900.0, yerel_saat=0)
            self.assertEqual(len(giden2), 2)
            self.assertIn("B" * 2000, giden2[0])
            self.assertIn("C" * 2000, giden2[1])
            self.assertEqual(durum["kuyruk"], [])

    def test_ayar_bozuk_durum_ve_yetki_0600(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td)
            with mock.patch.object(A, "DURUM_DIZINI", p), mock.patch.object(A, "AYAR_DIZINI", p):
                (p / "durum.json").write_text("[]", encoding="utf-8")
                d1 = A.durum_oku()
                self.assertIsInstance(d1["sorunlar"], dict)
                self.assertTrue(any("bozuktu" in m for m in d1["kuyruk"]))
                self.assertTrue(list(p.glob("durum.json.bozuk-*")))

                (p / "durum.json").write_text('{"kuyruk": null}', encoding="utf-8")
                d2 = A.durum_oku()
                self.assertIsInstance(d2["kuyruk"], list)
                self.assertTrue(any("bozuktu" in m for m in d2["kuyruk"]))

                A.durum_yaz(d2)
                mod = stat.S_IMODE((p / "durum.json").stat().st_mode)
                self.assertEqual(mod, 0o600)

                (p / "ayar.json").write_text("[]", encoding="utf-8")
                with self.assertRaises(ValueError):
                    A.yukle()

    def test_birim_metinleri_onfailure_ve_kacis(self):
        metinler = birim_metinleri(A.VARSAYILAN, Path("/tmp/kok%dir"))
        svc = metinler["bellek-servis.service"]
        self.assertIn("WorkingDirectory=/tmp/kok%%dir", svc)

    def test_hata_bildir_yalniz_kullanicinin_sablonu_varsa(self):
        with tempfile.TemporaryDirectory() as td, mock.patch.dict(os.environ, {"HOME": td}):
            self.assertNotIn("OnFailure", birim_metinleri(A.VARSAYILAN, Path("/k"))["bellek-servis.service"])
            birim = Path(td) / ".config/systemd/user"
            birim.mkdir(parents=True)
            (birim / "hata-bildir@.service").write_text("[Service]\n", encoding="utf-8")
            self.assertIn("OnFailure=hata-bildir@%n.service\n\n[Service]",
                          birim_metinleri(A.VARSAYILAN, Path("/k"))["bellek-servis.service"])


class SentezRegresyonTest(unittest.TestCase):
    def _denetci(self, calis, simdi=SIMDI, **ayar_ek):
        ayar = {**copy.deepcopy(A.VARSAYILAN), "teshis_zinciri": list(ZINCIR)}
        ayar["birimler"] = ["x.service"]
        ayar.update(ayar_ek)
        return Denetci(ayar, calis, simdi)

    def test_a2_telegram_429_retry_after_gercek_http_sunucusu(self):
        import http.server
        import threading
        import time

        durum_sayac = {"istekler": 0, "yanitlar": []}

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                n = int(self.headers.get("Content-Length", "0"))
                _ = self.rfile.read(n)
                durum_sayac["istekler"] += 1
                kod, govde = durum_sayac["yanitlar"].pop(0)
                ham = json.dumps(govde).encode("utf-8")
                self.send_response(kod)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(ham)))
                self.end_headers()
                self.wfile.write(ham)

            def log_message(self, *a):
                pass

        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        port = srv.server_address[1]
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            with tempfile.TemporaryDirectory() as td:
                p = Path(td)
                (p / "token").write_text("123456:ABCDEF_ghijklm\n", encoding="utf-8")
                (p / "durum.json").write_text(json.dumps({"chat_id": 42}), encoding="utf-8")
                ayar = {**copy.deepcopy(A.VARSAYILAN), "teshis_zinciri": list(ZINCIR)}
                ayar["telegram_ayar"] = str(p)
                ayar["telegram_durum"] = str(p / "durum.json")
                taban = f"http://127.0.0.1:{port}"

                # 2 kez HTTP 429 (retry_after=0.15), 3. denemede 200 OK
                durum_sayac["yanitlar"] = [
                    (429, {"ok": False, "parameters": {"retry_after": 0.15}}),
                    (429, {"ok": False, "parameters": {"retry_after": 0.15}}),
                    (200, {"ok": True, "result": {"message_id": 1}}),
                ]
                t0 = time.monotonic()
                self.assertTrue(eylem.telegram(ayar, "deneme", taban=taban))
                gecen = time.monotonic() - t0
                self.assertEqual(durum_sayac["istekler"], 3)
                self.assertGreaterEqual(gecen, 0.25)

                # retry_after > 15 sn ise beklemeden False döner
                durum_sayac["istekler"] = 0
                durum_sayac["yanitlar"] = [
                    (429, {"ok": False, "parameters": {"retry_after": 25}}),
                ]
                t0 = time.monotonic()
                self.assertFalse(eylem.telegram(ayar, "uzun", taban=taban))
                self.assertLess(time.monotonic() - t0, 1.0)
                self.assertEqual(durum_sayac["istekler"], 1)

                # 3 kez üst üste 429 → en çok 2 yeniden deneme (toplam 3 istek) sonra False
                durum_sayac["istekler"] = 0
                durum_sayac["yanitlar"] = [
                    (429, {"ok": False, "parameters": {"retry_after": 0.05}}),
                    (429, {"ok": False, "parameters": {"retry_after": 0.05}}),
                    (429, {"ok": False, "parameters": {"retry_after": 0.05}}),
                ]
                self.assertFalse(eylem.telegram(ayar, "yok", taban=taban))
                self.assertEqual(durum_sayac["istekler"], 3)
        finally:
            srv.shutdown()
            srv.server_close()

    def test_a3_bak_dizin_fsync_ve_ic_ice_bozulma_kurtarma(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td)
            with mock.patch.object(A, "DURUM_DIZINI", p):
                d1 = A.durum_oku()
                d1["onarimlar"]["senkron"] = 100.0
                d1["teshisler"] = [10.5]
                fsync_cagrilar = []
                asil_dizin_fsync = A._dizin_fsync

                def izle_dizin_fsync(dizin):
                    fsync_cagrilar.append(dizin)
                    return asil_dizin_fsync(dizin)

                with mock.patch.object(A, "_dizin_fsync", side_effect=izle_dizin_fsync):
                    A.durum_yaz(d1)
                    d2 = copy.deepcopy(d1)
                    d2["onarimlar"]["senkron"] = 200.0
                    A.durum_yaz(d2)

                self.assertTrue(any(x == p for x in fsync_cagrilar))
                bak = p / "durum.json.bak"
                self.assertTrue(bak.is_file())
                self.assertEqual(stat.S_IMODE(bak.stat().st_mode), 0o600)
                self.assertEqual(json.loads(bak.read_text(encoding="utf-8"))["onarimlar"]["senkron"], 100.0)

                # İç içe şema bozulması: sorunlar dict değil, teshisler string, kuyruk int
                (p / "durum.json").write_text(
                    json.dumps({"sorunlar": {"k": "bad"}, "teshisler": ["nan"], "kuyruk": [42]}),
                    encoding="utf-8",
                )
                kurt = A.durum_oku()
                self.assertEqual(kurt["onarimlar"]["senkron"], 100.0)
                self.assertEqual(kurt["teshisler"], [10.5])
                self.assertTrue(list(p.glob("durum.json.bozuk-*")))
                self.assertTrue(any("yedekten (.bak) kurtarıldı" in m for m in kurt["kuyruk"]))

                # Sonlu olmayan onarimlar / bool değerler de reddedilir; .bak de bozuksa temiz başlar
                (p / "durum.json").write_text('{"onarimlar": {"a": true}}', encoding="utf-8")
                (p / "durum.json.bak").write_text('{"teshisler": [NaN]}', encoding="utf-8")
                temiz = A.durum_oku()
                self.assertEqual(temiz["onarimlar"], {})
                self.assertEqual(temiz["teshisler"], [])
                self.assertTrue(any("bozuktu" in m for m in temiz["kuyruk"]))

    def test_a3_tur_ici_ara_kayitlar_cokmede_korunur(self):
        with tempfile.TemporaryDirectory() as td, mock.patch.object(A, "DURUM_DIZINI", Path(td)):
            s = Sahte()
            s.aktif = "failed"
            d = self._denetci(s)
            durum = A.durum_oku()
            durum["kuyruk"] = ["A" * 2000, "B" * 2000]
            giden = []

            def coken_bildir(m):
                giden.append(m)
                if len(giden) == 2:
                    raise RuntimeError("simulated SIGKILL/timeout")
                return True

            with self.assertRaises(RuntimeError):
                tur(d, durum, coken_bildir, saat=1000000.0, yerel_saat=0, kaydet=lambda: A.durum_yaz(durum))

            # Diskten yeniden yükle: yedek, onarım soğuma süresi ve 1. parti düşümü korunmuş olmalı
            yeniden = A.durum_oku()
            self.assertEqual(yeniden["gunluk"], time.strftime("%Y-%m-%d", time.localtime(1000000.0)))
            self.assertIn("birim:x.service", yeniden["onarimlar"])
            self.assertNotIn("A" * 2000, yeniden["kuyruk"])
            self.assertIn("B" * 2000, yeniden["kuyruk"])

            # İkinci turda onarım tekrarlanmaz, 1. parti tekrar gitmez, 2. parti gider
            giden2 = []
            tur(d, yeniden, lambda m: giden2.append(m) or True, saat=1000900.0, yerel_saat=0,
                kaydet=lambda: A.durum_yaz(yeniden))
            self.assertEqual(sum("restart" in c for c in s.cagrilar), 1)
            self.assertFalse(any("A" * 2000 in m for m in giden2))
            self.assertTrue(any("B" * 2000 in m for m in giden2))

    def test_a3_teshis_oncesi_ara_kayit(self):
        with tempfile.TemporaryDirectory() as td, mock.patch.object(A, "DURUM_DIZINI", Path(td)):
            s = Sahte()
            s.aktif = "failed"
            d = self._denetci(s)
            durum = A.durum_oku()
            tur(d, durum, lambda m: True, saat=1000000.0, yerel_saat=0, kaydet=lambda: A.durum_yaz(durum))
            with mock.patch.object(eylem, "teshis", side_effect=RuntimeError("teshis coktu")):
                with self.assertRaises(RuntimeError):
                    tur(d, durum, lambda m: True, saat=1000900.0, yerel_saat=0, kaydet=lambda: A.durum_yaz(durum))
            yeniden = A.durum_oku()
            self.assertEqual(len(yeniden["teshisler"]), 1)
            self.assertTrue(yeniden["sorunlar"]["birim:x.service"]["teshis"])

    def test_a4_salinim_histerezisi_ve_kotulesme_bildirimi(self):
        with tempfile.TemporaryDirectory() as td, mock.patch.object(A, "DURUM_DIZINI", Path(td)):
            s = Sahte()
            d = self._denetci(s)
            durum = A.durum_oku()
            durum["gunluk"] = time.strftime("%Y-%m-%d", time.localtime(1000000.0))
            giden = []

            def kos(t):
                tur(d, durum, lambda m: giden.append(m) or True, saat=t, yerel_saat=0)

            # 6 tur boyunca failed / active salınımı: yalnız 1 Sorun, 0 Düzeldi, 2. arıza turunda Teşhis
            for i, st in enumerate(["failed", "active", "failed", "active", "failed", "active"]):
                s.aktif = st
                kos(1000000.0 + i * 900)
            self.assertEqual(sum("Sorun:" in m for m in giden), 1)
            self.assertEqual(sum("Düzeldi:" in m for m in giden), 0)
            self.assertEqual(sum("Teşhis (" in m for m in giden), 1)

            # 2. ardışık sağlıklı turda Düzeldi gider
            s.aktif = "active"
            kos(1000000.0 + 6 * 900)
            self.assertEqual(sum("Düzeldi:" in m for m in giden), 1)

            # Kötüleşme bildirimi (sayı artışı + saatte en çok 1 hız sınırı + daralmada sessiz)
            motor_sayisi = [1]

            def motor_sahte(a, cwd=None, sure=0):
                if a[0] != "systemctl" and a[1] == "hata":
                    return 0, json.dumps([{"durum": "acik"}] * motor_sayisi[0]), ""
                return s(a, cwd=cwd, sure=sure)

            d2 = self._denetci(motor_sahte)
            durum2 = A.durum_oku()
            durum2["gunluk"] = time.strftime("%Y-%m-%d", time.localtime(1000000.0))
            giden2 = []
            tur(d2, durum2, lambda m: giden2.append(m) or True, saat=1000000.0, yerel_saat=0)
            self.assertEqual(sum("Sorun:" in m for m in giden2), 1)

            motor_sayisi[0] = 5
            tur(d2, durum2, lambda m: giden2.append(m) or True, saat=1000900.0, yerel_saat=0)
            self.assertEqual(sum("Güncelleme:" in m and "5 açık" in m for m in giden2), 1)

            # 1 saat dolmadan 8'e çıksa da hız sınırına takılır
            motor_sayisi[0] = 8
            tur(d2, durum2, lambda m: giden2.append(m) or True, saat=1001800.0, yerel_saat=0)
            self.assertEqual(sum("Güncelleme:" in m for m in giden2), 1)

            # 1 saat sonra hâlâ 8 (>5): güncelleme gider
            tur(d2, durum2, lambda m: giden2.append(m) or True, saat=1004600.0, yerel_saat=0)
            self.assertEqual(sum("Güncelleme:" in m and "8 açık" in m for m in giden2), 1)

            # 1 saat sonra 3'e düşerse (iyileşme): güncelleme gitmez
            motor_sayisi[0] = 3
            tur(d2, durum2, lambda m: giden2.append(m) or True, saat=1009000.0, yerel_saat=0)
            self.assertEqual(sum("Güncelleme:" in m for m in giden2), 2)

            # Ayrıntı kötüleşmesi (doktor yeni dosya hatası eklendi → Güncelleme; azalınca sessiz)
            s_dok = Sahte()
            s_dok.doktor = {"errors": ["doğrulanmamış not: a.md"], "warnings": []}
            d3 = self._denetci(s_dok)
            durum3 = A.durum_oku()
            durum3["gunluk"] = time.strftime("%Y-%m-%d", time.localtime(1000000.0))
            giden3 = []
            tur(d3, durum3, lambda m: giden3.append(m) or True, saat=1000000.0, yerel_saat=0)
            s_dok.doktor = {"errors": ["doğrulanmamış not: a.md", "doğrulanmamış not: b.md"], "warnings": []}
            tur(d3, durum3, lambda m: giden3.append(m) or True, saat=1000900.0, yerel_saat=0)
            self.assertEqual(sum("Güncelleme:" in m and "b.md" in m for m in giden3), 1)
            s_dok.doktor = {"errors": ["doğrulanmamış not: a.md"], "warnings": []}
            tur(d3, durum3, lambda m: giden3.append(m) or True, saat=1005000.0, yerel_saat=0)
            self.assertEqual(sum("Güncelleme:" in m for m in giden3), 1)

    def test_a4_yedek_basarisizliginda_2_saat_bekleme(self):
        with tempfile.TemporaryDirectory() as td, mock.patch.object(A, "DURUM_DIZINI", Path(td)):
            yedek_cagri = []

            def calis(a, cwd=None, sure=0):
                if a[0] == "systemctl":
                    return 0, ("enabled\n" if a[2] == "is-enabled" else "active\n"), ""
                if a[1] == "backup":
                    yedek_cagri.append(a)
                    Path(a[a.index("--out") + 1]).write_text("x", encoding="utf-8")
                    return 0, "", ""
                if a[1] == "canary":
                    return 12, "", "canary hatasi"
                if a[1] == "doctor":
                    return 0, '{"errors": [], "warnings": []}', ""
                if a[1] == "hata":
                    return 0, "[]", ""
                return 0, '{"otomatik": false, "enabled": false}', ""

            d = self._denetci(calis)
            durum = A.durum_oku()
            for t in (1000000.0, 1000900.0, 1001800.0, 1003600.0, 1007200.0):
                tur(d, durum, lambda m: True, saat=t, yerel_saat=0)
            self.assertEqual(len(yedek_cagri), 2)

    def test_a4_kuyruk_tekillestirme_basi_koruyan_sinir_birim_ve_onfailure(self):
        from bellek_servis.servis import _cikis_kodu, _tur_komutu

        # Birim metinlerinde After=network-online.target ve Wants=network-online.target
        svc = birim_metinleri(A.VARSAYILAN, Path("/tmp/kok"))["bellek-servis.service"]
        self.assertIn("After=network-online.target", svc)
        self.assertIn("Wants=network-online.target", svc)

        with tempfile.TemporaryDirectory() as td, mock.patch.object(A, "DURUM_DIZINI", Path(td)):
            s = Sahte()
            d = self._denetci(s)
            durum = A.durum_oku()
            durum["gunluk"] = time.strftime("%Y-%m-%d", time.localtime(1000000.0))
            durum["kuyruk"] = ["Sorun: kök neden", "Tekrar", "Tekrar", "Tekrar"] + [f"olay-{i}" for i in range(34)]
            tur(d, durum, lambda m: False, saat=1000000.0, yerel_saat=0)
            self.assertEqual(len(durum["kuyruk"]), 30)
            self.assertEqual(durum["kuyruk"][0], "Sorun: kök neden")
            self.assertEqual(durum["kuyruk"][1], "Tekrar (×3)")
            self.assertEqual(durum["kuyruk"][-1], "olay-33")

            # Uyku/suspend koruması: 1. hata t=0, 2. hata t=7200 → gonderim_hata_turu=2 < 4 → çıkış 0
            tur(d, durum, lambda m: False, saat=1007200.0, yerel_saat=0)
            self.assertEqual(durum["gonderim_hata_turu"], 2)
            self.assertEqual(_cikis_kodu(durum, 1007200.0), 0)

            # 3. hata → çıkış hâlâ 0; 4. hata (>3600 sn ve >=4 tur) → çıkış 1
            tur(d, durum, lambda m: False, saat=1008100.0, yerel_saat=0)
            self.assertEqual(_cikis_kodu(durum, 1008100.0), 0)
            tur(d, durum, lambda m: False, saat=1009000.0, yerel_saat=0)
            self.assertEqual(durum["gonderim_hata_turu"], 4)
            self.assertEqual(_cikis_kodu(durum, 1009000.0), 1)

            # 4 ardışık hata 1 saat dolmadan olursa yine 0
            durum_kisa = A.durum_oku()
            durum_kisa["gunluk"] = time.strftime("%Y-%m-%d", time.localtime(1000000.0))
            durum_kisa["kuyruk"] = ["uyari"]
            for i in range(4):
                tur(d, durum_kisa, lambda m: False, saat=1000000.0 + i * 600, yerel_saat=0)
            self.assertEqual(durum_kisa["gonderim_hata_turu"], 4)
            self.assertEqual(_cikis_kodu(durum_kisa, 1001800.0), 0)

            # _tur_komutu uçtan uca çıkış kodu doğrulaması
            A.durum_yaz(durum)
            ayar = {**copy.deepcopy(A.VARSAYILAN), "teshis_zinciri": list(ZINCIR)}
            ayar["birimler"] = ["x.service"]
            with mock.patch("bellek_servis.servis.Denetci", return_value=d), \
                 mock.patch.object(eylem, "telegram", return_value=False), \
                 mock.patch.object(eylem, "telegram_kurulu", return_value=True), \
                 mock.patch("bellek_servis.servis.time.time", return_value=1009900.0):
                self.assertEqual(_tur_komutu(ayar), 1)

    def test_varsayilan_kasa_configden_okunur_ve_bellek_vaulta_duser(self):
        with tempfile.TemporaryDirectory() as td:
            xdg = Path(td) / "cfg"
            ayar_dir = Path(td) / "servis-ayar"
            ayar_dir.mkdir(parents=True)
            with mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": str(xdg)}), \
                 mock.patch.object(A, "AYAR_DIZINI", ayar_dir):
                # config.json yokken ~/bellek-vault
                self.assertEqual(A.yukle()["vault"], str(Path.home() / "bellek-vault"))
                # config.json varken onun vault alanı
                (xdg / "bellek").mkdir(parents=True)
                (xdg / "bellek" / "config.json").write_text(
                    json.dumps({"vault": "/ozel/kasa"}), encoding="utf-8"
                )
                self.assertEqual(A.yukle()["vault"], "/ozel/kasa")
                # servis ayar.json kendi vault alanıyla üstüne yazar
                (ayar_dir / "ayar.json").write_text(
                    json.dumps({"vault": "/servis/kasa"}), encoding="utf-8"
                )
                self.assertEqual(A.yukle()["vault"], "/servis/kasa")

    def test_varsayilan_birimler_ve_ayar_birlestirme(self):
        beklenen = [
            "bellek-gece.timer",
            "telegram-yonlendirici.service",
            "bellek-bakim.timer",
            "bellek-servis.timer",
        ]
        self.assertEqual(A.VARSAYILAN["birimler"], beklenen)
        with tempfile.TemporaryDirectory() as td:
            ayar_dir = Path(td)
            with mock.patch.object(A, "AYAR_DIZINI", ayar_dir):
                # ayar.json yokken tüm varsayılanlar
                self.assertEqual(A.yukle()["birimler"], beklenen)

                # Eski/eksik liste varsayılanı ezmez
                (ayar_dir / "ayar.json").write_text(
                    json.dumps({"birimler": ["bellek-gece.timer"]}), encoding="utf-8"
                )
                self.assertEqual(A.yukle()["birimler"], beklenen)

                # Ek birim tekrar etmeden ve boşlukları temizlenerek eklenir
                (ayar_dir / "ayar.json").write_text(
                    json.dumps({"birimler": ["bellek-gece.timer", " ozel.service ", "ozel.service", ""]}),
                    encoding="utf-8",
                )
                self.assertEqual(A.yukle()["birimler"], [*beklenen, "ozel.service"])

                # Boş liste veya null varsayılanı silmez
                for deger in ([], None):
                    (ayar_dir / "ayar.json").write_text(json.dumps({"birimler": deger}), encoding="utf-8")
                    self.assertEqual(A.yukle()["birimler"], beklenen)

                # Geçersiz tipler reddedilir
                for bozuk in ("tek-metin", [123]):
                    (ayar_dir / "ayar.json").write_text(json.dumps({"birimler": bozuk}), encoding="utf-8")
                    with self.assertRaises(ValueError):
                        A.yukle()

    def test_tur_izlenen_birimleri_duruma_yazar(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td)
            with mock.patch.object(A, "DURUM_DIZINI", p):
                s = Sahte()
                ayar = {**copy.deepcopy(A.VARSAYILAN), "teshis_zinciri": list(ZINCIR)}
                d = Denetci(ayar, s, SIMDI)
                durum = A.durum_oku()
                tur(d, durum, lambda m: True, saat=1000000.0, yerel_saat=0)
                A.durum_yaz(durum)
                okunan = A.durum_oku()
                self.assertEqual(okunan["izlenen_birimler"], A.VARSAYILAN["birimler"])

                # Şema bozulması: izlenen_birimler metin listesi değilse reddedilir
                (p / "durum.json").write_text(json.dumps({"izlenen_birimler": [123]}), encoding="utf-8")
                (p / "durum.json.bak").unlink(missing_ok=True)
                kurt = A.durum_oku()
                self.assertEqual(kurt["izlenen_birimler"], [])
                self.assertTrue(any("bozuktu" in m for m in kurt["kuyruk"]))

    def test_senkron_ayni_hata_surerken_tek_bildirim_duzelince_tek_duzeldi(self):
        with tempfile.TemporaryDirectory() as td, mock.patch.object(A, "DURUM_DIZINI", Path(td)):
            s = Sahte()
            senkron_veri = {
                "otomatik": True,
                "art_arda_hata": 3,
                "son": {"ok": False, "hata": "fetch başarısız (origin): Could not resolve host: github.com"},
            }

            def senkron_sahte(a, cwd=None, sure=0):
                if a[0] != "systemctl" and a[1] == "senkron":
                    return 0, json.dumps(senkron_veri), ""
                return s(a, cwd=cwd, sure=sure)

            ayar = {**copy.deepcopy(A.VARSAYILAN), "teshis_zinciri": list(ZINCIR)}
            ayar["teshis_gunluk_azami"] = 0
            d = Denetci(ayar, senkron_sahte, SIMDI)
            durum = A.durum_oku()
            durum["gunluk"] = time.strftime("%Y-%m-%d", time.localtime(1000000.0))
            giden = []

            # 1. tur (3 art arda): tek Sorun bildirimi
            tur(d, durum, lambda m: giden.append(m) or True, saat=1000000.0, yerel_saat=0)
            self.assertEqual(sum("Sorun:" in m for m in giden), 1)
            self.assertEqual(sum("Güncelleme:" in m for m in giden), 0)

            # 2. tur (15 dk sonra, aynı hata 5 art arda) ve 3. tur (2 saat sonra, 20 art arda): yeni Güncelleme yok
            senkron_veri["art_arda_hata"] = 5
            tur(d, durum, lambda m: giden.append(m) or True, saat=1000900.0, yerel_saat=0)
            senkron_veri["art_arda_hata"] = 20
            tur(d, durum, lambda m: giden.append(m) or True, saat=1008000.0, yerel_saat=0)
            self.assertEqual(sum("Sorun:" in m for m in giden), 1)
            self.assertEqual(sum("Güncelleme:" in m for m in giden), 0)

            # Hata nedeni değişirse (ör. anahtarlık kilitli): Güncelleme gider
            senkron_veri["art_arda_hata"] = 21
            senkron_veri["son"]["hata"] = "fetch zaman aşımı (origin): anahtarlık kilitli?"
            tur(d, durum, lambda m: giden.append(m) or True, saat=1012000.0, yerel_saat=0)
            self.assertEqual(sum("Güncelleme:" in m and "anahtarlık kilitli" in m for m in giden), 1)

            # 2 ardışık sağlıklı tur: tek Düzeldi bildirimi
            senkron_veri.clear()
            senkron_veri.update({"otomatik": True, "art_arda_hata": 0, "son": {"ok": True}})
            tur(d, durum, lambda m: giden.append(m) or True, saat=1012900.0, yerel_saat=0)
            self.assertEqual(sum("Düzeldi:" in m for m in giden), 0)
            tur(d, durum, lambda m: giden.append(m) or True, saat=1013800.0, yerel_saat=0)
            self.assertEqual(sum("Düzeldi:" in m for m in giden), 1)


if __name__ == "__main__":
    unittest.main()
