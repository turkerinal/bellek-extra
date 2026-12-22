"""Asistan kipi (2026-12-07): Telegram'dan gelen her mesaj tek, sonsuz bir asistan oturumuna gider.

Asistan işi kendisi yapmaz; `asistan-oc` ile kullanıcı adına oturum açar/yazar. Bot o işleri kuyruktan alıp izler:
izin isteklerini Telegram'a düğmeyle sorar, iş bitince sonucu asistana iletir, asistanın özeti Telegram'a gelir.
"""

import json
import tempfile
import time
import unittest
from pathlib import Path

from test_yonlendirici import SahteOC, SahteTG, ayar, oturum

from yonlendirici import asistan_cli as C
from yonlendirici import ayar as A
from yonlendirici.bot import Bot
from yonlendirici.opencode import OpenCodeHata


class BulunamazOC(SahteOC):
    """Gerçek API gibi: olmayan oturum SessionNotFoundError etiketiyle hata verir."""

    def oturum(self, sid):
        for s in self.liste:
            if s["id"] == sid:
                return s
        raise OpenCodeHata(f"Session not found: {sid}", "SessionNotFoundError")


class AsistanOrtam(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        kok = Path(self.tmp.name)
        self._eski = (A.AYAR_DIZINI, A.DURUM_DIZINI)
        A.AYAR_DIZINI, A.DURUM_DIZINI = kok / "ayar", kok / "durum"
        A.AYAR_DIZINI.mkdir()
        A.DURUM_DIZINI.mkdir()
        (A.AYAR_DIZINI / "ayar.json").write_text(json.dumps({"dizinler": ["/d"]}), encoding="utf-8")
        self.durum = A.Durum(A.DURUM_DIZINI / "durum.json")
        self.durum.v.update(chat_id=42, user_id=7)
        self.oc = BulunamazOC([oturum("ses_eski", "Eski iş", 1)])
        self.tg = SahteTG()
        self.ayar = ayar(izleme_azami_sn=5)
        self.bot = Bot(self.tg, self.oc, self.ayar, self.durum, uyku=lambda s: time.sleep(0.005), izleme_aralik=0)

    def tearDown(self):
        self.bot.dur_istegi.set()
        for t in self.bot.izleyiciler:
            t.join(2)
        A.AYAR_DIZINI, A.DURUM_DIZINI = self._eski
        self.tmp.cleanup()

    def bekle(self):
        for t in list(self.bot.izleyiciler):
            t.join(5)

    def msj(self, metin, mid=1, yanit=None):
        m = {"message_id": mid, "chat": {"id": 42}, "from": {"id": 7}, "text": metin}
        if yanit is not None:
            m["reply_to_message"] = {"message_id": yanit}
        self.bot.isle({"update_id": mid, "message": m})
        self.bekle()

    def cli(self, *argv):
        return C.ana(list(argv), oc=self.oc)


class AsistanOturumuTest(AsistanOrtam):
    def test_ilk_mesaj_asistan_oturumunu_acar_ve_yanit_basliksiz_gelir(self):
        self.msj("merhaba", mid=1)
        self.assertEqual(self.oc.acilan, [("/d", {"providerID": "opencode-go", "id": "deepseek-v4.1-flash"}, "asistan")])
        sid = self.durum.v["asistan_sid"]
        self.assertEqual(self.oc.oturum(sid)["title"], "🤖 Telegram Asistanı")
        self.assertEqual(self.oc.gonderilen, [(sid, "merhaba")])
        yanit = [g for g in self.tg.giden if "yanıt: merhaba" in g["metin"]]
        self.assertEqual(len(yanit), 1, self.tg.giden)
        self.assertFalse(yanit[0]["metin"].startswith("💬"))
        self.assertEqual(yanit[0]["yanitla"], 1)
        # karar modeli ve "Yanlış sohbet" düğmesi yok; ilk kurulumda "yeni oturum açıldı" gürültüsü yok
        self.assertFalse(any(g["dugmeler"] for g in self.tg.giden), self.tg.giden)
        self.assertFalse(any("açıldı" in g["metin"] for g in self.tg.giden))

    def test_sonraki_mesajlar_ayni_oturuma_gider(self):
        self.msj("bir", mid=1)
        self.msj("iki", mid=2)
        self.assertEqual(len(self.oc.acilan), 1)
        sid = self.durum.v["asistan_sid"]
        self.assertEqual([s for s, _ in self.oc.gonderilen], [sid, sid])

    def test_arsivlenmis_asistan_yerine_yenisi_acilir_ve_haber_verilir(self):
        self.msj("bir", mid=1)
        eski = self.durum.v["asistan_sid"]
        self.oc.oturum(eski)["time"]["archived"] = 1
        self.msj("iki", mid=2)
        yeni = self.durum.v["asistan_sid"]
        self.assertNotEqual(eski, yeni)
        self.assertEqual(self.oc.gonderilen[-1], (yeni, "iki"))
        self.assertTrue(any("Yeni asistan oturumu" in g["metin"] for g in self.tg.giden), self.tg.giden)

    def test_silinmis_asistan_yerine_yenisi_acilir(self):
        self.durum.v["asistan_sid"] = "ses_silinmis"
        self.msj("selam", mid=1)
        self.assertNotEqual(self.durum.v["asistan_sid"], "ses_silinmis")
        self.assertEqual(len(self.oc.acilan), 1)

    def test_opencode_kapaliysa_yeni_oturum_acmaz(self):
        self.durum.v["asistan_sid"] = "ses_var"

        def kapali(sid):
            raise OpenCodeHata("bağlantı reddedildi")
        self.oc.oturum = kapali
        self.msj("selam", mid=1)
        self.assertEqual(self.oc.acilan, [])
        self.assertEqual(self.oc.gonderilen, [])
        self.assertEqual(self.durum.v["asistan_sid"], "ses_var")
        self.assertTrue(any("erişilemiyor" in g["metin"] for g in self.tg.giden), self.tg.giden)

    def test_baska_oturumun_iletisine_yanit_notla_asistana_gider(self):
        self.durum.esle([50], "ses_eski")
        self.msj("bunu düzelt", mid=3, yanit=50)
        sid = self.durum.v["asistan_sid"]
        hedef, metin = self.oc.gonderilen[-1]
        self.assertEqual(hedef, sid)
        self.assertIn("bunu düzelt", metin)
        self.assertIn("Eski iş", metin)
        self.assertIn("ses_eski", metin)


class IsTakibiTest(AsistanOrtam):
    def _asistan_kur(self):
        self.msj("rapor hazırla", mid=7)
        return self.durum.v["asistan_sid"]

    def test_cli_ac_isi_baslatir_bot_sonucu_asistana_iletir_ozet_telegrama_gelir(self):
        asid = self._asistan_kur()
        self.assertEqual(self.cli("ac", "--baslik", "Rapor", "--model", "claude-agent/sonnet#high",
                                  "--metin", "Raporu hazırla"), 0)
        is_sid, ref, ajan = self.oc.acilan[-1][0], self.oc.acilan[-1][1], self.oc.acilan[-1][2]
        self.assertEqual(ref, {"providerID": "claude-agent", "id": "sonnet", "variant": "high"})
        self.assertEqual(ajan, "build")
        is_sid = self.oc.liste[0]["id"]
        self.assertEqual(self.oc.oturum(is_sid)["title"], "Rapor")
        self.bot._isleri_yokla()
        self.bekle()
        hedef, metin = self.oc.gonderilen[-1]
        self.assertEqual(hedef, asid)
        self.assertIn("[İŞ SONUCU", metin)
        self.assertIn("yanıt: Raporu hazırla", metin)
        self.assertIn(is_sid, metin)
        # asistanın bu sonuca yanıtı, işi başlatan Telegram mesajına yanıt olarak gelir
        son = self.tg.giden[-1]
        self.assertIn("[İŞ SONUCU", son["metin"])  # SahteOC yanıtı gelen metni yansıtır
        self.assertEqual(son["yanitla"], 7)
        # iş sonucu bir kez iletilir
        n = len(self.oc.gonderilen)
        self.bot._isleri_yokla()
        self.assertEqual(len(self.oc.gonderilen), n)
        self.assertEqual(self.durum.v["isler"][is_sid]["evre"], "takip")

    def test_gonder_suren_oturuma_yazar_ve_izlenir(self):
        asid = self._asistan_kur()
        self.assertEqual(self.cli("gonder", "ses_eski", "--metin", "devam et"), 0)
        self.assertEqual(self.oc.gonderilen[-1], ("ses_eski", "devam et"))
        self.bot._isleri_yokla()
        self.bekle()
        hedef, metin = self.oc.gonderilen[-1]
        self.assertEqual(hedef, asid)
        self.assertIn("yanıt: devam et", metin)

    def test_asistan_kendine_yazamaz(self):
        asid = self._asistan_kur()
        n = len(self.oc.gonderilen)
        self.assertEqual(self.cli("gonder", asid, "--metin", "döngü"), 1)
        self.assertEqual(len(self.oc.gonderilen), n)

    def test_is_oturumunun_izin_istegi_telegrama_dugmeyle_bir_kez_gelir(self):
        self._asistan_kur()
        self.oc.izin["ses_eski"] = [{"id": "per_1", "action": "shell", "resources": ["git push"]}]
        self.cli("gonder", "ses_eski", "--metin", "yayınla")
        self.bot._isleri_yokla()
        self.bot._isleri_yokla()
        izin = [g for g in self.tg.giden if "izin istiyor" in g["metin"]]
        self.assertEqual(len(izin), 1, self.tg.giden)
        self.assertIn("Eski iş", izin[0]["metin"])
        self.assertEqual(izin[0]["yanitla"], 7)
        self.assertTrue(izin[0]["dugmeler"])

    def test_takipte_kendiliginden_tur_asistana_iletilir(self):
        asid = self._asistan_kur()
        self.cli("gonder", "ses_eski", "--metin", "sınavı başlat")
        self.bot._isleri_yokla()
        self.bekle()
        n = len(self.oc.gonderilen)
        self.oc.msj["ses_eski"][:0] = [
            {"id": "idle_bg", "type": "idle", "outcome": "succeeded"},
            {"id": "a_bg", "type": "assistant", "content": [{"type": "text", "text": "Sınav bitti: 22/22."}]},
            {"id": "syn_bg", "type": "synthetic", "text": "<background-result>"},
        ]
        self.bot._isleri_yokla()
        self.bekle()
        self.assertEqual(len(self.oc.gonderilen), n + 1)
        hedef, metin = self.oc.gonderilen[n]
        self.assertEqual(hedef, asid)
        self.assertIn("22/22", metin)

    def test_silinen_is_oturumu_diger_isleri_kilitlemez(self):
        """Silinmiş bir iş oturumu (SessionNotFoundError) yoklama döngüsünü kırmamalı; sıradaki işin sonucu gelir,
        silinen iş izlemeden düşer ve kullanıcıya bir kez bildirilir."""
        asid = self._asistan_kur()
        self.oc.liste.append(oturum("ses_silinecek", "Silinecek iş", 1))
        self.cli("gonder", "ses_silinecek", "--metin", "uzun iş")
        self.cli("gonder", "ses_eski", "--metin", "kısa iş")
        self.oc.liste = [s for s in self.oc.liste if s["id"] != "ses_silinecek"]
        gercek_izinler = self.oc.izinler

        def izinler(sid):
            if sid == "ses_silinecek":
                raise OpenCodeHata(f"Session not found: {sid}", "SessionNotFoundError")
            return gercek_izinler(sid)
        self.oc.izinler = izinler
        self.bot._isleri_yokla()
        self.bekle()
        self.assertTrue(any(h == asid and "yanıt: kısa iş" in m for h, m in self.oc.gonderilen), self.oc.gonderilen)
        self.assertNotIn("ses_silinecek", self.durum.v.get("isler") or {})
        self.assertEqual(sum("Silinecek iş" in g["metin"] for g in self.tg.giden), 1, self.tg.giden)

    def test_gecici_hata_veren_is_atlanir_izlemede_kalir(self):
        self._asistan_kur()
        self.oc.liste.append(oturum("ses_gecici", "Geçici", 1))
        self.cli("gonder", "ses_gecici", "--metin", "a")
        self.cli("gonder", "ses_eski", "--metin", "b")
        gercek_izinler = self.oc.izinler

        def izinler(sid):
            if sid == "ses_gecici":
                raise OpenCodeHata("zaman aşımı")
            return gercek_izinler(sid)
        self.oc.izinler = izinler
        self.bot._isleri_yokla()
        self.bekle()
        self.assertTrue(any("yanıt: b" in m for _, m in self.oc.gonderilen))
        self.assertIn("ses_gecici", self.durum.v["isler"])

    def test_kuyruk_yeniden_okunmaz(self):
        self._asistan_kur()
        self.cli("gonder", "ses_eski", "--metin", "x")
        self.assertEqual(self.bot._isler_oku(), 1)
        self.assertEqual(self.bot._isler_oku(), 0)

    def test_okunan_kuyruk_bosaltilir(self):
        # İş metinleri diskte birikmez: tamamı okunan kuyruk boşalır, ofset başa döner, yeni iş yine okunur.
        self._asistan_kur()
        self.cli("gonder", "ses_eski", "--metin", "gizli iş metni")
        self.assertEqual(self.bot._isler_oku(), 1)
        self.assertEqual(C.kuyruk_yolu().stat().st_size, 0)
        self.assertEqual(self.durum.v["isler_ofset"], 0)
        self.cli("gonder", "ses_eski", "--metin", "y")
        self.assertEqual(self.bot._isler_oku(), 1)
        self.assertEqual(self.durum.v["isler"]["ses_eski"]["sonraki"][0]["metin"], "y")

    def test_yarim_satir_varken_kuyruk_bosaltilmaz(self):
        self._asistan_kur()
        self.cli("gonder", "ses_eski", "--metin", "x")
        with open(C.kuyruk_yolu(), "a", encoding="utf-8") as f:
            f.write('{"sid": "ses_yarim"')  # yazan henüz satırı bitirmedi
        self.assertEqual(self.bot._isler_oku(), 1)
        self.assertGreater(C.kuyruk_yolu().stat().st_size, 0)


class CliTest(AsistanOrtam):
    def test_model_ref(self):
        self.assertEqual(C.model_ref("a/b"), {"providerID": "a", "id": "b"})
        self.assertEqual(C.model_ref("a/b/c#max"), {"providerID": "a", "id": "b/c", "variant": "max"})
        with self.assertRaises(ValueError):
            C.model_ref("yalnizmodel")

    def test_liste_asistani_gostermez(self):
        self.msj("selam", mid=1)
        import io
        import contextlib
        cikti = io.StringIO()
        with contextlib.redirect_stdout(cikti):
            self.assertEqual(self.cli("liste"), 0)
        self.assertIn("ses_eski", cikti.getvalue())
        self.assertNotIn(self.durum.v["asistan_sid"], cikti.getvalue())

    def test_bos_metin_reddedilir(self):
        self.assertEqual(self.cli("ac", "--baslik", "x", "--metin", "  "), 1)
        self.assertEqual(self.oc.acilan, [])


class DurdurOC(BulunamazOC):
    """session.interrupt gibi: yalnız çalışan oturumda interrupted=True döner."""

    def __init__(self, oturumlar):
        super().__init__(oturumlar)
        self.calisan = set()
        self.durdurulan = []

    def durdur(self, sid):
        self.durdurulan.append(sid)
        if sid in self.calisan:
            self.calisan.discard(sid)
            return True
        return False


class DurdurTest(AsistanOrtam):
    def setUp(self):
        super().setUp()
        self.oc = DurdurOC([oturum("ses_is", "Uzun iş", 1), oturum("ses_bos", "Boşta iş", 2)])
        self.durum.v["asistan_sid"] = "ses_asistan"
        self.durum.kaydet()

    def calistir(self, *argv):
        import contextlib
        import io
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = self.cli(*argv)
        return rc, out.getvalue(), err.getvalue()

    def test_calisan_turu_durdurur_tek_satir(self):
        self.oc.calisan = {"ses_is"}
        rc, out, err = self.calistir("durdur", "ses_is")
        self.assertEqual(rc, 0, err)
        self.assertEqual(self.oc.durdurulan, ["ses_is"])
        self.assertEqual(out.count("\n"), 1)
        self.assertIn("durduruldu: ses_is", out)
        self.assertIn("Uzun iş", out)

    def test_calismayan_oturumda_acik_hata_ve_api_cagrilmaz(self):
        rc, out, err = self.calistir("durdur", "ses_bos")
        self.assertEqual(rc, 1)
        self.assertEqual(out, "")
        self.assertIn("çalışmıyor", err)
        self.assertEqual(err.count("\n"), 1)
        self.assertEqual(self.oc.durdurulan, [])

    def test_yaris_interrupted_false_hata(self):
        """Etkin listesinde görünüp kesme anında bitmiş tur: interrupted=false → durduruldu denmez."""
        self.oc.calisan = {"ses_is"}
        self.oc.durdur = lambda sid: False
        rc, out, err = self.calistir("durdur", "ses_is")
        self.assertEqual(rc, 1)
        self.assertIn("çalışan tur yoktu", err)

    def test_asistan_kendini_durduramaz(self):
        self.oc.calisan = {"ses_asistan"}
        rc, out, err = self.calistir("durdur", "ses_asistan")
        self.assertEqual(rc, 1)
        self.assertIn("asistan oturumu", err)
        self.assertEqual(self.oc.durdurulan, [])

    def test_olmayan_oturum_hata(self):
        rc, out, err = self.calistir("durdur", "ses_yok")
        self.assertEqual(rc, 1)
        self.assertIn("hata:", err)
        self.assertEqual(self.oc.durdurulan, [])

    def test_yardim_metninde_durdur(self):
        import contextlib
        import io
        out = io.StringIO()
        with contextlib.redirect_stdout(out), self.assertRaises(SystemExit):
            C.ana(["--help"], oc=self.oc)
        self.assertIn("durdur", out.getvalue())


class ModelDogrulamaTest(AsistanOrtam):
    """ac/model: geçersiz model, efor, ajan ya da dizin oturum AÇILMADAN reddedilir (yetim oturum kalmaz)."""

    def setUp(self):
        super().setUp()
        self.durum.v["asistan_sid"] = "ses_asistan"
        self.durum.kaydet()

    def sessiz(self, *argv):
        import contextlib
        import io
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = self.cli(*argv)
        return rc, out.getvalue(), err.getvalue()

    def test_model_ref_kirpar_ve_bos_parcayi_reddeder(self):
        self.assertEqual(C.model_ref(" a / b # high "), {"providerID": "a", "id": "b", "variant": "high"})
        for kotu in ("a/ ", " /b", "a/b# "):
            with self.assertRaises(ValueError):
                C.model_ref(kotu)

    def test_olmayan_model_acmadan_reddedilir(self):
        rc, _, err = self.sessiz("ac", "--baslik", "x", "--model", "claude-agent/yok", "--metin", "iş")
        self.assertEqual(rc, 1)
        self.assertIn("model yok", err)
        self.assertEqual(self.oc.acilan, [])

    def test_gecersiz_efor_acmadan_reddedilir(self):
        rc, _, err = self.sessiz("ac", "--baslik", "x", "--model", "claude-agent/sonnet#ultra", "--metin", "iş")
        self.assertEqual(rc, 1)
        self.assertIn("efor", err)
        self.assertIn("high", err)  # geçerli seçenekler hata iletisinde
        self.assertEqual(self.oc.acilan, [])

    def test_asistan_ajani_ile_oturum_acilamaz(self):
        rc, _, err = self.sessiz("ac", "--baslik", "x", "--ajan", "asistan", "--metin", "iş")
        self.assertEqual(rc, 1)
        self.assertEqual(self.oc.acilan, [])

    def test_ayar_disi_dizin_reddedilir(self):
        rc, _, err = self.sessiz("ac", "--baslik", "x", "--dizin", "/etc", "--metin", "iş")
        self.assertEqual(rc, 1)
        self.assertIn("dizin", err)
        self.assertEqual(self.oc.acilan, [])

    def test_gecerli_model_acilir(self):
        rc, out, err = self.sessiz("ac", "--baslik", "x", "--model", "claude-agent/opus#max", "--metin", "iş")
        self.assertEqual(rc, 0, err)
        self.assertEqual(self.oc.acilan[-1][1], {"providerID": "claude-agent", "id": "opus", "variant": "max"})

    def test_model_degistir_suren_oturum(self):
        rc, out, err = self.sessiz("model", "ses_eski", "claude-agent/opus#high")
        self.assertEqual(rc, 0, err)
        self.assertEqual(self.oc.degisen[-1], ("ses_eski", {"providerID": "claude-agent", "id": "opus", "variant": "high"}))
        self.assertEqual(out.count("\n"), 1)

    def test_model_degistir_asistan_kendine_yapamaz_ve_dogrular(self):
        rc, _, err = self.sessiz("model", "ses_asistan", "claude-agent/opus")
        self.assertEqual(rc, 1)
        rc, _, err = self.sessiz("model", "ses_eski", "claude-agent/yok")
        self.assertEqual(rc, 1)
        self.assertFalse(getattr(self.oc, "degisen", []))

    def test_durum_eforu_gosterir(self):
        self.oc.oturum("ses_eski")["model"] = {"providerID": "claude-agent", "id": "sonnet", "variant": "high"}
        rc, out, err = self.sessiz("durum", "ses_eski")
        self.assertEqual(rc, 0, err)
        self.assertIn("model: claude-agent/sonnet#high", out)

    def test_kota_komutu(self):
        eski = C.kota_metni
        C.kota_metni = lambda ayar, gruplar=None: "🟢 Claude 5 sa: %12"
        try:
            rc, out, err = self.sessiz("kota")
        finally:
            C.kota_metni = eski
        self.assertEqual(rc, 0, err)
        self.assertIn("Claude", out)


class ModellerTest(AsistanOrtam):
    def setUp(self):
        super().setUp()
        self.oc.MODELLER = [
            {"providerID": "claude-agent", "id": "sonnet", "variants": [{"id": "high"}]},
            {"providerID": "claude-agent", "id": "claude-sonnet-4-6"},
            {"providerID": "opencode-go", "id": "deepseek-v4.1-flash"},
            {"providerID": "evren-a", "id": "deepseek-v4.1-flash"},
            {"providerID": "evren-c", "id": "qwen3.8-flash-next"},
            {"providerID": "baska", "id": "m1"},
        ] + [{"providerID": "agy", "id": m} for m in C.AGY_MODELLERI]  # CLI arka ucunun verdiği agy modelleri
        self.eski_evren = C.evren_saglayicilari
        C.evren_saglayicilari = lambda ayar: {"evren-a", "evren-c", "evren-b"}

    def tearDown(self):
        C.evren_saglayicilari = self.eski_evren
        super().tearDown()

    def calistir(self, *argv):
        import contextlib
        import io
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = self.cli("modeller", *argv)
        self.assertEqual(rc, 0)
        return out.getvalue()

    def test_hesap_gruplari_sirasi_ve_agy(self):
        out = self.calistir()
        claude, go, agy, evren = (out.index(b) for b in ("# 1. Claude", "# 2. OpenCode Go", "# 3. agy", "# 4. Evren"))
        self.assertLess(claude, go)
        self.assertLess(go, agy)
        self.assertLess(agy, evren)
        self.assertIn("yalnız gerektiğinde", out[evren:])
        for m in ("gemini-4-neon-low", "gemini-4-neon-medium", "gemini-4-argon-medium", "gemini-4-hydrogen-high",
                  "gemini-3.8-flash-medium", "gemini-4-neon-high", "gemini-4-neon-xhigh"):
            self.assertIn(m, out[agy:evren])
        bolum = out[agy:evren]
        self.assertIn("indirme", next(s for s in bolum.splitlines() if s.startswith("agy/gemini-4-neon-high ")))
        self.assertIn("geliştirme", next(s for s in bolum.splitlines() if s.startswith("agy/gemini-4-neon-xhigh")))
        self.assertIn("evren-a/deepseek-v4.1-flash", out[evren:])
        self.assertIn("baska/m1", out)  # bilinmeyen sağlayıcı kaybolmaz

    def test_takma_ad_surumu_gorunur(self):
        """claude-agent/opus takma adı güncel sürüme çözülür (Opus 5.6); listede hangi sürüm olduğu yazar."""
        self.oc.MODELLER.append({"providerID": "claude-agent", "id": "opus", "name": "Claude Opus 5.6"})
        out = self.calistir()
        satir = next(s for s in out.splitlines() if s.startswith("claude-agent/opus"))
        self.assertIn("Claude Opus 5.6", satir)
        ham = next(s for s in self.calistir("--ham").splitlines() if s.startswith("claude-agent/opus"))
        self.assertIn("Claude Opus 5.6", ham)

    def test_oneri_isaretleri(self):
        out = self.calistir()
        satir = next(s for s in out.splitlines() if s.startswith("claude-agent/sonnet"))
        self.assertIn("günlük kod", satir)
        self.assertIn("efor: high", satir)

    def test_kapali_ve_sohbet_disi_modeller_gizlenir(self):
        self.oc.MODELLER = self.oc.MODELLER + [
            {"providerID": "opencode-go", "id": "kapali-model", "enabled": False},
            {"providerID": "opencode-go", "id": "gomme-model", "type": "embedding"},
        ]
        out = self.calistir()
        self.assertNotIn("kapali-model", out)
        self.assertNotIn("gomme-model", out)

    def test_ara_filtre_ve_ham(self):
        out = self.calistir("--ara", "qwen")
        self.assertIn("evren-c/qwen3.8-flash-next", out)
        self.assertNotIn("claude-agent/sonnet", out)
        ham = self.calistir("--ham")
        self.assertNotIn("#", ham)
        self.assertIn("baska/m1", ham)


if __name__ == "__main__":
    unittest.main()


class YetkiTest(AsistanOrtam):
    """asistan-oc yetki: tam yetki durumu (durum.json `tam_yetki` {oturum: bitiş}), salt okunur."""

    def calistir(self, *argv):
        import contextlib
        import io
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = self.cli(*argv)
        return rc, out.getvalue(), err.getvalue()

    def yaz(self, tam_yetki):
        self.durum.v["asistan_sid"] = "ses_asistan"
        self.durum.v["tam_yetki"] = tam_yetki
        self.durum.kaydet()

    def test_kapali(self):
        self.yaz({})
        rc, out, err = self.calistir("yetki")
        self.assertEqual((rc, out), (0, "tam yetki: kapalı\n"), err)

    def test_acik_bitis_ve_kalan(self):
        self.yaz({"ses_asistan": time.time() + 2 * 3600 + 30 * 60})
        rc, out, err = self.calistir("yetki")
        self.assertEqual(rc, 0, err)
        self.assertEqual(out.count("\n"), 1)
        self.assertIn("tam yetki: açık", out)
        self.assertIn("ses_asistan (asistan)", out)
        self.assertRegex(out, r"bitiş \d{2}:\d{2}")
        self.assertIn("kalan 2 sa 30 dk", out)

    def test_suresi_dolmus_kapali(self):
        self.yaz({"ses_asistan": time.time() - 5, "ses_eski": time.time() - 3600})
        rc, out, err = self.calistir("yetki")
        self.assertEqual(out, "tam yetki: kapalı\n")

    def test_gecersiz_degerler_sayilmaz_is_oturumu_gosterilir(self):
        self.yaz({"ses_asistan": True, "ses_x": "yarın", "ses_uzak": time.time() + 100 * 3600,
                  "ses_eski": time.time() + 600})
        rc, out, err = self.calistir("yetki")
        self.assertEqual(rc, 0, err)
        self.assertEqual(out.count("\n"), 1, out)
        self.assertIn("ses_eski | Eski iş", out)
        self.assertIn("kalan 10 dk", out)

    def test_oturum_suzgeci(self):
        self.yaz({"ses_eski": time.time() + 600})
        self.assertEqual(self.calistir("yetki", "ses_asistan")[1], "tam yetki: kapalı (ses_asistan)\n")
        self.assertIn("açık", self.calistir("yetki", "ses_eski")[1])

    def test_bozuk_dosya_cokmez_tek_satir(self):
        for icerik in ("{bozuk", '["liste"]', '{"tam_yetki": [1, 2]}'):
            (A.DURUM_DIZINI / "durum.json").write_text(icerik, encoding="utf-8")
            rc, out, err = self.calistir("yetki")
            self.assertEqual(rc, 1, icerik)
            self.assertEqual(out, "")
            self.assertEqual(err.count("\n"), 1, err)
            self.assertIn("okunamadı", err)

    def test_dosya_yoksa_kapali(self):
        (A.DURUM_DIZINI / "durum.json").unlink(missing_ok=True)
        self.assertEqual(self.calistir("yetki")[1], "tam yetki: kapalı\n")

    def test_sir_yazdirilmaz(self):
        self.durum.v.update(chat_id=987654321, user_id=123456789)
        self.yaz({"ses_asistan": time.time() + 600})
        rc, out, err = self.calistir("yetki")
        for sir in ("987654321", "123456789", "token"):
            self.assertNotIn(sir, out + err)

    def test_azami_sure_botla_ayni(self):
        from yonlendirici import bot
        self.assertEqual(C.TAM_YETKI_AZAMI_SAAT, bot.TAM_YETKI_AZAMI_SAAT)
