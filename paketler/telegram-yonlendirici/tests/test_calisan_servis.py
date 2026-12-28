"""/calisan: botun kendi işleri + OpenCode servisindeki (127.0.0.1:49374, Basic auth) tüm çalışan oturumlar.

Eskiden panel yalnız `opencode api` CLI'sinin gördüğü oturumları listeliyordu; OpenChamber'da elle açılıp çalışan
oturumlar (ör. Pentagi güvenlik incelemesi, YouTube video links) görünmüyordu. Servis erişilemezse komut çökmemeli,
botun işlerini göstermeye devam etmeli ve tek satır uyarı yazmalı. Aynı oturum kimliği iki kez yazılmamalı.
"""

import tempfile
import time
import unittest
from pathlib import Path

from test_yonlendirici import SahteOC, SahteTG, ayar, oturum

from yonlendirici import ayar as A
from yonlendirici import opencode as OC
from yonlendirici.bot import Bot


def servis_oturumu(sid, baslik, model="deepseek-v4.1-flash", saglayici="evren-a", dizin="/ornek-ev/bellek",
                   dk_once=0, parent=None, varyant="default", idle_dk=None, durum=None, tip="running"):
    """Çalışan oturum görünümü. `idle_dk`: tur bitişinin kaç dk önce olduğu (busy'den yeniyse bayat damga).
    `durum`: metadata.openchamber.work.state; `tip`: /api/session/active kaydının türü."""
    simdi = time.time()
    o = {"id": sid, "title": baslik, "parentID": parent,
         "model": {"id": model, "providerID": saglayici, "variant": varyant},
         "location": {"directory": dizin},
         "time": {"created": (simdi - 7200) * 1000, "busy": (simdi - dk_once * 60) * 1000,
                  "updated": (simdi - dk_once * 60) * 1000},
         "_aktif_tip": tip}
    if idle_dk is not None:
        o["time"]["idle"] = (simdi - idle_dk * 60) * 1000
    if durum is not None:
        o["metadata"] = {"openchamber": {"work": {"state": durum}}}
    return o


def bot_isi_oturumu(sid, baslik, dk_once=1, idle_dk=None):
    """Botun izlediği iş oturumunun `oc.oturum()` yanıtı (servis kaydı yok; yalnız zaman damgaları)."""
    o = servis_oturumu(sid, baslik, dk_once=dk_once, idle_dk=idle_dk)
    o.pop("_aktif_tip", None)
    return o


class ServisOC(SahteOC):
    """`servis_aktif` çağrısı test tarafından belirlenen OpenCode sarmalayıcısı."""

    def __init__(self, oturumlar, servis=None, hata=None):
        super().__init__(oturumlar)
        self._servis, self._hata = servis, hata

    def servis_aktif(self):
        if self._hata is not None:
            raise self._hata
        return list(self._servis or [])


class Ortam(unittest.TestCase):
    oc_sinifi = ServisOC
    servis = None
    hata = None

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        A.AYAR_DIZINI = Path(self.tmp.name) / "ayar"
        self.durum = A.Durum(Path(self.tmp.name) / "durum.json")
        self.durum.v.update(chat_id=42, user_id=7)
        self.oc = self.oc_sinifi([], servis=self.servis, hata=self.hata)
        self.tg = SahteTG()
        self.bot = Bot(self.tg, self.oc, ayar(dizinler=["/d"]), self.durum, uyku=lambda s: None, izleme_aralik=0)
        self.bot.agy_ps = lambda: ""

    def tearDown(self):
        self.tmp.cleanup()

    def is_ekle(self, sid, baslik="İş"):
        with self.durum.kilit:
            self.durum.v.setdefault("isler", {})[sid] = {"sid": sid, "baslik": baslik, "evre": "bekliyor"}

    def komut(self):
        self.bot.isle({"message": {"message_id": 9, "text": "/calisan", "chat": {"id": 42}, "from": {"id": 7}}})
        for t in self.bot.izleyiciler:
            t.join(5)
        return self.tg.giden[-1]["metin"]


class BosListeTest(Ortam):
    servis = []

    def test_bos_servis_eski_davranisa_duser(self):
        metin = self.komut()
        self.assertIn("çalışan sohbet yok", metin)
        self.assertNotIn("⚠️", metin)


