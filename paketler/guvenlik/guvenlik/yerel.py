"""Yerel makine denetimi (root'suz): lynis --quick, ss ile tüm arayüzleri dinleyen portlar, güvenlik duvarı.

Ağa istek göndermez; lynis'in dış sorguları (sürüm, DNS, paket güncellemesi) profil ile kapatılır.
"""

import ipaddress
import os
import re
import shlex
import socket
import time
import xml.etree.ElementTree as ET
from pathlib import Path

from . import adim, araclar, ayar, bulgu
from .ayristicilar import lynis
from .kosu import Kosu

DUVAR_BIRIMLERI = ("nftables", "firewalld", "ufw", "iptables")
GENIS_ADRESLER = ("0.0.0.0", "*", "[::]", "::")

UFW_VARSAYILAN = Path("/etc/default/ufw")
UFW_AYAR = Path("/etc/ufw/ufw.conf")
FIREWALLD_DIZINI = Path("/etc/firewalld")
FIREWALLD_PAKET = Path("/usr/lib/firewalld")
NFTABLES_AYAR = Path("/etc/nftables.conf")
IPV6_ADRESLERI = Path("/proc/net/if_inet6")
GOLGE = Path("/etc/shadow")
PACMAN_ESITLEME = Path("/var/lib/pacman/sync")
NSSWITCH = Path("/etc/nsswitch.conf")
HOSTS = Path("/etc/hosts")
RESOLVED_SOKETI = Path("/run/systemd/resolve/io.systemd.Resolve")

# lynis'in kendi arama sırası (/usr/bin/lynis ve DiscoverProfiles).
LYNIS_KAYNAKLARI = (Path("/usr/local/include/lynis"), Path("/usr/local/lynis/include"),
                    Path("/usr/share/lynis/include"))
LYNIS_PROFIL_DIZINLERI = (Path("/usr/local/etc/lynis"), Path("/etc/lynis"), Path("/usr/local/lynis"))
# Ağa çıkan lynis testleri: DNS sunucusuna dig, dnsdomainname, paket deposu ve zafiyet veritabanı, loghost.
# ntpq, resolvectl, showmount ve BIND testleri yalnız bu makinedeki servise sorar.
LYNIS_DIS_TESTLER = ("NAME-4028", "NETW-2704", "NETW-2705", "LOGG-2152", "PKGS-7312", "PKGS-7322", "PKGS-7330",
                     "PKGS-7352", "PKGS-7354", "PKGS-7378", "PKGS-7381", "PKGS-7383", "PKGS-7386", "PKGS-7392",
                     "PKGS-7393", "PKGS-7394", "PKGS-7395")
# Testlerin dışında da paket yöneticisi çağrılır (PackageIsInstalled); depo erişimi kapalı bir vekile düşsün.
_VEKIL = "http://127.0.0.1:9"
LYNIS_ORTAMI = {**{k: _VEKIL for k in ("http_proxy", "https_proxy", "ftp_proxy", "all_proxy", "HTTP_PROXY",
                                      "HTTPS_PROXY", "ALL_PROXY")}, "no_proxy": "", "NO_PROXY": "",
                 "DOCKER_HOST": "unix:///var/run/docker.sock"}  # docker'ın seçili bağlamı uzak makine olabilir
GUNCELLEME_NOTU = "dış sorgular kapalı: güncelleme durumu denetlenmedi"


def ss_ayristir(metin: str) -> list[dict]:
    """`ss -H -tulpn` çıktısı → [{"proto", "adres", "port", "surec"}] (yalnız dinleyenler)."""
    sonuc = []
    for satir in metin.splitlines():
        p = satir.split()
        if len(p) < 5:
            continue
        proto, durum = p[0], p[1]
        if proto == "tcp" and durum != "LISTEN":
            continue
        if proto == "udp" and durum not in ("UNCONN", "LISTEN"):
            continue
        yerel = p[4]
        adres, _, port = yerel.rpartition(":")
        adres = re.sub(r"%\S+$", "", adres).strip("[]")
        surec = ""
        m = re.search(r'users:\(\("([^"]+)"', satir)
        if m:
            surec = m.group(1)
        if port.isdigit():
            sonuc.append({"proto": proto, "adres": adres, "port": int(port), "surec": surec})
    return sonuc


