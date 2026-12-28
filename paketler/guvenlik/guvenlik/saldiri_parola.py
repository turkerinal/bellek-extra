"""Zayıf/varsayılan kullanıcı adı-parola çiftlerini hedefli ve sınırlı deneme.

Yalnız sabit `DENEMELER` listesi kullanılır; dış kelime listesi, kırma ya da kullanıcı genişletmesi yoktur.
Her hedef için önce `izin.servis_hedefi(servis, "parola-dene")` yetki kapısı sorulur. Parola değeri kanıta,
rapora ya da deneme metnine hiçbir zaman yazılmaz; kanıtta yalnız maskeli liste sırası ve başarılı girişten
alınan salt-okunur yanıt bulunur.
"""

import base64
import contextlib
import ftplib
import re
import socket
import time
from urllib.parse import quote, quote_plus, urlencode, urlsplit

from . import araclar, bekci, izin, temiz

# Küçük, sabit, yaygın varsayılan çiftler. Bu liste kullanıcı girdisiyle genişletilemez.
DENEMELER = (
    ("admin", "admin"),
    ("admin", "password"),
    ("admin", "1234"),
    ("root", "root"),
    ("root", "admin"),
    ("root", "password"),
    ("user", "user"),
    ("guest", "guest"),
    ("admin", ""),
    ("root", ""),
)

_KILIT_SOZLERI = ("too many", "locked", "kilit")
_BASARISIZ_SOZLERI = (
    "invalid", "incorrect", "hatalı", "hatali", "yanlış", "yanlis", "yanliş",
    "geçersiz", "gecersiz", "başarısız", "basarisiz", "başarisiz", "wrong", "failed",
)
_AG_HATASI_SOZLERI = (
    "timed out", "timeout", "connection refused", "connection reset", "connection closed",
    "no route", "network is unreachable", "could not resolve", "name resolution",
    "zaman aşımı", "zaman asimi", "bağlanılamadı", "baglanilamadi",
)


def _kucuk(metin) -> str:
    return str(metin or "").casefold()


def _kilit_mi(metin, durum=None) -> bool:
    if durum == 429:
        return True
    k = _kucuk(metin)
    return any(s in k for s in _KILIT_SOZLERI)


def _basarisiz_mi(metin) -> bool:
    k = _kucuk(metin)
    return any(s in k for s in _BASARISIZ_SOZLERI)


def _ag_hatasi_mi(metin) -> bool:
    k = _kucuk(metin)
    return any(s in k for s in _AG_HATASI_SOZLERI)


def _sir_bicimleri(parola: str) -> tuple[str, ...]:
    if not parola:
        return ()
    adaylar = [parola, quote(parola, safe=""), quote_plus(parola)]
    gorulen = []
    for a in adaylar:
        if a and a not in gorulen:
            gorulen.append(a)
    return tuple(gorulen)


def _gizle(metin, parola: str) -> str:
    m = "" if metin is None else str(metin)
    for s in _sir_bicimleri(parola):
        if s in m:
            m = m.replace(s, "[gizli]")
    return m


def _temiz(metin, parola: str, azami: int = 2048) -> str:
    return temiz.metin(_gizle(metin, parola), azami)


def _kaynak_bul(kullanici: str, parola: str) -> str:
    for i, (k, p) in enumerate(DENEMELER, 1):
        if k == kullanici and p == parola:
            return f"liste#{i}"
    return "liste#0"


def _payload(servis: str, arac: str, kullanici: str, parola: str, kaynak: str, yanit_metni: str,
             yanit_adi: str) -> dict:
    """Maskeli kanıt yükü. `parola` yalnız gizleme için kullanılır, çıktıya yazılmaz."""
    n = kaynak.split("#", 1)[1] if "#" in kaynak else "0"
    kullanici_t = temiz.metin(kullanici, 200)
    deneme = (
        f"denenen cift: kullanici={kullanici_t}, parola=varsayilan-liste-{n}, kaynak={temiz.metin(kaynak, 80)}\n"
        f"sonuc=basari\n"
    )
    yanit_b = _temiz(yanit_metni, parola, 2048).encode("utf-8", "replace")
    return {
        "tur": "parola-bulundu",
        "hedef": servis,
        "aciklama": (f"{servis} üzerinde varsayılan/zayıf parola ile giriş başarılı: "
                     f"kullanici={kullanici_t}, parola=varsayilan-liste-{n}"),
        "ozet": f"zayıf/varsayılan parola: {kullanici_t}@{servis} (varsayilan-liste-{n})",
        "arac": arac,
        "dosyalar": [
            (yanit_adi, yanit_b, "text/plain; charset=utf-8"),
            ("deneme.txt", deneme.encode("utf-8", "replace"), "text/plain; charset=utf-8"),
        ],
    }


