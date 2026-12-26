"""Ücretsiz model bölümü, desteklenmeyen efor, model düşme bildirimi ve tur hatası görünürlüğü (2026-12-26)."""

import contextlib
import io
import json
import time
from pathlib import Path
from types import SimpleNamespace

from test_asistan import AsistanOrtam
from test_model_menusu import MenuOrtam, oc_modeli, grup_adi
from test_yonlendirici import SahteOC, SahteTG, ayar, oturum

from yonlendirici import asistan_cli as C
from yonlendirici import ayar as A
from yonlendirici.bot import Bot
from yonlendirici.opencode import efor_duzelt, hata_ozeti, ucretsiz_model


class UcretsizAracTest(AsistanOrtam):
    def test_ucretsiz_model_tanimi_ucret_dilimlerine_gore(self):
        self.assertTrue(ucretsiz_model({"providerID": "opencode", "id": "deepseek-v4.1-flash-free",
                                        "cost": [{"input": 0, "output": 0}], "type": "chat"}))
        self.assertTrue(ucretsiz_model({"providerID": "opencode-go", "id": "iceman-contributor-free",
                                        "cost": [{"input": 0, "output": 0}], "type": "chat"}))
        self.assertFalse(ucretsiz_model({"providerID": "opencode-go", "id": "deepseek-v4.1-flash",
                                         "cost": [{"input": 0.15, "output": 0.6}], "type": "chat"}))
        self.assertFalse(ucretsiz_model({"providerID": "claude-agent", "id": "sonnet",
                                         "cost": [{"input": 0, "output": 0}], "type": "chat"}))

    def test_desteklenmeyen_efor_gonderilmez_ve_soylenir(self):
        m = {"providerID": "opencode", "id": "iceman-free", "variants": []}
        ref, uyari = efor_duzelt({"providerID": "opencode", "id": "iceman-free", "variant": "max"}, m)
        self.assertEqual(ref, {"providerID": "opencode", "id": "iceman-free"})
        self.assertIn("max", uyari)
        self.assertIn("varsayılan", uyari)
        m2 = {"providerID": "opencode", "id": "hy4-flash-free", "variants": [{"id": "none"}, {"id": "high"}]}
        ref, uyari = efor_duzelt({"providerID": "opencode", "id": "hy4-flash-free", "variant": "max"}, m2)
        self.assertEqual(ref, {"providerID": "opencode", "id": "hy4-flash-free"})
        self.assertIn("max", uyari)
        ref, uyari = efor_duzelt({"providerID": "opencode", "id": "hy4-flash-free", "variant": "high"}, m2)
        self.assertEqual(ref["variant"], "high")
        self.assertIsNone(uyari)

    def test_hata_ozeti_ic_govdeyi_ve_maskeyi_kullanir(self):
        ic = {"error": {"type": "FreeLimitGoActiveError",
                        "message": "Free usage limit reached token=GIZLI123456"}}
        m = {"error": {"type": "provider.go-active", "message": "OpenCode Go is active", "status": 429,
                       "response": {"body": json.dumps(ic)}}}
        h = hata_ozeti(m)
        self.assertIn("provider.go-active/FreeLimitGoActiveError", h)
        self.assertIn("HTTP 429", h)
        self.assertIn("Free usage limit reached", h)
        self.assertNotIn("GIZLI123456", h)


