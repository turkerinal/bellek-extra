"""Koşu klasörleri, durum takibi ve yeniden tarama akışı."""

import json
import unittest

from yardim import Temel

from guvenlik import SURUM, ayar, bulgu, kosu


def _b(arac="bandit", konum="a.py:1", ciddiyet="orta", kural=None, hedef="/kok"):
    return bulgu.yeni(arac, "sast", ciddiyet, "bulgu", konum, hedef, kural=kural or f"{arac}-{konum}")


class KosuSinifi(Temel):
    def test_klasor_ve_ad(self):
        k = kosu.Kosu("kod", "/tmp/proje", ["kod", "/tmp/proje"])
        self.assertTrue(k.dizin.is_dir())
        self.assertTrue(k.ham.is_dir())
        self.assertIn("kod-proje", k.ad)
        self.assertEqual(k.goreli(k.ham / "x.json"), "ham/x.json")

    def test_ayni_saniye_cakismaz(self):
        a = kosu.Kosu("kod", "/tmp/a", [])
        b = kosu.Kosu("kod", "/tmp/a", [])
        self.assertNotEqual(a.ad, b.ad)
        self.assertEqual(a.dizin.parent, b.dizin.parent)

    def test_adimlar(self):
        k = kosu.Kosu("kod", "/tmp/a", [])
        k.atla("gitleaks", "yok")
        k.tamam("bandit", 1.5, 2)
        k.hata("gitleaks", "çıkış kodu 2")
        bilgi = k.bitir([_b()])
        self.assertEqual(len(bilgi["adimlar"]), 3)
        self.assertEqual(bilgi["atlananlar"], ["gitleaks: yok"])
        self.assertEqual(bilgi["hatalar"], ["gitleaks: çıkış kodu 2"])
        self.assertEqual(bilgi["acik_ozet"]["orta"], 1)
        self.assertEqual(bilgi["surum"], SURUM)

    def test_dosyalar_yazilir(self):
        k = kosu.Kosu("kod", "/tmp/a", ["kod", "/tmp/a"])
        bilgi = k.bitir([_b(ciddiyet="kritik")])
        for ad in ("kosu.json", "bulgular.json", "rapor.md"):
            self.assertTrue((k.dizin / ad).is_file(), ad)
        self.assertIn("kritik", (k.dizin / "rapor.md").read_text(encoding="utf-8"))
        self.assertEqual(kosu.kosu_bul(bilgi["ad"]), k.dizin)

    def test_klasor_izni(self):
        k = kosu.Kosu("kod", "/tmp/a", [])
        k.bitir([])
        self.assertEqual(k.dizin.stat().st_mode & 0o777, 0o700)


class Arama(Temel):
    def setUp(self):
        super().setUp()
        self.a = kosu.Kosu("kod", "/tmp/bir", ["kod", "/tmp/bir"])
        self.a.bitir([_b(konum="a.py:1", kural="k1")])
        self.b = kosu.Kosu("web", "http://127.0.0.1:1/", ["web", "http://127.0.0.1:1/"])
        self.bilgi = self.b.bitir([_b(arac="nikto", konum="http://127.0.0.1:1/", kural="n2")])

    def test_kosular_yeniden_eskiye(self):
        self.assertEqual(kosu.kosular()[0].name, self.b.ad)

    def test_kosu_bul_onek(self):
        # Tam ad her zaman bulunur; önek yalnız adın başından eşleşir.
        self.assertEqual(kosu.kosu_bul(self.a.ad), self.a.dizin)
        self.assertEqual(kosu.kosu_bul(self.b.ad[:15]), self.b.dizin)
        self.assertEqual(kosu.kosu_bul(None).name, self.b.ad)
        self.assertIsNone(kosu.kosu_bul("yok-boyle"))

    def test_kosu_bul_ortadan_eslemez(self):
        """Adın ortasındaki bir parça yanlış koşuyu seçmemeli."""
        self.assertIsNone(kosu.kosu_bul("web-" + self.a.ad.split("-")[-1]))

    def test_bulgu_bul_kimlikle(self):
        b = kosu.bulgular_oku(self.a.dizin)[0]
        bulunan, p = kosu.bulgu_bul(b["id"])
        self.assertEqual(bulunan["id"], b["id"])
        self.assertEqual(p, self.a.dizin)

    def test_bulgu_bul_parmak_izi_oneki(self):
        b = kosu.bulgular_oku(self.a.dizin)[0]
        self.assertEqual(kosu.bulgu_bul(b["parmak_izi"][:10])[0]["id"], b["id"])

    def test_yok(self):
        self.assertEqual(kosu.bulgu_bul("G-yok12345"), (None, None))


