"""Sınırlar: aynı sonuçsuz taramayı yinelemeyi durduran döngü bekçisi, istek hızı ve dış araç hız bayrakları.

Döngü bekçisinin kaydı <veri>/sinir.json dosyasıdır (0600). Komutlar düz yazılmaz, yalnız sha256 özetleri tutulur:
komut satırında sır bulunabilir.
"""

import contextlib
import hashlib
import json
import math
import os
import sys
import threading
import time
from pathlib import Path

from . import ayar

try:
    import fcntl
except ImportError:
    fcntl = None

AZAMI_SONUCSUZ = 3
BEKLEME_SN = 3600
SAKLAMA_SN = 24 * 3600
BUDAMA_ESIGI = 1024

# nmap --max-rate bütün hedeflerin TOPLAM hızıdır; tek cihaz kaldığında hepsi ona gider, sınır buna göre seçildi.
# testssl ve zaproxy'nin komut satırında hız bayrağı yok; ZAP'ın sınırı otomasyon planına yazılır.
ARAC_BAYRAKLARI = {
    "nmap": ("--max-rate", "100", "--max-retries", "2"),
    "nuclei": ("-rl", "20", "-c", "5"),
    "httpx": ("-rl", "5", "-t", "1"),
    "nikto": ("-Pause", "0.05"),
    "sqlmap": ("--delay", "0.1"),
    "gobuster": ("-t", "2", "--delay", "100ms"),
}


class SinirHata(Exception):
    pass


# --- döngü bekçisi ----------------------------------------------------------------------------------------

def _dosya() -> Path:
    return ayar.veri_dizini() / "sinir.json"


def _uyar(metin: str):
    print(f"uyarı: döngü bekçisi: {metin}", file=sys.stderr)


@contextlib.contextmanager
def _kilit():
    """Ayrı kilit dosyası: sinir.json her yazımda yenisiyle değiştiği için kendisi kilitlenemez."""
    fd = None
    if fcntl is not None:
        try:
            dizin = ayar.dizin_hazirla(ayar.veri_dizini())
            fd = os.open(dizin / "sinir.json.kilit", os.O_RDWR | os.O_CREAT, 0o600)
            fcntl.flock(fd, fcntl.LOCK_EX)
        except OSError as e:
            _uyar(f"kilit alınamadı, kilitsiz sürüyor ({e.strerror})")
    try:
        yield
    finally:
        if fd is not None:
            os.close(fd)


def _gecerli(veri) -> bool:
    if not isinstance(veri, dict) or not isinstance(veri.get("komutlar"), dict):
        return False
    for k in veri["komutlar"].values():
        if not isinstance(k, dict) or type(k.get("sayac")) is not int or k["sayac"] < 0:
            return False
        if type(k.get("zaman")) not in (int, float) or not math.isfinite(k["zaman"]):
            return False
        if not isinstance(k.get("bulgular"), (str, type(None))):
            return False
    return True


def _oku() -> dict:
    """Komut kayıtları. Okunamayan dosya taramayı durdurmaz: kenara alınır, sıfırlama stderr'e yazılır."""
    yol = _dosya()
    try:
        veri = json.loads(yol.read_text(encoding="utf-8"))
        if _gecerli(veri):
            return veri["komutlar"]
        neden = "beklenmeyen biçim"
    except FileNotFoundError:
        return {}
    except OSError as e:
        neden = e.strerror
    except (ValueError, RecursionError, OverflowError):
        neden = "bozuk JSON"
    kenar = yol.with_name(yol.name + ".bozuk")
    try:
        os.replace(yol, kenar)
        sonuc = f"dosya {kenar} olarak saklandı"
    except OSError:
        sonuc = "dosya kenara alınamadı"
    _uyar(f"{yol} okunamadı ({neden}); yineleme sayaçları sıfırlandı, {sonuc}")
    return {}


def _guncel_sayac(kayit: dict | None, simdi: float) -> int:
    """Süresi geçmiş sayaç 0'dır; saat geri alındıysa da 0, yoksa komut belirsiz süre kilitli kalırdı."""
    if kayit is None or not 0 <= simdi - kayit["zaman"] < BEKLEME_SN:
        return 0
    return kayit["sayac"]


