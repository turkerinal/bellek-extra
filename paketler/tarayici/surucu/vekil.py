"""Tarayıcının tek çıkışı: site listesini ve IP'yi denetleyen yerel HTTP/CONNECT süzgeç vekili (yalnız stdlib).

`Vekil`: her bağlantıda alan adını listeyle karşılaştırır, DNS'i KENDİSİ çözer, dönen adreslerin HEPSİ açık internet
adresi değilse reddeder ve denetlediği IP'ye bağlanır. Tarayıcı ikinci bir DNS sorgusu yapmadığı için DNS yeniden
bağlama (rebinding) penceresi yoktur. TLS çözülmez: yol ve içerik görülmez.

Kapsam dışı: listedeki bir sitenin kendisi kötüyse (ya da liste dışına kendi sunucusundan aktarıyorsa) vekil bunu göremez.
"""

from __future__ import annotations

import base64
import hmac
import re
import select
import socket
import threading
import time
from urllib.parse import urlsplit

from .adres import AdresHatasi, SiteListesi, _port, alan_adi, dns_coz, ip_disari


class _BozukIstek(Exception):
    pass


# Bağlantının kendisine ait başlıklar: ne siteye ne tarayıcıya geçer.
_BAGLANTI_BASLIK = ("proxy-", "connection:", "keep-alive:", "upgrade:", "te:", "http2-settings:")


