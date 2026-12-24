"""Ortak bulgu biçimi: ciddiyet, eşik, maskeleme, parmak izi, tekilleştirme."""

import unittest

from yardim import Temel

from guvenlik import bulgu


class Ciddiyet(Temel):
    def test_esleme(self):
        self.assertEqual(bulgu.ciddiyet_esle("osv-scanner", "HIGH"), "yuksek")
        self.assertEqual(bulgu.ciddiyet_esle("osv-scanner", "MODERATE"), "orta")
        self.assertEqual(bulgu.ciddiyet_esle("bandit", "Low"), "dusuk")
        self.assertEqual(bulgu.ciddiyet_esle("lynis", "WARNING"), "orta")
        self.assertEqual(bulgu.ciddiyet_esle("lynis", "bilinmeyen"), "orta")

    def test_yildiz_esleme(self):
        self.assertEqual(bulgu.ciddiyet_esle("gitleaks", "LOW"), "yuksek")
        self.assertEqual(bulgu.ciddiyet_esle("sqlmap", ""), "kritik")

    def test_cvss(self):
        self.assertEqual(bulgu.cvss_ciddiyet(9.8), "kritik")
        self.assertEqual(bulgu.cvss_ciddiyet(7.1), "yuksek")
        self.assertEqual(bulgu.cvss_ciddiyet(4.0), "orta")
        self.assertEqual(bulgu.cvss_ciddiyet(0.1), "dusuk")
        self.assertIsNone(bulgu.cvss_ciddiyet("x"))

    def test_sira(self):
        self.assertLess(bulgu.ciddiyet_sira("bilgi"), bulgu.ciddiyet_sira("kritik"))
        self.assertEqual(bulgu.ciddiyet_sira("uydurma"), 0)

    def test_esik(self):
        self.assertEqual(bulgu.esik_coz("orta+"), (2, True))
        self.assertEqual(bulgu.esik_coz("orta"), (2, False))
        with self.assertRaises(ValueError):
            bulgu.esik_coz("acil")


class Maskeleme(Temel):
    def test_maskele(self):
        self.assertEqual(bulgu.maskele("AKIA" "ABCDEFGHIJKLMNOP"), "AKIA…")
        self.assertEqual(bulgu.maskele(""), "")
        self.assertEqual(bulgu.maskele("abc"), "abc…")

    def test_sir_gizle_metinden_siler(self):
        s = "ghp_" "1234567890abcdefghij"
        metin = f"api_key={s} kullanıldı"
        cikti = bulgu.sir_gizle(metin, s)
        self.assertNotIn(s, cikti)
        self.assertIn("ghp_…", cikti)

    def test_sir_gizle_kisa_sir_dokunmaz(self):
        self.assertEqual(bulgu.sir_gizle("abc değeri", "abc"), "abc değeri")

    def test_sir_gizle_uzun_metni_kisaltir(self):
        cikti = bulgu.sir_gizle("x" * 500, "")
        self.assertEqual(len(cikti), 200)

    def test_kisalt(self):
        self.assertEqual(bulgu.kisalt("  a\n b  "), "a b")
        self.assertEqual(len(bulgu.kisalt("x" * 50, 10)), 10)
        self.assertTrue(bulgu.kisalt("x" * 50, 10).endswith("…"))

    def test_yeni_kanit_maskeli_degil_ayristirici_sorumu(self):
        b = bulgu.yeni("yerlesik", "sir", "yuksek", "başlık", "a.py:1", "/kok")
        self.assertEqual(b["id"][:2], "G-")
        self.assertEqual(b["durum"], "acik")
        self.assertEqual(len(b["parmak_izi"]), 64)

    def test_yeni_gecersiz_tur_ve_ciddiyet(self):
        b = bulgu.yeni("x", "uydurma", "acil", "b", "k", "h")
        self.assertEqual(b["tur"], "yapilandirma")
        self.assertEqual(b["ciddiyet"], "orta")


