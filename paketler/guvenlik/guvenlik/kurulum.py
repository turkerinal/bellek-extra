"""Tek komutla kurulum: PATH sarmalayıcısı ve skill dosyaları.

<ev>/.local/bin/guvenlik'i, var olan ajan CLI klasörlerindeki skill dosyasını ve
bulduğu bellek kasasının yolunu yazar. Paket kurmaz, yetki
yükseltmez, servis kurmaz, kapsam/cihaz/yetki eklemez, tarama başlatmaz, bellek komutu çalıştırmaz. Kullanıcının
değiştirmiş olabileceği dosyayı `uzerine` verilmeden ezmez.
"""

import os
import re
import shlex
import stat
import tempfile
from pathlib import Path

from . import araclar, ayar, bellek_koprusu, onay

KOK = Path(__file__).resolve().parent.parent
YER_TUTUCU = "@GUVENLIK_DIZIN@"
SARMALAYICI = ".local/bin/guvenlik"
# (var olması gereken üst klasör, hedef)
SKILLER = ((".claude", ".claude/skills/guvenlik/SKILL.md"),
           (".config/opencode", ".config/opencode/skills/guvenlik/SKILL.md"))
YASAK_KARAKTER = re.compile(r'["$\\`}\x00-\x1f\x7f]')
ILK_CIHAZ = "guvenlik cihaz ekle <ad> --sinif bilgisayar --yerel [--servis http://127.0.0.1:<port>/]"


class KurulumHata(Exception):
    """Kurulum hiç başlamadan durdu; ileti kullanıcıya nedenini söyler."""


def _ev(ev: Path | None) -> Path:
    yol = Path(os.path.abspath(ev if ev is not None else Path.home()))
    if not yol.is_dir():
        raise KurulumHata(f"ev klasörü bulunamadı: {yol}")
    return yol


def _sablon(goreli: str) -> str:
    yol = KOK / "sablon" / goreli
    try:
        return yol.read_text(encoding="utf-8")
    except (OSError, ValueError) as e:
        raise KurulumHata(f"paket dosyası okunamadı: {yol} ({type(e).__name__})") from None


def _sarmalayici_metni() -> str:
    dizin = str(KOK)
    # Yol, sh betiğinde çift tırnaklı bir varsayılan değere girer; bu karakterler tırnaktan çıkıp komut olabilir.
    if YASAK_KARAKTER.search(dizin):
        raise KurulumHata(f"paket klasörünün yolunda kabul edilmeyen karakter var: {dizin!r}. Klasörü \" $ \\ ` }} ve "
                          "satır sonu içermeyen bir yere taşıyıp yeniden deneyin.")
    try:
        dizin.encode("utf-8")
    except UnicodeEncodeError:
        raise KurulumHata(f"paket klasörünün yolu UTF-8 değil: {dizin!r}") from None
    sablon = _sablon("guvenlik")
    if YER_TUTUCU not in sablon:
        raise KurulumHata(f"sarmalayıcı şablonunda {YER_TUTUCU} yok; paket eksik ya da bozuk")
    return sablon.replace(YER_TUTUCU, dizin)


def _hedefler(ev: Path) -> list[dict]:
    skill = _sablon("skill/guvenlik/SKILL.md").encode("utf-8")
    liste = [{"ad": "komut", "yol": ev / SARMALAYICI, "icerik": _sarmalayici_metni().encode("utf-8"), "izin": 0o755,
              "ust": None}]
    liste += [{"ad": "skill", "yol": ev / hedef, "icerik": skill, "izin": 0o644, "ust": ev / ust}
              for ust, hedef in SKILLER]
    return liste


def _engel(ev: Path, yol: Path) -> str:
    """Hedefe giden yoldaki sembolik bağ ya da klasör olmayan parça; sorun yoksa boş."""
    parca = ev
    for ad in yol.relative_to(ev).parts:
        parca = parca / ad
        if parca.is_symlink():
            return f"{parca} sembolik bağ; gösterdiği yer değiştirilmedi"
        if parca != yol and os.path.lexists(parca) and not parca.is_dir():
            return f"{parca} bir klasör değil"
    return ""


def _fark_nedeni(h: dict, eski: bytes) -> str:
    if h["ad"] == "komut":
        m = re.search(r"\$\{GUVENLIK_DIZIN:-([^}\"\x00-\x1f]+)\}", eski.decode("utf-8", errors="replace"))
        if m and m.group(1) != str(KOK):
            return f"var olan komut başka bir paket klasörünü gösteriyor: {m.group(1)}"
    return "var olan dosya farklı (eski sürüm ya da sizin düzenlemeniz olabilir)"


