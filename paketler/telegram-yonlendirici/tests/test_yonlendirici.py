import base64
import copy
import io
import json
import tempfile
import time
import unittest
import urllib.error
from pathlib import Path

from yonlendirici import ayar as A
from yonlendirici.adaylar import Aday, adaylari_topla, zamanlanmis_hedefler
from yonlendirici.bot import Bot, eslestirme_kodu_olustur
from yonlendirici.karar import YENI, KararHatasi, karar_ver, kisa_onay_mi
from yonlendirici.opencode import OpenCode, OpenCodeHata
from yonlendirici.telegram import Telegram, TelegramHata, bol, telegram_duz

SIMDI = 1_800_000_000_000
SAAT = 3600 * 1000


def oturum(sid, baslik, saat_once=1, durum="open", recap="özet", parent=None):
    return {"id": sid, "title": baslik, "parentID": parent,
            "time": {"created": SIMDI - 100 * SAAT, "updated": SIMDI},
            "metadata": {"openchamber": {"work": {"state": durum}, "turn": {"endedAt": SIMDI - saat_once * SAAT},
                                         "assist": {"recap": recap}}}}


class SahteOC:
    def __init__(self, oturumlar):
        self.liste = oturumlar
        self.gonderilen = []
        self.acilan = []
        self.msj = {}
        self.izin = {}
        self.izin_yanit = []
        self.karar_yaniti = None

    def oturumlar(self, dizin, sinir=40):
        return list(self.liste)

    def oturum(self, sid):
        for s in self.liste:
            if s["id"] == sid:
                return s
        raise OpenCodeHata("yok")

    def oturum_ac(self, dizin, model, ajan):
        s = oturum(f"ses_yeni{len(self.acilan)}", None)
        self.acilan.append((dizin, model, ajan))
        self.liste.insert(0, s)
        return s

    def baslik_ver(self, sid, baslik):
        self.oturum(sid)["title"] = baslik

    def gonder(self, sid, metin, mesaj_id=None):
        mid = f"msg_{len(self.gonderilen)}"
        self.gonderilen.append((sid, metin))
        # Oturum hemen yanıtlar: kullanıcı → asistan → idle (en yeniden eskiye saklanır)
        self.msj.setdefault(sid, [])
        self.msj[sid][:0] = [
            {"id": mid + "_idle", "type": "idle", "outcome": "succeeded"},
            {"id": mid + "_a", "type": "assistant", "content": [{"type": "reasoning", "text": "düşün"},
                                                                 {"type": "text", "text": f"yanıt: {metin}"}]},
            {"id": mid, "type": "user", "text": metin, "time": {"created": time.time() * 1000}},
        ]
        return {"id": mid}

    def mesajlar(self, sid, sinir=40, tur=None, sira="desc"):
        m = [x for x in self.msj.get(sid, []) if tur is None or x.get("type") == tur]
        return (m if sira == "desc" else list(reversed(m)))[:sinir]

    def mesaj_sayfasi(self, sid, sinir=100, imlec=None):
        """En yeniden eskiye sayfalar; imlec = sonraki sayfanın başlangıç sırası (gerçek API'de opak dize)."""
        m = self.msj.get(sid, [])
        bas = int(imlec or 0)
        sayfa = m[bas:bas + sinir]
        return sayfa, (str(bas + sinir) if bas + sinir < len(m) else None)

    def izinler(self, sid):
        return self.izin.get(sid, [])

    def izin_yanitla(self, sid, izin_id, karar):
        self.izin_yanit.append((sid, izin_id, karar))

    def formlar(self, sid):
        return []

    def karar(self, dizin, model, girdi, sorular):
        if self.karar_yaniti is None:
            raise OpenCodeHata("kota dolu")
        return self.karar_yaniti

    MODELLER = [
        {"providerID": "claude-agent", "id": "sonnet", "name": "Sonnet 5.5", "type": "chat", "enabled": True,
         "variants": [{"id": v} for v in ("low", "medium", "high", "xhigh", "max")]},
        {"providerID": "claude-agent", "id": "opus", "name": "Opus 5.5", "type": "chat", "enabled": True,
         "variants": [{"id": v} for v in ("low", "medium", "high", "xhigh", "max")]},
        {"providerID": "hesap1", "id": "deepseek-v4.1-flash", "name": "DeepSeek V4.1 Flash", "type": "chat", "enabled": True,
         "variants": [{"id": v} for v in ("low", "medium", "high")]},
        {"providerID": "opencode-go", "id": "step-5", "name": "Step 5", "type": "chat", "enabled": True, "variants": None},
    ]

    def modeller(self, dizin):
        return self.MODELLER

    def model_degistir(self, sid, ref):
        self.degisen = getattr(self, "degisen", []) + [(sid, dict(ref))]
        self.oturum(sid)["model"] = dict(ref)


