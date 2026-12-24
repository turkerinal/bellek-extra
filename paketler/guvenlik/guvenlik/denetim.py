"""Kaynak öncelikli ajan denetimi: kapsama defteri, aday/karar kayıtları, bağımsızlık, istemler, rapor.

Denetim koşusu `<veri>/kosular/<zaman>-denetim-<depo>/` klasöründedir (öteki koşularla aynı yerde; `bulgular`,
`duzelt`, `bellege` doğrulanmış kayıtlarla da çalışır):

  kosu.json        koşu bilgisi (tür `denetim`; ek: profil, kaynak ref, bütçe, eleştirmenler, durum)
  kesif.json       deterministik keşif
  mimari.md        ana ajanın doldurduğu mimari özeti (istemlere olduğu gibi girer)
  kapsama.json     kapsama defteri (birimler; kapsama_id sırasına göre)
  adaylar.json     parmak izine göre adaylar ve doğrulama durumları
  kayitlar.json    karar verilmiş kayıtlar (dogrulandi | dogrulama-gerekli | reddedildi)
  onceki.json      önceki denetimden taşınanlar
  olaylar.jsonl    işlem günlüğü
  istemler/        kurulan alt ajan istemleri
  ajanlar/<id>/    calisma/ (kumun tek yazılabilir yeri) ve kanit/ (yalnız güvenli aktarma)
  rapor.md, bulgu-ayrinti.md, dogrulama-gereken.md, bulgular.json

Uyarlama: Cloudflare security-audit-skill (MIT) iş akışı; bkz. UCUNCU-TARAF.md.
"""

import copy
import hashlib
import json
import re
import time
import unicodedata
from pathlib import Path
from urllib.parse import quote

from . import SURUM, ayar, bulgu, kesif, kosu, kum

PROFILLER = ("hizli", "standart", "derin")
BIRIM_DURUMLARI = ("planli", "uygulanamaz", "kapsam_disi", "ertelendi", "inceleniyor", "engellendi", "kapsandi",
                   "aday")
KARARLAR = ("dogrulandi", "dogrulama-gerekli", "reddedildi")
KARAR_GUC = {"reddedildi": 0, "dogrulama-gerekli": 1, "dogrulandi": 2}
PUANLAR = ("bilgi", "dusuk", "orta", "yuksek", "kritik")
GUVEN = ("dusuk", "orta", "yuksek")
KOSUL_TURLERI = ("kimlik_duzeyi", "yetki_rolu", "kullanici_etkilesimi", "sistem_ayari", "ag_yonlendirme",
                 "ortam_bagimliligi", "veri_durumu", "zamanlama", "ucuncu_taraf")
IZ_TURLERI = ("giris", "yayilim", "hedef")
SINIR_ALANLARI = ("aktor", "girdi", "denetim", "asilan_sinir", "etkilenen", "sonuc")
META = {"avcilar", "dogrulayicilar", "son_dogrulayicilar", "degistirenler", "birimler", "kaynak_ozetleri", "tasindi"}
PARMAK_IZI = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/@+-]*$")
AZAMI_BAYT = 5 * 1024 * 1024
AZAMI_BIRIM = 10000
AZAMI_HATA = 100
HIZLI_ALT = "profil/hizli/tum-alt-sistemler"
TOHUM_YUZEY = "kesif/tum-giris-yuzeyleri"
TOHUM_SINIR = "kesif/tum-guven-sinirlari"
ALAN_BLOKLARI = ("Temel disiplin", "Sınıflar", "Evrensel hamleler", "Doğrulama kuralları")

ALANLAR = {
    "dogrulandi": {"karar", "parmak_izi", "baslik", "aciklama", "kok_neden", "beklenen_davranis", "sinir", "iz",
                   "kanit", "kosullar", "yurutme", "duzeltme", "ciddiyet", "guven"},
    "dogrulama-gerekli": {"karar", "parmak_izi", "baslik", "aciklama", "iddia_edilen_kok_neden", "sinir", "iz",
                          "kanit", "engeller", "dogrulama_plani"},
    "reddedildi": {"karar", "parmak_izi", "baslik", "aciklama", "iddia_edilen_kok_neden", "iz", "kanit", "gerekce"},
}
SECIMLI = {"reddedildi": {"sinir"}}

SEMA = """Kayıt biçimi (alan adları aynen; fazladan alan yok):
dogrulandi:
{"karar": "dogrulandi", "parmak_izi": "kaynaktan-turetilmis:kok-neden", "baslik": "...", "aciklama": "...",
 "kok_neden": "...", "beklenen_davranis": "...",
 "sinir": {"aktor": "alt güvenli aktör", "girdi": "kabul edilen girdi/eylem", "denetim": "olması gereken denetim",
           "asilan_sinir": "...", "etkilenen": "etkilenen aktör/kaynak", "sonuc": "gözlenen sonuç"},
 "iz": [{"tur": "giris|yayilim|hedef", "dosya": "depo/goreli/yol", "satir": 12, "kapsam": "işlev/sınıf", "aciklama": "..."}],
 "kanit": [{"dosya": "depo/goreli/yol", "satir": 12, "aciklama": "..."}],
 "kosullar": [{"tur": "kimlik_duzeyi|yetki_rolu|kullanici_etkilesimi|sistem_ayari|ag_yonlendirme|ortam_bagimliligi|veri_durumu|zamanlama|ucuncu_taraf", "aciklama": "..."}],
 "yurutme": {"saldirgan_bakisi": "...", "girdiler": ["en küçük test girdisi"], "adimlar": ["yapılan sınırlı yerel adım"],
             "gozlenen_sonuc": "gerçek yerel çıktı", "kanit_dosyasi": "ajanlar/<ajan>/kanit/<dosya> (isteğe bağlı)"},
 "duzeltme": {"strateji": "en küçük etkili kaynak düzeltmesi", "kod_degisiklikleri": [{"dosya": "...", "duzeltilmis_kod": "..."}],
              "regresyon_testi": "isteğe bağlı"},
 "ciddiyet": {"olasilik": {"puan": "bilgi|dusuk|orta|yuksek|kritik", "gerekce": "..."},
              "etki": {"puan": "...", "gerekce": "..."}, "genel": "... (etkiyi aşamaz)"},
 "guven": {"puan": "dusuk|orta|yuksek", "gerekce": "..."}}
dogrulama-gerekli:
{"karar": "dogrulama-gerekli", "parmak_izi": "...", "baslik": "...", "aciklama": "...",
 "iddia_edilen_kok_neden": "...", "sinir": {... aynı alanlar; sonuc = olası somut sonuç},
 "iz": [...], "kanit": [...], "engeller": ["tam olarak çözülmemiş olgu"],
 "dogrulama_plani": {"yerel": "sınırlı fikstür planı", "dagitim": "sahibin güvenle gözleyeceği olgu"}}  (en az biri)
 Ciddiyet, yurutme, duzeltme, gerekce, kok_neden YOK.
reddedildi:
{"karar": "reddedildi", "parmak_izi": "...", "baslik": "...", "aciklama": "...", "iddia_edilen_kok_neden": "...",
 "iz": [...], "kanit": [...], "gerekce": "neyin çürüttüğü"}   ("sinir" isteğe bağlı)
Kurallar: yollar depo göreli (mutlak ya da `..` yok) ve hedefte var; satır >= 1 ve dosyada var; iz birden çok adımlıysa
`giris` ile başlar, `hedef` ile biter, aradakiler `yayilim`. Parmak izi ^[A-Za-z0-9][A-Za-z0-9._:/@+-]*$ ve satır,
ajan, dalga, ciddiyet, karar içermez. Avcı adaylarında `karar` yerine `onerilen_karar` (dogrulandi|dogrulama-gerekli).
"""


class DenetimHata(ValueError):
    def __init__(self, ileti, hatalar=None):
        super().__init__(ileti)
        self.hatalar = list(hatalar or [])


# --- yardımcılar ----------------------------------------------------------------------------------------------

def _simdi() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S")


def rehber_dizini() -> Path:
    return Path(__file__).resolve().parent.parent / "rehber"


def _gorunur(m) -> bool:
    return isinstance(m, str) and bool(m.strip()) and not any(
        unicodedata.category(c) in ("Cc",) and c not in "\n\t" for c in m)


def ref_kodla(ref: str) -> str:
    if not isinstance(ref, str) or not ref or ref != ref.strip():
        raise DenetimHata(f"kanonik başvuru boş ya da kenar boşluklu: {ref!r}")
    if unicodedata.normalize("NFC", ref) != ref:
        raise DenetimHata(f"kanonik başvuru NFC değil: {ref!r}")
    for c in ref:
        kat = unicodedata.category(c)
        if kat in ("Cc", "Cf", "Zl", "Zp", "Cs", "Co", "Cn"):
            raise DenetimHata(f"kanonik başvuruda denetim/biçim karakteri: {ref!r}")
    return quote(ref.encode("utf-8"), safe="-._~")


def kapsama_id(kanonik: dict) -> str:
    parcalar = [kanonik[k] for k in ("yuzey", "sinir", "alt_sistem", "saldiri_sinifi")]
    if kanonik.get("yasam_dongusu"):
        parcalar.append(kanonik["yasam_dongusu"])
    return "::".join(ref_kodla(p) for p in parcalar)


def kisa_id(kid: str) -> str:
    return "B-" + hashlib.sha256(kid.encode("utf-8")).hexdigest()[:8]


def goreli_yol_hatasi(yol) -> str | None:
    if not isinstance(yol, str) or not yol:
        return "yol boş"
    if yol.startswith("/") or "\\" in yol or "\x00" in yol or re.match(r"^[A-Za-z]:", yol):
        return f"mutlak ya da geçersiz yol: {yol}"
    if any(p in ("", "..") for p in yol.split("/")):
        return f"geçersiz yol bileşeni: {yol}"
    return None


class _Hedef:
    """Hedef depodaki dosya varlığı ve satır sayısı denetimi (önbellekli)."""

    def __init__(self, kok: Path):
        self.kok = kok.resolve()
        self._satir: dict[str, int | None] = {}

    def yol(self, goreli: str) -> str | None:
        h = goreli_yol_hatasi(goreli)
        if h:
            return h
        p = (self.kok / goreli)
        try:
            r = p.resolve()
        except OSError:
            return f"yol çözülemedi: {goreli}"
        if r != self.kok and not r.is_relative_to(self.kok):
            return f"yol hedef dışına çıkıyor: {goreli}"
        if not p.exists():
            return f"hedefte yok: {goreli}"
        return None

    def satir_sayisi(self, goreli: str) -> int | None:
        if goreli not in self._satir:
            try:
                veri = (self.kok / goreli).read_bytes()
                self._satir[goreli] = veri.count(b"\n") + (1 if veri and not veri.endswith(b"\n") else 0)
            except OSError:
                self._satir[goreli] = None
        return self._satir[goreli]


def _kanit_yolu_hatasi(d: Path, yol, ajan: str | None) -> str | None:
    if not isinstance(yol, str):
        return "kanıt yolu dize değil"
    m = re.match(r"^ajanlar/([a-z0-9][a-z0-9_-]{0,63})/kanit/(.+)$", yol)
    if not m:
        return f"kanıt yolu ajanlar/<ajan>/kanit/<dosya> biçiminde değil: {yol}"
    if ajan is not None and m.group(1) != ajan:
        return f"kanıt başka bir ajanın kanıt dizininde: {yol}"
    h = goreli_yol_hatasi(m.group(2))
    if h:
        return h
    p = d / yol
    cur = d
    for parca in Path(yol).parts:
        cur = cur / parca
        if cur.is_symlink():
            return f"kanıt yolunda sembolik bağ: {yol}"
    if not p.is_file():
        return f"kanıt dosyası yok (guvenlik kum --kanit ile aktarılmalı): {yol}"
    try:
        if p.stat().st_nlink != 1:
            return f"kanıt dosyası sabit bağlı: {yol}"
    except OSError:
        return f"kanıt dosyası okunamadı: {yol}"
    return None


# --- rehber blokları ---------------------------------------------------------------------------------------------

def _blok_ayir(ref: str) -> tuple[str, str]:
    dosya, kare, baslik = ref.partition("#")
    if not kare or not dosya or not baslik:
        raise DenetimHata(f"blok başvurusu dosya.md#Başlık biçiminde değil: {ref}")
    return dosya, baslik


def blok_metni(ref: str) -> str:
    """`dosya.md#Başlık` bloğunu başlığından bir sonraki eşit ya da üst düzey başlığa kadar aynen döndürür."""
    dosya, baslik = _blok_ayir(ref)
    if goreli_yol_hatasi(dosya) or not dosya.endswith(".md"):
        raise DenetimHata(f"geçersiz rehber dosyası: {dosya}")
    p = rehber_dizini() / dosya
    if not p.is_file():
        raise DenetimHata(f"rehber dosyası yok: {dosya}")
    satirlar = p.read_text(encoding="utf-8").splitlines()
    for i, s in enumerate(satirlar):
        m = re.match(r"^(#{2,4}) (.+?)\s*$", s)
        if m and m.group(2) == baslik:
            duzey = len(m.group(1))
            son = len(satirlar)
            for j in range(i + 1, len(satirlar)):
                m2 = re.match(r"^(#{1,4}) ", satirlar[j])
                if m2 and len(m2.group(1)) <= duzey:
                    son = j
                    break
            return "\n".join(satirlar[i:son]).rstrip() + "\n"
    raise DenetimHata(f"blok bulunamadı: {ref}")


