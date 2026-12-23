"""Kayıtlı ev ağı cihazında salt okunur zayıf ayar denetimi: yönetim paneli, fabrika parolası riski, SSH, UPnP, SMB/FTP.

Parola denenmez, ayar değiştirilmez. Bütün bağlantılar `bekci`den geçer; UDP (SSDP) de aynı izin ve hız denetimini
kullanır. Her istekten önce IP'nin hâlâ aynı cihazda olduğuna bakılır. Cihazın yanıtı düşmanca sayılır: her okumanın
boyutu ve toplam süresi, cihaz başına istek sayısı sınırlıdır. Bakılamayan her "ip:port" `yanitsiz` listesine yazılır;
böylece eski bulgu düzelmiş sayılmaz.
"""

import codecs
import contextlib
import html
import http.client
import ipaddress
import re
import socket
import ssl
import struct
import time
import xml.etree.ElementTree as ET
import zlib
from datetime import datetime, timezone
from urllib.parse import quote, urljoin, urlsplit

from . import bekci, bulgu, izin, kapsam, web

AZAMI_ISTEK = 120          # cihaz başına; 64 UPnP kaydı da buna dahil
AZAMI_SURE = 90.0          # cihaz başına toplam saniye
ISTEK_SURESI = 8.0         # tek isteğin toplam süresi (yavaş damlayan yanıt dahil)
AZAMI_GOVDE = 200_000
AZAMI_XML = 256_000
AZAMI_OGE = 5000           # XML'deki '<' sayısı
AZAMI_HIZMET = 20          # UPnP tanımında bakılacak hizmet
AZAMI_CERCEVE = 4          # port başına izlenecek çerçeve/yenileme sayfası
AZAMI_YONLENDIRME = 64     # okunacak UPnP port kaydı
SSDP_PORT = 1900
SSDP_BEKLEME = 1.5         # iki denemenin her biri

WEB_PORTLARI = {80: "http", 81: "http", 3000: "http", 8000: "http", 8008: "http", 8080: "http", 8081: "http",
                8888: "http", 9000: "http", 443: "https", 8443: "https"}
# Sertifika sunması beklenen web dışı portlar.
TLS_PORTLARI = {465, 636, 853, 990, 992, 993, 995, 5061, 5986, 8883}
TLS_SERVISI = re.compile(r"ssl|tls|^(?:smtps|imaps|pop3s|ldaps|ftps|sips|ircs|telnets)$")
UPNP_PORTLARI = (1900, 5000, *range(49152, 49158))
ESKI_TOPLU_HEDEF = "kayitli-cihazlar"  # önceki sürümün bütün cihazları tarayan koşuda kimliğe yazdığı hedef
UPNP_YOLLARI = ("/rootDesc.xml", "/gatedesc.xml", "/igd.xml", "/description.xml")
# İçeride bu portlara giden yönlendirme internete uzak yönetim ya da veri servisi açar; 0 bütün portlar demektir.
HASSAS_PORTLAR = {0, 21, 22, 23, 139, 445, 2375, 3306, 3389, 5432, 5900, 6379, 8291, 9200, 27017}

MARKALAR = [(ad, re.compile(desen, re.I)) for ad, desen in (
    ("TP-Link", r"\btp-?link\b|\barcher [a-z]*\d"),
    ("Huawei", r"\bhuawei\b|\bechoLife\b|\bHG\d{3,4}|\bEG8\d{3}"),
    ("ZTE", r"\bzte\b|\bzxhn\b|\bzxv10\b"),
    ("Keenetic", r"\bkeenetic\b"),
    ("Zyxel", r"\bzyxel\b|\bVMG\d{4}"),
    ("ASUS", r"\basus(?:tek|wrt)?\b|\bRT-A[CX]\d"),
    ("D-Link", r"\bd-link\b|\bDIR-\d{3}|\bDSL-\d{4}"),
    ("MikroTik", r"\bmikrotik\b|\brouteros\b|\bwebfig\b"),
    ("Ubiquiti", r"\bubiquiti\b|\bubnt\b|\bunifi\b|\bedgeos\b|\bairos\b"),
    ("Hikvision", r"\bhikvision\b|\bdnvrs-webs\b"),
    ("Dahua", r"\bdahua\b|\bDH-IPC"),
    ("Tenda", r"\btenda\b"),
    ("Netgear", r"\bnetgear\b"),
    ("AirTies", r"\bairties\b"),
    ("Arcadyan", r"\barcadyan\b"),
    ("Sagemcom", r"\bsagemcom\b"),
    ("Technicolor", r"\btechnicolor\b"),
    ("FiberHome", r"\bfiberhome\b"),
    ("Xiaomi", r"\bmiwifi\b|\bxiaomi\b"),
    ("Linksys", r"\blinksys\b"),
    ("Synology", r"\bsynology\b|\bdiskstation\b"),
    ("QNAP", r"\bqnap\b"),
    ("HP yazıcı", r"\bhp http server\b|\b(?:laserjet|officejet|deskjet)\b"),
    ("Brother yazıcı", r"\bbrother\b"),
    ("Epson yazıcı", r"\bepson\b"),
    ("Canon yazıcı", r"\bcanon\b"),
    ("Xerox yazıcı", r"\bxerox\b"),
    ("Kyocera yazıcı", r"\bkyocera\b"),
    ("Lexmark yazıcı", r"\blexmark\b"),
    ("Ricoh yazıcı", r"\bricoh\b"),
    ("ISS modemi", r"\bttnet\b|\bt[üu]rk ?telekom\b|\bsuperonline\b|\bturknet\b|\bkablonet\b"),
)]
# Model kısaltması (HG8245H, R7000). Seri numarası ve MAC benzeri diziler alınmaz.
MODEL = re.compile(r"(?<![\w/:-])(?!S/?N|HTTP|TLS|ISO|UTF)[A-Z]{1,4}-?\d{2,5}[A-Z]{0,3}\d?(?![\w:]|-[0-9A-F]{2}\b)")

# Yalnız ekranda görünen metinde aranır; betik içindeki çeviri tabloları yanlış alarm verirdi.
YONETIM_ISARETLERI = [(ad, re.compile(desen, re.I)) for ad, desen in (
    ("kablosuz ayarı", r"wireless (?:settings|setup|security)|wi-?fi settings|kablosuz (?:ayar|güvenli)"),
    ("DHCP", r"dhcp (?:server|settings|clients?)|dhcp (?:sunucu|ayar)"),
    ("port yönlendirme", r"port forwarding|virtual servers?|port yönlendirme|sanal sunucu"),
    ("yazılım güncelleme", r"firmware (?:upgrade|update)|(?:donanım )?yazılım(?:ı|ını)? (?:güncelle|yükselt)"),
    ("yeniden başlatma", r"\breboot\b|restart (?:device|router)|yeniden başlat"),
    ("WAN", r"\bwan (?:ip|settings|status|setup|interface|ayar|durum)"),
    ("fabrika ayarı", r"factory (?:reset|defaults?)|restore defaults|fabrika ayar"),
    ("MAC süzgeci", r"mac (?:address )?filter|mac (?:adres )?filtre"),
    ("sistem günlüğü", r"system log|sistem (?:günlüğü|kayıtları)"),
    ("ağ ayarı", r"network (?:settings|configuration)|ağ ayarları"),
)]
GIRIS = re.compile(r"password|passwd|parola|[şs]ifre|log[ -]?in\b|sign[ -]?in\b|logon|oturum|giri[şs]|\bauth(?!or)",
                   re.I)
