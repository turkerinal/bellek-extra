"""İş kademeleri (/kademe, öneri bildirimi, asistan-oc ac --kademe): sahte bot, geçici kasa, sahte `bellek`."""

import contextlib
import io
import json
import os
import unittest
import sys
import time
from pathlib import Path
from unittest import mock

from test_denetim import Ortam
from yonlendirici import asistan_cli as C
from yonlendirici import ayar as A
from yonlendirici import kademe as KD


def halka(ref, ad, **ek):
    return {"ref": ref, "ad": ad, "durum": "hazir", "not": "", **ek}


DURUM = {
    "surum": 1, "kuruldu": True, "geri_var": True,
    "kademeler": [
        {"ad": "hafif", "zincir": [halka("claude:haiku#medium", "Haiku"), halka("codex:luna#medium", "Luna")]},
        {"ad": "orta", "zincir": [halka("agy:gemini-orta", "Gemini", durum="giris", **{"not": "giriş yapılmamış"})]},
        {"ad": "guclu", "zincir": []},
    ],
    "araclar": [{"ad": "claude", "kota": [{"havuz": "claude", "pencere": "7g", "kullanim": 0.82},
                                          {"havuz": "claude", "pencere": "5s", "kullanim": 0.2}]}],
    "oneriler": [{"id": "hafif-3fa2c1", "kademe": "hafif", "metin": "Haiku yerine Luna", "nedenler": ["daha ucuz"]}],
}
LISTE = {"modeller": [halka("claude:haiku#medium", "Haiku", onerilir=True), halka("codex:luna#medium", "Luna")]}

# Argümanları günlüğe yazar; yanıtı `yanit.json`dan (ilk argümana göre) okur.
BELLEK = """#!%s
import json, os, sys
assert os.environ["BELLEK_VAULT"] == os.getcwd() and sys.argv[1] == "model" and sys.argv[-1] == "--json"
arg = sys.argv[2:-1]
open("cagrilar", "a").write(json.dumps(arg) + "\\n")
y = json.load(open("yanit.json"))
kod, cikti = y.get(arg[0] if arg else "", [0, {"ok": True, "metin": "Yapıldı: " + " ".join(arg)}])
sys.stdout.write(cikti if isinstance(cikti, str) else json.dumps(cikti))
sys.exit(kod)
""" % sys.executable


def ogle(gun=0, saat=12):
    return time.mktime((2027, 3, 10 + gun, saat, 0, 0, 0, 0, -1))


class KademeOrtami(Ortam):
    def setUp(self):
        super().setUp()
        self.kasa = Path(self.tmp.name).resolve() / "kasa"
        self.kasa.mkdir(mode=0o700)
        self.ayar["bellek_vault"] = str(self.kasa)
        self.motor = self.kasa / "bellek"
        self.motor.write_text(BELLEK)
        self.motor.chmod(0o700)
        self.yanit = {"": [0, DURUM], "liste": [0, LISTE]}
        self.yaz_yanit()
        self.cevaplar, self.kaldirilan = [], []
        self.tg.cevapla = lambda cid, metin=None: self.cevaplar.append(metin)
        self.tg.dugme_kaldir = lambda chat, mid: self.kaldirilan.append(mid)
        self._uid = 0

    def yaz_yanit(self, **ek):
        self.yanit.update(ek)
        (self.kasa / "yanit.json").write_text(json.dumps(self.yanit))

    def cagrilar(self):
        yol = self.kasa / "cagrilar"
        return [json.loads(s) for s in yol.read_text().splitlines()] if yol.exists() else []

    def bekle(self):
        for t in list(self.bot.izleyiciler):
            t.join(5)
            self.assertFalse(t.is_alive())

    def komut(self, metin="/kademe", kim=7):
        self._uid += 1
        self.bot.isle({"update_id": self._uid, "message": {"message_id": 9, "text": metin, "from": {"id": kim},
                                                           "chat": {"id": 42, "type": "private"}}})
        self.bekle()

    def son(self):
        """Son gönderilen ya da düzenlenen ileti: (kimlik, metin, düğmeler)."""
        if self.tg.duzenlenen:
            return self.tg.duzenlenen[-1]
        g = self.tg.giden[-1]
        return g["id"], g["metin"], g["dugmeler"]

    def veri(self, yazi, ileti=None):
        mid, _, dugmeler = ileti or self.son()
        return mid, next(d["callback_data"] for satir in dugmeler for d in satir if d["text"].startswith(yazi))

    def bas(self, yazi, ileti=None, kim=7):
        mid, veri = self.veri(yazi, ileti)
        self._uid += 1
        self.bot.isle({"update_id": self._uid, "callback_query": {
            "id": "cq", "data": veri, "from": {"id": kim}, "message": {"message_id": mid, "chat": {"id": 42}}}})
        self.bekle()


