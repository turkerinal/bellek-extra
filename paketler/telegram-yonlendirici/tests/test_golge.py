"""Sessiz gölge STT, ses arşivi ve ses.model testleri (gerçek model, Telegram ve systemd yok)."""

from __future__ import annotations

import hashlib
import json
import os
import stat
import sys
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

import gecici
from test_denetim import Ortam
import test_ses
from test_yonlendirici import SahteOC

from yonlendirici import golge as GOLGE
from yonlendirici import ses as SES
from yonlendirici import ses_arsivi as ARSIV


def _sarma_cikti(metin: str | None = "Testleri çalıştır.", *, rc: int = 0, duration: float = 2.0,
                 sure_sn: float = 0.42, tepe_rss_mb: float | None = 128.4, stderr: str = "",
                 cok_satirli: bool = True) -> str:
    if rc == 0 and metin is not None:
        ic = json.dumps({"text": metin, "duration": duration}, ensure_ascii=False,
                        indent=2 if cok_satirli else None)
    else:
        ic = ""
    return json.dumps({
        "rc": rc,
        "stdout": ic,
        "stderr": stderr,
        "sure_sn": sure_sn,
        "tepe_rss_mb": tepe_rss_mb,
    }, ensure_ascii=False)


def _dizin_satirlari(dizin: Path) -> list[dict]:
    yol = dizin / ARSIV.DIZIN_DOSYASI
    if not yol.is_file():
        return []
    out = []
    for s in yol.read_text(encoding="utf-8").splitlines():
        if s.strip():
            out.append(json.loads(s))
    return out


def _bekle(kosul, sure: float = 5.0):
    son = time.time() + sure
    while time.time() < son:
        v = kosul()
        if v:
            return v
        time.sleep(0.02)
    raise AssertionError("beklenen durum zamanında oluşmadı")


class AyarVeKomutTest(unittest.TestCase):
    def test_golge_ayari_kapali_ve_varsayilanlar(self):
        self.assertIsNone(GOLGE.golge_ayari({}))
        self.assertIsNone(GOLGE.golge_ayari({"ses": {}}))
        self.assertIsNone(GOLGE.golge_ayari({"ses": {"golge": False}}))
        self.assertIsNone(GOLGE.golge_ayari({"ses": {"golge": {"acik": False}}}))
        self.assertIsNone(GOLGE.golge_ayari({"ses": "bozuk"}))

        with mock.patch("shutil.which", return_value="/usr/bin/ses"):
            g = GOLGE.golge_ayari({"ses": {"golge": {}}})
        self.assertTrue(g["acik"])
        self.assertEqual(g["ses_komutu"], "/usr/bin/ses")
        self.assertEqual(g["zaman_asimi_sn"], 15)
        self.assertEqual(g["bellek_siniri"], "2G")
        self.assertTrue(g["systemd_run"])

        # PATH'te ses yoksa ~/.local/bin/ses
        with mock.patch("shutil.which", return_value=None):
            g2 = GOLGE.golge_ayari({"ses": {"golge": True}})
        self.assertTrue(g2["ses_komutu"].endswith("/.local/bin/ses"))

    def test_eski_anahtarlar_sessizce_yok_sayilir(self):
        g = GOLGE.golge_ayari({"ses": {"golge": {
            "python": "/eski/py",
            "model_dizini": "/eski/m",
            "vad_model": "/eski/v.onnx",
            "azami_parca_sn": 30,
            "gunluk": "/eski/golge.jsonl",
            "ses_komutu": "/ozel/ses",
            "zaman_asimi_sn": 20,
        }}})
        self.assertEqual(set(g), {"acik", "ses_komutu", "zaman_asimi_sn", "bellek_siniri", "systemd_run"})
        self.assertEqual(g["ses_komutu"], "/ozel/ses")
        self.assertEqual(g["zaman_asimi_sn"], 20)

    def test_komut_systemd_run_sinirlari_korunur(self):
        g = GOLGE.golge_ayari({"ses": {"golge": {"ses_komutu": "/ozel/ses", "zaman_asimi_sn": 15, "bellek_siniri": "2G"}}})
        cmd = GOLGE.golge_komutu(g, "/yol/ses.ogg", systemd_var=True)
        self.assertEqual(cmd[:6], ["systemd-run", "--user", "--quiet", "--wait", "--pipe", "--collect"])
        self.assertIn("MemoryMax=2G", cmd)
        self.assertIn("RuntimeMaxSec=20", cmd)
        self.assertIn("Nice=10", cmd)
        self.assertIn("CPUWeight=20", cmd)
        self.assertEqual(cmd[-6:], ["--", "/ozel/ses", "stt", "coz", "--json", "/yol/ses.ogg"])

        duz = GOLGE.golge_komutu(g, "/yol/ses.ogg", systemd_var=False)
        self.assertEqual(duz[0], sys.executable)
        self.assertEqual(duz[1], "-I")
        self.assertEqual(duz[2], str(GOLGE.GOLGE_ISCI))
        self.assertEqual(duz[-6:], ["--", "/ozel/ses", "stt", "coz", "--json", "/yol/ses.ogg"])

    def test_arsiv_ve_model_ayari(self):
        self.assertIsNone(ARSIV.arsiv_ayari({}))
        self.assertIsNone(ARSIV.arsiv_ayari({"ses": {"arsiv": False}}))
        self.assertIsNone(ARSIV.arsiv_ayari({"ses": {"arsiv": {"acik": False}}}))
        a = ARSIV.arsiv_ayari({"ses": {"arsiv": {}}})
        self.assertEqual(a, {"acik": True, "dizin": "~/.local/share/ses-arsivi"})

        notlar = []
        for bos in ({}, {"ses": {}}, {"ses": {"model": ""}}, {"ses": "bozuk"}, None):
            self.assertEqual(GOLGE.ses_modeli(bos), "tinyasr")
        self.assertEqual(GOLGE.ses_modeli({"ses": {"model": "whisper"}}), "whisper")
        self.assertEqual(GOLGE.ses_modeli({"ses": {"model": "tinyasr"}}), "tinyasr")
        self.assertEqual(GOLGE.ses_modeli({"ses": {"model": "bilinmeyen"}}, gunluk=lambda *x: notlar.append(x)), "tinyasr")
        self.assertTrue(any("tanınmayan" in str(n) for n in notlar))


