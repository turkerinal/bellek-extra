"""Telegram ↔ OpenCode asistanı: tek sohbet kanalı, tek asistan oturumu; asistan iş oturumlarını yönetir."""

from __future__ import annotations

import collections
import fcntl
import hashlib
import hmac
import json
import math
import os
import re
import secrets
import selectors
import signal
import subprocess
import sys
import tempfile
import threading
import time
import traceback
from pathlib import Path

from . import ayar as A
from . import golge as GOLGE
from . import cihazlar as CIHAZ
from . import kademe as KD
from . import kota as KOTA
from . import nobet as NOBET
from . import pano as PANO
from . import ses as SES
from . import uzun_ses as UZUN_SES
from .asistan_cli import KUYRUK_ADI, evren_saglayicilari
from .karar import Karar
from .arka_uc import (Bilesik, agy_suz, arka_uc_adi, asistan_modeli, calisan_oturumlar, etkin_arka_uclar,
                      oturum_arka_ucu, sohbet_modeli)
from .opencode import (OpenCode, OpenCodeHata, ServisHata, _maskele, efor_duzelt, hata_ozeti, is_durumu,
                       oturum_calisiyor_mu, son_etkinlik, son_metin, ucretsiz_model)
from .telegram import DOSYA_AZAMI_BAYT, DosyaCokBuyuk, IndirmeHatasi, Telegram, TelegramHata, bol, telegram_duz
from . import agy_kafes
from .bitince import Bitince
from .form_ilet import FormIletici
from .isaret import Isaretler, ayikla
from .onay import SORU_TURLERI, Onaylar, soru_metni
from .yetki_ekran import YetkiEkrani
from .suzgec import hassas_izin as _hassas_izin, soru_siradan
from .parola_giris import ParolaGiris
from .uzak_onay import TARAMA_ARALIK_SN, UzakOnay, istek_adi

YARDIM = """Mesajlarınızı asistan alır. Sizin adınıza bir iş oturumu açar ya da süren bir oturuma yazar, iş bitince sonucu kısaca bildirir.

İpuçları:
• Bir iletiye "Yanıtla" ile yazarsanız asistan hangi işle ilgili olduğunu görür.
• Çalışan asistanı durdurmak için "dur" yazın (bir iş iletisine yanıt olarak yazarsanız o iş durur).
• Sesli mesaj da gönderebilirsiniz.
• İzin, onay ve iş sorularının (form) hepsi düğmeyle gelir; kaçırdıysanız /bekleyen yazın.
• bellek'in onayları da (uzak onay açıksa) düğmeyle, geri alınamaz işlerde PIN tuş takımıyla buradan verilir: /yardim uzak

Komutlar:
/aktif — asistan oturumu, modeli ve eforu
/son — asistanın son yanıtı ve çalışıp çalışmadığı
/calisan — şu an çalışan işler (sayfalı)
/cihaz [ad iş] — varsayılan cihaz menüsü; işi seçtiğiniz cihaza verir
/cihaz sifre — öteki cihazın sudo parolasını girin: denenir, Kaydet derseniz mühürlü saklanır
/bekleyen — yanıt bekleyen izin, onay ve iş soruları
/model [sağlayıcı/model [efor]] — asistanın modelini değiştirir
/efor [seviye] — asistanın düşünme seviyesini değiştirir
/yetki — tam yetki ekranı: durumu gösterir, düğmeyle açar ya da kapatır
/ses [ac | kapat] — kalıcı sesli yanıt modu (düğmeli menü)
/kota — Kota göstergesi
/pano — güncel bellek durumu (model çağırmaz)
/oneriler — bellek'in açık önerileri (Onayla / Reddet)
/kademe — iş modelleri: hafif, orta, güçlü; öneriler
/yardim [konu] — bu yardım

Ayrıntı için: /yardim izin · /yardim komut · /yardim yetki · /yardim ses · /yardim uzak · /yardim pano"""

YARDIM_KONULARI = {
    "pano": """📊 Bellek panosu

/pano ile güncel durumu, Açık, Eski ve Çözülen sayaçlarını, öneri sayısını, bayat kayıt oranını ve senkron durumunu görebilirsiniz. “—” veri yok veya tanınmıyor demektir.

Botun bellek_vault ayarında güvenilir kasanızı belirtin. Bot kayıt metinlerini paylaşmaz ve model çağırmaz.""",
    "izin": """🔐 İzin soruları

Bir iş oturumu komut çalıştırmak ya da dosya yazmak isterse size düğmeyle sorulur:
• ✅ Bir kez — yalnız bu isteğe izin
• ♾ Her zaman — benzer isteklere izin (Bash'te aynı komut önekine, dosyada aynı yola)
• ⛔ Reddet — izin yok
• 🔓 İzin ver + tam yetki — izin verir ve o sohbete süreli tam yetki açar

Yanıt vermediğiniz sorular bir gün geçerlidir. Sorular sohbette kaybolduysa /bekleyen yazın: her birinin altına bir not düşer, nota dokununca soruya gidersiniz.""",
    "komut": """▶ Komut onayı

Bir oturumun yanıtı çalıştırılacak bir komutla biterse altında ✅ Onayla / ❌ Reddet çıkar. Onaylarsanız komut isteyen oturuma iletilir; oturum komutu kendi kabuğunda çalıştırır ve çıktısı size döner. Reddederseniz oturuma çalıştırmaması söylenir.

Asistan "onaylıyor musun?" gibi evet/hayır sorusu sorarsa da düğme çıkar. Düğmeler bir kez çalışır.""",
    "yetki": """🔓 Tam yetki

Tam yetki açık olan sohbette izin istekleri size sorulmadan onaylanır ve kısa bir "Otomatik izin" notu düşer.

/yetki yazın ya da menüden seçin: açık mı, ne kadar süresi kaldı görürsünüz; süre düğmesiyle açar, kapat düğmesiyle hemen kapatırsınız. Yazmanız gerekmez.

Yazmak isterseniz: /yetki kapat · /yetki hepsini kapat · /yetki 45dk (15 dk – 24 sa; ekran o süreyle açılır, düğmeyle onaylarsınız)

Yetki bu sohbeti ve yetki açıkken asistanın açtığı işleri kapsar; sizin açtığınız sohbetleri kapsamaz. Silme, yönetici komutu, gizli dosya, yetki ayarı ve tanınmayan komut tam yetkide de sorulur.""",
    "ses": """🎤 Sesli mesaj

Sesli mesaj gönderdiğinizde bu makinede metne çevrilir, 🎤 ile size yankılanır ve asistana gider. Sesli başlayan konuşmada yanıt hem metin hem sesli mesaj olarak gelir. Konuşma anlaşılamazsa hiçbir şey gönderilmez; yeniden deneyin ya da yazın.

Yazılı mesajda açıkça sesli yanıt isterseniz ("sesli özetle", "sesli olarak anlat", "sesli oku", "ses at" gibi) o turun yanıtı — iş oturumuna iletilirse iş sonucu özeti de — metne ek olarak yerel TTS ile sesli gelir.

Kalıcı sesli yanıt modu: /ses ac (ya da "bundan sonra hep sesli yanıt ver") ile siz kapatana kadar asistanın her yanıtı ve iş sonucu özetleri sesli de gelir; /ses kapat (ya da "sesli yanıt vermeyi kes") ile kapanır, /ses durumu ve aç/kapat düğmesini gösterir. Kod, uzun adres, anahtar, parmak izi okunmaz; PIN sesle gönderilmez.

Fotoğraf ve dosyalar aktarılmaz; açıklaması varsa yalnız açıklama gider.""",
    "uzak": """📲 Uzak onay (bellek)

bellek bir işlem için onay istediğinde, uzak onay açıksa bellek bu sohbete ✅ Onayla / ❌ Reddet düğmeli bir mesajı kendisi gönderir. Mesajdaki özet kodu masaüstündeki pencereyle aynıdır.

• ❌ Reddet hemen uygulanır.
• Geri alınabilir işlerde ✅ Onayla yeterlidir.
• Geri alınamaz işlerde (root komutu, kalıcı silme, geçmişi değiştiren gönderim) ✅ Onayla'dan sonra bellek bu sohbete rastgele 4 haneli bir kod gönderir. Aynı 4 haneyi yazın ya da kodun altındaki tuş takımından girip ✅ Tamam'a basın. Yazdığınız rakamları siler, asistana ve günlüğe iletmem.
• PIN kurmanız gerekmez. Kod bir kez geçer, 5 dakika yaşar; 3 yanlış denemede istek iptal olur. Kodu kimseyle paylaşmayın.
• Karar verilince bellek kendi mesajını düzenler.

Tam yetki bu onayları hiçbir zaman kendiliğinden vermez. Uzak onayı bellek tarafında kendi terminalinizde `bellek uzak-onay kur` ile açarsınız.""",
}
_YARDIM_ESLERI = {"izinler": "izin", "onay": "komut", "komutlar": "komut", "calistir": "komut",
                  "tam": "yetki", "tamyetki": "yetki", "uzak onay": "uzak", "uzakonay": "uzak", "onay kodu": "uzak", "sesli": "ses", "ses mesaji": "ses"}

KARSILAMA = ("✅ Eşleşme tamam. Bu bot artık yalnız bu hesabı dinliyor.\n\n"
             "Başlamak için bir şey yazın, ör. \"bugün açık işlerim neler?\" ya da \"şu depoda testleri çalıştır\".")


KOMUTLAR = [
    # /yeni bilerek listede yok: varsayılan akış değil, yalnız elle yazılan kaçış kapısı (menüde görünmez).
    ("aktif", "Asistan oturumu, modeli ve eforu"),
    ("son", "Asistanın son yanıtı"),
    ("calisan", "Şu an çalışan oturumlar"),
    ("cihaz", "Devredeki cihaz / işi seçilen cihaza ver"),
    ("bekleyen", "Yanıt bekleyen izin, onay ve iş soruları"),
    ("model", "Asistanın modelini değiştir"),
    ("efor", "Asistanın efor (düşünme) seviyesini değiştir"),
    ("yetki", "Tam yetki: durumu gör, düğmeyle aç / kapat"),
    ("ses", "Kalıcı sesli yanıtı aç / kapat / durum"),
    ("kota", "Kota göstergesi"),
    ("pano", "Güncel bellek panosu"),
    ("oneriler", "Bellek önerileri: onayla / reddet"),
    ("kademe", "İş modelleri: hafif, orta, güçlü; öneriler"),
    ("yardim", "Yardım"),
]

# Telefonda Türkçe harfle yazılan komutlar (/yardım, /çalışan, /öneriler) ve yaygın eş adlar aynı komuta gider.
_KOMUT_ESLERI = {"/help": "/yardim", "/start": "/yardim", "/oneri": "/oneriler",
                 "/bekleyenler": "/bekleyen", "/sorular": "/bekleyen", "/calisanlar": "/calisan", "/sesli": "/ses"}
_TR_KATLA = str.maketrans({"ç": "c", "ğ": "g", "ı": "i", "ö": "o", "ş": "s", "ü": "u",
                           "Ç": "c", "Ğ": "g", "I": "i", "İ": "i", "Ö": "o", "Ş": "s", "Ü": "u"})


def tr_katla(s: str) -> str:
    """Türkçe harfleri ASCII karşılığına indirir ve küçültür (/Yardım → /yardim)."""
    return s.translate(_TR_KATLA).lower()


def dur_istegi_mi(metin: str) -> bool:
    """Metnin tamamı düz "dur" mu? ("dur", "Dur!", "DUR." → True; "durum nedir?", "dur bir dk" → False)."""
    if not isinstance(metin, str) or len(metin) > 60 or "?" in metin:
        return False
    return re.sub(r"[.,!;\s\ufe0f]+", " ", tr_katla(metin)).strip() == "dur"


def _duzenleme_uzakligi(a: str, b: str) -> int:
    onceki = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        simdi = [i]
        for j, cb in enumerate(b, 1):
            simdi.append(min(onceki[j] + 1, simdi[j - 1] + 1, onceki[j - 1] + (ca != cb)))
        onceki = simdi
    return onceki[-1]


def benzer_komut(ad: str) -> str | None:
    """Tanınmayan argümansız komut bilinen tek bir komuta çok yakınsa (bir harf eksik/fazla/yanlış ya da açık bir
    kısaltma) o komutun adı; yoksa None. "/kot" → "kota", "/yardm" → "yardim"."""
    ad = ad.lstrip("/")
    if len(ad) < 3:
        return None
    adlar = [k for k, _ in KOMUTLAR]
    adaylar = {k for k in adlar if _duzenleme_uzakligi(ad, k) <= (1 if len(k) <= 5 else 2)}
    adaylar |= {k for k in adlar if len(ad) >= 3 and k.startswith(ad)}
    return adaylar.pop() if len(adaylar) == 1 else None


def komutlari_kaydet(tg) -> None:
    """Telegram'ın "/" menüsü yalnız kayıtlı komutları gösterir."""
    tg.cagir("setMyCommands", commands=[{"command": k, "description": a} for k, a in KOMUTLAR])


def ref_metni(ref: dict | None) -> str:
    if not ref:
        return "OpenCode varsayılanı"
    v = ref.get("variant")
    return f"{ref.get('providerID')}/{ref.get('id')} · efor: {v if v and v != 'default' else 'varsayılan'}"


def varyantlar(model: dict) -> list[str]:
    """Efor seçenekleri: OpenCode `[{"id": …}]`, CLI modelleri `["low", …]` (eskiden CLI modelinde çöküyordu)."""
    var = model.get("variants") or []
    if isinstance(var, dict):
        var = list(var)
    return [str(v.get("id") if isinstance(v, dict) else v) for v in var
            if (v.get("id") if isinstance(v, dict) else v)]


def gunluk(*a) -> None:
    print(time.strftime("%Y-%m-%d %H:%M:%S"), *a, flush=True)


ESLESTIRME_DENEME, ESLESTIRME_TOPLAM = 5, 20  # gönderen başına / toplam yanlış deneme
SAYFA_BOYU, SAYFA_AZAMI = 100, 20  # yanıt ararken en çok 2000 mesaj geriye gidilir
BEKLEYEN_OMUR_SN = 86400  # bekleyen düğme (komut, izin, onay, model) geçerlilik süresi
CALISAN_BAYAT_SN = 600  # /calisan: busy damgası bundan eskiyse oturum çalışıyor sayılmaz (bayat damga)
CALISAN_AZAMI = 5  # /calisan: bir sayfadaki en çok iş; gerisi sayfa düğmeleriyle
CALISAN_ALT_AZAMI = 3  # /calisan: bir işin altında adıyla gösterilen en çok alt ajan
SON_YANIT_GECMIS = 10  # oturum başına hatırlanan teslim edilmiş yanıt kimliği sayısı
ISLENEN_GUNCELLEME_SINIRI = 200  # yinelenen update_id'leri atlamak için hatırlanan son kimlik sayısı
AG_HATASI_AZAMI_BEKLEME = 5  # sn; Telegram'a ulaşılamayınca yoklamalar arası en uzun ara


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


_GERI_CAGRI_TURU = {"p": "izin", "mp": "mp", "mm": "mm", "me": "me", "ma": "ma", "c": "komut", "o": "oneri",
                    "y": "onay", "v": "evet", "ty": "tam_yetki", "cd": "komut_dur",
                    "h": "hangi", "km": "kademe"}
# Ajan yanıtının sonunda tam yetki istiyorsa (ör. "tam yetki verir misiniz?") düğme çıkar. Yalnız son kısma bakılır:
# yanıtın ortasında geçen "tam yetki" sözü (ör. bir özelliği anlatırken) düğme açmaz.
_TAM_YETKI_RE = re.compile(r"(?<!\w)tam\s+yetki")
# İstek fiili ("verir misiniz", "gerekiyor", "lazım", "istiyorum", "açar mısınız") ya da soru işareti şart;
# olumsuz/bilgi cümlesi ("gerekmiyor", "verildi", "zaten açık", "geri alındı") düğme açmaz.
_TAM_YETKI_ISTEK_RE = re.compile(r"(?<!\w)(?:ver|gerek|lazım|iste|aç)\w*|\?")
_TAM_YETKI_OLUMSUZ_RE = re.compile(r"(?<!\w)(?:gerekm[ei]\w*|lazım\s+değil|verildi\w*|verdi\w*|verilmiş\w*|"
                                   r"alındı\w*|kapat\w*|kapalı|açık|zaten|yok|olmadan|istemiyor\w*|vermiyor\w*)(?!\w)")
TAM_YETKI_PENCERE = 300
TAM_YETKI_AZAMI_SAAT = 24
# Asistanın onay sorusu: kendiliğinden onay yalnız asistan yanıtı bu işaretle bitirdiyse ve soru yasak söz taşımıyorsa.
_OTO_SON_RE = re.compile(r"\[\[\s*onay\s*:\s*otomatik\s*\]\]\s*$", re.I)  # yalnız yanıtın sonundaki işaret geçer
_OTO_ISARET_RE = re.compile(r"[ \t]*\[\[\s*onay\s*:\s*([^\]\n]*?)\s*\]\]", re.I)
OTO_ALT = "✅ Tam yetkiyle onaylandı. Durdurmak için “dur” yazın."
OTO_ONAY_AZAMI = 5  # kullanıcıdan yeni ileti gelmeden art arda en çok bu kadar kendiliğinden onay
KAPSAM_AZAMI = 300
IZIN_SUZGEC = 3  # bekleyen izin kaydının sınıflandığı süzgeç; eski kayıtlar kendiliğinden onaylanmaz
YETKI_YOKLAMA_SN = 5.0  # izleyicisi olmayan tam yetkili oturumda izin yoklama aralığı (alt sınır)
# bellek'in "ajan oturumu" işaretleri: öneri kararı bunlar varken reddedilir. Bot kendi kararını temiz ortamla verir;
# Çalıştır düğmesiyle koşan (ajanın önerdiği) komuta ise BELLEK_AGENT eklenir: o yoldan öneri kanalı açılmaz.
AJAN_ORTAMI = ("CLAUDECODE", "CODEX_SANDBOX", "OPENCODE", "BELLEK_AGENT")
_ONERI_KIMLIGI = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,120}$")
_KOMUT_DILLERI = ("bash", "sh", "shell", "zsh", "console")
_KOMUT_YASAK_RE = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069]")
KOMUT_CIKTI_SINIRI = 64 * 1024
KOMUT_DUR_GECIKME = 5.0  # bu süreden uzun süren Çalıştır komutuna "⏹ Komutu durdur" düğmesi çıkar


class _VeyaOlay:
    """İki olaydan biri kurulduysa kurulu sayılır (komut_calistir yalnız is_set() çağırır)."""

    def __init__(self, *olaylar):
        self.olaylar = olaylar

    def is_set(self) -> bool:
        return any(o.is_set() for o in self.olaylar)


_SORU_EKI_RE = re.compile(r"(?<!\w)m[ıiuü](?:s[ıiuü]n(?:[ıiuü]z)?|y[ıiuü][mz]|d[ıiuü]r)?(?!\w)", re.I)
_SORU_KELIMESI_RE = re.compile(r"(?<!\w)(?:hangi\w*|ne|neden|niye|niçin|nasıl|nere\w*|kaç\w*|kim\w*)(?!\w)|"
                               r"(?<!\w)(?:yoksa|veya|ya da)(?!\w)", re.I)


def _kucuk_tr(metin: str) -> str:
    return metin.replace("İ", "i").replace("I", "ı").lower()


def tam_yetki_istegi(metin: str) -> bool:
    """Yanıtın sonu tam yetki istiyor mu? Son TAM_YETKI_PENCERE karakterde "tam yetki" geçen SON cümle bir istek
    olmalı (istek fiili ya da soru işareti) ve olumsuz/bilgi cümlesi olmamalı."""
    son = _kucuk_tr((metin or "").strip()[-TAM_YETKI_PENCERE:])
    cumleler = [c for c in re.split(r"(?<=[.!?])\s+|\n+", son) if _TAM_YETKI_RE.search(c)]
    if not cumleler:
        return False
    c = cumleler[-1]
    return bool(_TAM_YETKI_ISTEK_RE.search(c)) and not _TAM_YETKI_OLUMSUZ_RE.search(c)


_SURE_RE = re.compile(r"^(\d+(?:[.,]\d+)?)\s*(dk|dakika|m|min|sa|saat|s|h)?$")
_KAPAT_SOZLERI = ("kapat", "al", "geri", "iptal", "off")
_HEPSI_SOZLERI = ("hepsi", "hepsini", "tümü", "tümünü", "tumu", "tumunu")


def sure_ayristir(arg: str) -> float | None:
    """"/yetki 30dk", "2sa", "1.5" (birimsiz = saat) → saat; tanınmazsa None. Sınırlama çağırana kalır."""
    m = _SURE_RE.match(_kucuk_tr((arg or "").strip()))
    if not m:
        return None
    try:
        n = float(m.group(1).replace(",", "."))
    except ValueError:
        return None
    if not math.isfinite(n) or n <= 0:
        return None
    return n / 60 if m.group(2) in ("dk", "dakika", "m", "min") else n


def _botsuz(metin: str) -> str:
    """Dışarıdan gelen metindeki bot notu ve onay işareti taklitlerini etkisizleştirir."""
    metin = re.sub(r"\[(?=\s*bot\s+notu)", "(", metin or "", flags=re.I)
    return re.sub(r"\[\[(?=\s*onay)", "[ [", metin, flags=re.I)


_BOT_BASLIK_RE = re.compile(r"\[(?=\s*(?:bot\s+notu|onay\s+kayd|[iıİI]ş\s+sonucu|kullanıcı|sesli\s+mesaj))", re.I)


def _sonuc_temiz(metin: str) -> str:
    """İş sonucu gövdesi: botun kendi yazdığı bütün başlıkların ([Onay kaydı #…], [İŞ SONUCU…) taklidi de bozulur."""
    return _BOT_BASLIK_RE.sub("(", _botsuz(metin))


def onay_sorusu(metin: str) -> bool:
    """Yanıt tek bir evet/hayır sorusuyla mı bitiyor? ("Onaylıyor musun?", "Yeniden başlatayım mı?")

    Son dolu satırın son cümlesine bakılır: "?" ile bitmeli, tam bir soru eki (mı/mi/mu/mü…) taşımalı; seçenekli
    ("X mi yoksa Y mi?", "%10 mu, %20 mi?") ya da soru kelimeli ("hangisi", "ne zaman") sorular sayılmaz.
    """
    satirlar = [s.strip() for s in (metin or "").strip().splitlines() if s.strip()]
    if not satirlar or not satirlar[-1].endswith("?"):
        return False
    cumle = re.split(r"(?<=[.!?])\s+", satirlar[-1])[-1]
    return len(_SORU_EKI_RE.findall(cumle)) == 1 and not _SORU_KELIMESI_RE.search(cumle)


