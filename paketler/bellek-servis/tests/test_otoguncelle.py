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
    """Sahte komut çalıştırıcı: kontrol ve uygula çıktıları ayarlanır."""

    def __init__(self, en_yeni="0.93.1", kontrol_rc=0, uygula_rc=0, uygula_tamam=True, yapildi=True):
        self.en_yeni, self.kontrol_rc, self.uygula_rc = en_yeni, kontrol_rc, uygula_rc
        self.uygula_tamam, self.yapildi = uygula_tamam, yapildi
        self.cagrilar = []

    def __call__(self, a, cwd=None, sure=0):
        self.cagrilar.append(a)
        op = a[2]
        if op == "kontrol":
            if self.kontrol_rc:
                return self.kontrol_rc, "", "ağ yok"
            return 0, json.dumps({"yapildi": self.yapildi, "en_yeni": self.en_yeni}), ""
        if op == "uygula":
            return self.uygula_rc, json.dumps({"tamam": self.uygula_tamam, "etiket": "v" + str(self.en_yeni),
                                               "adimlar": [{"adim": "doctor", "kod": 0 if self.uygula_tamam else 1,
                                                            "cikti": "x"}]}), ""
        raise AssertionError(a)

    def uygulandi(self):
        return any(c[2] == "uygula" for c in self.cagrilar)


def kos(calis, durum=None, canli="0.93.1", ayar=None, saat=SAAT):
    durum = {"kuyruk": []} if durum is None else durum
    otoguncelle.calistir(durum, ayar or AYAR, calis, lambda: canli, saat)
    return durum


class Tetik(unittest.TestCase):
    def test_uzakta_ayni_surum_sessiz_ve_uygulamaz(self):
        c = Calis(en_yeni="0.93.1")
        d = kos(c)
        self.assertFalse(c.uygulandi())
        self.assertEqual(d["kuyruk"], [])

    def test_daha_dusuk_surum_asla_uygulanmaz(self):
        c = Calis(en_yeni="0.93.0")
        kos(c)
        self.assertFalse(c.uygulandi())

    def test_sayisal_karsilastirma_0_100_0_93_den_buyuk(self):
        c = Calis(en_yeni="0.100.0")
        kos(c)
        self.assertTrue(c.uygulandi())

    def test_yeni_surum_uygulanir_ve_bildirilir(self):
        c = Calis(en_yeni="0.94.0")
        d = kos(c)
        self.assertTrue(c.uygulandi())
        self.assertEqual(len(d["kuyruk"]), 1)
        self.assertIn("0.93.1", d["kuyruk"][0])
        self.assertIn("0.94.0", d["kuyruk"][0])

    def test_uygula_komutu_force_icermez(self):
        c = Calis(en_yeni="0.94.0")
        kos(c)
        uyg = [x for x in c.cagrilar if x[2] == "uygula"][0]
        self.assertFalse(any("force" in s or s == "-f" for s in uyg))

    def test_gecersiz_surum_metni_yok_sayilir(self):
        for kotu in (None, "", "v0.94.0", "0.94", "0.94.0-rc1", "1.0.0; rm -rf /"):
            c = Calis(en_yeni=kotu)
            kos(c)
            self.assertFalse(c.uygulandi(), kotu)

    def test_canli_surum_okunamazsa_dokunmaz(self):
        c = Calis(en_yeni="0.94.0")
        kos(c, canli=None)
        self.assertFalse(c.uygulandi())


class Sessizlik(unittest.TestCase):
    def test_aralik_dolmadan_ag_cagrisi_yok(self):
        c = Calis(en_yeni="0.93.1")
        d = kos(c)
        c2 = Calis(en_yeni="0.94.0")
        kos(c2, d, saat=SAAT + 3600)
        self.assertEqual(c2.cagrilar, [])
        kos(c2, d, saat=SAAT + 6 * 3600 + 1)
        self.assertTrue(c2.uygulandi())

    def test_kapali_ayar_hicbir_sey_yapmaz(self):
        c = Calis(en_yeni="0.94.0")
        kos(c, ayar={**AYAR, "otomatik_guncelleme": False})
        self.assertEqual(c.cagrilar, [])

    def test_ag_hatasi_sessiz_gecer_ve_erken_tekrar_dener(self):
        c = Calis(kontrol_rc=1)
        d = kos(c)
        self.assertEqual(d["kuyruk"], [])
        self.assertFalse(c.uygulandi())
        c2 = Calis(en_yeni="0.94.0")
        kos(c2, d, saat=SAAT + 3700)  # hata sonrası bir saat içinde değil, ~1 saatte yeniden
        self.assertTrue(c2.uygulandi())

    def test_kontrol_yapilmadiysa_kapali_sayilir(self):
        c = Calis(en_yeni="0.94.0", yapildi=False)
        kos(c)
        self.assertFalse(c.uygulandi())

    def test_uydu_cihaz_sessiz_atlanir(self):
        class Uydu(Calis):
            def __call__(self, a, cwd=None, sure=0):
                if a[2] == "uygula":
                    self.cagrilar.append(a)
                    return 1, json.dumps({"tamam": False, "adimlar": [{"adim": "rol", "kod": 1, "cikti": "uydu"}]}), ""
                return super().__call__(a, cwd, sure)
        c = Uydu(en_yeni="0.94.0")
        d = kos(c)
        self.assertEqual(d["kuyruk"], [])


class Tekrar(unittest.TestCase):
    def test_basarida_surum_izleyici_ayni_degisikligi_tekrar_haber_vermez(self):
        c = Calis(en_yeni="0.94.0")
        d = {"kuyruk": [], "surumler": {"motor": {"surum": "0.93.1", "kimlik": "aaaa1111"}}}
        otoguncelle.calistir(d, AYAR, c, lambda: "0.93.1", SAAT, lambda: {"surum": "0.94.0", "kimlik": "bbbb2222"})
        self.assertEqual(d["surumler"]["motor"], {"surum": "0.94.0", "kimlik": "bbbb2222"})


class Basarisizlik(unittest.TestCase):
    def test_basarisiz_uygulama_bir_kez_bildirilir_ve_ayni_surum_tekrarlanmaz(self):
        c = Calis(en_yeni="0.94.0", uygula_rc=1, uygula_tamam=False)
        d = kos(c)
        self.assertEqual(len(d["kuyruk"]), 1)
        self.assertIn("BAŞARISIZ", d["kuyruk"][0])
        c2 = Calis(en_yeni="0.94.0")
        kos(c2, d, saat=SAAT + 7 * 3600)
        self.assertFalse(c2.uygulandi())
        self.assertEqual(len(d["kuyruk"]), 1)

    def test_daha_yeni_surum_cikinca_yeniden_denenir(self):
        c = Calis(en_yeni="0.94.0", uygula_rc=1, uygula_tamam=False)
        d = kos(c)
        c2 = Calis(en_yeni="0.94.1")
        kos(c2, d, saat=SAAT + 7 * 3600)
        self.assertTrue(c2.uygulandi())

    def test_bozuk_cikti_kuyruga_ham_metin_sizdirmaz(self):
        def calis(a, cwd=None, sure=0):
            return (0, json.dumps({"yapildi": True, "en_yeni": "0.94.0"}), "") if a[2] == "kontrol" else (1, "çöp", "")
        d = {"kuyruk": []}
        otoguncelle.calistir(d, AYAR, calis, lambda: "0.93.1", SAAT)
        self.assertEqual(len(d["kuyruk"]), 1)
        self.assertNotIn("çöp", d["kuyruk"][0])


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
