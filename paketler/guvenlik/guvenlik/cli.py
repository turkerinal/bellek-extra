"""guvenlik komut satırı. Varsayılan çıktı kısa özettir (~20 satır); --json tam veri verir.

Çıkış kodları: 0 tamam, 1 hata, 2 kapsam bekçisi reddi / kullanım hatası.
"""

import argparse
import json
import sys

from . import SURUM, ag, araclar, bellek_koprusu, bulgu, kapsam, kod, kosu, rapor, web, yerel

AZAMI_SATIR = 20


def _yaz(args, veri, satirlar):
    if getattr(args, "json", False):
        print(json.dumps(veri, ensure_ascii=False, indent=1, default=str))
    else:
        for s in satirlar[:AZAMI_SATIR + 2]:
            print(s)


def _hata(metin, kod_=1):
    print(f"hata: {metin}", file=sys.stderr)
    return kod_


# --- komutlar -------------------------------------------------------------------------------------------

def k_araclar(args):
    liste = araclar.durum()
    kur = araclar.kur_komutu(liste)
    var = [a["ad"] for a in liste if a["var"]]
    yok = [a["ad"] for a in liste if not a["var"]]
    satir = [f"var ({len(var)}): {', '.join(var) or '-'}", f"yok ({len(yok)}): {', '.join(yok) or '-'}",
             "yerleşik denetimler (başlık, çerez, CORS, TLS, sır deseni, TCP yoklama) her zaman çalışır."]
    if args.kur_komutu:
        if kur["komut"]:
            satir.append("resmi depodan kurmak için (kendiniz çalıştırın; bu araç sudo çağırmaz):")
            satir.append("  " + kur["komut"])
        if kur["resmi_depoda_yok"]:
            satir.append("resmi depoda yok (AUR önerilmez; atlanır): " + ", ".join(kur["resmi_depoda_yok"]))
        if not kur["komut"] and not kur["resmi_depoda_yok"]:
            satir.append("eksik araç yok.")
    _yaz(args, {"araclar": liste, "kur": kur}, satir)
    return 0


def k_kapsam(args):
    if args.islem == "liste":
        veri = kapsam.oku()
        satir = [f"{k['hedef']}  [{k['tur']}, üst seviye {k['seviye']}{', genel' if k.get('genel_beyan') else ''}]"
                 + (f"  — {k['not']}" if k.get("not") else "") for k in veri["hedefler"]] or [
            "kapsam boş. Örnek: guvenlik kapsam ekle 192.168.1.0/24 --seviye kesif"]
        _yaz(args, veri, satir)
        return 0
    if not args.hedef:
        return _hata("hedef gerekli", 2)
    if args.islem == "ekle":
        k = kapsam.ekle(args.hedef, args.seviye, args.not_ or "", genel=args.genel, onay=args.onay)
        _yaz(args, k, [f"eklendi: {k['hedef']} ({k['tur']}, üst seviye {k['seviye']})"])
        return 0
    if kapsam.sil(args.hedef):
        _yaz(args, {"silindi": args.hedef}, [f"silindi: {args.hedef}"])
        return 0
    return _hata(f"kapsamda yok: {args.hedef}")


def _kosu_ciktisi(args, bilgi):
    liste = kosu.bulgular_oku(kosu.kosu_bul(bilgi["ad"]))
    satir = rapor.kisa_ozet(bilgi, liste)
    if bilgi.get("hatalar"):
        satir.append(f"dikkat: {len(bilgi['hatalar'])} adım hata verdi; sonuç eksik olabilir (ayrıntı: --json)")
    _yaz(args, {**bilgi, "bulgular": liste}, satir)
    return 1 if bilgi.get("hatalar") else 0


def k_kod(args):
    return _kosu_ciktisi(args, kod.tara(args.dizin, args.hizli, ["kod", args.dizin] + (["--hizli"] if args.hizli else [])))


def k_web(args):
    argv = ["web", args.url, "--seviye", args.seviye] + (["--parametre", args.parametre] if args.parametre else [])
    return _kosu_ciktisi(args, web.tara(args.url, args.seviye, args.onay, args.parametre, argv))


