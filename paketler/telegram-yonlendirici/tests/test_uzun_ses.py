"""Uzun ses tanıma, uzun seslendirme, indirme dayanıklılığı ve akışlı multipart testleri (ağ ve ağır model yok)."""

import io
import contextlib
import json
import os
import stat
import sys
import threading
import time
import types
import unittest
import urllib.error
import wave
from pathlib import Path
from unittest import mock

import gecici
from test_denetim import SessizOC
from test_ses import SahteSesTG, SahteYanit
from test_yonlendirici import ayar

from yonlendirici import ayar as A
from yonlendirici import ses as SES
from yonlendirici import stt_isci
from yonlendirici import uzun_ses as UZUN
from yonlendirici.bot import Bot
from yonlendirici.telegram import (
    DOSYA_AZAMI_BAYT,
    IndirmeHatasi,
    Telegram,
    TelegramHata,
    multipart_akis,
    multipart_kodla,
)


def _sahte_wav(sure_sn: float = 1.0, hiz: int = 16000) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(hiz)
        w.writeframes(b"\x00\x00" * int(sure_sn * hiz))
    return buf.getvalue()


class SahteUzunTG(SahteSesTG):
    def __init__(self):
        super().__init__()
        self.belgeler = []

    def ses_gonder(self, chat_id, ogg, yanitla=None, sure=None, dosya_adi="yanit.ogg", aciklama=None):
        if self.ses_hatasi is not None:
            raise self.ses_hatasi
        veri = Path(ogg).read_bytes() if isinstance(ogg, (os.PathLike, str)) else ogg
        with self._kilit:
            self.n += 1
            mid = self.n
            self.sesler.append({
                "chat": chat_id, "ogg": veri, "yol": ogg if isinstance(ogg, Path) else None,
                "yanitla": yanitla, "sure": sure, "dosya_adi": dosya_adi, "aciklama": aciklama, "id": mid,
            })
            return mid

    def belge_gonder(self, chat_id, dosya, dosya_adi="transkript.txt", aciklama=None, yanitla=None,
                     tur="text/plain; charset=utf-8"):
        veri = Path(dosya).read_bytes() if isinstance(dosya, (os.PathLike, str)) else dosya
        with self._kilit:
            self.n += 1
            mid = self.n
            self.belgeler.append({
                "chat": chat_id, "dosya_adi": dosya_adi, "veri": veri,
                "aciklama": aciklama, "yanitla": yanitla, "tur": tur, "id": mid,
            })
            return mid


class IndirmeDayaniklilikTest(unittest.TestCase):
    def test_502_sonrasi_basari_ve_4xx_hemen_hata(self):
        sayac = {"get": 0}
        beklemeler = []

        def opener(req, timeout=30):
            if req.full_url.endswith("/getFile"):
                return SahteYanit(b'{"ok": true, "result": {"file_id": "f1", "file_size": 5, "file_path": "voice/a.oga"}}')
            sayac["get"] += 1
            if sayac["get"] <= 2:
                raise urllib.error.HTTPError(req.full_url, 502, "Bad Gateway", hdrs={}, fp=io.BytesIO(b""))
            return SahteYanit(b"HELLO", headers={"Content-Length": "5"})

        tg = Telegram("123:TOKEN_ABC", opener=opener, uyku=lambda s: beklemeler.append(s))
        with gecici.Klasor() as td:
            hedef = Path(td) / "a.oga"
            tg.dosya_indir("f1", hedef)
            self.assertEqual(hedef.read_bytes(), b"HELLO")
            self.assertEqual(sayac["get"], 3)
            self.assertEqual(beklemeler, [1.0, 2.0])

        # 403 gibi öteki 4xx hemen hata verir (yeniden denemez)
        cagri = {"n": 0}

        def opener_403(req, timeout=30):
            if req.full_url.endswith("/getFile"):
                return SahteYanit(b'{"ok": true, "result": {"file_id": "f2", "file_path": "voice/b.oga"}}')
            cagri["n"] += 1
            raise urllib.error.HTTPError(req.full_url, 403, "Forbidden", hdrs={}, fp=io.BytesIO(b""))

        tg2 = Telegram("123:TOKEN_ABC", opener=opener_403, uyku=lambda s: None)
        with gecici.Klasor() as td:
            with self.assertRaises(IndirmeHatasi) as c:
                tg2.dosya_indir("f2", Path(td) / "b.oga")
            self.assertEqual(c.exception.kod, 403)
            self.assertEqual(cagri["n"], 1)

    def test_yarim_dosya_yeniden_denenir_ve_yarim_kalmaz(self):
        deneme = {"n": 0}

        def opener(req, timeout=30):
            if req.full_url.endswith("/getFile"):
                return SahteYanit(b'{"ok": true, "result": {"file_id": "f1", "file_path": "voice/a.oga"}}')
            deneme["n"] += 1
            if deneme["n"] == 1:
                return SahteYanit(b"HEL", headers={"Content-Length": "5"})
            return SahteYanit(b"HELLO", headers={"Content-Length": "5"})

        tg = Telegram("123:TOKEN_ABC", opener=opener, uyku=lambda s: None)
        with gecici.Klasor() as td:
            hedef = Path(td) / "a.oga"
            tg.dosya_indir("f1", hedef)
            self.assertEqual(hedef.read_bytes(), b"HELLO")
            self.assertEqual(deneme["n"], 2)

        # Her denemede yarım gelirse hata verir ve diskte yarım dosya bırakmaz
        def hep_yarim(req, timeout=30):
            if req.full_url.endswith("/getFile"):
                return SahteYanit(b'{"ok": true, "result": {"file_id": "f1", "file_path": "voice/a.oga"}}')
            return SahteYanit(b"AB", headers={"Content-Length": "10"})

        tg2 = Telegram("123:TOKEN_ABC", opener=hep_yarim, uyku=lambda s: None)
        with gecici.Klasor() as td:
            hedef = Path(td) / "yarim.oga"
            with self.assertRaises(IndirmeHatasi):
                tg2.dosya_indir("f1", hedef)
            self.assertFalse(hedef.exists())

    def test_404_getfile_bir_kez_yenilenir(self):
        getfile_n = {"n": 0}

        def opener(req, timeout=30):
            if req.full_url.endswith("/getFile"):
                getfile_n["n"] += 1
                yol = "voice/eski.oga" if getfile_n["n"] == 1 else "voice/yeni.oga"
                return SahteYanit(json.dumps({"ok": True, "result": {"file_id": "f1", "file_path": yol}}).encode())
            if req.full_url.endswith("eski.oga"):
                raise urllib.error.HTTPError(req.full_url, 404, "Not Found", hdrs={}, fp=io.BytesIO(b""))
            return SahteYanit(b"OK_YENI", headers={"Content-Length": "7"})

        tg = Telegram("123:TOKEN_ABC", opener=opener, uyku=lambda s: None)
        with gecici.Klasor() as td:
            hedef = Path(td) / "x.oga"
            tg.dosya_indir("f1", hedef)
            self.assertEqual(getfile_n["n"], 2)
            self.assertEqual(hedef.read_bytes(), b"OK_YENI")

    def test_akisli_multipart_eski_kodlayiciyla_birebir_ayni(self):
        veri = b"OggS\x00\x01\x02\xff\xfe\r\n--sinir\r\n" + (b"X" * 130000)
        alanlar = {"chat_id": "42", "caption": "1/3", "duration": "95"}
        with gecici.Klasor() as td:
            p = Path(td) / "ses.ogg"
            p.write_bytes(veri)
            eski_govde, eski_tur = multipart_kodla(alanlar, {"voice": ("yanit.ogg", veri, "audio/ogg")}, sinir="SINIR99")
            akis_ac, yeni_tur, boy = multipart_akis(alanlar, {"voice": ("yanit.ogg", p, "audio/ogg")}, sinir="SINIR99")
            self.assertEqual(yeni_tur, eski_tur)
            self.assertEqual(boy, len(eski_govde))
            akis = akis_ac()
            try:
                okunan = b"".join(akis)
            finally:
                akis.close()
            self.assertEqual(okunan, eski_govde)


