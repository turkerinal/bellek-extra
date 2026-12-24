"""Cihazda komut oturumu: kullanıcının kendi cihazına kimlik doğrulamalı SSH ya da Telnet ile komut çalıştırır.

Her bağlantı ve her komut önce `izin.servis_hedefi(servis, "cihaz-komut")` kapısından geçer. Parola SSH'ta
komut satırına yazılmaz (`SSHPASS` ortam değişkeni), Telnet'te yalnız kimlik doğrulama sırasında gönderilir.
Tehlikeli komutlar varsayılan olarak reddedilir; yalnız açık `guclu=True` ile yeniden başlatma, firmware yazımı,
güvenlik duvarı temizliği ve heredoc'a izin verilir.
"""

import re
import socket
import time
from datetime import datetime, timezone
from urllib.parse import urlsplit

from . import araclar, bekci, izin, temiz

CIKTI_AZAMI = 1_000_000
TELNET_AZAMI = 256 * 1024
KANIT_STDOUT_AZAMI = 8000

_PROMPT = re.compile(rb"[#$>]\s*(?:\x1b\[[0-?]*[ -/]*[@-~])*\s*$")
_LOGIN = re.compile(rb"(?i)(?:login|username|kullanici)\s*:\s*(?:\x1b\[[0-?]*[ -/]*[@-~])*\s*$")
_PAROLA = re.compile(rb"(?i)password\s*:\s*(?:\x1b\[[0-?]*[ -/]*[@-~])*\s*$")


class KomutHata(Exception):
    pass


def _semayi_bul(norm: str, port: int) -> str:
    sema = (urlsplit(norm).scheme or "").lower()
    if sema in ("ssh", "telnet"):
        return sema
    return "telnet" if int(port) == 23 else "ssh"


# ---------------------------------------------------------------------------
# Güvenlik filtresi
# ---------------------------------------------------------------------------

_RM_KOK = re.compile(r"\brm\s+(?:(?:-[rfRF]+|--recursive|--force)\s+)+/\*?(?:\s|$|[;&|])")
_MKFS = re.compile(r"\bmkfs(?:\.[a-z0-9]+)?\b")
_DD = re.compile(r"\bdd\b[^\n]*\bof=/dev/")
_FORK_BOMB = re.compile(r":\s*\(\s*\)\s*\{")
_PASSWD = re.compile(r"(?<![\w-])passwd(?![\w-])")
_BORU_KABUK = re.compile(
    r"\b(?:curl|wget)\b[^\n|]*\|\s*(?:sudo\s+)?(?:/\S*/)?(?:sh|bash)\b")
_GUCLU = (
    (re.compile(r"(?:^|[;&|]\s*)(?:sudo\s+)?(?:reboot|shutdown|poweroff|halt)\b"),
     "yeniden başlatma/kapatma yalnız guclu=True ile yapılabilir"),
    (re.compile(r"\bsysupgrade\b|\bmtd\s+write\b"),
     "firmware yazımı (sysupgrade/mtd write) yalnız guclu=True ile yapılabilir"),
    (re.compile(r"\biptables\b[^\n]*\s-F(?:\s|$)|\bnft\s+flush\s+ruleset\b"),
     "güvenlik duvarı temizliği yalnız guclu=True ile yapılabilir"),
    (re.compile(r"<<-?\s*['\"]?[A-Za-z_\\]"),
     "çok satırlı heredoc yalnız guclu=True ile yapılabilir"),
)


def _tehlikeli_mi(komut: str, guclu: bool) -> str | None:
    """Komut tehlikeli mi? Reddedilecekse nedenini, değilse None döner."""
    if not isinstance(komut, str) or not komut.strip():
        return "boş komut"
    if _RM_KOK.search(komut):
        return "kök dizini silme (rm -rf /) yasak"
    if _MKFS.search(komut):
        return "dosya sistemi oluşturma (mkfs) yasak"
    if _DD.search(komut):
        return "aygıta doğrudan yazma (dd of=/dev/...) yasak"
    if _FORK_BOMB.search(komut):
        return "fork bombası (:(){...) yasak"
    if _PASSWD.search(komut):
        return "passwd etkileşimli parola değişimi yasak"
    if _BORU_KABUK.search(komut):
        return "curl/wget çıktısını kabuğa boruyla çalıştırma yasak"
    if not guclu:
        for desen, neden in _GUCLU:
            if desen.search(komut):
                return neden
    return None


# ---------------------------------------------------------------------------
# Çıktı temizliği
# ---------------------------------------------------------------------------

def _sinirla(metin: str, azami: int) -> str:
    if len(metin.encode("utf-8", "replace")) <= azami:
        return metin
    ham = metin.encode("utf-8", "replace")[:azami]
    return ham.decode("utf-8", "ignore")


def _temizle(deger, azami: int = CIKTI_AZAMI) -> str:
    """ANSI/kaçış ve görünmez karakterleri siler; satır sonlarını korur."""
    if deger is None:
        return ""
    metin = deger.decode("utf-8", "replace") if isinstance(deger, bytes) else str(deger)
    metin = _sinirla(metin, azami)
    metin = metin.replace("\r\n", "\n").replace("\r", "\n")
    satirlar = [temiz.metin(s, azami=azami) for s in metin.split("\n")]
    return _sinirla("\n".join(satirlar), azami)