def cekirdek_siniflar() -> list[str]:
    metin = (rehber_dizini() / "saldiri-siniflari.md").read_text(encoding="utf-8")
    return re.findall(r"^### (.+?)\s*$", metin, re.M)


def alan_bloklari(alan: str) -> list[str]:
    return [f"{alan}#{b}" for b in ALAN_BLOKLARI]


# --- kayıt doğrulama ---------------------------------------------------------------------------------------------

def _metin_alani(k: dict, ad: str, hatalar: list, on: str):
    if not _gorunur(k.get(ad)):
        hatalar.append(f"{on}: `{ad}` boş olmayan metin olmalı")


def _iz_kanit(k: dict, hedef: _Hedef, hatalar: list, on: str):
    for alan, iz_mi in (("iz", True), ("kanit", False)):
        liste = k.get(alan)
        if not isinstance(liste, list) or not liste:
            hatalar.append(f"{on}: `{alan}` en az bir öğeli dizi olmalı")
            continue
        gorulen = set()
        for i, o in enumerate(liste):
            yer = f"{on}.{alan}[{i}]"
            if not isinstance(o, dict):
                hatalar.append(f"{yer}: nesne olmalı")
                continue
            izinli = {"tur", "dosya", "satir", "kapsam", "aciklama"} if iz_mi else {"dosya", "satir", "aciklama"}
            fazla = set(o) - izinli
            eksik = izinli - set(o)
            if fazla:
                hatalar.append(f"{yer}: fazladan alan {sorted(fazla)}")
            if eksik:
                hatalar.append(f"{yer}: eksik alan {sorted(eksik)}")
            anahtar = json.dumps(o, sort_keys=True, ensure_ascii=False)
            if anahtar in gorulen:
                hatalar.append(f"{yer}: yinelenen öğe")
            gorulen.add(anahtar)
            if iz_mi and o.get("tur") not in IZ_TURLERI:
                hatalar.append(f"{yer}: `tur` {'|'.join(IZ_TURLERI)} olmalı")
            for m in (("kapsam", "aciklama") if iz_mi else ("aciklama",)):
                if not _gorunur(o.get(m)):
                    hatalar.append(f"{yer}: `{m}` boş olmamalı")
            dosya, satir = o.get("dosya"), o.get("satir")
            h = hedef.yol(dosya) if isinstance(dosya, str) else "dosya dize değil"
            if h:
                hatalar.append(f"{yer}: {h}")
            elif not isinstance(satir, int) or isinstance(satir, bool) or satir < 1:
                hatalar.append(f"{yer}: `satir` pozitif tamsayı olmalı")
            else:
                n = hedef.satir_sayisi(dosya)
                if n is not None and satir > n:
                    hatalar.append(f"{yer}: satır {satir} dosyada yok ({dosya}: {n} satır)")
        if iz_mi and isinstance(liste, list) and all(isinstance(o, dict) for o in liste) and liste:
            turler = [o.get("tur") for o in liste]
            if len(turler) == 1:
                if turler[0] not in ("giris", "hedef"):
                    hatalar.append(f"{on}.iz: tek adımlı iz `giris` ya da `hedef` olmalı")
            elif turler[0] != "giris" or turler[-1] != "hedef" or any(t != "yayilim" for t in turler[1:-1]):
                hatalar.append(f"{on}.iz: `giris` ile başlamalı, `hedef` ile bitmeli, aradakiler `yayilim` olmalı")


def _sinir(k: dict, hatalar: list, on: str):
    s = k.get("sinir")
    if not isinstance(s, dict):
        hatalar.append(f"{on}: `sinir` nesnesi gerekli ({', '.join(SINIR_ALANLARI)})")
        return
    fazla = set(s) - set(SINIR_ALANLARI)
    if fazla:
        hatalar.append(f"{on}.sinir: fazladan alan {sorted(fazla)}")
    for a in SINIR_ALANLARI:
        if not _gorunur(s.get(a)):
            hatalar.append(f"{on}.sinir: `{a}` boş olmamalı")


def _puan(o, ad: str, izinli, hatalar: list, on: str):
    if not isinstance(o, dict) or set(o) != {"puan", "gerekce"} or o.get("puan") not in izinli \
            or not _gorunur(o.get("gerekce")):
        hatalar.append(f"{on}: `{ad}` = {{puan: {'|'.join(izinli)}, gerekce}} olmalı")


def kayit_dogrula(k, hedef: _Hedef, d: Path | None = None, onerilen: bool = False, on: str = "kayit") -> list[str]:
    hatalar: list[str] = []
    if not isinstance(k, dict):
        return [f"{on}: nesne olmalı"]
    k = dict(k)
    if onerilen:
        if "karar" in k:
            hatalar.append(f"{on}: avcı adayı `karar` değil `onerilen_karar` taşır")
        karar = k.pop("onerilen_karar", None)
        if karar not in ("dogrulandi", "dogrulama-gerekli"):
            return hatalar + [f"{on}: `onerilen_karar` dogrulandi|dogrulama-gerekli olmalı"]
        k["karar"] = karar
    karar = k.get("karar")
    if karar not in KARARLAR:
        return hatalar + [f"{on}: `karar` {'|'.join(KARARLAR)} olmalı"]
    fp = k.get("parmak_izi")
    if not isinstance(fp, str) or not PARMAK_IZI.match(fp):
        hatalar.append(f"{on}: `parmak_izi` ^[A-Za-z0-9][A-Za-z0-9._:/@+-]*$ olmalı")
    else:
        on = f"{on}[{fp}]"
    gerekli = ALANLAR[karar]
    izinli = gerekli | SECIMLI.get(karar, set()) | META
    eksik = gerekli - set(k)
    fazla = set(k) - izinli
    if eksik:
        hatalar.append(f"{on}: {karar} için eksik alan {sorted(eksik)}")
    if fazla:
        hatalar.append(f"{on}: {karar} için izinsiz alan {sorted(fazla)}")
    for a in ("baslik", "aciklama"):
        _metin_alani(k, a, hatalar, on)
    _iz_kanit(k, hedef, hatalar, on)
    if karar == "dogrulandi":
        for a in ("kok_neden", "beklenen_davranis"):
            _metin_alani(k, a, hatalar, on)
        _sinir(k, hatalar, on)
        kos = k.get("kosullar")
        if not isinstance(kos, list):
            hatalar.append(f"{on}: `kosullar` dizi olmalı")
        else:
            for i, c in enumerate(kos):
                if not isinstance(c, dict) or set(c) != {"tur", "aciklama"} or c.get("tur") not in KOSUL_TURLERI \
                        or not _gorunur(c.get("aciklama")):
                    hatalar.append(f"{on}.kosullar[{i}]: {{tur: {'|'.join(KOSUL_TURLERI)}, aciklama}} olmalı")
        y = k.get("yurutme")
        if not isinstance(y, dict):
            hatalar.append(f"{on}: `yurutme` nesnesi gerekli")
        else:
            fazla = set(y) - {"saldirgan_bakisi", "girdiler", "adimlar", "gozlenen_sonuc", "kanit_dosyasi"}
            if fazla:
                hatalar.append(f"{on}.yurutme: fazladan alan {sorted(fazla)}")
            for a in ("saldirgan_bakisi", "gozlenen_sonuc"):
                if not _gorunur(y.get(a)):
                    hatalar.append(f"{on}.yurutme: `{a}` boş olmamalı")
            for a in ("girdiler", "adimlar"):
                v = y.get(a)
                if not isinstance(v, list) or not v or not all(isinstance(x, str) for x in v):
                    hatalar.append(f"{on}.yurutme: `{a}` en az bir öğeli metin dizisi olmalı")
                elif a == "adimlar" and not all(_gorunur(x) for x in v):
                    hatalar.append(f"{on}.yurutme: `adimlar` öğeleri boş olmamalı")
                elif len(set(v)) != len(v) and a == "girdiler":
                    hatalar.append(f"{on}.yurutme: `girdiler` yinelenmemeli")
            if "kanit_dosyasi" in y and d is not None:
                h = _kanit_yolu_hatasi(d, y["kanit_dosyasi"], None)
                if h:
                    hatalar.append(f"{on}.yurutme: {h}")
        dz = k.get("duzeltme")
        if not isinstance(dz, dict) or not _gorunur(dz.get("strateji")):
            hatalar.append(f"{on}: `duzeltme.strateji` gerekli")
        else:
            fazla = set(dz) - {"strateji", "kod_degisiklikleri", "regresyon_testi"}
            if fazla:
                hatalar.append(f"{on}.duzeltme: fazladan alan {sorted(fazla)}")
            for i, c in enumerate(dz.get("kod_degisiklikleri") or []):
                if not isinstance(c, dict) or set(c) != {"dosya", "duzeltilmis_kod"} or goreli_yol_hatasi(
                        c.get("dosya")) or not isinstance(c.get("duzeltilmis_kod"), str):
                    hatalar.append(f"{on}.duzeltme.kod_degisiklikleri[{i}]: {{dosya (göreli), duzeltilmis_kod}}")
        cd = k.get("ciddiyet")
        if not isinstance(cd, dict) or set(cd) != {"olasilik", "etki", "genel"}:
            hatalar.append(f"{on}: `ciddiyet` = {{olasilik, etki, genel}} olmalı")
        else:
            _puan(cd.get("olasilik"), "olasilik", PUANLAR, hatalar, on + ".ciddiyet")
            _puan(cd.get("etki"), "etki", PUANLAR, hatalar, on + ".ciddiyet")
            if cd.get("genel") not in PUANLAR:
                hatalar.append(f"{on}.ciddiyet: `genel` {'|'.join(PUANLAR)} olmalı")
            elif isinstance(cd.get("etki"), dict) and cd["etki"].get("puan") in PUANLAR and \
                    PUANLAR.index(cd["genel"]) > PUANLAR.index(cd["etki"]["puan"]):
                hatalar.append(f"{on}.ciddiyet: genel ciddiyet gösterilen etkiyi aşamaz")
        _puan(k.get("guven"), "guven", GUVEN, hatalar, on)
    elif karar == "dogrulama-gerekli":
        _metin_alani(k, "iddia_edilen_kok_neden", hatalar, on)
        _sinir(k, hatalar, on)
        e = k.get("engeller")
        if not isinstance(e, list) or not e or not all(_gorunur(x) for x in e) or len(set(e)) != len(e):
            hatalar.append(f"{on}: `engeller` en az bir öğeli, yinelenmeyen metin dizisi olmalı")
        p = k.get("dogrulama_plani")
        if not isinstance(p, dict) or not set(p) <= {"yerel", "dagitim"} or \
                not any(_gorunur(p.get(a)) for a in ("yerel", "dagitim")) or \
                any(not _gorunur(v) for v in p.values()):
            hatalar.append(f"{on}: `dogrulama_plani` en az bir dolu `yerel` ya da `dagitim` içermeli")
    else:
        _metin_alani(k, "iddia_edilen_kok_neden", hatalar, on)
        _metin_alani(k, "gerekce", hatalar, on)
        if "sinir" in k:
            _sinir(k, hatalar, on)
    return hatalar


def kaynak_ozetleri(hedef: Path, kayit: dict) -> dict:
    yollar = sorted({o["dosya"] for alan in ("iz", "kanit") for o in kayit.get(alan, []) if isinstance(o, dict)
                     and isinstance(o.get("dosya"), str)})
    return {y: kesif.ozet(hedef, y) for y in yollar}


def _esasli_degisim(eski: dict, yeni: dict) -> bool:
    if eski.get("karar") != yeni.get("karar"):
        return True
    for a in ("kok_neden", "iddia_edilen_kok_neden", "iz", "ciddiyet", "sinir"):
        if eski.get(a) != yeni.get(a):
            return True
    ey, yy = eski.get("yurutme") or {}, yeni.get("yurutme") or {}
    return ey.get("girdiler") != yy.get("girdiler") or ey.get("gozlenen_sonuc") != yy.get("gozlenen_sonuc")


# --- koşu dosyaları ----------------------------------------------------------------------------------------------

