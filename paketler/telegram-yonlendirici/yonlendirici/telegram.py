"""Telegram Bot API istemcisi (yalnız stdlib, uzun yoklama).

Token yalnız istek adresinde kullanılır; hata iletilerine ve günlüğe asla girmez (urllib hatalarının `url`
alanı okunmaz, yalnız Telegram'ın `description` alanı ve HTTP kodu aktarılır).
"""

from __future__ import annotations

import http.client
import json
import math
import os
import re
import secrets
import socket
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

PARCA = 4000  # Telegram sınırı 4096; satır sonundan bölmek için pay
KISALTMA_EKI = "\n… (kısaltıldı)"
_KIRK_IKIDOKUZ_AZAMI_BEKLEME = 15.0
TCP_SN = 2.5  # tek TCP denemesi (SYN + bir yineleme); sağlıklı bağlantı ~0,05 sn
TLS_SN = 5.0
BAGLANTI_TUR = 5  # her turda bütün adresler denenir
BAGLANTI_ARA_SN = 0.2
BAGLANTI_TOPLAM_SN = 25.0
DOSYA_AZAMI_BAYT = 20 * 1024 * 1024  # Telegram Bot API getFile indirme sınırı (20 MB)


class TelegramHata(Exception):
    def __init__(self, mesaj: str, retry_after: float | None = None, kod: int | None = None,
                 zaman_asimi: bool = False):
        super().__init__(mesaj)
        self.retry_after = retry_after
        self.kod = kod
        self.zaman_asimi = zaman_asimi


class DosyaCokBuyuk(TelegramHata):
    """İndirilmek istenen Telegram dosyası boyut sınırını (20 MB) aşıyor."""


class IndirmeHatasi(TelegramHata):
    """Telegram'dan dosya indirilemedi (ağ, 5xx, zaman aşımı, yarım dosya vb.)."""


_INDIRME_DENEME = 5
_AKIS_PARCA = 65536


def _param_temizle(s: str) -> str:
    return str(s).replace("\r", "").replace("\n", "").replace('"', "_")


def _multipart_parcalari(alanlar: dict[str, str], dosyalar: dict,
                         sinir: str | None = None) -> tuple[list[bytes | Path], str, int]:
    """Multipart gövdesini bellek dostu parça listesi (bytes veya Path), Content-Type ve toplam bayt olarak kurar."""
    sinir = sinir or f"----Yonlendirici{secrets.token_hex(16)}"
    parcalar: list[bytes | Path] = []
    toplam = 0
    ayrac = f"--{sinir}\r\n".encode("ascii")
    for ad, deger in alanlar.items():
        blok = (
            ayrac
            + f'Content-Disposition: form-data; name="{_param_temizle(ad)}"\r\n\r\n'.encode("utf-8")
            + str(deger).encode("utf-8")
            + b"\r\n"
        )
        parcalar.append(blok)
        toplam += len(blok)
    for ad, (dosya_adi, icerik, tur) in dosyalar.items():
        tur_temiz = str(tur or "application/octet-stream").replace("\r", "").replace("\n", "")
        bas = (
            ayrac
            + f'Content-Disposition: form-data; name="{_param_temizle(ad)}"; '
              f'filename="{_param_temizle(dosya_adi)}"\r\n'
              f"Content-Type: {tur_temiz}\r\n\r\n".encode("utf-8")
        )
        parcalar.append(bas)
        toplam += len(bas)
        if isinstance(icerik, (os.PathLike, str)):
            yol = Path(icerik)
            parcalar.append(yol)
            toplam += yol.stat().st_size
        else:
            b = bytes(icerik)
            parcalar.append(b)
            toplam += len(b)
        parcalar.append(b"\r\n")
        toplam += 2
    son = f"--{sinir}--\r\n".encode("ascii")
    parcalar.append(son)
    toplam += len(son)
    return parcalar, f"multipart/form-data; boundary={sinir}", toplam


