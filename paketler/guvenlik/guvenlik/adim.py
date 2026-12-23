"""Dış araç adımı: araç yoksa atla, varsa çalıştır, ham çıktıyı sakla, ayrıştır."""

import os
from pathlib import Path

from . import araclar, ayar, ayristicilar


# Bulgu bulunca 1 dönenler; ötekilerde 1 hatadır.
BULGUDA_BIR = ("osv-scanner", "bandit", "nikto", "testssl")


def sinirli(kalan: float | None) -> int:
    """Araç süresi: yetkinin kalan süresini aşamaz."""
    return zaman_asimi() if kalan is None else max(1, min(zaman_asimi(), int(kalan)))


def zaman_asimi() -> int:
    try:
        return int(ayar.ayar_oku().get("zaman_asimi_sn", 900))
    except (TypeError, ValueError):
        return 900


def arac(kosu, ad: str, argv_kur, cikti: Path, hedef: str, stdout_dosyaya: bool = False, kok=None,
         ayristirici: str | None = None, basarili_kodlar=None, sure_siniri: int | None = None,
         ek_ortam: dict[str, str] | None = None) -> list[dict]:
    """`argv_kur(yol) -> list[str]`; `cikti` aracın yazdığı (ya da stdout'un kaydedildiği) dosya."""
    yol = araclar.bul(ad)
    if not yol:
        kosu.atla(ad, f"{ad} yok")
        return []
    if basarili_kodlar is None:
        basarili_kodlar = (0, 1) if ad in BULGUDA_BIR else (0,)
    argv = argv_kur(yol)
    try:
        r = araclar.calistir(argv, cikti=cikti if stdout_dosyaya else None,
                             zaman_asimi=sure_siniri or zaman_asimi(), ek_ortam=ek_ortam)
    except araclar.AracHata as e:
        kosu.hata(ad, str(e))
        return []
    if r["stderr"].strip():
        ayar.metin_yaz(kosu.ham_yol(f"{ad}.stderr.txt"), r["stderr"][-20000:])
    if r["zaman_asimi"]:
        kosu.hata(ad, "zaman aşımı")
    if cikti.is_file():
        try:  # araç kendi umask'iyle yazmış olabilir; ham dosyalar sır içerebilir
            os.chmod(cikti, 0o600)
        except OSError:
            pass
    metin = ""
    if cikti.is_file():
        metin = cikti.read_text(encoding="utf-8", errors="replace")
    elif r["stdout"]:
        metin = r["stdout"]
    if ad == "osv-scanner" and r["kod"] == 128:  # taranacak bağımlılık dosyası yok
        kosu.tamam(ad, r["sure"], 0, "bağımlılık dosyası yok")
        return []
    if not metin.strip() and r["kod"] not in basarili_kodlar:
        son = (r["stderr"].strip().splitlines() or ["?"])[-1]
        kosu.hata(ad, f"çıkış kodu {r['kod']}: {son}")
        return []
    if r["kod"] not in basarili_kodlar:
        # Kısmi çıktı olsa da araç hata kodu verdiyse sonuç "temiz" sayılmaz.
        son = (r["stderr"].strip().splitlines() or ["?"])[-1]
        kosu.hata(ad, f"çıkış kodu {r['kod']}: {son}")
        return []
    bulgular, bozuk = ayristicilar.coz(ayristirici or ad, metin, hedef, kok=kok, ham=kosu.goreli(cikti))
    if (bozuk or (ad == "lynis" and not metin.strip())) and not r["zaman_asimi"]:
        kosu.hata(ad, "çıktısı boş ya da okunamadı")
        return bulgular
    if not r["zaman_asimi"]:
        kosu.tamam(ad, r["sure"], len(bulgular))
    return bulgular
