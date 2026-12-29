"""Tam yetki: ajan isteyince düğme, /yetki komutu, izin satırındaki tam yetki ve süreli otomatik izin."""

import time
import unittest

import test_komut
from test_denetim import Ortam
from test_denetim2 import bekle

from yonlendirici import ayar as A
from yonlendirici.bot import tam_yetki_istegi
from yonlendirici.karar import Karar


def kosul_bekle(kosul, sn=3.0):
    """Sabit sleep yerine: koşul gerçekleşene kadar (en çok sn) bekler."""
    son = time.time() + sn
    while time.time() < son and not kosul():
        time.sleep(0.005)
    return bool(kosul())


class IstekAlgilamaTest(unittest.TestCase):
    def test_son_cumlede_istek(self):
        self.assertTrue(tam_yetki_istegi("Hazırım.\n\nDevam etmek için tam yetki verir misiniz?"))
        self.assertTrue(tam_yetki_istegi("TAM YETKİ GEREKLİ."))  # Türkçe büyük İ
        self.assertTrue(tam_yetki_istegi("Bu sohbete 4 saatlik tam yetki verir misiniz?"))

    def test_ortadaki_soz_dugme_acmaz(self):
        self.assertFalse(tam_yetki_istegi("Tam yetki özelliği eklendi.\n\n" + "x " * 400 + "\n\nBitti."))
        self.assertFalse(tam_yetki_istegi("Bitti."))
        self.assertFalse(tam_yetki_istegi("Satamyetki yok"))

    def test_olumsuz_ve_bilgi_cumlesi_dugme_acmaz(self):
        # agy #2: kısa yanıtta bilgi/olumsuz cümle düğme açıyor, evet/hayır düğmesini gölgeliyordu.
        for m in ("Tam yetki gerekmiyor. Dosyayı sileyim mi?", "Tam yetki özelliği eklendi.",
                  "Tam yetki zaten açık; devam ediyorum.", "Tam yetki verildi, iş bitti.",
                  "Tam yetki geri alındı."):
            self.assertFalse(tam_yetki_istegi(m), m)


class DugmeAkisiTest(test_komut.DugmeTest):
    test_komutla_biten_yanitta_calistir_dugmesi = test_komutsuz_yanitta_dugme_yok = None
    test_calistir_ciktiyi_gosterir_ve_oturuma_gonderir = test_ikinci_dokunus_calistirmaz = None
    test_vazgec_calistirmaz = None

    def test_istek_dugmesi_verir_ve_oturuma_bildirir(self):
        m = self.yanit_al("Planı hazırladım. Devam için tam yetki verir misiniz?")
        etiketler = [d["text"] for s in m["dugmeler"] for d in s]
        self.assertTrue(etiketler[0].startswith("🔓 Tam yetki ver"), etiketler)
        self.assertNotIn("✅ Onayla", etiketler)  # evet/hayır düğmesi yerine tam yetki düğmesi
        self.bas(m, "v")
        self.assertIsNotNone(self.bot.tam_yetki_bitis("ses_cat"))
        self.assertIn("tam yetki verdim", self.oc.gonderilen[-1][1])
        # düğme bir kez çalışır
        n = len(self.oc.gonderilen)
        self.bas(m, "v")
        self.assertEqual(len(self.oc.gonderilen), n)

    def test_verme_oturuma_ret_bildirir(self):
        m = self.yanit_al("Tam yetki gerekiyor, verir misiniz?")
        self.bas(m, "x")
        self.assertIsNone(self.bot.tam_yetki_bitis("ses_cat"))
        self.assertIn("Tam yetki vermiyorum", self.oc.gonderilen[-1][1])

    def test_yetki_varken_dugme_cikmaz(self):
        self.bot.tam_yetki_ver("ses_cat")
        m = self.yanit_al("Tam yetkiyle devam ediyorum.")
        self.assertFalse(any(d["callback_data"].startswith("ty|") for s in (m["dugmeler"] or []) for d in s))

    def test_komutlu_yanitta_calistir_oncelikli(self):
        m = self.yanit_al("Tam yetki lazım ama önce:\n\n```bash\ngit status\n```")
        veriler = [d["callback_data"] for s in m["dugmeler"] for d in s]
        self.assertTrue(veriler[0].startswith("c|"))
        self.assertFalse(any(v.startswith("ty|") for v in veriler))

    def test_baska_mesajdan_dokunus_gecersiz(self):
        m = self.yanit_al("Tam yetki verir misiniz?")
        sahte = dict(m, id=m["id"] + 99)
        self.bas(sahte, "v")
        self.assertIsNone(self.bot.tam_yetki_bitis("ses_cat"))