class _MultipartAkis:
    """Dosyaları belleğe almadan sabit RAM'le okuyan multipart/form-data akışı (read + iter destekli)."""

    def __init__(self, parcalar: list[bytes | Path], toplam: int):
        self._parcalar = parcalar
        self._toplam = toplam
        self._idx = 0
        self._ofset = 0
        self._f = None

    def __len__(self) -> int:
        return self._toplam

    def read(self, n: int = -1) -> bytes:
        if n == 0:
            return b""
        if n < 0:
            hedef = None
        else:
            hedef = n
        cikti = bytearray()
        while self._idx < len(self._parcalar):
            kalan = None if hedef is None else hedef - len(cikti)
            if kalan is not None and kalan <= 0:
                break
            oge = self._parcalar[self._idx]
            if isinstance(oge, bytes):
                if kalan is None:
                    parca = oge[self._ofset:]
                else:
                    parca = oge[self._ofset:self._ofset + kalan]
                self._ofset += len(parca)
                cikti.extend(parca)
                if self._ofset >= len(oge):
                    self._idx += 1
                    self._ofset = 0
            else:
                if self._f is None:
                    self._f = open(oge, "rb")
                okunacak = _AKIS_PARCA if kalan is None else min(_AKIS_PARCA, kalan)
                parca = self._f.read(okunacak)
                if not parca:
                    self._f.close()
                    self._f = None
                    self._idx += 1
                else:
                    cikti.extend(parca)
        return bytes(cikti)

    def __iter__(self):
        while True:
            parca = self.read(_AKIS_PARCA)
            if not parca:
                break
            yield parca

    def close(self) -> None:
        if self._f is not None:
            try:
                self._f.close()
            except OSError:
                pass
            self._f = None


def multipart_akis(alanlar: dict[str, str], dosyalar: dict,
                   sinir: str | None = None):
    """Dosya yollarından akışla okunan multipart gövde fabrikası, Content-Type ve Content-Length döner."""
    parcalar, icerik_turu, toplam = _multipart_parcalari(alanlar, dosyalar, sinir=sinir)
    return (lambda: _MultipartAkis(parcalar, toplam)), icerik_turu, toplam


def multipart_kodla(alanlar: dict[str, str], dosyalar: dict[str, tuple[str, bytes, str]],
                    sinir: str | None = None) -> tuple[bytes, str]:
    """Stdlib ile RFC 7578 multipart/form-data gövdesi ve Content-Type başlığı üretir."""
    parcalar, icerik_turu, _ = _multipart_parcalari(alanlar, dosyalar, sinir=sinir)
    return b"".join(p.read_bytes() if isinstance(p, Path) else p for p in parcalar), icerik_turu


_BAGLANTI = re.compile(r"\[([^\]\n]+)\]\((https?://[^)\s]+)\)")
_KALIN = re.compile(r"\*\*(.+?)\*\*")  # __x__ kalın sayılmaz: __init__.py gibi adları bozuyordu
_KOD = re.compile(r"`([^`\n]+)`")
_TABLO_AYRAC = re.compile(r"^\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)*\|?$")


def _satir_ici(s: str) -> str:
    s = _BAGLANTI.sub(r"\1 (\2)", s)
    s = _KALIN.sub(r"\1", s)
    return _KOD.sub(r"\1", s)


def telegram_duz(metin: str) -> str:
    """Markdown yanıtı Telegram'da okunur düz metne çevirir (Telegram ** ` # | işaretlerini ham gösterir).

    Başlıklar ayrı paragraf olur, maddeler •, tablo satırları "a · b", kod blokları dokunulmadan içerik,
    OpenChamber UI blokları (openui-lang) tek satırlık nota iner; ardışık boş satırlar teke indirilir."""
    cikti: list[str] = []
    kod = None  # açık kod bloğunun dili
    acik_cit = 0
    # Çit kuralı bot.son_komut ile birebir aynıdır (CommonMark): blok yalnız açılış çitinden kısa olmayan ve
    # arkasında bilgi dizesi olmayan bir çitle kapanır. Aksi hâlde ````bash bloğunun içindeki ``` + ```openui-lang
    # satırları Telegram'da komutun bir kısmını gizler, Çalıştır ise gizlenen satırları da çalıştırırdı.
    for satir in (metin or "").split("\n"):
        s = satir.rstrip()
        cit = s.strip(" \t")
        if cit.startswith("```"):
            boy = len(cit) - len(cit.lstrip("`"))
            kalan = cit[boy:].strip(" \t")
            if kod is None:
                kod, acik_cit = kalan, boy
                if kod == "openui-lang":
                    cikti += ["", "(tablo/görsel OpenChamber'da)", ""]
                continue
            if not kalan and boy >= acik_cit:
                kod = None
                continue
            # kapanış sayılmayan çit satırı: açık bloğun içeriğidir
        if kod is not None:
            if kod != "openui-lang":
                cikti.append(s)
            continue
        if re.match(r"#{1,6}(?:\s|$)", cit):  # "#12 metin" (sohbet etiketi) başlık değildir
            cikti += ["", _satir_ici(cit.lstrip("#").strip()), ""]
            continue
        if cit.startswith("|"):
            if _TABLO_AYRAC.match(cit):
                continue
            cikti.append(" · ".join(_satir_ici(h.strip()) for h in cit.strip("|").split("|")))
            continue
        m = re.match(r"^(\s*)[-*+]\s+(.*)$", s)
        if m:
            cikti.append(m.group(1) + "• " + _satir_ici(m.group(2)))
            continue
        cikti.append(_satir_ici(s))
    duz = re.sub(r"\n{3,}", "\n\n", "\n".join(cikti))
    return duz.strip("\n")


