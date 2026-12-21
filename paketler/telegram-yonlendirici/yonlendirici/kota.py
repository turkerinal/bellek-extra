"""/kota: abonelik ve API kotalarını tek mesajda gösterir. LLM çağrısı yapmaz; her kaynak kendi kullanım ucundan
okunur (OpenChamber'ın Kullanım sayfasıyla aynı kaynaklar). Kimlik bilgileri yalnız okunur, yenilenmez, günlüğe
yazılmaz; Authorization başlığı yönlendirmeyle başka adrese taşınmaz.

Kaynaklar (bağlı olmayan "bağlı değil" satırında nedeniyle görünür; sessizce gizlenmez):
  claude      ~/.claude/.credentials.json (Claude Code girişi) → api.anthropic.com/api/oauth/usage
  opencode-go OpenCode kimlik deposu: Console girişi (opencode) ya da Go API anahtarı (opencode-go)
  evren       OpenCode ayarındaki EvrenLLM hesapları → <evren_base>/quota (günlük token kotası)
  agy         Antigravity CLI'nin kendi `/usage` komutu (Google OAuth'una dokunulmaz)
  codex       Codex CLI'nin kendi app-server arayüzü: `account/rateLimits/read` (model çağrısı yok; kimliğe
              Codex kendisi bakar, bu modül Codex kimlik dosyasını okumaz). OpenCode `openai` grubu aynı ChatGPT
              hesabındaysa aynı havuzdur, ayrı kaynak olarak çoğaltılmaz.
"""

from __future__ import annotations

import http.client
import json
import math
import os
import shutil
import sqlite3
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

CLAUDE_URL = "https://api.anthropic.com/api/oauth/usage"
GO_KONSOL_URL = "https://opencode.ai/console/api/go/status"
GO_ANAHTAR_URL = "https://opencode.ai/zen/go/v1/usage"
GO_KONSOL_SUNUCU = "https://opencode.ai/console"
KAYNAKLAR = ("claude", "opencode-go", "evren", "agy", "codex")
ESKI_VARSAYILAN = ("claude", "opencode-go", "evren", "agy")  # bunu aynen yazan ayar yeni kaynakları da alır
ZAMAN_ASIMI = 15
SARI, KIRMIZI = 80, 95  # evren-kota ile aynı eşikler
_GUNLER = ("Pzt", "Sal", "Çar", "Per", "Cum", "Cmt", "Paz")


class KotaHata(Exception):
    """Kaynak yapılandırılmış ama okunamadı (kullanıcıya gösterilir; anahtar içermez)."""


class Yapilandirilmamis(Exception):
    """Kaynak bağlı değil (CLI kurulu değil ya da giriş yok): mesajda "bağlı değil" satırında nedeniyle görünür."""


@dataclass
class Pencere:
    ad: str
    yuzde: float | None  # kullanılan yüzde
    sifirlanma: float | None  # epoch sn
    ek: str = ""
    hata: str = ""


@dataclass
class Kaynak:
    ad: str
    pencereler: list[Pencere] = field(default_factory=list)


# ---------------------------------------------------------------- ağ ve yardımcılar
class _YonlendirmeYok(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):  # Authorization başlığı başka adrese taşınmasın
        return None


_ACICI = urllib.request.build_opener(_YonlendirmeYok)


def _opencode_db() -> Path:
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share") / "opencode" / "opencode.db"


def _yorumsuz(metin: str) -> str:
    """jsonc → json: dize dışındaki // ve /* */ yorumlarını ve kapanıştan önceki fazla virgülü atar."""
    return _fazla_virgulsuz(_yorumlarsiz(metin))


def _fazla_virgulsuz(metin: str) -> str:
    """Dize dışındaki, ardından (boşluktan sonra) } ya da ] gelen virgülü atar; dize içi ",}" korunur."""
    cikti, i, n, dize = [], 0, len(metin), False
    while i < n:
        c = metin[i]
        if dize:
            cikti.append(c)
            if c == "\\" and i + 1 < n:
                cikti.append(metin[i + 1])
                i += 1
            elif c == '"':
                dize = False
        elif c == '"':
            dize = True
            cikti.append(c)
        elif c == ",":
            j = i + 1
            while j < n and metin[j] in " \t\r\n":
                j += 1
            if j >= n or metin[j] not in "}]":
                cikti.append(c)
        else:
            cikti.append(c)
        i += 1
    return "".join(cikti)