def _incele(ev: Path, h: dict) -> tuple[str, str]:
    """(durum, neden); durum: yok | ayni | farkli | atla. `atla` hiçbir koşulda yazılmaz."""
    if h["ust"] is not None and not os.path.lexists(h["ust"]):
        return "atla", f"{h['ust']} yok (bu CLI kurulu görünmüyor)"
    try:
        engel = _engel(ev, h["yol"])
        if engel:
            return "atla", engel
        try:
            bilgi = h["yol"].lstat()
        except FileNotFoundError:
            return "yok", ""
        if not stat.S_ISREG(bilgi.st_mode):
            return "atla", "hedef sıradan bir dosya değil"
        eski = h["yol"].read_bytes()
    except OSError as e:
        return "atla", f"okunamadı: {e.strerror or type(e).__name__}"
    if eski != h["icerik"]:
        return "farkli", _fark_nedeni(h, eski)
    if h["izin"] & 0o100 and not bilgi.st_mode & 0o100:
        return "farkli", "içerik aynı ama çalıştırma izni yok"
    return "ayni", ""


def _yedekle(yol: Path) -> Path:
    # os.link hedef varsa başarısız olur: var olan yedek hiçbir yarışta ezilmez ve asıl dosya yerinden oynamaz.
    sira = 0
    while True:
        yedek = yol.with_name(f"{yol.name}.yedek" + (f".{sira}" if sira else ""))
        try:
            os.link(yol, yedek, follow_symlinks=False)
            return yedek
        except FileExistsError:
            sira += 1


def _yaz(h: dict, yedekle: bool) -> Path | None:
    # ayar.metin_yaz burada kullanılamaz: üst klasörü 0700 yapar (~/.local/bin bize ait değil) ve atomik değildir.
    yol = h["yol"]
    yol.parent.mkdir(parents=True, exist_ok=True)
    yedek = None
    fd, gecici = tempfile.mkstemp(dir=yol.parent, prefix=".guvenlik-", suffix=".gecici")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(h["icerik"])
            os.fchmod(f.fileno(), h["izin"])
        if yedekle:
            yedek = _yedekle(yol)
        os.replace(gecici, yol)
    except BaseException:
        os.unlink(gecici)
        if yedek:
            yedek.unlink()
        raise
    return yedek


def _bellek(ev: Path) -> dict:
    """Bellek komutunu ve kasasını yalnız dosya sistemine bakarak arar; komutu çalıştırmaz."""
    try:
        parcalar = bellek_koprusu.bellek_komutu()
    except ValueError:  # GUVENLIK_BELLEK / bellek_komutu içinde kapanmamış tırnak
        parcalar = None
    komut = parcalar[0] if parcalar else None
    adaylar = [ev / "bellek-vault"]
    if komut and os.path.isabs(komut):
        adaylar.append(Path(os.path.realpath(komut)).parent)
    kasa = next((str(a) for a in adaylar if (a / ".bellek-vault").exists() and (a / "bellek").is_file()), None)
    try:
        onay_durumu = f"hazır ({onay._kasa_bul()})"
    except onay.OnayHata as e:
        onay_durumu = str(e)
    return {"komut": komut, "kasa": kasa, "onay": onay_durumu}


def _kasa_bagla(ev: Path, kuru: bool) -> str | None:
    """Onay kasadaki motordan sorulur; bulunan kasa ayara yazılmazsa ilk `cihaz ekle` onaya ulaşamaz."""
    yol = ayar.ayar_dosyasi()
    if yol.exists() and not isinstance(ayar.json_oku(yol), dict):
        return None  # bozuk ayar dosyası ezilmez
    veri = ayar.ayar_oku()
    # Yalnız beklenen yer: GUVENLIK_BELLEK ya da PATH ile gösterilen kasa onay motoru olarak kalıcılaşmaz.
    kasa = str(ev / "bellek-vault")
    if _bellek(ev)["kasa"] != kasa or veri.get("bellek_vault") or not onay._motorlu(Path(kasa)):
        return None
    if not kuru:
        ayar.json_yaz(yol, {**veri, "bellek_vault": kasa})
    return str(yol)


def _pathte(klasor: Path) -> bool:
    gercek = os.path.realpath(klasor)
    return any(p and os.path.realpath(p) == gercek for p in os.environ.get("PATH", "").split(os.pathsep))


