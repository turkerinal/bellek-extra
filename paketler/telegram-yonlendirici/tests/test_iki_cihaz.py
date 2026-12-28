"""İki cihaz: tek dinleyici, devir, geri dönüş, ağ kopması, yinelenen ileti, cihazlar arası iletim.

Bulut: iki botun paylaştığı sahte Telegram (komut kayıtları + onaylanana dek bekleyen güncellemeler). Saat sanaldır."""
import contextlib
import io
import json
import random
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from test_yonlendirici import SahteOC, SahteTG, ayar, oturum
from yonlendirici import asistan_cli, ayar as A, cihazlar as C, nobet as N
from yonlendirici.bot import Bot
from yonlendirici.kontrol import Rapor, _cihazlar
from yonlendirici.telegram import TelegramHata

ANA = {"rol": "ana", "ad": "laptop", "es_ad": "yedek-pc", "ajan": "claude"}
YEDEK = {"rol": "yedek", "ad": "yedek-pc", "es_ad": "laptop", "sohbet": {"chat_id": 42, "user_id": 7}}


class SahteKutu:
    """`bellek kutu` komutunun yerine geçer: iki cihazın gördüğü ortak iş ve ileti kaydı."""

    def __init__(self):
        self.isler, self.iletiler, self.cagri, self.acik, self.bozuk = {}, {}, [], True, ""
        self.esler = None  # tek botlu düzende `bellek kutu`nun söylediği eşler

    def __call__(self, c, *a, girdi="", sure=40):
        self.cagri.append((a, girdi))
        if self.bozuk:
            raise C.CihazHata(self.bozuk)
        sec = {x[2:].partition("=")[0]: x.partition("=")[2] for x in a if x.startswith("--") and "=" in x}
        sec |= {a[i][2:]: a[i + 1] for i in range(len(a) - 1) if a[i].startswith("--") and "=" not in a[i] and a[i] != "--json"}
        if a[0] == "ver":
            for i, r in self.isler.items():
                if sec.get("anahtar") and r["anahtar"] == sec["anahtar"]:
                    return json.dumps({"id": i, "baslik": r["baslik"], "yinelenen": True})
            i = f"2027-01-15-1000-is-{len(self.isler):06d}"
            self.isler[i] = {"id": i, "baslik": sec.get("baslik") or girdi, "ajan": sec["ajan"], "proje": sec.get("proje", ""),
                             "veren": c.get("ad", "laptop"), "yapan_ad": a[1], "durum": "bekliyor", "metin": girdi, "soylendi": False,
                             "anahtar": sec.get("anahtar"), "devam": sec.get("devam")}
            return json.dumps({"id": i, "baslik": self.isler[i]["baslik"]})
        if a[0] == "durum":
            return json.dumps({"bu": {"ad": c.get("ad", "laptop")}, "esler": [{**getattr(self, "ozetler", {}).get(ad, {}), "ad": ad, "acik": self.acik, "gorulme_sn": 5 if self.acik else 7200}
                                         for ad in self.esler or [c["es_ad"]]],
                               "isler": [{**r, "yon": "verilen" if r["veren"] == c.get("ad", "laptop") else "alinan"}
                                         for r in self.isler.values()], "hata": "", "izle": []})
        if a[0] == "iptal":
            self.isler[a[1]]["durum"] = "iptal"
        elif a[0] == "bildirildi":
            self.isler[a[1]]["soylendi"] = True
        elif a[0] == "ilet":
            self.iletiler.setdefault((a[1], sec["anahtar"]), json.loads(girdi))
        elif a[0] == "gelen":
            return json.dumps([{"kimden": c["es_ad"], "anahtar": k, "veri": v} for (ad, k), v in self.iletiler.items()
                               if ad == c["ad"]])
        elif a[0] == "gordu":
            self.iletiler.pop((c["ad"], sec["anahtar"]))
        return ""


class Bulut:
    def __init__(self):
        self.t = 1000.0
        self.kayit = {}
        self.kuyruk = []
        self.uid = 500


class Uc(SahteTG):
    """Bir cihazın Telegram bağlantısı."""

    def __init__(self, bulut):
        super().__init__()
        self.b, self.kopuk, self.kod409, self.silinen = bulut, False, False, []
        self.cevaplar = []
        self.yaz_sonrasi = None

    def _ag(self):
        if self.kopuk:
            raise TelegramHata("ağ hatası")

    def cagir(self, yontem, zaman_asimi=30, **p):
        self._ag()
        if yontem == "setMyCommands" and "language_code" in p:
            self.b.kayit[p["language_code"]] = p["commands"]
            if self.yaz_sonrasi:
                self.yaz_sonrasi(p["commands"][0]["description"])
        elif yontem == "getMyCommands":
            return self.b.kayit.get(p["language_code"], [])

    def guncellemeler(self, offset, bekle=25):
        self._ag()
        if self.kod409:
            raise TelegramHata("conflict", kod=409)
        self.b.kuyruk = [u for u in self.b.kuyruk if u["update_id"] >= offset]
        return json.loads(json.dumps(self.b.kuyruk[:100]))

    def gonder(self, *a, **k):
        self._ag()
        return super().gonder(*a, **k)

    def cevapla(self, cid, metin=None):
        self.cevaplar.append(metin)

    def mesaj_sil(self, chat, mid):
        self.silinen.append(mid)


