"""Veri ve hesap katmanı: bu makinedeki dosyaların ve saklı kimlik bilgilerinin salt-okunur denetimi.

Ağa çıkmaz, onay istemez (yalnız kullanıcının kendi ev klasörünü okur, `yerel` gibi). Sır değeri hiçbir zaman
diske ya da rapora yazılmaz: yalnız dosya yolu, izin ve satır numarası raporlanır; bilinen belirteçler maskelenir.
Bulgu öneki `veri-` (veriler/yedekler) ya da `hesap-` (hesaplar/parolalar); operasyon bunları ilgili katmana koyar.
"""

import os
import stat
from pathlib import Path

from . import araclar, bulgu, kosu, temiz
from .kosu import Kosu

HEDEF = "veri"

# Düz metin kimlik bilgisi tutabilen yaygın dosyalar (ev klasörüne göreli).
_KIMLIK_DOSYALARI = (
    (".git-credentials", "Git düz metin kimlik bilgileri", "hesap-git-credentials"),
    (".netrc", "netrc düz metin parola/oturum bilgisi", "hesap-netrc"),
    (".aws/credentials", "AWS düz metin erişim anahtarları", "hesap-aws-credentials"),
    (".pypirc", "PyPI düz metin parola/belirteci", "hesap-pypirc"),
    (".npmrc", "npm düz metin belirteci", "hesap-npmrc"),
    (".config/gh/hosts.yml", "GitHub CLI düz metin oturum belirteci", "hesap-gh-token"),
    (".docker/config.json", "Docker düz metin kayıt defteri kimlik bilgisi", "hesap-docker-auth"),
)
_GIZLI_DIZINLER = (".ssh", ".gnupg", ".aws", ".config/gh")
_GIZLI_UZANTILAR = (".pem", ".key", ".p12", ".pfx")
_GECMIS_DOSYALARI = (".bash_history", ".zsh_history", ".python_history", ".node_repl_history")

