"""Tek seferlik yetki: kullanıcının bir cihazdaki tek bir servis için tek bir test türüne verdiği kalıcı izin.

Akış: hazirla -> onay_metni -> (CLI onayı sorar) -> ver. Onayı bu modül sormaz; `ver` yalnız `hazirla`nın
kurduğu nesneyi kabul eder. Okuma tarafı kapalı başarısız olur: şüpheli kayıt yok sayılır, bozuk dosya hatadır.
"""

import contextlib
import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import ayar, onay

try:
    import fcntl
except ImportError:
    fcntl = None

TURLER = {
    "web-tarama": "Bilinen açıkları ve unutulmuş dosyaları arar (nikto, gobuster): çok sayıda deneme isteği "
                  "gönderir, aynı sunucunun başka yollarına da bakar.",
    "web-enjeksiyon": "Adresteki tek bir parametreye veritabanı komutu sızdırılıp sızdırılamadığını dener (sqlmap). "
                      "Denemeler servisin kayıtlarında saldırı gibi görünür.",
    "riskli": "Gerçek saldırı istekleri gönderir (ZAP aktif tarama). Servisi yavaşlatabilir ya da düşürebilir; form "
              "göndererek kayıt ekleyebilir, değiştirebilir, silebilir.",
    "parola-dene": "Zayıf/varsayılan kullanıcı adı-parola çiftlerini dener (HTTP, SSH, FTP, Telnet, SMB, RTSP). "
                   "Yanlış denemelerde hesap kilitlenebilir; denemeler yavaş ve sınırlıdır, kilitlemede durur.",
    "cihaz-komut": "Hedef cihazda kimlik doğrulamalı kabuk komutu çalıştırır (SSH/Telnet): ayar değiştirir, paket "
                   "kurabilir; yanlış komut cihazı bozabilir ya da erişimi kesebilir.",
}
IZINLI_SINIFLAR = ("bilgisayar", "sunucu")
TUM_SINIFLAR = ("bilgisayar", "sunucu", "telefon", "modem", "iot", "diger")
# Tür başına izinli cihaz sınıfları; listede olmayanlar yalnız bilgisayar/sunucu için.
TUR_SINIFLARI = {
    "parola-dene": TUM_SINIFLAR,
    "cihaz-komut": TUM_SINIFLAR,
}
# Tür başına izinli servis şemaları (cihaz kaydındaki servisin şeması).
TUR_SEMALARI = {
    "parola-dene": ("http", "https", "ssh", "ftp", "telnet", "smb", "rtsp"),
    "cihaz-komut": ("ssh", "telnet"),
    "web-tarama": ("http", "https"),
    "web-enjeksiyon": ("http", "https"),
    "riskli": ("http", "https"),
}
# Her zaman süreli (varsayılan 60, en çok 240 dk) türler.
SURELI_TURLER = ("riskli", "parola-dene", "cihaz-komut")
SURE_EN_AZ = 5
SURE_EN_COK = 90 * 24 * 60
RISKLI_EN_COK = 240
RISKLI_VARSAYILAN = 60
OTO_TUR = "oto"  # tek, ağ çapında blanket yetki kaydının türü (guvenlik ev); TURLER'de değildir


class YetkiHata(Exception):
    """Yetki kurulamadı ya da okunamadı; ileti kullanıcıya nedeni söyler."""


class _Hazir(dict):
    """`hazirla`dan geçmiş yetki; düz sözlükten ayırt edilsin diye ayrı tür."""


def _dosya() -> Path:
    return ayar.ayar_dizini() / "yetkiler.json"


def _simdi() -> datetime:
    return datetime.now(timezone.utc)


def _duz_metin(deger) -> bool:
    # Yazdırılamayan karakter (satır sonu, yön değiştirme) onay metnini olduğundan başka gösterebilir.
    return isinstance(deger, str) and bool(deger.strip()) and deger.isprintable()


