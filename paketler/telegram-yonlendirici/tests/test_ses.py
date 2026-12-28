"""Çift yönlü sesli mesaj testleri (STT + TTS + multipart + durum kalıcılığı; ağ ve gerçek model yok)."""

import io
import json
import os
import stat
import sys
import tempfile
import threading
import time
import types
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

from test_denetim import Ortam, SessizOC
from test_yonlendirici import SahteOC, SahteTG, ayar, oturum

from yonlendirici import asistan_cli as C
from yonlendirici import ayar as A
from yonlendirici import ses as SES
from yonlendirici import stt_isci
from yonlendirici.bot import SES_NOTU, YARDIM_KONULARI, Bot
from yonlendirici.telegram import DOSYA_AZAMI_BAYT, DosyaCokBuyuk, Telegram, TelegramHata, multipart_kodla


class SahteYanit:
    """urllib opener için küçük context manager yanıtı."""

    def __init__(self, veri: bytes, status: int = 200, headers: dict | None = None):
        self._buf = io.BytesIO(veri)
        self.status = status
        self.headers = headers or {}

    def read(self, n: int = -1) -> bytes:
        return self._buf.read(n)

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class SahteSesTG(SahteTG):
    def __init__(self):
        super().__init__()
        self.eylemler = []
        self.indirilen = []
        self.sesler = []
        self.dosya_bayt = b"OggS-sahte-ses-verisi"
        self.indirme_hatasi = None
        self.ses_hatasi = None
        self._kilit = threading.Lock()

    def gonder(self, chat_id, metin, yanitla=None, dugmeler=None):
        with self._kilit:
            return super().gonder(chat_id, metin, yanitla=yanitla, dugmeler=dugmeler)

    def eylem(self, chat_id, ad="typing"):
        with self._kilit:
            self.eylemler.append((chat_id, ad))

    def yaziyor(self, chat_id):
        self.eylem(chat_id, "typing")

    def dugme_kaldir(self, chat_id, mesaj_id):
        pass

    def dosya_indir(self, file_id, hedef, azami_bayt=DOSYA_AZAMI_BAYT, zaman_asimi=60):
        with self._kilit:
            self.indirilen.append((file_id, Path(hedef), azami_bayt))
        if self.indirme_hatasi is not None:
            raise self.indirme_hatasi
        if len(self.dosya_bayt) > azami_bayt:
            raise DosyaCokBuyuk("dosya 20 MB sınırını aşıyor", kod=413)
        Path(hedef).write_bytes(self.dosya_bayt)
        return Path(hedef)

    def ses_gonder(self, chat_id, ogg, yanitla=None, sure=None, dosya_adi="yanit.ogg"):
        if self.ses_hatasi is not None:
            raise self.ses_hatasi
        with self._kilit:
            self.n += 1
            mid = self.n
            self.sesler.append({"chat": chat_id, "ogg": ogg, "yanitla": yanitla, "sure": sure,
                                "dosya_adi": dosya_adi, "id": mid})
            return mid


class MultipartVeTelegramSesTest(unittest.TestCase):
    def test_multipart_bicimi_ve_ikili_veri(self):
        ogg = b"OggS\x00\x02\x00\xff\xfe\r\n--sahte\r\n"
        govde, tur = multipart_kodla(
            {"chat_id": "42", "reply_parameters": '{"message_id": 5}'},
            {"voice": ('yanit"1\r\n.ogg', ogg, "audio/ogg")},
            sinir="SINIR123",
        )
        self.assertEqual(tur, "multipart/form-data; boundary=SINIR123")
        self.assertTrue(govde.startswith(b"--SINIR123\r\n"))
        self.assertTrue(govde.endswith(b"--SINIR123--\r\n"))
        self.assertIn(b'Content-Disposition: form-data; name="chat_id"\r\n\r\n42\r\n', govde)
        self.assertIn(b'Content-Disposition: form-data; name="reply_parameters"\r\n\r\n{"message_id": 5}\r\n', govde)
        # dosya adındaki tırnak ve satır sonu enjeksiyonu temizlenir
        self.assertIn(b'Content-Disposition: form-data; name="voice"; filename="yanit_1.ogg"\r\n'
                      b'Content-Type: audio/ogg\r\n\r\n' + ogg + b'\r\n', govde)

    def test_send_voice_retry_ve_token_gizliligi(self):
        token = "123456789:SUPER_GIZLI_TOKEN_XYZ"
        istekler = []

        def opener(req, timeout=30):
            istekler.append((req.full_url, req.get_header("Content-type"), req.data))
            if len(istekler) == 1:
                raise urllib.error.HTTPError(
                    req.full_url, 429, "Too Many Requests",
                    hdrs={"Retry-After": "0"},
                    fp=io.BytesIO(b'{"ok": false, "error_code": 429, "parameters": {"retry_after": 0}}'),
                )
            return SahteYanit(b'{"ok": true, "result": {"message_id": 777}}')

        tg = Telegram(token, opener=opener, uyku=lambda s: None)
        mid = tg.ses_gonder(42, b"OggS-veri", yanitla=9, sure=3)
        self.assertEqual(mid, 777)
        self.assertEqual(len(istekler), 2)
        self.assertTrue(istekler[0][0].endswith("/sendVoice"))
        self.assertIn("multipart/form-data; boundary=", istekler[0][1])
        self.assertIn(b"OggS-veri", istekler[0][2])
        self.assertIn(b'name="duration"\r\n\r\n3\r\n', istekler[0][2])

        # Ağ hatasında token hata mesajına sızmaz
        def bozuk(req, timeout=30):
            raise urllib.error.URLError(f"bağlanamadı: {req.full_url}")

        tg2 = Telegram(token, opener=bozuk, uyku=lambda s: None)
        with self.assertRaises(TelegramHata) as c:
            tg2.ses_gonder(42, b"OggS")
        self.assertNotIn(token, str(c.exception))

    def test_dosya_indir_ve_boyut_siniri_ve_token_gizliligi(self):
        token = "987654321:GIZLI_DOSYA_TOKENI"
        url_gecmisi = []

        def opener(req, timeout=30):
            url_gecmisi.append(req.full_url)
            if req.full_url.endswith("/getFile"):
                return SahteYanit(json.dumps({
                    "ok": True,
                    "result": {"file_id": "f1", "file_size": 10, "file_path": "voice/file_1.oga"},
                }).encode())
            if "/file/bot" in req.full_url:
                return SahteYanit(b"0123456789", headers={"Content-Length": "10"})
            raise AssertionError(req.full_url)

        tg = Telegram(token, opener=opener, uyku=lambda s: None)
        with tempfile.TemporaryDirectory() as td:
            hedef = Path(td) / "a.oga"
            tg.dosya_indir("f1", hedef, azami_bayt=100)
            self.assertEqual(hedef.read_bytes(), b"0123456789")
            self.assertEqual(stat.S_IMODE(hedef.stat().st_mode), 0o600)
            self.assertIn(f"/file/bot{token}/voice/file_1.oga", url_gecmisi[-1])

            # Akış sırasında sınır aşımı: yarım dosya silinir, DosyaCokBuyuk fırlatılır
            with self.assertRaises(DosyaCokBuyuk):
                tg.dosya_indir("f1", Path(td) / "buyuk.oga", azami_bayt=5)
            self.assertFalse((Path(td) / "buyuk.oga").exists())

        # getFile file_size eksik ama akış çok büyük
        def buyuk_akis(req, timeout=30):
            if req.full_url.endswith("/getFile"):
                return SahteYanit(b'{"ok": true, "result": {"file_id": "f2", "file_path": "voice/b.oga"}}')
            return SahteYanit(b"x" * 50)

        tg_b = Telegram(token, opener=buyuk_akis, uyku=lambda s: None)
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "b.oga"
            with self.assertRaises(DosyaCokBuyuk):
                tg_b.dosya_indir("f2", p, azami_bayt=10)
            self.assertFalse(p.exists())

        # Yol geçişi (..) reddedilir
        def kotu_yol(req, timeout=30):
            return SahteYanit(b'{"ok": true, "result": {"file_id": "f3", "file_path": "../secret"}}')

        tg_y = Telegram(token, opener=kotu_yol, uyku=lambda s: None)
        with tempfile.TemporaryDirectory() as td:
            with self.assertRaises(TelegramHata):
                tg_y.dosya_indir("f3", Path(td) / "c.oga")

        # İndirme ağ hatası token içermez
        def indirme_hatasi(req, timeout=30):
            if req.full_url.endswith("/getFile"):
                return SahteYanit(b'{"ok": true, "result": {"file_id": "f4", "file_path": "voice/x.oga"}}')
            raise urllib.error.URLError(f"koptu {req.full_url}")

        tg_h = Telegram(token, opener=indirme_hatasi, uyku=lambda s: None)
        with tempfile.TemporaryDirectory() as td:
            with self.assertRaises(TelegramHata) as c:
                tg_h.dosya_indir("f4", Path(td) / "d.oga")
            self.assertNotIn(token, str(c.exception))


