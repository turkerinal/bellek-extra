"""Saldırı yetkileri: web dışı servisler, parola-dene ve cihaz-komut yetkileri, servis_hedefi kapısı."""

import unittest
from unittest import mock

from yardim import Temel

from guvenlik import cihaz, izin, kapsam, yetki

MAC = "aa:11:22:33:44:55"


class WebDisiServis(Temel):
    def test_modem_ssh_ftp_telnet_kabul(self):
        for s in ("modem", "iot", "telefon", "diger"):
            with self.subTest(s=s):
                k = cihaz.hazirla("x", s, MAC, ["ssh://cihaz:22/", "ftp://cihaz/", "telnet://cihaz/",
                                                "smb://cihaz/", "rtsp://cihaz:554/", "vnc://cihaz/", "rdp://cihaz/"])
                self.assertIn("ssh://cihaz:22/", k["servisler"])
                self.assertIn("ftp://cihaz:21/", k["servisler"])
                self.assertIn("vnc://cihaz:5900/", k["servisler"])
                self.assertIn("rdp://cihaz:3389/", k["servisler"])

    def test_web_servisi_hala_kapali(self):
        for s in ("modem", "iot", "telefon", "diger"):
            with self.subTest(s=s):
                with self.assertRaises(cihaz.CihazHata):
                    cihaz.hazirla("x", s, MAC, ["http://cihaz/"])
                with self.assertRaises(cihaz.CihazHata):
                    cihaz.hazirla("x", s, MAC, ["ssh://cihaz:22/", "https://cihaz/"])

    def test_servis_bicimi(self):
        self.assertEqual(cihaz.hazirla("x", "modem", MAC, ["SSH://cihaz/"])["servisler"], ["ssh://cihaz:22/"])
        for u in ("ssh://cihaz/yol", "ssh://a@cihaz/", "ssh://cihaz/?x=1", "ssh://cihaz:0/", "ssh://cihaz:70000/",
                  "gopher://cihaz/", "ssh://8.8.8.8/", "ftp://cihaz/#x", "ssh://cihaz/a\n"):
            with self.subTest(u=u), self.assertRaises(cihaz.CihazHata):
                cihaz.hazirla("x", "modem", MAC, [u])

    def test_alan_ve_yerel_servis(self):
        k = cihaz.hazirla("s", "sunucu", "ornek.com", ["ssh://ornek.com:2222/"])
        self.assertEqual(k["servisler"], ["ssh://ornek.com:2222/"])
        with self.assertRaises(cihaz.CihazHata):
            cihaz.hazirla("s", "sunucu", "ornek.com", ["ssh://baska.com/"])
        k = cihaz.hazirla("b", "bilgisayar", "yerel", ["ssh://127.0.0.1/"])
        self.assertEqual(k["servisler"], ["ssh://127.0.0.1:22/"])
        with self.assertRaises(cihaz.CihazHata):
            cihaz.hazirla("b", "bilgisayar", "yerel", ["ssh://192.168.1.5/"])


