"""Web görevlerinin adres kuralları: alan adı, URL, açık/yerel IP, site listesi ve finans siteleri (yalnız stdlib).

`SiteListesi` / `url_ayir`: adres kuralları. Yalnız http(s); tam alan adı ya da onun alt alanı; IP adresi, tek parçalı
ad, kullanıcı bilgisi (`iyi.com@example.com`), ters eğik çizgi ve belirsiz IDN harfleri reddedilir.
"""

from __future__ import annotations

import ipaddress
import re
import socket
import sys
import unicodedata
from urllib.parse import parse_qsl, quote, unquote, urljoin, urlsplit  # noqa: F401 — öteki modüller de kullanır

from .hatalar import SiteIzinYok

URL_TAVANI = 4096
_ETIKET = re.compile(r"[a-z0-9_](?:[a-z0-9_-]{0,61}[a-z0-9_])?\Z")
# IDNA2003 (Python) ile tarayıcıların UTS-46'sı bu harflerde ayrılır: aynı yazı iki ayrı siteye gidebilir.
_BELIRSIZ_IDN = frozenset("ßẞς\u200c\u200d")
_YEREL_SON = ("localhost", "local", "internal", "intranet", "lan", "home", "corp", "home.arpa", "onion")

# Alt alanlar kendiliğinden açıldığı için herkese ad veren bir uzantı (com.tr, github.io) listeye giremez. Stdlib'de
# genel uzantı listesi (Public Suffix List) yok; bu küçük tablo EKSİKTİR: burada olmayan bir uzantı kabul edilir.
_ULKE_IKINCI = frozenset("com net org gov gob gouv govt edu ac co mil or ne go gen sch nhs ltd plc nom ind firm".split())
_TR_IKINCI = frozenset("bel pol av dr biz info k12 kep name tel tsk tv web bbs nc".split())
_GENEL_SON = frozenset("""
github.io gitlab.io gitbook.io readthedocs.io pages.dev workers.dev r2.dev vercel.app now.sh netlify.app herokuapp.com web.app
firebaseapp.com appspot.com run.app cloudfunctions.net googleusercontent.com withgoogle.com blogspot.com wordpress.com
substack.com tumblr.com wixsite.com weebly.com webflow.io framer.app framer.website carrd.co neocities.org myshopify.com
azurewebsites.net azurestaticapps.net azureedge.net cloudapp.net windows.net core.windows.net blob.core.windows.net
web.core.windows.net trafficmanager.net amazonaws.com s3.amazonaws.com cloudfront.net elasticbeanstalk.com
onrender.com fly.dev surge.sh glitch.me repl.co replit.app replit.dev streamlit.app hf.space supabase.co deno.dev
ngrok.io ngrok.app ngrok-free.app trycloudflare.com loca.lt duckdns.org ddns.net no-ip.org hopto.org dyndns.org sytes.net
000webhostapp.com altervista.org notion.site fandom.com eu.org uk.com us.com eu.com de.com gb.net co.com
""".split())


class AdresHatasi(ValueError):
    """Adres kurala uymuyor (biçim, şema, yerel ad)."""


def alan_adi(ham: str) -> str:
    """Alan adını küçük harfli ASCII (punycode) biçime getirir; IP, yerel ad ve bozuk biçim `AdresHatasi` verir."""
    ad = str(ham or "")
    if any(c in _BELIRSIZ_IDN for c in ad):
        raise AdresHatasi("alan adında tarayıcıya göre değişen bir harf var; punycode (xn--…) yazın")
    ad = unicodedata.normalize("NFKC", ad).lower()
    if not ad.isascii():
        try:
            ad = ad.encode("idna").decode("ascii").lower()
        except UnicodeError:
            raise AdresHatasi("alan adı geçersiz") from None
    if ad.endswith("."):
        ad = ad[:-1]
    parca = ad.split(".")
    if not ad or len(ad) > 253 or not all(_ETIKET.match(p) for p in parca):
        raise AdresHatasi("alan adı geçersiz")
    # Son etiket sayıysa tarayıcı bunu IPv4 sayar (127.1, 0x7f.1, 2130706433).
    if re.fullmatch(r"\d+|0x[0-9a-f]*", parca[-1]):
        raise AdresHatasi("IP adresi kullanılamaz, alan adı yazın")
    if len(parca) < 2:
        raise AdresHatasi("tek parçalı ad (yerel ad ya da uzantı) kullanılamaz")
    if any(ad == s or ad.endswith("." + s) for s in _YEREL_SON):
        raise AdresHatasi("yerel ağ adı kullanılamaz")
    return ad


def genel_uzanti(ad: str) -> bool:
    """Ad, altında başkalarının da ad aldığı bilinen bir uzantı mı? (Eksik tablo; bilinmeyen uzantı False.)"""
    parca = ad.split(".")
    if ad in _GENEL_SON or len(parca) < 2:
        return True
    if parca[0] == "blogspot" and len(parca) <= 3:
        return True
    return len(parca) == 2 and len(parca[1]) == 2 and (parca[0] in _ULKE_IKINCI
                                                       or parca[1] == "tr" and parca[0] in _TR_IKINCI)


