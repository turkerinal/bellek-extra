"""agy incelemesinin (2026-12-07) ikinci tur düzeltmeleri: açık kalan maddeler. Her test düzeltmeden önce başarısız
oldu (ya da düzeltilen davranışı sabitler)."""

import errno
import json
import tempfile
import threading
import time
import unittest
from pathlib import Path

from test_denetim import Ortam
from test_denetim2 import BozukTG
from test_yonlendirici import SahteTG

from yonlendirici import kota as K
from yonlendirici.bot import eslestirme_kodu_olustur
from yonlendirici.opencode import OpenCode, OpenCodeHata, _maskele
from yonlendirici.telegram import TelegramHata


def dokun(bot, veri, mesaj_id, kimden=7):
    bot.geri_cagri({"id": "c", "data": veri, "from": {"id": kimden},
                    "message": {"message_id": mesaj_id, "chat": {"id": 42}}})


def veri_bul(mesaj, son_ek):
    return next(d["callback_data"] for s in mesaj["dugmeler"] for d in s if d["callback_data"].endswith(son_ek))


# ------------------------------------------------------------------ güvenlik
class OneriFailClosedTest(Ortam):
    # #18: öneri düğmesi mesaj kimliği kaydedilmeden (ya da başka mesajdan) karar çalıştırmamalı.
    def setUp(self):
        super().setUp()
        self.cagrilar = []
        self.bot.bellek_calistir = lambda argv, d: (self.cagrilar.append(argv), (0, "ok"))[1]
        self.cevaplar = []
        self.tg.cevapla = lambda cid, metin=None: self.cevaplar.append(metin)

    def test_kimliksiz_oneri_kaydi_calismaz(self):
        bid = self.bot.bekleyen_ekle({"tur": "oneri", "id": "dup-1", "metin": "x"})
        dokun(self.bot, f"o|{bid}|a", 77)
        for t in list(self.bot.izleyiciler):
            t.join(2)
        self.assertEqual(self.cagrilar, [])
        self.assertIn(bid, self.durum.v["bekleyen"])

    def test_eski_tg_mesaj_alani_da_baglar(self):
        bid = self.bot.bekleyen_ekle({"tur": "oneri", "id": "dup-1", "metin": "x", "tg_mesaj": 500})
        dokun(self.bot, f"o|{bid}|a", 501)
        self.assertEqual(self.cagrilar, [])
        self.assertIn(bid, self.durum.v["bekleyen"])  # yanlış mesajdan dokunuş doğru düğmeyi yakmaz


class YetimKayitTest(Ortam):
    # #18: düğmeli mesaj gidemezse bekleyen kayıt yetim kalmamalı.
    def test_onay_sorusu_gidemezse_kayit_silinir(self):
        self.tg = BozukTG()
        self.bot = self.yeni_bot()
        self.bot._onay_sor("ses_cat", "./bellek commit --onayla a", "/tmp", 5)
        self.assertEqual(self.durum.v["bekleyen"], {})

    def test_oneri_listesi_gidemezse_kayit_silinir(self):
        class DugmesizTG(SahteTG):
            def gonder(self, chat_id, metin, yanitla=None, dugmeler=None):
                if dugmeler:
                    raise TelegramHata("sendMessage: ağ hatası")
                return super().gonder(chat_id, metin, yanitla, dugmeler)
        self.tg = DugmesizTG()
        self.bot = self.yeni_bot()
        self.bot.bellek_calistir = lambda argv, d: (0, json.dumps([{"id": "dup-1", "action": "merge"}]))
        self.bot._oneriler_gonder(5)
        self.assertEqual(self.durum.v["bekleyen"], {})

    def test_mesaj_kimligi_ayni_yazimda_baglanir(self):
        self.bot._izin_sor("ses_cat", {"id": "per_1", "action": "bash"}, 5)
        kayit = next(v for v in self.durum.v["bekleyen"].values() if v["tur"] == "izin")
        self.assertEqual(kayit["mesaj_id"], self.tg.giden[-1]["id"])
        self.assertEqual(self.durum.v["mesaj_oturum"][str(self.tg.giden[-1]["id"])], "ses_cat")


