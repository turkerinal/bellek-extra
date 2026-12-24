"""Ev ağı otomatik denetimi (guvenlik ev).

Tek komut: ev ağını tanır, cihazları kendi bulup kaydeder, hepsini salt okunur tarar ve -- bir kez verilen blanket
onaydan sonra -- bulduğu bütün cihazların web panellerinde (modem, kamera, IoT, telefon dahil) saldırgan testi kendi
çalıştırır; sonucu en derinden dışa doğru katman katman raporlar. Kendiliğinden ya da zamanlı çalışmaz: kullanıcı
başlatınca gerisini sormaz.

Ağ kimliği çıkış noktasının (modem) MAC'idir. Blanket onay bu MAC'e bağlanır; kafe ya da iş ağına bağlanınca yetki
düşer ve tarama yapılmaz. Sonradan bağlanan cihaz raporda "yeni" görünür, soru sorulmaz.

Korunan sınırlar: cihaz IP yerine kimliğiyle (MAC) tutulur, hız sınırı sürer, denetim salt okunurdur (parola denenmez,
cihaza girilmez), tarama çıktısı veri sayılır. Yalnız elle akışın kapıları (tek tek onay, modem/IoT istisnası, tür
başına yetki) bu komutta kullanıcının açık isteğiyle kaldırılmıştır.
"""

from . import ag, ayar, bulgu, cihaz, izin, kanit, kanit_toplama, kapsam, kosu, onay, sinir, web, yetki

# Web portu -> şema; aktif test bu portlarda çalışır.
WEB_PORTLARI = ag.WEB_PORTLARI
# Üretici adında geçerse sınıf tahmini (hepsi küçük harfle aranır). Sınıf yalnız rapordaki ipucudur; aktif test
# blanket yetkiyle bütün cihazlarda çalışır.
KAMERA_IOT = ("hikvision", "dahua", "axis", "reolink", "foscam", "ezviz", "amcrest", "ubiquiti", "tuya", "sonos",
              "roku", "chromecast", "nest", "ring", "wyze", "shelly", "tp-link", "espressif", "raspberry")
TELEFON = ("apple", "samsung", "xiaomi", "huawei", "oneplus", "oppo", "vivo", "google", "motorola", "nothing")


def gecit_macleri() -> set:
    """Ağın çıkış noktalarının (modem/yönlendirici) şu anki MAC'leri; bilinmiyorsa boş küme."""
    return izin.gecit_macleri()


def _yerel_yonetimli(mac: str) -> bool:
    """MAC yerel olarak yönetiliyor mu (ikinci bit 1)? Telefonların 'özel Wi-Fi adresi' böyledir."""
    try:
        return bool(int(mac[:2], 16) & 2)
    except (ValueError, IndexError):
        return False


def _sinif_tahmin(c: dict, gecit: set) -> str:
    """Keşiften gelen cihazın kaba sınıf tahmini. Yalnız rapor ipucu; yanlış olması aktif testi etkilemez."""
    mac = c.get("mac") or ""
    uretici = (c.get("uretici") or "").lower()
    if mac and mac in gecit:
        return "modem"
    if _yerel_yonetimli(mac):
        return "telefon"
    if any(x in uretici for x in KAMERA_IOT):
        return "iot"
    if any(x in uretici for x in TELEFON):
        return "telefon"
    return "diger"


def _ad_uret(c: dict) -> str:
    """Cihaza okunur bir ad: üreticinin ilk iki sözcüğü + IP'nin son parçası."""
    parcalar = (c.get("uretici") or "").replace(",", " ").split()
    taban = "-".join(parcalar[:2]) if parcalar else "cihaz"
    son = (c.get("ip") or "").rsplit(".", 1)[-1] or "x"
    ad = f"{taban}-{son}"
    return ad[:60] if len(ad) >= 1 else f"cihaz-{son}"


