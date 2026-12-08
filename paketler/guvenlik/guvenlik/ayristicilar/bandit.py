"""bandit JSON çıktısı (-f json)."""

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
        dosya = goreli(r.get("filename", ""), kok)
        satir = r.get("line_number") or 0
        cwe = cwe_bicimle((r.get("issue_cwe") or {}).get("id"))
        test = f"{r.get('test_id', '')} {r.get('test_name', '')}".strip()
        sonuc.append(bulgu.yeni(
            "bandit", "sast", bulgu.ciddiyet_esle("bandit", r.get("issue_severity")),
            r.get("issue_text") or test, f"{dosya}:{satir}", hedef, kural=r.get("test_id", ""),
            aciklama=f"{test}; güven: {r.get('issue_confidence', '?')}", kanit=r.get("code", ""),
            oneri="Bandit belgesindeki güvenli kullanım örneğini uygulayın.",
            kaynak=[cwe, r.get("more_info")], ham=ham))
    return sonuc
