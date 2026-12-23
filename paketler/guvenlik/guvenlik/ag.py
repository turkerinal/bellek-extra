"""Ev ağı: cihaz keşfi, port/servis taraması, envanter farkı. Root gerektiren tarama türleri kullanılmaz.

- kesfet: kurulu nmap'in -sn'i (root'suz: TCP bağlantı yoklaması) ya da yerleşik TCP yoklaması; MAC'ler `ip neigh`ten,
  üretici nmap'in MAC önek dosyasından (varsa), ad ters DNS'ten (yalnız çözümleyici kapsamdaysa).
- tara: yalnız kayıtlı cihazlar (cihaz.py). nmap -sT -sV --top-ports 1000 (derin: -p-) ve "safe" sınıfı betikler,
  kurulu değilse kapsayıcıdan; o da yoksa yerleşik TCP taraması. Açık porta göre kural tabanlı bulgular (telnet, SMB,
  UPnP, yönetim paneli...) ve zayıf ayar denetimi (zayif.py).
- fark: son iki keşif, her cihazın son iki port taraması ve bulguları.
- denetle: hepsi tek komutta.
"""

import ipaddress
import json
import re
import socket
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from . import (adim, araclar, ayar, ayristicilar, bekci, bulgu, cihaz, izin, kapsam, karsilastir, sinir,
               yerel, zayif)
from .izin import komsular
from .kosu import Kosu, bulgular_oku, kosu_bul, kosu_oku

YOKLAMA_PORTLARI = (80, 443, 22, 445, 139, 53, 8080, 62078, 5000, 7000, 8009, 1883, 554)
YERLESIK_PORTLAR = (21, 22, 23, 25, 53, 80, 81, 110, 111, 135, 139, 143, 443, 445, 554, 631, 993, 1883, 1900, 2375,
                    2376, 3000, 3306, 3389, 5000, 5432, 5900, 6379, 7547, 8000, 8008, 8080, 8081, 8443, 8888, 9000,
                    9100, 9200, 11211, 27017, 49152, 62078)
WEB_PORTLARI = {80: "http", 81: "http", 8000: "http", 8008: "http", 8080: "http", 8081: "http", 8888: "http",
                3000: "http", 9000: "http", 443: "https", 8443: "https"}
MAC_ONEK_DOSYALARI = ("/usr/share/nmap/nmap-mac-prefixes",)
AZAMI_YERLESIK_ADRES = 4096
# Hepsi nmap'in "safe" sınıfındadır (nmap.org/nsedoc); intrusive, brute ya da exploit sınıfından betik eklenmez.
# external dışarıda: açık vekil denetimleri cihaz üzerinden üçüncü bir siteye istek dener.
NMAP_BETIKLERI = ("(default and safe and not external) or ssh2-enum-algos or smb-protocols or smb2-security-mode or "
                  "ssl-cert or http-title")

# port: (ciddiyet, kural, başlık, öneri, kaynak)
PORT_KURALLARI = {
    23: ("yuksek", "telnet", "Telnet açık", "Telnet şifresizdir; kapatın, gerekiyorsa SSH kullanın.", ["CWE-319"]),
    21: ("orta", "ftp", "FTP açık", "FTP şifresizdir; kapatın ya da SFTP/FTPS kullanın.", ["CWE-319"]),
    445: ("orta", "smb", "SMB açık", "Dosya paylaşımını yalnız gerekli cihazlara açın; SMBv1'i kapatın, misafir "
                                      "erişimini kaldırın.", []),
    139: ("orta", "netbios", "NetBIOS/SMB açık", "SMBv1 ve NetBIOS'u kapatın.", []),
    3389: ("yuksek", "rdp", "Uzak masaüstü (RDP) açık", "Yalnız VPN arkasından erişilebilir yapın; NLA açık olsun.",
           []),
    5900: ("yuksek", "vnc", "VNC açık", "VNC'yi kapatın ya da yalnız SSH tüneliyle ve güçlü parolayla kullanın.",
           ["CWE-319"]),
    2375: ("kritik", "docker-api", "Kimliksiz Docker API açık", "2375'i kapatın; Docker soketini ağa açmayın "
                                                                "(gerekirse TLS'li 2376).", ["CWE-306"]),
    6379: ("yuksek", "redis", "Redis ağa açık", "bind 127.0.0.1 ve requirepass ayarlayın.", ["CWE-306"]),
    27017: ("yuksek", "mongodb", "MongoDB ağa açık", "bindIp'yi daraltın, kimlik doğrulamayı açın.", ["CWE-306"]),
    9200: ("yuksek", "elasticsearch", "Elasticsearch ağa açık", "Güvenlik özelliğini açın, ağı daraltın.",
           ["CWE-306"]),
    11211: ("yuksek", "memcached", "Memcached ağa açık", "Yalnız localhost'u dinlesin.", ["CWE-306"]),
    3306: ("orta", "mysql", "MySQL ağa açık", "bind-address=127.0.0.1; uzaktan erişim gerekiyorsa TLS ve IP sınırı.",
           []),
    5432: ("orta", "postgresql", "PostgreSQL ağa açık", "listen_addresses ve pg_hba.conf'u daraltın.", []),
    1883: ("orta", "mqtt", "MQTT (şifresiz) açık", "Kimlik doğrulama ve TLS (8883) kullanın.", ["CWE-319"]),
    7547: ("orta", "tr069", "TR-069 (CWMP) yönetim portu açık", "Modemde uzaktan yönetimi kapatın ya da yalnız ISS "
                                                                 "ağına sınırlayın.", []),
    1900: ("orta", "upnp", "UPnP açık", "Modemde UPnP'yi kapatın (gerekmiyorsa).", []),
    5000: ("dusuk", "upnp-5000", "UPnP/servis portu 5000 açık", "Gerekmiyorsa kapatın; modemde UPnP'yi kapatın.",
           []),
    49152: ("orta", "upnp-49152", "UPnP aygıt tanım portu açık", "Modemde UPnP'yi kapatın.", []),
    111: ("dusuk", "rpcbind", "rpcbind açık", "NFS kullanılmıyorsa kapatın.", []),
    554: ("dusuk", "rtsp", "RTSP (kamera akışı) açık", "Kamera akışını parolalayın; IoT cihazlarını ayrı ağa alın.",
          []),
    9100: ("dusuk", "jetdirect", "Ham yazıcı portu açık", "Yazıcıyı ayrı ağa alın.", []),
    25: ("dusuk", "smtp", "SMTP açık", "Açık röle olmadığını doğrulayın.", []),
    22: ("bilgi", "ssh", "SSH açık", "Parola girişini kapatıp anahtar kullanın; root girişini kapatın.", []),
}
SERVIS_KURALLARI = {"telnet": 23, "ftp": 21, "microsoft-ds": 445, "netbios-ssn": 139, "ms-wbt-server": 3389,
                    "vnc": 5900, "redis": 6379, "mongodb": 27017, "mysql": 3306, "postgresql": 5432, "mqtt": 1883,
                    "upnp": 1900, "rtsp": 554, "memcached": 11211}
