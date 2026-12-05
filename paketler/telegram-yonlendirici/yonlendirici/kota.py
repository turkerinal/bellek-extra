"""/kota: abonelik ve API kotalarını tek mesajda gösterir. LLM çağrısı yapmaz; her kaynak kendi kullanım ucundan
okunur (OpenChamber'ın Kullanım sayfasıyla aynı kaynaklar). Kimlik bilgileri yalnız okunur, yenilenmez, günlüğe
yazılmaz; Authorization başlığı yönlendirmeyle başka adrese taşınmaz.

Kaynaklar (yapılandırılmamış olan sessizce atlanır):
  claude      ~/.claude/.credentials.json (Claude Code girişi) → api.anthropic.com/api/oauth/usage
  opencode-go OpenCode kimlik deposu: Console girişi (opencode) ya da Go API anahtarı (opencode-go)
  evren       OpenCode ayarındaki EvrenLLM hesapları → <evren_base>/quota (günlük token kotası)
  agy         Antigravity CLI'nin kendi `/usage` komutu (Google OAuth'una dokunulmaz)
"""

from __future__ import annotations

import json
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

from . import karar

CLAUDE_URL = "https://api.anthropic.com/api/oauth/usage"
GO_KONSOL_URL = "https://opencode.ai/console/api/go/status"
GO_ANAHTAR_URL = "https://opencode.ai/zen/go/v1/usage"
GO_KONSOL_SUNUCU = "https://opencode.ai/console"
KAYNAKLAR = ("claude", "opencode-go", "evren", "agy")
ZAMAN_ASIMI = 15
SARI, KIRMIZI = 80, 95  # evren-kota ile aynı eşikler
_GUNLER = ("Pzt", "Sal", "Çar", "Per", "Cum", "Cmt", "Paz")


class KotaHata(Exception):
    """Kaynak yapılandırılmış ama okunamadı (kullanıcıya gösterilir; anahtar içermez)."""


class Yapilandirilmamis(Exception):
    """Kaynağın kimliği yok: mesajda hiç görünmez."""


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
_ACICI = urllib.request.build_opener(karar._YonlendirmeYok)


def ag_get(url: str, basliklar: dict) -> tuple[int, object]:
    h = {"Accept": "application/json", "User-Agent": "telegram-yonlendirici", **basliklar}
    try:
        with _ACICI.open(urllib.request.Request(url, headers=h), timeout=ZAMAN_ASIMI) as r:
            govde = r.read()
            durum = r.status
    except urllib.error.HTTPError as e:
        return e.code, None
    except (urllib.error.URLError, TimeoutError, OSError) as e:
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
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if f == f and f >= 0 else None


def _zaman(v) -> float | None:
    if isinstance(v, (int, float)):
        return v / 1000 if v > 1e11 else float(v)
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
    db = karar._opencode_db()
    if not db.is_file():
        return None
    try:
        conn = sqlite3.connect(f"file:{urllib.parse.quote(str(db))}?mode=ro", uri=True, timeout=5)
        try:
            row = conn.execute("SELECT value FROM credential WHERE integration_id=? AND IFNULL(active,1)=1 "
                               "ORDER BY time_updated DESC LIMIT 1", (entegrasyon,)).fetchone()
        finally:
            conn.close()
        val = json.loads(row[0]) if row else None
    except (sqlite3.Error, ValueError, OSError):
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
    anahtar = anahtar or karar.evren_anahtari
    hesaplar = hesaplar if hesaplar is not None else karar.evren_hesaplari(taban=taban)
    if not hesaplar or not taban:
        raise Yapilandirilmamis()
    url = taban.rstrip("/") + "/quota"
    pen = []
    for h in hesaplar:
        k = anahtar(h)
        if not k:
            pen.append(Pencere(h, None, None, hata="anahtar yok"))
            continue
        try:
            q = _json(ag, url, {"Authorization": f"Bearer {k}"})
            sinir, kul = _sayi(q.get("daily_limit_tokens")), _sayi(q.get("daily_used_tokens"))
            if not sinir or kul is None:
                raise KotaHata("kota alanı yok")
            pen.append(Pencere(h, _sinirla(kul / sinir * 100), _zaman(q.get("daily_reset_at")),
                               ek=f"{_token(kul)} / {_token(sinir)}"))
        except KotaHata as e:
            pen.append(Pencere(h, None, None, hata=str(e)))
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
    dizin.mkdir(parents=True, exist_ok=True)
    try:
        p = subprocess.run([yol, "--sandbox", "-p", "/usage"], cwd=dizin, stdin=subprocess.DEVNULL,
                           capture_output=True, text=True, errors="replace", timeout=sure)
    except subprocess.TimeoutExpired:
        raise KotaHata("agy zaman aşımına uğradı") from None
    except OSError as e:
        raise KotaHata(f"agy çalıştırılamadı ({type(e).__name__})") from None
    if p.returncode != 0:
        raise KotaHata((p.stderr or p.stdout or "agy hata verdi").strip().splitlines()[0][:160])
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


def bicimle(kaynaklar: list[Kaynak], hatalar: list[tuple[str, str]], simdi: float) -> str:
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
    return "\n\n".join(bolumler)


def kota_metni(okuyucular: dict, sira: list[str], simdi: float | None = None, sure: float = 25) -> str:
    """Kaynakları paralel okur; biri yavaşsa ya da bozuksa diğerleri yine gösterilir."""
    sonuc: dict[str, object] = {}

    def oku(ad):
        try:
            sonuc[ad] = okuyucular[ad]()
        except Yapilandirilmamis:
            sonuc[ad] = None
        except KotaHata as e:
            sonuc[ad] = e
        except Exception as e:  # noqa: BLE001 — bir kaynağın beklenmedik hatası mesajı düşürmesin
            sonuc[ad] = KotaHata(f"beklenmedik {type(e).__name__}")

    adlar = [a for a in sira if a in okuyucular]
    isler = [threading.Thread(target=oku, args=(a,), daemon=True, name=f"kota-{a}") for a in adlar]
    for t in isler:
        t.start()
    son = time.monotonic() + sure
    for t in isler:
        t.join(max(0.0, son - time.monotonic()))
    kaynaklar, hatalar = [], []
    for a in adlar:
        r = sonuc.get(a, KotaHata("zaman aşımı"))
        if isinstance(r, Kaynak):
            kaynaklar.append(r)
        elif isinstance(r, KotaHata):
            hatalar.append((a, str(r)))
    return bicimle(kaynaklar, hatalar, time.time() if simdi is None else simdi)


def ayardan_metin(ayar: dict) -> str:
    okuyucular = {
        "claude": claude,
        "opencode-go": opencode_go,
        "evren": lambda: evren(taban=ayar.get("evren_base") or ""),
        "agy": agy,
    }
    return kota_metni(okuyucular, list(ayar.get("kota_kaynaklari") or KAYNAKLAR))