# Parola alanı ya da giriş formu. Yalnız "Change Password" gibi bir sözcük giriş istendiğini göstermez.
GIRIS_ALANI = re.compile(
    r"type\s{0,5}[=:]\s{0,5}[\"'\\]{0,2}password|<form[^<>]{0,300}(?:action|name|id)\s{0,5}=\s{0,5}[\"']?"
    r"[^\"'\s<>]{0,100}(?:log[-_]?[io]n|sign[-_]?in|\bauth|giris)", re.I)
CERCEVE = re.compile(r"<(i?frame)\b[^<>]{0,300}?\ssrc\s{0,5}=\s{0,5}[\"']?([^\"'\s<>]{1,300})", re.I)
YENILEME = re.compile(r"<meta\b(?=[^<>]{0,300}http-equiv\s{0,5}=\s{0,5}[\"']?refresh)[^<>]{0,300}?\burl\s{0,5}=\s{0,5}"
                      r"[\"']?([^\"'\s<>]{1,300})", re.I)
DENETIM_OGESI = re.compile(r"<(?:form|input|select|button)\b", re.I)
VARSAYILAN_KULLANILIYOR = re.compile(
    r"(?:\byou are|\byou're|\bdevice is|\brouter is|\bcurrently|\bstill) (?:currently |still )?"
    r"using (?:the |a )?(?:factory )?default (?:admin(?:istrator)? |login )?(?:password|credentials)"
    r"|default (?:admin(?:istrator)? |login )?password (?:is (?:still )?(?:in use|being used)|has not been changed)"
    r"|varsayılan (?:yönetici )?(?:parola|şifre)(?:yı|sı|niz|nız|sını)? (?:hâlâ |halen )?"
    r"(?:kullanılıyor|kullanılmaktadır|kullanıyorsunuz|değiştirilmemiş)\b", re.I)
PAROLA_YOK = re.compile(r"\bno password (?:is )?(?:currently )?set\b|\bthere is no password set\b"
                        r"|\b(?:parola|şifre) (?:belirlenmemiş|ayarlanmamış)\b", re.I)
# Aynı cümlede bunlar varsa metin durum bildirmiyor, genel uyarıdır.
KOSUL_ONCE = re.compile(r"\b(?:if|when|whether|unless|while|in case|avoid|never|don'?t|not|eğer|şayet)\b", re.I)
KOSUL_SONRA = re.compile(r"\s*(?:ise\b|mu\b|olabilir|[^.!?|]{0,80}\?)", re.I)
ILK_KURULUM = re.compile(
    r"\b(?:initial|first[- ]time) (?:setup|configuration)\b(?!\s*(?:guide|manual|help|video|instructions|faq)\b)"
    r"|\bilk kurulum\b(?!\s*(?:kılavuz|rehber|yardım|video))|\bkurulum sihirbazı", re.I)
PAROLA_OLUSTUR = re.compile(
    r"\b(?:create|choose|set) (?:an?|the|your) (?:new )?(?:admin(?:istrator)?|router|login) password\b"
    r"(?!\s+(?:regularly|periodically|often|frequently))|\byönetici (?:parolası|şifresi) (?:oluştur|belirle)", re.I)
# Giriş sayfası da kurulum sayfası da parola alanı taşır; ayıran yeni parola formu ve giriş düğmesidir.
PAROLA_ALANI = re.compile(r"<input\b[^<>]{0,300}?\btype\s{0,5}=\s{0,5}[\"']?password", re.I)
YENI_PAROLA = re.compile(r"new-password|\b(?:new|confirm|repeat|re-?type|re-?enter)[ _-]?(?:the |your )?(?:new )?passw"
                         r"|yeni (?:parola|şifre)|(?:parola|şifre)(?:yı|nızı)? (?:tekrar|yeniden|doğrula|onayla)", re.I)
GIRIS_DUGMESI = re.compile(r"\b(?:log|sign)[ -]?in\b|\blogon\b|\bgiriş(?: yap)?\b|\boturum aç", re.I)
GIRIS_DEGERI = re.compile(r"\bvalue\s{0,5}=\s{0,5}[\"']?\s{0,5}(?:(?:log|sign)[ -]?in|logon|giriş|oturum aç)", re.I)
# "Default Name:admin Password:1234" gibi: cihaz fabrika parolasını kendisi gösteriyor. Değer kanıta yazılmaz.
# Değer aynı bölümde olmalı; boş etiket, sonraki alanın adı ve "etikete bakın" yönlendirmesi değer değildir.
FABRIKA_PAROLASI_ACIK = re.compile(
    r"(?:default|varsayılan)[^<>|\n]{0,40}(?:password|parola|şifre)\s*[:=]\s*"
    r"(?!(?:see|on|in|at|is|the|your|this|please|refer|check|look|printed|located|written|found|same|bkz|bak\w*|"
    r"etiket\w*|kutu\w*|cihaz\w*|modem\w*|ürün\w*|arka\w*|alt\w*)\b"
    r"|[^|]{0,80}?\b(?:label|sticker|etiket\w*|manual|kılavuz\w*|serial|seri no)\b|[^\s|]*[:=])[^\s<>|\"'*(\[-]", re.I)
PAROLA_SOZU = re.compile(r"passw|parola|[şs]ifre|\bpwd\b|\bpin\b|\buser", re.I)

# Yalnız sürümü tek başına yeterli olanlar; CVE tahmini yapılmaz.
ESKI_YAZILIM = [(re.compile(desen, re.I), kural, ciddiyet, ad) for desen, kural, ciddiyet, ad in (
    (r"\bopenssh[_ ][1-6]\.\d", "eski-openssh", "dusuk", "OpenSSH 7.0 öncesi (2015 öncesi)"),
    (r"\bdropbear(?: sshd)?[_ ]0\.\d", "eski-dropbear", "orta", "Dropbear 0.x (2011 öncesi)"),
    (r"\bdropbear(?: sshd)?[_ ]201[0-5]\.", "eski-dropbear", "dusuk", "Dropbear 2016 öncesi"),
    (r"\bboa(?: httpd)?[/ ]0\.", "eski-boa", "orta", "Boa web sunucusu (2005'ten beri geliştirilmiyor)"),
    (r"\bmicrosoft[- ]iis(?:/| httpd )[1-7]\.", "eski-iis", "orta", "IIS 7.5 ve öncesi (destek bitti)"),
    (r"\bapache(?: httpd)?[/ ](?:1\.|2\.[0-2](?!\d))", "eski-apache", "dusuk", "Apache 2.2 ve öncesi (destek bitti)"),
)]
_BOLUM = re.compile(r"</?(?:p|div|h[1-6]|li|t[dhr]|title|form)\b[^<>]*>", re.I)
_XMLNS = re.compile(r"xmlns(?::[\w.-]{1,50})?\s{0,5}=\s{0,5}(?:\"[^\"<]{0,200}\"|'[^'<]{0,200}')")
_SECENEK = re.compile(r"<(script|style)\b|<!--", re.I)
_GORUNMEYEN = re.compile(r"<(script|style|noscript)\b|<!--", re.I)  # noscript betik çalışan tarayıcıda gösterilmez
_BASLIK = re.compile(r"<title\b[^<>]*>([^<]*)", re.I)
# Yalnız metin kodlamaları: cihazın yazdığı ad `zip`, `utf-7` ya da `punycode` gibi bir çözücüyü çalıştıramaz.
KODLAMALAR = {"utf-8", "iso8859-1", "iso8859-2", "iso8859-9", "iso8859-15", "cp1250", "cp1252", "cp1254", "ascii",
              "gb2312", "gbk", "gb18030", "big5", "shift_jis", "euc_jp", "euc_kr"}


