"""Telegram model menüsü (2026-12-20).

Kök neden: açılıştan hemen sonra OpenCode `/api/model` hata vermeden OpenCode modelsiz bir liste döndürdü;
`Bilesik.modeller` bunu sessizce CLI modelleriyle birleştirdi ve menüde yalnız `agy` ile `claude-code` kaldı.
Bu testler: katalog eksikliği görünür, OpenCode hatası CLI modellerini düşürmez, bütün gruplar ve modeller sayfalı,
süren oturumda desteklenmeyen geçiş nedeniyle gösterilir, iş iletisine yanıtlanan /model o işi hedefler.
"""

import contextlib
import io
import unittest
from types import SimpleNamespace

from test_arka_uc import Ortam
from test_yonlendirici import SahteOC, SahteTG, ayar, oturum

from yonlendirici import asistan_cli as C
from yonlendirici import ayar as A
from yonlendirici.arka_uc import Bilesik
from yonlendirici.bot import Bot
from yonlendirici.opencode import OpenCodeHata


def oc_modeli(p, i, ad=None, var=()):
    return {"providerID": p, "id": i, "name": ad or i, "type": "chat", "enabled": True,
            "variants": [{"id": v} for v in var]}


OC_KATALOG = [oc_modeli("claude-agent", "sonnet", "Sonnet 5.5", ("low", "high")),
              oc_modeli("opencode-go", "deepseek-v4.1-flash", "DeepSeek V4.1 Flash"),
              oc_modeli("evren1", "glm-5.3", "GLM 5.3")]


def grup_adi(dugme_metni: str) -> str:
    """'• 🚫 claude-code (CLI) · 4' → 'claude-code'."""
    return dugme_metni.replace("• ", "").replace("🚫 ", "").split(" ")[0]


class KatalogOC(SahteOC):
    def __init__(self, oturumlar, katalog):
        super().__init__(oturumlar)
        self.katalog = katalog
        self.degisen = []

    def modeller(self, dizin):
        if isinstance(self.katalog, Exception):
            raise self.katalog
        return list(self.katalog)

    def model_degistir(self, sid, ref):
        self.degisen.append((sid, dict(ref)))
        self.oturum(sid)["model"] = dict(ref)


class KayitTG(SahteTG):
    def __init__(self):
        super().__init__()
        self.cevaplar = []
        self.son_olay = None  # en son gönderilen ya da düzenlenen mesaj (id, metin, düğmeler)

    def gonder(self, chat_id, metin, yanitla=None, dugmeler=None):
        r = super().gonder(chat_id, metin, yanitla, dugmeler)
        self.son_olay = {"id": self.n, "metin": metin, "dugmeler": dugmeler or []}
        return r

    def duzenle(self, chat_id, mesaj_id, metin, dugmeler=None):
        super().duzenle(chat_id, mesaj_id, metin, dugmeler)
        self.son_olay = {"id": mesaj_id, "metin": metin, "dugmeler": dugmeler or []}

    def cevapla(self, cid, metin=None):
        self.cevaplar.append(metin)


class MenuOrtam(Ortam):
    def kur(self, katalog):
        self.oc = KatalogOC([oturum("ses_asis", "Telegram Asistanı", 1), oturum("ses_is", "Rapor işi", 1)], katalog)
        self.oc.oturum("ses_asis")["model"] = {"providerID": "opencode-go", "id": "deepseek-v4.1-flash"}
        self.oc.oturum("ses_is")["model"] = {"providerID": "claude-agent", "id": "sonnet"}
        self.a = ayar(**dict(self.ayar, arka_uclar=["opencode", "claude-code", "agy"], evren_hesaplari=["evren1"]))
        self.asistan_varsayilan = dict(self.a["asistan_model"])
        self.bilesik = Bilesik(self.a, oc=self.oc, cli=self.cli)
        self.durum = A.Durum(A.DURUM_DIZINI / "durum.json")
        self.durum.v.update(chat_id=42, user_id=7, asistan_sid="ses_asis")
        self.tg = KayitTG()
        self.bot = Bot(self.tg, self.bilesik, self.a, self.durum, uyku=lambda s: None, izleme_aralik=0)
        self.uid = 1000

    def msj(self, metin, yanit=None):
        self.uid += 1
        m = {"message_id": self.uid, "chat": {"id": 42, "type": "private"}, "from": {"id": 7}, "text": metin}
        if yanit:
            m["reply_to_message"] = {"message_id": yanit}
        self.bot.isle({"update_id": self.uid, "message": m})

    def son(self):
        return self.tg.son_olay

    def dugmeler(self, m):
        return [x for sat in (m["dugmeler"] or []) for x in sat]

    def dokun(self, m, parca, tam=False):
        d = [x for x in self.dugmeler(m) if (x["text"] == parca if tam else parca in x["text"])]
        self.assertTrue(d, f"düğme yok: {parca} / {[x['text'] for x in self.dugmeler(m)]}")
        self.uid += 1
        self.bot.isle({"update_id": self.uid, "callback_query": {
            "id": "c", "from": {"id": 7}, "data": d[0]["callback_data"],
            "message": {"message_id": m["id"], "chat": {"id": 42}}}})

    def tum_sayfalar(self, m, gezinme=("◀", "▶", "✖", "Gruplar")):
        """İleri düğmesiyle bütün sayfaları gezip seçenek düğmelerinin metinlerini toplar."""
        metinler = []
        for _ in range(50):
            metinler += [x["text"] for x in self.dugmeler(m) if not any(g in x["text"] for g in gezinme)]
            if not [x for x in self.dugmeler(m) if "▶" in x["text"]]:
                return metinler, m
            self.dokun(m, "▶")
            m = self.son()
        self.fail("sayfalama bitmedi")


