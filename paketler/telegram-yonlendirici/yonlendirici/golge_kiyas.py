"""Gölge STT kıyas raporu (yalnız stdlib): golge.jsonl'dan whisper ↔ ufakzeka-kulak ölçüleri.

Kullanım:
    python3 -m yonlendirici.golge_kiyas [--gunluk YOL] [--rapor YOL.md] [--en-az 10]

Whisper çıktısı referans sayılır (insan referansı yok), bu yüzden WER "yaklaşık"tır: iki modelin ne kadar
ayrıştığını ölçer, mutlak doğruluğu değil. Normalleştirme: Türkçe küçük harf, noktalama silinir, rakamlar Türkçe
sözcüğe çevrilir ("14.30'da" → "on dört otuzda", "%7" → "yüzde yedi", "42,50" → "kırk iki virgül elli").
Sözcük bölünmesi farklarına dayanıklı olsun diye boşluksuz karakter hata oranı (CER) da verilir.
Stdout: tek JSON özeti. --rapor verilirse Markdown rapor yazılır (0600; kullanıcı metninden yalnız kısa örnekler).
"""

from __future__ import annotations

import argparse
import json
import os
import re
import statistics
import sys
from pathlib import Path

VARSAYILAN_GUNLUK = "~/.local/state/telegram-yonlendirici/golge.jsonl"
EN_AZ_MESAJ = 10

_BIRLER = ["", "bir", "iki", "üç", "dört", "beş", "altı", "yedi", "sekiz", "dokuz"]
_ONLAR = ["", "on", "yirmi", "otuz", "kırk", "elli", "altmış", "yetmiş", "seksen", "doksan"]
_BUYUK = [(10**9, "milyar"), (10**6, "milyon"), (1000, "bin")]


