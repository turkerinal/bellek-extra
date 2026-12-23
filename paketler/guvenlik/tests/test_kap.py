"""Kapsayıcı katmanı: motor seçimi, bayraklar, bağlama ve ağ kuralları, durdurma, hazırlama. Gerçek motor çalışmaz."""

import contextlib
import io
import ipaddress
import json
import os
import socket
import tempfile
import time
import unittest
from unittest import mock

from yardim import Temel

from guvenlik import adim, araclar, ayar, cli, kap, web
from guvenlik.kosu import Kosu

# Sahte motor: her çağrıyı günlüğe yazar; davranışı ayar.json'dan okur.
MOTOR = r"""
import csv, json, os, sys, time
KOK = {kok!r}
TUR = {tur!r}
A = json.load(open(os.path.join(KOK, "motor.json")))
argv = sys.argv[1:]
with open(os.path.join(KOK, "gunluk.jsonl"), "a") as f:
    f.write(json.dumps({{"tur": TUR, "argv": argv, "ortam": dict(os.environ)}}) + "\n")
while argv and argv[0] in ("--config", "-H"):
    argv = argv[2:]
def bitir(ad, vars="", kod=0):
    d = A.get(ad, [vars, "", kod])
    print(d[0]); sys.stderr.write(d[1]); sys.exit(d[2])
imajlar = os.path.join(KOK, "imajlar")
var = open(imajlar).read().split() if os.path.exists(imajlar) else []
if argv[0] == "--version":
    bitir("surum", "podman version 5.1" if TUR == "podman" or A.get("takma") else "Docker version 29.1")
if argv[0] == "context":
    bitir("baglam", json.dumps([{{"Endpoints": {{"docker": {{"Host": "unix:///var/run/docker.sock"}}}}}}]))
if argv[0] == "info":
    bitir("info", json.dumps(A["bilgi"]))
if argv[:2] == ["image", "inspect"]:
    sys.exit(0 if argv[2] in var else 1)
if argv[:2] == ["image", "rm"] or argv[0] == "pull":
    if argv[-1] in A.get("bozuk", []):
        sys.stderr.write("manifest unknown"); sys.exit(1)
    var = [v for v in var if v != argv[-1]] + ([argv[-1]] if argv[0] == "pull" else [])
    open(imajlar, "w").write("\n".join(var)); sys.exit(0)
if argv[0] == "run":
    if "-update-templates" in argv and not A.get("sablonsuz"):
        m = [next(csv.reader([argv[i + 1]])) for i, x in enumerate(argv) if x == "--mount"]
        d = os.path.join(next(x[1] for x in m if x[2] == "target=/onbellek")[7:], "nuclei-templates")
        os.makedirs(d, exist_ok=True); open(os.path.join(d, ".checksum"), "w").close()
    ham = next((next(csv.reader([argv[i + 1]]))[1][7:] for i, x in enumerate(argv) if x == "--mount"
                and "readonly" not in argv[i + 1] and "/onbellek" not in argv[i + 1]), None)
    exec(A.get("kod", ""))
    time.sleep(A.get("uyku", 0))
    bitir("run", "çıktı")
if argv[0] == "ps":
    bitir("artik" if any(x.startswith("label=") for x in argv) else "ps")
if argv[0] == "inspect":
    bitir("inspect")
bitir("rm")
"""


class KapTemel(Temel):
    ORTAM = (*Temel.ORTAM, "DOCKER_HOST", "DOCKER_CONTEXT", "XDG_RUNTIME_DIR", "GIZLI_ANAHTAR")

    def setUp(self):
        super().setUp()
        for ad in ("DOCKER_HOST", "DOCKER_CONTEXT", "XDG_RUNTIME_DIR"):
            os.environ.pop(ad, None)
        os.environ["GIZLI_ANAHTAR"] = "deger"
        kap.sifirla()
        self.addCleanup(kap.sifirla)
        self.proje = self.ev / "proje"
        self.proje.mkdir()

    def kur(self, tur="docker", koksuz=False, imajli=True, bilgi=None, **ayarlar):
        if tur == "docker":
            b = {"ServerVersion": "29.1", "Name": os.uname().nodename, "OperatingSystem": "Arch Linux",
                 "SecurityOptions": ["name=seccomp,profile=builtin"] + (["name=rootless"] if koksuz else [])}
        else:
            b = {"host": {"security": {"rootless": koksuz}, "cgroupControllers": ["memory", "pids"]}}
        (self.ev / "motor.json").write_text(json.dumps({"bilgi": {**b, **(bilgi or {})}, **ayarlar}), encoding="utf-8")
        self.betik(tur, MOTOR.format(kok=str(self.ev), tur=tur))
        self.path_ekle(self.ev / "bin")
        if imajli:
            (self.ev / "imajlar").write_text("\n".join(filter(None, map(kap._basvuru, kap.IMAJLAR))), encoding="utf-8")

    def cagrilar(self, komut=None):
        yol = self.ev / "gunluk.jsonl"
        hepsi = [json.loads(x) for x in yol.read_text(encoding="utf-8").splitlines()] if yol.exists() else []
        for c in hepsi:
            while c["argv"][0] in ("--config", "-H"):
                c["argv"] = c["argv"][2:]
        return [c for c in hepsi if komut is None or c["argv"][0] == komut]

    def run_argv(self, ad="trivy", **k):
        kap.calistir(ad, [ad, "fs", "--x"], **k)
        return self.cagrilar("run")[-1]["argv"]

    def deger(self, argv, bayrak):
        return [argv[i + 1] for i, x in enumerate(argv) if x == bayrak]


