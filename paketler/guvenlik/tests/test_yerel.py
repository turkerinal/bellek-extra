"""Yerel denetim: ss ayrıştırma, dinleyen bulguları, güvenlik duvarı durumu, uçtan uca sahte araçlar."""

import os
import time
import unittest
from pathlib import Path
from unittest import mock

from yardim import Temel

from guvenlik import karsilastir, kosu, yerel

LYNIS = """
import os, sys
a = sys.argv
ev = {ev!r}
profil = os.path.join(os.getcwd(), a[a.index("--profile") + 1])
satirlar = open(profil).read().splitlines() + {ek_profil!r}
atlanan = [x.split("=")[1] for x in satirlar if x.startswith("skip-test=")]
open(ev + "/lynis-kostu", "w").write(repr([os.getcwd(), os.environ.get("https_proxy")]))
with open(a[a.index("--report-file") + 1], "w") as f:
    f.write({rapor!r} + "tests_executed=" + "|".join({calisan!r}) + "|\\n")
with open(a[a.index("--logfile") + 1], "w") as f:
    if {uy!r}:
        f.write("2026-01-01 00:00:00 Skip tests: " + " ".join(atlanan) + "\\n")
        if "skip-upgrade-test=yes" in satirlar:
            f.write("2026-01-01 00:00:00 Upgrade test skipped due profile option set (skip_upgrade_test)\\n")
"""
RAPOR = """warning[]=SSH-7408|Kök girişi açık|PermitRootLogin yes|-|
suggestion[]=AUTH-9228|Run pwck manually and correct any errors in the password file|-|-|
warning[]=TIME-3185|systemd-timesyncd did not synchronized the time recently.|-|-|
"""


class YerelTemel(Temel):
    """Gerçek makinenin duvarı, saati, lynis kaynağı ve profili testlere karışmaz."""

    def setUp(self):
        super().setUp()
        self.etc = self.ev / "etc"
        self.kaynak = self.ev / "lynis-include"
        for d in (self.etc / "lynis", self.kaynak, self.ev / "sync"):
            d.mkdir(parents=True)
        self.golge = self.etc / "shadow"
        for ad, deger in (("UFW_VARSAYILAN", self.etc / "default-ufw"), ("UFW_AYAR", self.etc / "ufw.conf"),
                          ("FIREWALLD_DIZINI", self.etc / "firewalld"), ("NFTABLES_AYAR", self.etc / "nftables.conf"),
                          ("IPV6_ADRESLERI", self.etc / "if_inet6"), ("GOLGE", self.golge),
                          ("PACMAN_ESITLEME", self.ev / "sync"), ("LYNIS_KAYNAKLARI", (self.kaynak,)),
                          ("LYNIS_PROFIL_DIZINLERI", (self.etc / "lynis",))):
            p = mock.patch.object(yerel, ad, deger)
            p.start()
            self.addCleanup(p.stop)
        self.yaz(self.kaynak / "parameters", 'SEARCH_PROFILES="$1"\n')
        self.yaz(self.kaynak / "functions", "for FILE in ${SEARCH_PROFILES}; do\n")
        self.yaz(self.kaynak / "profiles", "skip-test)\nskip_upgrade_test | skip-upgrade-test)\n")

    @staticmethod
    def yaz(yol, metin):
        yol.parent.mkdir(parents=True, exist_ok=True)
        yol.write_text(metin, encoding="utf-8")

    def birimler(self, *etkin):
        self.betik("systemctl", f"import sys\nprint('active' if sys.argv[2] in {etkin!r} else 'inactive')\n")
        self.path_ekle(self.ev / "bin")

    def ufw(self, gelen="ACCEPT", etkin="yes", ek=""):
        self.yaz(self.etc / "default-ufw", f'# açıklama\nIPV6=yes\nDEFAULT_INPUT_POLICY="{gelen}"\n{ek}')
        self.yaz(self.etc / "ufw.conf", f"ENABLED={etkin}\nLOGLEVEL=low\n")

    def lynis(self, rapor=RAPOR, calisan=("SSH-7408", "AUTH-9228", "TIME-3185"), uy=True, ek_profil=()):
        self.betik("lynis", LYNIS.format(ev=str(self.ev), rapor=rapor, calisan=list(calisan), uy=uy,
                                         ek_profil=list(ek_profil)))
        self.path_ekle(self.ev / "bin")

    def saat(self, metin):
        self.betik("timedatectl", f"print({metin!r})\n")
        self.path_ekle(self.ev / "bin")

    @staticmethod
    def bulgular(bilgi):
        return kosu.bulgular_oku(Path(bilgi["dizin"]))

    def kurallar(self, bilgi):
        return {b["kural"].split("|")[0] for b in self.bulgular(bilgi)}

    @staticmethod
    def durum(bilgi):
        return {a["ad"]: a["durum"] for a in bilgi["adimlar"]}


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