def dinleyen_bulgulari(dinleyenler: list[dict], hedef: str) -> list[dict]:
    sonuc = []
    goruldu = set()
    for d in dinleyenler:
        if d["adres"] not in GENIS_ADRESLER:
            continue
        anahtar = (d["proto"], d["port"])
        if anahtar in goruldu:
            continue
        goruldu.add(anahtar)
        tehlikeli = d["port"] in (23, 21, 2375, 6379, 27017, 9200, 11211, 5900, 3389)
        ciddiyet = "yuksek" if tehlikeli else ("dusuk" if d["proto"] == "tcp" else "bilgi")
        sonuc.append(bulgu.yeni(
            "yerlesik", "yerel", ciddiyet, f"Tüm arayüzleri dinliyor: {d['proto']}/{d['port']} {d['surec']}".strip(),
            f"{hedef}:{d['proto']}/{d['port']}", hedef, kural=f"dinleyen|{d['proto']}|{d['port']}",
            aciklama="Servis yalnız localhost yerine bütün ağ arayüzlerinde dinliyor.",
            kanit=f"{d['adres']}:{d['port']} {d['surec']}",
            oneri="Gerekmiyorsa servisi kapatın ya da 127.0.0.1'e bağlayın; gerekiyorsa güvenlik duvarıyla "
                  "erişimi daraltın."))
    return sonuc


def duvar_durumu() -> dict:
    """systemctl is-active ile güvenlik duvarı birimleri (root gerekmez)."""
    if not araclar.bul("systemctl"):
        return {"okunabildi": False, "etkin": []}
    etkin = []
    for birim in DUVAR_BIRIMLERI:
        try:
            r = araclar.calistir(["systemctl", "is-active", birim], zaman_asimi=10)
        except araclar.AracHata:
            continue
        if r["stdout"].strip() == "active":
            etkin.append(birim)
    return {"okunabildi": True, "etkin": etkin}


def _oku(yol: Path) -> str | None:
    try:
        return yol.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None


def kabuk_atamalari(metin: str) -> dict[str, str | None]:
    """`AD=değer` satırları (kabuk dosyası çalıştırılmaz). Sonraki atama kazanır; çözülemeyen değer None."""
    sonuc: dict[str, str | None] = {}
    for satir in metin.splitlines():
        m = re.match(r"\s*(?:export\s+)?([A-Za-z_]\w*)=(.*)$", satir)
        if not m:
            continue
        ham = m.group(2)
        try:
            parca = shlex.split(ham, comments=True) if ham[:1].strip() else []
        except ValueError:
            parca = [None]
        deger = parca[0] if parca else ""
        sonuc[m.group(1)] = None if deger is None or re.search(r"[$`;&|]", deger) else deger
    return sonuc


def _genel_ipv6() -> bool:
    for satir in (_oku(IPV6_ADRESLERI) or "").splitlines():
        try:
            if ipaddress.IPv6Address(bytes.fromhex(satir.split()[0])).is_global:
                return True
        except (ValueError, IndexError):
            continue
    return False


def _ufw_karmasik(metin: str) -> bool:
    """Atama yalın bir satır değilse (koşul, `;` sonrası, başka dosya) değer çalıştırmadan bilinemez."""
    anahtar = r"\b(ENABLED|DEFAULT_INPUT_POLICY|IPV6)\b"
    for satir in metin.splitlines():
        satir = re.sub(r"(^|\s)#.*", "", satir)
        if re.match(r"\s*(\.|(source|eval|if|case|for|while|until)\b)", satir) or re.search(
                anahtar, re.sub(rf"^\s*(export\s+)?{anahtar}=", "", satir)):
            return True
    return False


