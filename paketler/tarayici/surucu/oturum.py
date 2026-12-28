"""Tarayıcı motoru bulma, oturum deposu/kilidi, ekran ortamı ve görünür giriş penceresi (`oturum_ac`)."""

from __future__ import annotations

import contextlib
import json
import os
import re
import secrets
import shutil
import sys
import tempfile
import time
from pathlib import Path

from .adres import AdresHatasi, SiteListesi, dns_coz, finans_sitesi, ip_disari
from .hatalar import _ON_EK, BOS, OturumHatasi, OturumMesgul, OturumYok, SiteIzinYok, TarayiciHatasi, TarayiciYok
from .kafes import Kafes, KafesHatasi, surecleri_oldur
from .vekil import Vekil

# --- motor bulma ---------------------------------------------------------------------------------------------------------

def _playwright_chromium() -> str | None:
    ev = Path.home()
    kokler = [ev / ".cache" / "ms-playwright", ev / "Library" / "Caches" / "ms-playwright"]
    aday = []
    for kok in kokler:
        for desen in ("chromium-*/chrome-linux*/chrome",
                      "chromium-*/chrome-mac*/*.app/Contents/MacOS/*"):
            for p in kok.glob(desen):
                no = re.search(r"chromium-(\d+)", str(p))
                if p.is_file() and os.access(p, os.X_OK):
                    aday.append((int(no[1]) if no else 0, str(p)))
    return max(aday)[1] if aday else None


def motorlar() -> list[tuple[str, str]]:
    """Bu makinede kurulu, kullanılabilecek motorlar: [(motor, yol)], tercih sırasıyla. Hiçbir şey indirilmez.

    Firefox önce gelir: ağ sınırı iki motorda da aynı vekil/kafesle sağlanır (ölçüldü), ama sistem Firefox'u paket
    yöneticisiyle güncellenir; Playwright'ın Chromium'u kendiliğinden güncellenmez."""
    bulunan = []
    firefox = (shutil.which("firefox") or shutil.which("firefox-esr")
               or next((p for p in ("/Applications/Firefox.app/Contents/MacOS/firefox",) if os.access(p, os.X_OK)), None))
    if firefox:
        bulunan.append(("firefox", firefox))
    chromium = next((y for y in map(shutil.which, ("google-chrome-stable", "google-chrome", "chromium",
                                                   "chromium-browser")) if y), None) or _playwright_chromium()
    if chromium:
        bulunan.append(("chrome", chromium))
    return bulunan


def hazir() -> tuple[bool, str]:
    """(kullanılabilir mi, Türkçe açıklama)."""
    if os.name == "nt":
        return False, "Web görevleri Windows'ta henüz kapalı: site sınırı orada sınanmadı."
    eksik = []
    if not shutil.which("agent-browser"):
        eksik.append("`agent-browser` komutu kurulu değil (Arch/CachyOS: `sudo pacman -S agent-browser`; "
                     "diğerleri: https://agent-browser.dev)")
    m = motorlar()
    if not m:
        eksik.append("tarayıcı yok: Firefox 150 ya da üstü (önerilen) ya da Chromium kurun")
    if eksik:
        return False, "Web görevleri için eksik: " + "; ".join(eksik) + "."
    return True, f"agent-browser ve {'Firefox' if m[0][0] == 'firefox' else 'Chromium'} hazır."


# --- oturum deposu -------------------------------------------------------------------------------------------------------

def _depo() -> Path:
    x = os.environ.get("XDG_DATA_HOME") or ""
    return (Path(x) if os.path.isabs(x) else Path.home() / ".local" / "share") / "bellek" / "tarayici"


