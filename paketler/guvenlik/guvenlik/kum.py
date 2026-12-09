"""guvenlik kum — hedefin denetlediği kodu işletim sistemi kumunda (bubblewrap) çalıştırır.

Denetimler: dış ağ yok (yeni ağ ad alanı; yalnız yalıtılmış loopback), boş ortam + izin listesi, /usr ve hedef salt
okunur, yazma yalnız ajanın çalışma dizinine, CPU/bellek/süreç/dosya boyutu/açık dosya sınırları ve duvar saati süresi.
Ev dizini, kimlik bilgileri, soketler ve ortak servisler kuma görünmez. Bir denetim sağlanamıyorsa komut çalışmaz
(KumYok); aday `dogrulama-gerekli` kalmalıdır.

Kanıt aktarma (yalnız güvenilir ana süreç): çalışmadan önce çalışma ve kanıt kök dizinleri için miras alınmayan dizin
tanıtıcıları açılır; kum bittikten sonra beyan edilen her göreli dosya, sembolik bağ izlemeden dizin tanıtıcısı
üzerinden yürünerek açılır, düzenli dosya + tek bağ + boyut sınırı denetlenir, okunur, kimliği yeniden denetlenir ve
kanıt kökünde dışlayıcı (O_EXCL) olarak oluşturulur. Özyinelemeli kopya, glob ya da arşiv açma yoktur.
"""

import json
import os
import re
import shutil
import signal
import stat
import subprocess
import time
from pathlib import Path

from . import ayar, bulgu

AJAN_DESENI = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
WINDOWS_AYGIT = {"con", "prn", "aux", "nul", *(f"com{i}" for i in range(1, 10)), *(f"lpt{i}" for i in range(1, 10))}
ORTAM_ADI = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
YASAK_ORTAM = {"LD_PRELOAD", "LD_LIBRARY_PATH", "LD_AUDIT", "PYTHONSTARTUP", "BASH_ENV", "ENV"}
# Ev dizininde salt okunur bağlanması reddedilen hassas konumlar.
HASSAS = (".ssh", ".gnupg", ".config", ".local/share", ".aws", ".kube", ".docker", ".netrc", ".password-store",
          ".mozilla", ".pki", ".git-credentials", ".npmrc", ".pypirc", ".cargo/credentials", ".cargo/credentials.toml")
ETC_IZINLI = ("/etc/ld.so.cache", "/etc/ld.so.conf", "/etc/ld.so.conf.d", "/etc/ssl", "/etc/ca-certificates",
              "/etc/localtime", "/etc/nsswitch.conf", "/etc/alternatives", "/etc/hosts")

VARSAYILAN = {"cpu_sn": 60, "bellek_mb": 1024, "surec": 64, "dosya_mb": 64, "acik_dosya": 256, "sure_sn": 120,
              "disk_mb": 512, "kanit_dosya_kb": 1024, "kanit_toplam_kb": 8192}

# Kumun içinde sınırları koyan küçük yardımcı: setrlimit sonra execvp. (Python yalıtılmış kipte, site'sız.)
_SINIR_YARDIMCISI = (
    "import os,sys,resource as r\n"
    "c,b,p,f,n=(int(x) for x in sys.argv[1:6])\n"
    "for k,v in ((r.RLIMIT_CPU,c),(r.RLIMIT_AS,b),(r.RLIMIT_NPROC,p),(r.RLIMIT_FSIZE,f),(r.RLIMIT_NOFILE,n),"
    "(r.RLIMIT_CORE,0)):\n"
    "  r.setrlimit(k,(v,v))\n"
    "os.execvp(sys.argv[6],sys.argv[6:])\n")


class KumYok(RuntimeError):
    """Kum denetimlerinden biri sağlanamıyor; komut çalıştırılmadı."""


class AktarmaHata(ValueError):
    pass


def ajan_gecerli(ajan: str) -> bool:
    return bool(AJAN_DESENI.match(ajan or "")) and ajan not in WINDOWS_AYGIT


def ajan_dogrula(ajan: str) -> str:
    if not ajan_gecerli(ajan):
        raise ValueError(f"geçersiz ajan kimliği: {ajan!r} (küçük harf, ^[a-z0-9][a-z0-9_-]{{0,63}}$, aygıt adı değil)")
    return ajan


def bwrap_yolu() -> str | None:
    return shutil.which("bwrap")


def _python_yolu() -> str:
    for aday in ("/usr/bin/python3", shutil.which("python3") or ""):
        if aday and os.path.isfile(aday) and aday.startswith("/usr/"):
            return aday
    raise KumYok("kum içinde çalışacak /usr altında python3 yok (sınır yardımcısı için)")


