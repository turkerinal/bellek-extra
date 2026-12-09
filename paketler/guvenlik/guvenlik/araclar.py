"""Dış araç kaydı ve tek alt süreç kapısı.

Paket hiçbir zaman sudo/doas/pkexec çağırmaz; `calistir` bunları reddeder. Eksik araçlar için yalnız resmi
depolardaki (Arch/CachyOS) `pacman -S` komutu yazdırılır, çalıştırılmaz. AUR önerilmez.
"""

import os
import shutil
import subprocess
from pathlib import Path

# ad: (çalıştırılabilir adaylar, resmi pacman paketi ya da None, kullanım alanı)
ARACLAR = {
    "gitleaks": (("gitleaks",), "gitleaks", "kod: sır taraması"),
    "osv-scanner": (("osv-scanner",), "osv-scanner", "kod: bağımlılık zafiyetleri"),
    "trivy": (("trivy",), "trivy", "kod: zafiyet, sır, yapılandırma (IaC)"),
    "bandit": (("bandit",), "bandit", "kod: Python SAST"),
    "semgrep": (("semgrep",), None, "kod: çok dilli SAST"),
    "syft": (("syft",), "syft", "kod: SBOM"),
    "nmap": (("nmap",), "nmap", "ağ: keşif ve port/servis"),
    "nikto": (("nikto",), "nikto", "web (aktif): sunucu denetimi"),
    "nuclei": (("nuclei",), None, "web: şablon tabanlı tarama"),
    "testssl": (("testssl.sh", "testssl"), "testssl.sh", "web: TLS ayrıntılı denetim"),
    "zaproxy": (("zap-baseline.py", "zaproxy"), "zaproxy", "web: ZAP baseline (pasif) / hızlı tarama (aktif)"),
    "sqlmap": (("sqlmap",), "sqlmap", "web (aktif): SQL enjeksiyonu kanıtı"),
    "gobuster": (("gobuster",), "gobuster", "web (aktif): dizin keşfi"),
    "lynis": (("lynis",), "lynis", "yerel: sistem sıkılaştırma denetimi"),
    "bwrap": (("bwrap",), "bubblewrap", "denetim: hedef kodunu ağsız, salt okunur kumda çalıştırma"),
}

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
    """Eksik araçlar için resmi depo komutu. Ajan bu komutu çalıştırmaz, kullanıcıya gösterir."""
    liste = liste if liste is not None else durum()
    eksik = [a for a in liste if not a["var"]]
    paketler = sorted({a["paket"] for a in eksik if a["paket"]})
    resmi_yok = sorted(a["ad"] for a in eksik if not a["paket"])
    komut = ("sudo pacman -S --needed " + " ".join(paketler)) if paketler else ""
    return {"komut": komut, "paketler": paketler, "resmi_depoda_yok": resmi_yok}


def calistir(argv: list[str], cikti: Path | None = None, zaman_asimi: int = 900, girdi: str | None = None,
             cwd: str | None = None) -> dict:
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
    ortam.setdefault("NO_COLOR", "1")
    ortam.setdefault("TZ", "UTC")
    try:
        p = subprocess.run(argv, capture_output=True, text=True, timeout=zaman_asimi, input=girdi, cwd=cwd,
                           env=ortam, errors="replace")
        kod, out, err, asim = p.returncode, p.stdout, p.stderr, False
    except FileNotFoundError:
        raise AracHata(f"bulunamadı: {argv[0]}") from None
    except subprocess.TimeoutExpired as e:
        kod, asim = -1, True
        out = e.stdout.decode(errors="replace") if isinstance(e.stdout, bytes) else (e.stdout or "")
        err = e.stderr.decode(errors="replace") if isinstance(e.stderr, bytes) else (e.stderr or "")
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
