"""Uzak onay (protokol v2): bellek'in onay isteklerini Telegram'dan düğmeyle ya da düğme + PIN tuş takımıyla yanıtlama.

Gerçek Telegram ya da ağ yok: sahte Telegram istemcisi ve geçici dizinde gerçek bir AF_UNIX soketiyle çalışan
sahte bellek motoru kullanılır. Yollar yalnız süreç içinde taklit edilir (ortam değişkeni taşıyamaz). v2'de duyuruyu bellek
kendisi gönderir; testler motorun mesajındaki düğmeye basılmış gibi "uo2|<id>|e|<anahtar>" geri çağrısı yollar."""

import json
import os
import secrets
import socket
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from test_denetim import Ortam

from yonlendirici import uzak_onay as U

OZET = "ab" * 32
KIMLIK = "0123456789abcdef0123456789abcdef"
IKINCI = "fedcba9876543210fedcba9876543210"
ANAHTAR_E = "4EFNpe5hvqKmuXPz_aX9hA"  # secrets.token_urlsafe(16) biçimi: 22 karakter
ANAHTAR_H = "t0a75lpwTfc_-_7ShvF0kw"
KOD = "4815"


class SahteMotor:
    """İsteğin soketini dinler; gelen her JSON satırını kaydeder, sıradaki hazır yanıtı döner."""

    def __init__(self, yol: Path, yanitlar):
        self.yol, self.yanitlar, self.alinan = str(yol), list(yanitlar), []
        self.s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.s.bind(self.yol)
        self.s.listen(4)
        self.s.settimeout(0.2)
        self.dur = threading.Event()
        self.t = threading.Thread(target=self._dongu, daemon=True)
        self.t.start()

    def _dongu(self):
        while not self.dur.is_set():
            try:
                b, _ = self.s.accept()
            except (socket.timeout, OSError):
                continue
            with b:
                b.settimeout(2)
                veri = b""
                while b"\n" not in veri:
                    p = b.recv(4096)
                    if not p:
                        break
                    veri += p
                self.alinan.append(json.loads(veri.split(b"\n")[0]))
                yanit = self.yanitlar.pop(0) if self.yanitlar else {"sonuc": "gecersiz"}
                b.sendall(json.dumps(yanit).encode() + b"\n")

    def kapat(self):
        self.dur.set()
        self.t.join(2)
        self.s.close()


class UzakOnayOrtam(Ortam):
    def setUp(self):
        super().setUp()
        self.kok = Path(self.tmp.name)
        self.kuyruk = self.kok / "kuyruk"
        self.kuyruk.mkdir()
        self.ayar_dosyasi = self.kok / "uzak-onay.json"
        for ad, yeni in (("AYAR_YOLU", str(self.ayar_dosyasi)), ("AYAR_SAHIBI", os.getuid()),
                         ("kuyruk_dizini", lambda: self.kuyruk)):
            m = mock.patch.object(U, ad, yeni)
            m.start()
            self.addCleanup(m.stop)
        self.silinen = []
        self.tg.mesaj_sil = lambda chat, mid: self.silinen.append((chat, mid))
        self.cevaplar = []
        self.tg.cevapla = lambda cid, metin=None: self.cevaplar.append(metin)
        self.motorlar = []

    def tearDown(self):
        for m in self.motorlar:
            m.kapat()
        super().tearDown()

    def etkinlestir(self, sohbetler=(42,), etkin=True, surum=2):
        self.ayar_dosyasi.write_text(json.dumps({"surum": surum, "etkin": etkin, "sohbetler": list(sohbetler),
                                                 "omur_sn": 600, "token": "123456:gizli-token-okunmaz"}))

    def istek_yaz(self, kimlik=KIMLIK, seviye="dugme", yanitlar=(), **ek):
        soket = self.kuyruk / f"{kimlik[:6]}.sock"
        if yanitlar is not None:
            self.motor = SahteMotor(soket, yanitlar)
            self.motorlar.append(self.motor)
        simdi = time.time()
        v = {"surum": 2, "id": kimlik, "baslik": "Kasa commit onayı", "metin": "log/2026-12-06.jsonl yazılacak",
             "baglam": {"komut": "commit"}, "seviye": seviye, "olusturma": simdi, "bitis": simdi + 300,
             "soket": str(soket), "ozet_sha256": OZET}
        v.update(ek)
        p = self.kuyruk / f"istek-{kimlik}.json"
        p.write_text(json.dumps(v))
        return p

    def bekle(self):
        son = time.time() + 5
        while time.time() < son and any(t.is_alive() for t in self.bot.izleyiciler):
            for t in list(self.bot.izleyiciler):
                t.join(0.1)

    _uid = 1000

    def bas_veri(self, veri, chat=42, kim=7, mid=500):
        UzakOnayOrtam._uid += 1
        self.bot.isle({"update_id": UzakOnayOrtam._uid,
                       "callback_query": {"id": "c", "data": veri, "from": {"id": kim},
                                          "message": {"message_id": mid, "chat": {"id": chat}}}})
        self.bekle()

    def bas(self, secim="e", kimlik=KIMLIK, anahtar=None, **k):
        anahtar = anahtar or (ANAHTAR_E if secim == "e" else ANAHTAR_H)
        self.bas_veri(f"uo2|{kimlik}|{secim}|{anahtar}", **k)

    def yaz_mesaj(self, metin, chat=42, kim=7, yanit=None):
        UzakOnayOrtam._uid += 1
        self.bot.isle({"update_id": UzakOnayOrtam._uid,
                       "message": {"message_id": UzakOnayOrtam._uid, "chat": {"id": chat, "type": "private"},
                                   "from": {"id": kim}, "text": metin,
                                   **({"reply_to_message": yanit} if yanit else {})}})
        self.bekle()
        return UzakOnayOrtam._uid

    def kod_adimina_gel(self, yanitlar):
        self.etkinlestir()
        self.istek_yaz(seviye="kod", yanitlar=[{"sonuc": "kod_gonderildi"}] + list(yanitlar))
        self.bas("e")
        self.assertIn(KIMLIK, self.bot.uzak_onay.kod_bekleyen)
        return self.motor


