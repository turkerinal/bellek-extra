"""Tek komutta ağ denetimi: keşif + kayıtlı cihaz taraması + zayıf ayar + bir öncekine göre fark. Gerçek nmap yok."""

import contextlib
import gzip
import io
import json
import time
import unittest
from pathlib import Path
from unittest import mock

from test_zayif import IP, TemelZayif, yanit
from yardim import Temel

from guvenlik import adim, ag, araclar, ayar, bulgu, cli, izin, kapsam, karsilastir, kosu, sinir, zayif
from guvenlik.ayristicilar import nmap

CIDR = "192.168.77.0/24"
A, B, C = "aa:11:22:33:44:55", "ba:22:33:44:55:66", "ca:33:44:55:66:77"


def calistir(*argv):
    cikti = io.StringIO()
    with contextlib.redirect_stdout(cikti), contextlib.redirect_stderr(io.StringIO()):
        kod = cli.ana(list(argv))
    return kod, cikti.getvalue()


def host(ip, *portlar, kapali=True):
    """`portlar`: numara ya da (numara, servis, ürün, sürüm)."""
    metin = f'<host><status state="up"/><address addr="{ip}" addrtype="ipv4"/><ports>'
    metin += f'<extraports state="{"closed" if kapali else "filtered"}" count="990"/>'
    for p in portlar:
        no, servis, urun, surum = p if isinstance(p, tuple) else (p, "bilinmeyen", "", "")
        metin += (f'<port protocol="tcp" portid="{no}"><state state="open"/>'
                  f'<service name="{servis}" product="{urun}" version="{surum}"/></port>')
    return metin + "</ports></host>"


class Taban(Temel):
    def setUp(self):
        super().setUp()
        self.argv = self.ev / "nmap-argv.jsonl"
        self.betik("ip", """
import json, sys
if "route" in sys.argv:
    print(json.dumps([{"dst": "192.168.77.0/24", "prefsrc": "192.168.77.9", "scope": "link"}]))
else:
    print("[]")
""")
        self.path_ekle(self.ev / "bin")
        self.zayif = mock.Mock(return_value=[])
        for yama in (mock.patch("guvenlik.zayif.denetle", self.zayif),
                     mock.patch("guvenlik.ag.komsular", lambda: dict(self.tablo)),
                     mock.patch("guvenlik.ag._cozumleyici_kapsamda", return_value=False),
                     mock.patch("guvenlik.ag._panel_denetimi", return_value=[])):
            yama.start()
            self.addCleanup(yama.stop)
        self.panel = ag._panel_denetimi
        self.komsu({"192.168.77.2": A})

    def komsu(self, tablo):
        self.tablo = tablo
        izin._onbellek.update(zaman=float("inf"), tablo=tablo)

    def kapsa(self):
        kapsam.ekle(kapsam.hazirla(CIDR, "kesif"))

    def nmap(self, tara="", kesif="", kod=0):
        self.betik("nmap", f"""
import json, sys
a = sys.argv[1:]
open({str(self.argv)!r}, "a").write(json.dumps(a) + "\\n")
govde = {kesif!r} if "-sn" in a else {tara!r}
open(a[a.index("-oX") + 1], "w").write("<nmaprun>" + govde + "</nmaprun>")
sys.exit({kod})
""")

    def cagrilar(self):
        return [json.loads(x) for x in self.argv.read_text(encoding="utf-8").splitlines()] if self.argv.exists() else []

    def bulgu(self, konum, kural="zayif-x", hedef="kayitli-cihazlar"):
        return bulgu.yeni("yerlesik", "ag", "yuksek", "Zayıf ayar", konum, hedef, kural=kural)


class Zayif(Taban):
    def setUp(self):
        super().setUp()
        self.kayit = self.cihaz("Modem", "modem", A)

    def test_cagrilir_ve_adim_yazilir(self):
        self.nmap(host("192.168.77.2", 23))
        self.zayif.side_effect = lambda c, k, h, y: [self.bulgu("192.168.77.2:23")]
        r = ag.tara()
        c, kayit, hedef, _ = self.zayif.call_args.args
        self.assertEqual((c["ip"], [p["port"] for p in c["portlar"]], kayit["id"], hedef),
                         ("192.168.77.2", [23], self.kayit["id"], "kayitli-cihazlar"))
        self.assertIn("zayif-ayar", [a["ad"] for a in r["adimlar"] if a["durum"] == "tamam"])
        self.assertEqual(r["ek"]["zayif_bakilan"], ["192.168.77.2"])
        self.assertEqual(r["bulgu_sayisi"], 2)

    def test_hata_oteki_sonuclari_silmez(self):
        self.cihaz("B", "sunucu", B)
        self.komsu({"192.168.77.2": A, "192.168.77.3": B})
        self.nmap(host("192.168.77.2", 23) + host("192.168.77.3", 23))

        def denetle(c, k, h, y):
            if c["ip"].endswith(".2"):
                raise ValueError("bozuk yanıt")
            return [self.bulgu("192.168.77.3:23")]
        self.zayif.side_effect = denetle
        r = ag.tara()
        self.assertEqual(r["bulgu_sayisi"], 3)
        self.assertTrue(any("192.168.77.2" in h and "bozuk yanıt" in h for h in r["hatalar"]))
        self.assertEqual(r["ek"]["zayif_bakilan"], ["192.168.77.3"])

    def test_ip_once_el_degistirdiyse_istek_gitmez(self):
        self.nmap(host("192.168.77.2", 23))
        asil = adim.calistir

        def sonra_degis(*a, **k):
            r = asil(*a, **k)
            self.komsu({"192.168.77.2": B})
            return r
        with mock.patch("guvenlik.adim.calistir", sonra_degis):
            r = ag.tara()
        self.zayif.assert_not_called()
        self.assertEqual((r["bulgu_sayisi"], r["ek"]["taranan"]), (0, {}))

    def test_ip_denetim_sirasinda_el_degistirdiyse_sonuc_atilir(self):
        self.nmap(host("192.168.77.2", 23))

        def denetle(c, *a):
            self.komsu({"192.168.77.2": B})
            return [self.bulgu("192.168.77.2:23")]
        self.zayif.side_effect = denetle
        r = ag.tara()
        self.assertEqual((r["bulgu_sayisi"], r["ek"]["taranan"]), (0, {}))
        self.assertTrue(any("başka bir cihaza geçti" in h for h in r["hatalar"]))
        self.assertIsNone(ag.son_envanter())

    def test_yalniz_guvenli_betikler(self):
        self.nmap(host("192.168.77.2"))
        ag.tara()
        a = self.cagrilar()[0]
        betikler = a[a.index("--script") + 1]
        # Kaynağı okunmuş açık liste: yeni ad ancak betiğin kaynağı okunup buraya da yazılarak eklenir.
        self.assertEqual(set(betikler.split(",")), {"smb-protocols", "smb2-security-mode", "smb-security-mode",
                                                    "ftp-anon", "ssl-cert", "http-title"})
        for yasak in ("jdwp", "ftp-bounce", "*", " or ", "default", "safe", "version,", "discovery", "external",
                      "brute", "intrusive", "exploit",
                      "vuln", "dos", "auth", "malware", "fuzzer", "enum", "mqtt", "-A", "-sC"):
            self.assertNotIn(yasak, " ".join(a))
        self.assertEqual(a[a.index("--script-args") + 1], "smbnoguest=1")
        self.assertLess(int(a[a.index("--version-intensity") + 1]), 7)  # -sV'nin kendi betikleri 7'de başlar

    def test_yeniden_basarisiz_zayif_denetim_bulguyu_kapatmaz(self):
        self.nmap(host("192.168.77.2", 9999))
        self.zayif.side_effect = lambda *a: [self.bulgu("192.168.77.2:9999")]
        ilk = ag.tara()["ad"]
        self.zayif.side_effect = OSError("x")
        self.assertEqual(json.loads(calistir("yeniden", ilk, "--json")[1])["duzelen"], [])
        self.zayif.side_effect = None
        self.assertEqual(len(json.loads(calistir("yeniden", ilk, "--json")[1])["duzelen"]), 1)


