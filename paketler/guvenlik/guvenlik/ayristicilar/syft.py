"""syft SBOM (syft-json ya da cyclonedx-json). Bulgu üretmez; özet verir."""

from ._ortak import json_coz, liste


def ozet(metin):
    veri = json_coz(metin)
    if not isinstance(veri, dict):
        return {"paket": 0, "ekosistemler": {}}
    paketler = liste(veri.get("artifacts")) or liste(veri.get("components"))
    eko = {}
    for p in paketler:
        if isinstance(p, dict):
            t = p.get("type") or "?"
            eko[t] = eko.get(t, 0) + 1
    return {"paket": len(paketler), "ekosistemler": eko}


def ayristir(metin, hedef, kok=None, ham=""):
    return []
