"""adim: olmayan araç atlanır, başarısız ya da kanıtsız adım "temiz" sayılmaz, yarım bulgu korunur."""

import json
import unittest
from unittest import mock

from yardim import Temel

from guvenlik import adim, araclar
from guvenlik.kosu import Kosu

SONUC = {"kod": 0, "stdout": "", "stderr": "", "sure": 0.1, "zaman_asimi": False}


class SahteArac(Temel):
    def setUp(self):
        super().setUp()
        self.kosu = Kosu("kod", "/tmp/x", ["kod", "/tmp/x"])
        self.cikti = self.kosu.ham_yol("a.json")

    def sahte(self, metin='{"Results": []}', **sonuc):
        """Kurulu görünen araç: `metin`i çıktı dosyasına yazar, SONUC'u `sonuc` ile değiştirip döner."""
        def calistir(argv, **k):
            self.cikti.write_text(metin, encoding="utf-8")
            return {**SONUC, **sonuc}
        c = mock.Mock(side_effect=calistir)
        for ad, deger in (("bul", lambda ad: f"/bin/{ad}"), ("calistir", c)):
            y = mock.patch.object(araclar, ad, deger)
            y.start()
            self.addCleanup(y.stop)
        return c

    def arac(self, ad="trivy", **k):
        return adim.arac(self.kosu, ad, lambda y: [y, "fs"], self.cikti, "/tmp/x", **k)


class Adim(SahteArac):
    def test_calisir(self):
        c = self.sahte()
        self.arac(ek_ortam={"A": "1"}, sure_siniri=7, cwd="/tmp")
        self.assertEqual(c.call_args.args, (["/bin/trivy", "fs"],))
        self.assertEqual(c.call_args.kwargs, {"cikti": None, "zaman_asimi": 7, "ek_ortam": {"A": "1"}, "cwd": "/tmp"})
        self.assertEqual([a["durum"] for a in self.kosu.adimlar], ["tamam"])

    def test_yoksa_atlanir(self):
        self.assertEqual(self.arac(), [])
        self.assertEqual(self.kosu.adimlar, [{"ad": "trivy", "durum": "atlandi", "neden": "trivy yok"}])
        self.assertEqual(adim.yok_nedeni("semgrep"), "semgrep yok (resmi depoda da yok)")

    def test_calistirma_hatasi_temiz_sayilmaz(self):
        c = self.sahte(kod=125, metin="", stderr="olmadı")
        self.arac()
        self.assertEqual(self.kosu.adimlar[-1]["durum"], "hata")
        c.side_effect = araclar.AracHata("açılamadı")
        self.arac()
        self.assertEqual((self.kosu.adimlar[-1]["durum"], self.kosu.adimlar[-1]["neden"]), ("hata", "açılamadı"))

    def test_yazilamayan_dosya_yalniz_adimi_dusurur(self):
        self.sahte(stderr="uyarı")
        self.kosu.ham_yol("trivy.stderr.txt").mkdir()
        self.assertEqual(self.arac(), [])
        self.assertEqual(self.kosu.adimlar[-1]["durum"], "hata")

    def test_zaman_asiminda_bulunanlar_kalir(self):
        satir = json.dumps({"url": "http://192.168.1.5", "status_code": 200, "webserver": "nginx/1.2"})
        self.sahte(kod=-1, zaman_asimi=True, metin=satir + "\n")
        self.assertEqual(len(self.arac("httpx")), 1)
        self.assertEqual([(a["durum"], a["neden"]) for a in self.kosu.adimlar], [("hata", "zaman aşımı")])

    def test_nikto_yarida_keserse_hata(self):
        acik = json.dumps({"host": "h", "vulnerabilities": [{"id": "1", "url": "/x", "msg": "admin"}]})
        fail = json.dumps({"host": "h", "vulnerabilities": [{"id": "FAIL", "url": "/", "msg": "Unable to connect"}]})
        for metin, err, sayi in ((acik, "+ ERROR: Host maximum execution time of 600 seconds reached", 1),
                                 (acik, "+ ERROR: *** Error limit (20) reached for host, giving up.", 1), (fail, "", 0)):
            with self.subTest(err or "FAIL"):
                self.sahte(metin=metin, stderr=err)
                self.assertEqual(len(self.arac("nikto")), sayi)
                self.assertEqual(self.kosu.adimlar[-1]["durum"], "hata")
        self.sahte(metin=acik)
        self.arac("nikto")
        self.assertEqual(self.kosu.adimlar[-1]["durum"], "tamam")

    def test_kanit_yoksa_bulgu_kalir_adim_hata(self):
        satir = json.dumps({"url": "http://192.168.1.5", "status_code": 200, "webserver": "nginx/1.2"})
        self.sahte(metin=satir + "\n")
        self.assertEqual(len(self.arac("httpx", kanit=lambda: False)), 1)
        self.assertEqual([a["durum"] for a in self.kosu.adimlar], ["hata"])


class Httpx(SahteArac):
    SATIR = json.dumps({"url": "http://192.168.1.5", "status_code": 200, "webserver": "nginx/1.2"})

    def test_bos_ya_da_bozuk_cikti_hata(self):
        for metin in ("", "\n", "bozuk", "{}", '{"failed": true, "status_code": 0}'):
            with self.subTest(metin):
                self.sahte(metin=metin)
                self.arac("httpx")
                self.assertEqual(self.kosu.adimlar[-1]["durum"], "hata")
        self.sahte(metin=self.SATIR + "\n")
        self.assertEqual(len(self.arac("httpx")), 1)
        self.assertEqual(self.kosu.adimlar[-1]["durum"], "tamam")

    def test_python_kutuphanesinin_komutu_tarayici_sayilmaz(self):
        self.betik("httpx", "import sys\nfrom httpx import main\nsys.exit(main())\n")
        self.path_ekle(self.ev / "bin")
        self.assertIsNone(araclar.bul("httpx"))
        self.betik("httpx-toolkit", "pass\n")
        self.assertTrue(araclar.bul("httpx"))


class NucleiSablonsuz(SahteArac):
    def test_sablon_yoksa_hata(self):
        for kod in (0, 1):
            with self.subTest(kod):
                self.sahte(kod=kod, metin="", stderr="[FTL] Could not run nuclei: no templates provided for scan\n")
                self.arac("nuclei")
                self.assertEqual(self.kosu.adimlar[-1]["durum"], "hata")
                self.assertIn("şablon", self.kosu.adimlar[-1]["neden"])


if __name__ == "__main__":
    unittest.main()
