"""Salt okunur canlı kare akışı: kafes içi WebSocket pompası + ana süreçteki son-kare tutucu (yalnız stdlib).

Güvenlik sınırları:
- Bu dosya kafesin içinde `-I -S` ile tek başına betik olarak çalışır (`pompa_main`); başka sürücü ya da bellek
  modülünü içe aktarmaz. Ana süreçte yüklenen onaylı baytlar (`_KAYNAK`) kafese verilir.
- Pompa, kafes içindeki `127.0.0.1:<port>` WebSocket sunucusuna bağlanır ve YALNIZ `type == "frame"` JPEG
  karelerini (FF D8 FF başlığı, en çok 2 MiB, uzunluk önekli) ayrı socketpair'den dışarı aktarır.
- Pompa WebSocket'e YALNIZ el sıkışma, `ack`, `pong` ve `close` yazar; `input_*` ya da `/api/*` hiçbir yoldan
  üretilemez. Dışarıdan pompaya veri gitmez (`SHUT_RD` / `SHUT_WR`).
- En çok 5 kare/sn; ana süreçte yalnız son kare tutulur, kuyruk büyümez ve yavaş izleyici işi yavaşlatmaz.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import select
import socket
import struct
import sys
import threading
import time

# Motorun özetini doğruladığı baytlar; diskten ikinci kez okunmaz.
_KAYNAK = b"" if __name__ == "__main__" else globals().get("__kaynak__") or open(__file__, "rb").read()  # noqa: SIM115

KARE_TAVANI = 2 * 1024 * 1024        # tek JPEG karesi en çok 2 MiB
_WS_MESAJ_TAVANI = 3 * 1024 * 1024   # base64 + JSON zarfı tavanı (~2.8 MiB sığar)
_B64_TAVANI = (KARE_TAVANI * 4) // 3 + 16
AZAMI_FPS = 5
_WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
_JPEG_BAS = b"\xff\xd8\xff"
_WS_IZINLI_OP = (0x1, 0x8, 0xA)      # text (yalnız ack), close, pong


def _yaz_kapali(poller: select.poll) -> bool:
    """Ana süreç okuma ucunu kapattı mı? (`POLLHUP` / `POLLERR`)."""
    return bool(poller.poll(0))


def _ws_gonder(ws: socket.socket, opcode: int, veri: bytes) -> None:
    """RFC 6455 istemci çerçevesi (maskeli). Yalnız izinli opcodelar yazılabilir."""
    if opcode not in _WS_IZINLI_OP:
        raise ValueError("yasak WebSocket opcode")
    mask = os.urandom(4)
    uz = len(veri)
    bas = bytearray([0x80 | opcode])
    if uz < 126:
        bas.append(0x80 | uz)
    elif uz < 65536:
        bas.append(0x80 | 126)
        bas.extend(struct.pack("!H", uz))
    else:
        bas.append(0x80 | 127)
        bas.extend(struct.pack("!Q", uz))
    bas.extend(mask)
    maskeli = bytes(b ^ mask[i & 3] for i, b in enumerate(veri))
    ws.sendall(bytes(bas) + maskeli)


def _ws_ack(ws: socket.socket, seq: int) -> None:
    """WebSocket'e gönderilebilen tek metin mesajı: `{"type":"ack","seq":N}`."""
    _ws_gonder(ws, 0x1, json.dumps({"type": "ack", "seq": int(seq)}).encode("utf-8"))


class _WsTampon:
    """El sıkışma paketinin ardından kalan ilk baytları ve soket okumalarını tek akışta toplar."""

    def __init__(self, ws: socket.socket, yaz: socket.socket, ilk: bytes):
        self.ws, self.ilk = ws, bytearray(ilk)
        self._p = select.poll()
        self._p.register(ws, select.POLLIN)
        self._p.register(yaz, 0)  # yalnız POLLERR | POLLHUP beklenir
        self._ws_fd, self._yaz_fd = ws.fileno(), yaz.fileno()

    def veri_var(self, sure: float) -> bool:
        """`sure` saniye içinde okunacak yeni veri (ya da kapanış) geldi mi?"""
        return bool(self.ilk) or bool(self._p.poll(max(0, int(sure * 1000) + 1)))

    def oku_tam(self, n: int) -> bytes:
        buf = bytearray()
        if self.ilk:
            al = min(n, len(self.ilk))
            buf.extend(self.ilk[:al])
            del self.ilk[:al]
        while len(buf) < n:
            olaylar = self._p.poll(500)
            for fd, ev in olaylar:
                if fd == self._yaz_fd and (ev & (select.POLLHUP | select.POLLERR | select.POLLNVAL)):
                    raise EOFError("izleyici kapandı")
            if not any(fd == self._ws_fd for fd, _ in olaylar):
                continue
            try:
                parca = self.ws.recv(n - len(buf))
            except (TimeoutError, BlockingIOError):
                continue
            if not parca:
                raise EOFError("akış kapandı")
            buf.extend(parca)
        return bytes(buf)


