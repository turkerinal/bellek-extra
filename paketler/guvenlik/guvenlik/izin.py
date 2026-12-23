"""İzin kararı: bir hedefe gidilebilir mi? Ağa çıkan her adım buradan geçer.

pasif/kesif: kapsam kaydı ya da kayıtlı cihaz yeter.
aktif:       yalnız kayıtlı bir cihazın bildirilmiş web servisi ve o test türü için verilmiş yetki. Kapsam kaydı aktif
             izni vermez.

IP'nin hangi cihaza ait olduğu her karar anında komşu tablosundan okunur; IP el değiştirdiyse izin de düşer.
"""

import json
import threading
import time

from . import araclar, cihaz, kapsam, yetki

TAZELIK_SN = 5.0
_onbellek: dict = {"zaman": None, "tablo": {}}
_kilit = threading.Lock()


def komsular() -> dict[str, str]:
    """ip -j neigh: ip -> mac (FAILED/INCOMPLETE hariç)."""
    if not araclar.bul("ip"):
        return {}
    try:
        r = araclar.calistir(["ip", "-j", "neigh", "show"], zaman_asimi=10)
        liste = json.loads(r["stdout"] or "[]")
    except (araclar.AracHata, ValueError):
        return {}
    sonuc = {}
    for n in liste:
        durum = n.get("state") or []
        if any(s in ("FAILED", "INCOMPLETE") for s in durum):
            continue
        if n.get("dst") and n.get("lladdr"):
            sonuc[n["dst"]] = n["lladdr"].lower()
    return sonuc


def _komsular() -> dict[str, str]:
    """Port yoklaması saniyede çok sayıda karar sorar; tablo birkaç saniye saklanır."""
    with _kilit:
        simdi = time.monotonic()
        if _onbellek["zaman"] is None or simdi - _onbellek["zaman"] > TAZELIK_SN:
            _onbellek.update(tablo=komsular(), zaman=simdi)
        return _onbellek["tablo"]


def _tablo(c: dict) -> dict[str, str]:
    return {} if kapsam.loopback_mi(c) else _komsular()


def ip_cihazi(ip: str) -> dict | None:
    """Özel ağ IP'si şu anda kayıtlı bir cihazınsa kaydı."""
    c = kapsam.hedef_coz(ip)
    if c["tur"] != "ip" or not kapsam.ozel_mi(c):
        return None
    try:
        return cihaz.coz(ip, _tablo(c))
    except cihaz.CihazHata as e:
        raise kapsam.KapsamHata(str(e)) from None


def _servis(url: str) -> tuple[dict, str] | None:
    try:
        return cihaz.url_cihazi(url, _tablo(kapsam.hedef_coz(url)))
    except cihaz.CihazHata as e:
        raise kapsam.KapsamHata(str(e)) from None


def dogrula(hedef: str, seviye: str) -> None:
    """pasif/kesif isteği bu hedefe gidebilir mi? Değilse KapsamHata."""
    try:
        kapsam.dogrula(hedef, seviye)
        return
    except kapsam.KapsamHata:
        c = kapsam.hedef_coz(hedef)
        if seviye != "aktif" and (c["tur"] == "url" and _servis(hedef)
                                  or c.get("ip") is not None and ip_cihazi(str(c["ip"]))):
            return
        raise


def izinli_mi(hedef: str, seviye: str) -> bool:
    try:
        dogrula(hedef, seviye)
        return True
    except kapsam.KapsamHata:
        return False


def host_dogrula(host: str, port: int, seviye: str) -> None:
    """Port düzeyindeki bağlantı (TCP, TLS): host kaydı, o porttaki URL kaydı ya da cihaz servisi yeter."""
    try:
        dogrula(host, seviye)
    except kapsam.KapsamHata:
        if kapsam.host_kapsamda(host, port, seviye):
            return
        for k in _cihazlar():
            if k["kimlik"] == {"tur": "alan", "deger": host.lower().rstrip(".")} and any(
                    kapsam.hedef_coz(s)["port"] == int(port) for s in k["servisler"]):
                return
        raise


def _cihazlar() -> list[dict]:
    try:
        return cihaz.oku()
    except cihaz.CihazHata as e:
        raise kapsam.KapsamHata(str(e)) from None


def aktif_dogrula(url: str, tur: str | None = None) -> list[str]:
    """URL için geçerli aktif test türleri; hiç yoksa ya da istenen `tur` yoksa KapsamHata."""
    bulunan = _servis(url)
    if bulunan is None:
        raise kapsam.KapsamHata(f"aktif test yalnız kayıtlı bir cihazın bildirilmiş web servisinde yapılır: {url}. "
                                "Önce kullanıcıyla: guvenlik cihaz ekle <ad> --sinif sunucu ... --servis <url>")
    kayit, servis = bulunan
    if kayit["sinif"] not in yetki.IZINLI_SINIFLAR:
        raise kapsam.KapsamHata(f"{kayit['ad']} ({kayit['sinif']}) aktif teste kapalı")
    try:
        turler = [t for t in yetki.TURLER if yetki.var_mi(kayit["id"], servis, t)]
    except yetki.YetkiHata as e:
        raise kapsam.KapsamHata(str(e)) from None
    if not turler or (tur is not None and tur not in turler):
        raise kapsam.KapsamHata(f"{servis} için {tur or 'aktif test'} yetkisi yok. Bir kez kullanıcı onayıyla: "
                                f"guvenlik yetki ver {kayit['id']} --tur {tur or 'web-tarama'} --servis {servis}")
    return turler


def tara_hedefleri(host: str | None = None, ad: str | None = None) -> list[tuple[str, dict]]:
    """Port taramasının hedefleri: yalnız kayıtlı cihazların şu anki IPv4 adresleri. Dönüş: [(ip, kayıt)]."""
    if host:
        k = ip_cihazi(host)
        if k is None:
            raise kapsam.KapsamHata(f"{host} şu anda kayıtlı bir cihaza ait değil. `guvenlik ag kesfet` ile bakın; "
                                    "sizinse: guvenlik cihaz ekle <ad> --sinif <sınıf> --ip " + host)
        return [(str(kapsam.hedef_coz(host)["ip"]), k)]
    if ad:
        k = _bul(ad)
        if k is None:
            raise kapsam.KapsamHata(f"kayıtlı cihaz yok: {ad}")
        kayitlar = [k]
    else:
        kayitlar = [k for k in _cihazlar() if k["kimlik"]["tur"] == "mac"]
    tablo = _komsular()
    hedefler = []
    for k in kayitlar:
        for ip in cihaz.guncel_ip(k, tablo):
            c = kapsam.hedef_coz(ip)
            if c["ip"].version == 4 and kapsam.ozel_mi(c):
                hedefler.append((ip, k))
    if not hedefler:
        raise kapsam.KapsamHata("taranacak kayıtlı cihaz ağda görünmüyor: önce `guvenlik ag kesfet`, sonra "
                                "`guvenlik cihaz ekle`")
    return hedefler


def _bul(ad: str) -> dict | None:
    try:
        return cihaz.bul(ad)
    except cihaz.CihazHata as e:
        raise kapsam.KapsamHata(str(e)) from None
