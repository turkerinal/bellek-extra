"""Veri yerleri ve küçük dosya yardımcıları.

- Ayar ve kapsam: $XDG_CONFIG_HOME/guvenlik/ (kapsam.json 0600)
- Koşular, ağ envanteri, durum: $XDG_DATA_HOME/guvenlik/
- GUVENLIK_EV verilirse hepsi o köke taşınır (testler bunu kullanır).
"""

import contextlib
import json
import os
import secrets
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


def _atomik_yaz(yol: Path, metin: str, izin: int) -> None:
    """Yeni bir dosyaya yazıp yerine koyar: `yol` bir araçtan kalmış sembolik bağ ya da FIFO olsa da izlenmez."""
    dizin_hazirla(yol.parent)
    gecici = yol.with_name(f".{secrets.token_hex(8)}.gecici")
    fd = os.open(gecici, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), izin)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
            f.write(metin)
        os.chmod(gecici, izin)
        os.replace(gecici, yol)
    except BaseException:
        gecici.unlink(missing_ok=True)
        raise


def json_yaz(yol: Path, veri, izin=0o600):
    """Atomik yazım; dosya izni varsayılan 0600."""
    _atomik_yaz(yol, json.dumps(veri, ensure_ascii=False, indent=1) + "\n", izin)


def metin_yaz(yol: Path, metin: str, izin=0o600):
    _atomik_yaz(yol, metin, izin)


def ayar_oku() -> dict:
    """İsteğe bağlı ayar.json: {"bellek_komutu": "...", "bellek_vault": "...", "zaman_asimi_sn": 900}."""
    veri = json_oku(ayar_dosyasi(), {}) or {}
    return veri if isinstance(veri, dict) else {}
