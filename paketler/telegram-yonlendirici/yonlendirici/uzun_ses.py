"""Uzun ses tanıma (STT) ve uzun seslendirme (TTS) yöneticisi (yalnız stdlib).

- Uzun sesleri (varsayılan >120 sn) ffmpeg silencedetect ile akış hâlinde bölüp parça parça çözer;
  PCM'in tamamı ne RAM'de ne diskte tutulur.
- Kalıcılık: `<durum>/cache/ses_isleri/<kimlik>/` (0700; dosyalar 0600). Bot yeniden başlayınca
  yarım kalan STT ve istenmiş uzun TTS işleri kaldığı parçadan/teslim aşamasından sürer.
- Kısa sesler, yazılı iletiler ve onay/PIN kapıları uzun işleri hiç beklemez.
"""

from __future__ import annotations

import argparse
import io
import json
import os
import re
import secrets
import selectors
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import wave
from contextlib import contextmanager
from pathlib import Path

from . import ayar as A
from . import golge as GOLGE
from . import ses as SES
from . import ses_arsivi as ARSIV
from .telegram import DOSYA_AZAMI_BAYT, TelegramHata

VARSAYILAN_UZUN_ESIK_SN = 120.0
VARSAYILAN_PARCA_SN = 90.0
VARSAYILAN_UZUN_METIN_KARAKTER = 12000
VARSAYILAN_OTOMATIK_AZAMI_KARAKTER = 6000
ORTUSME_SN = 2.0
PARCA_AZAMI_DENEME = 3
YARIM_IS_OMUR_SN = 7 * 86400
TTS_DOSYA_AZAMI_BAYT = 45 * 1024 * 1024
TTS_DOSYA_AZAMI_SN = 60 * 60.0
DEVAM_NOTU = "Devamı yazılı iletide."

_DURATION_RE = re.compile(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)")
_SILENCE_START_RE = re.compile(r"silence_start:\s*(-?\d+(?:\.\d+)?)")
_SILENCE_END_RE = re.compile(r"silence_end:\s*(-?\d+(?:\.\d+)?)")
_CUMLE_BOL_RE = re.compile(r"(?<=[.!?])\s+|\n+")
_SOZCUK_TEMIZ_RE = re.compile(r"[^\w]+", re.UNICODE)


def uzun_ayari(ayar: dict | None) -> dict:
    """`ayar["ses"]` içindeki uzun ses parametrelerini varsayılanlarla döndürür."""
    ses = ayar.get("ses") if isinstance(ayar, dict) and isinstance(ayar.get("ses"), dict) else {}

    def _sayi(ad: str, varsayilan: float, alt: float = 0.0) -> float:
        v = ses.get(ad)
        if isinstance(v, (int, float)) and not isinstance(v, bool) and v >= alt:
            return float(v)
        return float(varsayilan)

    parca_sn = _sayi("parca_sn", VARSAYILAN_PARCA_SN, alt=15.0)
    return {
        "uzun_esik_sn": _sayi("uzun_esik_sn", VARSAYILAN_UZUN_ESIK_SN, alt=1.0),
        "parca_sn": parca_sn,
        "uzun_metin_karakter": int(_sayi("uzun_metin_karakter", VARSAYILAN_UZUN_METIN_KARAKTER, alt=50)),
        "otomatik_azami_karakter": int(_sayi("otomatik_azami_karakter", VARSAYILAN_OTOMATIK_AZAMI_KARAKTER, alt=0)),
    }


def sure_bicimle(sn: float) -> str:
    """Saniyeyi okunur Türkçe süre metnine çevirir."""
    t = max(0, int(round(float(sn))))
    saat, kalan = divmod(t, 3600)
    dk, saniye = divmod(kalan, 60)
    if saat:
        return f"{saat} sa {dk} dk" if dk else f"{saat} sa"
    if dk:
        return f"{dk} dk {saniye} sn" if saniye else f"{dk} dk"
    return f"{saniye} sn"


def zaman_damgasi(sn: float) -> str:
    """Parça zaman aralığı damgası (DD:SN veya S:DD:SN)."""
    t = max(0, int(round(float(sn))))
    saat, kalan = divmod(t, 3600)
    dk, saniye = divmod(kalan, 60)
    if saat:
        return f"{saat}:{dk:02d}:{saniye:02d}"
    return f"{dk:02d}:{saniye:02d}"


def buyuk_dosya_iletisi(boyut: int | None = None, sure_sn: float | None = None,
                        azami_bayt: int = DOSYA_AZAMI_BAYT) -> str:
    """Telegram 20 MB getFile sınırını aşan ses dosyası için açıklayıcı kullanıcı iletisi."""
    sinir_mb = azami_bayt // (1024 * 1024)
    parcalar: list[str] = []
    if isinstance(boyut, int) and not isinstance(boyut, bool) and boyut > 0:
        mb = boyut / (1024 * 1024)
        parcalar.append(f"⚠️ Ses dosyası çok büyük ({mb:.1f} MB; Telegram bot indirme sınırı {sinir_mb} MB).")
        if isinstance(sure_sn, (int, float)) and not isinstance(sure_sn, bool) and sure_sn > 0:
            sinir_sn = azami_bayt * float(sure_sn) / float(boyut)
            parcalar.append(f"Bu kaydın kalitesinde {sinir_mb} MB yaklaşık {sure_bicimle(sinir_sn)} eder.")
    else:
        parcalar.append(f"⚠️ Ses dosyası Telegram bot indirme sınırını ({sinir_mb} MB) aşıyor.")
    parcalar.append("Kaydı bölüp gönderin.")
    return " ".join(parcalar)


def on_esik_uzun_mu(ses_obj: dict | None, ayar: dict) -> bool:
    """Telegram üstverisindeki süre şimdiden uzun eşiğini aşıyor mu?"""
    if not isinstance(ses_obj, dict):
        return False
    d = ses_obj.get("duration")
    if isinstance(d, (int, float)) and not isinstance(d, bool) and d > 0:
        return float(d) > uzun_ayari(ayar)["uzun_esik_sn"]
    return False


# ------------------------------------------------------------------ Süre & sessizlik tespiti
def _ffprobe_yolu(ffmpeg: str) -> str | None:
    aday = Path(ffmpeg).with_name("ffprobe")
    if aday.is_file() and os.access(aday, os.X_OK):
        return str(aday)
    return shutil.which("ffprobe")


def sure_bul(dosya: str | Path, ses_obj: dict | None = None,
             ffmpeg: str = SES.VARSAYILAN_FFMPEG) -> float | None:
    """Ses dosyasının süresini ffprobe/ffmpeg ile ölçer; başarısızsa ses_obj.duration'a düşer."""
    ffprobe = _ffprobe_yolu(ffmpeg)
    if ffprobe:
        try:
            p = subprocess.run(
                [ffprobe, "-v", "error", "-show_entries", "format=duration",
                 "-of", "default=noprint_wrappers=1:nokey=1", str(dosya)],
                stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=15, check=False,
            )
            if p.returncode == 0 and p.stdout.strip():
                v = float(p.stdout.strip())
                if v > 0:
                    return v
        except (OSError, ValueError, subprocess.TimeoutExpired):
            pass
    try:
        p = subprocess.run(
            [ffmpeg, "-hide_banner", "-i", str(dosya)],
            stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=15, check=False,
        )
        m = _DURATION_RE.search(p.stderr or "")
        if m:
            v = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))
            if v > 0:
                return v
    except (OSError, ValueError, subprocess.TimeoutExpired):
        pass
    if isinstance(ses_obj, dict):
        d = ses_obj.get("duration")
        if isinstance(d, (int, float)) and not isinstance(d, bool) and d > 0:
            return float(d)
    return None


def sessizlikleri_bul(dosya: str | Path, ffmpeg: str = SES.VARSAYILAN_FFMPEG,
                      dur_istegi: threading.Event | None = None,
                      esik_db: str = "-35dB", en_az_sn: float = 0.4) -> tuple[list[tuple[float, float]], float | None]:
    """ffmpeg silencedetect stderr çıktısını akışla okuyarak sessizlik aralıklarını ve toplam süreyi döner."""
    cmd = [
        ffmpeg, "-hide_banner", "-nostats", "-i", str(dosya),
        "-af", f"silencedetect=noise={esik_db}:d={en_az_sn}",
        "-f", "null", "-",
    ]
    try:
        p = subprocess.Popen(
            cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
            start_new_session=True,
        )
    except OSError as e:
        raise SES.SesHatasi(f"ffmpeg başlatılamadı ({type(e).__name__})") from None

    assert p.stderr is not None
    sessizlikler: list[tuple[float, float]] = []
    acik_bas: float | None = None
    toplam_sn: float | None = None
    tampon = bytearray()
    iptal = False

    def _satir_isle(satir: str) -> None:
        nonlocal acik_bas, toplam_sn
        if toplam_sn is None:
            dm = _DURATION_RE.search(satir)
            if dm:
                toplam_sn = int(dm.group(1)) * 3600 + int(dm.group(2)) * 60 + float(dm.group(3))
        sm = _SILENCE_START_RE.search(satir)
        if sm:
            acik_bas = max(0.0, float(sm.group(1)))
            return
        em = _SILENCE_END_RE.search(satir)
        if em:
            son = max(0.0, float(em.group(1)))
            bas = acik_bas if acik_bas is not None else max(0.0, son - en_az_sn)
            if son > bas:
                sessizlikler.append((bas, son))
            acik_bas = None

    try:
        with selectors.DefaultSelector() as sel:
            sel.register(p.stderr, selectors.EVENT_READ)
            while sel.get_map():
                if dur_istegi is not None and dur_istegi.is_set():
                    iptal = True
                    break
                for _, _ in sel.select(timeout=0.25 if dur_istegi is not None else 1.0):
                    parca = os.read(p.stderr.fileno(), 8192)
                    if not parca:
                        sel.unregister(p.stderr)
                        break
                    tampon.extend(parca)
                    while b"\n" in tampon:
                        idx = tampon.index(b"\n")
                        satir = bytes(tampon[:idx]).decode("utf-8", errors="replace")
                        del tampon[:idx + 1]
                        _satir_isle(satir)
        if tampon and not iptal:
            _satir_isle(bytes(tampon).decode("utf-8", errors="replace"))
        if iptal:
            SES._surec_durdur(p)
            raise SES.SesHatasi("işlem durduruldu")
        p.wait(timeout=10)
    finally:
        try:
            p.stderr.close()
        except OSError:
            pass

    if acik_bas is not None and toplam_sn is not None and toplam_sn > acik_bas:
        sessizlikler.append((acik_bas, toplam_sn))
    return sessizlikler, toplam_sn


