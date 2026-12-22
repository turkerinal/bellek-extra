"""Ayar, durum dosyası ve yollar. Ayar: ~/.config/bellek-servis/ayar.json (eksik alan varsayılandan)."""

from __future__ import annotations

import copy
import json
import math
import os
import threading
import time
from pathlib import Path


def _dizin(env: str, yedek: str) -> Path:
    return Path(os.environ.get(env) or Path.home() / yedek)


AYAR_DIZINI = _dizin("BELLEK_SERVIS_AYAR", ".config/bellek-servis")
DURUM_DIZINI = _dizin("BELLEK_SERVIS_DURUM", ".local/state/bellek-servis")

def _varsayilan_kasa() -> str:
    cfg = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "bellek" / "config.json"
    try:
        veri = json.loads(cfg.read_text(encoding="utf-8"))
        if isinstance(veri, dict) and isinstance(veri.get("vault"), str) and veri["vault"].strip():
            return str(Path(veri["vault"]).expanduser())
    except (OSError, ValueError):
        pass
    return str(Path.home() / "bellek-vault")


VARSAYILAN = {
    "vault": str(Path.home() / "bellek-vault"),
    "aralik_dk": 15,
    # Etkin (enabled) olduğu hâlde çalışmayan birim yeniden başlatılır; devre dışı birime dokunulmaz.
    "birimler": [
        "bellek-gece.timer",
        "telegram-yonlendirici.service",
        "bellek-bakim.timer",
        "bellek-servis.timer",
    ],
    "gece_birimi": "bellek-gece.service",
    # Çalışan sürümü ölçülen bot (salt okunur).
    "bot_birimi": "telegram-yonlendirici.service",
    "gece_azami_saat": 36,
    "onarim_bekleme_saat": 6,
    # Salt okunur yapay zekâ teşhisi (cli veya cli:model), sırayla; biri düşerse sonraki. Boş liste: kapalı (varsayılan).
    # Açmak için ör. ["opencode", "claude:sonnet", "agy"]: sorun metinleri o CLI'nin modeline gider ve kota harcar.
    "teshis_zinciri": [],
    "teshis_gunluk_azami": 3,
    "teshis_sure_sn": 300,
    "ozet_saati": 9,
    # Yayımlanmış (vX.Y.Z) yeni motor sürümüne sormadan geçiş; varsayılan kapalı. Ağ denetimi en çok bu aralıkla.
    "otomatik_guncelleme": False,
    "otomatik_guncelleme_aralik_saat": 6,
    # Yüklü ek paketlerin kendiliğinden güncellenmesi (motor: `bellek extra otomatik`); false ile kapatılır.
    "ek_paket_guncelleme": True,
    "ek_paket_aralik_saat": 1,
    "yedek_adet": 7,
    "yedek_bekleme_saat": 2,
    # Telegram: yönlendirici botunun token'ı ve eşleşmiş sohbeti salt okunur kullanılır.
    "telegram_ayar": str(Path.home() / ".config/telegram-yonlendirici"),
    "telegram_durum": str(Path.home() / ".local/state/telegram-yonlendirici/durum.json"),
}


def _birimleri_birlestir(varsayilan: list[str], ozel) -> list[str]:
    if ozel is None:
        return list(varsayilan)
    if not isinstance(ozel, list) or not all(isinstance(x, str) for x in ozel):
        raise ValueError("ayar.json içinde 'birimler' metin listesi olmalı")
    birlesik: list[str] = []
    for ad in [*varsayilan, *ozel]:
        temiz = ad.strip()
        if temiz and temiz not in birlesik:
            birlesik.append(temiz)
    return birlesik


def yukle() -> dict:
    ayar = copy.deepcopy(VARSAYILAN)
    ayar["vault"] = _varsayilan_kasa()
    p = AYAR_DIZINI / "ayar.json"
    if p.is_file():
        veri = json.loads(p.read_text(encoding="utf-8"))
        if not isinstance(veri, dict):
            raise ValueError(f"{p} bir JSON nesnesi olmalı")
        ozel_birimler = veri.get("birimler") if "birimler" in veri else None
        ayar.update(veri)
        if "birimler" in veri:
            ayar["birimler"] = _birimleri_birlestir(VARSAYILAN["birimler"], ozel_birimler)
    return ayar


