import contextlib
import http.client
import io
import os
import socket
import ssl
import threading
import time
from urllib.parse import quote, urlsplit

from . import izin, kapsam, sinir

KULLANICI_AJANI = "guvenlik-denetimi/0.4 (+bellek-extra)"
_HIZ = sinir.Hiz(10)


def cihaz_dogrula(ip: str, kayit: dict) -> None:
    if izin.ip_cihazi(ip) != kayit:
        raise kapsam.KapsamHata(f"{ip} artık bu cihaza ait değil")


class _Sayac(io.RawIOBase):
    def __init__(self, ham, kalan: int):
        self._ham, self._kalan = ham, kalan

    def readable(self):
        return True

    def readinto(self, b):
        if self._kalan <= 0:
            raise OSError("yanıt boyut sınırını aştı")
        n = self._ham.readinto(memoryview(b)[:self._kalan])
        self._kalan -= n or 0
        return n

    def close(self):
        self._ham.close()
        super().close()


def yanit_al(baglanti: http.client.HTTPConnection, yontem: str, yol: str, basliklar: dict, azami: int,
             govde: bytes | None = None) -> tuple[int, list[tuple[str, str]], bytes]:
    class Yanit(http.client.HTTPResponse):
        def __init__(self, *a, **k):
            super().__init__(*a, **k)
            self.fp = io.BufferedReader(_Sayac(self.fp.detach(), 2 * azami + 256_000))

    baglanti.response_class = Yanit
    try:
        baglanti.request(yontem, yol, body=govde, headers=basliklar)
        try:
            with baglanti.getresponse() as yanit:
                veri = yanit.read(azami)[:azami]
                if len(veri) < azami and yanit.length:
                    raise OSError("yanıt yarım kaldı")
                return yanit.status, [(k.lower(), v) for k, v in yanit.getheaders()], veri
        except ValueError as e:
            raise OSError(f"geçerli HTTP yanıtı yok ({type(e).__name__})") from None
    except http.client.HTTPException as e:
        raise OSError(f"geçerli HTTP yanıtı yok ({type(e).__name__})") from None


def _bitis(zaman: float, toplam: float | None) -> float:
    return time.monotonic() + (max(zaman * 2, 20.0) if toplam is None else toplam)


@contextlib.contextmanager
def sureli(s: socket.socket, bitis: float):
    doldu = threading.Event()
    kesici = socket.socket(fileno=os.dup(s.fileno()))

    def kes():
        doldu.set()
        with contextlib.suppress(OSError):
            kesici.shutdown(socket.SHUT_RDWR)

    sayac = threading.Timer(max(0.05, bitis - time.monotonic()), kes)
    sayac.daemon = True
    sayac.start()
    try:
        yield
    except Exception:
        if not doldu.is_set():
            raise
    finally:
        sayac.cancel()
        kesici.close()
    if doldu.is_set():
        raise TimeoutError("yanıt süre sınırında tamamlanmadı")


def baglan(host: str, port: int, seviye: str = "kesif", zaman: float = 2.0) -> socket.socket:
    izin.host_dogrula(host, port, seviye)
    _HIZ.bekle(host)
    return socket.create_connection((host, int(port)), timeout=zaman)


def port_acik_mi(host: str, port: int, seviye: str = "kesif", zaman: float = 1.0) -> bool:
    try:
        s = baglan(host, port, seviye, zaman=zaman)
    except OSError:
        return False
    s.close()
    return True


def tcp_yokla(host: str, port: int, seviye: str = "kesif", zaman: float = 0.5) -> str:
    try:
        s = baglan(host, port, seviye, zaman=zaman)
    except ConnectionRefusedError:
        return "kapali"
    except OSError:
        return "yok"
    s.close()
    return "acik"


def http_istek(url: str, seviye: str = "pasif", yontem: str = "GET",
               basliklar: dict | None = None, zaman: float = 10.0, azami_govde: int = 1_000_000,
               govde: bytes | None = None, toplam: float | None = None) -> dict:
    izin.dogrula(url, seviye)
    p = urlsplit(url)
    host = p.hostname
    port = p.port
    yol = quote((p.path or "/") + (f"?{p.query}" if p.query else ""), safe="%/:@!$&'()*+,;=?~[]|")
    if p.scheme == "https":
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        baglanti = http.client.HTTPSConnection(host, port or 443, timeout=zaman, context=ctx)
    else:
        baglanti = http.client.HTTPConnection(host, port or 80, timeout=zaman)
    b = {"User-Agent": KULLANICI_AJANI, "Accept": "*/*"}
    b.update(basliklar or {})
    _HIZ.bekle(host)
    bitis = _bitis(zaman, toplam)
    try:
        baglanti.connect()
        with sureli(baglanti.sock, bitis):
            durum, gelen, yanit_govde = yanit_al(baglanti, yontem, yol, b, azami_govde, govde=govde)
        return {"durum": durum, "basliklar": gelen, "govde": yanit_govde, "url": url}
    finally:
        baglanti.close()


def tls_baglan(host: str, port: int, seviye: str = "pasif", dogrula: bool = True,
               ctx: ssl.SSLContext | None = None, zaman: float = 8.0, toplam: float | None = None) -> dict:
    izin.host_dogrula(host, port, seviye)
    if ctx is None:
        ctx = ssl.create_default_context()
        if not dogrula:
            ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_NONE
    _HIZ.bekle(host)
    bitis = _bitis(zaman, toplam)
    ham = socket.create_connection((host, int(port)), timeout=zaman)
    try:
        with sureli(ham, bitis), ctx.wrap_socket(ham, server_hostname=host) as s:
            return {"surum": s.version(), "sertifika": s.getpeercert() or {},
                    "der": s.getpeercert(binary_form=True), "hata": ""}
    except (ssl.SSLError, ssl.CertificateError) as e:
        return {"surum": None, "sertifika": {}, "der": None, "hata": str(e)}
    finally:
        try:
            ham.close()
        except OSError:
            pass
