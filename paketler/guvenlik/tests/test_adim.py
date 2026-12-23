"""adim: olmayan araç atlanır, başarısız ya da kanıtsız adım "temiz" sayılmaz, yarım bulgu korunur."""

import json
import unittest
from unittest import mock

from yardim import Temel

from guvenlik import adim, araclar
from guvenlik.kosu import Kosu

SONUC = {"kod": 0, "stdout": "", "stderr": "", "sure": 0.1, "zaman_asimi": False}
NIKTO = json.dumps({"host": "h", "vulnerabilities": [{"id": "1", "url": "/x", "msg": "admin"}]})


class SahteArac(Temel):
    def setUp(self):
        super().setUp()
        self.kosu = Kosu("kod", "/tmp/x", ["kod", "/tmp/x"])
        self.cikti = self.kosu.ham_yol("a.json")

    def sahte(self, metin="[]", **sonuc):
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

    def arac(self, ad="gitleaks", **k):
        return adim.arac(self.kosu, ad, lambda y: [y, "fs"], self.cikti, "/tmp/x", **k)


class Adim(SahteArac):
    def test_calisir(self):
        c = self.sahte()
        self.arac(ek_ortam={"A": "1"}, sure_siniri=7, cwd="/tmp")
        self.assertEqual(c.call_args.args, (["/bin/gitleaks", "fs"],))
        self.assertEqual(c.call_args.kwargs, {"cikti": None, "zaman_asimi": 7, "ek_ortam": {"A": "1"}, "cwd": "/tmp"})
        self.assertEqual([a["durum"] for a in self.kosu.adimlar], ["tamam"])

    def test_yoksa_atlanir(self):
        self.assertEqual(self.arac(), [])
        self.assertEqual(self.kosu.adimlar, [{"ad": "gitleaks", "durum": "atlandi", "neden": "gitleaks yok"}])

    def test_calistirma_hatasi_temiz_sayilmaz(self):
        c = self.sahte(kod=125, metin="", stderr="olmadı")
        self.arac()
        self.assertEqual(self.kosu.adimlar[-1]["durum"], "hata")
        c.side_effect = araclar.AracHata("açılamadı")
        self.arac()
        self.assertEqual((self.kosu.adimlar[-1]["durum"], self.kosu.adimlar[-1]["neden"]), ("hata", "açılamadı"))

    def test_yazilamayan_dosya_yalniz_adimi_dusurur(self):
        self.sahte(stderr="uyarı")
        self.kosu.ham_yol("gitleaks.stderr.txt").mkdir()
        self.assertEqual(self.arac(), [])
        self.assertEqual(self.kosu.adimlar[-1]["durum"], "hata")

    def test_zaman_asiminda_bulunanlar_kalir(self):
        self.sahte(kod=-1, zaman_asimi=True, metin=NIKTO)
        self.assertEqual(len(self.arac("nikto")), 1)
        self.assertEqual([(a["durum"], a["neden"]) for a in self.kosu.adimlar], [("hata", "zaman aşımı")])

    def test_nikto_yarida_keserse_hata(self):
        fail = json.dumps({"host": "h", "vulnerabilities": [{"id": "FAIL", "url": "/", "msg": "Unable to connect"}]})
        for metin, err, sayi in ((NIKTO, "+ ERROR: Host maximum execution time of 600 seconds reached", 1),
                                 (NIKTO, "+ ERROR: *** Error limit (20) reached for host, giving up.", 1), (fail, "", 0)):
            with self.subTest(err or "FAIL"):
                self.sahte(metin=metin, stderr=err)
                self.assertEqual(len(self.arac("nikto")), sayi)
                self.assertEqual(self.kosu.adimlar[-1]["durum"], "hata")
        self.sahte(metin=NIKTO)
        self.arac("nikto")
        self.assertEqual(self.kosu.adimlar[-1]["durum"], "tamam")

    def test_kanit_yoksa_bulgu_kalir_adim_hata(self):
        self.sahte(metin=NIKTO)
        self.assertEqual(len(self.arac("nikto", kanit=lambda: False)), 1)
        self.assertEqual([a["durum"] for a in self.kosu.adimlar], ["hata"])


if __name__ == "__main__":
    unittest.main()
