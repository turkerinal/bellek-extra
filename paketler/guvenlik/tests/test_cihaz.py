"""Cihaz listesi: kimlik, servis, metin güvenliği, dosya dayanıklılığı, IP ve URL çözme."""

import copy
import json
import os
import re
import stat
import subprocess
import sys
import unittest

from yardim import KOK, Temel

from guvenlik import cihaz

MAC = "a4:bb:cc:00:11:22"
MAC2 = "a4:bb:cc:00:11:33"


class CihazTemel(Temel):
    def hata(self, *a, **k):
        with self.assertRaises(cihaz.CihazHata):
            cihaz.hazirla(*a, **k)

    def kaydet(self, ad="Sunucu", sinif="sunucu", kimlik=MAC, servisler=(), notu=""):
        return cihaz.ekle(cihaz.hazirla(ad, sinif, kimlik, servisler, notu))

    @property
    def dosya(self):
        return self.ev / "ayar" / "cihazlar.json"


class Kimlik(CihazTemel):
    def test_mac_yazimlari_ayni_kayittir(self):
        for m in ("a4:bb:cc:00:11:22", "A4:BB:CC:00:11:22", "A4-BB-CC-00-11-22", "a4bb.cc00.1122", "A4BBCC001122"):
            with self.subTest(m=m):
                k = cihaz.hazirla("x", "sunucu", m)
                self.assertEqual(k["kimlik"], {"tur": "mac", "deger": MAC})
                self.assertRegex(k["id"], r"^C-[0-9a-f]{8}$")
                self.assertEqual(k["id"], cihaz.hazirla("y", "iot", MAC)["id"])

    def test_gecersiz_mac(self):
        for m in ("ff:ff:ff:ff:ff:ff", "00:00:00:00:00:00", "01:00:5e:00:00:01", "33:33:00:00:00:01",
                  "a4:bb:cc:00:11", "a4:bb-cc:00:11:22", "a4:bb:cc:00:11:22\n", " a4:bb:cc:00:11:22",
                  "a4:bb:cc:00:11:2g"):
            with self.subTest(m=m):
                self.hata("x", "sunucu", m)

    def test_ip_kimlik_olamaz(self):
        for ip in ("192.168.1.5", "8.8.8.8", "::1", "fe80::1", "127.0.0.1"):
            with self.subTest(ip=ip):
                self.hata("x", "sunucu", ip)

    def test_alan(self):
        self.assertEqual(cihaz.hazirla("x", "sunucu", "WWW.Ornek.com.")["kimlik"],
                         {"tur": "alan", "deger": "www.ornek.com"})
        for a in ("nas.local", "modem", "localhost", "a.localhost", "x.lan", "ornek.com\n", "ornek..com", "-a.com",
                  "https://ornek.com", "ornek.com:80", "ornek.com/x", "*.ornek.com", "örnek.com", "0x7f.1", "127.1",
                  "2130706433", "", None, 5):
            with self.subTest(a=a):
                self.hata("x", "sunucu", a)

    def test_alan_calisma_dizinindeki_klasorden_etkilenmez(self):
        (self.ev / "ornek.com").mkdir()
        eski = os.getcwd()
        os.chdir(self.ev)
        try:
            self.assertEqual(cihaz.hazirla("x", "sunucu", "ornek.com")["kimlik"]["tur"], "alan")
        finally:
            os.chdir(eski)

    def test_rastgele_mac_uyarisi(self):
        rastgele = cihaz.hazirla("tel", "telefon", "da:bb:cc:00:11:22", notu="benim")
        self.assertEqual(len(cihaz.uyarilar(rastgele)), 1)
        self.assertEqual(rastgele["not"], "benim")
        self.assertIn("Uyarı:", cihaz.onay_metni(rastgele)[1])
        for k in (MAC, "yerel", "da.ornek.com"):
            self.assertEqual(cihaz.uyarilar(cihaz.hazirla("x", "sunucu", k)), [])

    def test_sinif(self):
        self.hata("x", "router", MAC)
        self.hata("x", ["modem"], MAC)


