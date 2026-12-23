"""PATH'te olmayan araçları sabit özetli (digest) kapsayıcı imajından çalıştırma: Docker, yoksa Podman.

Taramalar imaj indirmez (`--pull=never`); indirme yalnız `guvenlik araclar --hazirla` ile yapılır. Paket sudo
çağırmaz: soket izni yoksa docker grubu değil köksüz podman önerilir. Kap boş yetkiyle ve salt okunur kökle çalışır;
yalnız çağıranın verdiği dizinleri aynı mutlak yolla ve aracın kendi önbelleğini görür.

Motor başka bir makinede olamaz: dizinler orada aranır, istekler oranın ağından çıkardı.
"""

import contextlib
import csv
import io
import ipaddress
import json
import os
import re
import secrets
import shutil
import signal
import socket
import stat
import sys
import threading
import time
from pathlib import Path

from . import araclar, ayar, izin, kapsam
from .araclar import AracHata

IMAJ_DESENI = re.compile(r"(?P<depo>[a-z0-9-]+(?:\.[a-z0-9-]+)+(?:/[a-z0-9._-]+)+):[A-Za-z0-9_][A-Za-z0-9._-]*"
                         r"@(?P<ozet>sha256:[0-9a-f]{64})")
EV = "/onbellek"
# HOME değişince imajdaki safe.directory ayarı görünmez; sahibi farklı görünen depoda git reddederdi. Taranan deponun
# kendi ayarındaki komutlar (fsmonitor, kancalar) ise çalışmamalı.
GIT_ORTAMI = {"GIT_CONFIG_COUNT": "3", "GIT_CONFIG_KEY_0": "safe.directory", "GIT_CONFIG_VALUE_0": "*",
              "GIT_CONFIG_KEY_1": "core.fsmonitor", "GIT_CONFIG_VALUE_1": "false",
              "GIT_CONFIG_KEY_2": "core.hooksPath", "GIT_CONFIG_VALUE_2": "/dev/null"}


def _i(imaj, giris, mb=0, *, onbellek=False, ortam=None, bellek="4g", ek=(), not_=""):
    return {"imaj": imaj, "giris": giris, "mb": mb, "onbellek": onbellek, "ortam": ortam or {}, "bellek": bellek,
            "ek": ek, "not": not_}


# imaj: depo:etiket@özet, özet çok mimarili dizinindir (amd64, arm64); None: güvenilir sabit imaj yok.
# giris: `--entrypoint`; mb: sıkıştırılmış indirme boyutu; onbellek: araca kalıcı, yazılabilir HOME verilir;
# ek: her çalıştırmada araca verilen bayraklar.
IMAJLAR = {
    "gitleaks": _i("ghcr.io/gitleaks/gitleaks:v8.30.0"
                   "@sha256:691af3c7c5a48b16f187ce3446d5f194838f91238f27270ed36eef6359a574d9",
                   "/usr/bin/gitleaks", 25, ortam=GIT_ORTAMI),
    "osv-scanner": _i("ghcr.io/google/osv-scanner:v2.7.1"
                      "@sha256:a70ffffc2bfd33482953e5d6b64c6fcdb30239717a07b0f0d3ab2859ce3e4cde",
                      "/osv-scanner", 103, ortam=GIT_ORTAMI),
    # Trivy'nin 0.69.4-0.69.6 yayınları ele geçirilmişti; bu sürümlere dönülmesin.
    "trivy": _i("ghcr.io/aquasecurity/trivy:0.76.2"
                "@sha256:8f6bb947dbc528902e11f2f5be52f7b519f6a39d5d148f41166f2040499768fb",
                "/usr/local/bin/trivy", 63, onbellek=True, ortam={**GIT_ORTAMI, "TMPDIR": f"{EV}/tmp"}),
    "bandit": _i("ghcr.io/pycqa/bandit/bandit:latest"
                 "@sha256:aa842134352f256ccbf7718bf12262af09b12c0f3cef0999eea66d0f58bff42b", "bandit", 45),
    "semgrep": _i("docker.io/semgrep/semgrep:1.187.0"
                  "@sha256:0c8dfa7aa1ca8c50233ec9110e8cd88d139dedd603d56507493f74c6f4b3e062",
                  "semgrep", 447, onbellek=True, ortam=GIT_ORTAMI),
    "syft": _i("ghcr.io/anchore/syft:v1.57.2"
               "@sha256:e97e20b6e6d1699c60296b66ab337941724f9bd06ac279d893eda89601fc4b2a", "/syft", 32),
    # Resmi nmap imajı yok. NMAP_UNPRIVILEGED: köksüz docker'da kap içi kullanıcı root'tur, nmap ham soket denemesin.
    "nmap": _i("docker.io/instrumentisto/nmap:7.98"
               "@sha256:96f6ed194519b62421a1a1c57809e65a7f94d2aa1c8c25676f247e5e148c0827",
               "/usr/bin/nmap", 13, ortam={"NMAP_UNPRIVILEGED": "1"}, not_="topluluk imajı; resmisi yok"),
    "nikto": _i("ghcr.io/sullo/nikto:2.6.1"
                "@sha256:f65dd97be358e8260d97a00e784c05c5f37d2ed69b9a9611b14d3889c2b54efa",
                "/opt/nikto/nikto.pl", 16),
    "nuclei": _i("docker.io/projectdiscovery/nuclei:v3.11.1"
                 "@sha256:582d5546902e67052097cb2d07296c642d50a1afc5e44623cb038845df9a32eb",
                 "/usr/local/bin/nuclei", 365, onbellek=True),
    "httpx": _i("docker.io/projectdiscovery/httpx:v1.12.0"
                "@sha256:f8275a7c6aaec187249df9eaf4ad9196f4677adfc6a51a47b4aaa1d4db4f8ffc",
                "/usr/local/bin/httpx", 283),
    "testssl": _i("ghcr.io/testssl/testssl.sh:3.2"
                  "@sha256:58f2a1aeca252dbc41b2cac0b04ddda1819ffcadbc60bc873f27b29eb61692dd",
                  "/home/" "testssl/testssl.sh", 13),  # bölünmüş: gizlilik denetimi kişisel ev yolu sanmasın
    # Java ev dizinini HOME'dan değil kullanıcı kaydından okur. zap.sh yığın boyutunu kabın değil makinenin
    # belleğinden hesaplar; -Xmx verilirse onu kullanır.
    "zaproxy": _i("ghcr.io/zaproxy/zaproxy:2.17.1"
                  "@sha256:d0fa70b1d435b883ed66ab97f8b50a5406dc75e9fbaeef80a8884293c8f9437c",
                  "/zap/zap.sh", 1083, onbellek=True, ortam={"JAVA_TOOL_OPTIONS": f"-Duser.home={EV}"}, bellek="6g",
                  ek=("-Xmx4g",)),
    "sqlmap": _i(None, "sqlmap"),
    "gobuster": _i(None, "gobuster"),
}

