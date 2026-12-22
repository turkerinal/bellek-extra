"""Yayımlanmış yeni motor sürümüne otomatik geçiş.

Mevcut motor komutları kullanılır, yeniden yazılmaz: `bellek guncelleme kontrol` (tek `git ls-remote`, yalnız
`vX.Y.Z` etiketleri) ve `bellek guncelleme uygula` (etikete ff-only ilerlet + update + doctor; duman testi düşerse
update kendisi geri alır). Burada yalnız tetik kuralı vardır:

- en çok `otomatik_guncelleme_aralik_saat` (6 sa) arayla; ağ hatasında 1 saat sonra yeniden, sessizce;
- yalnız uzaktaki en yeni etiket canlı sürümden SAYISAL olarak büyükse uygular; eşit/düşük/bozuk ise hiçbir şey yapmaz;
- force yok, geri sürüme düşme yok; başarısız bir sürüm yeni bir sürüm çıkana dek yeniden denenmez;
- başarıda ve başarısızlıkta kuyruğa tek kısa ileti; güncel/ağ yok/uydu cihazda sessiz."""

from __future__ import annotations

import json
import re

_SURUM = re.compile(r"^(\d{1,4})\.(\d{1,4})\.(\d{1,4})$")
HATA_BEKLEME = 3600.0


def _sayilar(s) -> tuple[int, int, int] | None:
    m = _SURUM.match(s) if isinstance(s, str) else None
    return tuple(int(x) for x in m.groups()) if m else None  # type: ignore[return-value]


def _json(metin: str):
    try:
        v = json.loads(metin)
    except ValueError:
        return None
    return v if isinstance(v, dict) else None


def calistir(durum: dict, ayar: dict, calis, canli_surum, saat: float, motor_olc=None) -> None:
    """`calis(arglar, cwd, sure)` -> (rc, out, err); `canli_surum()` -> canlı motor VERSION metni ya da None."""
    if not ayar.get("otomatik_guncelleme", False):
        return
    kayit = durum.setdefault("otoguncelle", {})
    if saat < float(kayit.get("sonraki", 0)):
        return
    aralik = float(ayar.get("otomatik_guncelleme_aralik_saat", 6)) * 3600
    kayit["sonraki"] = saat + aralik
    canli = canli_surum()
    if _sayilar(canli) is None:
        return
    vault = ayar["vault"]
    bellek = f"{vault}/bellek"
    rc, out, _ = calis([bellek, "guncelleme", "kontrol", "--json"], vault, 60)
    v = _json(out) if rc == 0 else None
    if not v or not v.get("yapildi") or not v.get("en_yeni"):
        kayit["sonraki"] = saat + HATA_BEKLEME  # ağ yok/kapalı/etiket yok: sessiz, mevcut sürüm bozulmaz
        return
    yeni = v["en_yeni"]
    if _sayilar(yeni) is None or _sayilar(yeni) <= _sayilar(canli):
        return
    onceki = kayit.get("basarisiz")
    if onceki and _sayilar(onceki) is not None and _sayilar(yeni) <= _sayilar(onceki):
        return  # bu sürüm zaten denendi ve düştü; daha yeni çıkana dek elle ilgilenilir
    rc, out, _ = calis([bellek, "guncelleme", "uygula", "--json"], vault, 1500)
    s = _json(out)
    if s and any(a.get("adim") == "rol" for a in s.get("adimlar", []) if isinstance(a, dict)):
        return  # uydu cihaz: motoru yönetici günceller, yeni motor senkronla gelir
    if rc == 0 and s and s.get("tamam") is True:
        kayit.pop("basarisiz", None)
        durum["kuyruk"].append(f"Otomatik güncelleme: motor {canli} → {yeni} (uygula + doctor tamam).")
        taban = durum.get("surumler", {})
        if motor_olc and taban.get("motor"):
            try:  # aynı değişikliği sürüm izleyici ikinci kez haber vermesin
                m = motor_olc()
                if m.get("surum") == yeni and m.get("kimlik"):
                    taban["motor"] = {"surum": m["surum"], "kimlik": m["kimlik"]}
            except Exception:  # noqa: BLE001 - yalnız tekrar haberi engeli; başarısız olursa izleyici haber verir
                pass
        return
    kayit["basarisiz"] = yeni
    durum["kuyruk"].append(
        f"Otomatik güncelleme BAŞARISIZ: motor {canli} → {yeni}. Duman testi düşerse update kendisi geri alır; "
        f"canlı sürüm kontrol edilmeli (`./bellek --version`, `./bellek guncelleme uygula`). Bu sürüm için yeniden "
        "denenmeyecek.")


def ek_paketler(durum: dict, ayar: dict, calis, saat: float) -> None:
    """Yüklü ek paketlerin kendiliğinden güncellenmesi: karar, yedek, geri alma, servis yeniden başlatma ve ileti
    sürümü motorun `bellek extra otomatik` komutundadır; burada yalnız tetik vardır (en çok `ek_paket_aralik_saat`,
    varsayılan 1 sa; ağ yoksa motor sessiz atlar). Motorun döndürdüğü iletiler (sürüm başına bir kez) kuyruğa girer.
    Başarısızlıkta motor çıkış 1 verir ama iletiyi yine döndürür; bu yüzden çıktı çıkış koduna bakılmadan okunur."""
    if not ayar.get("ek_paket_guncelleme", True):
        return
    kayit = durum.setdefault("otoguncelle", {})
    if saat < float(kayit.get("ek_sonraki", 0)):
        return
    kayit["ek_sonraki"] = saat + float(ayar.get("ek_paket_aralik_saat", 1)) * 3600
    vault = ayar["vault"]
    _, out, _ = calis([f"{vault}/bellek", "extra", "otomatik", "--json"], vault, 1500)
    v = _json(out)
    if not v:
        return
    for m in v.get("mesajlar") or []:
        if isinstance(m, str) and m.strip():
            durum["kuyruk"].append(m.strip()[:600])
