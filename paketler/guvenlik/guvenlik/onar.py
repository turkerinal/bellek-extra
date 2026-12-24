"""Onarım ve yeni amaç planı: eski/güvensiz cihazı güvenli hale getirmek ya da başka amaçla kullanmak.

Planlar deterministik şablonlardır; değişiklikler yedekle-uygula-geri al düzenindedir. Komutlar cihazda
`komut.Oturum` ile çalıştırılır; güçlü/elle onay isteyen adımlar varsayılan olarak atlanır. Ağa kendiliğinden
çıkılmaz, onay bu modülde sorulmaz: yetki kapısı `komut.Oturum` içindedir.
"""

import re

from . import kanit, temiz

AMACLAR = ("sikilastir", "openwrt", "ev-sunucusu", "sunucu", "ozet")


class KomutYok(ImportError):
    """Cihaz komutu modülü (komut.py) yok."""


# Tehlikeli kabuk komutları: plan şablonu dışından gelen adımlara karşı son savunma.
_TEHLIKELI = (
    re.compile(r"(?:^|[;&|]\s*)rm\s+(?:-[a-zA-Z]*[rf][a-zA-Z]*\s+)+/(?:\s|$|[;*&|])"),
    re.compile(r"(?:^|[;&|]\s*)mkfs(?:\.[a-z0-9]+)?\b"),
    re.compile(r"\bdd\b[^\n;&|]*\bof=/dev/"),
)
_SIR = re.compile(
    r"(?i)\b(parola|password|passwd|pwd|secret|token|api[_-]?key|şifre|sifre)\b"
    r"(\s*[:=]\s*)([^\s,;\"']+)")
_SSHPASS = re.compile(r"(?i)\b(sshpass\s+-p\s+)(\S+)")
_GUVENLI_FIRMWARE = re.compile(r"^[A-Za-z0-9._/@+-]{1,200}$")
_SHA256 = re.compile(r"^[0-9a-fA-F]{64}$")


def oturum_ac(servis: str, kullanici: str, parola: str, oturum_fabrikasi=None):
    """Cihaz oturumu açar: testlerde fabrika kullanılır, yoksa `komut.Oturum` yetkiyi denetleyerek açılır."""
    if oturum_fabrikasi is not None:
        return oturum_fabrikasi(servis, kullanici, parola)
    try:
        from . import komut
    except ImportError as e:
        raise KomutYok("cihaz oturumu için komut modülü yok") from e
    if komut is None:
        raise KomutYok("cihaz oturumu için komut modülü yok")
    return komut.Oturum(servis, kullanici, parola)


def _adim(no: int, aciklama: str, komut: str, guclu: bool = False, geri_al=None, **ek) -> dict:
    adim = {
        "no": no,
        "aciklama": aciklama,
        "komut": komut,
        "guclu": bool(guclu),
        "geri_al": geri_al,
    }
    adim.update(ek)
    return adim


def _sikilastir_adimlari() -> list[dict]:
    return [
        _adim(1, "Sistem kimliği ve sürüm bilgisini oku", "uname -a; id; cat /etc/os-release 2>/dev/null", False, None),
        _adim(2, "Açık servisleri ve dinleyen portları listele",
              "systemctl list-unit-files --state=enabled 2>/dev/null; ss -tulpn 2>/dev/null || netstat -tulpn 2>/dev/null",
              False, None),
        _adim(3, "Ayarların yedeğini al", "cp -a /etc /tmp/guvenlik-yedek-$(date +%s)", True, None),
        _adim(4, "Güvenlik duvarında gelen bağlantıları varsayılan reddet (ufw yoksa atla)",
              "command -v ufw >/dev/null 2>&1 && ufw default deny incoming || echo 'ufw yok, adım atlandı'",
              True, "command -v ufw >/dev/null 2>&1 && ufw default allow incoming || true"),
        _adim(5, "Telnet servisini kapat (varsa)",
              "systemctl disable --now telnet.socket 2>/dev/null || true",
              True, "systemctl enable --now telnet.socket 2>/dev/null || true"),
        _adim(6, "SSH'ta parola ile oturum açmayı kapat",
              "sed -ri 's/^#?PasswordAuthentication.*/PasswordAuthentication no/' /etc/ssh/sshd_config "
              "&& (systemctl reload sshd 2>/dev/null || systemctl reload ssh 2>/dev/null || true)",
              True, "sed -ri 's/^PasswordAuthentication no/PasswordAuthentication yes/' /etc/ssh/sshd_config "
                    "&& (systemctl reload sshd 2>/dev/null || systemctl reload ssh 2>/dev/null || true)"),
        _adim(7, "Bekleyen güncellemeleri listele (salt okunur)",
              "command -v apt >/dev/null 2>&1 && apt list --upgradable 2>/dev/null || true",
              False, None),
    ]


