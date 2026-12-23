"""Ev ağı: cihaz keşfi, port/servis taraması, envanter farkı. Root gerektiren tarama türleri kullanılmaz.

- kesfet: kurulu nmap'in -sn'i (root'suz: TCP bağlantı yoklaması) ya da yerleşik TCP yoklaması; MAC'ler `ip neigh`ten,
  üretici nmap'in MAC önek dosyasından (varsa), ad ters DNS'ten (yalnız çözümleyici kapsamdaysa).
- tara: yalnız kayıtlı cihazlar (cihaz.py). nmap -sT -sV --top-ports 1000 (derin: -p-) ve salt okunur betikler, kurulu
  değilse kapsayıcıdan; o da yoksa yerleşik TCP taraması. Açık porta göre kural tabanlı bulgular (telnet, SMB,
  UPnP, yönetim paneli...) ve zayıf ayar denetimi (zayif.py).
- fark: son iki keşif, her cihazın son iki port taraması ve bulguları.
- denetle: hepsi tek komutta.
"""

import contextlib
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
# Tek tek kaynağı okunmuş, salt okunur betikler. Sınıf adı (default, safe) kullanılmaz: safe sayılan jdwp-info hedefte
# kod çalıştırır, ftp-bounce cihazı üçüncü bir siteye bağlatır. ftp-anon adsız giriş yapıp yalnız dizini listeler.
NMAP_BETIKLERI = ("smb-protocols", "smb2-security-mode", "smb-security-mode", "ftp-anon", "ssl-cert", "http-title")
# -sV, "version" sınıfındaki betikleri kendiliğinden ekler (ör. mqtt-subscribe ileti okur); TCP'de istek atanları 7'nin
# altındaki yoğunlukta çalışmaz. smbnoguest: SMB kitaplığı boş parolalı guest oturumu denemesin.
NMAP_BETIK_BAYRAKLARI = ("--version-intensity", "6", "--script", ",".join(NMAP_BETIKLERI), "--script-args",
                         "smbnoguest=1")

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
# Yalnız görünen metinde ve başlıkta aranır: dosya adı (vue-router.js) ya da betik içi sözcük panel göstermez.
PANEL_DESENI = re.compile(r"(?i)login|giri[sş]|admin|router|modem|yönetim|yonetim")
PANEL_BASLIGI = re.compile(r"(?i)gateway|camera|kamera|\bnas\b|printer")


TUM_CIHAZLAR = "kayitli-cihazlar"
AZAMI_PANEL_ISTEGI = 20    # cihaz başına web portu
AZAMI_PANEL_SURESI = 90.0  # cihaz başına toplam saniye
# Sanal köprüler ve VPN'ler ev ağı değildir. "br0" ev ağı köprüsü olabilir; docker'ınki "br-<numara>"dır.
SANAL_AYGIT = re.compile(r"docker|br-|veth|virbr|podman|cni|lxc|lxd|incus|vmnet|vboxnet")
VPN_AYGIT = re.compile(r"tun|tap|wg|ppp|tailscale|zt|nordlynx|proton|utun|ipsec|vpn")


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
    """Özel IPv4 bağlantı ağı. Varsayılan yolun aygıtındaki ağ önce gelir (o bir VPN değilse); sanal köprüler, VPN'ler
    ve bağlantısı olmayan aygıtlar sona kalır."""
    rotalar = _rotalar()
    cikis = {h.get("dev") for r in rotalar if r.get("dst") == "default" for h in (r, *(r.get("nexthops") or []))}

    def sira(r):
        dev = r.get("dev") or ""
        if VPN_AYGIT.match(dev) or "linkdown" in (r.get("flags") or []):
            return 2
        return 0 if dev and dev in cikis else 2 if SANAL_AYGIT.match(dev) else 1
    for rt in sorted(rotalar, key=sira):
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


def _ayni_cihaz(ip: str, kayit: dict) -> bool:
    """IP şu anda hâlâ bu kayıtlı cihazın mı? Kapsamdaki ağda IP başka cihaza geçse de istek izinli olurdu."""
    try:
        return izin.ip_cihazi(ip) == kayit
    except kapsam.KapsamHata:
        return False


