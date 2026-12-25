"""Tarayıcı sürücüsünün ortak sabitleri, veri yapıları ve hata sınıfları."""

from __future__ import annotations

from dataclasses import dataclass, field

ONAY_BEKLEME_TAVANI = 1800.0  # insan onayı beklerken süre bütçesinden düşülmeyen toplam saniye
METIN_TAVANI = 40_000
OGE_TAVANI = 200
AD_TAVANI = 200
BOS = "about:blank"
_ON_EK = "bellek-tarayici-"
# Modele sunulan, üzerinde eylem istenebilen roller. Başlık ve iç çerçeve gibi roller listeye girmez.
_ROLLER = frozenset({"link", "button", "textbox", "searchbox", "combobox", "checkbox", "radio", "switch", "spinbutton",
                     "slider", "tab", "menuitem", "menuitemcheckbox", "menuitemradio", "option", "listbox"})


class TarayiciHatasi(RuntimeError):
    """Tarayıcı eylemi yapılamadı."""


class TarayiciYok(TarayiciHatasi):
    """agent-browser ya da uygun bir tarayıcı yok."""


class SiteIzinYok(TarayiciHatasi):
    """Adres izinli site listesinin dışında; sayfadan çıkıldı, içeriği verilmedi."""


class EylemYasak(TarayiciHatasi):
    """Eylem bu yetkiyle ya da hiçbir yetkiyle yapılmaz."""


class OnayGerek(EylemYasak):
    """Eylem ancak insan onayıyla yapılır (`onay_istegi` ile istenir)."""


class OturumHatasi(TarayiciHatasi):
    """Oturumla ilgili hataların ortak tabanı (uygunsuz ad, saklanamayan ya da silinemeyen oturum)."""


class OturumYok(OturumHatasi):
    """Bu adla açılmış oturum yok (hiç açılmamış, yarım kalmış ya da silinmiş)."""


class OturumMesgul(OturumHatasi):
    """Oturumu şu anda başka bir koşu kullanıyor."""


class OturumSuresiDoldu(OturumHatasi):
    """Oturumlu koşu bir giriş sayfasına düştü; kullanıcı `oturum_ac` ile yeniden giriş yapmalı.

    Sezgiseldir ve yalnız `oturum=` ile açılan koşuda, sayfa okunurken verilir. İki belirtiden biri yeter:
    1. İstenen adres giriş adresi değilken sayfa bir giriş adresine yönlendi (`/login`, `/uye-girisi`, `login.` alan
       adı gibi; tek başına `giris` "başlangıç" da demek olduğundan parola alanı da aranır).
    2. Sayfada tek parola alanlı bir giriş formu var ve sayfa esasen o form: adres, başlık ya da h1 giriş diyor veya form
       dışında neredeyse hiç metin yok. Üst/yan menüdeki küçük giriş formu, gizli form ve parola değiştirme formu sayılmaz.
    Parola sormayan, adresi ve başlığı da belli etmeyen bir giriş sayfası yakalanmaz. Giriş liste dışı bir alan
    adındaysa bunun yerine `SiteIzinYok` gelir."""


class SinirAsildi(TarayiciHatasi):
    """Süre, sayfa ya da veri sınırı doldu."""


class OgeDegisti(TarayiciHatasi):
    """Öğe listede yok ya da gösterildiğinden beri değişti; sayfa yeniden okunmalı."""


@dataclass
class Sayfa:
    url: str
    baslik: str
    metin: str
    ogeler: list
    notlar: list = field(default_factory=list)


@dataclass(eq=False)
class Onay:
    """Tek bir işlemin onay isteği. `ozet` insana gösterilir; `onayla()` yalnız insanın "evet"inden sonra çağrılır.
    Bir kez kullanılır; öğe, sayfa, form değerleri ya da metin değişmişse geçersizdir."""
    kimlik: str
    ozet: dict
    _iz: str = field(repr=False, default="")
    _zaman: float = field(repr=False, default=0.0)
    onaylandi: bool = False

    def onayla(self) -> "Onay":
        self.onaylandi = True
        return self


class _Komut(Exception):
    """agent-browser komutu hata döndürdü (ileti sayfa metni taşıyabilir; olduğu gibi yukarı verilmez)."""


class _Zaman(Exception):
    pass