class Yalitim(Taban):
    def setUp(self):
        super().setUp()
        self.cihaz("Modem", "modem", A)
        self.cihaz("B", "sunucu", B)
        self.komsu({"192.168.77.2": A, "192.168.77.3": B})

    def test_bozuk_panel_yaniti_taramayi_dusurmez(self):
        self.nmap(host("192.168.77.2", 23, 80, 8080) + host("192.168.77.3", 23))

        def panel(ip, port, *a):
            if port == 80:
                raise ValueError("x")
            return [self.bulgu(f"{ip}:{port}", "panel")]
        self.panel.side_effect = panel
        r = ag.tara()
        self.assertEqual(set(r["ek"]["taranan"]), {"192.168.77.2", "192.168.77.3"})
        self.assertEqual(r["bulgu_sayisi"], 3)
        self.assertEqual(r["hatalar"], ["panel: 192.168.77.2:80: ValueError"])
        self.assertEqual(r["ek"]["yanitsiz_panel"], ["192.168.77.2:80"])

    def test_ag_kilidi_hatasi_yutulmaz(self):
        self.nmap(host("192.168.77.2", 80))
        for sahte in (self.panel, self.zayif):
            sahte.side_effect = AssertionError
            with self.assertRaises(AssertionError):
                ag.tara()
            sahte.side_effect = None

    def test_panel_istegi_oncesi_kimlik(self):
        self.kapsa()  # kapsamdaki ağda istek IP kime geçerse geçsin izinlidir
        self.nmap(host("192.168.77.2", 80, 443, 8080))

        def istek(ip, port, *a):
            self.komsu({"192.168.77.2": C})
            return []
        self.panel.side_effect = istek
        r = ag.tara("192.168.77.2")
        self.assertEqual(self.panel.call_count, 1)
        self.assertEqual(r["ek"]["taranan"], {})

    def test_panel_siniri(self):
        self.nmap(host("192.168.77.2", *[(p, "http", "", "") for p in range(20000, 20025)]))
        r = ag.tara("192.168.77.2")
        self.assertEqual((self.panel.call_count, len(r["ek"]["yanitsiz_panel"])), (20, 5))
        self.assertTrue(any(x.startswith("panel:") for x in r["atlananlar"]))
        self.panel.reset_mock()
        with mock.patch("guvenlik.ag.AZAMI_PANEL_SURESI", 0):
            r = ag.tara("192.168.77.2")
        self.assertEqual((self.panel.call_count, len(r["ek"]["yanitsiz_panel"])), (0, 25))

    def test_yerlesik_taramada_ip_degisirse_durur(self):
        self.kapsa()
        sayac = []

        def yokla(ip, port, *a, **k):
            sayac.append(ip)
            if ip.endswith(".2"):
                self.komsu({"192.168.77.2": C, "192.168.77.3": B})
            return "kapali"
        with mock.patch("guvenlik.bekci.tcp_yokla", yokla), mock.patch("guvenlik.ag.ThreadPoolExecutor", SiraliHavuz):
            r = ag.tara()
        self.assertEqual(sayac.count("192.168.77.2"), 1)
        self.assertEqual(list(r["ek"]["taranan"]), ["192.168.77.3"])

    def test_ipv6_host_reddedilir(self):
        for h in ("::1", "[::1]", "fe80::1", "::ffff:192.168.77.2"):
            for islem in ("tara", "denetle"):
                hata = io.StringIO()
                with self.subTest(h=h), contextlib.redirect_stderr(hata):
                    self.assertEqual(cli.ana(["ag", islem, "--host", h]), 2)
                    self.assertIn("IPv6", hata.getvalue())

    def test_kanitta_betik_ciktisi_yok(self):
        c = {"ip": "192.168.77.2", "portlar": [
            {"port": 21, "servis": "ftp", "urun": "vsftpd", "surum": "3", "betikler": {"ftp-anon": "aile-foto.zip"}},
            {"port": 445, "servis": "", "betikler": {"smb-security-mode": "SERI-1\nmessage_signing: disabled"}}]}
        self.assertEqual([x["kanit"] for x in ag.port_bulgulari(c, "h")],
                         ["ftp vsftpd 3", "", "smb-security-mode: message_signing: disabled"])


class SiraliHavuz:
    map = staticmethod(map)

    def __init__(self, *_):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *_):
        pass


class YerlesikTarama(Taban):
    """nmap yok; bekci.tcp_yokla sahte. `durum`: port -> art arda dönecek yanıtlar (sonuncusu yinelenir)."""

    def setUp(self):
        super().setUp()
        self.cihaz("Modem", "modem", A)

    def tara(self, *yanitlar):
        yanitlar = list(yanitlar)

        def yokla(ip, port, *a, **k):
            if port != 23:
                return "kapali"
            return yanitlar.pop(0) if len(yanitlar) > 1 else yanitlar[0]
        with mock.patch("guvenlik.bekci.tcp_yokla", yokla):
            return ag.tara("192.168.77.2")

    def yeniden(self, ad, port_durumu):
        with mock.patch("guvenlik.bekci.tcp_yokla", side_effect=lambda ip, p, *a, **k: port_durumu.get(p, "kapali")):
            return json.loads(calistir("yeniden", ad, "--json")[1])

    def test_tek_zaman_asimi_yeniden_denenir(self):
        self.assertEqual(self.tara("yok", "acik")["ek"]["acik_port"], {"192.168.77.2": [23]})

    def test_acikken_susan_port_belirsizdir_ikinci_kez_susunca_kapanir(self):
        ad = self.tara("acik")["ad"]
        r = self.yeniden(ad, {23: "yok", 3389: "yok"})
        self.assertEqual((r["duzelen"], r["ek"]["yanitsiz_panel"]), ([], ["192.168.77.2:23"]))
        f = ag.fark()
        self.assertEqual((f["kapanan_port"], f["gorulmeyen_bulgu"], len(f["bakilamayan_bulgu"])), ([], [], 1))
        self.assertIn("yanıt vermedi: 23", f["karsilastirilamayan"][0])
        self.tara("yok")
        self.assertEqual(ag.fark()["kapanan_port"], ["192.168.77.2:23"])

    def test_belirsiz_port_yine_acilinca_yeni_degildir(self):
        for yanit in ("acik", "yok", "acik"):
            self.tara(yanit)
        self.assertEqual(ag.fark()["yeni_port"], [])

    def test_reddedilen_port_duzelir(self):
        ad = self.tara("acik")["ad"]
        self.assertEqual(len(self.yeniden(ad, {})["duzelen"]), 1)


