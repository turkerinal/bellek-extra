"""adim: araç PATH'te yoksa kapsayıcıya geçiş, kosu.json'a yer bilgisi, sahte "temiz" sonuçlar."""

import json
import unittest
from unittest import mock

from yardim import Temel

from guvenlik import adim, araclar, kap
from guvenlik.kosu import Kosu

SONUC = {"kod": 0, "stdout": "", "stderr": "", "sure": 0.1, "zaman_asimi": False}


class KapTemel(Temel):
    def setUp(self):
        super().setUp()
        self.kosu = Kosu("kod", "/tmp/x", ["kod", "/tmp/x"])
        self.cikti = self.kosu.ham_yol("a.json")

    def kap(self, hazir=True, metin='{"Results": []}', **sonuc):
        def calistir(ad, argv, **k):
            self.cikti.write_text(metin, encoding="utf-8")
            return {**SONUC, **sonuc}
        for ad, deger in (("hazir_mi", mock.Mock(return_value=hazir)), ("calistir", mock.Mock(side_effect=calistir)),
                          ("neden", mock.Mock(return_value="" if hazir else "imaj indirilmedi"))):
            y = mock.patch.object(kap, ad, deger)
            y.start()
            self.addCleanup(y.stop)
        return kap.calistir

    def arac(self, ad="trivy", **k):
        return adim.arac(self.kosu, ad, lambda y: [y, "fs"], self.cikti, "/tmp/x", **k)


class Kapsayici(KapTemel):
    def test_yoksa_kaptan_calisir_ve_yeri_yazilir(self):
        c = self.kap()
        self.arac(oku=["/tmp/x"], ag="internet", ek_ortam={"A": "1"}, sure_siniri=7)
        self.assertEqual(c.call_args.args, ("trivy", ["trivy", "fs"]))
        k = c.call_args.kwargs
        self.assertEqual((list(k["yaz"]), k["oku"], k["ag"]), ([self.kosu.ham], ["/tmp/x"], "internet"))
        self.assertEqual((k["ek_ortam"], k["zaman_asimi"]), ({"A": "1"}, 7))
        self.assertEqual((self.kosu.adimlar[-1]["durum"], self.kosu.adimlar[-1]["yer"]), ("tamam", "kap"))

    def test_yereldeki_arac_kaba_gitmez(self):
        self.betik("trivy", "pass\n")
        self.path_ekle(self.ev / "bin")
        c = self.kap()
        with mock.patch.object(araclar, "calistir", return_value={**SONUC, "stdout": '{"Results": []}'}) as y:
            self.arac()
        c.assert_not_called()
        self.assertEqual(y.call_args.args, ([str(self.ev / "bin" / "trivy"), "fs"],))
        self.assertEqual(y.call_args.kwargs, {"cikti": None, "zaman_asimi": 900, "ek_ortam": None, "cwd": None})
        self.assertNotIn("yer", self.kosu.adimlar[-1])

    def test_atlama_nedeni(self):
        self.kap(hazir=False)
        self.assertEqual(self.arac(), [])
        self.assertEqual(self.kosu.adimlar, [{"ad": "trivy", "durum": "atlandi",
                                              "neden": "trivy yok; imaj indirilmedi"}])

    def test_neden_kisa(self):
        self.kap(hazir=False)
        for uzun, kisa in (("docker soketine izniniz yok. Docker grubuna girmek root", "docker soketine izniniz yok"),
                           ("imajı indirilmemiş: guvenlik araclar --hazirla trivy", "imajı indirilmemiş"),
                           ("a" * 300, "a" * 50)):
            kap.neden.return_value = uzun
            self.assertIn(kisa, adim.yok_nedeni("trivy"))
            self.assertLess(len(adim.yok_nedeni("trivy")), 120)

    def test_kap_hatasi_temiz_sayilmaz(self):
        self.kap(kod=125, metin="", stderr="daemon yanıt vermiyor")
        self.arac()
        self.assertEqual((self.kosu.adimlar[-1]["durum"], self.kosu.adimlar[-1]["yer"]), ("hata", "kap"))
        kap.calistir.side_effect = araclar.AracHata("kapsayıcı açılamadı")
        self.arac()
        self.assertEqual(self.kosu.adimlar[-1]["neden"], "kapsayıcı açılamadı")

    def test_yazilamayan_dosya_yalniz_adimi_dusurur(self):
        self.kap(stderr="uyarı")
        self.kosu.ham_yol("trivy.stderr.txt").mkdir()
        self.assertEqual(self.arac(), [])
        self.assertEqual((self.kosu.adimlar[-1]["durum"], self.kosu.adimlar[-1]["yer"]), ("hata", "kap"))

    def test_zaman_asiminda_bulunanlar_kalir(self):
        satir = json.dumps({"url": "http://192.168.1.5", "status_code": 200, "webserver": "nginx/1.2"})
        self.kap(kod=-1, zaman_asimi=True, metin=satir + "\n")
        self.assertEqual(len(self.arac("httpx")), 1)
        self.assertEqual([(a["durum"], a["neden"]) for a in self.kosu.adimlar], [("hata", "zaman aşımı")])

    def test_kanit_yoksa_bulgu_kalir_adim_hata(self):
        satir = json.dumps({"url": "http://192.168.1.5", "status_code": 200, "webserver": "nginx/1.2"})
        self.kap(metin=satir + "\n")
        self.assertEqual(len(self.arac("httpx", kanit=lambda: False)), 1)
        self.assertEqual([a["durum"] for a in self.kosu.adimlar], ["hata"])


class Httpx(KapTemel):
    SATIR = json.dumps({"url": "http://192.168.1.5", "status_code": 200, "webserver": "nginx/1.2"})

    def test_bos_ya_da_bozuk_cikti_hata(self):
        for metin in ("", "\n", "bozuk", "{}", '{"failed": true, "status_code": 0}'):
            with self.subTest(metin):
                self.kap(metin=metin)
                self.arac("httpx")
                self.assertEqual(self.kosu.adimlar[-1]["durum"], "hata")
        self.kap(metin=self.SATIR + "\n")
        self.assertEqual(len(self.arac("httpx")), 1)
        self.assertEqual(self.kosu.adimlar[-1]["durum"], "tamam")

    def test_python_kutuphanesinin_komutu_tarayici_sayilmaz(self):
        self.kap(hazir=False)
        self.betik("httpx", "import sys\nfrom httpx import main\nsys.exit(main())\n")
        self.path_ekle(self.ev / "bin")
        self.assertIsNone(adim.yer("httpx"))
        self.betik("httpx-toolkit", "pass\n")
        self.assertEqual(adim.yer("httpx"), "yerel")


class NucleiSablonsuz(KapTemel):
    def test_sablon_yoksa_hata(self):
        for kod in (0, 1):
            with self.subTest(kod):
                self.kap(kod=kod, metin="", stderr="[FTL] Could not run nuclei: no templates provided for scan\n")
                self.arac("nuclei")
                self.assertEqual(self.kosu.adimlar[-1]["durum"], "hata")
                self.assertIn("şablon", self.kosu.adimlar[-1]["neden"])


if __name__ == "__main__":
    unittest.main()
