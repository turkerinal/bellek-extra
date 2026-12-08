"""testssl.sh JSON çıktısı (--jsonfile düz liste ya da --jsonfile-pretty)."""

from .. import bulgu
from ._ortak import cwe_bicimle, json_coz

ATLANAN = {"OK", "INFO", "DEBUG", ""}


def _kayitlar(v):
    if isinstance(v, dict):
        if "id" in v and "severity" in v:
            yield v
        else:
            for x in v.values():
                yield from _kayitlar(x)
    elif isinstance(v, list):
        for x in v:
            yield from _kayitlar(x)


def ayristir(metin, hedef, kok=None, ham=""):
    veri = json_coz(metin)
    if veri is None:
        return []
    sonuc = []
    for k in _kayitlar(veri):
        sev = str(k.get("severity", "")).upper()
        if sev in ATLANAN or sev == "FATAL":
            continue
        kid = str(k.get("id"))
        if kid.startswith(("scanTime", "engine_problem", "scanProblem")):
            continue
        ip = str(k.get("ip", "")).split("/")[0]
        yer = f"{ip}:{k.get('port', '')}".strip(":") or hedef
        sonuc.append(bulgu.yeni(
            "testssl", "web", bulgu.ciddiyet_esle("testssl", sev), f"TLS: {kid} — {k.get('finding', '')}", yer,
            hedef, kural=kid, aciklama=str(k.get("finding", "")), kanit=str(k.get("finding", "")),
            oneri="Eski protokol/şifreleri kapatın (yalnız TLS 1.2+ ve AEAD), sertifikayı zamanında yenileyin.",
            kaynak=[*str(k.get("cve", "")).split(), cwe_bicimle(k.get("cwe")) if k.get("cwe") else ""], ham=ham))
    return sonuc
