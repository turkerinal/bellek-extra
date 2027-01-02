"""EMA Lightning (Türkçe TTS) için OpenAI uyumlu yerel sunucu: POST /v1/audio/speech (S-84, S-104).

`ses kur` bu dosyayı ses sanal ortamının yanına kopyalar ve ORADAKİ Python ile çalıştırır
(torch/ema_lightning yalnız o ortamdadır; bellek çekirdeği bunları içe aktarmaz). Yalnız 127.0.0.1 dinler.
İstek: {"input": metin, "speed": 0.25-4, "response_format": "mp3"|"wav"}; model ve ses alanları yok sayılır
(tek ses). OpenChamber "Özel (OpenAI uyumlu)" sağlayıcısı bu biçimi gönderir.

Bellek (S-104): torch + model ~0,35 GB RAM tutar. Bu yüzden sunucu süreci hafif kalır; sesi ayrı bir
`--worker` süreci üretir. Model ilk ses isteğinde yüklenir (çalışan süreç açar); son istekten sonra
`--idle-minutes` (varsayılan 120 dk) boyunca istek gelmezse çalışan süreç kapatılır ve RAM geri verilir.
Sonraki ilk istek çalışanı yeniden açar, yanıtlar ve iki saatlik süre baştan başlar. Sağlık/model uçları
modeli YÜKLEMEZ.
"""
from __future__ import annotations

import argparse
import gc
import hmac
import io
import json
import os
import re
import struct
import subprocess
import sys
import tempfile
import threading
import time
from email.message import Message
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

MODEL_ID = "ema-lightning"
VOICE = "ema"
MAX_CHARS = 5000
MAX_BODY = 64 * 1024
STT_MODEL_ID = "tinyasr"
STT_AZAMI_GOVDE = 26 * 1024 * 1024
STT_OKUMA_SN = 60
M_MMAP_THRESHOLD = -3
STT_ZAMAN_ASIMI_SN = 600
KONUSMA_YOLLARI = ("/v1/audio/speech", "/audio/speech")
STT_YOLLARI = ("/v1/audio/transcriptions", "/audio/transcriptions")
LOOPBACK = frozenset({"127.0.0.1", "localhost", "::1"})
# Isteğe bağlı Bearer belirteci (G-04): `BELLEK_SES_TOKEN` ya da `--token-file` ile verilirse POST için zorunlu olur.
# Varsayılan boştur: OpenChamber'ın "Özel (OpenAI uyumlu)" alanı belirteç taşıyacak biçimde ölçülmedi, kurulu akış bozulmaz;
# varsayılan koruma Host/Origin denetimidir (tarayıcıdan gelen DNS-yeniden-bağlama / çapraz site istekleri).
TOKEN = ""
IDLE_SECONDS = 120 * 60  # son kullanımdan sonra model çalışanının yaşama süresi
IDLE_TICK = 60           # boşta denetiminin uyanma aralığı (sn)
WORKER_CMD = None        # testler sahte bir çalışan komutu verir; None = bu dosya --worker

_stt_kilidi = threading.Lock()
_worker = None
_lock = threading.RLock()  # çalışan yaşamı + sentez: model, istek sürerken kapatılmaz
_last_used = 0.0
_idle_s = IDLE_SECONDS
_idle_stop = threading.Event()

# --- Telaffuz katmanı (S-123): metin EMA'nın normalizer-tr ön yüzüne girmeden önce düzeltilir. -----------------
# normalizer-tr'nin kendisine dokunulmaz (pip ile kurulur, güncellemede ezilir); genel hatalar o projeye bildirilir.
# Varsayılan sözlük bellek'le gelir; kişisel sözlük cihazdadır ve değiştiğinde yeniden başlatmadan okunur:
#   ~/.config/bellek/ses-sozluk.json  →  {"kelimeler": {"OpenChamber": "opın çeymbır", "GPU": "ci pi yu"}}
# Anahtar BÜYÜK harfli bir kısaltmaysa yalnız aynı yazım eşleşir (GPU); değilse büyük/küçük harf fark etmez
# (OpenChamber, openchamber). Kesme işaretli ek korunur: GPU'yu → ci pi yu'yu. Kişisel kayıt varsayılanı ezer;
# bir varsayılanı kapatmak için kelimeyi kendisine eşleyin ("GPU": "GPU").
VARSAYILAN_SOZLUK = {
    "MB": "megabayt",
    "KB": "kilobayt",
    "TB": "terabayt",
    "GPU": "ci pi yu",
    "CPU": "si pi yu",
    "GitHub": "githab",
    "Wi-Fi": "vayfay",
    "WiFi": "vayfay",
}

