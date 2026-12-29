"""Onay soruları: her düğme, "Yanıtla" ile yazılan ya da düz yazılan evet/hayır hangi soruya ait?

Soru, `durum.json`daki `bekleyen` kaydıdır; anahtarı kalıcı kimliğidir. Kayıt sorunun metnini, saatini, ilgili işi ve
bağlı iletileri taşır (yeniden başlatmada kaybolmaz). Karar verilince kayıt `kararlar`a geçer: ikinci basış işi yeniden
başlatmaz, verilmiş kararı söyler. Bot belirsiz bir "evet"i tahmin etmez, düğmeyle sorar.
"""

from __future__ import annotations

import re
import time

from .opencode import _maskele
from .telegram import TelegramHata, bol, telegram_duz

KARAR_AZAMI = 300
SORU_AZAMI = 700
HANGI_AZAMI = 8
# tür → (düğme öneki, evet seçimi, hayır seçimi)
_SECIM = {"evet": ("v", "e", "h"), "komut": ("c", "e", "h"), "onay": ("y", "b", "x"), "tam_yetki": ("ty", "v", "x"),
          "izin": ("p", "once", "reject"), "oneri": ("o", "a", "r")}
SORU_TURLERI = frozenset(_SECIM)
_KARAR_ADI = {
    "evet": {"e": "✅ Onaylandı", "h": "❌ Reddedildi"},
    "komut": {"e": "✅ Onaylandı", "h": "❌ Reddedildi", "r": "▶ Çalıştır seçildi", "x": "✖ Vazgeçildi"},
    "onay": {"b": "✅ Tek seferlik onaylandı", "h": "♾ Her zaman onaylandı", "x": "✖ Vazgeçildi"},
    "tam_yetki": {"v": "🔓 Tam yetki verildi", "k": "🔒 Tam yetki geri alındı", "x": "✖ Tam yetki verilmedi"},
    "izin": {"once": "✅ Bir kez izin verildi", "always": "♾ Her zaman izin verildi", "reject": "⛔ Reddedildi",
             "tam": "🔓 İzin ve tam yetki verildi"},
    "oneri": {"a": "✅ Onaylandı", "r": "⛔ Reddedildi"},
}
_KATLA = str.maketrans("çğıöşüâîÇĞİIÖŞÜ", "cgiosuaicgiiosu")
_EVET = frozenset("evet onayliyorum onayla onay onaylandi olur tamam ok okey kabul yap devam 👍 ✅".split())
_HAYIR = frozenset("hayir onaylamiyorum reddet reddediyorum red yapma olmaz vazgec vazgectim istemiyorum iptal 👎 ❌".split())
_DOLGU = frozenset("efendim lutfen et edin edebilirsin tabii tabi veriyorum ediyorum".split())


def evet_hayir(metin: str) -> str | None:
    """Metnin TAMAMI evet ya da hayırdan mı oluşuyor? 'e' / 'h'; başka söz varsa ("evet ama önce…") None."""
    if not isinstance(metin, str) or len(metin) > 60 or "?" in metin:
        return None
    sozler = re.sub(r"[.,!;:\s\ufe0f]+", " ", metin.translate(_KATLA).lower()).split()
    evet, hayir = any(s in _EVET for s in sozler), any(s in _HAYIR for s in sozler)
    if evet == hayir or not all(s in _EVET or s in _HAYIR or s in _DOLGU for s in sozler):
        return None
    return "e" if evet else "h"


def soru_metni(cevap: str) -> str:
    """Yanıtın soruyu taşıyan sonu (soru sonda olur; önceki satırlar neyin sorulduğunu anlatır)."""
    s = _maskele(telegram_duz(cevap or "").strip())
    return s if len(s) <= SORU_AZAMI else "…" + s[-(SORU_AZAMI - 1):]


def _tek_satir(s: str, n: int) -> str:
    s = " ".join((s or "").split())
    return s if len(s) <= n else "…" + s[-(n - 1):]  # soru sondadır


def _saat(t) -> str:
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(t or 0))


