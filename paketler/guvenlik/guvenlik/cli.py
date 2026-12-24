"""guvenlik komut satırı. Varsayılan çıktı kısa özettir (~20 satır); --json tam veri verir.

Çıkış kodları: 0 tamam, 1 hata, 2 izin reddi, bekleyen onay, döngü sınırı ya da kullanım hatası.
"""

import argparse
import json
import os
import signal
import sys
import threading
from pathlib import Path

from . import (SURUM, ag, araclar, bellek_koprusu, bulgu, cihaz, denetim, deney, ev, gurultu, ikili, izin, kanit,
               kanit_toplama, kapsam, karsilastir, katalog, kod, komut as komut_mod, kosu, kum, kurulum, onar, onay,
               operasyon, rapor, saldiri_parola, sinir, temiz, usb, varlik, veri, web, yeniden_test, yerel, yetki)

AZAMI_SATIR = 20


def _yaz(args, veri, satirlar):
    if getattr(args, "json", False):
        print(json.dumps(veri, ensure_ascii=False, indent=1, default=str))
    else:
        for s in satirlar[:AZAMI_SATIR + 2]:
            # Satırlarda cihaz adı, sayfa başlığı gibi dışarıdan gelen metin olabilir.
            print(" " * (len(s) - len(s.lstrip(" "))) + temiz.metin(s, 4000))


def _hata(metin, kod_=1):
    print(f"hata: {metin}", file=sys.stderr)
    return kod_


# --- komutlar -------------------------------------------------------------------------------------------

def k_araclar(args):
    liste = araclar.durum()
    kur = araclar.kur_komutu(liste)
    satir = []
    for ad, var in (("var", True), ("yok", False)):
        adlar = [a["ad"] for a in liste if a["var"] == var]
        satir.append(f"{ad} ({len(adlar)}): {', '.join(adlar) or '-'}")
    satir.append("hiçbiri zorunlu değil; yerleşik denetimler (başlık, çerez, CORS, TLS, sır deseni, TCP yoklama) her "
                 "zaman çalışır.")
    if args.kur_komutu:
        if kur["gruplar"]:
            satir.append("yalnız işinize yarayanı kurun (komutu kendiniz çalıştırın; bu araç sudo çağırmaz):")
        else:
            satir.append("eksik araç yok.")
        for g in kur["gruplar"]:
            satir.append(f"  {g['ad']}, yaklaşık {g['mb']} MB: {g['komut']}")
    _yaz(args, {"araclar": liste, "kur": kur}, satir)
    return 0


def _seviye_metni(k):
    return "kesif (0.2'nin aktif kaydı; aktif izin artık `yetki ver` ile)" if k.get("seviye") == "aktif" else k.get(
        "seviye", "pasif")


def k_kapsam(args):
    if args.islem == "liste":
        veri = kapsam.oku()
        satir = [f"{k['hedef']}  [{k['tur']}, üst seviye {_seviye_metni(k)}{', genel' if k.get('genel_beyan') else ''}]"
                 + (f"  — {k['not']}" if k.get("not") else "") for k in veri["hedefler"]] or [
            "kapsam boş. Örnek: guvenlik kapsam ekle 192.168.1.0/24 --seviye kesif"]
        _yaz(args, veri, satir)
        return 0
    if not args.hedef:
        return _hata("hedef gerekli", 2)
    if args.islem == "ekle":
        k = kapsam.hazirla(args.hedef, args.seviye, args.not_ or "", genel=args.genel)
        if kapsam.onay_gerekir(k):
            onay.iste(*kapsam.onay_metni(k))
        kapsam.ekle(k)
        _yaz(args, k, [f"eklendi: {k['hedef']} ({k['tur']}, üst seviye {k['seviye']})"])
        return 0
    if kapsam.sil(args.hedef):
        _yaz(args, {"silindi": args.hedef}, [f"silindi: {args.hedef}"])
        return 0
    return _hata(f"kapsamda yok: {args.hedef}")


def _cihaz_satiri(k):
    return (f"{k['id']}  {k['ad']}  [{k['sinif']}, {k['kimlik']['deger']}]"
            + (f"  servis: {', '.join(k['servisler'])}" if k["servisler"] else ""))


def _cihaz_bul(ad):
    k = cihaz.bul(ad)
    if k is None:
        raise cihaz.CihazHata(f"kayıtlı cihaz yok: {ad} (guvenlik cihaz liste)")
    return k


def _cihaz_kimligi(args):
    if args.ip is None:
        return "yerel" if args.yerel else args.mac or args.alan
    mac = izin.komsular().get(args.ip)
    if mac is None:
        raise cihaz.CihazHata(f"{args.ip} adresinin MAC'i bilinmiyor: önce `guvenlik ag kesfet`, ya da --mac verin")
    return mac


def k_cihaz(args):
    if args.islem == "liste":
        liste = cihaz.oku()
        _yaz(args, liste, [_cihaz_satiri(k) for k in liste] or
             ["kayıtlı cihaz yok: guvenlik cihaz ekle <ad> --sinif <sınıf> --yerel|--ip|--mac|--alan"])
        return 0
    if args.islem == "sil":
        k = _cihaz_bul(args.ad)
        # Kimlik MAC'ten türer: yetkiler kalsa cihaz yeniden eklendiğinde sorulmadan geri gelirdi. Önce onlar silinir.
        n = yetki.geri_al(k["id"])
        cihaz.sil(k["id"])
        _yaz(args, {"silindi": k["id"], "geri_alinan_yetki": n}, [f"silindi: {k['ad']} ({n} yetki geri alındı)"])
        return 0
    k = cihaz.hazirla(args.ad, args.sinif, _cihaz_kimligi(args), args.servis, args.not_ or "")
    onay.iste(*cihaz.onay_metni(k, izin.ekleme_denetle(k)))
    cihaz.ekle(k)
    _yaz(args, k, ["eklendi: " + _cihaz_satiri(k)])
    return 0


def k_yetki(args):
    if args.islem == "liste":
        liste = [{**y, "gecerli": (True if y["tur"] == yetki.OTO_TUR else yetki.var_mi(y["cihaz"], y["servis"], y["tur"]))}
                 for y in yetki.oku()]
        satir = []
        for y in liste:
            if y["tur"] == yetki.OTO_TUR:  # guvenlik ev blanket onayı: tek tek değil, ağ çapında
                gecit = ", ".join(y.get("gecit") or []) or "?"
                satir.append(f"ev tam-otomatik blanket onayı · çıkış noktası (modem) {gecit} · süresiz · "
                             "yalnız bu ev ağında, tüm cihazlarda aktif test · geri al: guvenlik ev --sifirla")
            else:
                satir.append(f"{y['cihaz']}  {y['tur']}  {y['servis']}  "
                             + ("süresiz" if y.get("bitis") is None else f"bitiş {y['bitis']}")
                             + ("" if y["gecerli"] else "  (geçersiz)"))
        _yaz(args, liste, satir or ["verilmiş yetki yok"])
        return 0
    k = _cihaz_bul(args.cihaz)
    servis = cihaz.servis_adi(k, args.servis) if args.servis else None
    if args.islem == "geri-al":
        n = yetki.geri_al(k["id"], servis, args.tur)
        if not n and (servis or args.tur):  # yanlış yazılan adres "geri alındı" sanılmasın
            return _hata("bu servis ve tür için verilmiş yetki yok; bakın: guvenlik yetki liste")
        _yaz(args, {"geri_alinan": n}, [f"geri alınan yetki: {n}"])
        return 0
    if servis is None:
        if len(k["servisler"]) != 1:
            if not k["servisler"]:
                raise yetki.YetkiHata(f"{k['ad']} servissiz kayıtlı. Önce `guvenlik cihaz sil {k['id']}`, sonra "
                                      "`guvenlik cihaz ekle ... --servis <url>`")
            raise yetki.YetkiHata(f"--servis verin; kayıtlı servisler: {', '.join(k['servisler'])}")
        servis = k["servisler"][0]
    y = yetki.hazirla(k, servis, args.tur, args.sure)
    onay.iste(*yetki.onay_metni(k, y))
    # Onay beklenirken cihaz silinmiş ya da değişmiş olabilir.
    if cihaz.bul(k["id"]) != k:
        raise yetki.YetkiHata("onay beklenirken cihaz kaydı değişti; yetki verilmedi")
    v = yetki.ver(y)
    _yaz(args, v, [f"yetki verildi: {k['ad']} · {v['tur']} · {v['servis']}"
                   + (f" · bitiş {v['bitis']}" if v["bitis"] else " · süresiz")])
    return 0


