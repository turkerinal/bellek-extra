"""rapor.md üretimi ve kısa özet satırları."""

from . import bulgu

ETIKET = {"kritik": "KRİTİK", "yuksek": "YÜKSEK", "orta": "ORTA", "dusuk": "DÜŞÜK", "bilgi": "BİLGİ"}


def sayim(liste: list[dict], yalniz_acik: bool = True) -> dict:
    s = {c: 0 for c in bulgu.CIDDIYETLER}
    for b in liste:
        if not yalniz_acik or b.get("durum") == "acik":
            s[b["ciddiyet"]] = s.get(b["ciddiyet"], 0) + 1
    return s


def sayim_metni(s: dict) -> str:
    parca = [f"{s[c]} {c}" for c in reversed(bulgu.CIDDIYETLER) if s.get(c)]
    return ", ".join(parca) if parca else "açık bulgu yok"


def rapor_md(bilgi: dict, liste: list[dict]) -> str:
    s = sayim(liste)
    satir = [f"# Güvenlik raporu — {bilgi['tur']}", "",
             f"- Hedef: `{bilgi['hedef']}`", f"- Koşu: `{bilgi['ad']}`", f"- Başlangıç: {bilgi['baslangic']}",
             f"- Süre: {bilgi['sure']} sn", f"- Sürüm: guvenlik {bilgi['surum']}",
             f"- Açık bulgular: {sayim_metni(s)}", ""]
    satir += ["## Adımlar", "", "| Adım | Durum | Not |", "|---|---|---|"]
    for a in bilgi.get("adimlar", []):
        not_ = a.get("neden") or (f"{a.get('bulgu', 0)} bulgu, {a.get('sure', 0)} sn" if a["durum"] == "tamam" else "")
        satir.append(f"| {a['ad']} | {a['durum']} | {str(not_).replace('|', '/')} |")
    satir.append("")
    if bilgi.get("ek"):
        satir += ["## Ek bilgi", ""]
        for k, v in bilgi["ek"].items():
            satir.append(f"- {k}: `{v}`")
        satir.append("")
    satir += ["## Bulgular", ""]
    if not liste:
        satir.append("Bulgu yok.")
    for b in liste:
        satir += [f"### {b['id']} · {ETIKET.get(b['ciddiyet'], b['ciddiyet'])} · {b['baslik']}", "",
                  f"- Durum: {b['durum']}", f"- Araç: {', '.join(b.get('araclar') or [b['arac']])} ({b['tur']})",
                  f"- Konum: `{b['konum']}`"]
        if b.get("aciklama"):
            satir.append(f"- Açıklama: {b['aciklama']}")
        if b.get("kanit"):
            satir.append(f"- Kanıt: `{b['kanit'].replace('`', chr(39))}`")
        if b.get("oneri"):
            satir.append(f"- Öneri: {b['oneri']}")
        if b.get("kaynak"):
            satir.append(f"- Kaynak: {', '.join(b['kaynak'])}")
        if b.get("ham"):
            satir.append(f"- Ham çıktı: `{b['ham']}`")
        satir.append("")
    return "\n".join(satir) + "\n"


def kisa_ozet(bilgi: dict, liste: list[dict], en_cok: int = 8) -> list[str]:
    """Varsayılan CLI çıktısı: en çok ~20 satır."""
    s = sayim(liste)
    satir = [f"koşu: {bilgi['ad']}", f"açık bulgular: {sayim_metni(s)}"]
    tamam = [a["ad"] for a in bilgi.get("adimlar", []) if a["durum"] == "tamam"]
    atla = [f"{a['ad']} ({a['neden']})" for a in bilgi.get("adimlar", []) if a["durum"] == "atlandi"]
    hata = [f"{a['ad']} ({a['neden']})" for a in bilgi.get("adimlar", []) if a["durum"] == "hata"]
    if tamam:
        satir.append("çalışan: " + ", ".join(tamam))
    if atla:
        satir.append("atlandı: " + "; ".join(atla))
    if hata:
        satir.append("hata: " + "; ".join(hata))
    acik = [b for b in liste if b.get("durum") == "acik"]
    for b in acik[:en_cok]:
        satir.append(f"  {b['id']} {b['ciddiyet']:<6} {bulgu.kisalt(b['baslik'], 70)} — {bulgu.kisalt(b['konum'], 50)}")
    if len(acik) > en_cok:
        satir.append(f"  … {len(acik) - en_cok} bulgu daha: guvenlik bulgular --kosu {bilgi['ad']}")
    satir.append(f"rapor: {bilgi['dizin']}/rapor.md")
    return satir
