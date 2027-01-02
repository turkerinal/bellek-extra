"""Sessiz gölge STT kıyası ve `ses.model` seçimi (yalnız stdlib).

- `ses.model`: "tinyasr" (varsayılan) | "whisper".
  "tinyasr" iken ana çözüm `ses stt coz --json` ile yapılır; whisper koşmaz, gölge kendiliğinden durur,
  arşiv sürer. TinyASR çökerse ya da kurulu değilse o iletide whisper'a düşülür.
- `ses.golge`: whisper BİTTİKTEN sonra arka iş parçacığında `ses stt coz --json <dosya>` koşar; yanıtı ve
  yönlendirmeyi hiç geciktirmez. Süreç içi tek kilit (aynı anda bir gölge, kuyruk en çok 3; fazlası günlükte
  "atlandı", ses yine arşivlenir). Süre ve tepe RAM `golge_isci.py` sarmalayıcısıyla ölçülür.
"""

from __future__ import annotations

from collections import deque
import json
import os
import selectors
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

from . import ses_arsivi as ARSIV

GOLGE_ISCI = Path(__file__).resolve().with_name("golge_isci.py")
KUYRUK_SINIRI = 3
MODELLER = ("tinyasr", "whisper")
VARSAYILAN_MODEL = MODELLER[0]
VARSAYILAN = {
    "acik": True,
    "ses_komutu": None,
    "zaman_asimi_sn": 15,
    "bellek_siniri": "2G",
    "systemd_run": True,
}
_BILINEN_ANAHTARLAR = ("acik", "ses_komutu", "zaman_asimi_sn", "bellek_siniri", "systemd_run")
_CIKTI_SINIRI = 512 * 1024

uzak_onay_kod_bekliyor = ARSIV.uzak_onay_kod_bekliyor


def varsayilan_ses_komutu() -> str:
    """PATH'te `ses` varsa onu, yoksa `~/.local/bin/ses` yolunu döndürür."""
    return shutil.which("ses") or os.path.expanduser("~/.local/bin/ses")


def golge_ayari(ayar: dict) -> dict | None:
    """Etkin gölge ayarını döndürür; `ses.golge` yoksa ya da kapalıysa None. Eski anahtarlar sessizce yok sayılır."""
    ses = ayar.get("ses") if isinstance(ayar, dict) else None
    if not isinstance(ses, dict):
        return None
    g = ses.get("golge")
    if g is True:
        g = {}
    if not isinstance(g, dict):
        return None
    sonuc = dict(VARSAYILAN)
    for k in _BILINEN_ANAHTARLAR:
        if k in g:
            sonuc[k] = g[k]
    if not sonuc.get("acik"):
        return None
    ses_cmd = sonuc.get("ses_komutu")
    sonuc["ses_komutu"] = os.path.expanduser(str(ses_cmd)) if ses_cmd else varsayilan_ses_komutu()
    return sonuc


def ses_modeli(ayar: dict, gunluk=None) -> str:
    ses = ayar.get("ses") if isinstance(ayar, dict) else None
    m = ses.get("model") if isinstance(ses, dict) else None
    if m in MODELLER:
        return m
    if m not in (None, "") and gunluk:
        try:
            gunluk(f"tanınmayan ses.model değeri, {VARSAYILAN_MODEL} kullanılıyor:", repr(m))
        except Exception:
            pass
    return VARSAYILAN_MODEL


def tinyasr_hazir(ayar: dict, calistir) -> bool:
    try:
        durum = _json_oku(calistir([_tinyasr_ayari(ayar)["ses_komutu"], "stt", "durum", "--json"]))
    except (OSError, subprocess.SubprocessError):
        return False
    return bool(durum and durum.get("ready") is True)


