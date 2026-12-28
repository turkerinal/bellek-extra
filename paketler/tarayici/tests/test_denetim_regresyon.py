"""Gece denetimi (2026-12-28) tarayici regresyon testleri."""

from __future__ import annotations

import unittest

from surucu import adres, html_dom


class TarayiciDenetimRegresyonTest(unittest.TestCase):
    def test_e4_01_plaintext_cdata_icerik(self):
        self.assertIn("plaintext", html_dom._Belge.CDATA_CONTENT_ELEMENTS)
        belge = html_dom._Belge("<form><plaintext></form><button>Ode</button>")
        butonlar = [d for d in belge.kok.gez() if d.ad == "button"]
        self.assertEqual(butonlar, [])

    def test_e4_03_site_listesi_yildiz_alt_kume_siniri(self):
        genel = adres.SiteListesi(["*"])
        portlu = adres.SiteListesi(["example.com:8443"])
        self.assertFalse(portlu.alt_kume(genel))
        normal = adres.SiteListesi(["example.com"])
        self.assertTrue(normal.alt_kume(genel))

    def test_e4_08_bos_etiketler_tam(self):
        for ad in ("basefont", "bgsound", "frame", "keygen"):
            self.assertIn(ad, html_dom._BOS_ETIKET)


if __name__ == "__main__":
    unittest.main()