class Vekil:
    """Tarayıcının tek çıkışı: CONNECT ve düz http isteklerini süzen, IP sabitleyen yerel vekil.

    `dinleyici` kafesin içinde açılmış bir TCP soketidir (çağıran verir); dış bağlantıyı bu süreç kurar. `kimlik`
    verilirse (kafes yoksa) her istek `Proxy-Authorization` taşımalıdır. Yalnız alan ADI kaydedilir, yol kaydedilmez."""

    def __init__(self, liste: SiteListesi, *, coz=dns_coz, kimlik: tuple[str, str] | None = None,
                 bayt_tavani: int = 256 * 1024 * 1024, denetle=ip_disari):
        self.liste, self._coz, self._denetle = liste, coz, denetle
        self._kimlik = ("Basic " + base64.b64encode(":".join(kimlik).encode()).decode()) if kimlik else None
        self._tavan, self.bayt, self.asildi = bayt_tavani, 0, False
        self._kilit = threading.Lock()
        self._soketler: set[socket.socket] = set()
        self._bekleyen: dict[int, float] = {}
        self._engel: list[tuple[str, str]] = []
        self._engel_say = 0
        self._dinleyici: socket.socket | None = None
        self._kapali = False

    # --- durum ---
    @property
    def engellenen(self) -> list[str]:
        """Engellenen alan adları (yalnız ad; yol ve sorgu tutulmaz)."""
        with self._kilit:
            return list(dict.fromkeys(h for h, _ in self._engel))

    def isaret(self) -> int:
        return self._engel_say

    def engel_sonrasi(self, isaret: int) -> list[str]:
        with self._kilit:
            n = self._engel_say - isaret
            return list(dict.fromkeys(h for h, _ in self._engel[-n:])) if n > 0 else []

    def bekliyor(self) -> bool:
        """Yanıtı henüz gelmemiş istek var mı? (TLS'te son gönderilen baytların yanıtı beklenir.)"""
        with self._kilit:
            return bool(self._bekleyen)

    def _engelle(self, host: str, neden: str) -> None:
        ad = re.sub(r"[^a-z0-9._-]", "?", str(host).lower())[:253]
        with self._kilit:
            self._engel_say += 1
            self._engel.append((ad, neden))
            del self._engel[:-500]

    # --- karar ---
    def adresler(self, host: str, port: int) -> list[tuple[str, int]]:
        """Bağlanılabilecek denetlenmiş adresler. Liste dışı ya da bir adresi bile kapalı ağda olan ad reddedilir."""
        if not self.liste.izinli(host, port):
            raise AdresHatasi(f"{host} izinli site listesinde değil")
        try:
            bulunan = self._coz(alan_adi(host), port)
        except (OSError, UnicodeError):
            raise OSError(f"{host} çözülemedi (DNS)") from None
        if not bulunan:
            raise OSError(f"{host} çözülemedi (DNS)")
        if all(ip in ("0.0.0.0", "::") for ip, _ in bulunan):  # reklam/izleme süzen DNS: site listesiyle ilgisi yok
            raise OSError(f"{host} bu bilgisayarın DNS süzgecinde kapalı")
        if not all(self._denetle(ip) for ip, _ in bulunan):
            raise AdresHatasi(f"{host} yerel ya da özel bir ağ adresine çözülüyor")
        return bulunan

    def _baglan(self, host: str, port: int) -> socket.socket:
        hata: OSError = OSError("bağlanılamadı")
        for ip, p in self.adresler(host, port)[:4]:
            try:
                return socket.create_connection((ip, p), timeout=10)
            except OSError as e:
                hata = e
        raise hata

    # --- sunucu ---
    def baslat(self, dinleyici: socket.socket) -> None:
        self._dinleyici = dinleyici
        threading.Thread(target=self._kabul, name="bellek-vekil", daemon=True).start()

    def _kabul(self) -> None:
        while not self._kapali:
            try:
                s, _ = self._dinleyici.accept()
            except OSError:
                return
            with self._kilit:
                dolu = len(self._soketler) >= 400
            if dolu:
                s.close()
                continue
            threading.Thread(target=self._istek, args=(s,), daemon=True).start()

    def _istek(self, s: socket.socket) -> None:
        ust = None
        with self._kilit:
            self._soketler.add(s)
            self._bekleyen[id(s)] = time.monotonic()
        try:
            s.settimeout(30)
            tampon = b""
            while b"\r\n\r\n" not in tampon:
                parca = s.recv(65536)
                if not parca or len(tampon) > 131072:
                    return
                tampon += parca
            bas, _, govde = tampon.partition(b"\r\n\r\n")
            satirlar = bas.decode("latin-1").split("\r\n")
            if any("\r" in x or "\n" in x for x in satirlar):
                return self._yanit(s, 400, "istek anlasilmadi")
            parcalar = satirlar[0].split(" ")
            if len(parcalar) != 3:
                return self._yanit(s, 400, "istek anlasilmadi")
            yontem, hedef, surum = parcalar
            if self._kimlik is not None:
                gelen = next((x.partition(":")[2].strip() for x in satirlar[1:]
                              if x.lower().startswith("proxy-authorization:")), "")
                if not hmac.compare_digest(gelen, self._kimlik):
                    return self._yanit(s, 407, "kimlik gerekli", "Proxy-Authenticate: Basic realm=\"bellek\"\r\n")
            host, boy = hedef[:253], 0
            try:
                if yontem == "CONNECT":
                    host, _, kapi = hedef.rpartition(":")
                    port = _port(kapi)
                    yol = ""
                else:
                    u = urlsplit(hedef)
                    host = u.hostname or ""
                    if u.scheme.lower() != "http" or "@" in u.netloc:
                        raise AdresHatasi("şema")
                    port = u.port or 80
                    yol = (u.path or "/") + (f"?{u.query}" if u.query else "")
                    boy = self._govde_boyu(satirlar[1:])
                ust = self._baglan(host, port)
            except _BozukIstek:
                return self._yanit(s, 400, "istek anlasilmadi")
            except (AdresHatasi, ValueError) as e:
                self._engelle(host, str(e))
                return self._yanit(s, 403, "bellek: bu adres izinli listede degil")
            except OSError:
                return self._yanit(s, 502, "bellek: siteye baglanilamadi")
            with self._kilit:
                self._soketler.add(ust)
            if yontem == "CONNECT":
                s.sendall(b"HTTP/1.1 200 OK\r\n\r\n")
                with self._kilit:
                    self._bekleyen.pop(id(s), None)
                if govde:
                    ust.sendall(govde)
            else:
                # Tarayıcı düz http'de vekil bağlantısını BAŞKA siteler için de yeniden kullanır. Bağlantı bu tek istekle
                # sınırlanır, yoksa sonraki istek süzgeçten geçmeden bu siteye giderdi.
                basliklar = [x for x in satirlar[1:]
                             if not (x.partition(":")[0].strip().lower() + ":").startswith((*_BAGLANTI_BASLIK, "host:"))]
                ust.sendall((f"{yontem} {yol} HTTP/1.1\r\nHost: {u.netloc}\r\n" + "".join(x + "\r\n" for x in basliklar)
                             + "Connection: close\r\n\r\n").encode("latin-1") + govde[:boy])
                return self._tek_istek(s, ust, boy - len(govde))
            self._aktar(s, ust)
        except (OSError, ValueError, UnicodeError):
            pass
        finally:
            with self._kilit:
                self._bekleyen.pop(id(s), None)
                self._soketler.discard(s)
                if ust is not None:
                    self._soketler.discard(ust)
            for x in (s, ust):
                if x is not None:
                    try:
                        x.close()
                    except OSError:
                        pass

    @staticmethod
    def _yanit(s: socket.socket, kod: int, metin: str, ek: str = "") -> None:
        b = metin.encode()
        s.sendall(f"HTTP/1.1 {kod} bellek\r\n{ek}Content-Type: text/plain\r\nContent-Length: {len(b)}\r\n"
                  "Connection: close\r\n\r\n".encode() + b)

    @staticmethod
    def _govde_boyu(basliklar: list[str]) -> int:
        """İstek gövdesinin boyu. Tarayıcı HTTP/1.1'de her zaman tek `Content-Length` yazar; belirsiz olan reddedilir."""
        alan = [(ad.strip().lower(), v.strip()) for ad, _, v in (x.partition(":") for x in basliklar)]
        boy = [v for ad, v in alan if ad == "content-length"]
        if any(ad == "transfer-encoding" for ad, _ in alan) or len(boy) > 1 or not all(re.fullmatch(r"[0-9]{1,15}", v) for v in boy):
            raise _BozukIstek
        return int(boy[0]) if boy else 0

    def _say(self, s: socket.socket, n: int, *, yanit: bool) -> bool:
        """Aktarılan baytı ve yanıt bekleyen isteği işler; veri sınırı aşıldıysa her şeyi kapatır ve False döner."""
        with self._kilit:
            if yanit:
                self._bekleyen.pop(id(s), None)
            else:
                self._bekleyen[id(s)] = time.monotonic()
            self.bayt += n
            self.asildi = self.asildi or self.bayt > self._tavan
        if self.asildi:
            self.kapat()
        return not self.asildi

    def _tek_istek(self, s: socket.socket, ust: socket.socket, kalan: int) -> None:
        """Düz http: gövdenin kalanını ve tek yanıtı aktarır. İstemcinin sonraki baytları gönderilmez; yanıt başlığı
        "Connection: close" olur ki tarayıcı bağlantıyı yeniden kullanmasın."""
        bas: bytes | None = b""  # yanıt başlığı bitince None
        oku = [ust, s]
        s.settimeout(60)
        ust.settimeout(60)
        while True:
            okunur, _, _ = select.select(oku, [], [], 120)
            if not okunur or self._kapali:
                return
            if s in okunur:
                veri = s.recv(65536)
                if not veri:
                    return
                if kalan > 0:
                    ust.sendall(veri[:kalan])
                    kalan -= len(veri)
                    if not self._say(s, len(veri), yanit=False):
                        return
                else:
                    oku = [ust]
            if ust not in okunur:
                continue
            veri = ust.recv(65536)
            if not veri or not self._say(s, len(veri), yanit=True):
                return
            if bas is not None:
                bas += veri
                veri = b""
                while bas is not None and b"\r\n\r\n" in bas:
                    baslik, _, sonra = bas.partition(b"\r\n\r\n")
                    satir = baslik.split(b"\r\n")
                    if re.match(rb"HTTP/1\.[01] 1\d\d\b", satir[0]):  # ara yanıt; asıl yanıt arkadan gelir
                        veri, bas = veri + baslik + b"\r\n\r\n", sonra
                        continue
                    kalanlar = [x for x in satir if not x.lower().startswith(tuple(b.encode() for b in _BAGLANTI_BASLIK))]
                    veri, bas = veri + b"\r\n".join([*kalanlar, b"Connection: close", b"", sonra]), None
                if bas is not None and len(bas) > 262144:
                    return
            if veri:
                s.sendall(veri)

    def _aktar(self, s: socket.socket, ust: socket.socket) -> None:
        acik = {s: ust, ust: s}
        while acik:
            okunur, _, _ = select.select(list(acik), [], [], 120)
            if not okunur or self._kapali:
                return
            for k in okunur:
                veri = k.recv(65536)
                if not veri:
                    hedef = acik.pop(k)
                    if k is ust:
                        return
                    try:
                        hedef.shutdown(socket.SHUT_WR)
                    except OSError:
                        return
                    continue
                acik[k].settimeout(60)
                acik[k].sendall(veri)
                if not self._say(s, len(veri), yanit=k is ust):
                    return

    def kapat(self) -> None:
        self._kapali = True
        with self._kilit:
            hepsi = list(self._soketler)
        for x in [self._dinleyici, *hepsi]:
            if x is None:
                continue
            for f in (lambda: x.shutdown(socket.SHUT_RDWR), x.close):
                try:
                    f()
                except OSError:
                    pass
