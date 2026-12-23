"""Her dış aracın ayrıştırıcısı: gerçekçi örnek çıktı, bozuk girdi, sır maskesi, göreli yol."""

import json
import unittest

from yardim import Temel

from guvenlik import ayristicilar
from guvenlik.ayristicilar import lynis, nmap, syft


def _ay(arac, veri, hedef="/kok", kok="/kok"):
    metin = veri if isinstance(veri, str) else json.dumps(veri)
    return ayristicilar.ayristir(arac, metin, hedef, kok=kok, ham="ham/x.json")


class BozukGirdi(Temel):
    def test_tum_ayristiricilar_bozuk_girdide_bos(self):
        for arac in ayristicilar.AYRISTIRICILAR:
            for metin in ("", "bu json değil", "{", "[]", "[1,2,3]", "<xml", '{"a": [null]}'):
                with self.subTest(arac=arac, metin=metin[:12]):
                    self.assertEqual(ayristicilar.ayristir(arac, metin, "/kok"), [])


class Gitleaks(Temel):
    def test_sir_maskelenir(self):
        b = _ay("gitleaks", [{"File": "/kok/src/a.py", "StartLine": 7, "Secret": "AKIA" "IOSFODNN7EXAMPLE",
                              "RuleID": "aws-access-token", "Description": "AWS", "Match": "aws_key = AKIA" "IOSFODNN7EXAMPLE",
                              "Commit": "abcdef1234567890"}])
        self.assertEqual(len(b), 1)
        self.assertEqual(b[0]["konum"], "src/a.py:7")
        self.assertEqual(b[0]["tur"], "sir")
        self.assertEqual(b[0]["ciddiyet"], "yuksek")
        self.assertIn("CWE-798", b[0]["kaynak"])
        self.assertNotIn("AKIA" "IOSFODNN7EXAMPLE", b[0]["kanit"])
        self.assertIn("AKIA…", b[0]["kanit"])
        self.assertIn("abcdef1234", b[0]["aciklama"])

    def test_satirsiz_ve_alanlar_eksik(self):
        b = _ay("gitleaks", [{}])
        self.assertEqual(len(b), 1)
        self.assertEqual(b[0]["konum"], "")


class Httpx(Temel):
    def _b(self, **ek):
        return _ay("httpx", {"url": "http://192.168.1.5", "status_code": 200, "webserver": "nginx/1.24.0",
                             "tech": ["PHP:8.1", "Nginx:1.24.0"], "title": "Panel", **ek},
                   hedef="http://192.168.1.5:80/")

    def test_tek_bilgi_bulgusu(self):
        b, = self._b()
        self.assertEqual((b["tur"], b["ciddiyet"], b["konum"]), ("web", "bilgi", "http://192.168.1.5:80/"))
        self.assertEqual(b["kanit"], "durum 200; sunucu: nginx/1.24.0; teknoloji: Nginx:1.24.0, PHP:8.1; başlık: Panel")

    def test_surum_degisince_parmak_izi_ayni(self):
        yeni = self._b(webserver="nginx/1.26.0", tech=None, title="Başka", status_code=302, location="/giris")
        self.assertEqual(self._b()[0]["parmak_izi"], yeni[0]["parmak_izi"])
        self.assertIn("yönlendirme: /giris", yeni[0]["kanit"])


class Trivy(Temel):
    ORNEK = {"Results": [
        {"Target": "/kok/requirements.txt",
         "Vulnerabilities": [{"VulnerabilityID": "CVE-2024-1", "PkgName": "django", "InstalledVersion": "4.0",
                              "FixedVersion": "4.0.1", "Severity": "HIGH", "Title": "XSS",
                              "CweIDs": ["CWE-79"], "PrimaryURL": "https://nvd/CVE-2024-1"}]},
        {"Target": "/kok/.env",
         "Secrets": [{"RuleID": "aws-key", "Title": "AWS Key", "Severity": "CRITICAL", "StartLine": 2,
                      "Match": "AKIA****", "Category": "AWS"}]},
        {"Target": "/kok/Dockerfile",
         "Misconfigurations": [
             {"ID": "DS002", "AVDID": "AVD-DS-0002", "Title": "root user", "Severity": "HIGH", "Status": "FAIL",
              "CauseMetadata": {"StartLine": 3}, "Resolution": "USER ekleyin", "Message": "root"},
             {"ID": "DS999", "Title": "geçti", "Status": "PASS"}]},
    ]}

    def test_uc_tur(self):
        b = _ay("trivy", self.ORNEK)
        turler = {x["tur"] for x in b}
        self.assertEqual(turler, {"bagimlilik", "sir", "yapilandirma"})
        self.assertEqual(len(b), 3)
        dep = next(x for x in b if x["tur"] == "bagimlilik")
        self.assertEqual(dep["ciddiyet"], "yuksek")
        self.assertEqual(dep["konum"], "requirements.txt")
        self.assertIn("CVE-2024-1", dep["kaynak"])
        self.assertIn("CWE-79", dep["kaynak"])
        self.assertIn("4.0.1", dep["oneri"])
        self.assertEqual(next(x for x in b if x["tur"] == "sir")["konum"], ".env:2")
        yap = next(x for x in b if x["tur"] == "yapilandirma")
        self.assertEqual(yap["konum"], "Dockerfile:3")
        self.assertEqual(yap["kural"], "AVD-DS-0002")

    def test_duzeltilmis_yok(self):
        b = _ay("trivy", {"Results": [{"Target": "a", "Vulnerabilities": [
            {"VulnerabilityID": "CVE-1", "PkgName": "x", "InstalledVersion": "1", "Severity": "LOW"}]}]})
        self.assertIn("düzeltilmiş sürüm yok", b[0]["oneri"].lower())

    def test_bos_sonuc(self):
        self.assertEqual(_ay("trivy", {"Results": []}), [])