class Metin(CihazTemel):
    def test_gizli_karakterler_reddedilir(self):
        for k in ("\n", "\r", "\t", "\x00", "\x1b", "\x85", "\u2028", "\u2029", "\u202e", "\u2066", "\u200b", "\u200f",
                  "\ufeff", "\u00a0", "\u00ad", "\u3164", "\u2800", "\ud800", "\U000e0041"):
            with self.subTest(k=ascii(k)):
                self.hata(f"a{k}b", "sunucu", MAC)
                self.hata(f"a{k}", "sunucu", MAC)
                self.hata("a", "sunucu", MAC, notu=f"n{k}n")

    def test_uzunluk_sinirlari(self):
        cihaz.hazirla("a" * 60, "sunucu", MAC, notu="n" * 200)
        self.hata("a" * 61, "sunucu", MAC)
        self.hata("a", "sunucu", MAC, notu="n" * 201)
        for ad in ("", "   ", None, 3):
            self.hata(ad, "sunucu", MAC)

    def test_bosluk_dizisi_teke_iner(self):
        self.assertEqual(cihaz.hazirla("  Ev    sunucusu ", "sunucu", MAC)["ad"], "Ev sunucusu")

    def test_ad_cihaz_numarasina_benzeyemez(self):
        self.hata("C-0123abcd", "sunucu", MAC)
        self.hata("c-0123ABCD", "sunucu", MAC)


class Servis(CihazTemel):
    def servis(self, kimlik, *url):
        return cihaz.hazirla("x", "sunucu", kimlik, list(url))["servisler"]

    def test_mac_servisi_ip_tasimaz(self):
        self.assertEqual(self.servis(MAC, "http://192.168.1.5:8080/x", "http://cihaz:8080/x/", "HTTPS://[fd00::5]"),
                         ["http://cihaz:8080/x", "https://cihaz:443/"])
        for u in ("http://nas.local:80/", "http://nas/", "http://8.8.8.8/", "http://127.0.0.1/", "http://localhost/",
                  "http://ornek.com/", "http://cihaz.ornek.com/"):
            with self.subTest(u=u), self.assertRaises(cihaz.CihazHata):
                self.servis(MAC, u)

    def test_yerel_yalniz_loopback(self):
        self.assertEqual(self.servis("yerel", "http://LOCALHOST:3000", "http://[0:0:0:0:0:0:0:1]:81/a"),
                         ["http://localhost:3000/", "http://[::1]:81/a"])
        for u in ("http://192.168.1.5/", "http://0.0.0.0/", "http://cihaz/", "http://localhost.ornek.com/"):
            with self.subTest(u=u), self.assertRaises(cihaz.CihazHata):
                self.servis("yerel", u)

    def test_alan_tam_ad(self):
        self.assertEqual(self.servis("ornek.com", "https://ORNEK.com./a"), ["https://ornek.com:443/a"])
        for u in ("https://www.ornek.com/", "https://ornek.com.kotu.net/", "https://192.168.1.5/"):
            with self.subTest(u=u), self.assertRaises(cihaz.CihazHata):
                self.servis("ornek.com", u)

    def test_kotu_url(self):
        for u in ("http://a:b@cihaz/", "http://a@cihaz/", "http://@cihaz/", "http://cihaz/?a=1", "http://cihaz/?",
                  "http://cihaz/#x", "gopher://cihaz/", "cihaz:80", "ftp://cihaz/yol", "ssh://cihaz/?a=1", "http://cihaz:99999/", "http://cihaz:0/",
                  "http://[::1",
                  "http://cihaz/a%0aSahte", "http://cihaz/a%20b", "http://cihaz/%E2%80%AEx", "http://cihaz/a%3Fb",
                  "http://cihaz/%252e%252e/", "http://cihaz/a%5c..", "http://cihaz/..;/x", "http://cihaz/%ff",
                  "http://cihaz/a\n", "http://cihaz/" + "a" * 200, "", None):
            with self.subTest(u=u), self.assertRaises(cihaz.CihazHata):
                self.servis(MAC, u)

    def test_sayi_siniri_ve_tur(self):
        self.assertEqual(len(self.servis(MAC, *[f"http://cihaz:{p}/" for p in range(1, 21)])), 20)
        self.hata("x", "sunucu", MAC, [f"http://cihaz:{p}/" for p in range(1, 22)])
        self.hata("x", "sunucu", MAC, "http://cihaz/")

    def test_kapali_siniflar(self):
        for s in ("modem", "iot", "telefon", "diger"):
            with self.subTest(s=s):
                self.hata("x", s, MAC, ["http://cihaz/"])
                self.assertEqual(cihaz.hazirla("x", s, MAC)["servisler"], [])