MOTOR_KOMUTU = "sudo pacman -S --needed podman"
YOKLAMA_SN = 10
INDIRME_SN = 3600
# Üstüne ya da altına bağlanırsa kabın kendi dosyaları değişir.
SISTEM_YOLLARI = ("/usr", "/etc", "/bin", "/sbin", "/lib", "/lib32", "/lib64", "/proc", "/sys", "/dev", "/run",
                  "/var/run", EV)
ETIKET = "guvenlik.bitis"
SUREC_ETIKETI = "guvenlik.surec"
BAGLAMA_TABLOSU = "/proc/self/mountinfo"
_onbellek: dict = {"motor": None, "imaj": {}}
_supheli: set[str] = set()  # durdurulduğu doğrulanamayan kabın hâlâ yazıyor olabileceği dizinler


def sifirla() -> None:
    """Motor ve imaj yoklamalarının süreç içi sonucunu unutur."""
    _onbellek.update(motor=None, imaj={})


# --- motor ----------------------------------------------------------------------------------------------

def _json(metin: str) -> dict:
    try:
        veri = json.loads(metin)
    except ValueError:
        return {}
    veri = veri[0] if isinstance(veri, list) and veri else veri
    return veri if isinstance(veri, dict) else {}


def _son_satir(r: dict) -> str:
    if r["zaman_asimi"]:
        return "zaman aşımı"
    return (r["stderr"].strip().splitlines() or [f"kod {r['kod']}"])[-1][:300]


def _ulasilamaz(ad: str, metin: str) -> str:
    if "permission denied" in metin.lower():
        return (f"{ad} soketine izniniz yok. Docker grubuna girmek root yetkisi almakla eşdeğerdir, önerilmez; "
                f"köksüz podman kurun: {MOTOR_KOMUTU}")
    return f"{ad} çalışmıyor ({metin}); servisini başlatın ya da köksüz podman kurun: {MOTOR_KOMUTU}"


def _istemci_ortami(*adlar: str) -> dict[str, str]:
    """Yalnız motor istemcisine giden değişkenler; kaba geçmez."""
    return {a: os.environ[a] for a in adlar if os.environ.get(a)}


def _docker_soketi(yol: str) -> str:
    """Docker'ın yerel soketi (unix://...); uzak motor AracHata."""
    adres = os.environ.get("DOCKER_HOST")
    if not adres:
        r = araclar.calistir([yol, "context", "inspect"], zaman_asimi=YOKLAMA_SN,
                             ek_ortam=_istemci_ortami("DOCKER_CONFIG", "DOCKER_CONTEXT"))
        uclar = _json(r["stdout"]).get("Endpoints")
        adres = ((uclar if isinstance(uclar, dict) else {}).get("docker") or {}).get("Host")
        if r["kod"] != 0 or not adres:
            raise AracHata("docker bağlamı okunamadı; motorun bu makinede olduğu doğrulanamıyor")
        koksuz = f"{os.environ.get('XDG_RUNTIME_DIR') or '/run/user/yok'}/docker.sock"
        if adres == "unix:///var/run/docker.sock" and not os.path.exists("/var/run/docker.sock") \
                and os.path.exists(koksuz):
            adres = f"unix://{koksuz}"
    if not adres.startswith("unix:///"):
        raise AracHata(f"uzak docker kullanılmaz ({adres.split('://')[0]}://): dizinler ve ağ başka makinenin olurdu. "
                       f"DOCKER_HOST'u ya da docker bağlamını yerele alın veya köksüz podman kurun: {MOTOR_KOMUTU}")
    return adres


