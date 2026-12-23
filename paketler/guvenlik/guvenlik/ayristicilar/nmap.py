"""nmap XML çıktısı (-oX). Bulgu değil, cihaz/port envanteri döner."""

import xml.etree.ElementTree as ET


def gecerli(metin) -> bool:
    try:
        ET.fromstring(metin)
    except (ET.ParseError, TypeError, ValueError):
        return False
    return True


def _bakilamayan(h, onceki: set[int], acik: set[int]) -> list[int]:
    """Önceden açık olup şimdi ne açık ne kapalı yanıtı veren TCP portları. nmap çoğunluğu `extraports`ta toplar."""
    durum = {int(p.get("portid", "0")): p.find("state").get("state") for p in h.findall("ports/port")
             if p.get("protocol", "tcp") == "tcp" and p.find("state") is not None}
    toplu = [(e.get("state"), [r.get("ports") for r in e.findall("extrareasons")])
             for e in h.findall("ports/extraports")]

    def yanitsiz(port):
        if port in durum:
            return durum[port] != "closed"
        for d, listeler in toplu:
            if any(int(a) <= port <= int(b or a) for x in listeler for a, _, b in (
                    y.partition("-") for y in (x or "").split(",") if y)):
                return d != "closed"
        # Eski nmap toplu portların numarasını yazmaz: yanıtsız kalan varsa hangisi olduğu bilinmez.
        return any(d != "closed" and not (listeler and all(listeler)) for d, listeler in toplu)
    return sorted(p for p in onceki - acik if yanitsiz(p))


def envanter(metin, onceki: dict[str, set[int]] | None = None):
    """Dönüş: [{"ip", "mac", "uretici", "ad", "durum", "portlar": [{"port", "proto", "durum", "servis",
    "urun", "surum", "betikler": {id: çıktı}}], "betikler": {id: çıktı}}]. Ana makine düzeyindeki SMB betikleri
    (hostscript) 445'e, o kapalıysa 139'a bağlanır; öteki ana makine betikleri cihazın kendi `betikler`inde kalır.
    TLS içindeki serviste portta `tunel: "ssl"` da olur. `onceki` (ip -> önceden açık portlar) verilirse cihaza
    `bakilamayan_port` eklenir."""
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
            tunel = sv.get("tunnel", "") if sv is not None else ""
            c["portlar"].append({
                "port": int(p.get("portid", "0")), "proto": p.get("protocol", "tcp"), "durum": durum_p,
                "servis": sv.get("name", "") if sv is not None else "",
                "urun": sv.get("product", "") if sv is not None else "",
                "surum": sv.get("version", "") if sv is not None else "",
                "betikler": betikler, **({"tunel": tunel} if tunel else {})})
            if tunel == "ssl" and c["portlar"][-1]["servis"] == "http":
                c["portlar"][-1]["servis"] = "https"
        c["betikler"] = {s.get("id") or "": (s.get("output") or "").strip() for s in h.findall("hostscript/script")}
        smb = next((p for n in (445, 139) for p in c["portlar"] if (p["port"], p["proto"]) == (n, "tcp")), None)
        if smb:
            for ad_ in [a for a in c["betikler"] if a.startswith("smb")]:
                smb["betikler"][ad_] = c["betikler"].pop(ad_)
        if onceki is not None:
            c["bakilamayan_port"] = _bakilamayan(h, onceki.get(c["ip"], set()),
                                                 {p["port"] for p in c["portlar"] if p["proto"] == "tcp"})
        if c["ip"]:
            cihazlar.append(c)
    return cihazlar
