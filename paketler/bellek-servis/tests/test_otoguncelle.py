"""Yayımlanmış yeni motor sürümüne otomatik geçiş: tetik kuralı, sessizlik ve hata davranışı."""

import json
import os
import tempfile
import unittest

_ILK = tempfile.TemporaryDirectory()
os.environ.setdefault("BELLEK_SERVIS_DURUM", _ILK.name)

from bellek_servis import otoguncelle  # noqa: E402

AYAR = {"vault": "/v", "otomatik_guncelleme": True, "otomatik_guncelleme_aralik_saat": 6}
SAAT = 1_800_000_000.0


class Calis:
    """Sahte motor: `guncelleme kontrol --oto` çıktısı ayarlanır (karar motorundur)."""

    def __init__(self, sonuc="guncel", surum="0.94.0", rc=0, yapildi=True, en_yeni="0.94.0", **oto):
        self.rc, self.cagrilar = rc, []
        self.cikti = {"yapildi": yapildi, "en_yeni": en_yeni, "oto": {"durum": sonuc, "surum": surum, **oto}}

    def __call__(self, a, cwd=None, sure=0):
        self.cagrilar.append(a)
        return self.rc, json.dumps(self.cikti), ""


def kos(calis, durum=None, canli="0.93.1", ayar=None, saat=SAAT):
    durum = {"kuyruk": []} if durum is None else durum
    otoguncelle.calistir(durum, ayar or AYAR, calis, lambda: canli, saat)
    return durum


class Tetik(unittest.TestCase):
    def test_karar_motorundur_uygula_dogrudan_cagrilmaz(self):
        """Elle kullanılan `uygula` imzasız etiketi de kurar; servis onu asla çağırmaz."""
        c = Calis("tamam")
        kos(c)
        self.assertEqual([x[1:] for x in c.cagrilar], [["guncelleme", "kontrol", "--oto", "--json"]])

    def test_kurulan_surum_bildirilir_ve_izleyici_tekrarlamaz(self):
        d = {"kuyruk": [], "surumler": {"motor": {"surum": "0.93.1", "kimlik": "aaaa1111"}}}
        otoguncelle.calistir(d, AYAR, Calis("tamam"), lambda: "0.93.1", SAAT, lambda: {"surum": "0.94.0", "kimlik": "bbbb2222"})
        self.assertEqual(len(d["kuyruk"]), 1)
        self.assertIn("0.93.1 → 0.94.0", d["kuyruk"][0])
        self.assertEqual(d["surumler"]["motor"], {"surum": "0.94.0", "kimlik": "bbbb2222"})

    def test_doctor_sorunu_iletide_gorunur(self):
        self.assertIn("doctor sorun", kos(Calis("tamam", neden="doctor: x"))["kuyruk"][0])

    def test_canli_surum_okunamazsa_dokunmaz(self):
        c = Calis("tamam")
        kos(c, canli=None)
        self.assertEqual(c.cagrilar, [])

    def test_kapali_ayar_hicbir_sey_yapmaz(self):
        c = Calis("tamam")
        kos(c, ayar={**AYAR, "otomatik_guncelleme": False})
        self.assertEqual(c.cagrilar, [])


class Sessizlik(unittest.TestCase):
    def test_guncel_uydu_ertelenen_ve_suren_basarisizlik_sayilmaz(self):
        for sonuc in ("guncel", "uydu", "ertelendi", "suruyor", None):
            with self.subTest(sonuc):
                d = kos(Calis(sonuc))
                self.assertEqual(d["kuyruk"], [])
                self.assertNotIn("basarisiz", d["otoguncelle"])

    def test_aralik_ve_erken_tekrar(self):
        for calis, bekleme in ((Calis("guncel"), 6 * 3600), (Calis("suruyor"), 3600), (Calis(rc=1), 3600),
                               (Calis(yapildi=False), 3600), (Calis(en_yeni=None), 3600)):
            d = kos(calis)
            self.assertEqual(d["kuyruk"], [])
            c2 = Calis("tamam")
            kos(c2, d, saat=SAAT + bekleme - 10)
            self.assertEqual(c2.cagrilar, [])
            kos(c2, d, saat=SAAT + bekleme + 10)
            self.assertEqual(len(d["kuyruk"]), 1)


class Basarisizlik(unittest.TestCase):
    def test_surum_basina_bir_kez_bildirilir(self):
        d = kos(Calis("basarisiz"))
        self.assertIn("BAŞARISIZ", d["kuyruk"][0])
        kos(Calis("basarisiz"), d, saat=SAAT + 7 * 3600)
        self.assertEqual(len(d["kuyruk"]), 1)
        kos(Calis("basarisiz", surum="0.94.1"), d, saat=SAAT + 14 * 3600)
        self.assertEqual(len(d["kuyruk"]), 2)

    def test_bozuk_cikti_sessiz_ve_gecersiz_surum_iletiye_girmez(self):
        d = {"kuyruk": []}
        otoguncelle.calistir(d, AYAR, lambda a, cwd=None, sure=0: (0, "çöp", ""), lambda: "0.93.1", SAAT)
        self.assertEqual(d["kuyruk"], [])
        self.assertEqual(kos(Calis("tamam", surum="1.0.0; rm -rf /"))["kuyruk"], [])


if __name__ == "__main__":
    unittest.main()


class EkPaket(unittest.TestCase):
    """Yüklü ek paketlerin otomatik güncellenmesi: motorun `extra otomatik` komutu çağrılır, ileti kuyruğa girer."""

    def kos(self, cikti, rc=0, ayar=None, durum=None, saat=SAAT):
        self.cagrilar = []

        def calis(a, cwd=None, sure=0):
            self.cagrilar.append(a)
            return rc, json.dumps(cikti), ""
        durum = {"kuyruk": []} if durum is None else durum
        otoguncelle.ek_paketler(durum, ayar or AYAR, calis, saat)
        return durum

    def test_mesaj_kuyruga_girer_komut_extra_otomatik(self):
        d = self.kos({"durum": "tamam", "mesajlar": ["Ek paket güncellendi: x 1.0.0 → 1.1.0."]})
        self.assertEqual(d["kuyruk"], ["Ek paket güncellendi: x 1.0.0 → 1.1.0."])
        self.assertEqual(self.cagrilar[0][1:], ["extra", "otomatik", "--json"])

    def test_mesaj_yoksa_sessiz(self):
        self.assertEqual(self.kos({"durum": "tamam", "mesajlar": []})["kuyruk"], [])

    def test_varsayilan_acik_ve_false_kapatir(self):
        self.assertEqual(len(self.kos({"mesajlar": ["a"]}, ayar={"vault": "/v"})["kuyruk"]), 1)
        d = self.kos({"mesajlar": ["a"]}, ayar={**AYAR, "ek_paket_guncelleme": False})
        self.assertEqual((d["kuyruk"], self.cagrilar), ([], []))

    def test_aralik_icinde_tekrar_cagrilmaz(self):
        d = self.kos({"mesajlar": []})
        self.kos({"mesajlar": []}, durum=d, saat=SAAT + 600)
        self.assertEqual(len(self.cagrilar), 0)
        self.kos({"mesajlar": []}, durum=d, saat=SAAT + 3700)
        self.assertEqual(len(self.cagrilar), 1)

    def test_komut_hatasi_ve_bozuk_cikti_sessiz_surer(self):
        for rc, cikti in ((1, {}), (0, None)):
            d = self.kos(cikti, rc=rc)
            self.assertEqual(d["kuyruk"], [])