def _anahtar(c: dict) -> str:
    """Cihazı envanterler arasında tanıtan değer. Eski biçimde kimlik numarası yoktu; bu makinede ikisi de "yerel"."""
    if _bu_makine(c.get("ip", "")):
        return "yerel"
    return c.get("mac") or c.get("kimlik") or c.get("ip", "")


def _nmap(kosu, dosya: str, bayraklar: list[str], hedefler: list[str], sure: int,
          onceki: dict[str, set[int]] | None = None) -> tuple[list[dict], bool]:
    """(cihazlar, tamamlandı mı). Yarım kalan taramada bitmiş cihazların sonucu korunur ama adım hata sayılır.
    `onceki`: ip -> önceki taramada açık portlar; şimdi yanıtsız kalanları cihazın `bakilamayan_port`una yazılır."""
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
    cihazlar = ayristicilar.nmap.envanter(metin, onceki)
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
            raise kapsam.KapsamHata("yerel alt ağ bulunamadı; ağı elle verin: guvenlik ag kesfet --cidr <ağ>")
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

def _yerlesik_port_tarama(ip: str, kayit: dict) -> tuple[list[dict], bool, list[int]]:
    """(açık portlar, cihaz hiç yanıt verdi mi, önceki taramada açık olup bu kez yanıtsız kalan portlar)."""
    def yokla(port, zaman):
        if not _ayni_cihaz(ip, kayit):
            raise kapsam.KapsamHata(f"{ip} tarama sırasında başka bir cihaza geçti ya da ağdan düştü")
        return bekci.tcp_yokla(ip, port, "kesif", zaman=zaman)

    with ThreadPoolExecutor(32) as h:
        durum = dict(zip(YERLESIK_PORTLAR, h.map(lambda p: yokla(p, 0.8), YERLESIK_PORTLAR)))
        sessiz = [p for p, d in durum.items() if d == "yok"]  # tek kayıp paket portu kapalı göstermesin
        durum.update(zip(sessiz, h.map(lambda p: yokla(p, 1.5), sessiz)))
    portlar = [{"port": p, "proto": "tcp", "durum": "open", "servis": "", "urun": "", "surum": "", "betikler": {}}
               for p, d in durum.items() if d == "acik"]
    # Duvarın hep sessizce düşürdüğü portlar listeyi doldurmasın: belirsiz olan yalnız az önce açık bilinendir.
    belirsiz = sorted(_onceki_acik(ip, kayit) & {p for p, d in durum.items() if d == "yok"})
    return portlar, any(d != "yok" for d in durum.values()), belirsiz


def _onceki_acik(ip: str, kayit: dict) -> set[int]:
    """Cihazın yanıt verdiği son taramadaki açık portlar (bu IP'de tarama yoksa eski IP'sindeki)."""
    anahtar = "yerel" if _bu_makine(ip) else kayit["kimlik"]["deger"]
    gecmis = [t["cihaz"] for t in _taramalar(_envanter_icerikleri()).get(anahtar, []) if t["yanit"]]
    c = next((c for c in gecmis if c["ip"] == ip), gecmis[0] if gecmis else {})
    return {p["port"] for p in c.get("portlar", [])}


def _panel_bulgulari(kosu, c: dict, kayit: dict, hedef: str, yanitsiz: list) -> list[dict]:
    """Web portlarında yönetim paneli. Her istekten önce cihaz kimliği denetlenir; sınırdan sonrası bakılamadı olur."""
    ip, sonuc = c["ip"], []
    isler = [(p["port"], "https" if p.get("tunel") == "ssl" or re.search("https|ssl", p.get("servis") or "")
              else WEB_PORTLARI.get(p["port"], "http"))
             for p in c.get("portlar", [])
             if p["port"] in WEB_PORTLARI or p.get("servis") in ("http", "https", "http-proxy", "https-alt")]
    bitis, web_portlari = time.monotonic() + AZAMI_PANEL_SURESI, {p for p, _ in isler}
    for i, (port, sema) in enumerate(isler):
        kalan = bitis - time.monotonic()
        ayni = _ayni_cihaz(ip, kayit)
        if i >= AZAMI_PANEL_ISTEGI or kalan <= 0 or not ayni:
            yanitsiz += [f"{ip}:{p}" for p, _ in isler[i:]]
            if ayni:  # kimlik değiştiyse çağıran cihazın bütün sonucunu atar
                kosu.atla("panel", f"{ip}: istek ya da süre sınırı doldu, {len(isler) - i} web portuna bakılmadı")
            break
        try:
            sonuc += _panel_denetimi(ip, port, sema, hedef, yanitsiz, min(20.0, kalan), kayit, web_portlari)
        except AssertionError:
            raise
        except Exception as e:  # bozuk yanıt öteki portların ve cihazların sonucunu düşürmesin
            yanitsiz.append(f"{ip}:{port}")
            kosu.hata("panel", f"{ip}:{port}: {type(e).__name__}")
    return sonuc


