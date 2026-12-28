"""Onay kimliği ile bekleyen ek işin (--bitince) kesişimi: ikisi aynı oturumdayken karar ve ek iş karışmaz."""

import time
import unittest

import test_bitince as B  # sınıf adıyla alınmaz: testleri burada ikinci kez koşmasın
from test_yonlendirici import oturum

from yonlendirici import ayar as A

SORU = "Yedek hazır. Eski kayıtları sileyim mi?"


class OnayBitinceTest(unittest.TestCase):
    _yeni_bot, _bekle = B.BitinceTest._yeni_bot, B.BitinceTest._bekle
    _asistan_kur, _is_sonuclari = B.BitinceTest._asistan_kur, B.BitinceTest._is_sonuclari
    tearDown = B.BitinceTest.tearDown
    cli, yokla, metinler = B.BitinceTest.cli, B.BitinceTest.yokla, B.BitinceTest.metinler
    is_ve_ek, kayitlar, telegram = B.BitinceTest.is_ve_ek, B.BitinceTest.kayitlar, B.BitinceTest.telegram

    def setUp(self):
        B.BitinceTest.setUp(self)
        self.tg.dugme_kaldir = lambda chat, mid: None

    def sor(self, sid="ses_is", metin=SORU, aid="soru1"):
        kayit = {"sid": sid, "mesaj_id": "m" + aid, "metin": "x", "mid": 5, "durum_mid": None, "gonderim_ms": 0,
                 "basla": time.time()}
        self.assertTrue(self.bot._yanit_teslim(kayit, metin, "succeeded", aid))
        return next(g for g in reversed(self.tg.giden) if g["dugmeler"])

    def bas(self, m, secim="e", bot=None):
        veri = next(d["callback_data"] for s in m["dugmeler"] for d in s if d["callback_data"].endswith("|" + secim))
        (bot or self.bot).geri_cagri({"id": "c", "data": veri, "from": {"id": 7},
                                      "message": {"message_id": m["id"], "chat": {"id": 42}, "text": m["metin"]}})

    def yaz(self, metin, uid=900):
        self.bot.isle({"update_id": uid, "message": {"message_id": uid, "chat": {"id": 42, "type": "private"},
                                                     "from": {"id": 7}, "text": metin}})

    def durmus_ekle_soru(self):
        self.is_ve_ek("ek")
        self.oc.tur_bitir("ses_is", SORU)
        m = self.sor()
        self.yokla()
        self.assertEqual(self.kayitlar()[0]["evre"], "durdu")
        return m

    def test_onay_sorusu_varken_ek_is_gitmez_karar_soruya_gider(self):
        m = self.durmus_ekle_soru()
        self.bas(m)
        self.assertEqual(len(self.metinler()), 2)
        self.assertIn("Evet, onaylıyorum", self.metinler()[-1])
        self.assertIn(SORU, self.metinler()[-1])
        self.oc.tur_bitir("ses_is", "Silindi.")
        self.yokla()
        self.assertEqual(self.kayitlar()[0]["evre"], "durdu")  # durmuş ek işi yalnız kullanıcı sürdürür
        self.assertEqual(self.cli("sira", "gonder", self.kayitlar()[0]["id"])[0], 0)
        self.yokla()
        self.assertEqual(self.metinler()[-1], "ek")
        self.assertEqual(self.kayitlar(), [])

    def test_ek_is_bildiriminden_sonraki_duz_evet_onaya_baglanmaz(self):
        self.durmus_ekle_soru()
        self.durum.v.pop("son_yanit_ileti", None)  # araya giren tek ileti ek işin bildirimi olsun
        self.yaz("evet")
        self.assertEqual(self.metinler(), ["ana iş"])
        self.assertIn("hangisi için", self.tg.giden[-1]["metin"])

    def test_karar_calisan_oturuma_araya_girer_ek_is_bekler(self):
        m = self.sor()
        self.is_ve_ek("ek")
        self.assertIn("ses_is", self.oc.calisan)
        self.bas(m)
        metin, kip = self.oc.teslimler[-1]
        self.assertIn(SORU, metin)
        self.assertNotEqual(kip, "queue")
        self.yokla()
        self.assertEqual(len(self.metinler()), 2)
        self.assertEqual(self.kayitlar()[0]["evre"], "bekliyor")
        self.oc.tur_bitir("ses_is", "İkisi de bitti.")
        self._bekle()
        self.yokla(6)
        self.assertEqual(self.metinler()[-1], "ek")
        self.assertEqual(self.metinler().count("ek"), 1)

    def test_baska_isin_karari_ek_isi_etkilemez(self):
        self.oc.liste.append(oturum("ses_iki", "Öteki iş", 2))
        self.is_ve_ek("ek")
        self.bas(self.sor("ses_iki", "Yayımlayayım mı?", "s2"))
        self.assertEqual(self.oc.gonderilen[-1][0], "ses_iki")
        self.assertEqual(self.metinler(), ["ana iş"])
        self.assertEqual(self.kayitlar()[0]["evre"], "bekliyor")

    def test_yeniden_baslatmada_ikisi_de_korunur(self):
        m = self.durmus_ekle_soru()
        self.durum = A.Durum(A.DURUM_DIZINI / "durum.json")
        bot2 = self._yeni_bot(self.durum)
        try:
            self.assertEqual(self.kayitlar()[0]["metin"], "ek")
            self.bas(m, bot=bot2)
            self.bas(m, bot=bot2)
            self.assertEqual(len(self.metinler()), 2)
            self.assertIn(SORU, self.metinler()[-1])
            self.yokla(bot=bot2, n=1)
            self.assertNotIn("ek", self.metinler())
        finally:
            bot2.dur_istegi.set()

    def test_eski_surumun_dugmesi_kendi_oturumuna_ve_iletisinin_metniyle_gider(self):
        self.oc.liste.append(oturum("ses_iki", "Öteki iş", 2))
        m = self.sor("ses_iki", "Eski sürümde soruldu: yayımlayayım mı?", "s3")
        with self.durum.kilit:  # 0.20.1 kaydı: yalnız tür, oturum, saat ve ileti
            for k in self.durum.v["bekleyen"].values():
                for a in set(k) - {"tur", "oturum", "t", "mesaj_id"}:
                    del k[a]
            self.durum.kaydet()
        self.yaz("evet")
        self.assertFalse([g for g in self.oc.gonderilen if g[0] == "ses_iki"])
        self.assertIn("hangisi için", self.tg.giden[-1]["metin"])
        self.bas(m)
        sid, metin = self.oc.gonderilen[-1]
        self.assertEqual(sid, "ses_iki")
        self.assertIn("Eski sürümde soruldu: yayımlayayım mı?", metin)


if __name__ == "__main__":
    unittest.main()
