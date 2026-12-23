"""guvenlik ev: tam otomatik ev ağı denetimi. Gerçek tarama yapılmaz; ağ/araç sınırları yamalanır."""

import contextlib
import io
import unittest
from unittest import mock

from yardim import Temel

from guvenlik import ag, cihaz, cli, ev, izin, kapsam, kosu, web, yetki

GECIT = "aa:bb:cc:dd:ee:ff"          # ev ağının çıkış noktası (modem) MAC'i
BASKA = "11:22:33:44:55:66"          # başka bir ağın çıkış noktası
TELEFON_MAC = "02:aa:bb:cc:dd:ee"    # yerel yönetimli (rastgele Wi-Fi adresi)


def calistir(*argv):
    cikti, hata = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(cikti), contextlib.redirect_stderr(hata):
        kod = cli.ana(list(argv))
    return kod, cikti.getvalue(), hata.getvalue()


def _envanter(cihazlar):
    return {"cihazlar": cihazlar, "cidr": "192.168.1.0/24"}


def _tara_bilgi(acik_port):
    return {"ad": "ag-tara-x", "tur": "ag", "hatalar": [], "bulgu_sayisi": 0,
            "ek": {"acik_port": acik_port, "taranan": {ip: f"c{i}" for i, ip in enumerate(acik_port)}}}


class Yardimci(Temel):
    """Ağ ve tarama sınırlarını yamalayarak denetle()'yi çalıştırır; onay sahte motordan geçer."""

    def setUp(self):
        super().setUp()
        self.motor(karar="True")  # blanket onay True döner; istenenler self.sorulan()'da
        self._gecit = {GECIT}
        self._env = _envanter([
            {"ip": "192.168.1.1", "mac": GECIT, "uretici": "AVM"},
            {"ip": "192.168.1.50", "mac": "b8:cc:dd:ee:ff:00", "uretici": "Hikvision"},
            {"ip": "192.168.1.60", "mac": TELEFON_MAC, "uretici": "Apple"},
        ])
        self._acik = {"192.168.1.1": [80, 443], "192.168.1.50": [8080], "192.168.1.60": [62078]}
        self.p = []
        for hedef, deger in (
            (("gecit_macleri",), lambda: set(self._gecit)),
            (("_kapsama_al",), lambda: "192.168.1.0/24"),
        ):
            yama = mock.patch.object(ev, hedef[0], side_effect=deger)
            self.p.append(yama); yama.start()
        for modul, ad, deger in (
            (ag, "kesfet", lambda *a, **k: {"ad": "ag-kesfet-x", "hedef": "192.168.1.0/24", "hatalar": [], "ek": {"cihaz_sayisi": 3}}),
            (ag, "son_envanter", lambda: self._env),
            (ag, "_bu_makine", lambda ip: False),
            (ag, "tara", lambda *a, **k: _tara_bilgi(self._acik)),
            (web, "tara", lambda url, *a, **k: {"ad": f"web-{url}", "hatalar": []}),
        ):
            yama = mock.patch.object(modul, ad, side_effect=deger)
            self.p.append(yama); yama.start()

    def tearDown(self):
        for y in reversed(self.p):
            y.stop()
        super().tearDown()


