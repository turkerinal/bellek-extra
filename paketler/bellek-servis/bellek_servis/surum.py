"""Canlı motorun ve ÇALIŞAN botun sürümünü ölçer; değişince kuyruğa tek ileti koyar. Salt okunur.

Python sürecinin belleğindeki sürüm dışarıdan okunamaz. Diskteki sürüm yalnız süreç başladıktan sonra hiçbir
kaynak dosya değişmemişse çalışan sürüm sayılır; aynı süreç için o ölçüm sonradan disk değişse de geçerlidir."""

from __future__ import annotations

import hashlib
import os
import re
import time
from pathlib import Path

ONEK = "Sürüm değişikliği:"
_BOT_SURUMU = re.compile(r'^__version__\s*=\s*"([^"]+)"', re.M)


def _ozet(kok: Path, dosyalar) -> str:
    h = hashlib.sha256()
    for f in sorted(dosyalar):
        veri = f.read_bytes()
        h.update(f"{f.relative_to(kok).as_posix()}\0{len(veri)}\0".encode() + veri)
    return h.hexdigest()[:8]


def motor_olc(ayar: dict) -> dict:
    kok = Path(ayar["vault"]) / ".bellek" / "motor"
    try:
        surum = (kok / "VERSION").read_text(encoding="utf-8").strip()
        dosyalar = [f for f in kok.rglob("*") if f.is_file() and "__pycache__" not in f.parts and f.suffix != ".pyc"]
        return {"surum": surum or None, "kimlik": _ozet(kok, dosyalar) if surum else None}
    except OSError:  # güncelleme sırasında dizin yer değiştiriyor olabilir
        return {"surum": None, "kimlik": None}


def _baslangic_tiki(pid: int, proc: Path) -> int:
    return int((proc / str(pid) / "stat").read_text().rpartition(")")[2].split()[19])


def surec_baslangici(pid: int, proc: Path = Path("/proc")) -> float:
    """Sürecin başladığı an (epoch). /proc başlangıcı açılıştan beri (uyku dahil) sayar."""
    gecen = time.clock_gettime(time.CLOCK_BOOTTIME) - _baslangic_tiki(pid, proc) / os.sysconf("SC_CLK_TCK")
    return time.time() - gecen


def bot_olc(ayar: dict, calis, onceki: dict | None = None, proc: Path = Path("/proc")) -> dict:
    """`onceki`: daha önce güvenle ölçülmüş çalışan süreç."""
    sonuc = {"surum": None, "kimlik": None, "surec": None, "aktif": None, "neden": None}
    rc, out, _ = calis(["systemctl", "--user", "show", ayar["bot_birimi"], "-p", "MainPID", "-p", "ActiveState"])
    alan = dict(s.split("=", 1) for s in out.splitlines() if "=" in s)
    sonuc["aktif"] = alan.get("ActiveState") if rc == 0 else None
    pid = int(alan["MainPID"]) if alan.get("MainPID", "").isdigit() else 0
    if sonuc["aktif"] != "active" or not pid:
        sonuc["neden"] = "servis çalışmıyor ya da süreci okunamadı"
        return sonuc
    try:
        komut = (proc / str(pid) / "cmdline").read_bytes().split(b"\0")
        if b"yonlendirici" not in komut:
            sonuc["neden"] = "ana süreç beklenen bot değil"
            return sonuc
        sonuc["surec"] = f"{pid}:{_baslangic_tiki(pid, proc)}"
        boot = proc / "sys/kernel/random/boot_id"
        if boot.is_file():
            sonuc["surec"] += ":" + boot.read_text().strip()[:8]
        if onceki and onceki.get("surec") == sonuc["surec"] and onceki.get("surum"):
            return {**sonuc, "surum": onceki["surum"], "kimlik": onceki["kimlik"]}
        kok = (proc / str(pid) / "cwd").resolve() / "yonlendirici"
        baslangic = surec_baslangici(pid, proc)
        dosyalar = list(kok.rglob("*.py"))
        # ctime: zamanı koruyan kopyalar (cp -p, rsync) mtime'ı geri alır, ctime'ı alamaz.
        if any(max(s.st_mtime, s.st_ctime) > baslangic for s in (f.stat() for f in dosyalar)):
            sonuc["neden"] = "süreç başlangıcı dosyalardan eski (yeniden başlatma bekliyor olabilir)"
            return sonuc
        m = _BOT_SURUMU.search((kok / "__init__.py").read_text(encoding="utf-8"))
        if not m:
            sonuc["neden"] = "sürüm satırı bulunamadı"
            return sonuc
        return {**sonuc, "surum": m.group(1), "kimlik": _ozet(kok, dosyalar)}
    except (OSError, ValueError, IndexError) as e:
        sonuc["neden"] = f"okunamadı ({type(e).__name__})"
        return sonuc


