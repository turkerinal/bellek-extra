"""`yeniden` yalnız gerçekten yeniden bakılan bulguyu düzeltilmiş sayar; genel rapor bilinen açığı gizlemez."""

import contextlib
import http.server
import io
import json
import os
import threading
import unittest
from unittest import mock

from yardim import Temel

from guvenlik import ayristicilar, bulgu, cli, izin, kapsam, karsilastir, kosu, web, yetki

A, B = "aa:11:22:33:44:55", "ba:22:33:44:55:66"


def calistir(*argv):
    cikti = io.StringIO()
    with contextlib.redirect_stdout(cikti), contextlib.redirect_stderr(io.StringIO()):
        kod = cli.ana(list(argv))
    return kod, cikti.getvalue()


def nmap_xml(**portlar):
    return "<nmaprun>" + "".join(
        f'<host><status state="up"/><address addr="192.168.77.{n[1:]}" addrtype="ipv4"/><ports>'
        '<extraports state="closed" count="997"/>' + "".join(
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
        yama = mock.patch("guvenlik.zayif.denetle", return_value=[])  # sahte açık porta gerçek bağlantı denenmesin
        yama.start()
        self.addCleanup(yama.stop)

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


    def test_yanit_vermeyen_cihazin_bulgusu_acik_kalir(self):
        ad = self.ilk()
        self.betik("nmap", f"""
import sys
open(sys.argv[sys.argv.index("-oX") + 1], "w").write({nmap_xml(h2=[], h3=[]).replace("closed", "filtered")!r})
""")
        self.assertEqual(self.yeniden(ad)[1]["duzelen"], [])

    def test_yerlesik_tarama_nmap_bulgusunu_kapatmaz_ve_sessiz_cihaz_temiz_degil(self):
        ad = self.ilk()
        (self.ev / "bin" / "nmap").unlink()
        os.environ["PATH"] = str(self.ev / "bin")
        for durum, taranan in (("kapali", 2), ("yok", 0)):
            with self.subTest(durum=durum), mock.patch("guvenlik.bekci.tcp_yokla", return_value=durum):
                r = self.yeniden(ad)[1]
                self.assertEqual((r["duzelen"], len(r["ek"]["taranan"])), ([], taranan))

    def test_bir_cihazin_izni_duserse_otekinin_sonucu_kalir(self):
        os.environ["PATH"] = str(self.ev / "bin")

        def yokla(ip, port, *a, **k):
            if ip.endswith(".2"):
                raise kapsam.KapsamHata("izin düştü")
            return "acik" if port == 23 else "kapali"
        with mock.patch("guvenlik.bekci.tcp_yokla", yokla):
            self.assertEqual(calistir("ag", "tara")[0], 1)
        self.assertEqual(list(kosu.kosu_oku(kosu.kosular()[0])["ek"]["taranan"]), ["192.168.77.3"])

    def test_genel_rapor_kapali_cihazin_bulgusunu_korur(self):
        ad = self.ilk()
        self.komsu({"192.168.77.2": A})
        self.nmap(h2=[])
        calistir("ag", "tara")
        r = json.loads(calistir("rapor", "--genel", "--json")[1])
        self.assertEqual(r["kosular"], [self.son(), ad])
        with open(r["rapor"], encoding="utf-8") as f:
            metin = f.read()
        self.assertIn("192.168.77.3:23", metin)
        self.assertNotIn("192.168.77.2:23", metin)  # onun kapandığı görüldü


class Kural(unittest.TestCase):
    """bakildi_mi karar tablosu."""

    def karar(self, tur, bulgu, eski=None, yeni=None, adimlar=("yerlesik-web",), hedef="h", yeni_hedef="h"):
        adim = [{"ad": a, "durum": "tamam"} for a in adimlar]
        ek = {"istenen": ["http://h/"], "http_durum": 200} if tur == "web" else {}
        return karsilastir.bakildi_mi(
            {"tur": tur, "hedef": hedef, "adimlar": adim, "komut": [], **(eski or {})},
            {"tur": tur, "hedef": yeni_hedef, "adimlar": adim, "komut": [], "ek": ek, **(yeni or {})},
            {"arac": "yerlesik", "konum": "http://h/", **bulgu})

    def test_web(self):
        self.assertTrue(self.karar("web", {}))
        self.assertTrue(self.karar("web", {"konum": "h:443"}))
        self.assertFalse(self.karar("web", {}, yeni_hedef="baska"))
        self.assertFalse(self.karar("web", {"konum": "http://h/eski-yonlendirme"}))
        self.assertFalse(self.karar("web", {}, yeni={"ek": {}}))  # 5xx
        self.assertFalse(self.karar("web", {}, yeni={"ek": {"istenen": ["http://h/"], "http_durum": 502}}))
        self.assertFalse(self.karar("web", {"arac": "nikto"}))
        self.assertTrue(self.karar("web", {"arac": "nikto"}, adimlar=("yerlesik-web", "nikto")))
        self.assertFalse(self.karar("web", {"arac": "nikto"}, adimlar=("nikto",)))  # sunucuya ulaşılamadı

    def test_web_yetki(self):
        zap = {"arac": "zaproxy"}
        adimlar = ("yerlesik-web", "zaproxy")

        def ek(**k):
            return {"ek": {"istenen": ["http://h/"], "http_durum": 200, **k}}
        dar, genis = ek(seviye="aktif", yetkiler="web-tarama"), ek(seviye="aktif", yetkiler="web-tarama, riskli")
        self.assertFalse(self.karar("web", zap, genis, dar, adimlar))
        self.assertTrue(self.karar("web", zap, dar, genis, adimlar))
        self.assertFalse(self.karar("web", zap, ek(seviye="aktif"), dar, adimlar))  # 0.2 koşusu
        self.assertTrue(self.karar("web", zap, ek(seviye="kesif"), ek(seviye="kesif"), adimlar))
        sql = {"arac": "sqlmap"}
        p = {"komut": ["web", "u", "--parametre", "id"]}
        self.assertTrue(self.karar("web", sql, p, {**p, **ek()}, ("yerlesik-web", "sqlmap")))
        self.assertFalse(self.karar("web", sql, p, {**ek(), "komut": ["web", "u", "--parametre", "q"]},
                                    ("yerlesik-web", "sqlmap")))

    def test_yerel_ve_birlesik(self):
        self.assertTrue(self.karar("yerel", {"konum": "0.0.0.0:80"}, adimlar=("ss",)))
        self.assertFalse(self.karar("yerel", {"kural": "guvenlik-duvari-yok"}, adimlar=("ss",)))
        b = {"arac": "gitleaks", "araclar": ["gitleaks", "yerlesik"], "konum": "yok.py:1"}
        self.assertFalse(self.karar("kod", b, adimlar=("yerlesik-sir",)))
        self.assertTrue(self.karar("kod", b, adimlar=("yerlesik-sir", "gitleaks")))
        self.assertFalse(self.karar("ag-kesfet", {}, adimlar=("nmap",)))

    def test_kaldirilan_arac(self):
        b = {"araclar": ["bandit", "semgrep"], "arac": "bandit", "konum": "yok.py:3"}
        self.assertTrue(self.karar("kod", b, adimlar=("bandit",)))  # destekli araç yeniden baktı
        self.assertFalse(self.karar("kod", b, adimlar=("gitleaks",)))
        self.assertFalse(self.karar("kod", {**b, "arac": "semgrep"}, adimlar=("bandit",)))
        for tur, arac in (("kod", "semgrep"), ("kod", "trivy"), ("web", "nuclei"), ("web", "httpx")):
            self.assertFalse(self.karar(tur, {"arac": arac, "konum": "http://h/" if tur == "web" else "yok.py:1"},
                                        adimlar=("yerlesik-web", "yerlesik-sir", "bandit", "nikto")))

    def test_hatali_adim_tamam_sayilmaz(self):
        self.assertFalse(self.karar("web", {}, yeni={"adimlar": [
            {"ad": "yerlesik-web", "durum": "tamam"}, {"ad": "yerlesik-web", "durum": "hata"}]}))


class Kod(YenidenTemel):
    def proje(self, metin):
        proje = self.ev / "proje"
        proje.mkdir(exist_ok=True)
        (proje / "a.py").write_text(metin, encoding="utf-8")
        return proje

    SIR = 'k = "AKIA' + "QWERTYUIOPASDFGH" + '"\n'

    def test_eski_kosunun_kaldirilan_arac_bulgusu_acik_kalir(self):
        proje = self.proje("k = 1\n")
        k = kosu.Kosu("kod", str(proje), ["kod", str(proje), "--hizli"])  # 0.4 koşusu bu seçeneği taşıyabilir
        k.tamam("semgrep", 1, 1)
        k.bitir([bulgu.yeni("semgrep", "sast", "yuksek", "Eski açık", "a.py:1", str(proje), kural="x")])
        kod, cikti = self.yeniden(self.son())
        self.assertEqual((kod, cikti["duzelen"], len(cikti["karsilastirilamayan"])), (0, [], 1))
        genel = karsilastir.guncel([(kosu.kosu_oku(p), kosu.bulgular_oku(p)) for p in kosu.kosular()])
        self.assertIn("Eski açık", [b["baslik"] for _, liste in genel for b in liste])  # genel raporda da durur

    def test_kaldirilan_aracla_birlikte_bulunan_satiri_kayan_sir_duzelmis_sayilmaz(self):
        proje = self.proje("\n" + self.SIR)
        k = kosu.Kosu("kod", str(proje), ["kod", str(proje)])
        k.bitir([{**bulgu.yeni("trivy", "sir", "yuksek", "Sır", "a.py:1", str(proje), kural="x", kanit="AKIA…"),
                  "araclar": ["trivy", "yerlesik"]}])
        self.assertEqual(self.yeniden(self.son())[1]["duzelen"], [])

    def test_silinen_sir_duzelir(self):
        calistir("kod", str(self.proje(self.SIR)))
        ad = self.son()
        self.proje("k = 1\n")
        self.assertEqual(len(self.yeniden(ad)[1]["duzelen"]), 1)

    def test_satiri_kayan_sir_duzelmis_sayilmaz(self):
        calistir("kod", str(self.proje(self.SIR)))
        ad = self.son()
        self.proje("# yeni satır\n" + self.SIR)
        self.assertEqual(self.yeniden(ad)[1]["duzelen"], [])

    @unittest.skipIf(os.name == "nt" or os.geteuid() == 0, "izin denetimi yok")
    def test_okunamayan_dosya_duzelmis_sayilmaz(self):
        proje = self.proje(self.SIR)
        calistir("kod", str(proje))
        ad = self.son()
        os.chmod(proje / "a.py", 0)
        self.assertEqual(self.yeniden(ad)[1]["duzelen"], [])

    def test_atlanan_buyuk_dosya_ve_dosya_siniri_duzelmis_saymaz(self):
        proje = self.proje(self.SIR)
        calistir("kod", str(proje))
        ad = self.son()
        self.proje(self.SIR + "#" * (cli.kod.AZAMI_BOYUT + 1))
        self.assertEqual(self.yeniden(ad)[1]["duzelen"], [])
        self.proje(self.SIR)
        with mock.patch.object(cli.kod, "AZAMI_DOSYA", 0):
            kod, r = self.yeniden(ad)
        self.assertEqual((kod, r["duzelen"]), (1, []))

    def test_bagimlilik_dosyasi_yoksa_hata_degil_calismayan_arac_hata(self):
        proje = self.proje("x = 1\n")
        self.betik("osv-scanner", "import sys\nsys.exit(128)\n")
        self.path_ekle(self.ev / "bin")
        self.assertEqual(calistir("kod", str(proje))[0], 0)
        (self.ev / "bin" / "gitleaks").write_bytes(b"\x7fELFbozuk")
        os.chmod(self.ev / "bin" / "gitleaks", 0o755)
        self.assertEqual(calistir("kod", str(proje))[0], 1)
        self.assertTrue(kosu.kosu_oku(kosu.kosular()[0])["adimlar"][-1]["ad"].startswith("yerlesik"))

    def test_sqlmap_sonuca_varmadiysa_temiz_degil(self):
        self.assertTrue(ayristicilar.coz("sqlmap", "[CRITICAL] unable to connect to the target URL", "h")[1])
        self.assertFalse(ayristicilar.coz("sqlmap", "all tested parameters do not appear to be injectable", "h")[1])

    def test_baska_klasorden_ayni_proje_taranir(self):
        proje = self.ev / "proje"
        proje.mkdir()
        (proje / "a.py").write_text('k = "AKIA' + "QWERTYUIOPASDFGH" + '"\n', encoding="utf-8")
        eski = os.getcwd()
        self.addCleanup(os.chdir, eski)
        os.chdir(proje)
        calistir("kod", ".")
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
                self.assertEqual(calistir("kod", str(self.ev / "bin"))[0], 1)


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