def _panel_denetimi(ip: str, port: int, sema: str, hedef: str, yanitsiz: list | None = None, toplam: float = 20.0,
                    kayit: dict | None = None, web_portlari=()) -> list[dict]:
    """Sayfayı zayif.py'nin okuyucusuyla alır: aynı IP ve porttaki yönlendirme ve çerçeve izlenir, sıkıştırma açılır."""
    yanitsiz = [] if yanitsiz is None else yanitsiz
    try:
        z = zayif._Denetim({"ip": ip}, kayit or izin.ip_cihazi(ip), hedef, yanitsiz)
        z.bitis, z.web_portlari = time.monotonic() + toplam, {port, *web_portlari}
        y, yol, tam = z._sayfa(port, sema, "/")
        if sema == "http" and y["durum"] == 400 and b"https" in y["govde"].lower():
            sema = "https"
            y, yol, tam = z._sayfa(port, sema, "/")
        sayfalar, tam = z._cerceveler(port, sema, y, yol, tam)
    except (OSError, ValueError, kapsam.KapsamHata, zayif._Sinir):
        tam, sayfalar = False, []
    if not tam:  # bakılamadı: eski panel bulgusu düzelmiş sayılmasın
        yanitsiz += {f"{ip}:{port}"} - set(yanitsiz)
    ham = "\n".join(m for _, m in sayfalar)
    metin = " | ".join(zayif._gorunur(m) for _, m in sayfalar)
    basliklar = " | ".join(x[:300] for x in zayif._BASLIK.findall(ham)[:zayif.AZAMI_CERCEVE + 1])
    giris_alani = zayif.GIRIS_ALANI.search(ham)
    if not (giris_alani or PANEL_DESENI.search(metin) or PANEL_BASLIGI.search(basliklar)):
        return []
    # Başlıkta ağ adı ya da seri numarası olabilir: kanıta yalnız tanınan marka girer.
    marka = next((ad for ad, desen in zayif.MARKALAR if desen.search(basliklar)), None)
    kanit = f"HTTP {y['durum']}" + (f"; marka: {marka}" if marka else "")
    if sema == "http" and giris_alani:
        return [bulgu.yeni("yerlesik", "ag", "orta", "Yönetim paneli şifrelemesiz HTTP üzerinden", f"{ip}:{port}",
                           hedef, kural="panel-http", aciklama="Giriş formu HTTPS olmadan sunuluyor.", kanit=kanit,
                           oneri="Paneli yalnız HTTPS ile sunun, varsayılan parolayı değiştirin, uzaktan (WAN) "
                                 "yönetimi kapatın.", kaynak=["CWE-319"])]
    return [bulgu.yeni("yerlesik", "ag", "dusuk", "Yönetim paneli erişilebilir", f"{ip}:{port}", hedef,
                       kural="panel", aciklama="Giriş/yönetim arayüzü yerel ağdan erişilebilir.", kanit=kanit,
                       oneri="Varsayılan parolayı değiştirin; WAN'dan erişimi kapatın; misafir ağından erişilemesin.")]


