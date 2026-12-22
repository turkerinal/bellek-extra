"""Motor ve çalışan bot sürümünün ölçümü ve tek seferlik bildirimi."""

import copy
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

_ILK = tempfile.TemporaryDirectory()
os.environ.setdefault("BELLEK_SERVIS_DURUM", _ILK.name)

from bellek_servis import ayar as A, surum  # noqa: E402


def motor(surum_="0.91.0", ozet="aaaa1111"):
    return {"surum": surum_, "kimlik": ozet}


def bot(surum_="0.8.0", ozet="bbbb2222", surec="10:100"):
    return {"surum": surum_, "kimlik": ozet, "surec": surec, "aktif": "active", "neden": None}


def olculemeyen(neden="süreç başlangıcı dosyalardan eski", surec="11:200", aktif="active"):
    return {"surum": None, "kimlik": None, "surec": surec, "aktif": aktif, "neden": neden}


class Bildirim(unittest.TestCase):
    def setUp(self):
        self.durum = {"kuyruk": []}
        self.simdiki = {"motor": motor(), "bot": bot()}
        self.okumalar = []
        self.beklemeler = []
        self.doktor = 0

    def olc(self):
        if self.okumalar:
            return copy.deepcopy(self.okumalar.pop(0))
        return copy.deepcopy(self.simdiki)

    def doktor_ozeti(self):
        self.doktor += 1
        return "hata yok, 2 uyarı"

    def kos(self):
        surum.izle(self.durum, self.olc, self.doktor_ozeti, uyku=self.beklemeler.append)
        return self.durum["kuyruk"]

    def test_ilk_olcum_sessiz_taban(self):
        self.assertEqual(self.kos(), [])
        self.assertEqual(self.durum["surumler"]["motor"]["surum"], "0.91.0")
        self.assertEqual(self.durum["surumler"]["bot"]["surum"], "0.8.0")
        self.assertEqual((self.doktor, self.beklemeler), (0, []))

    def test_yukselme_bir_kez_bildirilir(self):
        self.kos()
        self.simdiki["motor"] = motor("0.92.0", "cccc3333")
        kuyruk = self.kos()
        self.assertEqual(len(kuyruk), 1)
        for parca in ("Motor güncellendi", "0.91.0 → 0.92.0", "Doctor: hata yok, 2 uyarı", "Bot servisi: active"):
            self.assertIn(parca, kuyruk[0])
        self.assertEqual(len(self.beklemeler), 1)
        self.kos()
        self.assertEqual(len(self.durum["kuyruk"]), 1)

    def test_iki_degisiklik_tek_iletide(self):
        self.kos()
        self.simdiki = {"motor": motor("0.92.0", "c"), "bot": bot("0.9.0", "d", "12:300")}
        kuyruk = self.kos()
        self.assertEqual(len(kuyruk), 1)
        self.assertIn("0.91.0 → 0.92.0", kuyruk[0])
        self.assertIn("0.8.0 → 0.9.0", kuyruk[0])

    def test_yalniz_icerik_degisimi_ayri_soylenir(self):
        self.kos()
        self.simdiki["motor"] = motor(ozet="dddd4444")
        kuyruk = self.kos()
        self.assertIn("sürüm aynı (0.91.0), İÇERİK değişti", kuyruk[0])
        self.assertNotIn("→ 0.91.0", kuyruk[0])

    def test_dusme_geri_alma_diye_yazilir(self):
        self.kos()
        self.simdiki["motor"] = motor("0.90.0", "e")
        self.assertIn("Motor GERİ ALINDI: 0.91.0 → 0.90.0", self.kos()[0])

    def test_surum_karsilastirmasi_sayisal(self):
        self.simdiki["motor"] = motor("0.9.0")
        self.kos()
        self.simdiki["motor"] = motor("0.10.0", "z")
        self.assertIn("Motor güncellendi: 0.9.0 → 0.10.0", self.kos()[0])

    def test_yarim_guncelleme_bildirilmez(self):
        self.kos()
        yarim = {"motor": motor("0.92.0", "yarim"), "bot": bot()}
        self.okumalar = [yarim, {"motor": motor("0.92.0", "tam"), "bot": bot()}]
        self.assertEqual(self.kos(), [])
        self.assertEqual(self.durum["surumler"]["motor"]["surum"], "0.91.0")
        self.simdiki["motor"] = motor("0.92.0", "tam")
        self.assertEqual(len(self.kos()), 1)

    def test_motor_okunamazsa_taban_korunur(self):
        self.kos()
        self.simdiki["motor"] = {"surum": None, "kimlik": None}
        self.assertEqual(self.kos(), [])
        self.assertEqual(self.durum["surumler"]["motor"]["surum"], "0.91.0")

    def test_bot_olculemezse_bir_kez_soylenir_ve_uydurulmaz(self):
        self.kos()
        self.simdiki["bot"] = olculemeyen()
        kuyruk = self.kos()
        self.assertEqual(len(kuyruk), 1)
        self.assertIn("ÖLÇÜLEMEDİ", kuyruk[0])
        self.assertIn("süreç başlangıcı dosyalardan eski", kuyruk[0])
        self.assertIn("0.8.0", kuyruk[0])
        self.kos()
        self.assertEqual(len(self.durum["kuyruk"]), 1)
        self.simdiki["bot"] = bot("0.9.0", "f", "13:400")
        self.assertIn("0.8.0 → 0.9.0", self.kos()[-1])

    def test_bot_servisi_kapaliyken_sessiz(self):
        self.kos()
        self.simdiki["bot"] = olculemeyen("servis çalışmıyor", None, "inactive")
        self.assertEqual(self.kos(), [])

    def test_ilk_olcumde_olculemeyen_bot_sonra_tabana_alinir(self):
        self.simdiki["bot"] = olculemeyen()
        self.assertEqual(self.kos(), [])
        self.simdiki["bot"] = bot()
        self.assertEqual(self.kos(), [])
        self.assertEqual(self.durum["surumler"]["bot"]["surum"], "0.8.0")

    def test_doktor_duserse_ileti_yine_gider(self):
        self.kos()
        self.simdiki["motor"] = motor("0.92.0", "g")

        def dusen():
            raise RuntimeError("x")

        surum.izle(self.durum, self.olc, dusen, uyku=lambda s: None)
        self.assertIn("Doctor: ölçülemedi", self.durum["kuyruk"][0])


