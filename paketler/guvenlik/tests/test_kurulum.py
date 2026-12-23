"""Kurulum: yalnız geçici ev klasörüne yazar; kullanıcı dosyasını ezmez, sembolik bağı izlemez."""

import os
import stat
import subprocess
from pathlib import Path
from unittest import mock

import yardim
from guvenlik import araclar, kurulum


class KurulumTemel(yardim.Temel):
    def setUp(self):
        super().setUp()
        self.kok = Path(os.path.realpath(self.ev))
        self.yuva = self.kok / "yuva"
        self.yuva.mkdir()
        self.komut = self.yuva / ".local/bin/guvenlik"
        self.claude = self.yuva / ".claude/skills/guvenlik/SKILL.md"
        self.opencode = self.yuva / ".config/opencode/skills/guvenlik/SKILL.md"
        # Boş PATH: sonuç makinede kurulu araçlara ve bellek komutuna bağlı olmasın.
        os.environ["PATH"] = str(self.kok / "bos")

    def ajanlar(self):
        (self.yuva / ".claude").mkdir()
        (self.yuva / ".config/opencode").mkdir(parents=True)

    def agac(self):
        sonuc = {}
        for y in sorted(self.yuva.rglob("*")):
            b = y.lstat()
            sonuc[str(y.relative_to(self.yuva))] = (
                b.st_mode, b.st_ino, b.st_mtime_ns, y.read_bytes() if stat.S_ISREG(b.st_mode) else None)
        return sonuc

    def nedenler(self, sonuc):
        return {a["yol"]: a["neden"] for a in sonuc["atlanan"]}