class ParmakIzi(Taban):
    def setUp(self):
        super().setUp()
        self.cihaz("Modem", "modem", A)

    def test_eski_kabul_isareti_arac_ve_hedef_degisince_gecer(self):
        self.nmap(host("192.168.77.2", (23, "telnet", "X", "1")))
        for arac in ("nmap", "yerlesik"):  # 0.3 iki adı da yazabiliyordu
            for hedef in ("192.168.77.2", "kayitli-cihazlar"):
                eski = bulgu.yeni(arac, "ag", "yuksek", "Telnet", "192.168.77.2:23", hedef, kural="telnet")
                for h in (None, "192.168.77.2"):
                    with self.subTest(arac=arac, hedef=hedef, h=h):
                        sinir._dosya().unlink(missing_ok=True)
                        kosu.isaretle(eski, "kabul")
                        b, = kosu.bulgular_oku(Path(ag.tara(h)["dizin"]))
                        self.assertEqual((b["durum"], b["arac"]), ("kabul", "yerlesik"))
                        ayar.durum_dosyasi().unlink()

    def test_eski_nmap_kaydi_yeni_kosuda_gorulmus_sayilir(self):
        eski = bulgu.yeni("nmap", "ag", "yuksek", "Telnet", "192.168.77.2:23", "192.168.77.2", kural="telnet")
        yeni = ag.port_bulgulari({"ip": "192.168.77.2", "portlar": [{"port": 23}]}, "192.168.77.2")
        self.assertTrue(karsilastir.goruldu(eski, karsilastir.izler(yeni)))

    def test_ayni_port_iki_aracla_ve_iki_kosu_turuyle_tek_bulgu(self):
        def genel():
            return json.loads(calistir("rapor", "--genel", "--json")[1])["kosular"]
        self.nmap(host("192.168.77.2", (23, "telnet", "", "")))
        ag.tara("192.168.77.2")
        ag.tara()
        self.assertEqual(len(genel()), 1)
        (self.ev / "bin" / "nmap").unlink()
        with mock.patch("guvenlik.bekci.tcp_yokla", side_effect=lambda ip, p, *a, **k: "acik" if p == 23 else "kapali"):
            ag.tara("192.168.77.2")
        self.assertEqual(len(genel()), 1)

    def test_kabul_edilen_bulgu_farkta_yeni_diye_donmez(self):
        self.zayif.side_effect = lambda c, k, h, y: [self.bulgu("192.168.77.2:9999", hedef=h)]
        self.nmap(host("192.168.77.2", 9999))
        b, = kosu.bulgular_oku(Path(ag.tara("192.168.77.2")["dizin"]))
        kosu.isaretle(b, "kabul")
        r = ag.tara()
        self.assertEqual([x["durum"] for x in kosu.bulgular_oku(Path(r["dizin"]))], ["kabul"])
        f = ag.fark()
        self.assertEqual((f["yeni_bulgu"], f["ilk_kez_bakilan"], f["gorulmeyen_bulgu"]), ([], [], []))


class Kapsayici(Taban):
    def test_kesif_kaptan_yapilmaz_tarama_yapilir(self):
        self.kapsa()
        self.cihaz("Modem", "modem", A)
        cagri = []

        def kap_calistir(ad, argv, **k):
            cagri.append((argv, k))
            Path(argv[argv.index("-oX") + 1]).write_text(f"<nmaprun>{host('192.168.77.2', 23)}</nmaprun>",
                                                         encoding="utf-8")
            return {"kod": 0, "stdout": "", "stderr": "", "zaman_asimi": False, "sure": 0.1}
        with mock.patch("guvenlik.kap.hazir_mi", return_value=True), \
                mock.patch("guvenlik.kap.calistir", kap_calistir), \
                mock.patch("guvenlik.bekci.tcp_yokla", side_effect=lambda ip, *a, **k: "acik" if ip.endswith(".2")
                           else "yok"):
            k = ag.kesfet(CIDR)
            self.assertEqual(cagri, [])
            r = ag.tara()
        self.assertTrue(any("kapsayıcı" in x for x in k["atlananlar"]))
        self.assertEqual(ag.envanterler()[0].exists() and k["ek"]["cihaz_sayisi"], 1)
        (argv, ek), = cagri
        self.assertEqual((argv[0], ek["ag"], ek["hedefler"], ek["yaz"]),
                         ("nmap", "hedef", ["192.168.77.2"], [Path(r["dizin"]) / "ham"]))
        self.assertIn("nmap", [a["ad"] for a in r["adimlar"] if a["durum"] == "tamam"])

    def test_kap_hatasi_adim_hatasidir(self):
        self.cihaz("Modem", "modem", A)
        with mock.patch("guvenlik.kap.hazir_mi", return_value=True), \
                mock.patch("guvenlik.kap.calistir", side_effect=araclar.AracHata("imaj yok")):
            r = ag.tara()
        self.assertEqual(r["hatalar"], ["nmap: imaj yok"])
        self.assertIsNone(ag.son_envanter())

    def test_kap_bu_makineye_ulasamazsa_ag_cihazlari_yine_taranir(self):
        self.cihaz("Modem", "modem", A)
        self.cihaz("Bilgisayar", "sunucu", "yerel")

        def kap_calistir(ad, argv, *, hedefler, **k):
            if "127.0.0.1" in hedefler:
                raise araclar.AracHata("ulaşılamaz")
            Path(argv[argv.index("-oX") + 1]).write_text(f"<nmaprun>{host('192.168.77.2', 23)}</nmaprun>",
                                                         encoding="utf-8")
            return {"kod": 0, "stdout": "", "stderr": "", "zaman_asimi": False, "sure": 0.1}
        with mock.patch("guvenlik.kap.hazir_mi", return_value=True), mock.patch("guvenlik.kap.calistir", kap_calistir):
            r = ag.denetle()
        self.assertEqual(list(r["tara"]["ek"]["taranan"]), ["192.168.77.2"])
        self.assertEqual((r["tara"]["hatalar"], r["bakilamayan_cihaz"]), (["nmap: ulaşılamaz"], ["Bilgisayar"]))


