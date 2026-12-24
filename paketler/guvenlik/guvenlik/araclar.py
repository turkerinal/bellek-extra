"""Dış araç kaydı ve tek alt süreç kapısı.

Paket hiçbir zaman sudo/doas/pkexec çağırmaz; `calistir` bunları reddeder. Eksik araçlar için yalnız resmi
depolardaki (Arch/CachyOS) `pacman -S` komutu yazdırılır, çalıştırılmaz. AUR önerilmez.
"""

import os
import shutil
import signal
import subprocess
from pathlib import Path

# ad: (çalıştırılabilir adaylar, resmi pacman paketi, kullanım alanı)
ARACLAR = {
    "gitleaks": (("gitleaks",), "gitleaks", "kod: sır taraması"),
    "osv-scanner": (("osv-scanner",), "osv-scanner", "kod: bağımlılık zafiyetleri"),
    "bandit": (("bandit",), "bandit", "kod: Python SAST"),
    "nmap": (("nmap",), "nmap", "ağ: keşif ve port/servis"),
    "nikto": (("nikto",), "nikto", "web (aktif): sunucu denetimi"),
    "testssl": (("testssl.sh", "testssl"), "testssl.sh", "web: TLS ayrıntılı denetim"),
    "zaproxy": (("zap-baseline.py", "zaproxy"), "zaproxy", "web: ZAP baseline (pasif) / hızlı tarama (aktif)"),
    "sqlmap": (("sqlmap",), "sqlmap", "web (aktif): SQL enjeksiyonu kanıtı"),
    "gobuster": (("gobuster",), "gobuster", "web (aktif): dizin keşfi"),
    "lynis": (("lynis",), "lynis", "yerel: sistem sıkılaştırma denetimi"),
    "sshpass": (("sshpass",), "sshpass", "cihaz: parola ile SSH bağlantısı (SSHPASS ortam değişkeniyle)"),
    "smbclient": (("smbclient",), "smbclient", "cihaz: SMB paylaşım listesi/dosya örneği ve parola denemesi"),
    "ffmpeg": (("ffmpeg",), "ffmpeg", "kamera: RTSP akışından tek kare kanıt"),
    "adb": (("adb",), "android-tools", "USB: kendi Android telefon/tabletinin salt-okunur duruş denetimi"),
    "ideviceinfo": (("ideviceinfo",), "libimobiledevice", "USB: kendi iPhone/iPad'inin salt-okunur duruş denetimi"),
    "bwrap": (("bwrap",), "bubblewrap", "denetim: hedef kodunu ağsız, salt okunur kumda çalıştırma"),
    "rizin": (("rizin",), "rizin", "ikili: ELF/PE başlığı, ithaller ve dizgiler (JSON)"),
    "binwalk": (("binwalk",), "binwalk", "ikili: firmware imajında salt okunur imza taraması"),
    "jadx": (("jadx",), "jadx", "ikili: APK manifest ve decompile edilmiş kaynak taraması"),
}

# 0.5'te desteği kaldırılanlar. Eski koşuların bulguları okunur ama bu araçlarla yeniden bakılamaz.
KALDIRILAN = frozenset(("trivy", "semgrep", "syft", "nuclei", "httpx"))

# Kurulum önerisi işe göre ayrıdır: kullanıcı yalnız gerekeni kurar. (ad, {araç: paketin kurulu boyutu, MB})
GRUPLAR = (
    ("ev ağı ve bu makine", {"nmap": 27, "lynis": 2}),
    ("USB ile bağlı kendi telefon/tabletiniz", {"adb": 15, "ideviceinfo": 3}),
    ("cihazda komut oturumu ve parola denemesi", {"sshpass": 1, "smbclient": 32}),
    ("kamera akışından kanıt karesi", {"ffmpeg": 120}),
    ("kod", {"gitleaks": 16, "osv-scanner": 60, "bandit": 1}),
    ("kendi web uygulamanız", {"testssl": 4, "nikto": 2, "gobuster": 9, "sqlmap": 33}),
    ("kendi web uygulamanız, gezerek denetim (Java yoksa 177 MB daha)", {"zaproxy": 267}),
    ("kaynak öncelikli denetimin kumu", {"bwrap": 1}),
    ("ikili dosya, APK ve firmware (jadx için Java gerekir)", {"rizin": 27, "binwalk": 4, "jadx": 75}),
)

YASAK_KOMUTLAR = {"sudo", "doas", "pkexec", "su", "run0"}

# Dış araca geçen ortam: yalnız çalışması için gerekenler. Anahtarlar ve sırlar geçmez.
ORTAM_IZINLI = ("PATH", "HOME", "LANG", "LC_ALL", "LC_CTYPE", "TERM", "TMPDIR", "XDG_CACHE_HOME",
                "XDG_CONFIG_HOME", "XDG_DATA_HOME", "SSL_CERT_FILE", "SSL_CERT_DIR", "REQUESTS_CA_BUNDLE")


