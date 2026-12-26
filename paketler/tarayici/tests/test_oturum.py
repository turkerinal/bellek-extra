"""Oturum deposu, kilit, silme ve kafessiz oturum engeli testleri."""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from surucu import hatalar, oturum, tarayici as T


def _firefox_var():
    return os.name != "nt" and oturum.hazir()[0] and "firefox" in dict(oturum.motorlar())


@unittest.skipIf(os.name == "nt", "Windows'ta kapalı")
class OturumDeposu(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.ev = Path(td.name).resolve()
        yama = mock.patch.dict(os.environ, {"XDG_DATA_HOME": str(self.ev)})
        yama.start()
        self.addCleanup(yama.stop)

    def kur(self, ad="is", siteler=("iyi.com",), **ek):
        p = oturum.oturum_yolu(ad)
        (p / "profil").mkdir(parents=True)
        (p / "profil" / "cookies.sqlite").write_text("gizli", encoding="utf-8", newline="\n")
        (p / "oturum.json").write_text(json.dumps({"surum": 1, "siteler": list(siteler), **ek}), encoding="utf-8", newline="\n")
        return p

    def test_ad_ve_yer(self):
        for ad in ("", "../x", "A", "a/b", ".gizli", "x" * 41, "-a", None):
            with self.subTest(ad), self.assertRaises(hatalar.OturumHatasi):
                oturum.oturum_yolu(ad)
        self.assertEqual(oturum.oturum_yolu("is"), self.ev / "bellek" / "tarayici" / "is")
        (self.ev / ".bellek-vault").write_text("", encoding="utf-8", newline="\n")
        with self.assertRaises(hatalar.OturumHatasi):
            oturum.oturum_yolu("is")

    def test_baglanti_klasor_reddedilir(self):
        baska = self.ev / "baska"
        baska.mkdir()
        (self.ev / "bellek" / "tarayici").mkdir(parents=True)
        (self.ev / "bellek" / "tarayici" / "is").symlink_to(baska)
        with self.assertRaises(hatalar.OturumHatasi):
            oturum.oturum_yolu("is")

    def test_liste_alt_kume_ve_yok(self):
        self.kur()
        T.Tarayici(["iyi.com"], oturum="is")
        T.Tarayici(["alt.iyi.com"], oturum="is")
        with self.assertRaises(hatalar.SiteIzinYok):
            T.Tarayici(["iyi.com", "kotu.com"], oturum="is")
        with self.assertRaises(hatalar.OturumYok):
            T.Tarayici(["iyi.com"], oturum="yok")

    def test_ayni_anda_tek_kosu_ve_silme(self):
        p = self.kur()
        self.assertEqual([o["ad"] for o in oturum.oturum_liste()], ["is"])
        with oturum._oturum_kilidi(p):
            for f in (lambda: oturum._oturum_kilidi(p).__enter__(), lambda: oturum.oturum_sil("is")):
                with self.assertRaises(hatalar.OturumMesgul):
                    f()
        self.assertTrue(p.is_dir())
        self.assertTrue(oturum.oturum_sil("is"))
        self.assertEqual((p.exists(), oturum.oturum_liste(), list(p.parent.iterdir())), (False, [], []))
        with self.assertRaises(hatalar.OturumYok):
            oturum.oturum_sil("is")
        for c in (hatalar.OturumYok, hatalar.OturumMesgul, hatalar.OturumSuresiDoldu):
            self.assertTrue(issubclass(c, hatalar.OturumHatasi) and issubclass(c, hatalar.TarayiciHatasi))

    @unittest.skipUnless(_firefox_var(), "Firefox/agent-browser yok")
    def test_kafes_yoksa_oturum_kapali(self):
        self.kur()

        class K(T.Tarayici):
            _AYRIK = False
        with self.assertRaises(hatalar.TarayiciHatasi) as c:
            K(["iyi.com"], oturum="is").__enter__()
        self.assertIn("ağ alanı", str(c.exception))
        with oturum._oturum_kilidi(oturum.oturum_yolu("is")):  # kilit bırakıldı
            pass


class IlkSayfaTest(unittest.TestCase):
    def test_ilk_yazilan_site_acilir(self):
        from surucu.oturum import _GirisPenceresi
        for siteler, ilk in ((["google.com", "accounts.youtube.com"], "google.com"), ("a.com", "a.com"), (["*"], "www.google.com")):
            self.assertEqual(_GirisPenceresi(siteler)._ilk, ilk)


if __name__ == "__main__":
    unittest.main()