def k_kur(args):
    r = kurulum.kur(kuru=args.kuru, uzerine=args.uzerine)
    _yaz(args, r, kurulum.satirlar(r))
    return 0 if args.kuru or r["durum"]["sarmalayici"]["hal"] == "ayni" else 1


def _kosu_ciktisi(args, bilgi):
    liste = kosu.bulgular_oku(kosu.kosu_bul(bilgi["ad"]))
    satir = rapor.kisa_ozet(bilgi, liste)
    if bilgi.get("hatalar"):
        satir.append(f"dikkat: {len(bilgi['hatalar'])} adım hata verdi; sonuç eksik olabilir (ayrıntı: --json)")
    _yaz(args, {**bilgi, "bulgular": liste}, satir)
    return 1 if bilgi.get("hatalar") else 0


def k_kod(args):
    # Tam yol: göreli yol saklansa `yeniden` başka klasörden çağrıldığında başka projeyi tarardı.
    dizin = os.path.abspath(os.path.expanduser(args.dizin))
    return _kosu_ciktisi(args, kod.tara(dizin))


def k_web(args):
    argv = ["web", args.url, "--seviye", args.seviye] + (["--parametre", args.parametre] if args.parametre else [])
    return _kosu_ciktisi(args, web.tara(args.url, args.seviye, args.parametre, argv))


def k_ag(args):
    if args.islem == "kesfet":
        argv = ["ag", "kesfet"] + (["--cidr", args.cidr] if args.cidr else [])
        bilgi = ag.kesfet(args.cidr, argv)
        liste = kosu.bulgular_oku(kosu.kosu_bul(bilgi["ad"]))
        env = (ag.son_envanter() if "envanter" in bilgi["ek"] else None) or {"cihazlar": []}
        satir = [f"koşu: {bilgi['ad']}", f"ağ: {bilgi['hedef']}  cihaz: {len(env['cihazlar'])}"]
        if "envanter" not in bilgi["ek"]:
            satir[1] = f"ağ: {bilgi['hedef']}  keşif yarım kaldı; eski envanter değiştirilmedi"
        for c in env["cihazlar"][:14]:
            satir.append(f"  {c['ip']:<16} {c.get('mac') or '-':<18} {bulgu.kisalt(c.get('uretici') or '', 24):<24} "
                         f"{c.get('ad') or ''}")
        if len(env["cihazlar"]) > 14:
            satir.append(f"  … {len(env['cihazlar']) - 14} cihaz daha (--json)")
        satir += [s for s in rapor.kisa_ozet(bilgi, liste, en_cok=3)[1:] if not s.startswith("çalışan")]
        _yaz(args, {**bilgi, "envanter": env, "bulgular": liste}, satir)
        return 1 if bilgi.get("hatalar") else 0
    if args.islem == "tara":
        argv = ["ag", "tara"] + (["--host", args.host] if args.host else []) + (
            ["--cihaz", args.cihaz] if args.cihaz else []) + (["--derin"] if args.derin else [])
        argv += ["--yerel"] if args.yerel else []
        return _kosu_ciktisi(args, ag.tara(args.host, args.derin, argv, args.cihaz, args.yerel))
    if args.islem == "denetle":
        if args.cidr:
            return _hata("--cidr yalnız `ag kesfet` içindir; denetle yerel alt ağı kendisi bulur", 2)
        return _ag_denetle(args)
    f = ag.fark()
    _yaz(args, f, _fark_satirlari(f))
    return 0


def _liste_metni(liste, en_cok=6):
    return ", ".join(bulgu.kisalt(x, 90) for x in liste[:en_cok]) + (
        f" … {len(liste) - en_cok} daha" if len(liste) > en_cok else "")


def _fark_satirlari(f):
    satir = []
    if f["yeterli"]:
        # Arada yalnız `ag kesfet` çalıştıysa iki listenin önceki zamanı farklıdır.
        nelere = [f"önceki keşif {f['onceki_kesif']}"] if f.get("onceki_kesif") else []
        if zamanlar := sorted({x["onceki"] for x in f["karsilastirilan"]}):
            nelere.append(f"önceki port taraması {zamanlar[0]}" + (f" … {zamanlar[-1]}" if zamanlar[1:] else ""))
        satir.append(f"bir öncekine göre fark ({'; '.join(nelere)}):")
        for alan, baslik in (("yeni_cihaz", "yeni cihaz"), ("kaybolan_cihaz", "kaybolan cihaz"),
                             ("yeni_port", "yeni port"), ("kapanan_port", "kapanan port"),
                             ("servis_degisen", "servis/sürüm değişti"), ("yeni_bulgu", "yeni bulgu"),
                             ("ilk_kez_bakilan", "ilk kez bakılan yerde bulgu"),
                             ("gorulmeyen_bulgu", "artık görülmeyen bulgu"),
                             ("bakilamayan_bulgu", "eski bulguya bakılamadı")):
            if f[alan]:
                satir.append(f"  {baslik} ({len(f[alan])}): {_liste_metni(f[alan], 4)}")
        if len(satir) == 1:
            satir[0] += " karşılaştırılan yerlerde değişiklik yok"
    elif not f["karsilastirilamayan"]:
        return ["karşılaştıracak önceki yok; fark bir sonraki `guvenlik ag denetle`den sonra görünür"]
    if f["onceki_yok"]:
        satir.append(f"karşılaştıracak önceki taraması yok: {_liste_metni(f['onceki_yok'])}")
    if f["karsilastirilamayan"]:
        satir.append(f"karşılaştırılamadı: {'; '.join(f['karsilastirilamayan'][:3])}"
                     + (" …" if len(f["karsilastirilamayan"]) > 3 else ""))
    return satir


def _ag_denetle(args):
    s = ag.denetle(args.host, args.derin, args.cihaz)
    satir, kosular = [], [k for k in (s["kesif"], s["tara"]) if k]
    if s["kesif"]:
        satir.append(f"keşif: {s['kesif']['hedef']}  cihaz: {s['kesif']['ek'].get('cihaz_sayisi', 0)}")
    elif s["kesif_notu"]:
        satir.append(f"keşif {'hata verdi' if s['kesif_hatasi'] else 'atlandı'}: {bulgu.kisalt(s['kesif_notu'], 200)}")
    if s["tara"]:
        satir.append(f"tarama: {s['tara']['ad']}  yanıt veren cihaz: {len(s['tara']['ek']['taranan'])}")
    else:
        satir.append(f"tarama yapılmadı: {s['tara_notu']}")
    if s["bakilamayan_cihaz"]:
        satir.append(f"bakılamadı (ağda yok ya da yanıtsız): {_liste_metni(s['bakilamayan_cihaz'])}")
    hatalar = [h for k in kosular for h in k["hatalar"]]
    if hatalar:
        satir.append(f"hata ({len(hatalar)}; sonuç eksik): {bulgu.kisalt('; '.join(hatalar), 300)}")
    if s["kayitsiz"]:
        satir.append(f"kayıtlı değil, taranmadı ({len(s['kayitsiz'])}): {_liste_metni(s['kayitsiz'])}")
    satir += _fark_satirlari(s["fark"])
    if s["tara"]:
        liste = kosu.bulgular_oku(kosu.kosu_bul(s["tara"]["ad"]))
        s["tara"] = {**s["tara"], "bulgular": liste}
        # Koşu adı ve hatalar yukarıda; çalışan adımlar raporda. Fark uzunsa bulgu satırları kısalır, rapor yolu kalır.
        en_cok = max(0, min(3, AZAMI_SATIR - len(satir) - 3))
        satir += [x for x in rapor.kisa_ozet(s["tara"], liste, en_cok=en_cok)[1:]
                  if not x.startswith(("çalışan:", "hata:", "atlandı:"))]
    _yaz(args, s, satir)
    return 1 if hatalar or s["kesif_hatasi"] else 0 if s["tara"] else 2


