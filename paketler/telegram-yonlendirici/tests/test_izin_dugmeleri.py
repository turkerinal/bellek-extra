"""İzin sorusunun üç düğmesi (Bir kez, Her zaman, İzin ver + tam yetki) bekleyen aracı gerçekten sürdürür ve
modelin devam yanıtı Telegram'a gelir: Claude Code (izin_mcp), agy ve OpenCode yolları."""

import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from test_arka_uc import SahteCLI, agy_json, claude_json
from test_yonlendirici import SahteTG, ayar

from yonlendirici import ayar as A
from yonlendirici import cli_oturum as CO
from yonlendirici import izin_mcp as IM
from yonlendirici.arka_uc import Bilesik
from yonlendirici.bot import Bot
from yonlendirici.karar import Karar


def kosul_bekle(kosul, sn=5.0):
    son = time.time() + sn
    while time.time() < son and not kosul():
        time.sleep(0.01)
    return bool(kosul())


class IzinDugmeleriTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        kok = Path(self.tmp.name)
        self._eski = (A.AYAR_DIZINI, A.DURUM_DIZINI)
        A.AYAR_DIZINI, A.DURUM_DIZINI = kok / "ayar", kok / "durum"
        A.AYAR_DIZINI.mkdir()
        A.DURUM_DIZINI.mkdir()
        self.proje = kok / "proje"
        self.proje.mkdir()
        yonerge = kok / "asistan.md"
        yonerge.write_text("Sen asistansın.", encoding="utf-8")
        self.depo = CO.Depo(kok / "cli")
        self.ayar = ayar(dizinler=[str(self.proje)], asistan_model={"providerID": "claude-code", "id": "sonnet"},
                         asistan_yonerge=str(yonerge), arka_uclar=["claude-code", "agy"], izleme_azami_sn=10)
        (A.AYAR_DIZINI / "ayar.json").write_text(json.dumps(self.ayar), encoding="utf-8")
        self._which = mock.patch.object(CO.shutil, "which", side_effect=lambda ad, **k: f"/usr/bin/{ad}")
        self._which.start()
        self._home = mock.patch.object(Path, "home", return_value=kok / "ev")
        self._home.start()
        self.sahte = SahteCLI([])
        self.isciler = []
        self.cli = CO.CliArkaUc(self.ayar, self.depo, baslat=self.isci)
        self.durum = A.Durum(A.DURUM_DIZINI / "durum.json")
        self.durum.v.update(chat_id=42, user_id=7)
        self.tg = SahteTG()
        self.tg.cevapla = lambda cid, metin=None: None
        self.bot = Bot(self.tg, Bilesik(self.ayar, cli=self.cli), self.ayar, self.durum,
                       uyku=lambda s: time.sleep(0.005), izleme_aralik=0)

    def isci(self, sid):
        t = threading.Thread(target=CO.isci, args=(sid, self.depo, self.ayar, self.sahte), daemon=True)
        self.isciler.append(t)
        t.start()

    def tearDown(self):
        self.bot.dur_istegi.set()
        for t in self.bot.izleyiciler:
            t.join(2)
        for t in self.isciler:  # işçi yanıttan sonra da oturum klasörüne yazar; bitmeden silmek yarıştır
            t.join(10)
        self.assertFalse([t for t in self.isciler if t.is_alive()], "işçi bitmedi")
        self._home.stop()
        self._which.stop()
        A.AYAR_DIZINI, A.DURUM_DIZINI = self._eski
        self.tmp.cleanup()

    def bas(self, secim):
        soru = next(g for g in self.tg.giden if "🔐" in g["metin"] and g.get("dugmeler"))
        veri = next(d["callback_data"] for s in soru["dugmeler"] for d in s if d["callback_data"].endswith("|" + secim))
        self.bot.geri_cagri({"id": "c", "data": veri, "from": {"id": 7},
                             "message": {"message_id": soru["id"], "chat": {"id": 42}}})

    def calistir(self, saglayici, model, secim):
        s = self.cli.oturum_ac(str(self.proje), {"providerID": saglayici, "id": model}, None)
        sid = s["id"]
        self.bot.teslim(sid, "testleri koş", 5, Karar(sid, 1.0, "kilit"))
        return sid

    def yanit_geldi(self, metin):
        return kosul_bekle(lambda: any(metin in g["metin"] for g in self.tg.giden), 8)

    def _claude(self, secim):
        sonuc = {}

        def cevap(cmd):
            d = self.depo.dizin(self.sid)
            k = IM.karar_ver(d, "Bash", {"command": "pytest -q"}, uyu=lambda _: time.sleep(0.01), bekleme=8)
            sonuc["k"] = k
            return claude_json(f"izin sonucu {k['behavior']}, devam ettim")

        self.sahte.yanitlar.append(cevap)
        self.sid = self.cli.oturum_ac(str(self.proje), {"providerID": "claude-code", "id": "sonnet"}, None)["id"]
        self.bot.teslim(self.sid, "testleri koş", 5, Karar(self.sid, 1.0, "kilit"))
        self.assertTrue(kosul_bekle(lambda: any("🔐" in g["metin"] for g in self.tg.giden)), self.tg.giden)
        self.bas(secim)
        self.assertTrue(self.yanit_geldi("izin sonucu allow, devam ettim"), [g["metin"] for g in self.tg.giden])
        self.assertEqual(sonuc["k"]["behavior"], "allow")

    def test_claude_bir_kez(self):
        self._claude("once")

    def test_claude_her_zaman(self):
        self._claude("always")

    def test_claude_tam_yetki(self):
        self._claude("tam")
        self.assertIsNotNone(self.bot.tam_yetki_bitis(self.sid))

    def _agy(self, secim):
        ilk = agy_json("izin lazım")
        d = json.loads(ilk[1].splitlines()[-1])
        d["denied_actions"] = [{"action": "command", "display_name": "komut"}]
        self.sahte.yanitlar += [(0, json.dumps(d), ""), agy_json("izinle devam ettim")]
        self.sid = self.cli.oturum_ac(str(self.proje), {"providerID": "agy", "id": "gemini"}, None)["id"]
        with mock.patch.object(CO, "agy_kancasi_var", return_value=True):
            self.bot.teslim(self.sid, "testleri koş", 5, Karar(self.sid, 1.0, "kilit"))
            self.assertTrue(kosul_bekle(lambda: any("🔐" in g["metin"] for g in self.tg.giden)), self.tg.giden)
            self.bas(secim)
            self.assertTrue(self.yanit_geldi("izinle devam ettim"), [g["metin"] for g in self.tg.giden])
        # bellek'in tests/test_bot_is_sonucu.py dosyasındaki metinle birebir: işaret en başta ve kendi satırında
        self.assertEqual(self.sahte.komutlar[1][2], "[İZİN YANITI — bunu bot iletti]\n"
                                                    "Kullanıcı istediğin izni verdi. Kaldığın yerden devam et.")
        self.assertNotIn("[İZİN YANITI", self.sahte.komutlar[0][2])

    def test_agy_bir_kez(self):
        self._agy("once")

    def test_agy_her_zaman(self):
        self._agy("always")

    def test_agy_tam_yetki(self):
        self._agy("tam")


