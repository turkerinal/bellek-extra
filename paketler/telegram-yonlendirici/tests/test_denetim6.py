"""2026-12-08 asistan denetiminin açık maddeleri (docs/denetim-2026-12-08-birlesik.md): B4-B6 düz "dur" ve durdurulan
işin yaşam döngüsü, C6 güvenli metin taşıma, D hata yolları (düğme bağlama, kuyruk yarışları, ileti hataları,
takip penceresi, liste, opencode.py, durum şeması)."""

import contextlib
import io
import json
import os
import time
import unittest

from test_asistan import AsistanOrtam, DurdurOC
from test_yonlendirici import oturum

from yonlendirici import asistan_cli as C
from yonlendirici import ayar as A
from yonlendirici import bot as B
from yonlendirici import cihazlar as CIHAZ
from yonlendirici.opencode import OpenCode, OpenCodeHata

KOMUTLU = "İş hazır; yayınlamak için:\n\n```bash\ngit push\n```"
TAM_YETKI = "Hazırım.\n\nDevam etmek için tam yetki verir misiniz?"


class SabitOC(DurdurOC):
    """Asistan oturumu test için belirlenen sabit yanıtı verir; diğer oturumlar SahteOC gibi yankılar."""

    def __init__(self, oturumlar):
        super().__init__(oturumlar)
        self.sabit = {}

    def gonder(self, sid, metin, mesaj_id=None):
        r = super().gonder(sid, metin, mesaj_id)
        if sid in self.sabit:
            self.msj[sid][1]["content"] = [{"type": "text", "text": self.sabit[sid]}]
        return r


