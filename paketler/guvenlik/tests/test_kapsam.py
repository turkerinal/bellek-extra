"""Kapsam bekçisi: özel/genel ayrımı, CIDR, seviye, onay, eşleşme."""

import unittest

from yardim import Temel

from guvenlik import kapsam


class HedefCoz(Temel):
    def test_dizin(self):
        c = kapsam.hedef_coz(str(self.ev))
        self.assertEqual(c["tur"], "dizin")
        self.assertTrue(kapsam.ozel_mi(c))

    def test_url_port_varsayilan(self):
        c = kapsam.hedef_coz("https://ornek.local/yol")
        self.assertEqual((c["tur"], c["port"], c["host"]), ("url", 443, "ornek.local"))
        self.assertEqual(c["deger"], "https://ornek.local:443/yol")

    def test_url_acik_port(self):
        self.assertEqual(kapsam.hedef_coz("http://127.0.0.1:8080/x")["port"], 8080)

    def test_gecersiz_sema(self):
        with self.assertRaises(kapsam.KapsamHata):
            kapsam.hedef_coz("ftp://ornek.local")

    def test_ipv6_koseli(self):
        c = kapsam.hedef_coz("http://[::1]:9000/")
        self.assertEqual(c["port"], 9000)
        self.assertTrue(c["deger"].startswith("http://[::1]:9000"))

    def test_cidr(self):
        self.assertEqual(kapsam.hedef_coz("192.168.1.5/24")["deger"], "192.168.1.0/24")

    def test_gecersiz_cidr(self):
        with self.assertRaises(kapsam.KapsamHata):
            kapsam.hedef_coz("192.168.1.0/33")

    def test_bos(self):
        with self.assertRaises(kapsam.KapsamHata):
            kapsam.hedef_coz("  ")

    def test_gecersiz_ad(self):
        with self.assertRaises(kapsam.KapsamHata):
            kapsam.hedef_coz("kötü ad!")


class OzelAg(Temel):
    def test_ozel_aglar(self):
        for h in ("10.1.2.3", "172.16.0.1", "172.31.255.254", "192.168.0.10", "127.0.0.1", "169.254.1.1",
                  "fd00::1", "fe80::1"):
            with self.subTest(h=h):
                self.assertTrue(kapsam.ozel_mi(kapsam.hedef_coz(h)))

    def test_genel_ip(self):
        self.assertFalse(kapsam.ozel_mi(kapsam.hedef_coz("8.8.8.8")))
        self.assertFalse(kapsam.ozel_mi(kapsam.hedef_coz("172.32.0.1")))

    def test_yerel_adlar(self):
        for h in ("nas.local", "modem.lan", "router.home.arpa", "yazici.internal", "localhost", "makine"):
            with self.subTest(h=h):
                self.assertTrue(kapsam.ozel_mi(kapsam.hedef_coz(h)))

    def test_genel_alan_adi(self):
        self.assertFalse(kapsam.ozel_mi(kapsam.hedef_coz("ornek.com.tr")))

    def test_ozel_olmayan_cidr(self):
        self.assertFalse(kapsam.ozel_mi(kapsam.hedef_coz("8.8.0.0/16")))


class Ekle(Temel):
    def test_ozel_ag_kaydi(self):
        k = kapsam.ekle("192.168.1.0/24")
        self.assertEqual(k["seviye"], "kesif")
        self.assertTrue(k["ozel"])

    def test_genel_hedef_beyan_ister(self):
        with self.assertRaises(kapsam.KapsamHata) as e:
            kapsam.ekle("8.8.8.8")
        self.assertIn("--genel", str(e.exception))
        k = kapsam.ekle("8.8.8.8", "pasif", genel=True)
        self.assertTrue(k["genel_beyan"])

    def test_dizin_varsayilan_pasif(self):
        self.assertEqual(kapsam.ekle(str(self.ev))["seviye"], "pasif")

    def test_genis_cidr_reddi(self):
        with self.assertRaises(kapsam.KapsamHata):
            kapsam.ekle("10.0.0.0/8")

    def test_aynı_hedef_guncellenir(self):
        kapsam.ekle("192.168.1.0/24", "pasif")
        kapsam.ekle("192.168.1.0/24", "kesif")
        kayitlar = kapsam.oku()["hedefler"]
        self.assertEqual(len(kayitlar), 1)
        self.assertEqual(kayitlar[0]["seviye"], "kesif")

    def test_aktif_onay_ister(self):
        with self.assertRaises(kapsam.KapsamHata):
            kapsam.ekle("192.168.1.10", "aktif")
        self.assertEqual(kapsam.ekle("192.168.1.10", "aktif", onay=True)["seviye"], "aktif")

    def test_loopback_aktif_onaysiz(self):
        self.assertEqual(kapsam.ekle("http://127.0.0.1:8080/", "aktif")["seviye"], "aktif")

    def test_sil(self):
        kapsam.ekle("192.168.1.0/24")
        self.assertTrue(kapsam.sil("192.168.1.0/24"))
        self.assertFalse(kapsam.sil("192.168.1.0/24"))