class KatalogGorunurlukTest(MenuOrtam):
    def test_bos_opencode_katalogu_menude_uyari_olarak_gorunur(self):
        # Kök neden: boş katalog sessizce kabul ediliyordu; menüde yalnız agy ve claude-code kalıyordu.
        self.kur([])
        self.msj("/model")
        m = self.son()
        self.assertIn("⚠️", m["metin"])
        self.assertIn("OpenCode", m["metin"])
        self.assertIn("boş", m["metin"])
        metinler = " ".join(x["text"] for x in self.dugmeler(m))
        self.assertIn("claude-code", metinler)
        self.assertIn("agy", metinler)

    def test_opencode_hatasi_cli_modellerini_dusurmez(self):
        self.kur(OpenCodeHata("bağlantı reddedildi"))
        self.msj("/model")
        m = self.son()
        self.assertIn("⚠️", m["metin"])
        self.assertIn("okunamadı", m["metin"])
        metinler = " ".join(x["text"] for x in self.dugmeler(m))
        self.assertIn("claude-code", metinler)
        self.assertIn("agy", metinler)

    def test_onceki_grup_gelmezse_uyarir(self):
        self.kur(OC_KATALOG)
        self.msj("/model")
        self.assertNotIn("⚠️", self.son()["metin"])
        self.oc.katalog = [OC_KATALOG[1]]  # kısmi katalog: claude-agent ve evren1 gelmedi
        self.msj("/model")
        metin = self.son()["metin"]
        self.assertIn("⚠️", metin)
        self.assertIn("claude-agent", metin)
        self.assertIn("evren1", metin)

    def test_asistan_oc_modeller_katalog_uyarisini_basar(self):
        self.kur([])
        cikti = io.StringIO()
        with contextlib.redirect_stdout(cikti):
            C.k_modeller(self.bilesik, self.a, SimpleNamespace(ara=None, ham=False))
        self.assertIn("⚠️", cikti.getvalue())
        self.assertIn("OpenCode", cikti.getvalue())
        self.assertIn("claude-code/opus", cikti.getvalue())


class AgyListedeYokTest(MenuOrtam):
    def test_model_menusu_eler_ve_soyler(self):
        self.kur(OC_KATALOG)
        agy = [m["id"] for m in self.bot._modeller() if m["providerID"] == "agy"]
        kalkan = agy[0]
        self.bot.oc.agy_listede_yok = lambda: [kalkan]
        ms, uyarilar = self.bot._model_katalogu()
        self.assertNotIn(kalkan, [m["id"] for m in ms if m["providerID"] == "agy"])
        self.assertTrue(any(kalkan in u for u in uyarilar))
        self.assertIn(kalkan, self.bot._grup_menusu("ses_asis")[0])
        self.assertIn(kalkan, self.bot._model_listesi_menusu("ses_asis", "agy")[0])
        self.assertIn("listesinde yok", self.bot._model_bul(f"agy/{kalkan}")[1])
        self.assertIn("agy", self.durum.v["model_gruplari"])  # kalıcı uyarı grup kaydını engellemez