def k_ag(args):
    if args.islem == "kesfet":
        argv = ["ag", "kesfet"] + (["--cidr", args.cidr] if args.cidr else [])
        bilgi = ag.kesfet(args.cidr, argv)
        liste = kosu.bulgular_oku(kosu.kosu_bul(bilgi["ad"]))
        env = ag.son_envanter() or {"cihazlar": []}
        satir = [f"koşu: {bilgi['ad']}", f"ağ: {env.get('cidr')}  cihaz: {len(env['cihazlar'])}"]
        for c in env["cihazlar"][:14]:
            satir.append(f"  {c['ip']:<16} {c.get('mac') or '-':<18} {bulgu.kisalt(c.get('uretici') or '', 24):<24} "
                         f"{c.get('ad') or ''}")
        if len(env["cihazlar"]) > 14:
            satir.append(f"  … {len(env['cihazlar']) - 14} cihaz daha (--json)")
        satir += [s for s in rapor.kisa_ozet(bilgi, liste, en_cok=3)[1:] if not s.startswith("çalışan")]
        _yaz(args, {**bilgi, "envanter": env, "bulgular": liste}, satir)
        return 0
    if args.islem == "tara":
        argv = ["ag", "tara"] + (["--host", args.host] if args.host else []) + (["--derin"] if args.derin else [])
        return _kosu_ciktisi(args, ag.tara(args.host, args.derin, argv))
    f = ag.fark()
    if not f["yeterli"]:
        _yaz(args, f, [f"fark için en az iki envanter gerekir (şu an {f['envanter_sayisi']}): guvenlik ag kesfet"])
        return 0
    satir = [f"{f['onceki']} → {f['son']}"]
    for ad, baslik in (("yeni_cihaz", "yeni cihaz"), ("kaybolan_cihaz", "kaybolan cihaz"),
                       ("yeni_port", "yeni port"), ("kapanan_port", "kapanan port")):
        satir.append(f"{baslik} ({len(f[ad])}): " + (", ".join(f[ad][:6]) or "-") +
                     (" …" if len(f[ad]) > 6 else ""))
    _yaz(args, f, satir)
    return 0


def k_yerel(args):
    return _kosu_ciktisi(args, yerel.tara(["yerel"]))


def k_kosular(args):
    liste = [kosu.kosu_oku(p) for p in kosu.kosular()[: args.son]]
    satir = [f"{k['ad']}  {rapor.sayim_metni(k.get('acik_ozet') or {})}" for k in liste] or ["koşu yok"]
    _yaz(args, liste, satir)
    return 0


def k_bulgular(args):
    p = kosu.kosu_bul(args.kosu)
    if p is None:
        return _hata("koşu bulunamadı")
    liste = kosu.bulgular_oku(p)
    if args.ciddiyet:
        sira, arti = bulgu.esik_coz(args.ciddiyet)
        liste = [b for b in liste if (bulgu.ciddiyet_sira(b["ciddiyet"]) >= sira if arti
                                      else bulgu.ciddiyet_sira(b["ciddiyet"]) == sira)]
    if args.durum != "hepsi":
        liste = [b for b in liste if b["durum"] == args.durum]
    satir = [f"koşu: {p.name}  ({len(liste)} bulgu)"]
    for b in liste[:AZAMI_SATIR - 2]:
        satir.append(f"  {b['id']} {b['ciddiyet']:<6} {b['durum']:<14} {bulgu.kisalt(b['baslik'], 60)} — "
                     f"{bulgu.kisalt(b['konum'], 40)}")
    if len(liste) > AZAMI_SATIR - 2:
        satir.append(f"  … {len(liste) - (AZAMI_SATIR - 2)} bulgu daha (--json)")
    _yaz(args, liste, satir)
    return 0