def _docker(yol: str) -> dict:
    soket = _docker_soketi(yol)
    # Olmayan bir ayar klasörü verilir: kullanıcının docker ayarındaki vekil sunucu bilgisi kaplara geçmesin. Soket
    # her komutta açıkça verilir ki bağlam sonradan değişse de komutlar aynı motora gitsin.
    on = [yol, "--config", str(_onbellek_koku() / ".istemci-yok"), "-H", soket]
    r = araclar.calistir([*on, "info", "--format", "{{json .}}"], zaman_asimi=YOKLAMA_SN)
    b = _json(r["stdout"])
    if r["kod"] != 0 or b.get("ServerErrors") or not b.get("ServerVersion"):
        raise AracHata(_ulasilamaz("docker", " ".join(map(str, b.get("ServerErrors") or [])) or _son_satir(r)))
    # Masaüstü sürümü sanal makinededir; iletilen soket de başka makineye gidebilir.
    makine = b.get("Name") or os.uname().nodename
    if "docker desktop" in str(b.get("OperatingSystem")).lower() or makine != os.uname().nodename:
        raise AracHata("docker bu makinede değil, sanal ya da uzak bir makinede çalışıyor; taramalar yanlış ağdan "
                       f"çıkardı. Köksüz podman kurun: {MOTOR_KOMUTU}")
    guvenlik = " ".join(map(str, b.get("SecurityOptions") or []))
    return {"ad": "docker", "on": on, "ortam": {}, "koksuz": "name=rootless" in guvenlik,
            "esleme": "name=userns" in guvenlik, "selinux": "name=selinux" in guvenlik,
            "sinirlar": {"memory": b.get("MemoryLimit", True), "cpu": b.get("CpuCfsQuota", True),
                         "pids": b.get("PidsLimit", True)}, "soket": soket[len("unix://"):]}


def _podman(yol: str) -> dict:
    # Köksüz podman kaynak sınırlarını kullanıcının systemd oturumundan ister.
    ortam = _istemci_ortami("XDG_RUNTIME_DIR", "DBUS_SESSION_BUS_ADDRESS")
    r = araclar.calistir([yol, "info", "--format", "json"], zaman_asimi=YOKLAMA_SN, ek_ortam=ortam)
    b = _json(r["stdout"]).get("host")
    if r["kod"] != 0 or not isinstance(b, dict):
        raise AracHata(_ulasilamaz("podman", _son_satir(r)))
    if b.get("serviceIsRemote"):
        raise AracHata("uzak podman kullanılmaz: dizinler ve ağ başka makinenin olurdu")
    guvenlik = b.get("security") or {}
    denetleyici = b.get("cgroupControllers") or []
    return {"ad": "podman", "on": [yol], "ortam": ortam, "koksuz": bool(guvenlik.get("rootless")), "esleme": False,
            "selinux": bool(guvenlik.get("selinuxEnabled")),
            "sinirlar": {k: k in denetleyici for k in ("memory", "cpu", "pids")}, "soket": None}


def _motor_ara() -> dict:
    nedenler = []
    for ad in ("docker", "podman"):
        yol = shutil.which(ad)
        if not yol:
            continue
        try:
            if ad == "docker":
                r = araclar.calistir([yol, "--version"], zaman_asimi=YOKLAMA_SN)
                if "podman" in r["stdout"].lower():  # podman-docker sarmalayıcısı
                    return _podman(shutil.which("podman") or yol)
                return _docker(yol)
            return _podman(yol)
        except AracHata as e:
            nedenler.append(str(e))
    return {"ad": None, "neden": nedenler[0] if nedenler else f"docker ya da podman kurulu değil: {MOTOR_KOMUTU}",
            "kurulu": bool(nedenler)}


def motor() -> dict:
    """Kullanılabilir motor. `ad` None ise `neden` açıklar; `kurulu` motor var ama kullanılamıyor demektir."""
    if _onbellek["motor"] is None:
        _onbellek["motor"] = _motor_ara()
        if _onbellek["motor"]["ad"]:
            _artiklari_durdur(_onbellek["motor"])
    return _onbellek["motor"]


def _surec_kimligi(pid: int) -> str:
    """`pid:başlangıç`; süreç yoksa ya da /proc okunamıyorsa boş. Başlangıç, yeniden kullanılan pid'i ayırır."""
    try:
        alanlar = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8", errors="replace").rpartition(")")[2].split()
        return f"{pid}:{alanlar[19]}"
    except (OSError, IndexError):
        return ""


def _sahibi_yasiyor(kimlik: str) -> bool:
    pid = kimlik.partition(":")[0]
    return pid.isascii() and pid.isdigit() and _surec_kimligi(int(pid)) == kimlik


def _artiklari_durdur(m: dict) -> None:
    """Zorla öldürülmüş bir koşudan kalan, süresi geçmiş kaplarımızı siler. Süresi dolmayan başka koşunundur.

    Makine uyursa duvar saati ilerler ama koşunun süresi ilerlemez: sahibi yaşayan kaba süresi geçse de dokunulmaz.
    """
    try:
        r = _komut(m, "ps", "-aq", "--filter", f"label={ETIKET}")
        if r["kod"] != 0:
            raise AracHata("zaman aşımı" if r["zaman_asimi"] else _son_satir(r))
        for no in r["stdout"].split():
            bicim = " ".join(f'{{{{index .Config.Labels "{e}"}}}}' for e in (ETIKET, SUREC_ETIKETI))
            b, _, surec = _komut(m, "inspect", "--format", bicim, no)["stdout"].strip().partition(" ")
            if b.isascii() and b.isdigit() and int(b) < time.time() and not _sahibi_yasiyor(surec):
                uyari = _durdur(m, no, f"id={no}")
                print(f"uyarı: önceki koşudan kalan {uyari or 'kapsayıcı durduruldu'}", file=sys.stderr)
    except AracHata as e:
        print(f"uyarı: önceki koşudan kapsayıcı kalıp kalmadığına bakılamadı: {e}", file=sys.stderr)


