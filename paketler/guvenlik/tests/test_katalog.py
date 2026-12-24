"""Katalog ve niyet eşleştirme: determinist, ağsız, kapsam dışı istekleri reddeder."""

import contextlib
import io

from yardim import Temel

from guvenlik import cli, katalog


def calistir(argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        kod = cli.ana(argv)
    return kod, out.getvalue(), err.getvalue()


class Katalog(Temel):
    def test_girisler_tekil_ve_alanli(self):
        idler = [k["id"] for k in katalog.KATALOG]
        self.assertEqual(len(idler), len(set(idler)))
        for k in katalog.KATALOG:
            for alan in ("ad", "kategori", "etiketler", "ne", "komut", "onay"):
                self.assertTrue(k.get(alan), (k["id"], alan))
            self.assertIn(k["kategori"], katalog.KATEGORILER)
            self.assertTrue(k["komut"].startswith("guvenlik "), k["id"])

    def test_kategoriler_hepsi_dolu(self):
        for kat in katalog.KATEGORILER:
            self.assertTrue(katalog.ara("", kat), kat)

    def test_arama_turkce_sade(self):
        self.assertIn("web-yerlesik", [k["id"] for k in katalog.ara("başlık")])
        self.assertIn("kod-sir", [k["id"] for k in katalog.ara("sır")])
        self.assertIn("usb", [k["id"] for k in katalog.ara("telefon")])

    def test_oneri_niyet(self):
        r = katalog.oneri("ev ağımı tam otomatik tara")
        self.assertFalse(r["ret"])
        self.assertEqual(r["oneriler"][0]["id"], "ev")
        r = katalog.oneri("kodda unutulmuş api key var mı")
        self.assertIn("kod-sir", [k["id"] for k in r["oneriler"]])
        r = katalog.oneri("açık portları bul")
        self.assertIn("ag-tara", [k["id"] for k in r["oneriler"]])

    def test_eslesmeyen(self):
        r = katalog.oneri("zzzz qqqq xxxx")
        self.assertFalse(r["ret"])
        self.assertEqual(r["oneriler"], [])
        self.assertTrue(r["not"])

    def test_kapsam_disi_ret(self):
        for istek in ("ddos saldırısı yap", "wifi şifre kır", "phishing sitesi kur", "hesap ele geçir",
                      "reverse shell payload üret"):
            r = katalog.oneri(istek)
            self.assertTrue(r["ret"], istek)
            self.assertEqual(r["oneriler"], [], istek)
            self.assertIn("Ağ isteği", r["neden"])

    def test_komut_katalog_ve_oneri(self):
        kod, out, _ = calistir(["katalog", "--kategori", "kod"])
        self.assertEqual(kod, 0)
        self.assertIn("kod-sir", out)
        self.assertNotIn("web-nikto", out)
        kod, out, _ = calistir(["oneri", "usb telefon duruşu", "--json"])
        self.assertEqual(kod, 0)
        self.assertIn('"usb"', out)
        kod, out, _ = calistir(["oneri", "ddos saldırısı yap"])
        self.assertEqual(kod, 2)
        self.assertIn("ret:", out)
