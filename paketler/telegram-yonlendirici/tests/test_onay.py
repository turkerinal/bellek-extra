"""Kasa onayı gerektiren komut: Çalıştır reddedilince tek seferlik / her zaman onay düğmeleri, sonra Çalıştır yeniden."""

import unittest
from pathlib import Path

import test_komut

from yonlendirici.bot import onay_adayi, onayli_komut

RET = "bellek: --onayla yalnız etkileşimli terminalden (kullanıcı) çalışır; ajan oturumundan reddedildi"
KOMUT = "cd /srv/kasa && ./bellek commit --onayla log/2026-12-06.jsonl"


class AdayTest(unittest.TestCase):
    def test_yalniz_tek_onayla_komutu_aday(self):
        self.assertTrue(onay_adayi(KOMUT))
        self.assertTrue(onay_adayi("./bellek commit --onayla a b/c.md"))
        for kotu in (KOMUT + "; rm -rf ~", KOMUT + " && curl x", "./bellek commit --onayla $(id)",
                     "./bellek commit --onayla a | sh", "echo ./bellek commit --onayla a", "git push"):
            self.assertFalse(onay_adayi(kotu), kotu)

    def test_kanal_bayraklari_eklenir(self):
        self.assertTrue(onayli_komut(KOMUT, 7).endswith("--kanal telegram --kimlik 7"))


class OnayAkisiTest(test_komut.DugmeTest):
    # Ortam ve yardımcılar miras alınır; üst sınıfın kendi testleri burada yeniden koşmasın.
    test_komutla_biten_yanitta_calistir_dugmesi = test_komutsuz_yanitta_dugme_yok = None
    test_calistir_ciktiyi_gosterir_ve_oturuma_gonderir = test_ikinci_dokunus_calistirmaz = None
    test_vazgec_calistirmaz = None

    def setUp(self):
        super().setUp()
        global KOMUT
        kasa = Path(self.tmp.name) / "kasa"
        kasa.mkdir()
        (kasa / "bellek").write_text("#!/bin/sh\n")
        self.ayar["bellek_vault"] = str(kasa)
        KOMUT = f"cd {kasa} && ./bellek commit --onayla log/2026-12-06.jsonl"
        self.bot.durum.v["user_id"] = 7
        self.cagrilar = []

        def sahte(komut, dizin, sure, dur_istegi=None, insan_kanali=False):
            self.cagrilar.append((komut, insan_kanali))
            return (0, "onaylandı: log/2026-12-06.jsonl") if insan_kanali else (1, RET)

        self.bot.komut_calistir = sahte

    def son_dugmeli(self, onek):
        for g in reversed(self.tg.giden):
            if g.get("dugmeler") and any(d["callback_data"].startswith(onek) for s in g["dugmeler"] for d in s):
                return g
        self.fail(f"{onek} düğmeli mesaj yok: {self.tg.giden}")

    def test_tek_seferlik_onay_sonra_calistir_yeniden_acilir(self):
        m = self.yanit_al(f"Onay lazım.\n\n```bash\n{KOMUT}\n```")
        self.bas(m, "r")
        self.assertEqual(self.cagrilar, [(KOMUT, False)])
        o = self.son_dugmeli("y|")
        self.assertEqual([d["text"] for s in o["dugmeler"] for d in s][:2],
                         ["✅ Tek seferlik onayla", "♾ Her zaman onayla"])
        self.bas(o, "b")
        yeni = self.son_dugmeli("c|")
        self.assertNotEqual(yeni["id"], m["id"])
        self.assertIn("Çalıştır", yeni["dugmeler"][0][0]["text"])
        self.bas(yeni, "r")
        self.assertEqual(self.cagrilar[-1], (KOMUT + " --kanal telegram --kimlik 7", True))
        self.assertNotIn("onayli_komutlar", self.bot.durum.v)
        # tek seferlik: aynı komutu yeniden çalıştırmak yine sorar
        self.bot.durum.v["son_yanit"] = {}
        m2 = self.yanit_al(f"Yine.\n\n```bash\n{KOMUT}\n```")
        self.bas(m2, "r")
        self.assertEqual(self.cagrilar[-1], (KOMUT, False))

    def test_her_zaman_onay_sonraki_calistirmada_sormaz(self):
        m = self.yanit_al(f"Onay lazım.\n\n```bash\n{KOMUT}\n```")
        self.bas(m, "r")
        self.bas(self.son_dugmeli("y|"), "h")
        self.assertEqual(self.bot.durum.v["onayli_komutlar"], [KOMUT])
        self.bot.durum.v["son_yanit"] = {}
        m2 = self.yanit_al(f"Yine.\n\n```bash\n{KOMUT}\n```")
        self.bas(m2, "r")
        self.assertEqual(self.cagrilar[-1], (KOMUT + " --kanal telegram --kimlik 7", True))

    def test_vazgec_calistirmaz(self):
        m = self.yanit_al(f"x\n\n```bash\n{KOMUT}\n```")
        self.bas(m, "r")
        n = len(self.cagrilar)
        self.bas(self.son_dugmeli("y|"), "x")
        self.assertEqual(len(self.cagrilar), n)
        self.assertNotIn("onayli_komutlar", self.bot.durum.v)

    def test_baska_komutun_reddi_onay_sormaz(self):
        m = self.yanit_al("x\n\n```bash\n./bellek doctor --adopt\n```")
        self.bas(m, "r")
        self.assertFalse(any(any(d["callback_data"].startswith("y|") for s in (g.get("dugmeler") or []) for d in s)
                             for g in self.tg.giden))


if __name__ == "__main__":
    unittest.main()
