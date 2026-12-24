"""Gürültü profili, araç bayrakları, hız sınırı, geri çekilme ve bütçe testleri."""

import os
import unittest
from unittest.mock import patch

from yardim import Temel

from guvenlik import gurultu


class SahteSaat:
    """Uyu çağrıldığında saati ilerleten sahte saat."""

    def __init__(self, baslangic: float = 0.0):
        self.simdi = float(baslangic)
        self.uyunan = []

    def saat(self) -> float:
        return self.simdi

    def uyu(self, saniye: float) -> None:
        self.uyunan.append(saniye)
        self.simdi += saniye


class ProfilTest(Temel):
    def test_profil_al_varsayilan_ve_env(self):
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("GUVENLIK_GURULTU", None)
            varsayilan = gurultu.profil_al()
            self.assertEqual(varsayilan["ad"], "dengeli")
            self.assertEqual(varsayilan["rps"], 5.0)
            self.assertEqual(varsayilan["burst"], 10)
            self.assertEqual(varsayilan["eszamanli"], 2)
            self.assertEqual(varsayilan["jitter"], 0.2)
            self.assertEqual(varsayilan["onbellek_sn"], 30)
            self.assertEqual(varsayilan["geri_cekilme_sn"], 10.0)
            self.assertEqual(varsayilan["retry"], 3)
            os.environ["GUVENLIK_GURULTU"] = "sessiz"
            self.assertEqual(gurultu.profil_al()["ad"], "sessiz")
            self.assertEqual(gurultu.profil_al()["rps"], 2.0)
            os.environ["GUVENLIK_GURULTU"] = ""
            self.assertEqual(gurultu.profil_al()["ad"], "dengeli")
            os.environ["GUVENLIK_GURULTU"] = "bilinmeyen"
            with self.assertRaises(ValueError):
                gurultu.profil_al()

    def test_profil_al_adi_ve_kopya(self):
        for ad, rps in (("sessiz", 2.0), ("dengeli", 5.0), ("agresif", 20.0)):
            p = gurultu.profil_al(ad)
            self.assertEqual(p["ad"], ad)
            self.assertEqual(p["rps"], rps)
        p = gurultu.profil_al("sessiz")
        p["rps"] = 999
        self.assertEqual(gurultu.profil_al("sessiz")["rps"], 2.0)
        self.assertEqual(set(gurultu.PROFILLER), {"sessiz", "dengeli", "agresif"})
        with self.assertRaises(ValueError):
            gurultu.profil_al("hizli")
        with self.assertRaises(ValueError):
            gurultu.profil_al("")
        with self.assertRaises(ValueError):
            gurultu.profil_al(3)

    def test_profil_coz_dict_ve_none(self):
        self.assertEqual(gurultu._profil_coz("agresif")["rps"], 20.0)
        self.assertEqual(gurultu._profil_coz(None)["ad"], "dengeli")
        ozel = gurultu._profil_coz({"rps": 10.0, "eszamanli": 3})
        self.assertEqual(ozel["rps"], 10.0)
        self.assertEqual(ozel["eszamanli"], 3)
        self.assertEqual(ozel["burst"], 10)
        with self.assertRaises(ValueError):
            gurultu._profil_coz(5)