def k_goster(args):
    b, p = kosu.bulgu_bul(args.id)
    if b is None:
        return _hata(f"bulgu bulunamadı: {args.id}")
    satir = [f"{b['id']} [{b['ciddiyet']}] {b['baslik']}", f"durum: {b['durum']}  araç: "
             f"{', '.join(b.get('araclar') or [b['arac']])}  tür: {b['tur']}", f"konum: {b['konum']}"]
    for alan, ad in (("aciklama", "açıklama"), ("kanit", "kanıt"), ("oneri", "öneri")):
        if b.get(alan):
            satir.append(f"{ad}: {bulgu.kisalt(b[alan], 300)}")
    if b.get("kaynak"):
        satir.append("kaynak: " + ", ".join(b["kaynak"][:5]))
    satir.append(f"koşu: {p.name}")
    if b.get("ham"):
        satir.append(f"ham kanıt: {p / b['ham']}")
    else:
        satir.append(f"kayıt: {p / 'bulgular.json'}")
    _yaz(args, {**b, "kosu": p.name, "ham_yol": str(p / b["ham"]) if b.get("ham") else None}, satir)
    return 0


def k_isaretle(args):
    b, _ = kosu.bulgu_bul(args.id)
    if b is None:
        return _hata(f"bulgu bulunamadı: {args.id}")
    k = kosu.isaretle(b, args.durum, args.not_ or "")
    _yaz(args, k, [f"{b['id']}: {args.durum}"])
    return 0


def k_rapor(args):
    p = kosu.kosu_bul(args.kosu)
    if p is None:
        return _hata("koşu bulunamadı")
    bilgi = kosu.kosu_oku(p)
    liste = kosu.bulgular_oku(p)
    # durum değişmiş olabilir: raporu güncel durumla yeniden yaz
    from . import ayar
    ayar.metin_yaz(p / "rapor.md", rapor.rapor_md(bilgi, liste))
    _yaz(args, {**bilgi, "rapor": str(p / "rapor.md")}, rapor.kisa_ozet(bilgi, liste))
    return 0


def k_duzelt(args):
    o = bellek_koprusu.duzeltme_ozeti(args.id, args.devret, args.ajan)
    satir = [f"Düzeltme özeti — {o['id']} [{o['ciddiyet']}, {o['tur']}] {o['baslik']}"]
    if o["satir"]:
        satir.append(f"dosya: {o['dosya']}  satır: {o['satir']}" + (f"  (kök: {o['hedef']})" if o["hedef"] else ""))
    else:
        satir.append(f"konum: {o['konum']}")
    for alan, ad in (("aciklama", "açıklama"), ("kanit", "kanıt (maskeli)"), ("oneri", "öneri")):
        if o.get(alan):
            satir.append(f"{ad}: {bulgu.kisalt(o[alan], 300)}")
    if o["kaynak"]:
        satir.append("kaynak: " + ", ".join(o["kaynak"][:4]))
    satir.append("doğrulama: " + " → ".join(o["dogrulama"]))
    if o.get("devret_komutu"):
        satir += ["devret önerisi (kullanıcı onayıyla çalıştırın):", "  " + o["devret_komutu"]]
    _yaz(args, o, satir)
    return 0


def k_bellege(args):
    s = bellek_koprusu.bellege_yaz(args.kosu, args.esik, args.kuru)
    satir = [f"koşu: {s['kosu']}  eşik: {s['esik']}+"]
    if s["kuru"]:
        satir.append(f"yazılacak ({len(s['yazilacak'])}): {' '.join(s['yazilacak'][:12]) or '-'}")
    else:
        satir.append(f"görev yazıldı ({len(s['yazilan'])}): {' '.join(s['yazilan'][:12]) or '-'}")
    if s["zaten_yazilmis"]:
        satir.append(f"zaten yazılmış: {len(s['zaten_yazilmis'])}")
    satir += [f"hata: {h}" for h in s["hatalar"][:5]]
    _yaz(args, s, satir)
    return 1 if s["hatalar"] else 0


def _adim_calisti(bilgi: dict, arac: str) -> bool:
    tamam = {a["ad"] for a in bilgi.get("adimlar", []) if a["durum"] == "tamam"}
    if arac == "yerlesik":
        return any(a.startswith("yerlesik") or a in ("ss", "guvenlik-duvari") for a in tamam)
    if arac == "nmap":
        return "nmap" in tamam or "yerlesik-port" in tamam
    return arac in tamam


