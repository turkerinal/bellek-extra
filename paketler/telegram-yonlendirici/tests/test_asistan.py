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

    def test_kuyruk_yeniden_okunmaz(self):
        self._asistan_kur()
        self.cli("gonder", "ses_eski", "--metin", "x")
        self.assertEqual(self.bot._isler_oku(), 1)
        self.assertEqual(self.bot._isler_oku(), 0)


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


if __name__ == "__main__":
    unittest.main()