def _dinleyenler() -> tuple[set[int], set[int]] | None:
    """Bu makinenin TCP portları: (yalnız loopback'i dinleyenler, 127.0.0.1'i dinlemeyip yalnız ağ adresini
    dinleyenler). İlki 127.0.0.1 taramasında açık görünür ama ağdan ulaşılamaz; ikincisi taramada görünmez.
    `ss` okunamazsa None."""
    if not araclar.bul("ss"):
        return None
    try:
        r = araclar.calistir(["ss", "-H", "-tln"], zaman_asimi=20)
    except araclar.AracHata:
        return None
    if r["kod"] != 0 or r["zaman_asimi"]:
        return None
    # -t tek protokol olunca ss protokol sütununu yazmaz.
    satirlar = "\n".join(s if s.startswith("tcp") else f"tcp {s}" for s in r["stdout"].splitlines())
    loopback, dort, ag_ = set(), set(), set()
    for d in yerel.ss_ayristir(satirlar):
        adres = d["adres"].removeprefix("::ffff:")
        if _bu_makine(adres) or adres == "::1":
            loopback.add(d["port"])
        else:
            ag_.add(d["port"])
        if _bu_makine(adres) or adres in yerel.GENIS_ADRESLER:
            dort.add(d["port"])
    return loopback - ag_, ag_ - dort


def _hedef_adlari(ip: str) -> tuple[str, str]:
    """Aynı cihazın bulgusunda koşunun yazabileceği iki hedef: tek cihaz ya da bütün kayıtlı cihazlar."""
    return ip, TUM_CIHAZLAR


def port_bulgulari(c: dict, hedef: str) -> list[dict]:
    sonuc = []
    ip = c["ip"]
    for p in c.get("portlar", []):
        port = p["port"]
        kural_port = port if port in PORT_KURALLARI else SERVIS_KURALLARI.get(p.get("servis", ""))
        if kural_port != port and p.get("tunel") == "ssl" and "CWE-319" in PORT_KURALLARI.get(kural_port, [()])[-1]:
            kural_port = None  # TLS içindeki servis (ör. 8883'te MQTT) "şifresiz" değildir
        urun = _servis_metni(p)
        if kural_port in PORT_KURALLARI:
            ciddiyet, kural, baslik, oneri, kaynak = PORT_KURALLARI[kural_port]
            # Araç adı parmak izine girer; nmap'le de yerleşik taramayla da bulunsa aynı bulgudur. 0.3 servis
            # tanındığında "nmap" yazıyordu: o iz ek olarak taşınır ki eski işaretler ve kapanmalar eşleşsin.
            b = bulgu.yeni("yerlesik", "ag", ciddiyet, f"{baslik} ({ip}:{port})", f"{ip}:{port}", hedef, kural=kural,
                           aciklama=urun or "açık port", kanit=urun, oneri=oneri, kaynak=kaynak)
            b["ek_parmak_izleri"] = [bulgu.parmak_izi("nmap", kural, f"{ip}:{port}", h) for h in _hedef_adlari(ip)]
            if p.get("yalniz_ag"):
                b["adim"] = "loopback-ayrimi"
            sonuc.append(b)
        if "message_signing: disabled" in (p.get("betikler") or {}).get("smb-security-mode", ""):
            sonuc.append(bulgu.yeni("nmap", "ag", "orta", f"SMB imzalama kapalı ({ip}:{port})", f"{ip}:{port}",
                                    hedef, kural="smb-imza", kanit="smb-security-mode: message_signing: disabled",
                                    oneri="SMB imzalamayı zorunlu yapın."))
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


def _loopback_ayir(kosu, c: dict) -> None:
    """Bu makinenin port listesini ağdan görünene çevirir: yalnız loopback'i dinleyen çıkar, yalnız ağ adresini
    dinleyen eklenir."""
    d = _dinleyenler()
    kosu.ek["loopback_ayrimi"] = c["loopback_ayrimi"] = d is not None
    if d is None:
        kosu.atla("loopback-ayrimi", "ss yok ya da okunamadı: ağa açık olmayan portlar ayrılamadı, yalnız ağ adresini "
                                     "dinleyen servislere bakılamadı")
        return
    gizli, yalniz_ag = d
    portlar = {p["port"] for p in c["portlar"]}
    if kapali := sorted(gizli & portlar):
        kosu.atla("yalniz-loopback", f"ağdan ulaşılamayan portlar denetlenmedi: {', '.join(map(str, kapali))}")
    if eksik := sorted(yalniz_ag - portlar):
        kosu.atla("yalniz-ag-adresi", "yalnız ağ adresini dinleyen portlar 127.0.0.1'den denetlenemedi (yalnız port "
                                      f"kuralları uygulandı): {', '.join(map(str, eksik))}")
    c["portlar"] = [p for p in c["portlar"] if p["port"] not in gizli] + [
        {"port": p, "proto": "tcp", "durum": "open", "servis": "", "urun": "", "surum": "", "betikler": {},
         "yalniz_ag": True} for p in eksik]