def _http_taban(servis: str) -> str:
    p = urlsplit(servis)
    sema = p.scheme or "http"
    netloc = p.netloc or p.path.split("/", 1)[0]
    return f"{sema}://{netloc}"


def _http_sonuc(servis: str, host: str, port: int, kullanici: str, parola: str,
                zaman_asimi: float, kaynak: str) -> dict:
    if host and urlsplit(servis).hostname == "cihaz":  # MAC ile kayıtlı: adres yer tutucudur, IP o an bulunur
        p = urlsplit(servis)
        sema = p.scheme if p.scheme in ("http", "https") else ("https" if int(port) in (443, 8443) else "http")
        h = f"[{host}]" if ":" in host and not host.startswith("[") else host
        taban = f"{sema}://{h}:{int(port)}"
    else:
        taban = _http_taban(servis)
    auth = base64.b64encode(f"{kullanici}:{parola}".encode("utf-8")).decode("ascii")
    basic = {"Authorization": f"Basic {auth}"}
    form = urlencode({"username": kullanici, "password": parola}).encode("utf-8")
    form_b = {"Content-Type": "application/x-www-form-urlencoded", "Content-Length": str(len(form))}
    for yol in ("/", "/yonetim", "/login"):
        url = taban + yol
        for yontem, basliklar, govde in (("GET", basic, None), ("POST", form_b, form)):
            try:
                r = bekci.http_istek(url, seviye="kesif", yontem=yontem, basliklar=basliklar,
                                     zaman=zaman_asimi, azami_govde=8192, govde=govde)
            except OSError as e:
                return {"durum": "ag_hatasi", "kanit": None, "yanit": str(e)}
            durum = r.get("durum")
            basliklar_r = r.get("basliklar") or []
            if isinstance(basliklar_r, dict):
                basliklar_r = list(basliklar_r.items())
            baslik_txt = " ".join(f"{k}: {v}" for k, v in basliklar_r)
            ham = r.get("govde") or b""
            if isinstance(ham, str):
                ham = ham.encode("utf-8", "replace")
            govde_txt = ham.decode("utf-8", "replace")
            tam = baslik_txt + "\n" + govde_txt
            if _kilit_mi(tam, durum):
                return {"durum": "kilit", "kanit": None, "yanit": tam}
            if durum == 200 and not _basarisiz_mi(tam):
                yanit = f"HTTP {durum}\n{baslik_txt}\n\n{govde_txt[:2048]}"
                kanit = _payload(servis, "yerlesik", kullanici, parola, kaynak, yanit, "yanit.txt")
                return {"durum": "basari", "kanit": kanit, "yanit": yanit}
    return {"durum": "yok", "kanit": None, "yanit": ""}


def http_kaniti(servis: str, kullanici: str, parola: str, zaman_asimi: float = 5.0) -> dict | None:
    """HTTP Basic GET ve basit form POST ile giriş dener; başarıda kanıt yükü, değilse None."""
    return _http_sonuc(servis, "", 0, kullanici, parola, zaman_asimi,
                       _kaynak_bul(kullanici, parola))["kanit"]