class BolmeVeOrtusmeTest(unittest.TestCase):
    def test_sessizlikli_bolme_en_uzun_sessizligin_ortasindan_ve_ortusmesiz(self):
        # 210 sn ses; 60-120 aralığında iki sessizlik: [70, 71] (1 sn) ve [95, 99] (4 sn) → orta 97.0
        parcalar = UZUN.parcalari_planla(210.0, [(70.0, 71.0), (95.0, 99.0)], parca_sn=90.0)
        self.assertEqual(len(parcalar), 2)
        self.assertEqual(parcalar[0]["bas"], 0.0)
        self.assertEqual(parcalar[0]["son"], 97.0)
        self.assertFalse(parcalar[0]["ortusme"])
        self.assertEqual(parcalar[1]["bas"], 97.0)
        self.assertEqual(parcalar[1]["son"], 210.0)
        self.assertFalse(parcalar[1]["ortusme"])

    def test_sessizliksiz_bolme_ust_sinir_ve_2sn_ortusme(self):
        parcalar = UZUN.parcalari_planla(250.0, [], parca_sn=90.0)
        self.assertEqual(len(parcalar), 3)
        self.assertEqual((parcalar[0]["bas"], parcalar[0]["son"], parcalar[0]["ortusme"]), (0.0, 120.0, False))
        self.assertEqual((parcalar[1]["bas"], parcalar[1]["son"], parcalar[1]["ortusme"]), (118.0, 238.0, True))
        self.assertEqual((parcalar[2]["bas"], parcalar[2]["son"], parcalar[2]["ortusme"]), (236.0, 250.0, True))

    def test_tam_sinirda_tek_parca(self):
        parcalar = UZUN.parcalari_planla(120.0, [], parca_sn=90.0)
        self.assertEqual(len(parcalar), 1)
        self.assertEqual((parcalar[0]["bas"], parcalar[0]["son"]), (0.0, 120.0))

    def test_ortusme_birlestir_yineleneni_tekillestirir_gercek_tekrari_silmez(self):
        # Çok sözcüklü örtüşme tekilleşir
        self.assertEqual(
            UZUN.ortusme_birlestir("yarın sabah toplantı var", "sabah toplantı var ama geç kalma"),
            "yarın sabah toplantı var ama geç kalma",
        )
        # Gerçek tekrar "evet evet" SİLİNMEZ
        self.assertEqual(UZUN.ortusme_birlestir("tamam dedim evet", "evet devam edelim"), "tamam dedim evet evet devam edelim")
        self.assertEqual(UZUN.ortusme_birlestir("evet evet", "evet evet tamam"), "evet evet evet evet tamam")
        # Örtüşme yoksa hiçbir sözcük düşmez
        self.assertEqual(UZUN.ortusme_birlestir("birinci cümle bitti", "ikinci cümle başladı"),
                         "birinci cümle bitti ikinci cümle başladı")


class SttIsciParcalarTest(unittest.TestCase):
    def test_parcalar_kipi_tek_model_yukler_ve_condition_on_previous_text_false(self):
        yukleme = {"n": 0}
        cagrilar = []

        class SahteModel:
            def __init__(self, ad, **kw):
                yukleme["n"] += 1

            def transcribe(self, ses, **kw):
                cagrilar.append(kw)
                seg = types.SimpleNamespace(text=f"parça {len(cagrilar)}")
                bilgi = types.SimpleNamespace(duration=1.0)
                return [seg], bilgi

        class SahteDizi:
            def astype(self, _dt):
                return self

            def __truediv__(self, _x):
                return [0.0] * 16000

        sahte_fw = types.SimpleNamespace(WhisperModel=SahteModel)
        sahte_np = types.SimpleNamespace(
            int16="i16",
            float32="f32",
            frombuffer=lambda b, dtype=None: SahteDizi(),
        )
        girdi = io.StringIO('{"dosya": "a.wav"}\n{"dosya": "b.wav"}\n')
        cikti = io.StringIO()
        with mock.patch.dict(sys.modules, {"faster_whisper": sahte_fw, "numpy": sahte_np}), \
                mock.patch.object(stt_isci, "pcm_coz", return_value=b"\x00\x01" * 100):
            rc = stt_isci.parcalar_coz(girdi=girdi, cikti=cikti)
        self.assertEqual(rc, 0)
        self.assertEqual(yukleme["n"], 1)  # model yalnız 1 kez yüklendi
        satirlar = [json.loads(s) for s in cikti.getvalue().splitlines()]
        self.assertEqual([s["text"] for s in satirlar], ["parça 1", "parça 2"])
        self.assertTrue(all(kw.get("condition_on_previous_text") is False for kw in cagrilar))

        # Tek dosyalı eski kip condition_on_previous_text geçirmez
        cagrilar.clear()
        with mock.patch.dict(sys.modules, {"faster_whisper": sahte_fw, "numpy": sahte_np}), \
                mock.patch.object(stt_isci, "pcm_coz", return_value=b"\x00\x01" * 100):
            sonuc = stt_isci.ses_coz("tek.wav")
        self.assertEqual(sonuc["text"], "parça 1")
        self.assertNotIn("condition_on_previous_text", cagrilar[0])