def _hassas_mi(yol: Path) -> bool:
    ev = Path.home().resolve()
    yol = yol.resolve()
    if yol == ev or ev.is_relative_to(yol):
        return True  # ev dizinini ya da onu içeren bir kökü bağlamak
    for h in HASSAS:
        k = (ev / h).resolve()
        if yol == k or yol.is_relative_to(k) or k.is_relative_to(yol):
            return True
    return False


def _veri_altinda_mi(yol: Path) -> bool:
    v = ayar.veri_dizini().resolve()
    y = yol.resolve()
    return y == v or y.is_relative_to(v) or v.is_relative_to(y)


def _kok_baglamalari() -> list[str]:
    arg = ["--ro-bind", "/usr", "/usr"]
    for ad in ("bin", "sbin", "lib", "lib64", "lib32"):
        p = Path("/") / ad
        if p.is_symlink():
            arg += ["--symlink", os.readlink(p), str(p)]
        elif p.is_dir():
            arg += ["--ro-bind", str(p), str(p)]
    for e in ETC_IZINLI:
        if os.path.exists(e):
            arg += ["--ro-bind", e, e]
    return arg


def bwrap_argv(hedef: Path | None, calisma: Path, salt_okunur: list[Path], ortam: dict[str, str],
               sinir: dict, komut: list[str], kopya: bool) -> list[str]:
    bw = bwrap_yolu()
    if not bw:
        raise KumYok("bwrap (bubblewrap) yok: `pacman -S bubblewrap` (kendiniz kurun); kod çalıştırılmadı")
    arg = [bw, "--unshare-all", "--unshare-user", "--die-with-parent", "--new-session", "--clearenv", "--disable-userns",
           *_kok_baglamalari(), "--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp",
           "--bind", str(calisma), "/calisma"]
    if hedef is not None:
        arg += ["--ro-bind", str(hedef), "/hedef"]
    for i, ro in enumerate(salt_okunur):
        arg += ["--ro-bind", str(ro), f"/ek/{i}"]
    temel = {"PATH": "/usr/local/bin:/usr/bin:/bin", "HOME": "/calisma/ev", "TMPDIR": "/calisma/tmp",
             "XDG_CACHE_HOME": "/calisma/onbellek", "LANG": "C.UTF-8", "PYTHONDONTWRITEBYTECODE": "1"}
    for k, v in {**temel, **ortam}.items():
        arg += ["--setenv", k, v]
    calisma_ici = "/calisma/kopya" if kopya else ("/hedef" if hedef is not None else "/calisma")
    arg += ["--chdir", calisma_ici]
    mb = 1024 * 1024
    arg += [_python_yolu(), "-I", "-S", "-c", _SINIR_YARDIMCISI, str(sinir["cpu_sn"]), str(sinir["bellek_mb"] * mb),
            str(sinir["surec"]), str(sinir["dosya_mb"] * mb), str(sinir["acik_dosya"]), *komut]
    return arg


def _boyut(kok: Path) -> int:
    toplam = 0
    for dizin, altlar, dosyalar in os.walk(kok, followlinks=False):
        for ad in dosyalar + altlar:
            try:
                st = os.lstat(os.path.join(dizin, ad))
            except OSError:
                continue
            if stat.S_ISREG(st.st_mode):
                toplam += st.st_size
    return toplam


def _bosalt(kok: Path):
    for p in kok.iterdir():
        if p.is_dir() and not p.is_symlink():
            shutil.rmtree(p, ignore_errors=True)
        else:
            try:
                p.unlink()
            except OSError:
                pass


# --- güvenli kanıt aktarma -------------------------------------------------------------------------------------

def _goreli_parcalar(goreli: str) -> list[str]:
    if not goreli or goreli.startswith("/") or "\\" in goreli or "\x00" in goreli:
        raise AktarmaHata(f"geçersiz göreli yol: {goreli!r}")
    parcalar = goreli.split("/")
    if any(p in ("", ".", "..") for p in parcalar):
        raise AktarmaHata(f"geçersiz yol bileşeni: {goreli!r}")
    return parcalar


def dizin_tanitici(yol: Path) -> int:
    """Sembolik bağ izlemeden dizin tanıtıcısı (Python'da varsayılan olarak miras alınmaz)."""
    return os.open(yol, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)