class KotaGruplariTest(MenuOrtam):
    def test_kota_kapsami_model_secicideki_gruplarla(self):
        self.kur(OC_KATALOG)
        g = self.bot._kota_gruplari()
        self.assertIn("claude-agent", g)
        self.assertIn("agy", g)  # CLI grupları da kota kapsamına sorulur
        self.kur(OpenCodeHata("bağlantı reddedildi"))
        self.assertNotIn("claude-agent", self.bot._kota_gruplari() or [])


class SayfalamaTest(MenuOrtam):
    def test_butun_gruplar_ve_modeller_sayfali_kaybolmadan(self):
        katalog = [oc_modeli(f"hesap{i:02d}", "m") for i in range(25)]
        katalog += [oc_modeli("buyuk", f"model-{i:03d}", f"Model {i:03d}") for i in range(120)]
        self.kur(katalog)
        self.msj("/model")
        metinler, _ = self.tum_sayfalar(self.son())
        gruplar = {grup_adi(t) for t in metinler}
        beklenen = {f"hesap{i:02d}" for i in range(25)} | {"buyuk", "claude-code", "agy"}
        self.assertEqual(gruplar, beklenen)
        # büyük grubun 120 modelinin hepsi (eski sınır 98) sayfalarda; "+N model daha" ile kesilmez
        self.msj("/model")
        m = self.son()
        for _ in range(10):
            if [x for x in self.dugmeler(m) if x["text"].startswith("buyuk")]:
                break
            self.dokun(m, "▶")
            m = self.son()
        self.dokun(m, "buyuk")
        m = self.son()
        self.assertNotIn("model daha", m["metin"])
        modeller, _ = self.tum_sayfalar(m)
        self.assertEqual(sorted(modeller), sorted(f"Model {i:03d}" for i in range(120)))


