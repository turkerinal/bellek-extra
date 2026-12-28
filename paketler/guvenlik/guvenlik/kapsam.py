"""Kapsam bekçisi: ağ ve web komutları yalnız kapsam listesindeki hedeflere gider.

Hedef türleri: dizin, url, host, ip, cidr. Özel ağlar (RFC1918, loopback, link-local, ULA) ve yerel ad
uzantıları (.local, .lan, .home.arpa, .internal, tek etiketli adlar) `--genel` istemez. Genel hedef yalnız
kullanıcı sahipliğini beyan edip `--genel` verdiğinde eklenir.

Ad çözümlemesi yapılmaz: bir alan adı yalnız aynı adla (ya da onu kapsayan URL kaydıyla) eşleşir; IP/CIDR kaydı
bir alan adını kapsamaz.
"""

import ipaddress
import json
import os
import posixpath
import re
import time
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit

from . import ayar

SEVIYELER = ("pasif", "kesif", "aktif")
AZAMI_HEDEF = 200
# Yolda kodlanmadan kalanlar. Kayıttaki yol kodludur: yeniden okununca aynı yolu vermeli. Virgül ve `*` da kodlanır,
# araçlar bunları hedef listesi ya da deneme noktası sayabilir.
YOL_ACIK = "/:@!$&'()+;="

OZEL_AGLAR = [ipaddress.ip_network(a) for a in (
    "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "127.0.0.0/8", "169.254.0.0/16",
    "::1/128", "fc00::/7", "fe80::/10",
)]
LOOPBACK = [ipaddress.ip_network("127.0.0.0/8"), ipaddress.ip_network("::1/128")]
YEREL_AD_UZANTILARI = (".local", ".lan", ".home.arpa", ".internal", ".localhost", ".home")
_ETIKET = r"[A-Za-z0-9_](?:[A-Za-z0-9_-]{0,61}[A-Za-z0-9_])?"
AD_DESENI = re.compile(rf"^(?=.{{1,253}}$){_ETIKET}(?:\.{_ETIKET})*\.?$")


class KapsamHata(Exception):
    """Kapsam bekçisinin reddi; CLI bunu çıkış kodu 2 ile bildirir."""


def seviye_sira(seviye: str) -> int:
    if seviye not in SEVIYELER:
        raise KapsamHata(f"bilinmeyen seviye: {seviye} (pasif|kesif|aktif)")
    return SEVIYELER.index(seviye)


KONTROL_KARAKTERI = re.compile(r"[\x00-\x20\x7f]")


def _kontrol(hedef: str) -> None:
    """Satır sonu, sekme, boşluk, kontrol karakteri: araçlara giden hedefte hiçbiri olamaz.

    Aksi halde `kapsam.dogrula` ilk satırı doğrulayıp araç ikinci hedefi görebilir (CRLF enjeksiyonu).
    """
    if KONTROL_KARAKTERI.search(hedef) or not hedef.isprintable():
        raise KapsamHata(f"geçersiz hedef (kontrol karakteri/boşluk): {hedef!r}")


def _ad_denetle(host: str) -> None:
    """Ad ya da IP olmayan her şey reddedilir.

    Araçlar virgülü hedef listesi sayar ("http://a,b.localhost/"); sistem çözücüsü 134744072 ya da 0x08080808
    gibi sayısal adları IP'ye çevirir.
    """
    if not AD_DESENI.fullmatch(host) or re.fullmatch(r"[0-9]+|0[xX][0-9a-fA-F]*", host.rstrip(".").rsplit(".", 1)[-1]):
        raise KapsamHata(f"geçersiz ad: {host!r} (IP adresini açık yazın, Türkçe harfli alan adının xn-- biçimini "
                         "verin)")


def _yolu_normalize(yol: str) -> str:
    """Yüzde kodunu çözer, `..`/`.`/çift eğik çizgiyi normalize eder."""
    cozulmus = unquote(yol or "/")
    normal = posixpath.normpath(cozulmus if cozulmus.startswith("/") else "/" + cozulmus)
    if normal.startswith("//"):
        normal = "/" + normal.lstrip("/")
    return normal or "/"