class GolgeIsciVeAltSurecTest(unittest.TestCase):
    def test_golge_isci_gercek_surec_olcer(self):
        with gecici.Klasor() as td:
            sahte_ses = Path(td) / "ses"
            sahte_ses.write_text(
                f"#!{sys.executable}\n"
                "import json, sys\n"
                "print(json.dumps({'text': 'Merhaba dünya', 'duration': 1.5}, indent=2))\n",
                encoding="utf-8",
            )
            os.chmod(sahte_ses, 0o700)
            g = GOLGE.golge_ayari({"ses": {"golge": {"ses_komutu": str(sahte_ses), "systemd_run": False}}})
            res = GOLGE.tinyasr_coz(Path(td) / "ornek.ogg", g, systemd_var=False)
            self.assertEqual(res["cikis"], 0)
            self.assertEqual(res["metin"], "Merhaba dünya")
            self.assertEqual(res["sure_sn"], 1.5)
            self.assertIsInstance(res["sn"], float)
            self.assertIsInstance(res["tepe_mb"], float)
            self.assertGreater(res["tepe_mb"], 0)
            self.assertIsNone(res["hata"])

    def test_golge_isci_olmayan_komut_127(self):
        g = GOLGE.golge_ayari({"ses": {"golge": {"ses_komutu": "/olmayan/ses-komutu", "systemd_run": False}}})
        res = GOLGE.tinyasr_coz("/yol/ses.ogg", g, systemd_var=False)
        self.assertEqual(res["cikis"], 127)
        self.assertIsNone(res["metin"])
        self.assertTrue(res["hata"])

    def test_alt_surec_zaman_asimi_oldurur(self):
        bas = time.monotonic()
        with self.assertRaises(TimeoutError):
            GOLGE.alt_surec_calistir([sys.executable, "-c", "import time; time.sleep(30)"], 0.4)
        self.assertLess(time.monotonic() - bas, 4.0)


