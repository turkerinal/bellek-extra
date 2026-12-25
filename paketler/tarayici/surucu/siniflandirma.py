"""İşlem sınıflandırma, gizli alan denetimi, giriş sayfası algılama ve arama formu kuralları (sezgisel; bilinmeyen = geri alınamaz)."""

from __future__ import annotations

import re

from .adres import parse_qsl, quote, unquote, urljoin, urlsplit
from .hatalar import EylemYasak, OnayGerek
from .html_dom import _Belge, _Dugum, _duz, _form, _form_ogeleri, _gonderen, _tur, temizle

# Doldurulmayan alanlar: parola, kart/hesap numarası, tek kullanımlık kod, dosya.
_GIZLI_ALAN = re.compile(
    r"\b(sifre\w*|parola\w*|pass(?:word|wd|code|phrase)?|pwd|pin|pin kodu|otp|totp|2fa|mfa|one time|tek kullanimlik|"
    r"(?:dogrulama|onay|guvenlik|sms|aktivasyon) kodu|(?:verification|security|auth\w*|sms) code|"
    r"cvv2?|cvc2?|csc|cc (?:num\w*|no|exp\w*|csc|cvc|name)|card ?(?:number|no|num|holder|cvc|exp\w*)|"
    r"kart (?:no|numara\w*|sahibi|uzerindeki\w*|son)|credit ?card|kredi karti|debit|iban|son kullanma|expir\w+ date|"
    r"secret|gizli soru\w*|private key|seed phrase|recovery (?:code|phrase)|kurtarma kodu)\b")


def _duzenlenebilir(d: _Dugum) -> bool:
    return d.oz.get("contenteditable", "false").lower() != "false"


def _gizli_alan(d: _Dugum, ad: str = "") -> bool:
    if _tur(d) in ("password", "file"):
        return True
    oto = d.oz.get("autocomplete", "").lower()
    if "cc-" in oto or "one-time-code" in oto or "password" in oto:
        return True
    return any(_GIZLI_ALAN.search(_duz(x)) for x in
               (d.oz.get("name"), d.oz.get("id"), d.oz.get("placeholder"), d.oz.get("aria-label"), ad) if x)


# --- işlem sınıflandırma (sezgisel; bilinmeyen = geri alınamaz) ---------------------------------------------------------

_ISARETLER = [(ad, re.compile(r"\b(?:" + desen + r")\b")) for ad, desen in (
    ("ödeme/sipariş", r"ode|oden\w*|odeme\w*|odeyin|odeyerek|satin al\w*|siparis\w*|sepet\w*|abone\w*|bagis\w*|rezerv\w*|kirala\w*|"
                      r"teklif ver\w*|havale|eft|transfer\w*|para (?:gonder|yatir|cek)\w*|pay|pays|payment\w*|checkout|purchase\w*|"
                      r"buy|order|orders|subscri\w*|donat\w*|book now|reserve|bid|upgrade"),
    ("silme/iptal", r"sil|silin|silme\w*|silinsin|siliniz|kaldir\w*|iptal\w*|sonlandir\w*|delete\w*|remov\w*|cancel\w*|erase|destroy\w*|"
                    r"discard|revoke\w*|terminate|purge|wipe|danger"),
    ("mesaj/gönderi", r"gonder\w*|yayinla\w*|yayimla\w*|paylas\w*|mesaj\w*|yanitla\w*|cevapla\w*|yorum\w*|ilet|davet\w*|send|submit|"
                      r"publish\w*|post|tweet|share|repl(?:y|ies)|comment\w*|invite\w*|message\w*"),
    ("başvuru/kayıt", r"basvur\w*|apply|application|kayit ol\w*|kaydol\w*|uye ol\w*|uyelik\w*|register|registration|sign ?up|enroll?|"
                      r"randevu\w*"),
    ("hesap/güvenlik", r"sifre\w*|parola\w*|password\w*|hesap(?!la)\w*|hesab\w*|account\w*|guvenlik\w*|security|2fa|mfa|yetki\w*|"
                       r"izin ver\w*|authori[sz]e\w*|grant|allow access|cikis(?: yap\w*)?|oturum\w*|log ?out|sign ?out|giris yap\w*|"
                       r"log ?in|sign ?in|onay\w*|confirm\w*|approve\w*|kabul (?:et|ediyor)\w*|agree|imzala\w*|profil\w*|ayar\w*|settings"),
)]