class Olcum(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.TemporaryDirectory()
        self.addCleanup(self.t.cleanup)
        k = Path(self.t.name)
        self.vault = k / "kasa"
        m = self.vault / ".bellek" / "motor"
        (m / "bellek").mkdir(parents=True)
        (m / "VERSION").write_text("0.91.0\n")
        (m / "bellek" / "a.py").write_text("x = 1\n")
        self.bot = k / "bot"
        (self.bot / "yonlendirici").mkdir(parents=True)
        (self.bot / "yonlendirici" / "__init__.py").write_text('__version__ = "0.8.0"\n')
        self.proc = k / "proc"
        (self.proc / "77").mkdir(parents=True)
        os.symlink(self.bot, self.proc / "77" / "cwd")
        (self.proc / "77" / "cmdline").write_bytes(b"/usr/bin/python3\0-m\0yonlendirici\0calistir\0")
        (self.proc / "77" / "stat").write_text("77 (py thon) S " + "0 " * 18 + "5000 0\n")
        self.aktif, self.pid = "active", 77
        self.ayar = copy.deepcopy(A.VARSAYILAN)
        self.ayar["vault"] = str(self.vault)

    def calis(self, a, cwd=None, sure=0):
        return 0, f"MainPID={self.pid}\nActiveState={self.aktif}\n", ""

    def bot_olc(self, baslangic, onceki=None):
        with mock.patch.object(surum, "surec_baslangici", return_value=baslangic):
            return surum.bot_olc(self.ayar, self.calis, onceki, proc=self.proc)

    def test_motor_surumu_ve_icerik_kimligi(self):
        a = surum.motor_olc(self.ayar)
        self.assertEqual(a["surum"], "0.91.0")
        pyc = self.vault / ".bellek" / "motor" / "bellek" / "__pycache__"
        pyc.mkdir()
        (pyc / "a.cpython.pyc").write_text("zzz")
        self.assertEqual(surum.motor_olc(self.ayar), a)
        (self.vault / ".bellek" / "motor" / "bellek" / "a.py").write_text("x = 2\n")
        self.assertNotEqual(surum.motor_olc(self.ayar)["kimlik"], a["kimlik"])
        self.ayar["vault"] = "/yok"
        self.assertIsNone(surum.motor_olc(self.ayar)["surum"])

    def test_surec_dosyalardan_yeniyse_olculur(self):
        v = self.bot_olc(time.time() + 5)
        self.assertEqual((v["surum"], v["aktif"], v["neden"]), ("0.8.0", "active", None))

    def test_surec_dosyalardan_eskiyse_olculmez(self):
        v = self.bot_olc(time.time() - 60)
        self.assertIsNone(v["surum"])
        self.assertIn("eski", v["neden"])

    def test_ayni_surecin_onceki_olcumu_diskten_ustun(self):
        ilk = self.bot_olc(time.time() + 5)
        (self.bot / "yonlendirici" / "__init__.py").write_text('__version__ = "0.9.0"\n')
        v = self.bot_olc(time.time() - 60, onceki=ilk)
        self.assertEqual((v["surum"], v["kimlik"]), ("0.8.0", ilk["kimlik"]))

    def test_servis_kapali_ya_da_yabanci_surec(self):
        self.aktif, self.pid = "inactive", 0
        v = self.bot_olc(time.time() + 5)
        self.assertEqual((v["surum"], v["aktif"]), (None, "inactive"))
        self.aktif, self.pid = "active", 77
        (self.proc / "77" / "cmdline").write_bytes(b"sleep\0001\0")
        self.assertIsNone(self.bot_olc(time.time() + 5)["surum"])

    def test_gercek_surec_baslangici(self):
        t = surum.surec_baslangici(os.getpid())
        self.assertLess(t, time.time() + 0.1)
        self.assertGreater(t, time.time() - 3600)


class TurIcinde(unittest.TestCase):
    """Tur: gönderilemeyen sürüm iletisi kuyrukta kalır; durum dosyası şeması yeni alanı taşır."""

    def test_gonderilemezse_kalir_bozuk_alan_reddedilir(self):
        from bellek_servis.denetim import Denetci
        from bellek_servis.servis import tur

        def calis(a, cwd=None, sure=0):
            if a[0] == "systemctl":
                return 0, "disabled\n", ""
            return 0, {"hata": "[]"}.get(a[1], '{"errors": [], "warnings": []}'), ""

        with tempfile.TemporaryDirectory() as td, mock.patch.object(A, "DURUM_DIZINI", Path(td)):
            d = Denetci(copy.deepcopy(A.VARSAYILAN), calis)
            durum = A.durum_oku()
            durum["gunluk"] = time.strftime("%Y-%m-%d", time.localtime(1000000.0))
            deger = {"motor": motor(), "bot": bot()}

            def izle(dr):
                surum.izle(dr, lambda: copy.deepcopy(deger), lambda: "hata yok", uyku=lambda s: None)

            tur(d, durum, lambda m: False, saat=1000000.0, yerel_saat=0, surum_izle=izle)
            deger["motor"] = motor("0.92.0", "h")
            tur(d, durum, lambda m: False, saat=1000900.0, yerel_saat=0, surum_izle=izle,
                kaydet=lambda: A.durum_yaz(durum))
            A.durum_yaz(durum)
            okunan = A.durum_oku()
            self.assertEqual(len(okunan["kuyruk"]), 1)
            giden = []
            tur(d, okunan, lambda m: giden.append(m) or True, saat=1001800.0, yerel_saat=0, surum_izle=izle)
            self.assertIn("0.91.0 → 0.92.0", giden[0])
            self.assertEqual(okunan["kuyruk"], [])

            def coken(dr):
                raise OSError("x")

            sorunlar = tur(d, okunan, lambda m: True, saat=1002700.0, yerel_saat=0, surum_izle=coken)
            self.assertTrue(any(s["anahtar"] == "denetim:surum" for s in sorunlar))

            (Path(td) / "durum.json").write_text('{"surumler": {"motor": 3}}')
            (Path(td) / "durum.json.bak").unlink(missing_ok=True)
            self.assertTrue(any("bozuktu" in m for m in A.durum_oku()["kuyruk"]))


class Kuyruk(unittest.TestCase):
    def test_surum_iletisi_kuyruk_sinirinda_atilmaz(self):
        from bellek_servis.servis import _kuyruk_sikistir

        k = [f"a{i}" for i in range(10)] + [surum.ONEK + " x"] + [f"b{i}" for i in range(40)]
        self.assertIn(surum.ONEK + " x", _kuyruk_sikistir(k))


if __name__ == "__main__":
    unittest.main()
