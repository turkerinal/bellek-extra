"""Denetimde bulunan hataların testleri (2026-12-05). Her biri düzeltmeden önce başarısız oldu."""

import json
import tempfile
import time
import unittest
from pathlib import Path

from test_yonlendirici import SahteOC, SahteTG, ayar, oturum

from yonlendirici import ayar as A
from yonlendirici.bot import Bot, eslestirme_kodu_olustur
from yonlendirici.karar import Karar
from yonlendirici.opencode import OpenCodeHata
from yonlendirici.telegram import bol, telegram_duz


class SessizOC(SahteOC):
    """Mesajı alır ama yanıtı test kendisi ekler (uzun tur, gecikmeli yanıt)."""

    def gonder(self, sid, metin, mesaj_id=None):
        mid = f"msg_{len(self.gonderilen):04d}"
        self.gonderilen.append((sid, metin))
        self.msj.setdefault(sid, [])
        self.msj[sid].insert(0, {"id": mid, "type": "user", "text": metin, "time": {"created": time.time() * 1000}})
        return {"id": mid}

    def yanitla(self, sid, adim_sayisi, son_metin):
        """Aracı çok kullanan uzun tur: her adım ayrı asistan mesajı, sonunda idle."""
        for i in range(adim_sayisi):
            self.msj[sid].insert(0, {"id": f"a{i}", "type": "assistant", "content": [{"type": "tool", "name": "bash"}]})
        self.msj[sid].insert(0, {"id": "a_son", "type": "assistant", "content": [{"type": "text", "text": son_metin}]})
        self.msj[sid].insert(0, {"id": "idle_son", "type": "idle", "outcome": "succeeded"})


class Ortam(unittest.TestCase):
    oc_sinifi = SessizOC

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        A.AYAR_DIZINI = Path(self.tmp.name) / "ayar"
        self.yol = Path(self.tmp.name) / "durum.json"
        self.durum = A.Durum(self.yol)
        self.durum.v.update(chat_id=42, user_id=7)
        self.oc = self.oc_sinifi([oturum("ses_cat", "CatBoost panel", 1)])
        self.tg = SahteTG()
        self.ayar = ayar(dizinler=["/d"], izleme_azami_sn=1.5)
        self.botlar = []
        self.bot = self.yeni_bot()

    def yeni_bot(self, durum=None):
        b = Bot(self.tg, self.oc, self.ayar, durum or self.durum, uyku=lambda s: time.sleep(0.005), izleme_aralik=0)
        self.botlar.append(b)
        return b

    def tearDown(self):
        for b in self.botlar:
            b.dur_istegi.set()
            for t in b.izleyiciler:
                t.join(2)
        self.tmp.cleanup()

    def yanitlar(self):
        return [g["metin"] for g in self.tg.giden if g["metin"].startswith("💬")]


class IzlemeTest(Ortam):
    def test_uzun_turda_yanit_kaybolmaz(self):
        # Hata: yanıt yalnız son 80 mesajda aranıyordu; araç kullanan uzun turda (her adım ayrı asistan
        # mesajı) kullanıcı mesajı pencereden düşüyor, yanıt hiç gelmiyor, 6 saat sonra "süre doldu" yazılıyordu.
        self.bot.teslim("ses_cat", "denetim yap", 5, Karar("ses_cat", 1.0, "kilit"))
        self.oc.yanitla("ses_cat", 150, "Denetim bitti.")
        for t in self.bot.izleyiciler:
            t.join(5)
        self.assertEqual(len(self.yanitlar()), 1, self.tg.giden)
        self.assertIn("Denetim bitti.", self.yanitlar()[0])

    def test_opencode_dusukken_izleme_sonsuza_donmez(self):
        # Hata: OpenCode hata verdiği sürece döngü süre denetimini atlıyordu (continue); iş parçacığı hiç bitmiyordu.
        self.bot.teslim("ses_cat", "x", 5, Karar("ses_cat", 1.0, "kilit"))

        def bozuk(*a, **k):
            raise OpenCodeHata("bağlantı yok")
        self.oc.mesajlar = self.oc.mesaj_sayfasi = self.oc.izinler = bozuk
        for t in self.bot.izleyiciler:
            t.join(5)
        self.assertFalse(any(t.is_alive() for t in self.bot.izleyiciler))
        self.assertTrue(any("süresi doldu" in g["metin"] for g in self.tg.giden), self.tg.giden)

    def test_yeniden_baslatmada_bekleyen_yanit_teslim_edilir(self):
        # Hata: izleme yalnız bellekteydi; servis yeniden başlarsa o anda beklenen yanıt Telegram'a hiç gelmiyordu.
        self.bot.teslim("ses_cat", "uzun iş", 5, Karar("ses_cat", 1.0, "kilit"))
        self.bot.dur_istegi.set()  # servis durdu
        for t in self.bot.izleyiciler:
            t.join(2)
        self.assertEqual(self.yanitlar(), [])
        self.oc.yanitla("ses_cat", 3, "İş tamam.")  # yanıt servis kapalıyken geldi
        yeni = self.yeni_bot(A.Durum(self.yol))  # yeni süreç diskteki durumu okur
        yeni.izlemeleri_surdur()
        for t in yeni.izleyiciler:
            t.join(5)
        self.assertEqual(len(self.yanitlar()), 1)
        self.assertIn("İş tamam.", self.yanitlar()[0])
        self.assertEqual(A.Durum(self.yol).v.get("izlenen"), {})  # teslim edilen kayıt silinir

    def test_iki_mesaj_ayni_tura_dusse_de_yanit_bir_kez(self):
        # Kuyruktaki ikinci mesaj aynı turda işlenirse iki izleyici aynı yanıtı göndermemeli.
        self.bot.teslim("ses_cat", "bir", 5, Karar("ses_cat", 1.0, "kilit"))
        self.bot.teslim("ses_cat", "iki", 6, Karar("ses_cat", 1.0, "kilit"))
        self.oc.yanitla("ses_cat", 2, "İkisini de yaptım.")
        for t in self.bot.izleyiciler:
            t.join(5)
        self.assertEqual(len(self.yanitlar()), 1, self.yanitlar())


