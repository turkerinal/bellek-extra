"""guvenlik denetim: defter, kayıt doğrulayıcı, bağımsızlık, eleştirmen kuralları, rapor ve önceki koşu taşıma."""

import io
import json
import subprocess
from contextlib import redirect_stderr, redirect_stdout

from yardim import Temel

from guvenlik import cli, denetim, kosu

FP = "py:uygulama/api.py:kullanici_getir:sqli"
API = """import sqlite3
from flask import Flask, request
app = Flask(__name__)

@app.route("/kullanici")
def kullanici_getir():
    kid = request.args.get("id")
    db = sqlite3.connect("x.db")
    return str(db.execute(f"SELECT * FROM k WHERE id={kid}").fetchall())
"""


def kayit(karar="dogrulandi", **ust):
    iz = [{"tur": "giris", "dosya": "uygulama/api.py", "satir": 7, "kapsam": "kullanici_getir", "aciklama": "id"},
          {"tur": "hedef", "dosya": "uygulama/api.py", "satir": 9, "kapsam": "kullanici_getir", "aciklama": "SQL"}]
    sinir = {"aktor": "kimliksiz istemci", "girdi": "id", "denetim": "parametreli sorgu", "asilan_sinir": "SQL",
             "etkilenen": "k tablosu", "sonuc": "tüm satırlar"}
    temel = {"karar": karar, "parmak_izi": FP, "baslik": "SQL enjeksiyonu", "aciklama": "id SQL'e giriyor", "iz": iz,
             "kanit": [{"dosya": "uygulama/api.py", "satir": 9, "aciklama": "execute"}]}
    if karar == "dogrulandi":
        temel.update({"kok_neden": "f-string", "beklenen_davranis": "parametre", "sinir": sinir, "kosullar": [],
                      "yurutme": {"saldirgan_bakisi": "GET", "girdiler": ["1 OR 1=1"], "adimlar": ["fikstür"],
                                  "gozlenen_sonuc": "tüm satırlar"},
                      "duzeltme": {"strateji": "parametreli sorgu"},
                      "ciddiyet": {"olasilik": {"puan": "yuksek", "gerekce": "kimliksiz"},
                                   "etki": {"puan": "yuksek", "gerekce": "tablo"}, "genel": "yuksek"},
                      "guven": {"puan": "yuksek", "gerekce": "açık"}})
    elif karar == "dogrulama-gerekli":
        temel.update({"iddia_edilen_kok_neden": "f-string", "sinir": sinir, "engeller": ["vekil süzgeci bilinmiyor"],
                      "dogrulama_plani": {"dagitim": "vekil kuralına bakın"}})
    else:
        temel.update({"iddia_edilen_kok_neden": "f-string", "gerekce": "int dönüşümü var"})
    temel.update(ust)
    return temel


class DenetimTemel(Temel):
    def setUp(self):
        super().setUp()
        self.depo = self.ev / "depo"
        (self.depo / "uygulama").mkdir(parents=True)
        (self.depo / "tests").mkdir()
        (self.depo / "uygulama" / "api.py").write_text(API, encoding="utf-8")
        (self.depo / "tests" / "test_api.py").write_text("def test_x(): pass\n", encoding="utf-8")

    def cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            kod = cli.ana(list(argv))
        return kod, out.getvalue(), err.getvalue()

    def test_kokteki_kaynak_dosyasi_kesfi_dusurmez(self):
        (self.depo / "ana.py").write_text("x = 1\n", encoding="utf-8")
        self.baslat()

    def baslat(self, profil="standart", **kw):
        return denetim.baslat(str(self.depo), profil, **kw)

    def avla(self, dn, ajan="avci-1", aday=True, kayit_=None):
        ids = [u["kapsama_id"] for u in dn.defter if u["durum"] == "planli"]
        denetim.ata(dn, ajan, ids)
        kont = [{"ajan": ajan, "incelenen_yollar": ["uygulama/api.py"], "degismez": "girdi", "yontem": "kaynak",
                 "sonuc": "incelendi", "kanit": None}]
        birimler = [{"kapsama_id": k, "sonuc": "aday" if aday and i == 0 else "kapsandi",
                     "incelenen_yollar": ["uygulama/api.py"], "kontroller": kont,
                     "aday_parmak_izleri": [FP] if aday and i == 0 else [], "cozulemeyen": []}
                    for i, k in enumerate(ids)]
        a = dict(kayit_ or kayit())
        a["onerilen_karar"] = a.pop("karar")
        return denetim.isle(dn, {"ajan": ajan, "birimler": birimler, "adaylar": [a] if aday else [],
                                 "sertlestirme": [], "kapsanmayan": []})

    def elestir(self, dn, ajan, **ust):
        return denetim.elestirmen(dn, {"ajan": ajan, "eksik_birimler": [], "yeniden_ata": [], "cozulen_onceki": [],
                                       "dur": True, **ust})