class AsistanNotuTest(test_komut.DugmeTest):
    test_komutla_biten_yanitta_calistir_dugmesi = test_komutsuz_yanitta_dugme_yok = None
    test_calistir_ciktiyi_gosterir_ve_oturuma_gonderir = test_ikinci_dokunus_calistirmaz = None
    test_vazgec_calistirmaz = None

    def ilet(self, metin):
        self.assertTrue(self.bot._asistana_ilet(metin, 9))
        return self.oc.gonderilen[-1][1]

    def test_acilis_ve_kapanis_bir_kez_bildirilir(self):
        self.durum.v["asistan_sid"] = "ses_cat"
        self.assertNotIn("Bot notu", self.ilet("bir"))
        self.bot.tam_yetki_ver("ses_cat")
        self.assertEqual(self.oc.gonderilen[-1][1], "bir")  # ayrı ileti gönderilmez
        self.assertIn("tam yetki açık", self.ilet("iki"))
        self.assertEqual(self.ilet("üç"), "üç")
        self.bot.tam_yetki_al("ses_cat")
        self.assertIn("tam yetki kapandı", self.ilet("dört"))
        self.assertEqual(self.ilet("beş"), "beş")

    def test_sure_dolunca_bildirilir(self):
        self.durum.v["asistan_sid"] = "ses_cat"
        self.bot.tam_yetki_ver("ses_cat")
        self.ilet("bir")
        self.durum.v["tam_yetki"]["ses_cat"] = time.time() - 1
        self.assertIn("tam yetki kapandı", self.ilet("iki"))

    def test_dugmeyle_istekte_not_yinelenmez(self):
        m = self.yanit_al("Tam yetki verir misiniz?")  # düğme iş oturumunda çıkar
        self.durum.v["asistan_sid"] = "ses_cat"         # karar asistan yolundan iletilsin
        self.bas(m, "v")
        self.assertIn("tam yetki verdim", self.oc.gonderilen[-1][1])
        self.assertNotIn("Bot notu", self.oc.gonderilen[-1][1])


class KomutTest(test_komut.DugmeTest):
    test_komutla_biten_yanitta_calistir_dugmesi = test_komutsuz_yanitta_dugme_yok = None
    test_calistir_ciktiyi_gosterir_ve_oturuma_gonderir = test_ikinci_dokunus_calistirmaz = None
    test_vazgec_calistirmaz = None

    def komut_yaz(self, metin):
        self.bot.komut(metin, {"message_id": 9})
        return self.tg.giden[-1]

    def test_asistana_erisilemezse_uyarir_yetki_vermez(self):
        # Eski "aktif sohbet yok" durumu: /yetki asistan oturumuna uygulanır; erişilemezse net uyarı, yetki yok.
        self.durum.v["asistan_sid"] = "ses_yok"
        self.assertIn("erişilemiyor", self.komut_yaz("/yetki")["metin"])
        self.assertEqual(self.bot._tam_yetkililer(), {})

    def test_ver_ve_geri_al(self):
        self.durum.v["asistan_sid"] = "ses_cat"
        m = self.komut_yaz("/yetki")
        self.bas(m, "v")
        self.assertIsNotNone(self.bot.tam_yetki_bitis("ses_cat"))
        self.assertEqual(self.oc.gonderilen, [])  # komuttan verilen yetki oturuma mesaj göndermez
        m2 = self.komut_yaz("/yetki")
        self.assertIn("kalan", m2["metin"])
        self.bas(m2, "k")
        self.assertIsNone(self.bot.tam_yetki_bitis("ses_cat"))

    def test_kapat_argumani(self):
        self.durum.v["asistan_sid"] = "ses_cat"
        self.bot.tam_yetki_ver("ses_cat")
        self.assertIn("geri alındı", self.komut_yaz("/yetki kapat")["metin"])
        self.assertIsNone(self.bot.tam_yetki_bitis("ses_cat"))

    def test_sure_dolunca_biter(self):
        self.durum.v["tam_yetki"] = {"ses_cat": time.time() - 1}
        self.assertIsNone(self.bot.tam_yetki_bitis("ses_cat"))
        self.assertNotIn("ses_cat", self.durum.v["tam_yetki"])

    def test_sure_ayari_sinirlanir(self):
        self.ayar["tam_yetki_saat"] = 1000
        self.assertEqual(self.bot._tam_yetki_saat(), 24)
        self.ayar["tam_yetki_saat"] = "bozuk"
        self.assertEqual(self.bot._tam_yetki_saat(), 6)