def _ssh_sonuc(servis: str, host: str, port: int, kullanici: str, parola: str,
               zaman_asimi: float, kaynak: str) -> dict:
    sshpass = araclar.bul("sshpass")
    if not sshpass:
        return {"durum": "yok", "kanit": None, "yanit": ""}
    ssh = araclar.bul("ssh") or "ssh"
    argv = [
        sshpass, "-e", ssh,
        "-o", "BatchMode=no",
        "-o", "PreferredAuthentications=password",
        "-o", "PubkeyAuthentication=no",
        "-o", "StrictHostKeyChecking=no",
        "-o", "UserKnownHostsFile=/dev/null",
        "-o", "ConnectTimeout=5",
        "-p", str(port),
        f"{kullanici}@{host}",
        "id",
    ]
    try:
        r = araclar.calistir(argv, zaman_asimi=zaman_asimi, ek_ortam={"SSHPASS": parola})
    except araclar.AracHata:
        return {"durum": "yok", "kanit": None, "yanit": ""}
    out = r.get("stdout") or ""
    err = r.get("stderr") or ""
    tam = out + "\n" + err
    if _kilit_mi(tam):
        return {"durum": "kilit", "kanit": None, "yanit": tam}
    if r.get("zaman_asimi") or (r.get("kod") != 0 and _ag_hatasi_mi(tam)):
        return {"durum": "ag_hatasi", "kanit": None, "yanit": tam}
    if r.get("kod") == 0 and "uid=" in out:
        kanit = _payload(servis or f"ssh://{host}:{port}/", "sshpass", kullanici, parola, kaynak, out, "id.txt")
        return {"durum": "basari", "kanit": kanit, "yanit": out}
    return {"durum": "yok", "kanit": None, "yanit": tam}


def ssh_dene(host: str, port: int, kullanici: str, parola: str, zaman_asimi: float = 8.0) -> dict | None:
    """sshpass ile parolayı SSHPASS ortamından vererek `id` çalıştırır; başarıda kanıt yükü."""
    return _ssh_sonuc(f"ssh://{host}:{port}/", host, port, kullanici, parola, zaman_asimi,
                      _kaynak_bul(kullanici, parola))["kanit"]


def _ftp_sonuc(servis: str, host: str, port: int, kullanici: str, parola: str,
               zaman_asimi: float, kaynak: str) -> dict:
    try:
        s = bekci.baglan(host, int(port), "kesif", zaman=zaman_asimi)
    except OSError as e:
        return {"durum": "ag_hatasi", "kanit": None, "yanit": str(e)}
    ftp = None
    try:
        try:
            ftp = ftplib.FTP()
            ftp.host = host
            ftp.port = int(port)
            ftp.timeout = zaman_asimi
            ftp.sock = s
            ftp.af = getattr(s, "family", socket.AF_INET)
            ftp.file = s.makefile("r", encoding=ftp.encoding)
            resp = ftp.getresp()
            ftp.welcome = resp
            if resp[:3] != "220":
                if _kilit_mi(resp):
                    return {"durum": "kilit", "kanit": None, "yanit": resp}
                return {"durum": "yok", "kanit": None, "yanit": resp}
            ftp.login(kullanici, parola)
        except ftplib.error_perm as e:
            metin = str(e)
            if _kilit_mi(metin):
                return {"durum": "kilit", "kanit": None, "yanit": metin}
            return {"durum": "yok", "kanit": None, "yanit": metin}
        except ftplib.error_reply as e:
            metin = str(e)
            if _kilit_mi(metin):
                return {"durum": "kilit", "kanit": None, "yanit": metin}
            return {"durum": "yok", "kanit": None, "yanit": metin}
        except (OSError, EOFError, ftplib.Error) as e:
            metin = str(e)
            if _kilit_mi(metin):
                return {"durum": "kilit", "kanit": None, "yanit": metin}
            return {"durum": "ag_hatasi", "kanit": None, "yanit": metin}

        satirlar: list[str] = []
        try:
            ftp.retrlines("LIST", satirlar.append)
        except Exception:
            try:
                satirlar = [str(x) for x in ftp.nlst()]
            except Exception:
                satirlar = []
        liste = "\n".join(satirlar[:50])
        yanit = "FTP giris basarili\n" + (liste or "(liste alinamadi)")
        if _kilit_mi(yanit):
            return {"durum": "kilit", "kanit": None, "yanit": yanit}
        kanit = _payload(servis, "ftp", kullanici, parola, kaynak, yanit, "yanit.txt")
        return {"durum": "basari", "kanit": kanit, "yanit": yanit}
    finally:
        if ftp is not None:
            with contextlib.suppress(Exception):
                ftp.close()
        with contextlib.suppress(OSError):
            s.close()


