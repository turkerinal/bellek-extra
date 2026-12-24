"""İzin kararı ve onay isteyen CLI akışları uçtan uca (sahte motorla)."""

import contextlib
import io
import unittest
from unittest import mock

from yardim import Temel

from guvenlik import cihaz, cli, izin, kapsam, yetki

MAC = "aa:11:22:33:44:55"


def calistir(*argv):
    cikti, hata = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(cikti), contextlib.redirect_stderr(hata):
        kod = cli.ana(list(argv))
    return kod, cikti.getvalue(), hata.getvalue()


class Karar(Temel):
    def komsu(self, **tablo):
        izin._onbellek.update(zaman=float("inf"), gecit={"192.168.1.254"}, tablo={
            "192.168.1.254": "ca:00:00:00:00:01", **{k.replace("_", "."): v for k, v in tablo.items()}})

    def test_cihaz_ip_degisse_de_izin_cihazi_izler(self):
        self.cihaz(kimlik=MAC)
        self.komsu(**{"192_168_1_5": MAC})
        izin.dogrula("192.168.1.5", "kesif")
        self.komsu(**{"192_168_1_9": MAC, "192_168_1_5": "bb:22:33:44:55:66"})
        izin.dogrula("192.168.1.9", "kesif")
        with self.assertRaises(kapsam.KapsamHata):
            izin.dogrula("192.168.1.5", "kesif")

    def test_aktif_yetki_ip_el_degistirince_duser(self):
        self.cihaz(kimlik=MAC, servisler=["http://cihaz:8080/"], turler=["web-tarama"])
        self.komsu(**{"192_168_1_5": MAC})
        self.assertEqual(izin.aktif_dogrula("http://192.168.1.5:8080/x"), ["web-tarama"])
        for url in ("http://192.168.1.5:9090/", "https://192.168.1.5:8080/"):
            with self.subTest(url=url), self.assertRaises(kapsam.KapsamHata):
                izin.aktif_dogrula(url)
        self.komsu(**{"192_168_1_5": "bb:22:33:44:55:66"})
        with self.assertRaises(kapsam.KapsamHata):
            izin.aktif_dogrula("http://192.168.1.5:8080/x")

    def test_kapsam_kaydi_aktif_teste_yetmez(self):
        kapsam.ekle(kapsam.hazirla("http://127.0.0.1:8080/", "kesif"))
        with self.assertRaises(kapsam.KapsamHata):
            izin.aktif_dogrula("http://127.0.0.1:8080/")

    def test_dogrula_aktif_seviyeyi_cihazla_da_gecirmez(self):
        self.cihaz(servisler=["http://127.0.0.1:8080/"], turler=["web-tarama"])
        with self.assertRaises(kapsam.KapsamHata):
            izin.dogrula("http://127.0.0.1:8080/", "aktif")

    def test_genel_ip_mac_eslesse_de_izin_almaz(self):
        self.cihaz(kimlik=MAC)
        self.komsu(**{"8_8_8_8": MAC})
        self.assertFalse(izin.izinli_mi("8.8.8.8", "pasif"))
        with self.assertRaises(kapsam.KapsamHata):
            izin.tara_hedefleri()

    def test_cikis_noktasi_sunucu_diye_kaydedilemez(self):
        k = cihaz.hazirla("Laptop", "sunucu", MAC, ["http://cihaz:80/"])
        self.komsu(**{"192_168_1_1": MAC})
        self.assertEqual(izin.ekleme_denetle(k), "192.168.1.1")
        self.assertIn("192.168.1.1", cihaz.onay_metni(k, "192.168.1.1")[1])
        self.cihaz("Laptop", "sunucu", MAC, ["http://cihaz:80/"], ["web-tarama"])
        izin.aktif_dogrula("http://192.168.1.1:80/")
        for bilinmeyen in (set(), {"10.9.9.9"}):
            izin._onbellek["gecit"] = bilinmeyen
            with self.assertRaises(kapsam.KapsamHata):
                izin.ekleme_denetle(k)
        izin._onbellek["gecit"] = {"192.168.1.1"}
        self.addCleanup(izin._onbellek.update, gecit=frozenset())
        with self.assertRaises(kapsam.KapsamHata):
            izin.ekleme_denetle(k)
        with self.assertRaises(kapsam.KapsamHata):
            izin.aktif_dogrula("http://192.168.1.1:80/")

    def test_ev_agina_cozulen_alan_adi_aktif_teste_kapali(self):
        self.cihaz(kimlik="ornek.com", servisler=["https://ornek.com/"], turler=["web-tarama"])
        for ip, izinli in (("8.8.8.8", True), ("192.168.1.1", False), ("127.0.0.1", False),
                            ("64:ff9b::c0a8:101", False), ("224.0.0.1", False), ("2606:4700::1111", True)):
            with self.subTest(ip=ip), mock.patch("socket.getaddrinfo", return_value=[(0, 0, 0, "", (ip, 0))]):
                if izinli:
                    izin.aktif_dogrula("https://ornek.com/")
                else:
                    with self.assertRaises(kapsam.KapsamHata):
                        izin.aktif_dogrula("https://ornek.com/")

    def test_onay_metinleri_en_uzun_girdiyle_sigar(self):
        k = cihaz.hazirla("a" * 60, "sunucu", "yerel", ["http://127.0.0.1:65535/" + "x" * 177,
                                                       "ssh://127.0.0.1:22/"])
        for t in yetki.TURLER:
            servis = k["servisler"][1] if t == "cihaz-komut" else k["servisler"][0]
            metin = yetki.onay_metni(k, yetki.hazirla(k, servis, t))[1]
            self.assertLessEqual(len(metin), 600)
            self.assertIn(yetki.TURLER[t], metin)

    def test_alan_servisi_yalniz_kendi_portunda(self):
        self.cihaz(kimlik="ornek.com", servisler=["https://ornek.com/"])
        izin.host_dogrula("ornek.com", 443, "pasif")
        with self.assertRaises(kapsam.KapsamHata):
            izin.host_dogrula("ornek.com", 22, "pasif")

    def test_bozuk_dosyalar_izin_vermez(self):
        self.cihaz(servisler=["http://127.0.0.1:8080/"], turler=["web-tarama"])
        for ad in ("yetkiler.json", "cihazlar.json"):
            yol = kapsam.ayar.ayar_dizini() / ad
            eski = yol.read_text(encoding="utf-8")
            yol.write_text("{", encoding="utf-8")
            with self.subTest(ad=ad), self.assertRaises(kapsam.KapsamHata):
                izin.aktif_dogrula("http://127.0.0.1:8080/")
            yol.write_text(eski, encoding="utf-8")