class Denetim:
    def __init__(self, dizin: Path):
        self.d = Path(dizin)
        self.bilgi = ayar.json_oku(self.d / "kosu.json", {}) or {}
        if self.bilgi.get("tur") != "denetim":
            raise DenetimHata(f"denetim koşusu değil: {self.d.name}")
        self.ek = self.bilgi.setdefault("ek", {})
        self.hedef = Path(self.bilgi["hedef"])
        self.defter: list[dict] = ayar.json_oku(self.d / "kapsama.json", []) or []
        self.adaylar: dict = ayar.json_oku(self.d / "adaylar.json", {}) or {}
        self.kayitlar: dict = {k["parmak_izi"]: k for k in (ayar.json_oku(self.d / "kayitlar.json", []) or [])}
        self.onceki: dict = ayar.json_oku(self.d / "onceki.json", {}) or {}

    # kalıcılık
    def kaydet(self):
        self.defter.sort(key=lambda u: u["kapsama_id"])
        ayar.json_yaz(self.d / "kapsama.json", self.defter)
        ayar.json_yaz(self.d / "adaylar.json", dict(sorted(self.adaylar.items())))
        ayar.json_yaz(self.d / "kayitlar.json", [self.kayitlar[k] for k in sorted(self.kayitlar)])
        ayar.json_yaz(self.d / "onceki.json", self.onceki)
        self.bulgular_yaz()
        ayar.json_yaz(self.d / "kosu.json", {k: v for k, v in self.bilgi.items() if k != "dizin"})

    def olay(self, tur: str, **veri):
        self.ek["olay_sayaci"] = self.ek.get("olay_sayaci", 0) + 1
        satir = json.dumps({"no": self.ek["olay_sayaci"], "zaman": _simdi(), "tur": tur, **veri}, ensure_ascii=False)
        with open(self.d / "olaylar.jsonl", "a", encoding="utf-8") as f:
            f.write(satir + "\n")
        return self.ek["olay_sayaci"]

    @property
    def profil(self) -> str:
        return self.ek.get("profil", "standart")

    def birim(self, anahtar: str) -> dict:
        tam = [u for u in self.defter if u["kapsama_id"] == anahtar or u["kisa"].lower() == anahtar.lower()]
        if not tam:
            tam = [u for u in self.defter if u["kapsama_id"].startswith(anahtar)]
        if len(tam) != 1:
            raise DenetimHata(f"birim bulunamadı ya da belirsiz: {anahtar} ({len(tam)} eşleşme)")
        return tam[0]

    def kullanilan_ajanlar(self) -> set[str]:
        s: set[str] = set()
        for u in self.defter:
            if u.get("ajan"):
                s.add(u["ajan"])
            for c in u.get("kontroller", []):
                s.add(c.get("ajan"))
            for dn in u.get("denemeler", []):
                if dn.get("ajan"):
                    s.add(dn["ajan"])
        for a in self.adaylar.values():
            for alan in ("avcilar", "dogrulayicilar", "son_dogrulayicilar", "degistirenler"):
                s.update(a.get(alan, []))
        s.update(e["ajan"] for e in self.ek.get("elestirmenler", []))
        s.discard(None)
        return s

    def avcilar(self) -> set[str]:
        s: set[str] = set()
        for u in self.defter:
            for kaynak in [u, *u.get("denemeler", [])]:
                if kaynak.get("ajan") and kaynak.get("rol", "avci") == "avci":
                    s.add(kaynak["ajan"])
        for a in self.adaylar.values():
            s.update(a.get("avcilar", []))
        return s

    # bulgular.json köprüsü: son onaylı doğrulanmış kayıtlar ortak bulgu biçiminde
    def bulgular_yaz(self):
        liste = []
        for fp, k in sorted(self.kayitlar.items()):
            a = self.adaylar.get(fp, {})
            if k.get("karar") != "dogrulandi" or a.get("durum") != "son_onayli":
                continue
            hedef_iz = k["iz"][-1]
            b = bulgu.yeni("denetim", "denetim", k["ciddiyet"]["genel"], k["baslik"],
                           f"{hedef_iz['dosya']}:{hedef_iz['satir']}", str(self.hedef), kural=fp,
                           aciklama=k["aciklama"], kanit=k["yurutme"]["gozlenen_sonuc"],
                           oneri=k["duzeltme"]["strateji"], kaynak=[f"denetim:{fp}"])
            liste.append(b)
        liste = bulgu.tekillestir(liste)
        ayar.json_yaz(self.d / "bulgular.json", liste)
        ozet = {c: 0 for c in bulgu.CIDDIYETLER}
        kosu.durum_uygula(liste)
        for b in liste:
            if b["durum"] == "acik":
                ozet[b["ciddiyet"]] += 1
        self.bilgi["acik_ozet"] = ozet
        self.bilgi["bulgu_sayisi"] = len(liste)

    # birim ekleme
    def birim_yap(self, spec: dict, dalga: int, onceki_durum: str, kaynak: str) -> dict:
        for a in ("yuzey", "sinir", "alt_sistem", "saldiri_sinifi"):
            if not _gorunur(spec.get(a)):
                raise DenetimHata(f"birim: `{a}` boş olmamalı")
        kanonik = dict(spec.get("kanonik") or {})
        for a in ("yuzey", "sinir", "alt_sistem", "saldiri_sinifi"):
            kanonik.setdefault(a, spec[a])
        if spec.get("yasam_dongusu"):
            kanonik.setdefault("yasam_dongusu", spec["yasam_dongusu"])
        kid = kapsama_id(kanonik)
        bloklar = list(spec.get("rehber_bloklari") or [])
        for b in bloklar + [h.get("blok") for h in spec.get("haric_bloklar") or []]:
            blok_metni(b)  # yoksa DenetimHata
        for h in spec.get("haric_bloklar") or []:
            if not _gorunur(h.get("neden")):
                raise DenetimHata(f"hariç blok gerekçesiz: {h.get('blok')}")
        for y in spec.get("baslangic_yollari") or []:
            h = goreli_yol_hatasi(y) if y != "." else None
            if h:
                raise DenetimHata(f"birim başlangıç yolu: {h}")
        u = {"kapsama_id": kid, "kisa": kisa_id(kid), "kanonik": kanonik,
             "yuzey": spec["yuzey"], "sinir": spec["sinir"], "alt_sistem": spec["alt_sistem"],
             "saldiri_sinifi": spec["saldiri_sinifi"], "baslangic_yollari": list(spec.get("baslangic_yollari") or []),
             "rehber_bloklari": bloklar, "haric_bloklar": list(spec.get("haric_bloklar") or []),
             "onceki_durum": onceki_durum, "denemeler": [], "dalga": dalga, "durum": "planli", "ajan": None,
             "incelenen_yollar": [], "kontroller": [], "sonuc_parmak_izleri": [], "cozulemeyen": [],
             "kaynak": kaynak}
        if spec.get("yasam_dongusu"):
            u["yasam_dongusu"] = spec["yasam_dongusu"]
        if spec.get("bagli_parmak_izi"):
            u["bagli_parmak_izi"] = spec["bagli_parmak_izi"]
        return u

    def birim_ekle(self, u: dict) -> bool:
        """Yeni birimse ekler (True); aynı kimlik aynı anlamla varsa atlar (False); çakışmada hata."""
        for v in self.defter:
            if v["kapsama_id"] == u["kapsama_id"]:
                anlam = ("kanonik", "yuzey", "sinir", "alt_sistem", "saldiri_sinifi")
                if any(v.get(a) != u.get(a) for a in anlam):
                    raise DenetimHata(f"kanonik kimlik çakışması: {u['kapsama_id']}")
                return False
        if len(self.defter) >= AZAMI_BIRIM:
            raise DenetimHata("birim sınırı aşıldı")
        self.defter.append(u)
        self.defter.sort(key=lambda x: x["kapsama_id"])
        return True

    def kapsamda_mi(self, yollar: list[str]) -> bool:
        kapsam = self.ek.get("kapsam_yollari") or []
        if not kapsam:
            return True
        onekler = [k.strip("/") for k in kapsam]
        return any(y == o or y.startswith(o + "/") for y in yollar for o in onekler) if yollar else False


# --- koşu bulma ------------------------------------------------------------------------------------------------

def denetimler(hedef: Path | None = None) -> list[Path]:
    sonuc = []
    for p in kosu.kosular():
        b = ayar.json_oku(p / "kosu.json", {}) or {}
        if b.get("tur") == "denetim" and (hedef is None or b.get("hedef") == str(hedef)):
            sonuc.append(p)
    return sonuc


def ac(ad: str | None) -> Denetim:
    if ad:
        p = kosu.kosu_bul(ad)
        if p is None:
            raise DenetimHata(f"denetim bulunamadı: {ad}")
        return Denetim(p)
    liste = denetimler()
    if not liste:
        raise DenetimHata("denetim yok: guvenlik denetim baslat <dizin>")
    return Denetim(liste[0])


def json_girdi(yol: str):
    import sys
    if yol == "-":
        metin = sys.stdin.read()
    else:
        p = Path(yol)
        if p.stat().st_size > AZAMI_BAYT:
            raise DenetimHata(f"girdi 5 MiB'tan büyük: {yol}")
        metin = p.read_text(encoding="utf-8")
    metin = metin.strip()
    # Ajan JSON'u kod çitiyle döndürdüyse yalnız çiti soy (düzyazı sarmalı reddedilir).
    m = re.fullmatch(r"```(?:json)?\s*\n(.*)\n```", metin, re.S)
    if m:
        metin = m.group(1)
    try:
        return json.loads(metin)
    except ValueError as e:
        raise DenetimHata(f"JSON çözülemedi ({yol}): {e}; düzyazıyla sarılmış sonuç kabul edilmez") from None


# --- başlat ----------------------------------------------------------------------------------------------------

def _tohum(dn: Denetim, k: dict) -> list[dict]:
    profil = dn.profil
    siniflar = cekirdek_siniflar()
    birimler = []
    alt_liste = [a for a in k["alt_sistemler"] if a["kod_dosyasi"] > 0 or a["dosya"] > 0]
    asil = [a["yol"] for a in alt_liste if not a["test_ya_da_belge"] and a["kod_dosyasi"] > 0]
    if not asil and alt_liste:
        asil = [a["yol"] for a in alt_liste if not a["test_ya_da_belge"]] or ["."]
    hedefler = [HIZLI_ALT] if profil == "hizli" else (asil or ["."])
    for alt in hedefler:
        yollar = (asil or ["."]) if alt == HIZLI_ALT else [alt]
        for s in siniflar:
            blok = f"saldiri-siniflari.md#{s}"
            birimler.append(dn.birim_yap({"yuzey": TOHUM_YUZEY, "sinir": TOHUM_SINIR, "alt_sistem": alt,
                                          "saldiri_sinifi": blok, "baslangic_yollari": yollar,
                                          "rehber_bloklari": [blok]}, 1, "yok", "tohum"))
        for alan in k["alan_ekleri"]:
            ilgili = alan["alt_sistemler"] if alt == HIZLI_ALT else [a for a in alan["alt_sistemler"] if a == alt]
            if not ilgili:
                continue
            birimler.append(dn.birim_yap({"yuzey": TOHUM_YUZEY, "sinir": TOHUM_SINIR, "alt_sistem": alt,
                                          "saldiri_sinifi": alan["alan"],
                                          "baslangic_yollari": alan["ornek_yollar"][:5] or yollar,
                                          "rehber_bloklari": alan_bloklari(alan["alan"])}, 1, "yok", "tohum"))
    if profil != "hizli":
        for a in alt_liste:
            if a["yol"] in asil:
                continue
            u = dn.birim_yap({"yuzey": TOHUM_YUZEY, "sinir": TOHUM_SINIR, "alt_sistem": a["yol"],
                              "saldiri_sinifi": "tum-siniflar", "baslangic_yollari": [a["yol"]]}, 1, "yok", "tohum")
            u["durum"] = "kapsam_disi"
            u["cozulemeyen"] = ["test, belge ya da kod dışı alt sistem (tohum dışı); gerekiyorsa birim-ekle"]
            birimler.append(u)
    return birimler


