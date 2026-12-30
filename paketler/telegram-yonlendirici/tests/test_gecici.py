"""Geçici klasör temizliği, süren bir yazmayla yarışınca testi düşürmez."""
import errno
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import gecici


class Gecici(unittest.TestCase):
    def test_dolu_klasor_hatasi_yinelenir_baskasi_yinelenmez(self):
        gecici.kur()
        t = tempfile.TemporaryDirectory()
        with mock.patch.object(gecici, "_asil", side_effect=[OSError(errno.ENOTEMPTY, "dolu"), None]) as m:
            t.cleanup()
        self.assertEqual(m.call_count, 2)
        with mock.patch.object(gecici, "_asil", side_effect=PermissionError(errno.EACCES, "izin")), self.assertRaises(PermissionError):
            t.cleanup()
        with mock.patch.object(gecici, "SURE_SN", -1), mock.patch.object(gecici, "_asil", side_effect=OSError(errno.ENOTEMPTY, "dolu")), \
                self.assertRaises(OSError):
            t.cleanup()
        t.cleanup()
        self.assertFalse(Path(t.name).exists())
