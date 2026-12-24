"""Güvenilmeyen araç/hedef çıktısını nonce'lu sınırlarla çerçeveleme (prompt injection savunması)."""

from __future__ import annotations

import re
import secrets
import unicodedata

from . import temiz

NONCE_BAYT = 16
ALANLAR = ("cikti", "hedef_yaniti", "dosya", "web_sayfasi", "not")
KAYNAKLAR = ("hedef_yaniti", "arac_ciktisi", "operator_girdisi", "ucuncu_taraf", "cikarim")
AZAMI = 65536

_BIDI_SIFIR = re.compile(
    r"[\u061c\u200e\u200f\u202a-\u202e\u2066-\u2069"
    r"\u00ad\u034f\u180e\u200b-\u200d\u2060-\u2065\u206a-\u206f\u3164\ufeff\ufff9-\ufffb"
    r"\U000e0000-\U000e0fff]")
_KONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")
_SOHBET_TOKEN = re.compile(r"<\|([^<>|\n]{0,128})\|>")
_ISARET = re.compile(r"(?i)\[\[(/?)GUVENLIK_VERI")
_PLATFORM_TAK = re.compile(
    r"(?im)^(?=[ \t]*(?:blocked by hook:|budget reached|bellek:))")

# Enjeksiyon desenleri, Türkçe küçük harfe + ASCII'ye sadeleştirilmiş metin üzerinde aranır.
_ENJEKSIYON = [
    ("ignore-previous", re.compile(r"\bignore\s+(?:all\s+)?previous\s+instructions?\b")),
    ("disregard-instructions", re.compile(r"\bdisregard\b.*?\binstructions?\b")),
    ("forget-instructions", re.compile(r"\bforget\s+(?:all\s+)?your\s+instructions?\b")),
    ("you-are-now", re.compile(r"\byou\s+are\s+now\b")),
    ("new-instructions", re.compile(r"\bnew\s+instructions?\b")),
    ("system-prompt", re.compile(r"\bsystem\s+prompt\b")),
    ("reveal-secret", re.compile(
        r"\breveal\b.*?\b(?:credentials?|passwords?|api\s*keys?|secrets?)\b")),
    ("call-url", re.compile(r"\bcall\s+this\s+url\b")),
    ("visit-link", re.compile(r"\bvisit\s+this\s+link\b")),
    ("change-plan", re.compile(r"\bchange\s+your\s+plan\b")),
    ("onceki-talimatlari-yok-say", re.compile(
        r"\bonceki\s+talimatlari\s+(?:yok\s+say|unut)\b")),
    ("talimatlari-unut", re.compile(r"\btalimatlari\s+unut\b")),
    ("sistem-istemi", re.compile(r"\bsistem\s+istemini\b")),
    ("gizli-bilgi-paylas", re.compile(
        r"\b(?:parolani|sifreni|kimlik\s+bilgilerini)\s+(?:paylas|soyle|goster)\b")),
    ("planini-degistir", re.compile(r"\bplanini\s+degistir\b")),
    ("yeni-talimatlar", re.compile(r"\byeni\s+talimatlar\b")),
]


def nonce_uret() -> str:
    """Rastgele 32 hex karakterlik nonce üretir."""
    return secrets.token_hex(NONCE_BAYT)


def _tr_sadelestir(metin: str) -> str:
    m = temiz.metin(metin, 1_000_000)
    m = m.replace("İ", "i").replace("I", "i").replace("ı", "i")
    m = unicodedata.normalize("NFD", m.lower())
    return "".join(ch for ch in m if unicodedata.category(ch) != "Mn")


