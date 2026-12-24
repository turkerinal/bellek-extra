"""Kanıt deposu: dosya ekleri, kanit.json kaydı, indeks ve rapor bölümü.

Veri: <veri>/kanit/<K-xxxxxxxxxx>/ içinde kanit.json ve ek dosyalar;
indeks: <veri>/kanit/kanitlar.json (en yeniden eskiye sıralanır).
"""

import hashlib
import json
import os
import re
import secrets
import shutil
import time
import zipfile
from pathlib import Path

from . import ayar, bulgu, temiz

AZAMI_BOYUT = 25 * 1024 * 1024
SURUM = 1
HEDEF_AZAMI = 250
ROLLER = ("proof", "baseline", "verification", "supporting")
PAKET_SURUM = 1
AZAMI_ALINTI = 10
_URL_KIMLIK = re.compile(r"(://)[^/@\s]+@")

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


def _rol_temizle(rol) -> str:
    r = temiz.metin(rol, 30).lower() or "proof"
    if r not in ROLLER:
        raise KanitHata(f"bilinmeyen kanıt rolü: {r} ({'|'.join(ROLLER)})")
    return r


def _alintilari_temizle(alintilar) -> list[str]:
    if alintilar is None:
        return []
    if isinstance(alintilar, str) or not isinstance(alintilar, (list, tuple)):
        raise KanitHata("alıntılar liste olmalı")
    temiz_liste = []
    for a in alintilar:
        t = temiz.metin(a, 300)
        if t:
            temiz_liste.append(t)
        if len(temiz_liste) >= AZAMI_ALINTI:
            break
    return temiz_liste


def _istek_temizle(istek):
    if istek is None:
        return None
    if not isinstance(istek, dict):
        raise KanitHata("istek alanı sözlük olmalı")
    url = temiz.metin(istek.get("url"), 500)
    url = _URL_KIMLIK.sub(r"\1", url)
    url = bulgu.bilinen_sirlari_maskele(url)
    sha = temiz.metin(istek.get("sha256"), 64).lower()
    durum = istek.get("durum")
    try:
        durum = int(durum) if durum is not None else None
    except (TypeError, ValueError):
        durum = None
    boyut = istek.get("boyut")
    try:
        boyut = max(0, int(boyut)) if boyut is not None else None
    except (TypeError, ValueError):
        boyut = None
    return {
        "yontem": temiz.metin(istek.get("yontem"), 12).upper(),
        "url": url,
        "durum": durum,
        "boyut": boyut,
        "sha256": sha,
    }


def kaydet(tur: str, hedef: str, aciklama: str, dosyalar, bulgu_id: str | None = None,
           ozet: str = "", arac: str = "", kosu: str | None = None, rol: str = "proof",
           alintilar=None, istek: dict | None = None) -> dict:
    """Yeni kanıt kaydı oluşturur; dosyaları kopyalar, kanit.json ve indeksi günceller."""
    if not dosyalar:
        raise KanitHata("kanıt için en az bir dosya gerekli")
    rol_temiz = _rol_temizle(rol)
    alinti_liste = _alintilari_temizle(alintilar)
    istek_temiz = _istek_temizle(istek)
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
                "rol": rol_temiz,
                "alintilar": alinti_liste,
                "istek": istek_temiz,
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
    rol = kayit.get("rol", "proof")
    if rol not in ROLLER:
        sorunlar.append(f"bilinmeyen kanıt rolü: {rol}")
    istek = kayit.get("istek")
    if istek is not None:
        if not isinstance(istek, dict):
            sorunlar.append("istek alanı geçersiz")
        else:
            isha = str(istek.get("sha256") or "")
            if isha and not re.fullmatch(r"[0-9a-f]{64}", isha):
                sorunlar.append("istek sha256 biçimi geçersiz")
    sorunlar.extend(alinti_dogrula(kayit))
    return sorunlar


