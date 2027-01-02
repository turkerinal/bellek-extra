import io
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from test_guvenlik_g04 import raw
from test_ses import WorkerFixture, serve

import ses
from ses import ses_sunucu, stt

SINIR = "----WebKitFormBoundaryDeneme"


def govde(alanlar, dosya=b"RIFF-ses", dosya_adi="audio.wav"):
    parcalar = []
    if dosya is not None:
        parcalar.append(
            f'--{SINIR}\r\nContent-Disposition: form-data; name="file"; filename="{dosya_adi}"\r\n'
            f"Content-Type: audio/wav\r\n\r\n".encode() + dosya + b"\r\n")
    for ad, deger in alanlar.items():
        parcalar.append(f'--{SINIR}\r\nContent-Disposition: form-data; name="{ad}"\r\n\r\n{deger}\r\n'.encode())
    return b"".join(parcalar) + f"--{SINIR}--\r\n".encode()


class CokParcali(unittest.TestCase):
    def test_ikili_veri_satir_sonlariyla_bozulmadan_gelir(self):
        ses_verisi = bytes(range(256)) * 20 + b"\r\n\r\n--yakin\r\n\r\n"
        alanlar, cikan = ses_sunucu.cok_parcali(
            f"multipart/form-data; boundary={SINIR}", govde({"language": "tr", "prompt": "ğüşiöç"}, ses_verisi))
        self.assertEqual(cikan, ses_verisi)
        self.assertEqual(alanlar, {"language": "tr", "prompt": "ğüşiöç"})

    def test_tirnakli_sinir_ve_bozuk_govdeler(self):
        _, cikan = ses_sunucu.cok_parcali(f'multipart/form-data; boundary="{SINIR}"', govde({}))
        self.assertEqual(cikan, b"RIFF-ses")
        for tur, veri in (
            ("application/json", b"{}"),
            ("multipart/form-data", govde({})),
            (f"multipart/form-data; boundary={SINIR}", govde({"language": "tr"}, None)),
            (f"multipart/form-data; boundary={SINIR}", govde({}, b"")),
            (f"multipart/form-data; boundary={SINIR}", f"--{SINIR}\r\nbaslik yok".encode()),
        ):
            with self.subTest(tur=tur, veri=veri[:20]), self.assertRaises(ses_sunucu.GecersizIstek):
                ses_sunucu.cok_parcali(tur, veri)

    def test_dil_kodu(self):
        for giren, cikan in (("tr", "tr"), ("TR-tr", "tr"), ("en_US", "en"), ("auto", None), ("", None), (None, None)):
            self.assertEqual(ses_sunucu.istek_dili(giren), cikan)


