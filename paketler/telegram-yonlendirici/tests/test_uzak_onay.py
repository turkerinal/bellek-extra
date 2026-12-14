"""Uzak onay (protokol v1): bellek'in masaüstü onay isteklerini Telegram'dan düğme + PIN ile yanıtlama.

Gerçek Telegram ya da ağ yok: sahte Telegram istemcisi ve geçici dizinde gerçek bir AF_UNIX soketiyle çalışan
sahte bellek motoru kullanılır. Ortam değişkenleri yalnız geçici dizinleri gösterir."""

import json
import os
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

    def etkinlestir(self, sohbetler=(42,), etkin=True):
        self.ayar_dosyasi.write_text(json.dumps({"etkin": etkin, "sohbetler": list(sohbetler),
                                                 "pin_ozeti": "gizli-alan-okunmaz"}))

    def istek_yaz(self, kimlik=KIMLIK, yanitlar=(), **ek):
        soket = self.kuyruk / f"{kimlik[:6]}.sock"
        if yanitlar is not None:
            self.motorlar.append(SahteMotor(soket, yanitlar))
        v = {"surum": 1, "id": kimlik, "baslik": "Kasa commit onayı", "metin": "log/2026-12-06.jsonl yazılacak",
             "baglam": {"komut": "commit", "dosya_sayisi": 2}, "olusturma": "2026-12-13T10:00:00+03:00",
             "bitis": "2026-12-13T10:05:00+03:00", "bitis_ts": time.time() + 300, "ozet_sha256": OZET,
             "soket": str(soket)}
        v.update(ek)
        p = self.kuyruk / f"istek-{kimlik}.json"
        p.write_text(json.dumps(v))
        return p

    def bekle(self):
        son = time.time() + 5
        while time.time() < son and any(t.is_alive() for t in self.bot.izleyiciler):
            for t in list(self.bot.izleyiciler):
                t.join(0.1)

    def duyurular(self):
        return [g for g in self.tg.giden if g.get("dugmeler")
                and any(d["callback_data"].startswith("uo|") for s in g["dugmeler"] for d in s)]

    def bas(self, duyuru, secim, chat=42, kim=7):
        veri = next(d["callback_data"] for s in duyuru["dugmeler"] for d in s if d["callback_data"].endswith("|" + secim))
        UzakOnayOrtam._uid += 1
        self.bot.isle({"update_id": UzakOnayOrtam._uid,
                       "callback_query": {"id": "c", "data": veri, "from": {"id": kim},
                                          "message": {"message_id": duyuru["id"], "chat": {"id": chat}}}})
        self.bekle()

    _uid = 1000

    def yaz_mesaj(self, metin, chat=42, kim=7):
        UzakOnayOrtam._uid += 1
        self.bot.isle({"update_id": UzakOnayOrtam._uid,
                       "message": {"message_id": UzakOnayOrtam._uid, "chat": {"id": chat, "type": "private"},
                                   "from": {"id": kim}, "text": metin}})
        self.bekle()
        return UzakOnayOrtam._uid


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


class VarsayilanKapaliTest(UzakOnayOrtam):
    def test_ayar_yoksa_hicbir_sey_yapmaz(self):
        self.istek_yaz()
        self.bot.uzak_onay.tik()
        self.assertEqual(self.tg.giden, [])
        self.assertEqual(U.motor_ayari(), (False, frozenset()))

    def test_etkin_false_ya_da_bozuk_ayar_kapali(self):
        self.istek_yaz()
        self.etkinlestir(etkin=False)
        self.bot.uzak_onay.tik()
        self.ayar_dosyasi.write_text("{bozuk")
        self.bot.uzak_onay.tik()
        self.ayar_dosyasi.write_text(json.dumps({"etkin": "true", "sohbetler": [42]}))
        self.bot.uzak_onay.tik()
        self.assertEqual(self.tg.giden, [])

    def test_bot_ayari_false_ise_bakmaz(self):
        self.etkinlestir()
        self.istek_yaz()
        self.ayar["uzak_onay"] = False
        self.bot.uzak_onay.tik()
        self.assertEqual(self.tg.giden, [])

    def test_varsayilan_ayarda_anahtar_acik_ama_motor_izler(self):
        from yonlendirici import ayar as A
        self.assertIs(A.VARSAYILAN["uzak_onay"], True)


