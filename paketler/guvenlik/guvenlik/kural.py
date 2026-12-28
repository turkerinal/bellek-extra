"""Komut çalıştırma onayını deterministik `allow / deny / ask` kararına bağlayan kural motoru.

Tek basit komutlar için argv önek kuralları, her metin için regex/dize kuralları ve her zaman yasak
olan tehlikeli dizilimler değerlendirilir. Yalnız stdlib kullanır.
"""

from __future__ import annotations

import re
import shlex
import unicodedata

SARMALAYICILAR = frozenset({
    "sudo", "doas", "su", "pkexec", "run0", "env", "xargs", "nohup", "timeout",
    "nice", "ionice", "chroot", "nsenter", "setsid", "stdbuf", "watch",
})
KABUKLAR = frozenset({"sh", "bash", "zsh", "dash", "fish"})


class KuralHata(ValueError):
    """Geçersiz kural ya da varsayılan karar."""


# ---------------------------------------------------------------------------
# Her zaman yasak dizilimler
# ---------------------------------------------------------------------------

_YASAK_RM_KOK = re.compile(
    r"\brm\s+(?:(?:-[a-zA-Z]*[rfRF][a-zA-Z]*|--recursive|--force|--no-preserve-root)\s+)+/\*?(?:\s|$|[;&|])")
_YASAK_MKFS = re.compile(r"\bmkfs(?:\.[a-z0-9]+)?\b")
_YASAK_DD = re.compile(r"\bdd\b[^\n]*\bof=/dev/")
_YASAK_FORK = re.compile(r":\s*\(\s*\)\s*\{")
_YASAK_PASSWD = re.compile(r"(?<![\w-])passwd(?![\w-])")
_YASAK_BORU = re.compile(
    r"\b(?:curl|wget)\b[^\n|]*\|\s*(?:sudo\s+)?(?:/\S*/)?(?:sh|bash|zsh|dash|ksh)\b")
_YASAK_SQL_DROP = re.compile(r"\bdrop\s+(?:database|table|schema|index|view)\b")
_YASAK_SQL_TRUNCATE = re.compile(r"\btruncate\s+table\b")
_YASAK_REDIS = re.compile(r"\bflush(?:all|db)\b")
_YASAK_FABRIKA = re.compile(
    r"/(?:factory[_-]?reset|reset[_-]?all|firmware[_-]?reset)\b")
# Ters tırnak ya da komut ikamesi içinde tehlikeli dizilim
_YASAK_GOMULU = re.compile(
    r"(?:`[^`]*\b(?:rm\s+(?:-[rfRF]+|--recursive|--force)|mkfs|dd\b[^`]*\bof=/dev/)[^`]*`)"
    r"|(?:\$\([^)]*\b(?:rm\s+(?:-[rfRF]+|--recursive|--force)|mkfs|dd\b[^)]*\bof=/dev/)[^)]*\))")

YASAK_REGEX = [
    ("rm-kok", _YASAK_RM_KOK, "kök dizini silme (rm -rf /) yasak"),
    ("mkfs", _YASAK_MKFS, "dosya sistemi oluşturma (mkfs) yasak"),
    ("dd-aygit", _YASAK_DD, "aygıta doğrudan yazma (dd of=/dev/...) yasak"),
    ("fork-bombasi", _YASAK_FORK, "fork bombası (:(){...) yasak"),
    ("passwd", _YASAK_PASSWD, "passwd etkileşimli parola değişimi yasak"),
    ("boru-kabuk", _YASAK_BORU, "curl/wget çıktısını kabuğa boruyla çalıştırma yasak"),
    ("sql-drop", _YASAK_SQL_DROP, "veritabanı şeması/tablosu silme (DROP ...) yasak"),
    ("sql-truncate", _YASAK_SQL_TRUNCATE, "tabloyu boşaltma (TRUNCATE TABLE) yasak"),
    ("redis-flush", _YASAK_REDIS, "Redis tüm veriyi silme (FLUSHALL/FLUSHDB) yasak"),
    ("fabrika-ayari", _YASAK_FABRIKA, "cihazı fabrika ayarına döndürme yolu yasak"),
    ("gomulu-tehlikeli", _YASAK_GOMULU, "komut ikamesi içinde tehlikeli komut yasak"),
]

# ---------------------------------------------------------------------------
# Yalnız guclu=True ile izin verilen dizilimler
# ---------------------------------------------------------------------------

_GUCLU_YENIDEN_BASLAT = re.compile(
    r"(?:^|[;&|])\s*(?:sudo\s+)?(?:/\S*/)?(?:reboot|shutdown|poweroff|halt)\b")
