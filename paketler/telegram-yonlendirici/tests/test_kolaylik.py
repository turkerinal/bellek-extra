"""Kullanım kolaylığı: Türkçe harfli komutlar, yazım hatası önerisi, konulu yardım, /bekleyen, kontrol ve durum."""

import json
import os
import time
import unittest
from pathlib import Path

import gecici
from yonlendirici import ayar as A
from yonlendirici import kontrol as K
from yonlendirici.bot import (KARSILAMA, KOMUTLAR, YARDIM, YARDIM_KONULARI, Bot, benzer_komut, durum_ozeti,
                              tr_katla)
from yonlendirici.karar import Karar
from yonlendirici.opencode import OpenCodeHata
from yonlendirici.telegram import TelegramHata

from yonlendirici.bot import eslestirme_kodu_olustur
from test_yonlendirici import SahteOC, SahteTG, ayar, oturum


class _BotTaban(unittest.TestCase):
    """test_yonlendirici.BotTest ile aynı kurulum (o sınıfı buraya almak testlerini iki kez koştururdu)."""

    def setUp(self):
        self.tmp = gecici.Klasor()
        self.eski_ayar = A.AYAR_DIZINI
        A.AYAR_DIZINI = Path(self.tmp.name) / "ayar"
        self.durum = A.Durum(Path(self.tmp.name) / "durum.json")
        self.oc = SahteOC([oturum("ses_cat", "CatBoost panel", 1), oturum("ses_mid", "Midas", 2)])
        self.tg = SahteTG()
        self.bot = Bot(self.tg, self.oc, ayar(dizinler=["/d"]), self.durum, uyku=lambda s: None, izleme_aralik=0)

    def tearDown(self):
        A.AYAR_DIZINI = self.eski_ayar
        self.tmp.cleanup()

    def msj(self, metin, chat=42, kim=7, mid=1):
        return {"update_id": mid, "message": {"message_id": mid, "chat": {"id": chat, "type": "private"},
                                              "from": {"id": kim}, "text": metin}}

    def esle(self):
        self.bot.isle(self.msj(f"/start {eslestirme_kodu_olustur(self.durum)}"))

    def bekle(self):
        for t in self.bot.izleyiciler:
            t.join(5)


class KomutAdiTest(unittest.TestCase):
    def test_tr_katla(self):
        self.assertEqual(tr_katla("/Yardım"), "/yardim")
        self.assertEqual(tr_katla("/ÇALIŞAN"), "/calisan")
        self.assertEqual(tr_katla("/Öneriler"), "/oneriler")
        self.assertEqual(tr_katla("/İzin"), "/izin")

    def test_benzer_komut(self):
        self.assertEqual(benzer_komut("/kot"), "kota")
        self.assertEqual(benzer_komut("/yardm"), "yardim")
        self.assertEqual(benzer_komut("/calsan"), "calisan")
        self.assertEqual(benzer_komut("/bek"), "bekleyen")
        self.assertEqual(benzer_komut("/aktf"), "aktif")
        # kısa ya da uzak adlar önerilmez; asistana gider
        for ad in ("/so", "/durum", "/liste", "/kilit", "/serbest", "/gizle", "/ozet", "/merhaba"):
            self.assertIsNone(benzer_komut(ad), ad)

    def test_menu_ve_yardim(self):
        adlar = [k for k, _ in KOMUTLAR]
        self.assertIn("bekleyen", adlar)
        self.assertNotIn("yeni", adlar)
        self.assertNotIn("dur", adlar)
        for ad in adlar:
            self.assertIn(f"/{ad}", YARDIM)
            self.assertTrue(ad.isascii() and ad.islower())  # Telegram menüsü yalnız a-z0-9_ kabul eder
        self.assertNotIn("/yeni", YARDIM)
        self.assertNotIn("/dur", YARDIM)
        self.assertIn('"dur"', YARDIM)
        for konu in YARDIM_KONULARI:
            self.assertIn(f"/yardim {konu}", YARDIM)
        # Yardım bir telefon ekranına sığacak kadar kısa kalsın (eskisi ~1900 karakterdi)
        self.assertLess(len(YARDIM), 1500)


