"""Kapsam bekçisi: özel/genel ayrımı, CIDR, seviye, onay, eşleşme."""

import unittest

from yardim import Temel

from guvenlik import izin, kapsam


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
        k = kapsam.ekle(kapsam.hazirla("192.168.1.0/24"))
        self.assertEqual(k["seviye"], "kesif")
        self.assertTrue(k["ozel"])

    def test_genel_hedef_beyan_ister(self):
        with self.assertRaises(kapsam.KapsamHata) as e:
            kapsam.ekle(kapsam.hazirla("8.8.8.8"))
        self.assertIn("--genel", str(e.exception))
        k = kapsam.ekle(kapsam.hazirla("8.8.8.8", "pasif", genel=True))
        self.assertTrue(k["genel_beyan"])

    def test_dizin_varsayilan_pasif(self):
        self.assertEqual(kapsam.ekle(kapsam.hazirla(str(self.ev)))["seviye"], "pasif")

    def test_genis_cidr_reddi(self):
        with self.assertRaises(kapsam.KapsamHata):
            kapsam.ekle(kapsam.hazirla("10.0.0.0/8"))

    def test_aynı_hedef_guncellenir(self):
        kapsam.ekle(kapsam.hazirla("192.168.1.0/24", "pasif"))
        kapsam.ekle(kapsam.hazirla("192.168.1.0/24", "kesif"))
        kayitlar = kapsam.oku()["hedefler"]
        self.assertEqual(len(kayitlar), 1)
        self.assertEqual(kayitlar[0]["seviye"], "kesif")

    def test_kapsam_aktif_izin_vermez(self):
        for h in ("192.168.1.10", "http://127.0.0.1:8080/"):
            with self.subTest(h=h), self.assertRaises(kapsam.KapsamHata) as e:
                kapsam.hazirla(h, "aktif")
            self.assertIn("yetki ver", str(e.exception))

    def test_onay_yalniz_klasor_ve_loopback_icin_gerekmez(self):
        for h, beklenen in ((str(self.ev), False), ("http://127.0.0.1:8080/", False), ("localhost", False),
                            ("192.168.1.10", True), ("192.168.1.0/24", True), ("nas.local", True)):
            with self.subTest(h=h):
                self.assertEqual(kapsam.onay_gerekir(kapsam.hazirla(h)), beklenen)

    def test_not_onay_metninde_sahte_satir_uretemez(self):
        with self.assertRaises(kapsam.KapsamHata):
            kapsam.hazirla("192.168.1.10", notu="x\nOnaylandı")

    def test_araclarin_baska_okuyacagi_adlar_reddedilir(self):
        for h in ("http://192.168.1.1,x.localhost/", "http://evil.com\\.localhost/", "http://192.168.1.1%2f.localhost/",
                  "http://[::1%25x,192.168.1.1]/", "134744072", "http://0x08080808/", "http://127.1/", "x\u2028.lan"):
            with self.subTest(h=h), self.assertRaises(kapsam.KapsamHata):
                kapsam.hazirla(h)

    def test_onay_metni_verilenden_dar_ya_da_uzun_gorunemez(self):
        for h in ("http://192.168.1.1/?sayfa=durum", "http://192.168.1.1/#x", "http://192.168.1.1/" + "a" * 300,
                  "http://192.168.1.1/%ff"):
            with self.subTest(h=h), self.assertRaises(kapsam.KapsamHata):
                kapsam.hazirla(h)
        for yol in ("a/%252e%252e/", "a%3Fb", "a%23b", "my%20app", "ş/x", "a%0Ab"):
            with self.subTest(yol=yol):
                k = kapsam.hazirla("http://192.168.1.1/" + yol)
                self.assertTrue(k["hedef"].isascii() and k["hedef"].isprintable())
                self.assertEqual(kapsam.hedef_coz(k["hedef"])["yol"], kapsam.hedef_coz("http://192.168.1.1/" + yol)["yol"])
                self.assertTrue(kapsam._eslesir(k, kapsam.hedef_coz("http://192.168.1.1/" + yol)))
                self.assertFalse(kapsam._eslesir(k, kapsam.hedef_coz("http://192.168.1.1/admin")))

    def test_klasor_adi_ag_hedefini_onaysiz_acmaz(self):
        import os
        (self.ev / "8.8.8.0" / "24").mkdir(parents=True)
        (self.ev / "evil.example").mkdir()
        eski = os.getcwd()
        self.addCleanup(os.chdir, eski)
        os.chdir(self.ev)
        kapsam.ekle(kapsam.hazirla(".", "kesif"))
        for h in ("8.8.8.0/24", "8.8.8.0", "evil.example"):
            with self.subTest(h=h), self.assertRaises(kapsam.KapsamHata):
                kapsam.dogrula(h, "kesif")
        for h in ("./evil.example", str(self.ev)):
            with self.subTest(h=h), self.assertRaises(kapsam.KapsamHata):
                izin.dogrula(h, "kesif")

    def test_bozuk_url_ve_port(self):
        for h in ("http://[::1", "http://127.0.0.1:0/"):
            with self.subTest(h=h), self.assertRaises(kapsam.KapsamHata):
                kapsam.hazirla(h)

    def test_sil(self):
        kapsam.ekle(kapsam.hazirla("192.168.1.0/24"))
        self.assertTrue(kapsam.sil("192.168.1.0/24"))
        self.assertFalse(kapsam.sil("192.168.1.0/24"))


