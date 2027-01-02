"""bellek-extra katalog ve gizlilik testleri (yalnız Python standart kütüphanesi).

Çalıştırma (depo kökünden):  python3 -m unittest discover -s tests -q
"""

import hashlib
import json
import re
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
KATALOG = ROOT / "katalog.json"
PAKETLER = ROOT / "paketler"

PAKET_ANAHTARLARI = {
    "ad": str,
    "surum": str,
    "yol": str,
    "ozet": dict,
    "aciklama": dict,
    "anahtarlar": list,
    "gerekenler": list,
    "kurulum": str,
}

# Örnek ve github noreply adresleri dışındaki e-posta adresleri yasak.
EPOSTA = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
EPOSTA_IZINLI = re.compile(r"@users\.noreply\.github\.com$|@example\.com$|@example\.org$")
EV_YOLU = re.compile(r"(?<![A-Za-z0-9_.-])/(?:home|Users)/[^/\s\"'`]+")

METIN_UZANTILARI = {
    ".md", ".json", ".js", ".mjs", ".cjs", ".ts", ".py", ".txt", ".yml", ".yaml",
    ".toml", ".sh", ".html", ".css", ".gitignore", "",
}


def katalog_oku():
    with KATALOG.open(encoding="utf-8") as f:
        return json.load(f)


def izlenen_dosyalar():
    """git ls-files çıktısı; git yoksa tüm dosyalar."""
    try:
        out = subprocess.run(
            ["git", "ls-files", "-z"], cwd=ROOT, capture_output=True, check=True
        ).stdout.decode("utf-8")
        return [ROOT / p for p in out.split("\x00") if p]
    except (OSError, subprocess.CalledProcessError):
        return [p for p in ROOT.rglob("*") if p.is_file() and ".git" not in p.parts]


class KatalogTestleri(unittest.TestCase):
    def test_kademe_motor_gereksinimi(self):
        bot = next(p for p in self.katalog["paketler"] if p["ad"] == "telegram-yonlendirici")
        self.assertEqual([g for g in bot["gerekenler"] if "/kademe" in g],
                         ["bellek >= 0.148.0 (optional, /kademe)"])

    @classmethod
    def setUpClass(cls):
        cls.katalog = katalog_oku()
        cls.paketler = cls.katalog["paketler"]

    def test_surum_bir(self):
        self.assertEqual(self.katalog["surum"], 1)
        self.assertIsInstance(self.katalog["depo"], str)
        self.assertTrue(self.katalog["depo"].startswith("https://"))
        self.assertIsInstance(self.paketler, list)
        self.assertTrue(self.paketler)

    def test_paket_anahtarlari_ve_tipleri(self):
        for paket in self.paketler:
            ad = paket.get("ad", "<?>")
            self.assertEqual(set(paket), set(PAKET_ANAHTARLARI), f"{ad}: anahtar kümesi")
            for anahtar, tip in PAKET_ANAHTARLARI.items():
                self.assertIsInstance(paket[anahtar], tip, f"{ad}: {anahtar} tipi")

    def test_ad_bicimi_ve_benzersizligi(self):
        adlar = [p["ad"] for p in self.paketler]
        self.assertEqual(len(adlar), len(set(adlar)), "ad benzersiz olmalı")
        for ad in adlar:
            self.assertRegex(ad, r"^[a-z0-9][a-z0-9-]*$")

    def test_yol_ve_klasor(self):
        for paket in self.paketler:
            beklenen = "paketler/" + paket["ad"]
            self.assertEqual(paket["yol"], beklenen)
            self.assertTrue((ROOT / beklenen).is_dir(), f"{beklenen} yok")

    def test_surum_package_json_ile_ayni(self):
        for paket in self.paketler:
            pkg = ROOT / paket["yol"] / "package.json"
            if pkg.is_file():
                with pkg.open(encoding="utf-8") as f:
                    self.assertEqual(paket["surum"], json.load(f)["version"], paket["ad"])

    def test_kurulum_dosyasi_paket_icinde(self):
        for paket in self.paketler:
            hedef = ROOT / paket["yol"] / paket["kurulum"]
            self.assertTrue(hedef.is_file(), f"{paket['ad']}: {paket['kurulum']} yok")
            self.assertTrue(
                hedef.resolve().is_relative_to((ROOT / paket["yol"]).resolve()),
                f"{paket['ad']}: kurulum dosyası paket klasöründe olmalı",
            )

    def test_ozet_ve_aciklama_iki_dilli(self):
        for paket in self.paketler:
            for alan in ("ozet", "aciklama"):
                for dil in ("tr", "en"):
                    deger = paket[alan].get(dil)
                    self.assertIsInstance(deger, str, f"{paket['ad']}: {alan}.{dil}")
                    self.assertTrue(deger.strip(), f"{paket['ad']}: {alan}.{dil} boş")

    def test_anahtarlar(self):
        for paket in self.paketler:
            anahtarlar = paket["anahtarlar"]
            self.assertTrue(anahtarlar, f"{paket['ad']}: anahtarlar boş")
            for anahtar in anahtarlar:
                self.assertIsInstance(anahtar, str)
                self.assertEqual(anahtar, anahtar.lower(), f"{paket['ad']}: {anahtar} küçük harf değil")
                self.assertTrue(anahtar.isascii(), f"{paket['ad']}: {anahtar} ASCII değil")
                self.assertTrue(anahtar.strip() == anahtar and anahtar, "boşluk/boş anahtar")

    def test_gerekenler(self):
        for paket in self.paketler:
            self.assertTrue(paket["gerekenler"], f"{paket['ad']}: gerekenler boş")
            for g in paket["gerekenler"]:
                self.assertIsInstance(g, str)
                self.assertTrue(g.strip())

    def test_her_klasor_katalokta(self):
        if not PAKETLER.is_dir():
            self.skipTest("paketler/ yok")
        listed = {p["yol"] for p in self.paketler}
        for klasor in sorted(p for p in PAKETLER.iterdir() if p.is_dir()):
            self.assertIn(f"paketler/{klasor.name}", listed, f"{klasor.name} katalogda yok")


