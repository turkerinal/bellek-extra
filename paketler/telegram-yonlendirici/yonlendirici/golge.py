"""Gölge STT kıyası (yalnız stdlib): üretimdeki whisper yolunun yanında ufakzeka-kulak'ı çalıştırıp kayıt tutar.

Ana yol hiç değişmez ve gölgeyi beklemez: gölge kendi iş parçacığında, ses baytlarını stdin ile alan ayrı bir
transient systemd biriminde (`golge_isci.py`) çalışır. Her hata ya da zaman aşımı yalnız günlüğe yazılır.
Ses dosyası saklanmaz; günlüğe kullanıcı metni (iki transkript) dışında kişisel veri yazılmaz.

Ayar (`ayar.json`, üst düzey `ses.golge`; blok yoksa gölge tamamen kapalıdır ve hiçbir ek iş yapılmaz):
    "ses": {"golge": {"acik": true, ...}}   # blok varsa `acik` varsayılanı true
"""

from __future__ import annotations

import json
import os
import selectors
import shutil
import subprocess
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

GOLGE_ISCI = Path(__file__).resolve().with_name("golge_isci.py")
_KOK = "~/.local/share/telegram-yonlendirici/golge"
VARSAYILAN = {
    "acik": True,
    "python": f"{_KOK}/venv/bin/python",
    "model_dizini": f"{_KOK}/models/ufakzeka-kulak/sherpa-onnx-tdt",
    "vad_model": f"{_KOK}/models/silero_vad.onnx",
    "azami_parca_sn": 30,
    "zaman_asimi_sn": 15,
    "bellek_siniri": "2G",
    "gunluk": "~/.local/state/telegram-yonlendirici/golge.jsonl",
    "systemd_run": True,
}
_CIKTI_SINIRI = 256 * 1024
_WHISPER_BEKLEME_SN = 3600.0  # whisper sonucu hiç gelmezse kayıt yine de yazılır


def golge_ayari(ayar: dict) -> dict | None:
    """Etkin gölge ayarını döndürür; `ses.golge` yoksa ya da kapalıysa None (bugünkü davranış)."""
    ses = ayar.get("ses") if isinstance(ayar, dict) else None
    if not isinstance(ses, dict):
        return None
    g = ses.get("golge")
    if g is True:
        g = {}
    if not isinstance(g, dict):
        return None
    sonuc = {**VARSAYILAN, **g}
    if not sonuc.get("acik"):
        return None
    return sonuc


def golge_komutu(g: dict, ffmpeg: str | None = None, systemd_var: bool | None = None) -> list[str]:
    py = os.path.expanduser(str(g["python"]))
    cmd = [py, "-I", str(GOLGE_ISCI),
           "--model-dizini", os.path.expanduser(str(g["model_dizini"])),
           "--vad-model", os.path.expanduser(str(g["vad_model"])),
           "--azami-parca-sn", str(float(g["azami_parca_sn"]))]
    if ffmpeg:
        cmd += ["--ffmpeg", str(ffmpeg)]
    if systemd_var is None:
        systemd_var = bool(shutil.which("systemd-run"))
    if g.get("systemd_run", True) and systemd_var:
        sure = int(float(g["zaman_asimi_sn"])) + 5
        return ["systemd-run", "--user", "--quiet", "--wait", "--pipe", "--collect",
                "-p", f"MemoryMax={g['bellek_siniri']}", "-p", f"RuntimeMaxSec={sure}",
                "-p", "Nice=10", "-p", "CPUWeight=20", *cmd]
    return cmd


def _durdur(p: subprocess.Popen) -> None:
    """Önce SIGTERM (systemd-run birimi kapatsın), sonra SIGKILL."""
    for adim in (p.terminate, p.kill):
        try:
            adim()
        except OSError:
            pass
        try:
            p.wait(timeout=1.0)
            return
        except subprocess.TimeoutExpired:
            continue


