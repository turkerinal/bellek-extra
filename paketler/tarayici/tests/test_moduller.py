"""Modül sınırları: döngüsel import yok, yükleme sırası doğru, kafes tek başına `-I -S` ile çalışır, onaylı bayt yükleyici çalışır."""

import ast
import json
import subprocess
import sys
import types
import unittest
from pathlib import Path

PAKET_KOK = Path(__file__).resolve().parents[1]
SURUCU_DIZIN = PAKET_KOK / "surucu"
TANIM_YOLU = PAKET_KOK / "bellek-surucu.json"


def _kardes_bagimliliklari(yol: Path, kardesler: set[str]) -> tuple[set[str], list[str]]:
    """Dosyadaki (geç import'lar dahil) tüm kardeş modül bağımlılıklarını ve yasak mutlak `surucu` importlarını bulur."""
    agac = ast.parse(yol.read_text(encoding="utf-8"), filename=str(yol))
    baglar: set[str] = set()
    mutlak_hatalar: list[str] = []
    for dugum in ast.walk(agac):
        if isinstance(dugum, ast.Import):
            for a in dugum.names:
                kok = a.name.split(".")[0]
                if kok == "surucu" or kok in kardesler:
                    mutlak_hatalar.append(f"{yol.name}:{dugum.lineno}: import {a.name}")
        elif isinstance(dugum, ast.ImportFrom):
            if dugum.level == 0:
                if dugum.module and (dugum.module == "surucu" or dugum.module.startswith("surucu.") or dugum.module in kardesler):
                    mutlak_hatalar.append(f"{yol.name}:{dugum.lineno}: from {dugum.module} import ...")
            else:
                if dugum.module:
                    baglar.add(dugum.module.split(".")[0])
                else:
                    for a in dugum.names:
                        baglar.add(a.name)
    return baglar, mutlak_hatalar


class ModullerTesti(unittest.TestCase):
    def test_dongusel_import_yok_ve_yukleme_sirasi_uygun(self):
        tanim = json.loads(TANIM_YOLU.read_text(encoding="utf-8"))
        sira = tanim["dosyalar"]
        disk = sorted(p.name for p in SURUCU_DIZIN.glob("*.py"))
        self.assertEqual(sorted(sira), disk, "bellek-surucu.json dosyalar listesi surucu/*.py ile birebir eşleşmeli")
        self.assertNotIn("tarayici_vekil.py", disk, "tarayici_vekil uyumluluk sarmalayıcısı kalmamalı")

        moduller = [x[:-3] for x in sira]
        konum = {ad: i for i, ad in enumerate(moduller)}
        kardesler = set(moduller)
        graf: dict[str, set[str]] = {}

        for ad in moduller:
            baglar, mutlak = _kardes_bagimliliklari(SURUCU_DIZIN / f"{ad}.py", kardesler)
            self.assertEqual(mutlak, [], f"sürücü içi mutlak import yasak: {mutlak}")
            self.assertLessEqual(baglar, kardesler, f"{ad}.py bilinmeyen göreli import içeriyor: {baglar - kardesler}")
            graf[ad] = baglar
            # Yükleme sırası: her bağımlı olduğu modül listede kendinden ÖNCE gelmeli (bu aynı zamanda döngüsüzlüğü kanıtlar).
            for hedef in baglar:
                self.assertLess(konum[hedef], konum[ad],
                                f"{ad}.py -> {hedef}.py yükleme sırasına aykırı ({konum[hedef]} >= {konum[ad]})")

        # Kafes ve canlı akış pompası hiçbir sürücü modülünü import edemez (`-I -S` ile tek başına çalışırlar).
        self.assertEqual(graf["kafes"], set(), f"kafes.py kardeş modül import edemez: {graf['kafes']}")
        self.assertEqual(graf["canli"], set(), f"canli.py kardeş modül import edemez: {graf['canli']}")

        # DFS ile ek döngü denetimi (topolojik sıraya ek bağımsız doğrulama).
        durum: dict[str, int] = {}

        def gez(u: str) -> None:
            durum[u] = 1
            for v in graf[u]:
                self.assertNotEqual(durum.get(v), 1, f"döngüsel bağımlılık: {u} -> {v}")
                if durum.get(v, 0) == 0:
                    gez(v)
            durum[u] = 2

        for ad in moduller:
            if durum.get(ad, 0) == 0:
                gez(ad)

    def test_kafes_ve_canli_tek_basina_I_ile_calisir(self):
        for ad in ("kafes.py", "canli.py"):
            kaynak = (SURUCU_DIZIN / ad).read_bytes()
            r = subprocess.run([sys.executable, "-I", "-S", "-"], input=kaynak, capture_output=True, timeout=15)
            self.assertEqual(r.returncode, 0, f"{ad}: {r.stderr.decode('utf-8', 'replace')}")
            self.assertEqual(r.stderr, b"", ad)

    def test_onayli_baytlardan_sira_ile_yukleme_ve_gec_import(self):
        """`web_surucu` ile aynı yükleme modeli: boş `__path__`, yalnız onaylı baytlar, topolojik sıra."""
        tanim = json.loads(TANIM_YOLU.read_text(encoding="utf-8"))
        ad = "bellek_web_surucu_test_sanal"
        paket = types.ModuleType(ad)
        paket.__path__ = []
        sys.modules[ad] = paket
        self.addCleanup(lambda: [sys.modules.pop(k, None) for k in list(sys.modules) if k == ad or k.startswith(ad + ".")])

        veri = {x: (SURUCU_DIZIN / x).read_bytes() for x in tanim["dosyalar"]}
        for x in tanim["dosyalar"]:
            alt = types.ModuleType(f"{ad}.{x[:-3]}")
            alt.__file__, alt.__package__, alt.__kaynak__ = f"/sanal/{x}", ad, veri[x]
            sys.modules[alt.__name__] = alt
            exec(compile(veri[x], alt.__file__, "exec", dont_inherit=True), alt.__dict__)
            setattr(paket, x[:-3], alt)

        m = sys.modules[f"{ad}.{tanim['modul']}"]
        k = sys.modules[f"{ad}.kafes"]
        c = sys.modules[f"{ad}.canli"]
        self.assertEqual(k._KAYNAK, veri["kafes.py"])
        self.assertEqual(c._KAYNAK, veri["canli.py"])
        self.assertEqual(m.site_dogrula(" Ornek.COM. "), "ornek.com")
        self.assertTrue(m.finans_sitesi("akbank.com"))
        t = m.Tarayici(["ornek.com"])
        self.assertEqual(t._denetle("https://Ornek.COM/a"), "https://ornek.com/a")
        t._url = "https://ornek.com/"
        t._ogeler = {"e1": {"ref": "e1", "rol": "button", "ad": "Satın al", "hedef": ""}}
        t._calis = lambda *a, sure=None: {"value": None} if a[:2] == ("get", "attr") else {"html": "<button>Satın al</button>", "url": t._url, "title": ""}
        self.assertEqual(t._incele(t._ogeler["e1"], None, degerler=False)[0]["tur"], "geri_alinamaz")


if __name__ == "__main__":
    unittest.main()