def parcalari_planla(toplam_sn: float, sessizlikler: list[tuple[float, float]],
                     parca_sn: float = VARSAYILAN_PARCA_SN) -> list[dict]:
    """Ses dosyasını hedef parça aralığında (varsayılan 60-120 sn) kesim planına böler.

    - Aralıkta sessizlik varsa en uzun sessizliğin ORTASINDAN keser; örtüşme YOKTUR.
    - Sessizlik yoksa üst sınırda keser ve sonraki parçayı 2 sn örtüştürür.
    """
    toplam = max(0.0, float(toplam_sn))
    if toplam <= 0:
        return []
    hedef = max(15.0, float(parca_sn))
    alt = max(10.0, round(hedef * 2.0 / 3.0, 2))
    ust = max(alt + 10.0, round(hedef * 4.0 / 3.0, 2))

    temiz_sess = sorted((float(a), float(b)) for a, b in sessizlikler if b > a)
    parcalar: list[dict] = []
    bas = 0.0
    ortusme = False

    while toplam - bas > ust + 1e-6:
        pencere_bas = bas + alt
        pencere_son = bas + ust
        hedef_nokta = bas + hedef

        # Önce orta noktası pencerede olan sessizlikler, yoksa pencereyle kesişenler
        adaylar: list[tuple[float, float, float]] = []
        for s, e in temiz_sess:
            if e <= pencere_bas:
                continue
            if s >= pencere_son:
                break
            orta = (s + e) / 2.0
            if pencere_bas <= orta <= pencere_son:
                adaylar.append((e - s, -abs(orta - hedef_nokta), orta))
        if not adaylar:
            for s, e in temiz_sess:
                if e <= pencere_bas:
                    continue
                if s >= pencere_son:
                    break
                ks = max(s, pencere_bas)
                ke = min(e, pencere_son)
                if ke > ks:
                    orta = (ks + ke) / 2.0
                    adaylar.append((ke - ks, -abs(orta - hedef_nokta), orta))

        if adaylar:
            adaylar.sort(reverse=True)
            kes = adaylar[0][2]
            if toplam - kes < 1.0:
                break
            parcalar.append({"no": len(parcalar), "bas": round(bas, 3), "son": round(kes, 3), "ortusme": ortusme})
            bas = kes
            ortusme = False
        else:
            kes = pencere_son
            if toplam - kes < 1.0:
                break
            parcalar.append({"no": len(parcalar), "bas": round(bas, 3), "son": round(kes, 3), "ortusme": ortusme})
            bas = max(0.0, kes - ORTUSME_SN)
            ortusme = True

    parcalar.append({"no": len(parcalar), "bas": round(bas, 3), "son": round(toplam, 3), "ortusme": ortusme})
    return parcalar


def parca_cikar(dosya: str | Path, bas: float, son: float, hedef_wav: str | Path,
                ffmpeg: str = SES.VARSAYILAN_FFMPEG) -> Path:
    """ffmpeg ile tek parçayı 16 kHz mono WAV olarak diske (0600) çıkarır."""
    hedef = Path(hedef_wav)
    sure = max(0.05, float(son) - float(bas))
    cmd = [
        ffmpeg, "-v", "error", "-y",
        "-ss", f"{max(0.0, float(bas)):.3f}",
        "-i", str(dosya),
        "-t", f"{sure:.3f}",
        "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le",
        str(hedef),
    ]
    p = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, timeout=max(60.0, sure * 2.0), check=False)
    if p.returncode != 0 or not hedef.is_file():
        err = (p.stderr or b"").decode("utf-8", errors="replace").strip()
        raise SES.SesHatasi(f"ffmpeg parça çıkaramadı (çıkış {p.returncode}){': ' + err[:120] if err else ''}")
    try:
        os.chmod(hedef, 0o600)
    except OSError:
        pass
    return hedef


def _sozcuk_norm(s: str) -> str:
    return _SOZCUK_TEMIZ_RE.sub("", s.replace("\u0307", "").translate(SES._TR_SES_KATLA).lower())


def ortusme_birlestir(onceki: str, sonraki: str, en_cok_sozcuk: int = 12) -> str:
    """Örtüşen iki parça metnini birleştirir; şüphede yinelemeyi bırakır, kelime silmez.

    Yalnız en az 2 ardışık sözcük eşleştiğinde ve eşleşen dizi tek bir sözcüğün tekrarı
    ('evet evet') değilse yinelenen önek tekilleştirilir.
    """
    a = (onceki or "").strip()
    b = (sonraki or "").strip()
    if not a:
        return b
    if not b:
        return a
    a_soz = a.split()
    b_soz = b.split()
    a_norm = [_sozcuk_norm(w) for w in a_soz]
    b_norm = [_sozcuk_norm(w) for w in b_soz]
    sinir = min(len(a_soz), len(b_soz), en_cok_sozcuk)
    for k in range(sinir, 1, -1):
        ek = a_norm[-k:]
        if any(not w for w in ek):
            continue
        if ek == b_norm[:k] and len(set(ek)) >= 2:
            kalan = " ".join(b_soz[k:]).strip()
            return f"{a} {kalan}".strip() if kalan else a
    return f"{a} {b}"


# ------------------------------------------------------------------ Kalıcılık (durum/cache/ses_isleri)
def is_koku(durum_dizini: Path) -> Path:
    d = Path(durum_dizini) / "cache" / "ses_isleri"
    d.mkdir(parents=True, exist_ok=True)
    for p in (d.parent, d):
        try:
            os.chmod(p, 0o700)
        except OSError:
            pass
    return d


def transkript_koku(durum_dizini: Path) -> Path:
    d = Path(durum_dizini) / "cache" / "transkriptler"
    d.mkdir(parents=True, exist_ok=True)
    for p in (d.parent, d):
        try:
            os.chmod(p, 0o700)
        except OSError:
            pass
    return d


def is_dizini_olustur(durum_dizini: Path, on_ek: str = "stt") -> tuple[str, Path]:
    kimlik = f"{on_ek}_{int(time.time())}_{secrets.token_hex(4)}"
    d = is_koku(durum_dizini) / kimlik
    d.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        os.chmod(d, 0o700)
    except OSError:
        pass
    return kimlik, d


def is_yaz(is_dizini: Path, veri: dict) -> None:
    A._atomik_bayt_yaz(is_dizini / "is.json", json.dumps(veri, ensure_ascii=False, indent=2).encode("utf-8"), mod=0o600)


def is_oku(is_dizini: Path) -> dict | None:
    p = is_dizini / "is.json"
    if not p.is_file():
        return None
    try:
        v = json.loads(p.read_text(encoding="utf-8"))
        return v if isinstance(v, dict) else None
    except (OSError, ValueError):
        return None


def sonuc_ekle(is_dizini: Path, kayit: dict) -> None:
    p = is_dizini / "sonuclar.jsonl"
    satir = (json.dumps(kayit, ensure_ascii=False) + "\n").encode("utf-8")
    fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    try:
        os.write(fd, satir)
        os.fsync(fd)
    finally:
        os.close(fd)


def sonuclari_oku(is_dizini: Path) -> dict[int, dict]:
    p = is_dizini / "sonuclar.jsonl"
    sonuc: dict[int, dict] = {}
    if not p.is_file():
        return sonuc
    for ham in p.read_text(encoding="utf-8", errors="replace").splitlines():
        s = ham.strip()
        if not s:
            continue
        try:
            v = json.loads(s)
        except ValueError:
            continue
        if isinstance(v, dict) and isinstance(v.get("no"), int):
            sonuc[v["no"]] = v
    return sonuc


def eski_isleri_temizle(durum_dizini: Path, simdi: float | None = None,
                        omur_sn: float = YARIM_IS_OMUR_SN) -> list[dict]:
    """7 günden eski yarım işleri siler ve kullanıcıya bildirilecek üstverileri döner."""
    t = time.time() if simdi is None else float(simdi)
    kok = is_koku(durum_dizini)
    silinenler: list[dict] = []
    for d in sorted(kok.iterdir()):
        if not d.is_dir():
            continue
        bilgi = is_oku(d)
        olusturma = float(bilgi.get("olusturma_ts") or 0) if bilgi else 0.0
        if olusturma <= 0:
            try:
                olusturma = d.stat().st_mtime
            except OSError:
                olusturma = t
        if t - olusturma > omur_sn:
            shutil.rmtree(d, ignore_errors=True)
            if bilgi:
                silinenler.append(bilgi)
    # 7 günden eski yerel transkript dosyalarını da temizle
    tk = Path(durum_dizini) / "cache" / "transkriptler"
    if tk.is_dir():
        for f in tk.iterdir():
            try:
                if f.is_file() and t - f.stat().st_mtime > omur_sn:
                    f.unlink(missing_ok=True)
            except OSError:
                pass
    return silinenler


# ------------------------------------------------------------------ Whisper kalıcı parça işçisi
def _systemd_birim_adi() -> str:
    return f"tg-stt-{os.getpid()}-{secrets.token_hex(4)}"


