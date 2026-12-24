"""Cihaz listesi: neyin taranabileceği IP ile değil cihaz kimliğiyle tutulur.

Ev ağında IP'ler el değiştirir; IP ile tutulan kapsam yarın misafirin telefonunu gösterebilir. Kayıt MAC, bu makine
("yerel") ya da kullanıcının kendi alan adıdır; IP yalnız çalışma anında komşu tablosundan (`ag.komsular()`)
çözülür ve kayda yazılmaz. Bu modül ağa çıkmaz, alt süreç çalıştırmaz. Çözülemeyen her şey None'dır.
"""

import contextlib
import hashlib
import ipaddress
import json
import os
import re
import time
import unicodedata
from datetime import datetime
from urllib.parse import urlsplit

from . import ayar, kapsam

try:
    import fcntl
except ImportError:
    fcntl = None

SINIFLAR = ("bilgisayar", "sunucu", "telefon", "modem", "iot", "diger")
SERVISLI_SINIFLAR = ("bilgisayar", "sunucu")
# Web dışı servis şemaları: her sınıftaki cihaza bildirilebilir (parola deneme, kabuk, kanıt). Varsayılan portlar.
SERVIS_PORTLARI = {"http": 80, "https": 443, "ssh": 22, "ftp": 21, "telnet": 23, "smb": 445, "rtsp": 554,
                   "vnc": 5900, "rdp": 3389}
WEB_SEMALARI = ("http", "https")
AZAMI_AD, AZAMI_NOT, AZAMI_SERVIS, AZAMI_URL = 60, 200, 20, 200
CIHAZ_HOST = "cihaz"  # mac cihazının servisinde IP'nin yerini tutar

MAC_DESENI = re.compile(
    r"[0-9a-f]{2}(?:(?::[0-9a-f]{2}){5}|(?:-[0-9a-f]{2}){5})|[0-9a-f]{4}(?:\.[0-9a-f]{4}){2}|[0-9a-f]{12}")
KIMLIK_NO_DESENI = re.compile(r"c-[0-9a-f]{8}", re.I)
# Rakamla biten adları (0x7f.1, 10.1) sistem çözücüsü IP sayabilir; genel üst alan adları harflidir.
UST_ALAN_DESENI = re.compile(r"[a-z]{2,63}|xn--[a-z0-9-]+")
# Biçim karakteri (Cf) sayılmadığı halde ekranda görünmeyenler.
GORUNMEZ = re.compile("[\u034f\u115f\u1160\u17b4\u17b5\u180b-\u180f\u2800\u3164\ufe00-\ufe0f\uffa0"
                      "\U000e0100-\U000e01ef]")


class CihazHata(Exception):
    """Geçersiz cihaz bilgisi ya da okunamayan cihaz listesi."""


# --- doğrulama ---

def _gizli_karakter(metin: str) -> bool:
    """Satır, yön ya da görünürlük oyunu yapabilecek karakter var mı? Yalnız düz boşluk serbest."""
    return bool(GORUNMEZ.search(metin)) or any(
        k != " " and unicodedata.category(k) in ("Cc", "Cf", "Cs", "Co", "Zs", "Zl", "Zp") for k in metin)


def _metin(deger, alan: str, en_az: int, en_cok: int) -> str:
    if not isinstance(deger, str):
        raise CihazHata(f"{alan} metin olmalı")
    if _gizli_karakter(deger):
        raise CihazHata(f"{alan} satır sonu, kontrol karakteri ya da görünmez karakter içeremez")
    temiz = " ".join(unicodedata.normalize("NFC", deger).split())
    if not en_az <= len(temiz) <= en_cok:
        raise CihazHata(f"{alan} {en_az}-{en_cok} karakter olmalı")
    return temiz


def _ad_anahtari(ad: str) -> str:
    """Büyük/küçük harf duyarsız karşılaştırma; Türkçe I/ı/İ/i de tek harf sayılır."""
    duz = unicodedata.normalize("NFKC", ad).replace("İ", "i").replace("ı", "i")
    return " ".join(duz.casefold().split())