class Ortam6(AsistanOrtam):
    def setUp(self):
        super().setUp()
        self.oc = SabitOC([oturum("ses_eski", "Eski iş", 1), oturum("ses_is", "Uzun iş", 2)])
        self.oc.oturum("ses_is")["location"] = {"directory": "/proje/is"}
        self.bot.oc = self.oc

    def cli_sessiz(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = self.cli(*argv)
        return rc, out.getvalue(), err.getvalue()

    def dur(self, yanit=None, mid=50, metin="dur"):
        m = {"message_id": mid, "chat": {"id": 42, "type": "private"}, "from": {"id": 7}, "text": metin}
        if yanit is not None:
            m["reply_to_message"] = {"message_id": yanit}
        self.bot.isle({"update_id": mid, "message": m})
        self.bekle()

    def asistan_kur(self):
        self.msj("selam", mid=1)
        return self.durum.v["asistan_sid"]


# ---------------------------------------------------------------- B4-B6 düz "dur" ve kaldırılan /dur
class DurTest(Ortam6):
    def test_dur_istegi_mi_ayrimi(self):
        for iyi in ("dur", "Dur", "DUR!", "dur.", "  dur  "):
            self.assertTrue(B.dur_istegi_mi(iyi), iyi)
        for kotu in ("durum nedir?", "dur bir dakika", "durdur şunu", "evet ama dur", "dur?", "", "duraklama"):
            self.assertFalse(B.dur_istegi_mi(kotu), kotu)

    def test_kaldirilan_dur_ve_durdur_oturum_acmaz_asistana_gitmez_durdurmaz(self):
        # oturum yokken
        for i, komut in enumerate(("/dur", "/durdur", "/Dur", "/DURDUR@bot", "/dur bir sey"), 1):
            self.dur(mid=10 + i, metin=komut)
            self.assertEqual(self.oc.acilan, [], komut)
            self.assertEqual(self.oc.durdurulan, [], komut)
            self.assertEqual(self.oc.gonderilen, [], komut)
            self.assertIn("kaldırıldı", self.tg.giden[-1]["metin"], komut)
            self.assertIn('"dur"', self.tg.giden[-1]["metin"], komut)
        # iş oturumu çalışırken ve yanıtlansa bile eski /dur sessizce iş açmaz/iletmez
        asid = self.asistan_kur()
        self.oc.calisan = {"ses_is", asid}
        self.durum.esle([30], "ses_is")
        n_gonderilen = len(self.oc.gonderilen)
        self.dur(yanit=30, mid=40, metin="/dur")
        self.assertEqual(self.oc.durdurulan, [])
        self.assertEqual(len(self.oc.gonderilen), n_gonderilen)
        self.assertIn("kaldırıldı", self.tg.giden[-1]["metin"])

    def test_b4_is_oturumu_iletisine_yanit_dur_o_isi_durdurur(self):
        asid = self.asistan_kur()
        self.oc.calisan = {"ses_is", asid}
        self.durum.esle([30], "ses_is")
        n_oc = len(self.oc.gonderilen)
        self.dur(yanit=30)
        self.assertEqual(self.oc.durdurulan, ["ses_is"])
        self.assertEqual(len(self.oc.gonderilen), n_oc)  # iş iletisine yanıt asistana gitmez
        self.assertIn("Uzun iş", self.tg.giden[-1]["metin"])
        self.assertIn("Durduruldu", self.tg.giden[-1]["metin"])

    def test_b4_asistan_iletisine_yanit_dur_asistani_durdurur(self):
        asid = self.asistan_kur()
        self.oc.calisan = {asid}
        self.durum.esle([31], asid)
        n_oc = len(self.oc.gonderilen)
        self.dur(yanit=31)
        self.assertEqual(self.oc.durdurulan, [asid])
        self.assertEqual(len(self.oc.gonderilen), n_oc + 1)
        hedef, giden = self.oc.gonderilen[-1]
        self.assertEqual(hedef, asid)
        self.assertTrue(giden.startswith("dur"))
        self.assertIn("[Bot notu — kullanıcı yazmadı]", giden)
        self.assertIn("çalışan asistan turunu durdurdu", giden)

    def test_b4_bosta_asistan_varken_duz_dur_baska_isi_tahmin_etmez_ve_asistana_iletir(self):
        asid = self.asistan_kur()
        self.cli_sessiz("gonder", "ses_is", "--metin", "uzun iş")
        self.bot._isler_oku()
        self.oc.calisan = {"ses_is"}
        cagrilar = []
        self.oc.durdur = lambda sid: (cagrilar.append(sid), sid == "ses_is")[1]
        n_tg, n_oc = len(self.tg.giden), len(self.oc.gonderilen)
        self.dur(mid=55)
        self.assertEqual(cagrilar, [asid])
        self.assertNotIn("ses_is", cagrilar)  # bot başka işi tahmin edip durdurmaz
        # asistan boşta olduğundan "dur" asistana normal yoldan iletilir (süren işi asistan durdurabilir)
        self.assertEqual(len(self.oc.gonderilen), n_oc + 1)
        self.assertEqual(self.oc.gonderilen[-1][0], asid)
        self.assertTrue(self.oc.gonderilen[-1][1].startswith("dur"))
        self.assertFalse(any("Durdurulacak bir şey yok" in g["metin"] for g in self.tg.giden[n_tg:]))
        self.assertNotEqual(asid, "ses_is")

    def test_duz_dur_mesgul_asistani_keser_ve_baglamla_iletir(self):
        asid = self.asistan_kur()
        self.oc.calisan = {asid}
        n_oc = len(self.oc.gonderilen)
        self.dur(mid=56)
        self.assertEqual(self.oc.durdurulan, [asid])
        self.assertTrue(any("Durduruldu" in g["metin"] for g in self.tg.giden))
        self.assertEqual(len(self.oc.gonderilen), n_oc + 1)
        hedef, giden = self.oc.gonderilen[-1]
        self.assertEqual(hedef, asid)
        self.assertTrue(giden.startswith("dur"))
        self.assertIn("[Bot notu — kullanıcı yazmadı] Bot bu \"dur\" üzerine çalışan asistan turunu durdurdu", giden)

    def test_duz_dur_durdurma_hatasinda_bildirir_ve_iletiyi_kaybetmez(self):
        asid = self.asistan_kur()

        def bozuk(sid):
            raise OpenCodeHata("kesilemedi")

        self.oc.durdur = bozuk
        n_oc = len(self.oc.gonderilen)
        self.dur(mid=57)
        self.assertTrue(any("Durdurulamadı: kesilemedi" in g["metin"] for g in self.tg.giden))
        self.assertEqual(len(self.oc.gonderilen), n_oc + 1)
        hedef, giden = self.oc.gonderilen[-1]
        self.assertEqual(hedef, asid)
        self.assertTrue(giden.startswith("dur"))
        self.assertIn("[Bot notu — kullanıcı yazmadı]", giden)
        self.assertIn("kesilemedi", giden)

    def test_duz_dur_acik_soru_varken_otomatik_onay_verilmez_ve_baglam_korunur(self):
        asid = self.asistan_kur()
        self.bot.tam_yetki_ver(asid)
        self.durum.v["bekleyen"]["b_q"] = {
            "tur": "evet", "oturum": asid, "soru": "Sürümü göndereyim mi?",
            "ileti": "Sürümü göndereyim mi?", "mesaj_id": 62, "t": time.time(),
        }
        self.durum.v["son_yanit_ileti"] = 62
        self.durum.v["oto_onay_sayisi"] = 2
        self.durum.esle([62], asid)
        basla = time.time() - 5
        self.dur(yanit=62, mid=63)
        # soru açık kalır, otomatik onay verilmez
        self.assertIn("b_q", self.durum.v["bekleyen"])
        self.assertEqual(self.durum.v["oto_onay_sayisi"], 0)
        self.assertGreater(self.durum.v["son_ileti"], basla)
        # ileti açık soru bağlamı ve bot notuyla asistana iletilir
        hedef, giden = self.oc.gonderilen[-1]
        self.assertEqual(hedef, asid)
        self.assertIn("[Onay kaydı #b_q", giden)
        self.assertIn("Sürümü göndereyim mi?", giden)
        self.assertIn("[Bot notu — kullanıcı yazmadı]", giden)
        # aynı tur için otomatik onay denendiğinde düğme kalır
        kayit = {"sid": asid, "mesaj_id": "m_oto_q", "metin": "x", "mid": 62, "durum_mid": None,
                 "gonderim_ms": 0, "basla": basla}
        n_tg = len(self.tg.giden)
        self.assertTrue(self.bot._yanit_teslim(
            kayit, "Sürümü göndereyim mi?\n\n[[onay:otomatik]]", "succeeded", "a_oto_q"))
        self.assertTrue(self.tg.giden[n_tg]["dugmeler"])
        self.assertFalse(any("bot kendiliğinden" in m for _, m in self.oc.gonderilen))

    def test_b5_asistan_oturumu_yokken_dur_son_aktif_oturum_acmaz(self):
        for komut in ("dur", "/son", "/aktif"):
            self.bot.isle({"update_id": 1, "message": {"message_id": 1, "chat": {"id": 42, "type": "private"},
                                                       "from": {"id": 7}, "text": komut}})
            self.assertEqual(self.oc.acilan, [], komut)
            self.assertIn("oturumu yok", self.tg.giden[-1]["metin"], komut)
            if komut == "dur":
                self.assertIn("/calisan", self.tg.giden[-1]["metin"])

    def test_duz_dur_ve_hayir_otomatik_onayi_keser(self):
        asid = self.asistan_kur()
        self.bot.tam_yetki_ver(asid)
        basla = time.time() - 10
        kayit = {"sid": asid, "mesaj_id": "m_oto", "metin": "x", "mid": 5, "durum_mid": None,
                 "gonderim_ms": 0, "basla": basla}
        soru = "Testler geçti. Sürümü gönderip botu yeniden başlatayım mı?\n\n[[onay:otomatik]]"
        # 1) Düz "dur" araya girince otomatik onay kesilir (düğme kalır, onay gönderilmez)
        self.durum.v["oto_onay_sayisi"] = 2
        self.dur(mid=70, metin="dur")
        self.assertEqual(self.durum.v["oto_onay_sayisi"], 0)
        self.assertGreater(self.durum.v["son_ileti"], basla)
        n_tg, n_oc = len(self.tg.giden), len(self.oc.gonderilen)
        self.assertTrue(self.bot._yanit_teslim(kayit, soru, "succeeded", "a_oto_1"))
        self.assertTrue(self.tg.giden[n_tg]["dugmeler"])
        self.assertEqual(len(self.oc.gonderilen), n_oc)
        # 2) Açık soru varken yazılan "hayır" hem soruyu reddeder hem eşzamanlı otomatik onayı keser
        self.durum.v["bekleyen"].clear()
        basla2 = time.time() + 0.01
        time.sleep(0.02)
        self.durum.v["bekleyen"]["b_evet"] = {
            "tur": "evet", "oturum": asid, "soru": "Başka iş başlatayım mı?",
            "ileti": "Başka iş başlatayım mı?", "mesaj_id": 60, "t": time.time(),
        }
        self.durum.v["son_yanit_ileti"] = 60
        self.durum.v["oto_onay_sayisi"] = 3
        self.dur(mid=71, metin="hayır")
        self.assertNotIn("b_evet", self.durum.v["bekleyen"])
        self.assertEqual(self.durum.v["oto_onay_sayisi"], 0)
        self.assertGreater(self.durum.v["son_ileti"], basla2)
        kayit2 = {**kayit, "mesaj_id": "m_oto2", "basla": basla2}
        n_tg2 = len(self.tg.giden)
        self.assertTrue(self.bot._yanit_teslim(kayit2, soru, "succeeded", "a_oto_2"))
        self.assertTrue(self.tg.giden[n_tg2]["dugmeler"])
        self.assertFalse(any("bot kendiliğinden" in m for _, m in self.oc.gonderilen))

    def test_uzak_ise_yanit_dur_devam_isi_acmaz_durdurma_ister(self):
        import unittest.mock as mock
        asid = self.asistan_kur()
        self.assertTrue(asid)
        durdurulan = []
        surdurulen = []
        iid = "2026-12-30-0100-abc123"
        sahte_is = {"id": iid, "yapan_ad": "sunucu", "baslik": "Uzak iş", "durum": "suruyor"}
        with mock.patch.object(self.bot, "kutu_bul", return_value={"ad": "laptop", "rol": "tek", "es_ad": "sunucu"}), \
             mock.patch.object(self.bot, "kutu_gerek", return_value={"ad": "laptop", "rol": "tek", "es_ad": "sunucu"}), \
             mock.patch.object(CIHAZ, "durum", return_value={"isler": [sahte_is]}), \
             mock.patch.object(CIHAZ, "is_bul", return_value=sahte_is), \
             mock.patch.object(CIHAZ, "is_durdur", side_effect=lambda c, i: durdurulan.append(i)), \
             mock.patch.object(CIHAZ, "surdur", side_effect=lambda *a, **k: surdurulen.append((a, k))):
            m = {"message_id": 80, "chat": {"id": 42, "type": "private"}, "from": {"id": 7}, "text": "dur",
                 "reply_to_message": {"message_id": 79, "from": {"is_bot": True},
                                      "text": f"sunucu · Uzak iş\nİş: {iid}"}}
            self.bot.isle({"update_id": 80, "message": m})
            self.assertEqual(durdurulan, [iid])
            self.assertEqual(surdurulen, [])
            self.assertIn("durdurma isteği", self.tg.giden[-1]["metin"])
            # iki cihazlı düzen (_cihaza_yonlendir)
            self.bot.cihaz = {"ad": "laptop", "rol": "ana", "es_ad": "sunucu"}
            try:
                m2 = {**m, "message_id": 81}
                self.bot.isle({"update_id": 81, "message": m2})
            finally:
                self.bot.cihaz = None
            self.assertEqual(durdurulan, [iid, iid])
            self.assertEqual(surdurulen, [])

    def test_duz_hayir_acik_soru_yokken_asistana_gider_ve_oto_onayi_keser(self):
        asid = self.asistan_kur()
        self.bot.tam_yetki_ver(asid)
        self.durum.v["oto_onay_sayisi"] = 2
        basla = time.time() - 5
        self.dur(mid=75, metin="hayır")
        self.assertEqual(self.oc.gonderilen[-1][0], asid)
        self.assertTrue(self.oc.gonderilen[-1][1].startswith("hayır"))
        self.assertEqual(self.durum.v["oto_onay_sayisi"], 0)
        self.assertGreater(self.durum.v["son_ileti"], basla)

    def test_duz_dur_form_yaniti_olarak_gonderilmez(self):
        import unittest.mock as mock
        asid = self.asistan_kur()
        self.oc.calisan = {asid}
        with mock.patch.object(self.bot.form_ilet, "metin_yaniti", return_value=True) as form_mock:
            self.dur(yanit=90, mid=91, metin="dur")
            form_mock.assert_not_called()
        self.assertEqual(self.oc.durdurulan, [asid])

    def test_bitmis_is_ozetine_dur_asistani_keser_ve_iletir(self):
        asid = self.asistan_kur()
        self.durum.esle([92], "ses_is")
        self.oc.calisan = {asid}
        cagrilar = []
        self.oc.durdur = lambda sid: (cagrilar.append(sid), sid == asid)[1]
        n_oc = len(self.oc.gonderilen)
        self.dur(yanit=92, mid=93)
        self.assertEqual(cagrilar, ["ses_is", asid])
        self.assertTrue(any("çalışan tur yoktu" in g["metin"] for g in self.tg.giden))
        self.assertTrue(any("Durduruldu" in g["metin"] for g in self.tg.giden))
        self.assertEqual(len(self.oc.gonderilen), n_oc + 1)
        hedef, giden = self.oc.gonderilen[-1]
        self.assertEqual(hedef, asid)
        self.assertIn("Yanıtlanan 'Uzun iş' (ses_is) oturumunda çalışan tur yoktu.", giden)
        self.assertIn("çalışan asistan turunu durdurdu", giden)

    def test_otomatik_onaylanmis_is_ozetine_dur(self):
        asid = self.asistan_kur()
        self.bot.tam_yetki_ver(asid)
        self.durum.v["oto_onay_sayisi"] = 2
        self.durum.esle([95], "ses_is")
        self.oc.calisan = {asid}
        cagrilar = []
        self.oc.durdur = lambda sid: (cagrilar.append(sid), sid == asid)[1]
        basla = time.time() - 5
        self.dur(yanit=95, mid=96)
        self.assertEqual(cagrilar, ["ses_is", asid])
        self.assertEqual(self.durum.v["oto_onay_sayisi"], 0)
        self.assertGreater(self.durum.v["son_ileti"], basla)
        hedef, giden = self.oc.gonderilen[-1]
        self.assertEqual(hedef, asid)
        self.assertIn("[Bot notu — kullanıcı yazmadı]", giden)
        self.assertIn("çalışan asistan turunu durdurdu", giden)
        kayit = {"sid": asid, "mesaj_id": "m_oto_is", "metin": "x", "mid": 95, "durum_mid": None,
                 "gonderim_ms": 0, "basla": basla}
        n_tg = len(self.tg.giden)
        self.assertTrue(self.bot._yanit_teslim(
            kayit, "İşi başlatayım mı?\n\n[[onay:otomatik]]", "succeeded", "a_oto_is"))
        self.assertTrue(self.tg.giden[n_tg]["dugmeler"])

    def test_is_durdurma_hatasinda_asistan_kesilir_ve_ileti_kaybolmaz(self):
        asid = self.asistan_kur()
        self.durum.esle([97], "ses_is")
        cagrilar = []

        def durdur(sid):
            cagrilar.append(sid)
            if sid == "ses_is":
                raise OpenCodeHata("bağlantı koptu")
            return True

        self.oc.durdur = durdur
        n_oc = len(self.oc.gonderilen)
        self.dur(yanit=97, mid=98)
        self.assertEqual(cagrilar, ["ses_is", asid])
        self.assertTrue(any("Durdurulamadı: bağlantı koptu" in g["metin"] for g in self.tg.giden))
        self.assertTrue(any("Durduruldu" in g["metin"] for g in self.tg.giden))
        self.assertEqual(len(self.oc.gonderilen), n_oc + 1)
        hedef, giden = self.oc.gonderilen[-1]
        self.assertEqual(hedef, asid)
        self.assertIn("bağlantı koptu", giden)
        self.assertIn("çalışan asistan turunu durdurdu", giden)

    def test_eski_ve_etkin_asistan_birlikte_calisirken_dur(self):
        asid = self.asistan_kur()
        self.oc.oturum("ses_eski")["title"] = "Eski Asistan"
        with self.durum.kilit:
            self.durum.v.setdefault("asistan_oturumlari", {})["opencode"] = "ses_eski"
            self.durum.v["asistan_oturumlari"]["claude-code"] = asid
            self.durum.kaydet()
        self.durum.esle([99], "ses_eski")
        self.oc.calisan = {"ses_eski", asid}
        self.dur(yanit=99, mid=100)
        self.assertEqual(self.oc.durdurulan, ["ses_eski", asid])
        hedef, giden = self.oc.gonderilen[-1]
        self.assertEqual(hedef, asid)
        self.assertIn("'Eski Asistan' (ses_eski)", giden)
        self.assertIn(f"({asid})", giden)
        self.assertIn("çalışan asistan turunu durdurdu", giden)

    def test_bitmis_ve_hatali_uzak_ise_dur_asistani_keser_ve_iletir(self):
        import unittest.mock as mock
        asid = self.asistan_kur()
        iid_bitti = "2026-12-30-0100-bit001"
        iid_hata = "2026-12-30-0100-err002"
        is_bitti = {"id": iid_bitti, "yapan_ad": "sunucu", "baslik": "Biten iş", "durum": "bitti"}
        is_hata = {"id": iid_hata, "yapan_ad": "sunucu", "baslik": "Hatalı iş", "durum": "suruyor"}
        durdurulan = []
        self.oc.calisan = {asid}
        with mock.patch.object(self.bot, "kutu_bul", return_value={"ad": "laptop", "rol": "tek", "es_ad": "sunucu"}), \
             mock.patch.object(self.bot, "kutu_gerek", return_value={"ad": "laptop", "rol": "tek", "es_ad": "sunucu"}), \
             mock.patch.object(CIHAZ, "durum", return_value={"isler": [is_bitti, is_hata]}), \
             mock.patch.object(CIHAZ, "is_bul", side_effect=lambda d, i: is_bitti if i == iid_bitti else is_hata), \
             mock.patch.object(CIHAZ, "is_durdur", side_effect=lambda c, i: (_ for _ in ()).throw(CIHAZ.CihazHata("kutu kapalı"))
                               if i == iid_hata else durdurulan.append(i)):
            # 1) Bitmiş uzak iş: is_durdur çağrılmaz, "durdurma isteği" denmez, asistan kesilir ve ileti ulaşır
            n_tg, n_oc = len(self.tg.giden), len(self.oc.gonderilen)
            m1 = {"message_id": 110, "chat": {"id": 42, "type": "private"}, "from": {"id": 7}, "text": "dur",
                  "reply_to_message": {"message_id": 109, "from": {"is_bot": True},
                                       "text": f"sunucu · Biten iş\nİş: {iid_bitti}"}}
            self.bot.isle({"update_id": 110, "message": m1})
            self.assertEqual(durdurulan, [])
            self.assertFalse(any("durdurma isteği" in g["metin"] for g in self.tg.giden[n_tg:]))
            self.assertTrue(any("zaten bitmiş" in g["metin"] for g in self.tg.giden[n_tg:]))
            self.assertEqual(self.oc.durdurulan, [asid])
            self.assertEqual(len(self.oc.gonderilen), n_oc + 1)
            self.assertEqual(self.oc.gonderilen[-1][0], asid)
            self.assertIn("[Bot notu — kullanıcı yazmadı]", self.oc.gonderilen[-1][1])
            self.assertIn("uzak işi zaten bitmiş", self.oc.gonderilen[-1][1])
            # 2) Uzak durdurma hatası: hata bildirilir, asistan kesilir ve ileti kaybolmaz
            n_tg2, n_oc2 = len(self.tg.giden), len(self.oc.gonderilen)
            m2 = {"message_id": 112, "chat": {"id": 42, "type": "private"}, "from": {"id": 7}, "text": "dur",
                  "reply_to_message": {"message_id": 111, "from": {"is_bot": True},
                                       "text": f"sunucu · Hatalı iş\nİş: {iid_hata}"}}
            self.bot.isle({"update_id": 112, "message": m2})
            self.assertTrue(any("Durdurulamadı: kutu kapalı" in g["metin"] for g in self.tg.giden[n_tg2:]))
            self.assertEqual(self.oc.durdurulan, [asid, asid])
            self.assertEqual(len(self.oc.gonderilen), n_oc2 + 1)
            self.assertEqual(self.oc.gonderilen[-1][0], asid)
            self.assertIn("[Bot notu — kullanıcı yazmadı]", self.oc.gonderilen[-1][1])
            self.assertIn("kutu kapalı", self.oc.gonderilen[-1][1])

    def test_is_iletisine_dur_siradaki_ek_isleri_de_durdurur(self):
        import unittest.mock as mock
        from yonlendirici.telegram import TelegramHata
        asid = self.asistan_kur()
        self.cli_sessiz("gonder", "ses_is", "--metin", "ilk iş")
        self.bot._isler_oku()
        self.durum.v["bitince"] = {
            "ses_is": [{"id": "bi_1", "sid": "ses_is", "baslik": "Uzun iş", "metin": "ek iş", "evre": "bekliyor", "mid": 30}]
        }
        self.durum.esle([30], "ses_is")
        self.oc.calisan = {"ses_is", asid}
        with mock.patch.object(self.tg, "gonder", side_effect=TelegramHata("ağ koptu")):
            self.dur(yanit=30, mid=120)
        self.assertEqual(self.oc.durdurulan, ["ses_is"])
        self.assertNotIn("ses_is", self.durum.v.get("isler") or {})
        self.assertEqual(self.durum.v["bitince"]["ses_is"][0]["evre"], "durdu")
        self.assertEqual(self.durum.v["bitince"]["ses_is"][0]["neden"], "iş durduruldu")

    def test_telegram_hatasinda_tum_dur_dallari_calisir(self):
        import unittest.mock as mock
        from yonlendirici.telegram import TelegramHata
        asid = self.asistan_kur()
        self.oc.oturum("ses_eski")["title"] = "Eski Asistan"
        with self.durum.kilit:
            self.durum.v.setdefault("asistan_oturumlari", {})["opencode"] = "ses_eski"
            self.durum.v["asistan_oturumlari"]["claude-code"] = asid
            self.durum.kaydet()
        self.durum.esle([130], "ses_is")
        self.durum.esle([131], "ses_eski")
        self.bot._izleyici_baslat = lambda kayit: None
        with mock.patch.object(self.tg, "gonder", side_effect=TelegramHata("ağ koptu")), \
             mock.patch.object(self.bot.bitince, "durdur") as bitince_mock:
            # 1) bitmiş iş yanıtı
            self.oc.durdurulan.clear()
            self.oc.durdur = lambda sid: (self.oc.durdurulan.append(sid), sid == asid)[1]
            n_oc = len(self.oc.gonderilen)
            self.dur(yanit=130, mid=140)
            self.assertEqual(self.oc.durdurulan, ["ses_is", asid])
            bitince_mock.assert_called_with(asid, "iş durduruldu")
            self.assertEqual(len(self.oc.gonderilen), n_oc + 1)
            # 2) düz "dur"
            bitince_mock.reset_mock()
            self.oc.durdurulan.clear()
            n_oc = len(self.oc.gonderilen)
            self.dur(mid=141)
            self.assertEqual(self.oc.durdurulan, [asid])
            bitince_mock.assert_called_with(asid, "iş durduruldu")
            self.assertEqual(len(self.oc.gonderilen), n_oc + 1)
            # 3) iki asistan (eski + etkin)
            bitince_mock.reset_mock()
            self.oc.durdurulan.clear()
            self.oc.calisan = {"ses_eski", asid}
            self.oc.durdur = lambda sid: (self.oc.durdurulan.append(sid), True)[1]
            n_oc = len(self.oc.gonderilen)
            self.dur(yanit=131, mid=142)
            self.assertEqual(self.oc.durdurulan, ["ses_eski", asid])
            self.assertEqual([c.args[0] for c in bitince_mock.call_args_list], ["ses_eski", asid])
            self.assertEqual(len(self.oc.gonderilen), n_oc + 1)
            # 4) çalışan iş durdurma
            bitince_mock.reset_mock()
            self.oc.durdurulan.clear()
            self.cli_sessiz("gonder", "ses_is", "--metin", "süren")
            self.bot._isler_oku()
            n_oc = len(self.oc.gonderilen)
            self.dur(yanit=130, mid=143)
            self.assertEqual(self.oc.durdurulan, ["ses_is"])
            self.assertNotIn("ses_is", self.durum.v.get("isler") or {})
            bitince_mock.assert_called_once_with("ses_is", "iş durduruldu")
            self.assertEqual(len(self.oc.gonderilen), n_oc)
            # 5) uzak bitmiş iş ve uzak hatalı iş
            iid_b = "2026-12-30-0100-tgb001"
            iid_h = "2026-12-30-0100-tgh002"
            is_b = {"id": iid_b, "yapan_ad": "sunucu", "baslik": "Biten", "durum": "bitti"}
            is_h = {"id": iid_h, "yapan_ad": "sunucu", "baslik": "Süren", "durum": "suruyor"}
            with mock.patch.object(self.bot, "kutu_bul", return_value={"ad": "laptop", "rol": "tek", "es_ad": "sunucu"}), \
                 mock.patch.object(self.bot, "kutu_gerek", return_value={"ad": "laptop", "rol": "tek", "es_ad": "sunucu"}), \
                 mock.patch.object(CIHAZ, "durum", return_value={"isler": [is_b, is_h]}), \
                 mock.patch.object(CIHAZ, "is_bul", side_effect=lambda d, i: is_b if i == iid_b else is_h), \
                 mock.patch.object(CIHAZ, "is_durdur", side_effect=CIHAZ.CihazHata("kutu kapalı")):
                for mid_u, iid_u, beklenen_not in ((144, iid_b, "zaten bitmiş"), (145, iid_h, "kutu kapalı")):
                    bitince_mock.reset_mock()
                    self.oc.durdurulan.clear()
                    n_oc = len(self.oc.gonderilen)
                    m_u = {"message_id": mid_u, "chat": {"id": 42, "type": "private"}, "from": {"id": 7}, "text": "dur",
                           "reply_to_message": {"message_id": mid_u - 1, "from": {"is_bot": True},
                                                "text": f"sunucu · Uzak\nİş: {iid_u}"}}
                    self.bot.isle({"update_id": mid_u, "message": m_u})
                    self.assertEqual(self.oc.durdurulan, [asid])
                    bitince_mock.assert_called_with(asid, "iş durduruldu")
                    self.assertEqual(len(self.oc.gonderilen), n_oc + 1)
                    self.assertIn(beklenen_not, self.oc.gonderilen[-1][1])

    def test_cli_arka_uc_durdur_sonrasi_dur_iletisi_kaybolmaz(self):
        import threading
        import unittest.mock as mock
        from pathlib import Path
        from yonlendirici import cli_oturum as CO
        depo = CO.Depo(Path(self.durum.yol.parent) / "cli_depo")
        proje = Path(self.durum.yol.parent) / "proje"
        proje.mkdir(parents=True, exist_ok=True)
        yonerge = Path(self.durum.yol.parent) / "asistan.md"
        yonerge.write_text("---\ndescription: test\n---\ntest yönerge\n", encoding="utf-8")
        ayar_cli = {**self.ayar, "asistan_yonerge": str(yonerge), "bellek_vault": ""}
        alindi = []
        tur1_basladi = threading.Event()
        tur2_bitti = threading.Event()
        isci_bitti = threading.Event()

        def sahte_calistir(cmd, cwd, env, zaman_asimi, depo_arg, sid_arg):
            tur_no = len(alindi) + 1
            alindi.append(" ".join(str(x) for x in cmd))
            if tur_no == 1:
                tur1_basladi.set()
                d = depo.dizin(asid) / "durdur"
                for _ in range(200):
                    if d.exists():
                        return 130, "", "durduruldu"
                    time.sleep(0.01)
                return 0, '{"result": "geç"}', ""
            tur2_bitti.set()
            return 0, '{"result": "dur uygulandı"}', ""

        def isci_baslat_thread(sid):
            def hedef():
                CO.isci(sid, depo=depo, ayar=ayar_cli, calistir=sahte_calistir)
                isci_bitti.set()
            threading.Thread(target=hedef, daemon=True).start()

        cli = CO.CliArkaUc(ayar_cli, depo=depo, baslat=isci_baslat_thread)
        with mock.patch.object(CO, "_ikili", return_value="/bin/true"):
            s = cli.oturum_ac(str(proje), {"providerID": CO.CLAUDE_SAGLAYICI, "id": "sonnet"}, "asistan")
            asid = s["id"]
            with self.durum.kilit:
                self.durum.v["asistan_sid"] = asid
                self.durum.v.setdefault("asistan_oturumlari", {})[CO.CLAUDE_SAGLAYICI] = asid
                self.durum.kaydet()
            self.bot.oc = cli
            self.bot._izleyici_baslat = lambda kayit: None
            cli.gonder(asid, "uzun iş yap")
            self.assertTrue(tur1_basladi.wait(2.0), "ilk CLI turu başlamadı")
            self.dur(mid=160)
            self.assertTrue(tur2_bitti.wait(3.0), "durdurma sonrası 'dur' turu çalışmadı")
            isci_bitti.wait(2.0)
        self.assertEqual(len(alindi), 2)
        self.assertIn("dur", alindi[1])
        self.assertIn("[Bot notu — kullanıcı yazmadı]", alindi[1])
        self.assertTrue(any(m.get("type") == "idle" and m.get("outcome") == "interrupted"
                            for m in depo.tum_mesajlar(asid)))

    def test_eski_asistan_durum_sorgusu_hatasinda_yine_durdurma_denenir(self):
        asid = self.asistan_kur()
        self.oc.oturum("ses_eski")["title"] = "Eski Asistan"
        with self.durum.kilit:
            self.durum.v.setdefault("asistan_oturumlari", {})["opencode"] = "ses_eski"
            self.durum.v["asistan_oturumlari"]["claude-code"] = asid
            self.durum.kaydet()
        self.durum.esle([170], "ses_eski")

        def bozuk_calisiyor(sid):
            raise OpenCodeHata("durum okunamadı")

        self.oc.calisiyor = bozuk_calisiyor
        # A) durdur başarılıysa eski asistan kesilir ve bot notunda yer alır
        self.oc.calisan = {"ses_eski", asid}
        self.oc.durdurulan.clear()
        self.dur(yanit=170, mid=171)
        self.assertEqual(self.oc.durdurulan, ["ses_eski", asid])
        self.assertIn("'Eski Asistan' (ses_eski)", self.oc.gonderilen[-1][1])
        self.assertIn("çalışan asistan turunu durdurdu", self.oc.gonderilen[-1][1])
        # B) durdur da hata verirse kullanıcıya ve bot notuna bildirilir
        def bozuk_durdur(sid):
            if sid == "ses_eski":
                raise OpenCodeHata("kesilemedi")
            return False

        self.oc.durdur = bozuk_durdur
        n_tg = len(self.tg.giden)
        self.dur(yanit=170, mid=172)
        self.assertTrue(any("Durdurulamadı: kesilemedi" in g["metin"] for g in self.tg.giden[n_tg:]))
        self.assertIn("'Eski Asistan' (ses_eski): kesilemedi", self.oc.gonderilen[-1][1])

    def test_bitmis_ve_hatali_is_bekleyen_ek_isleri_dusurur(self):
        import unittest.mock as mock
        asid = self.asistan_kur()
        self.durum.esle([180], "ses_is")
        # A) Yerel iş boşta (durdur False) ama sırada bekleyen ek iş var
        self.durum.v["bitince"] = {
            "ses_is": [{"id": "bi_1", "sid": "ses_is", "baslik": "Uzun iş", "metin": "ek 1", "evre": "bekliyor", "mid": 180}]
        }
        self.oc.durdur = lambda sid: sid == asid
        self.dur(yanit=180, mid=181)
        self.assertEqual(self.durum.v["bitince"]["ses_is"][0]["evre"], "durdu")
        self.assertEqual(self.durum.v["bitince"]["ses_is"][0]["neden"], "iş durduruldu")
        self.assertIn("Bekleyen 1 ek iş durduruldu.", self.oc.gonderilen[-1][1])
        # B) Yerel iş durdurma OpenCodeHata veriyor ama sırada bekleyen ek iş var
        self.durum.v["bitince"] = {
            "ses_is": [{"id": "bi_2", "sid": "ses_is", "baslik": "Uzun iş", "metin": "ek 2", "evre": "bekliyor", "mid": 180}]
        }

        def hatalı_durdur(sid):
            if sid == "ses_is":
                raise OpenCodeHata("timeout")
            return False

        self.oc.durdur = hatalı_durdur
        self.dur(yanit=180, mid=182)
        self.assertEqual(self.durum.v["bitince"]["ses_is"][0]["evre"], "durdu")
        self.assertEqual(self.durum.v["bitince"]["ses_is"][0]["neden"], "iş durduruldu")
        self.assertIn("Bekleyen 1 ek iş durduruldu.", self.oc.gonderilen[-1][1])
        # C) Uzak iş bitmiş ama sırada bekleyen ek iş var
        iid = "2026-12-30-0145-uzk001"
        is_b = {"id": iid, "yapan_ad": "sunucu", "baslik": "Uzak biten", "durum": "bitti"}
        self.durum.v["bitince"] = {
            iid: [{"id": "bi_3", "sid": iid, "baslik": "Uzak biten", "metin": "ek 3", "evre": "bekliyor", "mid": 183}]
        }
        self.oc.durdur = lambda sid: False
        with mock.patch.object(self.bot, "kutu_bul", return_value={"ad": "laptop", "rol": "tek", "es_ad": "sunucu"}), \
             mock.patch.object(self.bot, "kutu_gerek", return_value={"ad": "laptop", "rol": "tek", "es_ad": "sunucu"}), \
             mock.patch.object(CIHAZ, "durum", return_value={"isler": [is_b]}), \
             mock.patch.object(CIHAZ, "is_bul", return_value=is_b):
            m = {"message_id": 184, "chat": {"id": 42, "type": "private"}, "from": {"id": 7}, "text": "dur",
                 "reply_to_message": {"message_id": 183, "from": {"is_bot": True}, "text": f"sunucu · Uzak biten\nİş: {iid}"}}
            self.bot.isle({"update_id": 184, "message": m})
        self.assertEqual(self.durum.v["bitince"][iid][0]["evre"], "durdu")
        self.assertEqual(self.durum.v["bitince"][iid][0]["neden"], "iş durduruldu")
        self.assertIn("Bekleyen 1 ek iş durduruldu.", self.oc.gonderilen[-1][1])

    def test_sesli_dur_botta_kesme_yapmadan_asistana_iletir(self):
        import unittest.mock as mock
        asid = self.asistan_kur()
        self.oc.calisan = {asid}
        self.oc.durdurulan.clear()
        n_oc = len(self.oc.gonderilen)
        self.bot.stt_coz = lambda yol: {"text": "dur"}
        self.bot._izleyici_baslat = lambda kayit: None
        with mock.patch.object(self.tg, "dosya_indir", create=True,
                               side_effect=lambda fid, yol, azami_bayt=None: yol.write_bytes(b"OggS")):
            self.bot.isle({"update_id": 190, "message": {
                "message_id": 190, "chat": {"id": 42, "type": "private"}, "from": {"id": 7},
                "voice": {"file_id": "v_dur", "duration": 1, "file_size": 4},
            }})
            for _ in range(100):
                if len(self.oc.gonderilen) > n_oc:
                    break
                time.sleep(0.01)
        self.bekle()
        self.assertEqual(self.oc.durdurulan, [])
        self.assertEqual(len(self.oc.gonderilen), n_oc + 1)
        self.assertEqual(self.oc.gonderilen[-1][0], asid)
        self.assertTrue(self.oc.gonderilen[-1][1].startswith("dur"))

    def test_b6_son_izlenen_turda_yanit_gelecek_der(self):
        asid = self.asistan_kur()
        self.oc.calisan = {asid}
        self.bot.son_yanit(60)
        self.assertIn("izlemiyor", self.tg.giden[-1]["metin"])  # bot bu turu izlemiyor: doğru
        with self.durum.kilit:
            self.durum.v["izlenen"]["m_x"] = {"sid": asid, "mid": 61, "mesaj_id": "m_x", "basla": time.time()}
        self.bot.son_yanit(62)
        self.assertNotIn("izlemiyor", self.tg.giden[-1]["metin"])
        self.assertIn("bitince yanıt gelecek", self.tg.giden[-1]["metin"])

    def test_b6_dur_ile_durdurulan_is_kuyruktan_duser_sonuc_iletilmez_tek_bildirim(self):
        asid = self.asistan_kur()
        self.cli_sessiz("gonder", "ses_is", "--metin", "uzun iş")
        self.bot._isler_oku()
        self.oc.calisan = {"ses_is"}
        self.durum.esle([30], "ses_is")
        n_tg, n_oc = len(self.tg.giden), len(self.oc.gonderilen)
        self.dur(yanit=30)
        self.assertNotIn("ses_is", self.durum.v.get("isler") or {})
        self.assertNotIn("ses_is", self.durum.v.get("takip") or {})
        self.oc.msj["ses_is"].insert(0, {"id": "idle_kes", "type": "idle", "outcome": "interrupted"})
        self.bot._isleri_yokla()
        self.bot._takip_yokla()
        self.bekle()
        self.assertEqual(len(self.oc.gonderilen), n_oc)  # İŞ SONUCU asistana gitmedi
        self.assertEqual(len(self.tg.giden), n_tg + 1)  # yalnız "Durduruldu"
        self.assertFalse(any(h == asid and "İŞ SONUCU" in m for h, m in self.oc.gonderilen[n_oc - 0:]))

    def test_b6_asistan_oc_durdur_kuyruga_yazar_bot_isi_kapatir_bildirim_yapmaz(self):
        self.asistan_kur()
        self.cli_sessiz("gonder", "ses_is", "--metin", "uzun iş")
        self.bot._isler_oku()
        self.oc.calisan = {"ses_is"}
        rc, out, err = self.cli_sessiz("durdur", "ses_is")
        self.assertEqual(rc, 0, err)
        n_tg, n_oc = len(self.tg.giden), len(self.oc.gonderilen)
        self.oc.msj["ses_is"].insert(0, {"id": "idle_kes", "type": "idle", "outcome": "interrupted"})
        self.bot._isleri_yokla()
        self.bekle()
        self.assertNotIn("ses_is", self.durum.v.get("isler") or {})
        self.assertEqual(len(self.oc.gonderilen), n_oc)
        self.assertEqual(len(self.tg.giden), n_tg)  # durdurmayı asistan bildirir, bot değil

    def test_b6_baska_yerden_kesilen_is_bir_kez_iletilir_takibe_alinmaz(self):
        self.asistan_kur()
        self.cli_sessiz("gonder", "ses_is", "--metin", "uzun iş")
        self.oc.msj["ses_is"][0]["outcome"] = "interrupted"
        self.bot._isleri_yokla()
        self.bekle()
        self.assertTrue(any("İŞ SONUCU" in m and "interrupted" in m for _, m in self.oc.gonderilen))
        self.assertNotIn("ses_is", self.durum.v.get("isler") or {})


# ---------------------------------------------------------------- C6 güvenli metin taşıma
class MetinTasimaTest(Ortam6):
    HAM = "Şunu düzelt: if a > b && $(x) then echo 'tırnak' \"çift\" `ters` \\ son"

    def test_bot_kullanici_metnini_ham_saklar(self):
        self.asistan_kur()
        self.bot._izleyici_baslat = lambda kayit: None  # yanıt izlenmesin: tur sürüyor gibi
        self.msj(self.HAM, mid=9, yanit=None)
        iz = [k for k in self.durum.v["izlenen"].values() if k.get("mid") == 9]
        self.assertEqual(iz[0].get("ham"), self.HAM)

    def test_kullanici_mesaji_degistirmeden_iletilir(self):
        asid = self.asistan_kur()
        self.bot._izleyici_baslat = lambda kayit: None
        self.msj(self.HAM, mid=9)
        rc, out, err = self.cli_sessiz("ac", "--baslik", "Düzelt", "--kullanici-mesaji", "--metin", "Proje: /p")
        self.assertEqual(rc, 0, err)
        gonderilen = self.oc.gonderilen[-1][1]
        self.assertIn(self.HAM, gonderilen)
        self.assertIn("Proje: /p", gonderilen)
        rc, out, err = self.cli_sessiz("gonder", "ses_eski", "--kullanici-mesaji")
        self.assertEqual(rc, 0, err)
        self.assertEqual(self.oc.gonderilen[-1], ("ses_eski", self.HAM))
        self.assertNotEqual(asid, "ses_eski")

    def test_bekleyen_kullanici_mesaji_yoksa_hata(self):
        self.asistan_kur()
        rc, out, err = self.cli_sessiz("ac", "--baslik", "x", "--kullanici-mesaji")
        self.assertEqual(rc, 1)
        self.assertIn("kullanıcı mesajı", err)
        self.assertEqual(self.oc.acilan[1:], [])


# ---------------------------------------------------------------- D: düğmeler yanlış oturuma bağlanmasın
class DugmeBaglamaTest(Ortam6):
    def _bekleyen(self, tur):
        return [v for v in self.durum.v["bekleyen"].values() if v.get("tur") == tur]

    def test_asistanin_kendi_yanitinda_calistir_ve_tam_yetki_dugmesi_yok(self):
        asid = self.asistan_kur()
        for metin in (KOMUTLU, TAM_YETKI):
            self.oc.sabit[asid] = metin
            self.msj("ne yapayım", mid=11)
            son = self.tg.giden[-1]
            self.assertFalse(son["dugmeler"] and any(d["callback_data"].startswith(("c|", "ty|"))
                                                     for satir in son["dugmeler"] for d in satir), son)
        self.assertEqual(self._bekleyen("komut") + self._bekleyen("tam_yetki"), [])

    def test_is_ozetinde_dugmeler_ve_yanit_eslemesi_is_oturumuna_baglanir(self):
        asid = self.asistan_kur()
        self.oc.sabit[asid] = KOMUTLU
        self.cli_sessiz("gonder", "ses_is", "--metin", "hazırla")
        self.bot._isleri_yokla()
        self.bekle()
        k = self._bekleyen("komut")
        self.assertEqual(len(k), 1, self.durum.v["bekleyen"])
        self.assertEqual(k[0]["oturum"], "ses_is")
        self.assertEqual(k[0]["dizin"], "/proje/is")
        son = self.tg.giden[-1]
        self.assertEqual(self.durum.v["mesaj_oturum"][str(son["id"])], "ses_is")

    def test_is_ozetinde_tam_yetki_is_oturumuna(self):
        asid = self.asistan_kur()
        self.oc.sabit[asid] = TAM_YETKI
        self.cli_sessiz("gonder", "ses_is", "--metin", "hazırla")
        self.bot._isleri_yokla()
        self.bekle()
        ty = self._bekleyen("tam_yetki")
        self.assertEqual([t["oturum"] for t in ty], ["ses_is"])


# ---------------------------------------------------------------- D: kuyruk yarışları
class KuyrukTest(Ortam6):
    def test_is_mid_asistanin_o_anki_turundan_alinir(self):
        asid = self.asistan_kur()
        with self.durum.kilit:
            self.durum.v["izlenen"]["m_tur"] = {"sid": asid, "mid": 7, "mesaj_id": "m_tur", "basla": time.time() - 5,
                                                "metin": "x", "gonderim_ms": 0, "ham": "x"}
            self.durum.v["asistan_mid"] = 99  # kullanıcı bu arada yeni mesaj yazdı
            self.durum.kaydet()
        self.cli_sessiz("gonder", "ses_is", "--metin", "iş")
        self.bot._isler_oku()
        self.assertEqual(self.durum.v["isler"]["ses_is"]["mid"], 7)

    def test_ayni_oturuma_iki_gonder_iki_sonuc(self):
        asid = self.asistan_kur()
        self.cli_sessiz("gonder", "ses_is", "--metin", "birinci")
        self.cli_sessiz("gonder", "ses_is", "--metin", "ikinci")
        for _ in range(3):
            self.bot._isleri_yokla()
            self.bekle()
        sonuclar = [m for h, m in self.oc.gonderilen if h == asid and "İŞ SONUCU" in m]
        self.assertTrue(any("yanıt: birinci" in m for m in sonuclar), sonuclar)
        self.assertTrue(any("yanıt: ikinci" in m for m in sonuclar), sonuclar)

    def test_kuyruk_dosyasi_0600(self):
        C.kuyruga_ekle({"sid": "s", "mesaj_id": "m"})
        self.assertEqual(os.stat(C.kuyruk_yolu()).st_mode & 0o777, 0o600)

    def test_kuyruga_yazilamazsa_oturum_kimligi_bildirilir(self):
        self.asistan_kur()
        eski = C.kuyruga_ekle

        def bozuk(k):
            raise OSError(28, "No space left on device")
        C.kuyruga_ekle = bozuk
        try:
            rc, out, err = self.cli_sessiz("gonder", "ses_is", "--metin", "x")
        finally:
            C.kuyruga_ekle = eski
        self.assertEqual(rc, 1)
        self.assertIn("ses_is", err)
        self.assertIn("izlenmeyecek", err)

    def test_ac_gonderim_hatasinda_acilan_oturum_bildirilir(self):
        self.asistan_kur()

        def bozuk(sid, metin, mesaj_id=None):
            raise OpenCodeHata("kota doldu")
        self.oc.gonder = bozuk
        rc, out, err = self.cli_sessiz("ac", "--baslik", "x", "--metin", "iş")
        self.assertEqual(rc, 1)
        self.assertIn(self.oc.liste[0]["id"], err)


# ---------------------------------------------------------------- D: sonuç iletim hataları, bekleme uyarısı
class IletimTest(Ortam6):
    def test_asistana_iletilemeyen_sonuc_birkac_denemeden_sonra_dogrudan_gelir(self):
        asid = self.asistan_kur()
        self.cli_sessiz("gonder", "ses_is", "--metin", "rapor")
        gercek = self.oc.gonder

        def gonder(sid, metin, mesaj_id=None):
            if sid == asid:
                raise OpenCodeHata("asistan modeli kotası doldu")
            return gercek(sid, metin, mesaj_id)
        self.oc.gonder = gonder
        n = len(self.tg.giden)
        for _ in range(C_DENEME + 1):
            self.bot._isleri_yokla()
            self.bekle()
        yeni = self.tg.giden[n:]
        self.assertEqual(len(yeni), 1, yeni)
        self.assertIn("yanıt: rapor", yeni[0]["metin"])
        self.assertEqual(self.durum.v["isler"]["ses_is"]["evre"], "takip")  # teslim edildi; arka plan sonucu izlenir

    def test_asistan_oturumuna_erisilemezse_her_yoklamada_uyari_yagmaz(self):
        asid = self.asistan_kur()
        self.cli_sessiz("gonder", "ses_is", "--metin", "rapor")
        gercek = self.oc.oturum

        def oturum_(sid):
            if sid == asid:
                raise OpenCodeHata("bağlantı reddedildi")
            return gercek(sid)
        self.oc.oturum = oturum_
        n = len(self.tg.giden)
        for _ in range(2):
            self.bot._isleri_yokla()
            self.bekle()
        self.assertFalse(any("erişilemiyor" in g["metin"] for g in self.tg.giden[n:]), self.tg.giden[n:])

    def test_uzun_suren_is_icin_bir_kez_hala_calisiyor(self):
        self.asistan_kur()
        self.cli_sessiz("gonder", "ses_is", "--metin", "uzun")
        self.ayar["izleme_azami_sn"] = 10 ** 6
        del self.oc.msj["ses_is"][:2]  # idle ve yanıt yok: tur sürüyor
        self.bot._isler_oku()
        self.durum.v["isler"]["ses_is"]["basla"] = time.time() - self.ayar["bekleme_uyari_sn"] - 5
        n = len(self.tg.giden)
        self.bot._isleri_yokla()
        self.bot._isleri_yokla()
        uyari = [g for g in self.tg.giden[n:] if "hâlâ çalışıyor" in g["metin"]]
        self.assertEqual(len(uyari), 1, self.tg.giden[n:])


C_DENEME = 3


# ---------------------------------------------------------------- D: takip penceresi
class TakipPenceresiTest(Ortam6):
    def test_100_mesajdan_uzun_arka_plan_turu_kaybolmaz(self):
        asid = self.asistan_kur()
        self.cli_sessiz("gonder", "ses_is", "--metin", "sınav")
        self.bot._isleri_yokla()
        self.bekle()
        n = len(self.oc.gonderilen)
        araclar = [{"id": f"t{i}", "type": "assistant", "content": [{"type": "tool", "name": "bash"}]} for i in range(150)]
        self.oc.msj["ses_is"][:0] = ([{"id": "idle_bg", "type": "idle", "outcome": "succeeded"},
                                      {"id": "a_bg", "type": "assistant", "content": [{"type": "text", "text": "Sınav bitti 9/9"}]}]
                                     + araclar + [{"id": "syn_bg", "type": "synthetic", "text": "<background-result>"}])
        self.bot._isleri_yokla()
        self.bekle()
        self.assertTrue(any("9/9" in m for _, m in self.oc.gonderilen[n:]), self.oc.gonderilen[n:])


# ---------------------------------------------------------------- D: liste
class ListeTest(Ortam6):
    def test_ara_sinirdan_once_suzer(self):
        self.oc.liste = [oturum(f"ses_{i:02d}", f"iş {i}", i) for i in range(20)] + [oturum("ses_hedef", "Aranan iş", 30)]
        self.oc.oturumlar = lambda dizin, sinir=40: list(self.oc.liste)[:sinir]
        rc, out, err = self.cli_sessiz("liste", "--ara", "aranan", "--sinir", "5")
        self.assertIn("ses_hedef", out)

    def test_calisan_alt_ajanin_ana_oturumu_calisiyor_gorunur(self):
        cocuk = oturum("ses_cocuk", "alt", 1, parent="ses_eski")
        self.oc.liste.append(cocuk)
        self.oc.oturumlar = lambda dizin, sinir=40: [s for s in self.oc.liste if not s.get("parentID")]
        self.oc.calisan = {"ses_cocuk"}
        rc, out, err = self.cli_sessiz("liste", "--calisan")
        self.assertIn("ses_eski | çalışıyor", out)


# ---------------------------------------------------------------- D: opencode.py
class OpenCodeHataYoluTest(unittest.TestCase):
    def test_once_maskele_sonra_kisalt(self):
        sir = "sk-ant-" + "A" * 40
        err = "x" * 183 + " " + sir  # 200. karakterde kesilince "sk-ant-" + 9 harf kalır: desen tutmaz

        def calistir(arglar, sure):
            return 1, "", err
        with self.assertRaises(OpenCodeHata) as c:
            OpenCode(calistir).api("get", "/api/x")
        self.assertNotIn("A" * 9, str(c.exception))

    def test_calisanlar_bozuk_veri(self):
        with self.assertRaises(OpenCodeHata):
            OpenCode(lambda a, s: (0, '{"data": []}', "")).calisanlar()


# ---------------------------------------------------------------- D: durum şeması
class DurumSemaTest(unittest.TestCase):
    def test_isler_takip_bozuksa_dogrulama_yakalar(self):
        for alan, deger in (("isler", []), ("takip", {"s": 3}), ("isler_ofset", "x"), ("asistan_mid", "x")):
            with self.assertRaises(TypeError, msg=alan):
                A._durum_dogrula({alan: deger})
        A._durum_dogrula({"isler": {"s": {}}, "takip": {"s": {}}, "isler_ofset": 3, "asistan_mid": None})


if __name__ == "__main__":
    unittest.main()