class GeriCagriAgHatasiTest(Ortam):
    # #4b-c: cevapla() kilit altında çağrılıyor; "query is too old" seçimi kalıcı düşürüyordu.
    def test_cevapla_hatasi_secimi_dusurmez(self):
        def eski(cid, metin=None):
            raise TelegramHata("answerCallbackQuery: Bad Request: query is too old")
        self.tg.cevapla = eski
        self.tg.dugme_kaldir = lambda chat, mid: None
        bid = self.bot.bekleyen_ekle({"tur": "evet", "oturum": "ses_cat"})
        dokun(self.bot, f"v|{bid}|e", 50)  # ✅ Onayla
        self.assertEqual(self.oc.gonderilen[-1][0], "ses_cat")
        self.assertTrue(self.oc.gonderilen[-1][1].startswith("Evet, onaylıyorum; devam et."))

    def test_izin_duzenlemesi_hatasi_izni_dusurmez(self):
        def bozuk_duzenle(*a, **k):
            raise TelegramHata("editMessageText: ağ hatası")
        self.tg.duzenle = bozuk_duzenle
        self.bot._izin_sor("ses_cat", {"id": "per_2", "action": "bash"}, 5)
        soru = self.tg.giden[-1]
        dokun(self.bot, veri_bul(soru, "|once"), soru["id"])
        self.assertEqual(self.oc.izin_yanit, [("ses_cat", "per_2", "once")])

    def test_cevapla_kilit_disinda(self):
        kilit_serbest = []

        def cevapla(cid, metin=None):
            sonuc = []

            def dene():
                ok = self.durum.kilit.acquire(timeout=0.5)
                if ok:
                    self.durum.kilit.release()
                sonuc.append(ok)
            t = threading.Thread(target=dene)
            t.start()
            t.join()
            kilit_serbest.append(sonuc[0])
        self.tg.cevapla = cevapla
        self.tg.dugme_kaldir = lambda chat, mid: None
        bid = self.bot.bekleyen_ekle({"tur": "komut", "oturum": "ses_cat", "komut": "ls", "dizin": "/"})
        dokun(self.bot, f"c|{bid}|r", 999)  # kimliksiz kayıt: reddedilir
        dokun(self.bot, "c|yok|r", 999)  # kayıt yok
        self.assertEqual(kilit_serbest, [True, True])


class MaskeleTest(unittest.TestCase):
    # #20c
    def test_tireli_baslik_cerez_ve_tirnakli_parola(self):
        for ham, sir in (("curl -H 'X-API-Key: abcd1234efgh'", "abcd1234efgh"),
                         ("X-Auth-Token: qwerty98765", "qwerty98765"),
                         ("curl -H 'Cookie: session=abcdef123456; other=zzz999'", "abcdef123456"),
                         ('PASSWORD="iki kelimelik parola"', "kelimelik parola"),
                         ("db_password: 'gizli deger 42'", "gizli deger")):
            self.assertNotIn(sir, _maskele(ham), ham)

    def test_zararsiz_degerler_kalir(self):
        self.assertEqual(_maskele("max_tokens: 4096"), "max_tokens: 4096")
        self.assertEqual(_maskele('TOKEN="true"'), 'TOKEN="true"')

    def test_agy_hata_iletisi_maskelenir(self):
        # #20b
        class P:
            returncode, stdout, stderr = 1, "", "hata: API_KEY=sk-gizligizligizli123456 geçersiz"
        eski = K.subprocess.run
        K.subprocess.run = lambda *a, **k: P()
        eski_yol = K.agy_yolu
        K.agy_yolu = lambda: "/bin/true"
        try:
            with self.assertRaises(K.KotaHata) as c:
                K.agy_calistir()
        finally:
            K.subprocess.run, K.agy_yolu = eski, eski_yol
        self.assertNotIn("gizligizli", str(c.exception))


