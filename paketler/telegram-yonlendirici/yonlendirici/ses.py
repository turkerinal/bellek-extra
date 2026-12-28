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
_MD_BAGLANTI_RE = re.compile(r"!?\[([^\]\n]*)\]\((?:https?|ftp|file|ssh)://[^)\s]+\)")
_URL_RE = re.compile(
    r"(?:(?:https?|ftp|file|ssh)://|www\.|git@[A-Za-z0-9._-]+:)[^\s<>()]+?(?=[.,;:!?)'\"]*(?:\s|$))",
    re.I,
)
_UZUN_YOL_RE = re.compile(
    r"(?<![\w.])(?:~|/)(?:[\w.+-]+/){2,}[\w.+-]*/?(?=[.,;:!?)'\"]*(?:\s|$))"
)
_PEM_BLOK_RE = re.compile(r"-----BEGIN [^-]+-----[\s\S]*?-----END [^-]+-----")
_ANAHTAR_RE = re.compile(
    r"(?:"
    r"Bearer\s+[A-Za-z0-9._~+/=-]{16,}"
    r"|ssh-(?:rsa|ed25519|ecdsa|dss)\s+[A-Za-z0-9+/=]{20,}(?:\s+\S+)?"
    r"|eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}"
    r"|github_pat_[A-Za-z0-9_]{20,}"
    r"|gh[pousr]_[A-Za-z0-9]{16,}"
    r"|sk-(?:proj-|ant-|live-|test-)?[A-Za-z0-9_-]{12,}"
    r"|pk_(?:live|test)_[A-Za-z0-9_-]{12,}"
    r"|AIza[A-Za-z0-9_-]{20,}"
    r"|AKIA[0-9A-Z]{16}"
    r"|xox[baprs]-[A-Za-z0-9-]{10,}"
    r"|(?<!\w)\d{6,12}:[A-Za-z0-9_-]{20,}(?!\w)"
    r"|(?<!\w)(?:ses|cc|agy)_[A-Za-z0-9_-]{12,}(?!\w)"
    r"|(?<!\w)[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}(?!\w)"
    r")"
)
_PARMAK_IZI_RE = re.compile(
    r"(?:"
    r"(?:SHA(?:256|512|1)|MD5):[A-Za-z0-9+/=:_-]{16,}"
    r"|(?<![\w:])(?:[0-9a-fA-F]{2}:){7,}[0-9a-fA-F]{2}(?![\w:])"
    r"|(?<!\w)(?:[0-9A-Fa-f]{4}\s+){3,}[0-9A-Fa-f]{4}(?!\w)"
    r"|(?<!\w)[0-9a-fA-F]{16,}(?!\w)"
    r")"
)
_OPAK_BELIRTEC_RE = re.compile(r"(?<![\w/.-])[A-Za-z0-9_+/-]{24,}={0,2}(?![\w/.-])")
_SATIR_ICI_KOD_RE = re.compile(r"`([^`\n]+)`")
_SATIR_ICI_KOD_AT_RE = re.compile(r"[\s/\\=(){}\[\]|;&$<>:]|--")
_TABLO_AYRAC_RE = re.compile(r"^\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)*\|?$")
_YATAY_CIZGI_RE = re.compile(r"^\s*[-*_]{3,}\s*$")
_KALIN_YILDIZ_RE = re.compile(r"\*\*(.+?)\*\*")
_ITALIK_YILDIZ_RE = re.compile(r"(?<!\*)\*([^*\n]+)\*(?!\*)")
_ITALIK_ALT_RE = re.compile(r"(?<!\w)_([^_\n]+)_(?!\w)")
_USTU_CIZILI_RE = re.compile(r"~~(.+?)~~")
_CUMLE_SONU_RE = re.compile(r"[.!?]+(?=\s|$)")

_PIN_ETIKET_S = (
    r"(?:pin(?:\s+kod\w*)?|(?:onay|dogrulama|guvenlik|giris|eslestirme|tek\s+kullanimlik|parola)\s+kod\w*|otp)"
)
_PIN_ONDE_RE = re.compile(r"(?<!\w)" + _PIN_ETIKET_S + r"[^\n\d]{0,32}(?<!\d)\d{4,12}(?!\d)")
_PIN_SONDA_RE = re.compile(r"(?<!\d)\d{4,12}(?!\d)[^\n]{0,24}(?<!\w)" + _PIN_ETIKET_S + r"(?!\w)")
_YALIN_PIN_RE = re.compile(r"^\s*\d{4,12}\s*$")


