"""Kod taraması: gitleaks, osv-scanner, trivy fs, bandit, semgrep, syft ve yerleşik sır deseni taraması.

Ağ hedefine gitmez; kapsam kaydı gerekmez. trivy ve semgrep kendi veritabanını/kurallarını indirir. osv-scanner
OSV'ye paket adı ve sürümü, git commit kimliği, projeye kopyalanmış C/C++ kitaplıkları için de dosya yolu ve özeti
sorar; kimi bildirim dosyasında geçişli bağımlılıkları bulmak için deps.dev'e de paket adı
gider. Hiçbiri kaynak kodu göndermez.
"""

import fnmatch
import glob
import math
import os
import re
from pathlib import Path

from . import adim, ayristicilar, bulgu
from .kosu import Kosu

ATLANAN_DIZINLER = {".git", "node_modules", ".venv", "venv", "__pycache__", ".tox", ".mypy_cache", "dist", "build",
                    "target", ".cache", ".next", ".pytest_cache", "site-packages", ".idea", ".vscode"}
AZAMI_BOYUT = 1_000_000
AZAMI_DOSYA = 20_000

# (kural, desen, ciddiyet, başlık). Desenlerin sır grubu 'sir' adını taşır.
SIR_DESENLERI = [
    ("aws-erisim-anahtari", re.compile(r"\b(?P<sir>(?:AKIA|ASIA)[0-9A-Z]{16})\b"), "yuksek", "AWS erişim anahtarı"),
    ("github-belirteci", re.compile(r"\b(?P<sir>gh[pousr]_[A-Za-z0-9]{36,})\b"), "yuksek", "GitHub belirteci"),
    ("github-ince-belirtec", re.compile(r"\b(?P<sir>github_pat_[A-Za-z0-9_]{60,})\b"), "yuksek", "GitHub belirteci"),
    ("gitlab-belirteci", re.compile(r"\b(?P<sir>glpat-[A-Za-z0-9_-]{20,})\b"), "yuksek", "GitLab belirteci"),
    ("slack-belirteci", re.compile(r"\b(?P<sir>xox[abprs]-[A-Za-z0-9-]{10,})\b"), "yuksek", "Slack belirteci"),
    ("google-api-anahtari", re.compile(r"\b(?P<sir>AIza[0-9A-Za-z_-]{35})\b"), "yuksek", "Google API anahtarı"),
    ("stripe-gizli-anahtar", re.compile(r"\b(?P<sir>sk_live_[0-9A-Za-z]{20,})\b"), "kritik", "Stripe canlı anahtarı"),
    ("openai-anthropic-anahtari", re.compile(r"\b(?P<sir>sk-(?:ant-|proj-)?[A-Za-z0-9_-]{32,})\b"), "yuksek",
     "LLM API anahtarı"),
    ("telegram-bot-belirteci", re.compile(r"\b(?P<sir>\d{8,10}:AA[A-Za-z0-9_-]{33})\b"), "yuksek",
     "Telegram bot belirteci"),
    ("ozel-anahtar", re.compile(r"(?P<sir>-----BEGIN (?:RSA |EC |DSA |OPENSSH |PGP |ENCRYPTED )?PRIVATE KEY-----)"),
     "kritik", "Özel anahtar"),
    ("jwt", re.compile(r"\b(?P<sir>eyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,})\b"), "orta",
     "JWT"),
    ("baglanti-dizesi-parolasi", re.compile(r"\b[a-z][a-z0-9+]{2,15}://[^:/\s@]+:(?P<sir>[^@\s/]{6,})@[^\s]+"), "yuksek",
     "Bağlantı dizesinde parola"),
    ("genel-gizli-atama", re.compile(
        r"(?i)\b(?:api[_-]?key|secret(?:[_-]?key)?|access[_-]?token|auth[_-]?token|password|passwd|parola|sifre)"
        r"\w*\s*[:=]\s*[\"'](?P<sir>[^\"'\s]{12,})[\"']"), "orta", "Koda gömülü gizli değer"),
]
YER_TUTUCU = re.compile(r"(?i)example|ornek|örnek|sample|dummy|changeme|placeholder|your[_-]|xxxx|\*\*\*|\$\{|<[a-z_]+>|"
                        r"\{\{|test|fake|sahte|redacted|0000000|1234567")

# Sürüm denetimi ve kullanım ölçümü çağrılarını kapatır (bayrakların yanında).
SEMGREP_ORTAMI = {"SEMGREP_SEND_METRICS": "off", "SEMGREP_ENABLE_VERSION_CHECK": "0"}
TRIVY_ORTAMI = {"TRIVY_DISABLE_TELEMETRY": "true", "TRIVY_SKIP_VERSION_CHECK": "true"}