def _onceki_tasi(dn: Denetim, onceki: Denetim):
    hedef = dn.hedef
    tasinan = {"denetim": onceki.d.name, "kaynak_ref": onceki.ek.get("kaynak", {}).get("ref"),
               "ayni_kaynak_dogrulandi": [], "yeniden_dogrulanacak": [], "tasinan_dogrulama_gerekli": [],
               "reddedilen_ayni": [], "cozulen": [], "birimler": {}}
    for u in onceki.defter:
        ozetler = u.get("kaynak_ozetleri") or {}
        ayni = bool(ozetler) and all(kesif.ozet(hedef, y) == h for y, h in ozetler.items())
        durum = u.get("durum")
        if durum == "kapsandi":
            od = "onceki_kapsandi_ayni_kaynak" if ayni else "onceki_kapsandi_kaynak_degisti"
        elif durum in ("ertelendi", "engellendi", "kapsam_disi", "aday"):
            od = f"onceki_{durum}"
        elif durum == "uygulanamaz":
            od = "onceki_uygulanamaz"
        else:
            od = "onceki_tamamlanmadi"
        tasinan["birimler"][u["kapsama_id"]] = od
        mevcut = next((v for v in dn.defter if v["kapsama_id"] == u["kapsama_id"]), None)
        if mevcut is None:
            if u.get("bagli_parmak_izi"):
                continue
            yeni = dn.birim_yap({a: u[a] for a in ("yuzey", "sinir", "alt_sistem", "saldiri_sinifi",
                                                     "baslangic_yollari", "rehber_bloklari", "haric_bloklar")
                                 if a in u} | {"kanonik": u["kanonik"], "yasam_dongusu": u.get("yasam_dongusu")},
                                1, od, "onceki")
            mevcut = yeni
            dn.birim_ekle(yeni)
        mevcut["onceki_durum"] = od
        if durum == "uygulanamaz" and mevcut["durum"] == "planli":
            mevcut["durum"] = "uygulanamaz"
            mevcut["cozulemeyen"] = [f"önceki denetimden ({onceki.d.name}): " + "; ".join(u.get("cozulemeyen") or [])]
        if not dn.kapsamda_mi(mevcut.get("baslangic_yollari") or []) and mevcut["durum"] == "planli":
            mevcut["durum"] = "kapsam_disi"
            mevcut["cozulemeyen"] = ["kapsamlı koşu: yol kapsam dışında"]
    # Önceki koşunun karara bağlanmış kayıtları + oraya taşınmış ama karara bağlanmamış adaylar ve reddedilenler
    # (araya yarım kalmış bir koşu girince zincir kopmasın).
    kayitlar = dict(onceki.kayitlar)
    for fp, a in onceki.adaylar.items():
        if a.get("tasindi") and fp not in kayitlar and a.get("kaynak_ozetleri"):
            k = {x: v for x, v in a["onerilen"].items() if x != "onerilen_karar"}
            k["karar"], k["kaynak_ozetleri"] = a["onerilen"]["onerilen_karar"], a["kaynak_ozetleri"]
            kayitlar[fp] = k
    for r in onceki.onceki.get("reddedilen_ayni", []):
        if r["parmak_izi"] not in kayitlar and r.get("kaynak_ozetleri"):
            kayitlar[r["parmak_izi"]] = {"karar": "reddedildi", "parmak_izi": r["parmak_izi"],
                                         "baslik": r.get("baslik"), "gerekce": r.get("gerekce"),
                                         "kaynak_ozetleri": r["kaynak_ozetleri"]}
    for fp, k in sorted(kayitlar.items()):
        ozetler = k.get("kaynak_ozetleri") or {}
        ayni = bool(ozetler) and all(kesif.ozet(hedef, y) == h for y, h in ozetler.items())
        karar = k.get("karar")
        if karar == "reddedildi":
            if ayni:
                tasinan["reddedilen_ayni"].append({"parmak_izi": fp, "baslik": k.get("baslik"),
                                                   "gerekce": k.get("gerekce"), "kaynak_ozetleri": ozetler})
            continue
        ilk = k["iz"][0]["dosya"] if k.get("iz") else "."
        alt = HIZLI_ALT if dn.profil == "hizli" else kesif.alt_sistem(ilk)
        if ayni:
            od = "onceki_dogrulandi_ayni_kaynak" if karar == "dogrulandi" else "onceki_dogrulama_gerekli"
            u = dn.birim_yap({"yuzey": "onceki-kayit", "sinir": fp, "alt_sistem": alt,
                              "saldiri_sinifi": "yeniden-dogrulama", "baslangic_yollari": sorted(ozetler),
                              "bagli_parmak_izi": fp}, 1, od, "onceki")
            dn.birim_ekle(u)
            onerilen = {a: v for a, v in k.items() if a not in META and a != "karar"}
            onerilen["onerilen_karar"] = karar
            dn.adaylar[fp] = {"parmak_izi": fp, "onerilen": onerilen, "avcilar": [], "birimler": [u["kapsama_id"]],
                              "durum": "bekliyor", "dogrulayicilar": [], "son_dogrulayicilar": [],
                              "degistirenler": [], "tasindi": True, "esasli_bekleyen": False,
                              "kaynak_ozetleri": ozetler}
            (tasinan["ayni_kaynak_dogrulandi"] if karar == "dogrulandi"
             else tasinan["tasinan_dogrulama_gerekli"]).append(fp)
        else:
            od = "onceki_dogrulandi_kaynak_degisti" if karar == "dogrulandi" else "onceki_dogrulama_gerekli_degisti"
            u = dn.birim_yap({"yuzey": "onceki-kayit", "sinir": fp, "alt_sistem": alt,
                              "saldiri_sinifi": "yeniden-av", "baslangic_yollari": sorted(ozetler) or [ilk],
                              "rehber_bloklari": []}, 1, od, "onceki")
            dn.birim_ekle(u)
            tasinan["yeniden_dogrulanacak"].append({"parmak_izi": fp, "baslik": k.get("baslik"),
                                                    "kok_neden": k.get("kok_neden") or k.get("iddia_edilen_kok_neden")})
    dn.onceki = tasinan


MIMARI_SABLON = """# Mimari özeti — {ad}

> Ana ajan doldurur (≤ ~1000 sözcük); istemlere olduğu gibi girer. Yalnız kaynağa dayalı olgular, depo göreli yollar.

## Ürün, aktörler, korunan kaynaklar

## Yığın ve dağıtım yolları (yerel derleme/test sınırları)

## Giriş yüzeyleri ve önemli kaynak → hedef yolları

## Güven sınırları ve her birindeki en güçlü görünür denetim

## Başlangıç yolları

## Önceki kapsama boşlukları ve yeniden doğrulama hedefleri

## Alan eki seçimi (gerekçesiyle)

---
Keşif özeti (otomatik): diller {diller}; alt sistemler {alt}; yüzey ipuçları {yuzey}; önerilen alan ekleri {alanlar}.
"""


def baslat(dizin: str, profil: str = "standart", yollar: list[str] | None = None, butce: int | None = None,
           komut: list[str] | None = None) -> Denetim:
    if profil not in PROFILLER:
        raise DenetimHata(f"profil {'|'.join(PROFILLER)} olmalı")
    hedef = Path(dizin).expanduser().resolve()
    if not hedef.is_dir():
        raise DenetimHata(f"dizin değil: {dizin}")
    for y in yollar or []:
        h = goreli_yol_hatasi(y.strip("/"))
        if h or not (hedef / y).exists():
            raise DenetimHata(f"kapsam yolu geçersiz ya da yok: {y}")
    if butce is not None and butce < 1:
        raise DenetimHata("bütçe pozitif olmalı")
    k = kesif.kesfet(hedef, yollar)
    k_obj = kosu.Kosu("denetim", str(hedef), komut or ["denetim", "baslat", str(hedef)])
    d = k_obj.dizin
    (d / "ham").rmdir()
    onceki_liste = [p for p in denetimler(hedef) if p != d]
    bilgi = {"ad": k_obj.ad, "tur": "denetim", "hedef": str(hedef), "komut": k_obj.komut, "surum": SURUM,
             "baslangic": _simdi(), "sure": 0, "adimlar": [], "atlananlar": [], "hatalar": [],
             "acik_ozet": {c: 0 for c in bulgu.CIDDIYETLER}, "bulgu_sayisi": 0,
             "ek": {"profil": profil, "kapsam_yollari": yollar or [], "butce": butce, "kaynak": k["kaynak"],
                    "yurutme_politikasi": "kum-icinde-kaynak-ve-yerel", "onceki_denetimler":
                        [p.name for p in onceki_liste], "elestirmenler": [], "durum": "suruyor",
                    "olay_sayaci": 0, "son_isle": 0}}
    try:
        return _baslat_doldur(d, bilgi, k, onceki_liste, profil)
    except BaseException:
        import shutil
        shutil.rmtree(d, ignore_errors=True)
        raise


def _baslat_doldur(d: Path, bilgi: dict, k: dict, onceki_liste: list[Path], profil: str) -> Denetim:
    ayar.json_yaz(d / "kosu.json", bilgi)
    ayar.json_yaz(d / "kesif.json", k)
    for alt in ("istemler", "ajanlar"):
        ayar.dizin_hazirla(d / alt)
    dn = Denetim(d)
    for u in _tohum(dn, k):
        dn.birim_ekle(u)
    if onceki_liste:
        _onceki_tasi(dn, Denetim(onceki_liste[0]))
    ayar.metin_yaz(d / "mimari.md", MIMARI_SABLON.format(
        ad=dn.d.name, diller=", ".join(f"{a} {n}" for a, n in list(k["diller"].items())[:6]) or "-",
        alt=", ".join(a["yol"] for a in k["alt_sistemler"][:12]) or "-",
        yuzey=", ".join(k["yuzeyler"]) or "-", alanlar=", ".join(a["alan"] for a in k["alan_ekleri"]) or "-"))
    dn.olay("baslat", profil=profil, birim=len(dn.defter), onceki=[p.name for p in onceki_liste[:1]])
    hatalar = defter_dogrula(dn)
    if hatalar:
        raise DenetimHata("tohum defteri geçersiz", hatalar)
    dn.kaydet()
    return dn


# --- defter doğrulama ------------------------------------------------------------------------------------------

def defter_dogrula(dn: Denetim) -> list[str]:
    h: list[str] = []
    p = dn.d / "kapsama.json"
    if p.exists() and p.stat().st_size > AZAMI_BAYT:
        return ["kapsama.json 5 MiB'tan büyük"]
    if len(dn.defter) > AZAMI_BIRIM:
        return [f"birim sayısı {AZAMI_BIRIM}'den fazla"]
    gorulen = set()
    for u in dn.defter:
        on = f"birim {u.get('kisa', '?')}"
        try:
            kid = kapsama_id(u["kanonik"])
        except (DenetimHata, KeyError, TypeError) as e:
            h.append(f"{on}: kanonik başvuru geçersiz: {e}")
            continue
        if kid != u.get("kapsama_id"):
            h.append(f"{on}: kapsama_id kanonik başvurulardan türetilene eşit değil")
        if u.get("kisa") != kisa_id(kid):
            h.append(f"{on}: kısa kimlik uyuşmuyor")
        if kid in gorulen:
            h.append(f"{on}: yinelenen kapsama_id")
        gorulen.add(kid)
        h += _birim_durum_hatalari(dn, u, on)
        onceki_dalga = 0
        for i, dnm in enumerate(u.get("denemeler", [])):
            if dnm.get("durum") not in ("engellendi", "kapsandi", "aday"):
                h.append(f"{on}.denemeler[{i}]: yalnız engellendi/kapsandi/aday arşivlenir")
            if not isinstance(dnm.get("dalga"), int) or dnm["dalga"] <= onceki_dalga or dnm["dalga"] >= u["dalga"]:
                h.append(f"{on}.denemeler[{i}]: dalgalar artan ve güncel dalgadan küçük olmalı")
            else:
                onceki_dalga = dnm["dalga"]
            if not _gorunur(dnm.get("yeniden_atama_nedeni")):
                h.append(f"{on}.denemeler[{i}]: yeniden atama nedeni gerekli")
            h += _birim_durum_hatalari(dn, dnm, f"{on}.denemeler[{i}]")
        for b in u.get("rehber_bloklari", []) + [x.get("blok") for x in u.get("haric_bloklar", [])]:
            try:
                blok_metni(b)
            except DenetimHata as e:
                h.append(f"{on}: {e}")
        if len(h) >= AZAMI_HATA:
            break
    if [u["kapsama_id"] for u in dn.defter] != sorted(u["kapsama_id"] for u in dn.defter):
        h.append("defter kapsama_id sırasında değil")
    return h[:AZAMI_HATA]


def _birim_durum_hatalari(dn: Denetim, u: dict, on: str) -> list[str]:
    h = []
    durum = u.get("durum")
    if durum not in BIRIM_DURUMLARI:
        return [f"{on}: bilinmeyen durum {durum}"]
    ajan, yollar, kont = u.get("ajan"), u.get("incelenen_yollar") or [], u.get("kontroller") or []
    fps, coz = u.get("sonuc_parmak_izleri") or [], u.get("cozulemeyen") or []
    sahipsiz = durum in ("planli", "uygulanamaz", "kapsam_disi", "ertelendi")
    if sahipsiz and ajan is not None:
        h.append(f"{on}: {durum} biriminin sahibi olmamalı")
    if not sahipsiz and not (isinstance(ajan, str) and kum.ajan_gecerli(ajan)):
        h.append(f"{on}: {durum} birimi geçerli bir sahip ajan ister")
    if durum in ("planli", "inceleniyor") and (yollar or kont or fps or coz):
        h.append(f"{on}: {durum} biriminde kanıt ya da çözülemeyen olmamalı")
    if durum in ("uygulanamaz", "kapsam_disi", "ertelendi") and (yollar or kont or fps or not coz):
        h.append(f"{on}: {durum} birimi boş kanıt ve dolu neden ister")
    if durum in ("engellendi", "kapsandi", "aday") and (not yollar or not kont):
        h.append(f"{on}: {durum} birimi dolu incelenen_yollar ve kontroller ister")
    if durum == "engellendi" and (fps or not coz):
        h.append(f"{on}: engellendi birimi parmak izi taşımaz ve çözülemeyen ister")
    if durum == "kapsandi" and (fps or coz):
        h.append(f"{on}: kapsandi biriminde parmak izi ya da çözülemeyen olmamalı")
    if durum == "aday" and not fps:
        h.append(f"{on}: aday birimi parmak izi ister")
    for fp in fps:
        if fp not in dn.adaylar:
            h.append(f"{on}: bağlı parmak izi adaylarda yok: {fp}")
    birlesim = set()
    for i, c in enumerate(kont):
        if not isinstance(c, dict):
            h.append(f"{on}.kontroller[{i}]: nesne olmalı")
            continue
        if not kum.ajan_gecerli(c.get("ajan") or ""):
            h.append(f"{on}.kontroller[{i}]: geçersiz ajan")
        ky = c.get("incelenen_yollar") or []
        if not ky:
            h.append(f"{on}.kontroller[{i}]: incelenen_yollar boş")
        for y in ky:
            e = goreli_yol_hatasi(y) if y != "." else None
            if e:
                h.append(f"{on}.kontroller[{i}]: {e}")
        birlesim |= set(ky)
        if c.get("yontem") not in ("kaynak", "yerel"):
            h.append(f"{on}.kontroller[{i}]: yontem kaynak|yerel")
        elif c["yontem"] == "kaynak" and c.get("kanit") is not None:
            h.append(f"{on}.kontroller[{i}]: kaynak kontrolünde kanıt null olmalı")
        elif c["yontem"] == "yerel":
            e = _kanit_yolu_hatasi(dn.d, c.get("kanit"), c.get("ajan"))
            if e:
                h.append(f"{on}.kontroller[{i}]: {e}")
        for a in ("degismez", "sonuc"):
            if not _gorunur(c.get(a)):
                h.append(f"{on}.kontroller[{i}]: `{a}` boş olmamalı")
    if kont and set(yollar) != birlesim:
        h.append(f"{on}: incelenen_yollar kontrollerin yol birleşimine eşit değil")
    return h


