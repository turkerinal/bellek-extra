"""asistan-oc: Telegram asistanının OpenChamber/OpenCode oturumlarını yönettiği tek araç.

Asistan ajanı (opencode `asistan`) kabukta yalnız bu komutu çalıştırabilir. Komut oturum listeler, durum okur,
kullanıcı adına yeni oturum açar ya da süren oturuma yazar. Açılan/yazılan her iş botun izleyeceği kuyruğa
(asistan_isler.jsonl) eklenir: bot iş bitince sonucu asistan oturumuna iletir, izin isteklerini Telegram'a sorar.

Bu araç durum.json'a YAZMAZ (botla yarışmasın); yalnız okur ve kuyruğa satır ekler.
"""

from __future__ import annotations

import argparse
import datetime as _dt
import fcntl
import json
import os
import sys
import time

from . import ayar as A
from .opencode import OpenCode, OpenCodeHata, is_durumu, ozet, son_etkinlik, son_metin

KUYRUK_ADI = "asistan_isler.jsonl"
METIN_AZAMI = 60_000


def kuyruk_yolu():
    return A.DURUM_DIZINI / KUYRUK_ADI


def kuyruga_ekle(kayit: dict) -> None:
    yol = kuyruk_yolu()
    yol.parent.mkdir(parents=True, exist_ok=True)
    satir = json.dumps(kayit, ensure_ascii=False) + "\n"
    with open(yol, "a", encoding="utf-8") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        try:
            f.write(satir)
            f.flush()
            os.fsync(f.fileno())
        finally:
            fcntl.flock(f, fcntl.LOCK_UN)


def asistan_sid() -> str | None:
    p = A.DURUM_DIZINI / "durum.json"
    try:
        v = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    s = v.get("asistan_sid") if isinstance(v, dict) else None
    return s if isinstance(s, str) and s else None


def model_ref(metin: str) -> dict:
    """"saglayici/model" ya da "saglayici/model#efor" → OpenCode model başvurusu."""
    govde, _, efor = metin.strip().partition("#")
    saglayici, _, model = govde.partition("/")
    if not saglayici or not model:
        raise ValueError(f"model 'sağlayıcı/model' biçiminde olmalı: {metin!r}")
    ref = {"providerID": saglayici, "id": model}
    if efor:
        ref["variant"] = efor
    return ref


def _zaman(ms: float) -> str:
    if not ms:
        return "?"
    return _dt.datetime.fromtimestamp(ms / 1000).strftime("%d.%m %H:%M")


def _kisa(s: str, n: int) -> str:
    s = " ".join((s or "").split())
    return s if len(s) <= n else s[: n - 1] + "…"


def _durum_adi(sid: str, calisan: set[str], oc: OpenCode) -> str:
    if sid in calisan:
        return "çalışıyor"
    try:
        if oc.izinler(sid) or oc.formlar(sid):
            return "yanıt bekliyor"
    except OpenCodeHata:
        pass
    return "boşta"


def _metin_al(args) -> str:
    metin = args.metin
    if metin is None and not sys.stdin.isatty():
        metin = sys.stdin.read()
    metin = (metin or "").strip()
    if not metin:
        raise ValueError("gönderilecek metin boş (--metin ya da standart girdi)")
    if len(metin) > METIN_AZAMI:
        raise ValueError(f"metin çok uzun ({len(metin)} > {METIN_AZAMI} karakter)")
    return metin


def _son_idle(oc: OpenCode, sid: str) -> str | None:
    son = oc.mesajlar(sid, 1, tur="idle")
    return son[0].get("id") if son else None


def k_liste(oc: OpenCode, ayar: dict, args) -> int:
    kendi = asistan_sid()
    calisan = oc.calisanlar()
    satirlar = []
    for d in ayar.get("dizinler") or []:
        for s in oc.oturumlar(d, args.sinir):
            sid = s.get("id")
            if not sid or sid == kendi:
                continue
            baslik = s.get("title") or "(başlıksız)"
            if args.ara and args.ara.lower() not in baslik.lower():
                continue
            if args.calisan and sid not in calisan:
                continue
            satirlar.append((son_etkinlik(s), sid, baslik, ozet(s), is_durumu(s)))
    satirlar.sort(key=lambda x: -x[0])
    if not satirlar:
        print("oturum yok")
        return 0
    for t, sid, baslik, ozt, isd in satirlar[: args.sinir]:
        durum = "çalışıyor" if sid in calisan else (isd or "boşta")
        print(f"{sid} | {durum} | {_zaman(t)} | {_kisa(baslik, 70)}")
        if ozt:
            print(f"    özet: {_kisa(ozt, 220)}")
    return 0


def k_durum(oc: OpenCode, ayar: dict, args) -> int:
    s = oc.oturum(args.sid)
    calisan = oc.calisanlar()
    print(f"başlık: {s.get('title') or '(başlıksız)'}")
    print(f"durum: {_durum_adi(args.sid, calisan, oc)}")
    model = s.get("model") or {}
    if model:
        print(f"model: {model.get('providerID')}/{model.get('id') or model.get('modelID')}")
    print(f"son etkinlik: {_zaman(son_etkinlik(s))}")
    o = ozet(s)
    if o:
        print(f"özet: {_kisa(o, 400)}")
    izinler, formlar = oc.izinler(args.sid), oc.formlar(args.sid)
    if izinler:
        print(f"bekleyen izin: {len(izinler)} (Telegram'a düğmeyle sorulur)")
    if formlar:
        print(f"bekleyen form: {len(formlar)} (kullanıcı OpenChamber'dan yanıtlamalı)")
    for m in oc.mesajlar(args.sid, 30):
        if m.get("type") == "assistant" and son_metin(m):
            print("son yanıt:\n" + son_metin(m)[: args.uzunluk])
            break
    return 0


