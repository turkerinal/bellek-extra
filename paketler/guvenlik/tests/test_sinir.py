"""Döngü bekçisi, hız sınırlayıcı ve dış araç hız bayrakları."""

import contextlib
import io
import json
import multiprocessing
import os
import stat
import threading
import unittest
from unittest import mock

from yardim import Temel

from guvenlik import ayar, sinir

KOMUT = ["web", "http://127.0.0.1:8000/", "--seviye", "kesif"]
T0 = 1_700_000_000.0


def _kaydet_surec(komut, kez):
    for _ in range(kez):
        sinir.kaydet(komut, [], True, T0)


class DonguBekcisi(Temel):
    def setUp(self):
        super().setUp()
        self.yol = ayar.veri_dizini() / "sinir.json"

    def kos(self, izler=(), hatali=False, simdi=T0, komut=KOMUT):
        sinir.denetle(komut, simdi)
        sinir.kaydet(komut, list(izler), hatali, simdi)

    def kilitle(self, simdi=T0, komut=KOMUT):
        for _ in range(3):
            self.kos(hatali=True, simdi=simdi, komut=komut)

    def reddedilir(self, simdi=T0, komut=KOMUT):
        with self.assertRaises(sinir.SinirHata) as h:
            sinir.denetle(komut, simdi)
        return str(h.exception)

    def sessiz(self, f, *a):
        hata = io.StringIO()
        with contextlib.redirect_stderr(hata):
            f(*a)
        return hata.getvalue()

    def test_uc_hatadan_sonra_dorduncu_reddedilir(self):
        self.kilitle()
        ileti = self.reddedilir(T0 + 600)
        self.assertIn("3 kez", ileti)
        self.assertIn("50 dk", ileti)
        self.assertNotIn("127.0.0.1", ileti)

    def test_ilk_basarili_kosu_sonucsuz_sayilmaz(self):
        for _ in range(4):  # ilki karşılaştırma tabanı, sonraki üçü değişmeyen
            self.kos(["a", "b"])
        self.reddedilir()

    def test_bulgu_sirasi_ve_yinelenmesi_farki_degistirmez(self):
        for izler in (["a", "b"], ["b", "a"], ["a", "b", "a"], ["b", "a"]):
            self.kos(izler)
        self.reddedilir()

    def test_yeni_ve_eksilen_bulgu_sayaci_sifirlar(self):
        for degisen in (["a", "b", "c"], ["a"]):
            with self.subTest(degisen):
                for _ in range(3):
                    self.kos(["a", "b"])
                self.kos(degisen)
                self.kos(degisen)
                self.kos(degisen)
                sinir.denetle(KOMUT, T0)

    def test_hatali_kosu_karsilastirma_kumesini_bozmaz(self):
        self.kos(["a"])
        self.kos([], hatali=True)
        self.kos(["a"])
        self.kos([], hatali=True)
        self.reddedilir()

    def test_baska_komut_etkilenmez(self):
        self.kilitle()
        sinir.denetle(["ag", "tara"], T0)
        sinir.denetle(["web", "http://127.0.0.1:8000/ --seviye", "kesif"], T0)

    def test_bir_saat_siniri(self):
        self.kilitle()
        self.reddedilir(T0 + 3599)
        sinir.denetle(KOMUT, T0 + 3600)
        self.kos(hatali=True, simdi=T0 + 3600)
        sinir.denetle(KOMUT, T0 + 3600)  # sayaç 4'e değil 1'e çıktı

    def test_ret_beklemeyi_uzatmaz(self):
        self.kilitle()
        self.reddedilir(T0 + 3000)
        sinir.denetle(KOMUT, T0 + 3600)

    def test_saat_geri_giderse_kilitli_kalmaz(self):
        self.kilitle()
        sinir.denetle(KOMUT, T0 - 1)
        self.kos(hatali=True, simdi=T0 - 7200)
        sinir.denetle(KOMUT, T0 - 7200)

    def test_eski_girdiler_budanir(self):
        self.kos(komut=["eski"], simdi=T0)
        self.kos(komut=["sinirda"], simdi=T0 + 60)
        self.kos(simdi=T0 + 60 + 24 * 3600)
        kalan = json.loads(self.yol.read_text(encoding="utf-8"))["komutlar"]
        self.assertEqual(set(kalan), {sinir.anahtar(["sinirda"]), sinir.anahtar(KOMUT)})

    def test_komut_duz_yazilmaz_ve_izin_0600(self):
        self.kos(komut=["web", "http://127.0.0.1/?anahtar=cok-gizli"], izler=["iz-1"])
        for p in ayar.veri_dizini().iterdir():
            self.assertNotIn("cok-gizli", p.read_text(encoding="utf-8"))
            self.assertEqual(stat.S_IMODE(p.stat().st_mode), 0o600, p.name)

    def test_bozuk_dosya_kilitlemez_ama_bildirilir(self):
        a = sinir.anahtar(KOMUT)
        kayit = {"sayac": 3, "zaman": T0, "bulgular": None}
        bozuklar = [b"", b"{yarim", b"\xff\xfe", b"[]", b'{"komutlar": []}', b"[" * 200_000,
                    *(json.dumps({"komutlar": {a: k}}).encode() for k in (
                        7, {}, {**kayit, "sayac": "3"}, {**kayit, "sayac": -1}, {**kayit, "zaman": float("nan")},
                        {**kayit, "zaman": 10 ** 400}, {**kayit, "bulgular": []}))]
        ayar.dizin_hazirla(self.yol.parent)
        for icerik in bozuklar:
            with self.subTest(icerik[:60]):
                self.yol.write_bytes(icerik)
                self.assertIn("sıfırlandı", self.sessiz(sinir.denetle, KOMUT, T0))
                self.assertEqual(self.yol.with_name("sinir.json.bozuk").read_bytes(), icerik)
                self.assertEqual(self.sessiz(sinir.denetle, KOMUT, T0), "")  # bir kez bildirilir
        self.kilitle()
        self.reddedilir()

    def test_yazilamayan_kayit_kosuyu_dusurmez(self):
        with mock.patch.object(ayar, "json_yaz", side_effect=OSError(28, "yer yok")):
            self.assertIn("yer yok", self.sessiz(sinir.kaydet, KOMUT, [], True, T0))

    def test_kilit_alinamazsa_ve_fcntl_yoksa_calisir(self):
        with mock.patch.object(sinir, "fcntl", None):
            self.kilitle()
            self.reddedilir()
        (self.yol.parent / "sinir.json.kilit").mkdir()
        with contextlib.redirect_stderr(io.StringIO()) as hata:
            self.reddedilir()
        self.assertIn("kilitsiz", hata.getvalue())

    def test_es_zamanli_surecler_sayac_kaybetmez(self):
        baglam = multiprocessing.get_context("fork" if os.name == "posix" else None)
        surecler = [baglam.Process(target=_kaydet_surec, args=(KOMUT, 25)) for _ in range(4)]
        for s in surecler:
            s.start()
        for s in surecler:
            s.join(30)
            self.assertEqual(s.exitcode, 0)
        kayit = json.loads(self.yol.read_text(encoding="utf-8"))["komutlar"][sinir.anahtar(KOMUT)]
        self.assertEqual(kayit["sayac"], 100)


