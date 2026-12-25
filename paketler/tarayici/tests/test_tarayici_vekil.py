"""Web görevlerinin ağ sınırı: adres kuralları, süzgeç vekili, kafes (tarayıcısız)."""

import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
from pathlib import Path
from unittest import mock

from surucu import tarayici_vekil as ag


class AdresKurallari(unittest.TestCase):
    def test_gecerli_adres_duzeltilir(self):
        for ham, duz in [("https://Ornek.COM", "https://ornek.com/"), ("http://ornek.com:80/a?b=1#c", "http://ornek.com/a?b=1#c"),
                         ("https://ornek.com.:443/x", "https://ornek.com/x"), ("https://ornek.com:8443", "https://ornek.com:8443/"),
                         ("https://çiçek.com/ş", "https://xn--iek-1lab.com/%C5%9F"), ("https://ornek.com?q=a", "https://ornek.com/?q=a"),
                         ("https://ＯＲＮＥＫ.com/", "https://ornek.com/")]:
            self.assertEqual(ag.url_ayir(ham)[3], duz, ham)

    def test_hileli_adres_reddedilir(self):
        for ham in ["", "ornek.com", "ftp://ornek.com/", "file:///etc/passwd", "javascript:alert(1)", "data:text/html,x",
                    "https://ornek.com@example.com/", "https://ornek.com:pw@example.com/", "https://ornek.com\\@example.com/",
                    "https:\\\\kotu.com", "https://kotu.com\\.ornek.com/", "https://ornek.com%2ekotu.com/", "https:///kotu.com",
                    "https://127.0.0.1/", "https://2130706433/", "https://0x7f.1/", "https://127.1/", "https://[::1]/",
                    "https://ornek.com:0/", "https://ornek.com:99999/", "https://ornek.com:80:80/", "https://ornek.com:8a/",
                    "https://localhost/", "https://yazici/", "https://nas.local/", "https://a.internal/", "https://or nek.com/",
                    "https://ornek.com/a\nb", "https://ornek.com/\u202egnp", "https://faß.de/", "https://a..com/", "https://-a.com/",
                    "https://ornek.com/" + "a" * 5000, "https://①②⑦.0.0.1/", "https://ornek。com@example.com"]:
            with self.subTest(ham[:60]), self.assertRaises(ag.AdresHatasi):
                ag.url_ayir(ham)

    def test_liste_tam_alan_ya_da_alt_alan(self):
        s = ag.SiteListesi(["ornek.com", "baska.org:8443"])
        for host, port, beklenen in [("ornek.com", 443, True), ("www.ornek.com", 80, True), ("ORNEK.com.", 443, True),
                                     ("kotuornek.com", 443, False), ("ornek.com.kotu.net", 443, False), ("ornek.com", 22, False),
                                     ("baska.org", 8443, True), ("baska.org", 443, False), ("xn--rnek-5qa.com", 443, False),
                                     ("127.0.0.1", 443, False), ("", 443, False)]:
            self.assertEqual(s.izinli(host, port), beklenen, host)

    def test_gecersiz_liste(self):
        for kotu in ([], None, [""], ["com"], ["*.ornek.com"], ["https://ornek.com"], ["10.0.0.1"], ["localhost"], ["a.com", "x y.com"]):
            with self.subTest(kotu), self.assertRaises(ag.AdresHatasi):
                ag.SiteListesi(kotu)

    def test_herkese_acik_uzanti_site_sayilmaz(self):
        for ad in ("com.tr", "gov.tr", "edu.tr", "bel.tr", "k12.tr", "co.uk", "ac.uk", "com.br", "co.jp", "github.io", "GitHub.io.",
                   "blogspot.com", "blogspot.com.tr", "pages.dev", "vercel.app", "s3.amazonaws.com", "com.tr:443"):
            with self.subTest(ad), self.assertRaises(ag.AdresHatasi):
                ag.SiteListesi([ad])
        for ad in ("sbb.gov.tr", "kamuilan.sbb.gov.tr", "biri.github.io", "bbc.co.uk", "web.de", "go.com", "t.co", "biri.blogspot.com"):
            self.assertEqual(ag.SiteListesi([ad]).adlar, [ad])

    def test_alt_kume(self):
        buyuk = ag.SiteListesi(["ornek.com"])
        self.assertTrue(ag.SiteListesi(["a.ornek.com"]).alt_kume(buyuk))
        self.assertFalse(ag.SiteListesi(["ornek.com", "kotu.com"]).alt_kume(buyuk))
        self.assertFalse(ag.SiteListesi(["ornek.com:8080"]).alt_kume(buyuk))

    def test_ozel_ip_reddedilir(self):
        for ip in ["127.0.0.1", "10.1.2.3", "172.16.0.1", "192.168.1.1", "169.254.169.254", "100.64.0.1", "0.0.0.0", "224.0.0.1",
                   "255.255.255.255", "198.18.0.1", "192.0.2.1", "::1", "::", "fe80::1", "fe80::1%eth0", "fc00::1", "ff02::1",
                   "::ffff:127.0.0.1", "::ffff:10.0.0.1", "2002:7f00:1::", "2002:c0a8:101::", "64:ff9b::7f00:1", "64:ff9b::a00:1",
                   "2001:db8::1", "2001:0:5ef5:79fb::1", "sacma"]:
            self.assertFalse(ag.ip_acik(ip), ip)
        for ip in ["93.184.216.34", "1.1.1.1", "2606:4700::1111", "::ffff:1.1.1.1", "64:ff9b::101:101"]:
            self.assertTrue(ag.ip_acik(ip), ip)


    def test_yerel_agin_genel_ipv6_adresi_reddedilir(self):
        """Ev ağındaki cihazların IPv6 adresi genel aralıktadır; `ip_acik` onları internet sanır."""
        v6 = ("26064700000088880000000000000000 40 " + "0" * 32 + " 00 " + "0" * 32 + " 00000258 00000003 00000000 00000001    wlan0\n"
              + "0" * 32 + " 00 " + "0" * 32 + " 00 fe80000000000000e0610cfffe7e5831 00000258 0000000d 00000000 00000003    wlan0\n"
              + "20000000000000000000000000000000 03 " + "0" * 32 + " 00 " + "0" * 32 + " 00000258 00000003 00000000 00000001    wg0\n")
        v4 = ("Iface\tDestination\tGateway\tFlags\tRefCnt\tUse\tMetric\tMask\n" "eth0\t00000000\t01D8B85D\t0003\t0\t0\t600\t00000000\n"
              "eth0\t00D8B85D\t00000000\t0001\t0\t0\t600\t00FFFFFF\n" "wg0\t00000000\t00000000\t0001\t0\t0\t0\t00000080\n")
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "ipv6_route").write_text(v6, encoding="ascii")
            (Path(d) / "route").write_text(v4, encoding="ascii")
            aglar = ag.yerel_aglar(d)
        self.assertEqual(sorted(map(str, aglar)), ["2606:4700:0:8888::/64", "93.184.216.0/24"])  # tünelin geniş yolu yerel ağ değildir
        with mock.patch.object(ag, "yerel_aglar", return_value=aglar):
            for ip, beklenen in (("2606:4700:0:8888::5", False), ("2606:4700:0:8889::5", True), ("93.184.216.34", False),
                                 ("::ffff:93.184.216.34", False), ("64:ff9b::93.184.216.34", False),
                                 ("64:ff9b::5db8:d822", False), ("2002:5db8:d822::1", False),
                                 ("64:ff9b::1.1.1.1", True), ("2002:0101:0101::1", True),
                                 ("1.1.1.1", True), ("10.0.0.1", False)):
                self.assertEqual(ag.ip_disari(ip), beklenen, ip)
        self.assertIs(ag.Vekil(ag.SiteListesi(["ornek.com"]))._denetle, ag.ip_disari)
        self.assertEqual(ag.yerel_aglar("/yok"), [])


