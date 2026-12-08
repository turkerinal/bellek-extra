"""gobuster dir metin çıktısı (-q / -o)."""

import re

from .. import bulgu

SATIR = re.compile(r"^(?P<yol>\S+)\s+\(Status:\s*(?P<kod>\d{3})\)(?:\s*\[Size:\s*(?P<boy>\d+)\])?")
HASSAS = re.compile(r"(^|/)(\.git|\.env|\.svn|\.htpasswd|backup|yedek|\.bak|dump|\.sql|phpmyadmin|admin|"
                    r"server-status|config|\.DS_Store|debug|actuator)", re.I)


def ayristir(metin, hedef, kok=None, ham=""):
    sonuc = []
    taban = str(hedef).rstrip("/")
    for satir in str(metin or "").splitlines():
        satir = re.sub(r"\x1b\[[0-9;]*[A-Za-z]", "", satir).strip()
        m = SATIR.match(satir)
        if not m:
            continue
        yol, kod = m.group("yol"), m.group("kod")
        if not yol.startswith("/"):
            yol = "/" + yol
        hassas = bool(HASSAS.search(yol)) and kod in ("200", "401", "403")
        ciddiyet = "orta" if hassas and kod == "200" else ("dusuk" if hassas else bulgu.ciddiyet_esle("gobuster", ""))
        sonuc.append(bulgu.yeni(
            "gobuster", "web", ciddiyet, f"Bulunan yol: {yol} ({kod})", taban + yol, hedef, kural=f"dir|{yol}",
            aciklama="Dizin keşfiyle bulunan yol." + (" Hassas olabilir." if hassas else ""), kanit=satir,
            oneri="Gerekmiyorsa kaldırın ya da kimlik doğrulama arkasına alın." if hassas else "",
            kaynak=["CWE-538"] if hassas else [], ham=ham))
    return sonuc
