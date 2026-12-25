"""Canlı akış pompası, son-kare tutucu, iş parçacığı güvenliği, kafessiz kip ve yeniden bağlanma testleri."""

import base64
import hashlib
import json
import os
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from surucu import canli, kafes, tarayici as T

JPEG_ORNEK = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00\xff\xd9"


def _ws_sunucu_cerceve(opcode: int, veri: bytes) -> bytes:
    """Sunucudan istemciye maskesiz RFC 6455 çerçevesi."""
    uz = len(veri)
    bas = bytearray([0x80 | (opcode & 0x0F)])
    if uz < 126:
        bas.append(uz)
    elif uz < 65536:
        bas.append(126)
        bas.extend(struct.pack("!H", uz))
    else:
        bas.append(127)
        bas.extend(struct.pack("!Q", uz))
    return bytes(bas) + veri


def _ws_istemci_cerceve_oku(s: socket.socket) -> tuple[int, bytes] | None:
    """İstemciden gelen maskeli tek RFC 6455 çerçevesini okur."""
    def oku_tam(n):
        buf = bytearray()
        while len(buf) < n:
            p = s.recv(n - len(buf))
            if not p:
                return None
            buf.extend(p)
        return bytes(buf)

    h = oku_tam(2)
    if h is None:
        return None
    op = h[0] & 0x0F
    masked = (h[1] & 0x80) != 0
    uz = h[1] & 0x7F
    if uz == 126:
        b = oku_tam(2)
        if b is None:
            return None
        uz = struct.unpack("!H", b)[0]
    elif uz == 127:
        b = oku_tam(8)
        if b is None:
            return None
        uz = struct.unpack("!Q", b)[0]
    mask = oku_tam(4) if masked else b""
    if mask is None:
        return None
    veri = oku_tam(uz) if uz else b""
    if veri is None:
        return None
    if masked:
        veri = bytes(b ^ mask[i & 3] for i, b in enumerate(veri))
    return op, veri


class SahteWsSunucu:
    """Test için yerel 127.0.0.1 RFC 6455 sunucusu; gelen her isteği ve istemci çerçevesini kaydeder."""

    def __init__(self, mesajlar: list[tuple[int, bytes]], *, aralik: float = 0.0, bekle: float = 0.0):
        self.mesajlar = mesajlar
        self.aralik = aralik
        self.bekle = bekle
        self.istek_yolu = ""
        self.gelen_basliklar: dict[str, str] = {}
        self.gelen_cerceveler: list[tuple[int, bytes]] = []
        self.kapandi = threading.Event()
        self._dur = threading.Event()
        self._srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._srv.bind(("127.0.0.1", 0))
        self._srv.listen(4)
        self.port = self._srv.getsockname()[1]
        self._ip = threading.Thread(target=self._calis, daemon=True)
        self._ip.start()

    def _calis(self) -> None:
        self._srv.settimeout(5.0)
        try:
            c, _ = self._srv.accept()
        except OSError:
            return
        try:
            c.settimeout(5.0)
            bas = b""
            while b"\r\n\r\n" not in bas:
                p = c.recv(4096)
                if not p:
                    return
                bas += p
            satirlar = bas.partition(b"\r\n\r\n")[0].decode("latin-1").split("\r\n")
            self.istek_yolu = satirlar[0].split(" ")[1]
            self.gelen_basliklar = {k.strip().lower(): v.strip() for ln in satirlar[1:] if ":" in ln
                                    for k, _, v in [ln.partition(":")]}
            anahtar = self.gelen_basliklar["sec-websocket-key"]
            kabul = base64.b64encode(hashlib.sha1((anahtar + canli._WS_GUID).encode("ascii")).digest()).decode("ascii")
            c.sendall((
                "HTTP/1.1 101 Switching Protocols\r\n"
                "Upgrade: websocket\r\n"
                "Connection: Upgrade\r\n"
                f"Sec-WebSocket-Accept: {kabul}\r\n\r\n"
            ).encode("ascii"))

            def okuyucu():
                c.settimeout(0.3)
                while not self._dur.is_set():
                    try:
                        r = _ws_istemci_cerceve_oku(c)
                    except (TimeoutError, BlockingIOError):
                        continue
                    except OSError:
                        break
                    if r is None:
                        break
                    self.gelen_cerceveler.append(r)
                    if r[0] == 0x8:
                        break
                self.kapandi.set()

            ok = threading.Thread(target=okuyucu, daemon=True)
            ok.start()
            for op, veri in self.mesajlar:
                if self._dur.is_set():
                    break
                c.sendall(_ws_sunucu_cerceve(op, veri))
                if self.aralik > 0:
                    time.sleep(self.aralik)
            if self.bekle > 0:
                self.kapandi.wait(self.bekle)
            else:
                try:
                    c.sendall(_ws_sunucu_cerceve(0x8, b""))
                except OSError:
                    pass
                ok.join(timeout=2.0)
        except OSError:
            pass
        finally:
            try:
                c.close()
            except OSError:
                pass
            self.kapandi.set()

    def kapat(self) -> None:
        self._dur.set()
        try:
            self._srv.close()
        except OSError:
            pass
        self._ip.join(timeout=2.0)