class Onaylar:
    def __init__(self, bot):
        self.bot = bot

    @property
    def durum(self):
        return self.bot.durum

    # ------------------------------------------------------------------ kayıt
    def is_bagi(self, sid: str | None) -> dict:
        """Kayda yazılacak ilgili iş (asistan oturumunun kendisi iş değildir)."""
        if not sid or self.bot._asistan_mi(sid):
            return {}
        return {"is_sid": sid, "is_baslik": self.bot.baslik(sid)}

    @staticmethod
    def ileti_bagla(kayit: dict, idler: list[int], metin: str, dugmeler) -> None:
        """Gönderilen iletiyi kayda bağlar (durum kilidi altında): karar iletide gösterilir, uzun metnin her parçasına ve
        ses kaydına yazılan yanıt da bu soruya bağlanır."""
        if kayit.get("tur") in SORU_TURLERI:
            kayit["ileti"], kayit["dugmeler"], kayit["yanit_mid"] = bol(metin)[-1], dugmeler, list(idler[:-1])

    def ses_eklendi(self, bid: str | None, ses_mid: int) -> None:
        with self.durum.kilit:
            k = self.durum.v["bekleyen"].get(bid)
            if k:
                k.setdefault("yanit_mid", []).append(ses_mid)
                self.durum.kaydet()
                return
            r = (self.durum.v.get("kararlar") or {}).get(bid)
            if isinstance(r, dict):
                r.setdefault("iletiler", []).append(ses_mid)
                self.durum.kaydet()

    def not_eklendi(self, bid: str, mid: int, metin: str) -> None:
        """/bekleyen notu: aynı düğmeler bu iletiden de çalışır."""
        with self.durum.kilit:
            k = self.durum.v["bekleyen"].get(bid)
            if k:
                k.setdefault("notlar", []).append({"mid": mid, "metin": metin})
                self.durum.kaydet()

    @staticmethod
    def not_mu(kayit: dict, mid) -> bool:
        return mid is not None and any(n["mid"] == mid for n in kayit.get("notlar") or [])

    @staticmethod
    def _iletiler(k: dict) -> list:
        return [k.get("mesaj_id"), *(k.get("yanit_mid") or []), *(n["mid"] for n in k.get("notlar") or [])]

    def soru(self, k: dict) -> str:
        return str(k.get("soru") or k.get("metin") or k.get("komut") or k.get("ileti") or "")

    def is_adi(self, k: dict) -> str:
        if k.get("is_baslik"):
            return str(k["is_baslik"])
        return self.bot.baslik(k["oturum"]) if isinstance(k.get("oturum"), str) else str(k.get("id") or "")

    def baglam(self, bid: str, k: dict, karar: str = "") -> str:
        """Oturuma giden metne eklenen soru kimliği: hangi soru, ne zaman, hangi iş."""
        satirlar = [f"[Onay kaydı #{bid} — bot ekledi. " + (
            f"Kullanıcının kararı: {karar}. Karar YALNIZ aşağıdaki soruya aittir; başka işe ya da soruya uygulama."
            if karar else "Kullanıcı yukarıdakini aşağıdaki soruya yanıt olarak yazdı; açık bir evet/hayır değil.")]
        satirlar.append(f"Soruluş: {_saat(k.get('t'))}")
        sid = k.get("is_sid") or (k.get("oturum") if not self.bot._asistan_mi(k.get("oturum")) else None)
        if sid:
            satirlar.append(f"İlgili iş: '{k.get('is_baslik') or self.bot.baslik(sid)}' ({sid})")
        soru = self.soru(k)
        satirlar.append(f"Soru: «{soru[-SORU_AZAMI:]}»]" if soru else "Soru metni kayıtlı değil (eski sürümden kalan soru).]")
        return "\n\n" + "\n".join(satirlar)

    # ------------------------------------------------------------------ karar
    def kapat(self, bid: str, k: dict, secim: str) -> None:
        """Durum kilidi altında: soru bekleyenlerden kararlara geçer (çağıran diske yazar)."""
        self.durum.v["bekleyen"].pop(bid, None)
        if k.get("tur") not in SORU_TURLERI:
            return
        kararlar = self.durum.v.setdefault("kararlar", {})
        kararlar[bid] = {"karar": _KARAR_ADI[k["tur"]].get(secim, secim), "t": time.time(),
                         "iletiler": [m for m in self._iletiler(k) if m], "soru": self.soru(k)[-300:]}
        if (k["tur"] == "evet" or (k["tur"] == "komut" and not self.bot._komut_dogrudan())
                or (k["tur"] == "tam_yetki" and k.get("kaynak") == "istek")):  # kararı oturuma ileti olarak gider
            kararlar[bid]["iletildi"] = False
        for eski in list(kararlar)[:-KARAR_AZAMI]:
            del kararlar[eski]

    def iletildi(self, bid: str, tamam: bool) -> None:
        with self.durum.kilit:
            r = (self.durum.v.get("kararlar") or {}).get(bid)
            if r and tamam:
                r["iletildi"] = True
                self.durum.kaydet()

    def karar_notu(self, bid: str | None = None, mid=None) -> str | None:
        """Yanıtlanmış sorunun kararı (kimliğiyle ya da iletisiyle); soru yanıtlanmamışsa None."""
        with self.durum.kilit:
            kararlar = self.durum.v.get("kararlar") or {}
            r = kararlar.get(bid) if bid else next((x for x in kararlar.values() if mid in (x.get("iletiler") or [])), None)
            r = dict(r) if r else None
        if not r:
            return None
        s = f"Bu soruyu zaten yanıtladınız: {r.get('karar')} ({_saat(r.get('t'))[-5:]})."
        return s + (" Ama kararın oturuma ulaştığı doğrulanmadı; isteğinizi yeniden yazın." if r.get("iletildi") is False
                    else " Yeniden işlenmedi.")

    def isaretle(self, k: dict, secim: str) -> None:
        """Yanıtlanan iletide (ve /bekleyen notlarında) kararı gösterir, düğmeleri kaldırır."""
        tur = k.get("tur")
        if tur not in SORU_TURLERI:
            return
        ek = f"\n\n→ {_KARAR_ADI[tur].get(secim, secim)} · {_saat(time.time())[-5:]}"
        iletiler = [(n["mid"], n["metin"]) for n in k.get("notlar") or []]
        if tur not in ("izin", "oneri"):  # bu ikisi asıl iletiye sonucu kendisi yazar
            iletiler.insert(0, (k.get("mesaj_id"), k.get("ileti")))
        for mid, metin in iletiler:
            if not mid:
                continue
            try:
                if metin:
                    self.bot.tg.duzenle(self.bot.chat, mid, (metin if len(metin) <= 3500 else "…" + metin[-3500:]) + ek)
                    continue
            except TelegramHata as e:
                self.bot.gunluk("karar iletide gösterilemedi:", e)
            try:
                self.bot.tg.dugme_kaldir(self.bot.chat, mid)
            except TelegramHata:
                pass

    # ------------------------------------------------------------------ yazılı evet / hayır
    def _uygula(self, bid: str, k: dict, karar: str, cq_id, kim, ileti: str = "") -> None:
        """Yazılı kararı düğmeye basılmış gibi işler: tek yol, aynı denetimler."""
        onek, evet, hayir = _SECIM[k["tur"]]
        if k["tur"] == "komut" and self.bot._komut_dogrudan():
            evet, hayir = "r", "x"
        self.bot.geri_cagri({"id": cq_id, "data": f"{onek}|{bid}|{evet if karar == 'e' else hayir}", "from": {"id": kim},
                             "message": {"message_id": k.get("mesaj_id"), "text": ileti}})

    def yazili(self, metin: str, mid: int, rt: dict | None, kim, sesli: bool = False) -> str | None:
        """Yazılan (ya da sesten çözülen) iletiyi açık sorulara bağlar. None: işlendi, asistana gitmez. Metin: iletiye
        eklenecek bağlam (boş olabilir). Düz evet yalnız tek açık soru varsa ve o son sorulansa kendiliğinden bağlanır."""
        karar = evet_hayir(metin)
        if karar == "h":  # araya giren kullanıcı reddi: bekleyen otomatik onay kesilsin
            with self.durum.kilit:
                self.durum.v["oto_onay_sayisi"] = 0
                self.durum.v["son_ileti"] = time.time()
                self.durum.kaydet()
        if rt:
            return self._yanitla_yazilan(karar, metin, mid, rt, kim, sesli)
        if not karar:
            return ""
        acik = self.bot.acik_sorular()
        motor = self.bot.uzak_onay.acik_istekler()
        if not acik and not motor:
            return ""
        if len(acik) == 1 and not motor and acik[0][1]["tur"] == "evet":
            bid, k = acik[0]
            son = self.durum.v.get("son_yanit_ileti")
            araya = self.durum.v.get("araya_giren_t")  # sorudan sonra bot da kullanıcıya bir şey sordu (bitince.py)
            if (self.soru(k) and (not isinstance(son, int) or son <= k["mesaj_id"])
                    and not (isinstance(araya, (int, float)) and araya >= k.get("t", 0))):
                self._uygula(bid, k, karar, ("yazi", mid), kim)
                return None
        self._hangi_sor(acik, motor, karar, metin, mid, sesli)
        return None

    def _yanitla_yazilan(self, karar, metin, mid, rt, kim, sesli) -> str | None:
        rt_mid = rt.get("message_id")
        if karar and self.bot.uzak_onay.bellek_iletisi_mi({"reply_to_message": rt}):
            self.bot._yaz_sessiz("Bu bellek onayı yazıyla verilmez; kendi iletisindeki düğmeye basın. Yazdığınız hiçbir "
                                 "yere iletilmedi.", mid)
            return None
        with self.durum.kilit:
            bid, k = next(((b, dict(x)) for b, x in self.durum.v["bekleyen"].items()
                           if x.get("tur") in SORU_TURLERI and rt_mid in self._iletiler(x)), (None, None))
        if k:
            if not karar:
                return self.baglam(bid, k)
            if sesli and k["tur"] != "evet":  # ses yanlış çözülebilir: komut, izin ve yetki düğmeyle doğrulanır
                self._hangi_sor([(bid, k)], [], karar, metin, mid, sesli)
            else:
                self._uygula(bid, k, karar, ("yazi", mid), kim, str(rt.get("text") or ""))
            return None
        if not karar:
            return ""
        if karar == "h":  # kendiliğinden verilmiş onaya "hayır / iptal / vazgeç": işi durdurabilsin diye asistana gider
            with self.durum.kilit:
                oto = next(((b, dict(x)) for b, x in (self.durum.v.get("kararlar") or {}).items()
                            if x.get("oto") and rt_mid in (x.get("iletiler") or [])), None)
            if oto:
                return (f"\n\n[Onay kaydı #{oto[0]} — bot ekledi. Bu soruyu bot tam yetkiyle kendiliğinden onaylamıştı; "
                        "kullanıcı şimdi REDDETTİ. O işi hemen durdur, yapılanı söyle; geri almak için ayrıca sor.\n"
                        f"Soru: «{oto[1].get('soru') or '?'}»]")
        notu = self.karar_notu(mid=rt_mid)
        if notu:
            self.bot._yaz_sessiz(notu, mid)
            return None
        return ""  # hangi ileti olduğunu isaret.py ekler

    def _hangi_sor(self, acik, motor, karar, metin, mid, sesli) -> None:
        acik = acik[-HANGI_AZAMI:]
        ad = "evet" if karar == "e" else "hayır"
        satirlar = [f"❔ Yazdığınız \"{ad}\" hangisi için? Henüz hiçbirine uygulanmadı."]
        dugmeler, adaylar = [], []
        bid = self.bot.bekleyen_ekle({"tur": "hangi", "karar": karar, "metin": metin, "mid": mid, "sesli": sesli,
                                      "adaylar": adaylar})
        for i, (b, k) in enumerate(acik):
            adaylar.append(b or f"form:{k['fid']}")
            satirlar.append(f"\n{i + 1}. {self.bot.soru_turu(k)} · {_tek_satir(self.is_adi(k), 40)} · {_saat(k.get('t'))[-5:]}\n"
                            f"{_tek_satir(self.soru(k), 250) or '(soru metni kayıtlı değil; eski ileti)'}")
            etiket = f"{i + 1}. soruyu aç" if not b else f"{'✅' if karar == 'e' else '❌'} {i + 1}. soruya {ad}"
            dugmeler.append([{"text": etiket, "callback_data": f"h|{bid}|{i}"}])
        for v in motor:
            from .uzak_onay import istek_adi
            satirlar.append(f"\n🔐 bellek onayı da açık: {_tek_satir(istek_adi(v), 200)}\n(yalnız kendi iletisindeki düğmeyle)")
        dugmeler.append([{"text": "💬 Hiçbiri, asistana ilet", "callback_data": f"h|{bid}|a"},
                         {"text": "✖ Vazgeç", "callback_data": f"h|{bid}|x"}])
        try:
            self.bot.yaz("\n".join(satirlar), yanitla=mid, dugmeler=dugmeler, bidler=[bid])
        except TelegramHata as e:
            self.bot.gunluk("hangi soru iletisi gönderilemedi:", e)

    def hangi_secildi(self, kayit: dict, secim: str, mesaj: dict, cq: dict) -> None:
        ad = "evet" if kayit["karar"] == "e" else "hayır"
        if secim == "x":
            sonuc = "vazgeçildi, hiçbirine uygulanmadı"
        elif secim == "a":
            sonuc = "asistana ileti olarak iletildi"
        else:
            sonuc = f"{int(secim) + 1}. soru seçildi"
        self.bot._duzenle_sessiz(mesaj.get("message_id"), f"❔ \"{ad}\" → {sonuc}.")
        if secim in ("a", "x"):
            self.bot._cevapla(cq["id"], sonuc[:1].upper() + sonuc[1:])
            if secim == "a":
                self.bot.yonlendir(kayit["metin"], kayit["mid"], sesli=bool(kayit.get("sesli")),
                                   onay_baglami="\n\n[Kullanıcı bunun açık onay sorularından hiçbirine ait olmadığını seçti.]")
            return
        aday = kayit["adaylar"][int(secim)]
        if aday.startswith("form:"):
            acildi = self.bot.form_ilet.yeniden_goster(aday[5:])
            self.bot._cevapla(cq["id"], "Soru aşağıda" if acildi else "Bu soru artık geçerli değil.")
            return
        with self.durum.kilit:
            k = dict(self.durum.v["bekleyen"].get(aday) or {})
        if k:
            self._uygula(aday, k, kayit["karar"], cq["id"], (cq.get("from") or {}).get("id"))
        else:
            self.bot._cevapla(cq["id"], self.karar_notu(aday) or "Bu soru artık geçerli değil; bir şey yapılmadı.")