def alt_surec_girdili(cmd: list[str], girdi: bytes, sure: float) -> tuple[int, str, str]:
    """Komutu stdin'e `girdi` vererek en çok `sure` saniye çalıştırır; aşılırsa durdurup TimeoutError atar."""
    p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                         start_new_session=True)
    assert p.stdin is not None and p.stdout is not None and p.stderr is not None

    def _besle():
        try:
            p.stdin.write(girdi)
        except OSError:
            pass
        finally:
            try:
                p.stdin.close()
            except OSError:
                pass

    threading.Thread(target=_besle, daemon=True, name="golge-stdin").start()
    out, err = bytearray(), bytearray()
    son = time.monotonic() + max(0.1, float(sure))
    asim = False
    try:
        with selectors.DefaultSelector() as sel:
            sel.register(p.stdout, selectors.EVENT_READ, out)
            sel.register(p.stderr, selectors.EVENT_READ, err)
            while sel.get_map():
                kalan = son - time.monotonic()
                if kalan <= 0:
                    asim = True
                    break
                for k, _ in sel.select(timeout=kalan):
                    parca = os.read(k.fd, 8192)
                    if not parca:
                        sel.unregister(k.fileobj)
                    elif len(k.data) < _CIKTI_SINIRI:
                        k.data.extend(parca[: _CIKTI_SINIRI - len(k.data)])
        if not asim:
            try:
                p.wait(timeout=max(0.0, son - time.monotonic()))
            except subprocess.TimeoutExpired:
                asim = True
        if asim:
            _durdur(p)
    finally:
        for b in (p.stdout, p.stderr):
            try:
                b.close()
            except OSError:
                pass
    if asim:
        raise TimeoutError(f"zaman aşımı ({float(sure):g} sn)")
    return p.returncode, out.decode("utf-8", "replace"), err.decode("utf-8", "replace")


def _json_oku(cikti: str) -> dict | None:
    for satir in reversed((cikti or "").strip().splitlines()):
        s = satir.strip()
        if s.startswith("{"):
            try:
                v = json.loads(s)
            except ValueError:
                continue
            if isinstance(v, dict):
                return v
    return None


def kayit_olustur(*, zaman: str, ses_sn, whisper_metin, golge_metin, whisper_sn, golge_sn, golge_tepe_rss_mb,
                  hata, whisper_hata=None, parca=None) -> dict:
    """Günlüğe yazılacak tek kaydın sabit biçimi (alan adları ve sırası testle korunur)."""
    return {
        "zaman": zaman,
        "ses_sn": ses_sn,
        "whisper_metin": whisper_metin,
        "golge_metin": golge_metin,
        "whisper_sn": whisper_sn,
        "golge_sn": golge_sn,
        "golge_tepe_rss_mb": golge_tepe_rss_mb,
        "hata": hata,
        "whisper_hata": whisper_hata,
        "parca": parca,
    }


def satir_yaz(yol: str | Path, kayit: dict) -> None:
    """JSON satırını 0600 izinli günlük dosyasına ekler (tek write çağrısı)."""
    p = Path(os.path.expanduser(str(yol)))
    p.parent.mkdir(parents=True, exist_ok=True)
    veri = (json.dumps(kayit, ensure_ascii=False) + "\n").encode("utf-8")
    fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    try:
        os.write(fd, veri)
    finally:
        os.close(fd)


