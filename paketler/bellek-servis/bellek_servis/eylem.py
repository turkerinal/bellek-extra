"""Güvenli onarımlar, salt okunur LLM teşhisi, günlük yedek ve bildirim. notes/ altına elle yazılmaz."""

from __future__ import annotations

import json
import math
import os
import re
import time
import urllib.error
import urllib.request
from pathlib import Path

from . import ayar as A


class _YonlendirmeYok(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):  # bot token'ı URL'dedir; başka adrese taşınmasın
        return None


_ACICI = urllib.request.build_opener(_YonlendirmeYok)


def onar(d, kod: str) -> tuple[bool, str]:
    if kod == "senkron":
        # --otomatik şart: systemd altında TTY olmadığı için düz `bellek sync` push etmez ve hata sayacını sıfırlamaz.
        rc, out, err = d.bellek("sync", "--otomatik", sure=300)
        ad = "senkron yeniden denendi"
    elif kod == "gece":
        rc, out, err = d.calis(["systemctl", "--user", "start", "--no-block", d.ayar["gece_birimi"]])
        ad = "gece denetimi yeniden başlatıldı"
    elif kod.startswith("birim:"):
        birim = kod[6:]
        d.calis(["systemctl", "--user", "reset-failed", birim])
        rc, out, err = d.calis(["systemctl", "--user", "restart", birim])
        ad = f"{birim} yeniden başlatıldı"
    else:
        return False, f"bilinmeyen onarım: {kod}"
    return rc == 0, ad if rc == 0 else f"{ad}, BAŞARISIZ: {(err or out).strip()[-150:]}"


def teshis(d, sorunlar: list[dict]) -> str:
    """Zincirdeki ilk çalışan CLI'den salt okunur teşhis. Hepsi düşerse nedenleriyle döner."""
    gorev = ("bellek hafıza servisi onarımdan sonra süren şu sorunları buldu. Vault dosyalarını, log/ ve .index/ "
             "içeriğini okuyarak kök nedeni bul. Hiçbir şeyi değiştirme. En çok 4 kısa Türkçe cümleyle neden ve "
             "önerilen adımı yaz.\n" + "\n".join("- " + s["metin"] for s in sorunlar))
    dusen = []
    for halka in d.ayar["teshis_zinciri"]:
        cli, _, model = halka.partition(":")
        sure = int(d.ayar["teshis_sure_sn"])
        arglar = ["devret", "--to", cli, "--mode", "oku", "--timeout", str(sure), "--no-record", "--json"]
        if model:
            arglar += ["--model", model]
        rc, out, err = d.bellek(*arglar, gorev, sure=sure + 90)
        try:
            v = json.loads(out)
        except ValueError:
            v = {}
        metin = str(v.get("result") or "").strip()
        if rc == 0 and v.get("ok", True) and metin:
            return f"Teşhis ({halka}): {metin[:900]}"
        dusen.append(f"{halka}: {(metin or err or out).strip()[-100:]}")
    return "Teşhis alınamadı; " + " | ".join(dusen)


def _canary_sonucu(out: str) -> dict:
    try:
        v = json.loads(out)
    except ValueError:
        return {}
    return v if isinstance(v, dict) else {}


def _canary_hatasi(out: str) -> str:
    return str(_canary_sonucu(out).get("error") or "")[-200:]


def _az_kayit(rc: int, out: str) -> bool:
    """Yeni kasa: canary arşivi açtı, özetleri, dizini ve doktoru geçti, düşen denetim yok; yalnız arama
    denetimlerine yetecek kayıt yok (çıkış 14). Yedek sağlamdır. Düşen tek denetim bile varsa hata kalır."""
    v = _canary_sonucu(out)
    spotlar = v.get("spots")
    if rc != 14 or v.get("exit_code") != 14 or not isinstance(spotlar, list) or not spotlar:
        return False
    return all(isinstance(s, dict) and s.get("ok") in (True, None) for s in spotlar)


def yedekle(d, gun: str | None = None) -> str | None:
    """Yedek al, boş dizine açıp doğrula, eskileri buda. Sorun metni ya da None.

    Önce geçici dosyaya alınır ve canary doğrulanınca yerine konur: başarısız yedek var olan sağlam arşivi ezmez.
    `gun` (yerel YYYY-MM-DD) verilince arşiv adı yerel günle uyumlu olur (00:00-03:00 UTC farkında dünü ezmez)."""
    hedef = A.DURUM_DIZINI / "yedek"
    hedef.mkdir(parents=True, exist_ok=True, mode=0o700)
    damga = gun.replace("-", "") if gun else f"{d.simdi:%Y%m%d}"
    arsiv = hedef / f"bellek-{damga}.tar.gz"
    gecici = hedef / f".bellek-{damga}.{os.getpid()}.tar.gz.tmp"
    try:
        rc, out, err = d.bellek("backup", "--out", str(gecici), sure=600)
        if rc != 0 or not gecici.is_file():
            return f"Günlük yedek alınamadı: {(err or out).strip()[-200:]}"
        rc, out, err = d.bellek("canary", str(gecici), "--json", sure=600)
        if rc != 0 and not _az_kayit(rc, out):
            return f"Yedek doğrulaması (canary) başarısız: {_canary_hatasi(out) or (err or out).strip()[-200:]}"
        os.replace(gecici, arsiv)
    finally:
        gecici.unlink(missing_ok=True)
    adet = int(d.ayar["yedek_adet"])
    if adet > 0:
        for eski in sorted(hedef.glob("bellek-*.tar.gz"))[:-adet]:
            for f in hedef.glob(eski.name.split(".")[0] + ".*"):
                f.unlink(missing_ok=True)
    return None


