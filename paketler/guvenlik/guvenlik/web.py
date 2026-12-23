"""Web taraması: yerleşik başlık/çerez/CORS/TLS denetimi + seviyeye göre dış araçlar.

pasif: yalnız yerleşik denetimler (birkaç GET isteği, TLS el sıkışması)
kesif: + testssl.sh, httpx (sunucu/teknoloji tanıma), nuclei (saldırgan etiketler hariç),
         ZAP pasif tarama (spider + pasif kurallar)
aktif: yalnız kayıtlı cihazın servisinde ve türüne yetki verilmişse:
       web-tarama: nikto, nuclei (dos hariç), gobuster (küçük liste) · web-enjeksiyon: sqlmap (yalnız --parametre)
       riskli: ZAP aktif tarama
"""

import json
import os
import re
import shutil
import ssl
import tempfile
import time
from pathlib import Path
from urllib.parse import parse_qsl, quote, urljoin, urlsplit

from . import adim, ayar, bekci, bulgu, izin, kap, kapsam, sinir
from .kosu import Kosu

SAHTE_KOKEN = "https://guvenlik-denetimi.invalid"
OTURUM_CEREZI = ("sess", "sid", "token", "auth", "jwt", "login", "remember")
KELIME_LISTESI = """admin
administrator
login
wp-admin
phpmyadmin
.git/HEAD
.env
.svn/entries
backup
backup.zip
backup.sql
yedek
config
config.php
.htpasswd
server-status
debug
api
api/docs
swagger.json
openapi.json
actuator/health
console
uploads
.DS_Store
robots.txt
sitemap.xml
"""


def _baslik(basliklar, ad):
    for k, v in basliklar:
        if k == ad:
            return v
    return None


def _hepsi(basliklar, ad):
    return [v for k, v in basliklar if k == ad]


def _csp_betik(csp: str) -> str:
    """CSP'de betikleri yöneten yönerge: script-src, yoksa default-src."""
    yonergeler = {}
    for parca in csp.split(";"):
        p = parca.strip().split(None, 1)
        if p:
            yonergeler[p[0].lower()] = p[1] if len(p) > 1 else ""
    return yonergeler.get("script-src", yonergeler.get("default-src", ""))


def _b(hedef, ciddiyet, kural, baslik, aciklama, oneri, konum, kanit="", kaynak=None):
    return bulgu.yeni("yerlesik", "web", ciddiyet, baslik, konum, hedef, kural=kural, aciklama=aciklama,
                      kanit=kanit, oneri=oneri, kaynak=kaynak or [])


