"""Adres kuralları: alan adı, URL, genel uzantı, açık/yerel IP, site listesi ve site doğrulama (tarayıcısız)."""

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from surucu import adres, hatalar, vekil


class AdresKurallari(unittest.TestCase):
    def test_gecerli_adres_duzeltilir(self):
        for ham, duz in [("https://Ornek.COM", "https://ornek.com/"), ("http://ornek.com:80/a?b=1#c", "http://ornek.com/a?b=1#c"),
                         ("https://ornek.com.:443/x", "https://ornek.com/x"), ("https://ornek.com:8443", "https://ornek.com:8443/"),
                         ("https://çiçek.com/ş", "https://xn--iek-1lab.com/%C5%9F"), ("https://ornek.com?q=a", "https://ornek.com/?q=a"),
                         ("https://ＯＲＮＥＫ.com/", "https://ornek.com/")]:
            self.assertEqual(adres.url_ayir(ham)[3], duz, ham)

    def test_hileli_adres_reddedilir(self):
        for ham in ["", "ornek.com", "ftp://ornek.com/", "file:///etc/passwd", "javascript:alert(1)", "data:text/html,x",
                    "https://ornek.com@example.com/", "https://ornek.com:pw@example.com/", "https://ornek.com\\@example.com/",
                    "https:\\\\kotu.com", "https://kotu.com\\.ornek.com/", "https://ornek.com%2ekotu.com/", "https:///kotu.com",
                    "https://127.0.0.1/", "https://2130706433/", "https://0x7f.1/", "https://127.1/", "https://[::1]/",
                    "https://ornek.com:0/", "https://ornek.com:99999/", "https://ornek.com:80:80/", "https://ornek.com:8a/",
                    "https://localhost/", "https://yazici/", "https://nas.local/", "https://a.internal/", "https://or nek.com/",
                    "https://ornek.com/a\nb", "https://ornek.com/\u202egnp", "https://faß.de/", "https://a..com/", "https://-a.com/",
                    "https://ornek.com/" + "a" * 5000, "https://①②⑦.0.0.1/", "https://ornek。com@example.com"]:
            with self.subTest(ham[:60]), self.assertRaises(adres.AdresHatasi):
                adres.url_ayir(ham)

    def test_liste_tam_alan_ya_da_alt_alan(self):
        s = adres.SiteListesi(["ornek.com", "baska.org:8443"])
        for host, port, beklenen in [("ornek.com", 443, True), ("www.ornek.com", 80, True), ("ORNEK.com.", 443, True),
                                     ("kotuornek.com", 443, False), ("ornek.com.kotu.net", 443, False), ("ornek.com", 22, False),
                                     ("baska.org", 8443, True), ("baska.org", 443, False), ("xn--rnek-5qa.com", 443, False),
                                     ("127.0.0.1", 443, False), ("", 443, False)]:
            self.assertEqual(s.izinli(host, port), beklenen, host)

    def test_gecersiz_liste(self):
        for kotu in ([], None, [""], ["com"], ["*.ornek.com"], ["https://ornek.com"], ["10.0.0.1"], ["localhost"], ["a.com", "x y.com"]):
            with self.subTest(kotu), self.assertRaises(adres.AdresHatasi):
                adres.SiteListesi(kotu)

    def test_herkese_acik_uzanti_site_sayilmaz(self):
        for ad in ("com.tr", "gov.tr", "edu.tr", "bel.tr", "k12.tr", "co.uk", "ac.uk", "com.br", "co.jp", "github.io", "GitHub.io.",
                   "blogspot.com", "blogspot.com.tr", "pages.dev", "vercel.app", "s3.amazonaws.com", "com.tr:443"):
            with self.subTest(ad), self.assertRaises(adres.AdresHatasi):
                adres.SiteListesi([ad])
        for ad in ("sbb.gov.tr", "kamuilan.sbb.gov.tr", "biri.github.io", "bbc.co.uk", "web.de", "go.com", "t.co", "biri.blogspot.com"):
            self.assertEqual(adres.SiteListesi([ad]).adlar, [ad])

    def test_alt_kume(self):
        buyuk = adres.SiteListesi(["ornek.com"])
        self.assertTrue(adres.SiteListesi(["a.ornek.com"]).alt_kume(buyuk))
        self.assertFalse(adres.SiteListesi(["ornek.com", "kotu.com"]).alt_kume(buyuk))
        self.assertFalse(adres.SiteListesi(["ornek.com:8080"]).alt_kume(buyuk))

    def test_ozel_ip_reddedilir(self):
        for ip in ["127.0.0.1", "10.1.2.3", "172.16.0.1", "192.168.1.1", "169.254.169.254", "100.64.0.1", "0.0.0.0", "224.0.0.1",
                   "255.255.255.255", "198.18.0.1", "192.0.2.1", "::1", "::", "fe80::1", "fe80::1%eth0", "fc00::1", "ff02::1",
                   "::ffff:127.0.0.1", "::ffff:10.0.0.1", "2002:7f00:1::", "2002:c0a8:101::", "64:ff9b::7f00:1", "64:ff9b::a00:1",
                   "2001:db8::1", "2001:0:5ef5:79fb::1", "sacma"]:
            self.assertFalse(adres.ip_acik(ip), ip)
        for ip in ["93.184.216.34", "1.1.1.1", "2606:4700::1111", "::ffff:1.1.1.1", "64:ff9b::101:101"]:
            self.assertTrue(adres.ip_acik(ip), ip)

    def test_yerel_agin_genel_ipv6_adresi_reddedilir(self):
        """Ev ağındaki cihazların IPv6 adresi genel aralıktadır; `ip_acik` onları internet sanır."""
        v6 = ("26064700000088880000000000000000 40 " + "0" * 32 + " 00 " + "0" * 32 + " 00000258 00000003 00000000 00000001    wlan0\n"
              + "0" * 32 + " 00 " + "0" * 32 + " 00 fe80000000000000e0610cfffe7e5831 00000258 0000000d 00000000 00000003    wlan0\n"
              + "20000000000000000000000000000000 03 " + "0" * 32 + " 00 " + "0" * 32 + " 00000258 00000003 00000000 00000001    wg0\n")
        v4 = ("Iface\tDestination\tGateway\tFlags\tRefCnt\tUse\tMetric\tMask\n" "eth0\t00000000\t01D8B85D\t0003\t0\t0\t600\t00000000\n"
              "eth0\t00D8B85D\t00000000\t0001\t0\t0\t600\t00FFFFFF\n" "wg0\t00000000\t00000000\t0001\t0\t0\t0\t00000080\n")
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "ipv6_route").write_text(v6, encoding="ascii")
            (Path(d) / "route").write_text(v4, encoding="ascii")
            aglar = adres.yerel_aglar(d)
        self.assertEqual(sorted(map(str, aglar)), ["2606:4700:0:8888::/64", "93.184.216.0/24"])  # tünelin geniş yolu yerel ağ değildir
        with mock.patch.object(adres, "yerel_aglar", return_value=aglar):
            for ip, beklenen in (("2606:4700:0:8888::5", False), ("2606:4700:0:8889::5", True), ("93.184.216.34", False),
                                 ("::ffff:93.184.216.34", False), ("64:ff9b::93.184.216.34", False),
                                 ("64:ff9b::5db8:d822", False), ("2002:5db8:d822::1", False),
                                 ("64:ff9b::1.1.1.1", True), ("2002:0101:0101::1", True),
                                 ("1.1.1.1", True), ("10.0.0.1", False)):
                self.assertEqual(adres.ip_disari(ip), beklenen, ip)
        self.assertIs(vekil.Vekil(adres.SiteListesi(["ornek.com"]))._denetle, adres.ip_disari)
        self.assertEqual(adres.yerel_aglar("/yok"), [])

    def test_site_dogrula(self):
        self.assertEqual(adres.site_dogrula(" Ornek.COM. "), "ornek.com")
        self.assertEqual(adres.site_dogrula("ornek.com:8443"), "ornek.com:8443")
        for ad in ("com", "com.tr", "github.io", "https://ornek.com", "*.ornek.com", "10.0.0.1", "", "a@example.com"):
            with self.subTest(ad), self.assertRaises(hatalar.SiteIzinYok):
                adres.site_dogrula(ad)


class ButunSitelerTest(unittest.TestCase):
    def test_yildiz(self):
        from surucu.adres import SiteListesi, site_dogrula
        h = SiteListesi(["google.com", "*"])
        self.assertEqual((h.adlar, h.kayitlar, site_dogrula("*")), (["*"], ["*"], "*"))
        for ad in ("python.org", "a.b.example.com"):
            self.assertTrue(h.izinli(ad, 443))
        for ad, kapi in (("127.0.0.1", 443), ("localhost", 80), ("yazici.local", 80), ("a.com", 22), ("akbank.com", 443),
                         ("js.stripe.com", 443)):
            self.assertFalse(h.izinli(ad, kapi), ad)
        dar = SiteListesi(["google.com"])
        self.assertTrue(dar.alt_kume(h))
        self.assertFalse(h.alt_kume(dar))
        self.assertTrue(h.alt_kume(h))


if __name__ == "__main__":
    unittest.main()