PANEL_DESENI = re.compile(r"(?i)type=[\"']?password|login|giri[sş]|admin|router|modem|yönetim|yonetim|"
                          r"<title[^<>]{0,100}>[^<]{0,300}?(?:gateway|router|modem|camera|kamera|nas|printer)")
# Sayfa düşmanca olabilir: sınırsız `.*?` kapanmayan binlerce <title>'da karesel yavaşlardı.
BASLIK_DESENI = re.compile(r"(?i)<title[^<>]{0,100}>([^<]{0,300})")


# --- yardımcılar ----------------------------------------------------------------------------------------

def _rotalar() -> list[dict]:
    if not araclar.bul("ip"):
        return []
    try:
        r = araclar.calistir(["ip", "-j", "route", "show"], zaman_asimi=10)
        return json.loads(r["stdout"] or "[]")
    except (araclar.AracHata, ValueError):
        return []


def yerel_alt_ag() -> str | None:
    """`ip -j route`tan ilk özel IPv4 bağlantı ağı."""
    for rt in _rotalar():
        dst = rt.get("dst", "")
        if "/" in dst and rt.get("prefsrc") and rt.get("scope") == "link":
            try:
                ag = ipaddress.ip_network(dst, strict=False)
            except ValueError:
                continue
            if ag.version == 4 and kapsam.ozel_mi({"tur": "cidr", "ag": ag}) and not ag.is_loopback:
                return str(ag)
    return None


_MAC_ONEKLERI: dict | None = None


def uretici(mac: str) -> str:
    global _MAC_ONEKLERI
    if not mac:
        return ""
    if _MAC_ONEKLERI is None:
        _MAC_ONEKLERI = {}
        for yol in MAC_ONEK_DOSYALARI:
            try:
                for satir in Path(yol).read_text(encoding="utf-8", errors="replace").splitlines():
                    p = satir.split(None, 1)
                    if len(p) == 2 and len(p[0]) == 6:
                        _MAC_ONEKLERI[p[0].upper()] = p[1].strip()
            except OSError:
                continue
    return _MAC_ONEKLERI.get(mac.replace(":", "").upper()[:6], "")


def _cozumleyici_kapsamda() -> bool:
    try:
        metin = Path("/etc/resolv.conf").read_text(encoding="utf-8")
    except OSError:
        return False
    sunucular = re.findall(r"^\s*nameserver\s+(\S+)", metin, re.M)
    return bool(sunucular) and all(izin.izinli_mi(s, "kesif") for s in sunucular)


def adlari_coz(cihazlar: list[dict], kosu) -> None:
    """Ters DNS yalnız sistem çözümleyicisi kapsamdaysa yapılır (sorgu kapsam dışına gitmesin)."""
    if not _cozumleyici_kapsamda():
        kosu.atla("ad-cozumleme", "sistem DNS çözümleyicisi kapsam dışı (ters DNS yapılmadı)")
        return
    def coz(c):
        if c.get("ad"):
            return
        try:
            c["ad"] = socket.gethostbyaddr(c["ip"])[0]
        except OSError:
            pass
    eski = socket.getdefaulttimeout()
    socket.setdefaulttimeout(2)
    try:
        with ThreadPoolExecutor(16) as h:
            list(h.map(coz, cihazlar))
    finally:
        socket.setdefaulttimeout(eski)
    kosu.tamam("ad-cozumleme")


