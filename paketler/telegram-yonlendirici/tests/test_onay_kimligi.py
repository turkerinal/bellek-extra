"""Her karar yalnız kendi sorusuna gider: düğme, "Yanıtla", düz evet, ikinci basış, yeniden başlatma, /bekleyen."""

import time
import unittest
from unittest import mock

from test_denetim import Ortam
from test_yonlendirici import SahteOC, oturum

from yonlendirici import ayar as A
from yonlendirici.onay import evet_hayir


class EvetHayirTest(unittest.TestCase):
    def test_yalniz_tam_evet_hayir(self):
        for m in ("evet", "Evet, onaylıyorum.", "EVET", "tamam", "onayla lütfen", "👍"):
            self.assertEqual(evet_hayir(m), "e", m)
        for m in ("hayır", "Hayır, yapma!", "reddet", "iptal"):
            self.assertEqual(evet_hayir(m), "h", m)
        for m in ("evet ama önce yedek al", "evet mi?", "hayır evet", "", "1234", "lütfen", "tamam teşekkürler"):
            self.assertIsNone(evet_hayir(m), m)


class OnayKimligiTest(Ortam):
    oc_sinifi = SahteOC

    def setUp(self):
        super().setUp()
        self.oc.liste.append(oturum("ses_iki", "Yedek işi", 2))
        self.cevaplar = []
        self.tg.cevapla = lambda cid, metin=None: self.cevaplar.append(metin)
        self.tg.dugme_kaldir = lambda chat, mid: None
        self.uid = 1000

    def sor(self, sid, metin, aid):
        kayit = {"sid": sid, "mesaj_id": "m-" + aid, "metin": "x", "mid": 5, "durum_mid": None, "gonderim_ms": 0,
                 "basla": time.time()}
        self.assertTrue(self.bot._yanit_teslim(kayit, metin, "succeeded", aid))
        return next(g for g in reversed(self.tg.giden) if g["dugmeler"])

    def iki_soru(self):
        return (self.sor("ses_cat", "Panel hazır. Servisi yeniden başlatayım mı?", "a1"),
                self.sor("ses_iki", "Eski yedekleri sileyim mi?", "a2"))

    def bekle(self, bot=None):
        for t in list((bot or self.bot).izleyiciler):
            t.join(3)

    def bas(self, m, secim, bot=None, mid=None):
        veri = next(d["callback_data"] for s in m["dugmeler"] for d in s if d["callback_data"].endswith("|" + secim))
        (bot or self.bot).geri_cagri({"id": "c", "data": veri, "from": {"id": 7},
                                      "message": {"message_id": mid or m["id"], "chat": {"id": 42}}})
        self.bekle(bot)

    def yaz(self, metin, yanit=None):
        self.uid += 1
        msg = {"message_id": self.uid, "chat": {"id": 42, "type": "private"}, "from": {"id": 7}, "text": metin}
        if yanit:
            msg["reply_to_message"] = {"message_id": yanit["id"], "text": yanit["metin"]}
        self.bot.isle({"update_id": self.uid, "message": msg})
        self.bekle()

    def test_eski_sorunun_dugmesi_kendi_isine_gider(self):
        m1, _ = self.iki_soru()
        self.bas(m1, "e")
        self.assertEqual(len(self.oc.gonderilen), 1)
        sid, metin = self.oc.gonderilen[0]
        self.assertEqual(sid, "ses_cat")
        for parca in ("Servisi yeniden başlatayım mı?", "CatBoost panel", "ses_cat", time.strftime("%Y-%m-%d"), "onay"):
            self.assertIn(parca, metin)
        self.assertNotIn("Eski yedekleri", metin)
        self.assertTrue(any(d[0] == m1["id"] and "→ ✅ Onaylandı" in d[1] for d in self.tg.duzenlenen))

    def test_asistanin_sordugu_soru_isin_adini_tasir(self):
        with mock.patch.object(self.bot, "_asistan_mi", lambda s: s == "ses_cat"):
            kayit = {"sid": "ses_cat", "mesaj_id": "m9", "metin": "x", "mid": 5, "durum_mid": None, "gonderim_ms": 0,
                     "basla": time.time(), "kaynak_is": "ses_iki"}
            self.bot._yanit_teslim(kayit, "Yedek bitti. Sileyim mi?", "succeeded", "a9")
            k = next(v for v in self.durum.v["bekleyen"].values() if v["tur"] == "evet")
            self.assertEqual((k["oturum"], k["is_sid"], k["is_baslik"]), ("ses_cat", "ses_iki", "Yedek işi"))
            self.assertIn("'Yedek işi' (ses_iki)", self.bot.onaylar.baglam("7", k, "onay"))

    def test_ikinci_basis_karari_soyler(self):
        m1, _ = self.iki_soru()
        self.bas(m1, "h")
        self.bas(m1, "e")
        self.assertEqual(len(self.oc.gonderilen), 1)
        self.assertIn("zaten yanıtladınız: ❌ Reddedildi", self.cevaplar[-1])

    def test_yeniden_baslatmada_bag_ve_karar_kalir(self):
        m1, m2 = self.iki_soru()
        self.bas(m1, "e")
        yeni = self.yeni_bot(A.Durum(self.yol))
        self.bas(m1, "e", yeni)
        self.assertEqual(len(self.oc.gonderilen), 1)
        self.assertIn("zaten yanıtladınız", self.cevaplar[-1])
        self.bas(m2, "e", yeni)
        self.assertEqual(self.oc.gonderilen[-1][0], "ses_iki")
        self.assertIn("Eski yedekleri sileyim mi?", self.oc.gonderilen[-1][1])

    def test_yanitla_yazilan_evet_o_soruya_gider(self):
        m1, m2 = self.iki_soru()
        self.yaz("evet", m1)
        self.assertEqual([g[0] for g in self.oc.gonderilen], ["ses_cat"])
        self.assertIn("Servisi yeniden", self.oc.gonderilen[0][1])
        self.yaz("evet", m1)  # yanıtlanmış soru
        self.assertEqual(len(self.oc.gonderilen), 1)
        self.assertIn("zaten yanıtladınız", self.tg.giden[-1]["metin"])
        self.yaz("hayır", m2)
        self.assertEqual(self.oc.gonderilen[-1][0], "ses_iki")
        self.assertIn("reddediyorum", self.oc.gonderilen[-1][1])

    def test_duz_evet_birden_cok_soruda_tahmin_edilmez(self):
        self.iki_soru()
        self.yaz("evet")
        self.assertEqual(self.oc.gonderilen, [])
        h = self.tg.giden[-1]
        self.assertIn("hangisi için", h["metin"])
        self.assertIn("Servisi yeniden", h["metin"])
        self.bas(h, "0")
        self.assertEqual([g[0] for g in self.oc.gonderilen], ["ses_cat"])
        self.assertEqual([k["oturum"] for k in self.durum.v["bekleyen"].values() if k["tur"] == "evet"], ["ses_iki"])

    def test_hangi_sorusu_beklerken_yanitlanan_soru_yeniden_islenmez(self):
        m1, _ = self.iki_soru()
        self.yaz("evet")
        h = self.tg.giden[-1]
        self.bas(m1, "h")
        self.bas(h, "0")
        self.assertEqual(len(self.oc.gonderilen), 1)
        self.assertIn("zaten yanıtladınız", self.cevaplar[-1])

    def test_duz_evet_tek_soruda_baglanir_arada_yanit_varsa_sorar(self):
        self.sor("ses_cat", "Başlatayım mı?", "a1")
        self.yaz("evet")
        self.assertEqual(len(self.oc.gonderilen), 1)
        self.sor("ses_cat", "Sileyim mi?", "a2")
        kayit = {"sid": "ses_iki", "mesaj_id": "m3", "metin": "x", "mid": 5, "durum_mid": None, "gonderim_ms": 0,
                 "basla": time.time()}
        self.bot._yanit_teslim(kayit, "Başka iş bitti.", "succeeded", "a3")
        n = len(self.oc.gonderilen)
        self.yaz("evet")
        self.assertEqual(len(self.oc.gonderilen), n)
        self.assertIn("hangisi için", self.tg.giden[-1]["metin"])

    def test_duz_evet_komutu_kendiliginden_onaylamaz(self):
        self.sor("ses_cat", "Push sizde.\n\n```bash\ngit push\n```", "a1")
        self.yaz("evet")
        self.assertEqual(self.oc.gonderilen, [])
        self.assertIn("hangisi için", self.tg.giden[-1]["metin"])

    def test_bekleyen_notundaki_dugme_calisir_ve_asil_soruyu_kapatir(self):
        m1, _ = self.iki_soru()
        self.tg.giden.clear()
        self.yaz("/bekleyen")
        notlar = [g for g in self.tg.giden if g["dugmeler"]]
        self.assertEqual(len(notlar), 2)
        self.assertIn("Servisi yeniden", notlar[0]["metin"])
        self.bas(notlar[0], "e")
        self.assertEqual([g[0] for g in self.oc.gonderilen], ["ses_cat"])
        self.assertTrue({m1["id"], notlar[0]["id"]} <= {d[0] for d in self.tg.duzenlenen if "→ ✅" in d[1]})
        self.bas(m1, "e")
        self.assertEqual(len(self.oc.gonderilen), 1)

    def test_baska_iletiden_gelen_dugme_verisi_kabul_edilmez(self):
        m1, m2 = self.iki_soru()
        komut = self.sor("ses_cat", "Push sizde.\n\n```bash\ngit push\n```", "a3")
        self.bas(komut, "e", mid=m2["id"])
        self.assertEqual(self.oc.gonderilen, [])

    def test_dogal_soz_ve_ses_komutu_ayni_ayari_yazar(self):
        self.yaz("/ses ac")
        self.assertTrue(self.bot.kalici_sesli_mod())
        self.yaz("sesli yanıt vermeyi kes")
        self.assertFalse(self.bot.kalici_sesli_mod())


if __name__ == "__main__":
    unittest.main()