def _tinyasr_ayari(ayar: dict) -> dict:
    """Ana çözüm `ses.model == 'tinyasr'` için çalıştırma ayarları (ses.golge alanları varsa kullanır)."""
    ses = ayar.get("ses") if isinstance(ayar, dict) else None
    g = ses.get("golge") if isinstance(ses, dict) and isinstance(ses.get("golge"), dict) else {}
    ses_cmd = g.get("ses_komutu")
    return {
        "acik": True,
        "ses_komutu": os.path.expanduser(str(ses_cmd)) if ses_cmd else varsayilan_ses_komutu(),
        "zaman_asimi_sn": g.get("zaman_asimi_sn", float(ayar.get("stt_azami_sn", 300))),
        "bellek_siniri": g.get("bellek_siniri", VARSAYILAN["bellek_siniri"]),
        "systemd_run": g.get("systemd_run", VARSAYILAN["systemd_run"]),
    }


def golge_komutu(g: dict, dosya: str | Path, systemd_var: bool | None = None) -> list[str]:
    """`golge_isci.py` sarmalayıcısı üzerinden `ses stt coz --json <dosya>` komutunu oluşturur."""
    ses_cmd = os.path.expanduser(str(g.get("ses_komutu") or varsayilan_ses_komutu()))
    cmd = [sys.executable, "-I", str(GOLGE_ISCI), "--", ses_cmd, "stt", "coz", "--json", str(dosya)]
    if systemd_var is None:
        systemd_var = bool(shutil.which("systemd-run"))
    if g.get("systemd_run", True) and systemd_var:
        sure = int(float(g["zaman_asimi_sn"])) + 5
        return [
            "systemd-run", "--user", "--quiet", "--wait", "--pipe", "--collect",
            "-p", f"MemoryMax={g['bellek_siniri']}", "-p", f"RuntimeMaxSec={sure}",
            "-p", "Nice=10", "-p", "CPUWeight=20", *cmd,
        ]
    return cmd


def _durdur(p: subprocess.Popen) -> None:
    """Önce SIGTERM (systemd-run birimi kapatsın), sonra gerekirse süreç grubuna SIGKILL."""
    try:
        p.terminate()
    except OSError:
        pass
    try:
        p.wait(timeout=1.0)
        return
    except subprocess.TimeoutExpired:
        pass
    try:
        os.killpg(p.pid, signal.SIGKILL)
    except OSError:
        try:
            p.kill()
        except OSError:
            pass
    try:
        p.wait(timeout=5.0)
    except subprocess.TimeoutExpired:
        pass


def alt_surec_calistir(cmd: list[str], sure: float,
                       dur_istegi: threading.Event | None = None) -> tuple[int, str, str]:
    """Komutu en çok `sure` saniye çalıştırır; aşılırsa durdurup TimeoutError atar."""
    p = subprocess.Popen(
        cmd,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        start_new_session=True,
    )
    assert p.stdout is not None and p.stderr is not None
    out, err = bytearray(), bytearray()
    son = time.monotonic() + max(0.1, float(sure))
    asim = False
    iptal = False
    try:
        with selectors.DefaultSelector() as sel:
            sel.register(p.stdout, selectors.EVENT_READ, out)
            sel.register(p.stderr, selectors.EVENT_READ, err)
            while sel.get_map():
                if dur_istegi is not None and dur_istegi.is_set():
                    iptal = True
                    break
                kalan = son - time.monotonic()
                if kalan <= 0:
                    asim = True
                    break
                bekle = min(kalan, 0.25) if dur_istegi is not None else kalan
                for k, _ in sel.select(timeout=bekle):
                    parca = os.read(k.fd, 8192)
                    if not parca:
                        sel.unregister(k.fileobj)
                    elif len(k.data) < _CIKTI_SINIRI:
                        k.data.extend(parca[: _CIKTI_SINIRI - len(k.data)])
        if not asim and not iptal:
            try:
                p.wait(timeout=max(0.0, son - time.monotonic()))
            except subprocess.TimeoutExpired:
                asim = True
        if asim or iptal:
            _durdur(p)
    finally:
        for b in (p.stdout, p.stderr):
            try:
                b.close()
            except OSError:
                pass
    if iptal:
        raise RuntimeError("işlem durduruldu")
    if asim:
        raise TimeoutError(f"zaman aşımı ({float(sure):g} sn)")
    return p.returncode, out.decode("utf-8", "replace"), err.decode("utf-8", "replace")