def sayi_yaziya(n: int) -> str:
    """Negatif olmayan tamsayıyı Türkçe sözcüklere çevirir (1000 → "bin", 1100 → "bin yüz")."""
    if n == 0:
        return "sıfır"
    parca = []
    for deger, ad in _BUYUK:
        if n >= deger:
            k, n = divmod(n, deger)
            if not (deger == 1000 and k == 1):
                parca.append(sayi_yaziya(k))
            parca.append(ad)
    if n >= 100:
        y, n = divmod(n, 100)
        if y > 1:
            parca.append(_BIRLER[y])
        parca.append("yüz")
    if n >= 10:
        parca.append(_ONLAR[n // 10])
        n %= 10
    if n:
        parca.append(_BIRLER[n])
    return " ".join(parca)


_SAYI_RE = re.compile(r"(%\s*)?(\d+(?:[.,]\d+)*)(?:['’](\w+))?")


def _sayi_cevir(m: re.Match) -> str:
    yuzde, govde, ek = m.group(1), m.group(2), m.group(3) or ""
    if re.fullmatch(r"\d{1,3}(?:\.\d{3})+", govde):  # 1.000.000 binlik ayraç
        sozcuk = sayi_yaziya(int(govde.replace(".", "")))
    else:
        parcalar = re.split(r"([.,])", govde)
        sozler = []
        for p in parcalar:
            if p == ",":
                sozler.append("virgül")
            elif p == ".":
                continue  # saat 14.30 → "on dört otuz"
            elif p:
                sozler.append(sayi_yaziya(int(p)))
        sozcuk = " ".join(sozler)
    if yuzde:
        sozcuk = "yüzde " + sozcuk
    return f" {sozcuk}{ek} "


def normallestir(metin: str | None) -> list[str]:
    """Kıyas için sözcük listesi: Türkçe küçük harf, rakam → sözcük, noktalama ve kesme işareti silinir."""
    s = (metin or "").replace("I", "ı").replace("İ", "i").lower()
    s = _SAYI_RE.sub(_sayi_cevir, s)
    s = re.sub(r"['’`]", "", s)
    s = re.sub(r"[^\w\s]", " ", s)
    return s.split()


def hizala(ref: list, hip: list) -> tuple[int, list[tuple[str, int, int]]]:
    """Levenshtein hizalaması: (düzenleme sayısı, [(işlem, ref_i, hip_j)]); işlem: =, S, D (ref'te var), I."""
    n, m = len(ref), len(hip)
    d = [[0] * (m + 1) for _ in range(n + 1)]
    for i in range(n + 1):
        d[i][0] = i
    for j in range(m + 1):
        d[0][j] = j
    for i in range(1, n + 1):
        for j in range(1, m + 1):
            d[i][j] = min(d[i - 1][j] + 1, d[i][j - 1] + 1, d[i - 1][j - 1] + (ref[i - 1] != hip[j - 1]))
    yol, i, j = [], n, m
    while i or j:
        if i and j and d[i][j] == d[i - 1][j - 1] + (ref[i - 1] != hip[j - 1]):
            yol.append(("=" if ref[i - 1] == hip[j - 1] else "S", i - 1, j - 1))
            i, j = i - 1, j - 1
        elif i and d[i][j] == d[i - 1][j] + 1:
            yol.append(("D", i - 1, j))
            i -= 1
        else:
            yol.append(("I", i, j - 1))
            j -= 1
    return d[n][m], yol[::-1]


def kacirilanlar(ref: list[str], yol: list[tuple[str, int, int]], en_az: int = 2) -> list[str]:
    """Whisper'da olup gölgede hiç karşılığı olmayan (ardışık D) en az `en_az` sözcüklük öbekler."""
    obekler, simdiki = [], []
    for islem, i, _ in yol:
        if islem == "D":
            simdiki.append(ref[i])
        else:
            if len(simdiki) >= en_az:
                obekler.append(" ".join(simdiki))
            simdiki = []
    if len(simdiki) >= en_az:
        obekler.append(" ".join(simdiki))
    return obekler


def _p95(x: list[float]) -> float | None:
    if not x:
        return None
    s = sorted(x)
    return s[max(0, -(-95 * len(s) // 100) - 1)]  # en yakın sıra yöntemi


def _ozet(x: list[float]) -> dict:
    return {"n": len(x), "medyan": round(statistics.median(x), 3) if x else None,
            "p95": None if not x else round(_p95(x), 3), "en_cok": round(max(x), 3) if x else None}


def kayitlari_oku(yol: str | Path) -> tuple[list[dict], int]:
    p = Path(os.path.expanduser(str(yol)))
    if not p.is_file():
        return [], 0
    kayitlar, bozuk = [], 0
    for satir in p.read_text(encoding="utf-8").splitlines():
        if not satir.strip():
            continue
        try:
            k = json.loads(satir)
        except ValueError:
            bozuk += 1
            continue
        if isinstance(k, dict):
            kayitlar.append(k)
        else:
            bozuk += 1
    return kayitlar, bozuk


def kiyasla(kayitlar: list[dict], en_az: int = EN_AZ_MESAJ) -> dict:
    n = len(kayitlar)
    golge_hata = [k for k in kayitlar if k.get("hata")]
    zaman_asimi = [k for k in golge_hata if "zaman aşımı" in str(k.get("hata"))]
    whisper_hata = [k for k in kayitlar if k.get("whisper_hata")]
    ciftler = [k for k in kayitlar if not k.get("hata") and not k.get("whisper_hata")
               and isinstance(k.get("whisper_metin"), str) and isinstance(k.get("golge_metin"), str)]
    top_duz = top_ref = top_kduz = top_kref = 0
    mesaj_wer, kacan = [], []
    for k in ciftler:
        ref, hip = normallestir(k["whisper_metin"]), normallestir(k["golge_metin"])
        duz, yol = hizala(ref, hip)
        top_duz += duz
        top_ref += len(ref)
        if ref:
            mesaj_wer.append(duz / len(ref))
        rk, hk = list("".join(ref)), list("".join(hip))
        kd, _ = hizala(rk, hk) if len(rk) * len(hk) <= 4_000_000 else (abs(len(rk) - len(hk)), [])
        top_kduz += kd
        top_kref += len(rk)
        for o in kacirilanlar(ref, yol):
            kacan.append({"zaman": k.get("zaman"), "obek": o})

    def _say(alan):
        return [float(k[alan]) for k in kayitlar if isinstance(k.get(alan), (int, float))
                and not isinstance(k.get(alan), bool)]

    ses = _say("ses_sn")
    return {
        "mesaj": n,
        "kiyaslanan": len(ciftler),
        "yeterli_veri": n >= en_az,
        "en_az_mesaj": en_az,
        "ilk": kayitlar[0].get("zaman") if kayitlar else None,
        "son": kayitlar[-1].get("zaman") if kayitlar else None,
        "toplam_ses_sn": round(sum(ses), 1),
        "ses_sn": _ozet(ses),
        "wer_yaklasik": round(top_duz / top_ref, 4) if top_ref else None,
        "wer_mesaj_medyan": round(statistics.median(mesaj_wer), 4) if mesaj_wer else None,
        "cer_yaklasik": round(top_kduz / top_kref, 4) if top_kref else None,
        "whisper_sn": _ozet(_say("whisper_sn")),
        "golge_sn": _ozet(_say("golge_sn")),
        "golge_tepe_rss_mb": _ozet(_say("golge_tepe_rss_mb")),
        "golge_hata_orani": round(len(golge_hata) / n, 4) if n else None,
        "zaman_asimi_orani": round(len(zaman_asimi) / n, 4) if n else None,
        "whisper_hata_orani": round(len(whisper_hata) / n, 4) if n else None,
        "golge_hatalari": sorted({str(k.get("hata"))[:120] for k in golge_hata}),
        "kacirilan_ifade_sayisi": len(kacan),
        "kacirilan_ifadeler": kacan[:15],
    }


def _yuzde(x) -> str:
    return "—" if x is None else f"%{x * 100:.1f}".replace(".", ",")


def _sn(o: dict) -> str:
    if not o.get("n"):
        return "—"
    return f"medyan {o['medyan']} · p95 {o['p95']} · en çok {o['en_cok']}"


def rapor_md(ozet: dict, bozuk: int = 0) -> str:
    s = [f"# Gölge STT kıyası: whisper-large-v3-turbo ↔ ufakzeka-kulak", "",
         f"Dönem: {ozet['ilk'] or '—'} → {ozet['son'] or '—'} · mesaj: {ozet['mesaj']} "
         f"(kıyaslanan {ozet['kiyaslanan']}) · toplam ses: {ozet['toplam_ses_sn']} sn", ""]
    if not ozet["yeterli_veri"]:
        s += [f"**EKSİK VERİ:** {ozet['mesaj']} sesli mesaj var, en az {ozet['en_az_mesaj']} gerekir. "
              "Karar önerilmez; gölge kip sürmeli.", ""]
    s += ["| Ölçü | Değer |", "|---|---|",
          f"| Yaklaşık WER (whisper referans, sayılar normalleştirilmiş) | {_yuzde(ozet['wer_yaklasik'])} |",
          f"| Mesaj başına WER medyanı | {_yuzde(ozet['wer_mesaj_medyan'])} |",
          f"| Yaklaşık CER (boşluksuz) | {_yuzde(ozet['cer_yaklasik'])} |",
          f"| Whisper süresi (sn) | {_sn(ozet['whisper_sn'])} |",
          f"| Gölge süresi (sn) | {_sn(ozet['golge_sn'])} |",
          f"| Gölge tepe RSS (MB) | {_sn(ozet['golge_tepe_rss_mb'])} |",
          f"| Ses süresi (sn) | {_sn(ozet['ses_sn'])} |",
          f"| Gölge hata oranı | {_yuzde(ozet['golge_hata_orani'])} |",
          f"| Gölge zaman aşımı oranı | {_yuzde(ozet['zaman_asimi_orani'])} |",
          f"| Whisper hata oranı | {_yuzde(ozet['whisper_hata_orani'])} |",
          f"| Kaçırılan ifade (≥2 sözcük, gölgede karşılığı yok) | {ozet['kacirilan_ifade_sayisi']} |", ""]
    if bozuk:
        s += [f"Okunamayan satır: {bozuk}", ""]
    if ozet["golge_hatalari"]:
        s += ["Gölge hata türleri:", *[f"- {h}" for h in ozet["golge_hatalari"]], ""]
    if ozet["kacirilan_ifadeler"]:
        s += ["Kaçırılan ifade örnekleri (whisper'da var, gölgede yok):",
              *[f"- {k['zaman']}: \"{k['obek']}\"" for k in ozet["kacirilan_ifadeler"]], ""]
    s += ["Not: insan referansı yok; WER iki modelin ayrışmasıdır, whisper'ın hataları gölgeye yazılır.", ""]
    return "\n".join(s)


def ana(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="golge.jsonl'dan whisper ↔ ufakzeka-kulak kıyası")
    ap.add_argument("--gunluk", default=VARSAYILAN_GUNLUK)
    ap.add_argument("--rapor", help="Markdown rapor yolu (verilmezse yalnız JSON özet)")
    ap.add_argument("--en-az", type=int, default=EN_AZ_MESAJ)
    a = ap.parse_args(argv)
    kayitlar, bozuk = kayitlari_oku(a.gunluk)
    ozet = kiyasla(kayitlar, en_az=a.en_az)
    ozet["okunamayan_satir"] = bozuk
    if a.rapor:
        p = Path(os.path.expanduser(a.rapor))
        p.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(rapor_md(ozet, bozuk))
        ozet["rapor"] = str(p)
    print(json.dumps(ozet, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(ana())
