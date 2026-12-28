"""İki koşuyu karşılaştırır: eski bir bulgu yeni koşuda görülmediyse gerçekten düzelmiş mi?

Yalnız bulguyu bulan denetim, aynı hedefte aynı yere yeniden baktıysa "düzeldi" denebilir. Araç atlandıysa, hata
verdiyse, yetki daraldıysa, cihaz ya da sunucu yanıt vermediyse bulgu açık kalır. `yeniden` ve genel rapor aynı kuralı
kullanır.
"""

import re
from pathlib import Path

from . import araclar, bulgu, kod, yetki

YERLESIK_ADIM = {"kod": "yerlesik-sir", "web": "yerlesik-web"}
ARAC_YETKISI = {"zaproxy": "riskli"}


def _ek(bilgi: dict) -> dict:
    return bilgi.get("ek") or {}


def _tamamlanan(bilgi: dict) -> set[str]:
    adimlar = bilgi.get("adimlar") or []
    return {a["ad"] for a in adimlar if a["durum"] == "tamam"} - {a["ad"] for a in adimlar if a["durum"] == "hata"}


def _yetkiler(bilgi: dict) -> set[str]:
    ek = _ek(bilgi)
    if ek.get("seviye") == "aktif" and "yetkiler" not in ek:  # 0.2 aktif koşusu bütün saldırgan araçları çalıştırırdı
        return set(yetki.TURLER)
    return set(filter(None, str(ek.get("yetkiler") or "").split(", ")))


def _parametre(bilgi: dict) -> str | None:
    komut = bilgi.get("komut") or []
    for i, a in enumerate(komut):
        if a == "--parametre" and i + 1 < len(komut):
            return komut[i + 1]
        if isinstance(a, str) and a.startswith("--parametre="):
            return a.split("=", 1)[1]
    return None


def _ag(eski: dict, yeni: dict, b: dict, tamam: set[str], yeni_ip: str | None = None) -> bool:
    """`yeni_ip`: cihazın yeni koşudaki adresi, eskisinden farklıysa."""
    ip, _, port = b["konum"].rpartition(":")
    yeni_ip = yeni_ip or ip
    es, ys = (_ek(x).get("taranan") or {} for x in (eski, yeni))
    # `taranan`: ip -> cihaz numarası; yalnız yanıt veren cihazlar. IP başka cihaza geçtiyse numara tutmaz.
    if not port.isdigit() or yeni_ip not in ys or ys[yeni_ip] != es.get(ip) or f"{yeni_ip}:{port}" in (
            _ek(yeni).get("yanitsiz_panel") or []):
        return False
    # Zayıf ayar denetimi cihaz başına başarısız olabilir; port taramasının bitmesi onun baktığını göstermez.
    if b.get("adim") == "zayif-ayar" and yeni_ip not in (_ek(yeni).get("zayif_bakilan") or []):
        return False
    if b.get("adim") == "loopback-ayrimi" and not _ek(yeni).get("loopback_ayrimi"):  # portu yalnız ss gösterir
        return False
    # nmap ile yerleşik tarama farklı portlara bakar ve servisleri farklı tanır.
    if not any(ad in tamam and any(a["ad"] == ad and a["durum"] != "atlandi" for a in eski.get("adimlar") or [])
               for ad in ("nmap", "yerlesik-port")):
        return False
    return "--derin" in (yeni.get("komut") or []) or "--derin" not in (eski.get("komut") or [])


def _tasindi(eski: dict, yeni: dict, yeni_liste: list[dict], b: dict) -> bool:
    """Cihaz `yeni` koşuda başka bir IP'deyse eski IP'li bulgu orada görüldü mü ya da yerine bakıldı mı?"""
    ip, _, port = b["konum"].rpartition(":")
    es, ys = (_ek(x).get("taranan") or {} for x in (eski, yeni))
    k = es.get(ip)
    yeniler = [i for i, x in ys.items() if x == k]
    # Aynı anda iki IP taşıyan cihazda görünmeyen IP taşınmış sayılmaz.
    if k is None or ip in yeniler or len(yeniler) != 1 or list(es.values()).count(k) != 1:
        return False
    return cihaza_bakildi(eski, yeni, b, yeniler[0]) or any(
        x["konum"] == f"{yeniler[0]}:{port}" and x.get("kural") == b.get("kural") for x in yeni_liste)


