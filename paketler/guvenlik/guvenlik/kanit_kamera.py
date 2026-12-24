"""Açık kameranın gerçekten erişilebilir olduğunu bir kare görüntüyle kanıtlar.

Salt okunur: yalnız anonim (kimlik doğrulamasız) GET ve RTSP DESCRIBE denenir; parola denenmez,
hedefe yazılmaz, hedefte kod çalıştırılmaz. Bütün ağ çağrıları `bekci` üzerinden geçer; ffmpeg çağrısı
`araclar.calistir` kapısından yapılır. Bu modül dosyaya yazmaz; kanıt-yükü sözlüklerini döndürür.
"""

import base64
import re
import sys
from contextlib import suppress

from . import araclar, bekci

AZAMI_KARE = 2 * 1024 * 1024
AZAMI_GOVDE = 2_500_000
HTTP_YOLLAR = (
    "/snapshot.jpg",
    "/image/jpeg.cgi",
    "/cgi-bin/snapshot.cgi",
    "/ISAPI/Streaming/channels/101/picture",
    "/axis-cgi/jpg/image.cgi",
    "/onvif-http/snapshot",
    "/snap.jpg",
    "/video",
    "/mjpg",
    "/stream",
    "/video.mjpg",
    "/live.mjpg",
    "/1.jpg",
    "/tmpfs/auto.jpg",
)
RTSP_YOLLAR = (
    "/",
    "/stream1",
    "/live",
    "/h264",
    "/11",
    "/videoMain",
    "/cam/realmonitor?channel=1&subtype=0",
    "/Streaming/Channels/101",
    "/live/ch0",
)

# aracilar.calistir metin çıktısı döndürür; ikili JPEG baytları bozulmasın diye ffmpeg'i saran küçük
# Python betiği çıktıyı base64 olarak taşır. ffmpeg yine aracilar.calistir alt süreç kapısından çalışır.
_SARMALAYICI = (
    "import base64,subprocess,sys\n"
    "r=subprocess.run(sys.argv[1:],stdout=subprocess.PIPE,stderr=subprocess.DEVNULL)\n"
    "sys.stdout.write(base64.b64encode(r.stdout).decode('ascii'))\n"
)


def jpeg_mi(veri: bytes) -> bool:
    """Bayt dizisi JPEG çerçevesi mi (SOI `ffd8` ile başlar, EOI `ffd9` içerir)?"""
    return isinstance(veri, (bytes, bytearray)) and bytes(veri).startswith(b"\xff\xd8") and b"\xff\xd9" in bytes(veri)[2:]


def png_mi(veri: bytes) -> bool:
    """Bayt dizisi PNG imzasıyla mı başlıyor?"""
    return isinstance(veri, (bytes, bytearray)) and bytes(veri).startswith(b"\x89PNG\r\n\x1a\n")


def mjpeg_kare(govde: bytes) -> bytes | None:
    """Gövdedeki (tek JPEG ya da çok parçalı MJPEG akışı) ilk JPEG karesini döndürür; yoksa None."""
    if not isinstance(govde, (bytes, bytearray)):
        return None
    veri = bytes(govde)
    bas = veri.find(b"\xff\xd8")
    if bas < 0:
        return None
    son = veri.find(b"\xff\xd9", bas + 2)
    if son < 0:
        return None
    return veri[bas: son + 2]