def onay_metni(gecit: set) -> tuple[str, str]:
    """Tek, blanket onay. AZAMI_METIN (600) sınırına sığar."""
    sirali = sorted(gecit)
    macler = (", ".join(sirali[:3]) + (f" (+{len(sirali) - 3})" if len(sirali) > 3 else "")) or "?"
    metin = "\n".join((
        "guvenlik ev ağınızı tam otomatik denetleyecek. Bir kez onaylarsınız; sonra sormaz.",
        f"Ev ağı çıkış noktası (modem) MAC: {macler}. Onay yalnız bu ağda geçerli; kafe/iş ağında tarama yapılmaz.",
        "Ne yapar: cihazları kendi bulup listeye ekler, hepsini salt okunur tarar, sonra web panellerinde "
        "(modem, kamera, IoT, telefon dahil) saldırgan test çalıştırır.",
        "Risk: saldırgan test bazı cihazları (IoT/kamera/modem) kısa süre yavaşlatabilir ya da kilitleyebilir.",
        "Sınır: parola denenmez, cihaza girilmez, veri değişmez. Geri al: guvenlik ev --sifirla.",
    ))
    return "guvenlik: ev ağını tam otomatik denetle", metin[:onay.AZAMI_METIN]


def _kapsama_al() -> str | None:
    """Ev alt ağını keşif düzeyinde kapsama ekler (blanket onay bunu kapsar). Dönüş: eklenen CIDR ya da None."""
    cidr = ag.yerel_alt_ag()
    if not cidr:
        return None
    try:
        if not izin.izinli_mi(cidr, "kesif"):
            kapsam.ekle(kapsam.hazirla(cidr, "kesif"))
    except kapsam.KapsamHata:
        return None
    return cidr


def _oto_kaydet(gecit: set) -> list[dict]:
    """Son keşifteki MAC'li, henüz kayıtlı olmayan cihazları otomatik ekler. Dönüş: eklenen kayıtlar."""
    env = ag.son_envanter() or {"cihazlar": []}
    eklenen = []
    for c in env.get("cihazlar", []):
        if not c.get("mac") or ag._bu_makine(c.get("ip", "")):
            continue
        yeni = cihaz.oto_ekle(_ad_uret(c), _sinif_tahmin(c, gecit), c["mac"])
        if yeni:
            eklenen.append(yeni)
    return eklenen


def _web_hedefleri(tara_bilgi: dict) -> list[tuple[str, int, str]]:
    """Salt okunur taramanın bulduğu web portları: (ip, port, şema). Aktif test bunlarda çalışır."""
    acik = (tara_bilgi.get("ek") or {}).get("acik_port") or {}
    hedefler = []
    for ip, portlar in acik.items():
        for p in portlar:
            if p in WEB_PORTLARI:
                hedefler.append((ip, p, WEB_PORTLARI[p]))
    return hedefler


def _aktif_dene(ip: str, port: int, sema: str) -> dict:
    """Tek web portunda otomatik aktif test; sonucu (koşu bilgisi ya da hata notu) döner."""
    adres = f"[{ip}]" if ":" in ip else ip
    url = f"{sema}://{adres}:{port}/"
    argv = ["web", url, "--seviye", "aktif"]
    try:
        bilgi = web.tara(url, "aktif", None, argv, oto=True)
        return {"ip": ip, "port": port, "kosu": bilgi["ad"], "bilgi": bilgi}
    except (kapsam.KapsamHata, sinir.SinirHata) as e:
        return {"ip": ip, "port": port, "kosu": None, "not": str(e)}


