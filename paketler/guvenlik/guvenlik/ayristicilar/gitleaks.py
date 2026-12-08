"""gitleaks JSON raporu (--report-format json)."""

from .. import bulgu
from ._ortak import goreli, json_coz


def ayristir(metin, hedef, kok=None, ham=""):
    veri = json_coz(metin)
    if not isinstance(veri, list):
        return []
    sonuc = []
    for k in veri:
        if not isinstance(k, dict):
            continue
        dosya = goreli(k.get("File", ""), kok)
        satir = k.get("StartLine") or 0
        sir = str(k.get("Secret") or "")
        kural = str(k.get("RuleID") or "gitleaks")
        konum = f"{dosya}:{satir}" if satir else dosya
        commit = str(k.get("Commit") or "")
        aciklama = str(k.get("Description") or "Gizli anahtar sızıntısı")
        if commit:
            aciklama += f" (commit {commit[:10]})"
        sonuc.append(bulgu.yeni(
            "gitleaks", "sir", bulgu.ciddiyet_esle("gitleaks", ""), f"Sır sızıntısı: {kural}", konum, hedef,
            kural=kural, aciklama=aciklama, kanit=bulgu.sir_gizle(k.get("Match") or sir, sir) or bulgu.maskele(sir),
            oneri="Sırrı hemen iptal edip yenisini üretin (döndürün); koddan çıkarıp ortam değişkeni/sır kasasına "
                  "taşıyın; git geçmişinden temizlemek yetmez.",
            kaynak=["CWE-798"], ham=ham))
    return sonuc
