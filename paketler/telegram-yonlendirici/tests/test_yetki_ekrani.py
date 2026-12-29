"""/yetki ekranı: yazmadan aç/kapat, aynı ileti güncellenir, eski ekran yetki vermez."""

import time

import test_komut

from yonlendirici import bot as B
from yonlendirici import yetki_ekran as Y


class EkranTest(test_komut.DugmeTest):
    test_komutla_biten_yanitta_calistir_dugmesi = test_komutsuz_yanitta_dugme_yok = None
    test_calistir_ciktiyi_gosterir_ve_oturuma_gonderir = test_ikinci_dokunus_calistirmaz = None
    test_vazgec_calistirmaz = None

    def setUp(self):
        super().setUp()
        self.durum.v["asistan_sid"] = "ses_cat"
        self.u = 0

    def ekran(self, metin="/yetki"):
        self.u += 1
        self.bot.isle({"update_id": self.u, "message": {"message_id": 100 + self.u, "text": metin, "from": {"id": 7},
                                                         "chat": {"id": 42, "type": "private"}}})
        m = self.tg.giden[-1]
        return {"id": m["id"], "metin": m["metin"], "dugmeler": m["dugmeler"]}

    def son(self, m):
        mid, metin, d = [x for x in self.tg.duzenlenen if x[0] == m["id"]][-1]
        return {"id": mid, "metin": metin, "dugmeler": d}

    def dokun(self, m, veri, kimden=7, sohbet=42):
        self.u += 1
        self.bot.isle({"update_id": self.u, "callback_query": {"id": "c", "data": veri, "from": {"id": kimden}, "message": {
            "message_id": m["id"], "chat": {"id": sohbet}}}})

    @staticmethod
    def veri(m, son):
        return next(d["callback_data"] for s in m["dugmeler"] for d in s if d["callback_data"].endswith("|" + son))

    @staticmethod
    def sonlar(m):
        return [d["callback_data"].split("|")[2] for s in m["dugmeler"] for d in s]

    def test_kapaliyken_sureler_ve_ac_kapat_ayni_iletide(self):
        m = self.ekran()
        self.assertIn("KAPALI", m["metin"])
        self.assertEqual(self.sonlar(m), ["v360", "v30", "v60", "v120"])
        n = len(self.tg.giden)
        self.dokun(m, self.veri(m, "v30"))
        kalan = self.bot.tam_yetki_bitis("ses_cat") - time.time()
        self.assertTrue(1700 < kalan <= 1800)
        a = self.son(m)
        self.assertIn("AÇIK", a["metin"])
        self.assertIn("30 dk", a["metin"])
        self.assertEqual(self.sonlar(a), ["k", "v360"])
        self.dokun(a, self.veri(a, "v360"))
        self.assertGreater(self.bot.tam_yetki_bitis("ses_cat") - time.time(), 5 * 3600)
        a = self.son(m)
        self.dokun(a, self.veri(a, "k"))
        self.assertIsNone(self.bot.tam_yetki_bitis("ses_cat"))
        self.assertIn("KAPALI", self.son(m)["metin"])
        self.assertEqual(len(self.tg.giden), n)  # ileti yığılmaz
        self.assertEqual(self.oc.gonderilen, [])

    def test_ayardaki_sureyi_asmaz(self):
        self.ayar["tam_yetki_saat"] = 1
        self.assertEqual(self.sonlar(self.ekran()), ["v60", "v30"])
        self.ayar["tam_yetki_saat"] = 1000
        self.assertEqual(self.sonlar(self.ekran())[0], "v1440")

    def test_baska_oturumlar_ayri_ve_topluca_kapanir(self):
        self.oc.oturum("ses_cat")["title"] = "Asistan"
        self.bot.tam_yetki_ver("ses_cat")
        self.bot.tam_yetki_ver("ses_a", 1)
        self.bot.tam_yetki_ver("ses_b", 2)
        m = self.ekran()
        self.assertEqual(self.sonlar(m), ["k", "v360", "k0", "k1", "h"])
        self.dokun(m, self.veri(m, "k0"))
        self.assertEqual(set(self.bot._tam_yetkililer()), {"ses_cat", "ses_b"})
        self.dokun(m, self.veri(m, "k0"))  # aynı düğmeye ikinci dokunuş sıradakini kapatmaz
        self.assertEqual(set(self.bot._tam_yetkililer()), {"ses_cat", "ses_b"})
        self.dokun(m, self.veri(m, "h"))  # eski çizimden de kapatır
        self.assertEqual(self.bot._tam_yetkililer(), {})
        self.assertIn("KAPALI", self.son(m)["metin"])

    def test_eski_ekran_yetki_vermez_yenilenir(self):
        m = self.ekran()
        v = self.veri(m, "v360")
        self.durum.v[Y.ALAN][str(m["id"])]["t"] -= Y.TAZE_SN + 1
        self.dokun(m, v)
        self.assertIsNone(self.bot.tam_yetki_bitis("ses_cat"))
        y = self.son(m)
        self.assertIn("yetki verilmedi", y["metin"])
        self.dokun(m, v)  # yenilenen iletide önceki çizimin düğmesi
        self.assertIsNone(self.bot.tam_yetki_bitis("ses_cat"))
        self.dokun(m, self.veri(self.son(m), "v360"))
        self.assertIsNotNone(self.bot.tam_yetki_bitis("ses_cat"))
        self.dokun(m, self.veri(self.son(m), "k"))
        self.dokun(m, v)  # kapattıktan sonra eski "aç"
        self.assertIsNone(self.bot.tam_yetki_bitis("ses_cat"))

    def test_durum_degistiyse_kurcalanmissa_ya_da_kayit_yoksa_vermez(self):
        m = self.ekran()
        v = self.veri(m, "v360")
        self.dokun(m, v.replace("v360", "v1440"))  # ekranda olmayan süre
        self.assertIsNone(self.bot.tam_yetki_bitis("ses_cat"))
        m = self.ekran()
        self.durum.v["asistan_sid"] = "ses_dog"
        self.dokun(m, self.veri(m, "v360"))
        self.assertEqual(self.bot._tam_yetkililer(), {})
        self.durum.v[Y.ALAN] = "bozuk"
        for veri in ("ye|1|v360", "ye|None|v360", "ye||v360", "ye|1|k0", "ye|1|zzz", "ye"):
            self.dokun(m, veri)
            self.assertEqual(self.bot._tam_yetkililer(), {}, veri)

    def test_yabanci_dokunus(self):
        m = self.ekran()
        self.dokun(m, self.veri(m, "v360"), kimden=8)
        self.dokun(m, self.veri(m, "v360"), sohbet=43)
        self.assertEqual(self.bot._tam_yetkililer(), {})

    def test_asistan_ve_is_metni_ekran_actiramaz(self):
        n = len(self.durum.v.get(Y.ALAN) or {})
        for ek in ({}, {"kaynak_is": "ses_is"}):
            kayit = {"sid": "ses_cat", "mesaj_id": "m1", "metin": "x", "mid": 5, "durum_mid": None, "gonderim_ms": 0,
                     "basla": time.time(), **ek}
            self.bot._yanit_teslim(kayit, "/yetki\nye|1|v360", "succeeded", f"a{len(ek)}")
        self.assertEqual(len(self.durum.v.get(Y.ALAN) or {}), n)
        self.assertEqual(self.bot._tam_yetkililer(), {})

    def test_eski_surumun_yetki_iletisi_yetki_vermez(self):
        bid = self.bot.bekleyen_ekle({"tur": "tam_yetki", "oturum": "ses_cat", "kaynak": "komut", "saat": 6, "mesaj_id": 77})
        self.dokun({"id": 77}, f"ty|{bid}|v")
        self.assertEqual(self.bot._tam_yetkililer(), {})
        self.assertIn("KAPALI", self.son({"id": 77})["metin"])
        self.assertIn("verilmedi", self.durum.v["kararlar"][bid]["karar"])

    def test_yazili_kapatma_surer(self):
        self.bot.tam_yetki_ver("ses_cat")
        self.ekran("/yetki kapat")
        self.assertEqual(self.bot._tam_yetkililer(), {})
        self.bot.tam_yetki_ver("ses_cat")
        self.bot.tam_yetki_ver("ses_a")
        self.ekran("/yetki hepsini kapat")
        self.assertEqual(self.bot._tam_yetkililer(), {})

    def test_menu_ve_yardim(self):
        self.assertIn("düğmeyle", dict(B.KOMUTLAR)["yetki"])
        self.assertIn("düğme", B.YARDIM_KONULARI["yetki"] if hasattr(B, "YARDIM_KONULARI") else B.YARDIM)
