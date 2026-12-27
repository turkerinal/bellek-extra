"""Üçüncü denetimde (2026-12-06) bulunan hataların regresyon testleri."""

import sqlite3
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from test_denetim import Ortam, SessizOC
from test_denetim2 import BozukTG, bekle
from test_yonlendirici import SahteOC, SahteTG, oturum

from yonlendirici import ayar as A
from yonlendirici import kota as K
from yonlendirici.bot import BEKLEYEN_OMUR_SN, eslestirme_kodu_olustur, servis_birimi, son_komut
from yonlendirici.karar import Karar
from yonlendirici.kota import evren_anahtari
from yonlendirici.opencode import OpenCode, OpenCodeHata, _maskele
from yonlendirici.telegram import Telegram, TelegramHata


class KimlikDeposuTest(unittest.TestCase):
    def test_sqlite_null_kimlik_cokmez(self):
        with tempfile.TemporaryDirectory() as t:
            db = Path(t) / "opencode.db"
            conn = sqlite3.connect(db)
            conn.execute("CREATE TABLE credential(integration_id TEXT, value TEXT, active INT, time_updated INT)")
            conn.execute("INSERT INTO credential VALUES('h1', NULL, 1, 100)")
            conn.commit()
            conn.close()
            with mock.patch("yonlendirici.kota._opencode_db", return_value=db):
                self.assertEqual(evren_anahtari("h1"), "")
                self.assertIsNone(K.opencode_kimligi("h1"))

class IstemciVeKotaDenetimTest(unittest.TestCase):
    def test_opencode_bos_veya_bozuk_yanit_opencodehata_verir(self):
        for cikti in ("", "<html>hata</html>", "{}", '{"data": null}'):
            oc = OpenCode(calistir=lambda a, z, c=cikti: (0, c, ""))
            with self.assertRaises(OpenCodeHata):
                oc.oturumlar("/d")
            with self.assertRaises(OpenCodeHata):
                oc.oturum("ses_1")
            with self.assertRaises(OpenCodeHata):
                oc.gonder("ses_1", "selam")

    def test_maskele_bearer_ve_telegram_token_gizler(self):
        s = _maskele("Authorization: Bearer sk-gizli1234567890 ve https://api.telegram.org/bot12345:AAgizliToken99/getMe")
        self.assertNotIn("sk-gizli1234567890", s)
        self.assertNotIn("AAgizliToken99", s)

    def test_telegram_varsayilan_acici_yonlendirme_izlemez(self):
        tg = Telegram("123:ABC")
        self.assertIsNot(tg._ac, __import__("urllib.request").request.urlopen)

    def test_agy_bosluklu_hata_ciktisi_indexerror_vermez(self):
        sahte = mock.Mock(returncode=1, stdout="   \n", stderr="\n  ")
        with tempfile.TemporaryDirectory() as t, \
             mock.patch.object(A, "DURUM_DIZINI", Path(t)), \
             mock.patch("yonlendirici.kota.agy_yolu", return_value="/bin/true"), \
             mock.patch("subprocess.run", return_value=sahte):
            with self.assertRaises(K.KotaHata):
                K.agy_calistir()

    def test_kota_zaman_bool_ve_nan_reddeder(self):
        self.assertIsNone(K._zaman(True))
        self.assertIsNone(K._zaman(False))
        self.assertIsNone(K._zaman(float("nan")))
        self.assertIsNone(K._zaman(float("inf")))