class Tablo(unittest.TestCase):
    def test_butun_imajlar_sabit_ozetli(self):
        for ad, k in kap.IMAJLAR.items():
            with self.subTest(ad):
                self.assertIn(ad, araclar.ARACLAR)
                if k["imaj"]:
                    self.assertRegex(kap._basvuru(ad), r"^[^:@]+@sha256:[0-9a-f]{64}$")
                    self.assertGreater(k["mb"], 0)

    def test_ozetsiz_imaj_reddedilir(self):
        for imaj in ("docker.io/a/b:1", "docker.io/a/b:latest", "docker.io/a/b@sha256:" + "a" * 64,
                     "a/b:1@sha256:" + "a" * 64, "docker.io/a/b:1@sha256:abc"):
            with self.subTest(imaj), mock.patch.dict(kap.IMAJLAR, {"nmap": kap._i(imaj, "/nmap")}):
                self.assertFalse(kap.hazir_mi("nmap"))
                self.assertIn("sabit özetli değil", kap.neden("nmap"))
                with self.assertRaises(araclar.AracHata):
                    kap.calistir("nmap", ["nmap"])


class Motor(KapTemel):
    def neden(self):
        m = kap.motor()
        self.assertIsNone(m["ad"])
        return m["neden"]

    def test_motor_yok(self):
        self.assertIn("sudo pacman -S --needed podman", self.neden())
        self.assertFalse(kap.motor()["kurulu"])
        with self.assertRaises(araclar.AracHata):
            kap.calistir("trivy", ["trivy"])

    def test_docker_ve_onbellek(self):
        self.kur()
        self.assertEqual((kap.motor()["ad"], kap.motor()["koksuz"]), ("docker", False))
        kap.motor()
        self.assertEqual(len(self.cagrilar("info")), 1)
        self.assertNotIn("GIZLI_ANAHTAR", self.cagrilar()[0]["ortam"])

    def test_soket_izni_yok(self):
        self.kur(info=['{"ServerErrors": ["permission denied while trying to connect"]}', "", 1])
        n = self.neden()
        self.assertIn("root yetkisi", n)
        self.assertIn("podman", n)
        self.assertNotIn("usermod", n)

    def test_docker_kapaliysa_podmana_gecer(self):
        self.kur()
        self.kur("podman", koksuz=True)
        with mock.patch.dict(os.environ, {"DOCKER_HOST": "tcp://192.168.1.9:2375"}):
            self.assertEqual(kap.motor()["ad"], "podman")

    def test_uzak_docker_reddedilir(self):
        self.kur()
        for adres in ("tcp://192.168.1.9:2375", "ssh://a@example.com", "unix://goreli"):
            with self.subTest(adres), mock.patch.dict(os.environ, {"DOCKER_HOST": adres}):
                kap.sifirla()
                self.assertIn("uzak docker", self.neden())
        self.assertEqual(self.cagrilar("info"), [])

    def test_uzak_baglam_ve_sanal_makine_reddedilir(self):
        self.kur(baglam=['[{"Endpoints": {"docker": {"Host": "tcp://192.168.1.9:2376"}}}]', "", 0])
        self.assertIn("uzak docker", self.neden())
        for bilgi in ({"Name": "baska-makine"}, {"OperatingSystem": "Docker Desktop"}):
            kap.sifirla()
            self.kur(bilgi=bilgi)
            self.assertIn("bu makinede değil", self.neden())

    def test_baglam_okunamazsa_reddedilir(self):
        self.kur(baglam=["", "hata", 1])
        self.assertIn("bağlamı okunamadı", self.neden())

    def test_yerel_docker_host_sabitlenir(self):
        self.kur()
        os.environ["DOCKER_HOST"] = "unix:///run/user/1000/docker.sock"
        self.run_argv()
        ham = [json.loads(x)["argv"] for x in (self.ev / "gunluk.jsonl").read_text(encoding="utf-8").splitlines()]
        self.assertTrue(all(a[2:4] == ["-H", os.environ["DOCKER_HOST"]] for a in ham if a[0] == "--config"))
        self.assertTrue(any("run" in a[:5] for a in ham))

    def test_docker_adi_podman_cikarsa(self):
        self.kur()
        (self.ev / "motor.json").write_text(json.dumps({"takma": True, "bilgi": {"host": {"security": {
            "rootless": True}}}}), encoding="utf-8")
        self.assertEqual((kap.motor()["ad"], kap.motor()["koksuz"]), ("podman", True))

    def test_uzak_podman(self):
        self.kur("podman", bilgi={"host": {"serviceIsRemote": True}})
        self.assertIn("uzak podman", self.neden())


