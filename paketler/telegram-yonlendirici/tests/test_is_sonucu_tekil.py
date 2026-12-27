"""İş sonucu tekilleştirme testleri: aynı oturumun aynı yanıtı/turu asistana yalnız bir kez iletilir."""

import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from test_arka_uc import SahteCLI, agy_json, claude_json
from test_asistan import BulunamazOC
from test_yonlendirici import SahteTG, ayar, oturum

from yonlendirici import asistan_cli as C
from yonlendirici import ayar as A
from yonlendirici import cli_oturum as CO
from yonlendirici.arka_uc import Bilesik
from yonlendirici.bot import Bot


class GecikmeliOC(BulunamazOC):
    """İş oturumunda `gonder` hemen yanıt üretmez; turu test elle kapatır (çalışırken ikinci `gonder` senaryosu)."""

    def __init__(self, *a, bekleyen_sidler=(), **kw):
        super().__init__(*a, **kw)
        self.bekleyen_sidler = set(bekleyen_sidler)
        self._sayac = 0

    def gonder(self, sid, metin, mesaj_id=None):
        if sid not in self.bekleyen_sidler:
            return super().gonder(sid, metin, mesaj_id)
        self._sayac += 1
        uid = mesaj_id or f"u_bek_{self._sayac}"
        self.gonderilen.append((sid, metin))
        self.msj.setdefault(sid, []).insert(0, {"id": uid, "type": "user", "text": metin})
        return {"id": uid}

    def tur_bitir(self, sid, cevap, *, aid=None, idle_id=None, sonu="succeeded"):
        self._sayac += 1
        aid = aid if aid is not None else f"a_bek_{self._sayac}"
        idle_id = idle_id or f"i_bek_{self._sayac}"
        kayitlar = [{"id": idle_id, "type": "idle", "outcome": sonu}]
        if aid:
            kayitlar.append({"id": aid, "type": "assistant", "content": [{"type": "text", "text": cevap}]})
        self.msj.setdefault(sid, [])[:0] = kayitlar
        return aid, idle_id


class IsSonucuTekilTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.kok = Path(self.tmp.name)
        self._eski = (A.AYAR_DIZINI, A.DURUM_DIZINI)
        A.AYAR_DIZINI, A.DURUM_DIZINI = self.kok / "ayar", self.kok / "durum"
        A.AYAR_DIZINI.mkdir()
        A.DURUM_DIZINI.mkdir()
        (A.AYAR_DIZINI / "ayar.json").write_text(json.dumps({"dizinler": ["/d"]}), encoding="utf-8")
        self.durum = A.Durum(A.DURUM_DIZINI / "durum.json")
        self.durum.v.update(chat_id=42, user_id=7)
        self.oc = GecikmeliOC([oturum("ses_is", "Test işi", 1)], bekleyen_sidler={"ses_is"})
        self.tg = SahteTG()
        self.ayar = ayar(izleme_azami_sn=60, takip_saat=6, bellek_vault="")
        self._home = mock.patch.object(Path, "home", return_value=self.kok / "ev")
        self._home.start()
        self.bot = self._yeni_bot(self.durum)

    def tearDown(self):
        self.bot.dur_istegi.set()
        for t in self.bot.izleyiciler:
            t.join(2)
        self._home.stop()
        A.AYAR_DIZINI, A.DURUM_DIZINI = self._eski
        self.tmp.cleanup()

    def _yeni_bot(self, durum):
        return Bot(self.tg, self.oc, self.ayar, durum, uyku=lambda s: time.sleep(0.005), izleme_aralik=0)

    def _bekle(self, bot=None):
        b = bot or self.bot
        for t in list(b.izleyiciler):
            t.join(5)

    def _asistan_kur(self):
        self.bot.isle({"update_id": 1, "message": {"message_id": 7, "chat": {"id": 42}, "from": {"id": 7}, "text": "başla"}})
        self._bekle()
        return self.durum.v["asistan_sid"]

    def _is_sonuclari(self, asid):
        return [m for h, m in self.oc.gonderilen if h == asid and "[İŞ SONUCU" in m]

    def test_suren_ise_ek_gonder_ayni_son_yaniti_yalniz_bir_kez_iletir(self):
        asid = self._asistan_kur()
        self.assertEqual(C.ana(["gonder", "ses_is", "--metin", "ilk istek"], oc=self.oc), 0)
        self.assertEqual(C.ana(["gonder", "ses_is", "--metin", "ek istek 1"], oc=self.oc), 0)
        self.assertEqual(C.ana(["gonder", "ses_is", "--metin", "ek istek 2"], oc=self.oc), 0)
        self.bot._isleri_yokla()
        # Henüz idle yok, kuyrukta 1 ana + 2 sonraki kayıt var
        self.assertEqual(len(self._is_sonuclari(asid)), 0)
        self.assertEqual(len(self.durum.v["isler"]["ses_is"].get("sonraki") or []), 2)

        # Oturum üç isteği de tek son yanıt ve tek idle ile kapatır
        self.oc.tur_bitir("ses_is", "Üçü de tamamlandı.")
        for _ in range(5):
            self.bot._isleri_yokla()
            self._bekle()

        sonuclar = self._is_sonuclari(asid)
        self.assertEqual(len(sonuclar), 1, sonuclar)
        self.assertIn("Üçü de tamamlandı.", sonuclar[0])
        self.assertEqual(self.durum.v["isler"]["ses_is"]["evre"], "takip")
        self.assertNotIn("sonraki", self.durum.v["isler"]["ses_is"])

    def test_ayni_metinli_gercekten_yeni_sonuc_kaybolmaz(self):
        asid = self._asistan_kur()
        self.assertEqual(C.ana(["gonder", "ses_is", "--metin", "birinci tur"], oc=self.oc), 0)
        self.bot._isleri_yokla()
        self.oc.tur_bitir("ses_is", "Tamam", aid="a_tur1", idle_id="i_tur1")
        self.bot._isleri_yokla()
        self._bekle()
        self.assertEqual(len(self._is_sonuclari(asid)), 1)

        # Aynı oturuma yeni gönder, birebir aynı metin ama yeni yanıt/tur kimliği
        self.assertEqual(C.ana(["gonder", "ses_is", "--metin", "ikinci tur"], oc=self.oc), 0)
        self.bot._isleri_yokla()
        self.oc.tur_bitir("ses_is", "Tamam", aid="a_tur2", idle_id="i_tur2")
        self.bot._isleri_yokla()
        self._bekle()
        sonuclar = self._is_sonuclari(asid)
        self.assertEqual(len(sonuclar), 2, sonuclar)
        self.assertIn("Tamam", sonuclar[0])
        self.assertIn("Tamam", sonuclar[1])

    def test_bot_yeniden_baslasa_da_ayni_sonuc_tekrar_etmez(self):
        asid = self._asistan_kur()
        self.assertEqual(C.ana(["gonder", "ses_is", "--metin", "iş"], oc=self.oc), 0)
        self.bot._isleri_yokla()
        self.oc.tur_bitir("ses_is", "Bitti.", aid="a_1", idle_id="i_1")
        self.bot._isleri_yokla()
        self._bekle()
        self.assertEqual(len(self._is_sonuclari(asid)), 1)

        # Çökme/yeniden başlatma sonrası isler hâlâ bekliyor veya bakilan_idle sıfırlanmış görünse bile
        durum2 = A.Durum(A.DURUM_DIZINI / "durum.json")
        durum2.v["isler"]["ses_is"] = {
            "sid": "ses_is", "baslik": "Test işi", "mesaj_id": "u_bek_1",
            "metin": "iş", "gonderim_ms": 0, "basla": time.time(), "evre": "bekliyor", "mid": 7,
        }
        durum2.kaydet()
        bot2 = self._yeni_bot(durum2)
        try:
            bot2._isleri_yokla()
            self._bekle(bot2)
        finally:
            bot2.dur_istegi.set()
        self.assertEqual(len(self._is_sonuclari(asid)), 1)
        self.assertEqual(durum2.v["isler"]["ses_is"]["evre"], "takip")

    def test_asistana_iletim_hatasinda_iletildi_sayilmaz_sonra_iletilir(self):
        asid = self._asistan_kur()
        self.assertEqual(C.ana(["gonder", "ses_is", "--metin", "iş"], oc=self.oc), 0)
        self.bot._isleri_yokla()
        self.oc.tur_bitir("ses_is", "Sonuç burada.", aid="a_err", idle_id="i_err")

        with mock.patch.object(self.bot, "_asistana_ilet", return_value=False):
            self.bot._isleri_yokla()
        self.assertEqual(len(self._is_sonuclari(asid)), 0)
        self.assertEqual(self.durum.v["isler"]["ses_is"]["evre"], "bekliyor")

        self.bot._isleri_yokla()
        self._bekle()
        self.assertEqual(len(self._is_sonuclari(asid)), 1)
        self.assertIn("Sonuç burada.", self._is_sonuclari(asid)[0])

    def test_m2_asistan_sonrasi_idle_oncesi_bos_tekrar_iletmez(self):
        asid = self._asistan_kur()
        self.assertEqual(C.ana(["gonder", "ses_is", "--metin", "m1"], oc=self.oc), 0)
        # m1 -> assistant -> m2 -> idle (m2 için asistan_id=None ama idle_id aynı)
        self.oc.msj["ses_is"].insert(0, {"id": "a_m1", "type": "assistant", "content": [{"type": "text", "text": "Yanıt 1"}]})
        self.assertEqual(C.ana(["gonder", "ses_is", "--metin", "m2"], oc=self.oc), 0)
        self.oc.msj["ses_is"].insert(0, {"id": "i_ortak", "type": "idle", "outcome": "succeeded"})

        for _ in range(4):
            self.bot._isleri_yokla()
            self._bekle()
        self.assertEqual(len(self._is_sonuclari(asid)), 1)
        self.assertEqual(self.durum.v["isler"]["ses_is"]["evre"], "takip")

    def test_takipte_kendiliginden_tur_yeniden_baslatmada_tekrar_etmez(self):
        asid = self._asistan_kur()
        self.assertEqual(C.ana(["gonder", "ses_is", "--metin", "ilk"], oc=self.oc), 0)
        self.oc.tur_bitir("ses_is", "İlk bitti", aid="a_ilk", idle_id="i_ilk")
        self.bot._isleri_yokla()
        self._bekle()
        self.assertEqual(len(self._is_sonuclari(asid)), 1)

        self.oc.msj["ses_is"][:0] = [
            {"id": "i_syn", "type": "idle", "outcome": "succeeded"},
            {"id": "a_syn", "type": "assistant", "content": [{"type": "text", "text": "Arka plan bitti"}]},
            {"id": "s_syn", "type": "synthetic", "text": "<bg>"},
        ]
        self.bot._isleri_yokla()
        self._bekle()
        self.assertEqual(len(self._is_sonuclari(asid)), 2)

        # Yeniden başlatmada bakilan_idle güncellenmemiş olsa bile tekrar etmez
        durum2 = A.Durum(A.DURUM_DIZINI / "durum.json")
        durum2.v["isler"]["ses_is"]["bakilan_idle"] = "i_ilk"
        durum2.kaydet()
        bot2 = self._yeni_bot(durum2)
        try:
            bot2._isleri_yokla()
            self._bekle(bot2)
        finally:
            bot2.dur_istegi.set()
        self.assertEqual(len(self._is_sonuclari(asid)), 2)

    def test_iki_ayri_tur_tek_yoklamada_gorulunce_ikisi_de_iletilir(self):
        """M1 -> A1, I1 ve hemen peşinden M2 -> A2, I2 (aynı metin) bitip bot ilk kez I2 varken yoklarsa
        birinci teslim I2'yi değil I1'i kaydeder; ikinci turun sonucu kaybolmaz."""
        asid = self._asistan_kur()
        self.assertEqual(C.ana(["gonder", "ses_is", "--metin", "tur1"], oc=self.oc), 0)
        self.oc.tur_bitir("ses_is", "Aynı metin", aid="a_1", idle_id="i_1")
        self.assertEqual(C.ana(["gonder", "ses_is", "--metin", "tur2"], oc=self.oc), 0)
        self.oc.tur_bitir("ses_is", "Aynı metin", aid="a_2", idle_id="i_2")

        for _ in range(4):
            self.bot._isleri_yokla()
            self._bekle()
        self.assertEqual(len(self._is_sonuclari(asid)), 2)
        self.assertEqual(self.durum.v["isler"]["ses_is"]["evre"], "takip")