class KademeSayfasiTest(KademeOrtami):
    def test_sayfa_metni_ve_dugmeler(self):
        self.komut()
        _, metin, dugmeler = self.son()
        for parca in ("Hafif: Haiku (claude)", "Yedek: Luna (codex)", "Orta: Gemini (agy)", "Güçlü: seçilmemiş",
                      "⚠️ Gemini: giriş yapılmamış", "📊 Kota: claude 7g %82", "1) Haiku yerine Luna"):
            self.assertIn(parca, metin)
        self.assertNotIn("5s", metin)
        self.assertEqual([d["text"] for s in dugmeler for d in s],
                         ["✅ Uygula", "✖ Reddet", "Hafif değiştir", "Orta değiştir", "Güçlü değiştir",
                          "↩ Geri al", "🔄 Tara", "✖ Kapat"])
        self.yaz_yanit(**{"": [0, dict(DURUM, geri_var=False, oneriler=[])]})
        self.komut()
        self.assertNotIn("↩ Geri al", str(self.tg.giden[-1]["dugmeler"]))
        self.assertNotIn("Öneriler", self.tg.giden[-1]["metin"])

    def test_uygula_reddet_geri_tara(self):
        for yazi, arglar in (("✅ Uygula", ["onayla", "hafif-3fa2c1"]), ("✖ Reddet", ["reddet", "hafif-3fa2c1"]),
                             ("↩ Geri al", ["geri"]), ("🔄 Tara", ["tara"])):
            with self.subTest(yazi=yazi):
                self.tg.duzenlenen.clear()
                self.komut()
                ilk = self.son()
                self.bas(yazi, ilk)
                self.assertEqual(self.cagrilar()[-2:], [arglar, []])
                _, metin, dugmeler = self.son()
                self.assertTrue(metin.startswith(f"✓ Yapıldı: {' '.join(arglar)}\n\n⚙️ İş modelleri"), metin)
                self.assertTrue(dugmeler)
                once = self.cagrilar()
                self.bas(yazi, ilk)  # düğme bir kez çalışır
                self.assertEqual(self.cagrilar(), once)

    def test_hata_sonucu_ustte_ve_kapat(self):
        self.yaz_yanit(onayla=[1, {"ok": False, "metin": "Öneri artık yok."}])
        self.komut()
        self.bas("✅ Uygula")
        self.assertTrue(self.son()[1].startswith("⚠️ Öneri artık yok."))
        n = len(self.cagrilar())
        self.bas("✖ Kapat")
        self.assertEqual(len(self.cagrilar()), n)
        self.assertEqual(self.kaldirilan[-1], self.son()[0])

    def test_listeden_degistir(self):
        self.oc.modeller = lambda dizin: [{"providerID": "openai", "id": "astra", "variants": ["low", "medium"]}]
        self.komut()
        self.bas("Orta değiştir")
        self.bas("openai")
        self.bas("astra")
        self.assertEqual(self.cagrilar(), [[]])
        self.bas("◀ Geri")
        self.bas("astra")
        self.bas("medium")
        self.assertEqual(self.cagrilar()[-2:], [["ata", "orta", "openai/astra#medium"], []])
        self.bas("Hafif değiştir")
        self.bas("◀ Geri")
        self.assertTrue(self.son()[1].startswith("⚙️ İş modelleri"))

    def test_sayfa_sira_iptal(self):
        self.oc.modeller = lambda dizin: [{"providerID": "agy", "id": f"Model {i}"} for i in range(25)]
        self.komut()
        self.bas("Hafif değiştir")
        self.bas("agy")
        self.assertIn("sayfa 1/2", self.son()[1])
        self.bas("Sonraki")
        self.bas("Model 24")
        self.bas("◀ Geri")
        self.assertIn("sayfa 2/2", self.son()[1])
        self.bas("Model 24")
        self.bas("✖ İptal")
        self.assertEqual(self.cagrilar(), [[]])

    def test_soz_ve_yazi(self):
        self.oc.modeller = lambda dizin: [{"providerID": "opencode-go", "id": "deepseek-v4.1-flash", "variants": ["low", "max"]}]
        for ses in (True, False):
            self.tg.duzenlenen.clear()
            metin = "Bundan sonra basit işler için DeepSeek V4.1 Flash maks kullan."
            if ses:
                self.tg.dosya_indir = lambda fid, yol, **kw: yol.write_bytes(b"ses")
                with mock.patch("yonlendirici.bot.GOLGE.ses_coz_ve_kaydet", return_value={"text": metin}), \
                        mock.patch.object(self.bot.uzun_ses, "uzun_mu", return_value=(False, 3)):
                    self.bot._ses_isle({"file_id": "ses"}, 9, None, None, kim=7)
                    self.bekle()
            else:
                self.komut(metin)
            self.assertIn("opencode-go/deepseek-v4.1-flash#max", self.son()[1])
            self.bas("✅ Kaydet")
            self.assertEqual(self.cagrilar()[-2:], [["ata", "hafif", "opencode-go/deepseek-v4.1-flash#max"], []])
        for metin in ("Bu iş için hafif kademesinde ds kullan", "Hafif işlerde ds kullan", "Sadece bu sefer yönetici opus olsun"):
            self.assertIsNone(KD.kalici_istek(metin))

    def test_yonetici_esit_ve_eski_efor(self):
        ms = [{"providerID": "openai", "id": "astra", "variants": ["medium"]},
              {"providerID": "claude-agent", "id": "opus", "variants": ["low"]}]
        self.oc.modeller = lambda dizin: ms
        self.komut("Kalıcı yönetici tercihim openai/astra#medium veya claude-agent/opus#low")
        self.assertIn("Öncelik yok", self.son()[1])
        ms[0]["variants"] = ["high"]
        self.bas("✅ Kaydet")
        self.assertEqual(self.cagrilar(), [[]])

    def test_turkce_kademe_ve_efor(self):
        for ad, k in (("Hafif", "hafif"), ("Orta", "orta"), ("Güçlü", "guclu")):
            self.assertEqual(KD.kalici_istek(f"Bundan sonra {ad} işler için Opus düşük kullan."), (k, ["opus düşük"]))
        self.assertIsNone(KD.kalici_istek("Yönetici paneli mavi olsun"))
        self.assertEqual(KD.kalici_istek("Yönetici modeli Opus düşük olsun"), ("guclu", ["opus düşük"]))
        self.oc.modeller = lambda dizin: [{"providerID": "claude-agent", "id": "opus", "variants": ["low", "high"]}]
        self.komut("Güçlü kademeyi Opus düşük efor yap.")
        self.bas("✅ Kaydet")
        self.assertEqual(self.cagrilar()[-2], ["ata", "guclu", "claude-agent/opus#low"])
        self.assertIsNone(KD.kalici_istek("Hafif kademesinde bu raporu hazırla"))

    def test_model_menusunden_acilir(self):
        self.durum.v["asistan_sid"] = "ses_cat"
        self.oc.modeller = lambda dizin: [{"providerID": "claude-agent", "id": "sonnet"}]
        self.komut("/model")
        self.bas("⚙️ İş modelleri")
        self.assertTrue(self.son()[1].startswith("⚙️ İş modelleri"))

    def test_yabanci_dokunamaz_ve_komut_calistiramaz(self):
        self.komut(kim=8)
        self.assertEqual((self.tg.giden, self.cagrilar()), ([], []))
        self.komut()
        self.bas("✅ Uygula", kim=8)
        self.assertEqual(self.cagrilar(), [[]])

    def test_eski_motor_bozuk_cikti_ve_guvenilmeyen_kasa(self):
        self.yaz_yanit(**{"": [2, ""]})
        self.komut()
        self.assertIn("motorunu güncelleyin", self.tg.giden[-1]["metin"])
        self.assertFalse(self.tg.giden[-1]["dugmeler"])
        for cikti in ("GİZLİ", "[]", "{}", "[" * 3000):
            self.yaz_yanit(**{"": [0, cikti]})
            self.komut()
            self.assertEqual(self.tg.giden[-1]["metin"], KD._OKUNAMADI)
        self.yaz_yanit(**{"": [0, {"kademeler": [None, {"ad": []}, {"ad": "orta", "zincir": 3}], "araclar": {},
                                   "oneriler": [{"id": "--x"}, {"id": "a", "kademe": [], "nedenler": 1}]}]})
        self.komut()
        self.assertIn("1) a", self.tg.giden[-1]["metin"])
        once = self.cagrilar()
        self.motor.chmod(0o777)
        self.komut()
        self.assertIn("bellek_vault", self.tg.giden[-1]["metin"])
        self.assertEqual(self.cagrilar(), once)


