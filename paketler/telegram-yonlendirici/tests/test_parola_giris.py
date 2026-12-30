"""`/cihaz sifre`: parola yalnız `bellek cihaz parola-uzak` sürecinin girdisine gider; başka hiçbir yere düşmez. Değerler sahtedir."""
import contextlib
import io
import json
import sys
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

import gecici
from test_iki_cihaz import ANA, YEDEK, Bulut, Cihaz, SahteKutu, Uc
from test_yonlendirici import SahteOC, ayar, oturum
from yonlendirici import ayar as A, cihazlar as C, parola_giris as PG
from yonlendirici.bot import Bot
from yonlendirici.telegram import TelegramHata

PAROLA = "sahte-Parola-1234"
BELLEK = """#!{py} -IS
import json, os, sys
d = {d!r}
def yaz(ad, s): open(os.path.join(d, ad), "a").write(s + "\\n")
kip = open(os.path.join(d, "kip")).read()
yaz("argv", json.dumps([sys.argv[1:], [k for k in ("CLAUDECODE", "OPENCODE", "BELLEK_AGENT") if k in os.environ]]))
if sys.argv[2] == "parola-hedef":
    if kip == "eski": sys.exit("bellek cihaz: error: argument op: invalid choice: 'x'")
    if kip == "sessiz": sys.exit(124)
    if kip == "kurulu-degil": sys.exit("bellek cihaz parola-hedef: parola aracısı kurulu değil")
    if len(sys.argv) == 3: print(json.dumps({{"cihazlar": [{{"ad": "laptop", "kayitli": True, "red": False}}, {{"ad": "depo-kutusu", "kayitli": False, "red": False}}]}}))
    elif sys.argv[3] == "depo-kutusu" and "--hedef" not in sys.argv: print(json.dumps({{"ad": "depo-kutusu", "hedef": None}}))
    else: print(json.dumps({{"ad": sys.argv[3], "hedef": "deneme@ornek", "port": 22, "host": "ssh-ed25519 AAAA", "parmak": "SHA256:x", "tanidik": True,
                            "degisti": kip == "degisti", "eylemler": ["dene"], "kayitli": sys.argv[3] == "laptop", "dosyada": False, "yedek": True}}))
    sys.exit()
i = json.loads(sys.stdin.readline())
yaz("istek", json.dumps(i))
if kip == "coker": sys.exit(1)
if i["parola"] != {parola!r}:
    print(json.dumps({{"tamam": False, "durum": "parola-red", "ileti": "cihaz parolayı kabul etmedi"}})); sys.exit(1)
print(json.dumps({{"tamam": True, "durum": "tamam", "ileti": "yazılan parola DOĞRULANMADI" if kip == "sormaz" else "", "anahtar": kip == "anahtar"}}), flush=True)
s = sys.stdin.readline()
yaz("karar", repr(s))
if s == "kaydet\\n" and kip != "kayit-coker": print(json.dumps({{"tamam": True, "durum": "kaydedildi", "ileti": ""}}))
"""