class GizlilikTestleri(unittest.TestCase):
    def test_inceleme_kayitlari_birebir_ve_gerekceli(self):
        """Yayın kapısının okuduğu kayıtlar: her biri var olan bir satırı (ya da dosya yolunu) adediyle gösterir."""
        kayitlar = json.loads((ROOT / ".gizlilik-incelenen.json").read_text(encoding="utf-8"))
        yollar = {str(y.relative_to(ROOT)) for y in izlenen_dosyalar()}
        for k in kayitlar:
            with self.subTest(yol=k["yol"], satir=k["satir_sha256"][:12]):
                self.assertEqual(set(k), {"yol", "satir_sha256", "terim_sha256", "adet", "neden"})
                self.assertIn(k["yol"], yollar)
                self.assertGreaterEqual(len(k["neden"].strip()), 10)
                satirlar = [k["yol"], *(ROOT / k["yol"]).read_text(encoding="utf-8").splitlines()]
                ozetler = [hashlib.sha256(s.encode("utf-8")).hexdigest() for s in satirlar]
                self.assertEqual(ozetler.count(k["satir_sha256"]), k["adet"])

    def _metin_dosyalari(self):
        for yol in izlenen_dosyalar():
            if not yol.is_file():
                continue
            if yol.suffix.lower() not in METIN_UZANTILARI and yol.name != ".gitignore":
                continue
            try:
                yield yol, yol.read_text(encoding="utf-8")
            except (UnicodeDecodeError, OSError):
                continue

    def test_ev_yolu_yok(self):
        sorunlar = []
        for yol, metin in self._metin_dosyalari():
            for eslesme in EV_YOLU.finditer(metin):
                sorunlar.append(f"{yol.relative_to(ROOT)}: {eslesme.group(0)}")
        self.assertEqual(sorunlar, [], "Kişisel ev yolu bulundu: " + "; ".join(sorunlar))

    def test_eposta_yok(self):
        sorunlar = []
        for yol, metin in self._metin_dosyalari():
            for eslesme in EPOSTA.finditer(metin):
                adres = eslesme.group(0)
                if EPOSTA_IZINLI.search(adres):
                    continue
                sorunlar.append(f"{yol.relative_to(ROOT)}: {adres}")
        self.assertEqual(sorunlar, [], "E-posta adresi bulundu: " + "; ".join(sorunlar))


if __name__ == "__main__":
    unittest.main()