def _isaret(yer: str, *metinler, adlar=None) -> tuple[str, str] | None:
    """Metinlerden birinde geri alınamaz iş işareti varsa ("geri_alinamaz", neden). `adlar`: yalnız bu işaretler."""
    for m in metinler:
        duz = _duz(str(m or "")[:4000])
        for ad, desen in _ISARETLER:
            if (adlar is None or ad in adlar) and desen.search(duz):
                return "geri_alinamaz", f"{ad} işareti ({yer})"
    return None


def _betik(d: _Dugum, *onek: str) -> list[str]:
    return [f"{k} {v}"[:300] for k, v in d.oz.items() if k.startswith(("hx-", "on", *onek))]


_SIRADAN = re.compile(
    r"(?:devam(?: et)?|ileri|geri|sonraki|onceki|ara|bul|filtrele|sirala|goster|listele|daha fazla(?: goster| yukle)?|"
    r"tumunu (?:gor|goster)|genislet|daralt|kapat|vazgec|temizle|sifirla|yenile|uygula|hesapla|sec|ac|menu|"
    r"next|previous|prev|back|continue|search|find|filter|sort|show(?: more| all)?|view(?: more| all)?|load more|more|"
    r"expand|collapse|close|clear|reset|refresh|apply filters?|go)\Z")
# Oturumluyken adres açmak da işlem yapabilir (/logout, ?action=delete). Yalnız bütün parça bir eylem adıysa sayılır;
# haber başlığı gibi uzun parçalar sayılmaz.
_EYLEM_SOZ = frozenset("""logout signout logoff cikis delete remove destroy sil kaldir unsubscribe cancel iptal approve onayla
confirm buy purchase satinal pay ode send gonder publish yayinla vote oyla like follow unfollow join leave accept reject revoke
disable enable activate deactivate reset add ekle""".split())


def _adres_eylemi(url: str) -> str:
    """Adres, açılması durum değiştirebilecek bir eylem adresine benziyorsa o sözcük; yoksa boş."""
    u = urlsplit(url)
    for parca in u.path.split("/"):
        soz = _duz(unquote(parca).rpartition(".")[0] or unquote(parca)).split()
        if 0 < len(soz) <= 3 and (soz[0] in _EYLEM_SOZ or "".join(soz[:2]) in _EYLEM_SOZ):
            return soz[0]
    for k, v in parse_qsl(u.query, keep_blank_values=True):
        for x in ((k,) if k.lower() in ("q", "query", "s", "search", "ara", "arama", "keyword") else (k, v)):
            soz = _duz(x).split()
            if 0 < len(soz) <= 2 and (soz[0] in _EYLEM_SOZ or "".join(soz) in _EYLEM_SOZ):
                return soz[0]
    return ""


# Oturumun düştüğünü anlama (sezgisel; `OturumSuresiDoldu` belgesine bakın).
_GIRIS_PARCA = frozenset("""login signin logon wplogin userlogin girisyap uyegirisi uyegiris kullanicigirisi kullanicigiris
oturumac""".split())
_GIRIS_METIN = re.compile(r"\b(?:giris yap\w*|(?:uye|kullanici|musteri) giris\w*|oturum ac\w*|log ?in|sign ?in|log ?on)\b|^giris\b")