class Denetle(Taban):
    KESIF = "".join(host(f"192.168.77.{n}") for n in (2, 3, 9))

    def test_tek_komutta_hepsi(self):
        self.kapsa()
        self.cihaz("Modem", "modem", A)
        self.cihaz("Bilgisayar", "sunucu", "yerel")
        self.komsu({"192.168.77.2": A, "192.168.77.3": C})
        self.nmap(host("192.168.77.2", 23) + host("127.0.0.1", 22), self.KESIF)
        kod, cikti = calistir("ag", "denetle", "--json")
        r = json.loads(cikti)
        self.assertEqual(kod, 0)
        self.assertEqual(set(r["tara"]["ek"]["taranan"]), {"192.168.77.2", "127.0.0.1"})
        self.assertEqual(len(r["kayitsiz"]), 1)  # bu makinenin kendi ağ adresi (.9) kayıtsız sayılmaz
        self.assertIn("192.168.77.3", r["kayitsiz"][0])
        self.assertEqual(r["bakilamayan_cihaz"], [])
        self.assertFalse(r["fark"]["yeterli"])
        self.assertTrue(r["tara"]["bulgular"])
        tarama = [a for a in self.cagrilar() if "-sT" in a]
        self.assertEqual(tarama[0][-2:], ["192.168.77.2", "127.0.0.1"])
        # Bekçi iki alt adımı ayrı anahtarla birer kez tanır.
        self.assertEqual(len(sinir._oku()), 2)
        self.assertEqual({k["sayac"] for k in sinir._oku().values()}, {0})

    def test_yineleme_sinirina_dorduncu_yinelemede_takilir(self):
        self.kapsa()
        self.cihaz("Modem", "modem", A)
        self.nmap(host("192.168.77.2", 23), self.KESIF)
        self.assertEqual([calistir("ag", "denetle")[0] for _ in range(5)], [0, 0, 0, 0, 2])

    def test_kapsam_disinda_kesif_atlanir(self):
        self.cihaz("Modem", "modem", A)
        self.nmap(host("192.168.77.2", 23))
        kod, cikti = calistir("ag", "denetle")
        self.assertEqual(kod, 0)
        self.assertEqual(sum("keşif atlandı" in s for s in cikti.splitlines()), 1)
        self.assertTrue(all("-sn" not in a for a in self.cagrilar()))

    def test_tek_cihazda_kesif_yok(self):
        self.kapsa()
        self.cihaz("Modem", "modem", A)
        self.nmap(host("192.168.77.2", 23), self.KESIF)
        for secim in (("--cihaz", "Modem", "--derin"), ("--host", "192.168.77.2")):
            self.assertEqual(calistir("ag", "denetle", *secim)[0], 0)
        self.assertTrue(all("-sn" not in a for a in self.cagrilar()))
        self.assertIn("-p-", self.cagrilar()[0])
        self.assertEqual(calistir("ag", "denetle", "--derin")[0], 2)
        self.assertEqual(calistir("ag", "denetle", "--host", "192.168.77.3")[0], 2)

    def test_kayitli_cihaz_yoksa_soyler_ve_eklemez(self):
        self.kapsa()
        self.nmap("", self.KESIF)
        kod, cikti = calistir("ag", "denetle")
        self.assertEqual(kod, 2)
        self.assertIn("guvenlik cihaz ekle", cikti)
        self.assertIn("kayıtlı değil, taranmadı (3)", cikti)
        self.assertEqual(json.loads(calistir("cihaz", "liste", "--json")[1]), [])
        self.assertTrue(all("-sT" not in a for a in self.cagrilar()))

    def test_gorunmeyen_cihaz_bakilamadi(self):
        self.cihaz("Modem", "modem", A)
        self.cihaz("Yazıcı", "iot", B)
        self.cihaz("Bilgisayar", "sunucu", "yerel")
        self.komsu({})
        self.nmap(host("127.0.0.1", 22))
        r = json.loads(calistir("ag", "denetle", "--json")[1])
        self.assertEqual(r["bakilamayan_cihaz"], ["Modem", "Yazıcı"])
        self.assertEqual(list(r["tara"]["ek"]["taranan"]), ["127.0.0.1"])

    def test_cikti_kisa(self):
        self.kapsa()
        self.cihaz("Modem", "modem", A)
        self.nmap(host("192.168.77.2", 21, 80, (22, "ssh", "X", "1")), self.KESIF)
        calistir("ag", "denetle")
        self.nmap(host("192.168.77.2", 23, 445, 3389, 5900, 6379, 9200, (22, "ssh", "X", "2")),
                  self.KESIF.replace("77.3", "77.4"))
        self.zayif.side_effect = OSError("x")
        kod, cikti = calistir("ag", "denetle")
        self.assertEqual(kod, 1)
        self.assertLessEqual(len(cikti.splitlines()), 20, cikti)
        for metin in ("yeni port (6)", "kapanan port (2)", "yeni cihaz (1)", "kaybolan cihaz (1)", "ssh X 1 → ssh X 2",
                      "rapor:"):
            self.assertIn(metin, cikti)

    def test_yeniden_ayni_hedefleri_tarar(self):
        self.cihaz("Bilgisayar", "sunucu", "yerel")
        self.komsu({})
        self.nmap(host("127.0.0.1", 23))
        ad = json.loads(calistir("ag", "denetle", "--json")[1])["tara"]["ad"]
        self.nmap(host("127.0.0.1"))
        self.assertEqual(len(json.loads(calistir("yeniden", ad, "--json")[1])["duzelen"]), 1)

    def test_yalniz_loopback_dinleyen_port_aga_acik_sayilmaz(self):
        self.cihaz("Bilgisayar", "sunucu", "yerel")
        self.komsu({})
        self.betik("ss", """
print("LISTEN 0 128 127.0.0.1:6379 0.0.0.0:*")
print("LISTEN 0 128 127.0.0.1:23 0.0.0.0:*")
print("LISTEN 0 128 0.0.0.0:23 0.0.0.0:*")
""")
        self.nmap(host("127.0.0.1", 23, 6379))
        r = json.loads(calistir("ag", "denetle", "--json")[1])["tara"]
        self.assertEqual([b["kural"] for b in r["bulgular"]], ["telnet"])
        self.assertTrue(any("6379" in x for x in r["atlananlar"]))
        self.assertEqual([p["port"] for p in self.zayif.call_args.args[0]["portlar"]], [23])
        # Farkta da görünmez; ağa açılınca yeni porttur.
        self.nmap(host("127.0.0.1", 23, 6379, 5432))
        self.ss("127.0.0.1:6379", "0.0.0.0:23", "127.0.0.1:5432")
        self.assertEqual(json.loads(calistir("ag", "denetle", "--json")[1])["fark"]["yeni_port"], [])
        self.ss("0.0.0.0:6379", "0.0.0.0:23", "127.0.0.1:5432")
        self.assertEqual(json.loads(calistir("ag", "denetle", "--json")[1])["fark"]["yeni_port"], ["127.0.0.1:6379"])

    def ss(self, *adresler, kod=0):
        self.betik("ss", f"import sys\nfor a in {adresler!r}: print('LISTEN 0 128', a, '0.0.0.0:*')\nsys.exit({kod})\n")

    def test_ss_okunamazsa_bakilamadi_ve_yalniz_ag_adresi_dinleyen(self):
        self.cihaz("Bilgisayar", "sunucu", "yerel")
        self.komsu({})
        self.nmap(host("127.0.0.1", 22))
        self.ss("0.0.0.0:22", "192.168.77.9:6379", "[::1]:5432", "192.168.77.9:5432")
        r = ag.tara(bu_makine=True)
        self.assertEqual(sorted(r["ek"]["acik_port"]["127.0.0.1"]), [22, 5432, 6379])
        self.assertEqual({b["kural"] for b in kosu.bulgular_oku(Path(r["dizin"]))}, {"ssh", "redis", "postgresql"})
        self.assertTrue(any("yalnız ağ adresini" in x for x in r["atlananlar"]))
        self.assertEqual([p["port"] for p in self.zayif.call_args.args[0]["portlar"]], [22])
        self.ss(kod=1)
        y = json.loads(calistir("yeniden", r["ad"], "--json")[1])
        self.assertEqual(y["duzelen"], [])
        self.assertTrue(any(x.startswith("loopback-ayrimi") for x in y["atlananlar"]))
        self.assertIn("(ss)", ag.fark()["karsilastirilamayan"][0])
        self.ss("0.0.0.0:22")
        self.assertEqual(len(json.loads(calistir("yeniden", r["ad"], "--json")[1])["duzelen"]), 2)

    def test_kesif_hatasi_taramayi_durdurmaz(self):
        self.cihaz("Modem", "modem", A)
        self.nmap(host("192.168.77.2", 23))
        for hata in (OSError("disk"), ValueError("x"), araclar.AracHata("y")):
            with self.subTest(hata=hata), mock.patch("guvenlik.ag.kesfet", side_effect=hata):
                kod, cikti = calistir("ag", "denetle")
                self.assertEqual(kod, 1)
                self.assertIn("keşif hata verdi", cikti)
                self.assertIn("yanıt veren cihaz: 1", cikti)

    def test_cidr_kabul_etmez(self):
        self.assertEqual(calistir("ag", "denetle", "--cidr", CIDR)[0], 2)
        with mock.patch("guvenlik.ag.yerel_alt_ag", return_value=None):
            self.assertIn("guvenlik ag kesfet --cidr", calistir("ag", "denetle")[1])

    def test_sinir_reddi_agda_yok_demez(self):
        self.cihaz("Modem", "modem", A)
        with mock.patch("guvenlik.ag.tara", side_effect=sinir.SinirHata("yineleme reddedildi")):
            kod, cikti = calistir("ag", "denetle")
        self.assertEqual(kod, 2)
        self.assertIn("yineleme reddedildi", cikti)
        self.assertNotIn("bakılamadı", cikti)

    def test_butun_alanlar_doluyken_20_satir(self):
        self.kapsa()
        self.cihaz("Modem", "modem", A)
        self.nmap(host("192.168.77.2", 21, 23, 445, 3389, 5900), self.KESIF)
        s = ag.denetle()
        s["tara"]["hatalar"] = ["x"]
        s["bakilamayan_cihaz"] = ["Yazıcı"]
        s["fark"] = {k: ["x"] if isinstance(v, list) else v for k, v in s["fark"].items()}
        s["fark"].update(yeterli=True, onceki_kesif="z", karsilastirilan=[{"ip": "x", "onceki": "a", "son": "b"}])
        with mock.patch("guvenlik.ag.denetle", return_value=s):
            satirlar = calistir("ag", "denetle")[1].splitlines()
        self.assertLessEqual(len(satirlar), 20)
        self.assertTrue(satirlar[-1].startswith("rapor:"))
        self.assertTrue(any(x.startswith("açık bulgular:") for x in satirlar))