def aktar(kaynak_kok_fd: int, hedef_kok_fd: int, goreli: str, dosya_sinir: int, kalan: int) -> int:
    """Tek dosyayı güvenle aktarır; aktarılan bayt sayısını döner. Her ihlalde AktarmaHata."""
    parcalar = _goreli_parcalar(goreli)
    acilan: list[int] = []
    try:
        fd = kaynak_kok_fd
        for p in parcalar[:-1]:
            try:
                fd = os.open(p, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            except OSError as e:
                raise AktarmaHata(f"{goreli}: dizin bileşeni açılamadı ({p}): {e.strerror}") from None
            acilan.append(fd)
        try:
            kfd = os.open(parcalar[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
        except OSError as e:
            raise AktarmaHata(f"{goreli}: açılamadı (sembolik bağ ya da yok): {e.strerror}") from None
        acilan.append(kfd)
        st = os.fstat(kfd)
        if not stat.S_ISREG(st.st_mode):
            raise AktarmaHata(f"{goreli}: düzenli dosya değil")
        if st.st_nlink != 1:
            raise AktarmaHata(f"{goreli}: bağ sayısı {st.st_nlink} (1 olmalı)")
        if st.st_size > dosya_sinir or st.st_size > kalan:
            raise AktarmaHata(f"{goreli}: boyut sınırı aşıldı ({st.st_size} bayt)")
        parcalar_veri, okunan = [], 0
        while okunan <= st.st_size:
            blok = os.read(kfd, min(65536, st.st_size - okunan + 1))
            if not blok:
                break
            okunan += len(blok)
            if okunan > st.st_size:
                raise AktarmaHata(f"{goreli}: okurken büyüdü")
            parcalar_veri.append(blok)
        st2 = os.fstat(kfd)
        if (st2.st_ino, st2.st_dev, st2.st_size, st2.st_nlink, stat.S_IFMT(st2.st_mode)) != (
                st.st_ino, st.st_dev, st.st_size, st.st_nlink, stat.S_IFMT(st.st_mode)) or okunan != st.st_size:
            raise AktarmaHata(f"{goreli}: okuma sırasında değişti")
        # hedef tarafı
        hfd = hedef_kok_fd
        for p in parcalar[:-1]:
            try:
                os.mkdir(p, 0o700, dir_fd=hfd)
            except FileExistsError:
                pass
            try:
                hfd = os.open(p, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=hfd)
            except OSError as e:
                raise AktarmaHata(f"{goreli}: hedef dizin bileşeni güvensiz ({p}): {e.strerror}") from None
            acilan.append(hfd)
        try:
            yfd = os.open(parcalar[-1], os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=hfd)
        except FileExistsError:
            raise AktarmaHata(f"{goreli}: kanıt dizininde zaten var") from None
        acilan.append(yfd)
        yst = os.fstat(yfd)
        if not stat.S_ISREG(yst.st_mode) or yst.st_nlink != 1:
            raise AktarmaHata(f"{goreli}: hedef dosya doğrulanamadı")
        veri = b"".join(parcalar_veri)
        yazilan = 0
        while yazilan < len(veri):
            yazilan += os.write(yfd, veri[yazilan:])
        return len(veri)
    finally:
        for f in reversed(acilan):
            if f not in (kaynak_kok_fd, hedef_kok_fd):
                try:
                    os.close(f)
                except OSError:
                    pass


# --- çalıştırma ---------------------------------------------------------------------------------------------------

def ajan_dizinleri(kok: Path, ajan: str) -> tuple[Path, Path]:
    ajan_dogrula(ajan)
    ad = ayar.dizin_hazirla(kok / "ajanlar" / ajan)
    return ayar.dizin_hazirla(ad / "calisma"), ayar.dizin_hazirla(ad / "kanit")


def calistir(komut: list[str], kok: Path, ajan: str, hedef: Path | None = None, kopya: bool = False,
             kanitlar: list[str] | None = None, salt_okunur: list[str] | None = None,
             ortam: list[str] | None = None, sinir: dict | None = None) -> dict:
    if not komut:
        raise ValueError("çalıştırılacak komut yok (`guvenlik kum ... -- <komut>`)")
    s = {**VARSAYILAN, **{k: v for k, v in (sinir or {}).items() if v}}
    for k, v in s.items():
        if not isinstance(v, int) or v <= 0:
            raise ValueError(f"geçersiz sınır: {k}={v}")
    calisma, kanit = ajan_dizinleri(kok, ajan)
    if hedef is not None:
        hedef = Path(hedef).resolve()
        if not hedef.is_dir():
            raise ValueError(f"hedef dizin değil: {hedef}")
        if _veri_altinda_mi(hedef):
            raise ValueError(f"guvenlik veri dizini kuma bağlanamaz: {hedef}")
        if _hassas_mi(hedef):
            raise ValueError(f"hedef ev dizininin kendisi/üstü ya da hassas bir konum: {hedef}")
    ek = []
    for ro in salt_okunur or []:
        p = Path(ro).resolve()
        if not p.exists() or _hassas_mi(p) or _veri_altinda_mi(p):
            raise ValueError(f"salt okunur bağlama reddedildi (yok ya da hassas): {ro}")
        ek.append(p)
    env: dict[str, str] = {}
    for parca in ortam or []:
        ad, esit, deger = parca.partition("=")
        if not esit or not ORTAM_ADI.match(ad) or ad in YASAK_ORTAM:
            raise ValueError(f"geçersiz ortam ataması: {parca!r} (AD=DEGER)")
        if bulgu.bilinen_sirlari_maskele(deger) != deger:
            raise ValueError(f"{ad}: değer bilinen bir sır biçiminde; kumda gerçek sır kullanılmaz")
        env[ad] = deger
    for alt in ("ev", "tmp", "onbellek"):
        ayar.dizin_hazirla(calisma / alt)
    if kopya:
        if hedef is None:
            raise ValueError("--kopya için --hedef gerekir")
        kopya_dizini = calisma / "kopya"
        if kopya_dizini.exists():
            shutil.rmtree(kopya_dizini)
        shutil.copytree(hedef, kopya_dizini, symlinks=True,
                        ignore=shutil.ignore_patterns(".git", "node_modules", "__pycache__", ".venv", "venv"))
    argv = bwrap_argv(hedef, calisma, ek, env, s, list(komut), kopya)
    # Tanıtıcılar kum başlamadan açılır ve kuma geçmez (O_CLOEXEC; pass_fds boş).
    calisma_fd, kanit_fd = dizin_tanitici(calisma), dizin_tanitici(kanit)
    bas = time.time()
    zaman_asimi = False
    try:
        sur = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                               start_new_session=True, close_fds=True, env={"PATH": "/usr/bin:/bin"})
        try:
            cikti, hata = sur.communicate(timeout=s["sure_sn"])
        except subprocess.TimeoutExpired:
            zaman_asimi = True
            try:
                os.killpg(sur.pid, signal.SIGKILL)
            except OSError:
                pass
            cikti, hata = sur.communicate()
        sure = round(time.time() - bas, 2)
        disk = _boyut(calisma)
        disk_asimi = disk > s["disk_mb"] * 1024 * 1024
        aktarilan, reddedilen = [], []
        if disk_asimi:
            _bosalt(calisma)
            reddedilen = [{"yol": k, "neden": "disk sınırı aşıldı; çalışma dizini boşaltıldı"} for k in kanitlar or []]
        else:
            kalan = s["kanit_toplam_kb"] * 1024
            for goreli in kanitlar or []:
                try:
                    n = aktar(calisma_fd, kanit_fd, goreli, s["kanit_dosya_kb"] * 1024, kalan)
                    kalan -= n
                    aktarilan.append(f"ajanlar/{ajan}/kanit/{goreli}")
                except AktarmaHata as e:
                    reddedilen.append({"yol": goreli, "neden": str(e)})
    finally:
        os.close(calisma_fd)
        os.close(kanit_fd)
    kayit = {"ajan": ajan, "komut": list(komut), "hedef_bagli": hedef is not None, "kopya": kopya,
             "sinirlar": s, "ortam_adlari": sorted(env), "ortam_degerleri": env,
             "ag": "yok (yeni ağ ad alanı, yalnız loopback)", "cikis_kodu": None if zaman_asimi else sur.returncode,
             "zaman_asimi": zaman_asimi, "sure_sn": sure, "disk_bayt": disk, "disk_asimi": disk_asimi,
             "stdout": bulgu.bilinen_sirlari_maskele(cikti.decode("utf-8", "replace")[-8000:]),
             "stderr": bulgu.bilinen_sirlari_maskele(hata.decode("utf-8", "replace")[-8000:]),
             "aktarilan": aktarilan, "reddedilen": reddedilen,
             "zaman": time.strftime("%Y-%m-%dT%H:%M:%S")}
    # Kayıt dosyasını güvenilir ana süreç yazar (kanıt kökü kuma hiç bağlanmadı).
    ad = f"kum-{time.strftime('%Y%m%d-%H%M%S')}-{os.getpid()}.json"
    ayar.json_yaz(kanit / ad, kayit)
    kayit["kayit"] = f"ajanlar/{ajan}/kanit/{ad}"
    return kayit


def bagimsiz_kok() -> Path:
    """Denetim dışı kullanım için kum kökü."""
    return ayar.dizin_hazirla(ayar.veri_dizini() / "kum")


def kayit_json(kayit: dict) -> str:
    return json.dumps(kayit, ensure_ascii=False, indent=1)