class Cihaz:
    def __init__(self, bulut, cihaz, kok):
        self.b, self.tg = bulut, Uc(bulut)
        self.islenen = []
        self.durum = A.Durum(Path(kok) / f"{cihaz['rol']}.json")
        self.durum.v.update(chat_id=42, user_id=7)
        self.cihaz = cihaz
        self.ac()

    def ac(self):
        """Süreç başlangıcı (ya da çökmeden sonra yeniden başlama): bellek içi durum sıfırlanır."""
        self.bot = Bot(self.tg, SahteOC([oturum("ses_a", "A")]), ayar(iki_cihaz=self.cihaz), self.durum, uyku=lambda s: None)
        self.n = self.bot.nobet
        self.n.saat = lambda: self.b.t
        self.bot._isle_govde = lambda u: self.islenen.append(u["update_id"])
        return self

    def adim(self):
        with contextlib.suppress(TelegramHata):
            self.n.adim()

    def tur(self, azami=None):
        """Ana döngünün bir turu: calistir()'ın kendisi, bir yoklamadan sonra durdurularak."""
        if not self.bot._nobet_hazir():
            return
        asil, bot = self.tg.guncellemeler, self.bot
        sayac = {"n": 0}

        def bir(offset, bekle=25):
            sayac["n"] += 1
            if sayac["n"] > 1:
                bot.dur_istegi.set()
                return []
            return asil(offset, bekle)
        with mock.patch.object(self.tg, "guncellemeler", bir), mock.patch.object(bot, "_arka_planda"), \
                mock.patch.object(bot, "izlemeleri_surdur"), mock.patch.object(bot, "_nobet_birak"):
            bot.uyku = lambda s: bot.dur_istegi.set()
            bot.calistir()
        bot.dur_istegi.clear()

    def metinler(self):
        return [g["metin"] for g in self.tg.giden]