YOKSAY_DOSYASI = ".guvenlik-yoksay"


def yoksay_desenleri(kok: Path) -> list[str]:
    """`<proje>/.guvenlik-yoksay`: her satır bir desen; `#` yorum, `dizin/` dizin önekidir."""
    try:
        metin = (kok / YOKSAY_DOSYASI).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    desenler = []
    for satir in metin.splitlines():
        satir = satir.split("#", 1)[0].strip()
        if satir:
            desenler.append(satir.replace("\\", "/").lstrip("/"))
    return desenler


def yoksayilan(goreli_yol: str, desenler: list[str]) -> bool:
    """Göreli yol desenlerden birine uyuyor mu? `tests/` dizin öneki, `**` her derinlik, `*` tek parça."""
    yol = str(goreli_yol or "").replace("\\", "/").lstrip("./")
    for desen in desenler:
        if desen.endswith("/"):
            if yol == desen.rstrip("/") or yol.startswith(desen):
                return True
            continue
        if fnmatch.fnmatchcase(yol, desen):
            return True
        if "**" in desen and fnmatch.fnmatchcase(yol, desen.replace("**/", "*")):
            return True
        if fnmatch.fnmatchcase(yol, desen.rstrip("/*") + "/*"):
            return True
    return False


def _konum_yolu(konum: str) -> str:
    """`src/a.py:12` → `src/a.py` (yalnız sondaki sayı satır numarasıdır)."""
    parca = str(konum or "").rsplit(":", 1)
    return parca[0] if len(parca) == 2 and parca[1].isdigit() else str(konum or "")


def entropi(s: str) -> float:
    if not s:
        return 0.0
    sayi = {}
    for ch in s:
        sayi[ch] = sayi.get(ch, 0) + 1
    return -sum(n / len(s) * math.log2(n / len(s)) for n in sayi.values())


def _dosyalar(kok: Path, desenler: list[str] | None = None, kesildi: list | None = None):
    """Taranacak dosyalar; sınır aşılıp yarıda kalırsa `kesildi`ye işaret konur."""
    desenler = desenler or []
    sayac = 0
    for dizin, altlar, dosyalar in os.walk(kok):
        altlar[:] = [a for a in altlar if a not in ATLANAN_DIZINLER]
        for ad in dosyalar:
            yol = Path(dizin) / ad
            if desenler and yoksayilan(str(yol.relative_to(kok)), desenler):
                continue
            try:
                if yol.is_symlink() or not yol.is_file() or yol.stat().st_size > AZAMI_BOYUT:
                    continue
            except OSError:
                continue
            sayac += 1
            if sayac > AZAMI_DOSYA:
                if kesildi is not None:
                    kesildi.append(True)
                return
            yield yol


def sir_tara(kok: Path, hedef: str, ham: str = "", desenler: list[str] | None = None,
             kesildi: list | None = None) -> list[dict]:
    """Yerleşik sır deseni taraması. Kanıtta sır maskelenir; `.guvenlik-yoksay` desenleri elenir."""
    if desenler is None:
        desenler = yoksay_desenleri(kok)
    sonuc = []
    for yol in _dosyalar(kok, desenler, kesildi):
        try:
            veri = yol.read_bytes()
        except OSError:
            continue
        if b"\x00" in veri[:8192]:
            continue
        metin = veri.decode("utf-8", errors="replace")
        goreli = os.path.relpath(yol, kok)
        for no, satir in enumerate(metin.splitlines(), 1):
            if len(satir) > 2000:
                continue
            for kural, desen, ciddiyet, baslik in SIR_DESENLERI:
                for m in desen.finditer(satir):
                    sir = m.group("sir")
                    if kural in ("genel-gizli-atama", "baglanti-dizesi-parolasi"):
                        if YER_TUTUCU.search(sir) or entropi(sir) < 3.0:
                            continue
                    sonuc.append(bulgu.yeni(
                        "yerlesik", "sir", ciddiyet, f"Sır sızıntısı: {baslik}", f"{goreli}:{no}", hedef,
                        kural=kural, aciklama=f"{baslik} deseni eşleşti.", kanit=bulgu.sir_gizle(satir.strip(), sir),
                        oneri="Gerçek bir sırsa iptal edip döndürün; koddan çıkarıp ortam değişkenine/sır kasasına "
                              "taşıyın. Örnek/test değeriyse yanlış-pozitif işaretleyin.",
                        kaynak=["CWE-798"], ham=ham))
    return sonuc


