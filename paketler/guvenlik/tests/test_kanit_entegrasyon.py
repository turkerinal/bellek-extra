"""Kanıt toplama entegrasyonu: CLI, rapor bölümü, ev/usb/operasyon bağlantısı (ağ yok, modüller sahte)."""

import contextlib
import io
import json
import sys
import types
import unittest
from unittest import mock

from yardim import Temel

from guvenlik import kanit, kanit_toplama, kosu, operasyon, rapor


def calistir(argv):
    from guvenlik import cli
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        kod = cli.ana(argv)
    return kod, out.getvalue(), err.getvalue()


class _SahteCihaz:
    """kanit_cihaz fonksiyonlarının sahtesi; sınıf öznitelikleri patchelenirken düz fonksiyon olarak alınır."""

    @staticmethod

    def vnc_kaniti(ip, port, seviye="kesif", zaman_asimi=5.0):
        return [{"tur": "ekran-goruntusu", "hedef": f"{ip}:{port}", "aciklama": f"{ip}:{port} anonim VNC",
                 "ozet": "ekran", "arac": "rfb",
                 "dosyalar": [("ekran.png", b"\x89PNG\r\n\x1a\nfake", "image/png")]}]

    @staticmethod
    def ftp_anon_kaniti(ip, port=21, seviye="kesif", zaman_asimi=5.0):
        return [{"tur": "dosya-erisimi", "hedef": f"{ip}:{port}", "aciklama": "anonim ftp",
                 "ozet": "liste", "arac": "ftp",
                 "dosyalar": [("liste.txt", b"a.txt\n", "text/plain")]}]

    @staticmethod
    def smb_anon_kaniti(ip, port=445, seviye="kesif"):
        return []

    @staticmethod
    def http_acik_kaniti(url, seviye="kesif", zaman_asimi=5.0):
        return [{"tur": "servis-erisimi", "hedef": url, "aciklama": "açık sayfa", "ozet": "200",
                 "arac": "yerlesik",
                 "dosyalar": [("sayfa.txt", b"HTTP 200", "text/plain")]}]

    @staticmethod
    def telefon_yama_kaniti(serial, adb_fn=None, screencap=True):
        return [{"tur": "telefon-yama", "hedef": f"android:{serial}", "aciklama": "yama 2021-01-01",
                 "ozet": "eski", "arac": "adb",
                 "dosyalar": [("getprop.txt", b"ro.build.version.security_patch=2021-01-01", "text/plain")]}]

    @staticmethod
    def kurulu_apk_kaniti(serial, adb_fn=None):
        return []


def _sahte_cihaz_yamasi():
    """Gerçek kanit_cihaz modülünü sahte fonksiyonlarla yamalar; contextmanager döner."""
    from contextlib import ExitStack
    from guvenlik import kanit_cihaz
    yigin = ExitStack()
    for ad in ("vnc_kaniti", "ftp_anon_kaniti", "smb_anon_kaniti", "http_acik_kaniti",
               "telefon_yama_kaniti", "kurulu_apk_kaniti"):
        yigin.enter_context(mock.patch.object(kanit_cihaz, ad, getattr(_SahteCihaz, ad)))
    return yigin


class Toplama(Temel):
    def test_cihaz_kanitlari_portlara_gore(self):
        from contextlib import ExitStack
        from guvenlik import kanit_kamera
        with ExitStack() as y:
            y.enter_context(_sahte_cihaz_yamasi())
            y.enter_context(mock.patch.object(kanit_kamera, "kamera_kanitlari", return_value=[
                {"tur": "kamera-kare", "hedef": "192.168.1.50:8080", "aciklama": "kamera karesi",
                 "ozet": "snapshot", "arac": "yerlesik",
                 "dosyalar": [("kamera-192.168.1.50-8080.jpg", b"\xff\xd8\xff\xd9", "image/jpeg")]}]))
            kayitlar = kanit_toplama.cihaz_kanitlari("192.168.1.50", [8080, 21, 5900, 445], "kesif",
                                                    kosu="kosu-1")
        turler = {k["tur"] for k in kayitlar}
        self.assertIn("kamera-kare", turler)
        self.assertIn("ekran-goruntusu", turler)
        self.assertIn("dosya-erisimi", turler)
        self.assertIn("servis-erisimi", turler)
        self.assertTrue(all(k["kosu"] == "kosu-1" for k in kayitlar))
        self.assertEqual(len(kanit.liste(kosu="kosu-1")), len(kayitlar))
        # tekrar toplama aynı sayıda kalır, yîneleri ekler
        self.assertGreaterEqual(len(kanit_toplama.kaydet_payload(
            [{"tur": "x", "hedef": "h", "aciklama": "a", "dosyalar": [("a.txt", b"1", "text/plain")]}],
            kosu="kosu-1")), 1)

    def test_usb_kanitlari(self):
        with _sahte_cihaz_yamasi():
            kayitlar = kanit_toplama.usb_kanitlari("SERI1", kosu="usb-kosu")
        self.assertEqual([k["tur"] for k in kayitlar], ["telefon-yama"])

    def test_ev_kanitlari(self):
        from contextlib import ExitStack
        from guvenlik import kanit_kamera
        with ExitStack() as y:
            y.enter_context(_sahte_cihaz_yamasi())
            y.enter_context(mock.patch.object(kanit_kamera, "kamera_kanitlari", return_value=[]))
            kayitlar = kanit_toplama.ev_kanitlari(
                {"ek": {"acik_port": {"192.168.1.50": [5900]}}}, kosu="ev-1")
        self.assertEqual(len(kayitlar), 1)
        self.assertEqual(kayitlar[0]["tur"], "ekran-goruntusu")
        self.assertEqual(kayitlar[0]["kosu"], "ev-1")

    def test_bozuk_yuk_kanit_toplamayi_durdurmaz(self):
        kayitlar = kanit_toplama.kaydet_payload([
            {"tur": "x", "hedef": "h", "aciklama": "a", "dosyalar": []},  # dosyasız: KanitHata
            {"tur": "y", "hedef": "h", "aciklama": "b", "dosyalar": [("a.txt", b"1", "text/plain")]},
            "bozuk",
        ])
        self.assertEqual([k["tur"] for k in kayitlar], ["y"])