def _ufw() -> dict:
    varsayilan, ayarlar = _oku(UFW_VARSAYILAN), _oku(UFW_AYAR)
    if varsayilan is None or ayarlar is None:
        yol = UFW_VARSAYILAN if varsayilan is None else UFW_AYAR
        return {"gelen": "okunamadi", "neden": f"{yol} okunamadı"}
    for yol, metin in ((UFW_VARSAYILAN, varsayilan), (UFW_AYAR, ayarlar)):
        if _ufw_karmasik(metin):
            return {"gelen": "okunamadi", "neden": f"{yol}: ayar yalın atama değil, okunamadı"}
    # ufw-init iki dosyayı bu sırayla yükler.
    a = {**kabuk_atamalari(varsayilan), **kabuk_atamalari(ayarlar)}
    etkin, gelen = a.get("ENABLED", ""), (a.get("DEFAULT_INPUT_POLICY") or "").upper()
    if etkin is None:
        return {"gelen": "okunamadi", "neden": f"{UFW_AYAR}: ENABLED çözülemedi"}
    if etkin not in ("yes", "YES"):
        return {"gelen": "etkin-degil", "kanit": f"{UFW_AYAR}: ENABLED={etkin or '(yok)'}"}
    ek = {"ipv6_kapali": True} if (a.get("IPV6") or "").lower() == "no" else {}
    if gelen not in ("ACCEPT", "ALLOW", "DROP", "DENY", "REJECT"):
        return {"gelen": "okunamadi", "neden": f"{UFW_VARSAYILAN}: DEFAULT_INPUT_POLICY çözülemedi", **ek}
    return {"gelen": "acik" if gelen in ("ACCEPT", "ALLOW") else "kapali",
            "kanit": f"{UFW_VARSAYILAN}: DEFAULT_INPUT_POLICY={gelen}", **ek}


def _firewalld_bolgeleri() -> dict[str, ET.Element | None]:
    """Bölge adı → tanım; /etc paketin tanımını ezer, okunamayan tanım None."""
    dosyalar = {p.stem: p for kok in (FIREWALLD_PAKET, FIREWALLD_DIZINI) for p in (kok / "zones").glob("*.xml")}
    sonuc: dict[str, ET.Element | None] = {}
    for ad, yol in dosyalar.items():
        try:
            sonuc[ad] = ET.fromstring(_oku(yol) or "")
        except ET.ParseError:
            sonuc[ad] = None
    return sonuc


def _genis_port(bolge: ET.Element) -> bool:
    for p in bolge.iter("port"):
        m = re.fullmatch(r"(\d+)-(\d+)", p.get("port") or "")
        if m and int(m[2]) - int(m[1]) >= 1000:
            return True
    return False


def _firewalld() -> dict:
    # firewall-cmd polkit parola penceresi açabilir; yalnız dosyaya bakılır.
    dosya = FIREWALLD_DIZINI / "firewalld.conf"
    metin = _oku(dosya)
    ad = kabuk_atamalari(metin or "").get("DefaultZone")
    if not ad:
        return {"gelen": "okunamadi", "neden": f"{dosya} okunamadı" if metin is None else f"{dosya}: DefaultZone yok"}
    bolgeler = _firewalld_bolgeleri()
    bolge = bolgeler.get(ad)
    if bolge is None:
        return {"gelen": "okunamadi", "neden": f"firewalld {ad} bölgesinin tanımı okunamadı"}
    d = {"kanit": f"{dosya}: DefaultZone={ad}, target={bolge.get('target') or 'default'}",
         "not": "NetworkManager'ın bağlantıya atadığı bölge bu dosyalarda görünmeyebilir."}
    if bolge.get("target") == "ACCEPT":
        if ad != "trusted":
            d["oneri"] = ("Önce gereken servisleri bu bölgede açın; SSH ile uzaktan bağlıysanız ilk olarak SSH'yi. "
                          f"Sonra: sudo firewall-cmd --permanent --zone={ad} --set-target=default ve "
                          "sudo firewall-cmd --reload. Komutları kendiniz çalıştırın.")
        return {"gelen": "acik", **d}
    if _genis_port(bolge):
        return {"gelen": "okunamadi", "neden": f"firewalld {ad} bölgesi geniş bir port aralığını açıyor"}
    for baska, x in bolgeler.items():
        if x is None or (x.get("target") == "ACCEPT" or _genis_port(x)) and (
                x.find("interface") is not None or x.find("source") is not None):
            return {"gelen": "okunamadi", "neden": f"firewalld {baska} bölgesi okunamadı ya da gelenleri geniş açıyor"}
    return {"gelen": "kapali", **d}


