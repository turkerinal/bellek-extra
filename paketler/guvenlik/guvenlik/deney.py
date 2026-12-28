"""Deterministik enjeksiyon oracle'ları: sınırlı, GET, kapsam bekçisinden geçen denemeler.

Bu modül dış araç (sqlmap vb.) çağırmaz; yalnız sabit, zararsız yükleri `bekci.http_istek` üzerinden dener.
Veri değiştiren yöntem yoktur, yönlendirme izlenmez, istek sayısı sabitlerle sınırlıdır. Kanıt metnine yalnız
yöntem, hedef URL, yük, durum ve temizlenmiş gövde parçası girer; bilinen belirteçler maskelenir.
"""

import html
import http.client
import re
import time
from urllib.parse import quote, unquote, urlsplit, urlunsplit

from . import bekci, bulgu, izin, temiz

SINIR_DENEME = 16
SINIR_ZAMANLAMA = 12
SINIR_TOPLU = 25

_ISTEK_AZAMI = 200 * 1024
_KANIT_GOVDE_AZAMI = 2048

_SQL_IMZALARI = (
    "sql syntax", "syntax error", "mysql", "postgresql", "ora-", "sqlite",
    "unclosed quotation", "quoted string not properly terminated", "mariadb", "jdbc", "odbc",
)

_PARAMETRE_DESENI = re.compile(r"^[A-Za-z0-9_.\[\]-]{1,64}$")
_SAYISAL = re.compile(r"-?\d+(?:\.\d+)?")


class DeneyHata(ValueError):
    """Geçersiz parametre adı, eksik parametre ya da hatalı deneme girdisi."""


class _AgHatasi(Exception):
    """İç kullanım: `_istek` sonucu None olduğunda yalnız akış denetimi için."""


def _url_deger(url: str, parametre: str) -> str | None:
    """Query'de `parametre` varsa ilk değerini (çözülmüş hâlde) döner; yoksa None."""
    sorgu = urlsplit(url).query
    if not sorgu:
        return None
    for parca in sorgu.split("&"):
        if parca == "":
            continue
        ad, ayrac, deger = parca.partition("=")
        if unquote(ad.replace("+", " ")) == parametre:
            return unquote(deger.replace("+", " ")) if ayrac else ""
    return None


def _url_kur(url: str, parametre: str, deger: str) -> str:
    """Diğer sorgu parametrelerini korur; hedef parametreyi `quote` ile değiştirir, `#` parçasını atar."""
    p = urlsplit(url)
    parcalar = []
    bulundu = False
    if p.query:
        for parca in p.query.split("&"):
            if parca == "":
                continue
            ad, _, _ = parca.partition("=")
            if unquote(ad.replace("+", " ")) == parametre:
                if not bulundu:
                    parcalar.append(f"{quote(parametre, safe='')}={quote(deger, safe='')}")
                    bulundu = True
                # aynı adın yinelenen kopyaları düşürülür: hedef tek değer taşısın
                continue
            parcalar.append(parca)
    if not bulundu:
        parcalar.append(f"{quote(parametre, safe='')}={quote(deger, safe='')}")
    return urlunsplit((p.scheme, p.netloc, p.path, "&".join(parcalar), ""))


def _parametre_denetle(parametre) -> str:
    if not isinstance(parametre, str) or not _PARAMETRE_DESENI.fullmatch(parametre):
        raise DeneyHata(f"geçersiz parametre adı: {parametre!r}")
    return parametre


def _istek(url: str, zaman_asimi: float, yontem: str = "GET", basliklar: dict | None = None) -> dict | None:
    """`bekci.http_istek` sarmalı; yanıtı sade özet sözlüğe indirger, ağ hatalarında None döner."""
    bas = time.monotonic()
    try:
        yanit = bekci.http_istek(url, seviye="aktif", yontem=yontem, basliklar=basliklar,
                                 zaman=zaman_asimi, azami_govde=_ISTEK_AZAMI)
    except (OSError, http.client.HTTPException):
        return None
    sure = time.monotonic() - bas
    ham = yanit.get("govde", b"")
    if isinstance(ham, str):
        ham = ham.encode("utf-8", "replace")
    if not isinstance(ham, (bytes, bytearray)):
        ham = bytes(ham or b"")
    ham = bytes(ham)[:_ISTEK_AZAMI]
    cevher = yanit.get("basliklar") or []
    if isinstance(cevher, dict):
        cevher = list(cevher.items())
    baslik_metni = " ".join(f"{k}: {v}" for k, v in cevher)
    try:
        durum = int(yanit.get("durum"))
    except (TypeError, ValueError):
        durum = 0
    return {
        "durum": durum,
        "basliklar": baslik_metni,
        "govde": ham.decode("utf-8", "replace"),
        "boyut": len(ham),
        "sure": sure,
    }


