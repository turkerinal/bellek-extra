"""nuclei JSONL çıktısı (-jsonl)."""

from .. import bulgu
from ._ortak import cwe_bicimle, jsonl_coz, liste


def ayristir(metin, hedef, kok=None, ham=""):
    sonuc = []
    for k in jsonl_coz(metin):
        info = k.get("info") or {}
        tid = k.get("template-id") or k.get("templateID")
        if not tid and not info:
            continue  # nuclei dışı bir JSON satırı (ör. hata nesnesi) bulgu değildir
        tid = tid or "nuclei"
        sinif = info.get("classification") or {}
        yer = k.get("matched-at") or k.get("matched") or k.get("host") or hedef
        ciddiyet = bulgu.ciddiyet_esle("nuclei", info.get("severity"), "bilgi")
        cikarilan = ", ".join(str(x) for x in liste(k.get("extracted-results"))[:3])
        sonuc.append(bulgu.yeni(
            "nuclei", "web", ciddiyet, info.get("name") or tid, str(yer), hedef,
            kural=f"{tid}|{k.get('matcher-name', '')}", aciklama=info.get("description", ""),
            kanit=cikarilan or k.get("matcher-name", "") or k.get("curl-command", "")[:120],
            oneri=info.get("remediation", ""),
            kaynak=[*liste(sinif.get("cve-id")), *[cwe_bicimle(c) for c in liste(sinif.get("cwe-id"))],
                    *liste(info.get("reference"))[:2]], ham=ham))
    return sonuc