_sozluk_onbellek: tuple = (None, None, None)  # (yol, mtime, sözlük)


def sozluk_yolu() -> str:
    base = os.environ.get("XDG_CONFIG_HOME", "")
    if not (base and os.path.isabs(base)):
        base = os.path.join(os.path.expanduser("~"), ".config")
    return os.path.join(base, "bellek", "ses-sozluk.json")


def kisisel_sozluk(yol: str | None = None) -> dict:
    """Kişisel sözlük; dosya değişince yeniden okunur. Yoksa ya da bozuksa boş (ses yine üretilir)."""
    global _sozluk_onbellek
    yol = yol or sozluk_yolu()
    try:
        mtime = os.stat(yol).st_mtime_ns
    except OSError:
        return {}
    if _sozluk_onbellek[0] == yol and _sozluk_onbellek[1] == mtime:
        return _sozluk_onbellek[2]
    try:
        with open(yol, encoding="utf-8") as f:
            ham = json.load(f)
        kel = ham.get("kelimeler", {}) if isinstance(ham, dict) else {}
        soz = {str(k).strip(): str(v) for k, v in kel.items() if str(k).strip() and isinstance(v, str)}
    except (OSError, ValueError, AttributeError) as e:
        print(f"[bellek-ses] sözlük okunamadı ({yol}): {e!r}", flush=True)
        soz = {}
    _sozluk_onbellek = (yol, mtime, soz)
    return soz


def _kelime_deseni(anahtarlar) -> str:
    parca = []
    for k in sorted(anahtarlar, key=len, reverse=True):  # uzun olan önce: "Wi-Fi" "Wi"den önce
        p = re.escape(k)
        if k[0].isalnum() or k[0] == "_":
            p = r"(?<!\w)" + p
        if k[-1].isalnum() or k[-1] == "_":
            p += r"(?!\w)"
        parca.append(p)
    return "|".join(parca)


def _kisaltma_mi(k: str) -> bool:
    harfler = [c for c in k if c.isalpha()]
    return bool(harfler) and all(c.isupper() for c in harfler)


def sozluk_uygula(text: str, sozluk: dict) -> str:
    if not sozluk:
        return text
    tam = {k: v for k, v in sozluk.items() if _kisaltma_mi(k)}
    gevsek = {k.lower(): v for k, v in sozluk.items() if not _kisaltma_mi(k)}
    if tam:
        text = re.sub(_kelime_deseni(tam), lambda m: tam[m.group(0)], text)
    if gevsek:
        text = re.sub(_kelime_deseni(gevsek), lambda m: gevsek.get(m.group(0).lower(), m.group(0)), text,
                      flags=re.IGNORECASE)
    return text


def telaffuz(text: str, kisisel: dict | None = None) -> str:
    """Metni seslendirmeye hazırlar: sözlük (varsayılan + kişisel) uygular. Hata vermez.

    Sıra sayıları (3. kat, 12. taksiti vb.) normalizer-tr>=0.9.0 (#74) tarafından okunur.
    """
    try:
        soz = dict(VARSAYILAN_SOZLUK)
        soz.update(kisisel_sozluk() if kisisel is None else kisisel)
        soz = {k: v for k, v in soz.items() if k != v}
        return sozluk_uygula(text, soz)
    except Exception as e:  # noqa: BLE001 — telaffuz katmanı sesi asla engellemesin
        print(f"[bellek-ses] telaffuz katmanı atlandı: {e!r}", flush=True)
        return text


class WorkerError(RuntimeError):
    """Çalışan isteği işlerken hata bildirdi (çalışan ayakta; istek 500 döner)."""


