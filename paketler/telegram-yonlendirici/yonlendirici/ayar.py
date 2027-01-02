from __future__ import annotations

import copy
import json
import math
import os
import re
import sys
import threading
import time
from pathlib import Path


def _xdg(var: str, yedek: str) -> Path:
    return Path(os.environ.get(var) or Path.home() / yedek)


AYAR_DIZINI = Path(os.environ.get("YONLENDIRICI_AYAR_DIZINI") or _xdg("XDG_CONFIG_HOME", ".config") / "telegram-yonlendirici")
DURUM_DIZINI = Path(os.environ.get("YONLENDIRICI_DURUM_DIZINI") or _xdg("XDG_STATE_HOME", ".local/state") / "telegram-yonlendirici")

VARSAYILAN: dict = {
    "dizinler": [],
    "asistan_model": {"providerID": "opencode-go", "id": "deepseek-v4.1-flash"},
    "asistan_ajan": "asistan",
    "asistan_baslik": "🤖 Telegram Asistanı",
    "isler_aralik_sn": 10,
    "is_sonucu_azami": 6000,
    "evren_base": "https://evren-llmapi.ssyz.org.tr/v1",
    "bekleme_uyari_sn": 900,
    "izleme_azami_sn": 6 * 3600,
    "takip_saat": 6,
    "takip_aralik_sn": 20,
    "tam_yetki_saat": 6,
    "uzak_onay": True,
    "komut_dogrudan_calistir": False,
    "komut_azami_sn": 300,
    "kota_kaynaklari": ["claude", "opencode-go", "evren", "agy", "codex"],
    "stt_python": "~/bellek-projects/video-yap/.venv/bin/python",
    "stt_systemd_run": True,
    "stt_azami_sn": 300,
    "stt_model": "mobiuslabsgmbh/faster-whisper-large-v3-turbo",
    "tts_url": "http://127.0.0.1:8890/v1/audio/speech",
    "sesli_yanit": True,
    "kademe_bildirim": True,
    "tts_azami_karakter": 1500,
    "tts_azami_sn": 120,
    "ffmpeg": "/usr/bin/ffmpeg",
}


def ayar_yukle() -> dict:
    ayar = copy.deepcopy(VARSAYILAN)
    p = AYAR_DIZINI / "ayar.json"
    if p.is_file():
        kullanici = json.loads(p.read_text(encoding="utf-8"))
        if not isinstance(kullanici, dict):
            raise ValueError(f"{p} bir JSON nesnesi olmalı")
        ayar.update(kullanici)
    return ayar


def ayar_dogrula(ayar: dict) -> None:
    dizinler = ayar.get("dizinler")
    if not dizinler:
        raise SystemExit(f"{AYAR_DIZINI / 'ayar.json'}: \"dizinler\" boş. Oturumların açılacağı proje dizinini yazın, "
                         'ör. {"dizinler": ["/yol/proje"]}')
    if not isinstance(dizinler, list) or not all(isinstance(d, str) and d.strip() for d in dizinler):
        raise SystemExit(f"{AYAR_DIZINI / 'ayar.json'}: \"dizinler\" dize listesi olmalı, "
                         'ör. {"dizinler": ["/yol/proje"]}')


def token_oku() -> str:
    p = AYAR_DIZINI / "token"
    if not p.is_file():
        raise FileNotFoundError(f"Telegram bot token dosyası yok: {p}")
    if p.stat().st_mode & 0o077:
        raise PermissionError(f"{p} izinleri 0600 olmalı (chmod 600)")
    t = p.read_text(encoding="utf-8").strip()
    if not re.fullmatch(r"\d+:[A-Za-z0-9_-]{8,}", t):
        raise ValueError(f"{p}: token biçimi geçersiz (beklenen: 123456789:AA..., boşluksuz tek satır)")
    return t


def _tam_sayi(x) -> bool:
    return isinstance(x, int) and not isinstance(x, bool)


