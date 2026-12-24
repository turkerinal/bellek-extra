"""Parola deneme modülü: yetki kapısı, sınırlı deneme, maskeli kanıt ve protokol deneyicileri."""

import base64
import socket
import threading
import unittest
from unittest import mock

from yardim import Temel

from guvenlik import bekci, kapsam, saldiri_parola as sp


class _Sunucu:
    """127.0.0.1 üzerinde tek bağlantılık sahte TCP sunucusu."""

    def __init__(self, isleyici):
        self.soket = socket.socket()
        self.soket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.soket.bind(("127.0.0.1", 0))
        self.soket.listen(4)
        self.port = self.soket.getsockname()[1]
        self._isleyici = isleyici
        self.iplik = threading.Thread(target=self._calis, daemon=True)
        self.iplik.start()

    def _calis(self):
        try:
            baglanti, _ = self.soket.accept()
        except OSError:
            return
        with baglanti:
            try:
                self._isleyici(baglanti)
            except OSError:
                pass

    def kapat(self):
        try:
            self.soket.close()
        except OSError:
            pass


def _ftp_isleyici(c):
    f = c.makefile("rb")
    out = c.makefile("wb")

    def yaz(s):
        out.write((s + "\r\n").encode("utf-8"))
        out.flush()

    yaz("220 sahte ftp")
    kullanici = None
    veri = None
    while True:
        satir = f.readline()
        if not satir:
            break
        p = satir.decode("utf-8", "replace").strip().split(" ", 1)
        komut = p[0].upper()
        arg = p[1] if len(p) > 1 else ""
        if komut == "USER":
            kullanici = arg
            yaz("331 parola gonder")
        elif komut == "PASS":
            if kullanici == "ftp_kul" and arg == "ftp-gizli":
                yaz("230 giris basarili")
            else:
                yaz("530 Login incorrect")
        elif komut == "TYPE":
            yaz("200 tamam")
        elif komut == "PASV":
            veri = socket.socket()
            veri.bind(("127.0.0.1", 0))
            veri.listen(1)
            port = veri.getsockname()[1]
            yaz(f"227 Entering Passive Mode (127,0,0,1,{port // 256},{port % 256})")
        elif komut == "LIST":
            yaz("150 veri baglantisi")
            if veri:
                dc, _ = veri.accept()
                dc.sendall(b"-rw-r--r-- 1 x x 10 dosya.txt\r\n")
                dc.close()
                veri.close()
                veri = None
            yaz("226 tamam")
        elif komut == "NLST":
            yaz("150 veri baglantisi")
            if veri:
                dc, _ = veri.accept()
                dc.sendall(b"dosya.txt\r\n")
                dc.close()
                veri.close()
                veri = None
            yaz("226 tamam")
        elif komut == "QUIT":
            yaz("221 bye")
            break
        else:
            yaz("200 tamam")


def _telnet_isleyici(c):
    f = c.makefile("rb")
    out = c.makefile("wb")

    def yaz(s):
        out.write(s.encode("utf-8"))
        out.flush()

    yaz("login: ")
    kullanici = f.readline().decode("utf-8", "replace").strip()
    yaz("Password: ")
    parola = f.readline().decode("utf-8", "replace").strip()
    if kullanici == "tel_kul" and parola == "tel-gizli":
        yaz("\r\n# ")
        komut = f.readline().decode("utf-8", "replace").strip()
        if komut == "id":
            yaz("uid=0(root) gid=0(root)\r\n# ")
    else:
        yaz("Login incorrect\r\nlogin: ")


def _rtsp_isleyici(c):
    f = c.makefile("rb")
    istek = b""
    while True:
        satir = f.readline()
        if not satir:
            break
        istek += satir
        if satir in (b"\r\n", b"\n"):
            break
    beklenen = "Basic " + base64.b64encode(b"rtsp_kul:rtsp-gizli").decode()
    if beklenen.encode() in istek:
        c.sendall(b"RTSP/1.0 200 OK\r\nCSeq: 1\r\nContent-Length: 0\r\n\r\n")
    else:
        c.sendall(b"RTSP/1.0 401 Unauthorized\r\nCSeq: 1\r\n\r\n")


class TemelParola(Temel):
    def _servis(self, url, sinif="sunucu"):
        self.cihaz("Kutu", sinif, "yerel", [url], ["parola-dene"])
        return url

    def _dosyalar(self, kanit):
        return {ad: veri for ad, veri, _mime in kanit["dosyalar"]}