def _bloklar(metin: str, desen: str) -> list[tuple[re.Match, str]]:
    """`desen {` ile başlayan blokların (eşleşme, gövde) listesi; ayraçlar dengesizse ValueError."""
    sonuc = []
    for m in re.finditer(desen + r"\s*\{", metin):
        derinlik, i = 1, m.end()
        while derinlik:
            if i >= len(metin):
                raise ValueError("kapanmayan blok")
            derinlik += {"{": 1, "}": -1}.get(metin[i], 0)
            i += 1
        sonuc.append((m, metin[m.end():i - 1]))
    return sonuc


def _nft_genel_izin(govde: str) -> bool:
    """Koşulsuz ya da yalnız arayüze bağlı (lo dışında) `accept` kuralı var mı?"""
    sayac = r"\bcounter(\s+packets\s+\d+\s+bytes\s+\d+)?(?=\s)"
    gunluk = r"\blog(\s+(prefix|level|flags)\s+\S+)*(?=\s)"
    for kural in re.split(r"[;\n]|\bchain\s+[\w-]+\s*\{", govde):
        kural = re.sub(f"{sayac}|{gunluk}", "", kural)
        m = re.fullmatch(r"\s*(?:(?:meta\s+)?iif(?:name)?\s+((?:!=\s+)?(?:\{[^}]*\}|\S+))\s+)?accept[\s}]*", kural)
        if m and m[1] != "lo":
            return True
    return False


def _nftables() -> dict:
    metin = _oku(NFTABLES_AYAR)
    if metin is None:
        return {"gelen": "okunamadi", "neden": f"{NFTABLES_AYAR} okunamadı"}
    bilinmiyor = {"gelen": "okunamadi", "neden": f"{NFTABLES_AYAR}: gelen varsayılanı güvenle okunamadı"}
    metin = re.sub(r'\bcomment\s+"[^"\n]*"', "", metin)
    metin = re.sub(r'"([^"\n]*)"', lambda m: m[1] if re.fullmatch(r"[\w.*-]+", m[1]) else '""', metin)
    metin = re.sub(r"#[^\n]*", "", metin).rsplit("flush ruleset", 1)[-1]
    kapali, acik = set(), set()
    ilk = re.search(r"\btable\b[^\n{]*\{", metin)
    # Eklenen, dahil edilen ya da sonradan silinen kurallar sonucu değiştirebilir.
    if (re.search(r"^\s*(include|add|insert|create|reset)\b", metin, re.M)
            or ilk and re.search(r"^\s*(delete|destroy|flush)\b", metin[ilk.end():], re.M)):
        return bilinmiyor
    try:
        for tablo, govde in _bloklar(metin, r"\btable\s+(?:(ip|ip6|inet|arp|bridge|netdev)\s+)?[\w-]+"):
            aile = tablo.group(1) or "ip"
            if aile not in ("ip", "ip6", "inet"):
                continue
            for _, zincir in _bloklar(govde, r"\bchain\s+[\w-]+"):
                if not re.search(r"\btype\s+filter\s+hook\s+input\b", zincir):
                    continue
                m = re.search(r"\bpolicy\s+([^\s;]+)", zincir)
                ilke = m.group(1) if m else "accept"
                if ilke == "drop":
                    if _nft_genel_izin(govde if re.search(r"\b(jump|goto)\b", zincir) else zincir):
                        return bilinmiyor
                    kapali.add(aile)
                elif ilke == "accept" and not re.search(r"\b(drop|reject|jump|goto|queue)\b", zincir):
                    acik.add(aile)
                else:  # reddetme kuralla yapılıyor olabilir
                    return bilinmiyor
    except ValueError:
        return bilinmiyor
    if not acik and ("inet" in kapali or {"ip", "ip6"} <= kapali):
        return {"gelen": "kapali", "kanit": f"{NFTABLES_AYAR}: input policy drop"}
    if acik and not kapali:
        return {"gelen": "acik", "kanit": f"{NFTABLES_AYAR}: input policy accept"}
    return bilinmiyor


def duvar_varsayilanlari(etkin: list[str]) -> dict[str, dict]:
    """Etkin birimlerin kayıtlı gelen varsayılanı: {"gelen": acik|kapali|etkin-degil|okunamadi, ...}."""
    okuyucu = {"ufw": _ufw, "firewalld": _firewalld, "nftables": _nftables}
    return {b: okuyucu[b]() if b in okuyucu else {"gelen": "okunamadi", "neden": f"{b}: varsayılan okunamadı"}
            for b in etkin}