def _temiz_kanit_govde(govde) -> str:
    """Kanıt için gövde: önce bilinen sırlar, sonra kaçış/control temizliği, sonra yeniden sır maskeleme."""
    ham = str(govde or "")[:_KANIT_GOVDE_AZAMI]
    return bulgu.bilinen_sirlari_maskele(temiz.metin(bulgu.bilinen_sirlari_maskele(ham)))


def _ozet(yanit: dict | None) -> tuple:
    if yanit is None:
        return (None, None, None)
    return (yanit["durum"], yanit["boyut"], yanit["govde"])


def _temel_kararli(a: dict | None, b: dict | None) -> bool:
    if a is None or b is None:
        return False
    return _ozet(a) == _ozet(b)


def _kanit_paketi(url: str, payload: str, yanit: dict, arac: str, aciklama: str, ozet: str,
                  ek: str = "") -> dict:
    govde_temiz = _temiz_kanit_govde(yanit.get("govde", ""))
    satirlar = [
        "yontem: GET",
        f"url: {temiz.metin(url, 2000)}",
        f"yuk: {temiz.metin(payload, 500)}",
        f"durum: {yanit.get('durum')}",
    ]
    if ek:
        satirlar.append(ek)
    satirlar.append("govde:")
    satirlar.append(govde_temiz)
    icerik = "\n".join(satirlar).encode("utf-8", "replace")
    return {
        "tur": "web-enjeksiyon",
        "hedef": url,
        "aciklama": temiz.metin(aciklama, 300),
        "ozet": temiz.metin(ozet, 300),
        "arac": arac,
        "dosyalar": [("istek-yanit.txt", icerik, "text/plain")],
    }


def _sql_imzasi(yanit: dict, temel: dict | None = None) -> bool:
    metin = (yanit.get("govde", "") + " " + yanit.get("basliklar", "")).casefold()
    temel_metin = ((temel.get("govde", "") + " " + temel.get("basliklar", "")).casefold()) if temel else ""
    return any(imza in metin and imza not in temel_metin for imza in _SQL_IMZALARI)


def _kacisli_bicimler(deger: str) -> list[str]:
    bicimler = [deger, html.escape(deger), html.escape(deger, quote=False)]
    ekler = [
        deger.replace("'", "&#39;").replace('"', "&quot;"),
        deger.replace("'", "&#x27;").replace('"', "&quot;"),
        deger.replace("'", "&apos;").replace('"', "&quot;"),
        deger.replace("'", "&#39;").replace('"', "&#34;"),
        deger.replace("'", "&#x27;").replace('"', "&#34;"),
    ]
    for b in ekler:
        if b not in bicimler:
            bicimler.append(b)
    return bicimler


def _yansidi_mi(govde: str, deger: str) -> bool:
    return any(b and b in govde for b in _kacisli_bicimler(deger))


def _yalniz_yansima(govde: str, temel_govde: str, payload: str, deger: str) -> bool:
    """Gövde yalnızca temel gövdeye yükün yansıması eklenmiş hâli mi? Öyleyse fark sayılmaz."""
    for bicim in _kacisli_bicimler(payload):
        if bicim and bicim in govde:
            for yeni in (deger, ""):
                if govde.replace(bicim, yeni) == temel_govde:
                    return True
    return False


def _fark_denetle(temel: dict, yanit: dict, payload: str, deger: str) -> bool:
    if yanit["durum"] != temel["durum"]:
        return True
    if _yalniz_yansima(yanit["govde"], temel["govde"], payload, deger):
        return False
    temel_boyut = temel["boyut"]
    if temel_boyut == 0:
        return yanit["boyut"] > 0
    return abs(yanit["boyut"] - temel_boyut) > 0.4 * temel_boyut


def _sonuc(sonuc: str, url: str, parametre: str, denenen: int, not_: str,
           bulgu_: dict | None = None, kanit=None) -> dict:
    return {
        "sonuc": sonuc,
        "url": url,
        "parametre": parametre,
        "denenen": denenen,
        "not": not_,
        "bulgu": bulgu_,
        "kanit": kanit,
    }


def _sql_yukleri(deger: str) -> list[str]:
    yukler = [deger + "'", deger + "'-- -"]
    if _SAYISAL.fullmatch(deger.strip()):
        yukler.extend([deger + "-", deger + "-0"])
    yukler.extend([deger + '"', deger + '""'])
    return yukler


