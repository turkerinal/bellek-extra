"""Birleşik arka uç: OpenCode, Claude Code ve agy oturumlarını tek arayüzde toplar.

Oturum kimliği hangi arka uca gittiğini söyler (`cc_…` Claude Code, `agy_…` agy, gerisi OpenCode). Yeni oturum
model sağlayıcısına göre açılır: `claude-code/<model>` Claude Code CLI'si, `agy/<model>` Antigravity CLI'si, öteki
her sağlayıcı OpenCode. OpenCode kurulu değilse ya da `arka_uclar` ayarında yoksa yalnız CLI'ler kullanılır; böylece
yalnız Claude Code ya da yalnız agy kullanan biri de bot ile asistanı çalıştırabilir.
"""

from __future__ import annotations

import shutil

from .cli_oturum import ONEK, CliArkaUc, saglayici
from .opencode import OpenCode, OpenCodeHata, ServisHata, oturum_calisiyor_mu

ARKA_UCLAR = ("opencode", "claude-code", "agy")


def arka_uc_adi(saglayici_id: str | None) -> str:
    """Sağlayıcı kimliğinin arka ucu: 'claude-code', 'agy' ya da 'opencode'."""
    return saglayici_id if saglayici_id in ONEK else "opencode"


def oturum_arka_ucu(sid: str | None) -> str:
    """Oturum kimliğinin arka ucu: 'claude-code', 'agy' ya da 'opencode'."""
    return saglayici(sid or "") or "opencode"


def etkin_arka_uclar(ayar: dict) -> list[str]:
    """Ayardaki `arka_uclar` (yoksa kurulu CLI'ler): sırası önemsizdir; yalnız hangilerinin açık olduğunu söyler."""
    liste = ayar.get("arka_uclar")
    if isinstance(liste, list) and liste:
        return [a for a in liste if a in ARKA_UCLAR]
    ikili = {"opencode": "opencode", "claude-code": "claude", "agy": "agy"}
    return [a for a in ARKA_UCLAR if shutil.which(ikili[a])]


def sohbet_modeli(m: dict) -> bool:
    """Botun /model'i ve asistan-oc ile aynı süzgeç: yalnız açık sohbet modelleri."""
    return isinstance(m, dict) and m.get("type", "chat") == "chat" and m.get("enabled", True) is not False


def asistan_modeli(ayar: dict, etkin: list[str]) -> dict | None:
    """Ayardaki asistan modeli; arka ucu kapalıysa kurulu CLI'ye düşer (yalnız Claude Code ya da yalnız agy kullanan
    biri ayarı değiştirmeden başlayabilsin): önce Claude Code sonnet, sonra agy gemini-4-neon-low."""
    m = ayar.get("asistan_model")
    sag = (m or {}).get("providerID")
    if sag in ONEK and sag in etkin:
        return m
    if m and sag not in ONEK and "opencode" in etkin:
        return m
    if "claude-code" in etkin:
        return {"providerID": "claude-code", "id": "sonnet"}
    if "agy" in etkin:
        return {"providerID": "agy", "id": "gemini-4-neon-low"}
    return m


def agy_suz(uc, liste: list[dict]) -> tuple[list[dict], str | None]:
    """agy'nin artık vermediği modeli listeden çıkarır; sessizce düşmesin diye uyarı metni de döner."""
    yok = uc.agy_listede_yok() if hasattr(uc, "agy_listede_yok") else []
    if not yok:
        return liste, None
    return ([m for m in liste if not (m.get("providerID") == "agy" and m.get("id") in yok)],
            f"agy'nin model listesinde yok, seçilemez: {', '.join(yok)} "
            "(`agy models` ile bakıp ayardaki `agy_modelleri` ya da AGY_ONERI güncellenmeli).")