class UzunSttHataVeKurtarmaTest(unittest.TestCase):
    def _is_hazirla(self, kok: Path, parcalar: list[dict], model: str = "whisper") -> Path:
        is_d = kok / "stt_test"
        is_d.mkdir(mode=0o700, parents=True, exist_ok=True)
        (is_d / "ozgun.ogg").write_bytes(b"OggS-test")
        UZUN.is_yaz(is_d, {
            "tur": "stt", "kimlik": "stt_test", "olusturma_ts": time.time(),
            "model": model, "dosya": "ozgun.ogg", "sure_sn": 200.0, "parcalar": parcalar,
        })
        return is_d

    def test_isci_cokmesi_yeniden_baslatir_ve_parca_hatasi_isareti(self):
        with gecici.Klasor() as td:
            parcalar = [
                {"no": 0, "bas": 0.0, "son": 90.0, "ortusme": False},
                {"no": 1, "bas": 90.0, "son": 180.0, "ortusme": False},
                {"no": 2, "bas": 180.0, "son": 200.0, "ortusme": False},
            ]
            is_d = self._is_hazirla(Path(td), parcalar)
            denemeler = {0: 0, 1: 0, 2: 0}
            kapatildi = {"n": 0}

            class SahteIsci:
                def coz(self, dosya: Path, sure: float, dur_istegi=None):
                    no = int(dosya.stem.split("_")[1])
                    denemeler[no] += 1
                    if no == 0 and denemeler[0] == 1:
                        raise SES.SesHatasi("işçi beklenmedik biçimde kapandı")
                    if no == 1:
                        raise SES.SesHatasi("parça zaman aşımı")
                    return {"text": f"metin {no}", "duration": 10.0}

                def kapat(self, zorla=False):
                    if zorla:
                        kapatildi["n"] += 1

            def sahte_cikar(src, b, s, dst):
                Path(dst).write_bytes(b"WAV")
                return Path(dst)

            sonuc = UZUN.uzun_stt_calistir(
                is_d, ayar(), whisper_isci_ac=SahteIsci, parca_cikar_fn=sahte_cikar,
            )
            self.assertEqual(denemeler[0], 2)  # 1 çökme → yeniden başlatılıp 2. denemede başardı
            self.assertEqual(denemeler[1], 3)  # 3 kez denendi → işaret kaldı
            self.assertEqual(denemeler[2], 1)  # 3. parça korundu
            self.assertGreaterEqual(kapatildi["n"], 4)
            self.assertIn("metin 0", sonuc["text"])
            self.assertIn("[… 01:30-03:00 arası çözülemedi]", sonuc["text"])
            self.assertIn("metin 2", sonuc["text"])
            self.assertEqual(sonuc["hatali_parca"], 1)
            # Geçici wav dosyaları silinmiş olmalı
            self.assertEqual(list(is_d.glob("parca_*.wav")), [])

    def test_cozum_ortasinda_dur_ve_yeniden_baslama(self):
        with gecici.Klasor() as td:
            parcalar = [
                {"no": 0, "bas": 0.0, "son": 90.0, "ortusme": False},
                {"no": 1, "bas": 90.0, "son": 180.0, "ortusme": False},
            ]
            is_d = self._is_hazirla(Path(td), parcalar)
            dur = threading.Event()
            cozulen = []

            class SahteIsci:
                def coz(self, dosya: Path, sure: float, dur_istegi=None):
                    no = int(dosya.stem.split("_")[1])
                    cozulen.append(no)
                    if no == 0:
                        dur.set()  # 0. parça bitince dur isteği gelsin
                    return {"text": f"parca_{no}", "duration": 90.0}

                def kapat(self, zorla=False):
                    pass

            def sahte_cikar(src, b, s, dst):
                Path(dst).write_bytes(b"WAV")
                return Path(dst)

            with self.assertRaises(SES.SesHatasi):
                UZUN.uzun_stt_calistir(is_d, ayar(), dur_istegi=dur, whisper_isci_ac=SahteIsci, parca_cikar_fn=sahte_cikar)
            self.assertEqual(cozulen, [0])

            # Yeniden başlama: 0. parça tekrar çözülmeden yalnız 1. parça çözülür
            dur.clear()
            sonuc = UZUN.uzun_stt_calistir(is_d, ayar(), dur_istegi=dur, whisper_isci_ac=SahteIsci, parca_cikar_fn=sahte_cikar)
            self.assertEqual(cozulen, [0, 1])
            self.assertEqual(sonuc["text"], "parca_0 parca_1")

    def test_tinyasr_uzun_yol(self):
        with gecici.Klasor() as td:
            parcalar = [
                {"no": 0, "bas": 0.0, "son": 90.0, "ortusme": False},
                {"no": 1, "bas": 90.0, "son": 180.0, "ortusme": False},
            ]
            is_d = self._is_hazirla(Path(td), parcalar, model="tinyasr")
            cagrilar = []

            def sahte_tiny(dosya, g, dur):
                no = int(Path(dosya).stem.split("_")[1])
                cagrilar.append(no)
                return {"metin": f"tiny_{no}", "sure_sn": 90.0, "sn": 0.1, "tepe_mb": 100.0, "cikis": 0, "hata": None}

            sonuc = UZUN.uzun_stt_calistir(
                is_d, ayar(), tinyasr_coz_fn=sahte_tiny,
                parca_cikar_fn=lambda src, b, s, dst: (Path(dst).write_bytes(b"W"), Path(dst))[1],
            )
            self.assertEqual(cagrilar, [0, 1])
            self.assertEqual(sonuc["text"], "tiny_0 tiny_1")
            self.assertEqual(sonuc["cozen"], "tinyasr")

    def _tinyasr_bozuk_kos(self, bozuk, whisper_calisir=True):
        with gecici.Klasor() as td:
            parcalar = [
                {"no": 0, "bas": 0.0, "son": 90.0, "ortusme": False},
                {"no": 1, "bas": 90.0, "son": 180.0, "ortusme": False},
            ]
            is_d = self._is_hazirla(Path(td), parcalar, model="tinyasr")
            cagrilar, kapanan = [], []

            def sahte_tiny(dosya, g, dur):
                no = int(Path(dosya).stem.split("_")[1])
                cagrilar.append(f"t{no}")
                if no in bozuk:
                    return {"metin": None, "cikis": 127, "hata": "ses bulunamadı"}
                return {"metin": f"tiny_{no}", "cikis": 0, "hata": None}

            class SahteIsci:
                def coz(self, dosya, sure, dur_istegi=None):
                    cagrilar.append(f"w{int(Path(dosya).stem.split('_')[1])}")
                    if not whisper_calisir:
                        raise SES.SesHatasi("işçi başlatılamadı")
                    return {"text": "yedek", "duration": 90.0}

                def kapat(self, zorla=False):
                    kapanan.append(zorla)

            sonuc = UZUN.uzun_stt_calistir(
                is_d, ayar(), tinyasr_coz_fn=sahte_tiny, whisper_isci_ac=SahteIsci,
                parca_cikar_fn=lambda src, b, s, dst: (Path(dst).write_bytes(b"W"), Path(dst))[1],
            )
            return sonuc, cagrilar, kapanan, UZUN.sonuclari_oku(is_d)

    def test_tinyasr_cozemedigi_parcada_whispera_duser(self):
        sonuc, cagrilar, kapanan, _ = self._tinyasr_bozuk_kos({1})
        self.assertEqual(cagrilar, ["t0", "t1", "t1", "w1"])
        self.assertEqual((sonuc["text"], sonuc["hatali_parca"]), ("tiny_0 yedek", 0))
        self.assertEqual(sonuc["cozen"], "tinyasr+whisper-turbo")
        self.assertEqual(kapanan, [False])

        sonuc, _, _, _ = self._tinyasr_bozuk_kos({0, 1})
        self.assertEqual(sonuc["cozen"], "whisper-turbo")

    def test_iki_motor_da_cozemezse_neden_ikisini_de_soyler(self):
        sonuc, _, _, kayitlar = self._tinyasr_bozuk_kos({0, 1}, whisper_calisir=False)
        self.assertEqual(sonuc["hatali_parca"], 2)
        self.assertEqual(kayitlar[0]["hata"], "tinyasr: ses bulunamadı; whisper: işçi başlatılamadı")