def _giris_adresi(url: str) -> str:
    """"kesin" (`/login` gibi), "belki" (`/giris`) ya da boş."""
    u = urlsplit(url)
    parcalar = [_duz(re.sub(r"\.(?:php|aspx?|jsp|html?|do)\Z", "", unquote(x), flags=re.I)).replace(" ", "")
                for x in [x for x in u.path.split("/") if x][-2:]]
    if any(x in _GIRIS_PARCA for x in parcalar) or (u.hostname or "").partition(".")[0] in ("login", "signin", "giris"):
        return "kesin"
    return "belki" if "giris" in parcalar else ""


def _giris_sayfasi(belge: _Belge, baslik: str, adres: str = "") -> bool:
    """Sayfa esasen tek parola alanlı bir giriş formu mu? (Menüdeki küçük giriş formu değil.)"""
    def gorunmez(d):
        for x in (d, *d.atalar()):
            if (x.ad in ("header", "nav", "footer", "aside", "template", "noscript") or "hidden" in x.oz
                    or x.oz.get("aria-hidden") == "true" or (x.ad == "dialog" and "open" not in x.oz)
                    or re.search(r"display\s*:\s*none|visibility\s*:\s*hidden", x.oz.get("style", ""), re.I)):
                return True
        return False
    parolalar = [d for d in belge.bul(lambda x: x.ad == "input" and _tur(x) == "password") if not gorunmez(d)]
    if len(parolalar) != 1 or parolalar[0].oz.get("autocomplete", "").strip().lower() == "new-password":
        return False
    form = _form(parolalar[0], belge)
    govde = next(iter(belge.bul(lambda x: x.ad == "body")), belge.kok)
    if adres or any(_GIRIS_METIN.search(_duz(x)) for x in (baslik, *(h.metin(200) for h in belge.bul(lambda x: x.ad == "h1")))):
        return True
    ic = (form or govde).metin() + " " + " ".join(
        x.oz.get("value", "") for x in (_form_ogeleri(form, belge) if form else []) if _tur(x) in ("submit", "button"))
    disi = len(govde.metin()) - (len(form.metin()) if form else 0)
    return bool(_GIRIS_METIN.search(_duz(ic))) and disi < 200


# --- form özeti, arama formu ve öğe sınıflandırma -----------------------------------------------------------------------

def _form_adresi(d: _Dugum, form: _Dugum, belge: _Belge, sayfa_url: str) -> str:
    taban = next((b.oz.get("href", "") for b in belge.bul(lambda x: x.ad == "base" and "href" in x.oz)), "")
    return urljoin(urljoin(sayfa_url, taban), d.oz.get("formaction") or form.oz.get("action", ""))


def _form_ozeti(d: _Dugum, belge: _Belge, sayfa_url: str) -> str:
    """Düğmenin göndereceği formun hedefi ve gizli alanlarının ADLARI (değerleri jeton olabilir, gösterilmez)."""
    form = _form(d, belge) or belge.aday(d)
    if form is None or not _gonderen(d):
        return ""
    yontem = (d.oz.get("formmethod") or form.oz.get("method") or "get").strip().upper()
    hedef = _form_adresi(d, form, belge, sayfa_url)
    gizli = [temizle(x.oz.get("name"), 40, satir=False) for x in _form_ogeleri(form, belge) if _tur(x) == "hidden" and x.oz.get("name")]
    return (temizle(f"{yontem} {hedef.partition('?')[0]}", 300, satir=False) + ("?…" if "?" in hedef else "")
            + (f" · görünmeyen alanlar: {', '.join(gizli[:10])}" + (" …" if len(gizli) > 10 else "") if gizli else ""))