if __name__ == "__main__":
    unittest.main()


from test_denetim import Ortam as OcOrtam  # noqa: E402


class OpenCodeIzinDugmeleriTest(OcOrtam):
    """OpenCode yolu: her düğme izni OpenCode'a doğru kararla yanıtlar (tam yetki: bu izin bir kez + süreli yetki)."""

    def _bas(self, secim, beklenen):
        self.tg.cevapla = lambda cid, metin=None: None
        self.bot._izin_sor("ses_cat", {"id": "per_9", "action": "bash"}, 5)
        soru = self.tg.giden[-1]
        veri = next(d["callback_data"] for s in soru["dugmeler"] for d in s if d["callback_data"].endswith("|" + secim))
        self.bot.geri_cagri({"id": "c", "data": veri, "from": {"id": 7},
                             "message": {"message_id": soru["id"], "chat": {"id": 42}}})
        self.assertTrue(kosul_bekle(lambda: self.oc.izin_yanit))
        self.assertEqual(self.oc.izin_yanit[0], ("ses_cat", "per_9", beklenen))
        self.assertFalse(any(v.get("tur") == "izin" for v in self.durum.v["bekleyen"].values()))

    def test_bir_kez(self):
        self._bas("once", "once")
        self.assertIsNone(self.bot.tam_yetki_bitis("ses_cat"))

    def test_her_zaman(self):
        self._bas("always", "always")
        self.assertIsNone(self.bot.tam_yetki_bitis("ses_cat"))

    def test_tam_yetki(self):
        self._bas("tam", "once")
        self.assertIsNotNone(self.bot.tam_yetki_bitis("ses_cat"))


class IzinSonrasiBilgiTest(OcOrtam):
    """Onaydan sonra düzenlenen soru, izlenen oturumda modelin sürdüğünü ve yanıtın geleceğini söyler."""

    def _duzenleme(self, secim, izlenen=True):
        self.tg.cevapla = lambda cid, metin=None: None
        if izlenen:
            with self.durum.kilit:
                self.durum.v.setdefault("izlenen", {})["m1"] = {"sid": "ses_cat", "mesaj_id": "m1"}
        self.bot._izin_sor("ses_cat", {"id": "per_5", "action": "bash"}, 5)
        soru = self.tg.giden[-1]
        veri = next(d["callback_data"] for s in soru["dugmeler"] for d in s if d["callback_data"].endswith("|" + secim))
        self.bot.geri_cagri({"id": "c", "data": veri, "from": {"id": 7},
                             "message": {"message_id": soru["id"], "chat": {"id": 42}}})
        self.assertTrue(kosul_bekle(lambda: any(m == soru["id"] for m, _, _ in self.tg.duzenlenen)))
        return next(t for m, t, _ in self.tg.duzenlenen if m == soru["id"])

    def test_onaylarda_surdugu_soylenir(self):
        for secim in ("once", "always", "tam"):
            with self.subTest(secim=secim):
                self.tg.duzenlenen.clear()
                self.assertIn("bitince yanıtını buraya ileteceğim", self._duzenleme(secim))

    def test_retde_ve_izlenmeyen_oturumda_soylenmez(self):
        self.assertNotIn("ileteceğim", self._duzenleme("reject"))
        with self.durum.kilit:
            self.durum.v["izlenen"] = {}
        self.tg.duzenlenen.clear()
        self.assertNotIn("ileteceğim", self._duzenleme("once", izlenen=False))
