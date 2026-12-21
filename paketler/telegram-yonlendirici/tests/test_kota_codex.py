"""/kota Codex kapsamı (2026-12-20).

Kök neden: kota.py'de Codex okuyucusu yoktu ve `kota_kaynaklari` varsayılanı ayar.py'de dört kaynakla sabitlenmişti;
bağlı olmayan kaynak (Yapilandirilmamis) mesajda hiç görünmüyordu. Codex limitleri Codex CLI'nin kendi app-server
arayüzündeki `account/rateLimits/read` ile okunur (model çağrısı yok, kota harcamaz).
"""

import copy
import time
import unittest

from yonlendirici import ayar as A
from yonlendirici import kota as K

SIMDI = 1_800_000_000.0


def yanit(birincil=(26, 300, SIMDI + 3600), ikincil=(4, 10080, SIMDI + 5 * 86400), plan="plus", hesap="acct-1",
          ek_kova=None, ulasildi=None, olagan=True):
    def pen(t):
        return None if t is None else {"usedPercent": t[0], "windowDurationMins": t[1], "resetsAt": int(t[2])}
    kova = {"limitId": "codex", "limitName": None, "planType": plan, "primary": pen(birincil),
            "secondary": pen(ikincil), "rateLimitReachedType": ulasildi}
    kovalar = {"codex": kova}
    if ek_kova:
        kovalar.update(ek_kova)
    return {"accountId": hesap, "ordinaryUsageAllowed": olagan, "rateLimits": kova, "rateLimitsByLimitId": kovalar}


class CodexOkuyucuTest(unittest.TestCase):
    def test_pencereler_anlam_ve_yenilenme(self):
        k = K.codex(cagir=lambda: yanit(), openai_hesap=lambda: None)
        self.assertIn("Codex", k.ad)
        self.assertIn("plus", k.ad)
        adlar = {p.ad: p for p in k.pencereler}
        self.assertEqual(adlar["5 saat"].yuzde, 26)
        self.assertEqual(adlar["5 saat"].sifirlanma, SIMDI + 3600)
        self.assertEqual(adlar["hafta"].yuzde, 4)
        m = K.bicimle([k], [], SIMDI)
        self.assertIn("5 saat: %26", m)
        self.assertIn("hafta: %4", m)
        self.assertIn("yenilenme", m)

    def test_opencode_openai_ayni_hesapsa_tek_havuz(self):
        k = K.codex(cagir=lambda: yanit(hesap="acct-1"), openai_hesap=lambda: ("oauth", "acct-1"))
        self.assertIn("OpenCode openai", k.ad)  # aynı havuz: ayrı kaynak olarak çoğaltılmaz
        self.assertEqual(len([p for p in k.pencereler if p.yuzde is not None]), 2)

    def test_opencode_openai_farkli_hesap_gorunur(self):
        k = K.codex(cagir=lambda: yanit(hesap="acct-1"), openai_hesap=lambda: ("oauth", "acct-2"))
        self.assertNotIn("OpenCode openai", k.ad)
        notlar = [p for p in k.pencereler if p.yuzde is None]
        self.assertTrue(any("farklı" in p.hata for p in notlar), [p.hata for p in notlar])

    def test_cok_kova_ve_sinir(self):
        ek = {"gpt-mini": {"limitId": "gpt-mini", "limitName": "GPT Mini", "planType": "plus",
                           "primary": {"usedPercent": 90, "windowDurationMins": 300, "resetsAt": int(SIMDI + 60)},
                           "secondary": None, "rateLimitReachedType": "rate_limit_reached"}}
        k = K.codex(cagir=lambda: yanit(ek_kova=ek, olagan=False), openai_hesap=lambda: None)
        m = K.bicimle([k], [], SIMDI)
        self.assertIn("GPT Mini · 5 saat: %90", m)
        self.assertIn("sınıra ulaşıldı", m)
        self.assertIn("olağan kullanım kapalı", m)

    def test_sinira_ulasildi_yalniz_dolu_pencereye_yazilir(self):
        # Kök neden: kova düzeyindeki rateLimitReachedType %43 olan haftalık pencereye de yapıştırılıyordu.
        k = K.codex(cagir=lambda: yanit(birincil=(100, 300, SIMDI + 60), ikincil=(43, 10080, SIMDI + 86400),
                                        ulasildi="rate_limit_reached"), openai_hesap=lambda: None)
        adlar = {p.ad: p for p in k.pencereler}
        self.assertEqual(adlar["5 saat"].ek, "sınıra ulaşıldı")
        self.assertEqual(adlar["hafta"].ek, "")
        m = K.bicimle([k], [], SIMDI)
        self.assertIn("5 saat: %100 (sınıra ulaşıldı)", m)
        self.assertNotIn("hafta: %43 (sınıra ulaşıldı)", m)

        # Hiçbir pencere %100 değilse (ör. harcama/kredi sınırı) ayrı durum satırına yazılır.
        k2 = K.codex(cagir=lambda: yanit(birincil=(40, 300, SIMDI + 60), ikincil=(43, 10080, SIMDI + 86400),
                                         ulasildi="workspace_member_credits_depleted"), openai_hesap=lambda: None)
        adlar2 = {p.ad: p for p in k2.pencereler}
        self.assertEqual(adlar2["5 saat"].ek, "")
        self.assertEqual(adlar2["hafta"].ek, "")
        self.assertEqual(adlar2["durum"].hata, "sınıra ulaşıldı")

    def test_pencere_yoksa_hata(self):
        with self.assertRaises(K.KotaHata):
            K.codex(cagir=lambda: yanit(birincil=None, ikincil=None), openai_hesap=lambda: None)


