"""Metin temizliği ve tarayıcı DOM dökümü ayrıştırıcısı (yalnız stdlib)."""

from __future__ import annotations

import re
import unicodedata
from html.parser import HTMLParser

# --- metin temizliği ---------------------------------------------------------------------------------------------------

_GORUNMEZ = dict.fromkeys([0x034F, 0x115F, 0x1160, 0x17B4, 0x17B5, 0x2800, 0x3164, 0xFFA0, *range(0x180B, 0x1810),
                           *range(0xFE00, 0xFE10), *range(0xE0000, 0xE1000)])


def temizle(metin: str, tavan: int | None = None, *, satir: bool = True) -> str:
    """Denetim, yön, sıfır genişlik, etiket ve özel kullanım karakterlerini atar (modelden metin gizleme yolları);
    bellek'in kendi notuna benzeyen satır başlarını etkisizleştirir."""
    m = str(metin or "").replace("\r\n", "\n").replace("\r", "\n").replace("\u2028", "\n").replace("\u2029", "\n")
    m = m.translate(_GORUNMEZ)
    m = "".join(c for c in m if c in "\n\t" or unicodedata.category(c) not in ("Cc", "Cf", "Co", "Cs", "Cn"))
    m = re.sub(r"\[(\s*bellek)", r"(\1", m, flags=re.I)
    if satir:
        m = re.sub(r"[^\S\n]+", " ", m)
        m = re.sub(r" ?\n ?", "\n", m)
        m = re.sub(r"\n{3,}", "\n\n", m).strip()
    else:
        m = re.sub(r"\s+", " ", m).strip()
    if tavan is not None and len(m) > tavan:
        m = m[:tavan].rstrip() + "…"
    return m


# --- sayfa HTML'inden öğe bağlamı -----------------------------------------------------------------------------------------

_BOS_ETIKET = frozenset("area base basefont bgsound br col embed frame hr img input keygen link meta param source track wbr".split())


class _Dugum:
    __slots__ = ("ad", "oz", "ust", "alt")

    def __init__(self, ad, oz, ust):
        self.ad, self.oz, self.ust, self.alt = ad, oz, ust, []

    def gez(self):
        yigin = [self]
        while yigin:
            d = yigin.pop()
            yield d
            yigin.extend(x for x in reversed(d.alt) if isinstance(x, _Dugum))

    def atalar(self):
        d = self.ust
        while d is not None:
            yield d
            d = d.ust

    def metin(self, tavan=4000) -> str:
        cikti, yigin, n = [], [self], 0
        while yigin and n < tavan:
            d = yigin.pop()
            if isinstance(d, str):
                cikti.append(d)
                n += len(d)
            elif d.ad not in ("script", "style", "template", "noscript"):
                yigin.extend(reversed(d.alt))
        return re.sub(r"\s+", " ", " ".join(cikti)).strip()[:tavan]


class _Belge(HTMLParser):
    """Tarayıcının verdiği DOM dökümünü (get html) ağaca çevirir. Belge HTML'i kurallı serileştirildiği için
    kapanışlar tamdır; gölge DOM ve iç çerçeveler dökümde yoktur (oradaki öğeler bulunamaz ve eylem reddedilir)."""

    # Tarayıcı bunların içini düz metin olarak verir; etiket sanılırsa içteki `</form>` asıl formu kapatırdı.
    CDATA_CONTENT_ELEMENTS = ("script", "style", "xmp", "iframe", "noembed", "noframes", "noscript", "plaintext")

    def __init__(self, html: str):
        super().__init__(convert_charrefs=True)
        self._aday: dict[int, _Dugum] | None = None
        self.kok = self._uc = _Dugum("#belge", {}, None)
        self.feed(html)
        self.close()

    def handle_starttag(self, ad, oz):
        d = _Dugum(ad, {k: (v or "") for k, v in reversed(oz)}, self._uc)
        self._uc.alt.append(d)
        if ad not in _BOS_ETIKET:
            self._uc = d

    def handle_startendtag(self, ad, oz):
        self.handle_starttag(ad, oz)

    def handle_endtag(self, ad):
        d = self._uc
        while d is not None and d.ad != ad:
            d = d.ust
        if d is not None and d.ust is not None:
            self._uc = d.ust

    def handle_data(self, veri):
        self._uc.alt.append(veri)

    def bul(self, sec) -> list[_Dugum]:
        return [d for d in self.kok.gez() if sec(d)]

    def aday(self, d: _Dugum) -> _Dugum | None:
        """Atası form olmayan alanın olası formu: kendisinden önce açılan, içinde gönderme düğmesi bulunmayan form. Tablo
        içindeki ya da yanlış kapanmış form dökümde boş görünür, ama tarayıcı sonraki alan ve düğmeleri ona bağlar."""
        if self._aday is None:
            self._aday, acik = {}, None
            for x in self.kok.gez():
                if x.ad == "form":
                    acik = None if any(_gonderen(y) for y in x.gez()) else x
                elif acik is not None and x.ad in _FORM_ALANI and not x.oz.get("form") and _form(x, self) is None:
                    self._aday[id(x)] = acik
        return self._aday.get(id(d))


_FORM_ALANI = ("input", "button", "select", "textarea")


def _gonderen(d: _Dugum) -> bool:
    """Gönderme düğmesi mi?"""
    return d.ad == "button" and _tur(d) in ("", "submit") or d.ad == "input" and _tur(d) in ("submit", "image")


def _tur(d: _Dugum) -> str:
    return d.oz.get("type", "").strip().lower()


def _form(d: _Dugum, belge: _Belge) -> _Dugum | None:
    """Öğenin formu: `form="id"` özniteliği, yoksa en yakın <form> atası."""
    if d.oz.get("form"):
        return next((f for f in belge.bul(lambda x: x.ad == "form") if f.oz.get("id") == d.oz["form"]), None)
    return next((a for a in d.atalar() if a.ad == "form"), None)


def _form_ogeleri(form: _Dugum, belge: _Belge) -> list[_Dugum]:
    return belge.bul(lambda x: x.ad in _FORM_ALANI and (_form(x, belge) is form or belge.aday(x) is form))


_KATLA = str.maketrans({"ı": "i", "ş": "s", "ğ": "g", "ç": "c", "ö": "o", "ü": "u", "â": "a", "î": "i", "û": "u"})


def _duz(metin: str) -> str:
    """Karşılaştırma biçimi: küçük harf, Türkçe harfler ASCII, aksansız, camelCase ve ayraçlar boşluk."""
    m = re.sub(r"(?<=[a-zçğıöşü0-9])(?=[A-ZÇĞİÖŞÜ])", " ", str(metin or "")).replace("İ", "i").replace("I", "i")
    m = unicodedata.normalize("NFKD", m.lower().translate(_KATLA))
    m = "".join(c for c in m if not unicodedata.combining(c) and unicodedata.category(c) not in ("Cf", "Cc"))
    return re.sub(r"[^a-z0-9]+", " ", m).strip()


def _dokum(kok: _Dugum) -> str:
    cikti = []
    for d in kok.gez():
        cikti.append(f"<{d.ad} {sorted(d.oz.items())}>" + "|".join(" ".join(x.split()) for x in d.alt if isinstance(x, str)))
    return "\n".join(cikti)


def _ic(d: _Dugum) -> list[str]:
    return [" ".join(x.split()) if isinstance(x, str) else _dokum(x) for x in d.alt]
