"""/kota: Claude, OpenCode Go, EvrenLLM ve agy kotalarını tek mesajda gösterir (LLM çağrısı yok)."""

import json
import tempfile
import time
import unittest
from pathlib import Path

from test_denetim import Ortam
from test_yonlendirici import SahteOC

from yonlendirici import kota as K

SIMDI = 1_800_000_000.0  # sabit "şimdi": göreli süreler belirlenimci olsun


def iso(t):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t))


class SahteAg:
    """url → (durum, gövde). İstenen başlıklar kaydedilir."""

    def __init__(self, yanitlar):
        self.yanitlar, self.istekler = yanitlar, []

    def __call__(self, url, basliklar):
        self.istekler.append((url, basliklar))
        y = self.yanitlar.get(url)
        if y is None:
            raise K.KotaHata("bağlantı yok")
        return y


class ClaudeTest(unittest.TestCase):
    def kimlik(self, d, son=SIMDI + 3600):
        p = Path(d) / ".credentials.json"
        p.write_text(json.dumps({"claudeAiOauth": {"accessToken": "tok", "expiresAt": son * 1000,
                                                   "subscriptionType": "max"}}))
        return p

    def test_limits_dizisi(self):
        with tempfile.TemporaryDirectory() as d:
            ag = SahteAg({K.CLAUDE_URL: (200, {"limits": [
                {"kind": "session", "percent": 64, "resets_at": iso(SIMDI + 2 * 3600 + 300)},
                {"kind": "weekly_all", "percent": 25, "resets_at": iso(SIMDI + 3 * 86400)},
                {"kind": "weekly_scoped", "percent": 90, "resets_at": iso(SIMDI + 3 * 86400),
                 "scope": {"model": {"display_name": "Opus"}}}]})})
            k = K.claude(ag, self.kimlik(d), SIMDI)
        self.assertEqual(k.ad, "Claude (max)")
        self.assertEqual([(p.ad, p.yuzde) for p in k.pencereler], [("5 saat", 64), ("hafta", 25), ("hafta · Opus", 90)])
        self.assertEqual(ag.istekler[0][1]["Authorization"], "Bearer tok")

    def test_eski_alanlar(self):
        with tempfile.TemporaryDirectory() as d:
            ag = SahteAg({K.CLAUDE_URL: (200, {"five_hour": {"utilization": 64.0, "resets_at": iso(SIMDI + 60)},
                                               "seven_day": {"utilization": 25.0, "resets_at": None}})})
            k = K.claude(ag, self.kimlik(d), SIMDI)
        self.assertEqual([(p.ad, p.yuzde) for p in k.pencereler], [("5 saat", 64), ("hafta", 25)])

    def test_kimlik_yoksa_kaynak_atlanir_suresi_dolmussa_hata(self):
        with self.assertRaises(K.Yapilandirilmamis):
            K.claude(SahteAg({}), Path("/yok/.credentials.json"), SIMDI)
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaisesRegex(K.KotaHata, "süresi dolmuş"):
                K.claude(SahteAg({}), self.kimlik(d, son=SIMDI - 1), SIMDI)


class GoTest(unittest.TestCase):
    def test_konsol_girisi(self):
        ag = SahteAg({K.GO_KONSOL_URL: (200, {"product": "go", "access": {"meters": {
            "fiveHour": {"resetsAt": None, "limitMicroCents": "1200000000", "usedMicroCents": "0"},
            "week": {"resetsAt": iso(SIMDI + 86400), "limitMicroCents": "3000000000", "usedMicroCents": "3000616584"},
            "month": {"resetsAt": iso(SIMDI + 20 * 86400), "limitMicroCents": "6000000000",
                      "usedMicroCents": "3000616584"}}}})})
        kimlik = {"opencode": {"type": "oauth", "access": "a", "expires": (SIMDI + 99) * 1000,
                               "metadata": {"server": "https://opencode.ai/console", "orgID": "org_X1"}}}
        k = K.opencode_go(ag, kimlik.get, SIMDI)
        self.assertEqual([(p.ad, p.yuzde) for p in k.pencereler], [("5 saat", 0), ("hafta", 100), ("ay", 50)])
        self.assertEqual(ag.istekler[0][1]["x-org-id"], "org_X1")

    def test_api_anahtari(self):
        ag = SahteAg({K.GO_ANAHTAR_URL: (200, {"usage": {"rolling": {"percent": 12, "resetsAt": iso(SIMDI + 60)},
                                                         "weekly": {"percent": 40, "resetsAt": iso(SIMDI + 9e4)}}})})
        k = K.opencode_go(ag, {"opencode-go": {"type": "api", "key": "g"}}.get, SIMDI)
        self.assertEqual([(p.ad, p.yuzde) for p in k.pencereler], [("5 saat", 12), ("hafta", 40)])

    def test_kimlik_yok(self):
        with self.assertRaises(K.Yapilandirilmamis):
            K.opencode_go(SahteAg({}), {}.get, SIMDI)