def oturum_yolu(ad: str) -> Path:
    """Oturumun klasörü (var olmayabilir). Kasa içine düşen ya da sembolik bağlantılı yol reddedilir."""
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,39}", str(ad or "")):
        raise OturumHatasi("Oturum adı küçük harf, rakam, '-' ve '_' ile en çok 40 karakter olmalı.")
    p = _depo() / ad
    gercek = p.resolve()
    if any((u / ".bellek-vault").exists() for u in (gercek, *gercek.parents)):
        raise OturumHatasi("Oturum deposu bir bellek kasasının içine düşüyor; çerezler kasaya yazılmaz.")
    if p.is_symlink() or _depo().is_symlink():
        raise OturumHatasi("Oturum klasörü sembolik bağlantı olamaz.")
    return p


def _oturum_kaydi(ad: str) -> dict:
    p = oturum_yolu(ad)
    try:
        k = json.loads((p / "oturum.json").read_text(encoding="utf-8"))
        SiteListesi(k["siteler"])
        return k
    except (OSError, ValueError, KeyError, TypeError):
        raise OturumYok(f"'{ad}' oturumu yok ya da tamamlanmamış; önce `bellek web oturum ac {ad}` ile giriş yapın.") from None


@contextlib.contextmanager
def _oturum_kilidi(p: Path):
    import fcntl
    with open(p / "kilit", "a+b") as f:
        os.chmod(p / "kilit", 0o600)
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise OturumMesgul(f"'{p.name}' oturumu şu anda başka bir koşuda kullanılıyor.") from None
        yield


def _izinleri_sik(p: Path) -> None:
    for kok, klasorler, dosyalar in os.walk(p):
        os.chmod(kok, 0o700)
        for ad in dosyalar:
            y = os.path.join(kok, ad)
            if not os.path.islink(y):
                with contextlib.suppress(OSError):
                    os.chmod(y, 0o600)


def oturum_liste() -> list[dict]:
    """[{"ad","siteler","acildi","finans"}]; çerez ya da sayfa bilgisi okunmaz."""
    cikti = []
    try:
        adlar = sorted(x.name for x in _depo().iterdir() if x.is_dir() and not x.name.startswith("."))
    except OSError:
        return []
    for ad in adlar:
        try:
            k = _oturum_kaydi(ad)
        except OturumHatasi:
            continue
        cikti.append({"ad": ad, "siteler": k["siteler"], "acildi": k.get("acildi"), "finans": bool(k.get("finans"))})
    return cikti


def oturum_sil(ad: str) -> bool:
    """Oturumun profilini siler ve silindiğini doğrular. (Dosya sistemi anlık görüntüleri/yedekleri kapsam dışıdır.)"""
    p = oturum_yolu(ad)
    if not p.is_dir():
        raise OturumYok(f"'{ad}' oturumu yok.")
    with _oturum_kilidi(p):
        copluk = p.with_name(f".sil-{secrets.token_hex(6)}")
        os.rename(p, copluk)
    for eski in _depo().glob(".sil-*"):
        shutil.rmtree(eski, ignore_errors=True)
    if p.exists() or list(_depo().glob(".sil-*")):
        raise OturumHatasi(f"'{ad}' oturumu tam silinemedi: {_depo()} altında dosya kaldı.")
    return True


def _ekran_ortami() -> dict:
    """Görünür pencere için ekran bağlantısı (Wayland soketi mutlak yolla; koşunun kendi XDG_RUNTIME_DIR'i ayrıdır)."""
    o, e = {}, os.environ
    if e.get("WAYLAND_DISPLAY"):
        y = os.path.join(e.get("XDG_RUNTIME_DIR") or "/nonexistent", e["WAYLAND_DISPLAY"])
        if os.path.exists(y):
            o.update(WAYLAND_DISPLAY=y, MOZ_ENABLE_WAYLAND="1")
    if e.get("DISPLAY"):
        o["DISPLAY"] = e["DISPLAY"]
        o["XAUTHORITY"] = e.get("XAUTHORITY") or str(Path.home() / ".Xauthority")
    if not o and sys.platform != "darwin":
        raise TarayiciHatasi("Görünür pencere için masaüstü oturumu yok (DISPLAY/WAYLAND_DISPLAY).")
    return o