def _openwrt_adimlari(bilgi: dict | None) -> tuple[list[dict], list[str]]:
    bilgi = bilgi if isinstance(bilgi, dict) else {}
    firmware = bilgi.get("firmware")
    sha = bilgi.get("sha256")
    if not isinstance(firmware, str) or not _GUVENLI_FIRMWARE.match(firmware):
        firmware = None
    if not isinstance(sha, str) or not _SHA256.match(sha):
        sha = None
    elle_onay = not (firmware and sha)

    adimlar = [
        _adim(1, "OpenWrt sürümünü oku", "cat /etc/openwrt_release", False, None),
        _adim(2, "Paket listesini güncelle ve yükseltilebilir paketleri listele",
              "if command -v opkg >/dev/null 2>&1; then opkg update && opkg list-upgradable; "
              "else apk update && apk list --upgradable 2>/dev/null; fi",
              True, None),
        _adim(3, "Sistem ve kablosuz ayarlarını incele (salt okunur)",
              "uci show system; uci show wireless 2>/dev/null", False, None),
        _adim(4, "OpenWrt ayarlarının yedeğini al",
              "sysupgrade -b /tmp/backup.tar.gz", True, None),
    ]
    if elle_onay:
        adimlar.append(_adim(
            5,
            "Firmware imajını yükle (firmware yolu ve sha256 verilmeden elle onay gerekli)",
            "sysupgrade -n /tmp/firmware.bin  # önce firmware yolu + sha256 doğrulanmalı; mtd yalnız elle onayla",
            True, None, elle_onay=True,
        ))
    else:
        dogrulama = f"echo '{sha}  {firmware}' | sha256sum -c -"
        adimlar.append(_adim(
            5,
            "Firmware sha256 doğrula ve OpenWrt imajını yükle (güçlü yetki)",
            f"{dogrulama} && sysupgrade -n {firmware}",
            True, None,
        ))
    on_kosullar = [
        "OpenWrt yedeği /tmp/backup.tar.gz alınmalı; yeniden yüklemede geri dönüş için saklayın.",
        "Firmware dosyası cihaza yüklenmeli ve sha256 özeti kullanıcı tarafından doğrulanmalı.",
        "sysupgrade/mtd yalnız guclu=True ve elle onay ile çalıştırılır; yanlış imaj cihazı kullanılamaz hale getirebilir.",
    ]
    return adimlar, on_kosullar


