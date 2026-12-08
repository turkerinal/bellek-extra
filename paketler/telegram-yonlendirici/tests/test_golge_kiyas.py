"""golge_kiyas: normalleştirme, WER, gecikme özetleri, eksik veri ve rapor biçimi."""

import json
import os
import stat
import tempfile
import unittest
from pathlib import Path

from yonlendirici import golge_kiyas as K


def kayit(w, g, ws=10.0, gs=1.0, rss=300.0, hata=None, whata=None, ses=10.0, zaman="2026-12-08T10:00:00+03:00"):
    return {"zaman": zaman, "ses_sn": ses, "whisper_metin": w, "golge_metin": g, "whisper_sn": ws, "golge_sn": gs,
            "golge_tepe_rss_mb": rss, "hata": hata, "whisper_hata": whata, "parca": 1}


class NormalTest(unittest.TestCase):
    def test_sayi_yaziya(self):
        self.assertEqual(K.sayi_yaziya(15), "on beş")
        self.assertEqual(K.sayi_yaziya(1000), "bin")
        self.assertEqual(K.sayi_yaziya(1100), "bin yüz")
        self.assertEqual(K.sayi_yaziya(2345), "iki bin üç yüz kırk beş")
        self.assertEqual(K.sayi_yaziya(18_000_000), "on sekiz milyon")
        self.assertEqual(K.sayi_yaziya(0), "sıfır")

    def test_whisper_rakam_ve_golge_sozcuk_esit(self):
        w = "Bugün saat 14.30'da VİOP'ta 15 lot açtım; zarar kes 42,50 lira, hedef %7 getiri."
        g = "bugün saat on dört otuzda viopta on beş lot açtım zarar kes kırk iki virgül elli lira hedef yüzde yedi getiri"
        self.assertEqual(K.normallestir(w), K.normallestir(g))

    def test_turkce_buyuk_harf(self):
        self.assertEqual(K.normallestir("IRMAK İZMİR"), ["ırmak", "izmir"])


class KiyasTest(unittest.TestCase):
    def test_wer_ve_kacirilan_ifade(self):
        k = [kayit("bir düşüş trendi yok burada", "bir düşüş burada")]
        o = K.kiyasla(k, en_az=1)
        self.assertEqual(o["wer_yaklasik"], 0.4)
        self.assertEqual(o["kacirilan_ifadeler"][0]["obek"], "trendi yok")
        self.assertTrue(o["yeterli_veri"])

    def test_eksik_veri_ve_bos(self):
        o = K.kiyasla([], en_az=10)
        self.assertFalse(o["yeterli_veri"])
        self.assertIsNone(o["wer_yaklasik"])
        self.assertIn("EKSİK VERİ", K.rapor_md(o))
        o = K.kiyasla([kayit("a b", "a b")] * 9)
        self.assertFalse(o["yeterli_veri"])

    def test_gecikme_p95_hata_ve_zaman_asimi(self):
        k = [kayit("a", "a", ws=float(i), gs=0.1 * i) for i in range(1, 21)]
        k.append(kayit("a", None, hata="zaman aşımı (15 sn)", gs=15.0))
        k.append(kayit(None, "a", whata="SesHatasi"))
        o = K.kiyasla(k)
        self.assertEqual(o["mesaj"], 22)
        self.assertEqual(o["kiyaslanan"], 20)
        self.assertEqual(o["whisper_sn"]["p95"], 19.0)
        self.assertEqual(o["golge_sn"]["en_cok"], 15.0)
        self.assertAlmostEqual(o["zaman_asimi_orani"], 1 / 22, places=4)
        self.assertAlmostEqual(o["golge_hata_orani"], 1 / 22, places=4)
        self.assertAlmostEqual(o["whisper_hata_orani"], 1 / 22, places=4)
        self.assertEqual(o["wer_yaklasik"], 0.0)

    def test_cli_rapor_ve_bozuk_satir(self):
        with tempfile.TemporaryDirectory() as td:
            g = Path(td) / "golge.jsonl"
            g.write_text("\n".join(json.dumps(kayit("a b c", "a b")) for _ in range(12)) + "\nbozuk{\n",
                         encoding="utf-8")
            r = Path(td) / "raporlar" / "r.md"
            import contextlib
            import io
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                self.assertEqual(K.ana(["--gunluk", str(g), "--rapor", str(r)]), 0)
            o = json.loads(out.getvalue())
            self.assertEqual(o["mesaj"], 12)
            self.assertEqual(o["okunamayan_satir"], 1)
            self.assertTrue(o["yeterli_veri"])
            self.assertEqual(stat.S_IMODE(os.stat(r).st_mode), 0o600)
            self.assertIn("Yaklaşık WER", r.read_text(encoding="utf-8"))
            self.assertNotIn("EKSİK VERİ", r.read_text(encoding="utf-8"))

    def test_gunluk_yoksa_eksik_veri(self):
        import contextlib
        import io
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            K.ana(["--gunluk", "/yok/golge.jsonl"])
        o = json.loads(out.getvalue())
        self.assertEqual(o["mesaj"], 0)
        self.assertFalse(o["yeterli_veri"])


if __name__ == "__main__":
    unittest.main()