class WorkerGone(Exception):
    """Çalışanla bağlantı koptu (çöktü/kapandı); bir kez yeniden açılıp istek yinelenir."""


def clamp_speed(value) -> float:
    try:
        return min(4.0, max(0.25, float(value)))
    except (TypeError, ValueError):
        return 1.0


def pick_format(value) -> str:
    return "mp3" if str(value or "mp3").lower() == "mp3" else "wav"


def encode(audio, rate: int, fmt: str) -> tuple[bytes, str]:
    import soundfile as sf
    buf = io.BytesIO()
    if fmt == "mp3":
        sf.write(buf, audio, rate, format="MP3")
        return buf.getvalue(), "audio/mpeg"
    sf.write(buf, audio, rate, format="WAV", subtype="PCM_16")
    return buf.getvalue(), "audio/wav"


def _read_exact(stream, n: int) -> bytes:
    buf = b""
    while len(buf) < n:
        chunk = stream.read(n - len(buf))
        if not chunk:
            raise EOFError("çalışan kapandı")
        buf += chunk
    return buf


def _worker_command() -> list[str]:
    if WORKER_CMD:
        return list(WORKER_CMD)
    return [sys.executable, "-I", os.path.abspath(__file__), "--worker"]


def _borulari_kapat(p) -> None:
    for stream in (p.stdin, p.stdout):
        try:
            if stream:
                stream.close()
        except OSError:
            pass


def worker_alive() -> bool:
    return _worker is not None and _worker.poll() is None


def ensure_worker():
    """Model çalışanını (yeniden) açar; zaten açıksa aynı süreci döndürür."""
    global _worker, _last_used
    with _lock:
        if worker_alive():
            return _worker
        if _worker is not None:  # ölmüş süreci topla
            # İkinci denetim 2026-12-12: borular kapatılmadan bırakılıyordu; uzun yaşayan sunucuda her çökme
            # iki dosya tanıtıcısı sızdırıyordu (testlerde ResourceWarning).
            _borulari_kapat(_worker)
            _worker.poll()
            _worker = None
        t0 = time.time()
        _worker = subprocess.Popen(_worker_command(), stdin=subprocess.PIPE, stdout=subprocess.PIPE, bufsize=0)
        _last_used = time.time()
        print(f"[bellek-ses] model çalışanı açıldı (pid {_worker.pid}, {time.time() - t0:.2f} sn)", flush=True)
        return _worker


def stop_worker(reason: str = "boşta kaldığı için ") -> bool:
    """Model çalışanını kapatır, RAM'i geri verir; açık değilse False. Sentez sürerken çağrılırsa bitmesini bekler."""
    global _worker
    with _lock:
        p, _worker = _worker, None
        if p is None:
            return False
        try:
            if p.stdin:
                p.stdin.close()
        except OSError:
            pass
        try:
            p.wait(timeout=5)
        except subprocess.TimeoutExpired:
            p.terminate()
            try:
                p.wait(timeout=5)
            except subprocess.TimeoutExpired:
                p.kill()
                p.wait()
        _borulari_kapat(p)
        gc.collect()
        _trim_heap()
        print(f"[bellek-ses] model çalışanı (pid {p.pid}) kapatıldı: {reason}RAM'e geri verildi", flush=True)
        return True


def _trim_heap() -> None:
    """glibc boşalan arena'ları tutabilir; işletim sistemine geri ver."""
    try:
        import ctypes
        ctypes.CDLL("libc.so.6").malloc_trim(0)
    except (OSError, AttributeError):
        pass


def buyuk_tamponlari_geri_ver() -> None:
    try:
        import ctypes
        ctypes.CDLL("libc.so.6").mallopt(M_MMAP_THRESHOLD, 1024 * 1024)
    except (OSError, AttributeError):
        pass


