"""Gece denetimi Tur 2 (2026-12-28) telegram-yonlendirici regresyon testleri."""

from __future__ import annotations

import http.client
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from yonlendirici import cihazlar, izin_mcp, kontrol, opencode, ses


class TelegramDenetimTur2Test(unittest.TestCase):
    def test_e5b_01_sesli_istek_redos_yok(self):
        t0 = time.monotonic()
        self.assertFalse(ses.sesli_yanit_istegi("bir de " * 30 + "x"))
        self.assertLess(time.monotonic() - t0, 0.5)
        self.assertTrue(ses.sesli_yanit_istegi("bir de sesli özet"))

    def test_e5b_04_izin_mcp_yaz_0600(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "meta.json"
            izin_mcp._yaz(p, {"ok": True})
            self.assertEqual(os.stat(p).st_mode & 0o777, 0o600)

    def test_e5b_08_opencode_http_exception(self):
        with mock.patch("urllib.request.OpenerDirector.open", side_effect=http.client.RemoteDisconnected("kapandi")):
            with self.assertRaises(opencode.ServisHata):
                opencode._http_json("http://127.0.0.1:1", "p", "/x", 1.0)

    def test_e5b_11_cihazlar_tilda_genisletir(self):
        ayar = {
            "bellek_vault": "~/ornek-kasa",
            "iki_cihaz": {"rol": "ana", "ad": "pc1", "es_ad": "pc2"},
        }
        c = cihazlar.iki_cihaz(ayar)
        self.assertFalse(c["bellek"].startswith("~"))

    def test_e5b_12_kontrol_sozluk_disi_asistan_model_cokertmez(self):
        r = kontrol.Rapor()
        kontrol._arka_uclar(r, {"arka_uclar": ["claude"], "asistan_model": "gecersiz"}, lambda x: "/usr/bin/" + x)


if __name__ == "__main__":
    unittest.main()