def _python_var(kok: Path) -> bool:
    """Bakılamayan dosya kaldıysa da True: bandit çalışıp kendisi görsün."""
    kesildi: list = []
    return any(yol.suffix == ".py" for yol in _dosyalar(kok, kesildi=kesildi)) or bool(kesildi)


def _semgrep_yapilandirma(kok: Path) -> str:
    for ad in (".semgrep.yml", ".semgrep.yaml", ".semgrep"):
        if (kok / ad).exists():
            return str(kok / ad)
    return "p/default"


def _bandit_haric(hedef: str) -> str:
    """bandit deseni tam yolla eşler: `*/build/*`, ~/build altındaki projenin bütün dosyalarını atlardı."""
    kok = glob.escape(hedef).replace(",", "?")  # virgül desen ayracı
    return ",".join(f"{kok}/{ara}{d}/*" for d in sorted(ATLANAN_DIZINLER) for ara in ("", "*/"))


def tara(dizin: str, hizli: bool = False, argv: list[str] | None = None) -> dict:
    kok = Path(os.path.expanduser(dizin)).resolve()
    if not kok.is_dir():
        raise FileNotFoundError(f"dizin yok: {dizin}")
    hedef = str(kok)
    kosu = Kosu("kod", hedef, argv or ["kod", dizin] + (["--hizli"] if hizli else []))
    h = kosu.ham_yol
    desenler = yoksay_desenleri(kok)
    if desenler:
        kosu.ek["kod_yoksay"] = desenler
    b: list[dict] = []

    b += adim.arac(kosu, "gitleaks", lambda y: [y, "dir", hedef, "--report-format", "json", "--report-path",
                                                 str(h("gitleaks.json")), "--exit-code", "0", "--no-banner"],
                   h("gitleaks.json"), hedef, kok=hedef)
    b += adim.arac(kosu, "osv-scanner", lambda y: [y, "--format", "json", "-r", hedef], h("osv-scanner.json"), hedef,
                   stdout_dosyaya=True, kok=hedef)
    if hizli:
        kosu.atla("trivy", "--hizli")
        kosu.atla("semgrep", "--hizli")
        kosu.atla("syft", "--hizli")
    else:
        b += adim.arac(kosu, "trivy", lambda y: [y, "fs", "--scanners", "vuln,secret,misconfig", "--format", "json",
                                                  "--output", str(h("trivy.json")), "--quiet", "--disable-telemetry",
                                                  hedef],
                       h("trivy.json"), hedef, kok=hedef, ek_ortam=TRIVY_ORTAMI)
    if _python_var(kok):
        b += adim.arac(kosu, "bandit", lambda y: [y, "-r", hedef, "-f", "json", "-o", str(h("bandit.json")), "-q",
                                                   "-x", _bandit_haric(hedef)],
                       h("bandit.json"), hedef, kok=hedef)
    else:
        kosu.tamam("bandit", not_="Python dosyası yok")  # bakılacak dosya kalmadı: eski bulgular kapanabilir
    if not hizli:
        b += adim.arac(kosu, "semgrep", lambda y: [y, "scan", "--config", _semgrep_yapilandirma(kok), "--json",
                                                    "--metrics=off", "--quiet", "--output", str(h("semgrep.json")),
                                                    hedef],
                       h("semgrep.json"), hedef, kok=hedef, ek_ortam=SEMGREP_ORTAMI)
        adim.arac(kosu, "syft", lambda y: [y, f"dir:{hedef}", "-o", f"syft-json={h('syft.json')}", "-q"],
                  h("syft.json"), hedef, kok=hedef, ek_ortam={"SYFT_CHECK_FOR_APP_UPDATE": "false"})
        if h("syft.json").is_file():
            kosu.ek["sbom"] = ayristicilar.syft.ozet(h("syft.json").read_text(encoding="utf-8", errors="replace"))
            kosu.ek["sbom"]["dosya"] = kosu.goreli(h("syft.json"))

    import time
    bas = time.monotonic()
    kesildi: list = []
    yerlesik = sir_tara(kok, hedef, desenler=desenler, kesildi=kesildi)
    if kesildi:
        kosu.hata("yerlesik-sir", f"{AZAMI_DOSYA} dosya sınırı aşıldı; kalan dosyalara bakılmadı")
    else:
        kosu.tamam("yerlesik-sir", round(time.monotonic() - bas, 2), len(yerlesik))
    b += yerlesik
    if desenler:
        # Dış araçlar yoksayma dosyasını bilmez: bulguları konuma göre burada eleriz.
        b = [x for x in b if not yoksayilan(_konum_yolu(x.get("konum", "")), desenler)]
    return kosu.bitir(b)
