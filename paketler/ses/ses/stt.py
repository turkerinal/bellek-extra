"""İsteğe bağlı yerel sesten metne (TinyASR) — kurulum, doğrulama ve çözüm çağrısı. Yalnız standart kütüphane.

Yollar TTS'ten ayrıdır (`ses kaldir` bunlara dokunmaz, `ses stt kaldir` TTS'e dokunmaz):
- ayar `<XDG_CONFIG_HOME>/bellek/ses-stt.json`
- veri `<XDG_DATA_HOME>/bellek/ses-stt/` (`libtinyasr.so`, `silero_vad.onnx`, `*.tzf`, `LICENSE`)

TinyASR GPL-3.0-or-later lisanslıdır; kaynak kodu bu depoda tutulmaz, kurulum sırasında sabitlenmiş commit'ten
SHA-256 doğrulamasıyla indirilir, kullanıcının makinesinde `cargo` ile derlenir ve derleme artıkları silinir.
"""
from __future__ import annotations

import gzip
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
import zlib
from datetime import datetime, timezone
from pathlib import Path

from . import _xdg

KAYNAK_URL = "https://raw.githubusercontent.com/dkaraush/tinyasr/{commit}/{yol}"
MODEL_URL = "https://huggingface.co/TelegramMessenger/TinyASR/resolve/{revision}/models/{ad}"
INDIRME_ZAMAN_ASIMI = 60
KAYNAK_AZAMI_BOYUT = 2 * 1024 * 1024
GZIP_AZAMI_BOYUT = 200 * 1024 * 1024
PARCA_BOYUTU = 65536
VAD_GZ_AD = "silero_vad.onnx.gz"
VAD_AD = "silero_vad.onnx"
LIB_AD = "libtinyasr.so"

VARSAYILAN_STT: str | None = "tinyasr"


class SttHata(RuntimeError):
    """Kullanıcıya kısa gösterilecek STT kurulum/çözüm hatası."""


class SttKuruluDegil(SttHata):
    pass


class SttDilHatasi(SttHata):
    pass


def _utcnow() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def stt_config_path() -> Path:
    return _xdg("XDG_CONFIG_HOME", ".config") / "bellek" / "ses-stt.json"


def stt_data_dir() -> Path:
    return _xdg("XDG_DATA_HOME", ".local/share") / "bellek" / "ses-stt"


def kilit_yolu() -> Path:
    return Path(__file__).resolve().parent / "stt_kilit.json"


def isci_yolu() -> Path:
    return Path(__file__).resolve().parent / "stt_isci.py"


def kilit_oku() -> dict:
    return json.loads(kilit_yolu().read_text(encoding="utf-8"))