def kayitlar_dogrula(dn: Denetim) -> list[str]:
    h: list[str] = []
    hedef = _Hedef(dn.hedef)
    if len(dn.kayitlar) > 1000:
        return ["1000'den fazla kayıt"]
    for fp, k in sorted(dn.kayitlar.items()):
        h += kayit_dogrula(k, hedef, dn.d)
        a = dn.adaylar.get(fp)
        if a is None:
            h.append(f"kayit[{fp}]: adaylarda karşılığı yok")
            continue
        ortak = set(a.get("avcilar", [])) & (set(a.get("dogrulayicilar", [])) | set(a.get("son_dogrulayicilar", [])))
        if ortak:
            h.append(f"kayit[{fp}]: avcı kendi adayını doğrulamış: {sorted(ortak)}")
        if set(a.get("dogrulayicilar", [])) & set(a.get("son_dogrulayicilar", [])) and dn.profil != "hizli":
            h.append(f"kayit[{fp}]: aday ve son doğrulama aynı ajanla yapılmış")
        if len(h) >= AZAMI_HATA:
            break
    return h[:AZAMI_HATA]


def dogrula(dn: Denetim) -> list[str]:
    return (defter_dogrula(dn) + kayitlar_dogrula(dn))[:AZAMI_HATA]


# --- birim işlemleri ---------------------------------------------------------------------------------------------

def birim_durum(dn: Denetim, anahtar: str, durum: str, neden: str) -> dict:
    u = dn.birim(anahtar)
    if durum not in ("uygulanamaz", "kapsam_disi", "ertelendi"):
        raise DenetimHata("elle yalnız uygulanamaz|kapsam_disi|ertelendi verilebilir")
    if u["durum"] != "planli":
        raise DenetimHata(f"yalnız planlı birim değiştirilebilir (şu an {u['durum']})")
    if not _gorunur(neden):
        raise DenetimHata("--neden gerekli (kaynağa dayalı gerekçe)")
    u["durum"], u["cozulemeyen"] = durum, [neden]
    dn.olay("birim", kisa=u["kisa"], durum=durum, neden=neden)
    dn.kaydet()
    return u


def birimleri_ekle(dn: Denetim, liste, kaynak: str = "elle") -> dict:
    if not isinstance(liste, list):
        raise DenetimHata("birim dosyası bir dizi olmalı")
    dalga = max([u["dalga"] for u in dn.defter] or [1])
    eklenen, var = [], []
    for spec in liste:
        if not isinstance(spec, dict):
            raise DenetimHata("her birim bir nesne olmalı")
        u = dn.birim_yap(spec, dalga, "yeni" if dn.onceki else "yok", kaynak)
        if not dn.kapsamda_mi(u["baslangic_yollari"]):
            u["durum"], u["cozulemeyen"] = "kapsam_disi", ["kapsamlı koşu: yol kapsam dışında"]
        (eklenen if dn.birim_ekle(u) else var).append(u["kisa"])
    hatalar = defter_dogrula(dn)
    if hatalar:
        raise DenetimHata("defter geçersiz", hatalar)
    dn.olay("birim-ekle", eklenen=eklenen, var=var)
    dn.kaydet()
    return {"eklenen": eklenen, "zaten_var": var}


def _rezerv(dn: Denetim) -> int:
    elestirmen = 1 if dn.profil == "hizli" else 2
    bekleyen = sum(1 for a in dn.adaylar.values() if a["durum"] in ("bekliyor", "karar_verildi"))
    dogrulama = max(1, bekleyen * (1 if dn.profil == "hizli" else 2))
    return elestirmen + dogrulama


def ata(dn: Denetim, ajan: str, anahtarlar: list[str], yeniden: bool = False) -> list[dict]:
    kum.ajan_dogrula(ajan)
    roller = {e["ajan"] for e in dn.ek.get("elestirmenler", [])}
    for a in dn.adaylar.values():
        roller.update(a.get("dogrulayicilar", []) + a.get("son_dogrulayicilar", []) + a.get("degistirenler", []))
    if ajan in roller:
        raise DenetimHata(f"{ajan} doğrulayıcı ya da eleştirmen olarak kullanıldı; avcı için taze kimlik ver")
    butce = dn.ek.get("butce")
    if butce and ajan not in dn.kullanilan_ajanlar():
        gerek = len(dn.kullanilan_ajanlar()) + 1 + _rezerv(dn)
        if gerek > butce:
            raise DenetimHata(f"bütçe kapısı: {len(dn.kullanilan_ajanlar())} kullanıldı + 1 avcı + {_rezerv(dn)} "
                              f"rezerv (eleştirmen ve doğrulama) > {butce}. Kapsamı daraltın, profili değiştirin ya da "
                              f"bütçeyi artırın; atanmayan birimler `birim --durum ertelendi` ile işaretlenmeli.")
    birimler = [dn.birim(a) for a in anahtarlar]
    for u in birimler:
        if u["durum"] == "planli" or (yeniden and u["durum"] == "inceleniyor"):
            continue
        raise DenetimHata(f"{u['kisa']}: atanamaz (durum {u['durum']}; yalnız planli, --yeniden ile inceleniyor)")
    for u in birimler:
        if ajan in {dnm.get("ajan") for dnm in u.get("denemeler", [])}:
            raise DenetimHata(f"{u['kisa']}: {ajan} bu birimde daha önce çalıştı; yeniden atama taze ajan ister")
        u["durum"], u["ajan"], u["rol"] = "inceleniyor", ajan, "avci"
    dn.olay("ata", ajan=ajan, birimler=[u["kisa"] for u in birimler])
    dn.kaydet()
    return birimler


# --- avcı sonucu -------------------------------------------------------------------------------------------------

def isle(dn: Denetim, veri) -> dict:
    hedef = _Hedef(dn.hedef)
    hatalar: list[str] = []
    if not isinstance(veri, dict):
        raise DenetimHata("avcı sonucu bir JSON nesnesi olmalı")
    fazla = set(veri) - {"ajan", "birimler", "adaylar", "sertlestirme", "kapsanmayan"}
    if fazla:
        hatalar.append(f"izinsiz üst alan {sorted(fazla)}")
    ajan = veri.get("ajan")
    if not kum.ajan_gecerli(ajan or ""):
        raise DenetimHata(f"geçersiz ajan: {ajan!r}")
    atanan = {u["kapsama_id"]: u for u in dn.defter if u["durum"] == "inceleniyor" and u.get("ajan") == ajan}
    if not atanan:
        raise DenetimHata(f"{ajan} için incelenen birim yok (önce `ata`)")
    sonuclar = veri.get("birimler")
    if not isinstance(sonuclar, list):
        raise DenetimHata("`birimler` dizi olmalı")
    gorulen = [s.get("kapsama_id") for s in sonuclar if isinstance(s, dict)]
    if sorted(gorulen) != sorted(atanan) or len(set(gorulen)) != len(gorulen):
        hatalar.append("atanan her kapsama_id `birimler` içinde tam bir kez olmalı "
                       f"(eksik {sorted(set(atanan) - set(gorulen))[:3]}, fazla {sorted(set(gorulen) - set(atanan))[:3]})")
    adaylar = veri.get("adaylar") or []
    if not isinstance(adaylar, list):
        hatalar.append("`adaylar` dizi olmalı")
        adaylar = []
    aday_fp = {}
    for i, a in enumerate(adaylar):
        hatalar += kayit_dogrula(a, hedef, dn.d, onerilen=True, on=f"adaylar[{i}]")
        if isinstance(a, dict) and isinstance(a.get("parmak_izi"), str):
            if a["parmak_izi"] in aday_fp:
                hatalar.append(f"adaylar[{i}]: yinelenen parmak izi (aynı kök neden tek aday)")
            aday_fp[a["parmak_izi"]] = a
            if a["parmak_izi"] in {r["parmak_izi"] for r in dn.onceki.get("reddedilen_ayni", [])}:
                hatalar.append(f"adaylar[{i}]: önceki koşuda reddedilmiş ve kaynağı değişmemiş iddia")
    baglanan = set()
    for s in sonuclar:
        if not isinstance(s, dict):
            hatalar.append("birim sonucu nesne olmalı")
            continue
        on = f"birim {atanan.get(s.get('kapsama_id'), {}).get('kisa', s.get('kapsama_id'))}"
        fazla = set(s) - {"kapsama_id", "sonuc", "incelenen_yollar", "kontroller", "aday_parmak_izleri", "cozulemeyen"}
        if fazla:
            hatalar.append(f"{on}: izinsiz alan {sorted(fazla)}")
        if s.get("sonuc") not in ("kapsandi", "aday", "engellendi"):
            hatalar.append(f"{on}: sonuc kapsandi|aday|engellendi olmalı")
            continue
        sahte = {"durum": s["sonuc"], "ajan": ajan, "incelenen_yollar": s.get("incelenen_yollar") or [],
                 "kontroller": s.get("kontroller") or [], "sonuc_parmak_izleri": s.get("aday_parmak_izleri") or [],
                 "cozulemeyen": s.get("cozulemeyen") or []}
        gecici = dict(dn.adaylar)
        for fp in sahte["sonuc_parmak_izleri"]:
            gecici.setdefault(fp, {})
        eski = dn.adaylar
        dn.adaylar = gecici
        try:
            hatalar += _birim_durum_hatalari(dn, sahte, on)
        finally:
            dn.adaylar = eski
        for y in sahte["incelenen_yollar"]:
            e = hedef.yol(y) if y != "." else None
            if e:
                hatalar.append(f"{on}: {e}")
        for fp in sahte["sonuc_parmak_izleri"]:
            if fp not in aday_fp and fp not in dn.adaylar:
                hatalar.append(f"{on}: parmak izi `adaylar` içinde yok: {fp}")
            baglanan.add(fp)
    for fp in aday_fp:
        if fp not in baglanan:
            hatalar.append(f"aday {fp}: hiçbir birim sonucuna bağlı değil")
    kapsanmayan = veri.get("kapsanmayan") or []
    yeni_birimler = []
    dalga = max([u["dalga"] for u in dn.defter] or [1]) + 1
    for i, k in enumerate(kapsanmayan if isinstance(kapsanmayan, list) else []):
        try:
            if not _gorunur((k or {}).get("neden")):
                raise DenetimHata("`neden` gerekli")
            spec = {a: k.get(a) for a in ("yuzey", "sinir", "alt_sistem", "saldiri_sinifi", "baslangic_yollari",
                                           "rehber_bloklari", "haric_bloklar") if k.get(a) is not None}
            u = dn.birim_yap(spec, dalga, "yeni" if dn.onceki else "yok", f"avci:{ajan}")
            u["neden"] = k["neden"]
            yeni_birimler.append(u)
        except (DenetimHata, AttributeError) as e:
            hatalar.append(f"kapsanmayan[{i}]: {e}")
    sert = veri.get("sertlestirme") or []
    if not isinstance(sert, list) or not all(_gorunur(x) for x in sert):
        hatalar.append("`sertlestirme` metin dizisi olmalı")
    if hatalar:
        dn.olay("isle-red", ajan=ajan, hata=len(hatalar))
        dn.kaydet()
        raise DenetimHata(f"avcı sonucu reddedildi ({len(hatalar)} hata); birimler `inceleniyor` kaldı — düzeltip "
                          f"yeniden verin ya da `ata --yeniden` ile taze ajana atayın", hatalar)
    # uygula
    for s in sonuclar:
        u = atanan[s["kapsama_id"]]
        u["durum"] = s["sonuc"]
        u["incelenen_yollar"] = sorted(set(s["incelenen_yollar"]))
        u["kontroller"] = s["kontroller"]
        u["sonuc_parmak_izleri"] = s.get("aday_parmak_izleri") or []
        u["cozulemeyen"] = s.get("cozulemeyen") or []
        u["kaynak_ozetleri"] = {y: kesif.ozet(dn.hedef, y) for y in u["incelenen_yollar"] if y != "."}
        if sert:
            u.setdefault("sertlestirme", [])
            u["sertlestirme"] += [x for x in sert if x not in u["sertlestirme"]]
    for fp, a in aday_fp.items():
        birimler = [s["kapsama_id"] for s in sonuclar if fp in (s.get("aday_parmak_izleri") or [])]
        mevcut = dn.adaylar.get(fp)
        if mevcut is None:
            dn.adaylar[fp] = {"parmak_izi": fp, "onerilen": a, "avcilar": [ajan], "birimler": birimler,
                              "durum": "bekliyor", "dogrulayicilar": [], "son_dogrulayicilar": [],
                              "degistirenler": [], "tasindi": False, "esasli_bekleyen": False}
        else:
            if ajan not in mevcut["avcilar"]:
                mevcut["avcilar"].append(ajan)
            mevcut["birimler"] = sorted(set(mevcut["birimler"]) | set(birimler))
            mevcut.setdefault("ek_oneriler", 0)
            mevcut["ek_oneriler"] += 1
    eklenen = [u["kisa"] for u in yeni_birimler if dn.birim_ekle(u)]
    sira = dn.olay("isle", ajan=ajan, birim=len(sonuclar), aday=sorted(aday_fp), yeni_birim=eklenen)
    dn.ek["son_isle"] = sira
    h = defter_dogrula(dn)
    if h:
        raise DenetimHata("işlem sonrası defter geçersiz (bildirin)", h)
    dn.kaydet()
    return {"ajan": ajan, "birimler": {atanan[s["kapsama_id"]]["kisa"]: s["sonuc"] for s in sonuclar},
            "adaylar": sorted(aday_fp), "yeni_birimler": eklenen}


