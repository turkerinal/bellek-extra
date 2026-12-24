"""Deterministik enjeksiyon oracle'ları: yetki kapısı, sınırlar, kanıt sözleşmesi ve sahte ağ."""

import html
import unittest
from unittest import mock

from yardim import Temel

from guvenlik import bekci, deney, kapsam

URL = "http://127.0.0.1:8080/ara?q=1&dil=tr"
SERVIS = "http://127.0.0.1:8080/"


def _yanit(durum=200, govde=b"ok", basliklar=()):
    return {"durum": durum, "basliklar": list(basliklar), "govde": govde, "url": ""}


class DeneyTemel(Temel):
    def setUp(self):
        super().setUp()
        self._izin = mock.patch("guvenlik.izin.aktif_dogrula", return_value=["web-enjeksiyon"])
        self.izin = self._izin.start()
        self.addCleanup(self._izin.stop)

    def _dosyalar(self, kanit):
        return {ad: veri for ad, veri, _mime in kanit["dosyalar"]}


class Yardimcilar(DeneyTemel):
    def test_sabitler_ve_hata_turu(self):
        self.assertEqual(deney.SINIR_DENEME, 16)
        self.assertEqual(deney.SINIR_ZAMANLAMA, 12)
        self.assertEqual(deney.SINIR_TOPLU, 25)
        self.assertTrue(issubclass(deney.DeneyHata, ValueError))

    def test_url_deger_ve_kur(self):
        self.assertEqual(deney._url_deger(URL, "q"), "1")
        self.assertEqual(deney._url_deger(URL, "dil"), "tr")
        self.assertIsNone(deney._url_deger(URL, "yok"))
        yeni = deney._url_kur(URL + "#bolum", "q", "a b'&")
        self.assertNotIn("#", yeni)
        self.assertEqual(deney._url_deger(yeni, "q"), "a b'&")
        self.assertEqual(deney._url_deger(yeni, "dil"), "tr")
        self.assertIn("q=a%20b%27%26", yeni)

    def test_parametre_adi_reddi(self):
        for ad in ("", "a b", "q=1", "x" * 65, "q;drop", "ğ", None, 3):
            with self.subTest(ad=ad):
                with self.assertRaises(deney.DeneyHata):
                    deney.sqli_dene(URL, ad)

    def test_parametre_yoksa_hata(self):
        for fn in (lambda: deney.sqli_dene(URL, "yok"),
                   lambda: deney.zamanlama_dene(URL, "yok"),
                   lambda: deney.batch_probe(URL, "yok")):
            with self.assertRaises(deney.DeneyHata):
                fn()


class Kapi(DeneyTemel):
    def test_yetkisiz_kapsam_hata(self):
        self.izin.stop()
        self._izin = None
        with self.assertRaises(kapsam.KapsamHata):
            deney.sqli_dene("http://127.0.0.1:9/?q=1", "q")

    def test_izin_kapsam_hatasi_yutulmaz(self):
        self.izin.side_effect = kapsam.KapsamHata("izinsiz")
        for fn in (lambda: deney.sqli_dene(URL, "q"),
                   lambda: deney.zamanlama_dene(URL, "q"),
                   lambda: deney.batch_probe(URL, "q")):
            with self.assertRaises(kapsam.KapsamHata):
                fn()

    def test_bekci_kapsam_hatasi_yutulmaz(self):
        with mock.patch("guvenlik.bekci.http_istek", side_effect=kapsam.KapsamHata("kapsam")):
            with self.assertRaises(kapsam.KapsamHata):
                deney.sqli_dene(URL, "q")
            with self.assertRaises(kapsam.KapsamHata):
                deney.batch_probe(URL, "q")

    def test_her_istek_aktif_ve_get(self):
        with mock.patch("guvenlik.bekci.http_istek", return_value=_yanit()) as istek:
            deney.sqli_dene(URL, "q", en_cok=1)
            deney.batch_probe(URL, "q", degerler=("a",))
        for c in istek.call_args_list:
            self.assertEqual(c.kwargs.get("seviye"), "aktif")
            self.assertEqual(c.kwargs.get("yontem", "GET"), "GET")