class Dosya(CihazTemel):
    def test_ekle_bul_sil(self):
        self.assertEqual(cihaz.oku(), [])
        k = self.kaydet("Işık", servisler=["http://192.168.1.5:8080/"], notu="salon")
        self.assertEqual(cihaz.oku(), [k])
        self.assertEqual(stat.S_IMODE(self.dosya.stat().st_mode), 0o600)
        self.assertNotIn("192.168", self.dosya.read_text(encoding="utf-8"))
        for a in (k["id"], k["id"].upper(), "IŞIK", "ışık"):
            self.assertEqual(cihaz.bul(a), k)
        self.assertIsNone(cihaz.bul("yok"))
        self.assertIsNone(cihaz.bul(None))
        self.assertFalse(cihaz.sil("C-00000000"))
        self.assertTrue(cihaz.sil(k["id"]))
        self.assertEqual(cihaz.oku(), [])

    def test_hazirla_yazmaz(self):
        cihaz.hazirla("x", "sunucu", MAC)
        self.assertFalse(self.dosya.exists())

    def test_benzersizlik(self):
        onceden = cihaz.hazirla("İKİNCİ", "sunucu", MAC2)
        self.kaydet("ikinci")
        self.kaydet("Makinem", "bilgisayar", "yerel")
        self.hata("baska", "sunucu", MAC.upper())
        self.hata("baska", "bilgisayar", "yerel")
        self.hata("MAKINEM", "sunucu", MAC2)
        with self.assertRaises(cihaz.CihazHata):  # hazırlandıktan sonra ad kapıldı
            cihaz.ekle(onceden)
        self.assertEqual(len(cihaz.oku()), 2)

    def test_ekle_dogrulanmamis_kaydi_almaz(self):
        iyi = cihaz.hazirla("x", "sunucu", MAC, ["http://cihaz:80/"])
        degisiklikler = {
            "id": "C-00000000", "ad": "a\nb", "sinif": "modem", "servisler": ["http://192.168.1.5:80/"],
            "not": None, "eklendi": "dün", "kimlik": {"tur": "alan", "deger": MAC}, "fazla": 1}
        for alan, deger in degisiklikler.items():
            with self.subTest(alan=alan), self.assertRaises(cihaz.CihazHata):
                cihaz.ekle({**iyi, alan: deger})
        for kotu in (None, [], {}, "x", {**iyi, "kimlik": None}, {**iyi, "eklendi": 5}):
            with self.subTest(kotu=kotu), self.assertRaises(cihaz.CihazHata):
                cihaz.ekle(kotu)
        self.assertFalse(self.dosya.exists())

    def test_bozuk_dosya_hata_verir_ve_ezilmez(self):
        k = self.kaydet()
        iyi = json.loads(self.dosya.read_text(encoding="utf-8"))
        ikiz, kurcali = copy.deepcopy(iyi), copy.deepcopy(iyi)
        ikiz["cihazlar"] *= 2
        kurcali["cihazlar"][0]["kimlik"]["deger"] = MAC2
        yeni = cihaz.hazirla("y", "sunucu", MAC2)
        for icerik in (b"", b"{", b"\xff\xfe", b"[]", b"null", b'{"surum": 1}', b'{"surum": 2, "cihazlar": []}',
                       b'{"surum": 1, "cihazlar": [1]}', json.dumps(ikiz).encode(), json.dumps(kurcali).encode()):
            with self.subTest(icerik=icerik[:40]):
                self.dosya.write_bytes(icerik)
                for islem in (cihaz.oku, lambda: cihaz.ekle(yeni), lambda: cihaz.sil(k["id"]),
                              lambda: cihaz.coz("127.0.0.1", {})):
                    with self.assertRaises(cihaz.CihazHata):
                        islem()
                self.assertEqual(self.dosya.read_bytes(), icerik)

    @unittest.skipUnless(cihaz.fcntl, "fcntl yok")
    def test_eszamanli_surecler_kayit_kaybetmez(self):
        kod = ("import sys\nfrom guvenlik import cihaz\nn = int(sys.argv[1])\nfor i in range(8):\n"
               "    cihaz.ekle(cihaz.hazirla(f'c{n}-{i}', 'sunucu', f'a4:00:00:00:{n:02x}:{i:02x}'))\n")
        surecler = [subprocess.Popen([sys.executable, "-c", kod, str(n)], cwd=KOK) for n in range(4)]
        self.assertEqual([s.wait(60) for s in surecler], [0] * 4)
        self.assertEqual(len(cihaz.oku()), 32)


