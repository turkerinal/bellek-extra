import ipaddress
import json
import socket
import threading
import time

from . import araclar, cihaz, kapsam, yetki

TAZELIK_SN = 5.0
_onbellek: dict = {"zaman": None, "tablo": {}, "gecit": frozenset()}
_kilit = threading.Lock()


def komsular() -> dict[str, str]:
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


def _gecitler() -> set[str]:
    ipler = set()
    for surum in ("-4", "-6"):
        try:
            r = araclar.calistir(["ip", surum, "-j", "route", "show", "default"], zaman_asimi=10)
            for y in json.loads(r["stdout"] or "[]"):
                ipler |= {h.get("gateway") for h in [y, *(y.get("nexthops") or [])]}
        except (araclar.AracHata, ValueError, AttributeError):
            continue
    return ipler - {None}


def cikis_noktasi_mi(kimlik: dict) -> bool:
    if kimlik["tur"] != "mac":
        return False
    tablo = _komsular()
    macler = {tablo.get(ip) for ip in _onbellek["gecit"]} - {None}
    if not macler:
        raise kapsam.KapsamHata("ağın çıkış noktası (modem) belirlenemedi; cihazın o olmadığı doğrulanamıyor. Ağ "
                                "bağlantısını denetleyip yeniden deneyin")
    return kimlik["deger"] in macler


def ekleme_denetle(kayit: dict) -> str | None:
    if kayit["sinif"] in yetki.IZINLI_SINIFLAR and cikis_noktasi_mi(kayit["kimlik"]):
        raise kapsam.KapsamHata("bu cihaz ağınızın çıkış noktası (modem/yönlendirici); --sinif modem ile ekleyin")
    if kayit["kimlik"]["tur"] != "mac":
        return None
    return next(iter(cihaz.guncel_ip(kayit, _komsular())), None)


def _genel_ip_mi(ip) -> bool:
    gomulu = None
    if ip.version == 6:
        gomulu = ip.ipv4_mapped or ip.sixtofour
        if ip in ipaddress.ip_network("64:ff9b::/96"):
            gomulu = ipaddress.ip_address(int(ip) & 0xFFFFFFFF)
    return ip.is_global and not ip.is_multicast and (gomulu is None or _genel_ip_mi(gomulu))


def _genel_adres_mi(alan: str) -> bool:
    try:
        adresler = {x[4][0].split("%")[0] for x in socket.getaddrinfo(alan, None, type=socket.SOCK_STREAM)}
    except (OSError, UnicodeError):
        return False
    return bool(adresler) and all(_genel_ip_mi(ipaddress.ip_address(a)) for a in adresler)


def _komsular() -> dict[str, str]:
    with _kilit:
        simdi = time.monotonic()
        if _onbellek["zaman"] is None or simdi - _onbellek["zaman"] > TAZELIK_SN:
            _onbellek.update(tablo=komsular(), gecit=_gecitler() if araclar.bul("ip") else frozenset(), zaman=simdi)
        return _onbellek["tablo"]


def _tablo(c: dict) -> dict[str, str]:
    return {} if kapsam.loopback_mi(c) else _komsular()


def ip_cihazi(ip: str) -> dict | None:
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
    if kapsam.hedef_coz(hedef)["tur"] == "dizin":
        raise kapsam.KapsamHata(f"ağ hedefi değil: {hedef}")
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
    bulunan = _servis(url)
    if bulunan is None:
        raise kapsam.KapsamHata(f"aktif test yalnız kayıtlı bir cihazın bildirilmiş web servisinde yapılır: {url}. "
                                "Önce kullanıcıyla: guvenlik cihaz ekle <ad> --sinif sunucu ... --servis <url> "
                                "(cihaz servissiz kayıtlıysa önce: guvenlik cihaz sil <ad>)")
    kayit, servis = bulunan
    if kayit["sinif"] not in yetki.IZINLI_SINIFLAR:
        raise kapsam.KapsamHata(f"{kayit['ad']} ({kayit['sinif']}) aktif teste kapalı")
    if cikis_noktasi_mi(kayit["kimlik"]):
        raise kapsam.KapsamHata(f"{kayit['ad']} ağınızın çıkış noktası (modem/yönlendirici): aktif teste kapalı")
    if kayit["kimlik"]["tur"] == "alan" and not _genel_adres_mi(kayit["kimlik"]["deger"]):
        raise kapsam.KapsamHata(f"{kayit['kimlik']['deger']} çözülemedi ya da özel ağ adresine çözülüyor: aktif test "
                                "yapılmaz. Ev ağındaki sunucuyu MAC adresiyle kaydedin.")
    try:
        turler = [t for t in yetki.TURLER if yetki.var_mi(kayit["id"], servis, t)]
    except yetki.YetkiHata as e:
        raise kapsam.KapsamHata(str(e)) from None
    if not turler or (tur is not None and tur not in turler):
        raise kapsam.KapsamHata(f"{servis} için {tur or 'aktif test'} yetkisi yok. Bir kez kullanıcı onayıyla: "
                                f"guvenlik yetki ver {kayit['id']} --tur {tur or 'web-tarama'} --servis {servis}")
    return turler