def _yorumlarsiz(metin: str) -> str:
    cikti, i, n, dize = [], 0, len(metin), False
    while i < n:
        c = metin[i]
        if dize:
            cikti.append(c)
            if c == "\\" and i + 1 < n:
                cikti.append(metin[i + 1])
                i += 1
            elif c == '"':
                dize = False
        elif c == '"':
            dize = True
            cikti.append(c)
        elif metin.startswith("//", i):
            i = metin.find("\n", i)
            i = n if i < 0 else i
            continue
        elif metin.startswith("/*", i):
            i = metin.find("*/", i + 2)
            i = n if i < 0 else i + 2
            continue
        else:
            cikti.append(c)
        i += 1
    return "".join(cikti)


def opencode_ayar_yolu() -> Path:
    ortam = os.environ.get("OPENCODE_CONFIG")
    if ortam and Path(ortam).is_file():  # OpenChamber var olmayan bir "managed" yol verebiliyor
        return Path(ortam)
    kok = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "opencode"
    return next((p for p in (kok / "opencode.json", kok / "opencode.jsonc") if p.is_file()), kok / "opencode.json")


def _sunucu(url: str) -> str:
    try:
        return (urllib.parse.urlsplit(url.strip()).hostname or "").lower()
    except ValueError:
        return ""


def evren_hesaplari(yol: Path | None = None, taban: str | None = None) -> list[str]:
    """OpenCode ayarındaki EvrenLLM sağlayıcıları, dosyadaki sırayla. Anahtar `taban` adresine gönderileceği
    için yalnız sunucusu `taban` ile aynı olanlar alınır (taban yoksa sunucu adı evren-llmapi ile başlamalı)."""
    yol = yol or opencode_ayar_yolu()
    try:
        metin = yol.read_text(encoding="utf-8")
    except OSError:
        return []
    try:
        veri = json.loads(_yorumsuz(metin))
    except ValueError:
        return []
    bulunan = []
    for anahtar, ayar_alani in (("providers", "settings"), ("provider", "options")):
        for pid, p in ((veri.get(anahtar) or {}) if isinstance(veri, dict) else {}).items():
            url = ((p or {}).get(ayar_alani) or {}).get("baseURL") or ""
            s = _sunucu(url)
            uygun = s == _sunucu(taban) if taban else s.startswith("evren-llmapi.")
            if s and uygun and pid not in bulunan:
                bulunan.append(pid)
    return bulunan


def evren_anahtari(hesap: str) -> str:
    """OpenCode kimlik deposundan (salt okunur) hesabın API anahtarı; yoksa boş."""
    db = _opencode_db()
    if not db.is_file():
        return ""
    try:
        conn = sqlite3.connect(f"file:{urllib.parse.quote(str(db))}?mode=ro", uri=True, timeout=5)
        try:
            row = conn.execute("SELECT value FROM credential WHERE integration_id=? AND IFNULL(active,1)=1 "
                               "ORDER BY time_updated DESC LIMIT 1", (hesap,)).fetchone()
        finally:
            conn.close()
        val = json.loads(row[0]) if (row and isinstance(row[0], str)) else {}
    except (sqlite3.Error, ValueError, TypeError, OSError):
        return ""
    k = val.get("key") if isinstance(val, dict) else None
    return k.strip() if isinstance(k, str) else ""


def ag_get(url: str, basliklar: dict) -> tuple[int, object]:
    h = {"Accept": "application/json", "User-Agent": "telegram-yonlendirici", **basliklar}
    try:
        with _ACICI.open(urllib.request.Request(url, headers=h), timeout=ZAMAN_ASIMI) as r:
            govde = r.read()
            durum = r.status
    except urllib.error.HTTPError as e:
        try:
            e.close()  # yanıt gövdesinin soketi sızmasın
        except Exception:  # noqa: BLE001
            pass
        return e.code, None
    except (urllib.error.URLError, TimeoutError, OSError, http.client.HTTPException) as e:
        raise KotaHata("bağlantı hatası" if not isinstance(e, TimeoutError) else "zaman aşımı") from None
    try:
        return durum, json.loads(govde)
    except ValueError:
        raise KotaHata("okunamayan yanıt") from None


