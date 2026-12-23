"""Bağımsız denetimin bulduğu açıklar: CRLF hedefi, yol öneki, ZAP planı, araç çıkış kodu, ortam, izinler."""

import json
import os
import threading
import http.server
import unittest
from pathlib import Path

from yardim import Temel

from guvenlik import adim, araclar, ayar, bekci, kapsam, kosu, web


class KapsamSertlestirme(Temel):
    def test_kontrol_karakteri_reddedilir(self):
        for hedef in ("http://app.local/\nhttp://evil.local", "http://app.local/\r/x", "http://app.local/\t/x",
                      "http://app.local/ x"):
            with self.subTest(hedef=hedef.replace("\n", "\\n")):
                with self.assertRaises(kapsam.KapsamHata):
                    kapsam.hedef_coz(hedef)

    def test_dizin_adi_kontrol_karakteri(self):
        with self.assertRaises(kapsam.KapsamHata):
            kapsam.hedef_coz("192.168.1.1\n")

    def test_normalize_edilmis_bicim(self):
        c = kapsam.hedef_coz("http://app.local/a/../b")
        self.assertEqual(c["deger"], "http://app.local:80/b")
        self.assertEqual(c["yol"], "/b")

    def test_yol_oneki_atlatilamaz(self):
        kapsam.ekle(kapsam.hazirla("http://127.0.0.1:8080/uygulama", "kesif"))
        for hedef in ("http://127.0.0.1:8080/uygulama/../admin",
                      "http://127.0.0.1:8080/uygulama%2f..%2fadmin",
                      "http://127.0.0.1:8080/uygulama/../../x"):
            with self.subTest(hedef=hedef):
                with self.assertRaises(kapsam.KapsamHata):
                    kapsam.dogrula(hedef, "kesif")

    def test_yol_parca_siniri(self):
        kapsam.ekle(kapsam.hazirla("http://127.0.0.1:8080/app", "kesif"))
        kapsam.dogrula("http://127.0.0.1:8080/app", "kesif")
        kapsam.dogrula("http://127.0.0.1:8080/app/alt", "kesif")
        with self.assertRaises(kapsam.KapsamHata):
            kapsam.dogrula("http://127.0.0.1:8080/app-evil", "kesif")

    def test_arac_hedefi_normalize(self):
        """Araçlara verilen URL de normalize edilmiş olmalı."""
        self.assertEqual(web.arac_hedefi("http://app.local/a/../b?x=1"), "http://app.local:80/b?x=1")


class CikisKodu(Temel):
    def setUp(self):
        super().setUp()
        self.k = kosu.Kosu("kod", "/tmp/x", ["kod", "/tmp/x"])
        self.cikti = self.k.ham_yol("a.json")

    def test_kismi_cikti_ama_hata_kodu(self):
        self.betik("trivy", """
import sys
print('{"Results": []}')
sys.stderr.write('veritabani guncellenemedi')
sys.exit(2)
""")
        self.path_ekle(self.ev / "bin")
        adim.arac(self.k, "trivy", lambda y: [y], self.cikti, "/tmp/x")
        self.assertEqual(self.k.adimlar[-1]["durum"], "hata")
        self.assertIn("çıkış kodu 2", self.k.adimlar[-1]["neden"])

    def test_izinli_kod_ve_cikti(self):
        """lynis 1/2/64/78 ile biter; çıktı varsa bu normaldir."""
        self.betik("lynis", "print('warning[]=A|b|-|-')\nimport sys\nsys.exit(2)\n")
        self.path_ekle(self.ev / "bin")
        b = adim.arac(self.k, "lynis", lambda y: [y], self.cikti, "/tmp/x", basarili_kodlar=(0, 1, 2, 64, 78),
                      stdout_dosyaya=True)
        self.assertEqual(self.k.adimlar[-1]["durum"], "tamam")
        self.assertEqual(len(b), 1)

    def test_hatali_kosu_cikis_kodu_1(self):
        import contextlib, io
        from guvenlik import cli
        d = self.ev / "proje"
        d.mkdir()
        (d / "a.py").write_text("x = 1\n", encoding="utf-8")
        self.betik("bandit", "import sys\nsys.stderr.write('patladi')\nsys.exit(3)\n")
        self.path_ekle(self.ev / "bin")
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            kod = cli.ana(["kod", str(d), "--hizli"])
        self.assertEqual(kod, 1)
        self.assertIn("hata", out.getvalue())


class Ortam(Temel):
    def test_sirli_ortam_araca_gecmez(self):
        os.environ["GUVENLIK_SAHTE_BELIRTEK"] = "cok-gizli-deger"
        self.betik("nmap", "import os\nprint(os.environ.get('GUVENLIK_SAHTE_BELIRTEK', 'YOK'))\n")
        self.path_ekle(self.ev / "bin")
        r = araclar.calistir(["nmap", "--surum"])
        self.assertEqual(r["stdout"].strip(), "YOK")
        self.assertEqual(os.environ["GUVENLIK_SAHTE_BELIRTEK"], "cok-gizli-deger")
        del os.environ["GUVENLIK_SAHTE_BELIRTEK"]

    def test_temel_ortam_korunur(self):
        self.betik("nmap", "import os\nprint(os.environ.get('PATH', '') != '', os.environ.get('HOME', '') != '')\n")
        self.path_ekle(self.ev / "bin")
        self.assertEqual(araclar.calistir(["nmap"])["stdout"].split(), ["True", "True"])


class Izinler(Temel):
    def test_ham_dosya_0600(self):
        self.betik("trivy", """
import sys, os
o = sys.argv[sys.argv.index("--output") + 1]
open(o, "w").write('{"Results": []}')
os.chmod(o, 0o644)
""")
        self.path_ekle(self.ev / "bin")
        k = kosu.Kosu("kod", "/tmp/x", [])
        cikti = k.ham_yol("trivy.json")
        adim.arac(k, "trivy", lambda y: [y, "fs", "--output", str(cikti)], cikti, "/tmp/x")
        self.assertEqual(cikti.stat().st_mode & 0o777, 0o600)


class ZapPlani(Temel):
    @classmethod
    def setUpClass(cls):
        cls.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), type("S", (http.server.BaseHTTPRequestHandler,), {
            "log_message": lambda *a: None,
            "do_GET": lambda self: (self.send_response(200), self.end_headers()),
        }))
        cls.port = cls.httpd.server_address[1]
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()

    def test_plan_url_enjeksiyonu(self):
        kayit = self.ev / "zap-plan.json"
        # gerçekçi: plan dosyasını okuyup kökenleri JSON olarak yaz
        self.betik("zaproxy", f"""
import json, sys
p = [a for a in sys.argv if a.endswith(".yaml")][0]
import re
metin = open(p).read()
# plana giren her kökeni kaydet
kokenler = re.findall(r"^\\s+urls: \\[(.*)\\]$", metin, re.M)
open({str(kayit)!r}, "w").write(json.dumps({{"plan": metin, "kokenler": kokenler}}))
""")
        self.path_ekle(self.ev / "bin")
        url = f"http://127.0.0.1:{self.port}/"
        kapsam.ekle(kapsam.hazirla(url, "kesif"))
        web.tara(url, "kesif")
        veri = json.loads(kayit.read_text(encoding="utf-8"))
        self.assertEqual(len(veri["kokenler"]), 1, veri["plan"])
        self.assertEqual(veri["kokenler"][0].count("http"), 1)
        self.assertNotIn("evil", veri["plan"])


if __name__ == "__main__":
    unittest.main()
