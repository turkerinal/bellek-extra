"""guvenlik kum: güvenli kanıt aktarma (her yerde) ve bwrap yalıtımı (bwrap varsa)."""

import os
import shutil
import unittest
from pathlib import Path
from unittest import mock

from yardim import Temel

from guvenlik import kum


class TestAktarma(Temel):
    def setUp(self):
        super().setUp()
        self.kaynak = self.ev / "calisma"
        self.hedef = self.ev / "kanit"
        self.kaynak.mkdir()
        self.hedef.mkdir()
        self.kfd = kum.dizin_tanitici(self.kaynak)
        self.hfd = kum.dizin_tanitici(self.hedef)

    def tearDown(self):
        os.close(self.kfd)
        os.close(self.hfd)
        super().tearDown()

    def aktar(self, yol, dosya=1024, kalan=4096):
        return kum.aktar(self.kfd, self.hfd, yol, dosya, kalan)

    def test_duzenli_dosya_alt_dizinle(self):
        (self.kaynak / "a").mkdir()
        (self.kaynak / "a" / "c.txt").write_text("merhaba")
        self.assertEqual(self.aktar("a/c.txt"), 7)
        p = self.hedef / "a" / "c.txt"
        self.assertEqual(p.read_text(), "merhaba")
        self.assertEqual(p.stat().st_mode & 0o777, 0o600)

    def test_reddedilenler(self):
        dis = self.ev / "gizli.txt"
        dis.write_text("sır")
        (self.kaynak / "bag").symlink_to(dis)
        (self.kaynak / "dizinbag").symlink_to(self.ev)
        os.link(self.kaynak.parent / "gizli.txt", self.kaynak / "sabit")
        os.mkfifo(self.kaynak / "fifo")
        (self.kaynak / "buyuk").write_bytes(b"x" * 2000)
        for yol, ileti in (("bag", "sembolik"), ("dizinbag/gizli.txt", "dizin bileşeni"), ("sabit", "bağ sayısı"),
                           ("fifo", "düzenli dosya değil"), ("buyuk", "boyut"), ("../gizli.txt", "geçersiz"),
                           ("/etc/passwd", "geçersiz"), ("a//b", "geçersiz"), ("yok", "açılamadı")):
            with self.assertRaisesRegex(kum.AktarmaHata, ileti, msg=yol):
                self.aktar(yol)
        self.assertEqual(list(self.hedef.iterdir()), [])

    def test_toplam_sinir_ve_ezmeme(self):
        (self.kaynak / "x").write_text("1234")
        with self.assertRaisesRegex(kum.AktarmaHata, "boyut"):
            self.aktar("x", kalan=3)
        self.aktar("x")
        with self.assertRaisesRegex(kum.AktarmaHata, "zaten var"):
            self.aktar("x")

    def test_hedefte_sembolik_bag_izlenmez(self):
        (self.kaynak / "d").mkdir()
        (self.kaynak / "d" / "f").write_text("v")
        (self.hedef / "d").symlink_to(self.ev)
        with self.assertRaisesRegex(kum.AktarmaHata, "hedef dizin"):
            self.aktar("d/f")


class TestDogrulama(Temel):
    def test_ajan_kimligi(self):
        for iyi in ("avci-1", "d_2", "a"):
            self.assertTrue(kum.ajan_gecerli(iyi))
        for kotu in ("", "Avci", "../x", "-a", "con", "lpt1", "a" * 65, "a b"):
            self.assertFalse(kum.ajan_gecerli(kotu), kotu)

    def test_hassas_baglamalar(self):
        for yol in (Path.home(), Path.home() / ".ssh", Path("/")):
            self.assertTrue(kum._hassas_mi(yol), yol)

    def test_ortam_ve_hedef_reddi(self):
        kok = self.ev / "kok"
        with self.assertRaisesRegex(ValueError, "ortam"):
            kum.calistir(["true"], kok, "a", ortam=["LD_PRELOAD=x"])
        with self.assertRaisesRegex(ValueError, "sır"):
            kum.calistir(["true"], kok, "a", ortam=["T=ghp_" + "a" * 36])
        with self.assertRaisesRegex(ValueError, "hassas"):
            kum.calistir(["true"], kok, "a", hedef=str(Path.home()))
        (self.ev / "veri").mkdir(exist_ok=True)
        with self.assertRaisesRegex(ValueError, "veri dizini"):
            kum.calistir(["true"], kok, "a", hedef=str(self.ev / "veri"))

    def test_bwrap_yoksa_calismaz(self):
        with mock.patch.object(kum, "bwrap_yolu", return_value=None):
            with self.assertRaises(kum.KumYok):
                kum.calistir(["true"], self.ev / "kok", "a")


@unittest.skipUnless(shutil.which("bwrap"), "bwrap yok")
class TestBwrap(Temel):
    def setUp(self):
        super().setUp()
        os.environ["PATH"] = self._eski.get("PATH") or ""
        self.hedef = self.ev / "depo"
        self.hedef.mkdir()
        (self.hedef / "a.txt").write_text("hedef\n")
        self.kok = self.ev / "kok"

    def kos(self, betik, **kw):
        return kum.calistir(["sh", "-c", betik], self.kok, "a-1", hedef=str(self.hedef), **kw)

    def test_yalitim(self):
        r = self.kos("cat /hedef/a.txt; touch /hedef/b 2>/dev/null || echo salt-okunur; "
                     "test -e /home && echo ev-var || echo ev-yok; echo $HOME; "
                     "python3 -c 'import socket;socket.create_connection((\"1.1.1.1\",80),2)' 2>/dev/null "
                     "|| echo ag-yok; echo kanit > /calisma/k.txt")
        if r["cikis_kodu"] != 0 and "bwrap:" in r["stderr"]:
            self.skipTest("bwrap bu ortamda ad alanı açamıyor: " + r["stderr"][:200])
        self.assertEqual(r["stdout"].split(), ["hedef", "salt-okunur", "ev-yok", "/calisma/ev", "ag-yok"])
        self.assertFalse((self.hedef / "b").exists())
        self.assertTrue((self.kok / "ajanlar" / "a-1" / "calisma" / "k.txt").exists())

    def test_kanit_ve_sure(self):
        r = self.kos("echo x > /calisma/k.txt; ln -s /etc/hostname /calisma/s", kanitlar=["k.txt", "s"])
        if "bwrap:" in r["stderr"]:
            self.skipTest("bwrap çalışmıyor")
        self.assertEqual(r["aktarilan"], ["ajanlar/a-1/kanit/k.txt"])
        self.assertEqual([x["yol"] for x in r["reddedilen"]], ["s"])
        r = self.kos("sleep 5", sinir={"sure_sn": 1})
        self.assertTrue(r["zaman_asimi"])

    def test_disk_siniri_bosaltir(self):
        r = self.kos("head -c 2000000 /dev/zero > /calisma/b", kanitlar=["b"], sinir={"disk_mb": 1})
        if "bwrap:" in r["stderr"]:
            self.skipTest("bwrap çalışmıyor")
        self.assertTrue(r["disk_asimi"])
        self.assertEqual(list((self.kok / "ajanlar" / "a-1" / "calisma").iterdir()), [])
