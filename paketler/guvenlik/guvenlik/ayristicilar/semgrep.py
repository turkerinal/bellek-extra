"""semgrep JSON çıktısı (--json)."""

from .. import bulgu
from ._ortak import cwe_bicimle, goreli, json_coz, liste


def ayristir(metin, hedef, kok=None, ham=""):
    veri = json_coz(metin)
    if not isinstance(veri, dict):
        return []
    sonuc = []
    for r in liste(veri.get("results")):
        if not isinstance(r, dict):
            continue
        ek = r.get("extra") or {}
        meta = ek.get("metadata") or {}
        dosya = goreli(r.get("path", ""), kok)
        satir = (r.get("start") or {}).get("line") or 0
        kural = r.get("check_id", "semgrep")
        cwe = [cwe_bicimle(c) for c in liste(meta.get("cwe"))]
        kanit = ek.get("lines", "")
        if kanit == "requires login":
            kanit = ""
        sonuc.append(bulgu.yeni(
            "semgrep", "sast", bulgu.ciddiyet_esle("semgrep", ek.get("severity")),
            bulgu.kisalt(ek.get("message") or kural, 160), f"{dosya}:{satir}", hedef, kural=kural,
            aciklama=ek.get("message", ""), kanit=kanit, oneri=meta.get("fix", "") or ek.get("fix", ""),
            kaynak=[*cwe, *liste(meta.get("references"))[:2]], ham=ham))
    return sonuc