def _cihaz_bulgulari(kosu, c: dict, kayit: dict, hedef: str, yanitsiz: list) -> list[dict]:
    """Bir cihazın port kuralları, panel ve zayıf ayar bulguları. Bir adım patlarsa ötekilerin sonucu kalır."""
    if _bu_makine(c["ip"]):
        _loopback_ayir(kosu, c)
    b = port_bulgulari(c, hedef)
    ulasilan = {**c, "portlar": [p for p in c["portlar"] if not p.get("yalniz_ag")]}
    b += _panel_bulgulari(kosu, ulasilan, kayit, hedef, yanitsiz)
    yanitsiz += [f"{c['ip']}:{p['port']}" for p in c["portlar"] if p.get("yalniz_ag")]
    try:
        z = zayif.denetle(ulasilan, kayit, hedef, yanitsiz)
    except AssertionError:
        raise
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
    with contextlib.suppress(ValueError):
        if ipaddress.ip_address((host or "").strip("[]")).version == 6:
            raise kapsam.KapsamHata(f"IPv6 adresi taranmıyor: {host}. Cihazın IPv4 adresini ya da --cihaz <ad> verin")
    onceki = son_envanter() or {"cihazlar": [], "cidr": ""}
    hedefler = _hedefler(host, ad, bu_makine)
    hostlar = [ip for ip, _ in hedefler]
    # Hedef parmak izine girer: açık cihaz sayısına ya da son keşfedilen ağa göre değişmemeli.
    hedef = hostlar[0] if host or ad else TUM_CIHAZLAR
    komut = argv or ["ag", "tara"] + (["--host", host] if host else []) + (["--cihaz", ad] if ad else []) + (
        ["--derin"] if derin else []) + (["--yerel"] if bu_makine else [])
    kosu = Kosu("ag-tara", hedef, komut, yineleme=["ag", "tara", str(derin), *sorted(k["id"] for _, k in hedefler)])
    bas = time.monotonic()
    nmap = adim.yer("nmap")
    b, yanitsiz = [], []
    if nmap:
        bayraklar = ["-sT", "-sV", *(["-p-"] if derin else ["--top-ports", "1000"]), *NMAP_BETIK_BAYRAKLARI, "-n",
                     "-Pn"]
        gruplar = [("nmap-tara.xml", hostlar)]
        if nmap == "kap" and any(map(_bu_makine, hostlar)) and not all(map(_bu_makine, hostlar)):
            # Köksüz motor bu makineye ulaşamayabilir; o hata ağdaki cihazların taramasını düşürmesin.
            gruplar = [("nmap-tara.xml", [ip for ip in hostlar if not _bu_makine(ip)]),
                       ("nmap-tara-yerel.xml", [ip for ip in hostlar if _bu_makine(ip)])]
        cihazlar, acikti = [], {ip: _onceki_acik(ip, k) for ip, k in hedefler}
        for dosya, grup in gruplar:
            cihazlar += _nmap(kosu, dosya, bayraklar, grup, adim.zaman_asimi() * (4 if derin else 1), acikti)[0]
        yanitsiz += [f"{c['ip']}:{p}" for c in cihazlar for p in c.get("bakilamayan_port", [])]
    else:
        kosu.atla("nmap", "nmap yok (yerleşik TCP port taraması kullanıldı)")
        cihazlar = []
        for ip, k in hedefler:
            try:
                portlar, yanit, belirsiz = _yerlesik_port_tarama(ip, k)
            except kapsam.KapsamHata as e:  # öteki cihazların sonucu kaybolmasın
                kosu.hata("cihaz-kimligi", str(e))
                continue
            yanitsiz += [f"{ip}:{p}" for p in belirsiz]
            cihazlar.append({"ip": ip, "mac": "", "uretici": "", "ad": "", "durum": "up",
                             "portlar": portlar, "yanit": yanit, "bakilamayan_port": belirsiz})
        kosu.tamam("yerlesik-port", round(time.monotonic() - bas, 2), sum(len(c["portlar"]) for c in cihazlar))
    taranan = {c["ip"]: c for c in cihazlar}
    cihazlar, zayif_bas, zayif_sayisi = [], time.monotonic(), 0
    for ip, k in hedefler:
        yeni = []
        if ayni := _ayni_cihaz(ip, k):  # tarama sürerken IP el değiştirdiyse sonuç yanlış cihaza yazılmasın
            if ip not in taranan:  # nmap yarım kaldı; hatası yukarıda yazıldı
                continue
            yeni = _cihaz_bulgulari(kosu, taranan[ip], k, hedef, yanitsiz)
            ayni = _ayni_cihaz(ip, k)  # panel ve zayıf ayar istekleri de aynı cihaza gitmiş olmalı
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
    komsu = komsular() if macler else {}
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
                       "yanit": c["portlar_tarandi"], "loopback_ayrimi": c.pop("loopback_ayrimi", None),
                       "bakilamayan_port": c.pop("bakilamayan_port", [])}
        # IP'si değiştiyse eski satırı kalmasın; cihazın hâlâ taşıdığı ikinci IP kalır.
        eski = {ip: e for ip, e in eski.items() if _anahtar(e) != _anahtar(c) or komsu.get(ip) == c["mac"]}
        eski[c["ip"]] = c
    veri = {"tur": "tara", "zaman": simdi, "cidr": onceki.get("cidr", ""), "kaynak": kaynak,
            "cihazlar": sorted(eski.values(), key=lambda c: ipaddress.ip_address(c["ip"]))}
    if cihazlar:
        kosu.ek["envanter"] = str(envanter_yaz(veri))
    for x in b:
        x["cihaz"] = kimlikler[x["konum"].rpartition(":")[0]]  # IP el değiştirince işareti yeni cihaza geçmesin
        # `ag tara --host` ile verilen kabul işareti `ag denetle`de de geçsin
        izler = [bulgu.parmak_izi(x["arac"], x["kural"], x["konum"], h)
                 for h in _hedef_adlari(x["konum"].rpartition(":")[0])]
        x["ek_parmak_izleri"] = [i for i in dict.fromkeys([*x.get("ek_parmak_izleri", []), *izler])
                                 if i != x["parmak_izi"]]
    kosu.ek["acik_port"] = {c["ip"]: [p["port"] for p in c["portlar"]] for c in cihazlar}
    return kosu.bitir(b)


