"""Tek komutta ağ denetimi: keşif + kayıtlı cihaz taraması + zayıf ayar + bir öncekine göre fark. Gerçek nmap yok."""

import contextlib
import io
import json
import time
import unittest
from pathlib import Path
from unittest import mock

from yardim import Temel

from guvenlik import adim, ag, araclar, ayar, bulgu, cli, izin, kapsam, karsilastir, kosu, sinir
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
                     mock.patch("guvenlik.ag._panel_denetimi", return_value=[])):
            yama.start()
            self.addCleanup(yama.stop)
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
        self.assertTrue(betikler.startswith("(default and safe and not external) or "))
        for yasak in ("brute", "intrusive", "exploit", "vuln", "dos", "auth", "--script-args"):
            self.assertNotIn(yasak, " ".join(a))

    def test_yeniden_basarisiz_zayif_denetim_bulguyu_kapatmaz(self):
        self.nmap(host("192.168.77.2", 9999))
        self.zayif.side_effect = lambda *a: [self.bulgu("192.168.77.2:9999")]
        ilk = ag.tara()["ad"]
        self.zayif.side_effect = OSError("x")
        self.assertEqual(json.loads(calistir("yeniden", ilk, "--json")[1])["duzelen"], [])
        self.zayif.side_effect = None
        self.assertEqual(len(json.loads(calistir("yeniden", ilk, "--json")[1])["duzelen"]), 1)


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
        self.assertEqual(f["yeni_port"], ["127.0.0.1:80"])
        self.assertIn("bulgu kaydı yok", f["karsilastirilamayan"][0])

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
        with mock.patch("guvenlik.bekci.http_istek", return_value={"durum": 200, "govde": govde.encode()}):
            return ag._panel_denetimi("192.168.77.2", 80, "http", "h")

    def test_baslik(self):
        b, = self.panel('<TITLE lang="tr">\n Ev Modemi </TITLE><input type=password>')
        self.assertEqual((b["kural"], b["kanit"]), ("panel-http", "HTTP 200; başlık: Ev Modemi"))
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
