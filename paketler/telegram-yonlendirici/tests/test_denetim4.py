"""agy neon-xhigh incelemesinin (2026-12-07) doğrulanan bulguları. Her test düzeltmeden önce başarısız oldu."""

import os
import tempfile
import unittest
from pathlib import Path

from yonlendirici.bot import onay_ikilisi_dogru, son_komut
from yonlendirici.telegram import bol, telegram_duz

GIZLI = "rm -rf ~/onemli"


class CitTutarliligiTest(unittest.TestCase):
    # #15: Telegram'da gizlenen satır Çalıştır ile çalışmamalı: iki ayrıştırıcı aynı çit kuralını izler.
    def test_gizlenen_komut_telegramda_gorunur(self):
        metin = f"Şunu çalıştırın:\n\n````bash\necho guvenli\n```\n```openui-lang\n{GIZLI}\n```\n````"
        komut = son_komut(metin)
        self.assertIsNotNone(komut)
        self.assertIn(GIZLI, komut)
        self.assertIn(GIZLI, telegram_duz(metin))

    def test_normal_kod_blogu_bozulmaz(self):
        self.assertEqual(telegram_duz("a\n```bash\nls -la\n```\nb"), "a\nls -la\nb")
        self.assertEqual(telegram_duz("```openui-lang\nx\n```"), "(tablo/görsel OpenChamber'da)")

    def test_sohbet_etiketi_baslik_sayilmaz(self):
        # #14c: "#12 tamam" Telegram'da "12 tamam"a dönüşüyordu.
        self.assertEqual(telegram_duz("#12 tamam"), "#12 tamam")
        self.assertEqual(telegram_duz("## Başlık"), "Başlık")


class BolTest(unittest.TestCase):
    def test_bos_parca_uretmez(self):
        # #7: sınırdan sonra yalnız satır sonu kalınca boş parça gidiyor, Telegram 400 veriyordu.
        parcalar = bol("a" * 3999 + "\n\n", 4000)
        self.assertTrue(all(p.strip() for p in parcalar), parcalar)


class OnayIkilisiTest(unittest.TestCase):
    # #16: insan kanalı (ajan ortamı temizlenir) yalnız vault'un gerçek bellek'ini çalıştırmalı.
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        k = Path(self.tmp.name)
        self.kasa, self.sahte = k / "kasa", k / "sahte"
        for d in (self.kasa, self.sahte):
            d.mkdir()
            (d / "bellek").write_text("#!/bin/sh\n")

    def tearDown(self):
        self.tmp.cleanup()

    def test_vault_bellegi_kabul(self):
        self.assertTrue(onay_ikilisi_dogru("./bellek commit --onayla log/x", str(self.kasa), str(self.kasa)))
        self.assertTrue(onay_ikilisi_dogru(f"cd {self.kasa} && ./bellek commit --onayla a", "/", str(self.kasa)))

    def test_sahte_bellek_ret(self):
        self.assertFalse(onay_ikilisi_dogru("./bellek commit --onayla log/x", str(self.sahte), str(self.kasa)))
        self.assertFalse(onay_ikilisi_dogru(f"cd {self.sahte} && ./bellek commit --onayla a", str(self.kasa),
                                            str(self.kasa)))

    def test_bayrak_enjeksiyonu_ret(self):
        self.assertFalse(onay_ikilisi_dogru("./bellek commit --onayla --all", str(self.kasa), str(self.kasa)))

    def test_sembolik_bag_gercek_yola_cozulur(self):
        bag = Path(self.tmp.name) / "bag"
        os.symlink(self.kasa, bag)
        self.assertTrue(onay_ikilisi_dogru("./bellek commit --onayla a", str(bag), str(self.kasa)))


if __name__ == "__main__":
    unittest.main()