_DUVAR_ONERI = {
    "ufw": "Önce gerekenlere izin verin: SSH ile uzaktan bağlıysanız ilk olarak SSH; sonra yerel ağ servisleri "
           "(sudo ufw allow from <ağ> to any port <port> proto tcp), gereken UDP portları (proto udp) ve VPN. "
           "Ardından: sudo ufw default deny incoming. Komutları kendiniz çalıştırın.",
    "firewalld": "Önce gereken servisleri 'public' bölgesinde açın; SSH ile uzaktan bağlıysanız ilk olarak SSH'yi. "
                 "Sonra: sudo firewall-cmd --set-default-zone=public. Komutları kendiniz çalıştırın.",
    "nftables": "Önce /etc/nftables.conf içine kurulu bağlantı (established), loopback ve gereken yerel ağ izinlerini "
                "ekleyin; SSH ile uzaktan bağlıysanız ilk olarak SSH iznini. Sonra input zincirine 'policy drop' "
                "yazıp servisi kendiniz yeniden yükleyin.",
}


def _loopback(adres: str) -> bool:
    try:
        ip = ipaddress.ip_address(adres)
    except ValueError:
        return False
    return (getattr(ip, "ipv4_mapped", None) or ip).is_loopback


def duvar_bulgulari(durum: dict[str, dict], dinleyenler: list[dict] | None, hedef: str) -> list[dict]:
    """Birden fazla duvar etkinse paket hepsinden geçer: birinin gelen varsayılanı kapalıysa ötekiler bulgu değildir.

    `dinleyenler` None: okunamadı; açık servis olabileceği için ciddiyet düşürülmez."""
    portlar = sorted({d["port"] for d in dinleyenler or [] if d["proto"] == "tcp" and not _loopback(d["adres"])})
    ciddiyet = "yuksek" if portlar or dinleyenler is None else "orta"
    acik_metin = (f"Dışarı dinleyen TCP portları: {', '.join(map(str, portlar[:10]))}"
                  f"{' …' if len(portlar) > 10 else ''}." if portlar else "Dışarı dinleyen TCP servisi görülmedi.")
    if dinleyenler is None:
        acik_metin = "Dinleyen servisler okunamadı."
    not_ = "Bu, kayıtlı ayardır; yüklü kurallar yönetici izni olmadan okunamadı."
    kapali = any(d["gelen"] == "kapali" for d in durum.values())
    baska = any(d["gelen"] in ("acik", "okunamadi") for ad, d in durum.items() if ad != "ufw")
    sonuc = []
    for ad, d in durum.items():
        if d["gelen"] == "acik" and not kapali:
            sonuc.append(bulgu.yeni(
                "yerlesik", "yerel", ciddiyet,
                f"Güvenlik duvarı gelen bağlantıları varsayılan olarak kabul ediyor ({ad})", hedef, hedef,
                kural=f"guvenlik-duvari-gelen|{ad}", kanit=d["kanit"], oneri=d.get("oneri") or _DUVAR_ONERI[ad],
                aciklama=f"{ad} çalışıyor ama ayrıca engellenmeyen her gelen bağlantıya izin veriyor. {acik_metin} "
                         f"{not_} {d.get('not', '')}"))
        elif d["gelen"] == "etkin-degil" and not kapali and not baska:
            sonuc.append(bulgu.yeni(
                "yerlesik", "yerel", ciddiyet, "ufw birimi çalışıyor ama güvenlik duvarı etkin değil", hedef, hedef,
                kural="guvenlik-duvari-ufw-kapali", kanit=d["kanit"],
                aciklama=f"systemd birimi 'active' görünse de ufw kural yüklemiyor. {acik_metin} {not_}",
                oneri="Önce gerekenlere izin verin (SSH ile uzaktan bağlıysanız ilk olarak SSH; yerel ağ servisleri, "
                      "gereken UDP portları, VPN), sonra: sudo ufw default deny incoming ve sudo ufw enable. "
                      "Komutları kendiniz çalıştırın."))
        if d.get("ipv6_kapali") and _genel_ipv6():
            # Gelen varsayılan açıkken IPv6'yı ufw'ye vermek, şu an kapalı olan IPv6'yı da açar.
            once = "" if d["gelen"] == "kapali" else "Önce 'sudo ufw default deny incoming' çalıştırın. Sonra "
            sonuc.append(bulgu.yeni(
                "yerlesik", "yerel", "bilgi", "ufw IPv6 için kural yönetmiyor; makinede genel IPv6 adresi var", hedef,
                hedef, kural="guvenlik-duvari-ipv6|ufw", kanit=f"{UFW_VARSAYILAN}: IPV6=no",
                aciklama="ufw bu ayarda başlarken IPv6'yı loopback dışında kapatır; yazdığınız ufw kuralları IPv6'ya "
                         f"uygulanmaz ve başka bir araç IPv6 kurallarını değiştirirse koruma kalmaz. {not_}",
                oneri=f"{once}{UFW_VARSAYILAN} içinde IPV6=yes yapıp 'sudo ufw reload' komutunu kendiniz çalıştırın."))
    return sonuc