def _dizin_fsync(dizin: Path) -> None:
    try:
        dfd = os.open(dizin, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(dfd)
    except OSError:
        pass
    finally:
        os.close(dfd)


def _atomik_bayt_yaz(p: Path, veri: bytes, mod: int = 0o600) -> None:
    gecici = p.with_name(f".{p.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    fd = os.open(gecici, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mod)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(veri)
            f.flush()
            os.fsync(f.fileno())
        os.replace(gecici, p)
        _dizin_fsync(p.parent)
    except BaseException:
        try:
            gecici.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def _atomik_yaz(p: Path, metin: str, mod: int = 0o600, yedekle: bool = False) -> None:
    yeni = metin.encode("utf-8")
    if yedekle:
        bak = p.with_name(p.name + ".bak")
        if p.is_file():
            try:
                _atomik_bayt_yaz(bak, p.read_bytes(), mod=mod)
            except OSError:
                pass
        elif not bak.exists():
            _atomik_bayt_yaz(bak, yeni, mod=mod)
    _atomik_bayt_yaz(p, yeni, mod=mod)


def _durum_dogrula(veri) -> dict:
    if not isinstance(veri, dict):
        raise ValueError("nesne değil")
    for alan in ("offset", "sayac"):
        if alan in veri and not _tam_sayi(veri[alan]):
            raise TypeError(f"durum alanı bozuk: {alan}")
    for alan in ("chat_id", "user_id"):
        if alan in veri and veri[alan] is not None and not _tam_sayi(veri[alan]):
            raise TypeError(f"durum alanı bozuk: {alan}")
    if "asistan_sid" in veri and veri["asistan_sid"] is not None and not isinstance(veri["asistan_sid"], str):
        raise TypeError("durum alanı bozuk: asistan_sid")
    if "asistan_oturumlari" in veri:
        ao = veri["asistan_oturumlari"]
        if not isinstance(ao, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in ao.items()):
            raise TypeError("durum alanı bozuk: asistan_oturumlari")
    if "agy_asistan_onay" in veri and not isinstance(veri["agy_asistan_onay"], bool):
        raise TypeError("durum alanı bozuk: agy_asistan_onay")
    if "sesli_yanit_modu" in veri and not isinstance(veri["sesli_yanit_modu"], bool):
        raise TypeError("durum alanı bozuk: sesli_yanit_modu")
    if "mesaj_oturum" in veri:
        m = veri["mesaj_oturum"]
        if not isinstance(m, dict) or not all(
            isinstance(k, str) and k.isascii() and k.isdigit() and isinstance(v, str)
            for k, v in m.items()
        ):
            raise TypeError("durum alanı bozuk: mesaj_oturum")
    if "isler_ofset" in veri and not _tam_sayi(veri["isler_ofset"]):
        raise TypeError("durum alanı bozuk: isler_ofset")
    if "asistan_mid" in veri and veri["asistan_mid"] is not None and not _tam_sayi(veri["asistan_mid"]):
        raise TypeError("durum alanı bozuk: asistan_mid")
    for alan in ("bekleyen", "kararlar", "izlenen", "isler", "takip"):
        if alan in veri:
            d = veri[alan]
            if not isinstance(d, dict) or not all(isinstance(k, str) and isinstance(v, dict) for k, v in d.items()):
                raise TypeError(f"durum alanı bozuk: {alan}")
    if "onayli_komutlar" in veri:
        k = veri["onayli_komutlar"]
        if not isinstance(k, list) or not all(isinstance(x, str) for x in k):
            raise TypeError("durum alanı bozuk: onayli_komutlar")
    if "islenen_guncellemeler" in veri:
        g = veri["islenen_guncellemeler"]
        if not isinstance(g, list) or not all(_tam_sayi(x) for x in g):
            raise TypeError("durum alanı bozuk: islenen_guncellemeler")
    if "bildirilen" in veri:
        b = veri["bildirilen"]
        if not isinstance(b, dict) or not all(
            isinstance(k, str) and isinstance(v, list) and all(isinstance(x, str) for x in v)
            for k, v in b.items()
        ):
            raise TypeError("durum alanı bozuk: bildirilen")
    if "son_yanit" in veri:
        sy = veri["son_yanit"]
        if not isinstance(sy, dict) or not all(
            isinstance(k, str) and (
                isinstance(v, str) or (isinstance(v, list) and all(isinstance(x, str) for x in v))
            )
            for k, v in sy.items()
        ):
            raise TypeError("durum alanı bozuk: son_yanit")
    if "tam_yetki" in veri:
        ty = veri["tam_yetki"]
        if not isinstance(ty, dict) or not all(
            isinstance(k, str) and isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)
            for k, v in ty.items()
        ):
            raise TypeError("durum alanı bozuk: tam_yetki")
    return veri


def _karantina_yolu(p: Path) -> Path:
    damga = time.strftime("%Y%m%d-%H%M%S")
    hedef = p.with_name(f"{p.name}.bozuk-{damga}")
    if not hedef.exists():
        return hedef
    for i in range(1, 100):
        aday = p.with_name(f"{p.name}.bozuk-{damga}-{i}")
        if not aday.exists():
            return aday
    return p.with_name(f"{p.name}.bozuk-{damga}-{os.getpid()}")


class Durum:
    ESLEME_SINIRI = 3000

    def __init__(self, yol: Path | None = None):
        self.yol = yol or DURUM_DIZINI / "durum.json"
        self.kilit = threading.RLock()
        self.kurtarma_notu: str | None = None
        self.v: dict = {"chat_id": None, "offset": 0,
                        "mesaj_oturum": {}, "bekleyen": {}, "sayac": 0, "islenen_guncellemeler": []}
        if self.yol.is_file():
            try:
                veri = _durum_dogrula(json.loads(self.yol.read_text(encoding="utf-8")))
                self.v.update(veri)
            except (ValueError, TypeError, UnicodeDecodeError) as e:
                yedek = _karantina_yolu(self.yol)
                os.replace(self.yol, yedek)
                _dizin_fsync(self.yol.parent)
                bak = self.yol.with_name(self.yol.name + ".bak")
                kurtarildi = False
                if bak.is_file():
                    try:
                        bak_veri = _durum_dogrula(json.loads(bak.read_text(encoding="utf-8")))
                        self.v.update(bak_veri)
                        kurtarildi = True
                        self.kurtarma_notu = f"⚠️ {self.yol.name} bozuktu ({type(e).__name__}); yedekten (.bak) kurtarıldı."
                        try:
                            _atomik_bayt_yaz(self.yol, json.dumps(self.v, ensure_ascii=False).encode("utf-8"))
                        except OSError:
                            pass
                        print(f"durum dosyası bozuk ({type(e).__name__}); {yedek} olarak ayrıldı, "
                              f"{bak.name} yedeğinden kurtarıldı", file=sys.stderr, flush=True)
                    except (ValueError, TypeError, UnicodeDecodeError, OSError):
                        try:
                            os.replace(bak, _karantina_yolu(bak))
                            _dizin_fsync(bak.parent)
                        except OSError:
                            pass
                if not kurtarildi:
                    print(f"durum dosyası bozuk ({type(e).__name__}); {yedek} olarak ayrıldı, boş durumla başlanıyor",
                          file=sys.stderr, flush=True)

    def kaydet(self) -> None:
        with self.kilit:
            self.yol.parent.mkdir(parents=True, exist_ok=True)
            m = self.v["mesaj_oturum"]
            if len(m) > self.ESLEME_SINIRI:
                for k in sorted(m, key=int)[: len(m) - self.ESLEME_SINIRI]:
                    del m[k]
            _atomik_yaz(self.yol, json.dumps(self.v, ensure_ascii=False), yedekle=True)

    def esle(self, mesaj_idleri, oturum: str) -> None:
        with self.kilit:
            for i in mesaj_idleri:
                self.v["mesaj_oturum"][str(i)] = oturum
            self.kaydet()

    def yeni_kimlik(self) -> str:
        with self.kilit:
            self.v["sayac"] += 1
            return str(self.v["sayac"])