def cihaza_bakildi(eski: dict, yeni: dict, b: dict, yeni_ip: str) -> bool:
    """`ag fark` için: koşuların hedef seçimi ve cihazın IP'si farklı olsa da aynı cihazın aynı portuna bakıldı mı?"""
    return _ag(eski, yeni, b, _tamamlanan(yeni), yeni_ip)


def _web(eski: dict, yeni: dict, b: dict, arac: str) -> bool:
    ek = _ek(yeni)
    # Ulaşılamayan ya da 5xx veren sunucuda hiçbir aracın "bulgu yok" demesi anlamlı değildir.
    if "yerlesik-web" not in _tamamlanan(yeni) or not ek.get("istenen") or ek.get("http_durum", 599) >= 500:
        return False
    if arac == "yerlesik-web" and "://" in b["konum"] and b["konum"] not in ek["istenen"]:
        return False
    if arac == "sqlmap" and _parametre(yeni) != _parametre(eski):
        return False
    tur = ARAC_YETKISI.get(arac)
    return tur not in _yetkiler(eski) or tur in _yetkiler(yeni)


def _lynis_bakilamadi(yeni: dict, b: dict) -> bool:
    """Test profille atlandı ya da yönetici izni olmadığı için bakılamadı; lynis'in sürüm sorgusu da kapalıdır."""
    kural, liste = str(b.get("kural") or ""), _ek(yeni).get("lynis_bakilamayan") or []
    return kural.split("|")[0] in liste or bool(liste) and kural.startswith("LYNIS|Version of Lynis")


def yanlis_uyari(eski: dict, yeni: dict, b: dict) -> str | None:
    """0.3 koşusunun, yeni koşunun yanlış uyarı diye ayıkladığı AUTH-9228 bulgusunda neden; değilse None.

    0.4 koşuları bu uyarıyı zaten ayıklar; onlarda (`root` alanı var) duran AUTH-9228 gerçek bulgudur.
    """
    if (yeni.get("tur"), eski.get("tur"), yeni.get("hedef")) != ("yerel", "yerel", eski.get("hedef")) \
            or b.get("arac") != "lynis" or "root" in _ek(eski):
        return None
    test = str(b.get("kural") or "").split("|")[0]
    return next((a["neden"] for a in _ek(yeni).get("ayiklanan") or []
                 if a["test"] == test == "AUTH-9228"), None)


def _lynis(eski: dict, yeni: dict, b: dict) -> bool:
    if _lynis_bakilamadi(yeni, b):
        return False
    return bool(_ek(yeni).get("root")) or not _ek(eski).get("root")


def _dosyaya_bakildi(hedef: str, b: dict) -> bool:
    """Silinmiş dosyanın bulgusu düzelmiştir; okunamayan ya da yerleşik taramanın atladığı dosyanınki değildir."""
    yol = Path(hedef) / kod._konum_yolu(b["konum"])
    try:
        with open(yol, "rb") as f:
            if "yerlesik" not in (b.get("araclar") or [b["arac"]]):
                return True
            return not (yol.is_symlink() or yol.stat().st_size > kod.AZAMI_BOYUT or b"\x00" in f.read(8192))
    except (FileNotFoundError, NotADirectoryError):
        return True
    except (OSError, ValueError):
        return False


