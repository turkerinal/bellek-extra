"""nmap XML çıktısı (-oX). Bulgu değil, cihaz/port envanteri döner."""

import xml.etree.ElementTree as ET


def gecerli(metin) -> bool:
    try:
        ET.fromstring(metin)
    except (ET.ParseError, TypeError, ValueError):
        return False
    return True


def envanter(metin):
    """Dönüş: [{"ip", "mac", "uretici", "ad", "durum", "portlar": [{"port", "proto", "durum", "servis",
    "urun", "surum", "betikler": {id: çıktı}}], "betikler": {id: çıktı}}]. Ana makine düzeyindeki SMB betikleri
    (hostscript) 445'e, o kapalıysa 139'a bağlanır; öteki ana makine betikleri cihazın kendi `betikler`inde kalır."""
    try:
        kok = ET.fromstring(metin)
    except (ET.ParseError, TypeError, ValueError):
        return []
    cihazlar = []
    for h in kok.iter("host"):
        durum = (h.find("status").get("state") if h.find("status") is not None else "up")
        c = {"ip": "", "mac": "", "uretici": "", "ad": "", "durum": durum, "portlar": [], "yanit": False}
        # -Pn ile kapalı cihaz da "up" görünür: açık ya da kapalı en az bir port yanıt vermiş olmalı.
        c["yanit"] = any(e.get("state") in ("open", "closed")
                         for e in (*h.findall("ports/port/state"), *h.findall("ports/extraports")))
        for a in h.findall("address"):
            tur = a.get("addrtype")
            if tur in ("ipv4", "ipv6") and not c["ip"]:
                c["ip"] = a.get("addr", "")
            elif tur == "mac":
                c["mac"] = (a.get("addr") or "").lower()
                c["uretici"] = a.get("vendor", "")
        ad = h.find("hostnames/hostname")
        if ad is not None:
            c["ad"] = ad.get("name", "")
        for p in h.findall("ports/port"):
            st = p.find("state")
            durum_p = st.get("state") if st is not None else ""
            if durum_p != "open":
                continue
            sv = p.find("service")
            betikler = {s.get("id"): (s.get("output") or "").strip() for s in p.findall("script")}
            c["portlar"].append({
                "port": int(p.get("portid", "0")), "proto": p.get("protocol", "tcp"), "durum": durum_p,
                "servis": sv.get("name", "") if sv is not None else "",
                "urun": sv.get("product", "") if sv is not None else "",
                "surum": sv.get("version", "") if sv is not None else "",
                "betikler": betikler})
        c["betikler"] = {s.get("id") or "": (s.get("output") or "").strip() for s in h.findall("hostscript/script")}
        smb = next((p for n in (445, 139) for p in c["portlar"] if (p["port"], p["proto"]) == (n, "tcp")), None)
        if smb:
            for ad_ in [a for a in c["betikler"] if a.startswith("smb")]:
                smb["betikler"][ad_] = c["betikler"].pop(ad_)
        if c["ip"]:
            cihazlar.append(c)
    return cihazlar