class BotUzunSesEntegrasyonTest(unittest.TestCase):
    def setUp(self):
        self._botlar = []
        self._onceki = set(threading.enumerate())

    @contextlib.contextmanager
    def _gecici(self):
        with gecici.Klasor() as td:
            try:
                yield td
            finally:  # botun arka plan işleri klasöre yazar; bitmeden silmek yarıştır
                for b in self._botlar:
                    b.dur_istegi.set()
                son = time.monotonic() + 15
                while (kalan := [t for t in threading.enumerate() if t not in self._onceki]) and time.monotonic() < son:
                    kalan[0].join(0.2)
            self.assertEqual(kalan, [], "arka plan işi bitmedi")

    def tearDown(self):
        for b in self._botlar:
            b.dur_istegi.set()

    def _bot_kur(self, td: str, ek_ayar: dict | None = None):
        tg = SahteUzunTG()
        oc = SessizOC([])
        ay = ayar()
        if ek_ayar:
            ay.update(ek_ayar)
        durum = A.Durum(Path(td) / "durum" / "durum.json")
        durum.v["chat_id"] = 42
        durum.v["user_id"] = 7
        bot = Bot(tg, oc, ay, durum, uyku=lambda s: None, izleme_aralik=0.01)
        self._botlar.append(bot)
        return bot, tg, oc

    def test_20mb_ustu_ileti_ve_indirme_vs_stt_hata_ayrimi(self):
        with self._gecici() as td:
            bot, tg, _ = self._bot_kur(td)
            # 25 MB, 3000 sn ses → oranla 20 MB ≈ 40 dk
            bot._ses_isle({"file_id": "f_big", "file_size": 25 * 1024 * 1024, "duration": 3000}, 10, None, None)
            mesaj = tg.giden[-1]["metin"]
            self.assertIn("25.0 MB", mesaj)
            self.assertIn("20 MB", mesaj)
            self.assertIn("40 dk", mesaj)
            self.assertIn("bölüp", mesaj)

            # İndirme hatası ayrı ileti verir
            tg.indirme_hatasi = IndirmeHatasi("dosya_indir: HTTP 502", kod=502)
            bot._ses_isle({"file_id": "f_err", "file_size": 100, "duration": 10}, 11, None, None)
            self.assertIn("indirilemedi", tg.giden[-1]["metin"])

            # STT hatası ayrı ileti verir
            tg.indirme_hatasi = None
            bot.stt_coz = lambda d: (_ for _ in ()).throw(SES.SesHatasi("boom"))
            bot.uzun_ses.sure_bul_fn = lambda d: 10.0
            bot._ses_isle({"file_id": "f_stt", "file_size": 100, "duration": 10}, 12, None, None)
            self.assertIn("çözülemedi", tg.giden[-1]["metin"])

    def test_iki_uzun_is_sirasi_ve_kisa_ileti_beklemez(self):
        with self._gecici() as td:
            bot, tg, oc = self._bot_kur(td)
            ilk_basladi = threading.Event()
            devam_et = threading.Event()
            sirasi = []

            class BekleyenIsci:
                def coz(self, dosya: Path, sure: float, dur_istegi=None):
                    ilk_basladi.set()
                    devam_et.wait(timeout=5.0)
                    sirasi.append(dosya.parent.name)
                    return {"text": "uzun metin", "duration": 100.0}

                def kapat(self, zorla=False):
                    pass

            bot.uzun_ses.whisper_isci_ac = BekleyenIsci
            bot.uzun_ses.sure_bul_fn = lambda d: 200.0
            bot.uzun_ses.sessizlik_bul_fn = lambda d: ([(90.0, 92.0)], 200.0)
            bot.uzun_ses.parca_cikar_fn = lambda src, b, s, dst: (Path(dst).write_bytes(b"W"), Path(dst))[1]

            bot._ses_isle({"file_id": "u1", "duration": 200}, 20, None, None)
            self.assertTrue(ilk_basladi.wait(timeout=3.0))
            bot._ses_isle({"file_id": "u2", "duration": 200}, 21, None, None)

            # İkinci iş sırada beklediğini bildirir
            self.assertTrue(any("sıraya eklendi" in g["metin"] for g in tg.giden))

            # Uzun iş çalışırken yazılı kısa ileti HİÇ BEKLEMEDEN asistana gider
            bot.isle({"update_id": 99, "message": {
                "message_id": 22, "chat": {"id": 42, "type": "private"},
                "from": {"id": 7}, "text": "kısa yazılı mesaj",
            }})
            self.assertTrue(any("kısa yazılı mesaj" in m[1] for m in oc.gonderilen))

            # Uzun işleri serbest bırak ve bitmelerini bekle
            devam_et.set()
            son = time.monotonic() + 5.0
            while (len(sirasi) < 4 or bot.uzun_ses._isleri_listele("stt")) and time.monotonic() < son:
                time.sleep(0.05)
            bot.dur_istegi.set()
            if bot.uzun_ses._calisan_t is not None:
                bot.uzun_ses._calisan_t.join(timeout=2.0)
            # İlk işin 2 parçası bitmeden ikinci işin parçası başlamaz (sıralı)
            self.assertEqual(len(sirasi), 4)
            self.assertEqual(sirasi[0], sirasi[1])
            self.assertEqual(sirasi[2], sirasi[3])
            self.assertNotEqual(sirasi[0], sirasi[2])

    def test_uzun_metin_dosya_teslimi_ve_onay_sayilmaz_ve_pin_arsivlenmez(self):
        with self._gecici() as td:
            arsiv_kok = Path(td) / "ses_arsivi"
            bot, tg, oc = self._bot_kur(td, {
                "ses": {"uzun_metin_karakter": 100, "arsiv": {"acik": True, "dizin": str(arsiv_kok)}},
            })
            uzun_soz = " ".join(f"kelime{i}" for i in range(40))  # >100 karakter

            class SahteIsci:
                def coz(self, dosya, sure, dur_istegi=None):
                    return {"text": uzun_soz, "duration": 100.0}

                def kapat(self, zorla=False):
                    pass

            bot.uzun_ses.whisper_isci_ac = SahteIsci
            bot.uzun_ses.sure_bul_fn = lambda d: 150.0
            bot.uzun_ses.sessizlik_bul_fn = lambda d: ([], 150.0)
            bot.uzun_ses.parca_cikar_fn = lambda src, b, s, dst: (Path(dst).write_bytes(b"W"), Path(dst))[1]

            # Onaylar.yazili çağrılmamalı (uzun ses onay/"evet" sayılmaz)
            onay_cagrildi = []
            bot.onaylar.yazili = lambda *a, **k: (onay_cagrildi.append(a), "")[1]

            with mock.patch("yonlendirici.ses_arsivi._TMP_KOK", None):
                bot._ses_isle({"file_id": "u_uzun", "duration": 150}, 30, None, None)
                son = time.monotonic() + 5.0
                while not oc.gonderilen and time.monotonic() < son:
                    time.sleep(0.05)

                self.assertEqual(onay_cagrildi, [])
                self.assertEqual(len(tg.belgeler), 1)
                self.assertIn("transkript_30.txt", tg.belgeler[0]["dosya_adi"])
                self.assertIn("kelime0", tg.belgeler[0]["veri"].decode("utf-8"))
                self.assertIn("tamamını", oc.gonderilen[-1][1])
                # Yerel 0600 dosya yazılmış olmalı
                satir = [s for s in oc.gonderilen[-1][1].splitlines() if s.startswith("Dosya: ")][0]
                dosya_yol = Path(satir.split("Dosya: ", 1)[1].strip())
                self.assertTrue(dosya_yol.is_file())
                self.assertEqual(stat.S_IMODE(dosya_yol.stat().st_mode), 0o600)

                # PIN içeren uzun ses arşivlenmez
                arsiv_once = list(arsiv_kok.glob("*")) if arsiv_kok.exists() else []
                oc_once = len(oc.gonderilen)

                class PinIsci:
                    def coz(self, dosya, sure, dur_istegi=None):
                        return {"text": "pin kodu 482915", "duration": 100.0}

                    def kapat(self, zorla=False):
                        pass

                bot.uzun_ses.whisper_isci_ac = PinIsci
                bot._ses_isle({"file_id": "u_pin", "duration": 150}, 31, None, None)
                son = time.monotonic() + 5.0
                while len(oc.gonderilen) == oc_once and time.monotonic() < son:
                    time.sleep(0.05)
                arsiv_sonra = list(arsiv_kok.glob("*")) if arsiv_kok.exists() else []
                self.assertEqual(len(arsiv_sonra), len(arsiv_once))

    def test_teslim_oncesi_ve_sonrasi_yeniden_baslama_ve_7_gun_temizlik(self):
        with self._gecici() as td:
            bot, tg, oc = self._bot_kur(td)
            # Yankısı yapılmış ama yönlendirmesi yarım kalmış iş
            _, is_d = UZUN.is_dizini_olustur(bot.durum.yol.parent, "stt")
            (is_d / "ozgun.ogg").write_bytes(b"OggS")
            UZUN.is_yaz(is_d, {
                "tur": "stt", "kimlik": is_d.name, "olusturma_ts": time.time(),
                "mid": 50, "oturum": None, "aciklama": None, "rt": None, "kim": 7,
                "isaret": "", "tarih": 1700000000, "ses_turu": "voice", "ses_obj": {},
                "model": "whisper", "dosya": "ozgun.ogg", "sure_sn": 150.0,
                "parcalar": [{"no": 0, "bas": 0.0, "son": 150.0, "ortusme": False}],
                "teslim": {"yanki": True, "arsiv": True, "yonlendir": False, "transkript_yol": None},
            })
            UZUN.sonuc_ekle(is_d, {"no": 0, "bas": 0.0, "son": 150.0, "metin": "kurtarılan metin", "hata": None})

            # 8 günlük eski yarım iş
            _, eski_d = UZUN.is_dizini_olustur(bot.durum.yol.parent, "stt")
            UZUN.is_yaz(eski_d, {
                "tur": "stt", "kimlik": eski_d.name, "olusturma_ts": time.time() - 8 * 86400,
                "mid": 49, "model": "whisper", "dosya": "ozgun.ogg", "parcalar": [],
            })

            bot.uzun_ses.baslat()
            son = time.monotonic() + 5.0
            while is_d.exists() and time.monotonic() < son:
                time.sleep(0.05)

            self.assertFalse(eski_d.exists())
            self.assertTrue(any("7 günden eski" in g["metin"] for g in tg.giden))
            # Yankı ikinci kez gönderilmedi, yönlendirme tamamlandı, iş dizini silindi
            self.assertFalse(any("🎤 kurtarılan metin" in g["metin"] for g in tg.giden))
            self.assertTrue(any("kurtarılan metin" in m[1] for m in oc.gonderilen))
            self.assertFalse(is_d.exists())


