"""Operasyon: katmanlama, plan, yalnız açık bulgular, adım hatasında devam, CLI."""

import contextlib
import io
import json
from pathlib import Path

from yardim import Temel

from guvenlik import ayar, bulgu, cli, kosu, operasyon


def calistir(argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        kod = cli.ana(argv)
    return kod, out.getvalue(), err.getvalue()


def _bulgu(arac, tur, kural, baslik, ciddiyet="orta", konum="x"):
    return bulgu.yeni(arac, tur, ciddiyet, baslik, konum, "operasyon", kural=kural)


class Katmanlama(Temel):
    def test_katmanlar(self):
        self.assertEqual(operasyon.katman(_bulgu("gitleaks", "sir", "generic-api-key", "sır")), "veri")
        self.assertEqual(operasyon.katman(_bulgu("yerlesik", "yapilandirma", "veri-ssh-dizin-izni", "izin")), "veri")
        self.assertEqual(operasyon.katman(_bulgu("yerlesik", "sir", "hesap-gecmis-sir", "sır")), "hesap")
        self.assertEqual(operasyon.katman(_bulgu("bandit", "sast", "B602", "shell")), "hesap")
        self.assertEqual(operasyon.katman(_bulgu("yerlesik", "yapilandirma", "usb-android-adb-tcp", "tcp")), "hesap")
        self.assertEqual(operasyon.katman(_bulgu("yerlesik", "yapilandirma", "usb-android-eski-yama", "yama")), "cihaz")
        self.assertEqual(operasyon.katman(_bulgu("nmap", "ag", "redis", "redis")), "servis")
        self.assertEqual(operasyon.katman(_bulgu("zayif", "ag", "rtsp", "rtsp")), "ag")
        self.assertEqual(operasyon.katman(_bulgu("zayif", "ag", "upnp", "upnp")), "modem")
        self.assertEqual(operasyon.katman(_bulgu("yerlesik", "yapilandirma", "duvar-varsayilan", "duvar")), "modem")
        self.assertEqual(operasyon.katman(_bulgu("yerlesik", "web", "header", "başlık")), "cihaz")

    def test_plan_yalniz_verilen_hedefler(self):
        p = operasyon.plan(["/tmp/a", "b"], False)
        self.assertEqual([x["ad"] for x in p], ["veri", "yerel", "usb", "kod", "kod"])
        self.assertEqual(Path(p[3]["hedef"]).name, "a")
        p = operasyon.plan(None, True, ["https://ornek.example/"])
        self.assertIn("ev", [x["ad"] for x in p])
        self.assertIn("web", [x["ad"] for x in p])

    def test_rapor_dosyalari_ve_katmanlar(self):
        kok = self.ev
        a1 = operasyon.baslat(["x"], False, calistir=lambda ad, hedef: {"ad": _sahte_kosu(kok, ad, [
            _bulgu("gitleaks", "sir", "generic-api-key", "anahtar"),
            _bulgu("nmap", "ag", "redis", "redis açık", ciddiyet="yuksek"),
        ]), "hatalar": []})
        r = Path(a1["rapor"])
        self.assertTrue(r.is_file())
        metin = r.read_text(encoding="utf-8")
        self.assertIn("1. Veriler ve yedekler", metin)
        self.assertIn("4. Açık servisler", metin)
        self.assertIn("Erişim zinciri", metin)
        self.assertNotIn("Ne yapmalı", metin)
        # düzeltme/öneri alanı bulgudan kırpılmış olmalı: rapor yalnız bulgu
        self.assertIn("anahtar", metin)
        self.assertTrue((Path(a1["dizin"]) / "plan.json").is_file())
        plan = json.loads((Path(a1["dizin"]) / "plan.json").read_text(encoding="utf-8"))
        self.assertEqual([x["ad"] for x in plan["adimlar"]], ["veri", "yerel", "usb", "kod"])
        self.assertEqual(a1["ek"]["katman_sayilari"]["veri"], 1)
        self.assertEqual(a1["ek"]["katman_sayilari"]["servis"], 1)

    def test_adim_hatasi_operasyonu_durdurmaz(self):
        def sahte(ad, hedef):
            if ad == "usb":
                raise RuntimeError("patladı")
            return {"ad": _sahte_kosu(self.ev, ad, []), "hatalar": []}
        s = operasyon.baslat(None, False, calistir=sahte)
        durum = {a["ad"]: a["durum"] for a in s["ek"]["adimlar"]}
        self.assertEqual(durum["usb"], "hata")
        self.assertEqual(durum["yerel"], "tamam")
        self.assertIn("patladı", Path(s["rapor"]).read_text(encoding="utf-8"))

    def test_duzeltilmis_bulgu_rapora_girmez(self):
        b = _bulgu("nmap", "ag", "redis", "redis", ciddiyet="yuksek")
        r = operasyon.rapor_md([{**b, "durum": "duzeltildi"}], [])
        self.assertNotIn(b["id"], r)
        self.assertIn("Açık bulgu çıkmadı", r)

    def test_cli_operasyon(self):
        kod, out, _ = calistir(["operasyon", "baslat", "--json"])
        self.assertEqual(kod, 0)
        veri = json.loads(out)
        self.assertIn("adimlar", veri["ek"])
        self.assertTrue(Path(veri["rapor"]).is_file())
        self.assertIn("operasyon-rapor.md", out)


def _sahte_kosu(kok: Path, ad: str, liste: list[dict]) -> str:
    """Geçici kökte adımın koşusunu kurar ve adını döner."""
    from guvenlik import kosu as k_mod
    k = k_mod.Kosu(ad if ad in ("yerel", "usb") else "kod", ad, [ad])
    bilgi = k.bitir(liste)
    return bilgi["ad"]
