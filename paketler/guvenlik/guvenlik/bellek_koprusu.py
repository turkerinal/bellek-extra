"""bellek köprüsü: eşik üstü açık bulguları `bellek task add "guvenlik: …"` ile görev yazar; düzeltme özeti.

bellek komutu sırasıyla: GUVENLIK_BELLEK ortam değişkeni, ayar.json'daki `bellek_komutu`, ayar.json'daki
`bellek_vault` içindeki `./bellek`, PATH'teki `bellek`. Aynı parmak izi ikinci kez yazılmaz (durum.json).
"""

import os
import shlex
import shutil
from pathlib import Path

from . import araclar, ayar, bulgu, kosu


def bellek_komutu() -> list[str] | None:
    ortam = os.environ.get("GUVENLIK_BELLEK")
    if ortam:
        return shlex.split(ortam)
    a = ayar.ayar_oku()
    if a.get("bellek_komutu"):
        return shlex.split(str(a["bellek_komutu"]))
    if a.get("bellek_vault"):
        yol = Path(os.path.expanduser(str(a["bellek_vault"]))) / "bellek"
        if yol.is_file():
            return [str(yol)]
    yol = shutil.which("bellek")
    return [yol] if yol else None


def gorev_metni(b: dict) -> str:
    return bulgu.kisalt(f"guvenlik: {b['id']} {b['ciddiyet']} {b['baslik']} — {b['konum']} "
                        f"(düzeltme özeti: guvenlik duzelt {b['id']})", 300)


def bellege_yaz(kosu_adi: str | None = None, esik: str = "yuksek", kuru: bool = False) -> dict:
    p = kosu.kosu_bul(kosu_adi)
    if p is None:
        raise FileNotFoundError("koşu bulunamadı")
    sira, _ = bulgu.esik_coz(esik.rstrip("+") + "+")
    adaylar = [b for b in kosu.bulgular_oku(p)
               if b["durum"] == "acik" and bulgu.ciddiyet_sira(b["ciddiyet"]) >= sira]
    zaten = [b["id"] for b in adaylar if b.get("bellege")]
    yeni = [b for b in adaylar if not b.get("bellege")]
    sonuc = {"kosu": p.name, "esik": esik, "yazilan": [], "zaten_yazilmis": zaten, "hatalar": [],
             "yazilacak": [b["id"] for b in yeni] if kuru else [], "kuru": kuru}
    if kuru or not yeni:
        return sonuc
    komut = bellek_komutu()
    if komut is None:
        raise FileNotFoundError("bellek komutu bulunamadı (PATH'te `bellek` yok; ayar.json'a bellek_vault ya da "
                                "bellek_komutu yazın ya da GUVENLIK_BELLEK verin)")
    cwd = str(Path(komut[0]).parent) if len(komut) == 1 and os.path.isabs(komut[0]) else None
    for b in yeni:
        metin = gorev_metni(b)
        try:
            r = araclar.calistir([*komut, "task", "add", metin], zaman_asimi=60, cwd=cwd)
        except araclar.AracHata as e:
            sonuc["hatalar"].append(f"{b['id']}: {e}")
            continue
        if r["kod"] != 0:
            sonuc["hatalar"].append(f"{b['id']}: {bulgu.kisalt(r['stderr'] or r['stdout'], 160)}")
            continue
        kosu.bellege_isaretle(b, metin)
        sonuc["yazilan"].append(b["id"])
    return sonuc


def duzeltme_ozeti(bid: str, devret: bool = False, ajan: str = "opencode") -> dict:
    """Kodlama ajanına verilecek kısa, kendi kendine yeten düzeltme özeti."""
    b, p = kosu.bulgu_bul(bid)
    if b is None:
        raise FileNotFoundError(f"bulgu bulunamadı: {bid}")
    bilgi = kosu.kosu_oku(p)
    dosya, satir = b["konum"], ""
    if b["tur"] in ("sir", "sast", "yapilandirma", "bagimlilik") and ":" in b["konum"]:
        d, _, s = b["konum"].rpartition(":")
        if s.isdigit():
            dosya, satir = d, s
    yeniden = f"guvenlik yeniden {p.name}" + (" --onay" if (bilgi.get("ek") or {}).get("seviye") == "aktif" else "")
    if b["tur"] == "sir":
        dogrulama = ["sırrı sağlayıcıda iptal edip yenisini yalnız ortam değişkenine/sır kasasına koy", yeniden]
    else:
        dogrulama = ["projenin kendi testleri (ör. python3 -m unittest, npm test)", yeniden]
    kok = bilgi.get("hedef", "") if bilgi.get("tur") == "kod" else ""
    gorev = (f"Güvenlik bulgusunu düzelt: {b['id']} [{b['ciddiyet']}] {b['baslik']}. Konum: {b['konum']}"
             f"{' (proje kökü: ' + kok + ')' if kok else ''}. Öneri: {b['oneri'] or '-'}. Yalnız bu bulguyu "
             f"en küçük değişiklikle düzelt, test ekle/çalıştır, sonra doğrula: {yeniden}")
    sonuc = {"id": b["id"], "ciddiyet": b["ciddiyet"], "tur": b["tur"], "baslik": b["baslik"], "hedef": kok,
             "dosya": dosya, "satir": satir, "konum": b["konum"], "aciklama": b["aciklama"], "kanit": b["kanit"],
             "oneri": b["oneri"], "kaynak": b["kaynak"], "dogrulama": dogrulama, "kosu": p.name, "gorev": gorev}
    if devret:
        parca = ["bellek", "devret", "--to", ajan, "--mode", "yaz"]
        if kok:
            parca += ["--cwd", shlex.quote(kok)]
        sonuc["devret_komutu"] = " ".join(parca + [shlex.quote(gorev)])
    return sonuc
