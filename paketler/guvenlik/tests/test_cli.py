"""CLI uçtan uca: çıkış kodları, kısa çıktı, --json, alt komutlar, sarmalayıcı."""

import contextlib
import io
import os
import unittest

from yardim import KOK, Temel

from guvenlik import SURUM, cli, kapsam


def calistir(argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            kod = cli.ana(argv)
        except SystemExit as e:  # argparse --help / --surum
            kod = e.code or 0
    return kod, out.getvalue(), err.getvalue()


class Komutlar(Temel):
    def test_surum(self):
        kod, out, _ = calistir(["--surum"])
        self.assertEqual(kod, 0)
        self.assertIn(SURUM, out)

    def test_yardim(self):
        kod, out, _ = calistir(["--help"])
        self.assertEqual(kod, 0)
        for komut in ("kod", "web", "ag", "yerel", "kapsam", "bellege", "yeniden", "duzelt"):
            self.assertIn(komut, out)

    def test_komutsuz_kullanim_hatasi(self):
        err = io.StringIO()
        with contextlib.redirect_stderr(err), self.assertRaises(SystemExit) as e:
            cli.ana([])
        self.assertEqual(e.exception.code, 2)
        self.assertIn("komut", err.getvalue())

    def test_araclar(self):
        kod, out, _ = calistir(["araclar"])
        self.assertEqual(kod, 0)
        for parca in ("var (", "yok (", "hiçbiri zorunlu değil"):
            self.assertIn(parca, out)
        self.assertLessEqual(len(out.splitlines()), 6)

    def test_araclar_kur_komutu(self):
        kod, out, _ = calistir(["araclar", "--kur-komutu"])
        self.assertEqual(kod, 0)
        self.assertIn("sudo pacman -S --needed", out)
        self.assertIn("resmi depoda yok", out)
        self.assertIn("kurmanız önerilmez: trivy", out)
        self.assertNotIn("trivy", next(s for s in out.splitlines() if "pacman" in s))

    def test_kapsam_ekle_liste_sil(self):
        self.motor()
        kod, out, _ = calistir(["kapsam", "ekle", "192.168.5.0/24", "--seviye", "kesif"])
        self.assertEqual(kod, 0)
        self.assertIn("eklendi", out)
        kod, out, _ = calistir(["kapsam", "liste"])
        self.assertIn("192.168.5.0/24", out)
        kod, out, _ = calistir(["kapsam", "liste", "--json"])
        self.assertEqual(__import__("json").loads(out)["hedefler"][0]["seviye"], "kesif")
        self.assertEqual(calistir(["kapsam", "sil", "192.168.5.0/24"])[0], 0)
        self.assertEqual(calistir(["kapsam", "sil", "192.168.5.0/24"])[0], 1)

    def test_kapsam_hedef_yok(self):
        self.assertEqual(calistir(["kapsam", "ekle"])[0], 2)

    def test_kapsam_hatasi_kod_2(self):
        kod, _, err = calistir(["kapsam", "ekle", "8.8.8.8"])
        self.assertEqual(kod, 2)
        self.assertIn("kapsam bekçisi", err)

    def test_kapsam_liste_bos(self):
        kod, out, _ = calistir(["kapsam", "liste"])
        self.assertEqual(kod, 0)
        self.assertIn("kapsam boş", out)

    def test_kod_taramasi(self):
        d = self.ev / "proje"
        d.mkdir()
        (d / "a.py").write_text('k = "AKIA' 'IOSFODNN7EXAMPLE"\n', encoding="utf-8")
        kod, out, _ = calistir(["kod", str(d), "--hizli"])
        self.assertEqual(kod, 0)
        self.assertIn("Sır sızıntısı", out)
        self.assertIn("atlandı", out)
        self.assertLessEqual(len(out.splitlines()), 22)

    def test_kod_olmayan_dizin(self):
        self.assertEqual(calistir(["kod", str(self.ev / "yok")])[0], 1)

    def test_bulgular_ve_goster(self):
        d = self.ev / "proje"
        d.mkdir()
        (d / "a.py").write_text('k = "AKIA' 'IOSFODNN7EXAMPLE"\n', encoding="utf-8")
        calistir(["kod", str(d), "--hizli"])
        kod, out, _ = calistir(["bulgular"])
        self.assertEqual(kod, 0)
        gid = __import__("json").loads(calistir(["bulgular", "--json"])[1])[0]["id"]
        kod, out, _ = calistir(["goster", gid])
        self.assertEqual(kod, 0)
        self.assertIn("kayıt:", out)
        self.assertNotIn("AKIA" "IOSFODNN7EXAMPLE", out)

    def test_bulgular_ciddiyet_filtresi(self):
        d = self.ev / "proje"
        d.mkdir()
        (d / "a.py").write_text('k = "AKIA' 'IOSFODNN7EXAMPLE"\n', encoding="utf-8")
        calistir(["kod", str(d), "--hizli"])
        kod, out, _ = calistir(["bulgular", "--ciddiyet", "kritik"])
        self.assertEqual(kod, 0)
        self.assertIn("(0 bulgu)", out)

    def test_goster_ham_kanit_yolu(self):
        d = self.ev / "proje"
        d.mkdir()
        (d / "a.py").write_text("x = 1\n", encoding="utf-8")
        self.betik("gitleaks", """
import json, sys
rapor = sys.argv[sys.argv.index("--report-path") + 1]
json.dump([{"File": sys.argv[2] + "/a.py", "StartLine": 1, "Secret": "ghp_""" """aaaaaaaaaaaaaaaaaaaaaaaaaaaa",
            "RuleID": "github-pat", "Description": "G", "Match": "ghp_aaaa"}], open(rapor, "w"))
""")
        self.path_ekle(self.ev / "bin")
        calistir(["kod", str(d), "--hizli"])
        out = calistir(["goster", __import__("json").loads(calistir(["bulgular", "--json"])[1])[0]["id"]])[1]
        self.assertIn("ham kanıt:", out)
        self.assertNotIn("ghp_" "aaaaaaaaaaaaaaaaaaaaaaaaaaaa", out)

    def test_isaretle(self):
        d = self.ev / "proje"
        d.mkdir()
        (d / "a.py").write_text('k = "AKIA' 'IOSFODNN7EXAMPLE"\n', encoding="utf-8")
        calistir(["kod", str(d), "--hizli"])
        out = calistir(["bulgular", "--json"])[1]
        gid = __import__("json").loads(out)[0]["id"]
        kod, out, _ = calistir(["isaretle", gid, "yanlis-pozitif", "--not", "örnek"])
        self.assertEqual(kod, 0)
        self.assertIn("yanlis-pozitif", out)

    def test_bellege_kuru(self):
        d = self.ev / "proje"
        d.mkdir()
        (d / "a.py").write_text('k = "AKIA' 'IOSFODNN7EXAMPLE"\n', encoding="utf-8")
        calistir(["kod", str(d), "--hizli"])
        kod, out, _ = calistir(["bellege", "--esik", "orta", "--kuru"])
        self.assertEqual(kod, 0)
        self.assertIn("yazılacak (1)", out)

    def test_duzelt(self):
        d = self.ev / "proje"
        d.mkdir()
        (d / "a.py").write_text('k = "AKIA' 'IOSFODNN7EXAMPLE"\n', encoding="utf-8")
        calistir(["kod", str(d), "--hizli"])
        out = calistir(["bulgular", "--json"])[1]
        gid = __import__("json").loads(out)[0]["id"]
        kod, out, _ = calistir(["duzelt", gid, "--devret"])
        self.assertEqual(kod, 0)
        self.assertIn("Düzeltme özeti", out)
        self.assertIn("bellek devret", out)

    def test_yerel(self):
        kod, out, _ = calistir(["yerel"])
        self.assertEqual(kod, 0)
        self.assertIn("koşu:", out)

    def test_kosular(self):
        d = self.ev / "proje"
        d.mkdir()
        calistir(["kod", str(d), "--hizli"])
        kod, out, _ = calistir(["kosular"])
        self.assertEqual(kod, 0)
        self.assertIn("kod", out)

    def test_rapor(self):
        d = self.ev / "proje"
        d.mkdir()
        calistir(["kod", str(d), "--hizli"])
        kod, out, _ = calistir(["rapor"])
        self.assertEqual(kod, 0)
        self.assertIn("rapor.md", out)

    def test_yeniden(self):
        d = self.ev / "proje"
        d.mkdir()
        (d / "a.py").write_text('k = "AKIA' 'IOSFODNN7EXAMPLE"\n', encoding="utf-8")
        ad = __import__("json").loads(calistir(["kod", str(d), "--hizli", "--json"])[1])["ad"]
        (d / "a.py").write_text("k = 1\n", encoding="utf-8")
        kod, out, _ = calistir(["yeniden", ad])
        self.assertEqual(kod, 0)
        self.assertIn("düzelen: 1", out)
        eski = __import__("json").loads(calistir(["bulgular", "--kosu", ad, "--durum", "duzeltildi", "--json"])[1])
        self.assertEqual(len(eski), 1)
        self.assertEqual(eski[0]["durum"], "duzeltildi")

    def test_yeniden_kosu_yok(self):
        self.assertEqual(calistir(["yeniden", "yok"])[0], 1)

    def test_web_kapsam_disi(self):
        kod, _, err = calistir(["web", "http://kapsam-disi.example/"])
        self.assertEqual(kod, 2)
        self.assertIn("kapsam", err)


class Sarmalayici(Temel):
    def test_sarmalayici_calisir(self):
        """Sablon sarmalayıcı, yer tutucu doldurulunca CLI'yı çalıştırır."""
        import subprocess
        import tempfile
        sablon = KOK / "sablon" / "guvenlik"
        metin = sablon.read_text(encoding="utf-8").replace("@GUVENLIK_DIZIN@", str(KOK))
        with tempfile.NamedTemporaryFile("w", delete=False, suffix=".sh") as f:
            f.write(metin)
            yol = f.name
        os.chmod(yol, 0o755)
        try:
            r = subprocess.run([yol, "--surum"], capture_output=True, text=True, timeout=30,
                               env={**os.environ, "GUVENLIK_EV": str(self.ev)})
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn(SURUM, r.stdout)
        finally:
            os.unlink(yol)

    def test_bulundugu_klasorun_kodunu_calistirmaz(self):
        import subprocess
        (self.ev / "argparse.py").write_text("raise SystemExit(99)\n", encoding="utf-8")
        r = subprocess.run(["sh", str(KOK / "sablon" / "guvenlik"), "--surum"], capture_output=True, text=True,
                           timeout=30, cwd=self.ev, env={**os.environ, "GUVENLIK_DIZIN": str(KOK)})
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_sarmalayici_ortam_degiskeni(self):
        import subprocess
        import tempfile
        sablon = (KOK / "sablon" / "guvenlik").read_text(encoding="utf-8")
        with tempfile.NamedTemporaryFile("w", delete=False, suffix=".sh") as f:
            f.write(sablon)  # yer tutucu doldurulmadan
            yol = f.name
        os.chmod(yol, 0o755)
        try:
            r = subprocess.run([yol, "--surum"], capture_output=True, text=True, timeout=30,
                               env={**os.environ, "GUVENLIK_DIZIN": str(KOK), "GUVENLIK_EV": str(self.ev)})
            self.assertEqual(r.returncode, 0, r.stderr)
        finally:
            os.unlink(yol)


if __name__ == "__main__":
    unittest.main()