class BotGuvenlikVeDayaniklilikTest(Ortam):
    oc_sinifi = SahteOC

    def setUp(self):
        super().setUp()
        self.ayar["komut_dogrudan_calistir"] = True  # bu sınıf eski doğrudan çalıştırma yolunu sınar
        self.calisan = []
        self.bot.komut_calistir = lambda k, d, s, **_: (self.calisan.append((k, d)), (0, "tamam"))[1]
        self.cevaplar = []
        self.tg.cevapla = lambda cid, metin=None: self.cevaplar.append(metin)
        self.tg.dugme_kaldir = lambda chat, mid: None

    def test_son_komut_python_blogu_icindeki_bash_citini_komut_saymaz(self):
        yanit = 'Örnek:\n```python\ns = """\n```bash\nrm -rf /\n"""\n```'
        self.assertIsNone(son_komut(yanit))
        # Gerçek sondaki bash bloğu yine tanınır
        self.assertEqual(son_komut("Tamam.\n```bash\necho merhaba\n```"), "echo merhaba")

    def test_calistir_dugmesi_yetkisiz_kullanici_ve_yanlis_mesaj_reddedilir(self):
        kayit = {"sid": "ses_cat", "mesaj_id": "m1", "metin": "x", "mid": 5, "durum_mid": None,
                 "gonderim_ms": 0, "basla": time.time()}
        self.assertTrue(self.bot._yanit_teslim(kayit, "```bash\ngit push\n```", "succeeded", "a1"))
        m = self.tg.giden[-1]
        veri = m["dugmeler"][0][0]["callback_data"]
        bid = veri.split("|")[1]

        # Yabancı kullanıcı aynı sohbet kimliğiyle bile dokunamaz ve kaydı tüketemez.
        self.bot.isle({"update_id": 1, "callback_query": {"id": "c1", "data": veri, "from": {"id": 999},
                                                          "message": {"message_id": m["id"], "chat": {"id": 42}}}})
        # Yabancı sohbet kimliği de dokunamaz.
        self.bot.isle({"update_id": 2, "callback_query": {"id": "c2", "data": veri, "from": {"id": 7},
                                                          "message": {"message_id": m["id"], "chat": {"id": 99}}}})
        # Farklı mesaj kimliğiyle gelen geri çağrı da reddedilir.
        self.bot.isle({"update_id": 3, "callback_query": {"id": "c3", "data": veri, "from": {"id": 7},
                                                          "message": {"message_id": m["id"] + 1, "chat": {"id": 42}}}})
        self.assertEqual(self.calisan, [])
        self.assertIn(bid, self.durum.v["bekleyen"])

    def test_suresi_dolmus_calistir_dugmesi_calismaz(self):
        bid = self.bot.bekleyen_ekle({"tur": "komut", "oturum": "ses_cat", "komut": "echo eski"})
        self.durum.v["bekleyen"][bid]["t"] = time.time() - BEKLEYEN_OMUR_SN - 10
        self.bot.geri_cagri({"id": "c", "data": f"c|{bid}|r", "from": {"id": 7},
                             "message": {"message_id": 50, "chat": {"id": 42}}})
        self.assertEqual(self.calisan, [])
        self.assertIn("geçerli değil", self.cevaplar[-1])

    def test_calistir_arka_planda_bitince_asistan_oturumunu_degistirmez(self):
        # Çalıştır çıktısı komutun oturumuna (ses_cat) gider; asistan oturumu yerinde kalır.
        self.oc.liste.append(oturum("ses_b", "Asistan", 1))
        self.durum.v["asistan_sid"] = "ses_b"
        bid = self.bot.bekleyen_ekle({"tur": "komut", "oturum": "ses_cat", "komut": "echo ok",
                                      "dizin": self.tmp.name, "mesaj_id": 50})
        self.bot.geri_cagri({"id": "c", "data": f"c|{bid}|r", "from": {"id": 7},
                             "message": {"message_id": 50, "chat": {"id": 42}}})
        son = time.time() + 5
        while time.time() < son and any(t.is_alive() for t in self.bot.izleyiciler):
            bekle(self.bot, 0.2)
        self.assertEqual(self.calisan, [("echo ok", self.tmp.name)])
        self.assertEqual(self.durum.v["asistan_sid"], "ses_b")
        self.assertEqual(self.oc.gonderilen[-1][0], "ses_cat")
        self.assertEqual(self.oc.acilan, [])

    def test_eslestirme_from_yoksa_reddeder_ve_bot_adi_ile_calisir(self):
        self.durum.v.update(chat_id=None, user_id=None)
        kod = eslestirme_kodu_olustur(self.durum)
        self.bot.isle({"update_id": 1, "message": {"message_id": 1, "chat": {"id": 42, "type": "private"},
                                                   "text": f"/start {kod}"}})
        self.assertIsNone(self.durum.v["chat_id"])
        self.bot.isle({"update_id": 2, "message": {"message_id": 2, "chat": {"id": 42, "type": "private"},
                                                   "from": {"id": 7}, "text": f"/start@TestBot {kod}"}})
        self.assertEqual((self.durum.v["chat_id"], self.durum.v["user_id"]), (42, 7))

    def test_opencode_kapaliyken_model_temiz_hata_verir(self):
        def bozuk(*a, **k):
            raise OpenCodeHata("bağlantı yok")
        self.durum.v["asistan_sid"] = "ses_cat"
        self.oc.modeller = bozuk
        self.bot.isle({"update_id": 2, "message": {"message_id": 2, "chat": {"id": 42, "type": "private"},
                                                   "from": {"id": 7}, "text": "/model"}})
        self.assertIn("okunamadı", self.tg.giden[-1]["metin"])

    def test_servis_birimi_opencode_sonrasina_siralanir(self):
        b = servis_birimi("/opt/ty", "/usr/bin/python3", hata_bildir=True)
        self.assertIn("opencode-servis.service", b)
        self.assertIn("OnFailure=hata-bildir@%n.service", b)