class Akis(Yardimci):
    def test_ilk_kosu_tek_onay_sorar_ve_blanket_yetki_yazar(self):
        self.assertIsNone(yetki.oto_kaydi())
        s = ev.denetle()
        self.assertTrue(s["onay_istendi"])
        self.assertEqual(len(self.sorulan()), 1, "tam otomatik akış tek onay sormalı")
        k = yetki.oto_kaydi()
        self.assertIsNotNone(k)
        self.assertEqual(k["gecit"], [GECIT])
        self.assertIsNone(k["bitis"], "blanket yetki süresizdir")

    def test_ikinci_kosu_onay_sormaz(self):
        ev.denetle()
        n = len(self.sorulan())
        s = ev.denetle()
        self.assertFalse(s["onay_istendi"])
        self.assertEqual(len(self.sorulan()), n, "verilmiş yetki için yeniden sorulmaz")

    def test_cihazlari_kendi_bulur_ve_kaydeder(self):
        s = ev.denetle()
        kayitli = cihaz.oku()
        self.assertEqual(len(kayitli), 3, "keşfedilen üç cihaz da elle sorulmadan kaydedilmeli")
        self.assertEqual(len(s["eklenen"]), 3)
        self.assertTrue(all(k.get("oto") for k in kayitli), "otomatik kayıtlar oto işaretli olmalı")
        self.assertTrue(all(k["kimlik"]["tur"] == "mac" for k in kayitli), "cihaz IP ile değil MAC kimliğiyle tutulur")

    def test_modem_kamera_telefon_dahil_aktif_test(self):
        s = ev.denetle()
        # 80,443 (modem), 8080 (kamera) web portu; 62078 (iPhone) web değil -> 3 aktif deneme
        self.assertEqual(len(s["aktif"]), 3)
        portlar = sorted(a["port"] for a in s["aktif"])
        self.assertEqual(portlar, [80, 443, 8080])
        self.assertTrue(all(a["kosu"] for a in s["aktif"]))

    def test_rapor_dosyasi_yazilir(self):
        s = ev.denetle()
        from pathlib import Path
        self.assertTrue(Path(s["rapor"]).is_file())
        metin = Path(s["rapor"]).read_text(encoding="utf-8")
        self.assertIn("# Ev ağı güvenlik raporu", metin)

    def test_baska_agda_tarama_reddedilir(self):
        ev.denetle()  # ev ağında blanket yetki al
        self._gecit = {BASKA}  # kafe/iş ağına geç
        with self.assertRaises(kapsam.KapsamHata):
            ev.denetle()

    def test_gecit_yoksa_hata(self):
        self._gecit = set()
        with self.assertRaises(kapsam.KapsamHata):
            ev.denetle()

    def test_sifirla_geri_alir_ve_cikar(self):
        ev.denetle()
        self.assertIsNotNone(yetki.oto_kaydi())
        n = len(self.sorulan())
        s = ev.denetle(sifirla=True)             # yalnız geri al ve çık: yeni onay YOK, tarama YOK
        self.assertIsNone(yetki.oto_kaydi(), "sıfırlama blanket yetkiyi silmeli")
        self.assertEqual(s["sifirlandi"], 1)
        self.assertEqual(len(self.sorulan()), n, "sıfırlama yeniden onay sormamalı")
        self.assertIsNone(s["rapor"], "sıfırlama tarama/rapor yapmamalı")
        self.assertEqual(s["aktif"], [])

    def test_sifirla_yetki_yokken_de_calisir(self):
        s = ev.denetle(sifirla=True)             # hiç yetki yokken: hatasız, 0 silinir
        self.assertEqual(s["sifirlandi"], 0)
        self.assertEqual(self.sorulan(), [])

    def test_cli_ev_komutu(self):
        kod, cikti, hata = calistir("ev")
        self.assertEqual(kod, 0, hata)
        self.assertIn("katmanlı rapor", cikti)
        self.assertIsNotNone(yetki.oto_kaydi())

    def test_cli_ev_sifirla(self):
        ev.denetle()
        kod, cikti, hata = calistir("ev", "--sifirla")
        self.assertEqual(kod, 0, hata)
        self.assertIn("geri alındı", cikti)
        self.assertIsNone(yetki.oto_kaydi())


class OnayReddi(Yardimci):
    def setUp(self):
        super().setUp()
        self.motor(karar="False")  # kullanıcı tek onayı reddediyor

    def test_onay_reddedilirse_yetki_yazilmaz(self):
        from guvenlik import onay
        with self.assertRaises(onay.OnayHata):
            ev.denetle()
        self.assertIsNone(yetki.oto_kaydi(), "onay reddedilince blanket yetki yazılmamalı")
        self.assertEqual(cihaz.oku(), [], "onay reddedilince cihaz kaydedilmemeli, tarama yapılmamalı")

    def test_cli_onay_reddi_cikis_2(self):
        kod, cikti, hata = calistir("ev")
        self.assertEqual(kod, 2, "onay reddi temiz çıkış (2) vermeli, çökme değil")