def anahtar(komut: list[str]) -> str:
    return hashlib.sha256(json.dumps(list(komut)).encode("ascii")).hexdigest()


def denetle(komut: list[str], simdi: float | None = None) -> None:
    """Komut art arda AZAMI_SONUCSUZ kez sonuçsuz kaldıysa SinirHata. Ret kaydedilmez, bekleme uzamaz."""
    with _kilit():
        kayit = _oku().get(anahtar(komut))
    simdi = time.time() if simdi is None else simdi
    if _guncel_sayac(kayit, simdi) < AZAMI_SONUCSUZ:
        return
    bitis = kayit["zaman"] + BEKLEME_SN
    saat = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(math.ceil(bitis)))
    raise SinirHata(f"aynı komut aynı hedefe art arda {kayit['sayac']} kez sonuçsuz çalıştı (hata ya da değişmeyen "
                    f"bulgular); yineleme reddedildi. Durup kullanıcıya özet verin. Yeniden denenebilir: {saat} "
                    f"(yaklaşık {math.ceil((bitis - simdi) / 60)} dk sonra)")


def kaydet(komut: list[str], parmak_izleri: list[str], hatali: bool, simdi: float | None = None) -> None:
    """Biten koşuyu işler. Hatalı koşunun bulguları eksik olabileceğinden karşılaştırma kümesini değiştirmez."""
    a = anahtar(komut)
    kume = hashlib.sha256(json.dumps(sorted(set(parmak_izleri))).encode("ascii")).hexdigest()
    with _kilit():
        kayitlar = _oku()
        simdi = time.time() if simdi is None else simdi
        eski = kayitlar.get(a)
        onceki = eski["bulgular"] if eski else None
        sonucsuz = hatali or kume == onceki
        kayitlar = {k: v for k, v in kayitlar.items() if abs(simdi - v["zaman"]) <= SAKLAMA_SN}
        kayitlar[a] = {"sayac": _guncel_sayac(eski, simdi) + 1 if sonucsuz else 0, "zaman": simdi,
                       "bulgular": onceki if hatali else kume}
        try:
            ayar.json_yaz(_dosya(), {"surum": 1, "komutlar": kayitlar})
        except OSError as e:  # tarama bitti; sayaç yazılamadı diye sonucu kaybolmasın
            _uyar(f"koşu kaydedilemedi, bu koşu sayılmayacak ({e.strerror})")


# --- istek hızı -------------------------------------------------------------------------------------------

class Hiz:
    """Hedef başına hız sınırı. Sıra kilit altında ayrılır, uyku kilit dışındadır: hedefler birbirini bekletmez."""

    def __init__(self, saniyede: float, saat=time.monotonic, uyu=time.sleep):
        if not (math.isfinite(saniyede) and saniyede > 0):
            raise ValueError("saniyede sıfırdan büyük, sonlu bir sayı olmalı")
        self._aralik = 1.0 / saniyede
        self._saat, self._uyu = saat, uyu
        self._kilit = threading.Lock()
        self._sonraki: dict[str, float] = {}
        self._esik = BUDAMA_ESIGI

    def bekle(self, hedef: str) -> None:
        with self._kilit:
            simdi = self._saat()
            sira = max(simdi, self._sonraki.get(hedef, simdi))
            self._sonraki[hedef] = sira + self._aralik
            if len(self._sonraki) > self._esik:
                # Sırası geçmiş hedef artık kimseyi bekletmez. Eşik kalanın iki katı: her istekte baştan taranmasın.
                self._sonraki = {h: s for h, s in self._sonraki.items() if s > simdi}
                self._esik = max(BUDAMA_ESIGI, 2 * len(self._sonraki))
        if sira > simdi:
            self._uyu(sira - simdi)


# --- dış araçlar ------------------------------------------------------------------------------------------

def arac_bayraklari(arac: str) -> list[str]:
    """Aracın hız/eşzamanlılık bayrakları; komut satırında böyle bir bayrağı yoksa []."""
    return list(ARAC_BAYRAKLARI.get(arac, ()))
