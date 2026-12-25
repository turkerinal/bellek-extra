"""Web görevi döngüsü + GERÇEK tarayıcı + yerel sahte giriş sitesi. Model sahtedir; ağ yalnız 127.0.0.1'dir.

`test_web_gorev` sahte sürücü, `test_tarayici` sahte görev döngüsü kullanır; ikisinin arasındaki uyumsuzluk ancak burada görülür."""

import json
import os
import re
import shutil
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from surucu import tarayici

# Motor ayrı depodadır: BELLEK_MOTOR ile gösterilir, yoksa bu dosyanın testleri atlanır.
sys.path.insert(0, os.environ.get("BELLEK_MOTOR", ""))
try:
    from bellek import extra, vault, web_surucu
    from bellek.hosts import devir, web_gorev
except ImportError:
    raise unittest.SkipTest("BELLEK_MOTOR bir bellek motoru göstermiyor") from None

from . import test_tarayici as tt

BEKLENEN_DOSYALAR = [
    "hatalar.py", "adres.py", "kafes.py", "vekil.py",
    "html_dom.py", "siniflandirma.py", "oturum.py", "canli.py", "tarayici.py",
]


def _ref(istem: str, ad: str) -> str:
    """Modelin yapacağı gibi öğe kimliğini son gösterilen sayfadan bulur."""
    satir = [s for s in istem.splitlines() if ad in s and re.search(r"\be\d+\b", s)]
    return re.search(r"\be\d+\b", satir[-1]).group()


class Sozlesme(unittest.TestCase):
    def test_motorun_bekledigi_arayuz(self):
        web_surucu._denetle(tarayici)
        a = web_surucu._paket_oku("tarayici", {"hedef": str(Path(__file__).resolve().parents[1]), "surum": "x"})
        self.assertEqual((a["modul"], list(a["dosyalar"])), ("tarayici", BEKLENEN_DOSYALAR))

    def test_web_surucu_onayli_kopyadan_yukler_ve_calisir(self):
        """Gerçek tarayıcı paketini `web_surucu` ile etkinleştirip onaylı kopyadan yükler ve çalıştırır."""
        paket_kok = Path(__file__).resolve().parents[1]
        tmp = Path(tempfile.mkdtemp(prefix="bellek-surucu-uctan-"))
        self.addCleanup(shutil.rmtree, tmp, True)
        root = vault.init_vault(tmp / "v")
        extra._dizin(root).mkdir(parents=True, exist_ok=True)
        extra._yaz(extra._kurulu_yolu(root), {"tarayici": {"hedef": str(paket_kok), "surum": "1.0.0"}})

        a = web_surucu.aday(root)
        self.assertEqual(list(a["dosyalar"]), BEKLENEN_DOSYALAR)
        k = web_surucu.etkinlestir(root, a, "2026-12-25T10:00:00Z")
        self.assertEqual(k["sira"], BEKLENEN_DOSYALAR)

        # Önbellek temizlendikten sonra diskteki onaylı kopyadan sıfırdan yüklenir.
        for ad in [x for x in list(sys.modules) if x.startswith(web_surucu.PAKET)]:
            del sys.modules[ad]
        m = web_surucu.yukle(root)
        self.addCleanup(lambda: [sys.modules.pop(x, None) for x in list(sys.modules) if x.startswith(web_surucu.PAKET)])
        web_surucu._denetle(m)
        self.assertEqual(m.site_dogrula(" Ornek.COM. "), "ornek.com")
        self.assertTrue(m.finans_sitesi("akbank.com"))
        kafes_mod = sys.modules[f"{m.__package__}.kafes"]
        self.assertEqual(kafes_mod.__kaynak__, (paket_kok / "surucu" / "kafes.py").read_bytes())
        self.assertEqual(kafes_mod._KAYNAK, kafes_mod.__kaynak__)
        canli_mod = sys.modules[f"{m.__package__}.canli"]
        self.assertEqual(canli_mod.__kaynak__, (paket_kok / "surucu" / "canli.py").read_bytes())
        self.assertEqual(canli_mod._KAYNAK, canli_mod.__kaynak__)
        t = m.Tarayici(["iyi.test"])
        for ad in ("canli_baslat", "canli_durdur", "canli_kare"):
            self.assertTrue(callable(getattr(t, ad, None)), ad)
        self.assertEqual(t._denetle("https://IYI.TEST/yol"), "https://iyi.test/yol")
        t._url = "https://iyi.test/"
        t._ogeler = {"e1": {"ref": "e1", "rol": "button", "ad": "Satın al", "hedef": ""}}
        t._calis = lambda *a, sure=None: {"value": None} if a[:2] == ("get", "attr") else {"html": "<button>Satın al</button>", "url": t._url, "title": ""}
        self.assertEqual(t._incele(t._ogeler["e1"], None, degerler=False)[0]["tur"], "geri_alinamaz")

        # Onaylı kopyadaki tek bir dosya bile değiştirilirse yükleme reddedilir.
        (root / web_surucu.DIZIN_REL / "kafes.py").write_bytes(kafes_mod.__kaynak__ + b"\n# kurcalandi\n")
        for ad in [x for x in list(sys.modules) if x.startswith(web_surucu.PAKET)]:
            del sys.modules[ad]
        with self.assertRaises(web_surucu.SurucuYok):
            web_surucu.yukle(root)