class ParmakIzi(Temel):
    def test_ayni_girdi_ayni_izi(self):
        self.assertEqual(bulgu.parmak_izi("a", "k", "x", "h"), bulgu.parmak_izi("a", "k", "x", "h"))

    def test_farkli_hedef_farkli_iz(self):
        self.assertNotEqual(bulgu.parmak_izi("a", "k", "x", "h1"), bulgu.parmak_izi("a", "k", "x", "h2"))


class Tekillestir(Temel):
    def _b(self, arac, ciddiyet, konum, kaynak=(), kural=None):
        return bulgu.yeni(arac, "sast", ciddiyet, f"{arac} bulgu", konum, "/kok",
                          kural=kural or f"{arac}-{konum}", kaynak=list(kaynak))

    def test_ayni_iz_tek(self):
        a = self._b("gitleaks", "orta", "a.py:3")
        b = {**a}
        self.assertEqual(len(bulgu.tekillestir([a, b])), 1)

    def test_capraz_arac_ayni_cwe_ayni_satir(self):
        a = self._b("gitleaks", "orta", "a.py:3", ["CWE-78"])
        b = self._b("bandit", "yuksek", "a.py:3", ["CWE-78"])
        sonuc = bulgu.tekillestir([a, b])
        self.assertEqual(len(sonuc), 1)
        self.assertEqual(sonuc[0]["ciddiyet"], "yuksek")
        self.assertEqual(set(sonuc[0]["araclar"]), {"gitleaks", "bandit"})
        self.assertIn(b["parmak_izi"], sonuc[0]["ek_parmak_izleri"])

    def test_farkli_satir_ayri(self):
        self.assertEqual(len(bulgu.tekillestir([self._b("gitleaks", "orta", "a.py:3"),
                                                self._b("gitleaks", "orta", "a.py:9")])), 2)

    def test_siralama(self):
        liste = bulgu.tekillestir([self._b("gitleaks", "dusuk", "a.py:1"), self._b("bandit", "kritik", "b.py:1")])
        self.assertEqual([b["ciddiyet"] for b in liste], ["kritik", "dusuk"])

    def test_tum_parmak_izleri(self):
        a = self._b("gitleaks", "orta", "a.py:3", ["CWE-78"])
        b = self._b("bandit", "orta", "a.py:3", ["CWE-78"])
        birlesik = bulgu.tekillestir([a, b])[0]
        self.assertEqual(len(bulgu.tum_parmak_izleri(birlesik)), 2)

    def test_satirsiz_konum_capraz_birlesmez(self):
        a = bulgu.yeni("nikto", "web", "orta", "x", "http://h/", "h", kural="k1", kaynak=["CWE-79"])
        b = bulgu.yeni("zaproxy", "web", "orta", "x", "http://h/", "h", kural="k2", kaynak=["CWE-79"])
        self.assertEqual(len(bulgu.tekillestir([a, b])), 2)


class KanitGucu(Temel):
    def test_poe_ve_dogrulama_eklenir(self):
        b = bulgu.yeni("elle", "web", "yuksek", "Baslik", "https://ornek.invalid/", "ornek.invalid",
                       poe=3, dogrulama="dogrulandi", karsi_kanit="*karsi*", guven_gerekcesi="olculdu")
        self.assertEqual(b["poe"], 3)
        self.assertEqual(b["dogrulama"], "dogrulandi")
        self.assertIn("karsi", b["karsi_kanit"])
        self.assertEqual(b["guven_gerekcesi"], "olculdu")

    def test_yanlis_poe_ve_dogrulama_reddedilir(self):
        for poe in (-1, 5, "3", True, 1.5):
            with self.subTest(poe=poe), self.assertRaises(ValueError):
                bulgu.yeni("elle", "web", "yuksek", "B", "k", "h", poe=poe)
        with self.assertRaises(ValueError):
            bulgu.yeni("elle", "web", "yuksek", "B", "k", "h", dogrulama="uydurma")

    def test_alanlar_istege_bagli(self):
        b = bulgu.yeni("elle", "web", "dusuk", "B", "k", "h")
        for alan in ("poe", "dogrulama", "karsi_kanit", "guven_gerekcesi"):
            self.assertNotIn(alan, b)


if __name__ == "__main__":
    unittest.main()
