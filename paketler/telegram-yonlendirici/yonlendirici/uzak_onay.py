"""Uzak onay (protokol v2): bellek'in onay isteklerini Telegram'dan düğmeyle ya da düğme + PIN tuş takımıyla yanıtlamak.

Özellik bellek tarafında (0.91.0+), kullanıcının kendi terminalinde `bellek uzak-onay kur` ile açılır. v2'de
duyuruyu bot YAPMAZ: bellek Telegram mesajını kendisi gönderir ve onayı taşıyan sır (anahtar) yalnız düğmenin
callback_data'sında durur ("uo2|<id>|e|<anahtar>" / "uo2|<id>|h|<anahtar>"). Bot yalnız şunu yapar:

1. Motor ayarını (root'a ait /etc/bellek-uzak-onay.json; testte BELLEK_UZAK_ONAY_AYAR) okur. Yalnız `surum` (2),
   `etkin` (bool) ve `sohbetler` (tam sayı sohbet kimlikleri) anahtarlarına bakar; `token` alanını yok sayar. Dosya
   yoksa, okunamıyorsa, surum 2 değilse ya da `etkin` true değilse özellik kapalıdır ve bot hiçbir şey yapmaz.
2. "uo2|" düğmesine basılınca, sohbet hem botun eşleşmiş sohbeti hem motorun `sohbetler` listesindeyse, kuyruktaki
   (hesabın ev dizininde ~/.local/state/bellek/uzak-onay/; testte BELLEK_UZAK_ONAY_DIZIN) istek-<id>.json dosyasını
   doğrular ve kararı anahtarla birlikte isteğin Unix soketine iletir; sonucu düğme yanıtında kısaca gösterir.
3. Motor `kod_gonderildi` derse (tam yetkili istek), bot o sohbet için bekleyen kod adımını YALNIZ BELLEKTE tutar.
   Bu adım sürerken sohbette yalnız 4 rakamdan oluşan mesaj koddur: asistana gitmez, günlüğe yazılmaz, Telegram'dan
   silinir ve sokete iletilir. /iptal adımı bırakır; diğer mesajlar her zamanki gibi akar; isteğin bitişi geçince
   adım düşer.
4. bellek 0.93.0+ (S-144) geri alınamaz işlerde `pin` seviyesini kullanır: Onayla'dan sonra motor (`pin_istendi`)
   sohbete satır içi bir tuş takımı gönderir. Tuşlar da "uo2|<id>|e|<anahtar>" düğmesidir (her tuşun anahtarı isteğe
   özel ve rastgele); bot onlara ayrı davranmaz, yalnız aynı isteğin basışlarını SIRAYLA sokete iletir (hızlı
   basışlar düşmesin ve sıraları karışmasın). Düğme yanıtında yalnız girilen hane sayısı (●●●) görünür, rakamlar
   hiçbir yerde gösterilmez ya da yazılmaz. PIN'i motorun root yardımcısı doğrular; yanlış PIN'de kalan deneme
   gösterilir. 4 haneli kod adımı (3. madde) bellek 0.91–0.92 ile uyum için kalır.
5. Eski "uo|" (v1, PIN'li) düğmesine yalnız "bellek'i güncelleyin" notuyla yanıt verilir.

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
import threading
import time
from pathlib import Path

SURUM = 2
_ISTEK_ADI = re.compile(r"istek-([0-9a-f]{32})\.json")
_KIMLIK = re.compile(r"[0-9a-f]{32}")
_OZET = re.compile(r"[0-9a-f]{64}")
_ANAHTAR = re.compile(r"[A-Za-z0-9_-]{22}")  # secrets.token_urlsafe(16)
_KOD = re.compile(r"[0-9]{4}")
SEVIYELER = {"dugme", "kod", "pin"}  # kod: bellek 0.91–0.92; pin: bellek 0.93.0+
ISTEK_AZAMI_BAYT = 64 * 1024
SOKET_ZAMAN_ASIMI = 10.0
TARAMA_ARALIK_SN = 3.0  # bekleyen kod adımlarının süresini denetleme aralığı
SONUCLAR = {"onaylandi", "reddedildi", "kod_gonderildi", "yanlis_kod", "suresi_doldu", "kilitli", "gecersiz",
            "kapandi", "pin_istendi", "tus", "yanlis_pin"}
PIN_AZAMI_HANE = 12  # motor en çok 12 hane biriktirir; yanıttaki hane sayısı bundan büyükse gösterilmez
SIRA_AZAMI = 32  # aynı isteğin işlenmeyi bekleyen en çok basışı; fazlası "İşleniyor…" ile düşer
IPTAL_KOMUTLARI = {"/iptal", "/vazgec", "/vazgeç"}
ESKI_SURUM_NOTU = "Bu onay eski sürümden; bellek'i güncelleyin."

MOTOR_AYAR_YOLU = "/etc/bellek-uzak-onay.json"  # bellek 0.89.0+ (S-141): root'a ait, sabit yol; eski ~/.config yok sayılır

# Düğme sonucunun düğme yanıtındaki (answerCallbackQuery) kısa metni.
DUGME_NOTLARI = {
    "onaylandi": "✅ Onaylandı.",
    "reddedildi": "❌ Reddedildi.",
    "kod_gonderildi": "🔐 Kod gönderildi; aynı 4 haneyi bu sohbete yazın.",
    "pin_istendi": "🔐 PIN tuş takımı gönderildi; rakamlara basın, sonra ✅ Tamam. PIN'i mesaj olarak yazmayın.",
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
    """Motorun ayarı. Bot yalnız hangi sohbetlerin karar verebileceğini buradan öğrenir; anahtar ve kod denetimini
    motor kendisi yapar."""
    return Path(os.environ.get("BELLEK_UZAK_ONAY_AYAR") or MOTOR_AYAR_YOLU)


def kuyruk_dizini() -> Path:
    return Path(os.environ.get("BELLEK_UZAK_ONAY_DIZIN") or _ev() / ".local" / "state" / "bellek" / "uzak-onay")


def _tam_sayi(x) -> bool:
    return isinstance(x, int) and not isinstance(x, bool)


def _zaman(x) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def motor_ayari() -> tuple[bool, frozenset[int]]:
    """(etkin, sohbetler). Okunamayan, bozuk, surum 2 olmayan (v1 PIN'li ayar dahil) ya da `etkin` true olmayan
    ayar: kapalı. `token` alanı okunmaz."""
    try:
        veri = json.loads(ayar_yolu().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False, frozenset()
    if not isinstance(veri, dict) or not _tam_sayi(veri.get("surum")) or veri.get("surum") != SURUM:
        return False, frozenset()
    if veri.get("etkin") is not True:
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
    kd = yanit.get("kalan_deneme")
    if _tam_sayi(kd) and kd >= 0:
        sonuc["kalan_deneme"] = kd
    hane = yanit.get("hane")
    if _tam_sayi(hane) and 0 <= hane <= PIN_AZAMI_HANE:
        sonuc["hane"] = hane
    return sonuc


def dugme_notu(yanit: dict) -> str:
    """Motor yanıtının düğme yanıtındaki kısa metni. Tuş basışında yalnız hane sayısı gösterilir, rakam asla."""
    sonuc = yanit.get("sonuc")
    if sonuc == "tus":
        hane = yanit.get("hane")
        if not _tam_sayi(hane):
            return "🔐 Tuş alındı."
        return f"🔐 {'●' * hane} ({hane} hane)" if hane else "🔐 PIN boş."
    if sonuc == "yanlis_pin":
        kd = yanit.get("kalan_deneme")
        if _tam_sayi(kd) and kd <= 0:
            return "❌ Yanlış PIN; deneme hakkı bitti, istek reddedildi."
        return f"❌ Yanlış PIN. Kalan deneme: {kd}." if _tam_sayi(kd) else "❌ Yanlış PIN."
    if sonuc == "kod_gonderildi":  # kod adımı yalnız Onayla'dan sonra açılır; ötesi geçersiz sayılır
        return DUGME_NOTLARI["gecersiz"]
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
        # sohbet → {"id", "anahtar", "soket", "bitis", "gonderiliyor"}; sohbet başına tek kod adımı
        self.kod_bekleyen: dict[int, dict] = {}
        # istek kimliği → işlenmeyi bekleyen basışlar. Aynı isteğin basışları (PIN tuşları dahil) tek iş parçacığında
        # sırayla sokete gider: hızlı basış düşmez, rakamların sırası karışmaz.
        self.isleniyor: dict[str, list] = {}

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

    def _gonder(self, sohbet: int, metin: str, yanitla=None) -> None:
        from .telegram import TelegramHata
        try:
            self.tg.gonder(sohbet, metin, yanitla=yanitla)
        except TelegramHata as e:
            self._gunluk("uzak onay: mesaj gönderilemedi:", e)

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
        for sohbet in [s for s, p in self.kod_bekleyen.items() if p["id"] == iid]:
            del self.kod_bekleyen[sohbet]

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
            for sohbet, p in list(self.kod_bekleyen.items()):
                if simdi >= p["bitis"]:
                    del self.kod_bekleyen[sohbet]
                    bildirim.append(sohbet)
            if not acik:
                self.kod_bekleyen.clear()
        for sohbet in bildirim:
            self._gonder(sohbet, "⌛ Kod adımının süresi doldu; karar verilmedi.")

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
        is_ = (cq["id"], sohbet, istek, "evet" if secim == "e" else "hayir", anahtar)
        with self.kilit:
            sira = self.isleniyor.get(iid)
            if sira is None:
                self.isleniyor[iid] = []
            elif len(sira) < SIRA_AZAMI:
                sira.append(is_)
                return  # önceki basış bitince aynı iş parçacığı bunu da iletir
        if sira is not None:
            self._cevapla(cq["id"], "İşleniyor…")
            return
        self.bot._arka_planda(self._sirayi_isle, iid, is_)

    def _sirayi_isle(self, iid: str, is_: tuple) -> None:
        """Bu isteğin basışlarını geliş sırasıyla tek tek iletir; sıra boşalınca kaydı siler."""
        try:
            while True:
                try:
                    self._dugme_karari(*is_)
                except Exception as e:  # noqa: BLE001 — bir basışın hatası sıradakileri kilitlemesin
                    self._gunluk("uzak onay: düğme işlenemedi:", type(e).__name__)
                    try:
                        self._cevapla(is_[0], DUGME_NOTLARI["gecersiz"])
                    except Exception:  # noqa: BLE001
                        pass
                with self.kilit:
                    sira = self.isleniyor.get(iid)
                    if not sira:
                        self.isleniyor.pop(iid, None)
                        return
                    is_ = sira.pop(0)
        except BaseException:
            with self.kilit:
                self.isleniyor.pop(iid, None)
            raise

    def _dugme_karari(self, cq_id, sohbet: int, istek: dict, karar: str, anahtar: str) -> None:
        iid = istek["id"]
        yanit = karar_gonder(istek["soket"], {"surum": SURUM, "id": iid, "karar": karar, "anahtar": anahtar,
                                              "sohbet": sohbet})
        sonuc = yanit.get("sonuc")
        kod_adimi = sonuc == "kod_gonderildi" and karar == "evet"
        with self.kilit:
            if kod_adimi:
                # Kod adımı: yalnız bellekte; sohbet başına tek adım (yeni Onayla eskisinin yerini alır).
                self.kod_bekleyen[sohbet] = {"id": iid, "anahtar": anahtar, "soket": istek["soket"],
                                             "bitis": istek_bitisi(istek), "gonderiliyor": False}
            elif sonuc not in ("tus", "pin_istendi"):
                self._adimi_birak(iid)
        self._cevapla(cq_id, DUGME_NOTLARI["kod_gonderildi"] if kod_adimi else dugme_notu(yanit))

    # ------------------------------------------------------------------ kod mesajı
    def mesaj_yakala(self, msg: dict) -> bool:
        """Kod adımı bekleyen sohbetin mesajını yakalar. True: mesaj tüketildi, asistana GİTMEZ. Yalnız 4 rakamlık
        mesaj (boşluk kırpılarak) ve /iptal yakalanır; diğer mesajlar normal akar."""
        metin = msg.get("text")
        if not isinstance(metin, str):
            return False
        sohbet = (msg.get("chat") or {}).get("id")
        with self.kilit:
            p = self.kod_bekleyen.get(sohbet)
            if not p:
                return False
            if time.time() >= p["bitis"]:
                del self.kod_bekleyen[sohbet]
                return False
        if not self.izinli(sohbet):
            with self.kilit:
                self.kod_bekleyen.pop(sohbet, None)
            return False
        temiz = metin.strip()
        if temiz.startswith("/") and temiz.split()[0].split("@", 1)[0].lower() in IPTAL_KOMUTLARI:
            with self.kilit:
                self.kod_bekleyen.pop(sohbet, None)
            self._gonder(sohbet, "Kod adımı iptal edildi; karar verilmedi. İstek açıksa yeniden ✅ Onayla'ya "
                                 "basabilirsiniz.", yanitla=msg.get("message_id"))
            return True
        if not _KOD.fullmatch(temiz):
            return False  # kod olmayan mesajlar ve komutlar her zamanki gibi akar; kod adımı sürer
        self._sil(sohbet, msg.get("message_id"))  # kod sohbette kalmasın
        adim = None
        with self.kilit:
            p = self.kod_bekleyen.get(sohbet)
            mesgul = bool(p and p["gonderiliyor"])
            if p and not mesgul:
                p["gonderiliyor"] = True
                adim = dict(p)
        if mesgul:
            self._gonder(sohbet, "Önceki kod hâlâ denetleniyor; bu mesaj silindi ve iletilmedi.")
        elif not adim:
            self._gonder(sohbet, "Bu istek artık açık değil; kod iletilmedi.")
        else:
            self.bot._arka_planda(self._kod_karari, sohbet, adim, temiz)
        return True

    def _kod_karari(self, sohbet: int, adim: dict, kod: str) -> None:
        yanit = karar_gonder(adim["soket"], {"surum": SURUM, "id": adim["id"], "karar": "kod",
                                             "anahtar": adim["anahtar"], "kod": kod, "sohbet": sohbet})
        sonuc = yanit.get("sonuc")
        kalan = yanit.get("kalan_deneme")
        surer = sonuc == "kod_gonderildi" or (sonuc == "yanlis_kod" and _tam_sayi(kalan) and kalan > 0)
        with self.kilit:
            p = self.kod_bekleyen.get(sohbet)
            if p is not None and p["id"] == adim["id"] and p["anahtar"] == adim["anahtar"]:
                p["gonderiliyor"] = False
            if not surer:
                self._adimi_birak(adim["id"])
        if sonuc == "yanlis_kod":
            metin = (f"❌ Kod yanlış. Kalan deneme: {kalan}. Aynı 4 haneyi yeniden yazın ya da /iptal." if surer
                     else "❌ Kod yanlış ve deneme hakkı kalmadı; karar verilmedi.")
        else:
            metin = KOD_NOTLARI.get(sonuc, KOD_NOTLARI["gecersiz"])
        self._gonder(sohbet, metin)
