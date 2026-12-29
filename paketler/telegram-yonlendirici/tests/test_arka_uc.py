"""Arka uçtan bağımsızlık (2026-12-08): Claude Code ve agy oturumları OpenCode arayüzüyle; birleşik yönlendirme;
CLI izin köprüleri; asistan-oc bellek geçidi; bot entegrasyonu (asistan ve iş oturumu CLI'de)."""

import contextlib
import io
import argparse
import subprocess
import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from test_yonlendirici import SahteOC, SahteTG, ayar

from yonlendirici import asistan_cli as C
from yonlendirici import ayar as A
from yonlendirici import cli_oturum as CO
from yonlendirici import izin_mcp as IM
from yonlendirici.arka_uc import Bilesik, asistan_modeli
from yonlendirici.bot import Bot
from yonlendirici.opencode import OpenCodeHata


class SahteCLI:
    """`_surec` yerine: komutları kaydeder, sıradaki yanıtı döndürür (rc, stdout, stderr)."""

    def __init__(self, yanitlar):
        self.yanitlar = list(yanitlar)
        self.komutlar = []
        self.cwd = []

    def __call__(self, cmd, cwd, ortam, zaman_asimi, depo, sid):
        self.kafes = cmd[:cmd.index("--")] if cmd[0].endswith("bwrap") else []
        self.komutlar.append(cmd[len(self.kafes) + 1:] if self.kafes else cmd)
        self.cwd.append(cwd)
        y = self.yanitlar.pop(0)
        return y(cmd) if callable(y) else y


def claude_json(sonuc, sid="c-1", **ek):
    return 0, json.dumps({"type": "result", "subtype": "success", "result": sonuc, "session_id": sid,
                          "is_error": False, **ek}), ""


def agy_json(yanit, conv="g-1", **ek):
    return 0, "uyarı satırı\n" + json.dumps({"conversation_id": conv, "status": "SUCCESS", "response": yanit, **ek}), ""