def _duvar(kosu: Kosu, dinleyenler: list[dict] | None, hedef: str) -> list[dict]:
    duvar = duvar_durumu()
    kosu.ek["guvenlik_duvari"] = duvar
    if not duvar["okunabildi"]:
        kosu.atla("guvenlik-duvari", "systemctl yok; durum okunamadı")
        return []
    kosu.tamam("guvenlik-duvari", 0, 0 if duvar["etkin"] else 1)
    if not duvar["etkin"]:
        return [bulgu.yeni("yerlesik", "yerel", "orta", "Etkin güvenlik duvarı birimi görünmüyor", hedef, hedef,
                           kural="guvenlik-duvari-yok",
                           aciklama=f"{', '.join(DUVAR_BIRIMLERI)} birimlerinden hiçbiri etkin değil.",
                           oneri="nftables ya da firewalld'u etkinleştirip gelen bağlantıları varsayılan "
                                 "olarak reddedin (kural yazmak root ister; komutu kendiniz çalıştırın).")]
    durum = duvar["varsayilan"] = duvar_varsayilanlari(duvar["etkin"])
    b = duvar_bulgulari(durum, dinleyenler, hedef)
    okunamayan = [d["neden"] for d in durum.values() if d["gelen"] == "okunamadi"]
    if okunamayan and not any(d["gelen"] == "kapali" for d in durum.values()):
        kosu.atla("guvenlik-duvari-varsayilan", "; ".join(okunamayan))
    else:
        notlar = ["kayıtlı ayar; yüklü kurallar okunmadı.", *(d["not"] for d in durum.values() if d.get("not"))]
        kosu.tamam("guvenlik-duvari-varsayilan", 0, len(b), " ".join(notlar))
    return b


# --- lynis ------------------------------------------------------------------------------------------------

def _ad_yerelde_cozulur() -> bool:
    """lynis `hostname -f` çağırır (ad noktasızsa); makinenin kendi adı DNS'e sorulmadan yanıtlanır mı?"""
    ad = socket.gethostname().lower()
    if "." in ad:
        return True
    m = re.search(r"^\s*hosts:(.*)$", re.sub(r"#.*", "", _oku(NSSWITCH) or ""), re.M)
    for servis in re.sub(r"\[[^\]]*\]", " ", m[1]).split() if m else ["files", "dns"]:
        if servis == "myhostname":
            return True
        if servis == "resolve":  # systemd-resolved kendi adını yerelde yanıtlar; çalışmıyorsa sıradakine geçilir
            if RESOLVED_SOKETI.exists():
                return True
        elif servis == "files":
            satirlar = (re.sub(r"#.*", "", s).lower().split() for s in (_oku(HOSTS) or "").splitlines())
            if any(ad in s[1:] for s in satirlar):
                return True
        elif servis not in ("mymachines", "mdns_minimal", "mdns4_minimal", "mdns6_minimal", "libvirt",
                            "libvirt_guest"):  # bunlar yerel ya da yalnız .local sorar
            return False
    return True


