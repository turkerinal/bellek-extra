"""İş kademeleri (hafif, orta, güçlü): kasadaki `bellek model` komutunu çalıştırır, çıktısını denetler, metni kurar.

Model çağırmaz. Motorun her alanı doğrulanır; tanınmayan biçim atlanır ya da tek satırlık hataya dönüşür.
"""

import json
import math
import os
import re
import subprocess
from pathlib import Path

from .pano import _guvenilir

ZAMAN_ASIMI_SN = 120  # döküm yoksa komut önce araçları tarar; olağan yanıt bir saniyeden kısadır
YOKLAMA_SN = 20 * 3600  # öneri bildirimi için "günde bir" (pencere dışına kaymasın diye 24 saatten kısa)
KADEMELER = {"hafif": "Hafif", "orta": "Orta", "guclu": "Güçlü"}
_DURUM = {"yok": "kurulu değil ya da listede yok", "giris": "giriş gerekli", "kota": "kota dolu",
          "engel": "kullanılamıyor", "bilinmiyor": "durumu bilinmiyor"}
_REF = re.compile(r"^(claude|codex|agy|opencode):([^\s#]+(?:#[^\s#]+)*?)(?:#([A-Za-z0-9._-]{1,20}))?$")
_KIMLIK = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,120}$")
_KASA_UYARISI = "⚠️ İş modelleri için bellek_vault ayarında güvenilir bir kasa belirtin ve izinlerini kontrol edin."
_OKUNAMADI = "⚠️ İş modelleri okunamadı. Bellek kurulumunu kontrol edin."
_ESKI_MOTOR = "ℹ️ Bu bellek sürümünde iş modelleri yok. Kullanmak için bellek motorunu güncelleyin."


class Hata(Exception):
    """İletisi kullanıcıya gösterilebilir."""


def kalici_istek(metin: str):
    """Yalnız bağımsız bir tercih cümlesi; onay gelmeden tabloya yazılmaz."""
    s = metin.lower().replace("̇", "").strip().rstrip(".! ")
    if re.search(r"bu (?:iş|görev|sefer)|tek sefer|şimdilik|sadece|yalnız|geçici|değiştirme|kullanma", s):
        return None
    m = re.fullmatch(r"(?P<once>bundan sonra |her zaman |hep |daima |kalıcı olarak |kalıcı )?"
                     r"(?P<ad>hafif|orta|güçlü|guclu|basit işler|alt ajanlar(?: ve basit işler)?|yönetici(?: ajan)?)"
                     r"(?P<tur> kademe(?:de|yi|ye|si(?:nde|ni|ne)?)?| işler(?:de(?:ki)?)?| modeli| tercihim)?(?: için)?[,: ]+"
                     r"(?P<sonra>hep |her zaman |daima |bundan sonra |kalıcı olarak )?"
                     r"(?P<secim>.+?)(?P<fiil> kalıcı olsun| olarak kaydet| olarak ayarla| kullan| olsun| seç| yap)?", s)
    if not m or not (m["once"] or m["sonra"] or m["fiil"] in (" kalıcı olsun", " olarak kaydet", " olarak ayarla")
                     or m["tur"] in (" tercihim", " kademeyi", " kademesini")
                     or (m["fiil"] == " olsun" and (m["tur"] or "").startswith((" kademe", " modeli")))):
        return None
    ad = m["ad"]
    k = "orta" if ad == "orta" else "guclu" if ad.startswith(("güçlü", "guclu", "yönetici")) else "hafif"
    return k, re.split(r" +(?:veya|ya da) +", m["secim"])


def soz_hedefi(ad, modeller, varyantlar):
    def sade(s):
        return re.sub(r"[^a-z0-9]", "", s.lower())

    ad = re.sub(r"\b(?:efor|eforu|eforla|eforda|diyez)\b", " ", ad)
    for soz, efor in (("maks(?:imum)?", "max"), ("düşük", "low"), ("orta", "medium"), ("yüksek", "high")):
        ad = re.sub(rf"\b{soz}\s*$", efor, ad.strip())
    bulunan = set()
    for m in modeller:
        tam = m["providerID"] + "/" + m["id"]
        for v in varyantlar(m) or [""]:
            for isim in (tam, m["id"], m.get("name")):
                if isim and sade(ad) == sade(isim + v):
                    bulunan.add(tam + ("#" + v if v else ""))
    if len(bulunan) != 1:
        raise Hata("Belirsiz model veya efor")
    return bulunan.pop()


