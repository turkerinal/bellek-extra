"""İkinci (bağımsız) denetimin bulguları (2026-12-05). Her test düzeltmeden önce başarısız oldu."""

import http.client
import io
import json
import os
import tempfile
import time
import unittest
from pathlib import Path

from test_denetim import Ortam, SessizOC
from test_yonlendirici import SahteOC, SahteTG, oturum

from yonlendirici import ayar as A
from yonlendirici.bot import Bot, eslestirme_kodu_olustur, servis_birimi
from yonlendirici.karar import YENI, Karar, evren_hesaplari
from yonlendirici.opencode import OpenCode, OpenCodeHata
from yonlendirici.telegram import Telegram, TelegramHata


class BozukTG(SahteTG):
    """İlk `bozuk` gönderimde ağ hatası verir."""

    def __init__(self, bozuk=1):
        super().__init__()
        self.bozuk = bozuk

    def gonder(self, chat_id, metin, yanitla=None, dugmeler=None):
        if self.bozuk > 0:
            self.bozuk -= 1
            raise TelegramHata("sendMessage: ağ hatası (URLError)")
        return super().gonder(chat_id, metin, yanitla, dugmeler)


def bekle(bot, sn=5):
    for t in bot.izleyiciler:
        t.join(sn)


class YanitKaybiTest(Ortam):
    def test_durum_mesaji_gitmese_de_yanit_izlenir(self):
        # Bulgu 1: oturuma giden mesajın "→ başlık" iletisi Telegram'a gidemezse izleme hiç başlamıyordu.
        self.tg = BozukTG()
        self.bot = self.yeni_bot()
        self.bot.teslim("ses_cat", "iş", 5, Karar("ses_cat", 1.0, "kilit"))
        self.assertEqual(len(self.durum.v.get("izlenen") or {}), 1)
        self.oc.yanitla("ses_cat", 1, "Bitti.")
        bekle(self.bot)
        self.assertEqual(len(self.yanitlar()), 1, self.tg.giden)

    def test_izleme_beklenmedik_hatada_olmez(self):
        # Bulgu 3: izinler None dönerse (rc=0, boş çıktı) TypeError iş parçacığını sessizce öldürüyordu.
        sayac = {"n": 0}
        asil = self.oc.izinler

        def bazen_bos(sid):
            sayac["n"] += 1
            return None if sayac["n"] <= 3 else asil(sid)
        self.oc.izinler = bazen_bos
        self.bot.teslim("ses_cat", "iş", 5, Karar("ses_cat", 1.0, "kilit"))
        time.sleep(0.1)
        self.oc.yanitla("ses_cat", 1, "Bitti.")
        bekle(self.bot)
        self.assertEqual(len(self.yanitlar()), 1, self.tg.giden)

    def test_izin_bir_kez_sorulur(self):
        # Bulgu 8: aynı oturumu izleyen iki iş parçacığı aynı izni iki kez soruyordu.
        self.bot.teslim("ses_cat", "bir", 5, Karar("ses_cat", 1.0, "kilit"))
        self.bot.teslim("ses_cat", "iki", 6, Karar("ses_cat", 1.0, "kilit"))
        self.oc.izin["ses_cat"] = [{"id": "per_1", "action": "bash", "resources": ["ls"]}]
        time.sleep(0.2)
        self.oc.izin["ses_cat"] = []
        self.oc.yanitla("ses_cat", 1, "Bitti.")
        bekle(self.bot)
        self.assertEqual(sum("🔐" in g["metin"] for g in self.tg.giden), 1, self.tg.giden)


class IzinTekrarTest(Ortam):
    def test_izin_iletisi_gidemezse_yeniden_sorulur(self):
        # Bir kez işaretlenen izin, Telegram hatası yüzünden hiç sorulmamış kalmasın (oturum izin bekler, takılır).
        self.tg = BozukTG(bozuk=0)
        self.bot = self.yeni_bot()
        self.bot.teslim("ses_cat", "iş", 5, Karar("ses_cat", 1.0, "kilit"))
        self.tg.bozuk = 1
        self.oc.izin["ses_cat"] = [{"id": "per_9", "action": "bash"}]
        time.sleep(0.3)
        self.oc.izin["ses_cat"] = []
        self.oc.yanitla("ses_cat", 1, "Bitti.")
        bekle(self.bot)
        self.assertEqual(sum("🔐" in g["metin"] for g in self.tg.giden), 1, self.tg.giden)