@unittest.skipUnless(sys.platform == "linux", "sahte bellek betiği")
class Parola(unittest.TestCase):
    iki = None

    def setUp(self):
        self.onceki = set(threading.enumerate())
        t = gecici.Klasor()
        self.addCleanup(t.cleanup)
        self.d = Path(t.name)
        (self.d / "bellek").write_text(BELLEK.format(py=sys.executable, d=t.name, parola=PAROLA), encoding="utf-8")
        (self.d / "bellek").chmod(0o755)
        self.kip("")
        for ad in ("DURUM_DIZINI", "AYAR_DIZINI"):
            y = mock.patch.object(A, ad, self.d / ad)
            y.start()
            self.addCleanup(y.stop)
        self.gunluk = io.StringIO()
        for c in (contextlib.redirect_stdout(self.gunluk), contextlib.redirect_stderr(self.gunluk)):
            c.__enter__()
            self.addCleanup(c.__exit__, None, None, None)
        self.tg = Uc(Bulut())
        self.durum = A.Durum(self.d / "durum.json")
        self.durum.v.update(chat_id=42, user_id=7)
        self.n = 500
        self.botlar = []
        self.addCleanup(self._bitir)
        self.ac()

    def ac(self):
        self.bot = Bot(self.tg, SahteOC([oturum("ses_a", "A")]), ayar(bellek_vault=str(self.d)), self.durum, uyku=lambda s: None)
        self.gecen = []
        self.bot._isle_govde = lambda u, **k: self.bot.geri_cagri(u["callback_query"]) if "callback_query" in u else self.gecen.append(u["message"].get("text"))
        self.botlar.append(self.bot)

    def _bitir(self):
        """Akışları kapatır, süren iş parçacığını ve sahte belleği bekler: ikisi de klasöre yazar, bitmeden silmek yarıştır."""
        for b in self.botlar:
            b.parola_giris._kapat()
        son = time.monotonic() + 15
        while (kalan := [t for t in threading.enumerate() if t not in self.onceki]) and time.monotonic() < son:
            kalan[0].join(0.2)
        self.assertEqual(kalan, [], "arka plan işi bitmedi")

    def kip(self, k):
        (self.d / "kip").write_text(k, encoding="utf-8")

    def oku(self, ad):
        p = self.d / ad
        return [json.loads(s) if ad != "karar" else s for s in p.read_text(encoding="utf-8").splitlines()] if p.exists() else []

    def bitsin(self, kosul):
        son = time.monotonic() + 10
        while time.monotonic() < son:
            if kosul():
                return
            time.sleep(0.01)
        self.fail(f"beklenen olmadı; giden: {[g['metin'][:90] for g in self.tg.giden]} {self.gunluk.getvalue()[-800:]}")

    def yaz(self, metin=None, kim=7, **ek):
        self.n += 1
        m = {"message_id": self.n, "chat": {"id": 42, "type": "private"}, "from": {"id": kim}, **ek}
        self.bot.isle({"update_id": self.n, "message": m if metin is None else {**m, "text": metin}})
        return self.n

    def bas(self, metin):
        """Son düğmeli iletide yazısı `metin` ile başlayan düğmeye basar."""
        g = next(g for g in reversed(self.tg.giden) if isinstance(g["dugmeler"], list))
        self.n += 1
        veri = next(d["callback_data"] for s in g["dugmeler"] for d in s if d["text"].startswith(metin))
        self.bot.isle({"update_id": self.n, "callback_query": {"id": "c", "from": {"id": 7}, "data": veri,
                                                               "message": {"message_id": g["id"], "chat": {"id": 42}}}})
        return veri

    def son(self, parca):
        self.bitsin(lambda: self.tg.giden and parca in self.tg.giden[-1]["metin"])
        return self.tg.giden[-1]

    def parolaya_kadar(self):
        self.yaz("/cihaz sifre")
        self.son("Hangi cihazın")
        self.bas("laptop")
        return self.son(PG.ISTEM)

    def iz_yok(self, parola=PAROLA):
        """Parola: günlükte, durum dosyalarında, giden iletilerde, asistana gidenlerde ve bellek argümanlarında yok."""
        self.durum.kaydet()
        yer = self.gunluk.getvalue() + json.dumps([self.tg.giden, self.tg.duzenlenen, self.tg.cevaplar, self.gecen, self.oku("argv"), self.durum.v],
                                                  ensure_ascii=False, default=str)
        yer += "".join(p.read_text(encoding="utf-8", errors="replace") for p in self.d.rglob("*") if p.is_file() and p.name not in ("istek", "bellek"))
        self.assertNotIn(parola, yer)

    def test_basarili_akis(self):
        with mock.patch.dict("os.environ", {"CLAUDECODE": "1", "OPENCODE": "1"}):
            g = self.parolaya_kadar()
            self.assertTrue(g["dugmeler"]["force_reply"])
            for x in ("deneme@ornek", "SHA256:x", "dene", "yedeğe girmez", "Telegram sunucusundan"):
                self.assertIn(x, g["metin"])
            mid = self.yaz(PAROLA)
            self.assertEqual(self.tg.silinen, [mid], "ileti denemeden önce silinir")
            self.son("Henüz kaydedilmedi")
        self.assertEqual(self.oku("karar"), [], "Kaydet'e basılmadan kayıt istenmez")
        eski = self.bas("💾")
        self.son("mühürlü olarak kaydedildi")
        self.assertEqual(self.oku("karar"), [repr("kaydet\n")])
        self.assertEqual(self.oku("istek"), [{"ad": "laptop", "hedef": "deneme@ornek", "port": 22, "host": "ssh-ed25519 AAAA", "eylemler": ["dene"],
                                              "parola": PAROLA}])
        self.assertTrue(all(not ajan for _, ajan in self.oku("argv")), "ajan ortamı süreçten temizlenir")
        self.bot.geri_cagri({"id": "c", "data": eski, "message": {"message_id": 1}})
        self.assertIn("süresi geçti", self.tg.cevaplar[-1])
        self.assertIsNone(self.bot.parola_giris.a)
        self.iz_yok()
        self.assertEqual(self.gecen, [])
        self.yaz("merhaba")
        self.assertEqual(self.gecen, ["merhaba"], "akış bitince sıradan ileti akar")

    def test_vazgec_ve_sure_kaydetmez(self):
        self.parolaya_kadar()
        self.yaz(PAROLA)
        self.son("Henüz kaydedilmedi")
        self.bas("✖")
        self.bitsin(lambda: self.oku("karar") == ["''"] and self.bot.parola_giris.a is None)
        with mock.patch.object(PG, "KARAR_SN", 0.05):
            self.parolaya_kadar()
            self.yaz(PAROLA)
            self.bitsin(lambda: self.tg.duzenlenen and "Süre doldu" in self.tg.duzenlenen[-1][1])
        self.assertEqual(self.oku("karar"), ["''", "''"])
        self.iz_yok()

    def test_yanlis_parola_iki_kez(self):
        self.parolaya_kadar()
        self.yaz("sahte-Yanlis-1")
        self.assertIn("Bir kez daha", self.son(PG.ISTEM)["metin"])
        self.yaz("sahte-Yanlis-2")
        self.assertNotIn("Bir kez daha", self.son("kaydedilmedi")["metin"])
        self.bitsin(lambda: self.bot.parola_giris.a is None)
        self.assertEqual((len(self.oku("istek")), self.oku("karar"), len(self.tg.silinen)), (2, [], 2))
        self.iz_yok("sahte-Yanlis")

    def test_istem_yanitlari_akis_kapaliyken_de_asistana_gitmez(self):
        g = self.parolaya_kadar()
        self.yaz("/iptal")
        self.assertIsNone(self.bot.parola_giris.a)
        self.yaz(PAROLA, reply_to_message={"message_id": g["id"], "from": {"id": 1, "is_bot": True}, "text": g["metin"]})
        self.assertEqual((self.tg.silinen, self.gecen, self.oku("istek")), ([self.n], [], []))
        self.iz_yok()

    def test_bot_yeniden_baslarsa_yazilan_parola_asistana_gitmez(self):
        self.parolaya_kadar()
        self.ac()
        self.yaz(PAROLA)
        self.assertEqual((self.tg.silinen, self.gecen), ([self.n], []))
        self.durum.v["parola_bekle"] = time.time() - 1
        self.yaz("merhaba")
        self.assertEqual(self.gecen, ["merhaba"])
        self.iz_yok()

    def test_sure_dolunca_soylenir(self):
        with mock.patch.object(PG, "ISTEM_SN", 0.3):
            self.parolaya_kadar()
            self.son("Artık parola yazmayın")
        self.assertIsNone(self.bot.parola_giris.a)
        self.assertLessEqual(self.durum.v["parola_bekle"], time.time() + PG.SONRA_SN, "kısa süre daha yakalanır")

    def test_adres_sorusunun_suresi_dolunca_yazilan_parola_da_silinir(self):
        self.yaz("/cihaz sifre")
        self.son("Hangi cihazın")
        with mock.patch.object(PG, "ISTEM_SN", 0.3):
            self.bas("depo")
            self.son("yazılanı silerim")
        self.yaz(PAROLA)
        self.assertEqual((self.tg.silinen[-1:], self.gecen), ([self.n], []), "verilen söz tutulur")
        self.iz_yok()

    def test_komut_ek_ve_ses_parola_beklerken_kullanilmaz(self):
        self.parolaya_kadar()
        for k in ({"metin": "/" + PAROLA}, {"voice": {"file_id": "x"}}, {"photo": [], "caption": PAROLA}):
            self.yaz(**k)
        self.assertEqual((len(self.tg.silinen), self.gecen, self.oku("istek")), (3, [], []))
        self.assertEqual(self.bot.parola_giris.a["asama"], "parola", "hak yanmaz, akış sürer")
        self.iz_yok()

    def test_komutla_ayni_iletiye_yazilan_parola_silinir(self):
        for m in (f"/cihaz sifre {PAROLA}", f"/cihaz şifre laptop {PAROLA}", f"/Cihaz@bot parola\n{PAROLA}"):
            self.yaz(m)
            self.assertEqual(self.tg.silinen[-1], self.n)
        self.assertEqual((self.gecen, self.oku("argv")), ([], []))
        self.iz_yok()

    def test_silinemezse_soylenir(self):
        self.parolaya_kadar()
        self.bot.dur_istegi = mock.Mock(wait=lambda s: None, is_set=lambda: False)
        with mock.patch.object(self.tg, "mesaj_sil", side_effect=TelegramHata("olmadı")):
            self.yaz(PAROLA)
            self.son("Henüz kaydedilmedi")
            self.bas("✖")
            self.bitsin(lambda: self.bot.parola_giris.a is None)
            self.yaz(PAROLA, reply_to_message={"from": {"is_bot": True}, "text": PG.ISTEM})
            self.yaz("/cihaz sifre " + PAROLA)
        metin = [g["metin"] for g in self.tg.giden]
        self.assertEqual(sum("kendiniz silin" in m for m in metin), 3)
        for m in metin:
            self.assertNotRegex(m, r"iletiyi sildim|[İi]leti silindi", "silinmeyen ileti silinmiş gösterilmez")
        self.iz_yok()

    def test_adresten_sonra_istemi_beklemeden_yazilan_parola_asistana_gitmez(self):
        self.yaz("/cihaz sifre")
        self.son("Hangi cihazın")
        self.bas("depo")
        self.son("kullanıcı@adres")
        with mock.patch.object(self.bot, "_arka_planda"):  # adres denetimi sürüyor
            mid = self.yaz("ali.veli@ornek")
            self.assertEqual(self.bot.parola_giris.a["asama"], "bakiliyor")
            self.assertEqual(self.tg.silinen, [mid], "adres yerine parola yazılmış olabilir")
            self.yaz(PAROLA)
        self.assertEqual((self.tg.silinen[-1], self.gecen), (self.n, []))
        self.iz_yok()

    def test_basarisiz_bitisten_sonra_hemen_yazilan_parola_asistana_gitmez(self):
        self.kip("coker")
        self.parolaya_kadar()
        self.yaz(PAROLA)
        self.son("yeniden yazmayın")
        self.bitsin(lambda: self.bot.parola_giris.a is None)
        self.yaz(PAROLA + "x")
        self.assertEqual((self.tg.silinen[-1], self.gecen), (self.n, []))
        self.yaz("/calisan")
        self.assertEqual(self.gecen, ["/calisan"], "bilinen komut çalışır")
        self.durum.v["parola_bekle"] = time.time() - 1
        self.yaz("merhaba")
        self.assertEqual(self.gecen, ["/calisan", "merhaba"])
        self.iz_yok()

    def test_deneme_sirasinda_yeniden_baslarsa_da_korunur(self):
        self.parolaya_kadar()
        with mock.patch.object(self.bot, "_arka_planda"):
            self.yaz(PAROLA)
        self.ac()
        self.yaz(PAROLA)
        self.assertEqual((self.tg.silinen[-1], self.gecen), (self.n, []))

    def test_telegramin_bicimledigi_parola_denenmez(self):
        self.parolaya_kadar()
        self.yaz("sahteParola", entities=[{"type": "bold", "offset": 0, "length": 5}])
        self.son("biçimlendirdi")
        self.assertEqual((self.oku("istek"), self.bot.parola_giris.a["asama"]), ([], "parola"))

    def test_kaydet_dugmesi_gonderilemezse_beklenmez(self):
        self.parolaya_kadar()
        asil = self.bot.yaz

        def yaz(metin, **k):
            if "Henüz kaydedilmedi" in metin:
                raise TelegramHata("olmadı")
            return asil(metin, **k)
        with mock.patch.object(self.bot, "yaz", yaz):
            self.yaz(PAROLA)
            self.son("düğmesi gönderilemedi")
        self.assertEqual(self.oku("karar"), ["''"])

    def test_parola_is_parcaciginin_argumaninda_kalmaz(self):
        self.parolaya_kadar()
        with mock.patch.object(self.bot, "_arka_planda") as a:
            self.yaz(PAROLA)
        kutu = a.call_args.args[2]
        self.bot.parola_giris._dene(self.bot.parola_giris.a | {"karar": mock.Mock(wait=lambda s: None)}, kutu)
        self.assertEqual(kutu, [])

    def test_ic_hata_gunluge_iz_dusurmez(self):
        self.parolaya_kadar()
        with mock.patch.object(self.bot.parola_giris, "_yazi", side_effect=RuntimeError(PAROLA)):
            self.yaz(PAROLA)
        self.assertEqual((self.tg.silinen, self.gecen, self.bot.parola_giris.a), ([self.n], [], None))
        self.iz_yok()

    def test_yabanci_ileti_yakalanmaz_ve_grup_reddedilir(self):
        self.parolaya_kadar()
        self.yaz(PAROLA, kim=99)
        self.assertEqual((self.tg.silinen, self.oku("istek")), ([], []))
        self.yaz("/iptal")
        self.yaz("/cihaz sifre", chat={"id": 42, "type": "group"})
        self.son("özel sohbette")
        self.assertIsNone(self.bot.parola_giris.a)

    def test_adresi_olmayan_cihaz(self):
        self.yaz("/cihaz sifre")
        self.son("Hangi cihazın")
        self.bas("depo")
        self.son("kullanıcı@adres")
        self.yaz(PAROLA)
        self.assertEqual(self.tg.silinen, [self.n], "adres yerine yazılan parola da silinir")
        self.yaz("/calisan")
        self.assertEqual(self.gecen, ["/calisan"])
        self.yaz("deneme@ornek 2222")
        self.son(PG.ISTEM)
        self.assertEqual(self.oku("argv")[-1][0], ["cihaz", "parola-hedef", "depo-kutusu", "--hedef", "deneme@ornek", "--port", "2222"])
        self.iz_yok()

    def test_degisen_kimlikte_ve_hazir_olmayan_bellekte_parola_istenmez(self):
        self.kip("degisti")
        self.yaz("/cihaz sifre")
        self.son("Hangi cihazın")
        self.bas("laptop")
        self.son("parola istenmedi")
        for k, m in (("eski", "desteklemiyor"), ("kurulu-degil", "aracısı kurulu değil"), ("sessiz", "bilinmeyen hata")):
            self.kip(k)
            self.yaz("/cihaz sifre")
            self.son(m)
            self.assertIsNone(self.bot.parola_giris.a)

    def test_surec_cokerse_dogru_soylenir(self):
        self.kip("coker")
        self.parolaya_kadar()
        self.yaz(PAROLA)
        self.son("bellek yanıt vermedi")
        self.kip("kayit-coker")
        self.parolaya_kadar()
        self.yaz(PAROLA)
        self.son("Henüz kaydedilmedi")
        self.bas("💾")
        self.son("sonucu alınamadı")
        self.bitsin(lambda: self.bot.parola_giris.a is None)
        self.assertEqual(self.yaz(PAROLA), self.tg.silinen[-1], "kayıt başarısız: yeniden yazılan parola silinir")
        self.assertEqual(self.gecen, [], "asistana gitmez")
        self.iz_yok()

    def test_adres_sorusunda_yeniden_baslama_ve_ic_hata_parolayi_gecirmez(self):
        self.yaz("/cihaz sifre")
        self.son("Hangi cihazın")
        self.bas("depo")
        self.son("kayıtlı adres yok")
        self.ac()
        self.assertEqual(self.yaz(PAROLA), self.tg.silinen[-1])
        self.parolaya_kadar()
        with mock.patch.object(self.bot.parola_giris, "_yazi", side_effect=RuntimeError(PAROLA)):
            self.yaz(PAROLA)
        self.son("hata oluştu")
        self.assertEqual(self.yaz(PAROLA), self.tg.silinen[-1])
        self.assertEqual(self.gecen, [])
        self.iz_yok()

    def test_sorulmayan_parola_dogrulandi_denmez(self):
        self.kip("sormaz")
        self.parolaya_kadar()
        self.yaz(PAROLA)
        self.son("DOĞRULANMADI")

    def test_devirde_yarim_kalan_parola_iletisi_silinir(self):
        self.bot.nobet = mock.Mock(devir_durumu=mock.Mock(return_value="yarim"))
        self.bot.cihaz = {"ad": "b", "es_ad": "a", "rol": "yedek"}
        m = {"message_id": 77, "chat": {"id": 42, "type": "private"}, "from": {"id": 7}, "text": PAROLA}
        with mock.patch.object(self.bot, "_sahibinden", return_value=True):
            self.assertTrue(self.bot._devirde_islenmis({"update_id": 1, "message": {**m, "reply_to_message": {"from": {"is_bot": True}, "text": PG.ISTEM}}}))
            self.assertEqual(self.tg.silinen, [77])
            self.assertIn("kesildi", self.tg.giden[-1]["metin"])
            self.assertTrue(self.bot._devirde_islenmis({"update_id": 2, "message": {**m, "message_id": 78}}))
        self.assertEqual(self.tg.silinen, [77], "istem yanıtı olmayan ileti silinmez, uyarılır")
        self.assertIn("Parola yazdıysanız", self.tg.giden[-1]["metin"])
        self.iz_yok()

    def test_vazgecilince_kalan_anahtar_soylenir(self):
        self.kip("anahtar")
        self.parolaya_kadar()
        self.yaz(PAROLA)
        self.son("Henüz kaydedilmedi")
        self.bas("✖")
        self.son("authorized_keys")

    def test_kaydederken_iptal_kaydedilmedi_demez(self):
        self.parolaya_kadar()
        p, dur, surdur = self.bot.parola_giris, threading.Event(), threading.Event()
        asil = PG._satir_json

        def yavas(s):
            if "kaydedildi" in s:
                dur.set()
                surdur.wait(5)
            return asil(s)
        with mock.patch.object(PG, "_satir_json", yavas):
            self.yaz(PAROLA)
            self.son("Henüz kaydedilmedi")
            self.bas("💾")
            self.assertTrue(dur.wait(5))
            self.assertEqual(p.a["asama"], "bitiyor")
            n = len(self.tg.giden)
            self.yaz("/iptal")
            self.yaz("/cihaz sifre")
            self.assertFalse(any("Vazgeçildi" in g["metin"] for g in self.tg.giden[n:]))
            surdur.set()
            self.son("mühürlü olarak kaydedildi")


class IkiCihaz(unittest.TestCase):
    def test_varsayilan_cihaz_otekiyken_parola_kutuya_yazilmaz(self):
        with gecici.Klasor() as t, mock.patch.object(A, "DURUM_DIZINI", Path(t) / "d"), \
                mock.patch.object(A, "AYAR_DIZINI", Path(t) / "a"), mock.patch.object(C, "_kutu", SahteKutu(), create=True) as kutu:
            c = Cihaz(Bulut(), ANA, t)
            c.durum.v.update(varsayilan_cihaz=YEDEK["ad"], parola_bekle=time.time() + 60)
            u = {"update_id": 9, "message": {"message_id": 9, "chat": {"id": 42, "type": "private"}, "from": {"id": 7}, "text": PAROLA}}
            c.bot.isle(u)
            self.assertEqual((c.tg.silinen, c.islenen, kutu.cagri), ([9], [], []))
            self.assertTrue(c.bot._guncelleme_islendi_mi(9))


if __name__ == "__main__":
    unittest.main()