class KimlikSertlestirmeTest(Ortam):
    # #23a: bool kimlik (True == 1) yetkili sayılmamalı.
    def test_bool_kimlik_reddedilir(self):
        self.durum.v["user_id"] = 1
        self.assertFalse(self.bot._yetkili({"id": True}))
        self.assertTrue(self.bot._yetkili({"id": 1}))

    def test_yanlis_deneme_yeni_kodu_ezmez(self):
        # #23b: yanlış deneme sayacı yazılırken bu arada `eslestir` yeni kod ürettiyse o ezilmemeli.
        self.durum.v.update(chat_id=None, user_id=None)
        eslestirme_kodu_olustur(self.durum)
        p = self.yol.with_name("eslestirme.json")
        eski_oku = Path.read_text
        yeni_kod = {}

        def oku(yol, *a, **k):
            metin = eski_oku(yol, *a, **k)
            if yol == p and not yeni_kod:  # ilk okumadan hemen sonra CLI yeni kod yazar
                yeni_kod["kod"] = eslestirme_kodu_olustur(self.durum)
            return metin
        Path.read_text = oku
        try:
            self.bot.isle({"update_id": 1, "message": {"message_id": 1, "chat": {"id": 9, "type": "private"},
                                                       "from": {"id": 9}, "text": "/start 000000x"}})
        finally:
            Path.read_text = eski_oku
        self.bot.isle({"update_id": 2, "message": {"message_id": 2, "chat": {"id": 42, "type": "private"},
                                                   "from": {"id": 42}, "text": f"/start {yeni_kod['kod']}"}})
        self.assertEqual(self.durum.v["chat_id"], 42)


class OpenCodeYolTest(unittest.TestCase):
    def test_kimlikler_yolda_kodlanir(self):
        # #23c
        giden = []
        oc = OpenCode(calistir=lambda a, z: (giden.append(a), (0, '{"data": []}', ""))[1])
        oc.izin_yanitla("ses_a/../b", "per?x", "once")
        self.assertEqual(giden[0][1], "/api/session/ses_a%2F..%2Fb/permission/per%3Fx/reply")

    def test_e2big_ayri_raporlanir(self):
        # #21: çok büyük gövde "servis PATH'ini denetleyin" diye yanlış raporlanıyordu.
        def calistir(a, z):
            raise OSError(errno.E2BIG, "Argument list too long")
        with self.assertRaises(OpenCodeHata) as c:
            OpenCode(calistir=calistir).api("post", "/api/session/x/prompt", {"text": "x"})
        self.assertIn("çok büyük", str(c.exception))

    def test_gecersiz_utf8_cokertmez(self):
        # #12a
        with tempfile.TemporaryDirectory() as t:
            ikili = Path(t) / "opencode"
            ikili.write_text("#!/bin/sh\nprintf '\\377{\"data\": []}'\n")
            ikili.chmod(0o755)
            with self.assertRaises(OpenCodeHata):  # bozuk bayt JSON'u bozar: UnicodeDecodeError değil OpenCodeHata
                OpenCode(ikili=str(ikili)).oturumlar("/d")


class KotaSayiTest(unittest.TestCase):
    def test_inf_ve_bool_reddedilir(self):
        # #12d
        for v in (float("inf"), "inf", True, False, float("nan"), -1):
            self.assertIsNone(K._sayi(v), v)
        self.assertEqual(K._sayi("12.5"), 12.5)


# ------------------------------------------------------------------ doğruluk
class DurdurPenceresiTest(unittest.TestCase):
    def test_sinyal_bayraktan_once_gelirse_yoklamaya_girilmez(self):
        # #8b: SIGTERM döngü denetimiyle `_yoklamada = True` arasında gelirse 50 sn'lik getUpdates'e giriliyordu.
        from yonlendirici import ayar as A
        from yonlendirici.bot import Bot
        from test_yonlendirici import SahteOC

        class GecOlay(threading.Event):
            n = 0

            def is_set(self):
                GecOlay.n += 1
                return GecOlay.n > 1  # döngü denetimi geçer; sinyal hemen ardından gelmiş gibi

        class TG(SahteTG):
            yoklama = 0

            def guncellemeler(self, offset):
                TG.yoklama += 1
                return []
        with tempfile.TemporaryDirectory() as t:
            durum = A.Durum(Path(t) / "d.json")
            bot = Bot(TG(), SahteOC([]), dict(A.VARSAYILAN, dizinler=["/d"]), durum, uyku=lambda s: None)
            bot.dur_istegi = GecOlay()
            bot._sinyal_kur = lambda: None
            bot.calistir()
        self.assertEqual(TG.yoklama, 0)