class SahteSaat:
    def __init__(self):
        self.t = 0.0
        self.uykular = []

    def __call__(self):
        return self.t

    def uyu(self, sn):
        self.uykular.append(sn)
        self.t += sn


class HizSiniri(unittest.TestCase):
    def test_ayni_hedef_aralikli_farkli_hedef_beklemez(self):
        s = SahteSaat()
        h = sinir.Hiz(10, s, s.uyu)
        h.bekle("a")
        h.bekle("b")
        self.assertEqual(s.uykular, [])
        h.bekle("a")
        h.bekle("a")
        self.assertAlmostEqual(s.t, 0.2)

    def test_bos_gecen_sure_birikip_patlama_olmaz(self):
        s = SahteSaat()
        h = sinir.Hiz(10, s, s.uyu)
        h.bekle("a")
        s.t = 100.0
        for _ in range(3):
            h.bekle("a")
        self.assertAlmostEqual(s.t, 100.2)

    def test_uyuyan_is_parcacigi_oteki_hedefi_tutmaz(self):
        uyudu, birak = threading.Event(), threading.Event()

        def uyu(_sn):
            uyudu.set()
            birak.wait(10)

        h = sinir.Hiz(1, lambda: 0.0, uyu)
        h.bekle("a")
        uyuyan = threading.Thread(target=h.bekle, args=("a",))
        uyuyan.start()
        self.assertTrue(uyudu.wait(10))
        oteki = threading.Thread(target=h.bekle, args=("b",), daemon=True)
        oteki.start()
        oteki.join(5)
        takildi = oteki.is_alive()
        birak.set()
        uyuyan.join(10)
        self.assertFalse(takildi)

    def test_es_zamanli_istekler_ayri_sira_alir(self):
        uykular = []
        h = sinir.Hiz(10, lambda: 0.0, uykular.append)
        isler = [threading.Thread(target=h.bekle, args=("a",)) for _ in range(64)]
        for i in isler:
            i.start()
        for i in isler:
            i.join(10)
        self.assertEqual([round(u, 6) for u in sorted(uykular)], [round(n / 10, 6) for n in range(1, 64)])

    def test_hedefler_sinirsiz_birikmez_ama_bekleyen_silinmez(self):
        s = SahteSaat()
        h = sinir.Hiz(10, s, s.uyu)
        for n in range(20_000):
            h.bekle(f"hedef-{n}")
            s.t += 0.01
        self.assertLessEqual(len(h._sonraki), sinir.BUDAMA_ESIGI + 1)
        s.uykular.clear()
        h.bekle("hedef-19999")
        self.assertAlmostEqual(s.uykular[0], 0.09)

    def test_gecersiz_hiz(self):
        for hiz in (0, -1, float("inf"), float("nan")):
            with self.subTest(hiz), self.assertRaises(ValueError):
                sinir.Hiz(hiz)


class AracBayraklari(unittest.TestCase):
    def test_bayraksiz_arac_bos_ve_donen_liste_kopya(self):
        for ad in ("testssl", "zaproxy", "gitleaks", "bilinmeyen"):
            self.assertEqual(sinir.arac_bayraklari(ad), [])
        sinir.arac_bayraklari("nmap").append("-A")
        self.assertNotIn("-A", sinir.arac_bayraklari("nmap"))

    def test_nmap_toplam_hizi_sinirli(self):
        b = sinir.arac_bayraklari("nmap")
        self.assertLessEqual(int(b[b.index("--max-rate") + 1]), 100)


if __name__ == "__main__":
    unittest.main()
