import copy
import io
import tempfile
import time
import unittest
import urllib.error
from pathlib import Path

import gecici
from yonlendirici import ayar as A
from yonlendirici.bot import Bot, eslestirme_kodu_olustur
from yonlendirici.karar import Karar
from yonlendirici.opencode import OpenCode, OpenCodeHata
from yonlendirici.telegram import Telegram, TelegramHata, bol, telegram_duz

SIMDI = 1_800_000_000_000
SAAT = 3600 * 1000


gecici.kur()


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

    def oturumlar(self, dizin, sinir=40):
        return list(self.liste)

    def calisanlar(self):
        return set(getattr(self, "calisan", set()))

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

    def bekleyen_formlar(self, dizinler):
        return []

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
    a["dizinler"] = ["/d"]  # varsayılan artık boş (kurulumda yazılır)
    a.update(ek)
    return a


class TelegramTest(unittest.TestCase):
    def test_markdown_duz_metne(self):
        # Telegram Markdown'ı işlemez: ** ` # | ham görünür. Düz metin, ayrımlar boş satırla.
        girdi = ("## Doğrulama\n**Kalın** ve `kod` metni, ses_ab_cd kimliği.\n- madde 1\n* madde 2\n\n"
                 "| Model | Durum |\n| --- | --- |\n| model-a | çalışıyor |\n\n"
                 "```openui-lang\nroot = Stack([t])\n```\n\n```bash\nls  -l **x**\n```\n\n\n\nSon [bağlantı](https://x.y).")
        beklenen = ("Doğrulama\n\nKalın ve kod metni, ses_ab_cd kimliği.\n• madde 1\n• madde 2\n\n"
                    "Model · Durum\nmodel-a · çalışıyor\n\n"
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
        self.bot.isle(self.msj("/start 000000" if kod != "000000" else "/start 111111", mid=1))
        self.assertIsNone(self.durum.v["chat_id"])
        self.assertEqual(self.tg.giden, [])  # yanlış koda yanıt yok
        self.bot.isle(self.msj(f"/start {kod}", mid=2))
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
        # Her mesaj asistan oturumuna gider; yanıt (düşünme parçası olmadan) mesaja yanıt olarak gelir.
        self.esle()
        self.bot.isle(self.msj("Midas için üçüncü yol?", mid=10))
        self.bekle()
        asid = self.durum.v["asistan_sid"]
        self.assertEqual(self.oc.gonderilen, [(asid, "Midas için üçüncü yol?")])
        yanit = [g for g in self.tg.giden if "yanıt: Midas için üçüncü yol?" in g["metin"]]
        self.assertEqual(len(yanit), 1, self.tg.giden)
        self.assertNotIn("düşün", yanit[0]["metin"])
        self.assertEqual(yanit[0]["yanitla"], 10)
        # ikinci mesaj aynı oturuma; iş oturumunun iletisine "yanıtla" → asistana, hangi oturum olduğu notuyla
        self.bot.isle(self.msj("tamam", mid=11))
        self.bekle()
        self.assertEqual(self.oc.gonderilen[-1], (asid, "tamam"))
        self.durum.esle([500], "ses_cat")
        self.bot.isle(self.msj("şunu da ekle", mid=12, yanit=500))
        self.bekle()
        hedef, metin = self.oc.gonderilen[-1]
        self.assertEqual(hedef, asid)
        self.assertTrue(metin.startswith("şunu da ekle"))
        self.assertIn("CatBoost panel", metin)
        self.assertEqual(len(self.oc.acilan), 1)

    def test_duz_yanit(self):
        # Yanıt Telegram'a düz metin olarak gider (Markdown temizlenir); kullanıcının metni oturuma olduğu gibi gider.
        self.esle()
        self.bot.isle(self.msj("**özet** ver", mid=60))
        self.bekle()
        sid, giden = self.oc.gonderilen[-1]
        self.assertEqual(giden, "**özet** ver")
        yanit = [g["metin"] for g in self.tg.giden if "yanıt: özet ver" in g["metin"]]
        self.assertEqual(len(yanit), 1, self.tg.giden)
        self.assertNotIn("**", yanit[0])

    def test_calisan_paneli_kendiliginden_gelmez(self):
        # Asistan kipinde her mesajdan sonra "Çalışan sohbetler" paneli gürültü olurdu: yalnız /calisan ile gelir.
        self.esle()
        self.bot.isle(self.msj("bir iş başlat", mid=70))
        self.bekle()
        self.assertFalse(any(g["metin"].startswith("⚙️ Çalışan") for g in self.tg.giden), self.tg.giden)
        self.bot.isle(self.msj("/calisan", mid=71))
        self.bekle()
        self.assertTrue(any(g["metin"].startswith("⚙️ Çalışan") for g in self.tg.giden))

    def test_yeni_komutu(self):
        # /yeni <metin> asistana "açıkça yeni oturum" notuyla gider; metinsiz /yeni yalnız kullanım iletisi verir.
        self.esle()
        self.bot.isle(self.msj("/yeni sulama hatırlatıcısı yapalım", mid=40))
        self.bekle()
        asid = self.durum.v["asistan_sid"]
        hedef, metin = self.oc.gonderilen[-1]
        self.assertEqual(hedef, asid)
        self.assertTrue(metin.startswith("sulama hatırlatıcısı yapalım"))
        self.assertIn("açıkça YENİ bir oturum", metin)
        self.assertEqual(len(self.oc.acilan), 1)  # oturumu bot değil asistan açar
        n = len(self.oc.gonderilen)
        self.bot.isle(self.msj("/yeni", mid=41))
        self.assertEqual(len(self.oc.gonderilen), n)
        self.assertIn("Kullanım: /yeni", self.tg.giden[-1]["metin"])
        self.bot.isle(self.msj("ikinci konu", mid=42))
        self.bekle()
        self.assertEqual(self.oc.gonderilen[-1], (asid, "ikinci konu"))

    def test_kaldirilan_komutlar_asistana_metin_olarak_gider(self):
        self.esle()
        for i, k in enumerate(("/liste", "/kilit", "/serbest", "/gizle", "/gizliler", "/durum")):
            self.bot.isle(self.msj(k, mid=200 + i))
        self.bekle()
        self.assertEqual([m for _, m in self.oc.gonderilen],
                         ["/liste", "/kilit", "/serbest", "/gizle", "/gizliler", "/durum"])

    def test_izin_dugmeleri(self):
        self.esle()
        self.oc.izin["ses_cat"] = [{"id": "per_1", "action": "bash", "resources": ["rm -rf build"]}]
        self.bot.teslim("ses_cat", "derle", 50, Karar("ses_cat", 1.0, "komut"))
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
        for ad in ("model", "efor", "aktif", "son", "yetki", "kota", "pano", "calisan", "oneriler", "yardim"):
            self.assertIn(ad, adlar)
        for ad in ("liste", "kilit", "serbest", "gizle", "gizliler", "durum", "yeni", "dur", "durdur"):
            self.assertNotIn(ad, adlar)

    def test_yeni_menude_yok_ama_elle_calisir(self):
        # /yeni varsayılan akış değil, kaçış kapısı: menüde ve yardımda görünmez; elle yazılınca çalışır.
        from yonlendirici.bot import KOMUTLAR, YARDIM
        self.assertNotIn("yeni", [k for k, _ in KOMUTLAR])
        self.assertNotIn("/yeni", YARDIM)
        self.esle()
        self.bot.isle(self.msj("/yeni elle çağrı", mid=45))
        self.bekle()
        hedef, metin = self.oc.gonderilen[-1]
        self.assertEqual(hedef, self.durum.v["asistan_sid"])
        self.assertTrue(metin.startswith("elle çağrı"))
        self.assertIn("açıkça YENİ bir oturum", metin)

    def test_model_dugmelerle_secilir_sonra_efor(self):
        self.esle()
        self.oc.oturum("ses_cat")["model"] = {"providerID": "claude-agent", "id": "sonnet", "variant": "default"}
        self.durum.v["asistan_sid"] = "ses_cat"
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
        self.durum.v["asistan_sid"] = "ses_cat"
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
        self.durum.v["asistan_sid"] = "ses_cat"
        self.bot.isle(self.msj("/efor", mid=90))
        self.assertIn("efor seçeneği yok", self.tg.giden[-1]["metin"])
        self.oc.oturum("ses_cat")["model"] = {"providerID": "claude-agent", "id": "sonnet", "variant": "high"}
        self.bot.isle(self.msj("/efor", mid=91))
        self.dokun(self.tg.giden[-1], "xhigh", 92)
        self.assertEqual(self.oc.degisen[-1], ("ses_cat", {"providerID": "claude-agent", "id": "sonnet", "variant": "xhigh"}))

    def test_aktif_model_ve_efor_gosterir(self):
        self.esle()
        self.oc.oturum("ses_cat")["model"] = {"providerID": "claude-agent", "id": "sonnet", "variant": "xhigh"}
        self.durum.v["asistan_sid"] = "ses_cat"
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
