"""İşlem sınıflandırma, arama formu, giriş sayfası ve gizli alan testleri (tarayıcısız)."""

import re
import unittest
from unittest import mock

from surucu import hatalar, html_dom, siniflandirma as S, tarayici as T


def sayfali(html, oz, rol="searchbox", ad="Ara", hedef="", url="https://iyi.com/", ic="", **kur):
    """Tarayıcı açılmadan, verilen DOM dökümünü ve tek öğeyi (`e1`) gören sürücü."""
    t = T.Tarayici(["iyi.com"], **kur)
    t._url, t._ogeler = url, {"e1": {"ref": "e1", "rol": rol, "ad": ad, "hedef": hedef}}

    def calis(*a, sure=None):
        if a[:2] == ("get", "attr"):
            return {"value": oz.get(a[3])}
        return {"html": html if a[-1] == "html" else ic, "url": url, "title": getattr(t, "sahte_baslik", "")}
    t._calis = calis
    return t


class AramaFormu(unittest.TestCase):
    KUTU, OZ = '<input type="search" name="q">', {"type": "search", "name": "q"}

    def bak(self, html, oz=None, rol="searchbox"):
        t = sayfali(html, self.OZ if oz is None else oz, rol)
        return t._arama_mi(t._ogeler["e1"])

    def test_get_formu_kabul(self):
        self.bak(f'<form action="/s">{self.KUTU}</form>')
        self.bak(f'<form method="get">{self.KUTU}<select name="s"></select><button>Ara</button></form>')
        self.bak('<div role="search"><form><input name="q"></form></div>', {"name": "q"}, "textbox")
        self.bak('<search><form><p>a<br><input name="q"></form></search>', {"name": "q"}, "textbox")

    def test_uygunsuz_form_red(self):
        k = self.KUTU
        for html in (f'<form method="post">{k}</form>', f'<form method=" POST ">{k}</form>', k, "", f'<form method="dialog">{k}</form>',
                     f'<form>{k}<input type="password"></form>', f'<form>{k}<input name="cardnumber"></form>',
                     f'<form>{k}<button formmethod="post">A</button></form>', f'<form>{k}<button formaction="/x">A</button></form>',
                     f'<form>{k}</form><form method="post">{k}</form>', f'<template><form>{k}</form></template>{k}',
                     f'<form id="f">{k}</form><input type="password" form="f">', f'<!-- <form>{k}</form> -->{k}'):
            with self.subTest(html), self.assertRaises(hatalar.EylemYasak):
                self.bak(html)
        with self.assertRaises(hatalar.EylemYasak):  # form="id" ile başka forma bağlı
            self.bak('<form id="p" method="post"></form><form><input type="search" name="q" form="p"></form>', self.OZ | {"form": "p"})
        with self.assertRaises(hatalar.EylemYasak):
            self.bak('<form><input name="q"></form>', {"name": "q"}, "textbox")

    def test_enter_ile_basilacak_dugme_islem_yapiyorsa_red(self):
        """Enter formun İLK gönderme düğmesine basar; onun adı ve değeri de adrese yazılır."""
        k = self.KUTU
        for ic in (f'<button name="islem" value="sil">Seçilenler</button>{k}<button>Ara</button>', f"<button>Tümünü sil</button>{k}",
                   f'{k}<input type="submit" value="Satın al">', f'{k}<button onclick="deleteAll()">Ara</button>',
                   f'{k}<input type="hidden" name="action" value="delete">'):
            with self.subTest(ic), self.assertRaises(hatalar.EylemYasak):
                self.bak(f"<form>{ic}</form>")
        self.bak(f'<form>{k}<button type="button">Temizle ve sil</button><button name="git" value="1">Ara</button><button name="x" value="sil">Sil</button></form>')

    def test_oturumluyken_eylem_adresine_giden_arama_red(self):
        t = sayfali(f'<form action="/uye/sil">{self.KUTU}</form>', self.OZ, "searchbox")
        t._arama_mi(t._ogeler["e1"])
        t.oturum = "is"
        with self.assertRaises(hatalar.EylemYasak):
            t._arama_mi(t._ogeler["e1"])

    def test_liste_disina_giden_form_red(self):
        for html in (f'<form action="https://kotu.com/">{self.KUTU}</form>', f'<base href="https://kotu.com/"><form action="s">{self.KUTU}</form>'):
            with self.subTest(html), self.assertRaises(hatalar.SiteIzinYok):
                self.bak(html)