def _sure_denetle(tur: str, sure_dk) -> int | None:
    if sure_dk is None:
        return RISKLI_VARSAYILAN if tur in SURELI_TURLER else None
    en_cok = RISKLI_EN_COK if tur in SURELI_TURLER else SURE_EN_COK
    if type(sure_dk) is not int or not SURE_EN_AZ <= sure_dk <= en_cok:
        raise YetkiHata(f"{tur} yetkisinin süresi {SURE_EN_AZ} ile {en_cok} dakika arasında tam sayı olmalı")
    return sure_dk


def oku() -> list[dict]:
    """Dosyadaki bütün kayıtlar, süresi dolanlar dahil; geçerlilik için `var_mi`."""
    yol = _dosya()
    try:
        with open(yol, encoding="utf-8") as f:
            veri = json.load(f)
    except FileNotFoundError:
        return []
    except (OSError, ValueError, RecursionError) as e:
        raise YetkiHata(f"yetki dosyası okunamadı: {yol} ({type(e).__name__}). Düzeltin ya da silin; "
                        "silerseniz bütün yetkiler kalkar.") from None
    kayitlar = veri.get("yetkiler") if isinstance(veri, dict) and veri.get("surum") == 1 else None
    if not isinstance(kayitlar, list) or not all(
            isinstance(k, dict) and all(isinstance(k.get(a), str) for a in ("cihaz", "servis", "tur"))
            for k in kayitlar):
        raise YetkiHata(f"yetki dosyasının biçimi yanlış: {yol}. Düzeltin ya da silin; "
                        "silerseniz bütün yetkiler kalkar.")
    return kayitlar


