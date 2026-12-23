"""Zayıf ayar denetimi: panel, SSH, UPnP, nmap betikleri, düşmanca yanıtlar (yalnız testin açtığı sunucular)."""

import contextlib
import gzip
import inspect
import re
import socket
import ssl
import struct
import threading
import time
import unittest
import warnings
from unittest import mock

from yardim import Temel

from guvenlik import bekci, bulgu, izin, kapsam, kosu, zayif

IP = "127.0.0.1"
IGD_TUR = "urn:schemas-upnp-org:service:WANIPConnection:1"
PANEL = ("<html><title>Kutu</title><form><h1>Wireless Settings</h1><h2>DHCP Server</h2><h2>Port Forwarding</h2>"
         "<button>Reboot</button></form></html>")


def yanit(govde="", durum="200 OK", *basliklar) -> bytes:
    g = govde if isinstance(govde, bytes) else govde.encode("utf-8")
    return ("\r\n".join([f"HTTP/1.1 {durum}", f"Content-Length: {len(g)}", *basliklar]) + "\r\n\r\n").encode() + g


def kexinit(*listeler: str, tur=20) -> bytes:
    """Verilmeyen listeler güçlü örnekle dolar."""
    tam = ["curve25519-sha256", "ssh-ed25519", *["aes256-gcm@" "openssh.com"] * 2, *["hmac-sha2-256"] * 2,
           "none", "none", "", ""]
    tam[:len(listeler)] = listeler
    yuk = bytes([tur]) + b"\0" * 16 + b"".join(struct.pack(">I", len(x)) + x.encode() for x in tam) + b"\0" * 5
    dolgu = 8 - (len(yuk) + 5) % 8 + 4
    return struct.pack(">IB", len(yuk) + dolgu + 1, dolgu) + yuk + b"\0" * dolgu


def igd(denetim="/ctl", ek="", tur=IGD_TUR) -> str:
    return (f'<?xml version="1.0"?>{ek}<root xmlns="urn:schemas-upnp-org:device-1-0"><device><manufacturer>TP-Link'
            "</manufacturer><modelName>AC1200</modelName><serialNumber>GIZLISERI</serialNumber><serviceList><service>"
            f"<serviceType>{tur}</serviceType><controlURL>{denetim}</controlURL></service></serviceList></device>"
            "</root>")


def kayit_xml(dis, ic, istemci="192.168.77.5", acik=1, uzak="") -> str:
    return (f"<e><b><NewRemoteHost>{uzak}</NewRemoteHost>"
            f"<NewExternalPort>{dis}</NewExternalPort><NewProtocol>TCP</NewProtocol><NewInternalPort>{ic}"
            f"</NewInternalPort><NewInternalClient>{istemci}</NewInternalClient><NewEnabled>{acik}</NewEnabled>"
            "<NewPortMappingDescription>oyun</NewPortMappingDescription></b></e>")


BITTI = yanit("<e><errorCode>713</errorCode></e>", "500 Hata")


class TemelZayif(Temel):
    def setUp(self):
        super().setUp()
        self.yamala(izin, "host_dogrula", lambda *a: None)
        self.sahip = lambda: self.kayit  # IP'nin şu anki cihazı
        self.yamala(izin, "ip_cihazi", lambda ip: self.sahip())
        self.yamala(zayif, "SSDP_BEKLEME", 0.3)
        self.yamala(zayif, "ISTEK_SURESI", 1.0)
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.bind((IP, 0))
        self.yamala(zayif, "SSDP_PORT", s.getsockname()[1])
        s.close()  # kapalı UDP portu: UPnP yok
        self.istekler: list[bytes] = []
        suz = warnings.catch_warnings()
        suz.__enter__()
        self.addCleanup(suz.__exit__, None, None, None)
        warnings.simplefilter("ignore", DeprecationWarning)  # eski TLS sürümünü bilerek deniyoruz

    def yamala(self, nesne, ad, deger):
        p = mock.patch.object(nesne, ad, deger)
        p.start()
        self.addCleanup(p.stop)

    def tcp(self, isle, tls=None) -> int:
        """Her bağlantıda `isle(soket)`; istemci kapatınca biter."""
        s = socket.create_server((IP, 0))
        self.addCleanup(s.close)

        def bir(c):
            with contextlib.suppress(OSError), c:
                c.settimeout(5)
                if tls:
                    with tls.wrap_socket(c, server_side=True) as t:
                        isle(t)
                else:
                    isle(c)

        def dongu():
            with contextlib.suppress(OSError):
                while True:
                    threading.Thread(target=bir, args=(s.accept()[0],), daemon=True).start()
        threading.Thread(target=dongu, daemon=True).start()
        return s.getsockname()[1]

    def oku(self, c) -> bytes:
        veri = b""
        while b"\r\n\r\n" not in veri and (p := c.recv(4096)):
            veri += p
        bas, _, govde = veri.partition(b"\r\n\r\n")
        m = re.search(rb"(?i)content-length: (\d+)", bas)
        while m and len(govde) < int(m[1]) and (p := c.recv(4096)):
            govde += p
        self.istekler.append(bas + b"\r\n\r\n" + govde)
        return self.istekler[-1]

    def http(self, cevap, tls=None) -> int:
        """`cevap`: sabit bayt ya da istek -> bayt işlevi."""
        return self.tcp(lambda c: c.sendall(cevap(self.oku(c)) if callable(cevap) else (self.oku(c), cevap)[1]), tls)

    def udp(self, cevap) -> int:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.bind((IP, 0))
        self.addCleanup(s.close)

        def dongu():
            with contextlib.suppress(OSError):
                while True:
                    veri, kimden = s.recvfrom(4096)
                    self.istekler.append(veri)
                    for x in cevap:
                        s.sendto(x, kimden)
        threading.Thread(target=dongu, daemon=True).start()
        self.yamala(zayif, "SSDP_PORT", s.getsockname()[1])
        return s.getsockname()[1]

    def ssdp(self, *adresler) -> int:
        return self.udp([f"HTTP/1.1 200 OK\r\nST: upnp:rootdevice\r\nLOCATION: {a}\r\n\r\n".encode() for a in adresler])

    def denetle(self, *portlar, kayit=None, **cihaz) -> dict:
        """portlar: (port, servis) ya da (port, servis, ek alanlar). Dönüş: kural -> bulgu."""
        self.yanitsiz = []
        c = {"ip": IP, "mac": "", "portlar": [
            {"port": p[0], "proto": "tcp", "durum": "open", "servis": p[1], "urun": "", "surum": "", "betikler": {},
             **(p[2] if len(p) > 2 else {})} for p in portlar], **cihaz}
        self.kayit = kayit or {"id": "C-1", "sinif": "modem"}
        self.bulgular = zayif.denetle(c, self.kayit, "hedef", self.yanitsiz)
        for b in self.bulgular:
            self.assertRegex(b["konum"], r"^127\.0\.0\.1:\d+$")
        return {b["kural"]: b for b in self.bulgular}

    def ssh(self, veri: bytes) -> int:
        def isle(c):
            c.sendall(veri)
            while c.recv(4096):
                pass
        return self.tcp(isle)


