"""İsteğe bağlı Türkçe seslendirme (EMA Lightning) — kurulum yardımcıları. Yalnız standart kütüphane.

bellek 0.106.0'a kadar motorun içindeydi (`bellek ses`); artık bu ek pakettir (`ses` komutu). Yollar aynı kaldı, eski
kurulum yeniden kurulmadan tanınır:
- ayar `~/.config/bellek/ses.json`, kişisel telaffuz sözlüğü `~/.config/bellek/ses-sozluk.json`
- sanal ortam ve sunucu kopyası `~/.local/share/bellek/ses/`
- servis `~/.config/systemd/user/ema-tts.service` (`systemd --user`; root gerekmez)

Sunucu (`ses_sunucu.py`) ayrı sanal ortamda çalışır; bu paket torch içe aktarmaz. Sistem Python'una paket kurulmaz.
"""
from __future__ import annotations

import json
import os
import shutil
import urllib.error
import urllib.request
from pathlib import Path

__version__ = "1.3.0"

PORT = 8890
SERVICE = "ema-tts.service"
MODEL = "ema-lightning"
VOICE = "ema"
STT_MODEL = "tinyasr"
SUNUCU_STT_DOSYALARI = ("__init__.py", "stt.py", "stt_isci.py", "stt_kilit.json")
TORCH_INDEX = "https://download.pytorch.org/whl/cpu"  # CPU derlemesi: ~0,2 GB indirme, GPU'ya ihtiyaç yok
# normalizer-tr: EMA'nın metin normalleştiricisi (ema-lightning yalnız >=0.6 ister). 0.9.0 sıra sayılarını kendisi
# okur; `ses kur` yeniden çalışınca eski kurulum da yükselir.
PIP_PACKAGES = ("ema-lightning", "normalizer-tr>=0.9.0", "soundfile")


def _xdg(var: str, default: str) -> Path:
    v = os.environ.get(var, "")
    return Path(v) if v and os.path.isabs(v) else Path.home() / default


def config_path() -> Path:
    return _xdg("XDG_CONFIG_HOME", ".config") / "bellek" / "ses.json"


def data_dir() -> Path:
    return _xdg("XDG_DATA_HOME", ".local/share") / "bellek" / "ses"


def unit_path() -> Path:
    return _xdg("XDG_CONFIG_HOME", ".config") / "systemd" / "user" / SERVICE


def server_source() -> Path:
    return Path(__file__).resolve().parent / "ses_sunucu.py"


def sunucu_kopyala() -> Path:
    kaynak = server_source().parent
    hedef = data_dir() / "paket" / "ses"
    hedef.mkdir(parents=True, exist_ok=True)
    for ad in SUNUCU_STT_DOSYALARI:
        shutil.copy2(kaynak / ad, hedef / ad)
    sunucu = data_dir() / "ses_sunucu.py"
    shutil.copy2(server_source(), sunucu)
    return sunucu


def load_config() -> dict | None:
    try:
        cfg = json.loads(config_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return cfg if isinstance(cfg, dict) and cfg.get("enabled") is True else None


def install_steps(vpy: str) -> list[list[str]]:
    pip = [vpy, "-m", "pip", "--disable-pip-version-check", "install", "-q"]
    return [pip + ["torch", "--index-url", TORCH_INDEX], pip + list(PIP_PACKAGES)]


def _systemd_unit_arg(s: str) -> str:
    s = s.replace("%", "%%")
    if not any(c in s for c in ' \t"\'\\'):
        return s
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


def unit_text(vpy: str, server: str, port: int, *, hata_bildir: bool = False) -> str:
    on_fail = "OnFailure=hata-bildir@%n.service\n" if hata_bildir else ""
    return ("[Unit]\nDescription=EMA Lightning Türkçe TTS (ses, OpenAI uyumlu, yalnız 127.0.0.1)\n"
            f"{on_fail}\n"
            f"[Service]\nExecStart={_systemd_unit_arg(vpy)} -I {_systemd_unit_arg(server)} --port {int(port)}\n"
            "Restart=on-failure\nNice=5\n\n"
            "[Install]\nWantedBy=default.target\n")


def openchamber_fields(port: int) -> dict:
    """OpenChamber → Ayarlar → Ses → Özel (OpenAI uyumlu) alanları (oynatma ayarı arayüzün yerel deposundadır)."""
    return {"Sağlayıcı": "Özel (OpenAI uyumlu)", "Sunucu URL": f"http://127.0.0.1:{int(port)}/v1",
            "TTS modeli": MODEL, "Ses": VOICE}


def info(port: int) -> dict | None:
    """Sunucunun /health yanıtı (ok, loaded, idle_minutes…); sunucu kapalıysa None. Yalnız 127.0.0.1."""
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{int(port)}/health", timeout=2) as res:
            d = json.loads(res.read())
    except (OSError, ValueError, urllib.error.URLError):
        return None
    return d if isinstance(d, dict) and d.get("ok") is True else None