class TestKayitDogrulayici(DenetimTemel):
    def setUp(self):
        super().setUp()
        self.h = denetim._Hedef(self.depo)

    def test_gecerli_kararlar(self):
        for k in denetim.KARARLAR:
            self.assertEqual(denetim.kayit_dogrula(kayit(k), self.h), [], k)

    def test_dogrulama_gerekli_ciddiyet_tasiyamaz(self):
        h = denetim.kayit_dogrula(kayit("dogrulama-gerekli", ciddiyet={"genel": "orta"}), self.h)
        self.assertTrue(any("izinsiz alan" in x and "ciddiyet" in x for x in h), h)

    def test_genel_etkiyi_asamaz(self):
        k = kayit()
        k["ciddiyet"]["genel"] = "kritik"
        self.assertTrue(any("etkiyi aşamaz" in x for x in denetim.kayit_dogrula(k, self.h)))

    def test_satir_ve_yol(self):
        k = kayit()
        k["kanit"][0]["satir"] = 99
        k["iz"][0]["dosya"] = "../disari.py"
        h = denetim.kayit_dogrula(k, self.h)
        self.assertTrue(any("satır 99 dosyada yok" in x for x in h), h)
        self.assertTrue(any("geçersiz yol bileşeni" in x for x in h), h)

    def test_iz_sirasi(self):
        k = kayit()
        k["iz"].reverse()
        self.assertTrue(any("`giris` ile başlamalı" in x for x in denetim.kayit_dogrula(k, self.h)))

    def test_parmak_izi_deseni(self):
        h = denetim.kayit_dogrula(kayit(parmak_izi="-kötü iz"), self.h)
        self.assertTrue(any("parmak_izi" in x for x in h))

    def test_plan_bos_olamaz(self):
        h = denetim.kayit_dogrula(kayit("dogrulama-gerekli", dogrulama_plani={}), self.h)
        self.assertTrue(any("dogrulama_plani" in x for x in h))

    def test_avci_adayi_karar_tasimaz(self):
        h = denetim.kayit_dogrula(kayit(), self.h, onerilen=True)
        self.assertTrue(h)


class TestKapsamaKimligi(DenetimTemel):
    def test_kanonik_kodlama(self):
        kid = denetim.kapsama_id({"yuzey": "a/b", "sinir": "x y", "alt_sistem": "ş", "saldiri_sinifi": "c::d"})
        self.assertEqual(kid, "a%2Fb::x%20y::%C5%9F::c%3A%3Ad")
        self.assertTrue(denetim.kisa_id(kid).startswith("B-"))

    def test_denetim_karakteri_reddedilir(self):
        with self.assertRaises(denetim.DenetimHata):
            denetim.ref_kodla("a​b")
        with self.assertRaises(denetim.DenetimHata):
            denetim.ref_kodla(" a")

    def test_blok_metni_ve_yok(self):
        self.assertIn("### ", denetim.blok_metni("saldiri-siniflari.md#Enjeksiyon") + "### ")
        with self.assertRaises(denetim.DenetimHata):
            denetim.blok_metni("saldiri-siniflari.md#Yok Böyle")
        with self.assertRaises(denetim.DenetimHata):
            denetim.blok_metni("../x.md#A")

    def test_istem_bloklari_var(self):
        for b in ("Avcı rolü", "Av yöntemi", "Aday kapısı", "Ciddiyet ölçeği", "Avcı sonuç sözleşmesi",
                  "Aday doğrulayıcı", "Son doğrulayıcı", "Eleştirmen", "Güvenilmeyen içerik"):
            self.assertTrue(denetim.blok_metni(f"denetim-istem.md#{b}"))

    def test_alan_eklerinin_bloklari(self):
        alanlar = sorted((denetim.rehber_dizini() / "alan").glob("*.md"))
        self.assertEqual(len(alanlar), 10)
        for p in alanlar:
            for b in denetim.alan_bloklari(f"alan/{p.name}"):
                denetim.blok_metni(b)
        self.assertEqual(len(denetim.cekirdek_siniflar()), 9)


