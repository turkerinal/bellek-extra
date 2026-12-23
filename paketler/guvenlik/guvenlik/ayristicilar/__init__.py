"""Dış araç çıktısı → ortak bulgu ayrıştırıcıları.

Her ayrıştırıcı `ayristir(metin, hedef, kok=None, ham="") -> list[dict]` imzasındadır ve bozuk girdide
boş liste döner (istisna atmaz). `kok` verilirse dosya yolları ona göre göreli yazılır.
nmap XML'i bulgu değil cihaz/port envanteri verir (`nmap.envanter`); bulgulara `ag.py` çevirir.
syft SBOM'u bulgu üretmez; `syft.ozet` paket sayısını verir.
"""

import re

from . import (_ortak, bandit, gitleaks, gobuster, httpx, lynis, nikto, nmap, nuclei, osv, semgrep, sqlmap, syft,
               testssl, trivy, zaproxy)

AYRISTIRICILAR = {
    "gitleaks": gitleaks.ayristir,
    "osv-scanner": osv.ayristir,
    "trivy": trivy.ayristir,
    "bandit": bandit.ayristir,
    "semgrep": semgrep.ayristir,
    "syft": syft.ayristir,
    "nikto": nikto.ayristir,
    "nuclei": nuclei.ayristir,
    "httpx": httpx.ayristir,
    "testssl": testssl.ayristir,
    "zaproxy": zaproxy.ayristir,
    "sqlmap": sqlmap.ayristir,
    "gobuster": gobuster.ayristir,
    "lynis": lynis.ayristir,
}


# Bulgu olmasa da JSON rapor yazan araçlar: boş ya da bozuk çıktı "temiz" değildir.
JSON_ARACLARI = ("gitleaks", "osv-scanner", "trivy", "bandit", "semgrep", "syft", "nikto", "testssl", "zaproxy")


def coz(arac, metin, hedef, kok=None, ham=""):
    """(bulgular, bozuk mu). Bozuk çıktı "bulgu yok" diye okunmasın diye ayrı bildirilir."""
    if arac in JSON_ARACLARI and _ortak.json_coz(metin) is None:
        return [], True
    if arac == "sqlmap" and not re.search(r"injectable|injection point|is vulnerable", str(metin or "")):
        return [], True  # sonuca varmadan bitti (ör. bağlanamadı)
    try:
        sonuc = AYRISTIRICILAR[arac](metin, hedef, kok=kok, ham=ham)
        return sonuc, arac == "httpx" and not sonuc  # yanıt alan httpx her zaman bir satır yazar
    except Exception:  # bozuk/beklenmedik çıktı taramayı düşürmemeli
        return [], True


def ayristir(arac, metin, hedef, kok=None, ham=""):
    """Güvenli giriş noktası: ayrıştırıcı hata verirse boş liste."""
    return coz(arac, metin, hedef, kok, ham)[0]
