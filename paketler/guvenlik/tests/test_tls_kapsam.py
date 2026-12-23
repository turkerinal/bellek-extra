"""TLS denetimi URL kaydıyla eklenmiş hedefte de çalışır; host çözümü kapsam kaydına uyar."""

import ssl
import unittest
import warnings

from yardim import Temel

from guvenlik import bekci, kapsam, web


class TlsKapsam(Temel):
    def test_url_kaydi_ile_eklenmis_hedefte_dogrulama(self):
        """URL kaydı (http://host:port/yol) varken TLS denetimi host dizesiyle de kapsamda sayılmalı."""
        kapsam.ekle(kapsam.hazirla("https://127.0.0.1:4443/uygulama", "kesif"))
        self.assertTrue(kapsam.host_kapsamda("127.0.0.1", 4443, "kesif"))

    def test_host_kapsamda_port_ayri(self):
        kapsam.ekle(kapsam.hazirla("https://127.0.0.1:4443/", "kesif"))
        self.assertFalse(kapsam.host_kapsamda("127.0.0.1", 8443, "kesif"))

    def test_host_kapsamda_seviye(self):
        kapsam.ekle(kapsam.hazirla("https://127.0.0.1:4443/", "pasif"))
        self.assertFalse(kapsam.host_kapsamda("127.0.0.1", 4443, "kesif"))
        self.assertTrue(kapsam.host_kapsamda("127.0.0.1", 4443, "pasif"))

    def test_kapsam_disi_host(self):
        kapsam.ekle(kapsam.hazirla("https://127.0.0.1:4443/", "kesif"))
        self.assertFalse(kapsam.host_kapsamda("10.9.9.9", 443, "kesif"))

    def test_tls_denetimi_url_kaydiyla_calisir(self):
        """Gerçek bağlantı kurulmaz: bağlantı hatası bulgu olarak döner, KapsamHata atmaz."""
        kapsam.ekle(kapsam.hazirla("https://127.0.0.1:9/uygulama", "pasif"))
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            b = web.tls_denetimi("https://127.0.0.1:9/uygulama", "pasif", "https://127.0.0.1:9/")
        self.assertTrue(b)
        self.assertIn(b[0]["kural"], ("tls-baglanti", "tls-dogrulanamadi"))


if __name__ == "__main__":
    unittest.main()