class DuyuruTest(UzakOnayOrtam):
    def test_bir_kez_duyurulur(self):
        self.etkinlestir()
        self.istek_yaz()
        self.bot.uzak_onay.tik()
        self.bot.uzak_onay.tik()
        d = self.duyurular()
        self.assertEqual(len(d), 1)
        m = d[0]
        self.assertEqual(m["chat"], 42)
        self.assertIn("Kasa commit onayı", m["metin"])
        self.assertIn("log/2026-12-06.jsonl yazılacak", m["metin"])
        self.assertIn("• komut: commit", m["metin"])
        self.assertIn("• dosya_sayisi: 2", m["metin"])
        self.assertIn("Özet kodu: " + OZET[:12], m["metin"])
        self.assertNotIn(OZET[:13], m["metin"])
        self.assertIn("Son geçerlilik:", m["metin"])
        self.assertEqual([d["text"] for s in m["dugmeler"] for d in s], ["✅ Onayla", "❌ Reddet"])
        for s in m["dugmeler"]:
            for b in s:
                self.assertLessEqual(len(b["callback_data"].encode()), 64)
                self.assertNotIn(KIMLIK, b["callback_data"])

    def test_motorun_listesinde_olmayan_sohbete_duyurulmaz(self):
        self.etkinlestir(sohbetler=[999])
        self.istek_yaz()
        self.bot.uzak_onay.tik()
        self.assertEqual(self.tg.giden, [])

    def test_denetim_karakterleri_temizlenir_ve_uzun_metin_kisalir(self):
        self.etkinlestir()
        self.istek_yaz(metin="a‮b\x00c" + "x" * 5000)
        self.bot.uzak_onay.tik()
        m = self.duyurular()[0]["metin"]
        self.assertIn("abc", m)
        self.assertNotIn("‮", m)
        self.assertLess(len(m), 2500)

    def test_gecersiz_dosyalar_yok_sayilir(self):
        self.etkinlestir()
        k = "f" * 32
        self.istek_yaz(kimlik="a" * 32, yanitlar=None, surum=2)
        self.istek_yaz(kimlik="b" * 32, yanitlar=None, id="c" * 32)  # ad ile kimlik uyuşmuyor
        self.istek_yaz(kimlik="d" * 32, yanitlar=None, bitis_ts=time.time() - 1)  # süresi geçmiş
        self.istek_yaz(kimlik="e" * 32, yanitlar=None, soket=str(self.kok / "dis.sock"))  # kuyruk dışı soket
        self.istek_yaz(kimlik="1" * 32, yanitlar=None, soket=str(self.kuyruk / ".." / "dis.sock"))
        self.istek_yaz(kimlik="2" * 32, yanitlar=None, ozet_sha256="kisa")
        (self.kuyruk / f"istek-{'3' * 32}.json").write_text("{bozuk json")
        (self.kuyruk / "istek-KUCUK.json").write_text("{}")
        gercek = self.kok / "gercek.json"
        gercek.write_text(json.dumps({"surum": 1, "id": k, "baslik": "x", "bitis_ts": time.time() + 300,
                                      "ozet_sha256": OZET, "soket": str(self.kuyruk / "f.sock")}))
        os.symlink(gercek, self.kuyruk / f"istek-{k}.json")  # bağlantı (symlink)
        self.assertEqual(U.istekleri_tara(), {})
        self.bot.uzak_onay.tik()
        self.assertEqual(self.tg.giden, [])

    def test_kaybolan_istek_duzenlenir(self):
        self.etkinlestir()
        p = self.istek_yaz()
        self.bot.uzak_onay.tik()
        m = self.duyurular()[0]
        p.unlink()
        self.bot.uzak_onay.tik()
        mid, metin, dugmeler = self.tg.duzenlenen[-1]
        self.assertEqual(mid, m["id"])
        self.assertIn("Ekrandan ya da süre dolduğu için kapandı", metin)
        self.assertFalse(dugmeler)
        self.assertEqual(self.bot.uzak_onay.duyurulan, {})
        # aynı kimlik yeniden görünse de ikinci kez duyurulmaz
        self.istek_yaz(yanitlar=None)
        self.bot.uzak_onay.tik()
        self.assertEqual(len(self.duyurular()), 1)
        # bayat düğmeye basmak hiçbir şey göndermez
        self.bas(m, "h")
        self.assertEqual(self.motorlar[0].alinan, [])
        self.assertIn("Bu istek artık geçerli değil.", self.cevaplar)