class KomutAyristirmaTest(Ortam):
    def test_satir_sonuyla_ayrilan_komut(self):
        # #9b: telefonda "/yeni⏎metin" komut sayılmıyordu.
        self.bot.komut("/yeni\nmerhaba dünya", {"message_id": 9})
        sid, metin = self.oc.gonderilen[-1]
        self.assertEqual(sid, self.durum.v["asistan_sid"])
        self.assertEqual(metin.split("\n\n[Kullanıcı")[0], "merhaba dünya")


class AyarDogrulamaTest(unittest.TestCase):
    def test_dizinler_dize_ise_reddedilir(self):
        # #12b
        from yonlendirici import ayar as A
        with self.assertRaises(SystemExit):
            A.ayar_dogrula({"dizinler": "/tek/proje"})
        with self.assertRaises(SystemExit):
            A.ayar_dogrula({"dizinler": [3]})
        A.ayar_dogrula({"dizinler": ["/tek/proje"]})

    def test_bozuk_asistan_sid_reddedilir(self):
        # #12c (asistan kipine uyarlandı): bozuk tipte oturum kimliği yüklenip sonra çökertmesin.
        from yonlendirici import ayar as A
        for kotu in (12, 1.5, True, ["ses_x"]):
            with self.assertRaises(TypeError):
                A._durum_dogrula({"asistan_sid": kotu})
        A._durum_dogrula({"asistan_sid": "ses_x"})
        A._durum_dogrula({"asistan_sid": None})


class ArkaPlanTest(Ortam):
    def test_kota_ana_dongude_calismaz(self):
        # #13b (eski /durum yerine /kota): yavaş iş ana döngüyü bekletmesin
        isler = []
        self.bot.kota_metni = lambda: (isler.append(threading.current_thread().name), "kota")[1]
        self.bot.komut("/kota", {"message_id": 9})
        for t in list(self.bot.izleyiciler):
            t.join(2)
        self.assertEqual(len(isler), 1)
        self.assertNotEqual(isler[0], threading.main_thread().name)

    def test_yenile_ayni_anda_tek_is(self):
        # #13c: hızlı Yenile dokunuşları sınırsız iş parçacığı/agy süreci doğuruyordu.
        kapi, sayac = threading.Event(), []
        self.bot.kota_metni = lambda: (sayac.append(1), kapi.wait(2), "kota")[2]
        for _ in range(5):
            self.bot.geri_cagri({"id": "c", "data": "q|0|y", "from": {"id": 7},
                                 "message": {"message_id": 50, "chat": {"id": 42}}})
        kapi.set()
        for t in list(self.bot.izleyiciler):
            t.join(2)
        self.assertEqual(len(sayac), 1)
        self.bot.geri_cagri({"id": "c", "data": "q|0|y", "from": {"id": 7},
                             "message": {"message_id": 50, "chat": {"id": 42}}})
        for t in list(self.bot.izleyiciler):
            t.join(2)
        self.assertEqual(len(sayac), 2)  # bitince yeniden yenilenebilir


class DugmeSiniriTest(Ortam):
    def test_cok_modelli_saglayici_100_dugmeyi_asmaz(self):
        # #14b
        self.oc.MODELLER = [{"providerID": "p", "id": f"m{i}", "type": "chat"} for i in range(150)]
        self.bot.komut("/model", {"message_id": 9})
        m = self.tg.giden[-1]
        dokun(self.bot, veri_bul(m, "|0"), m["id"])
        _, metin, dugmeler = self.tg.duzenlenen[-1]
        self.assertLessEqual(sum(len(s) for s in dugmeler), 100)
        # 2026-12-20: kesilmez, sayfalanır (eskiden "+N model daha" ile 98'den sonrası menüde yoktu)
        self.assertIn("150 model", metin)
        self.assertIn("sayfa 1/", metin)
        self.assertNotIn("model daha", metin)


