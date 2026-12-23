"""nikto JSON çıktısı (-Format json)."""

import re

from .. import bulgu
from ._ortak import json_coz, liste

ONEMLI = re.compile(r"xss|sql|inject|traversal|remote|rce|backup|password|parola|default|\.git|\.env|phpinfo|"
                    r"shell|upload|admin", re.I)


def ayristir(metin, hedef, kok=None, ham=""):
    veri = json_coz(metin)
    if isinstance(veri, dict):
        veri = [veri]
    if not isinstance(veri, list):
        return []
    sonuc = []
    for site in veri:
        if not isinstance(site, dict):
            continue
        taban = f"{site.get('host') or site.get('ip') or ''}:{site.get('port', '')}".strip(":")
        for v in liste(site.get("vulnerabilities")):
            if not isinstance(v, dict) or v.get("id") == "FAIL":  # FAIL: hedefe bağlanamadı
                continue
            msg = str(v.get("msg", ""))
            url = str(v.get("url", ""))
            vid = str(v.get("id") or v.get("OSVDB") or "nikto")
            ciddiyet = "orta" if ONEMLI.search(msg + " " + url) else bulgu.ciddiyet_esle("nikto", "")
            kaynak = [f"OSVDB-{v['OSVDB']}" if v.get("OSVDB") not in (None, "", "0", 0) else "",
                      *re.findall(r"CVE-\d{4}-\d+", msg + " " + str(v.get("references", "")))]
            sonuc.append(bulgu.yeni(
                "nikto", "web", ciddiyet, bulgu.kisalt(msg or vid, 160), f"{taban}{url}", hedef,
                kural=f"{vid}|{url}", aciklama=msg, kanit=f"{v.get('method', 'GET')} {url}",
                oneri="Bulguyu elle doğrulayın; gereksiz dosya/uç noktaları kaldırın, sunucu sürümünü güncelleyin.",
                kaynak=kaynak, ham=ham))
    return sonuc
