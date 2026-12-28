"""Devam yanıtı takibi ve /calisan'da agy süreçleri (2026-12-07).

Hata: bot, mesajdan sonraki ilk `idle`da yanıtı iletip izlemeyi bırakıyordu. Ajan "arka planda sürüyor" deyip
durduktan sonra arka plan işi bitince (synthetic <background-result> mesajı) yeni bir tur açıp sonucu yazıyordu;
bu ikinci yanıt Telegram'a hiç ulaşmıyordu.
"""

import unittest

from test_denetim import Ortam

from yonlendirici import bot as B
from yonlendirici.karar import Karar


class DevamTakipTest(Ortam):
    def _ilk_tur(self):
        self.bot.teslim("ses_cat", "sınavı koş", 5, Karar("ses_cat", 1.0, "kilit"))
        self.oc.msj["ses_cat"][:0] = [
            {"id": "idle1", "type": "idle", "outcome": "succeeded"},
            {"id": "a1", "type": "assistant", "content": [{"type": "text", "text": "Sınav arka planda sürüyor."}]},
        ]
        for t in list(self.bot.izleyiciler):
            t.join(5)
        self.assertEqual(len(self.yanitlar()), 1, self.tg.giden)

    def _arka_plan_turu(self, metin="Sınav bitti: 22/22."):
        self.oc.msj["ses_cat"][:0] = [
            {"id": "idle2", "type": "idle", "outcome": "succeeded"},
            {"id": "a2", "type": "assistant", "content": [{"type": "text", "text": metin}]},
            {"id": "syn1", "type": "synthetic", "text": "<background-result kind=\"shell\">"},
        ]

    def test_arka_plan_sonrasi_devam_yaniti_iletilir(self):
        self._ilk_tur()
        self._arka_plan_turu()
        self.assertTrue(self.bot._takip_yokla())
        yan = self.yanitlar()
        self.assertEqual(len(yan), 2, self.tg.giden)
        self.assertIn("22/22", yan[1])
        self.assertEqual(self.tg.giden[-1]["yanitla"], 5)  # aynı Telegram mesajına yanıt olarak

    def test_devam_yaniti_bir_kez_iletilir(self):
        self._ilk_tur()
        self._arka_plan_turu()
        self.bot._takip_yokla()
        self.bot._takip_yokla()
        self.assertEqual(len(self.yanitlar()), 2)

    def test_openchamberdan_yazilan_tur_iletilmez(self):
        self._ilk_tur()
        self.oc.msj["ses_cat"][:0] = [
            {"id": "idle2", "type": "idle", "outcome": "succeeded"},
            {"id": "a2", "type": "assistant", "content": [{"type": "text", "text": "masaüstü yanıtı"}]},
            {"id": "u2", "type": "user", "text": "OpenChamber'dan yazdım"},
        ]
        self.assertFalse(self.bot._takip_yokla())
        self.assertEqual(len(self.yanitlar()), 1)

    def test_takip_suresi_dolunca_iletilmez(self):
        self._ilk_tur()
        with self.durum.kilit:
            self.durum.v["takip"]["ses_cat"]["bitis"] = 0
        self._arka_plan_turu()
        self.assertFalse(self.bot._takip_yokla())
        self.assertEqual(len(self.yanitlar()), 1)
        self.assertNotIn("ses_cat", self.durum.v.get("takip") or {})

    def test_takip_yeniden_baslatmada_korunur(self):
        self._ilk_tur()
        self._arka_plan_turu()
        yeni = self.yeni_bot(type(self.durum)(self.yol))
        self.assertTrue(yeni._takip_yokla())
        self.assertEqual(len(self.yanitlar()), 2)


class AgyCalisanTest(Ortam):
    PS = ("  101   75 /bin/bash /opt/u/agy-alt/agy-alt -m gemini-4-neon-xhigh -d /opt/u/proje -t 3000 görev metni\n"
          "  102   74 /usr/bin/agy --sandbox -p görev metni\n"
          "  200  999 /usr/bin/python3 başka\n")

    def test_agy_isleri(self):
        satirlar = [str(i) for i in B.agy_isleri(self.PS)[0]]
        self.assertEqual(len(satirlar), 1, satirlar)
        self.assertIn("gemini-4-neon-xhigh", satirlar[0])
        self.assertIn("proje", satirlar[0])
        self.assertIn("1 dk", satirlar[0])
        self.assertNotIn("görev metni", satirlar[0])  # görev metni (gizli olabilir) gösterilmez

    def test_dogrudan_agy_sureci(self):
        satirlar = [str(i) for i in B.agy_isleri("  300  130 /usr/bin/agy --sandbox -p x\n")[1]]
        self.assertEqual(len(satirlar), 1)
        self.assertIn("2 dk", satirlar[0])

    def test_calisan_metninde_agy(self):
        self.bot.agy_ps = lambda: self.PS
        metin = self.bot._calisan_sayfasi()[0]
        self.assertIn("agy", metin)
        self.assertIn("gemini-4-neon-xhigh", metin)


if __name__ == "__main__":
    unittest.main()