class EslestirmeTest(Ortam):
    def test_kaba_kuvvete_karsi_kod_bes_hatada_iptal(self):
        # Hata: 6 haneli kod 15 dk boyunca sınırsız denenebiliyordu (~%3 kaba kuvvet şansı).
        self.durum.v.update(chat_id=None, user_id=None)
        kod = eslestirme_kodu_olustur(self.durum)
        yanlis = "000000" if kod != "000000" else "111111"
        for i in range(5):
            self.bot.isle({"update_id": i, "message": {"message_id": i, "chat": {"id": 99, "type": "private"},
                                                       "from": {"id": 99}, "text": f"/start {yanlis}"}})
        # Beş yanlıştan sonra aynı gönderen doğru kodla da giremez (sınır gönderen başına; bkz. test_denetim2).
        self.bot.isle({"update_id": 9, "message": {"message_id": 9, "chat": {"id": 99, "type": "private"},
                                                   "from": {"id": 99}, "text": f"/start {kod}"}})
        self.assertIsNone(self.durum.v["chat_id"])


class HataIletisiTest(Ortam):
    oc_sinifi = SahteOC

    def test_dur_hatasi_net_iletilir(self):
        self.durum.v["asistan_sid"] = "ses_cat"

        def bozuk(sid):
            raise OpenCodeHata("oturum çalışmıyor")
        self.oc.durdur = bozuk
        self.bot.isle({"update_id": 1, "message": {"message_id": 1, "chat": {"id": 42, "type": "private"},
                                                   "from": {"id": 7}, "text": "dur"}})
        self.assertIn("Durdurulamadı", self.tg.giden[-1]["metin"])

    def test_dur_calisan_tur_yoksa_durduruldu_demez(self):
        self.durum.v["asistan_sid"] = "ses_cat"
        self.durum.esle([9], "ses_mid")
        self.oc.durdur = lambda sid: False
        self.bot.isle({"update_id": 1, "message": {"message_id": 1, "chat": {"id": 42, "type": "private"},
                                                   "from": {"id": 7}, "text": "dur",
                                                   "reply_to_message": {"message_id": 9}}})
        self.assertNotIn("⏹ Durduruldu", self.tg.giden[-1]["metin"])
        self.assertIn("çalışan tur yoktu", self.tg.giden[-1]["metin"])

    def test_opencode_durdur_yaniti_denetlenir(self):
        from yonlendirici.opencode import OpenCode
        cagri = []

        def calistir(yanit):
            def f(arglar, sure):
                cagri.append(arglar)
                return 0, yanit, ""
            return f
        self.assertTrue(OpenCode(calistir('{"interrupted": true}')).durdur("ses_a/b"))
        self.assertEqual(cagri[-1][:2], ["post", "/api/session/ses_a%2Fb/interrupt"])
        self.assertFalse(OpenCode(calistir('{"interrupted": false}')).durdur("ses_a"))
        with self.assertRaises(OpenCodeHata):
            OpenCode(calistir('{}')).durdur("ses_a")

    def test_gonderim_hatasi_net_iletilir(self):
        def bozuk(sid, metin, mesaj_id=None):
            raise OpenCodeHata("SessionNotFoundError")
        self.oc.gonder = bozuk
        self.bot.teslim("ses_cat", "x", 5, Karar("ses_cat", 1.0, "kilit"))
        self.assertIn("gönderilemedi", self.tg.giden[-1]["metin"])


