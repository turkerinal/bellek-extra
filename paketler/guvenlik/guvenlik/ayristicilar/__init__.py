import re

from . import _ortak, bandit, gitleaks, gobuster, lynis, nikto, nmap, osv, sqlmap, testssl, zaproxy

AYRISTIRICILAR = {
    "gitleaks": gitleaks.ayristir,
    "osv-scanner": osv.ayristir,
    "bandit": bandit.ayristir,
    "nikto": nikto.ayristir,
    "testssl": testssl.ayristir,
    "zaproxy": zaproxy.ayristir,
    "sqlmap": sqlmap.ayristir,
    "gobuster": gobuster.ayristir,
    "lynis": lynis.ayristir,
}


JSON_ARACLARI = ("gitleaks", "osv-scanner", "bandit", "nikto", "testssl", "zaproxy")


def coz(arac, metin, hedef, kok=None, ham=""):
    if arac in JSON_ARACLARI and _ortak.json_coz(metin) is None:
        return [], True
    if arac == "sqlmap" and not re.search(r"injectable|injection point|is vulnerable", str(metin or "")):
        return [], True
    try:
        return AYRISTIRICILAR[arac](metin, hedef, kok=kok, ham=ham), False
    except Exception:
        return [], True


def ayristir(arac, metin, hedef, kok=None, ham=""):
    return coz(arac, metin, hedef, kok, ham)[0]
