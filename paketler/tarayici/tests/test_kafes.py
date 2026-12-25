"""Ağ + süreç kafesi testleri (tarayıcısız)."""

import os
import socket
import subprocess
import sys
import tempfile
import time
import types
import unittest
from pathlib import Path
from unittest import mock

from surucu import kafes


@unittest.skipIf(os.name == "nt", "kafes yalnız POSIX")
class KafesTesti(unittest.TestCase):
    def ac(self, ayrik, omur=60):
        kok = tempfile.mkdtemp(prefix="bellek-kafes-")
        os.mkdir(kok + "/ev")
        try:
            k = kafes.Kafes(kok, {"PATH": "/usr/bin:/bin"}, omur, ayrik=ayrik)
        except kafes.KafesHatasi as e:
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
                k = kafes.Kafes(kok, {"PATH": "/usr/bin:/bin", "WAYLAND_DISPLAY": f"{d}/wayland-9"}, 60)
            self.addCleanup(k.kapat)
            betik = ("import socket,sys\nfor p in sys.argv[1:]:\n  s=socket.socket(socket.AF_UNIX)\n"
                     "  try: s.connect(p); print(p[-3:])\n  except OSError: pass\n")
            self.assertEqual(k.calistir([sys.executable, "-I", "-c", betik, f"{d}/bus", f"{d}/wayland-9"], 20)["cikti"], "d-9\n")

    def test_kafes_yuklenen_kodla_acilir_diskteki_dosyayla_degil(self):
        """Motor sürücüyü özeti doğrulanmış baytlardan yükler; kafes süreci de aynı baytlarla çalışmalı."""
        kaynak = Path(kafes.__file__).read_bytes()
        with tempfile.TemporaryDirectory() as d:
            m = types.ModuleType("kopya")
            m.__file__, m.__kaynak__ = d + "/kafes.py", kaynak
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
        while time.monotonic() < son and (kafes.surecleri_bul(kok) or os.path.exists(kok)):
            time.sleep(0.1)
        self.assertEqual((kafes.surecleri_bul(kok), os.path.exists(kok)), ([], False))

    def test_kapaninca_arka_plan_sureci_ve_klasor_kalmaz(self):
        for ayrik in (True, False):
            kok, k = self.ac(ayrik)
            k.calistir(["/bin/sh", "-c", "setsid sleep 300 >/dev/null 2>&1 &"], 5)
            self.assertTrue(kafes.surecleri_bul(kok))
            k.kapat()
            self._bitti(kok)

    def test_omur_dolunca_kendiliginden_kapanir(self):
        kok, _k = self.ac(True, omur=1)
        self._bitti(kok)

    def test_ana_surec_sigkill_ile_olurse_temizlenir(self):
        for ayrik in (True, False):
            kok = tempfile.mkdtemp(prefix="bellek-kafes-")
            os.mkdir(kok + "/ev")
            betik = ("import sys,time;sys.path.insert(0,%r)\nfrom surucu import kafes\n"
                     "k=kafes.Kafes(%r,{'PATH':'/usr/bin:/bin'},100,ayrik=%r)\n"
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


    def test_akis_komut_hattini_bloke_etmez_ve_kafesle_olur(self):
        """Ayrı socketpair'de pompa çalışırken komut hattı sıralı çalışmayı sürdürür; kafes kapanınca pompa ölür."""
        kok, k = self.ac(True)
        from surucu import canli
        oku = k.akis_baslat(65432, canli._KAYNAK, fps=5)
        self.addCleanup(oku.close)
        self.assertEqual(k.calistir(["/bin/echo", "komut-tamam"], 5)["cikti"], "komut-tamam\n")
        k.akis_durdur()
        self.assertEqual(k.calistir(["/bin/echo", "sonra-tamam"], 5)["cikti"], "sonra-tamam\n")
        k.kapat()
        self._bitti(kok)


if __name__ == "__main__":
    unittest.main()
