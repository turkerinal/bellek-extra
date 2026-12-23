"""Araç kaydı, alt süreç kapısı (sudo yasağı), adım sarmalayıcısı."""

import sys
import time
import unittest
from pathlib import Path
from unittest import mock

from yardim import Temel

from guvenlik import adim, araclar, ayar, kap
from guvenlik.kosu import Kosu


class Kayit(Temel):
    def test_bilinmeyen_arac(self):
        self.assertIsNone(araclar.bul("olmayan-arac-xyz"))

    def test_yol_bulunur(self):
        self.betik("bandit", "print('ok')\n")
        self.path_ekle(self.ev / "bin")
        self.assertIsNotNone(araclar.bul("bandit"))

    def test_durum_alanlari(self):
        self.betik("nmap", "print('ok')\n")
        self.path_ekle(self.ev / "bin")
        liste = {a["ad"]: a for a in araclar.durum()}
        self.assertTrue(liste["nmap"]["var"])
        self.assertFalse(liste["lynis"]["var"])
        self.assertEqual(liste["nmap"]["paket"], "nmap")

    def test_kur_komutu_yalniz_resmi_depolar(self):
        kur = araclar.kur_komutu([{"ad": "nmap", "var": False, "paket": "nmap"},
                                  {"ad": "semgrep", "var": False, "paket": None},
                                  {"ad": "gitleaks", "var": True, "paket": "gitleaks"}])
        self.assertEqual(kur["komut"], "sudo pacman -S --needed nmap")
        self.assertEqual(kur["resmi_depoda_yok"], ["semgrep"])

    def test_yer_ve_kapsayici_onerisi(self):
        self.betik("nmap", "pass\n")
        self.path_ekle(self.ev / "bin")
        kap.sifirla()
        self.addCleanup(kap.sifirla)
        with mock.patch.object(kap, "neden", lambda ad: "" if ad == "trivy" else "imaj yok"):
            liste = araclar.durum()
        d = {a["ad"]: a for a in liste}
        self.assertEqual([d[x]["yer"] for x in ("nmap", "trivy", "nikto")], ["yerel", "kap", None])
        self.assertFalse(d["trivy"]["var"])
        self.assertEqual(d["nikto"]["kap_neden"], "imaj yok")
        kur = araclar.kur_komutu(liste)
        self.assertNotIn("trivy", kur["paketler"])
        self.assertIn("nikto", kur["paketler"])
        self.assertIn("nikto", kur["kap"]["hazirlanabilir"])
        self.assertEqual(kur["kap"]["motor_komutu"], "sudo pacman -S --needed podman")

    def test_python_httpx_komutu_tarayici_degil(self):
        self.betik("httpx", "pass\n")
        self.path_ekle(self.ev / "bin")
        self.assertIsNone(araclar.bul("httpx"))

    def test_eksik_yoksa_komut_bos(self):
        self.assertEqual(araclar.kur_komutu([{"ad": "x", "var": True, "paket": "x"}])["komut"], "")


class Calistir(Temel):
    def test_stdout(self):
        r = araclar.calistir([sys.executable, "-c", "print('merhaba')"])
        self.assertEqual(r["kod"], 0)
        self.assertEqual(r["stdout"].strip(), "merhaba")
        self.assertFalse(r["zaman_asimi"])

    def test_cikis_dosyaya(self):
        yol = self.ev / "cikti.txt"
        r = araclar.calistir([sys.executable, "-c", "print('x')"], cikti=yol)
        self.assertEqual(yol.read_text(encoding="utf-8").strip(), "x")
        self.assertEqual(r["kod"], 0)

    def test_sudo_yasak(self):
        for komut in ("sudo pacman -S nmap", "doas ls", "/usr/bin/pkexec true", "su -c id"):
            with self.subTest(komut=komut):
                with self.assertRaises(araclar.AracHata) as e:
                    araclar.calistir(komut.split())
                self.assertIn("yetki yükseltme", str(e.exception))

    def test_bos_komut(self):
        with self.assertRaises(araclar.AracHata):
            araclar.calistir([])

    def test_bulunamayan(self):
        with self.assertRaises(araclar.AracHata):
            araclar.calistir(["/nonexistent/xyz"])

    def test_zaman_asimi(self):
        r = araclar.calistir([sys.executable, "-c", "import time; time.sleep(3)"], zaman_asimi=1)
        self.assertTrue(r["zaman_asimi"])
        self.assertEqual(r["kod"], -1)

    def test_girdi(self):
        r = araclar.calistir([sys.executable, "-c", "import sys; print(sys.stdin.read().strip().upper())"],
                             girdi="abc\n")
        self.assertEqual(r["stdout"].strip(), "ABC")

    def test_ek_ortam_yalniz_alt_surece_gider(self):
        import os
        self.assertNotIn("GUVENLIK_TEST_EK", os.environ)
        r = araclar.calistir([sys.executable, "-c", "import os; print(os.environ.get('GUVENLIK_TEST_EK', ''))"],
                             ek_ortam={"GUVENLIK_TEST_EK": "kapali"})
        self.assertEqual(r["stdout"].strip(), "kapali")
        self.assertNotIn("GUVENLIK_TEST_EK", os.environ)


