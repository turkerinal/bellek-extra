"""Uzak onay (protokol v2): bellek'in onay isteklerini Telegram'dan tek dokunuşla ya da PIN tuş takımıyla yanıtlamak.

Özellik bellek tarafında, kullanıcının kendi terminalinde `bellek uzak-onay kur` ile açılır. Duyuruyu bot YAPMAZ:
bellek Telegram mesajını kendisi gönderir ve onayı taşıyan sır (anahtar) yalnız düğmenin callback_data'sında durur
("uo2|<id>|e|<anahtar>" / "uo2|<id>|h|<anahtar>"). Bot yalnız şunu yapar:

1. Motor ayarını okur: sabit yol, root'a ait, başkasının yazamadığı düzenli dosya (ortam değişkeni yerini değiştiremez).
   Yalnız `surum` (2), `etkin` (bool) ve `sohbetler` (tam sayı sohbet kimlikleri) anahtarlarına bakar; `token` alanını
   yok sayar. Dosya yoksa, güvenilmezse ya da `etkin` true değilse özellik kapalıdır ve bot hiçbir şey yapmaz.
2. "uo2|" düğmesine basılınca, sohbet hem botun eşleşmiş sohbeti hem motorun `sohbetler` listesindeyse, kuyruktaki
   (hesabın ev dizininde ~/.local/state/bellek/uzak-onay/) istek-<id>.json dosyasını doğrular ve kararı anahtarla
   birlikte isteğin Unix soketine iletir; sonucu düğme yanıtında kısaca gösterir.
3. PIN düzeyindeki istekte (`seviye: kod`, bellek 0.94.0+) Onayla'dan sonra bellek sohbete rastgele 4 haneli kodu ve
   bir tuş takımını gönderir (PIN yoktur) ve `kod_gonderildi` yanıtlar. Tuş takımının her tuşu yukarıdaki gibi bir
   düğmedir; basışlar sırayla ve eksiksiz iletilir. (Eski `seviye: pin`, bellek 0.93.x: PIN tuş takımı, 6-12 rakamlık
   yazılan mesaj silinir.)
4. `kod_gonderildi` gelince bot o isteğin kod adımını YALNIZ BELLEKTE tutar ve hangi istek olduğunu sohbete yazar. Bu adım
   sürerken sohbette yalnız 4 rakamdan oluşan mesaj koddur: asistana gitmez, günlüğe yazılmaz, Telegram'dan silinir ve
   Onayla anahtarıyla YALNIZ o isteğin soketine iletilir. Birden çok kod adımı açıksa bot tahmin etmez: kod iletisine
   "Yanıtla" ile yazılan kod o isteğe gider, düz yazılan kod silinir ve hiçbirine iletilmez. Bot yeniden başlayıp adım kaybolsa bile kuyrukta açık bir `kod` isteği varken 4 rakamlık mesaj
   silinir ve iletilmez (canlı kod asistana sızmasın). /iptal adımı bırakır; isteğin bitişi geçince adım düşer.
5. Eski "uo|" (v1) düğmesine yalnız "bellek'i güncelleyin" notuyla yanıt verilir.

Anahtar ve kod hiçbir yere (durum.json, günlük, hata iletisi) yazılmaz. İstekler hiçbir koşulda kendiliğinden
onaylanmaz; botun tam yetki kipi de bu akışa dokunmaz.
"""

from __future__ import annotations

import json
import math
import os
import re
import socket
import stat
import sys
import threading
import time
from collections import deque
from pathlib import Path

SURUM = 2
_ISTEK_ADI = re.compile(r"istek-([0-9a-f]{32})\.json")
_KIMLIK = re.compile(r"[0-9a-f]{32}")
_OZET = re.compile(r"[0-9a-f]{64}")
_ANAHTAR = re.compile(r"[A-Za-z0-9_-]{22}")  # secrets.token_urlsafe(16)
_KOD = re.compile(r"[0-9]{4}")
_PIN = re.compile(r"[0-9]{6,12}")
SEVIYELER = {"dugme", "pin", "kod"}  # pin: yalnız bellek 0.93.x (PIN tuş takımı); kod: bellek 0.94.0+
ISTEK_AZAMI_BAYT = 256 * 1024  # motor 14.000 karakterlik metni kesmeden sorar; JSON kaçışlarıyla 64 KB aşılır
TUS_SIRASI_AZAMI = 64  # bir istek için bekleyen en çok basış
SOKET_ZAMAN_ASIMI = 10.0
TARAMA_ARALIK_SN = 3.0  # bekleyen kod adımlarının süresini denetleme aralığı
SONUCLAR = {"onaylandi", "reddedildi", "pin_istendi", "tus", "yanlis_pin", "kod_gonderildi", "yanlis_kod",
            "suresi_doldu", "kilitli", "gecersiz", "kapandi"}