class KararTest(UzakOnayOrtam):
    def duyur(self, yanitlar):
        self.etkinlestir()
        self.istek_yaz(yanitlar=yanitlar)
        self.bot.uzak_onay.tik()
        return self.duyurular()[0], self.motorlar[0]

    def test_reddet_hemen_hayir_gonderir(self):
        m, motor = self.duyur([{"sonuc": "reddedildi"}])
        self.bas(m, "h")
        self.assertEqual(motor.alinan, [{"surum": 1, "id": KIMLIK, "ozet_sha256": OZET, "karar": "hayir", "sohbet": 42}])
        self.assertEqual(self.tg.duzenlenen[-1][0], m["id"])
        self.assertIn("reddedildi", self.tg.duzenlenen[-1][1])
        self.assertEqual(self.bot.uzak_onay.duyurulan, {})

    def test_onayla_pin_ister_pin_silinir_asistana_gitmez(self):
        m, motor = self.duyur([{"sonuc": "onaylandi"}])
        self.bas(m, "e")
        self.assertEqual(motor.alinan, [])  # ilk adım karar vermez
        self.assertIn("İkinci adım: PIN'inizi yazın. Mesajınız okununca silinir.", self.tg.giden[-1]["metin"])
        oc_once = list(self.oc.gonderilen)
        with mock.patch("yonlendirici.bot.gunluk") as g:
            mid = self.yaz_mesaj("4815")
        self.assertEqual(self.oc.gonderilen, oc_once)  # asistana/OpenCode'a iletilmedi
        self.assertIn((42, mid), self.silinen)
        self.assertEqual(motor.alinan, [{"surum": 1, "id": KIMLIK, "ozet_sha256": OZET, "karar": "evet",
                                         "sohbet": 42, "pin": "4815"}])
        self.assertTrue(any("Onaylandı" in x["metin"] for x in self.tg.giden))
        self.assertIn("onaylandı", self.tg.duzenlenen[-1][1])
        self.assertFalse(any("4815" in str(c) for c in g.call_args_list))
        self.assertNotIn("4815", self.yol.read_text() if self.yol.exists() else "")
        self.assertFalse(any("4815" in x["metin"] for x in self.tg.giden))
        self.assertEqual(self.bot.uzak_onay.pin_bekleyen, {})

    def test_yanlis_pin_kalan_deneme_ile_surer(self):
        m, motor = self.duyur([{"sonuc": "yanlis_pin", "kalan_deneme": 2}, {"sonuc": "onaylandi"}])
        self.bas(m, "e")
        self.yaz_mesaj("1111")
        self.assertIn("Kalan deneme: 2", self.tg.giden[-1]["metin"])
        self.assertIn(42, self.bot.uzak_onay.pin_bekleyen)
        self.yaz_mesaj("2222")
        self.assertEqual([a["pin"] for a in motor.alinan], ["1111", "2222"])
        self.assertIn("Onaylandı", self.tg.giden[-1]["metin"])
        self.assertEqual(len(self.silinen), 2)

    def test_yanlis_pin_hak_bitince_temizlenir(self):
        m, motor = self.duyur([{"sonuc": "yanlis_pin", "kalan_deneme": 0}])
        self.bas(m, "e")
        self.yaz_mesaj("1111")
        self.assertNotIn(42, self.bot.uzak_onay.pin_bekleyen)
        self.assertIn("deneme hakkı kalmadı", self.tg.giden[-1]["metin"])

    def test_kilitli_ve_kapandi_durumu_temizler(self):
        m, motor = self.duyur([{"sonuc": "kilitli"}])
        self.bas(m, "e")
        self.yaz_mesaj("1111")
        self.assertIn("kilitlendi", self.tg.giden[-1]["metin"])
        self.assertEqual(self.bot.uzak_onay.pin_bekleyen, {})
        self.assertEqual(self.bot.uzak_onay.duyurulan, {})

    def test_soket_yoksa_kapandi(self):
        self.assertEqual(U.karar_gonder(str(self.kuyruk / "yok.sock"), {"x": 1}), {"sonuc": "kapandi"})

    def test_iptal_karar_vermez(self):
        m, motor = self.duyur([{"sonuc": "onaylandi"}])
        self.bas(m, "e")
        self.yaz_mesaj("/iptal")
        self.assertEqual(motor.alinan, [])
        self.assertEqual(self.bot.uzak_onay.pin_bekleyen, {})
        self.assertIn("iptal edildi", self.tg.giden[-1]["metin"])
        self.assertIn(KIMLIK, self.bot.uzak_onay.duyurulan)  # istek açık kalır

    def test_pin_adimi_suresi_dolar(self):
        m, motor = self.duyur([{"sonuc": "onaylandi"}])
        self.bas(m, "e")
        self.bot.uzak_onay.pin_bekleyen[42]["bitis"] = time.time() - 1
        self.bot.uzak_onay.tik()
        self.assertEqual(self.bot.uzak_onay.pin_bekleyen, {})
        self.assertIn("PIN adımının süresi doldu", self.tg.giden[-1]["metin"])
        oc_once = list(self.oc.gonderilen)
        mid = self.yaz_mesaj("4815")  # geç gelen PIN asistana sızmaz, karar da verilmez
        self.assertEqual(self.oc.gonderilen, oc_once)
        self.assertIn((42, mid), self.silinen)
        self.assertEqual(motor.alinan, [])

    def test_pin_omru_istegin_bitisini_asmaz(self):
        self.etkinlestir()
        self.istek_yaz(bitis_ts=time.time() + 30)
        self.bot.uzak_onay.tik()
        self.bas(self.duyurular()[0], "e")
        self.assertLessEqual(self.bot.uzak_onay.pin_bekleyen[42]["bitis"], time.time() + 31)

    def test_yeni_onayla_eski_pin_adimini_degistirir(self):
        self.etkinlestir()
        self.istek_yaz(yanitlar=[{"sonuc": "onaylandi"}])
        k2 = "9" * 32
        self.istek_yaz(kimlik=k2, yanitlar=[{"sonuc": "onaylandi"}])
        self.bot.uzak_onay.tik()
        d = self.duyurular()
        self.bas(d[0], "e")
        self.bas(d[1], "e")
        self.assertEqual(len(self.bot.uzak_onay.pin_bekleyen), 1)
        self.yaz_mesaj("4815")
        alinan = [a for mt in self.motorlar for a in mt.alinan]
        self.assertEqual(len(alinan), 1)
        self.assertEqual(alinan[0]["id"], sorted([KIMLIK, k2])[1])

    def test_izinsiz_sohbetin_dugmesi_yok_sayilir(self):
        m, motor = self.duyur([{"sonuc": "reddedildi"}])
        self.bas(m, "h", kim=555)  # eşleşmemiş kullanıcı
        self.etkinlestir(sohbetler=[999])  # motor artık bu sohbete izin vermiyor
        self.bas(m, "h")
        self.assertEqual(motor.alinan, [])
        self.assertIn(None, self.cevaplar)

    def test_pin_bekleyen_yokken_mesaj_normal_akar(self):
        self.etkinlestir()
        self.istek_yaz()
        self.bot.uzak_onay.tik()
        self.assertFalse(self.bot.uzak_onay.mesaj_yakala({"text": "merhaba", "chat": {"id": 42}, "message_id": 1}))

    def test_komut_pin_sayilmaz_adim_surer(self):
        m, motor = self.duyur([{"sonuc": "onaylandi"}])
        self.bas(m, "e")
        self.assertFalse(self.bot.uzak_onay.mesaj_yakala({"text": "/son", "chat": {"id": 42}, "message_id": 1}))
        self.assertIn(42, self.bot.uzak_onay.pin_bekleyen)
        self.assertEqual(motor.alinan, [])