def _durum(ev: Path, hedefler: list[dict]) -> dict:
    satir = []
    for h in hedefler:
        hal, neden = _incele(ev, h)
        satir.append({"yol": str(h["yol"]), "hal": hal, "neden": neden})
    bin_dizini = (ev / SARMALAYICI).parent
    return {"ev": str(ev), "paket": str(KOK), "sarmalayici": satir[0], "skiller": satir[1:],
            "path": {"dizin": str(bin_dizini), "var": _pathte(bin_dizini)},
            "bellek": _bellek(ev), "araclar": araclar.kur_komutu()}


def durum(ev: Path | None = None) -> dict:
    """Kurulumun şu anki hali; hiçbir şey yazmaz. `hal`: yok | ayni | farkli | atla."""
    ev = _ev(ev)
    return _durum(ev, _hedefler(ev))


def kur(ev: Path | None = None, kuru: bool = False, uzerine: bool = False) -> dict:
    """Eksik dosyaları yazar. `kuru` ise `yazilan` yalnız yazılacakları gösterir."""
    ev = _ev(ev)
    hedefler = _hedefler(ev)
    sonuc = {"kuru": kuru, "yazilan": [], "ayni": [], "atlanan": [], "yedekler": []}
    for h in hedefler:
        yol = str(h["yol"])
        hal, neden = _incele(ev, h)
        if hal == "ayni":
            sonuc["ayni"].append(yol)
        elif hal == "atla" or (hal == "farkli" and not uzerine):
            sonuc["atlanan"].append({"yol": yol, "neden": neden})
        elif kuru:
            sonuc["yazilan"].append(yol)
        else:
            try:
                yedek = _yaz(h, yedekle=hal == "farkli")
            except OSError as e:
                sonuc["atlanan"].append({"yol": yol, "neden": f"yazılamadı: {e.strerror or type(e).__name__}"})
                continue
            sonuc["yazilan"].append(yol)
            if yedek:
                sonuc["yedekler"].append(str(yedek))
    try:
        ayar_yolu = _kasa_bagla(ev, kuru)
    except OSError as e:
        ayar_yolu = None
        sonuc["atlanan"].append({"yol": str(ayar.ayar_dosyasi()), "neden": f"yazılamadı: {e.strerror}"})
    if ayar_yolu:
        sonuc["yazilan"].append(ayar_yolu)
    sonuc["durum"] = _durum(ev, hedefler)
    return sonuc


def satirlar(sonuc: dict) -> list[str]:
    """`kur` sonucunun kısa Türkçe özeti (en çok 20 satır)."""
    d = sonuc["durum"]
    kuru = sonuc["kuru"]
    cikti = ["Deneme: hiçbir şey yazılmadı." if kuru else "guvenlik kurulumu"]
    cikti += [f"  {'yazılacak' if kuru else 'yazıldı'}: {y}" for y in sonuc["yazilan"]]
    cikti += [f"  zaten güncel: {y}" for y in sonuc["ayni"]]
    cikti += [f"  atlandı: {a['yol']}: {a['neden']}" for a in sonuc["atlanan"]]
    cikti += [f"  eski dosya saklandı: {y}" for y in sonuc["yedekler"]]
    if any(h["hal"] == "farkli" for h in [d["sarmalayici"], *d["skiller"]]) and not (kuru and sonuc["yazilan"]):
        cikti.append("Farklı dosyaları yenilemek için: "
                     f"cd {shlex.quote(d['paket'])} && python3 -m guvenlik kur --uzerine (eskisi .yedek olur)")
    if not d["path"]["var"]:
        cikti.append(f"PATH'te {d['path']['dizin']} yok; kabuk ayarınıza ekleyin ya da komutu tam yoluyla çalıştırın.")
    if not (kuru and str(ayar.ayar_dosyasi()) in sonuc["yazilan"]):
        cikti.append(f"bellek onayı (cihaz ve yetki eklemek için gerekir): {d['bellek']['onay']}")
    a = d["araclar"]
    if a["gruplar"]:
        cikti.append("Hiçbir güvenlik aracı zorunlu değil. İşe göre seçenekler ve boyutları: guvenlik araclar --kur-komutu")
    if a["resmi_depoda_yok"]:
        cikti.append(f"Resmi depoda olmayan, atlanan araçlar: {', '.join(a['resmi_depoda_yok'])}")
    if kuru:
        cikti.append("Sıradaki adım: gerçekten kurmak için python3 -m guvenlik kur")
    elif d["sarmalayici"]["hal"] == "ayni":
        cikti.append(f"Sıradaki adım: ilk cihazı ekleyin: {ILK_CIHAZ}")
    else:
        cikti.append("Sıradaki adım: guvenlik komutu kurulamadı; önce yukarıdaki nedeni giderin.")
    return cikti