def baslik_denetimi(url: str, yanit: dict, hedef: str) -> list[dict]:
    b = yanit["basliklar"]
    https = url.startswith("https://")
    sonuc = []
    c = kapsam.hedef_coz(url)
    if not https:
        sonuc.append(_b(hedef, "bilgi" if kapsam.loopback_mi(c) else "orta", "http-sifresiz",
                        "Şifrelemesiz HTTP", "Trafik (parola, çerez) ağda açık metin taşınır.",
                        "HTTPS'e geçin ve HTTP'yi HTTPS'e yönlendirin.", url, kaynak=["CWE-319"]))
    if https:
        hsts = _baslik(b, "strict-transport-security")
        if not hsts:
            sonuc.append(_b(hedef, "orta", "hsts-yok", "HSTS başlığı yok",
                            "Tarayıcı ilk istekte HTTP'ye düşürülebilir.",
                            "Strict-Transport-Security: max-age=31536000; includeSubDomains", url, kaynak=["CWE-319"]))
        else:
            try:
                yas = int(hsts.lower().split("max-age=")[1].split(";")[0].strip().strip('"'))
            except (IndexError, ValueError):
                yas = 0
            if yas < 15552000:
                sonuc.append(_b(hedef, "dusuk", "hsts-kisa", "HSTS süresi kısa", f"max-age={yas}",
                                "max-age en az 15552000 (180 gün) olmalı.", url, kanit=hsts))
    csp = _baslik(b, "content-security-policy")
    if not csp:
        sonuc.append(_b(hedef, "orta", "csp-yok", "Content-Security-Policy yok",
                        "XSS etkisini sınırlayan politika tanımlı değil.",
                        "default-src 'self' ile başlayan bir CSP tanımlayın.", url, kaynak=["CWE-1021", "CWE-79"]))
    elif "'unsafe-inline'" in _csp_betik(csp):
        sonuc.append(_b(hedef, "dusuk", "csp-unsafe-inline", "CSP 'unsafe-inline' betiklere izin veriyor",
                        "Satır içi betiğe izin XSS korumasını zayıflatır.", "Nonce/hash kullanın.", url, kanit=csp))
    if (_baslik(b, "x-content-type-options") or "").lower().strip() != "nosniff":
        sonuc.append(_b(hedef, "dusuk", "nosniff-yok", "X-Content-Type-Options: nosniff yok",
                        "Tarayıcı içerik türünü tahmin edebilir.", "X-Content-Type-Options: nosniff", url))
    if not _baslik(b, "x-frame-options") and "frame-ancestors" not in (csp or ""):
        sonuc.append(_b(hedef, "orta", "clickjacking", "Tıklama hırsızlığı (clickjacking) koruması yok",
                        "Sayfa başka sitelerde çerçeve içinde açılabilir.",
                        "CSP frame-ancestors 'self' ya da X-Frame-Options: DENY", url, kaynak=["CWE-1021"]))
    if not _baslik(b, "referrer-policy"):
        sonuc.append(_b(hedef, "dusuk", "referrer-policy-yok", "Referrer-Policy yok",
                        "Tam URL (sorgu parametreleriyle) üçüncü taraflara sızabilir.",
                        "Referrer-Policy: strict-origin-when-cross-origin", url))
    if not _baslik(b, "permissions-policy"):
        sonuc.append(_b(hedef, "bilgi", "permissions-policy-yok", "Permissions-Policy yok",
                        "Kamera, mikrofon vb. tarayıcı özellikleri kısıtlanmamış.",
                        "Permissions-Policy: camera=(), microphone=(), geolocation=()", url))
    sunucu = _baslik(b, "server") or ""
    if any(ch.isdigit() for ch in sunucu):
        sonuc.append(_b(hedef, "dusuk", "sunucu-surumu", "Sunucu sürümü ifşa ediliyor", "Server başlığı sürüm içeriyor.",
                        "Sürüm bilgisini gizleyin (ör. nginx server_tokens off).", url, kanit=f"Server: {sunucu}",
                        kaynak=["CWE-200"]))
    guc = _baslik(b, "x-powered-by")
    if guc:
        sonuc.append(_b(hedef, "dusuk", "x-powered-by", "X-Powered-By teknoloji bilgisi ifşa ediyor", "",
                        "X-Powered-By başlığını kaldırın.", url, kanit=f"X-Powered-By: {guc}", kaynak=["CWE-200"]))
    sonuc += cerez_denetimi(url, b, hedef)
    return sonuc


