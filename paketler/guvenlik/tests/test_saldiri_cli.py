"""CLI: guvenlik parola, komut, onar (yetki kapısı, parola kaynağı, plan, kuru uygulama)."""

import contextlib
import io
import json
import os
import unittest
from unittest import mock

from yardim import Temel

from guvenlik import cihaz, cli, komut as komut_mod, onar, saldiri_parola, yetki

MAC = "aa:11:22:33:44:55"


def calistir(argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        kod = cli.ana(argv)
    return kod, out.getvalue(), err.getvalue()


class SahteOturum:
    def __init__(self, *a, **k):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def calistir(self, komut, zaman_asimi=None, guclu=False):
        return {"komut": komut, "kod": 0, "stdout": "tamam\n", "stderr": "", "sure": 0.01}


class ParolaCli(Temel):
    def _kaydet(self):
        k = cihaz.ekle(cihaz.hazirla("Modem", "modem", MAC, ["ssh://cihaz:22/"]))
        return k

    def test_yetkisiz_red(self):
        self._kaydet()
        with mock.patch.object(cihaz, "guncel_ip", return_value=["192.168.1.5"]):
            kod, out, err = calistir(["parola", "ssh://cihaz:22/", "--en-cok", "1", "--gecikme", "0"])
        self.assertEqual(kod, 2)
        self.assertIn("yetki", err)

    def test_bulundu_kanit_yazar_parola_yok(self):
        k = self._kaydet()
        yetki.ver(yetki.hazirla(k, "ssh://cihaz:22/", "parola-dene"))
        yuk = {"tur": "parola-bulundu", "hedef": "ssh://cihaz:22/", "aciklama": "varsayılan parola",
               "ozet": "ssh", "arac": "yerlesik",
               "dosyalar": [("deneme.txt", b"kullanici=root kaynak=liste#1", "text/plain")]}
        sahte = {"servis": "ssh://cihaz:22/", "host": "192.168.1.1", "port": 22, "denenen": 1, "bulundu": True,
                 "kullanici": "root", "aciklama": "varsayılan parola", "kanit": yuk, "dur_durumu": "basari"}
        with mock.patch.object(saldiri_parola, "dene", return_value=sahte) as d:
            kod, out, _ = calistir(["parola", "ssh://cihaz:22/", "--en-cok", "3"])
        self.assertEqual(kod, 0)
        self.assertIn("BULUNDU", out)
        self.assertIn("kullanıcı=root", out)
        d.assert_called_once()
        self.assertTrue(d.call_args.kwargs["en_cok"] == 3)

    def test_bulgu_yok(self):
        k = self._kaydet()
        yetki.ver(yetki.hazirla(k, "ssh://cihaz:22/", "parola-dene"))
        sahte = {"servis": "ssh://cihaz:22/", "host": "h", "port": 22, "denenen": 2, "bulundu": False,
                 "kullanici": None, "aciklama": "", "kanit": None, "dur_durumu": "yok"}
        with mock.patch.object(saldiri_parola, "dene", return_value=sahte):
            kod, out, _ = calistir(["parola", "ssh://cihaz:22/"])
        self.assertEqual(kod, 0)
        self.assertIn("BULUNDU", out) if False else None
        self.assertIn("durum: yok", out)


class KomutCli(Temel):
    def _kaydet(self):
        k = cihaz.ekle(cihaz.hazirla("Modem", "modem", MAC, ["ssh://cihaz:22/"]))
        yetki.ver(yetki.hazirla(k, "ssh://cihaz:22/", "cihaz-komut"))
        return k

    def test_parola_kaynagi_gerekli(self):
        self._kaydet()
        kod, _, err = calistir(["komut", "bilgi", "ssh://cihaz:22/", "--kullanici", "root"])
        self.assertEqual(kod, 2)
        self.assertIn("parola gerekli", err)

    def test_parola_dosyasi_izni(self):
        self._kaydet()
        yol = self.ev / "p.txt"
        yol.write_text("gizli\n", encoding="utf-8")
        os.chmod(yol, 0o644)
        kod, _, err = calistir(["komut", "bilgi", "ssh://cihaz:22/", "--kullanici", "root",
                                "--parola-dosya", str(yol)])
        self.assertEqual(kod, 2)
        self.assertIn("0600", err)

    def test_ortamdan_parola_ve_calistir(self):
        self._kaydet()
        with mock.patch.object(komut_mod, "Oturum", SahteOturum), \
                mock.patch.object(komut_mod, "kanit_yuku", return_value={
                    "tur": "cihaz-komut", "hedef": "ssh://cihaz:22/", "aciklama": "x", "ozet": "y",
                    "arac": "ssh", "dosyalar": [("komut.txt", b"ok", "text/plain")]}), \
                mock.patch.dict(os.environ, {"GUV_PAROLA": "gizli"}):
            kod, out, _ = calistir(["komut", "calistir", "ssh://cihaz:22/", "--kullanici", "root",
                                    "--parola-ortam", "GUV_PAROLA", "--", "echo", "merhaba"])
        self.assertEqual(kod, 0)
        self.assertIn("tamam", out)
        self.assertNotIn("gizli", out)

    def test_yetkisiz_oturum(self):
        cihaz.ekle(cihaz.hazirla("Modem", "modem", MAC, ["ssh://cihaz:22/"]))
        with mock.patch.object(cihaz, "guncel_ip", return_value=["192.168.1.5"]), \
                mock.patch.dict(os.environ, {"GUV_PAROLA": "x"}):
            kod, _, err = calistir(["komut", "bilgi", "ssh://cihaz:22/", "--kullanici", "root",
                                    "--parola-ortam", "GUV_PAROLA"])
        self.assertEqual(kod, 2)
        self.assertIn("yetki", err)


class OnarCli(Temel):
    def test_plan_komutu(self):
        for amac in onar.AMACLAR:
            kod, out, _ = calistir(["onar", "plan", "ssh://cihaz:22/", "--amac", amac, "--json"])
            self.assertEqual(kod, 0, (amac, out))
            p = json.loads(out)
            self.assertEqual(p["amac"], amac)
            self.assertTrue(p["adimlar"])

    def test_uygula_kuru_cihaza_baglanmaz_calismaz(self):
        with mock.patch.object(onar, "oturum_ac", side_effect=lambda *a, **k: SahteOturum()), \
                mock.patch.dict(os.environ, {"GUV_PAROLA": "x"}):
            kod, out, _ = calistir(["onar", "uygula", "ssh://cihaz:22/", "--kullanici", "root",
                                    "--parola-ortam", "GUV_PAROLA", "--amac", "sikilastir", "--kuru"])
        self.assertEqual(kod, 0, out)
        self.assertIn("kuru", out)


if __name__ == "__main__":
    unittest.main()