class SahteTG:
    def __init__(self):
        self.giden = []
        self.duzenlenen = []
        self.cagrilar = []
        self.n = 100

    def cagir(self, yontem, **param):
        self.cagrilar.append((yontem, param))

    def gonder(self, chat_id, metin, yanitla=None, dugmeler=None):
        self.n += 1
        self.giden.append({"chat": chat_id, "metin": metin, "yanitla": yanitla, "dugmeler": dugmeler, "id": self.n})
        return [self.n]

    def duzenle(self, chat_id, mesaj_id, metin, dugmeler=None):
        self.duzenlenen.append((mesaj_id, metin, dugmeler))

    def cevapla(self, cid, metin=None):
        pass

    def yaziyor(self, chat_id):
        pass


def ayar(**ek):
    a = copy.deepcopy(A.VARSAYILAN)
    a["karar_zinciri"] = [{"tur": "evren", "model": "clef", "hesaplar": ["hesap1"]}]
    a["dizinler"] = ["/d"]  # varsayılan artık boş (kurulumda yazılır)
    a["telegram_notu"] = ""  # eski testler gönderilen metni olduğu gibi karşılaştırır
    a.update(ek)
    return a


def evren_sahte(secim, olas):
    def post(hesap, govde):
        post.govde = govde
        return {"answers": {"hedef": {"type": "choice", "choice": secim, "probabilities": olas}}}
    return post


ANAHTAR = lambda h: "k"  # noqa: E731


