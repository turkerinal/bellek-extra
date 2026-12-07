"""SIGTERM uzun yoklamayı (getUpdates) beklemeden botu kapatmalı; yoksa systemd 10 sn sonra SIGKILL atar
ve OnFailure hata bildirimi tetiklenir."""
import os
import signal
import threading
import time
import unittest

from test_denetim import Ortam


class UzunYoklamaTG:
    """getUpdates'i taklit eder: sinyal gelse de uyumayı sürdürür (PEP 475: EINTR sonrası yeniden dener)."""

    def __init__(self, tg):
        self._tg = tg

    def __getattr__(self, ad):
        return getattr(self._tg, ad)

    def guncellemeler(self, offset):
        time.sleep(30)
        return []


class KapanisTest(Ortam):
    def test_sigterm_uzun_yoklamayi_keser(self):
        self.bot.tg = UzunYoklamaTG(self.tg)
        self.bot.izlemeleri_surdur = lambda: 0  # izleme iş parçacıkları açılmasın
        eski = signal.getsignal(signal.SIGTERM)
        zamanlayici = threading.Timer(0.3, lambda: os.kill(os.getpid(), signal.SIGTERM))
        try:
            zamanlayici.start()
            t0 = time.monotonic()
            self.bot.calistir()
            gecen = time.monotonic() - t0
        finally:
            zamanlayici.cancel()
            signal.signal(signal.SIGTERM, eski)
        self.assertLess(gecen, 5, "SIGTERM uzun yoklamayı kesmedi")
        self.assertTrue(self.bot.dur_istegi.is_set())


if __name__ == "__main__":
    unittest.main()