def ftp_dene(host: str, port: int, kullanici: str, parola: str, zaman_asimi: float = 5.0) -> dict | None:
    """Kapsam denetimli FTP girişi; başarıda liste başı ve maskeli deneme kanıtı."""
    return _ftp_sonuc(f"ftp://{host}:{port}/", host, port, kullanici, parola, zaman_asimi,
                      _kaynak_bul(kullanici, parola))["kanit"]


def _telnet_oku(s: socket.socket, desen: re.Pattern, bitis: float) -> tuple[str, bool, bool]:
    """İstem gelene kadar okur. Dönüş: (metin, eşleşti, zaman_aşımı)."""
    buf = b""
    while True:
        kalan = bitis - time.monotonic()
        if kalan <= 0:
            return buf.decode("utf-8", "replace"), False, True
        s.settimeout(max(0.05, min(kalan, 1.0)))
        try:
            parca = s.recv(2048)
        except socket.timeout:
            continue
        except OSError:
            raise
        if not parca:
            metin = buf.decode("utf-8", "replace")
            return metin, bool(desen.search(metin.rstrip())), False
        buf += parca
        if len(buf) > 16_384:
            buf = buf[-16_384:]
        metin = buf.decode("utf-8", "replace")
        if desen.search(metin.rstrip()):
            return metin, True, False


def _telnet_gonder(s: socket.socket, metin: str) -> None:
    s.sendall((metin + "\r\n").encode("utf-8", "replace"))


def _telnet_sonuc(servis: str, host: str, port: int, kullanici: str, parola: str,
                  zaman_asimi: float, kaynak: str) -> dict:
    try:
        s = bekci.baglan(host, int(port), "kesif", zaman=zaman_asimi)
    except OSError as e:
        return {"durum": "ag_hatasi", "kanit": None, "yanit": str(e)}
    try:
        bitis = time.monotonic() + max(zaman_asimi * 2, 0.5)
        giris_deseni = re.compile(r"(?:login|username|kullanici)\s*:", re.I)
        parola_deseni = re.compile(r"password\s*:", re.I)
        istem_deseni = re.compile(r"[#$>]\s*$")
        try:
            metin, ok, zaman_oldu = _telnet_oku(s, giris_deseni, bitis)
            if _kilit_mi(metin):
                return {"durum": "kilit", "kanit": None, "yanit": metin}
            if not ok:
                return {"durum": "ag_hatasi" if zaman_oldu else "yok", "kanit": None, "yanit": metin}
            _telnet_gonder(s, kullanici)
            metin, ok, zaman_oldu = _telnet_oku(s, parola_deseni, bitis)
            if _kilit_mi(metin):
                return {"durum": "kilit", "kanit": None, "yanit": metin}
            if not ok:
                if _basarisiz_mi(metin):
                    return {"durum": "yok", "kanit": None, "yanit": metin}
                return {"durum": "ag_hatasi" if zaman_oldu else "yok", "kanit": None, "yanit": metin}
            _telnet_gonder(s, parola)
            metin, ok, zaman_oldu = _telnet_oku(s, istem_deseni, bitis)
            if _kilit_mi(metin):
                return {"durum": "kilit", "kanit": None, "yanit": metin}
            if not ok or _basarisiz_mi(metin):
                if _basarisiz_mi(metin):
                    return {"durum": "yok", "kanit": None, "yanit": metin}
                return {"durum": "ag_hatasi" if zaman_oldu else "yok", "kanit": None, "yanit": metin}
            _telnet_gonder(s, "id")
            kimlik, _, _ = _telnet_oku(s, istem_deseni, bitis)
            yanit = "Telnet giris basarili\n" + (kimlik or metin)
        except OSError as e:
            return {"durum": "ag_hatasi", "kanit": None, "yanit": str(e)}
        if _kilit_mi(yanit):
            return {"durum": "kilit", "kanit": None, "yanit": yanit}
        kanit = _payload(servis, "telnet", kullanici, parola, kaynak, yanit, "yanit.txt")
        return {"durum": "basari", "kanit": kanit, "yanit": yanit}
    finally:
        with contextlib.suppress(OSError):
            s.close()


