"""guvenlik komut satırı. Varsayılan çıktı kısa özettir (~20 satır); --json tam veri verir.

Çıkış kodları: 0 tamam, 1 hata, 2 kapsam bekçisi reddi / kullanım hatası.
"""

import argparse
import json
import sys

from . import SURUM, ag, araclar, bellek_koprusu, bulgu, denetim, kapsam, kod, kosu, kum, rapor, web, yerel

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
    if bilgi.get("tur") == "denetim":
        r = denetim.rapor(denetim.Denetim(p))
        _yaz(args, r, _denetim_rapor_satirlari(r))
        return 0 if r["durum"] == "tamam" else 1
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
    if kosu.kosu_oku(p).get("tur") == "denetim":
        return _hata("denetim koşusu yeniden çalıştırılmaz; yeni denetim başlatın "
                     "(guvenlik denetim baslat <dizin>; önceki denetim otomatik okunur)")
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


# --- denetim ve kum -------------------------------------------------------------------------------------

def _denetim_rapor_satirlari(r: dict) -> list[str]:
    s = [f"denetim durumu: {r['durum']}" + (" (kısmi geçiş)" if r["kismi"] else ""),
         f"doğrulanmış: {r['dogrulanmis']}  doğrulama gereken: {r['dogrulama_gerekli']}",
         f"rapor: {r['rapor']}", f"ayrıntı: {r['ayrinti']}", f"doğrulama gereken: {r['dogrulama_gereken']}"]
    s += [f"eksik: {e}" for e in r["eksikler"][:10]]
    return s


def _durum_satirlari(o: dict) -> list[str]:
    b = ", ".join(f"{k} {v}" for k, v in o["birim"].items() if v) or "-"
    a = ", ".join(f"{k} {v}" for k, v in o["aday"].items()) or "-"
    s = [f"denetim: {o['ad']}  profil {o['profil']}  durum {o['durum']}", f"hedef: {o['hedef']}",
         f"birimler: {b}", f"adaylar: {a}", f"ajan: {o['ajan_sayisi']}" + (f" / bütçe {o['butce']}" if o["butce"] else ""),
         f"eleştirmen: {len(o['elestirmenler'])}", f"sonraki adım: {o['sonraki']}"]
    s += [f"eksik: {e}" for e in o["eksikler"][:8]]
    return s