class RaporKanit(Temel):
    def test_run_raporunda_kanit_bolumu(self):
        k = kanit.kaydet("kamera-kare", "192.168.1.50:8080", "kamera karesi",
                         [("kamera.jpg", b"\xff\xd8\xff\xd9", "image/jpeg")], kosu="kosu-r")
        bilgi = {"ad": "kosu-r", "tur": "web", "hedef": "http://x/", "komut": ["web"], "surum": "0.11.0",
                 "baslangic": "2026-01-01T00:00:00", "sure": 1.0, "adimlar": [], "atlananlar": [], "hatalar": [],
                 "acik_ozet": {}, "bulgu_sayisi": 0, "ek": {}}
        metin = rapor.rapor_md(bilgi, [])
        self.assertIn("## Kanıtlar", metin)
        self.assertIn(k["id"], metin)
        self.assertIn("kamera.jpg", metin)
        # başka koşunun kanıtı bu rapora girmez
        bilgi["ad"] = "baska-kosu"
        self.assertNotIn(k["id"], rapor.rapor_md(bilgi, []))

    def test_operasyon_raporu_kanit_bolumu(self):
        k = kanit.kaydet("servis-erisimi", "https://ornek.invalid/", "açık sayfa",
                         [("sayfa.txt", b"HTTP 200", "text/plain")], kosu="op-r")
        metin = operasyon.rapor_md([], [], [k])
        self.assertIn("## Kanıtlar", metin)
        self.assertIn(k["id"], metin)


class CliKanit(Temel):
    def test_liste_goster_dogrula(self):
        k = kanit.kaydet("kamera-kare", "192.168.1.50:8080", "kamera karesi",
                         [("kamera.jpg", b"\xff\xd8\xff\xd9", "image/jpeg")])
        kod, out, _ = calistir(["kanit", "liste"])
        self.assertEqual(kod, 0)
        self.assertIn(k["id"], out)
        kod, out, _ = calistir(["kanit", "goster", k["id"], "--json"])
        self.assertEqual(kod, 0)
        veri = json.loads(out)
        self.assertEqual(veri["sorunlar"], [])
        self.assertTrue(veri["dosyalar"][0]["dosya"].startswith(k["id"] + "/"))
        kod, out, _ = calistir(["kanit", "dogrula"])
        self.assertEqual(kod, 0)
        self.assertIn("doğrulandı", out)
        # dosya bozulursa çıkış 1
        yol = kanit.kanit_dizini() / k["dosyalar"][0]["dosya"]
        yol.write_bytes(b"bozuk")
        kod, out, _ = calistir(["kanit", "dogrula", k["id"]])
        self.assertEqual(kod, 1)
        kod, _, _ = calistir(["kanit", "goster", "K-yok"])
        self.assertEqual(kod, 1)

    def test_liste_filtresi(self):
        k1 = kanit.kaydet("kamera-kare", "h1", "a", [("a.jpg", b"\xff\xd8\xff\xd9", "image/jpeg")], kosu="k1")
        kanit.kaydet("ekran-goruntusu", "h2", "b", [("b.png", b"\x89PNG\r\n\x1a\nx", "image/png")], kosu="k2")
        kod, out, _ = calistir(["kanit", "liste", "--tur", "kamera-kare", "--json"])
        self.assertEqual(kod, 0)
        self.assertEqual([k["id"] for k in json.loads(out)], [k1["id"]])

    def test_toplas_arguman_yok(self):
        kod, _, err = calistir(["kanit", "topla"])
        self.assertEqual(kod, 2)
        self.assertIn("--host", err)

    def test_katalog_kanit(self):
        from guvenlik import katalog
        self.assertIn("kanit", [k["id"] for k in katalog.oneri("kamera karesi kanıtla")["oneriler"]])


if __name__ == "__main__":
    unittest.main()