class ErisilemezTest(Ortam):
    hata = OC.ServisHata("servis isteği başarısız (URLError)")

    def test_botun_isleri_korunur_tek_satir_uyari(self):
        self.is_ekle("ses_bot", "Botun işi")
        self.oc.liste.append(bot_isi_oturumu("ses_bot", "Botun işi"))
        metin = self.komut()
        self.assertIn("Botun işi", metin)
        self.assertIn("📌 bot işi", metin)
        self.assertEqual(metin.count("⚠️"), 1, metin)
        self.assertIn("ulaşılamadı", metin)

    def test_hic_is_yoksa_da_commez(self):
        metin = self.komut()
        self.assertIn("çalışan sohbet yok", metin)
        self.assertIn("⚠️", metin)

    def test_beklenmeyen_hata_da_paneli_dusurmez(self):
        self.oc._hata = RuntimeError("bozuk")
        metin = self.komut()
        self.assertIn("⚠️", metin)

    def test_beklenmeyen_yanit_turu(self):
        self.oc._hata, self.oc._servis = None, "liste değil"
        self.oc.servis_aktif = lambda: "liste değil"
        metin = self.komut()
        self.assertIn("⚠️", metin)


class CakisanKimlikTest(Ortam):
    servis = [servis_oturumu("ses_ortak", "Paylaşılan iş", model="gemini-4-neon", saglayici="agy")]

    def test_ayni_kimlik_iki_kez_yazilmaz(self):
        self.is_ekle("ses_ortak", "Paylaşılan iş")
        self.oc.liste.append(bot_isi_oturumu("ses_ortak", "Paylaşılan iş"))
        metin = self.komut()
        self.assertEqual(metin.count("Paylaşılan iş"), 1, metin)
        self.assertEqual(metin.count("ses_ortak") if "ses_ortak" in metin else 0, 0)
        self.assertIn("📌 bot işi", metin)

    def test_bot_isi_olmayan_servis_oturumu_isaretsiz(self):
        metin = self.komut()
        self.assertIn("Paylaşılan iş", metin)
        self.assertNotIn("📌 bot işi", metin)


class ServisListesiTest(Ortam):
    servis = [
        servis_oturumu("ses_pentagi", "Pentagi güvenlik ajanı inceleme", model="deepseek-v4.1-flash",
                       saglayici="evren-b", dizin="/ornek-ev/bellek", dk_once=2, varyant="high"),
        servis_oturumu("ses_youtube", "YouTube video links", model="deepseek-v4.1-flash",
                       saglayici="evren-a", dizin="/ornek-ev/projeler/video-yap", dk_once=0),
    ]

    def test_elle_acilan_oturumlar_baslik_model_klasor_sure(self):
        metin = self.komut()
        self.assertIn("Pentagi güvenlik ajanı inceleme", metin)
        self.assertIn("YouTube video links", metin)
        self.assertIn("evren-b/deepseek-v4.1-flash (high)", metin)
        self.assertIn("⏱ 2 dk", metin)
        self.assertIn("video-yap", metin)
        self.assertTrue(any(s.endswith("· bellek") for s in metin.splitlines()), metin)  # klasör adı, tam yol değil
        self.assertNotIn("⚠️", metin)

    def test_uzun_baslik_kisaltilir(self):
        self.oc._servis = [servis_oturumu("ses_uzun", "Çok " * 60 + "uzun başlık")]
        metin = self.komut()
        baslik_satiri = [s for s in metin.splitlines() if "Çok" in s][0]
        self.assertLessEqual(len(baslik_satiri), 60, baslik_satiri)
        self.assertIn("…", baslik_satiri)

    def test_servis_ve_bot_isi_birlikte(self):
        self.is_ekle("ses_bot2", "Botun işi")
        self.oc.liste.append(bot_isi_oturumu("ses_bot2", "Botun işi"))
        metin = self.komut()
        for ad in ("Pentagi güvenlik ajanı inceleme", "YouTube video links", "Botun işi"):
            self.assertIn(ad, metin)
        self.assertIn("📌 bot işi", metin)