def denetle(sifirla: bool = False) -> dict:
    """Tam otomatik ev denetimi. İlk çağrıda tek blanket onay ister; sonrakilerde sormaz.

    Dönüş: CLI ve rapor için yapı. Gerçek koşular ayrı ayrı kaydedilir (ag-kesfet, ag-tara, her aktif web koşusu);
    katmanlı rapor hepsinin bulgularını birleştirip ag veri klasörüne `ev-rapor.md` yazar.
    """
    s = {"gecit": [], "onay_istendi": False, "kapsam_cidr": None, "eklenen": [], "kayitsiz": [],
         "kesif": None, "kesif_notu": "", "tara": None, "tara_notu": "", "aktif": [], "kanit": [], "rapor": None,
         "sifirlandi": None}
    if sifirla:  # yalnız onayı geri al ve çık; tarama ya da yeni onay yok. Yeniden açmak: guvenlik ev
        s["sifirlandi"] = yetki.oto_geri_al()
        return s
    gecit = gecit_macleri()
    s["gecit"] = sorted(gecit)
    if not gecit:
        raise kapsam.KapsamHata("ağın çıkış noktası (modem) bulunamadı; kablolu/kablosuz bağlantıyı denetleyip "
                                "yeniden deneyin (root'suz ARP tablosu boşsa önce `guvenlik ag kesfet`).")
    kayit = yetki.oto_kaydi()
    if kayit is None:
        onay.iste(*onay_metni(gecit))  # tek, blanket onay
        yetki.oto_ver(gecit)
    elif not yetki.oto_gecerli(gecit):
        raise kapsam.KapsamHata("bu ağ kayıtlı ev ağınız değil (kafe/iş olabilir); otomatik tarama yapılmadı. Ev "
                                "ağınızı değiştirdiyseniz eski onayı `guvenlik ev --sifirla` ile silin, sonra yeni "
                                "ağda `guvenlik ev` çalıştırın.")
    s["onay_istendi"] = kayit is None
    s["kapsam_cidr"] = _kapsama_al()
    # 1) keşif
    try:
        s["kesif"] = ag.kesfet()
    except (kapsam.KapsamHata, sinir.SinirHata, ag.araclar.AracHata, OSError, ValueError) as e:
        s["kesif_notu"] = f"{type(e).__name__}: {e}"
    # 2) otomatik kayıt
    s["eklenen"] = _oto_kaydet(gecit)
    # 3) salt okunur tarama (bütün kayıtlı cihazlar + bu makine)
    try:
        s["tara"] = ag.tara(None, False, ["ag", "tara", "--yerel"], None, bu_makine=True)
    except (kapsam.KapsamHata, sinir.SinirHata) as e:
        s["tara_notu"] = str(e)
    # 4) otomatik aktif test (blanket yetkiyle bütün web panellerinde)
    if s["tara"]:
        for ip, port, sema in _web_hedefleri(s["tara"]):
            s["aktif"].append(_aktif_dene(ip, port, sema))
    # 5) kanıt: açık portlardan anonim kare/ekran/dosya örnekleri (hata kanıtı durdurmaz)
    if s["tara"]:
        try:
            s["kanit"] = [k["id"] for k in kanit_toplama.ev_kanitlari(s["tara"], "kesif", 2.5, s["tara"]["ad"])]
        except Exception:
            s["kanit"] = []
    # 6) katmanlı rapor
    s["rapor"] = str(_rapor_yaz(s))
    return s


# --- katmanlı rapor ----------------------------------------------------------------------------------

KATMANLAR = [
    ("veri", "1. Veriler ve yedekler", "en iç"),
    ("hesap", "2. Hesaplar ve parolalar", ""),
    ("cihaz", "3. Bilgisayarlar ve telefonlar", ""),
    ("servis", "4. Açık servisler", ""),
    ("ag", "5. Ev içi ağ (Wi-Fi, IoT)", ""),
    ("modem", "6. Modem / internet kapısı", "en dış"),
]
# Ağdan görülemeyen iki katman: "temiz" değil "bakılamadı"; kullanıcıya kısa sorular.
GORULEMEYEN = {
    "veri": ["Yedekleriniz var mı, şifreli mi ve ağdan (paylaşım, bulut bağlantısı) erişilemez durumda mı?",
             "Önemli dosyalarınızın ağdaki bir paylaşımda (SMB/NFS) parolasız durduğu oluyor mu?"],
    "hesap": ["Parolalarınızı bir parola yöneticisinde mi tutuyorsunuz, yoksa tekrar mı kullanıyorsunuz?",
              "E-posta ve modem/panellerde iki adımlı doğrulama (2FA) açık mı, varsayılan parolalar değişti mi?"],
}
# Port kuralı -> katman (cihaz sınıfından önce gelir: açık servis nerede olursa olsun 4. katmandır).
SERVIS_KURALLARI = {"redis", "mongodb", "mysql", "postgresql", "elasticsearch", "memcached", "smb", "netbios",
                    "ftp", "telnet", "docker-api", "rpcbind", "smtp", "smb-imza"}
MODEM_KURALLARI = {"tr069", "upnp", "upnp-5000", "upnp-49152"}
AG_KURALLARI = {"rtsp", "jetdirect", "mqtt", "yeni-cihaz"}
CIHAZ_KURALLARI = {"rdp", "vnc", "ssh"}
ONEM = {"kritik": "hemen", "yuksek": "hemen", "orta": "yakında", "dusuk": "fırsatta", "bilgi": "fırsatta"}