class OtomatikIzinTest(Ortam):
    def test_tam_yetkide_izin_sorulmadan_onaylanir(self):
        self.bot.tam_yetki_ver("ses_cat")
        self.bot.teslim("ses_cat", "iş", 5, Karar("ses_cat", 1.0, "kilit"))
        self.oc.izin["ses_cat"] = [{"id": "per_1", "action": "external_directory", "resources": ["/etc"]}]
        self.assertTrue(kosul_bekle(lambda: self.oc.izin_yanit))
        self.oc.izin["ses_cat"] = []
        self.oc.yanitla("ses_cat", 1, "Bitti.")
        bekle(self.bot)
        self.assertEqual(self.oc.izin_yanit, [("ses_cat", "per_1", "once")])
        self.assertFalse(any("🔐" in g["metin"] for g in self.tg.giden))
        self.assertTrue(any("🔓 Otomatik izin" in g["metin"] for g in self.tg.giden))

    def test_yetkisiz_oturumda_sorulur_ve_tam_dugmesi_var(self):
        self.bot.teslim("ses_cat", "iş", 5, Karar("ses_cat", 1.0, "kilit"))
        self.oc.izin["ses_cat"] = [{"id": "per_2", "action": "bash", "resources": ["ls"]}]
        self.assertTrue(kosul_bekle(lambda: any("🔐" in g["metin"] for g in self.tg.giden)))
        self.oc.izin["ses_cat"] = []
        self.oc.yanitla("ses_cat", 1, "Bitti.")
        bekle(self.bot)
        self.assertEqual(self.oc.izin_yanit, [])
        soru = next(g for g in self.tg.giden if "🔐" in g["metin"])
        veri = next(d["callback_data"] for s in soru["dugmeler"] for d in s if d["callback_data"].endswith("|tam"))
        self.tg.cevapla = lambda cid, metin=None: None
        self.bot.geri_cagri({"id": "c", "data": veri, "from": {"id": 7},
                             "message": {"message_id": soru["id"], "chat": {"id": 42}}})
        self.assertEqual(self.oc.izin_yanit, [("ses_cat", "per_2", "once")])
        self.assertIsNotNone(self.bot.tam_yetki_bitis("ses_cat"))


