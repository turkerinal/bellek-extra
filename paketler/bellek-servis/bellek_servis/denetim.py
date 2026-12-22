"""LLM'siz denetimler. Her sorun: anahtar, ciddiyet (hata|uyari), metin, onarım (ya da None).
Denetimin kendisi çalışamazsa bu da bir hatadır: sessiz geçilmez."""

from __future__ import annotations

import json
import re
import subprocess
from datetime import datetime, timezone
from pathlib import Path


def calistir(arglar: list[str], cwd: str | None = None, sure: float = 120) -> tuple[int, str, str]:
    try:
        p = subprocess.run(arglar, cwd=cwd, capture_output=True, text=True, timeout=sure, stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        return 124, "", f"zaman aşımı ({sure:.0f} sn)"
    except OSError as e:
        return 127, "", f"{type(e).__name__}: {e}"
    return p.returncode, p.stdout, p.stderr


def sorun(anahtar: str, metin: str, ciddiyet: str = "hata", onarim: str | None = None) -> dict:
    return {"anahtar": anahtar, "metin": " ".join(metin.split())[:300], "ciddiyet": ciddiyet, "onarim": onarim}


class Denetci:
    def __init__(self, ayar: dict, calis=calistir, simdi=None):
        self.ayar, self.calis = ayar, calis
        self.simdi = simdi or datetime.now(timezone.utc)

    def bellek(self, *arglar: str, sure: float = 120):
        vault = self.ayar["vault"]
        return self.calis([str(Path(vault) / "bellek"), *arglar], cwd=vault, sure=sure)

    def _json(self, ad: str, *arglar: str):
        rc, out, err = self.bellek(*arglar, "--json")
        try:
            veri = json.loads(out)
        except ValueError:
            veri = None
        if veri is None:
            raise RuntimeError(f"bellek {ad} çalışmadı (çıkış {rc}): {(err or out).strip()[-200:]}")
        return veri

    def doktor(self) -> list[dict]:
        v = self._json("doctor", "doctor")
        if not isinstance(v, dict):
            raise RuntimeError("bellek doctor beklenmeyen çıktı döndürdü")
        gruplar: dict[str, list[str]] = {}
        for m in v.get("errors") or []:
            gruplar.setdefault(_kok(m), []).append(str(m))
        liste = []
        for kok, msjlar in gruplar.items():
            if len(msjlar) == 1:
                metin = "Doktor hatası: " + msjlar[0]
            else:
                metin = f"Doktor hatası ({len(msjlar)}): " + " | ".join(msjlar)
            liste.append(sorun("doktor:" + kok, metin))
        liste += [sorun("doktor:" + _kok(m), "Doktor uyarısı: " + str(m), "uyari") for m in v.get("warnings") or []
                  if not str(m).endswith("['log/counters.jsonl']")]  # sayaç dosyası her turda kirlenir: gürültü
        return liste

    def senkron(self) -> list[dict]:
        v = self._json("senkron durum", "senkron", "durum")
        if not isinstance(v, dict):
            raise RuntimeError("bellek senkron durum beklenmeyen çıktı döndürdü")
        if not v.get("otomatik"):
            return []
        son = v.get("son") if isinstance(v.get("son"), dict) else {}
        kr = v.get("kritik")
        if kr or (v.get("art_arda_hata") or 0) >= 3:
            neden = (kr.get("hata") if isinstance(kr, dict) else kr) or son.get("hata") or "bilinmeyen hata"
            return [sorun("senkron", f"Senkron düşüyor ({v.get('art_arda_hata')} art arda): {neden}",
                          onarim="senkron")]
        return []

    def gece(self) -> list[dict]:
        v = self._json("gece durum", "gece", "durum")
        if not isinstance(v, dict):
            raise RuntimeError("bellek gece durum beklenmeyen çıktı döndürdü")
        if not v.get("enabled"):
            return []
        son = v.get("last_run") or {}
        if son and not son.get("ok"):
            return [sorun("gece", f"Gece denetimi başarısız: {son.get('error')}", onarim="gece")]
        try:
            ts = datetime.fromisoformat(str(son["ts"]).replace("Z", "+00:00"))
        except (KeyError, ValueError):
            return [sorun("gece", "Gece denetiminin son çalışma kaydı yok", "uyari")]
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=timezone.utc)
        saat = (self.simdi - ts).total_seconds() / 3600
        if saat > self.ayar["gece_azami_saat"]:
            return [sorun("gece", f"Gece denetimi {saat:.0f} saattir çalışmadı", onarim="gece")]
        return []

    def motor_hatalari(self) -> list[dict]:
        v = self._json("hata liste", "hata", "liste")
        if not isinstance(v, list):
            raise RuntimeError("bellek hata liste liste döndürmedi")
        acik = [h for h in v if isinstance(h, dict) and h.get("durum") not in ("cozuldu", "çözüldü")]
        return [sorun("motor-hatasi", f"{len(acik)} açık bellek motor hatası (bellek hata liste)")] if acik else []

    def birimler(self) -> list[dict]:
        liste = []
        for ad in self.ayar["birimler"]:
            rc, etkin, err = self.calis(["systemctl", "--user", "is-enabled", ad])
            st = etkin.strip()
            el = err.lower()
            birim_yok = ("connect to bus" not in el) and (
                "not-found" in el or ("unit file" in el and ("no such file" in el or "does not exist" in el))
            )
            if rc in (124, 127) or (not st and err.strip() and not birim_yok):
                raise RuntimeError(f"systemctl erişilemedi ({rc}): {err.strip()[-160:]}")
            if st != "enabled":
                continue
            rc2, aktif, hata = self.calis(["systemctl", "--user", "is-active", ad])
            if rc2 in (124, 127):
                raise RuntimeError(f"systemctl is-active erişilemedi ({rc2}): {hata.strip()[-160:]}")
            if aktif.strip() not in ("active", "activating", "reloading"):
                liste.append(sorun("birim:" + ad, f"{ad} çalışmıyor ({aktif.strip() or hata.strip()})",
                                   onarim="birim:" + ad))
        return liste

    def hepsi(self) -> list[dict]:
        liste = []
        for ad in ("doktor", "senkron", "gece", "motor_hatalari", "birimler"):
            try:
                liste += getattr(self, ad)()
            except Exception as e:  # noqa: BLE001 - bir denetim düşerse ötekiler sürer, düşen raporlanır
                liste.append(sorun("denetim:" + ad, f"'{ad}' denetimi yapılamadı: {type(e).__name__}: {e}"))
        return liste


def _kok(metin) -> str:
    """Sayı ve liste içeriği değişince aynı uyarı yeni sayılmasın."""
    return re.sub(r"\d+([.,]\d+)?", "N", re.split(r"[:\[(]", str(metin))[0]).strip()[:80]
