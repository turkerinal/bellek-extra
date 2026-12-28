"""Evet/hayır onay sorusuyla biten yanıta Onayla / Reddet düğmeleri (yazmak yerine dokunmak)."""

import unittest

from test_komut import DugmeTest

from yonlendirici.bot import onay_sorusu


class OnaySorusuTest(unittest.TestCase):
    def test_evet_hayir_sorulari(self):
        for m in ("Değişikliği yaptım. Onaylıyor musun?",
                  "Servisi yeniden başlatayım mı?",
                  "Hazır.\n\nOnaylıyor musunuz?",
                  "Commit edip devam edeyim mi?",
                  "Eski kayıtları silmemi ister misiniz?",
                  "Bunu uygulamamı onaylıyor musun?"):
            self.assertTrue(onay_sorusu(m), m)

    def test_evet_hayir_olmayanlar(self):
        for m in ("Tamamlandı, 159 test geçti.",
                  "Hangisini güncelleyeyim: siparis.py'yi mi yoksa test_siparis.py'yi mi?",
                  "Yüzde 10 mu, yüzde 20 mi?",
                  "Onaylıyor musun? Sonra şunu da yapacağım ve rapor vereceğim.",
                  "Hangi timeout değerini 30 yapayım?",
                  "Ne zaman başlatayım?",
                  "",
                  "Neden böyle oldu?"):
            self.assertFalse(onay_sorusu(m), m)


class EvetDugmeTest(DugmeTest):
    def test_onay_sorusunda_onayla_reddet_dugmeleri(self):
        m = self.yanit_al("Servisi yeniden başlatayım mı?")
        etiketler = [d["text"] for satir in (m["dugmeler"] or []) for d in satir]
        self.assertEqual(etiketler, ["✅ Onayla", "❌ Reddet"])

    def test_onayla_oturuma_evet_gonderir(self):
        m = self.yanit_al("Servisi yeniden başlatayım mı?")
        self.bas(m, "e")
        self.assertEqual(self.oc.gonderilen[-1][0], "ses_cat")
        self.assertTrue(self.oc.gonderilen[-1][1].startswith("Evet, onaylıyorum; devam et."))
        self.assertIn("Onaylandı", self.cevaplar)

    def test_reddet_oturuma_hayir_gonderir_ve_dugme_bir_kez_calisir(self):
        m = self.yanit_al("Servisi yeniden başlatayım mı?")
        self.bas(m, "h")
        self.assertEqual(self.oc.gonderilen[-1][0], "ses_cat")
        self.assertTrue(self.oc.gonderilen[-1][1].startswith("Hayır, reddediyorum; yapma."))
        n = len(self.oc.gonderilen)
        self.bas(m, "e")  # ikinci dokunuş: soru yanıtlandı, bir şey gönderilmez
        self.assertEqual(len(self.oc.gonderilen), n)

    def test_komutlu_yanitta_calistir_onceliklidir(self):
        m = self.yanit_al("Push edeyim mi?\n\n```bash\ngit push\n```")
        self.assertIn("Çalıştır", m["dugmeler"][0][0]["text"])

    def test_duz_yanitta_dugme_yok(self):
        m = self.yanit_al("Tamamlandı.")
        self.assertFalse(m.get("dugmeler"))


if __name__ == "__main__":
    unittest.main()