class PaketTest(unittest.TestCase):
    """Paket herkese açık depoya girer: kişisel yol, hesap adı ve sabit servis yolu kodda olmamalı."""

    def test_evren_hesaplari_opencode_ayarindan_bulunur(self):
        from yonlendirici.kota import evren_hesaplari
        with tempfile.TemporaryDirectory() as t:
            p = Path(t) / "opencode.json"
            p.write_text(json.dumps({
                "providers": {"h1": {"settings": {"baseURL": "https://evren-llmapi.ssyz.org.tr/v1"}},
                              "baska": {"settings": {"baseURL": "https://api.example.com/v1"}},
                              "h2": {"settings": {"baseURL": "https://evren-llmapi.ssyz.org.tr/v1/"}}},
                "provider": {"eski": {"options": {"baseURL": "https://evren-llmapi.ssyz.org.tr/v1"}}}}))
            self.assertEqual(evren_hesaplari(p), ["h1", "h2", "eski"])
            p.write_text('{\n  // yorum\n  "providers": {"h3": {"settings": {"baseURL": "https://evren-llmapi.ssyz.org.tr/v1"}}}\n}')
            self.assertEqual(evren_hesaplari(p), ["h3"])  # jsonc
            self.assertEqual(evren_hesaplari(Path(t) / "yok.json"), [])

    def test_opencode_config_yoksa_standart_dosyaya_duser(self):
        # Canlı bulgu: OpenChamber OPENCODE_CONFIG'e var olmayan bir "managed" dosya yolu veriyor.
        import os
        from unittest import mock
        from yonlendirici.kota import opencode_ayar_yolu
        with tempfile.TemporaryDirectory() as t:
            (Path(t) / "opencode").mkdir()
            std = Path(t) / "opencode" / "opencode.json"
            std.write_text("{}")
            with mock.patch.dict(os.environ, {"OPENCODE_CONFIG": str(Path(t) / "yok.json"), "XDG_CONFIG_HOME": t}):
                self.assertEqual(opencode_ayar_yolu(), std)

    def test_varsayilanlarda_kisisel_bilgi_yok(self):
        from yonlendirici.ayar import VARSAYILAN
        metin = json.dumps(VARSAYILAN, ensure_ascii=False)
        self.assertNotIn("/" + "home/", metin)  # birleştirme: depo gizlilik taraması bu satırı ev yolu sanmasın
        self.assertEqual(VARSAYILAN["dizinler"], [])

    def test_dizin_yoksa_net_hata(self):
        from yonlendirici.ayar import ayar_dogrula
        with self.assertRaises(SystemExit) as c:
            ayar_dogrula(ayar(dizinler=[]))
        self.assertIn("dizinler", str(c.exception.code))
        ayar_dogrula(ayar(dizinler=["/d"]))

    def test_servis_birimi_kurulum_yolundan_uretilir(self):
        from yonlendirici.bot import servis_birimi
        b = servis_birimi("/opt/ty", "/usr/bin/python3", hata_bildir=False)
        self.assertIn("WorkingDirectory=/opt/ty", b)
        self.assertIn("ExecStart=\"/usr/bin/python3\" -m yonlendirici calistir", b)
        self.assertNotIn("OnFailure", b)
        self.assertIn("OnFailure=hata-bildir@%n.service", servis_birimi("/opt/ty", "/usr/bin/python3", hata_bildir=True))


class BicimTest(unittest.TestCase):
    def test_cift_alt_cizgi_korunur(self):
        # Hata: __x__ kalın sayılıyordu; Python dosya adları bozuluyordu (__init__.py → init.py).
        self.assertEqual(telegram_duz("`__init__.py` ve __main__ dosyası"), "__init__.py ve __main__ dosyası")

    def test_parcalar_utf16_sinirinda(self):
        # Telegram sınırı 4096 UTF-16 birimi; emoji 2 birim sayılır.
        for p in bol("😀" * 3000):
            self.assertLessEqual(len(p.encode("utf-16-le")) // 2, 4096)


if __name__ == "__main__":
    unittest.main()