class Neden(KapTemel):
    def test_nedenler(self):
        self.kur(imajli=False)
        self.assertIn("--hazirla trivy", kap.neden("trivy"))
        self.assertIn("doğrudan görmesi", kap.neden("lynis"))
        self.assertIn("bubblewrap", kap.neden("bwrap"))
        self.assertIn("tanımlı değil", kap.neden("sqlmap"))

    def test_nuclei_sablonsuz_hazir_degil(self):
        self.kur()
        self.assertTrue(kap.hazir_mi("trivy"))
        self.assertIn("şablon", kap.neden("nuclei"))
        self.assertEqual(adim.yer("trivy"), "kap")


class Bayraklar(KapTemel):
    def test_koklu_docker(self):
        self.kur()
        a = self.run_argv(yaz=[self.proje])
        for b in ("--rm", "--pull=never", "--cap-drop=ALL", "--read-only", "--no-healthcheck", "--memory", "--cpus",
                  "--pids-limit"):
            self.assertIn(b, a)
        self.assertEqual(self.deger(a, "--security-opt"), ["no-new-privileges"])
        self.assertEqual(self.deger(a, "--user"), [f"{os.getuid()}:{os.getgid()}"])
        self.assertEqual(self.deger(a, "--log-driver"), ["none"])
        self.assertRegex(self.deger(a, "--name")[0], r"^guvenlik-[0-9a-f]{16}$")
        self.assertEqual(self.deger(a, "--network"), ["none"])
        self.assertEqual(self.deger(a, "--entrypoint"), ["/usr/local/bin/trivy"])
        self.assertEqual(a[-3:], [kap._basvuru("trivy"), "fs", "--x"])
        self.assertAlmostEqual(int(self.deger(a, "--label")[0].removeprefix("guvenlik.bitis=")), time.time() + 960,
                               delta=30)
        self.assertNotIn("--privileged", a)

    def test_koksuz_docker(self):
        self.kur(koksuz=True)
        self.assertEqual(self.deger(self.run_argv(), "--user"), ["0:0"])

    def test_kullanici_eslemeli_docker(self):
        self.kur(bilgi={"SecurityOptions": ["name=userns", "name=selinux"]})
        a = self.run_argv()
        self.assertIn("--userns=host", a)
        self.assertIn("label=disable", a)

    def test_podman(self):
        self.kur("podman", koksuz=True)
        os.environ["XDG_RUNTIME_DIR"] = "/run/user/yok"
        a = self.run_argv(zaman_asimi=60, ag="internet")
        self.assertIn("--userns=keep-id", a)
        self.assertIn("--timeout=90", a)
        self.assertIn("--http-proxy=false", a)
        self.assertEqual(self.deger(a, "--user"), [f"{os.getuid()}:{os.getgid()}"])
        self.assertNotIn("--cpus", a)  # denetleyici devredilmemiş
        self.assertNotIn("--network", a)
        self.assertEqual(self.cagrilar("run")[0]["ortam"]["XDG_RUNTIME_DIR"], "/run/user/yok")
        self.assertNotIn("XDG_RUNTIME_DIR=/run/user/yok", a)

    def test_ortam_yalniz_acikca_gecer(self):
        self.kur()
        e = self.deger(self.run_argv(ek_ortam={"A": "b=c", "HOME": "/tmp/x"}), "-e")
        self.assertIn("A=b=c", e)
        self.assertEqual([x for x in e if x.startswith("HOME=")], ["HOME=/tmp/x"])
        self.assertIn("XDG_CACHE_HOME=/onbellek/.cache", e)
        self.assertIn("GIT_CONFIG_COUNT=3", e)
        self.assertIn("GIT_CONFIG_VALUE_0=*", e)
        self.assertIn("GIT_CONFIG_KEY_1=core.fsmonitor", e)
        self.assertIn("GIT_CONFIG_VALUE_2=/dev/null", e)
        self.assertFalse(any("GIZLI" in x for x in e))
        self.assertNotIn("GIZLI_ANAHTAR", self.cagrilar("run")[0]["ortam"])

    def test_onbellek_yalniz_isteyene_ve_kendisininki(self):
        self.kur()
        m = self.deger(self.run_argv(), "--mount")
        self.assertEqual(m, [f"type=bind,source={ayar.veri_dizini() / 'kap-onbellek' / 'trivy'},target=/onbellek"])
        a = self.run_argv("gitleaks")
        self.assertEqual(self.deger(a, "--mount"), [])
        self.assertIn("HOME=/tmp", self.deger(a, "-e"))

    def test_trivy_gecici_dizini(self):
        self.kur()
        tmp = ayar.dizin_hazirla(ayar.veri_dizini() / "kap-onbellek" / "trivy") / "tmp"
        tmp.symlink_to(self.proje)  # önceki kap koymuş olabilir
        self.assertIn("TMPDIR=/onbellek/tmp", self.deger(self.run_argv(), "-e"))
        self.assertTrue(tmp.is_dir() and not tmp.is_symlink())
        tmp.rmdir()
        tmp.write_text("x", encoding="utf-8")
        self.run_argv()
        self.assertTrue(tmp.is_dir())

    def test_zap_yigin_siniri(self):
        self.kur()
        a = self.run_argv("zaproxy")
        self.assertEqual(a[a.index(kap._basvuru("zaproxy")) + 1:], ["-Xmx4g", "fs", "--x"])

    def test_onbellek_sembolik_bag_olamaz(self):
        self.kur()
        kok = ayar.veri_dizini() / "kap-onbellek"
        kok.mkdir(parents=True)
        (kok / "trivy").symlink_to(self.proje)
        with self.assertRaises(araclar.AracHata):
            self.run_argv()