def _sigan(metin: str, boy: int) -> int:
    birim = 0
    for i, c in enumerate(metin):
        birim += 2 if ord(c) > 0xFFFF else 1
        if birim > boy:
            return i
    return len(metin)


def _parcala(metin: str, boy: int = 3900) -> list[str]:
    metin = metin or ""
    if not metin:
        return [""]
    parcalar = []
    while (n := _sigan(metin, boy)) < len(metin):
        kes = metin.rfind("\n", 0, n)
        if kes < n // 2:
            kes = n
        parcalar.append(metin[:kes])
        metin = metin[kes:].lstrip("\n")
    if metin:
        parcalar.append(metin)
    return parcalar


def _retry_after_oku(veri, basliklar=None) -> float | None:
    if isinstance(veri, dict):
        param = veri.get("parameters")
        if isinstance(param, dict):
            ra = param.get("retry_after")
            if isinstance(ra, (int, float)) and not isinstance(ra, bool) and math.isfinite(ra) and ra >= 0:
                return float(ra)
    if basliklar:
        hdr = basliklar.get("Retry-After")
        if hdr is not None:
            try:
                val = float(hdr)
                if math.isfinite(val) and val >= 0:
                    return val
            except ValueError:
                pass
    return None


def telegram_kurulu(ayar: dict) -> bool:
    """Yönlendirici botu kurulu ve bir sohbetle eşleşmiş mi? Değilse bildirim kanalı yoktur; bu bir hata değildir.
    Dosyalar varken okunamıyorsa kurulu sayılır: gönderim düşer ve görünür olur."""
    durum = Path(ayar["telegram_durum"])
    if not (Path(ayar["telegram_ayar"]) / "token").is_file() or not durum.is_file():
        return False
    try:
        v = json.loads(durum.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return True
    return bool(v.get("chat_id")) if isinstance(v, dict) else True


def telegram(ayar: dict, metin: str, ac=None, uyku=time.sleep, taban: str = "https://api.telegram.org") -> bool:
    """Uzun bildirimi parçalar; herhangi bir parça gidemezse False. HTTP 429'da retry_after (≤15 sn) ile en çok 2
    kez yeniden dener. Token hiçbir çıktıya yazılmaz."""
    ac = _ACICI.open if ac is None else ac
    try:
        token = (Path(ayar["telegram_ayar"]) / "token").read_text(encoding="utf-8").strip()
        sohbet = json.loads(Path(ayar["telegram_durum"]).read_text(encoding="utf-8"))["chat_id"]
        if not sohbet or not re.fullmatch(r"\d+:[A-Za-z0-9_-]+", token):
            return False
        url = f"{taban.rstrip('/')}/bot{token}/sendMessage"
        for parca in _parcala(metin, 3900):
            govde = json.dumps({"chat_id": sohbet, "text": parca}).encode()
            gitti = False
            for deneme in range(3):
                istek = urllib.request.Request(url, data=govde, headers={"Content-Type": "application/json"})
                try:
                    with ac(istek, timeout=30) as r:
                        veri = json.load(r)
                except urllib.error.HTTPError as e:
                    veri = None
                    try:
                        veri = json.load(e)
                    except Exception:  # noqa: BLE001
                        pass
                    finally:
                        try:
                            e.close()
                        except Exception:  # noqa: BLE001
                            pass
                    if e.code == 429 and deneme < 2:
                        ra = _retry_after_oku(veri, e.headers)
                        if ra is not None and ra > 15:
                            print(f"telegram gönderilemedi: HTTPError 429 (retry_after={ra:g})", flush=True)
                            return False
                        uyku(ra if ra is not None else min(1.0 * (deneme + 1), 15.0))
                        continue
                    print(f"telegram gönderilemedi: HTTPError {e.code}", flush=True)
                    return False
                if isinstance(veri, dict) and veri.get("ok"):
                    gitti = True
                    break
                if isinstance(veri, dict) and veri.get("error_code") == 429 and deneme < 2:
                    ra = _retry_after_oku(veri)
                    if ra is not None and ra > 15:
                        return False
                    uyku(ra if ra is not None else min(1.0 * (deneme + 1), 15.0))
                    continue
                return False
            if not gitti:
                return False
        return True
    except Exception as e:  # noqa: BLE001
        print(f"telegram gönderilemedi: {type(e).__name__}", flush=True)
        return False
