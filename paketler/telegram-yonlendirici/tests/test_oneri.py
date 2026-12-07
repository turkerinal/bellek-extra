"""/oneriler: bellek önerilerini Onayla / Reddet düğmeleriyle karara bağlama (bellek S-124 Telegram kanalı)."""

import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from test_denetim import Ortam

from yonlendirici import bot as B
from yonlendirici.bot import bellek_calistir, komut_calistir

ONERI = {"id": "dup-review-aaaa-bbbb", "action": "merge", "rationale": "Jaccard 0.7; aynı olgu mu?",
         "targets": ["eski-kayit"], "expires_at": "2027-01-01T00:00:00Z",
         "ozet": ["eski: [eski-kayit] eski metin", "yeni: [yeni-kayit] yeni metin"]}


def bekle(kosul, sure=2.0):
    son = time.time() + sure
    while time.time() < son:
        if kosul():
            return True
        time.sleep(0.01)
    return False


class OneriDugmeTest(Ortam):
    def setUp(self):
        super().setUp()
        self.cagrilar = []
        self.liste = [ONERI]

        def sahte(argv, dizin):
            self.cagrilar.append((list(argv), dizin))
            if argv[:2] == ["proposals", "list"]:
                return 0, "bellek: bildirim\n" + json.dumps(self.liste)
            return 0, "written: x"
        self.bot.bellek_calistir = sahte
        self.cevaplar = []
        self.tg.cevapla = lambda cid, metin=None: self.cevaplar.append(metin)
        self.kaldirilan = []
        self.tg.dugme_kaldir = lambda chat, mid: self.kaldirilan.append(mid)
        self._uid = 0

    def komut(self, metin="/oneriler", kimden=7, sohbet=42):
        self._uid += 1
        self.bot.isle({"update_id": self._uid, "message": {"message_id": 9, "text": metin, "chat": {"id": sohbet, "type": "private"},
                                                           "from": {"id": kimden}}})
        for t in list(self.bot.izleyiciler):
            t.join(2)

    def dugmeli(self):
        return [g for g in self.tg.giden if g["dugmeler"]]

    def bas(self, g, secim, kimden=7, sohbet=42):
        self._uid += 1
        veri = next(d["callback_data"] for d in g["dugmeler"][0] if d["callback_data"].endswith("|" + secim))
        self.bot.isle({"update_id": self._uid, "callback_query": {"id": "cq", "data": veri, "from": {"id": kimden},
                                                                  "message": {"message_id": g["id"], "chat": {"id": sohbet}}}})
        for t in list(self.bot.izleyiciler):
            t.join(2)

    def test_liste_dugmeli_mesaj_uretir(self):
        self.komut()
        self.assertEqual(self.cagrilar[0], (["proposals", "list", "--json"], "/d"))
        g, = self.dugmeli()
        self.assertIn("dup-review-aaaa-bbbb", g["metin"])
        self.assertIn("eski: [eski-kayit]", g["metin"])
        self.assertEqual([d["text"] for d in g["dugmeler"][0]], ["✅ Onayla", "⛔ Reddet"])

    def test_bos_liste(self):
        self.liste = []
        self.komut()
        self.assertEqual(self.dugmeli(), [])
        self.assertIn("Açık bellek önerisi yok", self.tg.giden[-1]["metin"])

    def test_onayla_kanal_ve_sahip_kimligiyle_calisir(self):
        self.komut()
        g, = self.dugmeli()
        self.bas(g, "a")
        self.assertEqual(self.cagrilar[-1][0], ["proposals", "approve", "dup-review-aaaa-bbbb", "--kanal", "telegram",
                                                "--kimlik", "7"])
        self.assertTrue(any("Onaylandı" in m for _, m, _ in self.tg.duzenlenen))
        self.assertEqual(self.kaldirilan, [g["id"]])

    def test_reddet(self):
        self.komut()
        g, = self.dugmeli()
        self.bas(g, "r")
        self.assertEqual(self.cagrilar[-1][0][:3], ["proposals", "reject", "dup-review-aaaa-bbbb"])
        self.assertTrue(any("Reddedildi" in m for _, m, _ in self.tg.duzenlenen))

    def test_ikinci_dokunus_calistirmaz(self):
        self.komut()
        g, = self.dugmeli()
        self.bas(g, "a")
        self.bas(g, "a")
        self.assertEqual(sum(1 for a, _ in self.cagrilar if a[1] == "approve"), 1)

    def test_yabanci_kullanici_ya_da_sohbet_calistiramaz(self):
        self.komut()
        g, = self.dugmeli()
        self.bas(g, "a", kimden=999)
        self.bas(g, "a", sohbet=1234)
        self.assertFalse(any(a[1] in ("approve", "reject") for a, _ in self.cagrilar))
        self.komut(kimden=999)  # yabancının /oneriler'i listelenmez
        self.assertEqual(len(self.dugmeli()), 1)

    def test_kurcalanmis_veri_reddedilir(self):
        self.komut()
        g, = self.dugmeli()
        bid = g["dugmeler"][0][0]["callback_data"].split("|")[1]
        self.bot.isle({"update_id": 3, "callback_query": {"id": "cq", "data": f"o|{bid}|zz", "from": {"id": 7},
                                                          "message": {"message_id": g["id"], "chat": {"id": 42}}}})
        self.assertIn("Geçersiz seçim.", self.cevaplar)
        self.assertFalse(any(a[1] in ("approve", "reject") for a, _ in self.cagrilar))

    def test_baska_mesajdaki_dugme_reddedilir(self):
        self.komut()
        g, = self.dugmeli()
        self.bas({**g, "id": g["id"] + 50}, "a")
        self.assertFalse(any(a[1] == "approve" for a, _ in self.cagrilar))

    def test_gecersiz_oneri_kimligi_listelenmez(self):
        self.liste = [{**ONERI, "id": "x; rm -rf /"}]
        self.komut()
        self.assertEqual(self.dugmeli(), [])

    def test_hata_mesaji_gosterilir(self):
        self.komut()
        g, = self.dugmeli()
        self.bot.bellek_calistir = lambda argv, dizin: (1, "bellek: kapı reddetti: stale")
        self.bas(g, "a")
        self.assertTrue(any("uygulanamadı" in m and "kapı reddetti" in m for _, m, _ in self.tg.duzenlenen))


class OrtamTemizligiTest(unittest.TestCase):
    def test_bellek_calistir_ajan_ortamini_temizler(self):
        with tempfile.TemporaryDirectory() as t:
            betik = Path(t) / "bellek"
            betik.write_text("#!/bin/sh\nenv\n")
            betik.chmod(0o755)
            with mock.patch.dict(os.environ, {k: "1" for k in B.AJAN_ORTAMI}):
                kod, cikti = bellek_calistir(["x"], t)
        self.assertEqual(kod, 0)
        for k in B.AJAN_ORTAMI:
            self.assertNotIn(f"{k}=", cikti)

    def test_calistir_dugmesi_ajan_isareti_tasir(self):
        kod, cikti = komut_calistir("echo [$BELLEK_AGENT]", "/", 5)
        self.assertEqual((kod, cikti.strip()), (0, "[1]"))


if __name__ == "__main__":
    unittest.main()