def _ip_sinif(s: dict, gecit: set) -> dict:
    """Bulgulardaki IP'leri sınıfa eşler: kayıtlı cihaz sınıfı, modem ise 'modem', bu makine 'bilgisayar'."""
    tablo = {}
    try:
        komsu = izin.komsular()
    except Exception:
        komsu = {}
    for k in _kayitlar():
        for ip in cihaz.guncel_ip(k, komsu):
            tablo[ip] = "modem" if (k["kimlik"]["tur"] == "mac" and k["kimlik"]["deger"] in gecit) else k["sinif"]
    tablo.setdefault("127.0.0.1", "bilgisayar")
    return tablo


def _kayitlar() -> list[dict]:
    try:
        return cihaz.oku()
    except cihaz.CihazHata:
        return []


def _katman(b: dict, sinif: str) -> str:
    kural = (b.get("kural") or "").split("|")[0]
    if kural in SERVIS_KURALLARI:
        return "servis"
    if kural in MODEM_KURALLARI or sinif == "modem":
        return "modem"
    if kural in AG_KURALLARI or sinif in ("iot", "telefon"):
        return "ag"
    if kural in CIHAZ_KURALLARI or sinif in ("bilgisayar", "sunucu"):
        return "cihaz"
    if b.get("tur") == "web":
        return "cihaz"
    return "servis"


def _toplu_bulgular(s: dict) -> list[dict]:
    """Salt okunur tarama + bütün aktif koşuların açık bulguları, tekilleştirilmiş."""
    liste = []
    for bilgi in [s["tara"]] + [a["bilgi"] for a in s["aktif"] if a.get("bilgi")]:
        if not bilgi:
            continue
        yol = kosu.kosu_bul(bilgi["ad"])
        if yol:
            liste += kosu.bulgular_oku(yol)
    return bulgu.tekillestir(liste)


def _acil(bulgular: list[dict]) -> str:
    sira = [b["ciddiyet"] for b in bulgular if b.get("durum") == "acik"]
    for c in ("kritik", "yuksek", "orta", "dusuk", "bilgi"):
        if c in sira:
            return ONEM[c]
    return "-"


def rapor_md(s: dict) -> str:
    gecit = set(s.get("gecit") or [])
    ip_sinif = _ip_sinif(s, gecit)
    bulgular = [b for b in _toplu_bulgular(s) if b.get("durum") == "acik"]
    gruplar: dict = {ad: [] for ad, _, _ in KATMANLAR}
    for b in bulgular:
        ip = b.get("konum", "").rpartition(":")[0] or b.get("konum", "")
        gruplar[_katman(b, ip_sinif.get(ip, ""))].append(b)
    satir = ["# Ev ağı güvenlik raporu", "",
             "> Bu rapor yalnız bulguları listeler; düzeltme/öneri içermez. Düzeltme ayrıca ele alınır "
             "(raporu bir düzeltme modeline verebilirsiniz).", ""]
    # En acil üç bulgu (yalnız bulgu; düzeltme yok)
    onem_sira = {"kritik": 0, "yuksek": 1, "orta": 2, "dusuk": 3, "bilgi": 4}
    ilk3 = sorted(bulgular, key=lambda b: onem_sira.get(b["ciddiyet"], 5))[:3]
    if ilk3:
        satir += ["## En acil üç bulgu", ""]
        for b in ilk3:
            satir.append(f"- **{bulgu.kisalt(b['baslik'], 80)}** — {b['ciddiyet']} ({b['konum']}) · {b['id']}")
        satir.append("")
    else:
        satir += ["Açık bulgu çıkmadı. Aşağıdaki katmanlarda bakılamayan yerler 'bakılamadı' olarak işaretli.", ""]
    # Katmanlar: en içten dışa
    for ad, baslik, kenar in KATMANLAR:
        satir += [f"## {baslik}" + (f" ({kenar})" if kenar else ""), ""]
        if ad in GORULEMEYEN:
            satir += ["- Ne bulundu: bu katman ağdan görülemez; **bakılamadı** (temiz demek değildir).",
                      "- Ne olabilir: yedeksiz ya da zayıf parolalı bir hesap, bir açık çıktığında en çok zarar verir.",
                      "- Ne kadar acil: yakında.",
                      "- Kendiniz yanıtlayın (bu rapor çözüm yazmaz, yalnız sorar):", ""]
            for soru in GORULEMEYEN[ad]:
                satir.append(f"  - {soru}")
            satir.append("")
            continue
        grup = gruplar[ad]
        if not grup:
            satir += ["- Ne bulundu: bu katmanda açık bulgu yok (bakılabilen kısımda).",
                      "- Ne kadar acil: -", ""]
            continue
        basliklar = ", ".join(dict.fromkeys(bulgu.kisalt(b["baslik"], 60) for b in grup[:4]))
        satir += [f"- Ne bulundu: {len(grup)} açık bulgu — {basliklar}" + (" …" if len(grup) > 4 else ""),
                  "- Ne olabilir: bu katmandaki açık servis ya da panel, ağa erişen birine kapı olabilir.",
                  f"- Ne kadar acil: {_acil(grup)}", ""]
        for b in grup[:12]:
            satir.append(f"  - {b['id']} {b['ciddiyet']} {bulgu.kisalt(b['baslik'], 70)} ({b['konum']})")
        satir.append("")
    # Erişim zinciri (görülenden çıkarım; cihaza girilmez)
    satir += _erisim_zinciri(gruplar, ip_sinif)
    if s.get("kanit"):
        kayitlar = [k for k in (kanit.oku(i) for i in s["kanit"]) if k]
        if kayitlar:
            satir += kanit.rapor_bolumu(kayitlar)
    # Açıkta kalan notlar
    satir += _notlar(s, ip_sinif)
    return "\n".join(satir).rstrip() + "\n"


