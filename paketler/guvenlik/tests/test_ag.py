"""Ev ağı: keşif (sahte nmap/ip), port kuralları, envanter farkı, kapsam kapısı."""

import json
import unittest
from unittest import mock

from yardim import Temel

from guvenlik import ag, ayar, cihaz, izin, kapsam, sinir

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
        kapsam.ekle(kapsam.hazirla(CIDR, "kesif"))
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
        # Sahte taramanın "açık" portlarına gerçek bağlantı denenmesin.
        for ad in ("guvenlik.zayif.denetle", "guvenlik.ag._panel_denetimi"):
            yama = mock.patch(ad, return_value=[])
            yama.start()
            self.addCleanup(yama.stop)

    def nmap(self, xml: str):
        self.betik("nmap", f"""
import sys
open(sys.argv[sys.argv.index("-oX") + 1], "w").write({xml!r})
""")
        self.path_ekle(self.ev / "bin")


class AltAg(TemelAg):
    def rota(self, *rotalar):
        with mock.patch("guvenlik.ag._rotalar", return_value=[
                {"dst": d, "dev": dev, **({"prefsrc": "x", "scope": "link"} if "/" in d else {})}
                for d, dev in rotalar]):
            return ag.yerel_alt_ag()

    def test_docker_agi_ev_agi_sanilmaz(self):
        docker, ev = ("172.17.0.0/16", "docker0"), ("192.168.1.0/24", "enp3s0")
        self.assertEqual(self.rota(docker, ("172.18.0.0/16", "br-1a2b"), ev), "192.168.1.0/24")
        self.assertEqual(self.rota(docker, ("192.168.5.0/24", "eth1"), ev, ("default", "enp3s0")), "192.168.1.0/24")
        self.assertEqual(self.rota(docker), "172.17.0.0/16")

    def test_vpn_varsayilan_yolsa_ev_agi_secilir(self):
        self.assertEqual(self.rota(("default", "tun0"), ("10.8.0.0/24", "tun0"), ("172.17.0.0/16", "docker0"),
                                   ("192.168.1.0/24", "wlan0")), "192.168.1.0/24")

    def test_varsayilan_yoldaki_kopru_ev_agidir(self):
        self.assertEqual(self.rota(("192.168.9.0/24", "eth1"), ("192.168.1.0/24", "br-lan"), ("default", "br-lan")),
                         "192.168.1.0/24")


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

    def test_degismeyen_agda_kesif_engellenmez(self):
        self.nmap(NMAP_KESIF)
        for _ in range(6):
            ag.kesfet(CIDR)

    def test_yarim_kesif_envantere_yazilmaz(self):
        self.betik("nmap", "import sys\nsys.exit(1)\n")
        self.assertTrue(ag.kesfet(CIDR)["hatalar"])
        self.assertIsNone(ag.son_envanter())

    def test_seviye_yetersizse(self):
        kapsam.sil(CIDR)
        kapsam.ekle(kapsam.hazirla(CIDR, "pasif"))
        with self.assertRaises(kapsam.KapsamHata):
            ag.kesfet(CIDR)


