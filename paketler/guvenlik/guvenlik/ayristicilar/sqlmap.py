"""sqlmap metin çıktısı (--batch stdout). Enjeksiyon noktası blokları ayrıştırılır."""

import re

from .. import bulgu

PARAM = re.compile(r"^Parameter:\s*(?P<ad>.+?)\s*\((?P<yer>[^)]+)\)\s*$")
ALAN = re.compile(r"^\s+(Type|Title|Payload):\s*(.*)$")


def ayristir(metin, hedef, kok=None, ham=""):
    sonuc = []
    simdiki = None
    noktalar = []
    for satir in str(metin or "").splitlines():
        m = PARAM.match(satir.strip()) if satir.startswith("Parameter:") else None
        if m:
            simdiki = {"ad": m.group("ad"), "yer": m.group("yer"), "turler": [], "yuk": ""}
            noktalar.append(simdiki)
            continue
        a = ALAN.match(satir)
        if a and simdiki is not None:
            if a.group(1) == "Type":
                simdiki["turler"].append(a.group(2).strip())
            elif a.group(1) == "Payload" and not simdiki["yuk"]:
                simdiki["yuk"] = a.group(2).strip()
        elif satir.strip() == "---" and simdiki is not None and simdiki["turler"]:
            simdiki = None
    for n in noktalar:
        if not n["turler"]:
            continue
        sonuc.append(bulgu.yeni(
            "sqlmap", "web", bulgu.ciddiyet_esle("sqlmap", ""), f"SQL enjeksiyonu: {n['ad']} ({n['yer']})",
            f"{hedef} [{n['ad']}]", hedef, kural=f"sqli|{n['ad']}|{n['yer']}",
            aciklama="sqlmap enjeksiyon noktası doğruladı: " + "; ".join(n["turler"]),
            kanit=n["yuk"], oneri="Parametreli sorgu (prepared statement) kullanın; girdiyi tür doğrulamasından "
                                  "geçirin; veritabanı kullanıcısına en az yetki verin.",
            kaynak=["CWE-89", "https://owasp.org/Top10/A03_2021-Injection/"], ham=ham))
    return sonuc
