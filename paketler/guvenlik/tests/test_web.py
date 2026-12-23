"""Yerleşik web denetimi gerçek yerel HTTP sunucusuna karşı; kapsam bekçisi istek sayısını sınırlar."""

import http.server
import threading
import unittest

from yardim import Temel

from guvenlik import SURUM, kapsam, web

IYI_BASLIKLAR = {
    "Content-Security-Policy": "default-src 'self'; frame-ancestors 'self'",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Permissions-Policy": "camera=()",
    "Strict-Transport-Security": "max-age=31536000",
}


class Sunucu(http.server.BaseHTTPRequestHandler):
    """Küçük test sunucusu. `/yol` ne döneceğini belirler; sayaçla kaç istek geldiği ölçülür."""

    istekler = 0
    yollar = []
    server_version = "gizli"
    sys_version = ""

    def log_message(self, *a):
        pass

    def do_GET(self):
        type(self).istekler += 1
        type(self).yollar.append(self.path)
        yol = self.path.split("?")[0]
        if yol == "/iyi":
            self.send_response(200)
            for k, v in IYI_BASLIKLAR.items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(b"tamam")
        elif yol == "/cerez":
            self.send_response(200)
            self.send_header("Content-Security-Policy", "default-src 'self'; frame-ancestors 'self'")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Permissions-Policy", "camera=()")
            self.send_header("Set-Cookie", "sid=abc; Path=/")
            self.end_headers()
        elif yol == "/cors":
            self.send_response(200)
            self.send_header("Access-Control-Allow-Origin", self.headers.get("Origin", ""))
            self.send_header("Access-Control-Allow-Credentials", "true")
            self.end_headers()
        elif yol == "/yonlendir":
            self.send_response(302)
            self.send_header("Location", "http://kapsam-disi.example/")
            self.end_headers()
        else:
            self.send_response(200)
            self.send_header("Server", "TestSunucu/1.2.3")
            self.end_headers()
            self.wfile.write(b"<html></html>")


class WebTemel(Temel):
    @classmethod
    def setUpClass(cls):
        cls.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Sunucu)
        cls.port = cls.httpd.server_address[1]
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()

    def setUp(self):
        super().setUp()
        Sunucu.istekler = 0
        Sunucu.yollar = []
        kapsam.ekle(kapsam.hazirla(f"http://127.0.0.1:{self.port}/", "kesif"))

    def url(self, yol="/"):
        return f"http://127.0.0.1:{self.port}{yol}"


class Kapsam(WebTemel):
    def test_kapsam_disi_istek_gitmez(self):
        with self.assertRaises(kapsam.KapsamHata):
            web.tara("http://kapsam-disi.example/", "pasif")
        self.assertEqual(Sunucu.istekler, 0)

    def test_seviye_asimi_istek_gitmez(self):
        kapsam.sil(f"http://127.0.0.1:{self.port}/")
        kapsam.ekle(kapsam.hazirla(f"http://127.0.0.1:{self.port}/", "pasif"))
        with self.assertRaises(kapsam.KapsamHata):
            web.tara(self.url("/"), "kesif")
        self.assertEqual(Sunucu.istekler, 0)

    def test_aktif_onaysiz_istek_gitmez(self):
        kapsam.ekle(kapsam.hazirla(f"http://127.0.0.1:{self.port}/", "kesif"))
        with self.assertRaises(kapsam.KapsamHata):
            web.tara(self.url("/"), "aktif")
        self.assertEqual(Sunucu.istekler, 0)

    def test_bilinmeyen_seviye(self):
        with self.assertRaises(kapsam.KapsamHata):
            web.tara(self.url("/"), "derin")
        self.assertEqual(Sunucu.istekler, 0)

    def test_yonlendirme_kapsam_disi_izlenmez(self):
        bilgi = web.tara(self.url("/yonlendir"), "pasif")
        self.assertTrue(any("kapsam-disi.example" in s for s in bilgi["atlananlar"]))
        self.assertFalse(any("kapsam-disi.example" in y for y in Sunucu.yollar))


