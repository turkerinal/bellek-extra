"""Dış araçlara verilen komutlar: yönlendirme kapatma ve kapsam dışına çıkmama."""

import json
import threading
import http.server
import unittest
from pathlib import Path

from yardim import Temel

from guvenlik import kapsam, kosu, web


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
        kapsam.ekle(self.url(), "aktif", onay=True)
        web.tara(self.url(), "aktif", onay=True, parametre="id")
        argv = json.loads(kayit.read_text(encoding="utf-8"))
        self.assertIn("--ignore-redirects", argv)
        self.assertIn("--batch", argv)
        self.assertIn("--level", argv)

    def test_nuclei_yonlendirme_izlemez(self):
        kayit = self._argv_kaydet("nuclei", "-o")
        kapsam.ekle(self.url(), "kesif")
        web.tara(self.url(), "kesif")
        argv = json.loads(kayit.read_text(encoding="utf-8"))
        self.assertIn("-disable-redirects", argv)
        self.assertIn("-silent", argv)

    def test_gobuster_yonlendirme_izlemez(self):
        kayit = self._argv_kaydet("gobuster", "-o")
        kapsam.ekle(self.url(), "aktif", onay=True)
        web.tara(self.url(), "aktif", onay=True)
        argv = json.loads(kayit.read_text(encoding="utf-8"))
        self.assertIn("--no-follow-redirects", argv)

    def test_dis_araclar_yalniz_kapsamdaki_hedefi_alir(self):
        kayit = self._argv_kaydet("nikto", "-o")
        kapsam.ekle(self.url(), "aktif", onay=True)
        web.tara(self.url(), "aktif", onay=True)
        argv = json.loads(kayit.read_text(encoding="utf-8"))
        hedefler = [a for a in argv if a.startswith("http")]
        self.assertEqual(hedefler, [self.url()])


if __name__ == "__main__":
    unittest.main()
