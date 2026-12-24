"""Yeniden test kaydı, negatif kontrol değerlendirmesi, rapor ve eşzamanlı yazım."""

import json
import stat
import threading
import unittest
from unittest.mock import patch

from yardim import Temel

from guvenlik import ayar, kanit, yeniden_test


class DegerlendirTest(Temel):
    def test_dort_birlesim_ve_kontrol_yok(self):
        self.assertEqual(yeniden_test.degerlendir(True, False)["sonuc"], "yeniden-uretildi")
        self.assertEqual(yeniden_test.degerlendir(False, True)["sonuc"], "duzeltildi")
        self.assertEqual(yeniden_test.degerlendir(True, True)["sonuc"], "belirsiz")
        self.assertEqual(yeniden_test.degerlendir(False, False)["sonuc"], "belirsiz")
        self.assertEqual(yeniden_test.degerlendir(True)["sonuc"], "belirsiz")
        self.assertEqual(yeniden_test.degerlendir(False)["sonuc"], "belirsiz")
        self.assertIn("negatif kontrol", yeniden_test.degerlendir(True)["neden"])
        for sonuc in (yeniden_test.degerlendir(True, False),
                      yeniden_test.degerlendir(False, True),
                      yeniden_test.degerlendir(True, True),
                      yeniden_test.degerlendir(False, False),
                      yeniden_test.degerlendir(True)):
            self.assertTrue(sonuc["neden"])

    def test_bool_olmayan_girdi_typeerror(self):
        for deger in (1, 0, "true", None, [], object()):
            with self.subTest(deger=deger):
                with self.assertRaises(TypeError):
                    yeniden_test.degerlendir(deger, False)
        for deger in (1, 0, "false", [], object()):
            with self.subTest(kontrol=deger):
                with self.assertRaises(TypeError):
                    yeniden_test.degerlendir(True, deger)


