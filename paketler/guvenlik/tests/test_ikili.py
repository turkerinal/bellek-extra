"""İkili/APK/firmware denetimi: ELF korumaları, gömülü sır, manifest, dış araç sahteleri, CLI."""

import contextlib
import io
import json
import struct
import unittest
import zipfile
from pathlib import Path

from yardim import Temel

from guvenlik import cli, ikili, katalog, operasyon


def calistir(argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        kod = cli.ana(argv)
    return kod, out.getvalue(), err.getvalue()


PT_LOAD, PT_DYNAMIC, PT_INTERP, PT_GNU_STACK, PT_GNU_RELRO = 1, 2, 3, 0x6474E551, 0x6474E552


def _elf(e_type=2, phdrlar=(), ek=b"") -> bytes:
    """64-bit LE ELF: verilen (p_type, p_flags, veri) program başlıklarını yazar."""
    phnum = len(phdrlar)
    bas = 64 + 56 * phnum
    veri_ofs = bas
    ph = bytearray()
    icerik = bytearray()
    for p_type, p_flags, veri in phdrlar:
        ofs = veri_ofs + len(icerik) if veri is not None else 0
        ph += struct.pack("<IIQQQQQQ", p_type, p_flags, ofs, 0, 0, len(veri or b""), len(veri or b""), 8)
        if veri:
            icerik += veri
    ehdr = bytearray(b"\x7fELF" + bytes([2, 1, 1]) + b"\x00" * 9)
    ehdr += struct.pack("<HHIQQQIHHHHHH", e_type, 62, 1, 0, 64, 0, 0, 64, 56, phnum, 0, 0, 0)
    return bytes(ehdr + ph + icerik + ek)


WEAK = _elf(2, [(PT_LOAD, 7, b"A" * 16), (PT_GNU_STACK, 7, b"")])
STRONG = _elf(3, [(PT_INTERP, 4, b"/lib/ld.so\x00"), (PT_LOAD, 5, b"B" * 16), (PT_GNU_RELRO, 4, b""),
                  (PT_GNU_STACK, 6, b""),
                  (PT_DYNAMIC, 6, struct.pack("<QQ", 24, 1) + struct.pack("<QQ", 0, 0))],
              ek=b"__stack_chk_fail\x00")
NO_STACK = _elf(2, [(PT_LOAD, 5, b"C" * 16)])


class Elf(Temel):
    def test_zayif_elf_bulgulari(self):
        oz = ikili.elf_incele(WEAK)
        self.assertFalse(oz["pie"])
        self.assertFalse(oz["nx"])
        self.assertFalse(oz["relro"])
        kurallar = {b["kural"] for b in ikili.elf_bulgular(oz, "/x")}
        for k in ("ikili-elf-pie-yok", "ikili-elf-nx-yok", "ikili-elf-relro-yok", "ikili-elf-canary-yok",
                  "ikili-elf-rwx-segment"):
            self.assertIn(k, kurallar)
        for b in ikili.elf_bulgular(oz, "/x"):
            self.assertEqual(b["oneri"], "")

    def test_guclu_elf_temiz(self):
        oz = ikili.elf_incele(STRONG)
        self.assertTrue(oz["pie"] and oz["nx"] and oz["relro"] and oz["bind_now"] and oz["canary"])
        self.assertEqual(ikili.elf_bulgular(oz, "/x"), [])

    def test_gunu_stacksiz_elf(self):
        oz = ikili.elf_incele(NO_STACK)
        self.assertIsNone(oz["nx"])
        self.assertIn("ikili-elf-nx-belirsiz", {b["kural"] for b in ikili.elf_bulgular(oz, "/x")})

    def test_kismi_relro(self):
        veri = _elf(3, [(PT_INTERP, 4, b"/l\x00"), (PT_LOAD, 5, b"B"), (PT_GNU_RELRO, 4, b""),
                        (PT_GNU_STACK, 6, b""), (PT_DYNAMIC, 6, struct.pack("<QQ", 0, 0))],
                    ek=b"__stack_chk_fail")
        oz = ikili.elf_incele(veri)
        self.assertTrue(oz["relro"])
        self.assertFalse(oz["bind_now"])
        self.assertIn("ikili-elf-kismi-relro", {b["kural"] for b in ikili.elf_bulgular(oz, "/x")})

    def test_bozuk_veri(self):
        self.assertIsNone(ikili.elf_incele(b"\x7fELF"))
        self.assertIsNone(ikili.elf_incele(b"hello"))


class Gomulu(Temel):
    def test_sir_degeri_yazilmaz(self):
        sahte = "".join(chr(c) for c in (65, 75, 73, 65)) + "ABCDEFGHIJKLMNOP"
        icerik = b"\x00\x01" + sahte.encode() + b"\x00 https://api.ornek.invalid/v1 \x00"
        b, urller = ikili.gomulu_sirlar(icerik, "/x")
        kurallar = {x["kural"] for x in b}
        self.assertIn("ikili-gomulu-aws", kurallar)
        metin = json.dumps(b, ensure_ascii=False)
        self.assertNotIn(sahte, metin)
        self.assertTrue(any("api.ornek.invalid" in u for u in urller))

    def test_ozel_anahtar_ve_parola(self):
        icerik = b"-----BEGIN " + b"PRIVATE " + b"KEY-----\nparola=uzunbirparola123\n"
        kurallar = {x["kural"] for x in ikili.gomulu_sirlar(icerik, "/x")[0]}
        self.assertIn("ikili-gomulu-ozel-anahtar", kurallar)
        self.assertIn("ikili-gomulu-parola-atamasi", kurallar)


class TurkVeApk(Temel):
    def test_dosya_turu(self):
        p = self.ev / "a.bin"
        p.write_bytes(WEAK)
        self.assertEqual(ikili.dosya_turu(p), "elf")
        p.write_bytes(b"MZ" + b"\x00" * 10)
        self.assertEqual(ikili.dosya_turu(p), "pe")
        apk = self.ev / "a.apk"
        with zipfile.ZipFile(apk, "w") as z:
            z.writestr("AndroidManifest.xml", "x")
            z.writestr("classes.dex", "dex")
        self.assertEqual(ikili.dosya_turu(apk), "apk")

    def test_manifest_bulgulari(self):
        m = self.ev / "AndroidManifest.xml"
        m.write_text(
            '<manifest xmlns:android="http://schemas.android.com/apk/res/android" package="a.b">'
            '<application android:debuggable="true" android:usesCleartextTraffic="true" android:allowBackup="true">'
            '<activity android:name=".Main" android:exported="true"/>'
            '<service android:name=".Svc"><intent-filter/></service>'
            '<receiver android:name=".R" android:exported="false"/>'
            '</application></manifest>', encoding="utf-8")
        b = ikili.manifest_bulgular(m, "/a.apk")
        kurallar = {x["kural"] for x in b}
        self.assertIn("ikili-apk-debuggable", kurallar)
        self.assertIn("ikili-apk-cleartext", kurallar)
        self.assertIn("ikili-apk-yedekleme", kurallar)
        exported = [x for x in b if x["kural"] == "ikili-apk-exported"]
        self.assertEqual(len(exported), 2)
        kanit = " ".join(x["kanit"] for x in exported)
        self.assertIn("Main", kanit)
        self.assertIn("Svc", kanit)
        self.assertNotIn(".R", kanit)

    def test_apk_zip_sir_taramasi(self):
        sahte = "gh" + chr(112) + "_" + "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"
        apk = self.ev / "u.apk"
        with zipfile.ZipFile(apk, "w") as z:
            z.writestr("AndroidManifest.xml", "x")
            z.writestr("classes.dex", "kotlin\x00" + sahte + "\x00end")
        bilgi = ikili.tara(str(apk), False, ["ikili", str(apk)])
        from guvenlik import kosu as km
        liste = km.bulgular_oku(Path(bilgi["dizin"]))
        self.assertIn("ikili-gomulu-github", {x["kural"] for x in liste})
        self.assertNotIn(sahte, json.dumps(liste, ensure_ascii=False))

    def test_jadx_sahte_ile_manifest_ve_kaynak(self):
        # Sahte jadx: hazır çıktı ağacını -d dizinine kopyalar.
        kaynak = self.ev / "jadx-cikti"
        (kaynak / "resources").mkdir(parents=True)
        (kaynak / "sources" / "a").mkdir(parents=True)
        (kaynak / "resources" / "AndroidManifest.xml").write_text(
            '<manifest xmlns:android="http://schemas.android.com/apk/res/android" package="a.b">'
            '<application android:debuggable="true"/></manifest>', encoding="utf-8")
        sahte = "sk-" + "ABCDEFGHIJKLMNOPQRSTUVWXYZ012345"
        (kaynak / "sources" / "a" / "Api.java").write_text('String k = "' + sahte + '";', encoding="utf-8")
        self.betik("jadx", f"import shutil, sys\n"
                           f"out = sys.argv[sys.argv.index('-d') + 1]\n"
                           f"shutil.copytree({str(kaynak)!r}, out)\n", klasor=self.ev / "bin")
        self.path_ekle(self.ev / "bin")
        apk = self.ev / "u.apk"
        with zipfile.ZipFile(apk, "w") as z:
            z.writestr("AndroidManifest.xml", "x")
            z.writestr("classes.dex", "dex")
        bilgi = ikili.tara(str(apk), False, ["ikili", str(apk)])
        from guvenlik import kosu as km
        liste = km.bulgular_oku(Path(bilgi["dizin"]))
        kurallar = {x["kural"] for x in liste}
        self.assertIn("ikili-apk-debuggable", kurallar)
        self.assertIn("ikili-gomulu-api-anahtari", kurallar)
        self.assertNotIn(sahte, json.dumps(liste, ensure_ascii=False))

    def test_rizin_sahte(self):
        self.betik("rizin", 'import json, sys\n'
                            'cmd = sys.argv[sys.argv.index("-c") + 1]\n'
                            'if cmd == "iIj": print(json.dumps({"arch": "x86", "bits": 64, "os": "linux"}))\n'
                            'else: print(json.dumps([{"name": "system"}, {"name": "printf"}]))\n',
                   klasor=self.ev / "bin")
        self.path_ekle(self.ev / "bin")
        p = self.ev / "x.elf"
        p.write_bytes(STRONG)
        bilgi = ikili.tara(str(p), False, ["ikili", str(p)])
        from guvenlik import kosu as km
        liste = km.bulgular_oku(Path(bilgi["dizin"]))
        self.assertIn("ikili-tehlikeli-ithal", {x["kural"] for x in liste})
        self.assertEqual(bilgi["ek"]["rizin"].get("bits"), 64)

    def test_binwalk_sahte_firmware(self):
        self.betik("binwalk", 'import sys\nprint("DECIMAL HEXADECIMAL DESCRIPTION")\n'
                              'print("100 0x64 Squashfs filesystem, little endian")\n', klasor=self.ev / "bin")
        self.path_ekle(self.ev / "bin")
        p = self.ev / "fw.bin"
        p.write_bytes(b"\x00" * 32 + b"hsqs" + b"\x00" * 32)
        bilgi = ikili.tara(str(p), False, ["ikili", str(p)])
        from guvenlik import kosu as km
        liste = km.bulgular_oku(Path(bilgi["dizin"]))
        self.assertIn("ikili-firmware-imza|0x64", {x["kural"] for x in liste})
        self.assertEqual(bilgi["ek"]["binwalk_imza"], 1)
        # ELF'te --firmware yoksa binwalk çağrılmaz
        p2 = self.ev / "y.elf"
        p2.write_bytes(STRONG)
        bilgi2 = ikili.tara(str(p2), False, ["ikili", str(p2)])
        self.assertNotIn("binwalk_imza", bilgi2["ek"])

    def test_cli_ve_katalog(self):
        p = self.ev / "x.elf"
        p.write_bytes(WEAK)
        kod, out, _ = calistir(["ikili", str(p), "--json"])
        self.assertEqual(kod, 0, out)
        veri = json.loads(out)
        self.assertEqual(veri["ek"]["dosya_turu"], "elf")
        self.assertIn("ikili-elf-pie-yok", {b["kural"] for b in veri["bulgular"]})
        self.assertIn("ikili", {k["id"] for k in katalog.KATALOG})
        self.assertIn("ikili", [k["id"] for k in katalog.oneri("apk gizli anahtar analiz")["oneriler"]])
        kod, out, _ = calistir(["oneri", "elf ikili korumaları checksec", "--uygula", "--hedef", str(p), "--json"])
        self.assertEqual(kod, 0, out)

    def test_operasyon_ikili_adimi(self):
        p = operasyon.plan(None, False, None, [str(self.ev / "x.elf")])
        self.assertIn("ikili", [x["ad"] for x in p])


if __name__ == "__main__":
    unittest.main()