class UzunTtsTest(unittest.TestCase):
    def test_tts_parcala_eksiksiz_ve_otomatik_sinir_ve_pin(self):
        # PIN içeriyorsa boş
        self.assertEqual(UZUN.tts_parcala("PIN kodunuz 482915."), [])

        # Uzun metinde tek sözcük düşmez
        cumleler = [f"Bu {i}. cümledir ve yeterince uzundur." for i in range(1, 25)]
        metin = " ".join(cumleler)
        parcalar = UZUN.tts_parcala(metin, parca_boyu=120, azami_toplam=0)
        self.assertGreater(len(parcalar), 2)
        self.assertEqual(" ".join(parcalar), metin)
        self.assertTrue(all(len(p) <= 120 for p in parcalar))

        # Sığmayan tek cümle virgül/boşluktan bölünür, metin düşmez
        uzun_cumle = ", ".join(f"bölüm {i}" for i in range(30))
        p2 = UZUN.tts_parcala(uzun_cumle, parca_boyu=60, azami_toplam=0)
        self.assertGreater(len(p2), 2)
        self.assertEqual(" ".join(p2).replace(" ,", ","), uzun_cumle)

        # Otomatik yanıtta 6000 (burada 150) üstü kesilip "Devamı yazılı iletide." eklenir
        p_oto = UZUN.tts_parcala(metin, parca_boyu=120, azami_toplam=150, devam_notu=True)
        self.assertTrue(p_oto[-1].endswith(UZUN.DEVAM_NOTU))

    def test_dosya_bolme_ve_sirali_gonderim_ve_kismi_hata(self):
        with gecici.Klasor() as td:
            tg = SahteUzunTG()
            oc = SessizOC([])
            ay = ayar()
            ay["tts_azami_karakter"] = 60
            durum = A.Durum(Path(td) / "durum" / "durum.json")
            durum.v["chat_id"] = 42
            durum.v["user_id"] = 7
            bot = Bot(tg, oc, ay, durum, uyku=lambda s: None)

            wav = _sahte_wav(1.0)
            bot.uzun_ses.wav_uret_fn = lambda m: wav
            bot.uzun_ses.opus_cevir_fn = lambda w, dst: (Path(dst).write_bytes(b"OggS" + b"a" * 30), Path(dst))[1]
            bot.uzun_ses.birlestir_fn = lambda xs, dst: (
                Path(dst).write_bytes(b"".join(Path(x).read_bytes() for x in xs)), Path(dst)
            )[1]

            metin = "Birinci cümle burada biter. İkinci cümle de burada biter. Üçüncü cümle burada biter. Dördüncü cümle son."
            orijinal = UZUN.uzun_tts_calistir

            def kucuk_sinirli(*a, **k):
                k["azami_bayt"] = 50
                return orijinal(*a, **k)

            with mock.patch.object(UZUN, "uzun_tts_calistir", side_effect=kucuk_sinirli):
                bot._sesli_yanit_gonder("s1", metin, 77, hata_bildir=True)

            self.assertGreaterEqual(len(tg.sesler), 2)
            toplam = len(tg.sesler)
            self.assertEqual([s["aciklama"] for s in tg.sesler], [f"{i}/{toplam}" for i in range(1, toplam + 1)])

            # 2. parçada hata: 3 kez denenir, o ana dek üretilen 1. parça ve açık uyarı gider
            tg.sesler.clear()
            tg.giden.clear()
            cagri = {"n": 0}

            def ikinci_hatali(m):
                cagri["n"] += 1
                if cagri["n"] >= 2:
                    raise SES.SesHatasi("EMA çöktü")
                return wav

            bot.uzun_ses.wav_uret_fn = ikinci_hatali
            bot._sesli_yanit_gonder("s1", metin, 78, hata_bildir=True)
            self.assertEqual(len(tg.sesler), 1)
            self.assertTrue(any("2. parçada durdu" in g["metin"] for g in tg.giden))

    def test_uzun_tts_yeniden_baslama_kaldigi_parcadan_surer(self):
        with gecici.Klasor() as td:
            is_d = Path(td) / "tts_is"
            is_d.mkdir(mode=0o700)
            UZUN.is_yaz(is_d, {
                "tur": "tts", "kimlik": "tts_is", "olusturma_ts": time.time(),
                "parcalar": ["Birinci parça.", "İkinci parça."], "gonderilen": 0,
            })
            wav = _sahte_wav(1.0)
            dur = threading.Event()
            uretilen = []

            def wav_al(m):
                uretilen.append(m)
                if len(uretilen) == 1:
                    dur.set()
                return wav

            opus = lambda w, dst: (Path(dst).write_bytes(b"OggS1234"), Path(dst))[1]
            birlestir = lambda xs, dst: (Path(dst).write_bytes(b"".join(Path(x).read_bytes() for x in xs)), Path(dst))[1]

            with self.assertRaises(SES.SesHatasi):
                UZUN.uzun_tts_calistir(is_d, ayar(), dur_istegi=dur, wav_uret_fn=wav_al, opus_cevir_fn=opus, birlestir_fn=birlestir)
            self.assertEqual(uretilen, ["Birinci parça."])

            dur.clear()
            sonuc = UZUN.uzun_tts_calistir(is_d, ayar(), dur_istegi=dur, wav_uret_fn=wav_al, opus_cevir_fn=opus, birlestir_fn=birlestir)
            self.assertEqual(uretilen, ["Birinci parça.", "İkinci parça."])
            self.assertEqual(len(sonuc["dosyalar"]), 1)

    def test_oncelikli_kilit_kisa_ise_oncelik_verir(self):
        kilit = UZUN.OncelikliKilit()
        olaylar = []
        uzun_aldi = threading.Event()
        kisa_bekliyor = threading.Event()

        def uzun_is():
            with kilit.uzun():
                olaylar.append("uzun1")
                uzun_aldi.set()
                kisa_bekliyor.wait(timeout=2.0)
                time.sleep(0.05)
            # İkinci parça kısa işten sonra girmeli
            with kilit.uzun():
                olaylar.append("uzun2")

        def kisa_is():
            uzun_aldi.wait(timeout=2.0)
            kisa_bekliyor.set()
            with kilit.kisa():
                olaylar.append("kisa")

        t1 = threading.Thread(target=uzun_is)
        t2 = threading.Thread(target=kisa_is)
        t1.start()
        t2.start()
        t1.join(timeout=3.0)
        t2.join(timeout=3.0)
        self.assertEqual(olaylar, ["uzun1", "kisa", "uzun2"])