class SaldiriYetkileri(Temel):
    def _cihaz(self, sinif="modem", servisler=("ssh://cihaz:22/",)):
        return cihaz.ekle(cihaz.hazirla("Modem", sinif, MAC, list(servisler)))

    def test_parola_dene_modemde_ve_sureli(self):
        k = self._cihaz("modem", ["rtsp://cihaz:554/", "ssh://cihaz:22/"])
        y = yetki.hazirla(k, "ssh://cihaz:22/", "parola-dene")
        self.assertEqual(y["sure_dk"], 60)
        with self.assertRaises(yetki.YetkiHata):
            yetki.hazirla(k, "ssh://cihaz:22/", "parola-dene", 241)
        with self.assertRaises(yetki.YetkiHata):
            yetki.hazirla(k, "ssh://cihaz:22/", "parola-dene", None) if False else yetki.hazirla(
                k, "ssh://cihaz:22/", "parola-dene", 0)
        v = yetki.ver(y)
        self.assertTrue(yetki.var_mi(k["id"], "ssh://cihaz:22/", "parola-dene"))
        self.assertIsNotNone(v["bitis"])
        # süreli tür süresiz kabul edilmez
        self.assertEqual(yetki._sure_denetle("parola-dene", None), 60)

    def test_parola_dene_eski_web_tipleri_kapali_kalir(self):
        k = self._cihaz("modem", ["rtsp://cihaz:554/"])
        for t in ("web-tarama", "web-enjeksiyon", "riskli"):
            with self.assertRaises(yetki.YetkiHata):
                yetki.hazirla(k, "rtsp://cihaz:554/", t)

    def test_cihaz_komut_yalniz_ssh_telnet(self):
        k = self._cihaz("modem", ["ssh://cihaz:22/", "ftp://cihaz:21/", "telnet://cihaz:23/"])
        yetki.hazirla(k, "ssh://cihaz:22/", "cihaz-komut")
        yetki.hazirla(k, "telnet://cihaz:23/", "cihaz-komut")
        with self.assertRaises(yetki.YetkiHata):
            yetki.hazirla(k, "ftp://cihaz:21/", "cihaz-komut")

    def test_parola_dene_rtsp_vnc_smali_reddeder(self):
        k = self._cihaz("modem", ["vnc://cihaz:5900/", "rtsp://cihaz:554/"])
        with self.assertRaises(yetki.YetkiHata):
            yetki.hazirla(k, "vnc://cihaz:5900/", "parola-dene")
        yetki.hazirla(k, "rtsp://cihaz:554/", "parola-dene")

    def test_onay_metni_acikar(self):
        k = self._cihaz("modem", ["ssh://cihaz:22/"])
        baslik, metin = yetki.onay_metni(k, yetki.hazirla(k, "ssh://cihaz:22/", "cihaz-komut"))
        self.assertIn("cihaz-komut", metin)
        self.assertIn("bozabilir", metin)
        self.assertLessEqual(len(metin), 600)

    def test_sure_dolunca_gecersiz(self):
        from datetime import datetime, timedelta, timezone
        k = self._cihaz("modem", ["ssh://cihaz:22/"])
        yetki.ver(yetki.hazirla(k, "ssh://cihaz:22/", "parola-dene", 5))
        gecmis = datetime.now(timezone.utc) - timedelta(minutes=10)
        kayitlar = yetki.oku()
        kayitlar[0]["bitis"] = (gecmis + timedelta(minutes=5)).isoformat()
        kayitlar[0]["verildi"] = gecmis.isoformat()
        yetki._yaz(kayitlar)
        self.assertFalse(yetki.var_mi(k["id"], "ssh://cihaz:22/", "parola-dene"))

    def test_servis_hedefi_yetki_kapisi(self):
        k = self._cihaz("modem", ["ssh://cihaz:22/"])
        with mock.patch.object(cihaz, "guncel_ip", return_value=["192.168.1.5"]):
            with self.assertRaises(kapsam.KapsamHata):
                izin.servis_hedefi("ssh://cihaz:22/", "cihaz-komut")
            yetki.ver(yetki.hazirla(k, "ssh://cihaz:22/", "cihaz-komut"))
            izin._onbellek.update(zaman=float("inf"), tablo={"192.168.1.5": MAC}, gecit=frozenset())
            kayit, norm, host, port = izin.servis_hedefi("ssh://cihaz:22/", "cihaz-komut")
            self.assertEqual((kayit["id"], norm, host, port), (k["id"], "ssh://cihaz:22/", "192.168.1.5", 22))
        with self.assertRaises(kapsam.KapsamHata):
            izin.servis_hedefi("ssh://baska:22/", "cihaz-komut")

    def test_servis_hedefi_yerel_ve_alan(self):
        k = cihaz.ekle(cihaz.hazirla("b", "bilgisayar", "yerel", ["ssh://127.0.0.1:2222/"]))
        yetki.ver(yetki.hazirla(k, "ssh://127.0.0.1:2222/", "cihaz-komut"))
        kayit, norm, host, port = izin.servis_hedefi("ssh://127.0.0.1:2222/", "cihaz-komut")
        self.assertEqual((host, port), ("127.0.0.1", 2222))
        kayit, norm, host, port = izin.servis_hedefi("ssh://localhost:2222/", "cihaz-komut")
        self.assertEqual((host, port), ("127.0.0.1", 2222))


if __name__ == "__main__":
    unittest.main()