def k_ev(args):
    s = ev.denetle(sifirla=args.sifirla)
    if args.sifirla:
        n = s.get("sifirlandi") or 0
        _yaz(args, s, [f"ev ağı otomatik denetim onayı geri alındı ({n} kayıt silindi)." if n
                       else "ev ağı otomatik denetim onayı zaten yoktu.",
                       "Yeniden açmak için: guvenlik ev"])
        return 0
    satir = []
    if s["onay_istendi"]:
        satir.append("ev ağı otomatik denetime açıldı (tek onay alındı; bir daha sorulmaz).")
    gecit = ", ".join(s["gecit"][:3]) or "?"
    satir.append(f"ev ağı: çıkış noktası (modem) {gecit}")
    if s["eklenen"]:
        satir.append(f"otomatik eklenen cihaz ({len(s['eklenen'])}): "
                     + _liste_metni([k["ad"] for k in s["eklenen"]]))
    if s["kesif"]:
        satir.append(f"keşif: {s['kesif']['hedef']}  cihaz: {s['kesif']['ek'].get('cihaz_sayisi', 0)}")
    elif s["kesif_notu"]:
        satir.append(f"keşif atlandı: {bulgu.kisalt(s['kesif_notu'], 160)}")
    if s["tara"]:
        satir.append(f"salt okunur tarama: yanıt veren cihaz {len(s['tara']['ek'].get('taranan', {}))}")
    elif s["tara_notu"]:
        satir.append(f"tarama yapılmadı: {bulgu.kisalt(s['tara_notu'], 160)}")
    aktif_ok = [a for a in s["aktif"] if a.get("kosu")]
    if s["aktif"]:
        satir.append(f"otomatik aktif test: {len(aktif_ok)}/{len(s['aktif'])} web portu "
                     "(modem/IoT/telefon dahil; bazıları kısa süre yanıtsız kalmış olabilir)")
    hatalar = [h for a in aktif_ok for h in a["bilgi"].get("hatalar", [])]
    hatalar += (s["tara"]["hatalar"] if s["tara"] else []) + (s["kesif"]["hatalar"] if s["kesif"] else [])
    if hatalar:
        satir.append(f"hata ({len(hatalar)}; sonuç eksik): {bulgu.kisalt('; '.join(hatalar), 240)}")
    satir.append(f"katmanlı rapor: {s['rapor']}")
    _yaz(args, s, satir)
    return 1 if hatalar else 0


def k_usb(args):
    return _kosu_ciktisi(args, usb.denetle(["usb"]))


def k_katalog(args):
    liste = [k for k in katalog.ara(args.arama or "", args.kategori)]
    _yaz(args, liste, katalog.satirlar(liste) or ["eşleşen giriş yok"] +
         (["kategoriler: " + ", ".join(katalog.KATEGORILER)] if not liste else []))
    return 0


def _oneri_uygula(k: dict, hedef: str | None, parametre: str | None) -> int:
    """Eşleşen katalog komutunu paket içi CLI ile çalıştırır; her komutun kapsam/onay kuralı aynen işler."""
    kid = k["id"]
    if kid == "operasyon":
        argv = ["operasyon", "baslat"]
    elif kid == "ag-kesfet":
        argv = ["ag", "kesfet"]
    elif kid in ("ag-tara", "ag-zayif"):
        if not hedef:
            return _hata("hedef gerekli: cihaz adı verin (guvenlik cihaz liste)", 2)
        argv = ["ag", "tara", "--cihaz", hedef] if kid == "ag-tara" else ["ag", "denetle", "--cihaz", hedef]
    elif kid == "ev":
        argv = ["ev"]
    elif kid.startswith("web-"):
        if not hedef:
            return _hata("hedef gerekli: guvenlik oneri \"…\" --uygula <url>", 2)
        if kid in ("web-yerlesik",):
            argv = ["web", hedef, "--seviye", "pasif"]
        elif kid in ("web-testssl", "web-zap"):
            argv = ["web", hedef, "--seviye", "kesif"]
        elif kid == "web-sqlmap":
            if not parametre:
                return _hata("sqlmap için --parametre <ad> gerekli", 2)
            argv = ["web", hedef, "--seviye", "aktif", "--parametre", parametre]
        else:
            argv = ["web", hedef, "--seviye", "aktif"]
    elif kid.startswith("kod-") or kid == "denetim":
        if not hedef:
            return _hata("hedef gerekli: dizin yolu verin", 2)
        argv = ["kod", hedef] if kid.startswith("kod-") else ["denetim", "baslat", hedef]
    elif kid == "yerel":
        argv = ["yerel"]
    elif kid == "usb":
        argv = ["usb"]
    elif kid == "veri":
        argv = ["veri"]
    elif kid == "varlik":
        argv = ["varlik", "kesfet"]
    elif kid == "kanit":
        argv = ["kanit", "liste"]
    elif kid == "ikili":
        if not hedef:
            return _hata("hedef gerekli: ikili dosya ya da APK yolu verin", 2)
        argv = ["ikili", hedef]
    elif kid == "rapor":
        argv = ["rapor", "--genel"]
    else:
        return _hata(f"{kid} için --uygula desteklenmiyor; komutu elle çalıştırın: {k['komut']}", 2)
    return ana(argv)


def k_oneri(args):
    r = katalog.oneri(args.istek)
    if r["ret"]:
        _yaz(args, r, ["ret: " + r["neden"]])
        return 2
    satir = []
    for k in r["oneriler"]:
        satir.append(f"{k['id']} ({k['puan']}): {k['ad']} — {k['ne']}")
        satir.append(f"  komut: {k['komut']}  ·  araç: {k['arac'] or '-'}  ·  onay: {k['onay']}")
        if k["eslesen"]:
            satir.append("  eşleşen: " + ", ".join(k["eslesen"][:6]))
    if r["not"]:
        satir.append(r["not"])
    _yaz(args, r, satir)
    if args.uygula:
        if not r["oneriler"]:
            return _hata("eşleşen komut yok; --uygula çalıştırılmadı", 2)
        return _oneri_uygula(r["oneriler"][0], args.hedef, args.parametre)
    return 0


def k_veri(args):
    return _kosu_ciktisi(args, veri.denetle(["veri"]))


def k_ikili(args):
    argv = ["ikili", args.dosya] + (["--firmware"] if args.firmware else [])
    return _kosu_ciktisi(args, ikili.tara(args.dosya, args.firmware, argv))


def _parola_al(args) -> str:
    """Parola yalnız ortam değişkeninden ya da 0600 dosyadan okunur; komut satırına yazılmaz."""
    if getattr(args, "parola_ortam", None):
        p = os.environ.get(args.parola_ortam)
        if not p:
            raise ValueError(f"parola ortam değişkeni boş ya da tanımsız: {args.parola_ortam}")
        return p
    if getattr(args, "parola_dosya", None):
        yol = Path(args.parola_dosya).expanduser()
        try:
            st = yol.stat()
        except OSError:
            raise ValueError(f"parola dosyası okunamadı: {yol}") from None
        if st.st_mode & 0o077:
            raise ValueError("parola dosyasının izni 0600 olmalı (chmod 600)")
        return yol.read_text(encoding="utf-8").rstrip("\n")
    raise ValueError("parola gerekli: --parola-ortam AD ya da --parola-dosya YOL (0600)")


def k_parola(args):
    s = saldiri_parola.dene(args.servis, gecikme=args.gecikme, en_cok=args.en_cok, zaman_asimi=args.zaman_asimi)
    satir = [f"servis: {s['servis']} ({s['host']}:{s['port']})  denenen: {s['denenen']}  durum: {s['dur_durumu']}"]
    if s["bulundu"]:
        k = None
        if s.get("kanit"):
            try:
                from . import kanit as k_mod
                k = k_mod.kaydet(s["kanit"]["tur"], s["kanit"]["hedef"], s["kanit"]["aciklama"],
                                 s["kanit"].get("dosyalar") or [], ozet=s["kanit"].get("ozet") or "",
                                 arac=s["kanit"].get("arac") or "")
            except Exception:
                k = None
        satir.append(f"BULUNDU: kullanıcı={s['kullanici']} (varsayılan/boş parola; parola değeri rapora yazılmadı)")
        satir.append(f"kanıt: {k['id']}" if k else "kanıt: yazılamadı")
    elif s.get("aciklama"):
        satir.append(f"not: {bulgu.kisalt(s['aciklama'], 200)}")
    _yaz(args, s, satir)
    return 0 if not s["bulundu"] else 0


