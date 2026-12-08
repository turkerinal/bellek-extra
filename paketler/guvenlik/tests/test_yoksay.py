"""Kod taramasında yoksayma listesi: `.guvenlik-yoksay` desenleri hem yerleşik hem dış araç bulgularını eler."""

import unittest

from yardim import Temel

from guvenlik import kod, kosu


class Yoksay(Temel):
    def _proje(self, yoksay: str | None = None):
        d = self.ev / "proje"
        (d / "tests").mkdir(parents=True)
        (d / "src").mkdir()
        (d / "tests" / "ornek.py").write_text('k = "AKIA' 'IOSFODNN7EXAMPLE"\n', encoding="utf-8")
        (d / "src" / "gercek.py").write_text('k = "AKIA' 'IOSFODNN7EXAMPLE"\n', encoding="utf-8")
        if yoksay is not None:
            (d / ".guvenlik-yoksay").write_text(yoksay, encoding="utf-8")
        return d

    def test_dosya_deseni(self):
        d = self._proje("tests/*\n")
        b = kod.sir_tara(d, str(d))
        self.assertEqual([x["konum"] for x in b], ["src/gercek.py:1"])

    def test_dizin_oneki(self):
        d = self._proje("tests/\n")
        self.assertEqual([x["konum"] for x in kod.sir_tara(d, str(d))], ["src/gercek.py:1"])

    def test_yorum_ve_bos_satir(self):
        d = self._proje("# testler\n\n  tests/**  \n")
        self.assertEqual([x["konum"] for x in kod.sir_tara(d, str(d))], ["src/gercek.py:1"])

    def test_desen_yoksa_hepsi(self):
        d = self._proje()
        self.assertEqual(len(kod.sir_tara(d, str(d))), 2)

    def test_eslesmeyen_desen(self):
        d = self._proje("belgeler/*\n")
        self.assertEqual(len(kod.sir_tara(d, str(d))), 2)

    def test_ucdan_uca_ve_kosu_ekinde(self):
        d = self._proje("tests/\n")
        bilgi = kod.tara(str(d), hizli=True)
        self.assertEqual(bilgi["bulgu_sayisi"], 1)
        self.assertEqual(bilgi["ek"]["kod_yoksay"], ["tests/"])

    def test_dis_arac_bulgusu_da_elenir(self):
        d = self._proje("tests/\n")
        self.betik("gitleaks", """
import json, sys
rapor = sys.argv[sys.argv.index("--report-path") + 1]
json.dump([
  {"File": sys.argv[2] + "/tests/ornek.py", "StartLine": 1, "Secret": "ghp_""" """aaaaaaaaaaaaaaaaaaaaaaaaaaaa",
   "RuleID": "github", "Description": "G", "Match": "ghp_aaaa"},
  {"File": sys.argv[2] + "/src/gercek.py", "StartLine": 1, "Secret": "ghp_""" """bbbbbbbbbbbbbbbbbbbbbbbbbbbb",
   "RuleID": "github", "Description": "G", "Match": "ghp_bbbb"}], open(rapor, "w"))
""")
        self.path_ekle(self.ev / "bin")
        bilgi = kod.tara(str(d), hizli=True)
        konumlar = {b["konum"] for b in kosu.bulgular_oku(__import__("pathlib").Path(bilgi["dizin"]))}
        self.assertNotIn("tests/ornek.py:1", konumlar)
        self.assertIn("src/gercek.py:1", konumlar)


if __name__ == "__main__":
    unittest.main()