class BayatDamgaTest(Ortam):
    """Tur bitmiş / pasif kayıtlar elenir; aktif listedeki uzun turlar (30 dk) ise korunur.
    Bayat damga kesmesi yalnız aktif listede olmayan yedek bot işlerine uygulanır."""

    servis = [
        servis_oturumu("ses_uzun", "Yarım saattir süren uzun tur", dk_once=30),
        servis_oturumu("ses_tamam", "Tur bitti, idle daha yeni", dk_once=1, idle_dk=0),
        servis_oturumu("ses_durdu", "Durum done", dk_once=1, durum="done"),
        servis_oturumu("ses_tip", "Aktif listedeki tür running değil", dk_once=1, tip="idle"),
        servis_oturumu("ses_gercek", "Gerçekten çalışan", dk_once=0),
    ]

    def test_yalniz_gercekten_calisan_listelenir(self):
        self.is_ekle("ses_bayat_yedek", "Listede olmayan bayat bot işi")
        self.oc.liste.append(bot_isi_oturumu("ses_bayat_yedek", "Listede olmayan bayat bot işi", dk_once=30))
        metin = self.komut()
        self.assertIn("Gerçekten çalışan", metin)
        self.assertIn("Yarım saattir süren uzun tur", metin)
        for ad in ("Listede olmayan bayat bot işi", "Tur bitti, idle daha yeni", "Durum done",
                   "Aktif listedeki tür running değil"):
            self.assertNotIn(ad, metin)

    def test_hicbiri_calismiyorsa_bos_liste(self):
        self.oc._servis = [servis_oturumu("ses_bitti", "Bitti", dk_once=5, idle_dk=1),
                           servis_oturumu("ses_pasif", "Pasif", dk_once=1, tip="idle")]
        self.is_ekle("ses_eski", "Eski")
        self.oc.liste.append(bot_isi_oturumu("ses_eski", "Eski", dk_once=45))
        metin = self.komut()
        self.assertIn("çalışan sohbet yok", metin)
        self.assertNotIn("Eski", metin)


class AsistanOturumuTest(Ortam):
    """Botun eşleşmiş asistan oturumu (ve alt ajanları) panelde hiç görünmez."""

    servis = [
        servis_oturumu("ses_asistan", "🤖 Telegram Asistanı", model="deepseek-v4.1-flash", saglayici="opencode-go"),
        servis_oturumu("ses_asistan_alt", "Asistanın alt ajanı", parent="ses_asistan"),
        servis_oturumu("ses_is", "Gerçek iş"),
    ]

    def setUp(self):
        super().setUp()
        self.durum.v["asistan_sid"] = "ses_asistan"
        self.durum.v.setdefault("takip", {})["ses_asistan"] = {"sid": "ses_asistan"}

    def test_asistan_oturumu_ve_alt_ajani_gizlenir(self):
        metin = self.komut()
        self.assertIn("Gerçek iş", metin)
        self.assertNotIn("Telegram Asistanı", metin)
        self.assertNotIn("Asistanın alt ajanı", metin)
        self.assertNotIn("⭐", metin)

    def test_asistan_tek_basina_kalirsa_bos_liste(self):
        self.oc._servis = [self.servis[0], self.servis[1]]
        self.assertIn("çalışan sohbet yok", self.komut())


class SayfaTest(Ortam):
    def dokun(self, veri):
        self.bot.isle({"callback_query": {"id": "q", "data": veri, "from": {"id": 7},
                                          "message": {"message_id": 5, "chat": {"id": 42}}}})
        for t in self.bot.izleyiciler:
            t.join(5)
        return self.tg.duzenlenen[-1]

    def test_sayfalar_numarali_ve_ayni_iletide(self):
        self.oc._servis = [servis_oturumu(f"ses_{i:02d}", f"İş {i}", dk_once=i) for i in range(12)]
        metin = self.komut()
        self.assertIn("(12)", metin.splitlines()[0])
        self.assertEqual([i for i in range(12) if f". ▶️ İş {i}\n" in metin], [0, 1, 2, 3, 4])
        gez = self.tg.giden[-1]["dugmeler"][0]
        self.assertEqual([d["text"] for d in gez], ["1/3", "Sonraki ▶️"])
        n = len(self.tg.giden)
        _, metin, dugmeler = self.dokun(gez[-1]["callback_data"])
        self.assertIn("6. ▶️ İş 5\n", metin)
        self.assertEqual([d["text"] for d in dugmeler[0]], ["◀️ Önceki", "2/3", "Sonraki ▶️"])
        self.assertIn("12. ▶️ İş 11\n", self.dokun("w|0|99")[1])  # sınır dışı: son sayfa
        self.assertIn("1. ▶️ İş 0\n", self.dokun("w|0|y")[1])     # eski iletinin düğmesi
        self.oc._servis = self.oc._servis[:2]
        _, metin, dugmeler = self.dokun("w|0|2")                  # işler bitti
        self.assertIn("1. ▶️ İş 0\n", metin)
        self.assertEqual(len(dugmeler), 1)
        self.assertEqual(len(self.tg.giden), n)

    def test_satirlar_telefona_sigar(self):
        self.oc._servis = [servis_oturumu(f"ses_{i}", "Uzun başlık " * 20, model="m" * 80, dizin="/x/bellek")
                           for i in range(5)] + [
            servis_oturumu(f"ses_alt{i}", "Alt ajan " * 20, parent="ses_0") for i in range(5)]
        metin = self.komut()
        self.assertLessEqual(max(map(len, metin.splitlines())), 60, metin)
        self.assertIn("↳ 2 alt ajan daha", metin)
        self.assertLessEqual(len(metin), 4096)

    def test_yanit_bekleyen_ve_kendi_agy_sureci(self):
        self.oc._servis = [servis_oturumu("agy_1", "Agy işi", saglayici="agy")]
        self.bot.agy_ps = lambda: "  300  130 /usr/bin/agy --sandbox -p x\n"
        self.bot.bekleyen_ekle({"tur": "izin", "oturum": "agy_1", "izin": "p", "metin": "x"})
        metin = self.komut()
        self.assertIn("1. ❓ Agy işi", metin)
        self.assertIn("yanıtınızı bekliyor", metin)
        self.assertNotIn("doğrudan", metin)