def sqli_dene(url: str, parametre: str, zaman_asimi: float = 5.0, en_cok: int = SINIR_DENEME) -> dict:
    """Deterministik, zararsız SQLi hata/fark oracle'ı. `kanitlandi`, `yok` ya da `belirsiz` döner."""
    izin.aktif_dogrula(url, "web-enjeksiyon")
    _parametre_denetle(parametre)
    deger = _url_deger(url, parametre)
    if deger is None:
        raise DeneyHata(f"parametre bulunamadı: {parametre}")

    temel_url = _url_kur(url, parametre, deger)
    ilk = _istek(temel_url, zaman_asimi)
    ikinci = _istek(temel_url, zaman_asimi)
    if ilk is None or ikinci is None:
        return _sonuc("belirsiz", url, parametre, 0, "temel istek başarısız (ağ hatası)")
    if not _temel_kararli(ilk, ikinci):
        return _sonuc("belirsiz", url, parametre, 0, "temel yanıt kararsız")

    yukler = _sql_yukleri(deger)
    denenen = 0
    ag_hatasi = False
    for payload in yukler:
        if denenen >= max(0, int(en_cok)):
            break
        hedef = _url_kur(url, parametre, payload)
        yanit = _istek(hedef, zaman_asimi)
        denenen += 1
        if yanit is None:
            ag_hatasi = True
            continue
        if _sql_imzasi(yanit, ilk):
            aciklama = f"{url}?{parametre} parametresinde SQL hata imzası görüldü"
            kanit_metni = _temiz_kanit_govde(yanit["govde"])[:500]
            bulgu_ = {
                "baslik": "SQL enjeksiyonu (hata imzası)",
                "aciklama": aciklama,
                "kanit_metni": kanit_metni,
            }
            kanit = _kanit_paketi(url, payload, yanit, "yerlesik-oracle",
                                  f"{parametre} parametresinde SQL hata imzası", "SQLi hata imzası")
            return _sonuc("kanitlandi", hedef, parametre, denenen, "SQL hata imzası", bulgu_, kanit)
        if _fark_denetle(ilk, yanit, payload, deger):
            # ikinci temel istekle doğrula: temel kararsızsa sonuç belirsiz kalır
            dogrulama = _istek(temel_url, zaman_asimi)
            if dogrulama is None:
                ag_hatasi = True
                continue
            if not _temel_kararli(ilk, dogrulama):
                return _sonuc("belirsiz", url, parametre, denenen, "temel yanıt kararsız")
            aciklama = f"{url}?{parametre} parametresinde kontrollü yanıt farkı (SQLi işareti)"
            kanit_metni = _temiz_kanit_govde(yanit["govde"])[:500]
            bulgu_ = {
                "baslik": "SQL enjeksiyonu (kontrollü yanıt farkı)",
                "aciklama": aciklama,
                "kanit_metni": kanit_metni,
            }
            kanit = _kanit_paketi(url, payload, yanit, "yerlesik-oracle",
                                  f"{parametre} parametresinde kontrollü yanıt farkı", "SQLi kontrollü fark")
            return _sonuc("kanitlandi", hedef, parametre, denenen, "kontrollü yanıt farkı", bulgu_, kanit)
    if ag_hatasi:
        return _sonuc("belirsiz", url, parametre, denenen, "bazı istekler ağ hatasıyla düştü")
    not_ = "en_cok sınırına ulaşıldı" if denenen < len(yukler) else "SQLi işareti yok"
    return _sonuc("yok", url, parametre, denenen, not_)


def _zamanlama_yukleri(gecikme: float) -> list[tuple[str, str, str]]:
    """(gecikmeli, kontrol, etiket) üçlüleri."""
    d = f"{gecikme:g}" if isinstance(gecikme, (int, float)) else str(gecikme)
    return [
        (f"' AND SLEEP({d})-- -", "' AND SLEEP(0)-- -", "sleep"),
        (f"'; SELECT pg_sleep({d})-- -", "'; SELECT pg_sleep(0)-- -", "pg_sleep"),
        (f"1' AND (SELECT {d} FROM pg_sleep({d}))-- -",
         "1' AND (SELECT 0 FROM pg_sleep(0))-- -", "pg_sleep-alt"),
        (f"; sleep {d} #", "; sleep 0 #", "sleep-kabuk"),
    ]


def _sure_olc(hedef: str, zaman_asimi: float, saat) -> tuple[dict | None, float]:
    bas = saat()
    yanit = _istek(hedef, zaman_asimi)
    return yanit, saat() - bas


