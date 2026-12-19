"""Telegram /pano: sahte bot, geçici kasa ve yalnız bu testin yazdığı motor."""

import json
import os
import subprocess
from pathlib import Path
from unittest import mock

from test_denetim import Ortam
from yonlendirici import pano


PANO = {"durum": "sarı", "acik": 7, "eski": 2, "cozulen": 11, "oneriler": 0, "bayat_oran": 0.125,
        "senkron": "güncel", "ayrinti": "GİZLİ kayıt"}


class PanoTest(Ortam):
    def setUp(self):
        super().setUp()
        self.kasa = Path(self.tmp.name).resolve() / "özel kasa"
        self.kasa.mkdir(mode=0o700)
        self.ayar["bellek_vault"] = str(self.kasa)
        self.motor = self.kasa / "bellek"
        self.motor.write_text("""#!/bin/sh
[ "$#" = 2 ] && [ "$1" = status ] && [ "$2" = --json ] || exit 1
[ "$BELLEK_VAULT" = "$PWD" ] || exit 1
echo 'GİZLİ uyarı' >&2
cat durum
""")
        self.motor.chmod(0o700)
        self.dosya = self.kasa / "durum"
        self.dosya.write_text(json.dumps({"pano": PANO, "yol": "/GİZLİ", "metin": "GİZLİ"}))

    def komut(self, metin="/pano", kim=7, sohbet=42):
        self.bot.isle({"message": {"message_id": 23, "text": metin, "chat": {"id": sohbet, "type": "private"},
                                   "from": {"id": kim}}})
        for t in list(self.bot.izleyiciler):
            t.join(2)
            self.assertFalse(t.is_alive())
        self.assertEqual(self.oc.gonderilen, [])
        self.assertEqual(self.oc.acilan, [])

    def test_sabit_komut_ve_guncel_ozet(self):
        with mock.patch.dict(os.environ, BELLEK_VAULT="/yanlis"):
            self.komut("/PANO@bot")
        yanit, = self.tg.giden
        self.assertEqual(yanit["yanitla"], 23)
        self.assertFalse(yanit["dugmeler"])
        self.assertEqual(yanit["metin"], "🟡 sarı · Bellek panosu\nAçık: 7 · Eski: 2 · Çözülen: 11\n"
                                         "Öneriler: 0 · Bayat kayıt oranı: %12,5\nSenkron: güncel")
        self.dosya.write_text(json.dumps({"pano": dict(PANO, durum="yeşil", oneriler=None, bayat_oran=None)}))
        self.komut()
        self.assertIn("🟢 yeşil", self.tg.giden[-1]["metin"])
        self.assertIn("Öneriler: — · Bayat kayıt oranı: —", self.tg.giden[-1]["metin"])

    def test_motor_senkron_etiketleri(self):
        for etiket in ("kritik", "okunamadı", "uyarı", "kapalı", "bekliyor", "tamam", "hata"):
            with self.subTest(etiket=etiket):
                self.assertIn("Senkron: " + etiket, pano._ozet({"pano": dict(PANO, senkron=etiket)}))

    def test_yabanci_ve_eslesmemis_hesap_sessiz(self):
        with mock.patch.object(pano, "pano_metni") as oku:
            self.komut(kim=8)
            self.komut(sohbet=43)
            self.durum.v.update(chat_id=None, user_id=None)
            self.komut()
            oku.assert_not_called()
        self.assertEqual(self.tg.giden, [])

    def test_arguman_ve_yardim_motoru_calistirmaz(self):
        with mock.patch.object(pano, "pano_metni") as oku:
            self.komut("/pano --vault /GİZLİ")
            self.assertEqual(self.tg.giden[-1]["metin"], "Kullanım: /pano")
            self.komut("/yardim pano")
            self.assertIn("bellek_vault", self.tg.giden[-1]["metin"])
            oku.assert_not_called()

    def test_kasa_yoksa_ilk_projeye_ve_ortama_dusmez(self):
        self.ayar["dizinler"] = [str(self.kasa)]
        del self.ayar["bellek_vault"]
        with mock.patch.dict(os.environ, BELLEK_VAULT=str(self.kasa)), mock.patch("subprocess.run") as calistir:
            self.komut()
            self.assertIn("bellek_vault", self.tg.giden[-1]["metin"])
            for yol in ("", " ", [], ".", "goreli", "/\0GİZLİ", str(self.kasa / "yok")):
                self.assertEqual(pano.pano_metni(yol), pano._KASA_UYARISI)
            calistir.assert_not_called()

    def test_yinelenen_istek_ikinci_surec_baslatmaz(self):
        with mock.patch.object(self.bot, "_arka_planda") as baslat:
            self.komut()
            self.komut()
            baslat.assert_called_once_with(mock.ANY, 23)
        self.assertIn("hazırlanıyor", self.tg.giden[-1]["metin"])

    def test_guvenilmeyen_kasa_ve_motor_calistirilmaz(self):
        kasa = str(self.kasa)
        with mock.patch("subprocess.run") as calistir:
            for hedef in (self.kasa, self.motor):
                hedef.chmod(0o777)
                self.assertEqual(pano.pano_metni(kasa), pano._KASA_UYARISI)
                hedef.chmod(0o700)
            bag = self.kasa.parent / "bag"
            bag.symlink_to(self.kasa)
            self.assertEqual(pano.pano_metni(str(bag)), pano._KASA_UYARISI)
            hedef = self.motor.rename(self.kasa / "diger")
            self.motor.symlink_to(hedef)
            self.assertEqual(pano.pano_metni(kasa), pano._KASA_UYARISI)
            calistir.assert_not_called()

    def test_eski_motor_ve_zaman_asimi(self):
        self.dosya.write_text('{"acik":3,"metin":"GİZLİ"}')
        self.komut()
        self.assertIn("güncelleyin", self.tg.giden[-1]["metin"])
        with mock.patch("subprocess.run", side_effect=subprocess.TimeoutExpired("GİZLİ", 10, output=b"secret")) as run:
            self.komut()
            self.assertEqual(run.call_args.kwargs["timeout"], 10)
        self.assertIn("zaman aşımı", self.tg.giden[-1]["metin"])
        for g in self.tg.giden:
            self.assertNotIn("GİZLİ", g["metin"])
            self.assertNotIn("secret", g["metin"])

    def test_hata_ve_bozuk_cikti_sizmaz(self):
        for cikti in (b"secret\n", b"\xff", b"[]", b'{"pano":"secret"}', b"[" * 2000):
            self.dosya.write_bytes(cikti)
            self.assertEqual(pano.pano_metni(str(self.kasa)), pano._OKUNAMADI)
        self.motor.write_text("#!/bin/sh\necho 'GİZLİ'\nexit 1\n")
        self.komut()
        self.assertEqual(self.tg.giden[-1]["metin"], pano._OKUNAMADI)

    def test_gecersiz_degerler_ozete_girmez(self):
        for alan, deger in (("durum", []), ("durum", "GİZLİ"), ("acik", True), ("eski", -1),
                            ("cozulen", 1.5), ("oneriler", "GİZLİ"), ("bayat_oran", True),
                            ("bayat_oran", float("nan")), ("bayat_oran", -0.1), ("bayat_oran", 1.01)):
            with self.subTest(alan=alan, deger=deger):
                self.assertEqual(pano._ozet({"pano": {**PANO, alan: deger}}), pano._OKUNAMADI)
        for senkron in ("GİZLİ", "güncel\n/GİZLİ", {}):
            metin = pano._ozet({"pano": dict(PANO, durum="kırmızı", senkron=senkron, bayat_oran=1)})
            self.assertIn("🔴 kırmızı", metin)
            self.assertIn("%100\nSenkron: —", metin)
            self.assertNotIn("GİZLİ", metin)
