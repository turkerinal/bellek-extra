"""Ortak bulgu biçimi, ciddiyet eşlemesi, sır maskeleme ve tekilleştirme."""

import hashlib
import re

from . import temiz

CIDDIYETLER = ("bilgi", "dusuk", "orta", "yuksek", "kritik")
TURLER = ("sir", "sast", "bagimlilik", "yapilandirma", "web", "ag", "yerel", "denetim")
DURUMLAR = ("acik", "duzeltildi", "yanlis-pozitif", "kabul")
# Kanıt gücü ve doğrulama (PentAGI/ARTEX bulgu şemasından uyarlanan isteğe bağlı alanlar).
POE_SEVIYELERI = (0, 1, 2, 3, 4)
DOGRULAMA = ("dogrulandi", "dogrulanmadi", "engellendi", "degerlendirilmedi", "yanlis-pozitif")
KAYNAK_TURLERI = ("hedef_yaniti", "arac_ciktisi", "operator_girdisi", "ucuncu_taraf", "cikarim")

# Maskelemeden önceki kesme sırrı ortadan bölüp tanınmaz yapabilir; asıl kısaltma maskelemeden sonradır.
TEMIZ_AZAMI = 100_000

# Araçtan araca ciddiyet eşleme tablosu (anahtarlar küçük harfe çevrilerek aranır).
_ORTAK = {"critical": "kritik", "high": "yuksek", "medium": "orta", "moderate": "orta", "low": "dusuk",
          "info": "bilgi", "informational": "bilgi", "unknown": "bilgi", "negligible": "bilgi", "none": "bilgi"}
CIDDIYET_ESLEME = {
    "gitleaks": {"*": "yuksek"},
    "osv-scanner": _ORTAK,
    "bandit": {"high": "yuksek", "medium": "orta", "low": "dusuk", "undefined": "bilgi"},
    "testssl": {"critical": "kritik", "high": "yuksek", "medium": "orta", "low": "dusuk", "warn": "dusuk",
                "info": "bilgi"},
    "zaproxy": {"3": "yuksek", "2": "orta", "1": "dusuk", "0": "bilgi", "high": "yuksek", "medium": "orta",
                "low": "dusuk", "informational": "bilgi"},
    "nikto": {"*": "dusuk"},
    "sqlmap": {"*": "kritik"},
    "gobuster": {"*": "bilgi"},
    "lynis": {"warning": "orta", "suggestion": "dusuk"},
}


def ciddiyet_esle(arac: str, deger, varsayilan: str = "orta") -> str:
    tablo = CIDDIYET_ESLEME.get(arac, _ORTAK)
    if "*" in tablo:
        return tablo["*"]
    return tablo.get(str(deger).strip().lower(), varsayilan)


def cvss_ciddiyet(puan) -> str | None:
    try:
        p = float(puan)
    except (TypeError, ValueError):
        return None
    if p >= 9.0:
        return "kritik"
    if p >= 7.0:
        return "yuksek"
    if p >= 4.0:
        return "orta"
    if p > 0:
        return "dusuk"
    return "bilgi"


def ciddiyet_sira(c: str) -> int:
    return CIDDIYETLER.index(c) if c in CIDDIYETLER else 0


def esik_coz(metin: str) -> tuple[int, bool]:
    """'orta+' -> (2, True) en az orta; 'orta' -> (2, False) tam eşit."""
    arti = metin.endswith("+")
    ad = metin.rstrip("+")
    if ad not in CIDDIYETLER:
        raise ValueError(f"bilinmeyen ciddiyet: {ad} ({'|'.join(CIDDIYETLER)})")
    return CIDDIYETLER.index(ad), arti


def maskele(deger: str) -> str:
    """Sır değeri: ilk 4 karakter + '…'."""
    deger = str(deger or "")
    if not deger:
        return ""
    return deger[:4] + "…"


def sir_gizle(metin: str, sir: str) -> str:
    """Metin içindeki sır değerini maskeler; ayrıca kısa tutar."""
    metin = str(metin or "")
    if sir and len(sir) >= 4:
        metin = metin.replace(sir, maskele(sir))
    return kisalt(metin)


# Bilinen belirteç biçimleri: araç çıktısı bunları ham taşıyorsa kanıtta maskelenir.
_BILINEN_SIRLAR = [
    re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"),                      # AWS
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b"),                      # GitHub
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{40,}\b"),
    re.compile(r"\bglpat-[A-Za-z0-9_-]{20,}\b"),                        # GitLab
    re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}\b"),                    # Slack
    re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b"),                           # Google
    re.compile(r"\bsk_live_[0-9A-Za-z]{20,}\b"),                        # Stripe
    re.compile(r"\bsk-(?:ant-|proj-)?[A-Za-z0-9_-]{20,}\b"),            # LLM API
    re.compile(r"\b\d{8,10}:AA[A-Za-z0-9_-]{33}\b"),                   # Telegram bot
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY(?: BLOCK)?-----[\s\S]*?(?:-----END [A-Z ]*PRIVATE KEY(?: BLOCK)?-----|$)"),
    re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b"),
]


def bilinen_sirlari_maskele(metin) -> str:
    """Kanıt/açıklamadaki tanınmış belirteç biçimlerini `maskele` ile değiştirir (özel anahtar gövdesi dahil)."""
    metin = str(metin or "")
    for desen in _BILINEN_SIRLAR:
        metin = desen.sub(lambda m: maskele(m.group(0)), metin)
    return metin


