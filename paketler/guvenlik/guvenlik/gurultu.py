"""Hedef gürültü profili, token-bucket hız sınırı, geri çekilme ve adım bütçesi.

Saf stdlib'dir; ağ isteği atmaz. Profil araç bayraklarını, hız sınırını, 429/503
geri çekilmesini ve süre/çıktı bütçesini tek yerde toplar.
"""

import math
import os
import random
import time

PROFILLER = {
    "sessiz": {"rps": 2.0, "burst": 4, "eszamanli": 1, "jitter": 0.5,
               "onbellek_sn": 60, "geri_cekilme_sn": 30.0, "retry": 3},
    "dengeli": {"rps": 5.0, "burst": 10, "eszamanli": 2, "jitter": 0.2,
                "onbellek_sn": 30, "geri_cekilme_sn": 10.0, "retry": 3},
    "agresif": {"rps": 20.0, "burst": 40, "eszamanli": 4, "jitter": 0.1,
                "onbellek_sn": 10, "geri_cekilme_sn": 5.0, "retry": 2},
}
VARSAYILAN = "dengeli"


def profil_al(ad: str | None = None) -> dict:
    """Ad ya da ortam değişkeninden profil kopyası döner."""
    if ad is None:
        ortam = os.environ.get("GUVENLIK_GURULTU")
        ad = ortam.strip() if ortam and ortam.strip() else VARSAYILAN
    if not isinstance(ad, str):
        raise ValueError(f"bilinmeyen gürültü profili: {ad!r} (sessiz|dengeli|agresif)")
    ad = ad.strip().lower()
    if ad not in PROFILLER:
        raise ValueError(f"bilinmeyen gürültü profili: {ad} (sessiz|dengeli|agresif)")
    profil = dict(PROFILLER[ad])
    profil["ad"] = ad
    return profil


def _profil_coz(profil) -> dict:
    if profil is None:
        return profil_al(None)
    if isinstance(profil, str):
        return profil_al(profil)
    if isinstance(profil, dict):
        temel_ad = profil.get("ad") if profil.get("ad") in PROFILLER else VARSAYILAN
        cozum = dict(PROFILLER[temel_ad])
        cozum.update(profil)
        if not isinstance(cozum.get("ad"), str):
            cozum["ad"] = "ozel"
        return dict(cozum)
    raise ValueError("profil ad ya da sözlük olmalı")


def _profil_adi(profil: dict) -> str:
    ad = profil.get("ad")
    if ad in PROFILLER:
        return ad
    try:
        rps = float(profil.get("rps", 0))
    except (TypeError, ValueError):
        return VARSAYILAN
    if rps <= PROFILLER["sessiz"]["rps"]:
        return "sessiz"
    if rps >= PROFILLER["agresif"]["rps"]:
        return "agresif"
    return VARSAYILAN


def arac_bayraklari(arac: str, profil="dengeli") -> list[str]:
    """Aracın hız/gürültü bayraklarını seçili profile göre üretir; bilinmeyen araç boş liste."""
    ad = str(arac or "").strip().lower()
    p = _profil_coz(profil)
    rps = float(p["rps"])
    if rps <= 0:
        raise ValueError("rps pozitif olmalı")
    eszamanli = max(1, int(p["eszamanli"]))
    rps_int = max(1, int(rps))

    if ad == "nmap":
        secim = _profil_adi(p)
        if secim == "sessiz":
            return ["-T2", "--max-rate", "2", "--max-retries", "2"]
        if secim == "agresif":
            return ["-T4", "--max-rate", "20"]
        return ["-T3", "--max-rate", "5", "--max-retries", "2"]
    if ad == "sqlmap":
        return ["--delay", str(round(1 / rps, 2)), "--threads", "1"]
    if ad == "gobuster":
        return ["--threads", str(eszamanli), "--delay", f"{int(1000 / rps)}ms"]
    if ad == "ffuf":
        return ["-rate", str(rps_int), "-t", str(eszamanli)]
    if ad == "nuclei":
        return ["-rl", str(rps_int), "-c", str(eszamanli)]
    if ad == "httpx":
        return ["-rl", str(rps_int), "-t", str(eszamanli)]
    if ad == "katana":
        return ["-rl", str(rps_int), "-c", str(eszamanli)]
    if ad == "nikto":
        return ["-Pause", str(max(1, int(round(1 / rps))))]
    if ad == "dalfox":
        return ["--rate-limit", str(rps_int), "--workers", str(eszamanli)]
    return []