class KapiVeListe(TemelParola):
    def test_yetkisiz_serviste_kapsam_hata(self):
        with self.assertRaises(kapsam.KapsamHata):
            sp.dene("http://127.0.0.1:9/", gecikme=0)

    def test_kapsam_hatasi_yutulmaz(self):
        servis = self._servis("http://127.0.0.1:9/")
        with mock.patch("guvenlik.bekci.http_istek", side_effect=kapsam.KapsamHata("kapsam disi")):
            with self.assertRaises(kapsam.KapsamHata):
                sp.dene(servis, denemeler=[("admin", "admin")], gecikme=0)

    def test_denemeler_sabit_ve_kisa(self):
        self.assertIsInstance(sp.DENEMELER, tuple)
        self.assertLessEqual(len(sp.DENEMELER), 20)
        self.assertIn(("admin", "admin"), sp.DENEMELER)
        for cift in sp.DENEMELER:
            self.assertIsInstance(cift, tuple)
            self.assertEqual(len(cift), 2)
            self.assertTrue(all(isinstance(x, str) for x in cift))


class HttpDenemeleri(TemelParola):
    def test_http_basari_kaniti_maskeli(self):
        servis = self._servis("http://127.0.0.1:9/")
        yanit = {"durum": 200, "basliklar": [("content-type", "text/html")],
                 "govde": b"<html><title>Yonetim Paneli</title></html>", "url": servis}
        with mock.patch("guvenlik.bekci.http_istek", return_value=yanit) as istek:
            r = sp.dene(servis, denemeler=[("http_kul", "http-gizli")], gecikme=0, zaman_asimi=0.1)
        self.assertTrue(r["bulundu"])
        self.assertEqual(r["dur_durumu"], "basari")
        self.assertEqual(r["kullanici"], "http_kul")
        self.assertEqual(r["denenen"], 1)
        kanit = r["kanit"]
        self.assertEqual(kanit["tur"], "parola-bulundu")
        self.assertEqual(kanit["arac"], "yerlesik")
        self.assertTrue(kanit["dosyalar"])
        dosyalar = self._dosyalar(kanit)
        self.assertIn("yanit.txt", dosyalar)
        self.assertIn("deneme.txt", dosyalar)
        self.assertIn(b"Yonetim Paneli", dosyalar["yanit.txt"])
        deneme = dosyalar["deneme.txt"].decode("utf-8")
        self.assertIn("kullanici=http_kul", deneme)
        self.assertIn("varsayilan-liste-1", deneme)
        tum = " ".join(str(kanit[k]) for k in ("hedef", "aciklama", "ozet")) + " " + " ".join(
            v.decode("utf-8", "replace") for v in dosyalar.values())
        self.assertNotIn("http-gizli", tum)
        # Basic auth başlığı sunucuya gider ama kanıta yazılmaz.
        ilk = istek.call_args_list[0]
        basliklar = ilk.kwargs.get("basliklar", {})
        self.assertIn("Authorization", basliklar)
        self.assertTrue(basliklar["Authorization"].startswith("Basic "))

    def test_http_form_post_da_denenir(self):
        servis = self._servis("http://127.0.0.1:9/")

        def cevap(url, **kw):
            if kw.get("yontem") == "POST":
                return {"durum": 200, "basliklar": [], "govde": b"<title>giris ok</title>", "url": url}
            return {"durum": 401, "basliklar": [], "govde": b"<title>giris</title>", "url": url}

        with mock.patch("guvenlik.bekci.http_istek", side_effect=cevap):
            r = sp.dene(servis, denemeler=[("form_kul", "form-gizli")], gecikme=0, zaman_asimi=0.1)
        self.assertTrue(r["bulundu"])

    def test_http_basarisiz_yanit_sozu(self):
        servis = self._servis("http://127.0.0.1:9/")
        yanit = {"durum": 200, "basliklar": [], "govde": "yanlış parola".encode("utf-8"), "url": servis}
        with mock.patch("guvenlik.bekci.http_istek", return_value=yanit):
            r = sp.dene(servis, denemeler=[("admin", "password")], gecikme=0)
        self.assertFalse(r["bulundu"])
        self.assertIsNone(r["kanit"])
        self.assertEqual(r["dur_durumu"], "yok")
        self.assertEqual(r["denenen"], 1)

    def test_http_401_basarisiz(self):
        servis = self._servis("http://127.0.0.1:9/")
        yanit = {"durum": 401, "basliklar": [("www-authenticate", "Basic")], "govde": b"", "url": servis}
        with mock.patch("guvenlik.bekci.http_istek", return_value=yanit):
            r = sp.dene(servis, denemeler=[("admin", "admin"), ("root", "root")], gecikme=0)
        self.assertFalse(r["bulundu"])
        self.assertEqual(r["denenen"], 2)
        self.assertEqual(r["dur_durumu"], "yok")

    def test_kilitlenme_sezgisi_durur(self):
        servis = self._servis("http://127.0.0.1:9/")
        for durum, govde in ((429, b""), (200, b"Too many attempts"), (200, "hesap kilitli".encode())):
            with self.subTest(durum=durum, govde=govde):
                yanit = {"durum": durum, "basliklar": [], "govde": govde, "url": servis}
                with mock.patch("guvenlik.bekci.http_istek", return_value=yanit):
                    r = sp.dene(servis, denemeler=[("admin", "admin"), ("root", "root")], gecikme=0)
                self.assertFalse(r["bulundu"])
                self.assertEqual(r["dur_durumu"], "kilit")
                self.assertEqual(r["denenen"], 1)

    def test_ardisik_ag_hatasi_durur(self):
        servis = self._servis("http://127.0.0.1:9/")
        denemeler = [("admin", "admin"), ("admin", "password"), ("admin", "1234"),
                     ("root", "root"), ("root", "admin")]
        with mock.patch("guvenlik.bekci.http_istek", side_effect=OSError("baglanti yok")):
            r = sp.dene(servis, denemeler=denemeler, gecikme=0)
        self.assertFalse(r["bulundu"])
        self.assertEqual(r["dur_durumu"], "ag_hatasi")
        self.assertEqual(r["denenen"], 3)

    def test_en_cok_siniri(self):
        servis = self._servis("http://127.0.0.1:9/")
        yanit = {"durum": 401, "basliklar": [], "govde": b"", "url": servis}
        with mock.patch("guvenlik.bekci.http_istek", return_value=yanit):
            r = sp.dene(servis, denemeler=sp.DENEMELER, gecikme=0, en_cok=2)
        self.assertFalse(r["bulundu"])
        self.assertEqual(r["dur_durumu"], "sinir")
        self.assertEqual(r["denenen"], 2)

    def test_ilk_ciftte_durur(self):
        servis = self._servis("http://127.0.0.1:9/")
        yanit = {"durum": 200, "basliklar": [], "govde": b"<title>ok</title>", "url": servis}
        with mock.patch("guvenlik.bekci.http_istek", return_value=yanit) as istek:
            r = sp.dene(servis, denemeler=[("biri", "bir-gizli"), ("ikinci", "iki-gizli")], gecikme=0)
        self.assertTrue(r["bulundu"])
        self.assertEqual(r["denenen"], 1)
        self.assertEqual(r["kullanici"], "biri")
        # Ilk cift icin tek istekte (GET /) biter; ikinci cift denenmez.
        self.assertEqual(istek.call_count, 1)

    def test_sinyal_iptal(self):
        servis = self._servis("http://127.0.0.1:9/")
        with mock.patch("guvenlik.bekci.http_istek", return_value={"durum": 401, "basliklar": [],
                                                                   "govde": b"", "url": servis}):
            r = sp.dene(servis, denemeler=[("admin", "admin")], gecikme=0, sinyal=lambda: False)
        self.assertFalse(r["bulundu"])
        self.assertEqual(r["dur_durumu"], "iptal")
        self.assertEqual(r["denenen"], 0)