def telnet_dene(host: str, port: int, kullanici: str, parola: str,
                zaman_asimi: float = 5.0) -> dict | None:
    """Ham TCP telnet oturumunda login/Password istemini yanıtlar; id çıktısını kanıt yapar."""
    return _telnet_sonuc(f"telnet://{host}:{port}/", host, port, kullanici, parola, zaman_asimi,
                         _kaynak_bul(kullanici, parola))["kanit"]


def _rtsp_sonuc(servis: str, host: str, port: int, kullanici: str, parola: str,
                zaman_asimi: float, kaynak: str) -> dict:
    try:
        s = bekci.baglan(host, int(port), "kesif", zaman=zaman_asimi)
    except OSError as e:
        return {"durum": "ag_hatasi", "kanit": None, "yanit": str(e)}
    try:
        auth = base64.b64encode(f"{kullanici}:{parola}".encode("utf-8")).decode("ascii")
        istek = (
            f"DESCRIBE rtsp://{host}:{port}/ RTSP/1.0\r\n"
            f"CSeq: 1\r\n"
            f"Authorization: Basic {auth}\r\n"
            f"User-Agent: {bekci.KULLANICI_AJANI}\r\n\r\n"
        ).encode("utf-8", "replace")
        try:
            s.sendall(istek)
            s.settimeout(zaman_asimi)
            veri = b""
            while b"\r\n\r\n" not in veri and len(veri) < 8192:
                parca = s.recv(2048)
                if not parca:
                    break
                veri += parca
        except OSError as e:
            return {"durum": "ag_hatasi", "kanit": None, "yanit": str(e)}
        yanit = veri[:2048].decode("utf-8", "replace")
        if _kilit_mi(yanit, 429 if " 429 " in yanit else None):
            return {"durum": "kilit", "kanit": None, "yanit": yanit}
        if re.search(r"RTSP/\d\.\d\s+200\b", yanit) or "RTSP/1.0 200" in yanit:
            kanit = _payload(servis, "yerlesik", kullanici, parola, kaynak, yanit, "yanit.txt")
            return {"durum": "basari", "kanit": kanit, "yanit": yanit}
        return {"durum": "yok", "kanit": None, "yanit": yanit}
    finally:
        with contextlib.suppress(OSError):
            s.close()


def rtsp_dene(host: str, port: int, kullanici: str, parola: str,
              zaman_asimi: float = 5.0) -> dict | None:
    """Basic auth ile RTSP DESCRIBE dener; `RTSP/1.0 200` yanıtı başarıdır."""
    return _rtsp_sonuc(f"rtsp://{host}:{port}/", host, port, kullanici, parola, zaman_asimi,
                       _kaynak_bul(kullanici, parola))["kanit"]


def _smb_sonuc(servis: str, host: str, port: int, kullanici: str, parola: str,
               zaman_asimi: float, kaynak: str) -> dict:
    yol = araclar.bul("smbclient")
    if not yol:
        return {"durum": "yok", "kanit": None, "yanit": ""}
    ortam = {"PASSWD": parola}
    komutlar = [
        [yol, "-U", kullanici, "-p", str(port), "-L", f"//{host}"],
        [yol, "-U", kullanici, "-p", str(port), f"//{host}/ipc$", "-c", "ls"],
    ]
    son_metin = ""
    for argv in komutlar:
        try:
            r = araclar.calistir(argv, zaman_asimi=zaman_asimi, ek_ortam=ortam)
        except araclar.AracHata:
            return {"durum": "yok", "kanit": None, "yanit": ""}
        out = r.get("stdout") or ""
        err = r.get("stderr") or ""
        tam = out + "\n" + err
        son_metin = tam
        if _kilit_mi(tam):
            return {"durum": "kilit", "kanit": None, "yanit": tam}
        if r.get("zaman_asimi") or (r.get("kod") != 0 and _ag_hatasi_mi(tam)):
            return {"durum": "ag_hatasi", "kanit": None, "yanit": tam}
        if r.get("kod") == 0 and not any(s in tam for s in (
                "NT_STATUS_LOGON_FAILURE", "NT_STATUS_ACCESS_DENIED", "session setup failed",
                "tree connect failed", "NT_STATUS_BAD_NETWORK_NAME")):
            kanit = _payload(servis, "smbclient", kullanici, parola, kaynak, tam, "yanit.txt")
            return {"durum": "basari", "kanit": kanit, "yanit": tam}
    return {"durum": "yok", "kanit": None, "yanit": son_metin}


