"""Bir bulgunun düzeltilip düzeltilmediğini yeni kayıtla belgeleyen yeniden test geçmişi.

Orijinal kanıt silinmez; her değerlendirme ``<veri>/yeniden-test/<bulgu_id>.json``
dosyasına eklenir. "duzeltildi" sonucu yalnız negatif kontrol de tetiklendiğinde
verilebilir.
"""

import re
import time
from pathlib import Path

from . import ayar, bulgu, kanit, temiz

SONUCLAR = ("yeniden-uretildi", "duzeltildi", "belirsiz")
SINIR_GECMIS = 100

_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,79}$")
_YOK = object()


class YenidenTestHata(ValueError):
    """Yeniden test kaydı okuma/doğrulama hatası."""


def _id_dogrula(bulgu_id) -> str:
    if not isinstance(bulgu_id, str) or not _ID.fullmatch(bulgu_id):
        raise ValueError("geçersiz bulgu kimliği")
    return bulgu_id


def _dizin() -> Path:
    return ayar.veri_dizini() / "yeniden-test"


def _dosya(bulgu_id: str) -> Path:
    return _dizin() / f"{bulgu_id}.json"


def degerlendir(tetiklendi: bool, kontrol_tetikledi: bool | None = None) -> dict:
    """Tetikleyici ve negatif kontrol sonucundan yeniden test kararı üretir."""
    if not isinstance(tetiklendi, bool):
        raise TypeError("tetiklendi bool olmalı")
    if kontrol_tetikledi is not None and not isinstance(kontrol_tetikledi, bool):
        raise TypeError("kontrol_tetikledi bool ya da None olmalı")
    if kontrol_tetikledi is None:
        return {"sonuc": "belirsiz",
                "neden": "negatif kontrol yapılmadı; sonuç kesinleştirilemez"}
    if tetiklendi and not kontrol_tetikledi:
        return {"sonuc": "yeniden-uretildi",
                "neden": "bulgu aynı koşullarda yinelendi; kontrol isteği zararsız kaldı"}
    if not tetiklendi and kontrol_tetikledi:
        return {"sonuc": "duzeltildi",
                "neden": "tetikleyici artık çalışmıyor; kontrol isteği hâlâ çalışıyor"}
    if tetiklendi and kontrol_tetikledi:
        neden = "tetikleyici ve kontrol birlikte tetiklendi; sonuç kesinleştirilemez"
    else:
        neden = "tetikleyici ve kontrol birlikte tetiklenmedi; sonuç kesinleştirilemez"
    return {"sonuc": "belirsiz", "neden": neden}


_SIR_ANAHTAR = ("sir", "secret", "parola", "password", "passwd", "token", "apikey",
                "api_key", "api-key", "authorization", "cookie", "credential", "private")


def _sir_anahtari(anahtar: str) -> bool:
    kucuk = anahtar.lower()
    return any(parca in kucuk for parca in _SIR_ANAHTAR)


def _kontrol_temizle(kontrol, derinlik: int = 0) -> dict:
    """Kontrol sözlüğünü kısa, tek satırlık ve bilinen sırlardan arındırılmış hale getirir."""
    if kontrol is None:
        return {}
    if not isinstance(kontrol, dict):
        raise ValueError("kontrol bir sözlük ya da None olmalı")
    if derinlik > 2:
        return {}
    temiz_sozluk = {}
    for sira, (anahtar, deger) in enumerate(kontrol.items()):
        if sira >= 20:
            break
        ad = bulgu.kisalt(bulgu.bilinen_sirlari_maskele(temiz.metin(anahtar, 40)), 40)
        if not ad:
            continue
        if _sir_anahtari(ad):
            temiz_sozluk[ad] = "…"
            continue
        if isinstance(deger, dict):
            temiz_sozluk[ad] = _kontrol_temizle(deger, derinlik + 1)
        elif isinstance(deger, (list, tuple)):
            ogeler = []
            for oge in list(deger)[:10]:
                if isinstance(oge, (dict, list, tuple)):
                    ogeler.append("[...]")
                elif isinstance(oge, (bool, int, float)) or oge is None:
                    ogeler.append(oge)
                else:
                    ogeler.append(bulgu.kisalt(
                        bulgu.bilinen_sirlari_maskele(temiz.metin(oge, 120)), 120))
            temiz_sozluk[ad] = ogeler
        elif isinstance(deger, (bool, int, float)) or deger is None:
            temiz_sozluk[ad] = deger
        else:
            temiz_sozluk[ad] = bulgu.kisalt(
                bulgu.bilinen_sirlari_maskele(temiz.metin(deger, 200)), 200)
    return temiz_sozluk


