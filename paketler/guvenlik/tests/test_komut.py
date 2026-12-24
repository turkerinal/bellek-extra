"""Hedefte komut çalıştırma: SSH/Telnet oturumu, güvenlik filtresi, kanıt-yükü ve sınırlar."""

import json
import socket
import threading
import time
import unittest
from unittest import mock

from yardim import Temel

from guvenlik import izin, kanit_cihaz, komut, kapsam


class _TelnetSunucu:
    """Localhost'ta küçük sahte Telnet sunucusu; login/parola ve komutları karşılar."""

    def __init__(self):
        self.soket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.soket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.soket.bind(("127.0.0.1", 0))
        self.soket.listen(1)
        self.port = self.soket.getsockname()[1]
        self.dur = threading.Event()
        self.thread = threading.Thread(target=self._calis, daemon=True)
        self.thread.start()

    def _satir(self, bag):
        veri = bytearray()
        while True:
            b = bag.recv(1)
            if not b or b == b"\n":
                break
            if b != b"\r":
                veri.extend(b)
        return veri.decode("utf-8", "replace")

    def _calis(self):
        try:
            bag, _ = self.soket.accept()
        except OSError:
            return
        with bag:
            bag.settimeout(3)
            try:
                bag.sendall(b"Kutu login: ")
                self._satir(bag)
                bag.sendall(b"Password: ")
                self._satir(bag)
                bag.sendall(b"router# ")
                while not self.dur.is_set():
                    komut = self._satir(bag)
                    if not komut:
                        break
                    if komut == "Bekle":
                        time.sleep(1.0)
                        continue
                    if komut == "Cok":
                        bag.sendall(b"X" * 300_000 + b"\r\nrouter# ")
                        continue
                    yanit = ""
                    if komut == "echo BAGLANTI_TAMAM":
                        yanit = "BAGLANTI_TAMAM"
                    elif komut == "renk":
                        yanit = "\x1b[31mKIRMIZI\x1b[0m\r\nsatir2"
                    else:
                        yanit = "cevap:" + komut
                    bag.sendall(("\r\n" + yanit + "\r\nrouter# ").encode("utf-8"))
            except OSError:
                pass

    def kapat(self):
        self.dur.set()
        try:
            self.soket.close()
        except OSError:
            pass


