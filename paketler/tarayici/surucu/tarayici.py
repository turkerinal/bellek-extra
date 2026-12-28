"""Web görevlerinin tarayıcı sürücüsü: kurulu `agent-browser` CLI'sini gözetimsiz ve güvenilmeyen kullanım için sarar.

Kim güvenilmez: sayfa (düşmanca olabilir) ve eylemi isteyen model (sayfadan yönlendirilmiş olabilir). Bu yüzden
kararların hepsi burada, kodda verilir; model CLI'yi, tarayıcıyı ve ağı görmez, yalnız bu sınıfın döndürdüğü temizlenmiş
metni ve öğe listesini görür.

- Her örnek boş geçici profil, rastgele oturum adı ve temiz ortamla açılır. Kullanıcının tarayıcısı, profili ve öteki
  agent-browser oturumları kullanılmaz; `close --all` çağrılmaz.
- Site sınırı `adres`, `vekil` ve `kafes` modüllerindedir: tarayıcının tek çıkışı yerel süzgeç vekilidir ve Linux'ta
  tarayıcı yalnız o vekilin göründüğü ayrı bir ağ alanında çalışır. Buradaki adres denetimleri (gezinmeden önce ve her
  eylemden sonra) ikinci kattır.
- `tikla` bağlantıya fareyle basmaz: denetlenen hedef adresi açar. Sayfanın tıklama betiği çalışmaz, açılan adres
  modele gösterilen adrestir.
- Oturumlu kip (`oturum=`): yalnız kullanıcının `oturum_ac` ile açtığı görünür pencerede KENDİSİNİN giriş yaptığı, işe özel
  profil kullanılır. O pencerede uzaktan denetim kapısı yoktur: hiçbir şey okunmaz, kaydedilmez. Bu kip yalnız Firefox ve
  ağ kafesiyle çalışır; kafes açılamıyorsa kapalıdır.
- `islem` (düğme, form) sınıfı kodda verir (`siniflandir`) ve `yetki`yi kendisi uygular. Geri alınamaz adım yalnız
  `tam` yetkide ve o öğeye, sayfaya ve metne bağlı tek kullanımlık onayla yapılır. Kesin olan: site sınırı, parola/kart/kod
  alanlarının tipi, onay zorunluluğu. Sezgisel olan: bir düğmenin ne yaptığının etiket, form ve sayfadan çıkarılması;
  bu yüzden bilinmeyen her düğme "geri alınamaz" sayılır.
- Ana süreç nasıl ölürse ölsün kafes süreci tarayıcıyı ve geçici dosyaları temizler; ayrıca ömür sınırı vardır.

Yapmaz: CAPTCHA ya da giriş duvarı aşmaz, parola/kart/kod alanı doldurmaz, dosya yüklemez/indirmez, sayfada betik
çalıştırmaz, tarayıcının kendi korumalı alanını kapatmaz, hiçbir şey indirmez/kurmaz.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import secrets
import shutil
import sys
import tempfile
import threading
import time
from pathlib import Path

from . import adres as _adres
from . import canli as _canli
from . import html_dom as _dom
from . import kafes as _kafes
from . import oturum as _oturum
from . import siniflandirma as _sinif
from . import vekil as _vekil
from .adres import finans_sitesi, site_dogrula  # noqa: F401 — motor arayüzü
from .hatalar import (  # noqa: F401 — motor arayüzü ve dışa aktarım
    _ON_EK,
    _ROLLER,
    AD_TAVANI,
    BOS,
    METIN_TAVANI,
    OGE_TAVANI,
    ONAY_BEKLEME_TAVANI,
    EylemYasak,
    OgeDegisti,
    Onay,
    OnayGerek,
    OturumHatasi,
    OturumMesgul,
    OturumSuresiDoldu,
    OturumYok,
    Sayfa,
    SinirAsildi,
    SiteIzinYok,
    TarayiciHatasi,
    TarayiciYok,
    _Komut,
    _Zaman,
)
from .html_dom import temizle  # noqa: F401 — dışa aktarım
from .oturum import hazir, motorlar, oturum_ac, oturum_liste, oturum_sil, oturum_yolu  # noqa: F401 — motor arayüzü

# --- sürücü ----------------------------------------------------------------------------------------------------------------

_POLITIKA = {"default": "deny", "allow": ["close", "navigate", "url", "title", "snapshot", "gettext", "innerhtml", "count",
                                          "getattribute", "inputvalue", "wait", "scroll", "focus", "fill", "press",
                                          "tab_list", "tab_switch", "tab_close", "dialog",
                                          "stream_disable", "stream_enable", "stream_status"]}

_CHROME_ARG = ("--disable-quic", "--dns-prefetch-disable", "--force-webrtc-ip-handling-policy",
               "--webrtc-ip-handling-policy=disable_non_proxied_udp", "--no-pings")

_PDF_SEC = ('#viewer.pdfViewer, embed[type="application/pdf"], '
            'body[style*="overflow:hidden"][style*="background-color:rgb(40,40,40)"]')
_CAPTCHA_SEC = ('iframe[src*="recaptcha"], iframe[src*="hcaptcha.com"], iframe[src*="challenges.cloudflare.com"], '
                '.g-recaptcha, .h-captcha, .cf-turnstile, #challenge-form, #challenge-running')
_CAPTCHA_METIN = re.compile(r"(?i)verify (?:that )?you are (?:a )?human|are you a robot|robot olmadığınızı|insan olduğunuzu"
                            r"|unusual traffic|checking your browser|just a moment\.\.\.")


def _artik_temizle() -> None:
    """Ana süreci ve kafesi birlikte ölmüş (ör. servis grubu öldürülmüş) eski koşuların klasörlerini siler."""
    try:
        import fcntl
    except ImportError:
        return
    for p in Path(tempfile.gettempdir()).glob(_ON_EK + "*"):
        try:
            if p.is_symlink() or p.stat().st_uid != os.getuid() or time.time() - p.stat().st_mtime < 60:
                continue
            with open(p / "kilit", "a+b") as f:
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                _kafes.surecleri_oldur(str(p))
                shutil.rmtree(p, ignore_errors=True)
        except OSError:
            continue


class Tarayici:
    """Tek web görevinin tarayıcısı. `with Tarayici(["ornek.com"]) as t: t.ac("https://ornek.com/")`."""

    SAYFA_SN = 30.0
    # Yalnız testler alt sınıfta değiştirir (yerel sahte site). Kurucu, CLI, ayar dosyası ve ortam buraya ulaşamaz.
    _coz = staticmethod(_adres.dns_coz)
    _ip_denetle = staticmethod(_adres.ip_disari)
    _MOTOR: str | None = None
    _AYRIK = True

    def __init__(self, siteler, *, sayfa_siniri: int = 20, sure_siniri: float = 600, yetki: str = "oku",
                 oturum: str | None = None, gorunur: bool = False, finans: bool = False):
        try:
            self.liste = _adres.SiteListesi(siteler)
        except _adres.AdresHatasi as e:
            raise SiteIzinYok(str(e)) from None
        if yetki not in ("oku", "form", "tam"):
            raise EylemYasak("Yetki 'oku', 'form' ya da 'tam' olmalı.")
        self.yetki, self.oturum, self.gorunur, self.finans = yetki, oturum, bool(gorunur), bool(finans)
        parasal = [h for h in self.liste.adlar if _adres.finans_sitesi(h)]
        if parasal and not finans:
            raise SiteIzinYok(f"Banka/yatırım/ödeme sitesi varsayılan olarak kapalı: {', '.join(parasal)}. "
                              "Yalnız açık ek seçenekle ve salt okunur açılır.")
        if finans and yetki != "oku":
            raise EylemYasak("Banka/yatırım/ödeme sitelerinde yetki en çok 'oku' olabilir.")
        if oturum is not None:
            self._oturum_denetle(oturum)
        self.sayfa_siniri, self.sure_siniri = max(1, int(sayfa_siniri)), max(5.0, float(sure_siniri))
        self.sayfa_sayisi = 0
        self._bitis = 0.0
        self._kafes: _kafes.Kafes | None = None
        self._vekil: _vekil.Vekil | None = None
        self._kok = ""
        self._ogeler: dict[str, dict] = {}
        self._url = self._istenen = self._form_notu = ""
        self._tum: dict[str, dict] = {}      # son okunan ağacın bütün öğeleri (`_ogeler` modele verilen kısımdır)
        self._ek_alanlar: list[dict] = []    # işaretli kutular, seçili seçenekler, tarih alanları
        self._acik = False
        self._engellenen: list[str] = []
        self._inen_sayi = 0
        self._oturum_acik = None
        self._onaylar: dict[str, Onay] = {}
        self._bekleme = 0.0
        self._komut_kilit = threading.RLock()
        self._canli_deneme = 0
        self._canli = _canli.CanliAkis()
        self._canli_istendi = False
        self._son_ag_kafesi = False

    def _oturum_denetle(self, ad: str) -> None:
        k = _oturum._oturum_kaydi(ad)
        if not self.liste.alt_kume(_adres.SiteListesi(k["siteler"])):
            raise SiteIzinYok(f"'{ad}' oturumu yalnız şu siteler için açıldı: {', '.join(k['siteler'])}. "
                              "Başka site için oturumu yeniden açın.")
        if k.get("finans") and not self.finans:
            raise SiteIzinYok(f"'{ad}' bir banka/yatırım oturumu; açık ek seçenek gerekir.")

    # --- ömür ---
    def __enter__(self) -> "Tarayici":
        ok, neden = _oturum.hazir()
        if not ok:
            raise TarayiciYok(neden)
        self._bitis = time.monotonic() + self.sure_siniri
        _artik_temizle()
        try:
            if self.oturum is not None:
                self._oturum_denetle(self.oturum)
                kilit = _oturum._oturum_kilidi(_oturum.oturum_yolu(self.oturum))
                kilit.__enter__()
                self._oturum_acik = kilit
            self._baslat()
        except BaseException:
            self.kapat()
            raise
        return self

    def __exit__(self, *_a) -> None:
        self.kapat()

    @property
    def engellenen(self) -> list[str]:
        """Sayfaların istediği ama listede olmayan alan adları (yalnız ad). Görev eksik içerik görüyorsa kullanıcı ekler."""
        return _oturum._engellenen_suz(self._engellenen, self._vekil)

    @property
    def ag_kafesi(self) -> bool:
        """Site sınırını çekirdek mi koyuyor (True), yalnız vekil ve tarayıcı ayarı mı (False)?"""
        return bool(self._kafes and self._kafes.ayrik)

    def _motor_sec(self) -> tuple[str, str]:
        if self.oturum is not None:
            yol = dict(_oturum.motorlar()).get("firefox")
            if not yol:
                raise TarayiciYok("Oturumlu görevler yalnız Firefox ile çalışır; Firefox kurulu değil.")
            return "firefox", yol
        m = [x for x in _oturum.motorlar() if self._MOTOR in (None, x[0])]
        if not m:
            raise TarayiciYok("Uygun tarayıcı bulunamadı.")
        return m[0]

    def _ortam(self, kok: str, cli: str) -> dict:
        return _oturum._tarayici_ortami(kok, cli, self.SAYFA_SN)

    def _omur(self) -> float:
        return max(5.0, self._bitis - time.monotonic()) + 60 + (ONAY_BEKLEME_TAVANI - self._bekleme)

    def _baslat(self) -> None:
        with self._komut_kilit:
            self._baslat_ic()

    def _baslat_ic(self) -> None:
        import fcntl
        self._motor, yol = self._motor_sec()
        cli = shutil.which("agent-browser") or ""
        ekran = _oturum._ekran_ortami() if self.gorunur else {}
        self._kok = kok = os.path.realpath(tempfile.mkdtemp(prefix=_ON_EK))
        for ad in ("ev", "tmp", "run", "soket", "inen", "ekran"):
            os.mkdir(f"{kok}/{ad}", 0o700)
        self._kilit = open(f"{kok}/kilit", "w+b")  # noqa: SIM115 — koşu boyunca açık kalır (sahiplik işareti)
        fcntl.flock(self._kilit, fcntl.LOCK_EX)
        Path(kok, "ayar.json").write_text("{}", encoding="utf-8", newline="\n")
        self._politika_yaz()
        ortam, kimlik = {**self._ortam(kok, cli), **ekran}, None
        try:
            if not self._AYRIK:
                raise _kafes.KafesHatasi("kapalı")
            self._kafes = _kafes.Kafes(kok, ortam, self._omur())
        except _kafes.KafesHatasi:
            self._kafessiz()
            kimlik = ("bellek", secrets.token_urlsafe(24))
            self._kafes = _kafes.Kafes(kok, ortam, self._omur(), ayrik=False, kimlik=kimlik)
        self._vekil = _vekil.Vekil(self.liste, coz=self._coz, denetle=self._ip_denetle, kimlik=kimlik)
        self._vekil.baslat(self._kafes.dinleyici)
        self._taban = [cli, "--session", "b" + secrets.token_hex(8), "--json", "--engine", self._motor,
                       "--action-policy", f"{kok}/politika.json", "--download-path", f"{kok}/inen",
                       "--idle-timeout", f"{int(self._omur())}s"]
        if self._motor == "firefox":
            self._taban += ["--executable-path", self._firefox_sar(yol)]
        else:
            self._taban += ["--executable-path", yol, "--proxy-bypass", "<-loopback>", "--no-webmcp",
                            "--args", "\n".join(_CHROME_ARG)]
            if not kimlik:
                self._taban += ["--proxy", f"http://127.0.0.1:{self._kafes.port}"]
        if self.gorunur:
            self._taban.append("--headed")
        self._kafes.kapat_komutu([*self._taban, "close"])
        self._son_ag_kafesi = bool(self._kafes.ayrik)
        self._acik = False

    def _politika_yaz(self, *ek: str) -> None:
        """agent-browser'ın kendi eylem politikası (son kat): tıklama yalnız onaylı `islem` sürerken açılır."""
        gecici = Path(self._kok, "politika.yeni")
        gecici.write_text(json.dumps({**_POLITIKA, "allow": [*_POLITIKA["allow"], *ek]}), encoding="utf-8", newline="\n")
        os.replace(gecici, Path(self._kok, "politika.json"))

    @contextlib.contextmanager
    def _izin(self, *ek: str):
        with self._komut_kilit:
            self._politika_yaz(*ek)
            try:
                yield
            finally:
                if self._kok:
                    self._politika_yaz()

    def _kafessiz(self) -> None:
        """Ağ kafesi açılamadı: anonim okuma vekil + tarayıcı ayarıyla sürer, oturumlu kip kapalı kalır."""
        if self.oturum is not None:
            raise TarayiciHatasi("Oturumlu görev açılmadı: çekirdek ayrı ağ alanına izin vermiyor, site sınırı kesin "
                                 "sağlanamaz (oturumsuz görevler çalışır).")

    def _firefox_sar(self, yol: str) -> str:
        """Firefox'u, agent-browser'ın açtığı geçici profile kendi ayarlarımızı ekleyerek başlatan küçük betik."""
        _oturum._firefox_ayar_yaz(self._kok, self._kafes.port)
        betik = Path(self._kok, "firefox")
        betik.write_text(self._sar_metni(yol), encoding="utf-8", newline="\n")
        betik.chmod(0o700)
        return str(betik)

    def _sar_metni(self, yol: str) -> str:
        import shlex
        if self.oturum is not None:  # kalıcı profil: agent-browser'ın ayarları + bizimkiler her koşuda yeniden yazılır
            profil = shlex.quote(str(_oturum.oturum_yolu(self.oturum) / "profil"))
            return ("#!/bin/sh\no=\nfor a do\n  shift\n"
                    f"  if [ \"$o\" = -profile ]; then cat \"$a/user.js\" {shlex.quote(self._kok + '/ayar.js')} "
                    f"> {profil}/user.js || exit 1; a={profil}; fi\n"
                    "  set -- \"$@\" \"$a\"\n  o=$a\ndone\n"
                    f"exec {shlex.quote(yol)} \"$@\"\n")
        return ("#!/bin/sh\no=\nfor a do\n  shift\n"
                f"  if [ \"$o\" = -profile ]; then cat {shlex.quote(self._kok + '/ayar.js')} >> \"$a/user.js\" || exit 1; fi\n"
                "  set -- \"$@\" \"$a\"\n  o=$a\ndone\n"
                f"exec {shlex.quote(yol)} \"$@\"\n")

    def _durdur(self) -> None:
        """Tarayıcıyı ve bu koşunun bütün süreçlerini kapatır, geçici klasörü siler."""
        with self._komut_kilit:
            self._canli.durdur()
            if self._vekil:
                self._engellenen = list(dict.fromkeys(self._engellenen + self._vekil.engellenen))
            if self._kafes:
                self._kafes.kapat()
            if self._vekil:
                self._vekil.kapat()
            if self._kok:
                _kafes.surecleri_oldur(self._kok)
                shutil.rmtree(self._kok, ignore_errors=True)
            if getattr(self, "_kilit", None):
                self._kilit.close()
            self._kafes = self._vekil = self._kilit = None
            self._kok, self._acik, self._ogeler, self._url, self._inen_sayi = "", False, {}, "", 0

    def kapat(self) -> None:
        with self._komut_kilit:
            self._canli_istendi = False
            self._son_ag_kafesi = False
            self._canli.durdur(temizle=True)
            self._durdur()
            self._bitis = 0.0
            self._onaylar.clear()
        if self._oturum_acik is not None:
            p = _oturum.oturum_yolu(self.oturum)
            with contextlib.suppress(OSError):
                (p / "profil" / "user.js").unlink()
            _oturum._izinleri_sik(p)
            self._oturum_acik.__exit__(None, None, None)
            self._oturum_acik = None

    @contextlib.contextmanager
    def onay_beklemesi(self):
        """İnsan yanıtı beklenirken görevin süresi işlemez (toplam `ONAY_BEKLEME_TAVANI` saniyeye kadar)."""
        bas = time.monotonic()
        try:
            yield
        finally:
            gecen = min(time.monotonic() - bas, ONAY_BEKLEME_TAVANI - self._bekleme)
            self._bekleme += gecen
            self._bitis += gecen

    # --- komut ---
    def _calis(self, *arg: str, sure: float | None = None) -> dict:
        """Tek agent-browser komutu (argv, kabuksuz). Başarısızsa `_Komut`; süre/veri taşarsa `_Zaman`."""
        with self._komut_kilit:
            kalan = self._bitis - time.monotonic()
            if kalan <= 0 or self._kafes is None:
                self._durdur()
                raise SinirAsildi("Web görevinin süre sınırı doldu.")
            if self._vekil.asildi:
                self._durdur()
                raise SinirAsildi("Sayfalar veri sınırından fazlasını indirdi; tarayıcı kapatıldı.")
            try:
                r = self._kafes.calistir([*self._taban, *arg], min(sure or self.SAYFA_SN, kalan))
            except _kafes.KafesHatasi:
                self._durdur()
                raise TarayiciHatasi("Tarayıcı beklenmedik biçimde kapandı.") from None
            if r["zaman"] or r["buyuk"] or r["koptu"]:
                raise _Zaman()
            try:
                j = json.loads(r["cikti"])
            except ValueError:
                raise _Komut((r["hata"] or r["cikti"])[:500]) from None
            if not isinstance(j, dict) or not j.get("success"):
                if isinstance(j, dict) and j.get("code") == "page_wedged":
                    raise _Zaman()
                raise _Komut(str(j.get("error") if isinstance(j, dict) else j)[:500])
            veri = j.get("data")
            return veri if isinstance(veri, dict) else {}

    def _kilitlendi(self) -> SinirAsildi:
        """Sayfa tarayıcıyı kilitledi: tarayıcı kapatılır, sonraki `ac` temiz bir tarayıcıyla açar."""
        self._durdur()
        return SinirAsildi("Sayfa yanıt vermedi ya da çok büyük; tarayıcı kapatıldı. Yeni bir adres açılabilir.")

    def _hazirla(self) -> None:
        with self._komut_kilit:
            if self._bitis and self._kafes is None and self._bitis > time.monotonic():
                self._baslat()
            if not self._acik:
                try:
                    self._calis("open", BOS, sure=60)
                    self._acik = True
                    if not (self._canli_istendi and self._canli_bagla()):
                        self._calis("stream", "disable")  # izleyen yokken akış kapalı kalır
                except _Zaman:
                    raise self._kilitlendi() from None
                except _Komut as e:
                    m = _dom.temizle(str(e), 200, satir=False)
                    self._durdur()
                    raise TarayiciHatasi(f"Tarayıcı açılamadı: {m}") from None

            elif self._canli_istendi and not self._canli.aktif and self._canli_deneme < 3:
                self._canli_deneme += 1  # iş sürerken kopan akış sonraki sayfada yeniden bağlanır; ısrar işi yavaşlatmaz
                self._canli_bagla()

    # --- canlı izleme (salt okunur) ---
    def _canli_komut(self, *arg: str) -> dict:
        """İzleme komutu. `_calis`ten ayrıdır: görevin süresine bakmaz ve tarayıcıyı ASLA kapatmaz (onay beklenirken görev
        saati geçmiş görünür; o sırada bağlanan ya da ayrılan izleyici işi öldürmemeli)."""
        r = self._kafes.calistir([*self._taban, *arg], 5.0)
        try:
            j = json.loads(r["cikti"])
        except ValueError:
            j = None
        if r["zaman"] or r["buyuk"] or r["koptu"] or not isinstance(j, dict) or not j.get("success"):
            raise _Komut("canlı akış komutu başarısız")
        return j["data"] if isinstance(j.get("data"), dict) else {}

    def _canli_bagla(self) -> bool:
        """Akışı ve kafes içi pompayı başlatır (çağıran `_komut_kilit` tutar)."""
        if not self.ag_kafesi or self._kafes is None or not self._acik:
            return False
        try:
            acilan = self._canli_komut("stream", "enable")
            st = self._canli_komut("stream", "status")
            port = int(st.get("port") or acilan.get("port") or 0)
            if not st.get("enabled") or not 1 <= port <= 65535:
                return False
            oku = self._kafes.akis_baslat(port, _canli._KAYNAK, fps=_canli.AZAMI_FPS)
            self._canli.bagla(oku)
            return True
        except (_Komut, _kafes.KafesHatasi, OSError, ValueError):
            self._canli.durdur()
            return False

    def canli_baslat(self) -> bool:
        """Salt okunur canlı görüntü akışını başlatır. Yalnız ağ kafesinde çalışır; başka iş parçacığından çağrılabilir."""
        with self._komut_kilit:
            if self._kafes is None:
                if self._bitis > time.monotonic() and self._son_ag_kafesi:
                    self._canli_istendi = True
                    return True
                return False
            if not self.ag_kafesi:
                return False
            self._canli_istendi = True
            if self._canli.aktif:
                return True
            if not self._acik:
                return True
            return self._canli_bagla()

    def canli_durdur(self) -> None:
        """Canlı görüntü akışını ve tarayıcı içi stream sunucusunu durdurur; başka iş parçacığından çağrılabilir."""
        with self._komut_kilit:
            self._canli_istendi = False
            self._canli.durdur()
            if self._kafes is not None:
                with contextlib.suppress(_kafes.KafesHatasi, OSError):
                    self._kafes.akis_durdur()
                if self._acik:
                    with contextlib.suppress(_Komut, _kafes.KafesHatasi, OSError):
                        self._canli_komut("stream", "disable")

    def canli_kare(self) -> tuple[int, bytes] | None:
        """En son alınan `(sıra, jpeg_bayt)` karesi; henüz yoksa None. Komut kilidini beklemez."""
        return self._canli.kare()

    # --- adres denetimi ---
    def _denetle(self, url: str) -> str:
        """Adresi (biçim, liste, DNS) denetler; düzeltilmiş adresi döndürür."""
        try:
            _, host, port, duz = _adres.url_ayir(url)
        except _adres.AdresHatasi as e:
            raise SiteIzinYok(f"Adres açılmadı: {e}.") from None
        if not self.finans and _adres.finans_sitesi(host):
            raise SiteIzinYok(f"Adres açılmadı: {host} banka/yatırım/ödeme sitesi görünüyor; varsayılan olarak kapalı.")
        if not self.liste.izinli(host, port):
            raise SiteIzinYok(f"Adres açılmadı: {host} izinli site listesinde değil ({', '.join(self.liste.adlar)}).")
        return duz

    def _etki_denetle(self, url: str) -> None:
        eylem = _sinif._adres_eylemi(url) if self.oturum is not None else ""
        if eylem:
            raise EylemYasak(f"Bu adres açık hesapta işlem yapabilir ('{eylem}'); okuma olarak açılmaz.")

    def _izinli(self, url: str) -> bool:
        try:
            self._denetle(url)
            return True
        except SiteIzinYok:
            return False

    @staticmethod
    def _host(url: str) -> str:
        m = re.match(r"https?://([^/?#]*)", str(url or ""), re.I)
        return _dom.temizle(m[1].rpartition("@")[2], 253, satir=False) if m else "bilinmeyen adres"

    def _terk(self, host: str, neden: str = "izinli site listesinde değil") -> SiteIzinYok:
        """Sayfadan çıkar; içerik verilmez."""
        self._ogeler, self._url = {}, ""
        try:
            self._calis("open", BOS)
        except (_Komut, _Zaman):
            self._durdur()
        return SiteIzinYok(f"Sayfadan çıkıldı: {host} {neden}.")

    def _url_al(self) -> str:
        return str(self._calis("get", "url").get("url") or "")

    # --- eylem sonrası ---
    def _yerles(self, son: float) -> list[str]:
        """Yükleme bitene ve bekleyen istek kalmayana kadar (sınırlı) bekler; eksik kaldıysa not döndürür."""
        notlar = []
        try:
            self._calis("wait", "--load", "load", "--timeout", str(max(500, int((son - time.monotonic()) * 1000))),
                        sure=max(1.0, son - time.monotonic()) + 5)
        except (_Komut, _Zaman):
            notlar.append("Sayfa süresi içinde tam yüklenmedi; metin eksik olabilir.")
        sakin, bit = 0, min(son, time.monotonic() + 3)
        while time.monotonic() < bit and sakin < 3:
            sakin = 0 if self._vekil.bekliyor() else sakin + 1
            time.sleep(0.1)
        return notlar

    def _pencereler(self) -> list[str]:
        """Açılan iletişim kutusunu reddeder; yeni sekmeleri tek sekmeye indirir. İzinli olmayan etkin sekme hatadır."""
        notlar = []
        for _ in range(5):
            if not self._calis("dialog", "status").get("hasDialog"):
                break
            try:
                self._calis("dialog", "dismiss")
            except _Komut:
                pass
            notlar.append("Sayfanın açtığı onay kutusu reddedildi.")
        sekmeler = self._calis("tab", "list").get("tabs") or []
        if len(sekmeler) <= 1:
            return notlar
        etkin = next((s for s in sekmeler if s.get("active")), sekmeler[0])
        disari = etkin is not sekmeler[0] and etkin.get("url") != BOS and not self._izinli(etkin.get("url"))
        kalan = sekmeler[0] if disari or etkin.get("url") == BOS else etkin
        for s in sekmeler:
            if s is not kalan:
                try:
                    self._calis("tab", "close", str(s.get("tabId")))
                except _Komut:
                    pass
        try:
            self._calis("tab", str(kalan.get("tabId")))
        except _Komut:
            pass
        if disari:
            raise self._terk(self._host(etkin.get("url")))
        notlar.append("Sayfa yeni sekme açtı; tek sekme bırakıldı.")
        return notlar

    def _indirme(self) -> None:
        inen = os.listdir(f"{self._kok}/inen")
        if len(inen) > self._inen_sayi:
            for ad in inen:
                try:
                    os.unlink(f"{self._kok}/inen/{ad}")
                except OSError:
                    pass
            self._inen_sayi = len(os.listdir(f"{self._kok}/inen"))
            self._ogeler = {}
            raise EylemYasak("Adres bir dosya indiriyor; indirme yasak, dosya silindi.")

    def _sonuc(self, son: float) -> Sayfa:
        """Her eylemden sonra: bekle, sekmeleri/indirmeyi/adresi denetle, ancak ondan sonra içeriği oku."""
        notlar = self._pencereler()
        notlar += self._yerles(son)
        notlar += [n for n in self._pencereler() if n not in notlar]
        self._indirme()
        return self._oku(notlar)

    def _sayac(self) -> None:
        if self.sayfa_sayisi >= self.sayfa_siniri:
            raise SinirAsildi(f"Sayfa sınırı doldu ({self.sayfa_siniri}).")
        self.sayfa_sayisi += 1

    def _git(self, url: str, kaynak: str | None = None) -> Sayfa:
        duz = self._denetle(url)
        self._sayac()
        self._istenen = duz
        self._hazirla()
        _, host, port, _ = _adres.url_ayir(duz)
        try:
            self._vekil.adresler(host, port)
        except _adres.AdresHatasi as e:
            raise SiteIzinYok(f"Adres açılmadı: {e}.") from None
        except OSError:
            raise TarayiciHatasi(f"{host} adına ulaşılamadı (DNS).") from None
        son = time.monotonic() + self.SAYFA_SN
        self._ogeler, self._url = {}, ""
        try:
            # Önce boş sayfa: yanıt gelmezse eski sayfanın içeriği yeni adresin içeriği sanılmasın (Firefox'ta `open`
            # yavaş sayfada eski adresle "başarılı" dönüyor).
            self._calis("open", BOS)
            isaret, hata = self._vekil.isaret(), ""
            ek = ["--headers", json.dumps({"Referer": kaynak})] if kaynak else []
            try:
                self._calis("open", duz, *ek)
            except _Komut as e:
                hata = str(e)
            simdiki = self._url_al()
            while simdiki == BOS and not hata and time.monotonic() < son:
                self._indirme()
                if self._vekil.engel_sonrasi(isaret):
                    break
                time.sleep(0.1)
                simdiki = self._url_al()
            self._indirme()
            if hata or simdiki == BOS:
                engel = self._vekil.engel_sonrasi(isaret)
                if simdiki.startswith("http") and not self._izinli(simdiki):
                    raise self._terk(self._host(simdiki))
                if engel:
                    raise self._terk(engel[-1], "izinli site listesinde değil ya da özel ağ adresine çözülüyor")
                if "imed out" not in hata and hata:
                    self._terk("")
                    raise TarayiciHatasi(f"{host} açılamadı (bağlantı ya da sertifika hatası).")
                if simdiki == BOS:
                    self._terk("")
                    raise SinirAsildi(f"{host} {self.SAYFA_SN:.0f} saniye içinde yanıt vermedi.")
            return self._sonuc(son)
        except _Zaman:
            raise self._kilitlendi() from None
        except _Komut:
            raise TarayiciHatasi("Sayfa okunamadı; adresi yeniden açın.") from None

    # --- okuma ---
    def _agac(self) -> tuple[str, dict[str, dict]]:
        """(adres, {ref: öğe}). İç çerçevelerin içindeki öğeler alınmaz: bağlamları denetlenemez."""
        v = self._calis("snapshot", "-u")
        refs = v.get("refs") if isinstance(v.get("refs"), dict) else {}
        ogeler: dict[str, dict] = {}
        durum: dict[str, set] = {}
        cerceve, self._ek_alanlar = None, []
        for satir in str(v.get("snapshot") or "").split("\n"):
            m = re.match(r"( *)- ([A-Za-z]+)\b.*?\[(?:[^\]]*, )?ref=(e\d+)(?:, ([^\n]*))?\]", satir)
            if cerceve is None and m and m[3] in refs:
                oz = re.search(r"\[([^\]]*)ref=" + m[3], satir)[1]
                durum.setdefault(m[3], set()).add("işaretli" if "checked=" in oz and "checked=false" not in oz else
                                                  "seçili" if re.search(r"\bselected\b(?!=false)", oz) else "")
            elif cerceve is None and (t := re.match(r' *- (?:Date|DateTime|InputTime|ColorWell) "(.*?)"(?: \[[^\]]*\])?(?:: (.*))?\Z', satir)):
                self._ek_alanlar.append({"ad": _dom.temizle(t[1], AD_TAVANI, satir=False), "deger": _dom.temizle(t[2], 200) or "değeri okunamadı"})
            girinti = len(satir) - len(satir.lstrip(" "))
            if cerceve is not None and girinti <= cerceve:
                cerceve = None
            if not m or m[3] not in refs or m[3] in ogeler:
                continue
            rol = str(refs[m[3]].get("role") or "")
            if cerceve is None and rol == "Iframe":
                cerceve = girinti
                continue
            if cerceve is not None or rol not in _ROLLER:
                continue
            u = re.search(r"\burl=(.*)\Z", m[4] or "")
            ogeler[m[3]] = {"ref": m[3], "rol": rol, "ad": _dom.temizle(refs[m[3]].get("name"), AD_TAVANI, satir=False),
                            "hedef": self._hedef(u[1]) if u and rol == "link" else ""}
        # Metin alanının değeri dökümde öğe satırına benzeyebilir: aynı öğe için iki ayrı durum varsa hiçbirine güvenilmez.
        self._ek_alanlar += [{"ad": _dom.temizle(refs[r].get("name"), AD_TAVANI, satir=False),
                              "deger": next(iter(d)) if len(d) == 1 else "durumu belirsiz"} for r, d in durum.items() if d != {""}]
        self._tum = ogeler
        return str(v.get("origin") or ""), ogeler

    @staticmethod
    def _hedef(url: str) -> str:
        try:
            return _adres.url_ayir(url)[3]
        except _adres.AdresHatasi:
            return ""

    def _say(self, sec: str) -> int:
        try:
            return int(self._calis("get", "count", sec).get("count") or 0)
        except (_Komut, TypeError, ValueError):
            return 0

    def _oku(self, notlar: list[str]) -> Sayfa:
        for deneme in range(3):
            once = self._url_al()
            if not self._izinli(once):
                raise self._terk(self._host(once))
            try:
                if self._say(_PDF_SEC) or re.search(r"\.pdf(?:[?#]|\Z)", once, re.I):
                    self._ogeler, self._url = {}, once
                    ileti = "Bu adres bir PDF. Tarayıcı PDF'in sayfalarını tam vermiyor; metin okunamadı."
                    return Sayfa(self._hedef(once), "", f"[bellek: {ileti}]", [], [ileti])
                govde = self._calis("get", "text", "body")
                kaynak, ogeler = self._agac()
                baslik = str(self._calis("get", "title").get("title") or "")
                sonra = self._url_al()
            except _Komut:
                time.sleep(0.3)  # belge okunurken değişti
                continue
            if once == sonra and all(x in ("", once) for x in (str(govde.get("origin") or ""), kaynak)):
                break
        else:
            if not self._izinli(self._url_al()):
                raise self._terk(self._host(self._url_al()))
            raise TarayiciHatasi("Sayfa okunurken sürekli değişiyor; içerik alınamadı.")
        parolali = bool(self._say('input[type="password"]'))
        if self.oturum is not None:
            self._oturum_dustu_mu(once, baslik, parolali)
        metin = _dom.temizle(govde.get("text"))
        notlar = list(notlar)
        if len(metin) > METIN_TAVANI:
            metin = metin[:METIN_TAVANI].rstrip()
            notlar.append(f"Metin uzun; ilk {METIN_TAVANI} karakter verildi, gerisi KESİLDİ.")
        if len(ogeler) > OGE_TAVANI:
            notlar.append(f"{len(ogeler)} öğeden ilk {OGE_TAVANI} tanesi listelendi, gerisi KESİLDİ.")
            ogeler = dict(list(ogeler.items())[:OGE_TAVANI])
        if self._say(_CAPTCHA_SEC) or _CAPTCHA_METIN.search(baslik + "\n" + metin[:3000]):
            notlar.append("Sayfada robot doğrulaması (CAPTCHA) var; bellek bunu aşmaz. İçerik eksik olabilir.")
        if parolali:
            notlar.append("Sayfada giriş formu var; içerik oturum istiyor olabilir. bellek parola girmez.")
        if self._say('iframe[src*=".pdf"], object[type="application/pdf"], embed[src*=".pdf"]'):
            notlar.append("Sayfaya gömülü bir PDF var; içeriği okunmadı.")
        self._ogeler, self._url = ogeler, once
        bas = "".join(f"[bellek: {n}]\n" for n in notlar)
        return Sayfa(self._hedef(once), _dom.temizle(baslik, 300, satir=False), bas + metin,
                     [dict(o) for o in ogeler.values()], notlar)

    def _oturum_dustu_mu(self, adres: str, baslik: str, parolali: bool) -> None:
        giris = _sinif._giris_adresi(adres)
        dustu = giris == "kesin" and not _sinif._giris_adresi(self._istenen)
        if not dustu and parolali:
            dustu = _sinif._giris_sayfasi(_dom._Belge(str(self._calis("get", "html", "html").get("html") or "")), baslik, giris)
        if dustu:
            self._ogeler, self._url = {}, ""
            raise OturumSuresiDoldu(f"'{self.oturum}' oturumunun süresi dolmuş görünüyor: {self._host(adres)} giriş sayfası "
                                    f"gösterdi. `bellek web oturum ac {self.oturum}` ile yeniden giriş yapın.")

    def _acik_sayfa(self) -> None:
        if not self._url or self._kafes is None:
            raise TarayiciHatasi("Açık sayfa yok; önce bir adres açın.")

    def _taze(self, ref: str) -> dict:
        """Öğe hâlâ gösterilen öğe mi? Sayfayı yeniden okuyup rol, ad ve hedefi karşılaştırır."""
        self._acik_sayfa()
        m = re.fullmatch(r"@?(e\d{1,7})", str(ref or "").strip())
        if not m or m[1] not in self._ogeler:
            raise OgeDegisti("Öğe bu sayfanın listesinde yok; sayfayı yeniden okuyun.")
        eski = self._ogeler[m[1]]
        adres = self._url_al()
        if not self._izinli(adres):
            raise self._terk(self._host(adres))
        if adres != self._url or self._agac()[1].get(m[1]) != eski:
            raise OgeDegisti("Öğe gösterildiğinden beri değişti; sayfayı yeniden okuyun.")
        return eski

    # --- bağlam çözümleme ---
    _OZNITELIK = ("id", "name", "type", "class", "role", "href", "placeholder", "aria-label", "autocomplete", "form",
                  "formaction", "formmethod", "onclick", "value", "title")

    def _cozumle(self, ref: str) -> tuple[_dom._Belge, list[_dom._Dugum]]:
        """Öğenin DOM dökümündeki karşılıkları. Aynı öznitelik ve içeriğe sahip birden çok öğe varsa HEPSİ döner; karar
        en kötüsüne göre verilir. Gölge DOM'daki öğe bulunmaz (boş liste)."""
        oz = {}
        for ad in self._OZNITELIK:
            v = self._calis("get", "attr", "@" + ref, ad).get("value")
            oz[ad] = None if v is None else str(v)
        ic = _dom._Belge(str(self._calis("get", "html", "@" + ref).get("html") or "")).kok
        belge = _dom._Belge(str(self._calis("get", "html", "html").get("html") or ""))
        rol = self._ogeler[ref]["rol"]
        alan = {"textbox": ("input", "textarea"), "searchbox": ("input", "textarea"), "spinbutton": ("input",),
                "combobox": ("input", "select", "button", "textarea"), "checkbox": ("input",), "radio": ("input",),
                "link": ("a", "area")}.get(rol)

        def uygun(d):
            if any(d.oz.get(k) != v for k, v in oz.items()):
                return False
            return alan is None or d.ad in alan or d.oz.get("role") == rol or (
                rol in ("textbox", "searchbox") and "contenteditable" in d.oz)
        # İçerik görünen metinle değil iç yapıyla karşılaştırılır: gizli parçayla başka öğeye benzetilemesin.
        return belge, belge.bul(lambda d: d.ust is not None and uygun(d) and _dom._ic(d) == _dom._ic(ic))

    # --- genel eylemler ---
    def _sarmala(self, is_):
        """Komut hatalarını kullanıcı hatasına çevirir; ham ileti (sayfa metni taşıyabilir) dışarı çıkmaz."""
        try:
            return is_()
        except _Zaman:
            raise self._kilitlendi() from None
        except _Komut:
            raise TarayiciHatasi("Eylem yapılamadı; sayfayı yeniden okuyun.") from None

    def ac(self, url: str) -> Sayfa:
        """Adresi açar. Liste dışına yönlenirse sayfadan çıkar ve `SiteIzinYok` verir. Oturumlu koşuda giriş sayfasına
        düşerse `OturumSuresiDoldu` (sezgisel; `oku` ve öteki eylemler de verir)."""
        self._etki_denetle(self._denetle(url))
        return self._git(url)

    def oku(self) -> Sayfa:
        self._acik_sayfa()

        def is_():
            notlar = self._pencereler()
            self._indirme()
            return self._oku(notlar)
        return self._sarmala(is_)

    def tikla(self, ref: str) -> Sayfa:
        """Yalnız bağlantı: hedefi denetler ve o adresi açar (sayfanın tıklama betiği çalışmaz)."""
        oge = self._sarmala(lambda: self._taze(ref))
        if oge["rol"] != "link":
            raise EylemYasak("Yalnız bağlantılara tıklanır; düğme ve form için işlem isteği gerekir.")
        if not oge["hedef"]:
            raise EylemYasak("Bu bağlantı bir adres açmıyor (betik ya da desteklenmeyen şema).")
        if self._ayni_belge(oge["hedef"]):
            raise EylemYasak("Bu bağlantı yeni sayfa açmıyor (sayfa içi ya da betik); işlem isteği gerekir.")
        self._etki_denetle(oge["hedef"])
        return self._git(oge["hedef"], self._kaynak(oge["hedef"]))

    def _ayni_belge(self, hedef: str) -> bool:
        return "#" in hedef and hedef.partition("#")[0] == self._hedef(self._url).partition("#")[0]

    def _kaynak(self, hedef: str) -> str | None:
        """Aynı sitedeki bağlantıda tarayıcının göndereceği Referer (bazı siteler onsuz sahte 404 veriyor)."""
        a, b = _adres.url_ayir(self._url), _adres.url_ayir(hedef)
        return a[3].partition("#")[0] if a[:3] == b[:3] else None

    def ara(self, ref: str, metin: str) -> Sayfa:
        """Arama kutusuna yazar ve Enter'a basar. Yalnız GET formundaki arama alanı; parola alanı olan form olmaz."""
        metin = str(metin or "")
        if not metin.strip() or len(metin) > 300 or _dom.temizle(metin, satir=False) != metin.strip():
            raise EylemYasak("Arama metni boş, çok uzun ya da görünmez karakter içeriyor.")

        def is_():
            oge = self._taze(ref)
            self._arama_mi(oge)
            self._sayac()
            son = time.monotonic() + self.SAYFA_SN
            self._calis("fill", "@" + oge["ref"], "--", metin.strip())
            if self._taze(oge["ref"]) and self._url_al() != self._url:
                raise OgeDegisti("Sayfa yazarken değişti.")
            self._ogeler = {}
            isaret = self._vekil.isaret()
            self._calis("press", "Enter")
            return self._gidis(son, isaret)
        return self._sarmala(is_)

    def _gidis(self, son: float, isaret: int) -> Sayfa:
        """Tıklama/Enter sonrası: gezinme başladıysa yanıtını bekler (yavaş sayfada eski içerik verilmesin)."""
        time.sleep(0.25)
        while self._vekil.bekliyor() and time.monotonic() < son:
            time.sleep(0.1)
        s = self._sonuc(son)
        engel = self._vekil.engel_sonrasi(isaret)
        if engel:
            s.notlar.append("Listede olmayan alan adına istek engellendi: " + ", ".join(engel[:5]))
        return s

    def _arama_mi(self, oge: dict) -> None:
        if oge["rol"] not in ("searchbox", "textbox", "combobox"):
            raise EylemYasak("Bu alan, GET formundaki bir arama kutusu olarak doğrulanamadı.")
        belge, dugumler = self._cozumle(oge["ref"])
        _sinif._arama_formu_denetle(oge, belge, dugumler, sayfa_url=self._url,
                                     denetle=self._denetle, etki_denetle=self._etki_denetle)

    def kaydir(self, yon: str = "asagi") -> Sayfa:
        yonler = {"asagi": "down", "aşağı": "down", "yukari": "up", "yukarı": "up", "down": "down", "up": "up"}
        if yon not in yonler:
            raise EylemYasak("Kaydırma yönü 'asagi' ya da 'yukari' olmalı.")
        self._acik_sayfa()

        def is_():
            self._calis("scroll", yonler[yon], "1200")
            return self._sonuc(time.monotonic() + self.SAYFA_SN)
        return self._sarmala(is_)

    def ekran(self) -> Path:
        """Görünen sayfanın yerel görüntüsü (0600). Dosya bağlam kapanınca silinir; gerekiyorsa önce kopyalanır."""
        self._acik_sayfa()

        def is_():
            if not self._izinli(self._url_al()):
                raise self._terk(self._host(self._url_al()))
            yol = Path(self._kok, "ekran", f"{secrets.token_hex(6)}.png")
            with self._izin("screenshot"):
                self._calis("screenshot", str(yol))
            yol.chmod(0o600)
            return yol
        return self._sarmala(is_)

    # --- işlem ---
    _METIN_ROL = frozenset({"textbox", "searchbox", "combobox", "spinbutton"})

    def siniflandir(self, ref: str, metin: str | None = None) -> dict:
        """{"tur": "gezinme|form|geri_alinamaz|yasak", "neden", "etiket"}. Karar sayfadan ve öğeden çıkar, istekten değil."""
        return self._sarmala(lambda: self._incele(self._taze(ref), metin, degerler=False)[0])

    def _incele(self, oge: dict, metin: str | None, *, degerler: bool = True) -> tuple[dict, str, list[dict]]:
        """(sınıf, parmak izi, form alanlarının şu anki değerleri). `degerler=False`: yalnız sınıflandırma (onay metni
        ya da onay doğrulaması gerekmediğinde `_alan_degerleri` alt süreçleri açılmaz)."""
        def sinif(tur, neden):
            return {"tur": tur, "neden": neden, "etiket": oge["ad"]}
        if oge["rol"] == "link" and oge["hedef"] and not self._ayni_belge(oge["hedef"]):
            if not self._izinli(oge["hedef"]):
                s = sinif("yasak", f"{self._host(oge['hedef'])} izinli site listesinde değil")
            elif _sinif._adres_eylemi(oge["hedef"]):
                s = sinif("geri_alinamaz", f"adres bir işlem yapıyor olabilir ('{_sinif._adres_eylemi(oge['hedef'])}')")
            else:
                s = sinif("gezinme", "bağlantı")
            return s, (self._parmak(oge, metin, s, "", []) if degerler else ""), []
        belge, dugumler = self._cozumle(oge["ref"])
        if oge["rol"] in self._METIN_ROL:
            s = sinif(*_sinif._alan_sinifi(oge, belge, dugumler, metin))
        elif metin is not None:
            s = sinif("yasak", "bu öğeye metin yazılamaz")
        else:
            s = sinif(*_sinif._dugme_sinifi(oge, belge, dugumler, sayfa_url=self._url, izinli=self._izinli))
        if not degerler:
            return s, "", []
        alanlar = self._alan_degerleri(belge) if s["tur"] != "yasak" else []
        baglam = "\n".join(_dom._dokum(_dom._form(d, belge) or d) + (_dom._dokum(a) if (a := belge.aday(d)) else "") for d in dugumler)
        self._form_notu = "; ".join(dict.fromkeys(filter(None, (_sinif._form_ozeti(d, belge, self._url) for d in dugumler))))
        return s, self._parmak(oge, metin, s, baglam, alanlar), alanlar

    def _parmak(self, oge: dict, metin: str | None, s: dict, baglam: str, alanlar: list[dict]) -> str:
        ham = json.dumps([self._url_al(), self._calis("get", "title").get("title"), oge, metin, s, baglam, alanlar],
                         ensure_ascii=False, sort_keys=True)
        return hashlib.sha256(ham.encode("utf-8", "surrogatepass")).hexdigest()

    def _alan_degerleri(self, belge: _dom._Belge) -> list[dict]:
        """Sayfadaki alanların şu anki değerleri: yazılar, düzenlenebilir metinler, işaretli kutular, seçili seçenekler
        (onayda insana gösterilir, onay bunlara bağlıdır). Parola/kart/kod alanının değeri okunmaz. Listeye sığmayan
        alan sayısıyla ve özetiyle yazılır: gösterilmese de değişirse onay düşer (100'den sonraki yazı alanı okunmaz)."""
        cikti = []
        for d in belge.bul(_sinif._duzenlenebilir):
            ad = _dom.temizle(d.oz.get("aria-label") or d.oz.get("placeholder") or d.oz.get("title") or "düzenlenebilir metin",
                              AD_TAVANI, satir=False)
            if _sinif._gizli_alan(d, ad) or any(_sinif._duzenlenebilir(a) and _sinif._gizli_alan(a) for a in d.atalar()):
                cikti.append({"ad": ad, "deger": "(gizli alan, okunmadı)"})
            elif d.metin():
                cikti.append({"ad": ad, "deger": _dom.temizle(d.metin(), 2000)})
        alanlar = [o for o in (self._tum or self._ogeler).values() if o["rol"] in (*self._METIN_ROL, "slider")]
        for o in alanlar[:100]:
            oz = {k: str(self._calis("get", "attr", "@" + o["ref"], k).get("value") or "")
                  for k in ("type", "name", "id", "autocomplete", "placeholder", "aria-label")}
            if _sinif._gizli_alan(_dom._Dugum("input", oz, None), o["ad"]):
                cikti.append({"ad": o["ad"], "deger": "(gizli alan, okunmadı)"})
                continue
            try:
                v = self._calis("get", "value", "@" + o["ref"]).get("value")
            except _Komut:
                v = ""
            if v:
                cikti.append({"ad": o["ad"], "deger": _dom.temizle(v, 2000)})
        ek = self._ek_alanlar
        cikti, fazla = cikti[:40] + ek[:30], cikti[40:] + ek[30:]
        if fazla or len(alanlar) > 100:
            iz = hashlib.sha256(json.dumps(fazla, ensure_ascii=False).encode("utf-8", "surrogatepass")).hexdigest()[:12]
            cikti.append({"ad": "UYARI", "deger": f"{len(fazla) + max(0, len(alanlar) - 100)} alan daha var, burada gösterilmedi (özet {iz})"})
        return cikti

    def onay_istegi(self, ref: str, metin: str | None = None) -> Onay:
        """İnsana gösterilecek onay isteği. Yasak ya da bu yetkiyle hiç yapılmayacak işlem için istek üretilmez."""
        def is_():
            oge = self._taze(ref)
            s, iz, alanlar = self._incele(oge, metin)
            self._yetki(s, onayli=True)
            o = Onay(secrets.token_hex(12), {"url": self._hedef(self._url), "hedef": oge["hedef"], "rol": oge["rol"], **s,
                                             "form": self._form_notu, "metin": metin, "alanlar": alanlar}, iz, time.monotonic())
            self._onaylar[o.kimlik] = o
            return o
        self._acik_sayfa()
        return self._sarmala(is_)

    def _yetki(self, s: dict, *, onayli: bool) -> None:
        _sinif._yetki_denetle(s, yetki=self.yetki, finans=self.finans, onayli=onayli)

    def islem(self, ref: str, metin: str | None = None, *, onay: Onay | None = None) -> Sayfa:
        """Düğmeye basar ya da alanı doldurur (Enter'a basmaz). Sınıf işlemden hemen önce yeniden hesaplanır; onay
        yalnız bir kez ve yalnız gösterilen öğe, sayfa, form değerleri ve metin için geçerlidir."""
        kayitli = self._onaylar.pop(onay.kimlik, None) if isinstance(onay, Onay) else None
        if metin is not None and (len(metin) > 5000 or re.search(r"[\x00-\x08\x0b-\x1f\x7f]", metin)):
            raise EylemYasak("Metin çok uzun ya da denetim karakteri içeriyor.")

        def is_():
            oge = self._taze(ref)
            aday_onay = (kayitli is not None and kayitli is onay and onay.onaylandi is True
                         and time.monotonic() - kayitli._zaman < ONAY_BEKLEME_TAVANI)
            s, iz, _ = self._incele(oge, metin, degerler=aday_onay)
            onayli = aday_onay and kayitli._iz == iz
            if onay is not None and not onayli:
                raise OnayGerek("Onay geçersiz: kullanılmış, verilmemiş ya da öğe/sayfa/metin onaydan sonra değişmiş.")
            self._yetki(s, onayli=onayli)
            try:
                return uygula(oge)
            except EylemYasak as e:  # çağıran için `EylemYasak` "öğeye dokunulmadı" demektir; burada iş yapılmış olabilir
                raise TarayiciHatasi(f"işlem yapıldı, sonuç sayfası okunamadı: {e}") from None

        def uygula(oge):
            if oge["hedef"] and oge["rol"] == "link" and not self._ayni_belge(oge["hedef"]):
                return self._git(oge["hedef"], self._kaynak(oge["hedef"]))
            self._sayac()
            son, isaret = time.monotonic() + self.SAYFA_SN, self._vekil.isaret()
            hedef = "@" + oge["ref"]
            if metin is None:
                with self._izin("click"):
                    self._calis("click", hedef)
            elif oge["rol"] == "combobox" and (dug := self._cozumle(oge["ref"])[1]) and all(d.ad == "select" for d in dug):
                with self._izin("select"):
                    self._calis("select", hedef, metin)
            else:
                self._calis("fill", hedef, "--", metin)
            return self._gidis(son, isaret)
        self._acik_sayfa()
        return self._sarmala(is_)


if sys.platform == "win32":  # pragma: no cover — modül içe aktarılabilir kalır, `hazir()` kapalı der
    Tarayici._AYRIK = False
