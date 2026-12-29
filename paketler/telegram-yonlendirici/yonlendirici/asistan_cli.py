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
import hashlib
import json
import math
import os
import re
import sys
import time

from . import ayar as A
from .arka_uc import asistan_modeli, calisan_oturumlar
from . import bitince as B
from . import kademe as KD
from .cli_oturum import saglayici
from .opencode import OpenCode, OpenCodeHata, hata_ozeti, is_durumu, oturum_calisiyor_mu, ozet, son_etkinlik, son_metin

KUYRUK_ADI = "asistan_isler.jsonl"
METIN_AZAMI = 60_000


def kuyruk_yolu():
    return A.DURUM_DIZINI / KUYRUK_ADI


def kuyruga_ekle(kayit: dict) -> None:
    yol = kuyruk_yolu()
    yol.parent.mkdir(parents=True, exist_ok=True)
    satir = json.dumps(kayit, ensure_ascii=False) + "\n"
    fd = os.open(yol, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)  # iş metinleri: yalnız sahibi okur
    os.fchmod(fd, 0o600)  # önceki sürümün umask'la açtığı dosya da daralsın
    with os.fdopen(fd, "a", encoding="utf-8") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        try:
            f.write(satir)
            f.flush()
            os.fsync(f.fileno())
        finally:
            fcntl.flock(f, fcntl.LOCK_UN)


