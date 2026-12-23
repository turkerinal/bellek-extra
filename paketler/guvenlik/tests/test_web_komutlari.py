"""Dış araçlara verilen komutlar: yönlendirme kapatma ve kapsam dışına çıkmama."""

import json
import threading
import http.server
import unittest
from pathlib import Path

from yardim import Temel

from guvenlik import kapsam, kosu, web, yetki


class Sunucu(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.end_headers()
        self.wfile.write(b"<html><title>x</title></html>")


class DisAracKomutlari(Temel):
    @classmethod
    def setUpClass(cls):
        cls.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Sunucu)
        cls.port = cls.httpd.server_address[1]
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()

    def url(self):
        return f"http://127.0.0.1:{self.port}/?id=1"

    def kok(self):
        return f"http://127.0.0.1:{self.port}/"

    def test_her_arac_kendi_yetkisini_ister(self):
        self.cihaz(servisler=[self.kok()], turler=["web-tarama"])
        izler = {ad: self._argv_kaydet(ad) for ad in ("nikto", "sqlmap", "zaproxy")}
        bilgi = web.tara(self.url(), "aktif", parametre="id")
        self.assertTrue(izler["nikto"].exists())
        self.assertFalse(izler["sqlmap"].exists())
        self.assertIn("sqlmap: web-enjeksiyon yetkisi yok", bilgi["atlananlar"])
        plan = (Path(bilgi["dizin"]) / "ham" / "zap-plan.yaml").read_text(encoding="utf-8")
        self.assertNotIn("activeScan", plan)

    def test_riskli_yetkiyle_zap_aktif_ama_nikto_yok(self):
        self.cihaz(servisler=[self.kok()], turler=["riskli"])
        izler = {ad: self._argv_kaydet(ad) for ad in ("nikto", "zaproxy")}
        bilgi = web.tara(self.url(), "aktif")
        self.assertFalse(izler["nikto"].exists())
        plan = (Path(bilgi["dizin"]) / "ham" / "zap-plan.yaml").read_text(encoding="utf-8")
        self.assertIn("activeScan", plan)

    def test_yetki_tarama_sirasinda_biterse_sonraki_arac_calismaz(self):
        k = self.cihaz(servisler=[self.kok()], turler=["web-tarama"])
        iz = self._argv_kaydet("nikto")
        asil = web.yerlesik
        self.addCleanup(setattr, web, "yerlesik", asil)

        def geri_alan(*a):
            yetki.geri_al(k["id"])
            return asil(*a)
        web.yerlesik = geri_alan
        with self.assertRaises(kapsam.KapsamHata):
            web.tara(self.url(), "aktif")
        self.assertFalse(iz.exists())

    def _argv_kaydet(self, ad: str, cikti_arg: str | None = None):
        kayit = self.ev / f"{ad}-argv.json"
        if cikti_arg:
            govde = f"""
import json, sys
open({str(kayit)!r}, "w").write(json.dumps(sys.argv))
# aracın yazacağı dosya
o = sys.argv[sys.argv.index({cikti_arg!r}) + 1]
open(o, "w").write("")
"""
        else:
            govde = f"""
import json, sys
open({str(kayit)!r}, "w").write(json.dumps(sys.argv))
"""
        self.betik(ad, govde)
        self.path_ekle(self.ev / "bin")
        return kayit

    def test_sqlmap_yonlendirme_izlemez(self):
        kayit = self._argv_kaydet("sqlmap")
        self.cihaz(servisler=[self.kok()], turler=["web-enjeksiyon"])
        web.tara(self.url(), "aktif", parametre="id")
        argv = json.loads(kayit.read_text(encoding="utf-8"))
        self.assertIn("--ignore-redirects", argv)
        self.assertIn("--batch", argv)
        self.assertIn("--level", argv)

    def test_nuclei_yonlendirme_izlemez(self):
        kayit = self._argv_kaydet("nuclei", "-o")
        kapsam.ekle(kapsam.hazirla(self.url(), "kesif"))
        web.tara(self.url(), "kesif")
        argv = json.loads(kayit.read_text(encoding="utf-8"))
        self.assertIn("-disable-redirects", argv)
        self.assertIn("-silent", argv)

    def test_gobuster_yonlendirme_izlemez(self):
        kayit = self._argv_kaydet("gobuster", "-o")
        self.cihaz(servisler=[self.kok()], turler=["web-tarama"])
        web.tara(self.url(), "aktif")
        argv = json.loads(kayit.read_text(encoding="utf-8"))
        self.assertIn("--no-follow-redirects", argv)

    def test_dis_araclar_yalniz_kapsamdaki_hedefi_alir(self):
        kayit = self._argv_kaydet("nikto", "-o")
        self.cihaz(servisler=[self.kok()], turler=["web-tarama"])
        web.tara(self.url(), "aktif")
        argv = json.loads(kayit.read_text(encoding="utf-8"))
        hedefler = [a for a in argv if a.startswith("http")]
        self.assertEqual(hedefler, [self.url()])


if __name__ == "__main__":
    unittest.main()
