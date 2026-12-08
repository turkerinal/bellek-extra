"""Dış araç çıktısı → ortak bulgu ayrıştırıcıları.

Her ayrıştırıcı `ayristir(metin, hedef, kok=None, ham="") -> list[dict]` imzasındadır ve bozuk girdide
boş liste döner (istisna atmaz). `kok` verilirse dosya yolları ona göre göreli yazılır.
nmap XML'i bulgu değil cihaz/port envanteri verir (`nmap.envanter`); bulgulara `ag.py` çevirir.
syft SBOM'u bulgu üretmez; `syft.ozet` paket sayısını verir.
"""

from . import (bandit, gitleaks, gobuster, lynis, nikto, nmap, nuclei, osv, semgrep, sqlmap, syft, testssl,
               trivy, zaproxy)

AYRISTIRICILAR = {
    "gitleaks": gitleaks.ayristir,
    "osv-scanner": osv.ayristir,
    "trivy": trivy.ayristir,
    "bandit": bandit.ayristir,
    "semgrep": semgrep.ayristir,
    "syft": syft.ayristir,
    "nikto": nikto.ayristir,
    "nuclei": nuclei.ayristir,
    "testssl": testssl.ayristir,
    "zaproxy": zaproxy.ayristir,
    "sqlmap": sqlmap.ayristir,
    "gobuster": gobuster.ayristir,
    "lynis": lynis.ayristir,
}


def ayristir(arac, metin, hedef, kok=None, ham=""):
    """Güvenli giriş noktası: ayrıştırıcı hata verirse boş liste."""
    try:
        return AYRISTIRICILAR[arac](metin, hedef, kok=kok, ham=ham)
    except Exception:  # bozuk/beklenmedik çıktı taramayı düşürmemeli
        return []