class SqlDenemesi(DeneyTemel):
    def test_temel_kararsiz_belirsiz(self):
        yanitlar = [_yanit(200, b"bir"), _yanit(200, b"iki")]
        with mock.patch("guvenlik.bekci.http_istek", side_effect=yanitlar) as istek:
            r = deney.sqli_dene(URL, "q")
        self.assertEqual(r["sonuc"], "belirsiz")
        self.assertIn("temel yanıt kararsız", r["not"])
        self.assertIsNone(r["bulgu"])
        self.assertIsNone(r["kanit"])
        self.assertLessEqual(istek.call_count, 3)

    def test_sql_hata_imzasi_kanitlandi(self):
        gizli = "AKIA" + "IOSFODNN7EXAMPLE"

        def cevap(url, **kw):
            if "q=1%27" in url:
                return _yanit(500, f"SQL syntax error near ... {gizli} parola=yanlis".encode("utf-8"),
                              [("set-cookie", "oturum=çerez-gizli")])
            return _yanit(200, b"sonuc: 1")

        with mock.patch("guvenlik.bekci.http_istek", side_effect=cevap):
            r = deney.sqli_dene(URL, "q")
        self.assertEqual(r["sonuc"], "kanitlandi")
        self.assertEqual(r["parametre"], "q")
        self.assertEqual(r["url"], deney._url_kur(URL, "q", "1'"))
        self.assertEqual(r["denenen"], 1)
        b = r["bulgu"]
        self.assertEqual(set(b), {"baslik", "aciklama", "kanit_metni"})
        self.assertTrue(b["baslik"])

        kanit = deney.kanit_yuku(r)
        self.assertIs(kanit, r["kanit"])
        self.assertEqual(kanit["tur"], "web-enjeksiyon")
        self.assertEqual(kanit["hedef"], URL)
        self.assertEqual(kanit["arac"], "yerlesik-oracle")
        dosyalar = self._dosyalar(kanit)
        self.assertIn("istek-yanit.txt", dosyalar)
        metin = dosyalar["istek-yanit.txt"].decode("utf-8")
        self.assertIn("yontem: GET", metin)
        self.assertIn("yuk: 1'", metin)
        self.assertIn("durum: 500", metin)
        self.assertIn("SQL syntax error", metin)
        self.assertNotIn(gizli, metin)
        self.assertIn("AKIA…", metin)
        self.assertNotIn("çerez-gizli", metin)
        self.assertNotIn("set-cookie", metin.casefold())
        for ad, icerik, mime in kanit["dosyalar"]:
            self.assertIsInstance(ad, str)
            self.assertIsInstance(icerik, bytes)
            self.assertEqual(mime, "text/plain")

    def test_temiz_yanitta_yok(self):
        with mock.patch("guvenlik.bekci.http_istek", return_value=_yanit(200, b"normal sayfa")) as istek:
            r = deney.sqli_dene(URL, "q")
        self.assertEqual(r["sonuc"], "yok")
        self.assertIsNone(r["bulgu"])
        self.assertIsNone(r["kanit"])
        self.assertEqual(r["denenen"], 6)  # sayısal değer: ', '-- -, -, -0, ", ""
        self.assertEqual(istek.call_count, 2 + 6)

    def test_metin_degerde_dort_yuk(self):
        url = "http://127.0.0.1:8080/ara?q=abc"
        with mock.patch("guvenlik.bekci.http_istek", return_value=_yanit(200, b"normal")) as istek:
            r = deney.sqli_dene(url, "q")
        self.assertEqual(r["denenen"], 4)
        self.assertEqual(istek.call_count, 6)

    def test_sayisal_degerde_ek_yukler(self):
        hedefler = []

        def cevap(url, **kw):
            hedefler.append(deney._url_deger(url, "q"))
            return _yanit(200, b"normal")

        with mock.patch("guvenlik.bekci.http_istek", side_effect=cevap):
            r = deney.sqli_dene(URL, "q")
        self.assertEqual(r["denenen"], 6)
        self.assertEqual(hedefler[2:], ["1'", "1'-- -", "1-", "1-0", '1"', '1""'])

    def test_yansiyan_yuk_fark_sayilmaz(self):
        def cevap(url, **kw):
            deger = deney._url_deger(url, "q")
            return _yanit(200, f"deger={deger}".encode("utf-8"))

        with mock.patch("guvenlik.bekci.http_istek", side_effect=cevap):
            r = deney.sqli_dene(URL, "q")
        self.assertEqual(r["sonuc"], "yok")
        self.assertIsNone(r["kanit"])

    def test_kontrollu_fark_ikinci_temelle_kanitlanir(self):
        def cevap(url, **kw):
            deger = deney._url_deger(url, "q")
            if deger == "1'":
                return _yanit(500, b"hata sayfasi")
            return _yanit(200, b"a" * 100)

        with mock.patch("guvenlik.bekci.http_istek", side_effect=cevap) as istek:
            r = deney.sqli_dene(URL, "q")
        self.assertEqual(r["sonuc"], "kanitlandi")
        self.assertIsNotNone(r["kanit"])
        # iki temel + ilk yük + doğrulama temeli
        self.assertEqual(istek.call_count, 4)

    def test_mock_sql_web_esdegermez_fark_boyut_disi(self):
        def cevap(url, **kw):
            deger = deney._url_deger(url, "q")
            if deger == "1'":
                return _yanit(200, b"b" * 200)
            return _yanit(200, b"a" * 100)

        with mock.patch("guvenlik.bekci.http_istek", side_effect=cevap):
            r = deney.sqli_dene(URL, "q")
        self.assertEqual(r["sonuc"], "kanitlandi")

    def test_dogrulama_temeli_kararsizsa_belirsiz(self):
        # doğrulama isteği üçüncü temel istektir; farklı yanıt verince temel kararsız sayılır
        adet = {"temel": 0}

        def cevap2(url, **kw):
            deger = deney._url_deger(url, "q")
            if deger == "1":
                adet["temel"] += 1
                if adet["temel"] == 3:
                    return _yanit(200, b"farkli" * 50)
                return _yanit(200, b"a" * 100)
            if deger == "1'":
                return _yanit(200, b"b" * 500)
            return _yanit(200, b"a" * 100)

        with mock.patch("guvenlik.bekci.http_istek", side_effect=cevap2):
            r = deney.sqli_dene(URL, "q")
        self.assertEqual(r["sonuc"], "belirsiz")
        self.assertIsNone(r["kanit"])

    def test_ag_hatasi_belirsiz_ve_sinir(self):
        with mock.patch("guvenlik.bekci.http_istek", side_effect=OSError("baglanti yok")):
            r = deney.sqli_dene(URL, "q")
        self.assertEqual(r["sonuc"], "belirsiz")

        cagri = {"n": 0}

        def cevap(url, **kw):
            cagri["n"] += 1
            if cagri["n"] <= 2:
                return _yanit(200, b"a" * 100)
            raise OSError("kesildi")

        with mock.patch("guvenlik.bekci.http_istek", side_effect=cevap):
            r = deney.sqli_dene(URL, "q", en_cok=3)
        self.assertEqual(r["sonuc"], "belirsiz")
        self.assertEqual(r["denenen"], 3)
        self.assertEqual(cagri["n"], 5)

    def test_en_cok_siniri_ve_toplam(self):
        with mock.patch("guvenlik.bekci.http_istek", return_value=_yanit(200, b"normal")) as istek:
            r = deney.sqli_dene(URL, "q", en_cok=2)
        self.assertEqual(r["denenen"], 2)
        self.assertEqual(istek.call_count, 4)
        with mock.patch("guvenlik.bekci.http_istek", return_value=_yanit(200, b"normal")) as istek:
            r = deney.sqli_dene(URL, "q")
        self.assertLessEqual(istek.call_count, 3 + deney.SINIR_DENEME)

    def test_kanit_metnine_sir_parola_girmez(self):
        sir = "ghp_" + "A" * 24

        def cevap(url, **kw):
            deger = deney._url_deger(url, "q")
            if "'" in deger:
                return _yanit(500, f"mysql error {sir}".encode(),
                              [("set-cookie", "oturum=çerez-gizli"), ("x-parola", "yanlis-parola")])
            return _yanit(200, b"ok")

        with mock.patch("guvenlik.bekci.http_istek", side_effect=cevap):
            r = deney.sqli_dene(URL, "q")
        self.assertEqual(r["sonuc"], "kanitlandi")
        kanit = r["kanit"]
        tum = " ".join(str(kanit[k]) for k in ("hedef", "aciklama", "ozet"))
        for _, icerik, _m in kanit["dosyalar"]:
            tum += " " + icerik.decode("utf-8", "replace")
        self.assertNotIn(sir, tum)
        self.assertIn("ghp_…", tum)
        self.assertNotIn("çerez-gizli", tum)
        self.assertNotIn("yanlis-parola", tum)


