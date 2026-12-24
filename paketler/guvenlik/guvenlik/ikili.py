"""İkili dosya, mobil uygulama ve firmware imajı denetimi (guvenlik ikili <dosya>).

Ağa çıkmaz, onay istemez (yalnız kullanıcının verdiği dosyayı okur). Hiçbir araç zorunlu değildir:
- Yerleşik (araçsız): ELF güvenlik özellikleri (PIE, NX, RELRO, BIND_NOW, canary, RWX segment), ikili içinde
  gömülü sır/anahtar desenleri (değer raporlanmaz), APK zip içeriğinde sır desenleri, dosya türü.
- İsteğe bağlı resmi depo araçları: `rizin` (başlık/ithal özeti), `binwalk` (firmware imza taraması, salt okunur),
  `jadx` (APK manifest + decompile edilmiş kaynakta sır/endpoint taraması; geçici klasöre yazar, silinir).
Sömürme yoktur, hedef çalıştırılmaz; binwalk çıkarma (-e) ve jadx dışında hiçbir yazma yapılmaz.
"""

import json
import re
import shutil
import struct
import tempfile
import time
import zipfile
import xml.etree.ElementTree as ET
from pathlib import Path

from . import araclar, bulgu, kosu
from .kosu import Kosu

HEDEF_TUR = "ikili"
AZAMI_DOSYA = 200 * 1024 * 1024  # 200 MB üstü dosyada içerik taraması kısmi kalır
AZAMI_STR = 3_000_000            # taranacak en fazla bayt (strings/desen)
_ANDROID = "{http://schemas.android.com/apk/res/android}"