class Fark(Taban):
    def setUp(self):
        super().setUp()
        self.kapsa()
        self.kayit = self.cihaz("Modem", "modem", A)

    def tara(self, *portlar, ip="192.168.77.2", **k):
        self.nmap(host(ip, *portlar), host(ip))
        return ag.tara(**k)

    def test_araya_giren_kesif_port_farkini_gizlemez(self):
        self.tara(22, 80)
        ag.kesfet(CIDR)
        self.tara(22, 443)
        ag.kesfet(CIDR)
        f = ag.fark()
        self.assertEqual((f["yeni_port"], f["kapanan_port"]), (["192.168.77.2:443"], ["192.168.77.2:80"]))
        self.assertEqual((f["yeni_cihaz"], f["kaybolan_cihaz"]), ([], []))

    def test_baska_cihazin_taramasi_farki_gizlemez(self):
        self.cihaz("B", "sunucu", B)
        self.komsu({"192.168.77.2": A, "192.168.77.3": B})
        self.tara(22, host="192.168.77.2")
        self.tara(22, 23, host="192.168.77.2")
        self.tara(80, ip="192.168.77.3", host="192.168.77.3")
        f = ag.fark()
        self.assertEqual(f["yeni_port"], ["192.168.77.2:23"])
        self.assertEqual(f["onceki_yok"], ["192.168.77.3"])

    def test_ip_degisen_cihaz_yeni_degildir_ve_bulgusu_eslesir(self):
        self.zayif.side_effect = lambda c, *a: [self.bulgu(f"{c['ip']}:23"), self.bulgu(f"{c['ip']}:80", "eski-panel")]
        self.tara(23, 80)
        ag.kesfet(CIDR)
        self.komsu({"192.168.77.7": A})
        self.zayif.side_effect = lambda c, *a: [self.bulgu(f"{c['ip']}:23"), self.bulgu(f"{c['ip']}:23", "yeni-zayif")]
        self.tara(23, 80, ip="192.168.77.7")
        ag.kesfet(CIDR)
        f = ag.fark()
        self.assertEqual((f["yeni_cihaz"], f["kaybolan_cihaz"], f["yeni_port"], f["kapanan_port"]), ([], [], [], []))
        self.assertEqual(len(f["yeni_bulgu"]), 1)
        self.assertIn("192.168.77.7:23", f["yeni_bulgu"][0])
        self.assertEqual(len(f["gorulmeyen_bulgu"]), 1)
        self.assertIn("192.168.77.2:80", f["gorulmeyen_bulgu"][0])
        self.assertEqual([c["ip"] for c in ag.son_envanter()["cihazlar"]], ["192.168.77.7"])

    def test_bakilamayan_bulgu_duzelmis_gosterilmez(self):
        self.zayif.side_effect = lambda c, *a: [self.bulgu("192.168.77.2:9999")]
        self.tara(9999)
        for hata in (OSError("x"), lambda c, k, h, y: y.append("192.168.77.2:9999") or []):
            self.zayif.side_effect = hata
            self.tara(9999)
            f = ag.fark()
            self.assertEqual((f["gorulmeyen_bulgu"], len(f["bakilamayan_bulgu"])), ([], 1))
            self.zayif.side_effect = lambda c, *a: [self.bulgu("192.168.77.2:9999")]
            self.tara(9999)
        # Bakılamayan koşudan sonra görülen bulgu "yeni çıktı" değildir.
        f = ag.fark()
        self.assertEqual((f["yeni_bulgu"], len(f["ilk_kez_bakilan"])), ([], 1))

    def test_farkli_arac_ve_derinlik_karsilastirilmaz(self):
        self.tara(22, 5555)
        (self.ev / "bin" / "nmap").unlink()
        with mock.patch("guvenlik.bekci.tcp_yokla", side_effect=lambda ip, p, *a, **k: "acik" if p == 22 else "kapali"):
            ag.tara()
        c = ag.son_envanter()["cihazlar"][0]
        self.assertEqual((c["tarama"]["kaynak"], c["tarama"]["derin"]), ("yerlesik", False))
        f = ag.fark()
        self.assertEqual((f["yeterli"], f["yeni_port"], f["kapanan_port"]), (False, [], []))
        self.assertIn("farklı araçla", f["karsilastirilamayan"][0])
        self.assertIn("karşılaştırılamadı", calistir("ag", "fark")[1])
        # Araya giren yerleşik tarama atlanır; son nmap taraması bir önceki nmap taramasıyla karşılaştırılır.
        self.tara(22, 5555, 6666)
        self.assertEqual(ag.fark()["yeni_port"], ["192.168.77.2:6666"])
        self.tara(22, host="192.168.77.2", derin=True)
        f = ag.fark()
        self.assertEqual((f["kapanan_port"], f["yeterli"]), ([], False))
        self.assertIn("derinlikte", f["karsilastirilamayan"][0])

    def test_yanitsiz_cihazin_portlari_kapanmis_sayilmaz(self):
        self.tara(22)
        self.nmap(host("192.168.77.2", kapali=False))
        ag.tara()
        f = ag.fark()
        self.assertEqual(f["kapanan_port"], [])
        self.assertIn("yanıt vermedi", f["karsilastirilamayan"][0])
        self.tara(22, 80)
        self.assertEqual(ag.fark()["yeni_port"], ["192.168.77.2:80"])

    def test_servis_surumu(self):
        self.tara((22, "ssh", "OpenSSH", "9.6"), (80, "http", "nginx", "1.1"))
        self.tara((22, "ssh", "OpenSSH", "9.8"), (80, "http", "", ""))
        self.assertEqual(ag.fark()["servis_degisen"], ["192.168.77.2:22 ssh OpenSSH 9.6 → ssh OpenSSH 9.8"])

    def test_ayni_macteki_iki_ip_korunur(self):
        self.komsu({"192.168.77.2": A, "192.168.77.5": A})
        for portlar in ((22,), (22, 80)):
            self.nmap(host("192.168.77.2", 22) + host("192.168.77.5", *portlar),
                      host("192.168.77.2") + host("192.168.77.5"))
            f = ag.denetle()["fark"]
            self.assertEqual([c["ip"] for c in ag.son_envanter()["cihazlar"]], ["192.168.77.2", "192.168.77.5"])
        self.assertEqual((f["yeni_port"], f["kapanan_port"], f["yeni_cihaz"], f["kaybolan_cihaz"]),
                         (["192.168.77.5:80"], [], [], []))
        self.assertEqual([x["ip"] for x in f["karsilastirilan"]], ["192.168.77.2", "192.168.77.5"])
        # Yalnız biri taranırsa öteki envanterde kalır; IP'lerden biri düşerse söylenir.
        self.tara(22, host="192.168.77.2")
        self.assertEqual(len(ag.son_envanter()["cihazlar"]), 2)
        self.komsu({"192.168.77.2": A})
        self.nmap("", host("192.168.77.2"))
        ag.kesfet(CIDR)
        self.assertEqual(len(ag.fark()["kaybolan_cihaz"]), 1)

    def test_onceki_kesif_ve_tarama_zamani_yazilir(self):
        self.tara(22)
        for _ in range(2):
            ag.kesfet(CIDR)
        self.tara(22, 80)
        f = ag.fark()
        cikti = calistir("ag", "fark")[1]
        self.assertIn(f"önceki keşif {f['onceki_kesif']}", cikti)
        self.assertIn(f"önceki port taraması {f['karsilastirilan'][0]['onceki']}", cikti)

    def test_genel_rapor_ipsi_degisen_cihazin_eski_bulgusunu_yinelemez(self):
        self.tara(23, 21)
        self.komsu({"192.168.77.7": A})
        son = self.tara(23, ip="192.168.77.7")["ad"]
        self.assertEqual(json.loads(calistir("rapor", "--genel", "--json")[1])["kosular"], [son])

    def test_genel_rapor_iki_ipli_cihazda_sessiz_ipyi_tasinmis_saymaz(self):
        self.komsu({"192.168.77.2": A, "192.168.77.5": A})
        self.nmap(host("192.168.77.2") + host("192.168.77.5", 23))
        ilk = ag.tara()["ad"]
        self.nmap(host("192.168.77.2") + host("192.168.77.5", kapali=False))
        ag.tara()
        self.assertIn(ilk, json.loads(calistir("rapor", "--genel", "--json")[1])["kosular"])

    def test_ilk_denetim(self):
        self.nmap(host("192.168.77.2", 22), host("192.168.77.2"))
        self.assertIn("karşılaştıracak önceki yok", calistir("ag", "denetle")[1])
        self.assertIn("değişiklik yok", calistir("ag", "denetle")[1])

    def test_yerel_eski_bicimle_eslesir(self):
        self.komsu({})
        self.cihaz("Bilgisayar", "sunucu", "yerel")
        ayar.json_yaz(ayar.ag_dizini() / "envanter-20260101-000000.json", {
            "zaman": "x", "cidr": "", "kaynak": "nmap",
            "cihazlar": [{"ip": "127.0.0.1", "mac": "", "portlar_tarandi": True, "portlar": [{"port": 22}]}]})
        self.tara(22, 80, ip="127.0.0.1", ad="Bilgisayar")
        f = ag.fark()
        self.assertEqual((f["yeterli"], f["yeni_port"]), (False, []))  # derinliği bilinmeyen taramayla fark üretilmez
        self.assertIn("derinliği bilinmiyor", f["karsilastirilamayan"][0])

    def test_silinen_kosunun_bulgusu_karsilastirilmaz(self):
        import shutil
        ilk = self.tara(23)
        self.tara()
        shutil.rmtree(ilk["dizin"])
        f = ag.fark()
        self.assertEqual((f["kapanan_port"], f["gorulmeyen_bulgu"]), (["192.168.77.2:23"], []))
        self.assertTrue(f["karsilastirilamayan"])

    def test_ayni_saniyedeki_envanter_sirasi(self):
        for ad in ("envanter-20260101-000000-2", "envanter-20260101-000000", "envanter-20260101-000000-10",
                   "envanter-20260101-000001"):
            ayar.json_yaz(ayar.ag_dizini() / f"{ad}.json", {})
        self.assertEqual([p.stem[-4:] for p in ag.envanterler()], ["0000", "00-2", "0-10", "0001"])

    def test_karsilastir_kurali_ip_degisince_yeniden_icin_kapali_kalir(self):
        e = {"ek": {"taranan": {"192.168.77.2": "C-1"}}, "adimlar": [{"ad": "nmap", "durum": "tamam"}]}
        y = {**e, "ek": {"taranan": {"192.168.77.7": "C-1"}}}
        b = self.bulgu("192.168.77.2:23")
        self.assertFalse(karsilastir._ag(e, y, b, {"nmap"}))
        self.assertTrue(karsilastir.cihaza_bakildi(e, y, b, "192.168.77.7"))