def _mac(metin) -> str | None:
    """Normalleşmiş tek cihaz MAC'i; çoklu yayın, yayın, sıfır ya da MAC olmayan metin için None."""
    if not isinstance(metin, str) or not MAC_DESENI.fullmatch(metin.lower()):
        return None
    onalti = re.sub(r"[^0-9a-f]", "", metin.lower())
    if int(onalti[:2], 16) & 1 or not int(onalti, 16):
        return None
    return ":".join(onalti[i:i + 2] for i in range(0, 12, 2))


def _kimlik(metin) -> dict:
    if not isinstance(metin, str):
        raise CihazHata("kimlik metin olmalı")
    if metin.lower() == "yerel":
        return {"tur": "yerel", "deger": "yerel"}
    if MAC_DESENI.fullmatch(metin.lower()):
        mac = _mac(metin)
        if mac is None:
            raise CihazHata(f"{metin} tek bir cihazın MAC adresi değil (çoklu yayın, yayın ya da sıfır)")
        return {"tur": "mac", "deger": mac}
    if _ip(metin) is not None:
        raise CihazHata("IP adresi kimlik olamaz: IP değişir ve başka bir cihazı gösterebilir. MAC adresini verin.")
    alan = metin.lower().removesuffix(".")
    if (not kapsam.AD_DESENI.fullmatch(alan) or kapsam.ozel_mi({"tur": "host", "host": alan})
            or not UST_ALAN_DESENI.fullmatch(alan.rsplit(".", 1)[-1])):
        raise CihazHata(f"geçersiz kimlik: {metin!r}. MAC adresi, \"yerel\" ya da kendi genel alan adınız olmalı.")
    return {"tur": "alan", "deger": alan}


def _ip(metin):
    try:
        return ipaddress.ip_address(metin)
    except ValueError:
        return None


def _url_coz(url) -> dict:
    """kapsam.hedef_coz + onun geçirdiği belirsizliklerin reddi. Sunucunun bizden farklı okuyabileceği yol geçmez."""
    if not isinstance(url, str) or "://" not in url:
        raise CihazHata("servis http:// ya da https:// ile başlayan bir URL olmalı")
    try:
        c = kapsam.hedef_coz(url)
        p = urlsplit(url)
        sifir_port = p.port == 0
    except (kapsam.KapsamHata, ValueError) as h:
        raise CihazHata(f"geçersiz servis: {h}") from None
    if "@" in p.netloc:
        raise CihazHata("servis URL'sinde kullanıcı adı ya da parola olamaz")
    if sifir_port:
        raise CihazHata("geçersiz port: 0")
    yol = c["yol"]
    # Bir kez çözülmüş yolda hâlâ yüzde kodu, ters eğik çizgi ya da "..;" varsa sunucu bir üst dizine çıkabilir.
    if (_gizli_karakter(c["host"] + yol) or "\ufffd" in yol or "\\" in yol or re.search(r"%[0-9a-fA-F]{2}", yol)
            or any(parca.split(";")[0] in (".", "..") for parca in yol.split("/"))):
        raise CihazHata("servis yolu belirsiz: çift kodlama, ters eğik çizgi, '..' ya da görünmez karakter içeriyor")
    return c


