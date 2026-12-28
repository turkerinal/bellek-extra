"""Komut düğmesi yeni akışı: onay/red bot tarafından ÇALIŞTIRILMAZ, kodu isteyen oturuma iletilir."""

import time
import unittest

from test_denetim import Ortam
from test_yonlendirici import SahteOC

KOMUT = "git push origin main"


class KomutOnayAkisiTest(Ortam):
    oc_sinifi = SahteOC

    def setUp(self):
        super().setUp()
        self.oc.oturum("ses_cat")["location"] = {"directory": self.tmp.name}
        self.calisan = []
        self.bot.komut_calistir = lambda komut, dizin, sure, **k: (
            self.calisan.append((komut, dizin)), (0, "Everything up-to-date"))[1]
        self.cevaplar = []
        self.tg.cevapla = lambda cid, metin=None: self.cevaplar.append(metin)
        self.tg.dugme_kaldir = lambda chat, mid: self.kaldirilan.append(mid)
        self.kaldirilan = []

    def yanit_al(self, cevap, asistan_id="a1"):
        kayit = {"sid": "ses_cat", "mesaj_id": "m1", "metin": "x", "mid": 5, "durum_mid": None,
                 "gonderim_ms": 0, "basla": time.time()}
        self.assertTrue(self.bot._yanit_teslim(kayit, cevap, "succeeded", asistan_id))
        return self.tg.giden[-1]

    def bekle(self):
        son = time.time() + 5
        while time.time() < son and any(t.is_alive() for t in self.bot.izleyiciler):
            for t in list(self.bot.izleyiciler):
                t.join(0.1)

    def bas(self, dugme_mesaji, secim):
        veri = next(d["callback_data"] for satir in dugme_mesaji["dugmeler"] for d in satir
                    if d["callback_data"].endswith("|" + secim))
        self.bot.geri_cagri({"id": "c", "data": veri, "from": {"id": 7},
                             "message": {"message_id": dugme_mesaji["id"], "chat": {"id": 42}}})
        self.bekle()

    def test_komutlu_yanitta_onayla_reddet_dugmeleri(self):
        m = self.yanit_al(f"Push sizde.\n\n```bash\n{KOMUT}\n```")
        self.assertEqual([d["text"] for s in m["dugmeler"] for d in s], ["✅ Onayla", "❌ Reddet"])

    def test_onay_bot_calistirmaz_oturuma_iletir(self):
        m = self.yanit_al(f"Push sizde.\n\n```bash\n{KOMUT}\n```")
        self.bas(m, "e")
        self.assertEqual(self.calisan, [])  # bot komutu kendisi çalıştırmadı
        hedef, metin = self.oc.gonderilen[-1]
        self.assertEqual(hedef, "ses_cat")
        self.assertIn("Kullanıcı onay verdi", metin)
        self.assertIn(KOMUT, metin)
        self.assertIn("Onaylandı", self.cevaplar)
        self.assertTrue(any(x[0] == m["id"] and "→ ✅ Onaylandı" in x[1] and not x[2] for x in self.tg.duzenlenen))

    def test_red_bot_calistirmaz_oturuma_iletir(self):
        m = self.yanit_al(f"Push sizde.\n\n```bash\n{KOMUT}\n```")
        self.bas(m, "h")
        self.assertEqual(self.calisan, [])
        self.assertEqual(self.oc.gonderilen[-1][0], "ses_cat")
        self.assertTrue(self.oc.gonderilen[-1][1].startswith("Kullanıcı reddetti, çalıştırma:"))
        self.assertIn("kararı: ret", self.oc.gonderilen[-1][1])
        self.assertIn("Reddedildi", self.cevaplar)

    def test_ikinci_dokunus_yeniden_iletmez(self):
        m = self.yanit_al(f"Push sizde.\n\n```bash\n{KOMUT}\n```")
        self.bas(m, "e")
        n = len(self.oc.gonderilen)
        self.bas(m, "e")
        self.assertEqual(len(self.oc.gonderilen), n)
        self.assertIn("zaten yanıtladınız: ✅ Onaylandı", self.cevaplar[-1])

    def test_eski_calistir_dugmesi_cokmez_ve_yeni_akisa_uyar(self):
        # Önceki sürümün bıraktığı kayıt ve eski düğme verisi (c|bid|r): bot komutu çalıştırmaz, oturuma iletir.
        bid = self.bot.bekleyen_ekle({"tur": "komut", "oturum": "ses_cat", "komut": "echo eski",
                                      "dizin": self.tmp.name, "mesaj_id": 77})
        self.bot.geri_cagri({"id": "c", "data": f"c|{bid}|r", "from": {"id": 7},
                             "message": {"message_id": 77, "chat": {"id": 42}}})
        self.bekle()
        self.assertEqual(self.calisan, [])
        self.assertEqual(self.oc.gonderilen[-1][0], "ses_cat")
        self.assertIn("Kullanıcı onay verdi", self.oc.gonderilen[-1][1])

    def test_eski_vazgec_dugmesi_red_olarak_iletilir(self):
        bid = self.bot.bekleyen_ekle({"tur": "komut", "oturum": "ses_cat", "komut": "echo eski",
                                      "dizin": self.tmp.name, "mesaj_id": 78})
        self.bot.geri_cagri({"id": "c", "data": f"c|{bid}|x", "from": {"id": 7},
                             "message": {"message_id": 78, "chat": {"id": 42}}})
        self.bekle()
        self.assertEqual(self.calisan, [])
        self.assertEqual(self.oc.gonderilen[-1][0], "ses_cat")
        self.assertTrue(self.oc.gonderilen[-1][1].startswith("Kullanıcı reddetti, çalıştırma:"))
        self.assertIn("kararı: ret", self.oc.gonderilen[-1][1])

    def test_bozuk_eski_kayit_cokmez(self):
        bid = self.bot.bekleyen_ekle({"tur": "komut", "oturum": "ses_cat", "mesaj_id": 79})  # komut alanı yok
        self.bot.geri_cagri({"id": "c", "data": f"c|{bid}|r", "from": {"id": 7},
                             "message": {"message_id": 79, "chat": {"id": 42}}})
        self.assertTrue(any("artık geçerli değil" in c for c in self.cevaplar), self.cevaplar)
        self.assertEqual(self.oc.gonderilen, [])

    def test_yetkisiz_kullanici_geri_cagrisi_reddedilir(self):
        m = self.yanit_al(f"Push sizde.\n\n```bash\n{KOMUT}\n```")
        veri = m["dugmeler"][0][0]["callback_data"]
        self.bot.isle({"update_id": 1, "callback_query": {"id": "c", "data": veri, "from": {"id": 999},
                                                          "message": {"message_id": m["id"], "chat": {"id": 42}}}})
        self.assertEqual(self.oc.gonderilen, [])
        self.assertEqual(self.cevaplar, [])
        self.assertTrue(any(v.get("tur") == "komut" for v in self.bot.durum.v["bekleyen"].values()))

    def test_dogrudan_calistirma_ayari_acikken_eski_yol(self):
        self.ayar["komut_dogrudan_calistir"] = True
        m = self.yanit_al(f"Push sizde.\n\n```bash\n{KOMUT}\n```")
        self.assertIn("Çalıştır", m["dugmeler"][0][0]["text"])
        self.bas(m, "r")
        self.assertEqual(self.calisan, [(KOMUT, self.tmp.name)])


if __name__ == "__main__":
    unittest.main()