def kasa_bul(bellek_vault) -> Path:
    if isinstance(bellek_vault, str) and bellek_vault.strip():
        try:
            kasa = Path(bellek_vault).expanduser()
            if _guvenilir(kasa):
                return kasa
        except (OSError, ValueError, RuntimeError):
            pass
    raise Hata(_KASA_UYARISI)


def _metin(deger, sinir: int = 200) -> str:
    if not isinstance(deger, str):
        return ""
    s = " ".join("".join(c if c.isprintable() else " " for c in deger).split())
    return s if len(s) <= sinir else s[:sinir - 1] + "…"


def _liste(deger) -> list:
    return [x for x in deger if isinstance(x, dict)] if isinstance(deger, list) else []


def calistir(bellek_vault, *arglar: str) -> dict:
    """`./bellek model … --json`; başarıda JSON nesnesi, yoksa Hata."""
    kasa = kasa_bul(bellek_vault)
    try:
        p = subprocess.run(["./bellek", "model", *arglar, "--json"], cwd=kasa,
                           env=dict(os.environ, BELLEK_VAULT=str(kasa)), stdin=subprocess.DEVNULL,
                           stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=ZAMAN_ASIMI_SN)
        if p.returncode == 2 and not p.stdout.strip():  # komutu tanımayan motor (argparse)
            raise Hata(_ESKI_MOTOR)
        veri = json.loads(p.stdout)
    except subprocess.TimeoutExpired:
        raise Hata("⏳ Bellek zaman aşımına uğradı. Lütfen yeniden deneyin.") from None
    except (OSError, ValueError, RecursionError):
        raise Hata(_OKUNAMADI) from None
    if not isinstance(veri, dict):
        raise Hata(_OKUNAMADI)
    if p.returncode or veri.get("ok") is False:
        raise Hata("⚠️ " + _metin(veri.get("metin"), 400) if _metin(veri.get("metin")) else _OKUNAMADI)
    return veri


def degistir(bellek_vault, *arglar: str) -> str:
    """sec / onayla / reddet / geri / tara; sonuç satırı döner."""
    veri = calistir(bellek_vault, *arglar)
    if veri.get("ok") is not True:
        raise Hata(_OKUNAMADI)
    return "✓ " + (_metin(veri.get("metin"), 400) or "Tamam.")


def _halka(x: dict) -> dict | None:
    """Zincir halkası ya da model satırı; cli, model ve efor yalnız `ref`ten okunur."""
    ref = x.get("ref")
    m = _REF.match(ref) if isinstance(ref, str) and len(ref) <= 200 and ref.isprintable() else None
    if not m:
        return None
    hedef = x.get("hedef")
    if "hedef" in x:
        onek = {"claude": ("claude-agent/", "claude-code/"), "codex": ("openai/",),
                "agy": ("agy/",), "opencode": ("",)}[m[1]]
        if hedef not in [p + ref.split(":", 1)[1] for p in onek]:
            return None
    durum = x.get("durum")
    return {"ref": ref, "hedef": hedef, "cli": m[1], "model": m[2], "efor": m[3] or "", "ad": _metin(x.get("ad"), 60) or m[2],
            "durum": durum if isinstance(durum, str) else "hazir", "not": _metin(x.get("not"), 120),
            "onerilir": x.get("onerilir") is True}


def _halkalar(deger) -> list[dict]:
    return [h for h in map(_halka, _liste(deger)) if h]


def coz(bellek_vault, kademe: str) -> list[dict]:
    veri = calistir(bellek_vault, "coz", kademe)
    if veri.get("kademe") != kademe or not isinstance(veri.get("zincir"), list):
        raise Hata(_OKUNAMADI)
    # Eski/eksik motor çıktısı seçim izni sayılmaz.
    return [h for x in _liste(veri["zincir"])
            if x.get("abonelik") is True and x.get("durum") == "hazir" and (h := _halka(x))
            and (h["cli"] != "opencode" or h["model"].startswith("opencode-go/"))]


def modeller(bellek_vault, kademe: str | None) -> list[dict]:
    veri = calistir(bellek_vault, "liste", *(["--kademe", kademe] if kademe else []))
    if not isinstance(veri.get("modeller"), list):
        raise Hata(_OKUNAMADI)
    return _halkalar(veri["modeller"])