def _durum_oku() -> dict:
    try:
        v = json.loads((A.DURUM_DIZINI / "durum.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return v if isinstance(v, dict) else {}


def asistan_sid() -> str | None:
    s = _durum_oku().get("asistan_sid")
    return s if isinstance(s, str) and s else None


def asistan_sidleri() -> set[str]:
    """Etkin ve öteki arka uçlarda kayıtlı tüm asistan oturumu kimlikleri."""
    v = _durum_oku()
    kume: set[str] = set()
    s = v.get("asistan_sid")
    if isinstance(s, str) and s:
        kume.add(s)
    ao = v.get("asistan_oturumlari")
    if isinstance(ao, dict):
        kume.update(x for x in ao.values() if isinstance(x, str) and x)
    return kume


def su_anki_tur() -> dict | None:
    """Asistanın şu an işlediği tur: botun asistana gönderip yanıtını henüz teslim etmediği EN ESKİ ileti
    (OpenCode iletileri sırayla işler). `mid` (Telegram iletisi) ve kullanıcı iletisiyse `ham` (değişmemiş metin)
    taşır. Bot asistana yeni ileti yazsa da bu turun kimliği değişmez (asistan_mid yarışı)."""
    v = _durum_oku()
    asid = v.get("asistan_sid")
    izlenen = v.get("izlenen") if isinstance(v.get("izlenen"), dict) else {}
    turlar = [k for k in izlenen.values() if isinstance(k, dict) and asid and k.get("sid") == asid]
    return min(turlar, key=lambda k: float(k.get("basla") or 0)) if turlar else None


def model_ref(metin: str) -> dict:
    """"saglayici/model" ya da "saglayici/model#efor" → OpenCode model başvurusu."""
    govde, diyez, efor = metin.strip().partition("#")
    saglayici, _, model = (x.strip() for x in govde.partition("/"))
    efor = efor.strip()
    if not saglayici or not model or (diyez and not efor):
        raise ValueError(f"model 'sağlayıcı/model[#efor]' biçiminde olmalı: {metin!r}")
    ref = {"providerID": saglayici, "id": model}
    if efor:
        ref["variant"] = efor
    return ref


def _katalog(oc: OpenCode, ayar: dict) -> tuple[list[dict], list[str]]:
    """Botun /model'iyle aynı süzgeç (yalnız açık sohbet modelleri) + katalog uyarıları (eksik arka uç)."""
    from .arka_uc import agy_suz, sohbet_modeli
    dizin = (ayar.get("dizinler") or [os.getcwd()])[0]
    if hasattr(oc, "modeller_ayrintili"):
        liste, uyarilar = oc.modeller_ayrintili(dizin)
    else:
        liste, uyarilar = oc.modeller(dizin), []
    liste, agy_uyari = agy_suz(oc, liste)
    if agy_uyari:
        uyarilar = [*uyarilar, agy_uyari]
    return [m for m in liste if sohbet_modeli(m)], uyarilar


def _sohbet_modelleri(oc: OpenCode, ayar: dict) -> list[dict]:
    return _katalog(oc, ayar)[0]


def model_dogrula(oc: OpenCode, ayar: dict, metin: str) -> dict:
    """Başvuruyu kullanılabilir modeller ve eforlarına karşı doğrular; oturum açmadan ÖNCE çağrılır."""
    ref = model_ref(metin)
    modeller, uyarilar = _katalog(oc, ayar)
    m = next((m for m in modeller
              if m.get("providerID") == ref["providerID"] and m.get("id") == ref["id"]), None)
    if m is None:
        ek = "".join(f"; uyarı: {u}" for u in uyarilar)
        raise ValueError(f"böyle bir model yok: {ref['providerID']}/{ref['id']} (asistan-oc modeller ile bak){ek}")
    if "variant" in ref:
        var = _efor(m)
        if ref["variant"] not in var:
            secenek = ", ".join(var) if var else "bu modelde efor seçeneği yok"
            raise ValueError(f"geçersiz efor {ref['variant']!r}; seçenekler: {secenek}")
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


TAM_YETKI_AZAMI_SAAT = 24  # bot.TAM_YETKI_AZAMI_SAAT ile aynı (test denetler); bundan uzak bitiş geçersiz sayılır


def _sure(kalan_sn: float) -> str:
    dakika = max(1, math.ceil(kalan_sn / 60))
    sa, dk = divmod(dakika, 60)
    return (f"{sa} sa {dk} dk" if dk else f"{sa} sa") if sa else f"{dk} dk"


def k_yetki(oc: OpenCode, ayar: dict, args) -> int:
    """Tam yetki durumu (salt okunur): botun durum.json'daki `tam_yetki` {oturum: bitiş} kaydı. Süresi dolan ya da
    geçersiz değer kapalı sayılır (bot da öyle sayar). Yalnız oturum kimliği, başlık ve süre yazılır."""
    yol = A.DURUM_DIZINI / "durum.json"
    try:
        v = json.loads(yol.read_text(encoding="utf-8"))
    except FileNotFoundError:
        v = {}
    except (OSError, ValueError) as e:
        raise ValueError(f"tam yetki durumu okunamadı: durum dosyası bozuk ya da okunamıyor ({type(e).__name__})")
    ty = v.get("tam_yetki", {}) if isinstance(v, dict) else None
    if ty is None:
        ty = {}
    if not isinstance(v, dict) or not isinstance(ty, dict):
        raise ValueError("tam yetki durumu okunamadı: durum dosyası bozuk")
    simdi = time.time()
    asid = v.get("asistan_sid")
    acik = []
    kapsam = v.get("kapsam") if isinstance(v.get("kapsam"), dict) else {}
    if args.sid and asid and kapsam.get(args.sid) == asid and ty.get(asid) is not None:
        ty = dict(ty)
        adaylar = [x for x in (ty.get(args.sid), ty[asid]) if isinstance(x, (int, float)) and not isinstance(x, bool)]
        ty[args.sid] = max(adaylar) if adaylar else None
    for sid, bitis in ty.items():
        if args.sid and sid != args.sid:
            continue
        if (isinstance(bitis, bool) or not isinstance(bitis, (int, float)) or not math.isfinite(bitis)
                or bitis <= simdi or bitis > simdi + TAM_YETKI_AZAMI_SAAT * 3600 + 60):
            continue
        acik.append((float(bitis), sid))
    if not acik:
        print("tam yetki: kapalı" + (f" ({args.sid})" if args.sid else ""))
        return 0
    for bitis, sid in sorted(acik):
        if sid == asid:
            ad = f"{sid} (asistan)"
        else:
            try:
                ad = f"{sid} | {_kisa(oc.oturum(sid).get('title') or '(başlıksız)', 60)}"
            except OpenCodeHata:
                ad = sid
        print(f"tam yetki: açık | {ad} | bitiş {_dt.datetime.fromtimestamp(bitis).strftime('%H:%M')} | "
              f"kalan {_sure(bitis - simdi)}")
    return 0


def _metin_al(args) -> str:
    metin = args.metin
    if getattr(args, "kullanici_mesaji", False):
        tur = su_anki_tur()
        ham = (tur or {}).get("ham")
        if not isinstance(ham, str) or not ham.strip():
            raise ValueError("bu turda iletilecek kullanıcı mesajı yok (--kullanici-mesaji yalnız kullanıcının "
                             "yazdığı iletiyi işlerken kullanılır)")
        metin = f"{metin.strip()}\n\nKullanıcının mesajı (değiştirilmeden):\n{ham}" if (metin or "").strip() else ham
    elif metin is None and not sys.stdin.isatty():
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


def _calisan_harita(oc: OpenCode) -> dict[str, dict]:
    """Ortak kaynaktan (OpenCode + Claude Code + agy) çalışan oturumların {sid: oturum} haritası."""
    aktif, _ = calisan_oturumlar(oc)
    if aktif is not None:
        return {o["id"]: o for o in aktif}
    return {sid: {"id": sid} for sid in oc.calisanlar()}


def _calisan_kokler(oc: OpenCode, calisan: set[str], onbellek: dict[str, dict] | None = None) -> set[str]:
    """Çalışan oturumlar + çalışan alt ajanların ana oturumları (liste yalnız ana oturumları gösterir)."""
    sonuc = set(calisan)
    bilinen = onbellek if onbellek is not None else {}
    for sid in calisan:
        cur = sid
        for _ in range(8):
            o = bilinen.get(cur)
            if o is None or "parentID" not in o:
                try:
                    o = oc.oturum(cur)
                    bilinen[cur] = o
                except OpenCodeHata:
                    break
            ust = o.get("parentID")
            if not ust:
                break
            sonuc.add(ust)
            cur = ust
    return sonuc


def _asistan_veya_alt_mi(sid: str, kendi: set[str], oc: OpenCode, bilinen: dict[str, dict]) -> bool:
    if sid in kendi:
        return True
    cur = sid
    for _ in range(8):
        o = bilinen.get(cur)
        if o is None or "parentID" not in o:
            try:
                o = oc.oturum(cur)
                bilinen[cur] = o
            except OpenCodeHata:
                return False
        ust = o.get("parentID")
        if not ust:
            return False
        if ust in kendi:
            return True
        cur = ust
    return False


def k_liste(oc: OpenCode, ayar: dict, args) -> int:
    kendi = asistan_sidleri()
    aktif_harita = _calisan_harita(oc)
    bilinen = dict(aktif_harita)
    calisan = _calisan_kokler(oc, set(aktif_harita), bilinen)
    satirlar = []
    gorulen: set[str] = set()

    def ekle(s: dict) -> None:
        sid = s.get("id")
        if not sid or sid in gorulen or _asistan_veya_alt_mi(sid, kendi, oc, bilinen):
            return
        if s.get("parentID"):
            return
        baslik = s.get("title") or "(başlıksız)"
        if args.ara and args.ara.lower() not in baslik.lower():
            return
        if args.calisan and sid not in calisan:
            return
        gorulen.add(sid)
        satirlar.append((son_etkinlik(s), sid, baslik, ozet(s), is_durumu(s)))

    if args.calisan:
        # Yalnız çalışanlar: ortak aktif kaynaktan doğrudan gelir (ayar['dizinler'] dışı ve OpenCode erişilemezken CLI dahil).
        for sid in calisan:
            o = bilinen.get(sid)
            if o is None or (len(o) <= 2 and "title" not in o):
                try:
                    o = oc.oturum(sid)
                    bilinen[sid] = o
                except OpenCodeHata:
                    o = o or {"id": sid}
            ekle(o)
    else:
        # Süzgeç varsa sınır süzgeçten SONRA uygulanır: daha geniş pencere çekilir.
        pencere = max(args.sinir, 200) if args.ara else args.sinir
        for d in ayar.get("dizinler") or []:
            for s in oc.oturumlar(d, pencere):
                ekle(s)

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
    if saglayici(args.sid) and hasattr(oc, "calisiyor"):
        calisan = {args.sid} if oc.calisiyor(args.sid) else set()
    else:
        aktif_harita = _calisan_harita(oc)
        calisan = ({args.sid} if args.sid in aktif_harita and oturum_calisiyor_mu(s, servis_kaydi=True)
                   else set())
    print(f"başlık: {s.get('title') or '(başlıksız)'}")
    print(f"durum: {_durum_adi(args.sid, calisan, oc)}")
    model = s.get("model") or {}
    if model:
        efor = f"#{model['variant']}" if model.get("variant") else ""
        print(f"model: {model.get('providerID')}/{model.get('id') or model.get('modelID')}{efor}")
    print(f"son etkinlik: {_zaman(son_etkinlik(s))}")
    o = ozet(s)
    if o:
        print(f"özet: {_kisa(o, 400)}")
    izinler, formlar = oc.izinler(args.sid), oc.formlar(args.sid)
    if izinler:
        print(f"bekleyen izin: {len(izinler)} (Telegram'a düğmeyle sorulur)")
    if formlar:
        print(f"bekleyen form: {len(formlar)} (yalnız kullanıcı yanıtlar: Telegram işlerinde bot Telegram'a sorar, "
              "kullanıcının OpenChamber'da yazdığı sohbette orada; sen yanıtlama)")
    _bekleyen_yaz(args.sid)
    msjlar = oc.mesajlar(args.sid, 30)
    for m in msjlar:
        if m.get("type") == "assistant" and son_metin(m):
            print("son yanıt:\n" + son_metin(m)[: args.uzunluk])
            break
    hata = ""
    for m in msjlar:
        if m.get("type") == "assistant":
            h = hata_ozeti(m)
            if h:
                hata = h
            elif son_metin(m):
                break  # en yeni asistan yanıtı başarılı: eski hata gösterilmez
        elif m.get("type") == "idle" and m.get("outcome") == "failed" and not hata:
            hata = hata_ozeti(m) or "(hata ayrıntısı yok)"
        elif m.get("type") == "user":
            break
    if hata:
        print("son hata: " + hata)
    return 0


# Hesap grupları kullanıcının dağıtım kuralı sırasıyla (bellek @vbh3): önce Claude, OpenCode Go, agy; Evren yalnız
# gerektiğinde. Öneriler yalnız işin zorluğuna göre kaba yönlendirmedir; listede olmayan modele öneri yazılmaz.
CLAUDE, GO, CLAUDE_CODE, AGY = "claude-agent", "opencode-go", "claude-code", "agy"
MODEL_ONERI = {
    f"{CLAUDE_CODE}/haiku": "basit/kısa iş (Claude Code)",
    f"{CLAUDE_CODE}/sonnet": "günlük kod ve yazı (Claude Code)",
    f"{CLAUDE_CODE}/opus": "zor plan, inatçı hata, büyük tasarım (Claude Code)",
    f"{CLAUDE}/haiku": "basit/kısa iş",
    f"{CLAUDE}/sonnet": "günlük kod ve yazı (varsayılan)",
    f"{CLAUDE}/opus": "zor plan, inatçı hata, büyük tasarım",
    f"{GO}/deepseek-v4.1-flash": "basit/kısa iş, özet, durum bakma (ucuz, hızlı)",
}
# agy modellerinin adı yalnız burada yazılır (liste bu sözlükten çıkar). Tur 3 sınavında 100 alanlar (bellek @h5a6),
# sınavsız kalıcı izinli neon-high/xhigh (@cppv) ve hydrogen-high yerine helium-high (kullanıcı kararı 2026-12-29).
AGY_ONERI = {"gemini-4-neon-low": "varsayılan (dengeli)",
             "gemini-4-neon-medium": "genel iş",
             "gemini-4-argon-medium": "genel iş",
             "gemini-helium-high": "zor iş (yüksek efor)",
             "gemini-3.8-flash-medium": "kısa/hızlı iş",
             "gemini-4-neon-high": "indirme işleri (kalıcı izinli)",
             "gemini-4-neon-xhigh": "geliştirme ve deney (kalıcı izinli)"}
AGY_MODELLERI = tuple(AGY_ONERI)


def evren_saglayicilari(ayar: dict) -> set[str]:
    """EvrenLLM hesapları (OpenCode sağlayıcı adları): ayardaki `evren_hesaplari`, yoksa OpenCode ayarından (/kota ile
    aynı kural). Okunamazsa boş küme: o hesaplar "diğer" grubunda görünür, kaybolmaz."""
    if isinstance(ayar.get("evren_hesaplari"), list):
        return {str(h) for h in ayar["evren_hesaplari"]}
    try:
        from .kota import evren_hesaplari
        return set(evren_hesaplari(taban=ayar.get("evren_base") or None))
    except Exception:  # noqa: BLE001 — gruplama yardımcıdır; liste yine basılır
        return set()


def _efor(m: dict) -> list[str]:
    var = m.get("variants") or []
    if isinstance(var, dict):
        var = list(var)
    return [str(v.get("id") if isinstance(v, dict) else v) for v in var if v]


def _model_satiri(m: dict, oneri: bool = True) -> str:
    ad = f"{m.get('providerID')}/{m.get('id')}"
    var = _efor(m)
    ek = f"  efor: {', '.join(var)}" if var else ""
    # claude-agent takma adları (opus, sonnet…) güncel sürüme çözülür; hangi sürüm olduğu görünsün.
    if m.get("providerID") == CLAUDE and str(m.get("id")) in ("opus", "sonnet", "haiku", "fable") and m.get("name"):
        ek = f"  ({m['name']})" + ek
    o = (MODEL_ONERI.get(ad) or (AGY_ONERI.get(str(m.get("id"))) if m.get("providerID") == AGY else None)) if oneri else None
    return ad + ek + (f"  ← {o}" if o else "")


def k_modeller(oc: OpenCode, ayar: dict, args) -> int:
    ara = (args.ara or "").lower()
    tum, uyarilar = _katalog(oc, ayar)
    modeller = [m for m in tum
                if not ara or ara in f"{m.get('providerID')}/{m.get('id')} {m.get('name') or ''}".lower()]
    for u in uyarilar:  # katalog eksikse sessizce eksik liste basılmaz
        print(f"# ⚠️ {u}")
    if args.ham:
        for m in modeller:
            print(_model_satiri(m, oneri=False))
        if not modeller:
            print("eşleşen model yok")
        return 0
    evren = evren_saglayicilari(ayar)
    gruplar = [
        ("1. Claude (claude-agent: OpenCode içinde; claude-code: Claude Code CLI) — öncelikli iş hesabı",
         [m for m in modeller if m.get("providerID") in (CLAUDE, CLAUDE_CODE)]),
        ("2. OpenCode Go (opencode-go) — ucuz/hızlı; kısa işler ve Claude kotası dolunca",
         [m for m in modeller if m.get("providerID") == GO]),
        ("3. agy (Antigravity CLI, Google) — yalnız bu modeller; iş kendi klasöründe --sandbox ile çalışır",
         [m for m in modeller if m.get("providerID") == AGY]),
    ]
    diger = [m for m in modeller if m.get("providerID") not in {CLAUDE, CLAUDE_CODE, GO, AGY} | evren]
    evrenler = [m for m in modeller if m.get("providerID") in evren]
    n = 0
    for baslik, liste in gruplar:
        if liste:
            print(f"# {baslik}")
            for m in liste:
                print(_model_satiri(m))
            n += len(liste)
    if evrenler:
        print(f"# 4. Evren ({', '.join(sorted({m.get('providerID') for m in evrenler}))}) — yavaş; yalnız gerektiğinde "
              "(kullanıcı isterse ya da diğer kotalar dolmuşsa)")
        for m in evrenler:
            print(_model_satiri(m))
        n += len(evrenler)
    if diger:
        print("# 5. Diğer")
        for m in diger:
            print(_model_satiri(m))
        n += len(diger)
    if not n:
        print("eşleşen model yok")
    return 0


def k_model(oc: OpenCode, ayar: dict, args) -> int:
    """Süren iş oturumunun modelini/eforunu değiştirir (bağlam korunur; sonraki model çağrısından itibaren)."""
    if args.sid in asistan_sidleri():
        raise ValueError("asistan oturumunun modeli buradan değişmez (kullanıcı Telegram'da /model kullanır)")
    ref = model_dogrula(oc, ayar, args.model)
    baslik = _kisa(oc.oturum(args.sid).get("title") or "(başlıksız)", 70)
    oc.model_degistir(args.sid, ref)
    print(f"model değişti: {args.sid} | {baslik} | {args.model.strip()}")
    return 0


def kota_metni(ayar: dict, gruplar=None) -> str:
    from .kota import ayardan_metin
    return ayardan_metin(ayar, gruplar)


def k_kota(oc: OpenCode, ayar: dict, args) -> int:
    """/kota ile aynı salt okunur özet (LLM çağrısı yok, kimlikler yalnız okunur)."""
    try:
        gruplar = sorted({m["providerID"] for m in _katalog(oc, ayar)[0]})
    except Exception:  # noqa: BLE001 — kapsam notu yardımcıdır
        gruplar = None
    print(kota_metni(ayar, gruplar))
    return 0


def k_durdur(oc: OpenCode, ayar: dict, args) -> int:
    """Çalışan turu keser. Çalışmayan oturumda API'ye gitmeden hata verir; çıktı tek satır."""
    if args.sid in asistan_sidleri():
        raise ValueError("asistan oturumu kendini durduramaz (kullanıcı Telegram'da /dur kullanır)")
    baslik = _kisa(oc.oturum(args.sid).get("title") or "(başlıksız)", 70)
    if not (oc.calisiyor(args.sid) if hasattr(oc, "calisiyor") else args.sid in oc.calisanlar()):
        raise ValueError(f"oturum çalışmıyor, durdurulacak tur yok: {args.sid} | {baslik}")
    if not oc.durdur(args.sid):
        raise ValueError(f"çalışan tur yoktu (az önce bitmiş olabilir): {args.sid} | {baslik}")
    try:  # bot kesilen işin sonucunu sana iletmesin, izlemeyi kapatsın (B6)
        kuyruga_ekle({"t": int(time.time()), "tur": "durdur", "sid": args.sid})
    except OSError as e:
        print(f"uyarı: durdurma kuyruğa yazılamadı ({e}); kesilen turun sonucu yine iletilebilir", file=sys.stderr)
    print(f"durduruldu: {args.sid} | {baslik}")
    return 0


def _isi_kaydet(oc: OpenCode, sid: str, baslik: str, metin: str, onceki_idle: str | None, tur: str,
                 teslim: str | None = None) -> dict:
    gonderim_ms = time.time() * 1000
    mesaj = oc.gonder(sid, metin, teslim=teslim) if teslim else oc.gonder(sid, metin)
    # İşi isteyen Telegram iletisi: asistanın şu an işlediği tur (bot asistana yeni ileti yazsa da değişmez).
    su_tur = su_anki_tur() or {}
    kayit = {"t": int(time.time()), "tur": tur, "sid": sid, "baslik": baslik, "mesaj_id": mesaj["id"],
             "metin": metin, "gonderim_ms": gonderim_ms, "onceki_idle": onceki_idle,
             "mid": su_tur.get("mid")}
    if su_tur.get("sesli_istek"):
        kayit["sesli_istek"] = True
    try:
        kuyruga_ekle(kayit)
    except OSError as e:
        raise ValueError(f"iş gönderildi ama izleme kuyruğuna yazılamadı ({e}); sonucu kendiliğinden "
                         f"izlenmeyecek: {sid} | {baslik} — sonuca asistan-oc durum {sid} ile bak") from e
    return kayit


YASAK_AJANLAR = frozenset({"asistan"})  # iş oturumu asistanın kopyası olamaz (özyineleme)


def _kademe_modeli(oc: OpenCode, ayar: dict, kademe: str) -> tuple[str | None, dict | None, str]:
    """Kademe zincirinin botun açabildiği ilk halkası: (model metni, başvuru, açıklama satırı). Atlananlar söylenir."""
    try:
        zincir = KD.coz(ayar.get("bellek_vault"), kademe)
    except KD.Hata as e:
        return None, None, f"kademe {kademe}: {e} Varsayılan modelle açıldı."
    atlanan = []

    def not_(s: str) -> str:
        return f"kademe {kademe}: {s}" + (f" (buradan açılamayan: {', '.join(atlanan)})" if atlanan else "")

    for h in zincir:
        if h["cli"] == "codex":
            atlanan.append(h["ad"])
            continue
        metin = {"claude": "claude-code/", "agy": "agy/", "opencode": ""}[h["cli"]] + h["model"]
        if h["efor"] and h["cli"] != "agy":
            metin += "#" + h["efor"]
        try:
            return metin, model_dogrula(oc, ayar, metin), not_(f"{h['ad']} seçildi")
        except ValueError:
            atlanan.append(h["ad"])
    return None, None, not_("kullanılabilir model yok; varsayılan modelle açıldı")


def k_ac(oc: OpenCode, ayar: dict, args) -> int:
    if args.cli or args.proje:
        raise ValueError("--cli ve --proje yalnız öteki cihazda (--cihaz) kullanılır")
    metin = _metin_al(args)
    if args.ajan in YASAK_AJANLAR:
        raise ValueError(f"'{args.ajan}' ajanıyla iş oturumu açılamaz (build ya da plan kullan)")
    dizinler = ayar.get("dizinler") or []
    dizin = args.dizin or (dizinler or [None])[0]
    if not dizin:
        raise ValueError("ayarda dizin yok")
    if dizin not in dizinler:
        raise ValueError(f"dizin ayardaki dizinlerden biri olmalı: {dizin}")
    model, not_ = args.model, ""
    if args.kademe:
        model, ref, not_ = _kademe_modeli(oc, ayar, args.kademe)
        if ref is None and getattr(oc, "oc", True) is None:  # OpenCode yok: varsayılan, açık CLI'nin modelidir
            ref = asistan_modeli({}, oc.etkin)
            model = f"{ref['providerID']}/{ref['id']}" if ref else None
    else:
        ref = model_dogrula(oc, ayar, args.model) if args.model else None
    s = oc.oturum_ac(dizin, ref, args.ajan)
    baslik = _kisa(args.baslik, 80)
    try:
        oc.baslik_ver(s["id"], baslik)
    except OpenCodeHata:
        pass
    try:
        _isi_kaydet(oc, s["id"], baslik, metin, None, "ac")
    except OpenCodeHata as e:
        raise ValueError(f"oturum açıldı ama iş gönderilemedi: {s['id']} | {baslik}: {e} "
                         f"(yeniden denemek için: asistan-oc gonder {s['id']})") from e
    print(f"açıldı: {s['id']} | {baslik} | model: {model or 'varsayılan'} | ajan: {args.ajan}")
    if not_:
        print(not_)
    print("iş bitince sonucu sana iletilecek; beklemek için döngü kurma, turunu bitir.")
    return 0


def _oturum_calisiyor(oc: OpenCode, sid: str) -> bool:
    return bool(oc.calisiyor(sid) if hasattr(oc, "calisiyor") else sid in oc.calisanlar())


def _bekleyenler() -> tuple[list[dict], set[str]]:
    return B.gorunum(_durum_oku(), kuyruk_yolu())


def _izlenecek(oc: OpenCode, sid: str) -> dict | None:
    """Süren turun izleme bilgisi: bot o turu izlemiyorsa (OpenChamber'da başlamış) sonucunu yine önce bildirsin."""
    son = next((m for m in oc.mesajlar(sid, 100) if m.get("type") in ("user", "idle")), None)
    if son is None:
        return None
    if son["type"] == "idle":  # kullanıcı mesajı olmadan açılan arka plan turu
        return {"evre": "takip", "bakilan_idle": son.get("id")}
    return {"mesaj_id": son.get("id"), "metin": son.get("text") or "",
            "gonderim_ms": (son.get("time") or {}).get("created") or 0}


def _sirala(sid: str, baslik: str, metin: str, kendi: list[dict], izle: dict | None = None, cihaz: str | None = None) -> int:
    tur = su_anki_tur() or {}
    kid = B.kimlik(sid, tur.get("mid"), metin)
    if any(k["id"] == kid for k in kendi):
        print(f"zaten bekliyor: {kid} | {sid} | {baslik}")
        return 0
    if len(kendi) >= B.AZAMI:
        raise ValueError(f"bu oturumda zaten {len(kendi)} ek iş bekliyor; yenisi eklenmedi")
    kayit = {"t": int(time.time()), "tur": "bitince", "id": kid, "sid": sid, "baslik": baslik, "metin": metin,
             "mid": tur.get("mid")}
    kayit.update({a: d for a, d in (("izle", izle), ("cihaz", cihaz), ("sesli_istek", tur.get("sesli_istek"))) if d})
    try:
        kuyruga_ekle(kayit)
    except OSError as e:
        raise ValueError(f"ek iş sıraya yazılamadı, gönderilmedi: {e}") from e
    print(f"sırada (süren iş bitip sonucu bildirilince gönderilecek): {kid} | {sid} | {baslik}")
    print(f"iptal: asistan-oc sira iptal {kid}. İş hata verir ya da durdurulursa gönderilmez, bot kullanıcıya bildirir.")
    return 0


def k_sira(args) -> int:
    """Bekleyen ek işler: listele, iptal et ya da (durmuş olanı) gönder. Değişikliği bot birkaç saniyede uygular."""
    liste = _bekleyenler()[0]
    if args.eylem == "liste":
        print("\n".join(f"{B.satir(k)} | {k['sid']}" for k in liste) or "bekleyen ek iş yok")
        return 0
    k = next((k for k in liste if k["id"] == args.id), None)
    if not k:
        raise ValueError(f"böyle bir bekleyen ek iş yok (gönderilmiş olabilir): {args.id}")
    if k["evre"] == "gidiyor":
        raise ValueError(f"ek iş şu an gönderiliyor, değiştirilemez: {args.id}")
    if args.eylem == "gonder" and k["evre"] != "durdu":
        raise ValueError(f"ek iş zaten sırada, iş bitince gidecek: {args.id}")
    kuyruga_ekle({"t": int(time.time()), "tur": f"bitince-{args.eylem}", "id": k["id"], "mid": (su_anki_tur() or {}).get("mid")})
    print(f"{'iptal istendi' if args.eylem == 'iptal' else 'oturum boşalınca gönderilecek'}: {B.satir(k)}")
    print("bot birkaç saniye içinde uygular ve kullanıcıya bildirir.")
    return 0


def _bekleyen_yaz(sid: str) -> None:
    for k in _bekleyenler()[0]:
        if k["sid"] == sid:
            print(f"bekleyen ek iş: {B.satir(k)}")


def k_gonder(oc: OpenCode, ayar: dict, args) -> int:
    if args.sid in asistan_sidleri():
        raise ValueError("asistan oturumunun kendisine yazılamaz")
    metin = _metin_al(args)
    s = oc.oturum(args.sid)
    if (s.get("time") or {}).get("archived"):
        raise ValueError("oturum arşivlenmiş")
    baslik = s.get("title") or "(başlıksız)"
    araya_girer = not saglayici(args.sid)
    calisiyor = _oturum_calisiyor(oc, args.sid) if args.hemen or args.bitince or not araya_girer else False
    if args.hemen and calisiyor and not araya_girer:
        raise ValueError(f"mesaj GÖNDERİLMEDİ: {saglayici(args.sid)} oturumu çalışırken araya girilemez; iş durdurulmadı, "
                         "sürüyor. Kullanıcıya söyle: ya --bitince ile iş bitince gitsin ya da o isterse önce "
                         f"asistan-oc durdur {args.sid}, sonra --hemen")
    if args.bitince:
        bekleyenler, sonuc_yolda = _bekleyenler()
        kendi = [k for k in bekleyenler if k["sid"] == args.sid and k["evre"] != "durdu"]
        if (calisiyor or kendi or args.sid in sonuc_yolda or oc.izinler(args.sid) or oc.formlar(args.sid)
                or args.sid in _calisan_kokler(oc, set(oc.calisanlar()))):
            return _sirala(args.sid, baslik, metin, kendi, _izlenecek(oc, args.sid) if calisiyor else None)
    _isi_kaydet(oc, args.sid, baslik, metin, _son_idle(oc, args.sid), "gonder", "steer" if args.hemen else None)
    if calisiyor and args.hemen:
        print(f"gönderildi (süren işin arasına girdi): {args.sid} | {baslik}")
    elif calisiyor:
        print(f"sıraya girdi (bu arka uçta araya girilemez; süren tur bitince okunur): {args.sid} | {baslik}")
    else:
        print(f"gönderildi: {args.sid} | {baslik}")
    print("iş bitince sonucu sana iletilecek; beklemek için döngü kurma, turunu bitir.")
    return 0


def ayristirici() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="asistan-oc", description="Telegram asistanının OpenChamber oturum aracı")
    p.add_argument("--cihaz", help="komutun çalışacağı cihaz (verilmezse ac varsayılan cihazda, ötekiler bu cihazda)")
    alt = p.add_subparsers(dest="komut", required=True)
    a = alt.add_parser("liste", help="oturumları listele (en yeni önce)")
    a.add_argument("--calisan", action="store_true", help="yalnız şu an çalışanlar")
    a.add_argument("--ara", help="başlıkta geçen kelime")
    a.add_argument("--sinir", type=int, default=15)
    a = alt.add_parser("durum", help="bir oturumun durumu ve son yanıtı")
    a.add_argument("sid")
    a.add_argument("--uzunluk", type=int, default=1500)
    a = alt.add_parser("modeller", help="modeller hesap gruplarıyla (öncelik sırası) ve işe göre önerilerle")
    a.add_argument("--ara")
    a.add_argument("--ham", action="store_true", help="gruplamasız düz liste")
    a = alt.add_parser("durdur", help="çalışan bir oturumun turunu durdur (çalışmıyorsa hata)")
    a.add_argument("sid")
    a = alt.add_parser("model", help="süren bir iş oturumunun modelini/eforunu değiştir")
    a.add_argument("sid")
    a.add_argument("model", help="sağlayıcı/model[#efor]")
    alt.add_parser("kota", help="hesap kotaları (Claude, OpenCode Go, Evren, agy)")
    a = alt.add_parser("yetki", help="tam yetki durumu: açık/kapalı, bitiş, kalan süre (salt okunur)")
    a.add_argument("sid", nargs="?", help="yalnız bu oturum")
    a = alt.add_parser("ac", help="kullanıcı adına yeni oturum aç ve işi başlat")
    a.add_argument("--baslik", required=True)
    m = a.add_mutually_exclusive_group()
    m.add_argument("--model", help="sağlayıcı/model[#efor]")
    m.add_argument("--kademe", choices=tuple(KD.KADEMELER), help="bellek'teki iş kademesinin modeli (hafif/orta/guclu)")
    a.add_argument("--ajan", default="build")
    a.add_argument("--dizin", help=argparse.SUPPRESS)
    a.add_argument("--cli", choices=("claude", "codex", "opencode", "agy"), help="yalnız --cihaz ile: işi yapacak ajan")
    a.add_argument("--proje", help="yalnız --cihaz ile: o cihazda izinli proje adı (verilmezse iş salt okunurdur)")
    a.add_argument("--metin", help="iş metni (yoksa standart girdi)")
    a.add_argument("--kullanici-mesaji", action="store_true",
                   help="kullanıcının bu turdaki mesajını değiştirmeden ekle (--metin varsa önüne yazılır)")
    a = alt.add_parser("gonder", help="süren bir oturuma kullanıcı adına yaz")
    a.add_argument("sid")
    a.add_argument("--metin", help="mesaj (yoksa standart girdi)")
    a.add_argument("--kullanici-mesaji", action="store_true",
                   help="kullanıcının bu turdaki mesajını değiştirmeden ilet (--metin varsa önüne yazılır)")
    g = a.add_mutually_exclusive_group()
    g.add_argument("--hemen", action="store_true", help="müdahale: süren işin arasına girer (giremeyen arka uçta hata)")
    g.add_argument("--bitince", action="store_true", help="bağımsız ek iş: süren iş bitip sonucu bildirilince gönderilir")
    a = alt.add_parser("sira", help="iş bitince gönderilecek ek işler: liste, iptal, durmuş olanı gönder")
    e = a.add_subparsers(dest="eylem", required=True)
    e.add_parser("liste")
    for ad in ("iptal", "gonder"):
        e.add_parser(ad).add_argument("id")
    for ad in ("ac", "liste", "durum", "durdur", "gonder"):  # --cihaz alt komuttan sonra da yazılabilir
        alt.choices[ad].add_argument("--cihaz", default=argparse.SUPPRESS,
                                     help="cihaz adı; ac'ta yalnız bu iş için (verilmezse varsayılan cihaz)")
    a = alt.add_parser("bellek", help="bellek komutları (yalnız izinli alt komutlar; kabuk yok)")
    a.add_argument("arglar", nargs=argparse.REMAINDER)
    return p


# Asistanın çalıştırabildiği bellek alt komutları (OpenCode asistan ajanının izin listesiyle aynı küme). Kayıt silme,
# öneri onayı/reddi ve öteki komutlar kapalıdır.
BELLEK_IZINLI = {"recall": None, "show": None, "write": None, "recap": None, "dispute": None,
                 "task": {"add", "done", "list"}, "konu": {"", "listele"}, "projects": {"list"},
                 "proposals": {"list", "show"},
                 "model": {"", "durum", "liste", "coz", "sec", "onayla", "reddet", "geri", "tara"}}
BELLEK_YASAK_SECENEK = ("--body-file", "--vault")


def k_bellek(ayar: dict, args) -> int:
    arglar = list(args.arglar or [])
    if arglar and arglar[0] == "--":
        arglar = arglar[1:]
    if not arglar or arglar[0] not in BELLEK_IZINLI:
        print(f"hata: izinli bellek komutları: {', '.join(sorted(BELLEK_IZINLI))}", file=sys.stderr)
        return 1
    alt = BELLEK_IZINLI[arglar[0]]
    ilk = arglar[1] if len(arglar) > 1 else ""
    if arglar[0] == "model" and all(a.startswith("-") for a in arglar[1:]):
        ilk = ""  # `bellek model --json` alt komutsuzdur
    if alt is not None and ilk not in alt:
        secenek = ", ".join(sorted(x or "(alt komutsuz)" for x in alt))
        print(f"hata: bellek {arglar[0]} için izinli alt komutlar: {secenek}", file=sys.stderr)
        return 1
    # Dosya okutan (--body-file: içerik nota, oradan show ile okunur) ve vault değiştiren (--vault) seçenekler
    # yasak. argparse kısaltmaları da kabul ettiği için seçenek adının öneki de yakalanır (--body-f, --vau).
    for a in arglar[1:]:
        ad = a.split("=", 1)[0]
        # `--body` (ve önekleri: tek başına ya --body'ye çözülür ya belirsizdir) serbest.
        if (len(ad) > 2 and ad.startswith("--") and not "--body".startswith(ad)
                and any(y.startswith(ad) for y in BELLEK_YASAK_SECENEK)):
            print(f"hata: bu seçenek asistana kapalı: {ad}", file=sys.stderr)
            return 1
    vault = ayar.get("bellek_vault") or (ayar.get("dizinler") or [None])[0]
    exe = os.path.join(str(vault or ""), "bellek")
    if not vault or not os.path.isfile(exe):
        print("hata: bellek vault'u bulunamadı (ayarda bellek_vault ya da dizinler[0])", file=sys.stderr)
        return 1
    import subprocess
    try:
        p = subprocess.run([exe, *arglar], cwd=str(vault), stdin=subprocess.DEVNULL, capture_output=True, text=True,
                           errors="replace", timeout=180)
    except subprocess.TimeoutExpired:
        print("hata: bellek zaman aşımı (180 sn)", file=sys.stderr)
        return 1
    sys.stdout.write(p.stdout or "")
    sys.stderr.write(p.stderr or "")
    return p.returncode


def _uzak_izle(j: dict) -> None:
    try:
        kuyruga_ekle({"t": int(time.time()), "tur": "cihaz", "is": j["id"]})
    except OSError as e:
        raise ValueError(f"iş verildi ama izleme kuyruğuna yazılamadı ({e}); sonucu kendiliğinden gelmez: {j['id']}") from e


UZAK_IS_RE = re.compile(r"\d{4}-\d{2}-\d{2}-\d{4}-")  # öteki cihaza verilen işin kimliği (OpenCode/CLI kimlikleri böyle başlamaz)


def _hedef_cihaz(ayar: dict, args) -> tuple[dict | None, str | None]:
    """(cihazlar, işin gideceği öteki cihaz ya da None). Seçilen cihaz yoksa iş sessizce bu cihaza kaymaz: ValueError."""
    from . import cihazlar as C
    if args.komut not in ("liste", "durum", "ac", "gonder", "durdur") and not args.cihaz:
        return None, None
    varsayilan = _durum_oku().get("varsayilan_cihaz") if args.komut == "ac" and not args.cihaz else None
    uzak_is = bool(UZAK_IS_RE.match(getattr(args, "sid", None) or ""))
    istenen = args.cihaz or varsayilan
    ot = C.OTURUM.fullmatch(getattr(args, "sid", None) or "")
    if ot:
        if args.komut != "durum":
            raise ValueError("uzak oturum salt okunur")
        if istenen and istenen.lower() != ot[1].lower():
            raise ValueError("oturum başka cihazda")
        istenen = ot[1]
    try:
        cihaz = C.iki_cihaz(ayar) or C.kutu_cihazi(ayar)
    except C.CihazHata:
        if istenen or uzak_is:
            raise
        return None, None
    if cihaz and cihaz["rol"] != "tek" and (args.komut == "liste" or ot):
        try:
            cihaz = {**cihaz, "esler": C.okuma_adlari(cihaz, C.durum(cihaz))}
        except C.CihazHata:
            if ot:
                raise
    if istenen:
        ad = C.ad_bul(cihaz, istenen) if cihaz else None
        if not ad:
            adlar = ", ".join([cihaz["ad"], *C.es_adlari(cihaz)]) if cihaz else "yalnız bu cihaz"
            raise ValueError(f"böyle bir cihaz yok: {istenen}{' (varsayılan seçilmiş)' if varsayilan else ''} (cihazlar: {adlar})")
        return cihaz, ad if ad != cihaz["ad"] or uzak_is else None
    return cihaz, cihaz["es_ad"] if cihaz and uzak_is else None


def _uzakta(cihaz: dict, args) -> int:
    """Öteki cihaz: iş kasa kutusuna konur (`ac`), işler oradan izlenir. Sonucu devredeki bot kullanıcıya kendisi yazar."""
    from . import cihazlar as C
    k, es = args.komut, cihaz["es_ad"]
    if k == "ac":
        if args.model or args.kademe or args.dizin:
            raise ValueError(f"iş {es} cihazına gidiyor: orada --model, --kademe ve --dizin verilmez; --cli ve --proje kullan "
                             f"(bu cihazda açmak için: ac --cihaz {cihaz['ad']})")
        tur = su_anki_tur() or {}
        metin = _metin_al(args)
        # Aynı ileti aynı işi ikinci kez açmasın (asistan komutu yinelerse).
        ozet_ = hashlib.sha256(f"{es}\0{args.baslik}\0{metin}".encode()).hexdigest()[:16]
        j = C.is_ver(cihaz, es, metin, baslik=_kisa(args.baslik, 80), ajan=args.cli or "", proje=args.proje or "",
                     anahtar=f"as:{tur['mid']}:{ozet_}" if tur.get("mid") else "")
        _uzak_izle(j)
        print(f"# cihaz: {es}\n{'zaten verilmişti' if j.get('yinelenen') else 'verildi'}: {j['id']} | {j['baslik']}")
        d = C.durum(cihaz)
        if d.get("hata"):
            print(f"UYARI: kasa kutusu: {d['hata']}")
        if not C.es_acik(cihaz, d):
            print(f"UYARI: {es} şu an kapalı ya da erişilemez; iş başka cihaza aktarılmaz, 24 saat sırada bekler. Kullanıcıya söyle.")
        print("durumunu ve sonucunu bot kullanıcıya kendisi yazar; beklemek için döngü kurma, turunu bitir.")
        return 0
    d = C.durum(cihaz)
    bilgi, rows = C.oturumlar(d, es)
    if k == "liste" or C.OTURUM.fullmatch(getattr(args, "sid", "") or ""):
        print(f"# cihaz: {es} ({C.gorulme(cihaz, d)}; {bilgi})")
        if k == "durum":
            rows = [r for r in rows if r["id"] == args.sid]
            if not rows:
                raise ValueError("oturum özette bulunamadı")
        else:
            rows = [r for r in rows if (not args.calisan or r["durum"] == "çalışıyor")
                    and (not args.ara or args.ara.lower() in r["baslik"].lower())][:args.sinir]
        for r in rows:
            print(f"{r['id']} | {r['arac']} | {r['durum']} | süre {r['sure']} | {r['zaman']} | {r['baslik']}")
            if k == "durum" and r.get("yanit"):
                print("son yanıt: " + r["yanit"][:args.uzunluk])
        if k == "durum":
            return 0
        isler = [r for r in d["isler"] if r["yapan_ad"] == es and (not args.calisan or r["durum"] not in C.SON_DURUMLAR)
                 and (not args.ara or args.ara.lower() in r["baslik"].lower())]
        for r in reversed(isler[-args.sinir:]):
            durum = C.DURUM_ADI.get(r["durum"], r["durum"])
            if r["durum"] == "suruyor" and not C.es_acik(cihaz, d):
                durum = "bilinmiyor"
            print(f"{r['id']} | {durum} | {_kisa(r['baslik'], 70)}")
        if not isler and not rows:
            print("iş yok")
        return 0
    if k not in ("durum", "durdur", "gonder"):
        raise ValueError(f"'{k}' öteki cihazda çalıştırılamaz (ac, liste, durum, durdur, gonder)")
    r = C.is_bul(d, args.sid)
    if k == "durum":
        print(C.is_satiri(r) + (f"\n\n{r['ozet'][:args.uzunluk]}" if r.get("ozet") else ""))
        _bekleyen_yaz(r["id"])
    elif k == "durdur":
        C.is_durdur(cihaz, r["id"])
        print(f"durdurma istendi: {r['id']}")
    else:
        metin, suruyor = _metin_al(args), r["durum"] not in C.SON_DURUMLAR
        if args.bitince:
            kendi = [x for x in _bekleyenler()[0] if x["sid"] == r["id"] and x["evre"] != "durdu"]
            if suruyor or kendi:
                return _sirala(r["id"], r["baslik"], metin, kendi, cihaz=r["yapan_ad"])
        elif suruyor:
            raise ValueError(f"mesaj GÖNDERİLMEDİ: {r['yapan_ad']} cihazındaki süren işin arasına girilemez; iş durdurulmadı, "
                             "sürüyor. Henüz bitmedi: --bitince ile bitince gönder ya da kullanıcı isterse durdur")
        j = C.surdur(cihaz, r, metin)
        _uzak_izle(j)
        print(f"# cihaz: {r['yapan_ad']}\nverildi: {j['id']}")
    return 0


def ana(argv: list[str] | None = None, oc: OpenCode | None = None) -> int:
    from .cihazlar import CihazHata, es_adlari
    args = ayristirici().parse_args(argv)
    try:
        ayar = A.ayar_yukle()
    except (OSError, ValueError) as e:
        print(f"hata: ayar okunamadı: {e}", file=sys.stderr)
        return 2
    try:
        cihaz, es = _hedef_cihaz(ayar, args)
        if es:
            return _uzakta({**cihaz, "es_ad": es}, args)
    except (CihazHata, ValueError) as e:
        print(f"hata: {e}", file=sys.stderr)
        return 1
    if args.komut == "bellek":
        return k_bellek(ayar, args)
    if args.komut == "sira":
        try:
            return k_sira(args)
        except (OSError, ValueError) as e:
            print(f"hata: {e}", file=sys.stderr)
            return 1
    if oc is None:
        from .arka_uc import Bilesik
        oc = Bilesik(ayar)
    islem = {"liste": k_liste, "durum": k_durum, "modeller": k_modeller, "ac": k_ac, "gonder": k_gonder,
             "durdur": k_durdur, "model": k_model, "kota": k_kota,
             "yetki": k_yetki}[args.komut]
    iki_liste = args.komut == "liste" and cihaz and not args.cihaz
    try:
        if cihaz and args.komut in ("liste", "durum", "ac"):
            print(f"# cihaz: {cihaz['ad']}")
        kod = islem(oc, ayar, args)
        if iki_liste:
            sys.stdout.flush()
            for es in es_adlari(cihaz):
                try:
                    _uzakta({**cihaz, "es_ad": es}, args)
                except CihazHata as e:
                    print(f"# cihaz: {es}\n{e}")
            print(f"# varsayılan cihaz: {_durum_oku().get('varsayilan_cihaz') or cihaz['ad']}")
        return kod
    except (OpenCodeHata, ValueError) as e:
        print(f"hata: {' '.join(str(e).split())}", file=sys.stderr)  # tek satır
        return 1


if __name__ == "__main__":
    sys.exit(ana())
