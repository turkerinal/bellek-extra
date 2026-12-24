import ftplib
import hashlib
import socket
import struct
import threading
import unittest
from unittest import mock

from yardim import Temel

from guvenlik import bekci, izin, kanit_cihaz

PNG_IMZA = b"\x89PNG\r\n\x1a\n"


def _tam_oku(s, n):
    b = bytearray()
    while len(b) < n:
        p = s.recv(n - len(b))
        if not p:
            raise EOFError
        b.extend(p)
    return bytes(b)


class _SahteVNC:
    """Minimal RFB 3.8 sunucusu: localhost'ta tek seferlik anonim/parolalı el sıkışma."""

    def __init__(self, turler=b"\x01", genislik=2, yukseklik=2):
        self.turler, self.genislik, self.yukseklik = turler, genislik, yukseklik
        self.dinle = socket.socket()
        self.dinle.bind(("127.0.0.1", 0))
        self.dinle.listen(1)
        self.port = self.dinle.getsockname()[1]
        self.isin = threading.Thread(target=self._calis, daemon=True)
        self.isin.start()

    def _calis(self):
        try:
            c, _ = self.dinle.accept()
            with c:
                c.sendall(b"RFB 003.008\n")
                _tam_oku(c, 12)
                c.sendall(bytes([len(self.turler)]) + self.turler)
                if b"\x01" not in self.turler:
                    return
                _tam_oku(c, 1)
                c.sendall(b"\x00\x00\x00\x00")
                _tam_oku(c, 1)
                pf = struct.pack(">BBBBHHHBBB3x", 32, 24, 0, 1, 255, 255, 255, 16, 8, 0)
                ad = b"sahte"
                c.sendall(struct.pack(">HH", self.genislik, self.yukseklik) + pf
                          + struct.pack(">I", len(ad)) + ad)
                if self.genislik > 1920 or self.yukseklik > 1200:
                    return
                _tam_oku(c, 20)
                _tam_oku(c, 8)
                _tam_oku(c, 10)
                pikseller = bytes([0, 0, 255, 0]) * (self.genislik * self.yukseklik)
                c.sendall(b"\x00\x00" + struct.pack(">H", 1)
                          + struct.pack(">HHHH", 0, 0, self.genislik, self.yukseklik)
                          + struct.pack(">i", 0) + pikseller)
        except OSError:
            pass
        finally:
            self.dinle.close()


class _SahteFTP:
    """Minimal FTP sunucusu: anonim giriş, NLST/LIST, SIZE ve RETR."""

    def __init__(self, dosyalar):
        self.dosyalar = dosyalar
        self.dinle = socket.socket()
        self.dinle.bind(("127.0.0.1", 0))
        self.dinle.listen(1)
        self.port = self.dinle.getsockname()[1]
        self.isin = threading.Thread(target=self._calis, daemon=True)
        self.isin.start()

    def _calis(self):
        try:
            c, _ = self.dinle.accept()
        except OSError:
            self.dinle.close()
            return
        self.dinle.close()
        with c:
            f = c.makefile("rb")
            c.sendall(b"220 sahte FTP\r\n")
            veri_dinle = None

            def yanit(s):
                c.sendall((s + "\r\n").encode("ascii"))

            while True:
                try:
                    satir = f.readline()
                except OSError:
                    break
                if not satir:
                    break
                komut = satir.decode("utf-8", "replace").strip()
                buyuk = komut.upper()
                if buyuk.startswith("USER"):
                    yanit("331 password required")
                elif buyuk.startswith("PASS"):
                    yanit("230 anonymous login ok")
                elif buyuk.startswith("TYPE"):
                    yanit("200 type ok")
                elif buyuk.startswith("PASV"):
                    veri_dinle = socket.socket()
                    veri_dinle.bind(("127.0.0.1", 0))
                    veri_dinle.listen(1)
                    p = veri_dinle.getsockname()[1]
                    yanit(f"227 Entering Passive Mode (127,0,0,1,{p // 256},{p % 256})")
                elif buyuk.startswith("SIZE"):
                    ad = komut.split(maxsplit=1)[1]
                    if ad in self.dosyalar:
                        yanit(f"213 {len(self.dosyalar[ad])}")
                    else:
                        yanit("550 not found")
                elif buyuk.startswith("NLST") or buyuk.startswith("LIST"):
                    yanit("150 listing")
                    dc, _ = veri_dinle.accept()
                    with dc:
                        govde = "\r\n".join(self.dosyalar.keys()) + "\r\n"
                        dc.sendall(govde.encode())
                    veri_dinle.close()
                    yanit("226 done")
                elif buyuk.startswith("RETR"):
                    ad = komut.split(maxsplit=1)[1]
                    yanit("150 file")
                    dc, _ = veri_dinle.accept()
                    with dc:
                        dc.sendall(self.dosyalar[ad])
                    veri_dinle.close()
                    yanit("226 done")
                elif buyuk.startswith("QUIT"):
                    yanit("221 bye")
                    break
                else:
                    yanit("502 not supported")
            try:
                f.close()
            except Exception:
                pass