class OkunamayanOturumTest(Ortam):
    def test_servis_oturum_okunamazsa_kimlikle_gosterilir(self):
        self.oc._servis = [servis_oturumu("ses_var", "Var olan")]
        self.oc.oturum = lambda sid: (_ for _ in ()).throw(OC.OpenCodeHata("yok"))
        metin = self.komut()
        self.assertIn("Var olan", metin)


class ServisIstemciTest(unittest.TestCase):
    """Doğrudan HTTP istemcisi: Basic auth, service.json, bozuk yanıtlar (parola sızmaz)."""

    def test_basic_auth_ve_oturum_ayrintisi(self):
        istekler = []

        def ac(yol):
            istekler.append(yol)
            if yol == "/api/session/active":
                return {"data": {"ses_a": {"type": "running"}}}
            return {"data": {"id": "ses_a", "title": "A", "model": {"id": "m", "providerID": "p"},
                             "location": {"directory": "/d"}}}
        o = OC.servis_aktif_listesi(ac=ac)
        self.assertEqual([x["id"] for x in o], ["ses_a"])
        self.assertEqual(istekler, ["/api/session/active", "/api/session/ses_a"])

    def test_bos_liste(self):
        self.assertEqual(OC.servis_aktif_listesi(ac=lambda yol: {"data": {}}), [])

    def test_bozuk_yanit_servis_hatasi(self):
        for yanit in ({"data": []}, {}, "x", {"data": None}):
            with self.assertRaises(OC.ServisHata):
                OC.servis_aktif_listesi(ac=lambda yol, y=yanit: y)

    def test_ayrinti_okunamayan_oturum_kimlikle_doner(self):
        def ac(yol):
            if yol == "/api/session/active":
                return {"data": {"ses_a": {}, "ses_b": {}}}
            if "ses_a" in yol:
                return {"data": {"id": "ses_a", "title": "A"}}
            raise OC.ServisHata("yok")
        o = OC.servis_aktif_listesi(ac=ac)
        self.assertEqual(sorted(x["id"] for x in o), ["ses_a", "ses_b"])
        self.assertEqual([{k: v for k, v in x.items() if k != "_aktif_tip"} for x in o if x["id"] == "ses_b"],
                         [{"id": "ses_b"}])

    def test_servis_bilgisi_ilk_gecerli_dosya(self):
        d = Path(tempfile.mkdtemp())
        bozuk = d / "bos.json"
        bozuk.write_text("{}")
        iyi = d / "iyi.json"
        iyi.write_text('{"url": "http://127.0.0.1:49374/", "password": "p1"}')
        self.assertEqual(OC._servis_bilgisi([str(bozuk), str(iyi)]), ("http://127.0.0.1:49374", "p1"))
        self.assertIsNone(OC._servis_bilgisi([str(bozuk), str(d / "yok.json")]))

    def test_http_parola_hata_mesajina_girmez(self):
        # Erişilemeyen adres: mesaj yalnız hata türünü söyler, parolayı asla taşımaz.
        def ac(yol):
            raise OC.ServisHata("servis isteği başarısız (URLError)")
        with self.assertRaises(OC.ServisHata) as c:
            OC.servis_aktif_listesi(ac=ac)
        self.assertNotIn("p1", str(c.exception))


if __name__ == "__main__":
    unittest.main()