class Panel(TemelZayif):
    def test_girissiz_yonetim_sayfasi(self):
        p = self.http(yanit(PANEL))
        b = self.denetle((p, "http"))
        self.assertEqual(b["panel-parolasiz"]["ciddiyet"], "yuksek")
        self.assertEqual(self.yanitsiz, [])

    def test_giris_alani_varsa_parolasiz_sayilmaz(self):
        p = self.http(yanit(PANEL + '<input type="password">'))
        self.assertEqual(self.denetle((p, "http")), {})

    def test_betik_icindeki_sozcukler_sayilmaz(self):
        p = self.http(yanit(f"<script>var x = '{PANEL}'</script><p>Merhaba</p>"))
        self.assertEqual(self.denetle((p, "http")), {})

    def test_az_isaret_yalniz_bilgi(self):
        p = self.http(yanit("<p>DHCP server ve port forwarding anlatımı</p>"))
        b = self.denetle((p, "http"))
        self.assertEqual({k: v["ciddiyet"] for k, v in b.items()}, {"panel-parolasiz-olasi": "bilgi"})

    def test_siradan_site_bulgu_vermez(self):
        p = self.http(yanit("<title>Blog</title><p>Yazılar</p>"))
        self.assertEqual(self.denetle((p, "http")), {})

    def test_basic_http(self):
        p = self.http(yanit("", "401 Yok", 'WWW-Authenticate: Basic realm="NETGEAR R7000"'))
        b = self.denetle((p, "http"))
        self.assertIn("panel-basic-http", b)
        self.assertEqual(b["varsayilan-parola-riski"]["ciddiyet"], "dusuk")
        self.assertIn("Netgear", b["varsayilan-parola-riski"]["kanit"])
        self.assertIn("R7000", b["varsayilan-parola-riski"]["kanit"])
        self.assertIn("denenmedi", b["varsayilan-parola-riski"]["aciklama"])
        self.assertFalse([i for i in self.istekler if b"authorization" in i.lower()])

    def test_digest_basic_sayilmaz(self):
        p = self.http(yanit("", "401 Yok", 'WWW-Authenticate: Digest realm="basic kutu"'))
        self.assertNotIn("panel-basic-http", self.denetle((p, "http")))

    def test_sayfadaki_fabrika_parolasi_kanita_girmez(self):
        p = self.http(yanit("", "401 Yok", 'WWW-Authenticate: Basic realm="Default Name:admin Password:QZ1234"'))
        b = self.denetle((p, "http"))
        self.assertEqual(b["varsayilan-parola-riski"]["ciddiyet"], "orta")
        self.assertNotIn("QZ1234", repr(self.bulgular))

    def test_cihaz_varsayilan_parola_kullaniliyor_diyor(self):
        for metin in ("You are using the default password.", "Varsayılan parola kullanılıyor"):
            p = self.http(yanit(f"<title>Tenda</title><p>{metin}</p><input type=password>"))
            b = self.denetle((p, "http"))
            self.assertEqual(b["varsayilan-parola-kullaniliyor"]["ciddiyet"], "yuksek")
            self.assertNotIn("varsayilan-parola-riski", b)

    def test_kosullu_uyari_kullaniliyor_sayilmaz(self):
        p = self.http(yanit("<p>If you are using the default password, change it.</p><input type=password>"))
        self.assertNotIn("varsayilan-parola-kullaniliyor", self.denetle((p, "http")))

    def test_genel_uyarilar_durum_sayilmaz(self):
        for metin in ("If you are still using the default password, change it.",
                      "If this router is new and you are currently using the default password, change it",
                      "Varsayılan parola kullanılıyorsa değiştirin.", "Varsayılan parola kullanılıyor ise değiştirin",
                      "Are you still using the default password?", "Check whether the default password is in use.",
                      "If this is the first-time setup, call us", "If no password is set, set one"):
            p = self.http(yanit(f"<p>{metin}</p><input type=password>"))
            self.assertEqual(self.denetle((p, "http")), {}, metin)
        p = self.http(yanit("<p>If login fails call us</p><div>You are still using the default password</div>"))
        self.assertIn("varsayilan-parola-kullaniliyor", self.denetle((p, "http")))

    def test_giris_sozcugu_paneli_susturmaz(self):
        for ek in ("<a>Change Password</a>", "<p>WPA Authentication</p>"):
            p = self.http(yanit(PANEL + ek))
            self.assertEqual(list(self.denetle((p, "http"))), ["panel-parolasiz-olasi"])
        for ek in ('<form action="/login.cgi">', "<script>x.type = 'password'</script>"):
            p = self.http(yanit(PANEL + ek))
            self.assertEqual(self.denetle((p, "http")), {})

    def test_openwrt_parola_yok(self):
        """LuCI: kök sayfa meta yenileme, giriş sayfası 403."""
        def cevap(istek):
            if istek.startswith(b"GET / "):
                return yanit('<meta http-equiv="refresh" content="0; URL=cgi-bin/luci/" />')
            return yanit("<h4>No password set!</h4><p>There is no password set on this router.</p>"
                         '<input type="password">', "403 Forbidden")
        p = self.http(cevap)
        self.assertEqual(self.denetle((p, "http"))["parola-belirlenmemis"]["ciddiyet"], "yuksek")
        self.assertEqual(self.yanitsiz, [])

    def test_cerceve_izlenir(self):
        def cevap(istek):
            if istek.startswith(b"GET / "):
                return yanit('<frameset><frame src="/ust.htm?reboot=1"><frame name=a src=ana.htm></frameset>')
            return yanit(PANEL if b"/ana.htm" in istek else "ust")
        p = self.http(cevap)
        self.assertIn("panel-parolasiz", self.denetle((p, "http")))
        self.assertEqual(self.yanitsiz, [])
        self.assertFalse([i for i in self.istekler if b"reboot" in i])

    def test_cerceve_sonsuz_ve_disari(self):
        sayac = iter(range(1000))
        p = self.http(lambda i: yanit(f'<frame src="/{next(sayac)}">'))
        self.denetle((p, "http"))
        self.assertEqual(self.yanitsiz, [f"{IP}:{p}"])
        self.assertEqual(len(self.istekler), 1 + zayif.AZAMI_CERCEVE)
        p = self.http(yanit('<frame src="http://127.0.0.2/x">'))
        self.denetle((p, "http"))
        self.assertEqual(self.yanitsiz, [f"{IP}:{p}"])

    def test_gorulmeyen_kok_sayfa_temiz_sayilmaz(self):
        for cevap in (yanit("", "404 Yok"), yanit("yasak", "403 Yasak"), yanit("", "503 Yok"),
                      yanit("", "302 Git", "Location: http://tplinkwifi.net/"),
                      yanit("", "302 Git", "Location: http://[bozuk/"),
                      yanit("<title>Kutu</title><script src=/app.js></script>")):
            p = self.http(cevap)
            self.assertEqual(self.denetle((p, "http")), {})
            self.assertEqual(self.yanitsiz, [f"{IP}:{p}"], cevap[:60])

    def test_bakilan_porta_yonlendirme_goruldu_sayilir(self):
        diger = self.http(yanit("<p>Merhaba</p>"))
        p = self.http(yanit("", "302 Git", f"Location: http://{IP}:{diger}/"))
        self.assertEqual(self.denetle((p, "http"), (diger, "http")), {})
        self.assertEqual(self.yanitsiz, [])

    def test_marka_bilinmiyorsa_ve_upnp_okunamadiysa(self):
        self.udp_port = self.udp([])
        p = self.http(yanit("<input type=password>"))
        self.assertEqual(self.denetle((p, "http")), {})
        self.assertEqual(self.yanitsiz, [f"{IP}:{self.udp_port}", f"{IP}:{p}"])

    def test_yarim_yanit_bakilamadi(self):
        g = PANEL.encode()
        z = gzip.compress(g * 3)
        for cevap in (b"HTTP/1.1 200 OK\r\nContent-Length: %d\r\n\r\n" % len(g) + g[:60],
                      yanit(z[:len(z) // 4], "200 OK", "Content-Encoding: gzip"),
                      yanit(b"\x01\x02", "200 OK", "Content-Encoding: br")):
            p = self.http(cevap)
            self.assertEqual(self.denetle((p, "http")), {})
            self.assertEqual(self.yanitsiz, [f"{IP}:{p}"])

    def test_parola_riski_kimligi_porttan_bagimsiz(self):
        kapali = {"port": 0}

        def cevap(port):
            return lambda i: b"" if kapali["port"] == port[0] else yanit("<title>TP-Link</title><input type=password>")
        a, b = [0], [0]
        a[0], b[0] = self.http(cevap(a)), self.http(cevap(b))
        portlar = [(x[0], "http") for x in (a, b)]
        ilk = self.denetle(*portlar)["varsayilan-parola-riski"]
        for kapali["port"] in (a[0], b[0]):
            yeni = self.denetle(*portlar)["varsayilan-parola-riski"]
            self.assertEqual((yeni["parmak_izi"], yeni["id"], yeni["konum"]),
                             (ilk["parmak_izi"], ilk["id"], ilk["konum"]))
        self.assertEqual(self.denetle(portlar[0])["varsayilan-parola-riski"]["parmak_izi"], ilk["parmak_izi"])
        eski = {bulgu.parmak_izi("yerlesik", "varsayilan-parola-riski", f"{IP}:{x[0]}", h)
                for x in (a, b) for h in ("hedef", IP, "kayitli-cihazlar")}
        self.assertLessEqual(eski, set(bulgu.tum_parmak_izleri(ilk)))

    def test_eski_kimlikle_kabul_surer(self):
        p = self.http(yanit("<title>TP-Link</title><input type=password>"))
        eski = bulgu.yeni("yerlesik", "ag", "dusuk", "x", f"{IP}:{p}", "hedef", kural="varsayilan-parola-riski")
        kosu.isaretle(eski, "kabul")
        b = self.denetle((p, "http"))["varsayilan-parola-riski"]
        self.assertNotEqual(b["parmak_izi"], eski["parmak_izi"])
        kosu.durum_uygula([b])
        self.assertEqual(b["durum"], "kabul")

    def test_panel_bakilamadiysa_parola_riski_kapanmaz(self):
        site, olu = self.http(yanit("<p>Merhaba</p>")), self.http(b"")
        self.assertEqual(self.denetle((site, "http"), (olu, "http")), {})
        self.assertEqual(set(self.yanitsiz), {f"{IP}:{site}", f"{IP}:{olu}"})

    def test_fabrika_parolasi_degeri(self):
        def ciddiyet(metin):
            p = self.http(yanit(f"<title>TP-Link</title><input type=password>{metin}"))
            return self.denetle((p, "http"))["varsayilan-parola-riski"]["ciddiyet"]
        for metin in ("Default password: see the label on the device", "Default password:", "Default password: ****",
                      "<td>Default password:</td><td><input></td><td>New name</td>", "Default password: Username: x",
                      "Varsayılan parola: etikete bakın", "Varsayılan şifre: cihazın altındadır",
                      "Default password: printed on the sticker"):
            self.assertEqual(ciddiyet(metin), "dusuk", metin)
        for metin in ("Default password: 1234", "Default Name:admin Password:admin", "Varsayılan parola: superonline"):
            self.assertEqual(ciddiyet(metin), "orta", metin)

    def test_giris_sayfasinda_ilk_kurulum_yazilmaz(self):
        alan = "<form><input type=password><input type=submit value='Log in'></form>"
        for metin in (alan + "<a href=/h>Initial Setup Guide</a>", alan + "<a>Initial setup</a>",
                      alan + "<p>Set your router password to protect your network</p>", "<a>Initial Setup Guide</a>",
                      "<form><input type=password></form><p>Set your router password regularly.</p>"):
            p = self.http(yanit(metin))
            self.assertEqual(self.denetle((p, "http")), {}, metin)
        for metin in ("<h1>Create an admin password</h1><input type=password><button>Next</button>",
                      "<h1>Initial Setup</h1><input type=password><button>Next</button>",
                      "<h1>Kurulum Sihirbazı</h1>Parola <input type=password><button>İleri</button>",
                      "<h1>Initial setup</h1><input type=password name=a><input type=password name=b>",
                      "<h1>İlk kurulum</h1><p>Yeni parola</p><input type=password>",
                      "<h1>Set the router password</h1><p>Confirm password</p><input type=password><a>Log in</a>"):
            p = self.http(yanit(metin))
            self.assertIn("ilk-kurulum", self.denetle((p, "http")), metin)

    def test_varlik_ve_kodlama(self):
        metin = "Parola belirlenmemiş <input type=password>"
        for govde, *bas in ((metin,), (metin.replace("ş", "&#351;"),), (metin.replace("ş", "&scedil;"),),
                            (metin.encode("iso-8859-9"), "Content-Type: text/html; charset=iso-8859-9"),
                            (b"<meta charset='windows-1254'>" + metin.encode("cp1254"),), (metin.encode("cp1254"),),
                            (metin.encode("utf-16"),)):
            p = self.http(yanit(govde, "200 OK", *bas))
            self.assertIn("parola-belirlenmemis", self.denetle((p, "http")), govde)

    def test_tehlikeli_ya_da_bilinmeyen_kodek(self):
        for ad in ("zip", "zlib_codec", "hex", "rot13", "utf-7", "punycode", "idna", "unicode_escape", "undefined",
                   "yok-boyle", "../x", "a" * 40):
            y = {"govde": "Şifre".encode("cp1254"), "basliklar": [("content-type", f"text/html; charset={ad}")]}
            self.assertEqual(zayif._sayfa_metni(y), "Şifre", ad)

    def test_betikle_cizilen_sayfa(self):
        betik = "<div id=root></div><script src=/a.js></script>"
        for ek in ("<title>R</title><noscript>You need to enable JavaScript to run this app.</noscript>",
                   "<title>\n  My  R \n</title>", "<title>A &amp; B</title>"):
            p = self.http(yanit(ek + betik))
            self.assertEqual(self.denetle((p, "http")), {})
            self.assertEqual(self.yanitsiz, [f"{IP}:{p}"], ek)

    def test_ilk_kurulum(self):
        p = self.http(yanit("<h1>İlk kurulum</h1><p>Yönetici parolası oluşturun</p>"))
        self.assertEqual(self.denetle((p, "http"))["ilk-kurulum"]["ciddiyet"], "orta")

    def test_bilgisayarda_ag_karti_ureticisi_marka_sayilmaz(self):
        p = self.http(yanit("<input type=password>"))
        self.assertEqual(self.denetle((p, "http"), kayit={"sinif": "bilgisayar"}, uretici="TP-Link"), {})
        self.assertIn("varsayilan-parola-riski", self.denetle((p, "http"), uretici="TP-Link"))

    def test_yonlendirme_ayni_yerde_izlenir(self):
        def cevap(istek):
            if istek.startswith(b"GET / "):
                return yanit("", "302 Git", "Location: /ana.html?oturum=1")
            return yanit(PANEL)
        p = self.http(cevap)
        self.assertIn("panel-parolasiz", self.denetle((p, "http")))
        self.assertTrue(self.istekler[1].startswith(b"GET /ana.html HTTP"))

    def test_baska_adrese_yonlendirme_izlenmez(self):
        diger = self.http(yanit(PANEL))
        p = self.http(yanit("", "302 Git", f"Location: http://{IP}:{diger}/"))
        self.assertEqual(self.denetle((p, "http")), {})
        self.assertEqual(len(self.istekler), 1)

    def test_sikistirilmis_sayfa_ve_bomba(self):
        p = self.http(yanit(gzip.compress(PANEL.encode()), "200 OK", "Content-Encoding: gzip"))
        self.assertIn("panel-parolasiz", self.denetle((p, "http")))
        p = self.http(yanit(gzip.compress(b"a" * 50_000_000), "200 OK", "Content-Encoding: gzip"))
        self.denetle((p, "http"))
        self.assertEqual(self.yanitsiz, [f"{IP}:{p}"])

    def test_parmak_izi_sayfa_metnine_bagli_degil(self):
        izler = []
        durum = {"baslik": "Tenda AC10"}
        p = self.http(lambda i: yanit(f"<title>{durum['baslik']}</title><input type=password>"))
        for baslik in ("Tenda AC10", "Tenda AC10 - 3 istemci"):
            durum["baslik"] = baslik
            izler.append(self.denetle((p, "http"))["varsayilan-parola-riski"]["parmak_izi"])
        self.assertEqual(izler[0], izler[1])


class Tls(TemelZayif):
    def sunucu(self):
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.maximum_version = ssl.TLSVersion.TLSv1_2
        ctx.set_ciphers("aNULL:@SECLEVEL=0")  # sertifikasız: teste özel anahtar koymadan
        return ctx

    def test_https_sayfa_okunur(self):
        p = self.http(yanit(PANEL), self.sunucu())
        self.assertIn("panel-parolasiz", self.denetle((p, "https")))
        self.assertEqual(self.yanitsiz, [f"{IP}:{p}"])  # sertifika okunamadı

    def test_tls_yavas_damla(self):
        def isle(c):
            self.oku(c)
            c.sendall(b"HTTP/1.1 200 OK\r\n\r\n")
            while True:
                c.sendall(b"a")
                time.sleep(0.05)
        p = self.tcp(isle, self.sunucu())
        bas = time.monotonic()
        self.assertEqual(self.denetle((p, "https")), {})
        self.assertLess(time.monotonic() - bas, 4)
        self.assertEqual(self.yanitsiz, [f"{IP}:{p}"])

    def karar(self, *yanitlar, bitis="Jan  1 00:00:00 2020 GMT"):
        p = self.http(yanit("x"), self.sunucu())
        with mock.patch.object(bekci, "tls_baglan", side_effect=yanitlar), \
                mock.patch.object(zayif.web, "_sertifika_coz", return_value={"notAfter": bitis}):
            return {k: v["ciddiyet"] for k, v in self.denetle((p, "https")).items()}

    def test_eski_surum_ve_suresi_dolmus(self):
        tamam = {"surum": "TLSv1.2", "der": b"x", "hata": ""}
        ret = {"surum": None, "der": None, "hata": "alert protocol version"}
        yeni = "Jan  1 00:00:00 2090 GMT"
        self.assertEqual(self.karar({**tamam, "surum": "TLSv1"}), {"tls-eski-surum": "orta",
                                                                  "tls-suresi-dolmus": "dusuk"})
        self.assertEqual(self.karar(tamam, {**tamam, "surum": "TLSv1.1"}, bitis=yeni), {"tls-eski-kabul": "dusuk"})
        self.assertEqual(self.karar(tamam, ret, bitis=yeni), {})
        self.assertEqual(self.yanitsiz, [])
        self.assertEqual(self.karar(ret), {})
        self.assertEqual(len(self.yanitsiz), 1)


class Ssh(TemelZayif):
    SURUM = b"SSH-2.0-OpenSSH_9.6\r\n"

    def test_guclu_sunucu_temiz(self):
        p = self.ssh(b"hosgeldiniz\r\n" + self.SURUM + kexinit())
        self.assertEqual(self.denetle((p, "ssh")), {})
        self.assertEqual(self.yanitsiz, [])

    def test_zayif_yontemler(self):
        p = self.ssh(self.SURUM + kexinit(
            "curve25519-sha256,diffie-hellman-group1-sha1", "ssh-dss,ssh-rsa", "aes128-ctr,3des-cbc", "arcfour",
            "hmac-md5", "hmac-sha2-256"))
        b = self.denetle((p, "ssh"))
        self.assertEqual(set(b), {"ssh-zayif-kex", "ssh-zayif-anahtar", "ssh-zayif-sifre", "ssh-zayif-mac"})
        self.assertEqual(b["ssh-zayif-sifre"]["kanit"], "3des-cbc, arcfour")
        self.assertEqual(b["ssh-zayif-kex"]["ciddiyet"], "orta")
        self.assertEqual(len(bulgu.tekillestir(self.bulgular)), 4)

    def test_once_ignore_paketi(self):
        p = self.ssh(self.SURUM + kexinit(tur=2) + kexinit("diffie-hellman-group14-sha1"))
        self.assertEqual(self.denetle((p, "ssh"))["ssh-zayif-kex"]["ciddiyet"], "dusuk")

    def test_surum_1(self):
        p = self.ssh(b"SSH-1.5-kutu\n")
        self.assertEqual(self.denetle((p, "ssh"))["ssh-v1"]["ciddiyet"], "yuksek")
        self.assertEqual(self.yanitsiz, [])
        p = self.ssh(b"SSH-1.99-kutu\n" + kexinit("diffie-hellman-group14-sha1"))
        self.assertEqual(set(self.denetle((p, "ssh"))), {"ssh-v1", "ssh-zayif-kex"})

    def test_eski_yazilim(self):
        for surum, kural in ((b"OpenSSH_5.3", "eski-openssh"), (b"dropbear_0.52", "eski-dropbear"),
                             (b"dropbear_2014.66", "eski-dropbear"), (b"OpenSSH_7.4", None),
                             (b"dropbear_2022.83", None), (b"OpenSSH_10.0", None)):
            p = self.ssh(b"SSH-2.0-" + surum + b"\r\n" + kexinit())
            self.assertEqual(list(self.denetle((p, "ssh"))), [kural] if kural else [], surum)

    def test_bozuk_kexinit(self):
        iyi = kexinit()
        for veri in (b"", b"\x00\x00", struct.pack(">IB", 0xFFFFFFFF, 4), struct.pack(">IB", 0, 0),
                     struct.pack(">IB", 20, 200) + b"\0" * 19, kexinit(tur=21), kexinit(tur=2) * 6,
                     iyi[:22] + b"\xff\xff\xff\xff" + iyi[26:], iyi[:26] + b"\x1b" + iyi[27:], kexinit("")):
            def isle(c, veri=veri):
                c.sendall(self.SURUM + veri)
                c.shutdown(socket.SHUT_WR)
                while c.recv(4096):
                    pass
            p = self.tcp(isle)
            self.assertEqual(self.denetle((p, "ssh")), {})
            self.assertEqual(self.yanitsiz, [f"{IP}:{p}"], veri[:30])

    def test_ssh_olmayan_sonsuz_akis(self):
        def isle(c):
            while True:
                c.sendall(b"A" * 4096)
        p = self.tcp(isle)
        self.assertEqual(self.denetle((p, "ssh")), {})
        self.assertEqual(self.yanitsiz, [f"{IP}:{p}"])

    def test_yavas_damla(self):
        def isle(c):
            while True:
                c.sendall(b"a")
                time.sleep(0.05)
        p = self.tcp(isle)
        bas = time.monotonic()
        self.denetle((p, "ssh"))
        self.assertLess(time.monotonic() - bas, 3)
        self.assertEqual(self.yanitsiz, [f"{IP}:{p}"])


class Upnp(TemelZayif):
    def kutu(self, kayitlar=(), tanim=None):
        """Tanım sayfası ve SOAP yanıtı veren sahte modem; SSDP onu gösterir."""
        def cevap(istek):
            if istek.startswith(b"POST"):
                i = int(re.search(rb"Index>(\d+)<", istek)[1])
                return kayitlar[i] if i < len(kayitlar) else BITTI
            return yanit(tanim if tanim is not None else igd())
        p = self.http(cevap)
        self.udp_port = self.ssdp(f"http://{IP}:{p}/tanim.xml")
        return p

    def konum(self):
        return [f"{IP}:{self.udp_port}"]

    def test_igd_ve_yonlendirmeler(self):
        self.kutu([yanit(kayit_xml(8443, 443)), yanit(kayit_xml(2222, 22)), yanit(kayit_xml(9, 9, acik=0))])
        b = self.denetle()
        self.assertEqual({k: v["ciddiyet"] for k, v in b.items()}, {
            "upnp-ssdp": "bilgi", "upnp-igd": "orta", "upnp-yonlendirme|TCP|8443|*|192.168.77.5:443": "orta",
            "upnp-yonlendirme|TCP|2222|*|192.168.77.5:22": "yuksek"})
        self.assertIn("192.168.77.5:22", b["upnp-yonlendirme|TCP|2222|*|192.168.77.5:22"]["kanit"])
        self.assertEqual(self.yanitsiz, [])
        self.assertNotIn("GIZLISERI", repr(self.bulgular))
        self.assertEqual(len(bulgu.tekillestir(self.bulgular)), 4)
        for i in self.istekler:
            if i.startswith(b"POST"):
                self.assertIn(b"#GetGenericPortMappingEntry", i)

    def test_yazan_eylem_kodda_yok(self):
        kaynak = inspect.getsource(zayif)
        self.assertEqual(set(re.findall(r"\b(?:Add|Delete|Set|Force|Request)[A-Z]\w+", kaynak)), set())
        self.assertNotRegex(kaynak, r'(?i)"(?:PUT|DELETE|PATCH)"|authorization')

    def test_sessiz_udp_temiz_sayilmaz(self):
        self.udp_port = self.udp([])
        self.assertEqual(self.denetle(), {})
        self.assertEqual(self.yanitsiz, self.konum())

    def test_kapali_udp(self):
        self.assertEqual(self.denetle(), {})
        self.assertEqual(self.yanitsiz, [])

    def test_baska_ip_location_okunmaz(self):
        self.udp_port = self.ssdp("http://127.0.0.2:80/a.xml", "https://127.0.0.1/a", "http://x@127.0.0.1/a",
                                  "http://ornek.example.com/a", "http://127.0.0.1:99999/a", "http://[bozuk/a")
        with mock.patch.object(bekci, "baglan", side_effect=AssertionError("istek gitti")):
            self.assertEqual(set(self.denetle()), {"upnp-ssdp"})
        self.assertEqual(self.yanitsiz, self.konum())

    def test_baska_ip_denetim_adresi_okunmaz(self):
        self.kutu(tanim=igd("http://127.0.0.2:80/ctl"))
        self.assertEqual(set(self.denetle()), {"upnp-ssdp", "upnp-igd"})
        self.assertFalse([i for i in self.istekler if i.startswith(b"POST")])
        self.assertEqual(self.yanitsiz, self.konum())

    def test_tanim_yonlendirmesi_izlenmez(self):
        diger = self.http(yanit(igd()))
        p = self.http(yanit("", "302 Git", f"Location: http://{IP}:{diger}/x"))
        self.udp_port = self.ssdp(f"http://{IP}:{p}/a")
        self.assertEqual(set(self.denetle()), {"upnp-ssdp"})
        self.assertEqual(self.yanitsiz, self.konum())

    def test_xml_bombasi_ve_bozuk_xml(self):
        bomba = '<!DOCTYPE r [<!ENTITY a "aaaa"><!ENTITY b "&a;&a;&a;&a;">]>'
        for tanim in (igd(ek=bomba), igd(ek=bomba).replace('?>', ' encoding="utf-16"?>', 1).encode("utf-16"),
                      igd()[:-20], igd() + " " * zayif.AZAMI_XML, ""):
            self.kutu(tanim=tanim)
            self.assertEqual(set(self.denetle()), {"upnp-ssdp"})
            self.assertEqual(self.yanitsiz, self.konum())

    def test_hep_ayni_kayit(self):
        self.kutu([yanit(kayit_xml(80, 80))] * 200)
        self.assertIn("upnp-yonlendirme|TCP|80|*|192.168.77.5:80", self.denetle())
        self.assertEqual(self.yanitsiz, self.konum())
        self.assertLess(len(self.istekler), 10)

    def test_ayni_dis_portun_her_kaydi_ayri_bulgu(self):
        self.kutu([yanit(kayit_xml(80, 80)), yanit(kayit_xml(80, 80, uzak="203.0.113.9")),
                   yanit(kayit_xml(80, 22)), yanit(kayit_xml(80, 80, "192.168.77.6"))])
        self.assertEqual({k for k in self.denetle() if k.startswith("upnp-yonlendirme")}, {
            f"upnp-yonlendirme|TCP|80|{x}" for x in ("*|192.168.77.5:80", "203.0.113.9|192.168.77.5:80",
                                                     "*|192.168.77.5:22", "*|192.168.77.6:80")})
        self.assertEqual(self.yanitsiz, [])

    def test_sorgulu_adresler_istenmez(self):
        self.udp_port = self.ssdp(f"http://{IP}:9/x?reboot=1")
        with mock.patch.object(bekci, "baglan", side_effect=AssertionError("istek gitti")):
            self.assertEqual(set(self.denetle()), {"upnp-ssdp"})
        self.assertEqual(self.yanitsiz, self.konum())
        self.kutu(tanim=igd("/ctl?reboot=1"))
        self.denetle()
        self.assertFalse([i for i in self.istekler if i.startswith(b"POST")])
        self.assertEqual(self.yanitsiz, self.konum())

    def test_uzun_ad_alani_ve_cok_oge(self):
        uzun = f'<r xmlns:a="u:{"x" * 30_000}">' + "".join(f"<a:e{i}/>" for i in range(4000)) + "</r>"
        for x in (uzun, uzun.replace("xmlns:a=", "xmlns:a" + " " * 30 + "="), "<r>" + "<e/>" * 6000 + "</r>",
                  f"<r xmlns:{'a' * 60}='x'/>"):
            with mock.patch.object(zayif.ET, "fromstring", side_effect=AssertionError("ayrıştırıldı")):
                with self.assertRaises(OSError):
                    zayif._xml(x.encode())
        zayif._xml(igd().encode())
        bas = time.monotonic()
        with self.assertRaises(OSError):
            zayif._xml(b"xmlns:" * 42_000)
        self.assertLess(time.monotonic() - bas, 1)

    def test_ic_ice_hizmetler(self):
        self.kutu(tanim="<r>" + "<service>" * 2000 + "</service>" * 2000 + "</r>")
        bas = time.monotonic()
        self.denetle()
        self.assertLess(time.monotonic() - bas, 2)
        self.assertEqual(self.yanitsiz, self.konum())

    def test_en_cok_64_kayit(self):
        self.kutu([yanit(kayit_xml(1000 + i, 80)) for i in range(200)])
        self.denetle()
        self.assertEqual(sum(b["kural"].startswith("upnp-yonlendirme") for b in self.bulgular), 64)
        self.assertEqual(self.yanitsiz, self.konum())

    def test_bozuk_kayit(self):
        for x in (kayit_xml("99999", 80), kayit_xml(80, 80, "$(id)"), "<e/>", kayit_xml("a|b", 1),
                  kayit_xml(80, 80, uzak="a|b")):
            self.kutu([yanit(x)])
            self.assertEqual(set(self.denetle()), {"upnp-ssdp", "upnp-igd"})
            self.assertEqual(self.yanitsiz, self.konum())

    def test_hizmet_adina_enjeksiyon(self):
        self.kutu(tanim=igd(tur=IGD_TUR + "&#13;&#10;X: 1"))
        self.assertEqual(set(self.denetle()), {"upnp-ssdp"})

    def test_ssdp_seli(self):
        self.udp_port = self.udp([b"HTTP/1.1 200 OK\r\n\r\n"] * 500)
        bas = time.monotonic()
        self.denetle()
        self.assertLess(time.monotonic() - bas, 3)

    def test_ssdp_kapaliyken_tcp_tanimi(self):
        def cevap(istek):
            if istek.startswith(b"POST"):
                return BITTI
            return yanit(igd()) if b"/igd.xml" in istek else yanit("", "404 Yok")
        p = self.http(cevap)
        self.assertEqual(set(self.denetle((p, "upnp"))), {"upnp-igd"})


class Betikler(TemelZayif):
    def test_smb_ftp_sertifika(self):
        b = self.denetle(
            (445, "microsoft-ds", {"betikler": {
                "smb-protocols": "dialects:\n  NT LM 0.12 (SMBv1) [dangerous]\n  2:1:0",
                "smb2-security-mode": "3:1:1: Message signing enabled but not required"}}),
            (21, "ftp", {"betikler": {"ftp-anon": "Anonymous FTP login allowed (FTP code 230)\n-rw- ozel-belge.pdf"}}),
            (993, "imaps", {"betikler": {"ssl-cert": "Subject: CN=x\nNot valid after:  2019-01-01T00:00:00"}}))
        self.assertEqual({k: v["ciddiyet"] for k, v in b.items()}, {
            "smb-v1": "yuksek", "smb2-imza": "dusuk", "ftp-anonim": "orta", "tls-suresi-dolmus": "dusuk"})
        self.assertNotIn("ozel-belge", repr(self.bulgular))
        self.assertEqual(self.yanitsiz, [])

    def test_cihaz_duzeyi_betik(self):
        self.assertIn("smb-v1", self.denetle((445, ""), betikler={"smb-protocols": "NT LM 0.12 (SMBv1)"}))

    def test_iyi_sonuclar_ve_betiksiz(self):
        self.assertEqual(self.denetle((445, "microsoft-ds", {"betikler": {
            "smb-protocols": "3:1:1", "smb2-security-mode": "Message signing enabled and required"}})), {})
        self.assertEqual(self.yanitsiz, [])
        self.assertEqual(self.denetle((445, "microsoft-ds"), (5432, "")), {})
        self.assertEqual(self.yanitsiz, [f"{IP}:445"])

    def test_139_betiksiz(self):
        for port, servis in ((139, "netbios-ssn"), (139, ""), (1139, "netbios-ssn")):
            self.denetle((port, servis))
            self.assertEqual(self.yanitsiz, [f"{IP}:{port}"])
        b = {"betikler": {"smb-protocols": "3:1:1", "smb2-security-mode": "Message signing enabled and required"}}
        self.denetle((445, "microsoft-ds", b), (139, "netbios-ssn"))
        self.assertEqual(self.yanitsiz, [])

    def test_sertifika_betigi_ciktisiz(self):
        for port, servis, ek in ((993, "imaps", {}), (5555, "x", {"betikler": {"ssl-cert": ""}})):
            self.denetle((port, servis, ek))
            self.assertEqual(self.yanitsiz, [f"{IP}:{port}"])

    def test_nmap_surumu(self):
        b = self.denetle((9999, "x", {"urun": "Boa httpd", "surum": "0.94.13"}),
                         (9998, "x", {"urun": "Apache httpd", "surum": "2.4.58"}))
        self.assertEqual(list(b), ["eski-boa"])


class Dusmanca(TemelZayif):
    def test_dev_govde(self):
        p = self.http(yanit(PANEL + "x" * 3_000_000))
        self.assertEqual(self.denetle((p, "http")), {})
        self.assertEqual(self.yanitsiz, [f"{IP}:{p}"])

    def test_sonsuz_akis(self):
        def isle(c):
            self.oku(c)
            c.sendall(b"HTTP/1.1 200 OK\r\n\r\n")
            while True:
                c.sendall(b"x" * 65536)
        p = self.tcp(isle)
        self.denetle((p, "http"))
        self.assertEqual(self.yanitsiz, [f"{IP}:{p}"])

    def test_yavas_damla_govde_ve_baslik(self):
        for bas_satir in (b"HTTP/1.1 200 OK\r\nContent-Length: 100000\r\n\r\n", b"HTTP/1.1 200 OK\r\nX: "):
            def isle(c, ilk=bas_satir):
                self.oku(c)
                c.sendall(ilk)
                while True:
                    c.sendall(b"a")
                    time.sleep(0.05)
            p = self.tcp(isle)
            bas = time.monotonic()
            self.assertEqual(self.denetle((p, "http")), {})
            self.assertLess(time.monotonic() - bas, 3)
            self.assertEqual(self.yanitsiz, [f"{IP}:{p}"])

    def test_duzenli_ifade_suresi(self):
        for govde in ("<script>" * 25_000, "<" * 200_000, "<title>" * 28_000, "<!--" * 50_000,
                      "varsayılan " * 18_000, "default " * 25_000, "you are using the default " * 7_000):
            p = self.http(yanit(govde))
            bas = time.monotonic()
            self.denetle((p, "http"))
            self.assertLess(time.monotonic() - bas, 3, govde[:20])

    def test_http_olmayan_yanit(self):
        p = self.http(b"\x00\x01\x02 bozuk\r\n")
        self.assertEqual(self.denetle((p, "http")), {})
        self.assertEqual(self.yanitsiz, [f"{IP}:{p}"])

    def test_kacis_dizisi_temizlenir(self):
        self.denetle((9999, "x", {"urun": "Boa/0.\x1b[31m", "surum": "9"}))
        self.assertNotIn("\x1b", repr([b["kanit"] + b["baslik"] for b in self.bulgular]))

    def test_eksi_parca_boyu(self):
        def isle(c, boy):
            self.oku(c)
            c.sendall(b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n" + boy + b"\r\n")
            with contextlib.suppress(OSError):
                for _ in range(100):
                    c.sendall(b"x" * 1_000_000)
                    self.giden += 1_000_000
        for boy in (b"-5", b"-1"):
            self.giden = 0
            p = self.tcp(lambda c, boy=boy: isle(c, boy))
            self.assertEqual(self.denetle((p, "http")), {})
            self.assertEqual(self.yanitsiz, [f"{IP}:{p}"])
            self.assertLess(self.giden, 20_000_000)

    def test_ip_el_degistirince_durur(self):
        def cevap(istek):
            self.sahip = lambda: {"id": "C-2"}
            return yanit("<title>x</title>", "302 Git", "Location: /b")
        p, q = self.http(cevap), self.http(cevap)
        self.assertEqual(self.denetle((p, "http"), (q, "http")), {})
        self.assertEqual(len(self.istekler), 1)
        self.assertEqual(set(self.yanitsiz), {f"{IP}:{p}", f"{IP}:{q}"})

    def test_istek_siniri(self):
        self.yamala(zayif, "AZAMI_ISTEK", 2)
        self.udp_port = self.udp([])
        p = self.http(yanit(PANEL))
        self.assertEqual(self.denetle((p, "http"), (443, "https")), {})
        self.assertEqual(self.yanitsiz, [f"{IP}:{self.udp_port}", f"{IP}:443", f"{IP}:{p}"])
        self.assertFalse([i for i in self.istekler if i.startswith(b"GET")])

    def test_sure_siniri(self):
        self.yamala(zayif, "AZAMI_SURE", -1)
        p = self.http(yanit(PANEL))
        self.denetle((p, "http"), (22, "ssh"))
        self.assertEqual(self.yanitsiz, [f"{IP}:22", f"{IP}:{zayif.SSDP_PORT}", f"{IP}:{p}"])
        self.assertEqual(self.istekler, [])

    def test_izin_dusunce_gerisi_bakilamadi(self):
        self.yamala(izin, "host_dogrula", mock.Mock(side_effect=kapsam.KapsamHata("yok")))
        p = self.http(yanit(PANEL))
        self.assertEqual(self.denetle((p, "http"), (22, "ssh")), {})
        self.assertEqual(self.yanitsiz, [f"{IP}:22", f"{IP}:{zayif.SSDP_PORT}", f"{IP}:{p}"])
        self.assertEqual(self.istekler, [])

    def test_kapali_port_otekileri_durdurmaz(self):
        s = socket.create_server((IP, 0))
        kapali = s.getsockname()[1]
        s.close()
        p = self.http(yanit(PANEL))
        self.assertIn("panel-parolasiz", self.denetle((kapali, "ssh"), (p, "http")))
        self.assertEqual(self.yanitsiz, [f"{IP}:{kapali}", f"{IP}:{p}"])  # marka SSH yazısında olabilirdi


if __name__ == "__main__":
    unittest.main()
