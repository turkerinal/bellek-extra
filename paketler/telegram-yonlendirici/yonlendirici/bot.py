"""Telegram ↔ OpenCode oturum yönlendiricisi: tek sohbet kanalı, çok oturum."""

from __future__ import annotations

import hashlib
import json
import os
import secrets
import signal
import subprocess
import sys
import threading
import time
import traceback

from . import ayar as A
from . import kota as KOTA
from .adaylar import Aday, adaylari_topla
from .karar import YENI, Karar, KararHatasi, karar_ver
from .opencode import OpenCode, OpenCodeHata, son_metin
from .telegram import Telegram, TelegramHata, telegram_duz

YARDIM = """Ne yazarsanız yazın, karar modeli onu doğru sohbete gönderir: süren sohbet, yarım kalmış taze bir sohbet ya da yeni sohbet.

Bir yanıtı belli bir sohbete göndermek için o sohbetin mesajına Telegram'da "Yanıtla" ile yazın (kesin yönlendirme).

Yanıt çalıştırılacak bir komutla biterse altında ▶ Çalıştır düğmesi çıkar: komut o sohbetin klasöründe çalışır, çıktısı size ve sohbete gelir.

Komutlar:
/yeni [metin] — yeni sohbet aç (metin yoksa sonraki mesaj yeni sohbete gider)
/liste — taze sohbetler; dokunarak aktif sohbeti seçin
/model [sağlayıcı/model [efor]] — aktif sohbetin modelini değiştir (/yeni'den sonra: açılacak yeni sohbetin)
/efor [seviye] — aktif sohbetin efor (düşünme) seviyesini değiştir
/aktif — aktif sohbet, modeli ve eforu
/kilit — bundan sonra her şey aktif sohbete (karar modeli devre dışı)
/serbest — kilidi kaldır
/gizle — aktif sohbeti aday listesinden çıkar
/dur — aktif sohbetin çalışmasını durdur
/durum — karar modelleri ve adaylar
/kota — Claude, OpenCode Go, EvrenLLM ve agy kotaları"""


KOMUTLAR = [
    ("yeni", "Yeni sohbet aç"),
    ("liste", "Taze sohbetler; aktif sohbeti seç"),
    ("model", "Modeli değiştir (aktif ya da açılacak yeni sohbet)"),
    ("efor", "Efor (düşünme) seviyesini değiştir"),
    ("aktif", "Aktif sohbet, modeli ve eforu"),
    ("kilit", "Her mesaj aktif sohbete gitsin"),
    ("serbest", "Kilidi kaldır"),
    ("gizle", "Aktif sohbeti aday listesinden çıkar"),
    ("dur", "Aktif sohbetin çalışmasını durdur"),
    ("durum", "Karar modelleri ve adaylar"),
    ("kota", "Kota göstergesi (Claude, Go, Evren, agy)"),
    ("yardim", "Yardım"),
]


def komutlari_kaydet(tg) -> None:
    """Telegram'ın "/" menüsü yalnız kayıtlı komutları gösterir."""
    tg.cagir("setMyCommands", commands=[{"command": k, "description": a} for k, a in KOMUTLAR])


def ref_metni(ref: dict | None) -> str:
    if not ref:
        return "OpenCode varsayılanı"
    v = ref.get("variant")
    return f"{ref.get('providerID')}/{ref.get('id')} · efor: {v if v and v != 'default' else 'varsayılan'}"


def varyantlar(model: dict) -> list[str]:
    return [v["id"] for v in (model.get("variants") or []) if v.get("id")]


def gunluk(*a) -> None:
    print(time.strftime("%Y-%m-%d %H:%M:%S"), *a, flush=True)


ESLESTIRME_DENEME, ESLESTIRME_TOPLAM = 5, 20  # gönderen başına / toplam yanlış deneme
SAYFA_BOYU, SAYFA_AZAMI = 100, 20  # yanıt ararken en çok 2000 mesaj geriye gidilir


def kod_ozeti(kod: str) -> str:
    return hashlib.sha256(kod.strip().encode()).hexdigest()


def _eslestirme_yolu(durum: A.Durum):
    # Ayrı dosya: çalışan servis durum.json'u her güncellemede yazar; kod orada olsaydı ezilirdi.
    return durum.yol.with_name("eslestirme.json")


def eslestirme_kodu_olustur(durum: A.Durum, gecerlilik_sn: int = 900) -> str:
    kod = f"{secrets.randbelow(10**6):06d}"
    p = _eslestirme_yolu(durum)
    p.parent.mkdir(parents=True, exist_ok=True)
    A._atomik_yaz(p, json.dumps({"ozet": kod_ozeti(kod), "son": time.time() + gecerlilik_sn}))
    return kod


_GERI_CAGRI_TURU = {"k": "karar", "a": "liste", "p": "izin", "mp": "mp", "mm": "mm", "me": "me", "c": "komut"}
_KOMUT_DILLERI = ("bash", "sh", "shell", "zsh", "console")


def son_komut(metin: str) -> str | None:
    """Yanıt bir kabuk kod bloğuyla bitiyorsa (OpenChamber'ın "çalıştırılacak komut" kalıbı) içindeki komut."""
    satirlar = (metin or "").rstrip().splitlines()
    if len(satirlar) < 3 or satirlar[-1].strip() != "```":
        return None
    for i in range(len(satirlar) - 2, -1, -1):
        s = satirlar[i].strip()
        if s.startswith("```"):
            if s[3:].strip().lower() not in _KOMUT_DILLERI:
                return None
            komut = "\n".join(satirlar[i + 1:-1]).strip()
            return komut or None
    return None


def komut_calistir(komut: str, dizin: str, sure: float) -> tuple[int | None, str]:
    """Komutu `dizin`de bash ile, girdisiz ve süre sınırıyla çalıştırır. Dönüş: (çıkış kodu | None=zaman aşımı,
    birleşik stdout+stderr). Zaman aşımında tüm süreç grubu öldürülür (arka plandaki alt süreçler dahil)."""
    try:
        p = subprocess.Popen(["bash", "-c", komut], cwd=dizin, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                             stderr=subprocess.STDOUT, text=True, errors="replace", start_new_session=True)
    except OSError as e:
        return 127, f"çalıştırılamadı: {type(e).__name__}: {e}"
    try:
        cikti, _ = p.communicate(timeout=sure)
        return p.returncode, cikti or ""
    except subprocess.TimeoutExpired:
        try:
            os.killpg(p.pid, signal.SIGKILL)
        except OSError:
            pass
        cikti, _ = p.communicate()
        return None, (cikti or "") + f"\n(zaman aşımı: {sure:g} sn; komut durduruldu)"
_GERI_CAGRI_LISTESI = {"karar": "secenekler", "liste": "secenekler", "mp": "saglayicilar", "mm": "modeller",
                       "me": "secenekler"}


