"""Kod taraması: yerleşik sır desenleri, atlanan dizinler, sahte araçlarla uçtan uca."""

import unittest
from pathlib import Path
from unittest import mock

from yardim import Temel

from guvenlik import araclar, kod, kosu


class SirDesenleri(Temel):
    def _b(self, icerik: str, ad: str = "a.py") -> list[dict]:
        d = self.ev / "proje"
        d.mkdir(exist_ok=True)
        (d / ad).write_text(icerik, encoding="utf-8")
        return kod.sir_tara(d, str(d))

    def test_aws(self):
        b = self._b('anahtar = "AKIA' 'IOSFODNN7EXAMPLE"\n')
        self.assertEqual(len(b), 1)
        self.assertEqual(b[0]["kural"], "aws-erisim-anahtari")
        self.assertEqual(b[0]["konum"], "a.py:1")
        self.assertEqual(b[0]["hedef"], str(self.ev / "proje"))

    def test_github_ve_telegram(self):
        b = self._b('t = "ghp_' + "a" * 36 + '"\nb = "123456789:AA' + "b" * 33 + '"\n')
        self.assertEqual({x["kural"] for x in b}, {"github-belirteci", "telegram-bot-belirteci"})

    def test_ozel_anahtar(self):
        b = self._b("-----BEGIN RSA PRIVATE " "KEY-----\nMIIE...\n")
        self.assertEqual(b[0]["ciddiyet"], "kritik")

    def test_kanit_maskelenir(self):
        sir = "ghp_" + "z" * 36
        b = self._b(f'token = "{sir}"\n')
        self.assertNotIn(sir, b[0]["kanit"])
        self.assertIn("ghp_…", b[0]["kanit"])

    def test_yertutucu_atlanir(self):
        self.assertEqual(self._b('api_key = "your_api_key_here"\n'), [])
        self.assertEqual(self._b('password = "changeme12345"\n'), [])

    def test_dusuk_entropi_atlanir(self):
        self.assertEqual(self._b('password = "aaaaaaaaaaaaaaa"\n'), [])

    def test_gercek_atama_yakalanir(self):
        b = self._b('api_key = "9fK2mQ7xLp4Rt8Vz"\n')
        self.assertEqual(len(b), 1)

    def test_baglanti_dizesi(self):
        b = self._b('dsn = "postgres://kullanici:GizliParola123@db:5432/x"\n')
        self.assertEqual(b[0]["kural"], "baglanti-dizesi-parolasi")
        self.assertNotIn("GizliParola123", b[0]["kanit"])

    def test_binary_ve_buyuk_dosya_atlanir(self):
        d = self.ev / "proje"
        d.mkdir()
        (d / "ikili.bin").write_bytes(b"\x00\x01AKIA" b"IOSFODNN7EXAMPLE")
        (d / "buyuk.txt").write_text("AKIA" "IOSFODNN7EXAMPLE" + "x" * (kod.AZAMI_BOYUT + 1), encoding="utf-8")
        self.assertEqual(kod.sir_tara(d, str(d)), [])

    def test_atlanan_dizinler(self):
        d = self.ev / "proje"
        (d / "node_modules").mkdir(parents=True)
        (d / "node_modules" / "x.js").write_text('k = "AKIA' 'IOSFODNN7EXAMPLE"', encoding="utf-8")
        (d / "src").mkdir()
        (d / "src" / "a.py").write_text('k = "AKIA' 'IOSFODNN7EXAMPLE"', encoding="utf-8")
        b = kod.sir_tara(d, str(d))
        self.assertEqual([x["konum"] for x in b], ["src/a.py:1"])

    def test_satir_numarasi(self):
        b = self._b("x = 1\ny = 2\nz = 'AKIA" "IOSFODNN7EXAMPLE'\n")
        self.assertEqual(b[0]["konum"], "a.py:3")


