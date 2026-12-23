"""Yetki: sınıf/servis/süre reddi, belirlenimci onay metni, fail-closed okuma, yenileme, geri alma."""

import json
import multiprocessing
import os
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

from yardim import Temel

from guvenlik import yetki

SERVIS = "https://sunucu.lan:8443/"
SERVIS2 = "http://sunucu.lan:8080/"
T0 = datetime(2030, 1, 2, 12, 0, 0, tzinfo=timezone.utc)
CID = "C-0a1b2c3d"


def cihaz(**degisen):
    return {"id": CID, "ad": "Ev sunucusu", "sinif": "sunucu",
            "kimlik": {"tur": "mac", "deger": "aa:bb:cc:dd:ee:ff"}, "servisler": [SERVIS, SERVIS2],
            "not": "", "eklendi": "2030-01-01T00:00:00", **degisen}


def _paralel_ver(i):
    servis = f"http://sunucu.lan:{9000 + i}/"
    yetki.ver(yetki.hazirla(cihaz(servisler=[servis]), servis, "web-tarama"))


class YetkiTemel(Temel):
    def setUp(self):
        super().setUp()
        self.dosya = self.ev / "ayar" / "yetkiler.json"
        yama = mock.patch.object(yetki, "_simdi", return_value=T0)
        self.saat = yama.start()
        self.addCleanup(yama.stop)

    def ver(self, servis=SERVIS, tur="web-tarama", sure_dk=None, **c):
        return yetki.ver(yetki.hazirla(cihaz(**c), servis, tur, sure_dk))

    def dosyaya(self, *kayitlar):
        self.dosya.parent.mkdir(parents=True, exist_ok=True)
        self.dosya.write_text(json.dumps({"surum": 1, "yetkiler": list(kayitlar)}), encoding="utf-8")


class Hazirla(YetkiTemel):
    def test_yazmaz(self):
        y = yetki.hazirla(cihaz(), SERVIS, "web-tarama")
        self.assertEqual((y["cihaz"], y["servis"], y["tur"]), (CID, SERVIS, "web-tarama"))
        self.assertFalse(self.dosya.exists())

    def test_yalniz_bilgisayar_ve_sunucu(self):
        yetki.hazirla(cihaz(sinif="bilgisayar"), SERVIS, "web-tarama")
        for sinif in ("modem", "iot", "telefon", "diger", "Sunucu", "", None):
            with self.subTest(sinif=sinif), self.assertRaises(yetki.YetkiHata):
                yetki.hazirla(cihaz(sinif=sinif), SERVIS, "web-tarama")

    def test_servis_birebir(self):
        for servis in (SERVIS.rstrip("/"), SERVIS + "yonetim", SERVIS.upper(), "", None):
            with self.subTest(servis=servis), self.assertRaises(yetki.YetkiHata):
                yetki.hazirla(cihaz(), servis, "web-tarama")

    def test_servisler_metinse_alt_dizi_eslesmez(self):
        with self.assertRaises(yetki.YetkiHata):
            yetki.hazirla(cihaz(servisler=SERVIS), SERVIS, "web-tarama")

    def test_bilinmeyen_tur(self):
        for tur in ("aktif", "", None, ["riskli"]):
            with self.subTest(tur=tur), self.assertRaises(yetki.YetkiHata):
                yetki.hazirla(cihaz(), SERVIS, tur)

    def test_bozuk_cihaz_kaydi(self):
        for kayit in (None, {}, cihaz(id=None), cihaz(ad="Sunucu\nTest türü: zararsız"), cihaz(ad="a\u202eb")):
            with self.subTest(kayit=kayit), self.assertRaises(yetki.YetkiHata):
                yetki.hazirla(kayit, SERVIS, "web-tarama")

    def test_sure_sinirlari(self):
        gun90 = 90 * 24 * 60
        for tur, sure in (("riskli", 5), ("riskli", 240), ("web-tarama", 5), ("web-enjeksiyon", gun90)):
            with self.subTest(tur=tur, sure=sure):
                self.assertEqual(yetki.hazirla(cihaz(), SERVIS, tur, sure)["sure_dk"], sure)
        for tur, sure in (("riskli", 4), ("riskli", 241), ("riskli", 0), ("riskli", True), ("riskli", 60.0),
                          ("riskli", "60"), ("web-tarama", 4), ("web-tarama", gun90 + 1)):
            with self.subTest(tur=tur, sure=sure), self.assertRaises(yetki.YetkiHata):
                yetki.hazirla(cihaz(), SERVIS, tur, sure)

    def test_varsayilan_sure(self):
        self.assertEqual(yetki.hazirla(cihaz(), SERVIS, "riskli")["sure_dk"], 60)
        self.assertIsNone(yetki.hazirla(cihaz(), SERVIS, "web-enjeksiyon")["sure_dk"])