def hedef_coz(hedef: str) -> dict:
    """Hedef metnini türüne ayırır. Dönüş: {"tur", "deger", "host", "ip", "ag", "url"}."""
    ham = hedef or ""
    _kontrol(ham)  # baştaki/sondaki boşluk ve satır sonu da reddedilir; kırpıp kabul etmeyiz
    h = ham.strip()
    if not h:
        raise KapsamHata("boş hedef")
    if "://" in h:
        try:
            p = urlsplit(h)
        except ValueError:
            raise KapsamHata(f"geçersiz URL: {h}") from None
        if p.scheme not in ("http", "https") or not p.hostname:
            raise KapsamHata(f"geçersiz URL (yalnız http/https): {h}")
        if p.username is not None or p.password is not None or "@" in p.netloc or "\\" in p.netloc:
            raise KapsamHata(f"geçersiz URL (kullanıcı bilgisi ya da ters eğik çizgi yasak): {h}")
        try:
            port = p.port if p.port is not None else (443 if p.scheme == "https" else 80)
        except ValueError:
            raise KapsamHata(f"geçersiz port: {h}") from None
        if port == 0:
            raise KapsamHata(f"geçersiz port: {h}")
        host = p.hostname.lower().rstrip(".")
        ip = _ip_mi(host)
        if ip is None:
            _ad_denetle(host)
        yol = _yolu_normalize(p.path or "/")
        sorgu = f"?{p.query}" if p.query else ""
        return {"tur": "url", "deger": f"{p.scheme}://{_host_port(host, ip)}:{port}{quote(yol, safe=YOL_ACIK)}{sorgu}",
                "sema": p.scheme, "host": host, "port": port, "yol": yol, "sorgu": sorgu, "ip": ip}
    # Klasör yalnız yol gibi yazılınca klasördür: "8.8.8.0" adlı bir klasör, o ağı onaysız kapsama sokardı.
    if h.startswith(("/", ".", "~")):
        yol = Path(os.path.expanduser(h)).resolve()
        return {"tur": "dizin", "deger": str(yol), "yol": yol}
    if "/" in h:
        try:
            ag = ipaddress.ip_network(h, strict=False)
        except ValueError:
            raise KapsamHata(f"geçersiz CIDR: {h}") from None
        return {"tur": "cidr", "deger": str(ag), "ag": ag}
    ip = _ip_mi(h)
    if ip is not None:
        return {"tur": "ip", "deger": str(ip), "ip": ip, "host": str(ip)}
    _ad_denetle(h)
    host = h.lower().rstrip(".")
    return {"tur": "host", "deger": host, "host": host}


def _ip_mi(metin):
    if "%" in metin:  # IPv6 bölge eki serbest metindir: ::1%x,192.168.1.1
        return None
    try:
        return ipaddress.ip_address(metin.strip("[]"))
    except ValueError:
        return None


def _host_port(host, ip):
    return f"[{host}]" if ip is not None and ip.version == 6 else host


def ozel_mi(c: dict) -> bool:
    """Hedef özel ağda mı (ya da yerel bir dizin mi)?"""
    tur = c["tur"]
    if tur == "dizin":
        return True
    if tur == "cidr":
        return any(c["ag"].version == a.version and c["ag"].subnet_of(a) for a in OZEL_AGLAR)
    ip = c.get("ip")
    if ip is not None:
        return any(ip in a for a in OZEL_AGLAR)
    host = c.get("host", "")
    return host == "localhost" or "." not in host or host.endswith(YEREL_AD_UZANTILARI)


def loopback_mi(c: dict) -> bool:
    if c["tur"] == "cidr":
        return any(c["ag"].version == a.version and c["ag"].subnet_of(a) for a in LOOPBACK)
    ip = c.get("ip")
    if ip is not None:
        return any(ip in a for a in LOOPBACK)
    host = c.get("host", "")
    return host == "localhost" or host.endswith(".localhost")


