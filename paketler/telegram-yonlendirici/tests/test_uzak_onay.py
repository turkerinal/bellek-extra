"""Uzak onay (protokol v2): bellek'in onay isteklerini Telegram'dan düğmeyle, düğme + PIN tuş takımıyla ya da (bellek 0.91–0.92)
düğme + 4 haneli kodla yanıtlama.

Gerçek Telegram ya da ağ yok: sahte Telegram istemcisi ve geçici dizinde gerçek bir AF_UNIX soketiyle çalışan
sahte bellek motoru kullanılır. Ortam değişkenleri yalnız geçici dizinleri gösterir. v2'de duyuruyu bellek
kendisi gönderir; testler motorun mesajındaki düğmeye basılmış gibi "uo2|<id>|e|<anahtar>" geri çağrısı yollar."""

import json
import os
import secrets
import socket
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from test_denetim import Ortam

from yonlendirici import uzak_onay as U

OZET = "ab" * 32
KIMLIK = "0123456789abcdef0123456789abcdef"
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
        self.env = mock.patch.dict(os.environ, {"BELLEK_UZAK_ONAY_AYAR": str(self.ayar_dosyasi),
                                                "BELLEK_UZAK_ONAY_DIZIN": str(self.kuyruk)})
        self.env.start()
        self.silinen = []
        self.tg.mesaj_sil = lambda chat, mid: self.silinen.append((chat, mid))
        self.cevaplar = []
        self.tg.cevapla = lambda cid, metin=None: self.cevaplar.append(metin)
        self.motorlar = []

    def tearDown(self):
        for m in self.motorlar:
            m.kapat()
        self.env.stop()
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

    def yaz_mesaj(self, metin, chat=42, kim=7):
        UzakOnayOrtam._uid += 1
        self.bot.isle({"update_id": UzakOnayOrtam._uid,
                       "message": {"message_id": UzakOnayOrtam._uid, "chat": {"id": chat, "type": "private"},
                                   "from": {"id": kim}, "text": metin}})
        self.bekle()
        return UzakOnayOrtam._uid

    def kod_adimina_gel(self, yanitlar):
        self.etkinlestir()
        self.istek_yaz(seviye="kod", yanitlar=[{"sonuc": "kod_gonderildi"}] + list(yanitlar))
        self.bas("e")
        self.assertIn(42, self.bot.uzak_onay.kod_bekleyen)
        return self.motor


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
            "3" * 32: {"seviye": "bilinmeyen"},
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

    def test_islenirken_gelen_basis_sirada_bekler(self):
        self.etkinlestir()
        self.istek_yaz(yanitlar=[{"sonuc": "onaylandi"}])
        self.bot.uzak_onay.isleniyor[KIMLIK] = []  # önceki basış hâlâ iletiliyor
        self.bas("e")
        self.assertEqual(self.motor.alinan, [])  # şimdi gitmez: önceki basışı işleyen iş parçacığı sırayla iletir
        self.assertEqual(len(self.bot.uzak_onay.isleniyor[KIMLIK]), 1)
        self.assertEqual(self.cevaplar, [])

    def test_sira_doluysa_basis_duser(self):
        self.etkinlestir()
        self.istek_yaz(yanitlar=[{"sonuc": "onaylandi"}])
        self.bot.uzak_onay.isleniyor[KIMLIK] = [None] * U.SIRA_AZAMI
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
        self.assertNotIn(KOD, disk)
        for dosya in self.kok.rglob("*"):
            if dosya.is_file():
                icerik = dosya.read_bytes()
                self.assertNotIn(ANAHTAR_E.encode(), icerik, dosya)
                self.assertNotIn(KOD.encode(), icerik, dosya)

    def test_yanlis_kod_kalan_deneme_ile_surer(self):
        motor = self.kod_adimina_gel([{"sonuc": "yanlis_kod", "kalan_deneme": 2}, {"sonuc": "onaylandi"}])
        self.yaz_mesaj("1111")
        self.assertIn("Kod yanlış. Kalan deneme: 2", self.tg.giden[-1]["metin"])
        self.assertIn(42, self.bot.uzak_onay.kod_bekleyen)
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

    def test_iptal_adimi_birakir(self):
        motor = self.kod_adimina_gel([{"sonuc": "onaylandi"}])
        self.yaz_mesaj("/iptal")
        self.assertEqual(self.bot.uzak_onay.kod_bekleyen, {})
        self.assertIn("Kod adımı iptal edildi", self.tg.giden[-1]["metin"])
        self.assertEqual(len(motor.alinan), 1)  # yalnız düğme kararı
        self.assertFalse(self.bot.uzak_onay.mesaj_yakala({"text": KOD, "chat": {"id": 42}, "message_id": 1}))

    def test_suresi_dolan_adim_duser(self):
        motor = self.kod_adimina_gel([{"sonuc": "onaylandi"}])
        self.bot.uzak_onay.kod_bekleyen[42]["bitis"] = time.time() - 1
        self.bot.uzak_onay.tik()
        self.assertEqual(self.bot.uzak_onay.kod_bekleyen, {})
        self.assertIn("Kod adımının süresi doldu", self.tg.giden[-1]["metin"])
        self.assertFalse(self.bot.uzak_onay.mesaj_yakala({"text": KOD, "chat": {"id": 42}, "message_id": 1}))
        self.assertEqual(len(motor.alinan), 1)

    def test_suresi_dolan_adim_mesajda_da_duser(self):
        self.kod_adimina_gel([{"sonuc": "onaylandi"}])
        self.bot.uzak_onay.kod_bekleyen[42]["bitis"] = time.time() - 1
        self.assertFalse(self.bot.uzak_onay.mesaj_yakala({"text": KOD, "chat": {"id": 42}, "message_id": 1}))
        self.assertEqual(self.bot.uzak_onay.kod_bekleyen, {})
        self.assertEqual(self.silinen, [])

    def test_adim_bitisi_istegin_bitisidir(self):
        self.etkinlestir()
        bitis = time.time() + 30
        self.istek_yaz(seviye="kod", yanitlar=[{"sonuc": "kod_gonderildi"}], bitis=bitis)
        self.bas("e")
        self.assertEqual(self.bot.uzak_onay.kod_bekleyen[42]["bitis"], bitis)

    def test_kod_olmayan_mesajlar_normal_akar(self):
        motor = self.kod_adimina_gel([{"sonuc": "onaylandi"}])
        for metin in ("merhaba", "12345", "123", "12 34", "abcd", "١٢٣٤", "/son", "4815\n1"):
            self.assertFalse(self.bot.uzak_onay.mesaj_yakala({"text": metin, "chat": {"id": 42}, "message_id": 1}),
                             metin)
        self.assertFalse(self.bot.uzak_onay.mesaj_yakala({"caption": KOD, "chat": {"id": 42}, "message_id": 1}))
        self.assertIn(42, self.bot.uzak_onay.kod_bekleyen)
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
        self.bot.uzak_onay.kod_bekleyen[42]["gonderiliyor"] = True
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
        self.assertIn(42, self.bot.uzak_onay.kod_bekleyen)


