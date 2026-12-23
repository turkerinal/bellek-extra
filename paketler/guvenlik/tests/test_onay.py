"""onay.py: sahte bellek motoruyla onay köprüsü. Gerçek motor hiç çalışmaz."""

import json
import os
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

from yardim import Temel

from guvenlik import ayar, onay

BASLIK = "guvenlik — cihaz ekle"
METIN = "Şu cihaz eklensin mi?\n\tad: \"Çalışma 'odası'\" \\ $(id) `ls` İğüşöç €\n\nson satır\n"

HATALAR = """
class YetkiError(Exception):
    pass
class EkranKoduGerekli(YetkiError):
    pass
"""
IMZA = "def ask_consent(baslik, metin, timeout=120, *, yok_mesaji=None, baglam=None, root=None):\n"


@unittest.skipIf(os.name == "nt", "köprü Windows'ta kapalı")
class OnayTest(Temel):
    ORTAM = Temel.ORTAM + ("BELLEK_ONAY_KODU", "BELLEK_ONAY_BEKLE", "PYTHONPATH", *onay.ENGELLI_ORTAM)

    def setUp(self):
        super().setUp()
        self.kasa = self.ev / "kasa çiçek"
        self.motor = self.kasa / ".bellek" / "motor" / "bellek"
        self.kayit = self.ev / "kayit.json"
        self.ayarla(bellek_vault=str(self.kasa))
        eski = os.getcwd()
        self.addCleanup(os.chdir, eski)

    def ayarla(self, **a):
        ayar.json_yaz(ayar.ayar_dosyasi(), a)

    def motor_yaz(self, govde, tam=False, **moduller):
        """`govde` ask_consent'in gövdesidir; `tam` ise yetki.py'nin tamamı."""
        self.motor.mkdir(parents=True, exist_ok=True)
        (self.motor / "__init__.py").write_text("", encoding="utf-8")
        if not tam:
            govde = HATALAR + IMZA + "".join(f"    {s}\n" for s in govde.splitlines())
        (self.motor / "yetki.py").write_text(govde, encoding="utf-8")
        for ad, metin in moduller.items():
            (self.motor / f"{ad}.py").write_text(metin, encoding="utf-8")

    def ret(self, baslik=BASLIK, metin=METIN) -> str:
        with self.assertRaises(onay.OnayHata) as c:
            onay.iste(baslik, metin)
        return str(c.exception)

    def kaydeden(self, son="return True"):
        self.motor_yaz(f"""import json, os, sys
with open({str(self.kayit)!r}, "w", encoding="utf-8") as f:
    json.dump(dict(baslik=baslik, metin=metin, timeout=timeout, baglam=baglam, root=str(root), cwd=os.getcwd(),
                   argv=sys.argv, ortam=dict(os.environ), yalitik=sys.flags.isolated), f)
{son}""")

    def test_onay(self):
        self.motor_yaz("return True")
        self.assertIsNone(onay.iste(BASLIK, METIN))

    def test_ret(self):
        self.motor_yaz("return False")
        self.assertIn("onay verilmedi", self.ret())

    def test_true_olmayan_dogru_deger_onay_degil(self):
        for deger in ("1", "'onay'", "None", "[True]"):
            with self.subTest(deger=deger):
                self.motor_yaz(f"return {deger}")
                self.ret()

    def test_soru_bozulmadan_ve_dogru_baglamla_gider(self):
        self.kaydeden()
        klasor = self.ev / "çalışma"
        klasor.mkdir()
        os.chdir(klasor)
        onay.iste(BASLIK, METIN)
        k = json.loads(self.kayit.read_text(encoding="utf-8"))
        self.assertEqual((k["baslik"], k["metin"]), (BASLIK, METIN))
        self.assertEqual(k["baglam"], {"tur": "guvenlik", "duzey": "pin"})
        self.assertEqual(k["root"], os.path.realpath(self.kasa))
        self.assertEqual(k["cwd"], os.path.realpath(klasor))
        self.assertEqual(k["yalitik"], 1)
        self.assertLess(k["timeout"], onay.BEKLEME_SN)
        self.assertNotIn("cihaz", " ".join(k["argv"]))

    def test_kullaniciya_tamami_gosterilemeyen_metin_sorulmaz(self):
        self.kaydeden()
        metin = "ğ\n" * (onay.AZAMI_METIN // 2)
        onay.iste(BASLIK, metin)
        self.assertEqual(json.loads(self.kayit.read_text(encoding="utf-8"))["metin"], metin)
        self.kayit.unlink()
        self.assertIn("en çok 600", self.ret(metin=metin + "x"))
        self.assertFalse(self.kayit.exists())

    def test_onay_degiskenleri_gecer_kayit_yonlendirmeleri_gecmez(self):
        self.kaydeden()
        os.environ.update(BELLEK_ONAY_KODU="0042", BELLEK_ONAY_BEKLE="1")
        os.environ.update({k: "/sahte" for k in onay.ENGELLI_ORTAM})
        onay.iste(BASLIK, METIN)
        ortam = json.loads(self.kayit.read_text(encoding="utf-8"))["ortam"]
        self.assertEqual((ortam["BELLEK_ONAY_KODU"], ortam["BELLEK_ONAY_BEKLE"]), ("0042", "1"))
        self.assertNotIn("/sahte", [ortam.get(k) for k in onay.ENGELLI_ORTAM])
        self.assertEqual(set(onay.ENGELLI_ORTAM) & set(ortam), {"HOME"})  # hesabın gerçek ev klasörü

    def test_kod_iletisi_aynen_tasinir(self):
        ileti = "kullanıcı onayı gerekiyor. Onay kodu: 0042.\nRun `BELLEK_ONAY_BEKLE=1 ` \"in front\" — ‹şimdi›"
        for sinif in ("EkranKoduGerekli", "YetkiError"):
            with self.subTest(sinif=sinif):
                self.motor_yaz(f"raise {sinif}({ileti!r})")
                self.assertEqual(self.ret(), ileti)

    def test_boru_kapasitesinden_buyuk_ileti(self):
        self.motor_yaz("raise YetkiError('ş' * 100_000)")
        self.assertEqual(self.ret(), "ş" * 100_000)

    def test_beklenmeyen_istisna(self):
        self.motor_yaz("raise RuntimeError('patladı')")
        self.assertIn("RuntimeError: patladı", self.ret())
        self.motor_yaz("raise SystemExit(0)")
        self.assertIn("SystemExit", self.ret())

    def test_sonucsuz_olum(self):
        self.motor_yaz("import os; os._exit(0)")
        self.assertIn("sonuç vermeden", self.ret())
        self.motor_yaz("import os, signal; os.kill(os.getpid(), signal.SIGKILL)")
        self.assertIn("sonuç vermeden", self.ret())

    def test_onaydan_sonra_hatali_cikis_ret(self):
        self.motor_yaz("import atexit, os; atexit.register(os._exit, 3); return True")
        self.assertIn("çıkış kodu 3", self.ret())

    def test_stdout_yazisi_onay_degil(self):
        self.motor_yaz("""import os
os.write(1, b'{"sonuc": "onay"}\\nonayland\\xc4\\xb1\\n')
os.write(2, b'{"sonuc": "onay"}\\n')
return False""")
        cikti = self.ev / "cikti"
        eski = os.dup(1), os.dup(2)
        try:
            with open(cikti, "wb") as f:
                os.dup2(f.fileno(), 1)
                os.dup2(f.fileno(), 2)
            ileti = self.ret()
        finally:
            for i, fd in enumerate(eski, 1):
                os.dup2(fd, i)
                os.close(fd)
        self.assertIn("onay verilmedi", ileti)
        self.assertIn("onaylandı", cikti.read_text(encoding="utf-8"))  # soru kullanıcının terminaline ulaşır

    def test_stdin_motora_acik(self):
        self.motor_yaz("import sys; return sys.stdin.readline() == '4821\\n'")
        r, w = os.pipe()
        os.write(w, b"4821\n")
        os.close(w)
        eski = os.dup(0)
        try:
            os.dup2(r, 0)
            onay.iste(BASLIK, METIN)
        finally:
            os.dup2(eski, 0)
            os.close(eski)
            os.close(r)

    def test_zaman_asimi_sureci_kapatir(self):
        pid = self.ev / "pid"
        self.motor_yaz(f"import os, time\nopen({str(pid)!r}, 'w').write(str(os.getpid()))\ntime.sleep(60)\nreturn True")
        with mock.patch.object(onay, "BEKLEME_SN", 2):
            self.assertIn("süre doldu", self.ret())
        with self.assertRaises(ProcessLookupError):
            os.kill(int(pid.read_text()), 0)

    def test_motorun_ayrik_sureci_bekletmez(self):
        # Motor Telegram bekleyicisini ayrık başlatır; sonuç borusu ona geçerse iste() onun bitmesini beklerdi.
        self.motor_yaz("import subprocess, sys\nsubprocess.Popen([sys.executable, '-c', 'import time; time.sleep(8)'], "
                       "close_fds=False, start_new_session=True)\nreturn True")
        basla = time.monotonic()
        onay.iste(BASLIK, METIN)
        self.assertLess(time.monotonic() - basla, 6)

    def test_uyumsuz_motor(self):
        eski = HATALAR + "def ask_consent(baslik, metin):\n    return True\n"
        for ad, govde in {"işlev yok": HATALAR, "eski imza": eski, "bozuk": "def (:\n"}.items():
            with self.subTest(ad):
                self.motor_yaz(govde, tam=True)
                self.assertIn("motoru onay soramadı", self.ret())

    def test_pin_duzeyini_atlayan_otonom_mod(self):
        duzey = "def baglam_duzeyi(b):\n    return {}\n"
        otonom = "def kapsar(d, v):\n    return d in {}\n"
        self.motor_yaz("return True", duzey=duzey.format("b['duzey']"), otonom=otonom.format("('dugme', 'pin')"))
        self.assertIn("otonom", self.ret())
        self.motor_yaz("return True", duzey=duzey.format("'dugme'"), otonom=otonom.format("('dugme',)"))
        self.assertIn("otonom", self.ret())
        self.motor_yaz("return True", duzey=duzey.format("b['duzey']"), otonom=otonom.format("('dugme',)"))
        onay.iste(BASLIK, METIN)

    def test_eksik_motor(self):
        self.kasa.mkdir()
        ileti = self.ret()
        self.assertIn("bellek_vault", ileti)
        self.assertIn(str(ayar.ayar_dosyasi()), ileti)

    def test_goreli_kasa_reddedilir(self):
        self.motor_yaz("return True")
        os.chdir(self.ev)
        self.ayarla(bellek_vault=self.kasa.name)
        self.assertIn("tam yolu değil", self.ret())

    def test_pathteki_bellek_motor_sayilmaz(self):
        self.motor_yaz("return True")
        self.ayarla()
        asil = self.betik("bellek", "", self.kasa / ".bellek" / "motor" / "bin")
        bin_ = self.ev / "bin"
        bin_.mkdir()
        (bin_ / "bellek").symlink_to(asil)
        os.environ["PATH"] = str(bin_)
        self.assertIn("ayarlı değil", self.ret())

    def test_ayardaki_bozuk_kasa_pathe_dusmez(self):
        self.motor_yaz("return True")
        self.ayarla(bellek_vault=str(self.ev / "yok"))
        self.betik("bellek", "", self.kasa)
        os.environ["PATH"] = str(self.kasa)
        self.ret()

    def test_calisma_klasoru_ve_pythonpath_motoru_golgelemez(self):
        self.motor_yaz("return False")
        sahte = self.ev / "sahte"
        (sahte / "bellek").mkdir(parents=True)
        (sahte / "bellek" / "__init__.py").write_text("", encoding="utf-8")
        (sahte / "bellek" / "yetki.py").write_text(HATALAR + IMZA + "    return True\n", encoding="utf-8")
        (sahte / "json.py").write_text("raise SystemExit\n", encoding="utf-8")
        os.chdir(sahte)
        os.environ["PYTHONPATH"] = str(sahte)
        self.assertIn("onay verilmedi", self.ret())

    def test_motor_klasorune_yazilmaz(self):
        self.motor_yaz("return True")
        onay.iste(BASLIK, METIN)
        self.assertEqual({p.name for p in self.motor.iterdir()}, {"__init__.py", "yetki.py"})

    def test_bos_soru_sorulmaz(self):
        self.motor_yaz("return True")
        self.ret(metin=" \n")
        self.ret(baslik="")

    def test_python_calistirilamazsa(self):
        self.motor_yaz("return True")
        with mock.patch.object(sys, "executable", str(self.ev / "yok")):
            self.assertIn("çalıştırılamadı", self.ret())

    def test_tanitici_sizmaz(self):
        fdler = Path("/dev/fd")
        self.motor_yaz("return True")
        onay.iste(BASLIK, METIN)
        once = len(list(fdler.iterdir()))
        onay.iste(BASLIK, METIN)
        self.motor_yaz("import os; os._exit(0)")
        self.ret()
        self.assertEqual(len(list(fdler.iterdir())), once)


class WindowsTest(Temel):
    def test_windowsta_temiz_hata(self):
        with mock.patch.object(onay.os, "name", "nt"), self.assertRaisesRegex(onay.OnayHata, "desteklenmiyor"):
            onay.iste(BASLIK, METIN)


if __name__ == "__main__":
    unittest.main()
