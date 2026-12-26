"""Telegram bağlantı katmanı: takılan el sıkışması kısa kesilir, sonraki adrese geçilir, istek yinelenmez."""
import socket
import ssl
import unittest
from unittest import mock

from yonlendirici import telegram as T

ADRESLER = [(socket.AF_INET6, socket.SOCK_STREAM, 6, "", ("::1", 443, 0, 0)),
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 443))]


class BaglantiTest(unittest.TestCase):
    def _kur(self, baglan, sar=None):
        self.soketler = []

        def soket(aile, *_a):
            s = mock.Mock(aile=aile)
            s.connect.side_effect = lambda adres: baglan(len(self.soketler), adres)
            self.soketler.append(s)
            return s
        ctx = mock.Mock()
        ctx.wrap_socket.side_effect = sar or (lambda s, server_hostname: s)
        c = T._HizliBaglanti("api.telegram.org", timeout=35, context=ssl.create_default_context())
        c._context = ctx
        for y in (mock.patch.object(T.socket, "getaddrinfo", return_value=ADRESLER),
                  mock.patch.object(T.socket, "socket", side_effect=soket),
                  mock.patch.object(T.time, "sleep")):
            y.start()
            self.addCleanup(y.stop)
        return c

    def test_takilan_adresten_digerine_gecer(self):
        def baglan(n, _adres):
            if n < 4:  # ilk üç soket takılır
                raise TimeoutError
        c = self._kur(baglan)
        c.connect()
        self.assertEqual([s.aile for s in self.soketler], [socket.AF_INET6, socket.AF_INET] * 2)
        self.assertTrue(all(s.close.called for s in self.soketler[:3]))
        self.assertIs(c.sock, self.soketler[3])
        c.sock.settimeout.assert_called_with(35)  # uzun yoklama süresi geri konur

    def test_takilan_tls_yeniden_denenir(self):
        sonuc = iter([TimeoutError(), None])

        def sar(s, server_hostname):
            e = next(sonuc)
            if e:
                raise e
            return s
        c = self._kur(lambda *_: None, sar)
        c.connect()
        self.assertEqual(len(self.soketler), 2)

    def test_hep_kopuksa_sinirli_denemeyle_hata(self):
        def baglan(*_):
            raise TimeoutError
        c = self._kur(baglan)
        with self.assertRaises(OSError):
            c.connect()
        self.assertEqual(len(self.soketler), T.BAGLANTI_TUR * 2)

    def test_sertifika_hatasi_yinelenmez(self):
        def sar(*_a, **_k):
            raise ssl.SSLCertVerificationError("x")
        c = self._kur(lambda *_: None, sar)
        with self.assertRaises(ssl.SSLCertVerificationError):
            c.connect()
        self.assertEqual(len(self.soketler), 1)

    def test_acici_hizli_baglantiyi_kullanir(self):
        self.assertTrue(any(isinstance(h, T._HizliHTTPS) for h in T._ACICI.handlers))
        self.assertEqual(sum(isinstance(h, T.urllib.request.HTTPSHandler) for h in T._ACICI.handlers), 1)


if __name__ == "__main__":
    unittest.main()