class Baglama(KapTemel):
    def setUp(self):
        super().setUp()
        self.kur()

    def ret(self, metin, ad="gitleaks", **k):
        with self.assertRaises(araclar.AracHata) as e:
            self.run_argv(ad, **k)
        self.assertIn(metin, str(e.exception))
        self.assertEqual(self.cagrilar("run"), [])

    def test_ayni_yol_ve_kacis(self):
        garip = self.ev / 'a,readonly=0 "b"'
        garip.mkdir()
        dosya = self.proje / "x.txt"
        dosya.write_text("", encoding="utf-8")
        m = self.deger(self.run_argv("gitleaks", oku=[garip, dosya, self.proje], yaz=[self.proje]), "--mount")
        kacis = str(garip).replace('"', '""')
        self.assertEqual(m, [f'type=bind,"source={kacis}","target={kacis}",readonly',
                             f"type=bind,source={self.proje},target={self.proje}",
                             f"type=bind,source={dosya},target={dosya},readonly"])

    def test_alt_baglamalar_ayrica_salt_okunur(self):
        alt = self.proje / "a b"
        alt.mkdir()
        tablo = self.ev / "mountinfo"
        satir = "42 1 0:35 / {} rw - ext4 /dev/x rw\n"
        tablo.write_text(satir.format("/") + satir.format(str(alt).replace(" ", "\\040")) + satir.format("/baska"),
                         encoding="utf-8")
        with mock.patch.object(kap, "BAGLAMA_TABLOSU", str(tablo)):
            (self.ev / "bag").symlink_to(self.proje)
            for kok in (self.proje, self.ev / "bag"):
                m = self.deger(self.run_argv("gitleaks", oku=[kok]), "--mount")
                self.assertEqual(m, [f"type=bind,source={y},target={y},readonly" for y in (kok, kok / "a b")])
        (self.ev / "gunluk.jsonl").unlink()
        with mock.patch.object(kap, "BAGLAMA_TABLOSU", str(self.ev / "yok")):
            self.ret("salt okunur", oku=[self.proje])
        alt.rmdir()  # bakılamayan alt bağlama sessizce geçilmez
        with mock.patch.object(kap, "BAGLAMA_TABLOSU", str(tablo)):
            self.ret("okunamadı", oku=[self.proje])

    def test_yasak_yollar(self):
        for yol in ("/", "/usr", "/usr/bin", "/etc", "/proc", "/sys", "/dev", "/tmp", "/run", "/bin"):
            for tur in ("yaz", "oku"):
                with self.subTest(yol=yol, tur=tur):
                    self.ret("bağlanamaz", **{tur: [yol]})

    def test_giris_dosyasinin_dizini(self):
        with mock.patch.dict(kap.IMAJLAR["gitleaks"], {"giris": f"{self.proje}/bin/arac"}):
            (self.proje / "bin").mkdir()
            self.ret("örter", oku=[self.proje])
            self.ret("örter", oku=[self.proje / "bin"])

    def test_sembolik_bagla_sistem_dizini(self):
        (self.ev / "bag").symlink_to("/etc")
        self.ret("bağlanamaz", oku=[self.ev / "bag"])

    def test_gecersiz_yollar(self):
        self.ret("mutlak", oku=["goreli"])
        self.ret("mutlak", oku=[f"{self.proje}/../proje"])
        self.ret("okunamadı", oku=[self.ev / "yok"])
        dosya = self.ev / "d"
        dosya.write_text("", encoding="utf-8")
        self.ret("yalnız dizin", yaz=[dosya])

    def test_motor_soketi(self):
        # Soket yolu 108 baytı geçemez; TMPDIR uzun olabilir.
        with socket.socket(socket.AF_UNIX) as s, tempfile.TemporaryDirectory(dir="/tmp", prefix="gk-") as d:
            s.bind(f"{d}/docker.sock")
            os.environ["DOCKER_HOST"] = f"unix://{d}/docker.sock"
            kap.sifirla()
            self.ret("soketi", oku=[d])
            self.ret("yalnız dizin", oku=[f"{d}/docker.sock"])

    def test_kendi_kayitlari(self):
        ayar.dizin_hazirla(ayar.ayar_dizini())
        kosu = ayar.dizin_hazirla(ayar.kosular_dizini() / "k1")
        onbellek = ayar.dizin_hazirla(ayar.veri_dizini() / "kap-onbellek" / "trivy")
        self.ret("kendi ayar", yaz=[ayar.ayar_dizini()])
        self.ret("kendi ayar", yaz=[self.ev])
        self.ret("kendi ayar", oku=[onbellek])
        self.run_argv("gitleaks", yaz=[kosu])