class GuvenKaynagiTest(unittest.TestCase):
    """bellek 0.89 (S-141): ayar root'a ait sabit dosyadır; ortam onu ve kuyruğu taşıyamaz."""

    def test_yollar_ortamla_degismez(self):
        with mock.patch.dict(os.environ):
            for k in ("BELLEK_UZAK_ONAY_AYAR", "BELLEK_UZAK_ONAY_DIZIN", "XDG_CONFIG_HOME", "XDG_STATE_HOME"):
                os.environ.pop(k, None)
            once = (U.ayar_yolu(), U.kuyruk_dizini())
        with mock.patch.dict(os.environ, {"BELLEK_UZAK_ONAY_AYAR": "/x/a", "BELLEK_UZAK_ONAY_DIZIN": "/x/q",
                                          "XDG_CONFIG_HOME": "/x", "XDG_STATE_HOME": "/x", "HOME": "/x"}):
            self.assertEqual((U.ayar_yolu(), U.kuyruk_dizini()), once)
        self.assertEqual(str(once[0]), "/etc/bellek-uzak-onay.json")

    def test_guvenilmez_dosya_kapali(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "uzak-onay.json"
            p.write_text(json.dumps({"etkin": True, "sohbetler": [42]}))
            p.chmod(0o640)
            with mock.patch.object(U, "AYAR_YOLU", str(p)):
                self.assertFalse(U.motor_ayari()[0] and os.getuid() != 0)  # sahibi root değil
                with mock.patch.object(U, "AYAR_SAHIBI", os.getuid()):
                    self.assertEqual(U.motor_ayari(), (True, frozenset({42})))
                    p.chmod(0o660)
                    self.assertFalse(U.motor_ayari()[0])
                    p.chmod(0o640)
                    asil = p.with_name("asil")
                    p.rename(asil)
                    p.symlink_to(asil)
                    self.assertFalse(U.motor_ayari()[0])


class AyarSurumuTest(UzakOnayOrtam):
    def test_surum_yoksa_kabul_baska_surumse_kapali(self):
        for surum, beklenen in ((None, True), (2, True), (1, False), (3, False), ("2", False), (True, False)):
            v = {"etkin": True, "sohbetler": [42]}
            if surum is not None:
                v["surum"] = surum
            self.ayar_dosyasi.write_text(json.dumps(v))
            self.assertEqual(U.motor_ayari()[0], beklenen, surum)

    def test_ust_dizin_baskasinin_yazabildigi_yerse_kapali(self):
        self.etkinlestir()
        self.assertTrue(U.motor_ayari()[0])
        eski = self.kok.stat().st_mode & 0o777
        self.kok.chmod(0o777)
        try:
            self.assertFalse(U.motor_ayari()[0])
        finally:
            self.kok.chmod(eski)

    def test_kullanici_ad_alaninda_kapali(self):
        """`unshare -rm` içinde kullanıcı kendi dosyasını uid 0 gösterebilir: sahiplik orada bir şey kanıtlamaz."""
        self.etkinlestir()
        with mock.patch.object(U, "_ilk_ad_alani", lambda: False):
            self.assertFalse(U.motor_ayari()[0])


class PinTest(UzakOnayOrtam):
    """PIN tuş takımı: tuşlar da "e" düğmesidir; sıra bozulmaz, hiçbiri düşmez, PIN mesaj olarak asistana gitmez."""

    def tus(self, n):
        return f"{n:02d}" + "t" * 20

    def bas_hizli(self, anahtarlar):
        """Telegram'ın tek güncelleme yığınında getirdiği art arda basışlar: arada beklenmez."""
        for a in anahtarlar:
            UzakOnayOrtam._uid += 1
            self.bot.isle({"update_id": UzakOnayOrtam._uid,
                           "callback_query": {"id": "c", "data": f"uo2|{KIMLIK}|e|{a}", "from": {"id": 7},
                                              "message": {"message_id": 501, "chat": {"id": 42}}}})
        self.bekle()

    def test_tus_takimi_sonuclari(self):
        self.etkinlestir()
        self.istek_yaz(seviye="pin", yanitlar=[{"sonuc": "pin_istendi", "kalan_deneme": 3}, {"sonuc": "tus", "hane": 1},
                                               {"sonuc": "tus", "hane": 2}, {"sonuc": "yanlis_pin", "kalan_deneme": 2},
                                               {"sonuc": "onaylandi"}])
        self.bas("e")
        for n in range(4):
            self.bas("e", anahtar=self.tus(n))
        self.assertIn("Tuş takımı", self.cevaplar[0])
        self.assertEqual(self.cevaplar[1:3], ["•", "••"])
        self.assertIn("PIN yanlış. Kalan deneme: 2", self.cevaplar[3])
        self.assertEqual(self.cevaplar[4], "✅ Onaylandı.")
        self.assertEqual([a["anahtar"] for a in self.motor.alinan], [ANAHTAR_E] + [self.tus(n) for n in range(4)])
        self.assertTrue(all(a["karar"] == "evet" for a in self.motor.alinan))
        self.assertEqual(self.bot.uzak_onay.kod_bekleyen, {})

    def test_hizli_basislar_sirayla_ve_eksiksiz(self):
        self.etkinlestir()
        tuslar = [self.tus(n) for n in (1, 1, 2, 3, 3, 3, 4, 9)]  # aynı rakam art arda da sayılır
        self.istek_yaz(seviye="pin", yanitlar=[{"sonuc": "tus", "hane": n + 1} for n in range(len(tuslar))])
        self.bas_hizli(tuslar)
        self.assertEqual([a["anahtar"] for a in self.motor.alinan], tuslar)
        self.assertNotIn("İşleniyor…", self.cevaplar)
        self.assertEqual(self.bot.uzak_onay.isleniyor, set())

    def test_cift_onayla_tek_tus_takimi_acar(self):
        self.etkinlestir()
        self.istek_yaz(seviye="pin", yanitlar=[{"sonuc": "pin_istendi"}, {"sonuc": "pin_istendi"}])
        asil = U.karar_gonder

        def yavas(*a, **k):
            time.sleep(0.2)
            return asil(*a, **k)
        with mock.patch.object(U, "karar_gonder", yavas):
            self.bas_hizli([ANAHTAR_E, ANAHTAR_E])
        self.assertEqual(len(self.motor.alinan), 1)

    def test_sohbete_yazilan_pin_silinir_asistana_gitmez(self):
        self.etkinlestir()
        self.istek_yaz(seviye="pin", yanitlar=[{"sonuc": "pin_istendi"}, {"sonuc": "onaylandi"}])
        oc_once = list(self.oc.gonderilen)
        with mock.patch("yonlendirici.bot.gunluk") as g:
            self.bas("e")
            mid = self.yaz_mesaj(" 482915 ")
        self.assertEqual(self.oc.gonderilen, oc_once)
        self.assertIn((42, mid), self.silinen)
        self.assertIn("tuş takımı", self.tg.giden[-1]["metin"])
        self.assertNotIn("482915", self.tg.giden[-1]["metin"] + " ".join(str(c) for c in g.call_args_list))
        self.assertEqual(len(self.motor.alinan), 1)  # mesajdaki PIN motora iletilmez
        self.yaz_mesaj("merhaba")  # başka mesaj normal akar
        self.assertGreater(len(self.oc.gonderilen), len(oc_once))
        self.bas("e", anahtar=self.tus(1))  # karar verildi: koruma kalkar
        self.assertFalse(self.bot.uzak_onay.mesaj_yakala({"text": "482915", "chat": {"id": 42}, "message_id": 9}))

    def test_istek_kapaninca_rakam_mesaji_normal_akar(self):
        self.etkinlestir()
        p = self.istek_yaz(seviye="pin", yanitlar=[{"sonuc": "pin_istendi"}])
        self.bas("e")
        p.unlink()  # masaüstünden karar verildi
        self.assertFalse(self.bot.uzak_onay.mesaj_yakala({"text": "482915", "chat": {"id": 42}, "message_id": 9}))

    def test_uzun_onay_metni_de_bulunur(self):
        """Motor 14.000 karaktere kadar kesmeden sorar; JSON kaçışlarıyla dosya 64 KB'ı aşabilir."""
        self.etkinlestir()
        p = self.istek_yaz(yanitlar=None, metin="ğ" * 14000)
        self.assertGreater(p.stat().st_size, 64 * 1024)
        self.assertIsNotNone(U.istek_bul(KIMLIK))


class KapaliTest(UzakOnayOrtam):
    def test_ayar_yoksa_dugme_hicbir_sey_yapmaz(self):
        self.istek_yaz(yanitlar=[{"sonuc": "onaylandi"}])
        self.bas("e")
        self.assertEqual(self.motor.alinan, [])
        self.assertEqual(self.cevaplar, [None])
        self.assertEqual(U.motor_ayari(), (False, frozenset()))

    def test_etkin_false_bozuk_ya_da_v1_ayar_kapali(self):
        self.istek_yaz(yanitlar=[{"sonuc": "onaylandi"}])
        self.etkinlestir(etkin=False)
        self.bas("e")
        self.ayar_dosyasi.write_text("{bozuk")
        self.bas("e")
        self.etkinlestir(surum=1)  # v1 (PIN'li) ayar: kurulum yeniden gerekir
        self.bas("e")
        self.ayar_dosyasi.write_text(json.dumps({"surum": 2, "etkin": "true", "sohbetler": [42]}))
        self.bas("e")
        self.assertEqual(self.motor.alinan, [])
        self.assertEqual(self.tg.giden, [])

    def test_token_alani_okunmaz(self):
        self.etkinlestir()
        self.assertEqual(U.motor_ayari(), (True, frozenset({42})))

    def test_bot_ayari_false_ise_bakmaz(self):
        self.etkinlestir()
        self.istek_yaz(yanitlar=[{"sonuc": "onaylandi"}])
        self.ayar["uzak_onay"] = False
        self.bas("e")
        self.assertEqual(self.motor.alinan, [])
        self.assertEqual(self.cevaplar, [None])

    def test_bot_ayari_kapaninca_kod_adimi_duser(self):
        motor = self.kod_adimina_gel([{"sonuc": "onaylandi"}])
        self.ayar["uzak_onay"] = False
        self.assertFalse(self.bot.uzak_onay.mesaj_yakala({"text": KOD, "chat": {"id": 42}, "message_id": 1}))
        self.assertEqual(self.bot.uzak_onay.kod_bekleyen, {})
        self.assertEqual(len(motor.alinan), 1)

    def test_varsayilan_ayarda_anahtar_acik_ama_motor_izler(self):
        from yonlendirici import ayar as A
        self.assertIs(A.VARSAYILAN["uzak_onay"], True)


class DugmeTest(UzakOnayOrtam):
    def test_onayla_anahtarla_iletilir(self):
        self.etkinlestir()
        self.istek_yaz(yanitlar=[{"sonuc": "onaylandi"}])
        self.bas("e")
        self.assertEqual(self.motor.alinan, [{"surum": 2, "id": KIMLIK, "karar": "evet", "anahtar": ANAHTAR_E,
                                              "sohbet": 42}])
        self.assertEqual(self.cevaplar, ["✅ Onaylandı."])
        self.assertEqual(self.tg.giden, [])  # duyuruyu ve sonucu bellek kendi mesajında yazar
        self.assertEqual(self.bot.uzak_onay.kod_bekleyen, {})

    def test_reddet_anahtarla_iletilir(self):
        self.etkinlestir()
        self.istek_yaz(yanitlar=[{"sonuc": "reddedildi"}])
        self.bas("h")
        self.assertEqual(self.motor.alinan, [{"surum": 2, "id": KIMLIK, "karar": "hayir", "anahtar": ANAHTAR_H,
                                              "sohbet": 42}])
        self.assertEqual(self.cevaplar, ["❌ Reddedildi."])

    def test_motor_sonuclari_kisa_gosterilir(self):
        self.etkinlestir()
        self.istek_yaz(yanitlar=[{"sonuc": "kilitli"}, {"sonuc": "gecersiz"}, {"sonuc": "bilinmeyen"}])
        for _ in range(3):
            self.bas("e")
        self.assertIn("kilitli", self.cevaplar[0])
        self.assertIn("geçersiz", self.cevaplar[1])
        self.assertIn("geçersiz", self.cevaplar[2])

    def test_gercek_anahtar_bicimi_ve_64_bayt(self):
        anahtar = secrets.token_urlsafe(16)
        veri = f"uo2|{KIMLIK}|e|{anahtar}"
        self.assertLessEqual(len(veri.encode()), 64)
        self.assertEqual(U.dugme_ayristir(veri), (KIMLIK, "e", anahtar))
        for bozuk in (f"uo2|{KIMLIK}|x|{anahtar}", f"uo2|{KIMLIK}|e|kisa", f"uo2|{KIMLIK[:-1]}|e|{anahtar}",
                      f"uo2|{KIMLIK}|e|{anahtar}|fazla", f"uo2|{KIMLIK}|e|{anahtar[:-1]}|"):
            self.assertIsNone(U.dugme_ayristir(bozuk))

    def test_bozuk_dugme_sokete_gitmez(self):
        self.etkinlestir()
        self.istek_yaz(yanitlar=[{"sonuc": "onaylandi"}])
        self.bas_veri(f"uo2|{KIMLIK}|e|kisa")
        self.bas_veri(f"uo2|{KIMLIK}|e|{ANAHTAR_E}|x")
        self.assertEqual(self.motor.alinan, [])
        self.assertEqual(self.cevaplar, ["Bu onay düğmesi tanınmadı."] * 2)

    def test_istek_dosyasi_yoksa_iletilmez(self):
        self.etkinlestir()
        p = self.istek_yaz(yanitlar=[{"sonuc": "onaylandi"}])
        p.unlink()
        self.bas("e")
        self.assertEqual(self.motor.alinan, [])
        self.assertEqual(self.cevaplar, ["Bu istek artık açık değil."])

    def test_gecersiz_dosyalar_reddedilir(self):
        self.etkinlestir()
        durumlar = {
            "a" * 32: {"surum": 1},
            "b" * 32: {"id": "c" * 32},  # ad ile kimlik uyuşmuyor
            "d" * 32: {"bitis": time.time() - 1},  # süresi geçmiş
            "e" * 32: {"soket": str(self.kok / "dis.sock")},  # kuyruk dışı soket
            "1" * 32: {"soket": str(self.kuyruk / ".." / "dis.sock")},
            "2" * 32: {"ozet_sha256": "kisa"},
            "3" * 32: {"seviye": "parola"},
            "4" * 32: {"bitis": "2026-12-14T10:00:00+03:00"},  # sayı olmayan bitiş
        }
        for kimlik, ek in durumlar.items():
            self.istek_yaz(kimlik=kimlik, yanitlar=None, **ek)
            self.assertIsNone(U.istek_bul(kimlik), kimlik)
        (self.kuyruk / f"istek-{'5' * 32}.json").write_text("{bozuk json")
        self.assertIsNone(U.istek_bul("5" * 32))
        k = "f" * 32
        gercek = self.kok / "gercek.json"
        gercek.write_text(json.dumps({"surum": 2, "id": k, "seviye": "dugme", "bitis": time.time() + 300,
                                      "ozet_sha256": OZET, "soket": str(self.kuyruk / "f.sock")}))
        os.symlink(gercek, self.kuyruk / f"istek-{k}.json")  # bağlantı (symlink)
        self.assertIsNone(U.istek_bul(k))
        self.assertIsNone(U.istek_bul("../" + "0" * 29))

    def test_v1_adlariyla_bitis_ts_de_kabul_edilir(self):
        self.etkinlestir()
        self.istek_yaz(yanitlar=None, bitis="2026-12-14T10:05:00+03:00", bitis_ts=time.time() + 300)
        self.assertIsNotNone(U.istek_bul(KIMLIK))

    def test_izinsiz_sohbet_ve_kullanici_yok_sayilir(self):
        self.etkinlestir(sohbetler=[999])  # motor bu sohbete izin vermiyor
        self.istek_yaz(yanitlar=[{"sonuc": "onaylandi"}])
        self.bas("e")
        self.etkinlestir(sohbetler=[42, 999])
        self.bas("e", chat=999)  # botun eşleşmiş sohbeti değil
        self.bas("e", kim=555)  # eşleşmemiş kullanıcı
        self.assertEqual(self.motor.alinan, [])
        self.assertNotIn("✅ Onaylandı.", self.cevaplar)
        self.bot.uzak_onay.geri_cagri({"id": "c", "data": f"uo2|{KIMLIK}|e|{ANAHTAR_E}",
                                       "message": {"message_id": 1, "chat": {"id": 999}}})
        self.assertEqual(self.motor.alinan, [])

    def test_eski_surum_dugmesi_yalniz_not_dusurur(self):
        self.etkinlestir()
        self.istek_yaz(yanitlar=[{"sonuc": "onaylandi"}])
        self.bas_veri("uo|deadbeef|e")
        self.assertEqual(self.cevaplar, [U.ESKI_SURUM_NOTU])
        self.assertIn("bellek'i güncelleyin", U.ESKI_SURUM_NOTU)
        self.assertEqual(self.motor.alinan, [])
        self.assertEqual(self.tg.giden, [])

    def test_islenirken_ikinci_dokunus_gitmez(self):
        self.etkinlestir()
        self.istek_yaz(yanitlar=[{"sonuc": "onaylandi"}])
        self.bot.uzak_onay.isleniyor.add(KIMLIK)
        self.bas("e")
        self.assertEqual(self.motor.alinan, [])
        self.assertEqual(self.cevaplar, ["İşleniyor…"])


class KodTest(UzakOnayOrtam):
    def test_kod_iletilir_silinir_asistana_gitmez(self):
        oc_once = list(self.oc.gonderilen)
        with mock.patch("yonlendirici.bot.gunluk") as g:
            motor = self.kod_adimina_gel([{"sonuc": "onaylandi"}])
            self.assertIn("Kod gönderildi", self.cevaplar[-1])
            mid = self.yaz_mesaj(f"  {KOD} ")
        self.assertEqual(self.oc.gonderilen, oc_once)  # asistana/OpenCode'a iletilmedi
        self.assertIn((42, mid), self.silinen)
        self.assertEqual(motor.alinan[1], {"surum": 2, "id": KIMLIK, "karar": "kod", "anahtar": ANAHTAR_E,
                                           "kod": KOD, "sohbet": 42})
        self.assertIn("Kod doğru; onaylandı.", self.tg.giden[-1]["metin"])
        self.assertEqual(self.bot.uzak_onay.kod_bekleyen, {})
        gunluk_metni = " ".join(str(c) for c in g.call_args_list)
        self.assertNotIn(KOD, gunluk_metni)
        self.assertNotIn(ANAHTAR_E, gunluk_metni)
        self.assertFalse(any(KOD in x["metin"] or ANAHTAR_E in x["metin"] for x in self.tg.giden))

    def test_anahtar_ve_kod_diske_yazilmaz(self):
        self.kod_adimina_gel([{"sonuc": "yanlis_kod", "kalan_deneme": 2}])
        self.yaz_mesaj(KOD)
        self.bot.durum.kaydet()
        disk = self.yol.read_text()
        self.assertNotIn(ANAHTAR_E, disk)
        # Başka bir sayının (zaman damgası) içinde rastlanan 4 rakam kod değildir.
        kod_re = rf"(?<![\d.]){KOD}(?!\d)"
        self.assertRegex(f'{{"kod": "{KOD}"}}', kod_re)
        self.assertNotRegex(disk, kod_re)
        for dosya in self.kok.rglob("*"):
            if dosya.is_file():
                icerik = dosya.read_bytes()
                self.assertNotIn(ANAHTAR_E.encode(), icerik, dosya)
                self.assertNotRegex(icerik, kod_re.encode(), dosya)

    def test_yanlis_kod_kalan_deneme_ile_surer(self):
        motor = self.kod_adimina_gel([{"sonuc": "yanlis_kod", "kalan_deneme": 2}, {"sonuc": "onaylandi"}])
        self.yaz_mesaj("1111")
        self.assertIn("Kod yanlış. Kalan deneme: 2", self.tg.giden[-1]["metin"])
        self.assertIn(KIMLIK, self.bot.uzak_onay.kod_bekleyen)
        self.yaz_mesaj("2222")
        self.assertEqual([a.get("kod") for a in motor.alinan], [None, "1111", "2222"])
        self.assertIn("onaylandı", self.tg.giden[-1]["metin"])
        self.assertEqual(len(self.silinen), 2)
        self.assertEqual(self.bot.uzak_onay.kod_bekleyen, {})

    def test_yanlis_kod_hak_bitince_ya_da_gecersizde_adim_duser(self):
        self.kod_adimina_gel([{"sonuc": "yanlis_kod", "kalan_deneme": 0}])
        self.yaz_mesaj("1111")
        self.assertEqual(self.bot.uzak_onay.kod_bekleyen, {})
        self.assertIn("deneme hakkı kalmadı", self.tg.giden[-1]["metin"])
        oc_once = list(self.oc.gonderilen)
        self.assertFalse(self.bot.uzak_onay.mesaj_yakala({"text": "2222", "chat": {"id": 42}, "message_id": 1}))
        self.assertEqual(self.oc.gonderilen, oc_once)

    def test_gecersiz_sonuc_adimi_dusurur(self):
        self.kod_adimina_gel([{"sonuc": "gecersiz"}])
        self.yaz_mesaj("1111")
        self.assertEqual(self.bot.uzak_onay.kod_bekleyen, {})
        self.assertIn("geçersiz", self.tg.giden[-1]["metin"])

    # ---------------- birden çok açık istek ----------------
    def iki_adim(self, yanit1=(), yanit2=()):
        self.etkinlestir()
        self.istek_yaz(seviye="kod", yanitlar=[{"sonuc": "kod_gonderildi"}, *yanit1], baslik="Depoyu sil")
        m1 = self.motor
        self.istek_yaz(IKINCI, seviye="kod", yanitlar=[{"sonuc": "kod_gonderildi"}, *yanit2], baslik="Zorla gönder")
        m2 = self.motor
        self.bas("e")
        self.bas("e", kimlik=IKINCI)
        self.assertEqual(set(self.bot.uzak_onay.kod_bekleyen), {KIMLIK, IKINCI})
        return m1, m2, [g for g in self.tg.giden if g["metin"].startswith("🔐 Kod bu istek için")]

    def test_kod_adimi_istegi_adiyla_yazar(self):
        self.kod_adimina_gel([])
        m = self.tg.giden[-1]["metin"]
        for parca in ("Kasa commit onayı", "commit", "log/2026-12-06.jsonl", OZET[:12]):
            self.assertIn(parca, m)

    def test_iki_acik_istekte_duz_kod_hicbirine_iletilmez(self):
        m1, m2, _ = self.iki_adim()
        once = list(self.oc.gonderilen)
        mid = self.yaz_mesaj(KOD)
        self.assertEqual((len(m1.alinan), len(m2.alinan)), (1, 1))
        self.assertEqual(self.oc.gonderilen, once)
        self.assertIn((42, mid), self.silinen)
        self.assertIn("Depoyu sil", self.tg.giden[-1]["metin"])
        self.assertIn("Zorla gönder", self.tg.giden[-1]["metin"])

    def test_iki_acik_istekte_yanitlanan_istege_gider(self):
        m1, m2, iletiler = self.iki_adim(yanit1=[{"sonuc": "onaylandi"}])
        self.yaz_mesaj(KOD, yanit={"message_id": iletiler[0]["id"]})
        self.assertEqual((m1.alinan[-1]["karar"], m1.alinan[-1]["id"]), ("kod", KIMLIK))
        self.assertEqual(len(m2.alinan), 1)
        self.assertEqual(set(self.bot.uzak_onay.kod_bekleyen), {IKINCI})
        self.assertIn("Depoyu sil", self.tg.giden[-1]["metin"])

    def test_bellek_iletisine_yanit_da_o_istege_gider(self):
        m1, m2, _ = self.iki_adim(yanit2=[{"sonuc": "onaylandi"}])
        self.yaz_mesaj(KOD, yanit={"message_id": 900, "reply_markup": {"inline_keyboard": [
            [{"text": "1", "callback_data": f"uo2|{IKINCI}|e|{ANAHTAR_E}"}]]}})
        self.assertEqual(m2.alinan[-1]["karar"], "kod")
        self.assertEqual(len(m1.alinan), 1)

    def test_baska_istegin_iletisine_yanit_acik_adima_kaymaz(self):
        motor = self.kod_adimina_gel([{"sonuc": "onaylandi"}])
        self.yaz_mesaj(KOD, yanit={"message_id": 900, "reply_markup": {"inline_keyboard": [
            [{"text": "1", "callback_data": f"uo2|{IKINCI}|e|{ANAHTAR_E}"}]]}})
        self.assertEqual(len(motor.alinan), 1)
        self.assertIn("iletilmedi", self.tg.giden[-1]["metin"])

    def test_iptal_adimi_birakir(self):
        motor = self.kod_adimina_gel([{"sonuc": "onaylandi"}])
        self.yaz_mesaj("/iptal")
        self.assertEqual(self.bot.uzak_onay.kod_bekleyen, {})
        self.assertIn("Kod adımı iptal edildi", self.tg.giden[-1]["metin"])
        # İstek bellek'te hâlâ açık: kod canlıdır, iptalden sonra yazılırsa da asistana gitmez.
        once = list(self.oc.gonderilen)
        mid = self.yaz_mesaj(KOD)
        self.assertEqual(self.oc.gonderilen, once)
        self.assertIn((42, mid), self.silinen)
        self.assertEqual(len(motor.alinan), 1)  # yalnız düğme kararı

    def test_suresi_dolan_adim_duser(self):
        motor = self.kod_adimina_gel([{"sonuc": "onaylandi"}])
        self.bot.uzak_onay.kod_bekleyen[KIMLIK]["bitis"] = time.time() - 1
        (self.kuyruk / f"istek-{KIMLIK}.json").unlink()
        self.bot.uzak_onay.tik()
        self.assertEqual(self.bot.uzak_onay.kod_bekleyen, {})
        self.assertIn("Kod adımının süresi doldu", self.tg.giden[-1]["metin"])
        self.assertFalse(self.bot.uzak_onay.mesaj_yakala({"text": KOD, "chat": {"id": 42}, "message_id": 1}))
        self.assertEqual(len(motor.alinan), 1)

    def test_suresi_dolan_adim_mesajda_da_duser(self):
        self.kod_adimina_gel([{"sonuc": "onaylandi"}])
        self.bot.uzak_onay.kod_bekleyen[KIMLIK]["bitis"] = time.time() - 1
        (self.kuyruk / f"istek-{KIMLIK}.json").unlink()
        self.assertFalse(self.bot.uzak_onay.mesaj_yakala({"text": KOD, "chat": {"id": 42}, "message_id": 1}))
        self.assertEqual(self.bot.uzak_onay.kod_bekleyen, {})
        self.assertEqual(self.silinen, [])

    def test_adim_bitisi_istegin_bitisidir(self):
        self.etkinlestir()
        bitis = time.time() + 30
        self.istek_yaz(seviye="kod", yanitlar=[{"sonuc": "kod_gonderildi"}], bitis=bitis)
        self.bas("e")
        self.assertEqual(self.bot.uzak_onay.kod_bekleyen[KIMLIK]["bitis"], bitis)

    def test_kod_olmayan_mesajlar_normal_akar(self):
        motor = self.kod_adimina_gel([{"sonuc": "onaylandi"}])
        for metin in ("merhaba", "12345", "123", "12 34", "abcd", "١٢٣٤", "/son", "4815\n1"):
            self.assertFalse(self.bot.uzak_onay.mesaj_yakala({"text": metin, "chat": {"id": 42}, "message_id": 1}),
                             metin)
        self.assertFalse(self.bot.uzak_onay.mesaj_yakala({"caption": KOD, "chat": {"id": 42}, "message_id": 1}))
        self.assertIn(KIMLIK, self.bot.uzak_onay.kod_bekleyen)
        self.assertEqual(len(motor.alinan), 1)
        self.assertEqual(self.silinen, [])
        oc_once = len(self.oc.gonderilen)
        self.yaz_mesaj("merhaba asistan")
        self.assertGreater(len(self.oc.gonderilen), oc_once)  # asistana gitti

    def test_kod_adimi_yokken_dort_hane_normal_akar(self):
        self.etkinlestir()
        self.assertFalse(self.bot.uzak_onay.mesaj_yakala({"text": KOD, "chat": {"id": 42}, "message_id": 1}))

    def test_baska_sohbetin_dort_hanesi_yakalanmaz(self):
        self.kod_adimina_gel([{"sonuc": "onaylandi"}])
        self.assertFalse(self.bot.uzak_onay.mesaj_yakala({"text": KOD, "chat": {"id": 999}, "message_id": 1}))

    def test_motor_listeden_cikarinca_kod_yakalanmaz(self):
        motor = self.kod_adimina_gel([{"sonuc": "onaylandi"}])
        self.etkinlestir(sohbetler=[999])
        self.assertFalse(self.bot.uzak_onay.mesaj_yakala({"text": KOD, "chat": {"id": 42}, "message_id": 1}))
        self.assertEqual(self.bot.uzak_onay.kod_bekleyen, {})
        self.assertEqual(len(motor.alinan), 1)

    def test_denetlenirken_gelen_kod_silinir_iletilmez(self):
        motor = self.kod_adimina_gel([{"sonuc": "onaylandi"}])
        self.bot.uzak_onay.kod_bekleyen[KIMLIK]["gonderiliyor"] = True
        self.assertTrue(self.bot.uzak_onay.mesaj_yakala({"text": KOD, "chat": {"id": 42}, "message_id": 9}))
        self.assertIn((42, 9), self.silinen)
        self.assertIn("hâlâ denetleniyor", self.tg.giden[-1]["metin"])
        self.assertEqual(len(motor.alinan), 1)

    def test_reddet_bekleyen_kod_adimini_birakir(self):
        motor = self.kod_adimina_gel([{"sonuc": "reddedildi"}])
        self.bas("h")
        self.assertEqual(motor.alinan[-1]["karar"], "hayir")
        self.assertEqual(self.bot.uzak_onay.kod_bekleyen, {})

    def test_soket_yoksa_kapandi(self):
        self.assertEqual(U.karar_gonder(str(self.kuyruk / "yok.sock"), {"x": 1}), {"sonuc": "kapandi"})


class KodKlavyeTest(UzakOnayOrtam):
    """0.10.0: PIN düzeyinde (seviye "kod") Onayla'dan sonra motor kodu gönderir; kod yazılı ya da tuş takımıyla girilir.
    Basışlar sırayla ve eksiksiz iletilir; yazılı kod ve tuş takımı aynı adımı paylaşır; kod asistana ASLA gitmez."""

    def tus(self, n):
        return f"{n:02d}" + "t" * 20

    def test_onayla_kod_adimi_acar_tuslar_sirayla_iletilir(self):
        self.etkinlestir()
        self.istek_yaz(seviye="kod", yanitlar=[{"sonuc": "kod_gonderildi", "kalan_deneme": 3},
                                               {"sonuc": "tus", "hane": 1}, {"sonuc": "tus", "hane": 2},
                                               {"sonuc": "onaylandi"}])
        self.bas("e")
        self.assertIn(KIMLIK, self.bot.uzak_onay.kod_bekleyen)
        self.assertIn("Kod gönderildi", self.cevaplar[0])
        for n in range(3):
            self.bas("e", anahtar=self.tus(n))
        self.assertEqual(self.cevaplar[1:3], ["•", "••"])
        self.assertEqual(self.cevaplar[3], "✅ Onaylandı.")
        self.assertEqual([a["anahtar"] for a in self.motor.alinan], [ANAHTAR_E] + [self.tus(n) for n in range(3)])
        self.assertTrue(all(a["karar"] == "evet" for a in self.motor.alinan))
        self.assertEqual(self.bot.uzak_onay.kod_bekleyen, {})  # onaylandı: adım kapandı

    def test_yanlis_kod_tuslarla_adim_surer_hak_bitince_duser(self):
        self.etkinlestir()
        self.istek_yaz(seviye="kod", yanitlar=[{"sonuc": "kod_gonderildi"}, {"sonuc": "yanlis_kod", "kalan_deneme": 2},
                                               {"sonuc": "yanlis_kod", "kalan_deneme": 0}])
        self.bas("e")
        self.bas("e", anahtar=self.tus(1))
        self.assertIn("Kod yanlış. Kalan deneme: 2", self.cevaplar[-1])
        self.assertIn(KIMLIK, self.bot.uzak_onay.kod_bekleyen)
        self.bas("e", anahtar=self.tus(2))
        self.assertIn("deneme hakkı kalmadı", self.cevaplar[-1])
        self.assertEqual(self.bot.uzak_onay.kod_bekleyen, {})

    def test_yazili_kod_tus_takimindan_sonra_da_gecer(self):
        self.etkinlestir()
        self.istek_yaz(seviye="kod", yanitlar=[{"sonuc": "kod_gonderildi"}, {"sonuc": "tus", "hane": 1},
                                               {"sonuc": "onaylandi"}])
        self.bas("e")
        self.bas("e", anahtar=self.tus(1))
        oc_once = list(self.oc.gonderilen)
        mid = self.yaz_mesaj(KOD)
        self.assertEqual(self.oc.gonderilen, oc_once)
        self.assertIn((42, mid), self.silinen)
        self.assertEqual(self.motor.alinan[-1], {"surum": 2, "id": KIMLIK, "karar": "kod", "anahtar": ANAHTAR_E,
                                                 "kod": KOD, "sohbet": 42})

    def test_cift_onayla_ikinci_kod_istemez(self):
        self.etkinlestir()
        self.istek_yaz(seviye="kod", yanitlar=[{"sonuc": "kod_gonderildi"}, {"sonuc": "kod_gonderildi"}])
        asil = U.karar_gonder

        def yavas(*a, **k):
            time.sleep(0.2)
            return asil(*a, **k)
        with mock.patch.object(U, "karar_gonder", yavas):
            for _ in range(2):
                UzakOnayOrtam._uid += 1
                self.bot.isle({"update_id": UzakOnayOrtam._uid,
                               "callback_query": {"id": "c", "data": f"uo2|{KIMLIK}|e|{ANAHTAR_E}", "from": {"id": 7},
                                                  "message": {"message_id": 501, "chat": {"id": 42}}}})
            self.bekle()
        self.assertEqual(len(self.motor.alinan), 1)

    def test_onayla_kod_istemeden_onaylandi_derse_gecersiz_degil_motor_kararidir(self):
        """Botun kararı yok: motor ne derse o. Ama kod adımı açılmaz (kod gönderilmedi)."""
        self.etkinlestir()
        self.istek_yaz(seviye="kod", yanitlar=[{"sonuc": "onaylandi"}])
        self.bas("e")
        self.assertEqual(self.bot.uzak_onay.kod_bekleyen, {})

    def test_bot_yeniden_basladiysa_acik_kod_isteginde_dort_hane_silinir_asistana_gitmez(self):
        """Adım bellekte yok (bot yeniden başladı) ama motor kod isteği açık: yazılan 4 hane canlı kod olabilir; asistana
        gitmemeli."""
        self.etkinlestir()
        self.istek_yaz(seviye="kod", yanitlar=None)
        oc_once = list(self.oc.gonderilen)
        with mock.patch("yonlendirici.bot.gunluk") as g:
            mid = self.yaz_mesaj(KOD)
        self.assertEqual(self.oc.gonderilen, oc_once)
        self.assertIn((42, mid), self.silinen)
        self.assertIn("iletilmedi", self.tg.giden[-1]["metin"])
        self.assertNotIn(KOD, self.tg.giden[-1]["metin"] + " ".join(str(c) for c in g.call_args_list))

    def test_acik_kod_istegi_yoksa_dort_hane_normal_akar(self):
        self.etkinlestir()
        self.istek_yaz(seviye="dugme", yanitlar=None)  # tek dokunuşluk istek kod beklemez
        self.assertFalse(self.bot.uzak_onay.mesaj_yakala({"text": KOD, "chat": {"id": 42}, "message_id": 1}))

    def test_baska_sohbetin_dort_hanesi_acik_istekte_de_yakalanmaz(self):
        self.etkinlestir()
        self.istek_yaz(seviye="kod", yanitlar=None)
        self.assertFalse(self.bot.uzak_onay.mesaj_yakala({"text": KOD, "chat": {"id": 999}, "message_id": 1}))

    def test_yardim_metni_pin_kurmayi_istemez(self):
        from yonlendirici.bot import Bot
        metin = Bot.yardim_metni("uzak onay")
        self.assertNotIn("pin kur", metin)
        self.assertIn("4 haneli", metin)


class TamYetkiTest(UzakOnayOrtam):
    def test_tam_yetki_kod_adimini_atlamaz(self):
        sid = self.bot._asistan_oturumu(None, ac=True, uyar=False) or "ses_cat"
        self.bot.tam_yetki_ver(sid)
        self.bot.tam_yetki_ver("ses_cat")
        motor = self.kod_adimina_gel([{"sonuc": "onaylandi"}])
        for _ in range(3):
            self.bot.uzak_onay.tik()
        self.bekle()
        time.sleep(0.1)
        self.assertEqual([a["karar"] for a in motor.alinan], ["evet"])  # kod kendiliğinden gönderilmez
        self.assertIn(KIMLIK, self.bot.uzak_onay.kod_bekleyen)


class YardimTest(unittest.TestCase):
    def test_yardim_konusu(self):
        from yonlendirici.bot import YARDIM, Bot
        self.assertIn("/yardim uzak", YARDIM)
        metin = Bot.yardim_metni("uzak onay")
        self.assertIn("bellek uzak-onay kur", metin)
        self.assertIn("4 haneli", metin)
        self.assertIn("tuş takımı", metin)


class MotorYoluTest(unittest.TestCase):
    """bellek 0.89.0+ (S-141): ayar root'a ait sabit /etc yolunda, kuyruk hesabın ev dizininde; XDG/HOME taşımaz."""

    def test_varsayilan_yollar_motorla_ayni(self):
        temiz = dict(os.environ, BELLEK_UZAK_ONAY_AYAR="/tmp/yok-ayar", BELLEK_UZAK_ONAY_DIZIN="/tmp/yok-kuyruk")
        temiz.update({"XDG_CONFIG_HOME": "/tmp/yok-config", "XDG_STATE_HOME": "/tmp/yok-state", "HOME": "/tmp/yok-ev"})
        with mock.patch.dict(os.environ, temiz, clear=True):
            self.assertEqual(U.ayar_yolu(), Path("/etc/bellek-uzak-onay.json"))
            kuyruk = U.kuyruk_dizini()
        self.assertEqual(kuyruk, U._ev() / ".local" / "state" / "bellek" / "uzak-onay")
        self.assertNotIn("yok-", str(kuyruk))


if __name__ == "__main__":
    unittest.main()