def oku() -> dict:
    yol = ayar.kapsam_dosyasi()
    try:
        veri = json.loads(yol.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {"surum": 1, "hedefler": []}
    except (OSError, ValueError, RecursionError) as e:
        raise KapsamHata(f"kapsam dosyası okunamadı: {yol} ({type(e).__name__}); düzeltin ya da silin") from None
    if not isinstance(veri, dict) or not isinstance(veri.get("hedefler"), list) or not all(
            isinstance(k, dict) and isinstance(k.get("hedef"), str) and isinstance(k.get("tur"), str)
            and k.get("seviye", "pasif") in SEVIYELER for k in veri["hedefler"]):
        raise KapsamHata(f"kapsam dosyasının biçimi yanlış: {yol}; düzeltin ya da silin")
    return veri


def yaz(veri: dict):
    ayar.json_yaz(ayar.kapsam_dosyasi(), veri, 0o600)


def hazirla(hedef: str, seviye: str | None = None, notu: str = "", genel: bool = False) -> dict:
    c = hedef_coz(hedef)
    if c["tur"] == "url" and ("?" in hedef or "#" in hedef):  # eşleşme sorguya bakmaz; metin dar bir izin gösterirdi
        raise KapsamHata("kapsam URL'sinde sorgu (?) ya da parça (#) olamaz; yalnız adres ve yol verin")
    if c["tur"] != "dizin" and len(c["deger"]) > AZAMI_HEDEF:
        raise KapsamHata(f"hedef en çok {AZAMI_HEDEF} karakter olabilir")
    if c["tur"] == "url" and "\ufffd" in c["yol"]:
        raise KapsamHata("URL yolundaki yüzde kodları UTF-8 değil")
    if c["tur"] == "host" and os.path.isdir(hedef):
        raise KapsamHata(f"klasör eklemek için yolu ./{hedef} biçiminde yazın")
    ozel = ozel_mi(c)
    if seviye is None:
        seviye = "kesif" if (ozel and c["tur"] != "dizin") else "pasif"
    seviye_sira(seviye)
    if not ozel and not genel:
        raise KapsamHata(
            f"{c['deger']} genel bir hedef. Yalnız size ait ya da yazılı izniniz olan hedefleri ekleyin; "
            "sahipliği beyan etmek için --genel verin.")
    if c["tur"] == "cidr" and c["ag"].num_addresses > 65536:
        raise KapsamHata(f"{c['deger']} çok geniş (en çok /16)")
    if seviye == "aktif":
        raise KapsamHata("kapsam aktif test izni vermez: cihazı ve servisini kaydedip yetki verin "
                         "(guvenlik cihaz ekle ... --servis <url>, sonra guvenlik yetki ver)")
    if notu and not notu.isprintable():  # onay sorusunda sahte satır üretebilir
        raise KapsamHata("not satır sonu ya da görünmez karakter içeremez")
    kayit = {"hedef": c["deger"], "tur": c["tur"], "seviye": seviye, "ozel": ozel,
             "genel_beyan": bool(genel and not ozel), "not": notu or "",
             "eklendi": time.strftime("%Y-%m-%dT%H:%M:%S")}
    return kayit


def onay_gerekir(kayit: dict) -> bool:
    """Klasör ve bu makinenin kendi adresleri dışında her yeni hedef kullanıcı onayı ister."""
    return kayit["tur"] != "dizin" and not loopback_mi(hedef_coz(kayit["hedef"]))


def onay_metni(kayit: dict) -> tuple[str, str]:
    metin = [f"Hedef: {kayit['hedef']}", f"İzin: en çok {kayit['seviye']} "
             + ("(yalnız okuma)" if kayit["seviye"] == "pasif" else "(cihaz ve servis keşfi)")]
    if kayit["tur"] == "cidr":
        metin.append("Etkisi: keşif bu ağdaki bütün cihazlara, misafir ve aile telefonları dahil, bağlantı denemesi "
                     "gönderir. Port taraması yine yalnız kaydettiğiniz cihazlara yapılır.")
    else:
        metin.append("Etkisi: bundan sonra tarama istekleri bu hedefe gidebilir."
                     + (" Araçlar aynı sunucunun başka yollarına da bakabilir." if kayit["tur"] == "url" else ""))
    if kayit["genel_beyan"]:
        metin.append("Onaylarsanız bu genel adresin size ait olduğunu ya da yazılı izniniz olduğunu beyan edersiniz.")
    if kayit["not"]:
        metin.append(f"Not: {kayit['not']}")
    metin.append("Bu onay saldırgan test izni vermez.")
    return f"guvenlik: kapsama ekle: {kayit['hedef']}", "\n".join(metin)


def ekle(kayit: dict) -> dict:
    with ayar.kilit(ayar.kapsam_dosyasi()):
        veri = oku()
        veri["hedefler"] = [k for k in veri["hedefler"]
                            if (k.get("hedef"), k.get("tur")) != (kayit["hedef"], kayit["tur"])]
        veri["hedefler"].append(kayit)
        yaz(veri)
    return kayit


def sil(hedef: str) -> bool:
    try:
        deger = hedef_coz(hedef)["deger"]
    except KapsamHata:
        deger = hedef
    with ayar.kilit(ayar.kapsam_dosyasi()):
        veri = oku()
        once = len(veri["hedefler"])
        veri["hedefler"] = [k for k in veri["hedefler"] if k.get("hedef") not in (deger, hedef)]
        if len(veri["hedefler"]) == once:
            return False
        yaz(veri)
    return True


def _eslesir(kayit: dict, c: dict) -> bool:
    try:
        k = hedef_coz(kayit["hedef"])
    except (KapsamHata, KeyError):
        return False
    kt, ct = k["tur"], c["tur"]
    if kt == "dizin":
        return ct == "dizin" and (c["yol"] == k["yol"] or c["yol"].is_relative_to(k["yol"]))
    if ct == "dizin":
        return False
    if kt == "url":
        if not (ct == "url" and c["sema"] == k["sema"] and c["host"] == k["host"] and c["port"] == k["port"]):
            return False
        kok = k["yol"] if k["yol"].endswith("/") else k["yol"] + "/"
        return c["yol"] == k["yol"] or c["yol"].startswith(kok)
    if kt == "cidr":
        if ct == "cidr":
            return c["ag"].version == k["ag"].version and c["ag"].subnet_of(k["ag"])
        ip = c.get("ip")
        return ip is not None and ip in k["ag"]
    if kt == "ip":
        if ct == "cidr":
            return c["ag"].num_addresses == 1 and c["ag"].network_address == k["ip"]
        return c.get("ip") is not None and c["ip"] == k["ip"]
    if kt == "host":
        return ct in ("host", "url") and c.get("host") == k["host"]
    return False


def dogrula(hedef: str, seviye: str) -> dict:
    """Hedefe `seviye` düzeyinde gidilebilir mi? Değilse KapsamHata. Dönüş: en yüksek izinli eşleşen kayıt."""
    istenen = seviye_sira(seviye)
    c = hedef_coz(hedef)
    if seviye == "aktif":  # 0.2'den kalan "aktif" kayıtlar da izin sayılmaz
        raise KapsamHata("kapsam kaydı aktif test izni vermez")
    eslesen = [k for k in oku()["hedefler"] if _eslesir(k, c)]
    if not eslesen:
        adres = c['deger'].split('?')[0]
        raise KapsamHata(f"kapsam dışı: {c['deger']}. Önce: guvenlik kapsam ekle '{adres}' --seviye {seviye}")
    en_iyi = max(eslesen, key=lambda k: seviye_sira(k.get("seviye", "pasif")))
    if seviye_sira(en_iyi.get("seviye", "pasif")) < istenen:
        raise KapsamHata(f"{c['deger']} için izinli üst seviye {en_iyi.get('seviye')}; istenen {seviye}. "
                         f"Yükseltmek için: guvenlik kapsam ekle '{en_iyi['hedef']}' --seviye {seviye}")
    return en_iyi


def host_kapsamda(host: str, port: int | None, seviye: str = "pasif") -> bool:
    """Host+port kapsamda mı (yol gözetilmez)?

    TLS gibi port düzeyinde çalışan adımlar tek bir yola değil sunucuya bağlanır. URL kaydı varsa
    host ve port eşleşmesi yeter; kaydın izinli üst seviyesi yine uygulanır.
    """
    istenen = seviye_sira(seviye)
    aday = {"tur": "host", "deger": host, "host": host.lower().rstrip("."), "ip": _ip_mi(host)}
    for k in oku()["hedefler"]:
        try:
            kayit = hedef_coz(k["hedef"])
        except (KapsamHata, KeyError):
            continue
        if seviye_sira(k.get("seviye", "pasif")) < istenen:
            continue
        if kayit["tur"] == "url":
            if kayit["host"] == aday["host"] and (port is None or int(kayit["port"]) == int(port)):
                return True
        elif _eslesir(k, aday):
            return True
    return False


def kapsamda_mi(hedef: str, seviye: str = "pasif") -> bool:
    try:
        dogrula(hedef, seviye)
        return True
    except KapsamHata:
        return False