def cerez_denetimi(url, basliklar, hedef) -> list[dict]:
    https = url.startswith("https://")
    sonuc = []
    for ham in _hepsi(basliklar, "set-cookie"):
        ad = ham.split("=", 1)[0].strip()
        nitelik = [p.strip().lower() for p in ham.split(";")[1:]]
        adlar = {n.split("=", 1)[0] for n in nitelik}
        oturum = any(k in ad.lower() for k in OTURUM_CEREZI)
        kanit = f"Set-Cookie: {ad}=…; " + "; ".join(nitelik)
        if https and "secure" not in adlar:
            sonuc.append(_b(hedef, "orta" if oturum else "dusuk", f"cerez-secure|{ad}", f"Çerez Secure değil: {ad}",
                            "Çerez şifrelemesiz bağlantıda da gönderilebilir.", "Secure bayrağı ekleyin.", url,
                            kanit, ["CWE-614"]))
        if "httponly" not in adlar:
            sonuc.append(_b(hedef, "orta" if oturum else "dusuk", f"cerez-httponly|{ad}",
                            f"Çerez HttpOnly değil: {ad}", "JavaScript çerezi okuyabilir (XSS ile çalınabilir).",
                            "HttpOnly bayrağı ekleyin.", url, kanit, ["CWE-1004"]))
        if "samesite" not in adlar:
            sonuc.append(_b(hedef, "dusuk", f"cerez-samesite|{ad}", f"Çerezde SameSite yok: {ad}",
                            "CSRF koruması tarayıcı varsayılanına kalıyor.", "SameSite=Lax ya da Strict ekleyin.",
                            url, kanit, ["CWE-1275"]))
        elif "samesite=none" in nitelik and "secure" not in adlar:
            sonuc.append(_b(hedef, "orta", f"cerez-samesite-none|{ad}", f"SameSite=None ama Secure yok: {ad}", "",
                            "SameSite=None yalnız Secure ile kullanılabilir.", url, kanit, ["CWE-1275"]))
    return sonuc


def cors_denetimi(url, seviye, hedef) -> list[dict]:
    y = bekci.http_istek(url, seviye, basliklar={"Origin": SAHTE_KOKEN})
    acao = (_baslik(y["basliklar"], "access-control-allow-origin") or "").strip()
    acac = (_baslik(y["basliklar"], "access-control-allow-credentials") or "").strip().lower() == "true"
    kanit = f"Origin: {SAHTE_KOKEN} → ACAO: {acao}; ACAC: {acac}"
    if acao == SAHTE_KOKEN:
        return [_b(hedef, "yuksek" if acac else "orta", "cors-yansitma", "CORS her kökeni yansıtıyor",
                   "Sunucu Origin başlığını olduğu gibi geri yazıyor" + (" ve kimlik bilgisine izin veriyor." if acac
                                                                         else "."),
                   "Yalnız güvenilir kökenleri izin listesine alın.", url, kanit, ["CWE-942"])]
    if acao == "null":
        return [_b(hedef, "orta", "cors-null", "CORS 'null' kökene izin veriyor", "", "null kökeni kaldırın.", url,
                   kanit, ["CWE-942"])]
    if acao == "*":
        return [_b(hedef, "orta" if acac else "bilgi", "cors-joker", "CORS joker (*)",
                   "Her site yanıtı okuyabilir; herkese açık API değilse sorun.", "Kökeni daraltın.", url, kanit,
                   ["CWE-942"])]
    return []


def _sertifika_coz(der: bytes) -> dict:
    """Doğrulanamayan sertifikanın alanlarını okur (stdlib iç yardımcısı; yoksa boş)."""
    try:
        pem = ssl.DER_cert_to_PEM_cert(der)
        with tempfile.NamedTemporaryFile("w", suffix=".pem", delete=False) as f:
            f.write(pem)
            yol = f.name
        try:
            return ssl._ssl._test_decode_cert(yol)  # noqa: SLF001
        finally:
            os.unlink(yol)
    except Exception:
        return {}


