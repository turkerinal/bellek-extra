"""Dış araçlara verilen komutlar: yönlendirme kapatma ve kapsam dışına çıkmama."""

import json
import threading
import http.server
import unittest
from unittest import mock
from pathlib import Path

from yardim import Temel

from guvenlik import araclar, ayar, kapsam, kosu, sinir, web, yetki


class Sunucu(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.end_headers()
        self.wfile.write(b"<html><title>x</title></html>")


class DisAracKomutlari(Temel):
    @classmethod
    def setUpClass(cls):
        cls.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Sunucu)
        cls.port = cls.httpd.server_address[1]
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()

    def url(self):
        return f"http://127.0.0.1:{self.port}/?id=1"

    def kok(self):
        return f"http://127.0.0.1:{self.port}/"

    def test_her_arac_kendi_yetkisini_ister(self):
        self.cihaz(servisler=[self.kok()], turler=["web-tarama"])
        izler = {ad: self._argv_kaydet(ad) for ad in ("nikto", "sqlmap", "zaproxy")}
        bilgi = web.tara(self.url(), "aktif", parametre="id")
        self.assertTrue(izler["nikto"].exists())
        self.assertFalse(izler["sqlmap"].exists())
        self.assertIn("sqlmap: web-enjeksiyon yetkisi yok", bilgi["atlananlar"])
        plan = (Path(bilgi["dizin"]) / "ham" / "zap-plan.yaml").read_text(encoding="utf-8")
        self.assertNotIn("activeScan", plan)

    def test_riskli_yetkiyle_zap_aktif_ama_nikto_yok(self):
        self.cihaz(servisler=[self.kok()], turler=["riskli"])
        izler = {ad: self._argv_kaydet(ad) for ad in ("nikto", "zaproxy")}
        bilgi = web.tara(self.url(), "aktif")
        self.assertFalse(izler["nikto"].exists())
        plan = (Path(bilgi["dizin"]) / "ham" / "zap-plan.yaml").read_text(encoding="utf-8")
        self.assertIn("activeScan", plan)

    def test_yetki_tarama_sirasinda_biterse_sonraki_arac_calismaz(self):
        k = self.cihaz(servisler=[self.kok()], turler=["web-tarama"])
        iz = self._argv_kaydet("nikto")
        asil = web.yerlesik
        self.addCleanup(setattr, web, "yerlesik", asil)

        def geri_alan(*a):
            yetki.geri_al(k["id"])
            return asil(*a)
        web.yerlesik = geri_alan
        bilgi = web.tara(self.url(), "aktif")
        self.assertFalse(iz.exists())
        self.assertTrue(any(h.startswith("nikto: izin") for h in bilgi["hatalar"]))
        self.assertGreater(bilgi["bulgu_sayisi"], 0)  # o ana kadarki bulgular kaybolmaz

    def test_araca_giden_hedef_ikinci_hedef_tasiyamaz(self):
        h = web.arac_hedefi(self.kok() + "x,192.168.1.0/24?id=1,2*&u=http://a/%0Ab")
        self.assertNotRegex(h, r"[,*\s]")
        self.assertTrue(h.startswith(self.kok() + "x%2C192.168.1.0/24?id=1%2C2%2A"))
        self.assertNotIn("\n", web.arac_hedefi(self.kok() + "a%0Ab%20c"))
        self.assertEqual(web.arac_hedefi(self.kok() + "app/?id=1"), self.kok() + "app/?id=1")

    def test_arac_suresi_yetkinin_kalan_suresini_asamaz(self):
        k = self.cihaz(servisler=[self.kok()])
        yetki.ver(yetki.hazirla(k, self.kok(), "riskli", 5))
        kalan = web.izin.kalan_sn(self.kok(), "riskli")
        self.assertTrue(0 < kalan <= 300)
        self.assertEqual(web.adim.sinirli(kalan), int(kalan))
        self.assertEqual(web.izin.kalan_sn(self.kok(), "web-tarama"), 0)

    def test_turkce_yol_ve_bozuk_yonlendirme_taramayi_dusurmez(self):
        kapsam.ekle(kapsam.hazirla(self.kok(), "kesif"))
        self.assertEqual(web.tara(self.kok() + "ş?q=ğ", "pasif")["hatalar"], [])
        yanit = {"durum": 302, "basliklar": [("location", "http://[")], "govde": b"", "url": ""}
        with mock.patch.object(web.bekci, "http_istek", return_value=yanit):
            self.assertTrue(any("geçersiz adres" in a for a in web.tara(self.kok(), "pasif")["atlananlar"]))

    def test_zap_deseni_hedefin_disina_uymaz(self):
        for hedef, uyan, uymayan in (
                ("http://192.168.1.5/", ("http://192.168.1.5/x", "http://192.168.1.5:80/x?y", "http://192.168.1.5"),
                 ("http://192.168.1.5:8080/", "http://192x168.1.5/", "http://192.168.1.50/")),
                ("https://a.example.com/app?id=1|.*", ("https://a.example.com/app", "https://a.example.com:443/app/x"),
                 ("https://a.example.com:4433/app", "https://a.example.com/app-admin", "http://192.168.1.1/admin"))):
            for u in uyan:
                self.assertRegex(u, web._zap_deseni(hedef))
            for u in uymayan:
                self.assertNotRegex(u, web._zap_deseni(hedef))

    def test_parametre_sorguda_gecen_tek_ad_olmali(self):
        self.cihaz(servisler=[self.kok()], turler=["web-enjeksiyon"])
        for p in ("id,user-agent", "yok"):
            with self.subTest(p=p), self.assertRaises(kapsam.KapsamHata):
                web.tara(self.url(), "aktif", parametre=p)

    def _argv_kaydet(self, ad: str, cikti_arg: str | None = None):
        kayit = self.ev / f"{ad}-argv.json"
        if cikti_arg:
            govde = f"""
import json, sys
open({str(kayit)!r}, "w").write(json.dumps(sys.argv))
# aracın yazacağı dosya
o = sys.argv[sys.argv.index({cikti_arg!r}) + 1]
open(o, "w").write("")
"""
        else:
            govde = f"""
import json, sys
open({str(kayit)!r}, "w").write(json.dumps(sys.argv))
"""
        self.betik(ad, govde)
        self.path_ekle(self.ev / "bin")
        return kayit

    def test_sqlmap_yonlendirme_izlemez(self):
        kayit = self._argv_kaydet("sqlmap")
        self.cihaz(servisler=[self.kok()], turler=["web-enjeksiyon"])
        web.tara(self.url(), "aktif", parametre="id")
        argv = json.loads(kayit.read_text(encoding="utf-8"))
        self.assertIn("--ignore-redirects", argv)
        self.assertIn("--batch", argv)
        self.assertIn("--level", argv)

    def test_nuclei_yonlendirme_izlemez(self):
        kayit = self._argv_kaydet("nuclei", "-o")
        kapsam.ekle(kapsam.hazirla(self.kok(), "kesif"))
        web.tara(self.url(), "kesif")
        argv = json.loads(kayit.read_text(encoding="utf-8"))
        self.assertIn("-disable-redirects", argv)
        self.assertIn("-silent", argv)

    def test_gobuster_yonlendirme_izlemez(self):
        kayit = self._argv_kaydet("gobuster", "-o")
        self.cihaz(servisler=[self.kok()], turler=["web-tarama"])
        web.tara(self.url(), "aktif")
        argv = json.loads(kayit.read_text(encoding="utf-8"))
        self.assertFalse([a for a in argv if "redirect" in a or a == "-r"])  # izlememek varsayılan, bayrağı yok

    def test_dis_araclar_yalniz_kapsamdaki_hedefi_alir(self):
        kayit = self._argv_kaydet("nikto", "-o")
        self.cihaz(servisler=[self.kok()], turler=["web-tarama"])
        web.tara(self.url(), "aktif")
        argv = json.loads(kayit.read_text(encoding="utf-8"))
        hedefler = [a for a in argv if a.startswith("http")]
        self.assertEqual(hedefler, [self.url()])

    def test_zaproxy_telemetri_ve_guncelleme_kapali(self):
        kayit = self._argv_kaydet("zaproxy")
        kapsam.ekle(kapsam.hazirla(self.kok(), "kesif"))
        web.tara(self.url(), "kesif")
        argv = json.loads(kayit.read_text(encoding="utf-8"))
        self.assertIn("-cmd", argv)
        self.assertIn("-silent", argv)
        self.assertIn("-notel", argv)
        self.assertIn("-autorun", argv)

    def test_zaproxy_aktif_taramada_da_telemetri_kapali(self):
        kayit = self._argv_kaydet("zaproxy")
        self.cihaz(servisler=[self.kok()], turler=["riskli"])
        web.tara(self.url(), "aktif")
        argv = json.loads(kayit.read_text(encoding="utf-8"))
        self.assertIn("-silent", argv)
        self.assertIn("-notel", argv)

    def test_zap_baseline_telemetri_kapali(self):
        kayit = self._argv_kaydet("zap-baseline.py", "-J")
        kapsam.ekle(kapsam.hazirla(self.kok(), "kesif"))
        web.tara(self.url(), "kesif")
        argv = json.loads(kayit.read_text(encoding="utf-8"))
        self.assertIn("-z", argv)
        z_deger = argv[argv.index("-z") + 1]
        self.assertIn("-silent", z_deger)
        self.assertIn("-notel", z_deger)

    def test_httpx_yalniz_verilen_adrese_gider(self):
        kayit = self._argv_kaydet("httpx-toolkit")
        ortam = self.ev / "httpx-ortam"
        self.betik("httpx-toolkit", f"""
import json, os, sys
open({str(kayit)!r}, "w").write(json.dumps(sys.argv))
open({str(ortam)!r}, "w").write(os.environ["HOME"] + "\\n" + os.environ["XDG_CONFIG_HOME"])
print(json.dumps({{"url": sys.argv[2], "status_code": 200, "webserver": "x/1"}}))
""")
        kapsam.ekle(kapsam.hazirla(self.kok(), "kesif"))
        bilgi = web.tara(self.url(), "kesif")
        argv = json.loads(kayit.read_text(encoding="utf-8"))
        self.assertEqual([a for a in argv if a.startswith("http")], [self.url()])
        self.assertIn("-no-fallback-scheme", argv)
        self.assertIn("-rl", argv)
        self.assertFalse([a for a in argv if "follow" in a])
        ham = Path(bilgi["dizin"]) / "ham"
        for yol in ortam.read_text(encoding="utf-8").splitlines():  # kullanıcının ayar dosyası okunmaz
            self.assertTrue(yol.startswith(str(ham)))
        self.assertFalse((ham / "httpx-ev").exists())
        self.assertTrue(any(a["ad"] == "httpx" and a["durum"] == "tamam" for a in bilgi["adimlar"]))

    def test_httpx_pasifte_atlanir(self):
        kayit = self._argv_kaydet("httpx-toolkit")
        kapsam.ekle(kapsam.hazirla(self.kok(), "pasif"))
        bilgi = web.tara(self.url(), "pasif")
        self.assertFalse(kayit.exists())
        self.assertTrue(any(a.startswith("httpx: seviye pasif") for a in bilgi["atlananlar"]))

    def test_hedefe_ulasma_kaniti_gerekir(self):
        self.cihaz(servisler=[self.kok()], turler=["web-tarama", "web-enjeksiyon"])
        kapsam.ekle(kapsam.hazirla(self.kok(), "kesif"))
        ret, olur = '{"template":"a","error":"connection refused"}\n', '{"template":"b","error":"none"}\n'

        def tara(iz, site='[{"@name": "x"}]', dusen=None):
            def calistir(argv, **k):
                if argv[0] == dusen:
                    canli.return_value = False
                if argv[0] == "nuclei":
                    Path(argv[argv.index("-trace-log") + 1]).write_text(iz, encoding="utf-8")
                if argv[0] == "nikto":
                    Path(argv[argv.index("-o") + 1]).write_text('{"vulnerabilities": []}', encoding="utf-8")
                if k.get("cikti"):
                    ayar.metin_yaz(k["cikti"], "all tested parameters do not appear to be injectable\n")
                if "-autorun" in argv:
                    (Path(argv[-1]).parent / "zaproxy.json").write_text('{"site": %s}' % site, encoding="utf-8")
                return {"kod": 0, "stdout": "", "stderr": "", "sure": 0, "zaman_asimi": False}
            with mock.patch.object(araclar, "bul", lambda ad: ad), mock.patch.object(web, "_zap_komutu", lambda: "zap"), \
                    mock.patch.object(araclar, "calistir", side_effect=calistir), \
                    mock.patch.object(web, "_yanit_veriyor", return_value=True) as canli, \
                    mock.patch.object(sinir, "denetle"):  # aynı sonuçsuz komut bilerek yineleniyor
                adimlar = web.tara(self.url(), "aktif", parametre="id")["adimlar"]
            return {a["ad"] for a in adimlar if a["durum"] == "tamam"}

        self.assertLessEqual({"nuclei", "zaproxy", "nikto", "gobuster", "sqlmap"}, tara(olur))
        self.assertIn("nuclei", tara(ret + olur))
        self.assertNotIn("nuclei", tara(ret))
        self.assertNotIn("nuclei", tara(olur * 30 + ret * 20))  # hedef ortada düştü
        self.assertNotIn("nuclei", tara(ret * 9 + olur))  # isteklerin çoğu engellendi
        self.assertNotIn("zaproxy", tara(olur, site="[]"))
        self.assertFalse({"nikto", "gobuster", "sqlmap"} & tara(olur, dusen="nikto"))  # tarama sırasında çöktü

    def test_yanit_veriyor(self):
        kapsam.ekle(kapsam.hazirla(self.kok(), "kesif"))
        self.assertTrue(web._yanit_veriyor(self.url(), "kesif"))
        with mock.patch.object(web.bekci, "http_istek", return_value={"durum": 502}):
            self.assertFalse(web._yanit_veriyor(self.url(), "kesif"))
        with mock.patch.object(web.bekci, "http_istek", side_effect=ConnectionRefusedError()):
            self.assertFalse(web._yanit_veriyor(self.url(), "kesif"))

    def test_zap_argumansiz_sarmalayici_zap_sh_kullanir(self):
        sarmalayici = self.ev / "bin" / "zaproxy"
        sarmalayici.parent.mkdir(exist_ok=True)
        sarmalayici.write_text("#!/bin/sh\ncd /usr/share/zaproxy\n./zap.sh\ncd -\n", encoding="utf-8")
        sarmalayici.chmod(0o755)
        gercek = self.ev / "zap.sh"
        gercek.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        gercek.chmod(0o755)
        self.path_ekle(self.ev / "bin")
        with mock.patch.object(web, "_ZAP_SH_ADAYLARI", (str(gercek),)):
            self.assertEqual(web._zap_komutu(), str(gercek))
        sarmalayici.write_text('#!/bin/sh\nexec ./zap.sh "$@"\n', encoding="utf-8")
        with mock.patch.object(web, "_ZAP_SH_ADAYLARI", (str(gercek),)):
            self.assertEqual(web._zap_komutu(), str(sarmalayici))


if __name__ == "__main__":
    unittest.main()