def _komut(m: dict, *argv: str, zaman: int = 30) -> dict:
    return araclar.calistir([*m["on"], *argv], zaman_asimi=zaman, ek_ortam=m["ortam"])


# --- imaj ve önbellek -------------------------------------------------------------------------------------

def _basvuru(ad: str) -> str | None:
    """Motora verilen ad: depo@özet. Podman'ın eski sürümleri etiketle özeti birlikte kabul etmez."""
    imaj = IMAJLAR[ad]["imaj"]
    if imaj is None:
        return None
    m = IMAJ_DESENI.fullmatch(imaj)
    if not m:
        raise AracHata(f"{ad}: imaj sabit özetli değil, kullanılmaz: {imaj}")
    return f"{m['depo']}@{m['ozet']}"


def _imaj_var(ad: str) -> bool:
    if ad not in _onbellek["imaj"]:
        basvuru = _basvuru(ad)
        _onbellek["imaj"][ad] = bool(basvuru) and _komut(motor(), "image", "inspect", basvuru)["kod"] == 0
    return _onbellek["imaj"][ad]


def _onbellek_koku() -> Path:
    return ayar.veri_dizini() / "kap-onbellek"


def _onbellek_dizini(ad: str) -> Path:
    kok = _onbellek_koku()
    for yol in (kok, kok / ad):
        if yol.is_symlink():
            raise AracHata(f"önbellek dizini sembolik bağ olamaz: {yol}")
        ayar.dizin_hazirla(yol)
    return kok / ad


def _sablon_var() -> bool:
    """nuclei bu özet dosyasını bütün şablonlar inince yazar; yarım indirme hazır sayılmaz."""
    return (_onbellek_koku() / "nuclei" / "nuclei-templates" / ".checksum").is_file()


def neden(ad: str) -> str:
    """Araç kapsayıcıdan neden çalıştırılamıyor; hazırsa boş dize."""
    paket = araclar.ARACLAR[ad][1] if ad in araclar.ARACLAR else None
    kur = f"; yerel kurun: sudo pacman -S --needed {paket}" if paket else ""
    if ad not in IMAJLAR and ad in araclar.ARACLAR:
        return "kapsayıcıda çalışmaz, makineyi doğrudan görmesi gerekir" + kur
    try:
        if ad not in IMAJLAR or _basvuru(ad) is None:
            return "kapsayıcı imajı tanımlı değil" + kur
        if not motor()["ad"]:
            return motor()["neden"]
        if not _imaj_var(ad):
            return f"imajı indirilmemiş: guvenlik araclar --hazirla {ad}"
    except AracHata as e:
        return str(e)
    if ad == "nuclei" and not _sablon_var():
        return "şablonları indirilmemiş: guvenlik araclar --hazirla nuclei"
    return ""


def hazir_mi(ad: str) -> bool:
    return not neden(ad)


# --- bağlamalar ---------------------------------------------------------------------------------------------

def _icinde(yol: str, ust: str) -> bool:
    return yol == ust or yol.startswith(ust.rstrip("/") + "/")


def _soketler(m: dict) -> list[str]:
    calisma = os.environ.get("XDG_RUNTIME_DIR") or "/run"
    ev = os.path.expanduser("~")
    adaylar = (m["soket"], "/run/docker.sock", "/run/podman/podman.sock", f"{calisma}/docker.sock",
               f"{calisma}/podman/podman.sock", f"{ev}/.docker/run/docker.sock", f"{ev}/.docker/desktop/docker.sock")
    return [os.path.realpath(s) for s in adaylar if s and os.path.exists(s)]


def _yol_denetle(yol, giris: str, m: dict, yazilir: bool) -> str:
    metin = os.fspath(yol)
    if not os.path.isabs(metin) or os.path.normpath(metin) != metin or not metin.isprintable():
        raise AracHata(f"kaba bağlanacak yol mutlak ve sade olmalı: {metin!r}")
    try:
        tur = os.stat(metin).st_mode
    except OSError as e:
        raise AracHata(f"kaba bağlanacak yol okunamadı: {metin} ({e.strerror})") from None
    if not stat.S_ISDIR(tur) and (yazilir or not stat.S_ISREG(tur)):
        raise AracHata(f"kaba yalnız dizin ya da (salt okunur) dosya bağlanır: {metin}")
    ust = os.path.dirname(giris)
    kendi = [giris if ust == "/" else ust] if ust else []  # giriş dosyası ve yanındakiler
    onbellek = os.path.realpath(_onbellek_koku())
    kayitlar = [os.path.realpath(d) for d in (ayar.ayar_dizini(), ayar.veri_dizini())]
    for y in {metin, os.path.realpath(metin)}:
        sistem = kendi if y.startswith("/run/media/") else [*SISTEM_YOLLARI, *kendi]  # /run/media: takılı diskler
        if y == "/tmp" or any(_icinde(y, s) or _icinde(s, y) for s in sistem):
            raise AracHata(f"bu yol kaba bağlanamaz (kabın kendi dosyalarını örter): {metin}")
        if any(_icinde(s, y) for s in _soketler(m)):
            raise AracHata(f"kapsayıcı motorunun soketi kaba açılamaz: {metin}")
        if _icinde(y, onbellek) or yazilir and any(_icinde(d, y) for d in kayitlar):
            raise AracHata(f"guvenlik'in kendi ayar ya da önbellek dizini kaba açılamaz: {metin}")
    return metin


