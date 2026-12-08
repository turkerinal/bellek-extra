"""bellek köprüsü: görev yazma (sahte bellek), ikinci kez yazmama, düzeltme özeti."""

import json
import os
import sys
import unittest
from pathlib import Path

from yardim import Temel

from guvenlik import ayar, bellek_koprusu, bulgu
from guvenlik.kosu import Kosu


class TemelKopru(Temel):
    def setUp(self):
        super().setUp()
        self.kayit = self.ev / "bellek-cagrilar.jsonl"
        self.bellek = self.betik("bellek", f"""
import json, sys
open({str(self.kayit)!r}, "a").write(json.dumps(sys.argv[1:]) + "\\n")
""")
        self.path_ekle(self.ev / "bin")

    def kosu_yap(self, bulgular):
        k = Kosu("kod", "/proje", ["kod", "/proje"])
        return k.bitir(bulgular)

    def cagrilar(self):
        if not self.kayit.is_file():
            return []
        return [json.loads(s) for s in self.kayit.read_text(encoding="utf-8").splitlines() if s.strip()]

    def b(self, ciddiyet="kritik", konum="a.py:1"):
        return bulgu.yeni("semgrep", "sast", ciddiyet, "SQL enjeksiyonu", konum, "/proje",
                          kural=f"k|{konum}", oneri="Parametreli sorgu", kaynak=["CWE-89"])


class KomutBulma(TemelKopru):
    def test_path_ten_bellek(self):
        self.assertEqual(bellek_koprusu.bellek_komutu(), [str(self.bellek)])

    def test_ortam_degiskeni_oncelikli(self):
        os.environ["GUVENLIK_BELLEK"] = "python3 -m x"
        self.assertEqual(bellek_koprusu.bellek_komutu(), ["python3", "-m", "x"])

    def test_ayar_komutu(self):
        os.environ.pop("GUVENLIK_BELLEK", None)
        ayar.json_yaz(ayar.ayar_dosyasi(), {"bellek_komutu": "/x/bellek --vault /v"})
        self.assertEqual(bellek_koprusu.bellek_komutu(), ["/x/bellek", "--vault", "/v"])

    def test_vault_yolu(self):
        os.environ.pop("GUVENLIK_BELLEK", None)
        vault = self.ev / "vault"
        vault.mkdir()
        (vault / "bellek").write_text("#!/bin/sh\n", encoding="utf-8")
        ayar.json_yaz(ayar.ayar_dosyasi(), {"bellek_vault": str(vault)})
        self.assertEqual(bellek_koprusu.bellek_komutu(), [str(vault / "bellek")])

    def test_yoksa_none(self):
        os.environ["PATH"] = str(self.ev / "bos")


class BellegeYaz(TemelKopru):
    def test_esik_ustu_yazilir(self):
        bilgi = self.kosu_yap([self.b("kritik", "a.py:1"), self.b("dusuk", "a.py:2"), self.b("yuksek", "a.py:3")])
        s = bellek_koprusu.bellege_yaz(bilgi["ad"], "yuksek")
        self.assertEqual(len(s["yazilan"]), 2)
        self.assertEqual(s["hatalar"], [])
        c = self.cagrilar()
        self.assertEqual(len(c), 2)
        self.assertEqual(c[0][:3], ["task", "add", c[0][2]])
        self.assertIn("guvenlik: G-", c[0][2])
        self.assertIn("düzeltme özeti: guvenlik duzelt", c[0][2])
        for cagri in c:
            self.assertLessEqual(len(cagri[2]), 300)

    def test_ikinci_kez_yazilmaz(self):
        bilgi = self.kosu_yap([self.b("kritik")])
        self.assertEqual(len(bellek_koprusu.bellege_yaz(bilgi["ad"], "yuksek")["yazilan"]), 1)
        s = bellek_koprusu.bellege_yaz(bilgi["ad"], "yuksek")
        self.assertEqual(s["yazilan"], [])
        self.assertEqual(len(s["zaten_yazilmis"]), 1)
        self.assertEqual(len(self.cagrilar()), 1)

    def test_kuru_calisma_yazmaz(self):
        bilgi = self.kosu_yap([self.b("kritik")])
        s = bellek_koprusu.bellege_yaz(bilgi["ad"], "yuksek", kuru=True)
        self.assertEqual(len(s["yazilacak"]), 1)
        self.assertEqual(self.cagrilar(), [])

    def test_duzeltilmis_yazilmaz(self):
        from guvenlik import kosu
        b = self.b("kritik")
        bilgi = self.kosu_yap([b])
        kosu.isaretle(b, "duzeltildi")
        self.assertEqual(bellek_koprusu.bellege_yaz(bilgi["ad"], "yuksek")["yazilan"], [])

    def test_bellek_hata_verirse(self):
        self.betik("bellek", "import sys\nsys.stderr.write('vault kilitli')\nsys.exit(2)\n")
        bilgi = self.kosu_yap([self.b("kritik")])
        s = bellek_koprusu.bellege_yaz(bilgi["ad"], "yuksek")
        self.assertEqual(s["yazilan"], [])
        self.assertEqual(len(s["hatalar"]), 1)
        self.assertIn("vault kilitli", s["hatalar"][0])

    def test_bellek_yoksa_hata(self):
        os.environ["PATH"] = str(self.ev / "bos")
        bilgi = self.kosu_yap([self.b("kritik")])
        with self.assertRaises(FileNotFoundError):
            bellek_koprusu.bellege_yaz(bilgi["ad"], "yuksek")

    def test_kosu_yoksa(self):
        with self.assertRaises(FileNotFoundError):
            bellek_koprusu.bellege_yaz("yok-boyle-kosu")


class DuzeltmeOzeti(TemelKopru):
    def test_dosya_satir(self):
        bilgi = self.kosu_yap([self.b("kritik", "src/db.py:42")])
        from guvenlik import kosu
        b = kosu.bulgular_oku(Path(bilgi["dizin"]))[0]
        o = bellek_koprusu.duzeltme_ozeti(b["id"])
        self.assertEqual((o["dosya"], o["satir"]), ("src/db.py", "42"))
        self.assertEqual(o["hedef"], "/proje")
        self.assertIn("en küçük değişiklikle", o["gorev"])
        self.assertIn(f"guvenlik yeniden {bilgi['ad']}", o["gorev"])
        self.assertNotIn("devret_komutu", o)

    def test_devret_komutu(self):
        bilgi = self.kosu_yap([self.b("kritik", "src/db.py:42")])
        from guvenlik import kosu
        b = kosu.bulgular_oku(Path(bilgi["dizin"]))[0]
        o = bellek_koprusu.duzeltme_ozeti(b["id"], devret=True, ajan="claude")
        self.assertEqual(o["devret_komutu"].split()[:5], ["bellek", "devret", "--to", "claude", "--mode"])

    def test_sir_bulgusunda_iptal_uyarisi(self):
        b = bulgu.yeni("gitleaks", "sir", "yuksek", "Sır", ".env:3", "/proje", kural="aws")
        bilgi = self.kosu_yap([b])
        o = bellek_koprusu.duzeltme_ozeti(b["id"])
        self.assertIn("iptal", " ".join(o["dogrulama"]))

    def test_yoksa(self):
        with self.assertRaises(FileNotFoundError):
            bellek_koprusu.duzeltme_ozeti("G-yok12345")


if __name__ == "__main__":
    unittest.main()
