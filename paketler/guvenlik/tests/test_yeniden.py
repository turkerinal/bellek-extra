"""`yeniden` yalnız gerçekten yeniden bakılan bulguyu düzeltilmiş sayar; genel rapor bilinen açığı gizlemez."""

import contextlib
import http.server
import io
import json
import os
import threading
import unittest

from yardim import Temel

from guvenlik import cli, izin, kosu, web, yetki

A, B = "aa:11:22:33:44:55", "ba:22:33:44:55:66"


def calistir(*argv):
    cikti = io.StringIO()
    with contextlib.redirect_stdout(cikti), contextlib.redirect_stderr(io.StringIO()):
        kod = cli.ana(list(argv))
    return kod, cikti.getvalue()


def nmap_xml(**portlar):
    return "<nmaprun>" + "".join(
        f'<host><status state="up"/><address addr="192.168.77.{n[1:]}" addrtype="ipv4"/><ports>' + "".join(
            f'<port protocol="tcp" portid="{p}"><state state="open"/><service name="telnet"/></port>' for p in liste)
        + "</ports></host>" for n, liste in portlar.items()) + "</nmaprun>"


class YenidenTemel(Temel):
    def son(self):
        return kosu.kosular()[0].name

    def yeniden(self, ad):
        kod, cikti = calistir("yeniden", ad, "--json")
        return kod, json.loads(cikti)


class Ag(YenidenTemel):
    def setUp(self):
        super().setUp()
        self.cihaz("A", "sunucu", A)
        self.cihaz("B", "sunucu", B)
        self.komsu({"192.168.77.2": A, "192.168.77.3": B})

    def komsu(self, tablo):
        izin._onbellek.update(zaman=float("inf"), tablo=tablo)

    def nmap(self, kod=0, **portlar):
        self.betik("nmap", f"""
import sys
open(sys.argv[sys.argv.index("-oX") + 1], "w").write({nmap_xml(**portlar)!r})
sys.exit({kod})
""")
        self.path_ekle(self.ev / "bin")

    def ilk(self):
        self.nmap(h2=[23], h3=[23])
        calistir("ag", "tara")
        return self.son()

    def test_kapanan_port_duzelir(self):
        ad = self.ilk()
        self.nmap(h2=[], h3=[23])
        self.assertEqual(len(self.yeniden(ad)[1]["duzelen"]), 1)

    def test_kapali_cihazin_bulgusu_acik_kalir(self):
        ad = self.ilk()
        self.komsu({"192.168.77.2": A})
        self.nmap(h2=[23])
        r = self.yeniden(ad)[1]
        self.assertEqual((r["duzelen"], len(r["karsilastirilamayan"])), ([], 1))

    def test_ipsi_baska_kayitli_cihaza_gecen_bulgu_acik_kalir(self):
        ad = self.ilk()
        self.komsu({"192.168.77.2": B, "192.168.77.3": A})
        self.nmap(h2=[], h3=[])
        self.assertEqual(self.yeniden(ad)[1]["duzelen"], [])

    def test_hatali_tarama_duzeltmez_ve_kodu_1dir(self):
        ad = self.ilk()
        self.nmap(kod=1, h2=[], h3=[])
        kod, r = self.yeniden(ad)
        self.assertEqual((kod, r["duzelen"]), (1, []))

    def test_genel_rapor_derin_taramanin_bulgusunu_ve_son_tam_kosuyu_korur(self):
        self.nmap(h2=[2323])
        calistir("ag", "tara", "--host", "192.168.77.2", "--derin")
        derin = self.son()
        self.nmap(h2=[])
        calistir("ag", "tara", "--host", "192.168.77.2")
        self.assertIn(derin, json.loads(calistir("rapor", "--genel", "--json")[1])["kosular"])
        self.nmap(kod=1, h2=[])
        calistir("ag", "tara", "--host", "192.168.77.2", "--derin")
        self.assertIn(derin, json.loads(calistir("rapor", "--genel", "--json")[1])["kosular"])
        self.nmap(h2=[])
        calistir("ag", "tara", "--host", "192.168.77.2", "--derin")
        self.assertEqual(json.loads(calistir("rapor", "--genel", "--json")[1])["kosular"], [self.son()])