@unittest.skipIf(os.name == "nt", "kafes ve socketpair POSIX testleri")
class PompaTesti(unittest.TestCase):
    def _pompa_baslat(self, port: int, fps: int = 5):
        oku, yaz = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
        p = subprocess.Popen(
            [sys.executable, "-I", "-S", "-", "pompa", str(yaz.fileno()), str(port), str(fps)],
            pass_fds=(yaz.fileno(),), stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
        )
        yaz.close()
        assert p.stdin is not None
        p.stdin.write(canli._KAYNAK)
        p.stdin.close()
        return p, oku

    def _kareleri_oku(self, oku: socket.socket, *, sure: float = 5.0) -> list[bytes]:
        oku.settimeout(sure)
        sonuc = []
        try:
            while True:
                bas = canli._soket_oku_tam(oku, 4)
                uz = struct.unpack("!I", bas)[0]
                sonuc.append(canli._soket_oku_tam(oku, uz))
        except (EOFError, OSError):
            pass
        return sonuc

    def test_yalniz_gecerli_jpeg_gecer_ve_ws_yazimi_salt_okunur(self):
        b64_ok = base64.b64encode(JPEG_ORNEK + b"\x01").decode("ascii")
        b64_png = base64.b64encode(b"\x89PNG\r\n\x1a\n1234").decode("ascii")
        b64_buyuk = base64.b64encode(b"\xff\xd8\xff" + b"A" * (canli.KARE_TAVANI + 10)).decode("ascii")
        b64_ok2 = base64.b64encode(JPEG_ORNEK + b"\x02").decode("ascii")
        mesajlar = [
            (0x1, json.dumps({"type": "status", "enabled": True}).encode()),
            (0x1, json.dumps({"type": "tabs", "tabs": []}).encode()),
            (0x1, json.dumps({"type": "console", "text": "gizli"}).encode()),
            (0x9, b"ping-veri"),  # ping -> pong
            (0x1, json.dumps({"type": "frame", "seq": 1, "data": b64_png}).encode()),    # PNG -> ret
            (0x1, json.dumps({"type": "frame", "seq": 2, "data": "!!!bozuk!!!"}).encode()),  # bozuk base64 -> ret
            (0x1, json.dumps({"type": "frame", "seq": 3, "data": b64_buyuk}).encode()),  # >2 MiB -> ret
            (0x1, json.dumps({"type": "frame", "seq": 4, "data": b64_ok}).encode()),     # geçerli #1
            (0x1, json.dumps({"type": "frame", "seq": 5, "data": b64_ok2}).encode()),    # geçerli #2 (0.25s sonra)
        ]
        ws = SahteWsSunucu(mesajlar, aralik=0.25)
        self.addCleanup(ws.kapat)
        p, oku = self._pompa_baslat(ws.port, fps=5)
        self.addCleanup(oku.close)
        kareler = self._kareleri_oku(oku, sure=8.0)
        p.wait(timeout=5)
        err = p.stderr.read().decode("utf-8", "replace")
        p.stderr.close()

        self.assertEqual(p.returncode, 0, err)
        self.assertEqual(ws.istek_yolu, "/?pacing=ack&maxFps=5")
        self.assertNotIn("origin", ws.gelen_basliklar)
        self.assertEqual(kareler, [JPEG_ORNEK + b"\x01", JPEG_ORNEK + b"\x02"])
        # WebSocket'e yalnız pong, ack ve close yazılmış olmalı
        ponglar = [v for op, v in ws.gelen_cerceveler if op == 0xA]
        self.assertIn(b"ping-veri", ponglar)
        for op, v in ws.gelen_cerceveler:
            self.assertIn(op, (0x1, 0x8, 0xA), f"beklenmeyen opcode: {op}")
            if op == 0x1:
                m = json.loads(v.decode("utf-8"))
                self.assertEqual(set(m), {"type", "seq"})
                self.assertEqual(m["type"], "ack")

    def test_en_cok_5_fps_siniri(self):
        b64 = base64.b64encode(JPEG_ORNEK).decode("ascii")
        mesajlar = [(0x1, json.dumps({"type": "frame", "seq": i, "data": b64}).encode()) for i in range(1, 26)]
        ws = SahteWsSunucu(mesajlar, aralik=0.01)  # 25 kare ~0.25 sn içinde
        self.addCleanup(ws.kapat)
        p, oku = self._pompa_baslat(ws.port, fps=5)
        self.addCleanup(oku.close)
        kareler = self._kareleri_oku(oku, sure=5.0)
        p.wait(timeout=5)
        p.stderr.close()
        self.assertGreaterEqual(len(kareler), 1)
        self.assertLessEqual(len(kareler), 3, f"0.25 sn içinde en çok 2-3 kare geçmeli, gelen: {len(kareler)}")

    def test_hiz_sinirina_takilan_son_kare_kaybolmaz(self):
        kareler = [JPEG_ORNEK + bytes([i]) for i in range(1, 6)]
        mesajlar = [(0x1, json.dumps({"type": "frame", "seq": i, "data": base64.b64encode(k).decode("ascii")}).encode())
                    for i, k in enumerate(kareler, 1)]
        ws = SahteWsSunucu(mesajlar, bekle=10.0)  # hepsi birden gelir, sonra sayfa durağan
        self.addCleanup(ws.kapat)
        p, oku = self._pompa_baslat(ws.port, fps=5)
        gelen = self._kareleri_oku(oku, sure=1.5)
        oku.close()
        p.wait(timeout=5)
        p.stderr.close()
        self.assertEqual(gelen[-1], kareler[-1])
        self.assertLessEqual(len(gelen), 3)

    def test_ana_uc_kapaninca_pompa_cikar_ve_disaridan_veri_gitmez(self):
        b64 = base64.b64encode(JPEG_ORNEK).decode("ascii")
        ws = SahteWsSunucu([(0x1, json.dumps({"type": "frame", "seq": 1, "data": b64}).encode())], bekle=10.0)
        self.addCleanup(ws.kapat)
        p, oku = self._pompa_baslat(ws.port, fps=5)
        akis = canli.CanliAkis()
        akis.bagla(oku)
        self.addCleanup(akis.durdur)
        # Ana süreç pompaya yazamaz (SHUT_WR)
        with self.assertRaises(OSError):
            oku.sendall(b"x")
        son = time.monotonic() + 5.0
        while time.monotonic() < son and akis.kare() is None:
            time.sleep(0.05)
        self.assertIsNotNone(akis.kare())
        akis.durdur()
        p.wait(timeout=3.0)
        p.stderr.close()
        self.assertEqual(p.returncode, 0)
        self.assertTrue(ws.kapandi.wait(2.0))

    def test_canli_akis_yalniz_son_kareyi_tutar_ve_kuyruk_buyumez(self):
        oku, yaz = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
        akis = canli.CanliAkis()
        akis.bagla(oku)
        self.addCleanup(akis.durdur)
        try:
            for i in range(1, 51):
                k = JPEG_ORNEK + f"-{i:03d}".encode()
                yaz.sendall(struct.pack("!I", len(k)) + k)
            # Geçersiz JPEG atlanır, son geçerli kare bozulmaz
            yaz.sendall(struct.pack("!I", 6) + b"NOTJPG")
            son = time.monotonic() + 3.0
            while time.monotonic() < son:
                el = akis.kare()
                if el and el[0] == 50:
                    break
                time.sleep(0.02)
            el = akis.kare()
            self.assertIsNotNone(el)
            self.assertEqual(el[0], 50)
            self.assertTrue(el[1].endswith(b"-050"))
        finally:
            yaz.close()

    def test_canli_akis_tavan_asan_kareyi_keser(self):
        oku, yaz = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
        akis = canli.CanliAkis()
        akis.bagla(oku)
        self.addCleanup(akis.durdur)
        try:
            yaz.sendall(struct.pack("!I", canli.KARE_TAVANI + 1))
            son = time.monotonic() + 2.0
            while time.monotonic() < son and akis.aktif:
                time.sleep(0.02)
            self.assertFalse(akis.aktif)
            self.assertIsNone(akis.kare())
        finally:
            yaz.close()