def _port(ham: str) -> int:
    if not re.fullmatch(r"[0-9]{1,5}", ham) or not 1 <= int(ham) <= 65535:
        raise AdresHatasi("kapı (port) geçersiz")
    return int(ham)


def url_ayir(url: str) -> tuple[str, str, int, str]:
    """(şema, alan adı, kapı, düzeltilmiş adres). Tarayıcı ile Python'un farklı okuyabileceği her biçim reddedilir."""
    ham = str(url or "").strip(" \t\r\n")
    if len(ham) > URL_TAVANI:
        raise AdresHatasi("adres çok uzun")
    if "\\" in ham or any(ord(c) <= 0x20 or ord(c) == 0x7F or unicodedata.category(c) in ("Cc", "Cf", "Zl", "Zp", "Zs")
                          for c in ham):
        raise AdresHatasi("adreste boşluk, görünmez karakter ya da ters eğik çizgi var")
    m = re.match(r"(https?)://([^/?#]*)(.*)\Z", ham, re.I)
    if not m:
        raise AdresHatasi("yalnız http:// ve https:// adresleri açılır")
    sema, yetkili, gerisi = m[1].lower(), m[2], m[3]
    if "@" in yetkili:
        raise AdresHatasi("adreste kullanıcı bilgisi (@) kullanılamaz")
    if "[" in yetkili or yetkili.count(":") > 1:
        raise AdresHatasi("IP adresi kullanılamaz, alan adı yazın")
    ad, _, kapi = yetkili.partition(":")
    host = alan_adi(ad)
    varsayilan = 443 if sema == "https" else 80
    port = _port(kapi) if kapi else varsayilan
    if not gerisi.startswith("/"):
        gerisi = "/" + gerisi
    gerisi = quote(gerisi, safe="/?#[]@!$&'()*+,;=:%-._~|{}^`\"<>")
    return sema, host, port, f"{sema}://{host}{'' if port == varsayilan else f':{port}'}{gerisi}"


_NAT64 = ipaddress.ip_network("64:ff9b::/96")


def _gomulu_v4(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> ipaddress.IPv4Address | None:
    """IPv6 içine gömülü IPv4 adresi (eşlenmiş, 6to4, NAT64); yoksa None."""
    if ip.version != 6:
        return None
    ic = ip.ipv4_mapped or ip.sixtofour
    if ic is None and ip in _NAT64:
        ic = ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)
    return ic


def ip_acik(ham: str) -> bool:
    """Adres açık internet adresi mi? Gömülü IPv4 taşıyan IPv6 biçimleri (eşlenmiş, 6to4, NAT64, Teredo) da açılır."""
    try:
        ip = ipaddress.ip_address(str(ham).partition("%")[0])
    except ValueError:
        return False
    if ip.version == 6:
        ic = _gomulu_v4(ip)
        if ic is not None:
            return ip_acik(str(ic))
        if ip.teredo or ip not in ipaddress.ip_network("2000::/3"):
            return False
    return ip.is_global and not (ip.is_multicast or ip.is_reserved or ip.is_loopback or ip.is_link_local
                                 or ip.is_private or ip.is_unspecified)


def yerel_aglar(kok: str = "/proc/net") -> list:
    """Bu makinenin doğrudan bağlı olduğu genel adresli ağlar (Linux). Ev ağındaki cihazların IPv6 adresi genel
    aralıktadır; yalnız adrese bakılsa internet sanılırdı. Çok geniş yollar (tünelin bütün interneti) ağ sayılmaz."""
    aglar = []
    try:
        with open(f"{kok}/ipv6_route", encoding="ascii") as f:
            for p in map(str.split, f):
                if int(p[1], 16) >= 48 and not int(p[4], 16):
                    aglar.append(ipaddress.IPv6Network((int(p[0], 16), int(p[1], 16)), strict=False))
    except (OSError, ValueError, IndexError):
        pass
    try:
        with open(f"{kok}/route", encoding="ascii") as f:
            for p in list(map(str.split, f))[1:]:
                hedef, maske = (int.from_bytes(bytes.fromhex(p[i]), sys.byteorder) for i in (1, 7))
                if maske.bit_count() >= 16 and not int(p[2], 16):
                    aglar.append(ipaddress.IPv4Network((hedef, maske.bit_count()), strict=False))
    except (OSError, ValueError, IndexError):
        pass
    return aglar


def ip_disari(ham: str) -> bool:
    """`ip_acik` ve bu makinenin kendi ağında değil (eşlenmiş, NAT64 ve 6to4 içine gömülü IPv4 dahil)."""
    if not ip_acik(ham):
        return False
    ip = ipaddress.ip_address(str(ham).partition("%")[0])
    adaylar = [ip]
    ic = _gomulu_v4(ip)
    if ic is not None:
        adaylar.append(ic)
    aglar = yerel_aglar()
    return not any(x in a for x in adaylar for a in aglar if a.version == x.version)


def dns_coz(host: str, port: int) -> list[tuple[str, int]]:
    """Sistem DNS'i. Dönen adresler `Vekil` tarafından denetlenir; bu işlev karar vermez."""
    bulunan = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    return list(dict.fromkeys((b[4][0], port) for b in bulunan))


