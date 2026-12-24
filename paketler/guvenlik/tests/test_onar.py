"""onar.py testleri: şablon planlar, sahte oturumla uygulama, geri alma ve kanıt raporu."""

from unittest import mock

from yardim import Temel

from guvenlik import kanit, onar


class SahteOturum:
    """Ağa çıkmayan sahte oturum: çağrıları kaydeder, komuta göre yanıt döner."""

    def __init__(self, yanitlar=None, hata_komutu=None):
        self.cagrilar = []
        self.yanitlar = yanitlar or {}
        self.hata_komutu = hata_komutu

    def calistir(self, komut, guclu=False):
        self.cagrilar.append({"komut": komut, "guclu": guclu})
        if self.hata_komutu and self.hata_komutu in komut:
            return {"kod": 1, "stdout": "", "stderr": "komut başarısız"}
        for anahtar, yanit in self.yanitlar.items():
            if anahtar in komut:
                return dict(yanit)
        return {"kod": 0, "stdout": "", "stderr": ""}

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False


class PlanTestleri(Temel):
    def test_tum_amaclar_deterministik_ve_alanlari_dolu(self):
        for amac in onar.AMACLAR:
            p1 = onar.plan_uret("ssh://cihaz:22", amac)
            p2 = onar.plan_uret("ssh://cihaz:22", amac)
            self.assertEqual(p1, p2)
            self.assertEqual(p1["servis"], "ssh://cihaz:22")
            self.assertEqual(p1["amac"], amac)
            self.assertTrue(p1["baslik"])
            self.assertIsInstance(p1["riskler"], list)
            self.assertIsInstance(p1["on_kosullar"], list)
            self.assertTrue(p1["adimlar"])
            for i, adim in enumerate(p1["adimlar"], 1):
                self.assertEqual(adim["no"], i)
                self.assertTrue(adim["aciklama"])
                self.assertIn("komut", adim)
                self.assertIsInstance(adim["guclu"], bool)
                self.assertIn("geri_al", adim)

    def test_bilinmeyen_amac_reddedilir(self):
        with self.assertRaises(ValueError):
            onar.plan_uret("ssh://cihaz:22", "bilinmeyen")

    def test_sikilastir_komutlari_ve_geri_al(self):
        p = onar.plan_uret("ssh://cihaz:22", "sikilastir")
        metin = "\n".join(a["komut"] for a in p["adimlar"])
        self.assertIn("uname -a", metin)
        self.assertIn("/etc/os-release", metin)
        self.assertIn("ss -tulpn", metin)
        self.assertIn("cp -a /etc", metin)
        self.assertIn("ufw default deny incoming", metin)
        self.assertIn("telnet.socket", metin)
        uygulama = [a for a in p["adimlar"] if a["guclu"]]
        self.assertTrue(uygulama)
        for adim in uygulama:
            self.assertIn("geri_al", adim)
            self.assertTrue(adim["geri_al"] is None or isinstance(adim["geri_al"], str))

    def test_openwrt_firmware_yoksa_elle_onay(self):
        p = onar.plan_uret("ssh://modem:22", "openwrt")
        metin = "\n".join(a["komut"] for a in p["adimlar"])
        self.assertIn("/etc/openwrt_release", metin)
        self.assertIn("opkg", metin)
        self.assertIn("uci show system", metin)
        self.assertIn("sysupgrade -b", metin)
        sysup = [a for a in p["adimlar"] if "sysupgrade -n" in a["komut"]]
        self.assertTrue(sysup)
        self.assertTrue(sysup[0]["guclu"])
        self.assertTrue(sysup[0].get("elle_onay"))
        self.assertTrue(any("sha256" in k.lower() for k in p["on_kosullar"]))

    def test_openwrt_firmware_ve_sha256_ile_uygulama(self):
        sha = "a" * 64
        p = onar.plan_uret("ssh://modem:22", "openwrt",
                           {"firmware": "/tmp/openwrt.bin", "sha256": sha})
        sysup = [a for a in p["adimlar"] if "sysupgrade -n" in a["komut"]]
        self.assertTrue(sysup)
        self.assertTrue(sysup[0]["guclu"])
        self.assertFalse(sysup[0].get("elle_onay", False))
        self.assertIn(sha, sysup[0]["komut"])
        self.assertIn("sha256sum -c", sysup[0]["komut"])
        # Geçersiz sha256 / firmware yolu elle onaya düşer.
        bozuk = onar.plan_uret("ssh://modem:22", "openwrt",
                               {"firmware": "/tmp/x; rm -rf /", "sha256": "kisa"})
        sysup2 = [a for a in bozuk["adimlar"] if "sysupgrade -n" in a["komut"]]
        self.assertTrue(sysup2[0].get("elle_onay"))
        self.assertNotIn("rm -rf", sysup2[0]["komut"])

    def test_ev_sunucusu_adimlari(self):
        p = onar.plan_uret("ssh://telefon:22", "ev-sunucusu")
        metin = "\n".join(a["komut"] for a in p["adimlar"])
        self.assertIn("adb devices", metin)
        self.assertIn("pm list packages", metin)
        self.assertIn("stay_on_while_plugged_in 3", metin)
        self.assertIn("svc wifi enable", metin)
        self.assertIn("screen_off_timeout 2147483647", metin)
        self.assertIn("apt install -y openssh", metin)
        kurulum = next(a for a in p["adimlar"] if "apt install -y openssh" in a["komut"])
        self.assertTrue(kurulum["guclu"])
        self.assertTrue(kurulum.get("elle_onay"))
        self.assertTrue(any(a.get("elle") for a in p["adimlar"]))

    def test_sunucu_ve_ozet(self):
        p = onar.plan_uret("ssh://pc:22", "sunucu")
        metin = "\n".join(a["komut"] for a in p["adimlar"])
        self.assertIn("docker", metin)
        self.assertIn("systemctl enable --now docker.service", metin)
        self.assertIn("ufw default deny incoming", metin)
        elle = [a for a in p["adimlar"] if a.get("elle_onay")]
        self.assertTrue(elle)
        self.assertTrue(all(a["guclu"] for a in elle))

        o = onar.plan_uret("ssh://pc:22", "ozet")
        self.assertTrue(1 <= len(o["adimlar"]) <= 2)
        ozet_metin = "\n".join(a["aciklama"] + " " + a["komut"] for a in o["adimlar"])
        self.assertIn("bilgi_topla", ozet_metin)
        self.assertIn("getprop", "\n".join(a["komut"] for a in o["adimlar"]))


