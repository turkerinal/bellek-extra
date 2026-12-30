"""`/cihaz sifre`: öteki bir cihazın `sudo` parolasını Telegram'dan girmek (bellek S-214, DP-14).

Parola düz iletiyle gelir (kullanıcının açık seçimi). Bot iletiyi okur okumaz siler; parolayı yalnız `bellek cihaz parola-uzak`
sürecinin standart girdisine verir. Asistana, kutuya, durum dosyasına ve günlüğe yazmaz. Silmek yeterli güvence DEĞİLDİR: ileti
Telegram sunucusundan ve telefonun bildiriminden geçmiştir.

Akış: cihaz seç → hesap ve SSH kimliği gösterilir → parola → deneme → kullanıcı Kaydet'e basarsa kayıt. İletiler `Bot.isle`nin EN
BAŞINDA yakalanır: iki cihazlı düzende iletim ham güncellemeyi özel kasa deposuna yazar.
"""

from __future__ import annotations

import json
import os
import re
import secrets
import subprocess
import threading
import time

from .telegram import TelegramHata

ISTEM = "🔐 Parola istemi"  # bu işareti taşıyan bot iletisine yazılan yanıt, akış kapanmış olsa da parola sayılır
ISTEM_SN = 180
KARAR_SN = 170             # bellek tarafı 180 sn bekler
DENEME_SN = 300            # ilk deneme, SSH anahtarı ekleme ve ikinci deneme
KAYIT_SN = 120
SUREN = ("deneniyor", "bitiyor")  # süreç çalışıyor: "vazgeçildi" demek yanlış olabilir
YAZILAN_HAK = 2            # asıl sınırı bellek'in root aracısı tutar (15 dakikada 2 yanlış)
_KOMUT = re.compile(r"/cihaz(?:@\S+)?\s+(?:sifre|parola)(?:\s+(\S[\s\S]*))?")
YAZMA = "Parolayı şimdi yeniden yazmayın (bir dakika daha yazılanı silerim). Baştan: /cihaz sifre"
SONRA_SN = 60              # akış olumsuz bitince alışkanlıkla yeniden yazılan parola asistana gitmesin
BICIM = {"bold", "italic", "underline", "strikethrough", "spoiler", "code", "pre", "text_link", "custom_emoji"}
_HEDEF = re.compile(r"([a-z_][a-z0-9_.-]{0,31}@[A-Za-z0-9][A-Za-z0-9.:%_-]{0,253}?)(?:\s+([0-9]{1,5}))?")


def _satir_json(cikti: str) -> dict | None:
    for s in (cikti or "").splitlines():
        if s.startswith("{"):
            try:
                v = json.loads(s)
            except ValueError:
                continue
            if isinstance(v, dict):
                return v
    return None


