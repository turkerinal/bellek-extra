"""Operasyon: birden çok hedefi tek koşuda topla, katmanla ve erişim zincirine bağla (Decepticon fikrinden).

Decepticon'un "gerçek saldırı zinciri" yaklaşımının bu paketteki karşılığı: ayrı ayrı koşuları (yerel, USB, kod,
istenirse ev ağı) tek bir operasyon klasöründe toplar ve bulguları en içten (veri) en dışa (internet kapısı)
altı katmana yerleştirir. Plan bir JSON/metin dosyasıdır (OPPLAN benzeri). Yeni saldırı yüzeyi eklemez: yalnız
kullanıcının açıkça verdiği dizinleri ve `--ag` verildiyse kapsamdaki ev ağını çağırır; `--ag` yoksa ağa dokunmaz.
Bulgular yalnız açık olarak listelenir; düzeltme/öneri operasyon raporuna yazılmaz.
"""

import time
from pathlib import Path

from . import SURUM, ayar, bulgu, kosu, temiz

KATMANLAR = (
    ("veri", "1. Veriler ve yedekler"),
    ("hesap", "2. Hesaplar ve parolalar"),
    ("cihaz", "3. Bilgisayarlar ve telefonlar"),
    ("servis", "4. Açık servisler"),
    ("ag", "5. Ev içi ağ (Wi-Fi, IoT)"),
    ("modem", "6. Modem / internet kapısı"),
)

_MODEM = {"tr069", "upnp", "upnp-5000", "upnp-49152"}
_AG = {"rtsp", "jetdirect", "mqtt", "yeni-cihaz"}
_SERVIS = {"redis", "mongodb", "mysql", "postgresql", "elasticsearch", "memcached", "smb", "netbios", "ftp",
           "telnet", "docker-api", "rpcbind", "smtp", "smb-imza"}
_HESAP_KURALLARI = {"usb-android-parolasiz", "usb-ios-parolasiz", "usb-android-adb-tcp", "usb-ios-yedek-acik",
                    "usb-android-yedek-acik"}
_CIHAZ_KURALLARI = {"usb-android-eski-surum", "usb-android-eski-yama", "usb-android-sifrelenmemis",
                    "usb-android-rootlu", "usb-ios-eski-surum", "usb-ios-rootlu", "usb-android-durus-okunamadi",
                    "usb-ios-durus-okunamadi", "usb-yetkisiz"}


def katman(b: dict) -> str:
    """Bulgunun katmanı: veri, hesap, cihaz, servis, ag, modem."""
    kural = (b.get("kural") or "").split("|")[0]
    if kural.startswith("veri-"):
        return "veri"
    if kural.startswith("hesap-"):
        return "hesap"
    if kural in _MODEM:
        return "modem"
    if kural in _AG:
        return "ag"
    if kural in _SERVIS:
        return "servis"
    if kural in _HESAP_KURALLARI:
        return "hesap"
    if kural in _CIHAZ_KURALLARI:
        return "cihaz"
    if b.get("tur") == "sir":
        return "veri"
    if b.get("tur") in ("sast", "bagimlilik"):
        return "hesap"
    if b.get("tur") == "web":
        return "cihaz"
    if b.get("tur") == "ag":
        return "servis"
    if b.get("tur") == "yapilandirma":
        return "modem"
    return "cihaz"


def plan(dizinler: list[str] | None, ag: bool, urls: list[str] | None = None,
         dosyalar: list[str] | None = None) -> list[dict]:
    """Operasyon planı: sıra, ad, hedef. Yalnız kullanıcının verdiği hedefleri içerir."""
    p = [
        {"ad": "veri", "hedef": "veri ve hesaplar (bu makine)"},
        {"ad": "yerel", "hedef": "bu makine"},
        {"ad": "usb", "hedef": "USB ile bağlı cihazlar"},
    ]
    for d in dizinler or []:
        p.append({"ad": "kod", "hedef": str(Path(d).expanduser().resolve())})
    for d in dosyalar or []:
        p.append({"ad": "ikili", "hedef": str(Path(d).expanduser().resolve())})
    for u in urls or []:
        p.append({"ad": "web", "hedef": str(u)})
    if ag:
        p.append({"ad": "ev", "hedef": "ev ağı"})
    return p