# Gömülü sır biçimleri: değer ASLA raporlanmaz; yalnız tür ve eşleşme sayısı.
_SIR_DESENLERI = (
    ("github", "yuksek", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b|\bgithub_pat_[A-Za-z0-9_]{40,}\b")),
    ("aws", "yuksek", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("telegram", "yuksek", re.compile(r"\b\d{8,10}:AA[A-Za-z0-9_-]{33}\b")),
    ("api-anahtari", "yuksek", re.compile(
        r"\bsk-(?:ant-|proj-)?[A-Za-z0-9_-]{20,}\b|\bAIza[0-9A-Za-z_-]{35}\b|\bxox[abprs]-[A-Za-z0-9-]{10,}\b"
        r"|\bglpat-[A-Za-z0-9_-]{20,}\b")),
    ("ozel-anahtar", "yuksek", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("parola-atamasi", "orta", re.compile(
        r"(?i)\b(?:password|parola|passwd|secret|api[_-]?key|token)\s*[=:]\s*['\"]?[^\s'\"]{6,}")),
    ("baglanti-parola", "orta", re.compile(r"://[^/\s:@]{1,64}:[^@\s/]{4,}@[A-Za-z0-9.-]+")),
)
_URL = re.compile(rb"https?://[A-Za-z0-9._~:/?#\[\]@!$&'()*+,;=%-]{8,}")
_METIN_DESENI = re.compile(rb"[\x20-\x7e]{8,}")


# --- dosya türü -----------------------------------------------------------------------------------------

def dosya_turu(yol: Path) -> str:
    """elf, apk, pe, macho ya da bilinmiyor. Zip içinde AndroidManifest.xml/classes.dex varsa apk."""
    try:
        with yol.open("rb") as f:
            bas = f.read(64)
    except OSError:
        return "bilinmiyor"
    if bas.startswith(b"\x7fELF"):
        return "elf"
    if bas.startswith(b"MZ"):
        return "pe"
    maho = (b"\xfe\xed\xfa\xce", b"\xce\xfa\xed\xfe", b"\xfe\xed\xfa\xcf", b"\xcf\xfa\xed\xfe",
            b"\xca\xfe\xba\xbe", b"\xbe\xba\xfe\xca")
    if bas[:4] in maho:
        # Java sınıf dosyası da cafebabe; sınıfları android sanma: Mach-O çoğunlukla fat/64-bit.
        return "macho"
    if bas.startswith(b"PK\x03\x04") and zipfile.is_zipfile(yol):
        try:
            with zipfile.ZipFile(yol) as z:
                adlar = set(z.namelist())
        except OSError:
            return "bilinmiyor"
        if "AndroidManifest.xml" in adlar or any(a.startswith("classes") and a.endswith(".dex") for a in adlar):
            return "apk"
    return "bilinmiyor"


# --- ELF güvenlik özellikleri (saf Python) --------------------------------------------------------------

def _u(fmt: str, veri: bytes, ofs: int):
    boy = struct.calcsize(fmt)
    if ofs + boy > len(veri):
        raise ValueError("ELF kısa")
    return struct.unpack_from(fmt, veri, ofs)


def elf_incele(veri: bytes) -> dict | None:
    """ELF başlıklarından güvenlik özellikleri: pie, nx, relro, bind_now, canary, rwx_segment."""
    if len(veri) < 64 or not veri.startswith(b"\x7fELF"):
        return None
    try:
        sinif, kodlama = veri[4], veri[5]
        if sinif not in (1, 2) or kodlama not in (1, 2):
            return None
        ucn = "<" if kodlama == 1 else ">"
        if sinif == 2:
            (e_type,) = _u(ucn + "H", veri, 16)
            (e_phoff,) = _u(ucn + "Q", veri, 32)
            (e_phentsize,) = _u(ucn + "H", veri, 54)
            (e_phnum,) = _u(ucn + "H", veri, 56)
        else:
            (e_type,) = _u(ucn + "H", veri, 16)
            (e_phoff,) = _u(ucn + "I", veri, 28)
            (e_phentsize,) = _u(ucn + "H", veri, 42)
            (e_phnum,) = _u(ucn + "H", veri, 44)
    except ValueError:
        return None
    prog = []
    for i in range(min(e_phnum, 512)):
        o = e_phoff + i * e_phentsize
        try:
            if sinif == 2:
                p_type, p_flags, p_offset, p_vaddr, _pa, p_filesz, _ms, _al = _u(ucn + "IIQQQQQQ", veri, o)
            else:
                p_type, p_offset, p_vaddr, _pa, p_filesz, _ms, p_flags, _al = _u(ucn + "IIIIIIII", veri, o)
        except ValueError:
            break
        prog.append({"type": p_type, "flags": p_flags, "offset": p_offset, "vaddr": p_vaddr, "filesz": p_filesz})
    PT_LOAD, PT_DYNAMIC, PT_INTERP, PT_GNU_STACK, PT_GNU_RELRO = 1, 2, 3, 0x6474E551, 0x6474E552
    gnu_stack = [p for p in prog if p["type"] == PT_GNU_STACK]
    relro = any(p["type"] == PT_GNU_RELRO for p in prog)
    rwx = any(p["type"] == PT_LOAD and (p["flags"] & 0x3) == 3 for p in prog)  # W=2, X=1
    interp = any(p["type"] == PT_INTERP for p in prog)
    calistirilabilir = e_type == 2 or (e_type == 3 and interp)

    bind_now = False
    for p in prog:
        if p["type"] != PT_DYNAMIC:
            continue
        o, son = p["offset"], min(p["offset"] + p["filesz"], len(veri))
        adim = 16 if sinif == 2 else 8
        fmt = ucn + ("QQ" if sinif == 2 else "II")
        while o + adim <= son:
            try:
                tag, val = _u(fmt, veri, o)
            except ValueError:
                break
            if tag == 0:
                break
            if tag == 24 or (tag == 30 and val & 0x8) or (tag == 0x6FFFFFFB and val & 0x1):  # BIND_NOW / DF_BIND_NOW / DF_1_NOW
                bind_now = True
            o += adim
    canary = b"__stack_chk_fail" in veri
    if not gnu_stack:
        nx = None
    else:
        nx = not bool(gnu_stack[0]["flags"] & 0x1)
    return {
        "sinif": "64-bit" if sinif == 2 else "32-bit",
        "tur": {2: "exec", 3: "dyn"}.get(e_type, str(e_type)),
        "calistirilabilir": calistirilabilir,
        "pie": e_type == 3,
        "nx": nx, "relro": relro, "bind_now": bind_now, "canary": canary, "rwx_segment": rwx,
    }


def elf_bulgular(ozellik: dict | None, konum: str) -> list[dict]:
    """ELF özelliklerinden açık bulgular (oneri yok; rapor yalnız bulgu)."""
    if not ozellik:
        return []
    b = []

    def ekle(kural, ciddiyet, baslik, aciklama, kanit=""):
        b.append(bulgu.yeni("yerlesik", "yapilandirma", ciddiyet, baslik, konum, konum, kural=kural,
                            aciklama=aciklama, kanit=kanit))

    if ozellik["calistirilabilir"] and not ozellik["pie"]:
        ekle("ikili-elf-pie-yok", "yuksek", "PIE (konumdan bağımsız yürütme) kapalı",
             "Çalıştırılabilir ELF sabit adrese bağlanmış (ET_EXEC); sömürüde kod adresi tahmini kolaylaşır.")
    if ozellik["nx"] is False:
        ekle("ikili-elf-nx-yok", "yuksek", "Yığın çalıştırılabilir (NX kapalı)",
             "GNU_STACK segmenti çalıştırma izni istiyor; yığın üzerinde kod çalıştırılabilir.")
    elif ozellik["nx"] is None and ozellik["calistirilabilir"]:
        ekle("ikili-elf-nx-belirsiz", "orta", "GNU_STACK yok; NX durumu belirlenemedi",
             "ELF'te yığın izni bildiren GNU_STACK segmenti yok; eski araç zincirlerinde yığın çalıştırılabilir olabilir.")
    if not ozellik["relro"]:
        ekle("ikili-elf-relro-yok", "orta", "RELRO yok",
             "GOT gibi veri bölümleri salt okunur yapılmamış; bellek yazma hatası ile işlev işaretçisi hedeflenebilir.")
    elif not ozellik["bind_now"]:
        ekle("ikili-elf-kismi-relro", "dusuk", "Kısmi RELRO (BIND_NOW yok)",
             "RELRO var ama bağlama hemen yapılmıyor (partial RELRO); GOT girişleri çalışma sırasında yazılabilir kalır.")
    if ozellik["calistirilabilir"] and not ozellik["canary"]:
        ekle("ikili-elf-canary-yok", "orta", "Yığın taşması koruması (stack canary) yok",
             "İkilide `__stack_chk_fail` sembolü yok; yığın tampon taşması doğrudan dönüş adresine yazabilir.")
    if ozellik["rwx_segment"]:
        ekle("ikili-elf-rwx-segment", "yuksek", "Yazılabilir ve çalıştırılabilir (W+X) segment",
             "PT_LOAD segmenti hem yazılabilir hem çalıştırılabilir; kod enjeksiyonu için hazır alan bırakır.")
    return b


# --- gömülü sır ve URL taraması --------------------------------------------------------------------------

def gomulu_sirlar(veri: bytes, konum: str, arac: str = "yerlesik") -> tuple[list[dict], list[str]]:
    """İkili içerikte bilinen sır/anahtar desenlerini arar (değer raporlanmaz). (bulgular, urller) döner."""
    metin = b"\n".join(_METIN_DESENI.findall(veri[:AZAMI_STR]))
    # Dizgiler arasındaki bölünmeyi azaltmak için ham bayt yedeği:
    ham = veri[:AZAMI_STR]
    b, gorulen = [], set()
    for ad, ciddiyet, desen in _SIR_DESENLERI:
        eslesme = 0
        for parca in (ham, metin):
            try:
                metin_s = parca.decode("latin-1")
            except Exception:
                continue
            eslesme = max(eslesme, len(desen.findall(metin_s)))
        if eslesme:
            gorulen.add(ad)
            b.append(bulgu.yeni(arac, "sir", ciddiyet, f"İkilide gömülü sır kalıbı: {ad}", konum, konum,
                                kural=f"ikili-gomulu-{ad}",
                                aciklama=f"İkili içeriğinde {ad} biçimine uyan bir metin var. Değer raporlanmadı; "
                                         "dosya dağıtılıyorsa çıkarılabilir.",
                                kanit=f"tür={ad}, eşleşme={eslesme}"))
    urller = []
    for m in _URL.finditer(ham):
        try:
            u = m.group(0).decode("ascii", "ignore")
        except Exception:
            continue
        u = u[:200]
        if u not in urller and len(urller) < 20:
            urller.append(u)
    return b, urller


# --- yardımcı: geçici dizin temizliği --------------------------------------------------------------------

def _gecici_kok():  # testlerde yamalanabilir
    return tempfile.mkdtemp(prefix="guvenlik-ikili-")


# --- APK --------------------------------------------------------------------------------------------------

def _zip_tara(yol: Path, konum: str) -> tuple[list[dict], dict]:
    b, urller, okunan = [], [], 0
    birlesik = bytearray()
    try:
        with zipfile.ZipFile(yol) as z:
            for bilgi in z.infolist():
                if bilgi.is_dir():
                    continue
                if bilgi.file_size > 50 * 1024 * 1024 or okunan > AZAMI_DOSYA:
                    continue
                with z.open(bilgi) as f:
                    veri = f.read(50 * 1024 * 1024 + 1)
                okunan += len(veri)
                birlesik += veri[: min(len(veri), 2_000_000)]
                if len(birlesik) > AZAMI_STR:
                    break
    except (zipfile.BadZipFile, OSError) as e:
        return [], {"hata": str(e)}
    bs, u = gomulu_sirlar(bytes(birlesik), konum)
    b += bs
    urller += u
    return b, {"okunan_bayt": okunan, "url": urller}


_EXPORTED_BILESEN = ("activity", "service", "receiver", "provider")


def manifest_bulgular(manifest: Path, konum: str) -> list[dict]:
    """Düz XML AndroidManifest.xml: debuggable, cleartext, allowBackup, dışa açık bileşenler."""
    b = []
    try:
        kok = ET.parse(manifest).getroot()
    except (ET.ParseError, OSError):
        return []

    def ekle(kural, ciddiyet, baslik, aciklama, kanit=""):
        b.append(bulgu.yeni("jadx", "yapilandirma", ciddiyet, baslik, konum, konum, kural=kural,
                            aciklama=aciklama, kanit=kanit))

    uyg = kok.find("application")
    if uyg is not None:
        if (uyg.get(_ANDROID + "debuggable") or "").lower() == "true":
            ekle("ikili-apk-debuggable", "yuksek", "Uygulama hata ayıklanabilir (debuggable=true)",
                 "adb ile uygulamaya bağlanıp iç durumu okunabilir, kod enjekte edilebilir.")
        if (uyg.get(_ANDROID + "usesCleartextTraffic") or "").lower() == "true":
            ekle("ikili-apk-cleartext", "orta", "Şifresiz HTTP trafiğine izin veriliyor (usesCleartextTraffic)",
                 "Uygulama ağ trafiğini şifresiz gönderebilir; aynı ağdaki saldırgan içeriği görebilir/değiştirebilir.")
        if (uyg.get(_ANDROID + "allowBackup") or "").lower() == "true":
            ekle("ikili-apk-yedekleme", "dusuk", "Uygulama yedeği açık (allowBackup=true)",
                 "adb backup ya da bulut yedeği uygulama verilerine erişim sağlayabilir.")
        for etiket in _EXPORTED_BILESEN:
            disa = []
            for d in uyg.findall(etiket):
                if (d.get(_ANDROID + "exported") or "").lower() == "true" or (
                        d.get(_ANDROID + "exported") is None and d.find("intent-filter") is not None):
                    ad = d.get(_ANDROID + "name") or "?"
                    disa.append(f"{etiket}:{ad}")
            if disa:
                ekle("ikili-apk-exported", "orta", f"Dışa açık {etiket} bileşeni ({len(disa)})",
                     "Başka uygulamalar bu bileşene intent gönderip işlevini tetikleyebilir; yetki denetimi yoksa "
                     "istenmeyen eylem ya da veri erişimi olabilir.", ", ".join(disa[:8]))
    return b


def jadx_denetle(hedef: Path, kosu_bilgi: Kosu, konum: str) -> tuple[list[dict], list[str]]:
    """jadx varsa APK'yı geçici dizine açar: manifest ve decompile edilmiş kaynakta sır taraması."""
    jadx = araclar.bul("jadx")
    if not jadx:
        kosu_bilgi.atla("jadx", "jadx yok")
        return [], []
    gecici = Path(_gecici_kok())
    try:
        cikti = gecici / "out"
        bas = time.monotonic()
        r = araclar.calistir([jadx, "-d", str(cikti), "--no-imports", str(hedef)],
                             cwd=str(gecici), zaman_asimi=600)
        b, urller = [], []
        manifest = cikti / "resources" / "AndroidManifest.xml"
        if manifest.is_file():
            b += manifest_bulgular(manifest, konum)
        okunan = 0
        birlesik = bytearray()
        for f in sorted(cikti.rglob("*")):
            if not f.is_file() or f.stat().st_size > 5 * 1024 * 1024 or okunan > 50 * 1024 * 1024:
                continue
            if f.suffix.lower() in (".java", ".xml", ".json", ".properties", ".txt", ".html", ".js"):
                try:
                    veri = f.read_bytes()
                except OSError:
                    continue
                okunan += len(veri)
                birlesik += veri
        bs, u = gomulu_sirlar(bytes(birlesik), konum, arac="jadx")
        b += bs
        urller += u
        if r["kod"] != 0 and not b:
            kosu_bilgi.hata("jadx", f"çıkış kodu {r['kod']}")
        else:
            kosu_bilgi.tamam("jadx", round(time.monotonic() - bas, 2), len(b))
        return b, urller
    finally:
        shutil.rmtree(gecici, ignore_errors=True)


# --- dış araç: rizin ve binwalk ---------------------------------------------------------------------------

_TEHLIKELI_ITHAL = {"gets", "strcpy", "strcat", "sprintf", "vsprintf", "system", "popen", "scanf", "sscanf"}


def rizin_denetle(hedef: Path, kosu_bilgi: Kosu, konum: str) -> tuple[list[dict], dict]:
    rizin = araclar.bul("rizin")
    if not rizin:
        kosu_bilgi.atla("rizin", "rizin yok")
        return [], {}
    bas = time.monotonic()
    try:
        r = araclar.calistir([rizin, "-q", "-e", "scr.color=0", "-c", "iIj", str(hedef)], zaman_asimi=120)
        bilgi = {}
        try:
            bilgi = json.loads(r["stdout"] or "{}")
        except ValueError:
            bilgi = {}
        b = []
        r2 = araclar.calistir([rizin, "-q", "-e", "scr.color=0", "-c", "iij", str(hedef)], zaman_asimi=120)
        try:
            ithaller = json.loads(r2["stdout"] or "[]")
        except ValueError:
            ithaller = []
        adlar = set()
        if isinstance(ithaller, list):
            for x in ithaller:
                if isinstance(x, dict) and x.get("name"):
                    ad = str(x["name"]).split("@")[0]
                    if ad in _TEHLIKELI_ITHAL:
                        adlar.add(ad)
        if adlar:
            b.append(bulgu.yeni("rizin", "yapilandirma", "bilgi", "Tehlikeli C işlevi ithal ediliyor",
                                konum, konum, kural="ikili-tehlikeli-ithal",
                                aciklama="İkili bellek güvenli olmayan/komut çalıştırabilen işlevleri çağırıyor; giriş "
                                         "doğrulaması yoksa sömürülebilir (tek başına açık değildir).",
                                kanit=", ".join(sorted(adlar))))
        kosu_bilgi.tamam("rizin", round(time.monotonic() - bas, 2), len(b))
        return b, bilgi
    except araclar.AracHata as e:
        kosu_bilgi.atla("rizin", str(e))
        return [], {}


def binwalk_denetle(hedef: Path, kosu_bilgi: Kosu, konum: str) -> list[dict]:
    bw = araclar.bul("binwalk")
    if not bw:
        kosu_bilgi.atla("binwalk", "binwalk yok")
        return []
    bas = time.monotonic()
    try:
        r = araclar.calistir([bw, str(hedef)], zaman_asimi=300)
    except araclar.AracHata as e:
        kosu_bilgi.atla("binwalk", str(e))
        return []
    imzalar = []
    for satir in r["stdout"].splitlines():
        m = re.match(r"^\s*(\d+)\s+(0x[0-9A-Fa-f]+)\s+(.+)$", satir)
        if m:
            imzalar.append((m.group(2), m.group(3).strip()))
    if r["kod"] != 0:
        kosu_bilgi.hata("binwalk", f"çıkış kodu {r['kod']}")
        return []
    b = []
    for ofs, aciklama in imzalar[:12]:
        b.append(bulgu.yeni("binwalk", "yapilandirma", "bilgi", "Firmware imajında gömülü yapı",
                            konum, konum, kural=f"ikili-firmware-imza|{ofs}",
                            aciklama="Binwalk imaj içinde gömülü dosya sistemi/sıkıştırılmış veri imzası tanıdı; "
                                     "içeriği dosyadan çıkarılabilir.",
                            kanit=f"ofset={ofs} {bulgu.kisalt(aciklama, 120)}"))
    kosu_bilgi.tamam("binwalk", round(time.monotonic() - bas, 2), len(b))
    kosu_bilgi.ek["binwalk_imza"] = len(imzalar)
    return b


# --- ana giriş --------------------------------------------------------------------------------------------

def tara(dosya: str, firmware: bool = False, argv: list[str] | None = None) -> dict:
    yol = Path(dosya).expanduser().resolve()
    if not yol.is_file():
        raise FileNotFoundError(f"dosya yok: {dosya}")
    hedef = str(yol)
    kosu_bilgi = Kosu("ikili", hedef, argv or ["ikili", dosya] + (["--firmware"] if firmware else []))
    h = kosu_bilgi.ham_yol
    b: list[dict] = []
    tur = dosya_turu(yol)
    kosu_bilgi.ek["dosya_turu"] = tur
    boyut = yol.stat().st_size
    kosu_bilgi.ek["boyut"] = boyut
    if boyut == 0:
        kosu_bilgi.hata("ikili", "boş dosya")
        return kosu_bilgi.bitir([])
    try:
        veri = yol.read_bytes()
    except OSError as e:
        kosu_bilgi.hata("ikili", str(e))
        return kosu_bilgi.bitir([])
    bas = time.monotonic()
    if tur == "elf":
        oz = elf_incele(veri)
        kosu_bilgi.ek["elf"] = oz
        b += elf_bulgular(oz, hedef)
        kosu_bilgi.tamam("yerlesik-elf", round(time.monotonic() - bas, 2), len(b))
    elif tur == "apk":
        kb, bilgi = _zip_tara(yol, hedef)
        b += kb
        kosu_bilgi.ek["apk"] = bilgi
        kosu_bilgi.tamam("yerlesik-apk", round(time.monotonic() - bas, 2), len(kb))
        jb, urller = jadx_denetle(yol, kosu_bilgi, hedef)
        b += jb
        kosu_bilgi.ek.setdefault("apk", {})["url"] = (bilgi.get("url") or []) + [u for u in urller if u not in (bilgi.get("url") or [])]
    if tur != "apk":
        bas = time.monotonic()
        sb, urller = gomulu_sirlar(veri, hedef)
        b += sb
        kosu_bilgi.ek["url"] = urller
        kosu_bilgi.tamam("yerlesik-gomulu-sirlar", round(time.monotonic() - bas, 2), len(sb))
        if tur in ("elf", "pe", "macho"):
            rb, rz = rizin_denetle(yol, kosu_bilgi, hedef)
            b += rb
            if rz:
                kosu_bilgi.ek["rizin"] = {k: rz.get(k) for k in ("arch", "bits", "os", "bintype") if k in rz}
    if firmware or tur not in ("elf", "apk", "pe", "macho"):
        b += binwalk_denetle(yol, kosu_bilgi, hedef)
    if boyut > AZAMI_DOSYA:
        kosu_bilgi.atla("buyuk-dosya", f"dosya {boyut} bayt; içerik taraması ilk {AZAMI_DOSYA} baytla sınırlı")
    return kosu_bilgi.bitir(b)