def _sayilar(surum: str) -> list[int]:
    return [int(x) for x in re.findall(r"\d+", surum)]


def _fark(ad: str, eski: dict, yeni: dict) -> str | None:
    e, y = eski["surum"], yeni["surum"]
    if e == y:
        if eski["kimlik"] == yeni["kimlik"]:
            return None
        return f"{ad}: sürüm aynı ({y}), İÇERİK değişti ({eski['kimlik']} → {yeni['kimlik']})"
    return f"{ad} {'GERİ ALINDI' if _sayilar(y) < _sayilar(e) else 'güncellendi'}: {e} → {y}"


def _degerlendir(taban: dict, olcum: dict) -> tuple[dict, dict[str, str]]:
    """(tabana yazılacaklar, aynı anahtarlarla ileti satırları). Tabanı değiştirmez."""
    yaz, satirlar = {}, {}
    for alan, ad in (("motor", "Motor"), ("bot", "Çalışan bot")):
        eski, yeni = taban.get(alan), olcum[alan]
        if yeni["surum"]:
            deger = {k: yeni.get(k) for k in ("surum", "kimlik", "surec") if k in yeni}
            if deger != eski:
                yaz[alan] = deger
            if eski and (satir := _fark(ad, eski, yeni)):
                satirlar[alan] = satir
        elif (alan == "bot" and eski and yeni["aktif"] == "active" and yeni["surec"]
              and yeni["surec"] not in (eski.get("surec"), taban.get("olculemeyen"))):
            yaz["olculemeyen"] = yeni["surec"]
            satirlar["olculemeyen"] = (f"Bot yeni süreçte ama çalışan sürüm ÖLÇÜLEMEDİ: {yeni['neden']}. "
                            f"Son bilinen: {eski['surum']}")
    return yaz, satirlar


def izle(durum: dict, olc, doktor, uyku=time.sleep, bekleme: float = 30) -> None:
    """İlk ölçüm sessiz tabandır. Fark, kısa beklemeden sonra aynı çıkarsa tabana yazılır ve bir kez kuyruğa girer;
    taban ile kuyruk aynı durum dosyasındadır, gönderilemeyen ileti kaybolmaz."""
    taban = durum.setdefault("surumler", {})
    olcum = olc()
    if olcum["bot"]["surum"]:
        taban["calisan"] = dict(olcum["bot"])
    yaz, satirlar = _degerlendir(taban, olcum)
    if satirlar:
        uyku(bekleme)
        olcum = olc()
        ikinci = _degerlendir(taban, olcum)[0]
        # Yalnız iki ölçümde aynı çıkan bileşen kabul edilir; ötekisi sonraki tura kalır.
        yaz = {k: v for k, v in yaz.items() if ikinci.get(k) == v}
        satirlar = {k: s for k, s in satirlar.items() if k in yaz}
    taban.update(yaz)
    if not satirlar:
        return
    try:
        saglik = doktor()
    except Exception:  # noqa: BLE001 - doctor düşse de sürüm haberi gider
        saglik = "ölçülemedi"
    durum["kuyruk"].append("\n".join(
        [ONEK, *satirlar.values(), f"Doctor: {saglik}", f"Bot servisi: {olcum['bot']['aktif'] or 'ölçülemedi'}"]))


def doktor_ozeti(d) -> str:
    v = d._json("doctor", "doctor")
    h, u = len(v.get("errors") or []), len(v.get("warnings") or [])
    return f"{f'{h} HATA' if h else 'hata yok'}, {u} uyarı"


def gercek(ayar: dict, d):
    """Turun çağırdığı gerçek ölçüm."""
    def calistir(durum: dict) -> None:
        def olc():
            onceki = durum.get("surumler", {}).get("calisan")
            return {"motor": motor_olc(ayar), "bot": bot_olc(ayar, d.calis, onceki)}
        izle(durum, olc, lambda: doktor_ozeti(d))
    return calistir
