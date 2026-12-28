"""asistan-oc (durum, liste --calisan) ve Telegram /calisan tutarlılık testleri.

Üç arka uç (OpenCode, Claude Code, agy) aynı ortak kaynaktan okunmalı:
- Uzun süren (10+ dk) OpenCode turları time.busy başlangıç damgası eski diye /calisan'dan düşmemeli.
- Kuyrukta bekleyen (işçisi henüz başlamamış) Claude Code ve agy turları da iki listede görünmeli.
- ayar['dizinler'] dışındaki bir klasörde çalışan oturumlar asistan-oc liste --calisan'dan kaçmamalı.
- /api/session/active içindeki pasif (type='idle') veya bitmiş (idle > busy, state='done') kayıtlar
  her iki tarafta da çalışıyor sayılmamalı.
- OpenCode servisi erişilemezken Claude Code ve agy oturumları görünmeye devam etmeli.
"""

import contextlib
import io
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from test_calisan_servis import ServisOC, servis_oturumu
from test_yonlendirici import SahteTG, ayar

from yonlendirici import arka_uc as AU
from yonlendirici import asistan_cli as AC
from yonlendirici import ayar as A
from yonlendirici import cli_oturum as CO
from yonlendirici import opencode as OC
from yonlendirici.bot import Bot


def _cli_yakala(fn, *args, **kwargs) -> tuple[int, str]:
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = fn(*args, **kwargs)
    return rc, buf.getvalue()


class CalisanTutarlilikTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        kok = Path(self.tmp.name)
        self.proje = kok / "proje"
        self.diger_proje = kok / "diger"
        self.proje.mkdir()
        self.diger_proje.mkdir()

        self._eski_ayar_dizini = A.AYAR_DIZINI
        self._eski_durum_dizini = A.DURUM_DIZINI
        A.AYAR_DIZINI = kok / "ayar"
        A.DURUM_DIZINI = kok / "durum"
        A.DURUM_DIZINI.mkdir(parents=True, exist_ok=True)

        self.durum = A.Durum(A.DURUM_DIZINI / "durum.json")
        self.durum.v.update(chat_id=42, user_id=7, asistan_sid="ses_asistan")
        self.durum.kaydet()

        self.depo = CO.Depo(kok / "cli")
        self.ayar = ayar(dizinler=[str(self.proje)], arka_uclar=["opencode", "claude-code", "agy"])
        self.cli = CO.CliArkaUc(self.ayar, depo=self.depo, baslat=None)
        self.tg = SahteTG()

    def tearDown(self):
        A.AYAR_DIZINI = self._eski_ayar_dizini
        A.DURUM_DIZINI = self._eski_durum_dizini
        self.tmp.cleanup()

    def _bilesik_ve_bot(self, oc_servis=None, oc_liste=None, oc_calisan=None, oc_hata=None):
        oc = ServisOC(list(oc_liste or []), servis=oc_servis, hata=oc_hata)
        if oc_calisan is not None:
            oc.calisan = set(oc_calisan)
        bilesik = AU.Bilesik(self.ayar, oc=oc, cli=self.cli)
        bot = Bot(self.tg, bilesik, self.ayar, self.durum, uyku=lambda s: None, izleme_aralik=0)
        bot.agy_ps = lambda: ""
        return bilesik, bot

    def test_uzun_suren_opencode_turu_iki_listede_de_gorunur(self):
        """2026-12-27 canlı hatası: ses_ornekuzunturoturumu000001 27 dk çalıştı, busy 27 dk eskiydi."""
        simdi = time.time()
        uzun = {
            "id": "ses_ornekuzunturoturumu000001",
            "title": "Uydu cihaz onaylarını Telegram'dan verme",
            "model": {"id": "opus", "providerID": "claude-agent", "variant": "medium"},
            "location": {"directory": str(self.proje)},
            "time": {
                "created": (simdi - 3600) * 1000,
                "busy": (simdi - 27 * 60) * 1000,      # 27 dk önce başlamış (tur başlangıcı)
                "updated": (simdi - 10) * 1000,         # 10 sn önce etkinlik
                "idle": (simdi - 30 * 60) * 1000,       # önceki turun bitişi (busy'den eski)
            },
            "_aktif_tip": "running",
        }
        bilesik, bot = self._bilesik_ve_bot(
            oc_servis=[uzun],
            oc_liste=[uzun],
            oc_calisan={"ses_ornekuzunturoturumu000001"},
        )

        # 1. asistan-oc durum
        rc_d, out_d = _cli_yakala(AC.k_durum, bilesik, self.ayar,
                                  SimpleNamespace(sid="ses_ornekuzunturoturumu000001", uzunluk=500))
        self.assertEqual(rc_d, 0)
        self.assertIn("durum: çalışıyor", out_d)

        # 2. asistan-oc liste --calisan
        rc_l, out_l = _cli_yakala(AC.k_liste, bilesik, self.ayar,
                                  SimpleNamespace(sinir=15, ara=None, calisan=True))
        self.assertEqual(rc_l, 0)
        self.assertIn("ses_ornekuzunturoturumu000001", out_l)
        self.assertIn("| çalışıyor |", out_l)

        # 3. Telegram /calisan
        metin = bot._calisan_sayfasi()[0]
        self.assertIn("Uydu cihaz onaylarını Telegram'dan verme", metin)
        self.assertNotIn("çalışan sohbet yok", metin)

    def test_claude_code_ve_agy_kuyrukta_ve_uzun_turda_tutarli(self):
        """Claude Code (kuyrukta) ve agy (uzun tur kilitli) tüm listelerde tutarlı görünmeli."""
        with mock.patch("yonlendirici.cli_oturum._ikili", return_value="/usr/bin/true"):
            cc = self.cli.oturum_ac(str(self.proje), {"providerID": "claude-code", "id": "sonnet"}, None)
            agy = self.cli.oturum_ac(str(self.proje), {"providerID": "agy", "id": "gemini-4-neon-medium"}, None)
        self.cli.baslik_ver(cc["id"], "Claude kuyruk işi")
        self.cli.baslik_ver(agy["id"], "Agy uzun işi")

        # Claude Code: kuyruğa yazıldı, işçi henüz başlamadı (kilit yok, eski idle var)
        self.depo.meta_guncelle(cc["id"], time={"busy": CO._ms() - 3600_000, "idle": CO._ms() - 1800_000})
        self.cli.gonder(cc["id"], "devam et")

        # agy: işçi 40 dakikadır kilitli çalışıyor
        self.depo.meta_guncelle(agy["id"], time={"busy": CO._ms() - 2400_000})

        bilesik, bot = self._bilesik_ve_bot(oc_servis=[], oc_liste=[], oc_calisan=set())
        with CO._DosyaKilidi(self.depo.dizin(agy["id"]) / "isci.kilit", bloklama=False):
            for sid, baslik in ((cc["id"], "Claude kuyruk işi"), (agy["id"], "Agy uzun işi")):
                rc_d, out_d = _cli_yakala(AC.k_durum, bilesik, self.ayar, SimpleNamespace(sid=sid, uzunluk=500))
                self.assertEqual(rc_d, 0)
                self.assertIn("durum: çalışıyor", out_d, f"{sid} durum tutarsız: {out_d}")

            rc_l, out_l = _cli_yakala(AC.k_liste, bilesik, self.ayar,
                                      SimpleNamespace(sinir=15, ara=None, calisan=True))
            self.assertEqual(rc_l, 0)
            self.assertIn(cc["id"], out_l)
            self.assertIn(agy["id"], out_l)

            metin = bot._calisan_sayfasi()[0]
            self.assertIn("Claude kuyruk işi", metin)
            self.assertIn("Agy uzun işi", metin)

    def test_dizin_disindaki_calisan_oturum_iki_listede_de_gorunur(self):
        """ayar['dizinler'] dışında (ör. OpenChamber'da başka klasörde) çalışan oturum iki listede de görünmeli."""
        dis = servis_oturumu("ses_dis", "Başka klasör işi", dizin=str(self.diger_proje), dk_once=15)
        bilesik, bot = self._bilesik_ve_bot(oc_servis=[dis], oc_liste=[], oc_calisan={"ses_dis"})

        rc_l, out_l = _cli_yakala(AC.k_liste, bilesik, self.ayar,
                                  SimpleNamespace(sinir=15, ara=None, calisan=True))
        self.assertEqual(rc_l, 0)
        self.assertIn("ses_dis", out_l)
        self.assertIn("Başka klasör işi", out_l)

        metin = bot._calisan_sayfasi()[0]
        self.assertIn("Başka klasör işi", metin)

    def test_pasif_ve_bitmis_kayit_her_iki_tarafta_da_elenir(self):
        """/api/session/active içinde type='idle' veya idle > busy olan oturum hiçbir yerde çalışıyor sayılmaz."""
        pasif = servis_oturumu("ses_pasif", "Pasif kayıt", dizin=str(self.proje), dk_once=1, tip="idle")
        bitmis = servis_oturumu("ses_bitmis", "Bitmiş kayıt", dizin=str(self.proje), dk_once=2, idle_dk=0)
        bilesik, bot = self._bilesik_ve_bot(
            oc_servis=[pasif, bitmis],
            oc_liste=[pasif, bitmis],
            oc_calisan={"ses_pasif", "ses_bitmis"},
        )

        # OpenCode.calisanlar() doğrudan pasif tipi elemeli
        oc_ham = OC.OpenCode(lambda a, s: (0, '{"data": {"ses_pasif": {"type": "idle"}, "ses_ok": {"type": "running"}}}', ""))
        self.assertEqual(oc_ham.calisanlar(), {"ses_ok"})

        for sid in ("ses_pasif", "ses_bitmis"):
            rc_d, out_d = _cli_yakala(AC.k_durum, bilesik, self.ayar, SimpleNamespace(sid=sid, uzunluk=500))
            self.assertEqual(rc_d, 0)
            self.assertIn("durum: boşta", out_d, f"{sid} boşta olmalıydı: {out_d}")

        rc_l, out_l = _cli_yakala(AC.k_liste, bilesik, self.ayar,
                                  SimpleNamespace(sinir=15, ara=None, calisan=True))
        self.assertEqual(rc_l, 0)
        self.assertIn("oturum yok", out_l)

        metin = bot._calisan_sayfasi()[0]
        self.assertIn("çalışan sohbet yok", metin)

    def test_opencode_erisilemezken_cli_oturumlari_gorunur(self):
        """OpenCode servisi erişilemezken Claude Code ve agy oturumları düşmemeli."""
        with mock.patch("yonlendirici.cli_oturum._ikili", return_value="/usr/bin/true"):
            cc = self.cli.oturum_ac(str(self.proje), {"providerID": "claude-code", "id": "sonnet"}, None)
        self.cli.baslik_ver(cc["id"], "Claude canlı işi")
        self.cli.gonder(cc["id"], "çalış")

        bilesik, bot = self._bilesik_ve_bot(oc_hata=OC.ServisHata("servis kapalı"))
        metin = bot._calisan_sayfasi()[0]
        self.assertIn("Claude canlı işi", metin)
        self.assertIn("⚠️", metin)

        rc_l, out_l = _cli_yakala(AC.k_liste, bilesik, self.ayar,
                                  SimpleNamespace(sinir=15, ara=None, calisan=True))
        self.assertEqual(rc_l, 0)
        self.assertIn(cc["id"], out_l)

        rc_d, out_d = _cli_yakala(AC.k_durum, bilesik, self.ayar, SimpleNamespace(sid=cc["id"], uzunluk=500))
        self.assertEqual(rc_d, 0)
        self.assertIn("durum: çalışıyor", out_d)


if __name__ == "__main__":
    unittest.main()