def _json_oku(cikti: str) -> dict | None:
    """Tek satırlı ya da çok satırlı (`indent=2`) JSON sözlüğünü okur; önde uyarı varsa atlar."""
    temiz = (cikti or "").strip()
    if not temiz:
        return None
    try:
        v = json.loads(temiz)
        if isinstance(v, dict):
            return v
    except ValueError:
        pass
    for satir in reversed(temiz.splitlines()):
        s = satir.strip()
        if s.startswith("{"):
            try:
                v = json.loads(s)
            except ValueError:
                continue
            if isinstance(v, dict):
                return v
    bas = temiz.find("{")
    while bas != -1:
        try:
            v = json.loads(temiz[bas:])
            if isinstance(v, dict):
                return v
        except ValueError:
            pass
        bas = temiz.find("{", bas + 1)
    return None


def _son_satir(err: str) -> str:
    return next((s.strip() for s in reversed((err or "").splitlines()) if s.strip()), "")[:160]


def tinyasr_coz(
    dosya: str | Path,
    g: dict,
    *,
    calistir=None,
    systemd_var: bool | None = None,
    dur_istegi: threading.Event | None = None,
) -> dict:
    """Tek ses dosyasını `golge_isci.py` → `ses stt coz --json` ile çözer; asla istisna atmaz."""
    t = time.monotonic()
    kos = calistir or alt_surec_calistir
    try:
        cmd = golge_komutu(g, dosya, systemd_var=systemd_var)
        rc, out, err = kos(cmd, float(g["zaman_asimi_sn"]), dur_istegi)
        gecen = round(time.monotonic() - t, 3)
        if rc != 0:
            neden = _son_satir(err)
            return {"metin": None, "sure_sn": None, "sn": gecen, "tepe_mb": None, "cikis": rc,
                    "hata": f"çıkış kodu {rc}{': ' + neden if neden else ''}"}
        sarma = _json_oku(out)
        if sarma is None or "rc" not in sarma:
            return {"metin": None, "sure_sn": None, "sn": gecen, "tepe_mb": None, "cikis": 1,
                    "hata": "beklenmeyen ölçüm çıktısı"}
        ic_rc = int(sarma.get("rc", 1))
        sn = sarma.get("sure_sn")
        sn = gecen if sn is None else round(float(sn), 3)
        tepe_mb = sarma.get("tepe_rss_mb")
        if ic_rc != 0:
            neden = _son_satir(str(sarma.get("stderr") or ""))
            return {"metin": None, "sure_sn": None, "sn": sn, "tepe_mb": tepe_mb, "cikis": ic_rc,
                    "hata": f"çıkış kodu {ic_rc}{': ' + neden if neden else ''}"}
        veri = _json_oku(str(sarma.get("stdout") or ""))
        if veri is None or not isinstance(veri.get("text"), str):
            return {"metin": None, "sure_sn": None, "sn": sn, "tepe_mb": tepe_mb, "cikis": 1,
                    "hata": "beklenmeyen tinyasr çıktısı"}
        sure_sn = veri.get("duration")
        try:
            sure_sn = None if sure_sn is None else float(sure_sn)
        except (TypeError, ValueError):
            sure_sn = None
        return {"metin": veri["text"].strip(), "sure_sn": sure_sn, "sn": sn, "tepe_mb": tepe_mb,
                "cikis": 0, "hata": None}
    except TimeoutError as e:
        return {"metin": None, "sure_sn": None, "sn": round(time.monotonic() - t, 3), "tepe_mb": None,
                "cikis": -1, "hata": str(e)}
    except Exception as e:  # noqa: BLE001
        return {"metin": None, "sure_sn": None, "sn": round(time.monotonic() - t, 3), "tepe_mb": None,
                "cikis": 127, "hata": f"{type(e).__name__}: {str(e)[:160]}"}