def _sigan(metin: str, boy: int) -> int:
    """`boy` UTF-16 birimine sığan en uzun önekin karakter sayısı (Telegram uzunluğu UTF-16 ile sayar)."""
    birim = 0
    for i, c in enumerate(metin):
        birim += 2 if ord(c) > 0xFFFF else 1
        if birim > boy:
            return i
    return len(metin)


def bol(metin: str, boy: int = PARCA) -> list[str]:
    metin = metin or "(boş yanıt)"
    parcalar = []
    while (n := _sigan(metin, boy)) < len(metin):
        kes = metin.rfind("\n", 0, n)
        if kes < n // 2:
            kes = n
        if metin[:kes].strip():
            parcalar.append(metin[:kes])
        metin = metin[kes:].lstrip("\n")
    if metin.strip() or not parcalar:
        parcalar.append(metin if metin.strip() else "(boş yanıt)")
    return parcalar


def _duzenle_metni(metin: str, boy: int = PARCA) -> str:
    """editMessageText tek parçayla sınırlıdır; metin sığmazsa sessiz kesmek yerine kısaltma eki ekler."""
    metin = metin or "(boş yanıt)"
    if _sigan(metin, boy) >= len(metin):
        return metin
    ek_birim = len(KISALTMA_EKI.encode("utf-16-le")) // 2
    n = _sigan(metin, max(1, boy - ek_birim))
    kes = metin.rfind("\n", 0, n)
    if kes < n // 2:
        kes = n
    return metin[:kes].rstrip() + KISALTMA_EKI


def _retry_after_oku(veri, basliklar=None) -> float | None:
    if isinstance(veri, dict):
        param = veri.get("parameters")
        if isinstance(param, dict):
            ra = param.get("retry_after")
            if isinstance(ra, (int, float)) and not isinstance(ra, bool) and math.isfinite(ra) and ra >= 0:
                return float(ra)
    if basliklar:
        hdr = basliklar.get("Retry-After")
        if hdr is not None:
            try:
                val = float(hdr)
                if math.isfinite(val) and val >= 0:
                    return val
            except ValueError:
                pass
    return None


class _YonlendirmeYok(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):  # bot token'ı URL'dedir; başka adrese taşınmasın
        return None


class _HizliBaglanti(http.client.HTTPSConnection):
    """Kısa süreli bağlantı denemeleri: kaybolan paket yüzünden takılan TCP/TLS el sıkışması beklenmez, sıradaki
    adrese (IPv6/IPv4) yeni soketle geçilir. HTTP isteği henüz gönderilmediği için yeniden deneme güvenlidir;
    istek gönderildikten sonra ASLA yinelenmez (çift mesaj olmasın)."""

    def connect(self) -> None:
        if self._tunnel_host:  # vekil sunucu: standart yol
            super().connect()
            return
        toplam = BAGLANTI_TOPLAM_SN
        if isinstance(self.timeout, (int, float)):
            toplam = min(toplam, self.timeout)
        son = time.monotonic() + toplam
        adresler = socket.getaddrinfo(self.host, self.port, 0, socket.SOCK_STREAM)
        hata: OSError | None = None
        for _ in range(BAGLANTI_TUR):
            for aile, tur, proto, _ad, adres in adresler:
                kalan = son - time.monotonic()
                if kalan <= 0:
                    raise hata or TimeoutError("bağlantı zaman aşımı")
                s = None
                try:
                    s = socket.socket(aile, tur, proto)
                    s.settimeout(min(TCP_SN, kalan))
                    s.connect(adres)
                    s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                    s.settimeout(TLS_SN)
                    s = self._context.wrap_socket(s, server_hostname=self.host)
                    s.settimeout(self.timeout if isinstance(self.timeout, (int, float)) else None)
                    self.sock = s
                    return
                except ssl.SSLCertVerificationError:
                    s.close()
                    raise  # sertifika hatası geçici değildir
                except OSError as e:
                    hata = e
                    if s is not None:
                        s.close()
                except BaseException:  # kapanış sinyali: soket açık kalmasın
                    if s is not None:
                        s.close()
                    raise
            time.sleep(BAGLANTI_ARA_SN)
        raise hata or OSError("adres yok")


