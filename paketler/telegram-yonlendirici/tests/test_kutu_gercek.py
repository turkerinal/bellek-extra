"""Bot + gerçek `bellek kutu`, uçtan uca ve SSH'siz: ayrı klonlar, yerel uzak depo, sahte ajan ve sahte Telegram.

bellek motorunun kaynağı gerekir: BELLEK_DEPO=/yol/bellek python3 -m unittest discover -s tests -p test_kutu_gercek.py"""
import importlib.util
import os
import shlex
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

DEPO = os.environ.get("BELLEK_DEPO", "")
if DEPO:
    sys.path.insert(0, DEPO)
    _s = importlib.util.spec_from_file_location("bellek_test_kutu", Path(DEPO) / "tests" / "test_kutu.py")
    K = importlib.util.module_from_spec(_s)
    _s.loader.exec_module(K)
    Ortam = K.Ortam
else:
    Ortam = unittest.TestCase

from test_iki_cihaz import Bulut, Cihaz  # noqa: E402
from yonlendirici import ayar as A  # noqa: E402


@unittest.skipUnless(DEPO, "BELLEK_DEPO verilmedi")
class GercekKutu(Ortam):
    def setUp(self):
        super().setUp()
        for ad in ("DURUM_DIZINI", "AYAR_DIZINI"):
            y = mock.patch.object(A, ad, self.d / "bot" / ad)
            y.start()
            self.addCleanup(y.stop)
        self.bulut, self.botlar = Bulut(), {}
        for c, rol, es in ((self.a, "ana", "yedek"), (self.b, "yedek", "ana")):
            y = c.ev / "bin" / "bellek"
            y.parent.mkdir()
            ortam = " ".join(shlex.quote(f"{k}={v}") for k, v in c.env.items() if k.isidentifier())
            y.write_text(f"#!/bin/sh\nexec env -i {ortam} {shlex.quote(sys.executable)} -m bellek \"$@\" --vault "
                         f"{shlex.quote(str(c.kasa))}\n", encoding="utf-8")
            y.chmod(0o755)
            t = Cihaz(self.bulut, {"rol": rol, "ad": c.ad, "es_ad": es, "sohbet": {"chat_id": 42, "user_id": 7}}, self.d)
            t.bot.cihaz["bellek"] = str(y)
            self.botlar[rol] = t
        self.ac()

    def yaz(self, rol, metin, **ek):
        self.bulut.uid += 1
        self.botlar[rol].bot.isle({"update_id": self.bulut.uid, "message": {
            "message_id": self.bulut.uid, "chat": {"id": 42, "type": "private"}, "from": {"id": 7}, "text": metin, **ek}})

    def gor(self, rol, parca, sn=40):
        t, son = self.botlar[rol], time.time() + sn
        while time.time() < son:
            t.bot._kutu_turu()
            t.bot._gelenleri_isle()
            if any(parca in m for m in t.metinler()):
                return
            time.sleep(.2)
        self.fail(f"{parca!r} gelmedi: {t.metinler()}")

    def test_is_devir_ve_ileti(self):
        ana, yedek = self.botlar["ana"], self.botlar["yedek"]
        ana.n.etkin = True
        self.yaz("ana", "/cihaz yedek #depo IS=bir\nYAZ b.txt = telefondan")
        self.gor("ana", "✅ bitti")
        self.assertEqual(self.dosya("b.txt"), "telefondan")
        # Düğme basışı yedeğe imzalı kutuyla gider, bir kez işlenir.
        ana.bot.isle({"update_id": 9001, "callback_query": {"id": "q", "data": "y~p|1|once", "from": {"id": 7},
                                                            "message": {"message_id": 9, "chat": {"id": 42}}}})
        son = time.time() + 30
        while not yedek.islenen and time.time() < son:
            yedek.bot._kutu_turu()
            yedek.bot._gelenleri_isle()
            time.sleep(.2)
        self.assertEqual(yedek.islenen, [9001])
        # Ana işi verip kapanır: işi yedek yapar ve sonucu yedek söyler; ana dönünce yinelemez.
        self.yaz("ana", "/cihaz yedek #depo IS=iki\nYAZ c.txt = gece")
        # Satırlar kimliğe göre sıralıdır; aynı dakikada "iki", "is-bir"den önce gelir. Bu yüzden iş adıyla seçilir.
        son, i = time.time() + 20, None
        while not i and time.time() < son:
            i = next((r["id"] for r in self.a.durum()["isler"] if "-iki-" in r["id"]), None)
            time.sleep(.2)
        self.assertTrue(i)
        self.a.bekle(i, "alindi", "suruyor", "bitti")
        self.a.kapat()
        ana.n.etkin, yedek.n.etkin = False, True
        self.gor("yedek", "✅ bitti")
        self.assertEqual(self.dosya("c.txt"), "gece")
        self.a.ac()
        ana.n.etkin, yedek.n.etkin = True, False
        self.a.bekle(i, "bitti")
        once = len(ana.metinler())
        son = time.time() + 20
        while not self.a.isi(i)["soylendi"] and time.time() < son:
            time.sleep(.2)
        ana.bot._kutu_turu()
        self.assertEqual(len(ana.metinler()), once)
        self.assertEqual(self.b.calisanlar(), ["bir", "iki"])


del Ortam
if __name__ == "__main__":
    unittest.main()