def k_modeller(oc: OpenCode, ayar: dict, args) -> int:
    dizin = (ayar.get("dizinler") or [os.getcwd()])[0]
    n = 0
    for m in oc.modeller(dizin):
        ad = f"{m.get('providerID')}/{m.get('id')}"
        if args.ara and args.ara.lower() not in (ad + " " + str(m.get("name") or "")).lower():
            continue
        var = m.get("variants") or []
        if isinstance(var, dict):
            var = list(var)
        var = [v.get("id") if isinstance(v, dict) else v for v in var]
        ek = f"  efor: {', '.join(str(v) for v in var if v)}" if var else ""
        print(ad + ek)
        n += 1
    if not n:
        print("eşleşen model yok")
    return 0


def _isi_kaydet(oc: OpenCode, sid: str, baslik: str, metin: str, onceki_idle: str | None, tur: str) -> dict:
    gonderim_ms = time.time() * 1000
    mesaj = oc.gonder(sid, metin)
    kayit = {"t": int(time.time()), "tur": tur, "sid": sid, "baslik": baslik, "mesaj_id": mesaj["id"],
             "metin": metin, "gonderim_ms": gonderim_ms, "onceki_idle": onceki_idle}
    kuyruga_ekle(kayit)
    return kayit


def k_ac(oc: OpenCode, ayar: dict, args) -> int:
    metin = _metin_al(args)
    ref = model_ref(args.model) if args.model else None
    dizin = args.dizin or (ayar.get("dizinler") or [None])[0]
    if not dizin:
        raise ValueError("ayarda dizin yok")
    s = oc.oturum_ac(dizin, ref, args.ajan)
    baslik = _kisa(args.baslik, 80)
    try:
        oc.baslik_ver(s["id"], baslik)
    except OpenCodeHata:
        pass
    _isi_kaydet(oc, s["id"], baslik, metin, None, "ac")
    print(f"açıldı: {s['id']} | {baslik} | model: {args.model or 'varsayılan'} | ajan: {args.ajan}")
    print("iş bitince sonucu sana iletilecek; beklemek için döngü kurma, turunu bitir.")
    return 0


def k_gonder(oc: OpenCode, ayar: dict, args) -> int:
    if args.sid == asistan_sid():
        raise ValueError("asistan oturumunun kendisine yazılamaz")
    metin = _metin_al(args)
    s = oc.oturum(args.sid)
    if (s.get("time") or {}).get("archived"):
        raise ValueError("oturum arşivlenmiş")
    baslik = s.get("title") or "(başlıksız)"
    _isi_kaydet(oc, args.sid, baslik, metin, _son_idle(oc, args.sid), "gonder")
    print(f"gönderildi: {args.sid} | {baslik}")
    print("iş bitince sonucu sana iletilecek; beklemek için döngü kurma, turunu bitir.")
    return 0


def ayristirici() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="asistan-oc", description="Telegram asistanının OpenChamber oturum aracı")
    alt = p.add_subparsers(dest="komut", required=True)
    a = alt.add_parser("liste", help="oturumları listele (en yeni önce)")
    a.add_argument("--calisan", action="store_true", help="yalnız şu an çalışanlar")
    a.add_argument("--ara", help="başlıkta geçen kelime")
    a.add_argument("--sinir", type=int, default=15)
    a = alt.add_parser("durum", help="bir oturumun durumu ve son yanıtı")
    a.add_argument("sid")
    a.add_argument("--uzunluk", type=int, default=1500)
    a = alt.add_parser("modeller", help="kullanılabilir modeller")
    a.add_argument("--ara")
    a = alt.add_parser("ac", help="kullanıcı adına yeni oturum aç ve işi başlat")
    a.add_argument("--baslik", required=True)
    a.add_argument("--model", help="sağlayıcı/model[#efor]")
    a.add_argument("--ajan", default="build")
    a.add_argument("--dizin", help=argparse.SUPPRESS)
    a.add_argument("--metin", help="iş metni (yoksa standart girdi)")
    a = alt.add_parser("gonder", help="süren bir oturuma kullanıcı adına yaz")
    a.add_argument("sid")
    a.add_argument("--metin", help="mesaj (yoksa standart girdi)")
    return p


def ana(argv: list[str] | None = None, oc: OpenCode | None = None) -> int:
    args = ayristirici().parse_args(argv)
    try:
        ayar = A.ayar_yukle()
    except (OSError, ValueError) as e:
        print(f"hata: ayar okunamadı: {e}", file=sys.stderr)
        return 2
    oc = oc or OpenCode()
    islem = {"liste": k_liste, "durum": k_durum, "modeller": k_modeller, "ac": k_ac, "gonder": k_gonder}[args.komut]
    try:
        return islem(oc, ayar, args)
    except (OpenCodeHata, ValueError) as e:
        print(f"hata: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(ana())
