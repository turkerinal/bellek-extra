"""Eşleşmiş kullanıcıya bellek durumunun yalnız sabit etiketli, sayısal özeti."""

import json
import os
import stat
import subprocess
from pathlib import Path

ZAMAN_ASIMI_SN = 10
_DURUM = {"yeşil": "🟢 yeşil", "sarı": "🟡 sarı", "kırmızı": "🔴 kırmızı"}
# Kısa bir metin bile hassas olabilir; tanınmayan senkron ifadelerini aktarma.
_SENKRON = {"güncel", "eşit", "ileride", "geride", "ayrışmış", "bekliyor", "kapalı", "açık",
            "yerel", "uzak yok", "çakışma", "hata", "bilinmiyor", "kritik", "okunamadı", "uyarı", "tamam"}
_KASA_UYARISI = "⚠️ Pano için bellek_vault ayarında güvenilir bir kasa belirtin ve izinlerini kontrol edin."
_OKUNAMADI = "⚠️ Bellek panosu okunamadı. Bellek kurulumunu kontrol edin."
_ESKI_MOTOR = "ℹ️ Bu bellek sürümü pano bilgisi vermiyor. Panoyu görmek için bellek motorunu güncelleyin."


def _guvenilir(kasa: Path) -> bool:
    if not kasa.is_absolute() or ".." in kasa.parts or kasa.resolve(strict=True) != kasa:
        return False
    dizin = kasa.lstat()
    if not stat.S_ISDIR(dizin.st_mode):
        return False
    yol = kasa / "bellek"
    komut = yol.lstat()
    return (stat.S_ISREG(komut.st_mode) and os.access(yol, os.X_OK)
            and all(s.st_uid in (0, os.getuid()) and not (s.st_mode & 0o022) for s in (dizin, komut)))


def _sayac(deger) -> bool:
    return type(deger) is int and 0 <= deger < 2**63


def _ozet(veri) -> str:
    if not isinstance(veri, dict):
        return _OKUNAMADI
    if "pano" not in veri:
        return _ESKI_MOTOR
    p = veri["pano"]
    if not isinstance(p, dict) or not isinstance(p.get("durum"), str) or p["durum"] not in _DURUM:
        return _OKUNAMADI
    if not all(_sayac(p.get(k)) for k in ("acik", "eski", "cozulen")):
        return _OKUNAMADI
    oneriler, oran = p.get("oneriler"), p.get("bayat_oran")
    if oneriler is not None and not _sayac(oneriler):
        return _OKUNAMADI
    if oran is not None and not (type(oran) in (int, float) and 0 <= oran <= 1):
        return _OKUNAMADI
    yuzde = "—" if oran is None else f"%{oran * 100:.1f}".removesuffix(".0").replace(".", ",")
    senkron = p.get("senkron")
    if not isinstance(senkron, str) or senkron not in _SENKRON:
        senkron = "—"
    return (f"{_DURUM[p['durum']]} · Bellek panosu\n"
            f"Açık: {p['acik']} · Eski: {p['eski']} · Çözülen: {p['cozulen']}\n"
            f"Öneriler: {oneriler if oneriler is not None else '—'} · Bayat kayıt oranı: {yuzde}\n"
            f"Senkron: {senkron}")


def pano_metni(bellek_vault: str | None) -> str:
    if not isinstance(bellek_vault, str) or not bellek_vault.strip():
        return _KASA_UYARISI
    try:
        kasa = Path(bellek_vault).expanduser()
        if not _guvenilir(kasa):
            return _KASA_UYARISI
    except (OSError, ValueError, RuntimeError):
        return _KASA_UYARISI

    # Öneri kanalındaki insan yetkilerini isteme, stderr'i JSON'a karıştırma.
    try:
        sonuc = subprocess.run(["./bellek", "status", "--json"], cwd=kasa,
                               env=dict(os.environ, BELLEK_VAULT=str(kasa)), stdin=subprocess.DEVNULL,
                               stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=ZAMAN_ASIMI_SN)
        if sonuc.returncode:
            return _OKUNAMADI
        return _ozet(json.loads(sonuc.stdout))
    except subprocess.TimeoutExpired:
        return "⏳ Bellek panosu zaman aşımına uğradı. Lütfen yeniden deneyin."
    except (OSError, ValueError, RecursionError):
        return _OKUNAMADI