# ---------------------------------------------------------------------------
# Oturum
# ---------------------------------------------------------------------------

class Oturum:
    def __init__(self, servis: str, kullanici: str, parola: str, zaman_asimi: float = 10.0):
        kayit, norm, host, port = izin.servis_hedefi(servis, "cihaz-komut")
        self.servis = servis
        self.kayit = kayit
        self.norm = norm
        self.host = host
        self.port = int(port)
        self.kullanici = kullanici
        self.parola = parola
        self.zaman_asimi = float(zaman_asimi)
        self.sema = _semayi_bul(norm, self.port)
        self._soket: socket.socket | None = None
        self._telnet_host_port: tuple[str, int] | None = None

    def __enter__(self):
        if self.sema == "telnet":
            self._telnet_ac()
        return self

    def __exit__(self, exc_type, exc, tb):
        self.kapat()
        return False

    def kapat(self) -> None:
        if self._soket is not None:
            try:
                self._soket.close()
            except OSError:
                pass
            self._soket = None
            self._telnet_host_port = None

    # -- SSH ---------------------------------------------------------------

    def _ssh_calistir(self, komut: str, zaman: float) -> dict:
        if not araclar.bul("sshpass"):
            raise KomutHata("sshpass yok")
        argv = [
            "sshpass", "-e", "ssh", "-T",
            "-o", "BatchMode=no",
            "-o", "PreferredAuthentications=password",
            "-o", "PubkeyAuthentication=no",
            "-o", "StrictHostKeyChecking=no",
            "-o", "UserKnownHostsFile=/dev/null",
            "-o", "ConnectTimeout=8",
            "-p", str(self.port), f"{self.kullanici}@{self.host}", komut,
        ]
        try:
            r = araclar.calistir(argv, zaman_asimi=zaman, ek_ortam={"SSHPASS": self.parola})
        except araclar.AracHata as e:
            raise KomutHata(str(e)) from None
        return {
            "komut": komut,
            "kod": int(r["kod"]),
            "stdout": _temizle(r["stdout"]),
            "stderr": _temizle(r["stderr"]),
            "sure": float(r["sure"]),
        }

    # -- Telnet ------------------------------------------------------------

    def _telnet_ac(self) -> None:
        if self._soket is not None and self._telnet_host_port == (self.host, self.port):
            return
        self.kapat()
        try:
            s = bekci.baglan(self.host, self.port, "kesif", zaman=self.zaman_asimi)
        except OSError as e:
            raise KomutHata(f"telnet bağlantısı kurulamadı: {e}") from None
        self._soket = s
        self._telnet_host_port = (self.host, self.port)
        bitis = time.monotonic() + self.zaman_asimi
        try:
            ilk = self._oku_kadar(s, self._login_veya_prompt, bitis)
            if not _PROMPT.search(ilk):
                if _LOGIN.search(ilk) or b"login" in ilk.lower() or b"username" in ilk.lower():
                    self._gonder(s, self.kullanici + "\r\n")
                    sonra = self._oku_kadar(s, lambda b: _PAROLA.search(b) or _PROMPT.search(b), bitis)
                    if not _PROMPT.search(sonra):
                        self._gonder(s, self.parola + "\r\n")
                        self._oku_kadar(s, _PROMPT, bitis)
                elif _PAROLA.search(ilk):
                    self._gonder(s, self.parola + "\r\n")
                    self._oku_kadar(s, _PROMPT, bitis)
        except BaseException:
            self.kapat()
            raise

    @staticmethod
    def _login_veya_prompt(b: bytes) -> bool:
        return bool(_LOGIN.search(b) or _PAROLA.search(b) or _PROMPT.search(b))

    @staticmethod
    def _gonder(s: socket.socket, metin: str) -> None:
        try:
            s.sendall(metin.encode("utf-8", "replace"))
        except OSError as e:
            raise KomutHata(f"telnet gönderilemedi: {e}") from None

    @staticmethod
    def _eslesir(kosul, veri: bytes) -> bool:
        return bool(kosul.search(veri)) if hasattr(kosul, "search") else bool(kosul(veri))

    @classmethod
    def _oku_kadar(cls, s: socket.socket, kosul, bitis: float, azami: int = TELNET_AZAMI) -> bytes:
        parcalar = bytearray()
        while len(parcalar) < azami:
            kalan = bitis - time.monotonic()
            if kalan <= 0:
                raise KomutHata("telnet zaman aşımı")
            try:
                s.settimeout(max(0.01, kalan))
                parca = s.recv(min(8192, azami - len(parcalar)))
            except (socket.timeout, TimeoutError):
                raise KomutHata("telnet zaman aşımı") from None
            except OSError as e:
                raise KomutHata(f"telnet okunamadı: {e}") from None
            if not parca:
                raise KomutHata("telnet bağlantısı kapandı")
            parcalar.extend(parca)
            if cls._eslesir(kosul, bytes(parcalar)):
                return bytes(parcalar)
        if cls._eslesir(kosul, bytes(parcalar)):
            return bytes(parcalar)
        return bytes(parcalar)

    def _telnet_calistir(self, komut: str, zaman: float) -> dict:
        bas = time.monotonic()
        self._telnet_ac()
        s = self._soket
        assert s is not None
        bitis = time.monotonic() + zaman
        self._gonder(s, komut + "\r\n")
        ham = self._oku_kadar(s, _PROMPT, bitis)
        hazir = _temizle(ham, TELNET_AZAMI)
        satirlar = hazir.split("\n")
        if satirlar and satirlar[0].strip() == komut.strip():
            satirlar = satirlar[1:]
        # Sondaki kabuk istemini (ör. "router# ") çıkar; çıktı gövdesi kalır.
        if len(satirlar) > 1 and re.search(r"[#$>]\s*$", satirlar[-1]) and satirlar[-1].strip():
            satirlar.pop()
        stdout = "\n".join(satirlar).strip("\n")
        return {
            "komut": komut,
            "kod": 0,
            "stdout": stdout,
            "stderr": "",
            "sure": round(time.monotonic() - bas, 2),
        }

    # -- Ortak -------------------------------------------------------------

    def calistir(self, komut: str, zaman_asimi: float | None = None, guclu: bool = False) -> dict:
        # Her çağrıda yetki yeniden sorulur: süre dolmuş ya da kapsam değişmiş olabilir.
        kayit, norm, host, port = izin.servis_hedefi(self.servis, "cihaz-komut")
        self.kayit, self.norm, self.host, self.port = kayit, norm, host, int(port)
        neden = _tehlikeli_mi(komut, guclu)
        if neden:
            raise KomutHata(neden)
        zaman = self.zaman_asimi if zaman_asimi is None else float(zaman_asimi)
        if self.sema == "ssh":
            return self._ssh_calistir(komut, zaman)
        return self._telnet_calistir(komut, zaman)