# --- doğrulayıcı kararları -----------------------------------------------------------------------------------------

def _kontrol_ekle(dn: Denetim, fp: str, ajan: str, kayit: dict, asama: str):
    yollar = sorted({o["dosya"] for alan in ("iz", "kanit") for o in kayit.get(alan, [])})
    kanit = (kayit.get("yurutme") or {}).get("kanit_dosyasi")
    yerel = isinstance(kanit, str) and kanit.startswith(f"ajanlar/{ajan}/kanit/")
    kontrol = {"ajan": ajan, "incelenen_yollar": yollar, "degismez": f"{asama} doğrulama: {fp}",
               "yontem": "yerel" if yerel else "kaynak", "sonuc": f"karar {kayit['karar']}",
               "kanit": kanit if yerel else None}
    for u in dn.defter:
        if u["kapsama_id"] not in dn.adaylar[fp]["birimler"]:
            continue
        if u.get("bagli_parmak_izi") == fp and u["durum"] in ("planli", "inceleniyor"):
            u["durum"], u["ajan"], u["rol"] = "aday", ajan, "dogrulayici"
            u["sonuc_parmak_izleri"] = [fp]
        if u["durum"] in ("aday", "kapsandi", "engellendi"):
            u["kontroller"].append(kontrol)
            u["incelenen_yollar"] = sorted(set(u["incelenen_yollar"]) | set(yollar))


def karar(dn: Denetim, veri) -> dict:
    if not isinstance(veri, dict):
        raise DenetimHata("karar bir JSON nesnesi olmalı")
    ajan = veri.get("ajan")
    if not kum.ajan_gecerli(ajan or ""):
        raise DenetimHata(f"geçersiz ajan: {ajan!r}")
    k = veri.get("karar")
    hedef = _Hedef(dn.hedef)
    if k in KARARLAR:
        if set(veri) - {"ajan", "karar", "kayit"}:
            raise DenetimHata(f"izinsiz alan {sorted(set(veri) - {'ajan', 'karar', 'kayit'})}")
        kayit = veri.get("kayit")
        if not isinstance(kayit, dict):
            raise DenetimHata("`kayit` nesnesi gerekli")
        kayit = dict(kayit)
        kayit.setdefault("karar", k)
        if kayit["karar"] != k:
            raise DenetimHata("kayit.karar ile karar uyuşmuyor")
        fp = kayit.get("parmak_izi")
        a = dn.adaylar.get(fp)
        if a is None:
            raise DenetimHata(f"aday yok: {fp} (farklı kök neden: bu adayı reddedin, yenisini avcı birimi olarak ekleyin)")
        if a["durum"] != "bekliyor":
            raise DenetimHata(f"{fp}: aday doğrulaması zaten yapıldı (durum {a['durum']}); son doğrulama için "
                              f"karar onaylandi|degistir kullanın")
        if ajan in a["avcilar"]:
            raise DenetimHata(f"bağımsızlık: {ajan} bu adayı buldu, doğrulayamaz")
        if ajan in {e["ajan"] for e in dn.ek.get("elestirmenler", [])}:
            raise DenetimHata(f"bağımsızlık: {ajan} eleştirmen olarak kullanıldı; taze doğrulayıcı verin")
        h = kayit_dogrula(kayit, hedef, dn.d)
        if h:
            raise DenetimHata("doğrulayıcı kaydı geçersiz", h)
        kayit = {x: v for x, v in kayit.items() if x not in META}
        kayit["kaynak_ozetleri"] = kaynak_ozetleri(dn.hedef, kayit)
        a["dogrulayicilar"].append(ajan)
        a["durum"] = "reddedildi" if k == "reddedildi" else (
            "son_onayli" if dn.profil == "hizli" else "karar_verildi")
        dn.kayitlar[fp] = kayit
        _kontrol_ekle(dn, fp, ajan, kayit, "aday")
        dn.olay("karar", ajan=ajan, parmak_izi=fp, karar=k, asama="aday")
    elif k in ("onaylandi", "degistir"):
        fp = veri.get("parmak_izi")
        a = dn.adaylar.get(fp)
        if a is None or fp not in dn.kayitlar:
            raise DenetimHata(f"son doğrulanacak kayıt yok: {fp}")
        if a["durum"] != "karar_verildi":
            raise DenetimHata(f"{fp}: son doğrulama beklemiyor (durum {a['durum']})")
        onceki = set(a["avcilar"]) | set(a["dogrulayicilar"]) | set(a["son_dogrulayicilar"]) | set(a["degistirenler"])
        if ajan in onceki:
            raise DenetimHata(f"bağımsızlık: {ajan} bu kayıtta daha önce görev aldı; taze ajan gerekli")
        if k == "onaylandi":
            if set(veri) - {"ajan", "karar", "parmak_izi"}:
                raise DenetimHata("onaylandi yalnız ajan, karar, parmak_izi taşır")
            a["son_dogrulayicilar"].append(ajan)
            a["durum"], a["esasli_bekleyen"] = "son_onayli", False
        else:
            if set(veri) - {"ajan", "karar", "parmak_izi", "gerekce", "kayit"} or not _gorunur(veri.get("gerekce")):
                raise DenetimHata("degistir: ajan, karar, parmak_izi, gerekce, kayit")
            yeni = dict(veri.get("kayit") or {})
            if yeni.get("parmak_izi") != fp:
                raise DenetimHata("değiştirilen kayıt aynı parmak izini taşımalı (yeni kök neden ayrı aday olur)")
            h = kayit_dogrula(yeni, hedef, dn.d)
            if h:
                raise DenetimHata("değiştirilen kayıt geçersiz", h)
            yeni = {x: v for x, v in yeni.items() if x not in META}
            yeni["kaynak_ozetleri"] = kaynak_ozetleri(dn.hedef, yeni)
            esasli = _esasli_degisim(dn.kayitlar[fp], yeni)
            a["degistirenler"].append(ajan)
            a.setdefault("degisim_gerekceleri", []).append(veri["gerekce"])
            dn.kayitlar[fp] = yeni
            if yeni["karar"] == "reddedildi":
                a["durum"], a["esasli_bekleyen"] = "reddedildi", False
            elif esasli:
                a["esasli_bekleyen"] = True  # durum karar_verildi kalır: başka taze doğrulayıcı gerekir
            else:
                a["durum"], a["esasli_bekleyen"] = "son_onayli", False
            _kontrol_ekle(dn, fp, ajan, yeni, "son")
        dn.olay("karar", ajan=ajan, parmak_izi=fp, karar=k, asama="son")
    else:
        raise DenetimHata("karar dogrulandi|dogrulama-gerekli|reddedildi (aday) ya da onaylandi|degistir (son) olmalı")
    h = dogrula(dn)
    if h:
        raise DenetimHata("karar sonrası doğrulama başarısız (bildirin)", h)
    dn.kaydet()
    return {"parmak_izi": fp, "durum": dn.adaylar[fp]["durum"], "karar": dn.kayitlar[fp]["karar"],
            "esasli_bekleyen": dn.adaylar[fp].get("esasli_bekleyen", False)}


# --- eleştirmen ----------------------------------------------------------------------------------------------------

def elestirmen(dn: Denetim, veri) -> dict:
    if not isinstance(veri, dict):
        raise DenetimHata("eleştirmen sonucu bir JSON nesnesi olmalı")
    fazla = set(veri) - {"ajan", "eksik_birimler", "yeniden_ata", "cozulen_onceki", "dur"}
    if fazla:
        raise DenetimHata(f"izinsiz alan {sorted(fazla)}")
    ajan = veri.get("ajan")
    kum.ajan_dogrula(ajan or "")
    if ajan in dn.avcilar() or ajan in {e["ajan"] for e in dn.ek.get("elestirmenler", [])}:
        raise DenetimHata(f"bağımsızlık: {ajan} avcı ya da önceki eleştirmen; taze eleştirmen gerekli")
    for a in dn.adaylar.values():
        if ajan in a.get("dogrulayicilar", []) + a.get("son_dogrulayicilar", []):
            raise DenetimHata(f"bağımsızlık: {ajan} doğrulayıcı olarak kullanıldı")
    hizli = dn.profil == "hizli"
    dalga = max([u["dalga"] for u in dn.defter] or [1]) + 1
    kabul, yinelenen, kapsam_disi, hatalar = [], [], [], []
    for i, spec in enumerate(veri.get("eksik_birimler") or []):
        try:
            if not _gorunur((spec or {}).get("neden")):
                raise DenetimHata("`neden` gerekli")
            s = {a: spec.get(a) for a in ("yuzey", "sinir", "alt_sistem", "saldiri_sinifi", "baslangic_yollari",
                                           "rehber_bloklari", "haric_bloklar") if spec.get(a) is not None}
            u = dn.birim_yap(s, dalga, "yeni" if dn.onceki else "yok", f"elestirmen:{ajan}")
            u["neden"] = spec["neden"]
            if not dn.kapsamda_mi(u["baslangic_yollari"]):
                u["durum"], u["cozulemeyen"] = "kapsam_disi", [f"kapsamlı koşu; eleştirmen: {spec['neden']}"]
                kapsam_disi.append(u)
            elif hizli:
                u["durum"], u["cozulemeyen"] = "ertelendi", ["hizli_profil_son_elestirmen: " + spec["neden"]]
                kabul.append(u)
            else:
                kabul.append(u)
        except (DenetimHata, AttributeError) as e:
            hatalar.append(f"eksik_birimler[{i}]: {e}")
    yeniden = []
    for i, r in enumerate(veri.get("yeniden_ata") or []):
        try:
            u = dn.birim(r.get("kapsama_id", ""))
            if u["durum"] not in ("engellendi", "kapsandi", "aday"):
                raise DenetimHata(f"{u['kisa']}: yalnız engellendi/kapsandi/aday yeniden atanır")
            if not _gorunur(r.get("neden")):
                raise DenetimHata("`neden` gerekli")
            yeniden.append((u, r["neden"]))
        except (DenetimHata, AttributeError) as e:
            hatalar.append(f"yeniden_ata[{i}]: {e}")
    if hatalar:
        raise DenetimHata("eleştirmen sonucu reddedildi", hatalar)
    eklenen = [u["kisa"] for u in kabul + kapsam_disi if dn.birim_ekle(u)]
    yeni_kabul = [u for u in kabul if u["kisa"] in eklenen]
    for u, neden in yeniden:
        arsiv = {a: copy.deepcopy(u.get(a)) for a in ("dalga", "durum", "ajan", "rol", "incelenen_yollar",
                                                       "kontroller", "sonuc_parmak_izleri", "cozulemeyen",
                                                       "kaynak_ozetleri")}
        arsiv["yeniden_atama_nedeni"] = neden
        u["denemeler"].append(arsiv)
        u.update({"dalga": dalga, "ajan": None, "incelenen_yollar": [], "kontroller": [], "sonuc_parmak_izleri": [],
                  "cozulemeyen": [], "kaynak_ozetleri": {}})
        u.pop("rol", None)
        if hizli:
            u["durum"], u["cozulemeyen"] = "ertelendi", ["hizli_profil_son_elestirmen: " + neden]
        else:
            u["durum"] = "planli"
    for c in veri.get("cozulen_onceki") or []:
        if isinstance(c, dict) and c.get("parmak_izi") and _gorunur(c.get("neden")):
            dn.onceki.setdefault("cozulen", []).append({**c, "elestirmen": ajan})
    temiz = not yeni_kabul and not yeniden
    sira = dn.olay("elestirmen", ajan=ajan, kabul=[u["kisa"] for u in yeni_kabul],
                   yeniden=[u["kisa"] for u, _ in yeniden], temiz=temiz)
    dn.ek.setdefault("elestirmenler", []).append({"ajan": ajan, "olay": sira, "son_isle": dn.ek.get("son_isle", 0),
                                                  "kabul": len(yeni_kabul), "yeniden": len(yeniden),
                                                  "kapsam_disi": len(kapsam_disi), "temiz": temiz,
                                                  "dur": bool(veri.get("dur")), "zaman": _simdi()})
    h = defter_dogrula(dn)
    if h:
        raise DenetimHata("eleştirmen sonrası defter geçersiz (bildirin)", h)
    dn.kaydet()
    return {"ajan": ajan, "eklenen": [u["kisa"] for u in yeni_kabul], "yeniden": [u["kisa"] for u, _ in yeniden],
            "kapsam_disi": [u["kisa"] for u in kapsam_disi], "temiz": temiz,
            "yinelenen": len(kabul) - len(yeni_kabul) + len(yinelenen)}