IPTAL_KOMUTLARI = {"/iptal", "/vazgec", "/vazgeç"}
ESKI_SURUM_NOTU = "Bu onay eski sürümden; bellek'i güncelleyin."

# bellek 0.89.0+ (S-141): root'a ait sabit yol. Ajan aynı hesapta çalıştığı için yerini ortamdan almak, izinli sohbet
# listesini ona bırakmak olurdu. Testler bu iki adı süreç içinde taklit eder; üründe karşılığı yoktur.
AYAR_YOLU = "/etc/bellek-uzak-onay.json"
AYAR_SAHIBI = 0
AYAR_AZAMI_BAYT = 64 * 1024
_UID_HARITASI = "/proc/self/uid_map"

# Düğme sonucunun düğme yanıtındaki (answerCallbackQuery) kısa metni.
DUGME_NOTLARI = {
    "onaylandi": "✅ Onaylandı.",
    "reddedildi": "❌ Reddedildi.",
    "pin_istendi": "🔐 Tuş takımı geldi: PIN'i düğmelerle girin, mesaj olarak yazmayın.",
    "kod_gonderildi": "🔐 Kod gönderildi; aynı 4 haneyi yazın ya da tuş takımından girin.",
    "suresi_doldu": "⌛ İsteğin süresi dolmuş; karar verilmedi.",
    "kilitli": "🔒 Telegram'dan onay kilitli; masaüstünden karar verin.",
    "gecersiz": "⚠️ bellek bunu geçersiz saydı; karar verilmedi.",
    "kapandi": "ℹ️ İstek artık açık değil; karar iletilmedi.",
}
# Kod adımı sonucunun sohbete yazılan kısa metni (yanlis_kod ayrıca işlenir).
KOD_NOTLARI = {
    "onaylandi": "✅ Kod doğru; onaylandı.",
    "reddedildi": "❌ İstek reddedilmiş; kod iletilmedi.",
    "kod_gonderildi": "🔐 Yeni kod gönderildi; son gelen 4 haneyi yazın.",
    "suresi_doldu": "⌛ İsteğin süresi dolmuştu; karar verilmedi.",
    "kilitli": "🔒 Telegram'dan onay kilitli; karar verilmedi. Masaüstünden karar verin.",
    "gecersiz": "⚠️ bellek kodu geçersiz saydı; karar verilmedi.",
    "kapandi": "ℹ️ İstek artık açık değil (ekrandan karar verilmiş ya da bellek kapanmış); kod iletilmedi.",
}


def _ev() -> Path:
    """Motorla aynı ev dizini (parola veritabanı); HOME/XDG değişkenleri kuyruğu taşımasın."""
    try:
        import pwd
        return Path(pwd.getpwuid(os.getuid()).pw_dir)
    except (ImportError, KeyError, AttributeError):
        return Path.home()


def ayar_yolu() -> Path:
    """Motorun ayarı. Bot yalnız hangi sohbetlerin karar verebileceğini buradan öğrenir; anahtar, PIN ve kod denetimini
    motor kendisi yapar."""
    return Path(AYAR_YOLU)


def kuyruk_dizini() -> Path:
    return _ev() / ".local" / "state" / "bellek" / "uzak-onay"


def _ilk_ad_alani() -> bool:
    """Süreç ilk kullanıcı ad alanında mı (Linux)? Motorla aynı denetim: `unshare -rm` içinde kullanıcı kendi dosyasını
    uid 0 gösterebilir, orada sahiplik bir şey kanıtlamaz. Harita okunamazsa ya da procfs dosyası değilse hayır."""
    if not sys.platform.startswith("linux"):
        return True
    try:
        with open(_UID_HARITASI, "rb") as f:
            st = os.fstat(f.fileno())
            return stat.S_ISREG(st.st_mode) and st.st_size == 0 and f.read(256).split() == [b"0", b"0", b"4294967295"]
    except OSError:
        return False


