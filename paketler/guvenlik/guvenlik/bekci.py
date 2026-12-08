"""Ağ kapısı: paketin yerleşik bütün ağ bağlantıları buradan geçer ve önce kapsam bekçisine sorulur.

Dış araçlar ise yalnız `kapsam.dogrula` geçtikten sonra, yalnız doğrulanan hedefle çağrılır.
"""

import http.client
import socket
import ssl
from urllib.parse import urlsplit

from . import kapsam

KULLANICI_AJANI = "guvenlik-denetimi/0.1 (+bellek-extra)"


def _host_dogrula(host: str, port, seviye: str, onay: bool):
    """Host hedefi: önce tam kayıt (host/ip), olmazsa port düzeyinde URL kaydı aranır."""
    try:
        kapsam.dogrula(host, seviye, onay)
    except kapsam.KapsamHata:
        if port is None or not kapsam.host_kapsamda(host, port, seviye):
            raise
        if seviye == "aktif" and not onay:
            raise


def baglan(host: str, port: int, seviye: str = "kesif", onay: bool = False, zaman: float = 2.0) -> socket.socket:
    """Kapsam denetimli TCP bağlantısı. Kapsam dışıysa KapsamHata, bağlanamazsa OSError."""
    _host_dogrula(host, port, seviye, onay)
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


def http_istek(url: str, seviye: str = "pasif", onay: bool = False, yontem: str = "GET",
               basliklar: dict | None = None, zaman: float = 10.0, azami_govde: int = 1_000_000) -> dict:
    """Tek HTTP isteği; yönlendirme izlenmez. Dönüş: {"durum", "basliklar" (liste), "govde", "url"}."""
    kapsam.dogrula(url, seviye, onay)
    p = urlsplit(url)
    host = p.hostname
    port = p.port
    yol = (p.path or "/") + (f"?{p.query}" if p.query else "")
    if p.scheme == "https":
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE  # sertifikayı tls_denetimi ayrıca doğrular
        baglanti = http.client.HTTPSConnection(host, port or 443, timeout=zaman, context=ctx)
    else:
        baglanti = http.client.HTTPConnection(host, port or 80, timeout=zaman)
    b = {"User-Agent": KULLANICI_AJANI, "Accept": "*/*"}
    b.update(basliklar or {})
    try:
        baglanti.request(yontem, yol, headers=b)
        yanit = baglanti.getresponse()
        govde = yanit.read(azami_govde)
        return {"durum": yanit.status, "basliklar": [(k.lower(), v) for k, v in yanit.getheaders()],
                "govde": govde, "url": url}
    finally:
        baglanti.close()


def tls_baglan(host: str, port: int, seviye: str = "pasif", onay: bool = False, dogrula: bool = True,
               ctx: ssl.SSLContext | None = None, zaman: float = 8.0) -> dict:
    """TLS el sıkışması. Dönüş: {"surum", "sertifika" (dict), "der" (bytes), "hata"}."""
    _host_dogrula(host, port, seviye, onay)
    if ctx is None:
        ctx = ssl.create_default_context()
        if not dogrula:
            ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_NONE
    ham = socket.create_connection((host, int(port)), timeout=zaman)
    try:
        with ctx.wrap_socket(ham, server_hostname=host) as s:
            return {"surum": s.version(), "sertifika": s.getpeercert() or {},
                    "der": s.getpeercert(binary_form=True), "hata": ""}
    except (ssl.SSLError, ssl.CertificateError) as e:
        return {"surum": None, "sertifika": {}, "der": None, "hata": str(e)}
    finally:
        try:
            ham.close()
        except OSError:
            pass