class TestAkis(DenetimTemel):
    def test_baslat_tohum(self):
        dn = self.baslat()
        self.assertEqual(dn.d.name.split("-denetim-")[1], "depo")
        self.assertEqual(denetim.defter_dogrula(dn), [])
        planli = [u for u in dn.defter if u["durum"] == "planli"]
        self.assertGreaterEqual(len(planli), 9)
        self.assertTrue(all(u["alt_sistem"] == "uygulama" for u in planli))
        tests = [u for u in dn.defter if u["alt_sistem"] == "tests"]
        self.assertEqual([u["durum"] for u in tests], ["kapsam_disi"])
        for ad in ("kesif.json", "kapsama.json", "mimari.md", "kosu.json"):
            self.assertTrue((dn.d / ad).exists(), ad)
        self.assertFalse((dn.d / "ham").exists())

    def test_hizli_tek_alt_sistem(self):
        dn = self.baslat("hizli")
        self.assertEqual({u["alt_sistem"] for u in dn.defter}, {denetim.HIZLI_ALT})

    def test_tam_akis_ve_bagimsizlik(self):
        dn = self.baslat()
        r = self.avla(dn)
        self.assertEqual(r["adaylar"], [FP])
        with self.assertRaisesRegex(denetim.DenetimHata, "bağımsızlık"):
            denetim.karar(dn, {"ajan": "avci-1", "karar": "dogrulandi", "kayit": kayit()})
        with self.assertRaisesRegex(denetim.DenetimHata, "bağımsızlık"):
            denetim.istem_dogrulayici(dn, FP, "avci-1")
        self.assertTrue(denetim.istem_dogrulayici(dn, FP, "d-1").exists())
        denetim.karar(dn, {"ajan": "d-1", "karar": "dogrulandi", "kayit": kayit()})
        with self.assertRaisesRegex(denetim.DenetimHata, "bağımsızlık"):
            denetim.karar(dn, {"ajan": "d-1", "parmak_izi": FP, "karar": "onaylandi"})
        r = denetim.rapor(dn)
        self.assertEqual(r["durum"], "eksik")
        denetim.karar(dn, {"ajan": "s-1", "parmak_izi": FP, "karar": "onaylandi"})
        self.elestir(dn, "e-1")
        self.assertIn("iki ayrı eleştirmen", " ".join(denetim.eksikler(dn)))
        with self.assertRaisesRegex(denetim.DenetimHata, "bağımsızlık"):
            self.elestir(dn, "e-1")
        self.elestir(dn, "e-2")
        r = denetim.rapor(dn)
        self.assertEqual(r["durum"], "tamam", r["eksikler"])
        self.assertEqual(r["dogrulanmis"], 1)
        rapor_md = (dn.d / "rapor.md").read_text(encoding="utf-8")
        self.assertIn("SQL enjeksiyonu", rapor_md)
        self.assertNotIn("KISMİ", rapor_md)
        b = json.loads((dn.d / "bulgular.json").read_text(encoding="utf-8"))
        self.assertEqual([(x["arac"], x["tur"], x["ciddiyet"]) for x in b], [("denetim", "denetim", "yuksek")])
        self.assertEqual(kosu.bulgu_bul(b[0]["id"])[0]["baslik"], "SQL enjeksiyonu")

    def test_isle_eksik_birim_reddedilir(self):
        dn = self.baslat()
        ids = [u["kapsama_id"] for u in dn.defter if u["durum"] == "planli"]
        denetim.ata(dn, "avci-1", ids)
        with self.assertRaises(denetim.DenetimHata) as e:
            denetim.isle(dn, {"ajan": "avci-1", "birimler": [], "adaylar": []})
        self.assertTrue(any("tam bir kez" in h for h in e.exception.hatalar))
        self.assertTrue(all(u["durum"] == "inceleniyor" for u in dn.defter if u["kapsama_id"] in ids))

    def test_yerel_kontrol_kanit_ister(self):
        dn = self.baslat()
        ids = [u["kapsama_id"] for u in dn.defter if u["durum"] == "planli"][:1]
        denetim.ata(dn, "avci-1", ids)
        kont = [{"ajan": "avci-1", "incelenen_yollar": ["uygulama/api.py"], "degismez": "x", "yontem": "yerel",
                 "sonuc": "y", "kanit": "ajanlar/avci-1/kanit/yok.txt"}]
        with self.assertRaises(denetim.DenetimHata) as e:
            denetim.isle(dn, {"ajan": "avci-1", "birimler": [
                {"kapsama_id": ids[0], "sonuc": "kapsandi", "incelenen_yollar": ["uygulama/api.py"],
                 "kontroller": kont, "aday_parmak_izleri": [], "cozulemeyen": []}]})
        self.assertTrue(any("kanıt dosyası yok" in h for h in e.exception.hatalar), e.exception.hatalar)

    def test_esasli_degisiklik_taze_dogrulayici_ister(self):
        dn = self.baslat()
        self.avla(dn)
        denetim.karar(dn, {"ajan": "d-1", "karar": "dogrulandi", "kayit": kayit()})
        yeni = kayit()
        yeni["ciddiyet"]["etki"]["puan"] = "orta"
        yeni["ciddiyet"]["genel"] = "orta"
        r = denetim.karar(dn, {"ajan": "s-1", "parmak_izi": FP, "karar": "degistir", "gerekce": "etki dar",
                               "kayit": yeni})
        self.assertTrue(r["esasli_bekleyen"])
        self.assertEqual(r["durum"], "karar_verildi")
        r = denetim.karar(dn, {"ajan": "s-2", "parmak_izi": FP, "karar": "onaylandi"})
        self.assertEqual(r["durum"], "son_onayli")

    def test_elestirmen_birim_ekler_ve_yeniden_atar(self):
        dn = self.baslat()
        self.avla(dn, aday=False)
        hedef = next(u for u in dn.defter if u["durum"] == "kapsandi")
        r = self.elestir(dn, "e-1", eksik_birimler=[{
            "yuzey": "GET /kullanici", "sinir": "kimliksiz→veritabanı", "alt_sistem": "uygulama",
            "saldiri_sinifi": "saldiri-siniflari.md#Enjeksiyon", "baslangic_yollari": ["uygulama/api.py"],
            "rehber_bloklari": ["saldiri-siniflari.md#Enjeksiyon"], "neden": "uç somut birim değil"}],
            yeniden_ata=[{"kapsama_id": hedef["kapsama_id"], "neden": "kontrol yüzeysel"}])
        self.assertFalse(r["temiz"])
        self.assertEqual(len(r["eklenen"]), 1)
        u = dn.birim(hedef["kapsama_id"])
        self.assertEqual((u["durum"], len(u["denemeler"])), ("planli", 1))
        with self.assertRaisesRegex(denetim.DenetimHata, "daha önce çalıştı"):
            denetim.ata(dn, "avci-1", [u["kisa"]])
        denetim.ata(dn, "avci-2", [u["kisa"]])
        self.assertEqual(denetim.defter_dogrula(dn), [])

    def test_hizli_elestirmen_ertelendi(self):
        dn = self.baslat("hizli")
        self.avla(dn, aday=False)
        r = self.elestir(dn, "e-1", eksik_birimler=[{
            "yuzey": "x", "sinir": "y", "alt_sistem": denetim.HIZLI_ALT, "saldiri_sinifi": "z",
            "baslangic_yollari": ["uygulama"], "neden": "boşluk"}])
        u = dn.birim(r["eklenen"][0])
        self.assertEqual(u["durum"], "ertelendi")
        self.assertEqual(denetim.rapor(dn)["durum"], "tamam")
        self.assertIn("KISMİ", (dn.d / "rapor.md").read_text(encoding="utf-8"))

    def test_butce_kapisi(self):
        dn = self.baslat(butce=3)
        ids = [u["kapsama_id"] for u in dn.defter if u["durum"] == "planli"]
        with self.assertRaisesRegex(denetim.DenetimHata, "bütçe"):
            denetim.ata(dn, "avci-1", ids)

    def test_kapsamli_kosu(self):
        dn = self.baslat(yollar=["uygulama"])
        r = denetim.birimleri_ekle(dn, [{"yuzey": "a", "sinir": "b", "alt_sistem": "tests", "saldiri_sinifi": "c",
                                         "baslangic_yollari": ["tests"]}])
        self.assertEqual(dn.birim(r["eklenen"][0])["durum"], "kapsam_disi")

    def test_birim_durum_neden_ister(self):
        dn = self.baslat()
        u = next(u for u in dn.defter if u["durum"] == "planli")
        with self.assertRaises(denetim.DenetimHata):
            denetim.birim_durum(dn, u["kisa"], "uygulanamaz", " ")
        denetim.birim_durum(dn, u["kisa"], "uygulanamaz", "kaynakta kriptografi yok")
        self.assertEqual(denetim.defter_dogrula(dn), [])

    def test_onceki_denetim_tasinir(self):
        dn = self.baslat()
        self.avla(dn)
        denetim.karar(dn, {"ajan": "d-1", "karar": "dogrulandi", "kayit": kayit()})
        ikinci = self.baslat()
        self.assertEqual(ikinci.onceki["ayni_kaynak_dogrulandi"], [FP])
        self.assertEqual(ikinci.adaylar[FP]["durum"], "bekliyor")
        self.assertTrue(ikinci.adaylar[FP]["tasindi"])
        # kaynak değişince yeniden av birimi olur
        (self.depo / "uygulama" / "api.py").write_text(API + "# değişti\n", encoding="utf-8")
        ucuncu = self.baslat()
        self.assertEqual([x["parmak_izi"] for x in ucuncu.onceki["yeniden_dogrulanacak"]], [FP])
        self.assertNotIn(FP, ucuncu.adaylar)

    def test_reddedilen_ayni_iddia_tekrarlanamaz(self):
        dn = self.baslat()
        self.avla(dn)
        denetim.karar(dn, {"ajan": "d-1", "karar": "reddedildi", "kayit": kayit("reddedildi")})
        ikinci = self.baslat()
        with self.assertRaises(denetim.DenetimHata) as e:
            self.avla(ikinci)
        self.assertTrue(any("reddedilmiş" in h for h in e.exception.hatalar))

    def test_istemler_bloklari_aynen_kopyalar(self):
        dn = self.baslat()
        ids = [u["kapsama_id"] for u in dn.defter if u["durum"] == "planli"]
        denetim.ata(dn, "avci-1", ids)
        metin = denetim.istem_avci(dn, "avci-1").read_text(encoding="utf-8")
        self.assertIn(denetim.blok_metni("denetim-istem.md#Av yöntemi"), metin)
        self.assertIn(denetim.blok_metni("saldiri-siniflari.md#Enjeksiyon"), metin)
        self.assertIn("guvenlik kum --denetim", metin)
        self.assertTrue(denetim.istem_elestirmen(dn, "e-1").exists())