class TamYetkiTest(UzakOnayOrtam):
    def test_tam_yetki_kendiliginden_onaylamaz(self):
        sid = self.bot._asistan_oturumu(None, ac=True, uyar=False) or "ses_cat"
        self.bot.tam_yetki_ver(sid)
        self.bot.tam_yetki_ver("ses_cat")
        self.etkinlestir()
        self.istek_yaz(yanitlar=[{"sonuc": "onaylandi"}])
        for _ in range(3):
            self.bot.uzak_onay.tik()
        self.bekle()
        time.sleep(0.1)
        self.assertEqual(self.motorlar[0].alinan, [])
        self.assertEqual(len(self.duyurular()), 1)
        # Onayla'ya basmak da tam yetkide PIN adımını atlamaz
        self.bas(self.duyurular()[0], "e")
        self.assertEqual(self.motorlar[0].alinan, [])
        self.assertIn(42, self.bot.uzak_onay.pin_bekleyen)


class YardimTest(unittest.TestCase):
    def test_yardim_konusu(self):
        from yonlendirici.bot import YARDIM, Bot
        self.assertIn("/yardim uzak", YARDIM)
        self.assertIn("bellek uzak-onay kur", Bot.yardim_metni("uzak onay"))


if __name__ == "__main__":
    unittest.main()