# --- fark -----------------------------------------------------------------------------------------------

def _cihaz_metni(c: dict) -> str:
    return f"{c['ip']} {c.get('mac', '')} {c.get('uretici', '')}".strip()


def _envanter_icerikleri() -> list[tuple[str, dict]]:
    return [(p.name, v) for p in envanterler() if isinstance(v := ayar.json_oku(p, None), dict)]


def _eslesmeyen(liste: list[dict], oteki: list[dict]) -> list[dict]:
    """`oteki`nde karşılığı olmayan cihazlar. Aynı MAC birden çok IP taşıyabilir: önce aynı IP, sonra IP'si değişen."""
    kalan, acikta = list(oteki), []
    for c in liste:
        # Birinde MAC okunamadıysa aynı IP'deki cihaz aynı sayılır.
        es = next((o for o in kalan if o["ip"] == c["ip"] and (
            _anahtar(o) == _anahtar(c) or not (o.get("mac") and c.get("mac")))), None)
        if es is None:
            acikta.append(c)
        else:
            kalan.remove(es)
    sonuc = []
    for c in acikta:
        es = next((o for o in kalan if _anahtar(o) == _anahtar(c)), None)
        if es is None:
            sonuc.append(c)
        else:
            kalan.remove(es)
    return sonuc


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
    return {"onceki": onceki[0], "son": ad, "onceki_zaman": onceki[1].get("zaman") or onceki[0],
            "yeni": [_cihaz_metni(c) for c in _eslesmeyen(cb, ca)],
            "kaybolan": [_cihaz_metni(c) for c in _eslesmeyen(ca, cb)],
            "ayni_arac": onceki[1].get("kaynak") == son.get("kaynak")}