class SshDenemesi(TemelParola):
    def _betikler(self):
        self.betik("sshpass", """
import os, sys
if any("ssh-gizli" in a for a in sys.argv):
    sys.exit(99)
if os.environ.get("SSHPASS") == "ssh-gizli" and sys.argv[-1] == "id":
    print("uid=0(root) gid=0(root) groups=0(root)")
    sys.exit(0)
sys.exit(1)
""")
        self.betik("ssh", "import sys\nsys.exit(1)\n")
        self.path_ekle(self.ev / "bin")

    def test_ssh_sahte_araclarla_basari(self):
        self._betikler()
        servis = self._servis("ssh://127.0.0.1:2222/", sinif="modem")
        r = sp.dene(servis, denemeler=[("kok", "ssh-gizli")], gecikme=0, zaman_asimi=1.0)
        self.assertTrue(r["bulundu"])
        self.assertEqual(r["dur_durumu"], "basari")
        kanit = r["kanit"]
        self.assertEqual(kanit["arac"], "sshpass")
        dosyalar = self._dosyalar(kanit)
        self.assertIn("id.txt", dosyalar)
        self.assertIn(b"uid=0(root)", dosyalar["id.txt"])
        tum = dosyalar["id.txt"] + dosyalar["deneme.txt"]
        self.assertNotIn(b"ssh-gizli", tum)
        self.assertIn(b"varsayilan-liste-1", dosyalar["deneme.txt"])

    def test_ssh_basarisiz(self):
        self._betikler()
        servis = self._servis("ssh://127.0.0.1:2222/", sinif="modem")
        r = sp.dene(servis, denemeler=[("kok", "yanlis-parola")], gecikme=0, zaman_asimi=1.0)
        self.assertFalse(r["bulundu"])
        self.assertEqual(r["dur_durumu"], "yok")


