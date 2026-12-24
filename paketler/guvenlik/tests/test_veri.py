"""Veri ve hesap katmanı + uzak varlık keşfi + oneri --uygula testleri."""

import contextlib
import io
import json
import os
import stat
import unittest
from pathlib import Path

from yardim import Temel

from guvenlik import cli, katalog, varlik, veri


def calistir(argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        kod = cli.ana(argv)
    return kod, out.getvalue(), err.getvalue()


class VeriKatmani(Temel):
    def _ev(self):
        ev = self.ev / "ev"
        ev.mkdir()
        return ev

    def test_ssh_izin_ve_parolasiz_anahtar(self):
        ev = self._ev()
        ssh = ev / ".ssh"
        ssh.mkdir(mode=0o700)
        os.chmod(ssh, 0o700)
        anahtar = ssh / "id_ed25519"
        anahtar.write_text("x", encoding="utf-8")
        os.chmod(anahtar, 0o644)
        # parolasız anahtar denetimi sahte ssh-keygen ile
        self.betik("ssh-keygen", 'import sys\nprint("ssh-ed25519 AAAA")\n', klasor=self.ev / "bin")
        self.path_ekle(self.ev / "bin")
        b = veri.ssh_izin_bulgulari(ev)
        kurallar = {x["kural"] for x in b}
        self.assertIn("veri-ozel-anahtar-izni", kurallar)
        self.assertIn("veri-ozel-anahtar-parolasiz", kurallar)
        for x in b:
            self.assertEqual(x["oneri"], "")

    def test_temiz_ssh_bulgu_yok(self):
        ev = self._ev()
        ssh = ev / ".ssh"
        ssh.mkdir()
        os.chmod(ssh, 0o700)
        anahtar = ssh / "id_ed25519"
        anahtar.write_text("x", encoding="utf-8")
        os.chmod(anahtar, 0o600)
        self.assertEqual(veri.ssh_izin_bulgulari(ev), [])

    def test_authorized_keys_dunya_yazilamaz_degil(self):
        ev = self._ev()
        ssh = ev / ".ssh"
        ssh.mkdir()
        os.chmod(ssh, 0o700)
        ak = ssh / "authorized_keys"
        ak.write_text("ssh-ed25519 AAAA\n", encoding="utf-8")
        os.chmod(ak, 0o666)
        k = {x["kural"] for x in veri.ssh_izin_bulgulari(ev)}
        self.assertIn("veri-authorized-keys-yazilabilir", k)

    def test_kimlik_dosyalari(self):
        ev = self._ev()
        (ev / ".git-credentials").write_text("https://kullanici-parola-ornek\n", encoding="utf-8")
        os.chmod(ev / ".git-credentials", 0o644)
        (ev / ".aws").mkdir()
        (ev / ".aws" / "credentials").write_text("diuzmetin", encoding="utf-8")
        (ev / ".netrc").write_text("", encoding="utf-8")
        b = veri.kimlik_dosyasi_bulgulari(ev)
        kurallar = {x["kural"] for x in b}
        self.assertIn("hesap-git-credentials", kurallar)
        self.assertIn("hesap-aws-credentials", kurallar)
        self.assertNotIn("hesap-netrc", kurallar)  # boş .netrc bulgu değil
        # sır değeri kanıtta/raporda yok
        metin = json.dumps(b, ensure_ascii=False)
        self.assertNotIn("diuzmetin", metin)

    def test_gecmis_sir_degeri_yazilmaz(self):
        ev = self._ev()
        sahte_token = "uzunbirdeger123"
        (ev / ".bash_history").write_text("parola=" + sahte_token + "\n", encoding="utf-8")
        b = veri.gecmis_bulgulari(ev)
        self.assertEqual(len(b), 1)
        self.assertEqual(b[0]["kural"], "hesap-gecmis-sir")
        self.assertIn("hesap-", b[0]["kural"])
        metin = json.dumps(b, ensure_ascii=False)
        self.assertNotIn(sahte_token, metin)
        self.assertIn(":1", b[0]["konum"])

    def test_denetle_ve_cli(self):
        ev = self._ev()
        (ev / ".git-credentials").write_text("https://kullanici-parola-ornek\n", encoding="utf-8")
        os.chmod(ev / ".git-credentials", 0o600)
        bilgi = veri.denetle(ev=ev)
        from guvenlik import kosu
        liste = kosu.bulgular_oku(Path(bilgi["dizin"]))
        self.assertTrue(any(b["kural"] == "hesap-git-credentials" for b in liste))
        # CLI varsayılan ev dizinini kullanır ama GUVENLIK_EV altında koşu yazar (gerçek eve yazmaz)
        kod, out, _ = calistir(["veri", "--json"])
        self.assertEqual(kod, 0)
        self.assertIn('"bulgular"', out)


class VarlikKesfi(Temel):
    def test_adaylar_ve_haricler(self):
        ev = self.ev / "ev"
        (ev / ".ssh").mkdir(parents=True)
        (ev / ".ssh" / "known_hosts").write_text(
            "vps.ornek.com ssh-ed25519 AAAA\n"
            "github.com ssh-ed25519 AAAA\n"
            "192.168.1.5 ssh-ed25519 AAAA\n"
            "10.0.0.2 ssh-ed25519 AAAA\n"
            "sunucu.ornek.net,[sunucu.ornek.net]:2222 ssh-ed25519 AAAA\n"
            "router.local ssh-ed25519 AAAA\n", encoding="utf-8")
        (ev / ".ssh" / "config").write_text(
            "Host web\n  HostName web.ornek.org\n  User root\nHost *\n  ServerAliveInterval 30\n", encoding="utf-8")
        proje = ev / "proje"
        (proje / ".git").mkdir(parents=True)
        (proje / ".git" / "config").write_text(
            '[remote "origin"]\n\turl = https://git.ornek.com/ben/proje.git\n'
            '[remote "x"]\n\turl = https://github.com/ben/x.git\n', encoding="utf-8")
        v = varlik.kesfet([str(proje)], ev=ev)
        adlar = {a["deger"] for a in v["adaylar"]}
        self.assertIn("vps.ornek.com", adlar)
        self.assertIn("sunucu.ornek.net", adlar)
        self.assertIn("web.ornek.org", adlar)
        self.assertIn("git.ornek.com", adlar)
        self.assertNotIn("github.com", adlar)
        self.assertNotIn("192.168.0.1", adlar)
        self.assertNotIn("192.168.1.5", adlar)
        self.assertNotIn("10.0.0.2", adlar)
        self.assertNotIn("router.local", adlar)
        # ağa çıkmaz, kapsama eklemez
        self.assertFalse((self.ev / "ayar" / "kapsam.json").exists())

    def test_cli_varlik(self):
        kod, out, _ = calistir(["varlik", "kesfet", "--json"])
        self.assertEqual(kod, 0)
        veri_ = json.loads(out)
        self.assertIn("adaylar", veri_)


class OneriUygula(Temel):
    def test_veri_uygula(self):
        kod, out, _ = calistir(["oneri", "veri ve hesap katmanı parola anahtar", "--uygula"])
        self.assertEqual(kod, 0, out)
        self.assertIn("veri", out)

    def test_gecmis_uygula_hedef_ister(self):
        kod, _, err = calistir(["oneri", "açık portları tara", "--uygula"])
        self.assertEqual(kod, 2)
        self.assertIn("hedef gerekli", err)

    def test_ret_uygulanmaz(self):
        kod, out, _ = calistir(["oneri", "wifi şifre kır", "--uygula"])
        self.assertEqual(kod, 2)
        self.assertIn("ret:", out)

    def test_katalog_yeni_girisler(self):
        idler = {k["id"] for k in katalog.KATALOG}
        self.assertIn("veri", idler)
        self.assertIn("varlik", idler)
        self.assertIn("veri", [k["id"] for k in katalog.oneri("ev klasöründe ssh anahtar izinleri")["oneriler"]])


if __name__ == "__main__":
    unittest.main()