def _erisim_zinciri(gruplar: dict, ip_sinif: dict) -> list[str]:
    """Görülenden çıkarımla kaba erişim zinciri; parola denenmez, cihazdan cihaza geçilmez (hepsi 'olası')."""
    adimlar = ["internet"]
    if gruplar["modem"]:
        adimlar.append("modemde açık yönetim/port (görüldü)")
    if gruplar["ag"]:
        adimlar.append("ev ağındaki IoT/kamera (görüldü)")
    if gruplar["servis"]:
        adimlar.append("açık servis/veritabanı (görüldü)")
    if gruplar["cihaz"]:
        adimlar.append("bilgisayar/panel (olası)")
    if len(adimlar) <= 1:
        return []
    return ["## Erişim zinciri (görülenden çıkarım; cihaza girilmedi)", "",
            "- " + " → ".join(adimlar), "", "Her adım yalnız ağdan görülenle işaretlidir; 'olası' adımlar "
            "denenmedi (parola denenmez, cihazdan cihaza geçilmez).", ""]


def _notlar(s: dict, ip_sinif: dict) -> list[str]:
    notlar = []
    if s["eklenen"]:
        notlar.append(f"Otomatik eklenen cihaz: {len(s['eklenen'])} ({', '.join(k['ad'] for k in s['eklenen'][:8])}).")
    rastgele = [k for k in _kayitlar() if k["kimlik"]["tur"] == "mac" and _yerel_yonetimli(k["kimlik"]["deger"])]
    if rastgele:
        notlar.append("Bazı cihazlar (çoğu telefon) her bağlanışta rastgele bir Wi-Fi adresi kullanır; o yüzden "
                      "yeniden bağlanınca yeni cihaz gibi görünebilir, iki kez sayılabilir. Bu normaldir.")
    if any(ip_sinif.get(a["ip"]) in ("modem", "iot", "telefon") for a in s["aktif"] if a.get("kosu")):
        notlar.append("Modem/IoT/telefon panellerinde de saldırgan test çalıştı; bu cihazlar test sırasında "
                      "kısa süre yanıt vermemiş olabilir.")
    bakilamayan = [a for a in s["aktif"] if not a.get("kosu")]
    if bakilamayan:
        notlar.append(f"{len(bakilamayan)} web portuna otomatik aktif test uygulanamadı (bakılamadı, temiz değil).")
    notlar.append("Bilerek ağa açık tuttuğunuz paneller (ör. OpenChamber) bu raporda bulgu olarak görünebilir; "
                  "bunları kapatmanız gerekmez, güvenli kılma ayrıca ele alınır.")
    if not notlar:
        return []
    return ["## Notlar", ""] + [f"- {n}" for n in notlar] + [""]


def _rapor_yaz(s: dict):
    kok = ayar.dizin_hazirla(ayar.ag_dizini())
    yol = kok / "ev-rapor.md"
    ayar.metin_yaz(yol, rapor_md(s))
    return yol