class KademeSuAnTest(KademeOrtami):
    def test_gecici_gecis_gosterilir(self):
        haiku, luna = halka("claude:haiku", "Haiku", durum="kota", **{"not": "claude kotası %100 dolu, açılış 29.12 18:30"}), \
            halka("codex:luna", "Luna")
        for simdi, metin in ((luna, "Şu an: Luna (codex), geçici"), (None, "Şu an kullanılabilir model yok"), (haiku, None), (5, "yok")):
            self.yaz_yanit(**{"": [0, {**DURUM, "kademeler": [{"ad": "hafif", "zincir": [haiku, luna], "simdi": simdi}]}]})
            self.komut()
            sayfa = self.son()[1]
            self.assertIn("açılış 29.12 18:30", sayfa)
            self.assertIn(metin, sayfa) if metin else self.assertNotIn("Şu an", sayfa)


class KademeBildirimiTest(KademeOrtami):
    def tik(self, simdi):
        self.bot.kademe_bildirim_tik(simdi)
        self.bekle()

    def bildirimler(self):
        return [g for g in self.tg.giden if g["metin"].startswith("💡")]

    def test_bir_kez_duyurulur_ve_dugmeleri_calisir(self):
        self.tik(ogle())
        g, = self.bildirimler()
        self.assertIn("Haiku yerine Luna", g["metin"])
        self.tik(ogle(saat=13))  # günde bir
        self.assertEqual(len(self.cagrilar()), 1)
        self.tik(ogle(gun=1))  # aynı öneri yeniden duyurulmaz
        self.assertEqual((len(self.cagrilar()), len(self.bildirimler())), (2, 1))
        yeni = dict(DURUM["oneriler"][0], id="orta-1", metin="Orta: yeni öneri")
        self.yaz_yanit(**{"": [0, dict(DURUM, oneriler=DURUM["oneriler"] + [yeni])]})
        self.tik(ogle(gun=2))
        g = self.bildirimler()[-1]
        self.assertIn("Orta: yeni öneri", g["metin"])
        self.assertNotIn("Haiku yerine Luna", g["metin"])  # duyurulmuş öneri yeni haberde yinelenmez
        self.bas("✅ Uygula", (g["id"], g["metin"], g["dugmeler"]))
        self.assertIn(["onayla", "orta-1"], self.cagrilar())

    def test_saat_disi_kapali_eslesmemis_guvenilmeyen_ve_hata_sessiz(self):
        self.tik(ogle(saat=8))
        self.tik(ogle(saat=22))
        self.ayar["kademe_bildirim"] = False
        self.tik(ogle())
        self.ayar["kademe_bildirim"] = True
        self.durum.v["chat_id"] = None
        self.tik(ogle())
        self.durum.v["chat_id"] = 42
        self.motor.chmod(0o777)
        self.tik(ogle())
        self.assertEqual(self.cagrilar(), [])
        self.motor.chmod(0o700)
        self.yaz_yanit(**{"": [2, ""]})
        self.tik(ogle())
        self.assertEqual((len(self.cagrilar()), self.tg.giden), (1, []))
        self.assertTrue(A.VARSAYILAN["kademe_bildirim"])