class BekleyenIzinTest(Ortam):
    def test_yetki_verilince_askidaki_izin_onaylanir(self):
        self.bot._izin_sor("ses_cat", {"id": "per_7", "action": "bash", "resources": ["ls"]}, 5)
        soru = self.tg.giden[-1]
        self.durum.v["asistan_sid"] = "ses_cat"
        self.bot.tam_yetki_ver("ses_cat")
        bekle(self.bot)  # agy #13b: askıdaki izinler arka planda onaylanır (ana döngü beklemez)
        self.assertEqual(self.oc.izin_yanit, [("ses_cat", "per_7", "once")])
        self.assertFalse(any(v.get("tur") == "izin" for v in self.durum.v["bekleyen"].values()))
        self.assertTrue(any(m == soru["id"] and "tam yetkiyle" in t for m, t, _ in self.tg.duzenlenen))

    def test_baska_oturumun_izni_dokunulmaz(self):
        self.bot._izin_sor("ses_b", {"id": "per_8", "action": "bash", "resources": ["ls"]}, 5)
        self.bot.tam_yetki_ver("ses_cat")
        bekle(self.bot)
        self.assertEqual(self.oc.izin_yanit, [])

    def test_hassas_askidaki_izin_onaylanmaz_ve_soru_acik_kalir(self):
        # Hassas yol 600 karakterden sonra da gelse yakalanmalı; ham kaynak kayda yazılmamalı.
        uzun_hassas = "a" * 650 + " /srv/u/.ssh/id_ed25519"
        self.bot._izin_sor("ses_cat", {"id": "per_hassas", "action": "read", "resources": [uzun_hassas]}, 5)
        hassas_soru = self.tg.giden[-1]
        self.bot._izin_sor("ses_cat", {"id": "per_normal", "action": "bash", "resources": ["pytest"]}, 5)
        hassas_kayit = next(v for v in self.durum.v["bekleyen"].values() if v.get("izin") == "per_hassas")
        self.assertIs(hassas_kayit.get("hassas"), True)
        self.assertNotIn("a" * 650, str(hassas_kayit))
        self.bot.tam_yetki_ver("ses_cat")
        bekle(self.bot)
        self.assertEqual(self.oc.izin_yanit, [("ses_cat", "per_normal", "once")])
        kalan = [v for v in self.durum.v["bekleyen"].values() if v.get("izin") == "per_hassas"]
        self.assertEqual(len(kalan), 1)
        self.assertFalse(any(m == hassas_soru["id"] for m, _, _ in self.tg.duzenlenen))
        # Kullanıcı hassas soruya düğmeyle tek başına karar verebilmeli.
        self.tg.cevapla = lambda cid, metin=None: None
        ret = next(d["callback_data"] for s in hassas_soru["dugmeler"] for d in s if d["callback_data"].endswith("|reject"))
        self.bot.geri_cagri({"id": "c", "data": ret, "from": {"id": 7},
                             "message": {"message_id": hassas_soru["id"], "chat": {"id": 42}}})
        self.assertEqual(self.oc.izin_yanit[-1], ("ses_cat", "per_hassas", "reject"))

    def test_hassas_alani_olmayan_eski_kayit_onaylanmaz(self):
        bid = self.bot.bekleyen_ekle({"tur": "izin", "oturum": "ses_cat", "izin": "per_eski", "metin": "🔐 eski"})
        self.bot.tam_yetki_ver("ses_cat")
        bekle(self.bot)
        self.assertEqual(self.oc.izin_yanit, [])
        self.assertIn(bid, self.durum.v["bekleyen"])

    def test_yanitlarken_yetki_geri_alinirsa_kalan_onaylanmaz(self):
        self.bot._izin_sor("ses_cat", {"id": "per_1", "action": "bash", "resources": ["ls"]}, 5)
        self.bot._izin_sor("ses_cat", {"id": "per_2", "action": "edit"}, 5)
        asil = self.oc.izin_yanitla

        def ilkinde_geri_al(sid, izin_id, yanit):
            asil(sid, izin_id, yanit)
            self.bot.tam_yetki_al(sid)

        self.oc.izin_yanitla = ilkinde_geri_al
        self.bot.tam_yetki_ver("ses_cat")
        bekle(self.bot)
        self.assertEqual(len(self.oc.izin_yanit), 1)
        onaylanan = self.oc.izin_yanit[0][1]
        digeri = "per_2" if onaylanan == "per_1" else "per_1"
        kalan = [v for v in self.durum.v["bekleyen"].values() if v.get("izin") == digeri]
        self.assertEqual(len(kalan), 1)


