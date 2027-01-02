import time
from datetime import date, datetime

from . import araclar, bulgu, kanit_toplama
from .kosu import Kosu

HEDEF = "usb"
YAMA_ESIK_GUN = 365
ANDROID_EN_AZ = 13
IOS_EN_AZ = 17
CEKIRDEK_ANDROID = ("ro.build.version.release", "ro.build.version.security_patch", "ro.crypto.state")


def _adb(seri: str, *arg: str) -> str:
    yol = araclar.bul("adb")
    if not yol:
        return ""
    try:
        r = araclar.calistir([yol, "-s", seri, *arg], zaman_asimi=30)
        return r["stdout"] if r["kod"] == 0 else ""
    except araclar.AracHata:
        return ""


def _idevice(arac: str, *arg: str) -> str:
    yol = araclar.bul(arac)
    if not yol:
        return ""
    try:
        r = araclar.calistir([yol, *arg], zaman_asimi=30)
        return r["stdout"] if r["kod"] == 0 else ""
    except araclar.AracHata:
        return ""


def _getprop_ayristir(metin: str) -> dict:
    d = {}
    for satir in metin.splitlines():
        if "]: [" in satir and satir.startswith("["):
            anahtar, _, deger = satir[1:].partition("]: [")
            d[anahtar] = deger.rstrip("]")
    return d


def _ini_ayristir(metin: str) -> dict:
    d = {}
    for satir in metin.splitlines():
        anahtar, ayrac, deger = satir.partition(": ")
        if ayrac:
            d[anahtar.strip()] = deger.strip()
    return d


def _yama_eski_mi(yama: str, bugun: date | None = None) -> int | None:
    try:
        t = datetime.strptime(yama.strip()[:10], "%Y-%m-%d").date()
    except (ValueError, AttributeError):
        return None
    return ((bugun or date.today()) - t).days


def _ana_surum(s: str) -> int | None:
    try:
        return int(str(s).split(".")[0])
    except (ValueError, IndexError, AttributeError):
        return None


def android_bulgular(cihaz: dict, props: dict, bugun: date | None = None) -> list[dict]:
    seri = cihaz["seri"]
    konum = f"android:{seri}"
    ad = cihaz.get("ad") or props.get("ro.product.model") or seri
    b = []

    def ekle(ciddiyet, kural, baslik, kanit=""):
        b.append(bulgu.yeni("yerlesik", "yapilandirma", ciddiyet, f"{ad}: {baslik}", konum, HEDEF,
                            kural=f"usb-android-{kural}", kanit=kanit))

    if not any(props.get(k) for k in CEKIRDEK_ANDROID):
        ekle("bilgi", "durus-okunamadi",
             "cihaz duruşu okunamadı (getprop boş/eksik döndü) — 'temiz' değil 'bakılamadı'; "
             "cihazın kilidini açıp USB'yi yeniden bağlayıp tekrar deneyin",
             "getprop: çekirdek özellikler yok")
        return b

    surum = props.get("ro.build.version.release", "")
    ana = _ana_surum(surum)
    if ana is not None and ana < ANDROID_EN_AZ:
        ekle("yuksek", "eski-surum", f"Android {surum} güncel değil (güvenlik güncellemesi almıyor olabilir)",
             f"ro.build.version.release={surum}")
    yama = props.get("ro.build.version.security_patch", "")
    gun = _yama_eski_mi(yama, bugun)
    if gun is not None and gun > YAMA_ESIK_GUN:
        ekle("yuksek", "eski-yama", f"Güvenlik yaması {gun} gün eski ({yama})", f"security_patch={yama}")
    durum = props.get("ro.crypto.state", "")
    if durum and durum != "encrypted":
        ekle("yuksek", "sifrelenmemis", f"Cihaz depolaması şifreli değil (ro.crypto.state={durum})",
             f"ro.crypto.state={durum}")
    port = props.get("service.adb.tcp.port", "")
    if port and port not in ("", "-1", "0"):
        ekle("yuksek", "adb-tcp", f"Kablosuz hata ayıklama (ADB over TCP) açık, port {port} — ağdan erişime açık",
             f"service.adb.tcp.port={port}")
    if props.get("_su_var") == "1":
        ekle("orta", "rootlu", "Cihaz rootlu görünüyor (su bulundu); saldırı yüzeyi büyür",
             "shell: su mevcut")
    return b


