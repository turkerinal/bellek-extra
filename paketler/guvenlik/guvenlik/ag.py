"""Ev ağı: cihaz keşfi, port/servis taraması, envanter farkı. Root gerektiren tarama türleri kullanılmaz.

- kesfet: nmap -sn (root'suz: TCP bağlantı yoklaması) ya da yerleşik TCP yoklaması; MAC'ler `ip neigh`ten,
  üretici nmap'in MAC önek dosyasından (varsa), ad ters DNS'ten (yalnız çözümleyici kapsamdaysa).
- tara: yalnız kayıtlı cihazlar (cihaz.py). nmap -sT -sV --top-ports 1000 (derin: -p-) --script "default and safe";
  yoksa yerleşik TCP taraması.
  Açık porta göre kural tabanlı bulgular (telnet, SMB, UPnP, yönetim paneli...).
- fark: son iki envanter.
"""

import ipaddress
import json
import re
import socket
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from . import adim, araclar, ayar, ayristicilar, bekci, bulgu, izin, kapsam, sinir
from .izin import komsular
from .kosu import Kosu

YOKLAMA_PORTLARI = (80, 443, 22, 445, 139, 53, 8080, 62078, 5000, 7000, 8009, 1883, 554)
YERLESIK_PORTLAR = (21, 22, 23, 25, 53, 80, 81, 110, 111, 135, 139, 143, 443, 445, 554, 631, 993, 1883, 1900, 2375,
                    2376, 3000, 3306, 3389, 5000, 5432, 5900, 6379, 7547, 8000, 8008, 8080, 8081, 8443, 8888, 9000,
                    9100, 9200, 11211, 27017, 49152, 62078)
WEB_PORTLARI = {80: "http", 81: "http", 8000: "http", 8008: "http", 8080: "http", 8081: "http", 8888: "http",
                3000: "http", 9000: "http", 443: "https", 8443: "https"}
MAC_ONEK_DOSYALARI = ("/usr/share/nmap/nmap-mac-prefixes",)
AZAMI_YERLESIK_ADRES = 4096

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
                          r"<title>[^<]*(?:gateway|router|modem|camera|kamera|nas|printer)")


# --- yardımcılar ----------------------------------------------------------------------------------------

def yerel_alt_ag() -> str | None:
    """`ip -j route`tan ilk özel IPv4 bağlantı ağı."""
    if not araclar.bul("ip"):
        return None
    try:
        r = araclar.calistir(["ip", "-j", "route", "show"], zaman_asimi=10)
        rotalar = json.loads(r["stdout"] or "[]")
    except (araclar.AracHata, ValueError):
        return None
    for rt in rotalar:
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
    return sorted(kok.glob("envanter-*.json"), key=lambda p: p.name)


def son_envanter() -> dict | None:
    return ayar.json_oku(ayar.ag_dizini() / "son.json", None)


def _anahtar(c: dict) -> str:
    return c.get("mac") or c.get("ip", "")


def _nmap(kosu, dosya: str, bayraklar: list[str], hedefler: list[str], sure: int) -> tuple[list[dict], bool]:
    """(cihazlar, tamamlandı mı). Yarım kalan taramada bitmiş cihazların sonucu korunur ama adım hata sayılır."""
    cikti = kosu.ham_yol(dosya)
    r = araclar.calistir([araclar.bul("nmap"), *bayraklar, *sinir.arac_bayraklari("nmap"), "-oX", str(cikti),
                         *hedefler],
                         zaman_asimi=sure)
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
    if araclar.bul("nmap"):
        cihazlar, tam = _nmap(kosu, "nmap-kesif.xml", ["-sn", "-n"], [cidr], adim.zaman_asimi())
        kaynak = "nmap"
    else:
        kosu.atla("nmap", "nmap yok (yerleşik TCP yoklaması kullanıldı)")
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
    veri = {"zaman": time.strftime("%Y-%m-%dT%H:%M:%S"), "cidr": cidr, "kaynak": kaynak, "cihazlar": cihazlar}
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
    baslik = re.search(r"(?is)<title>(.*?)</title>", govde)
    kanit = f"HTTP {y['durum']}; başlık: {baslik.group(1).strip()[:80] if baslik else '-'}"
    if sema == "http" and re.search(r"(?i)type=[\"']?password", govde):
        return [bulgu.yeni("yerlesik", "ag", "orta", "Yönetim paneli şifrelemesiz HTTP üzerinden", f"{ip}:{port}",
                           hedef, kural="panel-http", aciklama="Giriş formu HTTPS olmadan sunuluyor.", kanit=kanit,
                           oneri="Paneli yalnız HTTPS ile sunun, varsayılan parolayı değiştirin, uzaktan (WAN) "
                                 "yönetimi kapatın.", kaynak=["CWE-319"])]
    return [bulgu.yeni("yerlesik", "ag", "dusuk", "Yönetim paneli erişilebilir", f"{ip}:{port}", hedef,
                       kural="panel", aciklama="Giriş/yönetim arayüzü yerel ağdan erişilebilir.", kanit=kanit,
                       oneri="Varsayılan parolayı değiştirin; WAN'dan erişimi kapatın; misafir ağından erişilemesin.")]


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


