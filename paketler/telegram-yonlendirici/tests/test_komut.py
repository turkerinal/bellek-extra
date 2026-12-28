"""Yanıtın sonundaki komutu Telegram'dan çalıştırma (OpenChamber'daki Çalıştır düğmesinin karşılığı)."""

import tempfile
import time
import unittest
from pathlib import Path

from test_denetim import Ortam
from test_yonlendirici import SahteOC

from yonlendirici.bot import komut_calistir, son_komut


class SonKomutTest(unittest.TestCase):
    def test_sondaki_bash_blogu(self):
        self.assertEqual(son_komut("Push sizde.\n\n```bash\ngit push origin main\n```\n"), "git push origin main")
        self.assertEqual(son_komut("x\n```sh\na && b\nc\n```"), "a && b\nc")

    def test_ortadaki_ya_da_baska_dildeki_blok_sayilmaz(self):
        self.assertIsNone(son_komut("```bash\nls\n```\n\nSonra şunu düşünün."))
        self.assertIsNone(son_komut("Örnek:\n```python\nprint(1)\n```"))
        self.assertIsNone(son_komut("```bash\n\n```"))
        self.assertIsNone(son_komut("düz metin"))


class KomutCalistirTest(unittest.TestCase):
    def test_klasorde_calisir_cikti_ve_kod_doner(self):
        with tempfile.TemporaryDirectory() as t:
            kod, cikti = komut_calistir("pwd; echo hata >&2; exit 3", t, 10)
        self.assertEqual(kod, 3)
        self.assertIn(str(Path(t).resolve()), cikti)
        self.assertIn("hata", cikti)

    def test_zaman_asimi(self):
        kod, cikti = komut_calistir("sleep 5", "/", 0.3)
        self.assertIsNone(kod)
        self.assertIn("zaman aşımı", cikti)

    def test_girdi_beklemez(self):
        kod, _ = komut_calistir("read x; echo [$x]", "/", 5)
        self.assertEqual(kod, 0)


class DugmeTest(Ortam):
    oc_sinifi = SahteOC

    def setUp(self):
        super().setUp()
        self.ayar["komut_dogrudan_calistir"] = True  # bu sınıf eski doğrudan çalıştırma yolunu sınar
        self.calisan = []
        self.bot.komut_calistir = lambda komut, dizin, sure, **k: (self.calisan.append((komut, dizin)), (0, "Everything up-to-date"))[1]
        self.cevaplar = []
        self.tg.cevapla = lambda cid, metin=None: self.cevaplar.append(metin)
        self.tg.dugme_kaldir = lambda chat, mid: self.kaldirilan.append(mid)
        self.kaldirilan = []
        self.proje = Path(self.tmp.name) / "proje"
        self.proje.mkdir()
        self.oc.oturum("ses_cat")["location"] = {"directory": str(self.proje)}

    def yanit_al(self, cevap):
        kayit = {"sid": "ses_cat", "mesaj_id": "m1", "metin": "x", "mid": 5, "durum_mid": None,
                 "gonderim_ms": 0, "basla": time.time()}
        self.assertTrue(self.bot._yanit_teslim(kayit, cevap, "succeeded", "a1"))
        return self.tg.giden[-1]

    def bas(self, dugme_mesaji, secim):
        veri = next(d["callback_data"] for satir in dugme_mesaji["dugmeler"] for d in satir
                    if d["callback_data"].endswith("|" + secim))
        self.bot.geri_cagri({"id": "c", "data": veri, "from": {"id": 7},
                             "message": {"message_id": dugme_mesaji["id"], "chat": {"id": 42}}})
        son = time.time() + 5  # komut iş parçacığı yeni izleyici başlatır: hepsi bitene kadar bekle
        while time.time() < son and any(t.is_alive() for t in self.bot.izleyiciler):
            for t in list(self.bot.izleyiciler):
                t.join(0.1)

    def test_komutla_biten_yanitta_calistir_dugmesi(self):
        m = self.yanit_al("Push sizde.\n\n```bash\ngit push origin main\n```")
        self.assertIn("git push origin main", m["metin"])
        self.assertTrue(m["dugmeler"] and "Çalıştır" in m["dugmeler"][0][0]["text"])

    def test_komutsuz_yanitta_dugme_yok(self):
        self.assertFalse(self.yanit_al("Tamam, bitti.")["dugmeler"])

    def test_calistir_ciktiyi_gosterir_ve_oturuma_gonderir(self):
        m = self.yanit_al("Push sizde.\n\n```bash\ngit push origin main\n```")
        self.assertIn("(proje)", m["dugmeler"][0][0]["text"])
        self.bas(m, "r")
        self.assertEqual(self.calisan, [("git push origin main", str(self.proje))])
        self.assertTrue(any("Everything up-to-date" in g["metin"] and "çıkış kodu 0" in g["metin"]
                            for g in self.tg.giden), self.tg.giden)
        self.assertEqual(self.oc.gonderilen[-1][0], "ses_cat")
        self.assertIn("Everything up-to-date", self.oc.gonderilen[-1][1])
        self.assertTrue(any(x[0] == m["id"] and "→ ▶ Çalıştır seçildi" in x[1] and not x[2] for x in self.tg.duzenlenen))
        # Oturumun bu çıktıya verdiği yanıt da Telegram'a gelir (normal izleme).
        self.assertTrue(any(g["metin"].startswith("💬") and "Everything up-to-date" in g["metin"]
                            for g in self.tg.giden[-3:]), self.tg.giden[-3:])

    def test_ikinci_dokunus_calistirmaz(self):
        m = self.yanit_al("```bash\ngit push\n```")
        self.bas(m, "r")
        self.bas(m, "r")
        self.assertEqual(len(self.calisan), 1)

    def test_vazgec_calistirmaz(self):
        m = self.yanit_al("```bash\ngit push\n```")
        self.bas(m, "x")
        self.assertEqual(self.calisan, [])
        self.assertTrue(any(x[0] == m["id"] and "→ ✖ Vazgeçildi" in x[1] and not x[2] for x in self.tg.duzenlenen))


if __name__ == "__main__":
    unittest.main()