class Osv(Temel):
    ORNEK = {"results": [{"source": {"path": "/kok/go.mod"}, "packages": [{
        "package": {"name": "golang.org/x/net", "version": "0.1.0", "ecosystem": "Go"},
        "vulnerabilities": [{"id": "GO-2024-1", "summary": "sorun", "aliases": ["CVE-2024-999"],
                             "database_specific": {"cwe_ids": ["CWE-400"]},
                             "affected": [{"package": {"name": "golang.org/x/net"},
                                           "ranges": [{"events": [{"introduced": "0"}, {"fixed": "0.7.0"}]}]}]}],
        "groups": [{"ids": ["GO-2024-1"], "max_severity": "8.2"}]}]}]}

    def test_grup_ve_cve(self):
        b = _ay("osv-scanner", self.ORNEK)
        self.assertEqual(len(b), 1)
        self.assertEqual(b[0]["ciddiyet"], "yuksek")
        self.assertIn("CVE-2024-999", b[0]["baslik"])
        self.assertIn("CWE-400", b[0]["kaynak"])
        self.assertIn("0.7.0", b[0]["oneri"])
        self.assertEqual(b[0]["konum"], "go.mod")

    def test_grupsuz(self):
        ornek = {"results": [{"packages": [{"package": {"name": "x", "version": "1"},
                                            "vulnerabilities": [{"id": "GHSA-1"}]}]}]}
        b = _ay("osv-scanner", ornek)
        self.assertEqual(len(b), 1)
        self.assertIn("GHSA-1", b[0]["baslik"])

    def test_db_ciddiyeti(self):
        ornek = {"results": [{"packages": [{"package": {"name": "x", "version": "1"},
                                            "vulnerabilities": [{"id": "OSV-1",
                                                                 "database_specific": {"severity": "LOW"}}]}]}]}
        self.assertEqual(_ay("osv-scanner", ornek)[0]["ciddiyet"], "dusuk")


class Semgrep(Temel):
    def test_bulgu(self):
        b = _ay("semgrep", {"results": [{"check_id": "py.sqli", "path": "/kok/a.py", "start": {"line": 12},
                                        "extra": {"severity": "ERROR", "message": "SQL", "lines": "cursor.execute(q)",
                                                  "metadata": {"cwe": ["CWE-89: SQL Injection"],
                                                               "references": ["https://a", "https://b", "https://c"],
                                                               "fix": "parametreli kullan"}}}]})
        self.assertEqual(len(b), 1)
        self.assertEqual(b[0]["ciddiyet"], "yuksek")
        self.assertEqual(b[0]["konum"], "a.py:12")
        self.assertIn("CWE-89", b[0]["kaynak"])
        self.assertEqual(len([k for k in b[0]["kaynak"] if k.startswith("http")]), 2)
        self.assertEqual(b[0]["oneri"], "parametreli kullan")

    def test_giris_kaniti_temizlenir(self):
        b = _ay("semgrep", {"results": [{"check_id": "x", "path": "a", "start": {"line": 1},
                                        "extra": {"severity": "INFO", "message": "m", "lines": "requires login"}}]})
        self.assertEqual(b[0]["kanit"], "")


class Bandit(Temel):
    def test_bulgu(self):
        b = _ay("bandit", {"results": [{"filename": "/kok/kod.py", "line_number": 5, "issue_severity": "HIGH",
                                       "issue_text": "os.system kullanımı", "test_id": "B605", "test_name": "shell",
                                       "issue_cwe": {"id": 78}, "code": "os.system(x)",
                                       "issue_confidence": "HIGH", "more_info": "https://bandit/B605"}]})
        self.assertEqual(b[0]["ciddiyet"], "yuksek")
        self.assertEqual(b[0]["konum"], "kod.py:5")
        self.assertIn("CWE-78", b[0]["kaynak"])
        self.assertIn("B605", b[0]["aciklama"])