class Dogrula(Temel):
    def test_kapsam_disi(self):
        with self.assertRaises(kapsam.KapsamHata) as e:
            kapsam.dogrula("http://127.0.0.1:8080/", "pasif")
        self.assertIn("kapsam dışı", str(e.exception))

    def test_cidr_icinde_ip(self):
        kapsam.ekle("192.168.1.0/24", "kesif")
        kapsam.dogrula("192.168.1.42", "kesif")

    def test_cidr_disi_ip(self):
        kapsam.ekle("192.168.1.0/24", "kesif")
        with self.assertRaises(kapsam.KapsamHata):
            kapsam.dogrula("192.168.2.42", "kesif")

    def test_seviye_asimi(self):
        kapsam.ekle("192.168.1.0/24", "kesif")
        with self.assertRaises(kapsam.KapsamHata) as e:
            kapsam.dogrula("192.168.1.42", "aktif", onay=True)
        self.assertIn("izinli üst seviye", str(e.exception))

    def test_aktif_onaysiz(self):
        kapsam.ekle("192.168.1.10", "aktif", onay=True)
        with self.assertRaises(kapsam.KapsamHata) as e:
            kapsam.dogrula("192.168.1.10", "aktif")
        self.assertIn("--onay", str(e.exception))
        kapsam.dogrula("192.168.1.10", "aktif", onay=True)

    def test_alan_adi_ip_ile_eslesmez(self):
        """Ad çözümlemesi yapılmaz: IP kaydı alan adını kapsamaz."""
        kapsam.ekle("192.168.1.10", "kesif")
        with self.assertRaises(kapsam.KapsamHata):
            kapsam.dogrula("http://nas.local/", "kesif")

    def test_url_yol_oneki(self):
        kapsam.ekle("http://192.168.1.10:8080/uygulama", "kesif")
        kapsam.dogrula("http://192.168.1.10:8080/uygulama/sayfa", "kesif")
        with self.assertRaises(kapsam.KapsamHata):
            kapsam.dogrula("http://192.168.1.10:8080/baska", "kesif")

    def test_dizin_alti(self):
        kapsam.ekle(str(self.ev))
        alt = self.ev / "alt"
        alt.mkdir()
        kapsam.dogrula(str(alt), "pasif")
        with self.assertRaises(kapsam.KapsamHata):
            kapsam.dogrula("/tmp", "pasif")

    def test_host_kaydi_url_kapsar(self):
        kapsam.ekle("192.168.1.10", "kesif")
        kapsam.dogrula("http://192.168.1.10:9000/x", "kesif")

    def test_bilinmeyen_seviye(self):
        with self.assertRaises(kapsam.KapsamHata):
            kapsam.seviye_sira("derin")

    def test_kapsamda_mi(self):
        kapsam.ekle("192.168.1.0/24", "kesif")
        self.assertTrue(kapsam.kapsamda_mi("192.168.1.7", "kesif"))
        self.assertFalse(kapsam.kapsamda_mi("192.168.1.7", "aktif"))
        self.assertFalse(kapsam.kapsamda_mi("8.8.8.8", "pasif"))


class Kalici(Temel):
    def test_dosya_izni_0600(self):
        kapsam.ekle("192.168.1.0/24")
        self.assertEqual(kapsam.ayar.kapsam_dosyasi().stat().st_mode & 0o777, 0o600)

    def test_bozuk_dosya_bos_doner(self):
        kapsam.ayar.kapsam_dosyasi().parent.mkdir(parents=True, exist_ok=True)
        kapsam.ayar.kapsam_dosyasi().write_text("{bozuk", encoding="utf-8")
        self.assertEqual(kapsam.oku()["hedefler"], [])


if __name__ == "__main__":
    unittest.main()