class OnayMetni(YetkiTemel):
    def test_belirlenimci(self):
        ilk = yetki.onay_metni(cihaz(), yetki.hazirla(cihaz(), SERVIS, "riskli"))
        self.saat.return_value = T0 + timedelta(days=3)
        self.assertEqual(ilk, yetki.onay_metni(cihaz(), yetki.hazirla(cihaz(), SERVIS, "riskli")))

    def test_icerik(self):
        for tur, sure, beklenen in (("riskli", None, "60 dakika"), ("web-tarama", None, "süresiz"),
                                    ("web-enjeksiyon", 2880, "2 gün")):
            with self.subTest(tur=tur):
                baslik, metin = yetki.onay_metni(cihaz(), yetki.hazirla(cihaz(), SERVIS, tur, sure))
                self.assertIn("Ev sunucusu", baslik)
                for parca in ("Ev sunucusu", SERVIS, tur, yetki.TURLER[tur], beklenen, "yanıt vermeyebilir",
                              "erişemeyebilirsiniz", f"guvenlik yetki geri-al {CID}"):
                    self.assertIn(parca, metin)

    def test_baska_cihazin_yetkisi(self):
        y = yetki.hazirla(cihaz(), SERVIS, "web-tarama")
        with self.assertRaises(yetki.YetkiHata):
            yetki.onay_metni(cihaz(id="C-ffffffff", ad="Başka"), y)


class Ver(YetkiTemel):
    def test_sure_onaydan_sonra_baslar(self):
        y = yetki.hazirla(cihaz(), SERVIS, "riskli", 30)
        self.saat.return_value = T0 + timedelta(hours=5)
        k = yetki.ver(y)
        self.assertEqual(k, {"cihaz": CID, "servis": SERVIS, "tur": "riskli",
                             "verildi": "2030-01-02T17:00:00+00:00", "bitis": "2030-01-02T17:30:00+00:00"})
        self.assertEqual(yetki.oku(), [k])

    def test_izinler_ve_artik_dosya(self):
        self.ver()
        self.assertEqual(self.dosya.stat().st_mode & 0o777, 0o600)
        self.assertEqual({p.name for p in self.dosya.parent.iterdir()}, {"yetkiler.json", "yetkiler.kilit"})

    def test_yeniler_cogaltmaz(self):
        self.ver(tur="riskli", sure_dk=10)
        self.ver(servis=SERVIS2, tur="riskli")
        self.saat.return_value = T0 + timedelta(minutes=9)
        self.ver(tur="riskli", sure_dk=10)
        self.assertEqual(len(yetki.oku()), 2)
        self.assertTrue(yetki.var_mi(CID, SERVIS, "riskli", T0 + timedelta(minutes=18)))

    def test_hazirlanmamis_ya_da_bozuk(self):
        y = yetki.hazirla(cihaz(), SERVIS, "riskli")
        bozuklar = [None, {}, dict(y)]
        for alan, deger in (("sure_dk", None), ("sure_dk", 999), ("tur", "hepsi"), ("servis", ""),
                            ("bitis", "2099-01-01T00:00:00+00:00"), ("fazla", 1)):
            b = yetki.hazirla(cihaz(), SERVIS, "riskli")
            b[alan] = deger
            bozuklar.append(b)
        for b in bozuklar:
            with self.subTest(b=b), self.assertRaises(yetki.YetkiHata):
                yetki.ver(b)
        self.assertFalse(self.dosya.exists())

    def test_bozuk_dosyanin_ustune_yazmaz(self):
        self.dosya.parent.mkdir(parents=True)
        self.dosya.write_text("{bozuk", encoding="utf-8")
        with self.assertRaises(yetki.YetkiHata):
            self.ver()
        self.assertEqual(self.dosya.read_text(encoding="utf-8"), "{bozuk")

    def test_kilitsiz_ortam(self):
        with mock.patch.object(yetki, "fcntl", None):
            self.ver()
        self.assertTrue(yetki.var_mi(CID, SERVIS, "web-tarama"))

    @unittest.skipIf(yetki.fcntl is None, "fcntl yok")
    def test_es_zamanli_yazim_kayip_vermez(self):
        with multiprocessing.get_context("fork").Pool(8) as havuz:
            havuz.map(_paralel_ver, range(40), chunksize=1)
        self.assertEqual(len(yetki.oku()), 40)

    @unittest.skipIf(os.geteuid() == 0, "root izinlere takılmaz")
    def test_yazilamayan_yer(self):
        engel = self.ev / "ayar"
        engel.write_text("dizin değil", encoding="utf-8")
        with self.assertRaises(yetki.YetkiHata):
            self.ver()