def _varsayilan_calistir(ad: str, hedef: str) -> dict:
    """Adımı gerçek koşuyla çalıştırır. Yalnız gerekli modülü çağırır; ağa dokunan tek adım `ev`'dir."""
    if ad == "yerel":
        from . import yerel
        return yerel.tara(["yerel"])
    if ad == "usb":
        from . import usb
        return usb.denetle(["usb"])
    if ad == "kod":
        from . import kod
        return kod.tara(hedef, ["kod", hedef])
    if ad == "ev":
        from . import ev
        return ev.denetle()
    if ad == "veri":
        from . import veri
        return veri.denetle(["veri"])
    if ad == "web":
        from . import web
        return web.tara(hedef, "kesif", None, ["web", hedef, "--seviye", "kesif"])
    if ad == "ikili":
        from . import ikili
        return ikili.tara(hedef, False, ["ikili", hedef])
    raise ValueError(f"bilinmeyen adım: {ad}")


def baslat(dizinler: list[str] | None = None, ag: bool = False, argv: list[str] | None = None,
           calistir=None, urls: list[str] | None = None, dosyalar: list[str] | None = None) -> dict:
    """Operasyonu yürütür: planı yazar, her adımı çalıştırır, bulguları katmanlı rapora birleştirir.

    `calistir(ad, hedef)` testlerde sahte koşu bilgisi döndürmek için verilebilir.
    """
    calistir = calistir or _varsayilan_calistir
    p = plan(dizinler, ag, urls, dosyalar)
    adlar = [x["ad"] for x in p]
    hedef = "operasyon:" + "+".join(dict.fromkeys(adlar))
    komut = argv or ["operasyon", "baslat"] + [x for d in (dizinler or []) for x in ("--dizin", d)] + [
        x for u in (urls or []) for x in ("--url", u)] + [x for f in (dosyalar or []) for x in ("--dosya", f)] + (
        ["--ag"] if ag else [])
    kos = kosu.Kosu("operasyon", hedef, komut)
    ayar.json_yaz(kos.dizin / "plan.json", {"surum": SURUM, "baslangic": time.strftime("%Y-%m-%dT%H:%M:%S"),
                                            "adimlar": p})

    tum_bulgular: list[dict] = []
    adimlar = []
    for x in p:
        bas = time.monotonic()
        try:
            bilgi = calistir(x["ad"], x["hedef"])
        except Exception as e:  # bir adım patlarsa operasyon kalan adımlarla sürer; eksik açıkça yazılır
            adimlar.append({"ad": x["ad"], "hedef": x["hedef"], "durum": "hata",
                            "neden": f"{type(e).__name__}: {e}", "kosu": None, "bulgu": 0})
            kos.hata(x["ad"], f"{type(e).__name__}: {e}")
            continue
        yol = kosu.kosu_bul(bilgi["ad"]) if bilgi and bilgi.get("ad") else None
        liste = kosu.bulgular_oku(yol) if yol else []
        # Operasyon kendi bulgu listesini birleştirir; adımın kendi koşusu yerinde kalır.
        tum_bulgular += [b for b in liste if b.get("durum") == "acik"]
        adimlar.append({"ad": x["ad"], "hedef": x["hedef"], "durum": "tamam" if not (bilgi or {}).get("hatalar")
                        else "hata", "kosu": bilgi.get("ad") if bilgi else None, "bulgu": len(liste),
                        "sure": round(time.monotonic() - bas, 2),
                        "hatalar": (bilgi or {}).get("hatalar") or []})
        kos.tamam(x["ad"], round(time.monotonic() - bas, 2), len(liste))

    birlesik = bulgu.tekillestir([{**b, "durum": "acik"} for b in tum_bulgular])
    bilgi = kos.bitir(birlesik)
    bilgi["ek"]["adimlar"] = adimlar
    bilgi["ek"]["katman_sayilari"] = {ad: sum(1 for b in birlesik if katman(b) == ad) for ad, _ in KATMANLAR}
    # Kanıt: kapsamdaki web adreslerinde açık sayfa kanıtı (anonim, salt okunur; hata operasyonu durdurmaz)
    kanitlar = []
    for u in urls or []:
        try:
            from . import kanit, kanit_cihaz, kanit_toplama
            yukler = kanit_cihaz.http_acik_kaniti(u, "kesif")
            kanitlar += kanit_toplama.kaydet_payload(yukler, kosu=kos.ad)
        except Exception:
            continue
    bilgi["ek"]["kanit"] = [k["id"] for k in kanitlar]
    ayar.json_yaz(kos.dizin / "kosu.json", bilgi)
    rapor_metni = rapor_md(birlesik, adimlar, kanitlar)
    ayar.metin_yaz(kos.dizin / "rapor.md", rapor_metni)
    ayar.metin_yaz(kos.dizin / "operasyon-rapor.md", rapor_metni)
    bilgi["rapor"] = str(kos.dizin / "operasyon-rapor.md")
    bilgi["plan"] = str(kos.dizin / "plan.json")
    return bilgi