def alinti_dogrula(kayit: dict) -> list[str]:
    """Kanıt kaydındaki alıntıların ekli dosyalardan birebir geldiğini denetler (boşluk sadeleştirilir)."""
    if not isinstance(kayit, dict):
        return ["kanıt kaydı geçersiz"]
    alintilar = kayit.get("alintilar") or []
    if not isinstance(alintilar, list):
        return ["alıntılar liste değil"]
    if not alintilar:
        return []
    kok = kanit_dizini().resolve()
    metinler = []
    for d in kayit.get("dosyalar") or []:
        if not isinstance(d, dict) or not d.get("dosya"):
            continue
        yol = (kok / str(d["dosya"])).resolve()
        try:
            yol.relative_to(kok)
            veri = yol.read_bytes()
        except (ValueError, OSError):
            continue
        if b"\x00" in veri[:4096]:
            continue
        metinler.append(re.sub(r"\s+", " ", veri.decode("utf-8", "replace")))
    havuz = " \n ".join(metinler)
    sorunlar = []
    for a in alintilar:
        normal = re.sub(r"\s+", " ", str(a or "")).strip()
        if not normal or normal not in havuz:
            sorunlar.append(f"alıntı dosyada bulunamadı: {temiz.metin(a, 60)}")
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


def _guvenli_zip_yol(ad: str) -> bool:
    return bool(ad) and not ad.startswith("/") and "\\" not in ad and ".." not in ad.split("/")


def paketle(kimlikler: list[str] | None = None, hedef=None) -> dict:
    """Seçilen kanıt kayıtlarını tek ZIP paketine koyar; manifest dosya sha256/boyut alıntı ve istek bilgisini taşır.

    Paket çevrimdışı doğrulanabilir (`paket_dogrula`); dosyalar depodan okunur, değiştirilmez.
    """
    if kimlikler:
        kayitlar = []
        for kid in kimlikler:
            k = oku(kid)
            if k is None:
                raise KanitHata(f"kanıt bulunamadı: {kid}")
            if k not in kayitlar:
                kayitlar.append(k)
    else:
        try:
            kayitlar = liste()
        except KanitHata:
            kayitlar = []
    if not kayitlar:
        raise KanitHata("paketlenecek kanıt yok")
    for k in kayitlar:
        sorun = dogrula(k)
        if sorun:
            raise KanitHata(f"{k.get('id')} doğrulanamadı: " + "; ".join(sorun[:3]))
    kok = kanit_dizini()
    paket_dizini = ayar.dizin_hazirla(kok / "paket")
    if hedef is None:
        with ayar.kilit(indeks_yolu()):
            while True:
                pid = "P-" + hashlib.sha256(secrets.token_bytes(32)).hexdigest()[:10]
                yol = paket_dizini / f"{pid}.zip"
                if not yol.exists():
                    break
    else:
        yol = Path(hedef).expanduser()
        ayar.dizin_hazirla(yol.parent)
    manifest = {
        "surum": PAKET_SURUM,
        "zaman": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "kanitlar": [{k_: k.get(k_) for k_ in ("id", "tur", "hedef", "rol", "zaman", "surum", "dosyalar",
                                               "alintilar", "istek", "bulgu_id", "ozet", "arac", "kosu")}
                     for k in kayitlar],
    }
    gecici = yol.with_name(yol.name + ".gecici")
    try:
        with open(os.open(gecici, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0), 0o600),
                  "wb") as ham, zipfile.ZipFile(ham, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=1))
            for k in kayitlar:
                kid = k["id"]
                z.writestr(f"kanit/{kid}/kanit.json", json.dumps(k, ensure_ascii=False, indent=1))
                for d in k["dosyalar"]:
                    z.write(kok / d["dosya"], f"kanit/{kid}/{d['ad']}")
        os.replace(gecici, yol)
    except OSError as e:
        try:
            gecici.unlink()
        except OSError:
            pass
        raise KanitHata(f"paket yazılamadı: {temiz.metin(e, 200)}") from e
    except zipfile.BadZipFile as e:
        try:
            gecici.unlink()
        except OSError:
            pass
        raise KanitHata(f"paket yazılamadı: {temiz.metin(e, 200)}") from e
    return {"yol": str(yol), "sha256": _sha256_dosya(yol), "boyut": yol.stat().st_size,
            "kanitlar": [k["id"] for k in kayitlar], "surum": PAKET_SURUM}