class BayrakTest(Temel):
    def test_nmap_profilleri(self):
        self.assertEqual(gurultu.arac_bayraklari("nmap", "sessiz"),
                         ["-T2", "--max-rate", "2", "--max-retries", "2"])
        self.assertEqual(gurultu.arac_bayraklari("nmap", "dengeli"),
                         ["-T3", "--max-rate", "5", "--max-retries", "2"])
        self.assertEqual(gurultu.arac_bayraklari("nmap", "agresif"),
                         ["-T4", "--max-rate", "20"])
        self.assertEqual(gurultu.arac_bayraklari("NMAP", "agresif"),
                         ["-T4", "--max-rate", "20"])
        self.assertEqual(gurultu.arac_bayraklari("nmap", {"rps": 2.0, "eszamanli": 1}),
                         ["-T2", "--max-rate", "2", "--max-retries", "2"])

    def test_diger_araclar_dengeli(self):
        beklenen = {
            "sqlmap": ["--delay", "0.2", "--threads", "1"],
            "gobuster": ["--threads", "2", "--delay", "200ms"],
            "ffuf": ["-rate", "5", "-t", "2"],
            "nuclei": ["-rl", "5", "-c", "2"],
            "httpx": ["-rl", "5", "-t", "2"],
            "katana": ["-rl", "5", "-c", "2"],
            "nikto": ["-Pause", "1"],
            "dalfox": ["--rate-limit", "5", "--workers", "2"],
        }
        for arac, bayraklar in beklenen.items():
            with self.subTest(arac=arac):
                self.assertEqual(gurultu.arac_bayraklari(arac), bayraklar)

    def test_diger_araclar_sessiz_ve_agresif(self):
        sessiz = {
            "sqlmap": ["--delay", "0.5", "--threads", "1"],
            "gobuster": ["--threads", "1", "--delay", "500ms"],
            "ffuf": ["-rate", "2", "-t", "1"],
            "nuclei": ["-rl", "2", "-c", "1"],
            "httpx": ["-rl", "2", "-t", "1"],
            "katana": ["-rl", "2", "-c", "1"],
            "nikto": ["-Pause", "1"],
            "dalfox": ["--rate-limit", "2", "--workers", "1"],
        }
        agresif = {
            "sqlmap": ["--delay", "0.05", "--threads", "1"],
            "gobuster": ["--threads", "4", "--delay", "50ms"],
            "ffuf": ["-rate", "20", "-t", "4"],
            "nuclei": ["-rl", "20", "-c", "4"],
            "httpx": ["-rl", "20", "-t", "4"],
            "katana": ["-rl", "20", "-c", "4"],
            "nikto": ["-Pause", "1"],
            "dalfox": ["--rate-limit", "20", "--workers", "4"],
        }
        for arac, bayraklar in sessiz.items():
            self.assertEqual(gurultu.arac_bayraklari(arac, "sessiz"), bayraklar, arac)
        for arac, bayraklar in agresif.items():
            self.assertEqual(gurultu.arac_bayraklari(arac, "agresif"), bayraklar, arac)

    def test_bilinmeyen_arac_bos(self):
        for arac in ("", None, "bilinmeyen-arac", "masscan"):
            self.assertEqual(gurultu.arac_bayraklari(arac), [])


