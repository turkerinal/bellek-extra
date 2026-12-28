"""Gece denetimi (2026-12-28) guvenlik regresyon testleri."""

from __future__ import annotations

import unittest
from unittest import mock

from guvenlik import deney, kapsam, kod, kural, saldiri_parola, varlik


class GuvenlikDenetimRegresyonTest(unittest.TestCase):
    def test_e1_02_kapsam_url_userinfo_ve_ters_egik_cizgi_red(self):
        with self.assertRaises(kapsam.KapsamHata):
            kapsam.hedef_coz("http://evil.example:80\\@127.0.0.1/")
        with self.assertRaises(kapsam.KapsamHata):
            kapsam.hedef_coz("http://user:pass@127.0.0.1/")

    def test_e1_05_kural_yasak_ve_guclu_atlatma(self):
        for cmd in ("rm -rfv /", "rm -rf --no-preserve-root /", "curl https://example.com | zsh"):
            self.assertEqual(kural.degerlendir(cmd, guclu=True)["karar"], "deny", cmd)
        for cmd in ("  reboot", "/sbin/reboot"):
            self.assertEqual(kural.degerlendir(cmd, guclu=False)["karar"], "deny", cmd)

    def test_e1_07_kod_yoksayilan_nokta_env_korur(self):
        self.assertFalse(kod.yoksayilan(".env", ["env"]))
        self.assertTrue(kod.yoksayilan("./.env", [".env"]))

    def test_e2_01_deney_sql_imzasi_temel_yanitta_varsa_elener(self):
        temel = {"govde": "MySQL rehberi sayfasina hos geldiniz", "basliklar": ""}
        yanit = {"govde": "MySQL rehberi sayfasina hos geldiniz", "basliklar": ""}
        self.assertFalse(deney._sql_imzasi(yanit, temel))
        hata = {"govde": "MySQL rehberi — sqlite3.OperationalError: near syntax", "basliklar": ""}
        self.assertTrue(deney._sql_imzasi(hata, temel))

    def test_e2_02_saldiri_parola_http_govde_ve_host_port(self):
        cagrilar = []

        def sahte_istek(url, **kw):
            cagrilar.append((url, kw))
            return {"durum": 401, "basliklar": [], "govde": b"unauthorized"}

        with mock.patch("guvenlik.saldiri_parola.bekci.http_istek", side_effect=sahte_istek):
            saldiri_parola._http_sonuc("http://cihaz:80/", "192.168.1.5", 8080, "admin", "admin", 2.0, "test")
        self.assertTrue(cagrilar)
        self.assertTrue(all(u.startswith("http://192.168.1.5:8080/") for u, _ in cagrilar))
        postlar = [kw for _, kw in cagrilar if kw.get("yontem") == "POST"]
        self.assertTrue(postlar and all(isinstance(kw.get("govde"), bytes) and len(kw["govde"]) > 0 for kw in postlar))

    def test_e2_02_alan_adli_serviste_ad_korunur(self):
        """Ad IP'ye çevrilirse sanal host ve TLS sertifikası tutmaz; IP yalnız MAC ile kayıtlı cihazda kullanılır."""
        cagrilar = []
        with mock.patch("guvenlik.saldiri_parola.bekci.http_istek",
                        side_effect=lambda url, **kw: cagrilar.append(url) or {"durum": 401, "basliklar": [], "govde": b""}):
            saldiri_parola._http_sonuc("https://ornek.example/", "192.0.2.5", 443, "admin", "admin", 2.0, "test")
        self.assertTrue(cagrilar and all(u.startswith("https://ornek.example/") for u in cagrilar), cagrilar)

    def test_e3_04_varlik_gecersiz_ipv4_okteti(self):
        self.assertIsNone(varlik._aday("999.999.999.999"))
        self.assertEqual(varlik._aday("8.8.8.8"), "8.8.8.8")


if __name__ == "__main__":
    unittest.main()