# --- tarayıcı ortak ortam ve Firefox ayarları (Tarayici ve _GirisPenceresi birlikte kullanır) ----------------------------

# Tarayıcı ayarları: ağ sınırını kafes koyar; bunlar kafesin olmadığı sistemde ve kafesin içinde ikinci kattır.
_FIREFOX_AYAR = {
    "network.proxy.type": 1, "network.proxy.http": "127.0.0.1", "network.proxy.ssl": "127.0.0.1",
    "network.proxy.no_proxies_on": "", "network.proxy.allow_hijacking_localhost": True,
    "network.proxy.failover_direct": False, "network.proxy.allow_bypass": False,
    "network.trr.mode": 5, "network.dns.disablePrefetch": True, "network.dns.disablePrefetchFromHTTPS": True,
    "network.prefetch-next": False, "network.predictor.enabled": False, "network.http.speculative-parallel-limit": 0,
    "network.http.http3.enable": False, "network.webtransport.enabled": False, "media.peerconnection.enabled": False,
    "network.protocol-handler.external-default": False, "network.captive-portal-service.enabled": False,
    "network.connectivity-service.enabled": False, "dom.serviceWorkers.enabled": False, "dom.push.enabled": False,
    "browser.safebrowsing.malware.enabled": False, "browser.safebrowsing.phishing.enabled": False,
    "browser.safebrowsing.downloads.enabled": False, "app.update.auto": False, "app.normandy.enabled": False,
    "extensions.update.enabled": False, "extensions.getAddons.cache.enabled": False,
    "datareporting.policy.dataSubmissionEnabled": False, "datareporting.healthreport.uploadEnabled": False,
    "toolkit.telemetry.enabled": False, "toolkit.telemetry.unified": False,
    "browser.startup.page": 0, "browser.startup.homepage": BOS, "browser.newtabpage.enabled": False,
    "browser.aboutwelcome.enabled": False, "browser.shell.checkDefaultBrowser": False,
    "browser.sessionstore.resume_from_crash": False, "browser.cache.disk.enable": False,
    "signon.rememberSignons": False, "browser.formfill.enable": False, "extensions.formautofill.addresses.enabled": False,
    "extensions.formautofill.creditCards.enabled": False, "dom.disable_open_during_load": True,
}

# Tarayıcıların kendi arka plan istekleri; vekil engeller, kullanıcıya "eksik site" diye gösterilmez.
_TARAYICI_KENDI = frozenset({"clients2.google.com", "update.googleapis.com", "accounts.google.com", "www.google.com",
                             "ads.mozilla.org", "incoming.telemetry.mozilla.org"})
_TARAYICI_SON = (".gvt1.com", ".services.mozilla.com", ".cdn.mozilla.net")


def _tarayici_ortami(kok: str, cli: str, sayfa_sn: float = 30.0) -> dict:
    dugum = shutil.which("node")
    yollar = [os.path.dirname(cli), *([os.path.dirname(dugum)] if dugum else []), "/usr/local/bin", "/usr/bin", "/bin"]
    return {"PATH": os.pathsep.join(dict.fromkeys(yollar)), "HOME": f"{kok}/ev", "TMPDIR": f"{kok}/tmp",
            "XDG_RUNTIME_DIR": f"{kok}/run", "XDG_CONFIG_HOME": f"{kok}/ev/.config",
            "XDG_CACHE_HOME": f"{kok}/ev/.cache", "XDG_DATA_HOME": f"{kok}/ev/.local",
            "LANG": "C.UTF-8", "AGENT_BROWSER_SOCKET_DIR": f"{kok}/soket", "AGENT_BROWSER_NO_VERSION_CHECK": "1",
            "AGENT_BROWSER_CONFIG": f"{kok}/ayar.json", "AGENT_BROWSER_DEFAULT_TIMEOUT": str(int(sayfa_sn * 1000)),
            "MOZ_CRASHREPORTER_DISABLE": "1", "MOZ_DISABLE_AUTO_SAFE_MODE": "1", "MOZ_REMOTE_SETTINGS_DEVTOOLS": "0"}