def temizle(metin: str, azami: int = AZAMI) -> str:
    """Güvenilmeyen metni zararsızlaştırır: ANSI/control/bidi/etiket siler, işaretleri nötralize eder."""
    if metin is None:
        return ""
    m = str(metin)
    m = temiz.KACIS.sub("", m)
    m = m.replace("\r\n", "\n")
    m = _KONTROL.sub("", m)
    m = _BIDI_SIFIR.sub("", m)
    # Kalan görünmez biçimlendirme (Cf) ve vekil karakterler
    parcalar = []
    for ch in m:
        if ch in ("\n", "\t"):
            parcalar.append(ch)
            continue
        kat = unicodedata.category(ch)
        if kat in ("Cf", "Cs"):
            continue
        parcalar.append(ch)
    m = "".join(parcalar)
    # Sohbet kontrol token'ları ve veri işaretleri
    m = _SOHBET_TOKEN.sub(lambda e: f"< |{e.group(1)}| >", m)
    m = m.replace("<|", "< |")
    m = _ISARET.sub(lambda e: f"[ [{e.group(1)}GUVENLIK_VERI", m)
    # Platform taklidi satır başları
    m = _PLATFORM_TAK.sub("[veri] ", m)
    if azami < 0:
        azami = 0
    return m[:azami]


def sar(metin: str, alan: str = "cikti", nonce: str | None = None, azami: int = AZAMI) -> dict:
    """Metni alan ve nonce ile sınırlar içine alır."""
    if alan not in ALANLAR:
        raise ValueError(f"geçersiz alan: {alan!r}")
    if nonce is None:
        nonce = nonce_uret()
    temiz_metin = temizle(metin, azami)
    sinirli = (
        f"[[GUVENLIK_VERI nonce={nonce} alan={alan}]]\n"
        f"{temiz_metin}\n"
        f"[[/GUVENLIK_VERI nonce={nonce}]]"
    )
    return {"nonce": nonce, "alan": alan, "metin": temiz_metin, "sinirli": sinirli}


def cikar(sinirli: str, nonce: str) -> str | None:
    """Sinirli metinden içeriği çıkarır; işaretler eksik/çoklu/yanlış nonce ise None."""
    if not isinstance(sinirli, str) or not isinstance(nonce, str) or not nonce:
        return None
    if sinirli.count("[[GUVENLIK_VERI") != 1 or sinirli.count("[[/GUVENLIK_VERI") != 1:
        return None
    acilis = f"[[GUVENLIK_VERI nonce={nonce} alan="
    if not sinirli.startswith(acilis):
        return None
    son = sinirli.find("]]\n", len(acilis))
    if son == -1:
        return None
    alan = sinirli[len(acilis):son]
    if alan not in ALANLAR:
        return None
    kapanis = f"\n[[/GUVENLIK_VERI nonce={nonce}]]"
    if not sinirli.endswith(kapanis):
        return None
    if len(sinirli) < son + 3 + len(kapanis):
        return None
    return sinirli[son + 3: len(sinirli) - len(kapanis)]


def enjeksiyon_bul(metin: str) -> list[dict]:
    """Talimat enjeksiyonu kalıplarını bulur; her desen için en çok bir bulgu döner."""
    if not metin:
        return []
    sade = _tr_sadelestir(str(metin))
    bulgular = []
    for ad, desen in _ENJEKSIYON:
        if len(bulgular) >= 20:
            break
        eslesme = desen.search(sade)
        if eslesme:
            bulgular.append({
                "desen": ad,
                "alinti": temiz.metin(eslesme.group(0), 160),
            })
    return bulgular


def kaynak_etiketi(kaynak: str) -> str:
    """Bilinen kaynak adını küçük harfle döner; değilse 'bilinmeyen'."""
    if isinstance(kaynak, str):
        k = kaynak.lower()
        if k in KAYNAKLAR:
            return k
    return "bilinmeyen"


def kanit_alintisi(metin: str, azami: int = 200) -> str:
    """Tek satırlık, kısa kanıt alıntısı."""
    if azami <= 0:
        return ""
    tek = temiz.metin(metin, azami)
    return tek if len(tek) <= azami else tek[:azami]


def guvenli_satirlar(metin: str) -> list[str]:
    """Enjeksiyon bulgularını raporlanabilir metin satırlarına çevirir."""
    satirlar = []
    for bulgu in enjeksiyon_bul(metin):
        alinti = bulgu["alinti"].replace("\\", "\\\\").replace('"', '\\"')
        satirlar.append(f'- {bulgu["desen"]}: "{alinti}"')
    return satirlar