class MetinTemizlemeTest(unittest.TestCase):
    def test_kod_blogu_ve_sondaki_bash_dusurulur(self):
        metin = "Değişikliği hazırladım.\n\n```python\nprint('merhaba')\n```\n\nŞimdi gönderin:\n\n```bash\ngit push\n```"
        self.assertEqual(SES.tts_metin_temizle(metin), "Değişikliği hazırladım.\nŞimdi gönderin:")

    def test_yalniz_kod_ya_da_emoji_bostur(self):
        self.assertEqual(SES.tts_metin_temizle("```bash\nls -la\n```"), "")
        self.assertEqual(SES.tts_metin_temizle("🎉🔥✅\n👍"), "")

    def test_url_markdown_ve_emoji_satirlari_temizlenir(self):
        metin = (
            "## **Özet**\n"
            "🎉🎉\n"
            "- ✅ [Raporu aç](https://ornek.example/rapor?a=1) ve https://baska.example/test.\n"
            "- `bot_dosyasi.py` içinde _önemli_ değişiklik yapıldı.\n"
            "---\n"
            "| Ad | Değer |\n"
            "| --- | --- |\n"
            "| Hız | 10 |\n"
            "🔥"
        )
        temiz = SES.tts_metin_temizle(metin)
        self.assertNotIn("https://", temiz)
        self.assertNotIn("**", temiz)
        self.assertNotIn("```", temiz)
        self.assertNotIn("🎉", temiz)
        self.assertNotIn("🔥", temiz)
        self.assertNotIn("✅", temiz)
        self.assertIn("Özet", temiz)
        self.assertIn("Raporu aç", temiz)
        self.assertIn("bot_dosyasi.py", temiz)
        self.assertIn("önemli değişiklik yapıldı.", temiz)
        self.assertIn("Hız, 10", temiz)

    def test_uzun_metin_cumle_sonundan_kesilir(self):
        cumle = "Bu Türkçe bir test cümlesidir ve nokta ile biter. "
        uzun = cumle * 50  # ~2500 karakter
        sonuc = SES.tts_metin_temizle(uzun, azami=1500)
        self.assertLessEqual(len(sonuc), 1500)
        self.assertTrue(sonuc.endswith("."), sonuc[-20:])
        self.assertGreater(len(sonuc), 1000)


