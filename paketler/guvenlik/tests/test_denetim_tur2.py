"""Gece denetimi Tur 2 (2026-12-28) guvenlik regresyon testleri."""

from __future__ import annotations

import unittest

from guvenlik import bulgu, gurultu, karsilastir


class GuvenlikDenetimTur2Test(unittest.TestCase):
    def test_e1_09_pgp_private_key_block_maskelenir(self):
        ad = "PGP PRIVATE" + " KEY BLOCK"
        txt = f"-----BEGIN {ad}-----\nSENSITIVEBODY12345\n-----END {ad}-----"
        m = bulgu.bilinen_sirlari_maskele(txt)
        self.assertNotIn("SENSITIVEBODY12345", m)

    def test_e1_14_karsilastir_parametre_esit_bicimi(self):
        self.assertEqual(karsilastir._parametre({"komut": ["deney", "--parametre=id"]}), "id")
        self.assertEqual(karsilastir._parametre({"komut": ["deney", "--parametre", "q"]}), "q")

    def test_e1_16_gurultu_rps_sifir_ve_kesirli(self):
        with self.assertRaises(ValueError):
            gurultu.arac_bayraklari("ffuf", {"rps": 0, "eszamanli": 1})
        flags = gurultu.arac_bayraklari("ffuf", {"rps": 0.5, "eszamanli": 1})
        self.assertIn("1", flags)


if __name__ == "__main__":
    unittest.main()
