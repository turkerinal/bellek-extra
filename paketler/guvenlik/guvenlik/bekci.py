"""Ağ kapısı: paketin yerleşik bütün ağ bağlantıları buradan geçer ve önce izin denetimine (`izin.py`) sorulur.

Dış araçlar ise yalnız `izin` denetimi geçtikten sonra, yalnız doğrulanan hedefle çağrılır.
"""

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
_HIZ = sinir.Hiz(10)  # hedef başına saniyede istek; ev cihazlarını yormasın


def cihaz_dogrula(ip: str, kayit: dict) -> None:
    """IP hâlâ `kayit`taki cihazın mı? Değilse KapsamHata.

    Kapsamdaki ağ kaydı IP el değiştirse de izin verir; kayıtlı cihaza yönelik her istekten önce bu da sorulmalı.
    """
    if izin.ip_cihazi(ip) != kayit:
        raise kapsam.KapsamHata(f"{ip} artık bu cihaza ait değil")


class _Sayac(io.RawIOBase):
    """Soketten okunan toplam baytı sınırlar. http.client bozuk parça boyunda (-1) kendi sınırını uygulamaz."""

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
    """Açık bağlantıda tek istek. Dönüş: (durum, küçük harfli başlıklar, en çok `azami` bayt gövde).

    Başlık ve parça işaretleri dahil soketten okunan da sınırlıdır. Bozuk ya da bildirdiği uzunluktan kısa yanıt
    OSError'dur; `azami`de kesilen uzun gövde hata değildir.
    """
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
                if len(veri) < azami and yanit.length:  # kalan Content-Length: bağlantı gövde bitmeden kapandı
                    raise OSError("yanıt yarım kaldı")
                return yanit.status, [(k.lower(), v) for k, v in yanit.getheaders()], veri
        except ValueError as e:  # ör. eksi parça boyu
            raise OSError(f"geçerli HTTP yanıtı yok ({type(e).__name__})") from None
    except http.client.HTTPException as e:  # HTTP konuşmayan servis; çağıranlar bağlantı hatası sayar
        raise OSError(f"geçerli HTTP yanıtı yok ({type(e).__name__})") from None


def _bitis(zaman: float, toplam: float | None) -> float:
    return time.monotonic() + (max(zaman * 2, 20.0) if toplam is None else toplam)


@contextlib.contextmanager
def sureli(s: socket.socket, bitis: float):
    """Blok `bitis`e (time.monotonic) kadar bitmezse bağlantıyı keser; sonuç TimeoutError'dur.

    Soket zaman aşımı her okumada sıfırlanır: yanıtı bayt bayt damlatan sunucuyu tek başına durdurmaz.
    """
    doldu = threading.Event()
    # TLS sarmalı asıl soketi devralır: kesme ayrı tanıtıcıdan yapılır (SSLSocket.dup() desteklenmiyor).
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
    if doldu.is_set():  # kesilen yanıt tam sanılmasın
        raise TimeoutError("yanıt süre sınırında tamamlanmadı")


def baglan(host: str, port: int, seviye: str = "kesif", zaman: float = 2.0) -> socket.socket:
    """Kapsam denetimli TCP bağlantısı. Kapsam dışıysa KapsamHata, bağlanamazsa OSError."""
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
    """'acik' (bağlandı), 'kapali' (reddedildi: cihaz var), 'yok' (yanıt yok)."""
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
    """Tek HTTP isteği; yönlendirme izlenmez. Dönüş: {"durum", "basliklar" (liste), "govde", "url"}.

    `zaman` tek okumanın, `toplam` bütün isteğin süresidir (saniye; verilmezse en az 20 ve `zaman`ın iki katı).
    """
    izin.dogrula(url, seviye)
    p = urlsplit(url)
    host = p.hostname
    port = p.port
    # Türkçe harf ya da boşluk istek satırına ham giremez.
    yol = quote((p.path or "/") + (f"?{p.query}" if p.query else ""), safe="%/:@!$&'()*+,;=?~[]|")
    if p.scheme == "https":
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE  # sertifikayı tls_denetimi ayrıca doğrular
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
    """TLS el sıkışması; süreler `http_istek`teki gibi. Dönüş: {"surum", "sertifika" (dict), "der" (bytes), "hata"}."""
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