class Syft(Temel):
    def test_ozet(self):
        o = syft.ozet(json.dumps({"artifacts": [{"type": "python"}, {"type": "python"}, {"type": "deb"}]}))
        self.assertEqual(o["paket"], 3)
        self.assertEqual(o["ekosistemler"], {"python": 2, "deb": 1})

    def test_bos(self):
        self.assertEqual(syft.ozet("bozuk")["paket"], 0)
        self.assertEqual(_ay("syft", {"artifacts": []}), [])


class Nikto(Temel):
    def test_onemli_ve_siramali(self):
        b = _ay("nikto", [{"host": "127.0.0.1", "port": 80, "vulnerabilities": [
            {"id": "1", "msg": "SQL injection found", "url": "/a?id=1", "method": "GET", "OSVDB": "123"},
            {"id": "2", "msg": "Server leaks version", "url": "/"},
        ]}])
        self.assertEqual(len(b), 2)
        self.assertEqual(b[0]["ciddiyet"], "orta")
        self.assertEqual(b[1]["ciddiyet"], "dusuk")
        self.assertEqual(b[0]["konum"], "127.0.0.1:80/a?id=1")
        self.assertIn("OSVDB-123", b[0]["kaynak"])

    def test_cve_kaynaktan(self):
        b = _ay("nikto", [{"host": "h", "port": 80, "vulnerabilities": [
            {"id": "1", "msg": "eski", "url": "/", "references": "CVE-2020-1234"}]}])
        self.assertIn("CVE-2020-1234", b[0]["kaynak"])


class Nuclei(Temel):
    def test_jsonl(self):
        satirlar = "\n".join([
            json.dumps({"template-id": "t1", "info": {"name": "Açık yönetim", "severity": "high",
                                                      "classification": {"cve-id": ["CVE-2024-2"],
                                                                         "cwe-id": ["CWE-306"]},
                                                      "reference": ["https://x"]},
                        "matched-at": "http://h/admin", "matcher-name": "kelime"}),
            json.dumps({"template-id": "t2", "info": {"name": "Bilgi", "severity": "info"},
                        "matched-at": "http://h/", "extracted-results": ["v1", "v2"]}),
            "bozuk satır"])
        b = ayristicilar.ayristir("nuclei", satirlar, "h", ham="ham/n")
        self.assertEqual(len(b), 2)
        self.assertEqual(b[0]["ciddiyet"], "yuksek")
        self.assertIn("CVE-2024-2", b[0]["kaynak"])
        self.assertEqual(b[1]["ciddiyet"], "bilgi")
        self.assertIn("v1", b[1]["kanit"])


class Testssl(Temel):
    def test_duz_liste_ve_ic_ice(self):
        veri = [{"id": "heartbleed", "severity": "HIGH", "finding": "VULNERABLE", "ip": "1.2.3.4/24", "port": "443",
                 "cve": "CVE-2014-0160", "cwe": "CWE-200"},
                {"id": "TLS1", "severity": "OK", "finding": "offered"},
                {"id": "scanTime", "severity": "INFO"},
                {"id": "nested", "children": [{"id": "cipher", "severity": "warn", "finding": "zayıf"}]}]
        b = _ay("testssl", veri)
        self.assertEqual(len(b), 2)
        self.assertEqual(b[0]["ciddiyet"], "yuksek")
        self.assertEqual(b[0]["konum"], "1.2.3.4:443")
        self.assertIn("CVE-2014-0160", b[0]["kaynak"])
        self.assertIn("CWE-200", b[0]["kaynak"])
        self.assertEqual(b[1]["kural"], "cipher")
        self.assertEqual(b[1]["ciddiyet"], "dusuk")


class Zaproxy(Temel):
    def test_uyari(self):
        b = _ay("zaproxy", {"site": [{"@name": "http://h", "alerts": [
            {"alert": "CSP yok", "pluginid": "10038", "alertRef": "10038-1", "riskcode": "2",
             "desc": "<p>Uzun <b>açıklama</b></p>", "solution": "<p>Ekle</p>", "cweid": "693",
             "reference": "https://a https://b", "count": "2",
             "instances": [{"uri": "http://h/x", "method": "GET", "param": "q", "evidence": "abc"}]}]}]})
        self.assertEqual(len(b), 1)
        self.assertEqual(b[0]["ciddiyet"], "orta")
        self.assertEqual(b[0]["konum"], "http://h/x")
        self.assertNotIn("<", b[0]["aciklama"])
        self.assertIn("CWE-693", b[0]["kaynak"])
        self.assertIn("2 örnek", b[0]["aciklama"])