def tls_denetimi(url, seviye, hedef) -> list[dict]:
    p = urlsplit(url)
    host, port = p.hostname, p.port or 443
    yer = f"{host}:{port}"
    sonuc = []
    c = kapsam.hedef_coz(url)
    try:
        dogru = bekci.tls_baglan(host, port, seviye, dogrula=True)
        if dogru["hata"]:
            gevsek = bekci.tls_baglan(host, port, seviye, dogrula=False)
            ozel = kapsam.ozel_mi(c)
            sonuc.append(_b(hedef, "dusuk" if ozel else "orta", "tls-dogrulanamadi", "Sertifika doğrulanamadı",
                            dogru["hata"], "Güvenilir bir CA'dan (ör. Let's Encrypt) sertifika alın ya da iç CA'yı "
                                           "cihazlara dağıtın.", yer, kaynak=["CWE-295"]))
            sertifika = _sertifika_coz(gevsek["der"]) if gevsek.get("der") else {}
            surum = gevsek["surum"]
        else:
            sertifika, surum = dogru["sertifika"], dogru["surum"]
    except OSError as e:
        return [_b(hedef, "bilgi", "tls-baglanti", "TLS bağlantısı kurulamadı", str(e), "", yer)]
    if surum in ("TLSv1", "TLSv1.1", "SSLv3"):
        sonuc.append(_b(hedef, "yuksek", "tls-eski-surum", f"Eski TLS sürümüyle anlaşıldı: {surum}", "",
                        "Yalnız TLS 1.2 ve 1.3'e izin verin.", yer, kaynak=["CWE-327"]))
    son = sertifika.get("notAfter")
    if son:
        try:
            kalan = (ssl.cert_time_to_seconds(son) - time.time()) / 86400
        except ValueError:
            kalan = None
        if kalan is not None:
            if kalan < 0:
                sonuc.append(_b(hedef, "yuksek", "tls-suresi-dolmus", "Sertifikanın süresi dolmuş", f"notAfter={son}",
                                "Sertifikayı yenileyin; otomatik yenilemeyi (certbot/acme) denetleyin.", yer,
                                kaynak=["CWE-298"]))
            elif kalan < 14:
                sonuc.append(_b(hedef, "orta", "tls-sure-az", f"Sertifika {int(kalan)} gün içinde bitiyor",
                                f"notAfter={son}", "Sertifikayı yenileyin.", yer))
            elif kalan < 30:
                sonuc.append(_b(hedef, "dusuk", "tls-sure-yaklasiyor", f"Sertifika {int(kalan)} gün içinde bitiyor",
                                f"notAfter={son}", "Otomatik yenilemenin çalıştığını doğrulayın.", yer))
    # Eski protokol denemesi: yerel OpenSSL izin vermezse sessizce atlanır.
    try:
        eski = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        eski.check_hostname = False
        eski.verify_mode = ssl.CERT_NONE
        eski.minimum_version = ssl.TLSVersion.TLSv1
        eski.maximum_version = ssl.TLSVersion.TLSv1_1
        eski.set_ciphers("ALL:@SECLEVEL=0")
        r = bekci.tls_baglan(host, port, seviye, ctx=eski)
        if r["surum"] in ("TLSv1", "TLSv1.1"):
            sonuc.append(_b(hedef, "orta", "tls-eski-kabul", f"Sunucu {r['surum']} kabul ediyor", "",
                            "TLS 1.0/1.1'i kapatın.", yer, kaynak=["CWE-327"]))
    except (ssl.SSLError, ValueError, OSError):
        pass
    return sonuc


def yerlesik(url, seviye, hedef, kosu) -> list[dict]:
    sonuc = []
    simdiki = url
    yanit = None
    for _ in range(4):
        try:
            yanit = bekci.http_istek(simdiki, seviye)
        except kapsam.KapsamHata as e:
            kosu.atla("yonlendirme", f"izlenmedi (kapsam dışı): {simdiki} — {e}")
            break
        except OSError as e:
            kosu.hata("yerlesik-http", f"{simdiki}: {e}")
            yanit = None
            break
        if yanit["durum"] < 500:
            kosu.ek.setdefault("istenen", []).append(simdiki)
        konum = _baslik(yanit["basliklar"], "location")
        if yanit["durum"] in (301, 302, 303, 307, 308) and konum:
            try:
                sonraki = urljoin(simdiki, konum)
            except ValueError:
                kosu.atla("yonlendirme", f"geçersiz adres: {konum}")
                break
            kosu.ek.setdefault("yonlendirmeler", []).append(f"{simdiki} → {sonraki}")
            if not izin.izinli_mi(sonraki, seviye):
                kosu.atla("yonlendirme", f"izlenmedi (kapsam dışı): {sonraki}")
                break
            simdiki = sonraki
            continue
        break
    if yanit is not None:
        sonuc += baslik_denetimi(simdiki, yanit, hedef)
        try:
            sonuc += cors_denetimi(simdiki, seviye, hedef)
        except OSError as e:
            kosu.hata("yerlesik-cors", str(e))
        kosu.ek["http_durum"] = yanit["durum"]
    if url.startswith("https://"):
        tls = tls_denetimi(url, seviye, hedef)
        if any(b["kural"] == "tls-baglanti" for b in tls):
            kosu.hata("yerlesik-tls", "TLS bağlantısı kurulamadı")
        sonuc += tls
    return sonuc