class PanelDeseni(unittest.TestCase):
    def panel(self, govde):
        y = {"durum": 200, "govde": govde.encode(), "basliklar": [], "kesik": False}
        with mock.patch("guvenlik.zayif._Denetim.http", return_value=y):
            return ag._panel_denetimi("192.168.77.2", 80, "http", "h", kayit={"id": "C"})

    def test_yalniz_gorunen_metin_ve_baslik(self):
        for govde in ('<title>Notlar</title><script src="/vue-router.js"></script><p>Alışveriş</p>',
                      "<title>Notlar</title><!-- admin --><style>.login{}</style><script>var router=1</script>",
                      "<title>Banasor</title><p>camera</p>"):
            self.assertEqual(self.panel(govde), [], govde)
        for govde in ("<title>NAS</title>", "<p>Router ayarları</p>", "<title>x</title><h1>Yönetim</h1>"):
            self.assertEqual([b["kural"] for b in self.panel(govde)], ["panel"], govde)

    def test_baslik(self):
        b, = self.panel('<TITLE lang="tr">\n Ev Modemi </TITLE><input type=password>')
        self.assertEqual((b["kural"], b["kanit"]), ("panel-http", "HTTP 200"))
        b, = self.panel("<title>TP-Link Archer AX50 AilemizinAgi SN12345</title><input type=password>")
        self.assertEqual(b["kanit"], "HTTP 200; marka: TP-Link")
        self.assertEqual(len(self.panel("<title id=x>IP Camera</title>")), 1)
        self.assertEqual(self.panel("<title>Merhaba</title>"), [])

    def test_dusmanca_sayfa_hizli(self):
        for parca in ("<title>", "<title ", "<title>" + "a" * 290, "type=\"", "<title" + " " * 99):
            govde = (parca * 200_000)[:200_000]
            for ek in ("", "login"):
                with self.subTest(parca=parca[:12], ek=ek):
                    bas = time.monotonic()
                    self.panel(govde + ek)
                    self.assertLess(time.monotonic() - bas, 1)