def zamanlama_dene(url: str, parametre: str, gecikme: float = 1.0, zaman_asimi: float = 8.0,
                   saat=None, en_cok: int = SINIR_ZAMANLAMA) -> dict:
    """Kör/zaman tabanlı enjeksiyon oracle'ı; `saat` verilirse sahte saat kullanılır."""
    izin.aktif_dogrula(url, "web-enjeksiyon")
    _parametre_denetle(parametre)
    deger = _url_deger(url, parametre)
    if deger is None:
        raise DeneyHata(f"parametre bulunamadı: {parametre}")
    saat = saat or time.monotonic
    butce = max(0, int(en_cok))
    cagri = 0

    temel_url = _url_kur(url, parametre, deger)
    b1_yanit, b1_sure = _sure_olc(temel_url, zaman_asimi, saat)
    cagri += 1
    if b1_yanit is None:
        return _sonuc("belirsiz", url, parametre, 0, "temel istek başarısız (ağ hatası)")
    b2_yanit, b2_sure = (None, b1_sure)
    if cagri < butce:
        b2_yanit, b2_sure = _sure_olc(temel_url, zaman_asimi, saat)
        cagri += 1
        if b2_yanit is None:
            return _sonuc("belirsiz", url, parametre, 0, "temel istek başarısız (ağ hatası)")
        if not _temel_kararli(b1_yanit, b2_yanit) or abs(b2_sure - b1_sure) > 0.5 * max(gecikme, 0.1):
            return _sonuc("belirsiz", url, parametre, 0, "temel yanıt kararsız")
    temel_yanit = b1_yanit
    temel_sure = (b1_sure + b2_sure) / 2 if b2_yanit is not None else b1_sure
    esik = max(0.6 * gecikme, 0.05)

    denenen = 0
    ag_hatasi = False
    for gecikmeli, kontrol, etiket in _zamanlama_yukleri(gecikme):
        if cagri + 2 > butce:
            break
        g_url = _url_kur(url, parametre, gecikmeli)
        g_yanit, g_sure = _sure_olc(g_url, zaman_asimi, saat)
        cagri += 1
        denenen += 1
        if g_yanit is None:
            ag_hatasi = True
            continue
        k_url = _url_kur(url, parametre, kontrol)
        k_yanit, k_sure = _sure_olc(k_url, zaman_asimi, saat)
        cagri += 1
        denenen += 1
        if k_yanit is None:
            ag_hatasi = True
            continue
        if g_sure > temel_sure + esik and k_sure <= temel_sure + esik:
            aciklama = (f"{url}?{parametre} parametresinde zamanlama yükü yanıtı geciktirdi "
                        f"({g_sure:.2f}s, kontrol {k_sure:.2f}s)")
            bulgu_ = {
                "baslik": "Zaman tabanlı SQL enjeksiyonu",
                "aciklama": aciklama,
                "kanit_metni": temiz.metin(f"yuk={gecikmeli} sure={g_sure:.3f} kontrol_sure={k_sure:.3f}", 500),
            }
            kanit = _kanit_paketi(url, gecikmeli, g_yanit, "yerlesik-oracle-zaman",
                                  f"{parametre} parametresinde zamanlama gecikmesi ({etiket})",
                                  "zaman tabanlı SQLi", ek=f"sure: {g_sure:.3f}")
            return _sonuc("kanitlandi", g_url, parametre, denenen, "zamanlama gecikmesi", bulgu_, kanit)
    if ag_hatasi:
        return _sonuc("belirsiz", url, parametre, denenen, "bazı istekler ağ hatasıyla düştü")
    return _sonuc("yok", url, parametre, denenen, "zamanlama gecikmesi yok")


def batch_probe(url: str, parametre: str, degerler=("{{7*7}}", "${7*7}", "<x>", "\"'"),
                zaman_asimi: float = 5.0) -> dict:
    """Sabit değer listesini dener; yalnız durum/boyut/yansıma ölçer, bulgu üretmez."""
    izin.aktif_dogrula(url, "web-enjeksiyon")
    _parametre_denetle(parametre)
    if _url_deger(url, parametre) is None:
        raise DeneyHata(f"parametre bulunamadı: {parametre}")
    try:
        liste = list(degerler)
    except TypeError:
        raise DeneyHata("degerler bir dizi olmalı") from None
    for d in liste:
        if not isinstance(d, str):
            raise DeneyHata("degerler yalnız str içermeli")
    liste = liste[:SINIR_TOPLU]
    sonuclar = []
    for deger in liste:
        hedef = _url_kur(url, parametre, deger)
        yanit = _istek(hedef, zaman_asimi)
        if yanit is None:
            sonuclar.append({"deger": deger, "durum": None, "boyut": 0, "yansidi": False})
            continue
        sonuclar.append({
            "deger": deger,
            "durum": yanit["durum"],
            "boyut": yanit["boyut"],
            "yansidi": _yansidi_mi(yanit["govde"], deger),
        })
    return {"url": url, "parametre": parametre, "denenen": len(sonuclar), "sonuclar": sonuclar}


def kanit_yuku(sonuc: dict) -> dict | None:
    """Sonuç sözlüğündeki kanıt yükünü döner; yoksa None."""
    if not isinstance(sonuc, dict):
        return None
    return sonuc.get("kanit")