def envanter_yaz(veri: dict) -> Path:
    kok = ayar.dizin_hazirla(ayar.ag_dizini())
    ad = f"envanter-{time.strftime('%Y%m%d-%H%M%S')}"
    yol, n = kok / f"{ad}.json", 2
    while yol.exists():
        yol, n = kok / f"{ad}-{n}.json", n + 1
    ayar.json_yaz(yol, veri)
    ayar.json_yaz(kok / "son.json", veri)
    return yol


def envanterler() -> list[Path]:
    kok = ayar.ag_dizini()
    if not kok.is_dir():
        return []
    # Aynı saniyedeki ikinci dosya "-2" ekini alır; düz ad sırası onu birincinin önüne koyardı.
    return sorted(kok.glob("envanter-*.json"), key=lambda p: (p.stem[:24], len(p.stem), p.stem))


def son_envanter() -> dict | None:
    return ayar.json_oku(ayar.ag_dizini() / "son.json", None)


def _bu_makine(ip: str) -> bool:
    return ip.startswith("127.")


def _anahtar(c: dict) -> str:
    """Cihazı envanterler arasında tanıtan değer. Eski biçimde kimlik numarası yoktu; bu makinede ikisi de "yerel"."""
    if _bu_makine(c.get("ip", "")):
        return "yerel"
    return c.get("mac") or c.get("kimlik") or c.get("ip", "")


def _nmap(kosu, dosya: str, bayraklar: list[str], hedefler: list[str], sure: int) -> tuple[list[dict], bool]:
    """(cihazlar, tamamlandı mı). Yarım kalan taramada bitmiş cihazların sonucu korunur ama adım hata sayılır."""
    cikti = kosu.ham_yol(dosya)
    try:
        r = adim.calistir("nmap", lambda yol: [yol, *bayraklar, *sinir.arac_bayraklari("nmap"), "-oX", str(cikti),
                                               *hedefler],
                          yaz=[kosu.ham], ag="hedef", hedefler=hedefler, zaman=sure)
    except araclar.AracHata as e:
        kosu.hata("nmap", str(e))
        return [], False
    metin = cikti.read_text(encoding="utf-8", errors="replace") if cikti.is_file() else ""
    tam = "</nmaprun>" in metin and ayristicilar.nmap.gecerli(metin)
    if not tam and "</host>" in metin:
        metin = metin[:metin.rindex("</host>")] + "</host></nmaprun>"
    cihazlar = ayristicilar.nmap.envanter(metin)
    if r["zaman_asimi"]:
        kosu.hata("nmap", "zaman aşımı")
    elif r["kod"] != 0:
        kosu.hata("nmap", f"çıkış kodu {r['kod']}: {(r['stderr'].strip().splitlines() or ['?'])[-1]}")
    elif not tam:
        kosu.hata("nmap", "çıktısı boş ya da yarım")
    else:
        kosu.tamam("nmap", r["sure"], len(cihazlar))
        return cihazlar, True
    return cihazlar, False


# --- kesfet ---------------------------------------------------------------------------------------------

def _yerlesik_kesif(ag: ipaddress._BaseNetwork) -> list[dict]:
    hostlar = [str(h) for h in (ag.hosts() if ag.num_addresses > 2 else ag)]

    def yokla(ip):
        for port in YOKLAMA_PORTLARI:
            if bekci.tcp_yokla(ip, port, "kesif", zaman=0.4) in ("acik", "kapali"):
                return ip
        return None

    with ThreadPoolExecutor(64) as h:
        canli = [ip for ip in h.map(yokla, hostlar) if ip]
    return [{"ip": ip, "mac": "", "uretici": "", "ad": "", "durum": "up", "portlar": []} for ip in canli]