def _taramalar(envler: list[tuple[str, dict]]) -> dict[str, list[dict]]:
    """Cihaz anahtarı -> port taramaları (yeniden eskiye). Envanter taranmayan cihazların satırını da taşır; aynı
    koşunun taşınan kopyaları bir kez sayılır. Aynı MAC'in iki IP'si iki ayrı taramadır."""
    sonuc: dict[str, list[dict]] = {}
    for _, v in reversed(envler):
        for c in v.get("cihazlar", []):
            t = c.get("tarama")
            if t is None:
                if "tur" in v or not c.get("portlar_tarandi"):
                    continue
                # 0.3 derinliği yazmıyordu.
                t = {"zaman": v.get("zaman", ""), "kaynak": v.get("kaynak"), "derin": None, "kosu": None,
                     "yanit": True}
            liste = sonuc.setdefault(_anahtar(c), [])
            if t["kosu"] is None or all((x["kosu"], x["cihaz"]["ip"]) != (t["kosu"], c["ip"]) for x in liste):
                liste.append({**t, "cihaz": c})
    return sonuc


def _tarama_ciftleri(envler: list[tuple[str, dict]]) -> list[tuple[dict, list[dict]]]:
    """Her cihaz adresinin son taraması ve ondan eskileri. Bırakılmış IP'nin geçmişi cihazın yeni IP'sine geçer."""
    ciftler = []
    for anahtar, liste in _taramalar(envler).items():
        # Son envanterdeki IP'ler günceldir; iki IP'li cihazda ikisi de oradadır.
        guncel = next({c["ip"] for c in v.get("cihazlar", []) if _anahtar(c) == anahtar} for _, v in reversed(envler)
                      if any(_anahtar(c) == anahtar for c in v.get("cihazlar", [])))
        ipler = list(dict.fromkeys(t["cihaz"]["ip"] for t in liste))
        for ip in [i for i in ipler if i in guncel] or ipler[:1]:
            n, son = next((n, t) for n, t in enumerate(liste) if t["cihaz"]["ip"] == ip)
            ciftler.append((son, [t for t in liste[n + 1:] if t["cihaz"]["ip"] == ip or (
                t["cihaz"]["ip"] not in guncel and t["kosu"] != son["kosu"])]))
    return ciftler


def _karsilastirilir(t: dict) -> tuple:
    """İki tarama ancak bunlar aynıysa karşılaştırılır; yoksa bakılmayan port kapanmış, ayrılmayan yeni görünürdü."""
    return t["kaynak"], t["derin"], t.get("loopback_ayrimi")


def _servis_metni(p: dict) -> str:
    return " ".join(x for x in (p.get("servis"), p.get("urun"), p.get("surum")) if x)


def _servis_degisti(e: dict, y: dict) -> bool:
    """Bu kez tanınamayan ürün değişiklik sayılmaz."""
    if e.get("servis") and y.get("servis") and e["servis"] != y["servis"]:
        return True
    return any(y.get(a) and e.get(a, "") != y[a] for a in ("urun", "surum"))


def _bulgu_farki(o: dict, s: dict) -> dict[str, list[str]] | None:
    """İki taramanın aynı cihazdaki bulguları, port ve kuralla (IP değişmiş olabilir) ya da kimlikle eşlenir.
    Koşusu yoksa None."""
    kosular = []
    for t in (o, s):
        yol = kosu_bul(t["kosu"]) if t["kosu"] else None
        if yol is None or yol.name != t["kosu"]:
            return None
        bulgular = {}
        for b in bulgular_oku(yol):
            ip, _, port = b["konum"].rpartition(":")
            if ip == t["cihaz"]["ip"]:
                bulgular[port, b.get("kural") or b["baslik"]] = b
        kosular.append((kosu_oku(yol), bulgular, t["cihaz"]["ip"]))
    (eb, eski, eip), (yb, yeni, yip) = kosular
    f = {"yeni_bulgu": [], "ilk_kez_bakilan": [], "gorulmeyen_bulgu": [], "bakilamayan_bulgu": []}
    for liste, oteki, b1, b2, ip2, bakildi, bakilamadi in (
            (yeni, eski, yb, eb, eip, "yeni_bulgu", "ilk_kez_bakilan"),
            (eski, yeni, eb, yb, yip, "gorulmeyen_bulgu", "bakilamayan_bulgu")):
        izler = karsilastir.izler(oteki.values())  # kimi bulgunun konumu değişir, kimliği değişmez
        for k, b in liste.items():
            if k not in oteki and not karsilastir.goruldu(b, izler) and b["durum"] not in ("kabul", "yanlis-pozitif"):
                alan = bakildi if karsilastir.cihaza_bakildi(b1, b2, b, ip2) else bakilamadi
                f[alan].append(f"{b['id']} {b['ciddiyet']} {b['baslik']} ({b['konum']})")
    return f


