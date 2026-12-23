"""Koşu klasörleri ve bulgu durum takibi.

Koşu: <veri>/kosular/<YYYYmmdd-HHMMSS>-<tur>-<hedef-kisa>/ içinde ham/, bulgular.json, rapor.md, kosu.json.
Durum: <veri>/durum.json, parmak izine göre (acik/duzeltildi/yanlis-pozitif/kabul, bellege yazıldı işareti).
"""

import re
import time
from pathlib import Path

from . import SURUM, ayar, bulgu, sinir


def _kisa(hedef: str) -> str:
    metin = re.sub(r"^[a-z]+://", "", str(hedef))
    metin = re.sub(r"[^A-Za-z0-9.-]+", "_", metin).strip("_.")
    return (metin[-40:] or "hedef").strip("_.") or "hedef"


class Kosu:
    def __init__(self, tur: str, hedef: str, komut: list[str], yineleme: list[str] | None = None):
        """`yineleme` verilirse döngü bekçisi aynı anahtarlı sonuçsuz koşuları sayar ve sınırda durdurur."""
        self.yineleme = yineleme
        if yineleme is not None:
            sinir.denetle(yineleme)
        self.tur, self.hedef, self.komut = tur, str(hedef), list(komut)
        self.bas = time.time()
        temel = f"{time.strftime('%Y%m%d-%H%M%S')}-{tur}-{_kisa(Path(hedef).name if tur in ('kod', 'denetim') else hedef)}"
        kok = ayar.dizin_hazirla(ayar.kosular_dizini())
        ad, n = temel, 2
        while (kok / ad).exists():
            ad, n = f"{temel}-{n}", n + 1
        self.ad = ad
        self.dizin = ayar.dizin_hazirla(kok / ad)
        self.ham = ayar.dizin_hazirla(self.dizin / "ham")
        self.adimlar: list[dict] = []
        self.ek: dict = {}

    def ham_yol(self, ad: str) -> Path:
        return self.ham / ad

    def goreli(self, yol: Path) -> str:
        try:
            return str(Path(yol).relative_to(self.dizin))
        except ValueError:
            return str(yol)

    def atla(self, adim: str, neden: str):
        self.adimlar.append({"ad": adim, "durum": "atlandi", "neden": neden})

    def tamam(self, adim: str, sure: float = 0.0, bulgu_sayisi: int = 0, not_: str = ""):
        d = {"ad": adim, "durum": "tamam", "sure": sure, "bulgu": bulgu_sayisi}
        if not_:
            d["not"] = not_
        self.adimlar.append(d)

    def hata(self, adim: str, neden: str):
        self.adimlar.append({"ad": adim, "durum": "hata", "neden": bulgu.kisalt(neden, 300)})

    def bitir(self, bulgular: list[dict]) -> dict:
        from . import rapor
        liste = bulgu.tekillestir(bulgular)
        yeniden_ac([pi for b in liste for pi in bulgu.tum_parmak_izleri(b)])
        durum_uygula(liste)
        ayar.json_yaz(self.dizin / "bulgular.json", liste)
        ozet = {c: 0 for c in bulgu.CIDDIYETLER}
        for b in liste:
            if b["durum"] == "acik":
                ozet[b["ciddiyet"]] += 1
        bilgi = {"ad": self.ad, "tur": self.tur, "hedef": self.hedef, "komut": self.komut, "surum": SURUM,
                 "baslangic": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(self.bas)),
                 "sure": round(time.time() - self.bas, 2), "adimlar": self.adimlar,
                 "atlananlar": [f"{a['ad']}: {a['neden']}" for a in self.adimlar if a["durum"] == "atlandi"],
                 "hatalar": [f"{a['ad']}: {a['neden']}" for a in self.adimlar if a["durum"] == "hata"],
                 "acik_ozet": ozet, "bulgu_sayisi": len(liste), "ek": self.ek}
        ayar.json_yaz(self.dizin / "kosu.json", bilgi)
        ayar.metin_yaz(self.dizin / "rapor.md", rapor.rapor_md(bilgi, liste))
        bilgi["dizin"] = str(self.dizin)
        if self.yineleme is not None:
            izler = [pi for b in liste for pi in bulgu.tum_parmak_izleri(b)]
            if self.tur == "ag-kesfet":  # ürünü bulgu değil envanterdir: tamamlandıysa sonuçsuz sayılmaz
                izler = [self.ad]
            sinir.kaydet(self.yineleme, izler,
                         bool(bilgi["hatalar"]) and not liste)
        return bilgi


# --- koşu listesi -----------------------------------------------------------------------------------------

def kosular() -> list[Path]:
    kok = ayar.kosular_dizini()
    if not kok.is_dir():
        return []
    return sorted((p for p in kok.iterdir() if (p / "kosu.json").is_file()), key=lambda p: p.name, reverse=True)


def kosu_bul(ad: str | None) -> Path | None:
    liste = kosular()
    if not ad:
        return liste[0] if liste else None
    for p in liste:
        if p.name == ad:
            return p
    adaylar = [p for p in liste if p.name.startswith(ad)]
    return adaylar[0] if adaylar else None


def kosu_oku(p: Path) -> dict:
    bilgi = ayar.json_oku(p / "kosu.json", {}) or {}
    bilgi["dizin"] = str(p)
    return bilgi