class Dogrula(Temel):
    def test_kapsam_disi(self):
        with self.assertRaises(kapsam.KapsamHata) as e:
            kapsam.dogrula("http://127.0.0.1:8080/", "pasif")
        self.assertIn("kapsam dışı", str(e.exception))

    def test_cidr_icinde_ip(self):
        kapsam.ekle(kapsam.hazirla("192.168.1.0/24", "kesif"))
        kapsam.dogrula("192.168.1.42", "kesif")

    def test_cidr_disi_ip(self):
        kapsam.ekle(kapsam.hazirla("192.168.1.0/24", "kesif"))
        with self.assertRaises(kapsam.KapsamHata):
            kapsam.dogrula("192.168.2.42", "kesif")

    def test_seviye_asimi(self):
        kapsam.ekle(kapsam.hazirla("192.168.1.0/24", "kesif"))
        with self.assertRaises(kapsam.KapsamHata) as e:
            kapsam.dogrula("192.168.1.42", "aktif")
        self.assertIn("aktif test izni vermez", str(e.exception))

    def test_eski_surumun_aktif_kaydi_izin_sayilmaz(self):
        k = {**kapsam.hazirla("192.168.1.10", "kesif"), "seviye": "aktif"}
        kapsam.ekle(k)
        kapsam.dogrula("192.168.1.10", "kesif")
        with self.assertRaises(kapsam.KapsamHata):
            kapsam.dogrula("192.168.1.10", "aktif")

    def test_alan_adi_ip_ile_eslesmez(self):
        """Ad çözümlemesi yapılmaz: IP kaydı alan adını kapsamaz."""
        kapsam.ekle(kapsam.hazirla("192.168.1.10", "kesif"))
        with self.assertRaises(kapsam.KapsamHata):
            kapsam.dogrula("http://nas.local/", "kesif")

    def test_url_yol_oneki(self):
        kapsam.ekle(kapsam.hazirla("http://192.168.1.10:8080/uygulama", "kesif"))
        kapsam.dogrula("http://192.168.1.10:8080/uygulama/sayfa", "kesif")
        with self.assertRaises(kapsam.KapsamHata):
            kapsam.dogrula("http://192.168.1.10:8080/baska", "kesif")

    def test_dizin_alti(self):
        kapsam.ekle(kapsam.hazirla(str(self.ev)))
        alt = self.ev / "alt"
        alt.mkdir()
        kapsam.dogrula(str(alt), "pasif")
        with self.assertRaises(kapsam.KapsamHata):
            kapsam.dogrula("/tmp", "pasif")

    def test_host_kaydi_url_kapsar(self):
        kapsam.ekle(kapsam.hazirla("192.168.1.10", "kesif"))
        kapsam.dogrula("http://192.168.1.10:9000/x", "kesif")

    def test_bilinmeyen_seviye(self):
        with self.assertRaises(kapsam.KapsamHata):
            kapsam.seviye_sira("derin")

    def test_kapsamda_mi(self):
        kapsam.ekle(kapsam.hazirla("192.168.1.0/24", "kesif"))
        self.assertTrue(kapsam.kapsamda_mi("192.168.1.7", "kesif"))
        self.assertFalse(kapsam.kapsamda_mi("192.168.1.7", "aktif"))
        self.assertFalse(kapsam.kapsamda_mi("8.8.8.8", "pasif"))


class Kalici(Temel):
    def test_dosya_izni_0600(self):
        kapsam.ekle(kapsam.hazirla("192.168.1.0/24"))
        self.assertEqual(kapsam.ayar.kapsam_dosyasi().stat().st_mode & 0o777, 0o600)

    def test_bozuk_dosya_hatadir_ve_ezilmez(self):
        yol = kapsam.ayar.kapsam_dosyasi()
        yol.parent.mkdir(parents=True, exist_ok=True)
        for metin in ("{bozuk", '{"hedefler": ["x"]}', "[]"):
            yol.write_text(metin, encoding="utf-8")
            with self.subTest(metin=metin):
                with self.assertRaises(kapsam.KapsamHata):
                    kapsam.oku()
                with self.assertRaises(kapsam.KapsamHata):
                    kapsam.ekle(kapsam.hazirla("localhost"))
                self.assertEqual(yol.read_text(encoding="utf-8"), metin)


if __name__ == "__main__":
    unittest.main()