def _alan_sinifi(oge: dict, belge: _Belge, dugumler: list[_Dugum], metin: str | None) -> tuple[str, str]:
    if not dugumler:
        return "yasak", "alanın türü doğrulanamadı"
    if any(_gizli_alan(d, oge["ad"]) or _tur(d) == "hidden" for d in dugumler):
        return "yasak", "parola, kart, kod ve dosya alanlarını bellek doldurmaz; kullanıcı görünür pencerede kendisi yazar"
    if metin is None:
        return "yasak", "alana yazılacak metin verilmedi"
    for d in dugumler:
        bulgu = _isaret("alan", *_betik(d))
        if d.ad == "select" and not bulgu:  # seçim kutusu düğme gibi iş yapabilir: seçince form gönderilir
            secilen = [x for x in d.gez() if x.ad == "option" and metin in (x.oz.get("value"), x.metin(), x.oz.get("label"))]
            bulgu = _isaret("seçenek", oge["ad"], metin, d.oz.get("name"), d.oz.get("id"),
                            *(y for x in secilen for y in (x.metin(), x.oz.get("value"), x.oz.get("label"))))
            form = _form(d, belge)
            if not bulgu and (form is None or not any(_gonderen(x) for x in _form_ogeleri(form, belge))):
                bulgu = "geri_alinamaz", "gönderme düğmesi olmayan seçim kutusu; seçmek işlemi kendiliğinden yapabilir"
        if bulgu:
            return bulgu
    return "form", "form alanı doldurma (gönderme yok)"


_KAPSAYICI_SINIR = frozenset(("section", "article", "dialog", "fieldset", "main", "aside", "li", "tr"))
_KARDES_SINIR = frozenset(("form", "section", "article", "dialog", "nav", "header", "footer"))


def _kapsayici_metni(kok: _Dugum, tavan: int = 2000) -> str:
    """Kapsayıcının metni; başka `<form>` alt ağaçları karıştırılmaz."""
    cikti, yigin, n = [], [kok], 0
    while yigin and n < tavan:
        d = yigin.pop()
        if isinstance(d, str):
            cikti.append(d)
            n += len(d)
        elif d.ad not in ("script", "style", "template", "noscript", "form"):
            yigin.extend(reversed(d.alt))
    return re.sub(r"\s+", " ", " ".join(cikti)).strip()[:tavan]


def _onceki_kardesler(hedef: _Dugum, tavan: int = 2000) -> str:
    ust = hedef.ust
    if ust is None:
        return ""
    try:
        i = ust.alt.index(hedef)
    except ValueError:
        return ""
    parca, n = [], 0
    for x in reversed(ust.alt[:i]):
        if isinstance(x, str):
            s = " ".join(x.split())
            if s:
                parca.append(s)
                n += len(s)
            continue
        if x.ad in _KARDES_SINIR or any(y.ad in ("form", "nav") for y in x.gez()):
            break
        m = _kapsayici_metni(x, tavan - n)
        if m:
            parca.append(m)
            n += len(m)
        if x.ad in ("h1", "h2", "h3") or n >= tavan:
            break
    return " ".join(reversed(parca))[:tavan]


def _yakin_baglam(d: _Dugum, form: _Dugum | None) -> list[str]:
    """Form/düğme dışındaki yakın bağlam: önceki kardeşler (`h2`/`h3`, uyarı metni) ve saran kapsayıcılar."""
    out: list[str] = []
    k = form or d
    onceki = _onceki_kardesler(k)
    if onceki:
        out.append(onceki)
    son_ust, adim = k, 0
    for a in k.atalar():
        if a.ad in ("#belge", "html", "body"):
            break
        if a.ad == "dialog" or a.oz.get("role") in ("dialog", "alertdialog"):
            out.append(a.metin(2000))
            break
        if adim >= 3:
            break
        baska_form = any(x.ad == "form" and x is not form for x in a.gez())
        atalar = set(k.atalar())
        baska_bolum = any(x.ad in ("section", "article", "dialog") and x is not a and x is not son_ust
                          and x not in atalar for x in a.gez())
        if baska_form or baska_bolum:
            break
        m = _kapsayici_metni(a, 2000)
        if m:
            out.append(m)
        son_ust = a
        adim += 1
        if a.ad in _KAPSAYICI_SINIR or a.oz.get("role") in ("region", "group", "main"):
            break
    if son_ust is not k:
        ust_onceki = _onceki_kardesler(son_ust)
        if ust_onceki:
            out.append(ust_onceki)
    return out