# --- durum ve tamamlanma -------------------------------------------------------------------------------------------

def sayimlar(dn: Denetim) -> dict:
    b = {d: 0 for d in BIRIM_DURUMLARI}
    for u in dn.defter:
        b[u["durum"]] += 1
    a: dict[str, int] = {}
    for x in dn.adaylar.values():
        anahtar = x["durum"] + ("+esasli" if x.get("esasli_bekleyen") else "")
        a[anahtar] = a.get(anahtar, 0) + 1
    return {"birim": b, "aday": a, "kayit": {k: sum(1 for r in dn.kayitlar.values() if r["karar"] == k)
                                               for k in KARARLAR}}


def eksikler(dn: Denetim) -> list[str]:
    e = []
    s = sayimlar(dn)["birim"]
    if s["planli"]:
        e.append(f"atanmamış planlı birim: {s['planli']}")
    if s["inceleniyor"]:
        e.append(f"sonucu işlenmemiş birim: {s['inceleniyor']}")
    for fp, a in sorted(dn.adaylar.items()):
        if a["durum"] == "bekliyor":
            e.append(f"doğrulanmamış aday: {fp}")
        elif a["durum"] == "karar_verildi":
            e.append(f"son doğrulama bekleyen: {fp}" + (" (esaslı değişiklik, taze doğrulayıcı)"
                                                         if a.get("esasli_bekleyen") else ""))
    son_isle = dn.ek.get("son_isle", 0)
    sonraki = [c for c in dn.ek.get("elestirmenler", []) if c["olay"] > son_isle]
    if dn.profil == "hizli":
        if not sonraki:
            e.append("hizli: son av dalgasından sonra eleştirmen çalışmadı")
    else:
        if len(sonraki) < 2:
            e.append("son av dalgasından sonra iki ayrı eleştirmen (dalga sonrası + son temiz) gerekli; "
                     f"şu an {len(sonraki)}")
        elif not (sonraki[-1]["temiz"] and sonraki[-2]["temiz"]):
            e.append("son iki eleştirmen temiz değil: önerilen işi yürütün ve eleştirmeni yineleyin")
    return e


def durum_ozeti(dn: Denetim) -> dict:
    s = sayimlar(dn)
    sonraki = "rapor"
    if s["birim"]["inceleniyor"]:
        sonraki = "isle (avcı sonuçları)"
    elif s["birim"]["planli"]:
        sonraki = "ata + istem avci"
    elif any(a["durum"] == "bekliyor" for a in dn.adaylar.values()):
        sonraki = "istem dogrulayici + karar"
    elif any(a["durum"] == "karar_verildi" for a in dn.adaylar.values()):
        sonraki = "istem son + karar"
    elif eksikler(dn):
        sonraki = "istem elestirmen + elestirmen"
    ajanlar = dn.kullanilan_ajanlar()
    return {"ad": dn.d.name, "hedef": str(dn.hedef), "profil": dn.profil, "kaynak": dn.ek.get("kaynak"),
            "kapsam_yollari": dn.ek.get("kapsam_yollari"), "durum": dn.ek.get("durum"), **s,
            "elestirmenler": dn.ek.get("elestirmenler", []), "ajan_sayisi": len(ajanlar),
            "butce": dn.ek.get("butce"), "eksikler": eksikler(dn), "sonraki": sonraki,
            "inceleyenler": sorted({u["ajan"] for u in dn.defter if u["durum"] == "inceleniyor"})}


# --- istemler ------------------------------------------------------------------------------------------------------

def _istem_blok(ad: str) -> str:
    return blok_metni(f"denetim-istem.md#{ad}")


def _mimari(dn: Denetim) -> str:
    try:
        return (dn.d / "mimari.md").read_text(encoding="utf-8")
    except OSError:
        return "(mimari.md yok)"


def _kum_notu(dn: Denetim, ajan: str) -> str:
    calisma = dn.d / "ajanlar" / ajan / "calisma"
    return (f"Kum: hedef kodunu yalnız şöyle çalıştır:\n"
            f"`guvenlik kum --denetim {dn.d.name} --ajan {ajan} --hedef {dn.hedef} [--kopya] "
            f"[--kanit <calisma-goreli-dosya>] -- <komut>`\n"
            f"Kum içinde hedef `/hedef` (salt okunur), yazılabilir tek yer `/calisma` (= {calisma}). "
            f"`--kanit` ile aktarılan dosya `ajanlar/{ajan}/kanit/<dosya>` olarak kanıt yolu olur. "
            f"bwrap yoksa komut çalışmaz: adayı `dogrulama-gerekli` bırak.\n")


def _yaz_istem(dn: Denetim, ad: str, metin: str) -> Path:
    p = dn.d / "istemler" / ad
    ayar.metin_yaz(p, metin)
    return p


def istem_avci(dn: Denetim, ajan: str) -> Path:
    kum.ajan_dogrula(ajan)
    birimler = [u for u in dn.defter if u["durum"] == "inceleniyor" and u.get("ajan") == ajan]
    if not birimler:
        raise DenetimHata(f"{ajan} için incelenen birim yok (önce `ata`)")
    bloklar, haric = [], []
    for u in birimler:
        for b in u["rehber_bloklari"]:
            if b not in bloklar:
                bloklar.append(b)
        for h in u["haric_bloklar"]:
            if h not in haric:
                haric.append(h)
    p = [f"# Avcı istemi — {ajan} ({dn.d.name})", "", _istem_blok("Avcı rolü"), "## Mimari özeti", "", _mimari(dn),
         "## Hedef", "", f"- Depo kökü: `{dn.hedef}` (yolları buna göre depo göreli yaz)",
         f"- Kaynak: {json.dumps(dn.ek.get('kaynak'), ensure_ascii=False)}", "", "## Atanan birimler", ""]
    for u in birimler:
        p += [f"- `{u['kapsama_id']}` ({u['kisa']})", f"  - alt sistem: {u['alt_sistem']} · yüzey: {u['yuzey']} · "
              f"sınır: {u['sinir']} · sınıf: {u['saldiri_sinifi']}",
              f"  - başlangıç yolları: {', '.join(u['baslangic_yollari']) or '-'}",
              f"  - bloklar: {', '.join(u['rehber_bloklari']) or '-'}"]
        if u.get("onceki_durum", "yok") not in ("yok", "yeni"):
            p.append(f"  - önceki durum: {u['onceki_durum']}")
    p += ["", "## Seçili bloklar (olduğu gibi)", ""]
    for b in bloklar:
        p += [f"<!-- blok: {b} -->", blok_metni(b)]
    p += ["## Hariç tutulan bloklar", ""] + ([f"- {h['blok']}: {h['neden']}" for h in haric] or ["- yok"])
    p += ["", _istem_blok("Güvenilmeyen içerik"), _istem_blok("Av yöntemi"), _istem_blok("Aday kapısı"),
          _istem_blok("Ciddiyet ölçeği"),
          "## Dışlananlar", ""]
    tasinan = [dn.adaylar[f] for f in dn.onceki.get("ayni_kaynak_dogrulandi", []) if f in dn.adaylar]
    p += [f"- Taşınan (kaynağı aynı, yeniden avlama): `{a['parmak_izi']}` — {a['onerilen'].get('baslik')} — "
          f"{a['onerilen'].get('kok_neden') or a['onerilen'].get('iddia_edilen_kok_neden')}" for a in tasinan]
    p += [f"- Önceki koşuda reddedilmiş (kaynak aynı; kanıt değişmeden yeniden önerme): `{r['parmak_izi']}` — "
          f"{r.get('baslik')}" for r in dn.onceki.get("reddedilen_ayni", [])]
    baskalari = sorted(u["kisa"] for u in dn.defter if u["durum"] == "inceleniyor" and u.get("ajan") != ajan)
    p += [f"- Başka avcılara ait birimler (inceleme): {', '.join(baskalari[:40]) or '-'}", "",
          "## Kum ve kanıt", "", _kum_notu(dn, ajan), _istem_blok("Avcı sonuç sözleşmesi"),
          "## Kayıt şeması", "", "```text", SEMA, "```", ""]
    dalga = max(u["dalga"] for u in birimler)
    return _yaz_istem(dn, f"avci-{ajan}-dalga{dalga}.md", "\n".join(p))


def _alan_dogrulama_bloklari(dn: Denetim, a: dict) -> list[str]:
    sonuc = []
    for u in dn.defter:
        if u["kapsama_id"] in a["birimler"]:
            for b in u["rehber_bloklari"]:
                dosya = b.split("#")[0]
                if dosya.startswith("alan/"):
                    ref = f"{dosya}#Doğrulama kuralları"
                    if ref not in sonuc:
                        sonuc.append(ref)
    return sonuc


def istem_dogrulayici(dn: Denetim, fp: str, ajan: str) -> Path:
    kum.ajan_dogrula(ajan)
    a = dn.adaylar.get(fp)
    if a is None:
        raise DenetimHata(f"aday yok: {fp}")
    if a["durum"] != "bekliyor":
        raise DenetimHata(f"{fp}: aday doğrulaması beklemiyor (durum {a['durum']})")
    if ajan in a["avcilar"]:
        raise DenetimHata(f"bağımsızlık: {ajan} bu adayı buldu")
    kontroller = [c for u in dn.defter if u["kapsama_id"] in a["birimler"] for c in u.get("kontroller", [])]
    p = [f"# Aday doğrulayıcı istemi — {ajan} · {fp}", "", _istem_blok("Aday doğrulayıcı"),
         _istem_blok("Güvenilmeyen içerik"),
         "## Aday", "", "```json", json.dumps(a["onerilen"], ensure_ascii=False, indent=1), "```", "",
         "## Bağlı birim kontrolleri", "", "```json", json.dumps(kontroller, ensure_ascii=False, indent=1), "```", "",
         "## Mimari özeti", "", _mimari(dn), f"- Depo kökü: `{dn.hedef}`", ""]
    for b in _alan_dogrulama_bloklari(dn, a):
        p += [f"<!-- blok: {b} -->", blok_metni(b)]
    p += [_istem_blok("Ciddiyet ölçeği"), "## Kum ve kanıt", "", _kum_notu(dn, ajan), "## Kayıt şeması", "",
          "```text", SEMA, "```", ""]
    if a.get("tasindi"):
        p += ["Not: bu aday önceki denetimden taşındı; güncel kaynakta yeniden doğrula.", ""]
    return _yaz_istem(dn, f"dogrulayici-{ajan}-{hashlib.sha256(fp.encode()).hexdigest()[:8]}.md", "\n".join(p))


def istem_son(dn: Denetim, fp: str, ajan: str) -> Path:
    kum.ajan_dogrula(ajan)
    a = dn.adaylar.get(fp)
    if a is None or fp not in dn.kayitlar:
        raise DenetimHata(f"kayıt yok: {fp}")
    if a["durum"] != "karar_verildi":
        raise DenetimHata(f"{fp}: son doğrulama beklemiyor (durum {a['durum']})")
    if ajan in set(a["avcilar"]) | set(a["dogrulayicilar"]) | set(a["son_dogrulayicilar"]) | set(a["degistirenler"]):
        raise DenetimHata(f"bağımsızlık: {ajan} bu kayıtta görev aldı")
    kayit = {k: v for k, v in dn.kayitlar[fp].items() if k not in META}
    p = [f"# Son doğrulayıcı istemi — {ajan} · {fp}", "", _istem_blok("Son doğrulayıcı"),
         _istem_blok("Güvenilmeyen içerik"), "## Kayıt", "", "```json",
         json.dumps(kayit, ensure_ascii=False, indent=1), "```", "", f"- Depo kökü: `{dn.hedef}`", "",
         _istem_blok("Ciddiyet ölçeği"), "## Kum ve kanıt", "", _kum_notu(dn, ajan), "## Kayıt şeması", "",
         "```text", SEMA, "```", ""]
    return _yaz_istem(dn, f"son-{ajan}-{hashlib.sha256(fp.encode()).hexdigest()[:8]}.md", "\n".join(p))