def calistir_komut(komut: list[str], onay: bool = False) -> dict:
    """kosu.json'daki komutu yeniden çalıştırır; yeni koşu bilgisini döner."""
    p = _ayristirici()
    a = p.parse_args(komut + (["--onay"] if onay and komut and komut[0] == "web" else []))
    if a.komut == "kod":
        return kod.tara(a.dizin, a.hizli, komut)
    if a.komut == "web":
        return web.tara(a.url, a.seviye, a.onay, a.parametre, komut)
    if a.komut == "yerel":
        return yerel.tara(komut)
    if a.komut == "ag" and a.islem == "kesfet":
        return ag.kesfet(a.cidr, komut)
    if a.komut == "ag" and a.islem == "tara":
        return ag.tara(a.host, a.derin, komut)
    raise ValueError(f"yeniden çalıştırılamaz: {' '.join(komut)}")


def k_yeniden(args):
    p = kosu.kosu_bul(args.kosu)
    if p is None:
        return _hata("koşu bulunamadı")
    eski = kosu.bulgular_oku(p)
    bilgi = calistir_komut(kosu.kosu_oku(p).get("komut") or [], args.onay)
    yeni_dizin = kosu.kosu_bul(bilgi["ad"])
    yeni = kosu.bulgular_oku(yeni_dizin)
    gorulen = {pi for b in yeni for pi in bulgu.tum_parmak_izleri(b)}
    duzelen, karsilastirilamayan = [], []
    for b in eski:
        if b["durum"] != "acik" or any(pi in gorulen for pi in bulgu.tum_parmak_izleri(b)):
            continue
        if not _adim_calisti(bilgi, b["arac"]):
            karsilastirilamayan.append(b["id"])
            continue
        kosu.isaretle(b, "duzeltildi", f"yeniden taramada görülmedi ({bilgi['ad']})", kaynak="yeniden")
        duzelen.append(b["id"])
    satir = rapor.kisa_ozet(bilgi, kosu.bulgular_oku(yeni_dizin), en_cok=5)
    satir.insert(1, f"düzelen: {len(duzelen)}" + (f" ({', '.join(duzelen[:6])})" if duzelen else ""))
    if karsilastirilamayan:
        satir.insert(2, f"karşılaştırılamadı (araç bu kez çalışmadı): {', '.join(karsilastirilamayan[:6])}")
    _yaz(args, {**bilgi, "duzelen": duzelen, "karsilastirilamayan": karsilastirilamayan}, satir)
    return 0


# --- ayrıştırıcı ----------------------------------------------------------------------------------------