def kesfet(cidr: str | None = None, argv: list[str] | None = None) -> dict:
    if not cidr:
        cidr = yerel_alt_ag()
        if not cidr:
            raise kapsam.KapsamHata("yerel alt ağ bulunamadı; --cidr verin")
    ag = ipaddress.ip_network(cidr, strict=False)
    cidr = str(ag)
    kapsam.dogrula(cidr, "kesif")
    kosu = Kosu("ag-kesfet", cidr, argv or ["ag", "kesfet", "--cidr", cidr], yineleme=["ag", "kesfet", cidr])
    tam = True
    onceki = son_envanter()
    bas = time.monotonic()
    nmap = adim.yer("nmap")
    # Kapsayıcıdaki nmap keşifte kullanılmaz: köprü ağından MAC görünmez, bağlantıyı aradaki vekil karşılarsa olmayan
    # adres de "var" görünür. Yerleşik yoklama bu makinenin kendi ağından bakar.
    if nmap == "yerel":
        cihazlar, tam = _nmap(kosu, "nmap-kesif.xml", ["-sn", "-n"], [cidr], adim.zaman_asimi())
        kaynak = "nmap"
    else:
        kosu.atla("nmap", "kapsayıcıdan keşif güvenilir değil (yerleşik TCP yoklaması kullanıldı)" if nmap else
                  "nmap yok (yerleşik TCP yoklaması kullanıldı)")
        if ag.num_addresses > AZAMI_YERLESIK_ADRES:
            raise kapsam.KapsamHata(f"yerleşik yoklama için ağ çok geniş (en çok {AZAMI_YERLESIK_ADRES} adres)")
        cihazlar = _yerlesik_kesif(ag)
        kosu.tamam("yerlesik-tcp-yoklama", round(time.monotonic() - bas, 2), len(cihazlar))
        kaynak = "yerlesik"
    # ip neigh: MAC adresleri ve ARP tablosunda görülen ama yanıt vermeyen cihazlar
    var = {c["ip"]: c for c in cihazlar}
    for ip, mac in komsular().items():
        try:
            if ipaddress.ip_address(ip) not in ag:
                continue
        except ValueError:
            continue
        if ip in var:
            var[ip]["mac"] = var[ip]["mac"] or mac
        else:
            var[ip] = {"ip": ip, "mac": mac, "uretici": "", "ad": "", "durum": "arp", "portlar": []}
    cihazlar = sorted(var.values(), key=lambda c: ipaddress.ip_address(c["ip"]))
    for c in cihazlar:
        c["uretici"] = c.get("uretici") or uretici(c.get("mac", ""))
        c["portlar_tarandi"] = False
    adlari_coz(cihazlar, kosu)
    veri = {"tur": "kesfet", "zaman": time.strftime("%Y-%m-%dT%H:%M:%S"), "cidr": cidr, "kaynak": kaynak,
            "cihazlar": cihazlar}
    kosu.ek["cihaz_sayisi"] = len(cihazlar)
    if tam:  # yarım keşif envantere girerse `ag fark` duran cihazları kaybolmuş gösterir
        kosu.ek["envanter"] = str(envanter_yaz(veri))
    b = []
    if onceki and onceki.get("cidr") == cidr:
        eski = {_anahtar(c) for c in onceki.get("cihazlar", [])}
        for c in cihazlar:
            if _anahtar(c) not in eski:
                b.append(bulgu.yeni("yerlesik", "ag", "bilgi", f"Yeni cihaz: {c['ip']} {c.get('uretici', '')}".strip(),
                                    c["ip"], cidr, kural=f"yeni-cihaz|{_anahtar(c)}",
                                    aciklama="Önceki envanterde olmayan cihaz.", kanit=f"mac={c.get('mac', '')}",
                                    oneri="Tanımıyorsanız modem arayüzünden engelleyin ve Wi-Fi parolasını "
                                          "değiştirin."))
    return kosu.bitir(b)


# --- tara -----------------------------------------------------------------------------------------------

def _yerlesik_port_tarama(ip: str) -> tuple[list[dict], bool]:
    """(açık portlar, cihaz hiç yanıt verdi mi)."""
    with ThreadPoolExecutor(32) as h:
        durumlar = list(h.map(lambda port: bekci.tcp_yokla(ip, port, "kesif", zaman=0.8), YERLESIK_PORTLAR))
    acik = [p for p, d in zip(YERLESIK_PORTLAR, durumlar) if d == "acik"]
    return [{"port": p, "proto": "tcp", "durum": "open", "servis": "", "urun": "", "surum": "", "betikler": {}}
            for p in acik], any(d != "yok" for d in durumlar)


def _panel_denetimi(ip: str, port: int, sema: str, hedef: str, yanitsiz: list | None = None) -> list[dict]:
    url = f"{sema}://{ip}:{port}/"
    try:
        y = bekci.http_istek(url, "kesif", zaman=5, azami_govde=200_000)
    except (OSError, kapsam.KapsamHata):
        if yanitsiz is not None:  # bakılamadı: eski panel bulgusu düzelmiş sayılmasın
            yanitsiz.append(f"{ip}:{port}")
        return []
    govde = y["govde"].decode("utf-8", errors="replace")
    if not PANEL_DESENI.search(govde):
        return []
    baslik = BASLIK_DESENI.search(govde)
    kanit = f"HTTP {y['durum']}; başlık: {baslik.group(1).strip()[:80] if baslik else '-'}"
    if sema == "http" and re.search(r"(?i)type=[\"']?password", govde):
        return [bulgu.yeni("yerlesik", "ag", "orta", "Yönetim paneli şifrelemesiz HTTP üzerinden", f"{ip}:{port}",
                           hedef, kural="panel-http", aciklama="Giriş formu HTTPS olmadan sunuluyor.", kanit=kanit,
                           oneri="Paneli yalnız HTTPS ile sunun, varsayılan parolayı değiştirin, uzaktan (WAN) "
                                 "yönetimi kapatın.", kaynak=["CWE-319"])]
    return [bulgu.yeni("yerlesik", "ag", "dusuk", "Yönetim paneli erişilebilir", f"{ip}:{port}", hedef,
                       kural="panel", aciklama="Giriş/yönetim arayüzü yerel ağdan erişilebilir.", kanit=kanit,
                       oneri="Varsayılan parolayı değiştirin; WAN'dan erişimi kapatın; misafir ağından erişilemesin.")]


def _yalniz_loopback() -> set[int]:
    """Bu makinede yalnız loopback'i dinleyen TCP portları: 127.0.0.1 taramasında açık görünür ama ağdan ulaşılamaz."""
    if not araclar.bul("ss"):
        return set()
    try:
        r = araclar.calistir(["ss", "-H", "-tln"], zaman_asimi=20)
    except araclar.AracHata:
        return set()
    # -t tek protokol olunca ss protokol sütununu yazmaz.
    satirlar = "\n".join(s if s.startswith("tcp") else f"tcp {s}" for s in r["stdout"].splitlines())
    dinleyen = yerel.ss_ayristir(satirlar)
    acik = {d["port"] for d in dinleyen if not (_bu_makine(d["adres"].removeprefix("::ffff:")) or d["adres"] == "::1")}
    return {d["port"] for d in dinleyen} - acik