def istem_elestirmen(dn: Denetim, ajan: str) -> Path:
    kum.ajan_dogrula(ajan)
    ozet = [{"kapsama_id": u["kapsama_id"], "kisa": u["kisa"], "alt_sistem": u["alt_sistem"], "yuzey": u["yuzey"],
             "sinir": u["sinir"], "saldiri_sinifi": u["saldiri_sinifi"], "durum": u["durum"], "ajan": u.get("ajan"),
             "rehber_bloklari": u["rehber_bloklari"], "haric_bloklar": u["haric_bloklar"],
             "incelenen_yol_sayisi": len(u.get("incelenen_yollar", [])), "kontrol_sayisi": len(u.get("kontroller", [])),
             "cozulemeyen": u.get("cozulemeyen", []), "onceki_durum": u.get("onceki_durum")} for u in dn.defter]
    adaylar = {fp: a["durum"] for fp, a in dn.adaylar.items()}
    bloklar = ["saldiri-siniflari.md#" + s for s in cekirdek_siniflar()]
    for p_ in sorted((rehber_dizini() / "alan").glob("*.md")):
        bloklar.append(f"alan/{p_.name}#Sınıflar")
    p = [f"# Eleştirmen istemi — {ajan} ({dn.d.name})", "", "## Mimari özeti", "", _mimari(dn),
         f"- Depo kökü: `{dn.hedef}` · profil {dn.profil} · kapsam {dn.ek.get('kapsam_yollari') or 'tümü'}", "",
         "## Kapsama defteri (özet)", "", "```json", json.dumps(ozet, ensure_ascii=False, indent=0), "```", "",
         "## Adaylar", "", "```json", json.dumps(adaylar, ensure_ascii=False), "```", "",
         "## Önceki denetim boşlukları", "", "```json",
         json.dumps({k: v for k, v in dn.onceki.items() if k != "birimler"}, ensure_ascii=False, indent=1), "```", "",
         "## Seçilebilir bloklar", ""] + [f"- {b}" for b in bloklar] + ["", _istem_blok("Güvenilmeyen içerik"),
                                                                            _istem_blok("Eleştirmen")]
    n = len(dn.ek.get("elestirmenler", [])) + 1
    return _yaz_istem(dn, f"elestirmen-{ajan}-{n}.md", "\n".join(p))


# --- rapor -------------------------------------------------------------------------------------------------------

ETIKET = {"kritik": "KRİTİK", "yuksek": "YÜKSEK", "orta": "ORTA", "dusuk": "DÜŞÜK", "bilgi": "BİLGİ"}


def _iz_metni(k: dict) -> list[str]:
    return [f"  {i + 1}. `{o['dosya']}:{o['satir']}` ({o['tur']}, {o['kapsam']}) — {o['aciklama']}"
            for i, o in enumerate(k.get("iz", []))]


def rapor(dn: Denetim) -> dict:
    hatalar = dogrula(dn)
    eks = eksikler(dn)
    if hatalar:
        eks = [f"doğrulayıcı hatası: {len(hatalar)} (guvenlik denetim dogrula)"] + eks
    durum = "tamam" if not eks else "eksik"
    dn.ek["durum"] = durum
    dn.ek["eksik_nedenleri"] = eks
    s = sayimlar(dn)
    kismi = dn.profil == "hizli" or bool(dn.ek.get("kapsam_yollari")) or durum == "eksik"
    final = {fp: k for fp, k in dn.kayitlar.items()
             if dn.adaylar.get(fp, {}).get("durum") in ("son_onayli", "reddedildi")}
    dogru = sorted((k for k in final.values() if k["karar"] == "dogrulandi"),
                   key=lambda k: (-PUANLAR.index(k["ciddiyet"]["genel"]), k["parmak_izi"]))
    gerek = sorted((k for k in final.values() if k["karar"] == "dogrulama-gerekli"), key=lambda k: k["parmak_izi"])
    r = [f"# Güvenlik denetimi raporu — {dn.hedef.name}", ""]
    if kismi:
        r += ["> **KISMİ GEÇİŞ.** " + ("Koşu eksik: " + "; ".join(eks) if durum == "eksik" else
              "Profil `hizli` ya da kapsamlı koşu; hedefin tamamı kapsanmadı."), ""]
    src = dn.ek.get("kaynak") or {}
    r += [f"- Hedef: `{dn.hedef}`", f"- Koşu: `{dn.d.name}` · profil `{dn.profil}` · durum **{durum}**",
          f"- Kaynak: `{src.get('ref') or 'git yok'}`" + (" (kirli çalışma ağacı)" if src.get("kirli") else ""),
          f"- Kapsam: {', '.join(dn.ek.get('kapsam_yollari') or []) or 'tüm depo'}",
          f"- Bütçe: {dn.ek.get('butce') or 'yok'} · kullanılan ajan: {len(dn.kullanilan_ajanlar())}",
          "- Yürütme: yalnız kaynak incelemesi ve `guvenlik kum` içinde sınırlı yerel denetim; canlı yoklama yok.",
          f"- Önceki denetim: {dn.onceki.get('denetim') or 'yok'}"
          + (f" (taşınan doğrulanmış {len(dn.onceki.get('ayni_kaynak_dogrulandi', []))}, yeniden doğrulanacak "
             f"{len(dn.onceki.get('yeniden_dogrulanacak', []))})" if dn.onceki else ""), ""]
    if not dn.onceki:
        r += ["Önceki kapsama defteri yok; tek bir koşu hedefi tüketmez.", ""]
    r += ["## Özet", "",
          f"Doğrulanmış bulgu: {len(dogru)} · doğrulama gereken öncü: {len(gerek)} · reddedilen aday: "
          f"{s['kayit']['reddedildi']}.", ""]
    r += ["## Doğrulanmış bulgular", ""]
    if dogru:
        r += ["| Ciddiyet | Başlık | Aşılan sınır | Gözlenen sonuç |", "|---|---|---|---|"]
        for k in dogru:
            r.append(f"| {ETIKET[k['ciddiyet']['genel']]} | {k['baslik']} | {k['sinir']['asilan_sinir']} | "
                     f"{bulgu.kisalt(k['yurutme']['gozlenen_sonuc'], 120)} |".replace("\n", " "))
        r.append("")
        for k in dogru:
            r += [f"### {ETIKET[k['ciddiyet']['genel']]} · {k['baslik']}", "", f"- Parmak izi: `{k['parmak_izi']}`",
                  f"- Konum: `{k['iz'][-1]['dosya']}:{k['iz'][-1]['satir']}`",
                  f"- Alt güvenli aktör: {k['sinir']['aktor']}", f"- Koşullar: " + (
                      "; ".join(c["aciklama"] for c in k["kosullar"]) or "yok"),
                  f"- Yeniden üretim: " + " → ".join(k["yurutme"]["adimlar"]),
                  f"- Gözlenen: {k['yurutme']['gozlenen_sonuc']}", f"- Etki: {k['ciddiyet']['etki']['gerekce']}",
                  f"- Öncelik gerekçesi: olasılık {k['ciddiyet']['olasilik']['puan']} "
                  f"({k['ciddiyet']['olasilik']['gerekce']})", f"- En küçük düzeltme: {k['duzeltme']['strateji']}", ""]
    else:
        r += ["Doğrulanmış bulgu yok." + (" Bu, kapsanan birimler için geçerlidir." if not kismi else ""), ""]
    r += ["## DOĞRULAMA GEREKEN (bulgu değildir, ciddiyetsiz)", ""]
    if gerek:
        r += ["| Başlık | İz | Engel | Yerel adım | Sahibin gözlemi |", "|---|---|---|---|---|"]
        for k in gerek:
            pl = k["dogrulama_plani"]
            r.append(f"| {k['baslik']} | `{k['iz'][0]['dosya']}:{k['iz'][0]['satir']}` | {'; '.join(k['engeller'])} | "
                     f"{pl.get('yerel', '-')} | {pl.get('dagitim', '-')} |".replace("\n", " "))
        r.append("")
    else:
        r += ["Yok.", ""]
    sert = sorted({x for u in dn.defter for x in u.get("sertlestirme", [])})
    r += ["## Sıkılaştırma notları (bulgu değil)", ""] + ([f"- {x}" for x in sert] or ["- yok"]) + [""]
    elest = dn.ek.get("elestirmenler", [])
    r += ["## Kapsama", "", "| Durum | Birim |", "|---|---|"] + [f"| {d} | {n} |" for d, n in s["birim"].items() if n]
    r += ["", f"Eleştirmenler: {len(elest)}" + (f"; sonuncusu {'temiz' if elest[-1]['temiz'] else 'iş önerdi'}"
                                                 if elest else "; hiç çalışmadı (temiz kapsama iddiası yok)"), ""]
    ertelenen = [u for u in dn.defter if u["durum"] in ("ertelendi", "kapsam_disi", "engellendi")]
    if ertelenen:
        r += ["Ertelenen / kapsam dışı / engellenen birimler:", ""]
        r += [f"- {u['kisa']} {u['durum']}: {u['alt_sistem']} · {u['saldiri_sinifi']} — "
              f"{'; '.join(u.get('cozulemeyen') or [])}" for u in ertelenen[:60]]
        if len(ertelenen) > 60:
            r.append(f"- … {len(ertelenen) - 60} birim daha (kapsama.json)")
        r.append("")
    bekleyen = [fp for fp, a in dn.adaylar.items() if a["durum"] in ("bekliyor", "karar_verildi")]
    if bekleyen:
        r += ["Doğrulaması tamamlanmamış adaylar (bulgu olarak sunulmaz): " + ", ".join(f"`{f}`" for f in bekleyen), ""]
    ayar.metin_yaz(dn.d / "rapor.md", "\n".join(r) + "\n")
    # Ayrıntı
    a_ = [f"# Bulgu ayrıntısı — {dn.hedef.name}", ""]
    for k in dogru:
        if PUANLAR.index(k["ciddiyet"]["genel"]) < PUANLAR.index("orta"):
            continue
        a_ += [f"## {ETIKET[k['ciddiyet']['genel']]} · {k['baslik']} (`{k['parmak_izi']}`)", "", k["aciklama"], "",
               f"- Kök neden: {k['kok_neden']}", f"- Beklenen davranış: {k['beklenen_davranis']}", "- İz:",
               *_iz_metni(k), "- Kanıt:", *[f"  - `{o['dosya']}:{o['satir']}` — {o['aciklama']}" for o in k["kanit"]],
               f"- Aktör → etkilenen: {k['sinir']['aktor']} → {k['sinir']['etkilenen']}",
               f"- Saldırgan bakışı: {k['yurutme']['saldirgan_bakisi']}", "- Girdiler:",
               *[f"  - `{g}`" for g in k["yurutme"]["girdiler"]], "- Adımlar:",
               *[f"  {i + 1}. {x}" for i, x in enumerate(k["yurutme"]["adimlar"])],
               f"- Gözlenen sonuç: {k['yurutme']['gozlenen_sonuc']}",
               f"- Kanıt dosyası: `{k['yurutme'].get('kanit_dosyasi', '-')}`",
               f"- Değişmez: {k['sinir']['denetim']}", "- Koşullar:",
               *[f"  - {c['tur']}: {c['aciklama']}" for c in k["kosullar"]],
               f"- Düzeltme: {k['duzeltme']['strateji']}"]
        if k["duzeltme"].get("regresyon_testi"):
            a_.append(f"- Regresyon testi: {k['duzeltme']['regresyon_testi']}")
        for c in k["duzeltme"].get("kod_degisiklikleri", []):
            a_ += [f"- `{c['dosya']}`:", "```", c["duzeltilmis_kod"], "```"]
        a_.append("")
    if len(a_) == 2:
        a_.append("Orta ve üstü doğrulanmış bulgu yok.")
    ayar.metin_yaz(dn.d / "bulgu-ayrinti.md", "\n".join(a_) + "\n")
    g_ = [f"# Doğrulama gereken öncüler — {dn.hedef.name}", "",
          "Ciddiyetsiz, öncelikli öncüler. Canlı test talimatı değildir; dağıtım adımları sahibin güvenle gözleyeceği "
          "olgulardır.", ""]
    for k in gerek:
        g_ += [f"## {k['baslik']} (`{k['parmak_izi']}`)", "", k["aciklama"], "",
               f"- İddia edilen kök neden: {k['iddia_edilen_kok_neden']}", "- İz:", *_iz_metni(k),
               f"- Sınır: {k['sinir']['aktor']} → {k['sinir']['asilan_sinir']} → {k['sinir']['etkilenen']}",
               "- Engeller:", *[f"  - {e}" for e in k["engeller"]],
               f"- Yerel plan: {k['dogrulama_plani'].get('yerel', '-')}",
               f"- Sahibin gözlemi: {k['dogrulama_plani'].get('dagitim', '-')}", ""]
    if not gerek:
        g_.append("Yok.")
    ayar.metin_yaz(dn.d / "dogrulama-gereken.md", "\n".join(g_) + "\n")
    dn.olay("rapor", durum=durum, eksik=len(eks))
    dn.kaydet()
    return {"durum": durum, "eksikler": eks, "dogrulayici_hatalari": hatalar, "rapor": str(dn.d / "rapor.md"),
            "ayrinti": str(dn.d / "bulgu-ayrinti.md"), "dogrulama_gereken": str(dn.d / "dogrulama-gereken.md"),
            "dogrulanmis": len(dogru), "dogrulama_gerekli": len(gerek), "kismi": kismi}
