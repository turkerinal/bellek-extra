"""Kanıt rolleri, alıntı doğrulaması, istek alanı ve çevrimdışı ZIP kanıt paketi."""

import contextlib
import io
import json
import stat
import unittest
import zipfile
from pathlib import Path

from yardim import Temel

from guvenlik import cli, kanit


def calistir(argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        kod = cli.ana(argv)
    return kod, out.getvalue(), err.getvalue()


class RollerAlintiIstek(Temel):
    def test_rol_gecerli_ve_varsayilan(self):
        k = kanit.kaydet("web", "https://ornek.invalid/", "x", [("a.txt", b"ok", "text/plain")])
        self.assertEqual(k["rol"], "proof")
        for rol in kanit.ROLLER:
            r = kanit.kaydet("web", "h", "x", [("a.txt", b"ok", "text/plain")], rol=rol)
            self.assertEqual(r["rol"], rol)
            self.assertEqual(kanit.dogrula(r), [])

    def test_rol_bilinmeyen_reddedilir(self):
        with self.assertRaises(kanit.KanitHata):
            kanit.kaydet("web", "h", "x", [("a.txt", b"ok", "text/plain")], rol="uydurma")
        k = kanit.kaydet("web", "h", "x", [("a.txt", b"ok", "text/plain")])
        k["rol"] = "uydurma"
        self.assertTrue(any("rol" in s for s in kanit.dogrula(k)))

    def test_alinti_dosyada_var_yok(self):
        k = kanit.kaydet("web", "h", "x", [("yanit.txt", b"satir bir\nikinci   satir\n", "text/plain")],
                         alintilar=["ikinci satir", "satir bir"])
        self.assertEqual(kanit.alinti_dogrula(k), [])
        self.assertEqual(kanit.dogrula(k), [])
        k2 = kanit.kaydet("web", "h", "x", [("yanit.txt", b"yalnizca bu", "text/plain")],
                          alintilar=["dosyada olmayan alinti"])
        sorun = kanit.dogrula(k2)
        self.assertTrue(any("alıntı" in s for s in sorun))

    def test_alinti_temizleme_siniri_ve_tipi(self):
        k = kanit.kaydet("web", "h", "x", [("a.txt", b"x", "text/plain")],
                         alintilar=[" a\x1b[31mb\x1b[0m ", "", None] + ["y"] * 20)
        self.assertLessEqual(len(k["alintilar"]), kanit.AZAMI_ALINTI)
        self.assertEqual(k["alintilar"][0], "ab")
        with self.assertRaises(kanit.KanitHata):
            kanit.kaydet("web", "h", "x", [("a.txt", b"x", "text/plain")], alintilar="tek metin")

    def test_istek_alani_temizlenir_ve_sir_gizlenir(self):
        k = kanit.kaydet("web", "h", "x", [("a.txt", b"x", "text/plain")],
                         istek={"yontem": "post", "url": "https://kullanici:" + "parola" + "@ornek.invalid/a?k=ghp_" + "A" * 24,
                                "durum": "200", "boyut": "12", "sha256": "A" * 64})
        self.assertEqual(k["istek"]["yontem"], "POST")
        self.assertEqual(k["istek"]["durum"], 200)
        self.assertEqual(k["istek"]["boyut"], 12)
        self.assertEqual(k["istek"]["sha256"], "a" * 64)
        self.assertNotIn("parola" + "@", k["istek"]["url"])
        self.assertNotIn("ghp_" + "A" * 24, k["istek"]["url"])
        self.assertEqual(kanit.dogrula(k), [])
        with self.assertRaises(kanit.KanitHata):
            kanit.kaydet("web", "h", "x", [("a.txt", b"x", "text/plain")], istek="metin")

    def test_istek_sha_bozuk_uyari(self):
        k = kanit.kaydet("web", "h", "x", [("a.txt", b"x", "text/plain")], istek={"yontem": "GET"})
        k["istek"]["sha256"] = "kisa"
        self.assertTrue(any("istek" in s for s in kanit.dogrula(k)))


class Paket(Temel):
    def _kanit(self):
        return kanit.kaydet("web", "https://ornek.invalid/", "sql hata", [("yanit.txt", b"sql syntax error", "text/plain")],
                            rol="proof", alintilar=["sql syntax"], istek={"yontem": "GET", "url": "https://ornek.invalid/?q=1",
                                                                           "durum": 500, "boyut": 17})

    def test_paketle_ve_dogrula(self):
        k = self._kanit()
        r = kanit.paketle([k["id"]])
        yol = Path(r["yol"])
        self.assertTrue(yol.is_file())
        self.assertEqual(r["kanitlar"], [k["id"]])
        self.assertEqual(stat.S_IMODE(yol.stat().st_mode), 0o600)
        with zipfile.ZipFile(yol) as z:
            adlar = set(z.namelist())
            self.assertIn("manifest.json", adlar)
            self.assertIn(f"kanit/{k['id']}/kanit.json", adlar)
            self.assertIn(f"kanit/{k['id']}/yanit.txt", adlar)
            manifest = json.loads(z.read("manifest.json"))
            self.assertEqual(manifest["surum"], kanit.PAKET_SURUM)
            self.assertEqual(manifest["kanitlar"][0]["alintilar"], ["sql syntax"])
        d = kanit.paket_dogrula(yol)
        self.assertTrue(d["gecerli"], d["sorunlar"])
        self.assertEqual((d["kanitlar"], d["dosyalar"]), (1, 1))
        self.assertEqual(len(d["sha256"]), 64)
        kod, out, _ = calistir(["kanit", "paket-dogrula", str(yol)])
        self.assertEqual(kod, 0, out)
        self.assertIn("paket geçerli", out)

    def test_paketle_tum_ve_cikti_yolu(self):
        a = self._kanit()
        b = kanit.kaydet("ag", "yerel", "b", [("x.txt", b"b", "text/plain")])
        cikti = self.ev / "dis" / "kanit.zip"
        r = kanit.paketle(None, cikti)
        self.assertEqual(r["yol"], str(cikti))
        self.assertEqual(sorted(r["kanitlar"]), sorted([a["id"], b["id"]]))
        self.assertTrue(kanit.paket_dogrula(cikti)["gecerli"])

    def test_kanit_yoksa_hata_bos_depoda(self):
        with self.assertRaises(kanit.KanitHata):
            kanit.paketle()

    def test_olmayan_kimlik(self):
        self._kanit()
        with self.assertRaises(kanit.KanitHata):
            kanit.paketle(["K-0000000000"])

    def test_bozuk_dosyali_kanit_paketlenmez(self):
        k = self._kanit()
        (kanit.kanit_dizini() / k["dosyalar"][0]["dosya"]).write_bytes(b"degisti")
        with self.assertRaises(kanit.KanitHata):
            kanit.paketle([k["id"]])

    def test_kurcalanmis_paket_yakalanir(self):
        k = self._kanit()
        r = kanit.paketle([k["id"]])
        with zipfile.ZipFile(r["yol"], "a", zipfile.ZIP_DEFLATED) as z:
            z.writestr(f"kanit/{k['id']}/yanit.txt", b"baska icerik")
        d = kanit.paket_dogrula(r["yol"])
        self.assertFalse(d["gecerli"])
        self.assertTrue(any("boyut" in s or "sha256" in s or "yinelenen" in s for s in d["sorunlar"]))
        kod, out, _ = calistir(["kanit", "paket-dogrula", r["yol"]])
        self.assertEqual(kod, 1)
        self.assertIn("paket geçersiz", out)

    def test_manifest_silinen_paket(self):
        k = self._kanit()
        yol = Path(kanit.paketle([k["id"]])["yol"])
        bozuk = self.ev / "bozuk.zip"
        with zipfile.ZipFile(yol) as src, zipfile.ZipFile(bozuk, "w") as dst:
            for ad in src.namelist():
                if ad != "manifest.json":
                    dst.writestr(ad, src.read(ad))
        d = kanit.paket_dogrula(bozuk)
        self.assertFalse(d["gecerli"])
        self.assertTrue(any("manifest" in s for s in d["sorunlar"]))

    def test_zip_slip_yakalanir(self):
        k = self._kanit()
        yol = self.ev / "slip.zip"
        with zipfile.ZipFile(yol, "w") as z:
            z.writestr("manifest.json", json.dumps({"surum": 1, "kanitlar": []}))
            z.writestr("../kacis.txt", b"x")
        d = kanit.paket_dogrula(yol)
        self.assertFalse(d["gecerli"])
        self.assertTrue(any("güvensiz" in s for s in d["sorunlar"]))

    def test_bozuk_zip_ve_olmayan_dosya(self):
        yol = self.ev / "bozuk.zip"
        yol.write_bytes(b"zip degil")
        d = kanit.paket_dogrula(yol)
        self.assertFalse(d["gecerli"])
        self.assertTrue(d["sorunlar"])
        with self.assertRaises(kanit.KanitHata):
            kanit.paket_dogrula(self.ev / "yok.zip")

    def test_cli_paketle(self):
        k = self._kanit()
        cikti = self.ev / "p.zip"
        kod, out, _ = calistir(["kanit", "paketle", k["id"], "--cikti", str(cikti), "--json"])
        self.assertEqual(kod, 0, out)
        veri = json.loads(out)
        self.assertEqual(veri["kanitlar"], [k["id"]])
        self.assertTrue(cikti.is_file())
        kod, out, _ = calistir(["kanit", "paketle", "K-0000000000"])
        self.assertEqual(kod, 1)
        kod, out, _ = calistir(["kanit", "paket-dogrula", str(self.ev / "yok.zip")])
        self.assertEqual(kod, 1)


if __name__ == "__main__":
    unittest.main()