class Yardimcilar(Temel):
    """Ağ gerektirmeyen saf yardımcılar."""

    def test_yerel_yonetimli_mac(self):
        self.assertTrue(ev._yerel_yonetimli("02:11:22:33:44:55"))
        self.assertTrue(ev._yerel_yonetimli(TELEFON_MAC))
        self.assertFalse(ev._yerel_yonetimli("00:11:22:33:44:55"))
        self.assertFalse(ev._yerel_yonetimli("bozuk"))

    def test_sinif_tahmin(self):
        g = {GECIT}
        self.assertEqual(ev._sinif_tahmin({"mac": GECIT, "uretici": "AVM"}, g), "modem")
        self.assertEqual(ev._sinif_tahmin({"mac": TELEFON_MAC, "uretici": ""}, g), "telefon")
        self.assertEqual(ev._sinif_tahmin({"mac": "b8:bb", "uretici": "Hikvision Ltd"}, g), "iot")
        self.assertEqual(ev._sinif_tahmin({"mac": "00:bb", "uretici": "Samsung"}, g), "telefon")
        self.assertEqual(ev._sinif_tahmin({"mac": "00:bb", "uretici": "Bilinmeyen"}, g), "diger")

    def test_ad_uret(self):
        self.assertEqual(ev._ad_uret({"uretici": "TP-Link Technologies", "ip": "192.168.1.9"}), "TP-Link-Technologies-9")
        self.assertTrue(ev._ad_uret({"uretici": "", "ip": "10.0.0.5"}).endswith("-5"))

    def test_onay_metni_sinirda_ve_kapsamli(self):
        baslik, metin = ev.onay_metni({GECIT})
        self.assertLessEqual(len(metin), 600)
        for parca in ("modem", "kamera", "IoT", "telefon", "--sifirla", "Bir kez"):
            self.assertIn(parca, metin)

    def test_web_hedefleri_yalniz_web_portu(self):
        bilgi = _tara_bilgi({"192.168.1.1": [22, 80, 443], "192.168.1.9": [62078]})
        hedefler = ev._web_hedefleri(bilgi)
        self.assertEqual(sorted(p for _, p, _ in hedefler), [80, 443])

    def test_katman_eslemesi(self):
        self.assertEqual(ev._katman({"kural": "redis"}, "diger"), "servis")
        self.assertEqual(ev._katman({"kural": "tr069"}, "diger"), "modem")
        self.assertEqual(ev._katman({"kural": "x"}, "modem"), "modem")
        self.assertEqual(ev._katman({"kural": "rtsp"}, "diger"), "ag")
        self.assertEqual(ev._katman({"kural": "x"}, "iot"), "ag")
        self.assertEqual(ev._katman({"kural": "ssh"}, "diger"), "cihaz")
        self.assertEqual(ev._katman({"kural": "x"}, "bilgisayar"), "cihaz")

    def test_erisim_zinciri_bos_ve_dolu(self):
        bos = {ad: [] for ad, _, _ in ev.KATMANLAR}
        self.assertEqual(ev._erisim_zinciri(bos, {}), [])
        dolu = dict(bos); dolu["modem"] = [{}]; dolu["ag"] = [{}]
        satir = "\n".join(ev._erisim_zinciri(dolu, {}))
        self.assertIn("internet", satir)
        self.assertIn("→", satir)
        self.assertIn("cihazdan cihaza geçilmez", satir)

    def test_rapor_gorulemeyen_katmanlar_ve_notlar(self):
        s = {"gecit": [GECIT], "eklenen": [], "aktif": [], "tara": None}
        with mock.patch.object(ev, "_toplu_bulgular", return_value=[]):
            metin = ev.rapor_md(s)
        self.assertIn("1. Veriler ve yedekler", metin)
        self.assertIn("2. Hesaplar ve parolalar", metin)
        self.assertIn("bakılamadı", metin)            # görülemeyen katman "temiz" değil
        self.assertIn("güvenli", metin)               # OpenChamber: bilerek açık, kapatmak gerekmez
        self.assertNotIn("## Önce şu üçünü yapın", metin)

    def test_rapor_yalniz_bulgu_duzeltme_yok(self):
        # Kullanıcı isteği: rapor düzeltme/öneri yazmaz, yalnız bulguyu raporlar.
        acik = [{"id": "G-1", "ciddiyet": "yuksek", "baslik": "Açık panel", "konum": "192.168.1.1:80",
                 "durum": "acik", "kural": "tr069", "tur": "ag", "oneri": "WAN erişimini kapatın"}]
        s = {"gecit": [GECIT], "eklenen": [], "aktif": [], "tara": None}
        with mock.patch.object(ev, "_toplu_bulgular", return_value=acik):
            metin = ev.rapor_md(s)
        self.assertNotIn("Ne yapmalı", metin, "rapor düzeltme bölümü yazmamalı")
        self.assertNotIn("WAN erişimini kapatın", metin, "bulgunun 'oneri' düzeltmesi rapora girmemeli")
        self.assertIn("yalnız bulguları listeler", metin)   # findings-only başlık notu
        self.assertIn("G-1", metin)                          # bulgunun kendisi raporlanır

    def test_rapor_rastgele_mac_notu(self):
        cihaz.oto_ekle("telefon-9", "telefon", TELEFON_MAC)
        s = {"gecit": [GECIT], "eklenen": [], "aktif": [], "tara": None}
        with mock.patch.object(ev, "_toplu_bulgular", return_value=[]):
            metin = ev.rapor_md(s)
        self.assertIn("rastgele", metin)              # telefonların değişen Wi-Fi adresi açıklanmalı