class KararTest(unittest.TestCase):
    def setUp(self):
        self.ad = [Aday("ses_a", "CatBoost", "panel", 1, "/d"), Aday("ses_b", "Midas", "api", 1, "/d")]

    def test_kisa_onay(self):
        for m in ["tamam", "Ok", "devam et", "evet!", "1", "👍", "teşekkürler", "b"]:
            self.assertTrue(kisa_onay_mi(m), m)
        for m in ["tamam ama önce testleri çalıştır", "yeni proje", "devam etmeden önce şunu açıkla"]:
            self.assertFalse(kisa_onay_mi(m), m)

    def test_kurallar_modelden_once(self):
        a = ayar()
        self.assertEqual(karar_ver("x", self.ad, "ses_a", a, yanit_oturumu="ses_b").kaynak, "yanıt")
        self.assertEqual(karar_ver("x", self.ad, "ses_a", a, kilitli=True).hedef, "ses_a")
        self.assertEqual(karar_ver("tamam", self.ad, "ses_b", a).hedef, "ses_b")
        self.assertEqual(karar_ver("selam", [], None, a).hedef, YENI)

    def test_kisa_onay_aktif_aday_degilse_modele_gider(self):
        k = karar_ver("tamam", self.ad, "ses_yok", ayar(), evren_post=evren_sahte("s1", {"s1": .9, "s2": .05, "yeni": .05}),
                      evren_anahtar=ANAHTAR)
        self.assertEqual(k.kaynak, "clef@hesap1")

    def test_model_karari_ve_durum_metni(self):
        post = evren_sahte("s2", {"s1": .1, "s2": .85, "yeni": .05})
        k = karar_ver("Midas API", self.ad, "ses_a", ayar(), evren_post=post, evren_anahtar=ANAHTAR)
        self.assertEqual((k.hedef, k.belirsiz), ("ses_b", False))
        self.assertAlmostEqual(k.olasiliklar["ses_a"], .1)
        self.assertIn("AKTİF SOHBET: s1", post.govde["state"])
        self.assertIn("yeni", post.govde["questions"]["hedef"]["criteria"])

    def test_esik_alti_belirsiz(self):
        k = karar_ver("x", self.ad, None, ayar(esik=0.6), evren_post=evren_sahte("yeni", {"s1": .3, "s2": .2, "yeni": .5}),
                      evren_anahtar=ANAHTAR)
        self.assertEqual((k.hedef, k.belirsiz), (YENI, True))

    def test_zincir_yedege_gecer(self):
        def bozuk(h, g):
            raise TimeoutError
        oc = SahteOC([])
        oc.karar_yaniti = {"answers": [{"type": "choice", "name": "hedef", "choice": "s1",
                                        "probabilities": [{"value": "s1", "probability": .8}, {"value": "yeni", "probability": .2}],
                                        "confidence": .8}]}
        a = ayar(karar_zinciri=[{"tur": "evren", "model": "clef", "hesaplar": ["hesap1", "hesap2"]},
                                {"tur": "opencode", "providerID": "opencode-go", "id": "jev-1.14"}])
        k = karar_ver("x", self.ad, None, a, oc=oc, evren_post=bozuk, evren_anahtar=ANAHTAR)
        self.assertEqual((k.hedef, k.kaynak), ("ses_a", "opencode-go/jev-1.14"))

    def test_hepsi_bozuksa_hata(self):
        def bozuk(h, g):
            raise TimeoutError
        with self.assertRaises(KararHatasi):
            karar_ver("x", self.ad, None, ayar(), evren_post=bozuk, evren_anahtar=ANAHTAR)

    def test_gecersiz_etiket_hata_sayilir(self):
        with self.assertRaises(KararHatasi):
            karar_ver("x", self.ad, None, ayar(), evren_post=evren_sahte("s9", {}), evren_anahtar=ANAHTAR)


class AdayTest(unittest.TestCase):
    def test_suzme(self):
        with tempfile.TemporaryDirectory() as t:
            kok = Path(t)
            ad = "path_" + base64.urlsafe_b64encode(b"/d").decode().rstrip("=")
            (kok / f"{ad}.json").write_text(json.dumps({"scheduledTasks": [
                {"enabled": True, "targetSessionId": "ses_zaman", "state": {"lastSessionId": "ses_zaman"}},
                {"enabled": False, "targetSessionId": "ses_kapali"}]}))
            self.assertEqual(zamanlanmis_hedefler("/d", kok), {"ses_zaman"})
            oc = SahteOC([oturum("ses_taze", "Taze", 2), oturum("ses_bayat", "Bayat", 100),
                          oturum("ses_bitti", "Bitti", 1, durum="done"), oturum("ses_zaman", "NVDA", 0.5),
                          oturum("ses_kapali", "Kapalı iş", 3), oturum("ses_gizli", "Gizli", 1),
                          oturum("ses_cocuk", "Alt", 1, parent="ses_taze"), oturum("ses_aktif", "Eski aktif", 500)])
            a = ayar(dizinler=["/d"], gizli_oturumlar=["ses_gizli"])
            ids = [x.id for x in adaylari_topla(oc, a, aktif="ses_aktif", simdi_ms=SIMDI, proje_kok=kok)]
            self.assertEqual(ids, ["ses_aktif", "ses_gizli"][:1] + ["ses_taze", "ses_kapali"])

    def test_ozet_yoksa_ilk_ve_son_istek(self):
        # Özetsiz oturumda tanım konuyu anlatan kullanıcı isteklerinden kurulur; asistanın ara cümleleri
        # ("21/21 test geçti") alakasız mesajları kelime benzerliğiyle çeker (canlı ölçümde %91 yanlış eşleşme).
        oc = SahteOC([oturum("ses_x", "X", 1, recap="")])
        oc.msj["ses_x"] = [{"type": "assistant", "content": [{"type": "text", "text": "21/21 test geçti"}]}] * 30 + [
            {"type": "user", "text": "eşiği 0.7 yap"},
            {"type": "assistant", "content": [{"type": "text", "text": "Panel hazır"}]},
            {"type": "user", "text": "Telegram botu kuralım"}]
        a = adaylari_topla(oc, ayar(dizinler=["/d"]), simdi_ms=SIMDI, proje_kok=Path("/yok"))
        self.assertIn("Telegram botu kuralım", a[0].tanim)
        self.assertIn("eşiği 0.7 yap", a[0].tanim)
        self.assertNotIn("test geçti", a[0].tanim)