def _lynis_engeli() -> str:
    """lynis dış sorgusuz çalıştırılamayacaksa nedeni; sorun yoksa boş dize."""
    kaynak = next((d for d in LYNIS_KAYNAKLARI if d.is_dir()), None)
    if kaynak is None:
        return "lynis kaynağı bulunamadı; profil desteği doğrulanamadı"
    # --profile dosyası varsayılan ve özel profillerden sonra, onlara ek olarak yüklenmeli.
    for dosya, aranan in (("parameters", "SEARCH_PROFILES="), ("parameters", "--no-plugins"),
                          ("functions", "in ${SEARCH_PROFILES}"), ("profiles", "skip-upgrade-test"),
                          ("profiles", "skip-test)")):
        if aranan not in (_oku(kaynak / dosya) or ""):
            return "bu lynis sürümü ek profille dış sorguları kapatmayı desteklemiyor"
    for dizin in LYNIS_PROFIL_DIZINLERI:
        for ad in ("default.prf", "custom.prf"):
            # Yükleme bir profilde açıldıysa sonraki profil geri kapatamıyor.
            if re.search(r"^(upload\s*=|config:upload:)\s*[\"']?(1|true|yes)", _oku(dizin / ad) or "", re.M | re.I):
                return f"{dizin / ad} raporu dışarı yüklemeyi açıyor (upload)"
    if not _ad_yerelde_cozulur():
        return "makinenin adı DNS'e sorulabilir; çözüm: makine adını /etc/hosts dosyasına ekleyin (127.0.1.1 <ad>)"
    return ""


def _lynis_profili() -> str:
    testler = list(LYNIS_DIS_TESTLER)
    if any(araclar.bul(a) for a in ("apt-get", "yum", "emerge")):
        testler.append("PKGS-7398")  # denetim aracını yukarıda atlanan testler tanır; tek başına hep uyarır
    return "\n".join(["# guvenlik: lynis dis sorgulari kapali", "skip-upgrade-test=yes", "refresh-repositories=no",
                      *(f"skip-test={t}" for t in testler), ""])


def saat_esit() -> bool:
    """Saat servisi etkin ve çekirdek saati eşitlenmiş mi (doğrulanamıyorsa False)?"""
    if not araclar.bul("timedatectl"):
        return False
    try:
        r = araclar.calistir(["timedatectl", "show", "-p", "NTPSynchronized", "-p", "NTP"], zaman_asimi=10)
    except araclar.AracHata:
        return False
    return r["kod"] == 0 and {"NTPSynchronized=yes", "NTP=yes"} <= set(r["stdout"].split())


def _golge_okunamaz() -> bool:
    return GOLGE.exists() and not os.access(GOLGE, os.R_OK)


def _lynis(kosu: Kosu, hedef: str) -> list[dict]:
    if not araclar.bul("lynis"):  # kapsayıcıdaki lynis bu makineyi değil kapsayıcıyı denetler
        kosu.atla("lynis", "lynis yok")
        return []
    engel = _lynis_engeli()
    profil, rapor, gunluk = (kosu.ham_yol(a) for a in ("lynis-ek.prf", "lynis-report.dat", "lynis.log"))
    if not engel:
        try:
            ayar.metin_yaz(profil, _lynis_profili())
        except OSError as e:
            engel = f"lynis profili yazılamadı ({e.strerror or type(e).__name__})"
    if engel:
        kosu.hata("lynis", f"dış sorgular kapatılamadığı için çalıştırılmadı: {engel}")
        return []
    kosu.ek["root"] = os.geteuid() == 0
    # Profil yolu göreli: lynis boşluklu yolu bölüyor. cwd ayrıca bulunulan klasördeki yabancı profili dışarıda tutar.
    b = adim.arac(kosu, "lynis", lambda y: [y, "audit", "system", "--quick", "--no-colors", "--no-plugins",
                                            "--profile", profil.name, "--report-file", str(rapor),
                                            "--logfile", str(gunluk)],
                  rapor, hedef, basarili_kodlar=(0, 2, 78), cwd=str(kosu.ham), ek_ortam=LYNIS_ORTAMI)
    adim_kaydi = kosu.adimlar[-1]
    ayiklanan, kalan = [], []
    golge, saat = _golge_okunamaz(), None
    for x in b:
        test = lynis.test_kimligi(x)
        if test == "AUTH-9228" and golge:
            ayiklanan.append({"test": test, "neden": "bakılamadı: pwck yönetici izni olmadan /etc/shadow'u okuyamaz"})
            continue
        if test == "TIME-3185" and "never" not in x["kural"]:  # "hiç eşitlenmedi" uyarısı ayıklanmaz
            saat = saat_esit() if saat is None else saat
            if saat:
                ayiklanan.append({"test": test, "neden": "timedatectl saatin eşitlendiğini doğruladı"})
                continue
        kalan.append(x)
    if ayiklanan:
        kosu.ek["ayiklanan"] = ayiklanan
    if any(a["test"] == "AUTH-9228" for a in ayiklanan):
        kosu.atla("lynis AUTH-9228", "parola dosyası denetimi yönetici izni ister")
    if adim_kaydi["durum"] != "tamam":
        return kalan
    adim_kaydi["bulgu"] = len(kalan)
    if ayiklanan:
        adim_kaydi["not"] = f"{len(kalan)} sonuç; ayıklanan yanlış uyarı: {', '.join(a['test'] for a in ayiklanan)}"

    gunluk_metni = _oku(gunluk)
    calisan, atlanan = lynis.calisan_testler(_oku(rapor)), lynis.atlanan_testler(gunluk_metni)
    kosu.ek["lynis_bakilamayan"] = sorted(atlanan | ({"AUTH-9228"} if golge else set()))
    kacan = sorted(calisan & set(LYNIS_DIS_TESTLER))
    if calisan and not kacan and set(LYNIS_DIS_TESTLER) <= atlanan and lynis.surum_sorgusu_kapali(gunluk_metni):
        kosu.ek["dis_sorgular"] = GUNCELLEME_NOTU
    else:
        ek = f": {', '.join(kacan)} çalışmış" if kacan else ""
        kosu.hata("lynis", f"dış sorguların kapandığı doğrulanamadı{ek}")
    return kalan