class SiteListesi:
    """`["ornek.com", "ornek.org:8443"]`: her kayıt kendisini ve alt alanlarını açar. Kapı yazılmazsa yalnız 80 ve 443.
    `"*"` (kullanıcı site yazmadıysa): finans siteleri dışında her açık alan adı, yalnız 80 ve 443. Yerel ad, IP ve özel ağ
    yine kapalıdır."""

    def __init__(self, siteler):
        if isinstance(siteler, str):
            siteler = [siteler]
        siteler = list(siteler or ())
        if any(str(s).strip() == "*" for s in siteler):
            self._kayit = {"*": {80, 443}}
            return
        kayit: dict[str, set[int]] = {}
        for s in siteler or ():
            ad, _, kapi = str(s).strip().partition(":")
            try:
                if ad.startswith("*."):
                    raise AdresHatasi("alt alanlar kendiliğinden açıktır; '*.' yazmayın")
                ad = alan_adi(ad)
                if genel_uzanti(ad):
                    raise AdresHatasi(f"{ad} tek bir site değil, altında herkesin ad aldığı bir uzantı; "
                                      f"sitenin tam adını yazın (ör. ornek.{ad})")
                kayit.setdefault(ad, set()).update({_port(kapi)} if kapi else {80, 443})
            except AdresHatasi as e:
                raise AdresHatasi(f"site listesinde geçersiz kayıt {str(s)[:80]!r}: {e}") from None
        if not kayit:
            raise AdresHatasi("izinli site listesi boş; en az bir alan adı yazın")
        self._kayit = kayit

    @property
    def adlar(self) -> list[str]:
        return sorted(self._kayit)

    @property
    def kayitlar(self) -> list[str]:
        """Listeyi yeniden kurmaya yeten metin biçimi."""
        return [x for ad, kapilar in sorted(self._kayit.items())
                for x in ([ad] if {80, 443} <= kapilar else []) + [f"{ad}:{p}" for p in sorted(kapilar)
                                                                  if not ({80, 443} <= kapilar and p in (80, 443))]]

    def izinli(self, host: str, port: int) -> bool:
        try:
            host = alan_adi(host)
        except AdresHatasi:
            return False
        if "*" in self._kayit:
            return port in (80, 443) and not finans_sitesi(host)
        return any((host == ad or host.endswith("." + ad)) and port in kapilar for ad, kapilar in self._kayit.items())

    def alt_kume(self, oteki: "SiteListesi") -> bool:
        """Bu listedeki her kayıt `oteki` listenin içinde mi?"""
        if "*" in self._kayit or "*" in oteki._kayit:
            return "*" in oteki._kayit
        return all(oteki.izinli(ad, p) for ad, kapilar in self._kayit.items() for p in kapilar)


def site_dogrula(ad: str) -> str:
    """Site listesine yazılacak adı düzeltir (`Ornek.COM.` -> `ornek.com`, varsa `:kapı` kalır); uygun değilse Türkçe
    açıklamalı `SiteIzinYok`. İş kaydı oluşturulurken CLI'lar bunu çağırır; kurucu aynı kuralı yeniden uygular."""
    try:
        liste = SiteListesi([ad])
    except AdresHatasi as e:
        raise SiteIzinYok(f"{str(e)[:1].upper()}{str(e)[1:]}.") from None
    _, _, kapi = str(ad).strip().partition(":")
    return liste.adlar[0] + (f":{int(kapi)}" if kapi else "")


# Banka, yatırım ve ödeme siteleri. Liste ve sözcük kuralı EKSİKTİR (adı bunları çağrıştırmayan bir site yakalanmaz);
# asıl sınır kullanıcının yazdığı site listesidir.
_FINANS_SITE = frozenset("""
ziraatbank.com.tr isbank.com.tr garantibbva.com.tr akbank.com yapikredi.com.tr halkbank.com.tr vakifbank.com.tr
qnb.com.tr qnbfinansbank.com denizbank.com teb.com.tr ing.com.tr enpara.com kuveytturk.com.tr albaraka.com.tr
turkiyefinans.com.tr sekerbank.com.tr odeabank.com.tr hsbc.com.tr fibabanka.com.tr papara.com ininal.com tosla.com
midas.com.tr getmidas.com matriksdata.com gedik.com infoyatirim.com osmanlimenkul.com.tr a1capital.com.tr
btcturk.com paribu.com binance.com binance.tr coinbase.com kraken.com okx.com bybit.com kucoin.com bitget.com
paypal.com stripe.com wise.com revolut.com iyzico.com payoneer.com skrill.com interactivebrokers.com etoro.com
robinhood.com fidelity.com schwab.com vanguard.com chase.com wellsfargo.com citi.com
""".split())
_FINANS_SOZ = re.compile(r"bank|menkul|yatirim|broker|kripto|crypto|bitcoin|forex|kambiyo")


def finans_sitesi(host: str) -> bool:
    return bool(any(host == s or host.endswith("." + s) for s in _FINANS_SITE) or _FINANS_SOZ.search(host))