def port_bulgulari(c: dict, hedef: str, panel: bool = True, yanitsiz: list | None = None) -> list[dict]:
    sonuc = []
    ip = c["ip"]
    for p in c.get("portlar", []):
        port = p["port"]
        kural_port = port if port in PORT_KURALLARI else SERVIS_KURALLARI.get(p.get("servis", ""))
        urun = " ".join(x for x in (p.get("servis"), p.get("urun"), p.get("surum")) if x)
        betik = "; ".join(f"{k}: {v}" for k, v in (p.get("betikler") or {}).items())
        if kural_port in PORT_KURALLARI:
            ciddiyet, kural, baslik, oneri, kaynak = PORT_KURALLARI[kural_port]
            sonuc.append(bulgu.yeni("nmap" if urun else "yerlesik", "ag", ciddiyet, f"{baslik} ({ip}:{port})",
                                    f"{ip}:{port}", hedef, kural=kural, aciklama=urun or "açık port",
                                    kanit=betik or urun, oneri=oneri, kaynak=kaynak))
        if "smb-security-mode" in (p.get("betikler") or {}) and "message_signing: disabled" in \
                p["betikler"]["smb-security-mode"]:
            sonuc.append(bulgu.yeni("nmap", "ag", "orta", f"SMB imzalama kapalı ({ip}:{port})", f"{ip}:{port}",
                                    hedef, kural="smb-imza", kanit=p["betikler"]["smb-security-mode"],
                                    oneri="SMB imzalamayı zorunlu yapın."))
        if panel and (port in WEB_PORTLARI or p.get("servis") in ("http", "https", "http-proxy", "https-alt")):
            sema = WEB_PORTLARI.get(port) or ("https" if "https" in p.get("servis", "") or "ssl" in
                                              p.get("servis", "") else "http")
            sonuc += _panel_denetimi(ip, port, sema, hedef, yanitsiz)
    return sonuc


def _hedefler(host: str | None, ad: str | None, bu_makine: bool) -> list[tuple[str, dict]]:
    """izin.tara_hedefleri ağdaki cihazları verir; `bu_makine` kayıtlıysa bu makineyi de ekler."""
    kayit = izin.ip_cihazi("127.0.0.1") if bu_makine and not (host or ad) else None
    try:
        return izin.tara_hedefleri(host, ad) + ([("127.0.0.1", kayit)] if kayit else [])
    except kapsam.KapsamHata:  # ağda görünen cihaz yok
        if kayit is None:
            raise
        return [("127.0.0.1", kayit)]


def _cihaz_bulgulari(kosu, c: dict, kayit: dict, hedef: str, yanitsiz: list) -> list[dict]:
    """Bir cihazın port kuralları ve zayıf ayar bulguları. Zayıf ayar denetimi patlarsa port bulguları kalır."""
    gizli = _yalniz_loopback() if _bu_makine(c["ip"]) else set()
    if kapali := sorted(gizli & {p["port"] for p in c["portlar"]}):
        kosu.atla("yalniz-loopback", f"ağdan ulaşılamayan portlar denetlenmedi: {', '.join(map(str, kapali))}")
        c = {**c, "portlar": [p for p in c["portlar"] if p["port"] not in gizli]}
    b = port_bulgulari(c, hedef, yanitsiz=yanitsiz)
    try:
        z = zayif.denetle(c, kayit, hedef, yanitsiz)
    except Exception as e:  # tek cihazdaki beklenmeyen yanıt bütün taramayı düşürmesin
        kosu.hata("zayif-ayar", f"{c['ip']}: {type(e).__name__}: {e}")
        return b
    for x in z:
        x["adim"] = "zayif-ayar"
    kosu.ek.setdefault("zayif_bakilan", []).append(c["ip"])
    return b + z