class BaslikBirimi(WebTemel):
    """Sunucu/sürüm başlıkları: ağa çıkmadan doğrudan denetim."""

    def _denetle(self, basliklar, url="https://ornek.local/"):
        return web.baslik_denetimi(url, {"basliklar": [(k.lower(), v) for k, v in basliklar]}, "ornek.local")

    def test_sunucu_surumu_ifsa(self):
        kurallar = {b["kural"] for b in self._denetle([("Server", "nginx/1.24.0")])}
        self.assertIn("sunucu-surumu", kurallar)

    def test_surumsuz_sunucu_temiz(self):
        kurallar = {b["kural"] for b in self._denetle([("Server", "nginx")])}
        self.assertNotIn("sunucu-surumu", kurallar)

    def test_x_powered_by(self):
        self.assertIn("x-powered-by", {b["kural"] for b in self._denetle([("X-Powered-By", "PHP/8.1")])})

    def test_https_http_uyarisi_yok(self):
        self.assertNotIn("http-sifresiz", {b["kural"] for b in self._denetle([])})

    def test_hsts_kisa(self):
        b = self._denetle([("Strict-Transport-Security", "max-age=3600")])
        hsts = next(x for x in b if x["kural"] == "hsts-kisa")
        self.assertEqual(hsts["ciddiyet"], "dusuk")

    def test_csp_unsafe_inline(self):
        b = self._denetle([("Content-Security-Policy", "default-src 'self'; script-src 'unsafe-inline'")])
        self.assertIn("csp-unsafe-inline", {x["kural"] for x in b})

    def test_csp_frame_ancestors_clickjacking_kapatir(self):
        b = self._denetle([("Content-Security-Policy", "default-src 'self'; frame-ancestors 'self'")])
        self.assertNotIn("clickjacking", {x["kural"] for x in b})


class Yerlesik(WebTemel):
    def test_zayif_sunucu_bulgulari(self):
        bilgi = web.tara(self.url("/"), "pasif")
        kurallar = {b["kural"] for b in self._bulgular(bilgi)}
        for beklenen in ("csp-yok", "nosniff-yok", "clickjacking", "referrer-policy-yok",
                         "permissions-policy-yok", "http-sifresiz"):
            self.assertIn(beklenen, kurallar)
        self.assertEqual(bilgi["surum"], SURUM)

    def test_iyi_basliklarda_yalniz_http_uyarisi(self):
        bilgi = web.tara(self.url("/iyi"), "pasif")
        kurallar = {b["kural"] for b in self._bulgular(bilgi)}
        self.assertEqual(kurallar, {"http-sifresiz"})

    def test_loopback_http_bilgi_seviyesinde(self):
        bilgi = web.tara(self.url("/iyi"), "pasif")
        http = next(b for b in self._bulgular(bilgi) if b["kural"] == "http-sifresiz")
        self.assertEqual(http["ciddiyet"], "bilgi")

    def test_cerez_bayraklari(self):
        bilgi = web.tara(self.url("/cerez"), "pasif")
        kurallar = {b["kural"] for b in self._bulgular(bilgi)}
        self.assertIn("cerez-httponly|sid", kurallar)
        self.assertIn("cerez-samesite|sid", kurallar)
        self.assertNotIn("cerez-secure|sid", kurallar)  # HTTP'de Secure aranmaz

    def test_cors_yansitma(self):
        bilgi = web.tara(self.url("/cors"), "pasif")
        cors = next(b for b in self._bulgular(bilgi) if b["kural"] == "cors-yansitma")
        self.assertEqual(cors["ciddiyet"], "yuksek")

    def test_kosu_dosyalari(self):
        bilgi = web.tara(self.url("/"), "pasif")
        self.assertEqual(bilgi["ek"]["seviye"], "pasif")
        self.assertTrue((__import__("pathlib").Path(bilgi["dizin"]) / "rapor.md").is_file())

    def _bulgular(self, bilgi):
        from guvenlik import kosu
        return kosu.bulgular_oku(__import__("pathlib").Path(bilgi["dizin"]))


class AraclarAtlanir(WebTemel):
    def test_pasif_seviyede_disaraclar_atlanir(self):
        bilgi = web.tara(self.url("/"), "pasif")
        durum = {a["ad"]: a["durum"] for a in bilgi["adimlar"]}
        for ad in ("testssl", "nuclei", "zaproxy", "nikto", "sqlmap", "gobuster"):
            self.assertEqual(durum[ad], "atlandi")
        self.assertTrue(any("seviye pasif" in s for s in bilgi["atlananlar"]))

    def test_kesif_seviyede_https_olmadan_testssl_atlanir(self):
        bilgi = web.tara(self.url("/"), "kesif")
        self.assertTrue(any("testssl: HTTPS değil" == s for s in bilgi["atlananlar"]))

    def test_kesif_seviyede_sahte_nuclei(self):
        self.betik("nuclei", """
import sys
o = sys.argv[sys.argv.index("-o") + 1]
open(sys.argv[sys.argv.index("-trace-log") + 1], "w").write('{"error":"none"}\\n')
open(o, "w").write('{"template-id": "t1", "info": {"name": "Açık panel", "severity": "high"}, "matched-at": "http://127.0.0.1/"}\\n')
""")
        self.path_ekle(self.ev / "bin")
        bilgi = web.tara(self.url("/"), "kesif")
        durum = {a["ad"]: a["durum"] for a in bilgi["adimlar"]}
        self.assertEqual(durum["nuclei"], "tamam")
        from guvenlik import kosu
        from pathlib import Path
        self.assertIn("t1|", kosu.bulgular_oku(Path(bilgi["dizin"]))[0]["kural"])


if __name__ == "__main__":
    unittest.main()