class HizSiniriTest(Temel):
    def test_ilk_burst_beklemesiz_sonraki_bekler(self):
        sahte = SahteSaat()
        h = gurultu.HizSiniri("sessiz", saat=sahte.saat, uyu=sahte.uyu, jitter=False)
        for _ in range(4):
            self.assertEqual(h.bekle(), 0.0)
        self.assertEqual(sahte.uyunan, [])
        self.assertAlmostEqual(h.bekle(), 0.5)
        self.assertEqual(len(sahte.uyunan), 1)
        self.assertAlmostEqual(sahte.uyunan[0], 0.5)
        self.assertAlmostEqual(sahte.simdi, 0.5)
        self.assertAlmostEqual(h.bekle(), 0.5)
        self.assertAlmostEqual(sahte.simdi, 1.0)
        self.assertEqual(len(sahte.uyunan), 2)

    def test_farkli_anahtarlar_bagimsiz_kovalar(self):
        sahte = SahteSaat()
        h = gurultu.HizSiniri("sessiz", saat=sahte.saat, uyu=sahte.uyu, jitter=False)
        self.assertEqual(h.bekle("a"), 0.0)
        self.assertEqual(h.bekle("a"), 0.0)
        self.assertEqual(h.bekle("b"), 0.0)
        self.assertIn("a", h._kovalar)
        self.assertIn("b", h._kovalar)
        self.assertIn("genel", h._kovalar)
        # Her anahtarın kendi kovası ayrı harcanır; kullanılmayan anahtar dolu kalır.
        self.assertAlmostEqual(h._kova("a", sahte.simdi), 2.0)
        self.assertAlmostEqual(h._kova("b", sahte.simdi), 3.0)
        self.assertAlmostEqual(h._kova("hiç-kullanılmayan", sahte.simdi), 4.0)
        self.assertAlmostEqual(h._kova("genel", sahte.simdi), 1.0)

    def test_global_sinir_anahtarlar_arasi(self):
        sahte = SahteSaat()
        h = gurultu.HizSiniri("sessiz", saat=sahte.saat, uyu=sahte.uyu, jitter=False)
        for i in range(4):
            self.assertEqual(h.bekle(f"host-{i}"), 0.0)
        self.assertAlmostEqual(h.bekle("yeni-host"), 0.5)

    def test_jitter_eklenir_ve_kapatilir(self):
        sahte = SahteSaat()
        with patch.object(gurultu.random, "uniform", return_value=0.25) as rastgele:
            h = gurultu.HizSiniri("sessiz", saat=sahte.saat, uyu=sahte.uyu)
            for _ in range(4):
                self.assertEqual(h.bekle(), 0.0)
            rastgele.assert_not_called()
            bekleme = h.bekle()
            self.assertAlmostEqual(bekleme, 0.75)
            rastgele.assert_called_once()
            self.assertAlmostEqual(sahte.simdi, 0.75)
        sahte2 = SahteSaat()
        h2 = gurultu.HizSiniri("sessiz", saat=sahte2.saat, uyu=sahte2.uyu, jitter=False)
        for _ in range(4):
            h2.bekle()
        with patch.object(gurultu.random, "uniform") as rastgele:
            self.assertAlmostEqual(h2.bekle(), 0.5)
            rastgele.assert_not_called()

    def test_profil_dict_ve_varsayilan(self):
        sahte = SahteSaat()
        h = gurultu.HizSiniri({"rps": 1.0, "burst": 1, "jitter": 0},
                              saat=sahte.saat, uyu=sahte.uyu)
        self.assertEqual(h.bekle(), 0.0)
        self.assertAlmostEqual(h.bekle(), 1.0)
        sahte2 = SahteSaat()
        varsayilan = gurultu.HizSiniri(saat=sahte2.saat, uyu=sahte2.uyu, jitter=False)
        self.assertEqual(varsayilan.bekle(), 0.0)
        self.assertEqual(varsayilan.profil["ad"], "dengeli")


class GeriCekilTest(Temel):
    def test_429_503_ve_digerleri(self):
        self.assertEqual(gurultu.geri_cekil(200), 0.0)
        self.assertEqual(gurultu.geri_cekil(404), 0.0)
        self.assertEqual(gurultu.geri_cekil(500), 0.0)
        self.assertEqual(gurultu.geri_cekil(429, "dengeli"), 10.0)
        self.assertEqual(gurultu.geri_cekil(503, "dengeli"), 10.0)

    def test_deneme_katlanmasi_ve_tavan(self):
        self.assertEqual(gurultu.geri_cekil(429, "sessiz", 1), 30.0)
        self.assertEqual(gurultu.geri_cekil(429, "sessiz", 2), 60.0)
        self.assertEqual(gurultu.geri_cekil(503, "sessiz", 3), 120.0)
        self.assertEqual(gurultu.geri_cekil(429, "sessiz", 4), 240.0)
        self.assertEqual(gurultu.geri_cekil(429, "sessiz", 5), 300.0)
        self.assertEqual(gurultu.geri_cekil(429, "sessiz", 50), 300.0)
        self.assertEqual(gurultu.geri_cekil(503, "agresif", 1), 5.0)
        self.assertEqual(gurultu.geri_cekil(503, "agresif", 3), 20.0)

    def test_gecersiz_deneme(self):
        for deneme in (0, -1, -5, True, 1.5, "1"):
            with self.subTest(deneme=deneme):
                with self.assertRaises(ValueError):
                    gurultu.geri_cekil(429, "dengeli", deneme)

    def test_profil_adi_ve_dict(self):
        self.assertEqual(gurultu.geri_cekil(429, {"geri_cekilme_sn": 2.0}, 2), 4.0)
        with self.assertRaises(ValueError):
            gurultu.geri_cekil(429, "yok")