def tara(host: str | None = None, derin: bool = False, argv: list[str] | None = None,
         ad: str | None = None, bu_makine: bool = False) -> dict:
    """Port/servis ve zayıf ayar taraması; yalnız kayıtlı cihazlar. Kapsamdaki ağ taramayı değil yalnız keşfi açar."""
    if derin and not (host or ad):
        raise kapsam.KapsamHata("--derin tek cihaz ister: --cihaz <ad> ya da --host <ip>")
    onceki = son_envanter() or {"cihazlar": [], "cidr": ""}
    hedefler = _hedefler(host, ad, bu_makine)
    hostlar = [ip for ip, _ in hedefler]
    # Hedef parmak izine girer: açık cihaz sayısına ya da son keşfedilen ağa göre değişmemeli.
    hedef = hostlar[0] if host or ad else "kayitli-cihazlar"
    komut = argv or ["ag", "tara"] + (["--host", host] if host else []) + (["--cihaz", ad] if ad else []) + (
        ["--derin"] if derin else []) + (["--yerel"] if bu_makine else [])
    kosu = Kosu("ag-tara", hedef, komut, yineleme=["ag", "tara", str(derin), *sorted(k["id"] for _, k in hedefler)])
    bas = time.monotonic()
    nmap = adim.yer("nmap")
    if nmap:
        bayraklar = ["-sT", "-sV", *(["-p-"] if derin else ["--top-ports", "1000"]), "--script", NMAP_BETIKLERI, "-n",
                     "-Pn"]
        gruplar = [("nmap-tara.xml", hostlar)]
        if nmap == "kap" and any(map(_bu_makine, hostlar)) and not all(map(_bu_makine, hostlar)):
            # Köksüz motor bu makineye ulaşamayabilir; o hata ağdaki cihazların taramasını düşürmesin.
            gruplar = [("nmap-tara.xml", [ip for ip in hostlar if not _bu_makine(ip)]),
                       ("nmap-tara-yerel.xml", [ip for ip in hostlar if _bu_makine(ip)])]
        cihazlar = []
        for dosya, grup in gruplar:
            cihazlar += _nmap(kosu, dosya, bayraklar, grup, adim.zaman_asimi() * (4 if derin else 1))[0]
    else:
        kosu.atla("nmap", "nmap yok (yerleşik TCP port taraması kullanıldı)")
        cihazlar = []
        for ip in hostlar:
            try:
                portlar, yanit = _yerlesik_port_tarama(ip)
            except kapsam.KapsamHata as e:  # öteki cihazların sonucu kaybolmasın
                kosu.hata("cihaz-kimligi", str(e))
                continue
            cihazlar.append({"ip": ip, "mac": "", "uretici": "", "ad": "", "durum": "up",
                             "portlar": portlar, "yanit": yanit})
        kosu.tamam("yerlesik-port", round(time.monotonic() - bas, 2), sum(len(c["portlar"]) for c in cihazlar))
    # Tarama sürerken IP başka cihaza geçtiyse sonuç yanlış cihaza yazılmasın.
    def hala_ayni(ip, k):
        try:
            return izin.ip_cihazi(ip) == k
        except kapsam.KapsamHata:
            return False
    b, yanitsiz, taranan = [], [], {c["ip"]: c for c in cihazlar}
    cihazlar, zayif_bas, zayif_sayisi = [], time.monotonic(), 0
    for ip, k in hedefler:
        yeni = []
        if ayni := hala_ayni(ip, k):
            if ip not in taranan:  # nmap yarım kaldı; hatası yukarıda yazıldı
                continue
            yeni = _cihaz_bulgulari(kosu, taranan[ip], k, hedef, yanitsiz)
            ayni = hala_ayni(ip, k)  # panel ve zayıf ayar istekleri de aynı cihaza gitmiş olmalı
        if not ayni:
            kosu.hata("cihaz-kimligi", f"{ip} tarama sırasında başka bir cihaza geçti ya da ağdan düştü; sonucu atıldı")
            continue
        b += yeni
        zayif_sayisi += sum(x.get("adim") == "zayif-ayar" for x in yeni)
        cihazlar.append(taranan[ip])
    if kosu.ek.get("zayif_bakilan"):
        kosu.tamam("zayif-ayar", round(time.monotonic() - zayif_bas, 2), zayif_sayisi)
    kimlikler = {ip: k["id"] for ip, k in hedefler}
    kosu.ek["taranan"] = {c["ip"]: kimlikler[c["ip"]] for c in cihazlar if c.pop("yanit", False)}
    if yanitsiz:
        kosu.ek["yanitsiz_panel"] = yanitsiz
    macler = {ip: k["kimlik"]["deger"] for ip, k in hedefler if k["kimlik"]["tur"] == "mac"}
    # envanteri port bilgisiyle güncelle (fark için)
    eski = {c["ip"]: c for c in onceki.get("cihazlar", [])}
    simdi, kaynak = time.strftime("%Y-%m-%dT%H:%M:%S"), "nmap" if nmap else "yerlesik"
    for c in cihazlar:
        c["mac"] = macler.get(c["ip"], "")
        e = eski.get(c["ip"], {})
        if e.get("mac") != c["mac"]:  # bu IP önceki envanterde başka cihazındı
            e = {}
        c["uretici"] = c.get("uretici") or e.get("uretici", "") or uretici(c["mac"])
        c["ad"] = c.get("ad") or e.get("ad", "")
        c["kimlik"] = kimlikler[c["ip"]]
        c["portlar_tarandi"] = c["ip"] in kosu.ek["taranan"]  # yanıt vermeyen cihazın portları bilinmiyor
        c["tarama"] = {"zaman": simdi, "kaynak": kaynak, "derin": derin, "kosu": kosu.ad,
                       "yanit": c["portlar_tarandi"]}
        eski = {ip: e for ip, e in eski.items() if _anahtar(e) != _anahtar(c)}  # IP'si değiştiyse eski satırı kalmasın
        eski[c["ip"]] = c
    veri = {"tur": "tara", "zaman": simdi, "cidr": onceki.get("cidr", ""), "kaynak": kaynak,
            "cihazlar": sorted(eski.values(), key=lambda c: ipaddress.ip_address(c["ip"]))}
    if cihazlar:
        kosu.ek["envanter"] = str(envanter_yaz(veri))
    kosu.ek["acik_port"] = {c["ip"]: [p["port"] for p in c["portlar"]] for c in cihazlar}
    return kosu.bitir(b)


# --- fark -----------------------------------------------------------------------------------------------