class YonlendirmeTest(Ortam):
    oc_sinifi = SahteOC

    def setUp(self):
        super().setUp()
        self.oc.liste.append(oturum("ses_b", "Başka iş", 1))

    def test_kilit_yanitla_ile_kaymaz(self):
        # Bulgu 4: kilit A'dayken B'nin mesajına "Yanıtla" ile yazınca sonraki her mesaj B'ye gidiyordu.
        self.durum.v.update(aktif="ses_cat", kilitli=True)
        self.bot.yonlendir("B'ye yanıt", 5, yanit_oturumu="ses_b")
        self.bot.yonlendir("düz mesaj", 6)
        self.assertEqual([g[0] for g in self.oc.gonderilen], ["ses_b", "ses_cat"])

    def test_yeni_bekliyorken_yanitla_yeni_dusmez(self):
        # Bulgu 9: /yeni bekliyorken "Yanıtla" ile yazılınca /yeni sessizce siliniyordu.
        self.durum.v["sonraki_yeni"] = True
        self.bot.yonlendir("yanıt", 5, yanit_oturumu="ses_b")
        self.assertEqual(self.oc.gonderilen[0][0], "ses_b")
        self.assertTrue(self.durum.v.get("sonraki_yeni"))

    def test_opencode_kapaliyken_yeni_ve_model_secimi_korunur(self):
        # Bulgu 5: oturum açılamazsa /model seçimi ve /yeni bayrağı tüketiliyor, kullanıcı genel hata görüyordu.
        self.durum.v.update(sonraki_yeni=True, sonraki_model={"providerID": "p", "id": "m"})

        def bozuk(*a):
            raise OpenCodeHata("bağlantı reddedildi")
        self.oc.oturum_ac = bozuk
        self.bot.yonlendir("yeni iş", 5)
        self.assertTrue(self.durum.v.get("sonraki_yeni"))
        self.assertEqual(self.durum.v.get("sonraki_model"), {"providerID": "p", "id": "m"})
        self.assertIn("gönderilmedi", self.tg.giden[-1]["metin"])

    def test_opencode_kapaliyken_aday_toplama_net_iletilir(self):
        def bozuk(*a, **k):
            raise OpenCodeHata("bağlantı reddedildi")
        self.oc.oturumlar = bozuk
        self.bot.yonlendir("merhaba", 5)
        self.assertIn("OpenCode", self.tg.giden[-1]["metin"])
        self.assertEqual(self.oc.gonderilen, [])


class GeriCagriTest(Ortam):
    oc_sinifi = SahteOC

    def setUp(self):
        super().setUp()
        self.cevaplar = []
        self.tg.cevapla = lambda cid, metin=None: self.cevaplar.append(metin)

    def cq(self, veri):
        return {"id": "c1", "data": veri, "from": {"id": 7}, "message": {"message_id": 50, "chat": {"id": 42}}}

    def test_tur_uyusmazsa_kayit_silinmez(self):
        # Bulgu 10: callback türü kaydın türüyle karşılaştırılmıyordu.
        bid = self.bot.bekleyen_ekle({"tur": "izin", "oturum": "ses_cat", "izin": "per_1", "metin": "m"})
        self.bot.geri_cagri(self.cq(f"k|{bid}|0"))
        self.assertIn(bid, self.durum.v["bekleyen"])
        self.assertEqual(len(self.cevaplar), 1)

    def test_gecersiz_sira_hata_firlatmaz(self):
        bid = self.bot.bekleyen_ekle({"tur": "karar", "metin": "m", "mid": 5, "secenekler": ["ses_cat"]})
        self.bot.geri_cagri(self.cq(f"k|{bid}|9"))
        self.bot.geri_cagri(self.cq(f"k|{bid}|abc"))
        self.assertIn(bid, self.durum.v["bekleyen"])
        self.assertEqual(len(self.cevaplar), 2)
        self.assertEqual(self.oc.gonderilen, [])


class EslestirmeTest2(Ortam):
    def mesaj(self, kim, metin):
        self.bot.isle({"update_id": 1, "message": {"message_id": 1, "chat": {"id": kim, "type": "private"},
                                                   "from": {"id": kim}, "text": metin}})

    def setUp(self):
        super().setUp()
        self.durum.v.update(chat_id=None, user_id=None)
        self.kod = eslestirme_kodu_olustur(self.durum)
        self.yanlis = "000000" if self.kod != "000000" else "111111"

    def test_yabanci_kodu_iptal_ettiremez(self):
        # Bulgu 12: bot adını bilen herkes 5 yanlış denemeyle sahibin kodunu iptal ettirebiliyordu.
        for _ in range(5):
            self.mesaj(99, f"/start {self.yanlis}")
        self.mesaj(42, f"/start {self.kod}")
        self.assertEqual(self.durum.v["chat_id"], 42)

    def test_bes_yanlistan_sonra_ayni_gonderen_dogruyla_da_giremez(self):
        for _ in range(5):
            self.mesaj(99, f"/start {self.yanlis}")
        self.mesaj(99, f"/start {self.kod}")
        self.assertIsNone(self.durum.v["chat_id"])

    def test_toplam_deneme_siniri(self):
        # Çok hesaplı kaba kuvvete karşı toplam sınır: 20 yanlıştan sonra kod iptal.
        for kim in range(100, 104):
            for _ in range(5):
                self.mesaj(kim, f"/start {self.yanlis}")
        self.mesaj(42, f"/start {self.kod}")
        self.assertIsNone(self.durum.v["chat_id"])


