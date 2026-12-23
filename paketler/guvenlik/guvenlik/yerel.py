"""Yerel makine denetimi (root'suz): lynis --quick, ss ile tüm arayüzleri dinleyen portlar, güvenlik duvarı.

Ağa istek göndermez.
"""

import re
import socket
import time

from . import adim, araclar, bulgu
from .kosu import Kosu

DUVAR_BIRIMLERI = ("nftables", "firewalld", "ufw", "iptables")
GENIS_ADRESLER = ("0.0.0.0", "*", "[::]", "::")


def ss_ayristir(metin: str) -> list[dict]:
    """`ss -H -tulpn` çıktısı → [{"proto", "adres", "port", "surec"}] (yalnız dinleyenler)."""
    sonuc = []
    for satir in metin.splitlines():
        p = satir.split()
        if len(p) < 5:
            continue
        proto, durum = p[0], p[1]
        if proto == "tcp" and durum != "LISTEN":
            continue
        if proto == "udp" and durum not in ("UNCONN", "LISTEN"):
            continue
        yerel = p[4]
        adres, _, port = yerel.rpartition(":")
        adres = re.sub(r"%\S+$", "", adres).strip("[]")
        surec = ""
        m = re.search(r'users:\(\("([^"]+)"', satir)
        if m:
            surec = m.group(1)
        if port.isdigit():
            sonuc.append({"proto": proto, "adres": adres, "port": int(port), "surec": surec})
    return sonuc


def dinleyen_bulgulari(dinleyenler: list[dict], hedef: str) -> list[dict]:
    sonuc = []
    goruldu = set()
    for d in dinleyenler:
        if d["adres"] not in GENIS_ADRESLER:
            continue
        anahtar = (d["proto"], d["port"])
        if anahtar in goruldu:
            continue
        goruldu.add(anahtar)
        tehlikeli = d["port"] in (23, 21, 2375, 6379, 27017, 9200, 11211, 5900, 3389)
        ciddiyet = "yuksek" if tehlikeli else ("dusuk" if d["proto"] == "tcp" else "bilgi")
        sonuc.append(bulgu.yeni(
            "yerlesik", "yerel", ciddiyet, f"Tüm arayüzleri dinliyor: {d['proto']}/{d['port']} {d['surec']}".strip(),
            f"{hedef}:{d['proto']}/{d['port']}", hedef, kural=f"dinleyen|{d['proto']}|{d['port']}",
            aciklama="Servis yalnız localhost yerine bütün ağ arayüzlerinde dinliyor.",
            kanit=f"{d['adres']}:{d['port']} {d['surec']}",
            oneri="Gerekmiyorsa servisi kapatın ya da 127.0.0.1'e bağlayın; gerekiyorsa güvenlik duvarıyla "
                  "erişimi daraltın."))
    return sonuc


def duvar_durumu() -> dict:
    """systemctl is-active ile güvenlik duvarı birimleri (root gerekmez)."""
    if not araclar.bul("systemctl"):
        return {"okunabildi": False, "etkin": []}
    etkin = []
    for birim in DUVAR_BIRIMLERI:
        try:
            r = araclar.calistir(["systemctl", "is-active", birim], zaman_asimi=10)
        except araclar.AracHata:
            continue
        if r["stdout"].strip() == "active":
            etkin.append(birim)
    return {"okunabildi": True, "etkin": etkin}


def tara(argv: list[str] | None = None) -> dict:
    hedef = f"yerel:{socket.gethostname()}"
    kosu = Kosu("yerel", hedef, argv or ["yerel"])
    h = kosu.ham_yol
    b: list[dict] = []

    rapor = h("lynis-report.dat")
    b += adim.arac(kosu, "lynis", lambda y: [y, "audit", "system", "--quick", "--no-colors", "--report-file",
                                              str(rapor), "--logfile", str(h("lynis.log"))],
                   rapor, hedef, basarili_kodlar=(0, 1, 2, 64, 78))

    bas = time.monotonic()
    ss = araclar.bul("ss")
    if ss:
        r = araclar.calistir([ss, "-H", "-tulpn"], cikti=h("ss.txt"), zaman_asimi=20)
        dinleyenler = ss_ayristir(r["stdout"])
        y = dinleyen_bulgulari(dinleyenler, hedef)
        if r["kod"] != 0:
            kosu.hata("ss", f"çıkış kodu {r['kod']}")
        else:
            kosu.tamam("ss", round(time.monotonic() - bas, 2), len(y))
        kosu.ek["dinleyen_sayisi"] = len(dinleyenler)
        b += y
    else:
        kosu.atla("ss", "ss yok")

    duvar = duvar_durumu()
    kosu.ek["guvenlik_duvari"] = duvar
    if not duvar["okunabildi"]:
        kosu.atla("guvenlik-duvari", "systemctl yok; durum okunamadı")
    else:
        kosu.tamam("guvenlik-duvari", 0, 0 if duvar["etkin"] else 1)
        if not duvar["etkin"]:
            b.append(bulgu.yeni("yerlesik", "yerel", "orta", "Etkin güvenlik duvarı birimi görünmüyor", hedef, hedef,
                                kural="guvenlik-duvari-yok",
                                aciklama=f"{', '.join(DUVAR_BIRIMLERI)} birimlerinden hiçbiri etkin değil.",
                                oneri="nftables ya da firewalld'u etkinleştirip gelen bağlantıları varsayılan "
                                      "olarak reddedin (kural yazmak root ister; komutu kendiniz çalıştırın)."))
    return kosu.bitir(b)
