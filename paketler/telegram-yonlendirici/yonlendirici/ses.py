"""Sesli mesaj desteği (yalnız stdlib): gelen STT işçisi ve giden yerel TTS + OGG/Opus dönüşümü."""

from __future__ import annotations

import http.client
import json
import os
import re
import selectors
import shutil
import signal
import subprocess
import tempfile
import threading
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from . import ayar as A

STT_ISCI = Path(__file__).resolve().with_name("stt_isci.py")
VARSAYILAN_STT_MODEL = "mobiuslabsgmbh/faster-whisper-large-v3-turbo"
VARSAYILAN_TTS_URL = "http://127.0.0.1:8890/v1/audio/speech"
VARSAYILAN_FFMPEG = "/usr/bin/ffmpeg"
TTS_AZAMI_WAV_BAYT = 30 * 1024 * 1024  # 30 MB güvenlik sınırı
_STT_CIKTI_SINIRI = 512 * 1024


class SesHatasi(Exception):
    """STT veya TTS işlemi başarısız oldu."""


class _YonlendirmeYok(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


_YEREL_ACICI = urllib.request.build_opener(_YonlendirmeYok)


def gecici_dizin_hazirla(durum_dizini: Path) -> Path:
    """Botun durum dizini altında yalnız sahibe açık (0700) geçici ses klasörü döndürür (/tmp kullanılmaz)."""
    d = Path(durum_dizini) / "ses_tmp"
    d.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(d, 0o700)
    except OSError:
        pass
    return d


def stt_komutu(dosya: str | Path, ayar: dict, systemd_var: bool | None = None) -> list[str]:
    """STT işçisini çalıştıracak komut dizisini oluşturur.

    Bot servisinin MemoryMax=300M sınırı olduğundan, `stt_systemd_run` açık ve `systemd-run` varsa işçi
    4G bellek sınırlı kendi transient systemd biriminde çalıştırılır.
    """
    py = os.path.expanduser(str(ayar.get("stt_python") or A.VARSAYILAN["stt_python"]))
    cmd = [py, "-I", str(STT_ISCI), str(dosya)]  # -I: betik klasöründeki modüller kütüphaneleri gölgelemesin
    model = ayar.get("stt_model")
    if model and model != VARSAYILAN_STT_MODEL:
        cmd += ["--model", str(model)]
    ffmpeg = ayar.get("ffmpeg")
    if ffmpeg and ffmpeg != VARSAYILAN_FFMPEG:
        cmd += ["--ffmpeg", str(ffmpeg)]
    if systemd_var is None:
        systemd_var = bool(shutil.which("systemd-run"))
    if ayar.get("stt_systemd_run", True) and systemd_var:
        return [
            "systemd-run", "--user", "--quiet", "--wait", "--pipe", "--collect",
            "-p", "MemoryMax=4G", *cmd,
        ]
    return cmd


def _surec_durdur(p: subprocess.Popen) -> None:
    """Önce SIGTERM (systemd-run transient birimi temizce kapatsın), sonra gerekirse süreç grubuna SIGKILL."""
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
        p.wait(timeout=5)
    except subprocess.TimeoutExpired:
        pass


def _alt_surec_calistir(cmd: list[str], sure: float,
                        dur_istegi: threading.Event | None = None) -> tuple[int, str, str]:
    """Alt süreci süre sınırı ve dur_istegi ile çalıştırır; zaman aşımında öldürür."""
    try:
        p = subprocess.Popen(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            start_new_session=True,
        )
    except OSError as e:
        raise SesHatasi(f"işçi başlatılamadı ({type(e).__name__})") from None

    assert p.stdout is not None and p.stderr is not None
    out_buf = bytearray()
    err_buf = bytearray()
    son = time.monotonic() + max(0.1, float(sure))
    zaman_asimi = False
    iptal = False

    try:
        with selectors.DefaultSelector() as sel:
            sel.register(p.stdout, selectors.EVENT_READ, out_buf)
            sel.register(p.stderr, selectors.EVENT_READ, err_buf)
            while sel.get_map():
                if dur_istegi is not None and dur_istegi.is_set():
                    iptal = True
                    break
                kalan = son - time.monotonic()
                if kalan <= 0:
                    zaman_asimi = True
                    break
                bekle = min(kalan, 0.25) if dur_istegi is not None else kalan
                for anahtar, _ in sel.select(timeout=bekle):
                    parca = os.read(anahtar.fd, 8192)
                    if not parca:
                        sel.unregister(anahtar.fileobj)
                    elif len(anahtar.data) < _STT_CIKTI_SINIRI:
                        anahtar.data.extend(parca[: _STT_CIKTI_SINIRI - len(anahtar.data)])
        if not zaman_asimi and not iptal:
            try:
                p.wait(timeout=max(0.0, son - time.monotonic()))
            except subprocess.TimeoutExpired:
                zaman_asimi = True
        if zaman_asimi or iptal:
            _surec_durdur(p)
    finally:
        for boru in (p.stdout, p.stderr):
            try:
                boru.close()
            except OSError:
                pass

    if iptal:
        raise SesHatasi("işlem durduruldu")
    if zaman_asimi:
        raise SesHatasi(f"zaman aşımı ({sure:g} sn)")
    return p.returncode, out_buf.decode("utf-8", errors="replace"), err_buf.decode("utf-8", errors="replace")


def _json_nesne_oku(cikti: str) -> dict | None:
    """İşçi stdout'undan JSON sözlüğünü okur (önünde uyarı satırı varsa son JSON satırını bulur)."""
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
                if isinstance(v, dict):
                    return v
            except ValueError:
                continue
    return None


def stt_coz(dosya: str | Path, ayar: dict, dur_istegi: threading.Event | None = None,
            calistir=None, systemd_var: bool | None = None) -> dict:
    """Ses dosyasını STT işçisine çözdürür; {"text": str, "duration": float} döner."""
    cmd = stt_komutu(dosya, ayar, systemd_var=systemd_var)
    sure = float(ayar.get("stt_azami_sn", 300))
    kos = calistir or _alt_surec_calistir
    rc, out, err = kos(cmd, sure, dur_istegi)
    if rc != 0:
        neden = next((s.strip() for s in reversed((err or "").splitlines()) if s.strip()), "")
        detay = f": {neden[:120]}" if neden else ""
        raise SesHatasi(f"çıkış kodu {rc}{detay}")
    veri = _json_nesne_oku(out)
    if veri is None or not isinstance(veri.get("text"), str):
        raise SesHatasi("beklenmeyen STT çıktısı")
    try:
        ses_suresi = float(veri.get("duration") or 0.0)
    except (TypeError, ValueError):
        ses_suresi = 0.0
    return {"text": veri["text"].strip(), "duration": ses_suresi}


# ------------------------------------------------------------------ TTS metin temizleme
_MD_BAGLANTI_RE = re.compile(r"!?\[([^\]\n]*)\]\((?:https?|ftp)://[^)\s]+\)")
_URL_RE = re.compile(r"(?:(?:https?|ftp)://|www\.)[^\s<>()]+?(?=[.,;:!?)'\"]*(?:\s|$))", re.I)
_SATIR_ICI_KOD_RE = re.compile(r"`([^`\n]+)`")
_TABLO_AYRAC_RE = re.compile(r"^\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)*\|?$")
_YATAY_CIZGI_RE = re.compile(r"^\s*[-*_]{3,}\s*$")
_KALIN_YILDIZ_RE = re.compile(r"\*\*(.+?)\*\*")
_ITALIK_YILDIZ_RE = re.compile(r"(?<!\*)\*([^*\n]+)\*(?!\*)")
_ITALIK_ALT_RE = re.compile(r"(?<!\w)_([^_\n]+)_(?!\w)")
_USTU_CIZILI_RE = re.compile(r"~~(.+?)~~")
_CUMLE_SONU_RE = re.compile(r"[.!?]+(?=\s|$)")


def _emoji_ve_sembol_temizle(s: str) -> str:
    """Emoji ve görsel sembolleri (Unicode So + varyasyon seçiciler) temizler; Türkçe harf ve noktalamayı korur."""
    parcalar = []
    for c in s:
        if c in ("\ufe0f", "\ufe0e", "\u200d", "\u20e3"):
            continue
        kat = unicodedata.category(c)
        if kat == "So":
            parcalar.append(" ")
            continue
        parcalar.append(c)
    return "".join(parcalar)


def tts_metin_temizle(metin: str, azami: int = 1500) -> str:
    """Oturum yanıtını TTS için okunur düz Türkçe metne sadeleştirir.

    - Çitli kod bloklarını (```...``` ve sondaki bash bloğu dahil) tamamen düşürür.
    - URL'leri, Markdown işaretlerini, yatay çizgileri ve yalnız emoji/sembol içeren satırları çıkarır.
    - `azami` karakter sınırında mümkünse cümle sonundan keser.
    """
    if not metin:
        return ""
    satirlar: list[str] = []
    acik_cit = 0
    for ham in metin.split("\n"):
        s = ham.rstrip()
        cit = s.strip(" \t")
        if cit.startswith("```"):
            boy = len(cit) - len(cit.lstrip("`"))
            kalan = cit[boy:].strip(" \t")
            if acik_cit == 0:
                acik_cit = boy
                continue
            if not kalan and boy >= acik_cit:
                acik_cit = 0
                continue
        if acik_cit > 0:
            continue
        if _TABLO_AYRAC_RE.match(cit) or _YATAY_CIZGI_RE.match(cit):
            continue
        # Başlık, alıntı, madde işareti
        s = re.sub(r"^\s*#{1,6}\s+", "", s)
        s = re.sub(r"^\s*>\s*", "", s)
        s = re.sub(r"^\s*[-*+•]\s+", "", s)
        # Tablo satırı: hücreleri virgülle birleştir
        if cit.startswith("|"):
            s = ", ".join(h.strip() for h in cit.strip("|").split("|") if h.strip())
        # Bağlantılar ve URL'ler
        s = _MD_BAGLANTI_RE.sub(r"\1", s)
        s = _URL_RE.sub("", s)
        # Satır içi kod ve vurgular
        s = _SATIR_ICI_KOD_RE.sub(r"\1", s)
        s = _KALIN_YILDIZ_RE.sub(r"\1", s)
        s = _ITALIK_YILDIZ_RE.sub(r"\1", s)
        s = _ITALIK_ALT_RE.sub(r"\1", s)
        s = _USTU_CIZILI_RE.sub(r"\1", s)
        # Kalan saf Markdown işaretleri ve emojiler
        s = re.sub(r"[`*~]+", "", s)
        s = re.sub(r"(?<!\w)#+(?!\w)", "", s)
        s = _emoji_ve_sembol_temizle(s)
        s = re.sub(r"\(\s*\)", "", s)
        s = re.sub(r"[ \t]+", " ", s).strip()
        if not any(ch.isalnum() for ch in s):
            continue
        satirlar.append(s)

    temiz = "\n".join(satirlar).strip()
    if not temiz:
        return ""
    if azami > 0 and len(temiz) > azami:
        parca = temiz[:azami]
        eslesmeler = list(_CUMLE_SONU_RE.finditer(parca))
        if eslesmeler and eslesmeler[-1].end() >= azami // 3:
            temiz = parca[: eslesmeler[-1].end()].strip()
        else:
            kes = parca.rfind("\n")
            if kes < azami // 3:
                kes = parca.rfind(" ")
            temiz = (parca[:kes] if kes >= azami // 3 else parca).strip()
    return temiz


# ------------------------------------------------------------------ TTS istemci + OGG/Opus
def _yerel_url_dogrula(url: str) -> None:
    u = urllib.parse.urlparse(url)
    if u.scheme not in ("http", "https") or u.hostname not in ("127.0.0.1", "localhost", "::1"):
        raise SesHatasi("TTS adresi yalnız yerel (127.0.0.1) olabilir")


def tts_wav_uret(metin: str, url: str = VARSAYILAN_TTS_URL, sure: float = 120.0, opener=None) -> bytes:
    """Yerel EMA Lightning OpenAI-uyumlu uçtan WAV ses baytları alır."""
    _yerel_url_dogrula(url)
    govde = json.dumps({"input": metin, "speed": 1.0, "response_format": "wav"}, ensure_ascii=False).encode("utf-8")
    istek = urllib.request.Request(url, data=govde, method="POST", headers={"Content-Type": "application/json"})
    ac = opener or _YEREL_ACICI.open
    try:
        with ac(istek, timeout=sure) as r:
            durum = getattr(r, "status", 200)
            if durum != 200:
                raise SesHatasi(f"TTS HTTP {durum}")
            wav = r.read(TTS_AZAMI_WAV_BAYT + 1)
    except SesHatasi:
        raise
    except urllib.error.HTTPError as e:
        try:
            e.close()
        except Exception:  # noqa: BLE001
            pass
        raise SesHatasi(f"TTS HTTP {e.code}") from None
    except (urllib.error.URLError, TimeoutError, OSError, http.client.HTTPException, ValueError) as e:
        raise SesHatasi(f"TTS bağlantı hatası ({type(e).__name__})") from None
    if not wav:
        raise SesHatasi("TTS boş ses döndürdü")
    if len(wav) > TTS_AZAMI_WAV_BAYT:
        raise SesHatasi("TTS yanıtı boyut sınırını aştı")
    return wav


def wav_opus_cevir(wav: bytes, gecici_kok: Path, ffmpeg: str = VARSAYILAN_FFMPEG, sure: float = 60.0) -> bytes:
    """WAV baytlarını özel geçici dizinde ffmpeg ile mono 32k OGG/Opus'a çevirir; geçici dosyaları siler."""
    gecici_kok.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=gecici_kok, prefix="tts-") as td:
        in_wav = Path(td) / "girdi.wav"
        out_ogg = Path(td) / "cikti.ogg"
        fd = os.open(in_wav, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(wav)
        try:
            p = subprocess.run(
                [ffmpeg, "-v", "error", "-y", "-i", str(in_wav), "-ac", "1", "-c:a", "libopus", "-b:a", "32k", str(out_ogg)],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                timeout=sure,
                check=False,
            )
        except subprocess.TimeoutExpired:
            raise SesHatasi(f"ffmpeg zaman aşımı ({sure:g} sn)") from None
        except OSError as e:
            raise SesHatasi(f"ffmpeg çalıştırılamadı ({type(e).__name__})") from None
        if p.returncode != 0 or not out_ogg.is_file():
            err = (p.stderr or b"").decode("utf-8", errors="replace").strip()
            raise SesHatasi(f"ffmpeg dönüşüm hatası (çıkış {p.returncode}){': ' + err[:120] if err else ''}")
        ogg = out_ogg.read_bytes()
        if not ogg:
            raise SesHatasi("ffmpeg boş OGG üretti")
        return ogg


def tts_uret(metin: str, ayar: dict, durum_dizini: Path, opener=None, cevir=None) -> bytes | None:
    """Metni temizler, yerel TTS'ten WAV alır ve OGG/Opus baytları döner. Konuşulacak metin yoksa None."""
    azami = int(ayar.get("tts_azami_karakter", 1500))
    temiz = tts_metin_temizle(metin, azami=azami)
    if not temiz:
        return None
    url = str(ayar.get("tts_url") or VARSAYILAN_TTS_URL)
    sure = float(ayar.get("tts_azami_sn", 120))
    ffmpeg = str(ayar.get("ffmpeg") or VARSAYILAN_FFMPEG)
    wav = tts_wav_uret(temiz, url=url, sure=sure, opener=opener)
    cevirici = cevir or wav_opus_cevir
    return cevirici(wav, gecici_dizin_hazirla(durum_dizini), ffmpeg=ffmpeg, sure=min(60.0, sure))