class TestCli(DenetimTemel):
    def test_cli_akisi_ve_yeniden(self):
        kod, out, err = self.cli("denetim", "baslat", str(self.depo))
        self.assertEqual(kod, 0, err)
        self.assertIn("denetim başladı", out)
        kod, out, _ = self.cli("denetim", "durum")
        self.assertIn("sonraki adım: ata", out)
        ad = denetim.ac(None).d.name
        kod, _, err = self.cli("yeniden", ad)
        self.assertEqual(kod, 1)
        self.assertIn("yeniden çalıştırılmaz", err)
        kod, out, _ = self.cli("rapor", "--kosu", ad)
        self.assertEqual(kod, 1)
        self.assertIn("denetim durumu: eksik", out)
        kod, out, _ = self.cli("denetim", "sema")
        self.assertIn("dogrulama-gerekli", out)

    def test_cli_hata_listesi(self):
        self.cli("denetim", "baslat", str(self.depo))
        p = self.ev / "bozuk.json"
        p.write_text("Sonuç şu: {}", encoding="utf-8")
        kod, _, err = self.cli("denetim", "isle", str(p))
        self.assertEqual(kod, 1)
        self.assertIn("düzyazıyla sarılmış", err)

    def test_git_ref_kaydi(self):
        self.assertFalse(self.baslat().ek["kaynak"]["git"])
        g = ["git", "-C", str(self.depo), "-c", "user.name=t", "-c", "user.email="]
        subprocess.run(["git", "init", "-q", str(self.depo)], check=True)
        subprocess.run(g + ["add", "-A"], check=True)
        subprocess.run(g + ["commit", "-qm", "i"], check=True)
        k = self.baslat().ek["kaynak"]
        self.assertTrue(k["git"])
        self.assertEqual(len(k["ref"]), 40)
        self.assertFalse(k["kirli"])
