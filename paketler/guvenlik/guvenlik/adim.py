"""Dış araç adımı: araç yoksa atla, varsa çalıştır, ham çıktıyı sakla, ayrıştır."""

import os
import re
from pathlib import Path

from . import araclar, ayar, ayristicilar


# Bulgu bulunca 1 dönenler; ötekilerde 1 hatadır.
BULGUDA_BIR = ("osv-scanner", "bandit", "nikto", "testssl")
# Aracın 0 koduyla ve geçerli çıktıyla bittiği hâlde taramayı yarıda kestiğini söyleyen satırlar.
YARIDA = {"nikto": re.compile(r'maximum execution time|Error limit \(\d+\) reached|"id"\s*:\s*"FAIL"')}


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
         ek_ortam: dict[str, str] | None = None, cwd: str | None = None, kanit=None) -> list[dict]:
    """`argv_kur(yol) -> list[str]`; `cikti` aracın yazdığı (ya da stdout'un kaydedildiği) dosya.

    `kanit() -> bool`: hedefin tarama boyunca yanıt verdiğini gösterir; kanıt yoksa bulgular kalır ama adım hata
    sayılır (kimi araç yanıtsız hedefte de 0 döner; `tamam` sayılsaydı eski bulgular düzelmiş görünürdü).
    """
    if not araclar.bul(ad):
        kosu.atla(ad, yok_nedeni(ad))
        return []
    try:
        bulgular = _arac(kosu, ad, argv_kur, cikti, hedef, stdout_dosyaya, kok, ayristirici, basarili_kodlar,
                         sure_siniri, ek_ortam, cwd)
        if kanit and kosu.adimlar[-1]["durum"] == "tamam" and not kanit():
            kosu.adimlar.pop()
            kosu.hata(ad, "hedefin tarama boyunca yanıt verdiği doğrulanamadı; bulgu çıkmaması temiz demek değil")
        return bulgular
    except OSError as e:  # disk dolmuş ya da klasör yazılamaz olabilir; öteki adımların sonucu kaybolmasın
        kosu.hata(ad, f"sonuç dosyası yazılamadı ({e.strerror})")
        return []


def yok_nedeni(ad: str) -> str:
    resmi = ad not in araclar.ARACLAR or araclar.ARACLAR[ad][1]
    return f"{ad} yok" + ("" if resmi else " (resmi depoda da yok)")


def _arac(kosu, ad, argv_kur, cikti, hedef, stdout_dosyaya, kok, ayristirici, basarili_kodlar, sure_siniri,
          ek_ortam, cwd) -> list[dict]:
    if basarili_kodlar is None:
        basarili_kodlar = (0, 1) if ad in BULGUDA_BIR else (0,)
    try:
        r = araclar.calistir(argv_kur(araclar.bul(ad)), cikti=cikti if stdout_dosyaya else None,
                             zaman_asimi=sure_siniri or zaman_asimi(), ek_ortam=ek_ortam, cwd=cwd)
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
        try:
            metin = cikti.read_text(encoding="utf-8", errors="replace")
        except OSError as e:
            kosu.hata(ad, f"çıktısı okunamadı ({e.strerror})")
            return []
    elif r["stdout"]:
        metin = r["stdout"]
    if ad == "osv-scanner" and r["kod"] == 128:  # taranacak bağımlılık dosyası yok
        kosu.tamam(ad, r["sure"], 0, "bağımlılık dosyası yok")
        return []
    if ad == "nuclei" and "no templates" in r["stderr"].lower():  # çıkış kodu ne olursa olsun hiçbir denetim koşmadı
        kosu.hata(ad, "şablonları kurulu değil; hiçbir denetim çalışmadı")
        return []
    if r["kod"] not in basarili_kodlar and not r["zaman_asimi"]:  # süre dolduysa o ana kadarki bulgular kalır
        # Kısmi çıktı olsa da araç hata kodu verdiyse sonuç "temiz" sayılmaz.
        son = (r["stderr"].strip().splitlines() or ["?"])[-1]
        kosu.hata(ad, f"çıkış kodu {r['kod']}: {son}")
        return []
    bulgular, bozuk = ayristicilar.coz(ayristirici or ad, metin, hedef, kok=kok, ham=kosu.goreli(cikti))
    if (bozuk or (ad == "lynis" and not metin.strip())) and not r["zaman_asimi"]:
        kosu.hata(ad, "çıktısı boş ya da okunamadı")
        return bulgular
    if ad in YARIDA and YARIDA[ad].search("\n".join((r["stderr"], r["stdout"], metin))) and not r["zaman_asimi"]:
        kosu.hata(ad, "taramayı yarıda kesti (süre ya da bağlantı hatası); bulgu çıkmaması temiz demek değil")
        return bulgular
    if not r["zaman_asimi"]:
        kosu.tamam(ad, r["sure"], len(bulgular))
    return bulgular