def _firefox_ayar_yaz(kok: str, port: int) -> Path:
    ayar = {**_FIREFOX_AYAR, "network.proxy.http_port": port, "network.proxy.ssl_port": port}
    yol = Path(kok, "ayar.js")
    yol.write_text("".join(f"user_pref({json.dumps(k)}, {json.dumps(v)});\n" for k, v in ayar.items()),
                   encoding="utf-8", newline="\n")
    return yol


def _engellenen_suz(onceki: list[str], vekil: Vekil | None) -> list[str]:
    ek = vekil.engellenen if vekil else []
    return [h for h in dict.fromkeys(onceki + ek) if h not in _TARAYICI_KENDI and h != "127.0.0.1"
            and not h.endswith(_TARAYICI_SON)]


# --- giriş penceresi -----------------------------------------------------------------------------------------------------

class _GirisPenceresi:
    """Kullanıcının kendisinin giriş yaptığı Firefox penceresi. agent-browser ve uzaktan denetim kapısı kullanılmaz:
    bellek pencerede ne yazıldığını, hangi sayfanın açık olduğunu ve çerezleri okumaz."""
    _coz = staticmethod(dns_coz)
    _ip_denetle = staticmethod(ip_disari)
    _BASLIKSIZ = False  # ikisini de yalnız testler alt sınıfta değiştirir
    _ILK = "https://{}/"

    def __init__(self, siteler, *, finans: bool = False, gorunur: bool = True):
        try:
            self.liste = SiteListesi(siteler)
        except AdresHatasi as e:
            raise SiteIzinYok(str(e)) from None
        adlar = [siteler] if isinstance(siteler, str) else list(siteler)
        # İlk yazılan site açılır (liste alfabetik saklanır); site sınırı yoksa kullanıcı adresi kendisi yazar.
        self._ilk = "www.google.com" if "*" in self.liste.adlar else str(adlar[0]).strip()
        self.oturum: str | None = None
        self.gorunur, self.finans = bool(gorunur), bool(finans)
        parasal = [h for h in self.liste.adlar if finans_sitesi(h)]
        if parasal and not finans:
            raise SiteIzinYok(f"Banka/yatırım/ödeme sitesi varsayılan olarak kapalı: {', '.join(parasal)}. "
                              "Yalnız açık ek seçenekle ve salt okunur açılır.")
        self._kafes: Kafes | None = None
        self._vekil: Vekil | None = None
        self._kilit = None
        self._kok = ""
        self._engellenen: list[str] = []

    @property
    def engellenen(self) -> list[str]:
        return _engellenen_suz(self._engellenen, self._vekil)

    def _durdur(self) -> None:
        if self._vekil:
            self._engellenen = list(dict.fromkeys(self._engellenen + self._vekil.engellenen))
        if self._kafes:
            self._kafes.kapat()
        if self._vekil:
            self._vekil.kapat()
        if self._kok:
            surecleri_oldur(self._kok)
            shutil.rmtree(self._kok, ignore_errors=True)
        if self._kilit:
            self._kilit.close()
        self._kafes = self._vekil = self._kilit = None
        self._kok = ""

    def pencere(self, p: Path, sure: float) -> tuple[dict, float]:
        import fcntl
        yol = dict(motorlar()).get("firefox")
        if not yol:
            raise TarayiciYok("Oturumlu görevler yalnız Firefox ile çalışır; Firefox kurulu değil.")
        ekran = {} if self._BASLIKSIZ else _ekran_ortami()
        self._kok = kok = os.path.realpath(tempfile.mkdtemp(prefix=_ON_EK))
        for ad in ("ev", "tmp", "run", "inen"):
            os.mkdir(f"{kok}/{ad}", 0o700)
        self._kilit = open(f"{kok}/kilit", "w+b")  # noqa: SIM115
        fcntl.flock(self._kilit, fcntl.LOCK_EX)
        try:
            self._kafes = Kafes(kok, {**_tarayici_ortami(kok, yol), **ekran}, sure + 60)
        except KafesHatasi:
            raise TarayiciHatasi("Oturumlu görev açılmadı: çekirdek ayrı ağ alanına izin vermiyor, site sınırı kesin "
                                 "sağlanamaz (oturumsuz görevler çalışır).") from None
        self._vekil = Vekil(self.liste, coz=self._coz, denetle=self._ip_denetle)
        self._vekil.baslat(self._kafes.dinleyici)
        ayar = _firefox_ayar_yaz(kok, self._kafes.port).read_text(encoding="utf-8")
        (p / "profil" / "user.js").write_text(
            ayar + f'user_pref("browser.download.dir", {json.dumps(kok + "/inen")});\n'
                   'user_pref("browser.download.folderList", 2);\n', encoding="utf-8", newline="\n")
        argv = [yol, *(["--headless"] if self._BASLIKSIZ else []), "-profile", str(p / "profil"), "-no-remote",
                "-new-instance", self._ILK.format(self._ilk)]
        bas = time.monotonic()
        r = self._kafes.pencere(argv, sure)
        return r, time.monotonic() - bas