class DugmeGolgeTest(test_komut.DugmeTest):
    test_komutla_biten_yanitta_calistir_dugmesi = test_komutsuz_yanitta_dugme_yok = None
    test_calistir_ciktiyi_gosterir_ve_oturuma_gonderir = test_ikinci_dokunus_calistirmaz = None
    test_vazgec_calistirmaz = None

    def test_olumsuz_cumlede_onay_dugmesi_kalir(self):
        m = self.yanit_al("Tam yetki gerekmiyor. Dosyayı sileyim mi?")
        etiketler = [d["text"] for s in m["dugmeler"] for d in s]
        self.assertIn("✅ Onayla", etiketler)


class SinirTest(Ortam):
    def test_nan_ve_bool_sure(self):
        # agy #3: NaN süresiz yetki veriyor, _sure_metni çöküyordu.
        for v in (float("nan"), float("inf"), True, "nan"):
            self.ayar["tam_yetki_saat"] = v
            self.assertEqual(self.bot._tam_yetki_saat(), 6, v)
        self.durum.v["tam_yetki"] = {"ses_cat": float("nan")}
        self.assertIsNone(self.bot.tam_yetki_bitis("ses_cat"))
        self.durum.v["tam_yetki"] = {"ses_cat": time.time() + 10 ** 9}  # 24 saati aşan elle yazılmış kayıt
        self.assertIsNone(self.bot.tam_yetki_bitis("ses_cat"))
        self.assertEqual(self.bot._sure_metni(float("nan")), "0 dk")

    def test_sure_metni_yuvarlar(self):
        # agy #13a: 4 saat verince "3 sa 59 dk" yazıyordu.
        self.assertEqual(self.bot._sure_metni(time.time() + 4 * 3600), "4 sa")
        self.assertEqual(self.bot._sure_metni(time.time() + 30), "1 dk")

    def test_hassas_yol_tam_yetkide_de_sorulur(self):
        self.bot.tam_yetki_ver("ses_cat")
        self.bot._izin_otomatik("ses_cat", {"id": "per_s", "action": "read",
                                            "patterns": ["/srv/u/.config/telegram-yonlendirici/token"]}, 5)
        self.assertEqual(self.oc.izin_yanit, [])
        self.assertIn("🔐", self.tg.giden[-1]["metin"])
        self.assertIn("token", self.tg.giden[-1]["metin"])  # patterns alanı da gösterilir

    def test_izin_metni_sirri_maskeler(self):
        self.bot._izin_sor("ses_cat", {"id": "per_m", "action": "bash",
                                       "resources": ["curl -H 'Authorization: Bearer sk-" + "ant-api03-abcdefghijklmnop'"]}, 5)
        self.assertNotIn("sk-" + "ant-api03-abcdefghijklmnop", self.tg.giden[-1]["metin"])

    def test_izin_dugmesi_mesaj_kimligine_bagli(self):
        # agy #18: izin (tam yetki açan) düğmesi başka mesajdan da çalışıyordu.
        self.tg.cevapla = lambda cid, metin=None: None
        self.bot._izin_sor("ses_cat", {"id": "per_k", "action": "bash", "resources": ["ls"]}, 5)
        soru = self.tg.giden[-1]
        veri = next(d["callback_data"] for s in soru["dugmeler"] for d in s if d["callback_data"].endswith("|tam"))
        self.bot.geri_cagri({"id": "c", "data": veri, "from": {"id": 7},
                             "message": {"message_id": soru["id"] + 5, "chat": {"id": 42}}})
        self.assertIsNone(self.bot.tam_yetki_bitis("ses_cat"))
        self.assertEqual(self.oc.izin_yanit, [])

    def test_izin_yanitlanamazsa_yeniden_sorulur(self):
        # agy #5b: OpenCode hatasında izin "bildirildi" sayılıp oturum takılı kalıyordu.
        from yonlendirici.opencode import OpenCodeHata

        def bozuk(*a):
            raise OpenCodeHata("bağlantı")
        self.tg.cevapla = lambda cid, metin=None: None
        self.assertTrue(self.bot._ilk_kez("ses_cat", "per_h"))
        self.bot._izin_sor("ses_cat", {"id": "per_h", "action": "bash", "resources": ["ls"]}, 5)
        soru = self.tg.giden[-1]
        self.oc.izin_yanitla = bozuk
        veri = next(d["callback_data"] for s in soru["dugmeler"] for d in s if d["callback_data"].endswith("|once"))
        self.bot.geri_cagri({"id": "c", "data": veri, "from": {"id": 7},
                             "message": {"message_id": soru["id"], "chat": {"id": 42}}})
        self.assertTrue(self.bot._ilk_kez("ses_cat", "per_h"))


