"""Geçici klasör temizliği, süren bir yazmayla yarışınca testi düşürmez; başka hatayı ve ürünün klasörlerini etkilemez."""
import errno
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import gecici


class Gecici(unittest.TestCase):
    def test_yalniz_dolu_klasor_hatasi_yinelenir(self):
        t = gecici.Klasor()
        dolu, izin = OSError(errno.ENOTEMPTY, "dolu"), PermissionError(errno.EACCES, "izin")
        with mock.patch.object(tempfile.TemporaryDirectory, "cleanup", side_effect=[dolu, None]) as m:
            t.cleanup()
        self.assertEqual(m.call_count, 2)
        with mock.patch.object(tempfile.TemporaryDirectory, "cleanup", side_effect=izin), self.assertRaises(PermissionError):
            t.cleanup()
        with mock.patch.object(gecici, "SURE_SN", -1), mock.patch.object(tempfile.TemporaryDirectory, "cleanup", side_effect=dolu), \
                self.assertRaises(OSError):
            t.cleanup()
        t.cleanup()
        self.assertFalse(Path(t.name).exists())