class Ag(KapTemel):
    def bayraklar(self, *hedefler, cozum=None, yerel=()):
        def coz(ad, *a, **k):
            return [(0, 0, 0, "", (ip, 0)) for ip in (cozum or {}).get(ad, [])]
        with mock.patch.object(kap.socket, "getaddrinfo", coz), \
                mock.patch.object(kap, "_bu_makine_mi", lambda ip: ip.is_loopback or str(ip) in yerel):
            a = kap._ag_bayraklari(kap.motor(), "hedef", hedefler)
        return self.deger(a, "--network"), self.deger(a, "--add-host")

    def test_loopback_ve_kendi_adresi_ana_makine_aginda(self):
        self.kur()
        for h in ("http://127.0.0.1:8080/", "127.0.0.5", "http://[::1]/", "127.0.0.0/8", "192.168.1.20"):
            with self.subTest(h):
                self.assertEqual(self.bayraklar(h, yerel=("192.168.1.20",)), (["host"], []))
        self.assertEqual(self.bayraklar("http://localhost/", cozum={"localhost": ["::1", "127.0.0.1"]}), (["host"], []))

    def test_baska_cihaz_koprude(self):
        self.kur()
        self.assertEqual(self.bayraklar("http://192.168.1.5/"), (["bridge"], []))
        self.assertEqual(self.bayraklar("192.168.1.5", "127.0.0.1"), (["host"], []))

    def test_ad_sabitlenir(self):
        self.kur()
        c = {"ev.lan": ["192.168.1.5"], "a.example.com": ["2606:4700::1", "8.8.8.8", "8.8.4.4"],
             "alti.example.com": ["2606:4700::2"]}
        self.assertEqual(self.bayraklar("http://ev.lan/x", cozum=c), (["bridge"], ["ev.lan:192.168.1.5"]))
        self.assertEqual(self.bayraklar("https://A.example.com./", cozum=c), (["bridge"], ["a.example.com:8.8.8.8"]))
        self.assertEqual(self.bayraklar("https://alti.example.com/", cozum=c),
                         (["host"], ["alti.example.com:2606:4700::2"]))
        self.assertEqual(self.bayraklar("http://[2001:db8::3]/"), (["host"], []))
        with self.assertRaises(araclar.AracHata):
            self.bayraklar("http://yok.lan/")

    def test_genel_ad_ozel_adrese_donerse_reddedilir(self):
        self.kur()
        for ip in ("127.0.0.1", "192.168.1.5", "::1", "::ffff:192.168.1.5", "169.254.1.1"):
            with self.subTest(ip), self.assertRaises(araclar.AracHata) as e:
                self.bayraklar("https://a.example.com/", cozum={"a.example.com": [ip]})
            self.assertIn("özel ağ", str(e.exception))

    def test_testssl_sabit_adresi_bayrakla_alir(self):
        self.kur()
        with mock.patch.object(kap, "_coz", return_value=ipaddress.ip_address("192.168.1.5")):
            a = self.run_argv("testssl", ag="hedef", hedefler=["ev.local"])
        self.assertEqual(a[a.index(kap._basvuru("testssl")) + 1:], ["--ip=192.168.1.5", "fs", "--x"])
        a = self.run_argv("testssl", ag="hedef", hedefler=["192.168.1.5"])
        self.assertFalse([x for x in a if x.startswith("--ip")])

    def test_koksuz_docker_bu_makineye_bakamaz(self):
        self.kur(koksuz=True)
        for h in ("127.0.0.1", "192.168.1.20", "http://[2001:db8::3]/"):
            with self.subTest(h), self.assertRaises(araclar.AracHata) as e:
                self.bayraklar(h, yerel=("192.168.1.20",))
            self.assertIn("köksüz docker", str(e.exception))
        self.assertEqual(self.bayraklar("192.168.1.5"), (["bridge"], []))

    def test_podman(self):
        self.kur("podman", koksuz=True)
        self.assertEqual(self.bayraklar("127.0.0.1"), (["host"], []))
        self.assertEqual(self.bayraklar("192.168.1.5"), ([], []))

    def test_bagli_alt_ag(self):
        self.kur()
        with mock.patch.object(kap, "_bagli_ag_mi", return_value=True):
            self.assertEqual(self.bayraklar("192.168.1.0/24"), (["host"], []))
        with mock.patch.object(kap, "_bagli_ag_mi", return_value=False):
            self.assertEqual(self.bayraklar("192.168.1.0/24"), (["bridge"], []))

    def test_gecersiz(self):
        self.kur()
        for ag, h in (("hedef", []), ("host", ["127.0.0.1"]), ("hedef", ["/tmp"]), ("hedef", ["a b"])):
            with self.subTest(ag=ag, h=h), self.assertRaises(araclar.AracHata):
                kap._ag_bayraklari(kap.motor(), ag, h)

    def test_bu_makine_mi(self):
        self.assertTrue(kap._bu_makine_mi(ipaddress.ip_address("127.0.0.1")))
        self.assertFalse(kap._bu_makine_mi(ipaddress.ip_address("192.0.2.1")))