class Sqlmap(Temel):
    def test_enjeksiyon(self):
        metin = """sqlmap identified the following injection point(s):
---
Parameter: id (GET)
    Type: boolean-based blind
    Title: AND boolean-based blind
    Payload: id=1 AND 1=1
---
Parameter: ad (POST)
    Type: UNION query
    Payload: ad=x UNION SELECT 1
---
"""
        b = _ay("sqlmap", metin)
        self.assertEqual(len(b), 2)
        self.assertEqual(b[0]["ciddiyet"], "kritik")
        self.assertIn("id", b[0]["baslik"])
        self.assertIn("CWE-89", b[0]["kaynak"])

    def test_enjeksiyon_yok(self):
        self.assertEqual(_ay("sqlmap", "no injection point"), [])


class Gobuster(Temel):
    def test_hassas_yol(self):
        metin = "\x1b[32m/.git/HEAD\x1b[0m (Status: 200) [Size: 21]\n/admin (Status: 403) [Size: 100]\n/rastgele (Status: 200)\n"
        b = _ay("gobuster", metin, hedef="http://h")
        self.assertEqual(len(b), 3)
        self.assertEqual(b[0]["konum"], "http://h/.git/HEAD")
        self.assertEqual(b[0]["ciddiyet"], "orta")
        self.assertEqual(b[1]["ciddiyet"], "dusuk")
        self.assertEqual(b[2]["ciddiyet"], "bilgi")


class Lynis(Temel):
    def test_uyari_ve_oneri(self):
        metin = """warning[]=SSH-7408|SSH root girişine izin veriyor|PermitRootLogin yes|PermitRootLogin no
suggestion[]=KRNL-6000|Çekirdek ayarı|-|sysctl -w x=1
other[]=X|y
"""
        b = _ay("lynis", metin)
        self.assertEqual(len(b), 2)
        self.assertEqual(b[0]["ciddiyet"], "orta")
        self.assertEqual(b[1]["ciddiyet"], "dusuk")
        self.assertEqual(b[0]["konum"], "yerel:SSH-7408")
        self.assertIn("https://cisofy.com/lynis/controls/SSH-7408/", b[0]["kaynak"])
        self.assertEqual(lynis.test_kimligi(b[0]), "SSH-7408")

    def test_calisan_ve_atlanan(self):
        self.assertEqual(lynis.calisan_testler("finish=true\ntests_executed=A-1|B-2|\ntests_skipped=C-3|\n"),
                         {"A-1", "B-2"})
        self.assertEqual(lynis.calisan_testler("warning[]=A-1|x\n"), set())
        gunluk = ("2026-01-01 00:00:00 Skip tests: C-3 D-4\n"
                  "2026-01-01 00:00:00 Upgrade test skipped (skip_upgrade_test)\n")
        self.assertEqual(lynis.atlanan_testler(gunluk), {"C-3", "D-4"})
        self.assertTrue(lynis.surum_sorgusu_kapali(gunluk))
        self.assertEqual((lynis.atlanan_testler(None), lynis.surum_sorgusu_kapali(None)), (set(), False))


class NmapEnvanter(Temel):
    XML = """<?xml version="1.0"?>
<nmaprun><host><status state="up"/>
  <address addr="192.168.1.5" addrtype="ipv4"/>
  <address addr="AA:BB:CC:DD:EE:FF" addrtype="mac" vendor="Vendor Inc"/>
  <hostnames><hostname name="nas.local"/></hostnames>
  <ports>
    <port protocol="tcp" portid="22"><state state="open"/>
      <service name="ssh" product="OpenSSH" version="9.6"/>
      <script id="ssh-hostkey" output="2048 aa:bb"/></port>
    <port protocol="tcp" portid="80"><state state="closed"/><service name="http"/></port>
  </ports></host>
  <host><status state="down"/></host>
</nmaprun>"""

    def test_cihaz_ve_port(self):
        c = nmap.envanter(self.XML)
        self.assertEqual(len(c), 1)
        self.assertEqual(c[0]["ip"], "192.168.1.5")
        self.assertEqual(c[0]["mac"], "aa:bb:cc:dd:ee:ff")
        self.assertEqual(c[0]["uretici"], "Vendor Inc")
        self.assertEqual(c[0]["ad"], "nas.local")
        self.assertEqual(len(c[0]["portlar"]), 1)
        p = c[0]["portlar"][0]
        self.assertEqual((p["port"], p["servis"], p["urun"], p["surum"]), (22, "ssh", "OpenSSH", "9.6"))
        self.assertEqual(p["betikler"], {"ssh-hostkey": "2048 aa:bb"})

    def test_bozuk_xml(self):
        self.assertEqual(nmap.envanter("<bozuk"), [])


if __name__ == "__main__":
    unittest.main()
