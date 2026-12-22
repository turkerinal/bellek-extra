"""Tur akışı ve komutlar: tur | durum | kur | kaldir."""

from __future__ import annotations

import argparse
import fcntl
import re
import sys
import time
from pathlib import Path

from . import ayar as A
from . import eylem, otoguncelle, surum
from .denetim import Denetci, calistir, sorun

BIRIM = "bellek-servis"
_TEKRAR_RE = re.compile(r"^(.*) \(×(\d+)\)$")
_ART_ARDA_RE = re.compile(r"\(\d+ art arda\)")


def _detay_parcalari(metin: str) -> set[str]:
    _, ayir, kalan = metin.partition(": ")
    if not ayir:
        return set()
    return {p.strip() for p in kalan.split(" | ") if p.strip()}


def _kotulesti_mi(eski_metin: str, yeni_metin: str) -> bool:
    """Önceden bildirilen sorun sayıca ya da ayrıntıca kötüleştiyse True; aynıysa ya da daraldıysa False."""
    if not eski_metin or yeni_metin == eski_metin:
        return False
    # Aynı senkron hatasında yalnız ardışık sayaç (`(3 art arda)` → `(5 art arda)`) artışı yeni sorun değildir.
    eski_norm = _ART_ARDA_RE.sub("(art arda)", eski_metin)
    yeni_norm = _ART_ARDA_RE.sub("(art arda)", yeni_metin)
    if yeni_norm == eski_norm:
        return False
    eski_sablon = re.sub(r"\d+", "N", eski_norm)
    yeni_sablon = re.sub(r"\d+", "N", yeni_norm)
    if eski_sablon == yeni_sablon:
        eski_s = [int(x) for x in re.findall(r"\d+", eski_norm)]
        yeni_s = [int(x) for x in re.findall(r"\d+", yeni_norm)]
        return any(y > e for e, y in zip(eski_s, yeni_s))
    eski_d = _detay_parcalari(eski_norm)
    yeni_d = _detay_parcalari(yeni_norm)
    if eski_d and yeni_d:
        if yeni_d <= eski_d:
            return False
        return True
    return True


def _kuyruk_sikistir(kuyruk: list[str], bas: int = 5, son: int = 25) -> list[str]:
    """Ardışık aynı iletileri `(×N)` ile birleştirir; 30'u aşarsa ilk 5 + son 25 öğeyi korur."""
    if not kuyruk:
        return []
    birlesik: list[tuple[str, int]] = []
    for oge in kuyruk:
        m = _TEKRAR_RE.match(oge)
        if m:
            kok, adet = m.group(1), int(m.group(2))
        else:
            kok, adet = oge, 1
        if birlesik and birlesik[-1][0] == kok:
            birlesik[-1] = (kok, birlesik[-1][1] + adet)
        else:
            birlesik.append((kok, adet))
    out = [f"{kok} (×{adet})" if adet > 1 else kok for kok, adet in birlesik]
    if len(out) > bas + son:
        # Sürüm haberi bir kez üretilir: araya sıkışsa da atılmaz.
        out = out[:bas] + [x for x in out[bas:-son] if x.startswith(surum.ONEK)] + out[-son:]
    return out


def _cikis_kodu(durum: dict, saat: float | None = None) -> int:
    """Bildirim 1 saatten uzun süredir VE en az 4 ardışık turda gidemiyorsa 1 (OnFailure)."""
    saat = time.time() if saat is None else saat
    ilk = durum.get("gonderim_hatasi")
    turlar = int(durum.get("gonderim_hata_turu", 0))
    if ilk is not None and (saat - ilk) > 3600 and turlar >= 4:
        return 1
    return 0