class VarMi(YetkiTemel):
    def kayit(self, **degisen):
        return {"cihaz": CID, "servis": SERVIS, "tur": "web-tarama", "verildi": T0.isoformat(), "bitis": None,
                **degisen}

    def test_birebir_uclu(self):
        self.ver()
        self.assertTrue(yetki.var_mi(CID, SERVIS, "web-tarama"))
        for uclu in (("C-ffffffff", SERVIS, "web-tarama"), (CID, SERVIS2, "web-tarama"),
                     (CID, SERVIS + "x", "web-tarama"), (CID, SERVIS, "web-enjeksiyon"), (CID, SERVIS, "riskli")):
            with self.subTest(uclu=uclu):
                self.assertFalse(yetki.var_mi(*uclu))

    def test_suresiz_yillarca_gecerli(self):
        self.ver()
        self.assertTrue(yetki.var_mi(CID, SERVIS, "web-tarama", T0 + timedelta(days=3650)))

    def test_sure_dolumu(self):
        self.ver(tur="riskli", sure_dk=60)
        bitis = T0 + timedelta(minutes=60)
        self.assertTrue(yetki.var_mi(CID, SERVIS, "riskli", bitis - timedelta(seconds=1)))
        self.assertFalse(yetki.var_mi(CID, SERVIS, "riskli", bitis))

    def test_supheli_kayit_yok_sayilir(self):
        an = T0 + timedelta(minutes=1)
        eksik_bitis = self.kayit()
        del eksik_bitis["bitis"]
        eksik_verildi = self.kayit()
        del eksik_verildi["verildi"]
        durumlar = {
            "bitis eksik": eksik_bitis,
            "verildi eksik": eksik_verildi,
            "bitis okunamıyor": self.kayit(bitis="yarın"),
            "bitis boş": self.kayit(bitis=""),
            "bitis sayı": self.kayit(bitis=9999999999),
            "bitis dilimsiz": self.kayit(bitis="2099-01-01T00:00:00"),
            "bitis UTC değil": self.kayit(bitis="2099-01-01T00:00:00+03:00"),
            "verildi okunamıyor": self.kayit(verildi="dün"),
            "verildi gelecekte": self.kayit(verildi=(an + timedelta(seconds=1)).isoformat()),
            "riskli süresiz": self.kayit(tur="riskli"),
            "riskli uzatılmış": self.kayit(tur="riskli", bitis=(T0 + timedelta(minutes=240, seconds=1)).isoformat()),
            "bilinmeyen tür": self.kayit(tur="hepsi"),
        }
        for ad, k in durumlar.items():
            with self.subTest(ad):
                self.dosyaya(k)
                self.assertFalse(yetki.var_mi(CID, SERVIS, k["tur"], an))

    def test_riskli_tam_sinir_gecerli(self):
        self.dosyaya(self.kayit(tur="riskli", bitis=(T0 + timedelta(minutes=240)).isoformat()))
        self.assertTrue(yetki.var_mi(CID, SERVIS, "riskli", T0))


class Oku(YetkiTemel):
    def test_dosya_yok(self):
        self.assertEqual(yetki.oku(), [])
        self.assertFalse(yetki.var_mi(CID, SERVIS, "web-tarama"))

    def test_bozuk_dosya_hata(self):
        self.dosya.parent.mkdir(parents=True)
        for ham in (b"", b"{", b"\xff\xfe", b"[]", b"null", b"{}", b'{"surum": 2, "yetkiler": []}',
                    b'{"surum": 1, "yetkiler": {}}', b'{"surum": 1, "yetkiler": ["x"]}',
                    b'{"surum": 1, "yetkiler": [{"cihaz": "C-1", "servis": "http://a/"}]}'):
            with self.subTest(ham=ham):
                self.dosya.write_bytes(ham)
                for islem in (yetki.oku, lambda: yetki.var_mi(CID, SERVIS, "web-tarama"),
                              lambda: yetki.geri_al(CID)):
                    with self.assertRaises(yetki.YetkiHata):
                        islem()


class GeriAl(YetkiTemel):
    def setUp(self):
        super().setUp()
        self.ver()
        self.ver(tur="web-enjeksiyon")
        self.ver(servis=SERVIS2)
        self.ver(id="C-ffffffff")

    def test_butun_cihaz(self):
        self.assertEqual(yetki.geri_al(CID), 3)
        self.assertEqual([k["cihaz"] for k in yetki.oku()], ["C-ffffffff"])
        self.assertFalse(yetki.var_mi(CID, SERVIS, "web-tarama"))
        self.assertEqual(yetki.geri_al(CID), 0)

    def test_servis_ve_tur_suzgeci(self):
        self.assertEqual(yetki.geri_al(CID, SERVIS, "web-tarama"), 1)
        self.assertTrue(yetki.var_mi(CID, SERVIS, "web-enjeksiyon"))
        self.assertEqual(yetki.geri_al(CID, tur="web-tarama"), 1)
        self.assertEqual(yetki.geri_al(CID, servis=SERVIS), 1)
        self.assertEqual(len(yetki.oku()), 1)

    def test_bos_suzgec_hepsini_silmez(self):
        self.assertEqual(yetki.geri_al(CID, servis=""), 0)
        self.assertEqual(len(yetki.oku()), 4)


if __name__ == "__main__":
    unittest.main()
