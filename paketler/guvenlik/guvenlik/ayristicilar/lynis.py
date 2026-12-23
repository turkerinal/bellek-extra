"""lynis rapor dosyası (--report-file; warning[]= ve suggestion[]= satırları)."""

import re

from .. import bulgu


def test_kimligi(b: dict) -> str:
    return str(b.get("kural") or "").split("|")[0]


def calisan_testler(rapor: str | None) -> set[str]:
    """Rapordaki `tests_executed=A|B|`; koşu yarım kaldıysa boş küme."""
    m = re.findall(r"^tests_executed=(.*)$", rapor or "", re.M)
    return set(filter(None, m[-1].strip().split("|"))) if m else set()


# Günlük satırları lynis'te sabittir, dile göre çevrilmez.
def atlanan_testler(gunluk: str | None) -> set[str]:
    """Yüklenen bütün profillerdeki `skip-test` toplamı (kullanıcınınkiler dahil)."""
    m = re.findall(r"\bSkip tests: (.*)$", gunluk or "", re.M)
    return set(m[-1].split()) if m else set()


def surum_sorgusu_kapali(gunluk: str | None) -> bool:
    return "(skip_upgrade_test)" in (gunluk or "")


def ayristir(metin, hedef, kok=None, ham=""):
    sonuc = []
    for satir in str(metin or "").splitlines():
        satir = satir.strip()
        for anahtar in ("warning", "suggestion"):
            onek = anahtar + "[]="
            if not satir.startswith(onek):
                continue
            parca = satir[len(onek):].split("|")
            test = parca[0] if parca else "LYNIS"
            metin_ = parca[1] if len(parca) > 1 else ""
            ayrinti = parca[2] if len(parca) > 2 and parca[2] not in ("-", "") else ""
            cozum = parca[3] if len(parca) > 3 and parca[3] not in ("-", "") else ""
            sonuc.append(bulgu.yeni(
                "lynis", "yerel", bulgu.ciddiyet_esle("lynis", anahtar), f"{test}: {metin_}", f"yerel:{test}",
                hedef, kural=f"{test}|{metin_}", aciklama=metin_, kanit=ayrinti,
                oneri=cozum or f"Ayrıntı: https://cisofy.com/lynis/controls/{test}/",
                kaynak=[f"https://cisofy.com/lynis/controls/{test}/"], ham=ham))
    return sonuc