def bulgular_oku(p: Path) -> list[dict]:
    liste = ayar.json_oku(p / "bulgular.json", []) or []
    if any(b.get("tur") == "ag" and not b.get("cihaz") for b in liste):  # önceki sürümün koşusu
        taranan = _taranan(p)
        for b in liste:
            if not b.get("cihaz") and (c := taranan.get(b["konum"].rpartition(":")[0])):
                b["cihaz"] = c
    durum_uygula(liste)
    return liste


def bulgu_bul(bid: str) -> tuple[dict, Path] | tuple[None, None]:
    """Bulgu kimliğini (G-xxxxxxxx ya da parmak izi öneki) en yeni koşudan başlayarak arar."""
    anahtar = bid.strip()
    if anahtar.lower().startswith("g-"):
        anahtar = anahtar[2:]
    anahtar = anahtar.lower()
    for p in kosular():
        for b in bulgular_oku(p):
            if any(pi.startswith(anahtar) for pi in bulgu.tum_parmak_izleri(b)):
                return b, p
    return None, None


# --- durum takibi ---------------------------------------------------------------------------------------

def durum_oku() -> dict:
    veri = ayar.json_oku(ayar.durum_dosyasi(), None)
    if not isinstance(veri, dict) or not isinstance(veri.get("bulgular"), dict):
        return {"surum": 1, "bulgular": {}}
    return veri


def durum_yaz(veri: dict):
    ayar.json_yaz(ayar.durum_dosyasi(), veri, 0o600)


def _taranan(p: Path) -> dict[str, str]:
    """Ağ taramasında yanıt veren cihazlar: ip -> cihaz numarası."""
    return ((ayar.json_oku(p / "kosu.json", {}) or {}).get("ek") or {}).get("taranan") or {}


def _kayit_cihazi(pi: str, k: dict) -> str | None:
    """İşaretin verildiği cihaz. Önceki sürüm numara yazmıyordu: işaret anındaki son koşudan bulunur, yoksa None."""
    if k.get("cihaz"):
        return k["cihaz"]
    an = k.get("zaman") or k.get("bellege") or ""
    for p in kosular():
        if "-ag-tara-" not in p.name or an and kosu_oku(p).get("baslangic", "") > an:
            continue
        for b in ayar.json_oku(p / "bulgular.json", []) or []:
            if pi in bulgu.tum_parmak_izleri(b):
                return b.get("cihaz") or _taranan(p).get(b["konum"].rpartition(":")[0])
    return None


def _baska_cihazin(pi: str, k: dict, b: dict) -> bool:
    """Cihazı bilinemeyen işaret geçerli kalır: başka cihaza ait olduğunu gösteren bir şey yoktur."""
    return bool(b.get("cihaz")) and _kayit_cihazi(pi, k) not in (None, b["cihaz"])


def _kayit(veri: dict, b: dict) -> dict:
    """Bulgunun durum kaydı (yoksa açılır). Aynı IP'yi önce taşıyan cihazın kaydı silinir; notu yenisine geçmez."""
    k = veri["bulgular"].setdefault(b["parmak_izi"], {})
    if k and _baska_cihazin(b["parmak_izi"], k, b):
        k.clear()
    if b.get("cihaz"):
        k["cihaz"] = b["cihaz"]
    return k


def durum_uygula(liste: list[dict]):
    """durum.json'daki işaretleri bulgulara giydirir. IP başka cihaza geçtiyse eskisinin işareti uygulanmaz."""
    kayitlar = durum_oku()["bulgular"]
    for b in liste:
        for pi in bulgu.tum_parmak_izleri(b):
            k = kayitlar.get(pi)
            if k and k.get("durum") in bulgu.DURUMLAR and not _baska_cihazin(pi, k, b):
                b["durum"] = k["durum"]
                if k.get("not"):
                    b["durum_notu"] = k["not"]
                if k.get("bellege"):
                    b["bellege"] = k["bellege"]
                break


def isaretle(b: dict, durum: str, notu: str = "", kaynak: str = "elle") -> dict:
    if durum not in bulgu.DURUMLAR:
        raise ValueError(f"bilinmeyen durum: {durum} ({'|'.join(bulgu.DURUMLAR)})")
    veri = durum_oku()
    k = _kayit(veri, b)
    k.update({"id": b["id"], "durum": durum, "zaman": time.strftime("%Y-%m-%dT%H:%M:%S"), "kaynak": kaynak})
    if notu:
        k["not"] = notu
    durum_yaz(veri)
    return k


def yeniden_ac(parmak_izleri: list[str]):
    """Düzeltildi denip yeniden görülen bulguları açık yapar."""
    veri = durum_oku()
    degisti = False
    for pi in parmak_izleri:
        k = veri["bulgular"].get(pi)
        if k and k.get("durum") == "duzeltildi":
            k["durum"] = "acik"
            k["zaman"] = time.strftime("%Y-%m-%dT%H:%M:%S")
            if k.get("kaynak") == "yeniden":  # "görülmedi" notu artık yanlış; kullanıcının notu kalır
                k.pop("not", None)
            k["kaynak"] = "yeniden-goruldu"
            degisti = True
    if degisti:
        durum_yaz(veri)


def bellege_isaretle(b: dict, gorev: str):
    veri = durum_oku()
    k = _kayit(veri, b)
    k.setdefault("id", b["id"])
    k.setdefault("durum", b.get("durum", "acik"))
    k["bellege"] = time.strftime("%Y-%m-%dT%H:%M:%S")
    k["bellek_gorevi"] = bulgu.kisalt(gorev, 200)
    durum_yaz(veri)