class Bilesik:
    def __init__(self, ayar: dict, oc: OpenCode | None = None, cli: CliArkaUc | None = None, isci: bool = False):
        """`isci=True` yalnız botta: CLI turlarının işçi süreçlerini bot başlatır (asistan-oc yalnız kuyruğa yazar)."""
        self.ayar = ayar
        self.etkin = etkin_arka_uclar(ayar)
        self.oc = oc if oc is not None else (OpenCode() if "opencode" in self.etkin else None)
        if cli is None:
            from .cli_oturum import isci_baslat
            cli = CliArkaUc(ayar, baslat=isci_baslat if isci else None)
        self.cli = cli

    def uyandir(self) -> list[str]:
        return self.cli.uyandir()

    # --- yönlendirme
    def _hedef(self, sid: str):
        if saglayici(sid):
            return self.cli
        if self.oc is None:
            raise OpenCodeHata(f"OpenCode arka ucu kapalı; oturum yok: {sid}", "SessionNotFoundError")
        return self.oc

    def _oc_gerekli(self) -> OpenCode:
        if self.oc is None:
            raise OpenCodeHata("OpenCode arka ucu kapalı (arka_uclar ayarı ya da opencode kurulu değil)")
        return self.oc

    # --- oturumlar
    def oturumlar(self, dizin: str, sinir: int = 40) -> list[dict]:
        liste: list[dict] = []
        if self.oc is not None:
            liste += self.oc.oturumlar(dizin, sinir)
        liste += self.cli.oturumlar(dizin, sinir)
        liste.sort(key=lambda o: (o.get("time") or {}).get("updated") or 0, reverse=True)
        return liste[:sinir]

    def oturum(self, sid: str) -> dict:
        return self._hedef(sid).oturum(sid)

    def oturum_ac(self, dizin: str, model: dict | None, ajan: str | None, *, agy_onay: bool = False) -> dict:
        sag = (model or {}).get("providerID")
        if sag in ONEK:
            if sag not in self.etkin:
                raise OpenCodeHata(f"{sag} arka ucu kapalı (arka_uclar ayarı)")
            if sag == "agy" and ajan == "asistan" and not (agy_onay or self.ayar.get("agy_asistan_onay") is True):
                raise OpenCodeHata(
                    "agy asistan olarak açık onay olmadan kullanılmaz: Google SSS'si agy'yi üçüncü taraf yazılıma "
                    "sarmayı kişisel planlarda desteklemiyor (hesap askıya alınabilir) ve her Telegram mesajı agy'ye "
                    "gider. Riski kabul ediyorsanız ayar.json'a \"agy_asistan_onay\": true yazın ya da asistanı "
                    "Claude Code/OpenCode modeliyle çalıştırın (agy iş oturumları onaysız açılır).")
            return self.cli.oturum_ac(dizin, model, ajan)
        return self._oc_gerekli().oturum_ac(dizin, model, ajan)

    def modeller(self, dizin: str) -> list[dict]:
        liste: list[dict] = []
        if self.oc is not None:
            liste += self.oc.modeller(dizin)
        liste += [m for m in self.cli.modeller(dizin) if m.get("providerID") in self.etkin]
        return liste

    def modeller_ayrintili(self, dizin: str) -> tuple[list[dict], list[str]]:
        """Modeller + katalog uyarıları. Bir arka ucun kataloğu okunamaz ya da boş dönerse öteki arka uçların
        modelleri yine listelenir ve eksiklik uyarı olarak söylenir (sessizce eksilmez). Açılıştan hemen sonra
        OpenCode `/api/model` hata vermeden boş liste dönebiliyor (2026-12-20: menüde yalnız agy ve claude-code)."""
        liste: list[dict] = []
        uyarilar: list[str] = []
        if self.oc is not None:
            try:
                oc_liste = self.oc.modeller(dizin)
            except OpenCodeHata as e:
                oc_liste = []
                uyarilar.append(f"OpenCode model kataloğu okunamadı; OpenCode modelleri listede yok ({str(e)[:160]}).")
            else:
                if not [m for m in oc_liste if sohbet_modeli(m)]:
                    uyarilar.append("OpenCode model kataloğu boş döndü (servis yeni açılmış ya da ağ henüz yok "
                                    "olabilir); OpenCode modelleri listede yok, biraz sonra yeniden deneyin.")
            liste += oc_liste
        cli = self.cli.modeller(dizin)
        liste += [m for m in cli if m.get("providerID") in self.etkin]
        for sag, ikili in (("claude-code", "claude"), ("agy", "agy")):
            if sag in self.etkin and not any(m.get("providerID") == sag for m in cli):
                uyarilar.append(f"{sag} etkin ama {ikili} CLI'si bulunamadı (PATH); {sag} modelleri listede yok.")
        return liste, uyarilar

    def agy_listede_yok(self) -> list[str]:
        return self.cli.agy_listede_yok() if "agy" in self.etkin else []

    def gecis_engeli(self, sid: str, saglayici_id: str) -> str | None:
        """Süren `sid` oturumu `saglayici_id` modeline geçemiyorsa nedeni; geçebiliyorsa None (model_degistir kuralı)."""
        kendi = saglayici(sid)
        if kendi:
            if saglayici_id != kendi:
                return (f"{kendi} oturumu yalnız kendi CLI modelleri arasında geçer; {saglayici_id} modeliyle "
                        "yeni iş olarak açılabilir")
            return None
        if saglayici_id in ONEK:
            return (f"OpenCode oturumu bir CLI modeline ({saglayici_id}) geçirilemez; {saglayici_id} modeliyle "
                    "yeni iş olarak açılabilir")
        return None

    def model_degistir(self, sid: str, ref: dict) -> None:
        h = self._hedef(sid)
        if h is self.oc and (ref or {}).get("providerID") in ONEK:
            raise OpenCodeHata("OpenCode oturumu bir CLI modeline geçirilemez; o CLI için yeni oturum açın")
        h.model_degistir(sid, ref)

    def baslik_ver(self, sid: str, baslik: str) -> None:
        self._hedef(sid).baslik_ver(sid, baslik)

    def gonder(self, sid: str, metin: str, mesaj_id: str | None = None, teslim: str | None = None) -> dict:
        h = self._hedef(sid)
        return h.gonder(sid, metin, mesaj_id, teslim=teslim) if teslim else h.gonder(sid, metin, mesaj_id)

    def mesajlar(self, sid: str, sinir: int = 40, tur: str | None = None, sira: str = "desc") -> list[dict]:
        return self._hedef(sid).mesajlar(sid, sinir, tur, sira)

    def mesaj_sayfasi(self, sid: str, sinir: int = 100, imlec: str | None = None):
        return self._hedef(sid).mesaj_sayfasi(sid, sinir, imlec)

    def calisanlar(self) -> set[str]:
        kume = set(self.cli.calisanlar())
        if self.oc is not None:
            kume |= self.oc.calisanlar()
        return kume

    def calisiyor(self, sid: str) -> bool:
        """Tek oturum çalışıyor mu? Yalnız o oturumun arka ucuna sorar: OpenCode erişilemezken CLI oturumu yine
        yanıtlanır (calisanlar() bütün arka uçlara sorar, biri düşünce hepsi düşer)."""
        h = self._hedef(sid)
        return h.calisiyor(sid) if h is self.cli else sid in h.calisanlar()

    def servis_aktif(self) -> list[dict]:
        """OpenCode servisindeki çalışan oturumlar + çalışan CLI oturumları. OpenCode kapalıysa yalnız CLI'ler
        (uyarısız); OpenCode etkin ama erişilemiyorsa ServisHata (panel uyarı gösterir)."""
        cli = self.cli.servis_aktif()
        if self.oc is None:
            return cli
        return self.oc.servis_aktif() + cli

    def calisan_oturumlar(self) -> tuple[list[dict], str]:
        """Tüm etkin arka uçlardan (OpenCode, Claude Code, agy) ortak çalışan oturum listesi + olası uyarı.
        OpenCode servisine erişilemezse çalışan CLI oturumları korunur ve tek satır uyarı döner."""
        sonuc: list[dict] = []
        uyari = ""
        if self.oc is not None:
            oc_liste, uyari = _tek_arka_uc_calisanlar(self.oc)
            if oc_liste:
                sonuc.extend(oc_liste)
        sonuc.extend(_suz_aktif(self.cli.servis_aktif()))
        return _tekillestir(sonuc), uyari

    def gelen_kutusu(self, sid: str) -> list[dict]:
        return self._hedef(sid).gelen_kutusu(sid)

    def izinler(self, sid: str) -> list[dict]:
        return self._hedef(sid).izinler(sid)

    def izin_yanitla(self, sid: str, izin_id: str, karar: str) -> None:
        self._hedef(sid).izin_yanitla(sid, izin_id, karar)

    def formlar(self, sid: str) -> list[dict]:
        return self._hedef(sid).formlar(sid)

    def form(self, sid: str, form_id: str) -> dict:
        return self._hedef(sid).form(sid, form_id)

    def form_yanitla(self, sid: str, form_id: str, yanit: dict) -> None:
        self._hedef(sid).form_yanitla(sid, form_id, yanit)

    def bekleyen_formlar(self, dizinler) -> list[dict]:
        """OpenCode'un formları ve CLI oturumlarının tur sonu soruları."""
        return (self.oc.bekleyen_formlar(dizinler) if self.oc is not None else []) + self.cli.bekleyen_formlar(dizinler)

    def durdur(self, sid: str) -> bool:
        return self._hedef(sid).durdur(sid)