class MetneCevirmeUcu(WorkerFixture):
    def setUp(self):
        super().setUp()
        self.srv, self.port = serve(ses_sunucu.Handler)
        self.tmp = tempfile.TemporaryDirectory()
        self.env = mock.patch.dict(os.environ, {
            "XDG_CONFIG_HOME": f"{self.tmp.name}/c", "XDG_DATA_HOME": f"{self.tmp.name}/d",
            "XDG_RUNTIME_DIR": f"{self.tmp.name}/r"})
        self.env.start()
        Path(f"{self.tmp.name}/r").mkdir()
        self.kayit = io.StringIO()
        self.p_out = mock.patch("sys.stdout", new=self.kayit)
        self.p_out.start()
        self.token = ses_sunucu.TOKEN
        ses_sunucu.TOKEN = ""

    def tearDown(self):
        ses_sunucu.TOKEN = self.token
        self.p_out.stop()
        self.srv.shutdown()
        self.srv.server_close()
        self.env.stop()
        self.tmp.cleanup()
        super().tearDown()

    def gonder(self, alanlar=None, dosya=b"RIFF-ses", ek=None, yol="/v1/audio/transcriptions"):
        veri = govde(alanlar or {}, dosya)
        return raw(self.port, "POST", yol, {
            "Content-Type": f"multipart/form-data; boundary={SINIR}", "Content-Length": str(len(veri)), **(ek or {})}, veri)

    def test_openchamber_istegi_metni_dondurur_ve_gecici_ses_silinir(self):
        gorulen = []

        def coz(dosya, *, dil, zaman_asimi):
            gorulen.append((Path(dosya).read_bytes(), dil, oct(Path(dosya).parent.stat().st_mode & 0o777), zaman_asimi))
            return {"text": "gizli cümle burada", "duration": 2.0, "language": "tr"}

        with mock.patch.object(stt, "stt_coz", coz):
            kod, yanit = self.gonder({"model": "tinyasr", "response_format": "json", "language": "tr", "prompt": "x"})
            self.assertEqual((kod, json.loads(yanit)), (200, {"text": "gizli cümle burada"}))
            kod, yanit = self.gonder({"response_format": "text"}, yol="/audio/transcriptions")
            self.assertEqual((kod, yanit.decode()), (200, "gizli cümle burada"))
        self.assertEqual(gorulen[0], (b"RIFF-ses", "tr", "0o700", ses_sunucu.STT_ZAMAN_ASIMI_SN))
        self.assertIsNone(gorulen[1][1])
        self.assertEqual(list(Path(f"{self.tmp.name}/r").iterdir()), [])
        self.assertIn("metne çevrildi", self.kayit.getvalue())
        self.assertNotIn("gizli", self.kayit.getvalue())
        self.assertIsNone(ses_sunucu._worker)

    def test_hatalar_acik_kodla_ve_ic_ayrinti_olmadan_doner(self):
        self.assertEqual(self.gonder({"language": "tr"})[0], 503)
        for hata, kod in ((stt.SttDilHatasi("'en' dili kurulu değil"), 400), (stt.SttKuruluDegil("yok"), 503),
                          (stt.SttHata("ffmpeg hatası: /gizli/yol"), 500), (ValueError("/gizli/yol"), 500)):
            with self.subTest(hata=hata), mock.patch.object(stt, "stt_coz", side_effect=hata):
                donen, yanit = self.gonder()
                self.assertEqual(donen, kod)
                self.assertNotIn(b"/gizli", yanit)
        self.assertEqual(self.gonder({"response_format": "srt"})[0], 400)
        self.assertEqual(self.gonder(dosya=None)[0], 400)

    def test_istemci_hatada_yinelememesi_icin_uyarilir(self):
        s = socket.create_connection(("127.0.0.1", self.port), timeout=5)
        try:
            veri = govde({"response_format": "srt"})
            s.sendall(f"POST /v1/audio/transcriptions HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: {len(veri)}\r\n"
                      f"Content-Type: multipart/form-data; boundary={SINIR}\r\n\r\n".encode() + veri)
            self.assertIn(b"x-should-retry: false", s.recv(4096))
        finally:
            s.close()

    def test_host_origin_belirtec_ve_boyut_denetimi_bu_ucta_da_var(self):
        with mock.patch.object(stt, "stt_coz", return_value={"text": "a", "duration": 1}) as coz:
            self.assertEqual(self.gonder(ek={"Host": "evil.example"})[0], 421)
            self.assertEqual(self.gonder(ek={"Origin": "https://evil.example"})[0], 403)
            ses_sunucu.TOKEN = "belirtec"
            self.assertEqual(self.gonder()[0], 401)
            coz.assert_not_called()
            self.assertEqual(self.gonder(ek={"Authorization": "Bearer belirtec"})[0], 200)
            ses_sunucu.TOKEN = ""
            for uzunluk, kod in (("-1", 400), ("0", 400), (str(ses_sunucu.STT_AZAMI_GOVDE + 1), 413)):
                self.assertEqual(raw(self.port, "POST", "/v1/audio/transcriptions", {"Content-Length": uzunluk})[0], kod)
            self.assertEqual(self.gonder(dosya=b"x" * (ses_sunucu.MAX_BODY * 4))[0], 200)

    def test_cozumler_siraya_girer_ve_seslendirmeyi_bekletmez(self):
        serbest, icerde, en_cok = threading.Event(), [0], [0]

        def coz(dosya, **kw):
            icerde[0] += 1
            en_cok[0] = max(en_cok[0], icerde[0])
            serbest.wait(5)
            icerde[0] -= 1
            return {"text": "a", "duration": 1}

        with mock.patch.object(stt, "stt_coz", coz):
            isler = [threading.Thread(target=self.gonder) for _ in range(3)]
            for i in isler:
                i.start()
            time.sleep(0.2)
            veri = json.dumps({"input": "Merhaba"}).encode()
            self.assertEqual(raw(self.port, "POST", "/v1/audio/speech",
                                 {"Content-Type": "application/json", "Content-Length": str(len(veri))}, veri)[0], 200)
            self.assertFalse(serbest.is_set())
            serbest.set()
            for i in isler:
                i.join(5)
        self.assertEqual(en_cok[0], 1)

    def test_saglik_ve_model_listesi_stt_durumunu_bildirir(self):
        self.assertEqual(ses.info(self.port)["stt"], {"ready": False, "languages": []})
        with mock.patch.object(stt, "stt_durum", return_value={"ready": True, "languages": ["tr"]}):
            self.assertEqual(ses.info(self.port)["stt"], {"ready": True, "languages": ["tr"]})
            _, yanit = raw(self.port, "GET", "/v1/models")
            self.assertEqual([m["id"] for m in json.loads(yanit)["data"]], ["ema-lightning", "tinyasr"])


