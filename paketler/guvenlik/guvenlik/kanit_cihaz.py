"""Bilgisayar ve Android cihaz kanıtı: açık servislerin gerçekten erişilebilir olduğunu ve cihazın duruşunu
salt-okunur kanıtlarla gösterir.

Bu modül dosyaya yazmaz; kanıt kaydını çağıran `kanit.kaydet` yapar. Parola denenmez, veri değiştirilmez,
hedef çalıştırılmaz. Ağ bağlantıları yalnız `bekci.baglan` / `bekci.http_istek` üzerinden açılır.
"""

import base64
import ftplib
import hashlib
import io
import os
import re
import shlex
import socket
import struct
import tempfile
import time
import zlib
from datetime import date

from . import araclar, bekci, izin, kapsam, temiz, usb

VNC_AZAMI_GENISLIK = 1920
VNC_AZAMI_YUKSEKLIK = 1200
VNC_ZAMAN_ASIMI = 15
FTP_AZAMI_DOSYA = 64 * 1024
SMB_AZAMI_DOSYA = 64 * 1024
APK_AZAMI_OKUMA = 20 * 1024 * 1024
APK_AZAMI_KANIT = 10 * 1024 * 1024
IZINLI_YUKLEYICI = frozenset(("com.android.vending", "com.google.android.packageinstaller"))
PNG_IMZA = b"\x89PNG\r\n\x1a\n"


# ---------------------------------------------------------------------------
# Ortak küçük yardımcılar
# ---------------------------------------------------------------------------

def _kanit(tur: str, hedef: str, aciklama: str, ozet: str, arac: str, dosyalar: list) -> dict:
    return {
        "tur": tur,
        "hedef": hedef,
        "aciklama": aciklama,
        "ozet": ozet,
        "arac": arac,
        "dosyalar": [(ad, veri, mime) for ad, veri, mime in dosyalar if veri is not None],
    }


def _bayt(deger) -> bytes:
    if isinstance(deger, bytes):
        return deger
    if isinstance(deger, bytearray):
        return bytes(deger)
    if isinstance(deger, memoryview):
        return deger.tobytes()
    if isinstance(deger, str):
        try:
            return deger.encode("latin-1")
        except UnicodeEncodeError:
            return deger.encode("utf-8", "replace")
    return b""


def _metin(deger) -> str:
    if isinstance(deger, str):
        return deger
    if isinstance(deger, (bytes, bytearray, memoryview)):
        return bytes(deger).decode("utf-8", "replace")
    return ""


def _oku_tam(s: socket.socket, n: int, bitis: float) -> bytes:
    parcalar = bytearray()
    while len(parcalar) < n:
        kalan = bitis - time.monotonic()
        if kalan <= 0:
            raise TimeoutError("soket zaman aşımı")
        s.settimeout(kalan)
        parca = s.recv(n - len(parcalar))
        if not parca:
            raise EOFError("bağlantı beklenmedik biçimde kapandı")
        parcalar.extend(parca)
    return bytes(parcalar)


def _gonder(s: socket.socket, veri: bytes) -> None:
    s.sendall(veri)


# ---------------------------------------------------------------------------
# (A) Bilgisayar: VNC anonim framebuffer → PNG (saf stdlib)
# ---------------------------------------------------------------------------