def ios_bulgular(cihaz: dict, bilgi: dict) -> list[dict]:
    udid = cihaz["seri"]
    konum = f"ios:{udid}"
    ad = cihaz.get("ad") or bilgi.get("DeviceName") or bilgi.get("ProductType") or udid
    b = []

    def ekle(ciddiyet, kural, baslik, kanit=""):
        b.append(bulgu.yeni("yerlesik", "yapilandirma", ciddiyet, f"{ad}: {baslik}", konum, HEDEF,
                            kural=f"usb-ios-{kural}", kanit=kanit))

    if not bilgi.get("ProductVersion"):
        ekle("bilgi", "durus-okunamadi",
             "cihaz duruşu okunamadı (ideviceinfo boş/eksik döndü) — 'temiz' değil 'bakılamadı'; "
             "cihazda 'bu bilgisayara güven' deyip tekrar deneyin",
             "ideviceinfo: ProductVersion yok")
        return b

    surum = bilgi.get("ProductVersion", "")
    ana = _ana_surum(surum)
    if ana is not None and ana < IOS_EN_AZ:
        ekle("yuksek", "eski-surum", f"iOS {surum} güncel değil (güvenlik güncellemesi almıyor olabilir)",
             f"ProductVersion={surum}")
    korumali = bilgi.get("PasswordProtected", "")
    if korumali.lower() == "false":
        ekle("yuksek", "parolasiz", "Cihazda parola/PIN kilidi yok (PasswordProtected=false)",
             "PasswordProtected=false")
    return b


def _android_cihazlar() -> list[dict]:
    yol = araclar.bul("adb")
    if not yol:
        return []
    try:
        r = araclar.calistir([yol, "devices", "-l"], zaman_asimi=20)
    except araclar.AracHata:
        return []
    cihazlar = []
    for satir in r["stdout"].splitlines()[1:]:
        p = satir.split()
        if len(p) < 2:
            continue
        seri, durum = p[0], p[1]
        model = next((x[6:] for x in p[2:] if x.startswith("model:")), "")
        cihazlar.append({"tur": "android", "seri": seri, "ad": model.replace("_", " "),
                         "yetkili": durum == "device", "durum": durum})
    return cihazlar


def _ios_cihazlar() -> list[dict]:
    if not araclar.bul("ideviceinfo"):
        return []
    cihazlar = []
    for udid in _idevice("idevice_id", "-l").split():
        bilgi = _ini_ayristir(_idevice("ideviceinfo", "-u", udid))
        cihazlar.append({"tur": "ios", "seri": udid, "ad": bilgi.get("DeviceName", ""),
                         "yetkili": bool(bilgi), "durum": "device" if bilgi else "unpaired", "_bilgi": bilgi})
    return cihazlar


def bagli_cihazlar() -> list[dict]:
    return _android_cihazlar() + _ios_cihazlar()


def denetle(argv: list[str] | None = None) -> dict:
    kosu = Kosu("usb", HEDEF, argv or ["usb"])
    if not araclar.bul("adb") and not araclar.bul("ideviceinfo"):
        kosu.atla("usb", "ne adb ne ideviceinfo var; kurulum: guvenlik araclar --kur-komutu")
        return kosu.bitir([])
    bas = time.monotonic()
    cihazlar = bagli_cihazlar()
    b, denetlenen = [], 0
    for c in cihazlar:
        if not c["yetkili"]:
            tur = "android:" if c["tur"] == "android" else "ios:"
            b.append(bulgu.yeni("yerlesik", "yapilandirma", "bilgi",
                                f"{c.get('ad') or c['seri']}: cihaz bu bilgisayara güven vermemiş ({c['durum']}); "
                                "duruş denetimi için cihazda 'güven/izin ver'", f"{tur}{c['seri']}", HEDEF,
                                kural="usb-yetkisiz"))
            continue
        if c["tur"] == "android":
            props = _getprop_ayristir(_adb(c["seri"], "shell", "getprop"))
            props["_su_var"] = "1" if _adb(c["seri"], "shell", "which", "su").strip() else "0"
            b += android_bulgular(c, props)
        else:
            b += ios_bulgular(c, c.get("_bilgi") or {})
        denetlenen += 1
    kosu.ek["cihaz_sayisi"] = len(cihazlar)
    kosu.ek["denetlenen"] = denetlenen
    kanitlar = []
    for c in cihazlar:
        if c.get("yetkili") and c["tur"] == "android" and araclar.bul("adb"):
            try:
                kanitlar += kanit_toplama.usb_kanitlari(c["seri"], kosu=kosu.ad)
            except Exception:
                continue
    kosu.ek["kanit"] = [k["id"] for k in kanitlar]
    kosu.tamam("usb", round(time.monotonic() - bas, 2), len(b))
    return kosu.bitir(b)
