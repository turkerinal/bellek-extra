"""Telegram Bot API istemcisi (yalnız stdlib, uzun yoklama).

Token yalnız istek adresinde kullanılır; hata iletilerine ve günlüğe asla girmez (urllib hatalarının `url`
alanı okunmaz, yalnız Telegram'ın `description` alanı ve HTTP kodu aktarılır).
"""

from __future__ import annotations

import http.client
import json
import re
import urllib.error
import urllib.request

PARCA = 4000  # Telegram sınırı 4096; satır sonundan bölmek için pay


class TelegramHata(Exception):
    pass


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
    for satir in (metin or "").splitlines():
        s = satir.rstrip()
        cit = s.lstrip()
        if cit.startswith("```"):
            if kod is None:
                kod = cit[3:].strip()
                if kod == "openui-lang":
                    cikti += ["", "(tablo/görsel OpenChamber'da)", ""]
            else:
                kod = None
            continue
        if kod is not None:
            if kod != "openui-lang":
                cikti.append(s)
            continue
        if cit.startswith("#"):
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
        parcalar.append(metin[:kes])
        metin = metin[kes:].lstrip("\n")
    parcalar.append(metin)
    return parcalar


class Telegram:
    def __init__(self, token: str, opener=None):
        self._taban = f"https://api.telegram.org/bot{token}/"
        self._ac = opener or urllib.request.urlopen

    def cagir(self, yontem: str, zaman_asimi: float = 30, **param):
        govde = json.dumps({k: v for k, v in param.items() if v is not None}).encode("utf-8")
        istek = urllib.request.Request(self._taban + yontem, data=govde, method="POST",
                                       headers={"Content-Type": "application/json"})
        try:
            with self._ac(istek, timeout=zaman_asimi) as r:
                yanit = json.load(r)
        except urllib.error.HTTPError as e:
            try:
                aciklama = json.load(e).get("description", "")
            except Exception:  # noqa: BLE001
                aciklama = ""
            raise TelegramHata(f"{yontem}: HTTP {e.code} {aciklama}".strip()) from None
        except (urllib.error.URLError, TimeoutError, OSError, http.client.HTTPException, ValueError) as e:
            # Yalnız tür adı: InvalidURL gibi iletiler URL'yi, yani token'ı içerir. HTTPException (IncompleteRead,
            # RemoteDisconnected) ve ValueError (200 ile gelen HTML) da ağ hatası sayılır; ana döngü düşmez.
            raise TelegramHata(f"{yontem}: ağ hatası ({type(e).__name__})") from None
        if not isinstance(yanit, dict):
            raise TelegramHata(f"{yontem}: beklenmeyen yanıt")
        if not yanit.get("ok"):
            raise TelegramHata(f"{yontem}: {yanit.get('description', 'bilinmeyen hata')}")
        return yanit.get("result")

    def guncellemeler(self, offset: int, bekle: int = 50) -> list:
        return self.cagir("getUpdates", zaman_asimi=bekle + 10, offset=offset, timeout=bekle,
                          allowed_updates=["message", "callback_query"])

    def gonder(self, chat_id: int, metin: str, yanitla: int | None = None, dugmeler=None) -> list[int]:
        """Uzun metni parçalar; düğmeler son parçaya eklenir. Dönüş: gönderilen mesaj kimlikleri."""
        idler = []
        parcalar = bol(metin)
        for i, p in enumerate(parcalar):
            son = i == len(parcalar) - 1
            m = self.cagir("sendMessage", chat_id=chat_id, text=p,
                           reply_parameters={"message_id": yanitla, "allow_sending_without_reply": True} if (yanitla and i == 0) else None,
                           reply_markup={"inline_keyboard": dugmeler} if (dugmeler and son) else None,
                           link_preview_options={"is_disabled": True})
            idler.append(m["message_id"])
        return idler

    def duzenle(self, chat_id: int, mesaj_id: int, metin: str, dugmeler=None) -> None:
        try:
            self.cagir("editMessageText", chat_id=chat_id, message_id=mesaj_id, text=bol(metin)[0],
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

    def cevapla(self, callback_id: str, metin: str | None = None) -> None:
        self.cagir("answerCallbackQuery", callback_query_id=callback_id, text=metin)

    def yaziyor(self, chat_id: int) -> None:
        try:
            self.cagir("sendChatAction", chat_id=chat_id, action="typing")
        except TelegramHata:
            pass