def _servis_web_disi(url, kimlik: dict) -> str:
    """ssh/ftp/telnet/smb/rtsp/vnc/rdp adresini cihaz kaydına uygun biçime getirir (yol yalnız `/`)."""
    if not isinstance(url, str) or "://" not in url:
        raise CihazHata("servis bir URL olmalı (ör. ssh://cihaz:22/)")
    if "@" in url.split("://", 1)[1].split("/", 1)[0]:
        raise CihazHata("servis adresinde kullanıcı adı ya da parola olamaz")
    try:
        p = urlsplit(url)
        port = p.port if p.port is not None else SERVIS_PORTLARI[p.scheme.lower()]
    except (ValueError, KeyError) as h:
        raise CihazHata(f"geçersiz servis: {url!r}") from None
    sema = p.scheme.lower()
    if sema not in SERVIS_PORTLARI or sema in WEB_SEMALARI:
        raise CihazHata(f"desteklenmeyen servis şeması: {sema!r} ({'|'.join(sorted(SERVIS_PORTLARI))})")
    if not (1 <= int(port) <= 65535):
        raise CihazHata(f"geçersiz port: {port}")
    if p.query or p.fragment:
        raise CihazHata("servis adresinde sorgu (?) ya da parça (#) olamaz")
    host = (p.hostname or "").lower().rstrip(".")
    if not host or _gizli_karakter(host):
        raise CihazHata(f"geçersiz servis adı: {host!r}")
    ip = _ip(host)
    if ip is None:
        kapsam._ad_denetle(host)
    yol = p.path or "/"
    if _gizli_karakter(yol) or "\\" in yol or ".." in yol:
        raise CihazHata("servis adresinde görünmez ya da belirsiz yol olamaz")
    if yol not in ("/", ""):
        raise CihazHata("servis adresinde yol verilemez (yalnız / ya da boş)")
    if kimlik["tur"] == "yerel":
        c = {"tur": "ip", "ip": ip, "host": host} if ip is not None else {"tur": "host", "host": host}
        if not kapsam.loopback_mi(c):
            raise CihazHata(f"bu makinenin servisi localhost ya da 127.0.0.1 üzerinde olmalı: {host}")
        host = "127.0.0.1" if host in ("localhost", "127.0.0.1", "::1") else host
    elif kimlik["tur"] == "alan":
        if host != kimlik["deger"]:
            raise CihazHata(f"servisin adresi {kimlik['deger']} olmalı: {host}")
    else:
        if host != CIHAZ_HOST and (ip is None or kapsam.loopback_mi({"tur": "ip", "ip": ip})
                                   or not kapsam.ozel_mi({"tur": "ip", "ip": ip})):
            raise CihazHata(f"ev ağı cihazının servisi {sema}://{CIHAZ_HOST}:port/ ya da cihazın ev ağı IP'siyle "
                            f"verilmeli: {host}")
        host = CIHAZ_HOST
    servis = f"{sema}://{f'[{host}]' if ':' in host else host}:{port}/"
    if len(servis) > AZAMI_URL:
        raise CihazHata(f"servis URL'si en çok {AZAMI_URL} karakter olabilir")
    return servis


def _servis(url, kimlik: dict) -> str:
    sema = url.split("://", 1)[0].lower() if isinstance(url, str) and "://" in url else ""
    if sema and sema not in WEB_SEMALARI:
        return _servis_web_disi(url, kimlik)
    c = _url_coz(url)
    if "?" in url or "#" in url or re.search(r"[ ?#]", c["yol"]):
        raise CihazHata("servis URL'sinde sorgu (?), parça (#) ya da boşluk olamaz; yalnız adres ve yol verin")
    ip, host = c["ip"], c["host"]
    if kimlik["tur"] == "yerel":
        if not kapsam.loopback_mi(c):
            raise CihazHata(f"bu makinenin servisi localhost ya da 127.0.0.1 üzerinde olmalı: {host}")
        host = str(ip) if ip is not None else host
        if ip is None and not kapsam.AD_DESENI.fullmatch(host):
            raise CihazHata(f"geçersiz servis adı: {host}")
    elif kimlik["tur"] == "alan":
        if host != kimlik["deger"]:
            raise CihazHata(f"servisin adresi {kimlik['deger']} olmalı: {host}")
    else:
        if host != CIHAZ_HOST and (ip is None or kapsam.loopback_mi(c) or not kapsam.ozel_mi(c)):
            raise CihazHata(f"ev ağı cihazının servisi http://{CIHAZ_HOST}:port/yol ya da cihazın ev ağı IP'siyle "
                            f"verilmeli: {host}")
        host = CIHAZ_HOST
    servis = f"{c['sema']}://{f'[{host}]' if ':' in host else host}:{c['port']}{c['yol']}"
    if len(servis) > AZAMI_URL:
        raise CihazHata(f"servis URL'si en çok {AZAMI_URL} karakter olabilir")
    return servis


def servis_adi(kayit: dict, url: str) -> str:
    """Kullanıcının yazdığı servis adresinin kayıttaki biçimi (IP yerine "cihaz", açık port, düz yol)."""
    return _servis(url, kayit["kimlik"])