class _HizliHTTPS(urllib.request.HTTPSHandler):
    def https_open(self, istek):
        return self.do_open(_HizliBaglanti, istek, context=self._context)


_ACICI = urllib.request.build_opener(_YonlendirmeYok, _HizliHTTPS)


class Telegram:
    def __init__(self, token: str, opener=None, dur_istegi: threading.Event | None = None,
                 uyku=None, taban: str = "https://api.telegram.org"):
        kok = taban.rstrip("/")
        self._taban = f"{kok}/bot{token}/"
        self._dosya_taban = f"{kok}/file/bot{token}/"
        self._ac = opener or _ACICI.open
        self._gonder_kilit = threading.RLock()
        self.dur_istegi = dur_istegi
        self._uyku = uyku

    def _bekle(self, sn: float) -> bool:
        """Kesilebilir bekleme. dur_istegi ile kesildiyse False döner."""
        if self.dur_istegi is not None and self.dur_istegi.is_set():
            return False
        if self._uyku is not None:
            self._uyku(sn)
            return not (self.dur_istegi is not None and self.dur_istegi.is_set())
        if self.dur_istegi is not None:
            return not self.dur_istegi.wait(sn)
        time.sleep(sn)
        return True

    def _istek_yap(self, yontem: str, govde, icerik_turu: str, zaman_asimi: float = 30,
                   icerik_boyu: int | None = None, yeniden_dene: bool = False):
        for deneme in range(3):
            veri = govde() if callable(govde) else govde
            basliklar = {"Content-Type": icerik_turu}
            if icerik_boyu is not None:
                basliklar["Content-Length"] = str(icerik_boyu)
            istek = urllib.request.Request(self._taban + yontem, data=veri, method="POST", headers=basliklar)
            try:
                with self._ac(istek, timeout=zaman_asimi) as r:
                    yanit = json.load(r)
            except urllib.error.HTTPError as e:
                veri_json = None
                aciklama = ""
                try:
                    veri_json = json.load(e)
                    if isinstance(veri_json, dict):
                        aciklama = str(veri_json.get("description") or "")
                except Exception:  # noqa: BLE001
                    pass
                finally:
                    try:
                        e.close()
                    except Exception:  # noqa: BLE001
                        pass
                ra = _retry_after_oku(veri_json, e.headers)
                if e.code == 429 and deneme < 2:
                    bekleme = ra if ra is not None else min(1.0 * (deneme + 1), _KIRK_IKIDOKUZ_AZAMI_BEKLEME)
                    if bekleme <= _KIRK_IKIDOKUZ_AZAMI_BEKLEME and self._bekle(bekleme):
                        continue
                if yeniden_dene and 500 <= e.code < 600 and deneme < 2:
                    if self._bekle(min(1.0 * (2 ** deneme), _KIRK_IKIDOKUZ_AZAMI_BEKLEME)):
                        continue
                raise TelegramHata(f"{yontem}: HTTP {e.code} {aciklama}".strip(),
                                   retry_after=ra, kod=e.code) from None
            except (urllib.error.URLError, TimeoutError, OSError, http.client.HTTPException, ValueError) as e:
                zaman_asimi_mi = isinstance(e, TimeoutError) or (
                    isinstance(e, urllib.error.URLError) and isinstance(getattr(e, "reason", None), TimeoutError)
                )
                if yeniden_dene and not zaman_asimi_mi and deneme < 2:
                    if self._bekle(min(1.0 * (2 ** deneme), _KIRK_IKIDOKUZ_AZAMI_BEKLEME)):
                        continue
                # Yalnız tür adı: InvalidURL gibi iletiler URL'yi, yani token'ı içerir. HTTPException (IncompleteRead,
                # RemoteDisconnected) ve ValueError (200 ile gelen HTML) da ağ hatası sayılır; ana döngü düşmez.
                raise TelegramHata(f"{yontem}: ağ hatası ({type(e).__name__})", zaman_asimi=zaman_asimi_mi) from None
            finally:
                if hasattr(veri, "close"):
                    try:
                        veri.close()
                    except Exception:  # noqa: BLE001
                        pass
            if not isinstance(yanit, dict):
                raise TelegramHata(f"{yontem}: beklenmeyen yanıt")
            if not yanit.get("ok"):
                ra = _retry_after_oku(yanit)
                kod = yanit.get("error_code") if isinstance(yanit.get("error_code"), int) else None
                if kod == 429 and deneme < 2:
                    bekleme = ra if ra is not None else min(1.0 * (deneme + 1), _KIRK_IKIDOKUZ_AZAMI_BEKLEME)
                    if bekleme <= _KIRK_IKIDOKUZ_AZAMI_BEKLEME and self._bekle(bekleme):
                        continue
                if yeniden_dene and kod is not None and 500 <= kod < 600 and deneme < 2:
                    if self._bekle(min(1.0 * (2 ** deneme), _KIRK_IKIDOKUZ_AZAMI_BEKLEME)):
                        continue
                raise TelegramHata(f"{yontem}: {yanit.get('description', 'bilinmeyen hata')}",
                                   retry_after=ra, kod=kod)
            return yanit.get("result")

    def _cagir_ic(self, yontem: str, zaman_asimi: float = 30, **param):
        govde = json.dumps({k: v for k, v in param.items() if v is not None}).encode("utf-8")
        return self._istek_yap(yontem, govde, "application/json", zaman_asimi=zaman_asimi)

    def cagir(self, yontem: str, zaman_asimi: float = 30, **param):
        if yontem in ("sendMessage", "editMessageText"):
            with self._gonder_kilit:
                return self._cagir_ic(yontem, zaman_asimi=zaman_asimi, **param)
        return self._cagir_ic(yontem, zaman_asimi=zaman_asimi, **param)

    def cagir_multipart(self, yontem: str, alanlar: dict, dosyalar: dict, zaman_asimi: float = 60,
                        yeniden_dene: bool = False):
        duz: dict[str, str] = {}
        for k, v in alanlar.items():
            if v is None:
                continue
            duz[k] = json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else str(v)
        akistan = any(isinstance(v[1], (os.PathLike, str)) for v in dosyalar.values())
        if akistan:
            govde, icerik_turu, boy = multipart_akis(duz, dosyalar)
            return self._istek_yap(yontem, govde, icerik_turu, zaman_asimi=zaman_asimi,
                                   icerik_boyu=boy, yeniden_dene=yeniden_dene)
        govde, icerik_turu = multipart_kodla(duz, dosyalar)
        if yontem in ("sendVoice", "sendAudio", "sendDocument"):
            with self._gonder_kilit:
                return self._istek_yap(yontem, govde, icerik_turu, zaman_asimi=zaman_asimi,
                                       yeniden_dene=yeniden_dene)
        return self._istek_yap(yontem, govde, icerik_turu, zaman_asimi=zaman_asimi,
                               yeniden_dene=yeniden_dene)

    def _dosya_url_al(self, file_id: str, azami_bayt: int, zaman_asimi: float) -> str:
        bilgi = self.cagir("getFile", zaman_asimi=min(30.0, zaman_asimi), file_id=file_id)
        if not isinstance(bilgi, dict) or not isinstance(bilgi.get("file_path"), str) or not bilgi["file_path"].strip():
            raise IndirmeHatasi("getFile: dosya yolu eksik")
        boyut = bilgi.get("file_size")
        if isinstance(boyut, int) and not isinstance(boyut, bool) and boyut > azami_bayt:
            raise DosyaCokBuyuk(f"dosya {azami_bayt // (1024 * 1024)} MB sınırını aşıyor", kod=413)
        yol = bilgi["file_path"].lstrip("/")
        if not yol or ".." in yol.split("/") or "\r" in yol or "\n" in yol or "\\" in yol:
            raise IndirmeHatasi("getFile: geçersiz dosya yolu")
        return self._dosya_taban + urllib.parse.quote(yol, safe="/")

    def dosya_indir(self, file_id: str, hedef: str | Path, azami_bayt: int = DOSYA_AZAMI_BAYT,
                    zaman_asimi: float = 60) -> Path:
        """getFile + /file/bot<TOKEN>/<file_path> ile dosyayı hedefe (0600) indirir. Token hataya asla girmez.

        5xx, ağ hatası, zaman aşımı ve yarım dosyada artan beklemeyle en çok 5 deneme yapar; 404/410'da getFile
        bağlantısını bir kez yeniler; öteki 4xx'lerde hemen hata verir; yarım dosya bırakmaz."""
        url: str | None = None
        hedef_yol = Path(hedef)
        yenilendi = False
        for deneme in range(_INDIRME_DENEME):
            kalan_hak = deneme < _INDIRME_DENEME - 1
            bekleme = min(1.0 * (2 ** deneme), _KIRK_IKIDOKUZ_AZAMI_BEKLEME)
            if url is None:
                try:
                    url = self._dosya_url_al(file_id, azami_bayt, zaman_asimi)
                except DosyaCokBuyuk:
                    raise
                except TelegramHata as e:
                    gecici = e.kod is None or e.kod == 429 or (500 <= e.kod < 600)
                    if gecici and kalan_hak:
                        b = e.retry_after if (e.kod == 429 and e.retry_after is not None) else bekleme
                        if b <= _KIRK_IKIDOKUZ_AZAMI_BEKLEME and self._bekle(b):
                            continue
                    raise IndirmeHatasi(str(e), retry_after=e.retry_after, kod=e.kod) from None
            istek = urllib.request.Request(url, method="GET")
            try:
                with self._ac(istek, timeout=zaman_asimi) as r:
                    cl = r.headers.get("Content-Length") if getattr(r, "headers", None) else None
                    beklenen_cl: int | None = None
                    if cl is not None:
                        try:
                            beklenen_cl = int(cl)
                            if beklenen_cl > azami_bayt:
                                raise DosyaCokBuyuk(f"dosya {azami_bayt // (1024 * 1024)} MB sınırını aşıyor", kod=413)
                        except ValueError:
                            beklenen_cl = None
                    fd = os.open(hedef_yol, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
                    toplam = 0
                    try:
                        with os.fdopen(fd, "wb") as f:
                            while True:
                                if self.dur_istegi is not None and self.dur_istegi.is_set():
                                    raise IndirmeHatasi("dosya_indir: durduruldu")
                                parca = r.read(_AKIS_PARCA)
                                if not parca:
                                    break
                                toplam += len(parca)
                                if toplam > azami_bayt:
                                    raise DosyaCokBuyuk(f"dosya {azami_bayt // (1024 * 1024)} MB sınırını aşıyor", kod=413)
                                f.write(parca)
                    except BaseException:
                        try:
                            hedef_yol.unlink(missing_ok=True)
                        except OSError:
                            pass
                        raise
                    if beklenen_cl is not None and toplam < beklenen_cl:
                        try:
                            hedef_yol.unlink(missing_ok=True)
                        except OSError:
                            pass
                        if kalan_hak and self._bekle(bekleme):
                            continue
                        raise IndirmeHatasi(f"dosya_indir: yarım dosya ({toplam}/{beklenen_cl} bayt)")
                return hedef_yol
            except DosyaCokBuyuk:
                raise
            except IndirmeHatasi:
                raise
            except urllib.error.HTTPError as e:
                ra = _retry_after_oku(None, e.headers)
                try:
                    e.close()
                except Exception:  # noqa: BLE001
                    pass
                if e.code in (404, 410) and not yenilendi and kalan_hak:
                    yenilendi = True
                    url = None
                    if self._bekle(min(1.0, bekleme)):
                        continue
                if e.code == 429 and kalan_hak:
                    b = ra if ra is not None else bekleme
                    if b <= _KIRK_IKIDOKUZ_AZAMI_BEKLEME and self._bekle(b):
                        continue
                if 500 <= e.code < 600 and kalan_hak:
                    if self._bekle(bekleme):
                        continue
                raise IndirmeHatasi(f"dosya_indir: HTTP {e.code}", retry_after=ra, kod=e.code) from None
            except (urllib.error.URLError, TimeoutError, OSError, http.client.HTTPException, ValueError) as e:
                try:
                    hedef_yol.unlink(missing_ok=True)
                except OSError:
                    pass
                if kalan_hak and self._bekle(bekleme):
                    continue
                raise IndirmeHatasi(f"dosya_indir: ağ hatası ({type(e).__name__})") from None
        raise IndirmeHatasi("dosya_indir: indirilemedi")

    def ses_gonder(self, chat_id: int, ogg: bytes | Path, yanitla: int | None = None, sure: int | None = None,
                   dosya_adi: str = "yanit.ogg", aciklama: str | None = None) -> int:
        """OGG/Opus ses baytlarını ya da dosya yolunu sendVoice ile gönderir; mesaj kimliğini döner."""
        alanlar: dict = {"chat_id": chat_id}
        if yanitla:
            alanlar["reply_parameters"] = {"message_id": yanitla, "allow_sending_without_reply": True}
        if sure is not None and sure > 0:
            alanlar["duration"] = int(round(sure))
        if aciklama:
            alanlar["caption"] = aciklama
        akistan = isinstance(ogg, (os.PathLike, str))
        m = self.cagir_multipart("sendVoice", alanlar, {"voice": (dosya_adi, ogg, "audio/ogg")},
                                 zaman_asimi=120 if akistan else 60,
                                 yeniden_dene=akistan)
        return m["message_id"]

    def belge_gonder(self, chat_id: int, dosya: bytes | Path, dosya_adi: str = "transkript.txt",
                     aciklama: str | None = None, yanitla: int | None = None,
                     tur: str = "text/plain; charset=utf-8") -> int:
        """Dosya yolunu ya da baytlarını sendDocument ile gönderir; mesaj kimliğini döner."""
        alanlar: dict = {"chat_id": chat_id}
        if yanitla:
            alanlar["reply_parameters"] = {"message_id": yanitla, "allow_sending_without_reply": True}
        if aciklama:
            alanlar["caption"] = aciklama
        m = self.cagir_multipart("sendDocument", alanlar, {"document": (dosya_adi, dosya, tur)},
                                 zaman_asimi=120, yeniden_dene=True)
        return m["message_id"]

    def guncellemeler(self, offset: int, bekle: int = 25) -> list:
        return self.cagir("getUpdates", zaman_asimi=bekle + 10, offset=offset, timeout=bekle,
                          allowed_updates=["message", "callback_query", "message_reaction"])

    def gonder(self, chat_id: int, metin: str, yanitla: int | None = None, dugmeler=None) -> list[int]:
        """Uzun metni parçalar; düğmeler son parçaya eklenir. Tüm parçalar giden kilidi altında ardışık gönderilir."""
        idler = []
        parcalar = bol(metin)
        with self._gonder_kilit:
            for i, p in enumerate(parcalar):
                son = i == len(parcalar) - 1
                m = self.cagir("sendMessage", chat_id=chat_id, text=p,
                               reply_parameters={"message_id": yanitla, "allow_sending_without_reply": True} if (yanitla and i == 0) else None,
                               reply_markup=(dugmeler if isinstance(dugmeler, dict)  # ör. force_reply
                                             else {"inline_keyboard": dugmeler}) if (dugmeler and son) else None,
                               link_preview_options={"is_disabled": True})
                idler.append(m["message_id"])
        return idler

    def duzenle(self, chat_id: int, mesaj_id: int, metin: str, dugmeler=None) -> None:
        try:
            with self._gonder_kilit:
                self.cagir("editMessageText", chat_id=chat_id, message_id=mesaj_id, text=_duzenle_metni(metin),
                           reply_markup={"inline_keyboard": dugmeler} if dugmeler else {"inline_keyboard": []})
        except TelegramHata as e:
            if "not modified" not in str(e):
                raise

    def dugme_kaldir(self, chat_id: int, mesaj_id: int) -> None:
        try:
            self.cagir("editMessageReplyMarkup", chat_id=chat_id, message_id=mesaj_id, reply_markup={"inline_keyboard": []})
        except TelegramHata as e:
            if "not modified" not in str(e):
                raise

    def mesaj_sil(self, chat_id: int, mesaj_id: int) -> None:
        """deleteMessage: ör. uzak onay kodu okununca sohbetten kaldırılır."""
        self.cagir("deleteMessage", chat_id=chat_id, message_id=mesaj_id)

    def cevapla(self, callback_id: str, metin: str | None = None) -> None:
        self.cagir("answerCallbackQuery", callback_query_id=callback_id, text=metin)

    def eylem(self, chat_id: int, ad: str = "typing") -> None:
        try:
            self.cagir("sendChatAction", chat_id=chat_id, action=ad)
        except TelegramHata:
            pass

    def yaziyor(self, chat_id: int) -> None:
        self.eylem(chat_id, "typing")
