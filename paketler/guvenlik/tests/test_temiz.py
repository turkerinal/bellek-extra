"""Dış metin temizliği: terminal kaçışları, görünmez karakterler, Markdown etkisizleştirme, bulgu.yeni bağlantısı."""

import hashlib
import time
import unittest

from yardim import Temel

from guvenlik import bulgu, temiz


class Metin(Temel):
    def test_kacis_dizileri(self):
        for ham, beklenen in (
                ("\x1b[31mkırmızı\x1b[0m", "kırmızı"),
                ("a\x1b[2J\x1b[1;1Hb", "ab"),
                ("\x1b]0;yeni pencere adı\x07modem", "modem"),
                ("\x1b]8;;http://kotu/\x1b\\tıkla\x1b]8;;\x1b\\", "tıkla"),
                ("\x1b]52;c;cGFyb2xh\x07x", "x"),
                ("\x1bP1$r0m\x1b\\x", "x"),
                ("\x9b31mx\x9d0;ad\x9cy", "xy"),
                ("\x1b(Bx\x1bcy", "xy")):
            with self.subTest(ham=ascii(ham)):
                self.assertEqual(temiz.metin(ham), beklenen)

    def test_kapanmamis_dizi_metni_gizleyemez(self):
        self.assertIn("gerçek bulgu", temiz.metin("\x1b]0;gerçek bulgu"))
        self.assertEqual(temiz.metin("son\x1b"), "son")
        self.assertEqual(temiz.metin("\x1b\x1b[31m[31mx"), "[31mx")

    def test_hicbir_kontrol_karakteri_kalmaz(self):
        cikti = temiz.metin("".join(map(chr, [*range(0x20), *range(0x7f, 0xa0)])) + "son")
        self.assertTrue(cikti.isprintable(), ascii(cikti))
        self.assertTrue(cikti.endswith("son"))

    def test_bidi_sifir_genislik_ve_etiket(self):
        for kod in (0x61c, 0x200b, 0x200d, 0x200e, 0x200f, 0x202e, 0x2060, 0x2066, 0x2069, 0xfeff, 0xad, 0xe0041):
            with self.subTest(kod=hex(kod)):
                self.assertEqual(temiz.metin(f"a{chr(kod)}b"), "ab")

    def test_satir_sonlari_tek_bosluk(self):
        self.assertEqual(temiz.metin("a\r\n\r\nb\u2028c\td\x85e"), "a b c d e")

    def test_olagan_unicode_bozulmaz(self):
        for m in ("ğüşıöçİĞÜŞÖÇ", "日本語 العربية עברית", "📡 ❤️ 👍🏽 🇹🇷", "e\u0301", "a  b", "x < y & z | `q`"):
            with self.subTest(m=m):
                self.assertEqual(temiz.metin(m), m)

    def test_deger_turleri(self):
        self.assertEqual([temiz.metin(x) for x in (None, 0, "", ["a"])], ["", "0", "", "['a']"])

    def test_eslenmemis_vekil_yazilabilir(self):
        temiz.metin("a\ud800b").encode("utf-8")

    def test_uzunluk_siniri(self):
        self.assertEqual(temiz.metin("x" * 10, 10), "x" * 10)
        self.assertEqual(temiz.metin("x" * 11, 10), "x" * 9 + "…")
        self.assertEqual(len(temiz.metin("x" * 5000)), 2000)

    def test_kotu_girdi_dogrusal_surede(self):
        bas = time.monotonic()
        for parca in ("\x1b]", "\x9d", "\x1b[", "\x9b1", "\x1b ", "\x1b]a\x9d", "`", "&#"):
            temiz.md(parca * 100_000)
            temiz.md_kod(parca * 100_000)
        self.assertLess(time.monotonic() - bas, 10)


class Markdown(Temel):
    def test_etkisizlestirme(self):
        for ham, beklenen in (
                ("# Başlık", r"\# Başlık"),
                ("- madde", r"\- madde"),
                ("1. madde", r"1\. madde"),
                ("[tıkla](javascript:x)", r"\[tıkla\](javascript:x)"),
                ("![r](x)", r"!\[r\](x)"),
                ("a|b", r"a\|b"),
                (r"a\|b", r"a\\\|b"),
                ("`kod`", r"\`kod\`"),
                ("<script>", "&lt;script&gt;"),
                ("&lt;b&gt;", "&amp;lt;b&amp;gt;"),
                ("**k** _i_ ~~s~~", r"\*\*k\*\* \_i\_ \~\~s\~\~"),
                ("http://kotu/ www.kotu.com", r"http:\//kotu/ www\.kotu.com"),
                ("a\n# b", "a # b")):
            with self.subTest(ham=ham):
                self.assertEqual(temiz.md(ham), beklenen)

    def test_olagan_metin_degismez(self):
        for m in ("Şifre: güçlü değil (80/tcp)", "nginx 1.24.0", "A & B", "C# 7", ""):
            self.assertEqual(temiz.md(m), m)

    def test_kesme_kacisi_bolmez(self):
        self.assertEqual(temiz.md("|" * 10, 3), r"\|\|…")

    def test_kod_araligi_kapatilamaz(self):
        self.assertEqual(temiz.md_kod("a.py:3"), "`a.py:3`")
        self.assertEqual(temiz.md_kod("a`b"), "``a`b``")
        self.assertEqual(temiz.md_kod("`a``"), "``` `a`` ```")
        self.assertEqual(temiz.md_kod("x\n\n# y"), "`x # y`")
        self.assertEqual(temiz.md_kod(None), "")


class BulguYeni(Temel):
    def test_alanlar_temiz(self):
        kirli = "a\x1b[31mb\u202ec\nd"
        b = bulgu.yeni("x", "ag", "orta", kirli, kirli, "h", aciklama=kirli, kanit=kirli, oneri=kirli)
        for alan in ("baslik", "konum", "aciklama", "kanit", "oneri"):
            self.assertEqual(b[alan], "abc d", alan)

    def test_parmak_izi_eski_formulle_ayni(self):
        for konum in ("a  b.py:3", "http://127.0.0.1/ş", "a\x1b[31m"):
            b = bulgu.yeni("arac", "web", "orta", "başlık", konum, "hedef", kural="k")
            self.assertEqual(b["parmak_izi"], hashlib.sha256(f"arac|k|{konum}|hedef".encode()).hexdigest())
        b = bulgu.yeni("arac", "web", "orta", "başlık", "k", "hedef")
        self.assertEqual(b["parmak_izi"], hashlib.sha256("arac|başlık|k|hedef".encode()).hexdigest())

    def test_konumdaki_cift_bosluk_korunur(self):
        self.assertEqual(bulgu.yeni("x", "sast", "orta", "b", "a  b.py:3", "h")["konum"], "a  b.py:3")

    def test_temizlik_maskelemeyi_atlatmaz(self):
        sir = "ghp_" + "a1" * 18
        for kanit in (f"x\x00{sir}", f"{sir[:9]}\u200b{sir[9:]}", f"x\x1b[31m{sir}\x1b[0m"):
            with self.subTest(kanit=ascii(kanit)):
                b = bulgu.yeni("x", "sir", "orta", "b", "k", "h", kanit=kanit, aciklama=kanit)
                self.assertNotIn("a1a1", b["kanit"] + b["aciklama"])


if __name__ == "__main__":
    unittest.main()
