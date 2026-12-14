"""Uzak onay (protokol v1): bellek'in masaüstü onay penceresini Telegram'dan iki adımda (düğme + PIN) yanıtlamak.

Özellik bellek tarafında, kullanıcının kendi terminalinde `bellek uzak-onay kur` ile açılır. Bot yalnız şunu yapar:

1. Motor ayarını (bellek 0.89.0+: root'a ait /etc/bellek-uzak-onay.json; testte BELLEK_UZAK_ONAY_AYAR) okur. Yalnız
   `etkin` (bool) ve `sohbetler` (tam sayı sohbet kimlikleri) anahtarlarına bakar. Dosya yoksa, okunamıyorsa ya da
   `etkin` true değilse özellik kapalıdır ve bot hiçbir şey yapmaz.
2. Kuyruk dizinindeki (motorla aynı: hesabın ev dizininde ~/.local/state/bellek/uzak-onay/; testte
   BELLEK_UZAK_ONAY_DIZIN)
   `istek-<32 hex>.json` dosyalarını tarar; her yeni isteği hem motorun `sohbetler` listesinde hem botun eşleşmiş
   sohbeti olan sohbetlere ✅ Onayla / ❌ Reddet düğmeleriyle bir kez duyurur.
3. Reddet hemen `hayir` gönderir. Onayla yalnız ilk adımdır: sohbetten PIN istenir; PIN mesajı asistana gitmez,
   günlüğe yazılmaz, okununca Telegram'dan silinir ve `evet` + PIN isteğin Unix soketine gönderilir. PIN'i bellek
   doğrular; bot PIN'i bilmez, saklamaz.
4. İstek dosyası kaybolursa (masaüstünden karar verildi ya da süre doldu) duyuru düzenlenir.

İstekler hiçbir koşulda kendiliğinden onaylanmaz; botun tam yetki kipi de bu akışa dokunmaz.
"""

from __future__ import annotations

import collections
import json
import math
import os
import re
import secrets
import socket
import stat
import threading
import time
from pathlib import Path

SURUM = 1
_ISTEK_ADI = re.compile(r"istek-([0-9a-f]{32})\.json")
_OZET = re.compile(r"[0-9a-f]{64}")
_KONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f​-‏‪-‮⁦-⁩]")
ISTEK_AZAMI_BAYT = 64 * 1024
SOKET_ZAMAN_ASIMI = 10.0
PIN_OMUR_SN = 120.0  # PIN adımının kendi süresi; isteğin bitişini hiçbir zaman aşmaz
PIN_SONRASI_SN = 600.0  # süresi dolan PIN adımından sonra PIN'e benzeyen mesaj yine yutulur (asistana sızmasın)
PIN_AZAMI = 64
GORULEN_SINIRI = 512
TARAMA_ARALIK_SN = 3.0
SONUCLAR = {"onaylandi", "reddedildi", "yanlis_pin", "suresi_doldu", "kilitli", "gecersiz", "kapandi"}
KAPANDI_NOTU = "⏹ Ekrandan ya da süre dolduğu için kapandı."
IPTAL_SOZLERI = {"/iptal", "iptal", "/vazgec", "vazgeç", "vazgec"}


MOTOR_AYAR_YOLU = "/etc/bellek-uzak-onay.json"  # bellek 0.89.0+ (S-141): root'a ait, sabit yol; eski ~/.config yok sayılır


def _ev() -> Path:
    """Motorla aynı ev dizini (parola veritabanı); HOME/XDG değişkenleri kuyruğu taşımasın."""
    try:
        import pwd
        return Path(pwd.getpwuid(os.getuid()).pw_dir)
    except (ImportError, KeyError, AttributeError):
        return Path.home()


def ayar_yolu() -> Path:
    """Motorun ayarı. Bot yalnız kimlere duyuracağını buradan öğrenir; PIN ve sohbet denetimini motor kendisi yapar."""
    return Path(os.environ.get("BELLEK_UZAK_ONAY_AYAR") or MOTOR_AYAR_YOLU)