def _guncelleme(kosu: Kosu) -> None:
    """Bekleyen paketler, ağa çıkmadan: `pacman -Qu` son eşitlenen veritabanına bakar."""
    try:
        son = max((p.stat().st_mtime for p in PACMAN_ESITLEME.glob("*.db")), default=None)
    except OSError:
        son = None
    if not araclar.bul("pacman") or son is None:
        kosu.atla("guncelleme", GUNCELLEME_NOTU)
        return
    try:
        r = araclar.calistir(["pacman", "-Qu"], cikti=kosu.ham_yol("pacman-qu.txt"), zaman_asimi=60)
    except araclar.AracHata as e:
        kosu.hata("guncelleme-yerel-kayit", str(e))
        return
    satirlar = [s for s in r["stdout"].splitlines() if s.strip()]
    if r["zaman_asimi"] or r["kod"] not in (0, 1) or r["kod"] == 1 and (satirlar or r["stderr"].strip()):
        kosu.hata("guncelleme-yerel-kayit", f"pacman -Qu çıkış kodu {r['kod']}")
        return
    gun = max(0, int((time.time() - son) // 86400))
    kosu.ek["guncelleme"] = (f"{len(satirlar)} paket bekliyor; son eşitlemeye göre (veritabanı "
                             f"{time.strftime('%Y-%m-%d', time.localtime(son))}, {gun} gün önce). Daha yeni "
                             "güncellemeler görünmez")
    kosu.tamam("guncelleme-yerel-kayit", r["sure"], 0, f"{GUNCELLEME_NOTU}; {kosu.ek['guncelleme']}")


def tara(argv: list[str] | None = None) -> dict:
    hedef = f"yerel:{socket.gethostname()}"
    kosu = Kosu("yerel", hedef, argv or ["yerel"])
    b = _lynis(kosu, hedef)
    _guncelleme(kosu)

    bas = time.monotonic()
    dinleyenler: list[dict] | None = None
    ss = araclar.bul("ss")
    if ss:
        r = araclar.calistir([ss, "-H", "-tulpn"], cikti=kosu.ham_yol("ss.txt"), zaman_asimi=20)
        dinleyenler = ss_ayristir(r["stdout"])
        y = dinleyen_bulgulari(dinleyenler, hedef)
        if r["kod"] != 0:
            kosu.hata("ss", f"çıkış kodu {r['kod']}")
        else:
            kosu.tamam("ss", round(time.monotonic() - bas, 2), len(y))
        kosu.ek["dinleyen_sayisi"] = len(dinleyenler)
        if r["kod"] != 0:
            dinleyenler = None
        b += y
    else:
        kosu.atla("ss", "ss yok")

    b += _duvar(kosu, dinleyenler, hedef)
    return kosu.bitir(b)