class Duvar(YerelTemel):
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


class KabukAtamalari(Temel):
    def test_bicim(self):
        a = yerel.kabuk_atamalari('''# X="a"
  A="ACCEPT"   # yorum
export B='DROP'
C=yes
A=REJECT
D=$(touch /tmp/x)
E = bos
F=
G="kapanmayan
H= x
''')
        self.assertEqual(a, {"A": "REJECT", "B": "DROP", "C": "yes", "D": None, "F": "", "G": None, "H": ""})


class DuvarVarsayilani(YerelTemel):
    DIS = [{"proto": "tcp", "adres": "192.168.1.5", "port": 8000, "surec": "x"}]
    IC = [{"proto": "tcp", "adres": a, "port": 631, "surec": "x"} for a in ("127.0.0.1", "::1", "::ffff:127.0.0.1")]

    def bak(self, *etkin, dinleyenler=()):
        return yerel.duvar_bulgulari(yerel.duvar_varsayilanlari(list(etkin)), list(dinleyenler), "yerel:m")

    def test_ufw_accept_ciddiyeti(self):
        self.ufw()
        b = self.bak("ufw", dinleyenler=self.DIS + self.IC)
        self.assertEqual([x["kural"] for x in b], ["guvenlik-duvari-gelen|ufw"])
        self.assertEqual(b[0]["ciddiyet"], "yuksek")
        self.assertIn("8000", b[0]["aciklama"])
        self.assertNotIn("631", b[0]["aciklama"])
        self.assertIn("kayıtlı ayar", b[0]["aciklama"])
        self.assertLess(b[0]["oneri"].index("SSH"), b[0]["oneri"].index("sudo ufw default deny incoming"))
        self.assertFalse(b[0]["oneri"].endswith("…"))
        self.assertEqual(self.bak("ufw", dinleyenler=self.IC)[0]["ciddiyet"], "orta")

    def test_ufw_reddeden_ve_son_atama(self):
        for gelen in ("DROP", "REJECT", "deny"):
            self.ufw(gelen)
            self.assertEqual(self.bak("ufw", dinleyenler=self.DIS), [], gelen)
        self.ufw("DROP", ek="DEFAULT_INPUT_POLICY=ACCEPT\n")
        self.assertEqual(len(self.bak("ufw")), 1)

    def test_ufw_etkin_degil(self):
        self.ufw("DROP", etkin="no")
        self.assertEqual([x["kural"] for x in self.bak("ufw")], ["guvenlik-duvari-ufw-kapali"])

    def test_ufw_ipv6(self):
        self.ufw("DROP", ek="IPV6=no\n")
        yerel_ag = ("fe800000000000000000000000000001 02 40 20 80 wlan0\n"
                    "fd000000000000000000000000000001 02 40 00 80 wlan0\n")
        self.yaz(self.etc / "if_inet6", yerel_ag)
        self.assertEqual(self.bak("ufw"), [])
        self.yaz(self.etc / "if_inet6", yerel_ag + "2a000000000000000000000000000001 02 40 00 80 wlan0\n")
        b = self.bak("ufw")
        self.assertEqual([(x["kural"], x["ciddiyet"]) for x in b], [("guvenlik-duvari-ipv6|ufw", "bilgi")])

    def test_firewalld(self):
        conf = self.etc / "firewalld" / "firewalld.conf"
        self.assertEqual(yerel._firewalld()["gelen"], "okunamadi")
        for bolge, beklenen in (("public", "kapali"), ("trusted", "acik")):
            self.yaz(conf, f"# x\nDefaultZone={bolge}\n")
            self.assertEqual(yerel._firewalld()["gelen"], beklenen)
        self.yaz(conf, "DefaultZone=ev\n")
        self.yaz(self.etc / "firewalld" / "zones" / "ev.xml", '<zone target="ACCEPT"><short>Ev</short></zone>')
        self.assertEqual(yerel._firewalld()["gelen"], "acik")

    def test_nftables(self):
        def zincir(ilke, kural="", aile="inet"):
            return (f"#!/usr/bin/nft -f\ndestroy table inet filter\ntable {aile} filter {{\n chain input {{\n"
                    f"  type filter hook input priority filter\n  {ilke}\n"
                    f"  ct state {{established, related}} accept\n  {kural}\n }}\n"
                    " chain forward {\n  type filter hook forward priority 0; policy drop;\n }\n}\n")
        for metin, beklenen in (
                (zincir("policy drop"), "kapali"), (zincir("policy accept"), "acik"), (zincir(""), "acik"),
                (zincir("policy accept", "counter drop"), "okunamadi"), (zincir("policy $ilke"), "okunamadi"),
                (zincir("policy drop", aile="ip"), "okunamadi"),
                (zincir("policy drop") + "include \"/x\"\n", "okunamadi"),
                (zincir("policy drop") + "delete table inet filter\n", "okunamadi"),
                (zincir("policy drop") + "flush ruleset\n", "okunamadi"), (zincir("policy drop")[:-3], "okunamadi"),
                (zincir("# policy drop"), "acik"), ("", "okunamadi")):
            self.yaz(self.etc / "nftables.conf", metin)
            self.assertEqual(yerel._nftables()["gelen"], beklenen, metin)

    def test_birden_fazla_duvar(self):
        self.ufw()
        self.yaz(self.etc / "firewalld" / "firewalld.conf", "DefaultZone=public\n")
        self.assertEqual(self.bak("firewalld", "ufw"), [])
        self.assertEqual(len(self.bak("ufw", "iptables")), 1)

    def test_kosu_adimi(self):
        self.birimler("ufw")
        bilgi = yerel.tara()  # dosyalar yok: temiz sayılmaz
        self.assertEqual(self.durum(bilgi)["guvenlik-duvari-varsayilan"], "atlandi")
        self.ufw()
        acik = yerel.tara()
        self.assertEqual(self.durum(acik)["guvenlik-duvari-varsayilan"], "tamam")
        b = next(x for x in self.bulgular(acik) if x["kural"] == "guvenlik-duvari-gelen|ufw")
        self.assertFalse(karsilastir.bakildi_mi(acik, bilgi, b))
        self.ufw("DROP")
        duzelen = yerel.tara()
        self.assertNotIn("guvenlik-duvari-gelen", self.kurallar(duzelen))
        self.assertTrue(karsilastir.bakildi_mi(acik, duzelen, b))
        self.birimler()  # duvar tümden kapatıldı: düzelme değil
        self.assertFalse(karsilastir.bakildi_mi(acik, yerel.tara(), b))