class JsoncTest(unittest.TestCase):
    def test_dize_icindeki_virgul_korunur(self):
        # #14d
        import json as J
        from yonlendirici.kota import _yorumsuz
        self.assertEqual(J.loads(_yorumsuz('{"a": "x,}", "b": [1, 2,], // y\n}')), {"a": "x,}", "b": [1, 2]})

# ------------------------------------------------------------------ kullanım (UX)
def bekle_kosul(kosul, sn=3.0):
    son = time.time() + sn
    while time.time() < son:
        if kosul():
            return True
        time.sleep(0.01)
    return kosul()


class UxOrtam(Ortam):
    def setUp(self):
        super().setUp()
        self._u = 0
        self.tg.dugme_kaldir = lambda chat, mid: None

    def mesaj(self, **alan):
        self._u += 1
        m = {"message_id": 1000 + self._u, "chat": {"id": 42, "type": "private"}, "from": {"id": 7}}
        m.update(alan)
        self.bot.isle({"update_id": self._u, "message": m})


class YetkiSureTest(UxOrtam):
    # #24
    def test_sure_ayristir(self):
        from yonlendirici.bot import sure_ayristir
        self.assertEqual(sure_ayristir("30dk"), 0.5)
        self.assertEqual(sure_ayristir("2 sa"), 2)
        self.assertEqual(sure_ayristir("1,5"), 1.5)
        for kotu in ("abc", "0", "-1", "", "inf"):
            self.assertIsNone(sure_ayristir(kotu), kotu)

    def test_sureli_yetki_ve_sinir(self):
        self.durum.v["asistan_sid"] = "ses_cat"
        self.bot.komut("/yetki 30dk", {"message_id": 9})
        soru = self.tg.giden[-1]
        self.assertIn("30 dk", soru["dugmeler"][0][0]["text"])
        dokun(self.bot, veri_bul(soru, "|v30"), soru["id"])
        kalan = self.bot.tam_yetki_bitis("ses_cat") - time.time()
        self.assertTrue(1700 < kalan <= 1800, kalan)
        self.bot.komut("/yetki 100", {"message_id": 10})
        soru = self.tg.giden[-1]
        dokun(self.bot, veri_bul(soru, "|v1440"), soru["id"])
        self.assertLessEqual(self.bot.tam_yetki_bitis("ses_cat") - time.time(), 24 * 3600)

    def test_gecersiz_arguman_kullanim_gosterir(self):
        self.durum.v["asistan_sid"] = "ses_cat"
        self.bot.komut("/yetki lütfen", {"message_id": 9})
        self.assertIn("düğmeyle", self.tg.giden[-1]["metin"])
        self.assertIsNone(self.bot.tam_yetki_bitis("ses_cat"))
        self.assertFalse(self.tg.giden[-1]["dugmeler"])

    def test_hepsini_kapat(self):
        self.bot.tam_yetki_ver("ses_cat")
        self.bot.tam_yetki_ver("ses_b")
        self.bot.komut("/yetki hepsini kapat", {"message_id": 9})
        self.assertEqual(self.bot._tam_yetkililer(), {})
        self.assertIn("2 sohbette", self.tg.giden[-1]["metin"])

    def test_rozetler(self):
        self.durum.v["asistan_sid"] = "ses_cat"
        self.bot.tam_yetki_ver("ses_cat")
        self.bot.komut("/aktif", {"message_id": 9})
        self.assertIn("🔓 Tam yetki", self.tg.giden[-1]["metin"])

    def test_otomatik_izin_bildiriminde_kapat_dugmesi(self):
        # #24 + #28: bildirimde bağlam ve tek dokunuşla acil kapatma
        self.bot.tam_yetki_ver("ses_cat")
        self.bot._izin_otomatik("ses_cat", {"id": "per_9", "action": "bash", "resources": ["make build"]}, 5)
        bildirim = self.tg.giden[-1]
        self.assertIn("make build", bildirim["metin"])
        dokun(self.bot, veri_bul(bildirim, "|k"), bildirim["id"])
        self.assertIsNone(self.bot.tam_yetki_bitis("ses_cat"))