def k_denetim(args):
    i = args.islem
    if i == "sema":
        print(denetim.SEMA)
        return 0
    if i == "baslat":
        dn = denetim.baslat(args.dizin, args.profil, args.yol, args.butce,
                            ["denetim", "baslat", args.dizin, "--profil", args.profil])
        o = denetim.durum_ozeti(dn)
        k = ayar_oku_json(dn.d / "kesif.json")
        s = [f"denetim başladı: {dn.d.name}", f"klasör: {dn.d}",
             f"diller: {', '.join(list(k['diller'])[:6]) or '-'}  dosya: {k['dosya_sayisi']}",
             f"yüzey ipuçları: {', '.join(k['yuzeyler']) or '-'}",
             f"önerilen alan ekleri: {', '.join(a['alan'] for a in k['alan_ekleri']) or '-'}",
             f"birimler: {sum(o['birim'].values())} ({', '.join(f'{x} {n}' for x, n in o['birim'].items() if n)})"]
        if dn.onceki:
            s.append(f"önceki denetim okundu: {dn.onceki.get('denetim')}")
        s += [f"sonraki: mimari.md'yi doldurun → guvenlik denetim birim/birim-ekle → ata → istem avci"]
        _yaz(args, {**o, "dizin": str(dn.d), "kesif": k}, s)
        return 0
    dn = denetim.ac(args.denetim)
    if i == "durum":
        o = denetim.durum_ozeti(dn)
        _yaz(args, o, _durum_satirlari(o))
        return 0
    if i == "birimler":
        liste = [u for u in dn.defter if not args.durum or u["durum"] == args.durum]
        s = [f"{u['kisa']} {u['durum']:<11} {bulgu.kisalt(u['alt_sistem'], 24):<24} "
             f"{bulgu.kisalt(u['saldiri_sinifi'], 40)}" + (f"  [{u['ajan']}]" if u.get("ajan") else "")
             for u in liste[:AZAMI_SATIR]]
        if len(liste) > AZAMI_SATIR:
            s.append(f"… {len(liste) - AZAMI_SATIR} birim daha (--json ya da kapsama.json)")
        _yaz(args, liste, s or ["birim yok"])
        return 0
    if i == "birim":
        u = denetim.birim_durum(dn, args.id, args.durum, args.neden)
        _yaz(args, u, [f"{u['kisa']}: {u['durum']}"])
        return 0
    if i == "birim-ekle":
        r = denetim.birimleri_ekle(dn, denetim.json_girdi(args.dosya))
        _yaz(args, r, [f"eklenen: {' '.join(r['eklenen']) or '-'}", f"zaten var: {' '.join(r['zaten_var']) or '-'}"])
        return 0
    if i == "ata":
        b = denetim.ata(dn, args.ajan, args.id, args.yeniden)
        _yaz(args, [u["kapsama_id"] for u in b], [f"{args.ajan} ← {' '.join(u['kisa'] for u in b)}",
                                                   f"istem: guvenlik denetim istem avci --ajan {args.ajan}"])
        return 0
    if i == "istem":
        if args.rol in ("dogrulayici", "son") and not args.parmak_izi:
            return _hata("parmak izi gerekli", 2)
        if args.rol == "avci":
            p = denetim.istem_avci(dn, args.ajan)
        elif args.rol == "dogrulayici":
            p = denetim.istem_dogrulayici(dn, args.parmak_izi, args.ajan)
        elif args.rol == "son":
            p = denetim.istem_son(dn, args.parmak_izi, args.ajan)
        else:
            p = denetim.istem_elestirmen(dn, args.ajan)
        _yaz(args, {"istem": str(p)}, [str(p), "alt ajana: bu dosyayı oku ve uygula; yalnız istenen JSON'u döndür"])
        return 0
    if i == "isle":
        r = denetim.isle(dn, denetim.json_girdi(args.dosya))
        _yaz(args, r, [f"işlendi: {r['ajan']}  birim {len(r['birimler'])}  aday {len(r['adaylar'])}  "
                       f"yeni birim {len(r['yeni_birimler'])}"] + [f"aday: {f}" for f in r["adaylar"][:10]])
        return 0
    if i == "karar":
        r = denetim.karar(dn, denetim.json_girdi(args.dosya))
        _yaz(args, r, [f"{r['parmak_izi']}: {r['karar']} → {r['durum']}"
                       + (" (esaslı değişiklik: başka taze son doğrulayıcı gerekli)" if r["esasli_bekleyen"] else "")])
        return 0
    if i == "elestirmen":
        r = denetim.elestirmen(dn, denetim.json_girdi(args.dosya))
        _yaz(args, r, [f"eleştirmen {r['ajan']}: {'temiz' if r['temiz'] else 'iş önerdi'}",
                       f"yeni birim: {' '.join(r['eklenen']) or '-'}", f"yeniden atanacak: {' '.join(r['yeniden']) or '-'}"])
        return 0
    if i == "dogrula":
        h = denetim.dogrula(dn)
        _yaz(args, {"hatalar": h}, [f"hata: {x}" for x in h[:AZAMI_SATIR]] or ["defter ve kayıtlar geçerli"])
        return 1 if h else 0
    if i == "rapor":
        r = denetim.rapor(dn)
        _yaz(args, r, _denetim_rapor_satirlari(r))
        return 0 if r["durum"] == "tamam" else 1
    return _hata(f"bilinmeyen işlem: {i}", 2)


def ayar_oku_json(p):
    from . import ayar
    return ayar.json_oku(p, {}) or {}


