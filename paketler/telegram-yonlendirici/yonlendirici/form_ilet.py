"""OpenCode formlarını (soru aracı dahil) Telegram'a iletme ve yanıtlama.

Hangi form Telegram'a gelir: oturum (alt ajansa kök oturumu) Telegram'dan açıldıysa ya da son kullanıcı iletisini
bot Telegram adına gönderdiyse. Kullanıcının OpenChamber'da kendi yazdığı sohbetin soruları orada kalır.
Yanıtı yalnız eşleşmiş kullanıcının düğmesi ya da form iletisine "Yanıtla" ile yazdığı metin verir; asistanın ve
iş oturumlarının form yanıtlayacak bir yolu yoktur.
"""

from __future__ import annotations

import math
import threading
import time
from types import SimpleNamespace

from . import cihazlar as CIHAZ
from .cihazlar import CihazHata
from .cli_oturum import CLI_FORM
from .opencode import OpenCodeHata, _maskele
from .telegram import TelegramHata

OTURUM_AZAMI = 300
KAYIT_AZAMI = 200
MESAJ_AZAMI = 3600  # düzenlenen ileti tek parça kalmalı (iki cihaz öneki için de pay)
_KAPANMIS = ("formalreadysettlederror", "formnotfounderror", "sessionnotfounderror")


def alanlar_yap(sorular: list) -> list[dict]:
    """bellek'in yapılı soruları (`bellek soru`, `kutu` işi sonucu) → form alanları."""
    return [{"key": f"q{i}", "title": str(s["soru"]), "required": True, "custom": True,
             "type": "multiselect" if s.get("coklu") else "string",
             "options": [{"value": x, "label": x} for x in s.get("secenekler") or []]}
            for i, s in enumerate(sorular) if isinstance(s, dict) and s.get("soru")]


def _kisa(s: str, n: int) -> str:
    return s if len(s) <= n else s[: n - 1] + "…"


def _metin(v) -> str:
    return _maskele(str(v)) if v is not None else ""


def _gorunur(alanlar: list[dict], yanit: dict) -> list[dict]:
    """`hidden` olmayan ve `when` koşulları tutan alanlar (koşul yalnız görünür bir önceki alana bakabilir)."""
    sonuc, gorulen = [], {}
    for a in alanlar:
        if a.get("hidden"):
            continue
        uyar = True
        for k in a.get("when") or []:
            v = gorulen.get(k.get("key"))
            esit = k.get("value") in v if isinstance(v, list) else v == k.get("value")
            if esit != (k.get("op") != "neq"):
                uyar = False
        if not uyar:
            continue
        sonuc.append(a)
        if a.get("key") in yanit:
            gorulen[a["key"]] = yanit[a["key"]]
    return sonuc


def _secenekler(a: dict) -> list[dict]:
    return [s for s in a.get("options") or [] if isinstance(s, dict) and "value" in s]


def _metin_kabul(a: dict) -> bool:
    tur = a.get("type")
    if tur in ("number", "integer"):
        return True
    if tur == "string":
        return not _secenekler(a) or bool(a.get("custom"))
    return tur == "multiselect" and bool(a.get("custom"))


def _etiket(a: dict, deger) -> str:
    if isinstance(deger, bool):
        return "Evet" if deger else "Hayır"
    if isinstance(deger, list):
        return ", ".join(_etiket(a, d) for d in deger) or "(boş)"
    for s in _secenekler(a):
        if s["value"] == deger:
            return _metin(s.get("label") or deger)
    return _metin(deger)


def _ad(a: dict) -> str:
    return _metin(a.get("title") or a.get("description") or a.get("key"))