# Geçmişte ve dosyalarda bilinen sır biçimleri; sır değeri raporlanmaz, yalnız varlığı ve yeri.
_SIR_DESENLERI = (
    ("github", r"\bgh[pousr]_[A-Za-z0-9]{20,}\b|\bgithub_pat_[A-Za-z0-9_]{40,}\b"),
    ("aws", r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"),
    ("telegram", r"\b\d{8,10}:AA[A-Za-z0-9_-]{33}\b"),
    ("api-anahtari", r"\bsk-(?:ant-|proj-)?[A-Za-z0-9_-]{20,}\b|\bAIza[0-9A-Za-z_-]{35}\b"),
    ("ozel-anahtar", r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    ("parola-atamasi", r"(?i)\b(?:password|parola|passwd|secret|token)\s*[=:]\s*['\"]?[^\s'\"]{6,}"),
)


def _izin(yol: Path) -> int:
    try:
        return stat.S_IMODE(yol.stat().st_mode)
    except OSError:
        return 0o600


def _grup_diger_acik(mode: int) -> bool:
    return bool(mode & (stat.S_IRWXG | stat.S_IRWXO))


def _b(kural: str, ciddiyet: str, baslik: str, konum: str, aciklama: str, kanit: str = "") -> dict:
    # Rapor yalnız bulguyu yazar (ev/usb gibi); oneri alanı boş kalır.
    return bulgu.yeni("yerlesik", "sir" if kural.startswith("hesap-") else "yapilandirma", ciddiyet, baslik, konum,
                      HEDEF, kural=kural, aciklama=aciklama, kanit=kanit)


def ssh_izin_bulgulari(ev: Path) -> list[dict]:
    b = []
    for ad in _GIZLI_DIZINLER:
        d = ev / ad
        if not d.is_dir():
            continue
        mode = _izin(d)
        if ad == ".ssh" and _grup_diger_acik(mode):
            b.append(_b("veri-ssh-dizin-izni", "orta", f"{ad} klasörü grup/diğer kullanıcılara açık",
                        str(d), "Özel anahtarların bulunduğu klasör başkaları tarafından okunabilir.", f"izin={oct(mode)}"))
        elif ad == ".gnupg" and _grup_diger_acik(mode):
            b.append(_b("veri-gnupg-dizin-izni", "orta", "gnupg klasörü grup/diğer kullanıcılara açık",
                        str(d), "GPG anahtar halkası başkaları tarafından okunabilir.", f"izin={oct(mode)}"))
    ssh = ev / ".ssh"
    if not ssh.is_dir():
        return b
    try:
        dosyalar = sorted(ssh.iterdir())
    except OSError:
        return b
    for f in dosyalar:
        if not f.is_file():
            continue
        ad = f.name
        if ad == "authorized_keys":
            mode = _izin(f)
            if mode & stat.S_IWOTH:
                b.append(_b("veri-authorized-keys-yazilabilir", "yuksek",
                            "authorized_keys dünya tarafından yazılabilir", str(f),
                            "Herhangi bir yerel kullanıcı bu dosyaya anahtar ekleyip oturum açabilir.",
                            f"izin={oct(mode)}"))
            continue
        if ad.startswith(("id_",)) or f.suffix.lower() in _GIZLI_UZANTILAR:
            if ad.endswith(".pub"):
                continue
            mode = _izin(f)
            if _grup_diger_acik(mode):
                b.append(_b("veri-ozel-anahtar-izni", "yuksek", "özel anahtar dosyası başkalarına açık",
                            str(f), "Özel anahtar grup ya da diğer kullanıcılar tarafından okunabilir: bu makinedeki "
                            "başka bir hesap sizin adınıza oturum açabilir.", f"izin={oct(mode)}"))
            if _parolasiz_mi(f):
                b.append(_b("veri-ozel-anahtar-parolasiz", "yuksek", "özel anahtar parolasız",
                            str(f), "Anahtar parolasız: dosyayı ele geçiren bir saldırgan anahtarı doğrudan kullanır."))
    return b


def _parolasiz_mi(yol: Path) -> bool:
    """ssh-keygen ile parolasız özel anahtar mı? (Yalnız genel anahtar türetilir; sır değeri okunmaz/yazılmaz.)"""
    if not araclar.bul("ssh-keygen"):
        return False
    try:
        r = araclar.calistir(["ssh-keygen", "-y", "-P", "", "-f", str(yol)], zaman_asimi=10)
    except araclar.AracHata:
        return False
    cikti = (r["stdout"] or "").strip()
    return r["kod"] == 0 and any(x in cikti for x in ("ssh-", "ecdsa-", "sk-ssh", "sk-ecdsa"))



def kimlik_dosyasi_bulgulari(ev: Path) -> list[dict]:
    b = []
    for goreli, ad, kural in _KIMLIK_DOSYALARI:
        f = ev / goreli
        if not f.is_file():
            continue
        try:
            icerik = f.read_text(encoding="utf-8", errors="replace")[:200_000]
        except OSError:
            continue
        mode = _izin(f)
        aciklama = f"{ad} düz metin olarak diskte duruyor ({goreli})."
        if _grup_diger_acik(mode):
            aciklama += " Ayrıca dosyanın izinleri grup/diğer kullanıcılara açık."
        if goreli.endswith("config.json") and '"auth"' not in icerik:
            continue
        if goreli.endswith("hosts.yml") and "oauth_token" not in icerik and "token" not in icerik:
            continue
        if goreli.endswith("credentials") and not icerik.strip():
            continue
        if goreli.endswith(".netrc") and "password" not in icerik and "login" not in icerik:
            continue
        b.append(_b(kural, "orta" if not _grup_diger_acik(mode) else "yuksek", ad, str(f), aciklama,
                    f"izin={oct(mode)}"))
    return b


def _desen_bul(icerik: str) -> list[tuple[str, int]]:
    """İçerikte bilinen sır biçimlerini arar; (tür, satır numarası) döner. Değer döndürmez."""
    import re
    sonuc = []
    satirlar = icerik.splitlines()
    for ad, desen in _SIR_DESENLERI:
        rx = re.compile(desen)
        for no, s in enumerate(satirlar, 1):
            if rx.search(s):
                sonuc.append((ad, no))
                break
    return sonuc


def gecmis_bulgulari(ev: Path) -> list[dict]:
    """Kabuk geçmişinde açıkta duran sır deseni var mı? Değer asla yazılmaz, yalnız tür ve satır no."""
    b = []
    for ad in _GECMIS_DOSYALARI:
        f = ev / ad
        if not f.is_file():
            continue
        try:
            with f.open("r", encoding="utf-8", errors="replace") as fh:
                icerik = fh.read(2_000_000)
        except OSError:
            continue
        for tur, no in _desen_bul(icerik):
            b.append(_b("hesap-gecmis-sir", "orta", f"kabuk geçmişinde {tur} kalıbı", f"{f}:{no}",
                        "Geçmiş dosyasında parola/anahtar kalıbına benzeyen bir satır var; değeri raporlanmadı. "
                        "Bu dosyayı okuyabilen bir süreç sırrı ele geçirebilir.", f"tür={tur}"))
            break  # dosya başına tek bulgu yeterli
    return b


def _izin_uyarilari(ev: Path) -> list[dict]:
    """Ev dizinindeki yapılandırma klasörlerinin izni ya da sahipliği sıra dışı mı?"""
    b = []
    for goreli in (".config/bellek", ".config/guvenlik"):
        d = ev / goreli
        if d.is_dir() and _grup_diger_acik(_izin(d)):
            b.append(_b("veri-ayar-dizin-izni", "dusuk", f"{goreli} klasörü grup/diğer kullanıcılara açık", str(d),
                        "Anahtar, ayar ya da oturum bilgisi taşıyan klasör başkaları tarafından okunabilir.",
                        f"izin={oct(_izin(d))}"))
    return b


def denetle(argv: list[str] | None = None, ev: Path | None = None) -> dict:
    """Veri ve hesap katmanı denetimi (salt okunur, ağsız, onaysız)."""
    ev = Path(ev) if ev is not None else Path.home()
    kosu = Kosu("veri", HEDEF, argv or ["veri"])
    b = []
    try:
        bas = __import__("time").monotonic()
        b += ssh_izin_bulgulari(ev)
        b += kimlik_dosyasi_bulgulari(ev)
        b += gecmis_bulgulari(ev)
        b += _izin_uyarilari(ev)
        kosu.tamam("veri-hesap", 0, len(b))
        kosu.ek["ev"] = str(temiz.metin(str(ev), 300))
    except OSError as e:
        kosu.hata("veri-hesap", str(e))
    return kosu.bitir(b)