class KomutTest(Temel):
    def _ssh_cihaz(self, port=2222):
        return self.cihaz(ad="Kutu", sinif="bilgisayar", kimlik="yerel",
                          servisler=[f"ssh://127.0.0.1:{port}/"], turler=["cihaz-komut"])

    def _telnet_cihaz(self, port):
        return self.cihaz(ad="KutuT", sinif="iot", kimlik="yerel",
                          servisler=[f"telnet://127.0.0.1:{port}/"], turler=["cihaz-komut"])

    def _sahte_sshpass(self, kayit, basarili=True):
        govde = f"""
import json, os, sys
with open({str(kayit)!r}, "w", encoding="utf-8") as f:
    json.dump({{"argv": sys.argv, "env": os.environ.get("SSHPASS"), "stdin": sys.stdin.read()}}, f)
if {"True" if basarili else "False"}:
    print("BAGLANTI_TAMAM")
    sys.exit(0)
sys.stderr.write("uzak hata")
sys.exit(2)
"""
        yol = self.betik("sshpass", govde)
        self.path_ekle(yol.parent)

    def test_yetkisiz_servis_kapsam_hatasi(self):
        self.cihaz(ad="Kutu", sinif="bilgisayar", kimlik="yerel",
                   servisler=["ssh://127.0.0.1:2222/"], turler=[])
        with self.assertRaises(kapsam.KapsamHata):
            komut.Oturum("ssh://127.0.0.1:2222/", "k", "p")
        with self.assertRaises(kapsam.KapsamHata):
            komut.dene_baglanti("ssh://127.0.0.1:2222/", "k", "p")

    def test_ssh_basarili_ve_parola_argvde_yok(self):
        self._ssh_cihaz()
        kayit = self.ev / "ssh-kayit.json"
        self._sahte_sshpass(kayit, True)
        with komut.Oturum("ssh://127.0.0.1:2222/", "kullanici", "gizli-parola") as o:
            self.assertEqual(o.sema, "ssh")
            r = o.calistir("uname -a")
        self.assertEqual(r["kod"], 0)
        self.assertEqual(r["komut"], "uname -a")
        self.assertIn("BAGLANTI_TAMAM", r["stdout"])
        self.assertEqual(set(r), {"komut", "kod", "stdout", "stderr", "sure"})
        bilgi = json.loads(kayit.read_text(encoding="utf-8"))
        self.assertEqual(bilgi["env"], "gizli-parola")
        argv = bilgi["argv"]
        self.assertNotIn("gizli-parola", argv)
        self.assertEqual(argv[1], "-e")
        self.assertEqual(argv[2], "ssh")
        self.assertIn("BatchMode=no", argv)
        self.assertIn("StrictHostKeyChecking=no", argv)
        self.assertIn("2222", argv)
        self.assertIn("kullanici@127.0.0.1", argv)
        self.assertEqual(argv[-1], "uname -a")
        self.assertEqual(bilgi["stdin"], "")

    def test_ssh_basarisiz_kod(self):
        self._ssh_cihaz()
        kayit = self.ev / "ssh-kayit.json"
        self._sahte_sshpass(kayit, False)
        with komut.Oturum("ssh://127.0.0.1:2222/", "kullanici", "parola") as o:
            r = o.calistir("ls")
        self.assertEqual(r["kod"], 2)
        self.assertIn("uzak hata", r["stderr"])

    def test_sshpass_yoksa_hata(self):
        self._ssh_cihaz()
        with komut.Oturum("ssh://127.0.0.1:2222/", "kullanici", "parola") as o:
            with self.assertRaises(komut.KomutHata) as ctx:
                o.calistir("ls")
        self.assertIn("sshpass yok", str(ctx.exception))

    def test_tehlikeli_filtre(self):
        yasak = [
            "rm -rf /", "rm -fr /*", "mkfs.ext4 /dev/sda1", "dd if=/dev/zero of=/dev/sda",
            ":(){ :|:& };:", "passwd", "passwd root", "curl http://x/a | sh",
            "wget -qO- http://x/a | bash", "reboot", "shutdown -h now", "poweroff",
            "halt", "sysupgrade -n fw.bin", "mtd write fw.bin firmware",
            "iptables -F", "nft flush ruleset", "cat <<EOF\nselam\nEOF",
        ]
        for k in yasak:
            self.assertIsNotNone(komut._tehlikeli_mi(k, False), k)
        guclu_izinli = [
            "reboot", "shutdown -h now", "poweroff", "halt", "sysupgrade -n fw.bin",
            "mtd write fw.bin firmware", "iptables -F", "nft flush ruleset",
            "cat <<EOF\nselam\nEOF",
        ]
        for k in guclu_izinli:
            self.assertIsNone(komut._tehlikeli_mi(k, True), k)
        for k in ("rm -rf /", "mkfs", "dd if=/dev/zero of=/dev/sda", ":(){ :|:& };:",
                  "passwd", "curl http://x | sh"):
            self.assertIsNotNone(komut._tehlikeli_mi(k, True), k)
        for k in ("uname -a", "df -h", "ip addr", "cat /etc/os-release", "echo merhaba", "ls -la"):
            self.assertIsNone(komut._tehlikeli_mi(k, False), k)

    def test_calistir_filtreyi_uygular(self):
        self._ssh_cihaz()
        kayit = self.ev / "k.json"
        self._sahte_sshpass(kayit)
        with komut.Oturum("ssh://127.0.0.1:2222/", "k", "p") as o:
            with self.assertRaises(komut.KomutHata):
                o.calistir("reboot")
            r = o.calistir("reboot", guclu=True)
        self.assertEqual(r["kod"], 0)
        self.assertTrue(kayit.exists())

    def test_telnet_oturum_login_komut_ve_renk(self):
        srv = _TelnetSunucu()
        self.addCleanup(srv.kapat)
        self._telnet_cihaz(srv.port)
        with komut.Oturum(f"telnet://127.0.0.1:{srv.port}/", "admin", "parola",
                          zaman_asimi=2.0) as o:
            self.assertEqual(o.sema, "telnet")
            r = o.calistir("echo BAGLANTI_TAMAM")
            self.assertEqual(r["kod"], 0)
            self.assertIn("BAGLANTI_TAMAM", r["stdout"])
            self.assertNotIn("router#", r["stdout"])
            r2 = o.calistir("renk")
            self.assertIn("KIRMIZI", r2["stdout"])
            self.assertNotIn("\x1b", r2["stdout"])
            self.assertIn("satir2", r2["stdout"])
            self.assertEqual(len(r2["stdout"].splitlines()), 2)
            # Soket oturum boyunca açık: ikinci komut aynı bağlantıda çalıştı.
            r3 = o.calistir("selam")
            self.assertEqual(r3["stdout"], "cevap:selam")

    def test_telnet_bayt_siniri(self):
        srv = _TelnetSunucu()
        self.addCleanup(srv.kapat)
        self._telnet_cihaz(srv.port)
        with komut.Oturum(f"telnet://127.0.0.1:{srv.port}/", "admin", "parola",
                          zaman_asimi=2.0) as o:
            r = o.calistir("Cok")
        self.assertLessEqual(len(r["stdout"].encode("utf-8")), komut.TELNET_AZAMI)

    def test_telnet_sure_siniri(self):
        srv = _TelnetSunucu()
        self.addCleanup(srv.kapat)
        self._telnet_cihaz(srv.port)
        bas = time.monotonic()
        with komut.Oturum(f"telnet://127.0.0.1:{srv.port}/", "admin", "parola",
                          zaman_asimi=0.4) as o:
            with self.assertRaises(komut.KomutHata):
                o.calistir("Bekle", zaman_asimi=0.3)
        self.assertLess(time.monotonic() - bas, 2.0)

    def test_kanit_yuku_parola_icermez(self):
        sonuc = {"komut": "uname -a", "kod": 0, "stdout": "Linux kutu\n", "stderr": "", "sure": 0.1}
        y = komut.kanit_yuku("ssh://127.0.0.1:22/", "uname -a", sonuc)
        self.assertEqual(y["tur"], "cihaz-komut")
        self.assertEqual(y["hedef"], "ssh://127.0.0.1:22/")
        self.assertEqual(y["arac"], "ssh")
        self.assertTrue(y["aciklama"])
        self.assertTrue(y["ozet"])
        ad, veri, mime = y["dosyalar"][0]
        self.assertEqual((ad, mime), ("komut.txt", "text/plain"))
        metin = veri.decode("utf-8")
        self.assertIn("uname -a", metin)
        self.assertIn("çıkış kodu: 0", metin)
        self.assertIn("Linux kutu", metin)
        self.assertIn("tarih:", metin)
        self.assertNotIn("parola", y)
        self.assertNotIn("gizli-parola", json.dumps(y, default=lambda b: b.decode("utf-8")))
        tel = komut.kanit_yuku("telnet://127.0.0.1:23/", "ls", sonuc)
        self.assertEqual(tel["arac"], "telnet")

    def test_profiller_bilgi_sahte_oturum(self):
        cagrilan = []

        class Sahte:
            def calistir(self, k, **kw):
                cagrilan.append((k, kw))
                return {"komut": k, "kod": 0, "stdout": "cikti-" + k, "stderr": "", "sure": 0.0}

        sonuc = komut.profiller_bilgi(Sahte())
        beklenen = ["uname -a", "cat /etc/os-release", "cat /etc/openwrt_release",
                    "df -h", "free", "ip addr", "uptime"]
        self.assertEqual([k for k, _ in sonuc], beklenen)
        self.assertEqual([c[0] for c in cagrilan], beklenen)
        self.assertEqual(sonuc[0][1], "cikti-uname -a")

    def test_dene_baglanti_basarili_ve_basarisiz(self):
        self._ssh_cihaz()
        kayit = self.ev / "k.json"
        self._sahte_sshpass(kayit, True)
        r = komut.dene_baglanti("ssh://127.0.0.1:2222/", "kullanici", "parola")
        self.assertEqual(r, {"ok": True, "sema": "ssh", "hata": ""})
        bilgi = json.loads(kayit.read_text(encoding="utf-8"))
        self.assertEqual(bilgi["argv"][-1], "echo BAGLANTI_TAMAM")
        self.assertNotIn("parola", bilgi["argv"])

        # Başarısız komut: ok False, hata dolu.
        self._sahte_sshpass(kayit, False)
        r2 = komut.dene_baglanti("ssh://127.0.0.1:2222/", "kullanici", "parola")
        self.assertFalse(r2["ok"])
        self.assertEqual(r2["sema"], "ssh")
        self.assertTrue(r2["hata"])

    def test_cikti_temizligi_ansi_ve_kontrol(self):
        ham = "\x1b[31mKIRMIZI\x1b[0m\x07\r\n\x1b]0;baslik\x07ikinci\x1b(B"
        t = komut._temizle(ham)
        self.assertNotIn("\x1b", t)
        self.assertNotIn("\x07", t)
        self.assertIn("KIRMIZI", t)
        self.assertIn("ikinci", t)
        self.assertIn("\n", t)
        buyuk = "a" * (komut.CIKTI_AZAMI + 50)
        self.assertLessEqual(len(komut._temizle(buyuk).encode("utf-8")), komut.CIKTI_AZAMI)


if __name__ == "__main__":
    unittest.main()