def k_komut(args):
    i = args.islem
    try:
        parola = _parola_al(args)
    except ValueError as e:
        return _hata(str(e), 2)
    if i == "dene":
        r = komut_mod.dene_baglanti(args.servis, args.kullanici, parola)
        _yaz(args, r, [f"bağlantı: {'tamam' if r.get('ok') else 'olmadı'} ({r.get('sema')})"
                       + (f"  — {r.get('hata')}" if r.get("hata") else "")])
        return 0 if r.get("ok") else 1
    with komut_mod.Oturum(args.servis, args.kullanici, parola) as o:
        if i == "bilgi":
            bilgiler = komut_mod.profiller_bilgi(o)
            _yaz(args, {"bilgi": bilgiler},
                 [f"{temiz.metin(a, 60)}: {bulgu.kisalt(temiz.metin(b, 200), 200)}" for a, b in bilgiler])
            return 0
        buyruk = " ".join(args.buyruk or [])
        if not buyruk:
            return _hata("komut gerekli: guvenlik komut calistir <servis> ... -- '<komut>'", 2)
        sonuc = o.calistir(buyruk, guclu=args.guclu)
    try:
        yuk = komut_mod.kanit_yuku(args.servis, buyruk, sonuc)
        kanit.kaydet(yuk["tur"], yuk["hedef"], yuk["aciklama"], yuk.get("dosyalar") or [],
                     ozet=yuk.get("ozet") or "", arac=yuk.get("arac") or "")
    except Exception:
        pass
    satir = [f"çıkış kodu: {sonuc['kod']}  süre: {sonuc['sure']} sn"]
    satir += (sonuc["stdout"].splitlines() or [""])[:AZAMI_SATIR - 3]
    if sonuc.get("stderr"):
        satir.append("stderr: " + bulgu.kisalt(sonuc["stderr"], 200))
    _yaz(args, sonuc, satir)
    return 0 if sonuc["kod"] == 0 else 1


def k_onar(args):
    i = args.islem
    if i == "plan":
        p = onar.plan_uret(args.servis, args.amac)
        satir = [f"plan: {p['servis']} · {p['amac']} — {p['baslik']}", f"adım: {len(p['adimlar'])}"]
        for a in p["adimlar"]:
            et = "elle/güçlü" if a.get("elle_onay") or a.get("guclu") else ""
            satir.append(f"  {a['no']:>2}. {bulgu.kisalt(a['aciklama'], 70)}  {a['komut']}"
                         + (f"  [{et}]" if et else ""))
        if p.get("riskler"):
            satir.append("riskler: " + "; ".join(bulgu.kisalt(x, 120) for x in p["riskler"][:4]))
        _yaz(args, p, satir)
        return 0
    try:
        parola = _parola_al(args)
    except ValueError as e:
        return _hata(str(e), 2)
    if i == "bilgi":
        with onar.oturum_ac(args.servis, args.kullanici, parola) as o:
            b = onar.bilgi_topla(o)
        _yaz(args, b, [f"özet: {bulgu.kisalt(b.get('ozet') or '', 300)}"])
        return 0
    if i == "uygula":
        with onar.oturum_ac(args.servis, args.kullanici, parola) as o:
            p = onar.plan_uret(args.servis, args.amac)
            sonuc = onar.uygula(o, p, guclu=args.guclu, kuru=args.kuru)
            try:
                yuk = onar.kanit_yuku(args.servis, p, sonuc)
                kanit.kaydet(yuk["tur"], yuk["hedef"], yuk["aciklama"], yuk.get("dosyalar") or [],
                             ozet=yuk.get("ozet") or "", arac=yuk.get("arac") or "")
            except Exception:
                pass
        satir = [f"{a['no']:>2}. {a['durum']:<8} {bulgu.kisalt(a.get('komut') or '', 70)}" for a in sonuc["adimlar"]]
        if sonuc.get("geri_al"):
            satir.append(f"geri al komutu: {len(sonuc['geri_al'])}")
        _yaz(args, {"plan": p, "sonuc": sonuc}, satir)
        return 0 if not sonuc.get("durur") else 1
    return _hata(f"bilinmeyen işlem: {i}", 2)


def k_kanit(args):
    i = args.islem
    if i == "liste":
        try:
            kayitlar = kanit.liste(args.tur, args.bulgu, args.kosu)
        except kanit.KanitHata as e:
            return _hata(str(e))
        _yaz(args, kayitlar, kanit.satirlar(kayitlar))
        return 0
    if i == "goster":
        k = kanit.oku(args.id)
        if k is None:
            return _hata(f"kanıt bulunamadı: {args.id}")
        kok = kanit.kanit_dizini()
        satir = [kanit.ozet_metni(k), f"zaman: {k.get('zaman')}  araç: {k.get('arac') or '-'}"
                 + (f"  bulgu: {k['bulgu_id']}" if k.get("bulgu_id") else "")]
        if k.get("ozet"):
            satir.append(f"özet: {bulgu.kisalt(k['ozet'], 300)}")
        for d in k.get("dosyalar") or []:
            satir.append(f"  dosya: {kok / d['dosya']}  ({d.get('boyut')} bayt, {d.get('mime')}, sha256 "
                         f"{str(d.get('sha256'))[:12]}…)")
        sorun = kanit.dogrula(k)
        if sorun:
            satir.append("doğrulama sorunu: " + "; ".join(sorun[:4]))
        _yaz(args, {**k, "sorunlar": sorun}, satir)
        return 0
    if i == "dogrula":
        try:
            kayitlar = [kanit.oku(args.id)] if args.id else kanit.liste()
        except kanit.KanitHata as e:
            return _hata(str(e))
        if args.id and kayitlar[0] is None:
            return _hata(f"kanıt bulunamadı: {args.id}")
        sorunlu, satir = [], []
        for k in kayitlar:
            s = kanit.dogrula(k)
            if s:
                sorunlu.append({"id": k.get("id"), "sorunlar": s})
                satir.append(f"{k.get('id')}: " + "; ".join(s[:3]))
        satir = satir or [f"{len(kayitlar)} kanıt doğrulandı: dosya ve sha256 eşleşiyor"]
        _yaz(args, {"sayi": len(kayitlar), "sorunlu": sorunlu}, satir)
        return 1 if sorunlu else 0
    if i == "paketle":
        try:
            r = kanit.paketle(args.id or None, args.cikti)
        except kanit.KanitHata as e:
            return _hata(str(e))
        _yaz(args, r, [f"paket: {r['yol']}", f"kanıt: {len(r['kanitlar'])}  boyut: {r['boyut']} bayt",
                       f"sha256: {r['sha256']}"])
        return 0
    if i == "paket-dogrula":
        try:
            r = kanit.paket_dogrula(args.paket)
        except kanit.KanitHata as e:
            return _hata(str(e))
        satir = (["paket geçerli"] if r["gecerli"] else ["paket geçersiz"]) + [
            f"kanıt: {r['kanitlar']}  dosya: {r['dosyalar']}  sha256: {r['sha256'][:16]}…"]
        satir += ["sorun: " + bulgu.kisalt(x, 160) for x in r["sorunlar"][:6]]
        _yaz(args, r, satir)
        return 0 if r["gecerli"] else 1
    if i == "topla":
        if args.usb:
            kayitlar = kanit_toplama.usb_kanitlari(args.usb)
        else:
            hedef = args.host
            if args.cihaz:
                k = _cihaz_bul(args.cihaz)
                ipler = cihaz.guncel_ip(k, izin.komsular()) if k["kimlik"]["tur"] == "mac" else (
                    [k["kimlik"]["deger"]] if k["kimlik"]["tur"] == "alan" else ["127.0.0.1"])
                if not ipler:
                    return _hata(f"{k['ad']} şu anda ağda bulunamadı (IP çözülemedi)", 2)
                hedef = ipler[0]
            if not hedef:
                return _hata("--host, --cihaz ya da --usb gerekli", 2)
            portlar = list(args.port or [])
            if not portlar:
                portlar = [p for p in kanit_toplama.KANIT_PORTLARI if _kanit_acik_mi(hedef, p)]
            kayitlar = kanit_toplama.cihaz_kanitlari(hedef, portlar, "kesif")
        _yaz(args, kayitlar, kanit.satirlar(kayitlar) if kayitlar else
             ["kanıt bulunamadı (erişim anonim değil ya da kare/dosya alınamadı)"])
        return 0
    return _hata(f"bilinmeyen işlem: {i}", 2)