class Kod(YenidenTemel):
    def test_baska_klasorden_ayni_proje_taranir(self):
        proje = self.ev / "proje"
        proje.mkdir()
        (proje / "a.py").write_text('k = "AKIA' + "QWERTYUIOPASDFGH" + '"\n', encoding="utf-8")
        eski = os.getcwd()
        self.addCleanup(os.chdir, eski)
        os.chdir(proje)
        calistir("kod", ".", "--hizli")
        ad = self.son()
        os.chdir(self.ev)
        r = self.yeniden(ad)[1]
        self.assertEqual((r["hedef"], r["duzelen"]), (str(proje), []))
        self.assertGreater(r["bulgu_sayisi"], 0)
        # Yoksayılan dosyaya bakılmadı: düzelmiş sayılmaz.
        (proje / ".guvenlik-yoksay").write_text("a.py\n", encoding="utf-8")
        self.assertEqual(self.yeniden(ad)[1]["duzelen"], [])

    def test_bozuk_arac_ciktisi_temiz_degil(self):
        for govde in ("", "[{"):
            self.betik("gitleaks", f"""
import sys
open(sys.argv[sys.argv.index("--report-path") + 1], "w").write({govde!r})
""")
            self.path_ekle(self.ev / "bin")
            with self.subTest(govde=govde):
                self.assertEqual(calistir("kod", str(self.ev / "bin"), "--hizli")[0], 1)


class Web(YenidenTemel):
    def setUp(self):
        super().setUp()

        class Sunucu(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                self.send_response(200)
                self.end_headers()
        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Sunucu)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.addCleanup(self.kapat)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}/"

    def kapat(self):
        if self.httpd:
            self.httpd.shutdown()
            self.httpd.server_close()
            self.httpd = None

    def test_kapali_sunucu_duzelmis_degil(self):
        calistir("kapsam", "ekle", self.url)
        calistir("web", self.url)
        ad = self.son()
        self.kapat()
        kod, r = self.yeniden(ad)
        self.assertEqual((kod, r["duzelen"]), (1, []))
        self.assertTrue(r["karsilastirilamayan"])

    def test_suresi_dolan_riskli_yetki_zap_bulgusunu_kapatmaz(self):
        k = self.cihaz(servisler=[self.url], turler=["web-tarama", "riskli"])
        rapor = {"site": [{"@name": self.url, "alerts": [{"alert": "SQL Injection", "riskcode": "3", "pluginid": "1",
                                                          "instances": [{"uri": self.url}]}]}]}
        self.betik("zaproxy", f"""
import json, pathlib, sys
p = pathlib.Path(sys.argv[-1])
r = {rapor!r} if "activeScan" in p.read_text() else {{"site": []}}
(p.parent / "zaproxy.json").write_text(json.dumps(r))
""")
        self.path_ekle(self.ev / "bin")
        web.tara(self.url, "aktif")
        ad = self.son()
        zap = [b["id"] for b in kosu.bulgular_oku(kosu.kosu_bul(ad)) if b["arac"] == "zaproxy"]
        self.assertEqual(len(zap), 1)
        yetki.geri_al(k["id"], tur="riskli")
        self.assertIn(zap[0], self.yeniden(ad)[1]["karsilastirilamayan"])

    def test_http_konusmayan_servis_taramayi_dusurmez(self):
        import socketserver

        class Ham(socketserver.BaseRequestHandler):
            def handle(self):
                self.request.recv(1000)
                self.request.sendall(b"SSH-2.0-x\r\n")
        with socketserver.TCPServer(("127.0.0.1", 0), Ham) as s:
            threading.Thread(target=s.serve_forever, daemon=True).start()
            url = f"http://127.0.0.1:{s.server_address[1]}/"
            calistir("kapsam", "ekle", url)
            self.assertEqual(calistir("web", url)[0], 1)
            s.shutdown()


if __name__ == "__main__":
    unittest.main()
