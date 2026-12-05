"""Yönlendirme kararı: kurallar önce, karar modeli sonra.

Sıra (ilk tutan kazanır):
  1. Telegram'da bir bot mesajına "yanıtla" ile yazıldıysa → o mesajın oturumu (kesin).
  2. Kilit açıksa (/kilit) → aktif oturum.
  3. Kısa onay/devam mesajı (tamam, ok, devam, evet, 1, 👍 …) ve aktif oturum varsa → aktif oturum.
     (Ölçüm: clef bu mesajlarda %50-57 ile sınırda kalıyor; kural daha güvenilir.)
  4. Aday yoksa → yeni oturum.
  5. Karar modeli (tek "choice" sorusu; seçenekler s1..sN + yeni). Olasılık eşiğin altındaysa belirsiz.

Karar modeli zinciri: Evren System One (`/v1/systemone`, clef; hesaplar sırayla) → OpenCode
`generate/decisions` (opencode-go karar modelleri). Biri hata verirse sonrakine geçilir; hepsi hata verirse
`KararHatasi` (bot kullanıcıya düğmelerle sorar).
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

from .adaylar import Aday

YENI = "yeni"

TALIMAT = ("Kullanıcının yeni mesajı hangi sohbete gönderilmeli? Kısa onay/devam mesajları (tamam, ok, devam) "
           "AKTİF SOHBET'e gider. Mesaj açık sohbetlerden birinin konusunu sürdürüyorsa onu seç; hiçbirine "
           "uymuyorsa yeni seç.")
YENI_TANIM = "Mesaj yukarıdaki sohbetlerin hiçbirine ait değil; yeni bir konu."

_KISA = re.compile(
    r"^\s*(tamam(dır)?|tmm|ok(ey)?|okay|olur|peki|evet|hayır|hayir|yok|devam( et| edelim)?|aynen|anladım|"
    r"teşekkürler|teşekkür ederim|sağ ?ol|eyvallah|güzel|harika|süper|onay(lıyorum)?|onaylandı|yap|uygula|"
    r"başla|evet yap|[0-9a-dA-D]|[0-9]+\.?|👍|✅|🙏|👌)[\s.!,]*$", re.IGNORECASE)


def kisa_onay_mi(metin: str) -> bool:
    return bool(_KISA.match(metin or ""))


class KararHatasi(Exception):
    pass


@dataclass
class Karar:
    hedef: str  # oturum kimliği ya da YENI
    olasilik: float
    kaynak: str  # "yanıt", "kilit", "kısa onay", "aday yok", "clef@<hesap>", ...
    olasiliklar: dict = field(default_factory=dict)  # hedef -> olasılık
    belirsiz: bool = False
    sure: float = 0.0


def durum_metni(mesaj: str, adaylar: list[Aday], aktif: str | None) -> tuple[str, dict[str, str], dict[str, str]]:
    """Karar modeline gidecek durum metni, seçenek etiketleri→tanım, etiket→oturum kimliği."""
    etiket_oturum: dict[str, str] = {}
    kriter: dict[str, str] = {}
    aktif_etiket = None
    for i, a in enumerate(adaylar, 1):
        e = f"s{i}"
        etiket_oturum[e] = a.id
        tanim = a.tanim or "(özet yok)"
        kriter[e] = f"'{a.baslik}' sohbetinin devamı: {tanim}"
        if a.id == aktif:
            aktif_etiket = e
    kriter[YENI] = YENI_TANIM
    etiket_oturum[YENI] = YENI
    satirlar = []
    if aktif_etiket:
        satirlar.append(f"AKTİF SOHBET: {aktif_etiket}")
    satirlar.append(f"YENİ MESAJ: {' '.join(mesaj.split())[:1500]}")
    return "\n".join(satirlar), kriter, etiket_oturum


# ---------------- arka uçlar ----------------

def _opencode_db() -> Path:
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share") / "opencode" / "opencode.db"


def _yorumsuz(metin: str) -> str:
    """jsonc → json: dize dışındaki // ve /* */ yorumlarını ve kapanıştan önceki fazla virgülü atar."""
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
    return re.sub(r",(\s*[}\]])", r"\1", "".join(cikti))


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
        val = json.loads(row[0]) if row else {}
    except (sqlite3.Error, ValueError, OSError):
        return ""
    k = val.get("key") if isinstance(val, dict) else None
    return k.strip() if isinstance(k, str) else ""


class _YonlendirmeYok(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):  # Authorization başlığı başka adrese taşınmasın
        return None


_ACICI = urllib.request.build_opener(_YonlendirmeYok)