class YanitKaybiVeYarisTest(Ortam):
    oc_sinifi = SessizOC

    def test_komutlu_yanit_gidemezse_yeniden_baslatmada_kaybolmaz(self):
        # Hata: bekleyen_ekle son_yanit'i diske yazıyor, TelegramHata'da geri alma kaydedilmiyor ve restartta yanıt düşüyordu.
        self.tg = BozukTG(bozuk=1)
        self.bot = self.yeni_bot()
        kayit = {"sid": "ses_cat", "mesaj_id": "m1", "metin": "x", "mid": 5, "durum_mid": None,
                 "gonderim_ms": 0, "basla": time.time()}
        self.durum.v.setdefault("izlenen", {})["m1"] = kayit
        self.durum.kaydet()
        self.assertFalse(self.bot._yanit_teslim(kayit, "Push:\n```bash\ngit push\n```", "succeeded", "a1"))
        # Yeniden başlatma: diskte son_yanit yazılmamış ve yetim bekleyen kalmamış olmalı.
        disk = A.Durum(self.yol)
        self.assertFalse(disk.v.get("son_yanit"))
        self.assertEqual(disk.v.get("bekleyen"), {})
        # Yeni süreç aynı yanıtı başarıyla teslim eder.
        yeni = self.yeni_bot(disk)
        self.assertTrue(yeni._yanit_teslim(kayit, "Push:\n```bash\ngit push\n```", "succeeded", "a1"))
        self.assertEqual(len(self.yanitlar()), 1)

    def test_form_iletisi_gidemezse_sonraki_yoklamada_yeniden_sorulur(self):
        self.tg = BozukTG(bozuk=0)
        self.bot = self.yeni_bot()
        self.bot.teslim("ses_cat", "iş", 5, Karar("ses_cat", 1.0, "kilit"))
        bekle(self.bot)
        self.oc.bekleyen_formlar = lambda d: [{"id": "frm_1", "sessionID": "ses_cat", "title": "Onay formu",
                                               "fields": [{"key": "a", "type": "boolean"}]}]
        self.tg.bozuk = 1
        with self.assertRaises(TelegramHata):
            self.bot.form_ilet.tik()
        self.bot.form_ilet.tik()
        self.bot.form_ilet.tik()
        self.assertEqual(sum("❓" in g["metin"] for g in self.tg.giden), 1, self.tg.giden)

    def test_metinsiz_turda_iki_izleyici_cift_yanit_atmaz(self):
        self.bot.teslim("ses_cat", "bir", 5, Karar("ses_cat", 1.0, "kilit"))
        self.bot.teslim("ses_cat", "iki", 6, Karar("ses_cat", 1.0, "kilit"))
        self.oc.msj["ses_cat"].insert(0, {"id": "idle_bos", "type": "idle", "outcome": "failed"})
        bekle(self.bot)
        self.assertEqual(len(self.yanitlar()), 1, self.yanitlar())

    def test_es_zamanli_teslimde_ikinci_izleyici_ilk_basarili_olmadan_cikmaz(self):
        basladi = threading.Event()
        devam = threading.Event()
        sayac = {"n": 0}

        class YavasIlkBozukTG(SahteTG):
            def gonder(self, chat_id, metin, yanitla=None, dugmeler=None):
                sayac["n"] += 1
                if sayac["n"] == 1:
                    basladi.set()
                    devam.wait(3)
                    raise TelegramHata("sendMessage: zaman aşımı")
                return super().gonder(chat_id, metin, yanitla, dugmeler)

        self.tg = YavasIlkBozukTG()
        self.bot = self.yeni_bot()
        k1 = {"sid": "ses_cat", "mesaj_id": "m1", "metin": "a", "mid": 5, "durum_mid": None, "gonderim_ms": 0, "basla": time.time()}
        k2 = {"sid": "ses_cat", "mesaj_id": "m2", "metin": "b", "mid": 6, "durum_mid": None, "gonderim_ms": 0, "basla": time.time()}
        sonuc1 = []
        t1 = threading.Thread(target=lambda: sonuc1.append(self.bot._yanit_teslim(k1, "Yanıt", "succeeded", "a1")))
        t1.start()
        self.assertTrue(basladi.wait(2))
        # t1 hâlâ gönderirken t2 tekrar=True deyip çıkmaz; False döner (yeniden deneyecek).
        self.assertFalse(self.bot._yanit_teslim(k2, "Yanıt", "succeeded", "a1"))
        devam.set()
        t1.join(3)
        self.assertEqual(sonuc1, [False])
        # İlk gönderim düştüğü için sonraki denemede yanıt eksiksiz gider.
        self.assertTrue(self.bot._yanit_teslim(k2, "Yanıt", "succeeded", "a1"))
        self.assertEqual(len(self.yanitlar()), 1)


if __name__ == "__main__":
    unittest.main()