class ParolaGiris:
    def __init__(self, bot):
        self.bot = bot
        self.kilit = threading.RLock()
        self.a: dict | None = None  # açık akış; yalnız bellekte

    # ---------------------------------------------------------------- Telegram
    def _gunluk(self, *a) -> None:
        from .bot import gunluk
        gunluk("cihaz parolası:", *a)  # yalnız hata türü ve sabit metin: ileti içeriği asla

    def _yaz(self, metin: str, dugmeler=None):
        try:
            return self.bot.yaz(metin, dugmeler=dugmeler)[0]
        except TelegramHata:
            self._gunluk("ileti gönderilemedi")
            return None

    @staticmethod
    def istem_yaniti(msg: dict) -> bool:
        rt = msg.get("reply_to_message")
        return isinstance(rt, dict) and (rt.get("from") or {}).get("is_bot") is True and ISTEM in str(rt.get("text") or "")

    def _sil(self, msg: dict) -> bool:
        """False: silinemedi ve kullanıcıya söylendi; çağıran "silindi" DEMEZ."""
        for bekle in (0, 1):
            if bekle:
                self.bot.dur_istegi.wait(bekle)
            try:
                self.bot.tg.mesaj_sil(self.bot.chat, msg.get("message_id"))
                return True
            except TelegramHata:
                pass
        self._gunluk("ileti silinemedi")
        self._yaz("⚠️ Yazdığınız iletiyi silemedim. Lütfen onu sohbetten kendiniz silin.")
        return False

    def yarim_kaldi(self, msg: dict) -> None:
        """Öteki cihaz parola iletisini aldı ama işlerken kapandı."""
        self._kullanma(msg, "öteki cihaz parolayı işlerken kesildi; kaydedilip kaydedilmediği bilinmiyor. /cihaz sifre listesinden bakın.")

    def _kullanma(self, msg: dict, neden: str) -> None:
        self._yaz(("İleti silindi ve kullanılmadı: " if self._sil(msg) else "İleti kullanılmadı: ") + neden)

    @staticmethod
    def _bilinen_komut(metin) -> bool:
        from .bot import KOMUTLAR
        return isinstance(metin, str) and metin.startswith("/") and metin[1:].split(None, 1)[:1] != [] \
            and metin[1:].split(None, 1)[0].split("@")[0].lower() in {k for k, _ in KOMUTLAR}

    # ---------------------------------------------------------------- akış durumu
    def _bekle_yaz(self, bitis: float | None) -> None:
        """Bot parola beklerken yeniden başlarsa ardından yazılan parola asistana gitmesin."""
        with self.bot.durum.kilit:
            if bitis is None:
                if self.bot.durum.v.pop("parola_bekle", None) is None:
                    return
            else:
                self.bot.durum.v["parola_bekle"] = bitis
            self.bot.durum.kaydet()

    def _bekleniyordu(self) -> bool:
        t = self.bot.durum.v.get("parola_bekle")
        return isinstance(t, (int, float)) and time.time() < t

    def _guncel(self, n: str) -> dict | None:
        return self.a if self.a and self.a["n"] == n else None

    def _kapat(self, sonra: bool = False) -> None:
        """`sonra`: parola yazılmış ya da yazılmak üzereydi; kısa süre daha yakalanır."""
        with self.kilit:
            a, self.a = self.a, None
            if a:
                if a.get("sayac"):
                    a["sayac"].cancel()
                a["karar"].set()
        self._bekle_yaz(time.time() + SONRA_SN if sonra else None)

    def _asama(self, a: dict, asama: str) -> None:
        """Kilit altında. Yazı beklenen aşamalar süreyle sınırlıdır; süre dolunca kullanıcıya söylenir."""
        a["asama"] = asama
        if a.get("sayac"):
            a["sayac"].cancel()
            a["sayac"] = None
        if asama in ("menu", "hedef", "parola"):
            a["sayac"] = t = threading.Timer(ISTEM_SN, self._sure_doldu, (a["n"], asama))
            t.daemon = True
            t.start()
        self._bekle_yaz(time.time() + {"hedef": ISTEM_SN + 60, "parola": ISTEM_SN + 60, "deneniyor": 120}[asama] if asama in ("hedef", "parola", "deneniyor") else None)

    def _sure_doldu(self, n: str, asama: str) -> None:
        with self.kilit:
            a = self._guncel(n)
            if not a or a["asama"] != asama:
                return
            self._kapat(sonra=asama != "menu")
        if asama != "menu":
            self._yaz("⌛ Süre doldu; hiçbir şey kaydedilmedi. Artık parola yazmayın (bir dakika daha yazılanı silerim). Yeniden başlatmak için: /cihaz sifre")

    # ---------------------------------------------------------------- iletiler
    def yakala(self, u: dict) -> bool:
        """True: ileti bu akışındır; hiçbir yere iletilmez. Kendi hatasını da yutar: çağıranın günlüğüne iz düşmesin."""
        msg = u.get("message")
        if not isinstance(msg, dict) or not self.bot._sahibinden(u) or "pinned_message" in msg:
            return False
        from .bot import tr_katla
        metin = msg.get("text")
        m = _KOMUT.fullmatch(tr_katla(metin.strip())) if isinstance(metin, str) else None
        istem = self.istem_yaniti(msg)
        with self.kilit:
            asama = self.a["asama"] if self.a else None
        if not m and not istem:
            if asama == "menu" or asama is None and not self._bekleniyordu():
                return False
            if asama in (None, "bakiliyor", "hedef") and self._bilinen_komut(metin):
                return False  # parola istenmemişken bilinen komut her zamanki gibi çalışır
        try:
            self.bot._kullanici_girdisi()
            self._baslat(msg, m) if m else self._yazi(msg, metin, asama)
        except Exception as e:  # noqa: BLE001 — iz, ileti içeriğini taşıyabilecek bir yere gitmesin
            self._gunluk(type(e).__name__)
            self._sil(msg)
            self._kapat(sonra=True)
            self._yaz(f"⚠️ Parola girişinde hata oluştu; hiçbir şey kaydedilmedi. {YAZMA}")
        return True

    @staticmethod
    def _iptal_mi(metin) -> bool:
        return isinstance(metin, str) and metin.strip().split("@")[0].lower() == "/iptal"

    def _baslat(self, msg: dict, m: re.Match) -> None:
        if m[1]:  # komutla aynı iletiye parola yazılmış olabilir: içeriğe bakılmaz
            self._kullanma(msg, "komutun yanına bir şey yazmayın. Yalnız /cihaz sifre yazın, cihazı düğmeyle seçin.")
            return
        if (msg.get("chat") or {}).get("type", "private") != "private":
            self._yaz("Parola yalnız botla özel sohbette girilir.")
            return
        with self.kilit:
            if self.a and self.a["asama"] in SUREN:
                self._yaz("Önceki parola işleniyor; sonucunu yazacağım. Bitince yeniden başlatın.")
                return
            self._kapat()
            self.a = a = {"n": secrets.token_hex(6), "asama": "bakiliyor", "karar": threading.Event(), "hak": YAZILAN_HAK, "secim": None}
        self.bot._arka_planda(self._listele, a["n"])

    def _yazi(self, msg: dict, metin, asama: str | None) -> None:
        if self._iptal_mi(metin):
            with self.kilit:
                suruyor = self.a and self.a["asama"] in SUREN
                if not suruyor:
                    self._kapat()
            self._yaz("Parola işleniyor, şimdi durdurulamaz; sonucunu yazacağım." if suruyor else "Vazgeçildi; hiçbir şey kaydedilmedi.")
            return
        if asama == "hedef":
            h = _HEDEF.fullmatch(metin.strip()) if isinstance(metin, str) else None
            if h:
                self._sil(msg)  # adres gibi görünen bir parola yazılmış olabilir
                with self.kilit:
                    a = self.a
                    if not a or a["asama"] != "hedef":
                        return
                    self._asama(a, "bakiliyor")
                self.bot._arka_planda(self._hedefle, a["n"], a["ad"], h[1], int(h[2] or 22))
                return
            self._kullanma(msg, "bu bir adres değil. Biçim: kullanıcı@adres (kapı 22 değilse sonuna boşluk ve kapı). "
                      "Vazgeçmek için /iptal")
            return
        if asama != "parola":
            self._kullanma(msg, "şu an parola beklenmiyor. Baştan başlamak için: /cihaz sifre")
            return
        if not isinstance(metin, str) or metin.startswith("/"):
            self._kullanma(msg, "parola düz metin olmalı ve / ile başlamamalı. Öyle bir parolayı bilgisayarda "
                      "`bellek cihaz parola` ile girin. Vazgeçmek için /iptal")
            return
        if any(e.get("type") in BICIM for e in msg.get("entities") or [] if isinstance(e, dict)):
            self._kullanma(msg, "Telegram yazıyı biçimlendirdi (** __ ~~ || ya da ` işaretleri), parola değişmiş olabilir. Biçimsiz yazın ya da "
                                "bilgisayarda `bellek cihaz parola` ile girin.")
            return
        silindi = self._sil(msg)
        with self.kilit:
            a = self.a
            if not a or a["asama"] != "parola":
                return
            self._asama(a, "deneniyor")
            a["hak"] -= 1
        self._yaz(("🗑 Parolayı okudum ve iletiyi sildim. " if silindi else "Parolayı okudum. ") + f"{a['h']['ad']} üzerinde deneniyor…")
        self.bot._arka_planda(self._dene, a, [metin])  # kutu: iş parçacığının argümanı parolayı karar bitene dek tutmasın

    # ---------------------------------------------------------------- düğmeler
    def geri_cagri(self, cq: dict, n: str, secim: str) -> None:
        with self.kilit:
            a = self._guncel(n)
            asama = a and a["asama"]
            tamam = (asama == "menu" and (secim == "x" or secim.isascii() and secim.isdigit() and int(secim) < len(a["cihazlar"]))
                     or asama == "karar" and secim in ("k", "x"))
            if tamam and asama == "karar":
                a["secim"], a["asama"] = secim, "bitiyor"
                a["karar"].set()
            elif tamam and secim == "x":
                self._kapat()
            elif tamam:
                self._asama(a, "bakiliyor")
        self.bot._cevapla(cq["id"], None if tamam else "Bu düğmenin süresi geçti.")
        mid = (cq.get("message") or {}).get("message_id")
        if not tamam:
            self.bot._duzenle_sessiz(mid, "Bu adım kapandı. Yeniden: /cihaz sifre")
        elif secim == "x":
            self.bot._duzenle_sessiz(mid, "Vazgeçildi; hiçbir şey kaydedilmedi.")
        elif secim == "k":
            self.bot._duzenle_sessiz(mid, "Kaydediliyor…")
        else:
            ad = a["cihazlar"][int(secim)]["ad"]
            self.bot._duzenle_sessiz(mid, f"Cihaz: {ad}")
            self.bot._arka_planda(self._hedefle, n, ad)

    # ---------------------------------------------------------------- bellek
    def _sor(self, n: str, *argv: str) -> dict | None:
        """`parola-hedef` yanıtı; olmazsa nedeni söylenir ve akış kapanır."""
        kod, cikti = self.bot.bellek_calistir(["cihaz", "parola-hedef", *argv], self.bot._bellek_dizini())
        y = _satir_json(cikti) if kod == 0 else None
        with self.kilit:
            if not self._guncel(n):
                return None
            if y is not None:
                return y
            self._kapat(sonra=bool(argv))  # cihaz seçilmişti: kullanıcı parolayı yazmak üzere olabilir
        neden = ("bu cihazdaki bellek sürümü Telegram'dan parola girişini desteklemiyor" if "invalid choice" in cikti
                 else (cikti.strip().splitlines() or [""])[-1].removeprefix("bellek cihaz parola-hedef: ") or "bilinmeyen hata")
        self._yaz(f"⚠️ Parola girişi açılamadı: {neden[:500]}")
        return None

    def _listele(self, n: str) -> None:
        y = self._sor(n)
        if y is None:
            return
        c = [x for x in y.get("cihazlar") or [] if isinstance(x, dict) and isinstance(x.get("ad"), str)][:40]
        with self.kilit:
            a = self._guncel(n)
            if not a:
                return
            if c:
                a["cihazlar"] = c
                self._asama(a, "menu")
            else:
                self._kapat()
        if not c:
            self._yaz("Eşleşmiş ya da kayıtlı başka cihaz yok. Eşleşmemiş bir cihazı bilgisayarda `bellek cihaz parola` ile ekleyin.")
            return
        self._yaz("🔐 Hangi cihazın sudo parolası girilecek?", [
            *[[{"text": x["ad"] + (" · parola reddedildi" if x.get("red") else " · kayıtlı" if x.get("kayitli") else ""),
                "callback_data": f"pg|{n}|{i}"}] for i, x in enumerate(c)],
            [{"text": "✖ Vazgeç", "callback_data": f"pg|{n}|x"}]])

    def _hedefle(self, n: str, ad: str, hedef: str | None = None, port: int = 22) -> None:
        y = self._sor(n, ad, *(["--hedef", hedef, "--port", str(port)] if hedef else []))
        if y is None:
            return
        with self.kilit:
            a = self._guncel(n)
            if not a:
                return
            a["ad"] = ad
            if not y.get("hedef"):
                self._asama(a, "hedef")
            elif y.get("degisti"):
                self._kapat()
            else:
                a["h"] = y
        if not y.get("hedef"):
            self._yaz(f"{ad} için kayıtlı adres yok. Parolayı DEĞİL, yalnız hesabı ve adresi yazın: kullanıcı@adres\n(kapı 22 değilse sonuna boşluk "
                      "ve kapı; vazgeçmek için /iptal)")
        elif y.get("degisti"):
            self._yaz(f"⛔ {ad} cihazının SSH kimliği kayıttakinden farklı. Başka bir cihaz onun yerine geçmiş olabilir; parola istenmedi.\n"
                      "Cihazı yeniden kurduysanız parolayı bilgisayarda `bellek cihaz parola` ile yenileyin.")
        else:
            self._istem(n)

    def _istem(self, n: str, on: str = "") -> None:
        with self.kilit:
            a = self._guncel(n)
            if not a:
                return
            h = a["h"]
            self._asama(a, "parola")  # istemden ÖNCE: hızlı yazılan parola da yakalanır
        islem = h.get("eylemler")
        satir = [f"{ISTEM}: {h['ad']}", f"Hesap: {h['hedef']}" + (f" (kapı {h['port']})" if h["port"] != 22 else ""),
                 f"SSH kimliği: {h['parmak']}" + ("" if h.get("tanidik") else "\n⚠️ Bu kimlik ilk kez görülüyor; cihazınkiyle karşılaştırın."),
                 "Ajanın yapabileceği: " + ("bütün işlemler (değişiklikler onayınızla)" if not islem else ", ".join(islem)
                                            + ("" if h.get("kayitli") else " (yalnız okuma; genişletmek için bilgisayarda `bellek cihaz parola`)"))]
        if h.get("dosyada"):
            satir.append("ℹ️ Anahtar kasası yok: mühürlü kayıt yalnız root'un okuduğu dosyada durur.")
        if h.get("yedek"):
            satir.append("ℹ️ Telegram'dan eklenen parola yedeğe girmez.")
        satir += ["", f"Bu hesabın sudo parolasını {ISTEM_SN // 60} dakika içinde yazın. Okur okumaz silerim; yine de Telegram sunucusundan ve "
                      "bildirimlerden geçer. Aracının SSH anahtarı cihazda yoksa bu parolayla eklenir ve kaydetmeseniz de kalır. Vazgeçmek için /iptal"]
        if self._yaz(on + "\n".join(satir), {"force_reply": True, "input_field_placeholder": "sudo parolası"}) is None:
            self._kapat()

    def _dene(self, a: dict, kutu: list[str]) -> None:
        """Tek süreç: dener, Kaydet'i bekler, kaydeder. Mühür yalnız o süreçtedir; süreç ölürse hiçbir şey kalmaz."""
        from .bot import AJAN_ORTAMI
        n, h, p, sayac = a["n"], a["h"], None, None
        vault = self.bot._bellek_dizini()

        def oku(sure: float) -> dict:
            nonlocal sayac
            sayac = threading.Timer(sure, p.kill)
            sayac.daemon = True
            sayac.start()
            try:
                return _satir_json(p.stdout.readline()) or {}
            finally:
                sayac.cancel()

        def yolla(s: str) -> None:
            p.stdin.write(s + "\n")
            p.stdin.flush()
        sonuc, yeniden, kaydediliyor, basarisiz = "", False, False, True
        try:
            p = subprocess.Popen([os.path.join(vault, "bellek"), "cihaz", "parola-uzak"], cwd=vault, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                 stderr=subprocess.DEVNULL, text=True, encoding="utf-8", errors="replace",
                                 env={k: v for k, v in os.environ.items() if k not in AJAN_ORTAMI})
            yolla(json.dumps({**{k: h.get(k) for k in ("ad", "hedef", "port", "host", "eylemler")}, "parola": kutu.pop()}))
            y = oku(DENEME_SN)
            kalan = ("\nAracının SSH anahtarı cihazda kaldı; istemiyorsanız ~/.ssh/authorized_keys içindeki `bellek-cihaz-araci` satırını silin."
                     if y.get("anahtar") else "")
            if y.get("tamam") is not True:
                sonuc = f"❌ Deneme geçmedi, kaydedilmedi: {str(y.get('ileti') or 'bellek yanıt vermedi')[:600]}{kalan}"
                yeniden = y.get("durum") == "parola-red" and a["hak"] > 0
                if not yeniden:
                    sonuc += "\n" + YAZMA
            else:
                son = time.monotonic() + KARAR_SN  # bellek'in süresi yanıtı yazınca başladı; yavaş gönderim de bundan yer
                with self.kilit:
                    self._asama(a, "karar")
                mid = self._yaz(f"✅ {h['ad']}: bağlantı ve yönetici yetkisi tamam. Henüz kaydedilmedi."
                                + (f"\n⚠️ {str(y['ileti'])[:300]}" if y.get("ileti") else "")
                                + (" Kaydedince önceki parola iptal edilir." if h.get("kayitli") else ""),
                                [[{"text": "💾 Kaydet", "callback_data": f"pg|{n}|k"}, {"text": "✖ Vazgeç", "callback_data": f"pg|{n}|x"}]])
                if mid is not None:
                    a["karar"].wait(max(0, son - time.monotonic()))
                with self.kilit:
                    secim, a["asama"] = a["secim"], "bitiyor"
                basarisiz = secim != "x"  # kaydedilmeden biten akışta parola yeniden yazılabilir
                if secim == "k":
                    kaydediliyor = True
                    yolla("kaydet")
                    y = oku(KAYIT_SN)
                    if y.get("durum") == "kaydedildi":
                        basarisiz = False
                        sonuc = f"✅ {h['ad']} parolası mühürlü olarak kaydedildi."
                    elif y:
                        sonuc = f"⚠️ Kayıt tamamlanmadı: {str(y.get('ileti') or '')[:600]}{kalan}\n{YAZMA}"
                elif mid is None:
                    sonuc = f"⚠️ Kaydet düğmesi gönderilemedi; hiçbir şey kaydedilmedi. Yeniden: /cihaz sifre{kalan}"
                elif secim is None:
                    self.bot._duzenle_sessiz(mid, "⌛ Süre doldu; hiçbir şey kaydedilmedi." + kalan)
                elif kalan:
                    sonuc = kalan.strip()
        except (OSError, ValueError) as e:
            self._gunluk(type(e).__name__)
            sonuc = "" if kaydediliyor else "⚠️ Deneme yarıda kaldı; hiçbir şey kaydedilmedi. Yeniden: /cihaz sifre"
        finally:
            if p:
                for f in (p.stdin, p.stdout):
                    try:
                        f.close()
                    except OSError:
                        pass
                try:
                    p.wait(5)
                except subprocess.TimeoutExpired:
                    p.kill()
                    p.wait()
            if not yeniden:
                with self.kilit:
                    if self._guncel(n):
                        self._kapat(sonra=basarisiz)
        if kaydediliyor and not sonuc:
            sonuc = "⚠️ Kaydın sonucu alınamadı; önceki parola iptal edilmiş olabilir. /cihaz sifre listesinden bakın.\n" + YAZMA
        if yeniden:
            self._istem(n, on=sonuc + "\nBir kez daha yazabilirsiniz.\n\n")
        elif sonuc:
            self._yaz(sonuc)