class CliArkaUcTekilTest(unittest.TestCase):
    """Claude Code ve agy arka uçlarında aynı oturuma ek gönder ve aynı metinli yeni tur."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.kok = Path(self.tmp.name)
        self._eski = (A.AYAR_DIZINI, A.DURUM_DIZINI)
        A.AYAR_DIZINI, A.DURUM_DIZINI = self.kok / "ayar", self.kok / "durum"
        A.AYAR_DIZINI.mkdir()
        A.DURUM_DIZINI.mkdir()
        self.proje = self.kok / "proje"
        self.proje.mkdir()
        self.yonerge = self.kok / "asistan.md"
        self.yonerge.write_text("---\npermissions: []\n---\nAsistan", encoding="utf-8")
        self.depo = CO.Depo(self.kok / "cli")
        self.ayar = ayar(dizinler=[str(self.proje)], izleme_azami_sn=60, takip_saat=6,
                         asistan_yonerge=str(self.yonerge), bellek_vault="",
                         arka_uclar=["opencode", "claude-code", "agy"])
        (A.AYAR_DIZINI / "ayar.json").write_text(json.dumps({"dizinler": [str(self.proje)]}), encoding="utf-8")
        self.oc_asistan = BulunamazOC([])
        self.cli_uc = CO.CliArkaUc(self.ayar, self.depo, baslat=lambda sid: None)
        self.bilesik = Bilesik(self.ayar, oc=self.oc_asistan, cli=self.cli_uc)
        self.durum = A.Durum(A.DURUM_DIZINI / "durum.json")
        self.durum.v.update(chat_id=42, user_id=7)
        self.tg = SahteTG()
        self.bot = Bot(self.tg, self.bilesik, self.ayar, self.durum, uyku=lambda s: time.sleep(0.005), izleme_aralik=0)
        self._which = mock.patch.object(CO.shutil, "which", side_effect=lambda ad: f"/usr/bin/{ad}")
        self._home = mock.patch.object(Path, "home", return_value=self.kok / "ev")
        self._which.start()
        self._home.start()

    def tearDown(self):
        self._home.stop()
        self._which.stop()
        self.bot.dur_istegi.set()
        for t in self.bot.izleyiciler:
            t.join(2)
        A.AYAR_DIZINI, A.DURUM_DIZINI = self._eski
        self.tmp.cleanup()

    def _bekle(self):
        for t in list(self.bot.izleyiciler):
            t.join(5)

    def _senaryo(self, saglayici, model, yanit_uret):
        self.bot.isle({"update_id": 1, "message": {"message_id": 7, "chat": {"id": 42}, "from": {"id": 7}, "text": "başla"}})
        self._bekle()
        asid = self.durum.v["asistan_sid"]

        s = self.cli_uc.oturum_ac(str(self.proje), {"providerID": saglayici, "id": model}, "build")
        sid = s["id"]
        # İşçi çalışmadan iki gonder kuyrukta birikir -> tek turda tek assistant + idle üretilir
        self.assertEqual(C.ana(["gonder", sid, "--metin", "ilk istek"], oc=self.bilesik), 0)
        self.assertEqual(C.ana(["gonder", sid, "--metin", "ek istek"], oc=self.bilesik), 0)
        self.bot._isleri_yokla()

        sahte = SahteCLI([yanit_uret("Aynı cevap"), yanit_uret("Aynı cevap")])
        CO.isci(sid, self.depo, self.ayar, calistir=sahte)
        for _ in range(4):
            self.bot._isleri_yokla()
            self._bekle()

        sonuclar = [m for h, m in self.oc_asistan.gonderilen if h == asid and "[İŞ SONUCU" in m and sid in m]
        self.assertEqual(len(sonuclar), 1, sonuclar)

        # Yeni gönder, birebir aynı metin ama yeni tur -> kaybolmaz
        self.assertEqual(C.ana(["gonder", sid, "--metin", "yeni tur"], oc=self.bilesik), 0)
        self.bot._isleri_yokla()
        CO.isci(sid, self.depo, self.ayar, calistir=sahte)
        for _ in range(3):
            self.bot._isleri_yokla()
            self._bekle()

        sonuclar = [m for h, m in self.oc_asistan.gonderilen if h == asid and "[İŞ SONUCU" in m and sid in m]
        self.assertEqual(len(sonuclar), 2, sonuclar)

    def test_claude_code_tekil_ve_yeni_tur(self):
        self._senaryo("claude-code", "sonnet", claude_json)

    def test_agy_tekil_ve_yeni_tur(self):
        self._senaryo("agy", "gemini-4-neon-low", agy_json)


if __name__ == "__main__":
    unittest.main()