def _ws_oku(ak: _WsTampon) -> tuple[int | None, bytes]:
    """Tek RFC 6455 mesajı okur; ping'e pong döner, sınır aşımı ya da close'ta `(None, b"")`."""
    parcalar: list[bytes] = []
    toplam = 0
    ana_op: int | None = None
    while True:
        h = ak.oku_tam(2)
        fin = (h[0] & 0x80) != 0
        op = h[0] & 0x0F
        masked = (h[1] & 0x80) != 0
        uz = h[1] & 0x7F
        if uz == 126:
            uz = struct.unpack("!H", ak.oku_tam(2))[0]
        elif uz == 127:
            uz = struct.unpack("!Q", ak.oku_tam(8))[0]
        if op in (0x8, 0x9, 0xA) and uz > 125:
            return None, b""
        if uz > _WS_MESAJ_TAVANI or toplam + uz > _WS_MESAJ_TAVANI:
            return None, b""
        mask = ak.oku_tam(4) if masked else b""
        veri = ak.oku_tam(uz) if uz else b""
        if masked:
            veri = bytes(b ^ mask[i & 3] for i, b in enumerate(veri))
        if op == 0x9:  # ping -> pong
            _ws_gonder(ak.ws, 0xA, veri)
            continue
        if op == 0xA:  # pong
            continue
        if op == 0x8:  # close
            return None, b""
        if ana_op is None:
            ana_op = op
        parcalar.append(veri)
        toplam += len(veri)
        if fin:
            return ana_op, b"".join(parcalar)


def _el_sikis(ws: socket.socket, port: int, fps: int) -> bytes:
    """RFC 6455 el sıkışması (yalnız `127.0.0.1:<port>`, `Origin` başlığı yok). Kalan baytları döndürür."""
    anahtar = base64.b64encode(os.urandom(16)).decode("ascii")
    istek = (
        f"GET /?pacing=ack&maxFps={fps} HTTP/1.1\r\n"
        f"Host: 127.0.0.1:{port}\r\n"
        "Upgrade: websocket\r\n"
        "Connection: Upgrade\r\n"
        f"Sec-WebSocket-Key: {anahtar}\r\n"
        "Sec-WebSocket-Version: 13\r\n\r\n"
    ).encode("ascii")
    ws.sendall(istek)
    bas = b""
    while b"\r\n\r\n" not in bas:
        parca = ws.recv(4096)
        if not parca or len(bas) + len(parca) > 16384:
            raise EOFError("el sıkışma tamamlanmadı")
        bas += parca
    bas_metin, _, kalan = bas.partition(b"\r\n\r\n")
    satirlar = bas_metin.decode("latin-1").split("\r\n")
    if " 101 " not in satirlar[0]:
        raise ValueError("101 yanıtı gelmedi")
    beklenen = base64.b64encode(hashlib.sha1((anahtar + _WS_GUID).encode("ascii")).digest()).decode("ascii")
    basliklar = {k.strip().lower(): v.strip() for ln in satirlar[1:] if ":" in ln for k, _, v in [ln.partition(":")]}
    if basliklar.get("sec-websocket-accept") != beklenen:
        raise ValueError("Sec-WebSocket-Accept uyuşmadı")
    return kalan


