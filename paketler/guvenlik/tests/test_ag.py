"""Ev ağı: keşif (sahte nmap/ip), port kuralları, envanter farkı, kapsam kapısı."""

import json
import unittest

from yardim import Temel

from guvenlik import ag, ayar, kapsam

CIDR = "192.168.77.0/24"

NMAP_KESIF = """<?xml version="1.0"?><nmaprun>
<host><status state="up"/><address addr="192.168.77.2" addrtype="ipv4"/>
  <address addr="AA:11:22:33:44:55" addrtype="mac" vendor="RouterCo"/></host>
<host><status state="up"/><address addr="192.168.77.3" addrtype="ipv4"/></host>
</nmaprun>"""

NMAP_TARA = """<?xml version="1.0"?><nmaprun>
<host><status state="up"/><address addr="192.168.77.2" addrtype="ipv4"/>
<address addr="AA:11:22:33:44:55" addrtype="mac" vendor="RouterCo"/>
<ports>
 <port protocol="tcp" portid="23"><state state="open"/><service name="telnet"/></port>
 <port protocol="tcp" portid="445"><state state="open"/><service name="microsoft-ds" product="Samba" version="4.9"/>
   <script id="smb-security-mode" output="message_signing: disabled (dangerous)"/></port>
 <port protocol="tcp" portid="22"><state state="open"/><service name="ssh"/></port>
</ports></host></nmaprun>"""


class TemelAg(Temel):
    def setUp(self):
        super().setUp()
        kapsam.ekle(CIDR, "kesif")
        self.betik("ip", """
import json, sys
if "-j" in sys.argv and "route" in sys.argv:
    print(json.dumps([{"dst": "192.168.77.0/24", "prefsrc": "192.168.77.9", "scope": "link"},
                      {"dst": "default", "gateway": "192.168.77.1"}]))
elif "-j" in sys.argv and "neigh" in sys.argv:
    print(json.dumps([{"dst": "192.168.77.2", "lladdr": "aa:11:22:33:44:55", "state": ["REACHABLE"]},
                      {"dst": "192.168.77.8", "lladdr": "BB:22:33:44:55:66", "state": ["STALE"]},
                      {"dst": "192.168.77.9", "lladdr": "CC:00:00:00:00:00", "state": ["FAILED"]},
                      {"dst": "10.1.1.1", "lladdr": "DD:00:00:00:00:00", "state": ["REACHABLE"]}]))
""")
        self.path_ekle(self.ev / "bin")

    def nmap(self, xml: str):
        self.betik("nmap", f"""
import sys
open(sys.argv[sys.argv.index("-oX") + 1], "w").write({xml!r})
""")
        self.path_ekle(self.ev / "bin")


class Yardimcilar(TemelAg):
    def test_yerel_alt_ag(self):
        self.assertEqual(ag.yerel_alt_ag(), "192.168.77.0/24")

    def test_yerel_alt_ag_ip_yok(self):
        import os
        self.betik("python3x", "pass\n")
        os.environ["PATH"] = str(self.ev / "bin")
        self.assertIsNone(ag.yerel_alt_ag())

    def test_komsular_failed_haric(self):
        k = ag.komsular()
        self.assertEqual(k["192.168.77.2"], "aa:11:22:33:44:55")
        self.assertEqual(k["192.168.77.8"], "bb:22:33:44:55:66")
        self.assertNotIn("192.168.77.9", k)

    def test_uretici_bilinmeyen(self):
        self.assertEqual(ag.uretici(""), "")
        self.assertEqual(ag.uretici("ff:ff:ff:ff:ff:ff"), "")


class Kesfet(TemelAg):
    def test_nmap_ile(self):
        self.nmap(NMAP_KESIF)
        bilgi = ag.kesfet(CIDR)
        env = ag.son_envanter()
        ipler = [c["ip"] for c in env["cihazlar"]]
        # nmap iki cihaz + ip neigh'ten yalnız ağ içindeki ARP kaydı
        self.assertEqual(ipler, ["192.168.77.2", "192.168.77.3", "192.168.77.8"])
        self.assertEqual(env["kaynak"], "nmap")
        self.assertEqual(env["cidr"], CIDR)
        mac = next(c for c in env["cihazlar"] if c["ip"] == "192.168.77.2")
        self.assertEqual(mac["mac"], "aa:11:22:33:44:55")
        self.assertEqual(mac["uretici"], "RouterCo")
        self.assertEqual(bilgi["ek"]["cihaz_sayisi"], 3)
        self.assertFalse(any("10.1.1.1" in c["ip"] for c in env["cihazlar"]))

    def test_ikinci_kosuda_yeni_cihaz_bulgusu(self):
        self.nmap(NMAP_KESIF)
        ag.kesfet(CIDR)
        self.nmap(NMAP_KESIF.replace("192.168.77.3", "192.168.77.4"))
        bilgi = ag.kesfet(CIDR)
        from pathlib import Path
        from guvenlik import kosu
        b = kosu.bulgular_oku(Path(bilgi["dizin"]))
        self.assertEqual(len(b), 1)
        self.assertIn("192.168.77.4", b[0]["başlık"] if "başlık" in b[0] else b[0]["baslik"])
        self.assertTrue(b[0]["kural"].startswith("yeni-cihaz|"))

    def test_kapsam_disi_komut_calistirilmaz(self):
        self.nmap(NMAP_KESIF)
        with self.assertRaises(kapsam.KapsamHata):
            ag.kesfet("8.8.8.0/24")
        self.assertEqual([p for p in (self.ev / "veri" / "kosular").glob("*")] if (self.ev / "veri" / "kosular").exists() else [], [])

    def test_yerel_alt_ag_kullanilir(self):
        self.nmap(NMAP_KESIF)
        bilgi = ag.kesfet()
        self.assertEqual(bilgi["hedef"], CIDR)

    def test_seviye_yetersizse(self):
        kapsam.sil(CIDR)
        kapsam.ekle(CIDR, "pasif")
        with self.assertRaises(kapsam.KapsamHata):
            ag.kesfet(CIDR)


