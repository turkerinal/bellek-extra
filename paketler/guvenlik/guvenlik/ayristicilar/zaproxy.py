"""OWASP ZAP baseline / quick scan geleneksel JSON raporu (-J / -quickout .json)."""

from .. import bulgu
from ._ortak import cwe_bicimle, html_temizle, json_coz, liste


def ayristir(metin, hedef, kok=None, ham=""):
    veri = json_coz(metin)
    if not isinstance(veri, dict):
        return []
    sonuc = []
    for site in liste(veri.get("site")):
        if not isinstance(site, dict):
            continue
        for a in liste(site.get("alerts")):
            if not isinstance(a, dict):
                continue
            ornek = next((i for i in liste(a.get("instances")) if isinstance(i, dict)), {})
            uri = ornek.get("uri") or site.get("@name") or hedef
            kural = str(a.get("alertRef") or a.get("pluginid") or "zap")
            kanit = " ".join(x for x in (ornek.get("method", ""), ornek.get("param", ""),
                                         ornek.get("evidence", "")) if x)
            sayi = a.get("count") or len(liste(a.get("instances")))
            sonuc.append(bulgu.yeni(
                "zaproxy", "web", bulgu.ciddiyet_esle("zaproxy", a.get("riskcode"), "bilgi"),
                a.get("alert") or a.get("name") or kural, str(uri), hedef, kural=kural,
                aciklama=html_temizle(a.get("desc")) + (f" ({sayi} örnek)" if sayi else ""), kanit=kanit,
                oneri=html_temizle(a.get("solution")),
                kaynak=[cwe_bicimle(a.get("cweid")) if str(a.get("cweid", "")) not in ("", "-1", "0") else "",
                        *html_temizle(a.get("reference")).split()[:2]], ham=ham))
    return sonuc