def stt_load_config() -> dict | None:
    try:
        cfg = json.loads(stt_config_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return cfg if isinstance(cfg, dict) and cfg.get("enabled") is True else None


def dosya_sha256(yol: Path) -> str:
    h = hashlib.sha256()
    with yol.open("rb") as f:
        while True:
            parca = f.read(PARCA_BOYUTU)
            if not parca:
                break
            h.update(parca)
    return h.hexdigest()


def desteklenen_diller(kilit: dict | None = None) -> list[str]:
    k = kilit if kilit is not None else kilit_oku()
    diller: set[str] = set()
    for bilgi in k["modeller"].values():
        diller.update(bilgi.get("diller") or [])
    return sorted(diller)


def dil_paketi_sec(dil: str, kilit: dict | None = None) -> str:
    """Dil kodunu sabitlenmiş öncelik kuralıyla tek bir `.tzf.gz` paketine eşler.

    Birden çok pakette bulunan dillerde sabit öncelik (`stt_kilit.json` -> `oncelik`):
    en -> en-ru-uk.tzf.gz, fa -> fa.tzf.gz, bn -> bn.tzf.gz.
    """
    k = kilit if kilit is not None else kilit_oku()
    kod = dil.strip().lower()
    oncelik = k.get("oncelik") or {}
    if kod in oncelik:
        return oncelik[kod]
    for ad, bilgi in k["modeller"].items():
        if kod in (bilgi.get("diller") or []):
            return ad
    liste = ", ".join(desteklenen_diller(k))
    raise SttDilHatasi(f"desteklenmeyen dil: '{dil}'. Desteklenen diller: {liste}")


def dilleri_coz(dil_metni: str | None) -> list[str]:
    if not dil_metni:
        return ["tr"]
    diller = [d.strip().lower() for d in dil_metni.split(",") if d.strip()]
    return diller or ["tr"]


def indir_ve_dogrula(
    url: str,
    hedef: Path,
    beklenen_sha256: str,
    azami_boyut: int,
    *,
    tam_boyut: int | None = None,
    zaman_asimi: int = INDIRME_ZAMAN_ASIMI,
) -> Path:
    """HTTPS üzerinden akışla indirir, boyut sınırını ve SHA-256 özetini doğrular; hatada dosyayı siler."""
    if not url.startswith("https://"):
        raise SttHata(f"yalnız HTTPS desteklenir: {url}")
    hedef.parent.mkdir(parents=True, exist_ok=True)
    req = urllib.request.Request(url, headers={"User-Agent": "bellek-ses-stt"})
    h = hashlib.sha256()
    toplam = 0
    try:
        with urllib.request.urlopen(req, timeout=zaman_asimi) as yanit:
            cl = yanit.headers.get("Content-Length") if yanit.headers else None
            if cl is not None:
                try:
                    bildirilen = int(cl)
                except ValueError:
                    bildirilen = None
                if bildirilen is not None and bildirilen > azami_boyut:
                    raise SttHata(f"indirme boyut sınırını aşıyor ({bildirilen} > {azami_boyut}): {hedef.name}")
            with hedef.open("wb") as out:
                while True:
                    parca = yanit.read(PARCA_BOYUTU)
                    if not parca:
                        break
                    toplam += len(parca)
                    if toplam > azami_boyut:
                        raise SttHata(f"indirme boyut sınırını aştı (> {azami_boyut} bayt): {hedef.name}")
                    out.write(parca)
                    h.update(parca)
        if tam_boyut is not None and toplam != tam_boyut:
            raise SttHata(f"indirilen boyut uyuşmuyor ({toplam} != {tam_boyut}): {hedef.name}")
        ozet = h.hexdigest()
        if ozet != beklenen_sha256:
            raise SttHata(f"SHA-256 özeti uyuşmuyor: {hedef.name}")
    except Exception:
        hedef.unlink(missing_ok=True)
        if isinstance(sys.exc_info()[1], SttHata):
            raise
        raise SttHata(f"indirme başarısız ({hedef.name}): {sys.exc_info()[1]}") from None
    return hedef


def gzip_ac(gz_yol: Path, hedef: Path, azami_boyut: int = GZIP_AZAMI_BOYUT) -> int:
    """Doğrulanmış .gz dosyasını üst boyut sınırıyla akışla açar; sınır aşılırsa dosyayı siler."""
    hedef.parent.mkdir(parents=True, exist_ok=True)
    toplam = 0
    try:
        with gzip.open(gz_yol, "rb") as src, hedef.open("wb") as dst:
            while True:
                parca = src.read(PARCA_BOYUTU)
                if not parca:
                    break
                toplam += len(parca)
                if toplam > azami_boyut:
                    raise SttHata(f"açılmış dosya boyut sınırını aştı (> {azami_boyut} bayt): {hedef.name}")
                dst.write(parca)
    except Exception:
        hedef.unlink(missing_ok=True)
        if isinstance(sys.exc_info()[1], SttHata):
            raise
        raise SttHata(f"gzip açılamadı ({gz_yol.name}): {sys.exc_info()[1]}") from None
    return toplam


def derle_tinyasr(kaynak_dizini: Path, hedef_dizini: Path, cargo: str) -> Path:
    """TinyASR C-API kitaplığını RUSTFLAGS/RUSTC_WRAPPER temizlenmiş ortamda çevrimdışı derler."""
    env = os.environ.copy()
    for ad in ("RUSTFLAGS", "CARGO_ENCODED_RUSTFLAGS", "RUSTC_WRAPPER", "RUSTC_WORKSPACE_WRAPPER", "CARGO_BUILD_TARGET"):
        env.pop(ad, None)
    cmd = [
        cargo,
        "rustc",
        "--manifest-path",
        str(kaynak_dizini / "Cargo.toml"),
        "--release",
        "--lib",
        "--features",
        "c-api",
        "--crate-type",
        "cdylib",
        "--offline",
        "--target-dir",
        str(hedef_dizini),
    ]
    r = subprocess.run(cmd, env=env, cwd=kaynak_dizini, stdin=subprocess.DEVNULL)  # çağıranın .cargo ayarı okunmasın
    if r.returncode != 0:
        raise SttHata("TinyASR derlemesi başarısız (Rust 1.85+ / edition 2024 gerekir)")
    lib_yol = hedef_dizini / "release" / LIB_AD
    if not lib_yol.is_file():
        raise SttHata(f"derleme çıktısı bulunamadı: {lib_yol}")
    return lib_yol


def _ayari_atomik_yaz(ayar: dict) -> None:
    yol = stt_config_path()
    yol.parent.mkdir(parents=True, exist_ok=True)
    fd, gecici = tempfile.mkstemp(prefix=".ses-stt-", suffix=".tmp", dir=yol.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
            f.write(json.dumps(ayar, ensure_ascii=False, indent=2) + "\n")
        os.replace(gecici, yol)
    except Exception:
        Path(gecici).unlink(missing_ok=True)
        raise


def _kurulu_diller(modeller: list[str], kilit: dict) -> list[str]:
    diller: set[str] = set()
    for ad in modeller:
        bilgi = kilit["modeller"].get(f"{ad}.gz")
        if bilgi:
            diller.update(bilgi.get("diller") or [])
    return sorted(diller)


def stt_kur(dil: str = "tr", *, indirici=None, derleyici=None) -> dict:
    """TinyASR kitaplığını ve istenen dil paketlerini kurar; kurulu olanları yeniden indirmez."""
    kilit = kilit_oku()
    istenen_diller = dilleri_coz(dil)
    istenen_gz: list[str] = []
    for d in istenen_diller:
        gz_ad = dil_paketi_sec(d, kilit)
        if gz_ad not in istenen_gz:
            istenen_gz.append(gz_ad)

    veri = stt_data_dir()
    cfg = stt_load_config()
    lib_yol = veri / LIB_AD
    vad_yol = veri / VAD_AD
    ayni_commit = cfg is not None and cfg.get("commit") == kilit["commit"]
    ayni_rev = cfg is not None and cfg.get("revision") == kilit["revision"]

    lib_tamam = (
        ayni_commit
        and lib_yol.is_file()
        and isinstance(cfg.get("lib_sha256"), str)
        and dosya_sha256(lib_yol) == cfg.get("lib_sha256")
    )
    vad_tamam = ayni_rev and vad_yol.is_file()

    indirilecek_gz = [gz for gz in istenen_gz if not (ayni_rev and (veri / gz[:-3]).is_file())]

    cargo = None
    if not lib_tamam:
        cargo = shutil.which("cargo")
        if not cargo:
            raise SttHata("cargo bulunamadı (Rust 1.85+ gerekir); hiçbir dosya indirilmedi")

    indir = indirici or indir_ve_dogrula
    derle = derleyici or derle_tinyasr

    mevcut_modeller = []
    if cfg and ayni_rev:
        mevcut_modeller = [m for m in (cfg.get("models") or []) if (veri / m).is_file()]

    if lib_tamam and vad_tamam and not indirilecek_gz:
        return cfg

    veri.parent.mkdir(parents=True, exist_ok=True)
    hazirlik = Path(tempfile.mkdtemp(prefix=".ses-stt-hazirlik-", dir=veri.parent))
    try:
        yeni_lib_yol: Path | None = None
        yeni_lib_sha = cfg["lib_sha256"] if lib_tamam and cfg else ""
        lisans_dosyalari: list[tuple[Path, str]] = []

        if not lib_tamam:
            print("ses stt: TinyASR (GPL-3.0-or-later) kaynakları indiriliyor ve yerelde derleniyor…",
                  file=sys.stderr, flush=True)
            kaynak_koku = hazirlik / "kaynak"
            for rel, sha in kilit["kaynak"].items():
                url = KAYNAK_URL.format(commit=kilit["commit"], yol=rel)
                indir(url, kaynak_koku / rel, sha, KAYNAK_AZAMI_BOYUT)
            yeni_lib_yol = derle(kaynak_koku, hazirlik / "target", cargo)
            yeni_lib_sha = dosya_sha256(yeni_lib_yol)
            for lad in ("LICENSE", "LICENSE-EXCEPTION.md"):
                lp = kaynak_koku / lad
                if lp.is_file():
                    lisans_dosyalari.append((lp, lad))

        yeni_vad_yol: Path | None = None
        if not vad_tamam:
            print(f"ses stt: {VAD_AD} indiriliyor…", file=sys.stderr, flush=True)
            bilgi = kilit["modeller"][VAD_GZ_AD]
            gz_hedef = hazirlik / VAD_GZ_AD
            url = MODEL_URL.format(revision=kilit["revision"], ad=VAD_GZ_AD)
            indir(url, gz_hedef, bilgi["sha256"], bilgi["boyut"], tam_boyut=bilgi["boyut"])
            yeni_vad_yol = hazirlik / VAD_AD
            gzip_ac(gz_hedef, yeni_vad_yol)
            gz_hedef.unlink(missing_ok=True)

        yeni_modeller: list[tuple[Path, str]] = []
        for gz_ad in indirilecek_gz:
            model_ad = gz_ad[:-3]
            bilgi = kilit["modeller"][gz_ad]
            mb = bilgi["boyut"] / (1024 * 1024)
            print(f"ses stt: {model_ad} indiriliyor ({mb:.1f} MB)…", file=sys.stderr, flush=True)
            gz_hedef = hazirlik / gz_ad
            url = MODEL_URL.format(revision=kilit["revision"], ad=gz_ad)
            indir(url, gz_hedef, bilgi["sha256"], bilgi["boyut"], tam_boyut=bilgi["boyut"])
            acik_hedef = hazirlik / model_ad
            gzip_ac(gz_hedef, acik_hedef)
            gz_hedef.unlink(missing_ok=True)
            yeni_modeller.append((acik_hedef, model_ad))

        veri.mkdir(parents=True, exist_ok=True)
        if yeni_lib_yol is not None:
            os.replace(yeni_lib_yol, lib_yol)
            for src_l, ad_l in lisans_dosyalari:
                os.replace(src_l, veri / ad_l)
        if yeni_vad_yol is not None:
            os.replace(yeni_vad_yol, vad_yol)
        for src_m, ad_m in yeni_modeller:
            os.replace(src_m, veri / ad_m)

        tum_modeller = sorted(set(mevcut_modeller) | {ad_m for _, ad_m in yeni_modeller})
        yeni_ayar = {
            "enabled": True,
            "commit": kilit["commit"],
            "revision": kilit["revision"],
            "lib": str(lib_yol),
            "lib_sha256": yeni_lib_sha,
            "vad": str(vad_yol),
            "models": tum_modeller,
            "languages": _kurulu_diller(tum_modeller, kilit),
            "installed": _utcnow(),
        }
        _ayari_atomik_yaz(yeni_ayar)
        return yeni_ayar
    finally:
        shutil.rmtree(hazirlik, ignore_errors=True)


def stt_durum() -> dict:
    cfg = stt_load_config()
    veri = stt_data_dir()
    if cfg is None:
        return {
            "enabled": False,
            "ready": False,
            "config": str(stt_config_path()),
            "data_dir": str(veri),
            "models": [],
            "languages": [],
        }
    lib_yol = Path(cfg.get("lib", veri / LIB_AD))
    vad_yol = Path(cfg.get("vad", veri / VAD_AD))
    lib_ok = lib_yol.is_file() and dosya_sha256(lib_yol) == cfg.get("lib_sha256")
    vad_ok = vad_yol.is_file()
    modeller = [m for m in (cfg.get("models") or []) if (veri / m).is_file()]
    kilit = kilit_oku()
    diller = _kurulu_diller(modeller, kilit)
    return {
        "enabled": True,
        "ready": bool(lib_ok and vad_ok and modeller),
        "lib_ok": lib_ok,
        "vad_ok": vad_ok,
        "config": str(stt_config_path()),
        "data_dir": str(veri),
        "commit": cfg.get("commit"),
        "revision": cfg.get("revision"),
        "models": modeller,
        "languages": diller,
    }


def stt_kaldir() -> list[str]:
    silinen: list[str] = []
    ayar = stt_config_path()
    if ayar.exists():
        ayar.unlink()
        silinen.append(str(ayar))
    veri = stt_data_dir()
    if veri.exists():
        shutil.rmtree(veri)
        silinen.append(str(veri))
    return silinen


def _varsayilan_is_parcacigi() -> int:
    return min(4, os.cpu_count() or 1)


def _model_sec_cozum(dil: str | None, cfg: dict, kilit: dict, veri: Path) -> tuple[str, Path]:
    kurulu_modeller = [m for m in (cfg.get("models") or []) if (veri / m).is_file()]
    if not kurulu_modeller:
        raise SttKuruluDegil("kurulu STT dil modeli yok (kurmak için: ses stt kur)")
    if dil is None:
        kurulu_diller = _kurulu_diller(kurulu_modeller, kilit)
        secilen_dil = "tr" if "tr" in kurulu_diller else kurulu_diller[0]
    else:
        secilen_dil = dil.strip().lower()
        dil_paketi_sec(secilen_dil, kilit)  # bilinmeyen dilse desteklenenleri yazıp çıkar

    oncelikli = dil_paketi_sec(secilen_dil, kilit)[:-3]
    if oncelikli in kurulu_modeller:
        return secilen_dil, veri / oncelikli
    for m in kurulu_modeller:
        bilgi = kilit["modeller"].get(f"{m}.gz") or {}
        if secilen_dil in (bilgi.get("diller") or []):
            return secilen_dil, veri / m
    raise SttDilHatasi(f"'{secilen_dil}' dili kurulu değil (kurmak için: ses stt kur --dil {secilen_dil})")


def stt_coz(
    dosya: str,
    *,
    dil: str | None = None,
    is_parcacigi: int | None = None,
    sozcukler: bool = False,
    isci_komut: list[str] | None = None,
    zaman_asimi: float | None = None,
) -> dict:
    """Ses dosyasını kısa ömürlü alt süreçte çözer; bitince RAM sisteme geri verilir."""
    cfg = stt_load_config()
    if cfg is None:
        raise SttKuruluDegil("STT kurulu değil (kurmak için: ses stt kur)")
    veri = stt_data_dir()
    lib_yol = Path(cfg.get("lib", veri / LIB_AD))
    vad_yol = Path(cfg.get("vad", veri / VAD_AD))
    if not lib_yol.is_file() or dosya_sha256(lib_yol) != cfg.get("lib_sha256"):
        raise SttHata("libtinyasr.so eksik veya SHA-256 özeti uyuşmuyor (yeniden kurun: ses stt kur)")
    if not vad_yol.is_file():
        raise SttHata("silero_vad.onnx eksik (yeniden kurun: ses stt kur)")

    kilit = kilit_oku()
    secilen_dil, model_yol = _model_sec_cozum(dil, cfg, kilit, veri)

    ses_yol = Path(dosya).resolve()
    if not ses_yol.is_file():
        raise SttHata(f"ses dosyası bulunamadı: {dosya}")

    threads = max(1, _varsayilan_is_parcacigi() if is_parcacigi is None else int(is_parcacigi))
    cmd = list(isci_komut) if isci_komut is not None else [sys.executable, "-I", str(isci_yolu())]
    cmd += [
        "--lib", str(lib_yol),
        "--model", str(model_yol),
        "--vad", str(vad_yol),
        "--dil", secilen_dil,
        "--is-parcacigi", str(threads),
        "--dosya", str(ses_yol),
    ]
    if sozcukler:
        cmd.append("--sozcukler")

    try:
        r = subprocess.run(cmd, capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=zaman_asimi)
    except subprocess.TimeoutExpired:
        raise SttHata(f"STT çözümü {zaman_asimi:g} saniyede bitmedi") from None
    if r.returncode < 0:
        raise SttHata(f"STT işçisi sinyalle sonlandı (sinyal {-r.returncode})")
    if r.returncode != 0:
        satirlar = [s.strip() for s in (r.stderr or "").splitlines() if s.strip()]
        mesaj = satirlar[-1] if satirlar else "STT çözümü başarısız"
        raise SttHata(mesaj)
    try:
        sonuc = json.loads(r.stdout)
    except ValueError:
        raise SttHata("STT işçisi geçersiz yanıt döndürdü") from None
    if not isinstance(sonuc, dict) or "text" not in sonuc:
        raise SttHata("STT işçisi eksik yanıt döndürdü")
    return sonuc


def _tinyasr_onkosul() -> list[str]:
    uyarilar: list[str] = []
    cfg = stt_load_config()
    veri = stt_data_dir()
    kilit = kilit_oku()
    lib_yol = veri / LIB_AD
    lib_tamam = (
        cfg is not None
        and cfg.get("commit") == kilit["commit"]
        and lib_yol.is_file()
        and isinstance(cfg.get("lib_sha256"), str)
        and dosya_sha256(lib_yol) == cfg.get("lib_sha256")
    )
    if not lib_tamam and not shutil.which("cargo"):
        uyarilar.append("cargo bulunamadı (Rust 1.85+ gerekir)")
    if not shutil.which("ffmpeg"):
        uyarilar.append("ffmpeg bulunamadı (ses stt coz için gerekir)")
    return uyarilar


STT_MOTORLARI: dict[str, dict[str, object]] = {
    "tinyasr": {
        "kur": stt_kur,
        "coz": stt_coz,
        "durum": stt_durum,
        "kaldir": stt_kaldir,
        "onkosul": _tinyasr_onkosul,
    },
}


def stt_motoru(ad: str | None = None) -> dict[str, object]:
    """Kayıtlı STT motorunu döndürür; `ad` verilmezse `VARSAYILAN_STT` (None ise 'tinyasr') kullanılır."""
    hedef = ("tinyasr" if VARSAYILAN_STT is None else VARSAYILAN_STT) if ad is None else ad
    motor = STT_MOTORLARI.get(hedef)
    if motor is None:
        kayitli = ", ".join(sorted(STT_MOTORLARI)) or "-"
        raise SttHata(f"bilinmeyen STT motoru: '{hedef}' (kayıtlı: {kayitli})")
    return motor


def stt_onkosul_denetle(ad: str | None = None) -> list[str]:
    motor = stt_motoru(ad)
    fn = motor.get("onkosul")
    return list(fn()) if callable(fn) else []