def tur(d: Denetci, durum: dict, bildir, saat: float | None = None, yerel_saat: int | None = None,
        kaydet=None, surum_izle=None, oto_guncelle=None, ek_guncelle=None) -> list[dict]:
    """`bildir` None ise bildirim kanalı yoktur: iletiler günlüğe (journal) yazılır, kuyrukta birikmez."""
    saat = time.time() if saat is None else saat
    yerel_saat = time.localtime(saat).tm_hour if yerel_saat is None else yerel_saat
    kaydet = (lambda: None) if kaydet is None else kaydet
    gun = time.strftime("%Y-%m-%d", time.localtime(saat))
    sorunlar = d.hepsi()

    yedek_bekleme = float(d.ayar.get("yedek_bekleme_saat", 2)) * 3600
    son_deneme = durum.get("yedek_son_deneme")
    yedek_beklemede = son_deneme is not None and (saat - son_deneme) < yedek_bekleme
    if durum["gunluk"] != gun and not yedek_beklemede:
        hata = eylem.yedekle(d, gun=gun)
        if hata is None:
            durum["gunluk"] = gun
            durum.pop("yedek_hatasi", None)
            durum.pop("yedek_son_deneme", None)
        else:
            durum["yedek_hatasi"] = hata
            durum["yedek_son_deneme"] = saat
        kaydet()
    if durum.get("yedek_hatasi"):
        sorunlar.append(sorun("yedek", durum["yedek_hatasi"]))

    hatalar = {s["anahtar"]: s for s in sorunlar if s["ciddiyet"] == "hata"}
    eski = durum["sorunlar"]
    # Düzelenler: 2 ardışık sağlıklı turdan sonra "Düzeldi" (tek turluk salınımda sayaç sıfırlanmaz).
    for k in [k for k in eski if k not in hatalar]:
        kayit = eski[k]
        kayit["duzelme_tur"] = int(kayit.get("duzelme_tur", 0)) + 1
        if kayit["duzelme_tur"] >= 2:
            if kayit.get("bildirildi"):
                durum["kuyruk"].append("Düzeldi: " + kayit.get("metin", k))
            del eski[k]
    teshise = []
    for k, s in hatalar.items():
        kayit = eski.setdefault(k, {"ilk": saat, "tur": 0, "bildirildi": False, "teshis": False, "duzelme_tur": 0})
        kayit["duzelme_tur"] = 0
        kayit["tur"] = int(kayit.get("tur", 0)) + 1
        onceki_bildirilen = kayit.get("son_bildirilen_metin") or kayit.get("metin", "")
        kayit["metin"] = s["metin"]
        onarim_notu = ""
        if s["onarim"] and saat - durum["onarimlar"].get(s["onarim"], 0) >= d.ayar["onarim_bekleme_saat"] * 3600:
            durum["onarimlar"][s["onarim"]] = saat
            kaydet()
            _, onarim_notu = eylem.onar(d, s["onarim"])
        if not kayit.get("bildirildi"):
            durum["kuyruk"].append("Sorun: " + s["metin"] + (f" → {onarim_notu}" if onarim_notu else ""))
            kayit["bildirildi"] = True
            kayit["son_bildirilen_metin"] = s["metin"]
        else:
            if onarim_notu:
                durum["kuyruk"].append(f"Onarım: {onarim_notu}")
            son_guncelleme = kayit.get("son_guncelleme")
            if _kotulesti_mi(onceki_bildirilen, s["metin"]) and (son_guncelleme is None or saat - son_guncelleme >= 3600):
                durum["kuyruk"].append("Güncelleme: " + s["metin"])
                kayit["son_guncelleme"] = saat
                kayit["son_bildirilen_metin"] = s["metin"]
        # İkinci turda da süren hata (onarım yetmedi) bir kez teşhise gider.
        if kayit["tur"] >= 2 and not kayit.get("teshis"):
            teshise.append((kayit, s))

    durum["teshisler"] = [t for t in durum["teshisler"] if saat - t < 86400]
    if teshise and d.ayar["teshis_zinciri"] and len(durum["teshisler"]) < d.ayar["teshis_gunluk_azami"]:
        durum["teshisler"].append(saat)
        for kayit, _ in teshise:
            kayit["teshis"] = True
        kaydet()
        durum["kuyruk"].append(eylem.teshis(d, [s for _, s in teshise]))

    if oto_guncelle:
        try:
            oto_guncelle(durum, saat)
            kaydet()
        except Exception as e:  # noqa: BLE001 - otomatik geçiş düşerse tur sürer, düşen raporlanır
            sorunlar.append(sorun("denetim:oto_guncelle", f"otomatik güncelleme çalışmadı: {type(e).__name__}: {e}", "uyari"))

    if ek_guncelle:
        try:
            ek_guncelle(durum, saat)
            kaydet()
        except Exception as e:  # noqa: BLE001 - ek paket güncellemesi düşerse tur sürer, düşen raporlanır
            sorunlar.append(sorun("denetim:ek_paket", f"ek paket güncellemesi çalışmadı: {type(e).__name__}: {e}", "uyari"))

    if surum_izle:
        try:
            surum_izle(durum)
            kaydet()
        except Exception as e:  # noqa: BLE001 - ölçüm düşerse tur sürer, düşen raporlanır
            sorunlar.append(sorun("denetim:surum", f"sürüm ölçümü yapılamadı: {type(e).__name__}: {e}", "uyari"))

    durum["uyarilar"] = [s["metin"] for s in sorunlar if s["ciddiyet"] == "uyari"]
    if durum["ozet"] != gun and yerel_saat >= d.ayar["ozet_saati"]:
        durum["ozet"] = gun
        durum["kuyruk"].append(f"Günlük özet: {len(hatalar)} hata, {len(durum['uyarilar'])} uyarı, yedek "
                               f"{'doğrulandı' if durum['gunluk'] == gun else 'ALINAMADI'}."
                               + "".join("\n- " + u[:140] for u in durum["uyarilar"][:5]))

    durum["izlenen_birimler"] = list(d.ayar["birimler"])
    durum["son_tur"] = saat
    if bildir is None:
        for oge in durum["kuyruk"]:
            print(oge)
        durum["kuyruk"] = []
        durum.pop("gonderim_hatasi", None)
        durum.pop("gonderim_hata_turu", None)
    elif durum["kuyruk"]:
        durum["kuyruk"] = _kuyruk_sikistir(durum["kuyruk"])
        # Kuyruk 3800 karakteri aşarsa parçalara bölünerek gönderilir; her başarılı parça hemen kuyruktan düşer
        # ve ara kayıt alınır (sessiz kesme ve kısmi başarıda çift gönderim olmaz).
        baslik = "bellek servisi\n\n"
        basarisiz = False
        while durum["kuyruk"]:
            secilen = []
            uzunluk = len(baslik)
            for oge in durum["kuyruk"]:
                ek = len(oge) + (2 if secilen else 0)
                if secilen and uzunluk + ek > 3800:
                    break
                secilen.append(oge)
                uzunluk += ek
            if bildir(baslik + "\n\n".join(secilen)):
                del durum["kuyruk"][:len(secilen)]
                kaydet()
            else:
                basarisiz = True
                break
        if not basarisiz:
            durum.pop("gonderim_hatasi", None)
            durum.pop("gonderim_hata_turu", None)
        else:
            durum.setdefault("gonderim_hatasi", saat)
            durum["gonderim_hata_turu"] = int(durum.get("gonderim_hata_turu", 0)) + 1
            durum["kuyruk"] = _kuyruk_sikistir(durum["kuyruk"])
    return sorunlar


