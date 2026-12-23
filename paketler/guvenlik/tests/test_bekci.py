"""Ağ kapısı: toplam süre sınırı, istek biçimi ve izin denetimi (yalnız testin açtığı sunucular)."""

import contextlib
import inspect
import socket
import ssl
import threading
import time
import unittest
from unittest import mock

from yardim import Temel

from guvenlik import bekci, izin, kapsam

IP = "127.0.0.1"


class Bekci(Temel):
    def setUp(self):
        super().setUp()
        for ad in ("dogrula", "host_dogrula"):
            p = mock.patch.object(izin, ad)
            setattr(self, ad, p.start())
            self.addCleanup(p.stop)

    def sunucu(self, isle, tls=None) -> int:
        s = socket.create_server((IP, 0))
        self.addCleanup(s.close)

        def calis():
            with contextlib.suppress(OSError):
                c = s.accept()[0]
                with c:
                    c.settimeout(5)
                    if tls:
                        with tls.wrap_socket(c, server_side=True) as t:
                            isle(t)
                    else:
                        isle(c)
        threading.Thread(target=calis, daemon=True).start()
        return s.getsockname()[1]

    def damla(self, ilk: bytes, tls=None) -> int:
        def isle(c):
            c.recv(4096)
            c.sendall(ilk)
            while True:
                c.sendall(b"a")
                time.sleep(0.05)
        return self.sunucu(isle, tls)

    def sure_dolar(self, is_):
        bas = time.monotonic()
        with self.assertRaises(TimeoutError):
            is_()
        self.assertLess(time.monotonic() - bas, 3)

    def test_yavas_damla_govde_ve_baslik(self):
        for ilk in (b"HTTP/1.1 200 OK\r\n\r\n", b"HTTP/1.1 200 OK\r\nContent-Length: 9999\r\n\r\n",
                    b"HTTP/1.1 200 OK\r\nX: ", b""):
            p = self.damla(ilk)
            self.sure_dolar(lambda: bekci.http_istek(f"http://{IP}:{p}/", zaman=5, toplam=0.4))

    def test_https_yavas_damla(self):
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.maximum_version = ssl.TLSVersion.TLSv1_2
        ctx.set_ciphers("aNULL:@SECLEVEL=0")  # sertifikasız: teste özel anahtar koymadan
        istemci = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        istemci.check_hostname = False
        istemci.verify_mode = ssl.CERT_NONE
        istemci.set_ciphers("ALL:@SECLEVEL=0")
        p = self.damla(b"HTTP/1.1 200 OK\r\n\r\n", ctx)
        with mock.patch.object(ssl, "create_default_context", return_value=istemci):
            self.sure_dolar(lambda: bekci.http_istek(f"https://{IP}:{p}/", zaman=5, toplam=0.4))

    def test_tls_el_sikismasi_takilirsa(self):
        p = self.sunucu(lambda c: (c.recv(4096), time.sleep(2)))
        self.sure_dolar(lambda: bekci.tls_baglan(IP, p, zaman=5, toplam=0.4))

    def test_tls_konusmayan_sunucu_hata_metni_doner(self):
        p = self.sunucu(lambda c: (c.recv(4096), c.sendall(b"HTTP/1.1 400 Bad\r\n\r\n")))
        r = bekci.tls_baglan(IP, p)
        self.assertIsNone(r["surum"])
        self.assertTrue(r["hata"])

    def test_varsayilan_toplam(self):
        for zaman, toplam, beklenen in ((5, None, 20), (15, None, 30), (15, 3, 3)):
            self.assertAlmostEqual(bekci._bitis(zaman, toplam) - time.monotonic(), beklenen, delta=0.5)
        for f in (bekci.http_istek, bekci.tls_baglan):  # eski çağrılar konumsal argümanla da çalışsın
            self.assertEqual(list(inspect.signature(f).parameters)[-1], "toplam")

    def test_istek_bicimi_ve_govde_siniri(self):
        gelen = []

        def isle(c):
            gelen.append(c.recv(4096))
            c.sendall(b"HTTP/1.1 200 OK\r\nX-A: 1\r\nContent-Length: 10\r\n\r\n0123456789")
        p = self.sunucu(isle)
        url = f"http://{IP}:{p}/ş a?b=1"
        with mock.patch.object(bekci._HIZ, "bekle") as hiz:
            y = bekci.http_istek(url, "kesif", basliklar={"Origin": "x"}, azami_govde=4)
        self.assertEqual(y, {"durum": 200, "basliklar": [("x-a", "1"), ("content-length", "10")], "govde": b"0123",
                             "url": url})
        self.assertEqual(gelen[0].decode(), f"GET /%C5%9F%20a?b=1 HTTP/1.1\r\nHost: {IP}:{p}\r\n"
                         f"Accept-Encoding: identity\r\nUser-Agent: {bekci.KULLANICI_AJANI}\r\nAccept: */*\r\n"
                         "Origin: x\r\n\r\n")
        self.dogrula.assert_called_once_with(url, "kesif")
        hiz.assert_called_once_with(IP)

    def test_http_olmayan_yanit_oserror(self):
        p = self.sunucu(lambda c: (c.recv(4096), c.sendall(b"bozuk\r\n")))
        with self.assertRaisesRegex(OSError, "geçerli HTTP"):
            bekci.http_istek(f"http://{IP}:{p}/")

    def test_eksi_parca_boyu(self):
        giden = []

        def isle(c, boy):
            c.recv(4096)
            c.sendall(b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n" + boy + b"\r\n")
            for _ in range(100):
                c.sendall(b"x" * 1_000_000)
                giden.append(1)
        for boy in (b"-5", b"-1", b"zz"):
            giden.clear()
            p = self.sunucu(lambda c, boy=boy: isle(c, boy))
            with self.assertRaises(OSError):
                bekci.http_istek(f"http://{IP}:{p}/", azami_govde=1000)
            self.assertLess(len(giden), 20)

    def test_yarim_govde(self):
        for tur in (b"Content-Length: 100\r\n\r\nabc", b"Content-Length: 100\r\n\r\n",
                    b"Transfer-Encoding: chunked\r\n\r\n5\r\nab", b"Transfer-Encoding: chunked\r\n\r\n2\r\nab\r\n"):
            p = self.sunucu(lambda c, tur=tur: (c.recv(4096), c.sendall(b"HTTP/1.1 200 OK\r\n" + tur)))
            with self.assertRaises(OSError):
                bekci.http_istek(f"http://{IP}:{p}/")

    def test_govdesi_olmayan_yanit_yarim_sayilmaz(self):
        for bas in (b"HTTP/1.1 304 X\r\nContent-Length: 9\r\n\r\n", b"HTTP/1.1 200 OK\r\nContent-Length: 0\r\n\r\n",
                    b"HTTP/1.1 200 OK\r\n\r\n"):
            p = self.sunucu(lambda c, bas=bas: (c.recv(4096), c.sendall(bas)))
            self.assertEqual(bekci.http_istek(f"http://{IP}:{p}/")["govde"], b"")
        p = self.sunucu(lambda c: (c.recv(4096), c.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 9\r\n\r\n")))
        self.assertEqual(bekci.http_istek(f"http://{IP}:{p}/", yontem="HEAD")["durum"], 200)

    def test_parcali_yanit(self):
        p = self.sunucu(lambda c: (c.recv(4096), c.sendall(
            b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n3\r\nabc\r\n2\r\nde\r\n0\r\n\r\n")))
        self.assertEqual(bekci.http_istek(f"http://{IP}:{p}/")["govde"], b"abcde")

    def test_arguman_hatasi_yutulmaz(self):
        with self.assertRaises(ValueError) as e:
            bekci.http_istek(f"http://{IP}:99999/")
        self.assertNotIsInstance(e.exception, OSError)
        p = self.sunucu(lambda c: c.recv(4096))
        with self.assertRaises(ValueError):
            bekci.http_istek(f"http://{IP}:{p}/", basliklar={"X": "a\r\nb"})

    def test_cihaz_dogrula(self):
        k = {"id": "C-1"}
        for simdiki in (k, None, {"id": "C-2"}):
            with mock.patch.object(izin, "ip_cihazi", return_value=simdiki):
                if simdiki == k:
                    bekci.cihaz_dogrula("192.168.77.2", k)
                else:
                    with self.assertRaises(kapsam.KapsamHata):
                        bekci.cihaz_dogrula("192.168.77.2", k)

    def test_izin_yoksa_baglanti_acilmaz(self):
        self.dogrula.side_effect = self.host_dogrula.side_effect = kapsam.KapsamHata("yok")
        with mock.patch.object(socket, "create_connection", side_effect=AssertionError("bağlandı")):
            for is_ in (lambda: bekci.http_istek(f"http://{IP}:1/"), lambda: bekci.tls_baglan(IP, 1),
                        lambda: bekci.baglan(IP, 1)):
                with self.assertRaises(kapsam.KapsamHata):
                    is_()


if __name__ == "__main__":
    unittest.main()
