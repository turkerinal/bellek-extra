"""Formların (iş oturumunun soruları) Telegram'a iletilmesi ve oradan yanıtlanması."""

import unittest
from unittest import mock

from yonlendirici.opencode import OpenCodeHata

import test_yonlendirici as T


def secenek(ad, aciklama=""):
    return {"value": ad, "label": ad, "description": aciklama}


def form(fid="frm_1", sid="ses_cat", alanlar=None, soru=True):
    return {"id": fid, "sessionID": sid, "title": "Questions", "metadata": {"kind": "question"} if soru else {},
            "fields": alanlar or [{"key": "q0", "title": "Renk", "description": "Hangi renk?", "type": "string",
                                   "custom": True, "options": [secenek("Mavi", "deniz gibi"), secenek("Kırmızı")]}]}


class FormTest(unittest.TestCase):
    def setUp(self):
        T.BotTest.setUp(self)
        self.esle()
        self.bekleyen, self.yanitlar, self.durumlar = [], [], {}
        self.oc.bekleyen_formlar = lambda dizinler: list(self.bekleyen)
        self.oc.formlar = lambda sid: [f for f in self.bekleyen if f["sessionID"] == sid]
        self.oc.form = lambda sid, fid: {"state": {"status": self.durumlar.get(fid, "pending")}}
        self.oc.form_yanitla = self.yanitla

    tearDown = T.BotTest.tearDown
    msj = T.BotTest.msj
    esle = T.BotTest.esle
    bekle = T.BotTest.bekle

    def yanitla(self, sid, fid, yanit):
        self.yanitlar.append((sid, fid, yanit))
        self.bekleyen = [f for f in self.bekleyen if f["id"] != fid]
        self.durumlar[fid] = "answered"

    def telegram_isi(self, sid="ses_cat"):
        """Asistan Telegram'dan açtığı işi kuyruğa yazmış gibi."""
        from yonlendirici.asistan_cli import KUYRUK_ADI
        import json
        k = {"tur": "ac", "sid": sid, "mesaj_id": "msg_tg", "baslik": "iş", "metin": "iş", "gonderim_ms": 0}
        with open(self.durum.yol.parent / KUYRUK_ADI, "a", encoding="utf-8") as f:
            f.write(json.dumps(k) + "\n")
        self.bot._isler_oku()

    def sor(self, *a, **k):
        self.bekleyen.append(form(*a, **k))
        n = len(self.tg.giden)
        self.bot.form_ilet.tik()
        return self.tg.giden[n:]

    def son(self):
        """Form iletisinin güncel hâli: (metin, düğmeler)."""
        if self.tg.duzenlenen:
            _, metin, dugmeler = self.tg.duzenlenen[-1]
        else:
            g = self.tg.giden[-1]
            metin, dugmeler = g["metin"], g["dugmeler"]
        return metin, [d for satir in dugmeler or [] for d in satir]

    def bas(self, yazi, mid=None, kim=7, veri=None):
        self.n = getattr(self, "n", 500) + 1
        veri = veri or next(d["callback_data"] for d in self.son()[1] if yazi in d["text"])
        self.bot.isle({"update_id": self.n, "callback_query": {
            "id": "c", "from": {"id": kim}, "data": veri,
            "message": {"message_id": mid or self.ileti, "chat": {"id": 42}}}})
        return veri

    def yaz(self, metin, yanit, kim=7):
        self.n = getattr(self, "n", 500) + 1
        self.bot.isle(self.msj(metin, mid=self.n, yanit=yanit, kim=kim))

    def iletildi(self, **k):
        self.telegram_isi()
        yeni = self.sor(**k)
        self.assertEqual(len(yeni), 1, yeni)
        self.ileti = yeni[0]["id"]
        return yeni[0]

    # -------------------------------------------------------------- hangi sohbet
    def test_telegram_isinin_sorusu_dugmeli_ve_aciklamali_gelir(self):
        g = self.iletildi()
        for parca in ("Renk", "Hangi renk?", "1. Mavi", "deniz gibi", "2. Kırmızı"):
            self.assertIn(parca, g["metin"])
        self.assertIn("1. Mavi", self.son()[1][0]["text"])
        self.bot.form_ilet.tik()
        self.assertEqual(sum("❓" in x["metin"] for x in self.tg.giden), 1)

    def test_openchamber_sohbetinin_sorusu_orada_kalir(self):
        self.oc.msj["ses_cat"] = [{"id": "msg_oc", "type": "user", "text": "kendim"}]
        self.assertEqual(self.sor(), [])

    def test_son_ileti_telegramdan_ise_gelir_sonra_openchamberdan_ise_gelmez(self):
        self.bot.teslim("ses_cat", "devam", 5, __import__("yonlendirici.karar").karar.Karar("ses_cat", 1.0, "onay"))
        self.bekle()
        self.assertEqual(len(self.sor()), 1)
        self.oc.msj["ses_cat"].insert(0, {"id": "msg_oc", "type": "user", "text": "kendim"})
        self.assertEqual(self.sor(fid="frm_2"), [])

    def test_telegramdan_acilan_iste_alt_ajanin_sorusu_da_gelir(self):
        self.oc.liste.append({"id": "ses_alt", "parentID": "ses_cat", "title": "alt"})
        self.telegram_isi()
        self.assertEqual(len(self.sor(sid="ses_alt")), 1)

    def test_is_izlemeden_dustukten_ve_yeniden_baslatmadan_sonra_da_gelir(self):
        self.telegram_isi()
        self.bot._is_bitir("ses_cat", takip=True)
        yeni = type(self.bot)(self.tg, self.oc, self.ayar, type(self.durum)(self.durum.yol), uyku=lambda s: None)
        self.bekleyen.append(form())
        yeni.form_ilet.tik()
        self.assertIn("❓", self.tg.giden[-1]["metin"])

    def test_guncellemeden_once_baslayan_is_tohumlanir(self):
        self.durum.v["isler"] = {"ses_cat": {"sid": "ses_cat", "mesaj_id": "msg_eski"}}
        self.oc.msj["ses_cat"] = [{"id": "msg_eski", "type": "user", "text": "x"}]
        self.bot.form_ilet.tohumla()
        self.assertEqual(len(self.sor()), 1)

    # -------------------------------------------------------------- yanıtlama
    def test_tek_secim_bir_kez_gider(self):
        self.iletildi()
        veri = self.bas("Mavi")
        self.bas("", veri=veri)
        self.bot.form_ilet.tik()
        self.assertEqual(self.yanitlar, [("ses_cat", "frm_1", {"q0": "Mavi"})])
        metin, dugmeler = self.son()
        self.assertIn("Yanıtınız iletildi", metin)
        self.assertEqual(dugmeler, [])

    def test_yabanci_yanitlayamaz(self):
        self.iletildi()
        self.bas("Mavi", kim=999)
        self.yaz("yeşil", self.ileti, kim=999)
        self.assertEqual(self.yanitlar, [])

    def test_serbest_metin_yanitlayarak(self):
        self.iletildi()
        self.bas("Yazarak")
        istem = self.tg.giden[-1]
        self.assertEqual(istem["dugmeler"], {"force_reply": True})
        onceki = len(self.oc.gonderilen)
        self.yaz("mor", istem["id"])
        self.assertEqual(self.yanitlar, [("ses_cat", "frm_1", {"q0": "mor"})])
        self.assertEqual(len(self.oc.gonderilen), onceki)  # asistana gitmedi

    def test_coklu_secim_ve_birden_cok_soru(self):
        self.iletildi(alanlar=[
            {"key": "q0", "title": "Parçalar", "type": "multiselect", "custom": True,
             "options": [secenek("A", "birinci"), secenek("B"), secenek("C")]},
            {"key": "q1", "title": "Ad", "type": "string"},
            {"key": "q2", "title": "Sayı", "type": "integer", "maximum": 5},
            {"key": "q3", "title": "Emin misin", "type": "boolean"}])
        self.assertIn("Soru 1/4", self.son()[0])
        self.bas("Tamam")  # hiç seçim yok: ilerlemez
        self.bas("A")
        self.bas("B")
        self.bas("C")
        self.bas("B")
        self.yaz("D", self.ileti)
        self.bas("Tamam")
        self.assertIn("Soru 2/4", self.son()[0])
        self.yaz("deneme", self.ileti)
        self.yaz("9", self.ileti)  # sınır dışı
        self.yaz("3", self.ileti)
        self.bas("Evet")
        self.assertEqual(self.yanitlar, [])  # özet: önce onay
        self.assertIn("A, C, D", self.son()[0])
        self.bas("Geri")
        self.bas("Hayır")
        self.bas("Gönder")
        self.assertEqual(self.yanitlar, [("ses_cat", "frm_1",
                                          {"q0": ["A", "C", "D"], "q1": "deneme", "q2": 3, "q3": False})])

    def test_kosullu_soru_ve_eski_dugme(self):
        self.iletildi(alanlar=[
            {"key": "q0", "title": "Tür", "type": "string", "options": [secenek("basit"), secenek("ayrıntılı")]},
            {"key": "q1", "title": "Not", "type": "string", "when": [{"key": "q0", "op": "eq", "value": "ayrıntılı"}]}])
        eski = self.bas("basit")
        self.assertEqual(self.yanitlar, [("ses_cat", "frm_1", {"q0": "basit"})])
        self.bas("", veri=eski)
        self.assertEqual(len(self.yanitlar), 1)

    def test_baska_yerden_yanitlanan_ve_suresi_dolan_kapanir(self):
        for durum, beklenen in (("answered", "Başka yerden"), ("cancelled", "süresi doldu")):
            fid = f"frm_{durum}"
            self.telegram_isi()
            self.ileti = self.sor(fid=fid)[0]["id"]
            veri = next(d["callback_data"] for satir in self.tg.giden[-1]["dugmeler"] for d in satir)
            self.bekleyen, self.durumlar[fid] = [], durum
            self.bot.form_ilet.tik()
            metin, dugmeler = self.son()
            self.assertIn(beklenen, metin)
            self.assertEqual(dugmeler, [])
            self.bas("", veri=veri)
            self.assertEqual(self.yanitlar, [])

    def test_gec_kalan_yanit_ve_gonderim_hatasi(self):
        self.iletildi()

        def patla(*a, etiket=""):
            raise OpenCodeHata("zaman aşımı", etiket)

        self.oc.form_yanitla = patla
        self.bas("Mavi")
        self.assertTrue(any("gönderilemedi" in g["metin"] for g in self.tg.giden))
        self.oc.form_yanitla = lambda *a: patla(etiket="FormAlreadySettledError")
        self.bas("Mavi")
        metin, dugmeler = self.son()
        self.assertIn("zaten", metin)
        self.assertEqual(dugmeler, [])

    def test_uzun_aciklama_kirpilmaz(self):
        uzun = "ç" * 5000 + " SON"
        self.telegram_isi()
        yeni = self.sor(alanlar=[{"key": "q0", "title": "Uzun", "type": "string",
                                  "options": [secenek("Tamam", uzun)]}])
        self.assertIn(" SON", yeni[0]["metin"])
        self.assertLess(len(yeni[-1]["metin"]), 3600)
        self.assertTrue(yeni[-1]["dugmeler"])

    def test_bekleyen_listesinde_gorunur(self):
        self.iletildi()
        self.bot.bekleyen_komutu(9)
        yeni = self.tg.giden[-1]
        self.assertIn("Hangi renk?", yeni["metin"])
        self.assertEqual(yeni["yanitla"], self.ileti)
        self.assertTrue(yeni["dugmeler"])  # aynı form, çalışan düğmeleriyle aşağıya taşınır
        self.assertEqual([k["mesaj_id"] for _, k in self.bot.form_ilet.acik_sorular()], [yeni["id"]])


