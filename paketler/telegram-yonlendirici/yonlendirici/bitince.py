"""Süren iş bitince gönderilecek ek işler (`asistan-oc gonder --bitince`).

Kayıtlar botun durum.json'undaki `bitince` alanında durur: {oturum: [kayıt, …]} (yeniden başlatmada kaybolmaz, sıra
korunur). asistan-oc durum.json'a yazmaz; ekleme, iptal ve elle gönderme asistan_isler.jsonl satırıyla bota gelir.

OpenCode'un kendi sırası (`delivery: queue`) tek başına yetmez: iş hata verse de, sonuç kullanıcıya ulaşmadan da
gönderir. Bu yüzden mesajı bot tutar; `queue` yalnız gönderim anında kullanılır (o arada açılan bir tur bölünmesin).
Aynı kimlikle ikinci gönderim yeni mesaj eklemez; bot gönderim sırasında kapansa da mesaj iki kez gitmez.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import time

from . import cihazlar as CIHAZ
from .opencode import OpenCodeHata, hata_ozeti, son_metin

ALAN = "bitince"
AZAMI = 20  # bir oturumda bekleyebilecek ek iş
YARIM_AZAMI = 3  # art arda bu kadar yoklamada tur sonu görünmezse tur yarıda kalmış sayılır
HATA_AZAMI = 5
UZAK_ARALIK_SN = 30
UZAK_IS_RE = re.compile(r"\d{4}-\d{2}-\d{2}-\d{4}-")
BASARILI = (None, "", "succeeded")


def gunluk(*a) -> None:
    from .bot import gunluk as yaz  # bot bu modülü yükler: döngüsel içe aktarma olmasın
    yaz(*a)


def kimlik(sid: str, mid, metin: str) -> str:
    """Asistan aynı ileti için komutu yinelerse aynı kimlik çıkar: ek iş iki kez sıraya girmez."""
    tohum = f"{sid}\0{mid}\0{metin}" if mid else f"{sid}\0{os.urandom(12).hex()}"
    return hashlib.sha256(tohum.encode()).hexdigest()[:8]


def _kisa(s, n: int = 60) -> str:
    s = " ".join(str(s or "").split())
    return s if len(s) <= n else s[:n - 1] + "…"


def _liste(v: dict, sid: str) -> list[dict]:
    d = v.get(ALAN)
    x = d.get(sid) if isinstance(d, dict) else None
    return [k for k in x if isinstance(k, dict) and isinstance(k.get("id"), str)] if isinstance(x, list) else []


def _tumu(v: dict) -> list[dict]:
    d = v.get(ALAN)
    return [k for sid in (d if isinstance(d, dict) else {}) for k in _liste(v, sid)]


def _satir_uygula(v: dict, k: dict) -> tuple[str, dict | None]:
    """Kuyruk satırını `v`ye işler → (sonuç, kayıt). Bot ve (okunmamış satırlar için) asistan-oc aynı kuralı kullanır."""
    tur = k["tur"]
    if tur == "bitince":
        if not isinstance(k.get("sid"), str) or not isinstance(k.get("metin"), str) or not isinstance(k.get("id"), str):
            return "bozuk", None
        if not isinstance(v.get(ALAN), dict):
            v[ALAN] = {}
        liste = v[ALAN][k["sid"]] = _liste(v, k["sid"])
        if any(x["id"] == k["id"] for x in liste):
            return "yinelenen", None
        kayit = {a: k.get(a) for a in ("id", "sid", "baslik", "metin", "mid", "t", "cihaz") if k.get(a) is not None}
        if k.get("sesli_istek"):
            kayit["sesli_istek"] = True
        kayit["evre"] = "bekliyor"
        liste.append(kayit)
        return "eklendi", kayit
    kayit = next((x for x in _tumu(v) if x["id"] == k.get("id")), None)
    if kayit is None:
        return "yok", None
    if kayit["evre"] == "gidiyor":
        return "gidiyor", kayit
    if tur == "bitince-iptal":
        _cikar(v, kayit)
        return "iptal", kayit
    kayit.update(evre="bekliyor", onay=True)  # bitince-gonder: kullanıcı durmuş ek işi bilerek sürdürür
    kayit.pop("neden", None)
    return "sürdürüldü", kayit


def _cikar(v: dict, kayit: dict) -> None:
    kalan = [x for x in _liste(v, kayit["sid"]) if x["id"] != kayit["id"]]
    if kalan:
        v[ALAN][kayit["sid"]] = kalan
    else:
        v[ALAN].pop(kayit["sid"], None)


# ------------------------------------------------------------------------------------------ asistan-oc tarafı (okur)
def gorunum(v: dict, kuyruk) -> tuple[list[dict], set[str]]:
    """(bekleyen ek işler, sonucu henüz iletilmemiş oturumlar): durum.json + botun daha okumadığı kuyruk satırları."""
    v = json.loads(json.dumps({a: v.get(a) or {} for a in (ALAN, "isler", "isler_ofset")}))
    isler = v["isler"] if isinstance(v["isler"], dict) else {}
    surenler = {s for s, i in isler.items() if isinstance(i, dict) and i.get("evre") != "takip"}
    try:
        veri = kuyruk.read_bytes()
    except OSError:
        veri = b""
    ofset = v["isler_ofset"] if isinstance(v["isler_ofset"], int) else 0
    for satir in veri[ofset if ofset <= len(veri) else 0:].splitlines():
        try:
            k = json.loads(satir)
        except ValueError:
            continue
        tur = k.get("tur") if isinstance(k, dict) else None
        if tur in SATIRLAR:
            _satir_uygula(v, k)
        elif tur in ("ac", "gonder") and isinstance(k.get("sid"), str):
            surenler.add(k["sid"])
        elif tur == "durdur":
            surenler.discard(k.get("sid"))
            for x in _liste(v, k.get("sid")):
                x.update(evre="durdu", neden="iş durduruldu")
    return _tumu(v), surenler


SATIRLAR = ("bitince", "bitince-iptal", "bitince-gonder")


def satir(k: dict) -> str:
    durum = {"bekliyor": "iş bitince gidecek", "gidiyor": "gönderiliyor"}.get(k["evre"], f"durdu: {k.get('neden') or '?'}")
    return f"{k['id']} | {durum} | {_kisa(k.get('baslik'), 40)} | {_kisa(k.get('metin'), 80)}"


# ------------------------------------------------------------------------------------------------------ bot tarafı
class Bitince:
    def __init__(self, bot):
        self.bot = bot
        self._uzak_son = float("-inf")

    @property
    def durum(self):
        return self.bot.durum

    def _yaz(self, metin: str, k: dict) -> None:
        self.bot._yaz_sessiz(metin, k.get("mid"))

    def kuyruk_satiri(self, k) -> list[tuple[str, dict]] | None:
        """asistan-oc satırı bu modülünse işler (durum kilidi çağırandadır; kaydı da o yapar)."""
        if not isinstance(k, dict) or k.get("tur") not in SATIRLAR:
            return None
        v = self.durum.v
        sonuc, kayit = _satir_uygula(v, k)
        if sonuc == "eklendi" and isinstance(k.get("izle"), dict):
            self._izlemeye_al(k["sid"], kayit, k["izle"])
        if sonuc == "iptal":
            return [(f"🗑 Bekleyen ek iş iptal edildi: {_kisa(kayit['metin'], 120)}", kayit)]
        if sonuc in ("yok", "gidiyor") and k["tur"] != "bitince":
            return [("ℹ️ Bekleyen ek iş bulunamadı ya da çoktan gönderildi; değişiklik yapılmadı.", k)]
        return []

    def _izlemeye_al(self, sid: str, kayit: dict, izle: dict) -> None:
        """Botun izlemediği süren tur (ör. OpenChamber'da başlamış): sonucu önce kullanıcıya gelsin diye izlenir."""
        v = self.durum.v
        isler = v.setdefault("isler", {})
        eski = isler.get(sid)
        if isinstance(eski, dict) and (eski.get("evre") != "takip" or izle.get("evre") == "takip"):
            return
        if any(isinstance(i, dict) and i.get("sid") == sid for i in (v.get("izlenen") or {}).values()):
            return  # yanıtı zaten doğrudan Telegram'a gelecek
        ortak = {"sid": sid, "baslik": kayit.get("baslik") or "", "mid": kayit.get("mid"), "basla": time.time()}
        if izle.get("evre") == "takip":
            saat = float(self.bot.ayar.get("takip_saat", 6) or 0)
            if saat > 0:
                isler[sid] = {**ortak, "evre": "takip", "bakilan_idle": izle.get("bakilan_idle"), "ilet_hata": 0,
                              "takip_bitis": time.time() + saat * 3600}
        elif isinstance(izle.get("mesaj_id"), str):
            isler[sid] = {**ortak, "evre": "bekliyor", "mesaj_id": izle["mesaj_id"], "metin": str(izle.get("metin") or ""),
                          "gonderim_ms": float(izle.get("gonderim_ms") or 0)}

    def durdur(self, sid: str, neden: str) -> None:
        """Süren iş olağan bitmedi: bekleyenler gönderilmez, silinmez; kullanıcı karar verir."""
        with self.durum.kilit:
            liste = [k for k in _liste(self.durum.v, sid) if k["evre"] != "durdu"]
            for k in liste:
                k.update(evre="durdu", neden=neden)
                k.pop("onay", None)
            if liste:
                self.durum.kaydet()
        if liste:
            self._yaz(f"⏸ '{_kisa(liste[0].get('baslik'))}': {neden}. Bekleyen {len(liste)} ek iş gönderilmedi:\n"
                      + "\n".join(f"• {_kisa(k['metin'], 120)}" for k in liste)
                      + "\nSürdürmek için \"ek işi gönder\", silmek için \"ek işi iptal et\" yazın; /calisan içinden de iptal "
                      "edebilirsiniz.", liste[0])
            with self.durum.kilit:  # bu iletiye yazılan düz "evet" daha eski bir onay sorusuna kendiliğinden bağlanmasın
                self.durum.v["araya_giren_t"] = time.time()
                self.durum.kaydet()

    def tik(self) -> None:
        with self.durum.kilit:
            adaylar = [[k for k in _liste(self.durum.v, sid) if k["evre"] != "durdu"] for sid in self.durum.v.get(ALAN) or {}]
            siradaki = [dict(liste[0]) for liste in adaylar if liste]
        uzak = [k for k in siradaki if k.get("cihaz")]
        for k in siradaki:
            if self.bot.dur_istegi.is_set():
                return
            if k.get("cihaz"):
                continue
            try:
                if k["evre"] == "gidiyor" or self._hazir(k):
                    self._gonder(k)
            except OpenCodeHata as e:
                if e.etiket == "SessionNotFoundError":
                    self.durdur(k["sid"], "oturum artık yok")
                else:
                    gunluk("bekleyen ek iş:", k["sid"], e)
        if uzak and time.monotonic() - self._uzak_son >= UZAK_ARALIK_SN:
            self._uzak_son = time.monotonic()
            try:
                self._uzak(uzak)
            except CIHAZ.CihazHata as e:
                gunluk("bekleyen ek iş (öteki cihaz):", e)

    def _isaretle(self, k: dict, **alanlar) -> None:
        with self.durum.kilit:
            for x in _liste(self.durum.v, k["sid"]):
                if x["id"] == k["id"]:
                    x.update(alanlar)
                    self.durum.kaydet()

    def _sonuc_yolda(self, sid: str) -> bool:
        """Süren işin sonucu (ya da asistanın o sonuç özeti) kullanıcıya henüz ulaşmadı mı?"""
        with self.durum.kilit:
            iz = (self.durum.v.get("isler") or {}).get(sid)
            return (isinstance(iz, dict) and iz.get("evre") != "takip") or any(
                isinstance(i, dict) and sid in (i.get("sid"), i.get("kaynak_is"))
                for i in (self.durum.v.get("izlenen") or {}).values())

    def _hazir(self, k: dict) -> bool:
        oc, sid = self.bot.oc, k["sid"]
        if oc.izinler(sid) or oc.formlar(sid):
            if not k.get("soruldu"):
                self._isaretle(k, soruldu=True)
                self._yaz(f"⏸ '{_kisa(k.get('baslik'))}' sizden yanıt bekliyor; bekleyen ek iş, siz yanıtlayıp iş bitince "
                          f"gidecek: {_kisa(k['metin'], 120)}", k)
            return False
        if self._sonuc_yolda(sid) or self._calisiyor(sid):
            return False
        if k.get("onay"):
            return True
        if oc.gelen_kutusu(sid):  # oturuma ulaşmış ama daha okunmamış bir mesaj önce işlensin
            return False
        son = [m for m in oc.mesajlar(sid, 30) if m.get("type") in ("idle", "assistant", "user")]
        if son and son[0]["type"] != "idle":  # çalışmıyor ama tur sonu da yok
            n = int(k.get("yarim") or 0) + 1
            self._isaretle(k, yarim=n)
            if n >= YARIM_AZAMI:
                self.durdur(sid, "süren iş yarıda kalmış görünüyor")
            return False
        if not son:
            return True
        with self.durum.kilit:
            iz = (self.durum.v.get("isler") or {}).get(sid)
            if isinstance(iz, dict) and iz.get("bakilan_idle") != son[0].get("id"):
                return False  # arka plan turunun sonucu daha iletilmedi
        neden = self._engel(son)
        if neden:
            self.durdur(sid, neden)
            return False
        return True

    @staticmethod
    def _engel(son: list[dict]) -> str:
        from .bot import onay_sorusu, son_komut, tam_yetki_istegi
        if son[0].get("outcome") == "interrupted":
            return "iş durduruldu"
        asistan = son[1] if len(son) > 1 and son[1]["type"] == "assistant" else {}
        metin = son_metin(asistan) if asistan else ""
        if son[0].get("outcome") not in BASARILI or hata_ozeti(son[0]) or (asistan and hata_ozeti(asistan)):
            return "iş hatayla bitti"
        if metin and (onay_sorusu(metin) or son_komut(metin) or tam_yetki_istegi(metin)):
            return "iş sizden onay ya da yanıt istiyor"
        return ""

    def _calisiyor(self, sid: str) -> bool:
        """Oturumun kendisi ya da arka planda çalışan bir alt ajanı."""
        from .asistan_cli import _calisan_kokler
        oc = self.bot.oc
        if hasattr(oc, "calisiyor") and oc.calisiyor(sid):
            return True
        return sid in _calisan_kokler(oc, set(oc.calisanlar()))

    def _gonder(self, k: dict) -> None:
        from .cli_oturum import _kimlik
        sid = k["sid"]
        with self.durum.kilit:
            g = next((x for x in _liste(self.durum.v, sid) if x["id"] == k["id"]), None)
            if g is None or g["evre"] == "durdu":
                return  # bu arada iptal edildi
            g["evre"] = "gidiyor"
            g.setdefault("mesaj_id", _kimlik("msg_"))
            g.setdefault("gonderim_ms", time.time() * 1000)
            self.durum.kaydet()  # kimlik gönderimden ÖNCE diske yazılır: yeniden başlayan bot aynı kimliği kullanır
            k = dict(g)
        try:
            mesaj = self.bot.oc.gonder(sid, k["metin"], k["mesaj_id"], teslim="queue")
        except OpenCodeHata as e:
            if e.etiket == "SessionNotFoundError":
                raise
            n = int(k.get("hata") or 0) + 1
            self._isaretle(k, hata=n)
            gunluk("bekleyen ek iş gönderilemedi:", sid, e)
            if n >= HATA_AZAMI:
                self._isaretle(k, hata=0)
                self.durdur(sid, "ek iş oturuma iletilemedi")
            return
        yeni = {"sid": sid, "baslik": k.get("baslik") or "", "mesaj_id": mesaj["id"], "metin": k["metin"],
                "gonderim_ms": k["gonderim_ms"], "basla": time.time(), "evre": "bekliyor", "mid": k.get("mid")}
        if k.get("sesli_istek"):
            yeni["sesli_istek"] = True
        with self.durum.kilit:
            _cikar(self.durum.v, k)
            isler = self.durum.v.setdefault("isler", {})
            eski = isler.get(sid)
            if isinstance(eski, dict) and eski.get("evre") != "takip":
                eski.setdefault("sonraki", []).append(yeni)
            else:
                isler[sid] = yeni
            self.bot.form_ilet.kaynak_kaydet(sid, mesaj["id"], acan=False)
            self.durum.kaydet()
        self._yaz(f"▶️ Bekleyen ek iş gönderildi: {_kisa(k.get('baslik'))}\n{_kisa(k['metin'], 120)}", k)

    def _uzak(self, kayitlar: list[dict]) -> None:
        """Öteki cihazın işi: bitip sonucu Telegram'a yazıldıktan sonra kutudan devam işi açılır."""
        c = self.bot.kutu_gerek()
        d = CIHAZ.durum(c)
        for k in kayitlar:
            sid = k["sid"]
            try:
                r = CIHAZ.is_bul(d, sid)
            except CIHAZ.CihazHata:
                self.durdur(sid, "iş öteki cihazın kaydında yok")
                continue
            if r["durum"] not in CIHAZ.SON_DURUMLAR:
                continue
            with self.durum.kilit:
                kay = (self.durum.v.get("kutu_mesaj") or {}).get(sid) or {}
            if not r.get("soylendi") and kay.get("durum") != r["durum"]:
                continue  # sonuç daha kullanıcıya yazılmadı
            if not k.get("onay") and k["evre"] != "gidiyor" and (r["durum"] != "bitti" or r.get("sorular")):
                self.durdur(sid, "iş sizden yanıt bekliyor" if r.get("sorular") else
                            f"iş olağan bitmedi ({CIHAZ.DURUM_ADI.get(r['durum'], r['durum'])})")
                continue
            with self.durum.kilit:
                g = next((x for x in _liste(self.durum.v, sid) if x["id"] == k["id"]), None)
                if g is None or g["evre"] == "durdu":
                    continue
                g["evre"] = "gidiyor"
                self.durum.kaydet()
            try:  # aynı anahtar kutuda ikinci iş açmaz
                j = self.bot.is_izle(CIHAZ.surdur(c, r, k["metin"], anahtar=f"bitince:{k['id']}"))
            except CIHAZ.CihazHata as e:
                n = int(k.get("hata") or 0) + 1
                self._isaretle(k, hata=n)
                gunluk("bekleyen ek iş öteki cihaza verilemedi:", e)
                if n >= HATA_AZAMI:
                    self._isaretle(k, hata=0)
                    self.durdur(sid, "ek iş öteki cihaza verilemedi")
                continue
            with self.durum.kilit:
                _cikar(self.durum.v, k)
                kalan = self.durum.v[ALAN].pop(sid, None) or []  # sonrakiler yeni açılan devam işini bekler
                if kalan:
                    self.durum.v[ALAN][j["id"]] = [{**x, "sid": j["id"]} for x in kalan]
                self.durum.kaydet()
            self._yaz(f"▶️ Bekleyen ek iş {r['yapan_ad']} cihazına verildi: {_kisa(k['metin'], 120)}", k)

    # --- /calisan
    def panel(self) -> tuple[str, list]:
        with self.durum.kilit:
            tum = [dict(k) for k in _tumu(self.durum.v)]
        if not tum:
            return "", []
        satirlar = [f"⏳ Bekleyen ek işler ({len(tum)})"]
        for n, k in enumerate(tum[:8], 1):
            not_ = "iş bitince gidecek" if k["evre"] == "bekliyor" else "gönderiliyor" if k["evre"] == "gidiyor" else f"⏸ {k.get('neden')}"
            satirlar.append(f"{n}) {_kisa(k['metin'], 60)}\n   {_kisa(k.get('baslik'), 40)} · {not_}")
        if len(tum) > 8:
            satirlar.append(f"… {len(tum) - 8} tane daha")
        d = [{"text": f"✖️ Ek iş {n} iptal", "callback_data": f"bi|{k['id']}"} for n, k in enumerate(tum[:8], 1)
             if k["evre"] != "gidiyor"]
        return "\n".join(satirlar), [d[i:i + 2] for i in range(0, len(d), 2)]

    def iptal(self, kid: str) -> str:
        with self.durum.kilit:
            sonuc, _ = _satir_uygula(self.durum.v, {"tur": "bitince-iptal", "id": kid})
            if sonuc == "iptal":
                self.durum.kaydet()
        return "Ek iş iptal edildi" if sonuc == "iptal" else "Ek iş çoktan gönderildi ya da iptal edildi"
