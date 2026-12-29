"""/yetki ekranı: durum üstte, aç/kapat düğmeleri altta; her dokunuş aynı iletiyi yeni durumla günceller.

Yetki veren düğme yalnız ekranın son çizimindeyse, tazeyken ve durum değişmemişken geçerlidir; değilse ekran yenilenir,
yetki verilmez. Kapatma güvenli yöndür: eski ekrandan da hemen uygulanır.
"""

from __future__ import annotations

import re
import time

from .telegram import TelegramHata

ALAN = "yetki_ekranlari"
EKRAN_AZAMI = 10
TAZE_SN = 600  # bu süreden eski ekrandaki "aç" yetki vermez
KISA_DK = (30, 60, 120)
LISTE_AZAMI = 8


def _dk(dakika: int) -> str:
    return f"{dakika} dk" if dakika % 60 else f"{dakika // 60} saat"


class YetkiEkrani:
    def __init__(self, bot):
        self.bot = bot

    def _kayitlar(self) -> dict:
        """durum.kilit altında."""
        d = self.bot.durum.v.get(ALAN)
        if not isinstance(d, dict):
            d = self.bot.durum.v[ALAN] = {}
        return d

    def _ciz(self, sid: str, ozel_dk: int | None = None, bilgi: str = "") -> tuple[str, list, dict]:
        """(metin, düğmeler, ekran kaydı)"""
        b = self.bot
        yetkili = b._tam_yetkililer()
        bitis = yetkili.pop(sid, None)
        diger = sorted(yetkili.items(), key=lambda x: x[1])
        varsayilan = round(b._tam_yetki_saat() * 60)
        sureler = [varsayilan] + [d for d in KISA_DK if d < varsayilan]
        if ozel_dk:
            sureler = [ozel_dk] + [d for d in sureler if d != ozel_dk]
        with b.durum.kilit:
            no = b.durum.yeni_kimlik()
            b.durum.kaydet()
        satirlar = [bilgi, ""] if bilgi else []
        satirlar.append(f"🔓 Bu sohbette tam yetki AÇIK · kalan {b._sure_metni(bitis)}" if bitis
                        else "🔒 Bu sohbette tam yetki KAPALI")
        if diger:
            satirlar.append("\nAçık başka oturumlar:")
            satirlar += [f"• {b.kisalt(b.baslik(k), 40)} · kalan {b._sure_metni(v)}" for k, v in diger[:LISTE_AZAMI]]
            if len(diger) > LISTE_AZAMI:
                satirlar.append(f"• … {len(diger) - LISTE_AZAMI} oturum daha (Hepsini kapat bunları da kapatır)")
        if not bitis:
            satirlar.append("\nAçarsanız bu sohbetin ve bu süre içinde açtığı işlerin sıradan izinleri sorulmaz. Silme, "
                            "yönetici komutu, gizli dosya, yetki ayarı ve tanınmayan komut yine sorulur.")

        def g(dk: int) -> dict:
            return {"text": f"↻ Süreyi {_dk(dk)} yap" if bitis else f"🔓 {_dk(dk)} aç", "callback_data": f"ye|{no}|v{dk}"}

        if bitis:
            dugmeler = [[{"text": "🔒 Bu sohbette kapat", "callback_data": f"ye|{no}|k"}], [g(sureler[0])]]
        else:
            dugmeler = [[g(sureler[0])]]
            if sureler[1:]:
                dugmeler.append([g(d) for d in sureler[1:4]])
        for i, (k, _) in enumerate(diger[:LISTE_AZAMI]):
            dugmeler.append([{"text": f"🔒 Kapat: {b.kisalt(b.baslik(k), 30)}", "callback_data": f"ye|{no}|k{i}"}])
        if len(diger) + bool(bitis) > 1:
            dugmeler.append([{"text": "🔒 Hepsini kapat", "callback_data": f"ye|{no}|h"}])
        return "\n".join(satirlar), dugmeler, {"no": no, "sid": sid, "t": time.time(), "acik": bool(bitis),
                                               "donem": b.durum.v.get("yetki_donem") or 0,
                                               "diger": [k for k, _ in diger[:LISTE_AZAMI]],
                                               "sureler": sureler[:1] if bitis else sureler[:4]}

    def _kaydet(self, mid, kayit: dict) -> None:
        with self.bot.durum.kilit:
            d = self._kayitlar()
            d.pop(str(mid), None)
            d[str(mid)] = kayit
            for eski in list(d)[:-EKRAN_AZAMI]:
                del d[eski]
            self.bot.durum.kaydet()

    def ac(self, sid: str, mid: int, ozel_dk: int | None = None) -> None:
        metin, dugmeler, kayit = self._ciz(sid, ozel_dk)
        idler = self.bot.yaz(metin, yanitla=mid, dugmeler=dugmeler, oturum=sid)
        if idler:
            self._kaydet(idler[-1], kayit)

    def yenile(self, mid, bilgi: str = "") -> None:
        """Var olan iletiyi güncel durumla yeniden çizer (kayıt düzenlemeden önce yazılır: düğme hemen basılabilir)."""
        with self.bot.durum.kilit:
            sid = self.bot.durum.v.get("asistan_sid")
        if not sid or not mid:
            return
        metin, dugmeler, kayit = self._ciz(sid, bilgi=bilgi)
        self._kaydet(mid, kayit)
        self.bot._duzenle_sessiz(mid, metin, dugmeler)

    def geri_cagri(self, cq: dict, no: str, secim: str) -> None:
        """Çağıran, dokunanın yetkili kullanıcı ve sohbetin eşleşmiş sohbet olduğunu denetlemiştir."""
        b = self.bot
        mid = (cq.get("message") or {}).get("message_id")
        with b.durum.kilit:
            e = self._kayitlar().get(str(mid))
            e = dict(e) if isinstance(e, dict) else {}
            asistan = b.durum.v.get("asistan_sid")
        guncel = bool(e) and e.get("no") == no
        if secim == "h":
            kapanan = [s for s in b._tam_yetkililer() if b.tam_yetki_al(s)]
            bilgi = "Hepsi kapatıldı" if kapanan else "Zaten kapalıydı"
        elif secim == "k":
            sid = e.get("sid") or asistan
            bilgi = "Kapatıldı" if sid and b.tam_yetki_al(sid) else "Zaten kapalıydı"
        elif guncel and re.fullmatch(r"k\d", secim) and int(secim[1:]) < len(e.get("diger") or []):
            bilgi = "Kapatıldı" if b.tam_yetki_al(e["diger"][int(secim[1:])]) else "Zaten kapalıydı"
        elif re.fullmatch(r"v\d{1,4}", secim):
            dk = int(secim[1:])
            with b.durum.kilit:  # denetim ve verme tek adımda: çift dokunuş ikinci kez vermez
                e = self._kayitlar().get(str(mid))
                uygun = (isinstance(e, dict) and e.get("no") == no and dk in (e.get("sureler") or [])
                         and 0 <= time.time() - float(e.get("t") or 0) <= TAZE_SN
                         and e.get("sid") == b.durum.v.get("asistan_sid")
                         and bool(b.tam_yetki_bitis(e["sid"])) == e.get("acik")
                         and e.get("donem") == (b.durum.v.get("yetki_donem") or 0))
                if uygun:
                    e["no"] = None
                    b.tam_yetki_ver(e["sid"], dk / 60)
            bilgi = f"Tam yetki açıldı: {_dk(dk)}" if uygun else "Bu ekran eskiydi; yetki verilmedi, ekran yenilendi"
        else:
            bilgi = "Ekran yenilendi"
        b._cevapla(cq["id"], bilgi)
        try:
            self.yenile(mid, "" if bilgi == "Ekran yenilendi" else bilgi + ".")
        except TelegramHata as hata:
            b.gunluk("yetki ekranı yenilenemedi:", hata)
