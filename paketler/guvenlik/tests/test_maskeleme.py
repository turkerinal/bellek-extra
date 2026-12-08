"""Kanıt ve açıklamada bilinen sır biçimleri hiçbir ayrıştırıcıda ham kalmaz (tek merkez: bulgu.yeni)."""

import json
import unittest

from yardim import Temel

from guvenlik import ayristicilar, bulgu


class Maskeleme(Temel):
    def test_bilinen_bicimler(self):
        ornekler = {
            "aws": ("AKIA" "IOSFODNN7EXAMPL2", "AKIA…"),
            "github": ("ghp_" + "a" * 36, "ghp_…"),
            "stripe": ("sk_live_" + "b" * 24, "sk_l…"),
            "slack": ("xoxb-" "1234567890-abcdefghij", "xoxb…"),
            "google": ("AIza" + "c" * 35, "AIza…"),
            "ozel": ("-----BEGIN RSA PRIVATE " "KEY-----", "----…"),
        }
        for ad, (ham, maske) in ornekler.items():
            with self.subTest(ad=ad):
                b = bulgu.yeni("x", "sir", "yuksek", "b", "k", "h", kanit=f"değer: {ham} son",
                               aciklama=f"açıklama {ham}")
                self.assertNotIn(ham, b["kanit"])
                self.assertNotIn(ham, b["aciklama"])
                self.assertIn(maske, b["kanit"])

    def test_ozel_anahtar_govdesi_de_gizlenir(self):
        govde = "MIIEowIBAAKCAQEA1234567890abcdefghij"
        b = bulgu.yeni("x", "sir", "kritik", "b", "k", "h",
                       kanit=f"-----BEGIN PRIVATE " f"KEY-----\n{govde}\n-----END PRIVATE " "KEY-----")
        self.assertNotIn(govde, b["kanit"])

    def test_siradan_metin_dokunulmaz(self):
        b = bulgu.yeni("semgrep", "sast", "orta", "SQL", "a.py:1", "/k", kanit="cursor.execute('select 1')")
        self.assertEqual(b["kanit"], "cursor.execute('select 1')")

    def test_trivy_sir_kaniti(self):
        veri = {"Results": [{"Target": ".env", "Secrets": [
            {"RuleID": "aws-key", "Title": "AWS", "Severity": "CRITICAL", "StartLine": 2,
             "Match": "AWS_KEY=AKIA" "IOSFODNN7EXAMPL2"}]}]}
        b = ayristicilar.ayristir("trivy", json.dumps(veri), "/k", kok="/k")
        self.assertNotIn("AKIA" "IOSFODNN7EXAMPL2", b[0]["kanit"])
        self.assertIn("AKIA…", b[0]["kanit"])

    def test_semgrep_satiri_sir_icerirse(self):
        veri = {"results": [{"check_id": "generic.secret", "path": "a.py", "start": {"line": 3},
                             "extra": {"severity": "ERROR", "message": "gizli değer",
                                       "lines": 'token = "ghp_' + "z" * 36 + '"'}}]}
        b = ayristicilar.ayristir("semgrep", json.dumps(veri), "/k", kok="/k")
        self.assertNotIn("ghp_" + "z" * 36, b[0]["kanit"])

    def test_baslik_metni_dokunulmaz(self):
        b = bulgu.yeni("x", "web", "orta", "b", "k", "h", aciklama="server: nginx/1.24", kanit="id=1")
        self.assertEqual(b["aciklama"], "server: nginx/1.24")


if __name__ == "__main__":
    unittest.main()
