"""Test yardımcıları: geçici GUVENLIK_EV, paket yolunu sys.path'e ekleme, sahte araç üretimi."""

import json
import os
import re
import shutil
import stat
import sys
import tempfile
import unittest
from pathlib import Path

KOK = Path(__file__).resolve().parent.parent
if str(KOK) not in sys.path:
    sys.path.insert(0, str(KOK))



def _ag_kilidi(olay, args):
    """Testler yalnız bu makineyle konuşur: yamalanmamış bir çağrı gerçek ağa istek göndermeden burada düşer."""
    if olay in ("socket.getaddrinfo", "socket.gethostbyname", "socket.gethostbyaddr"):
        if olay != "socket.gethostbyaddr" and re.fullmatch(r"[0-9.]+|[0-9a-f]*:[0-9a-f:.%]*", str(args[0])):
            return  # sayısal adres DNS'e sorulmaz
        adres = (args[0], "ad çözme")
    elif olay in ("socket.connect", "socket.sendto"):
        adres = args[-1]
    else:
        return
    if isinstance(adres[0], bytes):
        adres = (adres[0].decode("ascii", "replace"), *adres[1:])
    if isinstance(adres, tuple) and adres[0] is not None and not str(adres[0]).startswith("127.") and adres[0] not in (
            "localhost", "::1", ""):
        raise AssertionError(f"test gerçek ağa çıkmaya çalıştı: {adres[0]}:{adres[1]}")


sys.addaudithook(_ag_kilidi)

PORT = 8765  # kullanılmıyor; testler dinamik port alır


class Temel(unittest.TestCase):
    """Her test kendi geçici kökünde çalışır; gerçek ~/.config, ~/.local/share ve vault'a dokunulmaz."""

    ORTAM = ("GUVENLIK_EV", "GUVENLIK_BELLEK", "GUVENLIK_DIZIN", "PATH")

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="guvenlik-test-")
        self.ev = Path(self._tmp.name)
        self._eski = {k: os.environ.get(k) for k in self.ORTAM}
        os.environ["GUVENLIK_EV"] = str(self.ev)
        # Yalnız temel sistem komutları: kurulu güvenlik araçları birim testlerini etkilemesin.
        temel_bin = self.ev / "temel-bin"
        temel_bin.mkdir()
        for ad in ("sh", "env", "python3", "git"):
            yol = shutil.which(ad, path=self._eski.get("PATH") or "")
            if yol:
                (temel_bin / ad).symlink_to(yol)
        os.environ["PATH"] = str(temel_bin)
        os.environ.pop("GUVENLIK_BELLEK", None)
        os.environ.pop("GUVENLIK_DIZIN", None)
        from guvenlik import bekci, izin, sinir
        izin._onbellek.update(zaman=None, gecit=frozenset())  # komşu tablosu testler arasında taşınmasın
        bekci._HIZ = sinir.Hiz(10_000)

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

    def motor(self, karar="True"):
        """Onayı `karar` ifadesiyle yanıtlayan sahte bellek motoru; sorulanlar `self.sorulan()`da."""
        kasa = self.ev / "kasa"
        paket = kasa / ".bellek" / "motor" / "bellek"
        paket.mkdir(parents=True, exist_ok=True)
        (paket / "__init__.py").write_text("", encoding="utf-8")
        (paket / "yetki.py").write_text(f"""
import json
class YetkiError(Exception):
    pass
def ask_consent(baslik, metin, timeout=None, *, baglam=None, root=None):
    with open({str(self.ev / "sorulan.jsonl")!r}, "a", encoding="utf-8") as f:
        f.write(json.dumps([baslik, metin, baglam]) + "\\n")
    return {karar}
""", encoding="utf-8")
        from guvenlik import ayar
        ayar.json_yaz(ayar.ayar_dosyasi(), {"bellek_vault": str(kasa)})

    def sorulan(self):
        yol = self.ev / "sorulan.jsonl"
        return [json.loads(x) for x in yol.read_text(encoding="utf-8").splitlines()] if yol.exists() else []

    def cihaz(self, ad="Kutu", sinif="sunucu", kimlik="yerel", servisler=(), turler=()):
        """Onay sormadan kayıt ve yetki kurar (onay yolunun kendisi test_izin/test_onay'da)."""
        from guvenlik import cihaz, yetki
        k = cihaz.ekle(cihaz.hazirla(ad, sinif, kimlik, servisler))
        for t in turler:
            yetki.ver(yetki.hazirla(k, k["servisler"][0], t))
        return k