class Calistirma(KapTemel):
    def test_sonuc_ve_dosya(self):
        self.kur(run=["bulgu", "uyarı", 1])
        yol = self.ev / "c.txt"
        r = kap.calistir("trivy", ["trivy"], cikti=yol)
        self.assertEqual((r["kod"], r["stdout"].strip(), r["stderr"], r["zaman_asimi"]), (1, "bulgu", "uyarı", False))
        self.assertEqual(yol.read_text(encoding="utf-8").strip(), "bulgu")
        self.assertEqual(yol.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.cagrilar("rm"), [])

    def test_motor_hatasi_bulgu_kodu_sayilmaz(self):
        for kod in (125, 126, 127):
            with self.subTest(kod):
                self.kur(run=["", "daemon: patladı", kod])
                with self.assertRaises(araclar.AracHata) as e:
                    kap.calistir("testssl", ["testssl"], cikti=self.ev / "c.txt")
                self.assertIn("patladı", str(e.exception))
                self.assertFalse((self.ev / "c.txt").exists())

    def test_zaman_asiminda_kap_durdurulur(self):
        self.kur(uyku=20)
        r = kap.calistir("trivy", ["trivy"], zaman_asimi=1)
        self.assertTrue(r["zaman_asimi"])
        isim = self.deger(self.cagrilar("run")[0]["argv"], "--name")[0]
        self.assertEqual(self.cagrilar("rm")[0]["argv"], ["rm", "-f", isim])
        self.assertEqual(self.cagrilar("ps")[-1]["argv"][-1], f"name=^{isim}$")

    def test_durdurulamazsa_bildirilir(self):
        self.kur(uyku=20, ps=["abc123", "", 0])
        with self.assertRaises(araclar.AracHata) as e:
            kap.calistir("trivy", ["trivy"], zaman_asimi=1)
        self.assertIn("DURDURULAMADI", str(e.exception))
        self.assertIn("docker rm -f guvenlik-", str(e.exception))

    def test_kesilince_durdurulur(self):
        self.kur(ps=["", "erişilemiyor", 1])
        asil = araclar.calistir

        def kes(argv, **k):
            if "run" in argv:
                raise KeyboardInterrupt
            return asil(argv, **k)
        kap.hazir_mi("trivy")
        err = io.StringIO()
        with mock.patch.object(araclar, "calistir", kes), contextlib.redirect_stderr(err), \
                self.assertRaises(KeyboardInterrupt):
            kap.calistir("trivy", ["trivy"])
        self.assertTrue(self.cagrilar("rm"))
        self.assertIn("DURDURULAMADI", err.getvalue())

    def test_istemci_oldurulurse(self):
        self.kur()
        kap.hazir_mi("trivy")
        asil = araclar.calistir

        def oldur(argv, **k):
            if "run" in argv:
                return {"kod": -9, "stdout": "", "stderr": "", "sure": 0, "zaman_asimi": False}
            return asil(argv, **k)
        with mock.patch.object(araclar, "calistir", oldur), self.assertRaises(araclar.AracHata):
            kap.calistir("trivy", ["trivy"])
        self.assertTrue(self.cagrilar("rm"))


class Artik(KapTemel):
    def test_yalniz_suresi_gecen_silinir(self):
        for bitis, silinir in ((int(time.time()) - 5, True), (int(time.time()) + 500, False), ("", False)):
            with self.subTest(bitis):
                (self.ev / "gunluk.jsonl").unlink(missing_ok=True)
                kap.sifirla()
                self.kur(artik=["abc123", "", 0], inspect=[str(bitis), "", 0])
                with contextlib.redirect_stderr(io.StringIO()) as err:
                    kap.motor()
                silinen = {tuple(c["argv"]) for c in self.cagrilar("rm")}
                self.assertEqual(silinen, {("rm", "-f", "abc123")} if silinir else set())
                self.assertEqual("durduruldu" in err.getvalue(), silinir)
        self.assertEqual(self.cagrilar("ps")[0]["argv"], ["ps", "-aq", "--filter", "label=guvenlik.bitis"])

    def test_sahibi_yasayan_kaba_dokunulmaz(self):
        gecmis = int(time.time()) - 5
        ben = kap._surec_kimligi(os.getpid())
        self.assertRegex(ben, r"^\d+:\d+$")
        for surec, silinir in ((ben, False), (f"{os.getpid()}:1", True), ("", True), ("bozuk", True)):
            with self.subTest(surec):
                (self.ev / "gunluk.jsonl").unlink(missing_ok=True)
                kap.sifirla()
                self.kur(artik=["abc123", "", 0], inspect=[f"{gecmis} {surec}", "", 0])
                with contextlib.redirect_stderr(io.StringIO()):
                    kap.motor()
                self.assertEqual(bool(self.cagrilar("rm")), silinir)

    def test_bakilamazsa_soylenir(self):
        self.kur(artik=["", "daemon yanıt vermiyor", 1])
        with contextlib.redirect_stderr(io.StringIO()) as err:
            kap.motor()
        self.assertIn("bakılamadı: daemon yanıt vermiyor", err.getvalue())


