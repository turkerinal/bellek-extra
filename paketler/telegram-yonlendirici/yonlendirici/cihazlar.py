"""İki cihaz ayarı, ileti/düğme etiketleri ve cihazlar arası iş/ileti.

Taşıma bellek'in kasa kutusudur (`bellek kutu`, S-198): özel GitHub kasası üzerinden, imzalı ve SSH'siz. Cihazlar ayrı
ağlarda olabilir. Bu modül yalnız yerel `bellek kutu` komutunu çağırır; ağ işini kutu servisi yapar.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import time
from datetime import datetime

from . import ayar as A
from .telegram import Telegram

ISARET = "🖥 "
_AD = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,31}")
AJANLAR = ("claude", "codex", "opencode", "agy")
SON_DURUMLAR = ("bitti", "hata", "reddedildi", "zaman_asimi", "cakisma", "inceleme", "kesildi", "iptal", "suresi_doldu")
DURUM_ADI = {"bekliyor": "⏳ sırada", "alindi": "📥 alındı", "suruyor": "▶️ sürüyor", "bitti": "✅ bitti", "hata": "❌ hata",
             "reddedildi": "⛔ kabul edilmedi", "zaman_asimi": "⌛ zaman aşımı", "cakisma": "⚠️ çakışma",
             "inceleme": "👀 incelemenizi bekliyor", "kesildi": "⚠️ yarıda kesildi", "iptal": "⏹ iptal edildi",
             "suresi_doldu": "⌛ süresi doldu, yapılmadı"}
IS_RE = re.compile(r"^İş: (\d{4}-\d{2}-\d{2}-\d{4}-[a-z0-9._-]{1,101})$", re.M)


class CihazHata(Exception):
    pass


def iki_cihaz(ayar: dict) -> dict | None:
    """Doğrulanmış `iki_cihaz` ayarı; blok yoksa None (tek cihaz, eski davranış)."""
    c = ayar.get("iki_cihaz")
    if c is None:
        return None
    if not isinstance(c, dict) or c.get("rol") not in ("ana", "yedek"):
        raise ValueError("ayar: iki_cihaz.rol 'ana' ya da 'yedek' olmalı")
    for alan in ("ad", "es_ad"):
        if not isinstance(c.get(alan), str) or not _AD.fullmatch(c[alan]):
            raise ValueError(f"ayar: iki_cihaz.{alan} geçersiz (harf, rakam, . _ -)")
    if c["ad"] == c["es_ad"]:
        raise ValueError("ayar: iki_cihaz.ad ile es_ad aynı olamaz")
    if c.get("ajan", "claude") not in AJANLAR:
        raise ValueError(f"ayar: iki_cihaz.ajan şunlardan biri olmalı: {', '.join(AJANLAR)}")
    if c["rol"] == "yedek":
        s = c.get("sohbet")
        if not isinstance(s, dict) or not A._tam_sayi(s.get("chat_id")) or not A._tam_sayi(s.get("user_id")):
            raise ValueError("ayar: iki_cihaz.sohbet {chat_id, user_id} olmalı (yedek kendisi eşleşemez)")
    kasa = os.path.expanduser(str(ayar.get("bellek_vault") or (ayar.get("dizinler") or [""])[0]))
    return {**c, "ajan": c.get("ajan", "claude"), "bellek": os.path.join(kasa, "bellek")}


def kutu_cihazi(ayar: dict) -> dict | None:
    """`iki_cihaz` ayarı olmadan (tek bot) iş verilebilecek cihazlar: `bellek kutu`da eşleşmiş olanlar. Yoksa None.
    Nöbeti açmaz; yalnız iş vermeye ve izlemeye yarar."""
    kasa = os.path.expanduser(str(ayar.get("bellek_vault") or (ayar.get("dizinler") or [""])[0]))
    c = {"rol": "tek", "ajan": "claude", "bellek": os.path.join(kasa, "bellek")}
    if not kasa or not os.path.isfile(c["bellek"]):
        return None
    d = durum(c)
    esler = [e["ad"] for e in d.get("esler") or [] if isinstance(e.get("ad"), str) and _AD.fullmatch(e["ad"])]
    return {**c, "ad": (d.get("bu") or {}).get("ad") or "bu cihaz", "es_ad": esler[0], "esler": esler} if esler else None


def es_adlari(cihaz: dict) -> list[str]:
    return cihaz.get("esler") or [cihaz["es_ad"]]


OTURUM = re.compile(r"ot-([A-Za-z0-9][A-Za-z0-9._-]{0,31})-([a-f0-9]{12})")
ARAC = {"opencode": "OpenCode", "claude": "Claude Code", "codex": "Codex", "agy": "agy"}


def okuma_adlari(c, d):
    """Nöbetin tek eşini değiştirmeden diğer eşlerin de özetlerini oku."""
    return list(dict.fromkeys([*es_adlari(c), *(e["ad"] for e in d.get("esler", [])
                                                  if _AD.fullmatch(e.get("ad") or ""))]))


def sure(sn):
    return f"{sn} sn" if sn < 60 else f"{sn // 60} dk" if sn < 3600 else f"{sn // 3600} sa {sn % 3600 // 60} dk"


def oturumlar(d, ad):
    es = next((e for e in d.get("esler", []) if e.get("ad") == ad), {})
    yas = es.get("oturum_sn")
    if type(yas) is not int or yas < 0:
        return "oturum özeti yok", []
    taze = es.get("acik") and yas < 660
    rows = []
    for r in es.get("oturumlar") or []:
        if not isinstance(r, dict) or r.get("arac") not in ARAC or not re.fullmatch("[a-f0-9]{12}", r.get("id") or ""):
            continue
        durum = r["durum"]
        if durum == "çalışıyor" and (not taze or r["son_sn"] >= 600):
            durum = "bilinmiyor"
        rows.append({**r, "id": f"ot-{ad}-{r['id']}", "arac": ARAC[r["arac"]], "durum": durum,
                     "zaman": f"son etkinlik {sure(r['son_sn'])} önce", "sure": sure(r["sure"])})
    return f"özet {sure(yas)} önce" + ("" if taze else " (bayat)"), rows


def ad_bul(cihaz: dict, ad: str) -> str | None:
    """Yazılan ad (büyük/küçük harf fark etmez) → cihazın asıl adı."""
    return next((a for a in (cihaz["ad"], *es_adlari(cihaz)) if a.lower() == ad.lower()), None)


class CihazTelegram(Telegram):
    """Giden düğmelere cihaz harfi, yedeğin iletilerine cihaz adı ekler; gelen basışın sahibi böyle bilinir."""

    def __init__(self, token: str, cihaz: dict, **ek):
        super().__init__(token, **ek)
        self._onek = f"{ISARET}{cihaz['ad']}\n" if cihaz["rol"] == "yedek" else ""
        self._harf = cihaz["rol"][0]

    def _etiketle(self, dugmeler):
        return [[{**d, "callback_data": f"{self._harf}~{d['callback_data']}"} if "callback_data" in d else d
                 for d in satir] for satir in dugmeler] if isinstance(dugmeler, list) and dugmeler else dugmeler

    def gonder(self, chat_id, metin, yanitla=None, dugmeler=None):
        return super().gonder(chat_id, self._onek + (metin or ""), yanitla=yanitla, dugmeler=self._etiketle(dugmeler))

    def duzenle(self, chat_id, mesaj_id, metin, dugmeler=None):
        return super().duzenle(chat_id, mesaj_id, self._onek + (metin or ""), dugmeler=self._etiketle(dugmeler))


def dugme_sahibi(veri: str) -> tuple[str, str]:
    """callback_data → (rol, etiketsiz veri). Etiketsiz düğme ana cihazındır (bellek'in ve eski sürümün düğmeleri)."""
    if veri[:2] == "y~":
        return "yedek", veri[2:]
    return "ana", veri[2:] if veri[:2] == "a~" else veri


# -------------------------------------------------------------------- kasa kutusu
def _kutu(cihaz: dict, *argv: str, girdi: str = "", sure: float = 40) -> str:
    try:
        p = subprocess.run([cihaz["bellek"], "kutu", *argv], input=girdi, capture_output=True, text=True, errors="replace",
                           timeout=sure, cwd=os.path.dirname(cihaz["bellek"]) or None)
    except subprocess.TimeoutExpired:
        raise CihazHata(f"bellek kutu {sure:g} sn içinde yanıt vermedi") from None
    except OSError as e:
        raise CihazHata(f"bellek kutu çalıştırılamadı ({type(e).__name__})") from None
    if p.returncode:
        raise CihazHata(" ".join(p.stderr.split())[-300:].removeprefix(f"bellek kutu {argv[0]}: ") or f"çıkış {p.returncode}")
    return p.stdout


def _json(metin: str, tur):
    try:
        v = json.loads(metin)
    except ValueError:
        v = None
    if not isinstance(v, tur):
        raise CihazHata("bellek kutu beklenmeyen yanıt verdi")
    return v


def durum(cihaz: dict) -> dict:
    """{"esler": [...], "isler": [...], "hata", "izle"}; ağa çıkmaz."""
    return _json(_kutu(cihaz, "durum", "--json"), dict)


def is_ver(cihaz: dict, kime: str, metin: str, *, baslik: str = "", ajan: str = "", proje: str = "", anahtar: str = "",
           devam: str = "") -> dict:
    return _json(_kutu(cihaz, "ver", kime, "--json", "--metin", "-", "--ajan", ajan or cihaz["ajan"],
                       *(x for a, d in (("baslik", baslik), ("proje", proje), ("anahtar", anahtar), ("devam", devam)) if d
                         for x in (f"--{a}={d}",)), girdi=metin), dict)


def is_durdur(cihaz: dict, iid: str) -> None:
    _kutu(cihaz, "iptal", iid)


def soylendi(cihaz: dict, iid: str, durum_: str) -> None:
    _kutu(cihaz, "bildirildi", iid, "--durum", durum_)


def guncelleme_ilet(cihaz: dict, u: dict) -> None:
    _kutu(cihaz, "ilet", cihaz["es_ad"], "--anahtar", str(u["update_id"]), "--metin", "-", girdi=json.dumps(u, ensure_ascii=False))


def es_acik(cihaz: dict, d: dict) -> bool:
    return any(e.get("ad") == cihaz["es_ad"] and e.get("acik") for e in d.get("esler") or [])


def gorulme(cihaz: dict, d: dict) -> str:
    e = next((e for e in d.get("esler") or [] if e.get("ad") == cihaz["es_ad"]), None)
    if e is None:
        return "eşleşmemiş (bellek kutu es-ekle)"
    sn = e.get("gorulme_sn")
    son = "henüz haber gelmedi" if sn is None else f"son haber {int(sn // 60)} dk önce" if sn >= 60 else "az önce haber verdi"
    return f"{'açık' if e.get('acik') else 'kapalı ya da erişilemez'}, {son}"


def gecen(zaman, bicim) -> str:
    """Kutu kaydındaki ISO zamandan bu yana geçen süre; okunamazsa boş."""
    try:
        return bicim(time.time() - datetime.fromisoformat(str(zaman)).timestamp())
    except ValueError:
        return ""


def is_satiri(r: dict) -> str:
    ad = "❓ kararınız bekleniyor" if r.get("sorular") else DURUM_ADI.get(r['durum'], r['durum'])
    return (f"{ad} · {ISARET}{r['yapan_ad']} · {r['ajan']}"
            f"{' · #' + r['proje'] if r.get('proje') else ''}\n{r['baslik']}\nİş: {r['id']}")


def is_bul(d: dict, iid: str) -> dict:
    """Tam kimlik ya da sondaki 6 haneli kısa ad."""
    r = [x for x in d.get("isler") or [] if x["id"] == iid or (len(iid) == 6 and x["id"].endswith("-" + iid))]
    if len(r) != 1:
        raise CihazHata(f"böyle bir iş yok: {iid}")
    return r[0]


def surdur(cihaz: dict, r: dict, metin: str, anahtar: str = "") -> dict:
    """Bitmiş işin devamı, işi yapan cihazda. Projeli iş kendi dalından sürer."""
    if r["durum"] not in SON_DURUMLAR:
        raise CihazHata(f"iş {r['yapan_ad']} üzerinde henüz bitmedi; bitince yanıtlayın ya da durdurun")
    devam = r["id"] if r.get("dal") else ""
    if not devam:
        metin = f"Önceki iş: {r['baslik']}\nÖnceki yanıtın:\n{(r.get('ozet') or '')[:4000]}\n\nKullanıcının yeni mesajı:\n{metin}"
    return is_ver(cihaz, r["yapan_ad"], metin, baslik=r["baslik"], ajan=r["ajan"], proje=r.get("proje") or "", anahtar=anahtar,
                  devam=devam)


def coz(cihaz: dict, r: dict) -> dict:
    """Çakışan ya da testi geçmeyen işi bir kez daha dener (aynı düğmeye iki kez basmak ikinci iş açmaz)."""
    return surdur(cihaz, r, f"'{r['baslik']}' işi birleştirilemedi. Değişiklikler bu dalda. Çakışma işaretleri varsa iki tarafın "
                            f"amacını koruyarak çöz; test kaldıysa nedenini düzelt.\n\nSonuç:\n{(r.get('ozet') or '')[:3000]}",
                  anahtar=f"coz:{r['id'][-40:]}")


# -------------------------------------------------------------------- öteki cihazdan gelen güncellemeler
def gelen_dizini():
    return A.DURUM_DIZINI / "gelen"


def gelen_yaz(u) -> int:
    """Güncellemeyi yerel sıraya koyar. Aynı update_id bir kez durur."""
    if not isinstance(u, dict) or not A._tam_sayi(u.get("update_id")) or u["update_id"] < 0:
        raise ValueError("güncelleme değil")
    d = gelen_dizini()
    d.mkdir(parents=True, exist_ok=True, mode=0o700)
    A._atomik_yaz(d / f"{u['update_id']}.json", json.dumps(u, ensure_ascii=False))
    return u["update_id"]


def gelenleri_al(cihaz: dict) -> int:
    """Kutudaki iletileri yerel sıraya taşır; sıraya yazılmadan "gördüm" denmez."""
    n = 0
    for i in _json(_kutu(cihaz, "gelen"), list):
        try:
            gelen_yaz(i.get("veri"))
            n += 1
        except ValueError:
            pass  # bozuk ileti kutuda dönüp durmasın
        _kutu(cihaz, "gordu", i["kimden"], "--anahtar", i["anahtar"])
    return n