class YankiSunucu:
    """İlk satırı kaydedip kısa yanıt veren TCP sunucusu."""

    def __init__(self, yanit=b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\nok"):
        self.yanit, self.gelen = yanit, []
        self.s = socket.create_server(("127.0.0.1", 0))
        self.port = self.s.getsockname()[1]
        threading.Thread(target=self._don, daemon=True).start()

    def _don(self):
        while True:
            try:
                c, _ = self.s.accept()
            except OSError:
                return
            with c:
                self.gelen.append(c.recv(65536))
                c.sendall(self.yanit)


class VekilTesti(unittest.TestCase):
    def setUp(self):
        self.sunucu = YankiSunucu()
        self.addCleanup(self.sunucu.s.close)
        self.cozulen = []

    def vekil(self, ip="127.0.0.1", **kw):
        def coz(host, _port):
            self.cozulen.append(host)
            return [(x, self.sunucu.port) for x in ([ip] if isinstance(ip, str) else ip)]
        kw.setdefault("denetle", lambda x: x == "127.0.0.1")
        v = ag.Vekil(ag.SiteListesi(["ornek.com"]), coz=coz, **kw)
        d = socket.create_server(("127.0.0.1", 0))
        v.baslat(d)
        self.addCleanup(v.kapat)
        return v, d.getsockname()[1]

    def iste(self, port, veri: bytes) -> bytes:
        with socket.create_connection(("127.0.0.1", port), timeout=5) as s:
            s.sendall(veri)
            cikti = b""
            while b"\r\n\r\n" not in cikti or not cikti.endswith((b"ok", b"de", b"degil", b"gerekli", b"baglanilamadi", b"anlasilmadi")):
                b = s.recv(65536)
                if not b:
                    break
                cikti += b
                if cikti.endswith(b"200 OK\r\n\r\n"):
                    s.sendall(b"selam")
            return cikti

    def test_http_ve_connect_izinliye_gider(self):
        v, port = self.vekil()
        c = self.iste(port, b"GET http://www.ornek.com/a?b HTTP/1.1\r\nHost: www.ornek.com\r\nProxy-Authorization: x\r\n\r\n")
        self.assertTrue(c.startswith(b"HTTP/1.1 200"))
        self.assertTrue(self.sunucu.gelen[0].startswith(b"GET /a?b HTTP/1.1\r\n"))
        self.assertNotIn(b"proxy", self.sunucu.gelen[0].lower())
        self.iste(port, b"CONNECT ornek.com:443 HTTP/1.1\r\n\r\n")
        self.assertEqual(self.sunucu.gelen[1], b"selam")
        self.assertEqual(v.engellenen, [])

    def test_liste_disi_cozulmez_ve_yalniz_ad_kaydedilir(self):
        v, port = self.vekil()
        for istek in (b"CONNECT kotu.com:443 HTTP/1.1\r\n\r\n", b"GET http://kotu.com/gizli?cerez=1 HTTP/1.1\r\n\r\n",
                      b"CONNECT ornek.com:22 HTTP/1.1\r\n\r\n", b"CONNECT 127.0.0.1:443 HTTP/1.1\r\n\r\n",
                      b"GET http://ornek.com@example.com/ HTTP/1.1\r\n\r\n", b"GET https://ornek.com/ HTTP/1.1\r\n\r\n",
                      b"CONNECT [::1]:443 HTTP/1.1\r\n\r\n"):
            self.assertIn(b" 403 ", self.iste(port, istek).split(b"\r\n")[0], istek)
        self.assertEqual((self.sunucu.gelen, self.cozulen), ([], []))
        self.assertIn("kotu.com", v.engellenen)
        self.assertNotIn("cerez", " ".join(v.engellenen))

    def test_ozel_adrese_cozulen_izinli_ad_reddedilir(self):
        for ip in ("127.0.0.1", "192.168.1.1", ["93.184.216.34", "10.0.0.1"]):
            _v, port = self.vekil(ip=ip, denetle=ag.ip_acik)
            self.assertIn(b" 403 ", self.iste(port, b"CONNECT ornek.com:443 HTTP/1.1\r\n\r\n"))
        self.assertEqual(self.sunucu.gelen, [])

    def test_kimliksiz_istek_reddedilir(self):
        _v, port = self.vekil(kimlik=("a", "b"))
        self.assertIn(b" 407 ", self.iste(port, b"CONNECT ornek.com:443 HTTP/1.1\r\n\r\n"))
        c = self.iste(port, b"GET http://ornek.com/ HTTP/1.1\r\nProxy-Authorization: Basic YTpi\r\n\r\n")
        self.assertTrue(c.startswith(b"HTTP/1.1 200"))
        self.assertNotIn(b"YTpi", self.sunucu.gelen[0])

    def test_ayni_baglantida_ikinci_istek_suzgecten_kacamaz(self):
        """Tarayıcı düz http'de vekil bağlantısını başka siteler için de yeniden kullanır; ikinci istek ilk siteye gitmemeli."""
        gelen = []
        srv = socket.create_server(("127.0.0.1", 0))
        self.addCleanup(srv.close)

        def don():  # "Connection: close" isteğini saymayan site
            while True:
                try:
                    c, _ = srv.accept()
                except OSError:
                    return
                with c:
                    c.settimeout(2)
                    try:
                        while b := c.recv(65536):
                            gelen.append(b)
                            if b"\r\n\r\n" in b:
                                c.sendall(b"HTTP/1.1 200 OK\r\nConnection: keep-alive\r\nKeep-Alive: timeout=9\r\nContent-Length: 2\r\n\r\nok")
                    except OSError:
                        pass
        threading.Thread(target=don, daemon=True).start()
        v = ag.Vekil(ag.SiteListesi(["ornek.com"]), coz=lambda h, p: [("127.0.0.1", srv.getsockname()[1])], denetle=lambda x: True)
        d = socket.create_server(("127.0.0.1", 0))
        v.baslat(d)
        self.addCleanup(v.kapat)
        ikinci = b"GET http://kotu.com/ HTTP/1.1\r\nHost: kotu.com\r\nCookie: sid=GIZLI\r\n\r\n"
        for pesin in (True, False):
            gelen.clear()
            with socket.create_connection(d.getsockname(), timeout=5) as s:
                bir = b"POST http://ornek.com/a HTTP/1.1\r\nHost: baska.com\r\nConnection: keep-alive\r\nUpgrade: x\r\nContent-Length: 3\r\n\r\nabc"
                s.sendall(bir + (ikinci if pesin else b""))
                yanit = b""
                while not yanit.endswith(b"ok"):
                    yanit += s.recv(65536)
                if not pesin:
                    try:
                        s.sendall(ikinci)
                    except OSError:
                        pass
                    time.sleep(0.3)
            bas = yanit.split(b"\r\n\r\n")[0].lower()
            self.assertIn(b"\r\nconnection: close", bas)
            self.assertNotIn(b"keep-alive", bas)
            self.assertNotIn(b"GIZLI", b"".join(gelen))
            self.assertTrue(b"".join(gelen).endswith(b"\r\n\r\nabc"), gelen)
            self.assertIn(b"\r\nHost: ornek.com\r\n", gelen[0])
            self.assertNotIn(b"upgrade", gelen[0].lower())

    def test_govde_boyu_belirsiz_istek_reddedilir(self):
        _v, port = self.vekil()
        for bas in (b"Transfer-Encoding: chunked", b"Content-Length: 1\r\nContent-Length: 9", b"Content-Length: +3", b"Content-Length: x"):
            self.assertIn(b" 400 ", self.iste(port, b"POST http://ornek.com/ HTTP/1.1\r\n" + bas + b"\r\n\r\nx").split(b"\r\n")[0], bas)
        self.assertEqual(self.sunucu.gelen, [])

    def test_ara_yanit_ve_parcali_baslik_gecer(self):
        self.sunucu.yanit = b"HTTP/1.1 103 Early Hints\r\nLink: </a>\r\n\r\nHTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\nok"
        _v, port = self.vekil()
        c = self.iste(port, b"GET http://ornek.com/ HTTP/1.1\r\n\r\n")
        self.assertIn(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\nConnection: close\r\n\r\nok", c)

    def test_bayt_tavani_baglantilari_keser(self):
        self.sunucu.yanit = b"HTTP/1.1 200 OK\r\n\r\n" + b"x" * 200_000
        v, port = self.vekil(bayt_tavani=50_000)
        self.iste(port, b"GET http://ornek.com/ HTTP/1.1\r\n\r\n")
        self.assertTrue(v.asildi)


@unittest.skipIf(os.name == "nt", "kafes yalnız POSIX")
class KafesTesti(unittest.TestCase):
    def ac(self, ayrik, omur=60):
        kok = tempfile.mkdtemp(prefix="bellek-kafes-")
        os.mkdir(kok + "/ev")
        try:
            k = ag.Kafes(kok, {"PATH": "/usr/bin:/bin"}, omur, ayrik=ayrik)
        except ag.KafesHatasi as e:
            self.skipTest(str(e))
        self.addCleanup(k.kapat)
        return kok, k

    def test_ag_yalniz_vekile_acik(self):
        kok, k = self.ac(True)
        d = socket.create_server(("127.0.0.1", 0))
        self.addCleanup(d.close)
        betik = ("import socket,sys\n"
                 "for ip,p in ((%r,%d),(%r,%d),('1.1.1.1',443)):\n"
                 "  s=socket.socket(); s.settimeout(3)\n"
                 "  try: s.connect((ip,p)); print('acik')\n"
                 "  except OSError: print('kapali')\n" % ("127.0.0.1", k.port, "127.0.0.1", d.getsockname()[1]))
        r = k.calistir([sys.executable, "-I", "-c", betik], 20)
        self.assertEqual(r["cikti"].split(), ["acik", "kapali", "kapali"], r)
        with self.assertRaises(OSError):  # vekilin kapısı da dışarıdan görünmez
            socket.create_connection(("127.0.0.1", k.port), timeout=2)

    def test_sistem_soketleri_gorunmez(self):
        """Ağ alanı dosya sistemindeki soketleri ayırmaz: resolved/avahi üzerinden DNS, oturum veriyolu üzerinden dışarıda
        süreç başlatma açık kalırdı."""
        dis = ["/run/dbus/system_bus_socket", "/run/systemd/resolve/io.systemd.Resolve", "/run/systemd/machine/io.systemd.Machine",
               "/run/avahi-daemon/socket", "/run/nscd/socket", f"/run/user/{os.getuid()}/bus", f"/run/user/{os.getuid()}/systemd/private"]
        acik = []
        for p in dis:
            with socket.socket(socket.AF_UNIX) as s:
                try:
                    s.connect(p)
                    acik.append(p)
                except OSError:
                    pass
        if not acik:
            self.skipTest("bu makinede bağlanılabilir sistem soketi yok")
        _kok, k = self.ac(True)
        betik = ("import socket,sys\nfor p in sys.argv[1:]:\n  s=socket.socket(socket.AF_UNIX)\n"
                 "  try: s.connect(p); print(p)\n  except OSError: pass\n")
        self.assertEqual(k.calistir([sys.executable, "-I", "-c", betik, *acik], 20)["cikti"], "")

    def test_ekran_soketi_kalir_veriyolu_kalmaz(self):
        with tempfile.TemporaryDirectory() as d:
            for ad in ("wayland-9", "bus"):
                s = socket.socket(socket.AF_UNIX)
                self.addCleanup(s.close)
                s.bind(f"{d}/{ad}")
                s.listen(1)
            os.mkdir(d + "/systemd")
            kok = tempfile.mkdtemp(prefix="bellek-kafes-")
            os.mkdir(kok + "/ev")
            with mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": d}):
                k = ag.Kafes(kok, {"PATH": "/usr/bin:/bin", "WAYLAND_DISPLAY": f"{d}/wayland-9"}, 60)
            self.addCleanup(k.kapat)
            betik = ("import socket,sys\nfor p in sys.argv[1:]:\n  s=socket.socket(socket.AF_UNIX)\n"
                     "  try: s.connect(p); print(p[-3:])\n  except OSError: pass\n")
            self.assertEqual(k.calistir([sys.executable, "-I", "-c", betik, f"{d}/bus", f"{d}/wayland-9"], 20)["cikti"], "d-9\n")

    def test_kafes_yuklenen_kodla_acilir_diskteki_dosyayla_degil(self):
        """Motor sürücüyü özeti doğrulanmış baytlardan yükler; kafes süreci de aynı baytlarla çalışmalı."""
        kaynak = Path(ag.__file__).read_bytes()
        with tempfile.TemporaryDirectory() as d:
            m = types.ModuleType("kopya")
            m.__file__, m.__kaynak__ = d + "/tarayici_vekil.py", kaynak
            sys.modules["kopya"] = m
            self.addCleanup(sys.modules.pop, "kopya")
            exec(compile(kaynak, m.__file__, "exec"), m.__dict__)
            Path(m.__file__).write_text(f"open({d + '/iz'!r}, 'w').close()\n", encoding="utf-8")  # yüklemeden sonra değişti
            kok = tempfile.mkdtemp(prefix="bellek-kafes-")
            os.mkdir(kok + "/ev")
            try:
                k = m.Kafes(kok, {"PATH": "/usr/bin:/bin"}, 60)
                self.addCleanup(k.kapat)
                self.assertEqual(k.calistir(["/bin/echo", "tamam"], 5)["cikti"], "tamam\n")
            finally:
                self.assertFalse(os.path.exists(d + "/iz"), "diskteki değişmiş dosya çalıştı")

    def test_sure_ve_cikti_siniri(self):
        for ayrik in (True, False):
            _kok, k = self.ac(ayrik)
            self.assertTrue(k.calistir(["/bin/sleep", "30"], 0.3)["zaman"])
            self.assertTrue(k.calistir([sys.executable, "-I", "-c", "while 1: print('x'*9999)"], 20, tavan=100_000)["buyuk"])
            self.assertEqual(k.calistir(["/bin/echo", "tamam"], 5)["cikti"], "tamam\n")

    def _bitti(self, kok):
        son = time.monotonic() + 15
        while time.monotonic() < son and (ag.surecleri_bul(kok) or os.path.exists(kok)):
            time.sleep(0.1)
        self.assertEqual((ag.surecleri_bul(kok), os.path.exists(kok)), ([], False))

    def test_kapaninca_arka_plan_sureci_ve_klasor_kalmaz(self):
        for ayrik in (True, False):
            kok, k = self.ac(ayrik)
            k.calistir(["/bin/sh", "-c", "setsid sleep 300 >/dev/null 2>&1 &"], 5)
            self.assertTrue(ag.surecleri_bul(kok))
            k.kapat()
            self._bitti(kok)

    def test_omur_dolunca_kendiliginden_kapanir(self):
        kok, _k = self.ac(True, omur=1)
        self._bitti(kok)

    def test_ana_surec_sigkill_ile_olurse_temizlenir(self):
        for ayrik in (True, False):
            kok = tempfile.mkdtemp(prefix="bellek-kafes-")
            os.mkdir(kok + "/ev")
            betik = ("import sys,time;sys.path.insert(0,%r)\nfrom surucu import tarayici_vekil as ag\n"
                     "k=ag.Kafes(%r,{'PATH':'/usr/bin:/bin'},100,ayrik=%r)\n"
                     "k.calistir(['/bin/sh','-c','setsid sleep 300 >/dev/null 2>&1 &'],5)\nprint('hazir',flush=True);time.sleep(60)"
                     % (str(Path(__file__).resolve().parents[1]), kok, ayrik))
            p = subprocess.Popen([sys.executable, "-c", betik], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
            hazir = p.stdout.readline().strip()
            p.kill()
            p.wait()
            p.stdout.close()
            if hazir != "hazir":
                self.skipTest("kafes açılamadı")
            self._bitti(kok)


if __name__ == "__main__":
    unittest.main()
