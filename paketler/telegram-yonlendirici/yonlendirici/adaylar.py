"""Aday oturumlar: arşivlenmemiş, kök (alt ajan değil), işi bitmemiş ve taze oturumlar.

Dışarıda kalanlar: OpenChamber'da "Done" işaretlenenler, zamanlanmış işlerin hedef oturumları (her saat kendi
istemiyle çalışan oturuma kullanıcı mesajı karışmasın), kullanıcının /gizle ile çıkardıkları.
"""

from __future__ import annotations

import base64
import json
import os
import time
from dataclasses import dataclass
from pathlib import Path

from .opencode import OpenCode, is_durumu, ozet, son_etkinlik

OPENCHAMBER_PROJELER = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "openchamber" / "projects"


@dataclass
class Aday:
    id: str
    baslik: str
    tanim: str  # karar modeline gidecek kısa açıklama
    etkinlik_ms: float
    dizin: str


def zamanlanmis_hedefler(dizin: str, kok: Path = OPENCHAMBER_PROJELER) -> set[str]:
    """Etkin zamanlanmış işlerin hedef/son oturumları (OpenChamber proje dosyasından, salt okunur)."""
    ad = "path_" + base64.urlsafe_b64encode(dizin.encode()).decode().rstrip("=")
    p = kok / f"{ad}.json"
    if not p.is_file():
        return set()
    try:
        veri = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return set()
    hedef = set()
    for g in veri.get("scheduledTasks") or []:
        if not g.get("enabled"):
            continue
        for s in (g.get("targetSessionId"), (g.get("state") or {}).get("lastSessionId")):
            if s:
                hedef.add(s)
    return hedef


def _kirp(s: str, n: int) -> str:
    s = " ".join((s or "").split())
    return s if len(s) <= n else s[: n - 1] + "…"


def tanim_olustur(oc: OpenCode, oturum: dict) -> str:
    """Özet (OpenChamber recap) varsa o; yoksa konuyu açan ilk kullanıcı isteği + son kullanıcı isteği.

    Asistanın ara cümleleri kullanılmaz: "21/21 test geçti" gibi konu dışı sözcükler alakasız mesajları çeker
    (canlı ölçüm: "Optuna'yı test et" bu yüzden %91 ile yanlış oturuma bağlandı)."""
    r = ozet(oturum)
    if r:
        return _kirp(r, 320)
    try:
        ilk = oc.mesajlar(oturum["id"], 1, tur="user", sira="asc")
        son = oc.mesajlar(oturum["id"], 1, tur="user", sira="desc")
    except Exception:  # noqa: BLE001
        return ""
    # Bottan giden mesajlardaki "[Telegram'dan geldi: …]" notu konu değildir; karar modeline gitmez.
    ilk_m = (ilk[0].get("text") or "").split("[Telegram'dan geldi:")[0].strip() if ilk else ""
    son_m = (son[0].get("text") or "").split("[Telegram'dan geldi:")[0].strip() if son else ""
    parcalar = []
    if ilk_m:
        parcalar.append("Konu: " + _kirp(ilk_m, 220))
    if son_m and son_m != ilk_m:
        parcalar.append("Son istek: " + _kirp(son_m, 160))
    return " ".join(parcalar)


def adaylari_topla(oc: OpenCode, ayar: dict, aktif: str | None = None, simdi_ms: float | None = None,
                   proje_kok: Path = OPENCHAMBER_PROJELER) -> list[Aday]:
    simdi_ms = simdi_ms or time.time() * 1000
    sinir_ms = simdi_ms - float(ayar["taze_saat"]) * 3600 * 1000
    gizli = set(ayar.get("gizli_oturumlar") or [])
    adaylar: list[Aday] = []
    bilgi: dict[str, dict] = {}
    for dizin in ayar["dizinler"]:
        dislanan = gizli | zamanlanmis_hedefler(dizin, proje_kok)
        for s in oc.oturumlar(dizin, 60):
            if s["id"] in dislanan or s.get("parentID"):
                continue
            # Aktif oturum "done" ya da bayat olsa da aday kalır: kısa devam mesajları ona gider.
            if s["id"] != aktif:
                if is_durumu(s) == "done" or son_etkinlik(s) < sinir_ms:
                    continue
            bilgi[s["id"]] = s
            adaylar.append(Aday(s["id"], s.get("title") or "(başlıksız)", "", son_etkinlik(s), dizin))
    adaylar.sort(key=lambda a: (a.id != aktif, -a.etkinlik_ms))
    adaylar = adaylar[: int(ayar["max_aday"])]
    for a in adaylar:
        a.tanim = tanim_olustur(oc, bilgi[a.id])
    return adaylar
