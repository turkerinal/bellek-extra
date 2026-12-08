"""lynis rapor dosyası (--report-file; warning[]= ve suggestion[]= satırları)."""

from .. import bulgu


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
