"""İsteğe bağlı yerel ses arşivi (yalnız stdlib): Telegram'dan gelen özgün sesleri ve transkriptleri saklar.

Ayar (`ayar.json`, `ses.arsiv`):
    "ses": {"arsiv": {"acik": true, "dizin": "~/.local/share/ses-arsivi"}}
Blok yoksa ya da `acik` false ise arşiv tamamen kapalıdır. Gölge STT'den bağımsızdır.

Güvenlik:
- Dizin `~/.local/share/telegram-yonlendirici`, `~/.local/state`, `~/.config` altında, bir git deposunun
  içinde ya da `/tmp` altında ise arşivleme yapılmaz (cihaz yedeği o dizinleri GitHub'a yollar).
- Dizin 0700, dosyalar 0600 izinle atomik yazılır.
- PIN/kod içeren sesler ya da uzak onay kodu beklenirken gelen sesler saklanmaz; sonradan kod tespit
  edilirse yazılmış kayıt ve ses dosyası silinir. Metinler `_maskele` ile yazılır.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

from . import ayar as A
from . import isaret as ISARET
from . import ses as SES
from .opencode import _maskele

VARSAYILAN_DIZIN = "~/.local/share/ses-arsivi"
DIZIN_DOSYASI = "dizin.jsonl"
BOYUT_UYARI_DOSYASI = ".boyut_uyari"
BOYUT_UYARI_BAYT = 1024 * 1024 * 1024  # 1 GiB
_TMP_KOK = Path("/tmp")
_KILIT = threading.RLock()

_AYIRICILI_RAKAM_RE = re.compile(r"(?<!\d)\d(?:[\s.,:/-]?\d){3,}(?!\d)")
_TEK_HANE_SOZ = r"(?:sifir|bir|iki|uc|dort|bes|alti|yedi|sekiz|dokuz)"
_UC_SAYI_SOZ_RE = re.compile(rf"(?<!\w){_TEK_HANE_SOZ}(?:[\s,.:;-]+{_TEK_HANE_SOZ}){{2,}}(?!\w)")
_MIME_UZANTI = {
    "audio/ogg": "ogg",
    "audio/opus": "ogg",
    "audio/mpeg": "mp3",
    "audio/mp3": "mp3",
    "audio/mp4": "m4a",
    "audio/m4a": "m4a",
    "audio/x-m4a": "m4a",
    "audio/aac": "aac",
    "audio/wav": "wav",
    "audio/x-wav": "wav",
    "audio/flac": "flac",
    "audio/webm": "webm",
    "video/mp4": "mp4",
    "video/webm": "webm",
}


def arsiv_ayari(ayar: dict) -> dict | None:
    """Etkin arşiv ayarını döndürür; `ses.arsiv` yoksa ya da kapalıysa None."""
    ses = ayar.get("ses") if isinstance(ayar, dict) else None
    if not isinstance(ses, dict):
        return None
    a = ses.get("arsiv")
    if a is True:
        a = {}
    if not isinstance(a, dict):
        return None
    if not a.get("acik", True):
        return None
    dizin = a.get("dizin")
    if not isinstance(dizin, str) or not dizin.strip():
        dizin = VARSAYILAN_DIZIN
    return {"acik": True, "dizin": dizin}


def yasak_dizin_nedeni(dizin: str | Path) -> str | None:
    """Dizin yasak bir konumdaysa nedenini, güvenliyse None döndürür."""
    hedef = Path(os.path.expanduser(str(dizin))).resolve()
    ev = Path.home().resolve()
    xdg_config = Path(os.environ.get("XDG_CONFIG_HOME") or ev / ".config").resolve()
    xdg_state = Path(os.environ.get("XDG_STATE_HOME") or ev / ".local/state").resolve()
    xdg_data = Path(os.environ.get("XDG_DATA_HOME") or ev / ".local/share").resolve()
    yasaklar: list[tuple[Path, str]] = [
        (ev / ".local/share/telegram-yonlendirici", "~/.local/share/telegram-yonlendirici"),
        (xdg_data / "telegram-yonlendirici", "XDG_DATA_HOME/telegram-yonlendirici"),
        (ev / ".local/state", "~/.local/state"),
        (xdg_state, "XDG_STATE_HOME"),
        (ev / ".config", "~/.config"),
        (xdg_config, "XDG_CONFIG_HOME"),
    ]
    if _TMP_KOK is not None:
        yasaklar.append((_TMP_KOK.resolve(), "/tmp"))
    for kok, ad in yasaklar:
        if hedef == kok or hedef.is_relative_to(kok):
            return f"{ad} altında"
    for p in (hedef, *hedef.parents):
        if (p / ".git").exists():
            return "git deposu içinde"
    return None


def kod_iceriyor(metin: str | None) -> bool:
    """Metin PIN, onay kodu, 4+ rakam dizisi (yalın yıl 19xx/20xx hariç) ya da 3+ tek haneli sayı sözcüğü içeriyor mu?"""
    if not metin or not isinstance(metin, str):
        return False
    if SES.pin_iceriyor(metin) or ISARET._YALIN_KOD_RE.fullmatch(metin):
        return True
    for m in _AYIRICILI_RAKAM_RE.finditer(metin):
        parca = m.group(0)
        rakamlar = re.sub(r"\D", "", parca)
        if len(rakamlar) >= 4:
            if len(rakamlar) == 4 and parca == rakamlar and rakamlar[:2] in ("19", "20"):
                continue
            return True
    katli = metin.replace("\u0307", "").translate(SES._TR_SES_KATLA).lower()
    return bool(_UC_SAYI_SOZ_RE.search(katli))


def uzak_onay_kod_bekliyor(uzak_onay, sohbet) -> bool:
    """Sohbette uzak onay kodu ya da PIN adımı bekleniyor mu?"""
    if uzak_onay is None:
        return False
    try:
        if uzak_onay._acik_adimlar(sohbet):
            return True
        with uzak_onay.kilit:
            pin = uzak_onay.pin_bekleyen.get(sohbet)
            if pin and time.time() < pin[1]:
                return True
        if uzak_onay.izinli(sohbet) and uzak_onay._acik_kod_istegi_var():
            return True
    except Exception:  # noqa: BLE001
        return True  # denetlenemiyorsa saklama
    return False


def _uzanti(ses_obj: dict | None, ses_turu: str = "voice") -> str:
    if isinstance(ses_obj, dict):
        ad = ses_obj.get("file_name")
        if isinstance(ad, str) and "." in ad:
            uz = ad.rsplit(".", 1)[1].strip().lower()
            if uz.isascii() and uz.isalnum() and 1 <= len(uz) <= 6:
                return uz
        mime = str(ses_obj.get("mime_type") or "").split(";", 1)[0].strip().lower()
        if mime in _MIME_UZANTI:
            return _MIME_UZANTI[mime]
    if ses_turu == "video_note":
        return "mp4"
    return "ogg"


def _dizin_hazirla(dizin: Path) -> None:
    dizin.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(dizin, 0o700)


def _satirlari_oku(yol: Path) -> list[tuple[dict | None, str]]:
    if not yol.is_file():
        return []
    sonuc: list[tuple[dict | None, str]] = []
    for ham in yol.read_text(encoding="utf-8", errors="replace").splitlines():
        if not ham.strip():
            continue
        try:
            v = json.loads(ham)
        except ValueError:
            sonuc.append((None, ham))
            continue
        if isinstance(v, dict):
            sonuc.append((v, ham))
        else:
            sonuc.append((None, ham))
    return sonuc


def _satirlari_yaz(yol: Path, satirlar: list[tuple[dict | None, str]]) -> None:
    parcalar = []
    for veri, ham in satirlar:
        parcalar.append(json.dumps(veri, ensure_ascii=False) if veri is not None else ham)
    icerik = ("\n".join(parcalar) + "\n") if parcalar else ""
    A._atomik_bayt_yaz(yol, icerik.encode("utf-8"), mod=0o600)


def _metin_kaydi(metin: str | None, sn: float | None, tepe_mb: float | None, cikis: int) -> dict:
    return {
        "metin": _maskele(metin) if isinstance(metin, str) else metin,
        "sn": None if sn is None else round(float(sn), 3),
        "tepe_mb": None if tepe_mb is None else round(float(tepe_mb), 1),
        "cikis": int(cikis),
    }


def _toplam_bayt(dizin: Path) -> int:
    toplam = 0
    try:
        for p in dizin.iterdir():
            if p.name.startswith("."):
                continue
            try:
                if p.is_file():
                    toplam += p.stat().st_size
            except OSError:
                continue
    except OSError:
        pass
    return toplam


def _boyut_uyarisi_gonder(dizin: Path, toplam: int, uyari_yaz, gunluk) -> None:
    if uyari_yaz is None:
        return
    isaret = dizin / BOYUT_UYARI_DOSYASI
    if isaret.exists():
        return
    gb = toplam / (1024.0 ** 3)
    try:
        uyari_yaz(f"ℹ️ Ses arşivi 1 GB'ı aştı ({gb:.2f} GB); hiçbir dosya silinmedi.")
    except Exception as e:  # noqa: BLE001
        if gunluk:
            gunluk("ses arşivi boyut uyarısı gönderilemedi:", type(e).__name__)
        return
    with _KILIT:
        try:
            veri = json.dumps({
                "tarih": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
                "bayt": toplam,
            }, ensure_ascii=False).encode("utf-8")
            A._atomik_bayt_yaz(isaret, veri, mod=0o600)
        except OSError as e:
            if gunluk:
                gunluk("ses arşivi boyut işareti yazılamadı:", type(e).__name__)


def arsive_kaydet(
    ayar: dict,
    veri: bytes,
    *,
    model_adi: str,
    metin: str,
    sn: float | None,
    tepe_mb: float | None = None,
    cikis: int = 0,
    ses_obj: dict | None = None,
    mid: int | None = None,
    tarih: int | float | None = None,
    sure_sn: float | None = None,
    ses_turu: str = "voice",
    kod_bekliyor: bool = False,
    ek_metinler: dict | None = None,
    uyari_yaz=None,
    gunluk=None,
) -> dict | None:
    """Özgün ses baytlarını ve ilk model sonucunu arşive yazar. Kapalı/yasak/PIN ise None döner; istisna sızmaz."""
    a = arsiv_ayari(ayar)
    if a is None:
        return None
    if kod_bekliyor or kod_iceriyor(metin):
        return None
    try:
        yasak = yasak_dizin_nedeni(a["dizin"])
        if yasak:
            if gunluk:
                gunluk("ses arşivi atlandı (yasak dizin):", yasak)
            return None
        dizin = Path(os.path.expanduser(a["dizin"])).resolve()
        sha = hashlib.sha256(veri).hexdigest()
        fuid = (ses_obj or {}).get("file_unique_id") or None
        uyari_toplam: int | None = None

        with _KILIT:
            _dizin_hazirla(dizin)
            dizin_yol = dizin / DIZIN_DOSYASI
            satirlar = _satirlari_oku(dizin_yol)
            for k, _ in satirlar:
                if k is None:
                    continue
                if k.get("sha256") == sha or (fuid and k.get("file_unique_id") == fuid):
                    mevcut_ad = str(k.get("dosya") or "")
                    return {
                        "dizin": dizin,
                        "dosya": dizin / mevcut_ad if mevcut_ad else dizin,
                        "sha256": str(k.get("sha256") or sha),
                        "yeni": False,
                    }

            zaman_ts = float(tarih) if isinstance(tarih, (int, float)) and tarih > 0 else time.time()
            dt = datetime.fromtimestamp(zaman_ts, tz=timezone.utc).astimezone()
            dosya_adi = f"{dt.strftime('%Y-%m-%dT%H%M%S')}_{sha[:12]}.{_uzanti(ses_obj, ses_turu)}"
            dosya_yol = dizin / dosya_adi
            A._atomik_bayt_yaz(dosya_yol, veri, mod=0o600)

            metinler: dict[str, dict] = {}
            if ek_metinler:
                for ad, val in ek_metinler.items():
                    metinler[ad] = _metin_kaydi(val.get("metin"), val.get("sn"), val.get("tepe_mb"), val.get("cikis", 0))
            metinler[model_adi] = _metin_kaydi(metin, sn, tepe_mb, cikis)

            if sure_sn is None and isinstance(ses_obj, dict):
                s = ses_obj.get("duration")
                if isinstance(s, (int, float)) and not isinstance(s, bool):
                    sure_sn = float(s)

            kayit = {
                "dosya": dosya_adi,
                "tarih": dt.isoformat(timespec="seconds"),
                "sure_sn": None if sure_sn is None else round(float(sure_sn), 2),
                "bayt": len(veri),
                "sha256": sha,
                "file_unique_id": fuid,
                "ileti_no": mid,
                "metinler": metinler,
            }
            satirlar.append((kayit, ""))
            _satirlari_yaz(dizin_yol, satirlar)

            toplam = _toplam_bayt(dizin)
            if toplam > BOYUT_UYARI_BAYT and not (dizin / BOYUT_UYARI_DOSYASI).exists():
                uyari_toplam = toplam

        if uyari_toplam is not None:
            _boyut_uyarisi_gonder(dizin, uyari_toplam, uyari_yaz, gunluk)

        return {"dizin": dizin, "dosya": dosya_yol, "sha256": sha, "yeni": True}
    except Exception as e:  # noqa: BLE001
        if gunluk:
            try:
                gunluk("ses arşivi yazılamadı:", type(e).__name__)
            except Exception:  # noqa: BLE001
                pass
        return None


def arsiv_metin_ekle(
    dizin: Path,
    sha256: str,
    model_adi: str,
    *,
    metin: str | None,
    sn: float | None,
    tepe_mb: float | None,
    cikis: int,
    gunluk=None,
) -> bool:
    """Mevcut arşiv kaydına ikinci modelin sonucunu ekler. Metinde PIN/kod bulunursa kaydı ve ses dosyasını siler."""
    try:
        if isinstance(metin, str) and kod_iceriyor(metin):
            arsiv_sil(dizin, sha256, gunluk=gunluk)
            return False
        with _KILIT:
            dizin_yol = Path(dizin) / DIZIN_DOSYASI
            if not dizin_yol.is_file():
                return False
            satirlar = _satirlari_oku(dizin_yol)
            guncellendi = False
            for k, _ in satirlar:
                if k is not None and k.get("sha256") == sha256:
                    m = k.get("metinler")
                    if not isinstance(m, dict):
                        m = k["metinler"] = {}
                    m[model_adi] = _metin_kaydi(metin, sn, tepe_mb, cikis)
                    guncellendi = True
                    break
            if guncellendi:
                _satirlari_yaz(dizin_yol, satirlar)
            return guncellendi
    except Exception as e:  # noqa: BLE001
        if gunluk:
            try:
                gunluk("ses arşivi güncellenemedi:", type(e).__name__)
            except Exception:  # noqa: BLE001
                pass
        return False


def arsiv_sil(dizin: Path, sha256: str, gunluk=None) -> bool:
    """Verilen sha256'ya ait kaydı dizin.jsonl'dan ve ses dosyasını diskten siler."""
    try:
        with _KILIT:
            kok = Path(dizin).resolve()
            dizin_yol = kok / DIZIN_DOSYASI
            if not dizin_yol.is_file():
                return False
            satirlar = _satirlari_oku(dizin_yol)
            kalan: list[tuple[dict | None, str]] = []
            silinecekler: list[str] = []
            for k, ham in satirlar:
                if k is not None and k.get("sha256") == sha256:
                    ad = k.get("dosya")
                    if isinstance(ad, str) and ad:
                        silinecekler.append(ad)
                    continue
                kalan.append((k, ham))
            if len(kalan) == len(satirlar):
                return False
            _satirlari_yaz(dizin_yol, kalan)
            for ad in silinecekler:
                hedef = (kok / os.path.basename(ad)).resolve()
                if hedef.is_relative_to(kok) and hedef != kok:
                    try:
                        hedef.unlink(missing_ok=True)
                    except OSError:
                        pass
            return True
    except Exception as e:  # noqa: BLE001
        if gunluk:
            try:
                gunluk("ses arşivi silinemedi:", type(e).__name__)
            except Exception:  # noqa: BLE001
                pass
        return False