def _secim_gecerli(tur: str, kayit: dict, secim: str) -> bool:
    """Düğme verisi kaydın türüne ve seçenek sayısına uyuyor mu (kurcalanmış ya da eski veri)?"""
    ktur = kayit.get("tur")
    if _GERI_CAGRI_TURU.get(tur) != ktur:
        return False
    if ktur == "izin":
        return secim in ("once", "always", "reject")
    if ktur == "komut":
        return secim in ("r", "x")
    if (ktur == "karar" and secim in ("x", "y")) or (ktur in ("mp", "mm", "me") and secim == "x") or \
            (ktur == "me" and secim == "d"):
        return True
    liste = kayit.get(_GERI_CAGRI_LISTESI[ktur]) or []
    return secim.isdigit() and int(secim) < len(liste)


def _son_kisim(s: str, n: int) -> str:
    """Uzun çıktının sonu (hata genellikle sondadır)."""
    return s if len(s) <= n else "…" + s[-(n - 1):]


def _kisalt(s: str, n: int) -> str:
    s = " ".join((s or "").split())
    return s if len(s) <= n else s[: n - 1] + "…"


class Bot:
    def __init__(self, tg: Telegram, oc: OpenCode, ayar: dict, durum: A.Durum, uyku=time.sleep, izleme_aralik: float = 2.0):
        self.tg, self.oc, self.ayar, self.durum = tg, oc, ayar, durum
        self.uyku = uyku
        self.izleme_aralik = izleme_aralik
        self.izleyiciler: list[threading.Thread] = []
        self.dur_istegi = threading.Event()
        self.komut_calistir = komut_calistir
        self.kota_metni = lambda: KOTA.ayardan_metin(self.ayar)

    # ------------------------------------------------------------------ yardımcılar
    @property
    def chat(self):
        return self.durum.v.get("chat_id")

    def yaz(self, metin: str, yanitla=None, dugmeler=None, oturum: str | None = None) -> list[int]:
        idler = self.tg.gonder(self.chat, metin, yanitla=yanitla, dugmeler=dugmeler)
        if oturum:
            self.durum.esle(idler, oturum)
        return idler

    def aktif_ayarla(self, sid: str | None) -> None:
        with self.durum.kilit:
            self.durum.v["aktif"] = sid
            self.durum.kaydet()

    def baslik(self, sid: str) -> str:
        try:
            return self.oc.oturum(sid).get("title") or "Yeni sohbet"
        except OpenCodeHata:
            return sid[-8:]

    def bekleyen_ekle(self, kayit: dict) -> str:
        with self.durum.kilit:
            b = self.durum.v["bekleyen"]
            simdi = time.time()
            for k in [k for k, v in b.items() if simdi - v.get("t", 0) > 86400]:
                del b[k]
            bid = self.durum.yeni_kimlik()
            kayit["t"] = simdi
            b[bid] = kayit
            self.durum.kaydet()
            return bid

    # ------------------------------------------------------------------ ana döngü
    def calistir(self) -> None:
        gunluk("başladı; eşleşmiş sohbet:", "var" if self.chat else "YOK (eşleştirme kodu bekleniyor)")
        try:
            komutlari_kaydet(self.tg)
        except TelegramHata as e:
            gunluk("komut menüsü kaydedilemedi:", e)
        if self.chat:
            self.izlemeleri_surdur()
        bekle = 1
        while not self.dur_istegi.is_set():
            try:
                gunc = self.tg.guncellemeler(int(self.durum.v.get("offset") or 0))
                bekle = 1
            except Exception as e:  # noqa: BLE001 — beklenmedik ağ hatası servisi düşürmesin (StartLimit → failed)
                gunluk("getUpdates:", e if isinstance(e, TelegramHata) else f"beklenmedik {type(e).__name__}")
                self.uyku(min(bekle, 60))
                bekle *= 2
                continue
            for u in gunc:
                with self.durum.kilit:
                    self.durum.v["offset"] = u["update_id"] + 1
                    self.durum.kaydet()
                try:
                    self.isle(u)
                except Exception:  # noqa: BLE001 — tek bir güncelleme botu düşürmesin
                    gunluk("güncelleme işlenemedi:\n" + traceback.format_exc(limit=5))
                    try:
                        if self.chat:
                            self.yaz("⚠️ Bu mesaj işlenirken hata oluştu; ayrıntı servis günlüğünde.")
                    except TelegramHata:
                        pass

    def isle(self, u: dict) -> None:
        if "callback_query" in u:
            cq = u["callback_query"]
            msg = cq.get("message") or {}
            if not self.chat or (msg.get("chat") or {}).get("id") != self.chat or not self._yetkili(cq.get("from")):
                return
            self.geri_cagri(cq)
            return
        msg = u.get("message")
        if not msg:
            return
        sohbet = msg.get("chat") or {}
        if not self.chat:
            self._eslestir(msg)
            return
        if sohbet.get("id") != self.chat or not self._yetkili(msg.get("from")):
            return  # yabancılara yanıt verilmez
        metin = msg.get("text")
        if metin is None:
            metin = msg.get("caption")
            if metin is None:
                self.tg.gonder(self.chat, "Şimdilik yalnız metin mesajları yönlendiriliyor.", yanitla=msg["message_id"])
                return
        if metin.startswith("/"):
            if self.komut(metin, msg):
                return
        yanit_oturumu = None
        rt = msg.get("reply_to_message")
        if rt:
            yanit_oturumu = self.durum.v["mesaj_oturum"].get(str(rt.get("message_id")))
        self.yonlendir(metin, msg["message_id"], yanit_oturumu)

    def _yetkili(self, kim) -> bool:
        uid = self.durum.v.get("user_id")
        return uid is None or (kim or {}).get("id") == uid

    def _eslestir(self, msg: dict) -> None:
        if (msg.get("chat") or {}).get("type") != "private":
            return
        p = _eslestirme_yolu(self.durum)
        try:
            e = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        metin = (msg.get("text") or "").replace("/start", "").strip()
        if time.time() > e.get("son", 0) or not metin:
            return
        # Kaba kuvvete karşı: her gönderen en çok ESLESTIRME_DENEME kez yanlış dener, sonra o gönderen yok sayılır
        # (yabancı biri sahibin kodunu iptal ettiremez). Çok hesaplı denemeye karşı toplam ESLESTIRME_TOPLAM.
        kim = str((msg.get("from") or {}).get("id"))
        denemeler = e.get("denemeler") if isinstance(e.get("denemeler"), dict) else {}
        if denemeler.get(kim, 0) >= ESLESTIRME_DENEME:
            return
        if kod_ozeti(metin) != e.get("ozet"):
            denemeler[kim] = denemeler.get(kim, 0) + 1
            e["denemeler"] = denemeler
            if sum(denemeler.values()) >= ESLESTIRME_TOPLAM:
                p.unlink(missing_ok=True)
                gunluk(f"eşleştirme kodu {ESLESTIRME_TOPLAM} yanlış denemeden sonra iptal edildi; yenisi: eslestir")
            else:
                A._atomik_yaz(p, json.dumps(e))
            return
        p.unlink(missing_ok=True)  # kod tek kullanımlık
        with self.durum.kilit:
            self.durum.v["chat_id"] = msg["chat"]["id"]
            self.durum.v["user_id"] = (msg.get("from") or {}).get("id")
            self.durum.kaydet()
        gunluk("eşleşme tamam")
        self.yaz("✅ Eşleşme tamam. Bu bot artık yalnız bu hesabı dinliyor.\n\n" + YARDIM)

    # ------------------------------------------------------------------ komutlar
    def komut(self, metin: str, msg: dict) -> bool:
        ad, _, arg = metin.partition(" ")
        ad = ad.split("@")[0].lower()
        arg = arg.strip()
        mid = msg["message_id"]
        aktif = self.durum.v.get("aktif")
        if ad in ("/start", "/yardim", "/help"):
            self.yaz(YARDIM)
        elif ad == "/yeni":
            if arg:
                self.teslim(YENI, arg, mid, Karar(YENI, 1.0, "/yeni"))
            else:
                with self.durum.kilit:
                    self.durum.v["sonraki_yeni"] = True
                    self.durum.kaydet()
                self.yaz("🆕 Sonraki mesajınız yeni bir sohbet açacak.", yanitla=mid)
        elif ad == "/liste":
            self.liste(mid)
        elif ad == "/aktif":
            if aktif:
                try:
                    ref = self.oc.oturum(aktif).get("model")
                except OpenCodeHata:
                    ref = None
                self.yaz(f"Aktif: {self.baslik(aktif)}\nModel: {ref_metni(ref)}", yanitla=mid, oturum=aktif)
            else:
                self.yaz("Aktif sohbet yok.", yanitla=mid)
        elif ad == "/model":
            self.model_komutu(arg, mid)
        elif ad == "/efor":
            self.efor_komutu(arg, mid)
        elif ad == "/kilit":
            if not aktif:
                self.yaz("Önce bir aktif sohbet olmalı (/liste).", yanitla=mid)
            else:
                with self.durum.kilit:
                    self.durum.v["kilitli"] = True
                    self.durum.kaydet()
                self.yaz(f"🔒 Kilit: her mesaj → {self.baslik(aktif)}. /serbest ile kaldırın.", yanitla=mid)
        elif ad == "/serbest":
            with self.durum.kilit:
                self.durum.v["kilitli"] = False
                self.durum.kaydet()
            self.yaz("🔓 Kilit kaldırıldı; karar modeli yeniden seçiyor.", yanitla=mid)
        elif ad == "/gizle":
            if aktif:
                g = set(self.ayar.get("gizli_oturumlar") or [])
                g.add(aktif)
                self.ayar["gizli_oturumlar"] = sorted(g)
                A.ayar_kaydet(self._kullanici_ayari())
                b = self.baslik(aktif)
                self.aktif_ayarla(None)
                self.yaz(f"🙈 '{b}' artık aday değil.", yanitla=mid)
            else:
                self.yaz("Aktif sohbet yok.", yanitla=mid)
        elif ad == "/dur":
            if aktif:
                try:
                    self.oc.durdur(aktif)
                    self.yaz(f"⏹ Durduruldu: {self.baslik(aktif)}", yanitla=mid, oturum=aktif)
                except OpenCodeHata as e:
                    self.yaz(f"⚠️ Durdurulamadı: {_kisalt(str(e), 200)}", yanitla=mid, oturum=aktif)
            else:
                self.yaz("Aktif sohbet yok.", yanitla=mid)
        elif ad == "/durum":
            self.durum_raporu(mid)
        elif ad == "/kota":
            self._arka_planda(self._kota_gonder, mid, None)
        else:
            return False  # tanınmayan komut: oturuma metin olarak gider (ör. OpenCode slash komutu değil, düz metin)
        return True

    # ------------------------------------------------------------------ model / efor
    def _model_hedefi(self) -> str | None:
        """Model seçiminin uygulanacağı oturum; None = açılacak yeni sohbet (/yeni bekliyorsa ya da aktif yoksa)."""
        if self.durum.v.get("sonraki_yeni"):
            return None
        return self.durum.v.get("aktif")

    def _mevcut_ref(self, hedef: str | None) -> dict | None:
        if hedef:
            try:
                return self.oc.oturum(hedef).get("model")
            except OpenCodeHata:
                return None
        return self.durum.v.get("sonraki_model") or self.ayar.get("yeni_model")

    def _modeller(self) -> list[dict]:
        return [m for m in self.oc.modeller(self.ayar["dizinler"][0])
                if m.get("type", "chat") == "chat" and m.get("enabled", True) is not False]

    def _model_bul(self, metin: str) -> tuple[dict | None, str]:
        """'sağlayıcı/model' ya da tekil 'model' adı → (model, hata iletisi)."""
        ms = self._modeller()
        if "/" in metin:
            p, _, i = metin.partition("/")
            bulunan = [m for m in ms if m["providerID"] == p and m["id"] == i]
        else:
            bulunan = [m for m in ms if m["id"] == metin]
        if len(bulunan) == 1:
            return bulunan[0], ""
        if len(bulunan) > 1:
            return None, "Birden çok sağlayıcıda var, sağlayıcıyı da yazın: " + ", ".join(
                f"{m['providerID']}/{m['id']}" for m in bulunan)
        return None, f"Model bulunamadı: {metin}. Seçmek için yalnız /model yazın."

    def _uygula(self, hedef: str | None, ref: dict) -> str:
        """Seçimi uygular; kullanıcıya gösterilecek sonuç metnini döner."""
        ref = {k: v for k, v in ref.items() if k in ("providerID", "id", "variant") and v}
        if hedef:
            try:
                self.oc.model_degistir(hedef, ref)
            except OpenCodeHata as e:
                return f"⚠️ Model değiştirilemedi: {e}"
            gunluk(f"model: {hedef[-8:]} → {ref_metni(ref)}")
            return f"✓ '{self.baslik(hedef)}' → {ref_metni(ref)}\n(sonraki yanıttan itibaren geçerli)"
        with self.durum.kilit:
            self.durum.v["sonraki_model"] = ref
            self.durum.kaydet()
        return f"✓ Açılacak yeni sohbet → {ref_metni(ref)}"

    def _efor_dugmeleri(self, bid: str, secenekler: list[str], mevcut: str | None = None) -> list:
        satir, dugmeler = [], []
        for i, v in enumerate(secenekler):
            satir.append({"text": ("• " if v == mevcut else "") + v, "callback_data": f"me|{bid}|{i}"})
            if len(satir) == 3:
                dugmeler.append(satir)
                satir = []
        if satir:
            dugmeler.append(satir)
        dugmeler.append([{"text": "Varsayılan", "callback_data": f"me|{bid}|d"},
                         {"text": "✖ Kapat", "callback_data": f"me|{bid}|x"}])
        return dugmeler

    def model_komutu(self, arg: str, mid: int) -> None:
        hedef = self._model_hedefi()
        mevcut = self._mevcut_ref(hedef)
        if arg:
            parca = arg.split()
            m, hata = self._model_bul(parca[0])
            if not m:
                self.yaz(hata, yanitla=mid)
                return
            ref = {"providerID": m["providerID"], "id": m["id"]}
            if len(parca) > 1:
                vs = varyantlar(m)
                if parca[1] not in vs:
                    self.yaz(f"'{parca[1]}' bu modelde yok. Efor seçenekleri: {', '.join(vs) or 'yok'}", yanitla=mid)
                    return
                ref["variant"] = parca[1]
            self.yaz(self._uygula(hedef, ref), yanitla=mid, oturum=hedef)
            return
        ms = self._modeller()
        saglayicilar = sorted({m["providerID"] for m in ms})
        bid = self.bekleyen_ekle({"tur": "mp", "hedef": hedef, "saglayicilar": saglayicilar})
        sim = (mevcut or {}).get("providerID")
        dugmeler, satir = [], []
        for i, p in enumerate(saglayicilar):
            satir.append({"text": ("• " if p == sim else "") + p, "callback_data": f"mp|{bid}|{i}"})
            if len(satir) == 2:
                dugmeler.append(satir)
                satir = []
        if satir:
            dugmeler.append(satir)
        kim = f"'{self.baslik(hedef)}'" if hedef else "Açılacak yeni sohbet"
        self.yaz(f"{kim}\nŞu an: {ref_metni(mevcut)}\n\nSağlayıcı seçin:", yanitla=mid, dugmeler=dugmeler, oturum=hedef)

    def efor_komutu(self, arg: str, mid: int) -> None:
        hedef = self._model_hedefi()
        mevcut = self._mevcut_ref(hedef)
        if not mevcut:
            self.yaz("Önce bir model seçin (/model).", yanitla=mid)
            return
        m, hata = self._model_bul(f"{mevcut['providerID']}/{mevcut['id']}")
        vs = varyantlar(m) if m else []
        if not vs:
            self.yaz(f"{mevcut['providerID']}/{mevcut['id']} modelinde efor seçeneği yok.", yanitla=mid)
            return
        if arg:
            if arg not in vs:
                self.yaz(f"'{arg}' bu modelde yok. Efor seçenekleri: {', '.join(vs)}", yanitla=mid)
                return
            self.yaz(self._uygula(hedef, dict(mevcut, variant=arg)), yanitla=mid, oturum=hedef)
            return
        ref = {"providerID": mevcut["providerID"], "id": mevcut["id"]}
        bid = self.bekleyen_ekle({"tur": "me", "hedef": hedef, "ref": ref, "secenekler": vs})
        self.yaz(f"Şu an: {ref_metni(mevcut)}\nEfor seçin:", yanitla=mid,
                 dugmeler=self._efor_dugmeleri(bid, vs, mevcut.get("variant")), oturum=hedef)

    def _model_geri_cagri(self, tur: str, kayit: dict, secim: str, cq: dict) -> None:
        mesaj_id = (cq.get("message") or {}).get("message_id")
        hedef = kayit.get("hedef")
        if secim == "x":
            self.tg.cevapla(cq["id"])
            self.tg.duzenle(self.chat, mesaj_id, "Kapatıldı; değişiklik yok.")
            return
        if tur == "mp":
            p = kayit["saglayicilar"][int(secim)]
            ms = [m for m in self._modeller() if m["providerID"] == p]
            bid = self.bekleyen_ekle({"tur": "mm", "hedef": hedef, "modeller": [[m["providerID"], m["id"]] for m in ms]})
            dugmeler, satir = [], []
            for i, m in enumerate(ms):
                satir.append({"text": _kisalt(m.get("name") or m["id"], 30), "callback_data": f"mm|{bid}|{i}"})
                if len(satir) == 2:
                    dugmeler.append(satir)
                    satir = []
            if satir:
                dugmeler.append(satir)
            dugmeler.append([{"text": "✖ Kapat", "callback_data": f"mm|{bid}|x"}])
            self.tg.cevapla(cq["id"])
            self.tg.duzenle(self.chat, mesaj_id, f"{p} — model seçin:", dugmeler)
        elif tur == "mm":
            p, i = kayit["modeller"][int(secim)]
            m, _ = self._model_bul(f"{p}/{i}")
            ref = {"providerID": p, "id": i}
            sonuc = self._uygula(hedef, ref)
            self.tg.cevapla(cq["id"])
            vs = varyantlar(m) if m else []
            if vs and not sonuc.startswith("⚠️"):
                bid = self.bekleyen_ekle({"tur": "me", "hedef": hedef, "ref": ref, "secenekler": vs})
                self.tg.duzenle(self.chat, mesaj_id, sonuc + "\n\nEfor seçin:", self._efor_dugmeleri(bid, vs))
            else:
                self.tg.duzenle(self.chat, mesaj_id, sonuc + ("" if vs else "\n(bu modelde efor seçeneği yok)"))
        elif tur == "me":
            ref = dict(kayit["ref"])
            if secim != "d":
                ref["variant"] = kayit["secenekler"][int(secim)]
            self.tg.cevapla(cq["id"])
            self.tg.duzenle(self.chat, mesaj_id, self._uygula(hedef, ref))

    def _kullanici_ayari(self) -> dict:
        p = A.AYAR_DIZINI / "ayar.json"
        mevcut = {}
        if p.is_file():
            import json
            mevcut = json.loads(p.read_text(encoding="utf-8"))
        mevcut["gizli_oturumlar"] = self.ayar["gizli_oturumlar"]
        return mevcut

    def liste(self, mid: int) -> None:
        aktif = self.durum.v.get("aktif")
        adaylar = adaylari_topla(self.oc, self.ayar, aktif)
        if not adaylar:
            self.yaz("Taze açık sohbet yok. Yazdığınız ilk mesaj yeni sohbet açar.", yanitla=mid)
            return
        bid = self.bekleyen_ekle({"tur": "liste", "secenekler": [a.id for a in adaylar]})
        dugmeler = [[{"text": ("⭐ " if a.id == aktif else "") + _kisalt(a.baslik, 48), "callback_data": f"a|{bid}|{i}"}]
                    for i, a in enumerate(adaylar)]
        self.yaz("Taze sohbetler (dokunarak aktif yapın):", yanitla=mid, dugmeler=dugmeler)

    def durum_raporu(self, mid: int) -> None:
        aktif = self.durum.v.get("aktif")
        satir = []
        try:
            adaylar = adaylari_topla(self.oc, self.ayar, aktif)
            satir.append(f"Aday sohbet: {len(adaylar)} (taze sınırı {self.ayar['taze_saat']} sa)")
        except OpenCodeHata as e:
            adaylar = []
            satir.append(f"OpenCode erişilemiyor: {e}")
        satir.append(f"Aktif: {self.baslik(aktif) if aktif else '—'}{' 🔒' if self.durum.v.get('kilitli') else ''}")
        satir.append(f"Eşik: %{round(float(self.ayar['esik']) * 100)} · belirsizde: {self.ayar['belirsizde']}")
        sinama = [Aday("ses_sinama", "Sınama", "Telegram botu kurulumu", 0, "")]
        for adim in self.ayar["karar_zinciri"]:
            tek = dict(self.ayar, karar_zinciri=[adim])
            ad = adim.get("model") or adim.get("id")
            try:
                k = karar_ver("bot token'ını nereye koyayım?", sinama, None, tek, oc=self.oc)
                satir.append(f"✅ {k.kaynak} ({k.sure:.1f} sn)")
            except KararHatasi as e:
                satir.append(f"❌ {ad}: {_kisalt(str(e), 120)}")
        self.yaz("\n".join(satir), yanitla=mid)

    # ------------------------------------------------------------------ yönlendirme
    def yonlendir(self, metin: str, mid: int, yanit_oturumu: str | None = None) -> None:
        if self.durum.v.get("sonraki_yeni") and not yanit_oturumu:  # "Yanıtla" ile yazılırsa /yeni bekler
            with self.durum.kilit:
                self.durum.v.pop("sonraki_yeni", None)
                self.durum.kaydet()
            if not self.teslim(YENI, metin, mid, Karar(YENI, 1.0, "/yeni")):
                with self.durum.kilit:  # açılamadı: /yeni sonraki mesajda yine geçerli
                    self.durum.v["sonraki_yeni"] = True
                    self.durum.kaydet()
            return
        aktif = self.durum.v.get("aktif")
        self.tg.yaziyor(self.chat)
        try:
            adaylar = adaylari_topla(self.oc, self.ayar, aktif)
        except OpenCodeHata as e:
            gunluk("aday toplanamadı:", e)
            self.yaz(f"⚠️ OpenCode'a erişilemiyor; mesaj gönderilmedi. Biraz sonra yeniden yazın.\n"
                     f"({_kisalt(str(e), 200)})", yanitla=mid)
            return
        try:
            k = karar_ver(metin, adaylar, aktif, self.ayar, oc=self.oc, yanit_oturumu=yanit_oturumu,
                          kilitli=bool(self.durum.v.get("kilitli")))
        except KararHatasi as e:
            gunluk("karar modeli yok:", e)
            self.sor(metin, mid, adaylar, None, "⚠️ Karar modellerine ulaşılamadı. Hangi sohbete gitsin?")
            return
        gunluk(f"karar: {k.kaynak} → {k.hedef[-8:]} p={k.olasilik:.2f}{' (belirsiz)' if k.belirsiz else ''}")
        if k.belirsiz and self.ayar.get("belirsizde", "sor") == "sor":
            basliklar = {a.id: a.baslik for a in adaylar}
            oneri = "yeni sohbet" if k.hedef == YENI else f"'{basliklar.get(k.hedef, '?')}'"
            self.sor(metin, mid, adaylar, k, f"🤔 Emin değilim: {oneri} (%{round(k.olasilik * 100)}). Hangi sohbete gitsin?")
            return
        self.teslim(k.hedef, metin, mid, k)

    def sor(self, metin: str, mid: int, adaylar: list[Aday], k: Karar | None, soru: str) -> None:
        sirali = list(adaylar)
        if k:
            sirali.sort(key=lambda a: -k.olasiliklar.get(a.id, 0))
        sirali = sirali[:5]
        bid = self.bekleyen_ekle({"tur": "karar", "metin": metin, "mid": mid, "secenekler": [a.id for a in sirali]})
        dugmeler = []
        for i, a in enumerate(sirali):
            p = f" %{round(k.olasiliklar.get(a.id, 0) * 100)}" if k else ""
            dugmeler.append([{"text": _kisalt(a.baslik, 44) + p, "callback_data": f"k|{bid}|{i}"}])
        dugmeler.append([{"text": "🆕 Yeni sohbet", "callback_data": f"k|{bid}|y"},
                         {"text": "✖ İptal", "callback_data": f"k|{bid}|x"}])
        self.yaz(soru, yanitla=mid, dugmeler=dugmeler)

    def geri_cagri(self, cq: dict) -> None:
        veri = cq.get("data") or ""
        tur, _, kalan = veri.partition("|")
        bid, _, secim = kalan.partition("|")
        mesaj = cq.get("message") or {}
        if tur == "q":  # kota mesajındaki Yenile: kayıt tutmaz, istendiği kadar çalışır
            self.tg.cevapla(cq["id"], "Yenileniyor…")
            self._arka_planda(self._kota_gonder, None, mesaj.get("message_id"))
            return
        with self.durum.kilit:
            kayit = self.durum.v["bekleyen"].get(bid)
            if kayit and not _secim_gecerli(tur, kayit, secim):
                self.tg.cevapla(cq["id"], "Geçersiz seçim.")
                return
            if kayit:
                del self.durum.v["bekleyen"][bid]
                self.durum.kaydet()
        if not kayit:
            self.tg.cevapla(cq["id"], "Bu seçim artık geçerli değil.")
            return
        if tur in ("mp", "mm", "me"):
            self._model_geri_cagri(tur, kayit, secim, cq)
        elif tur == "k":
            if secim == "x":
                self.tg.cevapla(cq["id"], "İptal edildi")
                self.tg.duzenle(self.chat, mesaj["message_id"], "✖ İptal edildi; mesaj gönderilmedi.")
                return
            hedef = YENI if secim == "y" else kayit["secenekler"][int(secim)]
            self.tg.cevapla(cq["id"])
            self.tg.duzenle(self.chat, mesaj["message_id"], "👆 Seçiminiz uygulandı.")
            self.teslim(hedef, kayit["metin"], kayit["mid"], Karar(hedef, 1.0, "seçim"))
        elif tur == "a":
            sid = kayit["secenekler"][int(secim)]
            self.aktif_ayarla(sid)
            b = self.baslik(sid)
            self.tg.cevapla(cq["id"], "Aktif: " + _kisalt(b, 40))
            self.tg.duzenle(self.chat, mesaj["message_id"], f"⭐ Aktif sohbet: {b}")
            self.durum.esle([mesaj["message_id"]], sid)
        elif tur == "c":
            try:  # düğmeler kalkar: komut bir kez çalışır
                self.tg.dugme_kaldir(self.chat, mesaj["message_id"])
            except TelegramHata:
                pass
            if secim == "x":
                self.tg.cevapla(cq["id"], "Vazgeçildi; komut çalıştırılmadı.")
                return
            self.tg.cevapla(cq["id"], "Çalıştırılıyor…")
            t = threading.Thread(target=self._komutu_calistir, args=(kayit, mesaj["message_id"]), daemon=True,
                                 name="komut")
            t.start()
            self.izleyiciler = [x for x in self.izleyiciler if x.is_alive()] + [t]
        elif tur == "p":
            sid, izin_id = kayit["oturum"], kayit["izin"]
            try:
                self.oc.izin_yanitla(sid, izin_id, secim)
                ad = {"once": "bir kez izin verildi", "always": "her zaman izin verildi", "reject": "reddedildi"}.get(secim, secim)
                self.tg.cevapla(cq["id"], ad)
                self.tg.duzenle(self.chat, mesaj["message_id"], f"{kayit['metin']}\n\n→ {ad}")
            except OpenCodeHata as e:
                self.tg.cevapla(cq["id"], "Yanıtlanamadı")
                self.tg.duzenle(self.chat, mesaj["message_id"], f"{kayit['metin']}\n\n⚠️ {e}")
        else:
            self.tg.cevapla(cq["id"])

    def teslim(self, hedef: str, metin: str, mid: int, k: Karar) -> bool:
        """Mesajı oturuma yollar ve yanıt izlemesini başlatır; oturuma ulaşılamazsa kullanıcıya söyler, False."""
        if hedef == YENI:
            with self.durum.kilit:  # /model ile seçilen model tek kullanımlık
                secilen = self.durum.v.pop("sonraki_model", None)
                self.durum.kaydet()
            model = secilen or self.ayar.get("yeni_model") or None
            try:
                s = self.oc.oturum_ac(self.ayar["dizinler"][0], model, self.ayar.get("yeni_ajan"))
            except OpenCodeHata as e:
                gunluk("oturum açılamadı:", e)
                if secilen:
                    with self.durum.kilit:  # seçim kaybolmasın
                        self.durum.v.setdefault("sonraki_model", secilen)
                        self.durum.kaydet()
                self.yaz(f"⚠️ Yeni sohbet açılamadı; mesaj gönderilmedi: {_kisalt(str(e), 200)}", yanitla=mid)
                return False
            sid, baslik = s["id"], _kisalt(metin, 60)
            try:  # API ile açılan oturum başlıksız kalıyor; ilk mesaj başlık olur (OpenChamber'dan değiştirilebilir)
                self.oc.baslik_ver(sid, baslik)
            except OpenCodeHata as e:
                gunluk("başlık verilemedi:", e)
        else:
            sid, baslik = hedef, self.baslik(hedef)
        metin = metin + (self.ayar.get("telegram_notu") or "")
        try:
            mesaj = self.oc.gonder(sid, metin)
        except OpenCodeHata as e:
            gunluk("gönderim hatası:", e)
            self.yaz(f"⚠️ Mesaj '{baslik}' sohbetine gönderilemedi: {_kisalt(str(e), 200)}", yanitla=mid)
            return False
        # Mesaj oturumda: önce izleme kaydı (diske; servis yeniden başlarsa sürer), sonra Telegram iletileri.
        # Durum iletisi gidemese de yanıt izlenir; kullanıcı mesajı yeniden yazıp çift gönderime yol açmasın.
        kayit = {"sid": sid, "mesaj_id": mesaj["id"], "metin": metin, "mid": mid, "durum_mid": None,
                 "gonderim_ms": time.time() * 1000, "basla": time.time()}
        with self.durum.kilit:
            self.durum.v.setdefault("izlenen", {})[kayit["mesaj_id"]] = kayit
            self.durum.kaydet()
        # Kilit açıkken aktif oturum yalnız komutla (/liste) değişir: "Yanıtla" ya da /yeni kilidi kaydırmaz.
        if not self.durum.v.get("kilitli") or not self.durum.v.get("aktif"):
            self.aktif_ayarla(sid)
        self.durum.esle([mid], sid)
        etiket = "" if k.kaynak in ("yanıt", "seçim", "/yeni", "kısa onay", "kilit", "aday yok", "komut") else f" · {k.kaynak} %{round(k.olasilik * 100)}"
        ok = "🆕" if hedef == YENI else "→"
        try:
            kayit["durum_mid"] = self.yaz(f"{ok} {baslik}{etiket}", yanitla=mid, oturum=sid)[0]
            with self.durum.kilit:
                self.durum.kaydet()
        except TelegramHata as e:
            gunluk("durum iletisi gönderilemedi (yanıt yine izleniyor):", e)
        self._izleyici_baslat(kayit)
        return True

    # ------------------------------------------------------------------ yanıt izleme
    def _izleyici_baslat(self, kayit: dict) -> None:
        t = threading.Thread(target=self.izle, args=(kayit,), daemon=True, name=f"izle-{kayit['sid'][-6:]}")
        t.start()
        self.izleyiciler = [x for x in self.izleyiciler if x.is_alive()] + [t]

    def izlemeleri_surdur(self) -> int:
        """Önceki süreçten kalan, yanıtı henüz teslim edilmemiş izlemeleri yeniden başlatır."""
        kayitlar = list((self.durum.v.get("izlenen") or {}).values())
        for k in kayitlar:
            self._izleyici_baslat(k)
        if kayitlar:
            gunluk(f"{len(kayitlar)} bekleyen yanıt izlemesi sürdürülüyor")
        return len(kayitlar)

    def _izleme_bitti(self, kayit: dict) -> None:
        with self.durum.kilit:
            (self.durum.v.get("izlenen") or {}).pop(kayit["mesaj_id"], None)
            self.durum.kaydet()

    @staticmethod
    def _bizim_sira(msjlar: list[dict], mesaj_id: str, metin: str, gonderim_ms: float) -> int | None:
        idx = next((i for i, m in enumerate(msjlar) if m.get("id") == mesaj_id), None)
        if idx is None:  # kimlik değişmiş olabilir: aynı metinli, gönderimden sonraki kullanıcı mesajı
            idx = next((i for i, m in enumerate(msjlar) if m.get("type") == "user" and (m.get("text") or "").strip() == metin.strip()
                        and ((m.get("time") or {}).get("created") or 0) >= gonderim_ms - 5000), None)
        return idx

    def _tur_sonu(self, msjlar: list[dict], mesaj_id: str, metin: str, gonderim_ms: float):
        """Kullanıcı mesajımızdan sonraki ilk `idle` bulunduysa (yanıt metni, sonuç, asistan mesaj kimliği)."""
        idx = self._bizim_sira(msjlar, mesaj_id, metin, gonderim_ms)
        if idx is None:
            return None
        sonra = msjlar[:idx]  # en yeniden eskiye; bizimkinden yeni olanlar
        idle_i = [i for i, m in enumerate(sonra) if m.get("type") == "idle"]
        if not idle_i:
            return None
        ilk = max(idle_i)  # bizimkinden sonraki ilk (en eski) idle
        tur = sonra[ilk + 1:]
        asistan = next((m for m in tur if m.get("type") == "assistant" and son_metin(m)), None)
        return (son_metin(asistan) if asistan else ""), sonra[ilk].get("outcome") or "", (asistan or {}).get("id")

    def _yanit_bul(self, kayit: dict):
        """Mesajlar sayfa sayfa (en yeniden eskiye) bizim mesajımıza kadar okunur: araç kullanan uzun bir turda
        yüzlerce asistan mesajı olabilir; sabit bir pencere bizim mesajımızı kaçırır."""
        toplanan: list[dict] = []
        imlec = None
        for _ in range(SAYFA_AZAMI):
            sayfa, imlec = self.oc.mesaj_sayfasi(kayit["sid"], SAYFA_BOYU, imlec)
            toplanan += sayfa
            if not imlec or self._bizim_sira(sayfa, kayit["mesaj_id"], kayit["metin"], kayit["gonderim_ms"]) is not None:
                break
        return self._tur_sonu(toplanan, kayit["mesaj_id"], kayit["metin"], kayit["gonderim_ms"])

    def izle(self, kayit: dict) -> None:
        sid, mid = kayit["sid"], kayit["mid"]
        hata_sayisi = 0
        bakilan_idle = None  # yalnız yeni bir tur sonu (idle) görünce mesajlar baştan taranır
        while not self.dur_istegi.is_set():
            gecen = time.time() - float(kayit["basla"])
            if gecen > float(self.ayar["izleme_azami_sn"]):
                self._yaz_sessiz(f"⌛ '{self.baslik(sid)}' için izleme süresi doldu; yanıtı OpenChamber'dan okuyun.", mid, sid)
                self._izleme_bitti(kayit)
                return
            if not kayit.get("uyarildi") and gecen > float(self.ayar["bekleme_uyari_sn"]):
                kayit["uyarildi"] = True
                self._yaz_sessiz(f"⏳ '{self.baslik(sid)}' hâlâ çalışıyor; bitince yanıtı göndereceğim.", mid, sid)
            # İlk dakikadan sonra daha seyrek yokla: her yoklama birkaç `opencode api` süreci başlatır.
            self.uyku(self.izleme_aralik if gecen < 60 else self.izleme_aralik * 3)
            try:
                for iz in self.oc.izinler(sid) or []:
                    if self._ilk_kez(sid, iz["id"]):
                        try:
                            self._izin_sor(sid, iz, mid)
                        except TelegramHata:
                            self._ilk_kez(sid, iz["id"], unut=True)  # gidemedi: sonraki yoklamada yeniden sor
                            raise
                for f in self.oc.formlar(sid) or []:
                    if self._ilk_kez(sid, f["id"]):
                        self.yaz(f"❓ '{self.baslik(sid)}' sizden yanıt bekliyor: {f.get('title', 'form')}\n"
                                 "Bu soruyu OpenChamber'da yanıtlayın.", yanitla=mid, oturum=sid)
                son_idle = self.oc.mesajlar(sid, 1, tur="idle")
                iid = son_idle[0].get("id") if son_idle else None
                sonuc = None
                if iid and iid != bakilan_idle:
                    sonuc = self._yanit_bul(kayit)
                    bakilan_idle = iid
                hata_sayisi = 0
            except Exception as e:  # noqa: BLE001 — iş parçacığı sessizce ölmesin; süre sınırı yine işler
                hata_sayisi += 1
                if not isinstance(e, (OpenCodeHata, TelegramHata)):
                    if hata_sayisi == 1:
                        gunluk("izlemede beklenmedik hata:\n" + traceback.format_exc(limit=5))
                    e = OpenCodeHata(f"beklenmedik {type(e).__name__}")
                if hata_sayisi in (5, 60):
                    gunluk("izleme hatası:", e)
                    self._yaz_sessiz(f"⚠️ '{sid[-8:]}' izlenirken hata: {_kisalt(str(e), 200)}", mid)
                continue
            if sonuc is not None:
                if self._yanit_teslim(kayit, *sonuc):
                    return
                bakilan_idle = None  # Telegram'a gönderilemedi: sonraki yoklamada yeniden dene

    def _ilk_kez(self, sid: str, kimlik: str, unut: bool = False) -> bool:
        """İzin/form kimliği bu oturum için ilk kez mi görülüyor? Aynı oturumu izleyen tüm iş parçacıkları ve
        yeniden başlatmalar arasında ortak (diske yazılır); her izin bir kez sorulur."""
        with self.durum.kilit:
            b = self.durum.v.setdefault("bildirilen", {})
            liste = b.setdefault(sid, [])
            if unut:
                if kimlik in liste:
                    liste.remove(kimlik)
                    self.durum.kaydet()
                return False
            if kimlik in liste:
                return False
            liste.append(kimlik)
            del liste[:-50]
            if len(b) > 200:
                for eski in list(b)[:len(b) - 200]:
                    del b[eski]
            self.durum.kaydet()
            return True

    def _yaz_sessiz(self, metin: str, mid: int, oturum: str | None = None) -> None:
        try:
            self.yaz(metin, yanitla=mid, oturum=oturum)
        except TelegramHata as e:
            gunluk("telegram yazılamadı:", e)

    def _yanit_teslim(self, kayit: dict, cevap: str, sonu: str, asistan_id: str | None) -> bool:
        """Yanıtı Telegram'a yollar; gönderilemezse False (izleme sürer, kayıt diskte kalır)."""
        sid = kayit["sid"]
        with self.durum.kilit:  # aynı tura düşen iki mesajın izleyicisi aynı yanıtı iki kez göndermesin
            son = self.durum.v.setdefault("son_yanit", {})
            onceki = son.get(sid)
            tekrar = bool(asistan_id) and onceki == asistan_id
            if asistan_id:
                son[sid] = asistan_id
        b = self.baslik(sid)
        if not tekrar:
            ek = "" if sonu in ("", "succeeded") else f"\n\n(tur sonucu: {sonu})"
            dugmeler = None
            komut = son_komut(cevap)
            if komut:  # OpenChamber'daki Çalıştır düğmesinin karşılığı; komut sunucu tarafında saklanır
                bid = self.bekleyen_ekle({"tur": "komut", "oturum": sid, "komut": komut})
                dugmeler = [[{"text": "▶ Çalıştır", "callback_data": f"c|{bid}|r"},
                             {"text": "✖ Vazgeç", "callback_data": f"c|{bid}|x"}]]
            try:
                self.yaz(f"💬 {b}\n\n{telegram_duz(cevap) or '(metin yanıtı yok)'}{ek}", yanitla=kayit["mid"],
                         dugmeler=dugmeler, oturum=sid)
            except TelegramHata as e:
                gunluk("yanıt Telegram'a gönderilemedi:", e)
                with self.durum.kilit:
                    if son.get(sid) == asistan_id:
                        son[sid] = onceki
                return False
        if kayit.get("durum_mid"):
            try:
                self.tg.duzenle(self.chat, kayit["durum_mid"], f"✓ {b}")
            except TelegramHata:
                pass
        self._izleme_bitti(kayit)
        return True

    def _komutu_calistir(self, kayit: dict, mid: int) -> None:
        """Düğmeyle onaylanan komutu oturumun klasöründe çalıştırır; çıktı Telegram'a ve oturuma gider (ajan
        sonucu görüp devam eder; OpenChamber'daki Çalıştır düğmesiyle aynı akış)."""
        sid, komut = kayit["oturum"], kayit["komut"]
        try:
            dizin = (self.oc.oturum(sid).get("location") or {}).get("directory") or self.ayar["dizinler"][0]
        except OpenCodeHata:
            dizin = self.ayar["dizinler"][0]
        gunluk(f"komut çalıştırılıyor ({sid[-8:]}): {_kisalt(komut, 120)}")
        try:
            kod, cikti = self.komut_calistir(komut, dizin, float(self.ayar.get("komut_azami_sn", 300)))
        except Exception as e:  # noqa: BLE001
            kod, cikti = 1, f"çalıştırılamadı: {type(e).__name__}"
        sonuc = "zaman aşımı" if kod is None else f"çıkış kodu {kod}"
        cikti = (cikti or "").strip() or "(çıktı yok)"
        gunluk(f"komut bitti: {sonuc}")
        yanit_mid = mid
        try:
            yanit_mid = self.yaz(f"{'✅' if kod == 0 else '⚠️'} {sonuc}\n\n{_son_kisim(cikti, 3000)}", yanitla=mid,
                                 oturum=sid)[0]
        except TelegramHata as e:
            gunluk("komut çıktısı Telegram'a gönderilemedi:", e)
        metin = (f"Kullanıcı Telegram'daki Çalıştır düğmesiyle şu komutu çalıştırdı (dizin: {dizin}):\n"
                 f"```bash\n{komut}\n```\nSonuç: {sonuc}\nÇıktı:\n```\n{_son_kisim(cikti, 6000)}\n```")
        self.teslim(sid, metin, yanit_mid, Karar(sid, 1.0, "komut"))

    def _arka_planda(self, hedef, *arg) -> None:
        """Yavaş iş (ağ, alt süreç) güncelleme döngüsünü bekletmesin."""
        t = threading.Thread(target=hedef, args=arg, daemon=True, name=hedef.__name__)
        t.start()
        self.izleyiciler = [x for x in self.izleyiciler if x.is_alive()] + [t]

    def _kota_gonder(self, yanitla: int | None, duzenlenecek: int | None) -> None:
        """Kota göstergesi: LLM çağrısı yok; her kaynak kendi kullanım ucundan okunur (kota.py)."""
        try:
            self.tg.yaziyor(self.chat)
        except TelegramHata:
            pass
        try:
            metin = self.kota_metni()
        except Exception as e:  # noqa: BLE001
            gunluk("kota okunamadı:\n" + traceback.format_exc(limit=5))
            metin = f"⚠️ Kota okunamadı ({type(e).__name__}); ayrıntı servis günlüğünde."
        dugmeler = [[{"text": "🔄 Yenile", "callback_data": "q|0|y"}]]
        try:
            if duzenlenecek:
                self.tg.duzenle(self.chat, duzenlenecek, metin, dugmeler=dugmeler)
            else:
                self.yaz(metin, yanitla=yanitla, dugmeler=dugmeler)
        except TelegramHata as e:
            gunluk("kota mesajı gönderilemedi:", e)

    def _izin_sor(self, sid: str, iz: dict, mid: int) -> None:
        kaynak = ", ".join(iz.get("resources") or [])
        metin = f"🔐 '{self.baslik(sid)}' izin istiyor: {iz.get('action', '?')}"
        if kaynak:
            metin += f"\n{_kisalt(kaynak, 600)}"
        if iz.get("message"):
            metin += f"\n{_kisalt(iz['message'], 400)}"
        bid = self.bekleyen_ekle({"tur": "izin", "oturum": sid, "izin": iz["id"], "metin": metin})
        dugmeler = [[{"text": "✅ Bir kez", "callback_data": f"p|{bid}|once"},
                     {"text": "♾ Her zaman", "callback_data": f"p|{bid}|always"},
                     {"text": "⛔ Reddet", "callback_data": f"p|{bid}|reject"}]]
        self.yaz(metin, yanitla=mid, dugmeler=dugmeler, oturum=sid)