def _ayristirici():
    ortak = argparse.ArgumentParser(add_help=False)
    ortak.add_argument("--json", action="store_true", default=argparse.SUPPRESS, help="tam çıktıyı JSON olarak ver")
    p = argparse.ArgumentParser(prog="guvenlik", parents=[ortak],
                                description="Kapsam bekçili güvenlik taraması (kendi uygulamalarınız ve ev ağınız).")
    p.add_argument("--surum", action="version", version=f"guvenlik {SURUM}")
    alt = p.add_subparsers(dest="komut", required=True, metavar="komut")

    a = alt.add_parser("araclar", parents=[ortak], help="hangi araç var/yok")
    a.add_argument("--kur-komutu", action="store_true", help="eksikler için resmi pacman komutunu yazdır")
    a.set_defaults(f=k_araclar)

    a = alt.add_parser("kapsam", parents=[ortak], help="kapsam listesi: liste|ekle|sil")
    a.add_argument("islem", choices=("liste", "ekle", "sil"))
    a.add_argument("hedef", nargs="?", help="dizin, URL, host, IP ya da CIDR")
    a.add_argument("--seviye", choices=kapsam.SEVIYELER, help="izinli üst seviye")
    a.add_argument("--not", dest="not_")
    a.add_argument("--genel", action="store_true", help="genel hedef: size ait olduğunu beyan edersiniz")
    a.add_argument("--onay", action="store_true", help="ağ hedefine aktif seviye izni için")
    a.set_defaults(f=k_kapsam)

    a = alt.add_parser("kod", parents=[ortak], help="kod dizini taraması")
    a.add_argument("dizin")
    a.add_argument("--hizli", action="store_true", help="trivy, semgrep ve syft'i atla")
    a.set_defaults(f=k_kod)

    a = alt.add_parser("web", parents=[ortak], help="web uygulaması taraması")
    a.add_argument("url")
    a.add_argument("--seviye", choices=kapsam.SEVIYELER, default="pasif")
    a.add_argument("--onay", action="store_true", help="aktif seviye için her çalıştırmada gerekir")
    a.add_argument("--parametre", help="sqlmap'in deneyeceği tek parametre (aktif)")
    a.set_defaults(f=k_web)

    a = alt.add_parser("ag", parents=[ortak], help="ev ağı: kesfet|tara|fark")
    a.add_argument("islem", choices=("kesfet", "tara", "fark"))
    a.add_argument("--cidr")
    a.add_argument("--host")
    a.add_argument("--derin", action="store_true", help="bütün portlar (-p-)")
    a.set_defaults(f=k_ag)

    a = alt.add_parser("yerel", parents=[ortak], help="yerel makine denetimi")
    a.set_defaults(f=k_yerel)

    a = alt.add_parser("kosular", parents=[ortak], help="geçmiş koşular")
    a.add_argument("--son", type=int, default=10)
    a.set_defaults(f=k_kosular)

    a = alt.add_parser("bulgular", parents=[ortak], help="bir koşunun bulguları")
    a.add_argument("--kosu")
    a.add_argument("--ciddiyet", help="ör. orta+ (en az orta) ya da yuksek")
    a.add_argument("--durum", choices=(*bulgu.DURUMLAR, "hepsi"), default="acik")
    a.set_defaults(f=k_bulgular)

    a = alt.add_parser("goster", parents=[ortak], help="tek bulgu")
    a.add_argument("id")
    a.set_defaults(f=k_goster)

    a = alt.add_parser("isaretle", parents=[ortak], help="bulgu durumunu değiştir")
    a.add_argument("id")
    a.add_argument("durum", choices=bulgu.DURUMLAR)
    a.add_argument("--not", dest="not_")
    a.set_defaults(f=k_isaretle)

    a = alt.add_parser("rapor", parents=[ortak], help="rapor.md yolu ve kısa özet")
    a.add_argument("--kosu")
    a.set_defaults(f=k_rapor)

    a = alt.add_parser("duzelt", parents=[ortak], help="kodlama ajanı için düzeltme özeti")
    a.add_argument("id")
    a.add_argument("--devret", action="store_true", help="bellek devret önerisi de yazdır")
    a.add_argument("--ajan", choices=("opencode", "claude", "agy"), default="opencode")
    a.set_defaults(f=k_duzelt)

    a = alt.add_parser("bellege", parents=[ortak], help="eşik üstü açık bulguları bellek görevi yap")
    a.add_argument("--kosu")
    a.add_argument("--esik", choices=bulgu.CIDDIYETLER, default="yuksek")
    a.add_argument("--kuru", action="store_true", help="yazmadan göster")
    a.set_defaults(f=k_bellege)

    a = alt.add_parser("yeniden", parents=[ortak], help="koşuyu tekrarla, düzelenleri işaretle")
    a.add_argument("kosu")
    a.add_argument("--onay", action="store_true", help="aktif seviyeli web koşusu için")
    a.set_defaults(f=k_yeniden)
    return p


def ana(argv=None) -> int:
    p = _ayristirici()
    args = p.parse_args(argv)
    try:
        return args.f(args)
    except kapsam.KapsamHata as e:
        return _hata(f"kapsam bekçisi: {e}", 2)
    except (araclar.AracHata, FileNotFoundError, ValueError) as e:
        return _hata(str(e))
    except KeyboardInterrupt:
        return _hata("kesildi", 130)
