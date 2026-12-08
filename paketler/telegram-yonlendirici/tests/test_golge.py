"""Gölge STT kıyası testleri (ufakzeka-kulak gölge kipi; gerçek model ve systemd yok)."""

import json
import os
import stat
import subprocess
import sys
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from test_denetim import Ortam
import test_ses
from test_yonlendirici import SahteOC

from yonlendirici import golge as GOLGE
from yonlendirici import ses as SES
from yonlendirici.golge_isci import parcala

KAYIT_ALANLARI = ["zaman", "ses_sn", "whisper_metin", "golge_metin", "whisper_sn", "golge_sn",
                  "golge_tepe_rss_mb", "hata", "whisper_hata", "parca"]
ISCI_CIKTISI = json.dumps({"text": "Testleri çalıştır.", "duration": 2.0, "parca": 1, "yukleme_sn": 0.5,
                           "cozum_sn": 0.1, "tepe_rss_mb": 180.5}, ensure_ascii=False)


def satirlar(yol: Path) -> list[dict]:
    if not yol.exists():
        return []
    return [json.loads(s) for s in yol.read_text(encoding="utf-8").splitlines() if s.strip()]


def bekle_satir(yol: Path, n: int = 1, sure: float = 5.0) -> list[dict]:
    son = time.time() + sure
    while time.time() < son:
        s = satirlar(yol)
        if len(s) >= n:
            return s
        time.sleep(0.02)
    raise AssertionError(f"{n} gölge satırı beklenirken zaman doldu")


class AyarTest(unittest.TestCase):
    def test_ayar_yoksa_ya_da_kapaliysa_none(self):
        self.assertIsNone(GOLGE.golge_ayari({}))
        self.assertIsNone(GOLGE.golge_ayari({"ses": {}}))
        self.assertIsNone(GOLGE.golge_ayari({"ses": {"golge": False}}))
        self.assertIsNone(GOLGE.golge_ayari({"ses": {"golge": {"acik": False}}}))
        self.assertIsNone(GOLGE.golge_ayari({"ses": "bozuk"}))

    def test_blok_varsa_varsayilan_acik_ve_sinirlar(self):
        g = GOLGE.golge_ayari({"ses": {"golge": {}}})
        self.assertTrue(g["acik"])
        self.assertEqual(g["azami_parca_sn"], 30)
        self.assertEqual(g["zaman_asimi_sn"], 15)
        self.assertEqual(g["bellek_siniri"], "2G")
        self.assertEqual(GOLGE.golge_ayari({"ses": {"golge": True}})["zaman_asimi_sn"], 15)
        self.assertEqual(GOLGE.golge_ayari({"ses": {"golge": {"zaman_asimi_sn": 9}}})["zaman_asimi_sn"], 9)

    def test_komut_systemd_run_bicimi(self):
        g = GOLGE.golge_ayari({"ses": {"golge": {"python": "/p/py", "model_dizini": "/m", "vad_model": "/v.onnx"}}})
        cmd = GOLGE.golge_komutu(g, ffmpeg="/usr/bin/ffmpeg", systemd_var=True)
        self.assertEqual(cmd[:6], ["systemd-run", "--user", "--quiet", "--wait", "--pipe", "--collect"])
        self.assertIn("MemoryMax=2G", cmd)
        self.assertIn("RuntimeMaxSec=20", cmd)
        i = cmd.index("/p/py")
        self.assertEqual(cmd[i + 1], "-I")
        self.assertIn("--model-dizini", cmd)
        self.assertEqual(cmd[cmd.index("--azami-parca-sn") + 1], "30.0")
        duz = GOLGE.golge_komutu(g, systemd_var=False)
        self.assertEqual(duz[0], "/p/py")