def _systemd_tirnak(yol: str) -> str:
    return '"' + yol.replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%") + '"'


def servis_birimi(klasor: str, python: str, hata_bildir: bool, opencode: str | None = None) -> str:
    """systemd kullanıcı birimi; yollar kurulum yerinden gelir (paket herhangi bir klasöre kopyalanabilir).
    `opencode` ikilisinin klasörü PATH'in başına eklenir: npm/nvm ya da ~/.opencode/bin kurulumları da bulunur."""
    import os.path
    hata = "OnFailure=hata-bildir@%n.service\n" if hata_bildir else ""
    yol = "%h/.local/bin:/usr/local/bin:/usr/bin:/bin"
    if opencode:
        oc_dizini = os.path.dirname(opencode).replace("%", "%%")
        if oc_dizini and oc_dizini not in yol.split(":"):
            yol = f"{oc_dizini}:{yol}"
    return ("[Unit]\nDescription=Telegram tek kanal → OpenCode oturum yönlendiricisi\n"
            "After=network-online.target\nWants=network-online.target\n" + hata +
            "StartLimitIntervalSec=600\nStartLimitBurst=5\n\n"
            f"[Service]\nType=simple\nWorkingDirectory={klasor.replace('%', '%%')}\n"
            f"ExecStart={_systemd_tirnak(python)} -m yonlendirici calistir\n"
            f'Environment=PYTHONUNBUFFERED=1\nEnvironment="PATH={yol}"\n'
            "Restart=on-failure\nRestartSec=15\nMemoryMax=300M\n\n[Install]\nWantedBy=default.target\n")