class KotaKapsamTest(unittest.TestCase):
    def test_varsayilan_ayarda_codex_okunur(self):
        # Kök neden: VARSAYILAN["kota_kaynaklari"] dört kaynakla sabitti; Codex hiç sorulmuyordu.
        okunan = []
        eski = K.codex
        K.codex = lambda: (okunan.append(1), K.Kaynak("OpenAI Codex (plus)", [K.Pencere("5 saat", 1, None)]))[1]
        try:
            ayar = copy.deepcopy(A.VARSAYILAN)
            sira = K.kaynak_sirasi(ayar)
            self.assertIn("codex", sira)
            # eski varsayılanı aynen yazmış kullanıcı da yeni kaynakları alır
            self.assertIn("codex", K.kaynak_sirasi({"kota_kaynaklari": ["claude", "opencode-go", "evren", "agy"]}))
            # bilerek daraltılmış liste korunur
            self.assertEqual(K.kaynak_sirasi({"kota_kaynaklari": ["claude"]}), ["claude"])
            m = K.kota_metni({"codex": K.codex}, ["codex"], SIMDI)
            self.assertIn("OpenAI Codex", m)
            self.assertEqual(okunan, [1])
        finally:
            K.codex = eski

    def test_bagli_olmayan_kaynak_sessizce_gizlenmez(self):
        def yok():
            raise K.Yapilandirilmamis("Codex CLI kurulu değil")
        m = K.kota_metni({"codex": yok}, ["codex"], SIMDI)
        self.assertIn("codex", m)
        self.assertIn("bağlı değil", m)
        self.assertIn("Codex CLI kurulu değil", m)

    def test_model_gruplarinin_kota_kapsami(self):
        m = K.kapsam_notu(["claude-agent", "claude-code", "opencode-go", "agy", "openai", "evren1", "yeni-hesap"],
                          ["claude", "opencode-go", "evren", "agy", "codex"], evren={"evren1"})
        self.assertIn("yeni-hesap", m)
        self.assertNotIn("openai", m)
        self.assertNotIn("evren1", m)
        self.assertEqual(K.kapsam_notu(["openai"], ["claude"], evren=set()).count("openai"), 1)



class BotKotaKapsamTest(unittest.TestCase):
    def test_kota_mesajinda_kapsam_notu(self):
        eski = (K.claude, K.opencode_go, K.evren, K.agy, K.codex)
        tamam = lambda ad: (lambda *a, **k: K.Kaynak(ad, [K.Pencere("x", 1, None)]))
        K.claude, K.opencode_go, K.agy, K.codex = tamam("Claude"), tamam("Go"), tamam("agy"), tamam("Codex")
        K.evren = tamam("Evren")
        try:
            m = K.ayardan_metin({"evren_hesaplari": ["evren1"]}, ["claude-agent", "openai", "evren1", "zen"])
        finally:
            K.claude, K.opencode_go, K.evren, K.agy, K.codex = eski
        self.assertIn("Codex", m)
        self.assertIn("Kota kaynağı olmayan model grupları: zen", m)


if __name__ == "__main__":
    unittest.main()