def k_kum(args):
    komut = list(args.komut or [])
    if komut and komut[0] == "--":
        komut = komut[1:]
    if args.denetim:
        dn = denetim.ac(args.denetim)
        kok, ajan = dn.d, args.ajan
        if not ajan:
            return _hata("--denetim ile --ajan gerekli", 2)
        hedef = args.hedef or str(dn.hedef)
    else:
        kok, ajan, hedef = kum.bagimsiz_kok(), args.ajan or "elle", args.hedef
    sinir = {"cpu_sn": args.cpu, "bellek_mb": args.bellek, "sure_sn": args.sure, "dosya_mb": args.dosya_boyutu,
             "surec": args.surec, "disk_mb": args.disk}
    r = kum.calistir(komut, kok, ajan, hedef, args.kopya, args.kanit, args.ro, args.ortam, sinir)
    s = [f"çıkış kodu: {r['cikis_kodu']}" + ("  (süre aşıldı, öldürüldü)" if r["zaman_asimi"] else "")
         + f"  süre {r['sure_sn']} sn", f"kayıt: {r['kayit']}"]
    s += [f"kanıt: {a}" for a in r["aktarilan"]] + [f"reddedilen kanıt: {x['yol']} — {x['neden']}" for x in r["reddedilen"]]
    if r["disk_asimi"]:
        s.append("disk sınırı aşıldı: çalışma dizini boşaltıldı")
    s += ["--- stdout (son satırlar) ---"] + r["stdout"].splitlines()[-8:]
    if r["stderr"].strip():
        s += ["--- stderr ---"] + r["stderr"].splitlines()[-4:]
    _yaz(args, r, s)
    return 0 if r["cikis_kodu"] == 0 else 1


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

    a = alt.add_parser("denetim", parents=[ortak], help="kaynak öncelikli ajan denetimi (rehber/denetim.md)")
    da = a.add_subparsers(dest="islem", required=True, metavar="islem")
    dk = argparse.ArgumentParser(add_help=False)
    dk.add_argument("--denetim", help="denetim koşusu adı (varsayılan: en son)")
    x = da.add_parser("baslat", parents=[ortak], help="keşif + kapsama defteri; önceki denetimi okur")
    x.add_argument("dizin")
    x.add_argument("--profil", choices=denetim.PROFILLER, default="standart")
    x.add_argument("--yol", action="append", help="yalnız bu depo göreli yol (yinelenebilir)")
    x.add_argument("--butce", type=int, help="toplam alt ajan sayısı üst sınırı")
    x = da.add_parser("sema", parents=[ortak], help="kayıt JSON sözleşmesi")
    for ad, yardim in (("durum", "sayımlar, eksikler, sonraki adım"), ("dogrula", "defter ve kayıt doğrulayıcısı"),
                       ("rapor", "rapor.md, bulgu-ayrinti.md, dogrulama-gereken.md")):
        da.add_parser(ad, parents=[ortak, dk], help=yardim)
    x = da.add_parser("birimler", parents=[ortak, dk], help="kapsama birimleri")
    x.add_argument("--durum", choices=denetim.BIRIM_DURUMLARI)
    x = da.add_parser("birim", parents=[ortak, dk], help="planlı birimi uygulanamaz|kapsam_disi|ertelendi yap")
    x.add_argument("id")
    x.add_argument("--durum", required=True, choices=("uygulanamaz", "kapsam_disi", "ertelendi"))
    x.add_argument("--neden", required=True)
    x = da.add_parser("birim-ekle", parents=[ortak, dk], help="JSON dizisinden birim ekle")
    x.add_argument("dosya")
    x = da.add_parser("ata", parents=[ortak, dk], help="birimleri bir avcı ajana ata")
    x.add_argument("id", nargs="+")
    x.add_argument("--ajan", required=True)
    x.add_argument("--yeniden", action="store_true", help="incelenen birimi taze ajana ver")
    x = da.add_parser("istem", parents=[ortak, dk], help="alt ajan istem dosyası kur")
    x.add_argument("rol", choices=("avci", "dogrulayici", "son", "elestirmen"))
    x.add_argument("parmak_izi", nargs="?")
    x.add_argument("--ajan", required=True)
    for ad, yardim in (("isle", "avcı sonucu JSON"), ("karar", "doğrulayıcı/son doğrulayıcı JSON"),
                       ("elestirmen", "eleştirmen JSON")):
        x = da.add_parser(ad, parents=[ortak, dk], help=yardim)
        x.add_argument("dosya", help="JSON dosyası ya da - (stdin)")
    a.set_defaults(f=k_denetim, denetim=None)

    a = alt.add_parser("kum", parents=[ortak], help="komutu bwrap kumunda çalıştır (ağ yok, sınırlı)")
    a.add_argument("--denetim", help="denetim koşusu (ajan dizinleri orada)")
    a.add_argument("--ajan", help="ajan kimliği (denetimde zorunlu)")
    a.add_argument("--hedef", help="salt okunur /hedef olarak bağlanacak dizin")
    a.add_argument("--kopya", action="store_true", help="hedefi /calisma/kopya'ya kopyala, orada çalış")
    a.add_argument("--kanit", action="append", default=[], help="çalışma dizinine göreli kanıt dosyası")
    a.add_argument("--ro", action="append", default=[], help="ek salt okunur dizin (/ek/N)")
    a.add_argument("--ortam", action="append", default=[], help="AD=DEGER (sır değil)")
    a.add_argument("--cpu", type=int, help="CPU saniyesi (60)")
    a.add_argument("--bellek", type=int, help="adres alanı MB (1024)")
    a.add_argument("--sure", type=int, help="duvar saati saniye (120)")
    a.add_argument("--dosya-boyutu", type=int, help="dosya başına MB (64)")
    a.add_argument("--surec", type=int, help="süreç sayısı (64)")
    a.add_argument("--disk", type=int, help="çalışma dizini MB (512)")
    a.add_argument("komut", nargs=argparse.REMAINDER, help="-- komut arg...")
    a.set_defaults(f=k_kum)
    return p


def ana(argv=None) -> int:
    p = _ayristirici()
    args = p.parse_args(argv)
    try:
        return args.f(args)
    except kapsam.KapsamHata as e:
        return _hata(f"kapsam bekçisi: {e}", 2)
    except denetim.DenetimHata as e:
        for h in e.hatalar[:30]:
            print(f"  - {h}", file=sys.stderr)
        if len(e.hatalar) > 30:
            print(f"  … {len(e.hatalar) - 30} hata daha", file=sys.stderr)
        return _hata(str(e))
    except kum.KumYok as e:
        return _hata(f"kum yok: {e}. Aday `dogrulama-gerekli` kalmalı (engel: işletim sistemi kumu yok)")
    except (araclar.AracHata, FileNotFoundError, ValueError) as e:
        return _hata(str(e))
    except KeyboardInterrupt:
        return _hata("kesildi", 130)