def _kare_cikar(govde: bytes, icerik_turu: str) -> tuple[bytes, str, str] | None:
    """Gövdeden gerçek JPEG/PNG karesi çıkarır: (baytlar, uzantı, mime) ya da None."""
    if not isinstance(govde, (bytes, bytearray)) or not govde:
        return None
    veri = bytes(govde)
    if png_mi(veri):
        if len(veri) > AZAMI_KARE:
            return None
        return veri, "png", "image/png"
    # Tek JPEG, çok parçalı MJPEG akışı ya da gömülü kare: her durumda gerçek imza aranır.
    # HTML/JSON/boş gövdede `ffd8`/`ffd9` olmadığı için burada elenir; content-type tek başına yetmez.
    kare = mjpeg_kare(veri)
    if kare:
        if len(kare) > AZAMI_KARE:
            # Çerçeve sınırının ötesine taşan dolguyu at; yine büyükse geçerli kare sayma.
            kare = mjpeg_kare(kare[:AZAMI_KARE])
        if kare and len(kare) <= AZAMI_KARE:
            return kare, "jpg", "image/jpeg"
    return None


def _baslik(basliklar, ad: str) -> str:
    for k, v in basliklar or ():
        if str(k).lower() == ad:
            return str(v)
    return ""


def _http_kaniti(ip: str, port: int, sema: str, zaman_asimi: float) -> list[dict]:
    hedef = f"{ip}:{port}"
    for yol in HTTP_YOLLAR:
        url = f"{sema}://{ip}:{port}{yol}"
        try:
            yanit = bekci.http_istek(url, "kesif", zaman=zaman_asimi, azami_govde=AZAMI_GOVDE)
        except Exception:
            continue
        if not isinstance(yanit, dict):
            continue
        durum = yanit.get("durum")
        if durum != 200:
            continue
        govde = yanit.get("govde") or b""
        basliklar = yanit.get("basliklar") or []
        icerik_turu = _baslik(basliklar, "content-type")
        cikar = _kare_cikar(govde, icerik_turu.lower())
        if not cikar:
            continue
        kare, uzanti, mime = cikar
        ct_kisa = icerik_turu.split(";", 1)[0].strip().lower() or mime
        return [{
            "tur": "kamera-kare",
            "hedef": hedef,
            "aciklama": f"{hedef} adresindeki kamera kimlik doğrulaması olmadan {yol} yolundan kare görüntü verdi.",
            "ozet": f"{url}; HTTP {durum}; {ct_kisa}; {len(kare)} bayt",
            "arac": "yerlesik",
            "dosyalar": [(f"kamera-{ip}-{port}.{uzanti}", kare, mime)],
        }]
    return []


def http_kamera_kaniti(ip: str, port: int, sema: str = "http", zaman_asimi: float = 5.0) -> list[dict]:
    """Yaygın snapshot/MJPEG yollarını anonim GET ile dener; ilk gerçek karede durur."""
    try:
        return _http_kaniti(ip, int(port), sema, float(zaman_asimi))
    except Exception:
        return []


def _rtsp_yaniti(ip: str, port: int, url: str, zaman_asimi: float) -> bytes:
    istek = (
        f"DESCRIBE {url} RTSP/1.0\r\n"
        "CSeq: 1\r\n"
        "User-Agent: guvenlik-denetimi\r\n"
        "\r\n"
    ).encode("ascii", "replace")
    s = bekci.baglan(ip, port, "kesif", zaman=zaman_asimi)
    try:
        with suppress(AttributeError, OSError):
            s.settimeout(zaman_asimi)
        s.sendall(istek)
        parcalar = []
        toplam = 0
        while toplam < 65_536:
            parca = s.recv(4096)
            if not parca:
                break
            parcalar.append(parca)
            toplam += len(parca)
            if b"\r\n\r\n" in b"".join(parcalar):
                break
        return b"".join(parcalar)
    finally:
        with suppress(OSError):
            s.close()


def _stdout_bayt(cikti) -> bytes:
    """aracilar.calistir çıktısından ham bayt: bytes ise aynen, base64 metin ise çözülür."""
    if isinstance(cikti, (bytes, bytearray)):
        return bytes(cikti)
    if not isinstance(cikti, str) or not cikti.strip():
        return b""
    metin = cikti.strip()
    try:
        ham = base64.b64decode(metin, validate=True)
        if jpeg_mi(ham):
            return ham
    except Exception:
        pass
    for kodlama in ("latin-1", "utf-8"):
        try:
            return cikti.encode(kodlama)
        except UnicodeEncodeError:
            continue
    return b""