class PinVeYasakDizinTest(unittest.TestCase):
    def test_pin_ve_kod_kurallari(self):
        engellenen = [
            "1234",
            "1 2 3 4",
            "onay kodu 4829",
            "PIN 998877",
            "kodu 12-34 olarak gir",
            "numara 1.2.3.4",
            "şifrem 4829",
            "bir iki üç",
            "dört, beş, altı, yedi",
            "sıfır dokuz sekiz",
            "ÜÇ DÖRT BEŞ",
            "20 26 kodu",
        ]
        for s in engellenen:
            self.assertTrue(ARSIV.kod_iceriyor(s), f"engellenmeliydi: {s!r}")

        serbest = [
            "Testleri çalıştır.",
            "2026 yılında toplantı var",
            "1999 tarihli raporu aç",
            "bir iki dakika bekle",
            "üç yüz beş lira",
            "3 dosya değişti",
            "",
        ]
        for s in serbest:
            self.assertFalse(ARSIV.kod_iceriyor(s), f"serbest olmalıydı: {s!r}")

    def test_yasak_dizinler_reddedilir(self):
        with gecici.Klasor() as td:
            ev = Path(td) / "ev"
            ev.mkdir()
            git_depo = Path(td) / "proje"
            (git_depo / ".git").mkdir(parents=True)
            git_alt = git_depo / "sesler"

            with mock.patch.dict(os.environ, {
                "HOME": str(ev),
                "XDG_CONFIG_HOME": str(ev / ".config"),
                "XDG_STATE_HOME": str(ev / ".local/state"),
                "XDG_DATA_HOME": str(ev / ".local/share"),
            }):
                # /tmp (varsayılan _TMP_KOK ile)
                self.assertIsNotNone(ARSIV.yasak_dizin_nedeni("/tmp/ses-arsivi"))
                # Diğer yasak dizinler (_TMP_KOK'u dışlayarak her kuralı ayrı doğrula)
                with mock.patch.object(ARSIV, "_TMP_KOK", Path("/__yasak_tmp_yok__")):
                    self.assertIn(".local/share/telegram-yonlendirici",
                                  ARSIV.yasak_dizin_nedeni(ev / ".local/share/telegram-yonlendirici/arsiv"))
                    self.assertIn(".local/state", ARSIV.yasak_dizin_nedeni(ev / ".local/state/arsiv"))
                    self.assertIn(".config", ARSIV.yasak_dizin_nedeni(ev / ".config/arsiv"))
                    self.assertIn("git deposu", ARSIV.yasak_dizin_nedeni(git_alt))
                    # Güvenli dizin kabul edilir
                    self.assertIsNone(ARSIV.yasak_dizin_nedeni(ev / ".local/share/ses-arsivi"))

                    # Yasak dizine kayıt yapılmaz, uyarı günlüğe yazılır
                    notlar = []
                    sonuc = ARSIV.arsive_kaydet(
                        {"ses": {"arsiv": {"acik": True, "dizin": str(ev / ".config/arsiv")}}},
                        b"OggS-veri", model_adi="whisper-turbo", metin="merhaba", sn=1.0,
                        gunluk=lambda *a: notlar.append(a),
                    )
                    self.assertIsNone(sonuc)
                    self.assertFalse((ev / ".config/arsiv").exists())
                    self.assertTrue(any("yasak" in str(n) for n in notlar))


