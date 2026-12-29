"""ses stt (TinyASR) birim testleri (ağ ve cargo gerekmez) ve SES_STT_CANLI=1 canlı testi.

Çalıştırma (paket klasöründen): python3 -m unittest discover -s tests -q
"""
import gzip
import hashlib
import io
import json
import os
import re
import signal
import subprocess
import sys
import tempfile
import unittest
from collections import defaultdict
from pathlib import Path
from unittest import mock

PAKET = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PAKET))

import ses  # noqa: E402
from ses import cli, stt, stt_isci  # noqa: E402

HEX40 = re.compile(r"^[0-9a-f]{40}$")
HEX64 = re.compile(r"^[0-9a-f]{64}$")


class _SahteYanit:
    def __init__(self, veri: bytes, cl: str | None = None):
        self._buf = io.BytesIO(veri)
        self.headers = {} if cl is None else {"Content-Length": cl}

    def read(self, n: int = -1) -> bytes:
        return self._buf.read(n)

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _sahte_indirici_yap(cagrilar: list[str], *, boz_url: str | None = None):
    """Gerçek ağ olmadan kilit doğrulamasına uyumlu geçici dosyalar yazar."""
    def indir(url: str, hedef: Path, beklenen_sha256: str, azami_boyut: int, *, tam_boyut=None, zaman_asimi=60):
        cagrilar.append(url)
        if boz_url and boz_url in url:
            raise stt.SttHata("yapay indirme hatası")
        hedef.parent.mkdir(parents=True, exist_ok=True)
        if hedef.name.endswith(".gz"):
            veri = gzip.compress(f"sahte-model:{hedef.name}".encode("utf-8"))
        else:
            veri = f"sahte-kaynak:{hedef.name}".encode("utf-8")
        hedef.write_bytes(veri)
        return hedef
    return indir


def _sahte_derleyici_yap(cagrilar: list[Path], icerik: bytes = b"ELF-SAHTE-LIB"):
    def derle(kaynak_dizini: Path, hedef_dizini: Path, cargo: str) -> Path:
        cagrilar.append(kaynak_dizini)
        out = hedef_dizini / "release" / stt.LIB_AD
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(icerik)
        return out
    return derle


class KilitSemaTesti(unittest.TestCase):
    def test_kilit_semasi_ve_oncelik_kurali(self):
        k = stt.kilit_oku()
        self.assertRegex(k["commit"], HEX40)
        self.assertRegex(k["revision"], HEX40)

        kaynak = k["kaynak"]
        self.assertIsInstance(kaynak, dict)
        self.assertGreaterEqual(len(kaynak), 20)
        for zorunlu in ("Cargo.toml", "LICENSE", "LICENSE-EXCEPTION.md", "include/tinyasr.h", "src/lib.rs"):
            self.assertIn(zorunlu, kaynak)
        for yol, sha in kaynak.items():
            self.assertRegex(sha, HEX64, yol)

        modeller = k["modeller"]
        self.assertEqual(len(modeller), 39)  # 38 dil paketi + silero_vad.onnx.gz
        self.assertIn(stt.VAD_GZ_AD, modeller)
        self.assertEqual(modeller[stt.VAD_GZ_AD]["diller"], [])

        dil_haritasi: dict[str, list[str]] = defaultdict(list)
        for ad, bilgi in modeller.items():
            self.assertRegex(bilgi["sha256"], HEX64, ad)
            self.assertIsInstance(bilgi["boyut"], int)
            self.assertGreater(bilgi["boyut"], 0)
            self.assertIsInstance(bilgi["diller"], list)
            if ad != stt.VAD_GZ_AD:
                self.assertTrue(ad.endswith(".tzf.gz"), ad)
                self.assertEqual(bilgi["diller"], ad[:-len(".tzf.gz")].split("-"))
                for d in bilgi["diller"]:
                    dil_haritasi[d].append(ad)

        oncelik = k["oncelik"]
        self.assertEqual(oncelik["en"], "en-ru-uk.tzf.gz")
        self.assertEqual(oncelik["fa"], "fa.tzf.gz")
        self.assertEqual(oncelik["bn"], "bn.tzf.gz")
        for d, paketler in dil_haritasi.items():
            if len(paketler) > 1:
                self.assertIn(d, oncelik, f"çoklu paketli dil '{d}' oncelik içinde olmalı")
                self.assertIn(oncelik[d], paketler)

        self.assertEqual(stt.dil_paketi_sec("tr", k), "tr-az.tzf.gz")
        self.assertEqual(stt.dil_paketi_sec("en", k), "en-ru-uk.tzf.gz")
        self.assertEqual(stt.dil_paketi_sec("fa", k), "fa.tzf.gz")
        self.assertEqual(stt.dil_paketi_sec("bn", k), "bn.tzf.gz")