def _cihaz_metni(c: dict) -> str:
    return f"{c['ip']} {c.get('mac', '')} {c.get('uretici', '')}".strip()


def _kesif_farki(envler: list[tuple[str, dict]]) -> dict | None:
    """Son iki keşif (aynı ağ). `tur`süz eski envanterler tarama da olsa keşfin bütün cihazlarını taşır."""
    kesifler = [(ad, v) for ad, v in envler if v.get("tur", "kesfet") == "kesfet"]
    if not kesifler:
        return None
    ad, son = kesifler[-1]
    onceki = next((x for x in reversed(kesifler[:-1]) if x[1].get("cidr") == son.get("cidr")), None)
    if onceki is None:
        return None
    ca, cb = ([c for c in v.get("cihazlar", []) if _anahtar(c) != "yerel"] for v in (onceki[1], son))

    def olmayan(liste, oteki):
        anahtarlar = {_anahtar(c) for c in oteki}
        # Birinde MAC okunamadıysa aynı IP'deki cihaz aynı sayılır.
        return [_cihaz_metni(c) for c in liste if _anahtar(c) not in anahtarlar and not any(
            o["ip"] == c["ip"] and not (o.get("mac") and c.get("mac")) for o in oteki)]
    return {"onceki": onceki[0], "son": ad, "yeni": olmayan(cb, ca), "kaybolan": olmayan(ca, cb),
            "ayni_arac": onceki[1].get("kaynak") == son.get("kaynak")}


def _taramalar(envler: list[tuple[str, dict]]) -> dict[str, list[dict]]:
    """Cihaz anahtarı -> port taramaları (yeniden eskiye). Envanter taranmayan cihazların satırını da taşır; aynı
    koşunun taşınan kopyaları bir kez sayılır."""
    sonuc: dict[str, list[dict]] = {}
    for _, v in reversed(envler):
        for c in v.get("cihazlar", []):
            t = c.get("tarama")
            if t is None:
                if "tur" in v or not c.get("portlar_tarandi"):
                    continue
                t = {"zaman": v.get("zaman", ""), "kaynak": v.get("kaynak"), "derin": False, "kosu": None,
                     "yanit": True}
            liste = sonuc.setdefault(_anahtar(c), [])
            if t["kosu"] is None or all(x["kosu"] != t["kosu"] for x in liste):
                liste.append({**t, "cihaz": c})
    return sonuc


def _servis_metni(p: dict) -> str:
    return " ".join(x for x in (p.get("servis"), p.get("urun"), p.get("surum")) if x)


def _servis_degisti(e: dict, y: dict) -> bool:
    """Bu kez tanınamayan ürün değişiklik sayılmaz."""
    if e.get("servis") and y.get("servis") and e["servis"] != y["servis"]:
        return True
    return any(y.get(a) and e.get(a, "") != y[a] for a in ("urun", "surum"))


def _bulgu_farki(o: dict, s: dict) -> dict[str, list[str]] | None:
    """İki taramanın aynı cihazdaki bulguları, port ve kuralla eşlenir (IP değişmiş olabilir). Koşusu yoksa None."""
    kosular = []
    for t in (o, s):
        yol = kosu_bul(t["kosu"]) if t["kosu"] else None
        if yol is None or yol.name != t["kosu"]:
            return None
        bulgular = {}
        for b in bulgular_oku(yol):
            ip, _, port = b["konum"].rpartition(":")
            if ip == t["cihaz"]["ip"] and b["durum"] not in ("kabul", "yanlis-pozitif"):
                bulgular[port, b.get("kural") or b["baslik"]] = b
        kosular.append((kosu_oku(yol), bulgular, t["cihaz"]["ip"]))
    (eb, eski, eip), (yb, yeni, yip) = kosular
    f = {"yeni_bulgu": [], "ilk_kez_bakilan": [], "gorulmeyen_bulgu": [], "bakilamayan_bulgu": []}
    for liste, oteki, b1, b2, ip2, bakildi, bakilamadi in (
            (yeni, eski, yb, eb, eip, "yeni_bulgu", "ilk_kez_bakilan"),
            (eski, yeni, eb, yb, yip, "gorulmeyen_bulgu", "bakilamayan_bulgu")):
        for k, b in liste.items():
            if k not in oteki:
                alan = bakildi if karsilastir.cihaza_bakildi(b1, b2, b, ip2) else bakilamadi
                f[alan].append(f"{b['id']} {b['ciddiyet']} {b['baslik']} ({b['konum']})")
    return f