class _Sinir(Exception):
    """Cihaz başına istek ya da süre sınırı doldu."""


def _sayfa_metni(y: dict) -> str:
    """Gövdeyi metne çevirir: UTF-8, değilse sayfanın bildirdiği kodlama, o da yoksa Windows Türkçesi."""
    govde = y["govde"]
    if govde[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return govde.decode("utf-16", errors="replace")
    try:
        return govde.decode("utf-8-sig")
    except UnicodeDecodeError as e:
        if e.start >= len(govde) - 3:  # boyut sınırı son harfi böldü
            return govde.decode("utf-8-sig", errors="replace")
    tur = " ".join(_baslik(y, "content-type"))[:200].encode("latin-1", "replace")
    m = re.search(rb"charset\s{0,5}=\s{0,5}[\"']?([\w.:-]{1,40})", tur + b" " + govde[:4096], re.I)
    ad = "cp1254"
    with contextlib.suppress(LookupError, ValueError):
        bildirilen = codecs.lookup(m[1].decode("ascii")).name if m else ""
        ad = bildirilen if bildirilen in KODLAMALAR else ad
    return govde.decode(ad, errors="replace")


def _betiksiz(html: str, desen: re.Pattern = _SECENEK) -> str:
    """Betik, stil ve yorum olmadan HTML. Kapanmayan öğeden sonrası atılır; süre girdiyle doğrusaldır."""
    parca, yer = [], 0
    while m := desen.search(html, yer):
        parca.append(html[yer:m.start()])
        kapanis = re.compile(rf"</{m[1]}[^<>]*>" if m[1] else "-->", re.I).search(html, m.end())
        if not kapanis:
            yer = len(html)
            break
        yer = kapanis.end()
    parca.append(html[yer:])
    return " ".join(parca)


def _gorunur(sayfa: str) -> str:
    """Ekranda görünen metin; bölüm sınırı `|` olur. HTML varlıkları etiketler ayıklandıktan sonra çözülür."""
    metin = re.sub(r"<[^<>]*>", " ", _BOLUM.sub(" | ", _betiksiz(sayfa, _GORUNMEYEN)))
    return re.sub(r"\s+", " ", html.unescape(metin))


def _betikle_ciziliyor(sayfa: str) -> bool:
    """Betiği olan ama başlığından başka metni, çerçevesi ve yenilemesi olmayan sayfa: içinde ne olduğu görülmez."""
    return bool(re.search(r"<script\b", sayfa, re.I)) and not CERCEVE.search(sayfa) and not YENILEME.search(
        sayfa) and not re.sub(r"[\s|]", "", _gorunur(_BASLIK.sub(" ", sayfa)))


def _bildiriyor(desen: re.Pattern, metin: str) -> bool:
    """Desen, koşul ya da soru olmayan bir cümlede geçiyor mu?"""
    for m in desen.finditer(metin):
        once = re.split(r"[.!?|]", metin[max(0, m.start() - 150):m.start()])[-1]
        if not KOSUL_ONCE.search(once) and not KOSUL_SONRA.match(metin, m.end()):
            return True
    return False


def _gevsek_tls(eski: bool = False) -> ssl.SSLContext:
    """Eski cihazı da okuyabilen TLS ayarı; `eski` yalnız TLS 1.0/1.1 dener."""
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    ctx.minimum_version = ssl.TLSVersion.TLSv1
    if eski:
        ctx.maximum_version = ssl.TLSVersion.TLSv1_1
    ctx.options |= getattr(ssl, "OP_LEGACY_SERVER_CONNECT", 0x4)
    ctx.set_ciphers("ALL:@SECLEVEL=0")
    return ctx


def _xml(veri: bytes) -> ET.Element:
    """Boyutu sınırlı, DTD'siz XML. Metne burada çevrilir: UTF-16 gibi kodlamayla DOCTYPE gizlenemez.

    Ayrıştırıcı ad alanını her etikete kopyalar: uzun xmlns ile çok öğe belgeyi bellekte binlerce kat büyütürdü.
    """
    metin = veri.decode("utf-8-sig", errors="replace")
    if len(veri) > AZAMI_XML or "\x00" in metin or re.search(r"<!(?:doctype|entity)", metin, re.I):
        raise OSError("UPnP belgesi reddedildi (boyut, DOCTYPE ya da kodlama)")
    if metin.count("<") > AZAMI_OGE or metin.count("xmlns") != len(_XMLNS.findall(metin)):
        raise OSError("UPnP belgesi reddedildi (öğe sayısı ya da ad alanı)")
    try:
        return ET.fromstring(metin)
    except (ET.ParseError, ValueError, RecursionError):
        raise OSError("UPnP belgesi okunamadı") from None


def _alanlar(kok: ET.Element) -> dict[str, str]:
    """Ad alanı olmadan etiket -> ilk metin."""
    sonuc: dict[str, str] = {}
    for e in kok.iter():
        if isinstance(e.tag, str):
            sonuc.setdefault(e.tag.rpartition("}")[2], (e.text or "").strip())
    return sonuc


def _baslik(y: dict, ad: str) -> list[str]:
    return [d for k, d in y["basliklar"] if k == ad]


def _govde_coz(govde: bytes, kodlama: str, azami: int) -> bytes:
    """Kimi modem istenmese de sıkıştırılmış sayfa gönderir. En çok `azami + 1` bayt açılır; yarım veri OSError'dur."""
    kodlama = kodlama.strip().lower()
    if not govde or kodlama in ("", "identity"):
        return govde
    if kodlama not in ("gzip", "x-gzip", "deflate"):
        raise OSError("yanıtın sıkıştırması tanınmıyor")
    acici = zlib.decompressobj(47)
    try:
        acik = acici.decompress(govde, azami + 1)
    except zlib.error:
        raise OSError("sıkıştırılmış yanıt açılamadı") from None
    if not acici.eof and len(acik) <= azami and len(govde) <= azami:  # bizim sınırımızda kesilmedi
        raise OSError("sıkıştırılmış yanıt yarım kaldı")
    return acik


class _Denetim:
    def __init__(self, cihaz: dict, kayit: dict, hedef: str, yanitsiz: list):
        self.cihaz, self.kayit, self.hedef, self.yanitsiz = cihaz, kayit or {}, hedef, yanitsiz
        self.ip = cihaz["ip"]
        self.web_portlari: set[int] = set()
        self.sonuc: list[dict] = []
        self.kalan = AZAMI_ISTEK
        self.bitis = time.monotonic() + AZAMI_SURE
        self.ipucu: dict[int, list[str]] = {}   # port -> marka/model aranacak dış metin
        self.panel: dict[int, bool] = {}        # giriş/yönetim sayfası görülen port -> fabrika parolası sayfada yazıyor
        self.parola_bulgusu = False

    # --- ortak ---

    def ekle(self, ciddiyet, kural, baslik, port, *, arac="yerlesik", **alan):
        b = bulgu.yeni(arac, "ag", ciddiyet, f"{baslik} ({self.ip}:{port})", f"{self.ip}:{port}", self.hedef,
                       kural=kural, **alan)
        if b["parmak_izi"] not in {x["parmak_izi"] for x in self.sonuc}:
            self.sonuc.append(b)

    def bakilamadi(self, port: int):
        konum = f"{self.ip}:{port}"
        if konum not in self.yanitsiz:
            self.yanitsiz.append(konum)

    def sure(self) -> float:
        """Her istekten önce: cihaz hâlâ aynı mı, hak kaldı mı? Dönen değer o isteğin toplam süre sınırıdır."""
        bekci.cihaz_dogrula(self.ip, self.kayit)
        kalan_sn = self.bitis - time.monotonic()
        if self.kalan <= 0 or kalan_sn <= 0:
            raise _Sinir
        self.kalan -= 1
        return min(ISTEK_SURESI, kalan_sn)

    @contextlib.contextmanager
    def baglanti(self, port: int, tls: bool = False):
        """Bir istek hakkı kullanan, toplam süresi sınırlı bağlantı."""
        sure = self.sure()
        bitis = time.monotonic() + sure
        s = bekci.baglan(self.ip, port, "kesif", zaman=min(3.0, sure))
        try:
            with bekci.sureli(s, bitis):
                s.settimeout(sure)
                if tls:
                    s = _gevsek_tls().wrap_socket(s, server_hostname=self.ip)
                yield s
        finally:
            s.close()

    def http(self, port: int, sema: str, yol: str = "/", soap: tuple[str, bytes] | None = None,
             azami: int = AZAMI_GOVDE) -> dict:
        """Tek istek, yönlendirme izlenmez. `soap`: (SOAPAction, gövde)."""
        basliklar = {"User-Agent": bekci.KULLANICI_AJANI, "Accept": "*/*", "Connection": "close"}
        if soap:
            basliklar.update({"SOAPAction": f'"{soap[0]}"', "Content-Type": 'text/xml; charset="utf-8"'})
        with self.baglanti(port, sema == "https") as s:
            h = http.client.HTTPConnection(self.ip, port)
            h.auto_open = 0  # izin denetiminden geçmemiş yeni bağlantı açılamasın
            h.sock = s
            durum, gelen, govde = bekci.yanit_al(h, "POST" if soap else "GET", quote(yol, safe="%/:@!$&'()*+,;=?~[]|"),
                                                 basliklar, azami + 1, soap[1] if soap else None)
        y = {"durum": durum, "basliklar": gelen}
        acik = _govde_coz(govde, ",".join(_baslik(y, "content-encoding")), azami)
        return {**y, "govde": acik[:azami], "kesik": max(len(govde), len(acik)) > azami}

    # --- SSH ---

    def ssh(self, port: int):
        with self.baglanti(port) as s, s.makefile("rb") as f:
            for _ in range(30):  # sürüm satırından önce bilgi satırları gelebilir (RFC 4253, 4.2)
                satir = f.readline(256)
                if satir.startswith(b"SSH-") or not satir:
                    break
            if not re.match(rb"SSH-\d\.\d+-", satir):
                raise OSError("SSH sürüm satırı yok")
            surum = satir.decode("ascii", errors="replace").strip()
            self.eski_yazilim(port, surum)
            self.ipucu.setdefault(port, []).append(surum)
            if surum.startswith("SSH-1."):  # 1.99: sunucu hem 1 hem 2 kabul ediyor
                self.ekle("yuksek", "ssh-v1", "SSH sürüm 1 kabul ediliyor", port, kanit=surum[:8].rstrip("-"),
                          aciklama="SSHv1 kırık bir protokoldür; oturum dinlenebilir ve değiştirilebilir.",
                          oneri="Yalnız SSHv2'ye izin verin; ayar yoksa SSH'yi kapatın ya da yazılımı güncelleyin.",
                          kaynak=["CWE-327"])
                if not surum.startswith("SSH-1.99"):
                    return
            s.sendall(b"SSH-2.0-guvenlik_denetimi\r\n")
            listeler = _kexinit(f)
        self._ssh_zayif(port, listeler)

    def _ssh_zayif(self, port: int, listeler: list[list[str]]):
        kex, anahtar = listeler[0], listeler[1]
        sifre, mac = {*listeler[2], *listeler[3]}, {*listeler[4], *listeler[5]}
        for kural, ne, zayif, agir in (
                ("ssh-zayif-kex", "anahtar değişimi (SHA-1)",
                 {a for a in kex if a.endswith("-sha1") or "-sha1-" in a}, "group1-"),
                ("ssh-zayif-anahtar", "sunucu anahtarı",
                 {a for a in anahtar if a.startswith("ssh-dss") or a == "ssh-rsa" and set(anahtar) == {a}},
                 "ssh-dss"),
                ("ssh-zayif-sifre", "şifre",
                 {a for a in sifre if a == "none" or a.startswith(("arcfour", "des-")) or "-cbc" in a}, "arcfour"),
                ("ssh-zayif-mac", "bütünlük (MAC)",
                 {a for a in mac if a == "none" or a.startswith(("hmac-md5", "hmac-sha1-96"))}, "none")):
            if zayif:
                # Kaynağa CWE yazılmaz: tekilleştirme aynı porttaki dört bulguyu tek bulguda eritirdi.
                self.ekle("orta" if any(agir in a or a == "none" for a in zayif) else "dusuk", kural,
                          f"SSH zayıf {ne} sunuyor", port, kanit=", ".join(sorted(a[:64] for a in zayif)),
                          aciklama="Sunucunun bağlantı başında kendi ilan ettiği yöntemler; oturum açılmadı.",
                          oneri="Cihaz yazılımını güncelleyin; ayarlanabiliyorsa zayıf yöntemleri kapatın. "
                                "Gerekmiyorsa SSH'yi kapatın.")

    # --- UPnP ---

    def upnp(self):
        adresler, yanit = self._ssdp()
        if yanit == "yanit":
            self.ekle("bilgi", "upnp-ssdp", "Cihaz UPnP keşfine yanıt veriyor", SSDP_PORT,
                      aciklama="Ağdaki her cihaz bu cihazın UPnP hizmetlerini görebilir.",
                      oneri="Kullanmıyorsanız UPnP'yi cihaz ayarından kapatın.")
        elif yanit == "yok":
            self.bakilamadi(SSDP_PORT)  # UDP'de sessizlik "kapalı" demek değildir
        okunan = False
        for port, yol in adresler:
            try:
                y = self.http(port, "http", yol, azami=AZAMI_XML)
                if y["durum"] != 200 or y["kesik"]:
                    raise OSError("UPnP tanımı alınamadı")
                kok, okunan = _xml(y["govde"]), True
                self._tanim(f"http://{self.ip}:{port}{yol}", kok)
            except (OSError, ValueError):
                self.bakilamadi(SSDP_PORT)
        if yanit == "yanit" and not okunan:
            self.bakilamadi(SSDP_PORT)
        if okunan:
            return
        tcp = [p["port"] for p in self.portlar if p["port"] in UPNP_PORTLARI or p.get("servis") == "upnp"][:2]
        for port in tcp:  # SSDP kapalı görünse de tanım sayfası açık olabilir
            for yol in UPNP_YOLLARI:
                try:
                    y = self.http(port, "http", yol, azami=AZAMI_XML)
                    if y["durum"] == 200 and not y["kesik"]:
                        self._tanim(f"http://{self.ip}:{port}{yol}", _xml(y["govde"]))
                        return
                except (OSError, ValueError):
                    self.bakilamadi(SSDP_PORT)
                    break
            else:
                self.bakilamadi(SSDP_PORT)  # tanım bilinen yollarda değil

    def _ssdp(self) -> tuple[list[tuple[int, str]], str]:
        """Yalnız cihazın kendisine M-SEARCH. Dönüş: (aynı IP'deki tanım adresleri, 'yanit' | 'kapali' | 'yok')."""
        adresler: list[tuple[int, str]] = []
        durum = "yok"
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            with contextlib.suppress(OSError):  # Linux: kapalı portun ICMP yanıtı ConnectionRefusedError olur
                s.setsockopt(socket.IPPROTO_IP, getattr(socket, "IP_RECVERR", 11), 1)
            for _ in range(2):
                for st in ("upnp:rootdevice", "urn:schemas-upnp-org:device:InternetGatewayDevice:1"):
                    self.sure()
                    izin.host_dogrula(self.ip, SSDP_PORT, "kesif")
                    bekci._HIZ.bekle(self.ip)
                    try:
                        s.sendto(f"M-SEARCH * HTTP/1.1\r\nHOST: {self.ip}:{SSDP_PORT}\r\n"
                                 f'MAN: "ssdp:discover"\r\nMX: 1\r\nST: {st}\r\n\r\n'.encode("ascii"),
                                 (self.ip, SSDP_PORT))
                    except ConnectionRefusedError:
                        return [], "kapali"
                bitis = min(self.bitis, time.monotonic() + SSDP_BEKLEME)
                for _ in range(32):
                    kalan = bitis - time.monotonic()
                    if kalan <= 0:
                        break
                    s.settimeout(kalan)
                    try:
                        veri, kimden = s.recvfrom(4096)
                    except TimeoutError:
                        break
                    except ConnectionRefusedError:
                        return adresler, "yanit" if durum == "yanit" else "kapali"
                    if kimden[0] != self.ip or not veri.startswith(b"HTTP/1.1 200"):
                        continue
                    durum = "yanit"
                    m = re.search(r"(?im)^location:[ \t]*(\S{1,500})", veri.decode("latin-1"))
                    adres = self._ayni_ip(m[1]) if m else None
                    if adres and adres not in adresler and len(adresler) < 3:
                        adresler.append(adres)
                if durum == "yanit":
                    break
        return adresler, durum

    def _ayni_ip(self, url: str) -> tuple[int, str] | None:
        """Yalnız http ve cihazın kendi IP'si; `?reboot=1` gibi iş yaptırabilecek sorgulu adres de reddedilir."""
        try:
            p = urlsplit(url)
            port = p.port or 80
            ayni = ipaddress.ip_address(p.hostname or "") == ipaddress.ip_address(self.ip)
        except ValueError:
            return None
        if p.scheme != "http" or not ayni or "@" in p.netloc or p.query:
            return None
        return port, p.path or "/"

    def _tanim(self, adres: str, kok: ET.Element):
        alan = _alanlar(kok)
        # Kullanıcının verdiği ad ve seri numarası alınmaz.
        self.ipucu.setdefault(SSDP_PORT, []).extend(
            alan.get(a, "")[:200] for a in ("manufacturer", "modelName", "modelNumber"))
        taban = alan.get("URLBase") or adres
        hizmetler = []
        ogeler = [e for e in kok.iter() if isinstance(e.tag, str) and e.tag.rpartition("}")[2] == "service"]
        if len(ogeler) > AZAMI_HIZMET:  # iç içe hizmetler her biri için bütün alt ağacı yeniden gezdirirdi
            self.bakilamadi(SSDP_PORT)
        for e in ogeler[:AZAMI_HIZMET]:
            h = _alanlar(e)
            if re.fullmatch(r"urn:schemas-upnp-org:service:WAN(?:IP|PPP)Connection:[12]", h.get("serviceType", "")):
                hizmetler.append((h["serviceType"], self._ayni_ip(urljoin(taban, h.get("controlURL", "")))))
        if not hizmetler:
            return
        self.ekle("orta", "upnp-igd", "UPnP ile internete port açılabiliyor", SSDP_PORT,
                  aciklama="Ağdaki herhangi bir cihaz ya da zararlı yazılım, parola sormadan modemde port "
                           "yönlendirmesi açabilir. Yalnız ilan edilen hizmet okundu; port açılmadı.",
                  oneri="Modem ayarından UPnP'yi kapatın; gereken portları elle yönlendirin.", kaynak=["CWE-306"])
        kalan = AZAMI_YONLENDIRME
        for tur, denetim in dict.fromkeys(hizmetler):
            if denetim is None or kalan <= 0:
                self.bakilamadi(SSDP_PORT)
                continue
            kalan -= self._yonlendirmeler(tur, *denetim, kalan)

    def _yonlendirmeler(self, tur: str, port: int, yol: str, azami: int) -> int:
        """Açık yönlendirmeleri sırayla okur (yalnız Get eylemi). Dönüş: okunan kayıt sayısı."""
        gorulen = set()
        for i in range(azami):
            govde = ('<?xml version="1.0"?><s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" '
                     's:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/"><s:Body>'
                     f'<u:GetGenericPortMappingEntry xmlns:u="{tur}"><NewPortMappingIndex>{i}</NewPortMappingIndex>'
                     '</u:GetGenericPortMappingEntry></s:Body></s:Envelope>').encode("ascii")
            y = self.http(port, "http", yol, (f"{tur}#GetGenericPortMappingEntry", govde), azami=AZAMI_XML)
            alan = _alanlar(_xml(y["govde"]))
            if alan.get("errorCode") in ("713", "714"):  # liste bitti
                return i
            try:
                dis, ic = int(alan["NewExternalPort"] or 0), int(alan["NewInternalPort"])
                istemci = str(ipaddress.ip_address(alan["NewInternalClient"]))
                uzak = alan.get("NewRemoteHost") or "*"
                uzak = "*" if uzak in ("*", "0.0.0.0") else str(ipaddress.ip_address(uzak))
            except (KeyError, ValueError):
                raise OSError("UPnP yönlendirme kaydı okunamadı") from None
            proto = alan.get("NewProtocol", "").upper()
            anahtar = (dis, proto, istemci, ic, uzak)
            if y["durum"] != 200 or proto not in ("TCP", "UDP") or not (0 <= dis <= 65535 and 0 <= ic <= 65535) or (
                    anahtar in gorulen):  # hep aynı kaydı döndüren cihazda listenin sonu bilinemez
                raise OSError("UPnP yönlendirme listesi güvenilir değil")
            gorulen.add(anahtar)
            if alan.get("NewEnabled", "1").lower() in ("0", "false", "no"):
                continue
            # Yönlendirmenin bütün kimliği kurala girer: kabul edilmiş bir kayıt, sonradan açılan ya da hedefi değişen
            # başkasını gizlemesin. Bedeli: iç cihazın IP'si DHCP ile değişince yönlendirme yeni bulgu görünür.
            self.ekle("yuksek" if ic in HASSAS_PORTLAR or dis == 0 else "orta",
                      f"upnp-yonlendirme|{proto}|{dis}|{uzak}|{istemci}:{ic}",
                      f"UPnP ile internete açılmış port: {dis}/{proto}", SSDP_PORT,
                      aciklama="Modem bu dış portu ağınızdaki bir cihaza yönlendiriyor.",
                      kanit=f"dış {dis}/{proto} -> {istemci}:{ic}; izinli uzak adres: {uzak}; açıklama: "
                            f"{alan.get('NewPortMappingDescription', '')[:40] or '-'}",
                      oneri="Hangi programın açtığını bulun; tanımıyorsanız yönlendirmeyi modemden silin ve UPnP'yi "
                            "kapatın.")
        self.bakilamadi(SSDP_PORT)  # sınırda kesildi: kalan kayıtlar okunmadı
        return azami

    # --- web paneli ---

    def web(self, port: int, sema: str):
        y, yol, tam = self._sayfa(port, sema, "/")
        if sema == "http" and y["durum"] == 400 and b"https" in y["govde"].lower():
            sema = "https"
            y, yol, tam = self._sayfa(port, sema, "/")
        sayfalar, tam = self._cerceveler(port, sema, y, yol, tam)
        ham = "\n".join(m for _, m in sayfalar)
        metin = " | ".join(_gorunur(m) for _, m in sayfalar)
        basliklar = [" ".join(html.unescape(x[:300]).split()) for x in _BASLIK.findall(ham)[:AZAMI_CERCEVE + 1]]
        kimlik = " ".join(x[:1000] for s, _ in sayfalar for x in _baslik(s, "www-authenticate"))
        sunucu = " ".join(_baslik(y, "server"))[:200]
        self.ipucu.setdefault(port, []).extend([*basliklar, kimlik, sunucu])
        self.eski_yazilim(port, sunucu)
        giris_ister = any(s["durum"] == 401 for s, _ in sayfalar)
        giris_alani = bool(GIRIS_ALANI.search(ham))
        giris_sozu = bool(GIRIS.search(ham) or GIRIS.search(metin))
        isaret = [ad for ad, desen in YONETIM_ISARETLERI if desen.search(metin)]
        if not tam or any(s["durum"] == 200 and _betikle_ciziliyor(m) for s, m in sayfalar) or (
                not giris_alani and any(s["durum"] == 403 for s, _ in sayfalar)):  # LuCI giriş sayfasını 403 ile verir
            self.bakilamadi(port)
        if giris_sozu or giris_alani or isaret or giris_ister:
            self.panel[port] = bool(FABRIKA_PAROLASI_ACIK.search(kimlik) or FABRIKA_PAROLASI_ACIK.search(metin))
        if giris_ister and sema == "http" and re.search(r"(?:^|[\s,])basic\b", kimlik, re.I):
            self.ekle("orta", "panel-basic-http", "Yönetim parolası şifrelenmeden gönderiliyor", port,
                      aciklama="Sayfa HTTP Basic ile giriş istiyor ve HTTPS kullanmıyor; parola ağda okunabilir.",
                      kanit="HTTP 401; WWW-Authenticate: Basic",
                      oneri="Paneli yalnız HTTPS ile açın; misafir ağından erişimi kapatın.", kaynak=["CWE-522"])
        if y["durum"] == 200 and not (y["kesik"] or giris_ister or giris_alani) and len(isaret) >= 2:
            kesin = tam and not giris_sozu and len(isaret) >= 3 and DENETIM_OGESI.search(ham)
            self.ekle("yuksek" if kesin else "bilgi", "panel-parolasiz" if kesin else "panel-parolasiz-olasi",
                      "Yönetim sayfası giriş sormadan açılıyor" if kesin else
                      "Sayfa giriş sormadan yönetim bilgisi gösteriyor olabilir", port,
                      aciklama="Sayfada giriş alanı yok ama yönetim başlıkları var. Yalnız sayfa okundu, hiçbir ayar "
                               "denenmedi; tarayıcıdan açıp doğrulayın.",
                      kanit=f"HTTP 200; görülen başlıklar: {', '.join(isaret)}",
                      oneri="Yönetim parolası belirleyin ve paneli yalnız kendi ağınıza açın.",
                      kaynak=["CWE-306"] if kesin else None)
        if y["durum"] in (200, 401, 403):
            self._parola_durumu(port, metin, ham, giris_alani)
        if sema == "https":
            self._tls(port)

    def _ayni_yer(self, port: int, sema: str, taban: str, adres: str) -> tuple[str | None, bool]:
        """Sayfanın gösterdiği adres. Dönüş: (aynı şema, IP ve porttaysa sorgusuz yolu, ayrıca bakılan bir port mu)."""
        try:
            p = urlsplit(urljoin(f"{sema}://{self.ip}:{port}{taban}", adres))
            hedef_port = p.port or {"http": 80, "https": 443}.get(p.scheme)
        except ValueError:
            return None, False
        if p.hostname != self.ip or "@" in p.netloc:
            return None, False
        if (p.scheme, hedef_port) == (sema, port):
            return p.path or "/", True
        return None, hedef_port in self.web_portlari and hedef_port != port

    def _sayfa(self, port: int, sema: str, yol: str) -> tuple[dict, str, bool]:
        """Sayfa; yönlendirme yalnız aynı yerde, en çok iki kez izlenir. Dönüş: (yanıt, son yol, görülebildi mi)."""
        for _ in range(3):
            y = self.http(port, sema, yol)
            konum = next(iter(_baslik(y, "location")), "")
            if y["durum"] not in (301, 302, 303, 307, 308) or not konum:
                return y, yol, y["durum"] in (200, 401, 403) and not y["kesik"]
            yeni, bakiliyor = self._ayni_yer(port, sema, yol, konum)
            if yeni is None or yeni == yol:
                # Aynı cihazda ayrıca bakılan porta (ör. http -> https) gönderen port, kendi sayfası yok demektir.
                return y, yol, yeni is None and bakiliyor
            yol = yeni
        return y, yol, False

    def _cerceveler(self, port: int, sema: str, y: dict, yol: str, tam: bool) -> tuple[list[tuple[dict, str]], bool]:
        """Eski modemlerde panel çerçevede ya da meta yenilemenin ardındadır; aynı yerdekiler sorgusuz okunur."""
        sayfalar, gorulen, i, hak = [(y, _sayfa_metni(y))], {"/", yol}, 0, AZAMI_CERCEVE
        yollar = [yol]
        while i < len(sayfalar):
            ham = _betiksiz(sayfalar[i][1])
            adresler = [(m[1].lower(), m[2]) for m in CERCEVE.finditer(ham)]
            adresler += [("meta", m[1]) for m in YENILEME.finditer(ham)]
            for tur, adres in adresler:
                yeni, bakiliyor = self._ayni_yer(port, sema, yollar[i], adres)
                if yeni in gorulen or yeni is None and (bakiliyor or tur == "iframe"):  # dış iframe sayfayı eksiltmez
                    continue
                if yeni is None or not hak:
                    tam = False
                    continue
                gorulen.add(yeni)
                hak -= 1
                try:
                    alt, son, alt_tam = self._sayfa(port, sema, yeni)
                except (OSError, ValueError):
                    tam = False
                    continue
                gorulen.add(son)
                yollar.append(son)
                sayfalar.append((alt, _sayfa_metni(alt)))
                tam = tam and alt_tam
            i += 1
        return sayfalar, tam

    def _parola_durumu(self, port: int, metin: str, ham: str, giris_alani: bool):
        yeni_form = len(PAROLA_ALANI.findall(ham)) >= 2 or bool(YENI_PAROLA.search(metin) or YENI_PAROLA.search(ham))
        dugme = GIRIS_DUGMESI.search(metin) or GIRIS_DEGERI.search(ham)
        if _bildiriyor(PAROLA_YOK, metin):
            self.parola_bulgusu = True
            self.ekle("yuksek", "parola-belirlenmemis", "Cihazın yönetim parolası belirlenmemiş", port,
                      aciklama="Bunu cihazın kendi sayfası yazıyor; giriş denenmedi.",
                      kanit="sayfa metni: parola belirlenmemiş",
                      oneri="Hemen bir yönetim parolası belirleyin.", kaynak=["CWE-1392"])
        elif _bildiriyor(VARSAYILAN_KULLANILIYOR, metin):
            self.parola_bulgusu = True
            self.ekle("yuksek", "varsayilan-parola-kullaniliyor", "Cihaz fabrika parolasının kullanıldığını söylüyor",
                      port, aciklama="Bunu cihazın kendi sayfası yazıyor; parola denenmedi.",
                      kanit="sayfa metni: fabrika parolası kullanılıyor",
                      oneri="Yönetim parolasını hemen değiştirin; başka yerde kullanmadığınız uzun bir parola seçin.",
                      kaynak=["CWE-1392"])
        elif _bildiriyor(PAROLA_OLUSTUR, metin) and (yeni_form or not giris_alani or not dugme) or (
                _bildiriyor(ILK_KURULUM, metin) and (yeni_form or not giris_alani or not dugme)):
            self.parola_bulgusu = True
            self.ekle("orta", "ilk-kurulum", "Cihazın ilk kurulumu tamamlanmamış görünüyor", port,
                      aciklama="Sayfa kurulum ya da ilk parola adımını gösteriyor; ağdaki herkes kurulumu tamamlayıp "
                               "yönetimi ele geçirebilir. Parola denenmedi.",
                      kanit="sayfa metni: ilk kurulum / parola belirleme",
                      oneri="Kurulumu tamamlayın ve yönetim parolası belirleyin.", kaynak=["CWE-1392"])

    def _tls(self, port: int):
        r = bekci.tls_baglan(self.ip, port, "kesif", ctx=_gevsek_tls(), zaman=self.sure())
        if r["hata"]:
            raise OSError(r["hata"])
        if r["surum"] in ("SSLv3", "TLSv1", "TLSv1.1"):
            self.ekle("orta", "tls-eski-surum", "Panel yalnız eski TLS sürümünü destekliyor", port,
                      kanit=f"anlaşılan sürüm: {r['surum']}",
                      oneri="Cihaz yazılımını güncelleyin; güncelleme yoksa cihazı ayrı ağa alın.",
                      kaynak=["CWE-327"])
        else:
            try:
                e = bekci.tls_baglan(self.ip, port, "kesif", ctx=_gevsek_tls(eski=True), zaman=self.sure())
                if e["surum"]:
                    self.ekle("dusuk", "tls-eski-kabul", "Panel eski TLS sürümlerini de kabul ediyor", port,
                              kanit=f"kabul edilen sürüm: {e['surum']}", oneri="TLS 1.0/1.1'i kapatın ya da yazılımı "
                              "güncelleyin.", kaynak=["CWE-327"])
                elif re.search("no.protocols", e["hata"], re.I):  # bu makinenin OpenSSL'i eski sürümü denemiyor
                    self.bakilamadi(port)
            except TimeoutError:
                self.bakilamadi(port)
            except ConnectionError:
                pass  # el sıkışmada bağlantıyı kapatmak da bir rettir
        son = web._sertifika_coz(r["der"]).get("notAfter") if r["der"] else None
        try:
            self._sure_dolmus(port, ssl.cert_time_to_seconds(son or ""))
        except ValueError:
            self.bakilamadi(port)

    def _sure_dolmus(self, port: int, bitis: float):
        """Kendinden imzalı sertifika ev cihazında olağandır, ayrıca bulgu yazılmaz."""
        if bitis < time.time():
            self.ekle("dusuk", "tls-suresi-dolmus", "Cihaz sertifikasının süresi dolmuş", port,
                      kanit=f"bitiş: {datetime.fromtimestamp(max(bitis, 0), timezone.utc):%Y-%m-%d}",
                      oneri="Cihazın saatini denetleyin, sertifikayı ya da yazılımı yenileyin.", kaynak=["CWE-298"])

    # --- ağa çıkmayan denetimler ---

    def eski_yazilim(self, port: int, metin: str):
        for desen, kural, ciddiyet, ad in ESKI_YAZILIM:
            if m := desen.search(metin):
                self.ekle(ciddiyet, kural, "Eski ya da desteği bitmiş yazılım", port,
                          aciklama=f"{ad}. Sürüm yazısına dayanır; dağıtım yamaları ayrıca eklemiş olabilir.",
                          kanit=m[0], oneri="Cihaz yazılımını güncelleyin; üretici artık güncellemiyorsa cihazı ayrı "
                                            "ağa alın ya da değiştirin.")
                return

    def betikler(self, port: int, b: dict):
        """nmap betik çıktıları; dosya listesi, sertifika sahibi gibi ayrıntılar kanıta alınmaz."""
        if re.search(r"SMBv1|NT LM 0\.12", b.get("smb-protocols", "")):
            self.ekle("yuksek", "smb-v1", "SMBv1 açık", port, arac="nmap", kanit="smb-protocols: SMBv1",
                      aciklama="SMBv1 eski ve güvensizdir; fidye yazılımları bu sürümle yayıldı.",
                      oneri="SMBv1'i kapatın, en az SMB2 kullanın.")
        if re.search(r"not required|signing (?:is )?disabled", b.get("smb2-security-mode", ""), re.I):
            self.ekle("dusuk", "smb2-imza", "SMB imzası zorunlu değil", port, arac="nmap",
                      kanit="smb2-security-mode: imza zorunlu değil",
                      oneri="Dosya sunucusunda SMB imzasını zorunlu yapın.")
        if "Anonymous FTP login allowed" in b.get("ftp-anon", ""):
            yazilir = "writeable" in b["ftp-anon"]
            self.ekle("yuksek" if yazilir else "orta", "ftp-anonim", "FTP parolasız (anonim) girişe açık", port,
                      arac="nmap", kanit="ftp-anon: anonim giriş kabul edildi" + ("; yazılabilir klasör var" if yazilir
                                                                                else ""),
                      oneri="Anonim girişi kapatın; FTP yerine SFTP kullanın.", kaynak=["CWE-306"])
        if m := re.search(r"Not valid after:\s*(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)", b.get("ssl-cert", "")):
            with contextlib.suppress(ValueError):
                self._sure_dolmus(port, datetime.fromisoformat(m[1]).replace(tzinfo=timezone.utc).timestamp())

    def fabrika_parolasi(self):
        """Marka fabrika parolasıyla geliyorsa hatırlatma. Parola denenmez, listesi de tutulmaz."""
        if self.parola_bulgusu or not self.web_portlari:
            return
        port = min(self.panel, default=0)
        metinler = self.ipucu.get(port, []) + [m for p, l in sorted(self.ipucu.items()) if p != port for m in l]
        if self.kayit.get("sinif") in ("modem", "iot"):  # bilgisayarda ağ kartının üreticisi cihazın markası değildir
            metinler.append(self.cihaz.get("uretici") or "")
        # Kimi cihaz fabrika parolasını başlıkta yazar: o sözcükten sonrası modele karışmasın.
        metinler = [PAROLA_SOZU.split(m[:500], maxsplit=1)[0] for m in metinler]
        marka = next((ad for m in metinler for ad, desen in MARKALAR if desen.search(m)), None)
        yaziyor = [p for p, a in sorted(self.panel.items()) if a]
        if not self.panel or not marka and not yaziyor:
            # Panel ya da marka bakılamayan yerde olabilir; bulgunun konumu ise web portlarından herhangi biridir.
            if any(k.startswith(f"{self.ip}:") for k in self.yanitsiz):
                for p in self.web_portlari:
                    self.bakilamadi(p)
            return
        panel = yaziyor[0] if yaziyor else port
        model = next((x[0] for m in metinler if (x := MODEL.search(m))), None)
        kural = "varsayilan-parola-riski"
        port = min(self.web_portlari)  # yanıt veren panele göre değişmesin
        self.ekle("orta" if yaziyor else "dusuk", kural, "Fabrika parolası değişmemiş olabilir",
                  port, aciklama="Varsayılan parola denenmedi. " + (
                      "Cihazın sayfası fabrika parolasını açıkça gösteriyor; " if yaziyor else
                      "Bu marka fabrika parolasıyla ya da kutu etiketindeki parolayla gelir; ")
                  + "değiştirdiğinizi doğrulayın.",
                  kanit=f"marka: {marka or 'bilinmiyor'}" + (f"; model: {model}" if model else "")
                        + f"; panel portu: {panel}",
                  oneri="Yönetim parolasını değiştirin; Wi-Fi parolasından farklı olsun.", kaynak=["CWE-1392"])
        # Bulgu cihazındır: kimliği porta ve koşunun hedefine bağlı değildir. Önceki sürüm portu kimliğe katıyordu;
        # o izler ek olarak taşınır ki eski kabul işaretleri sürsün.
        b = self.sonuc[-1]
        b["parmak_izi"] = bulgu.parmak_izi(b["arac"], kural, self.ip, "")
        b["id"] = "G-" + b["parmak_izi"][:8]
        b["ek_parmak_izleri"] = [bulgu.parmak_izi(b["arac"], kural, f"{self.ip}:{p}", h)
                                 for p in sorted(self.web_portlari)
                                 for h in dict.fromkeys((self.hedef, self.ip, ESKI_TOPLU_HEDEF))]

    # --- akış ---

    @staticmethod
    def _web_mi(port: int, servis: str) -> bool:
        return port in WEB_PORTLARI or servis.startswith("http")

    def calistir(self) -> list[dict]:
        self.portlar = [p for p in self.cihaz.get("portlar") or [] if p.get("proto", "tcp") == "tcp"]
        ev_betikleri = self.cihaz.get("betikler") or {}  # nmap SMB betiklerini porta değil cihaza yazar
        # nmap'in SMB sonucu cihazındır ve tek porta yazılır: 445'te çalıştıysa 139 için de bakılmıştır.
        smb_betikleri = {ad for p in self.portlar if _smb_mi(p) for ad in p.get("betikler") or {}}
        isler = []
        for p in self.portlar:
            port, servis, b = p["port"], p.get("servis") or "", dict(p.get("betikler") or {})
            smb = _smb_mi(p)
            if smb:
                b = {**ev_betikleri, **b}
            self.betikler(port, b)
            if smb and not {"smb-protocols", "smb2-security-mode"} <= {*b, *smb_betikleri} or (
                    (port == 21 or servis == "ftp") and "ftp-anon" not in b):
                self.bakilamadi(port)  # betik çalışmadıysa eski SMB/FTP bulgusu düzelmiş sayılmasın
            if ("ssl-cert" in b or port in TLS_PORTLARI or TLS_SERVISI.search(servis)) and not re.search(
                    r"Not valid after:\s*\d{4}-", b.get("ssl-cert", "")) and not self._web_mi(port, servis):
                self.bakilamadi(port)  # web portunun sertifikasına ayrıca bağlanıp bakılır
            urun = f"{p.get('urun') or ''} {p.get('surum') or ''}".strip()
            self.eski_yazilim(port, urun)
            self.ipucu.setdefault(port, []).extend([urun, b.get("http-title", "")])
            if port == 22 or servis == "ssh":
                isler.append((0, port, lambda port=port: self.ssh(port)))
            elif self._web_mi(port, servis):
                sema = WEB_PORTLARI.get(port) or (
                    "https" if servis.startswith("https") or "ssl-cert" in b else "http")
                self.web_portlari.add(port)
                isler.append((2, port, lambda port=port, sema=sema: self.web(port, sema)))
        isler.append((1, SSDP_PORT, self.upnp))
        isler.sort(key=lambda i: i[:2])
        for i, (_, port, is_) in enumerate(isler):
            try:
                is_()
            except (_Sinir, kapsam.KapsamHata):  # sınır doldu ya da IP artık bu cihazın değil: gerisine bakılmaz
                for _, kalan, _ in isler[i:]:
                    self.bakilamadi(kalan)
                break
            except (OSError, ValueError):
                self.bakilamadi(port)
        self.fabrika_parolasi()
        return self.sonuc


def _smb_mi(p: dict) -> bool:
    return p["port"] in (139, 445) or p.get("servis") in ("microsoft-ds", "netbios-ssn")


def _kexinit(f) -> list[list[str]]:
    """Sunucunun düz metin SSH_MSG_KEXINIT paketi (RFC 4253, 7.1) -> 10 ad listesi. Bozuksa OSError."""
    for _ in range(4):  # öncesinde SSH_MSG_IGNORE/DEBUG gelebilir
        bas = f.read(5)
        if len(bas) != 5:
            raise OSError("SSH paketi eksik")
        boy, dolgu = struct.unpack(">IB", bas)
        if not 12 <= boy <= 35000 or dolgu < 4 or dolgu + 2 > boy:
            raise OSError("SSH paketi bozuk")
        veri = f.read(boy - 1)
        if len(veri) != boy - 1:
            raise OSError("SSH paketi eksik")
        yuk = veri[:len(veri) - dolgu]
        if yuk[0] not in (2, 4):
            break
    if yuk[0] != 20:
        raise OSError("SSH_MSG_KEXINIT gelmedi")
    listeler, yer = [], 17
    for _ in range(10):
        if yer + 4 > len(yuk):
            raise OSError("SSH_MSG_KEXINIT bozuk")
        n = struct.unpack_from(">I", yuk, yer)[0]
        ham = yuk[yer + 4:yer + 4 + n]
        if len(ham) != n or not re.fullmatch(rb"[\x21-\x7e]*", ham):
            raise OSError("SSH_MSG_KEXINIT bozuk")
        listeler.append([a for a in ham.decode("ascii").split(",") if a])
        yer += 4 + n
    if not all(listeler[:4]):
        raise OSError("SSH_MSG_KEXINIT bozuk")
    return listeler


def denetle(cihaz: dict, kayit: dict, hedef: str, yanitsiz: list) -> list[dict]:
    """Cihazın açık portlarında salt okunur denetim. Bakılamayan "ip:port"lar `yanitsiz`e eklenir."""
    return _Denetim(cihaz, kayit, hedef, yanitsiz).calistir()
