"""CLI: deney, yeniden-test, gurultu ve kanit paketle/paket-dogrula akışları."""

import contextlib
import io
import json
import unittest
from unittest import mock

from yardim import Temel

from guvenlik import cihaz, cli, deney, gurultu, kanit, kapsam, yetki, yeniden_test

MAC = "aa:11:22:33:44:55"


def calistir(argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        kod = cli.ana(argv)
    return kod, out.getvalue(), err.getvalue()


class DeneyCli(Temel):
    def test_yetkisiz_web_enjeksiyon_reddedilir(self):
        with mock.patch.object(deney, "sqli_dene", side_effect=kapsam.KapsamHata("yetki yok")):
            kod, _, err = calistir(["deney", "sqli", "https://ornek.invalid/?q=1", "--parametre", "q"])
        self.assertEqual(kod, 2)
        self.assertIn("kapsam", err)

    def test_kanitlandi_kanit_yazar(self):
        yuk = {"tur": "web-enjeksiyon", "hedef": "https://ornek.invalid/?q=1", "aciklama": "sql hata",
               "ozet": "sql", "arac": "yerlesik-oracle",
               "dosyalar": [("istek-yanit.txt", b"sql syntax error", "text/plain")]}
        s = {"sonuc": "kanitlandi", "url": "https://ornek.invalid/?q=1", "parametre": "q", "denenen": 3,
             "not": "hata imzası", "bulgu": {"baslik": "SQLi"}, "kanit": yuk}
        with mock.patch.object(deney, "sqli_dene", return_value=s):
            kod, out, _ = calistir(["deney", "sqli", "https://ornek.invalid/?q=1", "--parametre", "q", "--json"])
        self.assertEqual(kod, 0, out)
        veri = json.loads(out)
        self.assertEqual(veri["kanit_id"][:2], "K-")
        self.assertEqual(len(kanit.bulgu_kanitlari("yok")), 0)
        self.assertEqual(kanit.liste(tur="web-enjeksiyon")[0]["id"], veri["kanit_id"])

    def test_bulgu_yok_cikis_1(self):
        s = {"sonuc": "yok", "url": "https://ornek.invalid/", "parametre": "q", "denenen": 4, "not": "",
             "bulgu": None, "kanit": None}
        with mock.patch.object(deney, "zamanlama_dene", return_value=s):
            kod, out, _ = calistir(["deney", "zamanlama", "https://ornek.invalid/?q=1", "--parametre", "q"])
        self.assertEqual(kod, 1)
        self.assertIn("sonuç: yok", out)

    def test_batch_cikti(self):
        s = {"url": "https://ornek.invalid/?q=1", "parametre": "q", "denenen": 2,
             "sonuclar": [{"deger": "{{7*7}}", "durum": 200, "boyut": 10, "yansidi": True}]}
        with mock.patch.object(deney, "batch_probe", return_value=s):
            kod, out, _ = calistir(["deney", "batch", "https://ornek.invalid/?q=1", "--parametre", "q"])
        self.assertEqual(kod, 0)
        self.assertIn("yansıdı=evet", out)

    def test_deney_hatasi_cikis_2(self):
        with mock.patch.object(deney, "sqli_dene", side_effect=deney.DeneyHata("parametre adı geçersiz")):
            kod, _, err = calistir(["deney", "sqli", "https://ornek.invalid/?q=1", "--parametre", "q"])
        self.assertEqual(kod, 2)
        self.assertIn("geçersiz", err)


class YenidenTestCli(Temel):
    def test_degerlendir(self):
        kod, out, _ = calistir(["yeniden-test", "degerlendir", "--tetiklendi", "hayir", "--kontrol", "evet"])
        self.assertEqual(kod, 0)
        self.assertIn("duzeltildi", out)
        kod, out, _ = calistir(["yeniden-test", "degerlendir", "--tetiklendi", "hayir", "--kontrol", "yok"])
        self.assertEqual(kod, 0)
        self.assertIn("belirsiz", out)

    def test_kaydet_ve_gecmis_rapor(self):
        dosya = self.ev / "kanit.txt"
        dosya.write_text("tetikleyici değil\n", encoding="utf-8")
        kod, out, _ = calistir(["yeniden-test", "kaydet", "G-12345678", "--tetiklendi", "hayir", "--kontrol", "evet",
                                "--ozet", "düzeltildi", "--hedef", "https://ornek.invalid/", "--dosya", str(dosya)])
        self.assertEqual(kod, 0, out)
        kayit = yeniden_test.son("G-12345678")
        self.assertEqual(kayit["sonuc"], "duzeltildi")
        self.assertIsNotNone(kayit["kanit_id"])
        kod, out, _ = calistir(["yeniden-test", "gecmis", "G-12345678"])
        self.assertEqual(kod, 0)
        self.assertIn("duzeltildi", out)
        kod, out, _ = calistir(["yeniden-test", "rapor", "G-12345678"])
        self.assertEqual(kod, 0)
        self.assertIn("## Yeniden test", out)

    def test_gecersiz_bulgu_id_ve_eksik_secenek(self):
        kod, _, err = calistir(["yeniden-test", "kaydet", "../x", "--sonuc", "duzeltildi"])
        self.assertEqual(kod, 2)
        self.assertIn("hata", err)
        kod, _, err = calistir(["yeniden-test", "kaydet", "G-12345678"])
        self.assertEqual(kod, 2)
        self.assertIn("--sonuc", err)
        kod, _, err = calistir(["yeniden-test", "kaydet", "G-12345678", "--sonuc", "duzeltildi",
                                "--dosya", str(self.ev / "yok.txt")])
        self.assertEqual(kod, 2)

    def test_bos_gecmis(self):
        kod, out, _ = calistir(["yeniden-test", "gecmis", "G-00000000"])
        self.assertEqual(kod, 0)
        self.assertIn("kaydı yok", out)


class GurultuCli(Temel):
    def test_profil_ve_arac(self):
        kod, out, _ = calistir(["gurultu", "--profil", "sessiz", "--arac", "nmap", "--json"])
        self.assertEqual(kod, 0)
        veri = json.loads(out)
        self.assertEqual(veri["profil"]["ad"], "sessiz")
        self.assertEqual(veri["bayraklar"], gurultu.arac_bayraklari("nmap", "sessiz"))
        kod, out, _ = calistir(["gurultu"])
        self.assertEqual(kod, 0)
        self.assertIn("dengeli", out)
        kod, out, _ = calistir(["gurultu", "--arac", "bilinmeyen"])
        self.assertEqual(kod, 0)
        self.assertIn("tanınmıyor", out)


if __name__ == "__main__":
    unittest.main()