def _worker_call(p, payload: dict) -> tuple[bytes, str, float]:
    """Çalışana tek istek gönderir: 4 bayt uzunluk + JSON; yanıt 4 bayt başlık + JSON başlık + 4 bayt + gövde."""
    try:
        raw = json.dumps(payload).encode()
        p.stdin.write(struct.pack(">I", len(raw)) + raw)
        p.stdin.flush()
        size = struct.unpack(">I", _read_exact(p.stdout, 4))[0]
        hdr = json.loads(_read_exact(p.stdout, size))
        if not isinstance(hdr, dict):
            raise WorkerGone("bozuk yanıt başlığı")
        n = struct.unpack(">I", _read_exact(p.stdout, 4))[0]
        body = _read_exact(p.stdout, n)  # hata yanıtında gövde boştur; çerçeve her durumda tüketilir
        if hdr.get("ok") is not True:
            raise WorkerError(str(hdr.get("error") or "çalışan bilinmeyen hata bildirdi"))
        return body, str(hdr.get("ctype") or "audio/mpeg"), float(hdr.get("duration") or 0.0)
    except (OSError, EOFError, ValueError, struct.error) as e:
        raise WorkerGone(repr(e)) from e


def synthesize(text: str, speed: float, fmt: str) -> tuple[bytes, str, float]:
    """Sesi üretir; çalışan koptuysa bir kez yeniden açar (ilk istek modeli burada yükler)."""
    global _last_used
    payload = {"input": text, "speed": speed, "response_format": fmt}
    for attempt in (1, 2):
        p = ensure_worker()
        try:
            result = _worker_call(p, payload)
            _last_used = time.time()  # iki saatlik boşta süresi son kullanımdan başlar
            return result
        except WorkerGone as e:
            stop_worker("çöktüğü için ")
            if attempt == 2:
                raise RuntimeError(f"ses çalışanı yanıt vermedi: {e}") from e
    raise RuntimeError("ulaşılamaz")  # pragma: no cover


def maybe_unload(now: float | None = None, idle_s: int | None = None) -> bool:
    """Son kullanımdan bu yana `idle_s` geçtiyse model çalışanını kapatır (saat verilebilir; test içindir)."""
    now = time.time() if now is None else now
    idle_s = _idle_s if idle_s is None else idle_s
    with _lock:
        if not worker_alive() or _last_used <= 0 or now - _last_used < idle_s:
            return False
        return stop_worker(f"{int(idle_s // 60)} dk boşta kaldığı için ")