class GolgeKuyrugu:
    """Süreç içi tek kilitli, en çok `KUYRUK_SINIRI` (3) bekleyen iş tutan arka plan gölge kuyruğu."""

    def __init__(self, sinir: int = KUYRUK_SINIRI):
        self.sinir = sinir
        self._kilit = threading.Lock()
        self._bekleyen: deque = deque()
        self._calisiyor = False

    def ekle(
        self,
        g: dict,
        veri: bytes,
        *,
        arsiv: dict | None = None,
        uzanti: str = "ogg",
        gecici_kok: Path | None = None,
        calistir=None,
        systemd_var: bool | None = None,
        gunluk=None,
    ) -> threading.Event | None:
        """Gölge işini kuyruğa ekler ve hemen döner. Kuyruk doluysa günlüğe 'atlandı' yazar ve None döner."""
        with self._kilit:
            if self._calisiyor and len(self._bekleyen) >= self.sinir:
                if gunluk:
                    try:
                        gunluk("gölge STT atlandı: kuyruk dolu")
                    except Exception:  # noqa: BLE001
                        pass
                return None
            bitti = threading.Event()
            self._bekleyen.append((g, veri, arsiv, uzanti, gecici_kok, calistir, systemd_var, gunluk, bitti))
            if not self._calisiyor:
                self._calisiyor = True
                threading.Thread(target=self._dongu, daemon=True, name="golge-stt").start()
            return bitti

    def _dongu(self) -> None:
        while True:
            with self._kilit:
                if not self._bekleyen:
                    self._calisiyor = False
                    return
                is_paketi = self._bekleyen.popleft()
            self._calistir(is_paketi)

    @staticmethod
    def _calistir(is_paketi) -> None:
        g, veri, arsiv, uzanti, gecici_kok, calistir, systemd_var, gunluk, bitti = is_paketi
        try:
            arsiv_dosya = arsiv.get("dosya") if isinstance(arsiv, dict) else None
            if isinstance(arsiv_dosya, Path) and arsiv_dosya.is_file():
                res = tinyasr_coz(arsiv_dosya, g, calistir=calistir, systemd_var=systemd_var)
            else:
                if gecici_kok is not None:
                    Path(gecici_kok).mkdir(mode=0o700, parents=True, exist_ok=True)
                with tempfile.TemporaryDirectory(dir=gecici_kok, prefix="golge-") as td:
                    gecici = Path(td) / f"ses.{uzanti}"
                    fd = os.open(gecici, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
                    try:
                        os.write(fd, veri)
                    finally:
                        os.close(fd)
                    res = tinyasr_coz(gecici, g, calistir=calistir, systemd_var=systemd_var)
            if res["hata"] and gunluk:
                try:
                    gunluk("gölge STT hatası:", res["hata"])
                except Exception:  # noqa: BLE001
                    pass
            if isinstance(arsiv, dict) and arsiv.get("dizin") and arsiv.get("sha256"):
                ARSIV.arsiv_metin_ekle(
                    arsiv["dizin"], arsiv["sha256"], "tinyasr",
                    metin=res["metin"], sn=res["sn"], tepe_mb=res["tepe_mb"], cikis=res["cikis"],
                    gunluk=gunluk,
                )
        except Exception as e:  # noqa: BLE001
            if gunluk:
                try:
                    gunluk("gölge STT işlenemedi:", type(e).__name__)
                except Exception:  # noqa: BLE001
                    pass
        finally:
            bitti.set()


_KUYRUK = GolgeKuyrugu()


def ses_coz_ve_kaydet(
    ayar: dict,
    dosya: Path,
    whisper_coz,
    *,
    ses_obj: dict | None = None,
    mid: int | None = None,
    tarih: int | float | None = None,
    ses_turu: str = "voice",
    gecici_kok: Path | None = None,
    kod_bekliyor: bool = False,
    uyari_yaz=None,
    gunluk=None,
    dur_istegi: threading.Event | None = None,
    calistir=None,
    systemd_var: bool | None = None,
    kuyruk: GolgeKuyrugu | None = None,
) -> dict:
    """Ana STT çözümü + arşivleme + whisper sonrası sessiz gölge kuyruklama."""
    model = ses_modeli(ayar, gunluk=gunluk)
    arsiv_acik = ARSIV.arsiv_ayari(ayar) is not None
    golge_cfg = golge_ayari(ayar) if model == "whisper" else None

    if model == "whisper" and not arsiv_acik and golge_cfg is None:
        return whisper_coz(dosya)

    veri = Path(dosya).read_bytes()

    if model == "tinyasr":
        t_res = tinyasr_coz(dosya, _tinyasr_ayari(ayar), calistir=calistir, systemd_var=systemd_var,
                            dur_istegi=dur_istegi)
        if t_res["cikis"] == 0 and t_res["metin"] is not None:
            if arsiv_acik:
                ARSIV.arsive_kaydet(
                    ayar, veri, model_adi="tinyasr", metin=t_res["metin"],
                    sn=t_res["sn"], tepe_mb=t_res["tepe_mb"], cikis=0,
                    ses_obj=ses_obj, mid=mid, tarih=tarih, sure_sn=t_res["sure_sn"],
                    ses_turu=ses_turu, kod_bekliyor=kod_bekliyor,
                    uyari_yaz=uyari_yaz, gunluk=gunluk,
                )
            return {"text": t_res["metin"], "duration": float(t_res["sure_sn"] or 0.0)}
        if gunluk:
            try:
                gunluk("TinyASR başarısız, whisper'a düşülüyor:", t_res["hata"] or f"çıkış {t_res['cikis']}")
            except Exception:  # noqa: BLE001
                pass
        w_bas = time.monotonic()
        sonuc = whisper_coz(dosya)
        w_sn = time.monotonic() - w_bas
        if arsiv_acik:
            w_metin = (sonuc.get("text") if isinstance(sonuc, dict) else str(sonuc or "")).strip()
            w_sure = sonuc.get("duration") if isinstance(sonuc, dict) else None
            w_tepe = sonuc.get("tepe_mb") if isinstance(sonuc, dict) else None
            ARSIV.arsive_kaydet(
                ayar, veri, model_adi="whisper-turbo", metin=w_metin,
                sn=w_sn, tepe_mb=w_tepe, cikis=0,
                ses_obj=ses_obj, mid=mid, tarih=tarih, sure_sn=w_sure,
                ses_turu=ses_turu, kod_bekliyor=kod_bekliyor,
                ek_metinler={"tinyasr": {"metin": None, "sn": t_res["sn"],
                                         "tepe_mb": t_res["tepe_mb"], "cikis": t_res["cikis"]}},
                uyari_yaz=uyari_yaz, gunluk=gunluk,
            )
        return sonuc

    w_bas = time.monotonic()
    sonuc = whisper_coz(dosya)
    w_sn = time.monotonic() - w_bas
    w_metin = (sonuc.get("text") if isinstance(sonuc, dict) else str(sonuc or "")).strip()
    w_sure = sonuc.get("duration") if isinstance(sonuc, dict) else None
    w_tepe = sonuc.get("tepe_mb") if isinstance(sonuc, dict) else None
    yasak_kod = kod_bekliyor or ARSIV.kod_iceriyor(w_metin)

    arsiv = None
    if arsiv_acik and not yasak_kod:
        arsiv = ARSIV.arsive_kaydet(
            ayar, veri, model_adi="whisper-turbo", metin=w_metin,
            sn=w_sn, tepe_mb=w_tepe, cikis=0,
            ses_obj=ses_obj, mid=mid, tarih=tarih, sure_sn=w_sure,
            ses_turu=ses_turu, kod_bekliyor=kod_bekliyor,
            uyari_yaz=uyari_yaz, gunluk=gunluk,
        )
    if golge_cfg is not None and not yasak_kod:
        (kuyruk or _KUYRUK).ekle(
            golge_cfg, veri, arsiv=arsiv,
            uzanti=ARSIV._uzanti(ses_obj, ses_turu),
            gecici_kok=gecici_kok, calistir=calistir, systemd_var=systemd_var, gunluk=gunluk,
        )
    return sonuc