def _tek_dugme(oge: dict, belge: _Belge, d: _Dugum, form: _Dugum | None, *, sayfa_url: str, izinli) -> tuple[str, str]:
    """Tek düğme eşleşmesinin sınıfı.
    Sınır: DOM'a betikle (`addEventListener`) sonradan bağlanan olay dinleyicileri HTML dökümünden görülemez."""
    alanlar = _form_ogeleri(form, belge) if form is not None else belge.bul(
        lambda x: x.ad == "input" and _form(x, belge) is None)
    duz_alanlar = (form.gez() if form is not None
                   else belge.bul(lambda x: _duzenlenebilir(x) and _form(x, belge) is None))
    if any(_gizli_alan(x) for x in alanlar) or any(_duzenlenebilir(x) and _gizli_alan(x) for x in duz_alanlar):
        return "yasak", "formda parola, kart, kod ya da dosya alanı var; bu adımı kullanıcı kendisi yapar"
    secim = oge["rol"] in ("checkbox", "radio")
    gonderir = not secim and form is not None and _gonderen(d)
    yontem = (d.oz.get("formmethod") or (form.oz.get("method", "") if form is not None else "")).strip().lower()
    eylem = d.oz.get("formaction") or (form.oz.get("action", "") if form is not None else "")
    if gonderir and not izinli(_form_adresi(d, form, belge, sayfa_url)):
        return "yasak", "form izinli site listesinin dışına gönderiyor"

    ek = _betik(d, "data-", "href")
    etiketler = [oge["ad"], d.metin(), *(d.oz.get(k, "") for k in ("value", "title", "aria-label", "id", "name"))]
    bulgu = _isaret("düğme", *etiketler, *ek, "danger" if "danger" in d.oz.get("class", "") else "")
    if bulgu:
        return bulgu
    ust_betik = [s for a in d.atalar() if a.ad not in ("html", "#belge") for s in _betik(a)]
    bulgu = _isaret("üst öğe", *ust_betik)
    if bulgu:
        return bulgu
    if form is not None and secim:
        if not any(_gonderen(x) for x in alanlar):
            return "geri_alinamaz", "gönderme düğmesi olmayan formda seçim; işaretlemek işlemi kendiliğinden yapabilir"
        return "form", "form içi seçim (gönderme yok)"
    if form is not None:
        gizliler = [f"{x.oz.get('name', '')} {x.oz.get('value', '')}" for x in alanlar if _tur(x) == "hidden"]
        fek = [*_betik(form, "data-"), form.oz.get("id"), form.oz.get("name")]
        yol = urlsplit(eylem)
        bulgu = _isaret("form", unquote(yol.path), unquote(yol.query), *gizliler, *fek, form.metin())
        if bulgu:
            return bulgu
        gorunen = [x for x in alanlar if x.ad in ("input", "select", "textarea")
                   and _tur(x) not in ("hidden", "submit", "button", "image", "reset")]
        if yontem == "post" and not gorunen:
            return "geri_alinamaz", "görünür alanı olmayan gönderim formu; ne yaptığı belirsiz"
    siradan = all(_SIRADAN.match(_duz(x)) for x in (oge["ad"], d.metin() or d.oz.get("value", "")) if _duz(x))
    if not siradan or not _duz(oge["ad"]):
        return "geri_alinamaz", "düğmenin ne yaptığı belirsiz"
    if not (gonderir and yontem != "post"):  # GET formu yalnız sayfa açar; sayfa başlığı onu değiştirmez
        basliklar = [x.metin(300) for x in belge.bul(lambda x: x.ad in ("h1", "title"))[:4]]
        yakin = _yakin_baglam(d, form)
        bulgu = _isaret("sayfa", *yakin, *basliklar, unquote(urlsplit(sayfa_url).path))
        if bulgu:
            return bulgu
    return "form", "sıradan düğme"