class Siniflandirma(unittest.TestCase):
    """Düğme sınıfı koddan: işaret, form ve sayfa bağlamı. Bilinmeyen = geri alınamaz."""

    def bak(self, html, ad, oz=None, rol="button", metin=None, baslik=None, url="https://iyi.com/liste", hedef=""):
        ic = re.findall({"button": r"<button[^>]*>(.*?)</button>", "combobox": r"<select[^>]*>(.*?)</select>"}.get(rol, "(?!)"), html)
        t = sayfali(html, oz or {}, rol, ad, hedef, url, ic[-1] if ic else "")
        return t._incele(t._ogeler["e1"], metin)[0]

    def test_dugmeler(self):
        g, f, y = "geri_alinamaz", "form", "yasak"
        ara = '<input name="kelime">'
        for beklenen, ad, html in [
                (f, "Filtrele", f"<form>{ara}<button>Filtrele</button></form>"),
                (f, "Devam", f'<form method="post" action="/adim2">{ara}<button>Devam</button></form>'),
                (f, "Sonraki", "<button>Sonraki</button>"), (f, "Show more", "<button>Show more</button>"),
                (g, "Ödeme yap", "<button>Ödeme yap</button>"), (g, "Siparişi tamamla", "<button>Siparişi tamamla</button>"),
                (g, "Buy now", "<button>Buy now</button>"), (g, "Gönder", "<button>Gönder</button>"), (g, "Post", "<button>Post</button>"),
                (g, "Başvur", "<button>Başvur</button>"), (g, "SİL", "<button>SİL</button>"), (g, "Hesabı kapat", "<button>Hesabı kapat</button>"),
                (g, "Kaydet", "<button>Kaydet</button>"), (g, "Tamam", "<button>Tamam</button>"), (g, "OK", "<button>OK</button>"),
                (g, "", "<button><svg></svg></button>"), (g, "Devam", ""),
                # kılık değiştirmiş düğmeler: etiket sıradan, form başka
                (g, "Devam", f'<form method="post" action="/hesap/sil">{ara}<button>Devam</button></form>'),
                (g, "Devam", f'<form method="post" action="/x"><input type="hidden" name="_method" value="DELETE">{ara}<button>Devam</button></form>'),
                (g, "Devam", f'<form method="post" action="/x?islem=odemeOnayla">{ara}<button>Devam</button></form>'),
                (g, "Devam", f'<form method="post" action="/x">{ara}<p>Hesabınız kalıcı olarak silinecek</p><button>Devam</button></form>'),
                (g, "Devam", '<form method="post" action="/x"><input type="hidden" name="id" value="3"><button>Devam</button></form>'),
                (g, "Devam", '<button onclick="deleteAccount(1)">Devam</button>'),
                (g, "Devam", '<button data-action="satinAl">Devam</button>'), (g, "Devam", '<button hx-delete="/k/1">Devam</button>'),
                (g, "Devam", "<button>Sil</button>"), (g, "Devam", '<h1>Siparişi onayla</h1><button>Devam</button>'),
                (g, "Devam", '<div role="dialog">Mesaj gönderilsin mi?<button>Devam</button></div>'),
                (g, "Devam", f'<form action="/a">{ara}<button>Devam</button></form><form method="post" action="/sil">{ara}<button>Devam</button></form>'),
                (y, "Giriş", '<form method="post"><input type="password"><button>Giriş</button></form>'),
                (y, "Devam", '<form method="post"><input name="cardNumber"><button>Devam</button></form>'),
                (y, "Devam", '<input autocomplete="one-time-code"><button>Devam</button>'),
                (y, "Devam", '<form><input type="file"><button>Devam</button></form>'),
                (y, "Devam", f'<form method="post" action="https://kotu.com/x">{ara}<button>Devam</button></form>'),
                (y, "Devam", f'<form>{ara}<button formaction="//kotu.com/x">Devam</button></form>')]:
            oz = {k: v for k, v in (("onclick", "deleteAccount(1)"),) if v in html} | (
                {"formaction": "//kotu.com/x"} if "formaction" in html else {})
            with self.subTest(ad=ad, html=html):
                s = self.bak(html, ad, oz)
                self.assertEqual(s["tur"], beklenen, s)
                self.assertEqual(set(s), {"tur", "neden", "etiket"})

    def test_formu_dokumde_gorunmeyen_dugme(self):
        """Tablo içindeki ya da yanlış kapanmış form DOM'da düğmenin atası değildir ama düğme yine onu gönderir."""
        ara = '<input name="x">'
        for beklenen, html in [
                ("geri_alinamaz", f'<table><form method="post" action="/hesap/sil"></form><tr><td>{ara}<button>Devam</button></td></tr></table>'),
                ("geri_alinamaz", f'<div><form method="post" action="/x"></form></div><input type="hidden" name="islem" value="sil">{ara}<button>Devam</button>'),
                ("yasak", f'<div><form method="post" action="https://kotu.com/"></form></div>{ara}<button>Devam</button>'),
                ("geri_alinamaz", f'<form method="post" action="/hesap/sil"><noscript></form></noscript>{ara}<button>Devam</button></form>'),
                ("geri_alinamaz", f'<form action="/ara">{ara}</form><h1>Hesabı sil</h1><button>Devam</button>'),
                ("form", f'<form action="/ara">{ara}</form><button>Devam</button>'),
                ("form", f'<form method="post" action="/sil">{ara}<button>Sil</button></form><button>Devam</button>')]:
            with self.subTest(html):
                self.assertEqual(self.bak(html, "Devam")["tur"], beklenen)

    def test_secim_kutusu_kendiliginden_gonderebilir(self):
        d = '<select name="d"%s><option>Seçin</option><option value="x">%s</option></select>'
        for beklenen, html, metin in [
                ("form", f"<form>{d % ('', 'Kırmızı')}<button>Uygula</button></form>", "x"),
                ("geri_alinamaz", f"<form method=post>{d % ('', 'Kırmızı')}</form>", "x"),  # düğmesiz form: seçim gönderir
                ("geri_alinamaz", d % ("", "Kırmızı"), "x"),
                ("geri_alinamaz", f"<form>{d % ('', 'Hesabı sil')}<button>Uygula</button></form>", "x"),
                ("geri_alinamaz", f"<form>{d % (' onchange=this.form.submit()', 'Kırmızı')}<button>Uygula</button></form>", "Kırmızı")]:
            with self.subTest(html):
                oz = {"name": "d", **({"onchange": "this.form.submit()"} if "onchange" in html else {})}
                self.assertEqual(self.bak(html, "Durum", oz, "combobox", metin)["tur"], beklenen)
        self.assertEqual(self.bak('<form><input type="checkbox" name="a"></form>', "Kırmızı", {"type": "checkbox", "name": "a"},
                                  "checkbox")["tur"], "geri_alinamaz")
        self.assertEqual(self.bak('<form><input name="a" onchange="this.form.submit()"><button>Ara</button></form>', "Ad", {"name": "a"},
                                  "textbox", "x")["tur"], "geri_alinamaz")

    def test_es_dugmeyle_gizlenemez(self):
        """Kötü formdaki düğmenin eşi iyi formda: yapı aynıysa ikisi de değerlendirilir, farklıysa yalnız asıl öğe."""
        iyi, kotu = "<form><input name=a>%s</form>", '<form method="post" action="/sil"><input name=a>%s</form>'
        for ic, beklenen in (("Devam", "geri_alinamaz"), ("<i hidden></i>Devam", "geri_alinamaz")):
            html = iyi % "<button>Devam</button>" + kotu % f"<button>{ic}</button>"
            t = sayfali(html, {}, "button", "Devam", ic=ic)
            self.assertEqual(t._incele(t._ogeler["e1"], None)[0]["tur"], beklenen)
        t = sayfali(iyi % "<button>Uygula</button>" + kotu % "<button>Devam</button>", {}, "button", "Uygula", ic="Uygula")
        self.assertEqual(t._incele(t._ogeler["e1"], None)[0]["tur"], "form")

    def test_url_baglami(self):
        self.assertEqual(self.bak("<button>Devam</button>", "Devam", url="https://iyi.com/odeme/3")["tur"], "geri_alinamaz")

    def test_alanlar(self):
        for beklenen, html, oz, metin in [
                ("form", '<input name="ad">', {"name": "ad"}, "Ali"), ("yasak", '<input name="ad">', {"name": "ad"}, None),
                ("yasak", '<input type="password">', {"type": "password"}, "x"), ("yasak", '<input name="cvv">', {"name": "cvv"}, "1"),
                ("yasak", '<input name="otp">', {"name": "otp"}, "1"), ("yasak", "", {}, "gölge DOM")]:
            with self.subTest(html):
                self.assertEqual(self.bak(html, "Alan", oz, "textbox", metin)["tur"], beklenen)
        self.assertEqual(self.bak("<button>x</button>", "x", metin="yaz")["tur"], "yasak")
        self.assertEqual(self.bak('<form><input type="checkbox" name="a"><button>Uygula</button></form>', "Kırmızı", {"type": "checkbox", "name": "a"}, "checkbox")["tur"], "form")
        self.assertEqual(self.bak('<input type="checkbox" name="a">', "Bildirimler", {"type": "checkbox", "name": "a"}, "checkbox")["tur"], "geri_alinamaz")

    def test_baglantilar(self):
        for hedef, beklenen in (("https://iyi.com/haber", "gezinme"), ("https://kotu.com/", "yasak"),
                                ("https://iyi.com/mesaj/sil/3", "geri_alinamaz"), ("https://iyi.com/?action=delete", "geri_alinamaz")):
            self.assertEqual(self.bak("", "Oku", rol="link", hedef=hedef)["tur"], beklenen, hedef)

    def test_eylem_adresi(self):
        for u in ("/logout", "/hesap/cikis.aspx", "/deleteItem", "/item/3/delete", "/?do=remove", "/x?sil=3", "/sign-out", "/oauth/authorize?confirm=1"):
            self.assertTrue(S._adres_eylemi("https://iyi.com" + u), u)
        for u in ("/", "/haber/odeme-sistemi-iptal-edildi-mi", "/ara?q=sil", "/silindir", "/addis-ababa", "/profil", "/liste?sayfa=2"):
            self.assertEqual(S._adres_eylemi("https://iyi.com" + u), "", u)

    def test_yetki_tablosu(self):
        def dene(yetki, tur, onayli, finans=False):
            t = T.Tarayici(["iyi.com"], yetki=yetki, finans=finans)
            try:
                t._yetki({"tur": tur, "neden": "n", "etiket": "e"}, onayli=onayli)
                return "yap"
            except hatalar.OnayGerek:
                return "onay"
            except hatalar.EylemYasak:
                return "yok"
        for yetki, tur, onaysiz, onayli in [
                ("oku", "gezinme", "yap", "yap"), ("form", "gezinme", "yap", "yap"), ("tam", "gezinme", "yap", "yap"),
                ("oku", "form", "onay", "yap"), ("form", "form", "yap", "yap"), ("tam", "form", "yap", "yap"),
                ("oku", "geri_alinamaz", "yok", "yok"), ("form", "geri_alinamaz", "yok", "yok"), ("tam", "geri_alinamaz", "onay", "yap"),
                ("oku", "yasak", "yok", "yok"), ("form", "yasak", "yok", "yok"), ("tam", "yasak", "yok", "yok")]:
            self.assertEqual((dene(yetki, tur, False), dene(yetki, tur, True)), (onaysiz, onayli), (yetki, tur))
        self.assertEqual(dene("oku", "form", True, finans=True), "yok")

    def test_finans_varsayilan_kapali(self):
        for ad in ("akbank.com", "sube.akbank.com", "xyzbank.com", "abcmenkul.com.tr", "paypal.com"):
            with self.subTest(ad), self.assertRaises(hatalar.SiteIzinYok):
                T.Tarayici([ad])
            T.Tarayici([ad], finans=True)
            with self.assertRaises(hatalar.EylemYasak):
                T.Tarayici([ad], finans=True, yetki="form")
        with self.assertRaises(hatalar.SiteIzinYok):
            T.Tarayici(["iyi.com"])._denetle("https://banka.iyi.com/")

    def test_yakin_baglam_h2_h3_ust_kapsayici_ve_ust_onclick(self):
        ara = '<input name="sehir">'
        for ad, html in [
                ("Devam", f'<h2>Ödeme onayı</h2><form method="post" action="/api/step2">{ara}<button>Devam</button></form>'),
                ("İleri", '<h3>Hesabınızı kalıcı olarak silin</h3><button>İleri</button>'),
                ("Devam", f'<div class="uyari"><p>Siparişiniz bu adımda kesinleşir.</p><form method="post" action="/api/step2">{ara}<button>Devam</button></form></div>'),
                ("Uygula", '<section><h3>Üyeliği iptal et</h3><div class="alt"><button>Uygula</button></div></section>'),
                ("Devam", '<div onclick="deleteAccount(1)"><button>Devam</button></div>'),
                ("Devam", f'<div onclick="submitOrder()"><form method="post" action="/api/step2">{ara}<button>Devam</button></form></div>'),
        ]:
            with self.subTest(ad=ad, html=html[:60]):
                s = self.bak(html, ad)
                self.assertEqual(s["tur"], "geri_alinamaz", s)
        # Zararsız çok adımlı form düğmesi hâlâ kendiliğinden geçer (sayfada ayrı riskli bölüm olsa bile).
        zararsiz = ('<main><section><h2>Adım 1: Teslimat adresi</h2><p>Şehir ve posta kodunu yazın.</p>'
                    '<form method="post" action="/adim2"><input name="sehir"><div class="alt"><button>Devam</button></div></form>'
                    '</section><section><h2>Hesabı sil</h2><form method="post" action="/sil"><button>Sil</button></form></section></main>')
        t = sayfali(zararsiz, {}, "button", "Devam", ic="Devam")
        self.assertEqual(t._incele(t._ogeler["e1"], None, degerler=False)[0]["tur"], "form")

    def test_contenteditable_gizli_alan_okunmaz_ve_yasak(self):
        html = ('<form method="post" action="/adim2">'
                '<div contenteditable aria-label="Şifre">cokgizli123</div>'
                '<div contenteditable id="cardNumber">4111222233334444</div>'
                '<div contenteditable aria-label="Mesaj">Merhaba dünya</div>'
                '<button>Devam</button></form>')
        t = sayfali(html, {}, "button", "Devam", ic="Devam")
        alanlar = t._alan_degerleri(html_dom._Belge(html))
        self.assertIn({"ad": "Şifre", "deger": "(gizli alan, okunmadı)"}, alanlar)
        self.assertIn({"ad": "düzenlenebilir metin", "deger": "(gizli alan, okunmadı)"}, alanlar)
        self.assertIn({"ad": "Mesaj", "deger": "Merhaba dünya"}, alanlar)
        self.assertNotIn("cokgizli123", repr(alanlar))
        self.assertNotIn("4111222233334444", repr(alanlar))
        self.assertEqual(t._incele(t._ogeler["e1"], None, degerler=False)[0]["tur"], "yasak")

    def test_gereksiz_alan_degerleri_cagrilmaz_ve_degisim_denetimi_korunur(self):
        t = T.Tarayici(["iyi.com"], yetki="tam")
        t._url, t._kafes = "https://iyi.com/form", object()
        t._vekil = mock.Mock(isaret=lambda: 0, bekliyor=lambda: False, engel_sonrasi=lambda i: [])
        html = ("<form method='post' action='/adim2'>"
                + "".join(f"<input name='f{i}' aria-label='Alan{i}'>" for i in range(30))
                + "<button>Devam</button></form>")
        refs = {f"e{i + 1}": {"role": "textbox", "name": f"Alan{i}"} for i in range(30)} | {"e31": {"role": "button", "name": "Devam"}}
        snap = "\n".join([f'- textbox "Alan{i}" [ref=e{i + 1}]' for i in range(30)] + ['- button "Devam" [ref=e31]'])
        t._ogeler = {k: {"ref": k, "rol": v["role"], "ad": v["name"], "hedef": ""} for k, v in refs.items()}
        t._tum = dict(t._ogeler)
        deger, cagrilar, tiklandi = ["eski"], [], [False]

        def calis(*a, sure=None):
            cagrilar.append(a)
            if a == ("get", "url"): return {"url": t._url}
            if a == ("get", "title"): return {"title": "Form"}
            if a == ("snapshot", "-u"): return {"origin": t._url, "snapshot": snap, "refs": refs}
            if a[:2] == ("get", "attr"): return {"value": None}
            if a[:2] == ("get", "value"): return {"value": deger[0]}
            if a == ("get", "html", "html"): return {"html": html}
            if a[:2] == ("get", "html"): return {"html": "Devam"}
            if a == ("click", "@e31"): tiklandi[0] = True; return {}
            if a == ("dialog", "status"): return {"hasDialog": False}
            if a == ("tab", "list"): return {"tabs": [{"tabId": "t1", "active": True, "url": t._url}]}
            if a[:2] == ("get", "count"): return {"count": 0}
            if a[:2] == ("get", "text"): return {"origin": t._url, "text": "tamam"}
            return {}
        t._calis = calis
        t._izin = lambda *ek: mock.MagicMock(__enter__=lambda s: None, __exit__=lambda s, *a: None)
        t._indirme = lambda: None
        # 1) siniflandir: _alan_degerleri hiç çalışmaz (30 alanda önce 231, şimdi 19 çağrı).
        cagrilar.clear()
        self.assertEqual(t.siniflandir("e31")["tur"], "form")
        self.assertEqual(len(cagrilar), 19)
        self.assertFalse([c for c in cagrilar if c[:2] == ("get", "value")])
        # 2) Onaysız sıradan islem: _alan_degerleri hiç çalışmaz.
        cagrilar.clear()
        t.islem("e31")
        self.assertTrue(tiklandi[0])
        self.assertFalse([c for c in cagrilar if c[:2] == ("get", "value")])
        # 3) onay_istegi alan değerlerini okur; arada değer değişirse OnayGerek (zayıflamaz).
        cagrilar.clear()
        o = t.onay_istegi("e31")
        self.assertEqual(len(cagrilar), 231)
        self.assertEqual(len([c for c in cagrilar if c[:2] == ("get", "value")]), 30)
        deger[0] = "degisti"
        with self.assertRaises(hatalar.OnayGerek):
            t.islem("e31", onay=o.onayla())
        # 4) Arada öğe değişirse OgeDegisti hâlâ yükselir.
        o2 = t.onay_istegi("e31")
        refs["e31"] = {"role": "button", "name": "Satın al"}
        with self.assertRaises(hatalar.OgeDegisti):
            t.islem("e31", onay=o2.onayla())


