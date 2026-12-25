"""Tarayıcının kapatıldığı ağ + süreç kafesi (yalnız stdlib; başka sürücü modülünü içe aktarmaz).

Kafes (`kafes_main`): tarayıcı ve sürücüsü Linux'ta yeni bir ağ + süreç ad alanında çalışır; içeride yalnız `lo` vardır
ve orada yalnız vekilin soketi dinler; ağ alanının ayırmadığı sistem soketleri (`/run`: DNS, veriyolu) de gizlenir.
QUIC, WebRTC, DNS ön yüklemesi ya da bir tarayıcı hatası da dışarı çıkamaz: sınırı tarayıcı ayarı değil çekirdek koyar.
Kafesi açan süreç ölürse içerideki her süreç de ölür.

Bu dosya kafesin içinde `-I -S` ile tek başına betik olarak çalışır; bu yüzden başka hiçbir sürücü ya da bellek modülünü
içe aktarmaz. Kafese diskteki dosya değil, yüklenmiş kaynağın kendisi verilir (`_KAYNAK`).
"""

from __future__ import annotations

import json
import os
import select
import shutil
import signal
import socket
import stat
import struct
import subprocess
import sys
import tempfile
import time

# Kafes sürecinin çalıştıracağı kaynak. Motor özetini doğruladığı baytları `__kaynak__` ile verir; diskten ikinci kez
# okunsaydı doğrulamadan sonra değişen dosya çalışırdı.
_KAYNAK = b"" if __name__ == "__main__" else globals().get("__kaynak__") or open(__file__, "rb").read()  # noqa: SIM115

ISARET_ORTAM = "BELLEK_TARAYICI_KOSU"
_AYRIL = ("--user", "--map-current-user", "--keep-caps", "--net", "--pid", "--mount-proc", "--fork", "--kill-child")


def surecleri_bul(kok: str) -> list[int]:
    """Bu koşunun geçici klasörünü ortamında ya da komut satırında taşıyan süreçler (yalnız kendi başlattıklarımız)."""
    iz, bulunan = kok.encode(), []
    if os.path.isdir("/proc/self"):
        for ad in os.listdir("/proc"):
            if not ad.isdigit() or int(ad) == os.getpid():
                continue
            try:
                with open(f"/proc/{ad}/cmdline", "rb") as f:
                    komut = f.read()
                try:
                    with open(f"/proc/{ad}/environ", "rb") as f:
                        ortam = f.read()
                except OSError:
                    ortam = b""
            except OSError:
                continue
            if (ISARET_ORTAM.encode() + b"=" + iz) in ortam or iz + b"/" in komut:
                bulunan.append(int(ad))
        return bulunan
    try:
        r = subprocess.run(["/bin/ps", "-axww", "-o", "pid=,command="], capture_output=True, text=True, timeout=10,
                           stdin=subprocess.DEVNULL, encoding="utf-8", errors="replace")
    except (OSError, subprocess.SubprocessError):
        return []
    for satir in r.stdout.splitlines():
        pid, _, komut = satir.strip().partition(" ")
        if pid.isdigit() and int(pid) != os.getpid() and kok + "/" in komut:
            bulunan.append(int(pid))
    return bulunan


def surecleri_oldur(kok: str, bekle: float = 5.0) -> bool:
    """Koşunun kalan süreçlerini öldürür; hiçbiri kalmadıysa True."""
    son = time.monotonic() + bekle
    while True:
        kalan = surecleri_bul(kok)
        if not kalan:
            return True
        for pid in kalan:
            try:
                os.kill(pid, signal.SIGKILL)
            except OSError:
                pass
        if time.monotonic() > son:
            return False
        time.sleep(0.05)


# Program ve kitaplık barındırabilen `/run` klasörleri (NixOS, kapsayıcılar); gizlenirse tarayıcı açılmaz.
_RUN_KALIR = frozenset({"current-system", "booted-system", "wrappers", "opengl-driver", "opengl-driver-32", "host", "media"})