class TestKanitCihaz(Temel):
    def setUp(self):
        super().setUp()
        duzelt = mock.patch.object(izin, "host_dogrula", lambda *a, **k: None)
        duzelt.start()
        self.addCleanup(duzelt.stop)

    # --- VNC ---
    def test_vnc_anonim_ekran_goruntusu(self):
        sunucu = _SahteVNC()
        kanitlar = kanit_cihaz.vnc_kaniti("127.0.0.1", sunucu.port, zaman_asimi=3)
        self.assertEqual(len(kanitlar), 1)
        k = kanitlar[0]
        self.assertEqual(k["tur"], "ekran-goruntusu")
        self.assertEqual(k["arac"], "rfb")
        self.assertEqual(k["hedef"], f"127.0.0.1:{sunucu.port}")
        adlar = {ad: (veri, mime) for ad, veri, mime in k["dosyalar"]}
        self.assertIn("ekran.png", adlar)
        self.assertIn("vnc.txt", adlar)
        png = adlar["ekran.png"][0]
        self.assertTrue(png.startswith(PNG_IMZA))
        self.assertEqual(struct.unpack(">I", png[16:20])[0], 2)
        self.assertEqual(struct.unpack(">I", png[20:24])[0], 2)

    def test_vnc_parola_gerekirse_bos(self):
        sunucu = _SahteVNC(turler=b"\x02")
        self.assertEqual(kanit_cihaz.vnc_kaniti("127.0.0.1", sunucu.port, zaman_asimi=3), [])

    def test_vnc_buyuk_ekran_yalniz_metin(self):
        sunucu = _SahteVNC(genislik=2000, yukseklik=1200)
        kanitlar = kanit_cihaz.vnc_kaniti("127.0.0.1", sunucu.port, zaman_asimi=3)
        self.assertEqual(len(kanitlar), 1)
        adlar = [ad for ad, _, _ in kanitlar[0]["dosyalar"]]
        self.assertEqual(adlar, ["vnc.txt"])

    # --- FTP ---
    def test_ftp_anonim_liste_ve_ornek(self):
        sunucu = _SahteFTP({"kucuk.txt": b"merhaba", "buyuk.bin": b"x" * 100})
        kanitlar = kanit_cihaz.ftp_anon_kaniti("127.0.0.1", sunucu.port, zaman_asimi=3)
        self.assertEqual(len(kanitlar), 1)
        k = kanitlar[0]
        self.assertEqual(k["tur"], "dosya-erisimi")
        self.assertEqual(k["arac"], "ftp")
        adlar = {ad: veri for ad, veri, _ in k["dosyalar"]}
        self.assertIn("liste.txt", adlar)
        self.assertIn(b"kucuk.txt", adlar["liste.txt"])
        self.assertEqual(adlar.get("ornek-kucuk.txt"), b"merhaba")

    def test_ftp_giris_reddedilirse_bos(self):
        with mock.patch.object(kanit_cihaz, "_FTP") as ftp_sinifi:
            ftp_sinifi.return_value.login.side_effect = ftplib.error_perm("530")
            with mock.patch.object(bekci, "baglan", return_value=mock.Mock()):
                self.assertEqual(kanit_cihaz.ftp_anon_kaniti("127.0.0.1", 21, zaman_asimi=1), [])

    # --- SMB ---
    def test_smb_sahte_arac_ile_kanit(self):
        betik = self.betik("smbclient", """
import os, sys
argv = sys.argv[1:]
if "-L" in argv:
    print("Disk|paylasim|Test paylasimi")
    print("Disk|IPC$|IPC")
elif "-c" in argv:
    komut = argv[argv.index("-c") + 1]
    if komut == "ls":
        print("  .                                   D        0  Mon Jan  1 00:00:00 2024")
        print("  notlar.txt                          N        5  Mon Jan  1 00:00:00 2024")
    elif komut.startswith("get "):
        _, ad, yol = komut.split()
        with open(yol, "wb") as f:
            f.write(b"merhaba")
""")
        self.path_ekle(betik.parent)
        kanitlar = kanit_cihaz.smb_anon_kaniti("127.0.0.1", 445, zaman_asimi=5)
        self.assertEqual(len(kanitlar), 1)
        k = kanitlar[0]
        self.assertEqual(k["tur"], "dosya-erisimi")
        self.assertEqual(k["arac"], "smbclient")
        adlar = {ad: veri for ad, veri, _ in k["dosyalar"]}
        self.assertIn("liste.txt", adlar)
        self.assertIn(b"notlar.txt", adlar["liste.txt"])
        self.assertEqual(adlar.get("ornek-notlar.txt"), b"merhaba")

    def test_smb_arac_yoksa_bos(self):
        self.assertEqual(kanit_cihaz.smb_anon_kaniti("127.0.0.1", 445, zaman_asimi=2), [])

    # --- HTTP ---
    def test_http_200_kaniti(self):
        yanit = {"durum": 200, "basliklar": [], "govde": b"<html><title>Merhaba</title><p>icerik</p></html>"}
        with mock.patch.object(bekci, "http_istek", return_value=yanit) as istek:
            kanitlar = kanit_cihaz.http_acik_kaniti("http://127.0.0.1:8080/", zaman_asimi=2)
        self.assertEqual(len(kanitlar), 1)
        self.assertEqual(kanitlar[0]["tur"], "servis-erisimi")
        adlar = {ad: veri for ad, veri, _ in kanitlar[0]["dosyalar"]}
        self.assertIn("sayfa.txt", adlar)
        metin = adlar["sayfa.txt"].decode("utf-8")
        self.assertIn("Merhaba", metin)
        self.assertIn("icerik", metin)
        istek.assert_called_once()

    def test_http_403_bos(self):
        with mock.patch.object(bekci, "http_istek", return_value={"durum": 403, "basliklar": [], "govde": b"no"}):
            self.assertEqual(kanit_cihaz.http_acik_kaniti("http://127.0.0.1:8080/", zaman_asimi=2), [])

    # --- Android ---
    def test_telefon_eski_yama_ve_ekran(self):
        def adb_fn(argv, zaman_asimi=15):
            if argv == ["shell", "getprop"]:
                return {"kod": 0, "stdout": (
                    "[ro.product.model]: [Pixel 3]\n"
                    "[ro.build.version.release]: [11]\n"
                    "[ro.build.version.security_patch]: [2021-01-01]\n"
                    "[ro.some.other]: [deger]\n"
                )}
            if argv == ["exec-out", "screencap", "-p"]:
                return {"kod": 0, "stdout": PNG_IMZA + b"sahte-png-govdesi"}
            return {"kod": 1, "stdout": ""}

        kanitlar = kanit_cihaz.telefon_yama_kaniti("SERI1", adb_fn=adb_fn)
        self.assertEqual(len(kanitlar), 1)
        k = kanitlar[0]
        self.assertEqual(k["tur"], "telefon-yama")
        self.assertEqual(k["hedef"], "android:SERI1")
        adlar = {ad: veri for ad, veri, _ in k["dosyalar"]}
        self.assertIn("getprop.txt", adlar)
        self.assertIn("ekran.png", adlar)
        metin = adlar["getprop.txt"].decode("utf-8")
        self.assertIn("2021-01-01", metin)
        self.assertNotIn("ro.some.other", metin)
        self.assertIn("2021-01-01", k["aciklama"])

    def test_kurulu_apk_supheli_bulgu(self):
        apk = b"sahte apk icerigi; gercek sir degil"
        ozet = hashlib.sha256(apk).hexdigest()

        def adb_fn(argv, zaman_asimi=15):
            if argv == ["shell", "pm", "list", "packages", "-3", "-f"]:
                return {"kod": 0, "stdout": (
                    "package:/data/app/com.kotu/base.apk=com.kotu\n"
                    "package:/data/app/com.iyi/base.apk=com.iyi\n"
                )}
            if argv == ["shell", "pm", "list", "packages", "-3", "-i"]:
                return {"kod": 0, "stdout": (
                    "package:com.kotu installer=com.example.yukleyici\n"
                    "package:com.iyi installer=com.android.vending\n"
                )}
            if argv == ["shell", "settings", "get", "secure", "enabled_accessibility_services"]:
                return {"kod": 0, "stdout": "com.kotu/.ErisimHizmeti\n"}
            if argv == ["shell", "dumpsys", "device_policy"]:
                return {"kod": 0, "stdout": "Admin: ComponentInfo{com.kotu/.Yonetici}\n"}
            if argv == ["exec-out", "cat", "/data/app/com.kotu/base.apk"]:
                return {"kod": 0, "stdout": apk}
            return {"kod": 1, "stdout": b""}

        kanitlar = kanit_cihaz.kurulu_apk_kaniti("SERI1", adb_fn=adb_fn)
        self.assertEqual(len(kanitlar), 1)
        k = kanitlar[0]
        self.assertEqual(k["tur"], "apk-kurulu")
        adlar = {ad: veri for ad, veri, _ in k["dosyalar"]}
        self.assertIn("envanter.txt", adlar)
        self.assertIn("supheli.txt", adlar)
        self.assertIn("apk-com.kotu.apk", adlar)
        self.assertIn("apk-com.kotu.sha256.txt", adlar)
        self.assertEqual(adlar["apk-com.kotu.apk"], apk)
        self.assertIn(ozet, adlar["apk-com.kotu.sha256.txt"].decode())
        envanter = adlar["envanter.txt"].decode()
        self.assertIn("com.kotu", envanter)
        self.assertIn("com.iyi", envanter)
        supheli = adlar["supheli.txt"].decode()
        self.assertIn("erişilebilirlik", supheli)
        self.assertIn("cihaz yöneticisi", supheli)
        self.assertIn("yükleyici", supheli)

    def test_kurulu_apk_supheli_yoksa_bos(self):
        def adb_fn(argv, zaman_asimi=15):
            if argv == ["shell", "pm", "list", "packages", "-3", "-f"]:
                return {"kod": 0, "stdout": "package:/data/app/com.iyi/base.apk=com.iyi\n"}
            if argv == ["shell", "pm", "list", "packages", "-3", "-i"]:
                return {"kod": 0, "stdout": "package:com.iyi installer=com.android.vending\n"}
            if argv == ["shell", "settings", "get", "secure", "enabled_accessibility_services"]:
                return {"kod": 0, "stdout": "null\n"}
            return {"kod": 0, "stdout": ""}

        self.assertEqual(kanit_cihaz.kurulu_apk_kaniti("SERI1", adb_fn=adb_fn), [])

    def test_android_adb_yoksa_bos(self):
        self.assertEqual(kanit_cihaz.telefon_yama_kaniti("SERI1"), [])
        self.assertEqual(kanit_cihaz.kurulu_apk_kaniti("SERI1"), [])


if __name__ == "__main__":
    unittest.main()