class ArsivBirimTest(unittest.TestCase):
    def setUp(self):
        self.tmp = gecici.Klasor()
        self.arsiv_dizin = Path(self.tmp.name) / "arsiv"
        self.tmp_yama = mock.patch.object(ARSIV, "_TMP_KOK", Path("/__test_tmp_yok__"))
        self.tmp_yama.start()

    def tearDown(self):
        self.tmp_yama.stop()
        self.tmp.cleanup()

    def test_izinler_tekrar_maskele_ek_alan_ve_bozuk_satir(self):
        ayar = {"ses": {"arsiv": {"acik": True, "dizin": str(self.arsiv_dizin)}}}
        veri = b"OggS-ozgun-ses-baytlari"
        gizli = "adres https://kullanici:gizliparola@example.com/v1"
        r1 = ARSIV.arsive_kaydet(
            ayar, veri, model_adi="whisper-turbo", metin=gizli, sn=1.2345, tepe_mb=None, cikis=0,
            ses_obj={"file_unique_id": "uid-1", "mime_type": "audio/ogg", "duration": 3},
            mid=42, tarih=1735689600, sure_sn=2.8, ses_turu="voice",
        )
        self.assertIsNotNone(r1)
        self.assertTrue(r1["yeni"])
        self.assertEqual(stat.S_IMODE(self.arsiv_dizin.stat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE(r1["dosya"].stat().st_mode), 0o600)
        dizin_yol = self.arsiv_dizin / ARSIV.DIZIN_DOSYASI
        self.assertEqual(stat.S_IMODE(dizin_yol.stat().st_mode), 0o600)

        satirlar = _dizin_satirlari(self.arsiv_dizin)
        self.assertEqual(len(satirlar), 1)
        k = satirlar[0]
        self.assertRegex(k["dosya"], r"^\d{4}-\d\d-\d\dT\d{6}_[0-9a-f]{12}\.ogg$")
        self.assertRegex(k["tarih"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d[+-]\d\d:\d\d$")
        self.assertEqual(k["bayt"], len(veri))
        self.assertEqual(k["sha256"], hashlib.sha256(veri).hexdigest())
        self.assertEqual(k["file_unique_id"], "uid-1")
        self.assertEqual(k["ileti_no"], 42)
        self.assertNotIn("gizliparola", k["metinler"]["whisper-turbo"]["metin"])
        self.assertIsNone(k["metinler"]["whisper-turbo"]["tepe_mb"])
        self.assertEqual(k["metinler"]["whisper-turbo"]["cikis"], 0)

        # Bilinmeyen ek alan ve bozuk satır ekle, sonra tinyasr sonucu ekle → ikisi de korunur
        k["degerlendirme"] = "kusursuz"
        dizin_yol.write_text("{bozuk json satiri\n" + json.dumps(k, ensure_ascii=False) + "\n", encoding="utf-8")
        ok = ARSIV.arsiv_metin_ekle(
            self.arsiv_dizin, r1["sha256"], "tinyasr",
            metin="Merhaba", sn=0.35, tepe_mb=120.2, cikis=0,
        )
        self.assertTrue(ok)
        ham = dizin_yol.read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(ham), 2)
        self.assertEqual(ham[0], "{bozuk json satiri")
        guncel = json.loads(ham[1])
        self.assertEqual(guncel["degerlendirme"], "kusursuz")
        self.assertEqual(guncel["metinler"]["tinyasr"]["metin"], "Merhaba")
        self.assertEqual(guncel["metinler"]["tinyasr"]["tepe_mb"], 120.2)

        # Aynı sha256 ve aynı file_unique_id tekrar yazılmaz
        r_dup1 = ARSIV.arsive_kaydet(
            ayar, veri, model_adi="whisper-turbo", metin="farklı", sn=1.0,
            ses_obj={"file_unique_id": "uid-baska"}, mid=43,
        )
        self.assertFalse(r_dup1["yeni"])
        r_dup2 = ARSIV.arsive_kaydet(
            ayar, b"baska-baytlar", model_adi="whisper-turbo", metin="farklı", sn=1.0,
            ses_obj={"file_unique_id": "uid-1"}, mid=44,
        )
        self.assertFalse(r_dup2["yeni"])
        self.assertEqual(len(dizin_yol.read_text(encoding="utf-8").splitlines()), 2)

    def test_uzantilar_voice_audio_video_note(self):
        ayar = {"ses": {"arsiv": {"acik": True, "dizin": str(self.arsiv_dizin)}}}
        r_mp3 = ARSIV.arsive_kaydet(
            ayar, b"mp3-bayt", model_adi="whisper-turbo", metin="ses dosyası", sn=1.0,
            ses_obj={"file_name": "kayit.MP3", "mime_type": "audio/mpeg"}, ses_turu="audio",
        )
        r_vid = ARSIV.arsive_kaydet(
            ayar, b"mp4-bayt", model_adi="whisper-turbo", metin="görüntülü ileti", sn=1.0,
            ses_obj={}, ses_turu="video_note",
        )
        self.assertTrue(r_mp3["dosya"].name.endswith(".mp3"))
        self.assertTrue(r_vid["dosya"].name.endswith(".mp4"))


class GolgeKuyrukTest(unittest.TestCase):
    def test_tek_kilit_ve_kuyruk_en_cok_uc(self):
        kuyruk = GOLGE.GolgeKuyrugu(sinir=3)
        g = GOLGE.golge_ayari({"ses": {"golge": {"ses_komutu": "/sahte/ses", "systemd_run": False}}})
        ilk_basladi = threading.Event()
        serbest = threading.Event()
        aktif = 0
        en_cok_aktif = 0
        tamamlanan = 0
        k = threading.Lock()

        def calistir(cmd, sure, dur=None):
            nonlocal aktif, en_cok_aktif, tamamlanan
            with k:
                aktif += 1
                en_cok_aktif = max(en_cok_aktif, aktif)
            ilk_basladi.set()
            serbest.wait(5)
            with k:
                aktif -= 1
                tamamlanan += 1
            return 0, _sarma_cikti("tamam"), ""

        notlar = []
        ev0 = kuyruk.ekle(g, b"0", calistir=calistir, gunluk=lambda *a: notlar.append(a))
        self.assertTrue(ilk_basladi.wait(5))
        # 1 çalışıyor + 3 kuyrukta kabul edilir
        ev1 = kuyruk.ekle(g, b"1", calistir=calistir, gunluk=lambda *a: notlar.append(a))
        ev2 = kuyruk.ekle(g, b"2", calistir=calistir, gunluk=lambda *a: notlar.append(a))
        ev3 = kuyruk.ekle(g, b"3", calistir=calistir, gunluk=lambda *a: notlar.append(a))
        self.assertTrue(all(e is not None for e in (ev0, ev1, ev2, ev3)))
        # 5. iş atlanır
        ev4 = kuyruk.ekle(g, b"4", calistir=calistir, gunluk=lambda *a: notlar.append(a))
        self.assertIsNone(ev4)
        self.assertTrue(any("atlandı" in " ".join(map(str, n)) for n in notlar))

        serbest.set()
        for e in (ev0, ev1, ev2, ev3):
            self.assertTrue(e.wait(5))
        self.assertEqual(en_cok_aktif, 1)
        self.assertEqual(tamamlanan, 4)


class BotUctanUcaSesTest(Ortam):
    """Gerçek Bot._ses_isle üzerinden uçtan uca gölge, arşiv, PIN, 1 GB ve ses.model testleri."""
    oc_sinifi = SahteOC
    setUp = test_ses.BotSesAkisiTest.setUp
    _kancala = test_ses.BotSesAkisiTest._kancala
    bekle_hepsi = test_ses.BotSesAkisiTest.bekle_hepsi
    ses_guncelleme = test_ses.BotSesAkisiTest.ses_guncelleme

    def _arsiv_hazirla(self, **ek):
        self.arsiv_dizin = Path(self.tmp.name) / "ses_arsivi"
        self.ayar["ses"] = {"model": "whisper", "arsiv": {"acik": True, "dizin": str(self.arsiv_dizin)}, **ek}
        self._tmp_yama = mock.patch.object(ARSIV, "_TMP_KOK", Path("/__test_tmp_yok__"))
        self._tmp_yama.start()
        self.addCleanup(self._tmp_yama.stop)

    def _yeni_kuyruk(self):
        k = GOLGE.GolgeKuyrugu(sinir=3)
        p = mock.patch.object(GOLGE, "_KUYRUK", k)
        p.start()
        self.addCleanup(p.stop)
        return k

    def test_kapaliyken_ek_is_ve_ek_ileti_yok(self):
        self.assertEqual(self.ayar["ses"], {"model": "whisper"})
        with mock.patch.object(GOLGE, "tinyasr_coz") as ta, mock.patch.object(ARSIV, "arsive_kaydet") as ar:
            self.bot.isle(self.ses_guncelleme(uid=1, mid=10))
            self.bekle_hepsi()
        ta.assert_not_called()
        ar.assert_not_called()
        metinler = [g["metin"] for g in self.tg.giden]
        self.assertIn("🎤 testleri çalıştır", metinler)
        self.assertTrue(all(g.get("dugmeler") is None for g in self.tg.giden))

    def test_golge_yaniti_geciktirmez_ve_whisper_sonrasi_kosar(self):
        self._arsiv_hazirla(golge={"acik": True, "ses_komutu": "/sahte/ses", "systemd_run": False})
        self._yeni_kuyruk()
        sira = []
        golge_serbest = threading.Event()
        golge_basladi = threading.Event()

        eski_stt = self.bot.stt_coz
        def yavas_whisper(dosya):
            sira.append("whisper_bas")
            r = eski_stt(dosya)
            sira.append("whisper_son")
            return r
        self.bot.stt_coz = yavas_whisper

        def yavas_golge(cmd, sure, dur=None):
            sira.append("golge_bas")
            golge_basladi.set()
            golge_serbest.wait(5)
            return 0, _sarma_cikti("Testleri çalıştır.", sure_sn=0.25, tepe_rss_mb=110.5), ""

        with mock.patch.object(GOLGE, "alt_surec_calistir", side_effect=yavas_golge):
            bas = time.monotonic()
            self.bot.isle(self.ses_guncelleme(uid=1, mid=10))
            self.bekle_hepsi()
            gecen = time.monotonic() - bas
            # Ana yol gölgeyi beklemeden bitti!
            self.assertLess(gecen, 2.0)
            self.assertTrue(golge_basladi.wait(5))
            self.assertEqual(sira[:3], ["whisper_bas", "whisper_son", "golge_bas"])
            self.assertIn("🎤 testleri çalıştır", [g["metin"] for g in self.tg.giden])
            golge_serbest.set()
            satirlar = _bekle(lambda: [s for s in _dizin_satirlari(self.arsiv_dizin) if "tinyasr" in s["metinler"]])

        self.assertEqual(satirlar[0]["metinler"]["whisper-turbo"]["metin"], "testleri çalıştır")
        self.assertEqual(satirlar[0]["metinler"]["tinyasr"]["metin"], "Testleri çalıştır.")
        self.assertEqual(satirlar[0]["metinler"]["tinyasr"]["tepe_mb"], 110.5)
        # Ek Telegram iletisi veya düğmesi yok
        self.assertTrue(all(g.get("dugmeler") is None for g in self.tg.giden))
        self.assertEqual(sum(1 for g in self.tg.giden if g["metin"].startswith("🎤")), 1)

    def test_golge_kapaliyken_arsiv_calisir(self):
        self._arsiv_hazirla(golge={"acik": False})
        with mock.patch.object(GOLGE, "tinyasr_coz") as ta:
            self.bot.isle(self.ses_guncelleme(uid=1, mid=10))
            self.bekle_hepsi()
        ta.assert_not_called()
        satirlar = _dizin_satirlari(self.arsiv_dizin)
        self.assertEqual(len(satirlar), 1)
        self.assertIn("whisper-turbo", satirlar[0]["metinler"])
        self.assertNotIn("tinyasr", satirlar[0]["metinler"])

    def test_pin_whisperda_ve_tinyasrda_arsive_girmez_veya_silinir(self):
        self._arsiv_hazirla(golge={"acik": True, "ses_komutu": "/sahte/ses", "systemd_run": False})
        self._yeni_kuyruk()

        # 1) Whisper metninde PIN → arşivlenmez
        self.bot.stt_coz = lambda d: {"text": "onay kodu 4829", "duration": 1.0}
        with mock.patch.object(GOLGE, "alt_surec_calistir") as cal:
            self.bot.isle(self.ses_guncelleme(uid=1, mid=10))
            self.bekle_hepsi()
        cal.assert_not_called()
        self.assertEqual(_dizin_satirlari(self.arsiv_dizin), [])

        # 2) Whisper hata verirse → arşivlenmez
        self.bot.stt_coz = mock.Mock(side_effect=SES.SesHatasi("çöktü"))
        self.bot.isle(self.ses_guncelleme(uid=2, mid=11))
        self.bekle_hepsi()
        self.assertEqual(_dizin_satirlari(self.arsiv_dizin), [])

        # 3) Uzak onay kodu beklenirken gelen ses → normal metin olsa bile arşivlenmez
        self.bot.stt_coz = lambda d: {"text": "tamam devam et", "duration": 1.0}
        self.bot.uzak_onay.kod_bekleyen["istek1"] = {"id": "istek1", "sohbet": self.bot.chat, "bitis": time.time() + 60}
        self.bot.isle(self.ses_guncelleme(uid=3, mid=12))
        self.bekle_hepsi()
        self.bot.uzak_onay.kod_bekleyen.clear()
        self.assertEqual(_dizin_satirlari(self.arsiv_dizin), [])

        # 4) Whisper temiz, arşivlendi; sonra TinyASR PIN buldu → kayıt ve ses dosyası silinir!
        silindi = threading.Event()
        eski_sil = ARSIV.arsiv_sil

        def izle_sil(*a, **kw):
            r = eski_sil(*a, **kw)
            silindi.set()
            return r

        with mock.patch.object(GOLGE, "alt_surec_calistir",
                               return_value=(0, _sarma_cikti("bir iki üç dört"), "")), \
                mock.patch.object(ARSIV, "arsiv_sil", side_effect=izle_sil):
            self.bot.isle(self.ses_guncelleme(uid=4, mid=13))
            self.bekle_hepsi()
            self.assertTrue(silindi.wait(5))

        self.assertEqual(_dizin_satirlari(self.arsiv_dizin), [])
        ses_dosyalari = [p for p in self.arsiv_dizin.iterdir() if p.suffix == ".ogg"]
        self.assertEqual(ses_dosyalari, [])

    def test_bir_gb_haberi_yalniz_bir_kez_gider_ve_silmez(self):
        self._arsiv_hazirla()
        with mock.patch.object(ARSIV, "BOYUT_UYARI_BAYT", 5):
            # İlk ses → 1 GB eşiği aşılır, bir kez haber gider
            self.bot.isle(self.ses_guncelleme(uid=1, mid=10))
            self.bekle_hepsi()
            # İkinci farklı ses → haber tekrar gitmez, hiçbir dosya silinmez
            self.tg.dosya_bayt = b"OggS-ikinci-farkli-ses-dosyasi"
            u2 = self.ses_guncelleme(uid=2, mid=11)
            u2["message"]["voice"]["file_unique_id"] = "uniq-2"
            self.bot.isle(u2)
            self.bekle_hepsi()

        uyarilar = [g["metin"] for g in self.tg.giden if "1 GB" in g["metin"]]
        self.assertEqual(len(uyarilar), 1)
        self.assertEqual(len(_dizin_satirlari(self.arsiv_dizin)), 2)
        self.assertTrue((self.arsiv_dizin / ARSIV.BOYUT_UYARI_DOSYASI).is_file())

    def test_ayar_yoksa_tinyasr_cozer_whisper_acilmaz(self):
        del self.ayar["ses"]
        whisper = self.bot.stt_coz = mock.Mock(side_effect=AssertionError("whisper açılmamalı"))
        with mock.patch.object(GOLGE, "varsayilan_ses_komutu", return_value="/sahte/ses"), \
                mock.patch.object(GOLGE, "alt_surec_calistir",
                                  return_value=(0, _sarma_cikti("yarın toplantı var"), "")) as calistir:
            self.bot.isle(self.ses_guncelleme(uid=1, mid=10))
            self.bekle_hepsi()
        whisper.assert_not_called()
        self.assertEqual(calistir.call_count, 1)
        self.assertEqual(calistir.call_args[0][0][-6:-1], ["--", "/sahte/ses", "stt", "coz", "--json"])
        self.assertIn("🎤 yarın toplantı var", [g["metin"] for g in self.tg.giden])

    def test_tinyasr_kurulu_degilse_ileti_whisperla_cozulur(self):
        del self.ayar["ses"]
        with mock.patch.object(GOLGE, "varsayilan_ses_komutu", return_value="/yok/ses"), \
                mock.patch("shutil.which", return_value=None):
            self.bot.isle(self.ses_guncelleme(uid=1, mid=10))
            self.bekle_hepsi()
        self.assertIn("🎤 testleri çalıştır", [g["metin"] for g in self.tg.giden])

    def test_tinyasr_metnindeki_kod_arsive_girmez(self):
        self._arsiv_hazirla(model="tinyasr")
        with mock.patch.object(GOLGE, "alt_surec_calistir", return_value=(0, _sarma_cikti("onay kodu 4829"), "")):
            self.bot.isle(self.ses_guncelleme(uid=1, mid=10))
            self.bekle_hepsi()
        self.assertEqual(_dizin_satirlari(self.arsiv_dizin), [])

    def test_ses_model_tinyasr_ve_geri_dusus(self):
        self._arsiv_hazirla(model="tinyasr", golge={"acik": True, "ses_komutu": "/sahte/ses", "systemd_run": False})
        whisper_mock = mock.Mock(return_value={"text": "whisper yedek", "duration": 1.5})
        self.bot.stt_coz = whisper_mock

        # 1) TinyASR başarılı → whisper hiç koşmaz, gölge durur, arşiv sürer
        with mock.patch.object(GOLGE, "alt_surec_calistir",
                               return_value=(0, _sarma_cikti("tinyasr metni", duration=2.2, tepe_rss_mb=95.0), "")):
            self.bot.isle(self.ses_guncelleme(uid=1, mid=10))
            self.bekle_hepsi()

        whisper_mock.assert_not_called()
        self.assertIn("🎤 tinyasr metni", [g["metin"] for g in self.tg.giden])
        satirlar = _dizin_satirlari(self.arsiv_dizin)
        self.assertEqual(len(satirlar), 1)
        self.assertEqual(list(satirlar[0]["metinler"]), ["tinyasr"])
        self.assertEqual(satirlar[0]["metinler"]["tinyasr"]["tepe_mb"], 95.0)

        # 2) TinyASR çökerse / kurulu değilse → o iletide whisper'a düşer
        self.tg.dosya_bayt = b"OggS-ikinci-ses"
        u2 = self.ses_guncelleme(uid=2, mid=11)
        u2["message"]["voice"]["file_unique_id"] = "uniq-2"
        with mock.patch.object(GOLGE, "alt_surec_calistir",
                               return_value=(0, _sarma_cikti(None, rc=127, stderr="bulunamadı"), "")):
            self.bot.isle(u2)
            self.bekle_hepsi()

        whisper_mock.assert_called_once()
        self.assertIn("🎤 whisper yedek", [g["metin"] for g in self.tg.giden])
        satirlar = _dizin_satirlari(self.arsiv_dizin)
        self.assertEqual(len(satirlar), 2)
        self.assertEqual(satirlar[1]["metinler"]["whisper-turbo"]["metin"], "whisper yedek")
        self.assertEqual(satirlar[1]["metinler"]["tinyasr"]["cikis"], 127)
        # Hiçbir ek Telegram düğmesi yok
        self.assertTrue(all(g.get("dugmeler") is None for g in self.tg.giden))

    def test_kuyruk_dolunca_golge_atlandi_ama_ses_yine_arsivlenir(self):
        self._arsiv_hazirla(golge={"acik": True, "ses_komutu": "/sahte/ses", "systemd_run": False})
        self._yeni_kuyruk()
        ilk_basladi = threading.Event()
        serbest = threading.Event()
        notlar = []

        def yavas(cmd, sure, dur=None):
            ilk_basladi.set()
            serbest.wait(5)
            return 0, _sarma_cikti("ok"), ""

        with mock.patch.object(GOLGE, "alt_surec_calistir", side_effect=yavas), \
                mock.patch("yonlendirici.bot.gunluk", side_effect=lambda *a: notlar.append(" ".join(map(str, a)))):
            for i in range(5):
                self.tg.dosya_bayt = f"OggS-ses-icerik-{i}".encode()
                u = self.ses_guncelleme(uid=i + 1, mid=20 + i)
                u["message"]["voice"]["file_unique_id"] = f"uniq-k-{i}"
                self.bot.isle(u)
                self.bekle_hepsi()
                if i == 0:
                    self.assertTrue(ilk_basladi.wait(5))
            serbest.set()
            _bekle(lambda: sum(1 for s in _dizin_satirlari(self.arsiv_dizin) if "tinyasr" in s["metinler"]) == 4)

        satirlar = _dizin_satirlari(self.arsiv_dizin)
        self.assertEqual(len(satirlar), 5)
        self.assertTrue(any("atlandı" in n for n in notlar))


class KodDenetimiHataTesti(unittest.TestCase):
    def test_denetim_hatasinda_ses_saklanmaz(self):
        from yonlendirici import ses_arsivi
        self.assertTrue(ses_arsivi.uzak_onay_kod_bekliyor(object(), 1))
        self.assertFalse(ses_arsivi.uzak_onay_kod_bekliyor(None, 1))


if __name__ == "__main__":
    unittest.main()