def _kur(ad, sinif, kimlik, servisler, notu, eklendi: str, oto: bool = False) -> dict:
    ad = _metin(ad, "ad", 1, AZAMI_AD)
    if KIMLIK_NO_DESENI.fullmatch(ad):
        raise CihazHata("ad, cihaz numarası (C-xxxxxxxx) biçiminde olamaz")
    if sinif not in SINIFLAR:
        raise CihazHata(f"bilinmeyen sınıf: {sinif!r} ({'|'.join(SINIFLAR)})")
    notu = _metin(notu, "not", 0, AZAMI_NOT)
    k = _kimlik(kimlik)
    if not isinstance(servisler, (list, tuple)):
        raise CihazHata("servisler liste olmalı")
    if servisler and sinif not in SERVISLI_SINIFLAR:
        for sira, sv in enumerate(servisler):
            if not isinstance(sv, str) or not sv.split("://", 1)[0].lower() in SERVIS_PORTLARI or \
                    sv.split("://", 1)[0].lower() in WEB_SEMALARI:
                raise CihazHata(f"{sinif} sınıfındaki cihaza yalnız web dışı servis bildirilebilir (ssh, ftp, "
                                "telnet, smb, rtsp, vnc, rdp); web servisi bu cihazlarda saldırgan teste kapalıdır")
    if len(servisler) > AZAMI_SERVIS:
        raise CihazHata(f"en çok {AZAMI_SERVIS} servis bildirilebilir")
    cid = "C-" + hashlib.sha256(f"{k['tur']}|{k['deger']}".encode("utf-8")).hexdigest()[:8]
    kayit = {"id": cid, "ad": ad, "sinif": sinif, "kimlik": k,
             "servisler": list(dict.fromkeys(_servis(s, k) for s in servisler)), "not": notu, "eklendi": eklendi}
    if oto:  # `guvenlik ev` kendi ekledi: elle eklenenlerde bu alan hiç olmaz (eski kayıtlarla aynı kalsın)
        kayit["oto"] = True
    return kayit


def _dogrula(kayit) -> dict:
    """Kaydı alanlarından yeniden kurar; birebir aynı çıkmıyorsa `hazirla`dan geçmemiş ya da değiştirilmiştir."""
    try:
        eklendi = kayit["eklendi"]
        datetime.strptime(eklendi, "%Y-%m-%dT%H:%M:%S")
        yeni = _kur(kayit["ad"], kayit["sinif"], kayit["kimlik"]["deger"], kayit["servisler"], kayit["not"], eklendi,
                    oto=bool(kayit.get("oto")))
    except (KeyError, TypeError, ValueError):
        raise CihazHata("cihaz kaydının biçimi geçersiz") from None
    if yeni != kayit:
        raise CihazHata("cihaz kaydı tutarsız: alanları doğrulanmış biçimde değil")
    return yeni


def _benzersiz(kayit: dict, digerleri: list[dict]) -> None:
    for d in digerleri:
        if d["kimlik"] == kayit["kimlik"]:
            raise CihazHata(f"bu cihaz zaten kayıtlı: {d['ad']} ({d['id']})")
        if d["id"] == kayit["id"]:
            raise CihazHata(f"cihaz numarası çakışıyor: {d['ad']} ({d['id']})")
        if _ad_anahtari(d["ad"]) == _ad_anahtari(kayit["ad"]):
            raise CihazHata(f"bu ad kullanılıyor: {d['ad']} ({d['id']})")


# --- dosya ---

def _dosya():
    return ayar.ayar_dizini() / "cihazlar.json"