def _ev_sunucusu_adimlari() -> list[dict]:
    return [
        _adim(1, "USB ile bağlı Android cihazı ve yetki durumunu kontrol et",
              "adb devices", False, None),
        _adim(2, "Android sürümü ve modelini oku",
              "adb shell getprop ro.build.version.release; adb shell getprop ro.product.model",
              False, None),
        _adim(3, "Kurulu uygulamaları listele (salt okunur)",
              "adb shell pm list packages", False, None),
        _adim(4, "Termux için pil optimizasyonunu azalt",
              "adb shell dumpsys deviceidle whitelist +com.termux",
              True, "adb shell dumpsys deviceidle whitelist -com.termux"),
        _adim(5, "Fiş takılıyken ekranı açık tut",
              "adb shell settings put global stay_on_while_plugged_in 3",
              True, "adb shell settings put global stay_on_while_plugged_in 0"),
        _adim(6, "Kablosuz bağlantıyı aç",
              "adb shell svc wifi enable",
              True, "adb shell svc wifi disable"),
        _adim(7, "Ekran kapanma süresini uzat",
              "adb shell settings put system screen_off_timeout 2147483647",
              True, "adb shell settings put system screen_off_timeout 60000"),
        _adim(8, "Termux: F-Droid'den kur ve sshd başlat (elle)",
              "Termux: F-Droid'den kur, sshd başlat", False, None, elle=True),
        _adim(9, "Termux içinde SSH sunucusunu kur (elle onay gerekli)",
              "apt install -y openssh", True, "apt remove -y openssh", elle_onay=True),
        _adim(10, "Termux içinde sshd'yi başlat (elle)",
              "sshd", False, None, elle=True),
    ]


def _sunucu_adimlari() -> list[dict]:
    adimlar = _sikilastir_adimlari()
    ek = [
        _adim(0, "Kapsayıcı çalıştırıcısını denetle (salt okunur)",
              "command -v docker >/dev/null 2>&1 && docker --version || "
              "(command -v podman >/dev/null 2>&1 && podman --version || echo 'docker/podman yok')",
              False, None),
        _adim(0, "Sunucu için Docker ya da Podman kur (elle onay gerekli)",
              "apt install -y docker.io || pacman -S --noconfirm docker",
              True,
              "apt remove -y docker.io 2>/dev/null || pacman -Rns --noconfirm docker 2>/dev/null || true",
              elle_onay=True),
        _adim(0, "Docker servisini etkinleştir (elle onay gerekli)",
              "systemctl enable --now docker.service 2>/dev/null || true",
              True, "systemctl disable --now docker.service 2>/dev/null || true", elle_onay=True),
    ]
    adimlar.extend(ek)
    for no, adim in enumerate(adimlar, 1):
        adim["no"] = no
    return adimlar


def _ozet_adimlari() -> list[dict]:
    return [
        _adim(1, "Cihaz bilgilerini topla (bilgi_topla bu komutlarla salt okunur sorgular)",
              "uname -a; cat /etc/os-release 2>/dev/null; cat /etc/openwrt_release 2>/dev/null; "
              "getprop ro.build.version.release 2>/dev/null; df -h; free; uptime; ip addr",
              False, None),
        _adim(2, "Cihaz türünü tespit et (Android / OpenWrt / Linux)",
              "command -v getprop >/dev/null 2>&1 && echo android; "
              "test -f /etc/openwrt_release && echo openwrt; uname -s",
              False, None),
    ]