class AgTest(unittest.TestCase):
    def test_eksik_okuma_telegramhata_olur(self):
        # Bulgu 2: IncompleteRead (OSError değil) ve 200 ile gelen HTML yakalanmıyor, ana döngü düşüyordu.
        def kopuk(istek, timeout):
            raise http.client.IncompleteRead(b"")
        with self.assertRaises(TelegramHata):
            Telegram("1:x", opener=kopuk).cagir("getMe")

        class Html(io.BytesIO):
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False
        with self.assertRaises(TelegramHata):
            Telegram("1:x", opener=lambda istek, timeout: Html(b"<html>proxy</html>")).cagir("getMe")

    def test_token_hata_iletisine_ve_gunluge_dusmez(self):
        # Bulgu 6: InvalidURL iletisi URL'yi, yani token'ı içeriyordu.
        def gecersiz(istek, timeout):
            raise http.client.InvalidURL("URL can't contain control characters. '/bot123:AB CD/getMe'")
        with self.assertRaises(TelegramHata) as c:
            Telegram("123:AB CD", opener=gecersiz).cagir("getMe")
        self.assertNotIn("AB CD", str(c.exception))

    def test_ana_dongu_beklenmedik_hatada_dusmez(self):
        durum = A.Durum(Path(tempfile.mkdtemp()) / "d.json")
        durum.v.update(chat_id=None)

        class TG(SahteTG):
            n = 0

            def guncellemeler(self, offset):
                TG.n += 1
                if TG.n == 1:
                    raise RuntimeError("beklenmedik")
                bot.dur_istegi.set()
                return []
        bot = Bot(TG(), SahteOC([]), dict(A.VARSAYILAN, dizinler=["/d"]), durum, uyku=lambda s: None)
        bot.calistir()
        self.assertEqual(TG.n, 2)


class AyarTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.eski = A.AYAR_DIZINI
        A.AYAR_DIZINI = Path(self.tmp.name)

    def tearDown(self):
        A.AYAR_DIZINI = self.eski
        self.tmp.cleanup()

    def test_bozuk_token_reddedilir(self):
        p = A.AYAR_DIZINI / "token"
        p.write_text("123:AB CD\n")
        os.chmod(p, 0o600)
        with self.assertRaises(ValueError) as c:
            A.token_oku()
        self.assertNotIn("AB CD", str(c.exception))
        p.write_text("123456789:AAHf3k9_-abcdefghijklmnopqrstuvwxyz\n")
        self.assertTrue(A.token_oku().startswith("123456789:"))

    def test_bozuk_durum_dosyasi_servisi_durdurmaz(self):
        # Bulgu 11: bozuk durum.json başlangıçta çöküyor, 5 yeniden başlatmadan sonra birim "failed" kalıyordu.
        yol = Path(self.tmp.name) / "durum.json"
        yol.write_text("{bozuk")
        d = A.Durum(yol)
        self.assertIsNone(d.v["chat_id"])
        self.assertTrue(list(Path(self.tmp.name).glob("durum.json.bozuk-*")))


class OpenCodeTest2(unittest.TestCase):
    def test_ikili_yoksa_opencodehata(self):
        # Bulgu 3: opencode bulunamazsa FileNotFoundError, OpenCodeHata'ya çevrilmiyordu.
        with self.assertRaises(OpenCodeHata):
            OpenCode(ikili="/yok/opencode-yok").api("get", "/api/session")

    def test_hata_iletisinde_parola_maskelenir(self):
        # Bulgu 16: stderr'in ilk 200 karakteri Telegram'a gidiyordu; adresteki parola sızabilirdi.
        oc = OpenCode(calistir=lambda a, z: (1, "", "connect failed: http://kullanici:gizli123@127.0.0.1:4096/api"))
        with self.assertRaises(OpenCodeHata) as c:
            oc.api("get", "/api/session")
        self.assertNotIn("gizli123", str(c.exception))


class PaketTest2(unittest.TestCase):
    def test_servis_opencode_yolunu_ve_bosluklu_yolu_tasir(self):
        # Bulgu 7 ve 14: sabit PATH opencode'u bulamayabilir; boşluklu yol ExecStart'ı bozar.
        b = servis_birimi("/opt/a b", "/opt/py env/bin/python3", hata_bildir=False, opencode="/srv/k/.opencode/bin/opencode")
        self.assertIn("PATH=/srv/k/.opencode/bin:", b)
        self.assertIn('ExecStart="/opt/py env/bin/python3" -m yonlendirici calistir', b)
        self.assertIn("WorkingDirectory=/opt/a b\n", b)

    def test_evren_hesabi_yalniz_taban_sunucusuyla(self):
        # Bulgu 15: adresinde "evren-llmapi" geçen her sağlayıcının anahtarı evren_base'e gidebiliyordu.
        with tempfile.TemporaryDirectory() as t:
            p = Path(t) / "opencode.json"
            p.write_text(json.dumps({"providers": {
                "dogru": {"settings": {"baseURL": "https://evren-llmapi.ssyz.org.tr/v1"}},
                "vekil": {"settings": {"baseURL": "https://vekil.example/evren-llmapi/v1"}}}}))
            self.assertEqual(evren_hesaplari(p, taban="https://evren-llmapi.ssyz.org.tr/v1"), ["dogru"])


if __name__ == "__main__":
    unittest.main()