def oku() -> list[dict]:
    """Kayıtlı cihazlar. Bozuk dosya boş liste sayılmaz: sonraki yazım kayıtları sessizce silerdi."""
    yol = _dosya()
    try:
        veri = json.loads(yol.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return []
    except (OSError, ValueError, RecursionError) as h:
        raise CihazHata(f"cihaz listesi okunamadı ({yol}): {h}") from None
    if not isinstance(veri, dict) or veri.get("surum") != 1 or not isinstance(veri.get("cihazlar"), list):
        raise CihazHata(f"cihaz listesinin biçimi tanınmıyor ({yol})")
    kayitlar: list[dict] = []
    for sira, ham in enumerate(veri["cihazlar"], 1):
        try:
            kayit = _dogrula(ham)
            _benzersiz(kayit, kayitlar)
        except CihazHata as h:
            raise CihazHata(f"cihaz listesi bozuk ({yol}), {sira}. kayıt: {h}") from None
        kayitlar.append(kayit)
    return kayitlar


@contextlib.contextmanager
def _kilit():
    """Oku-değiştir-yaz boyunca tek süreç; yoksa eşzamanlı iki ekleme birbirinin kaydını siler."""
    try:
        dizin = ayar.dizin_hazirla(ayar.ayar_dizini())
        fd = os.open(dizin / "cihazlar.kilit", os.O_RDWR | os.O_CREAT, 0o600)
    except OSError as h:
        raise CihazHata(f"cihaz listesi kilitlenemedi: {h}") from None
    try:
        if fcntl:
            fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def _yaz(kayitlar: list[dict]) -> None:
    try:
        ayar.json_yaz(_dosya(), {"surum": 1, "cihazlar": kayitlar})
    except OSError as h:
        raise CihazHata(f"cihaz listesi yazılamadı: {h}") from None


def hazirla(ad, sinif, kimlik: str, servisler=(), notu="", oto: bool = False) -> dict:
    """Doğrular ve kaydı kurar; YAZMAZ. Çakışma da burada görülür ki boşuna onay istenmesin."""
    kayit = _kur(ad, sinif, kimlik, servisler, notu, time.strftime("%Y-%m-%dT%H:%M:%S"), oto=oto)
    _benzersiz(kayit, oku())
    return kayit


def oto_ekle(ad: str, sinif: str, mac: str) -> dict | None:
    """`guvenlik ev` için: MAC kimliğiyle, servissiz, elle onay sormadan ekler (blanket onay bunu kapsar).
    Kimlik zaten kayıtlıysa None; ad çakışırsa sona sayı ekleyerek dener."""
    with _kilit():
        kayitlar = oku()
        if any(k["kimlik"] == {"tur": "mac", "deger": _mac(mac) or ""} for k in kayitlar):
            return None
        taban = ad
        for n in range(0, 50):
            aday = taban if n == 0 else f"{taban}-{n}"
            try:
                kayit = _kur(aday, sinif, mac, (), "", time.strftime("%Y-%m-%dT%H:%M:%S"), oto=True)
                _benzersiz(kayit, kayitlar)
            except CihazHata:
                continue
            _yaz(kayitlar + [kayit])
            return kayit
        return None


def ekle(kayit) -> dict:
    yeni = _dogrula(kayit)
    with _kilit():
        kayitlar = oku()
        _benzersiz(yeni, kayitlar)
        _yaz(kayitlar + [yeni])
    return yeni


def sil(cid) -> bool:
    with _kilit():
        kayitlar = oku()
        kalan = [k for k in kayitlar if k["id"] != cid]
        if len(kalan) == len(kayitlar):
            return False
        _yaz(kalan)
    return True


def bul(cid_ya_da_ad) -> dict | None:
    if not isinstance(cid_ya_da_ad, str):
        return None
    if KIMLIK_NO_DESENI.fullmatch(cid_ya_da_ad):
        return next((k for k in oku() if k["id"].lower() == cid_ya_da_ad.lower()), None)
    anahtar = _ad_anahtari(cid_ya_da_ad)
    return next((k for k in oku() if _ad_anahtari(k["ad"]) == anahtar), None)


# --- kullanıcıya anlatım ---

def uyarilar(kayit) -> list[str]:
    k = kayit["kimlik"]
    if k["tur"] == "mac" and int(k["deger"][:2], 16) & 2:
        return ["Bu MAC adresi rastgele üretilmiş görünüyor (telefonlardaki \"özel Wi-Fi adresi\" gibi). Değişirse "
                "cihaz tanınmaz ve taranmaz; cihazın bu ağ için sabit adres kullanmasını sağlayın."]
    return []


def onay_metni(kayit, ip: str | None = None) -> tuple[str, str]:
    kayit = _dogrula(kayit)
    k = kayit["kimlik"]
    kimlik = {"mac": f"MAC adresi {k['deger']}", "yerel": "bu makine", "alan": f"alan adı {k['deger']}"}[k["tur"]]
    satirlar = [f"Ad: {kayit['ad']}", f"Sınıf: {kayit['sinif']}", f"Kimlik: {kimlik}"]
    if k["tur"] == "mac":
        satirlar.append(f"Şu anki adresi: {ip or 'ağda görünmüyor'}")
    if kayit["servisler"]:
        satirlar += ["Web servisleri:"] + [f"- {s}" for s in kayit["servisler"]]
    else:
        satirlar.append("Web servisleri: yok")
    if kayit["not"]:
        satirlar.append(f"Not: {kayit['not']}")
    satirlar.append("")
    if k["tur"] == "alan":
        satirlar += [f"Onaylarsanız {k['deger']} alan adının ve arkasındaki sunucunun size ait olduğunu beyan "
                     "edersiniz. Size ait değilse reddedin.",
                     "Etkisi: bundan sonra bu alan adı taramaya girer."]
    else:
        satirlar.append("Etkisi: bundan sonra bu cihaz ağ taramasına girer. Cihaz size ait değilse reddedin.")
    satirlar.append("Bu onay saldırgan test izni vermez; o izin ayrıca istenir.")
    satirlar += [f"Uyarı: {u}" for u in uyarilar(kayit)]
    return f"Güvenlik taramasına cihaz ekle: {kayit['ad']}", "\n".join(satirlar)


# --- çalışma anında çözme ---

def _komsu_tablosu(komsular) -> dict:
    """ip nesnesi -> MAC. Aynı IP iki yazımla farklı MAC gösteriyorsa hangisi olduğu bilinmez: None."""
    tablo: dict = {}
    for ham_ip, ham_mac in (komsular or {}).items():
        ip, mac = _ip(ham_ip), _mac(ham_mac)
        if ip is not None:
            tablo[ip] = mac if tablo.get(ip, mac) == mac else None
    return tablo


def _kimlikle(tur: str, deger: str) -> dict | None:
    return next((k for k in oku() if k["kimlik"] == {"tur": tur, "deger": deger}), None)


def coz(ip: str, komsular: dict[str, str]) -> dict | None:
    """IP şu anda kayıtlı bir cihazınsa o kayıt; bilinmiyorsa None."""
    adres = _ip(ip) if isinstance(ip, str) else None
    if adres is None:
        return None
    if kapsam.loopback_mi({"tur": "ip", "ip": adres}):
        return _kimlikle("yerel", "yerel")
    mac = _komsu_tablosu(komsular).get(adres)
    return _kimlikle("mac", mac) if mac else None


def guncel_ip(kayit, komsular) -> list[str]:
    """Cihazın şu anki IP'leri (önce IPv4). Alan adı için boş: burada DNS sorgusu yapılmaz."""
    k = kayit["kimlik"]
    if k["tur"] == "yerel":
        return ["127.0.0.1"]
    if k["tur"] != "mac":
        return []
    ipler = [ip for ip, mac in _komsu_tablosu(komsular).items() if mac == k["deger"]]
    return [str(ip) for ip in sorted(ipler, key=lambda i: (i.version, int(i)))]


def _ayni_host(tur: str, servis_host: str, host: str) -> bool:
    """localhost, 127.0.0.1 ve ::1 aynı yerdir; app.localhost gibi adlar ayrı bir sanal sunucu olabilir."""
    if tur != "yerel":
        return True  # mac kaydı coz(), alan kaydı kimlik adı ile zaten eşleşti
    es = ("localhost", "127.0.0.1", "::1")
    return servis_host == host or (servis_host in es and host in es)


def _hedef_host(kayit: dict, url: str, komsular) -> tuple[str, int] | None:
    """Kayıtlı cihazın servis adresini çözümler: (bağlanılacak host, port) ya da None."""
    sema = url.split("://", 1)[0].lower() if isinstance(url, str) and "://" in url else ""
    if sema in WEB_SEMALARI:
        try:
            c = kapsam.hedef_coz(url)
        except (kapsam.KapsamHata, ValueError):
            return None
        k_ = kayit["kimlik"]
        if k_["tur"] == "yerel":
            return ("127.0.0.1" if c.get("ip") is not None and kapsam.loopback_mi(c) else c.get("host")), c.get("port", 0)
        if k_["tur"] == "alan":
            return c["host"], c.get("port", 0)
        return None
    try:
        p = urlsplit(url)
        host = (p.hostname or "").lower().rstrip(".")
        port = p.port if p.port is not None else SERVIS_PORTLARI.get(sema, 0)
    except ValueError:
        return None
    k_ = kayit["kimlik"]
    if k_["tur"] == "yerel":
        return "127.0.0.1" if host in ("localhost", "127.0.0.1", "::1") else host, port
    if k_["tur"] == "alan":
        return k_["deger"], port
    ip = _ip(host)
    if ip is not None and kapsam.ozel_mi({"tur": "ip", "ip": ip}) and not kapsam.loopback_mi({"tur": "ip", "ip": ip}):
        return str(ip), port
    return None


def servis_cihazi(servis: str, komsular) -> tuple[dict, str, str, int] | None:
    """Verilen servis adresi kayıtlı bir cihazın bildirilmiş servisi mi?

    Dönüş: (cihaz kaydı, kayıttaki servis, bağlanılacak host, port) ya da None. Web dışı şemalar dahil.
    """
    sema = servis.split("://", 1)[0].lower() if isinstance(servis, str) and "://" in servis else ""
    if sema in WEB_SEMALARI:
        bulunan = url_cihazi(servis, komsular)
        if bulunan is None:
            return None
        kayit, svc = bulunan
        h = _hedef_host(kayit, svc, komsular)
        if h is None:
            c = kapsam.hedef_coz(servis)
            ip = c.get("ip")
            if ip is not None:
                h = (str(ip), c["port"])
            else:
                # MAC için güncel IP
                ipler = guncel_ip(kayit, komsular)
                if not ipler:
                    return None
                h = (ipler[0], c["port"])
        return kayit, svc, h[0], h[1]
    for kayit in oku():
        try:
            norm = _servis(servis, kayit["kimlik"])
        except CihazHata:
            continue
        if norm not in kayit["servisler"]:
            continue
        h = _hedef_host(kayit, norm, komsular)
        if h is None and kayit["kimlik"]["tur"] == "mac":
            try:
                p = urlsplit(norm)
                port = p.port if p.port is not None else SERVIS_PORTLARI.get(p.scheme.lower(), 0)
            except ValueError:
                port = 0
            ipler = guncel_ip(kayit, komsular)
            if ipler and port:
                h = (ipler[0], port)
        if h is not None:
            return kayit, norm, h[0], h[1]
    return None


def url_cihazi(url: str, komsular) -> tuple[dict, str] | None:
    """URL kayıtlı bir cihazın bildirilmiş servisinin altındaysa (kayıt, kayıttaki servis), değilse None."""
    try:
        c = _url_coz(url)
    except CihazHata:
        return None
    ip = c["ip"]
    if kapsam.loopback_mi(c):
        kayit = _kimlikle("yerel", "yerel")
    elif ip is not None:
        kayit = coz(str(ip), komsular) if kapsam.ozel_mi(c) else None
    else:
        kayit = _kimlikle("alan", c["host"])
    if kayit is None:
        return None
    host = str(ip) if ip is not None else c["host"]
    uyan = []
    for servis in kayit["servisler"]:
        s = kapsam.hedef_coz(servis)
        if ((s["sema"], s["port"]) == (c["sema"], c["port"]) and _ayni_host(kayit["kimlik"]["tur"], s["host"], host)
                and (c["yol"] + "/").startswith(s["yol"].rstrip("/") + "/")):
            uyan.append((len(s["yol"]), s["host"] == host, servis))
    return (kayit, max(uyan)[2]) if uyan else None