class UygulamaTestleri(Temel):
    def _plan(self, adimlar):
        return {"servis": "ssh://cihaz:22", "amac": "sikilastir", "baslik": "Deneme",
                "adimlar": adimlar, "riskler": [], "on_kosullar": []}

    def test_kuru_hicbir_komut_calistirmaz(self):
        oturum = SahteOturum()
        plan = self._plan([
            {"no": 1, "aciklama": "a", "komut": "uname -a", "guclu": False, "geri_al": None},
            {"no": 2, "aciklama": "b", "komut": "ufw default deny incoming", "guclu": True,
             "geri_al": "ufw default allow incoming"},
        ])
        sonuc = onar.uygula(oturum, plan, kuru=True)
        self.assertEqual(oturum.cagrilar, [])
        self.assertFalse(sonuc["durur"])
        self.assertEqual([a["durum"] for a in sonuc["adimlar"]], ["kuru", "kuru"])
        self.assertEqual(sonuc["geri_al"], [])

    def test_guclu_ve_elle_onay_atlanir(self):
        oturum = SahteOturum()
        plan = self._plan([
            {"no": 1, "aciklama": "a", "komut": "uname -a", "guclu": False, "geri_al": None},
            {"no": 2, "aciklama": "b", "komut": "apt install -y x", "guclu": True,
             "elle_onay": True, "geri_al": "apt remove -y x"},
            {"no": 3, "aciklama": "c", "komut": "Termux kur", "guclu": False, "geri_al": None,
             "elle": True},
        ])
        sonuc = onar.uygula(oturum, plan, guclu=False)
        self.assertEqual(len(oturum.cagrilar), 1)
        self.assertEqual(oturum.cagrilar[0]["komut"], "uname -a")
        self.assertEqual([a["durum"] for a in sonuc["adimlar"]], ["tamam", "atlandi", "atlandi"])
        self.assertFalse(sonuc["durur"])
        self.assertEqual(sonuc["geri_al"], [])

    def test_hata_durur_ve_geri_al_listesi_doldurur(self):
        oturum = SahteOturum(hata_komutu="bozuk")
        plan = self._plan([
            {"no": 1, "aciklama": "a", "komut": "cp -a /etc /tmp/y", "guclu": True,
             "geri_al": "rm -rf /tmp/y"},
            {"no": 2, "aciklama": "b", "komut": "ayar bozuk degistir", "guclu": True,
             "geri_al": "ayar geri"},
            {"no": 3, "aciklama": "c", "komut": "uname -a", "guclu": False, "geri_al": None},
        ])
        sonuc = onar.uygula(oturum, plan, guclu=True)
        self.assertTrue(sonuc["durur"])
        self.assertEqual([a["durum"] for a in sonuc["adimlar"]], ["tamam", "hata"])
        self.assertEqual(sonuc["adimlar"][1]["kod"], 1)
        self.assertEqual(sonuc["geri_al"], ["rm -rf /tmp/y", "ayar geri"])
        self.assertEqual(len(oturum.cagrilar), 2)

    def test_sinyal_her_adimdan_once_cagrilir(self):
        oturum = SahteOturum()
        gorulen = []
        plan = self._plan([
            {"no": 1, "aciklama": "a", "komut": "uname -a", "guclu": False, "geri_al": None},
            {"no": 2, "aciklama": "b", "komut": "id", "guclu": False, "geri_al": None},
        ])
        sonuc = onar.uygula(oturum, plan, sinyal=lambda adim: gorulen.append(adim["no"]))
        self.assertEqual(gorulen, [1, 2])
        self.assertFalse(sonuc["durur"])

    def test_tehlikeli_komutlar_reddedilir(self):
        for kotu in ("rm -rf /", "rm -rf /*", "mkfs.ext4 /dev/sda1", "dd if=/dev/zero of=/dev/sda"):
            oturum = SahteOturum()
            plan = self._plan([
                {"no": 1, "aciklama": "kotu", "komut": kotu, "guclu": True, "geri_al": None},
                {"no": 2, "aciklama": "sonra", "komut": "uname -a", "guclu": False, "geri_al": None},
            ])
            sonuc = onar.uygula(oturum, plan, guclu=True)
            self.assertEqual(oturum.cagrilar, [], kotu)
            self.assertTrue(sonuc["durur"])
            self.assertEqual(sonuc["adimlar"][0]["durum"], "hata")
            self.assertTrue(sonuc["adimlar"][0].get("neden"))
            self.assertEqual(len(sonuc["adimlar"]), 1)

    def test_en_cok_siniri(self):
        oturum = SahteOturum()
        plan = self._plan([
            {"no": i, "aciklama": "a", "komut": "uname -a", "guclu": False, "geri_al": None}
            for i in range(1, 6)
        ])
        sonuc = onar.uygula(oturum, plan, en_cok=2)
        self.assertEqual(len(sonuc["adimlar"]), 2)
        self.assertEqual(len(oturum.cagrilar), 2)

    def test_geri_al_ters_sira_ve_guclu(self):
        oturum = SahteOturum()
        sonuc = {"geri_al": ["birinci", "ikinci", "ucuncu"]}
        cikti = onar.geri_al(oturum, sonuc)
        self.assertTrue(cikti["tamam"])
        self.assertEqual([c["komut"] for c in oturum.cagrilar], ["ucuncu", "ikinci", "birinci"])
        self.assertTrue(all(c["guclu"] for c in oturum.cagrilar))
        self.assertEqual([a["durum"] for a in cikti["adimlar"]], ["tamam", "tamam", "tamam"])

    def test_geri_al_hataliysa_tamam_false(self):
        oturum = SahteOturum(hata_komutu="bozuk")
        cikti = onar.geri_al(oturum, {"geri_al": ["a", "bozuk"]})
        self.assertFalse(cikti["tamam"])
        self.assertEqual(cikti["adimlar"][0]["durum"], "hata")
        self.assertEqual(cikti["adimlar"][1]["durum"], "tamam")