class GolgeIs:
    """Tek sesli mesaj için gölge çözüm. `baslat()` hemen döner; `whisper_bitti()` hiç beklemez."""

    def __init__(self, g: dict, veri: bytes, ffmpeg: str | None = None, calistir=None, gunluk=None,
                 systemd_var: bool | None = None, whisper_bekleme_sn: float = _WHISPER_BEKLEME_SN):
        self.g = g
        self._veri = veri
        self._ffmpeg = ffmpeg
        self._calistir = calistir or alt_surec_girdili
        self._gunluk = gunluk or (lambda *a: None)
        self._systemd_var = systemd_var
        self._whisper_bekleme_sn = whisper_bekleme_sn
        self._whisper = threading.Event()
        self._whisper_sonuc: dict = {}
        self.bitti = threading.Event()
        self.kayit: dict | None = None
        self._zaman = datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")

    def baslat(self) -> "GolgeIs":
        threading.Thread(target=self._kos, daemon=True, name="golge-stt").start()
        return self

    def whisper_bitti(self, metin: str | None, sure_sn: float | None, ses_sn: float | None = None,
                      hata: str | None = None) -> None:
        self._whisper_sonuc = {"metin": metin, "sn": sure_sn, "ses_sn": ses_sn, "hata": hata}
        self._whisper.set()

    def _coz(self) -> tuple[dict | None, float, str | None]:
        t = time.monotonic()
        try:
            cmd = golge_komutu(self.g, ffmpeg=self._ffmpeg, systemd_var=self._systemd_var)
            rc, out, err = self._calistir(cmd, self._veri, float(self.g["zaman_asimi_sn"]))
            sure = time.monotonic() - t
            if rc != 0:
                neden = next((s.strip() for s in reversed((err or "").splitlines()) if s.strip()), "")
                return None, sure, f"çıkış kodu {rc}{': ' + neden[:160] if neden else ''}"
            veri = _json_oku(out)
            if veri is None or not isinstance(veri.get("text"), str):
                return None, sure, "beklenmeyen gölge çıktısı"
            return veri, sure, None
        except TimeoutError as e:
            return None, time.monotonic() - t, str(e)
        except Exception as e:  # noqa: BLE001
            return None, time.monotonic() - t, f"{type(e).__name__}: {str(e)[:160]}"
        finally:
            self._veri = b""  # ses baytları bellekte tutulmaz

    def _kos(self) -> None:
        try:
            veri, sure, hata = self._coz()
            self._whisper.wait(self._whisper_bekleme_sn)
            w = self._whisper_sonuc
            ses_sn = (veri or {}).get("duration") or w.get("ses_sn")
            self.kayit = kayit_olustur(
                zaman=self._zaman,
                ses_sn=ses_sn,
                whisper_metin=w.get("metin"),
                golge_metin=(veri or {}).get("text"),
                whisper_sn=None if w.get("sn") is None else round(float(w["sn"]), 3),
                golge_sn=round(sure, 3),
                golge_tepe_rss_mb=(veri or {}).get("tepe_rss_mb"),
                hata=hata if hata else None,
                whisper_hata=w.get("hata") if w else "whisper sonucu gelmedi",
                parca=(veri or {}).get("parca"),
            )
            satir_yaz(self.g["gunluk"], self.kayit)
            if hata:
                self._gunluk("gölge STT hatası:", hata)
        except Exception as e:  # noqa: BLE001
            try:
                self._gunluk("gölge STT kaydı yazılamadı:", type(e).__name__)
            except Exception:  # noqa: BLE001
                pass
        finally:
            self.bitti.set()


def golge_baslat(ayar: dict, dosya: Path, gunluk=None, **kw) -> GolgeIs | None:
    """Ayar açıksa dosyayı belleğe okuyup gölge işini başlatır; kapalıysa hiçbir şey yapmaz. Asla istisna atmaz."""
    g = golge_ayari(ayar)
    if g is None:
        return None
    try:
        veri = Path(dosya).read_bytes()
        ffmpeg = ayar.get("ffmpeg") or None
        return GolgeIs(g, veri, ffmpeg=ffmpeg, gunluk=gunluk, **kw).baslat()
    except Exception as e:  # noqa: BLE001
        if gunluk:
            try:
                gunluk("gölge STT başlatılamadı:", type(e).__name__)
            except Exception:  # noqa: BLE001
                pass
        return None