class Lynis(YerelTemel):
    def setUp(self):
        super().setUp()
        self.birimler()
        self.yaz(self.golge, "x")
        self.asil_golge = yerel._golge_okunamaz
        p = mock.patch.object(yerel, "_golge_okunamaz", lambda: True)
        p.start()
        self.addCleanup(p.stop)

    def test_yanlis_uyarilar_ayiklanir(self):
        self.lynis()
        self.saat("NTP=yes\nNTPSynchronized=yes")
        bilgi = yerel.tara()
        self.assertEqual(self.kurallar(bilgi) - {"guvenlik-duvari-yok"}, {"SSH-7408"})
        self.assertEqual([a["test"] for a in bilgi["ek"]["ayiklanan"]], ["AUTH-9228", "TIME-3185"])
        d = Path(bilgi["dizin"])
        self.assertIn("AUTH-9228", (d / "ham" / "lynis-report.dat").read_text(encoding="utf-8"))
        rapor = (d / "rapor.md").read_text(encoding="utf-8")
        for x in ("TIME-3185", "AUTH-9228", "güncelleme durumu denetlenmedi"):
            self.assertIn(x, rapor)
        self.assertEqual(self.durum(bilgi)["lynis"], "tamam")
        self.assertEqual(self.durum(bilgi)["lynis AUTH-9228"], "atlandi")

    def test_saat_dogrulanmazsa_kalir(self):
        self.lynis()
        self.assertIn("TIME-3185", self.kurallar(yerel.tara()))  # timedatectl yok
        for metin in ("NTP=yes\nNTPSynchronized=no", "NTP=no\nNTPSynchronized=yes"):
            self.saat(metin)
            self.assertIn("TIME-3185", self.kurallar(yerel.tara()))
        self.saat("NTP=yes\nNTPSynchronized=yes")
        self.lynis("warning[]=TIME-3185|systemd-timesyncd never successfully synchronized time|-|-|\n")
        self.assertIn("TIME-3185", self.kurallar(yerel.tara()))

    def test_golge_okunabiliyorsa_kalir(self):
        self.lynis()
        with mock.patch.object(yerel, "_golge_okunamaz", lambda: False):
            bilgi = yerel.tara()
        self.assertIn("AUTH-9228", self.kurallar(bilgi))
        self.assertNotIn("AUTH-9228", bilgi["ek"]["lynis_bakilamayan"])

    def test_paylasilan_golge_izni(self):
        with mock.patch.object(yerel.os, "access", lambda *a: False):
            self.assertTrue(self.asil_golge())
            self.golge.unlink()
            self.assertFalse(self.asil_golge())

    def test_karsilastirma(self):
        self.lynis(ek_profil=("skip-test=KRNL-6000",))
        self.saat("NTP=yes\nNTPSynchronized=yes")
        yeni = yerel.tara()
        eski = {**yeni, "ek": {}}

        def bakildi(test, eski=eski):
            return karsilastir.bakildi_mi(eski, yeni, {"arac": "lynis", "kural": f"{test}|x", "konum": f"yerel:{test}"})
        self.assertTrue(bakildi("TIME-3185"))
        self.assertTrue(bakildi("SSH-7408"))
        for test in ("AUTH-9228", "PKGS-7312", "KRNL-6000"):
            self.assertFalse(bakildi(test), test)
        self.assertFalse(bakildi("SSH-7408", {**yeni, "ek": {"root": True}}))

    def test_dis_sorgular_kapali(self):
        self.lynis()
        bilgi = yerel.tara()
        ham = Path(bilgi["dizin"]) / "ham"
        profil = (ham / "lynis-ek.prf").read_text(encoding="utf-8").splitlines()
        for x in ("skip-upgrade-test=yes", "refresh-repositories=no", "skip-test=NETW-2704", "skip-test=PKGS-7312"):
            self.assertIn(x, profil)
        self.assertNotIn("skip-test=PKGS-7398", profil)
        self.assertEqual((ham / "lynis-ek.prf").stat().st_mode & 0o777, 0o600)
        self.assertEqual((self.ev / "lynis-kostu").read_text(), repr([str(ham.resolve()), "http://127.0.0.1:9"]))

    def test_atlama_dogrulanamazsa_hata(self):
        for k in ({"uy": False}, {"calisan": ("SSH-7408", "NETW-2704")}, {"calisan": ()}):
            self.lynis(**k)
            bilgi = yerel.tara()
            self.assertEqual(self.durum(bilgi)["lynis"], "hata", k)
            self.assertNotIn("dis_sorgular", bilgi["ek"])
            self.assertIn("SSH-7408", self.kurallar(bilgi))

    def test_kapatilamiyorsa_calismaz(self):
        self.lynis()

        def calismadi():
            bilgi = yerel.tara()
            self.assertEqual(self.durum(bilgi)["lynis"], "hata")
            self.assertFalse((self.ev / "lynis-kostu").exists())
            return bilgi["hatalar"][0]
        self.yaz(self.etc / "lynis" / "custom.prf", "skip-test=KRNL-6000\nupload=yes\n")
        self.assertIn("upload", calismadi())
        self.yaz(self.etc / "lynis" / "custom.prf", "upload=no\n")
        with mock.patch.object(yerel.ayar, "metin_yaz", side_effect=OSError(28, "yer yok")):
            k = kosu.Kosu("yerel", "yerel:m", ["yerel"])
            self.assertEqual(yerel._lynis(k, "yerel:m"), [])
        self.assertEqual(k.adimlar[-1]["durum"], "hata")
        self.yaz(self.kaynak / "functions", "eski sürüm")
        calismadi()
        with mock.patch.object(yerel, "LYNIS_KAYNAKLARI", (self.ev / "yok",)):
            calismadi()