def _suz_aktif(liste) -> list[dict]:
    return [o for o in liste if isinstance(o, dict) and isinstance(o.get("id"), str)
            and oturum_calisiyor_mu(o, servis_kaydi=True)]


def _tekillestir(liste: list[dict]) -> list[dict]:
    gorulen: set[str] = set()
    sonuc: list[dict] = []
    for o in liste:
        sid = o.get("id")
        if sid and sid not in gorulen:
            gorulen.add(sid)
            sonuc.append(o)
    return sonuc


def _tek_arka_uc_calisanlar(arka_uc) -> tuple[list[dict] | None, str]:
    fn = getattr(arka_uc, "servis_aktif", None)
    if callable(fn):
        try:
            liste = fn()
        except ServisHata:
            return None, "⚠️ OpenCode servisine ulaşılamadı; yalnız botun izlediği işler gösteriliyor."
        except Exception:  # noqa: BLE001 — panel hiçbir koşulda düşmesin
            return None, "⚠️ OpenCode servisi okunamadı; yalnız botun izlediği işler gösteriliyor."
        if not isinstance(liste, list):
            return None, "⚠️ OpenCode servisi beklenmeyen yanıt verdi; yalnız botun izlediği işler gösteriliyor."
        return _tekillestir(_suz_aktif(liste)), ""
    try:
        kimlikler = sorted(arka_uc.calisanlar())
    except OpenCodeHata:
        return None, ""
    sonuc: list[dict] = []
    for sid in kimlikler:
        try:
            o = arka_uc.oturum(sid)
        except OpenCodeHata:
            o = {"id": sid}
        if isinstance(o, dict) and o.get("id"):
            if oturum_calisiyor_mu(o, servis_kaydi=True):
                sonuc.append(o)
    return _tekillestir(sonuc), ""


def calisan_oturumlar(oc) -> tuple[list[dict] | None, str]:
    """Telegram /calisan ile asistan-oc (liste/durum) için ortak çalışan oturum kaynağı.

    Bilesik, OpenCode, CliArkaUc ya da test sarmalayıcıları ile çalışır. Dönen ilk değer oturum sözlükleri
    listesi (servis okunamadıysa None), ikinci değer olası tek satır uyarıdır.
    """
    fn = getattr(oc, "calisan_oturumlar", None)
    if callable(fn):
        return fn()
    return _tek_arka_uc_calisanlar(oc)


__all__ = ["Bilesik", "arka_uc_adi", "oturum_arka_ucu", "etkin_arka_uclar", "sohbet_modeli",
           "calisan_oturumlar", "ARKA_UCLAR", "ServisHata"]