class VadParcalamaTest(unittest.TestCase):
    H = 16000

    def test_uzun_konusma_30_sn_sinirina_bolunur(self):
        toplam = 125 * self.H
        p = parcala([(0, 125 * self.H)], toplam, azami_sn=30)
        self.assertGreaterEqual(len(p), 5)
        self.assertTrue(all(s - b <= 30 * self.H for b, s in p))
        self.assertEqual(p[0][0], 0)
        self.assertEqual(p[-1][1], toplam)
        # parçalar boşluksuz ve örtüşmesiz ardışık
        for (b1, s1), (b2, s2) in zip(p, p[1:]):
            self.assertEqual(s1, b2)

    def test_kisa_parcalar_sinir_asilmadan_birlesir(self):
        seg = [(i * 10 * self.H, i * 10 * self.H + 8 * self.H) for i in range(9)]  # 9 x 8 sn, 2 sn ara
        p = parcala(seg, 100 * self.H, azami_sn=30)
        self.assertTrue(all(s - b <= 30 * self.H for b, s in p))
        self.assertLess(len(p), 9)
        self.assertGreater(len(p), 2)

    def test_pay_ve_kirpma(self):
        p = parcala([(1000, 2 * self.H)], 2 * self.H + 100, azami_sn=30)
        self.assertEqual(p, [(0, 2 * self.H + 100)])
        p = parcala([(5 * self.H, 6 * self.H)], 20 * self.H, azami_sn=30, pay_sn=0.25)
        self.assertEqual(p, [(5 * self.H - 4000, 6 * self.H + 4000)])

    def test_bos_ve_tam_sinir(self):
        self.assertEqual(parcala([], 10 * self.H), [])
        self.assertEqual(parcala([(0, 5)], 0), [])
        p = parcala([(0, 30 * self.H)], 30 * self.H, azami_sn=30)
        self.assertEqual(p, [(0, 30 * self.H)])
        p = parcala([(0, 30 * self.H + 1)], 30 * self.H + 1, azami_sn=30)
        self.assertEqual(len(p), 2)
        self.assertTrue(all(s - b <= 30 * self.H for b, s in p))

    def test_farkli_sinir(self):
        p = parcala([(0, 61 * self.H)], 61 * self.H, azami_sn=20)
        self.assertTrue(all(s - b <= 20 * self.H for b, s in p))


