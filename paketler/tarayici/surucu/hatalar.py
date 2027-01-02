from __future__ import annotations

from dataclasses import dataclass, field

ONAY_BEKLEME_TAVANI = 1800.0
METIN_TAVANI = 40_000
OGE_TAVANI = 200
AD_TAVANI = 200
BOS = "about:blank"
_ON_EK = "bellek-tarayici-"
_ROLLER = frozenset({"link", "button", "textbox", "searchbox", "combobox", "checkbox", "radio", "switch", "spinbutton",
                     "slider", "tab", "menuitem", "menuitemcheckbox", "menuitemradio", "option", "listbox"})


class TarayiciHatasi(RuntimeError):
    pass


class TarayiciYok(TarayiciHatasi):
    pass


class SiteIzinYok(TarayiciHatasi):
    pass


class EylemYasak(TarayiciHatasi):
    pass


class OnayGerek(EylemYasak):
    pass


class OturumHatasi(TarayiciHatasi):
    pass


class OturumYok(OturumHatasi):
    pass


class OturumMesgul(OturumHatasi):
    pass


class OturumSuresiDoldu(OturumHatasi):
    pass


class SinirAsildi(TarayiciHatasi):
    pass


class OgeDegisti(TarayiciHatasi):
    pass


@dataclass
class Sayfa:
    url: str
    baslik: str
    metin: str
    ogeler: list
    notlar: list = field(default_factory=list)


@dataclass(eq=False)
class Onay:
    kimlik: str
    ozet: dict
    _iz: str = field(repr=False, default="")
    _zaman: float = field(repr=False, default=0.0)
    onaylandi: bool = False

    def onayla(self) -> "Onay":
        self.onaylandi = True
        return self


class _Komut(Exception):
    pass


class _Zaman(Exception):
    pass
