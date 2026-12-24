"""Kanıt deposu: dosya ekleri, kanit.json kaydı, indeks ve rapor bölümü.

Veri: <veri>/kanit/<K-xxxxxxxxxx>/ içinde kanit.json ve ek dosyalar;
indeks: <veri>/kanit/kanitlar.json (en yeniden eskiye sıralanır).
"""

import hashlib
import os
import re
import secrets
import shutil
import time
from pathlib import Path

from . import ayar, temiz

AZAMI_BOYUT = 25 * 1024 * 1024
SURUM = 1
HEDEF_AZAMI = 250

_KONTROL = re.compile(r"[\x00-\x1f\x7f]")
_EXOK = object()


class KanitHata(Exception):
    """Kanıt okuma/yazma/doğrulama hatası."""


def kanit_dizini() -> Path:
    return ayar.veri_dizini() / "kanit"


def indeks_yolu() -> Path:
    return kanit_dizini() / "kanitlar.json"


def _indeks_oku(zorunlu: bool) -> list[dict]:
    veri = ayar.json_oku(indeks_yolu(), _EXOK)
    if veri is _EXOK:
        if zorunlu:
            raise KanitHata(f"kanıt indeksi bulunamadı: {indeks_yolu()}")
        return []
    if not isinstance(veri, list) or any(not isinstance(k, dict) for k in veri):
        raise KanitHata(f"kanıt indeksi bozuk: {indeks_yolu()}")
    return veri


def _dosya_adi(ad, sira: int) -> str:
    """Güvenli tek dosya adı; yol ayırıcı, `..` ve kontrol karakteri reddedilir."""
    ham = "" if ad is None else str(ad)
    if _KONTROL.search(ham) or "/" in ham or "\\" in ham or ".." in ham or ham == ".":
        raise KanitHata(f"güvensiz dosya adı: {temiz.metin(ham, 80) or '(boş)'}")
    temiz_ad = temiz.metin(ham, 200).strip()
    if not temiz_ad:
        return f"dosya-{sira}"
    if temiz_ad in (".", "..") or "/" in temiz_ad or "\\" in temiz_ad or ".." in temiz_ad:
        raise KanitHata(f"güvensiz dosya adı: {temiz.metin(temiz_ad, 80)}")
    return temiz_ad