class Kacis(KapTemel):
    """Kabın yazılabilir dizine koyduğu bağ ana makinedeki yazma, okuma ve chmod'u dışarı taşıyamaz."""

    def setUp(self):
        super().setUp()
        self.kosu = Kosu("kod", str(self.proje), ["kod"])
        self.ham = self.kosu.ham
        self.dis = self.ev / "bashrc"
        self.dis.write_text("asıl", encoding="utf-8")
        self.dis.chmod(0o644)

    def calistir(self, kod, **ayarlar):
        self.kur(kod=kod, run=["çıktı", "zararlı", 0], **ayarlar)
        return adim.arac(self.kosu, "trivy", lambda y: [y], self.ham / "trivy.json", "x", stdout_dosyaya=True)

    def dokunulmadi(self):
        self.assertEqual(self.dis.read_text(encoding="utf-8"), "asıl")
        self.assertEqual(self.dis.stat().st_mode & 0o777, 0o644)

    def test_baglar_ve_fifo_silinir(self):
        self.calistir(f"""
for ad in ("trivy.stderr.txt", "trivy.json"): os.symlink({str(self.dis)!r}, ham + "/" + ad)
os.makedirs(ham + "/alt/ic"); os.mkfifo(ham + "/alt/ic/boru"); os.symlink("/etc", ham + "/alt/etc")
open(ham + "/alt/duz", "w").close(); os.chmod(ham + "/alt/duz", 0)
os.chmod(ham + "/alt/ic", 0); os.chmod(ham + "/alt", 0); os.chmod(ham, 0)
""")
        self.dokunulmadi()
        self.assertEqual(self.kosu.adimlar[-1]["durum"], "hata")
        self.assertIn("bağ ya da özel dosya", self.kosu.adimlar[-1]["neden"])
        self.assertEqual(sorted(str(p.relative_to(self.ham)) for p in self.ham.rglob("*")),
                         ["alt", "alt/duz", "alt/ic"])

    def test_zaman_asiminda_da_ayiklanir(self):
        self.kur(kod=f"os.symlink({str(self.dis)!r}, ham + '/x')", uyku=20)
        with self.assertRaises(araclar.AracHata):
            kap.calistir("trivy", ["trivy"], yaz=[self.ham], zaman_asimi=1)
        self.assertFalse((self.ham / "x").is_symlink())

    def test_durdugu_dogrulanamazsa_klasore_dokunulmaz(self):
        self.calistir(f"os.symlink({str(self.dis)!r}, ham + '/trivy.stderr.txt')", ps=["abc", "", 0])
        self.assertIn("DURDURULAMADI", self.kosu.adimlar[-1]["neden"])
        self.assertTrue((self.ham / "trivy.stderr.txt").is_symlink())
        self.dokunulmadi()
        self.betik("bandit", f"open({str(self.ev / 'calisti')!r}, 'w').close()\n")
        adim.arac(self.kosu, "bandit", lambda y: [y], self.ham / "b.json", "x")  # yerel araç da çalışmaz
        self.assertIn("klasör kullanılmaz", self.kosu.adimlar[-1]["neden"])
        self.assertFalse((self.ev / "calisti").exists())
        self.assertIsNone(web._izin(self.kosu, "nikto", "http://192.168.1.5/", [], ""))
        with self.assertRaises(araclar.AracHata):
            kap.calistir("trivy", ["trivy"], yaz=[self.ham])

    def test_denetlenemeyen_dizin_supheli(self):
        self.kur()
        with mock.patch.object(kap, "_ayikla", side_effect=RecursionError), self.assertRaises(araclar.AracHata):
            kap.calistir("trivy", ["trivy"], yaz=[self.ham])
        self.assertTrue(kap.supheli_mi(self.ham))

    def test_normal_bitiste_de_durdugu_dogrulanir(self):
        self.kur()
        kap.calistir("trivy", ["trivy"], yaz=[self.ham])
        self.assertTrue(self.cagrilar("ps")[-1]["argv"][-1].startswith("name=^guvenlik-"))

    def test_podman_beklemeden_oldurur(self):
        self.kur("podman", koksuz=True, uyku=20)
        kap.calistir("trivy", ["trivy"], zaman_asimi=1)
        self.assertEqual(self.cagrilar("rm")[0]["argv"][:4], ["rm", "-f", "--time", "0"])

    def test_yazma_bagi_izlemez(self):
        for i, yaz in enumerate((ayar.metin_yaz, ayar.json_yaz)):
            with self.subTest(yaz.__name__):
                yol = self.ham / f"y{i}"
                yol.symlink_to(self.dis)
                yaz(yol, "yeni")
                self.dokunulmadi()
                self.assertFalse(yol.is_symlink())
                self.assertEqual(yol.stat().st_mode & 0o777, 0o600)
        self.assertEqual(len(list(self.ham.iterdir())), 2)  # geçici dosya kalmaz