class Adim(Temel):
    def setUp(self):
        super().setUp()
        self.kosu = Kosu("kod", "/tmp/x", ["kod", "/tmp/x"])
        self.cikti = self.kosu.ham_yol("a.json")

    def test_arac_yoksa_atla(self):
        b = adim.arac(self.kosu, "bandit", lambda y: [y], self.cikti, "/tmp/x")
        self.assertEqual(b, [])
        self.assertEqual(self.kosu.adimlar[0]["durum"], "atlandi")

    def test_stdout_ayristirilir(self):
        self.betik("gitleaks", """
import json, sys
rapor = sys.argv[sys.argv.index("--report-path") + 1]
open(rapor, "w").write(json.dumps([{"File": "a.py", "StartLine": 3, "Secret": "ghp_""" """aaaaaaaaaaaaaaaaaaaaaaaa",
                                    "RuleID": "github", "Description": "GitHub", "Match": "ghp_aaaa"}]))
""")
        self.path_ekle(self.ev / "bin")
        b = adim.arac(self.kosu, "gitleaks",
                      lambda y: [y, "dir", "/tmp/x", "--report-path", str(self.cikti)],
                      self.cikti, "/tmp/x", kok="/tmp/x")
        self.assertEqual(len(b), 1)
        self.assertEqual(b[0]["konum"], "a.py:3")
        self.assertNotIn("ghp_" "aaaaaaaaaaaaaaaaaaaaaaaa", b[0]["kanit"])
        self.assertEqual(self.kosu.adimlar[-1]["durum"], "tamam")

    def test_hata_kaydedilir(self):
        self.betik("bandit", "import sys\nsys.stderr.write('patladı')\nsys.exit(3)\n")
        self.path_ekle(self.ev / "bin")
        b = adim.arac(self.kosu, "bandit", lambda y: [y, "-f", "json"], self.cikti, "/tmp/x")
        self.assertEqual(b, [])
        self.assertEqual(self.kosu.adimlar[-1]["durum"], "hata")

    def test_bos_stdout_basarili_kod(self):
        """Başarılı kodla boş çıktı hata değildir."""
        self.betik("nuclei", "pass\n")
        self.path_ekle(self.ev / "bin")
        b = adim.arac(self.kosu, "nuclei", lambda y: [y], self.cikti, "/tmp/x")
        self.assertEqual(b, [])
        self.assertEqual(self.kosu.adimlar[-1]["durum"], "tamam")

    def test_bozuk_json_patlatmaz(self):
        self.betik("trivy", "print('bu json değil')\n")
        self.path_ekle(self.ev / "bin")
        self.assertEqual(adim.arac(self.kosu, "trivy", lambda y: [y], self.cikti, "/tmp/x"), [])

    def test_sifir_disi_kod_ve_bos_cikti_hata(self):
        """Araç çökerse (stderr + sıfır olmayan kod) sonuç 'temiz' sayılmamalı."""
        self.betik("trivy", "import sys\nsys.stderr.write('Traceback: patladı')\nsys.exit(2)\n")
        self.path_ekle(self.ev / "bin")
        self.assertEqual(adim.arac(self.kosu, "trivy", lambda y: [y], self.cikti, "/tmp/x"), [])
        self.assertEqual(self.kosu.adimlar[-1]["durum"], "hata")
        self.assertIn("patladı", self.kosu.adimlar[-1]["neden"])

    def test_zaman_asimi_ayari(self):
        ayar.json_yaz(ayar.ayar_dosyasi(), {"zaman_asimi_sn": 42})
        self.assertEqual(adim.zaman_asimi(), 42)
        ayar.json_yaz(ayar.ayar_dosyasi(), {"zaman_asimi_sn": "abc"})
        self.assertEqual(adim.zaman_asimi(), 900)


class SurecAgaci(Temel):
    def test_zaman_asiminda_torun_surec_de_olur(self):
        iz = self.ev / "iz"
        yol = self.betik("torunlu", f"""
import subprocess, sys, time
print("basladi", flush=True)
subprocess.Popen([sys.executable, "-c", "import time; time.sleep(1.5); open({str(iz)!r}, 'w').close()"])
time.sleep(30)
""")
        r = araclar.calistir([str(yol)], zaman_asimi=1)
        self.assertTrue(r["zaman_asimi"])
        self.assertIn("basladi", r["stdout"])
        time.sleep(2)
        self.assertFalse(iz.exists())


if __name__ == "__main__":
    unittest.main()