def _soketleri_gizle(libc, kok: str, ekran: str) -> None:
    """Yol adlı Unix soketleri ağ alanına bağlı değildir: `/run` altındaki resolved ve avahi kafesten DNS sorgusu
    çıkarır, oturum veriyolu dışarıda süreç başlatır. Klasörler boş tmpfs, soketler /dev/null ile örtülür. Görünür
    pencerede yalnız ekran soketi kalır."""
    korunan = [x for x in (kok, ekran) if x]

    def ort(kaynak: bytes, yol: str, tur: bytes, bayrak: int) -> None:
        if libc.mount(kaynak, os.fsencode(yol), tur, bayrak, None) != 0 and os.access(yol, os.R_OK | os.X_OK if tur else os.W_OK):
            raise OSError(f"{yol} gizlenemedi")

    def gizle(dizin: str) -> None:
        with os.scandir(dizin) as d:
            icerik = list(d)
        for e in icerik:
            if e.is_symlink() or e.path in korunan or dizin == "/run" and e.name in _RUN_KALIR:
                continue
            if e.is_dir(follow_symlinks=False):
                if any(x.startswith(e.path + "/") for x in korunan):
                    gizle(e.path)
                else:
                    ort(b"tmpfs", e.path, b"tmpfs", 1 | 2 | 4 | 8)        # salt okunur, nosuid, nodev, noexec
            elif stat.S_ISSOCK(e.stat(follow_symlinks=False).st_mode):
                ort(b"/dev/null", e.path, b"", 4096)                      # MS_BIND

    for d in dict.fromkeys(os.path.realpath(x) for x in ("/run", "/var/run", os.path.dirname(ekran)) if x):
        if os.path.isdir(d):
            gizle(d)


def _kapat_disari(kok: str) -> None:
    """Yeni ad alanlarında yalnız geri döngü arayüzünü açar, sistem soketlerini gizler, sonra ayrıcalıkları çocuklara
    geçmeyecek biçimde bırakır. Biri olmazsa kafes açılmaz."""
    import ctypes
    import fcntl
    libc = ctypes.CDLL(None, use_errno=True)
    libc.mount.argtypes = [ctypes.c_char_p] * 3 + [ctypes.c_ulong, ctypes.c_char_p]
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        istek = struct.pack("16sh22x", b"lo", 0)
        bayrak = struct.unpack("16sh22x", fcntl.ioctl(s, 0x8913, istek))[1]  # SIOCGIFFLAGS
        fcntl.ioctl(s, 0x8914, struct.pack("16sh22x", b"lo", bayrak | 1))    # SIOCSIFFLAGS, IFF_UP
    ekran = os.environ.get("WAYLAND_DISPLAY", "")
    _soketleri_gizle(libc, kok, os.path.realpath(ekran) if os.path.isabs(ekran) else "")
    if libc.prctl(47, 4, 0, 0, 0) != 0:                                      # PR_CAP_AMBIENT_CLEAR_ALL
        raise OSError("ayrıcalık bırakılamadı")