_GUCLU_FIRMWARE = re.compile(r"\bsysupgrade\b|\bmtd\s+write\b")
_GUCLU_GUVENLIK_DUVARI = re.compile(
    r"\biptables\b[^\n]*\s-F(?:\s|$)|\bnft\s+flush\s+ruleset\b")
_GUCLU_HEREDOC = re.compile(r"<<-?\s*['\"]?[A-Za-z_\\]")
_GUCLU_SERVIS = re.compile(r"\bsystemctl\b[^\n]*\b(?:stop|disable)\b")
_GUCLU_RM_RF = re.compile(
    r"\brm\s+(?:(?:-[rfRF]+|--recursive|--force)\s+)+")
_GUCLU_CHMOD = re.compile(
    r"\bchmod\b[^\n]*(?:\s-R\s+0?777\b|\s0?777\s+-R\b)")
_GUCLU_ETC = re.compile(r">>?\s*/etc/")
_GUCLU_KULLANICI_SIL = re.compile(r"(?<![\w-])(?:userdel|deluser)(?![\w-])")

GUCLU_REGEX = [
    ("yeniden-baslat", _GUCLU_YENIDEN_BASLAT,
     "yeniden başlatma/kapatma yalnız guclu=True ile yapılabilir"),
    ("firmware", _GUCLU_FIRMWARE,
     "firmware yazımı (sysupgrade/mtd write) yalnız guclu=True ile yapılabilir"),
    ("guvenlik-duvari", _GUCLU_GUVENLIK_DUVARI,
     "güvenlik duvarı temizliği yalnız guclu=True ile yapılabilir"),
    ("heredoc", _GUCLU_HEREDOC,
     "çok satırlı heredoc yalnız guclu=True ile yapılabilir"),
    ("servis-durumu", _GUCLU_SERVIS,
     "yönetilen servisi durdurma/devre dışı bırakma yalnız guclu=True ile yapılabilir"),
    ("rm-rf", _GUCLU_RM_RF,
     "rm -rf yalnız guclu=True ile yapılabilir"),
    ("chmod-777", _GUCLU_CHMOD,
     "chmod -R 777 yalnız guclu=True ile yapılabilir"),
    ("etc-yazma", _GUCLU_ETC,
     "/etc/ altına yazma yalnız guclu=True ile yapılabilir"),
    ("kullanici-sil", _GUCLU_KULLANICI_SIL,
     "kullanıcı silme (userdel/deluser) yalnız guclu=True ile yapılabilir"),
]


def _derlenmis_desenleri_uyarla():
    """Tüm metin desenlerini büyük/küçük harf duyarsız yapar."""
    global YASAK_REGEX, GUCLU_REGEX
    YASAK_REGEX = [
        (ad, re.compile(r.pattern, r.flags | re.IGNORECASE), neden)
        for ad, r, neden in YASAK_REGEX
    ]
    GUCLU_REGEX = [
        (ad, re.compile(r.pattern, r.flags | re.IGNORECASE), neden)
        for ad, r, neden in GUCLU_REGEX
    ]


_derlenmis_desenleri_uyarla()

_ATAMA = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
_AKSIYONLAR = ("allow", "deny", "ask")


# ---------------------------------------------------------------------------
# Komut ayrıştırma
# ---------------------------------------------------------------------------

def komut_coz(komut: str) -> list[str] | None:
    """Tek basit komutu argv listesine çevirir; karmaşık/riskli biçimlerde None döner."""
    if not isinstance(komut, str) or not komut.strip():
        return None
    if any(ch in komut for ch in ("\n", "\r", ";", "&", "|", ">", "<", "`", "{", "}", ",")):
        return None
    if "$(" in komut or "${" in komut or "<<" in komut:
        return None
    for ch in komut:
        if unicodedata.category(ch) in ("Cc", "Cf", "Cs"):
            return None
    try:
        argv = shlex.split(komut, posix=True)
    except ValueError:
        return None
    if not argv or not argv[0]:
        return None
    if _ATAMA.match(argv[0]):
        return None
    ilk = argv[0].rsplit("/", 1)[-1]
    if ilk in SARMALAYICILAR or ilk in KABUKLAR:
        return None
    if any(t in ("-exec", "-execdir", "-delete") for t in argv[1:]):
        return None
    if any(not isinstance(t, str) for t in argv):
        return None
    return argv


def onek_eslesir(argv: list[str], onek: list[str]) -> bool:
    """argv, önek listesiyle birebir başlıyor mu? Önek 1-8 boş olmayan dize olmalı."""
    if not isinstance(onek, (list, tuple)) or not 1 <= len(onek) <= 8:
        return False
    if not all(isinstance(x, str) and x for x in onek):
        return False
    if not isinstance(argv, (list, tuple)) or len(argv) < len(onek):
        return False
    return list(argv[:len(onek)]) == list(onek)