def _maskeli(deger) -> str:
    """Temizlenmiş ve maskelenmiş metin.

    Maske iki kez uygulanır: kaçış dizisini silmek sırrı önündeki harfe yapıştırıp tanınmaz yapabilir (ilk tarama),
    araya karakter sokulmuş sır ise ancak temizlikten sonra tanınır (ikinci tarama).
    """
    ayrik = temiz.KACIS.sub("\x00", str(deger or ""))
    return bilinen_sirlari_maskele(temiz.metin(bilinen_sirlari_maskele(ayrik), TEMIZ_AZAMI))


def kisalt(metin, azami: int = 200) -> str:
    metin = re.sub(r"\s+", " ", str(metin or "")).strip()
    return metin if len(metin) <= azami else metin[: azami - 1] + "…"


def parmak_izi(arac: str, kural: str, konum: str, hedef: str) -> str:
    return hashlib.sha256(f"{arac}|{kural}|{konum}|{hedef}".encode("utf-8")).hexdigest()


def yeni(arac: str, tur: str, ciddiyet: str, baslik: str, konum: str, hedef: str, kural: str = "",
         aciklama: str = "", kanit: str = "", oneri: str = "", kaynak=None, ham: str = "",
         poe: int | None = None, dogrulama: str | None = None, karsi_kanit: str = "",
         guven_gerekcesi: str = "") -> dict:
    if tur not in TURLER:
        tur = "yapilandirma"
    if ciddiyet not in CIDDIYETLER:
        ciddiyet = "orta"
    # Parmak izi ham girdiden hesaplanır: temizlik kuralları değişse de geçmiş bulgu durumları eşleşir.
    pi = parmak_izi(arac, kural or baslik, konum, hedef)
    b = {"id": "G-" + pi[:8], "parmak_izi": pi, "arac": arac, "tur": tur, "ciddiyet": ciddiyet,
         "baslik": kisalt(temiz.metin(baslik), 160), "aciklama": kisalt(_maskeli(aciklama), 600),
         "konum": temiz.metin(konum), "kanit": kisalt(_maskeli(kanit)),
         "oneri": kisalt(temiz.metin(oneri), 400),
         "kaynak": [k for k in (kaynak or []) if k], "durum": "acik", "kural": kural or "", "hedef": hedef}
    if ham:
        b["ham"] = ham
    if poe is not None:
        if isinstance(poe, bool) or poe not in POE_SEVIYELERI:
            raise ValueError(f"kanıt gücü (poe) 0-4 arası tam sayı olmalı: {poe!r}")
        b["poe"] = int(poe)
    if dogrulama is not None:
        if dogrulama not in DOGRULAMA:
            raise ValueError(f"bilinmeyen doğrulama durumu: {dogrulama!r} ({'|'.join(DOGRULAMA)})")
        b["dogrulama"] = dogrulama
    if karsi_kanit:
        b["karsi_kanit"] = kisalt(_maskeli(karsi_kanit), 400)
    if guven_gerekcesi:
        b["guven_gerekcesi"] = kisalt(temiz.metin(guven_gerekcesi), 400)
    return b


CWE_DESENI = re.compile(r"CWE-(\d+)", re.I)


def cwe_listesi(b: dict) -> set[str]:
    return {f"CWE-{m}" for k in b.get("kaynak", []) for m in CWE_DESENI.findall(str(k))}


def _satirli_konum(konum: str) -> bool:
    return bool(re.search(r":\d+$", konum or ""))


def tekillestir(bulgular: list[dict]) -> list[dict]:
    """Aynı parmak izi tek bulgudur; ayrıca aynı dosya:satır + aynı CWE araçlar arası birleştirilir.

    Birleşen bulgu en yüksek ciddiyeti alır; öteki araçlar `araclar` alanına eklenir.
    """
    sonuc: list[dict] = []
    izler: dict[str, dict] = {}
    capraz: dict[tuple, dict] = {}
    for b in bulgular:
        if b["parmak_izi"] in izler:
            continue
        hedef_b = None
        anahtarlar = []
        if _satirli_konum(b["konum"]):
            anahtarlar = [(b["konum"], cwe) for cwe in sorted(cwe_listesi(b))]
            for a in anahtarlar:
                if a in capraz:
                    hedef_b = capraz[a]
                    break
        if hedef_b is not None:
            araclar = hedef_b.setdefault("araclar", [hedef_b["arac"]])
            if b["arac"] not in araclar:
                araclar.append(b["arac"])
            if ciddiyet_sira(b["ciddiyet"]) > ciddiyet_sira(hedef_b["ciddiyet"]):
                hedef_b["ciddiyet"] = b["ciddiyet"]
            for k in b["kaynak"]:
                if k not in hedef_b["kaynak"]:
                    hedef_b["kaynak"].append(k)
            izler[b["parmak_izi"]] = hedef_b
            hedef_b.setdefault("ek_parmak_izleri", []).append(b["parmak_izi"])
            continue
        izler[b["parmak_izi"]] = b
        for a in anahtarlar:
            capraz.setdefault(a, b)
        sonuc.append(b)
    sonuc.sort(key=lambda x: (-ciddiyet_sira(x["ciddiyet"]), x["konum"]))
    return sonuc


def tum_parmak_izleri(b: dict) -> list[str]:
    return [b["parmak_izi"], *b.get("ek_parmak_izleri", [])]