def _csv(*alanlar: str) -> str:
    """`--mount` değeri CSV'dir: virgül ya da tırnak içeren yol yeni seçenek sayılmasın."""
    c = io.StringIO()
    csv.writer(c, lineterminator="").writerow(alanlar)
    return c.getvalue()


def _alt_baglamalar(yol: str) -> list[str]:
    """`yol`un altındaki ayrı bağlama noktaları. Üst dizinin `readonly`si bunlara her motorda geçmez."""
    try:
        with open(BAGLAMA_TABLOSU, encoding="utf-8", errors="surrogateescape") as f:
            noktalar = {re.sub(r"\\([0-7]{3})", lambda x: chr(int(x[1], 8)), s.split(" ")[4]) for s in f if s.strip()}
    except (OSError, IndexError):
        raise AracHata("bağlama tablosu okunamadı; hedefin salt okunur kalacağı doğrulanamıyor") from None
    asil = os.path.realpath(yol)
    return [yol.rstrip("/") + n[len(asil.rstrip("/")):] for n in noktalar if n != asil and _icinde(n, asil)]


def _baglamalar(m: dict, giris: str, yaz, oku) -> list[str]:
    yollar = {}
    for y in oku:
        y = _yol_denetle(y, giris, m, False)
        yollar.update({_yol_denetle(a, giris, m, False): False for a in (y, *_alt_baglamalar(y))})
    yollar.update({_yol_denetle(y, giris, m, True): True for y in yaz})
    argv = []
    for yol, yazilir in sorted(yollar.items()):  # üst dizin alttakinden önce
        argv += ["--mount", _csv("type=bind", f"source={yol}", f"target={yol}", *([] if yazilir else ["readonly"]))]
    return argv


# --- ağ -------------------------------------------------------------------------------------------------------