def arac_hedefi(url: str) -> str:
    """Dış araçlara verilecek hedef: yol normalize, özel karakterler yüzde kodlu.

    Virgül kodlanmazsa nuclei ve nikto bunu hedef listesi, `*` kodlanmazsa sqlmap ek deneme noktası sayar.
    """
    c = kapsam.hedef_coz(url)
    hedef = c["deger"][:len(c["deger"]) - len(c["sorgu"])]
    # Yönlendirme izlenmez: sunucu /app ile /app/ adresini ayırıyorsa sondaki eğik çizgi korunmalı.
    if urlsplit(url).path.endswith("/") and not hedef.endswith("/"):
        hedef += "/"
    return hedef + quote(c["sorgu"], safe="%/:@!$&'()+;=?")


def _zap_deseni(url: str) -> str:
    """ZAP'ın dışına çıkamayacağı adresler: hedefin kendisi, sorgusu ve altındaki yollar."""
    c = kapsam.hedef_coz(url)
    host = f"[{c['host']}]" if ":" in c["host"] else c["host"]
    port = f":{c['port']}"
    if c["port"] == {"http": 80, "https": 443}[c["sema"]]:
        port = f"(?:{port})?"
    yol = quote(c["yol"], safe=kapsam.YOL_ACIK).rstrip("/")
    return f"^{c['sema']}://{re.escape(host)}{port}{re.escape(yol)}(?:[/?#].*)?$"


def _parametre_denetle(url: str, parametre: str) -> None:
    sorgu = kapsam.hedef_coz(url)["sorgu"].lstrip("?")
    if parametre not in [ad for ad, _ in parse_qsl(sorgu, keep_blank_values=True)] or "," in parametre:
        raise kapsam.KapsamHata(f"--parametre URL'nin sorgusunda geçen tek bir ad olmalı: {parametre!r}")


def _izin(kosu, arac: str, url: str, turler: list[str], tur: str) -> bool | None:
    """True: `tur` yetkisiyle, False: yalnız keşif düzeyinde çalışabilir, None: izin düştü, çalışmasın.

    Araçlar dakikalarca sürebilir: süreli yetki dolmuş ya da IP el değiştirmiş olabilir, her araçtan önce bakılır.
    O ana kadarki bulgular kaybolmasın diye koşu düşürülmez.
    """
    if kap.supheli_mi(kosu.ham):
        kosu.hata(arac, "sonuç klasörüne yazan önceki kapsayıcının durduğu doğrulanamadı; klasör kullanılmaz")
        return None
    try:
        izin.dogrula(url, "kesif")
        if tur in turler:
            izin.aktif_dogrula(url, tur)
            return True
    except kapsam.KapsamHata as e:
        kosu.hata(arac, f"izin tarama sürerken düştü: {e}")
        return None
    return False


def _nuclei_istekleri(iz: Path) -> list[bool]:
    """nuclei'nin istek günlüğü: her istek için yanıt alındı mı?"""
    try:
        with open(iz, "rb") as f:
            return [b'"error":"none"' in satir for satir in f if b'"error":' in satir]
    except OSError:
        return []


def _nuclei_ulasti(iz: Path) -> bool:
    """İsteklerin çoğu ve sonuncularından biri yanıt aldı mı? nuclei yanıtsız hedefte de 0 koduyla ve boş biter;
    hedef tarama ortasında düştüyse ya da istekleri engellediyse sonuç yarımdır."""
    istek = _nuclei_istekleri(iz)
    return any(istek[-20:]) and 2 * sum(istek) >= len(istek)


