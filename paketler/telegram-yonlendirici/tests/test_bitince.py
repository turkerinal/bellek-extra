"""asistan-oc gonder --hemen / --bitince: araya girme, kalıcı bekleyen kuyruğu, güvenli gönderim ve iptal."""

import contextlib
import io
import json
import time
import unittest
from unittest import mock

import test_is_sonucu_tekil as T  # sınıf adıyla alınmaz: testleri burada ikinci kez koşmasın
from test_yonlendirici import oturum

from yonlendirici import asistan_cli as C
from yonlendirici import ayar as A
from yonlendirici import cihazlar as CIHAZ
from yonlendirici.cli_oturum import CliArkaUc
from yonlendirici.opencode import OpenCode, OpenCodeHata

UZAK = "2026-12-28-1200-is-abc123"


class OC(T.GecikmeliOC):
    """Çalışma durumu, teslim kipi ve (gerçek API gibi) mesaj kimliğiyle tekilleştirme."""

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.calisan, self.teslimler, self.form_, self.hata = set(), [], {}, None

    def gonder(self, sid, metin, mesaj_id=None, teslim=None):
        if sid not in self.bekleyen_sidler:
            return super().gonder(sid, metin, mesaj_id)
        if self.hata:
            raise self.hata
        self.calisan.add(sid)
        if mesaj_id and any(m["id"] == mesaj_id for m in self.msj.get(sid, [])):
            return {"id": mesaj_id}
        self.teslimler.append((metin, teslim))
        return super().gonder(sid, metin, mesaj_id)

    def tur_bitir(self, sid, *a, **kw):
        self.calisan.discard(sid)
        return super().tur_bitir(sid, *a, **kw)

    def calisanlar(self):
        return set(self.calisan)

    def calisiyor(self, sid):
        return sid in self.calisan

    def gelen_kutusu(self, sid):
        return []

    def formlar(self, sid):
        return self.form_.get(sid, [])