def _json(ag, url: str, basliklar: dict) -> dict:
    durum, veri = ag(url, basliklar)
    if durum in (401, 403):
        raise KotaHata(f"yetki reddedildi (HTTP {durum})")
    if durum != 200 or not isinstance(veri, dict):
        raise KotaHata(f"HTTP {durum}")
    return veri


def _sayi(v) -> float | None:
    if isinstance(v, bool):
        return None
    try:
        f = float(v)
    except (TypeError, ValueError, OverflowError):
        return None
    return f if math.isfinite(f) and f >= 0 else None


def _zaman(v) -> float | None:
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        f = float(v)
        if not math.isfinite(f) or f <= 0:
            return None
        return f / 1000 if f > 1e11 else f
    if not isinstance(v, str) or not v:
        return None
    try:
        t = datetime.fromisoformat(v.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None
    return t if t > 0 else None  # agy bilinmeyeni 1970-01-01 diye verir


def _sinirla(p: float | None) -> float | None:
    return None if p is None else min(100.0, max(0.0, p))


# ---------------------------------------------------------------- kaynaklar
def claude_kimlik_yolu() -> Path:
    kok = os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude"
    return Path(kok) / ".credentials.json"


def claude(ag=ag_get, yol: Path | None = None, simdi: float | None = None) -> Kaynak:
    simdi = time.time() if simdi is None else simdi
    yol = yol or claude_kimlik_yolu()
    try:
        o = (json.loads(yol.read_text(encoding="utf-8")) or {}).get("claudeAiOauth") or {}
    except (OSError, ValueError, AttributeError):
        raise Yapilandirilmamis() from None
    belirtec = o.get("accessToken")
    if not isinstance(belirtec, str) or not belirtec:
        raise Yapilandirilmamis()
    son = _zaman(o.get("expiresAt"))
    if son is not None and son <= simdi:
        raise KotaHata("Claude Code girişinin süresi dolmuş; Claude Code bir kez çalışınca yenilenir")
    veri = _json(ag, CLAUDE_URL, {"Authorization": f"Bearer {belirtec}", "anthropic-beta": "oauth-2025-04-20"})
    pen = []
    limitler = [x for x in (veri.get("limits") or []) if isinstance(x, dict)]
    if limitler:
        for x in limitler:
            p, z = _sinirla(_sayi(x.get("percent"))), _zaman(x.get("resets_at"))
            if x.get("kind") == "session":
                pen.append(Pencere("5 saat", p, z))
            elif x.get("kind") == "weekly_all":
                pen.append(Pencere("hafta", p, z))
            elif x.get("kind") == "weekly_scoped":
                model = (((x.get("scope") or {}).get("model") or {}).get("display_name"))
                if model:
                    pen.append(Pencere(f"hafta · {model}", p, z))
    else:
        for alan, ad in (("five_hour", "5 saat"), ("seven_day", "hafta")):
            x = veri.get(alan)
            if isinstance(x, dict):
                pen.append(Pencere(ad, _sinirla(_sayi(x.get("utilization"))), _zaman(x.get("resets_at"))))
    if not pen:
        raise KotaHata("kota alanı yok")
    plan = o.get("subscriptionType")
    return Kaynak(f"Claude ({plan})" if isinstance(plan, str) and plan else "Claude", pen)


def opencode_kimligi(entegrasyon: str) -> dict | None:
    """OpenCode kimlik deposundan (salt okunur) etkin kaydın değeri."""
    db = _opencode_db()
    if not db.is_file():
        return None
    try:
        conn = sqlite3.connect(f"file:{urllib.parse.quote(str(db))}?mode=ro", uri=True, timeout=5)
        try:
            row = conn.execute("SELECT value FROM credential WHERE integration_id=? AND IFNULL(active,1)=1 "
                               "ORDER BY time_updated DESC LIMIT 1", (entegrasyon,)).fetchone()
        finally:
            conn.close()
        val = json.loads(row[0]) if (row and isinstance(row[0], str)) else None
    except (sqlite3.Error, ValueError, TypeError, OSError):
        return None
    return val if isinstance(val, dict) else None


def opencode_go(ag=ag_get, kimlik=opencode_kimligi, simdi: float | None = None) -> Kaynak:
    simdi = time.time() if simdi is None else simdi
    k = kimlik("opencode") or {}
    md = k.get("metadata") or {}
    org = md.get("orgID") or k.get("orgID")
    sunucu = md.get("server") or k.get("server")
    if k.get("type") == "oauth" and k.get("access") and sunucu == GO_KONSOL_SUNUCU and isinstance(org, str) \
            and org.startswith(("org_", "wrk_")):
        son = _zaman(k.get("expires"))
        if son is not None and son <= simdi:
            raise KotaHata("OpenCode Console girişinin süresi dolmuş")
        veri = _json(ag, GO_KONSOL_URL, {"Authorization": f"Bearer {k['access']}", "x-org-id": org})
        sayac = ((veri.get("access") or {}).get("meters")) if veri.get("product") in ("go", "go-plus", "go-teams") else None
        if not isinstance(sayac, dict):
            raise KotaHata("etkin Go aboneliği yok")
        pen = []
        for alan, ad in (("fiveHour", "5 saat"), ("week", "hafta"), ("month", "ay")):
            m = sayac.get(alan)
            if not isinstance(m, dict):
                continue
            sinir, kul = _sayi(m.get("limitMicroCents")), _sayi(m.get("usedMicroCents"))
            if sinir:
                pen.append(Pencere(ad, _sinirla(round(kul / sinir * 100, 1) if kul is not None else None),
                                   _zaman(m.get("resetsAt"))))
        if not pen:
            raise KotaHata("kota alanı yok")
        return Kaynak("OpenCode Go", pen)
    anahtar = next((v.get("key") for v in (kimlik("opencode-go"),) if isinstance(v, dict)), None)
    if not isinstance(anahtar, str) or not anahtar.strip():
        raise Yapilandirilmamis()
    veri = _json(ag, GO_ANAHTAR_URL, {"Authorization": f"Bearer {anahtar.strip()}",
                                      "x-opencode-session": "telegram-yonlendirici"})
    kul = veri.get("usage") or {}
    pen = [Pencere(ad, _sinirla(_sayi(m.get("percent"))), _zaman(m.get("resetsAt")))
           for alan, ad in (("rolling", "5 saat"), ("weekly", "hafta"), ("monthly", "ay"))
           if isinstance(m := kul.get(alan), dict)]
    if not pen:
        raise KotaHata("kota alanı yok")
    return Kaynak("OpenCode Go", pen)


def _token(n: float) -> str:
    if n >= 1e6:
        s = f"{n / 1e6:.1f}"
        return (s[:-2] if s.endswith(".0") else s.replace(".", ",")) + "M"
    if n >= 1e3:
        return f"{n / 1e3:.0f}K"
    return f"{n:.0f}"


def evren(ag=ag_get, hesaplar: list[str] | None = None, anahtar=None, taban: str = "",
          simdi: float | None = None) -> Kaynak:
    anahtar = anahtar or evren_anahtari
    hesaplar = hesaplar if hesaplar is not None else evren_hesaplari(taban=taban)
    if not hesaplar or not taban:
        raise Yapilandirilmamis()
    url = taban.rstrip("/") + "/quota"

    def oku(h: str) -> Pencere:
        k = anahtar(h)
        if not k:
            return Pencere(h, None, None, hata="anahtar yok")
        try:
            q = _json(ag, url, {"Authorization": f"Bearer {k}"})
            sinir, kul = _sayi(q.get("daily_limit_tokens")), _sayi(q.get("daily_used_tokens"))
            if not sinir or kul is None:
                raise KotaHata("kota alanı yok")
            return Pencere(h, _sinirla(kul / sinir * 100), _zaman(q.get("daily_reset_at")),
                           ek=f"{_token(kul)} / {_token(sinir)}")
        except KotaHata as e:
            return Pencere(h, None, None, hata=str(e))
        except Exception as e:  # noqa: BLE001 — bir hesap diğerlerini düşürmesin
            return Pencere(h, None, None, hata=f"beklenmedik {type(e).__name__}")

    # Hesaplar paralel okunur: yavaş bir hesap (ZAMAN_ASIMI) diğerlerini genel süre sınırının dışına itmesin.
    sonuc: dict[int, Pencere] = {}
    isler = [threading.Thread(target=lambda i=i, h=h: sonuc.__setitem__(i, oku(h)), daemon=True,
                              name=f"evren-{i}") for i, h in enumerate(hesaplar)]
    for t in isler:
        t.start()
    for t in isler:
        t.join(ZAMAN_ASIMI + 5)
    pen = [sonuc.get(i) or Pencere(h, None, None, hata="zaman aşımı") for i, h in enumerate(hesaplar)]
    return Kaynak("EvrenLLM (günlük)", pen)


def agy_yolu() -> str | None:
    aday = os.environ.get("AGY_BIN") or str(Path.home() / ".local" / "bin" / "agy")
    return aday if os.access(aday, os.X_OK) else shutil.which("agy")


def agy_calistir(sure: float = ZAMAN_ASIMI) -> str:
    """agy'nin kendi /usage komutu (LLM çağrısı değil). Kasadan uzak, durum klasöründe ve --sandbox ile."""
    yol = agy_yolu()
    if not yol:
        raise Yapilandirilmamis()
    from .ayar import DURUM_DIZINI
    dizin = DURUM_DIZINI / "agy"
    try:
        dizin.mkdir(parents=True, exist_ok=True)
        p = subprocess.run([yol, "--sandbox", "-p", "/usage"], cwd=dizin, stdin=subprocess.DEVNULL,
                           capture_output=True, text=True, errors="replace", timeout=sure)
    except subprocess.TimeoutExpired:
        raise KotaHata("agy zaman aşımına uğradı") from None
    except OSError as e:
        raise KotaHata(f"agy çalıştırılamadı ({type(e).__name__})") from None
    if p.returncode != 0:
        msg = (p.stderr or "").strip() or (p.stdout or "").strip() or "agy hata verdi"
        from .opencode import _maskele
        raise KotaHata(_maskele(msg.splitlines()[0])[:160])
    return p.stdout


_AGY_GRUP = {"gemini models": "Gemini", "claude and gpt models": "Claude / GPT"}


def agy(calistir=agy_calistir, simdi: float | None = None) -> Kaynak:
    pen = []
    for satir in (calistir() or "").replace("\r", "").splitlines():
        h = [x.strip() for x in satir.split("\t")]
        if len(h) < 3 or "%" not in h[2]:
            continue
        kalan = _sayi(h[2].rstrip("%").strip())
        if kalan is None:
            continue
        p = h[1].lower()
        ad = "5 saat" if ("five hour" in p or "5 hour" in p) else "gün" if "day" in p else "hafta" if "week" in p \
            else h[1]
        pen.append(Pencere(f"{_AGY_GRUP.get(h[0].lower(), h[0])} · {ad}", _sinirla(100 - kalan),
                           _zaman(h[3]) if len(h) > 3 else None))
    if not pen:
        raise KotaHata("agy /usage kota satırı döndürmedi (agy'ye giriş yapılmış mı?)")
    sira = {"5 saat": 0, "gün": 1, "hafta": 2}
    pen.sort(key=lambda x: (x.ad.split(" · ")[0] != "Gemini", x.ad.split(" · ")[0],
                            sira.get(x.ad.split(" · ")[-1], 9)))
    return Kaynak("Antigravity (agy)", pen)


def codex_yolu() -> str | None:
    aday = os.environ.get("CODEX_BIN")
    return aday if aday and os.access(aday, os.X_OK) else shutil.which("codex")


def codex_cagir(sure: float = ZAMAN_ASIMI) -> dict:
    """Codex CLI app-server (stdio JSON-RPC): initialize → account/rateLimits/read. Model çağrısı yapmaz, kota
    harcamaz; kimliğe Codex kendisi bakar. Durum klasöründe çalışır; süreç her durumda kapatılır."""
    yol = codex_yolu()
    if not yol:
        raise Yapilandirilmamis("Codex CLI kurulu değil")
    from .ayar import DURUM_DIZINI
    dizin = DURUM_DIZINI / "codex"
    try:
        dizin.mkdir(parents=True, exist_ok=True)
        p = subprocess.Popen([yol, "app-server"], cwd=dizin, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                             stderr=subprocess.DEVNULL, text=True, errors="replace")
    except OSError as e:
        raise KotaHata(f"codex çalıştırılamadı ({type(e).__name__})") from None
    import selectors
    son = time.monotonic() + sure
    sec = selectors.DefaultSelector()
    try:
        sec.register(p.stdout, selectors.EVENT_READ)

        def yaz(o):
            p.stdin.write(json.dumps(o) + "\n")
            p.stdin.flush()

        def bekle(kimlik):
            while True:
                kalan = son - time.monotonic()
                if kalan <= 0:
                    raise KotaHata("codex zaman aşımına uğradı")
                if not sec.select(kalan):
                    continue
                satir = p.stdout.readline()
                if not satir:
                    raise KotaHata("codex app-server yanıt vermeden kapandı")
                try:
                    o = json.loads(satir)
                except ValueError:
                    continue
                if isinstance(o, dict) and o.get("id") == kimlik:
                    if "error" in o:
                        hata = str((o.get("error") or {}).get("message") or "hata")
                        from .opencode import _maskele
                        if any(k in hata.lower() for k in ("login", "auth", "sign in", "not logged")):
                            raise Yapilandirilmamis("Codex'e giriş yapılmamış (codex login)")
                        raise KotaHata(_maskele(hata)[:160])
                    return o.get("result")

        try:
            yaz({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                 "params": {"clientInfo": {"name": "telegram-yonlendirici-kota", "version": "1"}}})
            bekle(1)
            yaz({"jsonrpc": "2.0", "method": "initialized"})
            yaz({"jsonrpc": "2.0", "id": 2, "method": "account/rateLimits/read",
                 "params": {"excludeResetCreditDetails": True}})
            sonuc = bekle(2)
        except (OSError, ValueError):
            raise KotaHata("codex app-server ile konuşulamadı") from None
    finally:
        sec.close()
        try:
            p.stdin.close()
        except OSError:
            pass
        p.terminate()
        try:
            p.wait(3)
        except subprocess.TimeoutExpired:
            p.kill()
            p.wait(3)
    if not isinstance(sonuc, dict):
        raise KotaHata("codex geçersiz kota yanıtı döndürdü")
    return sonuc


def opencode_openai_hesabi() -> tuple[str, str | None] | None:
    """OpenCode'daki `openai` kaydının türü ve (OAuth ise) ChatGPT hesap kimliği. Yalnız bu iki alan okunur
    (json_extract); belirteçler okunmaz. Kayıt yoksa None."""
    db = _opencode_db()
    if not db.is_file():
        return None
    try:
        conn = sqlite3.connect(f"file:{urllib.parse.quote(str(db))}?mode=ro", uri=True, timeout=5)
        try:
            row = conn.execute("SELECT json_extract(value, '$.type'), json_extract(value, '$.metadata.accountID') "
                               "FROM credential WHERE integration_id='openai' AND IFNULL(active,1)=1 "
                               "ORDER BY time_updated DESC LIMIT 1").fetchone()
        finally:
            conn.close()
    except (sqlite3.Error, OSError):
        return None
    if not row or not isinstance(row[0], str):
        return None
    return row[0], (row[1] if isinstance(row[1], str) and row[1] else None)


def _pencere_adi(dk) -> str:
    dk = _sayi(dk)
    if dk is None:
        return "pencere"
    dk = int(dk)
    return {300: "5 saat", 1440: "gün", 10080: "hafta"}.get(dk) or (f"{dk // 60} sa" if dk % 60 == 0 else f"{dk} dk")


def codex(cagir=codex_cagir, openai_hesap=opencode_openai_hesabi) -> Kaynak:
    veri = cagir()
    kovalar = veri.get("rateLimitsByLimitId") if isinstance(veri.get("rateLimitsByLimitId"), dict) else None
    if not kovalar:
        tek = veri.get("rateLimits")
        kovalar = {"codex": tek} if isinstance(tek, dict) else {}
    pen: list[Pencere] = []
    plan = None
    sirali = sorted(kovalar.items(), key=lambda kv: (kv[0] != "codex", kv[0]))
    for kimlik, k in sirali:
        if not isinstance(k, dict):
            continue
        plan = plan or k.get("planType")
        on = "" if kimlik == "codex" else f"{k.get('limitName') or kimlik} · "
        ulasildi = bool(k.get("rateLimitReachedType"))
        kova_pen: list[Pencere] = []
        for alan in ("primary", "secondary"):
            w = k.get(alan)
            if isinstance(w, dict) and _sayi(w.get("usedPercent")) is not None:
                kova_pen.append(Pencere(on + _pencere_adi(w.get("windowDurationMins")),
                                        _sinirla(_sayi(w.get("usedPercent"))), _zaman(w.get("resetsAt"))))
        if ulasildi:
            dolu = [p for p in kova_pen if p.yuzde is not None and p.yuzde >= 100]
            if dolu:
                for p in dolu:
                    p.ek = "sınıra ulaşıldı"
            elif len(kova_pen) == 1:
                kova_pen[0].ek = "sınıra ulaşıldı"
            elif kova_pen:
                kova_pen.append(Pencere(on + "durum", None, None, hata="sınıra ulaşıldı"))
        pen.extend(kova_pen)
    if not pen:
        raise KotaHata("Codex kota penceresi döndürmedi")
    if veri.get("ordinaryUsageAllowed") is False:
        pen.append(Pencere("durum", None, None, hata="olağan kullanım kapalı (Codex arka ucu bildirdi)"))
    ad = f"OpenAI Codex ({plan})" if isinstance(plan, str) and plan else "OpenAI Codex"
    try:
        oc = openai_hesap()
    except Exception:  # noqa: BLE001 — eşleştirme yardımcıdır; kota yine gösterilir
        oc = None
    hesap = veri.get("accountId")
    if oc and oc[0] == "oauth":
        if oc[1] and hesap and oc[1] == hesap:
            ad += " · Codex CLI ve OpenCode openai aynı havuz"
        else:
            pen.append(Pencere("OpenCode openai", None, None,
                               hata="farklı ya da doğrulanamayan ChatGPT hesabı; bu havuz ölçülmüyor"))
    elif oc and oc[0] == "api":
        pen.append(Pencere("OpenCode openai", None, None, hata="API anahtarı: abonelik kotası yok, kullanım ücretli"))
    return Kaynak(ad, pen)


def kaynak_sirasi(ayar: dict) -> list[str]:
    """`kota_kaynaklari` ayarı; yoksa ya da eski varsayılanın aynısıysa bütün kaynaklar (yeni kaynak kaybolmasın)."""
    liste = ayar.get("kota_kaynaklari")
    if not isinstance(liste, list) or not liste or tuple(liste) == ESKI_VARSAYILAN:
        return list(KAYNAKLAR)
    return [str(x) for x in liste]


# Model seçicideki grup → kota kaynağı. Evren hesapları ayrıca (evren kümesi) eşlenir.
GRUP_KAYNAGI = {"claude-agent": "claude", "claude-code": "claude", "opencode-go": "opencode-go", "agy": "agy",
                "openai": "codex"}


def kapsam_notu(gruplar, sira, evren=None) -> str:
    """Model seçicide olup kota mesajında karşılığı olmayan gruplar (boşsa boş metin)."""
    evren = set(evren or ())
    eksik = []
    for g in sorted(set(gruplar)):
        kaynak = "evren" if g in evren else GRUP_KAYNAGI.get(g)
        if kaynak is None or kaynak not in sira:
            eksik.append(g)
    return ("ℹ️ Kota kaynağı olmayan model grupları: " + ", ".join(eksik)) if eksik else ""


# ---------------------------------------------------------------- biçim
def _sure(t: float, simdi: float) -> str:
    kalan = max(0, int(t - simdi))
    if kalan < 24 * 3600:
        sa, dk = divmod(kalan // 60, 60)
        return f"{sa} sa {dk} dk" if sa else f"{dk} dk"
    lt = time.localtime(t)
    gun = _GUNLER[lt.tm_wday] if kalan < 6 * 86400 else f"{lt.tm_mday:02d}.{lt.tm_mon:02d}"  # hafta içi adı belirsizleşmesin
    return f"{gun} {lt.tm_hour:02d}:{lt.tm_min:02d}"


def _isaret(p: float) -> str:
    return "🔴" if p >= KIRMIZI else "🟡" if p >= SARI else "🟢"


def bicimle(kaynaklar: list[Kaynak], hatalar: list[tuple[str, str]], simdi: float,
            baglisiz: list[tuple[str, str]] | None = None, notlar: list[str] | None = None) -> str:
    lt = time.localtime(simdi)
    bolumler = [f"📊 Kotalar (kullanılan) · {lt.tm_hour:02d}:{lt.tm_min:02d}"]
    for k in kaynaklar:
        satirlar = [k.ad]
        for p in k.pencereler:
            if p.yuzde is None:
                satirlar.append(f"⚪ {p.ad}: okunamadı ({p.hata or 'veri yok'})")
                continue
            s = f"{_isaret(p.yuzde)} {p.ad}: %{int(p.yuzde)}"  # aşağı yuvarlanır: %94,7 sarı kalır, %94 yazar
            if p.ek:
                s += f" ({p.ek})"
            if p.sifirlanma:
                s += f" · yenilenme {_sure(p.sifirlanma, simdi)}"
            satirlar.append(s)
        bolumler.append("\n".join(satirlar))
    for ad, neden in hatalar:
        bolumler.append(f"⚠️ {ad}: okunamadı ({neden})")
    if len(bolumler) == 1:
        bolumler.append("Okunabilen kota kaynağı yok.")
    if baglisiz:
        bolumler.append("⚪ bağlı değil: " + "; ".join(f"{ad} ({neden})" for ad, neden in baglisiz))
    bolumler += [n for n in (notlar or []) if n]
    return "\n\n".join(bolumler)


def kota_metni(okuyucular: dict, sira: list[str], simdi: float | None = None, sure: float = 25,
               notlar: list[str] | None = None) -> str:
    """Kaynakları paralel okur; biri yavaşsa ya da bozuksa diğerleri yine gösterilir."""
    sonuc: dict[str, object] = {}

    def oku(ad):
        try:
            sonuc[ad] = okuyucular[ad]()
        except Yapilandirilmamis as e:
            sonuc[ad] = e
        except KotaHata as e:
            sonuc[ad] = e
        except Exception as e:  # noqa: BLE001 — bir kaynağın beklenmedik hatası mesajı düşürmesin
            sonuc[ad] = KotaHata(f"beklenmedik {type(e).__name__}")

    adlar = list(dict.fromkeys(a for a in sira if a in okuyucular))
    isler = [threading.Thread(target=oku, args=(a,), daemon=True, name=f"kota-{a}") for a in adlar]
    for t in isler:
        t.start()
    son = time.monotonic() + sure
    for t in isler:
        t.join(max(0.0, son - time.monotonic()))
    kaynaklar, hatalar, baglisiz = [], [], []
    for a in adlar:
        r = sonuc.get(a, KotaHata("zaman aşımı"))
        if isinstance(r, Kaynak):
            kaynaklar.append(r)
        elif isinstance(r, KotaHata):
            hatalar.append((a, str(r)))
        elif isinstance(r, Yapilandirilmamis):
            baglisiz.append((a, str(r) or "giriş/kimlik yok"))
    bilinmeyen = [a for a in dict.fromkeys(sira) if a not in okuyucular]
    if bilinmeyen:
        hatalar += [(a, "bilinmeyen kaynak adı (kota_kaynaklari)") for a in bilinmeyen]
    return bicimle(kaynaklar, hatalar, time.time() if simdi is None else simdi, baglisiz, notlar)


def ayardan_metin(ayar: dict, gruplar=None) -> str:
    """`gruplar`: model seçicideki gruplar (verilirse kota karşılığı olmayanlar bir satırda söylenir)."""
    okuyucular = {
        "claude": claude,
        "opencode-go": opencode_go,
        "evren": lambda: evren(taban=ayar.get("evren_base") or ""),
        "agy": agy,
        "codex": lambda: codex(),
    }
    sira = kaynak_sirasi(ayar)
    notlar = []
    if gruplar:
        try:
            ev = set(ayar["evren_hesaplari"]) if isinstance(ayar.get("evren_hesaplari"), list) else \
                set(evren_hesaplari(taban=ayar.get("evren_base") or None))
        except Exception:  # noqa: BLE001
            ev = set()
        notlar.append(kapsam_notu(gruplar, sira, ev))
    return kota_metni(okuyucular, sira, notlar=notlar)
