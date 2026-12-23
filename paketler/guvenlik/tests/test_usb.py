"""guvenlik usb: USB ile bağlı kendi telefon/tabletinin salt-okunur duruş denetimi. Gerçek cihaz yok; yamalı."""

import unittest
from datetime import date
from unittest import mock

from yardim import Temel

from guvenlik import araclar, usb

GETPROP_ZAYIF = """\
[ro.build.version.release]: [11]
[ro.build.version.security_patch]: [2021-01-01]
[ro.crypto.state]: [unencrypted]
[service.adb.tcp.port]: [5555]
[ro.product.model]: [Pixel 3]
"""
GETPROP_SAGLAM = """\
[ro.build.version.release]: [15]
[ro.build.version.security_patch]: [{bugun}]
[ro.crypto.state]: [encrypted]
[ro.product.model]: [Pixel 9]
""".format(bugun=date.today().isoformat())


class Ayristirma(Temel):
    def test_getprop_ayristir(self):
        d = usb._getprop_ayristir(GETPROP_ZAYIF)
        self.assertEqual(d["ro.build.version.release"], "11")
        self.assertEqual(d["ro.crypto.state"], "unencrypted")

    def test_ini_ayristir(self):
        d = usb._ini_ayristir("ProductVersion: 17.1\nDeviceName: iPhone\n")
        self.assertEqual(d["ProductVersion"], "17.1")
        self.assertEqual(d["DeviceName"], "iPhone")

    def test_yama_eski(self):
        self.assertGreater(usb._yama_eski_mi("2020-01-01", date(2026, 1, 1)), 365)
        self.assertEqual(usb._yama_eski_mi("2026-01-01", date(2026, 1, 10)), 9)
        self.assertIsNone(usb._yama_eski_mi("bozuk"))

    def test_ana_surum(self):
        self.assertEqual(usb._ana_surum("15.3.1"), 15)
        self.assertIsNone(usb._ana_surum("bilinmeyen"))


class AndroidDurus(Temel):
    def test_zayif_cihaz_bulgulari(self):
        c = {"seri": "S1", "ad": "Pixel 3"}
        props = usb._getprop_ayristir(GETPROP_ZAYIF)
        props["_su_var"] = "1"
        kurallar = {b["kural"] for b in usb.android_bulgular(c, props)}
        self.assertIn("usb-android-eski-surum", kurallar)
        self.assertIn("usb-android-eski-yama", kurallar)
        self.assertIn("usb-android-sifrelenmemis", kurallar)
        self.assertIn("usb-android-adb-tcp", kurallar)      # kablosuz hata ayıklama açık
        self.assertIn("usb-android-rootlu", kurallar)

    def test_saglam_cihaz_temiz(self):
        c = {"seri": "S2", "ad": "Pixel 9"}
        props = usb._getprop_ayristir(GETPROP_SAGLAM)
        props["_su_var"] = "0"
        self.assertEqual(usb.android_bulgular(c, props), [])

    def test_bos_props_temiz_degil_bakilamadi(self):
        # Yetkili cihaz boş/eksik getprop döndürürse "0 bulgu = temiz" denmemeli: "bakılamadı" bilgisi.
        c = {"seri": "S3", "ad": "Pixel"}
        b = usb.android_bulgular(c, {"_su_var": "0"})
        self.assertEqual([x["kural"] for x in b], ["usb-android-durus-okunamadi"])
        self.assertEqual(b[0]["ciddiyet"], "bilgi")

    def test_salt_okunur_oneri_yok(self):
        # Kullanıcı isteği: yalnız açık raporlanır; düzeltme önerisi üretilmez.
        c = {"seri": "S1", "ad": "t"}
        props = usb._getprop_ayristir(GETPROP_ZAYIF)
        for b in usb.android_bulgular(c, props):
            self.assertEqual(b["oneri"], "", "duruş bulgusu düzeltme önerisi taşımamalı")


class IosDurus(Temel):
    def test_zayif(self):
        c = {"seri": "U1", "ad": "iPhone"}
        kurallar = {b["kural"] for b in usb.ios_bulgular(c, {"ProductVersion": "15.0", "PasswordProtected": "false"})}
        self.assertIn("usb-ios-eski-surum", kurallar)
        self.assertIn("usb-ios-parolasiz", kurallar)

    def test_saglam(self):
        c = {"seri": "U2", "ad": "iPhone"}
        self.assertEqual(usb.ios_bulgular(c, {"ProductVersion": "18.1", "PasswordProtected": "true"}), [])

    def test_bos_bilgi_temiz_degil_bakilamadi(self):
        c = {"seri": "U3", "ad": "iPhone"}
        b = usb.ios_bulgular(c, {})
        self.assertEqual([x["kural"] for x in b], ["usb-ios-durus-okunamadi"])
        self.assertEqual(b[0]["ciddiyet"], "bilgi")


class Denetle(Temel):
    def test_arac_yoksa_atlanir(self):
        # Test PATH'inde adb/ideviceinfo yok → denetim atlanır, hata değil.
        bilgi = usb.denetle(["usb"])
        self.assertEqual(bilgi["bulgu_sayisi"], 0)
        self.assertEqual(bilgi["hatalar"], [])

    def test_yetkisiz_cihaz_zorlanmaz(self):
        cihazlar = [{"tur": "android", "seri": "S1", "ad": "Pixel", "yetkili": False, "durum": "unauthorized"}]
        with mock.patch.object(usb.araclar, "bul", side_effect=lambda a: "/x/" + a if a == "adb" else None), \
             mock.patch.object(usb, "bagli_cihazlar", return_value=cihazlar), \
             mock.patch.object(usb, "_adb") as adb:
            bilgi = usb.denetle(["usb"])
        adb.assert_not_called()   # güven vermemiş cihaza hiçbir okuma/komut gönderilmez
        from guvenlik import kosu
        bulgular = kosu.bulgular_oku(kosu.kosu_bul(bilgi["ad"]))
        self.assertEqual([b["kural"] for b in bulgular], ["usb-yetkisiz"])
        self.assertEqual(bulgular[0]["ciddiyet"], "bilgi")

    def test_yetkili_android_duruş_denetlenir(self):
        cihazlar = [{"tur": "android", "seri": "S1", "ad": "Pixel 3", "yetkili": True, "durum": "device"}]

        def sahte_adb(seri, *arg):
            if arg[:2] == ("shell", "getprop") and len(arg) == 2:
                return GETPROP_ZAYIF
            if arg[:3] == ("shell", "which", "su"):
                return "/system/xbin/su\n"
            return ""
        with mock.patch.object(usb.araclar, "bul", side_effect=lambda a: "/x/" + a if a == "adb" else None), \
             mock.patch.object(usb, "bagli_cihazlar", return_value=cihazlar), \
             mock.patch.object(usb, "_adb", side_effect=sahte_adb):
            bilgi = usb.denetle(["usb"])
        from guvenlik import kosu
        kurallar = {b["kural"] for b in kosu.bulgular_oku(kosu.kosu_bul(bilgi["ad"]))}
        self.assertIn("usb-android-eski-surum", kurallar)
        self.assertIn("usb-android-rootlu", kurallar)


if __name__ == "__main__":
    unittest.main()
