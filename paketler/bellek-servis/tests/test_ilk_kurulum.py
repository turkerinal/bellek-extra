"""Kendiliğinden kurulan paketin varsayılanları: Telegram yokken sessiz ve hatasız, teşhis ve motor güncellemesi kapalı.

Uçtan uca testler geçici HOME, sahte `systemctl` ve sahte kasa ile koşar; gerçek servise ve ağa dokunmaz."""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

KOK = Path(__file__).resolve().parent.parent

SYSTEMCTL = """#!/bin/sh
echo "$@" >> "$HOME/systemctl.log"
case "$2" in
  is-enabled) echo disabled; exit 1;;
  enable) exit ${SAHTE_ENABLE:-0};;
esac
exit 0
"""
BELLEK = """#!/bin/sh
echo "$@" >> "$HOME/bellek.log"
case "$1" in
  doctor) echo '{"errors": ["indeks bozuk"], "warnings": []}';;
  senkron) echo '{"otomatik": false}';;
  gece) echo '{"enabled": false}';;
  hata) echo '[]';;
  backup) echo x > "$3";;
  *) echo '{}';;
esac
"""


class IlkKurulum(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.ev = Path(t.name)
        self.bin = self.ev / "bin"
        self.kasa = self.ev / "bellek-vault"
        for p, metin in ((self.bin / "systemctl", SYSTEMCTL), (self.kasa / "bellek", BELLEK)):
            p.parent.mkdir()
            p.write_text(metin, encoding="utf-8")
            p.chmod(0o755)
        self.durum_dizini = self.ev / ".local/state/bellek-servis"

    def kos(self, komut, **ek):
        return subprocess.run([sys.executable, "-m", "bellek_servis", komut], cwd=KOK, capture_output=True, text=True,
                              env={"HOME": str(self.ev), "PATH": f"{self.bin}:/usr/bin:/bin", "LANG": "C.UTF-8",
                                   "PYTHONDONTWRITEBYTECODE": "1", **ek}, timeout=60)

    def durum(self):
        return json.loads((self.durum_dizini / "durum.json").read_text(encoding="utf-8"))

    def test_telegram_yokken_tur_basarili_ve_kuyruk_bos(self):
        for _ in range(6):  # 4 turu aşan gönderim hatası birimi düşürürdü; kanal yokluğu düşürmez
            r = self.kos("tur")
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        d = self.durum()
        self.assertEqual(d["kuyruk"], [])
        self.assertNotIn("gonderim_hatasi", d)
        self.assertIn("indeks bozuk", self.kos("durum").stdout)
        cagrilar = (self.ev / "bellek.log").read_text(encoding="utf-8")
        self.assertNotIn("devret", cagrilar)  # yapay zekâ teşhisi kapalı
        self.assertNotIn("guncelleme", cagrilar)  # motor güncellemesi kapalı

    def test_eslesmemis_bot_kanal_sayilmaz_bozuk_durum_sayilir(self):
        from bellek_servis import eylem
        ayar = {"telegram_ayar": str(self.ev), "telegram_durum": str(self.ev / "d.json")}
        self.assertFalse(eylem.telegram_kurulu(ayar))
        (self.ev / "token").write_text("1:a", encoding="utf-8")
        self.assertFalse(eylem.telegram_kurulu(ayar))
        for metin, beklenen in (("{}", False), ('{"chat_id": null}', False), ('{"chat_id": 5}', True), ("bozuk", True)):
            (self.ev / "d.json").write_text(metin, encoding="utf-8")
            self.assertEqual(eylem.telegram_kurulu(ayar), beklenen, metin)

    def test_kur_ve_kaldir(self):
        birim = self.ev / ".config/systemd/user"
        self.assertEqual(self.kos("kur").returncode, 0)
        self.assertEqual({p.name for p in birim.iterdir()}, {"bellek-servis.service", "bellek-servis.timer"})
        self.assertNotIn("hata-bildir", (birim / "bellek-servis.service").read_text(encoding="utf-8"))
        self.assertEqual(self.kos("kaldir").returncode, 0)
        self.assertEqual(list(birim.iterdir()), [])
        log = (self.ev / "systemctl.log").read_text(encoding="utf-8")
        self.assertIn("--user enable --now bellek-servis.timer", log)
        self.assertIn("--user disable --now bellek-servis.timer", log)

    def test_kur_dusunce_cikis_kodu(self):
        self.assertEqual(self.kos("kur", SAHTE_ENABLE="1").returncode, 1)


if __name__ == "__main__":
    unittest.main()