class Tara(TemelAg):
    def test_port_kurallari_ve_smb(self):
        self.nmap(NMAP_TARA)
        bilgi = ag.tara("192.168.77.2")
        from pathlib import Path
        from guvenlik import kosu
        b = {x["kural"]: x for x in kosu.bulgular_oku(Path(bilgi["dizin"]))}
        self.assertEqual(b["telnet"]["ciddiyet"], "yuksek")
        self.assertEqual(b["smb"]["ciddiyet"], "orta")
        self.assertEqual(b["ssh"]["ciddiyet"], "bilgi")
        self.assertEqual(b["smb-imza"]["ciddiyet"], "orta")
        self.assertIn("Samba", b["smb"]["aciklama"])

    def test_envanter_portlarla_guncellenir(self):
        self.nmap(NMAP_KESIF)
        ag.kesfet(CIDR)
        self.nmap(NMAP_TARA)
        ag.tara("192.168.77.2")
        env = ag.son_envanter()
        c = next(c for c in env["cihazlar"] if c["ip"] == "192.168.77.2")
        self.assertTrue(c["portlar_tarandi"])
        self.assertEqual({p["port"] for p in c["portlar"]}, {22, 23, 445})
        # taranmayan cihaz korunur
        self.assertIn("192.168.77.3", [x["ip"] for x in env["cihazlar"]])

    def test_kapsam_disi_host(self):
        with self.assertRaises(kapsam.KapsamHata):
            ag.tara("192.168.99.1")

    def test_envanter_yoksa_uyarir(self):
        with self.assertRaises(kapsam.KapsamHata):
            ag.tara()


class Fark(TemelAg):
    def _env(self, ad, cihazlar):
        ayar.json_yaz(ayar.ag_dizini() / ad, {"zaman": "x", "cidr": CIDR, "kaynak": "test", "cihazlar": cihazlar})

    def test_yetersiz(self):
        self.assertFalse(ag.fark()["yeterli"])

    def test_yeni_kaybolan_port(self):
        self._env("envanter-20260101-000000.json", [
            {"ip": "192.168.77.2", "mac": "aa:11:22:33:44:55", "portlar_tarandi": True,
             "portlar": [{"port": 22}, {"port": 80}]},
            {"ip": "192.168.77.3", "mac": "bb:00:00:00:00:00", "portlar": []}])
        self._env("envanter-20260102-000000.json", [
            {"ip": "192.168.77.2", "mac": "aa:11:22:33:44:55", "portlar_tarandi": True,
             "portlar": [{"port": 22}, {"port": 443}]},
            {"ip": "192.168.77.5", "mac": "cc:00:00:00:00:00", "portlar": []}])
        f = ag.fark()
        self.assertTrue(f["yeterli"])
        self.assertEqual(len(f["yeni_cihaz"]), 1)
        self.assertIn("192.168.77.5", f["yeni_cihaz"][0])
        self.assertEqual(len(f["kaybolan_cihaz"]), 1)
        self.assertEqual(f["yeni_port"], ["192.168.77.2:443"])
        self.assertEqual(f["kapanan_port"], ["192.168.77.2:80"])

    def test_taranmamis_cihazda_port_farki_yok(self):
        self._env("envanter-20260101-000000.json", [
            {"ip": "192.168.77.2", "portlar_tarandi": False, "portlar": [{"port": 80}]}])
        self._env("envanter-20260102-000000.json", [
            {"ip": "192.168.77.2", "portlar_tarandi": True, "portlar": []}])
        f = ag.fark()
        self.assertEqual((f["yeni_port"], f["kapanan_port"]), ([], []))


if __name__ == "__main__":
    unittest.main()