def _kanit_acik_mi(ip, port):
    try:
        from . import bekci
        return bekci.tcp_yokla(ip, int(port), "kesif", zaman=0.5) == "acik"
    except Exception:
        return False


def k_deney(args):
    try:
        if args.islem == "sqli":
            s = deney.sqli_dene(args.url, args.parametre, zaman_asimi=args.zaman_asimi, en_cok=args.en_cok)
        elif args.islem == "zamanlama":
            s = deney.zamanlama_dene(args.url, args.parametre, gecikme=args.gecikme, zaman_asimi=args.zaman_asimi,
                                     en_cok=args.en_cok)
        else:
            s = deney.batch_probe(args.url, args.parametre, zaman_asimi=args.zaman_asimi)
    except kapsam.KapsamHata as e:
        return _hata(f"kapsam bekçisi: {e}", 2)
    except deney.DeneyHata as e:
        return _hata(str(e), 2)
    if s.get("kanit"):
        try:
            yuk = s["kanit"]
            k = kanit.kaydet(yuk["tur"], yuk["hedef"], yuk["aciklama"], yuk.get("dosyalar") or [],
                             ozet=yuk.get("ozet") or "", arac=yuk.get("arac") or "")
            s["kanit_id"] = k["id"]
        except Exception:
            s["kanit_id"] = None
    satir = [f"deney: {args.islem} · {s.get('url', args.url)} · parametre {args.parametre} · "
             f"denenen {s.get('denenen', 0)} · sonuç: {s.get('sonuc', '-')}"]
    if s.get("not"):
        satir.append("not: " + bulgu.kisalt(s["not"], 200))
    if s.get("bulgu"):
        satir.append("bulgu: " + bulgu.kisalt(s["bulgu"].get("baslik") or "", 160))
    if s.get("kanit_id"):
        satir.append("kanıt: " + s["kanit_id"])
    if s.get("sonuclar"):
        for x in s["sonuclar"][:8]:
            satir.append(f"  {x.get('deger')!r}: durum {x.get('durum')} boyut {x.get('boyut')} "
                         f"yansıdı={'evet' if x.get('yansidi') else 'hayır'}")
    _yaz(args, s, satir)
    if args.islem == "batch":
        return 0
    return 0 if s.get("sonuc") == "kanitlandi" else 1


def _evet_hayir(deger: str) -> bool:
    return str(deger).strip().lower() in ("evet", "true", "1", "yes", "e")


def k_yeniden_test(args):
    i = args.islem
    try:
        if i == "degerlendir":
            kontrol = None if args.kontrol == "yok" else _evet_hayir(args.kontrol)
            r = yeniden_test.degerlendir(_evet_hayir(args.tetiklendi), kontrol)
            _yaz(args, r, [f"sonuç: {r['sonuc']} — {r['neden']}"])
            return 0
        if i == "kaydet":
            if args.sonuc:
                sonuc = args.sonuc
            elif args.tetiklendi and args.kontrol:
                kontrol = None if args.kontrol == "yok" else _evet_hayir(args.kontrol)
                sonuc = yeniden_test.degerlendir(_evet_hayir(args.tetiklendi), kontrol)["sonuc"]
            else:
                return _hata("--sonuc verin ya da --tetiklendi ve --kontrol birlikte verin", 2)
            dosyalar = None
            if args.dosya:
                yol = Path(args.dosya).expanduser()
                if not yol.is_file():
                    return _hata(f"kanıt dosyası yok: {yol}", 2)
                dosyalar = [(yol.name, yol.read_bytes(), "text/plain")]
            kayit = yeniden_test.kaydet(args.bulgu_id, sonuc, ozet=args.ozet, kanit_dosyalari=dosyalar,
                                        hedef=args.hedef or "", arac="elle")
            _yaz(args, kayit, yeniden_test.satirlar(kayit))
            return 0
        if i == "gecmis":
            g = yeniden_test.gecmis(args.bulgu_id)
            _yaz(args, g, [f"{k.get('zaman')} · {k.get('sonuc')} — {bulgu.kisalt(k.get('ozet') or '', 140)}"
                           for k in g] or ["yeniden test kaydı yok"])
            return 0
        if i == "rapor":
            _yaz(args, {"bulgu_id": args.bulgu_id, "gecmis": yeniden_test.gecmis(args.bulgu_id)},
                 yeniden_test.rapor_bolumu(args.bulgu_id))
            return 0
    except (ValueError, yeniden_test.YenidenTestHata, kanit.KanitHata) as e:
        return _hata(str(e), 2)
    return _hata(f"bilinmeyen işlem: {i}", 2)


def k_gurultu(args):
    try:
        p = gurultu.profil_al(args.profil)
    except ValueError as e:
        return _hata(str(e), 2)
    bayraklar = gurultu.arac_bayraklari(args.arac, p) if args.arac else []
    satir = [f"gürültü profili: {p['ad']} · rps {p['rps']} · burst {p['burst']} · eşzamanlı {p['eszamanli']} · "
             f"jitter {p['jitter']} · önbellek {p['onbellek_sn']} sn · geri çekilme {p['geri_cekilme_sn']} sn"]
    if args.arac:
        satir.append(f"{args.arac} bayrakları: " + (" ".join(bayraklar) if bayraklar else "(tanınmıyor)"))
    _yaz(args, {"profil": p, "arac": args.arac, "bayraklar": bayraklar}, satir)
    return 0


def k_varlik(args):
    v = varlik.kesfet(args.dizin)
    _yaz(args, v, varlik.satirlar(v))
    return 0


def k_operasyon(args):
    s = operasyon.baslat(args.dizin, args.ag, None, urls=args.url, dosyalar=args.dosya)
    satir = [f"operasyon: {s['ad']}"]
    for a in s["ek"]["adimlar"]:
        durum = a["durum"] if a.get("durum") == "tamam" else "hata"
        satir.append(f"  {a['ad']:<6} {durum:<7} {a.get('bulgu', 0)} bulgu  {a['hedef']}"
                     + (f"  — {bulgu.kisalt(a.get('neden') or '', 120)}" if a.get("neden") else ""))
    sayim = s["ek"]["katman_sayilari"]
    satir.append("katmanlar: " + ", ".join(f"{ad} {n}" for ad, n in sayim.items() if n) if any(sayim.values())
                 else "açık bulgu yok")
    satir.append(f"rapor: {s['rapor']}")
    hatalar = [a for a in s["ek"]["adimlar"] if a["durum"] == "hata"]
    _yaz(args, s, satir)
    return 1 if hatalar else 0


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
    if args.genel:
        from . import ayar
        yol = ayar.veri_dizini() / "genel-rapor.md"
        secilen = karsilastir.guncel([(kosu.kosu_oku(p), kosu.bulgular_oku(p)) for p in kosu.kosular()])
        ayar.metin_yaz(yol, rapor.genel_md(secilen))
        _yaz(args, {"rapor": str(yol), "kosular": [b["ad"] for b, _ in secilen]},
             [f"genel rapor: {yol}", f"birleştirilen koşu: {len(secilen)}"])
        return 0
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


