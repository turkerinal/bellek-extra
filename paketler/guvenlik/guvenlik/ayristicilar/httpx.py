"""ProjectDiscovery httpx JSONL çıktısı (-json): sunucu, teknolojiler ve sayfa başlığı tek bilgi bulgusudur."""

from .. import bulgu
from ._ortak import jsonl_coz, liste


def ayristir(metin, hedef, kok=None, ham=""):
    for k in jsonl_coz(metin):
        durum = k.get("status_code")
        if not isinstance(durum, int) or not durum or k.get("failed"):
            continue
        parcalar = [f"durum {durum}"]
        for ad, deger in (("sunucu", k.get("webserver")),
                          ("teknoloji", ", ".join(sorted(str(t) for t in liste(k.get("tech")) if t))),
                          ("başlık", k.get("title")), ("yönlendirme", k.get("location"))):
            if deger:
                parcalar.append(f"{ad}: {bulgu.bilinen_sirlari_maskele(deger)}")
        # Kural ve konum sabit: sürüm ya da başlık değişince parmak izi değişmez.
        return [bulgu.yeni("httpx", "web", "bilgi", "Web sunucusu ve teknolojileri", hedef, hedef, kural="web-kimligi",
                           aciklama="Sunucunun kendini nasıl tanıttığı; tek başına zafiyet değildir.",
                           kanit="; ".join(parcalar),
                           oneri="Sürüm bilgisini yanıtlardan kaldırın ve bileşenleri güncel tutun.", ham=ham)]
    return []
