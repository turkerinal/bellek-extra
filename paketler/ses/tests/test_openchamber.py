import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest import mock

PAKET = Path(__file__).resolve().parent.parent
if str(PAKET) not in sys.path:
    sys.path.insert(0, str(PAKET))

from ses import cli, openchamber as oc, stt

HAZIR = {"ok": True, "stt": {"ready": True, "languages": ["az", "tr"]}}


class Ortam(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.veri = Path(self.tmp.name) / "c" / "openchamber"
        ortam = mock.patch.dict(os.environ, {
            "XDG_CONFIG_HOME": f"{self.tmp.name}/c", "XDG_DATA_HOME": f"{self.tmp.name}/d",
            "OPENCHAMBER_DATA_DIR": str(self.veri), "BELLEK_OPENCHAMBER": ""})
        ortam.start()
        self.addCleanup(ortam.stop)
        for hedef, ad, deger in ((oc, "DOGRULAMA_SN", 0.4), (oc.time, "sleep", lambda s: None)):
            p = mock.patch.object(hedef, ad, deger)
            p.start()
            self.addCleanup(p.stop)

    def yaz(self, ayar, tercih=None):
        self.veri.mkdir(parents=True, exist_ok=True)
        oc.ayar_yolu().write_text(json.dumps(ayar), encoding="utf-8")
        oc.ayar_yolu().chmod(0o600)
        if tercih is not None:
            oc.tercih_yolu().write_text(json.dumps({"version": 1, "fields": tercih}), encoding="utf-8")

    def ayar(self):
        return json.loads(oc.ayar_yolu().read_text(encoding="utf-8"))

    def alanlar(self):
        return json.loads(oc.tercih_yolu().read_text(encoding="utf-8"))["fields"]

    def sunucu(self, *, kod=200, surum="2.12.1", kaydet=True):
        istekler = []
        test = self

        class Uygulama(BaseHTTPRequestHandler):
            def _yanit(self, kod, d):
                veri = json.dumps(d).encode()
                self.send_response(kod)
                self.send_header("Content-Length", str(len(veri)))
                self.end_headers()
                self.wfile.write(veri)

            def do_GET(self):
                self._yanit(200, {"status": "ok", "openchamberVersion": surum} if surum else {})

            def do_PUT(self):
                veri = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                istekler.append((self.path, veri))
                if kod == 200 and kaydet:
                    test.yaz({**test.ayar(), **veri})
                self._yanit(kod, {})

            def log_message(self, *a):
                pass

        srv = HTTPServer(("127.0.0.1", 0), Uygulama)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        return srv.server_address[1], istekler


class Uygula(Ortam):
    def test_openchamber_yoksa_dosya_olusturmaz(self):
        self.assertEqual(oc.uygula(8890), {"durum": "yok"})
        self.assertFalse(self.veri.exists())
        self.assertFalse(oc.kayit_yolu().exists())

    def test_kapali_uygulamada_iki_dosyaya_yazar_ve_baska_ayari_bozmaz(self):
        self.yaz({"desktopLocalClientToken": "sir", "sttProvider": "openai-compatible", "sttModel": "benim"},
                 {"sttLanguage": {"value": "en", "updatedAt": 1}, "locale": {"value": "tr", "updatedAt": 1}})
        r = oc.uygula(8890)
        self.assertEqual((r["durum"], r["yol"]), ("yazildi", "dosya"))
        self.assertEqual(r["eski"], {"sttServerUrl": None, "sttModel": "benim", "sttLanguage": "en"})
        ayar = self.ayar()
        self.assertEqual((ayar["sttServerUrl"], ayar["sttModel"], ayar["sttLanguage"]),
                         ("http://127.0.0.1:8890/v1", "tinyasr", "tr"))
        self.assertEqual(ayar["desktopLocalClientToken"], "sir")
        self.assertEqual(self.alanlar()["sttLanguage"]["value"], "tr")
        self.assertEqual(self.alanlar()["locale"], {"value": "tr", "updatedAt": 1})
        self.assertEqual(oc.ayar_yolu().stat().st_mode & 0o777, 0o600)
        self.assertNotIn("sir", oc.kayit_yolu().read_text(encoding="utf-8"))
        self.assertEqual(oc.metin(r).count("benim"), 1)
        self.assertEqual(oc.uygula(8890)["durum"], "zaten")

        g = oc.geri_al(kalici=True)
        self.assertEqual(g["durum"], "geri-alindi")
        ayar = self.ayar()
        self.assertNotIn("sttServerUrl", ayar)
        self.assertEqual((ayar["sttModel"], self.alanlar()["sttLanguage"]["value"]), ("benim", "en"))
        self.assertEqual(oc.uygula(8890)["durum"], "kapali")
        self.assertEqual(oc.uygula(8890, zorla=True)["durum"], "yazildi")

    def test_acik_uygulamada_kendi_ucundan_yazar(self):
        port, istekler = self.sunucu()
        self.yaz({"desktopLocalPort": port})
        r = oc.uygula(8890)
        self.assertEqual((r["durum"], r["yol"]), ("yazildi", "uygulama"))
        self.assertEqual(istekler, [("/api/config/settings", {
            "sttProvider": "openai-compatible", "sttServerUrl": "http://127.0.0.1:8890/v1",
            "sttModel": "tinyasr", "sttLanguage": "tr"})])
        self.assertEqual(oc.geri_al(kalici=False)["durum"], "geri-alindi")
        self.assertEqual(istekler[1][1], {"sttProvider": "local", "sttServerUrl": "", "sttModel": "", "sttLanguage": ""})
        self.assertFalse(oc.kayit_yolu().exists())

    def test_web_sunucusunun_portu_calisma_klasorunden_bulunur(self):
        port, istekler = self.sunucu()
        self.yaz({"desktopLocalPort": 1})
        (self.veri / "run").mkdir()
        (self.veri / "run" / f"openchamber-{port}.json").write_text("{}", encoding="utf-8")
        self.assertEqual(oc.uygula(8890)["yol"], "uygulama")
        self.assertEqual(len(istekler), 1)

    def test_parolali_guncel_uygulamada_dosyadan_yazar_eskisinde_bekler(self):
        port, _ = self.sunucu(kod=401)
        self.yaz({"desktopLocalPort": port}, {"sttLanguage": {"value": "en", "updatedAt": 1}})
        with mock.patch.object(oc, "_yerlesti", return_value=True):
            self.assertEqual(oc.uygula(8890)["yol"], "dosya")
        self.assertEqual(self.ayar()["sttLanguage"], "tr")
        self.assertEqual(self.alanlar()["sttLanguage"]["value"], "en")

        eski_port, _ = self.sunucu(kod=401, surum="2.8.0")
        oc.kayit_yolu().unlink()
        self.yaz({"desktopLocalPort": eski_port})
        r = oc.uygula(8890)
        self.assertEqual(r["durum"], "bekliyor")
        self.assertIn("HTTP 401", r["neden"])
        self.assertEqual(self.ayar(), {"desktopLocalPort": eski_port})
        self.assertFalse(oc.kayit_yolu().exists())

    def test_kaydetmeyen_uygulama_basari_sayilmaz(self):
        port, _ = self.sunucu(kaydet=False)
        self.yaz({"desktopLocalPort": port})
        self.assertEqual(oc.uygula(8890)["durum"], "hata")
        self.assertFalse(oc.kayit_yolu().exists())

    def test_porttaki_baska_program_openchamber_sayilmaz(self):
        port, _ = self.sunucu(kod=404, surum=None)
        self.yaz({"desktopLocalPort": port})
        self.assertEqual(oc.uygula(8890)["yol"], "dosya")

    def test_bozuk_ayar_dosyasina_dokunmaz(self):
        self.yaz({})
        for bozuk in ("{bozuk", "[]"):
            oc.ayar_yolu().write_text(bozuk, encoding="utf-8")
            self.assertEqual(oc.uygula(8890)["durum"], "hata")
            self.assertEqual(oc.ayar_yolu().read_text(encoding="utf-8"), bozuk)
            self.assertFalse(oc.durum(8890)["bagli"])

    def test_kullanicinin_sonradan_degistirdigi_korunur(self):
        self.yaz({"sttModel": "ilk"})
        oc.uygula(8890)
        self.yaz({**self.ayar(), "sttModel": "sonraki", "sttServerUrl": "http://127.0.0.1:9000/v1"})
        self.assertEqual(oc.uygula(8890)["durum"], "kullanici")
        self.assertEqual(self.ayar()["sttModel"], "sonraki")
        self.assertEqual(oc.uygula(8890, zorla=True)["eski"]["sttModel"], "sonraki")
        oc.geri_al(kalici=False)
        self.assertEqual((self.ayar()["sttModel"], self.ayar()["sttServerUrl"]), ("sonraki", "http://127.0.0.1:9000/v1"))
        self.assertNotIn("sttProvider", self.ayar())

    def test_port_degisince_ilk_deger_unutulmaz(self):
        self.yaz({"sttModel": "ilk"})
        oc.uygula(8890)
        self.assertEqual(oc.uygula(8899)["yeni"], {"sttServerUrl": "http://127.0.0.1:8899/v1"})
        oc.geri_al(kalici=False)
        self.assertEqual(self.ayar(), {"sttModel": "ilk"})

    def test_geri_alma_kullanicinin_degistirdigi_alana_dokunmaz(self):
        self.yaz({"sttModel": "ilk"})
        oc.uygula(8890)
        self.yaz({**self.ayar(), "sttModel": "sonraki"})
        oc.geri_al(kalici=False)
        self.assertEqual(self.ayar(), {"sttModel": "sonraki"})

    def test_otomatik_ayar_istemeyenin_ayari_degismez(self):
        self.yaz({})
        with mock.patch.dict(os.environ, {"BELLEK_OPENCHAMBER": "0"}):
            self.assertEqual(oc.uygula(8890)["durum"], "kapali")
        motor = Path(self.tmp.name) / "c" / "bellek" / "openchamber.json"
        motor.parent.mkdir(parents=True)
        motor.write_text('{"otomatik": false}', encoding="utf-8")
        self.assertEqual(oc.uygula(8890)["durum"], "kapali")
        self.assertEqual(self.ayar(), {})

    def test_baglantili_ayar_dosyasi_baglanti_kalir(self):
        self.yaz({})
        asil = Path(self.tmp.name) / "asil.json"
        oc.ayar_yolu().replace(asil)
        oc.ayar_yolu().symlink_to(asil)
        self.assertEqual(oc.uygula(8890)["durum"], "yazildi")
        self.assertTrue(oc.ayar_yolu().is_symlink())
        self.assertEqual(json.loads(asil.read_text(encoding="utf-8"))["sttModel"], "tinyasr")


class Komutlar(Ortam):
    def calistir(self, *argv, saglik=HAZIR, kur=None):
        cikti = io.StringIO()
        with mock.patch("subprocess.run", lambda cmd, **kw: subprocess.CompletedProcess(cmd, 0)), \
                mock.patch("shutil.which", lambda ad: f"/usr/bin/{ad}"), \
                mock.patch.object(cli, "info", return_value=saglik), \
                mock.patch.object(cli, "SUNUCU_BEKLEME_SN", 0.0), \
                mock.patch.dict(stt.STT_MOTORLARI["tinyasr"], {
                    "kur": kur or (lambda dil="tr": {"enabled": True, "models": ["tr-az.tzf"], "languages": ["tr"]})}), \
                contextlib.redirect_stdout(cikti), contextlib.redirect_stderr(io.StringIO()):
            return cli.ana(list(argv)), cikti.getvalue()

    def test_kur_openchamberi_baglar_kaldir_geri_alir(self):
        self.yaz({"sttModel": "ilk"})
        kod, cikti = self.calistir("kur")
        self.assertEqual(kod, 0)
        self.assertIn("TinyASR'a bağlandı", cikti)
        self.assertIn('sttModel="ilk"', cikti)
        self.assertEqual(self.ayar()["sttServerUrl"], "http://127.0.0.1:8890/v1")
        self.assertIn("TinyASR'a bağlı", self.calistir("durum")[1])
        self.assertIn("önceki ayara dönüldü", self.calistir("stt", "kaldir")[1])
        self.assertEqual(self.ayar(), {"sttModel": "ilk"})

        self.calistir("kur")
        self.calistir("kaldir")
        self.assertEqual(self.ayar(), {"sttModel": "ilk"})

    def test_stt_kurulamazsa_ya_da_sunucu_hazir_degilse_ayar_degismez(self):
        self.yaz({"sttModel": "ilk"})

        def bozuk(dil="tr"):
            raise stt.SttHata("cargo yok")

        self.assertEqual(self.calistir("kur", kur=bozuk)[0], 1)
        for saglik in (None, {"ok": True}, {"ok": True, "stt": {"ready": False, "languages": []}}):
            kod, cikti = self.calistir("kur", saglik=saglik)
            self.assertEqual(kod, 0)
            self.assertIn("bağlanmadı", cikti)
            self.assertEqual(self.calistir("openchamber", "uygula", saglik=saglik)[0], 1)
        for bayrak in ("--sttsiz", "--openchambersiz"):
            self.assertEqual(self.calistir("kur", bayrak)[0], 0)
        self.assertEqual(self.ayar(), {"sttModel": "ilk"})

    def test_openchamber_komutu(self):
        self.yaz({})
        self.assertIn("bağlı değil", self.calistir("openchamber", "durum")[1])
        self.assertEqual(self.calistir("openchamber", "uygula", "--json")[0], 0)
        self.assertTrue(json.loads(self.calistir("openchamber", "durum", "--json")[1])["bagli"])
        self.assertEqual(self.calistir("openchamber", "geri-al")[0], 0)
        self.assertIn("geri alınmıştı", self.calistir("kur")[1])
        self.assertEqual(self.ayar(), {})
        self.assertIn("geri alınacak", self.calistir("openchamber", "geri-al")[1])

    def test_eski_sunucu_durumda_gorunur(self):
        self.calistir("kur", "--sttsiz")
        self.assertIn("sunucu eski sürüm", self.calistir("durum", saglik={"ok": True})[1])


if __name__ == "__main__":
    unittest.main()
