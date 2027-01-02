from __future__ import annotations

import json
import os
import re
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

from . import STT_MODEL, _xdg

PROFIL_ANAHTARLARI = ("dictationEnabled", "sttLanguage")
VARSAYILANLAR = {
    "dictationEnabled": True,
    "sttProvider": "local",
    "sttServerUrl": "",
    "sttEndpointPath": "",
    "sttKeyProvider": "",
    "sttModel": "",
    "sttLanguage": "",
}
CANLI_DOSYA_SURUMU = (2, 8, 1)
DOGRULAMA_SN = 8.0
ISTEK_SN = 4.0


class OpenChamberHata(RuntimeError):
    pass


class Bekliyor(OpenChamberHata):
    pass


def veri_dizini() -> Path:
    v = os.environ.get("OPENCHAMBER_DATA_DIR", "").strip()
    return Path(v) if os.path.isabs(v) else _xdg("XDG_CONFIG_HOME", ".config") / "openchamber"


def ayar_yolu() -> Path:
    return veri_dizini() / "settings.json"


def tercih_yolu() -> Path:
    return veri_dizini() / "preferences.json"


def kayit_yolu() -> Path:
    return _xdg("XDG_CONFIG_HOME", ".config") / "bellek" / "ses-openchamber.json"


def istenen(port: int, dil: str = "tr") -> dict:
    return {
        "dictationEnabled": True,
        "sttProvider": "openai-compatible",
        "sttServerUrl": f"http://127.0.0.1:{int(port)}/v1",
        "sttEndpointPath": "",
        "sttKeyProvider": "",
        "sttModel": STT_MODEL,
        "sttLanguage": dil,
    }


