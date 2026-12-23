"""Veri yerleri ve küçük dosya yardımcıları.

- Ayar ve kapsam: $XDG_CONFIG_HOME/guvenlik/ (kapsam.json 0600)
- Koşular, ağ envanteri, durum: $XDG_DATA_HOME/guvenlik/
- GUVENLIK_EV verilirse hepsi o köke taşınır (testler bunu kullanır).
"""

import contextlib
import json
import os
from pathlib import Path

try:
    import fcntl
except ImportError:
    fcntl = None


def _xdg(degisken, varsayilan):
    deger = os.environ.get(degisken)
    if deger and os.path.isabs(deger):
        return Path(deger)
    return Path.home() / varsayilan


def ayar_dizini() -> Path:
    ev = os.environ.get("GUVENLIK_EV")
    if ev:
        return Path(ev) / "ayar"
    return _xdg("XDG_CONFIG_HOME", ".config") / "guvenlik"


def veri_dizini() -> Path:
    ev = os.environ.get("GUVENLIK_EV")
    if ev:
        return Path(ev) / "veri"
    return _xdg("XDG_DATA_HOME", ".local/share") / "guvenlik"


def kapsam_dosyasi() -> Path:
    return ayar_dizini() / "kapsam.json"


def ayar_dosyasi() -> Path:
    return ayar_dizini() / "ayar.json"


def kosular_dizini() -> Path:
    return veri_dizini() / "kosular"


def ag_dizini() -> Path:
    return veri_dizini() / "ag"


def durum_dosyasi() -> Path:
    return veri_dizini() / "durum.json"


def dizin_hazirla(yol: Path) -> Path:
    yol.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(yol, 0o700)
    except OSError:
        pass
    return yol


@contextlib.contextmanager
def kilit(yol: Path):
    """`yol` için oku-değiştir-yaz boyunca tek süreç."""
    dizin_hazirla(yol.parent)
    fd = os.open(yol.with_suffix(".kilit"), os.O_RDWR | os.O_CREAT, 0o600)
    try:
        if fcntl:
            fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def json_oku(yol: Path, varsayilan=None):
    try:
        with open(yol, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return varsayilan
    except (OSError, ValueError, RecursionError):
        return varsayilan


def json_yaz(yol: Path, veri, izin=0o600):
    """Atomik yazım; dosya izni varsayılan 0600."""
    dizin_hazirla(yol.parent)
    gecici = yol.with_name(yol.name + ".gecici")
    fd = os.open(gecici, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, izin)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(veri, f, ensure_ascii=False, indent=1)
        f.write("\n")
    os.chmod(gecici, izin)
    os.replace(gecici, yol)


def metin_yaz(yol: Path, metin: str, izin=0o600):
    dizin_hazirla(yol.parent)
    fd = os.open(yol, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, izin)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(metin)


def ayar_oku() -> dict:
    """İsteğe bağlı ayar.json: {"bellek_komutu": "...", "bellek_vault": "...", "zaman_asimi_sn": 900}."""
    veri = json_oku(ayar_dosyasi(), {}) or {}
    return veri if isinstance(veri, dict) else {}