# ---------------------------------------------------------------------------
# Yardımcı akışlar
# ---------------------------------------------------------------------------

def profiller_bilgi(oturum) -> list[tuple[str, str]]:
    """Salt okunur bilgi komutları; her biri oturum.calistir ile çalışır."""
    komutlar = (
        "uname -a",
        "cat /etc/os-release",
        "cat /etc/openwrt_release",
        "df -h",
        "free",
        "ip addr",
        "uptime",
    )
    sonuc = []
    for komut in komutlar:
        r = oturum.calistir(komut)
        sonuc.append((komut, r.get("stdout", "")))
    return sonuc


def kanit_yuku(servis: str, komut: str, sonuc: dict) -> dict:
    """Komut çalıştırma sonucunu kanıt-yükü sözleşmesine çevirir; parola içermez."""
    sema = (urlsplit(servis).scheme or "").lower()
    if sema not in ("ssh", "telnet"):
        sema = "ssh"
    stdout = str(sonuc.get("stdout", ""))
    kisalt = stdout[:KANIT_STDOUT_AZAMI]
    if len(stdout) > KANIT_STDOUT_AZAMI:
        kisalt += "\n… (kısaltıldı)"
    tarih = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    kod = sonuc.get("kod", "")
    metin = (
        f"tarih: {tarih}\n"
        f"komut: {temiz.metin(komut, 500)}\n"
        f"çıkış kodu: {kod}\n"
        f"stdout:\n{kisalt}\n"
    )
    ozet = temiz.metin(f"çıkış kodu {kod}; stdout {len(stdout)} bayt", 200)
    aciklama = temiz.metin(f"Cihazda komut çalıştırıldı: {komut}", 200)
    return {
        "tur": "cihaz-komut",
        "hedef": servis,
        "aciklama": aciklama,
        "ozet": ozet,
        "arac": sema,
        "dosyalar": [("komut.txt", metin.encode("utf-8"), "text/plain")],
    }


def dene_baglanti(servis: str, kullanici: str, parola: str, zaman_asimi: float = 10.0) -> dict:
    """Kısa bir komutla bağlantıyı dener. KapsamHata yutulmaz."""
    sema = (urlsplit(servis).scheme or "").lower()
    if sema not in ("ssh", "telnet"):
        sema = "ssh"
    try:
        with Oturum(servis, kullanici, parola, zaman_asimi=zaman_asimi) as oturum:
            sema = oturum.sema
            sonuc = oturum.calistir("echo BAGLANTI_TAMAM", zaman_asimi=zaman_asimi)
        ok = sonuc.get("kod") == 0 and "BAGLANTI_TAMAM" in sonuc.get("stdout", "")
        return {"ok": bool(ok), "sema": sema, "hata": "" if ok else (sonuc.get("stderr") or "beklenen yanıt yok")}
    except (KomutHata, OSError, TimeoutError, ValueError) as e:
        return {"ok": False, "sema": sema, "hata": temiz.metin(str(e), 500)}