class Tara(TemelAg):
    def setUp(self):
        super().setUp()
        self.kutu = self.cihaz("Modem", "modem", "aa:11:22:33:44:55")

    def test_kapsamdaki_agda_kayitsiz_cihaz_taranmaz(self):
        self.nmap(NMAP_TARA)
        with self.assertRaises(kapsam.KapsamHata) as e:
            ag.tara("192.168.77.8")
        self.assertIn("cihaz ekle", str(e.exception))

    def test_varsayilan_yalniz_kayitli_cihazlari_tarar(self):
        iz = self.ev / "argv.json"
        self.betik("nmap", f"""
import json, sys
json.dump(sys.argv, open({str(iz)!r}, "w"))
open(sys.argv[sys.argv.index("-oX") + 1], "w").write({NMAP_TARA!r})
""")
        ag.tara()
        argv = json.loads(iz.read_text(encoding="utf-8"))
        self.assertEqual([a for a in argv if a.startswith("192.168.")], ["192.168.77.2"])
        self.assertIn("--max-rate", argv)

    def test_ip_tarama_sirasinda_el_degistirirse_sonuc_atilir(self):
        self.nmap(NMAP_TARA)
        asil = ag.araclar.calistir
        self.addCleanup(setattr, ag.araclar, "calistir", asil)

        def calistir(argv, **k):
            r = asil(argv, **k)
            if "-sT" in argv:
                izin._onbellek.update(zaman=float("inf"), tablo={"192.168.77.2": "bb:22:33:44:55:66"})
            return r
        ag.araclar.calistir = calistir
        bilgi = ag.tara("192.168.77.2")
        self.assertEqual(bilgi["bulgu_sayisi"], 0)
        self.assertTrue(any("başka bir cihaza geçti" in h for h in bilgi["hatalar"]))
        self.assertNotIn("envanter", bilgi["ek"])

    def test_nmap_hata_kodu_temiz_sayilmaz(self):
        self.betik("nmap", "import sys\nsys.exit('bilinmeyen bayrak')\n")
        bilgi = ag.tara("192.168.77.2")
        self.assertTrue(bilgi["hatalar"])
        self.assertIsNone(ag.son_envanter())

    def test_yarim_kalan_xml_biten_cihazi_verir(self):
        self.betik("nmap", f"""
import sys
open(sys.argv[sys.argv.index("-oX") + 1], "w").write({NMAP_TARA.replace("</nmaprun>", "<host><status")!r})
sys.exit(1)
""")
        bilgi = ag.tara("192.168.77.2")
        self.assertTrue(bilgi["hatalar"])
        self.assertGreater(bilgi["bulgu_sayisi"], 0)

    def test_hedef_acik_cihaz_sayisina_gore_degismez(self):
        self.nmap(NMAP_TARA)
        tek = ag.tara()["hedef"]
        self.cihaz("NAS", "sunucu", "ba:22:33:44:55:66")
        izin._onbellek.update(zaman=float("inf"), tablo={"192.168.77.2": "aa:11:22:33:44:55",
                                                         "192.168.77.3": "ba:22:33:44:55:66"})
        self.assertEqual(ag.tara()["hedef"], tek)
        self.nmap(NMAP_KESIF)
        ag.kesfet(CIDR)
        self.nmap(NMAP_TARA)
        izin._onbellek["zaman"] = None
        self.assertEqual(ag.tara()["hedef"], tek)

    def test_sifir_kodlu_bozuk_xml_temiz_sayilmaz(self):
        for xml in ("", "<nmaprun><host></nmaprun>"):
            self.nmap(xml)
            with self.subTest(xml=xml):
                self.assertTrue(ag.tara("192.168.77.2")["hatalar"])

    def test_derin_tek_cihaz_ister(self):
        with self.assertRaises(kapsam.KapsamHata):
            ag.tara(derin=True)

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

    def test_kayitli_cihaz_yoksa_uyarir(self):
        cihaz.sil(self.kutu["id"])
        with self.assertRaises(kapsam.KapsamHata):
            ag.tara()

    def test_ayni_tarama_yinelenince_durur(self):
        self.nmap(NMAP_TARA)
        for _ in range(4):
            ag.tara("192.168.77.2")
        with self.assertRaises(sinir.SinirHata):
            ag.tara("192.168.77.2")


class Fark(TemelAg):
    def _env(self, ad, cihazlar):
        ayar.json_yaz(ayar.ag_dizini() / ad, {"zaman": "x", "cidr": CIDR, "kaynak": "test", "cihazlar": cihazlar})

    def test_yetersiz(self):
        self.assertFalse(ag.fark()["yeterli"])

    def test_yeni_kaybolan_port(self):
        t = {"kaynak": "nmap", "derin": False, "yanit": True, "zaman": "x"}
        self._env("envanter-20260101-000000.json", [
            {"ip": "192.168.77.2", "mac": "aa:11:22:33:44:55", "portlar_tarandi": True, "tarama": {**t, "kosu": "a"},
             "portlar": [{"port": 22}, {"port": 80}]},
            {"ip": "192.168.77.3", "mac": "bb:00:00:00:00:00", "portlar": []}])
        self._env("envanter-20260102-000000.json", [
            {"ip": "192.168.77.2", "mac": "aa:11:22:33:44:55", "portlar_tarandi": True, "tarama": {**t, "kosu": "b"},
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