class SttVeTtsAltSistemTest(unittest.TestCase):
    def test_stt_komutu_systemd_run_ve_duz(self):
        a = ayar(stt_python="/ozel/venv/bin/python", stt_systemd_run=True)
        cmd = SES.stt_komutu("/yol/ses.oga", a, systemd_var=True)
        self.assertEqual(
            cmd,
            ["systemd-run", "--user", "--quiet", "--wait", "--pipe", "--collect",
             "-p", "MemoryMax=4G", "/ozel/venv/bin/python", "-I", str(SES.STT_ISCI), "/yol/ses.oga"],
        )
        cmd_duz = SES.stt_komutu("/yol/ses.oga", a, systemd_var=False)
        self.assertEqual(cmd_duz, ["/ozel/venv/bin/python", "-I", str(SES.STT_ISCI), "/yol/ses.oga"])

        a_kapali = ayar(stt_python="~/proj/venv/bin/python", stt_systemd_run=False)
        cmd_kapali = SES.stt_komutu("/yol/ses.oga", a_kapali, systemd_var=True)
        self.assertEqual(cmd_kapali[0], os.path.expanduser("~/proj/venv/bin/python"))

    def test_stt_coz_json_ve_zaman_asimi(self):
        # Mock alt süreç: önde uyarı satırı olsa da JSON'u okur
        a = ayar(stt_systemd_run=False, stt_azami_sn=10)
        sonuc = SES.stt_coz(
            "/yol/a.oga", a,
            calistir=lambda cmd, sure, dur: (0, 'uyari\n{"text": "  merhaba dünya ", "duration": 2.5}\n', ""),
        )
        self.assertEqual(sonuc, {"text": "merhaba dünya", "duration": 2.5})

        # Sıfır dışı çıkış → SesHatasi
        with self.assertRaises(SES.SesHatasi):
            SES.stt_coz("/yol/a.oga", a, calistir=lambda cmd, sure, dur: (1, "", "model bulunamadı"))

        # Gerçek alt süreç zaman aşımı öldürülür
        with self.assertRaises(SES.SesHatasi) as c:
            SES._alt_surec_calistir([sys.executable, "-c", "import time; time.sleep(10)"], sure=0.2)
        self.assertIn("zaman aşımı", str(c.exception))

    def test_stt_isci_sahte_model_ve_ffmpeg(self):
        cagrilar = {}

        class SahteSegment:
            def __init__(self, text):
                self.text = text

        class SahteModel:
            def __init__(self, model_adi, device=None, compute_type=None):
                cagrilar["init"] = (model_adi, device, compute_type)

            def transcribe(self, ses, language=None, vad_filter=None, beam_size=None):
                cagrilar["transcribe"] = (len(ses), language, vad_filter, beam_size)
                return [SahteSegment("  Testleri "), SahteSegment("çalıştır. ")], types.SimpleNamespace(duration=1.25)

        class SahteDizi(list):
            def astype(self, _):
                return self

            def __truediv__(self, _):
                return self

        sahte_np = types.SimpleNamespace(int16="i2", float32="f4", frombuffer=lambda buf, dtype=None: SahteDizi([0] * (len(buf) // 2)))
        sahte_fw = types.SimpleNamespace(WhisperModel=SahteModel)

        pcm = b"\x00\x01" * 1600  # 0.1 sn
        with mock.patch.object(stt_isci, "pcm_coz", return_value=pcm), \
                mock.patch.dict(sys.modules, {"numpy": sahte_np, "faster_whisper": sahte_fw}):
            sonuc = stt_isci.ses_coz("/sahte/ses.oga")

        self.assertEqual(sonuc, {"text": "Testleri çalıştır.", "duration": 1.25})
        self.assertEqual(cagrilar["init"], ("mobiuslabsgmbh/faster-whisper-large-v3-turbo", "cpu", "int8"))
        self.assertEqual(cagrilar["transcribe"], (1600, "tr", True, 5))

    def test_tts_wav_ve_yerel_kisiti(self):
        with self.assertRaises(SES.SesHatasi):
            SES.tts_wav_uret("merhaba", url="https://dis-sunucu.example/v1/audio/speech")

        istekler = []

        def opener(req, timeout=30):
            istekler.append((req.full_url, json.loads(req.data.decode("utf-8"))))
            return SahteYanit(b"RIFFsahtewav", status=200)

        wav = SES.tts_wav_uret("Merhaba dünya.", opener=opener)
        self.assertEqual(wav, b"RIFFsahtewav")
        self.assertEqual(istekler[0][0], "http://127.0.0.1:8890/v1/audio/speech")
        self.assertEqual(istekler[0][1], {"input": "Merhaba dünya.", "speed": 1.0, "response_format": "wav"})

        # Non-200 HTTP
        def hata_503(req, timeout=30):
            raise urllib.error.HTTPError(req.full_url, 503, "Unavailable", hdrs={}, fp=io.BytesIO(b""))

        with self.assertRaises(SES.SesHatasi):
            SES.tts_wav_uret("Merhaba", opener=hata_503)

    def test_wav_opus_cevir_gecici_dosyalari_siler(self):
        ffmpeg_cmd = []

        def sahte_run(cmd, **k):
            ffmpeg_cmd.append(cmd)
            Path(cmd[-1]).write_bytes(b"OggS-donusturuldu")
            return types.SimpleNamespace(returncode=0, stderr=b"")

        with tempfile.TemporaryDirectory() as td:
            kok = SES.gecici_dizin_hazirla(Path(td))
            self.assertEqual(stat.S_IMODE(kok.stat().st_mode), 0o700)
            with mock.patch("yonlendirici.ses.subprocess.run", side_effect=sahte_run):
                ogg = SES.wav_opus_cevir(b"RIFFwav", kok)
            self.assertEqual(ogg, b"OggS-donusturuldu")
            self.assertEqual(list(kok.iterdir()), [])  # geçici dizin temizlendi
            self.assertIn("-c:a", ffmpeg_cmd[0])
            self.assertIn("libopus", ffmpeg_cmd[0])
            self.assertIn("32k", ffmpeg_cmd[0])
            self.assertIn("-ac", ffmpeg_cmd[0])
            self.assertIn("1", ffmpeg_cmd[0])


class BotSesAkisiTest(Ortam):
    oc_sinifi = SahteOC

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        A.AYAR_DIZINI = Path(self.tmp.name) / "ayar"
        self.yol = Path(self.tmp.name) / "durum.json"
        self.durum = A.Durum(self.yol)
        self.durum.v.update(chat_id=42, user_id=7, asistan_sid="ses_cat")
        self.oc = self.oc_sinifi([oturum("ses_cat", "#12 CatBoost panel", 1), oturum("ses_mid", "#34 Midas API", 1)])
        self.tg = SahteSesTG()
        self.ayar = ayar(dizinler=["/d"], izleme_azami_sn=1.5)
        self.botlar = []
        self.bot = self.yeni_bot()
        self.stt_sonucu = {"text": "testleri çalıştır", "duration": 2.0}
        self.stt_hatasi = None
        self.stt_dosyalar = []
        self.tts_cagrilar = []
        self.tts_hatasi = None
        self.tts_donus = b"OggS-sesli-yanit"
        self._kancala(self.bot)

    def _kancala(self, b: Bot):
        def _stt(dosya):
            self.stt_dosyalar.append(Path(dosya))
            if self.stt_hatasi is not None:
                raise self.stt_hatasi
            return self.stt_sonucu

        def _tts(metin):
            self.tts_cagrilar.append(metin)
            if self.tts_hatasi is not None:
                raise self.tts_hatasi
            return self.tts_donus

        b.stt_coz = _stt
        b.tts_uret = _tts

    def bekle_hepsi(self, bot: Bot | None = None, sure: float = 5.0):
        b = bot or self.bot
        son = time.time() + sure
        while time.time() < son:
            canli = [t for t in list(b.izleyiciler) if t.is_alive()]
            if not canli:
                return
            for t in canli:
                t.join(0.1)
        self.fail("arka plan iş parçacıkları zamanında bitmedi")

    def ses_guncelleme(self, uid=1, mid=10, alan="voice", file_id="f_ses1", file_size=2048,
                       caption=None, reply_to=None):
        msg = {
            "message_id": mid,
            "chat": {"id": 42, "type": "private"},
            "from": {"id": 7},
            alan: {"file_id": file_id, "file_size": file_size, "duration": 2},
        }
        if caption is not None:
            msg["caption"] = caption
        if reply_to is not None:
            msg["reply_to_message"] = {"message_id": reply_to}
        return {"update_id": uid, "message": msg}

    def test_sesli_mesaj_indirilir_cozulur_yankilanir_yonlendirilir_ve_sesli_yanitlanir(self):
        self.bot.isle(self.ses_guncelleme(uid=1, mid=10))
        self.bekle_hepsi()

        # İndirme özel durum dizini altındaki ses_tmp klasörüne yapıldı ve ardından silindi
        self.assertEqual(len(self.stt_dosyalar), 1)
        self.assertTrue(str(self.stt_dosyalar[0]).startswith(str(self.yol.parent / "ses_tmp")))
        self.assertFalse(self.stt_dosyalar[0].exists())
        self.assertEqual(list((self.yol.parent / "ses_tmp").iterdir()), [])

        # Önce typing eylemi gönderildi, sonra 🎤 yankı, sonra asistanın metin yanıtı, sonra sendVoice
        self.assertIn((42, "typing"), self.tg.eylemler)
        self.assertIn((42, "record_voice"), self.tg.eylemler)
        metinler = [g["metin"] for g in self.tg.giden]
        yanki_i = next(i for i, m in enumerate(metinler) if m == "🎤 testleri çalıştır")
        yanit_i = next(i for i, m in enumerate(metinler) if m.startswith("yanıt:"))
        self.assertLess(yanki_i, yanit_i)

        # Oturuma giden metin sesli mesaj notunu taşır
        self.assertEqual(self.oc.gonderilen[-1][0], "ses_cat")
        self.assertIn("testleri çalıştır", self.oc.gonderilen[-1][1])
        self.assertIn(SES_NOTU.strip(), self.oc.gonderilen[-1][1])

        # Metin yanıtından sonra sendVoice ile sesli yanıt da gönderildi ve oturumla eşlendi
        self.assertEqual(len(self.tg.sesler), 1)
        self.assertEqual(self.tg.sesler[0]["ogg"], b"OggS-sesli-yanit")
        self.assertEqual(self.tg.sesler[0]["yanitla"], 10)
        self.assertEqual(self.durum.v["mesaj_oturum"].get(str(self.tg.sesler[0]["id"])), "ses_cat")

    def test_audio_ve_video_note_ve_caption_eklenir(self):
        self.stt_sonucu = {"text": "ekranı kontrol et", "duration": 3.0}
        self.bot.isle(self.ses_guncelleme(uid=2, mid=11, alan="audio", caption="özellikle loglara bak"))
        self.bekle_hepsi()
        self.assertTrue(any(g["metin"] == "🎤 ekranı kontrol et" for g in self.tg.giden))
        self.assertIn("ekranı kontrol et\n\nözellikle loglara bak", self.oc.gonderilen[-1][1])

        self.stt_sonucu = {"text": "video notu deneme", "duration": 1.5}
        self.bot.isle(self.ses_guncelleme(uid=3, mid=12, alan="video_note"))
        self.bekle_hepsi()
        self.assertIn("video notu deneme", self.oc.gonderilen[-1][1])

    def test_egik_cizgi_ile_baslayan_transkript_komut_calistirmaz(self):
        self.stt_sonucu = {"text": "/serbest", "duration": 1.0}
        self.bot.isle(self.ses_guncelleme(uid=4, mid=13))
        self.bekle_hepsi()
        # /serbest komut olarak çalışmaz; metin olduğu gibi asistan oturumuna gider
        self.assertEqual(self.durum.v["asistan_sid"], "ses_cat")
        self.assertEqual(len(self.oc.gonderilen), 1)
        self.assertTrue(self.oc.gonderilen[0][1].startswith("/serbest"))

    def test_sesli_yonlendirme_kurallari_yanitla_ve_etiket(self):
        # Yanıtla ile yönlendirme
        self.durum.esle([500], "ses_mid")
        self.stt_sonucu = {"text": "midasa git", "duration": 1.0}
        self.bot.isle(self.ses_guncelleme(uid=5, mid=14, reply_to=500))
        self.bekle_hepsi()
        # Asistan kipi: yanıtlanan iş oturumu doğrudan hedef olmaz; mesaj asistana o oturumun notuyla gider
        sid, metin = self.oc.gonderilen[-1]
        self.assertEqual(sid, "ses_cat")
        self.assertTrue(metin.startswith("midasa git"))
        self.assertIn("Midas API", metin)
        self.assertIn(SES_NOTU.strip(), metin)

    def test_stt_hatasi_ve_bos_transkript_yonlendirilmez(self):
        self.stt_hatasi = SES.SesHatasi("model yüklenemedi")
        self.bot.isle(self.ses_guncelleme(uid=7, mid=16))
        self.bekle_hepsi()
        self.assertEqual(self.oc.gonderilen, [])
        self.assertEqual(self.tg.sesler, [])
        self.assertTrue(any("çözülemedi" in g["metin"] for g in self.tg.giden))

        self.tg.giden.clear()
        self.stt_hatasi = None
        self.stt_sonucu = {"text": "   ", "duration": 0.5}
        self.bot.isle(self.ses_guncelleme(uid=8, mid=17))
        self.bekle_hepsi()
        self.assertEqual(self.oc.gonderilen, [])
        self.assertTrue(any("anlaşılamadı" in g["metin"] for g in self.tg.giden))

    def test_eski_ses_golge_ayari_yok_sayilir(self):
        gunluk_yolu = Path(self.tmp.name) / "golge.jsonl"
        self.ayar["ses"] = {"golge": {"acik": True, "gunluk": str(gunluk_yolu)}}
        self.bot.isle(self.ses_guncelleme(uid=1, mid=10))
        self.bekle_hepsi()
        self.assertTrue(any(g["metin"] == "🎤 testleri çalıştır" for g in self.tg.giden))
        self.assertIn("testleri çalıştır", self.oc.gonderilen[-1][1])
        self.assertFalse(gunluk_yolu.exists())

    def test_yirmi_mb_ustu_ses_reddedilir(self):
        self.bot.isle(self.ses_guncelleme(uid=9, mid=18, file_size=DOSYA_AZAMI_BAYT + 1))
        self.bekle_hepsi()
        self.assertEqual(self.tg.indirilen, [])
        self.assertEqual(self.oc.gonderilen, [])
        self.assertTrue(any("20 MB" in g["metin"] for g in self.tg.giden))

    def test_yazili_mesajda_send_voice_gonderilmez(self):
        self.bot.isle({
            "update_id": 10,
            "message": {"message_id": 19, "chat": {"id": 42, "type": "private"}, "from": {"id": 7}, "text": "merhaba"},
        })
        self.bekle_hepsi()
        self.assertTrue(any(g["metin"].startswith("yanıt:") for g in self.tg.giden))
        self.assertEqual(self.tg.sesler, [])
        self.assertEqual(self.tts_cagrilar, [])

    def test_tts_hatasinda_metin_korunur_gurultu_olmaz(self):
        self.tts_hatasi = SES.SesHatasi("TTS bağlantı hatası (ConnectionRefusedError)")
        self.bot.isle(self.ses_guncelleme(uid=11, mid=20))
        self.bekle_hepsi()
        # Metin yanıtı gönderildi, sendVoice yok, ekstra hata mesajı yok
        yanitlar = [g["metin"] for g in self.tg.giden if g["metin"].startswith("yanıt:")]
        self.assertEqual(len(yanitlar), 1)
        self.assertEqual(self.tg.sesler, [])
        self.assertFalse(any("üretilemedi" in g["metin"] for g in self.tg.giden))

    def test_sesli_yanit_kapaliysa_tts_calismaz(self):
        self.ayar["sesli_yanit"] = False
        self.bot.isle(self.ses_guncelleme(uid=12, mid=21))
        self.bekle_hepsi()
        self.assertTrue(any(g["metin"].startswith("yanıt:") for g in self.tg.giden))
        self.assertEqual(self.tg.sesler, [])
        self.assertEqual(self.tts_cagrilar, [])

    def test_yeniden_baslatmada_sesli_tur_kaliciligi(self):
        self.oc = SessizOC([oturum("ses_cat", "CatBoost", 1)])
        self.bot = self.yeni_bot()
        self._kancala(self.bot)
        self.bot.isle(self.ses_guncelleme(uid=13, mid=22))
        # Mesaj oturuma gidip izlenen kaydı diske yazılana kadar bekle
        son = time.time() + 5
        while time.time() < son and not self.durum.v.get("izlenen"):
            time.sleep(0.01)
        self.assertTrue(self.durum.v.get("izlenen"))
        iz_kayit = next(iter(self.durum.v["izlenen"].values()))
        self.assertTrue(iz_kayit.get("sesli"))

        # Servis durdu, yanıt bu sırada geldi, yeni süreç diskteki durum.json'dan sürdürdü
        self.bot.dur_istegi.set()
        self.bekle_hepsi(self.bot)
        self.oc.yanitla("ses_cat", 1, "Sesli turun cevabı hazır.")

        yeni = self.yeni_bot(A.Durum(self.yol))
        self._kancala(yeni)
        yeni.izlemeleri_surdur()
        self.bekle_hepsi(yeni)
        self.assertTrue(any("Sesli turun cevabı hazır." in g["metin"] for g in self.tg.giden))
        self.assertEqual(len(self.tg.sesler), 1)

    def test_yalniz_kod_yanitinda_send_voice_gonderilmez(self):
        # Gerçek tts_uret temizliği boş dönerse (ör. yalnız bash bloğu) sendVoice çağrılmaz, gürültü olmaz
        self.oc = SessizOC([oturum("ses_cat", "CatBoost", 1)])
        self.bot = self.yeni_bot()
        self._kancala(self.bot)
        self.bot.tts_uret = lambda metin: SES.tts_uret(metin, self.ayar, self.yol.parent)
        self.bot.isle(self.ses_guncelleme(uid=17, mid=25))
        son = time.time() + 5
        while time.time() < son and not self.durum.v.get("izlenen"):
            time.sleep(0.01)
        self.oc.yanitla("ses_cat", 1, "```bash\ngit status\n```")
        self.bekle_hepsi()
        self.assertTrue(any("git status" in g["metin"] for g in self.tg.giden))
        self.assertEqual(self.tg.sesler, [])

    def test_diger_ekler_eski_davranisini_korur(self):
        self.bot.isle({
            "update_id": 16,
            "message": {"message_id": 24, "chat": {"id": 42, "type": "private"}, "from": {"id": 7},
                        "photo": [{"file_id": "p1"}]},
        })
        self.assertIn("ekler aktarılmıyor", self.tg.giden[-1]["metin"])
        self.assertEqual(self.oc.gonderilen, [])


class SesliYanitIstegiTest(unittest.TestCase):
    def test_turkce_dogal_soyleyisler_ve_cekimler_tetikler(self):
        pozitifler = [
            "bugünkü gelişmeleri sesli özetle",
            "Bunu sesli özetler misin?",
            "Raporu sesli özetleyebilir misiniz",
            "kısaca sesli özetlesene",
            "son durumu sesli özetleyin",
            "sesli ozetle",
            "bunu sesli olarak anlat",
            "olanları sesli olarak anlatır mısın?",
            "sesli bir şekilde anlatabilir misin",
            "sesli biçimde aktarır mısın",
            "şu notu sesli oku",
            "bunu sesli okur musun?",
            "metni sesli okuyabilir misin",
            "şunu bana sesli okusana",
            "bana ses at",
            "kısa bir ses atar mısın",
            "ses atabilir misin?",
            "ses atsana",
            "ses de at",
            "ses gönderir misin",
            "ses yollar mısın",
            "ses kaydı at",
            "kısa bir ses kaydı gönder",
            "ses mesajı atar mısın",
            "sesli mesaj gönder",
            "sesli yanıt ver",
            "sesli yanıt verir misin?",
            "sesli cevap verebilir misin",
            "sesli yanıtla",
            "sesli cevaplar mısın",
            "sesli dön",
            "sesli döner misin?",
            "sesli dönüş yapar mısın?",
            "sesli açıklama yap",
            "sesli açıklama verir misin",
            "sesli özet ver",
            "sesli özet yap",
            "sesli özet geç",
            "bana sesli özet geçer misin",
            "sesli özet çıkarır mısın",
            "sesli özet istiyorum",
            "sesli yanıt istiyorum",
            "cevabı sesli istiyorum",
            "bana sesli özet lazım",
            "yanıt sesli olsun",
            "özet sesli gelsin",
            "sesli de gelsin",
            "sesli alabilir miyim?",
            "cevabı sesli alayım",
            "ses olarak gönder",
            "ses olarak özetle",
            "sesle anlatır mısın",
            "sesli mesajla özetle",
            "sesli olarak raporla",
            "sesli özetleyip atar mısın",
            "sesli özetlemeni istiyorum",
            "SESLİ ÖZETLE",
            "bugünü özetle, sesli olarak",
            "raporu anlatır mısın, sesli",
            "yazıyla değil, sesli",
            "yazılı değil, sesli özetle",
            "uzun yazma, sesli özetle",
            "bunu sesli özetle, uzun olmasın",
            "sesli özet",
            "günün sesli özeti",
            "sesli yanıt lütfen",
            "özeti seslendir",
            "yanıtı seslendirir misin?",
            "sesli özetle hata neymiş",
        ]
        for cumle in pozitifler:
            with self.subTest(cumle=cumle):
                self.assertTrue(SES.sesli_yanit_istegi(cumle), f"tetiklemeliydi: {cumle!r}")

    def test_olumsuz_ve_sistem_sorulari_tetiklemez(self):
        negatifler = [
            "",
            "merhaba, bugün ne yaptık?",
            "sesli istemiyorum",
            "sesli yanıt istemiyorum",
            "sesli özet istemiyorum, yazılı özetle",
            "sesli yazma",
            "sesli olarak yazma",
            "ses atma",
            "bana ses atma, metin olarak yaz",
            "ses kaydı gönderme",
            "sesli mesaj gönderme",
            "sesli özetleme, yazılı at",
            "sesli okuma, ben kendim okurum",
            "sesli anlatma, kısa yaz",
            "sesli yanıt verme",
            "sesli cevap verme",
            "sesli olmasın",
            "bu sefer sesli olmasın",
            "ses gelmesin",
            "sesli yanıt gelmesin",
            "sesli değil, yazılı özetle",
            "sesli yanıt değil yazılı yanıt istiyorum",
            "sesli gerekmiyor",
            "sesli gerek yok",
            "ses atmana gerek yok",
            "sesli özetlemene gerek yok",
            "sesli açıklama yapma",
            "sesli özet geçme",
            "sesli açıklama",
            "sesli konuşma özelliği nasıl çalışıyor?",
            "ses sistemi nasıl çalışıyor?",
            "EMA TTS servisi ayakta mı?",
            "sesli mesajları hangi model çözüyor?",
            "sesli yanıt özelliği neden çalışmıyor?",
            "sesli yanıt ayarı açık mı?",
            "sesli yanıtı kapat",
            "yazılı mesajda sesli yanıt verebiliyor musun?",
            "ses atabiliyor musun?",
            "sesli özetleyebiliyor musun?",
            "bot ses atar mı?",
            "bot sesli yanıt verir mi?",
            "sistem sesli özetler mi?",
            "sesli özet lazım mı?",
            "sesli yanıt gerekiyor mu?",
            "yanıt sesli olsun mu?",
            "neden sesli yanıt gelmiyor?",
            "neden ses atmadın?",
            "dün sesli özetledin, teşekkürler",
            "dün bana ses attın mı?",
            "sesli özet isteyince ses atabilmen lazım, bunu düzelt",
            "telegram-yonlendirici'ye sesli özet özelliği ekle",
            "telegram paketinde sesli yanıtı yap",
            "sesli yanıt testlerini çalıştır",
            "sesli mesaj akışını anlat",
            "sesli yanıt sistemini özetle",
            "sesli mesaj gölge kıyas raporunu özetle",
            "sesli mesajın metnini gönder",
            "sesli mesaj loglarını gönder",
            "ses kaydı nerede saklanıyor?",
            "sesli özet?",
            "sesli özet özelliği",
            "sesli harfler hangileri?",
            "sesli özetle deyince neden ses gelmiyor?",
            '"sesli özetle" yazınca neden çalışmıyor?',
            "Kodda `sesli özetle` geçiyor, kontrol et",
            "```\nsesli özetle\n```",
            "bu videoyu seslendir ve mp3 kaydet",
            "bu senaryoyu seslendir",
            "sesli moda geç",
            "sisli özet",
        ]
        for cumle in negatifler:
            with self.subTest(cumle=cumle):
                self.assertFalse(SES.sesli_yanit_istegi(cumle), f"tetiklememeliydi: {cumle!r}")


class _CokTurSessizOC(SessizOC):
    """Birden çok turda benzersiz asistan/idle kimliği üreten SessizOC."""

    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self._tur_n = 0

    def yanitla(self, sid, adim_sayisi, son_metin):
        self._tur_n += 1
        n = self._tur_n
        for i in range(adim_sayisi):
            self.msj[sid].insert(0, {"id": f"a{n}_{i}", "type": "assistant", "content": [{"type": "tool", "name": "bash"}]})
        self.msj[sid].insert(0, {"id": f"a_son_{n}", "type": "assistant", "content": [{"type": "text", "text": son_metin}]})
        self.msj[sid].insert(0, {"id": f"idle_son_{n}", "type": "idle", "outcome": "succeeded"})


class YaziliSesliYanitAkisTest(Ortam):
    oc_sinifi = SahteOC

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self._eski_ayar_dizini = A.AYAR_DIZINI
        self._eski_durum_dizini = A.DURUM_DIZINI
        A.AYAR_DIZINI = Path(self.tmp.name) / "ayar"
        A.DURUM_DIZINI = Path(self.tmp.name)
        A.AYAR_DIZINI.mkdir(parents=True, exist_ok=True)
        (A.AYAR_DIZINI / "ayar.json").write_text(json.dumps({"dizinler": ["/d"]}), encoding="utf-8")
        self.yol = Path(self.tmp.name) / "durum.json"
        self.durum = A.Durum(self.yol)
        self.durum.v.update(chat_id=42, user_id=7, asistan_sid="ses_cat")
        self.oc = self.oc_sinifi([oturum("ses_cat", "🤖 Telegram Asistanı", 1), oturum("ses_mid", "#34 Midas API", 1)])
        self.tg = SahteSesTG()
        self.ayar = ayar(dizinler=["/d"], izleme_azami_sn=1.5)
        self.botlar = []
        self.bot = self.yeni_bot()
        self.tts_cagrilar = []
        self.tts_hatasi = None
        self.tts_donus = b"OggS-sesli-yanit"
        self._kancala(self.bot)

    def tearDown(self):
        A.AYAR_DIZINI = self._eski_ayar_dizini
        A.DURUM_DIZINI = self._eski_durum_dizini
        super().tearDown()

    def _kancala(self, b: Bot):
        def _tts(metin):
            self.tts_cagrilar.append(metin)
            if self.tts_hatasi is not None:
                raise self.tts_hatasi
            return self.tts_donus

        b.tts_uret = _tts

    def bekle_hepsi(self, bot: Bot | None = None, sure: float = 5.0):
        b = bot or self.bot
        son = time.time() + sure
        while time.time() < son:
            canli = [t for t in list(b.izleyiciler) if t.is_alive()]
            if not canli:
                return
            for t in canli:
                t.join(0.1)
        self.fail("arka plan iş parçacıkları zamanında bitmedi")

    def metin_guncelleme(self, metin: str, uid=100, mid=100, reply_to=None):
        msg = {"message_id": mid, "chat": {"id": 42, "type": "private"}, "from": {"id": 7}, "text": metin}
        if reply_to is not None:
            msg["reply_to_message"] = {"message_id": reply_to}
        return {"update_id": uid, "message": msg}

    def test_yazili_sesli_istek_metin_ve_tts_gonderir_sonraki_tur_yazili_kalir(self):
        self.bot.isle(self.metin_guncelleme("bugünkü işleri sesli özetle", uid=101, mid=101))
        self.bekle_hepsi()

        # Ses kararı koddadır: asistana sesle ilgili hiçbir not gitmez
        giden_metin = self.oc.gonderilen[-1][1]
        self.assertIn("bugünkü işleri sesli özetle", giden_metin)
        self.assertNotIn(SES_NOTU.strip(), giden_metin)
        self.assertNotIn("TTS", giden_metin)
        self.assertNotIn("sesli yanıt", giden_metin)

        # Hem metin yanıtı hem sendVoice gelir
        self.assertTrue(any(g["metin"].startswith("yanıt:") for g in self.tg.giden))
        self.assertEqual(len(self.tg.sesler), 1)
        self.assertEqual(self.tg.sesler[0]["ogg"], b"OggS-sesli-yanit")
        self.assertEqual(self.tg.sesler[0]["yanitla"], 101)

        # Sonraki normal yazılı mesajda ses üretilmez (tek tur kapsamı)
        self.tg.giden.clear()
        self.tg.sesler.clear()
        self.tts_cagrilar.clear()
        self.bot.isle(self.metin_guncelleme("tamam teşekkürler", uid=102, mid=102))
        self.bekle_hepsi()
        self.assertTrue(any(g["metin"].startswith("yanıt:") for g in self.tg.giden))
        self.assertEqual(self.tg.sesler, [])
        self.assertEqual(self.tts_cagrilar, [])

    def test_yazili_olumsuz_ve_sistem_sorusu_ses_uretmez(self):
        for i, metin in enumerate(("sesli istemiyorum, sadece yaz", "sesli yazma", "ses sistemi nasıl çalışıyor?"), 1):
            self.tg.sesler.clear()
            self.tts_cagrilar.clear()
            self.bot.isle(self.metin_guncelleme(metin, uid=110 + i, mid=110 + i))
            self.bekle_hepsi()
            self.assertEqual(self.tg.sesler, [], metin)
            self.assertEqual(self.tts_cagrilar, [], metin)
            self.assertNotIn("TTS", self.oc.gonderilen[-1][1], metin)

    def test_yazili_sesli_istekte_tts_hatasinda_metin_ulasir_ve_kisa_hata_gorunur(self):
        self.tts_hatasi = SES.SesHatasi("TTS bağlantı hatası (ConnectionRefusedError)")
        self.bot.isle(self.metin_guncelleme("durumu sesli olarak anlat", uid=120, mid=120))
        self.bekle_hepsi()

        yanitlar = [g["metin"] for g in self.tg.giden if g["metin"].startswith("yanıt:")]
        self.assertEqual(len(yanitlar), 1)
        self.assertEqual(self.tg.sesler, [])
        hatalar = [g["metin"] for g in self.tg.giden if "Sesli yanıt üretilemedi" in g["metin"]]
        self.assertEqual(len(hatalar), 1, self.tg.giden)
        self.assertIn("ConnectionRefusedError", hatalar[0])

    def test_yazili_sesli_istekte_send_voice_hatasinda_metin_ulasir_ve_hata_gorunur(self):
        self.tg.ses_hatasi = TelegramHata("sendVoice: ağ hatası")
        self.bot.isle(self.metin_guncelleme("bana ses at", uid=121, mid=121))
        self.bekle_hepsi()

        yanitlar = [g["metin"] for g in self.tg.giden if g["metin"].startswith("yanıt:")]
        self.assertEqual(len(yanitlar), 1)
        hatalar = [g["metin"] for g in self.tg.giden if "Sesli yanıt gönderilemedi" in g["metin"]]
        self.assertEqual(len(hatalar), 1, self.tg.giden)

    def test_yazili_sesli_istekte_yalniz_kod_yaniti_uyari_verir(self):
        self.oc = _CokTurSessizOC([oturum("ses_cat", "🤖 Telegram Asistanı", 1)])
        self.bot = self.yeni_bot()
        self.bot.tts_uret = lambda metin: SES.tts_uret(metin, self.ayar, self.yol.parent)
        self.bot.isle(self.metin_guncelleme("bunu sesli özetle", uid=125, mid=125))
        son = time.time() + 5
        while time.time() < son and not self.durum.v.get("izlenen"):
            time.sleep(0.01)
        self.oc.yanitla("ses_cat", 1, "```bash\ngit status\n```")
        self.bekle_hepsi()
        self.assertTrue(any("git status" in g["metin"] for g in self.tg.giden))
        self.assertEqual(self.tg.sesler, [])
        self.assertTrue(any("Seslendirilecek düz metin bulunamadı" in g["metin"] for g in self.tg.giden))

    def test_yazili_sesli_istekte_sesli_yanit_kapaliysa_uyari_verir_tts_calismaz(self):
        self.ayar["sesli_yanit"] = False
        self.bot.isle(self.metin_guncelleme("bunu sesli oku", uid=122, mid=122))
        self.bekle_hepsi()

        self.assertTrue(any(g["metin"].startswith("yanıt:") for g in self.tg.giden))
        self.assertEqual(self.tts_cagrilar, [])
        self.assertEqual(self.tg.sesler, [])
        self.assertTrue(any("sesli_yanit" in g["metin"] and "kapalı" in g["metin"] for g in self.tg.giden))

    def test_yeni_komutunda_ve_ek_aciklamasinda_sesli_istek_calisir(self):
        self.bot.isle(self.metin_guncelleme("/yeni günün olaylarını sesli özetle", uid=123, mid=123))
        self.bekle_hepsi()
        self.assertEqual(len(self.tg.sesler), 1)
        self.assertEqual(self.tg.sesler[0]["yanitla"], 123)

        self.tg.sesler.clear()
        self.bot.isle({
            "update_id": 126,
            "message": {"message_id": 126, "chat": {"id": 42, "type": "private"}, "from": {"id": 7},
                        "photo": [{"file_id": "p1"}], "caption": "sesli özet"},
        })
        self.bekle_hepsi()
        self.assertEqual(len(self.tg.sesler), 1)
        self.assertEqual(self.tg.sesler[0]["yanitla"], 126)

    def test_yeniden_baslatmada_yazili_sesli_istek_kaliciligi(self):
        self.oc = _CokTurSessizOC([oturum("ses_cat", "CatBoost", 1)])
        self.bot = self.yeni_bot()
        self._kancala(self.bot)
        self.bot.isle(self.metin_guncelleme("raporu sesli özetle", uid=124, mid=124))
        son = time.time() + 5
        while time.time() < son and not self.durum.v.get("izlenen"):
            time.sleep(0.01)
        iz_kayit = next(iter(self.durum.v["izlenen"].values()))
        self.assertTrue(iz_kayit.get("sesli_istek"))
        self.assertFalse(iz_kayit.get("sesli"))

        self.bot.dur_istegi.set()
        self.bekle_hepsi(self.bot)
        self.oc.yanitla("ses_cat", 1, "Yazılı sesli isteğin özeti hazır.")

        yeni = self.yeni_bot(A.Durum(self.yol))
        self._kancala(yeni)
        yeni.izlemeleri_surdur()
        self.bekle_hepsi(yeni)
        self.assertTrue(any("Yazılı sesli isteğin özeti hazır." in g["metin"] for g in self.tg.giden))
        self.assertEqual(len(self.tg.sesler), 1)

    def test_is_oturumuna_iletilen_sesli_istek_is_sonucu_ozetini_de_sesli_getirir(self):
        # 1) Kullanıcı yazılı olarak sesli özet ister; asistan turu sürerken asistan-oc ac ile iş oturumu açar.
        self.oc = _CokTurSessizOC([oturum("ses_cat", "🤖 Telegram Asistanı", 1), oturum("ses_mid", "#34 Midas API", 1)])
        self.bot = self.yeni_bot()
        self._kancala(self.bot)
        self.bot.isle(self.metin_guncelleme("depoyu incele ve sesli özetle", uid=130, mid=130))
        son = time.time() + 5
        while time.time() < son and not self.durum.v.get("izlenen"):
            time.sleep(0.01)

        # --kullanici-mesaji ham metni bozulmadan taşır ve kuyruk kaydı sesli_istek=True taşır
        rc = C.ana(["ac", "--baslik", "Depo özeti", "--kullanici-mesaji", "--metin", "Bağlam"], oc=self.oc)
        self.assertEqual(rc, 0)
        is_sid = self.oc.liste[0]["id"]
        self.assertIn("depoyu incele ve sesli özetle", self.oc.gonderilen[-1][1])
        self.assertNotIn("TTS", self.oc.gonderilen[-1][1])

        # Asistan başlangıç yanıtını verir
        self.oc.yanitla("ses_cat", 1, "Depo özeti oturumunu açtım.")
        self.bekle_hepsi()
        self.assertEqual(len(self.tg.sesler), 1)
        self.tg.sesler.clear()
        self.tg.giden.clear()

        # 2) İş oturumu tamamlanır -> bot sonucu asistana iletir -> asistan özetini verir -> sesli de gelir
        self.bot._isler_oku()
        self.assertTrue(self.durum.v["isler"][is_sid].get("sesli_istek"))
        self.oc.yanitla(is_sid, 1, "Depoda 3 dosya değişti, tüm testler yeşil.")
        self.bot._isleri_yokla()
        # Asistana iletilen [İŞ SONUCU] mesajında ses notu yoktur; sesi bot kendi üretir
        self.assertIn("[İŞ SONUCU", self.oc.gonderilen[-1][1])
        self.assertNotIn("TTS", self.oc.gonderilen[-1][1])

        self.oc.yanitla("ses_cat", 1, "Depoda üç dosya değişmiş ve tüm testler geçmiş.")
        self.bekle_hepsi()

        self.assertTrue(any("üç dosya değişmiş" in g["metin"] for g in self.tg.giden), self.tg.giden)
        self.assertEqual(len(self.tg.sesler), 1)
        self.assertEqual(self.tg.sesler[0]["yanitla"], 130)
        self.assertEqual(self.durum.v["mesaj_oturum"].get(str(self.tg.sesler[0]["id"])), is_sid)
        # İş takip evresine geçince sesli_istek temizlenir (saatler sonraki arka plan turları ses üretmez)
        self.assertEqual(self.durum.v["isler"][is_sid]["evre"], "takip")
        self.assertNotIn("sesli_istek", self.durum.v["isler"][is_sid])

    def test_suren_is_oturumuna_gonder_ile_sesli_istek_yayilir(self):
        self.oc = _CokTurSessizOC([oturum("ses_cat", "🤖 Telegram Asistanı", 1), oturum("ses_mid", "#34 Midas API", 1)])
        self.bot = self.yeni_bot()
        self._kancala(self.bot)
        self.bot.isle(self.metin_guncelleme("Midas işinin sonucunu sesli anlatır mısın?", uid=135, mid=135))
        son = time.time() + 5
        while time.time() < son and not self.durum.v.get("izlenen"):
            time.sleep(0.01)
        rc = C.ana(["gonder", "ses_mid", "--metin", "Son durumu özetle"], oc=self.oc)
        self.assertEqual(rc, 0)
        self.oc.yanitla("ses_cat", 1, "Midas oturumuna sordum.")
        self.bekle_hepsi()
        self.tg.sesler.clear()
        self.bot._isler_oku()
        self.assertTrue(self.durum.v["isler"]["ses_mid"].get("sesli_istek"))
        self.oc.yanitla("ses_mid", 1, "Midas API canlı ve temiz.")
        self.bot._isleri_yokla()
        self.oc.yanitla("ses_cat", 1, "Midas API canlı ve sorunsuz çalışıyor.")
        self.bekle_hepsi()
        self.assertEqual(len(self.tg.sesler), 1)
        self.assertEqual(self.tg.sesler[0]["yanitla"], 135)

    def test_is_sonucu_asistana_gidemezse_dogrudan_teslimde_de_sesli_gelir(self):
        iz = {"sid": "ses_mid", "baslik": "Midas API", "mid": 140, "sesli_istek": True, "ilet_hata": 2}
        self.durum.v.setdefault("isler", {})["ses_mid"] = dict(iz)
        self.bot._is_sonucu_ilet = lambda *a, **k: False
        self.assertTrue(self.bot._is_sonucu_gonder("ses_mid", iz, "Doğrudan gelen iş sonucu.", "succeeded"))
        self.bekle_hepsi()
        self.assertTrue(any("Doğrudan gelen iş sonucu." in g["metin"] for g in self.tg.giden))
        self.assertEqual(len(self.tg.sesler), 1)
        self.assertEqual(self.tg.sesler[0]["yanitla"], 140)

    def test_yardim_ve_sablon_yonergesi_yetenege_yer_verir(self):
        self.assertIn("sesli özetle", YARDIM_KONULARI["ses"])
        self.assertIn("/ses ac", YARDIM_KONULARI["ses"])
        self.assertIn("/ses kapat", YARDIM_KONULARI["ses"])
        sablon = (Path(__file__).resolve().parent.parent / "sablon" / "asistan.md").read_text(encoding="utf-8")
        self.assertNotIn("TTS", sablon)  # ses kararı koddadır; yönergede yalnız sabit kural var
        self.assertIn("Ses senin işin değil", sablon)
        self.assertIn("/ses", sablon)

    def test_komutla_acma_durum_aktif_ve_yeniden_baslatma_kaliciligi(self):
        # Başlangıçta kapalı
        self.bot.isle(self.metin_guncelleme("/ses", uid=201, mid=201))
        self.assertIn("kapalı", self.tg.giden[-1]["metin"])

        # /ses ac ile açılır ve diske yazılır
        self.bot.isle(self.metin_guncelleme("/ses ac", uid=202, mid=202))
        self.assertTrue(self.bot.kalici_sesli_mod())
        self.assertIn("açıldı", self.tg.giden[-1]["metin"])

        # /aktif komutunda görünür
        self.bot.isle(self.metin_guncelleme("/aktif", uid=203, mid=203))
        self.assertIn("Kalıcı sesli yanıt: açık", self.tg.giden[-1]["metin"])

        # Yeniden başlatma: yeni Bot aynı durum.json'dan kalıcı modu korur
        yeni = self.yeni_bot(A.Durum(self.yol))
        self._kancala(yeni)
        self.assertTrue(yeni.kalici_sesli_mod())

        # Normal yazılı mesajda metin + ses gelir
        self.tg.giden.clear()
        self.tg.sesler.clear()
        yeni.isle(self.metin_guncelleme("durum nedir", uid=204, mid=204))
        self.bekle_hepsi(yeni)
        self.assertTrue(any(g["metin"].startswith("yanıt:") for g in self.tg.giden))
        self.assertEqual(len(self.tg.sesler), 1)
        self.assertEqual(self.tg.sesler[0]["yanitla"], 204)

        # /sesli kapat eş adıyla kapanır
        self.tg.sesler.clear()
        yeni.isle(self.metin_guncelleme("/sesli kapat", uid=205, mid=205))
        self.assertFalse(yeni.kalici_sesli_mod())
        self.assertIn("kapatıldı", self.tg.giden[-1]["metin"])

        # Kapatınca normal yazılı mesaj yalnız metin olur
        yeni.isle(self.metin_guncelleme("tekrar bakalım", uid=206, mid=206))
        self.bekle_hepsi(yeni)
        self.assertEqual(self.tg.sesler, [])

    def test_dogal_cumleyle_ac_kapat_ve_karma_istek(self):
        # Kullanıcının kendi mesajı: tek başına kalıcı modu açar, asistana boşuna gitmez
        self.bot.isle(self.metin_guncelleme(
            "Ve ben sesli yanıt vermeyi kes diyene kadar her seferinde ses kaydı da gönder okumak bazen yorucu oluyor",
            uid=210, mid=210,
        ))
        self.assertTrue(self.bot.kalici_sesli_mod())
        self.assertEqual(self.oc.gonderilen, [])
        self.assertIn("açıldı", self.tg.giden[-1]["metin"])

        # Sonraki normal mesaj sesli + metin gelir
        self.bot.isle(self.metin_guncelleme("bugünkü görevlerim neler?", uid=211, mid=211))
        self.bekle_hepsi()
        self.assertEqual(len(self.tg.sesler), 1)

        # Tek seferlik olumsuz istek kalıcı modu kapatmaz, yalnız o turu susturur
        self.tg.sesler.clear()
        self.bot.isle(self.metin_guncelleme("bu sefer sesli istemiyorum, sadece yaz", uid=212, mid=212))
        self.bekle_hepsi()
        self.assertTrue(self.bot.kalici_sesli_mod())
        self.assertEqual(self.tg.sesler, [])

        # Bir sonraki normal mesaj yeniden sesli gelir
        self.bot.isle(self.metin_guncelleme("peki sıradaki iş ne?", uid=213, mid=213))
        self.bekle_hepsi()
        self.assertEqual(len(self.tg.sesler), 1)

        # Doğal cümleyle kapatma (karma: hem kapatır hem soruyu asistana iletir)
        self.tg.sesler.clear()
        self.bot.isle(self.metin_guncelleme("sesli yanıt vermeyi kes, son durumu yaz", uid=214, mid=214))
        self.bekle_hepsi()
        self.assertFalse(self.bot.kalici_sesli_mod())
        self.assertEqual(self.tg.sesler, [])
        self.assertTrue(any("son durumu yaz" in m for _, m in self.oc.gonderilen))

    def _is_sorusu(self):
        """Telegram'dan açılmış işin (ses_mid) iki soruluk formu; bot iletiyi yazar."""
        self.durum.v["tg_oturum"] = {"ses_mid": {"acan": True, "m": []}}
        secenek = [{"value": "sil", "label": "Dalı sil"}, {"value": "koru", "label": "Dalı koru"}]
        f = {"id": "frm_1", "sessionID": "ses_mid", "title": "Questions", "metadata": {"kind": "question"}, "fields": [
            {"key": "q0", "title": "Gönderim", "description": "Nasıl ilerleyeyim?", "type": "string", "custom": True,
             "options": secenek},
            {"key": "q1", "title": "Bot", "description": "Yeniden başlatılsın mı?", "type": "string", "custom": True}]}
        self.oc.bekleyen_formlar = lambda dizinler: [f]
        self.oc.formlar = lambda sid: [f]
        self.oc.form = lambda sid, fid: {"state": {"status": "pending"}}
        self.bot.form_ilet.tik()
        self.bekle_hepsi()

    def test_kalici_modda_is_oturumunun_sorusu_da_sesli_gelir(self):
        """2026-12-28: iş oturumunun sorusu (form) ses kaydı olmadan geldi; form iletisi yanıt yolundan geçmiyordu."""
        self.durum.v["sesli_yanit_modu"] = True
        self._is_sorusu()
        [ses] = self.tg.sesler
        r = self.durum.v["formlar"]["frm_1"]
        self.assertEqual(ses["yanitla"], r["mid"])
        for parca in ("Nasıl ilerleyeyim?", "Seçenek 1: Dalı sil.", "Seçenek 2: Dalı koru.", "Yeniden başlatılsın mı?"):
            self.assertIn(parca, self.tts_cagrilar[0])
        self.bot.form_ilet.tik()  # aynı soru ikinci kez seslendirilmez
        self.bekle_hepsi()
        self.assertEqual(len(self.tg.sesler), 1)
        # Ses kaydına yazılan yanıt oturuma yeni mesaj olmaz, formu yanıtlar.
        n = len(self.oc.gonderilen)
        self.bot.isle(self.metin_guncelleme("önce yedek al", uid=230, mid=230, reply_to=ses["id"]))
        self.assertEqual((self.durum.v["formlar"]["frm_1"]["yanit"], len(self.oc.gonderilen)), ({"q0": "önce yedek al"}, n))

    def test_kalici_mod_kapaliyken_ve_ayar_kapaliyken_soru_yazili_kalir(self):
        self._is_sorusu()
        self.assertEqual((len(self.tg.giden), self.tg.sesler), (1, []))
        self.durum.v["sesli_yanit_modu"] = True
        self.ayar["sesli_yanit"] = False
        self.bot.bot_sesi("ses_mid", "metin", 1)
        self.bekle_hepsi()
        self.assertEqual(self.tts_cagrilar, [])

    def test_soru_seslendirilemezse_yazili_soru_yine_gelir(self):
        self.durum.v["sesli_yanit_modu"] = True
        self.tts_hatasi = SES.SesHatasi("kapalı")
        self._is_sorusu()
        self.assertEqual((len(self.tg.giden), self.tg.sesler), (1, []))
        self.assertEqual(self.durum.v["formlar"]["frm_1"]["durum"], "acik")

    def test_bot_sesi_kod_ve_komut_okumaz(self):
        """Soru metnindeki onay kodu ve çitsiz komut da seslendirilmez; yazılı iletide zaten görünür."""
        self.durum.v["sesli_yanit_modu"] = True
        for metin in ("Kod: 4821", "4821 kodunu yazın", "Kodu yazın: 4 8 2 1", "PIN'i girin (4821)", "Şifre 482193",
                      "Hangisi?\nSeçenek 1: 4821.", "Onaylıyor musunuz?\nKod\n4821"):
            self.tts_cagrilar.clear()
            self.bot.bot_sesi("ses_mid", metin, 1)
            self.bekle_hepsi()
            self.assertEqual(self.tts_cagrilar, ["Yeni bir ileti var. Ayrıntı yazılı iletide."], metin)
        for komut in ("git push origin main çalıştırılsın mı?", "$ pacman -Syu", "Komut: sudo systemctl restart foo",
                      "rm -rf /srv/x/y/z", "`git push origin main` olsun mu?", "Seçenek 1: npm install foo.",
                      "ls gizli && cat gizli", "./bellek yetki tam", "python3 betik.py", "rm gizli.txt"):
            self.tts_cagrilar.clear()
            self.bot.bot_sesi("ses_mid", f"Onaylıyor musunuz?\n{komut}\nSeçenek 2: Hayır.", 1)
            self.bekle_hepsi()
            self.assertEqual(self.tts_cagrilar, ["Onaylıyor musunuz?\nKomut yazılı iletide.\nSeçenek 2: Hayır."], komut)
        for duz in ("Git deposu temiz, 1500 kayıt var.", "Seçenek 1: Dalı sil, gönder.", "2026 raporu hazır - bakın."):
            self.tts_cagrilar.clear()
            self.bot.bot_sesi("ses_mid", duz, 1)
            self.bekle_hepsi()
            self.assertEqual(self.tts_cagrilar, [duz])

    def test_kalici_modda_izin_uzun_is_ve_oteki_cihaz_sonucu_sesli(self):
        self.durum.v["sesli_yanit_modu"] = True
        self.bot._izin_sor("ses_mid", {"id": "p1", "action": "bash", "resources": ["rm -r /gizli/yol"]}, 5)
        self.bekle_hepsi()
        self.assertIn("izninizi bekliyor", self.tts_cagrilar[-1])
        self.assertNotIn("gizli", self.tts_cagrilar[-1])  # komut okunmaz

        self.ayar["izleme_azami_sn"] = 86400
        self.durum.v["isler"] = {"ses_mid": {"sid": "ses_mid", "baslik": "Midas", "mesaj_id": "m", "metin": "x", "mid": 5,
                                             "gonderim_ms": 0, "basla": time.time() - 5000, "evre": "bekliyor"}}
        self.bot._isleri_yokla()
        self.bot._isleri_yokla()
        self.bekle_hepsi()
        self.assertEqual(sum("hâlâ çalışıyor" in m for m in self.tts_cagrilar), 1)

        with mock.patch("yonlendirici.cihazlar.soylendi"), mock.patch.object(self.bot, "kutu_gerek", return_value={}):
            self.bot._is_bildir({"id": "2026-12-28-1200-is-abcdef", "baslik": "derle", "ajan": "agy", "yapan_ad": "yedek-pc",
                                 "durum": "bitti", "yon": "verilen", "ozet": "Derleme temiz."})
        self.bekle_hepsi()
        self.assertIn("yedek-pc cihazındaki 'derle' işi: bitti.\nDerleme temiz.", self.tts_cagrilar[-1])
        self.assertEqual(len(self.tg.sesler), 3)

    def test_kalici_modda_is_sonucu_ozeti_ve_takip_sesli_gelir(self):
        self.oc = _CokTurSessizOC([oturum("ses_cat", "🤖 Telegram Asistanı", 1), oturum("ses_mid", "#34 Midas API", 1)])
        self.bot = self.yeni_bot()
        self._kancala(self.bot)

        # Kalıcı modu aç
        self.bot.isle(self.metin_guncelleme("/ses ac", uid=220, mid=220))
        self.assertTrue(self.bot.kalici_sesli_mod())

        # Kullanıcı normal (ses istemeden) mesaj yazar; asistan iş açar
        self.bot.isle(self.metin_guncelleme("depoyu kontrol et", uid=221, mid=221))
        son = time.time() + 5
        while time.time() < son and not self.durum.v.get("izlenen"):
            time.sleep(0.01)
        rc = C.ana(["ac", "--baslik", "Depo kontrol", "--metin", "Duruma bak"], oc=self.oc)
        self.assertEqual(rc, 0)
        is_sid = self.oc.liste[0]["id"]

        self.oc.yanitla("ses_cat", 1, "Depo kontrol işini başlattım.")
        self.bekle_hepsi()
        self.assertEqual(len(self.tg.sesler), 1)
        self.tg.sesler.clear()

        # İş bitince asistanın iş sonucu özeti de sesli gelir
        self.bot._isler_oku()
        self.oc.yanitla(is_sid, 1, "Depo temiz, sorun yok.")
        self.bot._isleri_yokla()
        self.assertNotIn("TTS", self.oc.gonderilen[-1][1])
        self.oc.yanitla("ses_cat", 1, "Depo kontrolü bitti, her şey temiz.")
        self.bekle_hepsi()
        self.assertEqual(len(self.tg.sesler), 1)
        self.assertEqual(self.tg.sesler[0]["yanitla"], 221)

    def test_kalici_modda_pin_sesle_gonderilmez_ve_tts_hatasinda_metin_gider(self):
        self.oc = _CokTurSessizOC([oturum("ses_cat", "🤖 Telegram Asistanı", 1)])
        self.bot = self.yeni_bot()
        self._kancala(self.bot)
        self.bot.isle(self.metin_guncelleme("/ses ac", uid=230, mid=230))

        # PIN içeren yanıt: metin gider, TTS çağrılmaz ve ses gönderilmez
        self.bot.isle(self.metin_guncelleme("onay durumu nedir", uid=231, mid=231))
        son = time.time() + 5
        while time.time() < son and not self.durum.v.get("izlenen"):
            time.sleep(0.01)
        self.oc.yanitla("ses_cat", 1, "Onay kodu: 4829")
        self.bekle_hepsi()
        self.assertTrue(any("4829" in g["metin"] for g in self.tg.giden))
        self.assertEqual(self.tts_cagrilar, [])
        self.assertEqual(self.tg.sesler, [])

        # TTS hatası: metin yine gider, kalıcı modda her turda gürültülü hata mesajı basılmaz
        self.tg.giden.clear()
        self.tts_hatasi = SES.SesHatasi("TTS bağlantı hatası (ConnectionRefusedError)")
        self.bot.isle(self.metin_guncelleme("kısa bir özet ver", uid=232, mid=232))
        son = time.time() + 5
        while time.time() < son and not self.durum.v.get("izlenen"):
            time.sleep(0.01)
        self.oc.yanitla("ses_cat", 1, "Kısa özet hazır.")
        self.bekle_hepsi()
        self.assertTrue(any("Kısa özet hazır." in g["metin"] for g in self.tg.giden))
        self.assertEqual(self.tg.sesler, [])
        self.assertFalse(any("Sesli yanıt üretilemedi" in g["metin"] for g in self.tg.giden))

    def _ses_dugmesi(self, veri, uid, kim=7):
        self.bot.isle({"update_id": uid, "callback_query": {"id": "q", "data": veri, "from": {"id": kim},
                                                            "message": {"message_id": 55, "chat": {"id": 42}}}})

    def test_dugmeli_menu_ayni_iletide_acar_kapatir(self):
        self.bot.isle(self.metin_guncelleme("/ses", uid=250, mid=250))
        m = self.tg.giden[-1]
        self.assertIn("kapalı", m["metin"])
        ac = m["dugmeler"][0][0]["callback_data"]
        giden = len(self.tg.giden)
        self._ses_dugmesi(ac, 251)
        self._ses_dugmesi(ac, 252)  # çift dokunuş geri almaz
        self.assertTrue(self.bot.kalici_sesli_mod())
        self.assertTrue(A.Durum(self.yol).v["sesli_yanit_modu"])
        mid, metin, dugmeler = self.tg.duzenlenen[-1]
        self.assertEqual(mid, 55)
        self.assertIn("Kalıcı sesli yanıt: açık", metin)
        self._ses_dugmesi(dugmeler[0][0]["callback_data"], 253)
        self.assertFalse(self.bot.kalici_sesli_mod())
        self._ses_dugmesi(ac, 254, kim=8)  # yabancı
        self._ses_dugmesi("sm|0|z", 255)
        self.assertFalse(self.bot.kalici_sesli_mod())
        self._ses_dugmesi("sm|0|x", 256)
        self.assertIsNone(self.tg.duzenlenen[-1][2])
        self.assertEqual(len(self.tg.giden), giden)  # yeni ileti yok

    def test_menu_ayar_kapaliyken_acmaz(self):
        self.ayar["sesli_yanit"] = False
        self.bot.isle(self.metin_guncelleme("/ses", uid=260, mid=260))
        self.assertEqual(len(self.tg.giden[-1]["dugmeler"]), 1)
        self._ses_dugmesi("sm|0|1", 261)
        self.assertFalse(self.bot.kalici_sesli_mod())
        self.assertIn("⚠️", self.tg.duzenlenen[-1][1])

    def test_ayar_sesli_yanit_kapaliysa_kalici_mod_acilmaz_ve_durum_dogrulanir(self):
        self.ayar["sesli_yanit"] = False
        self.bot.isle(self.metin_guncelleme("/ses ac", uid=240, mid=240))
        self.assertFalse(self.bot.kalici_sesli_mod())
        self.assertTrue(any("sesli_yanit" in g["metin"] and "kapalı" in g["metin"] for g in self.tg.giden))

        with self.assertRaises(TypeError):
            A._durum_dogrula({"sesli_yanit_modu": "evet"})


class GuvenliTtsTemizlemeVePinTest(unittest.TestCase):
    def test_kod_uzun_adres_anahtar_ve_parmak_izi_okunmaz(self):
        metin = (
            "İşlem tamamlandı.\n"
            "Komut `git status --short && ls` çalıştı, `bot_dosyasi.py` güncel.\n"
            "Dosya: /" "home/ornek/bellek-projects/bellek-extra/paketler/telegram-yonlendirici/yonlendirici/bot.py\n"
            "Depo: git@" "github.com:ornek/depo.git ve ssh://sunucu.example/yol/proje\n"
            "Anahtar: sk-proj-abc1234567890XYZ9876 ve gh" "p_1234567890abcdefABCDEF1234567890\n"
            "Oturum: ses_d476377c7ffeJzhEaK7IY80HLf\n"
            "Parmak izi: SHA256:abcdef1234567890ABCDEF1234567890 ve AA:BB:CC:DD:EE:FF:11:22:33:44\n"
            "Commit: 3dc9cb9a1b2c3d4e5f6a7b8c9d0e1f2a3b4c5d6e\n"
            "-----BEGIN OPENSSH PRIVATE" " KEY-----\nAAAAB3NzaC1yc2EAAAADAQABAAABAQ\n-----END OPENSSH PRIVATE" " KEY-----\n"
            "Her şey yolunda."
        )
        temiz = SES.tts_metin_temizle(metin)
        self.assertIn("İşlem tamamlandı.", temiz)
        self.assertIn("Her şey yolunda.", temiz)
        self.assertIn("bot_dosyasi.py", temiz)
        for yasak in (
            "git status", "/" "home/ornek/", "git@" "github.com", "ssh://", "sk-proj-", "ghp_",
            "ses_d476377c7ffe", "SHA256:", "AA:BB:CC:DD", "3dc9cb9a1b2c", "PRIVATE KEY", "AAAAB3Nza",
        ):
            self.assertNotIn(yasak, temiz, f"temiz metinde kalmamalıydı: {yasak!r} -> {temiz!r}")

    def test_pin_ve_onay_kodu_seslendirilmez(self):
        for ornek in (
            "Onay kodu: 4829",
            "PIN: 123456",
            "Doğrulama kodunuz 8392, kimseyle paylaşmayın.",
            "4829",
            "Geçici 9182 onay kodu gönderildi.",
        ):
            self.assertTrue(SES.pin_iceriyor(ornek), f"PIN yakalanmalıydı: {ornek!r}")
            self.assertEqual(SES.tts_metin_temizle(ornek), "", f"PIN seslendirilmemeliydi: {ornek!r}")

        for normal in (
            "2026 yılında 629 test geçti.",
            "PIN kurmanız gerekmez.",
            "Sunucu 8890 portunda çalışıyor.",
        ):
            self.assertFalse(SES.pin_iceriyor(normal), f"normal metin PIN sayılmamalıydı: {normal!r}")
            self.assertTrue(SES.tts_metin_temizle(normal))


class KaliciSesliModAlgilamaTest(unittest.TestCase):
    def test_acma_ve_kapatma_dogal_cumleleri(self):
        ac_ornekleri = [
            "Ve ben sesli yanıt vermeyi kes diyene kadar her seferinde ses kaydı da gönder okumak bazen yorucu oluyor",
            "kalıcı sesli yanıtı aç",
            "sesli yanıt modunu aç",
            "sesli modu açar mısın?",
            "bundan sonra hep sesli yanıt ver",
            "bundan sonra her yanıt sesli gelsin",
            "sürekli sesli yanıt istiyorum",
            "ben kapat diyene kadar her seferinde sesli yanıt gönder",
        ]
        for cumle in ac_ornekleri:
            self.assertEqual(SES.kalici_sesli_mod_istegi(cumle), "ac", f"ac bekleniyordu: {cumle!r}")

        kapat_ornekleri = [
            "sesli yanıt vermeyi kes",
            "sesli yanıt vermeyi bırak",
            "sesli yanıt vermeyi durdur",
            "ses kaydı göndermeyi kes",
            "sesli yanıtı kapat",
            "sesli modu kapatır mısın?",
            "kalıcı sesli yanıtı kapat",
            "artık sesli yanıt verme",
            "artık ses gönderme",
            "bundan sonra sesli yanıt verme",
            "bundan sonra sesli olmasın",
            "sesli yanıt artık gelmesin",
        ]
        for cumle in kapat_ornekleri:
            self.assertEqual(SES.kalici_sesli_mod_istegi(cumle), "kapat", f"kapat bekleniyordu: {cumle!r}")

    def test_tek_seferlik_ve_meta_cumleler_kalici_modu_degistirmez(self):
        degistirmeyen = [
            "sesli özetle",
            "bugünkü işleri sesli özetle",
            "ses at",
            "ses kaydı gönder",
            "yanıt sesli olsun",
            "bu sefer sesli istemiyorum",
            "bunu sesli gönderme",
            "sesli yazma",
            "kalıcı sesli yanıt nasıl açılır?",
            "sesli yanıt modu açık mı?",
            "sesli yanıt vermeyi kes deyince ne olur?",
            "`sesli yanıtı kapat`",
            '"sesli yanıt vermeyi kes" metnini ekle',
        ]
        for cumle in degistirmeyen:
            self.assertIsNone(SES.kalici_sesli_mod_istegi(cumle), f"None bekleniyordu: {cumle!r}")

    def test_tek_basina_mi_karma_mi_ayrimi(self):
        self.assertTrue(SES.sadece_kalici_ses_komutu_mu("sesli yanıt vermeyi kes"))
        self.assertTrue(SES.sadece_kalici_ses_komutu_mu("sesli modu kapatır mısın?"))
        self.assertTrue(SES.sadece_kalici_ses_komutu_mu(
            "Ve ben sesli yanıt vermeyi kes diyene kadar her seferinde ses kaydı da gönder okumak bazen yorucu oluyor"
        ))
        self.assertFalse(SES.sadece_kalici_ses_komutu_mu("sesli yanıt vermeyi kes, bugünkü işleri listele"))
        self.assertFalse(SES.sadece_kalici_ses_komutu_mu("bundan sonra hep sesli yanıt ver ve açık görevlerime bak"))
        self.assertFalse(SES.sadece_kalici_ses_komutu_mu("kalıcı sesli yanıtı aç\nBugün ne yaptık?"))


if __name__ == "__main__":
    unittest.main()