def kafes_main(argv: list[str]) -> int:
    """Kafes süreci: `<fd> <kök klasör> <ömür sn> <ayrık 0|1>`.

    TCP dinleyicisini açıp ana sürece verir, sonra komutları sırayla çalıştırır. Ana süreç kapanır ya da ölürse
    (soket sonu) veya ömür dolarsa tarayıcıyı kapatır, bütün çocukları öldürür ve geçici klasörü siler."""
    fd, kok, omur, ayrik = int(argv[0]), argv[1], float(argv[2]), argv[3] == "1"
    hat = socket.socket(fileno=fd)
    os.umask(0o077)
    if ayrik:
        _kapat_disari(kok)
    dinleyici = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    dinleyici.bind(("127.0.0.1", 0))
    dinleyici.listen(128)
    hat.sendmsg([str(dinleyici.getsockname()[1]).encode() + b"\n"],
                [(socket.SOL_SOCKET, socket.SCM_RIGHTS, struct.pack("i", dinleyici.fileno()))])
    if os.environ.get("BELLEK_VEKIL_KIMLIK"):  # kafes yoksa: parola komut satırında değil, ortamda gider
        os.environ["AGENT_BROWSER_PROXY"] = (f"http://{os.environ.pop('BELLEK_VEKIL_KIMLIK')}"
                                             f"@127.0.0.1:{dinleyici.getsockname()[1]}")
    dinleyici.close()
    son, kapat_komutu, pompa = time.monotonic() + omur, None, None
    tampon = b""

    def fd_kapat(fdler: list[int]) -> None:
        for f in fdler:
            try:
                os.close(f)
            except OSError:
                pass

    def pompa_durdur() -> None:
        nonlocal pompa
        if pompa is None:
            return
        if pompa.poll() is None:
            try:
                os.killpg(pompa.pid, signal.SIGKILL)
            except OSError:
                try:
                    pompa.kill()
                except OSError:
                    pass
            try:
                pompa.wait(timeout=5)
            except subprocess.TimeoutExpired:
                pass
        pompa = None

    def pompa_baslat(ak: dict, fdler: list[int]) -> bool:
        nonlocal pompa
        try:
            if not ayrik or len(fdler) != 2:
                return False
            port = int(ak.get("port") or 0)
            fps = max(1, min(5, int(ak.get("fps") or 5)))
            if not 1 <= port <= 65535:
                return False
            pompa_durdur()
            yaz_fd, kaynak_fd = fdler
            pompa = subprocess.Popen(
                [sys.executable, "-I", "-S", "-", "pompa", str(yaz_fd), str(port), str(fps)],
                pass_fds=(yaz_fd,), stdin=kaynak_fd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                start_new_session=True, cwd=os.path.join(kok, "ev"),
            )
            return True
        except (OSError, ValueError, TypeError):
            return False
        finally:
            fd_kapat(fdler)

    def koptu() -> bool:
        """Komut sürerken ana süreç gitti mi? (Beklenmeyen veri de kopma sayılır: protokol sıralıdır.)"""
        return bool(select.select([hat], [], [], 0)[0]) or time.monotonic() > son

    def calistir(istek: dict) -> dict:
        cikti, hata = os.path.join(kok, "cikti"), os.path.join(kok, "hata")
        bitis, tavan = time.monotonic() + float(istek["sure"]), int(istek.get("tavan") or 0)
        durum = {"zaman": False, "buyuk": False, "koptu": False}
        with open(cikti, "wb") as o, open(hata, "wb") as e:
            p = subprocess.Popen(istek["argv"], stdin=subprocess.DEVNULL, stdout=o, stderr=e, cwd=os.path.join(kok, "ev"),
                                 start_new_session=True)
            ara = 0.001
            while p.poll() is None:
                if koptu():
                    durum["koptu"] = True
                elif time.monotonic() > bitis:
                    durum["zaman"] = True
                elif tavan and os.path.getsize(cikti) > tavan:
                    durum["buyuk"] = True
                if any(durum.values()):
                    try:
                        os.killpg(p.pid, signal.SIGTERM if istek.get("nazik") else signal.SIGKILL)
                        p.wait(timeout=10)
                    except (OSError, subprocess.TimeoutExpired):
                        p.kill()
                        p.wait()
                    break
                time.sleep(ara)
                ara = min(ara * 1.5, 0.1)
        if tavan and os.path.getsize(cikti) > tavan:
            durum["buyuk"] = True

        def oku(yol, n):
            with open(yol, "rb") as f:
                return f.read(n).decode("utf-8", "replace")
        sonuc = {"kod": p.returncode, "cikti": "" if durum["buyuk"] or not tavan else oku(cikti, tavan),
                 "hata": oku(hata, 4000) if tavan else "", **durum}
        os.unlink(cikti)
        os.unlink(hata)
        return sonuc

    try:
        while True:
            if pompa is not None and pompa.poll() is not None:
                pompa = None
            kalan = son - time.monotonic()
            if kalan <= 0 or not select.select([hat], [], [], kalan)[0]:
                break
            veri, ancdata, _, _ = hat.recvmsg(1 << 20, socket.CMSG_SPACE(struct.calcsize("2i")))
            gelen_fdler: list[int] = []
            for c_lvl, c_tip, c_veri in ancdata:
                if c_lvl == socket.SOL_SOCKET and c_tip == socket.SCM_RIGHTS:
                    adet = len(c_veri) // struct.calcsize("i")
                    gelen_fdler.extend(struct.unpack(f"{adet}i", c_veri[:adet * struct.calcsize("i")]))
            if not veri:
                fd_kapat(gelen_fdler)
                break
            tampon += veri
            while b"\n" in tampon:
                satir, tampon = tampon.split(b"\n", 1)
                istek = json.loads(satir)
                if "kapat" in istek:
                    fd_kapat(gelen_fdler)
                    gelen_fdler = []
                    kapat_komutu = istek["kapat"]
                    hat.sendall(b"{}\n")
                    continue
                if "akis" in istek:
                    ak = istek["akis"]
                    if isinstance(ak, dict):
                        ok = pompa_baslat(ak, gelen_fdler)
                        gelen_fdler = []
                        hat.sendall(json.dumps({"ok": ok}).encode() + b"\n")
                    else:
                        fd_kapat(gelen_fdler)
                        gelen_fdler = []
                        pompa_durdur()
                        hat.sendall(b'{"ok":true}\n')
                    continue
                fd_kapat(gelen_fdler)
                gelen_fdler = []
                hat.sendall(json.dumps(calistir(istek)).encode() + b"\n")
            if gelen_fdler:
                fd_kapat(gelen_fdler)
    except (OSError, ValueError, KeyError):
        pass
    finally:
        pompa_durdur()
        try:
            if kapat_komutu:
                subprocess.run(kapat_komutu, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL, timeout=10, cwd=kok)
        except (OSError, subprocess.SubprocessError):
            pass
        if ayrik:
            for _ in range(100):
                try:
                    os.kill(-1, signal.SIGKILL)
                    os.waitpid(-1, 0)
                except OSError:
                    break
        else:
            surecleri_oldur(kok)
        shutil.rmtree(kok, ignore_errors=True)
    return 0