class ButceTest(Temel):
    def test_baslatmadan_durum(self):
        b = gurultu.Butce(10.0, saat=SahteSaat().saat)
        self.assertFalse(b.tukendi())
        self.assertEqual(b.gecen(), 0.0)
        self.assertEqual(b.kalan(), 10.0)
        ozet = b.ozet()
        self.assertEqual(ozet["gecen_sn"], 0.0)
        self.assertEqual(ozet["kalan_sn"], 10.0)
        self.assertFalse(ozet["tukendi"])

    def test_sure_dolumu_ve_kalan(self):
        sahte = SahteSaat(100.0)
        b = gurultu.Butce(10.0, saat=sahte.saat)
        b.basla()
        sahte.simdi += 4.0
        self.assertAlmostEqual(b.gecen(), 4.0)
        self.assertAlmostEqual(b.kalan(), 6.0)
        self.assertFalse(b.tukendi())
        sahte.simdi += 6.0
        self.assertTrue(b.tukendi())
        self.assertEqual(b.kalan(), 0.0)
        sahte.simdi += 5.0
        self.assertTrue(b.tukendi())
        self.assertEqual(b.kalan(), 0.0)

    def test_bayt_dolumu(self):
        sahte = SahteSaat()
        b = gurultu.Butce(60.0, azami_cikti_bayt=100, saat=sahte.saat)
        b.basla()
        b.harcama_yaz(60)
        self.assertFalse(b.tukendi())
        self.assertEqual(b.ozet()["yazilan_bayt"], 60)
        b.harcama_yaz(40)
        self.assertTrue(b.tukendi())
        self.assertEqual(b.ozet()["azami_cikti_bayt"], 100)
        self.assertEqual(b.ozet()["yazilan_bayt"], 100)
        b.harcama_yaz(5)
        self.assertTrue(b.tukendi())

    def test_baslatmadan_bayt_tukendi_false(self):
        b = gurultu.Butce(60.0, azami_cikti_bayt=10)
        b.harcama_yaz(20)
        self.assertFalse(b.tukendi())
        b.basla()
        self.assertTrue(b.tukendi())

    def test_ozet_anahtarlari(self):
        sahte = SahteSaat()
        b = gurultu.Butce(5.0, azami_cikti_bayt=None, saat=sahte.saat)
        b.basla()
        sahte.simdi += 2.0
        ozet = b.ozet()
        self.assertEqual(set(ozet), {"azami_sn", "gecen_sn", "kalan_sn",
                                     "azami_cikti_bayt", "yazilan_bayt", "tukendi"})
        self.assertAlmostEqual(ozet["azami_sn"], 5.0)
        self.assertAlmostEqual(ozet["gecen_sn"], 2.0)
        self.assertAlmostEqual(ozet["kalan_sn"], 3.0)
        self.assertIsNone(ozet["azami_cikti_bayt"])
        self.assertEqual(ozet["yazilan_bayt"], 0)
        self.assertFalse(ozet["tukendi"])

    def test_negatif_ve_gecersiz_girdi(self):
        for azami in (-1, -0.1, "10", None, True, float("nan"), float("inf")):
            with self.subTest(azami=azami):
                with self.assertRaises(ValueError):
                    gurultu.Butce(azami)
        for bayt in (-1, 1.5, "10", True):
            with self.subTest(bayt=bayt):
                with self.assertRaises(ValueError):
                    gurultu.Butce(10.0, azami_cikti_bayt=bayt)
        b = gurultu.Butce(10.0)
        for harcama in (-1, -10, 1.5, "5", True):
            with self.subTest(harcama=harcama):
                with self.assertRaises(ValueError):
                    b.harcama_yaz(harcama)
        self.assertEqual(b.yazilan_bayt, 0)


if __name__ == "__main__":
    unittest.main()