@unittest.skipIf(os.name == "nt", "Windows'ta kapalı")
class TarayiciCanliBirimTesti(unittest.TestCase):
    def test_politikada_stream_sabit_izinli(self):
        allow = set(T._POLITIKA["allow"])
        self.assertTrue({"stream_enable", "stream_status", "stream_disable"} <= allow)

    def test_kafessiz_kipte_goruntu_hic_acilmaz(self):
        with tempfile.TemporaryDirectory() as td:
            kok = Path(td) / "k"
            kok.mkdir()
            (kok / "ev").mkdir()
            k = kafes.Kafes(str(kok), {"PATH": "/usr/bin:/bin"}, 30, ayrik=False)
            self.addCleanup(k.kapat)
            with self.assertRaises(kafes.KafesHatasi):
                k.akis_baslat(9999, canli._KAYNAK)

        t = T.Tarayici(["iyi.com"])
        t._kafes = mock.Mock(ayrik=False)
        t._acik = True
        t._bitis = time.monotonic() + 60
        t._canli_komut = mock.Mock(side_effect=AssertionError("kafessiz kipte stream çağrılmamalı"))
        self.assertFalse(t.ag_kafesi)
        self.assertFalse(t.canli_baslat())
        t._canli_komut.assert_not_called()

    def test_canli_baslat_izin_politikasini_yazmaz_ve_kilitle_siralar(self):
        t = T.Tarayici(["iyi.com"])
        t._acik = True
        t._bitis = time.monotonic() + 60
        oku, yaz = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
        self.addCleanup(yaz.close)
        k = mock.Mock(ayrik=True)
        k.akis_baslat.return_value = oku
        t._kafes = k
        t._politika_yaz = mock.Mock(side_effect=AssertionError("_politika_yaz başka iş parçacığından yazılmamalı"))

        cagrilar = []
        def sahte_komut(*arg):
            with t._komut_kilit:
                cagrilar.append(arg)
                if arg == ("stream", "enable"):
                    return {"port": 43210, "enabled": True}
                if arg == ("stream", "status"):
                    return {"port": 43210, "enabled": True}
                return {}
        t._canli_komut = sahte_komut

        sonuc = []
        th = threading.Thread(target=lambda: sonuc.append(t.canli_baslat()))
        th.start()
        th.join(timeout=5)
        self.assertEqual(sonuc, [True])
        self.assertIn(("stream", "enable"), cagrilar)
        self.assertIn(("stream", "status"), cagrilar)
        k.akis_baslat.assert_called_once_with(43210, canli._KAYNAK, fps=canli.AZAMI_FPS)

        yaz.sendall(struct.pack("!I", len(JPEG_ORNEK)) + JPEG_ORNEK)
        son = time.monotonic() + 2.0
        while time.monotonic() < son and t.canli_kare() is None:
            time.sleep(0.02)
        self.assertEqual(t.canli_kare(), (1, JPEG_ORNEK))

        t.canli_durdur()
        self.assertIn(("stream", "disable"), cagrilar)
        k.akis_durdur.assert_called_once()
        t._politika_yaz.assert_not_called()

    def test_kilitlenip_yeniden_acilinca_kendiliginden_yeniden_baglanir(self):
        t = T.Tarayici(["iyi.com"])
        t._bitis = time.monotonic() + 60
        t._son_ag_kafesi = True
        oku1, yaz1 = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
        oku2, yaz2 = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
        self.addCleanup(yaz1.close)
        self.addCleanup(yaz2.close)
        k1 = mock.Mock(ayrik=True)
        k1.akis_baslat.return_value = oku1
        k2 = mock.Mock(ayrik=True)
        k2.akis_baslat.return_value = oku2
        t._kafes = k1
        t._acik = True
        t._vekil = mock.Mock(engellenen=[], asildi=False)
        t._calis = mock.Mock(side_effect=lambda *a, sure=None: (
            {"port": 44444, "enabled": True} if a[:1] == ("stream",) else {}
        ))
        t._canli_komut = t._calis
        self.assertTrue(t.canli_baslat())
        # Kilitlenme: _durdur çalışır, ama _canli_istendi korunur
        with mock.patch.object(kafes, "surecleri_oldur"):
            t._durdur()
        self.assertTrue(t._canli_istendi)
        self.assertIsNone(t._kafes)
        # Sonraki _hazirla yeni kafesi açar ve canlı akışı kendiliğinden yeniden bağlar
        def sahte_baslat():
            t._kafes = k2
            t._vekil = mock.Mock(engellenen=[], asildi=False)
            t._son_ag_kafesi = True
            t._acik = False
        t._baslat = sahte_baslat
        t._hazirla()
        k2.akis_baslat.assert_called_once_with(44444, canli._KAYNAK, fps=canli.AZAMI_FPS)
        yaz2.sendall(struct.pack("!I", len(JPEG_ORNEK)) + JPEG_ORNEK)
        son = time.monotonic() + 2.0
        while time.monotonic() < son and t.canli_kare() is None:
            time.sleep(0.02)
        self.assertIsNotNone(t.canli_kare())
        t.canli_durdur()

    def test_is_surerken_kopan_akis_sonraki_sayfada_sinirli_sayida_yeniden_baglanir(self):
        t = T.Tarayici(["iyi.com"])
        t._bitis, t._kafes, t._acik = time.monotonic() + 60, mock.Mock(ayrik=True), True
        t._canli_bagla = mock.Mock(return_value=False)
        t._hazirla()
        t._canli_bagla.assert_not_called()  # izleyen yok
        t._canli_istendi = True
        for _ in range(5):
            t._hazirla()
        self.assertEqual(t._canli_bagla.call_count, 3)

    def test_onay_beklerken_baglanan_ya_da_ayrilan_izleyici_tarayiciyi_kapatmaz(self):
        """Onay sürerken görev saati geçmiş görünür (`_bitis` sonradan uzar); izleme bunu süre aşımı saymamalı."""
        t = T.Tarayici(["iyi.com"])
        t._acik, t._taban, t._bitis = True, ["ab"], time.monotonic() - 5
        oku, yaz = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
        self.addCleanup(yaz.close)
        k = t._kafes = mock.Mock(ayrik=True)
        k.akis_baslat.return_value = oku
        iyi = {"zaman": False, "buyuk": False, "koptu": False, "hata": "",
               "cikti": json.dumps({"success": True, "data": {"port": 43210, "enabled": True}})}
        k.calistir.return_value = iyi
        t._durdur = mock.Mock(side_effect=AssertionError("izleme tarayıcıyı kapatmamalı"))
        self.assertTrue(t.canli_baslat())
        t.canli_durdur()
        k.calistir.return_value = {**iyi, "zaman": True}
        self.assertFalse(t.canli_baslat())
        k.calistir.side_effect = kafes.KafesHatasi("x")
        k.akis_durdur.side_effect = kafes.KafesHatasi("x")
        self.assertFalse(t.canli_baslat())
        t.canli_durdur()
        t._durdur.assert_not_called()


if __name__ == "__main__":
    unittest.main()