def plan_uret(servis: str, amac: str, bilgi: dict | None = None) -> dict:
    """Deterministik şablon plan döner; aynı girdi hep aynı planı verir."""
    if amac not in AMACLAR:
        raise ValueError(f"bilinmeyen amaç: {amac!r} ({'|'.join(AMACLAR)})")
    if not isinstance(servis, str) or not servis.strip():
        raise ValueError("servis boş olamaz")

    riskler = [
        "Cihaz ayarları değiştirilirse erişim kesilebilir; önce yedek alın.",
        "Güçlü yetki isteyen adımlar varsayılan olarak atlanır; elle onay gerekir.",
    ]
    on_kosullar = [
        "Cihaz guvenlik/izin kaydinda olmali ve cihaz-komut yetkisi bulunmali.",
    ]
    if amac == "sikilastir":
        baslik = "Genel Linux güvenli hale getirme planı"
        adimlar = _sikilastir_adimlari()
    elif amac == "openwrt":
        baslik = "OpenWrt modem/yönlendirici onarım ve güncelleme planı"
        adimlar, ek_kosul = _openwrt_adimlari(bilgi)
        on_kosullar.extend(ek_kosul)
        riskler.append("Yanlış firmware imajı ya da kesilen güç cihazı tuğlaya çevirebilir.")
    elif amac == "ev-sunucusu":
        baslik = "Eski Android telefonu ev sunucusuna dönüştürme planı"
        adimlar = _ev_sunucusu_adimlari()
        riskler.append("Pil sürekli şarjda kalabilir; cihazı serin ve havalandırılmış yerde tutun.")
        on_kosullar.append("USB hata ayıklama (ADB) etkin ve cihaz bilgisayara güven vermiş olmalı.")
    elif amac == "sunucu":
        baslik = "Eski Linux PC'yi sunucuya dönüştürme planı"
        adimlar = _sunucu_adimlari()
        riskler.append("Kapsayıcı ve servis kurulumu diskte yer kaplar; gereksiz servisleri kapatın.")
    else:
        baslik = "Cihaz özet ve amaç önerisi planı"
        adimlar = _ozet_adimlari()

    return {
        "servis": servis,
        "amac": amac,
        "baslik": baslik,
        "adimlar": adimlar,
        "riskler": list(riskler),
        "on_kosullar": list(on_kosullar),
    }


def _calistir(oturum, komut: str, guclu: bool) -> dict:
    try:
        sonuc = oturum.calistir(komut, guclu=guclu)
    except Exception as e:  # noqa: BLE001 - sahte/gerçek oturum hatası tek biçime getirilir
        return {"kod": 1, "stdout": "", "stderr": temiz.metin(str(e), 500)}
    if not isinstance(sonuc, dict):
        sonuc = {"kod": 0, "stdout": "" if sonuc is None else str(sonuc), "stderr": ""}
    kod = sonuc.get("kod", 0)
    try:
        kod = int(kod)
    except (TypeError, ValueError):
        kod = 1
    return {
        "kod": kod,
        "stdout": "" if sonuc.get("stdout") is None else str(sonuc.get("stdout")),
        "stderr": "" if sonuc.get("stderr") is None else str(sonuc.get("stderr")),
    }


def _tehlikeli(metin: str) -> str | None:
    for desen in _TEHLIKELI:
        if desen.search(metin):
            return "tehlikeli komut reddedildi"
    return None


def bilgi_topla(oturum) -> dict:
    """Cihazdan salt okunur bilgi toplar; sahte oturumla da çalışır."""
    komutlar = {
        "uname": "uname -a",
        "os_release": "cat /etc/os-release 2>/dev/null",
        "openwrt_release": "cat /etc/openwrt_release 2>/dev/null",
        "df": "df -h",
        "free": "free",
        "uptime": "uptime",
        "ip": "ip addr",
        "android": "getprop ro.build.version.release 2>/dev/null",
    }
    ciktilar = {}
    for k, cmd in komutlar.items():
        r = _calistir(oturum, cmd, False)
        ciktilar[k] = r["stdout"].strip() if r["kod"] == 0 else ""

    openwrt = bool(
        "openwrt" in ciktilar["openwrt_release"].lower()
        or "id=openwrt" in ciktilar["os_release"].lower()
        or "openwrt" in ciktilar["os_release"].lower()
    )
    android_surum = ciktilar["android"].strip()
    android = bool(android_surum) and android_surum.lower() not in ("null", "unknown")

    if ciktilar["uname"]:
        sistem = ciktilar["uname"]
    elif openwrt and ciktilar["openwrt_release"]:
        sistem = ciktilar["openwrt_release"].splitlines()[0]
    elif android:
        sistem = f"Android {android_surum}"
    else:
        sistem = "bilinmiyor"

    if openwrt:
        tur = "openwrt"
    elif android:
        tur = "android"
    elif "linux" in sistem.lower():
        tur = "linux"
    else:
        tur = "bilinmiyor"
    ozet = f"{tur}: {sistem}"
    if ciktilar["os_release"]:
        ilk = ciktilar["os_release"].splitlines()[0]
        if ilk and ilk not in ozet:
            ozet += f" | {ilk}"
    return {
        "ozet": ozet,
        "sistem": sistem,
        "openwrt": openwrt,
        "android": android,
        "komutlar": ciktilar,
    }