class TurSonuSorusuTest(unittest.TestCase):
    """CLI oturumunun ve öteki cihaz işinin sorusu: form yok, yanıt aynı oturuma/işe yeni ileti olarak gider."""

    SORULAR = [{"soru": "Hangisi?", "secenekler": ["A", "B"], "coklu": False}]
    setUp, tearDown = FormTest.setUp, FormTest.tearDown
    msj, esle, bekle, yanitla, son, bas = (FormTest.msj, FormTest.esle, FormTest.bekle, FormTest.yanitla,
                                           FormTest.son, FormTest.bas)

    def test_cli_turu_soruyla_bitince_form_olur(self):
        import tempfile
        from pathlib import Path
        from yonlendirici import cli_oturum as C
        kok = Path(tempfile.mkdtemp(dir=self.durum.yol.parent))
        kasa = kok / "kasa"
        kasa.mkdir()
        import json
        (kasa / "bellek").write_text(
            "#!/usr/bin/env python3\nimport sys\nif sys.argv[2] == 'yonerge':\n    print('BICIM')\nelse:\n    print(%r)\n"
            % json.dumps({"metin": "Özet", "sorular": self.SORULAR}), encoding="utf-8")
        (kasa / "bellek").chmod(0o755)
        depo = C.Depo(kok / "depo")
        sid = "cc_0123456789ab"
        depo.dizin(sid).mkdir(parents=True)
        depo.meta_yaz(sid, {"id": sid, "model": {"providerID": C.CLAUDE_SAGLAYICI, "id": "opus"}, "time": {}})
        depo.mesaj_ekle(sid, {"type": "user", "text": "iş"})
        istemler = []

        class Surucu:
            def __init__(self, *a):
                pass

            def tur(self, metin):
                istemler.append(metin)
                return "ham yanıt", "succeeded"

        with mock.patch.object(C, "ClaudeSurucu", Surucu):
            C.tur_isle(sid, [{"text": "iş"}], depo, {"bellek_vault": str(kasa)})
        self.assertIn("BICIM", istemler[0])
        uc = C.CliArkaUc(depo=depo)
        [f] = uc.bekleyen_formlar([])
        self.assertEqual(([a["title"] for a in f["fields"]], uc.form(sid, f["id"])["state"]["status"]),
                         (["Hangisi?"], "pending"))
        depo.kuyruga_ekle(sid, {"id": "m2", "type": "user", "text": "A"})
        self.assertEqual((uc.formlar(sid), uc.form(sid, f["id"])["state"]["status"]), ([], "answered"))

    def test_is_sorusu_dugmeyle_yanitlanir_ve_isi_surdurur(self):
        from yonlendirici import cihazlar
        r = {"id": "2026-12-27-1200-yedek-x-abcdef", "baslik": "x", "sorular": self.SORULAR}
        self.bot.form_ilet.is_sor(r, None)
        self.ileti = self.tg.giden[-1]["id"]
        self.bot.form_ilet.is_sor(r, None)  # ikinci bildirimde yinelenmez
        self.assertEqual(self.tg.giden[-1]["id"], self.ileti)
        self.bot.form_ilet.tik()  # sunucuda form yok diye kapanmaz
        with mock.patch.object(cihazlar, "durum", return_value={}), mock.patch.object(cihazlar, "is_bul", return_value=r), \
                mock.patch.object(cihazlar, "surdur", return_value={"id": "yeni"}) as surdur, \
                mock.patch.object(self.bot, "_kutu_c", {"rol": "tek", "ad": "a", "es_ad": "yedek"}):
            self.bas("A")
        self.assertIn("yeni", self.bot.durum.v["kutu_isler"])  # süren işin sonucu da izlenir
        self.assertIn("- Hangisi?: A", surdur.call_args.args[2])
        self.assertEqual(self.yanitlar, [])

if __name__ == "__main__":
    unittest.main()