class Ortam(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        kok = Path(self.tmp.name)
        self._eski = (A.AYAR_DIZINI, A.DURUM_DIZINI)
        A.AYAR_DIZINI, A.DURUM_DIZINI = kok / "ayar", kok / "durum"
        A.AYAR_DIZINI.mkdir()
        A.DURUM_DIZINI.mkdir()
        self.proje = kok / "proje"
        self.proje.mkdir()
        self.depo = CO.Depo(kok / "cli")
        self.yonerge = kok / "asistan.md"
        self.yonerge.write_text("---\npermissions: []\n---\nSen asistansın. `./bellek recall` kullan: ./bellek recall x",
                                encoding="utf-8")
        self.ayar = {"dizinler": [str(self.proje)], "asistan_yonerge": str(self.yonerge)}
        self.baslatilan = []
        self.cli = CO.CliArkaUc(self.ayar, self.depo, baslat=self.baslatilan.append)
        self._which = mock.patch.object(CO.shutil, "which", side_effect=lambda ad, **k: f"/usr/bin/{ad}")
        self._which.start()

    def tearDown(self):
        self._which.stop()
        A.AYAR_DIZINI, A.DURUM_DIZINI = self._eski
        self.tmp.cleanup()

    def isci(self, sid, sahte):
        return CO.isci(sid, self.depo, self.ayar, calistir=sahte)


class DepoVeMesajTest(Ortam):
    def test_claude_turu_opencode_bicimini_uretir_ve_oturumu_surdurur(self):
        s = self.cli.oturum_ac(str(self.proje), {"providerID": "claude-code", "id": "sonnet", "variant": "high"}, "build")
        self.assertTrue(s["id"].startswith("cc_"))
        self.assertEqual(s["location"]["directory"], str(self.proje.resolve()))
        g = self.cli.gonder(s["id"], "selam")
        self.assertEqual(self.baslatilan, [s["id"]])
        self.assertIn(s["id"], self.cli.calisanlar())  # kuyrukta: çalışıyor sayılır
        sahte = SahteCLI([claude_json("merhaba"), claude_json("ikinci")])
        self.isci(s["id"], sahte)
        msj = self.cli.mesajlar(s["id"], 10)
        self.assertEqual([m["type"] for m in msj], ["idle", "assistant", "user"])
        self.assertEqual(msj[2]["id"], g["id"])
        self.assertEqual(msj[1]["content"][0]["text"], "merhaba")
        self.assertEqual(msj[0]["outcome"], "succeeded")
        cmd = sahte.komutlar[0]
        self.assertEqual(cmd[:3], ["/usr/bin/claude", "-p", "selam"])
        self.assertIn("--permission-prompt-tool", cmd)
        self.assertEqual(cmd[cmd.index("--effort") + 1], "high")
        self.assertNotIn("--resume", cmd)
        self.assertNotIn(s["id"], self.cli.calisanlar())
        self.cli.gonder(s["id"], "devam")
        self.isci(s["id"], sahte)
        self.assertEqual(sahte.komutlar[1][sahte.komutlar[1].index("--resume") + 1], "c-1")
        self.assertEqual(sahte.cwd[1], str(self.proje.resolve()))

    def test_tur_surerken_gelen_mesaj_onceki_idle_dan_once_gorunmez(self):
        s = self.cli.oturum_ac(str(self.proje), {"providerID": "claude-code", "id": "sonnet"}, None)
        self.cli.gonder(s["id"], "bir")

        def tur_sirasinda_yaz(cmd):
            self.cli.gonder(s["id"], "iki")  # tur sürerken ikinci mesaj
            return claude_json("birin yanıtı")

        sahte = SahteCLI([tur_sirasinda_yaz, claude_json("ikinin yanıtı")])
        self.isci(s["id"], sahte)
        tur = [(m["type"], m.get("text") or (m.get("content") or [{}])[0].get("text") or m.get("outcome"))
               for m in reversed(self.cli.mesajlar(s["id"], 20))]
        self.assertEqual(tur, [("user", "bir"), ("assistant", "birin yanıtı"), ("idle", "succeeded"),
                               ("user", "iki"), ("assistant", "ikinin yanıtı"), ("idle", "succeeded")])

    def test_sayfalama_ve_olmayan_oturum(self):
        s = self.cli.oturum_ac(str(self.proje), {"providerID": "claude-code", "id": "haiku"}, None)
        for i in range(5):
            self.depo.mesaj_ekle(s["id"], {"type": "user", "text": str(i)})
        sayfa, imlec = self.cli.mesaj_sayfasi(s["id"], 2)
        self.assertEqual([m["text"] for m in sayfa], ["4", "3"])
        sayfa, imlec = self.cli.mesaj_sayfasi(s["id"], 2, imlec)
        self.assertEqual([m["text"] for m in sayfa], ["2", "1"])
        sayfa, imlec = self.cli.mesaj_sayfasi(s["id"], 2, imlec)
        self.assertEqual(([m["text"] for m in sayfa], imlec), (["0"], None))
        with self.assertRaises(OpenCodeHata) as e:
            self.cli.oturum("cc_00000000aaaa")
        self.assertEqual(e.exception.etiket, "SessionNotFoundError")
        with self.assertRaises(OpenCodeHata):
            self.cli.oturum("cc_../../etc")  # yol kaçışı

    def test_kuyrukta_bekleyen_tur_durdurulur(self):
        s = self.cli.oturum_ac(str(self.proje), {"providerID": "agy", "id": "gemini-4-neon-low"}, None)
        self.cli.gonder(s["id"], "uzun iş")
        self.assertTrue(self.cli.durdur(s["id"]))
        self.assertEqual(self.cli.mesajlar(s["id"], 1, tur="idle")[0]["outcome"], "interrupted")
        self.assertFalse(self.cli.durdur(s["id"]))

    def test_claude_hatasi_failed_olarak_biter(self):
        s = self.cli.oturum_ac(str(self.proje), {"providerID": "claude-code", "id": "sonnet"}, None)
        self.cli.gonder(s["id"], "x")
        self.isci(s["id"], SahteCLI([(1, "", "ANTHROPIC_API_KEY=sk-ant-abc123def456 hata")]))
        son = self.cli.mesajlar(s["id"], 2)
        self.assertEqual(son[0]["outcome"], "failed")
        self.assertNotIn("abc123def456", son[1]["content"][0]["text"])  # sır maskelenir

    def test_model_degistir_ayni_cli_icinde(self):
        s = self.cli.oturum_ac(str(self.proje), {"providerID": "claude-code", "id": "sonnet"}, None)
        self.cli.model_degistir(s["id"], {"providerID": "claude-code", "id": "opus", "variant": "max"})
        self.assertEqual(self.cli.oturum(s["id"])["model"], {"providerID": "claude-code", "id": "opus", "variant": "max"})
        with self.assertRaises(OpenCodeHata):
            self.cli.model_degistir(s["id"], {"providerID": "agy", "id": "gemini-4-neon-low"})


class AsistanKomutTest(Ortam):
    def test_claude_asistani_yalniz_asistan_oc_calistirir(self):
        s = self.cli.oturum_ac(str(self.proje), {"providerID": "claude-code", "id": "sonnet"}, "asistan")
        cmd = CO.ClaudeSurucu(s["id"], self.depo, self.ayar).komut("selam", self.depo.meta(s["id"]))
        self.assertEqual(cmd[cmd.index("--tools") + 1], "Bash")
        self.assertEqual(cmd[cmd.index("--allowedTools") + 1], "Bash(asistan-oc *)")
        self.assertEqual(cmd[cmd.index("--permission-prompts") + 1], "none")
        self.assertNotIn("--permission-prompt-tool", cmd)
        yonerge = cmd[cmd.index("--append-system-prompt") + 1]
        self.assertIn("asistan-oc bellek recall", yonerge)
        self.assertNotIn("./bellek", yonerge)
        self.assertNotIn("permissions:", yonerge)  # ön bilgi (frontmatter) atılır

    def test_agy_asistani_sandbox_suz_accept_edits_ve_yazma_yasagi(self):
        s = self.cli.oturum_ac(str(self.proje), {"providerID": "agy", "id": "gemini-4-neon-low"}, "asistan")
        cmd = CO.AgySurucu(s["id"], self.depo, self.ayar).komut("selam", self.depo.meta(s["id"]))
        self.assertNotIn("--sandbox", cmd)
        self.assertEqual(cmd[cmd.index("--mode") + 1], "accept-edits")
        ay = json.loads(cmd[cmd.index("--settings") + 1])
        self.assertEqual(ay["permissions"]["allow"], ["command(asistan-oc)"])
        self.assertIn("write_file(*)", ay["permissions"]["deny"])
        self.assertIn("command(rm)", ay["permissions"]["deny"])

    def test_agy_asistani_yonergeyi_ilk_turda_alir_ve_ayri_dizinde_calisir(self):
        s = self.cli.oturum_ac(str(self.proje), {"providerID": "agy", "id": "gemini-4-neon-low"}, "asistan")
        self.cli.gonder(s["id"], "selam")
        sahte = SahteCLI([agy_json("merhaba"), agy_json("tamam")])
        with mock.patch.object(Path, "home", return_value=Path(self.tmp.name) / "ev"):
            self.isci(s["id"], sahte)
            self.cli.gonder(s["id"], "ikinci")
            self.isci(s["id"], sahte)
        self.assertIn("ASİSTAN YÖNERGESİ", sahte.komutlar[0][2])
        self.assertTrue(sahte.komutlar[0][2].endswith("selam"))
        self.assertEqual(sahte.komutlar[1][2], "ikinci")
        self.assertEqual(sahte.komutlar[1][sahte.komutlar[1].index("--conversation") + 1], "g-1")
        self.assertEqual(sahte.cwd[0], str(A.DURUM_DIZINI / "asistan-agy"))

    def test_agy_asistani_reddedilince_notla_surer_ve_yanit_verir(self):
        """agy reddedilen ilk eylemde turu boş yanıtla keser: asistan kullanıcının öteki sorularını yanıtlayabilsin
        diye konuşma "bu izinli değil, kalanını bitir" notuyla sürdürülür (en çok 3 kez)."""
        s = self.cli.oturum_ac(str(self.proje), {"providerID": "agy", "id": "gemini-4-neon-low"}, "asistan")
        ret = agy_json("", denied_actions=[{"action": "command", "display_name": "Bash"}])
        sahte = SahteCLI([ret, agy_json("ls izinli değil; modeller: …")])
        with mock.patch.object(Path, "home", return_value=Path(self.tmp.name) / "ev"):
            yanit, sonuc = CO.AgySurucu(s["id"], self.depo, self.ayar, sahte).tur("ls / dene, modellere bak")
        self.assertEqual(sonuc, "succeeded")
        self.assertIn("modeller", yanit)
        self.assertEqual(len(sahte.komutlar), 2)
        ikinci = sahte.komutlar[1]
        self.assertIn("izinli değil", ikinci[2])
        self.assertEqual(ikinci[ikinci.index("--conversation") + 1], "g-1")
        izin = json.loads(ikinci[ikinci.index("--settings") + 1])["permissions"]
        self.assertEqual(izin["allow"], ["command(asistan-oc)"])  # not izin genişletmez
        # hep reddedilirse 3 denemeden sonra durur
        sahte = SahteCLI([ret, ret, ret, ret])
        with mock.patch.object(Path, "home", return_value=Path(self.tmp.name) / "ev"):
            yanit, _ = CO.AgySurucu(s["id"], self.depo, self.ayar, sahte).tur("ls")
        self.assertEqual(len(sahte.komutlar), 4)
        self.assertIn("reddedildi", yanit)

    def test_yonerge_yoksa_asistan_kisitsiz_calismaz(self):
        self.ayar["asistan_yonerge"] = str(Path(self.tmp.name) / "yok.md")
        with mock.patch.dict("os.environ", {"HOME": str(Path(self.tmp.name) / "ev")}), \
                mock.patch.object(CO, "__file__", str(Path(self.tmp.name) / "x" / "y.py")):
            with self.assertRaises(OpenCodeHata):
                CO.asistan_yonergesi(self.ayar, "agy")


class AgyKafesTest(Ortam):
    def tur(self, ajan, sahte=None):
        s = self.cli.oturum_ac(str(self.proje), {"providerID": "agy", "id": "gemini-4-neon-low"}, ajan)
        sahte = sahte or SahteCLI([agy_json("tamam")])
        with mock.patch.object(Path, "home", return_value=Path(self.tmp.name) / "ev"):
            return CO.AgySurucu(s["id"], self.depo, self.ayar, sahte).tur("x"), sahte.__dict__.get("kafes")

    def test_is_yalniz_projeyi_gorur(self):
        _, k = self.tur("build")
        self.assertIn("--unshare-pid", k)
        self.assertIn(str(self.proje.resolve()), k)
        self.assertNotIn(str(A.DURUM_DIZINI), k)

    def test_asistan_bot_durumunu_gorur_tokeni_gormez(self):
        A.DURUM_DIZINI.mkdir(parents=True, exist_ok=True)
        A.AYAR_DIZINI.mkdir(parents=True, exist_ok=True)
        (A.AYAR_DIZINI / "token").write_text("x", encoding="utf-8")
        _, k = self.tur("asistan")
        self.assertIn(str(A.DURUM_DIZINI.resolve()), k)
        self.assertIn(str(A.AYAR_DIZINI / "ayar.json"), k)
        self.assertNotIn(str(A.AYAR_DIZINI), k)
        self.assertFalse([x for x in k if x.endswith("token")])

    def test_bwrap_yoksa_baslamaz_ve_girissizlik_anlatilir(self):
        (y, sonuc), _ = self.tur("build", SahteCLI([(1, "", "Error: not signed in; run 'agy login'")]))
        self.assertIn("SSH_TTY=1 agy login", y)
        self.assertEqual(sonuc, "failed")
        with mock.patch.object(CO.agy_kafes.shutil, "which", side_effect=lambda ad, **k: None if ad == "bwrap" else f"/usr/bin/{ad}"):
            with self.assertRaisesRegex(OpenCodeHata, "bubblewrap"):
                self.tur("build", SahteCLI([]))

    def test_yarim_kalan_isci_kapatilirken_kafes_temizlenir(self):
        s = self.cli.oturum_ac(str(self.proje), {"providerID": "agy", "id": "gemini-4-neon-low"}, "build")
        self.depo.mesaj_ekle(s["id"], {"type": "user", "text": "x"})
        with mock.patch.object(CO.agy_kafes, "yarim_temizle", return_value=["AYIKLANDI-1"]) as m:
            self.cli._yarim_turu_kapat(s["id"])
        m.assert_called_once()
        msj = self.depo.tum_mesajlar(s["id"])
        self.assertEqual(msj[-1]["type"], "idle")
        self.assertIn("AYIKLANDI-1", msj[-2]["content"][0]["text"])


class AgyIzinTest(Ortam):
    def test_reddedilen_eylem_sorulur_onaylaninca_izinle_surer(self):
        s = self.cli.oturum_ac(str(self.proje), {"providerID": "agy", "id": "gemini-4-neon-medium"}, "build")
        self.cli.gonder(s["id"], "testleri çalıştır")
        ret = agy_json("", denied_actions=[{"action": "command", "display_name": "Bash"}])
        sahte = SahteCLI([agy_json("bakıyorum", denied_actions=[{"action": "command", "display_name": "Bash"}]),
                          agy_json("testler geçti")])
        sahte.yanitlar[0] = ret if False else sahte.yanitlar[0]
        uyandi = []

        def uyu(_):
            uyandi.append(1)
            for iz in self.cli.izinler(s["id"]):
                self.assertEqual(iz["action"], "agy Bash")
                self.assertEqual(iz["patterns"], ["command(*)"])
                self.cli.izin_yanitla(s["id"], iz["id"], "once")

        with mock.patch.object(Path, "home", return_value=Path(self.tmp.name) / "ev"):
            surucu = CO.AgySurucu(s["id"], self.depo, self.ayar, sahte, uyu=uyu)
            yanit, sonuc = surucu.tur("testleri çalıştır")
        self.assertEqual((yanit, sonuc), ("bakıyorum\n\ntestler geçti", "succeeded"))
        self.assertTrue(uyandi)
        ilk, ikinci = sahte.komutlar
        self.assertIn("--sandbox", ilk)
        self.assertNotIn("allow", json.loads(ilk[ilk.index("--settings") + 1])["permissions"])
        izin = json.loads(ikinci[ikinci.index("--settings") + 1])["permissions"]
        self.assertEqual(izin["allow"], ["command(*)"])
        self.assertIn("command(git push)", izin["deny"])  # yıkıcı ret izinden önce gelir
        self.assertEqual(ikinci[ikinci.index("--conversation") + 1], "g-1")
        self.assertEqual(self.cli.izinler(s["id"]), [])  # yanıtlanan izin bir daha görünmez

    def test_reddedilirse_is_durur_ve_her_zaman_kalici_olur(self):
        s = self.cli.oturum_ac(str(self.proje), {"providerID": "agy", "id": "gemini-4-neon-medium"}, "build")
        kararlar = ["reject"]

        def uyu(_):
            for iz in self.cli.izinler(s["id"]):
                self.cli.izin_yanitla(s["id"], iz["id"], kararlar.pop(0))

        reddet = agy_json("", denied_actions=[{"action": "read_url", "display_name": "Web"}])
        with mock.patch.object(Path, "home", return_value=Path(self.tmp.name) / "ev"):
            y, sonuc = CO.AgySurucu(s["id"], self.depo, self.ayar, SahteCLI([reddet]), uyu=uyu).tur("ara")
            self.assertIn("reddedildi", y)
            self.assertEqual(sonuc, "succeeded")
            kararlar.append("always")
            sahte = SahteCLI([reddet, agy_json("buldum"), agy_json("yine")])
            CO.AgySurucu(s["id"], self.depo, self.ayar, sahte, uyu=uyu).tur("ara")
            CO.AgySurucu(s["id"], self.depo, self.ayar, sahte, uyu=uyu).tur("tekrar ara")
        son = sahte.komutlar[-1]
        self.assertEqual(json.loads(son[son.index("--settings") + 1])["permissions"]["allow"], ["read_url(*)"])

    def test_kota_bekleme_kipinde_agy_cagrilmaz(self):
        ev = Path(self.tmp.name) / "ev"
        (ev / ".local/state/agy-alt").mkdir(parents=True)
        (ev / ".local/state/agy-alt/bekleme_ts").write_text(str(int(time.time()) + 3600))
        s = self.cli.oturum_ac(str(self.proje), {"providerID": "agy", "id": "gemini-4-neon-low"}, None)
        self.cli.gonder(s["id"], "x")
        sahte = SahteCLI([])
        with mock.patch.object(Path, "home", return_value=ev):
            self.isci(s["id"], sahte)
        self.assertEqual(sahte.komutlar, [])
        son = self.cli.mesajlar(s["id"], 2)
        self.assertEqual(son[0]["outcome"], "failed")
        self.assertIn("kotası dolu", son[1]["content"][0]["text"])

    def test_vault_kancasiz_agy_reddedilir(self):
        vault = Path(self.tmp.name) / "vault"
        vault.mkdir()
        self.ayar["bellek_vault"] = str(vault)
        s = self.cli.oturum_ac(str(vault), {"providerID": "agy", "id": "gemini-4-neon-low"}, None)
        self.cli.gonder(s["id"], "x")
        sahte = SahteCLI([])
        with mock.patch.object(Path, "home", return_value=Path(self.tmp.name) / "ev"):
            self.isci(s["id"], sahte)
        self.assertEqual(sahte.komutlar, [])
        self.assertIn("kancaları", self.cli.mesajlar(s["id"], 2)[1]["content"][0]["text"])


class ClaudeIzinMcpTest(Ortam):
    def test_mcp_izni_sorulur_yanitlanir_ve_her_zaman_kalici(self):
        s = self.cli.oturum_ac(str(self.proje), {"providerID": "claude-code", "id": "sonnet"}, None)
        d = self.depo.dizin(s["id"])
        kararlar = ["always"]

        def uyu(_):
            for iz in self.cli.izinler(s["id"]):
                self.assertEqual(iz["action"], "Claude Code Bash")
                self.assertEqual(iz["patterns"], ["pytest -q"])
                self.cli.izin_yanitla(s["id"], iz["id"], kararlar.pop(0))

        k = IM.karar_ver(d, "Bash", {"command": "pytest -q", "description": "testler"}, uyu=uyu)
        self.assertEqual(k, {"behavior": "allow", "updatedInput": {"command": "pytest -q", "description": "testler"}})
        # "her zaman": aynı komut öneki bir daha sorulmaz (bütün araç değil: G5)
        self.assertEqual(IM.karar_ver(d, "Bash", {"command": "pytest tests/a.py"},
                                      uyu=lambda _: self.fail("soruldu"))["behavior"], "allow")
        kararlar.append("reject")

        def uyu2(_):
            for iz in self.cli.izinler(s["id"]):
                self.cli.izin_yanitla(s["id"], iz["id"], kararlar.pop(0))

        self.assertEqual(IM.karar_ver(d, "Write", {"file_path": "/x"}, uyu=uyu2)["behavior"], "deny")

    def test_yanitsiz_izin_zaman_asiminda_reddedilir(self):
        s = self.cli.oturum_ac(str(self.proje), {"providerID": "claude-code", "id": "sonnet"}, None)
        k = IM.karar_ver(self.depo.dizin(s["id"]), "Bash", {"command": "x"}, uyu=lambda _: None, bekleme=0)
        self.assertEqual(k["behavior"], "deny")
        self.assertEqual(self.cli.izinler(s["id"]), [])

    def test_mcp_protokolu(self):
        d = Path(self.tmp.name)
        self.assertEqual(IM.isle({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                                  "params": {"protocolVersion": "2025-06-18"}}, d)["result"]["protocolVersion"], "2025-06-18")
        self.assertIsNone(IM.isle({"jsonrpc": "2.0", "method": "notifications/initialized"}, d))
        self.assertEqual(IM.isle({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}, d)["result"]["tools"][0]["name"], "izin")
        self.assertIn("error", IM.isle({"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "x"}}, d))

    def test_gecersiz_izin_karari_ve_kimligi(self):
        s = self.cli.oturum_ac(str(self.proje), {"providerID": "claude-code", "id": "sonnet"}, None)
        with self.assertRaises(OpenCodeHata):
            self.cli.izin_yanitla(s["id"], "izn_00000000aaaa", "evet")
        with self.assertRaises(OpenCodeHata):
            self.cli.izin_yanitla(s["id"], "../meta", "once")


class IsciBaslatTest(Ortam):
    def test_systemd_run_asistan_oc_ve_xdg_ortamini_tasir_sirlari_tasimaz(self):
        cagri = []

        def run(cmd, **kw):
            cagri.append(cmd)
            return mock.Mock(returncode=0)

        s = self.cli.oturum_ac(str(self.proje), {"providerID": "claude-code", "id": "sonnet"}, None)
        ortam = {"INVOCATION_ID": "x", "PATH": "/b", "HOME": "/h", "ASISTAN_OC_DIZIN": "/depo",
                 "XDG_STATE_HOME": "/s", "LC_ALL": "tr_TR.UTF-8", "YONLENDIRICI_CLI_DIZIN": str(self.depo.kok),
                 "ANTHROPIC_API_KEY": "sk-ant-gizli", "GITHUB_TOKEN": "ghp_gizli"}
        with mock.patch.dict("os.environ", ortam, clear=True), mock.patch.object(CO.subprocess, "run", run):
            CO.isci_baslat(s["id"])
        cmd = cagri[0]
        self.assertEqual(cmd[:2], ["systemd-run", "--user"])
        for beklenen in ("--setenv=ASISTAN_OC_DIZIN=/depo", "--setenv=XDG_STATE_HOME=/s", "--setenv=LC_ALL=tr_TR.UTF-8",
                         "--setenv=PATH=/b"):
            self.assertIn(beklenen, cmd)
        self.assertFalse([c for c in cmd if "gizli" in c])  # sırlar birim özelliklerine yazılmaz


class BilesikTest(Ortam):
    def test_yonlendirme_ve_model_birlesimi(self):
        oc = SahteOC([])
        b = Bilesik(dict(self.ayar, arka_uclar=["opencode", "claude-code", "agy"]), oc=oc, cli=self.cli)
        s = b.oturum_ac(str(self.proje), {"providerID": "claude-code", "id": "opus"}, None)
        self.assertTrue(s["id"].startswith("cc_"))
        self.assertEqual(oc.acilan, [])
        o = b.oturum_ac(str(self.proje), {"providerID": "opencode-go", "id": "x"}, None)
        self.assertEqual(len(oc.acilan), 1)
        self.assertEqual(b.oturum(s["id"])["model"]["id"], "opus")
        self.assertEqual(b.oturum(o["id"])["id"], o["id"])
        saglayicilar = {m["providerID"] for m in b.modeller(str(self.proje))}
        self.assertTrue({"claude-code", "agy"} <= saglayicilar)
        with self.assertRaises(OpenCodeHata):
            b.model_degistir(o["id"], {"providerID": "agy", "id": "gemini-4-neon-low"})

    def test_opencode_kapaliyken_yalniz_cli(self):
        b = Bilesik(dict(self.ayar, arka_uclar=["claude-code"]), cli=self.cli)
        self.assertIsNone(b.oc)
        self.assertEqual({m["providerID"] for m in b.modeller(str(self.proje))}, {"claude-code"})
        with self.assertRaises(OpenCodeHata) as e:
            b.oturum("ses_abc")
        self.assertEqual(e.exception.etiket, "SessionNotFoundError")
        with self.assertRaises(OpenCodeHata):
            b.oturum_ac(str(self.proje), {"providerID": "agy", "id": "gemini-4-neon-low"}, None)  # agy kapalı
        self.assertEqual(b.servis_aktif(), [])  # OpenCode yokken uyarı yok

    def test_agy_asistani_acik_onay_ister(self):
        """Google SSS'si agy'yi üçüncü taraf yazılıma sarmayı kişisel planlarda desteklemiyor (hesap askıya alınabilir):
        her Telegram mesajı agy'ye gideceği için agy asistanı yalnız ayarda açık onayla açılır. agy iş oturumu
        (kullanıcının tek tek istediği iş) onaysız açılır."""
        b = Bilesik(dict(self.ayar, arka_uclar=["agy"]), cli=self.cli)
        with self.assertRaises(OpenCodeHata) as e:
            b.oturum_ac(str(self.proje), {"providerID": "agy", "id": "gemini-4-neon-low"}, "asistan")
        self.assertIn("agy_asistan_onay", str(e.exception))
        self.assertTrue(b.oturum_ac(str(self.proje), {"providerID": "agy", "id": "gemini-4-neon-low"}, "build")["id"])
        b = Bilesik(dict(self.ayar, arka_uclar=["agy"], agy_asistan_onay=True), cli=self.cli)
        self.assertEqual(b.oturum_ac(str(self.proje), {"providerID": "agy", "id": "gemini-4-neon-low"}, "asistan")["agent"],
                         "asistan")

    def test_asistan_modeli_kurulu_cliye_duser(self):
        oc_model = {"providerID": "opencode-go", "id": "deepseek-v4.1-flash"}
        self.assertEqual(asistan_modeli({"asistan_model": oc_model}, ["opencode", "claude-code"]), oc_model)
        self.assertEqual(asistan_modeli({"asistan_model": oc_model}, ["claude-code", "agy"])["providerID"], "claude-code")
        self.assertEqual(asistan_modeli({"asistan_model": oc_model}, ["agy"]),
                         {"providerID": "agy", "id": "gemini-4-neon-low"})
        agy = {"providerID": "agy", "id": "gemini-4-neon-high"}
        self.assertEqual(asistan_modeli({"asistan_model": agy}, ["opencode", "agy"]), agy)


class BellekGecidiTest(Ortam):
    def calistir(self, *argv):
        vault = Path(self.tmp.name) / "vault"
        vault.mkdir(exist_ok=True)
        exe = vault / "bellek"
        exe.write_text("#!/bin/sh\necho \"bellek $*\"\n")
        exe.chmod(0o755)
        (A.AYAR_DIZINI / "ayar.json").write_text(json.dumps({"dizinler": [str(self.proje)], "bellek_vault": str(vault)}))
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = C.ana(["bellek", *argv], oc=object())
        return rc, out.getvalue(), err.getvalue()

    def test_izinli_alt_komutlar_calisir(self):
        self.assertEqual(self.calistir("recall", "telegram ayar")[:2], (0, "bellek recall telegram ayar\n"))
        self.assertEqual(self.calistir("task", "list")[0], 0)
        self.assertEqual(self.calistir("proposals", "show", "p1")[0], 0)
        self.assertEqual(self.calistir("konu")[0], 0)

    def test_yasak_alt_komutlar_reddedilir(self):
        for argv in (("proposals", "approve", "p1"), ("forget", "x"), ("install",), ("task", "rm", "x"),
                     ("projects", "dir"), ("konu", "ekle", "x"), ()):
            rc, out, err = self.calistir(*argv)
            self.assertEqual(rc, 1, argv)
            self.assertEqual(out, "", argv)


class IncelemeDuzeltmeTest(Ortam):
    """Bağımsız inceleme (2026-12-08) bulguları: G1-G5, D1, D2, B1, B2."""

    def test_g1_claude_asistani_kullanici_ayarlarini_devralmaz(self):
        s = self.cli.oturum_ac(str(self.proje), {"providerID": "claude-code", "id": "sonnet"}, "asistan")
        cmd = CO.ClaudeSurucu(s["id"], self.depo, self.ayar).komut("selam", self.depo.meta(s["id"]))
        self.assertIn("--restricted", cmd)  # ~/.claude/settings.json izinleri (git diff *, python3 -m unittest *) yok
        self.assertEqual(cmd[cmd.index("--permission-mode") + 1], "dontAsk")
        self.assertEqual(cmd[cmd.index("--tools") + 1], "Bash")

    def test_b4_claude_asistani_bos_ayri_dizinde_calisir(self):
        """Claude Code çalışma dizinindeki salt okunur komutları (git log, cat) kendiliğinden onaylar (canlı
        sınandı): asistan vault'ta değil, boş ayrı dizinde çalışır."""
        s = self.cli.oturum_ac(str(self.proje), {"providerID": "claude-code", "id": "haiku"}, "asistan")
        self.cli.gonder(s["id"], "selam")
        sahte = SahteCLI([claude_json("merhaba")])
        self.isci(s["id"], sahte)
        self.assertEqual(sahte.cwd[0], str(A.DURUM_DIZINI / "asistan-claude"))
        self.assertEqual(list((A.DURUM_DIZINI / "asistan-claude").iterdir()), [])

    def test_g2_agy_isinde_sandbox_disi_ve_mcp_izni_verilemez(self):
        s = self.cli.oturum_ac(str(self.proje), {"providerID": "agy", "id": "gemini-4-neon-medium"}, "build")
        soruldu = []

        def uyu(_):
            for iz in self.cli.izinler(s["id"]):
                soruldu.append(iz)
                self.cli.izin_yanitla(s["id"], iz["id"], "always")

        for eylem in ("unsandboxed", "mcp", "execute_url", "bilinmeyen_yeni"):
            ret = agy_json("", denied_actions=[{"action": eylem, "display_name": eylem}])
            sahte = SahteCLI([ret])
            with mock.patch.object(Path, "home", return_value=Path(self.tmp.name) / "ev"):
                yanit, sonuc = CO.AgySurucu(s["id"], self.depo, self.ayar, sahte, uyu=uyu).tur("x")
            self.assertEqual(len(sahte.komutlar), 1, eylem)  # izin sorulmadan, genişletmeden durur
            self.assertIn("verilemez", yanit)
        self.assertEqual(soruldu, [])
        self.assertEqual((self.depo.meta(s["id"]).get("_cli") or {}).get("izinli"), [])

    def test_g2_izin_verilebilir_ve_verilemez_karisiksa_verilemez_kazanir(self):
        s = self.cli.oturum_ac(str(self.proje), {"providerID": "agy", "id": "gemini-4-neon-medium"}, "build")
        ret = agy_json("", denied_actions=[{"action": "command", "display_name": "Bash"},
                                           {"action": "unsandboxed", "display_name": "Unsandboxed"}])
        sahte = SahteCLI([ret])
        with mock.patch.object(Path, "home", return_value=Path(self.tmp.name) / "ev"):
            yanit, _ = CO.AgySurucu(s["id"], self.depo, self.ayar, sahte, uyu=lambda _: self.fail("soruldu")).tur("x")
        self.assertIn("verilemez", yanit)

    def test_g3_agy_asistani_okuma_web_ve_mcp_kapali(self):
        s = self.cli.oturum_ac(str(self.proje), {"providerID": "agy", "id": "gemini-4-neon-low"}, "asistan")
        cmd = CO.AgySurucu(s["id"], self.depo, self.ayar).komut("selam", self.depo.meta(s["id"]))
        ret = json.loads(cmd[cmd.index("--settings") + 1])["permissions"]["deny"]
        for e in ("write_file(*)", "read_file(*)", "read_url(*)", "execute_url(*)", "mcp(*)", "unsandboxed(*)"):
            self.assertIn(e, ret)

    def test_g5_her_zaman_komut_onekine_baglidir_zincir_yeniden_sorulur(self):
        s = self.cli.oturum_ac(str(self.proje), {"providerID": "claude-code", "id": "sonnet"}, None)
        d = self.depo.dizin(s["id"])
        sorular = []

        def uyu(_):
            for iz in self.cli.izinler(s["id"]):
                sorular.append(iz)
                self.cli.izin_yanitla(s["id"], iz["id"], "always")

        self.assertEqual(IM.karar_ver(d, "Bash", {"command": "git status -s"}, uyu=uyu)["behavior"], "allow")
        self.assertIn("git status", sorular[0]["message"])  # Telegram'da kapsam yazar
        hayir = lambda _: self.fail("soruldu")  # noqa: E731
        self.assertEqual(IM.karar_ver(d, "Bash", {"command": "git status"}, uyu=hayir)["behavior"], "allow")
        for cmd in ("git push origin", "git status && rm -rf x", "git status; curl x", "git status $(id)", "rm x"):
            self.assertEqual(IM.karar_ver(d, "Bash", {"command": cmd}, uyu=lambda _: None, bekleme=0)["behavior"],
                             "deny", cmd)
        # dosya araçlarında "her zaman" yalnız o yol
        IM.karar_ver(d, "Write", {"file_path": "/p/a.txt"}, uyu=uyu)
        self.assertEqual(IM.karar_ver(d, "Write", {"file_path": "/p/a.txt"}, uyu=hayir)["behavior"], "allow")
        self.assertEqual(IM.karar_ver(d, "Write", {"file_path": "/p/b.txt"}, uyu=lambda _: None, bekleme=0)["behavior"],
                         "deny")

    def test_d1_cokmus_isci_turu_kapatilir_ve_izinler_dusurulur(self):
        s = self.cli.oturum_ac(str(self.proje), {"providerID": "claude-code", "id": "sonnet"}, None)
        self.cli.gonder(s["id"], "x")
        self.depo.mesaj_ekle(s["id"], self.depo.kuyruktan_al(s["id"])[0])  # işçi aldı, sonra öldü
        CO._json_yaz(self.depo.dizin(s["id"]) / "izin" / "izn_00000000aaaa.json", {"id": "izn_00000000aaaa"})
        self.cli.uyandir()
        self.assertEqual(self.cli.mesajlar(s["id"], 1, tur="idle")[0]["outcome"], "failed")
        self.assertEqual(self.cli.izinler(s["id"]), [])
        self.assertEqual(self.baslatilan, [s["id"]])  # gonder'in başlatması; kurtarma yeni işçi açmaz
        self.cli.uyandir()
        self.assertEqual(len(self.cli.mesajlar(s["id"], 10, tur="idle")), 1)  # bir kez

    def test_d2_yoklama_kilidi_isciyi_kacirmaz(self):
        s = self.cli.oturum_ac(str(self.proje), {"providerID": "claude-code", "id": "sonnet"}, None)
        self.cli.gonder(s["id"], "x")
        kilit = CO._DosyaKilidi(self.depo.dizin(s["id"]) / "isci.kilit", bloklama=False)
        kilit.__enter__()
        threading.Timer(0.1, kilit.__exit__).start()  # yoklama kısa süre tutar
        sahte = SahteCLI([claude_json("tamam")])
        self.isci(s["id"], sahte)
        self.assertEqual(len(sahte.komutlar), 1)

    def test_b1_uzun_tur_calisan_gorunur(self):
        s = self.cli.oturum_ac(str(self.proje), {"providerID": "claude-code", "id": "sonnet"}, None)
        self.depo.meta_guncelle(s["id"], time={"busy": CO._ms() - 3600_000})
        with CO._DosyaKilidi(self.depo.dizin(s["id"]) / "isci.kilit", bloklama=False):
            o = self.cli.oturum(s["id"])
        self.assertGreater(o["time"]["busy"], CO._ms() - 60_000)

    def test_b2_opencode_erisilemezken_cli_oturumu_sorgulanir(self):
        class Kopuk(SahteOC):
            def calisanlar(self):
                raise OpenCodeHata("bağlantı reddedildi")

        b = Bilesik(dict(self.ayar, arka_uclar=["opencode", "claude-code"]), oc=Kopuk([]), cli=self.cli)
        s = b.oturum_ac(str(self.proje), {"providerID": "claude-code", "id": "sonnet"}, None)
        self.assertFalse(b.calisiyor(s["id"]))
        b.gonder(s["id"], "x")
        self.assertTrue(b.calisiyor(s["id"]))
        with self.assertRaises(OpenCodeHata):
            b.calisiyor("ses_abc")


class ServisBirimiTest(Ortam):
    def test_cli_ikililerinin_klasoru_servis_path_ine_girer(self):
        """Yalnız Claude Code (npm ile ~/.npm-global/bin) ya da agy kuran kullanıcıda servis CLI'yi bulabilmeli."""
        from yonlendirici import bot as B
        yollar = {"opencode": None, "claude": "/srv/npm/bin/claude", "agy": "/opt/agy/bin/agy"}
        birim_dizini = Path(self.tmp.name) / "config" / "systemd" / "user"
        with mock.patch("shutil.which", side_effect=lambda ad: yollar.get(ad)), \
                mock.patch.dict("os.environ", {"XDG_CONFIG_HOME": str(Path(self.tmp.name) / "config")}), \
                mock.patch.object(B, "etkin_arka_uclar", return_value=["claude-code", "agy"]):
            hedef = B.servis_yaz()
        metin = Path(hedef).read_text()
        path = next(s for s in metin.splitlines() if s.startswith('Environment="PATH='))
        self.assertIn("/srv/npm/bin", path)
        self.assertIn("/opt/agy/bin", path)
        self.assertTrue(str(birim_dizini) in str(hedef))


class BellekSecenekGecidiTest(BellekGecidiTest):
    def test_g4_dosya_okutan_ve_vault_degistiren_secenekler_reddedilir(self):
        for argv in (("write", "--text", "x", "--body-file", "/etc/hostname"), ("write", "--body-file=/etc/x"),
                     ("write", "--body-f", "/etc/x"), ("recall", "x", "--vault", "/"), ("recall", "--vau=/", "x"),
                     ("show", "x", "--vault=/")):
            rc, out, _ = self.calistir(*argv)
            self.assertEqual((rc, out), (1, ""), argv)
        rc, out, _ = self.calistir("write", "--text", "x", "--body", "uzun", "--authored-by", "user")
        self.assertEqual(rc, 0)


class BotCliEntegrasyonTest(unittest.TestCase):
    """Asistan Claude Code'da: bot mesajı CLI oturumuna verir, işçi (burada eşzamanlı sahte) yanıtı yazar, yanıt
    Telegram'a gelir. asistan-oc'un açtığı agy işi kuyrukta bekler, bot uyandırır, sonuç asistana iletilir."""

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
                         asistan_yonerge=str(yonerge), arka_uclar=["claude-code", "agy"], izleme_azami_sn=5)
        (A.AYAR_DIZINI / "ayar.json").write_text(json.dumps(self.ayar), encoding="utf-8")
        self._which = mock.patch.object(CO.shutil, "which", side_effect=lambda ad, **k: f"/usr/bin/{ad}")
        self._which.start()
        self.sahte = SahteCLI([])
        self.cli = CO.CliArkaUc(self.ayar, self.depo, baslat=self.isci)
        self.durum = A.Durum(A.DURUM_DIZINI / "durum.json")
        self.durum.v.update(chat_id=42, user_id=7)
        self.tg = SahteTG()
        self.bot = Bot(self.tg, Bilesik(self.ayar, cli=self.cli), self.ayar, self.durum,
                       uyku=lambda s: time.sleep(0.005), izleme_aralik=0)

    def isci(self, sid):
        threading.Thread(target=CO.isci, args=(sid, self.depo, self.ayar, self.sahte), daemon=True).start()

    def tearDown(self):
        self.bot.dur_istegi.set()
        for t in self.bot.izleyiciler:
            t.join(2)
        self._which.stop()
        A.AYAR_DIZINI, A.DURUM_DIZINI = self._eski
        self.tmp.cleanup()

    def bekle(self):
        for t in list(self.bot.izleyiciler):
            t.join(5)

    def test_asistan_claude_code_da_yanit_telegrama_gelir(self):
        self.sahte.yanitlar.append(claude_json("Merhaba."))
        self.bot.isle({"update_id": 1, "message": {"message_id": 1, "chat": {"id": 42}, "from": {"id": 7},
                                                    "text": "selam"}})
        self.bekle()
        sid = self.durum.v["asistan_sid"]
        self.assertTrue(sid.startswith("cc_"))
        self.assertEqual(self.cli.oturum(sid)["agent"], "asistan")
        self.assertIn("--append-system-prompt", self.sahte.komutlar[0])
        self.assertTrue(any("Merhaba." in g["metin"] for g in self.tg.giden), self.tg.giden)

    def test_asistan_oc_agy_isi_acar_bot_uyandirir_ve_izler(self):
        cli_oc = Bilesik(self.ayar, cli=CO.CliArkaUc(self.ayar, self.depo))  # asistan-oc: işçi başlatmaz
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = C.ana(["ac", "--baslik", "Testler", "--model", "agy/gemini-4-neon-medium", "--metin", "testleri koş"],
                       oc=cli_oc)
        self.assertEqual(rc, 0, out.getvalue())
        sid = out.getvalue().split()[1]
        self.assertTrue(sid.startswith("agy_"))
        self.assertEqual(self.sahte.komutlar, [])  # asistan-oc işçi başlatmadı
        self.sahte.yanitlar += [agy_json("testler geçti"), claude_json("Testler geçti.")]
        with mock.patch.object(Path, "home", return_value=Path(self.tmp.name) / "ev"):
            self.bot._isleri_yokla()  # kuyruğu okur, işçiyi uyandırır
            for _ in range(200):
                if self.cli.mesajlar(sid, 1, tur="idle"):
                    break
                time.sleep(0.01)
            self.bot._isleri_yokla()  # sonucu asistana iletir
            self.bekle()
        self.assertEqual(self.sahte.komutlar[0][2], "testleri koş")
        asistana = self.sahte.komutlar[1][2]
        self.assertIn("[İŞ SONUCU", asistana)
        self.assertIn("testler geçti", asistana)


class AgyCanliListe(Ortam):
    """Sunulan agy modeli `agy models` çıktısında yoksa adıyla bildirilir; liste okunamazsa bir şey elenmez."""

    def yok(self, rc=0, cikti="", hata=None):
        self.ayar["agy_modelleri"] = ["gemini-var", "gemini-kalkti"]
        sonuc = subprocess.CompletedProcess([], rc, cikti, "")
        with mock.patch.object(CO.subprocess, "run", return_value=sonuc, side_effect=hata):
            return self.cli.agy_listede_yok()

    def test_listede_olmayan_bildirilir(self):
        self.assertEqual(self.yok(cikti="Fetching available models...\ngemini-var\tVar\n"), ["gemini-kalkti"])

    def test_liste_okunamazsa_eleme_yok(self):
        self.assertEqual(self.yok(rc=1, cikti="gemini-var\tVar\n"), [])
        self.assertEqual(self.yok(cikti="Error: not signed in\n"), [])
        self.assertEqual(self.yok(hata=OSError()), [])

    def test_asistan_oc_listede_olmayani_secmez_ve_soyler(self):
        class OC:
            def modeller(_, dizin=None):
                return [{"providerID": "agy", "id": m} for m in ("gemini-var", "gemini-kalkti")]

            def agy_listede_yok(_):
                return ["gemini-kalkti"]

        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            C.k_modeller(OC(), self.ayar, argparse.Namespace(ara=None, ham=False))
        self.assertIn("seçilemez: gemini-kalkti", out.getvalue())
        self.assertNotIn("agy/gemini-kalkti", out.getvalue())
        with self.assertRaisesRegex(ValueError, "listesinde yok.*gemini-kalkti"):
            C.model_dogrula(OC(), self.ayar, "agy/gemini-kalkti")


if __name__ == "__main__":
    unittest.main()