class OnayMetni(CihazTemel):
    def test_icerik_ve_belirlenimcilik(self):
        k = cihaz.hazirla("Ev sunucusu", "sunucu", MAC, ["http://cihaz:8080/x"], "dolapta")
        baslik, metin = cihaz.onay_metni(k)
        self.assertIn("Ev sunucusu", baslik)
        for parca in ("Ev sunucusu", "Sınıf: sunucu", MAC, "- http://cihaz:8080/x", "dolapta",
                      "bundan sonra bu cihaz ağ taramasına girer"):
            self.assertIn(parca, metin)
        self.assertEqual(cihaz.onay_metni({**k, "eklendi": "2001-01-01T00:00:00"}), (baslik, metin))

    def test_alan_sahiplik_beyani(self):
        metin = cihaz.onay_metni(cihaz.hazirla("site", "sunucu", "ornek.com"))[1]
        self.assertTrue(re.search(r"ornek\.com .*size ait olduğunu beyan", metin))

    def test_sahte_satir_uretilemez(self):
        k = cihaz.hazirla("x", "sunucu", MAC)
        for alan in ("ad", "not"):
            with self.assertRaises(cihaz.CihazHata):
                cihaz.onay_metni({**k, alan: "x\nWeb servisleri: yok"})


class IpCozme(CihazTemel):
    def test_ip_el_degistirince_kayit_izlenir(self):
        k = self.kaydet()
        self.assertEqual(cihaz.coz("192.168.1.5", {"192.168.1.5": MAC.upper()}), k)
        sonra = {"192.168.1.5": "a6:00:00:00:00:01", "192.168.1.9": MAC}
        self.assertIsNone(cihaz.coz("192.168.1.5", sonra))
        self.assertEqual(cihaz.coz("192.168.1.9", sonra), k)
        self.assertEqual(cihaz.guncel_ip(k, sonra), ["192.168.1.9"])

    def test_birden_cok_ip_ve_ipv6_yazimi(self):
        k = self.kaydet()
        komsular = {"fd00:0::5": MAC, "192.168.1.10": MAC, "192.168.1.9": MAC, "bozuk": MAC, "192.168.1.8": "?"}
        self.assertEqual(cihaz.guncel_ip(k, komsular), ["192.168.1.9", "192.168.1.10", "fd00::5"])
        self.assertEqual(cihaz.coz("FD00::0005", komsular), k)

    def test_bilinmeyen_none(self):
        self.kaydet()
        for ip in ("192.168.1.7", "", "nas.local", "192.168.1.0/24", "0.0.0.0", None):
            with self.subTest(ip=ip):
                self.assertIsNone(cihaz.coz(ip, {"192.168.1.5": MAC}))
        self.assertIsNone(cihaz.coz("192.168.1.5", {}))
        self.assertIsNone(cihaz.coz("fd00::5", {"fd00::5": MAC, "fd00:0::5": MAC2}))  # çelişkili tablo

    def test_loopback_yalniz_yerel_kayit(self):
        self.kaydet()
        self.assertIsNone(cihaz.coz("127.0.0.1", {"127.0.0.1": MAC}))
        y = self.kaydet("ben", "bilgisayar", "yerel")
        for ip in ("127.0.0.1", "127.5.5.5", "::1"):
            self.assertEqual(cihaz.coz(ip, {}), y)
        self.assertEqual(cihaz.guncel_ip(y, {}), ["127.0.0.1"])
        self.assertEqual(cihaz.guncel_ip(cihaz.hazirla("s", "sunucu", "ornek.com"), {"192.168.1.5": MAC}), [])


