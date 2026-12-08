"""osv-scanner JSON çıktısı (--format json)."""

from .. import bulgu
from ._ortak import cwe_bicimle, goreli, json_coz, liste


def _duzeltilen(vuln, paket_adi):
    surumler = []
    for aff in liste(vuln.get("affected")):
        if not isinstance(aff, dict):
            continue
        ad = (aff.get("package") or {}).get("name")
        if ad and paket_adi and ad.lower() != paket_adi.lower():
            continue
        for r in liste(aff.get("ranges")):
            for olay in liste((r or {}).get("events")):
                if isinstance(olay, dict) and olay.get("fixed"):
                    surumler.append(str(olay["fixed"]))
    return surumler


def _ciddiyet(vuln, grup):
    if grup and grup.get("max_severity"):
        c = bulgu.cvss_ciddiyet(grup["max_severity"])
        if c:
            return c
    db = (vuln.get("database_specific") or {}).get("severity")
    if db:
        return bulgu.ciddiyet_esle("osv-scanner", db)
    return "orta"


def ayristir(metin, hedef, kok=None, ham=""):
    veri = json_coz(metin)
    if not isinstance(veri, dict):
        return []
    sonuc = []
    for r in liste(veri.get("results")):
        kaynak_yol = goreli(((r or {}).get("source") or {}).get("path", ""), kok)
        for p in liste((r or {}).get("packages")):
            paket = (p or {}).get("package") or {}
            ad, surum = paket.get("name", "?"), paket.get("version", "?")
            vulns = {v.get("id"): v for v in liste(p.get("vulnerabilities")) if isinstance(v, dict)}
            gruplar = [g for g in liste(p.get("groups")) if isinstance(g, dict)] or [
                {"ids": [i]} for i in vulns]
            for g in gruplar:
                idler = [i for i in liste(g.get("ids")) if i]
                if not idler:
                    continue
                v = next((vulns[i] for i in idler if i in vulns), {})
                takma = sorted(set(idler) | set(liste(v.get("aliases"))))
                cve = [a for a in takma if str(a).startswith("CVE-")]
                birincil = cve[0] if cve else idler[0]
                cwe = [cwe_bicimle(c) for c in liste((v.get("database_specific") or {}).get("cwe_ids"))]
                duz = _duzeltilen(v, ad)
                sonuc.append(bulgu.yeni(
                    "osv-scanner", "bagimlilik", _ciddiyet(v, g), f"{ad} {surum}: {birincil}",
                    kaynak_yol or "bağımlılık", hedef, kural=f"{birincil}|{ad}",
                    aciklama=v.get("summary") or v.get("details") or "",
                    kanit=f"{paket.get('ecosystem', '')} {ad}=={surum}",
                    oneri=(f"{ad} paketini {', '.join(sorted(set(duz)))} ya da üstüne yükseltin." if duz
                           else f"{ad} için düzeltilmiş sürüm yok; kullanımı gözden geçirin ya da alternatif seçin."),
                    kaynak=[*cve, *[i for i in takma if i not in cve][:3], *cwe,
                            f"https://osv.dev/vulnerability/{idler[0]}"], ham=ham))
    return sonuc