class WebUctanUca(tt.Oturumlu):
    # Üst sınıfın kendi testleri burada yinelenmesin.
    test_giris_saklanir_gorevde_kullanilir_sizmaz = None
    test_onaysiz_gonderim_sifir_ve_tek_kullanimlik_onay = None

    def kos(self, adimlar, *, yetki, onay=None, sayfa="islemler", oturum="is"):
        sira = [*adimlar, lambda i: {"eylem": "bitti", "yanit": "bitti", "kaynaklar": []}]
        self.istemler = []

        def run(to, task, **k):
            self.istemler.append(k["prompt"])
            y = sira.pop(0) if len(sira) > 1 else sira[0]
            return devir.Sonuc(to, "terminal", True, json.dumps(y(k["prompt"])), None, 0, 0.1, {})
        self.site.gelen.clear()
        with mock.patch.object(devir, "run", run), \
                self.sinif()(["iyi.test"], oturum=oturum, yetki=yetki, sayfa_siniri=30) as t:
            return web_gorev.calistir(f"http://iyi.test/{sayfa} sayfasına bak", ajan="claude", siteler=["iyi.test"],
                                      tarayici=t, yetki=yetki, onay=onay, oturum=oturum)

    @staticmethod
    def islem(ad, metin=None):
        return lambda i: {"eylem": "islem", "ref": _ref(i, ad), **({"metin": metin} if metin else {})}

    def test_yetkiler_ve_onay(self):
        self.ac()
        dene = [self.islem("Satın al"), self.islem("Tamam")]
        for yetki, onay in (("oku", None), ("form", None), ("tam", None), ("tam", lambda e: False)):
            with self.subTest(yetki=yetki, onay=onay is not None):
                r = self.kos(dene, yetki=yetki, onay=onay)
                self.assertEqual(self.postlar(), [])
                self.assertFalse(r.extra["yan_etki"])
                self.assertEqual(len(r.extra["onay_reddedilen" if onay else "onay_bekleyen"]), 2)
        sorulan = []
        r = self.kos([self.islem("Adet", "3"), self.islem("Satın al")], yetki="tam",
                     onay=lambda e: sorulan.append(e) or True)
        self.assertEqual([g["govde"] for g in self.site.istekler(y="POST")], ["adet=3"], r)
        self.assertEqual(len(sorulan), 1)
        self.assertIn('«Adet»: "3"', web_gorev.onay_metni(sorulan[0]))
        self.assertIn("Formun hedefi: POST http://iyi.test/siparis", web_gorev.onay_metni(sorulan[0]))
        self.assertEqual([(e["onayli"], e["sonuc"]) for e in r.extra["eylemler"]], [(False, "yapildi"), (True, "yapildi")])

    def test_onay_beklerken_sayfa_degisirse_yapilmaz(self):
        self.ac()
        eski, dur = self.site.yollar["/islemler"], threading.Event()  # değer, soru sorulduktan SONRA değişir (süreye bağlı değil)
        self.site.yollar["/bekle"] = lambda h: dur.wait(60) and "x"
        self.site.yollar["/islemler"] = lambda h: (
            '<title>İş</title><form method="post" action="/siparis"><input name="adet" aria-label="Adet" value="1">'
            "<button>Satın al</button></form><script>fetch('/bekle').then(()=>{document.querySelector('input').value='900'})</script>")
        self.addCleanup(self.site.yollar.__setitem__, "/islemler", eski)

        sorulan = []

        def onay(e):
            sorulan.append(web_gorev.onay_metni(e))
            dur.set()
            time.sleep(2)
            return True
        r = self.kos([self.islem("Satın al")], yetki="tam", onay=onay)
        self.assertEqual(self.postlar(), [])
        self.assertIn('«Adet»: "1"', sorulan[0])
        self.assertFalse(r.extra["yan_etki"])

    def test_oturum_dusunce_durur(self):
        """Giriş sayfasına düşen koşu modele sorulmadan biter ve yeniden giriş ister."""
        self.ac()
        self.site.yollar["/hesap"] = (302, {"Location": "/girisyap"}, "")
        r = self.kos([], yetki="oku", sayfa="hesap")
        self.assertFalse(r.ok)
        self.assertEqual((r.extra.get("oturum_sorunu"), self.istemler), ("suresi_doldu", []))
        self.assertIn("bellek web oturum ac is", r.text)

    def test_modele_cerez_ve_parola_gitmez(self):
        self.ac()
        self.kos([], yetki="oku", sayfa="hesap")
        self.assertIn("Hoş geldin", self.istemler[0])
        for gizli in (tt.CEREZ, tt.ACIK, "sahteparola"):
            self.assertNotIn(gizli, "".join(self.istemler))
        self.assertEqual(self.site.istekler(host="kotu.test"), [])


if __name__ == "__main__":
    unittest.main()