class Guncelleme(YerelTemel):
    def adim(self, govde, db=True):
        self.betik("pacman", govde)
        self.path_ekle(self.ev / "bin")
        if db:
            self.yaz(self.ev / "sync" / "core.db", "x")
            eski = time.time() - 3 * 86400 - 60
            os.utime(self.ev / "sync" / "core.db", (eski, eski))
        return yerel.tara()

    def test_bekleyen_paketler_ve_bayatlik(self):
        bilgi = self.adim("import sys\nassert sys.argv[1:] == ['-Qu']\nprint('a 1 -> 2')\nprint('b 1 -> 2')\n")
        self.assertEqual(self.durum(bilgi)["guncelleme-yerel-kayit"], "tamam")
        self.assertIn("2 paket", bilgi["ek"]["guncelleme"])
        self.assertIn("3 gün önce", bilgi["ek"]["guncelleme"])

    def test_bekleyen_yok_ve_hata(self):
        self.assertIn("0 paket", self.adim("import sys\nsys.exit(1)\n")["ek"]["guncelleme"])
        bilgi = self.adim("import sys\nsys.stderr.write('error')\nsys.exit(1)\n")
        self.assertEqual(self.durum(bilgi)["guncelleme-yerel-kayit"], "hata")

    def test_veritabani_yoksa(self):
        self.assertEqual(self.durum(self.adim("print('a')\n", db=False))["guncelleme"], "atlandi")


class Ucuca(YerelTemel):
    def test_sahte_ss_ve_lynis(self):
        self.betik("ss", """
import sys
print('tcp LISTEN 0 128 0.0.0.0:22000 0.0.0.0:* users:(("syncthing",pid=9,fd=3))')
""")
        self.lynis()
        self.betik("systemctl", "print('active')\n")
        self.path_ekle(self.ev / "bin")
        bilgi = yerel.tara()
        kurallar = {b["kural"] for b in self.bulgular(bilgi)}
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
        self.assertIn("guvenlik-duvari-yok", {b["kural"] for b in self.bulgular(bilgi)})

    def test_hedef_makine_adi(self):
        bilgi = yerel.tara()
        self.assertTrue(bilgi["hedef"].startswith("yerel:"))
        self.assertEqual(bilgi["tur"], "yerel")


if __name__ == "__main__":
    unittest.main()