class EvrenTest(unittest.TestCase):
    def test_hesaplar_ve_okunamayan(self):
        url = "https://evren.example/v1/quota"
        ag = SahteAg({url: (200, {"daily_used_tokens": 3_771_556, "daily_limit_tokens": 25_000_000,
                                  "daily_reset_at": iso(SIMDI + 3600)})})
        k = K.evren(ag, ["hesap1", "hesap2"], {"hesap1": "t1", "hesap2": ""}.get, "https://evren.example/v1", SIMDI)
        self.assertEqual(k.pencereler[0].ad, "hesap1")
        self.assertAlmostEqual(k.pencereler[0].yuzde, 15.09, places=2)
        self.assertIn("3,8M / 25M", k.pencereler[0].ek)
        self.assertIn("anahtar yok", k.pencereler[1].hata)


class TokenTest(unittest.TestCase):
    def test_kisaltma(self):
        self.assertEqual([K._token(n) for n in (10_000_000, 25_000_000, 3_771_556, 160_899, 501)],
                         ["10M", "25M", "3,8M", "161K", "501"])


class AgyTest(unittest.TestCase):
    def test_usage_ciktisi(self):
        cikti = ("Gemini Models\tWeekly Limit Remaining\t1%\t2026-12-08T07:02:29Z\n"
                 "Gemini Models\tFive Hour Limit Remaining\t100%\t2026-12-06T01:46:20Z\n"
                 "Claude and GPT models\tWeekly Limit Remaining\t100%\t1970-01-01T00:00:00Z\n")
        k = K.agy(lambda: cikti, SIMDI)
        self.assertEqual([(p.ad, p.yuzde, p.sifirlanma) for p in k.pencereler][2], ("Claude / GPT · hafta", 0, None))
        self.assertEqual([(p.ad, p.yuzde) for p in k.pencereler][:2], [("Gemini · 5 saat", 0), ("Gemini · hafta", 99)])


class MetinTest(unittest.TestCase):
    def test_bicim(self):
        kaynaklar = [K.Kaynak("Claude", [K.Pencere("5 saat", 64, SIMDI + 2 * 3600 + 300),
                                         K.Pencere("hafta", 96.7, SIMDI + 3 * 86400)]),
                     K.Kaynak("Evren", [K.Pencere("hesap2", 81, None, ek="20M / 25M"),
                                        K.Pencere("hesap3", None, None, hata="HTTP 500")])]
        m = K.bicimle(kaynaklar, [("agy", "zaman aşımı")], SIMDI)
        self.assertIn("🟢 5 saat: %64 · yenilenme 2 sa 5 dk", m)
        self.assertIn("🔴 hafta: %96", m)  # aşağı yuvarlanır, renk yazıyla çelişmez
        self.assertIn("🟡 hesap2: %81 (20M / 25M)", m)
        self.assertIn("⚪ hesap3: okunamadı (HTTP 500)", m)
        self.assertIn("agy: okunamadı (zaman aşımı)", m)
        self.assertNotIn("```", m)
        self.assertIn("\n\nEvren\n", m)  # bölümler boş satırla ayrılır

    def test_uzak_yenilenme_tarihle(self):
        uzak = SIMDI + 20 * 86400
        lt = time.localtime(uzak)
        m = K.bicimle([K.Kaynak("Go", [K.Pencere("ay", 50, uzak)])], [], SIMDI)
        self.assertIn(f"yenilenme {lt.tm_mday:02d}.{lt.tm_mon:02d} {lt.tm_hour:02d}:{lt.tm_min:02d}", m)

    def test_paralel_okuma_hata_ve_atlanan(self):
        def bozuk():
            raise K.KotaHata("HTTP 500")

        def yok():
            raise K.Yapilandirilmamis()

        m = K.kota_metni({"a": lambda: K.Kaynak("A", [K.Pencere("x", 5, None)]), "b": bozuk, "c": yok},
                         ["a", "b", "c"], SIMDI)
        self.assertIn("🟢 x: %5", m)
        self.assertIn("b: okunamadı (HTTP 500)", m)
        self.assertNotIn("c:", m)
        self.assertIn("bağlı değil: c (giriş/kimlik yok)", m)  # 2026-12-20: sessizce gizlenmez