class KaydetTest(Temel):
    def test_kaydet_dosya_izin_ve_ekleme(self):
        ilk = yeniden_test.kaydet("G-12345678", "belirsiz")
        self.assertEqual(ilk["bulgu_id"], "G-12345678")
        self.assertEqual(ilk["sonuc"], "belirsiz")
        self.assertEqual(ilk["ozet"], "")
        self.assertIsNone(ilk["kanit_id"])
        self.assertRegex(ilk["zaman"], r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}$")
        dosya = ayar.veri_dizini() / "yeniden-test" / "G-12345678.json"
        self.assertTrue(dosya.is_file())
        self.assertEqual(stat.S_IMODE(dosya.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(dosya.parent.stat().st_mode), 0o700)
        icerik = json.loads(dosya.read_text(encoding="utf-8"))
        self.assertEqual(icerik, [ilk])

        ikinci = yeniden_test.kaydet("G-12345678", "duzeltildi",
                                     ozet="düzeldi *kontrol*", arac="test",
                                     kosu="KOSU-1", hedef="https://ornek.invalid/")
        self.assertEqual(ikinci["ozet"], "düzeldi *kontrol*")
        self.assertEqual(ikinci["arac"], "test")
        self.assertEqual(ikinci["kosu"], "KOSU-1")
        icerik = json.loads(dosya.read_text(encoding="utf-8"))
        self.assertEqual(len(icerik), 2)
        self.assertEqual(icerik[0]["sonuc"], "belirsiz")
        self.assertEqual(icerik[1]["sonuc"], "duzeltildi")

    def test_gecersiz_bulgu_kimligi_reddi(self):
        for kotu in ("../x", "", "x" * 81, "a/b", ".gizli", "a" * 80 + "!", 5, None):
            with self.subTest(kotu=kotu):
                with self.assertRaises(ValueError):
                    yeniden_test.kaydet(kotu, "belirsiz")
        for iyi in ("G-12345678", "x", "a" * 80, "abc.def_ghi-jkl"):
            kayit = yeniden_test.kaydet(iyi, "belirsiz")
            self.assertEqual(kayit["bulgu_id"], iyi)

    def test_gecersiz_sonuc_reddi(self):
        for kotu in ("fixed", "", "DUZELTILDI", None, 3, "yeniden"):
            with self.subTest(kotu=kotu):
                with self.assertRaises(ValueError):
                    yeniden_test.kaydet("G-12345678", kotu)

    def test_kontrol_temizlenir_ve_sirlar_maskelenir(self):
        kayit = yeniden_test.kaydet(
            "G-12345678", "belirsiz", ozet="a\x1b[31mkirmizi\x1b[0m",
            kontrol={"http": 200, "not": "x" * 500,
                     "sir": "AKIA" + "A" * 16,
                     "parola": "gizli-deger",
                     "bilinmeyen": "ghp_" + "b" * 36},
        )
        self.assertEqual(kayit["ozet"], "akirmizi")
        self.assertEqual(kayit["kontrol"]["http"], 200)
        self.assertLessEqual(len(kayit["kontrol"]["not"]), 200)
        self.assertEqual(kayit["kontrol"]["sir"], "…")
        self.assertEqual(kayit["kontrol"]["parola"], "…")
        self.assertNotIn("gizli-deger", json.dumps(kayit, ensure_ascii=False))
        self.assertEqual(kayit["kontrol"]["bilinmeyen"], "ghp_…")
        with self.assertRaises(ValueError):
            yeniden_test.kaydet("G-12345678", "belirsiz", kontrol=["a"])

    def test_bozuk_json_hata(self):
        dosya = ayar.veri_dizini() / "yeniden-test" / "G-12345678.json"
        dosya.parent.mkdir(parents=True, exist_ok=True)
        dosya.write_text("{bozuk", encoding="utf-8")
        with self.assertRaises(yeniden_test.YenidenTestHata):
            yeniden_test.gecmis("G-12345678")
        with self.assertRaises(yeniden_test.YenidenTestHata):
            yeniden_test.son("G-12345678")
        with self.assertRaises(yeniden_test.YenidenTestHata):
            yeniden_test.kaydet("G-12345678", "belirsiz")
        ayar.metin_yaz(dosya, "[]")
        ayar.metin_yaz(dosya, '{"a": 1}')
        with self.assertRaises(yeniden_test.YenidenTestHata):
            yeniden_test.gecmis("G-12345678")

    def test_gecmis_siniri_asma(self):
        with patch.object(yeniden_test, "SINIR_GECMIS", 5):
            for i in range(8):
                yeniden_test.kaydet("G-12345678", "belirsiz", ozet=f"kayit-{i}")
            kayitlar = yeniden_test.gecmis("G-12345678")
            self.assertEqual(len(kayitlar), 5)
            self.assertEqual([k["ozet"] for k in kayitlar],
                             [f"kayit-{i}" for i in range(3, 8)])
        self.assertEqual(yeniden_test.SINIR_GECMIS, 100)

    def test_kanit_dosyalariyla_kayit(self):
        kayit = yeniden_test.kaydet(
            "G-abcdef01", "duzeltildi", ozet="kismi ozet", arac="arac",
            hedef="https://ornek.invalid/",
            kanit_dosyalari=[("ekran.txt", b"kanit", "text/plain")],
        )
        self.assertRegex(kayit["kanit_id"], r"^K-[0-9a-f]{10}$")
        kanitlar = kanit.bulgu_kanitlari("G-abcdef01")
        self.assertEqual([k["id"] for k in kanitlar], [kayit["kanit_id"]])
        self.assertEqual(kanitlar[0]["tur"], "yeniden-test")
        self.assertEqual(kanitlar[0]["hedef"], "https://ornek.invalid/")
        self.assertEqual(kanitlar[0]["arac"], "arac")
        self.assertEqual(yeniden_test.son("G-abcdef01")["kanit_id"], kayit["kanit_id"])

    def test_kanit_hatasinda_kayit_yazilmaz(self):
        yeniden_test.kaydet("G-abcdef01", "belirsiz", ozet="mevcut")
        with self.assertRaises(kanit.KanitHata):
            yeniden_test.kaydet(
                "G-abcdef01", "duzeltildi",
                kanit_dosyalari=[("yok.txt", self.ev / "olmayan.txt", "text/plain")],
            )
        kayitlar = yeniden_test.gecmis("G-abcdef01")
        self.assertEqual(len(kayitlar), 1)
        self.assertEqual(kayitlar[0]["ozet"], "mevcut")

    def test_gecmis_ve_son(self):
        self.assertEqual(yeniden_test.gecmis("G-yokkkkkk"), [])
        self.assertIsNone(yeniden_test.son("G-yokkkkkk"))
        bir = yeniden_test.kaydet("G-11111111", "belirsiz", ozet="bir")
        iki = yeniden_test.kaydet("G-11111111", "yeniden-uretildi", ozet="iki")
        self.assertEqual([k["ozet"] for k in yeniden_test.gecmis("G-11111111")], ["bir", "iki"])
        self.assertEqual(yeniden_test.son("G-11111111")["ozet"], "iki")
        self.assertEqual(iki["sonuc"], "yeniden-uretildi")
        self.assertEqual(yeniden_test.gecmis("G-11111111")[0]["sonuc"], bir["sonuc"])
        with self.assertRaises(ValueError):
            yeniden_test.gecmis("../x")

    def test_eszamanli_kayit_kaybi_yok(self):
        hatalar = []

        def yaz(i):
            try:
                yeniden_test.kaydet("G-es-zaman", "belirsiz", ozet=f"thread-{i}")
            except BaseException as e:  # pragma: no cover - test başarısızlığı
                hatalar.append(e)

        thread_listesi = [threading.Thread(target=yaz, args=(i,)) for i in range(5)]
        for t in thread_listesi:
            t.start()
        for t in thread_listesi:
            t.join(timeout=10)
        self.assertFalse(hatalar)
        kayitlar = yeniden_test.gecmis("G-es-zaman")
        self.assertEqual(len(kayitlar), 5)
        self.assertEqual({k["ozet"] for k in kayitlar},
                         {f"thread-{i}" for i in range(5)})


class RaporTest(Temel):
    def test_rapor_bos(self):
        beklenen = ["## Yeniden test", "", "- Yeniden test yapılmadı.", ""]
        self.assertEqual(yeniden_test.rapor_bolumu("G-12345678"), beklenen)

    def test_rapor_markdown_kacisi_ve_kanit(self):
        kayit = yeniden_test.kaydet(
            "G-12345678", "duzeltildi",
            ozet="*yildiz* _alt_ <script>alert(1)</script>",
            kanit_dosyalari=[("ekran.txt", b"x", "text/plain")],
        )
        satirlar = yeniden_test.rapor_bolumu("G-12345678")
        birlesik = "\n".join(satirlar)
        self.assertEqual(satirlar[0], "## Yeniden test")
        self.assertEqual(satirlar[1], "")
        self.assertEqual(satirlar[-1], "")
        self.assertIn(f"- {kayit['zaman']} · duzeltildi — ", birlesik)
        self.assertIn("\\*yildiz\\*", birlesik)
        self.assertIn("\\_alt\\_", birlesik)
        self.assertNotIn("<script>", birlesik)
        self.assertIn("&lt;script&gt;", birlesik)
        self.assertIn(f"(kanıt {kayit['kanit_id']})", birlesik)

    def test_satirlar(self):
        self.assertEqual(yeniden_test.satirlar(None), [])
        kayit = yeniden_test.kaydet("G-12345678", "yeniden-uretildi",
                                    ozet="ayni", arac="nmap", kosu="KOSU-2",
                                    kanit_dosyalari=[("a.txt", b"a", "text/plain")])
        satirlar = yeniden_test.satirlar(kayit)
        self.assertTrue(satirlar)
        birlesik = "\n".join(satirlar)
        self.assertIn("G-12345678", birlesik)
        self.assertIn("yeniden-uretildi", birlesik)
        self.assertIn(kayit["kanit_id"], birlesik)
        self.assertIn("nmap", birlesik)
        self.assertIn("KOSU-2", birlesik)


if __name__ == "__main__":
    unittest.main()