def _oku(yol: Path) -> dict:
    try:
        veri = json.loads(yol.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as e:
        raise OpenChamberHata(f"{yol.name} okunamadı ({type(e).__name__}); dokunulmadı") from None
    if not isinstance(veri, dict):
        raise OpenChamberHata(f"{yol.name} beklenen biçimde değil; dokunulmadı")
    return veri


def _yaz(yol: Path, veri: dict) -> None:
    hedef = yol.resolve()
    hedef.parent.mkdir(parents=True, exist_ok=True)
    fd, gecici = tempfile.mkstemp(prefix=f".{hedef.name}.ses-", dir=hedef.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
            f.write(json.dumps(veri, ensure_ascii=False, indent=2) + "\n")
            f.flush()
            os.fsync(f.fileno())
        if hedef.is_file():
            os.chmod(gecici, hedef.stat().st_mode & 0o777)
        os.replace(gecici, hedef)
    except BaseException:
        Path(gecici).unlink(missing_ok=True)
        raise


def kayit() -> dict:
    try:
        return _oku(kayit_yolu())
    except OpenChamberHata:
        return {}


def mevcut() -> dict:
    ayar = _oku(ayar_yolu())
    degerler = {k: ayar[k] for k in VARSAYILANLAR if k in ayar}
    alanlar = _oku(tercih_yolu()).get("fields")
    if isinstance(alanlar, dict):
        for k in PROFIL_ANAHTARLARI:
            alan = alanlar.get(k)
            if isinstance(alan, dict) and "value" in alan:
                degerler[k] = alan["value"]
    return degerler


def _farkli(degerler: dict, hedef: dict) -> dict:
    return {k: v for k, v in hedef.items() if degerler.get(k, VARSAYILANLAR[k]) != v}


def _portlar() -> list[int]:
    portlar = []
    masaustu = _oku(ayar_yolu()).get("desktopLocalPort")
    if isinstance(masaustu, int) and not isinstance(masaustu, bool) and 0 < masaustu < 65536:
        portlar.append(masaustu)
    for p in sorted((veri_dizini() / "run").glob("openchamber-*.json")):
        m = re.fullmatch(r"openchamber-(\d{1,5})", p.stem)
        if m and 0 < int(m.group(1)) < 65536 and int(m.group(1)) not in portlar:
            portlar.append(int(m.group(1)))
    return portlar


def _istek(port: int, yol: str, govde: dict | None = None) -> tuple[str, dict]:
    veri = None if govde is None else json.dumps(govde).encode("utf-8")
    istek = urllib.request.Request(
        f"http://127.0.0.1:{int(port)}{yol}", data=veri, method="GET" if govde is None else "PUT",
        headers={"Content-Type": "application/json"} if veri is not None else {},
    )
    acici = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with acici.open(istek, timeout=ISTEK_SN) as yanit:
            sonuc = json.loads(yanit.read())
        return "ok", sonuc if isinstance(sonuc, dict) else {}
    except urllib.error.HTTPError as e:
        e.close()
        return f"HTTP {e.code}", {}
    except ValueError:
        return "geçersiz yanıt", {}
    except OSError as e:
        neden = getattr(e, "reason", e)
        if isinstance(neden, ConnectionRefusedError):
            return "kapali", {}
        return f"yanıt yok ({type(neden).__name__})", {}


def _surum(port: int) -> tuple[int, ...]:
    _, d = _istek(port, "/health")
    m = re.match(r"(\d+)\.(\d+)\.(\d+)", str(d.get("openchamberVersion") or ""))
    return tuple(int(x) for x in m.groups()) if m else ()


def _dosyaya_yaz(degisen: dict, *, tercih_de: bool) -> None:
    ayar = _oku(ayar_yolu())
    tercihler = _oku(tercih_yolu()) if tercih_de else {}
    alanlar = tercihler.get("fields")
    simdi = int(time.time() * 1000)
    tercih_degisti = False
    for k, v in degisen.items():
        if v is None:
            ayar.pop(k, None)
        else:
            ayar[k] = v
        if k in PROFIL_ANAHTARLARI and isinstance(alanlar, dict):
            tercih_degisti = True
            if v is None:
                alanlar.pop(k, None)
            else:
                alanlar[k] = {"value": v, "updatedAt": simdi}
    try:
        if tercih_degisti:
            _yaz(tercih_yolu(), tercihler)
        _yaz(ayar_yolu(), ayar)
    except OSError as e:
        raise OpenChamberHata(f"ayar dosyası yazılamadı ({type(e).__name__})") from None


def _yerlesti(degisen: dict) -> bool:
    son = time.monotonic() + DOGRULAMA_SN
    hedef = {k: VARSAYILANLAR[k] if v is None else v for k, v in degisen.items()}
    while True:
        if not _farkli(mevcut(), hedef):
            return True
        if time.monotonic() >= son:
            return False
        time.sleep(0.25)


def _yazdir(degisen: dict) -> str:
    engel = None
    canli_dosya = False
    for port in _portlar():
        govde = {k: VARSAYILANLAR[k] if v is None else v for k, v in degisen.items()}
        sonuc, _ = _istek(port, "/api/config/settings", govde)
        if sonuc == "ok":
            if not _yerlesti(degisen):
                raise OpenChamberHata("OpenChamber ayarı kabul etti ama kaydetmedi")
            return "uygulama"
        if sonuc == "kapali":
            continue
        surum = _surum(port)
        if sonuc == "HTTP 404" and not surum:
            continue
        engel = sonuc
        canli_dosya = surum >= CANLI_DOSYA_SURUMU
        break
    if engel and not canli_dosya:
        raise Bekliyor(f"OpenChamber açık ama ayar ucu {engel} döndü; dosyaya dokunulmadı")
    _dosyaya_yaz(degisen, tercih_de=not engel)
    if engel:
        time.sleep(2.0)
    if not _yerlesti(degisen):
        raise OpenChamberHata("OpenChamber ayarı geri aldı; uygulama kapalıyken yeniden deneyin")
    return "dosya"


def _otomatik_kapali() -> str | None:
    if os.environ.get("BELLEK_OPENCHAMBER", "").strip() == "0":
        return "BELLEK_OPENCHAMBER=0"
    try:
        motor = _oku(_xdg("XDG_CONFIG_HOME", ".config") / "bellek" / "openchamber.json")
    except OpenChamberHata:
        motor = {}
    if motor.get("otomatik") is False:
        return "bellek'te OpenChamber ayarı kapalı"
    if kayit().get("otomatik") is False:
        return "sizin isteğinizle geri alınmıştı"
    return None


def durum(port: int) -> dict:
    if not ayar_yolu().is_file():
        return {"kurulu": False, "bagli": False, "degerler": {}}
    try:
        degerler = mevcut()
    except OpenChamberHata as e:
        return {"kurulu": True, "bagli": False, "degerler": {}, "neden": str(e)}
    hedef = istenen(port)
    for k in ("sttLanguage", "sttKeyProvider"):
        hedef.pop(k)
    return {"kurulu": True, "bagli": not _farkli(degerler, hedef), "degerler": degerler}


def uygula(port: int, dil: str = "tr", *, zorla: bool = False) -> dict:
    if not ayar_yolu().is_file():
        return {"durum": "yok"}
    if not zorla and (kapali := _otomatik_kapali()):
        return {"durum": "kapali", "neden": kapali}
    try:
        degerler = mevcut()
        hedef = istenen(port, dil)
        eski_kayit = kayit()
        yazilan = eski_kayit.get("hedef") if isinstance(eski_kayit.get("hedef"), dict) else {}
        onceki = eski_kayit.get("onceki") if isinstance(eski_kayit.get("onceki"), dict) else {}
        bizim = {k: v for k, v in yazilan.items() if k in VARSAYILANLAR}
        degisen = _farkli(degerler, hedef)
        if not degisen:
            return {"durum": "zaten"}
        if not zorla and bizim and _farkli(degerler, bizim):
            return {"durum": "kullanici", "degerler": degerler}
        yeni_onceki = {k: v for k, v in onceki.items() if k in hedef and k not in _farkli(degerler, bizim)}
        for k in degisen:
            if k not in yeni_onceki:
                yeni_onceki[k] = degerler.get(k)
        _yaz(kayit_yolu(), {"hedef": hedef, "onceki": yeni_onceki,
                            "tarih": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())})
        try:
            yol = _yazdir(degisen)
        except OpenChamberHata:
            if eski_kayit:
                _yaz(kayit_yolu(), eski_kayit)
            else:
                kayit_yolu().unlink(missing_ok=True)
            raise
    except Bekliyor as e:
        return {"durum": "bekliyor", "neden": str(e)}
    except (OpenChamberHata, OSError) as e:
        return {"durum": "hata", "neden": str(e)}
    return {"durum": "yazildi", "yol": yol, "yeni": degisen, "eski": {k: degerler.get(k) for k in degisen}}


def geri_al(*, kalici: bool) -> dict:
    eski_kayit = kayit()
    hedef = eski_kayit.get("hedef")
    onceki = eski_kayit.get("onceki")
    if not isinstance(hedef, dict) or not isinstance(onceki, dict):
        if kalici and ayar_yolu().is_file():
            _yaz(kayit_yolu(), {"otomatik": False})
        return {"durum": "kayit-yok"}
    try:
        degerler = mevcut() if ayar_yolu().is_file() else None
        if degerler is not None:
            degisen = {k: v for k, v in onceki.items()
                       if k in VARSAYILANLAR and degerler.get(k, VARSAYILANLAR[k]) == hedef.get(k)}
            if degisen:
                _yazdir(degisen)
        if kalici:
            _yaz(kayit_yolu(), {"otomatik": False})
        else:
            kayit_yolu().unlink(missing_ok=True)
    except Bekliyor as e:
        return {"durum": "bekliyor", "neden": str(e)}
    except (OpenChamberHata, OSError) as e:
        return {"durum": "hata", "neden": str(e)}
    if degerler is None or not degisen:
        return {"durum": "kullanici"}
    return {"durum": "geri-alindi", "yeni": degisen}


def _degerler_metni(d: dict) -> str:
    return ", ".join(f"{k}={'(yoktu)' if v is None else json.dumps(v, ensure_ascii=False)}" for k, v in sorted(d.items()))


def metin(r: dict, komut: str = "ses openchamber uygula") -> str:
    d = r["durum"]
    if d == "kayit-yok":
        return "OpenChamber: geri alınacak bir değişiklik yok"
    if d == "yazildi":
        return ("OpenChamber: mikrofonla yazdırma TinyASR'a bağlandı\n"
                f"  önceki değerler: {_degerler_metni(r['eski'])}\n"
                "  geri almak için: ses openchamber geri-al")
    if d == "zaten":
        return "OpenChamber: mikrofonla yazdırma zaten TinyASR'a bağlı"
    if d == "yok":
        return "OpenChamber: ayar dosyası yok, atlandı (sonradan kurarsanız: ses openchamber uygula)"
    if d == "kapali":
        return f"OpenChamber: otomatik ayar kapalı ({r['neden']}); bağlamak için: ses openchamber uygula"
    if d == "kullanici":
        return "OpenChamber: ayarı sonradan siz değiştirmişsiniz, dokunulmadı; TinyASR'a bağlamak için: ses openchamber uygula"
    if d == "geri-alindi":
        return f"OpenChamber: önceki ayara dönüldü: {_degerler_metni(r['yeni'])}"
    if d == "hazir-degil":
        return f"OpenChamber: bağlanmadı, {r['neden']}; `ses durum` ile bakın, sonra: {komut}"
    if d == "bekliyor":
        return f"OpenChamber: {r['neden']}; uygulamayı kapatıp yeniden deneyin: {komut}"
    return f"OpenChamber: ayar yazılamadı: {r.get('neden')}"