class UrlCihazi(CihazTemel):
    K = {"192.168.1.5": MAC, "192.168.1.6": MAC2, "fd00::5": MAC, "8.8.4.4": MAC}

    def servis(self, url):
        s = cihaz.url_cihazi(url, self.K)
        return s and s[1]

    def test_mac(self):
        k = self.kaydet(servisler=["http://cihaz/app", "http://cihaz/app/yonetim", "https://cihaz/"])
        self.assertEqual(cihaz.url_cihazi("http://192.168.1.5/app?id=1", self.K), (k, "http://cihaz:80/app"))
        for u, beklenen in {
            "http://192.168.1.5:80/app/": "http://cihaz:80/app",
            "HTTP://192.168.1.5/%61pp/x": "http://cihaz:80/app",
            "http://192.168.1.5./app": "http://cihaz:80/app",
            "http://192.168.1.5/app/yonetim/x": "http://cihaz:80/app/yonetim",
            "http://192.168.1.5/app/yonetim2": "http://cihaz:80/app",
            "http://192.168.1.5/app/yonetim/../x": "http://cihaz:80/app",
            "https://[FD00:0::5]/her/yer": "https://cihaz:443/",
        }.items():
            with self.subTest(u=u):
                self.assertEqual(self.servis(u), beklenen)
        for u in ("http://192.168.1.5/", "http://192.168.1.5/application", "http://192.168.1.5/APP",
                  "http://192.168.1.5/app/../admin", "http://192.168.1.5/app/%2e%2e/admin",
                  "http://192.168.1.5/app%2f..%2fadmin", "http://192.168.1.5/app/%252e%252e/admin",
                  "http://192.168.1.5/app/..;/admin", "http://192.168.1.5/app/..%5cadmin",
                  "http://192.168.1.5/app/%0d%0aX", "http://192.168.1.5:8080/app", "https://192.168.1.5:80/app",
                  "http://192.168.1.5:0/app", "http://192.168.1.6/app", "http://192.168.1.7/app", "http://cihaz/app",
                  "http://nas.local/app", "http://8.8.4.4/app", "http://[::ffff:192.168.1.5]/app",
                  "http://a" + "@192.168.1.5/app", "http://192.168.1.5" + "@example.invalid/app",
                  "http://kotu.com\\" + "@192.168.1.5/app",
                  "http://3232235781/app", "http://[::1", "http://127.0.0.1/app", "192.168.1.5", "", None):
            with self.subTest(u=u):
                self.assertIsNone(self.servis(u))

    def test_yerel(self):
        self.kaydet("ben", "bilgisayar", "yerel",
                    ["http://localhost:3000/", "http://app.localhost:80/", "http://127.0.0.2:81/"])
        for u in ("http://localhost:3000/x", "http://127.0.0.1:3000/", "http://[::1]:3000/"):
            self.assertEqual(self.servis(u), "http://localhost:3000/")
        self.assertEqual(self.servis("http://APP.localhost/"), "http://app.localhost:80/")
        for u in ("http://localhost/", "http://b.localhost/", "http://127.0.0.1:81/", "http://127.0.0.2:3000/",
                  "http://localhost.kotu.com:3000/", "http://192.168.1.5:3000/", "http://0.0.0.0:3000/"):
            with self.subTest(u=u):
                self.assertIsNone(self.servis(u))

    def test_alan(self):
        self.kaydet("site", "sunucu", "ornek.com", ["https://ornek.com/"])
        for u in ("https://ORNEK.com:443/a", "https://ornek.com./"):
            self.assertEqual(self.servis(u), "https://ornek.com:443/")
        for u in ("http://ornek.com/", "https://www.ornek.com/", "https://ornek.com.kotu.net/",
                  "https://kotu-ornek.com/",
                  "https://ornek.com" + "@example.invalid/"):
            with self.subTest(u=u):
                self.assertIsNone(self.servis(u))

    def test_servissiz_cihaz(self):
        self.kaydet("modem", "modem")
        self.assertIsNone(self.servis("http://192.168.1.5/"))


if __name__ == "__main__":
    unittest.main()