class ZamanlamaDenemesi(DeneyTemel):
    class SahteSaat:
        def __init__(self, gecikme_var=True):
            self.simdi = 100.0
            self.gecikme_var = gecikme_var

        def __call__(self):
            return self.simdi

        def ilerle(self, miktar):
            self.simdi += miktar

    def test_zamanlama_kanitlandi(self):
        saat = self.SahteSaat()

        def cevap(url, **kw):
            deger = deney._url_deger(url, "q")
            if deger and ("SLEEP(1)" in deger or "pg_sleep(1)" in deger or "sleep 1 " in deger):
                saat.ilerle(1.0)
            else:
                saat.ilerle(0.05)
            return _yanit(200, b"ok")

        with mock.patch("guvenlik.bekci.http_istek", side_effect=cevap):
            r = deney.zamanlama_dene(URL, "q", gecikme=1.0, saat=saat)
        self.assertEqual(r["sonuc"], "kanitlandi")
        self.assertEqual(r["parametre"], "q")
        self.assertEqual(r["bulgu"]["baslik"].lower().find("zaman"), 0)
        kanit = r["kanit"]
        self.assertEqual(kanit["arac"], "yerlesik-oracle-zaman")
        self.assertEqual(kanit["tur"], "web-enjeksiyon")
        metin = self._dosyalar(kanit)["istek-yanit.txt"].decode("utf-8")
        self.assertIn("yontem: GET", metin)
        self.assertIn("durum: 200", metin)
        self.assertIn("yuk: ", metin)

    def test_gecikme_yoksa_yok(self):
        saat = self.SahteSaat()

        def cevap(url, **kw):
            saat.ilerle(0.05)
            return _yanit(200, b"ok")

        with mock.patch("guvenlik.bekci.http_istek", side_effect=cevap) as istek:
            r = deney.zamanlama_dene(URL, "q", gecikme=1.0, saat=saat)
        self.assertEqual(r["sonuc"], "yok")
        self.assertIsNone(r["kanit"])
        self.assertEqual(istek.call_count, 10)

    def test_kontrol_hizli_degilse_yok(self):
        saat = self.SahteSaat()

        def cevap(url, **kw):
            saat.ilerle(1.0)  # kontrol de gecikmeli: kanıt değil
            return _yanit(200, b"ok")

        with mock.patch("guvenlik.bekci.http_istek", side_effect=cevap):
            r = deney.zamanlama_dene(URL, "q", gecikme=1.0, saat=saat)
        self.assertEqual(r["sonuc"], "yok")

    def test_temel_kararsizsa_belirsiz(self):
        saat = self.SahteSaat()
        sayac = {"n": 0}

        def cevap(url, **kw):
            sayac["n"] += 1
            saat.ilerle(0.05)
            return _yanit(200, b"ok") if sayac["n"] == 1 else _yanit(500, b"hata")

        with mock.patch("guvenlik.bekci.http_istek", side_effect=cevap):
            r = deney.zamanlama_dene(URL, "q", gecikme=1.0, saat=saat)
        self.assertEqual(r["sonuc"], "belirsiz")

    def test_ag_hatasinda_belirsiz(self):
        saat = self.SahteSaat()
        with mock.patch("guvenlik.bekci.http_istek", side_effect=OSError("yok")):
            r = deney.zamanlama_dene(URL, "q", gecikme=1.0, saat=saat)
        self.assertEqual(r["sonuc"], "belirsiz")

    def test_zamanlama_toplam_siniri_asilmaz(self):
        saat = self.SahteSaat()
        with mock.patch("guvenlik.bekci.http_istek",
                        side_effect=lambda url, **kw: (saat.ilerle(0.05), _yanit(200, b"ok"))[1]) as istek:
            r = deney.zamanlama_dene(URL, "q", gecikme=1.0, saat=saat)
        self.assertEqual(r["sonuc"], "yok")
        self.assertLessEqual(istek.call_count, deney.SINIR_ZAMANLAMA)
        with mock.patch("guvenlik.bekci.http_istek", return_value=_yanit(200, b"ok")) as istek:
            r = deney.zamanlama_dene(URL, "q", en_cok=3)
        self.assertLessEqual(istek.call_count, 3)