def _yanit_veriyor(url: str, seviye: str) -> bool:
    try:
        return bekci.http_istek(url, seviye)["durum"] < 500
    except (kapsam.KapsamHata, OSError):
        return False


def _zap_gezdi(rapor: Path) -> bool:
    """ZAP hiç yanıt alamadığı hedefi raporunda site olarak yazmaz."""
    try:
        veri = json.loads(rapor.read_text(encoding="utf-8", errors="replace"))
    except (OSError, ValueError, RecursionError):
        return False
    return isinstance(veri, dict) and bool(veri.get("site"))


def tara(url: str, seviye: str = "pasif", parametre: str | None = None,
         argv: list[str] | None = None) -> dict:
    if seviye not in kapsam.SEVIYELER:
        raise kapsam.KapsamHata(f"bilinmeyen seviye: {seviye}")
    # Hiçbir istek bu denetimden önce gitmez.
    aktif = seviye == "aktif"
    turler = izin.aktif_dogrula(url) if aktif else []
    taban = "kesif" if aktif else seviye
    izin.dogrula(url, taban)
    if parametre:
        _parametre_denetle(url, parametre)
    hedef = kapsam.hedef_coz(url)["deger"]
    arac = arac_hedefi(url)
    ag = {"ag": "hedef", "hedefler": [kapsam.hedef_coz(url)["host"]]}
    komut = argv or ["web", url, "--seviye", seviye] + (["--parametre", parametre] if parametre else [])
    kosu = Kosu("web", url, komut, yineleme=[*komut, *turler])
    kosu.ek["seviye"] = seviye
    h = kosu.ham_yol
    b: list[dict] = []

    bas = time.monotonic()
    if aktif:
        kosu.ek["yetkiler"] = ", ".join(turler)
    y = yerlesik(url, taban, hedef, kosu)
    if not any(a["durum"] == "hata" for a in kosu.adimlar):  # ulaşılamayan sunucu "temiz" sayılmasın
        kosu.tamam("yerlesik-web", round(time.monotonic() - bas, 2), len(y))
    b += y

    iz = h("nuclei-istekler.jsonl")

    def ulasti() -> bool:
        """Kap ağı hedefi en az bir kez gördü mü ve hedef, araç bittikten sonra hâlâ yanıt veriyor mu?"""
        gordu = any(_nuclei_istekleri(iz)) or any(
            a["ad"] == "httpx" and a["durum"] == "tamam" and a.get("yer") == "kap" for a in kosu.adimlar)
        return gordu and _yanit_veriyor(url, taban)

    def sure(tur: str) -> int:
        return adim.sinirli(izin.kalan_sn(url, tur))

    if seviye == "pasif":
        for ad in ("testssl", "httpx", "nuclei", "zaproxy"):
            kosu.atla(ad, "seviye pasif (kesif gerekir)")
    else:
        if not url.startswith("https://"):
            kosu.atla("testssl", "HTTPS değil")
        elif _izin(kosu, "testssl", url, [], "") is not None:
            b += adim.arac(kosu, "testssl", lambda yol: [yol, "--jsonfile", str(h("testssl.json")), "--quiet",
                                                          "--warnings", "off", "--color", "0", arac],
                           h("testssl.json"), hedef, **ag, basarili_kodlar=range(50))  # belirsiz bulgu başına kod artar
        if _izin(kosu, "httpx", url, [], "") is not None:
            b += _httpx(kosu, hedef, arac, ag)
        yetkili = _izin(kosu, "nuclei", url, turler, "web-tarama")
        if yetkili is not None:
            etiket = ["-etags", "dos"] if yetkili else [
                "-etags", "intrusive,dos,fuzz,bruteforce,sqli,xss,rce,lfi,ssrf",
                "-severity", "info,low,medium,high,critical"]
            if adim.yer("nuclei") == "kap":
                etiket += ["-trace-log", str(iz)]
            # -pt http, -ni: yalnız bu HTTP servisi; dış geri çağrı sunucusu yok
            b += adim.arac(kosu, "nuclei", lambda yol: [yol, "-u", arac, "-jsonl", "-o", str(h("nuclei.jsonl")),
                                                         "-pt", "http", "-ni", "-silent", "-nc",
                                                         "-disable-update-check", "-disable-redirects",
                                                         *sinir.arac_bayraklari("nuclei"), *etiket],
                           h("nuclei.jsonl"), hedef, sure_siniri=sure("web-tarama") if yetkili else None,
                           kanit=lambda: _nuclei_ulasti(iz), **ag)
        yetkili = _izin(kosu, "zaproxy", url, turler, "riskli")
        if yetkili is not None:
            b += _zap(kosu, hedef, arac, {**ag, "kanit": lambda: _zap_gezdi(h("zaproxy.json")) and ulasti()}, aktif=yetkili,
                      sure=sure("riskli") if yetkili else None)

    def kapali(ad: str, tur: str) -> bool:
        if not aktif:
            kosu.atla(ad, "seviye aktif değil")
        elif tur not in turler:
            kosu.atla(ad, f"{tur} yetkisi yok")
        else:
            return _izin(kosu, ad, url, turler, tur) is None
        return True

    if not kapali("nikto", "web-tarama"):
        b += adim.arac(kosu, "nikto", lambda yol: [yol, "-h", arac, "-Format", "json", "-o", str(h("nikto.json")),
                                                    "-ask", "no", "-nointeractive", "-maxtime", "600s",
                                                    *sinir.arac_bayraklari("nikto")],
                       h("nikto.json"), hedef, sure_siniri=sure("web-tarama"), kanit=ulasti, **ag)
    if not kapali("gobuster", "web-tarama"):
        liste = h("kelimeler.txt")
        if _hazirla(kosu, "gobuster", lambda: ayar.metin_yaz(liste, KELIME_LISTESI)):
            b += adim.arac(kosu, "gobuster", lambda yol: [yol, "dir", "-u", arac, "-w", str(liste), "-q",
                                                           "--no-color", "--no-follow-redirects",
                                                           *sinir.arac_bayraklari("gobuster"),
                                                           "-o", str(h("gobuster.txt"))],
                           h("gobuster.txt"), hedef, sure_siniri=sure("web-tarama"), **ag)
    if aktif and not parametre:
        kosu.atla("sqlmap", "--parametre verilmedi")
    elif not kapali("sqlmap", "web-enjeksiyon"):
        b += adim.arac(kosu, "sqlmap", lambda yol: [yol, "-u", arac, "-p", parametre, "--batch", "--level", "1",
                                                     "--risk", "1", "--ignore-redirects", "--disable-coloring",
                                                     *sinir.arac_bayraklari("sqlmap"),
                                                     "--output-dir", str(h("sqlmap"))],
                       h("sqlmap.txt"), hedef, stdout_dosyaya=True, sure_siniri=sure("web-enjeksiyon"),
                       **ag)
    return kosu.bitir(b)