def _sinyal_cagir(sinyal, adim: dict):
    if sinyal is None:
        return
    try:
        sinyal(adim)
    except TypeError:
        sinyal()


def uygula(oturum, plan: dict, guclu: bool = False, kuru: bool = False, sinyal=None, en_cok: int = 50) -> dict:
    """Plan adımlarını sırayla uygular; hata olunca durur ve geri_al komutlarını toplar."""
    adimlar = plan.get("adimlar") if isinstance(plan, dict) else None
    if not isinstance(adimlar, list):
        return {"adimlar": [], "durur": True, "geri_al": []}
    sonuclar = []
    geri_al_listesi = []
    durur = False
    try:
        sinir = max(int(en_cok), 0)
    except (TypeError, ValueError):
        sinir = 50

    for adim in adimlar[:sinir]:
        if not isinstance(adim, dict):
            continue
        no = adim.get("no")
        komut = adim.get("komut")
        komut = "" if komut is None else str(komut)
        _sinyal_cagir(sinyal, adim)

        if kuru:
            sonuclar.append({"no": no, "komut": komut, "durum": "kuru", "kod": None,
                             "stdout": "", "stderr": ""})
            continue

        if adim.get("elle"):
            sonuclar.append({"no": no, "komut": komut, "durum": "atlandi", "kod": None,
                             "stdout": "", "stderr": "", "neden": "elle yapılacak adım"})
            continue

        if (adim.get("guclu") or adim.get("elle_onay")) and not guclu:
            sonuclar.append({"no": no, "komut": komut, "durum": "atlandi", "kod": None,
                             "stdout": "", "stderr": "", "neden": "elle onay / güçlü yetki gerekli"})
            continue

        neden = _tehlikeli(komut)
        if neden:
            sonuclar.append({"no": no, "komut": komut, "durum": "hata", "kod": 1,
                             "stdout": "", "stderr": neden, "neden": neden})
            durur = True
            break

        r = _calistir(oturum, komut, bool(adim.get("guclu")))
        if r["kod"] == 0:
            sonuclar.append({"no": no, "komut": komut, "durum": "tamam", "kod": 0,
                             "stdout": r["stdout"], "stderr": r["stderr"]})
            geri = adim.get("geri_al")
            if isinstance(geri, str) and geri.strip():
                geri_al_listesi.append(geri)
        else:
            sonuclar.append({"no": no, "komut": komut, "durum": "hata", "kod": r["kod"],
                             "stdout": r["stdout"], "stderr": r["stderr"]})
            geri = adim.get("geri_al")
            if isinstance(geri, str) and geri.strip():
                geri_al_listesi.append(geri)
            durur = True
            break

    return {"adimlar": sonuclar, "durur": durur, "geri_al": geri_al_listesi}


def _sir_maskele(metin: str) -> str:
    m = _SIR.sub(r"\1\2***", str(metin))
    return _SSHPASS.sub(r"\1***", m)