class AsistanKademeTest(KademeOrtami):
    def setUp(self):
        super().setUp()
        self._eski = (A.AYAR_DIZINI, A.DURUM_DIZINI)
        A.DURUM_DIZINI = Path(self.tmp.name) / "d"
        A.AYAR_DIZINI.mkdir()
        (A.AYAR_DIZINI / "ayar.json").write_text(json.dumps({"dizinler": ["/d"], "bellek_vault": str(self.kasa)}))
        self.oc.modeller = lambda dizin: [
            {"providerID": "claude-code", "id": "haiku", "variants": ["low", "medium"]},
            {"providerID": "agy", "id": "gem"},
            {"providerID": "opencode-go", "id": "ds", "variants": [{"id": "high"}]}]

    def tearDown(self):
        A.AYAR_DIZINI, A.DURUM_DIZINI = self._eski
        super().tearDown()

    def ac(self, *zincir):
        self.yaz_yanit(coz=[0, {"kademe": "orta", "zincir": [halka(r, r, abonelik=True) for r in zincir]}])
        cikti = io.StringIO()
        with contextlib.redirect_stdout(cikti), contextlib.redirect_stderr(cikti):
            kod = C.ana(["ac", "--baslik", "iş", "--metin", "yap", "--kademe", "orta"], oc=self.oc)
        self.assertEqual(kod, 0, cikti.getvalue())
        return self.oc.acilan[-1][1], cikti.getvalue()

    @unittest.skipUnless(os.environ.get("KADEME_MOTOR"), "iki depo testi: KADEME_MOTOR=.../bin/bellek")
    def test_sesten_is_acilisina(self):
        import shlex
        motor = Path(os.environ["KADEME_MOTOR"]).resolve(strict=True)
        self.motor.write_text("#!/bin/sh\nexec " + shlex.quote(str(motor)) + ' "$@"\n')
        with mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": str(self.kasa / "cf"), "XDG_STATE_HOME": str(self.kasa / "st"),
                                          "BELLEK_MODEL_TARA": "0", "PATH": str(self.kasa) + os.pathsep + os.environ["PATH"]}):
            ad = "deepseek-v4.1-flash"
            tam = "opencode-go/" + ad
            self.oc.modeller = lambda dizin: [{"providerID": "opencode-go", "id": ad, "variants": ["low", "max"]}]
            (self.kasa / "opencode").symlink_to(sys.executable)
            env = self.kasa / "st/bellek/model/envanter.json"
            env.parent.mkdir(parents=True)
            m = {"cli": "opencode", "id": ad, "ad": ad, "model": tam, "havuz": "opencode-go", "abonelik": True,
                 "eforlar": ["low", "max"], "girdi": 0.1, "cikti": 0.5, "tarih": "2026-12-01"}
            env.write_text(json.dumps({"araclar": {"opencode": {"durum": "hazir", "modeller": [m]}}}))
            self.tg.dosya_indir = lambda fid, yol, **kw: yol.write_bytes(b"ses")
            soz = "Bundan sonra alt ajanlar ve basit işler için DeepSeek V4.1 Flash maks kullan."
            with mock.patch("yonlendirici.bot.GOLGE.ses_coz_ve_kaydet", return_value={"text": soz}), \
                    mock.patch.object(self.bot.uzun_ses, "uzun_mu", return_value=(False, 3)):
                self.bot._ses_isle({"file_id": "ses"}, 9, None, None, kim=7)
                self.bekle()
            self.bas("✅ Kaydet")
            self.assertIn("Hafif: " + tam + "#max", self.son()[1])
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(C.ana(["ac", "--baslik", "iş", "--metin", "yap", "--kademe", "hafif"], oc=self.oc), 0)
            self.assertEqual(self.oc.acilan[-1][1], {"providerID": "opencode-go", "id": ad, "variant": "max"})

    def test_tam_saglayici_degismez(self):
        self.oc.modeller = lambda dizin: [{"providerID": "claude-agent", "id": "opus", "variants": ["low"]},
                                          {"providerID": "openai", "id": "astra", "variants": ["medium"]}]
        for ref, hedef in [("codex:astra#medium", "openai/astra#medium"), ("claude:opus#low", "claude-agent/opus#low")]:
            self.yaz_yanit(coz=[0, {"kademe": "guclu", "zincir": [halka(ref, ref, abonelik=True, hedef=hedef)]}])
            self.assertEqual(C._kademe_modeli(self.oc, self.ayar, "guclu")[0], hedef)
        self.yaz_yanit(coz=[0, {"kademe": "guclu", "zincir": [halka("claude:opus#low", "Opus", abonelik=True,
                                                                     hedef="openai/astra#medium")]}])
        with self.assertRaises(ValueError):
            C._kademe_modeli(self.oc, self.ayar, "guclu")

    def test_eslesme_codex_atlanir_reddedilen_gecilir(self):
        ref, cikti = self.ac("codex:luna#medium", "claude:yok#medium", "claude:haiku#max", "claude:haiku#medium")
        self.assertEqual(ref, {"providerID": "claude-code", "id": "haiku", "variant": "medium"})
        self.assertIn("model: claude-code/haiku#medium", cikti)
        self.assertIn("kademe orta: claude:haiku#medium seçildi (buradan açılamayan: codex:luna#medium, claude:yok#medium, "
                      "claude:haiku#max)", cikti)
        self.assertEqual(self.cagrilar()[-1], ["coz", "orta"])
        self.assertEqual(self.ac("agy:gem#high")[0], {"providerID": "agy", "id": "gem"})
        self.assertEqual(self.ac("opencode:opencode-go/ds#high")[0], {"providerID": "opencode-go", "id": "ds", "variant": "high"})

    def test_guvenilmeyen_kasa_veya_motor_hatasi_varsayilana_dusmez(self):
        self.motor.chmod(0o777)
        self.oc.oc, self.oc.etkin = None, ["claude-code"]
        with self.assertRaisesRegex(ValueError, "başlatılmadı"):
            C._kademe_modeli(self.oc, self.ayar, "orta")
        self.assertFalse(self.oc.acilan)
        with mock.patch.object(KD, "coz", side_effect=KD.Hata("özel ayrıntı")):
            with self.assertRaises(ValueError) as hata:
                C._kademe_modeli(self.oc, self.ayar, "orta")
            self.assertNotIn("özel ayrıntı", str(hata.exception))

    def test_model_ile_birlikte_verilmez(self):
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            C.ana(["ac", "--baslik", "iş", "--kademe", "orta", "--model", "go/ds"], oc=self.oc)

    def test_bellek_model_alt_komutlari(self):
        def calistir(*arg):
            with mock.patch("subprocess.run") as run, contextlib.redirect_stderr(io.StringIO()):
                run.return_value = mock.Mock(stdout="", stderr="", returncode=0)
                C.ana(["bellek", "model", *arg], oc=self.oc)
                return run.called
        for arg in ([], ["--json"], ["durum"], ["liste"], ["coz", "orta"], ["sil"], ["--vault", "/x"]):
            self.assertFalse(calistir(*arg), arg)

    def test_asistan_tablo_degistiremez(self):
        for args in (["ata", "hafif", "openai/astra"], ["sec", "orta", "claude:haiku"], ["onayla", "hepsi"], ["geri"], ["reddet", "a"], ["tara"]):
            with self.subTest(args=args), mock.patch("subprocess.run") as run, contextlib.redirect_stderr(io.StringIO()):
                run.return_value = mock.Mock(stdout="", stderr="", returncode=0)
                self.assertNotEqual(C.ana(["bellek", "model", *args], oc=self.oc), 0)
                run.assert_not_called()

    def test_guvenli_halka_yoksa_is_acilmaz(self):
        for zincir in ([], [halka("codex:luna", "Luna")], [halka("claude:haiku", "Haiku", durum="kota", abonelik=True)],
                       [halka("opencode:go/ds", "DS", abonelik=False)], [halka("agy:yok", "Yok", abonelik=True)]):
            with self.subTest(zincir=zincir), mock.patch.object(self.oc, "oturum_ac", wraps=self.oc.oturum_ac) as ac:
                self.yaz_yanit(coz=[0, {"kademe": "orta", "zincir": zincir}])
                out = io.StringIO()
                with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
                    kod = C.ana(["ac", "--baslik", "iş", "--metin", "özel içerik", "--kademe", "orta"], oc=self.oc)
                ac.assert_not_called()
                self.assertNotEqual(kod, 0)
                self.assertIn("başlatılmadı", out.getvalue())
                self.assertNotIn("özel içerik", out.getvalue())

    def test_acik_secim_kademe_olmadan_korunur(self):
        with mock.patch.object(KD, "coz") as coz, contextlib.redirect_stdout(io.StringIO()):
            kod = C.ana(["ac", "--baslik", "iş", "--metin", "x", "--model", "claude-code/haiku#low"], oc=self.oc)
        self.assertEqual(kod, 0)
        coz.assert_not_called()
        self.assertEqual(self.oc.acilan[-1][1], {"providerID": "claude-code", "id": "haiku", "variant": "low"})

    def test_eski_motor_ve_yanlis_kademe_secim_izni_degil(self):
        for k, h in (("orta", halka("claude:haiku", "Haiku")),
                     ("hafif", halka("claude:haiku", "Haiku", abonelik=True))):
            self.yaz_yanit(coz=[0, {"kademe": k, "zincir": [h]}])
            with self.assertRaisesRegex(ValueError, "başlatılmadı"):
                C._kademe_modeli(self.oc, self.ayar, "orta")