class DenetciCliTest(unittest.TestCase):
    def test_cli_coz_ve_seslendir(self):
        with gecici.Klasor() as td:
            ses_yol = Path(td) / "girdi.ogg"
            ses_yol.write_bytes(b"OggS")
            metin_yol = Path(td) / "metin.txt"
            metin_yol.write_text("Merhaba dünya. Bu bir deneme metnidir.", encoding="utf-8")
            cikti_d = Path(td) / "cikti"

            buf = io.StringIO()
            with mock.patch.object(UZUN, "uzun_stt_calistir", return_value={
                "text": "cli metni", "duration": 180.0, "parca_sayisi": 2, "hatali_parca": 0, "parcalar": [],
            }), mock.patch("sys.stdout", buf):
                rc = UZUN._cli(["coz", str(ses_yol), "--model", "whisper"])
            self.assertEqual(rc, 0)
            v = json.loads(buf.getvalue())
            self.assertTrue(v["ok"])
            self.assertEqual(v["metin"], "cli metni")

            buf2 = io.StringIO()
            with mock.patch.object(UZUN, "uzun_tts_calistir", return_value={
                "dosyalar": [{"yol": cikti_d / "cikti_001.ogg", "sure_sn": 2.5, "bayt": 100}],
                "sure_sn": 2.5, "kismi_hata": None,
            }), mock.patch("sys.stdout", buf2):
                rc2 = UZUN._cli(["seslendir", str(metin_yol), "--cikti", str(cikti_d)])
            self.assertEqual(rc2, 0)
            v2 = json.loads(buf2.getvalue())
            self.assertTrue(v2["ok"])
            self.assertEqual(len(v2["dosyalar"]), 1)