class GecisYetenegiTest(MenuOrtam):
    def test_asistan_opencode_oturumundan_claude_code_cli_baglanir_ve_geri_doner(self):
        self.kur(OC_KATALOG)
        self.msj("/model")
        m = self.son()
        dugmeler = {grup_adi(x["text"]): x["text"] for x in self.dugmeler(m)
                    if not any(g in x["text"] for g in ("◀", "▶", "✖"))}
        self.assertFalse(dugmeler["claude-code"].startswith("🚫"), dugmeler)
        self.assertFalse(dugmeler["agy"].startswith("🚫"), dugmeler)
        self.assertNotIn("🚫", m["metin"])
        # OpenCode → Claude Code CLI + efor seçimi
        self.dokun(m, "claude-code")
        self.assertIn("Farklı arka uç", self.son()["metin"])
        self.dokun(self.son(), "opus")
        cc_sid = self.durum.v["asistan_sid"]
        self.assertTrue(cc_sid.startswith("cc_"), cc_sid)
        self.assertEqual(self.bilesik.oturum(cc_sid)["agent"], "asistan")
        self.assertEqual(self.bilesik.oturum(cc_sid)["model"]["id"], "opus")
        self.assertIn("Efor seçin", self.son()["metin"])
        self.dokun(self.son(), "high", tam=True)
        self.assertEqual(self.bilesik.oturum(cc_sid)["model"].get("variant"), "high")
        self.assertEqual(self.a["asistan_model"], self.asistan_varsayilan)
        # Claude Code CLI → OpenCode geri dönüş: eski ses_asis yeniden kullanılır, yeni OpenCode oturumu açılmaz
        acilan_once = len(self.oc.acilan)
        self.msj("/model")
        self.dokun(self.son(), "claude-agent")
        self.dokun(self.son(), "Sonnet 5.5")
        self.assertEqual(self.durum.v["asistan_sid"], "ses_asis")
        self.assertEqual(len(self.oc.acilan), acilan_once)
        self.assertEqual(self.oc.degisen[-1], ("ses_asis", {"providerID": "claude-agent", "id": "sonnet"}))
        self.dokun(self.son(), "high", tam=True)
        self.assertEqual(self.oc.degisen[-1], ("ses_asis", {"providerID": "claude-agent", "id": "sonnet", "variant": "high"}))
        # Tekrar Claude Code CLI: önceki cc_sid yeniden kullanılır
        self.msj("/model claude-code/haiku")
        self.assertEqual(self.durum.v["asistan_sid"], cc_sid)
        self.assertEqual(self.bilesik.oturum(cc_sid)["model"], {"providerID": "claude-code", "id": "haiku"})

    def test_asistan_agy_acik_onayla_baglanir_ve_fail_closed(self):
        self.kur(OC_KATALOG)
        self.msj("/model")
        self.dokun(self.son(), "agy")
        self.dokun(self.son(), "gemini-4-neon-low")
        onay_msj = self.son()
        self.assertIn("Google SSS", onay_msj["metin"])
        self.assertEqual(self.durum.v["asistan_sid"], "ses_asis")  # henüz geçmedi
        # Yanlış mesaj kimliğiyle onay düğmesi çalışmaz (fail-closed)
        onay_veri = [x["callback_data"] for x in self.dugmeler(onay_msj) if "kabul" in x["text"]][0]
        self.uid += 1
        self.bot.isle({"update_id": self.uid, "callback_query": {
            "id": "c_yanlis", "from": {"id": 7}, "data": onay_veri,
            "message": {"message_id": onay_msj["id"] + 99, "chat": {"id": 42}}}})
        self.assertEqual(self.durum.v["asistan_sid"], "ses_asis")
        self.assertNotIn("agy_asistan_onay", self.durum.v)
        # Vazgeç: değişiklik yok
        self.dokun(onay_msj, "Vazgeç")
        self.assertEqual(self.durum.v["asistan_sid"], "ses_asis")
        self.assertNotIn("agy_asistan_onay", self.durum.v)
        # Doğrudan komutla /model agy/... yine onay sorar; onaylanınca bağlanır
        self.msj("/model agy/gemini-4-neon-low")
        onay_msj = self.son()
        self.assertIn("Google SSS", onay_msj["metin"])
        self.dokun(onay_msj, "kabul")
        agy_sid = self.durum.v["asistan_sid"]
        self.assertTrue(agy_sid.startswith("agy_"), agy_sid)
        self.assertTrue(self.durum.v.get("agy_asistan_onay"))
        self.assertEqual(self.bilesik.oturum(agy_sid)["model"], {"providerID": "agy", "id": "gemini-4-neon-low"})
        # İkinci agy seçimi tekrar onay sormaz
        self.msj("/model agy/gemini-4-neon-medium")
        self.assertEqual(self.durum.v["asistan_sid"], agy_sid)
        self.assertEqual(self.bilesik.oturum(agy_sid)["model"], {"providerID": "agy", "id": "gemini-4-neon-medium"})

    def test_eski_efor_dugmesi_onay_ve_listeyi_yeniden_denetler(self):
        self.kur(OC_KATALOG)
        for i, ref in enumerate(({"providerID": "agy", "id": "gemini-4-neon-low"}, {"providerID": "claude-agent", "id": "kalkmis"})):
            bid = self.bot.bekleyen_ekle({"tur": "me", "hedef": "ses_asis", "ref": ref, "secenekler": ["low"], "mesaj_id": 900 + i})
            self.uid += 1
            self.bot.isle({"update_id": self.uid, "callback_query": {
                "id": "c", "from": {"id": 7}, "data": f"me|{bid}|0", "message": {"message_id": 900 + i, "chat": {"id": 42}}}})
            self.assertEqual(self.durum.v["asistan_sid"], "ses_asis")
            self.assertTrue(any("artık geçerli değil" in str(x) for x in self.tg.duzenlenen[-1:]), ref)

    def test_opencode_erisilemezken_model_menusu_cli_gecisine_izin_verir(self):
        self.kur(OpenCodeHata("bağlantı reddedildi"))
        self.oc.oturum = lambda sid: (_ for _ in ()).throw(OpenCodeHata("bağlantı reddedildi"))
        self.msj("/model")
        m = self.son()
        self.assertIn("⚠️", m["metin"])
        self.dokun(m, "claude-code")
        self.dokun(self.son(), "sonnet")
        self.assertTrue(self.durum.v["asistan_sid"].startswith("cc_"))

    def test_eski_asistan_oturumu_is_sanilmaz_ve_gizli_kalir(self):
        self.kur(OC_KATALOG)
        self.durum.esle([400], "ses_asis")
        self.msj("/model claude-code/sonnet")
        cc_sid = self.durum.v["asistan_sid"]
        self.assertTrue(cc_sid.startswith("cc_"))
        # Eski OpenCode asistan mesajına yanıtla /model → güncel asistanı hedefler (iş oturumu değil)
        self.msj("/model", yanit=400)
        self.assertIn("asistan oturumu", self.son()["metin"])
        self.assertIn("claude-code/sonnet", self.son()["metin"])
        # asistan-oc liste ve gonder eski asistan oturumunu iş saymaz
        self.durum.kaydet()
        cikti = io.StringIO()
        with contextlib.redirect_stdout(cikti):
            C.k_liste(self.bilesik, self.a, SimpleNamespace(sinir=20, ara=None, calisan=False))
        self.assertNotIn("ses_asis", cikti.getvalue())
        self.assertNotIn(cc_sid, cikti.getvalue())
        with self.assertRaises(ValueError):
            C.k_gonder(self.bilesik, self.a, SimpleNamespace(sid="ses_asis", metin="x", kullanici_mesaji=False))
        # /calisan panelinde eski asistan oturumu gösterilmez
        import time
        self.oc.oturum("ses_asis")["time"]["busy"] = time.time() * 1000
        self.oc.calisan = {"ses_asis"}
        self.assertNotIn("Telegram Asistanı", self.bot._calisan_sayfasi()[0])

    def test_opencode_is_oturumunda_cli_gecisi_engelli_ve_nedeniyle(self):
        self.kur(OC_KATALOG)
        self.durum.esle([500], "ses_is")
        self.msj("/model", yanit=500)
        m = self.son()
        cc = [x["text"] for x in self.dugmeler(m) if "claude-code" in x["text"]]
        agy = [x["text"] for x in self.dugmeler(m) if "agy" in x["text"]]
        self.assertTrue(cc and cc[0].startswith("🚫"), cc)
        self.assertTrue(agy and agy[0].startswith("🚫"), agy)
        self.dokun(m, "claude-code")
        m = self.son()
        self.assertIn("geçirilemez", m["metin"])
        self.assertIn("opus", m["metin"])
        self.assertIn("yeni", m["metin"])
        self.assertEqual(self.oc.degisen, [])

    def test_durum_dogrula_yeni_alanlar(self):
        A._durum_dogrula({"asistan_oturumlari": {"opencode": "ses_1", "claude-code": "cc_1"}, "agy_asistan_onay": True})
        for kotu in ({"asistan_oturumlari": "x"}, {"asistan_oturumlari": {"opencode": 1}}, {"agy_asistan_onay": "true"}):
            with self.assertRaises(TypeError):
                A._durum_dogrula(kotu)

    def test_is_iletisine_yanitlanan_model_o_isi_hedefler(self):
        self.kur(OC_KATALOG)
        self.durum.esle([500], "ses_is")
        self.msj("/model", yanit=500)
        m = self.son()
        self.assertIn("Rapor işi", m["metin"])
        self.dokun(m, "opencode-go")
        self.dokun(self.son(), "DeepSeek")
        self.assertEqual(self.oc.degisen[-1], ("ses_is", {"providerID": "opencode-go", "id": "deepseek-v4.1-flash"}))
        self.assertEqual(self.oc.oturum("ses_asis")["model"]["id"], "deepseek-v4.1-flash")  # asistan değişmedi
        self.assertEqual(self.a["asistan_model"], self.asistan_varsayilan)

    def test_cli_isinde_yalniz_kendi_cli_modelleri_secilebilir(self):
        self.kur(OC_KATALOG)
        s = self.bilesik.oturum_ac(str(self.proje), {"providerID": "claude-code", "id": "sonnet"}, "build")
        self.durum.esle([600], s["id"])
        self.msj("/model", yanit=600)
        m = self.son()
        metinler = {grup_adi(x["text"]): x["text"] for x in self.dugmeler(m)
                    if not any(g in x["text"] for g in ("◀", "▶", "✖"))}
        self.assertFalse(metinler["claude-code"].startswith("🚫"))
        self.assertTrue(metinler["agy"].startswith("🚫"))
        self.assertTrue(metinler["opencode-go"].startswith("🚫"))
        self.dokun(m, "agy")
        neden = self.son()
        self.assertIn("yeni", neden["metin"])
        self.dokun(neden, "Gruplar")  # geri dönüş: grup menüsü yeniden çizilir
        self.dokun(self.son(), "claude-code")
        self.dokun(self.son(), "opus")
        self.assertEqual(self.bilesik.oturum(s["id"])["model"]["id"], "opus")
        # CLI eforları düz metin listesi: eskiden varyantlar() burada çöküyordu
        self.assertIn("Efor seçin", self.son()["metin"])
        self.dokun(self.son(), "high", tam=True)
        self.assertEqual(self.bilesik.oturum(s["id"])["model"].get("variant"), "high")


if __name__ == "__main__":
    unittest.main()