class YetkiIzleyiciTest(UxOrtam):
    # #31: bot o oturumda yanıt beklemiyorken (OpenChamber'dan başlatılan iş) tam yetki etkisiz kalıyordu.
    def test_izleyicisiz_oturumun_izni_onaylanir(self):
        from yonlendirici import bot as B
        eski, B.YETKI_YOKLAMA_SN = B.YETKI_YOKLAMA_SN, 0.01
        try:
            self.oc.izin["ses_cat"] = [{"id": "per_x", "action": "edit", "patterns": ["src/a.py"]}]
            self.bot.tam_yetki_ver("ses_cat")
            self.assertTrue(bekle_kosul(lambda: ("ses_cat", "per_x", "once") in self.oc.izin_yanit))
            self.bot.tam_yetki_al("ses_cat")
        finally:
            B.YETKI_YOKLAMA_SN = eski


class EkVeServisMesajiTest(UxOrtam):
    # #26
    def test_servis_mesajina_yanit_verilmez(self):
        self.mesaj(pinned_message={"message_id": 3})
        self.assertEqual(self.tg.giden, [])

    def test_aciklamali_ekte_not_duser(self):
        self.durum.v["asistan_sid"] = "ses_cat"
        self.mesaj(photo=[{"file_id": "x"}], caption="şu ekrana bak")
        self.assertIn("Ek aktarılmadı", self.tg.giden[0]["metin"])
        self.assertIn("ek aktarılamadı", self.oc.gonderilen[-1][1])

    def test_aciklamasiz_ek_bilgilendirilir(self):
        self.mesaj(document={"file_id": "x"})
        self.assertIn("ekler aktarılmıyor", self.tg.giden[-1]["metin"])


class KomutKolayliklariTest(UxOrtam):
    # #27
    def test_komut_durdur_dugmesi(self):
        from yonlendirici import bot as B
        eski, B.KOMUT_DUR_GECIKME = B.KOMUT_DUR_GECIKME, 0.0

        def uzun(komut, dizin, sure, dur_istegi=None, **k):
            while not dur_istegi.is_set():
                time.sleep(0.01)
            return None, "(komut durduruldu)"
        self.bot.komut_calistir = uzun
        try:
            t = threading.Thread(target=self.bot._komutu_calistir,
                                 args=({"oturum": "ses_cat", "komut": "sleep 100", "dizin": "/tmp"}, 5))
            t.start()
            self.assertTrue(bekle_kosul(lambda: any("Komutu durdur" in str(g["dugmeler"]) for g in self.tg.giden)))
            m = next(g for g in self.tg.giden if "Komutu durdur" in str(g["dugmeler"]))
            self.assertTrue(bekle_kosul(lambda: self.durum.v["bekleyen"].get(veri_bul(m, "|s").split("|")[1], {})
                                        .get("mesaj_id")))
            dokun(self.bot, veri_bul(m, "|s"), m["id"])
            t.join(3)
            self.assertFalse(t.is_alive())
        finally:
            B.KOMUT_DUR_GECIKME = eski
        self.assertTrue(any("kullanıcı durdurdu" in g["metin"] for g in self.tg.giden + [
            {"metin": d[1]} for d in self.tg.duzenlenen]))

    def test_son_yanit(self):
        # #29
        self.durum.v["asistan_sid"] = "ses_cat"
        self.oc.msj["ses_cat"] = [{"id": "a1", "type": "assistant", "content": [{"type": "text", "text": "bitti"}]}]
        self.bot.komut("/son", {"message_id": 9})
        self.assertIn("bitti", self.tg.giden[-1]["metin"])


class EvrenParalelTest(unittest.TestCase):
    # #30: bir hesabın beklenmedik hatası diğerlerini düşürmemeli; hesaplar paralel okunur.
    def test_bir_hesap_hatasi_digerini_dusurmez(self):
        def ag(url, basliklar):
            if basliklar["Authorization"].endswith("k1"):
                raise RuntimeError("bozuk")
            return 200, {"daily_limit_tokens": 100, "daily_used_tokens": 25}
        kaynak = K.evren(ag=ag, hesaplar=["h1", "h2"], anahtar=lambda h: "k" + h[1], taban="http://x")
        self.assertIsNotNone(kaynak.pencereler[0].hata)
        self.assertEqual(kaynak.pencereler[1].yuzde, 25)


if __name__ == "__main__":
    unittest.main()