class PanelOkuma(TemelZayif):
    """Yalnız testin 127.0.0.1'de açtığı sunucular."""
    GIRIS = '<title>Kutu</title><form><input type="password"></form>'

    def setUp(self):
        super().setUp()
        self.kayit = {"id": "C-1"}

    def panel(self, govde, sema="http"):
        port, y = self.http(govde), []
        return [b["kural"] for b in ag._panel_denetimi(IP, port, sema, "h", y, 5.0, self.kayit)], y == [f"{IP}:{port}"]

    def yollu(self, ilk):
        return lambda istek: ilk if istek.startswith(b"GET / ") else yanit(self.GIRIS)

    def test_yonlendirme_sikistirma_ve_cerceve(self):
        for ad, govde in (("yonlendirme", self.yollu(yanit("", "302 Found", "Location: /login.htm"))),
                          ("cerceve", self.yollu(yanit('<frameset><frame src="/login.htm"></frameset>'))),
                          ("gzip", yanit(gzip.compress(self.GIRIS.encode()), "200 OK", "Content-Encoding: gzip"))):
            with self.subTest(ad):
                self.assertEqual(self.panel(govde), (["panel-http"], False))

    def test_baska_yere_yonlendirme_izlenmez(self):
        oteki = self.http(yanit(self.GIRIS))
        for konum in ("http://192.168.77.3/", f"http://{IP}:{oteki}/", "http://example.com/login"):
            with self.subTest(konum):
                self.istekler.clear()
                self.assertEqual(self.panel(yanit("", "302 Found", f"Location: {konum}")), ([], True))
                self.assertEqual(len(self.istekler), 1)

    def test_yarim_yanit_bakilamadi_sayilir(self):
        g = self.GIRIS.encode()
        self.assertEqual(self.panel(b"HTTP/1.1 200 OK\r\nContent-Length: %d\r\n\r\n" % (len(g) + 50) + g), ([], True))

    def test_ayni_panele_tek_bulgu(self):
        port, y = self.http(yanit(self.GIRIS)), []
        a = ag._panel_denetimi(IP, port, "http", "h", y, 5.0, self.kayit)
        z = zayif.denetle({"ip": IP, "portlar": [{"port": port, "proto": "tcp", "servis": "http"}]}, self.kayit, "h", y)
        self.assertEqual([b["kural"] for b in a + z if b["kural"].startswith("panel")], ["panel-http"])