def fark(kosu_adi: str | None = None, kesif: bool = True) -> dict:
    """Bir öncekine göre değişenler. Her cihazın son port taraması, aynı araç ve derinlikteki bir öncekiyle
    karşılaştırılır. `kosu_adi` verilirse yalnız o koşuda taranan cihazlar; `kesif=False` cihaz listesini atlar."""
    envler = [(p.name, v) for p in envanterler() if isinstance(v := ayar.json_oku(p, None), dict)]
    f = {"yeterli": False, "envanter_sayisi": len(envler), "yeni_cihaz": [], "kaybolan_cihaz": [], "yeni_port": [],
         "kapanan_port": [], "servis_degisen": [], "yeni_bulgu": [], "ilk_kez_bakilan": [], "gorulmeyen_bulgu": [],
         "bakilamayan_bulgu": [], "karsilastirilamayan": [], "onceki_yok": [], "karsilastirilan": []}
    k = _kesif_farki(envler) if kesif else None
    if k:
        f.update(yeterli=True, onceki=k["onceki"], son=k["son"], yeni_cihaz=k["yeni"], kaybolan_cihaz=k["kaybolan"])
        if not k["ayni_arac"]:
            f["karsilastirilamayan"].append("cihaz listesi: iki keşif farklı araçla yapıldı, fark yanıltabilir")
    for liste in _taramalar(envler).values():
        s = liste[0]
        ip = s["cihaz"]["ip"]
        if kosu_adi and s["kosu"] != kosu_adi:
            continue
        if not s["yanit"]:
            f["karsilastirilamayan"].append(f"{ip}: son taramada yanıt vermedi, portlarına bakılamadı")
            continue
        eskiler = [t for t in liste[1:] if t["yanit"]]
        if not eskiler:
            f["onceki_yok"].append(ip)
            continue
        o = next((t for t in eskiler if (t["kaynak"], t["derin"]) == (s["kaynak"], s["derin"])), None)
        if o is None:
            neden = "araçla" if eskiler[0]["kaynak"] != s["kaynak"] else "derinlikte"
            f["karsilastirilamayan"].append(f"{ip}: önceki tarama farklı {neden} yapıldı, fark yanıltırdı")
            continue
        f["yeterli"] = True
        f["karsilastirilan"].append({"ip": ip, "onceki": o["zaman"], "son": s["zaman"]})
        pa, pb = ({p["port"]: p for p in t["cihaz"].get("portlar", [])} for t in (o, s))
        f["yeni_port"] += [f"{ip}:{p}" for p in sorted(pb.keys() - pa.keys())]
        f["kapanan_port"] += [f"{ip}:{p}" for p in sorted(pa.keys() - pb.keys())]
        f["servis_degisen"] += [f"{ip}:{p} {_servis_metni(pa[p]) or '?'} → {_servis_metni(pb[p])}"
                                for p in sorted(pa.keys() & pb.keys()) if _servis_degisti(pa[p], pb[p])]
        bf = _bulgu_farki(o, s)
        if bf is None:
            f["karsilastirilamayan"].append(f"{ip}: önceki taramanın bulgu kaydı yok, yalnız portlar karşılaştırıldı")
        for alan, metinler in (bf or {}).items():
            f[alan] += metinler
    return f


# --- denetle --------------------------------------------------------------------------------------------

def _kayitsizlar(envanter: dict, kayitlar: list[dict]) -> list[str]:
    macler = {k["kimlik"]["deger"] for k in kayitlar if k["kimlik"]["tur"] == "mac"}
    bizim = {r.get("prefsrc") for r in _rotalar()} if any(k["kimlik"]["tur"] == "yerel" for k in kayitlar) else set()
    return [_cihaz_metni(c) for c in envanter.get("cihazlar", [])
            if c.get("mac") not in macler and c["ip"] not in bizim]


def denetle(host: str | None = None, derin: bool = False, ad: str | None = None) -> dict:
    """Keşif (ev ağı kapsamdaysa), kayıtlı cihazların taraması ve bir öncekine göre fark. Hiçbir cihazı kendisi eklemez.

    Kendi koşusu yoktur: yineleme bekçisi kesfet ve tara'yı kendi adlarıyla birer kez sayar.
    """
    tek = bool(host or ad)
    if derin and not tek:
        raise kapsam.KapsamHata("--derin tek cihaz ister: --cihaz <ad> ya da --host <ip>")
    s = {"kesif": None, "kesif_notu": "", "tara": None, "tara_notu": "", "kayitsiz": [], "bakilamayan_cihaz": [],
         "fark": None}
    kayitlar = [k for k in cihaz.oku() if k["kimlik"]["tur"] in ("mac", "yerel")]
    envanter = None
    if not tek:
        try:
            s["kesif"] = kesfet()
            if "envanter" in s["kesif"]["ek"]:
                envanter = ayar.json_oku(Path(s["kesif"]["ek"]["envanter"]), {})
                s["kayitsiz"] = _kayitsizlar(envanter, kayitlar)
        except (kapsam.KapsamHata, sinir.SinirHata) as e:
            s["kesif_notu"] = str(e)
        if not kayitlar:
            s["tara_notu"] = ("kayıtlı cihaz yok, hiçbir cihaz taranmadı. Sizin olanı ekleyin: guvenlik cihaz ekle "
                              "<ad> --sinif <sınıf> --ip <ip> (bu makine için --yerel)")
            s["fark"] = fark(kosu_adi="-", kesif=envanter is not None)
            return s
    try:
        s["tara"] = tara(host, derin, None, ad, bu_makine=not tek)
    except (kapsam.KapsamHata, sinir.SinirHata) as e:
        if tek:
            raise
        s["tara_notu"] = str(e)  # keşfin sonucu kaybolmasın
    taranan = set(s["tara"]["ek"]["taranan"].values()) if s["tara"] else set()
    if not tek:
        s["bakilamayan_cihaz"] = [k["ad"] for k in kayitlar if k["id"] not in taranan]
    s["fark"] = fark(kosu_adi=s["tara"]["ad"] if s["tara"] else "-", kesif=envanter is not None)
    return s