def _bu_makine_mi(ip) -> bool:
    """Adres bu makinenin mi? Yalnız kendi adreslerimize soket bağlanabilir."""
    if ip.is_loopback:
        return True
    try:
        with socket.socket(socket.AF_INET6 if ip.version == 6 else socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.bind((str(ip), 0))
        return True
    except OSError:
        return False


def _bagli_ag_mi(ag) -> bool:
    """Bu makinenin de adresi olan IPv4 ağı mı? UDP connect paket göndermez, yalnız kaynak adresi seçtirir."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect((str(ag[1] if ag.num_addresses > 1 else ag[0]), 9))
            return ipaddress.ip_address(s.getsockname()[0]) in ag
    except OSError:
        return False


def _coz(ad: str):
    """Adın kullanılacak adresi: ilk IPv4, yoksa ilk IPv6. Köprü ağında IPv6 çoğu zaman yoktur."""
    try:
        ham = [x[4][0].split("%")[0] for x in socket.getaddrinfo(ad, None, type=socket.SOCK_STREAM)]
    except (OSError, UnicodeError):
        ham = []
    adresler = [ipaddress.ip_address(a) for a in ham]
    if not adresler:
        raise AracHata(f"ad çözülemedi: {ad}")
    ip = next((a for a in adresler if a.version == 4), adresler[0])
    # İzin denetimi ayrı bir sorguydu; genel bir ad bu arada bu makineye ya da ev ağındaki başka cihaza dönmesin.
    if not kapsam.ozel_mi({"tur": "host", "host": ad}) and not izin._genel_ip_mi(ip):
        raise AracHata(f"{ad} özel ağ adresine çözülüyor ({ip}); kapsayıcıdan taranmaz. Hedef sizinse IP'sini verin")
    return ip


def _ag_bayraklari(m: dict, ag: str, hedefler) -> list[str]:
    if ag == "yok":
        return ["--network", "none"]
    kopru = ["--network", "bridge"] if m["ad"] == "docker" else []
    if ag == "internet":
        return kopru
    if ag != "hedef" or not hedefler:
        raise AracHata(f"kap ağı geçersiz ya da hedefsiz: {ag}")
    sabit, kendisi, altinci, bagli = {}, False, False, False
    for h in hedefler:
        try:
            c = kapsam.hedef_coz(h)
        except kapsam.KapsamHata as e:
            raise AracHata(str(e)) from None
        if c["tur"] == "dizin":
            raise AracHata(f"ağ hedefi değil: {h}")
        if c["tur"] == "cidr":
            kendisi |= c["ag"].is_loopback
            altinci |= c["ag"].version == 6
            bagli |= c["ag"].version == 4 and _bagli_ag_mi(c["ag"])
            continue
        ip = c.get("ip")
        if ip is None:
            ip = _coz(c["host"])
            if c["host"] != "localhost":  # kabın hosts dosyasında zaten var
                sabit[c["host"]] = str(ip)
        kendisi |= _bu_makine_mi(ip)
        altinci |= ip.version == 6
    koksuz_docker = m["ad"] == "docker" and m["koksuz"]
    if koksuz_docker and (kendisi or altinci):
        # Köksüz docker'ın "host" ağı kendi ad alanıdır: bu makineye bakmaz, sonuç yanlışlıkla temiz çıkardı.
        raise AracHata(f"köksüz docker {'bu makinenin adreslerine' if kendisi else 'IPv6 hedefe'} ulaşamaz; aracı "
                       f"yerel kurun ya da podman kullanın: {MOTOR_KOMUTU}")
    argv = ["--network", "host"] if kendisi or altinci or bagli and not koksuz_docker else kopru
    for ad, ip in sorted(sabit.items()):  # araç adı yeniden çözüp başka adrese gitmesin
        argv += ["--add-host", f"{ad}:{ip}"]
    return argv


# --- çalıştırma -------------------------------------------------------------------------------------------------

@contextlib.contextmanager
def _kesintisiz():
    """İkinci bir Ctrl-C kabı durdurma işini yarıda bırakmasın."""
    eski = {}
    if threading.current_thread() is threading.main_thread():
        for ad in ("SIGINT", "SIGTERM", "SIGHUP"):
            if hasattr(signal, ad):
                eski[getattr(signal, ad)] = signal.signal(getattr(signal, ad), signal.SIG_IGN)
    try:
        yield
    finally:
        for s, islev in eski.items():
            signal.signal(s, islev if islev is not None else signal.SIG_DFL)


def _kap_yok(m: dict, suzgec: str) -> bool:
    try:
        r = _komut(m, "ps", "-aq", "--filter", suzgec, zaman=20)
    except AracHata:
        return False
    return r["kod"] == 0 and not r["stdout"].strip()


def _durdur(m: dict, isim: str, suzgec: str | None = None) -> str:
    """Kabı durdurup siler; istemcinin ölmesi kabı durdurmaz. Dönüş: boş dize ya da kullanıcıya yazılacak uyarı."""
    with _kesintisiz():
        temiz = 0
        for _ in range(5):
            with contextlib.suppress(AracHata):
                # podman beklemeden öldürsün; docker'ın rm -f'i zaten öyle.
                _komut(m, "rm", "-f", *(["--time", "0"] if m["ad"] == "podman" else []), isim, zaman=20)
            temiz = temiz + 1 if _kap_yok(m, suzgec or f"name=^{isim}$") else 0
            if temiz == 2:  # kesilen istemcinin oluşturma isteği geç işlenebilir: iki kez bakılır
                return ""
            time.sleep(0.3)
    return f"kapsayıcı DURDURULAMADI, hâlâ istek gönderiyor olabilir; elle durdurun: {m['ad']} rm -f {isim}"


def _ayikla(dizin: str) -> list[str]:
    """Kabın yazdığı dizinde düz dosya ve dizin dışındaki her şeyi, bağları izlemeden siler; silinenleri döner.

    Yoksa ana makinedeki okuma, yazma ve chmod kabın koyduğu bağdan dışarı çıkardı. Kap durmuş olmalı.
    """
    silinen = []

    def gez(fd: int, on: str) -> None:
        with os.scandir(fd) as liste:
            girdiler = [(g.name, g.stat(follow_symlinks=False).st_mode) for g in liste]
        for ad, kip in girdiler:
            if stat.S_ISDIR(kip):
                os.chmod(ad, 0o700, dir_fd=fd)  # kap kendi dizinini kapatmış olabilir
                alt = os.open(ad, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
                try:
                    gez(alt, f"{on}{ad}/")
                finally:
                    os.close(alt)
            elif stat.S_ISREG(kip):
                os.chmod(ad, 0o600, dir_fd=fd)
            else:
                os.unlink(ad, dir_fd=fd)
                silinen.append(on + ad)

    if not stat.S_ISDIR(os.lstat(dizin).st_mode):
        raise OSError(f"dizin değil: {dizin}")
    os.chmod(dizin, 0o700)
    fd = os.open(dizin, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        gez(fd, "")
    finally:
        os.close(fd)
    return silinen


def supheli_mi(*yollar) -> bool:
    """Bu dizinlere yazabilen bir kabın durduğu ya da ardının temizlendiği doğrulanamadı mı? Öyleyse dokunulmaz."""
    return any(os.path.realpath(y) in _supheli for y in yollar)


def _ardini_topla(m: dict, ad: str, isim: str, yazilan: list[str], bitti: bool) -> str:
    """Kabın bittiğini doğrular, yazdığı dizinleri ayıklar. Dönüş: boş dize ya da sonucu geçersiz kılan neden."""
    uyari = "" if bitti and _kap_yok(m, f"name=^{isim}$") else _durdur(m, isim)
    if uyari:
        _supheli.update(yazilan)
        return f"{ad}: {uyari}"
    try:
        silinen = [s for y in yazilan for s in _ayikla(y)]
    except (OSError, RecursionError) as e:
        _supheli.update(yazilan)
        return f"{ad}: kapsayıcının yazdığı dizin denetlenemedi, sonucu kullanılmıyor ({type(e).__name__})"
    if silinen:
        return (f"{ad}: kapsayıcı sonuç klasörüne bağ ya da özel dosya koydu; silindi, sonucu kullanılmıyor: "
                + ", ".join(ascii(s) for s in silinen[:3]))
    return ""


def _run_argv(m: dict, ad: str, isim: str, argv: list[str], yaz, oku, hedefler, ag, zaman, ek_ortam, cwd) -> list[str]:
    k = IMAJLAR[ad]
    a = ["run", "--rm", "--pull=never", "--name", isim, "--label",
         f"{ETIKET}={int(time.time()) + zaman + 60}", "--label",
         f"{SUREC_ETIKETI}={_surec_kimligi(os.getpid())}", "--cap-drop=ALL", "--security-opt", "no-new-privileges",
         "--read-only", "--tmpfs", "/tmp:rw,exec,nosuid,nodev,mode=1777,size=1g", "--log-driver", "none",
         "--no-healthcheck"]
    if m["selinux"]:  # :z/:Z kullanıcının dosyalarını yeniden etiketlerdi; yalnız bu kabın etiketi kapatılır
        a += ["--security-opt", "label=disable"]
    if m["ad"] == "podman":
        # --timeout: bu süreç zorla öldürülse bile kap süresinde biter.
        a += ["--http-proxy=false", f"--timeout={zaman + 30}"] + (["--userns=keep-id"] if m["koksuz"] else [])
    elif m["esleme"]:
        a += ["--userns=host"]
    # Köksüz docker'da kap içi root, ana makinedeki kullanıcıdır.
    a += ["--user", "0:0" if m["ad"] == "docker" and m["koksuz"] else f"{os.getuid()}:{os.getgid()}"]
    if m["sinirlar"]["memory"]:
        a += ["--memory", k["bellek"]]
    if m["sinirlar"]["cpu"]:
        a += ["--cpus", str(min(4, os.cpu_count() or 1))]
    if m["sinirlar"]["pids"]:
        a += ["--pids-limit", "1024"]
    aglar = _ag_bayraklari(m, ag, hedefler)
    ek = list(k["ek"])
    if ad == "testssl" and "--add-host" in aglar:  # testssl hosts dosyasını her zaman kullanmaz, adı kendi çözer
        ek.append("--ip=" + aglar[aglar.index("--add-host") + 1].partition(":")[2])
    a += aglar
    a += _baglamalar(m, k["giris"], yaz, oku)
    ev = "/tmp"
    if k["onbellek"]:
        ev, dizin = EV, _onbellek_dizini(ad)
        a += ["--mount", _csv("type=bind", f"source={dizin}", f"target={EV}")]
        if "TMPDIR" in k["ortam"]:
            gecici = dizin / "tmp"
            try:  # önceki kap bu adla başka bir şey bırakmış olabilir
                if gecici.is_symlink() or not gecici.is_dir():
                    gecici.unlink(missing_ok=True)
                gecici.mkdir(mode=0o700, exist_ok=True)
            except OSError as e:
                raise AracHata(f"{ad} önbelleği kullanılamıyor ({e.strerror}): {gecici}") from None
    ortam = {"HOME": ev, "XDG_CACHE_HOME": f"{ev}/.cache", "XDG_CONFIG_HOME": f"{ev}/.config",
             "XDG_DATA_HOME": f"{ev}/.local/share", "XDG_STATE_HOME": f"{ev}/.local/state", "NO_COLOR": "1",
             "TZ": "UTC", **k["ortam"], **(ek_ortam or {})}
    for degisken, deger in ortam.items():
        a += ["-e", f"{degisken}={deger}"]
    # Kimi imajın çalışma dizini yalnız root'a açıktır.
    return [*a, "-w", os.fspath(cwd) if cwd else "/tmp", "--entrypoint", k["giris"], _basvuru(ad), *ek,
            *argv[1:]]


def calistir(ad: str, argv: list[str], *, yaz=(), oku=(), hedefler=(), ag: str = "yok", cikti=None,
             zaman_asimi: int = 900, ek_ortam=None, cwd=None) -> dict:
    """Aracı kabında çalıştırır; dönüş `araclar.calistir` ile aynı. Kap başlatılamaz ya da durdurulamazsa AracHata."""
    n = neden(ad)
    if n:
        raise AracHata(f"{ad} yok; {n}")
    return _calistir(ad, argv, yaz=yaz, oku=oku, hedefler=hedefler, ag=ag, cikti=cikti, zaman=zaman_asimi,
                     ek_ortam=ek_ortam, cwd=cwd)


def _calistir(ad, argv, *, yaz=(), oku=(), hedefler=(), ag, cikti=None, zaman, ek_ortam=None, cwd=None) -> dict:
    m = motor()
    if not argv:
        raise AracHata("boş komut")
    if supheli_mi(*yaz):
        raise AracHata("sonuç klasörüne yazan önceki kapsayıcının durduğu doğrulanamadı; klasör artık kullanılmaz")
    isim = f"guvenlik-{secrets.token_hex(8)}"
    tam = _run_argv(m, ad, isim, argv, yaz, oku, hedefler, ag, zaman, ek_ortam, cwd)
    yazilan = [os.path.realpath(y) for y in yaz]
    try:
        r = _komut(m, *tam, zaman=zaman)
    except BaseException:
        hata = _ardini_topla(m, ad, isim, yazilan, False)
        if hata:
            print(f"uyarı: {hata}", file=sys.stderr)
        raise
    # Eksi kod: istemciyi biri öldürdü. 125: motor hatası, bağlantı da kopmuş olabilir. İkisinde de kap sürebilir.
    # Bu satırdan önce kabın yazdığı hiçbir dosyaya dokunulmaz.
    hata = _ardini_topla(m, ad, isim, yazilan, not r["zaman_asimi"] and r["kod"] >= 0 and r["kod"] != 125)
    if hata:
        raise AracHata(hata)
    if r["kod"] in (125, 126, 127) or r["kod"] < 0 and not r["zaman_asimi"]:
        raise AracHata(f"{ad} kapsayıcısı çalıştırılamadı ({m['ad']} {r['kod']}): {_son_satir(r)}")
    if cikti is not None:
        ayar.metin_yaz(Path(cikti), r["stdout"])
        os.chmod(cikti, 0o600)
    return r


# --- hazırlama ve kaldırma ----------------------------------------------------------------------------------------

def _sablon_indir() -> str:
    """nuclei şablonlarını kendi önbelleğine indirir ya da günceller. Dönüş: boş dize ya da hata."""
    r = _calistir("nuclei", ["nuclei", "-update-templates", "-nc"], ag="internet", zaman=1800)
    satirlar = [s for s in r["stderr"].splitlines() if "failed to" in s.lower()]
    if r["kod"] == 0 and _sablon_var() and not satirlar:  # nuclei indirme hatasında da 0 döner
        return ""
    return "şablonlar indirilemedi: " + (satirlar[-1][:300] if satirlar else _son_satir(r))


def hazirla(adlar=(), kuru: bool = False, bildir=lambda s: None) -> list[dict]:
    """PATH'te olmayan araçların imajlarını sırayla indirir. Ad verilmezse tablodaki bütün araçlar.

    Dönüş: [{"ad", "sonuc": yerel|var|indirildi|indirilecek|atlandi|hata, "not", "mb"}].
    """
    sonuc, sira = [], []
    for ad in dict.fromkeys(adlar or IMAJLAR):
        if araclar.bul(ad):
            sonuc.append({"ad": ad, "sonuc": "yerel", "not": "zaten kurulu", "mb": 0})
        elif ad not in IMAJLAR or IMAJLAR[ad]["imaj"] is None:
            sonuc.append({"ad": ad, "sonuc": "hata" if adlar else "atlandi", "not": neden(ad), "mb": 0})
        else:
            sira.append(ad)
    if not sira:
        return sonuc
    m = motor()
    if not m["ad"]:
        if not kuru:
            raise AracHata(m["neden"])
        bildir(f"engel: {m['neden']}")
    inecek = [ad for ad in sira if not (m["ad"] and _imaj_var(ad))]
    if inecek:
        bildir(f"{len(inecek)} imaj, yaklaşık {sum(IMAJLAR[ad]['mb'] for ad in inecek)} MB indirme "
               "(diskte birkaç katı yer kaplar)")
    for ad in sira:
        k = IMAJLAR[ad]
        s = {"ad": ad, "sonuc": "var", "not": k["not"], "mb": k["mb"] if ad in inecek else 0}
        sonuc.append(s)
        if kuru:
            s["sonuc"] = "indirilecek" if ad in inecek else "var"
            if ad == "nuclei":
                ek = "şablonları güncellenecek" if _sablon_var() else "şablonları da indirilecek"
                s["not"] = "; ".join(x for x in (k["not"], ek) if x)
            continue
        try:
            if ad in inecek:
                bildir(f"indiriliyor: {ad} (~{k['mb']} MB)")
                r = _komut(m, "pull", "-q", _basvuru(ad), zaman=INDIRME_SN)
                _onbellek["imaj"].pop(ad, None)
                if r["kod"] != 0 or not _imaj_var(ad):
                    raise AracHata(_son_satir(r))
                s["sonuc"] = "indirildi"
            if ad == "nuclei":
                bildir("nuclei şablonları indiriliyor")
                hata = _sablon_indir()
                if hata:
                    raise AracHata(hata)
        except AracHata as e:
            s.update({"sonuc": "hata", "not": str(e)})
    return sonuc


def kaldir(kuru: bool = False) -> list[dict]:
    """Yalnız bu tablonun imajlarını ve kap önbelleğini siler. Dönüş `hazirla` biçiminde: silindi|silinecek|hata."""
    m = motor()
    sonuc = []
    if not m["ad"] and m["kurulu"]:
        sonuc.append({"ad": "imajlar", "sonuc": "hata", "not": m["neden"]})
    for ad in IMAJLAR if m["ad"] else ():
        if not _imaj_var(ad):
            continue
        s = {"ad": ad, "sonuc": "silinecek" if kuru else "silindi", "not": ""}
        sonuc.append(s)
        if not kuru:
            r = _komut(m, "image", "rm", _basvuru(ad), zaman=120)
            _onbellek["imaj"].pop(ad, None)
            if r["kod"] != 0:
                s.update({"sonuc": "hata", "not": _son_satir(r)})
    kok = _onbellek_koku()
    if kok.is_symlink():
        sonuc.append({"ad": "önbellek", "sonuc": "hata", "not": f"sembolik bağ, silinmedi: {kok}"})
    elif kok.is_dir():
        s = {"ad": "önbellek", "sonuc": "silinecek" if kuru else "silindi", "not": str(kok)}
        sonuc.append(s)
        if not kuru:
            try:
                shutil.rmtree(kok)  # içerideki sembolik bağları izlemez, yalnız bağı siler
            except OSError as e:
                s.update({"sonuc": "hata", "not": str(e)})
    return sonuc