def bakildi_mi(eski: dict, yeni: dict, b: dict) -> bool:
    """`eski` koşudaki bulgunun yerine `yeni` koşuda aynı denetim yeniden baktı mı?"""
    tur = yeni.get("tur")
    # Ağ taramasının hedefi yalnız seçimdir ("kayitli-cihazlar" ya da tek IP); _ag cihazı kendisi eşler.
    if tur != eski.get("tur") or tur != "ag-tara" and yeni.get("hedef") != eski.get("hedef"):
        return False
    ek, tamam = _ek(yeni), _tamamlanan(yeni)
    if tur == "denetim":
        return ek.get("durum") == "tamam" and ek.get("profil") != "hizli" and not ek.get("kapsam_yollari")
    if tur == "ag-tara":
        return _ag(eski, yeni, b, tamam)
    if tur not in ("kod", "web", "yerel"):  # ag-kesfet: "yeni cihaz" ikinci keşifte zaten yeni değildir
        return False
    if tur == "kod" and (kod.yoksayilan(kod._konum_yolu(b["konum"]), ek.get("kod_yoksay") or [])
                         or not _dosyaya_bakildi(yeni["hedef"], b)):
        return False
    # Desteği kalkan aracın kaydına yeniden bakılamaz: kimliği o araca bağlıdır, satırı kaymış aynı açık tanınmaz.
    if b["arac"] in araclar.KALDIRILAN:
        return False
    for arac in set(b.get("araclar") or [b["arac"]]) - araclar.KALDIRILAN:  # ikinci bulan olarak aranmaz
        if arac == "yerlesik":
            kural = str(b.get("kural") or "")
            arac = YERLESIK_ADIM.get(tur) or (
                "guvenlik-duvari" if kural == "guvenlik-duvari-yok" else
                "guvenlik-duvari-varsayilan" if kural.startswith("guvenlik-duvari-") else "ss")
        if arac not in tamam or tur == "web" and not _web(eski, yeni, b, arac):
            return False
        if arac == "lynis" and not _lynis(eski, yeni, b):
            return False
    return True


def _satirsiz(b: dict) -> tuple | None:
    """Üstüne satır eklenen kod bulgusunun kimliği değişir; kural, dosya ve kanıt aynıysa aynı bulgudur."""
    if not re.search(r":\d+$", b.get("konum") or "") or not b.get("kanit") or b.get("tur") in ("ag", "web"):
        return None
    return b["arac"], b.get("kural"), kod._konum_yolu(b["konum"]), b["kanit"]


def _kimlikler(b: dict) -> list:
    return [x for x in (*bulgu.tum_parmak_izleri(b), _satirsiz(b)) if x]


def izler(bulgular: list[dict]) -> set:
    """`goruldu` için kimlikler. Ağ bulgusunun izi cihaz numarasını da taşır: aynı IP'yi alan başka cihaz ayrıdır."""
    return {x for b in bulgular for i in _kimlikler(b) for x in (
        ((i, b["cihaz"]), (i, "*")) if b.get("cihaz") else (i,))}


def goruldu(b: dict, gorulen: set) -> bool:
    """İki taraftan birinin cihazı bilinmiyorsa (eski koşu) yalnız parmak izine bakılır."""
    return any(i in gorulen or (i, b.get("cihaz") or "*") in gorulen for i in _kimlikler(b))


def guncel(kosular: list[tuple[dict, list[dict]]]) -> list[tuple[dict, list[dict]]]:
    """Genel raporun koşuları (girdi yeniden eskiye). Her hedefin son koşusu tam girer; daha eskilerden yalnız, sonraki
    hiçbir koşunun yeniden bakmadığı açık bulgular."""
    gruplar: dict[tuple, list[tuple[dict, list[dict]]]] = {}
    for bilgi, liste in kosular:
        tur = bilgi.get("tur")  # tek cihazın ve bütün cihazların taraması aynı açığı iki kez saydırmasın
        gruplar.setdefault((tur, None if tur == "ag-tara" else bilgi.get("hedef")), []).append((bilgi, liste))
    sonuc = []
    for (tur, _), grup in gruplar.items():
        sonuc.append(grup[0])
        if tur == "ag-kesfet":
            continue
        gorulen = izler(grup[0][1])
        for i, (bilgi, liste) in enumerate(grup[1:], 1):
            kalan = [b for b in liste if b["durum"] == "acik" and not goruldu(b, gorulen)
                     and not any(bakildi_mi(bilgi, yeni, b) or yanlis_uyari(bilgi, yeni, b)
                                 or tur == "ag-tara" and _tasindi(bilgi, yeni, y, b) for yeni, y in grup[:i])]
            gorulen |= izler(liste)
            if tur == "yerel":
                kalan = [{"durum_notu": "bu test son koşuda çalıştırılmadı; güncel durumu bilinmiyor", **b}
                         if b.get("arac") == "lynis" and _lynis_bakilamadi(grup[0][0], b) else b for b in kalan]
            if kalan:
                sonuc.append((bilgi, kalan))
    return sonuc