def pin_iceriyor(metin: str) -> bool:
    """Metin sesle gönderilmemesi gereken bir PIN ya da 4-12 haneli onay/doğrulama kodu içeriyor mu?"""
    if not metin or not isinstance(metin, str):
        return False
    if _YALIN_PIN_RE.match(metin):
        return True
    katli = metin.replace("\u0307", "").translate(_TR_SES_KATLA).lower()
    return bool(_PIN_ONDE_RE.search(katli) or _PIN_SONDA_RE.search(katli))


def _opak_belirtec_sil(m: re.Match) -> str:
    s = m.group(0)
    if any(c.isdigit() for c in s) and any(c.isalpha() for c in s):
        return ""
    return s


def _satir_ici_kod_temizle(m: re.Match) -> str:
    icerik = m.group(1).strip()
    if not icerik or len(icerik) >= 36:
        return ""
    if _SATIR_ICI_KOD_AT_RE.search(icerik):
        return ""
    if _ANAHTAR_RE.search(icerik) or _PARMAK_IZI_RE.search(icerik):
        return ""
    return icerik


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

    - PIN / onay kodu içeren metinleri hiç seslendirmez (boş döner).
    - Çitli kod bloklarını (```...``` ve sondaki bash bloğu dahil), PEM bloklarını ve kod/komut içeren satır içi
      kod parçalarını düşürür.
    - URL'leri, uzun dosya yollarını, anahtar/belirteçleri, parmak izlerini, Markdown işaretlerini, yatay çizgileri
      ve yalnız emoji/sembol içeren satırları çıkarır.
    - `azami` karakter sınırında mümkünse cümle sonundan keser.
    """
    if not metin or pin_iceriyor(metin):
        return ""
    metin = _PEM_BLOK_RE.sub("", metin)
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
        # Bağlantılar, URL'ler, uzun yollar, anahtarlar ve parmak izleri
        s = _MD_BAGLANTI_RE.sub(r"\1", s)
        s = _URL_RE.sub("", s)
        s = _SATIR_ICI_KOD_RE.sub(_satir_ici_kod_temizle, s)
        s = _UZUN_YOL_RE.sub("", s)
        s = _ANAHTAR_RE.sub("", s)
        s = _PARMAK_IZI_RE.sub("", s)
        s = _OPAK_BELIRTEC_RE.sub(_opak_belirtec_sil, s)
        # Vurgular
        s = _KALIN_YILDIZ_RE.sub(r"\1", s)
        s = _ITALIK_YILDIZ_RE.sub(r"\1", s)
        s = _ITALIK_ALT_RE.sub(r"\1", s)
        s = _USTU_CIZILI_RE.sub(r"\1", s)
        # Kalan saf Markdown işaretleri ve emojiler
        s = re.sub(r"[`*~]+", "", s)
        s = re.sub(r"(?<!\w)#+(?!\w)", "", s)
        s = _emoji_ve_sembol_temizle(s)
        s = re.sub(r"\(\s*\)", "", s)
        s = re.sub(r"\[\s*\]", "", s)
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


_BOT_KOD_RE = re.compile(r"(?<!\w)(?:kod(?:u|un|unu|unuz|unuzu|a|la|lar|lari)?|pin|sifre\w*|parola\w*|otp)(?!\w)")
_BOT_RAKAM_RE = re.compile(r"(?<!\w)\d(?:[ -]?\d){3,11}(?!\w)")
_BOT_YALIN_RAKAM_RE = re.compile(r"^\s*(?:secenek \d+:)?\s*\d(?:[ -]?\d){3,11}\s*\.?\s*$", re.M)
_BOT_KOMUT_RE = re.compile(
    r"^\s*[$#>]\s*\S|&&|\|\||\s\|\s|(?<!\S)--?[A-Za-z][\w-]*|(?<!\S)\.{0,2}/[\w.-]+|`[^`\n]*\s[^`\n]*`"
    r"|(?<![\w./-])(?:sudo|rm|mv|cp|chmod|chown|curl|wget|ssh|scp|rsync|cat|bash|sh|python3?|node|npx|dd|psql)\s+[\w~./$\"'-]+"
    r"|(?<![\w./-])(?:git|gh|docker|systemctl|pacman|apt|pip3?|npm|cargo|kubectl|bellek)\s+[a-z][a-z-]*\s+[\w~./-]+"
    r"|(?<![\w./-])git\s+(?:push|pull|commit|merge|rebase|reset|clean|checkout)(?!\w)")


def bot_metni(metin: str) -> str:
    """Botun kendi yazdığı iletinin seslendirilecek hâli. Kod ya da PIN olabilecek ileti hiç okunmaz, komut geçen satır
    okunmaz. Şüphede susar: ayrıntı yazılı iletide zaten vardır."""
    katli = metin.replace("\u0307", "").translate(_TR_SES_KATLA).lower()
    if (pin_iceriyor(metin) or _BOT_YALIN_RAKAM_RE.search(katli)
            or (_BOT_KOD_RE.search(katli) and _BOT_RAKAM_RE.search(katli))):
        return "Yeni bir ileti var. Ayrıntı yazılı iletide."
    cikti: list[str] = []
    cit = False
    for s in metin.split("\n"):
        isaret = s.strip().startswith("```")
        if isaret or cit or _BOT_KOMUT_RE.search(s):
            cit = cit != isaret
            s = "Komut yazılı iletide."
            if cikti and cikti[-1] == s:
                continue
        cikti.append(s)
    return "\n".join(cikti)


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


# ------------------------------------------------------------------ Yazılı mesajda sesli yanıt isteği
_TR_SES_KATLA = str.maketrans({
    "ç": "c", "ğ": "g", "ı": "i", "ö": "o", "ş": "s", "ü": "u",
    "Ç": "c", "Ğ": "g", "I": "i", "İ": "i", "Ö": "o", "Ş": "s", "Ü": "u",
})
_KOD_CIT_RE = re.compile(r"```[\s\S]*?```")
_KOD_SATIR_RE = re.compile(r"`[^`\n]+`")
_ALINTI_RE = re.compile(r'"[^"\n]+"|“[^”\n]+”|«[^»\n]+»')


def _istek_fiil_deseni(fiiller: tuple[tuple[str, str, bool, bool, bool], ...]) -> str:
    """Türkçe fiil köklerinden yalnız açık istek kiplerini (emir, -r misin, -ebilir misin, -sana, -rsan, -iver,
    -mani istiyorum) üretir. Olumsuz (-ma/-me), geçmiş (-di), yeterlik sorusu (-ebiliyor musun) ve mastar dışlanır."""
    parcalar: list[str] = []
    for kok, genis, kalin, unlu_sonu, yuvarlak in fiiller:
        y = "y" if unlu_sonu else ""
        cogul = ("un(?:uz)?" if yuvarlak else "in(?:iz)?")
        soru = "musun(?:uz)?" if (genis.startswith("u") or (genis == "r" and kok.endswith("u"))) else "misin(?:iz)?"
        sart = "san(?:iz)?" if kalin else "sen(?:iz)?"
        sana = "sana|saniza" if kalin else "sene|senize"
        yabil = f"{y}abilir" if kalin else f"{y}ebilir"
        u_ek = "u" if yuvarlak else "i"
        iver = f"(?:ver|{y}{u_ek}ver)" if (unlu_sonu and yuvarlak) else f"{y}{u_ek}ver"
        iver += r"(?:in(?:iz)?|ir\s*misin(?:iz)?)?"
        mani = "mani" if kalin else "meni"
        parcalar.append(
            f"{kok}(?:"
            f"{y}{cogul}"
            f"|{sana}"
            f"|{genis}(?:\\s*{soru}|{sart})"
            f"|{yabil}(?:\\s*misin(?:iz)?|sen(?:iz)?)"
            f"|{iver}"
            f"|{mani}\\s+(?:istiyorum|isterim|rica\\s+ed(?:erim|iyorum))"
            f")?"
        )
    return "(?:" + "|".join(parcalar) + ")"


# (kök, geniş zaman eki, kalın ünlü mü, ünlüyle mi biter, yuvarlak ünlü mü)
_KONUSMA_FIILLERI = (
    ("ozetle", "r", False, True, False),
    ("anlat", "ir", True, False, False),
    ("oku", "r", True, True, True),
    ("acikla", "r", True, True, False),
    ("yanitla", "r", True, True, False),
    ("cevapla", "r", True, True, False),
    ("soyle", "r", False, True, False),
    ("aktar", "ir", True, False, False),
    ("bildir", "ir", False, False, False),
    ("gonder", "ir", False, False, False),
    ("yolla", "r", True, True, False),
    ("at", "ar", True, False, False),
    ("ilet", "ir", False, False, False),
    ("ver", "ir", False, False, False),
    ("don", "er", False, False, True),
    ("konus", "ur", True, False, True),
    ("raporla", "r", True, True, False),
)
_TESLIM_FIILLERI = (
    ("at", "ar", True, False, False),
    ("gonder", "ir", False, False, False),
    ("yolla", "r", True, True, False),
    ("ver", "ir", False, False, False),
    ("ilet", "ir", False, False, False),
    ("cikar", "ir", True, False, False),
    ("hazirla", "r", True, True, False),
    ("gec", "er", False, False, False),
)
_YAP_FIILLERI = (
    ("yap", "ar", True, False, False),
)
_SES_TESLIM_FIILLERI = (
    ("at", "ar", True, False, False),
    ("gonder", "ir", False, False, False),
    ("yolla", "r", True, True, False),
)
_SESLENDIR_FIILLERI = (
    ("seslendir", "ir", False, False, False),
)

_KONUSMA_RE_S = _istek_fiil_deseni(_KONUSMA_FIILLERI)
_TESLIM_RE_S = _istek_fiil_deseni(_TESLIM_FIILLERI)
_YAP_RE_S = _istek_fiil_deseni(_YAP_FIILLERI)
_SES_TESLIM_RE_S = _istek_fiil_deseni(_SES_TESLIM_FIILLERI)
_SESLENDIR_RE_S = _istek_fiil_deseni(_SESLENDIR_FIILLERI)

# Yalnız güvenli zarf/zamir dolguları `sesli` ile fiil arasına girebilir: "sesli mesaj akışını anlat" gibi
# sistem/konu tamlamaları bu listede olmadığı için yanlış tetiklemez.
_DOLGU_S = (
    r"(?:de|da|bana|bize|bunu|sunu|onu|bunlari|sunlari|hepsini|tamamini|"
    r"kisaca|kisa|hizlica|hizli|detayli|ayrintili|hemen|simdi|tekrar|yeniden|"
    r"biraz|sadece|yalniz|yalnizca|lutfen|bi|bir|iki|uc|cumleyle|cumlede|"
    r"buraya|buradan|ozetleyip|anlatip|okuyup|aciklayip|soyleyip|hazirlayip)"
)
_OLUMSUZ_DOLGU_S = (
    r"(?:olarak|(?:bir\s+)?sekilde|bicimde|halde|de|da|bana|bize|bunu|sunu|"
    r"lutfen|hic|sakin|artik|simdi|tekrar|yeniden|kisa|kisaca|bu\s+sefer|buraya)"
)
_BICIM_S = (
    r"(?:sesli(?:\s+(?:olarak|(?:bir\s+)?sekilde|bicimde|halde|mesajla|"
    r"(?:mesaj|yanit|cevap)\s+olarak))?|"
    r"ses\s+(?:olarak|kaydiyla|mesajiyla|(?:kaydi|mesaji)\s+olarak)|sesle)"
)
_AD_S = (
    r"(?:sesli\s+(?:(?:bir|bi|kisa|kisaca|hizli|detayli|ayrintili|de|da|bana|bize)\s+){0,3}"
    r"(?:ozet(?:i|ini)?|yanit(?:i|ini)?|cevap|cevab(?:i|ini)|mesaj|kayit|kayd(?:i|ini)|"
    r"anlatim(?:i|ini)?|aciklama(?:si|sini)?|bilgi(?:si|sini)?|bilgilendirme|donus|rapor(?:u|unu)?)|"
    r"ses\s+(?:(?:bir|bi|kisa|hizli|de|da|bana|bize)\s+){0,2}"
    r"(?:kayd(?:i|ini)|kayit|mesaj(?:i|ini)?|yanit(?:i|ini)?|ozet(?:i|ini)?))"
)
_YAP_AD_S = (
    r"sesli\s+(?:(?:bir|bi|kisa|kisaca|hizli|detayli|ayrintili|de|da|bana|bize)\s+){0,3}"
    r"(?:ozet|aciklama|donus|bilgilendirme|anlatim)"
)
_META_SONRASI_S = (
    r"(?!\s+(?:degil|deyince|dedigimde|dersem|yazinca|yazdigimda|yazarsam|"
    r"isteyince|istedigimde|istersem|gibi|ifade\w*|kelime\w*|komut\w*)\b)"
)
_ISTEK_HAL_S = (
    r"(?:istiyorum|isterim|alabilir\s*miyim|alayim|olur\s*mu|lutfen|"
    r"rica\s+ed(?:erim|iyorum)|gelsin(?!\s*mi\b)|olsun(?!\s*mu\b)|"
    r"lazim(?!\s*mi\b)|gerek(?:iyor)?(?!\s*m[iu]\b))"
)

# Olumsuz / vazgeçme kalıpları önce kontrol edilir (fail-closed).
# Not: `aciklama` aynı zamanda isimdir ("sesli açıklama yap"), bu yüzden yalın olumsuz fiil listesinde yoktur;
# tek başına "sesli açıklama" zaten pozitif kalıplarla eşleşmez, "sesli açıklama yapma/istemiyorum" ise yakalanır.
_OLUMSUZ_FIIL_S = (
    r"(?:yaz|at|gonder|yolla|ver|ozetle|anlat|oku|yanitla|cevapla|soyle|"
    r"aktar|bildir|ilet|don|yap|cikar|hazirla|konus|seslendir|gec|raporla)"
    r"(?:ma|me)(?:yin(?:iz)?|s[ae]n(?:iz)?|n[ae]\s+gerek|ye\s+gerek|sin)?"
)
_SESLI_OLUMSUZ_RE = re.compile(
    r"(?<!\w)(?:"
    + _AD_S + r"|" + _BICIM_S + r"|ses)"
    r"(?:\s+" + _OLUMSUZ_DOLGU_S + r"){0,3}\s+"
    r"(?:istem(?:iyorum|em|ez|iyoruz|eyiz|e|eyin(?:iz)?)|"
    r"olmasin|olmasa(?:\s+da\s+olur)?|gelmesin|degil|"
    r"gerek(?:miyor|mez|siz|\s+yok)|lazim\s+degil|"
    r"kapali\s+kalsin|kapat(?!ma\b)\w*|" + _OLUMSUZ_FIIL_S + r")(?!\w)"
)

_SESLI_POZITIF_RELER = (
    # 1) "sesli özetle", "sesli olarak anlatır mısın", "sesle oku", "sesli mesajla özetle"
    re.compile(
        r"(?<!\w)" + _BICIM_S + r"(?:\s+" + _DOLGU_S + r"){0,4}\s+"
        + _KONUSMA_RE_S + r"(?!\w)" + _META_SONRASI_S
    ),
    # 2) "sesli özet ver", "sesli yanıt istiyorum", "ses kaydı gönderir misin", "sesli özet geç"
    re.compile(
        r"(?<!\w)" + _AD_S + r"(?:\s+" + _DOLGU_S + r"){0,3}\s+"
        r"(?:" + _TESLIM_RE_S + r"|" + _ISTEK_HAL_S + r")(?!\w)" + _META_SONRASI_S
    ),
    # 2b) "sesli özet yap", "sesli açıklama yap", "sesli dönüş yapar mısın"
    re.compile(
        r"(?<!\w)" + _YAP_AD_S + r"(?:\s+" + _DOLGU_S + r"){0,3}\s+"
        + _YAP_RE_S + r"(?!\w)" + _META_SONRASI_S
    ),
    # 3) "yanıt sesli olsun", "sesli gelsin", "cevabı sesli istiyorum", "sesli alabilir miyim", "sesli lütfen"
    re.compile(
        r"(?<!\w)" + _BICIM_S + r"(?:\s+(?:de|da|bana|bize|hemen|simdi|buraya)){0,2}\s+"
        r"(?:" + _ISTEK_HAL_S + r"|gonderilsin|atilsin|yollansin|verilsin)(?!\w)" + _META_SONRASI_S
    ),
    # 4) "ses at", "bana bir ses atar mısın", "ses de gönder", "ses yollar mısın"
    re.compile(
        r"(?<!\w)ses(?:\s+(?:de|da|bana|bize|hemen|simdi|lutfen|tekrar|yeniden|buraya)){0,2}\s+"
        + _SES_TESLIM_RE_S + r"(?!\w)" + _META_SONRASI_S
    ),
    # 5) Fiil önde: "özetle sesli", "bugünü anlat, sesli olarak", "oku bunu sesli"
    re.compile(
        r"(?<!\w)" + _KONUSMA_RE_S + r"(?:[,\s]+(?:bunu|sunu|onu|bana|bize|de|da|ama|kisa|kisaca)){0,3}"
        r"[,\s]+sesli(?:\s+(?:olarak|(?:bir\s+)?sekilde|bicimde|halde|lutfen))?(?=[.!?\s]*$)"
    ),
    # 6) Karşıt kısa ifade: "yazıyla değil, sesli"
    re.compile(r"(?<!\w)(?:yazili|yaziyla|metin\w*)\s+degil\s*,?\s*sesli(?:\s+olarak)?(?=[.!\s]*$)"),
    # 7) Kısa başlık biçiminde yalın istek (soru işareti olmadan): "sesli özet", "günün sesli özeti", "sesli yanıt"
    re.compile(
        r"^\s*(?:(?:bana|bize|bir|bi|kisa|kisaca|hizli|bugunun|gunun|bunun|sunun|onun|"
        r"durumun|sonucun|raporun|islerin|hepsinin|de|da|lutfen|ama)\s+)*"
        r"(?:sesli\s+(?:ozet|ozeti|yanit|cevap|mesaj|anlatim|bilgi|kayit|olarak|lutfen)|"
        r"ses\s+(?:kaydi|mesaji|ozeti))(?:\s+lutfen)?[.!\s]*$"
    ),
)

_SESLENDIR_DOSYA_RE = re.compile(r"(?<!\w)(?:video\w*|senaryo\w*|mp3|wav|ogg|dosya\w*|kaydet\w*|slayt\w*|sunum\w*)(?!\w)")
_SESLENDIR_POZITIF_RE = re.compile(
    r"(?<!\w)(?:yanit\w*|cevap\w*|cevab\w*|ozet\w*|durum\w*|sonuc\w*|rapor\w*|bunu|sunu|onu|bana|bize)\s+"
    r"(?:(?:de|da|kisaca|hemen|lutfen|tekrar|yeniden)\s+){0,2}"
    + _SESLENDIR_RE_S + r"(?!\w)" + _META_SONRASI_S
)


def _ses_metni_hazirla(metin: str) -> str:
    temiz = _KOD_CIT_RE.sub(" ", metin)
    temiz = _KOD_SATIR_RE.sub(" ", temiz)
    temiz = _ALINTI_RE.sub(" ", temiz)
    return temiz.replace("\u0307", "").translate(_TR_SES_KATLA).lower()


def sesli_yanit_istegi(metin: str) -> bool:
    """Yazılı kullanıcı mesajında bu turun yanıtının sesli de gönderilmesi açıkça isteniyor mu?

    - Türkçe çekimleri ve doğal söyleyişleri kapsar ("sesli özetle", "sesli olarak anlatır mısın", "sesli oku",
      "ses at", "ses kaydı gönder", "yanıt sesli olsun", "özeti seslendir" vb.).
    - Olumsuz/vazgeçme ("sesli istemiyorum", "sesli yazma", "ses atma", "sesli değil") ve ses sistemi/özelliği
      hakkındaki soruları, kod/alıntı içi geçişleri ve yeterlik sorularını ("ses atabiliyor musun?") reddeder.
    """
    if not metin or not isinstance(metin, str):
        return False
    katli = _ses_metni_hazirla(metin)
    if "ses" not in katli:
        return False
    if _SESLI_OLUMSUZ_RE.search(katli):
        return False
    if any(r.search(katli) for r in _SESLI_POZITIF_RELER):
        return True
    if not _SESLENDIR_DOSYA_RE.search(katli) and _SESLENDIR_POZITIF_RE.search(katli):
        return True
    return False


def sesli_yanit_reddi(metin: str) -> bool:
    """Kullanıcı bu turda sesli yanıt istemediğini açıkça söyledi mi ("bu sefer sesli istemiyorum", "sesli yazma")?"""
    if not metin or not isinstance(metin, str):
        return False
    katli = _ses_metni_hazirla(metin)
    if "ses" not in katli:
        return False
    return bool(_SESLI_OLUMSUZ_RE.search(katli))


# ------------------------------------------------------------------ Kalıcı sesli yanıt modu (doğal dil)
_KALICI_META_SONRASI_S = (
    r"(?!\s+(?:degil|diyene|deyinceye|demeden|deyince|dedigimde|dersem|yazana|yazinca|yazdigimda|yazarsam|"
    r"isteyince|istedigimde|istersem|gibi|ifade\w*|kelime\w*|komut\w*|kadar)\b)"
)
_DIYENE_KADAR_RE = re.compile(
    r"(?<!\w)(?:ben\s+)?[^\n.,;!?]{0,60}?\b(?:kes|kapat|durdur|birak|dur|yeter|istemiyorum|verme|gonderme)\s+"
    r"(?:diyene|deyinceye)\s+kadar\b"
)
_KALICI_IPUCU_RE = re.compile(
    r"(?<!\w)(?:"
    r"her\s+(?:seferinde|yanit\w*|cevap\w*|cevab\w*|mesaj\w*|turda|defasinda)"
    r"|bundan\s+sonra"
    r"|surekli|kalici(?:\s+olarak)?|daima|devamli|hep"
    r"|otomatik(?:\s+olarak)?"
    r"|(?:diyene|deyinceye|soyleyene)\s+kadar"
    r")(?!\w)"
)
_KALICI_AC_FIIL_S = _istek_fiil_deseni((
    ("ac", "ar", True, False, False),
    ("baslat", "ir", True, False, False),
    ("etkinlestir", "ir", False, False, False),
))
_KALICI_KAPAT_FIIL_S = _istek_fiil_deseni((
    ("kes", "er", False, False, False),
    ("kapat", "ir", True, False, False),
    ("durdur", "ur", True, False, True),
    ("birak", "ir", True, False, False),
))

_KALICI_AC_RELER = (
    # "kalıcı sesli yanıtı aç", "sesli yanıt modunu aç", "sesli modu aç", "sesli yanıtı aç"
    re.compile(
        r"(?<!\w)(?:(?:kalici|surekli|otomatik)\s+)?sesli(?:\s+(?:yanit\w*|cevap\w*|cevab\w*|mod\w*))+"
        r"(?:\s+(?:de|da|bana|simdi|hemen|lutfen)){0,2}\s+"
        r"(?:" + _KALICI_AC_FIIL_S + r"|acik\s+(?:olsun|kalsin)(?!\s*m[iu]\b))(?!\w)" + _KALICI_META_SONRASI_S
    ),
    # "kalıcı sesli yanıt olsun/gelsin/istiyorum"
    re.compile(
        r"(?<!\w)(?:kalici|surekli|otomatik)\s+sesli(?:\s+(?:yanit\w*|cevap\w*|mesaj\w*|mod\w*))?"
        r"(?:\s+(?:de|da|bana|simdi|hemen|lutfen)){0,2}\s+"
        r"(?:" + _ISTEK_HAL_S + r"|" + _KALICI_AC_FIIL_S + r")(?!\w)" + _KALICI_META_SONRASI_S
    ),
)

_KALICI_KAPAT_RELER = (
    # "sesli yanıt vermeyi kes/bırak/durdur", "ses kaydı göndermeyi kes/bırak/durdur", "ses göndermeyi kes"
    re.compile(
        r"(?<!\w)(?:(?:kalici|surekli|otomatik)\s+)?"
        r"(?:sesli(?:\s+(?:yanit|cevap|mesaj|olarak))?|ses(?:\s+(?:kaydi|mesaji|yaniti))?)"
        r"(?:\s+(?:de|da|bana|artik|simdi|lutfen)){0,2}\s+"
        r"(?:vermeyi|gondermeyi|yollamayi|atmayi|okumayi|konusmayi|iletmeyi)\s+"
        + _KALICI_KAPAT_FIIL_S + r"(?!\w)" + _KALICI_META_SONRASI_S
    ),
    # "sesli yanıtı kapat/kes/durdur", "sesli modu kapat", "kalıcı sesli yanıtı kapat"
    re.compile(
        r"(?<!\w)(?:(?:kalici|surekli|otomatik)\s+)?sesli(?:\s+(?:yanit\w*|cevap\w*|cevab\w*|mod\w*))+"
        r"(?:\s+(?:de|da|artik|simdi|hemen|lutfen)){0,2}\s+"
        r"(?:" + _KALICI_KAPAT_FIIL_S + r"|kapali\s+(?:olsun|kalsin)(?!\s*m[iu]\b))(?!\w)" + _KALICI_META_SONRASI_S
    ),
    # "artık sesli yanıt verme", "bundan sonra ses gönderme", "artık sesli istemiyorum", "bundan sonra sesli olmasın"
    re.compile(
        r"(?<!\w)(?:artik|bundan\s+sonra)\s+(?:[^\n.,;!?]{0,30}?\s+)?"
        r"(?:sesli(?:\s+(?:yanit\w*|cevap\w*|mesaj\w*|olarak))?|ses(?:\s+(?:kayd\w*|mesaj\w*|yanit\w*))?)"
        r"(?:\s+" + _OLUMSUZ_DOLGU_S + r"){0,3}\s+"
        r"(?:istem(?:iyorum|em|ez|iyoruz|eyiz|e|eyin(?:iz)?)|"
        r"olmasin|gelmesin|gerek(?:miyor|mez|\s+yok)|" + _OLUMSUZ_FIIL_S + r")(?!\w)" + _KALICI_META_SONRASI_S
    ),
    # "sesli yanıt artık olmasın / gelmesin / verme"
    re.compile(
        r"(?<!\w)(?:sesli(?:\s+(?:yanit\w*|cevap\w*|mesaj\w*|olarak))?|ses(?:\s+(?:kayd\w*|mesaj\w*))?)\s+"
        r"(?:artik|bundan\s+sonra)(?:\s+" + _OLUMSUZ_DOLGU_S + r"){0,2}\s+"
        r"(?:istem(?:iyorum|em|ez|iyoruz|eyiz|e|eyin(?:iz)?)|"
        r"olmasin|gelmesin|gerek(?:miyor|mez|\s+yok)|" + _OLUMSUZ_FIIL_S + r")(?!\w)" + _KALICI_META_SONRASI_S
    ),
)

_KALICI_AC_SES_RE = re.compile(
    r"(?<!\w)(?:"
    + _AD_S + r"(?:\s+" + _DOLGU_S + r"){0,3}\s+(?:" + _TESLIM_RE_S + r"|" + _ISTEK_HAL_S + r")"
    + r"|" + _BICIM_S + r"(?:\s+" + _DOLGU_S + r"){0,4}\s+(?:" + _KONUSMA_RE_S + r"|" + _ISTEK_HAL_S + r"|gonderilsin|atilsin|yollansin|verilsin)"
    + r"|ses(?:\s+(?:de|da|bana|bize|hemen|simdi|lutfen|tekrar|yeniden|buraya)){0,2}\s+" + _SES_TESLIM_RE_S
    + r")(?!\w)" + _KALICI_META_SONRASI_S
)


def kalici_sesli_mod_istegi(metin: str) -> str | None:
    """Doğal dilde kalıcı sesli yanıt modunu açma ('ac') ya da kapatma ('kapat') isteği var mı?

    Tek seferlik istekler ("sesli özetle", "bu sefer sesli istemiyorum") ve meta sorular
    ("sesli yanıt vermeyi kes deyince ne olur?", "kalıcı sesli yanıt nasıl açılır?") için None döner.
    """
    if not metin or not isinstance(metin, str):
        return None
    katli = _ses_metni_hazirla(metin)
    if "ses" not in katli:
        return None
    # "ben sesli yanıt vermeyi kes diyene kadar ..." içindeki koşul yan cümlesini kapatma sayma
    kosulsuz = _DIYENE_KADAR_RE.sub(" ", katli)
    if any(r.search(kosulsuz) for r in _KALICI_KAPAT_RELER):
        return "kapat"
    if any(r.search(kosulsuz) for r in _KALICI_AC_RELER):
        return "ac"
    if _KALICI_IPUCU_RE.search(katli) and not _SESLI_OLUMSUZ_RE.search(kosulsuz):
        if _KALICI_AC_SES_RE.search(kosulsuz):
            return "ac"
    return None


_KIBAR_SORU_SONU_RE = re.compile(r"(?:m[iu]s[iu]n(?:uz)?|olur\s*mu)\s*\?\s*$")
_SAF_EK_KUYRUK_RE = re.compile(
    r"^\s*(?:lutfen|tesekkur\w*|sag\s*ol\w*|tamam|ok|olur\s*mu|sevinirim|rica\s+ed\w*|simdi|hemen)\s*[.!?]*\s*$"
)


def sadece_kalici_ses_komutu_mu(metin: str) -> bool:
    """Mesaj yalnız kalıcı sesli modu açıp kapatma isteğinden mi oluşuyor (başka iş/soru yok)?"""
    if not metin or not isinstance(metin, str):
        return False
    satirlar = [s.strip() for s in metin.splitlines() if s.strip()]
    if len(satirlar) != 1:
        return False
    katli = _ses_metni_hazirla(satirlar[0]).strip()
    if "?" in katli and not _KIBAR_SORU_SONU_RE.search(katli):
        return False
    # Başka bir cümle ya da ek istek ("... kes, bugünkü işleri listele", "... aç ve duruma bak") varsa asistana da gitsin.
    for ayrac in (r"[.;!]\s+", r",\s+", r"\s+(?:ve|bir\s+de|ayrica|simdi\s+de)\s+"):
        parcalar = re.split(ayrac, katli)
        if len(parcalar) > 1:
            for p in parcalar[1:]:
                p = p.strip()
                if not p or _SAF_EK_KUYRUK_RE.match(p):
                    continue
                if "ses" not in p:
                    return False
    return True
