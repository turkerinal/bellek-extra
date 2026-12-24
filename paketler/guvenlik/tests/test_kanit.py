"""Kanıt çekirdeği: kayıt, indeks, okuma, doğrulama ve rapor satırları."""

import hashlib
import json
import re
import stat
import unittest
from pathlib import Path
from unittest.mock import patch

from yardim import Temel

from guvenlik import ayar, kanit


class Kaydet(Temel):
    def test_bytes_ve_path_kaydi(self):
        kaynak = self.ev / "kaynak.bin"
        kaynak.write_bytes(b"orijinal icerik")
        kayit = kanit.kaydet(
            "web", "https://ornek.invalid/", "baslikta *yildiz* <script>",
            [("ekran.txt", b"hello", "text/plain"),
             ("", kaynak, "application/octet-stream")],
            bulgu_id="G-12345678", ozet="kisa ozet", arac="test-araci",
        )
        self.assertRegex(kayit["id"], r"^K-[0-9a-f]{10}$")
        self.assertRegex(kayit["zaman"], r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}$")
        self.assertEqual(kayit["surum"], 1)
        self.assertEqual(kayit["tur"], "web")
        self.assertEqual(kayit["hedef"], "https://ornek.invalid/")
        self.assertEqual(kayit["bulgu_id"], "G-12345678")
        self.assertEqual(kayit["ozet"], "kisa ozet")
        self.assertEqual(kayit["arac"], "test-araci")
        self.assertEqual(len(kayit["dosyalar"]), 2)

        ilk, ikinci = kayit["dosyalar"]
        self.assertEqual(ilk["ad"], "ekran.txt")
        self.assertEqual(ilk["dosya"], f"{kayit['id']}/ekran.txt")
        self.assertEqual(ilk["sha256"], hashlib.sha256(b"hello").hexdigest())
        self.assertEqual(ilk["boyut"], 5)
        self.assertEqual(ilk["mime"], "text/plain")

        self.assertEqual(ikinci["ad"], "dosya-2")
        self.assertEqual(ikinci["dosya"], f"{kayit['id']}/dosya-2")
        self.assertEqual(ikinci["sha256"], hashlib.sha256(b"orijinal icerik").hexdigest())
        self.assertEqual(ikinci["boyut"], len(b"orijinal icerik"))

        kok = ayar.veri_dizini() / "kanit"
        self.assertEqual(kanit.kanit_dizini(), kok)
        self.assertEqual(kanit.indeks_yolu(), kok / "kanitlar.json")
        dosya = kok / ilk["dosya"]
        self.assertEqual(dosya.read_bytes(), b"hello")
        self.assertEqual((kok / ikinci["dosya"]).read_bytes(), b"orijinal icerik")

        kanit_json = kok / kayit["id"] / "kanit.json"
        self.assertTrue(kanit_json.is_file())
        self.assertEqual(json.loads(kanit_json.read_text(encoding="utf-8")), kayit)

        indeks = json.loads(kanit.indeks_yolu().read_text(encoding="utf-8"))
        self.assertIsInstance(indeks, list)
        self.assertEqual(indeks, [kayit])

        for yol in (dosya, kok / ikinci["dosya"], kanit_json, kanit.indeks_yolu()):
            self.assertEqual(stat.S_IMODE(yol.stat().st_mode), 0o600, yol)
        for dizin in (kok, kok / kayit["id"]):
            self.assertEqual(stat.S_IMODE(dizin.stat().st_mode), 0o700, dizin)

    def test_kimlik_tekil(self):
        kimlikler = {kanit.kaydet("ag", "yerel", "deneme", [("a.txt", b"a", "text/plain")])["id"]
                     for _ in range(8)}
        self.assertEqual(len(kimlikler), 8)
        for k in kimlikler:
            self.assertRegex(k, r"^K-[0-9a-f]{10}$")

    def test_ayni_bulguya_birden_cok_kanit(self):
        bir = kanit.kaydet("sast", "proje", "bir", [("a.txt", b"1", "text/plain")], bulgu_id="G-abcdef01")
        iki = kanit.kaydet("sast", "proje", "iki", [("b.txt", b"2", "text/plain")], bulgu_id="G-abcdef01")
        self.assertNotEqual(bir["id"], iki["id"])
        self.assertEqual(len(kanit.bulgu_kanitlari("G-abcdef01")), 2)

    def test_ad_reddi(self):
        for kotu in ("../x.txt", "a/b.txt", "a\\b.txt", "a\x00b.txt", "..", "."):
            with self.subTest(ad=kotu):
                with self.assertRaises(kanit.KanitHata):
                    kanit.kaydet("web", "hedef", "aciklama", [(kotu, b"x", "text/plain")])

    def test_bos_dosya_listesi(self):
        for bos in ([], None, ()):
            with self.assertRaises(kanit.KanitHata):
                kanit.kaydet("web", "hedef", "aciklama", bos)

    def test_olmayan_path(self):
        with self.assertRaises(kanit.KanitHata):
            kanit.kaydet("web", "hedef", "aciklama",
                         [("yok.txt", self.ev / "olmayan.txt", "text/plain")])

    def test_hedef_uzunlugu_temizlenir(self):
        kayit = kanit.kaydet("web", "hedef" * 100, "a\x1b[31mkirmizi\x1b[0m", [("a.txt", b"x", "text/plain")])
        self.assertEqual(len(kayit["hedef"]), 250)
        self.assertNotIn("\x1b", kayit["aciklama"])

    def test_boyut_siniri(self):
        with patch.object(kanit, "AZAMI_BOYUT", 4):
            with self.assertRaises(kanit.KanitHata):
                kanit.kaydet("web", "hedef", "aciklama", [("a.txt", b"12345", "text/plain")])
            kaynak = self.ev / "buyuk.bin"
            kaynak.write_bytes(b"12345")
            with self.assertRaises(kanit.KanitHata):
                kanit.kaydet("web", "hedef", "aciklama", [("b.bin", kaynak, "application/octet-stream")])
            kayit = kanit.kaydet("web", "hedef", "aciklama", [("c.txt", b"1234", "text/plain")])
            self.assertEqual(kayit["dosyalar"][0]["boyut"], 4)