def _rapor_metni(servis: str, plan: dict, sonuc: dict) -> str:
    satirlar = [
        "Onarım raporu",
        f"Servis: {temiz.metin(servis, 250)}",
        f"Başlık: {temiz.metin(plan.get('baslik') if isinstance(plan, dict) else '', 300)}",
        f"Amaç: {temiz.metin(plan.get('amac') if isinstance(plan, dict) else '', 100)}",
        f"Durdu: {'evet' if sonuc.get('durur') else 'hayır'}",
        "",
        "Adımlar:",
    ]
    for a in (sonuc.get("adimlar") or []) if isinstance(sonuc, dict) else []:
        if not isinstance(a, dict):
            continue
        no = temiz.metin(a.get("no"), 20)
        durum = temiz.metin(a.get("durum"), 30)
        kod = temiz.metin(a.get("kod"), 20)
        komut = _sir_maskele(temiz.metin(a.get("komut"), 300))
        satirlar.append(f"- {no}. [{durum}] (kod {kod}) {komut}")
        if a.get("neden"):
            satirlar.append(f"  neden: {temiz.metin(a.get('neden'), 200)}")
        cikti = _sir_maskele(temiz.metin(a.get("stdout"), 500))
        if cikti:
            satirlar.append(f"  çıktı: {cikti}")
        hata = _sir_maskele(temiz.metin(a.get("stderr"), 300))
        if hata:
            satirlar.append(f"  hata: {hata}")
    geri = [g for g in (sonuc.get("geri_al") or []) if isinstance(g, str)] if isinstance(sonuc, dict) else []
    if geri:
        satirlar.append("")
        satirlar.append("Geri alma komutları (ters sırayla çalıştırılır):")
        for g in geri:
            satirlar.append(f"- {_sir_maskele(temiz.metin(g, 300))}")
    return _sir_maskele("\n".join(satirlar)) + "\n"


def kanit_yuku(servis: str, plan: dict, sonuc: dict) -> dict:
    """Plan ve uygulama sonucunu sade bir onarim.txt raporu olarak kanıt deposuna yazar."""
    metin = _rapor_metni(servis, plan if isinstance(plan, dict) else {}, sonuc if isinstance(sonuc, dict) else {})
    baslik = plan.get("baslik") if isinstance(plan, dict) else ""
    amac = plan.get("amac") if isinstance(plan, dict) else ""
    adim_sayisi = len(sonuc.get("adimlar") or []) if isinstance(sonuc, dict) else 0
    ozet = _sir_maskele(temiz.metin(
        f"{amac}: {baslik} ({adim_sayisi} adım"
        f"{', durdu' if isinstance(sonuc, dict) and sonuc.get('durur') else ''})", 500))
    aciklama = _sir_maskele(temiz.metin(
        f"Onarım planı ve uygulama sonucu: {baslik} ({adim_sayisi} adım)", 2000))
    return kanit.kaydet(
        tur="onarim",
        hedef=servis,
        aciklama=aciklama,
        ozet=ozet,
        arac="cihaz-komut",
        dosyalar=[("onarim.txt", metin.encode("utf-8"), "text/plain")],
    )


def geri_al(oturum, sonuc: dict) -> dict:
    """`sonuc['geri_al']` komutlarını ters sırayla güçlü yetkiyle çalıştırır."""
    komutlar = sonuc.get("geri_al") if isinstance(sonuc, dict) else None
    if not isinstance(komutlar, list):
        return {"adimlar": [], "tamam": True}
    adimlar = []
    tamam = True
    for sira, komut in enumerate(reversed(komutlar), 1):
        if not isinstance(komut, str):
            continue
        neden = _tehlikeli(komut)
        if neden:
            adimlar.append({"no": sira, "komut": komut, "durum": "hata", "kod": 1,
                            "stdout": "", "stderr": neden, "neden": neden})
            tamam = False
            continue
        r = _calistir(oturum, komut, True)
        durum = "tamam" if r["kod"] == 0 else "hata"
        if r["kod"] != 0:
            tamam = False
        adimlar.append({"no": sira, "komut": komut, "durum": durum, "kod": r["kod"],
                        "stdout": r["stdout"], "stderr": r["stderr"]})
    return {"adimlar": adimlar, "tamam": tamam}
