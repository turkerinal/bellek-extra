"""trivy fs JSON çıktısı (--format json; vuln, secret, misconfig)."""

from .. import bulgu
from ._ortak import cwe_bicimle, goreli, json_coz, liste


def ayristir(metin, hedef, kok=None, ham=""):
    veri = json_coz(metin)
    if not isinstance(veri, dict):
        return []
    sonuc = []
    for r in liste(veri.get("Results")):
        if not isinstance(r, dict):
            continue
        hedef_dosya = goreli(r.get("Target", ""), kok)
        for v in liste(r.get("Vulnerabilities")):
            if not isinstance(v, dict):
                continue
            vid, ad = v.get("VulnerabilityID", "?"), v.get("PkgName", "?")
            duz = v.get("FixedVersion")
            sonuc.append(bulgu.yeni(
                "trivy", "bagimlilik", bulgu.ciddiyet_esle("trivy", v.get("Severity")),
                f"{ad} {v.get('InstalledVersion', '')}: {vid}", hedef_dosya, hedef, kural=f"{vid}|{ad}",
                aciklama=v.get("Title") or v.get("Description") or "",
                kanit=f"{ad}=={v.get('InstalledVersion', '')}",
                oneri=f"{ad} paketini {duz} ya da üstüne yükseltin." if duz else "Düzeltilmiş sürüm yok; izleyin.",
                kaynak=[vid, *[cwe_bicimle(c) for c in liste(v.get("CweIDs"))], v.get("PrimaryURL")], ham=ham))
        for s in liste(r.get("Secrets")):
            if not isinstance(s, dict):
                continue
            satir = s.get("StartLine") or 0
            kural = s.get("RuleID", "secret")
            # trivy Match alanını zaten yıldızlar; yine de kısaltırız.
            sonuc.append(bulgu.yeni(
                "trivy", "sir", bulgu.ciddiyet_esle("trivy", s.get("Severity"), "yuksek"),
                f"Sır sızıntısı: {s.get('Title') or kural}", f"{hedef_dosya}:{satir}" if satir else hedef_dosya,
                hedef, kural=kural, aciklama=s.get("Category", ""), kanit=bulgu.kisalt(s.get("Match", "")),
                oneri="Sırrı iptal edip döndürün; koddan çıkarın.", kaynak=["CWE-798"], ham=ham))
        for m in liste(r.get("Misconfigurations")):
            if not isinstance(m, dict) or str(m.get("Status", "FAIL")).upper() != "FAIL":
                continue
            satir = ((m.get("CauseMetadata") or {}).get("StartLine")) or 0
            mid = m.get("AVDID") or m.get("ID") or "misconfig"
            sonuc.append(bulgu.yeni(
                "trivy", "yapilandirma", bulgu.ciddiyet_esle("trivy", m.get("Severity")),
                f"Yapılandırma: {m.get('Title') or mid}", f"{hedef_dosya}:{satir}" if satir else hedef_dosya,
                hedef, kural=mid, aciklama=m.get("Description") or "", kanit=m.get("Message") or "",
                oneri=m.get("Resolution") or "", kaynak=[mid, m.get("PrimaryURL")], ham=ham))
    return sonuc
