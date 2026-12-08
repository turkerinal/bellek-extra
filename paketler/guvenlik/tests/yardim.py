"""Test yardımcıları: geçici GUVENLIK_EV, paket yolunu sys.path'e ekleme, sahte araç üretimi."""

import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path

KOK = Path(__file__).resolve().parent.parent
if str(KOK) not in sys.path:
    sys.path.insert(0, str(KOK))

PORT = 8765  # kullanılmıyor; testler dinamik port alır


class Temel(unittest.TestCase):
    """Her test kendi geçici kökünde çalışır; gerçek ~/.config, ~/.local/share ve vault'a dokunulmaz."""

    ORTAM = ("GUVENLIK_EV", "GUVENLIK_BELLEK", "GUVENLIK_DIZIN", "PATH")

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="guvenlik-test-")
        self.ev = Path(self._tmp.name)
        self._eski = {k: os.environ.get(k) for k in self.ORTAM}
        os.environ["GUVENLIK_EV"] = str(self.ev)
        os.environ.pop("GUVENLIK_BELLEK", None)
        os.environ.pop("GUVENLIK_DIZIN", None)

    def tearDown(self):
        for k, v in self._eski.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self._tmp.cleanup()

    def betik(self, ad: str, govde: str, klasor: Path | None = None) -> Path:
        """PATH'e eklenecek çalıştırılabilir Python betiği yazar."""
        klasor = klasor or (self.ev / "bin")
        klasor.mkdir(parents=True, exist_ok=True)
        yol = klasor / ad
        yol.write_text("#!/usr/bin/env python3\n" + govde, encoding="utf-8")
        yol.chmod(yol.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
        return yol

    def path_ekle(self, klasor: Path):
        os.environ["PATH"] = f"{klasor}{os.pathsep}{os.environ.get('PATH', '')}"