def evren_karar(base: str, model: str, hesaplar: list[str], durum: str, kriter: dict, post=None,
                anahtar=evren_anahtari) -> tuple[str, dict, str]:
    """Dönüş: (seçilen etiket, etiket→olasılık, kullanılan hesap)."""
    govde = {"model": model, "lang": "tr", "state": durum,
             "questions": {"hedef": {"type": "choice", "instructions": TALIMAT, "criteria": kriter}}}
    son = "hesap yok"
    for h in hesaplar:
        k = anahtar(h)
        if not k:
            son = f"{h}: anahtar yok"
            continue
        try:
            if post:
                yanit = post(h, govde)
            else:
                istek = urllib.request.Request(base.rstrip("/") + "/systemone", data=json.dumps(govde).encode(),
                                               method="POST", headers={"Authorization": f"Bearer {k}",
                                                                       "Content-Type": "application/json"})
                with _ACICI.open(istek, timeout=30) as r:
                    yanit = json.load(r)
            c = ((yanit.get("answers") or {}).get("hedef") or {})
            secim, olas = c.get("choice"), c.get("probabilities") or {}
            if secim not in kriter or not isinstance(olas, dict):
                raise ValueError("geçersiz yanıt")
            return secim, {e: float(olas.get(e, 0.0)) for e in kriter}, h
        except urllib.error.HTTPError as e:
            son = f"{h}: HTTP {e.code}"
        except Exception as e:  # noqa: BLE001
            son = f"{h}: {type(e).__name__}"
    raise KararHatasi(f"evren/{model}: {son}")


def opencode_karar(oc, dizin: str, model: dict, durum: str, kriter: dict) -> tuple[str, dict, str]:
    soru = {"type": "choice", "name": "hedef", "instructions": TALIMAT,
            "choices": [{"value": e, "description": t} for e, t in kriter.items()]}
    try:
        veri = oc.karar(dizin, model, durum, [soru])
    except Exception as e:  # noqa: BLE001
        raise KararHatasi(f"opencode/{model.get('id')}: {str(e)[:160]}") from None
    c = (veri.get("answers") or [{}])[0]
    secim = c.get("choice")
    olas = {p.get("value"): float(p.get("probability", 0)) for p in c.get("probabilities") or []}
    if secim not in kriter:
        raise KararHatasi(f"opencode/{model.get('id')}: geçersiz yanıt ({c.get('type')})")
    return secim, {e: olas.get(e, 0.0) for e in kriter}, model.get("id", "?")


# ---------------- karar ----------------

def karar_ver(mesaj: str, adaylar: list[Aday], aktif: str | None, ayar: dict, oc=None,
              yanit_oturumu: str | None = None, kilitli: bool = False, evren_post=None,
              evren_anahtar=evren_anahtari, evren_hesap_bul=evren_hesaplari) -> Karar:
    ids = {a.id for a in adaylar}
    if yanit_oturumu:
        return Karar(yanit_oturumu, 1.0, "yanıt")
    if kilitli and aktif:
        return Karar(aktif, 1.0, "kilit")
    if aktif and aktif in ids and kisa_onay_mi(mesaj):
        return Karar(aktif, 1.0, "kısa onay")
    if not adaylar:
        return Karar(YENI, 1.0, "aday yok")

    durum, kriter, etiket_oturum = durum_metni(mesaj, adaylar, aktif)
    hatalar = []
    t0 = time.monotonic()
    for adim in ayar["karar_zinciri"]:
        try:
            if adim["tur"] == "evren":
                hesaplar = adim.get("hesaplar") or evren_hesap_bul(taban=ayar["evren_base"])
                secim, olas, kim = evren_karar(ayar["evren_base"], adim["model"], hesaplar, durum, kriter,
                                               post=evren_post, anahtar=evren_anahtar)
                kaynak = f"{adim['model']}@{kim}"
            elif adim["tur"] == "opencode":
                if oc is None:
                    raise KararHatasi("opencode istemcisi yok")
                model = {"providerID": adim["providerID"], "id": adim["id"]}
                secim, olas, kim = opencode_karar(oc, ayar["dizinler"][0], model, durum, kriter)
                kaynak = f"{adim['providerID']}/{kim}"
            else:
                raise KararHatasi(f"bilinmeyen karar türü: {adim.get('tur')}")
        except KararHatasi as e:
            hatalar.append(str(e))
            continue
        hedef_olas = {etiket_oturum[e]: p for e, p in olas.items()}
        hedef = etiket_oturum[secim]
        p = hedef_olas.get(hedef, 0.0)
        return Karar(hedef, p, kaynak, hedef_olas, belirsiz=p < float(ayar["esik"]), sure=time.monotonic() - t0)
    raise KararHatasi("; ".join(hatalar) or "karar zinciri boş")