def _sure_kisa(sn: int) -> str:
    dk = max(0, int(sn) // 60)
    return f"{dk} dk" if dk < 60 else f"{dk // 60} sa {dk % 60} dk"


def agy_isleri(ps_cikti: str) -> tuple[list[dict], list[dict]]:
    """`ps -eo pid=,etimes=,args=` çıktısından çalışan agy işleri (görev metni alınmaz: gizli olabilir):
    (agy-alt sarmalayıcıları, doğrudan çalışan agy süreçleri). Sarmalayıcı varsa ikinci liste boştur."""
    sarmal, dogrudan = [], []
    for satir in (ps_cikti or "").splitlines():
        parca = satir.split()
        if len(parca) < 3 or not parca[1].isdigit():
            continue
        sure, argv = _sure_kisa(int(parca[1])), parca[2:]
        adlar = [os.path.basename(a) for a in argv[:2]]
        if "agy-alt" in adlar:
            model = dizin = ""
            for i, a in enumerate(argv[:-1]):
                if a == "-m" and not model:
                    model = argv[i + 1]
                elif a == "-d" and not dizin:
                    dizin = os.path.basename(argv[i + 1].rstrip("/"))
            sarmal.append({"baslik": "agy alt işi", "model": model or "varsayılan model", "dizin": dizin, "sure": sure})
        elif adlar[0] == "agy":
            dogrudan.append({"baslik": "agy (doğrudan)", "model": "", "dizin": "", "sure": sure})
    return sarmal, [] if sarmal else dogrudan


def _agy_ps() -> str:
    try:
        return subprocess.run(["ps", "-eo", "pid=,etimes=,args="], capture_output=True, text=True,
                              timeout=10).stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def son_komut(metin: str) -> str | None:
    """Yanıt bir kabuk kod bloğuyla bitiyorsa (OpenChamber'ın "çalıştırılacak komut" kalıbı) içindeki komut.

    Baştan ileriye doğru çit durumu izlenir: başka bir kod bloğunun (ör. ```python) içindeki metin ```bash
    içerse bile çalıştırılabilir komut sayılmaz. Komut \\n/\\t dışında kontrol karakteri ya da Unicode bidi
    yön değiştirici içeriyorsa gizlenmiş içerik riskine karşı None döner."""
    if not metin:
        return None
    # splitlines() yerine yalnız '\n' ile böl: aksi hâlde '\r' satır ayırıcı gibi gizlenirdi.
    satirlar = metin.rstrip(" \t\n").split("\n")
    if len(satirlar) < 3:
        return None
    acik_dil: str | None = None
    acik_cit: int = 0
    blok_bas: int = -1
    son_blok: tuple[str, int, int] | None = None
    for i, satir in enumerate(satirlar):
        s = satir.strip(" \t")
        if s.startswith("```"):
            cit_boy = len(s) - len(s.lstrip("`"))
            kalan = s[cit_boy:].strip(" \t")
            if acik_dil is None:
                acik_dil = kalan.lower()
                acik_cit = cit_boy
                blok_bas = i + 1
            elif not kalan and cit_boy >= acik_cit:
                son_blok = (acik_dil, blok_bas, i)
                acik_dil = None
                acik_cit = 0
    if acik_dil is not None or son_blok is None or son_blok[2] != len(satirlar) - 1:
        return None
    dil, bas, son = son_blok
    if dil not in _KOMUT_DILLERI:
        return None
    ham = "\n".join(satirlar[bas:son])
    if _KOMUT_YASAK_RE.search(ham):
        return None
    komut = ham.strip(" \t\n")
    return komut or None


def _kuyruga_ekle(kuyruk: collections.deque[bytes], tutulan: int, parca: bytes, sinir: int) -> int:
    if len(parca) >= sinir:
        kuyruk.clear()
        kuyruk.append(parca[-sinir:])
        return sinir
    kuyruk.append(parca)
    tutulan += len(parca)
    while tutulan > sinir:
        fazla = tutulan - sinir
        ilk = kuyruk[0]
        if len(ilk) <= fazla:
            kuyruk.popleft()
            tutulan -= len(ilk)
        else:
            kuyruk[0] = ilk[fazla:]
            tutulan -= fazla
    return tutulan


_ONAY_KOMUTU_RE = re.compile(
    r"^(?:cd\s+[\w./~@+-]+\s*&&\s*)?(?:[\w./~@+-]*/)?bellek\s+commit\s+--onayla(?:\s+[\w./@+-]+)+\s*$")
_ONAY_RET_IZI = "ajan oturumundan reddedildi"
KALICI_ONAY_SINIRI = 50


def onay_adayi(komut: str) -> bool:
    """Komut yalnız `bellek commit --onayla <yol>...` mi (başına isteğe bağlı `cd klasör &&`)? Başka hiçbir şey
    eklenemez: `;`, `|`, `$()` ya da ikinci komut içeren satır aday değildir."""
    return bool(_ONAY_KOMUTU_RE.match((komut or "").strip()))


_ONAY_PARCA_RE = re.compile(r"^(?:cd\s+([\w./~@+-]+)\s*&&\s*)?((?:[\w./~@+-]*/)?bellek)\s+commit\s+--onayla"
                            r"((?:\s+[\w./@+-]+)+)\s*$")


def onay_ikilisi_dogru(komut: str, dizin: str, vault: str) -> bool:
    """Onay komutunun çalıştıracağı `bellek` gerçekten vault'un bellek'i mi? İnsan kanalı ajan ortamını temizler;
    başka klasördeki sahte bir `./bellek` (ya da PATH'teki başka bir bellek) bu ayrıcalıkla çalışmamalı. Yol
    argümanları `-` ile başlayamaz (bayrak enjeksiyonu)."""
    import shutil
    m = _ONAY_PARCA_RE.match((komut or "").strip())
    if not m or not isinstance(dizin, str) or not vault:
        return False
    if any(y.startswith("-") for y in m.group(3).split()):
        return False
    cwd = dizin
    if m.group(1):
        cwd = os.path.join(dizin, os.path.expanduser(m.group(1)))
    ikili = m.group(2)
    if "/" in ikili:
        yol = os.path.join(cwd, os.path.expanduser(ikili))
    else:
        yol = shutil.which(ikili) or ""
    beklenen = os.path.join(os.path.expanduser(vault), "bellek")
    try:
        return bool(yol) and os.path.isfile(yol) and os.path.realpath(yol) == os.path.realpath(beklenen)
    except (OSError, ValueError):
        return False


def onayli_komut(komut: str, kimlik) -> str:
    """Telegram insan kanalı bayraklarını ekler (bellek yalnız ajan ortamı dışında kabul eder)."""
    return f"{komut.strip()} --kanal telegram --kimlik {int(kimlik)}"


def komut_calistir(komut: str, dizin: str, sure: float,
                   dur_istegi: threading.Event | None = None, insan_kanali: bool = False) -> tuple[int | None, str]:
    """Komutu `dizin`de bash ile, girdisiz ve süre sınırıyla çalıştırır; çıktının yalnız son 64 KiB'sini tutar.
    Dönüş: (çıkış kodu | None=zaman aşımı, birleşik stdout+stderr). Zaman aşımında tüm süreç grubu öldürülür."""
    try:
        p = subprocess.Popen(["bash", "-c", komut], cwd=dizin, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                             stderr=subprocess.STDOUT, start_new_session=True,
                             env=({k: v for k, v in os.environ.items() if k not in AJAN_ORTAMI} if insan_kanali
                                  else {**os.environ, "BELLEK_AGENT": "1"}))
    except OSError as e:
        return 127, f"çalıştırılamadı: {type(e).__name__}: {e}"
    kuyruk: collections.deque[bytes] = collections.deque()
    tutulan = 0
    toplam = 0
    zaman_asimi = False
    iptal = False
    son = time.monotonic() + max(0.0, float(sure))
    assert p.stdout is not None
    fd = p.stdout.fileno()
    try:
        with selectors.DefaultSelector() as sel:
            sel.register(fd, selectors.EVENT_READ)
            while True:
                if dur_istegi is not None and dur_istegi.is_set():
                    iptal = True
                    break
                kalan = son - time.monotonic()
                if kalan <= 0:
                    zaman_asimi = True
                    break
                bekle = min(kalan, 0.2) if dur_istegi is not None else kalan
                if not sel.select(timeout=bekle):
                    continue
                parca = os.read(fd, 8192)
                if not parca:
                    break
                toplam += len(parca)
                tutulan = _kuyruga_ekle(kuyruk, tutulan, parca, KOMUT_CIKTI_SINIRI)
        if not zaman_asimi and not iptal:
            try:
                p.wait(timeout=max(0.0, son - time.monotonic()))
            except subprocess.TimeoutExpired:
                zaman_asimi = True
        if zaman_asimi or iptal:
            try:
                os.killpg(p.pid, signal.SIGKILL)
            except OSError:
                try:
                    p.kill()
                except OSError:
                    pass
            try:
                p.wait(timeout=5)
            except subprocess.TimeoutExpired:
                pass
            # Öldürmeden hemen önce boruya düşmüş veri varsa bloklamadan boşalt
            try:
                os.set_blocking(fd, False)
                while True:
                    parca = os.read(fd, 8192)
                    if not parca:
                        break
                    toplam += len(parca)
                    tutulan = _kuyruga_ekle(kuyruk, tutulan, parca, KOMUT_CIKTI_SINIRI)
            except OSError:
                pass
    finally:
        try:
            p.stdout.close()
        except OSError:
            pass
    metin = b"".join(kuyruk).decode("utf-8", errors="replace")
    if toplam > KOMUT_CIKTI_SINIRI:
        boyut = f"{toplam / (1024 * 1024):.1f} MB" if toplam >= 1024 * 1024 else f"{toplam / 1024:.0f} KB"
        metin = f"(çıktının yalnız son 64 KB'si tutuldu; toplam {boyut})\n" + metin
    if zaman_asimi:
        return None, metin + f"\n(zaman aşımı: {sure:g} sn; komut durduruldu)"
    if iptal:
        return None, metin + "\n(komut durduruldu)"
    return p.returncode, metin

# Bu türlerin düğmesi yalnız bağlı olduğu mesajdan çalışır; mesaj kimliği kayda yazılmadıysa da çalışmaz (fail-closed):
# komut çalıştırır, kasa onayı verir, tam yetki açar, OpenCode izni verir ya da bellek önerisini karara bağlar.
FAIL_CLOSED_TURLER = ("komut", "onay", "tam_yetki", "izin", "oneri", "komut_dur", "ma", "hangi", "kademe")
_GERI_CAGRI_LISTESI = {"mp": "saglayicilar", "mm": "modeller", "me": "secenekler"}
_SES_ALANLARI = ("voice", "audio", "video_note")
_EK_ALANLARI = ("photo", "document", "video", "animation", "sticker", "location", "contact", "poll", "venue")
EK_NOTU = "\n\n[Not: kullanıcı Telegram'dan bir ek (fotoğraf/dosya) gönderdi; ek aktarılamadı, yalnız açıklaması bu.]"
SES_NOTU = "\n\n[Sesli mesajdan çevrildi; yazım hataları olabilir.]"
DUGME_AZAMI = 100  # Telegram'ın tek satır içi klavyedeki düğme sınırı
GRUP_SAYFA, MODEL_SAYFA = 10, 20  # /model menüsünde sayfa başına grup ve model düğmesi (kesilmez, sayfalanır)
UCRETSIZ_GRUP = "__ucretsiz__"  # /model menüsünde en üstteki sanal "Ücretsiz" bölümü
CIHAZ_NOTU = "\n\n[Kullanıcı yalnız bu iş için {ad} cihazını seçti: asistan-oc ac --cihaz {ad}]"
KUTU_IZLEME_SN = 7 * 86400  # tek botlu düzende öteki cihaza verilen işin en uzun izlenme süresi
YENI_NOTU = "\n\n[Kullanıcı bunun için açıkça YENİ bir oturum açılmasını istedi]"


def _secim_gecerli(tur: str, kayit: dict, secim: str) -> bool:
    """Düğme verisi kaydın türüne ve seçenek sayısına uyuyor mu (kurcalanmış ya da eski veri)?"""
    ktur = kayit.get("tur")
    if _GERI_CAGRI_TURU.get(tur) != ktur:
        return False
    if ktur == "izin":
        return secim in ("once", "always", "reject", "tam")
    if ktur == "tam_yetki":
        return secim in ("v", "k", "x")
    if ktur == "komut":
        # r/x: eski Çalıştır/Vazgeç düğmeleri; e/h: yeni Onayla/Reddet düğmeleri
        return secim in ("r", "x", "e", "h")
    if ktur == "onay":
        return secim in ("b", "h", "x")
    if ktur == "evet":
        return secim in ("e", "h")
    if ktur == "oneri":
        return secim in ("a", "r")
    if ktur == "komut_dur":
        return secim == "s"
    if ktur == "ma":
        return secim in ("e", "x")
    if ktur == "kademe":
        return secim in (kayit.get("secimler") or ())
    if ktur == "mp" and secim == "k":
        return True
    if ktur == "hangi":
        return secim in ("a", "x") or (secim.isdigit() and int(secim) < len(kayit.get("adaylar") or []))
    if (ktur in ("mp", "mm", "me") and secim == "x") or (ktur == "me" and secim == "d"):
        return True
    if ktur in ("mp", "mm") and (secim == "g" or re.fullmatch(r"s\d{1,3}", secim)):
        return True  # grup menüsüne dönüş ya da sayfa (sayfa sınırı çizimde kırpılır)
    liste = kayit.get(_GERI_CAGRI_LISTESI[ktur]) or []
    return secim.isdigit() and int(secim) < len(liste)


def _son_kisim(s: str, n: int) -> str:
    """Uzun çıktının sonu (hata genellikle sondadır)."""
    return s if len(s) <= n else "…" + s[-(n - 1):]


def _kisalt(s: str, n: int) -> str:
    s = " ".join((s or "").split())
    return s if len(s) <= n else s[: n - 1] + "…"


def _kisalt_satirli(s: str, n: int) -> str:
    """_kisalt'ın satır sonlarını koruyan hali."""
    return s if len(s) <= n else s[:n - 1] + "…"


def _cevap_govdesi(cevap: str, hata: str = "") -> str:
    """İş sonucu / yanıt gövdesi: metin yoksa ya da tur hata ile bittiyse nedeni kısa ve maskeli gösterilir."""
    c = (cevap or "").strip()
    h = (hata or "").strip()
    if c and h:
        return f"{c}\n\n⚠️ Hata: {h}"
    if c:
        return c
    if h:
        return f"(metin yanıtı yok — hata: {h})"
    return "(metin yanıtı yok)"


class _Durdur(BaseException):
    """SIGTERM/SIGINT uzun yoklamayı kesmek için; `except Exception` bloklarına takılmasın diye BaseException."""


def _dosya_izi(yollar) -> tuple:
    iz = []
    for y in yollar:
        try:
            iz.append(os.stat(y).st_mtime_ns)
        except OSError:
            iz.append(0)
    return tuple(iz)


class Bot:
    _yoklamada = False  # ana iş parçacığı getUpdates beklemesinde mi (sinyal işleyicisi okur)

    def __init__(self, tg: Telegram, oc: OpenCode, ayar: dict, durum: A.Durum, uyku=None, izleme_aralik: float = 2.0):
        self.tg, self.oc, self.ayar, self.durum = tg, oc, ayar, durum
        self.dur_istegi = threading.Event()
        self.uyku = self._bekle if uyku is None else uyku
        if isinstance(self.tg, Telegram) and self.tg.dur_istegi is None:
            self.tg.dur_istegi = self.dur_istegi
        self.izleme_aralik = izleme_aralik
        self.izleyiciler: list[threading.Thread] = []
        self._izleyici_kilit = threading.Lock()
        self._teslimde: set[tuple[str, str]] = set()
        self._ucustaki: set[str] = set()  # sürmekte olan tekil arka plan işleri (yenileme)
        self._yetki_izlenen: set[str] = set()  # tam yetki için izin yoklayan oturumlar (izleyicisi olmayan)
        self._komut_iptal: dict[str, threading.Event] = {}  # komut_dur kaydı → çalışan komutun durdurma olayı
        self.komut_calistir = komut_calistir
        self.kota_metni = lambda: KOTA.ayardan_metin(self.ayar, self._kota_gruplari())
        self.agy_ps = _agy_ps
        self.bellek_calistir = bellek_calistir
        self.stt_coz = lambda dosya: SES.stt_coz(dosya, self.ayar, dur_istegi=self.dur_istegi)
        self.tts_uret = lambda metin: SES.tts_uret(metin, self.ayar, self.durum.yol.parent)
        self.cihaz = CIHAZ.iki_cihaz(ayar)  # None: tek cihaz, aşağıdaki nöbet yolu hiç çalışmaz
        self._kutu_c: dict | None = None  # iki_cihaz yoksa: `bellek kutu`da eşleşmiş cihazlar (kutu_bul)
        self._kutu_kilidi = threading.RLock()
        self.nobet = NOBET.Nobet(self.tg, self.cihaz["rol"], uyku=self.uyku) if self.cihaz else None
        if self.cihaz and self.cihaz["rol"] == "yedek" and not self.chat:  # yedek dinlemediği için /start ile eşleşemez
            self.durum.v.update(self.cihaz["sohbet"])
        self.form_ilet = FormIletici(self)
        self.yetki_ekrani = YetkiEkrani(self)
        self._oto_kilit = threading.RLock()  # kendiliğinden onay gönderilirken gelen "dur" gönderimin bitmesini bekler
        self.onaylar = Onaylar(self)  # hangi karar hangi soruya ait (onay.py)
        self.isaretler = Isaretler(self)  # yanıtlanan, alıntılanan, tepki verilen ileti (isaret.py)
        self.bitince = Bitince(self)  # süren iş bitince gönderilecek ek işler (asistan-oc gonder --bitince)
        self.uzak_onay = UzakOnay(self)  # bellek'in onaylarını Telegram'dan düğmeyle (gerekirse PIN tuş takımıyla) yanıtlama
        self.uzun_ses = UZUN_SES.UzunSesYoneticisi(self)
        self.parola_giris = ParolaGiris(self)  # /cihaz sifre

    def _bekle(self, sn: float) -> None:
        self.dur_istegi.wait(sn)

    def _izleyici_ekle(self, t: threading.Thread) -> None:
        with self._izleyici_kilit:
            self.izleyiciler = [x for x in self.izleyiciler if x.is_alive()] + [t]

    # ------------------------------------------------------------------ yardımcılar
    @property
    def chat(self):
        return self.durum.v.get("chat_id")

    gunluk = staticmethod(lambda *a: gunluk(*a))  # form_ilet için
    kisalt = staticmethod(lambda m, n: _kisalt(m, n))

    def yaz(self, metin: str, yanitla=None, dugmeler=None, oturum: str | None = None, bidler=()) -> list[int]:
        """Mesajı gönderir. `bidler`: bu mesajın düğmelerine ait bekleyen kayıtlar. Gönderim başarısızsa kayıtlar
        silinir (yetim kalmaz); başarılıysa mesaj kimliği kayıtlara, oturum eşlemesiyle AYNI kilit ve tek diske
        yazımla bağlanır (düğmeye hızlı basılırsa "kimliksiz kayıt" penceresi en kısa olur)."""
        bidler = [b for b in bidler if b]
        try:
            idler = self.tg.gonder(self.chat, metin, yanitla=yanitla, dugmeler=dugmeler)
        except TelegramHata:
            if bidler:
                with self.durum.kilit:
                    for b in bidler:
                        self.durum.v["bekleyen"].pop(b, None)
                    self.durum.kaydet()
            raise
        for i, parca in zip(idler or (), bol(metin)):
            self.isaretler.kaydet(i, parca)
        if oturum or bidler:
            with self.durum.kilit:
                for b in bidler:
                    if b in self.durum.v["bekleyen"] and idler:
                        self.durum.v["bekleyen"][b]["mesaj_id"] = idler[-1]
                        self.onaylar.ileti_bagla(self.durum.v["bekleyen"][b], idler, metin, dugmeler)
                if oturum:
                    for i in idler:
                        self.durum.v["mesaj_oturum"][str(i)] = oturum
                self.durum.kaydet()
        return idler

    def _cevapla(self, cq_id, metin: str | None = None) -> None:
        """answerCallbackQuery yalnız bildirimdir: "query is too old" ya da ağ hatası seçimin kendisini düşürmesin.
        Yazıyla verilen kararda (`("yazi", ileti)`) düğme yoktur: sonuç o iletiye yanıt olarak yazılır."""
        if isinstance(cq_id, tuple):
            if metin:
                self._yaz_sessiz(metin, cq_id[1])
            return
        try:
            self.tg.cevapla(cq_id, metin)
        except TelegramHata as e:
            gunluk("düğme yanıtı gönderilemedi:", e)

    def _duzenle_sessiz(self, mesaj_id, metin: str, dugmeler=None) -> None:
        try:
            self.tg.duzenle(self.chat, mesaj_id, metin, dugmeler)
        except TelegramHata as e:
            gunluk("mesaj düzenlenemedi:", e)

    def baslik(self, sid: str) -> str:
        try:
            return self.oc.oturum(sid).get("title") or "Yeni sohbet"
        except OpenCodeHata:
            return sid[-8:]

    def bekleyen_ekle(self, kayit: dict) -> str:
        with self.durum.kilit:
            b = self.durum.v["bekleyen"]
            simdi = time.time()
            for k in [k for k, v in b.items() if simdi - v.get("t", 0) > BEKLEYEN_OMUR_SN]:
                del b[k]
            bid = self.durum.yeni_kimlik()
            kayit["t"] = simdi
            b[bid] = kayit
            self.durum.kaydet()
            return bid

    # ------------------------------------------------------------------ ana döngü
    def _sinyal_kur(self) -> None:
        if threading.current_thread() is not threading.main_thread():
            return
        def _dur(*_a):
            self.dur_istegi.set()
            # Uzun yoklama (getUpdates, ~50 sn) sinyalle kesilmez (PEP 475 yeniden dener); systemd 10 sn sonra
            # SIGKILL atar ve OnFailure tetiklenir. Yalnız o bekleme sırasındaysa onu kesen istisna fırlatılır.
            if self._yoklamada:
                raise _Durdur()
        for sig in (signal.SIGTERM, signal.SIGINT):
            try:
                signal.signal(sig, _dur)
            except (ValueError, OSError):
                pass

    def _kurtarma_bildir(self) -> None:
        not_ = getattr(self.durum, "kurtarma_notu", None)
        if not self.chat or not not_:
            return
        try:
            self.yaz(not_)
            self.durum.kurtarma_notu = None
        except TelegramHata as e:
            gunluk("kurtarma bildirimi gönderilemedi:", e)

    def _guncelleme_islendi_mi(self, uid) -> bool:
        if not isinstance(uid, int) or isinstance(uid, bool):
            return False
        with self.durum.kilit:
            return uid in (self.durum.v.get("islenen_guncellemeler") or ())

    def _guncelleme_kaydet(self, uid, offset_ilerlet: bool = False) -> None:
        with self.durum.kilit:
            if isinstance(uid, int) and not isinstance(uid, bool):
                liste = self.durum.v.setdefault("islenen_guncellemeler", [])
                if uid not in liste:
                    liste.append(uid)
                if len(liste) > ISLENEN_GUNCELLEME_SINIRI:
                    del liste[:-ISLENEN_GUNCELLEME_SINIRI]
                if offset_ilerlet:
                    self.durum.v["offset"] = max(int(self.durum.v.get("offset") or 0), uid + 1)
            self.durum.kaydet()

    def calistir(self) -> None:
        self._sinyal_kur()
        gunluk("başladı; eşleşmiş sohbet:", "var" if self.chat else "YOK (eşleştirme kodu bekleniyor)")
        komutlar_kayitli = False
        try:
            komutlari_kaydet(self.tg)
            komutlar_kayitli = True
        except TelegramHata as e:
            gunluk("komut menüsü kaydedilemedi:", e)
        if self.nobet:
            self._arka_planda(self._nobet_dongusu)
            self._arka_planda(self._gelen_dongusu)
        self._arka_planda(self._kutu_dongusu)
        if self.chat:
            self._kurtarma_bildir()
            self.izlemeleri_surdur()
            self.uzun_ses.baslat()
        self._arka_planda(self._takip_dongusu)
        self._arka_planda(self._isler_dongusu)
        self._arka_planda(self._uzak_onay_dongusu)
        self.form_ilet.tohumla()
        self._arka_planda(self._form_dongusu)
        bekle = 1
        while not self.dur_istegi.is_set():
            if self.nobet and not self._nobet_hazir():
                self.uyku(1)
                continue
            try:
                self._yoklamada = True
                if self.dur_istegi.is_set():  # sinyal bayrak kalkmadan hemen önce geldiyse 50 sn bekleme
                    self._yoklamada = False
                    break
                try:
                    # Yedek kısa yoklar: ana cihaz dönünce nöbeti çabuk bıraksın.
                    kisa = {"bekle": 10} if self.cihaz and self.cihaz["rol"] == "yedek" else {}
                    gunc = self.tg.guncellemeler(int(self.durum.v.get("offset") or 0), **kisa)
                finally:
                    self._yoklamada = False
                bekle = 1
                if self.nobet:
                    self.nobet.cakisma_yok()
            except _Durdur:
                break
            except Exception as e:  # noqa: BLE001 — beklenmedik ağ hatası servisi düşürmesin (StartLimit → failed)
                gunluk("getUpdates:", e if isinstance(e, TelegramHata) else f"beklenmedik {type(e).__name__}")
                if self.nobet and getattr(e, "kod", None) == 409 and self._nobet_cakisti():
                    continue
                # Kopuk ağda uzun susma düğme basışını Telegram'ın süresinden sonraya bırakır; sunucu hatasında (HTTP
                # kodu var) geri çekilme 60 sn'ye kadar uzar.
                self.uyku(min(bekle, 60 if getattr(e, "kod", None) else AG_HATASI_AZAMI_BEKLEME))
                bekle = min(bekle * 2, 60)
                continue
            if not komutlar_kayitli:
                komutlar_kayitli = True
                try:
                    komutlari_kaydet(self.tg)
                except TelegramHata as e:
                    gunluk("komut menüsü kaydedilemedi:", e)
            if self.chat and getattr(self.durum, "kurtarma_notu", None):
                self._kurtarma_bildir()
            for u in (gunc if isinstance(gunc, list) else []):
                if self.dur_istegi.is_set():
                    break
                if not isinstance(u, dict):
                    continue
                uid = u.get("update_id")
                if self.nobet and not self._guncelleme_islendi_mi(uid):
                    if not self.nobet.sahiplen(uid):
                        self.uyku(1)
                        break  # işlenmedi ve onaylanmadı: nöbeti alan bot Telegram'dan yeniden alır
                    if self._devirde_islenmis(u):
                        self._guncelleme_kaydet(uid, offset_ilerlet=True)
                        continue
                try:
                    self.isle(u)
                except Exception:  # noqa: BLE001 — tek bir güncelleme botu düşürmesin; offset yine ilerler (zehirli döngü olmaz)
                    gunluk("güncelleme işlenemedi:\n" + traceback.format_exc(limit=5))
                    try:
                        if self.chat:
                            self.yaz("⚠️ Bu mesaj işlenirken hata oluştu; ayrıntı servis günlüğünde.")
                    except TelegramHata:
                        pass
                self._guncelleme_kaydet(uid, offset_ilerlet=True)
            gunc = u = None  # parola iletisi sonraki güncellemeye dek bellekte tutulmasın
        if self.nobet and self.nobet.etkin:
            self._nobet_birak(kapanis=True)

    # ------------------------------------------------------------------ iki cihaz (nobet.py, cihazlar.py)
    def _nobet_dongusu(self) -> None:
        hata = 0
        while not self.dur_istegi.is_set():
            try:
                self.nobet.adim()
                hata = 0
            except Exception as e:  # noqa: BLE001 — nabız ölürse bot kendini durdurur; döngü sürmeli
                hata += 1
                if hata in (1, 30):
                    gunluk("nöbet kaydı:", e if isinstance(e, TelegramHata) else "\n" + traceback.format_exc(limit=5))
            acele = self.cihaz["rol"] == "ana" and not self.nobet.etkin
            self.dur_istegi.wait(5 if acele else NOBET.GOZ_SN)

    def _nobet_hazir(self) -> bool:
        n = self.nobet
        if n.etkin and n.birak_istendi:
            self._nobet_birak()
        if not n.etkin:
            return False
        if n.yeni_devir:
            n.yeni_devir = False
            if n.es_etkindi:
                # Öteki bot konumu ilerletti: onaylanmamış en eski güncellemeden başla, yinelenenleri kimlikler ayıklar.
                with self.durum.kilit:
                    self.durum.v["offset"] = 0
                    self.durum.kaydet()
                self._devir_bildir()
        return True

    def _devir_bildir(self) -> None:
        c = self.cihaz
        gunluk("nöbet devralındı:", c["ad"])
        if not self.chat:
            return
        metin = f"🔁 Devrede: {c['ad']}"
        if c["rol"] == "yedek":
            metin += (f"\n{c['es_ad']} kapalı ya da internete ulaşamıyor. Oradaki oturumlara o dönene kadar ulaşılamaz; "
                      "yeni işler bu cihazda açılır.")
        else:
            metin += f"\nYeni işler yine burada açılır; {c['es_ad']} üzerindeki işler sürer, sonuçları oradan gelir."
        try:
            self.yaz(metin)
        except TelegramHata as e:
            gunluk("devir bildirimi gönderilemedi:", e)

    def _nobet_birak(self, kapanis: bool = False) -> None:
        try:  # işlenenler Telegram'da onaylansın ki öteki bot onları yeniden almasın
            self.tg.guncellemeler(int(self.durum.v.get("offset") or 0), bekle=0)
        except Exception as e:  # noqa: BLE001 — kayıttaki kimlik yinelenmeyi yine önler
            gunluk("konum onaylanamadı:", type(e).__name__)
        try:
            self.nobet.birak(kapanis)
        except TelegramHata as e:
            gunluk("nöbet bırakma yazılamadı:", e)

    def _nobet_cakisti(self) -> bool:
        try:
            cekildi = self.nobet.cakisma()
        except TelegramHata:
            cekildi = True
        if cekildi and self.chat:
            try:
                self.yaz(f"⚠️ {self.cihaz['ad']} çekildi: Telegram'ı başka bir bot da dinliyor. "
                         f"{self.cihaz['es_ad']} üzerindeki botun iki_cihaz ayarını denetleyin.")
            except TelegramHata:
                pass
        return cekildi

    def _devirde_islenmis(self, u: dict) -> bool:
        """Öteki bot bu güncellemeye başladıysa burada çalıştırılmaz; bitip bitmediği bilinmiyorsa kullanıcıya sorulur."""
        durum = self.nobet.devir_durumu(u["update_id"])
        if durum == "yarim" and self._sahibinden(u):
            mesaj = u.get("message") or (u.get("callback_query") or {}).get("message") or {}
            if "message" in u and self.parola_giris.istem_yaniti(mesaj):
                self.parola_giris.yarim_kaldi(mesaj)
                return True
            try:
                self.yaz(f"⚠️ {self.cihaz['es_ad']} bu iletiyi işlerken kesildi; işin başlayıp başlamadığı bilinmiyor. İki kez "
                         "çalışmasın diye burada yinelemedim. Gerekiyorsa yeniden gönderin. Parola yazdıysanız o iletiyi silin.", yanitla=mesaj.get("message_id"))
            except TelegramHata as e:
                gunluk("yarım kalan ileti bildirilemedi:", e)
        return durum is not None

    def _sahibinden(self, u: dict) -> bool:
        cq = u.get("callback_query")
        kaynak = cq if isinstance(cq, dict) else u.get("message")
        if not self.chat or not isinstance(kaynak, dict):
            return False
        sohbet = ((kaynak.get("message") or {}) if kaynak is cq else kaynak).get("chat") or {}
        return sohbet.get("id") == self.chat and self._yetkili(kaynak.get("from"))

    def _gelen_dongusu(self) -> None:
        """Öteki cihazın ilettiği (bu cihaza ait) düğme basışları ve mesajlar. Telegram'ı dinlemek gerekmez."""
        d = CIHAZ.gelen_dizini()
        for p in d.glob("*.isleniyor"):
            p.unlink(missing_ok=True)
            if self.chat:
                self._yaz_sessiz("⚠️ Bu cihaza iletilen bir mesaj işlenirken bot kesildi; gerekiyorsa yeniden gönderin.", None)
        while not self.dur_istegi.is_set():
            self._gelenleri_isle()
            self.dur_istegi.wait(1)

    def _gelenleri_isle(self) -> None:
        for p in sorted(CIHAZ.gelen_dizini().glob("*.json"), key=lambda x: (len(x.name), x.name)):
            elde = p.with_suffix(".isleniyor")
            try:
                os.replace(p, elde)
                self.isle(json.loads(elde.read_text(encoding="utf-8")))
            except Exception:  # noqa: BLE001 — bozuk ileti sırayı tıkamasın
                gunluk("iletilen güncelleme işlenemedi:\n" + traceback.format_exc(limit=5))
                if self.chat:
                    self._yaz_sessiz("⚠️ Bu cihaza iletilen mesaj işlenirken hata oluştu.", None)
            elde.unlink(missing_ok=True)

    def kutu_bul(self) -> dict | None:
        """İş verilebilecek cihazlar: `iki_cihaz` ayarı ya da (tek bot) `bellek kutu`da eşleşmiş olanlar. CihazHata verebilir."""
        if not self.cihaz:
            self._kutu_c = CIHAZ.kutu_cihazi(self.ayar)
        return self.cihaz or self._kutu_c

    def kutu_gerek(self) -> dict:
        c = self.cihaz or self._kutu_c or self.kutu_bul()
        if not c:
            raise CIHAZ.CihazHata("eşleşmiş başka cihaz yok")
        return c

    def is_izle(self, j: dict) -> dict:
        """Tek botlu düzende yalnız Telegram'dan verilen işler bildirilir; kimlikleri burada tutulur."""
        if not self.cihaz:
            with self.durum.kilit:
                self.durum.v.setdefault("kutu_isler", {})[j["id"]] = time.time()
                self.durum.kaydet()
        return j

    def varsayilan_cihaz(self) -> str | None:
        """Kullanıcının seçtiği varsayılan (öteki) cihaz; None: bu cihaz."""
        v = self.durum.v.get("varsayilan_cihaz")
        return v if isinstance(v, str) and v else None

    # Kasa kutusu: işlerin durumu ve öteki cihazdan gelen iletiler. Ağ işini `bellek kutu` servisi yapar.
    def _kutu_dongusu(self) -> None:
        izle, iz, son, hata = [], None, 0.0, ""
        while not self.dur_istegi.wait(2):
            yeni = _dosya_izi(izle)
            if izle and yeni == iz and time.monotonic() - son < 60:
                continue
            iz, son = yeni, time.monotonic()
            try:
                izle = self._kutu_turu()
                hata = ""
            except Exception as e:  # noqa: BLE001 — kutu okunamadı diye bot durmasın
                m = str(e) if isinstance(e, (CIHAZ.CihazHata, TelegramHata)) else traceback.format_exc(limit=5)
                if m != hata:
                    gunluk("kasa kutusu:", m)
                hata = m

    def _tek_kutu_turu(self) -> list[str]:
        with self.durum.kilit:
            isler = self.durum.v.get("kutu_isler") or {}
            izlenen = {i for i, t in isler.items() if time.time() - t < KUTU_IZLEME_SN}
        if not izlenen or not self.chat:
            return []
        d = CIHAZ.durum(self.kutu_gerek())
        for r in d["isler"]:
            if r["id"] in izlenen:
                self._is_bildir(r)
                if r["durum"] in CIHAZ.SON_DURUMLAR:
                    izlenen.discard(r["id"])
                    with self.durum.kilit:
                        isler.pop(r["id"], None)
                        self.durum.kaydet()
        return [str(y) for y in d.get("izle") or []] if izlenen else []

    def _kutu_turu(self) -> list[str]:
        if not self.cihaz:
            return self._tek_kutu_turu()
        CIHAZ.gelenleri_al(self.cihaz)
        d = CIHAZ.durum(self.cihaz)
        if self.nobet.etkin and self.chat:  # durumu yalnız devredeki cihaz söyler
            for r in d["isler"]:
                self._is_bildir(r)
        return [str(y) for y in d.get("izle") or []]

    def _is_bildir(self, r: dict) -> None:
        with self._kutu_kilidi:
            kay = self.durum.v.setdefault("kutu_mesaj", {}).get(r["id"])
            bitti = r["durum"] in CIHAZ.SON_DURUMLAR
            if r.get("soylendi") or (not bitti and not kay and r["yon"] == "alinan"):
                return
            if kay and kay["durum"] == r["durum"]:
                if bitti:  # ileti gitti ama öteki cihaza söylenmeden kapanmıştı
                    CIHAZ.soylendi(self.kutu_gerek(), r["id"], r["durum"])
                return
            metin = CIHAZ.is_satiri(r)
            kisa = r["id"][-6:]
            if not bitti:
                dugme = [[{"text": "⏹ Durdur", "callback_data": f"ki|d|{kisa}"}]]
                if kay:
                    self._duzenle_sessiz(kay["mid"], metin, dugme)
                else:
                    kay = {"mid": self.yaz(metin, dugmeler=dugme)[0]}
            else:
                if r["durum"] in ("reddedildi", "suresi_doldu") and r["yon"] == "verilen":
                    metin += "\nİş başka cihaza aktarılmadı."
                dugme = ([[{"text": "🔧 Çözmeyi dene", "callback_data": f"ki|c|{kisa}"}]]
                         if r["durum"] in ("cakisma", "hata") and r.get("dal") else None)
                if kay:
                    self._duzenle_sessiz(kay["mid"], metin)
                mid = self.yaz(f"{metin}\n\n{r.get('ozet') or ''}".strip(), yanitla=(kay or {}).get("mid"), dugmeler=dugme)[0]
                sonuc = CIHAZ.DURUM_ADI.get(r["durum"], r["durum"]).partition(" ")[2] or r["durum"]
                self.bot_sesi(None, f"{r['yapan_ad']} cihazındaki '{r['baslik']}' işi: {sonuc}.\n{r.get('ozet') or ''}", mid)
                if r.get("sorular") and r["yon"] == "verilen":
                    self.form_ilet.is_sor(r, mid)
                kay = kay or {"mid": mid}
            with self.durum.kilit:
                m = self.durum.v["kutu_mesaj"]
                m[r["id"]] = {**kay, "durum": r["durum"]}
                for eski in sorted(m)[:-300]:
                    del m[eski]
                self.durum.kaydet()
        if bitti:
            CIHAZ.soylendi(self.kutu_gerek(), r["id"], r["durum"])

    def _is_dugmesi(self, cq: dict, veri: str) -> None:
        _, eylem, kisa = (veri.split("|") + ["", ""])[:3]
        try:
            c = self.kutu_gerek()
            r = CIHAZ.is_bul(CIHAZ.durum(c), kisa)
            if eylem == "d":
                CIHAZ.is_durdur(c, r["id"])
                self._cevapla(cq["id"], f"{r['yapan_ad']} cihazına durdurma isteği yollandı")
            else:
                j = self.is_izle(CIHAZ.coz(c, r))
                self._cevapla(cq["id"], "Zaten istenmişti" if j.get("yinelenen") else f"{r['yapan_ad']} çözmeyi deneyecek")
        except CIHAZ.CihazHata as e:
            self._cevapla(cq["id"], _kisalt(str(e), 190))

    def _is_ver(self, ad: str, govde: str, uid, mid) -> None:
        """`/cihaz <ad> [@ajan] [#proje] <iş>`: iş kutuya konur; durumunu tek ileti izler."""
        ajan, proje = "", ""
        while m := re.match(r"(@|#)(\S+)\s+", govde):
            if m[1] == "@":
                ajan = m[2].lower()
            else:
                proje = m[2]
            govde = govde[m.end():]
        try:
            c = self.kutu_gerek()
            j = self.is_izle(CIHAZ.is_ver(c, ad, govde, baslik=_kisalt(govde.split("\n")[0], 70), ajan=ajan, proje=proje,
                                          anahtar=f"tg:{uid}"))
            d = CIHAZ.durum(c)
            self._is_bildir(CIHAZ.is_bul(d, j["id"]))
            if ad != c["ad"] and not CIHAZ.es_acik({**c, "es_ad": ad}, d):
                self.yaz(f"⚠️ {ad} şu an kapalı ya da erişilemez. İş başka cihaza aktarılmaz, sırada bekler; 24 saat içinde açılırsa yapılır. Oradaki açık "
                         "oturumlara o zamana kadar ulaşılamaz.", yanitla=mid)
        except CIHAZ.CihazHata as e:
            self.yaz(f"⚠️ İş verilemedi: {e}", yanitla=mid)

    def _ise_yanit(self, iid: str, metin: str, uid, mid) -> None:
        try:
            c = self.kutu_gerek()
            self.is_izle(CIHAZ.surdur(c, CIHAZ.is_bul(CIHAZ.durum(c), iid), metin, anahtar=f"tg:{uid}"))
            self._kutu_turu()
        except CIHAZ.CihazHata as e:
            self.yaz(f"⚠️ {e}", yanitla=mid)

    def _cihaz_komutu(self, c: dict, msg: dict, uid) -> bool | None:
        """`/cihaz …`: True işlendi, False ileti bu cihazda sıradan mesaj olarak sürsün, None komut bu değil."""
        m = re.fullmatch(r"(/\S+)(?:\s+(\S+)(?:\s+([\s\S]+))?)?\s*", msg.get("text") or "")
        if not m or tr_katla(m[1].split("@")[0]) != "/cihaz":
            return None
        mid, yazilan, govde = msg.get("message_id"), m[2] or "", (m[3] or "").strip()
        varsayilan_mi = tr_katla(yazilan) == "varsayilan"
        if varsayilan_mi:
            yazilan, govde = govde, ""
        if not yazilan:
            metin, dugmeler = self._cihaz_menusu(c)
            self.yaz(metin, yanitla=mid, dugmeler=dugmeler)
            return True
        ad = CIHAZ.ad_bul(c, yazilan)
        if not ad:
            self.yaz(f"'{_kisalt(yazilan, 40)}' diye bir cihaz yok. Cihazlar: {', '.join([c['ad'], *CIHAZ.es_adlari(c)])}",
                     yanitla=mid)
        elif varsayilan_mi:
            self._varsayilan_yaz(c, ad)
            metin, dugmeler = self._cihaz_menusu(c)
            self.yaz(metin, yanitla=mid, dugmeler=dugmeler)
        elif not govde:
            self.yaz(f"Kullanım: /cihaz {ad} [@ajan] [#proje] <iş>\nVarsayılan yapmak için: /cihaz varsayilan {ad}", yanitla=mid)
        elif ad == c["ad"] and govde[0] not in "@#":  # bu cihazda sıradan mesaj
            if not self.varsayilan_cihaz():
                msg["text"] = govde
                return False
            self._asistana_ilet(govde + CIHAZ_NOTU.format(ad=ad) + self.isaretler.yanit(msg), mid, ham=govde, sesli_istek=SES.sesli_yanit_istegi(govde))
        else:
            self._is_ver(ad, govde, uid, mid)
        return True

    def _varsayilan_yaz(self, c: dict, ad: str) -> None:
        with self.durum.kilit:
            if ad == c["ad"]:
                self.durum.v.pop("varsayilan_cihaz", None)
            else:
                self.durum.v["varsayilan_cihaz"] = ad
            self.durum.kaydet()
        gunluk("varsayılan cihaz:", ad)

    def _cihaz_menusu(self, c: dict) -> tuple[str, list]:
        """/cihaz: cihazların durumu, son işler ve varsayılanı seçen düğmeler (düğme cihazın adını taşır)."""
        try:
            d = CIHAZ.durum(c)
            isler, hata = d["isler"][-3:], d.get("hata")
            goz = {ad: CIHAZ.gorulme({**c, "es_ad": ad}, d) for ad in CIHAZ.es_adlari(c)}
        except CIHAZ.CihazHata as e:
            isler, hata, goz = [], str(e), {ad: "bilinmiyor" for ad in CIHAZ.es_adlari(c)}
        secili = self.varsayilan_cihaz() or c["ad"]
        satirlar = [f"Bu cihaz: {c['ad']}" if c["rol"] == "tek" else f"Devrede: {c['ad']} ({c['rol']})"]
        satirlar += [f"{ad}: {g}" for ad, g in goz.items()]
        if c["rol"] == "yedek":
            satirlar.append(f"{c['es_ad']} dönene kadar oradaki oturumlara ulaşılamaz; ona verilen iş sırada bekler.")
        if hata:
            satirlar.append(f"⚠️ {hata}")
        satirlar += ["", f"Cihaz belirtmezseniz iş {secili} üzerinde açılır. Varsayılanı düğmeyle değiştirin."]
        if secili != c["ad"] and not goz.get(secili, "").startswith("açık"):
            satirlar.append(f"⚠️ {secili} şu an açık görünmüyor; işler başka cihaza aktarılmaz, sırada bekler (24 saat).")
        satirlar.append(f"Tek işlik seçim: /cihaz {c['es_ad']} [@ajan] [#proje] <iş> ya da asistana söyleyin.")
        dugmeler = [[{"text": f"{'✅ ' if ad == secili else ''}{CIHAZ.ISARET}{ad}{' (bu cihaz)' if ad == c['ad'] else ''}",
                      "callback_data": f"ch|0|{ad}"}] for ad in (c["ad"], *goz)]
        dugmeler.append([{"text": "🔄 Yenile", "callback_data": "ch|0|/y"}, {"text": "✖ Menüyü kapat", "callback_data": "ch|0|/x"}])
        return "\n".join(satirlar + [f"\n{CIHAZ.is_satiri(r)}" for r in reversed(isler)]), dugmeler

    def _cihaz_dugmesi(self, cq: dict, secim: str) -> None:
        mesaj_id = (cq.get("message") or {}).get("message_id")
        try:
            c = self.kutu_bul() or self.kutu_gerek()
        except CIHAZ.CihazHata as e:
            self._cevapla(cq["id"], _kisalt(str(e), 190))
            return
        if secim == "/x":
            self._cevapla(cq["id"])
            self._duzenle_sessiz(mesaj_id, f"Varsayılan cihaz: {self.varsayilan_cihaz() or c['ad']} (/cihaz)")
            return
        if secim == "/y":
            self._cevapla(cq["id"], "Yenilendi")
        elif ad := CIHAZ.ad_bul(c, secim):
            self._varsayilan_yaz(c, ad)
            self._cevapla(cq["id"], f"Varsayılan cihaz: {ad}")
        else:
            self._cevapla(cq["id"], "Bu cihaz artık eşleşmiş değil.")
        self._duzenle_sessiz(mesaj_id, *self._cihaz_menusu(c))

    def _tek_cihaz(self, u: dict, on_notlar: list[str] | None = None) -> bool:
        """Tek botlu düzende öteki cihaza iş: /cihaz, iş düğmeleri ve iş sonucuna yanıt. İşlendiyse True."""
        if not self._sahibinden(u):
            return False
        cq, uid = u.get("callback_query"), u.get("update_id")
        if cq:
            veri = str(cq.get("data") or "")
            if veri.startswith("ki|"):
                self._is_dugmesi(cq, veri)
                return True
            return False
        msg = u["message"]
        metin, mid = msg.get("text") or "", msg.get("message_id")
        if tr_katla(metin[:40]).startswith("/cihaz"):
            try:
                c = self.kutu_bul()
            except CIHAZ.CihazHata as e:
                self._yaz_sessiz(f"⚠️ Öteki cihazlara bakılamadı: {e}", mid)
                return True
            return bool(c and self._cihaz_komutu(c, msg, uid))
        rt = msg.get("reply_to_message") or {}
        m = CIHAZ.IS_RE.search(str(rt.get("text") or "")) if (rt.get("from") or {}).get("is_bot") else None
        # Yalnız rakamdan oluşan yanıt uzak onay kodu ya da PIN olabilir: öteki cihaza gönderilmez.
        if m and metin and not metin.startswith("/") and not re.fullmatch(r"[\d\s]+", metin):
            if dur_istegi_mi(metin):
                return self._uzak_is_durdur(m[1], mid, on_notlar=on_notlar)
            self._ise_yanit(m[1], metin, uid, mid)
            return True
        return False

    def _cihaza_yonlendir(self, u: dict, on_notlar: list[str] | None = None) -> bool:
        """Güncelleme öteki cihazınsa oraya iletir ya da ulaşılamadığını söyler → True. Düğme etiketini soyar."""
        if not self._sahibinden(u):
            return False
        c, cq = self.cihaz, u.get("callback_query")
        if cq:
            sahip, veri = CIHAZ.dugme_sahibi(str(cq.get("data") or ""))
            if veri.startswith("ki|"):  # iş düğmeleri iki cihazda da geçerlidir
                self._is_dugmesi(cq, veri)
                return True
            if sahip == c["rol"]:
                cq["data"] = veri
                return False
            if c["rol"] == "yedek":
                self._cevapla(cq["id"], f"Bu düğme {c['es_ad']} cihazına ait; o şu an kapalı ya da erişilemez. Açılınca yeniden basın.")
                return True
            hata = self._ese_ilet(u)
            self._cevapla(cq["id"], _kisalt(f"İletilemedi: {hata}" if hata else f"{c['es_ad']} cihazına iletiliyor (1 dk sürebilir)",
                                            190))
            return True
        msg = u["message"]
        metin = msg.get("text") or ""
        mid = msg.get("message_id")
        sonuc = self._cihaz_komutu(c, msg, u.get("update_id"))
        if sonuc is not None:
            return sonuc
        if c["rol"] == "yedek" and re.fullmatch(r"\s*(?:\d\s*){4}", metin):
            # Onay kodu ana cihazın isteğine aittir; burada karşılığı yoktur ve asistana (modele) düşmemelidir.
            try:
                self.tg.mesaj_sil(self.chat, mid)
            except (TelegramHata, AttributeError):
                pass
            self.yaz(f"4 haneli kodu sildim, kimseye iletmedim: onay kodları {c['es_ad']} üzerindeki isteklere aittir ve o şu an "
                     "erişilemez.")
            return True
        rt = msg.get("reply_to_message") or {}
        if not (rt.get("from") or {}).get("is_bot"):
            return False
        m = CIHAZ.IS_RE.search(str(rt.get("text") or ""))
        if m and metin and not metin.startswith("/"):
            if dur_istegi_mi(metin):
                return self._uzak_is_durdur(m[1], mid, on_notlar=on_notlar)
            self._ise_yanit(m[1], metin, u.get("update_id"), mid)
            return True
        esin = str(rt.get("text") or "").partition("\n")[0] == f"{CIHAZ.ISARET}{c['es_ad']}"
        if c["rol"] == "ana" and esin:
            self._mesaji_ese_ver(u, mid)
            return True
        if (c["rol"] == "yedek" and str(rt.get("message_id")) not in self.durum.v["mesaj_oturum"]
                and not str(rt.get("text") or "").startswith(f"{CIHAZ.ISARET}{c['ad']}\n")):
            self.yaz(f"⚠️ Yanıtladığınız ileti {c['es_ad']} üzerindeki bir işe ait; o cihaz kapalı ya da erişilemez, oturumuna "
                     f"yazamam. {c['es_ad']} dönünce yeniden yanıtlayın ya da burada yapılacak yeni iş için \"Yanıtla\" "
                     "kullanmadan yazın.", yanitla=mid)
            return True
        return False

    def _ese_ilet(self, u: dict) -> str | None:
        try:
            CIHAZ.guncelleme_ilet(self.cihaz, u)
        except CIHAZ.CihazHata as e:
            return str(e)
        return None

    def _mesaji_ese_ver(self, u: dict, mid: int) -> None:
        hata = self._ese_ilet(u)
        self.yaz(f"⚠️ İletilemedi: {hata}." if hata
                 else f"➡️ {self.cihaz['es_ad']} cihazına iletiliyor (1 dk sürebilir); yanıt oradan gelir.",
                 yanitla=mid)

    def _es_calisanlar(self, c: dict) -> tuple[list[dict], list[str]]:
        """Kutudan verilen işler ve doğrudan açılan oturumlar, cihaz başına bir grup."""
        try:
            d = CIHAZ.durum(c)
        except CIHAZ.CihazHata as e:
            return [], [f"⚠️ {CIHAZ.ISARET}{', '.join(CIHAZ.es_adlari(c))}: {e}"]
        isler = []
        for r in d["isler"]:
            if r["durum"] in CIHAZ.SON_DURUMLAR:
                continue
            if r["durum"] == "suruyor" and r["yapan_ad"] != c["ad"] and not CIHAZ.es_acik({**c, "es_ad": r["yapan_ad"]}, d):
                continue
            simge, _, ad = CIHAZ.DURUM_ADI.get(r["durum"], f"▶️ {r['durum']}").partition(" ")
            isler.append({"simge": simge, "not": "" if r["durum"] == "suruyor" else ad, "baslik": r["baslik"], "model": r["ajan"],
                          "dizin": f"#{r['proje']}" if r.get("proje") else "", "cihaz": r["yapan_ad"],
                          "sure": CIHAZ.gecen(r.get("zaman"), _sure_kisa)})
        notlar = []
        for ad in CIHAZ.okuma_adlari(c, d):
            bilgi, rows = CIHAZ.oturumlar(d, ad)
            notlar.append(f"{CIHAZ.ISARET}{ad}: {CIHAZ.gorulme({**c, 'es_ad': ad}, d)} · {bilgi}")
            for r in rows:
                if r["durum"] == "çalışıyor":
                    isler.append({"simge": "▶️", "cihaz": ad, "baslik": r["baslik"], "model": r["arac"],
                                  "sure": r["sure"], "not": f"{r['durum']} · {r['zaman']}"})
        return sorted(isler, key=lambda i: i["cihaz"]), notlar

    def isle(self, u: dict) -> None:
        uid = u.get("update_id")
        if self._guncelleme_islendi_mi(uid):
            return
        if self.parola_giris.yakala(u):  # iletimden, kutudan ve asistandan ÖNCE: ileti parola olabilir
            if isinstance(uid, int) and not isinstance(uid, bool):
                self._guncelleme_kaydet(uid, offset_ilerlet=False)
            return
        on_notlar: list[str] = []
        yonlendirildi = (self._cihaza_yonlendir(u, on_notlar=on_notlar) if self.cihaz
                         else self._tek_cihaz(u, on_notlar=on_notlar))
        if not yonlendirildi:
            if on_notlar:
                self._isle_govde(u, on_notlar=on_notlar)
            else:
                self._isle_govde(u)
        if isinstance(uid, int) and not isinstance(uid, bool):
            self._guncelleme_kaydet(uid, offset_ilerlet=False)

    def _kullanici_girdisi(self) -> None:
        """Yetkili kullanıcı bir şey yazdı, söyledi ya da reddetti: önceki turun sorusu artık kendiliğinden onaylanmaz.
        O sırada gönderilen bir onay varsa bitmesi beklenir; ardından gelen düz "dur" onun başlattığı turu da keser."""
        with self._oto_kilit, self.durum.kilit:
            self.durum.v["son_ileti"] = time.time()
            self.durum.kaydet()

    def _isle_govde(self, u: dict, on_notlar: list[str] | None = None) -> None:
        if isinstance(u.get("message_reaction"), dict):
            self._kullanici_girdisi()
            self.isaretler.tepki(u["message_reaction"])
            return
        if "callback_query" in u:
            cq = u["callback_query"]
            msg = cq.get("message") or {}
            if not self.chat or (msg.get("chat") or {}).get("id") != self.chat or not self._yetkili(cq.get("from")):
                return
            tur, _, kalan = str(cq.get("data") or "").partition("|")
            if tur == "y" or (tur in ("v", "c", "p", "h", "f", "ma") and kalan.rpartition("|")[2] in ("h", "x", "reject")):
                self._kullanici_girdisi()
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
        self._kullanici_girdisi()
        if self.uzak_onay.mesaj_yakala(msg):
            return  # uzak onay kodu ya da yanlışlıkla yazılan PIN (ya da /iptal): asistana gitmez, günlüğe yazılmaz, sohbetten silinir
        if isinstance(msg.get("pinned_message"), dict):
            self.isaretler.sabitlendi(msg["pinned_message"])
            return
        ses_alani = next((k for k in _SES_ALANLARI if isinstance(msg.get(k), dict) and msg[k].get("file_id")), None)
        if ses_alani:
            yanit_oturumu = None
            rt = msg.get("reply_to_message")
            if rt:
                yanit_oturumu = self.durum.v["mesaj_oturum"].get(str(rt.get("message_id")))
            self._arka_planda(self._ses_isle, msg[ses_alani], msg["message_id"], msg.get("caption"), yanit_oturumu,
                              rt, (msg.get("from") or {}).get("id"), self.isaretler.yanit(msg),
                              msg.get("date"), ses_alani)
            return
        metin = msg.get("text")
        ek_var = any(k in msg for k in _EK_ALANLARI)
        if metin is None:
            metin = msg.get("caption")
            if metin is None:
                if ek_var:  # açıklamasız fotoğraf/dosya: aktarılamaz
                    self.tg.gonder(self.chat, "Şimdilik yalnız metin ve sesli mesajlar yönlendiriliyor (diğer ekler aktarılmıyor).",
                                   yanitla=msg["message_id"])
                # servis olayı (sabitleme, üye değişikliği…): yanıt verilmez
                return
        if ek_var:  # açıklamalı ek: açıklama gider, ekin aktarılmadığı iki tarafa da söylenir
            try:
                self.tg.gonder(self.chat, "ℹ️ Ek aktarılmadı; yalnız açıklaması gönderiliyor.",
                               yanitla=msg["message_id"])
            except TelegramHata:
                pass
        if metin.startswith("/"):
            if self.komut(metin, msg):
                return
        dur_notu = ""
        dur_mu = not ek_var and dur_istegi_mi(metin)
        if dur_mu:
            dur_notu = self._dur_komutu(msg, msg["message_id"], on_notlar=on_notlar)
            if dur_notu is None:
                return
        ham_metin = metin
        rt = msg.get("reply_to_message")
        if rt and not ek_var and not dur_mu and self.form_ilet.metin_yaniti(rt.get("message_id"), metin, msg["message_id"]):
            return
        if ek_var:
            metin += EK_NOTU
        yanit_oturumu = None
        if rt:
            yanit_oturumu = self.durum.v["mesaj_oturum"].get(str(rt.get("message_id")))
        baglam = "" if ek_var else self.onaylar.yazili(ham_metin, msg["message_id"], rt, (msg.get("from") or {}).get("id"))
        if baglam is None:
            return
        self.yonlendir(metin, msg["message_id"], yanit_oturumu, sesli_istek=SES.sesli_yanit_istegi(ham_metin),
                       onay_baglami=baglam, isaret=self.isaretler.yanit(msg), bot_notu=dur_notu)

    def _eylem(self, ad: str = "typing") -> None:
        try:
            if hasattr(self.tg, "eylem"):
                self.tg.eylem(self.chat, ad)
            else:
                self.tg.yaziyor(self.chat)
        except TelegramHata:
            pass

    def _ses_isle(self, ses_obj: dict, mid: int, aciklama: str | None, yanit_oturumu: str | None,
                  rt: dict | None = None, kim: int | None = None, isaret: str = "",
                  tarih: int | None = None, ses_turu: str = "voice") -> None:
        """Gelen voice/audio/video_note mesajını indirir, STT ile çözer, yankılar ve normal mesaj gibi yönlendirir."""
        boyut = ses_obj.get("file_size")
        if isinstance(boyut, int) and not isinstance(boyut, bool) and boyut > DOSYA_AZAMI_BAYT:
            self._yaz_sessiz(UZUN_SES.buyuk_dosya_iletisi(boyut, ses_obj.get("duration"), DOSYA_AZAMI_BAYT), mid)
            return
        nabiz_dur = threading.Event()
        if not UZUN_SES.on_esik_uzun_mu(ses_obj, self.ayar):
            self._eylem("typing")

            def _nabiz():
                while not nabiz_dur.wait(4.0) and not self.dur_istegi.is_set():
                    self._eylem("typing")

            threading.Thread(target=_nabiz, daemon=True, name="ses-nabiz").start()
        gecici_kok = SES.gecici_dizin_hazirla(self.durum.yol.parent)
        try:
            with tempfile.TemporaryDirectory(dir=gecici_kok, prefix="stt-") as td:
                dosya = Path(td) / "ses.bin"
                self.tg.dosya_indir(ses_obj["file_id"], dosya, azami_bayt=DOSYA_AZAMI_BAYT)
                uzun, gercek_sure = self.uzun_ses.uzun_mu(dosya, ses_obj)
                if uzun and gercek_sure is not None:
                    nabiz_dur.set()
                    self.uzun_ses.stt_kuyruga_al(
                        dosya, sure_sn=gercek_sure, ses_obj=ses_obj, mid=mid, aciklama=aciklama,
                        yanit_oturumu=yanit_oturumu, rt=rt, kim=kim, isaret=isaret, tarih=tarih, ses_turu=ses_turu,
                    )
                    return
                sonuc = GOLGE.ses_coz_ve_kaydet(
                    self.ayar, dosya, self.stt_coz,
                    ses_obj=ses_obj, mid=mid, tarih=tarih, ses_turu=ses_turu,
                    gecici_kok=gecici_kok,
                    kod_bekliyor=GOLGE.uzak_onay_kod_bekliyor(self.uzak_onay, self.chat),
                    uyari_yaz=self.yaz, gunluk=gunluk, dur_istegi=self.dur_istegi,
                )
        except DosyaCokBuyuk:
            self._yaz_sessiz(UZUN_SES.buyuk_dosya_iletisi(boyut, ses_obj.get("duration"), DOSYA_AZAMI_BAYT), mid)
            return
        except IndirmeHatasi as e:
            gunluk("ses dosyası indirilemedi:", e)
            self._yaz_sessiz("⚠️ Ses dosyası Telegram'dan indirilemedi; lütfen tekrar deneyin ya da yazın.", mid)
            return
        except (TelegramHata, SES.SesHatasi) as e:
            gunluk("sesli mesaj çözülemedi:", e)
            self._yaz_sessiz("⚠️ Sesli mesaj çözülemedi; lütfen tekrar deneyin ya da yazın.", mid)
            return
        except Exception as e:  # noqa: BLE001
            gunluk("sesli mesajda beklenmedik hata:", type(e).__name__)
            self._yaz_sessiz("⚠️ Sesli mesaj çözülemedi; lütfen tekrar deneyin ya da yazın.", mid)
            return
        finally:
            nabiz_dur.set()

        transkript = (sonuc.get("text") if isinstance(sonuc, dict) else str(sonuc or "")).strip()
        if not transkript:
            self._yaz_sessiz("⚠️ Sesli mesajda konuşma anlaşılamadı; gönderilmedi.", mid)
            return
        try:
            self.yaz(f"🎤 {transkript}", yanitla=mid)
        except TelegramHata as e:
            gunluk("ses yankısı gönderilemedi:", e)
        self.isaretler.kaydet(mid, transkript, "kullanıcı")
        metin = transkript
        aciklama_temiz = (aciklama or "").strip()
        if aciklama_temiz:
            metin = f"{transkript}\n\n{aciklama_temiz}"
        if rt and self.form_ilet.metin_yaniti(rt.get("message_id"), metin, mid):
            return
        baglam = self.onaylar.yazili(metin, mid, rt, kim, sesli=True)
        if baglam is None:
            return
        # Transkript "/" ile başlasa bile bot komutu sayılmaz: doğrudan yonlendir() yoluna gider.
        self.yonlendir(metin, mid, yanit_oturumu, sesli=True, onay_baglami=baglam, isaret=isaret)

    def bot_sesi(self, sid: str | None, metin: str, mid: int | None, gonderildi=None) -> None:
        """Kalıcı sesli modda botun kendi yazdığı, okunması gereken iletiler (soru, izin isteği, uzun süren iş, öteki
        cihazın sonucu) da seslendirilir. Bunlar asistan turundan geçmez; `_yanit_teslim` onları görmez."""
        if (metin or "").strip() and self.kalici_sesli_mod() and self.ayar.get("sesli_yanit", True):
            self._arka_planda(self._sesli_yanit_gonder, sid, SES.bot_metni(metin), mid, False, gonderildi)

    def _sesli_yanit_gonder(self, sid: str | None, cevap: str, mid: int | None, hata_bildir: bool = False,
                            gonderildi=None) -> None:
        """Metin yanıtını ek olarak Telegram sesli mesajı (sendVoice) olarak yollar."""
        self.uzun_ses.sesli_yanit_gonder(sid, cevap, mid, hata_bildir=hata_bildir, gonderildi=gonderildi)

    def _yetkili(self, kim) -> bool:
        if not isinstance(kim, dict):
            return False
        gonderen = kim.get("id")
        if not A._tam_sayi(gonderen):
            return False
        uid = self.durum.v.get("user_id")
        if uid is None:  # eski durum dosyası (user_id eksik): özel sohbette gönderen chat_id ile eşleşmeli
            return gonderen == self.chat
        return gonderen == uid

    def _eslestir(self, msg: dict) -> None:
        if (msg.get("chat") or {}).get("type") != "private":
            return
        gonderen_id = (msg.get("from") or {}).get("id")
        if not A._tam_sayi(gonderen_id):
            return
        p = _eslestirme_yolu(self.durum)
        try:
            e = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        metin = re.sub(r"^/start(?:@\S+)?\s*", "", (msg.get("text") or "").strip()).strip()
        if time.time() > e.get("son", 0) or not metin:
            return
        # Kaba kuvvete karşı: her gönderen en çok ESLESTIRME_DENEME kez yanlış dener, sonra o gönderen yok sayılır
        # (yabancı biri sahibin kodunu iptal ettiremez). Çok hesaplı denemeye karşı toplam ESLESTIRME_TOPLAM.
        kim = str(gonderen_id)
        denemeler = e.get("denemeler") if isinstance(e.get("denemeler"), dict) else {}
        if denemeler.get(kim, 0) >= ESLESTIRME_DENEME:
            return
        if not hmac.compare_digest(kod_ozeti(metin), str(e.get("ozet") or "")):
            denemeler[kim] = denemeler.get(kim, 0) + 1
            e["denemeler"] = denemeler
            try:  # bu arada `eslestir` yeni kod yazdıysa onu ezme
                guncel = json.loads(p.read_text(encoding="utf-8")).get("ozet")
            except (OSError, ValueError, AttributeError):
                guncel = None
            if guncel != e.get("ozet"):
                return
            if sum(denemeler.values()) >= ESLESTIRME_TOPLAM:
                p.unlink(missing_ok=True)
                gunluk(f"eşleştirme kodu {ESLESTIRME_TOPLAM} yanlış denemeden sonra iptal edildi; yenisi: eslestir")
            else:
                A._atomik_yaz(p, json.dumps(e))
            return
        p.unlink(missing_ok=True)  # kod tek kullanımlık
        with self.durum.kilit:
            self.durum.v["chat_id"] = msg["chat"]["id"]
            self.durum.v["user_id"] = gonderen_id
            self.durum.kaydet()
        gunluk("eşleşme tamam")
        self.yaz(KARSILAMA + "\n\n" + YARDIM)

    # ------------------------------------------------------------------ komutlar
    def komut(self, metin: str, msg: dict) -> bool:
        # Komut adı her tür boşlukla ayrılır: telefonda "/yeni⏎metin" de komuttur.
        m = re.match(r"(/\S+)(?:\s+([\s\S]*))?$", metin)
        ad, arg = (m.group(1), m.group(2) or "") if m else (metin, "")
        yazilan = ad.split("@")[0]
        ad = tr_katla(yazilan)
        if ad == "/start":
            arg = ""  # /start <yük> (derin bağlantı) yardım konusu sayılmaz
        ad = _KOMUT_ESLERI.get(ad, ad)
        arg = arg.strip()
        mid = msg["message_id"]
        if ad == "/yardim":
            self.yaz(self.yardim_metni(arg), yanitla=mid if arg else None)
        elif ad == "/bekleyen":
            self._arka_planda(self.bekleyen_komutu, mid)
        elif ad == "/yeni":
            if arg:
                self._asistana_ilet(arg + YENI_NOTU + self.isaretler.yanit(msg), mid, ham=arg, sesli_istek=SES.sesli_yanit_istegi(arg))
            else:
                self.yaz("Kullanım: /yeni <metin> — asistan bu iş için yeni bir oturum açar.", yanitla=mid)
        elif ad == "/aktif":
            sid = self._asistan_oturumu(mid, ac=False)
            if sid:
                try:
                    ref = self.oc.oturum(sid).get("model")
                except OpenCodeHata:
                    ref = None
                bitis = self.tam_yetki_bitis(sid)
                yetki = f"\n🔓 Tam yetki: kalan {self._sure_metni(bitis)} (/yetki kapat)" if bitis else ""
                ses_mod = "\n🔊 Kalıcı sesli yanıt: açık (/ses kapat)" if self.kalici_sesli_mod() else ""
                self.yaz(f"Asistan: {self.baslik(sid)}\nModel: {ref_metni(ref)}{yetki}{ses_mod}", yanitla=mid, oturum=sid)
        elif ad in ("/model", "/efor"):
            # Bir iş iletisine yanıt olarak yazılırsa o işin (süren oturumun) modeli; değilse asistan oturumu.
            hedef = self._model_hedefi(msg, mid)
            if hedef:
                (self.model_komutu if ad == "/model" else self.efor_komutu)(arg, mid, hedef)
        elif ad == "/son":
            self.son_yanit(mid)
        elif ad in ("/dur", "/durdur"):
            self.yaz(f"ℹ️ {_kisalt(yazilan, 40)} komutu kaldırıldı. Çalışan asistanı durdurmak için doğrudan "
                     "\"dur\" yazın (bir iş iletisine yanıt olarak \"dur\" yazarsanız o iş durur).\n"
                     "Asistana yazmak istediyseniz başına / koymadan yazın. Tüm komutlar: /yardim", yanitla=mid)
        elif ad == "/kota":
            self._arka_planda(self._kota_gonder, mid, None)
        elif ad == "/pano":
            if arg:
                self._yaz_sessiz("Kullanım: /pano", mid)
            elif not self._tekil_arka_planda("pano", self._pano_gonder, mid):
                self._yaz_sessiz("⏳ Bellek panosu hazırlanıyor.", mid)
        elif ad == "/cihaz":  # eşleşmiş cihaz varsa _cihaz_komutu karşılar
            self.yaz("Bot tek cihazda çalışıyor; eşleşmiş başka cihaz yok (`bellek kutu` ile eşleşir).", yanitla=mid)
        elif ad == "/calisan":
            self._arka_planda(self._calisan_gonder, mid, None)
        elif ad in ("/oneriler", "/oneri"):
            self._arka_planda(self._oneriler_gonder, mid)
        elif ad == "/kademe":
            if arg:
                self._yaz_sessiz("Kullanım: /kademe", mid)
            elif not self._tekil_arka_planda("kademe", self._kademe_gonder, mid, None):
                self._yaz_sessiz("⏳ İş modelleri hazırlanıyor.", mid)
        elif ad == "/yetki":
            self.yetki_komutu(arg, mid)
        elif ad == "/ses":
            self.ses_komutu(arg, mid)
        else:
            oneri = None if arg else benzer_komut(ad)
            if oneri:  # yazım hatası: asistana boşuna gitmesin, doğru komut dokunulabilir biçimde önerilir
                self.yaz(f"❓ {_kisalt(yazilan, 40)} diye bir komut yok. Bunu mu demek istediniz: /{oneri}\n"
                         "Asistana yazmak istediyseniz başına / koymadan yazın. Tüm komutlar: /yardim", yanitla=mid)
                return True
            return False  # tanınmayan komut: asistana düz metin olarak gider
        return True

    @staticmethod
    def yardim_metni(konu: str = "") -> str:
        """/yardim ya da /yardim <konu>; bilinmeyen konuda genel yardım ve konu listesi."""
        k = tr_katla(konu).strip()
        k = _YARDIM_ESLERI.get(k, k)
        if not k:
            return YARDIM
        if k in YARDIM_KONULARI:
            return YARDIM_KONULARI[k] + "\n\nTüm komutlar: /yardim"
        return (f"'{_kisalt(konu, 30)}' için ayrı bir yardım yok. Konular: " +
                " · ".join(f"/yardim {x}" for x in YARDIM_KONULARI) + "\n\n" + YARDIM)

    # ------------------------------------------------------------------ /bekleyen
    _BEKLEYEN_TURLERI = {"izin": "🔐 İzin isteği", "komut": "▶ Komut onayı", "onay": "🔐 Kasa onayı",
                         "evet": "❔ Evet/hayır sorusu", "tam_yetki": "🔓 Tam yetki sorusu", "oneri": "🗂 Bellek önerisi",
                         "form": "❓ Soru"}
    BEKLEYEN_AZAMI = 8

    def soru_turu(self, k: dict) -> str:
        return self._BEKLEYEN_TURLERI[k["tur"]]

    def acik_sorular(self) -> list[tuple[str | None, dict]]:
        """Yanıt bekleyen sorular, eskiden yeniye (form: kimlik None). OpenCode'da artık beklemeyen izinler ayıklanır."""
        simdi = time.time()
        with self.durum.kilit:
            adaylar = [(bid, dict(k)) for bid, k in self.durum.v["bekleyen"].items()
                       if k.get("tur") in SORU_TURLERI and A._tam_sayi(k.get("mesaj_id"))
                       and simdi - k.get("t", 0) <= BEKLEYEN_OMUR_SN]
        bayat, izin_onbellek = [], {}
        for bid, k in adaylar:
            if k["tur"] != "izin" or not isinstance(k.get("oturum"), str):
                continue
            sid = k["oturum"]
            if sid not in izin_onbellek:
                try:
                    izin_onbellek[sid] = {str(i.get("id")) for i in (self.oc.izinler(sid) or []) if isinstance(i, dict)}
                except OpenCodeHata:
                    izin_onbellek[sid] = None  # bilinmiyor: soru listede kalsın
            if izin_onbellek[sid] is not None and str(k.get("izin")) not in izin_onbellek[sid]:
                bayat.append(bid)
        if bayat:
            with self.durum.kilit:
                for bid in bayat:
                    self.durum.v["bekleyen"].pop(bid, None)
                self.durum.kaydet()
        kalan = [(bid, k) for bid, k in adaylar if bid not in bayat] + self.form_ilet.acik_sorular()
        return sorted(kalan, key=lambda x: x[1].get("t", 0))

    def bekleyen_komutu(self, mid: int) -> None:
        """Yanıt bekleyen her soruyu metni ve çalışan düğmeleriyle, özgün iletiye yanıt olarak yeniden gösterir."""
        simdi = time.time()
        kalan = self.acik_sorular()
        motor = [f"🔐 bellek onayı: {istek_adi(v)}" for v in self.uzak_onay.acik_istekler()]
        if motor:
            self._yaz_sessiz("\n".join(motor) + "\nDüğmesi yalnız bellek'in kendi iletisindedir.", mid)
        if not kalan:
            if not motor:
                self._yaz_sessiz("✓ Yanıt bekleyen soru yok.", mid)
            return
        gosterilen = kalan[-self.BEKLEYEN_AZAMI:]
        ust = f"⏳ {len(kalan)} soru yanıt bekliyor."
        if len(kalan) > len(gosterilen):
            ust += f" En yeni {len(gosterilen)} tanesini gösteriyorum."
        self._yaz_sessiz(ust + " Her düğme yalnız üstündeki soruyu yanıtlar.", mid)
        for bid, k in gosterilen:
            if not bid:
                self.form_ilet.yeniden_goster(k["fid"])
                continue
            kim = _kisalt(self.onaylar.is_adi(k), 40)
            dk = max(0, int((simdi - k.get("t", simdi)) // 60))
            ne_zaman = f"{dk} dk önce" if dk < 60 else f"{dk // 60} sa önce"
            metin = f"⬆️ {self.soru_turu(k)}{' · ' + kim if kim else ''} · {ne_zaman}"
            soru = self.onaylar.soru(k)
            if soru:
                metin += "\n\n" + soru[-1500:]
            try:
                idler = self.tg.gonder(self.chat, metin, yanitla=k["mesaj_id"], dugmeler=k.get("dugmeler"))
            except TelegramHata as e:
                gunluk("bekleyen notu gönderilemedi:", e)
                continue
            if idler:
                self.onaylar.not_eklendi(bid, idler[-1], metin)
                if isinstance(k.get("oturum"), str):
                    self.durum.esle(idler, k["oturum"])

    # ------------------------------------------------------------------ model / efor
    def _mevcut_ref(self, hedef: str) -> dict | None:
        try:
            return self.oc.oturum(hedef).get("model")
        except OpenCodeHata:
            return None

    def _model_katalogu(self) -> tuple[list[dict], list[str]]:
        """Açık sohbet modelleri + görünür katalog uyarıları. Arka uç kataloğu okunamaz/boş dönerse ya da son tam
        listede olan bir grup gelmezse menü bunu söyler; seçenekler sessizce eksilmez."""
        dizin = self.ayar["dizinler"][0]
        if hasattr(self.oc, "modeller_ayrintili"):
            liste, uyarilar = self.oc.modeller_ayrintili(dizin)
        else:
            liste, uyarilar = self.oc.modeller(dizin), []
        ms = [m for m in liste if sohbet_modeli(m)]
        gruplar = sorted({m["providerID"] for m in ms})
        uyarilar = list(uyarilar)
        with self.durum.kilit:
            onceki = self.durum.v.get("model_gruplari")
            kayip = sorted(set(onceki) - set(gruplar)) if isinstance(onceki, list) else []
            if kayip:
                uyarilar.append("Son tam listede olan şu gruplar bu kez gelmedi (katalog eksik olabilir): "
                                + ", ".join(kayip))
            if not [u for u in uyarilar if not u.startswith("Son tam listede")] and onceki != gruplar:
                self.durum.v["model_gruplari"] = gruplar  # yalnız arka uç uyarısı yokken "tam liste" sayılır
                self.durum.kaydet()
        # Grup kaydından SONRA: bu kalıcı uyarı "tam liste" kaydını engellemesin.
        ms, agy_uyari = agy_suz(self.oc, ms)
        if agy_uyari:
            uyarilar.append(agy_uyari)
        return ms, uyarilar

    def _modeller(self) -> list[dict]:
        return self._model_katalogu()[0]

    def _kota_gruplari(self) -> list[str] | None:
        """/kota kapsam notu için model seçicideki gruplar; katalog okunamazsa None (kota yine gösterilir)."""
        try:
            return sorted({m["providerID"] for m in self._model_katalogu()[0]})
        except Exception:  # noqa: BLE001
            return None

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
        yok = self.oc.agy_listede_yok() if hasattr(self.oc, "agy_listede_yok") else []
        ek = " agy'nin model listesinde yok." if metin.rpartition("/")[2] in yok else ""
        return None, f"Model bulunamadı: {metin}.{ek} Seçmek için yalnız /model yazın."

    def _model_ref_duzelt(self, ref: dict) -> tuple[dict, str | None]:
        """Ref'in eforunu model tanımına göre doğrular; desteklenmeyen efor gönderilmez ve kullanıcıya söylenir."""
        r = {k: v for k, v in (ref or {}).items() if k in ("providerID", "id", "variant") and v}
        if not r.get("providerID") or not r.get("id"):
            return r, None
        try:
            m, _ = self._model_bul(f"{r['providerID']}/{r['id']}")
        except OpenCodeHata:
            m = None
        return efor_duzelt(r, m)

    def _grup_sirasi(self, gruplar) -> list[str]:
        """Hesap grupları asistan-oc modeller ile aynı sırada: Claude, OpenCode Go, agy, Evren, ötekiler."""
        try:
            evren = evren_saglayicilari(self.ayar)
        except Exception:  # noqa: BLE001 — sıralama yardımcıdır; gruplar yine gösterilir
            evren = set()
        oncelik = {"claude-agent": 0, "claude-code": 1, "opencode-go": 2, "agy": 3}
        return sorted(set(gruplar), key=lambda p: (oncelik.get(p, 5 if p not in evren else 4), p))

    def _ham_gecis_engeli(self, hedef: str, saglayici_id: str) -> str | None:
        f = getattr(self.oc, "gecis_engeli", None)
        return f(hedef, saglayici_id) if callable(f) else None

    def _gecis_engeli(self, hedef: str, saglayici_id: str) -> str | None:
        """Süren iş oturumunda arka uç değişimi engellidir; asistan oturumunda etkin arka uçlar arasında geçilir."""
        engel = self._ham_gecis_engeli(hedef, saglayici_id)
        if not engel:
            return None
        if self._asistan_mi(hedef):
            etkin = getattr(self.oc, "etkin", None)
            hedef_uc = arka_uc_adi(saglayici_id)
            if isinstance(etkin, list) and hedef_uc not in etkin:
                return f"{hedef_uc} arka ucu kapalı (arka_uclar ayarı)"
            return None
        return engel

    def _agy_asistan_onayli(self) -> bool:
        if self.ayar.get("agy_asistan_onay") is True:
            return True
        with self.durum.kilit:
            return self.durum.v.get("agy_asistan_onay") is True

    def _agy_onay_gerekli(self, hedef: str, ref: dict) -> bool:
        return (self._asistan_mi(hedef)
                and (ref or {}).get("providerID") == "agy"
                and not self._agy_asistan_onayli())

    @staticmethod
    def _agy_onay_metni(ref: dict) -> str:
        return (
            "⚠️ agy'yi Telegram asistanı olarak kullanmak kişisel planlarda Google SSS nedeniyle hesap askıya "
            "alınma riski taşır (her Telegram mesajı agy'ye gider; agy iş oturumları bu onayı gerektirmez).\n\n"
            f"Riski kabul edip asistanı {ref_metni(ref)} modeline bağlamak istiyor musunuz?"
        )

    @staticmethod
    def _agy_onay_dugmeleri(bid: str) -> list:
        return [[
            {"text": "✅ Riski kabul ediyorum, bağla", "callback_data": f"ma|{bid}|e"},
            {"text": "✖ Vazgeç", "callback_data": f"ma|{bid}|x"},
        ]]

    def _oturum_ac_asistan(self, model: dict | None, *, agy_onay: bool = False) -> dict:
        dizin = self.ayar["dizinler"][0]
        ajan = self.ayar.get("asistan_ajan")
        if isinstance(self.oc, Bilesik):
            return self.oc.oturum_ac(dizin, model, ajan, agy_onay=(agy_onay or self._agy_asistan_onayli()))
        return self.oc.oturum_ac(dizin, model, ajan)

    def _asistan_arka_uca_gecir(self, ref: dict, *, agy_onay: bool = False) -> tuple[str, str]:
        """Asistan oturumunu başka bir arka uca (OpenCode / Claude Code CLI / agy CLI) bağlar.
        Önce o arka uçta kayıtlı ve canlı bir asistan oturumu varsa onu yeniden kullanır, yoksa yenisini açar."""
        hedef_uc = arka_uc_adi(ref.get("providerID"))
        with self.durum.kilit:
            eski_sid = self.durum.v.get("asistan_sid")
            kayitli = (self.durum.v.get("asistan_oturumlari") or {}).get(hedef_uc)
        eski_uc = oturum_arka_ucu(eski_sid) if eski_sid else None
        yeni_sid = None
        durum_notu = ""
        if isinstance(kayitli, str) and kayitli and oturum_arka_ucu(kayitli) == hedef_uc:
            try:
                s = self.oc.oturum(kayitli)
                if not (s.get("time") or {}).get("archived"):
                    self.oc.model_degistir(kayitli, ref)
                    yeni_sid = kayitli
                    durum_notu = f"{hedef_uc} asistan oturumuna geçildi"
            except OpenCodeHata as e:
                if "notfound" not in (e.etiket or "").lower().replace("_", ""):
                    return f"⚠️ Model değiştirilemedi: {e}", (eski_sid or "")
        if not yeni_sid:
            try:
                s = self._oturum_ac_asistan(ref, agy_onay=agy_onay)
            except OpenCodeHata as e:
                return f"⚠️ Model değiştirilemedi: {e}", (eski_sid or "")
            yeni_sid = s["id"]
            try:
                self.oc.baslik_ver(yeni_sid, self.ayar.get("asistan_baslik") or "Telegram Asistanı")
            except OpenCodeHata as e:
                gunluk("asistan başlığı verilemedi:", e)
            durum_notu = f"{hedef_uc} arka ucuna bağlandı"
        with self.durum.kilit:
            ao = self.durum.v.setdefault("asistan_oturumlari", {})
            if eski_sid and eski_uc:
                ao[eski_uc] = eski_sid
            ao[hedef_uc] = yeni_sid
            self.durum.v["asistan_sid"] = yeni_sid
            if agy_onay and ref.get("providerID") == "agy":
                self.durum.v["agy_asistan_onay"] = True
            self.durum.kaydet()
        gunluk(f"model (arka uç): {(eski_sid or '?')[-8:]} → {yeni_sid[-8:]} ({ref_metni(ref)})")
        return f"✓ '{self.baslik(yeni_sid)}' → {ref_metni(ref)}\n({durum_notu}; sonraki mesajdan itibaren geçerli)", yeni_sid

    def _uygula_sonuc(self, hedef: str, ref: dict, *, agy_onay: bool = False) -> tuple[str, str]:
        """Seçimi uygular; (sonuç metni, etkin hedef oturum kimliği) döner."""
        if self._asistan_mi(hedef):
            etkin = self.durum.v.get("asistan_sid")
            if isinstance(etkin, str) and etkin:
                hedef = etkin
        ref, efor_uyari = self._model_ref_duzelt(ref)
        engel = self._gecis_engeli(hedef, ref.get("providerID"))
        if engel:
            return f"⚠️ Model değiştirilemedi: {engel}.", hedef
        if self._asistan_mi(hedef) and self._ham_gecis_engeli(hedef, ref.get("providerID")):
            sonuc, yeni = self._asistan_arka_uca_gecir(ref, agy_onay=agy_onay)
            return ((f"ℹ️ {efor_uyari}\n{sonuc}" if efor_uyari and not sonuc.startswith("⚠️") else sonuc), yeni)
        try:
            self.oc.model_degistir(hedef, ref)
        except OpenCodeHata as e:
            return f"⚠️ Model değiştirilemedi: {e}", hedef
        if agy_onay and self._asistan_mi(hedef) and ref.get("providerID") == "agy":
            with self.durum.kilit:
                self.durum.v["agy_asistan_onay"] = True
                self.durum.kaydet()
        gunluk(f"model: {hedef[-8:]} → {ref_metni(ref)}")
        ek = f"ℹ️ {efor_uyari}\n" if efor_uyari else ""
        return f"{ek}✓ '{self.baslik(hedef)}' → {ref_metni(ref)}\n(sonraki yanıttan itibaren geçerli)", hedef

    def _uygula(self, hedef: str, ref: dict) -> str:
        """Seçimi uygular; kullanıcıya gösterilecek sonuç metnini döner."""
        return self._uygula_sonuc(hedef, ref)[0]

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

    def _model_hedefi(self, msg: dict, mid: int) -> str | None:
        """Bir iş iletisine yanıt olarak yazılan /model ve /efor o işin oturumuna, değilse asistan oturumuna uygulanır."""
        rt = msg.get("reply_to_message") or {}
        sid = self.durum.v["mesaj_oturum"].get(str(rt.get("message_id"))) if rt else None
        if sid and not self._asistan_mi(sid):
            return sid
        with self.durum.kilit:
            mevcut = self.durum.v.get("asistan_sid")
        if mevcut:
            return self._asistan_oturumu(mid, uyar=False) or mevcut
        return self._asistan_oturumu(mid)

    @staticmethod
    def _sayfa_dugmeleri(tur: str, bid: str, sayfa: int, sayfa_sayisi: int, geri: bool = False) -> list:
        satir = []
        if sayfa > 0:
            satir.append({"text": "◀ Önceki", "callback_data": f"{tur}|{bid}|s{sayfa - 1}"})
        if sayfa < sayfa_sayisi - 1:
            satir.append({"text": "Sonraki ▶", "callback_data": f"{tur}|{bid}|s{sayfa + 1}"})
        alt = ([{"text": "◀ Gruplar", "callback_data": f"{tur}|{bid}|g"}] if geri else []) + \
              [{"text": "✖ Kapat", "callback_data": f"{tur}|{bid}|x"}]
        return ([satir] if satir else []) + [alt]

    def _grup_sayfasi(self, sayfa):
        ms, uyarilar = self._model_katalogu()
        sayilar = collections.Counter(m["providerID"] for m in ms)
        gruplar = self._grup_sirasi(sayilar)
        ucretsizler = [m for m in ms if ucretsiz_model(m)]
        if ucretsizler:
            sayilar[UCRETSIZ_GRUP] = len(ucretsizler)
            gruplar = [UCRETSIZ_GRUP] + gruplar
        sayfa_sayisi = max(1, math.ceil(len(gruplar) / GRUP_SAYFA))
        sayfa = min(max(0, sayfa), sayfa_sayisi - 1)
        parca = gruplar[sayfa * GRUP_SAYFA:(sayfa + 1) * GRUP_SAYFA]
        return ms, uyarilar, gruplar, sayilar, parca, sayfa, sayfa_sayisi

    def _model_sayfasi(self, p, sayfa):
        ms, uyarilar = self._model_katalogu()
        ms = [m for m in ms if ucretsiz_model(m)] if p == UCRETSIZ_GRUP else [m for m in ms if m["providerID"] == p]
        sayfa_sayisi = max(1, math.ceil(len(ms) / MODEL_SAYFA))
        sayfa = min(max(0, sayfa), sayfa_sayisi - 1)
        return ms, uyarilar, ms[sayfa * MODEL_SAYFA:(sayfa + 1) * MODEL_SAYFA], sayfa, sayfa_sayisi

    def _grup_menusu(self, hedef: str, sayfa: int = 0) -> tuple[str, list, str]:
        """Grup (sağlayıcı/CLI) seçimi; sayfalı. Hedef oturuma geçilemeyen gruplar 🚫 ile görünür kalır."""
        ms, uyarilar, gruplar, sayilar, parca, sayfa, sayfa_sayisi = self._grup_sayfasi(sayfa)
        mevcut = self._mevcut_ref(hedef)
        sim = (mevcut or {}).get("providerID")
        bid = self.bekleyen_ekle({"tur": "mp", "hedef": hedef, "saglayicilar": parca, "sayfa": sayfa})
        dugmeler, satir, engelli = [], [], 0
        for i, p in enumerate(parca):
            sanal = p == UCRETSIZ_GRUP
            engel = None if sanal else self._gecis_engeli(hedef, p)
            engelli += bool(engel)
            cli = " (CLI)" if p in ("claude-code", "agy") else ""
            ad = "Ücretsiz" if sanal else p
            satir.append({"text": f"{'• ' if p == sim else ''}{'🚫 ' if engel else ''}{ad}{cli} · {sayilar[p]}",
                          "callback_data": f"mp|{bid}|{i}"})
            if len(satir) == 2:
                dugmeler.append(satir)
                satir = []
        if satir:
            dugmeler.append(satir)
        if self.ayar.get("bellek_vault"):
            dugmeler.append([{"text": "⚙️ İş modelleri", "callback_data": f"mp|{bid}|k"}])
        dugmeler += self._sayfa_dugmeleri("mp", bid, sayfa, sayfa_sayisi)
        tur = "asistan oturumu" if self._asistan_mi(hedef) else "iş oturumu"
        satirlar = [f"'{self.baslik(hedef)}' ({tur})", f"Şu an: {ref_metni(mevcut)}"]
        satirlar += [f"⚠️ {u}" for u in uyarilar]
        satirlar.append(f"\n{len(gruplar)} grup, {len(ms)} model"
                        + (f" · sayfa {sayfa + 1}/{sayfa_sayisi}" if sayfa_sayisi > 1 else "") + ". Grup seçin:")
        if engelli or any(self._gecis_engeli(hedef, p) for p in gruplar if p not in parca and p != UCRETSIZ_GRUP):
            satirlar.append("🚫 = bu oturum o gruba geçemez (dokununca nedeni ve modelleri görünür).")
        return "\n".join(satirlar), dugmeler, bid

    def _model_listesi_menusu(self, hedef: str, p: str, sayfa: int = 0) -> tuple[str, list]:
        """Bir grubun modelleri; sayfalı, kesilmeden. Geçilemeyen grupta seçim düğmesi yerine neden ve liste."""
        ms, uyarilar, parca, sayfa, sayfa_sayisi = self._model_sayfasi(p, sayfa)
        sanal = p == UCRETSIZ_GRUP
        engel = None if sanal else self._gecis_engeli(hedef, p)
        ad = "Ücretsiz" if sanal else p
        if engel or not ms:
            bid = self.bekleyen_ekle({"tur": "mp", "hedef": hedef, "saglayicilar": [], "sayfa": 0})
            if engel:
                adlar = ", ".join(m["id"] for m in ms) or "yok"
                metin = (f"🚫 {ad}: {engel}.\n\nModeller ({len(ms)}): {_kisalt(adlar, 3000)}\n\n"
                         f"Yeni iş için asistana yazın, ör.: \"{p}/{ms[0]['id'] if ms else '<model>'} ile yeni iş: …\"")
            else:
                metin = f"{ad} grubunda şu an model yok." + "".join(f"\n⚠️ {u}" for u in uyarilar)
            return metin, self._sayfa_dugmeleri("mp", bid, 0, 1, geri=True)
        bid = self.bekleyen_ekle({"tur": "mm", "hedef": hedef, "saglayici": p, "sayfa": sayfa,
                                  "modeller": [[m["providerID"], m["id"]] for m in parca]})
        dugmeler, satir = [], []
        for i, m in enumerate(parca):
            satir.append({"text": _kisalt(m.get("name") or m["id"], 30), "callback_data": f"mm|{bid}|{i}"})
            if len(satir) == 2:
                dugmeler.append(satir)
                satir = []
        if satir:
            dugmeler.append(satir)
        dugmeler += self._sayfa_dugmeleri("mm", bid, sayfa, sayfa_sayisi, geri=True)
        ek = f" · sayfa {sayfa + 1}/{sayfa_sayisi}" if sayfa_sayisi > 1 else ""
        not_ = (f"\n(Farklı arka uç: seçince asistan {arka_uc_adi(p)} oturumuna bağlanır.)"
                if self._asistan_mi(hedef) and self._ham_gecis_engeli(hedef, p) else "")
        if p == "agy":
            not_ += "".join(f"\n⚠️ {u}" for u in uyarilar if u.startswith("agy'nin model listesinde yok"))
        return f"{ad} — {len(ms)} model{ek}. Model seçin:{not_}", dugmeler

    def model_komutu(self, arg: str, mid: int, hedef: str | None = None) -> None:
        hedef = hedef or self._asistan_oturumu(mid)
        if not hedef:
            return
        try:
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
                if self._agy_onay_gerekli(hedef, ref):
                    bid = self.bekleyen_ekle({"tur": "ma", "hedef": hedef, "ref": ref})
                    self.yaz(self._agy_onay_metni(ref), yanitla=mid, dugmeler=self._agy_onay_dugmeleri(bid),
                             oturum=hedef, bidler=[bid])
                    return
                sonuc, yeni_hedef = self._uygula_sonuc(hedef, ref)
                self.yaz(sonuc, yanitla=mid, oturum=yeni_hedef)
                return
            metin, dugmeler, bid = self._grup_menusu(hedef)
        except OpenCodeHata as e:
            self.yaz(f"⚠️ Model kataloğu okunamadı: {_kisalt(str(e), 200)}", yanitla=mid)
            return
        self.yaz(metin, yanitla=mid, dugmeler=dugmeler, oturum=hedef, bidler=[bid])

    def efor_komutu(self, arg: str, mid: int, hedef: str | None = None) -> None:
        hedef = hedef or self._asistan_oturumu(mid)
        if not hedef:
            return
        mevcut = self._mevcut_ref(hedef)
        if not mevcut:
            self.yaz("Önce bir model seçin (/model).", yanitla=mid)
            return
        try:
            m, hata = self._model_bul(f"{mevcut['providerID']}/{mevcut['id']}")
        except OpenCodeHata as e:
            self.yaz(f"⚠️ Model kataloğu okunamadı: {_kisalt(str(e), 200)}", yanitla=mid)
            return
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
                 dugmeler=self._efor_dugmeleri(bid, vs, mevcut.get("variant")), oturum=hedef, bidler=[bid])

    def _model_geri_cagri(self, tur: str, kayit: dict, secim: str, cq: dict) -> None:
        mesaj_id = (cq.get("message") or {}).get("message_id")
        hedef = kayit.get("hedef")
        if self._asistan_mi(hedef):
            etkin = self.durum.v.get("asistan_sid")
            if isinstance(etkin, str) and etkin:
                hedef = etkin
        if secim == "x":
            self._cevapla(cq["id"])
            self._duzenle_sessiz(mesaj_id, "Kapatıldı; değişiklik yok.")
            return
        if tur == "mp" and secim == "k":
            self._cevapla(cq["id"])
            self._arka_planda(self._kademe_gonder, None, mesaj_id)
            return
        try:
            if tur in ("mp", "mm") and secim == "g":
                metin, dugmeler, _ = self._grup_menusu(hedef)
                self._cevapla(cq["id"])
                self._duzenle_sessiz(mesaj_id, metin, dugmeler)
            elif tur == "mp" and secim.startswith("s"):
                metin, dugmeler, _ = self._grup_menusu(hedef, int(secim[1:]))
                self._cevapla(cq["id"])
                self._duzenle_sessiz(mesaj_id, metin, dugmeler)
            elif tur == "mm" and secim.startswith("s"):
                metin, dugmeler = self._model_listesi_menusu(hedef, kayit["saglayici"], int(secim[1:]))
                self._cevapla(cq["id"])
                self._duzenle_sessiz(mesaj_id, metin, dugmeler)
            elif tur == "mp":
                p = kayit["saglayicilar"][int(secim)]
                metin, dugmeler = self._model_listesi_menusu(hedef, p)
                self._cevapla(cq["id"])
                self._duzenle_sessiz(mesaj_id, metin, dugmeler)
            elif tur == "mm":
                p, i = kayit["modeller"][int(secim)]
                m, _ = self._model_bul(f"{p}/{i}")
                ref = {"providerID": p, "id": i}
                if m is None:  # eski menü: model bu arada listeden kalkmış
                    self._cevapla(cq["id"], "Bu model artık listede yok")
                    self._duzenle_sessiz(mesaj_id, f"⚠️ {p}/{i} artık listede yok; değişiklik yapılmadı. /model ile yeniden seçin.")
                    return
                if self._agy_onay_gerekli(hedef, ref):
                    bid = self.bekleyen_ekle({"tur": "ma", "hedef": hedef, "ref": ref, "mesaj_id": mesaj_id})
                    self._cevapla(cq["id"])
                    self._duzenle_sessiz(mesaj_id, self._agy_onay_metni(ref), self._agy_onay_dugmeleri(bid))
                    return
                sonuc, yeni_hedef = self._uygula_sonuc(hedef, ref)
                self._cevapla(cq["id"])
                vs = varyantlar(m) if m else []
                if vs and not sonuc.startswith("⚠️"):
                    bid = self.bekleyen_ekle({"tur": "me", "hedef": yeni_hedef, "ref": ref, "secenekler": vs})
                    self._duzenle_sessiz(mesaj_id, sonuc + "\n\nEfor seçin:", self._efor_dugmeleri(bid, vs))
                else:
                    self._duzenle_sessiz(mesaj_id, sonuc + ("" if vs or sonuc.startswith("⚠️")
                                                            else "\n(bu modelde efor seçeneği yok)"))
            elif tur == "ma":
                ref = dict(kayit["ref"])
                if self._model_bul(f"{ref['providerID']}/{ref['id']}")[0] is None or not self._asistan_mi(hedef):
                    self._cevapla(cq["id"], "Bu seçim artık geçerli değil")
                    self._duzenle_sessiz(mesaj_id, "⚠️ Bu seçim artık geçerli değil; değişiklik yapılmadı. /model ile yeniden seçin.")
                    return
                sonuc, yeni_hedef = self._uygula_sonuc(hedef, ref, agy_onay=True)
                self._cevapla(cq["id"])
                try:
                    m, _ = self._model_bul(f"{ref['providerID']}/{ref['id']}")
                except OpenCodeHata:
                    m = None
                vs = varyantlar(m) if m and not ref.get("variant") else []
                if vs and not sonuc.startswith("⚠️"):
                    bid = self.bekleyen_ekle({"tur": "me", "hedef": yeni_hedef, "ref": ref, "secenekler": vs})
                    self._duzenle_sessiz(mesaj_id, sonuc + "\n\nEfor seçin:", self._efor_dugmeleri(bid, vs))
                else:
                    self._duzenle_sessiz(mesaj_id, sonuc + ("" if vs or sonuc.startswith("⚠️") or ref.get("variant")
                                                            else "\n(bu modelde efor seçeneği yok)"))
            elif tur == "me":
                ref = dict(kayit["ref"])
                if (self._model_bul(f"{ref['providerID']}/{ref['id']}")[0] is None
                        or self._agy_onay_gerekli(hedef, ref)):  # eski menü
                    self._cevapla(cq["id"], "Bu seçim artık geçerli değil")
                    self._duzenle_sessiz(mesaj_id, "⚠️ Bu seçim artık geçerli değil; değişiklik yapılmadı. /model ile yeniden seçin.")
                    return
                if secim != "d":
                    ref["variant"] = kayit["secenekler"][int(secim)]
                self._cevapla(cq["id"])
                self._duzenle_sessiz(mesaj_id, self._uygula(hedef, ref))
        except OpenCodeHata as e:
            self._cevapla(cq["id"], "Model kataloğu okunamadı")
            self._duzenle_sessiz(mesaj_id, f"⚠️ Model kataloğu okunamadı: {_kisalt(str(e), 200)}")

    def son_yanit(self, mid: int) -> None:
        """/son: asistan oturumunun son yanıtı ve çalışıp çalışmadığı."""
        aktif = self._asistan_oturumu(mid, ac=False)
        if not aktif:
            return
        try:
            son = next((son_metin(m) for m in self.oc.mesajlar(aktif, 10, tur="assistant") if son_metin(m)), "")
            calisiyor = (self.oc.calisiyor(aktif) if hasattr(self.oc, "calisiyor")
                         else aktif in self.oc.calisanlar())
        except OpenCodeHata as e:
            self.yaz(f"⚠️ OpenCode'a erişilemiyor: {_kisalt(str(e), 200)}", yanitla=mid)
            return
        if not calisiyor:
            durum = "beklemede"
        elif self._izleniyor(aktif):
            durum = "⚙️ şu an çalışıyor; bitince yanıt gelecek"
        else:
            durum = "⚙️ şu an çalışıyor; bitince yanıt gelmez (bot bu turu izlemiyor), /son ile yeniden bakın"
        self.yaz(f"💬 {self.baslik(aktif)} · son yanıt ({durum})\n\n{telegram_duz(son) or '(metin yanıtı yok)'}",
                 yanitla=mid, oturum=aktif)

    def kalici_sesli_mod(self) -> bool:
        with self.durum.kilit:
            return bool(self.durum.v.get("sesli_yanit_modu"))

    def _sesli_mod_yaz(self, acik: bool) -> None:
        with self.durum.kilit:
            self.durum.v["sesli_yanit_modu"] = bool(acik)
            self.durum.kaydet()
        gunluk("kalıcı sesli yanıt:", "açık" if acik else "kapalı")

    def _ses_menusu(self) -> tuple[str, list]:
        """/ses: durum ve tek dokunuşla aç/kapat. Düğme istenen durumu taşır (ters çevirmez): çift dokunuş ya da eski
        bir menü durumu yanlışlıkla geri almaz."""
        acik, izinli = self.kalici_sesli_mod(), bool(self.ayar.get("sesli_yanit", True))
        metin = (f"{'🔊' if acik else '🔇'} Kalıcı sesli yanıt: {'açık' if acik else 'kapalı'}\n\n"
                 + ("Her yanıt metnin yanında sesli de gelir." if acik else
                    "Yanıtlar yalnız sesli mesajınızda ya da siz istediğinizde sesli gelir."))
        if not izinli:
            metin += "\n⚠️ Ayar dosyasında sesli_yanit kapalı; sesli yanıt gönderilmez."
        metin += "\n\nMetinle: /ses ac · /ses kapat"
        dugmeler = []
        if acik or izinli:
            dugmeler.append([{"text": "🔇 Sesi kapat" if acik else "🔊 Sesi aç", "callback_data": f"sm|0|{0 if acik else 1}"}])
        return metin, dugmeler + [[{"text": "✖ Menüyü kapat", "callback_data": "sm|0|x"}]]

    def _ses_dugmesi(self, cq: dict, secim: str) -> None:
        mesaj_id = (cq.get("message") or {}).get("message_id")
        if secim == "x":
            self._cevapla(cq["id"])
            self._duzenle_sessiz(mesaj_id, f"Kalıcı sesli yanıt: {'açık' if self.kalici_sesli_mod() else 'kapalı'} (/ses)")
            return
        if secim not in ("0", "1"):
            self._cevapla(cq["id"], "Geçersiz seçim.")
            return
        acik = secim == "1"
        if acik and not self.ayar.get("sesli_yanit", True):
            self._cevapla(cq["id"], "Ayar dosyasında sesli_yanit kapalı; açılamadı.")
        else:
            if acik != self.kalici_sesli_mod():
                self._sesli_mod_yaz(acik)
            self._cevapla(cq["id"], "Sesli yanıt açıldı" if acik else "Sesli yanıt kapatıldı")
        self._duzenle_sessiz(mesaj_id, *self._ses_menusu())

    def _kalici_sesli_mod_ayarla(self, acik: bool, mid: int) -> bool:
        if acik and not self.ayar.get("sesli_yanit", True):
            self.yaz("⚠️ Ayar dosyasında sesli_yanit kapalı olduğu için kalıcı sesli yanıt açılamadı.", yanitla=mid)
            return False
        self._sesli_mod_yaz(acik)
        if acik:
            self.yaz("🔊 Kalıcı sesli yanıt açıldı. Siz kapatana kadar her yanıt sesli de gelecek. (/ses kapat)", yanitla=mid)
        else:
            self.yaz("🔇 Kalıcı sesli yanıt kapatıldı. Bundan sonra yalnız sesli mesajlarınızda ya da o turda ses "
                     "istediğinizde sesli yanıt gelir. (/ses ac)", yanitla=mid)
        return True

    def ses_komutu(self, arg: str, mid: int) -> None:
        a = tr_katla(arg).strip()
        if not a or a == "durum":
            metin, dugmeler = self._ses_menusu()
            self.yaz(metin, yanitla=mid, dugmeler=dugmeler)
        elif a in ("ac", "on", "1", "evet", "baslat", "kalici"):
            self._kalici_sesli_mod_ayarla(True, mid)
        elif a in ("kapat", "off", "0", "hayir", "kes", "dur", "durdur"):
            self._kalici_sesli_mod_ayarla(False, mid)
        else:
            self.yaz("Kullanım: /ses · /ses ac · /ses kapat", yanitla=mid)

    # ------------------------------------------------------------------ yönlendirme
    def yonlendir(self, metin: str, mid: int, yanit_oturumu: str | None = None, sesli: bool = False,
                  sesli_istek: bool | None = None, onay_baglami: str = "", isaret: str = "",
                  bot_notu: str = "") -> None:
        """Her mesaj tek asistan oturumuna gider; hangi işe/oturuma gideceğine asistan karar verir."""
        ham = metin
        tercih = KD.kalici_istek(ham) if self.ayar.get("bellek_vault") and not onay_baglami else None
        if tercih:
            self._arka_planda(self._kademe_soz, mid, *tercih)
            return
        kalici_istek = SES.kalici_sesli_mod_istegi(ham)
        if kalici_istek == "ac":
            self._kalici_sesli_mod_ayarla(True, mid)
            if SES.sadece_kalici_ses_komutu_mu(ham):
                return
            sesli_istek = False  # kalıcı mod zaten açık; tek seferlik uyarı gürültüsü olmasın
        elif kalici_istek == "kapat":
            self._kalici_sesli_mod_ayarla(False, mid)
            sesli = False
            sesli_istek = False
            if SES.sadece_kalici_ses_komutu_mu(ham):
                return
        sid = self._asistan_oturumu(mid)
        if not sid:
            return
        if sesli_istek is None:
            sesli_istek = SES.sesli_yanit_istegi(ham)
        sesli_engelle = (kalici_istek is None) and (not sesli_istek) and SES.sesli_yanit_reddi(ham)
        bekleyen = self.isaretler.bekleyenleri_al()  # önceki emoji tepkisi / sabitleme: tek başına tur açmaz
        metin += onay_baglami + isaret + self.isaretler.bekleyen_metni(bekleyen)
        self.isaretler.kaydet(mid, ham, "kullanıcı")
        ilgili_is = yanit_oturumu if yanit_oturumu and not self._asistan_mi(yanit_oturumu) else None
        if ilgili_is:
            metin += (f"\n\n[Kullanıcı bu mesajı '{self.baslik(yanit_oturumu)}' ({yanit_oturumu}) oturumuyla ilgili "
                      "bir Telegram iletisine yanıt olarak yazdı.]")
        if not self._asistana_ilet(metin, mid, sesli=sesli, ham=ham, sesli_istek=bool(sesli_istek),
                                   sesli_engelle=sesli_engelle, ilgili_is=ilgili_is, bot_notu=bot_notu):
            self.isaretler.geri_koy(bekleyen)

    # ------------------------------------------------------------------ asistan kipi
    def _kullanici_sinyali_kaydet(self) -> None:
        """Araya giren kullanıcı iletisi (düz "dur" vb.): _oto_kilit altında otomatik onay sayacını sıfırlar ve
        son_ileti'yi günceller (o sırada gönderilen onay varsa bitmesini bekler)."""
        with self._oto_kilit, self.durum.kilit:
            self.durum.v["oto_onay_sayisi"] = 0
            self.durum.v["son_ileti"] = time.time()
            self.durum.kaydet()

    def _bekleyen_ek_is_sayisi(self, sid: str) -> int:
        with self.durum.kilit:
            liste = (self.durum.v.get("bitince") or {}).get(sid)
            if not isinstance(liste, list):
                return 0
            return sum(1 for k in liste if isinstance(k, dict) and k.get("evre") != "durdu")

    def _uzak_is_durdur(self, iid: str, mid: int, on_notlar: list[str] | None = None) -> bool:
        """Öteki cihazdaki işin iletisine yanıt olarak yazılan düz "dur": iş sürüyorsa durdurma isteyip True döner.
        Bekleyen bitince ek işleri her dalda düşürülür. İş bitmişse ya da durdurma isteği hata verirse False döner
        (asistan turu kesme + bot notuyla iletme yoluna)."""
        self._kullanici_sinyali_kaydet()
        try:
            c = self.kutu_gerek()
            r = CIHAZ.is_bul(CIHAZ.durum(c), iid)
            hedef_iid = r["id"]
            ek_sayi = self._bekleyen_ek_is_sayisi(hedef_iid)
            if r.get("durum") in CIHAZ.SON_DURUMLAR:
                durum_ad = CIHAZ.DURUM_ADI.get(r["durum"], r["durum"])
                ad = r.get("baslik") or hedef_iid
                self.bitince.durdur(hedef_iid, "iş durduruldu")
                if on_notlar is not None:
                    ek_not = f" Bekleyen {ek_sayi} ek iş durduruldu." if ek_sayi else ""
                    on_notlar.append(f"Yanıtlanan '{ad}' ({hedef_iid}) uzak işi zaten bitmiş ({durum_ad}).{ek_not}")
                self._yaz_sessiz(f"ℹ️ Bu uzak iş zaten bitmiş ({durum_ad}): {ad}", mid)
                return False
            CIHAZ.is_durdur(c, hedef_iid)
            self.bitince.durdur(hedef_iid, "iş durduruldu")
            self._yaz_sessiz(f"⏹ {r['yapan_ad']} cihazına durdurma isteği yollandı: {r.get('baslik') or hedef_iid}", mid)
            return True
        except CIHAZ.CihazHata as e:
            hata = _kisalt(str(e), 200)
            ek_sayi = self._bekleyen_ek_is_sayisi(iid)
            self.bitince.durdur(iid, "iş durduruldu")
            if on_notlar is not None:
                ek_not = f" Bekleyen {ek_sayi} ek iş durduruldu." if ek_sayi else ""
                on_notlar.append(f"Yanıtlanan ({iid}) uzak işi durdurulurken hata alındı ({_kisalt(str(e), 120)}).{ek_not}")
            self._yaz_sessiz(f"⚠️ Durdurulamadı: {hata}", mid)
            return False

    def _dur_komutu(self, msg: dict, mid: int, on_notlar: list[str] | None = None) -> str | None:
        """Düz "dur" iletisi:
        - Güvenli durdurma hiçbir Telegram gönderimine bağlı değildir: önce bütün durdurma işlemleri (oc.durdur,
          _is_bitir, bitince.durdur), sonra hata yutan bildirimler (_yaz_sessiz; mesaj_oturum eşlemesi korunarak).
        - Bir iş oturumunun iletisine yanıtsa ve o iş GERÇEKTEN durdurulursa None döner (asistana gitmez).
        - İş zaten boşta/bitmişse, durdurma hata verirse veya diğer her "dur"da çalışan asistan turunu (yanıtlanan
          eski asistan oturumu da çalışıyorsa onu da) keser; etkin asistan oturumu varsa iletiyi normal yoldan
          asistana iletilmesi için doğru bağlam notuyla (boş olabilir) döner. Oturum yoksa yeni oturum açmaz."""
        self._kullanici_sinyali_kaydet()
        rt = msg.get("reply_to_message") or {}
        rt_sid = self.durum.v["mesaj_oturum"].get(str(rt.get("message_id"))) if rt else None
        bildirimler: list[tuple[str, str | None]] = []
        notlar: list[str] = list(on_notlar or ())
        bitince_hedefleri: list[str] = []
        # 1) İş oturumunun iletisine yanıt: yalnız gerçekten durdurulduysa burada bitir.
        if rt_sid and not self._asistan_mi(rt_sid):
            baslik = self.baslik(rt_sid)
            ek_sayi = self._bekleyen_ek_is_sayisi(rt_sid)
            ek_not = f" Bekleyen {ek_sayi} ek iş durduruldu." if ek_sayi else ""
            try:
                if self.oc.durdur(rt_sid) is not False:
                    self._is_bitir(rt_sid, takip=True)  # kesilen turun sonucu asistana iletilmez
                    self.bitince.durdur(rt_sid, "iş durduruldu")
                    self._yaz_sessiz(f"⏹ Durduruldu: {baslik}", mid, oturum=rt_sid)
                    return None
                bitince_hedefleri.append(rt_sid)
                bildirimler.append((f"ℹ️ Durdurulacak bir şey yok, çalışan tur yoktu: {baslik}", rt_sid))
                notlar.append(f"Yanıtlanan '{baslik}' ({rt_sid}) oturumunda çalışan tur yoktu.{ek_not}")
            except OpenCodeHata as e:
                bitince_hedefleri.append(rt_sid)
                bildirimler.append((f"⚠️ Durdurulamadı: {_kisalt(str(e), 200)}", rt_sid))
                notlar.append(f"Yanıtlanan '{baslik}' ({rt_sid}) oturumu durdurulurken hata alındı "
                              f"({_kisalt(str(e), 120)}).{ek_not}")
        # 2) Diğer her "dur" (veya boşta/hatalı iş yanıtı): önce bütün oc.durdur, sonra bitince.durdur, sonra bildirim.
        hedefler: list[str] = []
        if rt_sid and self._asistan_mi(rt_sid):
            try:
                eski_calisiyor = (self.oc.calisiyor(rt_sid) if hasattr(self.oc, "calisiyor")
                                  else rt_sid in self.oc.calisanlar())
            except OpenCodeHata:
                # Durum bilinmiyorsa oturumu çalışıyor varsayıp durdurmayı dene (hata olursa bildirilir).
                eski_calisiyor = True
            if eski_calisiyor:
                hedefler.append(rt_sid)
        asid = self._asistan_oturumu(mid, ac=False, yok_notu=" Çalışan işleri görmek için /calisan.")
        if asid and asid not in hedefler:
            hedefler.append(asid)
        durdurulanlar: list[str] = []
        kesilenler: list[str] = []
        hatalar: list[str] = []
        for s in hedefler:
            baslik = self.baslik(s)
            try:
                if self.oc.durdur(s) is not False:
                    durdurulanlar.append(s)
                    bildirimler.append((f"⏹ Durduruldu: {baslik}", s))
                    kesilenler.append(f"'{baslik}' ({s})")
            except OpenCodeHata as e:
                hata = _kisalt(str(e), 200)
                bildirimler.append((f"⚠️ Durdurulamadı: {hata}", s))
                hatalar.append(f"'{baslik}' ({s}): {_kisalt(str(e), 120)}")
        for s in (*bitince_hedefleri, *(x for x in durdurulanlar if x not in bitince_hedefleri)):
            self.bitince.durdur(s, "iş durduruldu")
        for metin, oturum in bildirimler:
            self._yaz_sessiz(metin, mid, oturum=oturum)
        if not asid:
            return None
        parcalar = list(notlar)
        if kesilenler:
            parcalar.append(f"Bot bu \"dur\" üzerine çalışan asistan turunu durdurdu: {', '.join(kesilenler)}.")
        if hatalar:
            parcalar.append(f"Bot çalışan asistan turunu durdurmayı denedi ancak hata aldı: {'; '.join(hatalar)}.")
        if not parcalar:
            return ""
        parcalar.append("Süren bir iş varsa durdur, henüz başlamadıysa başlatma.")
        return "\n\n[Bot notu — kullanıcı yazmadı] " + " ".join(parcalar)

    def _asistan_oturumu(self, mid: int | None = None, ac: bool = True, uyar: bool = True,
                         yok_notu: str = "") -> str | None:
        """Asistan oturumunun kimliği; yoksa, silinmiş ya da arşivlenmişse yenisini açar ve kullanıcıya söyler.
        OpenCode'a ulaşılamazsa None (uyar=True ise kullanıcıya söylenir; yeni oturum açılmaz).
        ac=False: yalnız bakan/durduran işlemler (/son, /aktif, düz "dur") için; oturum yoksa açmaz, kullanıcıya söyler."""
        with self.durum.kilit:
            sid = self.durum.v.get("asistan_sid")
        neden = "ilk kez"
        if sid:
            try:
                s = self.oc.oturum(sid)
                if not (s.get("time") or {}).get("archived"):
                    return sid
                neden = "önceki oturum arşivlenmişti"
            except OpenCodeHata as e:
                if "notfound" not in (e.etiket or "").lower().replace("_", ""):
                    if uyar:
                        self._yaz_sessiz(f"⚠️ OpenCode'a erişilemiyor; mesaj asistana iletilmedi: {_kisalt(str(e), 200)}", mid)
                    return None
                neden = "önceki oturum bulunamadı"
        if not ac:
            if uyar:
                self._yaz_sessiz(f"ℹ️ Asistan oturumu yok ({neden if sid else 'henüz açılmadı'}); bir mesaj yazınca açılır.{yok_notu}", mid)
            return None
        istenen = self._asistan_modeli()
        ref, efor_uyari = self._model_ref_duzelt(istenen)
        try:
            s = self._oturum_ac_asistan(ref)
        except OpenCodeHata as e:
            self._yaz_sessiz(f"⚠️ Asistan oturumu açılamadı; mesaj iletilmedi: {_kisalt(str(e), 200)}", mid)
            return None
        yeni = s["id"]
        try:
            self.oc.baslik_ver(yeni, self.ayar.get("asistan_baslik") or "Telegram Asistanı")
        except OpenCodeHata as e:
            gunluk("asistan başlığı verilemedi:", e)
        with self.durum.kilit:
            self.durum.v["asistan_sid"] = yeni
            self.durum.v.setdefault("asistan_oturumlari", {})[oturum_arka_ucu(yeni)] = yeni
            self.durum.kaydet()
        gunluk(f"asistan oturumu açıldı: {yeni} ({neden})")
        yap = self.ayar.get("asistan_model")
        if (isinstance(yap, dict) and isinstance(ref, dict) and yap.get("providerID") and yap.get("id")
                and (yap.get("providerID"), yap.get("id")) != (ref.get("providerID"), ref.get("id"))):
            self._yaz_sessiz(f"ℹ️ Yapılandırılan asistan modeli {yap.get('providerID')}/{yap.get('id')} kullanılamadığı "
                             f"için asistan {ref_metni(ref)} ile açıldı.", mid)
        if efor_uyari:
            self._yaz_sessiz(f"ℹ️ {efor_uyari}", mid)
        if sid:  # ilk kurulumda değil, kayıp oturumun yerine açıldıysa haber ver
            self._yaz_sessiz(f"🤖 Yeni asistan oturumu açıldı ({neden}).", mid)
        return yeni

    def _asistan_modeli(self):
        """Ayardaki asistan modeli; arka ucu kapalıysa kurulu CLI'ye düşer (arka_uc.asistan_modeli)."""
        etkin = getattr(self.oc, "etkin", None)
        return asistan_modeli(self.ayar, etkin) if isinstance(etkin, list) else self.ayar.get("asistan_model")

    def _asistan_sidleri(self) -> set[str]:
        with self.durum.kilit:
            kume: set[str] = set()
            s = self.durum.v.get("asistan_sid")
            if isinstance(s, str) and s:
                kume.add(s)
            ao = self.durum.v.get("asistan_oturumlari")
            if isinstance(ao, dict):
                kume.update(x for x in ao.values() if isinstance(x, str) and x)
            return kume

    def _asistan_mi(self, sid: str | None) -> bool:
        return bool(sid) and sid in self._asistan_sidleri()

    def _asistana_ilet(self, metin: str, mid: int | None, sesli: bool = False, sessiz: bool = False,
                       ham: str | None = None, kaynak_is: str | None = None,
                       sesli_istek: bool = False, sesli_engelle: bool = False, ilgili_is: str | None = None,
                       bot_notu: str = "") -> bool:
        """Metni asistan oturumuna yollar ve yanıtını izler (yanıt Telegram'a gelir). Gidemezse False.
        ham: kullanıcının değiştirilmemiş metni (asistan-oc --kullanici-mesaji bunu taşır; C6).
        kaynak_is: iş sonucu iletiliyorsa işin oturumu; yanıttaki düğmeler ve Telegram yanıt eşlemesi ona bağlanır.
        ilgili_is: kullanıcının sözünün ait olduğu iş; yanıttaki evet/hayır sorusuna yalnız bağlam olarak yazılır.
        sesli_istek: kullanıcı bu turda açıkça sesli yanıt istedi (metne ek olarak yerel TTS ile ses gönderilir). Ses
        kararı yalnız koddadır (ayar, sesli mesaj, açık istek); modele sesle ilgili not gitmez.
        sesli_engelle: kullanıcı yalnız bu turda sesli yanıt istemedi (kalıcı modu kapatmadan bu turu susturur)."""
        sid = self._asistan_oturumu(mid, uyar=not sessiz)
        if not sid:
            return False
        if sesli:
            metin += SES_NOTU
        if ham is not None:  # kullanıcının iletisi: taklit bot notu etkisizleşir, art arda onay sayacı sıfırlanır
            metin = _botsuz(metin)
            with self.durum.kilit:
                self.durum.v["oto_onay_sayisi"] = 0
                self.durum.v["son_ileti"] = time.time()  # gönderim sürerken de araya giren ileti görülsün
                # İş sonucundan sonra ilk kullanıcı iletisi: sonuç turu hâlâ sürüyorsa yanıtlar karışır, işaret kalır.
                if not any(isinstance(k, dict) and k.get("sid") == sid and k.get("kaynak_is")
                           for k in (self.durum.v.get("izlenen") or {}).values()):
                    self.durum.v.pop("is_sonucu_t", None)
        if bot_notu:
            metin += bot_notu
        if kaynak_is:
            with self.durum.kilit:
                self.durum.v["is_sonucu_t"] = time.time()
        yetki_notu, yetki_bitis = self._yetki_notu(sid, ham is not None)
        metin += yetki_notu
        try:
            mesaj = self.oc.gonder(sid, metin)
        except OpenCodeHata as e:
            gunluk("asistana gönderilemedi:", e)
            if not sessiz:
                self._yaz_sessiz(f"⚠️ Mesaj asistana iletilemedi: {_kisalt(str(e), 200)}", mid)
            return False
        if yetki_notu:
            self._yetki_bildirildi(sid, yetki_bitis)
        kayit = {"sid": sid, "mesaj_id": mesaj["id"], "metin": ayikla(metin), "mid": mid, "durum_mid": None,
                 "gonderim_ms": time.time() * 1000, "basla": time.time()}
        if sesli:
            kayit["sesli"] = True
        if sesli_istek:
            kayit["sesli_istek"] = True
        if sesli_engelle:
            kayit["sesli_engelle"] = True
        if ham is not None:
            kayit["ham"] = ham
        if kaynak_is:
            kayit["kaynak_is"] = kaynak_is
        if ilgili_is:
            kayit["ilgili_is"] = ilgili_is
        with self.durum.kilit:
            self.durum.v.setdefault("izlenen", {})[kayit["mesaj_id"]] = kayit
            if kaynak_is:  # gönderim sürerken gelen kullanıcı iletisi kilidi kaldırmış olabilir
                self.durum.v["is_sonucu_t"] = time.time()
            if mid is not None and not sessiz:
                self.durum.v["asistan_mid"] = mid
            self.durum.kaydet()
        if mid is not None:
            self.durum.esle([mid], sid)
            if not sessiz:
                self._eylem("typing")
        self._izleyici_baslat(kayit)
        return True

    def _isler_oku(self) -> int:
        """asistan-oc'un kuyruğa eklediği yeni işleri durum'a alır; eklenen iş sayısı."""
        yol = self.durum.yol.parent / KUYRUK_ADI
        with self.durum.kilit:
            ofset = int(self.durum.v.get("isler_ofset") or 0)
        try:
            boyut = yol.stat().st_size
        except FileNotFoundError:
            return 0
        if boyut < ofset:  # dosya kesilmiş/yeniden oluşturulmuş
            ofset = 0
        if boyut == ofset:
            return 0
        try:
            with open(yol, "rb") as f:
                try:  # asistan-oc yazarken yarım satır okunmasın diye paylaşımlı kilit (yazan LOCK_EX alır)
                    fcntl.flock(f, fcntl.LOCK_SH)
                except OSError:
                    pass
                f.seek(ofset)
                veri = f.read()
        except OSError as e:
            gunluk("iş kuyruğu okunamadı:", e)
            return 0
        son = veri.rfind(b"\n")
        if son < 0:
            return 0
        n, bildirimler, durdurulan = 0, [], []
        satirlar = veri[:son + 1].splitlines()
        acilislar = self._acilis_zamanlari(satirlar)
        with self.durum.kilit:
            isler = self.durum.v.setdefault("isler", {})
            takip = self.durum.v.get("takip") if isinstance(self.durum.v.get("takip"), dict) else {}
            for satir in satirlar:
                try:
                    k = json.loads(satir)
                except ValueError:
                    continue
                bitince = self.bitince.kuyruk_satiri(k)
                if bitince is not None:
                    bildirimler += bitince
                    continue
                if isinstance(k, dict) and k.get("tur") == "cihaz" and isinstance(k.get("is"), str):
                    self.is_izle({"id": k["is"]})  # öteki cihaza verilen iş: durumunu _kutu_dongusu bildirir
                    continue
                if not (isinstance(k, dict) and isinstance(k.get("sid"), str)):
                    continue
                if k.get("tur") == "ac" and not k.get("cihaz"):  # yazılan (`gonder`) oturum kullanıcının olabilir: kapsanmaz
                    self._kapsama_al(k["sid"], k.get("t"), acilislar.get(k["sid"]))
                if k.get("tur") == "durdur":  # asistan-oc durdur: kesilen işin sonucu asistana iletilmez (B6)
                    isler.pop(k["sid"], None)
                    takip.pop(k["sid"], None)
                    durdurulan.append(k["sid"])
                    continue
                if not isinstance(k.get("mesaj_id"), str):
                    continue
                kmid = k.get("mid")
                yeni = {
                    "sid": k["sid"], "baslik": str(k.get("baslik") or ""), "mesaj_id": k["mesaj_id"],
                    "metin": str(k.get("metin") or ""), "gonderim_ms": float(k.get("gonderim_ms") or 0),
                    "basla": time.time(), "evre": "bekliyor",
                    # İşi isteyen Telegram iletisi asistanın o anki turundan gelir (asistan_mid yarışı).
                    "mid": kmid if isinstance(kmid, int) and not isinstance(kmid, bool) else self.durum.v.get("asistan_mid")}
                if k.get("sesli_istek"):
                    yeni["sesli_istek"] = True
                self.form_ilet.kaynak_kaydet(k["sid"], k["mesaj_id"], acan=k.get("tur") == "ac")
                eski = isler.get(k["sid"])
                if isinstance(eski, dict) and eski.get("evre") != "takip":
                    # Aynı oturuma ikinci iş: öncekinin sonucu beklenirken üzerine yazılmaz, sıraya girer.
                    eski.setdefault("sonraki", []).append(yeni)
                else:
                    isler[k["sid"]] = yeni
                n += 1
            yeni_ofset = ofset + son + 1
            self.durum.v["isler_ofset"] = yeni_ofset
            self.durum.kaydet()  # önce durum diske: kuyruk boşaltılıp çökülürse okunan işler kaybolmasın
            if yeni_ofset == boyut and self._kuyrugu_bosalt(yol, boyut):
                self.durum.v["isler_ofset"] = 0
                self.durum.kaydet()
        for metin, kayit in bildirimler:
            self._yaz_sessiz(metin, kayit.get("mid"))
        for sid in durdurulan:
            self.bitince.durdur(sid, "iş durduruldu")
        return n

    @staticmethod
    def _kuyrugu_bosalt(yol, boyut: int) -> bool:
        """Kuyruğun tamamı okunduysa dosyayı boşaltır: iş metinleri (60K'ya kadar) diskte birikmez.
        Yazan (asistan-oc) O_APPEND + LOCK_EX kullanır; aynı kilit altında boyut değişmediyse kesmek güvenlidir.
        Kesip durum kaydedilmeden çökülürse bir sonraki okuma boyut < ofset görüp başa döner."""
        try:
            with open(yol, "r+b") as f:
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                try:
                    if os.fstat(f.fileno()).st_size != boyut:
                        return False  # bu arada yeni iş eklendi: bir sonraki yoklamada okunur
                    f.truncate(0)
                    return True
                finally:
                    fcntl.flock(f, fcntl.LOCK_UN)
        except OSError:
            return False

    def _is_guncelle(self, sid: str, **alanlar) -> None:
        with self.durum.kilit:
            g = (self.durum.v.get("isler") or {}).get(sid)
            if isinstance(g, dict):
                g.update(alanlar)
                self.durum.kaydet()

    def _is_bitir(self, sid: str, takip: bool = False) -> None:
        """İşi izlemeden düşürür; takip=True ise devam yanıtı takibinden de (durdurulan iş: B6)."""
        with self.durum.kilit:
            a = (self.durum.v.get("isler") or {}).pop(sid, None) is not None
            b = takip and isinstance(self.durum.v.get("takip"), dict) and self.durum.v["takip"].pop(sid, None) is not None
            if a or b:
                self.durum.kaydet()

    ILET_DENEME = 3  # asistana iletilemeyen iş sonucu bu kadar denemeden sonra Telegram'a doğrudan gelir

    def _is_sonucu_gonder(self, sid: str, iz: dict, cevap: str, sonu: str, hata: str = "") -> bool:
        """Sonucu asistana iletir; asistan (kota, model hatası, OpenCode) art arda ILET_DENEME kez alamazsa sonuç
        kaybolmasın diye Telegram'a doğrudan yazılır. Teslim edildiyse (iki yoldan biriyle) True."""
        if self._is_sonucu_ilet(iz, cevap, sonu, hata):
            return True
        n = int(iz.get("ilet_hata") or 0) + 1
        self._is_guncelle(sid, ilet_hata=n)
        if n < self.ILET_DENEME:
            return False
        ek = "" if sonu in ("", "succeeded") else f"\n\n(tur sonucu: {sonu})"
        try:
            self.yaz(f"💬 {iz.get('baslik') or sid} (asistana iletilemedi; iş sonucu doğrudan)\n\n"
                     f"{telegram_duz(_cevap_govdesi(cevap, hata))}{ek}", yanitla=iz.get("mid"), oturum=sid)
        except TelegramHata as e:
            gunluk("iş sonucu Telegram'a da gönderilemedi:", e)
            return False
        sesli_istek = bool(iz.get("sesli_istek"))
        kalici_ses = self.kalici_sesli_mod()
        if (sesli_istek or kalici_ses) and (cevap or "").strip():
            if self.ayar.get("sesli_yanit", True):
                self._arka_planda(self._sesli_yanit_gonder, sid, cevap, iz.get("mid"), sesli_istek)
            elif sesli_istek:
                self._yaz_sessiz("⚠️ Sesli yanıt ayarı (sesli_yanit) kapalı.", iz.get("mid"), sid)
        return True

    @staticmethod
    def _is_yanit_anahtarlari(asistan_id: str | None, idle_id: str | None) -> list[str]:
        """İş sonucunun oturum içi kimliği: yanıt iletisi ve tur sonu (idle) kimliği; metne dayanmaz."""
        anahtarlar: list[str] = []
        if isinstance(asistan_id, str) and asistan_id:
            anahtarlar.append(asistan_id)
        if isinstance(idle_id, str) and idle_id:
            anahtarlar.append(f"idle:{idle_id}")
        return anahtarlar

    def _is_yanit_iletildi_mi(self, sid: str, asistan_id: str | None, idle_id: str | None) -> bool:
        anahtarlar = self._is_yanit_anahtarlari(asistan_id, idle_id)
        if not anahtarlar:
            return False
        with self.durum.kilit:
            gecmis = self._son_yanit_listesi(self.durum.v.get("is_son_yanit") or {}, sid)
            return any(a in gecmis for a in anahtarlar)

    def _is_yanit_kaydet(self, sid: str, asistan_id: str | None, idle_id: str | None) -> None:
        """Yalnız teslim başarılı olduktan sonra diske yazılır; bot yeniden başlasa da aynı yanıt tekrar etmez."""
        anahtarlar = self._is_yanit_anahtarlari(asistan_id, idle_id)
        if not anahtarlar:
            return
        with self.durum.kilit:
            kayit = self.durum.v.setdefault("is_son_yanit", {})
            gecmis = [x for x in self._son_yanit_listesi(kayit, sid) if x not in anahtarlar] + anahtarlar
            kayit[sid] = gecmis[-(SON_YANIT_GECMIS * 2):]
            if len(kayit) > 200:
                for eski in list(kayit)[:len(kayit) - 200]:
                    del kayit[eski]
            self.durum.kaydet()

    def _is_tamam(self, sid: str, sonu: str, iid: str | None = None) -> None:
        """Sonucu iletilen iş: sırada bekleyen ikinci iş varsa o başlar; yoksa takip evresine geçer (kesilen tur
        ve takip_saat=0 doğrudan biter)."""
        saat = float(self.ayar.get("takip_saat", 6) or 0)
        with self.durum.kilit:
            g = (self.durum.v.get("isler") or {}).get(sid)
            if not isinstance(g, dict):
                return
            sonraki = [s for s in (g.get("sonraki") or []) if isinstance(s, dict)]
            if sonraki:
                yeni = dict(sonraki[0], sonraki=sonraki[1:], basla=time.time())
                self.durum.v["isler"][sid] = yeni
            elif sonu == "interrupted" or saat <= 0:
                self.durum.v["isler"].pop(sid, None)
            else:
                g.update(evre="takip", takip_bitis=time.time() + saat * 3600, ilet_hata=0, bakilan_idle=iid)
                g.pop("sonraki", None)
                g.pop("sesli_istek", None)
            self.durum.kaydet()

    def _tur_mesajlari(self, sid: str, iid: str) -> list[dict] | None:
        """`iid` idle'ı ile bir önceki idle arasındaki mesajlar (en yeniden eskiye); idle görünmüyorsa None.
        Sayfa sayfa okunur: araç kullanan uzun bir arka plan turu 100 mesajı aşabilir."""
        toplanan: list[dict] = []
        imlec = None
        for _ in range(SAYFA_AZAMI):
            sayfa, imlec = self.oc.mesaj_sayfasi(sid, SAYFA_BOYU, imlec)
            toplanan += sayfa
            i = next((n for n, m in enumerate(toplanan) if m.get("id") == iid), None)
            if i is None and not imlec:
                return None
            if i is not None:
                j = next((n for n in range(i + 1, len(toplanan)) if toplanan[n].get("type") == "idle"), None)
                if j is not None or not imlec:
                    return toplanan[i + 1:j if j is not None else len(toplanan)]
            if not imlec:
                return None
        return None

    def _is_sonucu_ilet(self, iz: dict, cevap: str, sonu: str, hata: str = "") -> bool:
        azami = int(self.ayar.get("is_sonucu_azami", 6000) or 6000)
        govde = _sonuc_temiz(_cevap_govdesi(cevap, hata))
        if len(govde) > azami:
            govde = govde[:azami] + f"\n…(kısaltıldı; tamamı: asistan-oc durum {iz['sid']} --uzunluk 20000)"
        sesli_istek = bool(iz.get("sesli_istek"))
        metin = (f"[İŞ SONUCU — bunu bot iletti, kullanıcı yazmadı]\nOturum: {_sonuc_temiz(' '.join(str(iz.get('baslik') or '?').split()))} ({iz['sid']})\n"
                 f"Tur sonucu: {sonu or 'succeeded'}\n\n{govde}\n\n[Kullanıcıya kısa özetle bildir; kullanıcıdan "
                 f"beklenen bir şey varsa açıkça söyle.]")
        return self._asistana_ilet(metin, iz.get("mid"), sessiz=True, kaynak_is=iz["sid"], sesli_istek=sesli_istek)

    def _is_yoklama_hatasi(self, sid: str, iz: dict, e: OpenCodeHata) -> None:
        """Silinen iş oturumu izlemeden düşer ve bir kez bildirilir; geçici hatada iş izlemede kalır (sonraki
        yoklamada yeniden denenir, en geç izleme_azami_sn ile düşer)."""
        if e.etiket == "SessionNotFoundError":
            self._is_bitir(sid)
            self._yaz_sessiz(f"🗑 '{iz.get('baslik')}' oturumu artık yok (silinmiş); izleme bırakıldı.", iz.get("mid"))
            self.bitince.durdur(sid, "oturum artık yok")
        else:
            gunluk("iş yoklaması:", sid, e)

    def _isleri_yokla(self) -> None:
        uyandir = getattr(self.oc, "uyandir", None)
        if callable(uyandir):  # asistan-oc'un kuyruğa yazdığı CLI turlarının işçisini bot başlatır
            try:
                for sid in uyandir():
                    gunluk(f"CLI işçisi başlatıldı: {sid}")
            except Exception as e:  # noqa: BLE001 — CLI kuyruğu öteki işleri kilitlemesin
                gunluk("CLI işçileri başlatılamadı:", e)
        self._isler_oku()
        with self.durum.kilit:
            isler = {k: dict(v) for k, v in (self.durum.v.get("isler") or {}).items() if isinstance(v, dict)}
        simdi = time.time()
        for sid, iz in isler.items():
            if self.dur_istegi.is_set():
                return
            try:
                mid = iz.get("mid")
                if iz.get("evre") == "takip" and simdi > float(iz.get("takip_bitis") or 0):
                    self._is_bitir(sid)
                    continue
                if iz.get("evre") != "takip" and simdi - float(iz.get("basla") or simdi) > float(self.ayar["izleme_azami_sn"]):
                    self._yaz_sessiz(f"⌛ '{iz.get('baslik')}' için izleme süresi doldu; sonucu `asistan-oc durum` ile okuyun.", mid)
                    self._is_bitir(sid)
                    self.bitince.durdur(sid, "izleme süresi doldu")
                    continue
                for p in self.oc.izinler(sid) or []:
                    if self._ilk_kez(sid, p["id"]):
                        if self.tam_yetki_bitis(sid):
                            self._izin_otomatik(sid, p, mid)
                            continue
                        try:
                            self._izin_sor(sid, p, mid)
                        except TelegramHata:
                            self._ilk_kez(sid, p["id"], unut=True)
                            raise
                if (iz.get("evre") != "takip" and not iz.get("uyarildi")
                        and simdi - float(iz.get("basla") or simdi) > float(self.ayar["bekleme_uyari_sn"])):
                    self._is_guncelle(sid, uyarildi=True)  # önce işaretle: Telegram hatasında uyarı yağmasın
                    uyari = f"⏳ '{iz.get('baslik')}' hâlâ çalışıyor; bitince sonucu ileteceğim."
                    self._yaz_sessiz(uyari, mid, sid)
                    self.bot_sesi(sid, uyari, mid)
                son_idle = self.oc.mesajlar(sid, 1, tur="idle")
                iid = son_idle[0].get("id") if son_idle else None
                if not iid or iid == iz.get("bakilan_idle"):
                    continue
                if iz.get("evre") != "takip":
                    sonuc = self._yanit_bul(iz)
                    if sonuc is None:
                        self._is_guncelle(sid, bakilan_idle=iid)  # bu idle bizim turumuzun sonu değil
                        continue
                    cevap, sonu, aid, idle_id, hata = sonuc
                    if self._is_yanit_iletildi_mi(sid, aid, idle_id):
                        self._is_tamam(sid, sonu, idle_id or iid)
                        continue
                    if self._is_sonucu_gonder(sid, iz, cevap, sonu, hata):
                        self._is_yanit_kaydet(sid, aid, idle_id)
                        self._is_tamam(sid, sonu, idle_id or iid)
                    continue
                # takip evresi: OpenChamber'dan yazılmadan kendiliğinden açılan tur (arka plan işi sonucu) da iletilir
                tur = self._tur_mesajlari(sid, iid)
                if tur is None:
                    continue
                asistan = next((m for m in tur if m.get("type") == "assistant" and (son_metin(m) or hata_ozeti(m))), None)
                kendiliginden = (any(m.get("type") == "synthetic" for m in tur)
                                 and not any(m.get("type") == "user" for m in tur))
                if kendiliginden and asistan is not None:
                    aid = asistan.get("id")
                    if not self._is_yanit_iletildi_mi(sid, aid, iid):
                        hata = hata_ozeti(asistan) or hata_ozeti(son_idle[0])
                        if not self._is_sonucu_gonder(sid, iz, son_metin(asistan), son_idle[0].get("outcome") or "", hata):
                            continue
                        self._is_yanit_kaydet(sid, aid, iid)
                self._is_guncelle(sid, bakilan_idle=iid, ilet_hata=0)
            except OpenCodeHata as e:  # bir iş oturumunun hatası öteki işleri kilitlemesin
                self._is_yoklama_hatasi(sid, iz, e)
                continue
        self._isler_oku()  # az önce gelen iptal, gönderimden önce işlensin
        self.bitince.tik()

    def _isler_dongusu(self) -> None:
        hata = 0
        while not self.dur_istegi.is_set():
            if self.dur_istegi.wait(float(self.ayar.get("isler_aralik_sn", 10))):
                return
            try:
                self._isleri_yokla()
                hata = 0
            except Exception as e:  # noqa: BLE001 — yoklama hatası botu düşürmesin
                hata += 1
                if hata in (1, 30):
                    gunluk("iş yoklaması:", e if isinstance(e, (OpenCodeHata, TelegramHata))
                           else "\n" + traceback.format_exc(limit=5))
            try:
                self.kademe_bildirim_tik()
            except Exception as e:  # noqa: BLE001 — bildirim yardımcıdır; yoklama sürsün
                gunluk("iş modeli bildirimi:", type(e).__name__)

    def _form_dongusu(self) -> None:
        hata = 0
        while not self.dur_istegi.wait(float(self.ayar.get("form_aralik_sn", 5))):
            try:
                self.form_ilet.tik()
                hata = 0
            except Exception as e:  # noqa: BLE001 — form hatası botu düşürmesin; sonraki yoklamada yeniden
                hata += 1
                if hata in (1, 30):
                    gunluk("form yoklaması:", e if isinstance(e, (OpenCodeHata, TelegramHata))
                           else "\n" + traceback.format_exc(limit=5))

    def _uzak_onay_dongusu(self) -> None:
        hata = 0
        while not self.dur_istegi.wait(float(self.ayar.get("uzak_onay_aralik_sn", TARAMA_ARALIK_SN))):
            try:
                self.uzak_onay.tik()
                hata = 0
            except Exception:  # noqa: BLE001 — tarama hatası botu düşürmesin
                hata += 1
                if hata in (1, 30):
                    gunluk("uzak onay kod adımı denetimi:\n" + traceback.format_exc(limit=5))

    def geri_cagri(self, cq: dict) -> None:
        veri = cq.get("data") or ""
        tur, _, kalan = veri.partition("|")
        if tur in ("uo", "uo2"):  # uzak onay düğmeleri: durum.json'a girmez (uo2 anahtar taşır; uo eski sürüm)
            self.uzak_onay.geri_cagri(cq)
            return
        bid, _, secim = kalan.partition("|")
        mesaj = cq.get("message") or {}
        if tur == "f":  # form düğmeleri: kendi kayıtları (çok adımlı, aynı ileti düzenlenir)
            self.form_ilet.geri_cagri(cq)
            return
        if tur == "ye":  # /yetki ekranı: kendi kaydı, aynı ileti düzenlenir
            self.yetki_ekrani.geri_cagri(cq, bid, secim)
            return
        if tur == "ch":  # /cihaz menüsü: düğme cihazın adını taşır
            self._cihaz_dugmesi(cq, secim)
            return
        if tur == "pg":  # /cihaz sifre: akış yalnız bellektedir
            self.parola_giris.geri_cagri(cq, bid, secim)
            return
        if tur == "sm":  # /ses menüsü: kayıt tutmaz, istenen durumu taşır
            self._ses_dugmesi(cq, secim)
            return
        if tur == "bi":  # /calisan: bekleyen ek işi iptal; düğme kaydın kimliğini taşır
            self._cevapla(cq["id"], self.bitince.iptal(bid))
            self._tekil_arka_planda("w", self._calisan_gonder, None, mesaj.get("message_id"), 0)
            return
        if tur in ("w", "q"):  # çalışan sohbetler / kota mesajındaki Yenile: kayıt tutmaz, aynı anda bir tane
            if tur == "w":  # secim: sayfa (eski iletilerde "y")
                basladi = self._tekil_arka_planda(tur, self._calisan_gonder, None, mesaj.get("message_id"),
                                                  int(secim) if re.fullmatch(r"[0-9]{1,3}", secim) else 0)
            else:
                basladi = self._tekil_arka_planda(tur, self._kota_gonder, None, mesaj.get("message_id"))
            self._cevapla(cq["id"], "Yenileniyor…" if basladi else "Zaten yenileniyor…")
            return
        red = None  # Telegram'a ağ çağrısı kilit dışında yapılır: yavaş ağ izleyici iş parçacıklarını dondurmasın
        with self.durum.kilit:
            kayit = self.durum.v["bekleyen"].get(bid)
            if kayit and time.time() - kayit.get("t", 0) > BEKLEYEN_OMUR_SN:
                del self.durum.v["bekleyen"][bid]
                self.durum.kaydet()
                kayit = None
            if kayit and not _secim_gecerli(tur, kayit, secim):
                red = "Geçersiz seçim."
            elif kayit:
                beklenen_mid = kayit.get("mesaj_id") or kayit.get("tg_mesaj")  # tg_mesaj: eski öneri kayıtları
                if beklenen_mid and self.onaylar.not_mu(kayit, mesaj.get("message_id")):
                    mesaj = {**mesaj, "message_id": beklenen_mid}  # /bekleyen notundaki aynı düğme
                if kayit.get("tur") in FAIL_CLOSED_TURLER:
                    if beklenen_mid is None:
                        # Düğmeli mesaj gitti ama kimliği henüz kayda yazılmadı: kayıt silinmez, yeniden denenir.
                        red = "Düğme hazırlanıyor; bir saniye sonra yeniden dokunun."
                    elif mesaj.get("message_id") != beklenen_mid:
                        red = "Geçersiz seçim."
                elif beklenen_mid and mesaj.get("message_id") != beklenen_mid:
                    red = "Geçersiz seçim."
                if red is None:
                    self.onaylar.kapat(bid, kayit, secim)
                    self.durum.kaydet()
        if red:
            self._cevapla(cq["id"], red)
            return
        if not kayit:
            if _GERI_CAGRI_TURU.get(tur) in SORU_TURLERI and mesaj.get("message_id"):
                try:
                    self.tg.dugme_kaldir(self.chat, mesaj["message_id"])
                except TelegramHata:
                    pass
            self._cevapla(cq["id"], self.onaylar.karar_notu(bid) or
                          "Bu soru artık geçerli değil (süresi dolmuş ya da kapanmış); bir şey yapılmadı.")
            return
        if kayit.get("tur") == "evet" and not kayit.get("soru"):  # eski sürümün düğmesi: soru, basılan iletinin metnidir
            kayit["soru"] = soru_metni(mesaj.get("text") or "")
        self.onaylar.isaretle(kayit, secim)
        if tur in ("mp", "mm", "me", "ma"):
            self._model_geri_cagri(tur, kayit, secim, cq)
        elif tur == "h":
            self.onaylar.hangi_secildi(kayit, secim, mesaj, cq)
        elif tur == "c":
            komut, hedef = kayit.get("komut"), kayit.get("oturum")
            if not isinstance(komut, str) or not komut.strip() or not isinstance(hedef, str) or not hedef:
                self._cevapla(cq["id"], "Bu seçim artık geçerli değil.")
                return
            if secim in ("r", "x") and self._komut_dogrudan():
                # Ayar açık: eski davranış, bot komutu kendi kabuğunda çalıştırır.
                if secim == "x":
                    self._cevapla(cq["id"], "Vazgeçildi; komut çalıştırılmadı.")
                    return
                self._cevapla(cq["id"], "Çalıştırılıyor…")
                t = threading.Thread(target=self._komutu_calistir, args=(kayit, mesaj["message_id"], threading.Event()),
                                     daemon=True, name="komut")
                t.start()
                self._izleyici_ekle(t)
                return
            # Yeni akış (eski Çalıştır/Vazgeç düğmeleri de buraya düşer): bot komutu ÇALIŞTIRMAZ; onay/red, kodu
            # isteyen oturuma iletilir ve komutu o oturum kendi kabuğunda çalıştırır. Çıktı normal yanıt olarak döner.
            evet = secim in ("e", "r")
            self._cevapla(cq["id"], "Onaylandı" if evet else "Reddedildi")
            if evet:
                metin = f"Kullanıcı onay verdi: şu komutu kendin çalıştır:\n```bash\n{komut}\n```"
            else:
                metin = f"Kullanıcı reddetti, çalıştırma:\n```bash\n{komut}\n```"
            metin += self.onaylar.baglam(bid, kayit, "onay" if evet else "ret")
            self.onaylar.iletildi(bid, self.teslim(hedef, metin, mesaj["message_id"], Karar(hedef, 1.0, "komut")))
        elif tur == "v":
            evet = secim == "e"
            self._cevapla(cq["id"], "Onaylandı" if evet else "Reddedildi")
            metin = ("Evet, onaylıyorum; devam et." if evet else "Hayır, reddediyorum; yapma.") + self.onaylar.baglam(
                bid, kayit, "onay" if evet else "ret")
            self.onaylar.iletildi(bid, self.teslim(kayit["oturum"], metin, mesaj["message_id"],
                                                   Karar(kayit["oturum"], 1.0, "onay"), ilgili_is=kayit.get("is_sid")))
        elif tur == "y":
            self._onay_secildi(kayit, secim, mesaj, cq)
        elif tur == "o":
            self._cevapla(cq["id"], "İşleniyor…")
            self._arka_planda(self._oneri_karar, kayit, secim, cq["from"]["id"], mesaj.get("message_id"))
        elif tur == "km":
            self._kademe_secildi(kayit, secim, mesaj, cq)
        elif tur == "ty":
            self._tam_yetki_secildi(kayit, secim, mesaj, cq, bid)
        elif tur == "cd":
            olay = self._komut_iptal.get(bid)
            if olay is not None:
                olay.set()
            self._cevapla(cq["id"], "Durduruluyor…" if olay is not None else "Komut zaten bitti.")
        elif tur == "p":
            sid, izin_id = kayit["oturum"], kayit["izin"]
            try:
                self.oc.izin_yanitla(sid, izin_id, "once" if secim == "tam" else secim)
                if secim == "tam":
                    ad = f"izin verildi; bu sohbete {self._sure_metni(self.tam_yetki_ver(sid))} tam yetki"
                else:
                    ad = {"once": "bir kez izin verildi", "always": "her zaman izin verildi",
                          "reject": "reddedildi"}.get(secim, secim)
                self._cevapla(cq["id"], ad)
                if secim != "reject" and self._izleniyor(sid):
                    # "Her zaman"/tam yetkide sonraki izinler sorulmaz: model sessizce sürer; yanıtın geleceği söylenir.
                    ad += "; model kaldığı yerden sürüyor, bitince yanıtını buraya ileteceğim"
                self._duzenle_sessiz(mesaj["message_id"], f"{kayit['metin']}\n\n→ {ad}")
            except OpenCodeHata as e:
                self._ilk_kez(sid, izin_id, unut=True)  # sonraki yoklamada yeniden sorulsun; oturum takılmasın
                self._cevapla(cq["id"], "Yanıtlanamadı")
                self._duzenle_sessiz(mesaj["message_id"], f"{kayit['metin']}\n\n⚠️ {e}")
        else:
            self._cevapla(cq["id"])

    def teslim(self, hedef: str, metin: str, mid: int, k: Karar, sesli: bool = False,
               ilgili_is: str | None = None) -> bool:
        """Botun kendi ürettiği mesajı (Çalıştır çıktısı, onay/tam yetki yanıtı) belli bir oturuma yollar ve yanıt
        izlemesini başlatır; oturuma ulaşılamazsa kullanıcıya söyler, False. Asistan oturumuna giden mesaj
        `_asistana_ilet` yolundan gider. `k.kaynak` yalnız günlük içindir."""
        if self._asistan_mi(hedef):
            return self._asistana_ilet(metin, mid, sesli=sesli, ilgili_is=ilgili_is)
        baslik = self.baslik(hedef)
        if sesli:
            metin += SES_NOTU
        try:
            mesaj = self.oc.gonder(hedef, metin)
        except OpenCodeHata as e:
            gunluk("gönderim hatası:", e)
            self._yaz_sessiz(f"⚠️ Mesaj '{baslik}' oturumuna gönderilemedi: {_kisalt(str(e), 200)}", mid)
            return False
        gunluk(f"teslim ({k.kaynak}) → {hedef[-8:]}")
        self.form_ilet.kaynak_kaydet(hedef, mesaj["id"])
        # Mesaj oturumda: önce izleme kaydı (diske; servis yeniden başlarsa sürer), sonra Telegram iletileri.
        # Durum iletisi gidemese de yanıt izlenir; kullanıcı mesajı yeniden yazıp çift gönderime yol açmasın.
        kayit = {"sid": hedef, "mesaj_id": mesaj["id"], "metin": ayikla(metin), "mid": mid, "durum_mid": None,
                 "gonderim_ms": time.time() * 1000, "basla": time.time()}
        if sesli:
            kayit["sesli"] = True
        with self.durum.kilit:
            self.durum.v.setdefault("izlenen", {})[kayit["mesaj_id"]] = kayit
            self.durum.kaydet()
        self.durum.esle([mid], hedef)
        try:
            kayit["durum_mid"] = self.yaz(f"→ {baslik}", yanitla=mid, oturum=hedef)[0]
            with self.durum.kilit:
                self.durum.kaydet()  # durum_mid izleme kaydında (aynı nesne) diske geçsin
        except TelegramHata as e:
            gunluk("durum iletisi gönderilemedi (yanıt yine izleniyor):", e)
        self._izleyici_baslat(kayit)
        return True

    # ------------------------------------------------------------------ yanıt izleme
    def _izleyici_baslat(self, kayit: dict) -> None:
        t = threading.Thread(target=self.izle, args=(kayit,), daemon=True, name=f"izle-{kayit['sid'][-6:]}")
        t.start()
        self._izleyici_ekle(t)

    def izlemeleri_surdur(self) -> int:
        """Önceki süreçten kalan, yanıtı henüz teslim edilmemiş izlemeleri yeniden başlatır."""
        kayitlar = [k for k in (self.durum.v.get("izlenen") or {}).values()
                    if isinstance(k, dict) and all(a in k for a in ("sid", "mid", "mesaj_id", "basla"))]
        for k in kayitlar:
            self._izleyici_baslat(k)
        self._oto_yarim()
        for n in agy_kafes.yarim_temizle():
            gunluk("agy kafes temizliği:", n)
        for sid in self._tam_yetkililer():
            self._yetki_izleyici_baslat(sid)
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
            idx = next((i for i, m in enumerate(msjlar) if m.get("type") == "user" and ayikla(m.get("text") or "").strip() == metin.strip()
                        and ((m.get("time") or {}).get("created") or 0) >= gonderim_ms - 5000), None)
        return idx

    def _tur_sonu_detay(self, msjlar: list[dict], mesaj_id: str, metin: str, gonderim_ms: float):
        """Kullanıcı mesajımızdan sonraki ilk `idle` bulunduysa (yanıt metni, sonuç, asistan kimliği, idle kimliği)."""
        idx = self._bizim_sira(msjlar, mesaj_id, metin, gonderim_ms)
        if idx is None:
            return None
        sonra = msjlar[:idx]  # en yeniden eskiye; bizimkinden yeni olanlar
        idle_i = [i for i, m in enumerate(sonra) if m.get("type") == "idle"]
        if not idle_i:
            return None
        ilk = max(idle_i)  # bizimkinden sonraki ilk (en eski) idle
        tur = sonra[ilk + 1:]
        asistan = next((m for m in tur if m.get("type") == "assistant" and (son_metin(m) or hata_ozeti(m))), None)
        hata = (hata_ozeti(asistan) if asistan else "") or hata_ozeti(sonra[ilk]) or next(
            (hata_ozeti(m) for m in tur if hata_ozeti(m)), "")
        return ((son_metin(asistan) if asistan else ""), sonra[ilk].get("outcome") or "",
                (asistan or {}).get("id"), sonra[ilk].get("id"), hata)

    def _tur_sonu(self, msjlar: list[dict], mesaj_id: str, metin: str, gonderim_ms: float):
        """Kullanıcı mesajımızdan sonraki ilk `idle` bulunduysa (yanıt metni, sonuç, asistan mesaj kimliği)."""
        r = self._tur_sonu_detay(msjlar, mesaj_id, metin, gonderim_ms)
        return r[:3] if r is not None else None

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
        return self._tur_sonu_detay(toplanan, kayit["mesaj_id"], kayit["metin"], kayit["gonderim_ms"])

    def izle(self, kayit: dict) -> None:
        sid, mid = kayit["sid"], kayit["mid"]
        hata_sayisi = 0
        bakilan_idle = None  # yalnız yeni bir tur sonu (idle) görünce mesajlar baştan taranır
        while not self.dur_istegi.is_set():
            gecen = time.time() - float(kayit["basla"])
            if gecen > float(self.ayar["izleme_azami_sn"]):
                self._yaz_sessiz(f"⌛ '{self.baslik(sid)}' için izleme süresi doldu; yanıtı oturumdan okuyun.", mid, sid)
                self._izleme_bitti(kayit)
                return
            uyar = False
            with self.durum.kilit:
                if not kayit.get("uyarildi") and gecen > float(self.ayar["bekleme_uyari_sn"]):
                    kayit["uyarildi"] = True
                    self.durum.kaydet()
                    uyar = True
            if uyar:
                uyari = f"⏳ '{self.baslik(sid)}' hâlâ çalışıyor; bitince yanıtı göndereceğim."
                self._yaz_sessiz(uyari, mid, sid)
                self.bot_sesi(sid, uyari, mid)
            # İlk dakikadan sonra daha seyrek yokla: her yoklama birkaç `opencode api` süreci başlatır.
            self.uyku(self.izleme_aralik if gecen < 60 else self.izleme_aralik * 3)
            if self.dur_istegi.is_set():
                return
            try:
                for iz in self.oc.izinler(sid) or []:
                    if self._ilk_kez(sid, iz["id"]):
                        if self.tam_yetki_bitis(sid):
                            self._izin_otomatik(sid, iz, mid)
                            continue
                        try:
                            self._izin_sor(sid, iz, mid)
                        except TelegramHata:
                            self._ilk_kez(sid, iz["id"], unut=True)  # gidemedi: sonraki yoklamada yeniden sor
                            raise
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
                if isinstance(e, TelegramHata) and e.retry_after:
                    self.uyku(min(e.retry_after, 60.0))
                continue
            if sonuc is not None:
                if self._yanit_teslim(kayit, *sonuc):
                    return
                bakilan_idle = None  # Telegram'a gönderilemedi: sonraki yoklamada yeniden dene

    # ------------------------------------------------------------------ devam yanıtı takibi
    def _takip_ekle(self, sid: str, mid: int, idle_id: str | None, sesli: bool) -> None:
        """durum.kilit altında çağrılır. Yanıt iletilen oturum `takip_saat` boyunca izlenir (bkz. _takip_yokla)."""
        saat = float(self.ayar.get("takip_saat", 6) or 0)
        if saat <= 0:
            return
        t = self.durum.v.setdefault("takip", {})
        eski = t.get(sid) if isinstance(t.get(sid), dict) else {}
        sure = 10 * 365 * 86400 if self._asistan_mi(sid) else saat * 3600
        t[sid] = {"mid": mid, "bitis": time.time() + sure, "idle": idle_id or eski.get("idle"),
                  "sesli": sesli}
        while len(t) > 20:
            t.pop(next(k for k in t if not self._asistan_mi(k)))

    def _takip_yokla(self) -> bool:
        """Takipteki oturumlarda Telegram mesajı olmadan açılan yeni tur (arka plan işi sonucu, synthetic mesaj)
        bittiyse yanıtını aynı Telegram mesajına yanıt olarak iletir. OpenChamber'dan yazılan turlar iletilmez.
        Bir şey iletildiyse True."""
        with self.durum.kilit:
            takip = {k: dict(v) for k, v in (self.durum.v.get("takip") or {}).items() if isinstance(v, dict)}
            bitmis = [k for k, v in takip.items() if float(v.get("bitis") or 0) < time.time()]
            if bitmis:
                for k in bitmis:
                    self.durum.v["takip"].pop(k, None)
                    takip.pop(k, None)
                self.durum.kaydet()
        iletildi = False
        for sid, t in takip.items():
            if self.dur_istegi.is_set():
                break
            if self._izleniyor(sid):  # Telegram'dan yeni mesaj beklenirken o izleyici iletir
                continue
            try:
                son_idle = self.oc.mesajlar(sid, 1, tur="idle")
                iid = son_idle[0].get("id") if son_idle else None
                if not iid or iid == t.get("idle"):
                    continue
                tur = self._tur_mesajlari(sid, iid)
                if tur is None:
                    continue
                asistan = next((m for m in tur if m.get("type") == "assistant" and (son_metin(m) or hata_ozeti(m))), None)
                kendiliginden = (any(m.get("type") == "synthetic" for m in tur)
                                 and not any(m.get("type") == "user" for m in tur))
                teslim = True
                if kendiliginden and asistan is not None:
                    kayit = {"sid": sid, "mid": t.get("mid"), "mesaj_id": f"takip:{iid}", "durum_mid": None,
                             "sesli": bool(t.get("sesli"))}
                    hata = hata_ozeti(asistan) or hata_ozeti(son_idle[0])
                    teslim = self._yanit_teslim(kayit, son_metin(asistan), son_idle[0].get("outcome") or "",
                                                asistan.get("id"), iid, hata)
                    iletildi = iletildi or teslim
                if teslim:  # iletilemediyse idle işaretlenmez: sonraki yoklamada yeniden denenir
                    with self.durum.kilit:
                        g = (self.durum.v.get("takip") or {}).get(sid)
                        if isinstance(g, dict):
                            g["idle"] = iid
                            self.durum.kaydet()
            except OpenCodeHata as e:  # silinen/hatalı oturum öteki takipleri kilitlemesin
                if e.etiket == "SessionNotFoundError":
                    with self.durum.kilit:
                        if (self.durum.v.get("takip") or {}).pop(sid, None) is not None:
                            self.durum.kaydet()
                else:
                    gunluk("devam takibi:", sid, e)
                continue
        return iletildi

    def _takip_dongusu(self) -> None:
        while not self.dur_istegi.is_set():
            if self.dur_istegi.wait(float(self.ayar.get("takip_aralik_sn", 20))):  # durdurma beklemeyi keser
                return
            if float(self.ayar.get("takip_saat", 6) or 0) <= 0:
                continue
            try:
                self._takip_yokla()
            except Exception as e:  # noqa: BLE001 — takip hatası botu düşürmesin; sonraki yoklamada yeniden
                gunluk("devam takibi:", e if isinstance(e, (OpenCodeHata, TelegramHata)) else type(e).__name__)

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

    @staticmethod
    def _son_yanit_listesi(son: dict, sid: str) -> list[str]:
        v = son.get(sid)
        if isinstance(v, list):
            return v
        if isinstance(v, str) and v:
            return [v]
        return []

    def _yanit_teslim(self, kayit: dict, cevap: str, sonu: str, asistan_id: str | None,
                      idle_id: str | None = None, hata: str = "") -> bool:
        """Yanıtı Telegram'a yollar; gönderilemezse False (izleme sürer, kayıt diskte kalır).

        Eşzamanlı izleyiciler ve yeniden başlatma güvenliği: teslim sürerken kimlik yalnız bellekte
        (`_teslimde`) tutulur; `son_yanit` diske YALNIZ Telegram gönderimi başarılı olduktan sonra yazılır.
        Böylece ağ hatası + yeniden başlatma yanıtı asla "teslim edildi" sayıp kaybetmez."""
        sid = kayit["sid"]
        anahtar = asistan_id or (f"idle:{idle_id}" if idle_id else None)
        kilidi_aldi = False
        isaretli = bool(_OTO_SON_RE.search(cevap or ""))
        cevap = _OTO_ISARET_RE.sub("", cevap or "").rstrip()
        oto = None  # kendiliğinden onaylanacak soru (kayıt alanları)
        with self.durum.kilit:
            son = self.durum.v.setdefault("son_yanit", {})
            gecmis = self._son_yanit_listesi(son, sid)
            tekrar = bool(anahtar) and anahtar in gecmis
            if not tekrar and anahtar:
                if (sid, anahtar) in self._teslimde:
                    return False  # diğer iş parçacığı hâlâ gönderiyor: sonucu sonraki yoklamada gör
                self._teslimde.add((sid, anahtar))
                kilidi_aldi = True
        b = self.baslik(sid)
        bid = ty_bid = None
        sesli_gonder = False
        sesli_kapali_uyari = False
        sesli_istek = bool(kayit.get("sesli_istek"))
        hedef = sid
        try:
            if not tekrar:
                ek = "" if sonu in ("", "succeeded") else f"\n\n(tur sonucu: {sonu})"
                dugmeler = None
                # Asistanın kendi yanıtındaki komut/tam yetki isteği düğmeye dönüşmez (asistanın kabuk ve izin
                # yetkisi yok; düğme yanlış oturuma bağlanırdı). İş sonucu özetinde düğmeler işin oturumuna bağlanır.
                kaynak = kayit.get("kaynak_is") if isinstance(kayit.get("kaynak_is"), str) else None
                hedef = kaynak or sid
                dugme_izinli = bool(kaynak) or not self._asistan_mi(sid)
                komut = son_komut(cevap) if dugme_izinli else None
                if komut:  # komut ve dizin düğme anında sabitlenir
                    dizin = None
                    try:
                        ham_dizin = (self.oc.oturum(hedef).get("location") or {}).get("directory")
                        if isinstance(ham_dizin, str) and ham_dizin.strip():
                            dizin = ham_dizin.strip()
                    except OpenCodeHata:
                        dizin = None
                    bid = self.bekleyen_ekle({"tur": "komut", "oturum": hedef, "komut": komut, "dizin": dizin,
                                              "soru": soru_metni(cevap)})
                    if self._komut_dogrudan():  # eski yol: düğme komutu botun kabuğunda çalıştırır
                        dizin_adi = (os.path.basename(dizin.rstrip("/\\")) or dizin) if dizin else ""
                        dugme_etiket = f"▶ Çalıştır ({_kisalt(dizin_adi, 24)})" if dizin_adi else "▶ Çalıştır"
                        dugmeler = [[{"text": dugme_etiket, "callback_data": f"c|{bid}|r"},
                                     {"text": "✖ Vazgeç", "callback_data": f"c|{bid}|x"}]]
                    else:  # yeni yol: onay/red oturuma iletilir, komutu oturum çalıştırır
                        dugmeler = [[{"text": "✅ Onayla", "callback_data": f"c|{bid}|e"},
                                     {"text": "❌ Reddet", "callback_data": f"c|{bid}|h"}]]
                # Komutla biten yanıtta komut düğmesi önceliklidir (dokunuş mesajdaki tüm düğmeleri kaldırır).
                if dugme_izinli and not komut and tam_yetki_istegi(cevap) and not self.tam_yetki_bitis(hedef):
                    ty_bid = self.bekleyen_ekle({"tur": "tam_yetki", "oturum": hedef, "kaynak": "istek",
                                                 "soru": soru_metni(cevap)})
                    dugmeler = [[
                        {"text": f"🔓 Tam yetki ver ({self._tam_yetki_saat():g} sa)", "callback_data": f"ty|{ty_bid}|v"},
                        {"text": "✖ Verme", "callback_data": f"ty|{ty_bid}|x"}]]
                elif not komut and onay_sorusu(cevap):  # "Onaylıyor musun?" gibi evet/hayır sorusu: düğme
                    bag = self.onaylar.is_bagi(kaynak or kayit.get("ilgili_is") or sid)
                    soru = {"tur": "evet", "oturum": sid, "soru": soru_metni(cevap), **bag}
                    engel = self._oto_onay_engeli(kayit, isaretli, cevap, sonu, hata)
                    if engel is None:
                        oto, alt = dict(soru, oto_bekliyor=True), OTO_ALT
                    else:
                        alt = engel
                        bid = self.bekleyen_ekle(soru)
                        dugmeler = [[{"text": "✅ Onayla", "callback_data": f"v|{bid}|e"},
                                     {"text": "❌ Reddet", "callback_data": f"v|{bid}|h"}]]
                    if alt:
                        ek += f"\n\n{alt}"
                if oto:  # kayıt iletiden önce diskte: bot arada kapanırsa soru açık kalır (_oto_yarim)
                    bid = self.bekleyen_ekle(oto)
                bidler = [x for x in (bid, ty_bid) if x]
                try:
                    bas = "" if self._asistan_mi(sid) else f"💬 {b}\n\n"
                    idler = self.yaz(f"{bas}{telegram_duz(_cevap_govdesi(cevap, hata))}{ek}",
                                     yanitla=kayit["mid"], dugmeler=dugmeler, oturum=hedef, bidler=bidler)
                except TelegramHata as e:
                    gunluk("yanıt Telegram'a gönderilemedi:", e)
                    return False
                with self.durum.kilit:
                    if idler:
                        self.durum.v["son_yanit_ileti"] = idler[-1]  # düz "evet" daha eski bir soruya kaymasın
                    if anahtar:
                        son = self.durum.v.setdefault("son_yanit", {})
                        yeni_gecmis = [x for x in self._son_yanit_listesi(son, sid) if x != anahtar] + [anahtar]
                        son[sid] = yeni_gecmis[-SON_YANIT_GECMIS:]
                    self._takip_ekle(sid, kayit["mid"], idle_id, bool(kayit.get("sesli")))
                    self.durum.kaydet()
                sesli_engelle = bool(kayit.get("sesli_engelle"))
                kalici_ses = self.kalici_sesli_mod()
                if not sesli_engelle and (kayit.get("sesli") or sesli_istek or kalici_ses) and (cevap or "").strip():
                    if self.ayar.get("sesli_yanit", True):
                        sesli_gonder = True
                    elif sesli_istek:
                        sesli_kapali_uyari = True
        finally:
            if kilidi_aldi:
                with self.durum.kilit:
                    self._teslimde.discard((sid, anahtar))
        if kayit.get("durum_mid"):
            try:
                self.tg.duzenle(self.chat, kayit["durum_mid"], f"✓ {b}")
            except TelegramHata:
                pass
        if oto:
            self._oto_onayla(bid, kayit)
        self._izleme_bitti(kayit)
        if sesli_gonder:
            self._arka_planda(self._sesli_yanit_gonder, hedef, cevap, kayit["mid"], sesli_istek,
                              lambda m: self.onaylar.ses_eklendi(bid or ty_bid, m))
        elif sesli_kapali_uyari:
            self._yaz_sessiz("⚠️ Sesli yanıt ayarı (sesli_yanit) kapalı.", kayit["mid"], hedef)
        return True

    def _oto_durum_engeli(self, kayit: dict) -> str | None:
        """Yetki, etkin asistan oturumu, araya giren ileti ve sayaç; gönderimden önce ve sonra denetlenir."""
        sid = kayit["sid"]
        if not kayit.get("basla"):  # kendiliğinden açılan tur: araya giren ileti ölçülemez
            return ""
        with self.durum.kilit:
            if sid != self.durum.v.get("asistan_sid") or not self.tam_yetki_bitis(sid):
                return ""
            yeni_ileti = any(k.get("sid") == sid and "ham" in k and k.get("basla", 0) > kayit.get("basla", time.time())
                             for k in (self.durum.v.get("izlenen") or {}).values() if isinstance(k, dict))
            sayi = int(self.durum.v.get("oto_onay_sayisi") or 0)
            son_ileti = float(self.durum.v.get("son_ileti") or 0)
            if self.durum.v.get("is_sonucu_t"):  # son kullanıcı iletisinden beri iş sonucu geldi (dolaylı yol)
                return ""
        if yeni_ileti or son_ileti > kayit.get("basla", time.time()):  # kullanıcı bu arada bir şey yazdı ("dur" olabilir)
            return ""
        if sayi >= OTO_ONAY_AZAMI:
            return f"(Art arda {OTO_ONAY_AZAMI} kez kendiliğinden onaylandı; bu kez size soruyorum.)"
        return None

    def _oto_onay_engeli(self, kayit: dict, isaretli: bool, cevap: str, sonu: str, hata: str) -> str | None:
        """None: soru kendiliğinden onaylanabilir. Metin: düğme kalır; boş değilse nedeni iletiye yazılır."""
        if kayit.get("kaynak_is"):  # iş sonucunu işleyen tur: soru iş çıktısından doğmuş olabilir
            return ""
        if not isaretli or sonu not in ("", "succeeded") or hata:
            return ""
        if not soru_siradan(cevap):  # tanınmayan söz de sorulur
            return ""
        return self._oto_durum_engeli(kayit)

    def _oto_onayla(self, bid: str, kayit: dict) -> None:
        """İletisi gönderilmiş, kayda bağlı soruyu onaylar ve onayı asistana bot adıyla iletir."""
        mid = kayit["mid"]
        with self._oto_kilit:
            with self.durum.kilit:
                soru = dict(self.durum.v["bekleyen"].get(bid) or {})
                uygun = bool(soru) and self._oto_durum_engeli(kayit) is None
                if uygun:
                    self.durum.v["bekleyen"][bid].pop("oto_bekliyor", None)
                    self.onaylar.kapat(bid, soru, "e")
                    self.durum.v["kararlar"][bid]["oto"] = True
                    self.durum.v["oto_onay_sayisi"] = int(self.durum.v.get("oto_onay_sayisi") or 0) + 1
                    self.durum.kaydet()
            if not uygun:  # gönderirken değişti: soru düğmeyle açık kalır
                self._oto_geri_al(bid, "Durum değişti (yetki kapandı ya da yeni ileti geldi); onay iletilmedi.")
                return
            is_satiri = (f"\nİlgili iş: '{_sonuc_temiz(str(soru.get('is_baslik') or '?'))}' ({soru['is_sid']})"
                         if soru.get("is_sid") else "")
            metin = (f"[Bot notu — kullanıcı yazmadı] Evet, devam et. Tam yetki açık olduğu için bu onayı bot kendiliğinden "
                     f"verdi (onay kaydı #{bid}). Onay YALNIZ şu soruya aittir, başka işe uygulama:{is_satiri}\n"
                     f"Soru: «{_sonuc_temiz(soru['soru'])}»")
            gunluk(f"tam yetkiyle onay ({soru['oturum'][-8:]}): kayıt #{bid}")
            tamam = self._asistana_ilet(metin, mid, sessiz=True, ilgili_is=soru.get("is_sid"),
                                        sesli_istek=bool(kayit.get("sesli_istek")))
        self.onaylar.iletildi(bid, tamam)
        if not tamam:
            self._yaz_sessiz("⚠️ Onay asistana iletilemedi; isteğinizi yeniden yazın.", mid)

    def _oto_geri_al(self, bid: str, neden: str) -> None:
        """Kendiliğinden onaylanacaktı ama onaylanmadı: iletideki söz düzeltilir, düğmeler çıkar."""
        with self.durum.kilit:
            k = self.durum.v["bekleyen"].get(bid)
            if not k:
                return
            k.pop("oto_bekliyor", None)
            if not k.get("mesaj_id"):  # ileti hiç gitmemiş: yanıt yeniden teslim edilirken soru yeniden sorulur
                del self.durum.v["bekleyen"][bid]
                self.durum.kaydet()
                return
            govde = str(k.get("ileti") or k.get("soru") or "").replace(OTO_ALT, "").rstrip()
            govde = (govde if len(govde) <= 3400 else "…" + govde[-3400:]) + f"\n\nℹ️ {neden}"
            k["ileti"] = govde
            mid = k["mesaj_id"]
            self.durum.kaydet()
        self._duzenle_sessiz(mid, govde, [[{"text": "✅ Onayla", "callback_data": f"v|{bid}|e"},
                                           {"text": "❌ Reddet", "callback_data": f"v|{bid}|h"}]])

    def _oto_yarim(self) -> None:
        """Bot, kendiliğinden onayı iletemeden kapanmışsa soru kullanıcıya bırakılır."""
        with self.durum.kilit:
            yarim = [b for b, k in self.durum.v["bekleyen"].items() if isinstance(k, dict) and k.get("oto_bekliyor")]
        for b in yarim:
            self._oto_geri_al(b, "Bot yeniden başladı; onay asistana iletilmedi. Karar sizin.")

    def _durdur_dugmesi(self, iptal: threading.Event, komut: str, mid: int, sid: str) -> dict:
        """Uzun süren komut için "⏹ Komutu durdur" düğmeli ileti (KOMUT_DUR_GECIKME sn sonra; kısa komut gürültü
        yapmasın). Dönen sözlük bitişte iletinin düzenlenmesi için kullanılır."""
        durum: dict = {"kilit": threading.Lock(), "bitti": False}

        def gonder():
            with durum["kilit"]:
                if durum["bitti"]:
                    return
                bid = self.bekleyen_ekle({"tur": "komut_dur", "oturum": sid})
                self._komut_iptal[bid] = iptal
                try:
                    idler = self.yaz(f"⏳ Komut çalışıyor: {_kisalt(komut, 80)}", yanitla=mid, bidler=[bid],
                                     dugmeler=[[{"text": "⏹ Komutu durdur", "callback_data": f"cd|{bid}|s"}]])
                    durum["mid"] = idler[-1] if idler else None
                except TelegramHata as e:
                    gunluk("durdur düğmesi gönderilemedi:", e)
                durum["bid"] = bid
        z = threading.Timer(KOMUT_DUR_GECIKME, gonder)
        z.daemon = True
        durum["zamanlayici"] = z
        z.start()
        return durum

    def _durdur_dugmesi_kapat(self, durum: dict, sonuc: str) -> None:
        with durum["kilit"]:
            durum["bitti"] = True
            durum["zamanlayici"].cancel()
            bid = durum.get("bid")
        if bid:
            self._komut_iptal.pop(bid, None)
            with self.durum.kilit:
                if self.durum.v["bekleyen"].pop(bid, None) is not None:
                    self.durum.kaydet()
        if durum.get("mid"):
            self._duzenle_sessiz(durum["mid"], f"Komut bitti: {sonuc}")

    def _komut_dogrudan(self) -> bool:
        """Çalıştır düğmesi komutu botun kendisinde mi çalıştırsın? Varsayılan kapalı: onay/red oturuma iletilir."""
        return self.ayar.get("komut_dogrudan_calistir") is True

    def _komutu_calistir(self, kayit: dict, mid: int, iptal: threading.Event | None = None) -> None:
        """Düğmeyle onaylanan komutu düğme oluşturulurken sabitlenen oturum klasöründe çalıştırır (eksik ya da
        geçersiz dizinde dizinler[0] yedeğine düşmez, güvenli biçimde reddeder); çıktı Telegram'a ve oturuma gider."""
        sid, komut = kayit["oturum"], kayit["komut"]
        dizin = kayit.get("dizin")
        if not isinstance(dizin, str) or not dizin.strip() or not os.path.isdir(dizin):
            gunluk(f"komut çalıştırılmadı ({sid[-8:]}): geçersiz/doğrulanamayan dizin ({dizin!r})")
            self._yaz_sessiz("⚠️ Oturum klasörü doğrulanamadı; komut çalıştırılmadı.", mid, sid)
            return
        gunluk(f"komut çalıştırılıyor ({sid[-8:]}): {_kisalt(komut, 120)}")
        kimlik = self.durum.v.get("user_id") or self.durum.v.get("chat_id")
        ikili_dogru = onay_ikilisi_dogru(komut, dizin, self._bellek_dizini())
        with self.durum.kilit:
            kalici = list(self.durum.v.get("onayli_komutlar", []))
        onayli = bool(onay_adayi(komut) and ikili_dogru and isinstance(kimlik, int) and
                      (kayit.get("onay") in ("bir", "hep") or komut.strip() in kalici))
        iptal = iptal or threading.Event()
        dur = _VeyaOlay(self.dur_istegi, iptal)  # servis kapanışı ya da kullanıcının ⏹ düğmesi
        dd = self._durdur_dugmesi(iptal, komut, mid, sid)
        try:
            if onayli:
                kod, cikti = self.komut_calistir(onayli_komut(komut, kimlik), dizin,
                                                 float(self.ayar.get("komut_azami_sn", 300)),
                                                 dur_istegi=dur, insan_kanali=True)
            else:
                kod, cikti = self.komut_calistir(komut, dizin, float(self.ayar.get("komut_azami_sn", 300)),
                                                 dur_istegi=dur)
        except Exception as e:  # noqa: BLE001
            kod, cikti = 1, f"çalıştırılamadı: {type(e).__name__}"
        if kod is None and iptal.is_set():
            sonuc = "kullanıcı durdurdu"
        else:
            sonuc = "zaman aşımı" if kod is None else f"çıkış kodu {kod}"
        self._durdur_dugmesi_kapat(dd, sonuc)
        cikti = _maskele((cikti or "").strip()) or "(çıktı yok)"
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
        if not onayli and kod not in (0, None) and _ONAY_RET_IZI in cikti and onay_adayi(komut) \
                and ikili_dogru and isinstance(kimlik, int):
            self._onay_sor(sid, komut, dizin, yanit_mid)

    def _dugmeli_komut(self, sid: str, komut: str, dizin, onay: str, ust: str, yanitla) -> None:
        """Kasa onayından sonra komut düğmesini yeniden açar (komut ve dizin sabit, mesaj kimliğine bağlı)."""
        bid = self.bekleyen_ekle({"tur": "komut", "oturum": sid, "komut": komut, "dizin": dizin, "onay": onay})
        if self._komut_dogrudan():
            dizin_adi = (os.path.basename(dizin.rstrip("/\\")) or dizin) if isinstance(dizin, str) and dizin else ""
            etiket = f"▶ Çalıştır ({_kisalt(dizin_adi, 24)})" if dizin_adi else "▶ Çalıştır"
            dugmeler = [[{"text": etiket, "callback_data": f"c|{bid}|r"},
                         {"text": "✖ Vazgeç", "callback_data": f"c|{bid}|x"}]]
        else:
            dugmeler = [[{"text": "✅ Onayla", "callback_data": f"c|{bid}|e"},
                         {"text": "❌ Reddet", "callback_data": f"c|{bid}|h"}]]
        try:
            self.yaz(ust + "\n\n" + _kisalt(komut, 300), yanitla=yanitla, oturum=sid, bidler=[bid],
                     dugmeler=dugmeler)
        except TelegramHata as e:
            gunluk("Çalıştır düğmesi gönderilemedi:", e)

    def _onay_sor(self, sid: str, komut: str, dizin, yanitla) -> None:
        """Kasa onayı gerektiren komut reddedildi: tek seferlik / her zaman / vazgeç düğmeleri sun."""
        bid = self.bekleyen_ekle({"tur": "onay", "oturum": sid, "komut": komut, "dizin": dizin})
        dugmeler = [[{"text": "✅ Tek seferlik onayla", "callback_data": f"y|{bid}|b"},
                     {"text": "♾ Her zaman onayla", "callback_data": f"y|{bid}|h"}],
                    [{"text": "✖ Vazgeç", "callback_data": f"y|{bid}|x"}]]
        try:
            self.yaz("🔐 Bu komut kasa onayı istiyor (korumalı değişikliği commit'e alır). Onaylarsan "
                     "Çalıştır düğmesi yeniden açılır.\n\n" + _kisalt(komut, 300), yanitla=yanitla,
                     dugmeler=dugmeler, oturum=sid, bidler=[bid])
        except TelegramHata as e:
            gunluk("onay sorusu gönderilemedi:", e)

    def _onay_secildi(self, kayit: dict, secim: str, mesaj: dict, cq: dict) -> None:
        mid = mesaj.get("message_id")
        komut = kayit.get("komut", "")
        if secim == "x" or not onay_adayi(komut):
            self._cevapla(cq["id"], "Vazgeçildi.")
            return
        if secim == "h":
            with self.durum.kilit:
                liste = [k for k in self.durum.v.get("onayli_komutlar", []) if k != komut.strip()]
                self.durum.v["onayli_komutlar"] = (liste + [komut.strip()])[-KALICI_ONAY_SINIRI:]
                self.durum.kaydet()
        self._cevapla(cq["id"], "Onaylandı")
        self._dugmeli_komut(kayit["oturum"], komut, kayit.get("dizin"), "hep" if secim == "h" else "bir",
                            "♾ Her zaman onaylandı (yalnız bu tam komut)." if secim == "h"
                            else "✅ Tek seferlik onaylandı.", mid)

    # ------------------------------------------------------------------ tam yetki
    def _tam_yetki_saat(self) -> float:
        v = self.ayar.get("tam_yetki_saat", 6)
        try:
            s = 6.0 if isinstance(v, bool) else float(v)
        except (TypeError, ValueError):
            s = 6.0
        if not math.isfinite(s):
            s = 6.0
        return min(max(s, 0.25), TAM_YETKI_AZAMI_SAAT)

    @staticmethod
    def _sure_metni(bitis: float | None) -> str:
        kalan = (bitis or 0) - time.time()
        dakika = math.ceil(kalan / 60) if math.isfinite(kalan) and kalan > 0 else 0
        sa, dk = divmod(dakika, 60)
        return (f"{sa} sa {dk} dk" if dk else f"{sa} sa") if sa else f"{dk} dk"

    def tam_yetki_bitis(self, sid: str) -> float | None:
        """Oturumun tam yetkisi sürüyorsa bitiş zamanı; süresi dolanları temizler."""
        with self.durum.kilit:
            ty = self.durum.v.get("tam_yetki") or {}
            simdi = time.time()
            eskiler = [k for k, v in ty.items() if isinstance(v, bool) or not isinstance(v, (int, float))
                       or not math.isfinite(v) or v <= simdi or v > simdi + TAM_YETKI_AZAMI_SAAT * 3600 + 60]
            if eskiler:
                for k in eskiler:
                    del ty[k]
                    self._kapsam_sil(k)
                self.durum.kaydet()
            kaynak = self.tam_yetki_kaynagi(sid)
            return float(ty[kaynak]) if kaynak else None

    def tam_yetki_kaynagi(self, sid: str) -> str | None:
        """`sid`e tam yetki veren kayıt: kendi kaydı ya da o yetki süresinde onu açan (hâlâ etkin) asistan oturumununki;
        ikisi de varsa geç biten. Süresi dolmuş kayıt ayıklanmış olmalıdır (tam_yetki_bitis)."""
        with self.durum.kilit:
            ty = self.durum.v.get("tam_yetki") or {}
            asil = (self.durum.v.get("yetki_kapsami") or {}).get(sid)
            adaylar = [sid] + ([asil] if asil and asil == self.durum.v.get("asistan_sid") else [])
            adaylar = [a for a in adaylar if isinstance(ty.get(a), (int, float)) and ty[a] > time.time()]
            return max(adaylar, key=lambda a: ty[a]) if adaylar else None

    def _acilis_zamanlari(self, satirlar: list[bytes]) -> dict[str, float]:
        """Kuyrukta "ac" kaydı olan oturumların açılış zamanı (ms). API çağrısı yapar: durum.kilit DIŞINDA çağrılır."""
        if not self.durum.v.get("yetki_bas"):
            return {}
        sonuc: dict[str, float] = {}
        for satir in satirlar:
            try:
                k = json.loads(satir)
                if not (k.get("tur") == "ac" and not k.get("cihaz") and isinstance(k.get("sid"), str)):
                    continue
                acilis = (self.oc.oturum(k["sid"]).get("time") or {}).get("created")
            except (ValueError, AttributeError, OpenCodeHata):
                continue
            if isinstance(acilis, (int, float)):
                sonuc[k["sid"]] = acilis
        return sonuc

    def _kapsama_al(self, sid: str, t=None, acilis=None) -> None:
        """durum.kilit altında: asistanın yetki açıkken açtığı iş, asistan sohbetinin o yetkisine bağlanır. Yetkiden
        önce (ya da önceki yetkide) açılan iş bağlanmaz; yetki kapanınca bağ silinir (_kapsam_sil)."""
        self.durum.v.pop("kapsam", None)  # 0.23.2 kaydı: kullanıcının oturumlarını da içerebilir
        asil = self.durum.v.get("asistan_sid")
        if not asil or sid == asil or not self.tam_yetki_bitis(asil):
            return
        bas = (self.durum.v.get("yetki_bas") or {}).get(asil) or 0
        if not isinstance(t, (int, float)) or t <= bas:  # zamanı bilinmeyen iş kapsanmaz
            return
        # Kuyruk kaydı tek başına yetmez: oturum da bu yetkiden sonra açılmış olmalı (eski oturum kapsanmasın).
        if acilis is None or acilis < int(bas * 1000):
            return
        kapsam = self.durum.v.setdefault("yetki_kapsami", {})
        kapsam.pop(sid, None)
        kapsam[sid] = asil
        for eski in list(kapsam)[:-KAPSAM_AZAMI]:
            del kapsam[eski]

    def _kapsam_sil(self, asil: str) -> None:
        """durum.kilit altında: biten yetkinin kapsadığı işler sonraki yetkiye taşınmaz."""
        kapsam = self.durum.v.get("yetki_kapsami") or {}
        for k in [k for k, v in kapsam.items() if v == asil]:
            del kapsam[k]
        (self.durum.v.get("yetki_bas") or {}).pop(asil, None)

    @staticmethod
    def _saat_sinirla(v) -> float | None:
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
            return None
        return min(max(float(v), 0.25), TAM_YETKI_AZAMI_SAAT)

    def _tam_yetkililer(self) -> dict[str, float]:
        """Tam yetkisi süren oturumlar → bitiş (süresi dolanlar temizlenir)."""
        self.tam_yetki_bitis("")  # temizlik
        with self.durum.kilit:
            return dict(self.durum.v.get("tam_yetki") or {})

    def tam_yetki_ver(self, sid: str, saat: float | None = None) -> float:
        saat = self._saat_sinirla(saat) or self._tam_yetki_saat()
        bitis = time.time() + saat * 3600
        with self.durum.kilit:
            if not self.tam_yetki_bitis(sid):  # yenileme değil, yeni yetki
                self._kapsam_sil(sid)
                self.durum.v.setdefault("yetki_bas", {})[sid] = time.time()
            self.durum.v["yetki_donem"] = int(self.durum.v.get("yetki_donem") or 0) + 1
            self.durum.v.setdefault("tam_yetki", {})[sid] = bitis
            self.durum.kaydet()
        gunluk(f"tam yetki verildi ({sid[-8:]}), {saat:g} sa")
        self._yetki_izleyici_baslat(sid)
        # Askıdaki izinler OpenCode'a tek tek yanıtlanır (alt süreç): ana döngü (düz "dur", /yetki kapat) beklemesin.
        self._arka_planda(self._bekleyen_izinleri_onayla, sid)
        with self.durum.kilit:
            kapsanan = [k for k, v in (self.durum.v.get("yetki_kapsami") or {}).items() if v == sid]
        for k in kapsanan:
            self._arka_planda(self._bekleyen_izinleri_onayla, k)
        return bitis

    def _bekleyen_izinleri_onayla(self, sid: str) -> None:
        """Yetki verilmeden önce sorulmuş, hassas olmayan ve hâlâ bekleyen izinleri tek tek onaylar."""
        with self.durum.kilit:
            b = self.durum.v["bekleyen"]
            adaylar = [k for k, v in b.items()
                       if v.get("tur") == "izin" and v.get("oturum") == sid and v.get("hassas") is False
                       and v.get("suzgec") == IZIN_SUZGEC]
        for k in adaylar:
            try:
                with self._oto_kilit:  # yetki kapatma, gönderim bitmeden araya giremez
                    with self.durum.kilit:
                        # Her yanıttan önce yetki ve kayıt yeniden doğrulanır; kayıt toptan değil tek tek silinir.
                        if not self.tam_yetki_bitis(sid):
                            break
                        v = self.durum.v["bekleyen"].get(k)
                        if not v or v.get("tur") != "izin" or v.get("oturum") != sid or v.get("hassas") is not False:
                            continue
                        del self.durum.v["bekleyen"][k]
                        self.durum.kaydet()
                    self.oc.izin_yanitla(sid, v["izin"], "once")
            except OpenCodeHata as e:
                gunluk(f"bekleyen izin onaylanamadı ({sid[-8:]}):", e)
                self._ilk_kez(sid, v["izin"], unut=True)  # izleyici sonraki yoklamada yeniden ele alır
                continue
            gunluk(f"otomatik izin ({sid[-8:]}): askıdaki {v['izin']}")
            if v.get("mesaj_id"):
                try:
                    self.tg.duzenle(self.chat, v["mesaj_id"], f"{v.get('metin', '')}\n\n→ tam yetkiyle izin verildi")
                except TelegramHata:
                    pass

    def _izleniyor(self, sid: str) -> bool:
        with self.durum.kilit:
            return any(isinstance(k, dict) and k.get("sid") == sid for k in (self.durum.v.get("izlenen") or {}).values())

    def _yetki_izleyici_baslat(self, sid: str) -> None:
        """Tam yetkili oturumun izinleri, bot o oturumda yanıt beklemiyorken de (ör. OpenChamber'dan başlatılan iş)
        yoklanır; yoksa yetki kullanıcı Telegram'dan yazana kadar etkisiz kalırdı. Yetki bitince durur."""
        with self._izleyici_kilit:
            if sid in self._yetki_izlenen:
                return
            self._yetki_izlenen.add(sid)
        t = threading.Thread(target=self._yetki_izle, args=(sid,), daemon=True, name=f"yetki-{sid[-6:]}")
        t.start()

    def _yetki_izle(self, sid: str) -> None:
        try:
            while not self.dur_istegi.is_set() and self.tam_yetki_bitis(sid):
                self.dur_istegi.wait(max(YETKI_YOKLAMA_SN, self.izleme_aralik * 5))
                if self.dur_istegi.is_set() or not self.tam_yetki_bitis(sid) or self._izleniyor(sid):
                    continue  # yanıt izleyicisi varsa izinleri o ele alır
                try:
                    izinler = self.oc.izinler(sid) or []
                except OpenCodeHata:
                    continue
                for iz in izinler:
                    if not isinstance(iz, dict) or not iz.get("id") or not self._ilk_kez(sid, iz["id"]):
                        continue
                    try:
                        self._izin_otomatik(sid, iz, None)
                    except TelegramHata:
                        self._ilk_kez(sid, iz["id"], unut=True)
        except Exception:  # noqa: BLE001
            gunluk("yetki izleyicisi hata verdi:\n" + traceback.format_exc(limit=5))
        finally:
            with self._izleyici_kilit:
                self._yetki_izlenen.discard(sid)

    def tam_yetki_al(self, sid: str) -> bool:
        with self._oto_kilit, self.durum.kilit:
            self.durum.v["yetki_donem"] = int(self.durum.v.get("yetki_donem") or 0) + 1
            ty = self.durum.v.get("tam_yetki") or {}
            vardi = ty.pop(sid, None) is not None
            self._kapsam_sil(sid)
            asil = (self.durum.v.get("yetki_kapsami") or {}).pop(sid, None)
            vardi = vardi or bool(asil and ty.get(asil))
            self.durum.kaydet()
        if vardi:
            gunluk(f"tam yetki geri alındı ({sid[-8:]})")
        return vardi

    def _yetki_notu(self, sid: str, kullanici: bool = False) -> tuple[str, float | None]:
        """Asistana gidecek iletiye eklenecek tek satırlık yetki notu (yoksa "") ve geçerli bitiş: açıkken her
        kullanıcı iletisine, ayrıca açılış/yenileme/kapanışta bir kez. Ayrı ileti gönderilmez."""
        bitis = self.tam_yetki_bitis(sid)
        with self.durum.kilit:
            onceki = (self.durum.v.get("yetki_bildirilen") or {}).get(sid)
        if bitis and (kullanici or bitis != onceki):
            return (f"\n\n[Bot notu — kullanıcı yazmadı] Bu sohbette tam yetki açık (kalan {self._sure_metni(bitis)}): "
                    "onay sormadan devam et; yine de evet/hayır sorman gerekirse ve soru yönergeye göre kendiliğinden "
                    "onaylanabiliyorsa yanıtı [[onay:otomatik]] ile bitir."), bitis
        if bitis or not onceki:
            return "", bitis
        return ("\n\n[Bot notu — kullanıcı yazmadı] Bu sohbetteki tam yetki kapandı (süresi doldu ya da geri "
                "alındı); izinler ve onaylar yine kullanıcıya sorulur."), None

    def _yetki_bildirildi(self, sid: str, bitis: float | None) -> None:
        with self.durum.kilit:
            kayit = self.durum.v.setdefault("yetki_bildirilen", {})
            if bitis:
                kayit[sid] = bitis
            else:
                kayit.pop(sid, None)
            self.durum.kaydet()

    def _izin_otomatik(self, sid: str, iz: dict, mid: int) -> None:
        """Tam yetkili oturumun izin isteği: sormadan bir kez onaylanır, kullanıcıya kısa bilgi gider. Botun kendi
        dosyalarına ve kimlik bilgilerine dokunan istek tam yetkide de kullanıcıya sorulur."""
        if not self.tam_yetki_bitis(sid):  # yoklama sırasında kapandı
            self._izin_sor(sid, iz, mid, otomatik_dene=False)
            return
        if _hassas_izin(iz):
            gunluk(f"otomatik izin verilmedi ({sid[-8:]}): hassas yol, kullanıcıya soruluyor")
            self._izin_sor(sid, iz, mid, otomatik_dene=False)
            return
        try:
            with self._oto_kilit:
                acik = bool(self.tam_yetki_bitis(sid))
                if acik:
                    self.oc.izin_yanitla(sid, iz["id"], "once")
            if not acik:  # denetimle gönderim arasında kapandı
                self._izin_sor(sid, iz, mid, otomatik_dene=False)
                return
        except OpenCodeHata as e:
            self._ilk_kez(sid, iz["id"], unut=True)  # yanıtlanamadı: sonraki yoklamada yeniden dene
            gunluk(f"otomatik izin yanıtlanamadı ({sid[-8:]}):", e)
            return
        kaynak = _maskele(_izin_kaynagi(iz))
        gunluk(f"otomatik izin ({sid[-8:]}): {iz.get('action', '?')} {_kisalt(kaynak, 200)}")
        metin = f"🔓 Otomatik izin (tam yetki) · {_kisalt(self.baslik(sid), 40)}: {iz.get('action', '?')}"
        if kaynak:
            metin += f"\n{_kisalt(kaynak, 200)}"
        if iz.get("message"):
            metin += f"\n{_kisalt(_maskele(str(iz['message'])), 200)}"
        # Kapatma düğmesi yetkiyi veren sohbete bağlanır: asistandan gelen yetkide hepsini birden kapatır.
        bid = self.bekleyen_ekle({"tur": "tam_yetki", "oturum": self.tam_yetki_kaynagi(sid) or sid, "kaynak": "bildirim", "is_sid": sid})
        try:  # tek dokunuşla acil kapatma
            self.yaz(metin, yanitla=mid, oturum=sid, bidler=[bid],
                     dugmeler=[[{"text": "🔒 Yetkiyi kapat", "callback_data": f"ty|{bid}|k"}]])
        except TelegramHata as e:
            gunluk("telegram yazılamadı:", e)

    def yetki_komutu(self, arg: str, mid: int) -> None:
        sozler = _kucuk_tr(arg).split()
        if sozler and sozler[0] in _HEPSI_SOZLERI or (len(sozler) == 2 and sozler[1] in _HEPSI_SOZLERI):
            kapatilan = [sid for sid in self._tam_yetkililer() if self.tam_yetki_al(sid)]
            self.yaz(f"🔒 {len(kapatilan)} sohbette tam yetki geri alındı." if kapatilan
                     else "Tam yetkili sohbet yok.", yanitla=mid)
            return
        saat = None
        if arg and _kucuk_tr(arg) not in _KAPAT_SOZLERI:
            saat = sure_ayristir(arg)
            if saat is None:
                self.yaz("Yalnız /yetki yazın; seçenekler düğmeyle gelir.", yanitla=mid)
                return
            saat = self._saat_sinirla(saat)
        aktif = self._asistan_oturumu(mid)
        if not aktif:
            return
        b = self.baslik(aktif)
        if _kucuk_tr(arg) in _KAPAT_SOZLERI:
            vardi = self.tam_yetki_al(aktif)
            # Oturuma mesaj gönderilmez (yeni tur başlatmasın); izinler bundan sonra yine size sorulur.
            self.yaz(f"🔒 '{b}': tam yetki geri alındı; bundan sonraki izin istekleri yine size sorulur." if vardi
                     else f"'{b}' sohbetinde tam yetki zaten yok.", yanitla=mid, oturum=aktif)
            return
        self.yetki_ekrani.ac(aktif, mid, round(saat * 60) if saat else None)

    def _tam_yetki_secildi(self, kayit: dict, secim: str, mesaj: dict, cq: dict, bid: str) -> None:
        mid = mesaj.get("message_id")
        sid = kayit["oturum"]
        if kayit.get("kaynak") == "komut" and secim == "v":  # 0.23.2'nin /yetki iletisi: yetki vermez, yeni ekrana döner
            with self.durum.kilit:
                r = (self.durum.v.get("kararlar") or {}).get(bid)
                if isinstance(r, dict):
                    r["karar"] = "✖ Eski ekran; yetki verilmedi"
                    self.durum.kaydet()
            self._cevapla(cq["id"], "Bu ekran eskiydi; yetki verilmedi, ekran yenilendi")
            self.yetki_ekrani.yenile(mid, "Bu ekran eskiydi; yetki verilmedi, ekran yenilendi.")
            return
        istek = kayit.get("kaynak") == "istek"  # ajan yanıtında istedi: oturum kararı bekliyor, ona bildirilir
        if secim == "v" and not istek:  # bildirim kaydı yalnız kapatır
            self._cevapla(cq["id"], "Bu düğme yetki vermez; /yetki yazın")
            return
        if secim == "k":
            is_sid = kayit.get("is_sid")
            is_vardi = bool(is_sid and is_sid != sid and self.tam_yetki_al(is_sid))  # işin kendi kaydı ve kapsamı
            vardi = self.tam_yetki_al(sid) or is_vardi
            self._cevapla(cq["id"], "Tam yetki geri alındı" if vardi else "Tam yetki zaten kapalı")
            self._yaz_sessiz(f"🔒 '{self.baslik(sid)}': tam yetki geri alındı.", mid, sid)
            return
        if secim == "x":
            self._cevapla(cq["id"], "Tam yetki verilmedi")
            if istek:
                self.onaylar.iletildi(bid, self.teslim(
                    sid, "Tam yetki vermiyorum. Yetki gerektirmeyen kısımla devam et; gerekirse dur ve sor."
                    + self.onaylar.baglam(bid, kayit, "ret"), mid, Karar(sid, 1.0, "onay")))
            return
        bitis = self.tam_yetki_ver(sid, kayit.get("saat"))
        sure = self._sure_metni(bitis)
        self._cevapla(cq["id"], f"Tam yetki: {sure}")
        if istek:
            if self._asistan_mi(sid):  # aşağıdaki ileti bunu zaten söylüyor; not ikinci kez eklenmesin
                self._yetki_bildirildi(sid, bitis)
            self.onaylar.iletildi(bid, self.teslim(
                        sid, f"Telegram'dan bu sohbete {sure} tam yetki verdim: izin istekleri sormadan "
                             "onaylanır, işe onay sormadan devam et. Geri alınamaz ya da dışa dönük işler (git push, "
                             "yayın, kalıcı silme, ödeme) için yine sor." + self.onaylar.baglam(bid, kayit, "onay"),
                        mid, Karar(sid, 1.0, "onay")))
        else:
            self._yaz_sessiz(f"🔓 '{self.baslik(sid)}': {sure} tam yetki verildi. Geri almak için /yetki kapat.",
                             mid, sid)

    def _arka_planda(self, hedef, *arg) -> None:
        """Yavaş iş (ağ, alt süreç) güncelleme döngüsünü bekletmesin."""
        def calis():
            try:
                hedef(*arg)
            except Exception:  # noqa: BLE001 — iş parçacığı sessizce ölmesin; iz günlüğe
                gunluk(f"arka plan işi ({getattr(hedef, '__name__', '?')}) hata verdi:\n" + traceback.format_exc(limit=5))
        t = threading.Thread(target=calis, daemon=True, name=getattr(hedef, "__name__", "arka"))
        t.start()
        self._izleyici_ekle(t)

    def _tekil_arka_planda(self, anahtar: str, hedef, *arg) -> bool:
        """Aynı işten (ör. kota/çalışanlar yenileme) aynı anda en çok bir tane: hızlı dokunuşlar iş parçacığı ve alt
        süreç (agy, opencode) yığmasın. Zaten sürüyorsa False."""
        with self._izleyici_kilit:
            if anahtar in self._ucustaki:
                return False
            self._ucustaki.add(anahtar)

        def calis(*a):
            try:
                hedef(*a)
            finally:
                with self._izleyici_kilit:
                    self._ucustaki.discard(anahtar)
        calis.__name__ = getattr(hedef, "__name__", "arka")
        self._arka_planda(calis, *arg)
        return True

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

    def _bot_isleri(self) -> set[str]:
        """Botun kendi izlediği işlerin oturum kimlikleri (işler + devam takibi)."""
        with self.durum.kilit:
            kimlikler: set[str] = set()
            for kaynak in ("isler", "takip"):
                d = self.durum.v.get(kaynak)
                if isinstance(d, dict):
                    kimlikler.update(k for k in d if isinstance(k, str))
        return kimlikler

    def _servis_oturumlari(self) -> tuple[list[dict] | None, str]:
        """Ortak çalışan oturum kaynağı (OpenCode + Claude Code + agy) ve erişilemezse tek satır uyarı.
        None: servis okunamadı (yedek olarak yalnız bot işleri gösterilir)."""
        return calisan_oturumlar(self.oc)

    def _gercekten_calisiyor(self, o: dict, simdi: float, *, servis_kaydi: bool | None = None) -> bool:
        """Oturum gerçekten çalışıyor mu? Ortak `oturum_calisiyor_mu` kuralını uygular.
        Aktif listeden (`servis_kaydi=True`) gelen uzun turlar `busy` damgası 10 dk'yı geçse de korunur;
        yalnız aktif listede olmayan yedek bot işleri bayat damga süresine (CALISAN_BAYAT_SN) tabidir."""
        if servis_kaydi is None:
            servis_kaydi = isinstance(o, dict) and o.get("_aktif_tip") is not None
        return oturum_calisiyor_mu(o, servis_kaydi=servis_kaydi, simdi=simdi, bayat_sn=CALISAN_BAYAT_SN)

    def _yanit_bekleyenler(self) -> set[str]:
        """Telegram'da kullanıcının izin ya da form yanıtını bekleyen oturumlar."""
        simdi = time.time()
        with self.durum.kilit:
            izin = {k.get("oturum") for k in self.durum.v["bekleyen"].values()
                    if k.get("tur") == "izin" and simdi - k.get("t", 0) <= BEKLEYEN_OMUR_SN}
        return {x for x in izin | {f.get("sid") for f in self.form_ilet.acik()} if x}

    def _calisan_isler(self) -> tuple[list[dict], list[str]]:
        """Bu cihazda çalışan işler, en yeni etkinlik üstte: botun izlediği işler + tüm etkin arka uçlardaki (OpenCode,
        Claude Code, agy) oturumlar + agy süreçleri. Aynı oturum iki kez dönmez. İkinci değer: uyarı satırları."""
        bot_isleri = self._bot_isleri()
        servis, servis_uyari = self._servis_oturumlari()
        simdi = time.time()
        onbellek: dict[str, dict] = {}

        def oku(sid: str) -> dict:
            if sid in onbellek:
                return onbellek[sid]
            for o in servis or ():
                if o.get("id") == sid:
                    onbellek[sid] = o
                    return o
            try:
                onbellek[sid] = self.oc.oturum(sid)
            except OpenCodeHata:
                onbellek[sid] = {}
            return onbellek[sid]

        servis_kimlikleri = {o["id"] for o in servis} if servis is not None else set()
        if servis is None:
            try:
                kimlikler = sorted(set(self.oc.calisanlar()) | bot_isleri)
            except OpenCodeHata:
                kimlikler = sorted(bot_isleri)
        else:
            kimlikler = sorted(servis_kimlikleri | bot_isleri)
        asistanlar = self._asistan_sidleri()
        # Botun eşleşmiş asistan oturumları (tüm arka uçlar) ve alt ajanları /calisan'da hiç görünmez: kullanıcının işi değil.
        gizli: set[str] = set(asistanlar)
        for sid in kimlikler:
            o, adim = oku(sid), 0
            while o.get("parentID") and adim < 8:
                if o.get("parentID") in asistanlar:
                    gizli.add(sid)
                    break
                o, adim = oku(o["parentID"]), adim + 1
        # Ortak kural: canlı aktif listeden gelenler (uzun turlar dahil) korunur; yalnız listede olmayan yedek
        # kayıtlar bayat damga kesmesine girer.
        kimlikler = [sid for sid in kimlikler
                     if sid not in gizli
                     and self._gercekten_calisiyor(oku(sid), simdi, servis_kaydi=(sid in servis_kimlikleri))]

        def model_metni(o: dict) -> str:
            m = o.get("model") if isinstance(o, dict) else None
            if not isinstance(m, dict) or not m.get("id"):
                return ""
            ad = f"{m['id']}" if not m.get("providerID") else f"{m['providerID']}/{m['id']}"
            v = m.get("variant")
            if v and v != "default":
                ad += f" ({v})"
            return _kisalt(ad, 34)

        # Alt ajan oturumları en üstteki ana sohbetin altında gösterilir; ana sohbet o an
        # beklemedeyse (ör. arka plan alt ajanı çalışırken) yine listelenir, yoksa iş görünmez kalır.
        kokler: dict[str, list[str]] = {}
        for sid in kimlikler:
            kok, o, adim = sid, oku(sid), 0
            while o.get("parentID") and adim < 8:
                kok, adim = o["parentID"], adim + 1
                o = oku(kok)
            alt = kokler.setdefault(kok, [])
            if kok != sid:
                alt.append(sid)
        calisan_kume, yetkili, bekleyen = set(kimlikler), self._tam_yetkililer(), self._yanit_bekleyenler()
        isler = []
        for kok in sorted(kokler, key=lambda k: son_etkinlik(oku(k)) if oku(k) else 0, reverse=True):
            o, altlar = oku(kok), sorted(kokler[kok])
            busy = [b for x in ([kok] if kok in calisan_kume else altlar) if (b := (oku(x).get("time") or {}).get("busy"))]
            if bekleyen & {kok, *altlar}:
                simge, not_ = "❓", "yanıtınızı bekliyor"
            elif kok in calisan_kume:
                simge, not_ = "▶️", ""
            else:
                simge, not_ = "⏸", "beklemede, alt ajan çalışıyor"
            isler.append({
                "simge": simge, "not": not_, "baslik": o.get("title") or kok[-8:], "model": model_metni(o),
                "dizin": ((o.get("location") or {}).get("directory") or "").rstrip("/").rsplit("/", 1)[-1],
                "sure": _sure_kisa(simdi - min(busy) / 1000) if busy else "", "yetkili": kok in yetkili,
                "bot": bool(bot_isleri & {kok, *altlar}), "alt": [oku(a).get("title") or a[-8:] for a in altlar]})
        try:
            sarmal, dogrudan = agy_isleri(self.agy_ps())
        except Exception:  # noqa: BLE001 — agy satırı paneli düşürmesin
            sarmal, dogrudan = [], []
        # Botun kendi agy oturumlarının süreci de `ps`te görünür: listede olan kadarı ikinci kez yazılmaz.
        dogrudan = dogrudan[sum((oku(k).get("model") or {}).get("providerID") == "agy" for k in kimlikler):]
        isler += [{"simge": "▶️", **a} for a in sarmal + dogrudan]
        return isler, [servis_uyari] if servis_uyari else []

    @staticmethod
    def _calisan_blogu(no: int, i: dict) -> str:
        """Bir işin bloğu: numara, simge ve başlık; altında model/klasör ile cihaz/süre satırları (telefona sığar)."""
        satirlar = [f"{no}. {i['simge']} {'🔓 ' if i.get('yetkili') else ''}{_kisalt(i['baslik'], 44)}"]
        for parcalar in ([i.get("model"), i.get("dizin")],
                         [i.get("cihaz") and f"{CIHAZ.ISARET}{i['cihaz']}", i.get("sure") and f"⏱ {i['sure']}",
                          i.get("bot") and "📌 bot işi"],
                         [i.get("not")]):
            if dolu := [str(x) for x in parcalar if x]:
                satirlar.append("   " + " · ".join(dolu))
        alt = i.get("alt") or []
        satirlar += [f"   ↳ alt ajan: {_kisalt(a, 40)}" for a in alt[:CALISAN_ALT_AZAMI]]
        if len(alt) > CALISAN_ALT_AZAMI:
            satirlar.append(f"   ↳ {len(alt) - CALISAN_ALT_AZAMI} alt ajan daha")
        return "\n".join(satirlar)

    def _calisan_sayfasi(self, sayfa: int = 0) -> tuple[str, list]:
        """/calisan iletisi: (metin, düğmeler). Sayfa sınır dışındaysa (iş bitmiş olabilir) son sayfaya kırpılır."""
        isler, uyarilar = self._calisan_isler()
        try:
            c = self.kutu_bul()
        except CIHAZ.CihazHata as e:
            c, uyarilar = None, uyarilar + [f"⚠️ Öteki cihazlara bakılamadı: {e}"]
        if c:
            isler = [{**i, "cihaz": c["ad"]} for i in isler]
            es_isler, es_notlar = self._es_calisanlar(c)
            isler, uyarilar = isler + es_isler, uyarilar + es_notlar
        sayfa_sayisi = max(1, -(-len(isler) // CALISAN_AZAMI))
        sayfa = min(max(0, sayfa), sayfa_sayisi - 1)
        lt = time.localtime()
        ust = f"⚙️ Çalışan işler{f' ({len(isler)})' if isler else ''} · {lt.tm_hour:02d}:{lt.tm_min:02d}"
        ilk = sayfa * CALISAN_AZAMI
        bloklar = [self._calisan_blogu(n, i) for n, i in enumerate(isler[ilk:ilk + CALISAN_AZAMI], ilk + 1)]
        ek_metin, ek_dugme = self.bitince.panel()
        metin = "\n\n".join([ust] + (bloklar or ["Şu an çalışan sohbet yok."]) + ([ek_metin] if ek_metin else []) + (["\n".join(uyarilar)] if uyarilar else []))
        dugmeler = [[{"text": "🔄 Yenile", "callback_data": f"w|0|{sayfa}"}]]
        if sayfa_sayisi > 1:
            gez = [{"text": f"{sayfa + 1}/{sayfa_sayisi}", "callback_data": f"w|0|{sayfa}"}]
            if sayfa:
                gez.insert(0, {"text": "◀️ Önceki", "callback_data": f"w|0|{sayfa - 1}"})
            if sayfa < sayfa_sayisi - 1:
                gez.append({"text": "Sonraki ▶️", "callback_data": f"w|0|{sayfa + 1}"})
            dugmeler.insert(0, gez)
        return metin, ek_dugme + dugmeler

    def _calisan_gonder(self, yanitla: int | None, duzenlenecek: int | None, sayfa: int = 0) -> None:
        try:
            metin, dugmeler = self._calisan_sayfasi(sayfa)
        except Exception as e:  # noqa: BLE001
            gunluk("çalışanlar okunamadı:\n" + traceback.format_exc(limit=5))
            metin = f"⚠️ Çalışan sohbetler okunamadı ({type(e).__name__}); ayrıntı servis günlüğünde."
            dugmeler = [[{"text": "🔄 Yenile", "callback_data": f"w|0|{sayfa}"}]]
        try:
            if duzenlenecek:
                self.tg.duzenle(self.chat, duzenlenecek, metin, dugmeler=dugmeler)
                return
            self.yaz(metin, yanitla=yanitla, dugmeler=dugmeler)
        except TelegramHata as e:
            gunluk("çalışan mesajı gönderilemedi:", e)

    def _pano_gonder(self, mid: int) -> None:
        # _bellek_dizini() ilk projeye düşebilir; panoda yalnız açık kasa ayarına güvenilir.
        self._yaz_sessiz(PANO.pano_metni(self.ayar.get("bellek_vault")), mid)

    # ------------------------------------------------------------------ iş kademeleri (kademe.py)
    def _kademe_yaz(self, metin: str, dugmeler, yanitla: int | None, mesaj_id: int | None, bid: str | None) -> None:
        metin = _kisalt_satirli(metin, 3900)
        try:
            if mesaj_id:
                self.tg.duzenle(self.chat, mesaj_id, metin, dugmeler=dugmeler)
            else:
                self.yaz(metin, yanitla=yanitla, dugmeler=dugmeler, bidler=[bid])
        except TelegramHata as e:
            gunluk("iş modelleri mesajı gönderilemedi:", e)

    def _kademe_kaydi(self, mesaj_id: int | None, **alanlar) -> str:
        return self.bekleyen_ekle({"tur": "kademe", **alanlar, **({"mesaj_id": mesaj_id} if mesaj_id else {})})

    def _kademe_gonder(self, yanitla: int | None, mesaj_id: int | None, sonuc: str = "") -> None:
        """/kademe sayfası; `sonuc` az önceki değişikliğin satırıdır."""
        ust = sonuc + "\n\n" if sonuc else ""
        try:
            d = KD.durum(self.ayar.get("bellek_vault"))
        except KD.Hata as e:
            self._kademe_yaz(ust + str(e), None, yanitla, mesaj_id, None)
            return
        secimler = ["g", "t", "x"] if d["geri_var"] else ["t", "x"]
        secimler += ["d" + k for k in KD.KADEMELER] + [f"{h}{i}" for h in "ur" for i in range(len(d["oneriler"]))]
        bid = self._kademe_kaydi(mesaj_id, oneriler=[o["id"] for o in d["oneriler"]], secimler=secimler)
        self._kademe_yaz(ust + KD.sayfa_metni(d), KD.sayfa_dugmeleri(bid, d), yanitla, mesaj_id, bid)

    def _kademe_soz(self, mid, kademe, adlar):
        try:
            ms = self._modeller()
            hedefler = [KD.soz_hedefi(ad, ms, varyantlar) for ad in adlar]
        except (KD.Hata, OpenCodeHata):
            self._yaz_sessiz("Model veya efor tek bir seçenekle eşleşmedi. Değişiklik yok; /kademe ile seçin.", mid)
            return
        bid = self._kademe_kaydi(None, kademe=kademe, hedefler=hedefler, secimler=["y", "x"])
        metin = f"{KD.KADEMELER[kademe]} için kalıcı tercih: " + " veya ".join(hedefler)
        if len(hedefler) > 1:
            metin += "\nÖncelik yok; işi başlatırken seçim gerekir."
        self._kademe_yaz(metin, [[{"text": "✅ Kaydet", "callback_data": f"km|{bid}|y"},
                                 {"text": "✖ İptal", "callback_data": f"km|{bid}|x"}]], mid, None, bid)

    def _kademe_listesi(self, mid, kademe, grup=None, sayfa=0, grup_sayfa=0, model=None):
        durum = {"kademe": kademe, "grup": grup, "grup_sayfa": grup_sayfa, "model": model}
        uyarilar = []
        if model:
            m, hata = self._model_bul(model)
            if not m:
                raise KD.Hata(hata)
            vs = varyantlar(m)
            adlar = vs or ["Kaydet (efor yok)"]
            durum["eforlar"] = vs or [None]
            baslik, toplam = model + (" — Efor seçin" if vs else ""), 1
        elif grup is not None:
            _, uyarilar, parca, sayfa, toplam = self._model_sayfasi(grup, sayfa)
            durum["modeller"] = [m["providerID"] + "/" + m["id"] for m in parca]
            adlar = [_kisalt(m.get("name") or m["id"], 30) for m in parca]
            baslik = "Model seçin" if parca else "Bu grupta model yok"
        else:
            _, uyarilar, _, sayilar, parca, sayfa, toplam = self._grup_sayfasi(sayfa)
            durum["gruplar"] = parca
            adlar = [("Ücretsiz" if p == UCRETSIZ_GRUP else p) + (" (CLI)" if p in ("claude-code", "agy") else "")
                     + f" · {sayilar[p]}" for p in parca]
            baslik = "Grup seçin"
        secimler = [str(i) for i in range(len(adlar))] + ["o", "x"]
        if not model:
            secimler += [f"s{n}" for n in (sayfa - 1, sayfa + 1) if 0 <= n < toplam]
        bid = self._kademe_kaydi(mid, **durum, sayfa=sayfa, secimler=secimler)
        tuslar = [{"text": ad, "callback_data": f"km|{bid}|{i}"} for i, ad in enumerate(adlar)]
        n = 3 if model else 2
        dugmeler = [tuslar[i:i+n] for i in range(0, len(tuslar), n)]
        if not model:
            dugmeler += self._sayfa_dugmeleri("km", bid, sayfa, toplam)[:-1]
        dugmeler.append([{"text": "◀ Geri", "callback_data": f"km|{bid}|o"},
                         {"text": "✖ İptal", "callback_data": f"km|{bid}|x"}])
        metin = f"{KD.KADEMELER[kademe]} — {baslik}" + (f" · sayfa {sayfa+1}/{toplam}" if toplam > 1 else "")
        self._kademe_yaz(metin + "".join(f"\n⚠️ {u}" for u in uyarilar), dugmeler, None, mid, bid)

    def _kademe_adim(self, k, secim, mid):
        ad, grup, gs = k.get("kademe"), k.get("grup"), k.get("grup_sayfa", 0)
        if secim.startswith("d"):
            return self._kademe_listesi(mid, secim[1:])
        if secim.startswith("s"):
            return self._kademe_listesi(mid, ad, grup, int(secim[1:]), gs)
        if secim == "o":
            if k.get("model"):
                return self._kademe_listesi(mid, ad, grup, k["sayfa"], gs)
            if grup is not None:
                return self._kademe_listesi(mid, ad, None, gs)
            return self._kademe_gonder(None, mid)
        if secim == "y":
            hedefler = k["hedefler"]
        else:
            i = int(secim)
            if "gruplar" in k:
                return self._kademe_listesi(mid, ad, k["gruplar"][i], 0, k["sayfa"])
            if "modeller" in k:
                return self._kademe_listesi(mid, ad, grup, k["sayfa"], gs, k["modeller"][i])
            efor = k["eforlar"][i]
            hedefler = [k["model"] + ("#" + efor if efor else "")]
        for hedef in hedefler:
            model, _, efor = hedef.partition("#")
            m, _ = self._model_bul(model)
            if not m or (efor or None) not in (varyantlar(m) or [None]):
                raise KD.Hata("Model veya efor artık geçerli değil; değişiklik yok.")
        return ["ata", ad, *hedefler]

    def _kademe_secildi(self, kayit: dict, secim: str, mesaj: dict, cq: dict) -> None:
        mesaj_id = mesaj.get("message_id")
        self._cevapla(cq["id"], None if secim == "x" else "Taranıyor…" if secim == "t" else "İşleniyor…")
        if secim == "t":
            self._duzenle_sessiz(mesaj_id, "🔄 Taranıyor… (bir dakika sürebilir)")
        else:
            try:
                self.tg.dugme_kaldir(self.chat, mesaj_id)
            except TelegramHata as e:
                gunluk("düğmeler kaldırılamadı:", e)
        if secim != "x":
            self._arka_planda(self._kademe_isle, kayit, secim, mesaj_id)

    def _kademe_isle(self, kayit: dict, secim: str, mesaj_id: int) -> None:
        try:
            if secim[0] in "ur":
                arglar = ["onayla" if secim[0] == "u" else "reddet", kayit["oneriler"][int(secim[1:])]]
            elif secim in ("g", "t"):
                arglar = ["geri" if secim == "g" else "tara"]
            elif secim.startswith(("m", "a")) or "refs" in kayit:
                raise KD.Hata("Eski menü; yeniden seçin.")
            else:
                arglar = self._kademe_adim(kayit, secim, mesaj_id)
                if not arglar:
                    return
            sonuc = KD.degistir(self.ayar.get("bellek_vault"), *arglar)
        except KD.Hata as e:
            sonuc = str(e)
        except OpenCodeHata:
            sonuc = "Model kataloğu okunamadı; değişiklik yok."
        self._kademe_gonder(None, mesaj_id, sonuc)

    def kademe_bildirim_tik(self, simdi: float | None = None) -> None:
        """Günde bir, 09:00-22:00 arasında: daha önce duyurulmamış bir öneri varsa açık önerileri bir kez bildirir."""
        simdi = time.time() if simdi is None else simdi
        if (not self.ayar.get("kademe_bildirim", True) or not self.chat or (self.nobet and not self.nobet.etkin)
                or not 9 <= time.localtime(simdi).tm_hour < 22):
            return
        with self.durum.kilit:
            son = self.durum.v.get("kademe_yoklama")
        if isinstance(son, (int, float)) and 0 <= simdi - son < KD.YOKLAMA_SN:
            return
        try:
            KD.kasa_bul(self.ayar.get("bellek_vault"))
        except KD.Hata:
            return
        with self.durum.kilit:
            self.durum.v["kademe_yoklama"] = simdi
            self.durum.kaydet()
        self._tekil_arka_planda("kademe_bildirim", self._kademe_bildir)  # ilk çağrı tarama yapabilir, yoklamayı tutmasın

    def _kademe_bildir(self) -> None:
        try:
            oneriler = KD.durum(self.ayar.get("bellek_vault"))["oneriler"]
        except KD.Hata as e:
            gunluk("iş modeli önerileri okunamadı:", e)
            return
        with self.durum.kilit:
            duyurulan = list(self.durum.v.get("kademe_duyurulan") or [])
        oneriler = [o for o in oneriler if o["id"] not in duyurulan]  # duyurulan yinelenmez; hepsi /kademe'de durur
        if not oneriler:
            return
        yeni = [o["id"] for o in oneriler]
        secimler = ["x"] + [f"{h}{i}" for h in "ur" for i in range(len(oneriler))]
        bid = self._kademe_kaydi(None, oneriler=yeni, secimler=secimler)
        dugmeler = KD.oneri_dugmeleri(bid, len(oneriler)) + [[{"text": "✖ Kapat", "callback_data": f"km|{bid}|x"}]]
        self.yaz(_kisalt_satirli(KD.oneri_metni(oneriler) + "\n\nAyrıntı: /kademe", 3900),
                 dugmeler=dugmeler, bidler=[bid])
        with self.durum.kilit:
            self.durum.v["kademe_duyurulan"] = (duyurulan + yeni)[-200:]
            self.durum.kaydet()

    # ------------------------------------------------------------------ bellek önerileri
    def _bellek_dizini(self) -> str:
        return os.path.expanduser(self.ayar.get("bellek_vault") or self.ayar["dizinler"][0])

    def _oneriler_gonder(self, yanitla: int | None) -> None:
        """Açık bellek önerileri: her biri ayrı mesaj, altında Onayla / Reddet (karar bellek CLI'sinin Telegram
        kanalıyla, sahibin kimliğiyle yazılır; bkz. bellek S-124)."""
        try:
            kod, cikti = self.bellek_calistir(["proposals", "list", "--json"], self._bellek_dizini())
            oneriler = _json_liste(cikti) if kod == 0 else None
        except Exception as e:  # noqa: BLE001
            gunluk("öneriler okunamadı:\n" + traceback.format_exc(limit=5))
            kod, cikti, oneriler = 1, type(e).__name__, None
        try:
            if not isinstance(oneriler, list):
                self.yaz(f"⚠️ Öneriler okunamadı (çıkış {kod}): {_kisalt(_maskele(cikti or ''), 300)}", yanitla=yanitla)
                return
            if not oneriler:
                self.yaz("📭 Açık bellek önerisi yok.", yanitla=yanitla)
                return
            self.yaz(f"🗂 {len(oneriler)} açık bellek önerisi:", yanitla=yanitla)
            for o in oneriler[:10]:
                oid = str(o.get("id") or "")
                if not _ONERI_KIMLIGI.match(oid):
                    continue
                metin = oneri_metni(o)
                bid = self.bekleyen_ekle({"tur": "oneri", "id": oid, "metin": metin})
                dugmeler = [[{"text": "✅ Onayla", "callback_data": f"o|{bid}|a"},
                             {"text": "⛔ Reddet", "callback_data": f"o|{bid}|r"}]]
                self.yaz(metin, dugmeler=dugmeler, bidler=[bid])
            if len(oneriler) > 10:
                self.yaz(f"(+{len(oneriler) - 10} öneri daha; karar verdikçe /oneriler ile yeniden listeleyin)")
        except TelegramHata as e:
            gunluk("öneri mesajı gönderilemedi:", e)

    def _oneri_karar(self, kayit: dict, secim: str, kimlik: int, mesaj_id: int | None) -> None:
        oid = kayit["id"]
        eylem = "approve" if secim == "a" else "reject"
        if not _ONERI_KIMLIGI.match(oid) or not isinstance(kimlik, int):
            return
        try:
            self.tg.dugme_kaldir(self.chat, mesaj_id)
        except (TelegramHata, AttributeError):
            pass
        try:
            kod, cikti = self.bellek_calistir(["proposals", eylem, oid, "--kanal", "telegram", "--kimlik", str(kimlik)],
                                              self._bellek_dizini())
        except Exception as e:  # noqa: BLE001
            kod, cikti = 1, f"çalıştırılamadı: {type(e).__name__}"
        gunluk(f"öneri {eylem} {oid}: çıkış {kod}")
        if kod == 0:
            sonuc = "✅ Onaylandı" if eylem == "approve" else "⛔ Reddedildi"
        else:
            sonuc = f"⚠️ {'Onay' if eylem == 'approve' else 'Ret'} uygulanamadı (çıkış {kod}): " \
                    f"{_kisalt(_maskele(cikti or ''), 400)}"
        try:
            if mesaj_id:
                self.tg.duzenle(self.chat, mesaj_id, f"{kayit['metin']}\n\n→ {sonuc}")
            else:
                self.yaz(sonuc)
        except TelegramHata as e:
            gunluk("öneri sonucu gönderilemedi:", e)

    def _izin_sor(self, sid: str, iz: dict, mid: int, otomatik_dene: bool = True) -> None:
        kaynak = _maskele(_izin_kaynagi(iz))
        metin = f"🔐 '{self.baslik(sid)}' izin istiyor: {iz.get('action', '?')}"
        if kaynak:
            metin += f"\n{_kisalt(kaynak, 600)}"
        if iz.get("message"):
            metin += f"\n{_kisalt(_maskele(str(iz['message'])), 400)}"
        bid = self.bekleyen_ekle({"tur": "izin", "oturum": sid, "izin": iz["id"], "metin": metin,
                                  "hassas": _hassas_izin(iz), "suzgec": IZIN_SUZGEC})
        # Yarış: soru hazırlanırken tam yetki verildiyse (verme anındaki tarama bu kaydı görmemiş olabilir) sorma.
        if otomatik_dene and self.tam_yetki_bitis(sid):
            with self.durum.kilit:
                self.durum.v["bekleyen"].pop(bid, None)
                self.durum.kaydet()
            self._izin_otomatik(sid, iz, mid)
            return
        dugmeler = [[{"text": "✅ Bir kez", "callback_data": f"p|{bid}|once"},
                     {"text": "♾ Her zaman", "callback_data": f"p|{bid}|always"},
                     {"text": "⛔ Reddet", "callback_data": f"p|{bid}|reject"}],
                    [{"text": f"🔓 İzin ver + bu sohbete tam yetki ({self._tam_yetki_saat():g} sa)",
                      "callback_data": f"p|{bid}|tam"}]]
        ileti = self.yaz(metin, yanitla=mid, dugmeler=dugmeler, oturum=sid, bidler=[bid])[-1]
        # Komut ya da yol okunmaz: seste anlaşılmaz, gizli bilgi taşıyabilir.
        self.bot_sesi(sid, f"'{self.baslik(sid)}' izninizi bekliyor. Ayrıntı ve düğmeler iletide.", ileti,
                      lambda m: self.onaylar.ses_eklendi(bid, m))


def _izin_kaynagi(iz: dict) -> str:
    """İzin isteğinin hedefleri (OpenCode sürümüne göre `resources` ya da `patterns`), düz metin."""
    liste = iz.get("resources") or iz.get("patterns") or []
    if isinstance(liste, str):
        liste = [liste]
    return ", ".join(str(x) for x in liste) if isinstance(liste, list) else str(liste)


def oneri_metni(o: dict) -> str:
    satirlar = [f"🗂 {o.get('id')} [{o.get('action', '?')}]"]
    if o.get("rationale"):
        satirlar.append(_kisalt(str(o["rationale"]), 300))
    for s in (o.get("ozet") or [])[:4]:
        satirlar.append("• " + _kisalt(str(s), 280))
    if not o.get("ozet") and o.get("targets"):
        satirlar.append("hedef: " + ", ".join(map(str, o["targets"]))[:300])
    return "\n".join(satirlar)


def _json_liste(cikti: str):
    """CLI çıktısındaki ilk JSON listesi (öncesinde/sonrasında bildirim satırı olabilir)."""
    i = (cikti or "").find("[")
    if i < 0:
        return None
    try:
        return json.JSONDecoder().raw_decode(cikti[i:])[0]
    except ValueError:
        return None


def bellek_calistir(argv: list[str], vault: str, sure: float = 120) -> tuple[int, str]:
    """bellek CLI'sini vault dizininde, AJAN ORTAMI TEMİZLENMİŞ olarak çalıştırır (karar sahibin düğmesidir).
    Dönüş: (çıkış kodu, stdout+stderr). Kabuk yok: argümanlar liste olarak geçer."""
    env = {k: v for k, v in os.environ.items() if k not in AJAN_ORTAMI}
    try:
        p = subprocess.run([os.path.join(vault, "bellek"), *argv], cwd=vault, env=env, stdin=subprocess.DEVNULL,
                           capture_output=True, text=True, errors="replace", timeout=sure)
    except subprocess.TimeoutExpired:
        return 124, f"zaman aşımı ({sure:g} sn)"
    except OSError as e:
        return 127, f"çalıştırılamadı: {type(e).__name__}: {e}"
    return p.returncode, (p.stdout or "") + ("\n" + p.stderr if p.stderr else "")


def _systemd_tirnak(yol: str) -> str:
    return '"' + yol.replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%") + '"'


def servis_birimi(klasor: str, python: str, hata_bildir: bool, opencode: str | None = None,
                   ikililer: list[str] | None = None) -> str:
    """systemd kullanıcı birimi; yollar kurulum yerinden gelir (paket herhangi bir klasöre kopyalanabilir).
    `opencode` ve öteki arka uç ikililerinin (`claude`, `agy`) klasörü PATH'in başına eklenir: npm/nvm ya da
    ~/.opencode/bin kurulumları da bulunur."""
    import os.path
    hata = "OnFailure=hata-bildir@%n.service\n" if hata_bildir else ""
    yol = "%h/.local/bin:/usr/local/bin:/usr/bin:/bin"
    for ikili in reversed([opencode, *(ikililer or [])]):
        dizin = os.path.dirname(ikili).replace("%", "%%") if ikili else ""
        if dizin and dizin not in yol.split(":"):
            yol = f"{dizin}:{yol}"
    return ("[Unit]\nDescription=Telegram tek kanal → OpenCode oturum yönlendiricisi\n"
            "After=network-online.target opencode-servis.service\nWants=network-online.target\n" + hata +
            "StartLimitIntervalSec=600\nStartLimitBurst=5\n\n"
            f"[Service]\nType=simple\nWorkingDirectory={klasor.replace('%', '%%')}\n"
            f"ExecStart={_systemd_tirnak(python)} -m yonlendirici calistir\n"
            f'Environment=PYTHONUNBUFFERED=1\nEnvironment="PATH={yol}"\n'
            "Restart=on-failure\nRestartSec=15\nMemoryMax=300M\n\n[Install]\nWantedBy=default.target\n")


def servis_yaz() -> str:
    import shutil
    from pathlib import Path
    opencode = shutil.which("opencode")
    if not etkin_arka_uclar(A.ayar_yukle()):
        raise SystemExit("ne opencode ne claude ne de agy bulundu (PATH). En az birini kurun ya da PATH'e ekleyin.")
    birim_dizini = Path(A._xdg("XDG_CONFIG_HOME", ".config")) / "systemd" / "user"
    birim_dizini.mkdir(parents=True, exist_ok=True)
    hedef = birim_dizini / "telegram-yonlendirici.service"
    klasor = str(Path(__file__).resolve().parent.parent)
    metin = servis_birimi(klasor, sys.executable, (birim_dizini / "hata-bildir@.service").is_file(), opencode,
                          [shutil.which("claude"), shutil.which("agy")])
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
    if komut == "calistir":
        A.ayar_dogrula(A.ayar_yukle())
    if komut == "calistir":
        ayar = A.ayar_yukle()
        cihaz = CIHAZ.iki_cihaz(ayar)
        tg = CIHAZ.CihazTelegram(A.token_oku(), cihaz) if cihaz else Telegram(A.token_oku())
        bot = Bot(tg, Bilesik(ayar, isci=True), ayar, A.Durum())
        bot.calistir()
        return 0
    if komut == "eslestir":
        d = A.Durum()
        kod = eslestirme_kodu_olustur(d)
        print(f"Eşleştirme kodu (15 dk geçerli, tek kullanımlık): {kod}\n"
              f"Telegram'da {_bot_adi() or 'botunuza'} şunu yazın: /start {kod}")
        return 0
    if komut == "durum":
        print(durum_ozeti(A.Durum()))
        return 0
    if komut == "kontrol":
        from .kontrol import ana as kontrol_ana
        return kontrol_ana(argv[1:])
    print(KULLANIM)
    return 0 if komut in ("yardim", "-h", "--help") else 2


KULLANIM = """kullanım: python3 -m yonlendirici <komut>

  kontrol    kurulumu denetler, her sorun için ne yapılacağını söyler (--cevrimdisi: Telegram'a sormaz)
  eslestir   Telegram hesabını eşleştirmek için 15 dakikalık kod üretir
  servis     systemd kullanıcı servis dosyasını yazar
  calistir   botu ön planda çalıştırır
  durum      eşleşme, asistan oturumu ve izlenen işlerin kısa özeti"""


def _bot_adi() -> str | None:
    """Eşleştirme iletisi için botun @kullanıcı adı; token ya da ağ yoksa None (sessizce)."""
    try:
        ben = Telegram(A.token_oku()).cagir("getMe", zaman_asimi=10) or {}
    except Exception:  # noqa: BLE001 — yalnız kolaylık; eşleştirme kodu yine basılır
        return None
    ad = ben.get("username") if isinstance(ben, dict) else None
    return f"@{ad}'a" if isinstance(ad, str) and re.fullmatch(r"\w{3,64}", ad) else None


def durum_ozeti(d: A.Durum) -> str:
    v = d.v
    tam = [k for k, b in (v.get("tam_yetki") or {}).items() if isinstance(b, (int, float)) and not isinstance(b, bool) and b > time.time()]
    return "\n".join([
        "Eşleşme: " + ("var" if v.get("chat_id") else "yok (python3 -m yonlendirici eslestir)"),
        "Asistan oturumu: " + (str(v.get("asistan_sid")) if v.get("asistan_sid") else "henüz açılmadı"),
        f"İzlenen iş: {len(v.get('isler') or {})}, beklenen yanıt: {len(v.get('izlenen') or {})}",
        f"Yanıt bekleyen düğme: {len(v.get('bekleyen') or {})}",
        f"Açık form: {sum(f.get('durum') != 'kapandi' for f in (v.get('formlar') or {}).values())}",
        f"Tam yetkili sohbet: {len(tam)}",
        f"Telegram konumu (offset): {v.get('offset')}",
    ])


if __name__ == "__main__":
    sys.exit(ana(sys.argv[1:]))
