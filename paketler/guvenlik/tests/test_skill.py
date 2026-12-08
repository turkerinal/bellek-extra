"""Skill dosyası: frontmatter, tek satır description, bağlamı şişirmeyen kısa gövde."""

import unittest

from yardim import KOK

SKILL = KOK / "sablon" / "skill" / "guvenlik" / "SKILL.md"


class Skill(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.metin = SKILL.read_text(encoding="utf-8")

    def test_frontmatter(self):
        self.assertTrue(self.metin.startswith("---\n"))
        on = self.metin.split("---\n")[1]
        self.assertIn("name: guvenlik", on)
        self.assertIn("description:", on)

    def test_tetik_sozcukleri(self):
        # Türkçe küçültme (İ -> i̇) eşleşmeyi bozmasın: iki taraf da harf harf sadeleştirilir.
        def sade(metin):
            return (metin.replace("İ", "i").replace("I", "ı").lower()
                    .replace("ı", "i").replace("ğ", "g").replace("ü", "u").replace("ş", "s")
                    .replace("ö", "o").replace("ç", "c"))
        on = sade(self.metin.split("---\n")[1])
        for sozcuk in ("guvenlik tarama", "zafiyet", "pentest", "ev ag", "security scan", "vulnerability"):
            self.assertIn(sozcuk, on, sozcuk)

    def test_govde_kisa(self):
        govde = self.metin.split("---\n")[2]
        self.assertLessEqual(len(govde.splitlines()), 70)

    def test_temel_kurallar_var(self):
        govde = self.metin.split("---\n")[2]
        for kural in ("Kapsam", "Seviye", "PoC", "Sırlar", "Döngü bekçisi", "Rehberler", "Düzeltme"):
            self.assertIn(kural, govde, kural)

    def test_rehber_dosyalari_mevcut(self):
        import re
        rehberler = {a.strip() for a in re.findall(r"^- `([a-z\-]+\.md)`", self.metin, re.M)}
        self.assertGreaterEqual(len(rehberler), 5)
        for ad in rehberler:
            self.assertTrue((KOK / "rehber" / ad).is_file(), ad)


if __name__ == "__main__":
    unittest.main()
