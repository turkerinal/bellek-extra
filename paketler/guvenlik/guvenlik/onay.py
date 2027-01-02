import json
import os
import select
import subprocess
import sys
import time
from pathlib import Path

from . import ayar

try:
    import pwd
except ImportError:
    pwd = None

SORU_SN = 120
BEKLEME_SN = SORU_SN + 60
SONUC_SINIRI = 1_000_000
MOTOR = Path(".bellek") / "motor"

ENGELLI_ORTAM = ("BELLEK_CLAUDE_HISTORY", "BELLEK_AGY_HISTORY", "BELLEK_CODEX_HISTORY", "BELLEK_OPENCODE_DB",
                 "CLAUDE_CONFIG_DIR", "CODEX_HOME", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "HOME")
AZAMI_METIN = 600

_ALT_SUREC = r"""
import json, os, sys
girdi, cikti = int(sys.argv[1]), int(sys.argv[2])
os.set_inheritable(girdi, False)
os.set_inheritable(cikti, False)

def sor():
    with os.fdopen(girdi, encoding="utf-8") as f:
        istek = json.load(f)
    sys.path.insert(0, istek["motor"])
    from importlib.util import find_spec
    from pathlib import Path
    from bellek import yetki
    kasa = Path(istek["kasa"])
    baglam = {"tur": "guvenlik", "duzey": "pin"}
    if find_spec("bellek.otonom") is not None:
        from bellek import duzey, otonom
        if duzey.baglam_duzeyi(baglam) != "pin" or otonom.kapsar("pin", kasa):
            return {"sonuc": "hata", "ileti": "bu bellek sürümünde otonom mod pin düzeyini sormadan onaylıyor; "
                                              "bellek'i güncelleyin"}
    try:
        karar = yetki.ask_consent(istek["baslik"], istek["metin"], timeout=istek["sure"], root=kasa, baglam=baglam)
    except yetki.YetkiError as e:
        return {"sonuc": "hata", "ileti": str(e)}
    return {"sonuc": "onay" if karar is True else "ret"}

try:
    sonuc = sor()
except BaseException as e:
    sonuc = {"sonuc": "hata", "ileti": f"bellek motoru onay soramadı ({type(e).__name__}: {e})"}
with os.fdopen(cikti, "w", encoding="utf-8") as f:
    json.dump(sonuc, f)
"""


class OnayHata(Exception):
    pass


def _motorlu(klasor: Path) -> bool:
    return (klasor / MOTOR / "bellek" / "yetki.py").is_file()


def _kasa_bul() -> Path:
    oneri = f"{ayar.ayar_dosyasi()} dosyasına \"bellek_vault\": \"<bellek kasasının tam yolu>\" yazın"
    if ayar.ayar_dosyasi().exists() and not isinstance(ayar.json_oku(ayar.ayar_dosyasi()), dict):
        raise OnayHata(f"onay sorulamadı: ayar dosyası bozuk: {ayar.ayar_dosyasi()}; düzeltin ya da silin")
    deger = ayar.ayar_oku().get("bellek_vault")
    if deger:
        kasa = Path(os.path.expanduser(str(deger)))
        if not kasa.is_absolute() or not _motorlu(kasa):
            raise OnayHata(f"onay sorulamadı: ayardaki bellek_vault ({deger}) motoru olan bir bellek kasasının tam "
                           f"yolu değil; {oneri}")
        return Path(os.path.realpath(kasa))
    raise OnayHata(f"onay sorulamadı: bellek kasası ayarlı değil; {oneri} (kasa ~/bellek-vault ise "
                   "`guvenlik kur` yazar)")


def _sonuc_oku(fd: int, son: float) -> bytes:
    veri = b""
    while len(veri) <= SONUC_SINIRI:
        if not select.select([fd], [], [], max(0.0, son - time.monotonic()))[0]:
            raise TimeoutError
        parca = os.read(fd, 65536)
        if not parca:
            break
        veri += parca
    return veri


def _motora_sor(istek: dict) -> tuple[int, bytes]:
    ortam = {k: v for k, v in os.environ.items() if k not in ENGELLI_ORTAM}
    ortam["HOME"] = pwd.getpwuid(os.getuid()).pw_dir
    son = time.monotonic() + BEKLEME_SN
    acik = set()
    surec = None
    try:
        istek_oku, istek_yaz = os.pipe()
        acik |= {istek_oku, istek_yaz}
        sonuc_oku, sonuc_yaz = os.pipe()
        acik |= {sonuc_oku, sonuc_yaz}
        surec = subprocess.Popen([sys.executable, "-I", "-B", "-X", "utf8", "-c", _ALT_SUREC,
                                  str(istek_oku), str(sonuc_yaz)], pass_fds=(istek_oku, sonuc_yaz), env=ortam)
        for fd in (istek_oku, sonuc_yaz):
            acik.discard(fd)
            os.close(fd)
        acik.discard(istek_yaz)
        with os.fdopen(istek_yaz, "w", encoding="utf-8") as f:
            json.dump(istek, f)
        veri = _sonuc_oku(sonuc_oku, son)
        return surec.wait(timeout=max(0.0, son - time.monotonic())), veri
    finally:
        for fd in acik:
            os.close(fd)
        if surec is not None and surec.poll() is None:
            surec.kill()
            surec.wait()


def iste(baslik: str, metin: str) -> None:
    if not baslik.strip() or not metin.strip():
        raise OnayHata("onay sorulamadı: başlık ya da metin boş")
    if os.name == "nt":
        raise OnayHata("onay sorulamadı: bu işletim sisteminde bellek onayı desteklenmiyor (Linux ya da macOS gerekir)")
    if len(metin) > AZAMI_METIN:
        raise OnayHata(f"onay sorulamadı: soru {len(metin)} karakter, en çok {AZAMI_METIN} olabilir. Daha az servis, daha "
                       "kısa not ya da adres verin.")
    kasa = _kasa_bul()
    try:
        kod, veri = _motora_sor({"motor": str(kasa / MOTOR), "kasa": str(kasa), "baslik": baslik, "metin": metin,
                                 "sure": SORU_SN})
    except (TimeoutError, subprocess.TimeoutExpired):
        raise OnayHata("onay alınamadı: süre doldu; komutu yeniden çalıştırın") from None
    except OSError as e:
        raise OnayHata(f"onay alınamadı: bellek motoru çalıştırılamadı ({e})") from e
    try:
        sonuc = json.loads(veri)
    except ValueError:
        sonuc = None
    if kod != 0 or not isinstance(sonuc, dict):
        raise OnayHata(f"onay alınamadı: bellek motoru sonuç vermeden kapandı (çıkış kodu {kod})")
    if sonuc.get("sonuc") == "onay":
        return
    raise OnayHata(sonuc.get("ileti") or "onay verilmedi: kullanıcı reddetti ya da süre doldu")