class Okuma(Temel):
    def test_oku_tam_ve_onek(self):
        kayit = kanit.kaydet("kod", "proje", "aciklama", [("a.txt", b"x", "text/plain")])
        self.assertEqual(kanit.oku(kayit["id"]), kayit)
        self.assertEqual(kanit.oku(kayit["id"][:6]), kayit)
        self.assertIsNone(kanit.oku("K-yokkkkkkkk"))
        self.assertIsNone(kanit.oku(""))
        self.assertIsNone(kanit.oku("K-zzzz"))

    def test_liste_yoksa_ve_bozuksa_hata(self):
        with self.assertRaises(kanit.KanitHata):
            kanit.liste()
        ayar.metin_yaz(kanit.indeks_yolu(), "{bozuk")
        with self.assertRaises(kanit.KanitHata):
            kanit.liste()

    def test_liste_filtreleri_ve_sira(self):
        bir = kanit.kaydet("kod", "p1", "ilk", [("a.txt", b"1", "text/plain")], bulgu_id="G-11111111")
        iki = kanit.kaydet("web", "p2", "ikinci", [("b.txt", b"2", "text/plain")], bulgu_id="G-22222222")
        uc = kanit.kaydet("kod", "p3", "ucuncu", [("c.txt", b"3", "text/plain")], bulgu_id="G-11111111")
        tum = kanit.liste()
        self.assertEqual([k["id"] for k in tum], [uc["id"], iki["id"], bir["id"]])
        self.assertEqual([k["id"] for k in kanit.liste(tur="kod")], [uc["id"], bir["id"]])
        self.assertEqual([k["id"] for k in kanit.liste(bulgu_id="G-22222222")], [iki["id"]])
        self.assertEqual([k["id"] for k in kanit.liste(tur="kod", bulgu_id="G-11111111")],
                         [uc["id"], bir["id"]])
        self.assertEqual(kanit.liste(tur="yok"), [])
        self.assertEqual([k["id"] for k in kanit.bulgu_kanitlari("G-11111111")], [uc["id"], bir["id"]])

    def test_dogrula_gecerli_ve_bozuk(self):
        kayit = kanit.kaydet("web", "hedef", "aciklama", [("a.txt", b"icerik", "text/plain")])
        self.assertEqual(kanit.dogrula(kayit), [])
        dosya = kanit.kanit_dizini() / kayit["dosyalar"][0]["dosya"]
        dosya.write_bytes(b"degisti")
        sorunlar = kanit.dogrula(kayit)
        self.assertTrue(any("sha256" in s for s in sorunlar))
        self.assertTrue(any("boyut" in s for s in sorunlar))
        dosya.unlink()
        sorunlar = kanit.dogrula(kayit)
        self.assertTrue(any("yok" in s for s in sorunlar))

    def test_rapor_bolumu_bos(self):
        beklenen = ["## Kanıtlar", "", "- Bu koşuda kanıt toplanmadı.", ""]
        self.assertEqual(kanit.rapor_bolumu([]), beklenen)
        self.assertEqual(kanit.rapor_bolumu(), beklenen)

    def test_rapor_bolumu_dolu_ve_markdown_kacisi(self):
        kayit = kanit.kaydet(
            "web", "https://ornek.invalid/<b>[x]", "aciklama *yildiz* _alt_ <script>alert(1)</script>",
            [("ekran.txt", b"merhaba", "text/plain")],
            ozet="ozet `kod` <img src=x>",
        )
        satirlar = kanit.rapor_bolumu()
        birlesik = "\n".join(satirlar)
        self.assertEqual(satirlar[0], "## Kanıtlar")
        self.assertEqual(satirlar[1], "")
        self.assertEqual(satirlar[-1], "")
        self.assertTrue(any(s.startswith(f"- **{kayit['id']}** · web · ") for s in satirlar))
        self.assertNotIn("<script>", birlesik)
        self.assertIn("&lt;script&gt;", birlesik)
        self.assertIn("\\*yildiz\\*", birlesik)
        self.assertIn("kanıt dosyası:", birlesik)
        self.assertIn(f"kanit/{kayit['id']}/ekran.txt", birlesik)
        self.assertIn(kayit["dosyalar"][0]["sha256"][:12] + "…", birlesik)
        self.assertIn("7 bayt", birlesik)
        self.assertIn("text/plain", birlesik)
        self.assertTrue(any(s.strip().startswith("- özet:") for s in satirlar))
        kucuk = birlesik.lower()
        for yasak in ("oneri", "öneri", "düzeltme"):
            self.assertNotIn(yasak, kucuk)
        self.assertEqual(satirlar, kanit.rapor_bolumu([kayit]))

    def test_satirlar(self):
        self.assertEqual(kanit.satirlar(), ["kanıt yok (guvenlik kanit liste)"])
        bir = kanit.kaydet("kod", "p1", "ilk aciklama", [("a.txt", b"1", "text/plain")])
        iki = kanit.kaydet("web", "p2", "ikinci aciklama", [("b.txt", b"2", "text/plain")])
        tum = kanit.satirlar()
        self.assertEqual(len(tum), 2)
        self.assertIn(f"{iki['id']}  web  p2  —  ikinci aciklama", tum[0])
        self.assertIn(f"{bir['id']}  kod  p1  —  ilk aciklama", tum[1])
        self.assertEqual(len(kanit.satirlar(en_cok=1)), 1)

    def test_ozet_metni(self):
        kayit = kanit.kaydet("web", "https://ornek.invalid/", "baslik", [("a.txt", b"x", "text/plain")])
        self.assertEqual(kanit.ozet_metni(kayit),
                         f"{kayit['id']} web: https://ornek.invalid/ — baslik")


if __name__ == "__main__":
    unittest.main()