class UcretsizMenuTest(MenuOrtam):
    def tearDown(self):
        self.bot.dur_istegi.set()
        for t in list(self.bot.izleyiciler):
            t.join(2)
        super().tearDown()

    def katalog_kur(self):
        self.kur([
            oc_modeli("claude-agent", "sonnet", "Sonnet", ("low", "high")),
            oc_modeli("opencode", "deepseek-v4.1-flash-free", "DeepSeek Free", ("low", "high", "max")),
            oc_modeli("opencode", "iceman-free", "Iceman Free"),
            oc_modeli("opencode-go", "iceman-contributor-free", "Iceman Contributor Free"),
            oc_modeli("opencode-go", "deepseek-v4.1-flash", "DeepSeek Go", ("low", "high", "max")),
        ])
        for m in self.oc.katalog:
            if m["providerID"] in ("opencode", "opencode-go"):
                m["cost"] = [{"input": 0, "output": 0}] if m["id"].endswith("-free") else [{"input": 0.1, "output": 0.2}]

    def test_ucretsiz_bolumu_ilk_sirada_ve_secilebilir(self):
        self.katalog_kur()
        self.msj("/model")
        m = self.son()
        dugmeler = [x for x in self.dugmeler(m) if not any(g in x["text"] for g in ("◀", "▶", "✖"))]
        self.assertTrue(dugmeler[0]["text"].startswith("Ücretsiz · 3"), dugmeler)
        self.dokun(m, "Ücretsiz")
        liste = self.son()
        self.assertIn("Ücretsiz — 3 model", liste["metin"])
        adlar = " ".join(x["text"] for x in self.dugmeler(liste))
        self.assertIn("DeepSeek Free", adlar)
        self.assertIn("Iceman Free", adlar)
        self.assertIn("Iceman Contributor Free", adlar)
        self.assertNotIn("DeepSeek Go", adlar)
        self.dokun(liste, "DeepSeek Free")
        self.assertEqual(self.oc.degisen[-1], ("ses_asis", {"providerID": "opencode",
                                                            "id": "deepseek-v4.1-flash-free"}))
        self.assertIn("Efor seçin", self.son()["metin"])

    def test_asistan_modeli_eforu_desteklenmiyorsa_gonderilmez_ve_uyarilir(self):
        self.katalog_kur()
        self.a["asistan_model"] = {"providerID": "opencode", "id": "iceman-free", "variant": "max"}
        self.durum.v["asistan_sid"] = None
        self.msj("merhaba")
        _, ref, _ = self.oc.acilan[-1]
        self.assertEqual(ref, {"providerID": "opencode", "id": "iceman-free"})
        self.assertTrue(any("eforu yok" in g["metin"] and "varsayılan" in g["metin"] for g in self.tg.giden),
                        self.tg.giden)

    def test_asistan_modeli_baska_modele_duserse_nedeni_ve_model_soylenir(self):
        self.katalog_kur()
        self.a["asistan_model"] = {"providerID": "agy", "id": "gemini-4-neon-low"}
        self.bilesik.etkin = ["opencode", "claude-code"]
        self.durum.v["asistan_sid"] = None
        self.msj("merhaba")
        self.assertTrue(str(self.durum.v.get("asistan_sid") or "").startswith("cc_"), self.durum.v.get("asistan_sid"))
        self.assertTrue(any("Yapılandırılan asistan modeli agy/gemini-4-neon-low kullanılamadığı" in g["metin"]
                            and "claude-code/sonnet" in g["metin"] for g in self.tg.giden), self.tg.giden)


class IsHatasiTest(AsistanOrtam):
    def _hatali_tur(self):
        self.msj("iş aç", mid=1)
        asid = self.durum.v["asistan_sid"]
        self.cli("gonder", "ses_eski", "--metin", "dene")
        kayit = json.loads(C.kuyruk_yolu().read_text(encoding="utf-8").splitlines()[-1])
        mid = kayit["mesaj_id"]
        hata = {"type": "provider.go-active", "message": "OpenCode Go is active", "status": 429,
                "response": {"body": json.dumps({"error": {
                    "type": "FreeLimitGoActiveError",
                    "message": "Free usage limit reached. GIZLI_TOKEN=abc123456789"}})}}
        self.oc.msj["ses_eski"] = [
            {"id": "idle_fail", "type": "idle", "outcome": "failed", "error": hata},
            {"id": "a_fail", "type": "assistant", "content": [], "error": hata},
            {"id": mid, "type": "user", "text": "dene", "time": {"created": time.time() * 1000}},
        ]
        return asid

    def test_is_sonucuna_hata_nedeni_eklenir_ve_sir_maskelenir(self):
        asid = self._hatali_tur()
        self.bot._isleri_yokla()
        self.bekle()
        gonderiler = [m for h, m in self.oc.gonderilen if h == asid and "[İŞ SONUCU" in m]
        self.assertTrue(gonderiler, self.oc.gonderilen)
        son = gonderiler[-1]
        self.assertIn("Tur sonucu: failed", son)
        self.assertIn("metin yanıtı yok", son)
        self.assertIn("Free usage limit reached", son)
        self.assertNotIn("abc123456789", son)

    def test_asistan_oc_durum_hata_nedenini_yazar(self):
        self._hatali_tur()
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = C.ana(["durum", "ses_eski"], oc=self.oc)
        self.assertEqual(rc, 0, err.getvalue())
        metin = out.getvalue()
        self.assertIn("son hata:", metin)
        self.assertIn("Free usage limit reached", metin)
        self.assertNotIn("abc123456789", metin)


if __name__ == "__main__":
    import unittest
    unittest.main()