class DurumDogrulamaTest(unittest.TestCase):
    def test_bozuk_tam_yetki_reddedilir(self):
        A._durum_dogrula({"tam_yetki": {"ses": 1.5}})
        for kotu in ({"tam_yetki": []}, {"tam_yetki": {"ses": "x"}}, {"tam_yetki": {"ses": True}},
                     {"tam_yetki": {"ses": float("nan")}}, {"tam_yetki": {"ses": float("inf")}}):
            with self.assertRaises(TypeError):
                A._durum_dogrula(kotu)


class YetkiSenaryoTest(Ortam):
    """agy #33: yetkilendirme, kalıcılık, süre dolumu, hata kurtarma ve toplu onay boşlukları."""

    def setUp(self):
        super().setUp()
        self.tg.cevapla = lambda cid, metin=None: None
        self.tg.dugme_kaldir = lambda chat, mid: None
        self._u = 0

    def guncelle(self, govde, kimden=7, sohbet=42):
        self._u += 1
        if "data" in govde:
            u = {"callback_query": dict(govde, id="c", **{"from": {"id": kimden}})}
            u["callback_query"]["message"]["chat"] = {"id": sohbet}
        else:
            u = {"message": dict(govde, chat={"id": sohbet, "type": "private"}, **{"from": {"id": kimden}})}
        self.bot.isle(dict(u, update_id=self._u))

    def test_yabanci_kullanici_ve_sohbet_yetki_alamaz(self):
        self.durum.v["asistan_sid"] = "ses_cat"
        n = len(self.tg.giden)
        self.guncelle({"message_id": 1, "text": "/yetki"}, kimden=8)
        self.guncelle({"message_id": 2, "text": "/yetki"}, sohbet=43)
        self.assertEqual(len(self.tg.giden), n)
        self.bot.komut("/yetki", {"message_id": 3})
        soru = self.tg.giden[-1]
        ty = next(d["callback_data"] for s in soru["dugmeler"] for d in s if d["callback_data"].endswith("|v"))
        self.bot._izin_sor("ses_cat", {"id": "per_y", "action": "bash", "resources": ["ls"]}, 5)
        izin = self.tg.giden[-1]
        tam = next(d["callback_data"] for s in izin["dugmeler"] for d in s if d["callback_data"].endswith("|tam"))
        for veri, m in ((ty, soru), (tam, izin)):
            self.guncelle({"data": veri, "message": {"message_id": m["id"]}}, kimden=8)
            self.guncelle({"data": veri, "message": {"message_id": m["id"]}}, sohbet=43)
        self.assertIsNone(self.bot.tam_yetki_bitis("ses_cat"))
        self.assertEqual(self.oc.izin_yanit, [])

    def test_vazgec_yetki_vermez(self):
        self.durum.v["asistan_sid"] = "ses_cat"
        self.bot.komut("/yetki", {"message_id": 3})
        soru = self.tg.giden[-1]
        veri = next(d["callback_data"] for s in soru["dugmeler"] for d in s if d["callback_data"].endswith("|x"))
        self.guncelle({"data": veri, "message": {"message_id": soru["id"]}})
        self.assertIsNone(self.bot.tam_yetki_bitis("ses_cat"))

    def test_yeniden_baslatmada_kalici(self):
        self.bot.tam_yetki_ver("ses_cat")
        yeni = self.yeni_bot(A.Durum(self.yol))
        self.assertIsNotNone(yeni.tam_yetki_bitis("ses_cat"))

    def test_sure_dolunca_izin_yine_sorulur(self):
        self.durum.v["tam_yetki"] = {"ses_cat": time.time() - 1}
        self.bot._izin_sor("ses_cat", {"id": "per_d", "action": "bash", "resources": ["ls"]}, 5)
        self.assertEqual(self.oc.izin_yanit, [])
        self.assertIn("🔐", self.tg.giden[-1]["metin"])

    def test_otomatik_izin_hatasinda_yeniden_denenir(self):
        from yonlendirici.opencode import OpenCodeHata

        def bozuk(*a):
            raise OpenCodeHata("bağlantı")
        self.bot.tam_yetki_ver("ses_cat")
        self.oc.izin_yanitla = bozuk
        self.assertTrue(self.bot._ilk_kez("ses_cat", "per_o"))
        self.bot._izin_otomatik("ses_cat", {"id": "per_o", "action": "bash", "resources": ["ls"]}, 5)
        self.assertTrue(self.bot._ilk_kez("ses_cat", "per_o"))  # unutuldu: sonraki yoklamada yeniden ele alınır

    def test_tam_dugmesi_ayni_oturumun_diger_izinlerini_de_onaylar_digerine_dokunmaz(self):
        self.bot._izin_sor("ses_cat", {"id": "per_a", "action": "bash", "resources": ["ls"]}, 5)
        ilk = self.tg.giden[-1]
        self.bot._izin_sor("ses_cat", {"id": "per_b", "action": "edit", "resources": ["a.py"]}, 5)
        self.bot._izin_sor("ses_baska", {"id": "per_c", "action": "bash", "resources": ["ls"]}, 5)
        tam = next(d["callback_data"] for s in ilk["dugmeler"] for d in s if d["callback_data"].endswith("|tam"))
        self.guncelle({"data": tam, "message": {"message_id": ilk["id"]}})
        bekle(self.bot)
        self.assertEqual(sorted(self.oc.izin_yanit), [("ses_cat", "per_a", "once"), ("ses_cat", "per_b", "once")])
        self.assertIsNone(self.bot.tam_yetki_bitis("ses_baska"))

    def test_tam_dugmesi_hassas_askidaki_izni_onaylamaz(self):
        self.bot._izin_sor("ses_cat", {"id": "per_a", "action": "bash", "resources": ["ls"]}, 5)
        ilk = self.tg.giden[-1]
        self.bot._izin_sor("ses_cat", {"id": "per_b", "action": "edit", "resources": ["a.py"]}, 5)
        self.bot._izin_sor("ses_cat", {"id": "per_s", "action": "read",
                                       "patterns": ["/srv/u/.config/telegram-yonlendirici/token"]}, 5)
        hassas_soru = self.tg.giden[-1]
        tam = next(d["callback_data"] for s in ilk["dugmeler"] for d in s if d["callback_data"].endswith("|tam"))
        self.guncelle({"data": tam, "message": {"message_id": ilk["id"]}})
        bekle(self.bot)
        self.assertEqual(sorted(self.oc.izin_yanit), [("ses_cat", "per_a", "once"), ("ses_cat", "per_b", "once")])
        self.assertTrue(any(v.get("izin") == "per_s" for v in self.durum.v["bekleyen"].values()))
        # Hassas sorunun kendi düğmesi hâlâ çalışır.
        bir_kez = next(d["callback_data"] for s in hassas_soru["dugmeler"] for d in s if d["callback_data"].endswith("|once"))
        self.guncelle({"data": bir_kez, "message": {"message_id": hassas_soru["id"]}})
        self.assertIn(("ses_cat", "per_s", "once"), self.oc.izin_yanit)

    def test_bozuk_sure_ayarlari(self):
        for kotu in (float("nan"), float("inf"), True, 0, -1, "x"):
            self.ayar["tam_yetki_saat"] = kotu
            saat = self.bot._tam_yetki_saat()
            self.assertTrue(0 < saat <= 24, (kotu, saat))


if __name__ == "__main__":
    unittest.main()