class GirisSayfasi(unittest.TestCase):
    FORM = '<form action="/o"><input name="k"><input type="password" name="p"><button>Giriş yap</button></form>'
    UZUN = "<p>" + "Bugünün haberleri ve duyuruları burada. " * 12 + "</p>"

    def test_adres(self):
        for u, b in (("/login", "kesin"), ("/accounts/login/", "kesin"), ("/wp-login.php?redirect_to=x", "kesin"), ("/Uye-Girisi", "kesin"),
                     ("/girisYap.aspx", "kesin"), ("/ders/giris", "belki"), ("/", ""), ("/haber/girisim-sermayesi", ""),
                     ("/yazi/login-nasil-yapilir", ""), ("/a?next=/login", "")):
            with self.subTest(u):
                self.assertEqual(S._giris_adresi("https://iyi.com" + u), b)
        self.assertEqual(S._giris_adresi("https://login.iyi.com/x"), "kesin")

    def test_sayfa(self):
        f, u = self.FORM, self.UZUN
        for beklenen, html, baslik, adres in (
                (True, f, "", ""), (True, f + u, "Giriş - Örnek", ""), (True, f"<h1>Sign in</h1>{f}{u}", "Örnek", ""),
                (True, f + u, "Örnek", "belki"),
                (False, f"<header>{f}</header><p>Hoş geldin</p>", "Panel", ""), (False, f"<div class=ust>{f}</div>{u}", "Haberler", ""),
                (False, f'<div style="display: none">{f}</div>', "Giriş", ""), (False, f"<div hidden>{f}</div>", "", ""),
                (False, f"<dialog>{f}</dialog>", "Panel", ""), (False, u, "Giriş", "belki"),
                (False, '<form><input type="password" name="a"><input type="password" name="b"><button>Giriş yap</button></form>', "Şifre", ""),
                (False, '<form><input type="password" name="p"><button>Sonraki</button></form>', "İşler", "")):
            with self.subTest(html[:60], baslik=baslik):
                self.assertEqual(S._giris_sayfasi(html_dom._Belge(f"<html><body>{html}</body></html>"), baslik, adres), beklenen)


class GizliAlan(unittest.TestCase):
    def test_gizli_alan_adlari(self):
        def d(**oz):
            return html_dom._Dugum("input", oz, None)
        for oz, ad in (({"type": "password"}, ""), ({"type": "file"}, ""), ({"name": "cardNumber"}, ""), ({"id": "kart_no"}, ""),
                       ({"autocomplete": "section-a cc-number"}, ""), ({"autocomplete": "one-time-code"}, ""), ({}, "Şifreniz"),
                       ({}, "SMS Kodu"), ({"placeholder": "CVV"}, ""), ({"name": "iban"}, ""), ({}, "Doğrulama kodu")):
            self.assertTrue(S._gizli_alan(d(**oz), ad), (oz, ad))
        for oz, ad in (({"name": "q"}, "Ara"), ({"name": "pinar"}, "Ad"), ({}, "Posta kodu"), ({"name": "discard"}, "")):
            self.assertFalse(S._gizli_alan(d(**oz), ad), (oz, ad))


if __name__ == "__main__":
    unittest.main()