class Durum(Temel):
    def setUp(self):
        super().setUp()
        self.k = kosu.Kosu("kod", "/tmp/c", [])
        self.b = _b(konum="c.py:7", kural="c7")
        self.k.bitir([self.b])

    def test_isaretle_sonraki_kosuda_gorunur(self):
        kosu.isaretle(self.b, "yanlis-pozitif", "örnek değer")
        yeni = kosu.Kosu("kod", "/tmp/c", [])
        yeni.bitir([_b(konum="c.py:7", kural="c7")])
        okunan = kosu.bulgular_oku(yeni.dizin)[0]
        self.assertEqual(okunan["durum"], "yanlis-pozitif")
        self.assertEqual(okunan["durum_notu"], "örnek değer")

    def test_gecersiz_durum(self):
        with self.assertRaises(ValueError):
            kosu.isaretle(self.b, "kapatildi")

    def test_yeniden_ac_duzeltildiyi_acar(self):
        kosu.isaretle(self.b, "duzeltildi")
        yeni = kosu.Kosu("kod", "/tmp/c", [])
        yeni.bitir([_b(konum="c.py:7", kural="c7")])
        self.assertEqual(kosu.bulgular_oku(yeni.dizin)[0]["durum"], "acik")

    def test_yeniden_ac_eski_notu(self):
        """Paketin "görülmedi" notu bulgu yeniden görülünce silinir; kullanıcının notu kalır."""
        for kaynak, beklenen in (("yeniden", None), ("elle", "x")):
            kosu.isaretle(self.b, "duzeltildi", "x", kaynak=kaynak)
            kosu.yeniden_ac([self.b["parmak_izi"]])
            okunan = kosu.bulgular_oku(self.k.dizin)[0]
            self.assertEqual((okunan["durum"], okunan.get("durum_notu")), ("acik", beklenen))

    def test_duzeltildi_kosuda_acik_gibi_durur(self):
        """Düzeltilmiş bulgu yeniden görülmezse durum dosyası korunur; eski koşu okununca düzeltildi görünür."""
        kosu.isaretle(self.b, "duzeltildi")
        self.assertEqual(kosu.bulgular_oku(self.k.dizin)[0]["durum"], "duzeltildi")
        self.assertEqual(kosu.durum_oku()["bulgular"][self.b["parmak_izi"]]["durum"], "duzeltildi")

    def test_bellege_isaretle(self):
        kosu.bellege_isaretle(self.b, "guvenlik: düzelt")
        kayit = kosu.durum_oku()["bulgular"][self.b["parmak_izi"]]
        self.assertIn("bellege", kayit)
        self.assertEqual(kosu.bulgular_oku(self.k.dizin)[0]["bellege"], kayit["bellege"])

    def test_durum_dosyasi_izni(self):
        kosu.isaretle(self.b, "kabul")
        self.assertEqual(ayar.durum_dosyasi().stat().st_mode & 0o777, 0o600)

    def test_bozuk_durum_dosyasi(self):
        ayar.durum_dosyasi().parent.mkdir(parents=True, exist_ok=True)
        ayar.durum_dosyasi().write_text(json.dumps({"bulgular": []}), encoding="utf-8")
        self.assertEqual(kosu.durum_oku()["bulgular"], {})


if __name__ == "__main__":
    unittest.main()