class Hazirlama(KapTemel):
    def cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            kod = cli.ana(["araclar", *argv])
        return kod, out.getvalue(), err.getvalue()

    def test_yalniz_yerelde_olmayanlar_iner(self):
        self.kur(imajli=False)
        self.betik("nmap", "pass\n")
        kod, out, err = self.cli("--hazirla")
        self.assertEqual(kod, 0, out)
        self.assertIn("nmap: yerel", out)
        self.assertIn("sqlmap: atlandi", out)
        self.assertRegex(err, r"^11 imaj, yaklaşık \d+ MB")
        inen = [c["argv"][-1] for c in self.cagrilar("pull")]
        self.assertEqual(len(inen), 11)
        self.assertNotIn(kap._basvuru("nmap"), inen)
        self.assertTrue(kap.hazir_mi("nuclei"))
        r = self.cagrilar("run")[0]["argv"]
        self.assertEqual(self.deger(r, "--network"), ["bridge"])
        self.cli("--hazirla")
        self.assertEqual(len(self.cagrilar("pull")), 11)

    def test_bir_hata_otekileri_durdurmaz(self):
        self.kur(imajli=False, bozuk=[kap._basvuru("gitleaks")])
        kod, out, _ = self.cli("--hazirla", "gitleaks", "trivy")
        self.assertEqual(kod, 1)
        self.assertIn("gitleaks: hata", out)
        self.assertIn("manifest unknown", out)
        self.assertIn("trivy: indirildi", out)

    def test_sablon_inmezse_hata(self):
        self.kur(imajli=False, sablonsuz=True, run=["", "[WRN] failed to install nuclei templates: ağ yok\n", 0])
        kod, out, _ = self.cli("--hazirla", "nuclei")
        self.assertEqual(kod, 1)
        self.assertIn("ağ yok", out)
        self.assertFalse(kap.hazir_mi("nuclei"))

    def test_kuru_sablon_indirmesini_soyler(self):
        self.assertIn("şablonları da indirilecek", self.cli("--hazirla", "nuclei", "--kuru")[1])
        with mock.patch.object(kap, "_sablon_var", return_value=True):
            self.assertIn("şablonları güncellenecek", self.cli("--hazirla", "nuclei", "--kuru")[1])

    def test_kuru(self):
        kod, out, err = self.cli("--hazirla", "--kuru")  # motor olmadan da listeler
        self.assertEqual(kod, 0)
        self.assertIn("trivy: indirilecek", out)
        self.assertIn("engel: docker ya da podman kurulu değil", err)
        self.assertIn("MB", err)
        self.kur(imajli=False)
        kap.sifirla()
        self.cli("--hazirla", "--kuru")
        self.assertEqual(self.cagrilar("pull") + self.cagrilar("run"), [])

    def test_motor_yoksa_ve_tanimsiz(self):
        kod, _, err = self.cli("--hazirla")
        self.assertEqual(kod, 1)
        self.assertIn("podman", err)
        self.assertEqual(self.cli("--hazirla", "lynis")[0], 1)
        self.assertIn("sudo pacman -S --needed gobuster", self.cli("--hazirla", "gobuster")[1])
        self.assertEqual(self.cli("--hazirla", "yok-boyle")[0], 2)
        self.assertEqual(self.cli("--kuru")[0], 2)

    def test_kaldir(self):
        self.kur()
        (self.ev / "imajlar").write_text(f"{kap._basvuru('trivy')}\nkullanici/imaji", encoding="utf-8")
        dis = self.ev / "dis"
        dis.mkdir()
        (dis / "a").write_text("", encoding="utf-8")
        kok = ayar.dizin_hazirla(ayar.veri_dizini() / "kap-onbellek")
        (kok / "bag").symlink_to(dis)
        self.assertEqual(self.cli("--kaldir", "--kuru")[0], 0)
        self.assertTrue(kok.exists())
        kod, out, _ = self.cli("--kaldir")
        self.assertEqual(kod, 0)
        self.assertIn("trivy: silindi", out)
        self.assertEqual((self.ev / "imajlar").read_text(encoding="utf-8"), "kullanici/imaji")
        self.assertFalse(kok.exists())
        self.assertTrue((dis / "a").exists())
        self.assertIn("iş yok", self.cli("--kaldir")[1])

    def test_kaldir_baglantiyi_izlemez(self):
        dis = self.ev / "dis"
        dis.mkdir()
        ayar.dizin_hazirla(ayar.veri_dizini())
        (ayar.veri_dizini() / "kap-onbellek").symlink_to(dis)
        self.assertEqual(self.cli("--kaldir")[0], 1)
        self.assertTrue(dis.exists())


if __name__ == "__main__":
    unittest.main()