class TelegramTest(unittest.TestCase):
    def test_markdown_duz_metne(self):
        # Telegram Markdown'ı işlemez: ** ` # | ham görünür. Düz metin, ayrımlar boş satırla.
        girdi = ("## Doğrulama\n**Kalın** ve `kod` metni, ses_ab_cd kimliği.\n- madde 1\n* madde 2\n\n"
                 "| Model | Durum |\n| --- | --- |\n| clef | çalışıyor |\n\n"
                 "```openui-lang\nroot = Stack([t])\n```\n\n```bash\nls  -l **x**\n```\n\n\n\nSon [bağlantı](https://x.y).")
        beklenen = ("Doğrulama\n\nKalın ve kod metni, ses_ab_cd kimliği.\n• madde 1\n• madde 2\n\n"
                    "Model · Durum\nclef · çalışıyor\n\n"
                    "(tablo/görsel OpenChamber'da)\n\nls  -l **x**\n\nSon bağlantı (https://x.y).")
        self.assertEqual(telegram_duz(girdi), beklenen)

    def test_bol(self):
        p = bol("a" * 9000)
        self.assertEqual([len(x) for x in p], [4000, 4000, 1000])
        self.assertEqual(bol(""), ["(boş yanıt)"])

    def test_token_hata_iletisine_girmez(self):
        tok = "123456:GIZLI_TOKEN"

        def acici(istek, timeout):
            raise urllib.error.HTTPError(istek.full_url, 401, "Unauthorized", {}, io.BytesIO(b'{"description":"Unauthorized"}'))
        with self.assertRaises(TelegramHata) as c:
            Telegram(tok, opener=acici).cagir("getMe")
        self.assertNotIn("GIZLI", str(c.exception))
        self.assertIn("401", str(c.exception))


class OpenCodeTest(unittest.TestCase):
    def test_hata_ve_sorgu(self):
        cagrilar = []

        def calistir(arglar, za):
            cagrilar.append(arglar)
            if "ses_yok" in arglar[1]:
                return 1, '{"_tag":"SessionNotFoundError","message":"Session not found"}', "HTTP 404"
            return 0, '{"data":[]}', ""
        oc = OpenCode(calistir=calistir)
        self.assertEqual(oc.oturumlar("/srv/x y"), [])
        self.assertIn("directory=%2Fsrv%2Fx+y", cagrilar[0][1])
        with self.assertRaises(OpenCodeHata) as c:
            oc.oturum("ses_yok")
        self.assertEqual(c.exception.etiket, "SessionNotFoundError")


class BotTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        A.AYAR_DIZINI = Path(self.tmp.name) / "ayar"
        self.durum = A.Durum(Path(self.tmp.name) / "durum.json")
        self.oc = SahteOC([oturum("ses_cat", "CatBoost panel", 1), oturum("ses_mid", "Midas", 2)])
        self.tg = SahteTG()
        self.ayar = ayar(dizinler=["/d"])
        self.bot = Bot(self.tg, self.oc, self.ayar, self.durum, uyku=lambda s: None, izleme_aralik=0)

    def tearDown(self):
        self.tmp.cleanup()

    def msj(self, metin, chat=42, kim=7, mid=1, yanit=None):
        m = {"message_id": mid, "chat": {"id": chat, "type": "private"}, "from": {"id": kim}, "text": metin}
        if yanit:
            m["reply_to_message"] = {"message_id": yanit}
        return {"update_id": mid, "message": m}

    def esle(self):
        kod = eslestirme_kodu_olustur(self.durum)
        self.bot.isle(self.msj(f"/start {kod}"))

    def bekle(self):
        for t in self.bot.izleyiciler:
            t.join(5)

    def test_eslestirme(self):
        kod = eslestirme_kodu_olustur(self.durum)
        self.bot.isle(self.msj("/start 000000" if kod != "000000" else "/start 111111"))
        self.assertIsNone(self.durum.v["chat_id"])
        self.assertEqual(self.tg.giden, [])  # yanlış koda yanıt yok
        self.bot.isle(self.msj(f"/start {kod}"))
        self.assertEqual((self.durum.v["chat_id"], self.durum.v["user_id"]), (42, 7))
        # kod bir kez kullanılır
        self.assertFalse(self.durum.yol.with_name("eslestirme.json").exists())

    def test_calisan_bot_sonradan_uretilen_kodu_gorur(self):
        # Servis çalışırken `python -m yonlendirici eslestir` başka süreçte kod üretir (diske yazar).
        kod = eslestirme_kodu_olustur(A.Durum(self.durum.yol))
        self.durum.kaydet()  # calistir() her güncellemede isle()'den önce offset'i kaydeder
        self.bot.isle(self.msj(f"/start {kod}"))
        self.assertEqual(self.durum.v["chat_id"], 42)

    def test_yabancilar_yok_sayilir(self):
        self.esle()
        n = len(self.tg.giden)
        self.bot.isle(self.msj("merhaba", chat=99, kim=99, mid=5))
        self.bot.isle(self.msj("merhaba", chat=42, kim=99, mid=6))
        self.assertEqual(len(self.tg.giden), n)
        self.assertEqual(self.oc.gonderilen, [])

    def test_yonlendirme_ve_yanit_aktarimi(self):
        self.esle()
        import yonlendirici.bot as B
        eski = B.karar_ver
        B.karar_ver = lambda *a, **k: eski(*a, **k, evren_post=evren_sahte("s2", {"s1": .05, "s2": .9, "yeni": .05}),
                                            evren_anahtar=ANAHTAR)
        try:
            self.bot.isle(self.msj("Midas için üçüncü yol?", mid=10))
            self.bekle()
        finally:
            B.karar_ver = eski
        self.assertEqual(self.oc.gonderilen, [("ses_mid", "Midas için üçüncü yol?")])
        self.assertEqual(self.durum.v["aktif"], "ses_mid")
        metinler = [g["metin"] for g in self.tg.giden]
        self.assertTrue(any(m.startswith("→ Midas · clef@hesap1 %90") for m in metinler), metinler)
        self.assertTrue(any("💬 Midas" in m and "yanıt: Midas için üçüncü yol?" in m and "düşün" not in m for m in metinler))
        # kısa onay modele sorulmadan aktif oturuma gider
        self.bot.isle(self.msj("tamam", mid=11))
        self.bekle()
        self.assertEqual(self.oc.gonderilen[-1], ("ses_mid", "tamam"))
        # bot mesajına "yanıtla" → o oturum
        cat_mesaj = 500
        self.durum.esle([cat_mesaj], "ses_cat")
        self.bot.isle(self.msj("şunu da ekle", mid=12, yanit=cat_mesaj))
        self.bekle()
        self.assertEqual(self.oc.gonderilen[-1], ("ses_cat", "şunu da ekle"))

    def test_telegram_notu_ve_duz_yanit(self):
        # Oturuma "Telegram'dan geliyor, kısa yaz" notu eklenir; yanıt Telegram'a düz metin olarak gider;
        # not, aday tanımına (karar modeline) karışmaz.
        from yonlendirici.adaylar import tanim_olustur
        self.ayar["telegram_notu"] = A.VARSAYILAN["telegram_notu"]
        self.assertTrue(self.ayar["telegram_notu"])
        self.esle()
        self.bot.isle(self.msj("/yeni **özet** ver", mid=60))
        self.bekle()
        sid, giden = self.oc.gonderilen[-1]
        self.assertTrue(giden.startswith("**özet** ver"))
        self.assertIn(self.ayar["telegram_notu"].strip(), giden)
        yanit = [g["metin"] for g in self.tg.giden if g["metin"].startswith("💬")][-1]
        self.assertIn("yanıt: özet ver", yanit)  # SahteOC metni geri yansıtır; ** temizlenmiş olmalı
        self.assertNotIn("**", yanit.split("\n\n", 1)[1])  # ilk satır başlık: kullanıcının kendi metni
        self.oc.oturum(sid)["metadata"] = {}
        self.assertEqual(tanim_olustur(self.oc, self.oc.oturum(sid)), "Konu: **özet** ver")

    def test_belirsizde_sorar_ve_secimi_uygular(self):
        self.esle()
        import yonlendirici.bot as B
        eski = B.karar_ver
        B.karar_ver = lambda *a, **k: eski(*a, **k, evren_post=evren_sahte("s1", {"s1": .45, "s2": .35, "yeni": .2}),
                                            evren_anahtar=ANAHTAR)
        try:
            self.bot.isle(self.msj("şu paneli bir daha bak", mid=20))
        finally:
            B.karar_ver = eski
        self.assertEqual(self.oc.gonderilen, [])
        soru = self.tg.giden[-1]
        self.assertIn("Emin değilim", soru["metin"])
        yeni_dugme = [d for sat in soru["dugmeler"] for d in sat if "Yeni" in d["text"]][0]
        self.bot.isle({"update_id": 21, "callback_query": {"id": "c", "from": {"id": 7}, "data": yeni_dugme["callback_data"],
                                                           "message": {"message_id": soru["id"], "chat": {"id": 42}}}})
        self.bekle()
        self.assertEqual(len(self.oc.acilan), 1)
        self.assertEqual(self.oc.acilan[0][1], self.ayar["yeni_model"])
        self.assertEqual(self.oc.gonderilen[-1][1], "şu paneli bir daha bak")
        # aynı düğmeye ikinci basış bir şey yapmaz
        self.bot.isle({"update_id": 22, "callback_query": {"id": "c2", "from": {"id": 7}, "data": yeni_dugme["callback_data"],
                                                           "message": {"message_id": soru["id"], "chat": {"id": 42}}}})
        self.assertEqual(len(self.oc.acilan), 1)

    def test_karar_modeli_yoksa_dugmeyle_sorar(self):
        self.esle()
        import yonlendirici.bot as B
        eski = B.karar_ver

        def bozuk(h, g):
            raise TimeoutError
        B.karar_ver = lambda *a, **k: eski(*a, **k, evren_post=bozuk, evren_anahtar=ANAHTAR)
        try:
            self.bot.isle(self.msj("bir şey", mid=30))
        finally:
            B.karar_ver = eski
        self.assertIn("ulaşılamadı", self.tg.giden[-1]["metin"])
        self.assertEqual(self.oc.gonderilen, [])

    def test_yeni_komutu(self):
        self.esle()
        self.bot.isle(self.msj("/yeni sulama hatırlatıcısı yapalım", mid=40))
        self.bekle()
        self.assertEqual(self.oc.gonderilen[-1], ("ses_yeni0", "sulama hatırlatıcısı yapalım"))
        # API ile açılan oturum başlıksız kalıyor (canlı uçtan uca ölçüm): ilk mesajdan başlık verilir
        self.assertEqual(self.oc.oturum("ses_yeni0")["title"], "sulama hatırlatıcısı yapalım")
        self.bot.isle(self.msj("/yeni", mid=41))
        self.bot.isle(self.msj("ikinci konu", mid=42))
        self.bekle()
        self.assertEqual(self.oc.gonderilen[-1], ("ses_yeni1", "ikinci konu"))

    def test_izin_dugmeleri(self):
        self.esle()
        self.oc.izin["ses_cat"] = [{"id": "per_1", "action": "bash", "resources": ["rm -rf build"]}]
        self.durum.esle([600], "ses_cat")
        self.bot.isle(self.msj("derle", mid=50, yanit=600))
        self.bekle()
        izin = [g for g in self.tg.giden if g["metin"].startswith("🔐")][0]
        self.assertIn("rm -rf build", izin["metin"])
        red = izin["dugmeler"][0][2]["callback_data"]
        self.bot.isle({"update_id": 51, "callback_query": {"id": "c", "from": {"id": 7}, "data": red,
                                                           "message": {"message_id": izin["id"], "chat": {"id": 42}}}})
        self.assertEqual(self.oc.izin_yanit, [("ses_cat", "per_1", "reject")])

    # ---------------- model ve efor seçimi ----------------
    def dokun(self, gonderilen, metin_parcasi, uid=60):
        """Gönderilen ya da düzenlenen mesajdaki, metninde `metin_parcasi` geçen düğmeye basar."""
        dugmeler = gonderilen["dugmeler"]
        d = [x for sat in dugmeler for x in sat if metin_parcasi in x["text"]]
        self.assertTrue(d, f"düğme yok: {metin_parcasi} / {[x['text'] for s in dugmeler for x in s]}")
        self.bot.isle({"update_id": uid, "callback_query": {"id": "c", "from": {"id": 7}, "data": d[0]["callback_data"],
                                                            "message": {"message_id": gonderilen["id"], "chat": {"id": 42}}}})

    def son_dugmeli(self):
        """En son gönderilen ya da düğmeyle düzenlenen mesaj (id + düğmeler)."""
        if self.tg.duzenlenen and len(self.tg.duzenlenen[-1]) > 2 and self.tg.duzenlenen[-1][2]:
            mid, metin, d = self.tg.duzenlenen[-1]
            return {"id": mid, "metin": metin, "dugmeler": d}
        return self.tg.giden[-1]

    def test_komut_menusu_kaydedilir(self):
        from yonlendirici.bot import komutlari_kaydet
        komutlari_kaydet(self.tg)
        yontem, param = self.tg.cagrilar[-1]
        self.assertEqual(yontem, "setMyCommands")
        adlar = [c["command"] for c in param["commands"]]
        for ad in ("yeni", "liste", "model", "efor", "aktif", "kilit", "serbest", "durum"):
            self.assertIn(ad, adlar)

    def test_model_dugmelerle_secilir_sonra_efor(self):
        self.esle()
        self.oc.oturum("ses_cat")["model"] = {"providerID": "claude-agent", "id": "sonnet", "variant": "default"}
        self.bot.aktif_ayarla("ses_cat")
        self.bot.isle(self.msj("/model", mid=70))
        ilk = self.tg.giden[-1]
        self.assertIn("claude-agent/sonnet", ilk["metin"])
        self.dokun(ilk, "hesap1", 71)
        self.dokun(self.son_dugmeli(), "DeepSeek", 72)
        self.assertEqual(self.oc.degisen[-1], ("ses_cat", {"providerID": "hesap1", "id": "deepseek-v4.1-flash"}))
        efor = self.son_dugmeli()
        self.assertEqual([x["text"] for s in efor["dugmeler"][:-1] for x in s], ["low", "medium", "high"])
        self.assertEqual([x["text"] for x in efor["dugmeler"][-1]], ["Varsayılan", "✖ Kapat"])
        self.dokun(efor, "high", 73)
        self.assertEqual(self.oc.degisen[-1],
                         ("ses_cat", {"providerID": "hesap1", "id": "deepseek-v4.1-flash", "variant": "high"}))

    def test_model_ve_efor_metinle(self):
        self.esle()
        self.oc.oturum("ses_cat")["model"] = {"providerID": "claude-agent", "id": "sonnet"}
        self.bot.aktif_ayarla("ses_cat")
        self.bot.isle(self.msj("/model claude-agent/opus max", mid=80))
        self.assertEqual(self.oc.degisen[-1], ("ses_cat", {"providerID": "claude-agent", "id": "opus", "variant": "max"}))
        self.bot.isle(self.msj("/efor low", mid=81))
        self.assertEqual(self.oc.degisen[-1], ("ses_cat", {"providerID": "claude-agent", "id": "opus", "variant": "low"}))
        # geçersiz efor ve model: değişiklik yok, uyarı var
        n = len(self.oc.degisen)
        self.bot.isle(self.msj("/efor ultra", mid=82))
        self.assertIn("low, medium, high, xhigh, max", self.tg.giden[-1]["metin"])
        self.bot.isle(self.msj("/model yok/boyle-model", mid=83))
        self.assertIn("bulunamadı", self.tg.giden[-1]["metin"])
        self.assertEqual(len(self.oc.degisen), n)
        # tanınan komut oturuma metin olarak gitmez
        self.assertEqual(self.oc.gonderilen, [])

    def test_efor_dugmeleri_ve_efor_yok(self):
        self.esle()
        self.oc.oturum("ses_cat")["model"] = {"providerID": "opencode-go", "id": "step-5"}
        self.bot.aktif_ayarla("ses_cat")
        self.bot.isle(self.msj("/efor", mid=90))
        self.assertIn("efor seçeneği yok", self.tg.giden[-1]["metin"])
        self.oc.oturum("ses_cat")["model"] = {"providerID": "claude-agent", "id": "sonnet", "variant": "high"}
        self.bot.isle(self.msj("/efor", mid=91))
        self.dokun(self.tg.giden[-1], "xhigh", 92)
        self.assertEqual(self.oc.degisen[-1], ("ses_cat", {"providerID": "claude-agent", "id": "sonnet", "variant": "xhigh"}))

    def test_yeni_sohbet_icin_model_secimi(self):
        self.esle()
        self.bot.isle(self.msj("/yeni", mid=100))
        self.bot.isle(self.msj("/model claude-agent/opus high", mid=101))
        self.assertIn("yeni sohbet", self.tg.giden[-1]["metin"].lower())
        self.assertEqual(getattr(self.oc, "degisen", []), [])
        self.bot.isle(self.msj("sulama hatırlatıcısı", mid=102))
        self.bekle()
        self.assertEqual(self.oc.acilan[-1][1], {"providerID": "claude-agent", "id": "opus", "variant": "high"})
        # seçim tek kullanımlık: sonraki yeni sohbet ayardaki varsayılanla açılır
        self.bot.isle(self.msj("/yeni ikinci", mid=103))
        self.bekle()
        self.assertEqual(self.oc.acilan[-1][1], self.ayar["yeni_model"])

    def test_aktif_model_ve_efor_gosterir(self):
        self.esle()
        self.oc.oturum("ses_cat")["model"] = {"providerID": "claude-agent", "id": "sonnet", "variant": "xhigh"}
        self.bot.aktif_ayarla("ses_cat")
        self.bot.isle(self.msj("/aktif", mid=110))
        self.assertIn("claude-agent/sonnet · efor: xhigh", self.tg.giden[-1]["metin"])

    def test_tur_sonu_kuyruktaki_mesaj(self):
        # Bizim mesajımız önceki tur sürerken kuyruğa girdi: önceki turun idle'ı bizden ÖNCE olmalı, sayılmamalı.
        msj = [
            {"id": "i2", "type": "idle", "outcome": "succeeded"},
            {"id": "a2", "type": "assistant", "content": [{"type": "text", "text": "bizim yanıt"}]},
            {"id": "biz", "type": "user", "text": "soru"},
            {"id": "i1", "type": "idle", "outcome": "succeeded"},
            {"id": "a1", "type": "assistant", "content": [{"type": "text", "text": "eski yanıt"}]},
        ]
        self.assertEqual(self.bot._tur_sonu(msj, "biz", "soru", 0), ("bizim yanıt", "succeeded", "a2"))
        self.assertIsNone(self.bot._tur_sonu(msj[1:], "biz", "soru", 0))
        self.assertIsNone(self.bot._tur_sonu(msj, "baska", "başka metin", 0))


if __name__ == "__main__":
    unittest.main()
