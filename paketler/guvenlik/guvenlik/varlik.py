"""Varlık keşfi: bu makinenin ayarlarında geçen uzak sunucu/alan adı adaylarını (VPS, kendi alan adlarınız) bulur.

Ağa çıkmaz, kimlik doğrulamaya kalkışmaz, dışarıya tek istek göndermez: yalnız yerel dosyaları okur
(~/.ssh/known_hosts, ~/.ssh/config, git uzak adresleri, /etc/hosts). Bulgular yalnız **aday**dır; kapsama
eklenmeleri ve taranmaları kullanıcının onayına tabidir. `kapsam ekle` kuralı aynen geçerlidir: genel hedef
`--genel` sahiplik beyanı ve bellek onayı ister; bu modül kendiliğinden kapsam eklemez.
"""

import re
import time
from pathlib import Path

from . import ayar, temiz

# Genel SaaS barındırma adları: kullanıcının kendi sunucusu değildir, aday sayılmaz.
_HARIC = ("github.com", "gitlab.com", "bitbucket.org", "pypi.org", "npmjs.org", "raw.githubusercontent.com",
          "crates.io", "hub.docker.com", "ghcr.io", "archive.org", "google.com", "cloudflare.com")
_YEREL_UZANTI = (".local", ".lan", ".home", ".internal", ".localhost", ".arpa", ".invalid")
_ETIKET = r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
_AD = re.compile(rf"^(?:{_ETIKET}\.)+[A-Za-z]{{2,}}$")
_IP = re.compile(r"^\d{1,3}(?:\.\d{1,3}){3}$")


def _yerel_mi(host: str) -> bool:
    h = host.lower().rstrip(".")
    if h in ("localhost",) or h.endswith(_YEREL_UZANTI):
        return True
    if _IP.match(h):
        try:
            oktetler = [int(x) for x in h.split(".")]
        except ValueError:
            return True
        if any(o < 0 or o > 255 for o in oktetler):
            return True
        return (oktetler[0] in (10, 127) or (oktetler[0] == 192 and oktetler[1] == 168)
                or (oktetler[0] == 172 and 16 <= oktetler[1] <= 31) or oktetler[0] == 169 and oktetler[1] == 254)
    return False


def _aday(host: str) -> str | None:
    h = host.lower().strip("[]").rstrip(".")
    if not h or _yerel_mi(h):
        return None
    if any(h == x or h.endswith("." + x) for x in _HARIC):
        return None
    if _IP.match(h):
        return h
    if ":" in h:  # IPv6 adayı değil
        return None
    return h if _AD.match(h) else None


def _known_hosts(ev: Path) -> list[tuple[str, str]]:
    f = ev / ".ssh" / "known_hosts"
    sonuc = []
    if not f.is_file():
        return sonuc
    try:
        satirlar = f.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return sonuc
    for s in satirlar:
        if not s.strip() or s.lstrip().startswith("#"):
            continue
        parca = s.split()[0]
        for alan in parca.split(","):
            host = alan.split("]")[0].strip("[")
            a = _aday(host)
            if a:
                sonuc.append((a, "ssh known_hosts"))
    return sonuc


def _ssh_config(ev: Path) -> list[tuple[str, str]]:
    f = ev / ".ssh" / "config"
    sonuc = []
    if not f.is_file():
        return sonuc
    try:
        satirlar = f.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return sonuc
    for s in satirlar:
        m = re.match(r"^\s*Host(?:Name)?\s+(.+)$", s, re.IGNORECASE)
        if not m:
            continue
        for kelime in m.group(1).split():
            if kelime.startswith("!") or "*" in kelime or "?" in kelime:
                continue
            a = _aday(kelime)
            if a:
                sonuc.append((a, "ssh config"))
    return sonuc


def _git_uzaklar(dizinler: list[str]) -> list[tuple[str, str]]:
    sonuc = []
    for d in dizinler or []:
        kok = Path(d).expanduser()
        if not kok.is_dir():
            continue
        for gc in (kok / ".git" / "config",):
            if not gc.is_file():
                continue
            try:
                metin = gc.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            for m in re.finditer(r"url\s*=\s*(\S+)", metin):
                url = m.group(1)
                # git@host:yol ya da https://host/yol
                m2 = re.match(r"^(?:[a-z+]+://)?(?:[^@/]+@)?([^/:]+)", url)
                if m2:
                    a = _aday(m2.group(1))
                    if a:
                        sonuc.append((a, "git uzak adresi"))
    return sonuc


def _etc_hosts() -> list[tuple[str, str]]:
    sonuc = []
    f = Path("/etc/hosts")
    if not f.is_file():
        return sonuc
    try:
        for s in f.read_text(encoding="utf-8", errors="replace").splitlines():
            s = s.split("#", 1)[0].strip()
            if not s:
                continue
            for ad in s.split()[1:]:
                a = _aday(ad)
                if a:
                    sonuc.append((a, "hosts dosyası"))
    except OSError:
        pass
    return sonuc


def kesfet(ek_dizinler: list[str] | None = None, ev: Path | None = None) -> dict:
    """Aday uzak hedefleri listeler (kaynaklarıyla birlikte); ağa istek atmaz, kapsama eklemez."""
    ev = Path(ev) if ev is not None else Path.home()
    ham = _known_hosts(ev) + _ssh_config(ev) + _git_uzaklar(ek_dizinler or []) + _etc_hosts()
    adaylar: dict[str, dict] = {}
    for deger, kaynak in ham:
        kayit = adaylar.setdefault(deger, {"deger": deger, "tur": "host", "kaynaklar": []})
        if kaynak not in kayit["kaynaklar"]:
            kayit["kaynaklar"].append(kaynak)
    liste = sorted(adaylar.values(), key=lambda x: x["deger"])
    veri = {"surum": 1, "zaman": time.strftime("%Y-%m-%dT%H:%M:%S"), "adaylar": liste, "sayi": len(liste)}
    ayar.json_yaz(ayar.veri_dizini() / "varliklar.json", veri)
    return veri


def satirlar(veri: dict) -> list[str]:
    satir = [f"varlık adayı: {veri['sayi']} (ağa istek atılmadı; kapsama ekleme onay ister)"]
    for a in veri["adaylar"][:18]:
        satir.append(f"  {temiz.metin(a['deger'], 60):<45} {', '.join(a['kaynaklar'])}")
    if veri["sayi"] > 18:
        satir.append(f"  … {veri['sayi'] - 18} aday daha (--json)")
    if not veri["sayi"]:
        satir.append("  aday yok (ssh config/known_hosts, git uzakları ya da /etc/hosts'ta uzak hedef görülmedi)")
    return satir