def fark(kosu_adi: str | None = None, kesif: bool = True) -> dict:
    """Bir öncekine göre değişenler. Her cihazın son port taraması, aynı araç ve derinlikteki bir öncekiyle
    karşılaştırılır. `kosu_adi` verilirse yalnız o koşuda taranan cihazlar; `kesif=False` cihaz listesini atlar."""
    envler = _envanter_icerikleri()
    f = {"yeterli": False, "envanter_sayisi": len(envler), "yeni_cihaz": [], "kaybolan_cihaz": [], "yeni_port": [],
         "kapanan_port": [], "servis_degisen": [], "yeni_bulgu": [], "ilk_kez_bakilan": [], "gorulmeyen_bulgu": [],
         "bakilamayan_bulgu": [], "karsilastirilamayan": [], "onceki_yok": [], "karsilastirilan": []}
    k = _kesif_farki(envler) if kesif else None
    if k:
        f.update(yeterli=True, onceki=k["onceki"], son=k["son"], yeni_cihaz=k["yeni"], kaybolan_cihaz=k["kaybolan"],
                 onceki_kesif=k["onceki_zaman"])
        if not k["ayni_arac"]:
            f["karsilastirilamayan"].append("cihaz listesi: iki keşif farklı araçla yapıldı, fark yanıltabilir")
    for s, gecmis in _tarama_ciftleri(envler):
        ip = s["cihaz"]["ip"]
        if kosu_adi and s["kosu"] != kosu_adi:
            continue
        if not s["yanit"]:
            f["karsilastirilamayan"].append(f"{ip}: son taramada yanıt vermedi, portlarına bakılamadı")
            continue
        eskiler = [t for t in gecmis if t["yanit"]]
        if not eskiler:
            f["onceki_yok"].append(ip)
            continue
        o = next((t for t in eskiler if s["derin"] is not None and _karsilastirilir(t) == _karsilastirilir(s)), None)
        if o is None:
            e = eskiler[0]
            neden = ("farklı araçla yapıldı" if e["kaynak"] != s["kaynak"] else
                     "0.3 biçiminde, derinliği bilinmiyor" if None in (e["derin"], s["derin"]) else
                     "farklı derinlikte yapıldı" if e["derin"] != s["derin"] else
                     "ağa açık portları farklı biçimde ayırdı (ss)")
            f["karsilastirilamayan"].append(f"{ip}: önceki tarama {neden}; port farkı yanıltırdı")
            continue
        f["yeterli"] = True
        f["karsilastirilan"].append({"ip": ip, "onceki": o["zaman"], "son": s["zaman"]})
        pa, pb = ({p["port"]: p for p in t["cihaz"].get("portlar", [])} for t in (o, s))
        # Belirsiz port: ondan önceki taramada açıktı, o taramada yanıt vermedi.
        ba, bb = (set(t.get("bakilamayan_port") or []) for t in (o, s))
        f["yeni_port"] += [f"{ip}:{p}" for p in sorted(pb.keys() - pa.keys() - ba)]
        f["kapanan_port"] += [f"{ip}:{p}" for p in sorted((pa.keys() | ba) - pb.keys() - bb)]
        if bb:
            f["karsilastirilamayan"].append(f"{ip}: önceden açık port yanıt vermedi: {', '.join(map(str, sorted(bb)))}")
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
    s = {"kesif": None, "kesif_notu": "", "kesif_hatasi": False, "tara": None, "tara_notu": "", "kayitsiz": [],
         "bakilamayan_cihaz": [], "fark": None}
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
        except (araclar.AracHata, OSError, ValueError) as e:  # keşif yarıda kaldı; kayıtlı cihazlar yine taranır
            s["kesif_notu"], s["kesif_hatasi"] = f"{type(e).__name__}: {e}", True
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
    if not tek and s["tara"]:
        s["bakilamayan_cihaz"] = [k["ad"] for k in kayitlar if k["id"] not in taranan]
    s["fark"] = fark(kosu_adi=s["tara"]["ad"] if s["tara"] else "-", kesif=envanter is not None)
    return s