class GuvenliIndirmeVeGzipTesti(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.kok = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_ozet_uyusmazligi_dosyayi_siler(self):
        hedef = self.kok / "a.bin"
        veri = b"merhaba"
        with mock.patch("urllib.request.urlopen", return_value=_SahteYanit(veri)):
            with self.assertRaisesRegex(stt.SttHata, "SHA-256"):
                stt.indir_ve_dogrula("https://example.org/a", hedef, "0" * 64, 1024)
        self.assertFalse(hedef.exists())

    def test_boyut_asimi_header_ve_akis_dosyayi_siler(self):
        hedef = self.kok / "b.bin"
        with mock.patch("urllib.request.urlopen", return_value=_SahteYanit(b"x" * 10, cl="500")):
            with self.assertRaisesRegex(stt.SttHata, "boyut sınırını"):
                stt.indir_ve_dogrula("https://example.org/b", hedef, "0" * 64, 100)
        self.assertFalse(hedef.exists())

        with mock.patch("urllib.request.urlopen", return_value=_SahteYanit(b"x" * 150)):
            with self.assertRaisesRegex(stt.SttHata, "boyut sınırını"):
                stt.indir_ve_dogrula("https://example.org/b", hedef, "0" * 64, 100)
        self.assertFalse(hedef.exists())

    def test_https_disi_reddedilir(self):
        with self.assertRaisesRegex(stt.SttHata, "HTTPS"):
            stt.indir_ve_dogrula("http://example.org/a", self.kok / "a", "0" * 64, 100)

    def test_gzip_bombasi_kesilir_ve_silinir(self):
        gz = self.kok / "bomba.gz"
        hedef = self.kok / "bomba.bin"
        gz.write_bytes(gzip.compress(b"\x00" * 50000))
        with self.assertRaisesRegex(stt.SttHata, "boyut sınırını"):
            stt.gzip_ac(gz, hedef, azami_boyut=1024)
        self.assertFalse(hedef.exists())

    def test_derle_rustflags_ve_wrapper_temizler(self):
        kaynak = self.kok / "src"
        hedef = self.kok / "target"
        (kaynak / "Cargo.toml").parent.mkdir(parents=True, exist_ok=True)
        (kaynak / "Cargo.toml").write_text("", encoding="utf-8")
        gorulen_env = {}
        gorulen_cmd = []

        def fake_run(cmd, env=None, **kw):
            gorulen_cmd.extend(cmd)
            gorulen_env.update(env or {})
            out = hedef / "release" / stt.LIB_AD
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_bytes(b"so")
            return subprocess.CompletedProcess(cmd, 0)

        with mock.patch.dict(os.environ, {"RUSTFLAGS": "-C evil", "RUSTC_WRAPPER": "/bin/false"}), \
                mock.patch("subprocess.run", fake_run):
            lib = stt.derle_tinyasr(kaynak, hedef, "/usr/bin/cargo")
        self.assertTrue(lib.is_file())
        self.assertNotIn("RUSTFLAGS", gorulen_env)
        self.assertNotIn("RUSTC_WRAPPER", gorulen_env)
        self.assertIn("--offline", gorulen_cmd)
        self.assertIn("cdylib", gorulen_cmd)


class SttKurulumVeCliTesti(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = mock.patch.dict(os.environ, {
            "XDG_CONFIG_HOME": f"{self.tmp.name}/c",
            "XDG_DATA_HOME": f"{self.tmp.name}/d",
        })
        self.env.start()
        self.stdout = io.StringIO()
        self.stderr = io.StringIO()
        self.p_out = mock.patch("sys.stdout", new=self.stdout)
        self.p_err = mock.patch("sys.stderr", new=self.stderr)
        self.p_out.start()
        self.p_err.start()

    def tearDown(self):
        self.p_err.stop()
        self.p_out.stop()
        self.env.stop()
        self.tmp.cleanup()

    def _temiz_cikti(self):
        self.stdout.seek(0)
        self.stdout.truncate()
        self.stderr.seek(0)
        self.stderr.truncate()

    def test_cargo_yoksa_hicbir_sey_indirilmez(self):
        indirilen = []
        with mock.patch("shutil.which", return_value=None):
            with self.assertRaisesRegex(stt.SttHata, "cargo"):
                stt.stt_kur("tr", indirici=_sahte_indirici_yap(indirilen))
        self.assertEqual(indirilen, [])
        self.assertIsNone(stt.stt_load_config())

    def test_bilinmeyen_dil_desteklenenleri_yazar(self):
        indirilen = []
        with mock.patch("shutil.which", return_value="/usr/bin/cargo"):
            with self.assertRaises(stt.SttHata) as ctx:
                stt.stt_kur("xx", indirici=_sahte_indirici_yap(indirilen))
        self.assertIn("tr", str(ctx.exception))
        self.assertIn("en", str(ctx.exception))
        self.assertEqual(indirilen, [])

    def test_ikinci_dil_ekleme_eskisini_yeniden_indirmez(self):
        c1, d1 = [], []
        with mock.patch("shutil.which", return_value="/usr/bin/cargo"):
            cfg1 = stt.stt_kur("tr", indirici=_sahte_indirici_yap(c1), derleyici=_sahte_derleyici_yap(d1))
        self.assertEqual(cfg1["models"], ["tr-az.tzf"])
        self.assertEqual(len(d1), 1)
        self.assertTrue((stt.stt_data_dir() / "LICENSE").is_file())
        self.assertFalse(any(p.name.startswith(".ses-stt-hazirlik-") for p in stt.stt_data_dir().parent.iterdir()))

        c2, d2 = [], []
        with mock.patch("shutil.which", return_value=None):  # kitaplık kurulu: cargo bile gerekmez
            cfg2 = stt.stt_kur("tr,en", indirici=_sahte_indirici_yap(c2), derleyici=_sahte_derleyici_yap(d2))
        self.assertEqual(d2, [])
        self.assertEqual(len(c2), 1)
        self.assertTrue(c2[0].endswith("/en-ru-uk.tzf.gz"))
        self.assertEqual(cfg2["models"], ["en-ru-uk.tzf", "tr-az.tzf"])
        self.assertIn("tr", cfg2["languages"])
        self.assertIn("en", cfg2["languages"])

    def test_yarida_kalan_kurulum_eskisini_korur(self):
        c1, d1 = [], []
        with mock.patch("shutil.which", return_value="/usr/bin/cargo"):
            cfg1 = stt.stt_kur("tr", indirici=_sahte_indirici_yap(c1), derleyici=_sahte_derleyici_yap(d1))
        eski_ayar = stt.stt_config_path().read_text(encoding="utf-8")
        eski_lib = (stt.stt_data_dir() / stt.LIB_AD).read_bytes()

        c2 = []
        with mock.patch("shutil.which", return_value="/usr/bin/cargo"):
            with self.assertRaises(stt.SttHata):
                stt.stt_kur("en", indirici=_sahte_indirici_yap(c2, boz_url="en-ru-uk.tzf.gz"))
        self.assertEqual(stt.stt_config_path().read_text(encoding="utf-8"), eski_ayar)
        self.assertEqual((stt.stt_data_dir() / stt.LIB_AD).read_bytes(), eski_lib)
        self.assertEqual(stt.stt_load_config()["models"], cfg1["models"])
        self.assertFalse(any(p.name.startswith(".ses-stt-hazirlik-") for p in stt.stt_data_dir().parent.iterdir()))

    def test_kaldirmalar_birbirine_dokunmaz(self):
        with mock.patch("subprocess.run", lambda cmd, **kw: subprocess.CompletedProcess(cmd, 0)), \
                mock.patch("shutil.which", return_value=None):
            self.assertEqual(cli.ana(["kur", "--json"]), 0)
        with mock.patch("shutil.which", return_value="/usr/bin/cargo"):
            stt.stt_kur("tr", indirici=_sahte_indirici_yap([]), derleyici=_sahte_derleyici_yap([]))

        self._temiz_cikti()
        with mock.patch("shutil.which", return_value=None):
            self.assertEqual(cli.ana(["kaldir", "--json"]), 0)
        self.assertIsNone(ses.load_config())
        self.assertIsNotNone(stt.stt_load_config())
        self.assertTrue((stt.stt_data_dir() / stt.LIB_AD).is_file())

        # TTS yeniden kurulup bu kez STT kaldırılır -> TTS sağlam kalır
        self._temiz_cikti()
        with mock.patch("subprocess.run", lambda cmd, **kw: subprocess.CompletedProcess(cmd, 0)), \
                mock.patch("shutil.which", return_value=None):
            self.assertEqual(cli.ana(["kur", "--json"]), 0)
        self._temiz_cikti()
        self.assertEqual(cli.ana(["stt", "kaldir", "--json"]), 0)
        self.assertIsNone(stt.stt_load_config())
        self.assertFalse(stt.stt_data_dir().exists())
        self.assertIsNotNone(ses.load_config())
        self.assertTrue(ses.data_dir().exists())

    def test_ses_kur_bayraksiz_adimlari_degismedi(self):
        calls = []

        def fake_run(cmd, **kw):
            calls.append(cmd)
            return subprocess.CompletedProcess(cmd, 0)

        m_stt = mock.MagicMock()
        with mock.patch("subprocess.run", fake_run), mock.patch("shutil.which", return_value=None), \
                mock.patch.object(stt, "stt_motoru", wraps=stt.stt_motoru) as m_motor, \
                mock.patch.dict(stt.STT_MOTORLARI["tinyasr"], {"kur": m_stt}):
            self.assertEqual(cli.ana(["kur", "--json"]), 0)
        m_stt.assert_not_called()
        m_motor.assert_not_called()
        out = json.loads(self.stdout.getvalue())
        self.assertNotIn("stt", out)
        self.assertEqual(set(out), {"enabled", "python", "server", "port", "installed"})

        self._temiz_cikti()
        m_stt2 = mock.MagicMock(return_value={"enabled": True, "models": ["tr-az.tzf"], "languages": ["az", "tr"]})
        with mock.patch("subprocess.run", fake_run), mock.patch("shutil.which", return_value=None), \
                mock.patch.dict(stt.STT_MOTORLARI["tinyasr"], {"kur": m_stt2}):
            self.assertEqual(cli.ana(["kur", "--stt", "--json"]), 0)
        m_stt2.assert_called_once_with("tr")
        out2 = json.loads(self.stdout.getvalue())
        self.assertIn("stt", out2)

    def test_varsayilan_stt_kayit_ve_sabiti(self):
        self.assertIsNone(stt.VARSAYILAN_STT)
        self.assertEqual(list(stt.STT_MOTORLARI), ["tinyasr"])
        for anahtar in ("kur", "coz", "durum", "kaldir"):
            self.assertTrue(callable(stt.STT_MOTORLARI["tinyasr"][anahtar]))
        with self.assertRaisesRegex(stt.SttHata, "bilinmeyen STT motoru"):
            stt.stt_motoru("yok")

    def test_varsayilan_tinyasr_ikisini_sirayla_kurar_ve_yeniden_indirmez(self):
        sira = []

        def fake_run(cmd, **kw):
            sira.append("tts")
            return subprocess.CompletedProcess(cmd, 0)

        indir1, derle1 = [], []

        def sahte_kur(dil="tr"):
            # TTS ayarı ve sunucu dosyası STT başlamadan önce yazılmış olmalı
            self.assertIsNotNone(ses.load_config())
            self.assertTrue((ses.data_dir() / "ses_sunucu.py").is_file())
            sira.append("stt")
            return stt.stt_kur(dil, indirici=_sahte_indirici_yap(indir1), derleyici=_sahte_derleyici_yap(derle1))

        def which_var(ad):
            return f"/usr/bin/{ad}" if ad in ("cargo", "ffmpeg") else None

        with mock.patch.object(stt, "VARSAYILAN_STT", "tinyasr"), \
                mock.patch("subprocess.run", fake_run), \
                mock.patch("shutil.which", side_effect=which_var), \
                mock.patch.dict(stt.STT_MOTORLARI["tinyasr"], {"kur": sahte_kur}):
            self.assertEqual(cli.ana(["kur", "--json"]), 0)

        self.assertTrue(sira and sira[-1] == "stt" and "tts" in sira[:-1])
        self.assertGreater(len(indir1), 0)
        out = json.loads(self.stdout.getvalue())
        self.assertTrue(out["enabled"])
        self.assertTrue(out["stt"]["enabled"])
        self.assertEqual(out["stt"]["models"], ["tr-az.tzf"])

        # Yeniden `ses kur` kurulu STT'yi yeniden indirmez
        self._temiz_cikti()
        indir2, derle2 = [], []
        with mock.patch.object(stt, "VARSAYILAN_STT", "tinyasr"), \
                mock.patch("subprocess.run", fake_run), \
                mock.patch("shutil.which", return_value=None), \
                mock.patch.dict(
                    stt.STT_MOTORLARI["tinyasr"],
                    {"kur": lambda dil="tr": stt.stt_kur(dil, indirici=_sahte_indirici_yap(indir2),
                                                         derleyici=_sahte_derleyici_yap(derle2))},
                ):
            self.assertEqual(cli.ana(["kur", "--json"]), 0)
        self.assertEqual(indir2, [])
        self.assertEqual(derle2, [])

    def test_sttsiz_bayragi_ve_cakisma(self):
        m_stt = mock.MagicMock()
        with mock.patch.object(stt, "VARSAYILAN_STT", "tinyasr"), \
                mock.patch("subprocess.run", lambda cmd, **kw: subprocess.CompletedProcess(cmd, 0)), \
                mock.patch("shutil.which", return_value=None), \
                mock.patch.dict(stt.STT_MOTORLARI["tinyasr"], {"kur": m_stt}):
            self.assertEqual(cli.ana(["kur", "--sttsiz", "--json"]), 0)
        m_stt.assert_not_called()
        out = json.loads(self.stdout.getvalue())
        self.assertNotIn("stt", out)

        with self.assertRaises(SystemExit) as ctx:
            cli.parser().parse_args(["kur", "--stt", "--sttsiz"])
        self.assertEqual(ctx.exception.code, 2)

    def test_cargo_yokken_tts_korunur_ve_json_gecerli_kalir(self):
        with mock.patch.object(stt, "VARSAYILAN_STT", "tinyasr"), \
                mock.patch("subprocess.run", lambda cmd, **kw: subprocess.CompletedProcess(cmd, 0)), \
                mock.patch("shutil.which", return_value=None):
            rc = cli.ana(["kur", "--json"])
        self.assertEqual(rc, 1)
        # TTS ayarı ve sunucu dosyası sağlam durur
        cfg = ses.load_config()
        self.assertIsNotNone(cfg)
        self.assertTrue(Path(cfg["server"]).is_file())
        # --json çıktısı geçerli JSON ve STT hatasını taşır
        out = json.loads(self.stdout.getvalue())
        self.assertTrue(out["enabled"])
        self.assertFalse(out["stt"]["enabled"])
        self.assertIn("cargo", out["stt"]["error"])
        # stderr ön koşul uyarısı ve istenen hata biçimini içerir
        err = self.stderr.getvalue()
        self.assertIn("uyarı", err)
        self.assertIn("seslendirme kuruldu ama STT kurulamadı:", err)
        self.assertIn("; tekrar: ses stt kur; istemiyorsanız: ses kur --sttsiz", err)

    def test_stt_oserror_tts_bozmaz(self):
        with mock.patch.object(stt, "VARSAYILAN_STT", "tinyasr"), \
                mock.patch("subprocess.run", lambda cmd, **kw: subprocess.CompletedProcess(cmd, 0)), \
                mock.patch("shutil.which", return_value=None), \
                mock.patch.dict(stt.STT_MOTORLARI["tinyasr"], {"kur": mock.MagicMock(side_effect=OSError("disk dolu"))}):
            rc = cli.ana(["kur", "--json"])
        self.assertEqual(rc, 1)
        self.assertIsNotNone(ses.load_config())
        out = json.loads(self.stdout.getvalue())
        self.assertFalse(out["stt"]["enabled"])
        self.assertIn("disk dolu", out["stt"]["error"])
        self.assertIn("seslendirme kuruldu ama STT kurulamadı: disk dolu; tekrar: ses stt kur; istemiyorsanız: ses kur --sttsiz",
                      self.stderr.getvalue())

    def test_bilinmeyen_motor_hata_verir_ve_tts_korunur(self):
        with mock.patch.object(stt, "VARSAYILAN_STT", "bilinmeyen"):
            self.assertEqual(cli.ana(["stt", "durum"]), 1)
            self.assertIn("bilinmeyen STT motoru", self.stderr.getvalue())

            self._temiz_cikti()
            with mock.patch("subprocess.run", lambda cmd, **kw: subprocess.CompletedProcess(cmd, 0)), \
                    mock.patch("shutil.which", return_value=None):
                rc = cli.ana(["kur", "--json"])
            self.assertEqual(rc, 1)
            self.assertIsNotNone(ses.load_config())
            out = json.loads(self.stdout.getvalue())
            self.assertFalse(out["stt"]["enabled"])
            self.assertIn("bilinmeyen STT motoru", out["stt"]["error"])
            self.assertIn("seslendirme kuruldu ama STT kurulamadı:", self.stderr.getvalue())

    def test_ses_durum_stt_satiri_ve_json_alani(self):
        self.assertEqual(cli.ana(["durum"]), 0)
        self.assertIn("STT kurulu değil", self.stdout.getvalue())

        self._temiz_cikti()
        self.assertEqual(cli.ana(["durum", "--json"]), 0)
        d1 = json.loads(self.stdout.getvalue())
        self.assertIn("stt", d1)
        self.assertFalse(d1["stt"]["enabled"])

        with mock.patch("shutil.which", return_value="/usr/bin/cargo"):
            stt.stt_kur("tr", indirici=_sahte_indirici_yap([]), derleyici=_sahte_derleyici_yap([]))

        self._temiz_cikti()
        self.assertEqual(cli.ana(["durum"]), 0)
        self.assertIn("STT kurulu (hazır)", self.stdout.getvalue())

        self._temiz_cikti()
        self.assertEqual(cli.ana(["durum", "--json"]), 0)
        d2 = json.loads(self.stdout.getvalue())
        self.assertTrue(d2["stt"]["enabled"])
        self.assertTrue(d2["stt"]["ready"])
        self.assertEqual(d2["stt"]["models"], ["tr-az.tzf"])

    def test_coz_cikti_bicimi_ve_hata_durumlari(self):
        with mock.patch("shutil.which", return_value="/usr/bin/cargo"):
            stt.stt_kur("tr", indirici=_sahte_indirici_yap([]), derleyici=_sahte_derleyici_yap([]))
        ses_dosya = Path(self.tmp.name) / "ornek.wav"
        ses_dosya.write_bytes(b"RIFF")

        # Sahte işçi ile normal ve --sozcukler çıktısı
        def sahte_run(cmd, **kw):
            d = {"text": "Merhaba dünya.", "duration": 1.25, "language": "tr"}
            if "--sozcukler" in cmd:
                d["words"] = [{"text": "Merhaba", "start": 0.1, "end": 0.5}]
            return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(d), stderr="")

        with mock.patch("subprocess.run", sahte_run):
            self._temiz_cikti()
            self.assertEqual(cli.ana(["stt", "coz", str(ses_dosya)]), 0)
            self.assertEqual(self.stdout.getvalue().strip(), "Merhaba dünya.")

            self._temiz_cikti()
            self.assertEqual(cli.ana(["stt", "coz", str(ses_dosya), "--json"]), 0)
            j1 = json.loads(self.stdout.getvalue())
            self.assertEqual(set(j1), {"text", "duration", "language"})

            self._temiz_cikti()
            self.assertEqual(cli.ana(["stt", "coz", str(ses_dosya), "--json", "--sozcukler"]), 0)
            j2 = json.loads(self.stdout.getvalue())
            self.assertIn("words", j2)

        # İşçi sinyalle çökerse kısa hata + çıkış 1
        with mock.patch("subprocess.run", return_value=subprocess.CompletedProcess([], -signal.SIGSEGV, stdout="", stderr="")):
            self._temiz_cikti()
            self.assertEqual(cli.ana(["stt", "coz", str(ses_dosya)]), 1)
            self.assertIn("sinyal", self.stderr.getvalue())

        # Kitaplık bozulursa işçi başlatılmadan reddedilir
        (stt.stt_data_dir() / stt.LIB_AD).write_bytes(b"BOZUK")
        self._temiz_cikti()
        self.assertEqual(cli.ana(["stt", "coz", str(ses_dosya)]), 1)
        self.assertIn("SHA-256", self.stderr.getvalue())


class IsciBirimTesti(unittest.TestCase):
    def test_metin_birlestir_join_ve_newline(self):
        kelimeler = [
            {"text": "Merhaba"},
            {"text": ",", "join": True},
            {"text": "dünya"},
            {"text": ".", "join": True},
            {"text": "\n", "join": True},
            {"text": "İkinci"},
            {"text": "satır"},
            {"text": ""},
        ]
        self.assertEqual(stt_isci.metin_birlestir(kelimeler), "Merhaba, dünya.\nİkinci satır")
        self.assertEqual(stt_isci.metin_birlestir([]), "")

    def test_ffmpeg_hatasi_kisa_hata_ve_cikis_bir(self):
        with tempfile.TemporaryDirectory() as tmp:
            ses_dosya = Path(tmp) / "-bozuk.wav"
            ses_dosya.write_bytes(b"not-audio")
            sahte_lib = mock.MagicMock()
            sahte_lib.tinyasr_load_file.return_value = 123
            sahte_lib.tinyasr_file_new.return_value = 456

            sahte_proc = mock.MagicMock()
            sahte_proc.stdout = io.BytesIO(b"")
            sahte_proc.stderr = io.BytesIO(b"Invalid data found when processing input\n")
            sahte_proc.returncode = 1
            sahte_proc.poll.return_value = 1

            with mock.patch.object(stt_isci, "_kutuphane_yukle", return_value=sahte_lib), \
                    mock.patch("subprocess.Popen", return_value=sahte_proc) as m_popen:
                with self.assertRaisesRegex(RuntimeError, "ffmpeg hatası"):
                    stt_isci.coz_dosya("/x/libtinyasr.so", "/x/tr-az.tzf", "/x/vad.onnx", "tr", 1, str(ses_dosya),
                                       ffmpeg_yolu="/usr/bin/ffmpeg")
                # '-' ile başlayan dosya adı mutlak yol olarak verilir
                ffmpeg_cmd = m_popen.call_args[0][0]
                i_idx = ffmpeg_cmd.index("-i")
                self.assertTrue(os.path.isabs(ffmpeg_cmd[i_idx + 1]))
            sahte_lib.tinyasr_file_free.assert_called_once_with(456)
            sahte_lib.tinyasr_free.assert_called_once_with(123)

    def test_cok_hata_yazan_ffmpeg_kilitlemez(self):
        with tempfile.TemporaryDirectory() as tmp:
            sahte = Path(tmp) / "ffmpeg"
            sahte.write_text("#!/bin/sh\nhead -c 1000000 /dev/zero | tr '\\0' x >&2\necho >&2\necho son satir >&2\nexit 1\n")
            sahte.chmod(0o755)
            kod = ("import sys; sys.path.insert(0, sys.argv[1])\nfrom unittest import mock\nfrom ses import stt_isci as i\n"
                   "i._kutuphane_yukle = lambda y: mock.MagicMock()\n"
                   "i.coz_dosya('l', 'm', 'v', 'tr', 1, sys.argv[2], ffmpeg_yolu=sys.argv[2])")
            r = subprocess.run([sys.executable, "-c", kod, str(PAKET), str(sahte)], capture_output=True, text=True,
                               timeout=20)
            self.assertIn("ffmpeg hatası: son satir", r.stderr)


@unittest.skipUnless(os.environ.get("SES_STT_CANLI") == "1", "yalnız SES_STT_CANLI=1 ile çalışır")
class CanliSttTesti(unittest.TestCase):
    def test_canli_durum_ve_bos_ses(self):
        import wave
        with tempfile.TemporaryDirectory() as tmp:
            wav = Path(tmp) / "sessiz.wav"
            with wave.open(str(wav), "wb") as w:
                w.setnchannels(1)
                w.setsampwidth(2)
                w.setframerate(16000)
                w.writeframes(b"\x00\x00" * 8000)
            sonuc = stt.stt_coz(str(wav), dil="tr", is_parcacigi=1)
            self.assertEqual(sonuc["language"], "tr")
            self.assertEqual(sonuc["text"], "")


if __name__ == "__main__":
    unittest.main()