def _hazirla(kosu, arac: str, islev) -> bool:
    """Önceki araç aynı adla başka bir şey bırakmışsa yalnız bu araç düşer, koşu sürer."""
    try:
        islev()
        return True
    except OSError as e:
        kosu.hata(arac, f"dosyası yazılamadı ({e.strerror})")
        return False


def _httpx(kosu, hedef: str, arac: str, ag: dict) -> list[dict]:
    """Tek istekle sunucu, teknoloji ve başlık. Şema verilenle sınırlı: yoksa httpx öteki şemanın portuna geçerdi.

    Kullanıcının kendi httpx ayar dosyası yönlendirme izleme ya da buluta yükleme açabilir; araç boş bir evle çalışır.
    """
    ev = kosu.ham_yol("httpx-ev")
    if not _hazirla(kosu, "httpx", lambda: ayar.dizin_hazirla(ev)):
        return []
    try:
        return adim.arac(kosu, "httpx", lambda yol: [yol, "-u", arac, "-json", "-silent", "-nc",
                                                      "-disable-update-check", "-no-fallback-scheme", "-no-stdin",
                                                      "-random-agent=false", "-title", "-tech-detect", "-web-server",
                                                      "-status-code", *sinir.arac_bayraklari("httpx")],
                         kosu.ham_yol("httpx.jsonl"), hedef, stdout_dosyaya=True,
                         ek_ortam={"HOME": str(ev), "XDG_CONFIG_HOME": str(ev / ".config")}, **ag)
    finally:
        shutil.rmtree(ev, ignore_errors=True)