class BitinceTest(unittest.TestCase):
    _yeni_bot, _bekle = T.IsSonucuTekilTest._yeni_bot, T.IsSonucuTekilTest._bekle
    _asistan_kur, _is_sonuclari = T.IsSonucuTekilTest._asistan_kur, T.IsSonucuTekilTest._is_sonuclari

    def setUp(self):
        T.IsSonucuTekilTest.setUp(self)
        self.oc = OC([oturum("ses_is", "Test işi", 1)], bekleyen_sidler={"ses_is"})
        self.bot = self._yeni_bot(self.durum)
        self.asid = self._asistan_kur()

    def tearDown(self):
        T.IsSonucuTekilTest.tearDown(self)

    def cli(self, *a):
        with contextlib.redirect_stdout(io.StringIO()) as o, contextlib.redirect_stderr(io.StringIO()) as e:
            kod = C.ana(list(a), oc=self.oc)
        return kod, o.getvalue() + e.getvalue()

    def yokla(self, n=4, bot=None):
        for _ in range(n):
            (bot or self.bot)._isleri_yokla()
            self._bekle(bot)

    def metinler(self):
        return [m for m, _ in self.oc.teslimler]

    def is_ve_ek(self, *ekler):
        self.cli("gonder", "ses_is", "--metin", "ana iş")
        for x in ekler:
            kod, c = self.cli("gonder", "ses_is", "--bitince", "--metin", x)
            self.assertEqual(kod, 0, c)
            self.assertIn("sırada", c)
        self.yokla()

    def kayitlar(self):
        return (self.durum.v.get("bitince") or {}).get("ses_is") or []

    def telegram(self):
        return "\n".join(m["metin"] for m in self.tg.giden)

    # --- kip
    def test_hemen_araya_girer_ve_kip_acikca_yazilir(self):
        self.cli("gonder", "ses_is", "--metin", "ana iş")
        kod, c = self.cli("gonder", "ses_is", "--hemen", "--metin", "düzelt")
        self.assertEqual(kod, 0)
        self.assertIn("arasına girdi", c)
        self.assertEqual(self.oc.teslimler[-1], ("düzelt", "steer"))

    def test_bosta_ikisi_de_hemen_gider(self):
        for s in ("--hemen", "--bitince"):
            self.assertEqual(self.cli("gonder", "ses_is", s, "--metin", s[2:])[0], 0)
            self.assertIn(s[2:], self.metinler())
            self.oc.tur_bitir("ses_is", "tamam")
            self.yokla()

    def test_iki_secenek_birlikte_verilemez(self):
        with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
            C.ana(["gonder", "ses_is", "--hemen", "--bitince", "--metin", "x"], oc=self.oc)

    def test_opencode_istegi_delivery_tasir(self):
        oc, govdeler = OpenCode.__new__(OpenCode), []
        oc.api = lambda y, u, g=None, **k: govdeler.append(g) or {"data": {"id": "msg_1"}}
        oc.gonder("ses_a", "x", "msg_1", teslim="queue")
        oc.gonder("ses_a", "x")
        self.assertEqual(govdeler, [{"text": "x", "delivery": "queue", "id": "msg_1"}, {"text": "x"}])

    # --- sıra
    def test_once_sonuc_sonra_ekler_sirayla_ve_birer_kez(self):
        self.is_ve_ek("ek 1", "ek 2")
        self.assertEqual(self.metinler(), ["ana iş"])
        self.oc.tur_bitir("ses_is", "Ana iş bitti.")
        self.yokla()
        sira = [m for _, m in self.oc.gonderilen]
        sonuc = next(i for i, m in enumerate(sira) if "Ana iş bitti." in m)
        self.assertLess(sonuc, sira.index("ek 1"))
        self.assertEqual(self.oc.teslimler, [("ana iş", None), ("ek 1", "queue")])
        self.oc.tur_bitir("ses_is", "Ek 1 bitti.")
        self.yokla()
        self.assertEqual(self.metinler(), ["ana iş", "ek 1", "ek 2"])
        self.oc.tur_bitir("ses_is", "Ek 2 bitti.")
        self.yokla()
        self.assertEqual(len(self._is_sonuclari(self.asid)), 3)
        self.assertEqual(self.durum.v["bitince"], {})

    def test_asistan_ozeti_kullaniciya_ulasmadan_gitmez(self):
        self.is_ve_ek("ek")
        self.oc.tur_bitir("ses_is", "bitti")
        self.durum.v["izlenen"]["m"] = {"sid": self.asid, "kaynak_is": "ses_is", "mesaj_id": "m"}
        self.yokla()
        self.assertEqual(self.metinler(), ["ana iş"])
        del self.durum.v["izlenen"]["m"]
        self.yokla(1)
        self.assertEqual(self.metinler(), ["ana iş", "ek"])

    def test_openchamberda_baslayan_isin_sonucu_da_once_gelir(self):
        self.oc.gonder("ses_is", "elle yazılan")
        self.assertEqual(self.cli("gonder", "ses_is", "--bitince", "--metin", "ek")[0], 0)
        self.yokla()
        self.assertEqual(self.metinler(), ["elle yazılan"])
        self.oc.tur_bitir("ses_is", "Elle iş bitti.")
        self.yokla()
        self.assertIn("Elle iş bitti.", self._is_sonuclari(self.asid)[0])
        self.assertEqual(self.metinler(), ["elle yazılan", "ek"])

    def test_alt_ajan_calisirken_bekler(self):
        self.is_ve_ek("ek")
        self.oc.liste.append(dict(oturum("ses_alt", "alt", 1), parentID="ses_is"))
        self.oc.calisan.add("ses_alt")
        self.oc.tur_bitir("ses_is", "arka planda sürüyor")
        self.yokla()
        self.assertEqual(self.metinler(), ["ana iş"])
        self.oc.calisan.discard("ses_alt")
        self.yokla()
        self.assertEqual(self.metinler(), ["ana iş", "ek"])

    def test_ayni_komut_yinelenirse_tek_kayit(self):
        self.durum.v["izlenen"]["m"] = {"sid": self.asid, "mid": 9, "basla": 1, "mesaj_id": "m"}
        self.durum.kaydet()
        self.cli("gonder", "ses_is", "--metin", "ana iş")
        self.cli("gonder", "ses_is", "--bitince", "--metin", "ek")
        self.assertIn("zaten bekliyor", self.cli("gonder", "ses_is", "--bitince", "--metin", "ek")[1])
        self.yokla(1)
        self.assertEqual(len(self.kayitlar()), 1)

    # --- kalıcılık
    def test_yeniden_baslatmada_kaybolmaz(self):
        self.is_ve_ek("ek 1", "ek 2")
        self.durum = A.Durum(A.DURUM_DIZINI / "durum.json")
        self.assertEqual([k["metin"] for k in self.kayitlar()], ["ek 1", "ek 2"])
        bot2 = self._yeni_bot(self.durum)
        try:
            self.oc.tur_bitir("ses_is", "bitti")
            self.yokla(bot=bot2)
            self.assertEqual(self.metinler(), ["ana iş", "ek 1"])
        finally:
            bot2.dur_istegi.set()

    def test_gonderim_sirasinda_cokerse_iki_kez_gitmez(self):
        self.is_ve_ek("ek")
        self.oc.tur_bitir("ses_is", "bitti")
        asil = self.oc.gonder

        def cok(sid, metin, *a, **k):
            r = asil(sid, metin, *a, **k)
            if metin == "ek":
                raise KeyboardInterrupt  # mesaj ulaştı, bot kaydı düşüremeden kapandı
            return r
        with mock.patch.object(self.oc, "gonder", cok), self.assertRaises(KeyboardInterrupt):
            self.yokla()
        self.durum = A.Durum(A.DURUM_DIZINI / "durum.json")
        self.assertEqual(self.kayitlar()[0]["evre"], "gidiyor")
        bot2 = self._yeni_bot(self.durum)
        try:
            self.yokla(bot=bot2)
        finally:
            bot2.dur_istegi.set()
        self.assertEqual(self.metinler(), ["ana iş", "ek"])
        self.assertEqual(self.kayitlar(), [])

    def test_kuyruk_ancak_durum_yazildiktan_sonra_bosaltilir(self):
        self.cli("gonder", "ses_is", "--metin", "ana iş")
        self.cli("gonder", "ses_is", "--bitince", "--metin", "ek")

        def bosalt(*_):
            diskte = json.loads((A.DURUM_DIZINI / "durum.json").read_text())
            self.assertEqual(diskte["bitince"]["ses_is"][0]["metin"], "ek")
            return False
        with mock.patch.object(self.bot, "_kuyrugu_bosalt", bosalt):
            self.bot._isler_oku()

    # --- olağan bitmeyen iş
    def _gitmedi(self, neden):
        self.assertEqual(self.metinler(), ["ana iş"])
        self.assertEqual(self.kayitlar()[0]["evre"], "durdu")
        self.assertIn(neden, self.telegram())
        self.assertEqual(self.telegram().count("ek iş gönderilmedi"), 1)

    def test_hata_verirse_gitmez_sonra_elle_gonderilir(self):
        self.is_ve_ek("ek")
        self.oc.tur_bitir("ses_is", "olmadı", sonu="failed")
        self.yokla()
        self._gitmedi("iş hatayla bitti")
        kod, c = self.cli("sira", "gonder", self.kayitlar()[0]["id"])
        self.assertEqual(kod, 0, c)
        self.yokla()
        self.assertEqual(self.metinler(), ["ana iş", "ek"])

    def test_kesilirse_gitmez(self):
        self.is_ve_ek("ek")
        self.oc.tur_bitir("ses_is", "", sonu="interrupted")
        self.yokla()
        self._gitmedi("iş durduruldu")

    def test_asistan_oc_durdur_bekleyeni_de_tutar(self):
        self.is_ve_ek("ek")
        self.oc.durdur = lambda sid: True
        self.assertEqual(self.cli("durdur", "ses_is")[0], 0)
        self.assertIn("durdu: iş durduruldu", self.cli("sira", "liste")[1])
        self.yokla()
        self._gitmedi("iş durduruldu")

    def test_onay_isteyen_sonucta_gitmez(self):
        self.is_ve_ek("ek")
        self.oc.tur_bitir("ses_is", "Silmeyi onaylıyor musun?")
        self.yokla()
        self._gitmedi("onay ya da yanıt istiyor")

    def test_yarida_kalan_turda_gitmez(self):
        self.is_ve_ek("ek")
        self.durum.v["isler"].clear()
        self.oc.calisan.clear()  # sunucu kapandı: tur sonu kaydı yok
        self.yokla()
        self._gitmedi("yarıda kalmış")

    def test_form_beklerken_gitmez_bir_kez_bildirir(self):
        self.is_ve_ek("ek")
        self.oc.form_["ses_is"] = [{"id": "f"}]
        self.yokla()
        self.assertEqual(self.metinler(), ["ana iş"])
        self.assertEqual(self.telegram().count("sizden yanıt bekliyor"), 1)
        self.oc.form_.clear()
        self.oc.tur_bitir("ses_is", "bitti")
        self.yokla()
        self.assertEqual(self.metinler(), ["ana iş", "ek"])

    def test_gonderilemeyen_ek_kaybolmaz(self):
        self.is_ve_ek("ek")
        self.oc.tur_bitir("ses_is", "bitti")
        self.oc.hata = OpenCodeHata("kapalı")
        self.yokla(8)
        self._gitmedi("iletilemedi")

    # --- görünüm ve iptal
    def test_durum_ve_calisanda_gorunur_asistan_oc_ile_iptal(self):
        self.is_ve_ek("ek iş metni")
        self.assertIn("ek iş metni", self.cli("durum", "ses_is")[1])
        self.assertIn("ek iş metni", self.bot._calisan_sayfasi()[0])
        kid = self.kayitlar()[0]["id"]
        self.assertEqual(self.cli("sira", "iptal", kid)[0], 0)
        self.assertIn("bekleyen ek iş yok", self.cli("sira", "liste")[1])  # bot okumadan da doğru
        self.oc.tur_bitir("ses_is", "bitti")
        self.yokla()
        self.assertEqual(self.metinler(), ["ana iş"])
        self.assertIn("iptal edildi", self.telegram())
        self.assertEqual(self.cli("sira", "iptal", kid)[0], 1)

    def test_calisan_dugmesiyle_iptal(self):
        self.is_ve_ek("ek")
        d = self.bot._calisan_sayfasi()[1][0][0]
        self.bot.geri_cagri({"id": "1", "data": d["callback_data"], "message": {"message_id": 5}})
        self._bekle()
        self.assertEqual(self.kayitlar(), [])

    # --- araya giremeyen arka uçlar
    def test_cli_calisirken_hemen_reddedilir_is_durmaz(self):
        self.oc.liste.append(oturum("cc_is", "CLI işi", 1))
        self.oc.bekleyen_sidler.add("cc_is")
        self.oc.calisan.add("cc_is")
        self.oc.durdur = mock.Mock()
        kod, c = self.cli("gonder", "cc_is", "--hemen", "--metin", "x")
        self.assertEqual(kod, 1)
        self.assertIn("GÖNDERİLMEDİ", c)
        self.assertIn("--bitince", c)
        self.oc.durdur.assert_not_called()
        self.assertEqual(self.oc.teslimler, [])
        self.assertEqual(self.cli("gonder", "cc_is", "--bitince", "--metin", "x")[0], 0)
        self.assertEqual(self.oc.teslimler, [])

    def test_cli_ayni_kimligi_bir_kez_ekler(self):
        cli = CliArkaUc({"dizinler": ["/d"]})
        s = cli.oturum_ac(self.tmp.name, {"providerID": "claude-code", "id": "sonnet"}, "build")["id"]
        for _ in range(2):
            self.assertEqual(cli.gonder(s, "x", "msg_ayni", teslim="queue"), {"id": "msg_ayni"})
        alinan = cli.depo.kuyruktan_al(s)
        self.assertEqual(len(alinan), 1)
        cli.depo.mesaj_ekle(s, alinan[0])
        cli.gonder(s, "x", "msg_ayni")
        self.assertFalse(cli.depo.kuyruk_var(s))

    # --- öteki cihaz
    def _uzak(self, durum="suruyor", **ek):
        c = {"ad": "ev", "rol": "tek", "bellek": "/yok/bellek", "ajan": "opencode", "esler": []}
        self.r = {"id": UZAK, "durum": durum, "yapan_ad": "ofis", "baslik": "Uzak iş", "ajan": "claude", "yon": "verilen", **ek}
        self.d = {"isler": [self.r], "esler": [{"ad": "ofis", "acik": True}]}
        self.verilen = []

        def surdur(_c, r, metin, anahtar=""):
            self.verilen.append((r["id"], metin, anahtar))
            return {"id": f"2026-12-28-130{len(self.verilen)}-devam-abc{len(self.verilen):03}"}
        for hedef, ad, deger in ((CIHAZ, "durum", lambda _c: self.d), (CIHAZ, "surdur", surdur),
                                 (C, "_hedef_cihaz", lambda *_: ({**c}, "ofis")), (self.bot, "kutu_gerek", lambda: c)):
            y = mock.patch.object(hedef, ad, deger)
            y.start()
            self.addCleanup(y.stop)

    def _uzak_yokla(self):
        self.bot.bitince._uzak_son = float("-inf")
        self.yokla(1)

    def test_uzak_is_bitip_bildirilince_devam_acilir(self):
        self._uzak()
        kod, c = self.cli("gonder", UZAK, "--hemen", "--metin", "x")
        self.assertEqual(kod, 1)
        self.assertIn("GÖNDERİLMEDİ", c)
        for x in ("ek 1", "ek 2"):
            self.assertEqual(self.cli("gonder", UZAK, "--bitince", "--metin", x)[0], 0)
        self._uzak_yokla()
        self.r["durum"] = "bitti"
        self._uzak_yokla()
        self.assertEqual(self.verilen, [])  # sonuç daha Telegram'a yazılmadı
        self.r["soylendi"] = True
        self._uzak_yokla()
        self.assertEqual([m for _, m, _ in self.verilen], ["ek 1"])
        self.assertTrue(self.verilen[0][2].startswith("bitince:"))
        (yeni, kalan), = self.durum.v["bitince"].items()
        self.assertNotEqual(yeni, UZAK)
        self.assertEqual([(k["sid"], k["metin"]) for k in kalan], [(yeni, "ek 2")])

    def test_uzak_is_hata_verirse_acilmaz(self):
        self._uzak()
        self.cli("gonder", UZAK, "--bitince", "--metin", "ek")
        self.r.update(durum="hata", soylendi=True)
        self._uzak_yokla()
        self.assertEqual(self.verilen, [])
        self.assertIn("olağan bitmedi", self.telegram())


if __name__ == "__main__":
    unittest.main()
