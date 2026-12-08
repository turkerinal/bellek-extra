"""Yerel denetim: ss ayrıştırma, dinleyen bulguları, güvenlik duvarı durumu, uçtan uca sahte araçlar."""

import os
import unittest

from yardim import Temel

from guvenlik import yerel


class SsAyristir(Temel):
    def test_tcp_udp_ve_baglanti(self):
        metin = """tcp   LISTEN 0      128          0.0.0.0:22        0.0.0.0:*    users:(("sshd",pid=1,fd=3))
tcp   LISTEN 0      128        127.0.0.1:631       0.0.0.0:*    users:(("cups",pid=2,fd=4))
udp   UNCONN 0      0            0.0.0.0:68        0.0.0.0:*
tcp   ESTAB  0      0      192.168.1.5:50000  1.2.3.4:443   users:(("firefox",pid=3,fd=5))
tcp6  LISTEN 0      128             [::]:80           [::]:*    users:(("nginx",pid=4,fd=6))
"""
        d = yerel.ss_ayristir(metin)
        self.assertEqual(len(d), 4)  # ESTAB satırı atlanır; localhost dinleyeni ayrıştırıcıda kalır
        self.assertEqual(d[0], {"proto": "tcp", "adres": "0.0.0.0", "port": 22, "surec": "sshd"})
        self.assertEqual(d[1]["adres"], "127.0.0.1")
        self.assertEqual(d[2]["proto"], "udp")
        self.assertEqual(d[2]["port"], 68)
        self.assertEqual(d[3]["adres"], "::")

    def test_ipv6_kapsayici(self):
        d = yerel.ss_ayristir('tcp6 LISTEN 0 128 [::]:8080 [::]:* users:(("x",pid=1,fd=1))')
        self.assertEqual(d[0]["adres"], "::")

    def test_bozuk_satirlar(self):
        self.assertEqual(yerel.ss_ayristir(""), [])
        self.assertEqual(yerel.ss_ayristir("kısa satır\n\nbaşka"), [])


class DinleyenBulgulari(Temel):
    def test_yalniz_genis_adresler(self):
        d = [{"proto": "tcp", "adres": "0.0.0.0", "port": 22, "surec": "sshd"},
             {"proto": "tcp", "adres": "127.0.0.1", "port": 5432, "surec": "postgres"},
             {"proto": "udp", "adres": "::", "port": 5353, "surec": "avahi"}]
        b = yerel.dinleyen_bulgulari(d, "yerel:m")
        self.assertEqual(len(b), 2)
        self.assertEqual(b[0]["ciddiyet"], "dusuk")
        self.assertEqual(b[1]["ciddiyet"], "bilgi")

    def test_tehlikeli_portlar(self):
        for port in (23, 6379, 27017, 9200, 5900, 3389):
            with self.subTest(port=port):
                b = yerel.dinleyen_bulgulari(
                    [{"proto": "tcp", "adres": "0.0.0.0", "port": port, "surec": "x"}], "yerel:m")
                self.assertEqual(b[0]["ciddiyet"], "yuksek")

    def test_ayni_port_tekrarlanmaz(self):
        d = [{"proto": "tcp", "adres": "0.0.0.0", "port": 22, "surec": "sshd"},
             {"proto": "tcp", "adres": "::", "port": 22, "surec": "sshd"}]
        self.assertEqual(len(yerel.dinleyen_bulgulari(d, "yerel:m")), 1)

    def test_konum_ve_kural(self):
        b = yerel.dinleyen_bulgulari([{"proto": "tcp", "adres": "0.0.0.0", "port": 22000, "surec": "syncthing"}],
                                     "yerel:m")
        self.assertEqual(b[0]["konum"], "yerel:m:tcp/22000")
        self.assertEqual(b[0]["kural"], "dinleyen|tcp|22000")


class Duvar(Temel):
    def test_systemctl_okunamazsa(self):
        """systemctl hiç yoksa durum okunamaz; sahte PATH ile yokluk taklit edilir."""
        self.betik("ss", "pass\n")
        os.environ["PATH"] = str(self.ev / "bin")
        self.assertFalse(yerel.duvar_durumu()["okunabildi"])

    def test_etkin_birim(self):
        self.betik("systemctl", """
import sys
etkin = sys.argv[2] in ("nftables", "ufw")
print("active" if etkin else "inactive")
sys.exit(0 if etkin else 3)
""")
        self.path_ekle(self.ev / "bin")
        d = yerel.duvar_durumu()
        self.assertTrue(d["okunabildi"])
        self.assertEqual(d["etkin"], ["nftables", "ufw"])

    def test_hicbir_birim_etkin_degil(self):
        self.betik("systemctl", "print('inactive')\n")
        self.path_ekle(self.ev / "bin")
        self.assertEqual(yerel.duvar_durumu()["etkin"], [])


class Ucuca(Temel):
    def test_sahte_ss_ve_lynis(self):
        self.betik("ss", """
import sys
print('tcp LISTEN 0 128 0.0.0.0:22000 0.0.0.0:* users:(("syncthing",pid=9,fd=3))')
""")
        self.betik("lynis", """
import sys
rapor = sys.argv[sys.argv.index("--report-file") + 1]
open(rapor, "w").write("warning[]=SSH-7408|Kök girişi açık|PermitRootLogin yes|False\\n")
""")
        self.betik("systemctl", "print('active')\n")
        self.path_ekle(self.ev / "bin")
        bilgi = yerel.tara()
        kurallar = {b["kural"] for b in self._bulgular(bilgi)}
        self.assertIn("dinleyen|tcp|22000", kurallar)
        self.assertIn("SSH-7408|Kök girişi açık", kurallar)
        self.assertNotIn("guvenlik-duvari-yok", kurallar)
        durum = {a["ad"]: a["durum"] for a in bilgi["adimlar"]}
        self.assertEqual(durum["lynis"], "tamam")
        self.assertEqual(durum["ss"], "tamam")

    def test_duvar_yoksa_bulgu(self):
        self.betik("systemctl", "print('inactive')\n")
        self.path_ekle(self.ev / "bin")
        bilgi = yerel.tara()
        self.assertIn("guvenlik-duvari-yok", {b["kural"] for b in self._bulgular(bilgi)})

    def test_hedef_makine_adi(self):
        bilgi = yerel.tara()
        self.assertTrue(bilgi["hedef"].startswith("yerel:"))
        self.assertEqual(bilgi["tur"], "yerel")

    def _bulgular(self, bilgi):
        from pathlib import Path
        from guvenlik import kosu
        return kosu.bulgular_oku(Path(bilgi["dizin"]))


if __name__ == "__main__":
    unittest.main()