def _dugme_sinifi(oge: dict, belge: _Belge, dugumler: list[_Dugum], *, sayfa_url: str, izinli) -> tuple[str, str]:
    """Düğme, onay kutusu, menü ve betikli bağlantı. Birden çok eş varsa en kötü sınıf geçerlidir."""
    if not dugumler:
        return "geri_alinamaz", "öğenin bağlamı görülemiyor (gölge DOM olabilir)"
    sonuc = ("form", "sıradan düğme")
    for d, form in [(d, f) for d in dugumler for f in ([_form(d, belge)] + [a for a in [belge.aday(d)] if a])]:
        tur, neden = _tek_dugme(oge, belge, d, form, sayfa_url=sayfa_url, izinli=izinli)
        if tur == "yasak":
            return tur, neden
        if tur == "geri_alinamaz" and sonuc[0] == "form":
            sonuc = tur, neden
    return sonuc


def _yetki_denetle(s: dict, *, yetki: str, finans: bool, onayli: bool) -> None:
    """Yetki tablosu. Çağıranın sözüne değil, kodun verdiği sınıfa bakar."""
    ad = f"\"{s['etiket']}\" ({s['neden']})"
    if s["tur"] == "yasak":
        raise EylemYasak(f"İşlem yapılmaz: {ad}.")
    if finans and s["tur"] != "gezinme":
        raise EylemYasak(f"Banka/yatırım/ödeme sitesinde yalnız okunur: {ad}.")
    if s["tur"] == "geri_alinamaz":
        if yetki != "tam":
            raise EylemYasak(f"Geri alınamaz olabilecek işlem '{yetki}' yetkisiyle yapılmaz: {ad}.")
        if not onayli:
            raise OnayGerek(f"Geri alınamaz olabilecek işlem için insan onayı gerekir: {ad}.")
    if s["tur"] == "form" and yetki == "oku" and not onayli:
        raise OnayGerek(f"'oku' yetkisinde form işlemi için insan onayı gerekir: {ad}.")


def _arama_formu_denetle(oge: dict, belge: _Belge, dugumler: list[_Dugum], *, sayfa_url: str, denetle, etki_denetle) -> None:
    hata = EylemYasak("Bu alan, GET formundaki bir arama kutusu olarak doğrulanamadı.")
    if oge["rol"] not in ("searchbox", "textbox", "combobox") or not dugumler:
        raise hata
    for d in dugumler:
        form = _form(d, belge)
        aranir = (_tur(d) == "search" or d.oz.get("role") == "searchbox"
                  or any(a.ad == "search" or a.oz.get("role") == "search" for a in d.atalar()))
        if d.ad not in ("input", "textarea") or not aranir or form is None or _gizli_alan(d, oge["ad"]):
            raise hata
        alanlar = _form_ogeleri(form, belge)
        # Enter formun ilk gönderme düğmesine basar: onun yaptığı iş ve taşıdığı değer de denetlenir.
        dugme = next((x for x in alanlar if _gonderen(x) and "disabled" not in x.oz), None)
        veri = [x for x in alanlar if _tur(x) == "hidden"] + ([dugme] if dugme else [])
        if _adres_eylemi("https://x.com/?" + "&".join(f"{quote(x.oz.get('name', ''))}={quote(x.oz.get('value', ''))}" for x in veri)) or (
                dugme and _isaret("düğme", dugme.metin(), *(dugme.oz.get(k) for k in ("value", "name", "title", "aria-label")),
                                  *_betik(dugme, "data-"), adlar=("ödeme/sipariş", "silme/iptal"))):
            raise hata
        if form.oz.get("method", "").strip().lower() in ("post", "dialog") or any(
                _gizli_alan(x) or "formaction" in x.oz or x.oz.get("formmethod", "get").lower() != "get"
                for x in alanlar):
            raise hata
        taban = next((b.oz.get("href", "") for b in belge.bul(lambda x: x.ad == "base" and "href" in x.oz)), "")
        etki_denetle(denetle(urljoin(urljoin(sayfa_url, taban), form.oz.get("action", ""))))