def _guvenilir_oku() -> bytes | None:
    """Ayarın içeriği; yalnız root'a ait, başkasının yazamadığı düzenli dosyaysa (dizini de öyleyse). Yoksa None.
    Denetim açılan dosya üzerinde yapılır: denetim ile okuma arasında dosya değiştirilemesin."""
    if not _ilk_ad_alani():
        return None
    try:
        ust = os.stat(os.path.dirname(AYAR_YOLU))
        if ust.st_uid != AYAR_SAHIBI or ust.st_mode & 0o022:
            return None
        fd = os.open(AYAR_YOLU, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    except (OSError, AttributeError):  # AttributeError: POSIX olmayan sistem; uzak onay orada zaten yok
        return None
    try:
        st = os.fstat(fd)
        if (not stat.S_ISREG(st.st_mode) or st.st_uid != AYAR_SAHIBI or st.st_mode & 0o022
                or st.st_size > AYAR_AZAMI_BAYT):
            return None
        return os.read(fd, AYAR_AZAMI_BAYT)
    except OSError:
        return None
    finally:
        os.close(fd)


def _tam_sayi(x) -> bool:
    return isinstance(x, int) and not isinstance(x, bool)


def _zaman(x) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def motor_ayari() -> tuple[bool, frozenset[int]]:
    """(etkin, sohbetler). Güvenilmeyen, okunamayan, bozuk, surum'u 2 olmayan (v1 ayarı dahil) ya da `etkin` true
    olmayan ayar: kapalı. `surum` hiç yoksa 2 sayılır (motor onu her zaman yazar). `token` alanı okunmaz."""
    ham = _guvenilir_oku()
    try:
        veri = json.loads(ham.decode("utf-8")) if ham else None
    except ValueError:
        return False, frozenset()
    if not isinstance(veri, dict):
        return False, frozenset()
    surum = veri.get("surum", SURUM)
    if not _tam_sayi(surum) or surum != SURUM or veri.get("etkin") is not True:
        return False, frozenset()
    sohbetler = veri.get("sohbetler")
    if not isinstance(sohbetler, list):
        return False, frozenset()
    return True, frozenset(s for s in sohbetler if _tam_sayi(s))


def _soket_kuyrukta_mi(soket, dizin: Path) -> bool:
    if not isinstance(soket, str) or not soket or "\x00" in soket or not os.path.isabs(soket):
        return False
    if os.path.normpath(soket) != soket:  # "..", çift bölü vb. yok
        return False
    try:
        kok = os.path.realpath(dizin)
        ust = os.path.realpath(os.path.dirname(soket))
    except (OSError, ValueError):
        return False
    hedef = os.path.join(ust, os.path.basename(soket))
    return os.path.commonpath([kok, hedef]) == kok and hedef != kok


def istek_bitisi(v: dict) -> float | None:
    """İsteğin bitiş anı (epoch). v2 taslağı `bitis`i epoch yazar; v1 dosyasındaki adlar korunursa epoch
    `bitis_ts`tedir (`bitis` ISO metnidir). İkisini de kabul eder; sayı yoksa None."""
    for alan in ("bitis_ts", "bitis"):
        if _zaman(v.get(alan)):
            return float(v[alan])
    return None


def istek_oku(yol: Path, dizin: Path, simdi: float | None = None) -> dict | None:
    """Tek istek dosyasını doğrular; geçersizse None. Bağlantı (symlink), yabancı sahipli ya da çok büyük dosya,
    ad/kimlik uyuşmazlığı, surum != 2, bilinmeyen seviye, bozuk JSON, süresi geçmiş istek ve kuyruk dışını gösteren
    soket reddedilir."""
    m = _ISTEK_ADI.fullmatch(yol.name)
    if not m:
        return None
    try:
        fd = os.open(yol, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))
    except OSError:
        return None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid() or st.st_size > ISTEK_AZAMI_BAYT:
            return None
        with os.fdopen(fd, "rb", closefd=False) as f:
            ham = f.read(ISTEK_AZAMI_BAYT + 1)
    except OSError:
        return None
    finally:
        os.close(fd)
    try:
        v = json.loads(ham.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return None
    if not isinstance(v, dict) or not _tam_sayi(v.get("surum")) or v.get("surum") != SURUM:
        return None
    if v.get("id") != m.group(1):
        return None
    if v.get("seviye") not in SEVIYELER:
        return None
    if not isinstance(v.get("ozet_sha256"), str) or not _OZET.fullmatch(v["ozet_sha256"]):
        return None
    bitis = istek_bitisi(v)
    if bitis is None or bitis <= (time.time() if simdi is None else simdi):
        return None
    if not _soket_kuyrukta_mi(v.get("soket"), dizin):
        return None
    for alan in ("baslik", "metin"):
        if v.get(alan) is not None and not isinstance(v.get(alan), str):
            return None
    if v.get("baglam") is not None and not isinstance(v.get("baglam"), dict):
        return None
    return v


def istek_bul(iid: str, dizin: Path | None = None, simdi: float | None = None) -> dict | None:
    """Kuyrukta istek-<iid>.json'u bulur ve doğrular (iid 32 hex değilse hiç bakmaz)."""
    if not isinstance(iid, str) or not _KIMLIK.fullmatch(iid):
        return None
    dizin = kuyruk_dizini() if dizin is None else dizin
    return istek_oku(dizin / f"istek-{iid}.json", dizin, simdi)


def karar_gonder(soket_yolu: str, mesaj: dict, zaman_asimi: float = SOKET_ZAMAN_ASIMI) -> dict:
    """Kararı isteğin soketine tek JSON satırı olarak yazar, tek satır yanıt okur. Bağlanamama, zaman aşımı ya da
    bozuk yanıt: {"sonuc": "kapandi"}. Mesaj (anahtar ve kod içerir) hiçbir hata iletisine girmez."""
    try:
        st = os.lstat(soket_yolu)
        if not stat.S_ISSOCK(st.st_mode) or st.st_uid != os.getuid():
            return {"sonuc": "kapandi"}
    except OSError:
        return {"sonuc": "kapandi"}
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
            s.settimeout(zaman_asimi)
            s.connect(soket_yolu)
            s.sendall(json.dumps(mesaj, ensure_ascii=False).encode("utf-8") + b"\n")
            alinan = b""
            while b"\n" not in alinan and len(alinan) <= 65536:
                parca = s.recv(4096)
                if not parca:
                    break
                alinan += parca
    except (OSError, ValueError):
        return {"sonuc": "kapandi"}
    try:
        yanit = json.loads(alinan.split(b"\n", 1)[0].decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return {"sonuc": "kapandi"}
    if not isinstance(yanit, dict) or yanit.get("sonuc") not in SONUCLAR:
        return {"sonuc": "gecersiz"}
    sonuc = {"sonuc": yanit["sonuc"]}
    for alan in ("kalan_deneme", "hane"):
        x = yanit.get(alan)
        if _tam_sayi(x) and 0 <= x <= 99:
            sonuc[alan] = x
    return sonuc


def istek_adi(istek: dict) -> str:
    """İsteğin iş ve işlemi, tek satır (yalnız ekranda gösterilir; bağlayan şey isteğin kimliği ve anahtarıdır)."""
    from .opencode import _maskele
    baglam = istek.get("baglam") or {}
    ilk = next((x.strip() for x in (istek.get("metin") or "").splitlines() if x.strip()), "")
    parcalar = [istek.get("baslik") or "", baglam.get("komut") if isinstance(baglam.get("komut"), str) else "", ilk]
    gorulen = [" ".join(x.split()) for x in parcalar if x and x.strip()]
    metin = _maskele(" · ".join(dict.fromkeys(gorulen))) or "adsız istek"
    return metin if len(metin) <= 220 else metin[:219] + "…"


def dugme_notu(yanit: dict) -> str:
    """Motor yanıtının düğme üstündeki kısa metni."""
    sonuc = yanit.get("sonuc")
    if sonuc == "tus":
        return "•" * yanit.get("hane", 0) or "PIN boş"
    if sonuc == "yanlis_kod":
        kalan = yanit.get("kalan_deneme", 0)
        return (f"❌ Kod yanlış. Kalan deneme: {kalan}. Tuşları yeniden girin ya da kodu yazın." if kalan
                else "❌ Kod yanlış ve deneme hakkı kalmadı; istek reddedildi.")
    if sonuc == "yanlis_pin":
        kalan = yanit.get("kalan_deneme", 0)
        return (f"❌ PIN yanlış. Kalan deneme: {kalan}. Baştan girin." if kalan
                else "❌ PIN yanlış ve deneme hakkı kalmadı; istek reddedildi.")
    return DUGME_NOTLARI.get(sonuc, DUGME_NOTLARI["gecersiz"])


def dugme_ayristir(veri: str) -> tuple[str, str, str] | None:
    """"uo2|<id>|e|<anahtar>" → (id, "e"|"h", anahtar); biçim tutmazsa None."""
    parcalar = veri.split("|")
    if len(parcalar) != 4 or parcalar[0] != "uo2":
        return None
    _, iid, secim, anahtar = parcalar
    if not _KIMLIK.fullmatch(iid) or secim not in ("e", "h") or not _ANAHTAR.fullmatch(anahtar):
        return None
    return iid, secim, anahtar


class UzakOnay:
    """Bot içindeki uzak onay durumu. Yalnız bellekte tutulur: anahtar ve kod hiçbir zaman diske ya da günlüğe
    yazılmaz."""

    def __init__(self, bot):
        self.bot = bot
        self.kilit = threading.RLock()
        # istek → {"id", "sohbet", "ad", "ozet", "anahtar", "soket", "bitis", "gonderiliyor", "iletiler"}
        self.kod_bekleyen: dict[str, dict] = {}
        self.isleniyor: set[str] = set()  # soketine düğme kararı giden istekler (çift dokunuş tek gitsin)
        self.kod_biten: set[str] = set()  # kod adımı karara bağlanmış istekler (dosyası silinene dek güvenlik ağı dışında)
        self.basislar: dict[str, deque] = {}  # PIN'li istek → sırada bekleyen basışlar (sıra bozulmasın)
        self.pin_bekleyen: dict[int, tuple[str, float]] = {}  # sohbet → (istek, bitiş): tuş takımı açık

    # ------------------------------------------------------------------ yardımcılar
    @property
    def tg(self):
        return self.bot.tg

    def _acik(self) -> bool:
        return self.bot.ayar.get("uzak_onay", True) is not False

    def izinli(self, sohbet) -> bool:
        """Özellik açık, sohbet botun eşleşmiş sohbeti VE motorun `sohbetler` listesinde mi?"""
        if not self._acik() or not _tam_sayi(sohbet) or sohbet != self.bot.chat:
            return False
        etkin, sohbetler = motor_ayari()
        return etkin and sohbet in sohbetler

    def _gunluk(self, *a) -> None:
        from .bot import gunluk  # döngüsel içe aktarma yok: bot bu modülü içe aktarır
        gunluk(*a)

    def _gonder(self, sohbet: int, metin: str, yanitla=None) -> list[int]:
        from .telegram import TelegramHata
        try:
            return self.tg.gonder(sohbet, metin, yanitla=yanitla) or []
        except TelegramHata as e:
            self._gunluk("uzak onay: mesaj gönderilemedi:", e)
            return []

    def _sil(self, sohbet: int, mid) -> None:
        from .telegram import TelegramHata
        try:
            if hasattr(self.tg, "mesaj_sil"):
                self.tg.mesaj_sil(sohbet, mid)
            else:
                self.tg.cagir("deleteMessage", chat_id=sohbet, message_id=mid)
        except TelegramHata as e:
            self._gunluk("uzak onay: kod mesajı silinemedi:", e)

    def _cevapla(self, cq_id, metin: str | None = None) -> None:
        self.bot._cevapla(cq_id, metin)

    def _adimi_birak(self, iid: str) -> None:
        """Bu isteğe ait bekleyen kod adımlarını düşürür (kilit altında çağrılır)."""
        self.kod_bekleyen.pop(iid, None)
        for sohbet in [s for s, (i, _) in self.pin_bekleyen.items() if i == iid]:
            del self.pin_bekleyen[sohbet]

    def _bitti(self, iid: str, yanit: dict) -> None:
        """Karara bağlanan istek (kilit altında). "kapandi"/"gecersiz" sayılmaz: soket hatası olabilir, kod hâlâ canlıdır."""
        if yanit["sonuc"] in ("onaylandi", "reddedildi", "suresi_doldu", "kilitli", "yanlis_kod"):
            self.kod_biten.add(iid)

    # ------------------------------------------------------------------ kod adımı ↔ istek bağı
    def _kod_adimi_ac(self, sohbet: int, istek: dict, anahtar: str) -> None:
        """İsteğin kendi kod adımını açar (öteki isteklerin adımına dokunmaz) ve hangi istek olduğunu yazar."""
        iid = istek["id"]
        adim = {"id": iid, "sohbet": sohbet, "ad": istek_adi(istek), "ozet": istek["ozet_sha256"][:12],
                "anahtar": anahtar, "soket": istek["soket"], "bitis": istek_bitisi(istek), "gonderiliyor": False,
                "iletiler": []}
        with self.kilit:
            self.kod_bekleyen[iid] = adim
            coklu = sum(p["sohbet"] == sohbet for p in self.kod_bekleyen.values()) > 1
        metin = f"🔐 Kod bu istek için: {adim['ad']}\nÖzet kodu: {adim['ozet']}"
        if coklu:
            metin += ("\n\nBirden çok kod adımı açık. Kodu bu iletiye \"Yanıtla\" ile yazın ya da isteğin kendi tuş "
                      "takımından girin; düz yazılan kod hiçbirine iletilmez.")
        idler = self._gonder(sohbet, metin)
        with self.kilit:
            adim["iletiler"] = list(idler)

    def _acik_adimlar(self, sohbet) -> list[dict]:
        with self.kilit:
            simdi = time.time()
            for iid in [i for i, p in self.kod_bekleyen.items() if simdi >= p["bitis"]]:
                del self.kod_bekleyen[iid]
            return [p for p in self.kod_bekleyen.values() if p["sohbet"] == sohbet]

    @staticmethod
    def _yanitlanan_istek(msg: dict, adimlar: list[dict]) -> str | None:
        """Mesaj bir isteğin iletisine "Yanıtla" ile mi yazıldı? Botun kod iletisi ya da bellek'in düğmeli iletisi."""
        rt = msg.get("reply_to_message") or {}
        for p in adimlar:
            if rt.get("message_id") in p["iletiler"]:
                return p["id"]
        for satir in (rt.get("reply_markup") or {}).get("inline_keyboard") or []:
            for dugme in satir:
                ayrik = dugme_ayristir(re.sub(r"^[ay]~", "", str(dugme.get("callback_data") or "")))
                if ayrik:
                    return ayrik[0]
        return None

    def bellek_iletisi_mi(self, msg: dict) -> bool:
        return self._yanitlanan_istek(msg, []) is not None

    def acik_istekler(self) -> list[dict]:
        """Kuyrukta yanıt bekleyen istekler (düğmeleri bellek'in kendi iletisindedir)."""
        if not self.izinli(self.bot.chat):
            return []
        dizin = kuyruk_dizini()
        try:
            hepsi = [istek_oku(d, dizin) for d in dizin.glob("istek-*.json")]
        except OSError:
            return []
        return [v for v in hepsi if v and v["id"] not in self.kod_biten]

    # ------------------------------------------------------------------ süre denetimi
    def tik(self, simdi: float | None = None) -> None:
        """Süresi dolan kod adımlarını bitirir; özellik kapandıysa hepsini düşürür. Kuyruk taranmaz, duyuru yapılmaz
        (v2'de mesajı bellek kendisi gönderir)."""
        simdi = time.time() if simdi is None else simdi
        with self.kilit:
            if not self.kod_bekleyen:
                return
        acik = self._acik() and motor_ayari()[0]
        bildirim = []
        with self.kilit:
            for iid, p in list(self.kod_bekleyen.items()):
                if simdi >= p["bitis"]:
                    del self.kod_bekleyen[iid]
                    bildirim.append(p)
            if not acik:
                self.kod_bekleyen.clear()
        for p in bildirim:
            self._gonder(p["sohbet"], f"⌛ Kod adımının süresi doldu; karar verilmedi.\nİstek: {p['ad']}")

    # ------------------------------------------------------------------ düğmeler
    def geri_cagri(self, cq: dict) -> None:
        veri = cq.get("data") or ""
        if veri.split("|", 1)[0] == "uo":  # v1 (PIN'li) düğme: başka hiçbir şey yapılmaz
            self._cevapla(cq["id"], ESKI_SURUM_NOTU)
            return
        mesaj = cq.get("message") or {}
        sohbet = (mesaj.get("chat") or {}).get("id")
        if not self.izinli(sohbet):
            self._cevapla(cq["id"])  # izinli olmayan sohbet ya da kapalı özellik: sessizce yok sayılır
            return
        ayrik = dugme_ayristir(veri)
        if not ayrik:
            self._cevapla(cq["id"], "Bu onay düğmesi tanınmadı.")
            return
        iid, secim, anahtar = ayrik
        istek = istek_bul(iid)
        if not istek:
            with self.kilit:
                self._adimi_birak(iid)
            self._cevapla(cq["id"], "Bu istek artık açık değil.")
            return
        karar = "evet" if secim == "e" else "hayir"
        if istek["seviye"] in ("pin", "kod"):
            self._basis_ekle(cq["id"], sohbet, istek, karar, anahtar)
            return
        with self.kilit:
            mesgul = iid in self.isleniyor
            if not mesgul:
                self.isleniyor.add(iid)
        if mesgul:
            self._cevapla(cq["id"], "İşleniyor…")
            return
        self.bot._arka_planda(self._dugme_karari, cq["id"], sohbet, istek, karar, anahtar)

    # ------------------------------------------------------------------ PIN tuş takımı
    def _basis_ekle(self, cq_id, sohbet: int, istek: dict, karar: str, anahtar: str) -> None:
        """Basışı isteğin sırasına koyar. Sırayı tek iş parçacığı boşaltır: hızlı girilen rakamlar ne düşer ne yer
        değiştirir."""
        iid = istek["id"]
        with self.kilit:
            sira = self.basislar.setdefault(iid, deque())
            dolu = len(sira) >= TUS_SIRASI_AZAMI
            if not dolu:
                sira.append((cq_id, sohbet, karar, anahtar))
            baslat = not dolu and iid not in self.isleniyor
            if baslat:
                self.isleniyor.add(iid)
        if dolu:
            self._cevapla(cq_id, "Çok hızlı; bu basış sayılmadı.")
        elif baslat:
            self.bot._arka_planda(self._basislari_ilet, istek)

    def _basislari_ilet(self, istek: dict) -> None:
        iid, acan = istek["id"], None
        while True:
            with self.kilit:
                sira = self.basislar.get(iid)
                if not sira:
                    self.basislar.pop(iid, None)
                    self.isleniyor.discard(iid)
                    return
                cq_id, sohbet, karar, anahtar = sira.popleft()
            try:
                if karar == "evet" and anahtar == acan:  # ✅ Onayla'ya çift dokunuş ikinci tuş takımı açmasın
                    self._cevapla(cq_id, DUGME_NOTLARI["pin_istendi"])
                    continue
                yanit = karar_gonder(istek["soket"], {"surum": SURUM, "id": iid, "karar": karar, "anahtar": anahtar,
                                                      "sohbet": sohbet})
                sonuc = yanit["sonuc"]
                adim_ac = False
                with self.kilit:
                    if sonuc == "pin_istendi":
                        acan = anahtar
                        self.pin_bekleyen[sohbet] = (iid, istek_bitisi(istek))
                    elif sonuc == "kod_gonderildi" and karar == "evet":
                        # Kod adımı: yalnız bellekte; yazılı kod ve tuş takımı aynı adımı paylaşır.
                        acan, adim_ac = anahtar, True
                    elif sonuc == "kod_gonderildi":
                        self._adimi_birak(iid)
                        yanit = {"sonuc": "gecersiz"}
                    elif sonuc != "tus" and not (sonuc in ("yanlis_pin", "yanlis_kod") and yanit.get("kalan_deneme")):
                        self._adimi_birak(iid)
                        self._bitti(iid, yanit)
                self._cevapla(cq_id, dugme_notu(yanit))
                if adim_ac:
                    self._kod_adimi_ac(sohbet, istek, anahtar)
            except Exception as e:  # noqa: BLE001 — bir basışın hatası sırayı kilitlemesin
                self._gunluk("uzak onay: basış iletilemedi:", type(e).__name__)

    def _yazilan_pini_yakala(self, msg: dict, sohbet, metin: str) -> bool:
        """Tuş takımı açıkken sohbete yazılan PIN'i siler; asistana, günlüğe ve motora gitmez."""
        if not _PIN.fullmatch(metin.strip()):
            return False
        with self.kilit:
            p = self.pin_bekleyen.get(sohbet)
        if not p:
            return False
        if time.time() >= p[1] or not istek_bul(p[0]) or not self.izinli(sohbet):
            with self.kilit:
                self.pin_bekleyen.pop(sohbet, None)
            return False
        self._sil(sohbet, msg.get("message_id"))
        self._gonder(sohbet, "🔐 Yazdığınız rakamları sildim ve kimseye iletmedim. PIN'i mesaj olarak değil, yukarıdaki "
                             "tuş takımıyla girin.")
        return True

    def _dugme_karari(self, cq_id, sohbet: int, istek: dict, karar: str, anahtar: str) -> None:
        iid = istek["id"]
        try:
            yanit = karar_gonder(istek["soket"], {"surum": SURUM, "id": iid, "karar": karar, "anahtar": anahtar,
                                                  "sohbet": sohbet})
            sonuc = yanit.get("sonuc")
            kod_adimi = sonuc == "kod_gonderildi" and karar == "evet"
            with self.kilit:
                if not kod_adimi:
                    self._adimi_birak(iid)
            if kod_adimi:
                self._kod_adimi_ac(sohbet, istek, anahtar)
            self._cevapla(cq_id, DUGME_NOTLARI["gecersiz"] if sonuc == "kod_gonderildi" and not kod_adimi
                          else dugme_notu(yanit))
        finally:
            with self.kilit:
                self.isleniyor.discard(iid)

    # ------------------------------------------------------------------ kod mesajı
    def mesaj_yakala(self, msg: dict) -> bool:
        """Kod adımı bekleyen sohbetin mesajını yakalar. True: mesaj tüketildi, asistana GİTMEZ. Yalnız 4 rakamlık
        mesaj (boşluk kırpılarak) ve /iptal yakalanır; diğer mesajlar normal akar."""
        metin = msg.get("text")
        if not isinstance(metin, str):
            return False
        sohbet = (msg.get("chat") or {}).get("id")
        if self._yazilan_pini_yakala(msg, sohbet, metin):
            return True
        adimlar = self._acik_adimlar(sohbet)
        if not adimlar:
            return self._adimsiz_kodu_yakala(msg, sohbet, metin)
        if not self.izinli(sohbet):
            with self.kilit:
                for p in adimlar:
                    self.kod_bekleyen.pop(p["id"], None)
            return False
        temiz = metin.strip()
        hedef = self._yanitlanan_istek(msg, adimlar)
        if temiz.startswith("/") and temiz.split()[0].split("@", 1)[0].lower() in IPTAL_KOMUTLARI:
            birakilan = [p for p in adimlar if p["id"] == hedef] or adimlar
            with self.kilit:
                for p in birakilan:
                    self.kod_bekleyen.pop(p["id"], None)
            self._gonder(sohbet, "Kod adımı iptal edildi; karar verilmedi: " + "; ".join(p["ad"] for p in birakilan)
                         + ".\nİstek açıksa yeniden ✅ Onayla'ya basabilirsiniz.", yanitla=msg.get("message_id"))
            return True
        if not _KOD.fullmatch(temiz):
            return False  # kod olmayan mesajlar ve komutlar her zamanki gibi akar; kod adımı sürer
        self._sil(sohbet, msg.get("message_id"))  # kod sohbette kalmasın
        if hedef is None and len(adimlar) > 1:  # hangi isteğe ait olduğu belirsiz: tahmin edilmez, deneme hakkı yanmaz
            self._gonder(sohbet, "🔐 Birden çok istek kod bekliyor; kodu sildim ve hiçbirine iletmedim:\n"
                         + "\n".join(f"{i}. {p['ad']} (özet kodu {p['ozet']})" for i, p in enumerate(adimlar, 1))
                         + "\n\nKodu, ait olduğu isteğin iletisine \"Yanıtla\" ile yazın ya da o isteğin tuş takımından girin.")
            return True
        secilen = adimlar[0]["id"] if hedef is None else hedef
        adim = None
        with self.kilit:
            p = self.kod_bekleyen.get(secilen)
            mesgul = bool(p and p["gonderiliyor"])
            if p and not mesgul:
                p["gonderiliyor"] = True
                adim = dict(p)
        if mesgul:
            self._gonder(sohbet, f"Önceki kod hâlâ denetleniyor; bu mesaj silindi ve iletilmedi.\nİstek: {p['ad']}")
        elif not adim:
            self._gonder(sohbet, "Yanıtladığınız isteğin kod adımı açık değil; kod silindi ve iletilmedi.")
        else:
            self.bot._arka_planda(self._kod_karari, sohbet, adim, temiz)
        return True

    def _acik_kod_istegi_var(self) -> bool:
        """Kuyrukta yanıt bekleyen geçerli bir `kod` istek dosyası var mı?"""
        try:
            dosyalar = list(kuyruk_dizini().glob("istek-*.json"))
        except OSError:
            return False
        dizin = kuyruk_dizini()
        return any((v := istek_oku(d, dizin)) and v["seviye"] == "kod" and v["id"] not in self.kod_biten
                   for d in dosyalar)

    def _adimsiz_kodu_yakala(self, msg: dict, sohbet, metin: str) -> bool:
        """Kod adımı bellekte yokken (bot yeniden başladı, adım düştü) açık bir `kod` isteği varken yazılan 4 rakam canlı
        kod olabilir: asistana GİTMEZ; silinir ve iletilmez. Açık kod isteği yoksa mesaj her zamanki gibi akar."""
        if not _KOD.fullmatch(metin.strip()) or not self.izinli(sohbet) or not self._acik_kod_istegi_var():
            return False
        self._sil(sohbet, msg.get("message_id"))
        self._gonder(sohbet, "🔐 Yazdığınız 4 rakamı sildim; kimseye iletilmedi: bu bot sürecinde kod adımı açık değil (bot "
                             "yeniden başlamış olabilir). Kodu iletmek için ✅ Onayla'ya yeniden basın ya da isteği "
                             "bilgisayardan onaylayın.", yanitla=msg.get("message_id"))
        return True

    def _kod_karari(self, sohbet: int, adim: dict, kod: str) -> None:
        yanit = karar_gonder(adim["soket"], {"surum": SURUM, "id": adim["id"], "karar": "kod",
                                             "anahtar": adim["anahtar"], "kod": kod, "sohbet": sohbet})
        sonuc = yanit.get("sonuc")
        kalan = yanit.get("kalan_deneme")
        surer = sonuc == "kod_gonderildi" or (sonuc == "yanlis_kod" and _tam_sayi(kalan) and kalan > 0)
        with self.kilit:
            p = self.kod_bekleyen.get(adim["id"])
            if p is not None and p["anahtar"] == adim["anahtar"]:
                p["gonderiliyor"] = False
            if not surer:
                self._adimi_birak(adim["id"])
                self._bitti(adim["id"], yanit)
        if sonuc == "yanlis_kod":
            metin = (f"❌ Kod yanlış. Kalan deneme: {kalan}. Aynı 4 haneyi yeniden yazın ya da /iptal." if surer
                     else "❌ Kod yanlış ve deneme hakkı kalmadı; karar verilmedi.")
        else:
            metin = KOD_NOTLARI.get(sonuc, KOD_NOTLARI["gecersiz"])
        self._gonder(sohbet, f"{metin}\nİstek: {adim['ad']}")