class GolgeIsTest(unittest.TestCase):
    def setUp(self):
        import tempfile
        self.tmp = tempfile.TemporaryDirectory()
        self.yol = Path(self.tmp.name) / "durum" / "golge.jsonl"
        self.g = GOLGE.golge_ayari({"ses": {"golge": {"gunluk": str(self.yol)}}})

    def tearDown(self):
        self.tmp.cleanup()

    def test_json_satiri_bicimi_ve_izinler(self):
        alinan = {}

        def calistir(cmd, girdi, sure):
            alinan.update(cmd=cmd, girdi=girdi, sure=sure)
            return 0, "uyarı satırı\n" + ISCI_CIKTISI + "\n", ""

        g = GOLGE.GolgeIs(self.g, b"OggS-veri", calistir=calistir, systemd_var=True).baslat()
        g.whisper_bitti("testleri çalıştır", 7.4567, ses_sn=2.0)
        self.assertTrue(g.bitti.wait(5))
        s = satirlar(self.yol)
        self.assertEqual(len(s), 1)
        k = s[0]
        self.assertEqual(list(k), KAYIT_ALANLARI)
        self.assertEqual(k["whisper_metin"], "testleri çalıştır")
        self.assertEqual(k["golge_metin"], "Testleri çalıştır.")
        self.assertEqual(k["ses_sn"], 2.0)
        self.assertEqual(k["whisper_sn"], 7.457)
        self.assertIsInstance(k["golge_sn"], float)
        self.assertEqual(k["golge_tepe_rss_mb"], 180.5)
        self.assertIsNone(k["hata"])
        self.assertIsNone(k["whisper_hata"])
        self.assertEqual(k["parca"], 1)
        self.assertRegex(k["zaman"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d[+-]\d\d:\d\d$")
        # ses stdin ile gider, komutta dosya yolu yok; zaman aşımı ayardan
        self.assertEqual(alinan["girdi"], b"OggS-veri")
        self.assertEqual(alinan["sure"], 15.0)
        self.assertEqual(stat.S_IMODE(self.yol.stat().st_mode), 0o600)
        # tek satır, kişisel veri alanı yok
        ham = self.yol.read_text(encoding="utf-8")
        self.assertEqual(ham.count("\n"), 1)
        for yasak in ("chat", "user", "file_id", "ses.bin", "ses_tmp"):
            self.assertNotIn(yasak, ham)

    def test_isci_hatasi_ve_bozuk_cikti_kayda_duser(self):
        durumlar = [(1, "", "gölge hatası: RuntimeError: model yok"), (0, "çöp", "")]
        for i, (rc, out, err) in enumerate(durumlar, 1):
            g = GOLGE.GolgeIs(self.g, b"x", calistir=lambda c, gi, s, rc=rc, out=out, err=err: (rc, out, err)).baslat()
            g.whisper_bitti("w", 1.0)
            self.assertTrue(g.bitti.wait(5))
            k = satirlar(self.yol)[-1]
            self.assertEqual(len(satirlar(self.yol)), i)
            self.assertIsNone(k["golge_metin"])
            self.assertTrue(k["hata"])
            self.assertEqual(k["whisper_metin"], "w")
        self.assertIn("model yok", satirlar(self.yol)[0]["hata"])
        self.assertEqual(satirlar(self.yol)[1]["hata"], "beklenmeyen gölge çıktısı")

    def test_istisna_ve_zaman_asimi_kayda_duser(self):
        def patla(cmd, girdi, sure):
            raise OSError("systemd-run yok")

        def asim(cmd, girdi, sure):
            raise TimeoutError("zaman aşımı (15 sn)")

        for f, beklenen in ((patla, "OSError"), (asim, "zaman aşımı")):
            g = GOLGE.GolgeIs(self.g, b"x", calistir=f).baslat()
            g.whisper_bitti(None, 0.5, hata="SesHatasi")
            self.assertTrue(g.bitti.wait(5))
            k = satirlar(self.yol)[-1]
            self.assertIn(beklenen, k["hata"])
            self.assertEqual(k["whisper_hata"], "SesHatasi")

    def test_gunluk_yazilamazsa_istisna_sizmaz(self):
        g = dict(self.g, gunluk="/proc/yazilamaz/golge.jsonl")
        notlar = []
        j = GOLGE.GolgeIs(g, b"x", calistir=lambda c, gi, s: (0, ISCI_CIKTISI, ""),
                          gunluk=lambda *a: notlar.append(a)).baslat()
        j.whisper_bitti("w", 1.0)
        self.assertTrue(j.bitti.wait(5))
        self.assertTrue(any("yazılamadı" in a[0] for a in notlar))

    def test_gercek_alt_surec_zaman_asimi_oldurur(self):
        bas = time.monotonic()
        with self.assertRaises(TimeoutError):
            GOLGE.alt_surec_girdili([sys.executable, "-c", "import time; time.sleep(30)"], b"", 0.5)
        self.assertLess(time.monotonic() - bas, 4.0)

    def test_gercek_alt_surec_stdin_aktarir(self):
        rc, out, err = GOLGE.alt_surec_girdili(
            [sys.executable, "-c", "import sys; d=sys.stdin.buffer.read(); print(len(d))"], b"a" * 300000, 10)
        self.assertEqual((rc, out.strip()), (0, "300000"))


class BotGolgeTest(Ortam):
    """Bot akışında gölge: ana yol değişmez, beklemez, hatadan etkilenmez."""
    oc_sinifi = SahteOC
    setUp = test_ses.BotSesAkisiTest.setUp
    _kancala = test_ses.BotSesAkisiTest._kancala
    bekle_hepsi = test_ses.BotSesAkisiTest.bekle_hepsi
    ses_guncelleme = test_ses.BotSesAkisiTest.ses_guncelleme

    def golge_ac(self, **ek):
        self.gunluk_yolu = Path(self.tmp.name) / "golge.jsonl"
        self.ayar["ses"] = {"golge": {"gunluk": str(self.gunluk_yolu), **ek}}

    def ana_yol_tamam(self, mid=10):
        metinler = [g["metin"] for g in self.tg.giden]
        self.assertIn("🎤 testleri çalıştır", metinler)
        self.assertEqual(self.oc.gonderilen[-1][0], "ses_cat")
        self.assertIn("testleri çalıştır", self.oc.gonderilen[-1][1])
        self.assertEqual(list((self.yol.parent / "ses_tmp").iterdir()), [])

    def test_ayar_kapaliyken_hic_ek_is_yok(self):
        self.assertNotIn("ses", self.ayar)
        with mock.patch.object(GOLGE, "GolgeIs") as gi, \
                mock.patch.object(GOLGE, "alt_surec_girdili") as alt, \
                mock.patch.object(GOLGE, "golge_ayari", wraps=GOLGE.golge_ayari) as ayr, \
                mock.patch.object(threading.Thread, "start", autospec=True,
                                  side_effect=threading.Thread.start) as baslat:
            self.bot.isle(self.ses_guncelleme(uid=1, mid=10))
            self.bekle_hepsi()
        gi.assert_not_called()
        alt.assert_not_called()
        self.assertEqual(ayr.call_count, 1)  # tek bir sözlük bakışı; dönüş None
        self.assertFalse(any(c.args[0].name == "golge-stt" for c in baslat.call_args_list))
        self.ana_yol_tamam()
        # acik=false da aynı
        self.ayar["ses"] = {"golge": {"acik": False, "gunluk": str(Path(self.tmp.name) / "g.jsonl")}}
        with mock.patch.object(GOLGE, "GolgeIs") as gi:
            self.bot.isle(self.ses_guncelleme(uid=2, mid=11))
            self.bekle_hepsi()
        gi.assert_not_called()
        self.assertFalse((Path(self.tmp.name) / "g.jsonl").exists())

    def test_golge_hatasi_ana_yaniti_bozmaz(self):
        self.golge_ac()

        def patla(cmd, girdi, sure):
            raise RuntimeError("onnxruntime çöktü")

        with mock.patch.object(GOLGE, "alt_surec_girdili", patla):
            self.bot.isle(self.ses_guncelleme(uid=1, mid=10))
            self.bekle_hepsi()
            k = bekle_satir(self.gunluk_yolu)[0]
        self.ana_yol_tamam()
        self.assertFalse(any("onnxruntime" in g["metin"] or "gölge" in g["metin"] for g in self.tg.giden))
        self.assertIn("onnxruntime çöktü", k["hata"])
        self.assertEqual(k["whisper_metin"], "testleri çalıştır")

    def test_golge_baslatilamazsa_ana_yol_surer(self):
        self.golge_ac()
        with mock.patch.object(GOLGE.GolgeIs, "baslat", side_effect=MemoryError):
            self.bot.isle(self.ses_guncelleme(uid=1, mid=10))
            self.bekle_hepsi()
        self.ana_yol_tamam()

    def test_zaman_asimi_ana_yolu_bekletmez(self):
        self.golge_ac(zaman_asimi_sn=15)
        serbest = threading.Event()

        def yavas(cmd, girdi, sure):
            serbest.wait(10)  # gölge 10 sn takılı kalır
            raise TimeoutError(f"zaman aşımı ({sure:g} sn)")

        with mock.patch.object(GOLGE, "alt_surec_girdili", yavas):
            bas = time.monotonic()
            self.bot.isle(self.ses_guncelleme(uid=1, mid=10))
            self.bekle_hepsi(sure=3)
            gecen = time.monotonic() - bas
            self.ana_yol_tamam()
            self.assertLess(gecen, 3.0)
            self.assertEqual(satirlar(self.gunluk_yolu), [])  # gölge hâlâ sürüyor, ana yol bitti
            serbest.set()
            k = bekle_satir(self.gunluk_yolu)[0]
        self.assertIn("zaman aşımı", k["hata"])

    def test_whisper_hatasinda_ana_yol_ayni_golge_kaydi_yazilir(self):
        self.golge_ac()
        self.stt_hatasi = SES.SesHatasi("model yüklenemedi")
        with mock.patch.object(GOLGE, "alt_surec_girdili", lambda c, g, s: (0, ISCI_CIKTISI, "")):
            self.bot.isle(self.ses_guncelleme(uid=7, mid=16))
            self.bekle_hepsi()
            k = bekle_satir(self.gunluk_yolu)[0]
        self.assertEqual(self.oc.gonderilen, [])
        self.assertTrue(any("çözülemedi" in g["metin"] for g in self.tg.giden))
        self.assertEqual(k["whisper_hata"], "SesHatasi")
        self.assertIsNone(k["whisper_metin"])
        self.assertEqual(k["golge_metin"], "Testleri çalıştır.")

    def test_basarili_akista_satir_ve_ses_saklanmaz(self):
        self.golge_ac()
        alinan = []

        def calistir(cmd, girdi, sure):
            alinan.append(girdi)
            return 0, ISCI_CIKTISI, ""

        with mock.patch.object(GOLGE, "alt_surec_girdili", calistir):
            self.bot.isle(self.ses_guncelleme(uid=1, mid=10))
            self.bekle_hepsi()
            k = bekle_satir(self.gunluk_yolu)[0]
        self.ana_yol_tamam()
        self.assertEqual(alinan, [self.tg.dosya_bayt])
        self.assertEqual(list(k), KAYIT_ALANLARI)
        self.assertEqual(k["whisper_metin"], "testleri çalıştır")
        self.assertIsInstance(k["whisper_sn"], float)
        # günlük dizininde ses dosyası yok
        self.assertEqual(sorted(p.name for p in self.gunluk_yolu.parent.glob("*.jsonl")), ["golge.jsonl"])
        self.assertNotIn("OggS", self.gunluk_yolu.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