def tus_anahtari(i: int) -> str:
    return f"tus{i:019d}"  # 22 karakter, token_urlsafe(16) alfabesinde


class PinTest(UzakOnayOrtam):
    """bellek 0.93.0+ (S-144): geri alınamaz işlerde Onayla'dan sonra motor PIN tuş takımı gönderir; tuşlar da
    "uo2|<id>|e|<anahtar>" düğmesidir."""

    def test_pin_seviyesi_kabul_edilir_ve_onayla_iletilir(self):
        self.etkinlestir()
        self.istek_yaz(seviye="pin", yanitlar=[{"sonuc": "pin_istendi", "kalan_deneme": 3}])
        self.assertIsNotNone(U.istek_bul(KIMLIK))
        self.bas("e")
        self.assertEqual(self.motor.alinan, [{"surum": 2, "id": KIMLIK, "karar": "evet", "anahtar": ANAHTAR_E,
                                              "sohbet": 42}])
        self.assertEqual(self.cevaplar, [U.DUGME_NOTLARI["pin_istendi"]])
        self.assertEqual(self.bot.uzak_onay.kod_bekleyen, {})  # PIN mesajla yazılmaz: kod adımı açılmaz

    def test_tuslar_sirayla_iletilir_yalniz_hane_sayisi_gorunur(self):
        self.etkinlestir()
        yanitlar = [{"sonuc": "pin_istendi", "kalan_deneme": 3}] + \
                   [{"sonuc": "tus", "hane": i} for i in range(1, 7)] + [{"sonuc": "onaylandi"}]
        self.istek_yaz(seviye="pin", yanitlar=yanitlar)
        self.bas("e")
        for i in range(7):
            self.bas("e", anahtar=tus_anahtari(i))
        self.assertEqual([a["anahtar"] for a in self.motor.alinan], [ANAHTAR_E] + [tus_anahtari(i) for i in range(7)])
        self.assertEqual(self.cevaplar[1], "🔐 ● (1 hane)")
        self.assertEqual(self.cevaplar[6], "🔐 ●●●●●● (6 hane)")
        self.assertEqual(self.cevaplar[-1], "✅ Onaylandı.")
        for c in self.cevaplar:
            self.assertFalse(any(ch.isdigit() for ch in c.split("(")[0]), c)  # rakam gösterilmez
        self.assertEqual(self.bot.uzak_onay.isleniyor, {})

    def test_hizli_basislar_dusmez_sirasi_korunur(self):
        self.etkinlestir()
        n = 8
        self.istek_yaz(seviye="pin", yanitlar=[{"sonuc": "tus", "hane": i % 13} for i in range(1, n + 1)])
        uo = self.bot.uzak_onay
        engel = threading.Event()
        asil = U.karar_gonder

        def yavas(*a, **k):
            engel.wait(2)
            return asil(*a, **k)
        with mock.patch.object(U, "karar_gonder", yavas):
            for i in range(n):  # ilk basış iletilirken gelenler sıraya girer
                UzakOnayOrtam._uid += 1
                self.bot.isle({"update_id": UzakOnayOrtam._uid,
                               "callback_query": {"id": f"c{i}", "data": f"uo2|{KIMLIK}|e|{tus_anahtari(i)}",
                                                  "from": {"id": 7}, "message": {"message_id": 9, "chat": {"id": 42}}}})
            self.assertEqual(len(uo.isleniyor[KIMLIK]), n - 1)
            engel.set()
            self.bekle()
        self.assertEqual([a["anahtar"] for a in self.motor.alinan], [tus_anahtari(i) for i in range(n)])
        self.assertNotIn("İşleniyor…", self.cevaplar)
        self.assertEqual(len(self.cevaplar), n)
        self.assertEqual(uo.isleniyor, {})

    def test_yanlis_pin_kalan_deneme_gosterilir(self):
        self.etkinlestir()
        self.istek_yaz(seviye="pin", yanitlar=[{"sonuc": "yanlis_pin", "kalan_deneme": 2},
                                               {"sonuc": "yanlis_pin", "kalan_deneme": 0}])
        self.bas("e", anahtar=tus_anahtari(1))
        self.bas("e", anahtar=tus_anahtari(2))
        self.assertEqual(self.cevaplar[0], "❌ Yanlış PIN. Kalan deneme: 2.")
        self.assertIn("deneme hakkı bitti", self.cevaplar[1])

    def test_bozuk_hane_gosterilmez(self):
        self.assertEqual(U.dugme_notu({"sonuc": "tus", "hane": 0}), "🔐 PIN boş.")
        self.assertEqual(U.dugme_notu({"sonuc": "tus"}), "🔐 Tuş alındı.")
        self.etkinlestir()
        self.istek_yaz(seviye="pin", yanitlar=[{"sonuc": "tus", "hane": 999}, {"sonuc": "tus", "hane": "3"}])
        self.bas("e", anahtar=tus_anahtari(1))
        self.bas("e", anahtar=tus_anahtari(2))
        self.assertEqual(self.cevaplar, ["🔐 Tuş alındı."] * 2)

    def test_reddet_tus_takiminda_da_iletilir(self):
        self.etkinlestir()
        self.istek_yaz(seviye="pin", yanitlar=[{"sonuc": "pin_istendi"}, {"sonuc": "reddedildi"}])
        self.bas("e")
        self.bas("h")
        self.assertEqual([a["karar"] for a in self.motor.alinan], ["evet", "hayir"])
        self.assertEqual(self.cevaplar[-1], "❌ Reddedildi.")

    def test_bir_basisin_hatasi_sirayi_kilitlemez(self):
        self.etkinlestir()
        self.istek_yaz(seviye="pin", yanitlar=[{"sonuc": "tus", "hane": 1}])
        uo = self.bot.uzak_onay
        with mock.patch.object(U, "karar_gonder", side_effect=RuntimeError("x")):
            self.bas("e", anahtar=tus_anahtari(1))
        self.assertEqual(uo.isleniyor, {})
        self.bas("e", anahtar=tus_anahtari(2))
        self.assertEqual(self.cevaplar[-1], "🔐 ● (1 hane)")

    def test_tus_anahtari_diske_ve_gunluge_yazilmaz(self):
        self.etkinlestir()
        self.istek_yaz(seviye="pin", yanitlar=[{"sonuc": "pin_istendi"}, {"sonuc": "tus", "hane": 1},
                                               {"sonuc": "onaylandi"}])
        self.bas("e")
        self.bas("e", anahtar=tus_anahtari(5))
        self.bas("e", anahtar=tus_anahtari(6))
        for dosya in Path(self.tmp.name).rglob("*"):
            if dosya.is_file() and dosya.suffix in (".json", ".jsonl", ".log", ".txt"):
                icerik = dosya.read_text(errors="ignore")
                self.assertNotIn(ANAHTAR_E, icerik, dosya)
                self.assertNotIn(tus_anahtari(5), icerik, dosya)