class OtoYetkiKapisi(Temel):
    """izin.oto_aktif_dogrula güvenlik kapısı: ağ kilidi, kayıtlı cihaz ve özel IP şartı (fail-closed)."""

    def _yerel_url(self):
        return "http://127.0.0.1:3000/"

    def test_yetki_yokken_reddedilir(self):
        with mock.patch.object(izin, "gecit_macleri", return_value={GECIT}):
            with self.assertRaises(kapsam.KapsamHata):
                izin.oto_aktif_dogrula(self._yerel_url())

    def test_yerel_cihaz_ve_gecerli_yetki_butun_turler(self):
        self.cihaz(ad="pc", sinif="bilgisayar", kimlik="yerel")
        yetki.oto_ver({GECIT})
        with mock.patch.object(izin, "gecit_macleri", return_value={GECIT}):
            turler = izin.oto_aktif_dogrula(self._yerel_url())
        self.assertEqual(set(turler), set(yetki.TURLER), "ev yetkisi bütün aktif test türlerini açar")

    def test_baska_agda_reddedilir(self):
        self.cihaz(ad="pc", sinif="bilgisayar", kimlik="yerel")
        yetki.oto_ver({GECIT})
        with mock.patch.object(izin, "gecit_macleri", return_value={BASKA}):  # kafe/iş
            with self.assertRaises(kapsam.KapsamHata):
                izin.oto_aktif_dogrula(self._yerel_url())

    def test_genel_ip_ev_yetkisiyle_bile_reddedilir(self):
        self.cihaz(ad="pc", sinif="bilgisayar", kimlik="yerel")
        yetki.oto_ver({GECIT})
        with mock.patch.object(izin, "gecit_macleri", return_value={GECIT}):
            with self.assertRaises(kapsam.KapsamHata):
                izin.oto_aktif_dogrula("http://93.184.216.34/")  # özel değil: reddedilmeli

    def test_kayitsiz_ozel_ip_reddedilir(self):
        yetki.oto_ver({GECIT})  # yetki var ama 127.0.0.1 kayıtlı cihaz değil
        with mock.patch.object(izin, "gecit_macleri", return_value={GECIT}):
            with self.assertRaises(kapsam.KapsamHata):
                izin.oto_aktif_dogrula(self._yerel_url())


class YetkiListe(Temel):
    """Blanket onay denetlenebilir olmalı: `yetki liste`de 'geçersiz' değil, açık bir satır olarak görünür."""

    def test_blanket_onay_listede_dogru_gorunur(self):
        yetki.oto_ver({GECIT})
        kod, cikti, hata = calistir("yetki", "liste")
        self.assertEqual(kod, 0, hata)
        self.assertIn("ev tam-otomatik blanket onayı", cikti)
        self.assertIn(GECIT, cikti)
        self.assertNotIn("(geçersiz)", cikti, "blanket onay 'geçersiz' diye yanlış etiketlenmemeli")


if __name__ == "__main__":
    unittest.main()