class Akis(Temel):
    EKLE = ("cihaz", "ekle", "Kutu", "--sinif", "sunucu", "--yerel", "--servis", "http://127.0.0.1:8080/")

    def test_onayla_eklenir_yetki_bir_kez_sorulur(self):
        self.motor()
        self.assertEqual(calistir(*self.EKLE)[0], 0)
        self.assertEqual(calistir("yetki", "ver", "Kutu", "--tur", "web-tarama")[0], 0)
        self.assertEqual(len(self.sorulan()), 2)
        self.assertTrue(all(b["duzey"] == "pin" for _, _, b in self.sorulan()))
        self.assertIn("http://127.0.0.1:8080/", self.sorulan()[1][1])
        self.assertEqual(izin.aktif_dogrula("http://127.0.0.1:8080/"), ["web-tarama"])
        self.assertEqual(len(self.sorulan()), 2)

    def test_ret_hicbir_sey_yazmaz(self):
        self.motor("False")
        self.assertEqual(calistir(*self.EKLE)[0], 2)
        self.assertEqual(calistir("kapsam", "ekle", "192.168.1.0/24")[0], 2)
        self.assertEqual((cihaz.oku(), kapsam.oku()["hedefler"]), ([], []))
        self.cihaz(servisler=["http://127.0.0.1:8080/"])
        self.assertEqual(calistir("yetki", "ver", "Kutu", "--tur", "riskli")[0], 2)
        self.assertEqual(yetki.oku(), [])

    def test_motor_yoksa_eklenmez(self):
        self.path_bos = self.ev / "bos"
        self.path_bos.mkdir()
        import os
        os.environ["PATH"] = str(self.path_bos)
        kod, _, hata = calistir(*self.EKLE)
        self.assertEqual(kod, 2)
        self.assertIn("bellek_vault", hata)
        self.assertEqual(cihaz.oku(), [])

    def test_servis_kullanicinin_yazdigi_gibi_verilip_geri_alinir(self):
        self.motor()
        k = self.cihaz("NAS", "sunucu", MAC, ["http://192.168.7.5:9000/app/", "http://192.168.7.5:80/"])
        url = "http://192.168.7.5:9000/app/"
        self.assertEqual(calistir("yetki", "ver", "NAS", "--tur", "web-tarama", "--servis", url)[0], 0)
        self.assertTrue(yetki.var_mi(k["id"], "http://cihaz:9000/app", "web-tarama"))
        self.assertEqual(calistir("yetki", "geri-al", "NAS", "--servis", "http://192.168.7.5/")[0], 1)
        self.assertEqual(calistir("yetki", "geri-al", "NAS", "--servis", url)[0], 0)
        self.assertEqual(yetki.oku(), [])

    def test_modeme_yetki_onay_sorulmadan_reddedilir(self):
        self.motor()
        self.cihaz("Modem", "modem", MAC)
        self.assertEqual(calistir("yetki", "ver", "Modem", "--tur", "web-tarama", "--servis", "http://cihaz:80/")[0], 1)
        self.assertEqual(self.sorulan(), [])

    def test_silinen_cihazin_yetkisi_yeniden_eklenince_gelmez(self):
        self.motor()
        self.cihaz(servisler=["http://127.0.0.1:8080/"], turler=["web-tarama"])
        self.assertEqual(calistir("cihaz", "sil", "Kutu")[0], 0)
        self.assertEqual(calistir(*self.EKLE)[0], 0)
        with self.assertRaises(kapsam.KapsamHata):
            izin.aktif_dogrula("http://127.0.0.1:8080/")

    def test_onay_beklerken_degisen_cihaza_yetki_verilmez(self):
        self.cihaz(servisler=["http://127.0.0.1:8080/"])
        yol = cihaz._dosya()
        self.motor(f"(open({str(yol)!r}, 'w').write('{{\"surum\": 1, \"cihazlar\": []}}'), True)[1]")
        self.assertEqual(calistir("yetki", "ver", "Kutu", "--tur", "web-tarama")[0], 1)
        self.assertEqual(yetki.oku(), [])

    def test_cikti_disaridan_gelen_kacis_dizisini_basmaz(self):
        from guvenlik import ayar
        for n, ad in (("1", ""), ("2", "kamera\x1b[2J\nbellek: onayla")):
            ayar.json_yaz(ayar.ag_dizini() / f"envanter-2026010{n}-000000.json",
                          {"cihazlar": [{"ip": f"192.168.1.{n}", "mac": "", "uretici": ad}]})
        _, cikti, _ = calistir("ag", "fark")
        self.assertIn("kamera", cikti)
        self.assertNotIn("\x1b", cikti)
        self.assertFalse(any(x.startswith("bellek:") for x in cikti.splitlines()))

    def test_genel_rapor_her_hedefin_son_kosusu(self):
        d = self.ev / "proje"
        d.mkdir()
        (d / "a.py").write_text("x = 1\n", encoding="utf-8")
        calistir("kod", str(d), "--hizli")
        calistir("kod", str(d), "--hizli")
        kod, cikti, _ = calistir("rapor", "--genel")
        self.assertEqual(kod, 0)
        self.assertIn("birleştirilen koşu: 1", cikti)


if __name__ == "__main__":
    unittest.main()
