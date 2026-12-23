"""Dış araç adımı: araç yoksa atla, varsa çalıştır, ham çıktıyı sakla, ayrıştır."""

import os
import re
from pathlib import Path

from . import araclar, ayar, ayristicilar, bulgu, kap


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


def yer(ad: str) -> str | None:
    """Aracın çalışacağı yer: 'yerel' (PATH'te), 'kap' (hazır kapsayıcı imajı) ya da None."""
    if araclar.bul(ad):
        return "yerel"
    return "kap" if kap.hazir_mi(ad) else None


def calistir(ad: str, argv_kur, *, yaz=(), oku=(), hedefler=(), ag: str = "yok", cikti: Path | None = None,
             zaman: int | None = None, ek_ortam: dict[str, str] | None = None, cwd: str | None = None) -> dict:
    """Aracı PATH'ten, yoksa kapsayıcıdan çalıştırır; dönüş `araclar.calistir` ile aynıdır, araç yoksa AracHata.

    `argv_kur(yol) -> list[str]`. Gerisi yalnız kapsayıcıya ne açılacağını söyler: `yaz` yazılabilir dizinler,
    `oku` salt okunur yollar, `ag` 'yok' | 'internet' (veritabanı indirme) | 'hedef' (yalnız `hedefler`e istek).
    """
    zaman = zaman or zaman_asimi()
    if kap.supheli_mi(*yaz):  # yerel araç da çalışan kabın değiştirebildiği klasöre yazmasın
        raise araclar.AracHata("sonuç klasörüne yazan önceki kapsayıcının durduğu doğrulanamadı; klasör kullanılmaz")
    yol = araclar.bul(ad)
    if yol:
        return araclar.calistir(argv_kur(yol), cikti=cikti, zaman_asimi=zaman, ek_ortam=ek_ortam, cwd=cwd)
    return kap.calistir(ad, argv_kur(ad), yaz=yaz, oku=oku, hedefler=hedefler, ag=ag, cikti=cikti, zaman_asimi=zaman,
                        ek_ortam=ek_ortam, cwd=cwd)


def arac(kosu, ad: str, argv_kur, cikti: Path, hedef: str, stdout_dosyaya: bool = False, kok=None,
         ayristirici: str | None = None, basarili_kodlar=None, sure_siniri: int | None = None,
         ek_ortam: dict[str, str] | None = None, yaz=None, oku=(), hedefler=(), ag: str = "yok",
         cwd: str | None = None, kanit=None) -> list[dict]:
    """`argv_kur(yol) -> list[str]`; `cikti` aracın yazdığı (ya da stdout'un kaydedildiği) dosya.

    `yaz` (varsayılanı koşunun ham klasörü), `oku`, `hedefler`, `ag`: bkz. `calistir`. Kapsayıcıda çalışan aracın
    adımı kosu.json'da `"yer": "kap"` taşır. `kanit() -> bool`: kapsayıcının hedefe sonuna kadar ulaştığını
    gösterir; kanıt yoksa bulgular kalır ama adım hata sayılır (kimi araç yanıtsız hedefte de 0 döner; `tamam`
    sayılsaydı eski bulgular düzelmiş görünürdü).
    """
    yeri = yer(ad)
    if not yeri:
        kosu.atla(ad, yok_nedeni(ad))
        return []
    bas = len(kosu.adimlar)
    try:
        bulgular = _arac(kosu, ad, argv_kur, cikti, hedef, stdout_dosyaya, kok, ayristirici, basarili_kodlar,
                         sure_siniri, ek_ortam=ek_ortam, yaz=(kosu.ham,) if yaz is None else yaz, oku=oku,
                         hedefler=hedefler, ag=ag, cwd=cwd)
        if yeri == "kap" and kanit and kosu.adimlar[-1]["durum"] == "tamam" and not kanit():
            kosu.adimlar.pop()
            kosu.hata(ad, "kapsayıcının hedefe tarama boyunca ulaştığı doğrulanamadı; bulgu çıkmaması temiz demek değil")
        return bulgular
    except OSError as e:  # kapsayıcı, yazılacak dosyanın adıyla dizin bırakmış ya da disk dolmuş olabilir
        kosu.hata(ad, f"sonuç dosyası yazılamadı ({e.strerror})")
        return []
    finally:
        if yeri == "kap":
            for a in kosu.adimlar[bas:]:
                a["yer"] = "kap"


def yok_nedeni(ad: str) -> str:
    """Kısa neden; ne yapılacağını `guvenlik araclar` söyler. Aynı engel her araçta aynı metni verir."""
    neden = bulgu.kisalt(re.split(r"[:;.]\s", kap.neden(ad))[0], 100)
    return f"{ad} yok" + (f"; {neden}" if neden else "")


def _arac(kosu, ad, argv_kur, cikti, hedef, stdout_dosyaya, kok, ayristirici, basarili_kodlar, sure_siniri,
          **kosul) -> list[dict]:
    if basarili_kodlar is None:
        basarili_kodlar = (0, 1) if ad in BULGUDA_BIR else (0,)
    try:
        r = calistir(ad, argv_kur, cikti=cikti if stdout_dosyaya else None, zaman=sure_siniri, **kosul)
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
        except OSError as e:  # kapsayıcı dosyayı başka kullanıcıyla yazmış olabilir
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
    if not r["zaman_asimi"]:
        kosu.tamam(ad, r["sure"], len(bulgular))
    return bulgular