# ---------------------------------------------------------------------------
# Kural doğrulama
# ---------------------------------------------------------------------------

def kural_dogrula(kural: dict) -> str | None:
    """Kuralı doğrular; hata varsa Türkçe nedeni, geçerliyse None döner."""
    if not isinstance(kural, dict):
        return "kural bir sözlük olmalı"
    tur = kural.get("tur")
    if tur not in ("argv", "regex", "string"):
        return "tur 'argv', 'regex' ya da 'string' olmalı"
    aksiyon = kural.get("aksiyon")
    if aksiyon not in _AKSIYONLAR:
        return "aksiyon 'allow', 'deny' ya da 'ask' olmalı"
    oncelik = kural.get("oncelik", 0)
    if isinstance(oncelik, bool) or not isinstance(oncelik, int) or not 0 <= oncelik <= 100:
        return "oncelik 0-100 arasında bir tamsayı olmalı"
    if "ad" in kural and kural["ad"] is not None:
        ad = kural["ad"]
        if not isinstance(ad, str) or not ad.strip() or len(ad) > 120:
            return "ad boş olmayan kısa bir dize olmalı"
    desen = kural.get("desen")
    if tur == "argv":
        if not isinstance(desen, list) or not 1 <= len(desen) <= 8:
            return "argv deseni 1-8 dizeden oluşan bir liste olmalı"
        for parca in desen:
            if not isinstance(parca, str) or not parca.strip():
                return "argv desenindeki her parça boş olmayan bir dize olmalı"
    elif tur == "regex":
        if not isinstance(desen, str) or not desen:
            return "regex deseni boş olmayan bir dize olmalı"
        try:
            re.compile(desen)
        except re.error as e:
            return f"regex derlenemedi: {e}"
    else:  # string
        if not isinstance(desen, str) or not desen:
            return "string deseni boş olmayan bir dize olmalı"
    return None


def _kural_derle(kural: dict):
    """Doğrulanmış kuralı eşleştirme için hazırlar."""
    tur = kural["tur"]
    desen = kural["desen"]
    if tur == "regex":
        return ("regex", re.compile(desen, re.IGNORECASE))
    if tur == "string":
        return ("string", desen)
    return ("argv", list(desen))


# ---------------------------------------------------------------------------
# Değerlendirme
# ---------------------------------------------------------------------------

def degerlendir(komut: str, kurallar=(), guclu: bool = False, varsayilan: str = "allow") -> dict:
    """Komutu kurallara göre değerlendirir; deny/ask/allow kararı döner."""
    if varsayilan not in _AKSIYONLAR:
        raise KuralHata("varsayilan 'allow', 'ask' ya da 'deny' olmalı")
    hazir = []
    for sira, kural in enumerate(kurallar):
        hata = kural_dogrula(kural)
        if hata:
            raise KuralHata(hata)
        hazir.append((sira, kural, _kural_derle(kural)))

    def sonuc(karar, kural_adi, neden, argv):
        return {"karar": karar, "kural": kural_adi, "neden": neden, "argv": argv}

    if not isinstance(komut, str) or not komut.strip():
        return sonuc("deny", None, "boş komut", None)

    argv = komut_coz(komut)

    for ad, desen, neden in YASAK_REGEX:
        if desen.search(komut):
            return sonuc("deny", ad, neden, argv)

    if not guclu:
        for ad, desen, neden in GUCLU_REGEX:
            if desen.search(komut):
                return sonuc("deny", ad, neden, argv)

    # Önceliğe göre azalan; eşit öncelikte giriş sırası korunur (kararlı sıralama).
    sirali = sorted(hazir, key=lambda x: (-x[1].get("oncelik", 0), x[0]))
    for _sira, kural, (tur, derlenmis) in sirali:
        if tur == "string":
            eslesti = derlenmis in komut
        elif tur == "regex":
            eslesti = derlenmis.search(komut) is not None
        else:
            eslesti = argv is not None and onek_eslesir(argv, derlenmis)
        if eslesti:
            ad = kural.get("ad") or None
            neden = f"kural: {ad}" if ad else f"{kural['aksiyon']} kuralı"
            return sonuc(kural["aksiyon"], ad, neden, argv)

    return sonuc(varsayilan, None, f"varsayılan: {varsayilan}", argv)


def komut_tehlikeli_mi(komut: str, guclu: bool = False) -> str | None:
    """Komut reddedilecekse nedenini, değilse None döner."""
    sonuc = degerlendir(komut, guclu=guclu)
    if sonuc["karar"] == "deny":
        return sonuc["neden"]
    return None