class TemizKurulum(KurulumTemel):
    def test_hepsini_yazar_ve_ikinci_calistirma_degistirmez(self):
        self.ajanlar()
        s = kurulum.kur(self.yuva)
        self.assertEqual(s["yazilan"], [str(self.komut), str(self.claude), str(self.opencode)])
        self.assertEqual(stat.S_IMODE(self.komut.stat().st_mode), 0o755)
        self.assertNotIn(kurulum.YER_TUTUCU, self.komut.read_text(encoding="utf-8"))
        sablon = (yardim.KOK / "sablon/skill/guvenlik/SKILL.md").read_bytes()
        self.assertEqual(self.claude.read_bytes(), sablon)
        self.assertEqual(self.opencode.read_bytes(), sablon)
        once = self.agac()
        for uzerine in (False, True):
            s = kurulum.kur(self.yuva, uzerine=uzerine)
            self.assertEqual((s["yazilan"], s["atlanan"], len(s["ayni"])), ([], [], 3))
        self.assertEqual(self.agac(), once)

    def test_kurulan_komut_ozel_karakterli_yolda_calisir(self):
        paket = self.kok / "a b'c;&|#(ğ)"
        paket.mkdir()
        for ad in ("guvenlik", "sablon"):
            (paket / ad).symlink_to(yardim.KOK / ad)
        with mock.patch.object(kurulum, "KOK", paket):
            kurulum.kur(self.yuva)
        p = subprocess.run([str(self.komut), "--surum"], capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("guvenlik", p.stdout)

    def test_tehlikeli_yol_reddedilir_ve_hicbir_sey_yazilmaz(self):
        self.ajanlar()
        once = self.agac()
        for k in ('"', "$", "\\", "`", "}", "\n", "\r", "\udcff"):
            with self.subTest(karakter=k), mock.patch.object(kurulum, "KOK", self.kok / f"x{k}y"), \
                    mock.patch.object(kurulum, "_sablon", return_value=kurulum.YER_TUTUCU):
                with self.assertRaises(kurulum.KurulumHata):
                    kurulum.kur(self.yuva)
        self.assertEqual(self.agac(), once)

    def test_ajan_klasoru_yoksa_olusturulmaz(self):
        s = kurulum.kur(self.yuva)
        self.assertEqual(s["yazilan"], [str(self.komut)])
        self.assertEqual(set(self.nedenler(s)), {str(self.claude), str(self.opencode)})
        self.assertEqual([y.name for y in self.yuva.iterdir()], [".local"])

    def test_kuru_ve_durum_yazmaz(self):
        self.ajanlar()
        once = self.agac()
        s = kurulum.kur(self.yuva, kuru=True, uzerine=True)
        self.assertEqual(len(s["yazilan"]), 3)
        self.assertEqual(kurulum.durum(self.yuva)["sarmalayici"]["hal"], "yok")
        self.assertEqual(self.agac(), once)

    def test_var_olan_klasor_izni_degismez(self):
        self.komut.parent.mkdir(parents=True)
        self.komut.parent.chmod(0o755)
        kurulum.kur(self.yuva)
        self.assertEqual(stat.S_IMODE(self.komut.parent.stat().st_mode), 0o755)

    def test_ev_yoksa_ve_paket_eksikse_hata(self):
        with self.assertRaises(kurulum.KurulumHata):
            kurulum.kur(self.kok / "olmayan")
        with mock.patch.object(kurulum, "KOK", self.kok / "bos-paket"), self.assertRaises(kurulum.KurulumHata):
            kurulum.kur(self.yuva)
        self.assertEqual(self.agac(), {})


class VarOlanDosya(KurulumTemel):
    def setUp(self):
        super().setUp()
        self.ajanlar()
        self.claude.parent.mkdir(parents=True)
        self.claude.write_text("benim düzenlemem\n", encoding="utf-8")

    def test_farkli_dosya_atlanir(self):
        s = kurulum.kur(self.yuva)
        self.assertIn("farklı", self.nedenler(s)[str(self.claude)])
        self.assertEqual(self.claude.read_text(encoding="utf-8"), "benim düzenlemem\n")
        self.assertIn(str(self.opencode), s["yazilan"])
        self.assertIn("--uzerine", "\n".join(kurulum.satirlar(s)))

    def test_uzerine_yedekler_ve_eski_yedegi_ezmez(self):
        ilk = self.claude.with_name("SKILL.md.yedek")
        ilk.write_text("ilk yedek", encoding="utf-8")
        s = kurulum.kur(self.yuva, uzerine=True)
        ikinci = self.claude.with_name("SKILL.md.yedek.1")
        self.assertEqual(s["yedekler"], [str(ikinci)])
        self.assertEqual(ilk.read_text(encoding="utf-8"), "ilk yedek")
        self.assertEqual(ikinci.read_text(encoding="utf-8"), "benim düzenlemem\n")
        self.assertTrue(self.claude.read_text(encoding="utf-8").startswith("---"))
        self.assertEqual(sorted(y.name for y in self.claude.parent.iterdir()),
                         ["SKILL.md", "SKILL.md.yedek", "SKILL.md.yedek.1"])

    def test_yazim_yarida_kalirsa_eski_dosya_durur(self):
        with mock.patch.object(kurulum.os, "replace", side_effect=OSError(28, "yer yok")):
            s = kurulum.kur(self.yuva, uzerine=True)
        self.assertEqual(s["yazilan"], [])
        self.assertIn("yer yok", self.nedenler(s)[str(self.claude)])
        self.assertEqual(self.claude.read_text(encoding="utf-8"), "benim düzenlemem\n")
        self.assertEqual([y.name for y in self.claude.parent.iterdir()], ["SKILL.md"])

    def test_baska_paketi_gosteren_komut_soylenir(self):
        with mock.patch.object(kurulum, "_sarmalayici_metni",
                               return_value='DIZIN="${GUVENLIK_DIZIN:-/eski/paket}"\n'):
            kurulum.kur(self.yuva)
        s = kurulum.kur(self.yuva)
        self.assertIn("/eski/paket", self.nedenler(s)[str(self.komut)])
        self.assertIn("kurulamadı", kurulum.satirlar(s)[-1])

    def test_calistirma_izni_eksik_komut_guncel_sayilmaz(self):
        kurulum.kur(self.yuva)
        self.komut.chmod(0o644)
        self.assertIn("izni", self.nedenler(kurulum.kur(self.yuva))[str(self.komut)])
        self.assertEqual(stat.S_IMODE(self.komut.stat().st_mode), 0o644)
        kurulum.kur(self.yuva, uzerine=True)
        self.assertEqual(stat.S_IMODE(self.komut.stat().st_mode), 0o755)


class SembolikBag(KurulumTemel):
    def test_hedef_bagsa_uzerine_de_izlenmez(self):
        dis = self.kok / "dis.txt"
        dis.write_text("dokunma", encoding="utf-8")
        self.komut.parent.mkdir(parents=True)
        for gosterilen in (dis, self.kok / "olmayan"):
            with self.subTest(gosterilen=gosterilen.name):
                self.komut.unlink(missing_ok=True)
                self.komut.symlink_to(gosterilen)
                s = kurulum.kur(self.yuva, uzerine=True)
                self.assertIn("sembolik bağ", self.nedenler(s)[str(self.komut)])
                self.assertTrue(self.komut.is_symlink())
        self.assertEqual(dis.read_text(encoding="utf-8"), "dokunma")
        self.assertFalse((self.kok / "olmayan").exists())

    def test_ust_klasor_bagsa_disariya_yazilmaz(self):
        dis = self.kok / "dis"
        dis.mkdir()
        (self.yuva / ".claude").symlink_to(dis)
        s = kurulum.kur(self.yuva, uzerine=True)
        self.assertIn("sembolik bağ", self.nedenler(s)[str(self.claude)])
        self.assertEqual(list(dis.iterdir()), [])

    def test_klasor_fifo_ve_dosya_olan_ust_atlanir(self):
        self.ajanlar()
        self.komut.mkdir(parents=True)
        self.claude.parent.mkdir(parents=True)
        os.mkfifo(self.claude)
        (self.yuva / ".config/opencode/skills").write_text("dosya", encoding="utf-8")
        s = kurulum.kur(self.yuva, uzerine=True)
        self.assertEqual((s["yazilan"], len(s["atlanan"])), ([], 3))


class DurumVeOzet(KurulumTemel):
    def test_path(self):
        self.assertFalse(kurulum.durum(self.yuva)["path"]["var"])
        self.assertIn("PATH'te", "\n".join(kurulum.satirlar(kurulum.kur(self.yuva))))
        self.path_ekle(self.komut.parent)
        s = kurulum.kur(self.yuva)
        self.assertTrue(s["durum"]["path"]["var"])
        self.assertNotIn("PATH'te", "\n".join(kurulum.satirlar(s)))

    def test_bellek_kasasi_bulunur_ama_calistirilmaz(self):
        self.assertIsNone(kurulum.durum(self.yuva)["bellek"]["kasa"])
        kasa = self.yuva / "bellek-vault"
        iz = self.kok / "calisti"
        self.betik("bellek", f"open({str(iz)!r}, 'w')\n", kasa)
        self.assertIsNone(kurulum.durum(self.yuva)["bellek"]["kasa"])
        (kasa / ".bellek-vault").touch()
        s = kurulum.kur(self.yuva)  # onay motoru olmayan kasa bağlanmaz
        self.assertIn("onay sorulamadı", "\n".join(kurulum.satirlar(s)))
        motor = kasa / ".bellek" / "motor" / "bellek"
        motor.mkdir(parents=True)
        (motor / "yetki.py").write_text("", encoding="utf-8")
        s = kurulum.kur(self.yuva)
        # Kasa ayara bağlanır (onay motoru oradan bulunur) ama kurulumda çalıştırılmaz.
        self.assertEqual(s["durum"]["bellek"], {"komut": str(kasa / "bellek"), "kasa": str(kasa),
                                                "onay": f"hazır ({kasa})"})
        self.assertIn("hazır", "\n".join(kurulum.satirlar(s)))
        self.assertFalse(iz.exists())

    def test_ortamin_gosterdigi_kasa_kalicilasmaz(self):
        sahte = self.kok / "sahte"
        motor = sahte / ".bellek" / "motor" / "bellek"
        motor.mkdir(parents=True)
        (motor / "yetki.py").write_text("", encoding="utf-8")
        (sahte / ".bellek-vault").touch()
        self.betik("bellek", "", sahte)
        os.environ["GUVENLIK_BELLEK"] = str(sahte / "bellek")
        kurulum.kur(self.yuva)
        self.assertNotIn("bellek_vault", kurulum.ayar.ayar_oku())

    def test_ayar_yazilamazsa_ozet_yine_gelir(self):
        with mock.patch.object(kurulum, "_kasa_bagla", side_effect=PermissionError(13, "izin yok")):
            s = kurulum.kur(self.yuva)
        self.assertIn("izin yok", "\n".join(kurulum.satirlar(s)))

    def test_bozuk_bellek_ayari_kurulumu_durdurmaz(self):
        os.environ["GUVENLIK_BELLEK"] = "'kapanmamış"
        self.assertIsNone(kurulum.durum(self.yuva)["bellek"]["komut"])

    def test_eksik_arac_komutu_yalniz_gosterilir(self):
        with mock.patch.object(subprocess, "run", side_effect=AssertionError("alt süreç")), \
                mock.patch.object(subprocess, "Popen", side_effect=AssertionError("alt süreç")):
            s = kurulum.kur(self.yuva)
        komut = s["durum"]["araclar"]["gruplar"][0]["komut"]
        self.assertIn("nmap", komut)
        self.assertIn("guvenlik araclar --kur-komutu", "\n".join(kurulum.satirlar(s)))
        for ad in araclar.ARACLAR:
            self.betik(araclar.ARACLAR[ad][0][0], "", self.kok / "bos")
        self.assertNotIn("--kur-komutu", "\n".join(kurulum.satirlar(kurulum.kur(self.yuva))))

    def test_ozet_kisa_ve_siradaki_adimla_biter(self):
        self.ajanlar()
        s = kurulum.kur(self.yuva)
        self.assertIn(kurulum.ILK_CIHAZ, kurulum.satirlar(s)[-1])
        for yol in (self.komut, self.claude, self.opencode):
            yol.write_text("eski", encoding="utf-8")
        for kuru, uzerine in ((True, False), (True, True), (False, False), (False, True)):
            cikti = kurulum.satirlar(kurulum.kur(self.yuva, kuru=kuru, uzerine=uzerine))
            self.assertLessEqual(len(cikti), 20)
            self.assertIn("Sıradaki adım", cikti[-1])
            self.assertEqual("--uzerine" in "\n".join(cikti), not uzerine)