class DenetimTur2Test(unittest.TestCase):
    def setUp(self):
        self._botlar = []

    def tearDown(self):
        for b in self._botlar:
            b.dur_istegi.set()
            if b.uzun_ses._calisan_t is not None:
                b.uzun_ses._calisan_t.join(timeout=2.0)

    def _bot_kur(self, td: str, ek_ayar: dict | None = None):
        tg = SahteUzunTG()
        oc = SessizOC([])
        ay = ayar()
        if ek_ayar:
            ay.update(ek_ayar)
        durum = A.Durum(Path(td) / "durum" / "durum.json")
        durum.v["chat_id"] = 42
        durum.v["user_id"] = 7
        bot = Bot(tg, oc, ay, durum, uyku=lambda s: None, izleme_aralik=0.01)
        bot.uzun_ses._stt_hata_bekleme = (0.05, 0.05)
        bot.uzun_ses._yanki_bekleme = (0.01, 0.01)
        bot.uzun_ses._tts_gonder_bekleme = (0.01, 0.01, 0.01)
        self._botlar.append(bot)
        return bot, tg, oc

    def test_1_stt_dongusu_sonsuz_dongu_olmaz_ve_siradaki_isi_tutmaz(self):
        with gecici.Klasor() as td:
            bot, tg, oc = self._bot_kur(td)
            _, d1 = UZUN.is_dizini_olustur(bot.durum.yol.parent, "stt")
            (d1 / "ozgun.ogg").write_bytes(b"1")
            UZUN.is_yaz(d1, {"tur": "stt", "kimlik": d1.name, "olusturma_ts": 1.0, "mid": 101,
                             "model": "whisper", "dosya": "ozgun.ogg", "sure_sn": 150.0, "parcalar": []})
            _, d2 = UZUN.is_dizini_olustur(bot.durum.yol.parent, "stt")
            (d2 / "ozgun.ogg").write_bytes(b"2")
            UZUN.is_yaz(d2, {"tur": "stt", "kimlik": d2.name, "olusturma_ts": 2.0, "mid": 102,
                             "model": "whisper", "dosya": "ozgun.ogg", "sure_sn": 150.0,
                             "parcalar": [{"no": 0, "bas": 0.0, "son": 150.0, "ortusme": False}]})
            UZUN.sonuc_ekle(d2, {"no": 0, "bas": 0.0, "son": 150.0, "metin": "ikinci iş bitti", "hata": None})

            olaylar = []
            orijinal = bot.uzun_ses._stt_isi_isle

            def sahte_isle(is_d: Path):
                olaylar.append(is_d.name)
                if is_d == d1:
                    raise OSError("disk dolu")
                orijinal(is_d)

            bot.uzun_ses._stt_isi_isle = sahte_isle
            bot.uzun_ses._stt_isci_baslat()
            son = time.monotonic() + 5.0
            while (d1.exists() or d2.exists()) and time.monotonic() < son:
                time.sleep(0.02)

            self.assertFalse(d1.exists())
            self.assertFalse(d2.exists())
            self.assertEqual(olaylar.count(d1.name), 3)
            # d1 ilk hatada beklerken d2 hemen işlendi (d1'in 3. denemesinden önce)
            self.assertLess(olaylar.index(d2.name), len(olaylar) - 1)
            self.assertTrue(any("3 kez başarısız" in g["metin"] for g in tg.giden))
            self.assertTrue(any("ikinci iş bitti" in m[1] for m in oc.gonderilen))

    def test_2_uyandirma_yarisi_kilit_altinda(self):
        with gecici.Klasor() as td:
            bot, _, oc = self._bot_kur(td)
            # İşçi boş döngüden çıkarken aynı kilit altında _calisan_t=None yapılır;
            # hemen ardından eklenen iş yeni işçi başlatır ve tamamlanır.
            bot.uzun_ses._stt_isci_baslat()
            if bot.uzun_ses._calisan_t is not None:
                bot.uzun_ses._calisan_t.join(timeout=2.0)
            self.assertIsNone(bot.uzun_ses._calisan_t)

            _, d = UZUN.is_dizini_olustur(bot.durum.yol.parent, "stt")
            (d / "ozgun.ogg").write_bytes(b"X")
            UZUN.is_yaz(d, {"tur": "stt", "kimlik": d.name, "olusturma_ts": time.time(), "mid": 201,
                            "model": "whisper", "dosya": "ozgun.ogg", "sure_sn": 150.0,
                            "parcalar": [{"no": 0, "bas": 0.0, "son": 150.0, "ortusme": False}]})
            UZUN.sonuc_ekle(d, {"no": 0, "bas": 0.0, "son": 150.0, "metin": "yarış yok", "hata": None})
            bot.uzun_ses._stt_isci_baslat()
            son = time.monotonic() + 3.0
            while d.exists() and time.monotonic() < son:
                time.sleep(0.02)
            self.assertFalse(d.exists())
            self.assertTrue(any("yarış yok" in m[1] for m in oc.gonderilen))

    def test_3_parca_cikar_hatasi_yalniz_o_parcayi_etkiler_ve_tumu_hataliysa_asistana_gitmez(self):
        with gecici.Klasor() as td:
            is_d = Path(td) / "stt_cikar"
            is_d.mkdir(mode=0o700)
            (is_d / "ozgun.ogg").write_bytes(b"OggS")
            parcalar = [
                {"no": 0, "bas": 0.0, "son": 90.0, "ortusme": False},
                {"no": 1, "bas": 90.0, "son": 180.0, "ortusme": False},
            ]
            UZUN.is_yaz(is_d, {"tur": "stt", "kimlik": "stt_cikar", "olusturma_ts": time.time(),
                               "model": "whisper", "dosya": "ozgun.ogg", "sure_sn": 180.0, "parcalar": parcalar})

            class SahteIsci:
                def coz(self, dosya, sure, dur_istegi=None):
                    return {"text": "sağlam parça", "duration": 90.0}

                def kapat(self, zorla=False):
                    pass

            def cikar_birinci_bozuk(src, b, s, dst):
                if b >= 90.0:
                    raise OSError("ffmpeg bozuk")
                Path(dst).write_bytes(b"W")
                return Path(dst)

            res = UZUN.uzun_stt_calistir(is_d, ayar(), whisper_isci_ac=SahteIsci, parca_cikar_fn=cikar_birinci_bozuk)
            self.assertIn("sağlam parça", res["text"])
            self.assertIn("çözülemedi", res["text"])
            self.assertEqual(res["hatali_parca"], 1)

            # Bütün parçalar hatalıysa asistana gitmez, "çözülemedi" iletisi verilir
            bot, tg, oc = self._bot_kur(td)
            _, d_tum = UZUN.is_dizini_olustur(bot.durum.yol.parent, "stt")
            (d_tum / "ozgun.ogg").write_bytes(b"OggS")
            UZUN.is_yaz(d_tum, {"tur": "stt", "kimlik": d_tum.name, "olusturma_ts": time.time(), "mid": 301,
                                "model": "whisper", "dosya": "ozgun.ogg", "sure_sn": 180.0, "parcalar": parcalar})
            bot.uzun_ses.whisper_isci_ac = SahteIsci
            bot.uzun_ses.parca_cikar_fn = lambda src, b, s, dst: (_ for _ in ()).throw(OSError("bozuk"))
            bot.uzun_ses._stt_isi_isle(d_tum)
            self.assertEqual(oc.gonderilen, [])
            self.assertTrue(any("çözülemedi" in g["metin"] for g in tg.giden))
            self.assertFalse(d_tum.exists())

    def test_4_ve_5_whisper_isci_stderr_devnull_ve_systemd_unit_stop(self):
        import subprocess as sp

        cmd = UZUN.whisper_parcalar_komutu(ayar(), systemd_var=True)
        unit_arg = [a for a in cmd if a.startswith("--unit=")]
        self.assertEqual(len(unit_arg), 1)

        yakalanan = {}
        durdurulan = []

        class SahtePopen:
            pid = 99999
            stdin = io.BytesIO()
            stdout = io.BytesIO()

            def poll(self):
                return None

            def terminate(self):
                pass

            def wait(self, timeout=None):
                return 0

        def sahte_popen(c, **kw):
            yakalanan["cmd"] = c
            yakalanan["kw"] = kw
            return SahtePopen()

        isci = UZUN.WhisperParcaIscisi(ayar(), systemd_var=True, birim_durdur=lambda u: durdurulan.append(u))
        with mock.patch.object(sp, "Popen", side_effect=sahte_popen):
            isci._baslat()
        self.assertEqual(yakalanan["kw"]["stderr"], sp.DEVNULL)
        birim = isci._birim
        self.assertIsNotNone(birim)
        self.assertIn(f"--unit={birim}", yakalanan["cmd"])

        # Zorla kapatmada systemctl stop çağrılır
        isci.kapat(zorla=True)
        self.assertEqual(durdurulan, [birim])

    def test_6_yonlendir_basladi_kurtarma_ve_yanki_yeniden_deneme(self):
        with gecici.Klasor() as td:
            bot, tg, oc = self._bot_kur(td)
            # A) Açılışta teslim.yonlendir=="basladi" → yeniden iletme, kullanıcıya bildir, işi kapat
            _, d1 = UZUN.is_dizini_olustur(bot.durum.yol.parent, "stt")
            (d1 / "ozgun.ogg").write_bytes(b"O")
            UZUN.is_yaz(d1, {
                "tur": "stt", "kimlik": d1.name, "olusturma_ts": time.time(), "mid": 601,
                "model": "whisper", "dosya": "ozgun.ogg", "sure_sn": 150.0,
                "parcalar": [{"no": 0, "bas": 0.0, "son": 150.0, "ortusme": False}],
                "teslim": {"yanki": True, "arsiv": True, "yonlendir": "basladi", "transkript_yol": None},
            })
            UZUN.sonuc_ekle(d1, {"no": 0, "bas": 0.0, "son": 150.0, "metin": "önceki metin", "hata": None})
            bot.uzun_ses._stt_isi_isle(d1)
            self.assertEqual(oc.gonderilen, [])
            self.assertTrue(any("doğrulanamadı" in g["metin"] for g in tg.giden))
            self.assertFalse(d1.exists())

            # B) Yankı 3 kez başarısız olursa yine de asistana iletir ve kısa uyarı yazar
            _, d2 = UZUN.is_dizini_olustur(bot.durum.yol.parent, "stt")
            (d2 / "ozgun.ogg").write_bytes(b"O")
            UZUN.is_yaz(d2, {
                "tur": "stt", "kimlik": d2.name, "olusturma_ts": time.time(), "mid": 602,
                "model": "whisper", "dosya": "ozgun.ogg", "sure_sn": 150.0,
                "parcalar": [{"no": 0, "bas": 0.0, "son": 150.0, "ortusme": False}],
                "teslim": {"yanki": False, "arsiv": True, "yonlendir": False, "transkript_yol": None},
            })
            UZUN.sonuc_ekle(d2, {"no": 0, "bas": 0.0, "son": 150.0, "metin": "yankısız metin", "hata": None})
            yanki_deneme = {"n": 0}
            orijinal_yaz = bot.yaz

            def bozuk_yanki(metin, *a, **k):
                if metin.startswith("🎤"):
                    yanki_deneme["n"] += 1
                    raise TelegramHata("sendMessage: 502")
                return orijinal_yaz(metin, *a, **k)

            bot.yaz = bozuk_yanki
            bot.uzun_ses._stt_isi_isle(d2)
            self.assertEqual(yanki_deneme["n"], 3)
            self.assertTrue(any("yankısız metin" in m[1] for m in oc.gonderilen))
            self.assertTrue(any("yankısı gönderilemedi" in g["metin"] for g in tg.giden))

    def test_7_golge_kesilince_paket_basa_doner_eksik_yazilmaz_dosya_silinmez(self):
        with gecici.Klasor() as td:
            bot, _, _ = self._bot_kur(td)
            gecici_ses = Path(td) / "golge_kayit.ogg"
            gecici_ses.write_bytes(b"OggS")
            arsiv_eklendi = []

            # Yeni uzun STT işi varmış gibi kesinti yarat
            _, yeni_stt = UZUN.is_dizini_olustur(bot.durum.yol.parent, "stt")
            UZUN.is_yaz(yeni_stt, {"tur": "stt", "kimlik": yeni_stt.name, "olusturma_ts": time.time(), "dosya": "a.ogg"})

            paket = {
                "cfg": {"acik": True, "zaman_asimi_sn": 15},
                "dosya": gecici_ses,
                "sil_sonra": True,
                "parcalar": [{"no": 0, "bas": 0.0, "son": 90.0, "ortusme": False}],
                "arsiv": {"dizin": Path(td), "sha256": "abc"},
            }
            bot.uzun_ses._golge_kuyruk.append(paket)
            # İlk kontrolden geçip döngü içinde yeni iş geldiğini simüle et
            sayac = {"n": 0}
            orijinal_bekleyen = bot.uzun_ses._bekleyen_is_var_mi

            def kesen_bekleyen(tur):
                sayac["n"] += 1
                return sayac["n"] >= 2

            bot.uzun_ses._bekleyen_is_var_mi = kesen_bekleyen
            with mock.patch.object(UZUN.ARSIV, "arsiv_metin_ekle", side_effect=lambda *a, **k: arsiv_eklendi.append(a)):
                bot.uzun_ses._golge_dongusu()

            self.assertEqual(arsiv_eklendi, [])  # eksik metin yazılmadı
            self.assertEqual(len(bot.uzun_ses._golge_kuyruk), 1)  # paket kuyruğun başına geri kondu
            self.assertTrue(gecici_ses.is_file())  # sil_sonra dosyası silinmedi

    def test_8_akisli_multipart_kilit_almaz_ve_timeout_yeniden_denenmez(self):
        # 1) _gonder_kilit başka thread'de tutulurken dosya yolundan akışlı gönderim beklemez
        tg = Telegram("123:TOKEN", opener=lambda req, timeout=30: SahteYanit(b'{"ok": true, "result": {"message_id": 9}}'),
                      uyku=lambda s: None)
        with gecici.Klasor() as td:
            p = Path(td) / "buyuk.ogg"
            p.write_bytes(b"OggS12345")
            kilit_tutuldu = threading.Event()
            birak = threading.Event()

            def tut():
                with tg._gonder_kilit:
                    kilit_tutuldu.set()
                    birak.wait(timeout=3.0)

            t = threading.Thread(target=tut)
            t.start()
            self.assertTrue(kilit_tutuldu.wait(timeout=2.0))
            try:
                mid = tg.ses_gonder(42, p)
                self.assertEqual(mid, 9)
            finally:
                birak.set()
                t.join(timeout=2.0)

        # 2) Kısa sesli yanıtta (bytes) 5xx/ağ hatasında yeniden denenmez (main'deki gibi)
        cagri_kisa = {"n": 0}

        def hep_502(req, timeout=30):
            cagri_kisa["n"] += 1
            raise urllib.error.HTTPError(req.full_url, 502, "Bad Gateway", hdrs={}, fp=io.BytesIO(b""))

        tg_k = Telegram("123:TOKEN", opener=hep_502, uyku=lambda s: None)
        with self.assertRaises(TelegramHata):
            tg_k.ses_gonder(42, b"OggS")
        self.assertEqual(cagri_kisa["n"], 1)

        # 3) Akışlıda TimeoutError'da YENİDEN DENENMEZ ve zaman_asimi=True olur
        cagri_to = {"n": 0}

        def hep_timeout(req, timeout=30):
            cagri_to["n"] += 1
            raise TimeoutError("okuma zaman aşımı")

        tg_to = Telegram("123:TOKEN", opener=hep_timeout, uyku=lambda s: None)
        with gecici.Klasor() as td:
            p = Path(td) / "b.ogg"
            p.write_bytes(b"OggS")
            with self.assertRaises(TelegramHata) as ctx:
                tg_to.ses_gonder(42, p)
            self.assertEqual(cagri_to["n"], 1)
            self.assertTrue(ctx.exception.zaman_asimi)

    def test_9_ve_10_tts_gonderim_yeniden_deneme_timeout_isaretler_ve_gunluk(self):
        with gecici.Klasor() as td:
            bot, tg, _ = self._bot_kur(td)
            wav = _sahte_wav(1.0)
            bot.uzun_ses.wav_uret_fn = lambda m: wav
            bot.uzun_ses.opus_cevir_fn = lambda w, dst: (Path(dst).write_bytes(b"OggS123456"), Path(dst))[1]
            bot.uzun_ses.birlestir_fn = lambda xs, dst: (Path(dst).write_bytes(b"".join(Path(x).read_bytes() for x in xs)), Path(dst))[1]

            # A) Başarılı gönderimde her dosya için isaretler.kaydet ve günlük satırı
            gunlukler = []
            isaret_kayitlari = []
            bot.gunluk = lambda *a: gunlukler.append(" ".join(str(x) for x in a))
            orijinal_kaydet = bot.isaretler.kaydet
            bot.isaretler.kaydet = lambda mid_, metin_, *a, **k: (isaret_kayitlari.append((mid_, metin_)), orijinal_kaydet(mid_, metin_, *a, **k))[1]
            _, is_ok = UZUN.is_dizini_olustur(bot.durum.yol.parent, "tts")
            b_ok = {"tur": "tts", "kimlik": is_ok.name, "olusturma_ts": time.time(), "sid": "s1",
                    "mid": 901, "hata_bildir": True, "parcalar": ["Birinci metin.", "İkinci metin."], "gonderilen": 0}
            UZUN.is_yaz(is_ok, b_ok)
            bot.uzun_ses._tts_isi_kos(is_ok, b_ok)
            self.assertFalse(is_ok.exists())
            self.assertEqual(len(tg.sesler), 1)
            ses_mid = tg.sesler[0]["id"]
            self.assertTrue(any(m == ses_mid and "Birinci metin." in t for m, t in isaret_kayitlari))
            self.assertTrue(any("sesli ileti gönderildi:" in g for g in gunlukler))

            # B) Gönderim hatasında 1 + 3 deneme, kaç dosya gittiğini bildirir ve klasörü siler
            tg.ses_hatasi = TelegramHata("sendVoice: HTTP 502", kod=502)
            deneme = {"n": 0}
            orijinal_sg = tg.ses_gonder

            def sayan_sg(*a, **k):
                deneme["n"] += 1
                return orijinal_sg(*a, **k)

            tg.ses_gonder = sayan_sg
            _, is_err = UZUN.is_dizini_olustur(bot.durum.yol.parent, "tts")
            b_err = {"tur": "tts", "kimlik": is_err.name, "olusturma_ts": time.time(), "sid": "s1",
                     "mid": 902, "hata_bildir": True, "parcalar": ["A.", "B."], "gonderilen": 0}
            UZUN.is_yaz(is_err, b_err)
            bot.uzun_ses._tts_isi_kos(is_err, b_err)
            self.assertEqual(deneme["n"], 4)  # ilk deneme + 3 aralıklı yineleme
            self.assertFalse(is_err.exists())
            self.assertTrue(any("0/1 dosya gönderildi" in g["metin"] for g in tg.giden))

            # C) TimeoutError'da yineleme YOK, hemen bildirip siler
            deneme["n"] = 0
            tg.ses_hatasi = TelegramHata("sendVoice: ağ hatası (TimeoutError)", zaman_asimi=True)
            _, is_to = UZUN.is_dizini_olustur(bot.durum.yol.parent, "tts")
            b_to = {"tur": "tts", "kimlik": is_to.name, "olusturma_ts": time.time(), "sid": "s1",
                    "mid": 903, "hata_bildir": True, "parcalar": ["A.", "B."], "gonderilen": 0}
            UZUN.is_yaz(is_to, b_to)
            bot.uzun_ses._tts_isi_kos(is_to, b_to)
            self.assertEqual(deneme["n"], 1)
            self.assertFalse(is_to.exists())


if __name__ == "__main__":
    unittest.main()
