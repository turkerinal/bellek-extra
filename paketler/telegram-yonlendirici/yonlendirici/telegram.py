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
    def __init__(self, mesaj: str, retry_after: float | None = None, kod: int | None = None):
        super().__init__(mesaj)
        self.retry_after = retry_after
        self.kod = kod


class DosyaCokBuyuk(TelegramHata):
    """İndirilmek istenen Telegram dosyası boyut sınırını (20 MB) aşıyor."""


def _param_temizle(s: str) -> str:
    return str(s).replace("\r", "").replace("\n", "").replace('"', "_")


def multipart_kodla(alanlar: dict[str, str], dosyalar: dict[str, tuple[str, bytes, str]],
                    sinir: str | None = None) -> tuple[bytes, str]:
    """Stdlib ile RFC 7578 multipart/form-data gövdesi ve Content-Type başlığı üretir."""
    sinir = sinir or f"----Yonlendirici{secrets.token_hex(16)}"
    parcalar: list[bytes] = []
    ayrac = f"--{sinir}\r\n".encode("ascii")
    for ad, deger in alanlar.items():
        parcalar.append(ayrac)
        parcalar.append(f'Content-Disposition: form-data; name="{_param_temizle(ad)}"\r\n\r\n'.encode("utf-8"))
        parcalar.append(str(deger).encode("utf-8"))
        parcalar.append(b"\r\n")
    for ad, (dosya_adi, icerik, tur) in dosyalar.items():
        tur_temiz = str(tur or "application/octet-stream").replace("\r", "").replace("\n", "")
        parcalar.append(ayrac)
        parcalar.append(
            f'Content-Disposition: form-data; name="{_param_temizle(ad)}"; '
            f'filename="{_param_temizle(dosya_adi)}"\r\n'
            f"Content-Type: {tur_temiz}\r\n\r\n".encode("utf-8")
        )
        parcalar.append(icerik)
        parcalar.append(b"\r\n")
    parcalar.append(f"--{sinir}--\r\n".encode("ascii"))
    return b"".join(parcalar), f"multipart/form-data; boundary={sinir}"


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

    def _istek_yap(self, yontem: str, govde: bytes, icerik_turu: str, zaman_asimi: float = 30):
        for deneme in range(3):
            istek = urllib.request.Request(self._taban + yontem, data=govde, method="POST",
                                           headers={"Content-Type": icerik_turu})
            try:
                with self._ac(istek, timeout=zaman_asimi) as r:
                    yanit = json.load(r)
            except urllib.error.HTTPError as e:
                veri = None
                aciklama = ""
                try:
                    veri = json.load(e)
                    if isinstance(veri, dict):
                        aciklama = str(veri.get("description") or "")
                except Exception:  # noqa: BLE001
                    pass
                finally:
                    try:
                        e.close()
                    except Exception:  # noqa: BLE001
                        pass
                ra = _retry_after_oku(veri, e.headers)
                if e.code == 429 and deneme < 2:
                    bekleme = ra if ra is not None else min(1.0 * (deneme + 1), _KIRK_IKIDOKUZ_AZAMI_BEKLEME)
                    if bekleme <= _KIRK_IKIDOKUZ_AZAMI_BEKLEME and self._bekle(bekleme):
                        continue
                raise TelegramHata(f"{yontem}: HTTP {e.code} {aciklama}".strip(),
                                   retry_after=ra, kod=e.code) from None
            except (urllib.error.URLError, TimeoutError, OSError, http.client.HTTPException, ValueError) as e:
                # Yalnız tür adı: InvalidURL gibi iletiler URL'yi, yani token'ı içerir. HTTPException (IncompleteRead,
                # RemoteDisconnected) ve ValueError (200 ile gelen HTML) da ağ hatası sayılır; ana döngü düşmez.
                raise TelegramHata(f"{yontem}: ağ hatası ({type(e).__name__})") from None
            if not isinstance(yanit, dict):
                raise TelegramHata(f"{yontem}: beklenmeyen yanıt")
            if not yanit.get("ok"):
                ra = _retry_after_oku(yanit)
                kod = yanit.get("error_code") if isinstance(yanit.get("error_code"), int) else None
                if kod == 429 and deneme < 2:
                    bekleme = ra if ra is not None else min(1.0 * (deneme + 1), _KIRK_IKIDOKUZ_AZAMI_BEKLEME)
                    if bekleme <= _KIRK_IKIDOKUZ_AZAMI_BEKLEME and self._bekle(bekleme):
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

    def cagir_multipart(self, yontem: str, alanlar: dict, dosyalar: dict, zaman_asimi: float = 60):
        duz: dict[str, str] = {}
        for k, v in alanlar.items():
            if v is None:
                continue
            duz[k] = json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else str(v)
        govde, icerik_turu = multipart_kodla(duz, dosyalar)
        if yontem in ("sendVoice", "sendAudio", "sendDocument"):
            with self._gonder_kilit:
                return self._istek_yap(yontem, govde, icerik_turu, zaman_asimi=zaman_asimi)
        return self._istek_yap(yontem, govde, icerik_turu, zaman_asimi=zaman_asimi)

    def dosya_indir(self, file_id: str, hedef: str | Path, azami_bayt: int = DOSYA_AZAMI_BAYT,
                    zaman_asimi: float = 60) -> Path:
        """getFile + /file/bot<TOKEN>/<file_path> ile dosyayı hedefe (0600) indirir. Token hataya asla girmez."""
        bilgi = self.cagir("getFile", zaman_asimi=min(30.0, zaman_asimi), file_id=file_id)
        if not isinstance(bilgi, dict) or not isinstance(bilgi.get("file_path"), str) or not bilgi["file_path"].strip():
            raise TelegramHata("getFile: dosya yolu eksik")
        boyut = bilgi.get("file_size")
        if isinstance(boyut, int) and not isinstance(boyut, bool) and boyut > azami_bayt:
            raise DosyaCokBuyuk(f"dosya {azami_bayt // (1024 * 1024)} MB sınırını aşıyor", kod=413)
        yol = bilgi["file_path"].lstrip("/")
        if not yol or ".." in yol.split("/") or "\r" in yol or "\n" in yol or "\\" in yol:
            raise TelegramHata("getFile: geçersiz dosya yolu")
        url = self._dosya_taban + urllib.parse.quote(yol, safe="/")
        hedef_yol = Path(hedef)
        for deneme in range(3):
            istek = urllib.request.Request(url, method="GET")
            try:
                with self._ac(istek, timeout=zaman_asimi) as r:
                    cl = r.headers.get("Content-Length") if getattr(r, "headers", None) else None
                    if cl is not None:
                        try:
                            if int(cl) > azami_bayt:
                                raise DosyaCokBuyuk(f"dosya {azami_bayt // (1024 * 1024)} MB sınırını aşıyor", kod=413)
                        except ValueError:
                            pass
                    fd = os.open(hedef_yol, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
                    toplam = 0
                    try:
                        with os.fdopen(fd, "wb") as f:
                            while True:
                                parca = r.read(65536)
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
                return hedef_yol
            except DosyaCokBuyuk:
                raise
            except urllib.error.HTTPError as e:
                ra = _retry_after_oku(None, e.headers)
                try:
                    e.close()
                except Exception:  # noqa: BLE001
                    pass
                if e.code == 429 and deneme < 2:
                    bekleme = ra if ra is not None else min(1.0 * (deneme + 1), _KIRK_IKIDOKUZ_AZAMI_BEKLEME)
                    if bekleme <= _KIRK_IKIDOKUZ_AZAMI_BEKLEME and self._bekle(bekleme):
                        continue
                raise TelegramHata(f"dosya_indir: HTTP {e.code}", retry_after=ra, kod=e.code) from None
            except (urllib.error.URLError, TimeoutError, OSError, http.client.HTTPException, ValueError) as e:
                try:
                    hedef_yol.unlink(missing_ok=True)
                except OSError:
                    pass
                raise TelegramHata(f"dosya_indir: ağ hatası ({type(e).__name__})") from None
        raise TelegramHata("dosya_indir: indirilemedi")

    def ses_gonder(self, chat_id: int, ogg: bytes, yanitla: int | None = None, sure: int | None = None,
                   dosya_adi: str = "yanit.ogg") -> int:
        """OGG/Opus ses baytlarını sendVoice ile gönderir; gönderilen mesaj kimliğini döner."""
        alanlar: dict = {"chat_id": chat_id}
        if yanitla:
            alanlar["reply_parameters"] = {"message_id": yanitla, "allow_sending_without_reply": True}
        if sure is not None and sure > 0:
            alanlar["duration"] = int(round(sure))
        m = self.cagir_multipart("sendVoice", alanlar, {"voice": (dosya_adi, ogg, "audio/ogg")}, zaman_asimi=60)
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