def tara(host: str | None = None, derin: bool = False, argv: list[str] | None = None,
         ad: str | None = None) -> dict:
    """Port/servis taraması; yalnız kayıtlı cihazlar. Kapsamdaki ağ taramayı değil yalnız keşfi açar."""
    if derin and not (host or ad):
        raise kapsam.KapsamHata("--derin tek cihaz ister: --cihaz <ad> ya da --host <ip>")
    onceki = son_envanter() or {"cihazlar": [], "cidr": ""}
    hedefler = izin.tara_hedefleri(host, ad)
    hostlar = [ip for ip, _ in hedefler]
    # Hedef parmak izine girer: o an kaç cihazın açık olduğuna göre değişmemeli.
    hedef = hostlar[0] if host or ad else onceki.get("cidr") or "kayitli-cihazlar"
    komut = argv or ["ag", "tara"] + (["--host", host] if host else []) + (["--cihaz", ad] if ad else []) + (
        ["--derin"] if derin else [])
    kosu = Kosu("ag-tara", hedef, komut, yineleme=["ag", "tara", str(derin), *sorted(k["id"] for _, k in hedefler)])
    bas = time.monotonic()
    nmap = araclar.bul("nmap")
    if nmap:
        cihazlar, _ = _nmap(kosu, "nmap-tara.xml", ["-sT", "-sV", *(["-p-"] if derin else ["--top-ports", "1000"]),
                                                    "--script", "default and safe", "-n", "-Pn"],
                            hostlar, adim.zaman_asimi() * (4 if derin else 1))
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
    ayni = {ip for ip, k in hedefler if hala_ayni(ip, k)}
    for ip in sorted(set(hostlar) - ayni):
        kosu.hata("cihaz-kimligi", f"{ip} tarama sırasında başka bir cihaza geçti ya da ağdan düştü; sonucu atıldı")
    cihazlar = [c for c in cihazlar if c["ip"] in ayni]
    b, yanitsiz = [], []
    for c in cihazlar:
        b += port_bulgulari(c, hedef, yanitsiz=yanitsiz)
    kimlikler = {ip: k["id"] for ip, k in hedefler}
    kosu.ek["taranan"] = {c["ip"]: kimlikler[c["ip"]] for c in cihazlar if c.pop("yanit", False)}
    if yanitsiz:
        kosu.ek["yanitsiz_panel"] = yanitsiz
    macler = {ip: k["kimlik"]["deger"] for ip, k in hedefler if k["kimlik"]["tur"] == "mac"}
    # envanteri port bilgisiyle güncelle (fark için)
    eski = {c["ip"]: c for c in onceki.get("cihazlar", [])}
    for c in cihazlar:
        c["mac"] = macler.get(c["ip"], "")
        e = eski.get(c["ip"], {})
        if e.get("mac") != c["mac"]:  # bu IP önceki envanterde başka cihazındı
            e = {}
        c["uretici"] = c.get("uretici") or e.get("uretici", "") or uretici(c["mac"])
        c["ad"] = c.get("ad") or e.get("ad", "")
        c["portlar_tarandi"] = True
        eski[c["ip"]] = c
    veri = {"zaman": time.strftime("%Y-%m-%dT%H:%M:%S"), "cidr": onceki.get("cidr", ""),
            "kaynak": "nmap" if nmap else "yerlesik",
            "cihazlar": sorted(eski.values(), key=lambda c: ipaddress.ip_address(c["ip"]))}
    if cihazlar:
        kosu.ek["envanter"] = str(envanter_yaz(veri))
    kosu.ek["acik_port"] = {c["ip"]: [p["port"] for p in c["portlar"]] for c in cihazlar}
    return kosu.bitir(b)


# --- fark -----------------------------------------------------------------------------------------------

def fark() -> dict:
    liste = envanterler()
    if len(liste) < 2:
        return {"yeterli": False, "envanter_sayisi": len(liste)}
    a, b = ayar.json_oku(liste[-2], {}), ayar.json_oku(liste[-1], {})
    ea = {_anahtar(c): c for c in a.get("cihazlar", [])}
    eb = {_anahtar(c): c for c in b.get("cihazlar", [])}
    yeni = [eb[k] for k in eb if k not in ea]
    kaybolan = [ea[k] for k in ea if k not in eb]
    yeni_port, kapanan_port = [], []
    for k in eb:
        if k in ea and ea[k].get("portlar_tarandi") and eb[k].get("portlar_tarandi"):
            pa = {p["port"] for p in ea[k].get("portlar", [])}
            pb = {p["port"] for p in eb[k].get("portlar", [])}
            yeni_port += [f"{eb[k]['ip']}:{p}" for p in sorted(pb - pa)]
            kapanan_port += [f"{eb[k]['ip']}:{p}" for p in sorted(pa - pb)]
    return {"yeterli": True, "onceki": liste[-2].name, "son": liste[-1].name,
            "yeni_cihaz": [f"{c['ip']} {c.get('mac', '')} {c.get('uretici', '')}".strip() for c in yeni],
            "kaybolan_cihaz": [f"{c['ip']} {c.get('mac', '')} {c.get('uretici', '')}".strip() for c in kaybolan],
            "yeni_port": yeni_port, "kapanan_port": kapanan_port}