class AracHata(Exception):
    pass


def bul(ad: str) -> str | None:
    """Aracın PATH'teki yolu; yoksa None."""
    adaylar = ARACLAR[ad][0] if ad in ARACLAR else (ad,)
    for aday in adaylar:
        yol = shutil.which(aday)
        if yol:
            return yol
    return None


def durum() -> list[dict]:
    sonuc = []
    for ad, (_, paket, alan) in ARACLAR.items():
        yol = bul(ad)
        sonuc.append({"ad": ad, "var": bool(yol), "yol": yol, "paket": paket, "alan": alan,
                      "calistirilabilir": os.path.basename(yol) if yol else None})
    return sonuc


def kur_komutu(liste: list[dict] | None = None) -> dict:
    """Eksik araçlar için işe göre ayrılmış resmi depo komutları. Ajan çalıştırmaz, kullanıcıya gösterir."""
    eksik = {a["ad"]: a["paket"] for a in (liste if liste is not None else durum()) if not a["var"]}
    gruplar = []
    for ad, araclar_mb in GRUPLAR:
        var = [a for a in araclar_mb if eksik.get(a)]
        if var:
            paketler = [eksik[a] for a in var]
            gruplar.append({"ad": ad, "paketler": paketler, "mb": sum(araclar_mb[a] for a in var),
                            "komut": "sudo pacman -S --needed " + " ".join(paketler)})
    return {"gruplar": gruplar}


def _grubu_oldur(p: subprocess.Popen) -> None:
    """Aracı başlattığı alt süreçlerle birlikte kapatır (testssl.sh gibi betikler torun süreç açar)."""
    try:
        os.killpg(p.pid, signal.SIGKILL)
    except AttributeError:  # Windows
        p.kill()
    except (ProcessLookupError, PermissionError):
        pass


def _kalan_cikti(p: subprocess.Popen) -> tuple[str, str]:
    try:
        return p.communicate(timeout=5)
    except subprocess.TimeoutExpired as e:  # kendi oturumuna kaçan bir torun boruyu açık tutuyor
        return tuple((x.decode("utf-8", "replace") if isinstance(x, bytes) else x or "") for x in (e.stdout, e.stderr))


def calistir(argv: list[str], cikti: Path | None = None, zaman_asimi: int = 900, girdi: str | None = None,
             cwd: str | None = None, ek_ortam: dict[str, str] | None = None) -> dict:
    """Paketin tek alt süreç kapısı. stdout `cikti` dosyasına yazılırsa yolu döner.

    Dönüş: {"kod", "stdout", "stderr", "sure", "zaman_asimi"}; araç bulunamazsa AracHata.
    """
    if not argv:
        raise AracHata("boş komut")
    if os.path.basename(argv[0]) in YASAK_KOMUTLAR:
        raise AracHata("bu paket yetki yükseltme komutu çalıştırmaz")
    import time
    bas = time.monotonic()
    # Ortam beyaz listesi: sağlayıcı anahtarları, bellek değişkenleri ve öteki sırlar araca geçmez.
    ortam = {k: os.environ[k] for k in ORTAM_IZINLI if k in os.environ}
    if ek_ortam:
        ortam.update(ek_ortam)
    ortam.setdefault("NO_COLOR", "1")
    ortam.setdefault("TZ", "UTC")
    try:
        p = subprocess.Popen(argv, stdin=subprocess.DEVNULL if girdi is None else subprocess.PIPE,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8",
                             errors="replace", cwd=cwd, env=ortam, start_new_session=True)
    except FileNotFoundError:
        raise AracHata(f"bulunamadı: {argv[0]}") from None
    except OSError as e:
        raise AracHata(f"çalıştırılamadı: {argv[0]} ({e.strerror or type(e).__name__})") from None
    try:
        out, err = p.communicate(girdi, timeout=zaman_asimi)
        kod, asim = p.returncode, False
    except subprocess.TimeoutExpired:
        kod, asim = -1, True
        _grubu_oldur(p)
        out, err = _kalan_cikti(p)
    except BaseException:  # Ctrl-C ayrı oturumdaki araca ulaşmaz; tarama arkada sürmesin
        _grubu_oldur(p)
        raise
    if cikti is not None:
        from .ayar import metin_yaz
        metin_yaz(cikti, out)
    if cikti is not None and cikti.is_file():
        # Araç kendi umask'iyle yazmış olabilir; ham dosyalar sır içerebilir.
        try:
            os.chmod(cikti, 0o600)
        except OSError:
            pass
    return {"kod": kod, "stdout": out, "stderr": err, "sure": round(time.monotonic() - bas, 2),
            "zaman_asimi": asim}