def calistir_komut(komut: list[str]) -> dict:
    """kosu.json'daki komutu yeniden çalıştırır; yeni koşu bilgisini döner."""
    p = _ayristirici()
    a = p.parse_args(komut)
    if a.komut == "kod":
        return kod.tara(a.dizin, komut)
    if a.komut == "web":
        return web.tara(a.url, a.seviye, a.parametre, komut)
    if a.komut == "yerel":
        return yerel.tara(komut)
    if a.komut == "ag" and a.islem == "kesfet":
        return ag.kesfet(a.cidr, komut)
    if a.komut == "ag" and a.islem == "tara":
        return ag.tara(a.host, a.derin, komut, a.cihaz, a.yerel)
    raise ValueError(f"yeniden çalıştırılamaz: {' '.join(komut)}")


def k_yeniden(args):
    p = kosu.kosu_bul(args.kosu)
    if p is None:
        return _hata("koşu bulunamadı")
    if kosu.kosu_oku(p).get("tur") == "denetim":
        return _hata("denetim koşusu yeniden çalıştırılmaz; yeni denetim başlatın "
                     "(guvenlik denetim baslat <dizin>; önceki denetim otomatik okunur)")
    eski_bilgi = kosu.kosu_oku(p)
    eski = kosu.bulgular_oku(p)
    komut = [x for x in eski_bilgi.get("komut") or [] if x != "--onay"]  # 0.2 seçeneği
    if eski_bilgi.get("tur") == "kod" and len(komut) > 1:
        komut[1] = eski_bilgi["hedef"]  # 0.2 göreli yol saklayabiliyordu
    bilgi = calistir_komut(komut)
    yeni_dizin = kosu.kosu_bul(bilgi["ad"])
    yeni = kosu.bulgular_oku(yeni_dizin)
    gorulen = karsilastir.izler(yeni)
    duzelen, karsilastirilamayan, yanlis = [], [], []

    def dogrulanmis(b):
        """Testin gerçekten bakabildiği en yeni 0.4 koşusu bu bulguyu gösteriyor mu?"""
        for y in kosu.kosular():
            k = kosu.kosu_oku(y)
            ek = k.get("ek") or {}
            if (k.get("tur"), k.get("hedef")) != (bilgi["tur"], bilgi["hedef"]) or "root" not in ek:
                continue
            if karsilastir.goruldu(b, karsilastir.izler(kosu.bulgular_oku(y))):
                return True
            if karsilastir.bakildi_mi(eski_bilgi, k, b):
                return False
        return False

    for b in eski:
        if b["durum"] != "acik" or karsilastir.goruldu(b, gorulen):
            continue
        neden = karsilastir.yanlis_uyari(eski_bilgi, bilgi, b)
        # "yanlis-pozitif" kalıcıdır; "duzeltildi" ise bulgu gerçekten görülürse yeniden açılır.
        if neden and not dogrulanmis(b):
            kosu.isaretle(b, "duzeltildi", f"yanlış uyarıydı: {neden}", kaynak="yeniden")
            yanlis.append(b["id"])
            continue
        if not karsilastir.bakildi_mi(eski_bilgi, bilgi, b):
            karsilastirilamayan.append(b["id"])
            continue
        kosu.isaretle(b, "duzeltildi", f"yeniden taramada görülmedi ({bilgi['ad']})", kaynak="yeniden")
        duzelen.append(b["id"])
    satir = rapor.kisa_ozet(bilgi, kosu.bulgular_oku(yeni_dizin), en_cok=5)
    satir.insert(1, f"düzelen: {len(duzelen)}" + (f" ({', '.join(duzelen[:6])})" if duzelen else ""))
    if karsilastirilamayan:
        satir.insert(2, f"karşılaştırılamadı (aynı yere yeniden bakılamadı; açık kaldı): {', '.join(karsilastirilamayan[:6])}")
        satir.insert(3, "  düzeldiğini başka yoldan doğruladıysanız: guvenlik isaretle <bulgu-id> duzeltildi")
    if yanlis:
        satir.insert(2, f"yanlış uyarı olduğu için kapatıldı: {', '.join(yanlis[:6])}")
    _yaz(args, {**bilgi, "duzelen": duzelen, "karsilastirilamayan": karsilastirilamayan, "yanlis_uyari": yanlis}, satir)
    return 1 if bilgi.get("hatalar") else 0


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

    a = alt.add_parser("araclar", parents=[ortak], help="hangi güvenlik aracı var/yok")
    a.add_argument("--kur-komutu", action="store_true", help="eksikler için resmi pacman komutunu yazdır")
    a.set_defaults(f=k_araclar)

    a = alt.add_parser("kapsam", parents=[ortak], help="kapsam listesi: liste|ekle|sil")
    a.add_argument("islem", choices=("liste", "ekle", "sil"))
    a.add_argument("hedef", nargs="?", help="dizin, URL, host, IP ya da CIDR")
    a.add_argument("--seviye", choices=("pasif", "kesif"), help="izinli üst seviye")
    a.add_argument("--not", dest="not_")
    a.add_argument("--genel", action="store_true", help="genel hedef: size ait olduğunu beyan edersiniz")
    a.set_defaults(f=k_kapsam)

    a = alt.add_parser("kur", parents=[ortak], help="komutu ve skill'i kur")
    a.add_argument("--kuru", action="store_true", help="yazmadan göster")
    a.add_argument("--uzerine", action="store_true", help="farklı dosyaları yenile (eskisi .yedek olur)")
    a.set_defaults(f=k_kur)

    a = alt.add_parser("cihaz", parents=[ortak], help="cihaz listesi: liste|ekle|sil")
    ca = a.add_subparsers(dest="islem", required=True, metavar="islem")
    ca.add_parser("liste", parents=[ortak], help="kayıtlı cihazlar")
    x = ca.add_parser("sil", parents=[ortak], help="cihazı ve yetkilerini sil")
    x.add_argument("ad", help="ad ya da numara")
    x = ca.add_parser("ekle", parents=[ortak], help="cihaz ekle (kullanıcı onayı ister)")
    x.add_argument("ad")
    x.add_argument("--sinif", required=True, choices=cihaz.SINIFLAR)
    g = x.add_mutually_exclusive_group(required=True)
    g.add_argument("--yerel", action="store_true", help="bu makine")
    g.add_argument("--ip", help="ev ağındaki cihazın şu anki IP'si; kayda MAC'i yazılır")
    g.add_argument("--mac")
    g.add_argument("--alan", help="kendi genel alan adınız")
    x.add_argument("--servis", action="append", default=[], help="web servisi URL'si (yinelenebilir)")
    x.add_argument("--not", dest="not_")
    a.set_defaults(f=k_cihaz)

    a = alt.add_parser("yetki", parents=[ortak], help="aktif test yetkisi: liste|ver|geri-al")
    ya = a.add_subparsers(dest="islem", required=True, metavar="islem")
    ya.add_parser("liste", parents=[ortak], help="verilmiş yetkiler")
    x = ya.add_parser("ver", parents=[ortak], help="bir servis ve test türü için bir kez onay iste")
    x.add_argument("cihaz")
    x.add_argument("--tur", required=True, choices=tuple(yetki.TURLER))
    x.add_argument("--servis", help="cihazda tek servis varsa gerekmez")
    x.add_argument("--sure", type=int, help="dakika (riskli: 5-240, varsayılan 60; ötekiler süresiz)")
    x = ya.add_parser("geri-al", parents=[ortak], help="yetkiyi kaldır (onay istemez)")
    x.add_argument("cihaz")
    x.add_argument("--tur", choices=tuple(yetki.TURLER))
    x.add_argument("--servis")
    a.set_defaults(f=k_yetki)

    a = alt.add_parser("kod", parents=[ortak], help="kod dizini taraması")
    a.add_argument("dizin")
    a.add_argument("--hizli", action="store_true", help=argparse.SUPPRESS)  # 0.5'ten beri etkisiz; eski koşular taşıyor
    a.set_defaults(f=k_kod)

    a = alt.add_parser("web", parents=[ortak], help="web uygulaması taraması")
    a.add_argument("url")
    a.add_argument("--seviye", choices=kapsam.SEVIYELER, default="pasif")
    a.add_argument("--parametre", help="sqlmap'in deneyeceği tek parametre (aktif)")
    a.set_defaults(f=k_web)

    a = alt.add_parser("ag", parents=[ortak], help="ev ağı: denetle|kesfet|tara|fark",
                       description="denetle: keşif + kayıtlı cihazların port ve zayıf ayar taraması + bir öncekine göre "
                                   "fark. kesfet, tara ve fark aynı işin tek adımlarıdır.")
    a.add_argument("islem", choices=("denetle", "kesfet", "tara", "fark"))
    a.add_argument("--cidr", help="kesfet: taranacak ağ (varsayılan: yerel alt ağ)")
    x = a.add_mutually_exclusive_group()
    x.add_argument("--host", help="kayıtlı bir cihazın şu anki IP'si")
    x.add_argument("--cihaz", help="kayıtlı cihaz adı ya da numarası")
    x.add_argument("--yerel", action="store_true", help="tara: kayıtlıysa bu makineyi de tara (denetle hep tarar)")
    a.add_argument("--derin", action="store_true", help="bütün portlar (-p-); tek cihaz ister")
    a.set_defaults(f=k_ag)

    a = alt.add_parser("ev", parents=[ortak], help="ev ağını tam otomatik denetle (tek onay)",
                       description="Tam otomatik ev ağı denetimi: cihazları kendi bulur, kaydeder, salt okunur "
                                   "tarar; bir kez alınan onayla modem/IoT/telefon dahil tüm cihazlarda aktif test "
                                   "yapar; en içten (veri) en dışa (modem) katmanlı rapor yazar. Yalnız kendi ev "
                                   "ağınızda çalışır (çıkış noktası MAC'ine bağlı); başka ağda reddedilir.")
    a.add_argument("--sifirla", action="store_true", help="otomatik denetim onayını geri al ve çık")
    a.set_defaults(f=k_ev)

    a = alt.add_parser("parola", parents=[ortak], help="zayıf/varsayılan parola denemesi (parola-dene yetkisi ister)",
                       description="Kayıtlı bir cihaz servisinde sınırlı, yavaş varsayılan parola çiftlerini dener; "
                                   "başarıyı maskeli kanıtla gösterir. Parola değeri rapora yazılmaz.")
    a.add_argument("servis", help="kayıtlı servis (ör. ssh://cihaz:22/ ya da http://cihaz:80/)")
    a.add_argument("--en-cok", type=int, default=20)
    a.add_argument("--gecikme", type=float, default=1.0)
    a.add_argument("--zaman-asimi", type=float, default=5.0)
    a.set_defaults(f=k_parola)

    a = alt.add_parser("komut", parents=[ortak], help="kayıtlı cihazda kimlik doğrulamalı komut (cihaz-komut yetkisi)",
                       description="SSH/Telnet ile cihaza bağlanıp komut çalıştırır. Parola yalnız ortam değişkeninden "
                                   "ya da 0600 dosyadan okunur. Tehlikeli komutlar --guclu ister.")
    ka = a.add_subparsers(dest="islem", required=True, metavar="islem")
    for isim, yardim in (("dene", "bağlantıyı dene"), ("bilgi", "sistem bilgisi topla"),
                         ("calistir", "komut çalıştır")):
        x = ka.add_parser(isim, parents=[ortak], help=yardim)
        x.add_argument("servis")
        x.add_argument("--kullanici", required=True)
        x.add_argument("--parola-ortam", help="parolayı taşıyan ortam değişkeni adı")
        x.add_argument("--parola-dosya", help="parolayı taşıyan 0600 dosya")
        if isim == "calistir":
            x.add_argument("--guclu", action="store_true", help="tehlikeli komutlara izin ver")
            x.add_argument("buyruk", nargs="*", help="-- <komut>")
    a.set_defaults(f=k_komut)

    a = alt.add_parser("onar", parents=[ortak], help="onarım ve yeni amaç planı (sikilastir, openwrt, ev-sunucusu, sunucu)",
                       description="Eski/güvensiz cihazı güvenli hale getirme ya da yeni amaçla kullanma planı; "
                                   "yedekle-uygula-geri al düzeni. Uygulama cihaz-komut yetkisi ister.")
    oa = a.add_subparsers(dest="islem", required=True, metavar="islem")
    x = oa.add_parser("plan", parents=[ortak], help="plan üret (cihaza bağlanmaz)")
    x.add_argument("servis")
    x.add_argument("--amac", required=True, choices=onar.AMACLAR)
    for isim, yardim in (("bilgi", "cihazdan bilgi topla"), ("uygula", "planı uygula (kuru ya da güçlü)")):
        x = oa.add_parser(isim, parents=[ortak], help=yardim)
        x.add_argument("servis")
        x.add_argument("--kullanici", required=True)
        x.add_argument("--parola-ortam")
        x.add_argument("--parola-dosya")
        if isim == "uygula":
            x.add_argument("--amac", required=True, choices=onar.AMACLAR)
            x.add_argument("--guclu", action="store_true")
            x.add_argument("--kuru", action="store_true")
    a.set_defaults(f=k_onar)

    a = alt.add_parser("kanit", parents=[ortak], help="kanıt: topla, listele, göster, doğrula",
                       description="Bulunan bir hedefin gerçekten erişilebilir olduğunu dosyayla kanıtlar: kamera karesi, "
                                   "VNC ekran görüntüsü, FTP/SMB dosya örneği, açık HTTP sayfası, Android yama/APK. "
                                   "Yalnız anonim (kimlik doğrulamasız) salt okunur erişim denenir; parola denemez.")
    ka = a.add_subparsers(dest="islem", required=True, metavar="islem")
    x = ka.add_parser("liste", parents=[ortak], help="kanıt kayıtları")
    x.add_argument("--tur")
    x.add_argument("--bulgu")
    x.add_argument("--kosu")
    x = ka.add_parser("goster", parents=[ortak], help="tek kanıt ve dosya yolu")
    x.add_argument("id")
    x = ka.add_parser("dogrula", parents=[ortak], help="kanıt dosyalarının sha256/boyutunu doğrula")
    x.add_argument("id", nargs="?")
    x = ka.add_parser("paketle", parents=[ortak], help="kanıtları çevrimdışı doğrulanabilir ZIP paketine koy")
    x.add_argument("id", nargs="*", help="kanıt kimlikleri (yoksa bütün kanıtlar)")
    x.add_argument("--cikti", help="paket dosyası yolu (varsayılan: kanıt depo/paket/P-xxxxxxxxxx.zip)")
    x = ka.add_parser("paket-dogrula", parents=[ortak], help="kanıt paketini açmadan doğrula (manifest, sha256, CRC)")
    x.add_argument("paket")
    x = ka.add_parser("topla", parents=[ortak], help="hedeften anonim kanıt topla (kamera/VNC/FTP/SMB/HTTP/Android)")
    x.add_argument("--host", help="IP adresi")
    x.add_argument("--cihaz", help="kayıtlı cihaz adı ya da numarası")
    x.add_argument("--port", type=int, action="append", default=[], help="port (yinelenebilir; yoksa açık portlar yoklanır)")
    x.add_argument("--usb", help="USB ile bağlı Android cihazın seri numarası")
    a.set_defaults(f=k_kanit)

    a = alt.add_parser("deney", parents=[ortak], help="deterministik web enjeksiyon oracle'ları (web-enjeksiyon yetkisi)",
                       description="Kayıtlı cihazın bildirilmiş web servisinde sınırlı, deterministik GET denemeleriyle "
                                   "SQLi / zamanlama / yansıma arar; veri değiştirmez, bulguyu kanıtla belgeler.")
    da = a.add_subparsers(dest="islem", required=True, metavar="islem")
    for isim, yardim in (("sqli", "SQL enjeksiyonu oracle'ı"), ("zamanlama", "zamanlama tabanlı oracle"),
                         ("batch", "yansıma / yük taraması")):
        x = da.add_parser(isim, parents=[ortak], help=yardim)
        x.add_argument("url")
        x.add_argument("--parametre", required=True)
        x.add_argument("--zaman-asimi", type=float, default=5.0)
        if isim in ("sqli", "zamanlama"):
            x.add_argument("--en-cok", type=int, default=deney.SINIR_DENEME if isim == "sqli" else deney.SINIR_ZAMANLAMA)
        if isim == "zamanlama":
            x.add_argument("--gecikme", type=float, default=1.0)
    a.set_defaults(f=k_deney)

    a = alt.add_parser("yeniden-test", parents=[ortak], help="bulguyu negatif kontrollü yeniden test et ve kaydet",
                       description="Bir bulgunun düzeltilip düzeltilmediğini orijinal kanıtı silmeden yeni kayıtla belgeler. "
                                   "'duzeltildi' için negatif kontrol zorunludur.")
    ya = a.add_subparsers(dest="islem", required=True, metavar="islem")
    x = ya.add_parser("degerlendir", parents=[ortak], help="tetikleyici ve kontrol sonucundan karar çıkar")
    x.add_argument("--tetiklendi", required=True, choices=("evet", "hayir"))
    x.add_argument("--kontrol", required=True, choices=("evet", "hayir", "yok"))
    x = ya.add_parser("kaydet", parents=[ortak], help="yeniden test kaydı yaz (isteğe bağlı kanıt dosyasıyla)")
    x.add_argument("bulgu_id")
    x.add_argument("--sonuc", choices=yeniden_test.SONUCLAR)
    x.add_argument("--tetiklendi", choices=("evet", "hayir"))
    x.add_argument("--kontrol", choices=("evet", "hayir", "yok"))
    x.add_argument("--ozet", default="")
    x.add_argument("--hedef", default="")
    x.add_argument("--dosya", help="kanıt olarak eklenecek metin dosyası")
    x = ya.add_parser("gecmis", parents=[ortak], help="bir bulgunun yeniden test geçmişi")
    x.add_argument("bulgu_id")
    x = ya.add_parser("rapor", parents=[ortak], help="yeniden test Markdown bölümü")
    x.add_argument("bulgu_id")
    a.set_defaults(f=k_yeniden_test)

    a = alt.add_parser("gurultu", parents=[ortak], help="hedef gürültü profili ve araç hız bayrakları",
                       description="Tarama hızını profille sınırlar (sessiz/dengeli/agresif); istenirse araç için "
                                   "önerilen hız bayraklarını gösterir.")
    a.add_argument("--profil", choices=tuple(gurultu.PROFILLER))
    a.add_argument("--arac", help="araç adı (ör. nmap, sqlmap, gobuster, ffuf, nuclei)")
    a.set_defaults(f=k_gurultu)

    a = alt.add_parser("katalog", parents=[ortak], help="güvenlik tekniği kataloğu (arama, kategori)")
    a.add_argument("arama", nargs="?")
    a.add_argument("--kategori", choices=katalog.KATEGORILER)
    a.set_defaults(f=k_katalog)

    a = alt.add_parser("oneri", parents=[ortak], help="serbest metin isteği katalogdaki komutlara eşle")
    a.add_argument("istek")
    a.add_argument("--uygula", action="store_true", help="en iyi eşleşen komutu çalıştır (kapsam/onay kuralları işler)")
    a.add_argument("--hedef", help="--uygula için URL, dizin ya da cihaz adı")
    a.add_argument("--parametre", help="sqlmap için parametre adı")
    a.set_defaults(f=k_oneri)

    a = alt.add_parser("operasyon", parents=[ortak], help="çok adımlı operasyon: yerel + USB + kod + istenirse ev ağı",
                       description="Birden çok hedefi tek koşuda toplar ve en içten (veri) en dışa (modem) katmanlı "
                                   "rapor yazar. Ağa dokunan tek adım --ag ile açılan ev ağıdır.")
    oa = a.add_subparsers(dest="islem", required=True, metavar="islem")
    x = oa.add_parser("baslat", parents=[ortak], help="operasyonu yürüt")
    x.add_argument("--dizin", action="append", help="kod taranacak dizin (yinelenebilir)")
    x.add_argument("--url", action="append", help="uzak sunucu/web hedefi URL'si (kapsamda olmalı; kesif)")
    x.add_argument("--dosya", action="append", help="denetlenecek ikili/APK/firmware dosyası (yinelenebilir)")
    x.add_argument("--ag", action="store_true", help="ev ağını da ekle (guvenlik ev onayı ister)")
    a.set_defaults(f=k_operasyon)

    a = alt.add_parser("usb", parents=[ortak], help="USB ile bağlı kendi telefon/tabletinin salt-okunur duruş denetimi",
                       description="USB ile bağlı kendi Android/iOS cihazının güvenlik duruşunu salt-okunur denetler "
                                   "(sürüm, güvenlik yaması, şifreleme, kablosuz hata ayıklama, parola kilidi). "
                                   "Sömürmez, parola denemez, ayar değiştirmez. adb/ideviceinfo gerekir.")
    a.set_defaults(f=k_usb)

    a = alt.add_parser("yerel", parents=[ortak], help="yerel makine denetimi")
    a.set_defaults(f=k_yerel)

    a = alt.add_parser("ikili", parents=[ortak], help="ikili dosya/APK/firmware denetimi (ELF korumaları, gömülü sır)",
                       description="Bir ikili dosyayı (ELF/PE/Mach-O), APK'yı ya da firmware imajını salt okunur denetler: "
                                   "ELF güvenlik özellikleri (PIE, NX, RELRO, canary), gömülü sır kalıpları, APK manifest "
                                   "ve kaynak taraması (jadx varsa), firmware imza taraması (binwalk varsa). Ağa çıkmaz.")
    a.add_argument("dosya")
    a.add_argument("--firmware", action="store_true", help="binwalk firmware taramasını zorla")
    a.set_defaults(f=k_ikili)

    a = alt.add_parser("veri", parents=[ortak], help="veri ve hesap katmanı: ev klasörü kimlik/anahtar/geçmiş denetimi",
                       description="Bu makinedeki ev klasöründe düz metin kimlik bilgileri, özel anahtar izinleri, "
                                   "geçmiş dosyalarında sır kalıpları ve ayar klasörü izinlerini salt okunur denetler. "
                                   "Ağa çıkmaz, sır değerini yazmaz, onay istemez.")
    a.set_defaults(f=k_veri)

    a = alt.add_parser("varlik", parents=[ortak], help="uzak varlık adaylarını yerel ayarlardan keşfet (ağa çıkmaz)")
    va = a.add_subparsers(dest="islem", required=True, metavar="islem")
    x = va.add_parser("kesfet", parents=[ortak], help="ssh/git/hosts ayarlarındaki uzak hedef adaylarını listele")
    x.add_argument("--dizin", action="append", help="git uzak adresleri taranacak dizin (yinelenebilir)")
    a.set_defaults(f=k_varlik)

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
    a.add_argument("--genel", action="store_true", help="son koşular ve yeniden bakılmamış eski açıklardan tek rapor")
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