def _tam_sayi(x) -> bool:
    return isinstance(x, int) and not isinstance(x, bool)


def _sonlu_sayi(x) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def _dizin_fsync(dizin: Path) -> None:
    try:
        dfd = os.open(dizin, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(dfd)
    except OSError:
        pass
    finally:
        os.close(dfd)


def _durum_dogrula(veri) -> dict:
    if not isinstance(veri, dict):
        raise TypeError("durum.json nesne değil")
    if "sorunlar" in veri:
        s = veri["sorunlar"]
        if not isinstance(s, dict):
            raise TypeError("durum.json alanı bozuk: sorunlar")
        for k, v in s.items():
            if not isinstance(k, str) or not isinstance(v, dict):
                raise TypeError(f"durum.json sorunlar öğesi bozuk: {k!r}")
            if "bildirildi" in v and not isinstance(v["bildirildi"], bool):
                raise TypeError(f"durum.json sorunlar.bildirildi bozuk: {k}")
            if "teshis" in v and not isinstance(v["teshis"], bool):
                raise TypeError(f"durum.json sorunlar.teshis bozuk: {k}")
            if "tur" in v and not _tam_sayi(v["tur"]):
                raise TypeError(f"durum.json sorunlar.tur bozuk: {k}")
            if "duzelme_tur" in v and not _tam_sayi(v["duzelme_tur"]):
                raise TypeError(f"durum.json sorunlar.duzelme_tur bozuk: {k}")
            if "ilk" in v and not _sonlu_sayi(v["ilk"]):
                raise TypeError(f"durum.json sorunlar.ilk bozuk: {k}")
            if "metin" in v and not isinstance(v["metin"], str):
                raise TypeError(f"durum.json sorunlar.metin bozuk: {k}")
            if "son_bildirilen_metin" in v and not isinstance(v["son_bildirilen_metin"], str):
                raise TypeError(f"durum.json sorunlar.son_bildirilen_metin bozuk: {k}")
            if "son_guncelleme" in v and not _sonlu_sayi(v["son_guncelleme"]):
                raise TypeError(f"durum.json sorunlar.son_guncelleme bozuk: {k}")
    if "onarimlar" in veri:
        o = veri["onarimlar"]
        if not isinstance(o, dict) or not all(isinstance(k, str) and _sonlu_sayi(v) for k, v in o.items()):
            raise TypeError("durum.json alanı bozuk: onarimlar")
    if "teshisler" in veri:
        t = veri["teshisler"]
        if not isinstance(t, list) or not all(_sonlu_sayi(x) for x in t):
            raise TypeError("durum.json alanı bozuk: teshisler")
    if "kuyruk" in veri:
        q = veri["kuyruk"]
        if not isinstance(q, list) or not all(isinstance(x, str) for x in q):
            raise TypeError("durum.json alanı bozuk: kuyruk")
    if "uyarilar" in veri:
        u = veri["uyarilar"]
        if not isinstance(u, list) or not all(isinstance(x, str) for x in u):
            raise TypeError("durum.json alanı bozuk: uyarilar")
    if "surumler" in veri:
        v = veri["surumler"]
        if not isinstance(v, dict) or not all(
                isinstance(x, str) if k == "olculemeyen" else
                isinstance(x, dict) and isinstance(x.get("surum"), str) and isinstance(x.get("kimlik"), str)
                for k, x in v.items()):
            raise TypeError("durum.json alanı bozuk: surumler")
    if "otoguncelle" in veri:
        o = veri["otoguncelle"]
        if not isinstance(o, dict) or not _sonlu_sayi(o.get("sonraki", 0)) or not isinstance(o.get("basarisiz", ""), str):
            raise TypeError("durum.json alanı bozuk: otoguncelle")
    if "izlenen_birimler" in veri:
        b = veri["izlenen_birimler"]
        if not isinstance(b, list) or not all(isinstance(x, str) for x in b):
            raise TypeError("durum.json alanı bozuk: izlenen_birimler")
    for alan in ("gunluk", "ozet"):
        if alan in veri and not isinstance(veri[alan], str):
            raise TypeError(f"durum.json alanı bozuk: {alan}")
    if "son_tur" in veri and veri["son_tur"] is not None and not _sonlu_sayi(veri["son_tur"]):
        raise TypeError("durum.json alanı bozuk: son_tur")
    if "yedek_hatasi" in veri and veri["yedek_hatasi"] is not None and not isinstance(veri["yedek_hatasi"], str):
        raise TypeError("durum.json alanı bozuk: yedek_hatasi")
    for alan in ("yedek_son_deneme", "gonderim_hatasi"):
        if alan in veri and veri[alan] is not None and not _sonlu_sayi(veri[alan]):
            raise TypeError(f"durum.json alanı bozuk: {alan}")
    if "gonderim_hata_turu" in veri and not _tam_sayi(veri["gonderim_hata_turu"]):
        raise TypeError("durum.json alanı bozuk: gonderim_hata_turu")
    return veri


def _karantina_yolu(p: Path) -> Path:
    damga = int(time.time())
    hedef = p.with_name(f"{p.name}.bozuk-{damga}")
    if not hedef.exists():
        return hedef
    for i in range(1, 100):
        aday = p.with_name(f"{p.name}.bozuk-{damga}-{i}")
        if not aday.exists():
            return aday
    return p.with_name(f"{p.name}.bozuk-{damga}-{os.getpid()}")


def _atomik_bayt_yaz(p: Path, veri: bytes, mod: int = 0o600) -> None:
    g = p.with_name(f".{p.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    fd = os.open(g, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mod)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(veri)
            f.flush()
            os.fsync(f.fileno())
        os.replace(g, p)
        _dizin_fsync(p.parent)
    except BaseException:
        try:
            g.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def durum_oku() -> dict:
    bos = {"sorunlar": {}, "onarimlar": {}, "teshisler": [], "gunluk": "", "ozet": "", "kuyruk": [], "son_tur": None,
           "uyarilar": [], "izlenen_birimler": []}
    p = DURUM_DIZINI / "durum.json"
    bak = p.with_name(p.name + ".bak")
    try:
        veri = _durum_dogrula(json.loads(p.read_text(encoding="utf-8")))
        bos.update(veri)
    except FileNotFoundError:
        pass
    except (ValueError, TypeError, UnicodeDecodeError) as e:
        try:
            os.replace(p, _karantina_yolu(p))
            _dizin_fsync(p.parent)
        except OSError:
            pass
        kurtarildi = False
        if bak.is_file():
            try:
                bak_veri = _durum_dogrula(json.loads(bak.read_text(encoding="utf-8")))
                bos.update(bak_veri)
                kurtarildi = True
                try:
                    _atomik_bayt_yaz(p, json.dumps(bos, ensure_ascii=False, indent=1).encode("utf-8"))
                except OSError:
                    pass
            except (ValueError, TypeError, UnicodeDecodeError, OSError):
                try:
                    os.replace(bak, _karantina_yolu(bak))
                    _dizin_fsync(bak.parent)
                except OSError:
                    pass
        if kurtarildi:
            bos["kuyruk"].append(f"Servis durum dosyası bozuktu ({type(e).__name__}); kenara alındı, yedekten (.bak) kurtarıldı.")
        else:
            bos["kuyruk"].append(f"Servis durum dosyası bozuktu ({type(e).__name__}); kenara alındı.")
    except OSError as e:
        bos["kuyruk"].append(f"Servis durum dosyası okunamadı ({type(e).__name__}).")
    return bos


def durum_yaz(durum: dict) -> None:
    DURUM_DIZINI.mkdir(parents=True, exist_ok=True)
    p = DURUM_DIZINI / "durum.json"
    bak = p.with_name(p.name + ".bak")
    yeni = json.dumps(durum, ensure_ascii=False, indent=1).encode("utf-8")
    if p.is_file():
        try:
            _atomik_bayt_yaz(bak, p.read_bytes())
        except OSError:
            pass
    elif not bak.exists():
        _atomik_bayt_yaz(bak, yeni)
    _atomik_bayt_yaz(p, yeni)