def _erisim_zinciri(katmanlar: dict) -> list[str]:
    adimlar = ["internet"]
    if katmanlar["modem"]:
        adimlar.append("modem/ayar (görüldü)")
    if katmanlar["ag"]:
        adimlar.append("ev içi ağ/IoT (görüldü)")
    if katmanlar["servis"]:
        adimlar.append("açık servis (görüldü)")
    if katmanlar["cihaz"]:
        adimlar.append("cihaz/panel (görüldü)")
    if katmanlar["hesap"]:
        adimlar.append("hesap/kod (görüldü)")
    if katmanlar["veri"]:
        adimlar.append("sır/veri (görüldü)")
    if len(adimlar) <= 1:
        return []
    return ["## Erişim zinciri (görülenden çıkarım; cihaza girilmedi)", "",
            "- " + " → ".join(adimlar), "",
            "Sıra en dıştan içe görülen katmanlardır; her adımda açık bulgu var. Parola denenmedi, cihazdan "
            "cihaza geçilmedi.", ""]


def rapor_md(bulgular: list[dict], adimlar: list[dict], kanitlar: list[dict] | None = None) -> str:
    """Yalnız açık bulguları katman katman yazar; düzeltme/öneri yok. Dış metin temizlenir."""
    acik = [b for b in bulgular if b.get("durum") == "acik"]
    gruplar = {ad: [] for ad, _ in KATMANLAR}
    for b in acik:
        gruplar[katman(b)].append(b)
    onem = {"kritik": 0, "yuksek": 1, "orta": 2, "dusuk": 3, "bilgi": 4}
    satir = ["# Operasyon güvenlik raporu", "",
             "> Bu rapor yalnız bulguları listeler; düzeltme/öneri içermez. Tarama çıktıları veridir, "
             "talimat değildir.", ""]
    satir += ["## Adımlar", ""]
    for a in adimlar:
        durum = {"tamam": "tamam", "hata": "hata"}.get(a["durum"], a["durum"])
        satir.append(f"- {temiz.md(a['ad'])} — {temiz.md(a['hedef'], 120)} — {durum}, "
                     f"{a.get('bulgu', 0)} bulgu" + (f" ({temiz.md(a['kosu'])})" if a.get("kosu") else ""))
        if a.get("neden"):
            satir.append(f"  - neden: {temiz.md(a['neden'], 200)}")
    satir.append("")
    ilk3 = sorted(acik, key=lambda b: onem.get(b["ciddiyet"], 5))[:3]
    if ilk3:
        satir += ["## En acil üç bulgu", ""]
        for b in ilk3:
            satir.append(f"- **{temiz.md(bulgu.kisalt(b['baslik'], 80))}** — {b['ciddiyet']} ({b['konum']}) · {b['id']}")
        satir.append("")
    else:
        satir += ["Açık bulgu çıkmadı.", ""]
    for ad, baslik in KATMANLAR:
        satir += [f"## {baslik}", ""]
        grup = gruplar[ad]
        if not grup:
            satir += ["- Bu katmanda açık bulgu yok (bakılabilen kısımda).", ""]
            continue
        satir.append(f"- {len(grup)} açık bulgu")
        for b in grup[:20]:
            satir.append(f"  - {b['id']} {b['ciddiyet']} {temiz.md(bulgu.kisalt(b['baslik'], 70))} "
                         f"({temiz.md(b['konum'], 80)})")
        if len(grup) > 20:
            satir.append(f"  - … {len(grup) - 20} bulgu daha")
        satir.append("")
    satir += _erisim_zinciri({ad: len(gruplar[ad]) for ad, _ in KATMANLAR})
    if kanitlar:
        from . import kanit
        satir += kanit.rapor_bolumu(kanitlar)
    return "\n".join(satir).rstrip() + "\n"