def _systemd_birim_durdur(birim: str) -> None:
    try:
        subprocess.run(
            ["systemctl", "--user", "stop", birim],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            timeout=5, check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        pass


def whisper_parcalar_komutu(ayar: dict, systemd_var: bool | None = None,
                            birim: str | None = None) -> list[str]:
    py = os.path.expanduser(str(ayar.get("stt_python") or A.VARSAYILAN["stt_python"]))
    cmd = [py, "-I", str(SES.STT_ISCI), "--parcalar"]
    model = ayar.get("stt_model")
    if model and model != SES.VARSAYILAN_STT_MODEL:
        cmd += ["--model", str(model)]
    ffmpeg = ayar.get("ffmpeg")
    if ffmpeg and ffmpeg != SES.VARSAYILAN_FFMPEG:
        cmd += ["--ffmpeg", str(ffmpeg)]
    if systemd_var is None:
        systemd_var = bool(shutil.which("systemd-run"))
    if ayar.get("stt_systemd_run", True) and systemd_var:
        u = birim or _systemd_birim_adi()
        return [
            "systemd-run", "--user", "--quiet", "--wait", "--pipe", "--collect",
            f"--unit={u}", "-p", "MemoryMax=4G", "-p", "Nice=10", "-p", "CPUWeight=20", *cmd,
        ]
    return cmd


class WhisperParcaIscisi:
    """`stt_isci.py --parcalar` sürecini tek model yüklemesiyle açık tutar; çökmede yeniden başlar."""

    def __init__(self, ayar: dict, systemd_var: bool | None = None, cmd: list[str] | None = None,
                 birim_durdur=None):
        self._ayar = ayar
        self._systemd_var = systemd_var
        self._cmd = cmd
        self._birim_durdur = birim_durdur or _systemd_birim_durdur
        self._birim: str | None = None
        self._p: subprocess.Popen | None = None

    def _baslat(self) -> None:
        if self._p is not None and self._p.poll() is None:
            return
        self.kapat()
        self._birim = None
        if self._cmd:
            cmd = self._cmd
        else:
            sv = self._systemd_var if self._systemd_var is not None else bool(shutil.which("systemd-run"))
            if self._ayar.get("stt_systemd_run", True) and sv:
                self._birim = _systemd_birim_adi()
            cmd = whisper_parcalar_komutu(self._ayar, systemd_var=sv, birim=self._birim)
        try:
            self._p = subprocess.Popen(
                cmd,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
        except OSError as e:
            self._birim = None
            raise SES.SesHatasi(f"işçi başlatılamadı ({type(e).__name__})") from None

    def coz(self, dosya: Path, sure: float, dur_istegi: threading.Event | None = None) -> dict:
        self._baslat()
        p = self._p
        assert p is not None and p.stdin is not None and p.stdout is not None
        istek = (json.dumps({"dosya": str(dosya)}, ensure_ascii=False) + "\n").encode("utf-8")
        try:
            p.stdin.write(istek)
            p.stdin.flush()
        except OSError as e:
            self.kapat(zorla=True)
            raise SES.SesHatasi(f"işçiye yazılamadı ({type(e).__name__})") from None

        son = time.monotonic() + max(1.0, float(sure))
        tampon = bytearray()
        with selectors.DefaultSelector() as sel:
            sel.register(p.stdout, selectors.EVENT_READ)
            while True:
                if dur_istegi is not None and dur_istegi.is_set():
                    self.kapat(zorla=True)
                    raise SES.SesHatasi("işlem durduruldu")
                kalan = son - time.monotonic()
                if kalan <= 0:
                    self.kapat(zorla=True)
                    raise SES.SesHatasi(f"parça zaman aşımı ({sure:g} sn)")
                for _, _ in sel.select(timeout=min(kalan, 0.25)):
                    parca = os.read(p.stdout.fileno(), 4096)
                    if not parca:
                        self.kapat(zorla=True)
                        raise SES.SesHatasi("işçi beklenmedik biçimde kapandı")
                    tampon.extend(parca)
                    if b"\n" in tampon:
                        satir = bytes(tampon.split(b"\n", 1)[0]).decode("utf-8", errors="replace").strip()
                        try:
                            veri = json.loads(satir)
                        except ValueError:
                            self.kapat(zorla=True)
                            raise SES.SesHatasi("işçiden bozuk JSON yanıtı") from None
                        if not isinstance(veri, dict) or not veri.get("ok"):
                            hata = (veri.get("error") if isinstance(veri, dict) else None) or "bilinmeyen hata"
                            raise SES.SesHatasi(f"parça çözülemedi: {str(hata)[:160]}")
                        return {"text": str(veri.get("text") or "").strip(),
                                "duration": float(veri.get("duration") or 0.0)}

    def kapat(self, zorla: bool = False) -> None:
        p = self._p
        birim = self._birim
        self._p = None
        self._birim = None
        if p is None:
            return
        durdur_gerekli = zorla
        if not zorla:
            try:
                if p.stdin:
                    p.stdin.close()
            except OSError:
                pass
            try:
                p.wait(timeout=5.0)
            except subprocess.TimeoutExpired:
                durdur_gerekli = True
        if durdur_gerekli:
            SES._surec_durdur(p)
            if birim:
                self._birim_durdur(birim)
        for b in (p.stdin, p.stdout):
            if b:
                try:
                    b.close()
                except OSError:
                    pass


# ------------------------------------------------------------------ Uzun STT koşucusu
def _parca_hatasi_isareti(bas: float, son: float) -> str:
    return f"[… {zaman_damgasi(bas)}-{zaman_damgasi(son)} arası çözülemedi]"


def parca_metinlerini_birlestir(parcalar: list[dict], sonuclar: dict[int, dict]) -> str:
    """Parça sonuçlarını sırayla birleştirir; yalnız örtüşen ve hatasız kesimlerde tekilleştirme yapar."""
    birlesik = ""
    onceki_hatali = False
    for p in parcalar:
        s = sonuclar.get(p["no"])
        if not s:
            continue
        metin = str(s.get("metin") or "").strip()
        hatali = bool(s.get("hata"))
        if not metin:
            onceki_hatali = hatali
            continue
        if not birlesik:
            birlesik = metin
        elif p.get("ortusme") and not hatali and not onceki_hatali:
            birlesik = ortusme_birlestir(birlesik, metin)
        else:
            birlesik = f"{birlesik} {metin}"
        onceki_hatali = hatali
    return birlesik.strip()


def uzun_stt_calistir(
    is_dizini: Path,
    ayar: dict,
    *,
    dur_istegi: threading.Event | None = None,
    whisper_isci_ac=None,
    tinyasr_coz_fn=None,
    parca_cikar_fn=None,
    sessizlik_bul_fn=None,
    sure_bul_fn=None,
    systemd_var: bool | None = None,
) -> dict:
    """İş dizinindeki uzun sesi parça parça çözer; kaldığı yerden sürer, dur isteğinde temiz çıkar."""
    bilgi = is_oku(is_dizini)
    if bilgi is None:
        raise SES.SesHatasi("iş dosyası bulunamadı")
    ozgun = is_dizini / str(bilgi.get("dosya") or "ozgun.bin")
    if not ozgun.is_file():
        raise SES.SesHatasi("özgün ses dosyası bulunamadı")

    ffmpeg = str(ayar.get("ffmpeg") or SES.VARSAYILAN_FFMPEG)
    u_ayar = uzun_ayari(ayar)
    model = str(bilgi.get("model") or GOLGE.ses_modeli(ayar))

    if not bilgi.get("parcalar"):
        bul_s = sessizlik_bul_fn or (lambda d: sessizlikleri_bul(d, ffmpeg=ffmpeg, dur_istegi=dur_istegi))
        sessizlikler, tespit_sure = bul_s(ozgun)
        toplam_sn = float(bilgi.get("sure_sn") or tespit_sure or 0.0)
        if toplam_sn <= 0:
            bul_sure = sure_bul_fn or (lambda d: sure_bul(d, bilgi.get("ses_obj"), ffmpeg=ffmpeg))
            toplam_sn = float(bul_sure(ozgun) or 0.0)
        if toplam_sn <= 0:
            raise SES.SesHatasi("ses süresi belirlenemedi")
        bilgi["sure_sn"] = round(toplam_sn, 2)
        bilgi["parcalar"] = parcalari_planla(toplam_sn, sessizlikler, parca_sn=u_ayar["parca_sn"])
        is_yaz(is_dizini, bilgi)

    parcalar = bilgi["parcalar"]
    sonuclar = sonuclari_oku(is_dizini)
    cikar = parca_cikar_fn or (lambda src, b, s, dst: parca_cikar(src, b, s, dst, ffmpeg=ffmpeg))
    stt_azami = float(ayar.get("stt_azami_sn", 300))

    isci = None
    t_ayar = GOLGE._tinyasr_ayari(ayar) if model == "tinyasr" else None
    t_coz = tinyasr_coz_fn or (lambda d, g, dur: GOLGE.tinyasr_coz(d, g, systemd_var=systemd_var, dur_istegi=dur))

    try:
        for p in parcalar:
            no = p["no"]
            if no in sonuclar:
                continue
            if dur_istegi is not None and dur_istegi.is_set():
                raise SES.SesHatasi("işlem durduruldu")
            bas, son = float(p["bas"]), float(p["son"])
            parca_sure = max(1.0, son - bas)
            parca_zaman_asimi = max(stt_azami, parca_sure * 3.0)
            wav_yol = is_dizini / f"parca_{no:04d}.wav"
            try:
                basarili = False
                son_hata = ""
                tinyasr_hatasi = ""
                for deneme in range(PARCA_AZAMI_DENEME):
                    cozen = "whisper" if deneme == PARCA_AZAMI_DENEME - 1 else model
                    if dur_istegi is not None and dur_istegi.is_set():
                        raise SES.SesHatasi("işlem durduruldu")
                    try:
                        cikar(ozgun, bas, son, wav_yol)
                        if cozen == "tinyasr":
                            g = dict(t_ayar or {})
                            g["zaman_asimi_sn"] = max(float(g.get("zaman_asimi_sn", 15)), parca_sure * 2.0)
                            res = t_coz(wav_yol, g, dur_istegi)
                            if res.get("cikis") != 0 or res.get("metin") is None:
                                raise SES.SesHatasi(str(res.get("hata") or f"tinyasr çıkış {res.get('cikis')}"))
                            metin = str(res["metin"]).strip()
                        else:
                            if isci is None:
                                isci = (whisper_isci_ac() if whisper_isci_ac
                                        else WhisperParcaIscisi(ayar, systemd_var=systemd_var))
                            res = isci.coz(wav_yol, sure=parca_zaman_asimi, dur_istegi=dur_istegi)
                            metin = str(res.get("text") or "").strip()
                        kayit = {"no": no, "bas": bas, "son": son, "metin": metin, "hata": None, "cozen": cozen}
                        sonuc_ekle(is_dizini, kayit)
                        sonuclar[no] = kayit
                        basarili = True
                        break
                    except (SES.SesHatasi, OSError, subprocess.TimeoutExpired) as e:
                        if dur_istegi is not None and dur_istegi.is_set():
                            raise SES.SesHatasi("işlem durduruldu") from None
                        son_hata = f"{type(e).__name__}: {e}" if not isinstance(e, SES.SesHatasi) else str(e)
                        if cozen == "tinyasr":
                            tinyasr_hatasi = son_hata
                        elif tinyasr_hatasi:
                            son_hata = f"tinyasr: {tinyasr_hatasi[:90]}; whisper: {son_hata}"
                        if isci is not None:
                            isci.kapat(zorla=True)
                if not basarili:
                    kayit = {
                        "no": no, "bas": bas, "son": son,
                        "metin": _parca_hatasi_isareti(bas, son),
                        "hata": son_hata[:200],
                    }
                    sonuc_ekle(is_dizini, kayit)
                    sonuclar[no] = kayit
            finally:
                try:
                    wav_yol.unlink(missing_ok=True)
                except OSError:
                    pass
    finally:
        if isci is not None:
            isci.kapat()

    birlesik = parca_metinlerini_birlestir(parcalar, sonuclar)
    hatali = sum(1 for s in sonuclar.values() if s.get("hata"))
    cozenler = {s.get("cozen") or model for s in sonuclar.values() if not s.get("hata")} or {model}
    return {
        "cozen": "+".join("whisper-turbo" if c == "whisper" else c for c in sorted(cozenler)),
        "text": birlesik,
        "duration": float(bilgi.get("sure_sn") or 0.0),
        "parca_sayisi": len(parcalar),
        "hatali_parca": hatali,
        "parcalar": parcalar,
    }


# ------------------------------------------------------------------ Uzun TTS bölme, öncelik kilidi, akış
class OncelikliKilit:
    """Kısa sesli yanıtlara parçalar arasında uzun seslendirmeden öncelik veren kilit."""

    def __init__(self):
        self._kosul = threading.Condition()
        self._mesgul = False
        self._kisa_bekleyen = 0

    @contextmanager
    def kisa(self):
        with self._kosul:
            self._kisa_bekleyen += 1
            try:
                while self._mesgul:
                    self._kosul.wait()
                self._mesgul = True
            finally:
                self._kisa_bekleyen -= 1
        try:
            yield
        finally:
            with self._kosul:
                self._mesgul = False
                self._kosul.notify_all()

    @contextmanager
    def uzun(self):
        with self._kosul:
            while self._mesgul or self._kisa_bekleyen > 0:
                self._kosul.wait()
            self._mesgul = True
        try:
            yield
        finally:
            with self._kosul:
                self._mesgul = False
                self._kosul.notify_all()


def _cumle_sonundan_kes(metin: str, sinir: int) -> str:
    if len(metin) <= sinir:
        return metin
    parca = metin[:sinir]
    eslesmeler = list(SES._CUMLE_SONU_RE.finditer(parca))
    if eslesmeler:
        return parca[:eslesmeler[-1].end()].strip()
    kes = parca.rfind("\n")
    if kes < sinir // 3:
        kes = parca.rfind(" ")
    return (parca[:kes] if kes >= sinir // 3 else parca).strip()


def _uzun_cumle_bol(cumle: str, boy: int) -> list[str]:
    """Tek cümle `boy` sınırını aşarsa virgül/noktalı virgül/boşluktan böler; tek harf düşmez."""
    parcalar: list[str] = []
    kalan = cumle.strip()
    while len(kalan) > boy:
        pencere = kalan[:boy]
        kes = -1
        for ayrac in (", ", "; ", ": "):
            i = pencere.rfind(ayrac)
            if i >= boy // 3:
                kes = max(kes, i + 1)
        if kes < 0:
            i = pencere.rfind(" ")
            if i >= boy // 3:
                kes = i
        if kes <= 0:
            kes = boy
        parcalar.append(kalan[:kes].strip())
        kalan = kalan[kes:].strip()
    if kalan:
        parcalar.append(kalan)
    return parcalar


def tts_parcala(metin: str, parca_boyu: int = 1500, azami_toplam: int = 0,
                devam_notu: bool = False) -> list[str]:
    """Metni bütün olarak temizler (PIN denetimiyle) ve `parca_boyu` büyüklüğünde parçalara böler.

    - Hiçbir metin düşmez (yalnız otomatik yanıtta `azami_toplam > 0` ise cümle sonunda durulur ve
      `devam_notu=True` ise 'Devamı yazılı iletide.' eklenir).
    """
    temiz = SES.tts_metin_temizle(metin, azami=0)
    if not temiz:
        return []
    boy = max(50, int(parca_boyu))
    if azami_toplam > 0 and len(temiz) > azami_toplam:
        temiz = _cumle_sonundan_kes(temiz, azami_toplam)
        if devam_notu:
            temiz = f"{temiz}\n{DEVAM_NOTU}" if temiz else DEVAM_NOTU
    if len(temiz) <= boy:
        return [temiz]

    cumleler = [c.strip() for c in _CUMLE_BOL_RE.split(temiz) if c.strip()]
    parcalar: list[str] = []
    mevcut = ""
    for c in cumleler:
        alt_parcalar = [c] if len(c) <= boy else _uzun_cumle_bol(c, boy)
        for p in alt_parcalar:
            if not mevcut:
                mevcut = p
            elif len(mevcut) + 1 + len(p) <= boy:
                mevcut = f"{mevcut} {p}"
            else:
                parcalar.append(mevcut)
                mevcut = p
    if mevcut:
        parcalar.append(mevcut)
    return parcalar


def wav_suresi(wav: bytes) -> float:
    """WAV baytlarından süreyi stdlib wave ile okur; başlık bozuksa 0.0."""
    try:
        with wave.open(io.BytesIO(wav), "rb") as w:
            hiz = w.getframerate()
            return (w.getnframes() / float(hiz)) if hiz > 0 else 0.0
    except Exception:  # noqa: BLE001
        return 0.0


def wav_opus_dosyaya(wav: bytes, hedef_ogg: Path, ffmpeg: str = SES.VARSAYILAN_FFMPEG,
                     sure: float = 60.0) -> Path:
    """Tek parça WAV baytlarını doğrudan diskte 0600 OGG/Opus dosyasına çevirir."""
    hedef_ogg.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=hedef_ogg.parent, prefix="wav-") as td:
        in_wav = Path(td) / "girdi.wav"
        fd = os.open(in_wav, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(wav)
        gecici_ogg = hedef_ogg.with_suffix(".tmp.ogg")
        try:
            p = subprocess.run(
                [ffmpeg, "-v", "error", "-y", "-i", str(in_wav),
                 "-ac", "1", "-c:a", "libopus", "-b:a", "32k", str(gecici_ogg)],
                stdin=subprocess.DEVNULL, capture_output=True, timeout=sure, check=False,
            )
        except subprocess.TimeoutExpired:
            gecici_ogg.unlink(missing_ok=True)
            raise SES.SesHatasi(f"ffmpeg zaman aşımı ({sure:g} sn)") from None
        except OSError as e:
            gecici_ogg.unlink(missing_ok=True)
            raise SES.SesHatasi(f"ffmpeg çalıştırılamadı ({type(e).__name__})") from None
        if p.returncode != 0 or not gecici_ogg.is_file() or gecici_ogg.stat().st_size == 0:
            gecici_ogg.unlink(missing_ok=True)
            err = (p.stderr or b"").decode("utf-8", errors="replace").strip()
            raise SES.SesHatasi(f"ffmpeg dönüşüm hatası (çıkış {p.returncode}){': ' + err[:120] if err else ''}")
        os.chmod(gecici_ogg, 0o600)
        os.replace(gecici_ogg, hedef_ogg)
        return hedef_ogg


def ogg_birlestir(dosyalar: list[Path], hedef_ogg: Path, ffmpeg: str = SES.VARSAYILAN_FFMPEG) -> Path:
    """OGG/Opus parçalarını yeniden kodlamadan (-c copy) tek çıktı dosyasında birleştirir."""
    if len(dosyalar) == 1:
        shutil.copyfile(dosyalar[0], hedef_ogg)
        os.chmod(hedef_ogg, 0o600)
        return hedef_ogg
    liste = hedef_ogg.with_suffix(".concat.txt")
    satirlar = [f"file '{str(p.resolve()).replace(chr(39), chr(39) + chr(92) + chr(39) + chr(39))}'" for p in dosyalar]
    A._atomik_bayt_yaz(liste, ("\n".join(satirlar) + "\n").encode("utf-8"), mod=0o600)
    gecici = hedef_ogg.with_suffix(".tmp.ogg")
    try:
        p = subprocess.run(
            [ffmpeg, "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", str(liste), "-c", "copy", str(gecici)],
            stdin=subprocess.DEVNULL, capture_output=True, timeout=120, check=False,
        )
        if p.returncode != 0 or not gecici.is_file() or gecici.stat().st_size == 0:
            gecici.unlink(missing_ok=True)
            err = (p.stderr or b"").decode("utf-8", errors="replace").strip()
            raise SES.SesHatasi(f"ffmpeg birleştirme hatası (çıkış {p.returncode}){': ' + err[:120] if err else ''}")
        os.chmod(gecici, 0o600)
        os.replace(gecici, hedef_ogg)
        return hedef_ogg
    finally:
        liste.unlink(missing_ok=True)


def tts_dosyalari_grupla(parca_kayitlari: list[dict], azami_bayt: int = TTS_DOSYA_AZAMI_BAYT,
                         azami_sn: float = TTS_DOSYA_AZAMI_SN) -> list[list[dict]]:
    """Tamamlanmış TTS parçalarını 45 MB / 60 dk sınırında çıktı dosyası gruplarına ayırır."""
    gruplar: list[list[dict]] = []
    mevcut: list[dict] = []
    top_bayt = 0
    top_sn = 0.0
    for k in parca_kayitlari:
        b = int(k.get("bayt") or 0)
        s = float(k.get("sure_sn") or 0.0)
        if mevcut and (top_bayt + b > azami_bayt or top_sn + s > azami_sn):
            gruplar.append(mevcut)
            mevcut = [k]
            top_bayt, top_sn = b, s
        else:
            mevcut.append(k)
            top_bayt += b
            top_sn += s
    if mevcut:
        gruplar.append(mevcut)
    return gruplar


def uzun_tts_calistir(
    is_dizini: Path,
    ayar: dict,
    *,
    cikti_dizini: Path | None = None,
    dur_istegi: threading.Event | None = None,
    oncelik_kilidi: OncelikliKilit | None = None,
    wav_uret_fn=None,
    opus_cevir_fn=None,
    birlestir_fn=None,
    azami_bayt: int = TTS_DOSYA_AZAMI_BAYT,
    azami_sn: float = TTS_DOSYA_AZAMI_SN,
) -> dict:
    """İş dizinindeki uzun TTS işini parça parça diske işler; kaldığı parçadan sürer."""
    bilgi = is_oku(is_dizini)
    if bilgi is None:
        raise SES.SesHatasi("TTS iş dosyası bulunamadı")
    parcalar: list[str] = list(bilgi.get("parcalar") or [])
    if not parcalar:
        return {"dosyalar": [], "sure_sn": 0.0, "kismi_hata": None}

    url = str(ayar.get("tts_url") or SES.VARSAYILAN_TTS_URL)
    tts_sure = float(ayar.get("tts_azami_sn", 120))
    ffmpeg = str(ayar.get("ffmpeg") or SES.VARSAYILAN_FFMPEG)
    wav_al = wav_uret_fn or (lambda m: SES.tts_wav_uret(m, url=url, sure=tts_sure))
    opus_yap = opus_cevir_fn or (lambda w, dst: wav_opus_dosyaya(w, dst, ffmpeg=ffmpeg, sure=min(60.0, tts_sure)))
    birlestir = birlestir_fn or (lambda xs, dst: ogg_birlestir(xs, dst, ffmpeg=ffmpeg))

    sonuclar = sonuclari_oku(is_dizini)
    kayitli_kismi = bilgi.get("kismi_hata")
    kismi_hata: tuple[int, str] | None = (
        (int(kayitli_kismi[0]), str(kayitli_kismi[1]))
        if isinstance(kayitli_kismi, list) and len(kayitli_kismi) == 2
        else None
    )

    if kismi_hata is None:
        for i, metin in enumerate(parcalar):
            mevcut = sonuclar.get(i)
            if mevcut and (is_dizini / str(mevcut.get("dosya") or "")).is_file():
                continue
            if dur_istegi is not None and dur_istegi.is_set():
                raise SES.SesHatasi("işlem durduruldu")
            hedef_ogg = is_dizini / f"p_{i:04d}.ogg"
            basarili = False
            son_hata = ""
            for _deneme in range(PARCA_AZAMI_DENEME):
                if dur_istegi is not None and dur_istegi.is_set():
                    raise SES.SesHatasi("işlem durduruldu")
                try:
                    if oncelik_kilidi is not None:
                        with oncelik_kilidi.uzun():
                            wav = wav_al(metin)
                    else:
                        wav = wav_al(metin)
                    sure_sn = wav_suresi(wav)
                    opus_yap(wav, hedef_ogg)
                    del wav
                    boyut = hedef_ogg.stat().st_size
                    kayit = {"no": i, "dosya": hedef_ogg.name, "bayt": boyut, "sure_sn": round(sure_sn, 2)}
                    sonuc_ekle(is_dizini, kayit)
                    sonuclar[i] = kayit
                    basarili = True
                    break
                except Exception as e:  # noqa: BLE001
                    son_hata = str(e)[:160]
            if not basarili:
                kismi_hata = (i + 1, son_hata)
                bilgi["kismi_hata"] = [i + 1, son_hata]
                is_yaz(is_dizini, bilgi)
                break

    tamamlanan = [sonuclar[i] for i in range(len(parcalar)) if i in sonuclar]
    if not tamamlanan:
        return {"dosyalar": [], "sure_sn": 0.0, "kismi_hata": kismi_hata}

    hedef_kok = cikti_dizini or is_dizini
    hedef_kok.mkdir(parents=True, exist_ok=True)
    kayitli_gruplar = bilgi.get("cikti_gruplari")
    if isinstance(kayitli_gruplar, list) and kayitli_gruplar:
        gruplar = [[sonuclar[no] for no in g if no in sonuclar] for g in kayitli_gruplar]
        gruplar = [g for g in gruplar if g]
    else:
        gruplar = tts_dosyalari_grupla(tamamlanan, azami_bayt=azami_bayt, azami_sn=azami_sn)
        bilgi["cikti_gruplari"] = [[int(k["no"]) for k in g] for g in gruplar]
        is_yaz(is_dizini, bilgi)

    ciktilar: list[dict] = []
    for idx, grup in enumerate(gruplar, 1):
        cikti_yol = hedef_kok / f"cikti_{idx:03d}.ogg"
        if not cikti_yol.is_file():
            kaynaklar = [is_dizini / k["dosya"] for k in grup]
            birlestir(kaynaklar, cikti_yol)
        sure_toplam = round(sum(float(k.get("sure_sn") or 0.0) for k in grup), 2)
        grup_metin = " ".join(parcalar[int(k["no"])] for k in grup if int(k["no"]) < len(parcalar))
        ciktilar.append({
            "yol": cikti_yol, "sure_sn": sure_toplam, "bayt": cikti_yol.stat().st_size,
            "metin": grup_metin[:2000],
        })
    return {
        "dosyalar": ciktilar,
        "sure_sn": round(sum(c["sure_sn"] for c in ciktilar), 2),
        "kismi_hata": kismi_hata,
    }


# ------------------------------------------------------------------ Bot yöneticisi
class UzunSesYoneticisi:
    """Botun uzun STT kuyruğunu, gölge koşusunu, uzun TTS'i ve açılışta kurtarmayı yönetir."""

    def __init__(self, bot):
        self.bot = bot
        self.oncelik_kilidi = OncelikliKilit()
        self._uyandir = threading.Event()
        self._kilit = threading.Lock()
        self._stt_aktif = False
        self._calisan_t: threading.Thread | None = None
        self._golge_kuyruk: list[dict] = []
        self._golge_t: threading.Thread | None = None
        # Testler için enjekte edilebilir kancalar
        self.whisper_isci_ac = None
        self.tinyasr_coz_fn = None
        self.parca_cikar_fn = None
        self.sessizlik_bul_fn = None
        self.sure_bul_fn = None
        self.wav_uret_fn = None
        self.opus_cevir_fn = None
        self.birlestir_fn = None
        self.systemd_var: bool | None = None
        self._stt_hata_bekleme = (2.0, 5.0)
        self._yanki_bekleme = (1.0, 2.0)
        self._tts_gonder_bekleme = (30.0, 120.0, 300.0)

    @property
    def _durum_dizini(self) -> Path:
        return self.bot.durum.yol.parent

    def baslat(self) -> None:
        """Açılışta 7 günden eski yarım işleri temizler, bekleyen STT/TTS işlerini sürdürür."""
        silinenler = eski_isleri_temizle(self._durum_dizini)
        for s in silinenler:
            if self.bot.chat:
                tur = "seslendirme" if s.get("tur") == "tts" else "ses tanıma"
                self.bot._yaz_sessiz(f"⚠️ 7 günden eski yarım kalan {tur} işi kaldırıldı.", s.get("mid"))
        if self._bekleyen_is_var_mi("stt"):
            self._stt_isci_baslat()
        for d, bilgi in self._isleri_listele("tts"):
            self.bot._arka_planda(self._tts_isi_kos, d, bilgi)

    def _isleri_listele(self, tur: str) -> list[tuple[Path, dict]]:
        kok = is_koku(self._durum_dizini)
        sonuc: list[tuple[Path, dict]] = []
        for d in kok.iterdir():
            if not d.is_dir():
                continue
            b = is_oku(d)
            if b and b.get("tur") == tur:
                sonuc.append((d, b))
        sonuc.sort(key=lambda x: float(x[1].get("olusturma_ts") or 0))
        return sonuc

    def _bekleyen_is_var_mi(self, tur: str) -> bool:
        return bool(self._isleri_listele(tur))

    def uzun_mu(self, dosya: Path, ses_obj: dict | None) -> tuple[bool, float | None]:
        """İndirilen sesin gerçek süresini ölçer ve uzun eşiği aşıp aşmadığını döner."""
        ffmpeg = str(self.bot.ayar.get("ffmpeg") or SES.VARSAYILAN_FFMPEG)
        bul = self.sure_bul_fn or (lambda d: sure_bul(d, ses_obj, ffmpeg=ffmpeg))
        sure = bul(dosya)
        esik = uzun_ayari(self.bot.ayar)["uzun_esik_sn"]
        return (sure is not None and sure > esik), sure

    def stt_kuyruga_al(
        self,
        dosya: Path,
        *,
        sure_sn: float,
        ses_obj: dict,
        mid: int,
        aciklama: str | None,
        yanit_oturumu: str | None,
        rt: dict | None,
        kim: int | None,
        isaret: str,
        tarih: int | None,
        ses_turu: str,
    ) -> Path:
        """Özgün sesi kalıcı iş dizinine taşır, tek bilgi iletisi yazar ve arka kuyruğu uyandırır."""
        uzanti = ARSIV._uzanti(ses_obj, ses_turu)
        kimlik, is_dizini = is_dizini_olustur(self._durum_dizini, "stt")
        ozgun_ad = f"ozgun.{uzanti}"
        hedef = is_dizini / ozgun_ad
        shutil.copyfile(dosya, hedef)
        os.chmod(hedef, 0o600)

        with self._kilit:
            bekleyen_sayisi = len(self._isleri_listele("stt"))  # bu iş henüz is.json yazılmadığı için sayılmaz
            bilgi = {
                "tur": "stt",
                "kimlik": kimlik,
                "olusturma_ts": time.time(),
                "mid": mid,
                "oturum": yanit_oturumu,
                "aciklama": aciklama,
                "rt": {"message_id": rt.get("message_id")} if isinstance(rt, dict) and rt.get("message_id") else None,
                "kim": kim,
                "isaret": isaret,
                "tarih": tarih,
                "ses_turu": ses_turu,
                "ses_obj": {k: ses_obj.get(k) for k in ("file_id", "file_unique_id", "duration", "mime_type", "file_name", "file_size") if k in ses_obj},
                "model": GOLGE.ses_modeli(self.bot.ayar, gunluk=self.bot.gunluk),
                "dosya": ozgun_ad,
                "sure_sn": round(float(sure_sn), 2),
                "parcalar": [],
                "teslim": {"yanki": False, "arsiv": False, "yonlendir": False, "transkript_yol": None},
            }
            is_yaz(is_dizini, bilgi)

        sure_txt = sure_bicimle(sure_sn)
        if bekleyen_sayisi > 0:
            self.bot._yaz_sessiz(f"🎙️ Uzun ses ({sure_txt}) alındı, sıraya eklendi ({bekleyen_sayisi} iş önde).", mid)
        else:
            self.bot._yaz_sessiz(f"🎙️ Uzun ses ({sure_txt}) alındı, çözülüyor…", mid)
        self._stt_isci_baslat()
        return is_dizini

    def _stt_isci_baslat(self) -> None:
        with self._kilit:
            self._uyandir.set()
            if self._calisan_t is not None and self._calisan_t.is_alive():
                return
            t = threading.Thread(target=self._stt_dongusu, daemon=True, name="uzun-stt")
            self._calisan_t = t
            self.bot._izleyici_ekle(t)
            t.start()

    def _stt_dongusu(self) -> None:
        while not self.bot.dur_istegi.is_set():
            with self._kilit:
                isler = self._isleri_listele("stt")
                if not isler:
                    self._calisan_t = None
                    self._uyandir.clear()
                    break
                simdi = time.time()
                hazir = [(d, b) for d, b in isler if float(b.get("sonraki_deneme_ts") or 0) <= simdi]
                if not hazir:
                    en_yakin = min(float(b.get("sonraki_deneme_ts") or simdi) for _, b in isler)
                    bekle = max(0.05, en_yakin - simdi)
                    self._uyandir.clear()
                else:
                    is_dizini, _bilgi = hazir[0]
                    self._stt_aktif = True
                    bekle = 0.0
            if bekle > 0.0:
                son = time.monotonic() + bekle
                while not self.bot.dur_istegi.is_set() and not self._uyandir.is_set():
                    kalan = son - time.monotonic()
                    if kalan <= 0:
                        break
                    self.bot.dur_istegi.wait(min(kalan, 0.25))
                continue
            try:
                self._stt_isi_isle(is_dizini)
            except Exception as e:  # noqa: BLE001
                if not self.bot.dur_istegi.is_set():
                    self.bot.gunluk("uzun STT hatası:", type(e).__name__, str(e)[:160])
                    b = is_oku(is_dizini)
                    if b is not None:
                        n = int(b.get("hata_sayisi") or 0) + 1
                        b["hata_sayisi"] = n
                        b["son_hata"] = f"{type(e).__name__}: {str(e)[:120]}"
                        if n >= 3:
                            self.bot._yaz_sessiz(
                                f"⚠️ Uzun ses işi art arda {n} kez başarısız oldu ve kaldırıldı ({type(e).__name__}).",
                                b.get("mid"),
                            )
                            shutil.rmtree(is_dizini, ignore_errors=True)
                        else:
                            aralik = self._stt_hata_bekleme[min(n - 1, len(self._stt_hata_bekleme) - 1)]
                            b["sonraki_deneme_ts"] = time.time() + float(aralik)
                            is_yaz(is_dizini, b)
            finally:
                with self._kilit:
                    self._stt_aktif = False
        with self._kilit:
            if self._calisan_t is threading.current_thread():
                self._calisan_t = None
        if not self.bot.dur_istegi.is_set():
            self._golge_tetikle()

    def _stt_isi_isle(self, is_dizini: Path) -> None:
        bilgi = is_oku(is_dizini)
        if bilgi is None:
            return
        mid = bilgi.get("mid")
        try:
            w_bas = time.monotonic()
            sonuc = uzun_stt_calistir(
                is_dizini, self.bot.ayar,
                dur_istegi=self.bot.dur_istegi,
                whisper_isci_ac=self.whisper_isci_ac,
                tinyasr_coz_fn=self.tinyasr_coz_fn,
                parca_cikar_fn=self.parca_cikar_fn,
                sessizlik_bul_fn=self.sessizlik_bul_fn,
                sure_bul_fn=self.sure_bul_fn,
                systemd_var=self.systemd_var,
            )
            w_sn = time.monotonic() - w_bas
        except SES.SesHatasi as e:
            if self.bot.dur_istegi.is_set():
                return  # iş diskte kalır, açılışta sürer
            self.bot.gunluk("uzun ses çözülemedi:", e)
            self.bot._yaz_sessiz("⚠️ Uzun ses çözülemedi; lütfen tekrar deneyin.", mid)
            shutil.rmtree(is_dizini, ignore_errors=True)
            return

        if self.bot.dur_istegi.is_set():
            return

        bilgi = is_oku(is_dizini) or bilgi
        teslim = bilgi.setdefault("teslim", {"yanki": False, "arsiv": False, "yonlendir": False, "transkript_yol": None})
        if teslim.get("yonlendir") == "basladi":
            self.bot._yaz_sessiz(
                "⚠️ Yazıya dökülen metin yukarıda; asistana ulaştığı doğrulanamadı, gerekirse yineleyin.",
                mid,
            )
            shutil.rmtree(is_dizini, ignore_errors=True)
            return

        if sonuc.get("parca_sayisi", 0) > 0 and sonuc.get("hatali_parca") == sonuc.get("parca_sayisi"):
            self.bot._yaz_sessiz("⚠️ Uzun ses çözülemedi; lütfen tekrar deneyin.", mid)
            shutil.rmtree(is_dizini, ignore_errors=True)
            return

        transkript = (sonuc.get("text") or "").strip()
        sure_sn = float(sonuc.get("duration") or bilgi.get("sure_sn") or 0.0)
        if not transkript:
            self.bot._yaz_sessiz("⚠️ Uzun sesli mesajda konuşma anlaşılamadı; gönderilmedi.", mid)
            shutil.rmtree(is_dizini, ignore_errors=True)
            return

        sinir = uzun_ayari(self.bot.ayar)["uzun_metin_karakter"]
        uzun_metin = len(transkript) > sinir
        sozcuk_sayisi = len(transkript.split())
        sure_txt = sure_bicimle(sure_sn)
        transkript_yol: Path | None = None
        if uzun_metin:
            if teslim.get("transkript_yol") and Path(teslim["transkript_yol"]).is_file():
                transkript_yol = Path(teslim["transkript_yol"])
            else:
                transkript_yol = transkript_koku(self._durum_dizini) / f"ses_{mid}_{bilgi.get('kimlik', 'x')}.txt"
                A._atomik_bayt_yaz(transkript_yol, (transkript + "\n").encode("utf-8"), mod=0o600)
                teslim["transkript_yol"] = str(transkript_yol)
                is_yaz(is_dizini, bilgi)

        # 1) Telegram yankısı / .txt belge teslimi (en çok 3 deneme, artan bekleme)
        yanki_basarisiz = False
        if not teslim.get("yanki"):
            for deneme in range(3):
                try:
                    if uzun_metin and transkript_yol is not None and hasattr(self.bot.tg, "belge_gonder"):
                        ozet = f"🎤 Uzun ses çözüldü ({sure_txt}, {sozcuk_sayisi} sözcük)."
                        self.bot.tg.belge_gonder(
                            self.bot.chat, transkript_yol,
                            dosya_adi=f"transkript_{mid}.txt", aciklama=ozet, yanitla=mid,
                        )
                    else:
                        self.bot.yaz(f"🎤 {transkript}", yanitla=mid)
                    teslim["yanki"] = True
                    is_yaz(is_dizini, bilgi)
                    break
                except TelegramHata as e:
                    self.bot.gunluk("uzun ses yankısı gönderilemedi:", e)
                    if self.bot.dur_istegi.is_set():
                        return
                    if deneme < 2:
                        aralik = self._yanki_bekleme[min(deneme, len(self._yanki_bekleme) - 1)]
                        if self.bot.dur_istegi.wait(float(aralik)):
                            return
                    else:
                        yanki_basarisiz = True

        # 2) Arşiv + gölge (birleşik metinde PIN/kod denetimi)
        ozgun_yol = is_dizini / str(bilgi.get("dosya") or "ozgun.bin")
        kod_bekliyor = GOLGE.uzak_onay_kod_bekliyor(self.bot.uzak_onay, self.bot.chat)
        yasak_kod = kod_bekliyor or ARSIV.kod_iceriyor(transkript)
        arsiv_bilgi = None
        if not teslim.get("arsiv"):
            if ARSIV.arsiv_ayari(self.bot.ayar) is not None and not yasak_kod and ozgun_yol.is_file():
                arsiv_bilgi = ARSIV.arsive_kaydet(
                    self.bot.ayar, ozgun_yol.read_bytes(),
                    model_adi=sonuc["cozen"], metin=transkript, sn=w_sn, cikis=0,
                    ses_obj=bilgi.get("ses_obj"), mid=mid, tarih=bilgi.get("tarih"),
                    sure_sn=sure_sn, ses_turu=str(bilgi.get("ses_turu") or "voice"),
                    kod_bekliyor=kod_bekliyor, uyari_yaz=self.bot.yaz, gunluk=self.bot.gunluk,
                )
            teslim["arsiv"] = True
            is_yaz(is_dizini, bilgi)

        # Gölge TinyASR kuyruğu (whisper bittikten sonra, başka uzun iş yokken aynı parçalama ile)
        golge_cfg = GOLGE.golge_ayari(self.bot.ayar) if bilgi.get("model") == "whisper" else None
        if golge_cfg is not None and not yasak_kod and ozgun_yol.is_file():
            golge_dosya = arsiv_bilgi["dosya"] if isinstance(arsiv_bilgi, dict) and isinstance(arsiv_bilgi.get("dosya"), Path) else None
            if golge_dosya is None:
                gecici_kopya = transkript_koku(self._durum_dizini) / f"golge_{bilgi.get('kimlik', 'x')}_{ozgun_yol.name}"
                shutil.copyfile(ozgun_yol, gecici_kopya)
                os.chmod(gecici_kopya, 0o600)
                golge_dosya = gecici_kopya
                sil_sonra = True
            else:
                sil_sonra = False
            with self._kilit:
                if len(self._golge_kuyruk) < GOLGE.KUYRUK_SINIRI:
                    self._golge_kuyruk.append({
                        "cfg": golge_cfg,
                        "dosya": golge_dosya,
                        "sil_sonra": sil_sonra,
                        "parcalar": list(bilgi.get("parcalar") or []),
                        "arsiv": arsiv_bilgi,
                    })

        # 3) Asistana yönlendirme (uzun ses HİÇBİR ZAMAN onay/"evet" sayılmaz)
        if not teslim.get("yonlendir"):
            if mid is not None:
                self.bot.isaretler.kaydet(mid, transkript[:2000], "kullanıcı")
            aciklama_temiz = (bilgi.get("aciklama") or "").strip()
            if uzun_metin and transkript_yol is not None:
                metin = (
                    f"[Uzun ses transkripti — tamamını aşağıdaki dosyadan oku]\n"
                    f"Dosya: {transkript_yol}\n"
                    f"Süre: {sure_txt}\n"
                    f"Sözcük sayısı: {sozcuk_sayisi}"
                )
            else:
                metin = transkript
            if aciklama_temiz:
                metin = f"{metin}\n\n{aciklama_temiz}"
            teslim["yonlendir"] = "basladi"
            is_yaz(is_dizini, bilgi)
            try:
                rt = bilgi.get("rt")
                if not (rt and self.bot.form_ilet.metin_yaniti(rt.get("message_id"), metin, mid)):
                    self.bot.yonlendir(
                        metin, mid, bilgi.get("oturum"),
                        sesli=True, onay_baglami="", isaret=str(bilgi.get("isaret") or ""),
                    )
            except Exception as e:  # noqa: BLE001
                self.bot.gunluk("uzun ses yönlendirilemedi:", type(e).__name__, str(e)[:120])
                if not self.bot.dur_istegi.is_set():
                    self.bot._yaz_sessiz(
                        "⚠️ Yazıya dökülen metin yukarıda; asistana ulaştığı doğrulanamadı, gerekirse yineleyin.",
                        mid,
                    )
                    shutil.rmtree(is_dizini, ignore_errors=True)
                return
            teslim["yonlendir"] = True
            is_yaz(is_dizini, bilgi)
            if yanki_basarisiz:
                self.bot._yaz_sessiz("⚠️ Transkript yankısı gönderilemedi; metin asistana iletildi.", mid)

        # Teslim tamam: iş dizinini sil
        shutil.rmtree(is_dizini, ignore_errors=True)

    def _golge_tetikle(self) -> None:
        with self._kilit:
            if not self._golge_kuyruk or self._stt_aktif:
                return
            if self._golge_t is not None and self._golge_t.is_alive():
                return
            t = threading.Thread(target=self._golge_dongusu, daemon=True, name="uzun-golge")
            self._golge_t = t
            t.start()

    def _golge_dongusu(self) -> None:
        ffmpeg = str(self.bot.ayar.get("ffmpeg") or SES.VARSAYILAN_FFMPEG)
        cikar = self.parca_cikar_fn or (lambda src, b, s, dst: parca_cikar(src, b, s, dst, ffmpeg=ffmpeg))
        t_coz = self.tinyasr_coz_fn or (lambda d, g, dur: GOLGE.tinyasr_coz(d, g, systemd_var=self.systemd_var, dur_istegi=dur))
        while not self.bot.dur_istegi.is_set():
            with self._kilit:
                if self._stt_aktif or self._bekleyen_is_var_mi("stt") or not self._golge_kuyruk:
                    return
                paket = self._golge_kuyruk.pop(0)
            t0 = time.monotonic()
            dosya: Path = paket["dosya"]
            parcalar: list[dict] = paket["parcalar"]
            sonuclar: dict[int, dict] = {}
            tepe_mb = None
            hatali = False
            kesildi = False
            try:
                with tempfile.TemporaryDirectory(dir=SES.gecici_dizin_hazirla(self._durum_dizini), prefix="ugolge-") as td:
                    for p in parcalar:
                        if self.bot.dur_istegi.is_set() or self._bekleyen_is_var_mi("stt"):
                            kesildi = True
                            break
                        wav_yol = Path(td) / f"p_{p['no']:04d}.wav"
                        try:
                            cikar(dosya, float(p["bas"]), float(p["son"]), wav_yol)
                            g = dict(paket["cfg"])
                            g["zaman_asimi_sn"] = max(float(g.get("zaman_asimi_sn", 15)), (float(p["son"]) - float(p["bas"])) * 2.0)
                            res = t_coz(wav_yol, g, self.bot.dur_istegi)
                            if res.get("tepe_mb") is not None:
                                tepe_mb = max(tepe_mb or 0.0, float(res["tepe_mb"]))
                            if res.get("cikis") == 0 and res.get("metin") is not None:
                                sonuclar[p["no"]] = {"no": p["no"], "metin": res["metin"], "hata": None}
                            else:
                                hatali = True
                        finally:
                            wav_yol.unlink(missing_ok=True)
                if kesildi:
                    if not self.bot.dur_istegi.is_set():
                        with self._kilit:
                            self._golge_kuyruk.insert(0, paket)
                    return
                birlesik = parca_metinlerini_birlestir(parcalar, sonuclar) if sonuclar else None
                arsiv = paket.get("arsiv")
                if isinstance(arsiv, dict) and arsiv.get("dizin") and arsiv.get("sha256"):
                    ARSIV.arsiv_metin_ekle(
                        arsiv["dizin"], arsiv["sha256"], "tinyasr",
                        metin=birlesik, sn=round(time.monotonic() - t0, 3),
                        tepe_mb=tepe_mb, cikis=0 if not hatali else 1,
                        gunluk=self.bot.gunluk,
                    )
            except Exception as e:  # noqa: BLE001
                self.bot.gunluk("uzun gölge STT hatası:", type(e).__name__)
            finally:
                if not kesildi and paket.get("sil_sonra"):
                    try:
                        dosya.unlink(missing_ok=True)
                    except OSError:
                        pass

    # ------------------------------------------------------------------ Uzun TTS bot yolu
    def sesli_yanit_gonder(self, sid: str | None, cevap: str, mid: int | None,
                           hata_bildir: bool = False, gonderildi=None) -> None:
        """Tek parçada bugünkü yolu (kısa öncelik kilidiyle), çok parçada akışlı/kalıcı uzun TTS yolunu koşar."""
        if self.bot.dur_istegi.is_set() or SES.pin_iceriyor(cevap):
            return
        parca_boyu = int(self.bot.ayar.get("tts_azami_karakter", 1500))
        u_ayar = uzun_ayari(self.bot.ayar)
        azami_toplam = 0 if hata_bildir else u_ayar["otomatik_azami_karakter"]
        parcalar = tts_parcala(cevap, parca_boyu=parca_boyu, azami_toplam=azami_toplam, devam_notu=not hata_bildir)
        if not parcalar:
            if hata_bildir and not self.bot.dur_istegi.is_set():
                self.bot._yaz_sessiz("⚠️ Seslendirilecek düz metin bulunamadı.", mid, sid)
            return

        # Tek parçalık metin: bugünkü yol birebir (+ kısa öncelik kilidi)
        if len(parcalar) == 1:
            self.bot._eylem("record_voice")
            girdi_metin = parcalar[0] if (not hata_bildir and DEVAM_NOTU in parcalar[0]) else cevap
            try:
                with self.oncelik_kilidi.kisa():
                    ogg = self.bot.tts_uret(girdi_metin)
            except SES.SesHatasi as e:
                self.bot.gunluk("sesli yanıt üretilemedi:", e)
                if hata_bildir:
                    self.bot._yaz_sessiz(f"⚠️ Sesli yanıt üretilemedi: {str(e)[:160]}", mid, sid)
                return
            except Exception as e:  # noqa: BLE001
                self.bot.gunluk("sesli yanıt üretilemedi:", type(e).__name__)
                if hata_bildir:
                    self.bot._yaz_sessiz(f"⚠️ Sesli yanıt üretilemedi ({type(e).__name__}).", mid, sid)
                return
            if not ogg or self.bot.dur_istegi.is_set():
                if not ogg and hata_bildir and not self.bot.dur_istegi.is_set():
                    self.bot._yaz_sessiz("⚠️ Seslendirilecek düz metin bulunamadı.", mid, sid)
                return
            try:
                ses_mid = self.bot.tg.ses_gonder(self.bot.chat, ogg, yanitla=mid)
            except TelegramHata as e:
                self.bot.gunluk("sesli yanıt gönderilemedi:", e)
                if hata_bildir:
                    self.bot._yaz_sessiz(f"⚠️ Sesli yanıt gönderilemedi: {str(e)[:160]}", mid, sid)
                return
            if ses_mid:
                self.bot.gunluk("sesli ileti gönderildi:", ses_mid, "yanıtladığı:", mid)
                self.bot.isaretler.kaydet(ses_mid, cevap)
                if sid:
                    self.bot.durum.esle([ses_mid], sid)
                if gonderildi:
                    gonderildi(ses_mid)
            return

        # Çok parçalı uzun seslendirme
        if hata_bildir:
            kimlik, is_dizini = is_dizini_olustur(self._durum_dizini, "tts")
            bilgi = {
                "tur": "tts",
                "kimlik": kimlik,
                "olusturma_ts": time.time(),
                "sid": sid,
                "mid": mid,
                "hata_bildir": True,
                "parcalar": parcalar,
                "gonderilen": 0,
            }
            is_yaz(is_dizini, bilgi)
            self._tts_isi_kos(is_dizini, bilgi, gonderildi=gonderildi)
        else:
            with tempfile.TemporaryDirectory(dir=SES.gecici_dizin_hazirla(self._durum_dizini), prefix="utts-") as td:
                is_dizini = Path(td)
                bilgi = {
                    "tur": "tts",
                    "kimlik": "gecici",
                    "olusturma_ts": time.time(),
                    "sid": sid,
                    "mid": mid,
                    "hata_bildir": False,
                    "parcalar": parcalar,
                    "gonderilen": 0,
                }
                is_yaz(is_dizini, bilgi)
                self._tts_isi_kos(is_dizini, bilgi, gonderildi=gonderildi, kalici=False)

    def _tts_isi_kos(self, is_dizini: Path, bilgi: dict, gonderildi=None, kalici: bool = True) -> None:
        sid = bilgi.get("sid")
        mid = bilgi.get("mid")
        hata_bildir = bool(bilgi.get("hata_bildir"))
        try:
            sonuc = uzun_tts_calistir(
                is_dizini, self.bot.ayar,
                dur_istegi=self.bot.dur_istegi,
                oncelik_kilidi=self.oncelik_kilidi,
                wav_uret_fn=self.wav_uret_fn,
                opus_cevir_fn=self.opus_cevir_fn,
                birlestir_fn=self.birlestir_fn,
            )
        except Exception as e:  # noqa: BLE001
            if self.bot.dur_istegi.is_set():
                return  # kalıcı iş diskte kalır, açılışta sürer
            self.bot.gunluk("uzun seslendirme üretilemedi:", type(e).__name__, str(e)[:120])
            if hata_bildir:
                self.bot._yaz_sessiz(f"⚠️ Sesli yanıt üretilemedi: {str(e)[:160]}", mid, sid)
            if kalici:
                shutil.rmtree(is_dizini, ignore_errors=True)
            return

        if self.bot.dur_istegi.is_set():
            return

        bilgi = is_oku(is_dizini) or bilgi
        dosyalar = sonuc["dosyalar"]
        kismi = sonuc["kismi_hata"]
        if kismi is not None and not bilgi.get("kismi_bildirildi"):
            no, hata = kismi
            ek = " O ana dek üretilen bölüm gönderiliyor." if dosyalar else ""
            self.bot._yaz_sessiz(f"⚠️ Seslendirme {no}. parçada durdu ({hata[:100]}).{ek}", mid, sid)
            bilgi["kismi_bildirildi"] = True
            if kalici:
                is_yaz(is_dizini, bilgi)
        if not dosyalar:
            if kalici:
                shutil.rmtree(is_dizini, ignore_errors=True)
            return

        toplam = len(dosyalar)
        baslangic = int(bilgi.get("gonderilen") or 0)
        son_mid = None
        for idx in range(baslangic, toplam):
            if self.bot.dur_istegi.is_set():
                return
            d = dosyalar[idx]
            aciklama = f"{idx + 1}/{toplam}" if toplam > 1 else None
            ses_mid = None
            son_hata: TelegramHata | None = None
            deneme_sayisi = 1 + len(self._tts_gonder_bekleme) if kalici else 1
            for deneme in range(deneme_sayisi):
                if self.bot.dur_istegi.is_set():
                    return
                try:
                    ses_mid = self.bot.tg.ses_gonder(
                        self.bot.chat, d["yol"], yanitla=mid,
                        sure=int(round(d["sure_sn"])) if d["sure_sn"] > 0 else None,
                        dosya_adi=f"yanit_{idx + 1}.ogg" if toplam > 1 else "yanit.ogg",
                        aciklama=aciklama,
                    )
                    son_hata = None
                    break
                except TelegramHata as e:
                    son_hata = e
                    self.bot.gunluk("uzun sesli yanıt gönderilemedi:", e)
                    if getattr(e, "zaman_asimi", False) or "TimeoutError" in str(e):
                        break  # sonuç belirsiz: çift gönderim olmaması için yineleme yok
                    if deneme < deneme_sayisi - 1:
                        bekle = float(self._tts_gonder_bekleme[deneme])
                        if self.bot.dur_istegi.wait(bekle):
                            return
            if son_hata is not None:
                if hata_bildir and not self.bot.dur_istegi.is_set():
                    self.bot._yaz_sessiz(
                        f"⚠️ Sesli yanıt gönderilemedi ({idx}/{toplam} dosya gönderildi): {str(son_hata)[:140]}",
                        mid, sid,
                    )
                if kalici and not self.bot.dur_istegi.is_set():
                    shutil.rmtree(is_dizini, ignore_errors=True)
                return
            son_mid = ses_mid
            if ses_mid:
                self.bot.gunluk("sesli ileti gönderildi:", ses_mid, "yanıtladığı:", mid, f"({idx + 1}/{toplam})")
                self.bot.isaretler.kaydet(ses_mid, str(d.get("metin") or "")[:2000])
                if sid:
                    self.bot.durum.esle([ses_mid], sid)
            bilgi["gonderilen"] = idx + 1
            if kalici:
                is_yaz(is_dizini, bilgi)
        if son_mid and gonderildi:
            gonderildi(son_mid)
        if kalici:
            shutil.rmtree(is_dizini, ignore_errors=True)


# ------------------------------------------------------------------ Denetçi CLI
def _cli(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python3 -m yonlendirici.uzun_ses",
                                 description="Uzun ses tanıma ve seslendirme aracı (Telegram'a dokunmaz).")
    alt = ap.add_subparsers(dest="komut", required=True)

    p_coz = alt.add_parser("coz", help="Uzun ses dosyasını parçalayarak metne çevirir.")
    p_coz.add_argument("dosya", help="Çözülecek ses dosyası")
    p_coz.add_argument("--model", choices=GOLGE.MODELLER, default=GOLGE.VARSAYILAN_MODEL)
    p_coz.add_argument("--is-dizini", dest="is_dizini", default=None, help="Kalıcı iş dizini (yoksa geçici)")

    p_ses = alt.add_parser("seslendir", help="Metin dosyasını parçalayarak OGG/Opus dosyalarına çevirir.")
    p_ses.add_argument("metin_dosyasi", help="Okunacak UTF-8 metin dosyası")
    p_ses.add_argument("--cikti", required=True, help="Çıktı OGG dosyalarının yazılacağı klasör")

    args = ap.parse_args(argv)
    ayar = A.ayar_yukle()
    t0 = time.monotonic()

    if args.komut == "coz":
        kaynak = Path(args.dosya).resolve()
        if not kaynak.is_file():
            print(json.dumps({"ok": False, "hata": f"dosya yok: {kaynak}"}, ensure_ascii=False))
            return 2
        gecici_ctx = None
        if args.is_dizini:
            is_d = Path(args.is_dizini).resolve()
            is_d.mkdir(mode=0o700, parents=True, exist_ok=True)
        else:
            gecici_ctx = tempfile.TemporaryDirectory(prefix="uzun-stt-cli-")
            is_d = Path(gecici_ctx.name)
        try:
            ozgun_ad = f"ozgun{kaynak.suffix or '.bin'}"
            if not (is_d / ozgun_ad).is_file():
                shutil.copyfile(kaynak, is_d / ozgun_ad)
                os.chmod(is_d / ozgun_ad, 0o600)
            if is_oku(is_d) is None:
                is_yaz(is_d, {
                    "tur": "stt", "kimlik": is_d.name, "olusturma_ts": time.time(),
                    "model": args.model, "dosya": ozgun_ad, "parcalar": [],
                })
            sonuc = uzun_stt_calistir(is_d, ayar)
            print(json.dumps({
                "ok": True,
                "model": args.model,
                "metin": sonuc["text"],
                "ses_suresi_sn": sonuc["duration"],
                "islem_suresi_sn": round(time.monotonic() - t0, 3),
                "parca_sayisi": sonuc["parca_sayisi"],
                "hatali_parca": sonuc["hatali_parca"],
            }, ensure_ascii=False))
            return 0
        finally:
            if gecici_ctx is not None:
                gecici_ctx.cleanup()

    # seslendir
    metin_yol = Path(args.metin_dosyasi).resolve()
    if not metin_yol.is_file():
        print(json.dumps({"ok": False, "hata": f"dosya yok: {metin_yol}"}, ensure_ascii=False))
        return 2
    cikti_d = Path(args.cikti).resolve()
    cikti_d.mkdir(parents=True, exist_ok=True)
    metin = metin_yol.read_text(encoding="utf-8")
    parca_boyu = int(ayar.get("tts_azami_karakter", 1500))
    parcalar = tts_parcala(metin, parca_boyu=parca_boyu, azami_toplam=0, devam_notu=False)
    with tempfile.TemporaryDirectory(prefix="uzun-tts-cli-") as td:
        is_d = Path(td)
        is_yaz(is_d, {"tur": "tts", "kimlik": "cli", "olusturma_ts": time.time(), "parcalar": parcalar})
        sonuc = uzun_tts_calistir(is_d, ayar, cikti_dizini=cikti_d)
    print(json.dumps({
        "ok": True,
        "dosyalar": [str(d["yol"]) for d in sonuc["dosyalar"]],
        "ses_suresi_sn": sonuc["sure_sn"],
        "islem_suresi_sn": round(time.monotonic() - t0, 3),
        "parca_sayisi": len(parcalar),
        "kismi_hata": sonuc["kismi_hata"],
    }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(_cli())