def _durdur(*_):
    raise KeyboardInterrupt


def ana(argv=None) -> int:
    p = _ayristirici()
    args = p.parse_args(argv)
    if threading.current_thread() is threading.main_thread():
        # Araçlar ayrı oturumda çalışır; çağıran bu süreci sonlandırırsa tarama da kapansın.
        for ad in ("SIGTERM", "SIGHUP"):
            if hasattr(signal, ad) and signal.getsignal(getattr(signal, ad)) != signal.SIG_IGN:  # nohup
                signal.signal(getattr(signal, ad), _durdur)
    try:
        return args.f(args)
    except kapsam.KapsamHata as e:
        return _hata(f"kapsam bekçisi: {e}", 2)
    except (onay.OnayHata, sinir.SinirHata) as e:
        return _hata(str(e), 2)
    except (cihaz.CihazHata, yetki.YetkiHata, kurulum.KurulumHata) as e:
        return _hata(str(e))
    except denetim.DenetimHata as e:
        for h in e.hatalar[:30]:
            print(f"  - {h}", file=sys.stderr)
        if len(e.hatalar) > 30:
            print(f"  … {len(e.hatalar) - 30} hata daha", file=sys.stderr)
        return _hata(str(e))
    except kum.KumYok as e:
        return _hata(f"kum yok: {e}. Aday `dogrulama-gerekli` kalmalı (engel: işletim sistemi kumu yok)")
    except (araclar.AracHata, OSError, ValueError) as e:
        return _hata(str(e))
    except KeyboardInterrupt:
        return _hata("kesildi", 130)