def smb_dene(host: str, port: int, kullanici: str, parola: str,
             zaman_asimi: float = 8.0) -> dict | None:
    """smbclient ile paylaşım listesi/ipc$ dener; parola argv'ye değil PASSWD ortamına gider."""
    return _smb_sonuc(f"smb://{host}:{port}/", host, port, kullanici, parola, zaman_asimi,
                      _kaynak_bul(kullanici, parola))["kanit"]


def _deneyici(sema: str):
    return {
        "http": _http_sonuc,
        "https": _http_sonuc,
        "ssh": _ssh_sonuc,
        "ftp": _ftp_sonuc,
        "telnet": _telnet_sonuc,
        "rtsp": _rtsp_sonuc,
        "smb": _smb_sonuc,
    }.get(sema)


def dene(servis: str, denemeler=DENEMELER, zaman_asimi: float = 5.0, gecikme: float = 1.0,
         en_cok: int = 20, sinyal=None) -> dict:
    """Kayıtlı servise karşı sınırlı varsayılan parola denemesi. Kanıt kaydı yazmaz, yükü döndürür."""
    _kayit, norm, host, port = izin.servis_hedefi(servis, "parola-dene")
    sema = servis.split("://")[0].lower()
    deneyici = _deneyici(sema)

    sonuc = {
        "servis": norm,
        "host": host,
        "port": port,
        "denenen": 0,
        "bulundu": False,
        "kullanici": None,
        "aciklama": "",
        "kanit": None,
        "dur_durumu": "yok",
    }
    if deneyici is None:
        sonuc["aciklama"] = f"desteklenmeyen servis şeması: {sema}"
        return sonuc

    ardisik_hata = 0
    dur_durumu = None
    for i, cift in enumerate(list(denemeler), 1):
        if sonuc["denenen"] >= max(0, int(en_cok)):
            dur_durumu = "sinir"
            break
        if sinyal is not None and not sinyal():
            dur_durumu = "iptal"
            break
        if i > 1 and gecikme and gecikme > 0:
            time.sleep(gecikme)
        try:
            kullanici, parola = cift
        except (TypeError, ValueError):
            continue
        kaynak = f"liste#{i}"
        r = deneyici(norm, host, int(port), kullanici, parola, zaman_asimi, kaynak)
        sonuc["denenen"] += 1
        dur = r.get("durum")
        if dur == "basari":
            sonuc.update(bulundu=True, kullanici=kullanici, kanit=r.get("kanit"),
                         aciklama=(r.get("kanit") or {}).get("aciklama", "varsayılan parola bulundu"))
            dur_durumu = "basari"
            break
        if dur == "kilit":
            dur_durumu = "kilit"
            sonuc["aciklama"] = "kilitlenme sezgisi (429/too many/locked/kilit): deneme durduruldu"
            break
        if dur == "ag_hatasi":
            ardisik_hata += 1
            if ardisik_hata >= 3:
                dur_durumu = "ag_hatasi"
                sonuc["aciklama"] = "ardışık 3 ağ hatası/timeout: deneme durduruldu"
                break
        else:
            ardisik_hata = 0

    if dur_durumu is None:
        if sonuc["denenen"] >= max(0, int(en_cok)):
            dur_durumu = "sinir"
        else:
            dur_durumu = "yok"
    if dur_durumu == "iptal":
        sonuc["aciklama"] = "deneme iptal sinyaliyle durduruldu"
    elif dur_durumu == "sinir":
        sonuc["aciklama"] = f"en çok {en_cok} deneme sınırına ulaşıldı"
    elif dur_durumu == "yok":
        sonuc["aciklama"] = "varsayılan/zayıf parola bulunamadı"
    sonuc["dur_durumu"] = dur_durumu
    return sonuc