def durum(bellek_vault) -> dict:
    veri = calistir(bellek_vault)
    if not isinstance(veri.get("kademeler"), list):
        raise Hata(_OKUNAMADI)
    zincirler = {k["ad"]: _halkalar(k.get("zincir")) for k in _liste(veri["kademeler"])
                 if isinstance(k.get("ad"), str) and k["ad"] in KADEMELER}
    simdi = {k["ad"]: _halka(k["simdi"]) if isinstance(k.get("simdi"), dict) else None for k in _liste(veri["kademeler"])
             if isinstance(k.get("ad"), str) and "simdi" in k}
    kota = []
    for a in _liste(veri.get("araclar")):
        for k in _liste(a.get("kota")):
            u = k.get("kullanim")
            if type(u) in (int, float) and math.isfinite(u) and 0.8 <= u <= 100:
                kota.append(f"{_metin(k.get('havuz'), 30)} {_metin(k.get('pencere'), 10)} %{u * 100:.0f}")
    oneriler = []
    for o in _liste(veri.get("oneriler")):
        if isinstance(o.get("id"), str) and _KIMLIK.match(o["id"]) and len(oneriler) < 6:
            oneriler.append({"id": o["id"], "metin": _metin(o.get("metin"), 500) or o["id"]})  # metin nedeni de taşır
    hedefler = {k["ad"]: [_metin(h) for h in k["hedefler"] if _metin(h)] for k in _liste(veri["kademeler"])
                if isinstance(k.get("ad"), str) and isinstance(k.get("hedefler"), list)}
    return {"hedefler": hedefler, "zincirler": zincirler, "simdi": simdi, "kota": kota[:6], "oneriler": oneriler, "geri_var": veri.get("geri_var") is True}


def _ad(h: dict) -> str:
    return f"{h['ad']} ({h['cli']})" + (" #" + h["efor"] if h["efor"] else "")


def oneri_metni(oneriler: list[dict]) -> str:
    return "\n".join(["💡 Öneriler", *(f"{i}) {o['metin']}" for i, o in enumerate(oneriler, 1))])


def sayfa_metni(d: dict) -> str:
    bloklar = ["⚙️ İş modelleri"]
    for ad, baslik in KADEMELER.items():
        zincir = d["zincirler"].get(ad) or []
        satirlar = [f"{baslik}: {_ad(zincir[0]) if zincir else 'seçilmemiş'}"]
        hedefler = d.get("hedefler", {}).get(ad)
        if hedefler:
            satirlar = [f"{baslik}: " + " veya ".join(hedefler)]
            if len(hedefler) > 1:
                bloklar.append(satirlar[0] + "\nÖncelik yok; iş için model seçin.")
                continue
        elif len(zincir) > 1:
            satirlar.append("Yedek: " + ", ".join(map(_ad, zincir[1:4])))
        satirlar += [f"⚠️ {h['ad']}: {h['not'] or _DURUM.get(h['durum'], 'hazır değil')}"
                     for h in zincir[:4] if h["durum"] != "hazir"]
        if zincir and ad in d["simdi"]:  # kota bitince motor geçici olarak başka modele geçer
            h = d["simdi"][ad]
            if not h:
                satirlar.append("Şu an kullanılabilir model yok")
            elif h["ref"] != zincir[0]["ref"]:
                satirlar.append(f"Şu an: {_ad(h)}, geçici")
        bloklar.append("\n".join(satirlar))
    if d["kota"]:
        bloklar.append("\n".join(f"📊 Kota: {k}" for k in d["kota"]))
    if d["oneriler"]:
        bloklar.append(oneri_metni(d["oneriler"]))
    return "\n\n".join(bloklar)


def oneri_dugmeleri(bid: str, sayi: int) -> list:
    ek = (lambda i: f" {i + 1}") if sayi > 1 else (lambda i: "")
    return [[{"text": f"✅ Uygula{ek(i)}", "callback_data": f"km|{bid}|u{i}"},
             {"text": f"✖ Reddet{ek(i)}", "callback_data": f"km|{bid}|r{i}"}] for i in range(sayi)]


def sayfa_dugmeleri(bid: str, d: dict) -> list:
    alt = [{"text": "↩ Geri al", "callback_data": f"km|{bid}|g"}] if d["geri_var"] else []
    alt += [{"text": "🔄 Tara", "callback_data": f"km|{bid}|t"}, {"text": "✖ Kapat", "callback_data": f"km|{bid}|x"}]
    return (oneri_dugmeleri(bid, len(d["oneriler"]))
            + [[{"text": f"{b} değiştir", "callback_data": f"km|{bid}|d{a}"} for a, b in KADEMELER.items()], alt])