class IpDevri(Taban):
    """192.168.77.2 önce modemindir, sonra kameraya geçer; ikisinde de 23 açıktır."""
    def setUp(self):
        super().setUp()
        self.modem = self.cihaz("Modem", "modem", A)
        self.nmap(host("192.168.77.2", 23))

    def tara(self):
        return kosu.bulgular_oku(Path(ag.tara()["dizin"]))

    def devret(self):
        self.kamera = self.cihaz("Kamera", "iot", B)
        self.komsu({"192.168.77.2": B})

    def genel(self):
        return [b["cihaz"] for _, l in karsilastir.guncel(
            [(kosu.kosu_oku(p), kosu.bulgular_oku(p)) for p in kosu.kosular()]) for b in l]

    def isaret(self, durum):
        b, = self.tara()
        kosu.isaretle(b, durum, "modem notu")
        kosu.bellege_isaretle(b, "görev")
        self.assertEqual(self.tara()[0]["durum"], durum)
        self.devret()
        b, = self.tara()
        self.assertEqual((b["durum"], b["cihaz"]), ("acik", self.kamera["id"]))
        self.assertNotIn("durum_notu", b)
        kosu.isaretle(b, "kabul")
        b, = self.tara()
        self.assertEqual((b["durum"], b.get("durum_notu"), b.get("bellege")), ("kabul", None, None))

    def test_kabul_yeni_cihaza_gecmez(self):
        self.isaret("kabul")

    def test_yanlis_pozitif_yeni_cihaza_gecmez(self):
        self.isaret("yanlis-pozitif")

    def test_numarasiz_eski_isaret(self):
        b, = self.tara()
        kosu.isaretle(b, "kabul")
        veri = kosu.durum_oku()  # önceki sürüm numara yazmıyordu
        del veri["bulgular"][b["parmak_izi"]]["cihaz"]
        veri["bulgular"][b["parmak_izi"]]["zaman"] = "2020-01-02T00:00:00"
        kosu.durum_yaz(veri)
        for p in kosu.kosular():
            liste = ayar.json_oku(p / "bulgular.json", [])
            for x in liste:
                x.pop("cihaz")
            ayar.json_yaz(p / "bulgular.json", liste)
            ayar.json_yaz(p / "kosu.json", {**kosu.kosu_oku(p), "baslangic": "2020-01-01T00:00:00"})
        self.assertEqual(self.tara()[0]["durum"], "kabul")
        self.devret()
        self.assertEqual(self.tara()[0]["durum"], "acik")

    def test_eski_cihazin_acik_bulgusu_genelde_kalir(self):
        self.tara()
        self.devret()
        self.tara()
        self.assertEqual(sorted(self.genel()), sorted([self.modem["id"], self.kamera["id"]]))
        self.assertEqual(len(self.genel()), 2)


class YanitsizPort(Taban):
    """Önceden açık port nmap'te bu kez filtered: kapanmış ya da düzelmiş sayılmaz."""
    def setUp(self):
        super().setUp()
        self.cihaz("Modem", "modem", A)

    def durum(self, simdi):
        self.nmap(host("192.168.77.2", 23, 80))
        ilk = ag.tara()["ad"]
        self.nmap(simdi)
        r = json.loads(calistir("yeniden", ilk, "--json")[1])
        f = ag.fark(kesif=False)
        return (len(r["duzelen"]), r["ek"].get("yanitsiz_panel"), f["kapanan_port"],
                any("23" in x for x in f["karsilastirilamayan"]))

    def test_filtered(self):
        ek = '<port protocol="tcp" portid="23"><state state="{}"/></port></ports>'
        acik = host("192.168.77.2", 80)
        neden = ('<extraports state="{}" count="9"><extrareasons reason="x" count="9" proto="tcp" '
                 'ports="{}"/></extraports>')
        bakilamadi = (0, ["192.168.77.2:23"], [], True)
        kapali = (1, None, ["192.168.77.2:23"], False)
        for ad, xml, beklenen in (
                ("tek satir", acik.replace("</ports>", ek.format("filtered")), bakilamadi),
                ("toplu, numarasiz", host("192.168.77.2", 80, kapali=False).replace(
                    "</ports>", '<port protocol="tcp" portid="22"><state state="closed"/></port></ports>'), bakilamadi),
                ("toplu, numarali", acik.replace("</ports>", neden.format("filtered", "1,20-25") + "</ports>"),
                 bakilamadi),
                ("baska port filtered", acik.replace("</ports>", neden.format("filtered", "1,24-25") + "</ports>"),
                 kapali),
                ("kapali", acik.replace("</ports>", ek.format("closed")), kapali)):
            with self.subTest(ad):
                sinir._dosya().unlink(missing_ok=True)
                ayar.durum_dosyasi().unlink(missing_ok=True)
                self.assertEqual(self.durum(xml), beklenen)


class Tunel(Taban):
    def tunelli(self, port, ad):
        return host("192.168.77.2", (port, ad, "", "")).replace(f'name="{ad}"', f'name="{ad}" tunnel="ssl"')

    def test_https_panele_https_ile_gidilir(self):
        self.cihaz("Modem", "modem", A)
        for port in (4443, 8080):
            self.nmap(self.tunelli(port, "http"))
            ag.tara()
            self.assertEqual(self.panel.call_args.args[1:3], (port, "https"))
            self.assertEqual(self.zayif.call_args.args[0]["portlar"][0]["servis"], "https")

    def test_tls_icindeki_servis_sifresiz_sayilmaz(self):
        c, = nmap.envanter("<nmaprun>" + self.tunelli(8883, "mqtt") + "</nmaprun>")
        self.assertEqual(ag.port_bulgulari(c, "h"), [])
        c["portlar"][0].pop("tunel")
        self.assertEqual([b["kural"] for b in ag.port_bulgulari(c, "h")], ["mqtt"])


class FarkKimlik(Taban):
    def test_konumu_degisen_ayni_bulgu_yeni_sayilmaz(self):
        self.cihaz("Modem", "modem", A)

        def denetle(c, k, h, y):  # kimliği porttan bağımsız, konumu en küçük web portu
            b = self.bulgu(f"{c['ip']}:{min(p['port'] for p in c['portlar'])}", "varsayilan-parola-riski", h)
            b["parmak_izi"] = bulgu.parmak_izi("yerlesik", b["kural"], c["ip"], "")
            return [b]
        self.zayif.side_effect = denetle
        for portlar in ((8080,), (80, 8080), (8080,)):
            self.nmap(host("192.168.77.2", *portlar))
            ag.tara()
            f = ag.fark(kesif=False)
            self.assertEqual([f[a] for a in ("yeni_bulgu", "ilk_kez_bakilan", "gorulmeyen_bulgu", "bakilamayan_bulgu")],
                             [[], [], [], []])


class Hostscript(unittest.TestCase):
    XML = ('<nmaprun><host><address addr="192.168.77.2" addrtype="ipv4"/><ports>{}</ports><hostscript>'
           '<script id="smb-protocols" output="NT LM 0.12 (SMBv1)"/><script id="smb2-security-mode" output="x"/>'
           '<script id="nbstat" output="n"/></hostscript></host></nmaprun>')
    PORT = '<port protocol="tcp" portid="{}"><state state="open"/></port>'

    def test_smb_betikleri_porta_baglanir(self):
        for acik, beklenen in (((139, 445), 445), ((139, 80), 139), ((80,), None)):
            with self.subTest(acik=acik):
                c, = nmap.envanter(self.XML.format("".join(self.PORT.format(p) for p in acik)))
                bagli = {p["port"]: sorted(p["betikler"]) for p in c["portlar"] if p["betikler"]}
                self.assertEqual(bagli, {beklenen: ["smb-protocols", "smb2-security-mode"]} if beklenen else {})
                self.assertIn("nbstat", c["betikler"])


if __name__ == "__main__":
    unittest.main()