def servis_yaz() -> str:
    import shutil
    from pathlib import Path
    opencode = shutil.which("opencode")
    if not opencode:
        raise SystemExit("opencode bulunamadı (PATH). Önce OpenCode 2.x kurun ya da PATH'e ekleyin.")
    birim_dizini = Path(A._xdg("XDG_CONFIG_HOME", ".config")) / "systemd" / "user"
    birim_dizini.mkdir(parents=True, exist_ok=True)
    hedef = birim_dizini / "telegram-yonlendirici.service"
    klasor = str(Path(__file__).resolve().parent.parent)
    metin = servis_birimi(klasor, sys.executable, (birim_dizini / "hata-bildir@.service").is_file(), opencode)
    if hedef.is_symlink():
        hedef.unlink()
    hedef.write_text(metin, encoding="utf-8")
    return str(hedef)


def ana(argv: list[str]) -> int:
    komut = argv[0] if argv else "yardim"
    if komut == "servis":
        print(f"yazıldı: {servis_yaz()}\nsonra: systemctl --user daemon-reload && "
              "systemctl --user enable --now telegram-yonlendirici")
        return 0
    if komut in ("calistir", "sina"):
        A.ayar_dogrula(A.ayar_yukle())
    if komut == "calistir":
        bot = Bot(Telegram(A.token_oku()), OpenCode(), A.ayar_yukle(), A.Durum())
        bot.calistir()
        return 0
    if komut == "eslestir":
        d = A.Durum()
        kod = eslestirme_kodu_olustur(d)
        print(f"Eşleştirme kodu (15 dk geçerli): {kod}\nTelegram'da botunuza şunu yazın: /start {kod}")
        return 0
    if komut == "sina":
        metin = " ".join(argv[1:])
        ayar, d, oc = A.ayar_yukle(), A.Durum(), OpenCode()
        aktif = d.v.get("aktif")
        adaylar = adaylari_topla(oc, ayar, aktif)
        for i, a in enumerate(adaylar, 1):
            print(f"s{i} {'*' if a.id == aktif else ' '} {a.id} {a.baslik} — {_kisalt(a.tanim, 90)}")
        k = karar_ver(metin, adaylar, aktif, ayar, oc=oc)
        hedef = next((a.baslik for a in adaylar if a.id == k.hedef), k.hedef)
        print(f"\nKARAR: {hedef} · {k.kaynak} p={k.olasilik:.3f}{' BELİRSİZ' if k.belirsiz else ''} ({k.sure:.2f} sn)")
        return 0
    if komut == "durum":
        d = A.Durum()
        print({k: v for k, v in d.v.items() if k in ("chat_id", "aktif", "kilitli", "offset")} | {"eşleme": len(d.v["mesaj_oturum"])})
        return 0
    print("kullanım: python -m yonlendirici calistir | eslestir | sina <mesaj> | durum | servis")
    return 2


if __name__ == "__main__":
    sys.exit(ana(sys.argv[1:]))