class Temel(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        for ad in ("DURUM_DIZINI", "AYAR_DIZINI"):
            y = mock.patch.object(A, ad, Path(self.tmp.name) / ad)
            y.start()
            self.addCleanup(y.stop)
        self.b = Bulut()
        self.ana, self.yedek = Cihaz(self.b, ANA, self.tmp.name), Cihaz(self.b, YEDEK, self.tmp.name)

    def mesaj(self, metin="iş", **ek):
        self.b.uid += 1
        u = {"update_id": self.b.uid, "message": {"message_id": self.b.uid, "chat": {"id": 42, "type": "private"},
                                                   "from": {"id": 7}, "text": metin, **ek}}
        self.b.kuyruk.append(u)
        return self.b.uid

    def gecir(self, sn, ana=True, yedek=True):
        for _ in range(int(sn // N.GOZ_SN) + 1):
            self.b.t += N.GOZ_SN
            for c, acik in ((self.ana, ana), (self.yedek, yedek)):
                if acik:
                    c.adim()
                    c.tur()


class DevirTest(Temel):
    def test_ana_dinlerken_yedek_dinlemez(self):
        self.gecir(1000)
        m = self.mesaj()
        self.gecir(50)
        self.assertTrue(self.ana.n.etkin)
        self.assertFalse(self.yedek.n.etkin)
        self.assertEqual((self.ana.islenen, self.yedek.islenen), ([m], []))
        self.assertEqual(self.ana.metinler() + self.yedek.metinler(), [])  # devir yoksa bildirim de yok

    def test_devir_ve_geri_donus(self):
        self.gecir(50)
        m1 = self.mesaj()
        self.gecir(25)
        m2 = self.mesaj()                       # ana kapalıyken gelen
        self.gecir(100, ana=False)
        self.assertEqual(self.yedek.islenen, [])  # erken devralmaz
        self.gecir(150, ana=False)
        self.assertEqual(self.yedek.islenen, [m2])
        self.assertIn("Devrede: yedek-pc", self.yedek.metinler()[0])
        self.assertIn("ulaşılamaz", self.yedek.metinler()[0])
        self.ana.ac()
        self.ana.adim()
        self.assertFalse(self.ana.n.etkin)      # yedek bırakmadan dinlemez
        m3 = self.mesaj()
        self.ana.tur()
        self.assertEqual(self.ana.islenen, [m1])
        self.yedek.adim()
        self.yedek.tur()                        # bırakır
        self.ana.adim()
        self.ana.tur()
        self.assertEqual((self.ana.islenen, self.yedek.islenen), ([m1, m3], [m2]))
        self.assertIn("Devrede: laptop", self.ana.metinler()[0])

    def test_duzgun_kapanis_hizli_devir_yeniden_baslatma_devir_degil(self):
        self.gecir(50)
        self.ana.bot._nobet_birak(kapanis=True)
        self.gecir(1, ana=False)
        self.assertFalse(self.yedek.n.etkin)
        self.ana.ac()
        self.gecir(300)
        self.assertEqual(self.yedek.metinler() + self.ana.metinler(), [])
        self.ana.bot._nobet_birak(kapanis=True)
        self.gecir(75, ana=False)
        self.assertTrue(self.yedek.n.etkin)

    def test_ana_kaydi_yoksa_yedek_hic_dinlemez(self):
        self.gecir(2000, ana=False)
        self.assertFalse(self.yedek.n.etkin)

    def test_ag_kopmasinda_ana_kendini_durdurur(self):
        self.gecir(50)
        self.ana.tg.kopuk = True
        m = self.mesaj()
        self.gecir(300)
        self.assertFalse(self.ana.n.etkin)
        self.assertEqual((self.ana.islenen, self.yedek.islenen), ([], [m]))
        self.ana.tg.kopuk = False
        m2 = self.mesaj()
        self.gecir(100)
        self.assertTrue(self.ana.n.etkin)
        self.assertFalse(self.yedek.n.etkin)
        self.assertEqual(sorted(self.ana.islenen + self.yedek.islenen), [m, m2])

    def test_uykudan_uyanan_ana_eldeki_guncellemeyi_islemez(self):
        self.gecir(50)
        self.mesaj()
        self.b.t += N.FENCE_SN + 1              # nabız atmadan süre geçti: etkin bayrağı hâlâ True
        self.assertTrue(self.ana.n.etkin)
        self.ana.tur()
        self.assertEqual(self.ana.islenen, [])
        self.assertFalse(self.ana.n.etkin)

    def test_yedegin_kendi_kesintisi_ananin_olumu_sayilmaz(self):
        self.gecir(50)
        self.ana.tg.kopuk = self.yedek.tg.kopuk = True
        self.gecir(1000)
        self.ana.tg.kopuk = self.yedek.tg.kopuk = False
        self.yedek.adim()
        self.assertFalse(self.yedek.n.etkin)
        self.gecir(100)
        self.assertTrue(self.ana.n.etkin)
        self.assertEqual(self.yedek.metinler(), [])

    def test_ayni_anda_davranirlarsa_yedek_cekilir(self):
        self.gecir(50)
        self.b.t += N.OLU_SN
        self.yedek.n._oku_t = self.b.t
        # Ana, yedeğin yazmasıyla yeniden okuması arasında döner.
        self.yedek.tg.yaz_sonrasi = lambda a: "etkin" in a and self.ana.n._yaz("istiyor")
        self.yedek.adim()
        self.assertFalse(self.yedek.n.etkin)
        self.assertIn("bekliyor", self.b.kayit["gv"][0]["description"])

    def test_yedek_sahiplenirken_ana_donerse_islemez_ve_iz_birakmaz(self):
        self.gecir(50)
        self.gecir(250, ana=False)
        self.assertTrue(self.yedek.n.etkin)
        m = self.mesaj()
        self.yedek.tg.yaz_sonrasi = lambda a: str(m) in a and self.ana.ac().n._yaz("istiyor")
        self.yedek.tur()
        self.yedek.tg.yaz_sonrasi = None
        self.assertEqual(self.yedek.islenen, [])
        self.yedek.tur()
        self.gecir(50)
        self.assertEqual(self.ana.islenen, [m])
        self.assertFalse(any("kesildi" in x for x in self.ana.metinler()))

    def test_baska_dinleyici_varsa_yedek_cekilir(self):
        self.gecir(50)
        self.gecir(250, ana=False)
        self.yedek.tg.kod409 = True
        self.gecir(100, ana=False)
        self.assertFalse(self.yedek.n.etkin)
        self.assertTrue(any("çekildi" in x for x in self.yedek.metinler()))
        self.gecir(300, ana=False)
        self.assertFalse(self.yedek.n.etkin)

    def test_yarim_kalan_guncelleme_yinelenmez_bildirilir(self):
        self.gecir(50)
        m1, m2, m3 = self.mesaj(), self.mesaj(), self.mesaj()
        self.assertTrue(self.ana.n.sahiplen(m1))
        self.assertTrue(self.ana.n.sahiplen(m2))   # m1 bitti, m2'de çöktü; hiçbiri Telegram'da onaylanmadı
        self.gecir(300, ana=False)
        self.assertEqual(self.yedek.islenen, [m3])
        uyari = [g for g in self.yedek.tg.giden if "kesildi" in g["metin"]]
        self.assertEqual([g["yanitla"] for g in uyari], [m2])

    def test_yinelenen_guncelleme_bir_kez(self):
        self.gecir(50)
        self.mesaj()
        self.b.kuyruk.append(dict(self.b.kuyruk[0]))
        self.gecir(50)
        self.assertEqual(len(self.ana.islenen), 1)

    def test_rastgele_kesintilerde_tek_isleyen_ve_kayipsiz(self):
        for tohum in range(60):
            with self.subTest(tohum=tohum):
                r = random.Random(tohum)
                self.b.__init__()
                with tempfile.TemporaryDirectory() as kok:
                    self.ana, self.yedek = Cihaz(self.b, ANA, kok), Cihaz(self.b, YEDEK, kok)
                    gonderilen, acik = [], {"ana": True, "yedek": True}
                    for _ in range(400):
                        self.b.t += r.choice((1, 5, 13, 25))
                        if r.random() < .15:
                            gonderilen.append(self.mesaj())
                        for ad in r.sample(("ana", "yedek"), 2):
                            c = getattr(self, ad)
                            z = r.random()
                            if z < .01:
                                acik[ad] = not acik[ad]
                                if acik[ad]:
                                    c.ac()
                            elif z < .03:
                                c.tg.kopuk = not c.tg.kopuk
                            if acik[ad]:
                                r.random() < .7 and c.adim()
                                r.random() < .8 and c.tur()
                        taze = [c for c in (self.ana, self.yedek)
                                if c.n.etkin and not c.n.birak_istendi and self.b.t - c.n._yaz_t <= N.FENCE_SN]
                        if len(taze) == 2:  # yedek ananın dönüşünü henüz okumamış olabilir; ana o sırada etkin olamaz
                            self.fail("iki dinleyici")
                    for ad in acik:
                        getattr(self, ad).tg.kopuk = False
                        acik[ad] or getattr(self, ad).ac()
                    self.gecir(600)
                    islenen = self.ana.islenen + self.yedek.islenen
                    self.assertEqual(len(islenen), len(set(islenen)), "yinelendi")
                    bildirilen = {g["yanitla"] for c in (self.ana, self.yedek) for g in c.tg.giden if "kesildi" in g["metin"]}
                    self.assertEqual(set(gonderilen) - set(islenen) - bildirilen, set(), "kayboldu")


class YonlendirmeTest(Temel):
    def setUp(self):
        super().setUp()
        self.k = SahteKutu()
        y = mock.patch.object(C, "_kutu", self.k)
        y.start()
        self.addCleanup(y.stop)

    def isle(self, c, metin="iş", **ek):
        self.mesaj(metin, **ek)
        c.bot.isle(self.b.kuyruk[-1])
        return self.b.uid

    def dugme(self, c, veri, kim=7):
        self.b.uid += 1
        u = {"update_id": self.b.uid, "callback_query": {"id": "q", "data": veri, "from": {"id": kim},
                                                         "message": {"message_id": 9, "chat": {"id": 42}}}}
        c.bot.isle(u)
        return u

    @property
    def iletilen(self):
        return list(self.k.iletiler.values())

    def son_is(self):
        return list(self.k.isler.values())[-1]

    def test_dugmeler_sahibine_gider(self):
        self.assertEqual(self.dugme(self.ana, "a~p|1|once")["callback_query"]["data"], "p|1|once")
        self.dugme(self.ana, "uo2|x")           # bellek'in etiketsiz düğmesi ana cihazındır
        self.assertEqual(len(self.ana.islenen), 2)
        self.dugme(self.ana, "y~p|1|once")
        self.assertEqual((len(self.ana.islenen), len(self.iletilen)), (2, 1))
        self.dugme(self.yedek, "y~p|1|once")
        self.dugme(self.yedek, "a~p|1|once")
        self.dugme(self.yedek, "uo2|x")
        self.assertEqual(len(self.yedek.islenen), 1)
        self.assertIn("kapalı", self.yedek.tg.cevaplar[-1])

    def test_yabanci_iletilmez(self):
        self.dugme(self.ana, "y~p|1|once", kim=8)
        self.assertEqual(self.iletilen, [])

    def test_cihaz_secimi(self):
        m = self.isle(self.ana, "/cihaz yedek-pc @agy #depo testleri\nçalıştır")
        r = self.son_is()
        self.assertEqual((r["yapan_ad"], r["ajan"], r["proje"], r["metin"], r["anahtar"]),
                         ("yedek-pc", "agy", "depo", "testleri\nçalıştır", f"tg:{m}"))
        self.assertIn("sırada · 🖥 yedek-pc · agy · #depo", self.ana.metinler()[-1])
        self.isle(self.ana, "/cihaz yedek-pc selam")
        self.assertEqual((self.son_is()["ajan"], self.son_is()["proje"]), ("claude", ""))
        self.isle(self.ana, "/cihaz")
        self.assertIn("belirtmezseniz iş laptop", self.ana.metinler()[-1])
        self.assertIn("yedek-pc: açık", self.ana.metinler()[-1])
        self.isle(self.ana, "/cihaz yok merhaba")
        self.assertIn("diye bir cihaz yok", self.ana.metinler()[-1])
        self.assertEqual(self.ana.islenen, [])
        self.isle(self.ana, "/cihaz laptop merhaba")
        self.isle(self.ana, "cihaz belirtmeyen")
        self.assertEqual((len(self.ana.islenen), len(self.k.isler)), (2, 2))

    def test_yinelenen_ileti_ikinci_is_acmaz(self):
        self.isle(self.ana, "/cihaz yedek-pc iş")
        self.ana.bot._is_ver("yedek-pc", "iş", self.b.uid, 1)
        self.assertEqual(len(self.k.isler), 1)
        self.assertEqual(len(self.ana.metinler()), 1)

    def test_durum_akisi_ve_tek_bildirim(self):
        self.isle(self.ana, "/cihaz yedek-pc iş")
        r = self.son_is()
        self.ana.n.etkin = True
        for x in ("alindi", "suruyor"):
            r["durum"] = x
            self.ana.bot._kutu_turu()
            self.ana.bot._kutu_turu()
        self.assertEqual(len(self.ana.metinler()), 1)      # ara durumlar aynı iletide
        r.update(durum="bitti", ozet="tamam")
        self.yedek.bot._kutu_turu()                        # devrede olmayan söylemez
        self.assertEqual(self.yedek.metinler(), [])
        self.ana.bot._kutu_turu()
        self.ana.bot._kutu_turu()
        self.assertEqual(len(self.ana.metinler()), 2)
        self.assertIn("✅ bitti", self.ana.metinler()[-1])
        self.assertTrue(r["soylendi"])
        self.yedek.n.etkin = True
        self.yedek.bot._kutu_turu()                        # devirden sonra ikinci kez söylenmez
        self.assertEqual(self.yedek.metinler(), [])

    def test_ana_kapaliyken_biten_isi_yedek_soyler(self):
        self.isle(self.ana, "/cihaz yedek-pc iş")
        self.son_is().update(durum="bitti", ozet="tamam")
        self.yedek.n.etkin = True
        self.yedek.bot._kutu_turu()
        self.assertIn("tamam", self.yedek.metinler()[-1])
        self.ana.n.etkin = True
        self.ana.bot._kutu_turu()
        self.assertEqual(len(self.ana.metinler()), 1)

    def test_cakisma_dugmesi_ve_sonuca_yanit(self):
        self.isle(self.ana, "/cihaz yedek-pc #depo iş")
        r = self.son_is()
        r.update(durum="cakisma", ozet="a.txt", dal="is/x")
        self.ana.n.etkin = True
        self.ana.bot._kutu_turu()
        veri = self.ana.tg.giden[-1]["dugmeler"][0][0]["callback_data"]
        self.dugme(self.ana, f"a~{veri}")
        self.dugme(self.ana, f"a~{veri}")
        self.assertEqual(len(self.k.isler), 2)             # iki basış tek iş
        self.assertEqual((self.son_is()["devam"], self.son_is()["proje"]), (r["id"], "depo"))
        self.isle(self.ana, "şunu da ekle", reply_to_message={"from": {"is_bot": True}, "message_id": 5,
                                                              "text": self.ana.metinler()[1]})
        self.assertEqual((self.son_is()["metin"], self.son_is()["devam"]), ("şunu da ekle", r["id"]))

    def test_durdur_dugmesi(self):
        self.isle(self.ana, "/cihaz yedek-pc iş")
        self.dugme(self.yedek, f"a~ki|d|{self.son_is()['id'][-6:]}")  # devirden sonra eski düğme de çalışır
        self.assertEqual(self.son_is()["durum"], "iptal")
        self.dugme(self.ana, "a~ki|d|yok123")
        self.assertIn("böyle bir iş yok", self.ana.tg.cevaplar[-1])

    def test_yedekte_ana_istenirse_sirada_bekler_ve_soylenir(self):
        self.k.acik = False
        self.isle(self.yedek, "/cihaz laptop merhaba")
        self.assertEqual(self.yedek.islenen, [])
        self.assertEqual(self.son_is()["yapan_ad"], "laptop")
        self.assertIn("ulaşılamaz", self.yedek.metinler()[-1])
        self.assertIn("24 saat", self.yedek.metinler()[-1])

    def test_yanit_sahibine_gider(self):
        bot = {"from": {"is_bot": True}, "message_id": 5}
        self.isle(self.ana, "devam", reply_to_message={**bot, "text": "🖥 yedek-pc\nbitti"})
        self.isle(self.ana, "devam", reply_to_message={**bot, "text": "bitti"})
        self.assertEqual((len(self.iletilen), len(self.ana.islenen)), (1, 1))
        self.isle(self.yedek, "devam", reply_to_message={**bot, "text": "bitti"})
        self.assertEqual(self.yedek.islenen, [])
        self.assertIn("laptop üzerindeki bir işe ait", self.yedek.metinler()[-1])
        self.isle(self.yedek, "devam", reply_to_message={**bot, "text": "🖥 yedek-pc\nbitti"})
        self.assertEqual(len(self.yedek.islenen), 1)

    def test_yedekte_onay_kodu_asistana_gitmez(self):
        m = self.isle(self.yedek, "48 21")
        self.assertEqual((self.yedek.islenen, self.yedek.tg.silinen), ([], [m]))
        self.isle(self.ana, "4821")             # anada mevcut uzak onay akışına düşer
        self.assertEqual(len(self.ana.islenen), 1)

    def test_kutu_calismazsa_soylenir(self):
        self.k.bozuk = "kasa senkronu kapalı"
        self.isle(self.ana, "/cihaz yedek-pc iş")
        self.assertIn("İş verilemedi: kasa senkronu kapalı", self.ana.metinler()[-1])
        self.dugme(self.ana, "y~p|1|once")
        self.assertIn("İletilemedi", self.ana.tg.cevaplar[-1])
        self.isle(self.ana, "/cihaz")
        self.assertIn("kasa senkronu kapalı", self.ana.metinler()[-1])

    def test_gelen_kutusu_bir_kez_isler(self):
        self.mesaj()
        u = self.b.kuyruk[-1]
        for _ in range(2):
            C.guncelleme_ilet(ANA, u)
            self.yedek.bot._kutu_turu()
            self.yedek.bot._gelenleri_isle()
        self.assertEqual(self.yedek.islenen, [self.b.uid])
        self.assertEqual((list(C.gelen_dizini().iterdir()), self.iletilen), ([], []))
        self.k.iletiler[("yedek-pc", "z")] = {"update_id": "../x"}
        self.yedek.bot._kutu_turu()                        # bozuk ileti düşer, dönüp durmaz
        self.assertEqual(self.iletilen, [])
        for kotu in ([], {"update_id": "../x"}, {"update_id": -1}, {"update_id": True}):
            with self.assertRaises(ValueError):
                C.gelen_yaz(kotu)

    def test_calisan_iki_cihazi_da_gosterir(self):
        self.isle(self.ana, "/cihaz yedek-pc derle")
        with mock.patch.object(self.ana.bot, "_calisan_isler", return_value=([{"simge": "▶️", "baslik": "yerel"}], [])):
            self.ana.bot._calisan_gonder(None, None)
        m = self.ana.metinler()[-1]
        self.assertIn("1. ▶️ yerel\n   🖥 laptop", m)
        self.assertIn("2. ⏳ derle\n   claude\n   🖥 yedek-pc\n   sırada", m)
        self.assertIn("🖥 yedek-pc: açık", m)


class AracTest(Temel):
    def cli(self, cihaz, argv, k=None):
        k = k or SahteKutu()
        cikti, hata = io.StringIO(), io.StringIO()
        with mock.patch.object(A, "ayar_yukle", lambda: ayar(iki_cihaz=cihaz)), mock.patch.object(C, "_kutu", k), \
                contextlib.redirect_stdout(cikti), contextlib.redirect_stderr(hata):
            kod = asistan_cli.ana(argv, oc=SahteOC([oturum("ses_a", "A")]))
        return kod, cikti.getvalue(), hata.getvalue(), k

    def test_kutu_komutu_kabuksuz_ve_metin_girdiden(self):
        cagri = []

        def run(a, **k):
            cagri.append((a, k["input"]))
            return subprocess.CompletedProcess(a, 0, '{"id": "x"}', "")
        with mock.patch.object(C.subprocess, "run", run):
            C.is_ver(C.iki_cihaz({"iki_cihaz": ANA, "bellek_vault": "/k"}), "yedek-pc", "$(id)", baslik="--x; rm")
        self.assertEqual(cagri, [(["/k/bellek", "kutu", "ver", "yedek-pc", "--json", "--metin", "-", "--ajan", "claude",
                                   "--baslik=--x; rm"], "$(id)")])
        with mock.patch.object(C.subprocess, "run", lambda a, **k: subprocess.CompletedProcess(a, 2, "", "bellek kutu ver: olmaz")):
            with self.assertRaisesRegex(C.CihazHata, "^olmaz$"):
                C._kutu({"bellek": "/k/bellek"}, "ver")

    def test_uzakta_is(self):
        kod, cikti, _, k = self.cli(ANA, ["--cihaz", "yedek-pc", "ac", "--baslik", "x", "--metin", "yap", "--cli", "agy",
                                          "--proje", "depo"])
        self.assertEqual(kod, 0)
        i, r = next(iter(k.isler.items()))
        self.assertEqual((r["ajan"], r["proje"], r["metin"]), ("agy", "depo", "yap"))
        self.assertIn(i, cikti)
        self.assertIn(i, self.cli(ANA, ["--cihaz", "yedek-pc", "liste", "--calisan"], k)[1])
        r.update(durum="bitti", ozet="sonuç budur")
        self.assertIn("sonuç budur", self.cli(ANA, ["--cihaz", "yedek-pc", "durum", i], k)[1])
        self.assertEqual(self.cli(ANA, ["--cihaz", "yedek-pc", "gonder", i, "--metin", "devam"], k)[0], 0)
        self.assertIn("sonuç budur", list(k.isler.values())[-1]["metin"])
        self.assertEqual(self.cli(ANA, ["--cihaz", "yedek-pc", "durdur", i], k)[0], 0)

    def test_liste_iki_cihaz(self):
        _, cikti, _, _ = self.cli(ANA, ["liste"])
        self.assertLess(cikti.index("# cihaz: laptop"), cikti.index("# cihaz: yedek-pc (açık"))
        k = SahteKutu()
        k.acik = False
        self.assertIn("laptop (kapalı ya da erişilemez", self.cli(YEDEK, ["liste"], k)[1])
        self.assertNotIn("laptop", self.cli(YEDEK, ["--cihaz", "yedek-pc", "liste"])[1])

    def test_hatalar(self):
        k = SahteKutu()
        k.bozuk = "senkron kapalı"
        kod, _, hata, _ = self.cli(ANA, ["--cihaz", "yedek-pc", "liste"], k)
        self.assertEqual((kod, hata), (1, "hata: senkron kapalı\n"))
        self.assertEqual(self.cli(ANA, ["--cihaz", "yok", "liste"])[0], 1)
        self.assertEqual(self.cli(ANA, ["--cihaz", "yedek-pc", "bellek", "recall", "x"])[0], 1)
        self.assertEqual(self.cli(ANA, ["ac", "--baslik", "x", "--metin", "y", "--cli", "agy"])[0], 1)

    def test_ayar_dogrulama(self):
        self.assertIsNone(C.iki_cihaz({}))
        for bozuk in ({}, {**ANA, "rol": "x"}, {**ANA, "ad": "a b"}, {**ANA, "es_ad": "laptop"}, {**ANA, "ajan": "sh"},
                      {**YEDEK, "sohbet": {}}):
            with self.assertRaises(ValueError):
                C.iki_cihaz({"iki_cihaz": bozuk})
        r = Rapor()
        _cihazlar(r, {"iki_cihaz": {}})
        self.assertTrue(r.hata_var)

    def test_etiketler(self):
        gonderilen = []
        for c in (ANA, YEDEK):
            tg = C.CihazTelegram("1:abcdefgh", c)
            tg._cagir_ic = lambda y, **p: gonderilen.append(p) or {"message_id": 1}
            tg.gonder(42, "x", dugmeler=[[{"text": "t", "callback_data": "p|1|once"}]])
        self.assertEqual([p["text"] for p in gonderilen], ["x", "🖥 yedek-pc\nx"])
        veriler = [p["reply_markup"]["inline_keyboard"][0][0]["callback_data"] for p in gonderilen]
        self.assertEqual([C.dugme_sahibi(v) for v in veriler], [("ana", "p|1|once"), ("yedek", "p|1|once")])


class TekBotTest(unittest.TestCase):
    """`iki_cihaz` ayarı yok, nöbet yok; cihazlar `bellek kutu`dan gelir."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        kok = Path(self.tmp.name)
        (kok / "bellek").write_text("")
        self.k = SahteKutu()
        self.k.esler = ["yedek-pc", "Sunucu"]
        self.ayar = ayar(bellek_vault=str(kok))
        for hedef, ad, deger in ((A, "DURUM_DIZINI", kok), (A, "AYAR_DIZINI", kok), (C, "_kutu", self.k),
                                 (A, "ayar_yukle", lambda: self.ayar)):
            y = mock.patch.object(hedef, ad, deger)
            y.start()
            self.addCleanup(y.stop)
        self.durum = A.Durum(kok / "durum.json")
        self.durum.v.update(chat_id=42, user_id=7)
        self.durum.kaydet()
        self.tg, self.oc, self.uid = SahteTG(), SahteOC([oturum("ses_a", "A")]), 900
        self.bot = Bot(self.tg, self.oc, self.ayar, self.durum, uyku=lambda s: None)
        self.bot.agy_ps = lambda: ""

    def isle(self, metin, kim=7, **ek):
        self.uid += 1
        self.bot.isle({"update_id": self.uid, "message": {"message_id": self.uid, "chat": {"id": 42, "type": "private"},
                                                          "from": {"id": kim}, "text": metin, **ek}})
        return self.tg.giden[-1]["metin"] if self.tg.giden else ""

    def dokun(self, veri, kim=7):
        self.uid += 1
        self.bot.isle({"update_id": self.uid, "callback_query": {
            "id": "q", "data": veri, "from": {"id": kim}, "message": {"message_id": 5, "chat": {"id": 42}}}})

    def cli(self, *argv):
        cikti, hata = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(cikti), contextlib.redirect_stderr(hata):
            kod = asistan_cli.ana(list(argv), oc=self.oc)
        return kod, cikti.getvalue() + hata.getvalue()

    def ac(self, *ek):
        return self.cli("ac", "--baslik", "x", "--metin", "yap", *ek)

    def yerel(self):
        return len(self.oc.liste) - 1

    def test_menuden_varsayilan_ve_tek_islik_secim(self):
        self.assertIsNone(self.bot.nobet)
        self.assertIn("belirtmezseniz iş laptop", self.isle("/cihaz"))
        dugmeler = self.tg.giden[-1]["dugmeler"]
        self.assertEqual([d[0]["text"] for d in dugmeler[:3]], ["✅ 🖥 laptop (bu cihaz)", "🖥 yedek-pc", "🖥 Sunucu"])
        n = len(self.tg.giden)
        self.dokun(dugmeler[2][0]["callback_data"], kim=8)          # yabancı
        self.assertIsNone(self.bot.varsayilan_cihaz())
        self.dokun(dugmeler[2][0]["callback_data"])
        self.assertIn("iş Sunucu üzerinde", self.tg.duzenlenen[-1][1])
        self.assertEqual(self.tg.duzenlenen[-1][2][2][0]["text"], "✅ 🖥 Sunucu")
        self.dokun("ch|0|yok")
        self.assertEqual((self.bot.varsayilan_cihaz(), len(self.tg.giden)), ("Sunucu", n))
        self.isle("/cihaz yedek-pc derle")
        self.assertEqual(list(self.k.isler.values())[-1]["yapan_ad"], "yedek-pc")
        self.assertEqual(self.bot.varsayilan_cihaz(), "Sunucu")     # tek işlik seçim varsayılanı değiştirmez
        kod, cikti = self.ac()
        self.assertEqual((kod, list(self.k.isler.values())[-1]["yapan_ad"], self.yerel()), (0, "Sunucu", 0), cikti)
        kod, cikti = self.ac("--cihaz", "yedek-pc")
        self.assertEqual((kod, list(self.k.isler.values())[-1]["yapan_ad"]), (0, "yedek-pc"), cikti)
        kod, cikti = self.ac("--cihaz", "laptop")
        self.assertEqual((kod, len(self.k.isler), self.yerel()), (0, 3, 1), cikti)
        self.assertIn("# cihaz: laptop", cikti)
        self.assertEqual(self.bot.varsayilan_cihaz(), "Sunucu")
        self.isle("/cihaz varsayilan LAPTOP")
        self.assertIsNone(self.bot.varsayilan_cihaz())

    def test_bu_cihaz_tek_islik_secilince_asistana_soylenir(self):
        self.isle("/cihaz varsayilan yedek-pc")
        with mock.patch.object(self.bot, "_asistana_ilet") as ilet:
            self.isle("/cihaz laptop merhaba")
        self.assertIn("--cihaz laptop", ilet.call_args.args[0])
        self.assertEqual(ilet.call_args.kwargs["ham"], "merhaba")

    def test_kapali_ya_da_bilinmeyen_cihazda_is_kaymaz(self):
        self.k.acik = False
        self.isle("/cihaz varsayilan yedek-pc")
        self.assertIn("açık görünmüyor", self.tg.giden[-1]["metin"])
        kod, cikti = self.ac()
        self.assertEqual((kod, len(self.k.isler), self.yerel()), (0, 1, 0))
        self.assertIn("UYARI: yedek-pc şu an kapalı", cikti)
        self.assertIn("başka cihaza aktarılmaz", self.isle("/cihaz yedek-pc iş"))
        self.assertEqual(self.ac("--model", "a/b")[0], 1)            # model öteki cihazda verilmez
        self.k.esler = ["Sunucu"]                                    # eşleşme kaldırıldı
        self.assertIn("böyle bir cihaz yok: yedek-pc (varsayılan", self.ac()[1])
        self.k.bozuk = "kasa senkronu kapalı"
        self.assertEqual(self.ac()[0], 1)
        self.assertEqual((len(self.k.isler), self.yerel()), (2, 0))
        self.assertIn("kasa senkronu kapalı", self.isle("/cihaz"))

    def test_asistanin_isi_ayni_sohbete_doner(self):
        self.k.isler["2026-12-01-1000-is-eski00"] = {
            "id": "2026-12-01-1000-is-eski00", "baslik": "eski", "ajan": "agy", "yapan_ad": "yedek-pc", "veren": "laptop",
            "durum": "bitti", "soylendi": False, "anahtar": None}
        self.assertEqual(self.bot._kutu_turu(), [])
        self.assertEqual(self.k.cagri, [])                           # izlenen iş yokken kutu çağrılmaz
        self.assertEqual(self.ac("--cihaz", "yedek-pc")[0], 0)
        self.bot._isler_oku()
        self.bot._kutu_turu()
        self.assertEqual(len(self.tg.giden), 1)                      # Telegram'dan verilmeyen eski iş bildirilmez
        self.assertIn("🖥 yedek-pc", self.tg.giden[0]["metin"])
        iid, r = list(self.k.isler.items())[-1]
        self.assertIn(iid, self.cli("liste")[1])
        self.assertIn("🖥 yedek-pc", self.cli("durum", iid)[1])      # kimlik yeter, cihaz yazmak gerekmez
        r.update(durum="reddedildi", ozet="ajan izinli değil")
        self.bot._kutu_turu()
        self.bot._kutu_turu()
        self.assertEqual(len(self.tg.giden), 2)
        self.assertIn("aktarılmadı", self.tg.giden[1]["metin"])
        self.assertIn("ajan izinli değil", self.tg.giden[1]["metin"])
        self.assertEqual(self.durum.v["kutu_isler"], {})
        yanit = {"from": {"is_bot": True}, "message_id": 5, "text": self.tg.giden[1]["metin"]}
        n = len(self.k.isler)
        with mock.patch.object(self.bot, "_isle_govde") as govde:
            self.isle("1234", reply_to_message=yanit)                # onay kodu olabilir: cihaza gitmez
            self.assertEqual((govde.call_count, len(self.k.isler)), (1, n))
            self.isle("yeniden dene", reply_to_message=yanit)
        self.assertEqual(len(self.k.isler), n + 1)
        self.assertEqual(len(self.durum.v["kutu_isler"]), 1)

    def test_calisan_ve_durdur(self):
        self.isle("/cihaz yedek-pc derle")
        self.bot._calisan_gonder(None, None)
        self.assertIn("derle", self.tg.giden[-1]["metin"])
        self.assertIn("🖥 yedek-pc", self.tg.giden[-1]["metin"])
        self.dokun(f"ki|d|{list(self.k.isler)[0][-6:]}")
        self.assertEqual(list(self.k.isler.values())[0]["durum"], "iptal")

    def test_ucuncu_cihaz_ozeti_salt_okunur(self):
        r = dict(id="123456abcdef", arac="codex", durum="çalışıyor", baslik="bot · test",
                 sure=130, son_sn=61, yanit="")
        self.k.ozetler = {"Sunucu": {"oturum_sn": 50, "oturumlar": [r]}}
        sid = "ot-Sunucu-123456abcdef"
        self.assertIn(sid, self.cli("liste", "--calisan")[1])
        self.assertNotIn(sid, self.cli("liste", "--ara", "olmayan")[1])
        m = self.bot._calisan_sayfasi()[0]
        for text in ("Sunucu", "Codex", "bot · test", "2 dk", "1 dk önce", "50 sn önce"):
            self.assertIn(text, m)
        self.assertIn("çalışıyor", self.cli("durum", sid)[1])
        self.assertEqual(self.cli("durdur", sid)[0], 1)
        self.assertEqual(self.cli("gonder", sid, "--metin", "devam")[0], 1)
        self.assertFalse(self.k.isler)
        self.k.acik = False
        self.assertNotIn("bot · test", self.bot._calisan_sayfasi()[0])
        self.assertNotIn("çalışıyor", self.cli("durum", sid)[1])
        self.k.acik = True
        r.update(durum="boşta", yanit="Testler geçti")
        self.assertIn("Testler geçti", self.cli("durum", sid)[1])
        self.assertNotIn(sid, self.cli("liste", "--calisan")[1])

    def test_eslesme_yoksa_tek_cihaz(self):
        self.ayar["bellek_vault"] = "/yok"
        self.assertIn("tek cihazda", self.isle("/cihaz"))
        self.assertNotIn("# cihaz", self.cli("liste")[1])
        self.assertEqual(self.ac("--cihaz", "yedek-pc")[0], 1)
        self.assertEqual(self.ac()[0], 0)


if __name__ == "__main__":
    unittest.main()