def oturum_ac(ad: str, siteler, *, finans: bool = False, sure_siniri: float = 900) -> dict:
    """Görünür Firefox penceresi açar; kullanıcı giriş yapıp pencereyi kapatınca profil saklanır.

    Döner: {"ad","siteler","engellenen"}. `engellenen`: giriş sırasında istenen ama listede olmayan alan adları (giriş
    başka bir alan adından geçiyorsa oturum o ad da listeye yazılarak yeniden açılır). Yalnız kalıcı çerezler saklanır:
    kullanıcı sitede "beni hatırla"yı seçmelidir. Aynı adla yeniden çağrı girişi yeniler ve site listesini değiştirir."""
    return _oturum_ac(_GirisPenceresi, ad, siteler, finans=finans, sure_siniri=sure_siniri)


def _oturum_ac(sinif, ad: str, siteler, *, finans: bool = False, sure_siniri: float = 900) -> dict:
    p = oturum_yolu(ad)
    t = sinif(siteler, finans=finans, gorunur=True)
    if os.name == "nt" or "firefox" not in dict(motorlar()):
        raise TarayiciYok("Oturum açmak için Firefox gerekir (Linux).")
    t.oturum = ad
    yeni = not (p / "oturum.json").is_file()
    p.parent.mkdir(parents=True, exist_ok=True)
    os.chmod(p.parent, 0o700)
    (p / "profil").mkdir(parents=True, exist_ok=True)
    os.chmod(p, 0o700)
    tamam = False
    kilitli = False
    try:
        with _oturum_kilidi(p):
            kilitli = True
            try:
                r, gecen = t.pencere(p, max(5.0, float(sure_siniri)))
            finally:
                t._durdur()
                with contextlib.suppress(OSError):
                    (p / "profil" / "user.js").unlink()
                _izinleri_sik(p)
            if r["kod"] not in (0, None) and gecen < 5 and not r["zaman"]:
                raise TarayiciHatasi("Firefox penceresi açılamadı.")
            kayit = {"surum": 1, "siteler": t.liste.kayitlar, "finans": bool(finans),
                     "acildi": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
            gecici = p / "oturum.yeni"
            gecici.write_text(json.dumps(kayit, ensure_ascii=False), encoding="utf-8", newline="\n")
            os.chmod(gecici, 0o600)
            os.replace(gecici, p / "oturum.json")
            tamam = True
    finally:
        if kilitli and yeni and not tamam:
            shutil.rmtree(p, ignore_errors=True)
    return {"ad": ad, "siteler": kayit["siteler"], "engellenen": t.engellenen}