class KolaylikBotTest(_BotTaban):
    def son(self):
        return self.tg.giden[-1]["metin"]

    def test_turkce_harfli_komutlar_asistana_gitmez(self):
        self.esle()
        self.bot.isle(self.msj("/yardım", mid=10))
        self.assertEqual(self.son(), YARDIM)
        self.bot.isle(self.msj("/Öneri", mid=11))
        self.bot.isle(self.msj("/çalışan", mid=12))
        self.bot.isle(self.msj("/durdur", mid=13))
        self.bekle()
        self.assertEqual(self.oc.gonderilen, [])

    def test_yazim_hatasi_onerilir_asistana_gitmez(self):
        self.esle()
        self.bot.isle(self.msj("/kot", mid=20))
        self.bekle()
        self.assertEqual(self.oc.gonderilen, [])
        self.assertIn("/kota", self.son())
        self.assertIn("/kot diye bir komut yok", self.son())
        self.assertEqual(self.tg.giden[-1]["yanitla"], 20)

    def test_turkce_yazim_hatasi_kullanicinin_yazdigiyla_gosterilir(self):
        self.esle()
        self.bot.isle(self.msj("/çalşan", mid=21))
        self.assertIn("/çalşan diye bir komut yok", self.son())
        self.assertIn("/calisan", self.son())

    def test_argumanli_ya_da_uzak_bilinmeyen_komut_asistana_gider(self):
        self.esle()
        self.bot.isle(self.msj("/kot bu bir mesaj", mid=22))
        self.bot.isle(self.msj("/ozet", mid=23))
        self.bekle()
        self.assertEqual([m for _, m in self.oc.gonderilen], ["/kot bu bir mesaj", "/ozet"])

    def test_konulu_yardim(self):
        self.esle()
        self.bot.isle(self.msj("/yardim izin", mid=30))
        self.assertTrue(self.son().startswith("🔐 İzin soruları"))
        self.assertEqual(self.tg.giden[-1]["yanitla"], 30)
        self.bot.isle(self.msj("/yardım Sesli", mid=31))
        self.assertTrue(self.son().startswith("🎤 Sesli mesaj"))
        self.bot.isle(self.msj("/yardim bilmem", mid=32))
        self.assertIn("ayrı bir yardım yok", self.son())
        self.assertIn("/yardim yetki", self.son())

    def test_start_yuku_yardim_konusu_sayilmaz(self):
        self.esle()
        self.bot.isle(self.msj("/start abc", mid=33))
        self.assertEqual(self.son(), YARDIM)

    def test_eslesme_karsilamasi_kisa_ve_yardimli(self):
        self.esle()
        ilk = self.tg.giden[0]["metin"]
        self.assertTrue(ilk.startswith(KARSILAMA))
        self.assertIn("/yardim izin", ilk)

    # ---------------- /bekleyen ----------------
    def izin_sor(self):
        self.oc.izin["ses_cat"] = [{"id": "per_1", "action": "bash", "resources": ["make test"]}]
        self.bot.teslim("ses_cat", "derle", 50, Karar("ses_cat", 1.0, "komut"))
        self.bekle()
        return [g for g in self.tg.giden if g["metin"].startswith("🔐")][0]

    def test_bekleyen_yoksa_tek_satir(self):
        self.esle()
        self.bot.isle(self.msj("/bekleyen", mid=40))
        self.bekle()
        self.assertEqual(self.son(), "✓ Yanıt bekleyen soru yok.")

    def test_bekleyen_izin_sorusuna_yanit_olarak_not_duser(self):
        self.esle()
        izin = self.izin_sor()
        self.bot.isle(self.msj("/bekleyen", mid=41))
        self.bekle()
        notlar = [g for g in self.tg.giden if g["metin"].startswith("⬆️")]
        self.assertEqual(len(notlar), 1)
        self.assertEqual(notlar[0]["yanitla"], izin["id"])
        self.assertIn("İzin isteği", notlar[0]["metin"])
        self.assertIn("CatBoost panel", notlar[0]["metin"])
        self.assertTrue(any("1 soru yanıt bekliyor" in g["metin"] for g in self.tg.giden))
        # not düştükten sonra özgün düğme hâlâ çalışır
        bir_kez = izin["dugmeler"][0][0]["callback_data"]
        self.bot.isle({"update_id": 90, "callback_query": {"id": "c", "from": {"id": 7}, "data": bir_kez,
                                                           "message": {"message_id": izin["id"], "chat": {"id": 42}}}})
        self.assertEqual(self.oc.izin_yanit, [("ses_cat", "per_1", "once")])
        self.bot.isle(self.msj("/bekleyen", mid=42))
        self.bekle()
        self.assertEqual(self.son(), "✓ Yanıt bekleyen soru yok.")

    def test_bekleyen_opencodeda_kapanan_izni_ayiklar(self):
        self.esle()
        self.izin_sor()
        self.oc.izin["ses_cat"] = []  # izin OpenChamber'dan yanıtlandı
        self.bot.isle(self.msj("/bekleyen", mid=43))
        self.bekle()
        self.assertEqual(self.son(), "✓ Yanıt bekleyen soru yok.")
        self.assertFalse([k for k in self.durum.v["bekleyen"].values() if k.get("tur") == "izin"])

    def test_bekleyen_opencode_erisilemezse_izni_tutar(self):
        self.esle()
        self.izin_sor()

        def hata(sid):
            raise OpenCodeHata("bağlantı yok")
        self.oc.izinler = hata
        self.bot.isle(self.msj("/bekleyen", mid=44))
        self.bekle()
        self.assertTrue([g for g in self.tg.giden if g["metin"].startswith("⬆️")])

    def test_bekleyen_model_secimini_saymaz_ve_azami_sinir(self):
        self.esle()
        self.bot.isle(self.msj("/model", mid=45))  # model düğmeleri yanıt bekleyen soru sayılmaz
        for i in range(10):
            bid = self.bot.bekleyen_ekle({"tur": "evet", "oturum": "ses_mid"})
            with self.durum.kilit:
                self.durum.v["bekleyen"][bid]["mesaj_id"] = 500 + i
                self.durum.v["bekleyen"][bid]["t"] = time.time() - 600 + i
                self.durum.kaydet()
        self.bot.isle(self.msj("/bekleyen", mid=46))
        self.bekle()
        notlar = [g for g in self.tg.giden if g["metin"].startswith("⬆️")]
        self.assertEqual(len(notlar), Bot.BEKLEYEN_AZAMI)
        self.assertEqual([n["yanitla"] for n in notlar], list(range(502, 510)))  # en yeniler, eskiden yeniye
        self.assertTrue(any("10 soru yanıt bekliyor. En yeni 8" in g["metin"] for g in self.tg.giden))

    def test_bekleyen_gonderim_hatasi_ana_donguyu_dusurmez(self):
        self.esle()
        self.izin_sor()
        eski = self.tg.gonder

        def gonder(chat_id, metin, yanitla=None, dugmeler=None):
            if metin.startswith("⬆️"):
                raise TelegramHata("mesaj silinmiş")
            return eski(chat_id, metin, yanitla=yanitla, dugmeler=dugmeler)
        self.tg.gonder = gonder
        self.bot.isle(self.msj("/bekleyen", mid=47))
        self.bekle()
        self.assertIn("yanıt bekliyor", self.son())