def kuyruk_dizini() -> Path:
    return Path(os.environ.get("BELLEK_UZAK_ONAY_DIZIN") or _ev() / ".local" / "state" / "bellek" / "uzak-onay")


def _tam_sayi(x) -> bool:
    return isinstance(x, int) and not isinstance(x, bool)


def motor_ayari() -> tuple[bool, frozenset[int]]:
    """(etkin, sohbetler). Okunamayan, bozuk ya da `etkin` true olmayan ayar: kapalı."""
    try:
        veri = json.loads(ayar_yolu().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False, frozenset()
    if not isinstance(veri, dict) or veri.get("etkin") is not True:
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


def istek_oku(yol: Path, dizin: Path, simdi: float | None = None) -> dict | None:
    """Tek istek dosyasını doğrular; geçersizse None. Bağlantı (symlink), yabancı sahipli ya da çok büyük dosya,
    ad/kimlik uyuşmazlığı, surum != 1, bozuk JSON, süresi geçmiş istek ve kuyruk dışını gösteren soket reddedilir."""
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
    if not isinstance(v.get("ozet_sha256"), str) or not _OZET.fullmatch(v["ozet_sha256"]):
        return None
    bt = v.get("bitis_ts")
    if not isinstance(bt, (int, float)) or isinstance(bt, bool) or not math.isfinite(bt):
        return None
    if bt <= (time.time() if simdi is None else simdi):
        return None
    if not _soket_kuyrukta_mi(v.get("soket"), dizin):
        return None
    for alan in ("baslik", "metin"):
        if v.get(alan) is not None and not isinstance(v.get(alan), str):
            return None
    if v.get("baglam") is not None and not isinstance(v.get("baglam"), dict):
        return None
    return v


def istekleri_tara(dizin: Path | None = None, simdi: float | None = None) -> dict[str, dict]:
    dizin = kuyruk_dizini() if dizin is None else dizin
    try:
        adlar = os.listdir(dizin)
    except OSError:
        return {}
    istekler = {}
    for ad in sorted(adlar):
        if not _ISTEK_ADI.fullmatch(ad):
            continue
        v = istek_oku(dizin / ad, dizin, simdi)
        if v:
            istekler[v["id"]] = v
    return istekler


def karar_gonder(soket_yolu: str, mesaj: dict, zaman_asimi: float = SOKET_ZAMAN_ASIMI) -> dict:
    """Kararı isteğin soketine tek JSON satırı olarak yazar, tek satır yanıt okur. Bağlanamama, zaman aşımı ya da
    bozuk yanıt: {"sonuc": "kapandi"}. Mesaj (PIN içerebilir) hiçbir hata iletisine girmez."""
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
    return sonuc


def _temiz(s, boy: int) -> str:
    s = _KONTROL.sub("", str(s if s is not None else "")).replace("\r", "")
    s = re.sub(r"\n{3,}", "\n\n", s).strip()
    return s if len(s) <= boy else s[: boy - 1].rstrip() + "…"


def _saat(ts: float) -> str:
    return time.strftime("%H:%M", time.localtime(ts))


def duyuru_metni(istek: dict, simdi: float | None = None) -> str:
    simdi = time.time() if simdi is None else simdi
    satirlar = ["🔐 bellek onay istiyor (uzak onay)", "", _temiz(istek.get("baslik") or "Onay isteği", 200)]
    metin = _temiz(istek.get("metin"), 1500)
    if metin:
        satirlar += ["", metin]
    baglam = istek.get("baglam") or {}
    if isinstance(baglam, dict) and baglam:
        satirlar.append("")
        for i, (k, v) in enumerate(baglam.items()):
            if i >= 10:
                satirlar.append(f"• … (+{len(baglam) - 10} alan)")
                break
            deger = v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)
            satirlar.append(f"• {_temiz(k, 40)}: {_temiz(deger, 200)}")
    kalan = max(0, int((float(istek["bitis_ts"]) - simdi + 59) // 60))
    satirlar += ["", f"Son geçerlilik: {_saat(float(istek['bitis_ts']))} (yaklaşık {kalan} dk)",
                 f"Özet kodu: {istek['ozet_sha256'][:12]} (masaüstündeki pencereyle aynı olmalı)",
                 "", "Onay iki adımlıdır: ✅ Onayla'dan sonra PIN'inizi yazarsınız. Reddet hemen uygulanır."]
    return "\n".join(satirlar)


def _pine_benzer(metin: str) -> bool:
    m = metin.strip()
    return bool(m) and len(m) <= PIN_AZAMI and not any(c.isspace() for c in m)


class UzakOnay:
    """Bot içindeki uzak onay durumu. Yalnız bellekte tutulur (PIN hiçbir zaman diske ya da günlüğe yazılmaz)."""

    def __init__(self, bot):
        self.bot = bot
        self.kilit = threading.RLock()
        self.duyurulan: dict[str, dict] = {}  # istek id → {"istek", "anahtar", "mesajlar": {sohbet: mid}, "metin"}
        self.anahtarlar: dict[str, str] = {}  # kısa düğme anahtarı → istek id
        self.gorulen: collections.OrderedDict[str, None] = collections.OrderedDict()
        self.pin_bekleyen: dict[int, dict] = {}  # sohbet → {"id", "bitis", "mid"}
        self.pin_suresi_dolan: dict[int, float] = {}  # sohbet → yutma penceresinin sonu
        self.karar_surenler: set[str] = set()

    # ------------------------------------------------------------------ yardımcılar
    @property
    def tg(self):
        return self.bot.tg

    def _acik(self) -> bool:
        return self.bot.ayar.get("uzak_onay", True) is not False

    def hedef_sohbetler(self) -> frozenset[int]:
        """Motorun izin verdiği ve botun dinlediği sohbetlerin kesişimi; özellik kapalıysa boş."""
        if not self._acik():
            return frozenset()
        etkin, sohbetler = motor_ayari()
        if not etkin:
            return frozenset()
        chat = self.bot.chat
        return frozenset(s for s in sohbetler if _tam_sayi(chat) and s == chat)

    def _gunluk(self, *a) -> None:
        from .bot import gunluk  # döngüsel içe aktarma yok: bot bu modülü içe aktarır
        gunluk(*a)

    def _gonder(self, sohbet: int, metin: str, yanitla=None, dugmeler=None) -> int | None:
        from .telegram import TelegramHata
        try:
            idler = self.tg.gonder(sohbet, metin, yanitla=yanitla, dugmeler=dugmeler)
        except TelegramHata as e:
            self._gunluk("uzak onay: mesaj gönderilemedi:", e)
            return None
        return idler[-1] if idler else None

    def _duzenle(self, sohbet: int, mid, metin: str) -> None:
        from .telegram import TelegramHata
        if not mid:
            return
        try:
            self.tg.duzenle(sohbet, mid, metin)  # düğmeler kalkar
        except TelegramHata as e:
            self._gunluk("uzak onay: mesaj düzenlenemedi:", e)

    def _sil(self, sohbet: int, mid) -> None:
        from .telegram import TelegramHata
        try:
            if hasattr(self.tg, "mesaj_sil"):
                self.tg.mesaj_sil(sohbet, mid)
            else:
                self.tg.cagir("deleteMessage", chat_id=sohbet, message_id=mid)
        except TelegramHata as e:
            self._gunluk("uzak onay: PIN mesajı silinemedi:", e)

    def _cevapla(self, cq_id, metin: str | None = None) -> None:
        self.bot._cevapla(cq_id, metin)

    def _gordu(self, iid: str) -> None:
        self.gorulen[iid] = None
        self.gorulen.move_to_end(iid)
        while len(self.gorulen) > GORULEN_SINIRI:
            self.gorulen.popitem(last=False)

    def _birak(self, iid: str) -> dict | None:
        """İsteğin Telegram durumunu düşürür (kilit altında çağrılır); düşen kaydı döner."""
        kayit = self.duyurulan.pop(iid, None)
        if kayit:
            self.anahtarlar.pop(kayit["anahtar"], None)
        for sohbet in [s for s, p in self.pin_bekleyen.items() if p["id"] == iid]:
            del self.pin_bekleyen[sohbet]
        return kayit

    def _kapat(self, kayit: dict, not_: str) -> None:
        for sohbet, mid in kayit["mesajlar"].items():
            self._duzenle(sohbet, mid, kayit["metin"] + "\n\n" + not_)

    # ------------------------------------------------------------------ tarama
    def tik(self, simdi: float | None = None) -> None:
        """Kuyruğu tarar: yeni istekleri duyurur, kaybolanları kapatır, süresi dolan PIN adımlarını bitirir."""
        simdi = time.time() if simdi is None else simdi
        hedef = self.hedef_sohbetler()
        bildirim: list[tuple[int, str, int | None]] = []
        kapanacak: list[tuple[dict, str]] = []
        with self.kilit:
            for sohbet, p in list(self.pin_bekleyen.items()):
                if simdi >= p["bitis"]:
                    del self.pin_bekleyen[sohbet]
                    self.pin_suresi_dolan[sohbet] = simdi + PIN_SONRASI_SN
                    if p["id"] in self.duyurulan:
                        bildirim.append((sohbet, "⌛ PIN adımının süresi doldu; karar verilmedi. "
                                                 "İstek hâlâ açıksa yeniden ✅ Onayla'ya basın.", p.get("mid")))
            for sohbet in [s for s, t in self.pin_suresi_dolan.items() if simdi >= t]:
                del self.pin_suresi_dolan[sohbet]
        if not hedef:
            with self.kilit:
                for iid in list(self.duyurulan):
                    if iid not in self.karar_surenler:
                        kapanacak.append((self._birak(iid), "⏹ Uzak onay kapatıldı; karar masaüstünde verilir."))
                self.pin_bekleyen.clear()
            for sohbet, metin, mid in bildirim:
                self._gonder(sohbet, metin, yanitla=mid)
            for kayit, not_ in kapanacak:
                self._kapat(kayit, not_)
            return
        istekler = istekleri_tara(simdi=simdi)
        yeniler = []
        with self.kilit:
            for iid in list(self.duyurulan):
                if iid not in istekler and iid not in self.karar_surenler:
                    kapanacak.append((self._birak(iid), KAPANDI_NOTU))
            for iid, istek in istekler.items():
                if iid in self.gorulen:
                    continue
                self._gordu(iid)
                yeniler.append(istek)
        for sohbet, metin, mid in bildirim:
            self._gonder(sohbet, metin, yanitla=mid)
        for kayit, not_ in kapanacak:
            self._kapat(kayit, not_)
        for istek in yeniler:
            self._duyur(istek, hedef, simdi)

    def _duyur(self, istek: dict, hedef: frozenset[int], simdi: float) -> None:
        metin = duyuru_metni(istek, simdi)
        with self.kilit:
            anahtar = secrets.token_hex(4)
            while anahtar in self.anahtarlar:
                anahtar = secrets.token_hex(4)
            kayit = {"istek": istek, "anahtar": anahtar, "mesajlar": {}, "metin": metin}
            self.duyurulan[istek["id"]] = kayit
            self.anahtarlar[anahtar] = istek["id"]
        dugmeler = [[{"text": "✅ Onayla", "callback_data": f"uo|{anahtar}|e"},
                     {"text": "❌ Reddet", "callback_data": f"uo|{anahtar}|h"}]]
        for sohbet in sorted(hedef):
            mid = self._gonder(sohbet, metin, dugmeler=dugmeler)
            if mid:
                with self.kilit:
                    kayit["mesajlar"][sohbet] = mid

    # ------------------------------------------------------------------ düğmeler
    def geri_cagri(self, cq: dict) -> None:
        veri = cq.get("data") or ""
        _, anahtar, secim = (veri.split("|") + ["", ""])[:3]
        mesaj = cq.get("message") or {}
        sohbet = (mesaj.get("chat") or {}).get("id")
        if sohbet not in self.hedef_sohbetler():
            self._cevapla(cq["id"])  # izinli olmayan sohbet: sessizce yok sayılır
            return
        with self.kilit:
            iid = self.anahtarlar.get(anahtar)
            kayit = self.duyurulan.get(iid) if iid else None
            if (not kayit or secim not in ("e", "h") or kayit["mesajlar"].get(sohbet) != mesaj.get("message_id")
                    or iid in self.karar_surenler):
                kayit = None
            elif float(kayit["istek"]["bitis_ts"]) <= time.time():
                kayit = None
        if not kayit:
            self._cevapla(cq["id"], "Bu istek artık geçerli değil.")
            return
        if secim == "h":
            with self.kilit:
                for s in [s for s, p in self.pin_bekleyen.items() if p["id"] == iid]:
                    del self.pin_bekleyen[s]
                self.karar_surenler.add(iid)
            self._cevapla(cq["id"], "Reddediliyor…")
            self.bot._arka_planda(self._karar_ver, sohbet, iid, "hayir", None)
            return
        bitis = min(time.time() + PIN_OMUR_SN, float(kayit["istek"]["bitis_ts"]))
        mid = self._gonder(sohbet, "🔑 İkinci adım: PIN'inizi yazın. Mesajınız okununca silinir.\n"
                                   f"PIN {_saat(bitis)}'e kadar beklenir; vazgeçmek için /iptal yazın.",
                           yanitla=mesaj.get("message_id"))
        with self.kilit:
            self.pin_bekleyen[sohbet] = {"id": iid, "bitis": bitis, "mid": mid}  # sohbet başına tek PIN adımı
            self.pin_suresi_dolan.pop(sohbet, None)
        self._cevapla(cq["id"], "PIN bekleniyor")

    # ------------------------------------------------------------------ PIN mesajı
    def mesaj_yakala(self, msg: dict) -> bool:
        """PIN adımı bekleyen sohbetin metin mesajını yakalar. True: mesaj tüketildi, asistana GİTMEZ."""
        metin = msg.get("text")
        if not isinstance(metin, str):
            return False
        sohbet = (msg.get("chat") or {}).get("id")
        simdi = time.time()
        with self.kilit:
            p = self.pin_bekleyen.get(sohbet)
            if p and simdi >= p["bitis"]:
                del self.pin_bekleyen[sohbet]
                self.pin_suresi_dolan[sohbet] = simdi + PIN_SONRASI_SN
                p = None
            if not p:
                son = self.pin_suresi_dolan.get(sohbet)
                if son and simdi < son and _pine_benzer(metin) and not metin.strip().startswith("/"):
                    # Süresi dolmuş PIN adımından hemen sonra gelen PIN'e benzer mesaj asistana sızmasın.
                    del self.pin_suresi_dolan[sohbet]
                    yut = True
                else:
                    return False
            else:
                yut = False
        if yut:
            self._sil(sohbet, msg.get("message_id"))
            self._gonder(sohbet, "⌛ PIN adımının süresi dolmuştu; mesajınız silindi ve hiçbir yere iletilmedi. "
                                 "İstek hâlâ açıksa yeniden ✅ Onayla'ya basın.")
            return True
        temiz = metin.strip()
        if temiz.lower() in IPTAL_SOZLERI:
            with self.kilit:
                self.pin_bekleyen.pop(sohbet, None)
            self._gonder(sohbet, "PIN adımı iptal edildi; karar verilmedi. İstek açık kaldı.",
                         yanitla=msg.get("message_id"))
            return True
        if temiz.startswith("/"):
            return False  # komutlar her zamanki gibi çalışır; PIN adımı sürer
        self._sil(sohbet, msg.get("message_id"))  # PIN sohbette kalmasın
        if not temiz or len(temiz) > PIN_AZAMI or "\n" in temiz:
            self._gonder(sohbet, "Bu PIN olamaz (boş, çok satırlı ya da çok uzun). PIN'i yeniden yazın ya da /iptal.")
            return True
        with self.kilit:
            p = self.pin_bekleyen.pop(sohbet, None)
            if not p or p["id"] not in self.duyurulan or p["id"] in self.karar_surenler:
                p = None
            else:
                self.karar_surenler.add(p["id"])
        if not p:
            self._gonder(sohbet, "Bu istek artık açık değil; PIN iletilmedi.")
            return True
        self.bot._arka_planda(self._karar_ver, sohbet, p["id"], "evet", temiz, p)
        return True

    # ------------------------------------------------------------------ karar
    def _karar_ver(self, sohbet: int, iid: str, karar: str, pin: str | None, pin_durumu: dict | None = None) -> None:
        try:
            with self.kilit:
                kayit = self.duyurulan.get(iid)
            if not kayit:
                self._gonder(sohbet, "Bu istek artık açık değil; karar iletilmedi.")
                return
            istek = kayit["istek"]
            mesaj = {"surum": SURUM, "id": iid, "ozet_sha256": istek["ozet_sha256"], "karar": karar, "sohbet": sohbet}
            if karar == "evet":
                mesaj["pin"] = pin
            yanit = karar_gonder(istek["soket"], mesaj)
            del mesaj, pin
            self._sonuc_isle(sohbet, iid, karar, yanit, pin_durumu)
        finally:
            with self.kilit:
                self.karar_surenler.discard(iid)

    def _sonuc_isle(self, sohbet: int, iid: str, karar: str, yanit: dict, pin_durumu: dict | None) -> None:
        sonuc = yanit.get("sonuc")
        if sonuc == "yanlis_pin":
            kalan = yanit.get("kalan_deneme")
            if _tam_sayi(kalan) and kalan > 0:
                with self.kilit:
                    if iid in self.duyurulan and pin_durumu and sohbet not in self.pin_bekleyen:
                        self.pin_bekleyen[sohbet] = pin_durumu  # PIN adımı sürer (kendi süresiyle)
                self._gonder(sohbet, f"❌ PIN yanlış. Kalan deneme: {kalan}. PIN'i yeniden yazın ya da /iptal.")
                return
            with self.kilit:
                self.pin_bekleyen.pop(sohbet, None)
            self._gonder(sohbet, "❌ PIN yanlış ve deneme hakkı kalmadı; karar verilmedi. Masaüstünden karar verin.")
            return
        notlar = {
            "onaylandi": ("✅ Onaylandı.", "✅ Telegram'dan onaylandı."),
            "reddedildi": ("❌ Reddedildi.", "❌ Telegram'dan reddedildi."),
            "suresi_doldu": ("⌛ İsteğin süresi dolmuştu; karar verilmedi.", "⌛ Süre doldu; karar verilmedi."),
            "kilitli": ("🔒 Çok fazla yanlış PIN; bu istek Telegram'dan kilitlendi. Masaüstünden karar verin.",
                        "🔒 Telegram'dan kilitlendi."),
            "kapandi": ("ℹ️ İstek artık açık değil (ekrandan karar verilmiş ya da bellek kapanmış); karar iletilmedi.",
                        KAPANDI_NOTU),
        }
        kisa, uzun = notlar.get(sonuc, ("⚠️ bellek isteği geçersiz saydı; karar verilmedi.",
                                        "⚠️ Geçersiz sayıldı; karar verilmedi."))
        with self.kilit:
            kayit = self._birak(iid)
        if kayit:
            self._kapat(kayit, uzun)
        if karar == "evet" or sonuc != "reddedildi":
            self._gonder(sohbet, kisa)