class UcucaKod(Temel):
    def test_araclar_yoksa_yerlesik_calisir(self):
        d = self.ev / "proje"
        d.mkdir()
        (d / "sir.py").write_text('t = "AKIA' 'IOSFODNN7EXAMPLE"\n', encoding="utf-8")
        bilgi = kod.tara(str(d))
        self.assertEqual(bilgi["bulgu_sayisi"], 1)
        adlar = {a["ad"]: a["durum"] for a in bilgi["adimlar"]}
        self.assertEqual(adlar["yerlesik-sir"], "tamam")
        for ad in ("gitleaks", "trivy", "bandit"):
            self.assertEqual(adlar[ad], "atlandi")
        self.assertTrue(Path(bilgi["dizin"], "rapor.md").is_file())
        self.assertTrue(Path(bilgi["dizin"], "kosu.json").is_file())

    def test_olmayan_dizin(self):
        with self.assertRaises(FileNotFoundError):
            kod.tara(str(self.ev / "yok"))

    def test_gitleaks_calistirilir(self):
        d = self.ev / "proje"
        d.mkdir()
        (d / "a.py").write_text("x = 1\n", encoding="utf-8")
        self.betik("gitleaks", """
import json, sys
rapor = sys.argv[sys.argv.index("--report-path") + 1]
json.dump([{"File": sys.argv[2] + "/a.py", "StartLine": 1, "Secret": "ghp_""" """aaaaaaaaaaaaaaaaaaaaaaaaaaaa",
            "RuleID": "github-pat", "Description": "GitHub", "Match": "ghp_aaaa"}], open(rapor, "w"))
""")
        self.path_ekle(self.ev / "bin")
        bilgi = kod.tara(str(d))
        adlar = {a["ad"]: a["durum"] for a in bilgi["adimlar"]}
        self.assertEqual(adlar["gitleaks"], "tamam")
        b = kosu.bulgular_oku(Path(bilgi["dizin"]))
        self.assertIn("github-pat", b[0]["kural"])
        self.assertEqual(b[0]["konum"], "a.py:1")

    def test_hizli_mod_semgrep_atlar(self):
        d = self.ev / "proje"
        d.mkdir()
        (d / "a.py").write_text("x = 1\n", encoding="utf-8")
        bilgi = kod.tara(str(d), hizli=True)
        adlar = {a["ad"]: a["durum"] for a in bilgi["adimlar"]}
        for ad in ("trivy", "semgrep", "syft"):
            self.assertEqual(adlar[ad], "atlandi")

    def test_komut_kaydedilir(self):
        d = self.ev / "proje"
        d.mkdir()
        bilgi = kod.tara(str(d), hizli=True)
        self.assertEqual(bilgi["komut"], ["kod", str(d), "--hizli"])

    def test_syft_guncelleme_denetimi_yalniz_cagrida_kapali(self):
        import json
        import os
        d = self.ev / "proje"
        d.mkdir()
        (d / "a.py").write_text("x = 1\n", encoding="utf-8")
        syft_env = self.ev / "syft-env.json"
        gitleaks_env = self.ev / "gitleaks-env.json"
        self.betik("syft", f"""
import json, os, sys
open({str(syft_env)!r}, "w").write(json.dumps(dict(os.environ)))
for i, a in enumerate(sys.argv):
    if a == "-o" and i + 1 < len(sys.argv) and "=" in sys.argv[i + 1]:
        open(sys.argv[i + 1].split("=", 1)[1], "w").write('{{"artifacts": []}}')
""")
        self.betik("gitleaks", f"""
import json, os, sys
open({str(gitleaks_env)!r}, "w").write(json.dumps(dict(os.environ)))
open(sys.argv[sys.argv.index("--report-path") + 1], "w").write("[]")
""")
        self.path_ekle(self.ev / "bin")
        onceki = os.environ.get("SYFT_CHECK_FOR_APP_UPDATE")
        kod.tara(str(d))
        self.assertEqual(os.environ.get("SYFT_CHECK_FOR_APP_UPDATE"), onceki)
        self.assertEqual(json.loads(syft_env.read_text(encoding="utf-8")).get("SYFT_CHECK_FOR_APP_UPDATE"), "false")
        self.assertNotIn("SYFT_CHECK_FOR_APP_UPDATE", json.loads(gitleaks_env.read_text(encoding="utf-8")))

    def test_bandit_haric_yalniz_proje_icini_kapsar(self):
        from fnmatch import fnmatch
        for hedef in ("/home/u/build/proje", "/home/u/a,b", "/home/u/x[1]"):
            desenler = kod._bandit_haric(hedef).split(",")
            for yol, haric in (("a.py", False), ("alt/a.py", False), ("build/a.py", True), ("alt/venv/b/a.py", True)):
                self.assertEqual(any(fnmatch(f"{hedef}/{yol}", d) for d in desenler), haric, (hedef, yol))

    def test_telemetri_ortami(self):
        d = self.ev / "proje"
        d.mkdir()
        (d / "a.py").write_text("x = 1\n", encoding="utf-8")
        with mock.patch.object(araclar, "bul", lambda ad: ad), \
                mock.patch.object(araclar, "calistir", side_effect=araclar.AracHata("deneme")) as c:
            kod.tara(str(d))
        k = {x.args[0][0]: x.kwargs["ek_ortam"] for x in c.call_args_list}
        self.assertEqual(k["semgrep"]["SEMGREP_SEND_METRICS"], "off")
        self.assertEqual(k["trivy"]["TRIVY_DISABLE_TELEMETRY"], "true")
        self.assertEqual(k["syft"], {"SYFT_CHECK_FOR_APP_UPDATE": "false"})

    def test_trivy_telemetri_kapali(self):
        import json
        d = self.ev / "proje"
        d.mkdir()
        (d / "a.py").write_text("x = 1\n", encoding="utf-8")
        kayit = self.ev / "trivy-argv.json"
        self.betik("trivy", f"""
import json, sys
open({str(kayit)!r}, "w").write(json.dumps(sys.argv))
open(sys.argv[sys.argv.index("--output") + 1], "w").write('{{"Results": []}}')
""")
        self.path_ekle(self.ev / "bin")
        kod.tara(str(d))
        argv = json.loads(kayit.read_text(encoding="utf-8"))
        self.assertIn("--disable-telemetry", argv)


if __name__ == "__main__":
    unittest.main()