class KopyaSunucu(unittest.TestCase):
    def test_kopyalanan_sunucu_kendi_stt_dosyalarini_bulur(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = {**os.environ, "XDG_CONFIG_HOME": f"{tmp}/c", "XDG_DATA_HOME": f"{tmp}/d"}
            with mock.patch.dict(os.environ, env):
                sunucu = ses.sunucu_kopyala()
            self.assertEqual(sorted(p.name for p in (sunucu.parent / "paket" / "ses").iterdir()),
                             sorted(ses.SUNUCU_STT_DOSYALARI))
            kod = ("import importlib.util,sys;"
                   "s=importlib.util.spec_from_file_location('sunucu',sys.argv[1]);"
                   "m=importlib.util.module_from_spec(s);s.loader.exec_module(m);"
                   "print(m.stt_modulu().__file__);print(m.stt_durumu())")
            r = subprocess.run([sys.executable, "-I", "-c", kod, str(sunucu)], capture_output=True, text=True,
                               timeout=30, env=env, cwd=tmp)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(r.stdout.splitlines(),
                             [str(sunucu.parent / "paket" / "ses" / "stt.py"), "{'ready': False, 'languages': []}"])


class ZamanAsimi(unittest.TestCase):
    def test_bitmeyen_isci_durdurulur(self):
        with tempfile.TemporaryDirectory() as tmp:
            kok = Path(tmp) / "d" / "bellek" / "ses-stt"
            kok.mkdir(parents=True)
            for ad in (stt.LIB_AD, stt.VAD_AD, "tr-az.tzf", "ses"):
                (kok / ad).write_bytes(b"x")
            with mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": f"{tmp}/c", "XDG_DATA_HOME": f"{tmp}/d"}):
                stt._ayari_atomik_yaz({"enabled": True, "lib_sha256": stt.dosya_sha256(kok / stt.LIB_AD),
                                       "models": ["tr-az.tzf"]})
                with self.assertRaisesRegex(stt.SttHata, "bitmedi"):
                    stt.stt_coz(str(kok / "ses"), zaman_asimi=0.3,
                                isci_komut=[sys.executable, "-c", "import time; time.sleep(30)"])


if __name__ == "__main__":
    unittest.main()
