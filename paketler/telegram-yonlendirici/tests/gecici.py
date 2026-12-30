"""Botun arka plan işleri test bittikten sonra da bir an geçici klasöre yazabilir. `rmtree` o sırada "klasör boş değil" ile düşerdi;
silme kısa süre yinelenir. Yalnız bu hata yinelenir, süre dolarsa hata yine çıkar."""
import errno
import tempfile
import time

SURE_SN = 10
_asil = tempfile.TemporaryDirectory.cleanup


def _temizle(self):
    son = time.monotonic() + SURE_SN
    while True:
        try:
            return _asil(self)
        except OSError as e:
            if e.errno != errno.ENOTEMPTY or time.monotonic() > son:
                raise
            time.sleep(0.05)


def kur() -> None:
    tempfile.TemporaryDirectory.cleanup = _temizle