def _png_yaz(width: int, height: int, rgb: bytes) -> bytes:
    """RGB (satır satır 3 bayt piksel) → PNG baytları; yalnız zlib + struct."""
    def parca(tur: bytes, veri: bytes) -> bytes:
        return struct.pack(">I", len(veri)) + tur + veri + struct.pack(">I", zlib.crc32(tur + veri) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    ham = bytearray()
    satir = width * 3
    for y in range(height):
        ham.append(0)
        ham.extend(rgb[y * satir:(y + 1) * satir])
    return PNG_IMZA + parca(b"IHDR", ihdr) + parca(b"IDAT", zlib.compress(bytes(ham), 6)) + parca(b"IEND", b"")


def vnc_kaniti(ip: str, port: int = 5900, seviye: str = "kesif", zaman_asimi: float = 5.0) -> list[dict]:
    """Anonim VNC erişimini kanıtlar: RFB el sıkışması + Raw framebuffer → `ekran.png` (veya yalnız `vnc.txt`)."""
    hedef = f"{ip}:{port}"
    s = None
    try:
        s = bekci.baglan(ip, port, seviye, zaman=zaman_asimi)
        bitis = time.monotonic() + max(zaman_asimi * 4, VNC_ZAMAN_ASIMI)

        sunucu = _oku_tam(s, 12, bitis)
        m = re.match(rb"^RFB (\d{3})\.(\d{3})\r?\n$", sunucu)
        if not m:
            return []
        buyuk, kucuk = int(m.group(1)), int(m.group(2))
        if buyuk != 3:
            return []
        sunucu_surum = f"RFB {buyuk:03d}.{kucuk:03d}"
        secilen = 8 if kucuk >= 8 else (7 if kucuk == 7 else 3)
        istemci_surum = f"RFB 003.{secilen:03d}"
        _gonder(s, (istemci_surum + "\n").encode("ascii"))

        if secilen >= 7:
            sayi = _oku_tam(s, 1, bitis)[0]
            if sayi == 0:
                return []
            turler = _oku_tam(s, sayi, bitis)
            if 1 not in turler:  # 1 = None / anonim; 2 = VNC auth (parola denenmez)
                return []
            _gonder(s, b"\x01")
            sonuc = _oku_tam(s, 4, bitis)
            if struct.unpack(">I", sonuc)[0] != 0:
                return []
        else:
            guvenlik = struct.unpack(">I", _oku_tam(s, 4, bitis))[0]
            if guvenlik != 1:
                return []

        _gonder(s, b"\x01")  # ClientInit: shared=1
        bas = _oku_tam(s, 24, bitis)
        width, height = struct.unpack(">HH", bas[:4])
        ad_uzunluk = struct.unpack(">I", bas[20:24])[0]
        if ad_uzunluk > 65536:
            return []
        ad_ham = _oku_tam(s, ad_uzunluk, bitis) if ad_uzunluk else b""
        ad = temiz.metin(ad_ham.decode("utf-8", "replace"), 200)

        metin_satirlari = [
            "VNC anonim erişim kanıtı",
            f"hedef: {hedef}",
            f"sunucu sürümü: {sunucu_surum}",
            f"istemci sürümü: {istemci_surum}",
            "güvenlik türü: 1 (None/anonim)",
            f"ekran: {width}x{height}",
            f"sunucu adı: {ad or '-'}",
        ]

        if width == 0 or height == 0 or width > VNC_AZAMI_GENISLIK or height > VNC_AZAMI_YUKSEKLIK:
            metin_satirlari.append(
                f"not: ekran {width}x{height}, güvenlik sınırı {VNC_AZAMI_GENISLIK}x{VNC_AZAMI_YUKSEKLIK}; "
                "kare alınmadı")
            veri = ("\n".join(metin_satirlari) + "\n").encode("utf-8")
            return [_kanit(
                "servis-erisimi", hedef,
                f"{hedef} VNC sunucusu anonim erişime açık ({width}x{height}, kare güvenlik sınırı nedeniyle alınmadı).",
                f"VNC anonim; {width}x{height}, kare alınmadı", "rfb",
                [("vnc.txt", veri, "text/plain")],
            )]

        # SetPixelFormat: 32-bpp little-endian true-colour, 8/8/8, shifts 16/8/0.
        pf = struct.pack(">BBBBHHHBBB3x", 32, 24, 0, 1, 255, 255, 255, 16, 8, 0)
        _gonder(s, b"\x00\x00\x00\x00" + pf)
        # SetEncodings: yalnız Raw (0).
        _gonder(s, struct.pack(">BBHi", 2, 0, 1, 0))
        # FramebufferUpdateRequest: incremental=0, tüm ekran.
        _gonder(s, struct.pack(">BBHHHH", 3, 0, 0, 0, width, height))

        rgb = bytearray(width * height * 3)
        kare_alindi = False
        for _ in range(12):
            tip = _oku_tam(s, 1, bitis)[0]
            if tip == 0:
                _oku_tam(s, 1, bitis)
                dikdortgen_sayisi = struct.unpack(">H", _oku_tam(s, 2, bitis))[0]
                if dikdortgen_sayisi > 4096:
                    return []
                for _r in range(dikdortgen_sayisi):
                    x, y, w, h, kodlama = struct.unpack(">HHHH i", _oku_tam(s, 12, bitis))
                    if kodlama != 0:
                        raise ValueError("desteklenmeyen VNC kodlaması")
                    if x + w > width or y + h > height or w == 0 or h == 0:
                        raise ValueError("geçersiz VNC dikdörtgeni")
                    ham = _oku_tam(s, w * h * 4, bitis)
                    for sy in range(h):
                        hedef_satir = ((y + sy) * width + x) * 3
                        kaynak = sy * w * 4
                        for sx in range(w):
                            b = ham[kaynak + sx * 4]
                            g = ham[kaynak + sx * 4 + 1]
                            r = ham[kaynak + sx * 4 + 2]
                            p = hedef_satir + sx * 3
                            rgb[p] = r
                            rgb[p + 1] = g
                            rgb[p + 2] = b
                kare_alindi = True
                break
            if tip == 1:  # SetColourMapEntries
                baslik = _oku_tam(s, 5, bitis)
                renk_sayisi = struct.unpack(">H", baslik[3:5])[0]
                _oku_tam(s, renk_sayisi * 6, bitis)
            elif tip == 2:  # Bell
                continue
            elif tip == 3:  # ServerCutText
                _oku_tam(s, 3, bitis)
                uzunluk = struct.unpack(">I", _oku_tam(s, 4, bitis))[0]
                if uzunluk > 1_000_000:
                    return []
                _oku_tam(s, uzunluk, bitis)
            else:
                return []

        if not kare_alindi:
            return []

        png = _png_yaz(width, height, bytes(rgb))
        metin_satirlari.append(f"kare: Raw framebuffer, {width}x{height}, {len(png)} bayt PNG")
        veri = ("\n".join(metin_satirlari) + "\n").encode("utf-8")
        return [_kanit(
            "ekran-goruntusu", hedef,
            f"{hedef} VNC sunucusu anonim erişime açık ve {width}x{height} ekran görüntüsü alındı.",
            f"VNC anonim ekran görüntüsü {width}x{height}", "rfb",
            [("ekran.png", png, "image/png"), ("vnc.txt", veri, "text/plain")],
        )]
    except kapsam.KapsamHata:
        raise
    except Exception:
        return []
    finally:
        if s is not None:
            try:
                s.close()
            except OSError:
                pass


# ---------------------------------------------------------------------------
# (A) Bilgisayar: FTP anonim
# ---------------------------------------------------------------------------

class _FTP(ftplib.FTP):
    """Bağlantı soketi `bekci.baglan` ile açılmış FTP istemcisi; yeniden soket açmaz."""

    def __init__(self, soket: socket.socket, host: str):
        super().__init__()
        self.host = host
        self.timeout = soket.gettimeout()
        self.sock = soket
        self.af = soket.family
        self.file = self.sock.makefile("r", encoding=self.encoding, newline="\r\n")
        self.welcome = self.getresp()


def _ftp_guvenli_ad(ad: str) -> bool:
    if not ad or len(ad) > 200:
        return False
    if ad in (".", "..") or ad.startswith("."):
        return False
    if any(c in ad for c in ("/", "\\", "\x00")):
        return False
    if any(ord(c) < 32 or ord(c) == 127 for c in ad):
        return False
    return True


class _FazlaBuyuk(Exception):
    pass


def _ftp_indir(ftp: ftplib.FTP, ad: str, azami: int) -> bytes | None:
    buf = bytearray()

    def parca(gelen: bytes):
        if len(buf) + len(gelen) > azami:
            raise _FazlaBuyuk()
        buf.extend(gelen)

    try:
        ftp.retrbinary("RETR " + ad, parca)
        return bytes(buf)
    except _FazlaBuyuk:
        return None


def ftp_anon_kaniti(ip: str, port: int = 21, seviye: str = "kesif", zaman_asimi: float = 5.0) -> list[dict]:
    """Anonim FTP paylaşımında dosya listesini ve en küçük küçük dosyanın örneğini kanıtlar."""
    hedef = f"{ip}:{port}"
    s = None
    ftp = None
    try:
        s = bekci.baglan(ip, port, seviye, zaman=zaman_asimi)
        ftp = _FTP(s, ip)
        try:
            ftp.login("anonymous", "anonymous@")
        except ftplib.error_perm:
            return []
        ftp.set_pasv(True)

        adlar: list[str] = []
        try:
            adlar = [x for x in ftp.nlst() if x and x not in (".", "..")]
        except ftplib.all_errors:
            satirlar: list[str] = []
            try:
                ftp.retrlines("LIST", satirlar.append)
            except ftplib.all_errors:
                return []
            for satir in satirlar:
                parcalar = satir.split()
                if parcalar:
                    adlar.append(parcalar[-1])

        liste_metni = "\n".join(temiz.metin(x, 500) for x in adlar) + ("\n" if adlar else "")
        dosyalar = [("liste.txt", liste_metni.encode("utf-8"), "text/plain")]

        guvenliler = []
        for ad in adlar:
            ad = ad.strip()
            if not _ftp_guvenli_ad(ad):
                continue
            boyut = None
            try:
                boyut = ftp.size(ad)
            except ftplib.all_errors:
                boyut = None
            guvenliler.append((boyut, ad))
        # Bilinen boyutlar içinde en küçükten başla; boyutu bilinmeyenler sona.
        guvenliler.sort(key=lambda x: (x[0] is None, x[0] if x[0] is not None else 0, x[1]))

        for boyut, ad in guvenliler[:100]:
            if boyut is not None and (boyut < 0 or boyut > FTP_AZAMI_DOSYA):
                continue
            veri = _ftp_indir(ftp, ad, FTP_AZAMI_DOSYA)
            if veri is None:
                continue
            dosyalar.append(("ornek-" + ad, veri, "application/octet-stream"))
            return [_kanit(
                "dosya-erisimi", hedef,
                f"{hedef} FTP sunucusu anonim erişime açık; {len(adlar)} ad listelendi ve '{ad}' örneği indirildi.",
                f"FTP anonim; {len(adlar)} dosya, örnek {ad}", "ftp", dosyalar,
            )]

        return [_kanit(
            "dosya-erisimi", hedef,
            f"{hedef} FTP sunucusu anonim erişime açık; {len(adlar)} ad listelendi ancak uygun küçük dosya indirilemedi.",
            f"FTP anonim; {len(adlar)} dosya listelendi", "ftp", dosyalar,
        )]
    except kapsam.KapsamHata:
        raise
    except Exception:
        return []
    finally:
        if ftp is not None:
            try:
                ftp.close()
            except Exception:
                pass
        elif s is not None:
            try:
                s.close()
            except OSError:
                pass


# ---------------------------------------------------------------------------
# (A) Bilgisayar: SMB anonim (smbclient)
# ---------------------------------------------------------------------------

def _smb_paylasimlari(metin: str) -> list[str]:
    paylasimlar = []
    for satir in metin.splitlines():
        satir = satir.strip()
        if not satir:
            continue
        if "|" in satir:
            parcalar = satir.split("|")
            if len(parcalar) >= 2 and parcalar[0].strip().lower() == "disk":
                ad = parcalar[1].strip()
                if ad and ad.upper() != "IPC$":
                    paylasimlar.append(ad)
        else:
            parcalar = satir.split()
            if len(parcalar) >= 2 and parcalar[1].lower() == "disk":
                ad = parcalar[0].strip()
                if ad and ad.upper() != "IPC$" and not set(ad) <= set("-"):
                    paylasimlar.append(ad)
    # Tekrarları sırayı koruyarak at.
    return list(dict.fromkeys(paylasimlar))


def _smb_dosya_adaylari(liste: str) -> list[tuple[str, int | None]]:
    adaylar = []
    for satir in liste.splitlines():
        if "blocks of size" in satir or "Total of" in satir or not satir.strip():
            continue
        m = re.match(r"^\s+(.+?)\s+([A-Za-z]{1,8})\s+(\d+)\s+\S+\s+\S+", satir)
        if not m:
            continue
        ad, tur_harf, boyut_s = m.group(1).strip(), m.group(2).upper(), m.group(3)
        if ad in (".", "..") or "D" in tur_harf:
            continue
        if not re.fullmatch(r"[A-Za-z0-9._-]+", ad) or ad.startswith("."):
            continue
        try:
            boyut = int(boyut_s)
        except ValueError:
            boyut = None
        adaylar.append((ad, boyut))
    return adaylar


def smb_anon_kaniti(ip: str, port: int = 445, seviye: str = "kesif", zaman_asimi: float = 15.0) -> list[dict]:
    """Anonim SMB paylaşımlarında listeleme ve küçük bir dosya indirmeyi smbclient ile kanıtlar."""
    izin.host_dogrula(ip, port, seviye)
    yol = araclar.bul("smbclient")
    if not yol:
        return []
    hedef = f"{ip}:{port}"
    sure = max(1, int(min(zaman_asimi, 30)))
    try:
        r = araclar.calistir([yol, "-N", "-L", f"//{ip}", "-g"], zaman_asimi=sure)
        if r["kod"] != 0 or not r["stdout"].strip():
            return []
        paylasimlar = _smb_paylasimlari(r["stdout"])
        if not paylasimlar:
            return []

        liste_bolumleri = []
        adaylar: list[tuple[str, str, int | None]] = []
        for paylasim in paylasimlar[:3]:
            try:
                lr = araclar.calistir([yol, "-N", f"//{ip}/{paylasim}", "-c", "ls"], zaman_asimi=sure)
            except araclar.AracHata:
                continue
            if lr["kod"] != 0 or not lr["stdout"].strip():
                continue
            liste_bolumleri.append(f"== {paylasim} ==\n{temiz.metin(lr['stdout'], 4000)}")
            for ad, boyut in _smb_dosya_adaylari(lr["stdout"]):
                if boyut is not None and (boyut < 0 or boyut > SMB_AZAMI_DOSYA):
                    continue
                adaylar.append((paylasim, ad, boyut))
            adaylar.sort(key=lambda x: (x[2] is None, x[2] if x[2] is not None else 0))

        if not liste_bolumleri:
            return []
        dosyalar = [("liste.txt", ("\n".join(liste_bolumleri) + "\n").encode("utf-8"), "text/plain")]

        indirilen = ""
        for paylasim, ad, _boyut in adaylar[:10]:
            with tempfile.TemporaryDirectory(prefix="guvenlik-smb-") as gecici:
                yerel = os.path.join(gecici, "ornek-indir")
                try:
                    gr = araclar.calistir(
                        [yol, "-N", f"//{ip}/{paylasim}", "-c", f"get {ad} {yerel}"], zaman_asimi=sure)
                except araclar.AracHata:
                    continue
                if gr["kod"] != 0 or not os.path.isfile(yerel):
                    continue
                try:
                    with open(yerel, "rb") as f:
                        veri = f.read(SMB_AZAMI_DOSYA + 1)
                except OSError:
                    continue
                if len(veri) > SMB_AZAMI_DOSYA:
                    continue
                dosyalar.append(("ornek-" + ad, veri, "application/octet-stream"))
                indirilen = ad
                break

        aciklama = (f"{hedef} SMB sunucusu anonim erişime açık; {len(liste_bolumleri)} paylaşım listelendi"
                    + (f" ve '{indirilen}' örneği indirildi." if indirilen else " ancak küçük dosya indirilemedi."))
        ozet = f"SMB anonim; {len(liste_bolumleri)} paylaşım" + (f", örnek {indirilen}" if indirilen else "")
        return [_kanit("dosya-erisimi", hedef, aciklama, ozet, "smbclient", dosyalar)]
    except kapsam.KapsamHata:
        raise
    except Exception:
        return []


# ---------------------------------------------------------------------------
# (A) Bilgisayar: açık HTTP sayfası
# ---------------------------------------------------------------------------

def http_acik_kaniti(url: str, seviye: str = "kesif", zaman_asimi: float = 5.0) -> list[dict]:
    """Açık HTTP sayfasının 200 ile erişilebilir olduğunu başlık + kısa metin kanıtıyla gösterir."""
    try:
        yanit = bekci.http_istek(url, seviye, zaman=zaman_asimi, azami_govde=200_000)
    except kapsam.KapsamHata:
        raise
    except Exception:
        return []
    if yanit.get("durum") != 200:
        return []
    ham = yanit.get("govde") or b""
    govde = _metin(ham)
    mt = re.search(r"<title[^>]*>(.*?)</title>", govde, re.IGNORECASE | re.DOTALL)
    baslik = temiz.metin(mt.group(1), 300) if mt else ""
    ilk = temiz.metin(govde[:4096], 4096)
    icerik = f"baslik: {baslik}\nurl: {temiz.metin(url, 500)}\n\n{ilk}\n"
    dosyalar = [("sayfa.txt", icerik.encode("utf-8"), "text/plain")]
    aciklama = (f"{temiz.metin(url, 300)} adresi HTTP 200 ile erişilebilir; "
                f"sayfa başlığı '{baslik or '-'}'.")
    ozet = f"HTTP 200, {len(ham)} bayt; başlık: {baslik or '-'}"
    return [_kanit("servis-erisimi", url, aciklama, ozet[:200], "yerlesik", dosyalar)]


# ---------------------------------------------------------------------------
# (B) Android: adb ile yama ve kurulu APK kanıtı
# ---------------------------------------------------------------------------

def _varsayilan_adb(serial: str):
    """adb çağrılarını `araclar.calistir` kapısından geçiren sarmalayıcı.

    İkili çıktı (`exec-out screencap/cat`) cihazda base64'e çevrilerek metin güvenli biçimde taşınır.
    """
    def calistir(argv: list[str], zaman_asimi: float = 15) -> dict:
        yol = araclar.bul("adb")
        if not yol:
            return {"kod": 127, "stdout": "", "stderr": "adb yok", "zaman_asimi": False}
        try:
            if argv and argv[0] == "exec-out" and len(argv) >= 2:
                if argv[1] == "screencap":
                    komut = "screencap -p | base64"
                elif argv[1] == "cat" and len(argv) >= 3:
                    komut = "base64 " + shlex.quote(argv[2])
                else:
                    komut = None
                if komut:
                    r = araclar.calistir([yol, "-s", serial, "shell", komut],
                                         zaman_asimi=max(1, int(zaman_asimi)))
                    if r["kod"] != 0:
                        return r
                    try:
                        veri = base64.b64decode("".join(r["stdout"].split()))
                    except Exception:
                        veri = b""
                    return {**r, "stdout": veri}
            return araclar.calistir([yol, "-s", serial, *argv], zaman_asimi=max(1, int(zaman_asimi)))
        except araclar.AracHata:
            return {"kod": 127, "stdout": "", "stderr": "adb çalıştırılamadı", "zaman_asimi": False}
    return calistir


def _adb_cagir(adb_fn, argv: list[str], zaman_asimi: float = 15):
    """adb_fn'yi çağırır; hata/olmayan sonuçta None, başarıda stdout (str ya da bytes)."""
    try:
        try:
            yanit = adb_fn(list(argv), zaman_asimi=zaman_asimi)
        except TypeError:
            yanit = adb_fn(list(argv))
    except Exception:
        return None
    if not isinstance(yanit, dict):
        return None
    if int(yanit.get("kod", 0) or 0) != 0:
        return None
    return yanit.get("stdout", "")


def _adb_metin(adb_fn, argv: list[str], zaman_asimi: float = 15) -> str:
    out = _adb_cagir(adb_fn, argv, zaman_asimi)
    return _metin(out) if out is not None else ""


def telefon_yama_kaniti(serial: str, adb_fn=None, screencap: bool = True) -> list[dict]:
    """Android cihazın model/sürüm/güvenlik yamasını ve isteğe bağlı ekran görüntüsünü kanıtlar."""
    if adb_fn is None:
        if not araclar.bul("adb"):
            return []
        adb_fn = _varsayilan_adb(serial)
    try:
        ham = _adb_metin(adb_fn, ["shell", "getprop"], 20)
        if not ham.strip():
            return []
        props = usb._getprop_ayristir(ham)
        ilgili = ("ro.product.model", "ro.build.version.release", "ro.build.version.security_patch")
        if not any(k in props for k in ilgili):
            return []
        satirlar = [f"[{k}]: [{props.get(k, '')}]" for k in ilgili if k in props]
        getprop_veri = ("\n".join(satirlar) + "\n").encode("utf-8")

        model = props.get("ro.product.model", "") or serial
        surum = props.get("ro.build.version.release", "")
        yama = (props.get("ro.build.version.security_patch", "") or "").strip()
        gun = usb._yama_eski_mi(yama) if yama else None
        eski = (not yama) or gun is None or gun > usb.YAMA_ESIK_GUN

        dosyalar = [("getprop.txt", getprop_veri, "text/plain")]
        if screencap:
            ekran = _adb_cagir(adb_fn, ["exec-out", "screencap", "-p"], 20)
            if ekran is not None:
                ekran_b = _bayt(ekran)
                if ekran_b.startswith(PNG_IMZA) and len(ekran_b) <= APK_AZAMI_OKUMA:
                    dosyalar.append(("ekran.png", ekran_b, "image/png"))

        if not yama:
            aciklama = (f"{model} cihazının güvenlik yaması boş/bilinmiyor; güvenlik yaması tarihi yok "
                        f"(Android {surum or '?'}).")
            ozet = f"Android {surum or '?'}, yama yok"
        elif eski:
            gun_metni = f"{gun} gün eski" if gun is not None else "tarih çözülemedi"
            aciklama = (f"{model} cihazının güvenlik yaması {yama} ({gun_metni}) — eşik {usb.YAMA_ESIK_GUN} günü aştığı "
                        f"için eski (Android {surum or '?'}).")
            ozet = f"Android {surum or '?'}, eski yama {yama}"
        else:
            aciklama = (f"{model} cihazının güvenlik yaması {yama} ({gun} gün önce) güncel görünüyor "
                        f"(Android {surum or '?'}).")
            ozet = f"Android {surum or '?'}, yama {yama}"

        return [_kanit("telefon-yama", f"android:{serial}", aciklama, ozet, "adb", dosyalar)]
    except kapsam.KapsamHata:
        raise
    except Exception:
        return []


def _pm_paketleri(metin: str) -> dict[str, str]:
    """`pm list packages -3 -f` → {paket: apk_yolu}."""
    sonuc = {}
    for satir in metin.splitlines():
        satir = satir.strip()
        if not satir.startswith("package:"):
            continue
        kalan = satir[len("package:"):]
        if "=" in kalan:
            yol, _, paket = kalan.rpartition("=")
        else:
            yol, paket = "", kalan
        paket = paket.strip()
        if paket:
            sonuc[paket] = yol.strip()
    return sonuc


def _pm_yukleyiciler(metin: str) -> dict[str, str]:
    """`pm list packages -3 -i` → {paket: yükleyici}."""
    sonuc = {}
    for satir in metin.splitlines():
        satir = satir.strip()
        if not satir.startswith("package:"):
            continue
        parcalar = satir[len("package:"):].strip().split()
        if not parcalar:
            continue
        paket = parcalar[0]
        yukleyici = ""
        for p in parcalar[1:]:
            if p.startswith("installer="):
                yukleyici = p[len("installer="):].strip()
                break
        sonuc[paket] = yukleyici
    return sonuc


def _erisilebilirlik_paketleri(metin: str) -> set[str]:
    sonuc = set()
    for parca in metin.replace(",", ":").split(":"):
        parca = parca.strip()
        if not parca or parca.lower() == "null":
            continue
        paket = parca.split("/")[0].strip()
        if paket:
            sonuc.add(paket)
    return sonuc


def _yonetici_paketleri(metin: str) -> set[str]:
    sonuc = set()
    for m in re.finditer(r"ComponentInfo\{([^/}\s]+)/[^}]*\}", metin):
        sonuc.add(m.group(1).strip())
    return sonuc


def kurulu_apk_kaniti(serial: str, adb_fn=None) -> list[dict]:
    """Kurulu üçüncü taraf uygulamalardaki şüpheli işaretleri ve APK sha256 örneğini kanıtlar."""
    if adb_fn is None:
        if not araclar.bul("adb"):
            return []
        adb_fn = _varsayilan_adb(serial)
    try:
        pm_f = _adb_metin(adb_fn, ["shell", "pm", "list", "packages", "-3", "-f"], 20)
        pm_i = _adb_metin(adb_fn, ["shell", "pm", "list", "packages", "-3", "-i"], 20)
        erisim = _adb_metin(adb_fn, ["shell", "settings", "get", "secure", "enabled_accessibility_services"], 15)
        politika = _adb_metin(adb_fn, ["shell", "dumpsys", "device_policy"], 20)
    except kapsam.KapsamHata:
        raise
    except Exception:
        return []

    yollar = _pm_paketleri(pm_f)
    yukleyiciler = _pm_yukleyiciler(pm_i)
    paketler = sorted(set(yollar) | set(yukleyiciler))
    if not paketler:
        return []

    erisim_pk = _erisilebilirlik_paketleri(erisim)
    yonetici_pk = _yonetici_paketleri(politika)
    for paket in paketler:
        if f"{paket}/" in politika:
            yonetici_pk.add(paket)

    nedenler: dict[str, list[str]] = {}
    for paket in paketler:
        n = []
        if paket in erisim_pk:
            n.append("etkin erişilebilirlik hizmeti (ekran/okuma erişimi)")
        if paket in yonetici_pk:
            n.append("cihaz yöneticisi (device admin)")
        yukleyici = yukleyiciler.get(paket, "")
        if yukleyici and yukleyici not in IZINLI_YUKLEYICI:
            n.append(f"mağaza dışı/bilinmeyen yükleyici ({temiz.metin(yukleyici, 100)})")
        if n:
            nedenler[paket] = n

    if not nedenler:
        return []

    envanter_satirlari = []
    for paket in paketler:
        yukleyici = yukleyiciler.get(paket, "") or "-"
        isaret = "ŞÜPHELİ: " + "; ".join(nedenler[paket]) if paket in nedenler else "temiz"
        envanter_satirlari.append(f"{paket}\tyükleyici={yukleyici}\t{isaret}")
    envanter = ("\n".join(envanter_satirlari) + "\n").encode("utf-8")

    supheli_satirlari = [f"{paket}: {'; '.join(nedenler[paket])}" for paket in sorted(nedenler)]
    supheli = ("\n".join(supheli_satirlari) + "\n").encode("utf-8")
    dosyalar = [
        ("envanter.txt", envanter, "text/plain"),
        ("supheli.txt", supheli, "text/plain"),
    ]

    for paket in sorted(nedenler):
        apk_yolu = yollar.get(paket, "")
        if not apk_yolu:
            continue
        ham = _adb_cagir(adb_fn, ["exec-out", "cat", apk_yolu], 30)
        if ham is None:
            continue
        veri = _bayt(ham)
        if not veri or len(veri) > APK_AZAMI_OKUMA:
            continue
        ozet_hex = hashlib.sha256(veri).hexdigest()
        guvenli_paket = re.sub(r"[^A-Za-z0-9._-]", "_", paket)
        sha_veri = f"{ozet_hex}  apk-{guvenli_paket}.apk\n".encode("utf-8")
        dosyalar.append((f"apk-{guvenli_paket}.sha256.txt", sha_veri, "text/plain"))
        if len(veri) <= APK_AZAMI_KANIT:
            dosyalar.append((f"apk-{guvenli_paket}.apk", veri, "application/vnd.android.package-archive"))

    supheli_liste = ", ".join(sorted(nedenler)[:5])
    aciklama = f"{serial} cihazında {len(nedenler)} şüpheli üçüncü taraf uygulama var: {supheli_liste}."
    ozet = f"{len(nedenler)} şüpheli uygulama: {supheli_liste}"
    return [_kanit("apk-kurulu", f"android:{serial}", aciklama, ozet[:200], "adb", dosyalar)]