def _yaz_dosya(yol: Path, veri, sinir: int) -> tuple[str, int]:
    """Yeni dosyayı 0600 izinle yazar; içerik türüne göre akıtır, sha256 ve boyut döner."""
    fd = os.open(yol, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
    h = hashlib.sha256()
    boyut = 0
    try:
        with os.fdopen(fd, "wb") as cikti:
            if isinstance(veri, Path):
                with open(veri, "rb") as kaynak:
                    while parca := kaynak.read(1024 * 1024):
                        boyut += len(parca)
                        if boyut > sinir:
                            raise KanitHata(f"dosya çok büyük (en çok {sinir} bayt): {yol.name}")
                        h.update(parca)
                        cikti.write(parca)
            else:
                parca = bytes(veri)
                boyut = len(parca)
                if boyut > sinir:
                    raise KanitHata(f"dosya çok büyük (en çok {sinir} bayt): {yol.name}")
                h.update(parca)
                cikti.write(parca)
        os.chmod(yol, 0o600)
    except BaseException:
        yol.unlink(missing_ok=True)
        raise
    return h.hexdigest(), boyut


def kaydet(tur: str, hedef: str, aciklama: str, dosyalar, bulgu_id: str | None = None,
           ozet: str = "", arac: str = "", kosu: str | None = None) -> dict:
    """Yeni kanıt kaydı oluşturur; dosyaları kopyalar, kanit.json ve indeksi günceller."""
    if not dosyalar:
        raise KanitHata("kanıt için en az bir dosya gerekli")
    hazir = []
    adlar = set()
    for sira, oge in enumerate(dosyalar, 1):
        try:
            ham_ad, veri, ham_mime = oge
        except (TypeError, ValueError) as e:
            raise KanitHata("dosya girdisi (ad, veri, mime) olmalı") from e
        ad = _dosya_adi(ham_ad, sira)
        if ad in adlar:
            raise KanitHata(f"yinelenen dosya adı: {ad}")
        adlar.add(ad)
        if isinstance(veri, Path):
            try:
                if not veri.is_file():
                    raise KanitHata(f"dosya bulunamadı: {temiz.metin(veri, 200)}")
                if veri.stat().st_size > AZAMI_BOYUT:
                    raise KanitHata(f"dosya çok büyük (en çok {AZAMI_BOYUT} bayt): {ad}")
            except OSError as e:
                raise KanitHata(f"dosya okunamadı: {temiz.metin(veri, 200)}") from e
        elif isinstance(veri, (bytes, bytearray, memoryview)):
            if len(veri) > AZAMI_BOYUT:
                raise KanitHata(f"dosya çok büyük (en çok {AZAMI_BOYUT} bayt): {ad}")
        else:
            raise KanitHata(f"dosya verisi bytes ya da Path olmalı: {ad}")
        mime = temiz.metin(ham_mime, 100) or "application/octet-stream"
        hazir.append((ad, veri, mime))

    bulgu_temiz = temiz.metin(bulgu_id, 100) if bulgu_id is not None else None
    if bulgu_temiz == "":
        bulgu_temiz = None

    kok = ayar.dizin_hazirla(kanit_dizini())
    with ayar.kilit(indeks_yolu()):
        indeks = _indeks_oku(zorunlu=False)
        mevcut = {k.get("id") for k in indeks}
        while True:
            kimlik = "K-" + hashlib.sha256(secrets.token_bytes(32)).hexdigest()[:10]
            if kimlik not in mevcut and not (kok / kimlik).exists():
                break
        dizin = ayar.dizin_hazirla(kok / kimlik)
        tamam = False
        try:
            dosya_kayitlari = []
            for ad, veri, mime in hazir:
                sha, boyut = _yaz_dosya(dizin / ad, veri, AZAMI_BOYUT)
                dosya_kayitlari.append({
                    "ad": ad,
                    "dosya": f"{kimlik}/{ad}",
                    "sha256": sha,
                    "boyut": boyut,
                    "mime": mime,
                })
            kayit = {
                "id": kimlik,
                "tur": temiz.metin(tur, 60),
                "hedef": temiz.metin(hedef, HEDEF_AZAMI),
                "aciklama": temiz.metin(aciklama, 2000),
                "ozet": temiz.metin(ozet, 500),
                "arac": temiz.metin(arac, 100),
                "bulgu_id": bulgu_temiz,
                "kosu": temiz.metin(kosu, 160) if kosu else "",
                "zaman": time.strftime("%Y-%m-%dT%H:%M:%S"),
                "dosyalar": dosya_kayitlari,
                "surum": SURUM,
            }
            ayar.json_yaz(dizin / "kanit.json", kayit)
            indeks.append(kayit)
            ayar.json_yaz(indeks_yolu(), indeks)
            tamam = True
        except KanitHata:
            raise
        except OSError as e:
            raise KanitHata(f"kanıt yazılamadı: {temiz.metin(e, 200)}") from e
        finally:
            if not tamam:
                shutil.rmtree(dizin, ignore_errors=True)
    return kayit


def liste(tur: str | None = None, bulgu_id: str | None = None, kosu: str | None = None) -> list[dict]:
    """İndeksteki kayıtlar; en yeniden eskiye sıralı, ölçüt verilirse süzülür."""
    kayitlar = _indeks_oku(zorunlu=True)
    sirali = [k for _, k in sorted(enumerate(kayitlar),
                                   key=lambda p: (str(p[1].get("zaman") or ""), p[0]), reverse=True)]
    if tur is not None:
        sirali = [k for k in sirali if k.get("tur") == tur]
    if bulgu_id is not None:
        sirali = [k for k in sirali if k.get("bulgu_id") == bulgu_id]
    if kosu is not None:
        sirali = [k for k in sirali if k.get("kosu") == kosu]
    return sirali


def kosu_kanitlari(kosu: str) -> list[dict]:
    """Bir koşuya bağlı kanıtlar; indeks yoksa boş."""
    if not kosu or not indeks_yolu().exists():
        return []
    return liste(kosu=kosu)


def oku(kimlik: str) -> dict | None:
    """Tam kimlik ya da tekil önekle kaydı bulur; bulamazsa None."""
    if not indeks_yolu().exists():
        return None
    anahtar = str(kimlik or "").strip().lower()
    if not anahtar:
        return None
    kayitlar = liste()
    for k in kayitlar:
        if str(k.get("id") or "").lower() == anahtar:
            return k
    eslesen = [k for k in kayitlar if str(k.get("id") or "").lower().startswith(anahtar)]
    return eslesen[0] if len(eslesen) == 1 else None


def bulgu_kanitlari(bulgu_id: str) -> list[dict]:
    return liste(bulgu_id=bulgu_id)


def _sha256_dosya(yol: Path) -> str:
    h = hashlib.sha256()
    with open(yol, "rb") as f:
        while parca := f.read(1024 * 1024):
            h.update(parca)
    return h.hexdigest()


def dogrula(kayit: dict) -> list[str]:
    """Dosyaların varlığını, boyut ve sha256 eşleşmesini denetler; sorun listesi döner."""
    if not isinstance(kayit, dict) or not isinstance(kayit.get("dosyalar"), list):
        return ["kanıt kaydı geçersiz"]
    kok = kanit_dizini().resolve()
    sorunlar: list[str] = []
    for d in kayit["dosyalar"]:
        if not isinstance(d, dict) or not d.get("dosya"):
            sorunlar.append("dosya girdisi geçersiz")
            continue
        goreli = str(d["dosya"])
        ad = temiz.metin(d.get("ad") or goreli, 120)
        yol = (kok / goreli).resolve()
        try:
            yol.relative_to(kok)
        except ValueError:
            sorunlar.append(f"dosya depo dışında: {ad}")
            continue
        if not yol.is_file():
            sorunlar.append(f"dosya yok: {ad}")
            continue
        try:
            boyut = yol.stat().st_size
        except OSError as e:
            sorunlar.append(f"dosya okunamadı: {ad} ({temiz.metin(e, 80)})")
            continue
        if boyut != d.get("boyut"):
            sorunlar.append(f"boyut uyuşmuyor: {ad} ({boyut} != {d.get('boyut')})")
        try:
            sha = _sha256_dosya(yol)
        except OSError as e:
            sorunlar.append(f"dosya okunamadı: {ad} ({temiz.metin(e, 80)})")
            continue
        if sha != str(d.get("sha256") or "").lower():
            sorunlar.append(f"sha256 uyuşmuyor: {ad}")
    return sorunlar


def _kanitlar_veya_bos(kanitlar: list[dict] | None) -> list[dict]:
    if kanitlar is not None:
        return list(kanitlar)
    if not indeks_yolu().exists():
        return []
    return liste()


def rapor_bolumu(kanitlar: list[dict] | None = None) -> list[str]:
    """Markdown raporuna eklenecek '## Kanıtlar' bölümü; düzeltme/öneri içermez."""
    kayitlar = _kanitlar_veya_bos(kanitlar)
    if not kayitlar:
        return ["## Kanıtlar", "", "- Bu koşuda kanıt toplanmadı.", ""]
    satir_listesi = ["## Kanıtlar", ""]
    for k in kayitlar:
        kimlik = temiz.md(k.get("id"), 60)
        tur = temiz.md(k.get("tur"), 60)
        hedef = temiz.md(k.get("hedef"), HEDEF_AZAMI)
        aciklama = temiz.md(k.get("aciklama"), 2000)
        satir_listesi.append(f"- **{kimlik}** · {tur} · {hedef} — {aciklama}")
        for d in k.get("dosyalar") or []:
            if not isinstance(d, dict):
                continue
            ad = temiz.metin(d.get("ad"), 200)
            goreli = f"kanit/{temiz.metin(d.get('dosya'), 300)}"
            sha = str(d.get("sha256") or "")
            boyut = d.get("boyut", 0)
            mime = temiz.md(d.get("mime"), 100)
            yol_md = temiz.md_kod(goreli, 400) or "``"
            satir_listesi.append(
                f"  - kanıt dosyası: {yol_md} (sha256 {temiz.md(sha[:12], 12)}…, {boyut} bayt, {mime})")
        ozet = temiz.md(k.get("ozet"), 500)
        if ozet:
            satir_listesi.append(f"  - özet: {ozet}")
    satir_listesi.append("")
    return satir_listesi


def satirlar(kanitlar: list[dict] | None = None, en_cok: int = 10) -> list[str]:
    """Kısa CLI özeti; en çok `en_cok` kayıt."""
    kayitlar = _kanitlar_veya_bos(kanitlar)
    if not kayitlar:
        return ["kanıt yok (guvenlik kanit liste)"]
    sinir = max(int(en_cok), 0)
    sonuc = []
    for k in kayitlar[:sinir]:
        kimlik = temiz.metin(k.get("id"), 60)
        tur = temiz.metin(k.get("tur"), 60)
        hedef = temiz.metin(k.get("hedef"), HEDEF_AZAMI)
        aciklama = temiz.metin(k.get("aciklama"), 80)
        sonuc.append(f"{kimlik}  {tur}  {hedef}  —  {aciklama}")
    return sonuc


def ozet_metni(kayit: dict) -> str:
    """Tek satırlık 'K-xxx tur: hedef — açıklama' özeti."""
    kimlik = temiz.metin(kayit.get("id"), 60)
    tur = temiz.metin(kayit.get("tur"), 60)
    hedef = temiz.metin(kayit.get("hedef"), HEDEF_AZAMI)
    aciklama = temiz.metin(kayit.get("aciklama"), 200)
    return f"{kimlik} {tur}: {hedef} — {aciklama}"