_ZAP_SH_ADAYLARI = ("/usr/share/zaproxy/zap.sh",)


def _zap_komutu() -> str | None:
    """zaproxy çalıştırılabilir yolu. Arch'taki `/usr/bin/zaproxy` sarmalayıcısı `./zap.sh` çağrısına `$@`
    aktarmaz; öyle bir sarmalayıcıysa doğrudan `zap.sh` kullanılır."""
    zap = shutil.which("zaproxy")
    if not zap:
        return None
    try:
        yol = Path(zap)
        if yol.is_file() and yol.stat().st_size < 512:
            metin = yol.read_text(encoding="utf-8", errors="ignore")
            if "zap.sh" in metin and "$@" not in metin and "$*" not in metin:
                for aday in _ZAP_SH_ADAYLARI:
                    p = Path(aday)
                    if p.is_file() and os.access(p, os.X_OK):
                        return str(p)
    except OSError:
        pass
    return zap


def _zap(kosu, hedef: str, arac: str, ag: dict, aktif: bool, sure: int | None = None) -> list[dict]:
    """ZAP otomasyon planı: spider + pasif kurallar (baseline eşdeğeri); aktif seviyede aktif tarama da."""
    h = kosu.ham_yol
    rapor = h("zaproxy.json")
    zap = _zap_komutu()
    if not zap:
        temel = shutil.which("zap-baseline.py")
        if temel and not aktif:
            return adim.arac(kosu, "zaproxy",
                             lambda y: [temel, "-t", arac, "-J", str(rapor), "-I", "-z", "-silent -notel"],
                             rapor, hedef, basarili_kodlar=(0, 1, 2), **ag)
        if adim.yer("zaproxy") != "kap":
            kosu.atla("zaproxy", adim.yok_nedeni("zaproxy"))
            return []
        zap = "zap.sh"  # kapsayıcı katmanı kendi giriş yoluyla değiştirir
    kapsam_deseni = _zap_deseni(hedef)
    isler = ["  - type: spider\n    parameters: {maxDuration: 2, threadCount: 2}\n",
             "  - type: passiveScan-wait\n    parameters: {maxDuration: 5}\n"]
    if aktif:
        isler.append("  - type: activeScan\n"
                     "    parameters: {maxScanDurationInMins: 10, threadPerHost: 2, delayInMs: 100}\n")
    isler.append("  - type: report\n    parameters:\n      template: traditional-json\n"
                 f"      reportDir: {json.dumps(str(kosu.ham))}\n      reportFile: zaproxy\n")
    # Değerler YAML'e JSON dizesi olarak yazılır: tırnak/kontrol karakteri planı bozamaz.
    plan = ("env:\n  contexts:\n    - name: guvenlik\n"
            f"      urls: [{json.dumps(arac)}]\n"
            f"      includePaths: [{json.dumps(kapsam_deseni)}]\n"
            "  parameters: {failOnError: false, progressToStdout: false}\njobs:\n" + "".join(isler))
    plan_yolu = h("zap-plan.yaml")
    if not _hazirla(kosu, "zaproxy", lambda: ayar.metin_yaz(plan_yolu, plan)):
        return []
    return adim.arac(kosu, "zaproxy",
                     lambda y: [zap, "-cmd", "-silent", "-notel", "-autorun", str(plan_yolu)],
                     rapor, hedef, basarili_kodlar=(0, 2), sure_siniri=sure, **ag)