def _ffmpeg_kare(ffmpeg: str, url: str) -> bytes | None:
    argv = [sys.executable, "-c", _SARMALAYICI, ffmpeg,
            "-hide_banner", "-loglevel", "error", "-rtsp_transport", "tcp",
            "-i", url, "-frames:v", "1", "-f", "image2pipe", "-vcodec", "mjpeg", "pipe:1"]
    try:
        sonuc = araclar.calistir(argv, zaman_asimi=25)
    except Exception:
        return None
    if not isinstance(sonuc, dict):
        return None
    ham = _stdout_bayt(sonuc.get("stdout"))
    kare = mjpeg_kare(ham)
    if not kare or not jpeg_mi(kare) or len(kare) > AZAMI_KARE:
        return None
    return kare


def rtsp_kamera_kaniti(ip: str, port: int, zaman_asimi: float = 5.0, ffmpeg: str | None = None) -> list[dict]:
    """RTSP portunda anonim DESCRIBE dener; 200 ise ffmpeg ile tek JPEG kare çeker."""
    try:
        if ffmpeg is None:
            ffmpeg = araclar.bul("ffmpeg")
        if not ffmpeg:
            return []
        port = int(port)
        hedef = f"{ip}:{port}"
        for yol in RTSP_YOLLAR:
            url = f"rtsp://{ip}:{port}{yol}"
            try:
                yanit = _rtsp_yaniti(ip, port, url, float(zaman_asimi))
            except Exception:
                continue
            if not re.match(rb"RTSP/\d\.\d 200\b", yanit):
                # 401 (kimlik istiyor) ya da başka yanıt: bu yolda anonim akış yok.
                continue
            kare = _ffmpeg_kare(ffmpeg, url)
            if not kare:
                continue
            return [{
                "tur": "kamera-kare",
                "hedef": hedef,
                "aciklama": f"{hedef} adresindeki RTSP akışına kimlik doğrulaması olmadan erişilip kare görüntü alındı.",
                "ozet": f"{url}; RTSP 200; image/jpeg; {len(kare)} bayt",
                "arac": "ffmpeg",
                "dosyalar": [(f"kamera-{ip}-{port}.jpg", kare, "image/jpeg")],
            }]
    except Exception:
        return []
    return []


def _sema_sec(port: int, sema: str | None) -> str:
    if sema:
        s = str(sema).strip().lower()
        if s in ("http", "https", "rtsp"):
            return s
    if port in (554, 8554):
        return "rtsp"
    if port in (443, 8443):
        return "https"
    return "http"


def kamera_kanitlari(ip: str, portlar, zaman_asimi: float = 5.0, ffmpeg: str | None = None) -> list[dict]:
    """Açık portları sırayla dener, her portta ilk başarılı yolda durur; kanıt-yükü sözlükleri döndürür."""
    if isinstance(portlar, dict):
        girisler = [(int(p), _sema_sec(int(p), s)) for p, s in portlar.items()]
    else:
        try:
            girisler = [(int(p), _sema_sec(int(p), None)) for p in (portlar or ())]
        except (TypeError, ValueError):
            girisler = []
    try:
        cozulen = ffmpeg if ffmpeg is not None else araclar.bul("ffmpeg")
    except Exception:
        cozulen = None

    kanitlar = []
    for port, sema in girisler:
        try:
            if sema == "rtsp":
                if not cozulen:
                    continue
                parca = rtsp_kamera_kaniti(ip, port, zaman_asimi=zaman_asimi, ffmpeg=cozulen)
            else:
                parca = http_kamera_kaniti(ip, port, sema=sema, zaman_asimi=zaman_asimi)
        except Exception:
            continue
        if parca:
            kanitlar.extend(parca)
    return kanitlar