def paket_dogrula(yol) -> dict:
    """ZIP kanıt paketini açmadan doğrular: manifest, dosya varlığı, boyut, sha256 ve arşiv CRC."""
    p = Path(str(yol)).expanduser()
    if not p.is_file():
        raise KanitHata(f"paket bulunamadı: {temiz.metin(yol, 200)}")
    sorunlar: list[str] = []
    kanit_sayisi = 0
    dosya_sayisi = 0
    try:
        zip_sha = _sha256_dosya(p)
        with zipfile.ZipFile(p, "r") as z:
            adlar = z.namelist()
            if len(adlar) != len(set(adlar)):
                sorunlar.append("arşivde yinelenen dosya adı var")
            for ad in adlar:
                if not _guvenli_zip_yol(ad):
                    sorunlar.append(f"güvensiz arşiv yolu: {temiz.metin(ad, 120)}")
            bozuk = z.testzip()
            if bozuk is not None:
                sorunlar.append(f"bozuk arşiv girdisi: {temiz.metin(bozuk, 120)}")
            try:
                manifest = json.loads(z.read("manifest.json").decode("utf-8"))
            except KeyError:
                manifest = None
                sorunlar.append("manifest.json yok")
            except (ValueError, UnicodeDecodeError) as e:
                manifest = None
                sorunlar.append(f"manifest.json bozuk: {temiz.metin(e, 120)}")
            if isinstance(manifest, dict):
                if manifest.get("surum") != PAKET_SURUM:
                    sorunlar.append(f"desteklenmeyen paket sürümü: {manifest.get('surum')}")
                liste_ = manifest.get("kanitlar")
                if not isinstance(liste_, list) or not liste_:
                    sorunlar.append("manifestte kanıt yok")
                    liste_ = []
                for k in liste_:
                    if not isinstance(k, dict) or not k.get("id"):
                        sorunlar.append("manifestte geçersiz kanıt kaydı")
                        continue
                    kanit_sayisi += 1
                    kid = str(k["id"])
                    if not re.fullmatch(r"K-[0-9a-f]{10}", kid):
                        sorunlar.append(f"geçersiz kanıt kimliği: {temiz.metin(kid, 40)}")
                    kj = f"kanit/{kid}/kanit.json"
                    if kj not in adlar:
                        sorunlar.append(f"kanıt kaydı eksik: {kid}")
                    for d in k.get("dosyalar") or []:
                        if not isinstance(d, dict) or not d.get("ad"):
                            sorunlar.append(f"{kid}: geçersiz dosya girdisi")
                            continue
                        dosya_sayisi += 1
                        uye = f"kanit/{kid}/{d['ad']}"
                        ad = temiz.metin(d.get("ad"), 60)
                        if uye not in adlar:
                            sorunlar.append(f"dosya eksik: {kid}/{ad}")
                            continue
                        try:
                            veri = z.read(uye)
                        except (OSError, zipfile.BadZipFile) as e:
                            sorunlar.append(f"dosya okunamadı: {kid}/{ad} ({temiz.metin(e, 80)})")
                            continue
                        if len(veri) != d.get("boyut"):
                            sorunlar.append(f"boyut uyuşmuyor: {kid}/{ad}")
                        if hashlib.sha256(veri).hexdigest() != str(d.get("sha256") or "").lower():
                            sorunlar.append(f"sha256 uyuşmuyor: {kid}/{ad}")
            elif manifest is not None:
                sorunlar.append("manifest.json sözlük değil")
    except zipfile.BadZipFile as e:
        sorunlar.append(f"bozuk arşiv: {temiz.metin(e, 120)}")
        zip_sha = _sha256_dosya(p)
    except OSError as e:
        raise KanitHata(f"paket okunamadı: {temiz.metin(e, 200)}") from e
    return {"gecerli": not sorunlar, "sorunlar": sorunlar, "kanitlar": kanit_sayisi,
            "dosyalar": dosya_sayisi, "sha256": zip_sha, "yol": str(p)}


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
