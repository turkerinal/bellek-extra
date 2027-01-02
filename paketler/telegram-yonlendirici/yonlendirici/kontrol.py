"""`python3 -m yonlendirici kontrol`: kurulumu baştan sona salt okunur denetler, her sorun için ne yapılacağını söyler.

Hiçbir dosya yazmaz, hiçbir ayarı değiştirmez. Token yazdırılmaz; Telegram'a yalnız `getMe` sorulur (botun adını
göstermek için, `--cevrimdisi` ile atlanır). Çıkış kodu: sorun (✗) yoksa 0, varsa 1.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

from . import ayar as A
from . import golge as GOLGE

TAMAM, UYARI, HATA, BILGI = "✓", "⚠", "✗", "ℹ"
SERVIS_ADI = "telegram-yonlendirici"


class Rapor:
    def __init__(self):
        self.satirlar: list[tuple[str, str, str]] = []

    def ekle(self, isaret: str, baslik: str, cozum: str = "") -> None:
        self.satirlar.append((isaret, baslik, cozum))

    @property
    def hata_var(self) -> bool:
        return any(i == HATA for i, _, _ in self.satirlar)

    def metin(self) -> str:
        cikti = []
        for isaret, baslik, cozum in self.satirlar:
            cikti.append(f"{isaret} {baslik}")
            if cozum:
                cikti.append(f"    → {cozum}")
        hata = sum(1 for i, _, _ in self.satirlar if i == HATA)
        uyari = sum(1 for i, _, _ in self.satirlar if i == UYARI)
        if hata:
            cikti.append(f"\n{hata} sorun, {uyari} uyarı. Önce ✗ satırlarını düzeltin, sonra yeniden çalıştırın.")
        elif uyari:
            cikti.append(f"\nSorun yok, {uyari} uyarı.")
        else:
            cikti.append("\nHer şey yerinde.")
        return "\n".join(cikti)


def _ayar(r: Rapor) -> dict | None:
    p = A.AYAR_DIZINI / "ayar.json"
    if not p.is_file():
        r.ekle(HATA, f"Ayar dosyası yok: {p}",
               f"mkdir -p {A.AYAR_DIZINI} && echo '{{\"dizinler\": [\"/yol/proje\"]}}' > {p}")
        return None
    try:
        ayar = A.ayar_yukle()
    except (ValueError, OSError) as e:
        konum = f" (satır {e.lineno})" if isinstance(e, json.JSONDecodeError) else ""
        r.ekle(HATA, f"Ayar dosyası okunamadı{konum}: {p}", "JSON biçimini düzeltin (virgül, tırnak, süslü ayraç).")
        return None
    dizinler = ayar.get("dizinler")
    if not dizinler or not isinstance(dizinler, list) or not all(isinstance(d, str) and d.strip() for d in dizinler):
        r.ekle(HATA, "Ayarda \"dizinler\" boş ya da geçersiz",
               'Oturumların açılacağı proje dizinini yazın, ör. {"dizinler": ["/yol/proje"]}')
        return ayar
    eksik = [d for d in dizinler if not Path(d).expanduser().is_dir()]
    if eksik:
        r.ekle(HATA, "Ayardaki dizin bulunamadı: " + ", ".join(eksik), "Yolu düzeltin ya da dizini oluşturun.")
    else:
        r.ekle(TAMAM, f"Ayar: {len(dizinler)} dizin, ilki {dizinler[0]}")
    return ayar


def _token(r: Rapor) -> str | None:
    p = A.AYAR_DIZINI / "token"
    try:
        token = A.token_oku()
    except FileNotFoundError:
        r.ekle(HATA, f"Bot token dosyası yok: {p}",
               f"@BotFather'dan /newbot ile token alın; install -m 600 /dev/null {p} ve token'ı o dosyaya yazın.")
        return None
    except PermissionError:
        r.ekle(HATA, f"Token dosyasını başkaları okuyabiliyor: {p}", f"chmod 600 {p}")
        return None
    except (ValueError, OSError):
        r.ekle(HATA, f"Token biçimi geçersiz: {p}", "Tek satır, boşluksuz olmalı (123456789:AA… biçiminde).")
        return None
    r.ekle(TAMAM, "Bot token dosyası yerinde (0600)")
    return token


def _telegram(r: Rapor, token: str, tg_yap) -> None:
    from .telegram import TelegramHata
    try:
        ben = tg_yap(token).cagir("getMe", zaman_asimi=15) or {}
    except TelegramHata as e:
        if getattr(e, "kod", None) == 401:
            r.ekle(HATA, "Telegram token'ı kabul etmedi", "@BotFather'da /token ile yeni token alıp dosyaya yazın.")
        else:
            r.ekle(UYARI, f"Telegram'a ulaşılamadı ({e})", "İnternet bağlantısını denetleyin; sonra yeniden deneyin.")
        return
    ad = ben.get("username") if isinstance(ben, dict) else None
    r.ekle(TAMAM, f"Telegram botu: @{ad}" if ad else "Telegram botu yanıt veriyor")


def _arka_uclar(r: Rapor, ayar: dict, which) -> list[str]:
    from .arka_uc import ARKA_UCLAR
    ikili = {"opencode": "opencode", "claude-code": "claude", "agy": "agy"}
    liste = ayar.get("arka_uclar")
    if isinstance(liste, list) and liste:  # arka_uc.etkin_arka_uclar ile aynı kural, which dışarıdan
        etkin = [a for a in liste if a in ARKA_UCLAR]
        bilinmeyen = [str(a) for a in liste if a not in ARKA_UCLAR]
        if bilinmeyen:
            r.ekle(UYARI, "Ayardaki \"arka_uclar\" içinde tanınmayan ad: " + ", ".join(bilinmeyen),
                   "Geçerli adlar: " + ", ".join(ARKA_UCLAR))
    else:
        etkin = [a for a in ARKA_UCLAR if which(ikili[a])]
    if not etkin:
        r.ekle(HATA, "Hiçbir arka uç bulunamadı (opencode, claude, agy)",
               "En az birini kurun ve PATH'e ekleyin; ya da ayardaki \"arka_uclar\" listesini düzeltin.")
        return etkin
    eksik = [a for a in etkin if not which(ikili.get(a, a))]
    r.ekle(TAMAM, "Arka uçlar: " + ", ".join(etkin))
    if eksik:
        r.ekle(HATA, "Ayarda açık ama PATH'te yok: " + ", ".join(eksik),
               "CLI'yi kurun ya da \"arka_uclar\" listesinden çıkarın.")
    m = ayar.get("asistan_model")
    if isinstance(m, dict) and m.get("providerID") == "agy" and ayar.get("agy_asistan_onay") is not True:
        r.ekle(UYARI, "asistan_model agy ama agy_asistan_onay yok: asistan başka modele düşer",
               "README'deki agy uyarısını okuyun; riski kabul ediyorsanız ayara \"agy_asistan_onay\": true yazın.")
    return etkin


def _asistan(r: Rapor, ayar: dict, etkin: list[str], which) -> None:
    if which("asistan-oc"):
        r.ekle(TAMAM, "asistan-oc PATH'te")
    else:
        r.ekle(HATA, "asistan-oc PATH'te yok: asistan iş açamaz",
               "AGENTS.md 3. adım: sablon/asistan-oc'u ~/.local/bin/asistan-oc olarak kurun.")
    if "opencode" in etkin:
        ajan = Path(A._xdg("XDG_CONFIG_HOME", ".config")) / "opencode" / "agents" / "asistan.md"
        if ajan.is_file() or ayar.get("asistan_yonerge"):
            r.ekle(TAMAM, "OpenCode asistan ajanı yerinde")
        else:
            r.ekle(UYARI, f"OpenCode asistan ajanı yok: {ajan}", f"cp sablon/asistan.md {ajan}")
    if any(a in etkin for a in ("claude-code", "agy")):
        from .cli_oturum import asistan_yonergesi
        from .opencode import OpenCodeHata
        try:
            asistan_yonergesi(ayar, "kontrol")
            r.ekle(TAMAM, "CLI asistan yönergesi bulundu")
        except OpenCodeHata:
            r.ekle(HATA, "CLI asistan yönergesi bulunamadı", "Ayarda \"asistan_yonerge\" yolunu düzeltin.")


def _cihazlar(r: Rapor, ayar: dict) -> None:
    from .cihazlar import iki_cihaz
    try:
        c = iki_cihaz(ayar)
    except ValueError as e:
        r.ekle(HATA, str(e), "README \"İki cihaz\" bölümündeki örneğe göre düzeltin.")
        return
    if c:
        r.ekle(TAMAM, f"İki cihaz: bu cihaz {c['ad']} ({c['rol']}), öteki {c['es_ad']}")


def _eslesme(r: Rapor) -> None:
    yol = A.DURUM_DIZINI / "durum.json"
    try:
        veri = json.loads(yol.read_text(encoding="utf-8")) if yol.is_file() else {}
    except (OSError, ValueError):
        r.ekle(UYARI, f"Durum dosyası okunamadı: {yol}", "Bot açılışta yedekten kurtarır; sorun sürerse günlüğe bakın.")
        return
    if isinstance(veri, dict) and veri.get("chat_id"):
        r.ekle(TAMAM, "Telegram hesabı eşleşmiş")
    else:
        r.ekle(UYARI, "Telegram hesabı henüz eşleşmemiş",
               "python3 -m yonlendirici eslestir ve gösterilen kodu Telegram'da /start <kod> olarak yazın.")


def _servis(r: Rapor, which, calistir) -> None:
    birim = Path(A._xdg("XDG_CONFIG_HOME", ".config")) / "systemd" / "user" / f"{SERVIS_ADI}.service"
    if not which("systemctl"):
        r.ekle(BILGI, "systemd yok: bot ön planda çalışır", "python3 -m yonlendirici calistir")
        return
    if not birim.exists():
        r.ekle(UYARI, "systemd servisi kurulmamış",
               "python3 -m yonlendirici servis && systemctl --user daemon-reload && "
               f"systemctl --user enable --now {SERVIS_ADI}")
        return
    try:
        durum = calistir(["systemctl", "--user", "is-active", SERVIS_ADI]).strip()
    except (OSError, subprocess.SubprocessError):
        durum = "bilinmiyor"
    if durum == "active":
        r.ekle(TAMAM, "Servis çalışıyor")
    else:
        r.ekle(UYARI, f"Servis çalışmıyor ({durum or 'bilinmiyor'})",
               f"systemctl --user restart {SERVIS_ADI}; neden için: journalctl --user -u {SERVIS_ADI} -n 30")


def _ses(r: Rapor, ayar: dict, calistir) -> None:
    eksik = []
    if not Path(str(ayar.get("ffmpeg") or "")).expanduser().is_file():
        eksik.append("ffmpeg")
    whisper = Path(str(ayar.get("stt_python") or "")).expanduser().is_file()
    if GOLGE.ses_modeli(ayar) == "tinyasr":
        tinyasr = GOLGE.tinyasr_hazir(ayar, calistir)
        if not tinyasr and not whisper:
            eksik.append("TinyASR (ses paketi: ses kur)")
        elif not eksik and tinyasr:
            r.ekle(TAMAM, "Sesli mesajları TinyASR çözer" + ("; yedeği Whisper" if whisper else ""))
            return
        elif not eksik:
            r.ekle(UYARI, "TinyASR hazır değil, sesli mesajları yedek Whisper çözüyor",
                   "TinyASR için ses paketini kurun (ses kur) ve `ses stt durum` ile bakın; "
                   "Whisper'da kalmak isterseniz ayara \"ses\": {\"model\": \"whisper\"} yazın.")
            return
    elif not whisper:
        eksik.append("stt_python (faster-whisper)")
    if eksik:
        r.ekle(BILGI, "Sesli mesaj çözülemez, eksik: " + ", ".join(eksik),
               "Sesli mesaj isterseniz README \"Sesli mesaj\" bölümüne bakın; metin mesajları etkilenmez.")
    else:
        r.ekle(TAMAM, "Sesli mesaj için ffmpeg ve STT Python'u yerinde")


def _calistir(argv: list[str]) -> str:
    return subprocess.run(argv, capture_output=True, text=True, timeout=10).stdout


def denetle(cevrimdisi: bool = False, which=shutil.which, calistir=_calistir, tg_yap=None) -> Rapor:
    r = Rapor()
    if sys.version_info < (3, 10):
        r.ekle(HATA, f"Python {sys.version.split()[0]}: 3.10 ya da üstü gerekir", "Daha yeni bir Python kurun.")
    ayar = _ayar(r)
    token = _token(r)
    if token and not cevrimdisi:
        if tg_yap is None:
            from .telegram import Telegram as tg_yap  # noqa: N813
        _telegram(r, token, tg_yap)
    if ayar is not None:
        _cihazlar(r, ayar)
        etkin = _arka_uclar(r, ayar, which)
        _asistan(r, ayar, etkin, which)
    _eslesme(r)
    _servis(r, which, calistir)
    if ayar is not None:
        _ses(r, ayar, calistir)
    return r


def ana(argv: list[str]) -> int:
    r = denetle(cevrimdisi="--cevrimdisi" in argv)
    print(r.metin())
    return 1 if r.hata_var else 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(ana(sys.argv[1:]))