class FormIletici:
    def __init__(self, bot):
        self.bot = bot
        self.kilit = threading.RLock()  # form kayıtları: yoklama iş parçacığı ile düğme/mesaj işleme

    @property
    def durum(self):
        return self.bot.durum

    # ------------------------------------------------------------------ Telegram kaynağı
    def kaynak_kaydet(self, sid: str, mesaj_id: str | None = None, acan: bool = False) -> None:
        """Telegram adına yazılan iletiyi (ve Telegram'dan açılan oturumu) kalıcı olarak işaretler."""
        with self.durum.kilit:
            t = self.durum.v.setdefault("tg_oturum", {})
            r = t.pop(sid, None) or {"acan": False, "m": []}
            r["acan"] = bool(r.get("acan") or acan)
            if mesaj_id and mesaj_id not in r["m"]:
                r["m"] = (r["m"] + [mesaj_id])[-20:]
            t[sid] = r  # sona: en eski kullanılan düşer
            while len(t) > OTURUM_AZAMI:
                del t[next(iter(t))]
            self.durum.kaydet()

    def tohumla(self) -> None:
        """Güncellemeden önce başlamış işler ve yarım kalmış gönderimler."""
        with self.durum.kilit:
            isler = [dict(v) for v in (self.durum.v.get("isler") or {}).values() if isinstance(v, dict)]
            izlenen = [dict(v) for v in (self.durum.v.get("izlenen") or {}).values() if isinstance(v, dict)]
            for r in (self.durum.v.get("formlar") or {}).values():
                if r.get("durum") == "gonderiliyor":  # süreç POST sırasında kesildi; sunucu ikinci yanıtı reddeder
                    r["durum"] = "acik"
        for k in isler + izlenen:
            for j in [k] + [s for s in k.get("sonraki") or [] if isinstance(s, dict)]:
                if isinstance(k.get("sid"), str) and isinstance(j.get("mesaj_id"), str):
                    self.kaynak_kaydet(k["sid"], j["mesaj_id"])

    def _kok(self, sid: str) -> str:
        for _ in range(8):
            ust = self.bot.oc.oturum(sid).get("parentID")
            if not ust:
                break
            sid = ust
        return sid

    def _telegramdan_mi(self, sid: str) -> bool:
        if self.bot._asistan_mi(sid):
            return True
        with self.durum.kilit:
            r = dict((self.durum.v.get("tg_oturum") or {}).get(sid) or {})
        if not r:
            return False
        if r.get("acan"):
            return True
        son = self.bot.oc.mesajlar(sid, 1, tur="user")
        return bool(son) and son[0].get("id") in (r.get("m") or [])

    def _telegram_mid(self, sid: str):
        with self.durum.kilit:
            for ad in ("isler", "takip"):
                k = (self.durum.v.get(ad) or {}).get(sid)
                if isinstance(k, dict) and k.get("mid"):
                    return k["mid"]
            return next((k.get("mid") for k in (self.durum.v.get("izlenen") or {}).values()
                         if isinstance(k, dict) and k.get("sid") == sid), None)

    # ------------------------------------------------------------------ kayıtlar
    @staticmethod
    def _oturum(r: dict):
        return None if r.get("is") else r["sid"]

    def _kayitlar(self) -> dict:
        return self.durum.v.setdefault("formlar", {})

    def acik(self) -> list[dict]:
        with self.durum.kilit:
            return [dict(r) for r in (self.durum.v.get("formlar") or {}).values() if r.get("durum") != "kapandi"]

    def acik_sorular(self) -> list[tuple[None, dict]]:
        """Açık formlar, bot'un öteki açık sorularıyla aynı biçimde."""
        with self.durum.kilit:
            return [(None, {"tur": "form", "fid": f, "oturum": r["sid"], "is_baslik": r.get("baslik"), "mesaj_id": r["mid"],
                            "t": r.get("t", time.time()), "soru": "; ".join(_ad(a) for a in r.get("alanlar") or [])})
                    for f, r in (self.durum.v.get("formlar") or {}).items() if r.get("durum") != "kapandi" and r.get("mid")]

    def yeniden_goster(self, fid: str) -> bool:
        """Açık formu güncel adımı ve düğmeleriyle sohbetin sonuna taşır; eski ileti düğmesiz kalır, ona yazılan yanıt da
        geçerlidir."""
        with self.kilit:
            r = self._kayitlar().get(fid)
            if not r or r.get("durum") != "acik" or not r.get("mid"):
                return False
            eski, (metin, dugmeler) = r["mid"], self._ciz(r)
            try:
                if len(metin) > MESAJ_AZAMI:
                    for i in self.bot.yaz(metin, yanitla=eski, oturum=self._oturum(r)):
                        r["ek"][str(i)] = r["adim"]
                    metin = self._kisa_metin(r)
                r["mid"] = self.bot.yaz(metin, yanitla=eski, dugmeler=dugmeler, oturum=self._oturum(r))[-1]
            except TelegramHata as e:
                self.bot.gunluk("form yeniden gösterilemedi:", e)
                return False
            r["ek"][str(eski)] = r["adim"]
            self._kaydet()
        self.bot._duzenle_sessiz(eski, f"{_kisa(self._ust(r), 500)}\n\n⬇️ Bu soru aşağıda yeniden açıldı.")
        return True

    def _kaydet(self) -> None:
        with self.durum.kilit:
            k = self._kayitlar()
            for fid in [f for f, r in k.items() if r.get("durum") == "kapandi"][:max(0, len(k) - KAYIT_AZAMI)]:
                del k[fid]
            self.durum.kaydet()

    def _bul(self, **kosul) -> tuple[str, dict] | tuple[None, None]:
        with self.durum.kilit:
            for fid, r in self._kayitlar().items():
                if all(r.get(a) == d for a, d in kosul.items()):
                    return fid, r
        return None, None

    def _mesajdan(self, tg_mid) -> tuple[str, dict, int] | None:
        """Telegram iletisi açık bir forma mı ait? (form, kayıt, iletinin ait olduğu adım sürümü)"""
        with self.durum.kilit:
            for fid, r in self._kayitlar().items():
                if r.get("durum") == "kapandi" or r.get("bilgi"):
                    continue
                if r.get("mid") == tg_mid:
                    return fid, r, r["adim"]
                if str(tg_mid) in r.get("ek", {}):
                    return fid, r, r["ek"][str(tg_mid)]
        return None

    # ------------------------------------------------------------------ yoklama
    def tik(self) -> None:
        if not self.bot.chat:
            return
        oc = self.bot.oc
        bekleyen = {f["id"]: f for f in oc.bekleyen_formlar(self.bot.ayar.get("dizinler") or [])
                    if isinstance(f, dict) and f.get("id") and f.get("sessionID") and f.get("fields")}
        with self.durum.kilit:
            bilinen = set(self._kayitlar())
        with self.durum.kilit:
            acik = [(f, dict(x)) for f, x in self._kayitlar().items()]
        for r_fid, r in acik:
            if r.get("durum") == "acik" and r_fid not in bekleyen and not r.get("is"):
                self._kapandi_mi(r_fid, r["sid"])
        for fid, f in bekleyen.items():
            if fid in bilinen:
                continue
            try:
                kok = self._kok(f["sessionID"])
                if self._telegramdan_mi(kok):
                    self._sor(fid, f, kok)
            except OpenCodeHata as e:  # sonraki yoklamada yeniden
                self.bot.gunluk("form yoklaması:", f["sessionID"], e)

    def _kapandi_mi(self, fid: str, sid: str) -> None:
        try:
            d = self.bot.oc.form(sid, fid)
        except OpenCodeHata as e:
            if (e.etiket or "").lower() not in _KAPANMIS:
                return
            d = {}
        state = d.get("state") or {}
        if state.get("status") == "pending":
            return
        with self.kilit:
            r = self._kayitlar().get(fid)
            if not r or r.get("durum") != "acik":
                return
            if state.get("status") == "answered":
                sonuc = "✓ Yanıtlandı." if r.get("denendi") else "✓ Başka yerden yanıtlandı."
            else:
                sonuc = "⌛ Bu soru kapandı (iptal edildi ya da süresi doldu)."
            self._kapat(fid, sonuc)

    def _sor(self, fid: str, f: dict, kok: str) -> None:
        sid = f["sessionID"]
        r = {"sid": sid, "a": self.durum.yeni_kimlik(), "baslik": _metin(self.bot.baslik(kok)), "t": time.time(),
             "alanlar": [a for a in f["fields"] if isinstance(a, dict) and a.get("key")],
             "soru": (f.get("metadata") or {}).get("kind") == "question", "form_basligi": f.get("title") or "",
             "yanit": {}, "gecilen": [], "adim": 0, "ek": {}, "durum": "acik", "mid": None}
        self._yayinla(fid, r, self._telegram_mid(kok), sid)

    def is_sor(self, is_kaydi: dict, yanitla) -> None:
        """Öteki cihazda biten işin soruları; yanıt aynı işi sürdürür."""
        fid = f"is:{is_kaydi['id']}"
        alanlar = alanlar_yap(is_kaydi.get("sorular") or [])
        with self.durum.kilit:
            if not alanlar or fid in self._kayitlar():
                return
        r = {"sid": fid, "is": is_kaydi["id"], "a": self.durum.yeni_kimlik(), "baslik": _metin(is_kaydi.get("baslik")),
             "t": time.time(), "alanlar": alanlar, "soru": True, "form_basligi": "", "yanit": {}, "gecilen": [],
             "adim": 0, "ek": {}, "durum": "acik", "mid": None}
        self._yayinla(fid, r, yanitla, None)

    def _yayinla(self, fid: str, r: dict, yanitla, oturum) -> None:
        r["bilgi"] = any(a.get("type") == "external" for a in r["alanlar"])
        for a in r["alanlar"]:
            if a.get("type") == "multiselect" and isinstance(a.get("default"), list):
                r["yanit"][a["key"]] = list(a["default"])
        metin, dugmeler = self._ciz(r)
        tam = metin
        if len(metin) > MESAJ_AZAMI:
            for i in self.bot.yaz(tam, yanitla=yanitla, oturum=oturum):
                r["ek"][str(i)] = 0
            metin = self._kisa_metin(r)
        r["mid"] = self.bot.yaz(metin, yanitla=yanitla, dugmeler=dugmeler, oturum=oturum)[-1]
        with self.kilit:
            with self.durum.kilit:
                self._kayitlar()[fid] = r
            self._kaydet()
        self.bot.bot_sesi(oturum, self._ses_metni(r), r["mid"], lambda m: self._ses_eklendi(fid, m))

    def _ses_metni(self, r: dict) -> str:
        """Seslendirilecek metin: ilk iletide görünen bütün sorular ve seçenek adları (sonraki adımlar aynı iletide)."""
        satirlar = [f"{self._ust(r)}."]
        for a in r["alanlar"] if r.get("bilgi") else _gorunur(r["alanlar"], r["yanit"]):
            satirlar += [_metin(a[k]) for k in ("title", "description") if a.get(k)]
            if a.get("type") in ("string", "multiselect"):
                satirlar += [f"Seçenek {i}: {_metin(s.get('label') or s['value'])}." for i, s in enumerate(_secenekler(a), 1)]
        return "\n".join(satirlar)

    def _ses_eklendi(self, fid: str, ses_mid: int) -> None:
        """Ses kaydına "Yanıtla" ile yazılan metin de formu yanıtlasın."""
        with self.kilit:
            r = self._kayitlar().get(fid)
            if r and r.get("durum") != "kapandi":
                r["ek"][str(ses_mid)] = 0
                self._kaydet()

    # ------------------------------------------------------------------ çizim
    def _sira(self, r: dict) -> tuple[list[dict], dict | None]:
        gorunur = _gorunur(r["alanlar"], r["yanit"])
        return gorunur, next((a for a in gorunur if a["key"] not in r["gecilen"]), None)

    def _ust(self, r: dict) -> str:
        ust = f"❓ '{r['baslik']}' sizden yanıt bekliyor"
        if r["form_basligi"] and r["form_basligi"] != "Questions":
            ust += f": {_metin(r['form_basligi'])}"
        return ust

    def _kisa_metin(self, r: dict) -> str:
        return f"{_kisa(self._ust(r), 500)}\nSorunun tam metni yukarıda; buradan yanıtlayın."

    def _ciz(self, r: dict) -> tuple[str, list | None]:
        satirlar = [self._ust(r)]
        if r.get("bilgi"):
            for a in r["alanlar"]:
                satirlar += ["", _ad(a)] + ([_metin(a["url"])] if a.get("url") else [])
            return "\n".join(satirlar + ["", "Bu form bir bağlantı açmayı istiyor; OpenChamber'da yanıtlayın."]), None
        gorunur, a = self._sira(r)

        def d(yazi: str, islem: str) -> dict:
            return {"text": _kisa(yazi, 60), "callback_data": f"f|{r['a']}|{r['adim']}.{islem}"}

        geri = [d("⬅️ Geri", "geri")] if r["gecilen"] else []
        if a is None:
            for x in gorunur:
                deger = _etiket(x, r["yanit"][x["key"]]) if x["key"] in r["yanit"] else "(atlandı)"
                satirlar += ["", f"• {_kisa(_ad(x), 200)}", f"  → {_kisa(deger, 500)}"]
            return "\n".join(satirlar), [[d("📨 Gönder", "gonder")], geri] if geri else [[d("📨 Gönder", "gonder")]]
        satirlar.append("")
        if len(gorunur) > 1:
            satirlar.append(f"Soru {gorunur.index(a) + 1}/{len(gorunur)}")
        if a.get("title"):
            satirlar.append(_metin(a["title"]))
        if a.get("description"):
            satirlar.append(_metin(a["description"]))
        tur, dugmeler = a.get("type"), []
        secili = r["yanit"].get(a["key"]) if tur == "multiselect" else None
        secenekler = _secenekler(a)
        if tur == "boolean":
            dugmeler.append([d("Evet", "e"), d("Hayır", "h")])
        elif tur in ("string", "multiselect") and secenekler:
            satirlar.append("")
            for i, s in enumerate(secenekler):
                ad = _metin(s.get("label") or s["value"])
                aciklama = f"\n   {_metin(s['description'])}" if s.get("description") else ""
                satirlar.append(f"{i + 1}. {ad}{aciklama}")
                if tur == "multiselect":
                    dugmeler.append([d(f"{'✅' if s['value'] in (secili or []) else '⬜'} {i + 1}. {ad}", f"t{i}")])
                else:
                    dugmeler.append([d(f"{i + 1}. {ad}", f"s{i}")])
        if tur == "multiselect":
            ozel = [v for v in secili or [] if v not in [s["value"] for s in secenekler]]
            if ozel:
                satirlar += ["", "Yazdıklarınız: " + ", ".join(_metin(v) for v in ozel)]
            satirlar += ["", "Birden çok seçebilirsiniz; bitince ✔️ Tamam."]
            dugmeler.append([d("✔️ Tamam", "tamam")])
        if _metin_kabul(a):
            satirlar += ["", "Kendi yanıtınız için bu iletiyi \"Yanıtla\" ile yazın."]
            dugmeler.append([d("✍️ Yazarak yanıtla", "yaz")])
        alt = list(geri)
        if not a.get("required") and not r["soru"]:
            alt.append(d("⏭ Atla", "atla"))
        if alt:
            dugmeler.append(alt)
        return "\n".join(satirlar), dugmeler

    def _yenile(self, r: dict) -> None:
        metin, dugmeler = self._ciz(r)
        if len(metin) > MESAJ_AZAMI:
            if r.get("tam_adim") != r["adim"]:
                try:
                    for i in self.bot.yaz(metin, yanitla=r["mid"], oturum=self._oturum(r)):
                        r["ek"][str(i)] = r["adim"]
                    r["tam_adim"] = r["adim"]
                except TelegramHata as e:
                    self.bot.gunluk("form metni gönderilemedi:", e)
            metin = self._kisa_metin(r)
        self.bot._duzenle_sessiz(r["mid"], metin, dugmeler)

    def _kapat(self, fid: str, sonuc: str) -> None:
        """self.kilit altında: iletiyi düğmesiz bırakır, yanıt metinlerini durum dosyasından siler."""
        r = self._kayitlar()[fid]
        ozet = ""
        for a in r.get("alanlar") or []:
            ozet += f"\n\n• {_kisa(_ad(a), 300)}"
            if "Yanıtınız" in sonuc and a.get("key") in r["yanit"]:
                ozet += f"\n  → {_kisa(_etiket(a, r['yanit'][a['key']]), 500)}"
        mid = r.get("mid")
        metin = _kisa(f"{self._ust(r)}{ozet}", MESAJ_AZAMI - 200) + f"\n\n{sonuc}"
        with self.durum.kilit:
            self._kayitlar()[fid] = {"sid": r["sid"], "durum": "kapandi", "mid": mid, "sonuc": sonuc}
        self._kaydet()
        if mid:
            self.bot._duzenle_sessiz(mid, metin)

    # ------------------------------------------------------------------ kullanıcı girdisi
    def geri_cagri(self, cq: dict) -> None:
        _, anahtar, islem = ((cq.get("data") or "").split("|") + ["", ""])[:3]
        adim, _, islem = islem.partition(".")
        mid = (cq.get("message") or {}).get("message_id")
        with self.kilit:
            fid, r = self._bul(a=anahtar)
            if not r or r.get("mid") != mid:
                kapanan = self._bul(mid=mid, durum="kapandi")[1]
                self.bot._cevapla(cq["id"], _kisa(f"Bu soru artık geçerli değil. {(kapanan or {}).get('sonuc') or ''}".strip(), 190))
                return
            if r["durum"] != "acik" or adim != str(r["adim"]):
                self.bot._cevapla(cq["id"], "Bu seçim artık geçerli değil.")
                return
            gorunur, a = self._sira(r)
            tur = (a or {}).get("type")
            secenekler = _secenekler(a or {})
            i = int(islem[1:]) if islem[1:].isdigit() else -1
            if islem == "geri" and r["gecilen"]:
                r["gecilen"].pop()
                self._ilerle(fid, r, cq, gonder_tek=False)
            elif islem == "gonder" and a is None:
                self._gonder(fid, r, cq)
            elif a is None:
                self.bot._cevapla(cq["id"], "Geçersiz seçim.")
            elif islem[:1] == "s" and tur == "string" and 0 <= i < len(secenekler):
                self._yanitla_alan(fid, r, a, secenekler[i]["value"], cq)
            elif islem[:1] == "t" and tur == "multiselect" and 0 <= i < len(secenekler):
                secili = list(r["yanit"].get(a["key"]) or [])
                v = secenekler[i]["value"]
                secili.remove(v) if v in secili else secili.append(v)
                r["yanit"][a["key"]] = secili
                self._kaydet()
                self.bot._cevapla(cq["id"])
                self._yenile(r)
            elif islem == "tamam" and tur == "multiselect":
                secili = list(r["yanit"].get(a["key"]) or [])
                az = int(a.get("minItems") or (1 if a.get("required") or r["soru"] else 0))
                cok = a.get("maxItems")
                if len(secili) < az:
                    self.bot._cevapla(cq["id"], f"En az {az} seçin.")
                elif cok is not None and len(secili) > cok:
                    self.bot._cevapla(cq["id"], f"En çok {cok} seçin.")
                else:
                    self._yanitla_alan(fid, r, a, secili, cq)
            elif islem in ("e", "h") and tur == "boolean":
                self._yanitla_alan(fid, r, a, islem == "e", cq)
            elif islem == "atla" and not a.get("required"):
                r["yanit"].pop(a["key"], None)
                r["gecilen"].append(a["key"])
                self._ilerle(fid, r, cq)
            elif islem == "yaz" and _metin_kabul(a):
                self.bot._cevapla(cq["id"], "Yanıtınızı yazın.")
                try:
                    for m in self.bot.yaz(f"✍️ {_kisa(_ad(a), 300)}\nYanıtınızı bu iletiye yazın.", yanitla=r["mid"],
                                          dugmeler={"force_reply": True}, oturum=self._oturum(r)):
                        r["ek"][str(m)] = r["adim"]
                    self._kaydet()
                except TelegramHata as e:
                    self.bot.gunluk("form sorusu gönderilemedi:", e)
            else:
                self.bot._cevapla(cq["id"], "Geçersiz seçim.")

    def metin_yaniti(self, rt_mid, metin: str, mid: int) -> bool:
        """Bir form iletisine "Yanıtla" ile yazılan metin. Açık bir forma ait değilse False (normal yönlendirme)."""
        with self.kilit:
            bulunan = self._mesajdan(rt_mid)
            if not bulunan:
                return False
            fid, r, adim = bulunan

            def soyle(s: str) -> bool:
                self.bot._yaz_sessiz(s, mid, self._oturum(r))
                return True

            if r["durum"] != "acik":
                return soyle("Yanıt şu an gönderiliyor.")
            _, a = self._sira(r)
            if a is None or adim != r["adim"]:
                return soyle("Bu ileti önceki bir soruya ait; formun güncel iletisinden devam edin.")
            if not _metin_kabul(a):
                return soyle("Bu soru yalnız düğmelerle yanıtlanır.")
            deger, hata = self._coz(a, metin.strip())
            if hata:
                return soyle(f"⚠️ {hata}")
            if a.get("type") == "multiselect":
                secili = list(r["yanit"].get(a["key"]) or [])
                r["yanit"][a["key"]] = secili + [deger] if deger not in secili else secili
                self._kaydet()
                self._yenile(r)
                return soyle("Eklendi; bitince ✔️ Tamam.")
            self._yanitla_alan(fid, r, a, deger, None, mid)
            return True

    @staticmethod
    def _coz(a: dict, metin: str):
        if not metin:
            return None, "Boş yanıt."
        tur = a.get("type")
        if tur in ("number", "integer"):
            try:
                v = int(metin) if tur == "integer" else float(metin.replace(",", "."))
            except ValueError:
                return None, "Tam sayı yazın." if tur == "integer" else "Sayı yazın."
            if not math.isfinite(v):
                return None, "Sayı yazın."
            for sinir, kotu, ad in ((a.get("minimum"), lambda s: v < s, "En az"), (a.get("maximum"), lambda s: v > s, "En çok")):
                if isinstance(sinir, (int, float)) and kotu(sinir):
                    return None, f"{ad} {sinir} olmalı."
            return v, ""
        if tur == "string":
            if len(metin) < int(a.get("minLength") or 0):
                return None, f"En az {a['minLength']} karakter yazın."
            if a.get("maxLength") is not None and len(metin) > a["maxLength"]:
                return None, f"En çok {a['maxLength']} karakter yazın."
        return metin, ""

    def _yanitla_alan(self, fid, r, a, deger, cq, mid=None) -> None:
        r["yanit"][a["key"]] = deger
        r["gecilen"].append(a["key"])
        self._ilerle(fid, r, cq, mid=mid)

    def _ilerle(self, fid, r, cq, mid=None, gonder_tek: bool = True) -> None:
        r["adim"] += 1
        gorunur, a = self._sira(r)
        if a is None and len(gorunur) <= 1 and gonder_tek:
            self._gonder(fid, r, cq, mid)
            return
        self._kaydet()
        if cq:
            self.bot._cevapla(cq["id"])
        self._yenile(r)

    def _ilet(self, fid: str, r: dict, yanit: dict) -> None:
        """Bekleyen formda (OpenCode) yanıt forma yazılır. Tur sonu sorusunda (CLI oturumu, öteki cihaz işi) form
        yoktur: yanıt aynı oturuma ya da işe yeni ileti olarak gider ve sonucu olağan biçimde izlenir."""
        if not (r.get("is") or fid.startswith(CLI_FORM)):
            self.bot.oc.form_yanitla(r["sid"], fid, yanit)
            return
        metin = f"Sorularının yanıtı (soruluş {time.strftime('%Y-%m-%d %H:%M', time.localtime(r.get('t')))}, iş '{r['baslik']}'):\n" + "\n".join(f"- {a['title']}: {_etiket(a, yanit[a['key']])}"
                                                     for a in r["alanlar"] if a["key"] in yanit)
        if r.get("is"):
            c = self.bot.kutu_gerek()
            self.bot.is_izle(CIHAZ.surdur(c, CIHAZ.is_bul(CIHAZ.durum(c), r["is"]), metin, anahtar=f"form:{r['is'][-40:]}"))
            return
        if self.bot.oc.form(r["sid"], fid)["state"]["status"] != "pending":
            raise OpenCodeHata("soru kapanmış", "FormAlreadySettledError")
        if not self.bot.teslim(r["sid"], metin, r["mid"], SimpleNamespace(kaynak="form")):
            raise OpenCodeHata("oturuma gönderilemedi")

    def _gonder(self, fid: str, r: dict, cq: dict | None, mid: int | None = None) -> None:
        """self.kilit altında: yanıt tek kez gönderilir; kapanmış forma ikinci yanıtı sunucu da reddeder."""
        yanit = {a["key"]: r["yanit"][a["key"]] for a in _gorunur(r["alanlar"], r["yanit"]) if a["key"] in r["yanit"]}
        r["durum"] = "gonderiliyor"
        r["denendi"] = True
        self._kaydet()
        try:
            self._ilet(fid, r, yanit)
        except (OpenCodeHata, CihazHata) as e:
            if (getattr(e, "etiket", None) or "").lower() in _KAPANMIS:
                self._kapat(fid, "Bu soru zaten yanıtlanmış ya da kapanmış; yanıtınız gönderilmedi.")
                if cq:
                    self.bot._cevapla(cq["id"], "Soru zaten kapanmış.")
                elif mid:
                    self.bot._yaz_sessiz("Bu soru zaten kapanmış; yanıtınız gönderilmedi.", mid, self._oturum(r))
                return
            r["durum"] = "acik"
            r["adim"] += 1
            if r["gecilen"] and (len(_gorunur(r["alanlar"], r["yanit"])) <= 1):
                r["gecilen"].pop()  # tek soru: yeniden yanıtlanabilsin
            self._kaydet()
            if cq:
                self.bot._cevapla(cq["id"], "Gönderilemedi")
            self._yenile(r)
            self.bot._yaz_sessiz(f"⚠️ Yanıt gönderilemedi: {_kisa(str(e), 200)}\nYeniden deneyebilirsiniz.",
                                 mid or r["mid"], self._oturum(r))
            return
        if cq:
            self.bot._cevapla(cq["id"], "Yanıtınız iletildi")
        self._kapat(fid, "Yanıtınız iletildi.")
        if mid:
            self.bot._yaz_sessiz("✓ Yanıtınız iletildi.", mid, self._oturum(r))