def _tur_komutu(ayar: dict) -> int:
    A.DURUM_DIZINI.mkdir(parents=True, exist_ok=True)
    with open(A.DURUM_DIZINI / "kilit", "w") as kilit:
        try:
            fcntl.flock(kilit, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            print("başka bir tur sürüyor")
            return 0
        durum = A.durum_oku()
        d = Denetci(ayar)
        bildir = (lambda m: eylem.telegram(ayar, m)) if eylem.telegram_kurulu(ayar) else None
        sorunlar = tur(d, durum, bildir, kaydet=lambda: A.durum_yaz(durum),
                       surum_izle=surum.gercek(ayar, d),
                       oto_guncelle=lambda dm, sa: otoguncelle.calistir(
                           dm, ayar, d.calis, lambda: surum.motor_olc(ayar)["surum"], sa,
                           lambda: surum.motor_olc(ayar)),
                       ek_guncelle=lambda dm, sa: otoguncelle.ek_paketler(dm, ayar, d.calis, sa))
        A.durum_yaz(durum)
    for s in sorunlar:
        print(f"{s['ciddiyet']}: {s['metin']}")
    print(f"tur bitti: {len(sorunlar)} bulgu, bekleyen bildirim {len(durum['kuyruk'])}")
    # Bildirim 1 saattir ve 4 ardışık turdur gidemiyorsa birim başarısız olsun: OnFailure masaüstünden haber verir.
    return _cikis_kodu(durum)


def _durum_komutu() -> int:
    durum = A.durum_oku()
    _, aktif, _ = calistir(["systemctl", "--user", "is-active", BIRIM + ".timer"])
    son = durum["son_tur"]
    print(f"zamanlayıcı: {aktif.strip()} · son tur: {time.strftime('%F %T', time.localtime(son)) if son else 'yok'}")
    for s in durum["sorunlar"].values():
        print("hata: " + s["metin"])
    for u in durum["uyarilar"]:
        print("uyarı: " + u[:200])
    return 0


def _systemd_tirnak(yol: str) -> str:
    return '"' + yol.replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%") + '"'


def _birim_dizini() -> Path:
    return Path.home() / ".config/systemd/user"


def birim_metinleri(ayar: dict, kok: Path) -> dict[str, str]:
    # `hata-bildir@` paketin parçası değildir; kullanıcı kendi şablonunu kurmuşsa kullanılır.
    hata_satiri = "OnFailure=hata-bildir@%n.service\n" if (_birim_dizini() / "hata-bildir@.service").is_file() else ""
    return {
        BIRIM + ".service": f"""[Unit]
Description=bellek servisi: hafıza denetimi turu
After=network-online.target
Wants=network-online.target
{hata_satiri}
[Service]
Type=oneshot
WorkingDirectory={str(kok).replace('%', '%%')}
ExecStart={_systemd_tirnak(sys.executable)} -m bellek_servis tur
Environment=PYTHONUNBUFFERED=1
Environment="PATH=%h/.local/bin:/usr/local/bin:/usr/bin:/bin"
TimeoutStartSec=40min
MemoryMax=2G
Nice=10
""",
        BIRIM + ".timer": f"""[Unit]
Description=bellek servisi zamanlayıcısı

[Timer]
OnStartupSec=3min
OnCalendar=*:0/{int(ayar['aralik_dk'])}
Persistent=true

[Install]
WantedBy=timers.target
""",
    }


def _kur(ayar: dict, kaldir: bool) -> int:
    dizin = _birim_dizini()
    metinler = birim_metinleri(ayar, Path(__file__).resolve().parent.parent)
    if kaldir:
        calistir(["systemctl", "--user", "disable", "--now", BIRIM + ".timer"])
        for ad in metinler:
            (dizin / ad).unlink(missing_ok=True)
    else:
        dizin.mkdir(parents=True, exist_ok=True)
        for ad, metin in metinler.items():
            (dizin / ad).write_text(metin, encoding="utf-8")
    calistir(["systemctl", "--user", "daemon-reload"])
    if not kaldir:
        rc, _, err = calistir(["systemctl", "--user", "enable", "--now", BIRIM + ".timer"])
        if rc:
            print("kurulamadı: " + err, file=sys.stderr)
            return 1
    print("kaldırıldı" if kaldir else f"kuruldu: {ayar['aralik_dk']} dakikada bir")
    return 0


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="bellek_servis")
    p.add_argument("komut", choices=["tur", "durum", "kur", "kaldir"])
    k = p.parse_args(argv).komut
    if k == "durum":
        return _durum_komutu()
    ayar = A.yukle()
    return _tur_komutu(ayar) if k == "tur" else _kur(ayar, k == "kaldir")