class SahteSunucular(TemelParola):
    def test_ftp_basari(self):
        sunucu = _Sunucu(_ftp_isleyici)
        try:
            servis = self._servis(f"ftp://127.0.0.1:{sunucu.port}/")
            r = sp.dene(servis, denemeler=[("ftp_kul", "ftp-gizli")], gecikme=0, zaman_asimi=1.0)
        finally:
            sunucu.kapat()
        self.assertTrue(r["bulundu"], r)
        self.assertEqual(r["dur_durumu"], "basari")
        kanit = r["kanit"]
        self.assertEqual(kanit["arac"], "ftp")
        dosyalar = self._dosyalar(kanit)
        self.assertIn(b"dosya.txt", dosyalar["yanit.txt"])
        tum = dosyalar["yanit.txt"] + dosyalar["deneme.txt"]
        self.assertNotIn(b"ftp-gizli", tum)

    def test_ftp_basarisiz(self):
        sunucu = _Sunucu(_ftp_isleyici)
        try:
            servis = self._servis(f"ftp://127.0.0.1:{sunucu.port}/")
            r = sp.dene(servis, denemeler=[("ftp_kul", "yanlis")], gecikme=0, zaman_asimi=1.0)
        finally:
            sunucu.kapat()
        self.assertFalse(r["bulundu"])
        self.assertEqual(r["dur_durumu"], "yok")

    def test_telnet_basari(self):
        sunucu = _Sunucu(_telnet_isleyici)
        try:
            servis = self._servis(f"telnet://127.0.0.1:{sunucu.port}/")
            r = sp.dene(servis, denemeler=[("tel_kul", "tel-gizli")], gecikme=0, zaman_asimi=1.0)
        finally:
            sunucu.kapat()
        self.assertTrue(r["bulundu"], r)
        self.assertEqual(r["dur_durumu"], "basari")
        kanit = r["kanit"]
        self.assertEqual(kanit["arac"], "telnet")
        dosyalar = self._dosyalar(kanit)
        self.assertIn(b"uid=0(root)", dosyalar["yanit.txt"])
        tum = dosyalar["yanit.txt"] + dosyalar["deneme.txt"]
        self.assertNotIn(b"tel-gizli", tum)

    def test_rtsp_basari(self):
        sunucu = _Sunucu(_rtsp_isleyici)
        try:
            servis = self._servis(f"rtsp://127.0.0.1:{sunucu.port}/")
            r = sp.dene(servis, denemeler=[("rtsp_kul", "rtsp-gizli")], gecikme=0, zaman_asimi=1.0)
        finally:
            sunucu.kapat()
        self.assertTrue(r["bulundu"], r)
        self.assertEqual(r["dur_durumu"], "basari")
        kanit = r["kanit"]
        self.assertEqual(kanit["arac"], "yerlesik")
        dosyalar = self._dosyalar(kanit)
        self.assertIn(b"RTSP/1.0 200", dosyalar["yanit.txt"])
        tum = dosyalar["yanit.txt"] + dosyalar["deneme.txt"]
        self.assertNotIn(b"rtsp-gizli", tum)

    def test_rtsp_basarisiz(self):
        sunucu = _Sunucu(_rtsp_isleyici)
        try:
            servis = self._servis(f"rtsp://127.0.0.1:{sunucu.port}/")
            r = sp.dene(servis, denemeler=[("rtsp_kul", "yanlis")], gecikme=0, zaman_asimi=1.0)
        finally:
            sunucu.kapat()
        self.assertFalse(r["bulundu"])
        self.assertEqual(r["dur_durumu"], "yok")

    def test_smb_sahte_aracla_parola_argvde_degil(self):
        self.betik("smbclient", """
import os, sys
if any("smb-gizli" in a for a in sys.argv):
    sys.exit(99)
if os.environ.get("PASSWD") == "smb-gizli":
    print("Sharename Type Comment")
    print("IPC$ Disk")
    sys.exit(0)
print("session setup failed: NT_STATUS_LOGON_FAILURE", file=sys.stderr)
sys.exit(1)
""")
        self.path_ekle(self.ev / "bin")
        servis = self._servis("smb://127.0.0.1:445/")
        r = sp.dene(servis, denemeler=[("smb_kul", "smb-gizli")], gecikme=0, zaman_asimi=1.0)
        self.assertTrue(r["bulundu"], r)
        self.assertEqual(r["kanit"]["arac"], "smbclient")
        dosyalar = self._dosyalar(r["kanit"])
        tum = dosyalar["yanit.txt"] + dosyalar["deneme.txt"]
        self.assertNotIn(b"smb-gizli", tum)


if __name__ == "__main__":
    unittest.main()