@contextlib.contextmanager
def _kilit():
    ayar.dizin_hazirla(ayar.ayar_dizini())
    if fcntl is None:
        yield
        return
    fd = os.open(ayar.ayar_dizini() / "yetkiler.kilit", os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def _yaz(kayitlar: list[dict]):
    ayar.json_yaz(_dosya(), {"surum": 1, "yetkiler": kayitlar})


def hazirla(cihaz_kaydi: dict, servis: str, tur: str, sure_dk: int | None = None) -> dict:
    """Yetkiyi doğrular ve kurar, YAZMAZ. Süre `sure_dk` alanında durur; saatleri `ver` koyar."""
    if not isinstance(cihaz_kaydi, dict) or not all(_duz_metin(cihaz_kaydi.get(a)) for a in ("id", "ad", "sinif")):
        raise YetkiHata("cihaz kaydı geçersiz")
    ad, sinif = cihaz_kaydi["ad"], cihaz_kaydi["sinif"]
    if not isinstance(tur, str) or tur not in TURLER:
        raise YetkiHata(f"bilinmeyen test türü: {tur!r} ({'|'.join(TURLER)})")
    izinli = TUR_SINIFLARI.get(tur, IZINLI_SINIFLAR)
    if sinif not in izinli:
        raise YetkiHata(f"{ad} cihazının sınıfı {sinif}: bu test türü yalnız {', '.join(izinli)} sınıflarında "
                        "yapılabilir; modem, telefon ve akıllı ev cihazları bozulabilir.")
    servisler = cihaz_kaydi.get("servisler")
    if not _duz_metin(servis) or not isinstance(servisler, (list, tuple)) or servis not in servisler:
        raise YetkiHata(f"{servis!r} {ad} cihazının kayıtlı servisleri arasında yok; adres kayıttakiyle birebir "
                        "aynı olmalı.")
    sema = servis.split("://", 1)[0].lower() if "://" in servis else ""
    gecerli = TUR_SEMALARI.get(tur)
    if gecerli and sema not in gecerli:
        raise YetkiHata(f"{tur} yetkisi {servis} için verilemez: bu tür yalnız {', '.join(gecerli)} servislerinde "
                        "çalışır.")
    return _Hazir(cihaz=cihaz_kaydi["id"], servis=servis, tur=tur, verildi=None, bitis=None,
                  sure_dk=_sure_denetle(tur, sure_dk))


def _hazir_denetle(yetki):
    if (not isinstance(yetki, _Hazir)
            or set(yetki) != {"cihaz", "servis", "tur", "verildi", "bitis", "sure_dk"}
            or not _duz_metin(yetki["cihaz"]) or not _duz_metin(yetki["servis"])
            or not isinstance(yetki["tur"], str) or yetki["tur"] not in TURLER
            or yetki["verildi"] is not None or yetki["bitis"] is not None
            or _sure_denetle(yetki["tur"], yetki["sure_dk"]) != yetki["sure_dk"]):
        raise YetkiHata("yetki geçersiz: önce hazirla ile kurulmalı")


def _sure_metni(sure_dk: int | None) -> str:
    if sure_dk is None:
        return "süresiz; siz geri alana kadar geçerli"
    sure = f"{sure_dk // 1440} gün" if sure_dk % 1440 == 0 else f"{sure_dk} dakika"
    return f"{sure}; onayladığınız anda başlar, dolunca kendiliğinden biter"


def onay_metni(cihaz_kaydi: dict, yetki: dict) -> tuple[str, str]:
    """(başlık, metin). Aynı girdi hep aynı metni verir; bu yüzden saat değil süre yazılır."""
    _hazir_denetle(yetki)
    # Metindeki cihaz ile yazılacak cihaz ayrışırsa kullanıcı başka bir şeyi onaylamış olur.
    if dict(hazirla(cihaz_kaydi, yetki["servis"], yetki["tur"], yetki["sure_dk"])) != dict(yetki):
        raise YetkiHata("yetki bu cihaz kaydına ait değil")
    cid, ad, tur = yetki["cihaz"], cihaz_kaydi["ad"], yetki["tur"]
    metin = "\n".join((
        f"Cihaz: {ad} ({cid})",
        f"Servis: {yetki['servis']}",
        f"Test türü: {tur}",
        f"Yetki süresi: {_sure_metni(yetki['sure_dk'])}.",
        f"Ne yapar: {TURLER[tur]}",
    ))
    # Uzun adreste yalnız kolaylık satırları düşer; yukarıdakiler sınıra her zaman sığar.
    for ek in ("Olası etki: servis yanıt vermeyebilir, dışarıdaysanız erişemeyebilirsiniz.",
               "Bu yetki geçerliyken aynı servis ve aynı test türü için bir daha sorulmaz.",
               f"Geri almak için: guvenlik yetki geri-al {cid}"):
        if len(metin) + 1 + len(ek) <= onay.AZAMI_METIN:
            metin += "\n" + ek
    return f"guvenlik: {ad} için {tur} yetkisi", metin


def ver(yetki: dict) -> dict:
    """Onaylanmış yetkiyi yazar; aynı cihaz, servis ve tür için eski kaydın yerine geçer."""
    _hazir_denetle(yetki)
    uclu = {a: yetki[a] for a in ("cihaz", "servis", "tur")}
    try:
        with _kilit():
            kalan = [k for k in oku() if any(k[a] != uclu[a] for a in uclu)]
            verildi = _simdi().replace(microsecond=0)
            sure = yetki["sure_dk"]
            bitis = None if sure is None else (verildi + timedelta(minutes=sure)).isoformat()
            kayit = {**uclu, "verildi": verildi.isoformat(), "bitis": bitis}
            _yaz(kalan + [kayit])
    except OSError as e:
        raise YetkiHata(f"yetki yazılamadı: {e.strerror or type(e).__name__}") from None
    return kayit


def oto_ver(gecit_macler) -> dict:
    """`guvenlik ev` için tek, blanket aktif-test yetkisi: bu ev ağında (çıkış noktası MAC'leriyle tanınır) bütün
    kayıtlı cihazlara, tür ayrımı olmadan. Süresizdir; `oto_geri_al` ile kalkar. Eski oto kaydının yerine geçer."""
    macler = sorted({m for m in gecit_macler if isinstance(m, str) and m})
    if not macler:
        raise YetkiHata("ev ağının çıkış noktası (modem) MAC'i bulunamadı; blanket yetki verilemez")
    try:
        with _kilit():
            kalan = [k for k in oku() if k.get("tur") != OTO_TUR]
            kayit = {"cihaz": "*", "servis": "*", "tur": OTO_TUR, "verildi": _simdi().replace(microsecond=0).isoformat(),
                     "bitis": None, "gecit": macler}
            _yaz(kalan + [kayit])
    except OSError as e:
        raise YetkiHata(f"blanket yetki yazılamadı: {e.strerror or type(e).__name__}") from None
    return kayit


def oto_kaydi() -> dict | None:
    return next((k for k in oku() if k.get("tur") == OTO_TUR), None)


def oto_gecerli(gecit_macler) -> bool:
    """Blanket yetki var ve şu anki çıkış noktası MAC'lerinden biriyle eşleşiyor mu? (Başka ağa geçince düşer.)"""
    k = oto_kaydi()
    if not k or _an(k.get("verildi")) is None or _an(k["verildi"]) > _simdi():
        return False
    return bool(set(k.get("gecit") or []) & {m for m in gecit_macler if m})


def oto_geri_al() -> int:
    try:
        with _kilit():
            kayitlar = oku()
            kalan = [k for k in kayitlar if k.get("tur") != OTO_TUR]
            if len(kalan) != len(kayitlar):
                _yaz(kalan)
    except OSError as e:
        raise YetkiHata(f"blanket yetki geri alınamadı: {e.strerror or type(e).__name__}") from None
    return len(kayitlar) - len(kalan)


def geri_al(cid: str, servis: str | None = None, tur: str | None = None) -> int:
    """Cihazın yetkilerini (istenirse tek servis ya da tür) siler; silinen kayıt sayısını döner."""
    try:
        with _kilit():
            kayitlar = oku()
            kalan = [k for k in kayitlar if k["cihaz"] != cid or (servis is not None and k["servis"] != servis)
                     or (tur is not None and k["tur"] != tur)]
            if len(kalan) != len(kayitlar):
                _yaz(kalan)
    except OSError as e:
        raise YetkiHata(f"yetki geri alınamadı: {e.strerror or type(e).__name__}") from None
    return len(kayitlar) - len(kalan)


def _an(deger) -> datetime | None:
    try:
        an = datetime.fromisoformat(deger)
    except (TypeError, ValueError):
        return None
    return an if an.utcoffset() == timedelta(0) else None


def _gecerli(kayit: dict, simdi: datetime) -> bool:
    verildi = _an(kayit.get("verildi"))
    if verildi is None or verildi > simdi or "bitis" not in kayit:
        return False
    if kayit["bitis"] is None:
        return kayit["tur"] not in SURELI_TURLER
    bitis = _an(kayit["bitis"])
    if bitis is None or bitis <= simdi:
        return False
    return kayit["tur"] not in SURELI_TURLER or bitis - verildi <= timedelta(minutes=RISKLI_EN_COK)


def kalan_sn(cid: str, servis: str, tur: str) -> float | None:
    """Süreli yetkinin kalan saniyesi; süresizse None, geçerli yetki yoksa 0."""
    simdi = _simdi()
    for k in oku():
        if (k["cihaz"], k["servis"], k["tur"]) == (cid, servis, tur) and _gecerli(k, simdi):
            return None if k["bitis"] is None else (_an(k["bitis"]) - simdi).total_seconds()
    return 0.0


def var_mi(cid: str, servis: str, tur: str, simdi: datetime | None = None) -> bool:
    """Bu üçlü için şu an geçerli yetki var mı? `simdi` saat dilimli olmalı. Dosya bozuksa YetkiHata."""
    if tur not in TURLER:
        return False
    simdi = simdi or _simdi()
    return any((k["cihaz"], k["servis"], k["tur"]) == (cid, servis, tur) and _gecerli(k, simdi) for k in oku())