class DurumOzetiTest(unittest.TestCase):
    def test_okunur_ozet(self):
        with gecici.Klasor() as t:
            d = A.Durum(Path(t) / "durum.json")
            self.assertIn("Eşleşme: yok", durum_ozeti(d))
            d.v["chat_id"], d.v["asistan_sid"] = 42, "ses_x"
            d.v["tam_yetki"] = {"ses_x": time.time() + 600, "ses_y": True}
            ozet = durum_ozeti(d)
            self.assertIn("Eşleşme: var", ozet)
            self.assertIn("Asistan oturumu: ses_x", ozet)
            self.assertIn("Tam yetkili sohbet: 1", ozet)
            self.assertNotIn("42", ozet)  # sohbet kimliği yazdırılmaz


class KontrolTest(unittest.TestCase):
    TOKEN = "123456789:AAbbccddeeffgghh"

    def setUp(self):
        self.tmp = gecici.Klasor()
        kok = Path(self.tmp.name)
        self.eski = (A.AYAR_DIZINI, A.DURUM_DIZINI, os.environ.get("XDG_CONFIG_HOME"))
        A.AYAR_DIZINI = kok / "ayar"
        A.DURUM_DIZINI = kok / "durum"
        os.environ["XDG_CONFIG_HOME"] = str(kok / "config")
        A.AYAR_DIZINI.mkdir()
        A.DURUM_DIZINI.mkdir()
        self.proje = kok / "proje"
        self.proje.mkdir()
        self.yollar = {"claude": "/x/claude", "asistan-oc": "/x/asistan-oc", "systemctl": "/x/systemctl"}

    def tearDown(self):
        A.AYAR_DIZINI, A.DURUM_DIZINI, xdg = self.eski
        if xdg is None:
            os.environ.pop("XDG_CONFIG_HOME", None)
        else:
            os.environ["XDG_CONFIG_HOME"] = xdg
        self.tmp.cleanup()

    def ayar_yaz(self, **ek):
        (A.AYAR_DIZINI / "ayar.json").write_text(json.dumps({"dizinler": [str(self.proje)], **ek}), encoding="utf-8")

    def token_yaz(self, mod=0o600, icerik=None):
        p = A.AYAR_DIZINI / "token"
        p.write_text(icerik or self.TOKEN, encoding="utf-8")
        os.chmod(p, mod)

    def denetle(self, tg=None, aktif="active", stt=None):
        class TG:
            def __init__(s, token):
                s.token = token

            def cagir(s, yontem, **_):
                if tg:
                    return tg(yontem)
                return {"username": "deneme_bot"}

        def calistir(argv):
            if argv[1:] == ["stt", "durum", "--json"]:
                if stt is None:
                    raise FileNotFoundError(argv[0])
                return json.dumps({"ready": stt}, indent=2)
            return aktif + "\n"

        return K.denetle(which=self.yollar.get, calistir=calistir, tg_yap=TG)

    def test_sesli_mesaj_satiri_hangi_motorun_cozecegini_soyler(self):
        ffmpeg = self.proje / "ffmpeg"
        ffmpeg.write_text("", encoding="utf-8")
        yok = str(self.proje / "yok")
        for model, whisper, stt, beklenen in (
            (None, False, True, "✓ Sesli mesajları TinyASR çözer\n"),
            (None, True, True, "✓ Sesli mesajları TinyASR çözer; yedeği Whisper"),
            (None, True, False, "⚠ TinyASR hazır değil, sesli mesajları yedek Whisper çözüyor"),
            (None, False, None, "ℹ Sesli mesaj çözülemez, eksik: TinyASR"),
            ("whisper", False, True, "ℹ Sesli mesaj çözülemez, eksik: stt_python (faster-whisper)"),
            ("whisper", True, None, "✓ Sesli mesaj için ffmpeg ve STT Python'u yerinde"),
        ):
            with self.subTest(model=model, whisper=whisper, stt=stt):
                ek = {"ses": {"model": model}} if model else {}
                self.ayar_yaz(ffmpeg=str(ffmpeg), stt_python=str(ffmpeg) if whisper else yok, **ek)
                self.assertIn(beklenen, self.denetle(stt=stt).metin() + "\n")
        self.ayar_yaz(ffmpeg=yok, stt_python=yok)
        self.assertIn("eksik: ffmpeg", self.denetle(stt=True).metin())

    def test_eksiksiz_kurulum(self):
        self.ayar_yaz()
        self.token_yaz()
        (A.DURUM_DIZINI / "durum.json").write_text(json.dumps({"chat_id": 1}), encoding="utf-8")
        birim = Path(os.environ["XDG_CONFIG_HOME"]) / "systemd" / "user" / "telegram-yonlendirici.service"
        birim.parent.mkdir(parents=True)
        birim.write_text("[Unit]\n", encoding="utf-8")
        r = self.denetle()
        metin = r.metin()
        self.assertFalse(r.hata_var, metin)
        self.assertIn("@deneme_bot", metin)
        self.assertIn("Arka uçlar: claude-code", metin)
        self.assertIn("Servis çalışıyor", metin)
        self.assertNotIn(self.TOKEN, metin)
        self.assertNotIn("AAbbcc", metin)

    def test_ilk_kurulumda_yol_gosterir(self):
        r = self.denetle()
        metin = r.metin()
        self.assertTrue(r.hata_var)
        self.assertIn("Ayar dosyası yok", metin)
        self.assertIn("Bot token dosyası yok", metin)
        self.assertIn("@BotFather", metin)
        self.assertIn("eslestir", metin)
        self.assertIn("python3 -m yonlendirici servis", metin)

    def test_token_izni_ve_bicimi(self):
        self.ayar_yaz()
        self.token_yaz(mod=0o644)
        self.assertIn("chmod 600", self.denetle().metin())
        self.token_yaz(icerik="yanlis token")
        metin = self.denetle().metin()
        self.assertIn("Token biçimi geçersiz", metin)
        self.assertNotIn("yanlis token", metin)

    def test_telegram_reddi_ve_ag_hatasi(self):
        self.ayar_yaz()
        self.token_yaz()

        def red(_):
            raise TelegramHata("getMe: Unauthorized", kod=401)
        self.assertIn("token'ı kabul etmedi", self.denetle(tg=red).metin())

        def ag(_):
            raise TelegramHata("getMe: ağ hatası (URLError)")
        r = self.denetle(tg=ag)
        self.assertIn("Telegram'a ulaşılamadı", r.metin())

    def test_bozuk_json_ve_eksik_dizin(self):
        (A.AYAR_DIZINI / "ayar.json").write_text('{"dizinler": [', encoding="utf-8")
        self.assertIn("Ayar dosyası okunamadı (satır 1)", self.denetle().metin())
        (A.AYAR_DIZINI / "ayar.json").write_text(json.dumps({"dizinler": [str(self.proje / "yok")]}), encoding="utf-8")
        self.assertIn("Ayardaki dizin bulunamadı", self.denetle().metin())

    def test_arka_uc_ve_asistan_oc_eksik(self):
        self.ayar_yaz(arka_uclar=["opencode", "bilinmez"])
        self.token_yaz()
        self.yollar = {}
        metin = self.denetle().metin()
        self.assertIn("tanınmayan ad: bilinmez", metin)
        self.assertIn("PATH'te yok: opencode", metin)
        self.assertIn("asistan-oc PATH'te yok", metin)
        self.assertIn("systemd yok", metin)

    def test_agy_asistan_onaysiz_uyarilir(self):
        self.ayar_yaz(asistan_model={"providerID": "agy", "id": "gemini"})
        self.token_yaz()
        self.assertIn("agy_asistan_onay yok", self.denetle().metin())

    def test_servis_calismiyor(self):
        self.ayar_yaz()
        self.token_yaz()
        birim = Path(os.environ["XDG_CONFIG_HOME"]) / "systemd" / "user" / "telegram-yonlendirici.service"
        birim.parent.mkdir(parents=True)
        birim.write_text("[Unit]\n", encoding="utf-8")
        metin = self.denetle(aktif="failed").metin()
        self.assertIn("Servis çalışmıyor (failed)", metin)
        self.assertIn("journalctl --user -u telegram-yonlendirici", metin)


if __name__ == "__main__":
    unittest.main()