def _oku(bulgu_id: str) -> list[dict]:
    _id_dogrula(bulgu_id)
    yol = _dosya(bulgu_id)
    if not yol.exists():
        return []
    veri = ayar.json_oku(yol, _YOK)
    if veri is _YOK:
        raise YenidenTestHata(f"yeniden test dosyası bozuk: {yol.name}")
    if not isinstance(veri, list) or any(not isinstance(k, dict) for k in veri):
        raise YenidenTestHata(f"yeniden test dosyası bozuk: {yol.name}")
    return veri


def kaydet(bulgu_id: str, sonuc: str, ozet: str = "", kontrol: dict | None = None,
           kanit_dosyalari=None, arac: str = "", kosu: str | None = None,
           hedef: str = "") -> dict:
    """Yeni bir yeniden test kaydı ekler; isteğe bağlı kanıt dosyalarını da kaydeder."""
    _id_dogrula(bulgu_id)
    if not isinstance(sonuc, str) or sonuc not in SONUCLAR:
        raise ValueError(f"bilinmeyen yeniden test sonucu: {sonuc} ({'|'.join(SONUCLAR)})")
    kontrol_temiz = _kontrol_temizle(kontrol)
    ozet_temiz = temiz.metin(ozet, 1000)
    arac_temiz = temiz.metin(arac, 100)
    kosu_temiz = temiz.metin(kosu, 160) if kosu else ""

    kanit_id = None
    if kanit_dosyalari:
        kanit_kaydi = kanit.kaydet(
            "yeniden-test",
            hedef or bulgu_id,
            ozet or sonuc,
            kanit_dosyalari,
            bulgu_id=bulgu_id,
            ozet=ozet,
            arac=arac or "yeniden-test",
            kosu=kosu,
        )
        kanit_id = kanit_kaydi["id"]

    kayit = {
        "bulgu_id": bulgu_id,
        "zaman": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "sonuc": sonuc,
        "ozet": ozet_temiz,
        "kontrol": kontrol_temiz,
        "kanit_id": kanit_id,
        "arac": arac_temiz,
        "kosu": kosu_temiz,
    }
    yol = _dosya(bulgu_id)
    with ayar.kilit(yol):
        gecmis = _oku(bulgu_id)
        gecmis.append(kayit)
        if len(gecmis) > SINIR_GECMIS:
            gecmis = gecmis[-SINIR_GECMIS:]
        ayar.json_yaz(yol, gecmis)
    return kayit


def gecmis(bulgu_id: str) -> list[dict]:
    """Bulgunun yeniden test geçmişi; dosya yoksa boş liste."""
    return [dict(k) for k in _oku(bulgu_id)]


def son(bulgu_id: str) -> dict | None:
    """En son yeniden test kaydı; kayıt yoksa None."""
    kayitlar = _oku(bulgu_id)
    return dict(kayitlar[-1]) if kayitlar else None


def rapor_bolumu(bulgu_id: str) -> list[str]:
    """Markdown raporuna eklenecek '## Yeniden test' bölümü."""
    kayitlar = _oku(bulgu_id)
    if not kayitlar:
        return ["## Yeniden test", "", "- Yeniden test yapılmadı.", ""]
    satir_listesi = ["## Yeniden test", ""]
    for k in kayitlar:
        zaman = temiz.md(k.get("zaman"), 40)
        sonuc = temiz.md(k.get("sonuc"), 40)
        ozet = temiz.md(k.get("ozet"), 1000)
        satir = f"- {zaman} · {sonuc} — {ozet}"
        kanit_id = temiz.metin(k.get("kanit_id"), 60)
        if kanit_id:
            satir += f" (kanıt {kanit_id})"
        satir_listesi.append(satir)
    satir_listesi.append("")
    return satir_listesi


def satirlar(kayit: dict) -> list[str]:
    """Tek bir yeniden test kaydının kısa CLI satırları."""
    if not isinstance(kayit, dict):
        return []
    bulgu_id = temiz.metin(kayit.get("bulgu_id"), 80)
    zaman = temiz.metin(kayit.get("zaman"), 40)
    sonuc = temiz.metin(kayit.get("sonuc"), 40)
    ozet = temiz.metin(kayit.get("ozet"), 200)
    bas = " · ".join(parca for parca in (bulgu_id, zaman, sonuc) if parca)
    if ozet:
        bas += f" — {ozet}"
    kanit_id = temiz.metin(kayit.get("kanit_id"), 60)
    if kanit_id:
        bas += f" (kanıt {kanit_id})"
    sonuc_satirlari = [bas]
    arac = temiz.metin(kayit.get("arac"), 100)
    if arac:
        sonuc_satirlari.append(f"  araç: {arac}")
    kosu = temiz.metin(kayit.get("kosu"), 160)
    if kosu:
        sonuc_satirlari.append(f"  koşu: {kosu}")
    return sonuc_satirlari