class KotaKomutuTest(Ortam):
    oc_sinifi = SahteOC

    def bekle(self):
        son = time.time() + 5
        while time.time() < son and any(t.is_alive() for t in self.bot.izleyiciler):
            for t in list(self.bot.izleyiciler):
                t.join(0.1)

    def test_kota_komutu_ve_yenile_dugmesi(self):
        sayac = []
        self.bot.kota_metni = lambda: (sayac.append(1), f"📊 Kotalar {len(sayac)}")[1]
        self.bot.isle({"message": {"message_id": 9, "text": "/kota", "chat": {"id": 42}, "from": {"id": 7}}})
        self.bekle()
        m = self.tg.giden[-1]
        self.assertEqual(m["metin"], "📊 Kotalar 1")
        self.assertEqual(m["yanitla"], 9)
        veri = m["dugmeler"][0][0]["callback_data"]
        self.assertIn("Yenile", m["dugmeler"][0][0]["text"])
        for _ in range(2):  # düğme tekrar tekrar çalışır (bekleyen kaydı tüketmez)
            self.bot.geri_cagri({"id": "c", "data": veri, "from": {"id": 7},
                                 "message": {"message_id": m["id"], "chat": {"id": 42}}})
            self.bekle()
        self.assertEqual([(i, t) for i, t, _ in self.tg.duzenlenen], [(m["id"], "📊 Kotalar 2"), (m["id"], "📊 Kotalar 3")])
        self.assertEqual(len(self.tg.giden), 1)  # oturuma mesaj gitmedi, karar modeli çağrılmadı

    def test_calisan_komutu_ve_yenile(self):
        from test_yonlendirici import oturum
        a = oturum("ses_a", None)
        a["title"] = "Çalışan iş"
        a["time"]["busy"] = time.time() * 1000  # gerçekten çalışıyor (busy damgası taze)
        self.bot.oc.liste.append(a)
        self.bot.agy_ps = lambda: ""
        self.bot.oc.calisan = {"ses_a"}
        self.bot.isle({"message": {"message_id": 9, "text": "/calisan", "chat": {"id": 42}, "from": {"id": 7}}})
        self.bekle()
        m = self.tg.giden[-1]
        self.assertIn("Çalışan iş", m["metin"])
        self.assertIn("⏱ 0 dk", m["metin"])
        self.bot.oc.calisan = set()
        self.bot.geri_cagri({"id": "c", "data": m["dugmeler"][0][0]["callback_data"], "from": {"id": 7},
                             "message": {"message_id": m["id"], "chat": {"id": 42}}})
        self.bekle()
        self.assertIn("çalışan sohbet yok", self.tg.duzenlenen[-1][1])

    def test_calisan_alt_ajani_ana_sohbetin_altinda_gosterir(self):
        from test_yonlendirici import oturum
        ana = oturum("ses_ana", "Ana iş")
        alt = oturum("ses_alt", "Alt görev", parent="ses_ana")
        torun = oturum("ses_torun", "Torun görev", parent="ses_alt")
        for o in (ana, alt, torun):  # alt ajanlar gerçekten çalışıyor (taze busy damgası)
            o["time"]["busy"] = time.time() * 1000
        self.bot.oc.liste.extend([ana, alt, torun])
        self.bot.oc.calisan = {"ses_alt", "ses_torun"}  # ana sohbet beklemede
        metin = self.bot._calisan_sayfasi()[0]
        self.assertNotIn("çalışan sohbet yok", metin)
        self.assertIn("Ana iş", metin)
        self.assertIn("beklemede, alt ajan çalışıyor", metin)
        self.assertIn("↳ alt ajan: Alt görev", metin)
        self.assertIn("↳ alt ajan: Torun görev", metin)
        self.assertEqual(metin.count("Ana iş"), 1)

    def test_menude_ve_yardimda(self):
        from yonlendirici.bot import KOMUTLAR, YARDIM
        komutlar = dict(KOMUTLAR)
        self.assertIn("kota", komutlar)
        self.assertNotIn("(", komutlar["kota"])
        self.assertEqual(komutlar["kota"], "Kota göstergesi")
        self.assertIn("/kota", YARDIM)
        self.assertIn("calisan", komutlar)
        self.assertIn("/calisan", YARDIM)


if __name__ == "__main__":
    unittest.main()
