"""Yerel HTTP/CONNECT süzgeç vekili testleri (tarayıcısız)."""

import socket
import threading
import time
import unittest

from surucu import adres, vekil


class YankiSunucu:
    """İlk satırı kaydedip kısa yanıt veren TCP sunucusu."""

    def __init__(self, yanit=b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\nok"):
        self.yanit, self.gelen = yanit, []
        self.s = socket.create_server(("127.0.0.1", 0))
        self.port = self.s.getsockname()[1]
        threading.Thread(target=self._don, daemon=True).start()

    def _don(self):
        while True:
            try:
                c, _ = self.s.accept()
            except OSError:
                return
            with c:
                self.gelen.append(c.recv(65536))
                c.sendall(self.yanit)


class VekilTesti(unittest.TestCase):
    def setUp(self):
        self.sunucu = YankiSunucu()
        self.addCleanup(self.sunucu.s.close)
        self.cozulen = []

    def vekil(self, ip="127.0.0.1", **kw):
        def coz(host, _port):
            self.cozulen.append(host)
            return [(x, self.sunucu.port) for x in ([ip] if isinstance(ip, str) else ip)]
        kw.setdefault("denetle", lambda x: x == "127.0.0.1")
        v = vekil.Vekil(adres.SiteListesi(["ornek.com"]), coz=coz, **kw)
        d = socket.create_server(("127.0.0.1", 0))
        v.baslat(d)
        self.addCleanup(v.kapat)
        return v, d.getsockname()[1]

    def iste(self, port, veri: bytes) -> bytes:
        with socket.create_connection(("127.0.0.1", port), timeout=5) as s:
            s.sendall(veri)
            cikti = b""
            while b"\r\n\r\n" not in cikti or not cikti.endswith((b"ok", b"de", b"degil", b"gerekli", b"baglanilamadi", b"anlasilmadi")):
                b = s.recv(65536)
                if not b:
                    break
                cikti += b
                if cikti.endswith(b"200 OK\r\n\r\n"):
                    s.sendall(b"selam")
            return cikti

    def test_http_ve_connect_izinliye_gider(self):
        v, port = self.vekil()
        c = self.iste(port, b"GET http://www.ornek.com/a?b HTTP/1.1\r\nHost: www.ornek.com\r\nProxy-Authorization: x\r\n\r\n")
        self.assertTrue(c.startswith(b"HTTP/1.1 200"))
        self.assertTrue(self.sunucu.gelen[0].startswith(b"GET /a?b HTTP/1.1\r\n"))
        self.assertNotIn(b"proxy", self.sunucu.gelen[0].lower())
        self.iste(port, b"CONNECT ornek.com:443 HTTP/1.1\r\n\r\n")
        self.assertEqual(self.sunucu.gelen[1], b"selam")
        self.assertEqual(v.engellenen, [])

    def test_liste_disi_cozulmez_ve_yalniz_ad_kaydedilir(self):
        v, port = self.vekil()
        for istek in (b"CONNECT kotu.com:443 HTTP/1.1\r\n\r\n", b"GET http://kotu.com/gizli?cerez=1 HTTP/1.1\r\n\r\n",
                      b"CONNECT ornek.com:22 HTTP/1.1\r\n\r\n", b"CONNECT 127.0.0.1:443 HTTP/1.1\r\n\r\n",
                      b"GET http://ornek.com@example.com/ HTTP/1.1\r\n\r\n", b"GET https://ornek.com/ HTTP/1.1\r\n\r\n",
                      b"CONNECT [::1]:443 HTTP/1.1\r\n\r\n"):
            self.assertIn(b" 403 ", self.iste(port, istek).split(b"\r\n")[0], istek)
        self.assertEqual((self.sunucu.gelen, self.cozulen), ([], []))
        self.assertIn("kotu.com", v.engellenen)
        self.assertNotIn("cerez", " ".join(v.engellenen))

    def test_ozel_adrese_cozulen_izinli_ad_reddedilir(self):
        for ip in ("127.0.0.1", "192.168.1.1", ["93.184.216.34", "10.0.0.1"]):
            _v, port = self.vekil(ip=ip, denetle=adres.ip_acik)
            self.assertIn(b" 403 ", self.iste(port, b"CONNECT ornek.com:443 HTTP/1.1\r\n\r\n"))
        self.assertEqual(self.sunucu.gelen, [])

    def test_kimliksiz_istek_reddedilir(self):
        _v, port = self.vekil(kimlik=("a", "b"))
        self.assertIn(b" 407 ", self.iste(port, b"CONNECT ornek.com:443 HTTP/1.1\r\n\r\n"))
        c = self.iste(port, b"GET http://ornek.com/ HTTP/1.1\r\nProxy-Authorization: Basic YTpi\r\n\r\n")
        self.assertTrue(c.startswith(b"HTTP/1.1 200"))
        self.assertNotIn(b"YTpi", self.sunucu.gelen[0])

    def test_ayni_baglantida_ikinci_istek_suzgecten_kacamaz(self):
        """Tarayıcı düz http'de vekil bağlantısını başka siteler için de yeniden kullanır; ikinci istek ilk siteye gitmemeli."""
        gelen = []
        srv = socket.create_server(("127.0.0.1", 0))
        self.addCleanup(srv.close)

        def don():  # "Connection: close" isteğini saymayan site
            while True:
                try:
                    c, _ = srv.accept()
                except OSError:
                    return
                with c:
                    c.settimeout(2)
                    try:
                        while b := c.recv(65536):
                            gelen.append(b)
                            if b"\r\n\r\n" in b:
                                c.sendall(b"HTTP/1.1 200 OK\r\nConnection: keep-alive\r\nKeep-Alive: timeout=9\r\nContent-Length: 2\r\n\r\nok")
                    except OSError:
                        pass
        threading.Thread(target=don, daemon=True).start()
        v = vekil.Vekil(adres.SiteListesi(["ornek.com"]), coz=lambda h, p: [("127.0.0.1", srv.getsockname()[1])], denetle=lambda x: True)
        d = socket.create_server(("127.0.0.1", 0))
        v.baslat(d)
        self.addCleanup(v.kapat)
        ikinci = b"GET http://kotu.com/ HTTP/1.1\r\nHost: kotu.com\r\nCookie: sid=GIZLI\r\n\r\n"
        for pesin in (True, False):
            gelen.clear()
            with socket.create_connection(d.getsockname(), timeout=5) as s:
                bir = b"POST http://ornek.com/a HTTP/1.1\r\nHost: baska.com\r\nConnection: keep-alive\r\nUpgrade: x\r\nContent-Length: 3\r\n\r\nabc"
                s.sendall(bir + (ikinci if pesin else b""))
                yanit = b""
                while not yanit.endswith(b"ok"):
                    yanit += s.recv(65536)
                if not pesin:
                    try:
                        s.sendall(ikinci)
                    except OSError:
                        pass
                    time.sleep(0.3)
            bas = yanit.split(b"\r\n\r\n")[0].lower()
            self.assertIn(b"\r\nconnection: close", bas)
            self.assertNotIn(b"keep-alive", bas)
            self.assertNotIn(b"GIZLI", b"".join(gelen))
            self.assertTrue(b"".join(gelen).endswith(b"\r\n\r\nabc"), gelen)
            self.assertIn(b"\r\nHost: ornek.com\r\n", gelen[0])
            self.assertNotIn(b"upgrade", gelen[0].lower())

    def test_govde_boyu_belirsiz_istek_reddedilir(self):
        _v, port = self.vekil()
        for bas in (b"Transfer-Encoding: chunked", b"Content-Length: 1\r\nContent-Length: 9", b"Content-Length: +3", b"Content-Length: x"):
            self.assertIn(b" 400 ", self.iste(port, b"POST http://ornek.com/ HTTP/1.1\r\n" + bas + b"\r\n\r\nx").split(b"\r\n")[0], bas)
        self.assertEqual(self.sunucu.gelen, [])

    def test_ara_yanit_ve_parcali_baslik_gecer(self):
        self.sunucu.yanit = b"HTTP/1.1 103 Early Hints\r\nLink: </a>\r\n\r\nHTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\nok"
        _v, port = self.vekil()
        c = self.iste(port, b"GET http://ornek.com/ HTTP/1.1\r\n\r\n")
        self.assertIn(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\nConnection: close\r\n\r\nok", c)

    def test_bayt_tavani_baglantilari_keser(self):
        self.sunucu.yanit = b"HTTP/1.1 200 OK\r\n\r\n" + b"x" * 200_000
        v, port = self.vekil(bayt_tavani=50_000)
        self.iste(port, b"GET http://ornek.com/ HTTP/1.1\r\n\r\n")
        self.assertTrue(v.asildi)


class DnsSuzgeciTest(unittest.TestCase):
    def test_dns_suzgeci_site_listesi_engeli_sayilmaz(self):
        from surucu.adres import AdresHatasi, SiteListesi, ip_disari
        from surucu.vekil import Vekil
        for adresler, hata in ((["0.0.0.0", "::"], OSError), (["0.0.0.0", "10.0.0.1"], AdresHatasi)):
            v = Vekil(SiteListesi(["*"]), coz=lambda h, p, a=adresler: [(ip, p) for ip in a], denetle=ip_disari)
            with self.assertRaises(hata):
                v.adresler("reklam.example.com", 443)


if __name__ == "__main__":
    unittest.main()