def status(now: float | None = None) -> dict:
    """Sağlık yanıtı; modeli yüklemez. `idle_minutes_left` model yüklüyken kalan süredir."""
    now = time.time() if now is None else now
    with _lock:
        loaded = worker_alive()
        d = {"ok": True, "model": MODEL_ID, "loaded": loaded, "idle_minutes": int(_idle_s // 60)}
        if loaded and _last_used > 0:
            d["idle_minutes_left"] = max(0, round((_idle_s - (now - _last_used)) / 60))
        return d


def _idle_wait(idle_s: int, now: float) -> float:
    """Bir sonraki boşta denetimine kadar beklenecek süre: model yüklüyse tam son kullanım + süre anı hedeflenir."""
    if worker_alive() and _last_used > 0:
        return max(1.0, min(float(IDLE_TICK), float(idle_s), _last_used + idle_s - now))
    return float(min(IDLE_TICK, max(1, idle_s)))


def _idle_loop(idle_s: int) -> None:
    while True:
        with _lock:
            wait = _idle_wait(idle_s, time.time())
        if _idle_stop.wait(wait):
            return
        try:
            maybe_unload(idle_s=idle_s)  # süresi dolmuşsa kapatır
            if _worker is not None and _worker.poll() is not None:
                stop_worker("çöktüğü için ")  # artık süreci topla
        except Exception as e:  # noqa: BLE001 — denetim işi sunucuyu düşürmesin
            print("[bellek-ses] boşta denetimi hatası:", repr(e), flush=True)


def start_idle_watch(idle_s: int = IDLE_SECONDS) -> threading.Thread:
    """Arka planda boşta kapanma denetimini başlatır (daemon; süreç bitince kendiliğinden durur)."""
    global _idle_s
    _idle_s = int(idle_s)
    _idle_stop.clear()
    t = threading.Thread(target=_idle_loop, args=(_idle_s,), name="bellek-ses-bosta", daemon=True)
    t.start()
    return t


def stop_idle_watch() -> None:
    _idle_stop.set()


def worker_main() -> None:
    """Model çalışanı: stdin'den istek okur, üretilen sesi stdout'a yazar (yalnız ana süreç açar)."""
    from ema_lightning import EMA
    inp, out = sys.stdin.buffer, sys.stdout.buffer
    tts = EMA()
    print(f"[bellek-ses] çalışan hazır (pid {os.getpid()})", file=sys.stderr, flush=True)
    while True:
        try:
            size = struct.unpack(">I", _read_exact(inp, 4))[0]
            req = json.loads(_read_exact(inp, size) or b"{}")
        except (EOFError, OSError):
            return  # ana süreç kapandı: çık
        try:
            speech = tts.say(str(req.get("input", "")), speed=clamp_speed(req.get("speed", 1.0)))
            body, ctype = encode(speech.audio, speech.sample_rate, pick_format(req.get("response_format")))
            hdr = {"ok": True, "ctype": ctype, "n": len(body), "duration": round(speech.duration, 2)}
        except Exception as e:  # noqa: BLE001 — çalışan ayakta kalsın, hatayı ana sürece bildir
            body = b""
            hdr = {"ok": False, "error": str(e)}
        raw = json.dumps(hdr).encode()
        try:
            out.write(struct.pack(">I", len(raw)) + raw + struct.pack(">I", len(body)) + body)
            out.flush()
        except OSError:
            return


class GecersizIstek(ValueError):
    pass


def stt_modulu():
    kok = os.path.dirname(os.path.abspath(__file__))
    for aday in (os.path.join(kok, "paket"), os.path.dirname(kok)):
        if os.path.isfile(os.path.join(aday, "ses", "stt.py")):
            if aday not in sys.path:
                sys.path.insert(0, aday)
            from ses import stt
            return stt
    return None


def stt_durumu() -> dict:
    try:
        stt = stt_modulu()
        d = stt.stt_durum() if stt else {}
    except Exception as e:
        print("[bellek-ses] STT durumu okunamadı:", repr(e), flush=True)
        d = {}
    return {"ready": bool(d.get("ready")), "languages": list(d.get("languages") or [])}


def cok_parcali(icerik_turu: str, govde: bytes) -> tuple[dict[str, str], bytes]:
    baslik = Message()
    baslik["Content-Type"] = icerik_turu
    sinir = baslik.get_boundary()
    if baslik.get_content_type() != "multipart/form-data" or not sinir:
        raise GecersizIstek("multipart/form-data bekleniyordu")
    alanlar: dict[str, str] = {}
    ses = None
    for parca in (b"\r\n" + govde).split(b"\r\n--" + sinir.encode("latin-1"))[1:]:
        if parca.startswith(b"--"):
            break
        ust, ayrac, icerik = parca.partition(b"\r\n\r\n")
        if not ayrac:
            raise GecersizIstek("bozuk multipart gövdesi")
        ust_bilgi = Message()
        for satir in ust.decode("utf-8", "replace").split("\r\n"):
            ad, iki_nokta, deger = satir.partition(":")
            if iki_nokta and ad.strip().lower() == "content-disposition":
                ust_bilgi["Content-Disposition"] = deger.strip()
        alan = ust_bilgi.get_param("name", header="content-disposition")
        if alan == "file":
            ses = icerik
        elif isinstance(alan, str):
            alanlar[alan] = icerik.decode("utf-8", "replace").strip()
    if not ses:
        raise GecersizIstek("file alanı boş")
    return alanlar, ses


def istek_dili(deger: str | None) -> str | None:
    kod = re.split(r"[-_]", (deger or "").strip().lower())[0]
    return None if kod in ("", "auto") else kod


def gecici_kok() -> str | None:
    d = os.environ.get("XDG_RUNTIME_DIR", "")
    return d if os.path.isabs(d) and os.path.isdir(d) and os.access(d, os.W_OK) else None


def metne_cevir(ses: bytes, dil: str | None) -> dict:
    stt = stt_modulu()
    if stt is None:
        raise FileNotFoundError("STT dosyaları eksik")
    with tempfile.TemporaryDirectory(prefix="bellek-ses-", dir=gecici_kok()) as d:
        yol = os.path.join(d, "ses")
        with open(yol, "wb") as f:
            f.write(ses)
        with _stt_kilidi:
            return stt.stt_coz(yol, dil=dil, zaman_asimi=STT_ZAMAN_ASIMI_SN)


class Handler(BaseHTTPRequestHandler):
    server_version = "bellek-ses/1"

    def _yanit(self, code: int, tur: str, body: bytes, ek: dict[str, str] | None = None) -> None:
        self.send_response(code)
        self.send_header("Content-Type", tur)
        self.send_header("Content-Length", str(len(body)))
        for ad, deger in (ek or {}).items():
            self.send_header(ad, deger)
        self.end_headers()
        self.wfile.write(body)

    def _json(self, code: int, obj, ek: dict[str, str] | None = None) -> None:
        self._yanit(code, "application/json; charset=utf-8", json.dumps(obj, ensure_ascii=False).encode(), ek)

    def _host_ok(self) -> bool:
        """Host loopback adı olmalı (DNS yeniden bağlama), Origin varsa loopback sayfası olmalı (çapraz site)."""
        v = (self.headers.get("Host") or "").strip().lower()
        host = v[1:v.find("]")] if v.startswith("[") and "]" in v else (v.rsplit(":", 1)[0] if v.count(":") == 1 else v)
        if host not in LOOPBACK:
            self._json(421, {"error": {"message": "Host loopback değil"}})
            return False
        origin = self.headers.get("Origin")
        if origin is not None:
            try:
                u = urlparse(origin.strip())
                ok = u.scheme in ("http", "https") and (u.hostname or "") in LOOPBACK
            except ValueError:
                ok = False
            if not ok:
                self._json(403, {"error": {"message": "Origin izinli değil"}})
                return False
        return True

    def _auth_ok(self) -> bool:
        if not TOKEN:
            return True
        got = (self.headers.get("Authorization") or "")
        got = got[7:].strip() if got[:7].lower() == "bearer " else ""
        if hmac.compare_digest(got.encode(), TOKEN.encode()):
            return True
        self._json(401, {"error": {"message": "yetkisiz"}})
        return False

    def do_GET(self) -> None:
        if not self._host_ok():
            return
        path = self.path.split("?")[0].rstrip("/")
        if path in ("/v1/models", "/models"):
            kimlikler = [MODEL_ID] + ([STT_MODEL_ID] if stt_durumu()["ready"] else [])
            return self._json(200, {"object": "list", "data": [
                {"id": k, "object": "model", "owned_by": "local"} for k in kimlikler]})
        if path in ("/v1/audio/voices", "/audio/voices", "/v1/voices"):
            return self._json(200, {"voices": [{"id": VOICE, "name": VOICE}]})
        if path in ("", "/health"):
            return self._json(200, {**status(), "stt": stt_durumu()})
        self._json(404, {"error": {"message": "bulunamadı"}})

    def do_POST(self) -> None:
        if not self._host_ok():
            return
        yol = self.path.split("?")[0].rstrip("/")
        if yol not in KONUSMA_YOLLARI + STT_YOLLARI:
            return self._json(404, {"error": {"message": "bulunamadı"}})
        if not self._auth_ok():
            return
        try:
            n = int(self.headers.get("Content-Length", ""))
        except ValueError:
            n = -1
        if n <= 0:  # negatif ya da eksik uzunluk `rfile.read(-1)` ile bağlantı kapanana dek iş parçacığını asardı
            self.close_connection = True
            return self._json(400, {"error": {"message": "geçersiz Content-Length"}})
        if n > (STT_AZAMI_GOVDE if yol in STT_YOLLARI else MAX_BODY):
            self.close_connection = True
            return self._json(413, {"error": {"message": "istek çok büyük"}})
        if yol in STT_YOLLARI:
            return self._metne_cevir(n)
        try:
            try:
                req = json.loads(self.rfile.read(n))
            except (ValueError, UnicodeDecodeError):
                return self._json(400, {"error": {"message": "geçersiz JSON"}})
            if not isinstance(req, dict):
                return self._json(400, {"error": {"message": "JSON nesnesi bekleniyordu"}})
            ham = req.get("input")
            text = (ham if isinstance(ham, str) else "").strip()[:MAX_CHARS]
            if not text:
                return self._json(400, {"error": {"message": "input boş"}})
            text = telaffuz(text)
            t0 = time.time()
            with _lock:
                body, ctype, duration = synthesize(text, clamp_speed(req.get("speed", 1.0)), pick_format(req.get("response_format")))
            print(f"[bellek-ses] {len(text)} karakter, {duration:.1f} sn ses, {time.time() - t0:.2f} sn", flush=True)
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        except Exception as e:  # noqa: BLE001 — istemciye hata gövdesi dön, sunucu ayakta kalsın
            print("[bellek-ses] hata:", repr(e), flush=True)  # ayrıntı yalnız sunucu günlüğüne; istemciye genel ileti
            self._json(500, {"error": {"message": "sunucu hatası"}})

    def _stt_hatasi(self, kod: int, ileti: str) -> None:
        try:
            self._json(kod, {"error": {"message": ileti}}, {"x-should-retry": "false"})
        except ConnectionError:
            return

    def _metne_cevir(self, n: int) -> None:
        self.close_connection = True
        try:
            self.connection.settimeout(STT_OKUMA_SN)
            govde = self.rfile.read(n)
            self.connection.settimeout(None)
            if len(govde) != n:
                return
            alanlar, ses = cok_parcali(self.headers.get("Content-Type") or "", govde)
            del govde
            bicim = alanlar.get("response_format") or "json"
            if bicim not in ("json", "text"):
                raise GecersizIstek("response_format json ya da text olmalı")
            t0 = time.time()
            sonuc = metne_cevir(ses, istek_dili(alanlar.get("language")))
            print(f"[bellek-ses] metne çevrildi: {float(sonuc.get('duration') or 0):.1f} sn ses, "
                  f"{time.time() - t0:.2f} sn", flush=True)
            if bicim == "json":
                return self._json(200, {"text": sonuc["text"]})
            return self._yanit(200, "text/plain; charset=utf-8", sonuc["text"].encode())
        except GecersizIstek as e:
            self._stt_hatasi(400, str(e))
        except (ConnectionError, TimeoutError):
            return
        except Exception as e:
            ad = type(e).__name__
            if ad == "SttDilHatasi":
                return self._stt_hatasi(400, str(e))
            if ad == "SttKuruluDegil" or isinstance(e, FileNotFoundError):
                return self._stt_hatasi(503, "STT kurulu değil (kurmak için: ses kur)")
            print(f"[bellek-ses] STT hatası: {ad}: {e}", flush=True)
            self._stt_hatasi(500, "ses metne çevrilemedi")

    def log_message(self, *a) -> None:
        pass


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8890)
    ap.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument("--token-file", help="Bearer belirtecinin okunacağı dosya (ya da BELLEK_SES_TOKEN); verilirse POST için zorunlu")
    ap.add_argument("--idle-minutes", type=int, default=IDLE_SECONDS // 60,
                    help="son istekten sonra modelin RAM'de kalma süresi; 0 = hiç kapatma")
    args = ap.parse_args()
    if args.worker:
        worker_main()
        return
    global TOKEN
    TOKEN = os.environ.get("BELLEK_SES_TOKEN", "").strip()
    if args.token_file:
        with open(args.token_file, encoding="utf-8") as f:
            TOKEN = f.read().strip()
    buyuk_tamponlari_geri_ver()
    if args.idle_minutes > 0:
        start_idle_watch(args.idle_minutes * 60)
    print(f"[bellek-ses] hazır: http://127.0.0.1:{args.port}/v1 "
          f"(model ilk istekte yüklenir; {args.idle_minutes} dk boşta kalınca RAM'den atılır)", flush=True)
    try:
        ThreadingHTTPServer(("127.0.0.1", args.port), Handler).serve_forever()
    finally:
        stop_worker("sunucu kapandığı için ")


if __name__ == "__main__":
    main()