class BilgiVeKanitTestleri(Temel):
    def test_bilgi_topla_openwrt_ve_android(self):
        yanitlar = {
            "uname -a": {"kod": 0, "stdout": "Linux modem 5.15 aarch64 GNU/Linux\n", "stderr": ""},
            "/etc/openwrt_release": {"kod": 0, "stdout": "DISTRIB_ID='OpenWrt'\nDISTRIB_RELEASE='23.05'\n", "stderr": ""},
            "getprop ro.build.version.release": {"kod": 0, "stdout": "13\n", "stderr": ""},
            "df -h": {"kod": 0, "stdout": "/dev/root 100M 40M 60M 40% /\n", "stderr": ""},
        }
        oturum = SahteOturum(yanitlar=yanitlar)
        bilgi = onar.bilgi_topla(oturum)
        self.assertTrue(bilgi["openwrt"])
        self.assertTrue(bilgi["android"])
        self.assertIn("openwrt", bilgi["ozet"].lower())
        self.assertTrue(bilgi["sistem"])
        komutlar = [c["komut"] for c in oturum.cagrilar]
        self.assertTrue(any("uname -a" in k for k in komutlar))
        self.assertTrue(any("/etc/os-release" in k for k in komutlar))
        self.assertTrue(any("df -h" in k for k in komutlar))
        self.assertTrue(all(c["guclu"] is False for c in oturum.cagrilar))

    def test_bilgi_topla_linux_ve_bos_yanit(self):
        oturum = SahteOturum(yanitlar={
            "uname -a": {"kod": 0, "stdout": "Linux pc 6.6 x86_64 GNU/Linux\n", "stderr": ""},
            "getprop": {"kod": 127, "stdout": "", "stderr": "bulunamadı"},
        })
        bilgi = onar.bilgi_topla(oturum)
        self.assertFalse(bilgi["openwrt"])
        self.assertFalse(bilgi["android"])
        self.assertIn("Linux", bilgi["sistem"])

    def test_kanit_yuku_raporu_parola_icermez(self):
        plan = onar.plan_uret("ssh://cihaz:22", "sikilastir")
        sonuc = {
            "durur": False,
            "geri_al": ["echo geri"],
            "adimlar": [
                {"no": 1, "komut": "echo password=gizli123", "durum": "tamam", "kod": 0,
                 "stdout": "parola: sakli456 token=abc789\nnormal çıktı", "stderr": ""},
            ],
        }
        kayit = onar.kanit_yuku("ssh://cihaz:22", plan, sonuc)
        self.assertEqual(kayit["tur"], "onarim")
        self.assertEqual(kayit["hedef"], "ssh://cihaz:22")
        self.assertEqual(kayit["arac"], "cihaz-komut")
        self.assertEqual(kayit["dosyalar"][0]["ad"], "onarim.txt")
        yol = kanit.kanit_dizini() / kayit["dosyalar"][0]["dosya"]
        metin = yol.read_text(encoding="utf-8")
        self.assertIn("Onarım raporu", metin)
        self.assertIn("normal çıktı", metin)
        for s in ("gizli123", "sakli456", "abc789"):
            self.assertNotIn(s, metin)
        self.assertNotIn("gizli123", kayit["aciklama"] + kayit["ozet"])

    def test_oturum_ac_fabrika_ve_komut_yok(self):
        sahte = SahteOturum()
        self.assertIs(onar.oturum_ac("s", "u", "p", oturum_fabrikasi=lambda *_a: sahte), sahte)
        sahte_modul = mock.MagicMock()
        sahte_modul.Oturum.return_value = sahte
        with mock.patch("guvenlik.komut", sahte_modul, create=True):
            self.assertIs(onar.oturum_ac("s", "u", "p"), sahte)
        # oturum_fabrikasi verilmediğinde ve komut modülü gerçekten yoksa ImportError yükselir.
        import guvenlik
        with mock.patch.dict("sys.modules", {"guvenlik.komut": None}), \
                mock.patch.object(guvenlik, "komut", None, create=True):
            with self.assertRaises(ImportError):
                onar.oturum_ac("s", "u", "p")