def _kare_coz(veri: bytes) -> tuple[bytes | None, int | None]:
    """JSON metninden yalnız geçerli `type == "frame"` JPEG karesi ve `seq` çıkarır."""
    try:
        msg = json.loads(veri.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return None, None
    if not isinstance(msg, dict) or msg.get("type") != "frame":
        return None, None
    seq_ham = msg.get("seq")
    seq = seq_ham if isinstance(seq_ham, int) and not isinstance(seq_ham, bool) else None
    data = msg.get("data")
    if not isinstance(data, str) or not data or len(data) > _B64_TAVANI:
        return None, seq
    try:
        jpeg = base64.b64decode(data, validate=True)
    except ValueError:
        return None, seq
    if len(jpeg) < 3 or len(jpeg) > KARE_TAVANI or not jpeg.startswith(_JPEG_BAS):
        return None, seq
    return jpeg, seq


def pompa_main(argv: list[str]) -> int:
    """Kafes içi salt-okunur kare pompası: `<yaz_fd> <ws_port> [fps]`."""
    if len(argv) < 2:
        return 2
    try:
        yaz_fd = int(argv[0])
        port = int(argv[1])
        fps = max(1, min(AZAMI_FPS, int(argv[2]) if len(argv) > 2 else AZAMI_FPS))
    except ValueError:
        return 2
    if not 1 <= port <= 65535:
        return 2

    yaz = socket.socket(fileno=yaz_fd)
    ws: socket.socket | None = None
    try:
        try:
            yaz.shutdown(socket.SHUT_RD)  # dışarıdan pompaya hiçbir bayt girmez
        except OSError:
            pass
        yaz.settimeout(5.0)
        yaz_poller = select.poll()
        yaz_poller.register(yaz, 0)

        for deneme in range(6):
            if _yaz_kapali(yaz_poller):
                return 0
            try:
                ws = socket.create_connection(("127.0.0.1", port), timeout=3.0)
                break
            except OSError:
                if deneme == 5:
                    return 1
                time.sleep(0.15)
        if ws is None:
            return 1
        ws.settimeout(5.0)
        kalan = _el_sikis(ws, port, fps)
        ak = _WsTampon(ws, yaz, kalan)
        aralik = 1.0 / fps
        son_gonderim = 0.0
        bekleyen: bytes | None = None  # hız sınırına takılan SON kare: atılmaz, durağan sayfada eski görüntü kalmasın
        while True:
            if bekleyen is not None:
                kalan_sn = son_gonderim + aralik - time.monotonic()
                if son_gonderim == 0.0 or kalan_sn <= 0 or not ak.veri_var(kalan_sn):
                    yaz.sendall(struct.pack("!I", len(bekleyen)) + bekleyen)
                    son_gonderim, bekleyen = time.monotonic(), None
            op, veri = _ws_oku(ak)
            if op is None:
                break
            if op != 1:
                continue
            jpeg, seq = _kare_coz(veri)
            if jpeg is not None:
                bekleyen = jpeg
            if seq is not None:
                _ws_ack(ws, seq)
    except (OSError, EOFError, ValueError):
        pass
    finally:
        if ws is not None:
            try:
                _ws_gonder(ws, 0x8, b"")
            except OSError:
                pass
            try:
                ws.close()
            except OSError:
                pass
        try:
            yaz.close()
        except OSError:
            pass
    return 0


# --- ana süreç: son-kare tutucu ------------------------------------------------------------------------------------------

def _soket_oku_tam(s: socket.socket, n: int) -> bytes:
    buf = bytearray()
    while len(buf) < n:
        parca = s.recv(n - len(buf))
        if not parca:
            raise EOFError("boru kapandı")
        buf.extend(parca)
    return bytes(buf)


class CanliAkis:
    """Ana süreçte ayrı socketpair'den gelen uzunluk önekli JPEG karelerini okur; YALNIZ son kareyi tutar.

    Yavaş izleyicide eski kareler anında atılır; kuyruk büyümez, bellek en çok tek kare (<= 2 MiB) ile sınırlıdır.
    """

    def __init__(self) -> None:
        self._kilit = threading.Lock()
        self._sira = 0
        self._son: tuple[int, bytes] | None = None
        self._oku: socket.socket | None = None
        self._ip: threading.Thread | None = None
        self._aktif = False

    @property
    def aktif(self) -> bool:
        with self._kilit:
            return self._aktif

    def bagla(self, oku: socket.socket) -> None:
        self.durdur()
        try:
            oku.shutdown(socket.SHUT_WR)  # ana süreç pompaya hiçbir bayt yazmaz
        except OSError:
            pass
        ip = threading.Thread(target=self._dongu, args=(oku,), name="bellek-canli-kare", daemon=True)
        with self._kilit:
            self._oku = oku
            self._ip = ip
            self._aktif = True
        ip.start()

    def _dongu(self, oku: socket.socket) -> None:
        try:
            while True:
                bas = _soket_oku_tam(oku, 4)
                uz = struct.unpack("!I", bas)[0]
                if uz < 3 or uz > KARE_TAVANI:
                    break
                bayt = _soket_oku_tam(oku, uz)
                if not bayt.startswith(_JPEG_BAS):
                    continue
                with self._kilit:
                    self._sira += 1
                    self._son = (self._sira, bayt)
        except (OSError, EOFError):
            pass
        finally:
            try:
                oku.close()
            except OSError:
                pass
            with self._kilit:
                if self._oku is oku:
                    self._oku = None
                    self._aktif = False

    def kare(self) -> tuple[int, bytes] | None:
        with self._kilit:
            return self._son

    def durdur(self, *, temizle: bool = False) -> None:
        with self._kilit:
            oku, ip = self._oku, self._ip
            self._oku = self._ip = None
            self._aktif = False
            if temizle:
                self._son = None
        if oku is not None:
            for f in (lambda: oku.shutdown(socket.SHUT_RDWR), oku.close):
                try:
                    f()
                except OSError:
                    pass
        if ip is not None and ip is not threading.current_thread():
            ip.join(timeout=1.5)


if __name__ == "__main__" and sys.argv[1:2] == ["pompa"]:
    sys.exit(pompa_main(sys.argv[2:]))