def servis_hedefi(servis: str, tur: str) -> tuple[dict, str, str, int]:
    if tur not in yetki.TURLER:
        raise kapsam.KapsamHata(f"bilinmeyen yetki türü: {tur}")
    try:
        bulunan = cihaz.servis_cihazi(servis, _komsular())
    except cihaz.CihazHata as e:
        raise kapsam.KapsamHata(str(e)) from None
    if bulunan is None:
        raise kapsam.KapsamHata(f"{servis} kayıtlı bir cihazın bildirilmiş servisi değil. Önce cihazı ve servisi "
                                "kaydedin: guvenlik cihaz ekle <ad> --sinif ... --servis <servis>")
    kayit, norm, host, port = bulunan
    if kayit["kimlik"]["tur"] == "alan" and not _genel_adres_mi(kayit["kimlik"]["deger"]):
        raise kapsam.KapsamHata(f"{kayit['kimlik']['deger']} çözülemedi ya da özel ağ adresine çözülüyor")
    if kayit["kimlik"]["tur"] == "mac" and not host:
        raise kapsam.KapsamHata(f"{kayit['ad']} şu anda ağda bulunamadı (IP çözülemedi)")
    try:
        gecerli = yetki.var_mi(kayit["id"], norm, tur)
        kalan = yetki.kalan_sn(kayit["id"], norm, tur) if gecerli else None
    except yetki.YetkiHata as e:
        raise kapsam.KapsamHata(str(e)) from None
    if not gecerli:
        raise kapsam.KapsamHata(f"{norm} için {tur} yetkisi yok ya da süresi doldu. Bir kez kullanıcı onayıyla: "
                                f"guvenlik yetki ver {kayit['id']} --tur {tur} --servis {servis}")
    if kalan is not None and kalan <= 0:
        raise kapsam.KapsamHata(f"{tur} yetkisinin süresi doldu")
    return kayit, norm, host, port


def servis_kalan_sn(servis: str, tur: str) -> float | None:
    bulunan = cihaz.servis_cihazi(servis, _komsular())
    if bulunan is None:
        return 0.0
    kayit, norm, _host, _port = bulunan
    try:
        return yetki.kalan_sn(kayit["id"], norm, tur)
    except yetki.YetkiHata as e:
        raise kapsam.KapsamHata(str(e)) from None


def gecit_macleri() -> set:
    tablo = _komsular()
    return {tablo.get(ip) for ip in _onbellek["gecit"]} - {None}


def oto_aktif_dogrula(url: str) -> list[str]:
    if not yetki.oto_gecerli(gecit_macleri()):
        raise kapsam.KapsamHata("guvenlik ev otomatik yetkisi yok ya da bu ağda geçerli değil (ev ağında değilsiniz?)")
    c = kapsam.hedef_coz(url)
    ip = c.get("ip")
    if c["tur"] != "url" or ip is None or not kapsam.ozel_mi(c):
        raise kapsam.KapsamHata(f"otomatik aktif test yalnız ev ağındaki bir cihazın özel IP'li web portunda olur: {url}")
    kayit = cihaz.coz("127.0.0.1", {}) if kapsam.loopback_mi(c) else ip_cihazi(str(ip))
    if kayit is None:
        raise kapsam.KapsamHata(f"{url} şu anda kayıtlı bir cihaza ait değil")
    return list(yetki.TURLER)


def kalan_sn(url: str, tur: str) -> float | None:
    bulunan = _servis(url)
    try:
        return yetki.kalan_sn(bulunan[0]["id"], bulunan[1], tur) if bulunan else 0.0
    except yetki.YetkiHata as e:
        raise kapsam.KapsamHata(str(e)) from None


def tara_hedefleri(host: str | None = None, ad: str | None = None) -> list[tuple[str, dict]]:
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
    if not hedefler and not ad and any(k["kimlik"]["tur"] == "yerel" for k in _cihazlar()):
        raise kapsam.KapsamHata("ağda görünen kayıtlı cihaz yok. Bu makine için: guvenlik yerel, ya da "
                                "guvenlik ag tara --cihaz <ad>")
    if not hedefler:
        raise kapsam.KapsamHata("taranacak kayıtlı cihaz ağda görünmüyor: önce `guvenlik ag kesfet`, sonra "
                                "`guvenlik cihaz ekle`")
    return hedefler


def _bul(ad: str) -> dict | None:
    try:
        return cihaz.bul(ad)
    except cihaz.CihazHata as e:
        raise kapsam.KapsamHata(str(e)) from None