class KafesHatasi(RuntimeError):
    pass


class Kafes:
    """Ana süreçteki uç: kafesi açar, `dinleyici` soketini alır, komutları tek tek çalıştırtır."""

    def __init__(self, kok: str, ortam: dict, omur: float, *, ayrik: bool = True,
                 kimlik: tuple[str, str] | None = None):
        if kimlik:
            ortam = {**ortam, "BELLEK_VEKIL_KIMLIK": ":".join(kimlik)}
        self.kok, self.ayrik = kok, ayrik
        self._hat, oteki = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
        komut = [sys.executable, "-I", "-S", "-", "kafes", str(oteki.fileno()), kok, str(omur),
                 "1" if ayrik else "0"]
        if ayrik:
            ayir = shutil.which("unshare", path="/usr/bin:/bin")
            if not ayir:
                self._hat.close()
                oteki.close()
                raise KafesHatasi("unshare bulunamadı")
            komut = [ayir, *_AYRIL, *komut]
        try:
            with tempfile.TemporaryFile(dir=kok) as kaynak:
                kaynak.write(_KAYNAK)
                kaynak.seek(0)
                self._p = subprocess.Popen(komut, env={**ortam, ISARET_ORTAM: kok}, pass_fds=(oteki.fileno(),),
                                           stdin=kaynak, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                           start_new_session=True, cwd=kok)
        except OSError as e:
            self._hat.close()
            raise KafesHatasi(f"kafes açılamadı: {type(e).__name__}") from None
        finally:
            oteki.close()
        self._hat.settimeout(15)
        try:
            veri, fdler, _, _ = socket.recv_fds(self._hat, 64, 1)
        except OSError:
            veri, fdler = b"", []
        if not fdler or not veri.strip().isdigit():
            for f in fdler:
                os.close(f)
            self._hat.close()
            self._bitir()
            raise KafesHatasi("çekirdek yeni ağ alanı açmaya izin vermiyor")
        self.port = int(veri)
        self.dinleyici = socket.socket(fileno=fdler[0])

    def _gonder(self, istek: dict, sure: float) -> dict:
        try:
            self._hat.settimeout(sure)
            self._hat.sendall(json.dumps(istek).encode() + b"\n")
            parcalar = []
            while True:
                b = self._hat.recv(1 << 20)
                if not b:
                    raise KafesHatasi("tarayıcı süreci kapandı")
                parcalar.append(b)
                if b.endswith(b"\n"):
                    return json.loads(b"".join(parcalar))
        except (OSError, ValueError):
            raise KafesHatasi("tarayıcı süreci yanıt vermedi") from None

    def calistir(self, argv: list[str], sure: float, tavan: int = 16 * 1024 * 1024) -> dict:
        return self._gonder({"argv": argv, "sure": sure, "tavan": tavan}, sure + 20)

    def pencere(self, argv: list[str], sure: float) -> dict:
        """Çıktısı hiç okunmayan, süre dolunca nazikçe kapatılan süreç (kullanıcının kendi giriş penceresi)."""
        return self._gonder({"argv": argv, "sure": sure, "tavan": 0, "nazik": True}, sure + 30)

    def kapat_komutu(self, argv: list[str]) -> None:
        self._gonder({"kapat": argv}, 10)

    def akis_baslat(self, port: int, kaynak: bytes, *, fps: int = 5) -> socket.socket:
        """Kafes içinde sabit pompa sürecini arka planda başlatır; kareler ayrı socketpair'den akar."""
        if not self.ayrik:
            raise KafesHatasi("kafessiz kipte canlı akış açılmaz")
        port_i, fps_i = int(port), max(1, min(5, int(fps)))
        if not 1 <= port_i <= 65535:
            raise KafesHatasi("geçersiz akış kapısı")
        oku, yaz = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            with tempfile.TemporaryFile(dir=self.kok) as kf:
                kf.write(kaynak)
                kf.seek(0)
                self._hat.settimeout(10)
                satir = json.dumps({"akis": {"port": port_i, "fps": fps_i}}).encode() + b"\n"
                self._hat.sendmsg([satir], [(socket.SOL_SOCKET, socket.SCM_RIGHTS,
                                             struct.pack("2i", yaz.fileno(), kf.fileno()))])
        except OSError:
            oku.close()
            raise KafesHatasi("akış başlatma isteği gönderilemedi") from None
        finally:
            yaz.close()
        try:
            parcalar = []
            while True:
                b = self._hat.recv(1 << 20)
                if not b:
                    raise KafesHatasi("tarayıcı süreci kapandı")
                parcalar.append(b)
                if b.endswith(b"\n"):
                    yanit = json.loads(b"".join(parcalar))
                    break
        except (OSError, ValueError):
            oku.close()
            raise KafesHatasi("akış yanıtı alınamadı") from None
        if not isinstance(yanit, dict) or not yanit.get("ok"):
            oku.close()
            raise KafesHatasi("akış pompası başlatılamadı")
        return oku

    def akis_durdur(self) -> None:
        self._gonder({"akis": None}, 10)

    def _bitir(self, sure: float = 25) -> None:
        try:
            self._p.wait(timeout=sure)
        except subprocess.TimeoutExpired:
            self._p.kill()
            self._p.wait()

    def kapat(self) -> None:
        for f in (self._hat.close, self.dinleyici.close):
            try:
                f()
            except OSError:
                pass
        self._bitir()


if __name__ == "__main__" and sys.argv[1:2] == ["kafes"]:
    sys.exit(kafes_main(sys.argv[2:]))