class YardimTest(unittest.TestCase):
    def test_yardim_konusu(self):
        from yonlendirici.bot import YARDIM, Bot
        self.assertIn("/yardim uzak", YARDIM)
        metin = Bot.yardim_metni("uzak onay")
        self.assertIn("bellek uzak-onay kur", metin)
        self.assertIn("PIN tuş takımı", metin)
        self.assertIn("mesaj olarak yazmayın", metin)
        self.assertIn("4 haneli", metin)  # bellek 0.91–0.92 ile uyum notu


class MotorYoluTest(unittest.TestCase):
    """bellek 0.89.0+ (S-141): ayar root'a ait sabit /etc yolunda, kuyruk hesabın ev dizininde; XDG/HOME taşımaz."""

    def test_varsayilan_yollar_motorla_ayni(self):
        temiz = {k: v for k, v in os.environ.items() if k not in ("BELLEK_UZAK_ONAY_AYAR", "BELLEK_UZAK_ONAY_DIZIN")}
        temiz.update({"XDG_CONFIG_HOME": "/tmp/yok-config", "XDG_STATE_HOME": "/tmp/yok-state", "HOME": "/tmp/yok-ev"})
        with mock.patch.dict(os.environ, temiz, clear=True):
            self.assertEqual(U.ayar_yolu(), Path("/etc/bellek-uzak-onay.json"))
            kuyruk = U.kuyruk_dizini()
        self.assertEqual(kuyruk, U._ev() / ".local" / "state" / "bellek" / "uzak-onay")
        self.assertNotIn("yok-", str(kuyruk))


if __name__ == "__main__":
    unittest.main()