class HizSiniri:
    """Global ve anahtar (host) başına token-bucket hız sınırı."""

    def __init__(self, profil="dengeli", saat=time.monotonic, uyu=time.sleep, jitter=True):
        self.profil = _profil_coz(profil)
        self.rps = float(self.profil["rps"])
        self.burst = float(self.profil["burst"])
        self.jitter = float(self.profil.get("jitter", 0.0)) if jitter else 0.0
        self.saat = saat
        self.uyu = uyu
        self._kovalar: dict[str, list[float]] = {}

    def _kova(self, ad: str, simdi: float) -> float:
        if ad not in self._kovalar:
            self._kovalar[ad] = [self.burst, simdi]
        tokens, son = self._kovalar[ad]
        if simdi > son:
            tokens = min(self.burst, tokens + (simdi - son) * self.rps)
        self._kovalar[ad] = [tokens, simdi]
        return tokens

    def _tuket(self, ad: str, simdi: float) -> None:
        tokens = self._kova(ad, simdi)
        tokens = tokens - 1.0
        if tokens < 1e-9:
            tokens = 0.0
        self._kovalar[ad] = [tokens, simdi]

    def _bekleme(self, tokens: float) -> float:
        if tokens >= 1.0 - 1e-12:
            return 0.0
        return max(0.0, (1.0 - tokens) / self.rps)

    def bekle(self, anahtar: str = "genel") -> float:
        """İstek hakkı için gerekirse uyur; beklenen saniyeyi döner."""
        anahtar = str(anahtar or "genel")
        adlar = ("genel",) if anahtar == "genel" else ("genel", anahtar)
        simdi = self.saat()
        for ad in adlar:
            self._kova(ad, simdi)
        bekleme = max(self._bekleme(self._kova(ad, simdi)) for ad in adlar)
        if bekleme <= 0.0:
            for ad in adlar:
                self._tuket(ad, simdi)
            return 0.0
        ek = random.uniform(0.0, self.jitter) if self.jitter > 0 else 0.0
        toplam = bekleme + ek
        self.uyu(toplam)
        yeni = self.saat()
        if yeni < simdi + toplam:
            # Sahte saat ilerletmeyen bir uyu verilmişse yine de hakkı tüketme.
            yeni = max(yeni, simdi + toplam)
        for ad in adlar:
            self._tuket(ad, yeni)
        return toplam


def geri_cekil(durum: int, profil="dengeli", deneme: int = 1) -> float:
    """429/503 yanıtında üstel geri çekilme süresini saniye olarak döner."""
    if isinstance(deneme, bool) or not isinstance(deneme, int) or deneme < 1:
        raise ValueError("deneme 1 tabanlı pozitif tam sayı olmalı")
    if durum not in (429, 503):
        return 0.0
    p = _profil_coz(profil)
    taban = float(p["geri_cekilme_sn"])
    return min(taban * (2 ** (deneme - 1)), 300.0)


class Butce:
    """Süre ve isteğe bağlı çıktı baytı bütçesi."""

    def __init__(self, azami_sn: float, azami_cikti_bayt: int | None = None,
                 saat=time.monotonic):
        if isinstance(azami_sn, bool) or not isinstance(azami_sn, (int, float)):
            raise ValueError("azami_sn sayı olmalı")
        if not math.isfinite(float(azami_sn)) or azami_sn < 0:
            raise ValueError("azami_sn negatif olamaz")
        if azami_cikti_bayt is not None:
            if (isinstance(azami_cikti_bayt, bool)
                    or not isinstance(azami_cikti_bayt, int)
                    or azami_cikti_bayt < 0):
                raise ValueError("azami_cikti_bayt negatif olmayan tam sayı olmalı")
        self.azami_sn = float(azami_sn)
        self.azami_cikti_bayt = azami_cikti_bayt
        self.saat = saat
        self.yazilan_bayt = 0
        self._baslangic: float | None = None

    def basla(self) -> float:
        self._baslangic = self.saat()
        return self._baslangic

    def gecen(self) -> float:
        if self._baslangic is None:
            return 0.0
        return max(0.0, self.saat() - self._baslangic)

    def tukendi(self) -> bool:
        if self._baslangic is None:
            return False
        if self.gecen() >= self.azami_sn:
            return True
        return (self.azami_cikti_bayt is not None
                and self.yazilan_bayt >= self.azami_cikti_bayt)

    def kalan(self) -> float:
        kalan = self.azami_sn - self.gecen()
        return max(0.0, kalan)

    def harcama_yaz(self, bayt: int) -> None:
        if isinstance(bayt, bool) or not isinstance(bayt, int) or bayt < 0:
            raise ValueError("bayt negatif olmayan tam sayı olmalı")
        self.yazilan_bayt += bayt

    def ozet(self) -> dict:
        gecen = self.gecen()
        kalan = max(0.0, self.azami_sn - gecen)
        return {
            "azami_sn": self.azami_sn,
            "gecen_sn": gecen,
            "kalan_sn": kalan,
            "azami_cikti_bayt": self.azami_cikti_bayt,
            "yazilan_bayt": self.yazilan_bayt,
            "tukendi": self.tukendi(),
        }
