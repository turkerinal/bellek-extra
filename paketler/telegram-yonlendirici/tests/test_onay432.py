"""Onay #432 regresyonları (sahte veriyle): yetki kapatma, düz "dur", kuyruk, ekran dönemi ve asistan yazma alanı."""

import time
import unittest

import test_arka_uc as U
import test_tam_yetki as T
import test_yetki_ekrani as E

from yonlendirici import ayar as A


class YetkiTest(T.Ortam):
    def test_zamansiz_ve_onceki_is_kapsanmaz(self):
        self.durum.v["asistan_sid"] = "ses_cat"
        onceki = time.time()
        self.bot.tam_yetki_ver("ses_cat")
        with self.durum.kilit:
            for sid, t in (("ses_yok", None), ("ses_once", onceki), ("ses_sonra", time.time())):
                self.bot._kapsama_al(sid, t, int(time.time() * 1000) + 1)
        self.assertEqual(set(self.durum.v.get("yetki_kapsami") or {}), {"ses_sonra"})


class EkranDonemTest(E.EkranTest):
    def test_ac_kapat_sonrasi_eski_ekran_yetki_vermez(self):
        m = self.ekran()
        v = self.veri(m, "v360")
        self.bot.tam_yetki_ver("ses_cat")
        self.bot.tam_yetki_al("ses_cat")
        self.dokun(m, v)
        self.assertIsNone(self.bot.tam_yetki_bitis("ses_cat"))


_KENDI = "test_ac_kapat_sonrasi_eski_ekran_yetki_vermez"
for _sinif in (E.EkranTest,):
    for _ad in dir(_sinif):
        if _ad.startswith("test_") and _ad != _KENDI:
            setattr(EkranDonemTest, _ad, None)


class CliTest(U.Ortam):
    def test_dur_calisiyor_sorusunu_dur_kilidi_altinda_sorar(self):
        s = self.cli.oturum_ac(str(self.proje), {"providerID": "agy", "id": "gemini-4-neon-low"}, "build")
        tutulu = []

        def calisiyor(sid):
            try:
                with U.CO._DosyaKilidi(self.depo.dizin(sid) / ".dur.kilit", bloklama=False):
                    tutulu.append(False)
            except BlockingIOError:
                tutulu.append(True)
            return False

        with U.mock.patch.object(self.cli, "_calisiyor", side_effect=calisiyor):
            self.assertFalse(self.cli.durdur(s["id"]))
        self.assertEqual(tutulu, [True])

    def test_dur_isareti_varken_surec_baslamaz(self):
        s = self.cli.oturum_ac(str(self.proje), {"providerID": "agy", "id": "gemini-4-neon-low"}, "build")
        (self.depo.dizin(s["id"]) / "durdur").write_text("{}", encoding="utf-8")
        with U.mock.patch.object(U.CO.subprocess, "Popen", side_effect=AssertionError("başlamamalı")):
            self.assertEqual(U.CO._surec(["x"], str(self.proje), {}, 5, self.depo, s["id"])[0], 130)

    def test_cli_oturumu_acilis_zamani_verir(self):
        once = int(time.time() * 1000)
        s = self.cli.oturum_ac(str(self.proje), {"providerID": "agy", "id": "gemini-4-neon-low"}, "build")
        self.assertGreaterEqual(self.cli.oturum(s["id"])["time"]["created"], once)

    def test_dur_bekleyen_iletiyi_de_keser(self):
        s = self.cli.oturum_ac(str(self.proje), {"providerID": "agy", "id": "gemini-4-neon-low"}, "build")
        self.cli.gonder(s["id"], "bir")
        self.assertTrue(self.cli.durdur(s["id"]))
        self.assertEqual(self.depo.kuyruktan_al(s["id"]), [])

    def test_asistan_bot_durumuna_yazamaz(self):
        s = self.cli.oturum_ac(str(self.proje), {"providerID": "agy", "id": "gemini-4-neon-low"}, "asistan")
        sahte = U.SahteCLI([U.agy_json("tamam")])
        with U.mock.patch.object(U.Path, "home", return_value=U.Path(self.tmp.name) / "ev"):
            U.CO.AgySurucu(s["id"], self.depo, self.ayar, sahte).tur("x")
        k = sahte.kafes
        yazilan = {k[i + 1] for i, x in enumerate(k) if x in ("--bind", "--bind-try")}
        self.assertNotIn(str(A.DURUM_DIZINI.resolve()), yazilan)
        self.assertIn(str((A.DURUM_DIZINI / "asistan_isler.jsonl").resolve()), yazilan)


if __name__ == "__main__":
    unittest.main()