class TopluDeneme(DeneyTemel):
    def test_batch_yansima_ve_sinir(self):
        degerler = [f"d{i}" for i in range(30)]
        cagri = []

        def cevap(url, **kw):
            d = deney._url_deger(url, "q")
            cagri.append(d)
            if d == "d0":
                return _yanit(200, f"echo {d}".encode())
            if d == "d1":
                return _yanit(200, f"echo {html.escape(d)}".encode())
            if d == "<x>":
                return _yanit(200, b"echo &lt;x&gt;")
            if d == "\"'":
                return _yanit(200, b"echo &quot;&#x27;")
            return _yanit(200, b"temiz")

        with mock.patch("guvenlik.bekci.http_istek", side_effect=cevap) as istek:
            r = deney.batch_probe(URL, "q", degerler=degerler)
        self.assertEqual(r["denenen"], deney.SINIR_TOPLU)
        self.assertEqual(len(r["sonuclar"]), deney.SINIR_TOPLU)
        self.assertEqual(istek.call_count, deney.SINIR_TOPLU)
        self.assertEqual(len(cagri), deney.SINIR_TOPLU)
        self.assertTrue(r["sonuclar"][0]["yansidi"])
        self.assertTrue(r["sonuclar"][1]["yansidi"])
        self.assertFalse(r["sonuclar"][2]["yansidi"])
        for s in r["sonuclar"]:
            self.assertEqual(set(s), {"deger", "durum", "boyut", "yansidi"})

    def test_batch_varsayilan_yansima_html_kacisli(self):
        def cevap(url, **kw):
            d = deney._url_deger(url, "q")
            if d in ("{{7*7}}", "<x>", "\"'"):
                return _yanit(200, f"yansima: {html.escape(d)}".encode())
            return _yanit(200, b"yansima: farkli")

        with mock.patch("guvenlik.bekci.http_istek", side_effect=cevap):
            r = deney.batch_probe(URL, "q")
        self.assertEqual(r["denenen"], 4)
        yansimalar = {s["deger"]: s["yansidi"] for s in r["sonuclar"]}
        self.assertTrue(yansimalar["{{7*7}}"])
        self.assertFalse(yansimalar["${7*7}"])  # farklı metin yansıdı
        self.assertTrue(yansimalar["<x>"])
        self.assertTrue(yansimalar["\"'"])

    def test_batch_str_olmayan_deger_reddi(self):
        with self.assertRaises(deney.DeneyHata):
            deney.batch_probe(URL, "q", degerler=("a", 1))

    def test_batch_ag_hatasi_sonucu_none(self):
        with mock.patch("guvenlik.bekci.http_istek", side_effect=OSError("yok")):
            r = deney.batch_probe(URL, "q", degerler=("a", "b"))
        self.assertEqual(r["denenen"], 2)
        self.assertTrue(all(s["durum"] is None and not s["yansidi"] for s in r["sonuclar"]))

    def test_kanit_yuku(self):
        self.assertIsNone(deney.kanit_yuku({}))
        self.assertIsNone(deney.kanit_yuku({"kanit": None}))
        self.assertIsNone(deney.kanit_yuku(None))
        k = {"tur": "web-enjeksiyon"}
        self.assertIs(deney.kanit_yuku({"kanit": k}), k)


if __name__ == "__main__":
    unittest.main()
