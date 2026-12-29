"""Tam yetkide neyin sormadan onaylanacağı: izin istekleri ve asistanın kendi evet/hayır soruları.

İlke "şüphede sor": tehlikeli olanı aramak yerine tanınan sıradan iş onaylanır. Tanınmayan komut, seçenek, yol ya da
soru sözcüğü kullanıcıya sorulur. Her denetim girdinin boyuyla doğrusal sürer; AZAMI'yi aşan istek okunmadan sorulur.
Betik dosyasının (`python3 x.py`, `./x.sh`, `make`) içindeki iş görülmez; bu sınır README'de yazılıdır.
"""

from __future__ import annotations

import re

AZAMI = 4000        # karakter; daha uzun istek sorulur
SORU_AZAMI = 6000   # yanıtın tamamı bu boyu aşarsa soru kendiliğinden onaylanmaz
SOZCUK_AZAMI = 400

# ------------------------------------------------------------------------------------------------------ gizli ve korunan
# Yalın sözcük eşlemesi (içinde sınırsız tekrar yok): tırnak ve ters bölü ayıklanmış metinde aranır.
_GIZLI_RE = re.compile(
    r"\.(?:ssh|gnupg|netrc|aws|kube|npmrc|pypirc|pgpass|pem|key|p12|pfx|jks|kdbx|keystore|claude|gemini|codex|bellek|"
    r"git-credentials|password-store)(?![\w-])|"
    r"(?<![\w-])(?:\.|_)agents?(?![\w-])|\.(?:antigravity|gemini|claude)-plugin(?![\w-])|"
    r"(?<!process)(?<!meta)\.env(?![a-z0-9_])|\.claude\.json|\.docker/config|\.config/(?:gh|opencode|rclone)|"
    r"credential|id_rsa|id_ed25519|id_ecdsa|kwallet|keyring|keychain|secret|(?<![a-z])tokens?(?![a-z])|password|passwd|"
    r"shadow(?![\w])|authorized_keys|known_hosts|sudoers|cookies|settings(?:\.local)?\.json|opencode\.jsonc?|hooks\.json|"
    r"mcp_config\.json|plugins\.json|gemini-extension\.json|policy\.json|gate\.py|\.git/|/environ(?![\w])|"
    r"telegram-yonlendirici|asistan-oc|local/share/opencode|/run/user|(?<![\w-])pin(?![\w-])|--dangerously|--yolo", re.I)
# Ev dizini dışında yazılabilen kökler; sistem dizinleri yok.
_YAZ_KOK = ("/tmp/", "/var/tmp/", "/mnt/", "/media/", "/run/media/", "/srv/")
_NOKTALI_OKU = frozenset(
    ". .. .github .gitignore .gitattributes .gitmodules .editorconfig .prettierrc .eslintrc .dockerignore .venv .nvmrc "
    ".python-version .pre-commit-config .gitlab-ci .coveragerc .flake8 .pylintrc .ruff .vscode .circleci .cache".split())
_NOKTALI_YAZ = frozenset(". .. .github .gitignore .gitattributes .editorconfig .prettierrc .eslintrc .dockerignore .nvmrc "
                         ".python-version .coveragerc .flake8 .pylintrc .ruff".split())
_EV_RE = re.compile(r"^(?:/" + r"home/[^/]+|/root|/var/" + r"home/[^/]+)(?=/|$)")
_KONTROL_RE = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f\u200b-\u200f\u2028-\u202e\u2060-\u2069\ufeff]")


def _gizli(metin: str) -> bool:
    return bool(_GIZLI_RE.search(metin) or _GIZLI_RE.search(metin.replace("\\", "").replace("'", "").replace('"', "")))


def _parcalar(yol: str) -> tuple[str, list[str]] | None:
    """(kök, parçalar): kök "~" (ev), "/" (sistem) ya da "" (göreli). Anlaşılamayan yol None."""
    yol = yol.replace("${HOME}", "~", 1) if yol.startswith("${HOME}") else yol.replace("$HOME", "~", 1) \
        if re.match(r"\$HOME(?:/|$)", yol) else yol
    yol = re.sub(r"^\$(?:PWD|\{PWD\})(?=/|$)", ".", yol)
    if "$" in yol or "`" in yol:
        return None
    yol = _EV_RE.sub("~", yol, count=1)
    if yol.startswith("~") and yol[1:2] not in ("", "/"):
        return None  # ~başkası
    kok = "~" if yol.startswith("~") else "/" if yol.startswith("/") else ""
    ham = [p for p in yol[1 if kok else 0:].split("/") if p and p != "."]
    if kok:  # mutlak yolda ".." çözülür: ~/proje/../.bashrc ev dizinidir
        temiz: list[str] = []
        for p in ham:
            if p != "..":
                temiz.append(p)
            elif temiz:
                temiz.pop()
            else:
                return None
        ham = temiz
        if kok == "/" and ham[:1] in (["home"], ["root"]):
            return None
    else:  # göreli yolda da çözülür: src/../.. üst klasördür
        temiz = []
        for p in ham:
            if p == ".." and temiz and temiz[-1] != "..":
                temiz.pop()
            else:
                temiz.append(p)
        ham = temiz
    return kok, ham


def _noktali_ad(p: str) -> str:
    """".eslintrc.json" → ".eslintrc"; "." ve ".." olduğu gibi."""
    return p if p in (".", "..") else "." + p[1:].split(".")[0]


def okunur(yol: str) -> bool:
    """Okuma hedefi sıradan mı? Ev dizinindeki gizli klasörler, tamamı taranacak kökler ve aygıtlar sorulur."""
    if not yol or _gizli(yol):
        return False
    if yol == "/dev/null":
        return True
    r = _parcalar(yol)
    if r is None:
        return False
    kok, p = r
    if any(x.startswith(".") and (_noktali_ad(x) not in _NOKTALI_OKU or re.search(r"[*?\[{]", x)) for x in p):
        return False
    if any("{." in x or ",." in x for x in p):
        return False
    adsiz = [x for x in p if x not in ("..", "*", "**")]
    if kok == "~":
        return bool(adsiz)
    if kok == "/":
        return bool(adsiz) and p[0] not in ("dev", "proc", "sys", "run", "boot") or p[:2] == ["run", "media"]
    return bool(adsiz) or ".." not in p  # üst klasörün tamamı ev dizini olabilir


def yazilir(yol: str) -> bool:
    """Yazma hedefi sıradan mı? Kabuk başlangıç dosyaları, systemd birimleri, ~/bin, ayar ve sistem dizinleri sorulur."""
    if not okunur(yol) or re.search(r"[*?\[{]", yol):
        return False
    kok, p = _parcalar(yol) or ("/", [])
    if any(x.startswith(".") and _noktali_ad(x) not in _NOKTALI_YAZ for x in p):
        return False
    if any(x.endswith((".service", ".timer", ".socket", ".desktop")) for x in p):
        return False
    if "bellek-vault" in p:  # kasa kayıtları yalnız bellek komutuyla yazılır
        return False
    if kok == "~":
        return p[0] not in ("bin",)
    if ".." in p and [x for x in p if x != ".."][:1] == ["bin"]:  # ../bin ev dizinindeki PATH klasörü olabilir
        return False
    if kok == "/":
        return any(("/" + "/".join(p) + "/").startswith(k) for k in _YAZ_KOK) and len(p) > 1
    return p.count("..") < 2


# ------------------------------------------------------------------------------------------------------ kabuk ayrıştırma
class _Suphe(Exception):
    """Komut güvenle ayrıştırılamadı ya da sıradan değil: sorulur."""


class _S(str):
    """Tırnağı çözülmüş sözcük. `tirnak`: içinde tırnaklı parça vardı (seçenek/yol yine denetlenir)."""
    tirnak = False


_TEK_AYRAC = re.compile(r"\{[\w-]*\}")


def _ayristir(komut: str) -> list[tuple[list[_S], list[tuple[str, str]]]]:
    """Kabuk satırı → [(sözcükler, [(yönlendirme, hedef)])]. Alt kabuk, komut/süreç değiştirme, here-doc ve $'…'
    çözülmez: _Suphe. Tek geçişlidir."""
    komutlar: list = []
    sozcukler: list[_S] = []
    yonler: list[tuple[str, str]] = []
    parca: list[str] = []
    var = tirnakli = False
    bekleyen: str | None = None
    i, n = 0, len(komut)

    def sozcuk_bitir():
        nonlocal var, tirnakli, bekleyen
        if var:
            s = _S("".join(parca))
            s.tirnak = tirnakli
            if bekleyen is not None:
                yonler.append((bekleyen, s))
                bekleyen = None
            else:
                sozcukler.append(s)
        parca.clear()
        var = tirnakli = False

    def komut_bitir():
        nonlocal sozcukler, yonler
        sozcuk_bitir()
        if bekleyen is not None:
            raise _Suphe
        if sozcukler or yonler:
            komutlar.append((sozcukler, yonler))
        sozcukler, yonler = [], []

    while i < n:
        c = komut[i]
        if c == "\\":
            if i + 1 >= n:
                raise _Suphe
            if komut[i + 1] != "\n":
                parca.append(komut[i + 1])
                var = tirnakli = True
            i += 2
            continue
        if c == "'":
            j = komut.find("'", i + 1)
            if j < 0:
                raise _Suphe
            parca.append(komut[i + 1:j].replace("$", "\ue000"))  # tek tırnakta $ açılmaz
            var = tirnakli = True
            i = j + 1
            continue
        if c == '"':
            i += 1
            var = tirnakli = True
            while True:
                if i >= n:
                    raise _Suphe
                d = komut[i]
                if d == '"':
                    i += 1
                    break
                if d == "`" or (d == "$" and komut[i + 1:i + 2] == "("):
                    raise _Suphe
                if d == "\\" and i + 1 < n and komut[i + 1] in '$`"\\\n':
                    if komut[i + 1] != "\n":
                        parca.append("\ue000" if komut[i + 1] == "$" else komut[i + 1])
                    i += 2
                    continue
                parca.append(d)
                i += 1
            continue
        if c == "`" or (c == "$" and komut[i + 1:i + 2] in ("(", "'", '"')) or (c in "<>" and komut[i + 1:i + 2] == "("):
            raise _Suphe
        if c in "()":
            raise _Suphe
        if c == "{" and not _TEK_AYRAC.match(komut, i):  # tırnaksız {a,b} ve {1..9} seçenek ya da yol gizler
            raise _Suphe
        if c == "#" and not var:  # açıklama satır sonuna dek
            j = komut.find("\n", i)
            i = n if j < 0 else j
            continue
        if c in " \t":
            sozcuk_bitir()
            i += 1
            continue
        if c in "<>" or (c == "&" and komut[i + 1:i + 2] == ">"):
            if var and "".join(parca).isdigit() and not tirnakli:
                parca.clear()
                var = False
            sozcuk_bitir()
            if bekleyen is not None:
                raise _Suphe
            m = re.compile(r"&>>|&>|<<<|<<|<>|<&|<|>>|>&|>\||>").match(komut, i)
            isl = m.group(0)
            if isl in ("<<", "<<<", "<>"):
                raise _Suphe
            i = m.end()
            bekleyen = isl
            continue
        if c in ";&|\n":
            komut_bitir()
            i += 1
            continue
        parca.append(c)
        var = True
        i += 1
    komut_bitir()
    if len(komutlar) > 60 or sum(len(s) for s, _ in komutlar) > SOZCUK_AZAMI:
        raise _Suphe
    return komutlar


def _yon_uygun(isl: str, hedef: str) -> bool:
    if isl in (">&", "<&"):
        return hedef in ("1", "2", "0", "-") or hedef == "/dev/null"
    if hedef == "/dev/null":
        return True
    if isl == "<":
        return okunur(hedef)
    if isl in (">>", "&>>"):
        return yazilir(hedef)
    return hedef.startswith("/tmp/") and yazilir(hedef)  # `>` var olan dosyayı sıfırlar


# ------------------------------------------------------------------------------------------------------ komut kuralları
def _bayrak(arg: list[str], kisa: str = "", uzun: str = "", degerli: str = "") -> list[str]:
    """Yalnız izinli seçenekler; geriye konum argümanları kalır. `degerli`: değer alan seçenekler ("-m --message")."""
    uzunlar, degerliler, konum = set(uzun.split()), set(degerli.split()), []
    i = 0
    while i < len(arg):
        a = arg[i]
        i += 1
        if a == "--":
            konum += arg[i:]
            break
        if not a.startswith("-") or a == "-":
            konum.append(a)
        elif a in degerliler:
            if i >= len(arg):
                raise _Suphe
            _deger(arg[i])
            i += 1
        elif a.startswith("--"):
            ad, esit, deger = a.partition("=")
            if ad in degerliler and esit:
                _deger(deger)
            elif ad not in uzunlar or esit:
                raise _Suphe
        else:
            for j, h in enumerate(a[1:], 1):
                if "-" + h in degerliler:
                    if a[j + 1:]:
                        _deger(a[j + 1:])
                    elif i < len(arg):
                        i += 1
                    else:
                        raise _Suphe
                    break
                if h not in kisa and not (h.isdigit() and "#" in kisa):
                    raise _Suphe
    return konum


def _deger(d: str) -> None:
    if "$" in d or "`" in d:
        raise _Suphe


def _sart(kosul) -> None:
    if not kosul:
        raise _Suphe


def _oku_hepsi(yollar) -> None:
    for y in yollar:
        _sart(okunur(y))


_OKUYAN = frozenset("ls cat head tail wc grep egrep fgrep rg stat file du df cmp diff cut tr column nl realpath readlink "
                    "dirname basename pwd echo true false test [ whoami id uname which type sleep sha256sum sha1sum md5sum "
                    "cksum seq ps pgrep uptime free lsblk comm paste fold fmt strings od hexdump jq less more : printf nproc "
                    "tree sort uniq date hostname cd".split())
_OKUYAN_YASAK = {  # okuyan komutu yazan ya da çalıştıran yapan seçenekler
    "sort": ("-o", "--o", "--co", "-T", "--te"), "rg": ("--pre", "--hostname-bin"), "tree": ("-o",),
    "date": ("-s", "--s"), "printf": ("-v",), "file": ("-C", "--c"), "less": ("-o", "-O", "--log", "--LOG", "-k", "+"),
    "more": ("+",), "tail": (), "jq": (),
}


_YOLA_BAKMA = frozenset("echo printf : true false test [ sed awk find curl ls du df stat which type dirname basename ps pgrep seq tr".split())
_CIKTI_SEC = re.compile(r"-o|--?(?:out|junit|report|cov-?report|target-?dir|log-?file|html|xml|json|result|record|resultlog|"
                        r"(?:cover|cpu|mem|block|mutex)?profile|trace)[\w.-]*\Z", re.I)


def _gomulu(a: str) -> str:
    """Seçeneğe bitişik yol: `--file=X`, `-f/X`, `-he../x`."""
    ad, esit, v = a.partition("=")
    if esit and a.startswith("-"):
        return v
    m = re.search(r"[~/]|\.\./", a)
    return a[m.start():] if m else ""


def _yol_denetle(arg: list[str], uygun) -> None:
    """Seçenek değeri olarak ya da konumda verilen ev, sistem, noktalı ve üst dizin yolları."""
    for a in arg:
        if a.startswith("-"):
            y = _gomulu(a)
        elif a.startswith(("/", "~", "../")) or "/../" in a or (a.startswith(".") and a not in (".", "..")):
            y = a
        elif re.match(r"^[A-Za-z0-9_@^.-]+:(?:[~/]|\.\./)", a) and "://" not in a and "::" not in a:
            y = a
        else:
            y = ""
        if y == "/dev/null" or "://" in y:
            continue
        parcalar = [p for p in y.split(":") if p] if (":" in y and "::" not in y) else [y]
        for p in parcalar:
            if p == "/dev/null":
                continue
            if p.startswith((".", "~")) or "/" in p:
                _sart(uygun(p))


def _cikti(y: str) -> bool:
    return y == "/dev/null" or yazilir(y) and bool(
        y.startswith("/tmp/") or re.match(r"(?:\./)?(?:bin|build|dist|out|target|coverage|reports?)/", y) or
        re.search(r"[\w-]\.(?:xml|out|log|html|prof)\Z", y))


def _yapi(arg: list[str]) -> None:
    """Derleme ve sınama araçları: çıktı var olan dosyayı ezmesin, hiçbir yol ev ayarına ya da ~/bin'e gitmesin."""
    _yol_denetle(arg, yazilir)
    for i, a in enumerate(arg):
        if a.startswith("-") and _CIKTI_SEC.match(a.split("=")[0]):
            y = a.partition("=")[2] or (arg[i + 1] if "=" not in a and i + 1 < len(arg) and not arg[i + 1].startswith("-") else "")
            _sart(not re.search(r"[/.~]", y) or _cikti(y))
            _sart(y or a.split("=")[0] not in ("-o", "--output"))
            _sart(a.split("=")[0] not in ("-o", "--output") or _cikti(y))


def _okuyan(ad: str, arg: list[str]) -> None:
    for a in arg:
        _sart(not any(a.startswith(y) for y in _OKUYAN_YASAK.get(ad, ())))
    if ad == "cd":
        _sart(len(arg) == 1 and arg[0] != "-")
        if arg == [".."]:
            return
        _sart(okunur(arg[0]))
        return
    if ad in ("sort", "tree"):
        _sart(not any(re.match(r"-[a-zA-Z]*o", a) for a in arg))
    konum = [a for a in arg if not a.startswith("-") or a == "-"]
    if ad == "uniq":
        _sart(len(konum) < 2)
    if ad == "hostname":
        _sart(not konum)
    if ad in ("date",):
        _sart(all(a.startswith("+") or a.startswith("-") for a in arg))
    if ad in ("echo", "printf", "true", "false", ":", "sleep", "seq", "tr", "date", "test", "["):
        return
    if ad == "ps":  # BSD "e" süreçlerin ortam değişkenlerini döker
        _sart(not any(re.fullmatch(r"[a-zA-Z]*e[a-zA-Z]*", a) and not (i and re.fullmatch(r"-[a-zA-Z]*[oOCpuUgGtq]|--(?:pid|ppid|user|group|sort|format|tty|sid)", arg[i - 1]))
                       for i, a in enumerate(arg)))
    if ad == "jq":
        _sart(not any(re.search(r"\benv\b|ENV", a) for a in arg))
    if ad in ("grep", "egrep", "fgrep", "rg"):
        _sart(not any(re.fullmatch(r"[./*]*\.\.[./*]*", k) for k in konum[1:]))  # üst klasörün tamamı ev dizini olabilir
    kalipli = any(re.match(r"-[a-zA-Z0-9]*[ef]|--(?:reg|fil|from)", a) for a in arg)
    if ad in ("grep", "egrep", "fgrep", "rg", "jq") and konum and not kalipli:
        konum = konum[1:]  # ilk konum argümanı kalıp/süzgeçtir (gizli söz denetimi hepsinde yapılır)
    if ad in ("ls", "du", "df", "stat", "which", "type", "dirname", "basename", "ps", "pgrep"):
        return  # içerik okumaz; gizli adlar genel denetimde yakalanır
    _oku_hepsi(k for k in konum if k != "-")


_GIT_OKUYAN = frozenset("status log diff show rev-parse ls-files ls-tree blame describe shortlog merge-base rev-list name-rev "
                        "count-objects for-each-ref show-ref check-ignore whatchanged version help cat-file diff-tree".split())
_GIT_OKUYAN_YASAK = ("--out", "--ext", "--textc", "-O", "--open", "--exec", "--upload", "--filters", "-o")
_UZAK_AD = re.compile(r"[A-Za-z0-9][\w.-]*\Z")
_DAL_AD = re.compile(r"[A-Za-z0-9_][\w./-]*\Z")
_ACIK_REF = re.compile(r"(?:main|master|develop|dev|trunk|HEAD|-|v?\d+(?:\.\d+)+(?:-[\w.]+)?|[0-9a-f]{7,40})\Z")


def _git_alt_komut(arg: list[str]) -> tuple[list[str], str, list[str]]:
    """(-C dizinleri, alt komut, kalan argümanlar). Tanınmayan üst seçenek _Suphe."""
    i, dizinler = 0, []
    while i < len(arg) and arg[i].startswith("-"):
        if arg[i] == "-C" and i + 1 < len(arg):
            _sart(arg[i + 1] == ".." or okunur(arg[i + 1]))
            dizinler.append(arg[i + 1])
            i += 2
        elif arg[i] in ("--no-pager", "-P", "--version", "--no-optional-locks"):
            i += 1
        else:
            raise _Suphe  # -c takma ad/kanca tanımlayabilir; --git-dir, --exec-path…
    _sart(sum(".." in d for d in dizinler) <= 1)
    if i >= len(arg):
        return dizinler, "", []
    return dizinler, arg[i], arg[i + 1:]


def _git_salt_okur(arg: list[str]) -> bool:
    try:
        _, alt, _ = _git_alt_komut(arg)
        return not alt or alt in _GIT_OKUYAN
    except _Suphe:
        return False


def _git(arg: list[str]) -> None:
    dizinler, alt, a = _git_alt_komut(arg)
    _sart(not any(map(_gecici, dizinler)))
    if not alt:
        return
    if alt in _GIT_OKUYAN:
        _sart(not any(x.startswith(_GIT_OKUYAN_YASAK) for x in a))
        _sart(not any(x.startswith("-c") for x in a) or alt != "blame")
        _sart(alt != "diff" or "--no-index" not in a)
        _sart(alt != "help" or not any(x.startswith(("-w", "--web", "-m", "--man", "-i", "--info")) for x in a))
        return
    _sart(all(yazilir(d) and not _disarida(d) for d in dizinler))  # yazan git dış depoda kanca çalıştırabilir
    if alt == "add":
        _bayrak(a, "AuNnv", "--all --update --intent-to-add --dry-run --verbose")
    elif alt == "commit":
        _bayrak(a, "asqv", "--all --signoff --quiet --verbose --no-edit --allow-empty --dry-run",
                "-m --message -F --file")
    elif alt == "push":
        k = _bayrak(a, "uqv", "--set-upstream --tags --follow-tags --quiet --verbose --dry-run --progress --porcelain")
        _sart(not k or _UZAK_AD.match(k[0]))
        _sart(all(_DAL_AD.match(x.split(":")[0]) and x.count(":") < 2 and (":" not in x or _DAL_AD.match(x.split(":")[1]))
                  for x in k[1:]))
    elif alt in ("fetch", "pull"):
        k = _bayrak(a, "aqvt", "--all --quiet --verbose --tags --ff-only --rebase --no-rebase --autostash --dry-run --progress")
        _sart(not k or _UZAK_AD.match(k[0]))
        _sart(all(_DAL_AD.match(x) for x in k[1:]))
    elif alt == "checkout":
        if any(x in ("-b", "--branch") for x in a):
            k = _bayrak(a, "bqt", "--quiet --track")
            _sart(1 <= len(k) <= 2 and all(_DAL_AD.match(x) for x in k))
        else:  # `git checkout <yol>` çalışma kopyasını siler; yalnız açıkça dal/sürüm olan tek ad geçer
            _sart("--" not in a)
            k = _bayrak(a, "q", "--quiet --detach")
            _sart(len(k) == 1 and _ACIK_REF.match(k[0]))
    elif alt == "switch":
        k = _bayrak(a, "cqdt", "--create --quiet --detach --track")
        _sart(k and all(x == "-" or _DAL_AD.match(x) for x in k))
    elif alt == "branch":
        k = _bayrak(a, "arvlqt", "--all --remotes --list --show-current --verbose --merged --no-merged --track --quiet",
                    "--sort --format --contains -u --set-upstream-to --points-at")
        _sart(all(_DAL_AD.match(x) or "*" in x for x in k))
    elif alt == "tag":
        _bayrak(a, "lasn#", "--list --annotate --merged --no-merged", "-m --message --sort --points-at --contains --format")
    elif alt == "stash":
        _sart(not a or a[0].startswith("-") or a[0] in ("push", "list", "show", "apply", "pop"))
        _bayrak(a if not a or a[0].startswith("-") else a[1:], "ukqp", "--include-untracked --keep-index --quiet --index --stat",
                "-m --message")
    elif alt == "merge":
        _bayrak(a, "qn", "--no-ff --ff-only --ff --no-edit --squash --quiet --stat --no-commit", "-m --message")
    elif alt in ("cherry-pick", "revert"):
        _bayrak(a, "xsn", "--no-edit --signoff --no-commit --continue")
    elif alt == "worktree":
        _sart(a and a[0] in ("list", "add"))
        if a[0] == "add":
            k = _bayrak(a[1:], "q", "--detach --quiet", "-b")
            _sart(1 <= len(k) <= 2 and yazilir(k[0]) and (len(k) < 2 or _DAL_AD.match(k[1])))
            for idx, x in enumerate(a[1:]):
                if x == "-b" and idx + 2 < len(a):
                    _sart(_DAL_AD.match(a[idx + 2]))
                elif x.startswith("-b") and len(x) > 2:
                    _sart(_DAL_AD.match(x[2:]))
    elif alt == "remote":
        _sart(not a or a in (["-v"], ["--verbose"]) or a[0] in ("show", "get-url"))
    elif alt == "config":
        _sart(a and a[0] in ("--get", "--get-all", "get"))
    elif alt == "reflog":
        _sart(not a or a[0] == "show")
    elif alt == "submodule":
        _sart(not a or a[0] == "status")
    elif alt == "restore":
        _sart("--staged" in a)
        _bayrak(a, "q", "--staged --quiet")
    elif alt == "reset":
        _sart(len(_bayrak(a, "q", "--quiet --soft --mixed")) <= 1 or "--soft" not in a)
    elif alt == "init":
        _sart(all(yazilir(x) for x in _bayrak(a, "q", "--quiet", "-b --initial-branch")))
    elif alt == "clone":
        k = _bayrak(a, "q", "--quiet --single-branch --no-tags", "--depth -b --branch")
        _sart(1 <= len(k) <= 2 and k[0].startswith("https://") and "@" not in k[0] and (len(k) == 1 or yazilir(k[1])))
    else:
        raise _Suphe


_GH = {"pr": "view list diff status checks", "issue": "view list status", "run": "view list watch", "repo": "view list",
       "release": "view list", "workflow": "view list", "label": "list", "search": "code issues prs repos commits"}


def _gh(arg: list[str]) -> None:
    if arg in (["--version"], ["version"]):
        return
    if arg[:1] == ["api"]:
        k = _bayrak(arg[1:], "i", "--paginate --include --slurp", "--jq -q -H --header --template -t --cache")
        _sart(len(k) == 1 and not k[0].startswith("graphql") and "://" not in k[0])
        return
    _sart(len(arg) >= 2 and arg[1] in _GH.get(arg[0], "").split())


_ISTEMSIZ_BETIK = re.compile(r"publish|deploy|release|upload|clean|purge|destroy|drop|reset|wipe|prod|uninstall|remove|"
                             r"delete|install|migrate|yay[ıi]n|sil", re.I)


def _npm(arg: list[str]) -> None:
    _sart(arg)
    alt, a = arg[0], [x for x in arg[1:]]
    if alt in ("-v", "--version", "ls", "list", "outdated", "view", "why", "explain"):
        return
    if alt in ("test", "t"):
        return
    if alt == "audit":
        _sart(not any("fix" in x for x in a))
    elif alt in ("run", "run-script"):
        _sart(a and re.fullmatch(r"[A-Za-z0-9:_-]+", a[0]) and not _ISTEMSIZ_BETIK.search(a[0]))
    elif alt in ("ci", "install", "i", "add"):
        k = _bayrak(a, "DE", "--save-dev --save-exact --no-audit --no-fund --frozen-lockfile --prefer-offline --dev")
        _sart(all(re.match(r"@?[a-z0-9][\w.-]*(?:/[\w.-]+)?(?:@[\w.^~-]+)?\Z", x) for x in k))
    else:
        raise _Suphe


_PY_MODUL = frozenset("unittest pytest py_compile compileall mypy ruff black isort flake8 pylint coverage json.tool venv pip "
                      "build tox nox".split())


def _python(arg: list[str]) -> None:
    i = 0
    while i < len(arg) and arg[i].startswith("-"):
        a = arg[i]
        if a in ("--version", "-V", "-VV"):
            return
        if a == "-m":
            _sart(i + 1 < len(arg) and arg[i + 1] in _PY_MODUL)
            modul, kalan = arg[i + 1], arg[i + 2:]
            if modul == "pip":
                _pip(kalan)
            elif modul == "json.tool":
                k = _bayrak(kalan, "", "--sort-keys --no-ensure-ascii --compact --json-lines", "--indent")
                _sart(len(k) <= 1)
                _oku_hepsi(k)
            elif modul == "venv":
                for x in _bayrak(kalan, "", "--system-site-packages --without-pip --upgrade-deps"):
                    _sart(yazilir(x) or x in (".venv", "./.venv"))
            else:
                _arac(modul, kalan)
            return
        _sart(re.fullmatch(r"-[uBIEsS]+", a))
        i += 1
    _sart(i < len(arg))
    _betik(arg[i], (".py",))


def _betik(yol: str, sonlar: tuple[str, ...]) -> None:
    """Yalnız çalışma dizini altındaki göreli betik: /tmp, ~ ve .. dışarıdan gelen ya da yeni yazılmış betik olabilir."""
    r = _parcalar(yol)
    _sart(yol.endswith(sonlar) and not yol.startswith(("/", "~", "$")) and r is not None
          and r[0] == "" and ".." not in r[1] and okunur(yol) and not _ISTEMSIZ_BETIK.search(yol.rsplit("/", 1)[-1]))


def _pip(arg: list[str]) -> None:
    _sart(arg)
    if arg[0] in ("list", "show", "freeze", "check", "--version"):
        return
    _sart(arg[0] == "install")
    k = _bayrak(arg[1:], "Uqe", "--upgrade --quiet --editable", "-r --requirement -c --constraint")
    _sart(all(re.match(r"[A-Za-z0-9][\w.\[\],-]*(?:[=<>~!]=?[\w.*]+)?\Z", x) or x in (".",) or
              re.match(r"\.\[[\w,]+\]\Z", x) for x in k))


_ARACLAR = frozenset("pytest unittest tox nox ruff black mypy flake8 pylint isort coverage eslint prettier tsc vitest jest "
                     "py_compile compileall build pyright shellcheck".split())


def _arac(ad: str, arg: list[str]) -> None:
    """Sınama ve biçimleme araçları: proje içinde çalışır; silen ya da dışa yazan seçenekleri sorulur."""
    _sart(not any(x.startswith(("--basetemp", "--rootdir", "-o", "--output", "--config-setting", "--resolve-plugin",
                                "--init", "--pastebin", "--globalSetup", "--cache-clear", "--install-types")) for x in arg))
    _sart(not (ad == "ruff" and arg[:1] == ["clean"]) and not (ad == "coverage" and arg[:1] == ["erase"]))
    _yapi(arg)
    _oku_hepsi(x for x in arg if not x.startswith("-") and "::" not in x and "/" in x)


def _curl(arg: list[str]) -> None:
    i, adres = 0, []
    while i < len(arg):
        a = arg[i]
        i += 1
        if not a.startswith("-"):
            adres.append(a)
        elif a in ("-o", "--output"):
            _sart(i < len(arg) and (arg[i] == "/dev/null" or arg[i].startswith("/tmp/") and yazilir(arg[i])))
            i += 1
        elif a in ("-m", "--max-time", "-w", "--write-out", "--connect-timeout", "-H", "--header", "--retry", "-A"):
            _sart(i < len(arg) and not arg[i].startswith("@") and "$" not in arg[i] and "%output" not in arg[i])
            i += 1
        else:
            _sart(re.fullmatch(r"-[fsSLIiv46]+", a) or
                  a in ("--fail", "--silent", "--show-error", "--location", "--head", "--include", "--compressed"))
    _sart(adres)
    for u in adres:
        _sart(_adres_uygun(u))


def _adres_uygun(u: str) -> bool:
    return bool(re.match(r"https?://[\w.-]+(?::\d+)?(?:[/?#][^\s$`]*)?\Z", u)) and not _gizli(u)


_SYSTEMD_OKU = frozenset("status is-active is-enabled is-failed list-units list-timers list-unit-files show cat".split())


def _systemctl(arg: list[str]) -> None:
    kullanici = "--user" in arg
    k = _bayrak([a for a in arg if a != "--user"], "l", "--no-pager --all --failed --full --quiet", "-n --lines -p --property")
    _sart(k and (k[0] in _SYSTEMD_OKU or (kullanici and k[0] in ("restart", "start") and len(k) == 2)))


def _find(arg: list[str]) -> None:
    _sart(not any(a.startswith(("-exec", "-ok", "-delete", "-fprint", "-fls")) for a in arg))
    yol = []
    for a in arg:
        if a.startswith(("-", "(", "!")):
            break
        yol.append(a)
    # find yalnız ad listeler: ev kökü taranabilir, ama gizli klasör sorulur
    _sart(all(y in ("~", "$HOME", "..") or okunur(y) for y in yol))


def _sed(arg: list[str]) -> None:
    k = _bayrak(arg, "nEr", "--quiet --silent --regexp-extended")  # -i, -e, -f sorulur
    _sart(k)
    b = k[0]
    _sart(re.fullmatch(r"\d*(?:,(?:\d+|\$|\ue000))?[pdq]", b) or
          (len(b) > 3 and b[0] == "s" and not b[1].isalnum() and b.count(b[1]) == 3
           and re.fullmatch(r"[gIp0-9]*", b.rsplit(b[1], 1)[1])))
    _oku_hepsi(k[1:])


def _awk(arg: list[str]) -> None:
    k = _bayrak(arg, "", "", "-F")
    _sart(k and not re.search(r"system|getline|ENVIRON|ARG[VC]|SYMTAB|FUNCTAB|[|>@]", k[0]))
    _oku_hepsi(k[1:])


def _yazan(ad: str, arg: list[str]) -> None:
    if ad == "mkdir":
        k = _bayrak(arg, "pv", "--parents --verbose")
    elif ad == "touch":
        k = _bayrak(arg, "c", "--no-create")
    elif ad == "tee":
        k = _bayrak(arg, "a", "--append")
        _sart(any(a in ("-a", "--append") for a in arg) or all(x == "/dev/null" or x.startswith("/tmp/") for x in k))
        k = [x for x in k if x != "/dev/null"]
    elif ad == "chmod":
        _sart(len(arg) >= 2 and re.fullmatch(r"[ug]?\+x|644|755|600|700", arg[0]))
        k = arg[1:]
    else:  # cp, mv: var olan dosyayı ezebilir; yalnız -n ile geçer
        k = _bayrak(arg, "nrRavp", "--no-clobber --recursive --archive --verbose")
        _sart(any(a == "--no-clobber" or re.fullmatch(r"-[a-zA-Z]*n[a-zA-Z]*", a) for a in arg) and len(k) >= 2)
        _oku_hepsi(k[:-1])
    _sart(k or ad == "tee")
    for y in k:
        _sart(y != "/dev/null" and yazilir(y))


_BELLEK = frozenset("recall show task write projects konu status doctor dispute --help --version".split())
_CARGO = frozenset("build test check run clippy fmt tree metadata bench doc --version".split())
_GO = frozenset("build test vet fmt run list version doc".split())
_ATAMA_RE = re.compile(r"([A-Za-z_]\w*)=(.*)\Z", re.S)
# Yalnız zararsız değişkenler: LESSOPEN, RUSTC, CC gibi adlar komut çalıştırır.
_ATAMA_OLUR = re.compile(r"(?:PYTHONPATH|PYTHONDONTWRITEBYTECODE|PYTHONUNBUFFERED|PYTHONUTF8|PYTHONHASHSEED|CI|DEBUG|VERBOSE|NO_COLOR|"
                         r"FORCE_COLOR|LANG|LC_[A-Z]+|TZ|COLUMNS|LINES|RUST_LOG|RUST_BACKTRACE|CGO_ENABLED|GOOS|GOARCH|NODE_ENV|FOO|"
                         r"[A-Z_]*TEST[A-Z_]*)\Z")
_SISTEM_BIN = re.compile(r"/(?:usr/(?:local/)?)?bin/([\w.+-]+)\Z")
_PROJE_BIN = re.compile(r"(?:\./)?(?:\.?venv/bin|node_modules/\.bin)/([\w.+-]+)\Z")


def _komut(s: list[str], derinlik: int = 0, atama_vardi: bool = False) -> tuple[str, list[str], bool]:
    """Tek komutu denetler; sıradan değilse _Suphe. Dönen: (çözülmüş ad, argümanlar, betik/kod çalıştırır mı)."""
    _sart(derinlik < 4)
    while s and (m := _ATAMA_RE.match(s[0])):
        _sart(_ATAMA_OLUR.match(m[1]) and "$" not in m[2])
        _sart(all(okunur(x) for x in m[2].split(":") if x) if m[1] == "PYTHONPATH" else not re.search(r"[/|;`]", m[2]) or m[1] == "TZ")
        atama_vardi = True
        s = s[1:]
    if not s:
        return "", [], False
    ad, arg = str(s[0]), [str(x) for x in s[1:]]
    for a in arg:  # tanınmayan değişken seçenek ya da yol gizleyebilir
        for d in re.finditer(r"\$(\{?)([A-Za-z_]\w*|.)?(\}?)", a):
            _sart(d[2] in ("HOME", "PWD", "?") and bool(d[1]) == bool(d[3]) or d.group(0) == "$")
        _sart("{" not in a or ad in ("echo", "printf", "grep", "rg", "awk", "jq", "curl", "git", "sed") or
              not re.search(r"\{[^}]{0,80}(?:,|\.\.)", a))
    if m := _SISTEM_BIN.match(ad) or _PROJE_BIN.match(ad):
        ad = m[1]
    if ad == "env":
        _sart(arg)
        while arg[:1] == ["-u"]:
            arg = arg[2:]
        _sart(arg and not arg[0].startswith("-"))
        k = list(arg)
        while k and _ATAMA_RE.match(k[0]):
            k.pop(0)
        _sart(k)  # yalnız `env` bütün ortamı döker
        return _komut(arg, derinlik + 1, True)
    if ad in ("nice", "nohup", "time", "command") and arg and not arg[0].startswith("-"):
        return _komut(arg, derinlik + 1, atama_vardi)
    if ad == "command":
        _sart(arg[:1] in (["-v"], ["-V"]))
        return "command", arg, False
    if ad == "timeout":
        _sart(len(arg) > 1 and re.fullmatch(r"\d+[smh]?", arg[0]))
        return _komut(arg[1:], derinlik + 1, atama_vardi)
    if ad == "set":
        _sart(arg and all(re.fullmatch(r"-[eux]+o?|pipefail", a) for a in arg))
        return "set", arg, False
    if ad == "cd":
        _sart(derinlik == 0 and not atama_vardi)  # `command cd`, `FOO=1 cd`, `time cd` kabuk durumunu gizleyemesin
    if ad not in _YOLA_BAKMA:
        _yol_denetle(arg, okunur)
    if ad in _OKUYAN:
        _okuyan(ad, arg)
        return ad, arg, False
    if ad == "git":
        _git(arg)
        return ad, arg, False
    if ad == "gh":
        _gh(arg)
        return ad, arg, False
    if ad in ("npm", "pnpm", "yarn", "bun"):
        _npm(arg)
        return ad, arg, arg[:1] in (["run"], ["run-script"], ["test"], ["t"])
    if ad == "npx":
        _sart(arg and arg[0] in _ARACLAR)
        _arac(arg[0], arg[1:])
        return arg[0], arg[1:], True
    if re.fullmatch(r"python(?:3(?:\.\d+)?)?", ad):
        _python(arg)
        return "python", arg, not (arg[:1] in (["--version"], ["-V"], ["-VV"]) or (len(arg) >= 2 and arg[0] == "-m" and arg[1] == "json.tool"))
    if ad in ("pip", "pip3"):
        _pip(arg)
        return "pip", arg, False
    if ad == "uv":
        _sart(arg[:1] == ["run"] and len(arg) > 1 and not arg[1].startswith("-") or arg == ["sync"])
        return _komut(arg[1:], derinlik + 1, atama_vardi) if arg[0] == "run" else ("uv", arg, False)
    if ad == "node":
        _sart(arg)
        if arg[0] in ("--version", "-v"):
            return "node", arg, False
        if arg[0] in ("--test", "--check", "-c"):
            _oku_hepsi(x for x in arg[1:] if not x.startswith("-"))
            return "node", arg, arg[0] == "--test"
        _betik(arg[0], (".js", ".mjs", ".cjs", ".ts"))
        return "node", arg, True
    if ad in ("bash", "sh", "zsh"):
        k = arg[1:] if arg[:1] == ["-n"] else arg
        _sart(k)
        _betik(k[0], (".sh", ".bash"))
        return ad, arg, arg[:1] != ["-n"]
    if ad == "make":
        k = _bayrak(arg, "ksn#", "--silent --dry-run --keep-going", "-j -C")
        _sart(not any(_ISTEMSIZ_BETIK.search(x) or "=" in x for x in k))
        return "make", arg, True
    if ad == "cargo":
        _yapi(arg)
        _sart(arg and arg[0] in _CARGO and not any(a.startswith("--config") for a in arg))
        return "cargo", arg, arg[0] in ("run", "test", "bench", "build")
    if ad == "go":
        _yapi(arg)
        _sart(arg and arg[0] in _GO and not any(re.search(r"exec|flags|vettool|@", a) for a in arg))
        return "go", arg, arg[0] in ("run", "test", "build")
    if ad in _ARACLAR:
        _arac(ad, arg)
        return ad, arg, True
    if ad == "curl":
        _curl(arg)
        return "curl", arg, False
    if ad == "systemctl":
        _systemctl(arg)
        return "systemctl", arg, False
    if ad == "journalctl":
        _sart(not any(re.match(r"--(?:vac|rot|fl|sy|rel|sm|se|up|cu|dir|fi|ro|im|na)|-D", a) for a in arg))
        return "journalctl", arg, False
    if ad == "crontab":
        _sart(arg == ["-l"])
        return "crontab", arg, False
    if ad == "find":
        _find(arg)
        return "find", arg, False
    if ad == "sed":
        _sed(arg)
        return "sed", arg, False
    if ad == "awk":
        _awk(arg)
        return "awk", arg, False
    if ad in ("mkdir", "touch", "tee", "chmod", "cp", "mv"):
        _yazan(ad, arg)
        return ad, arg, False
    if ad == "docker":
        _sart(arg and arg[0] in ("ps", "images", "version") or arg[:2] in (["compose", "ps"], ["compose", "logs"]))
        return "docker", arg, False
    if ad == "pacman":
        _sart(arg and re.fullmatch(r"-(?:Q[a-z]*|Ss|Si)", arg[0]))
        return "pacman", arg, False
    if ad.rsplit("/", 1)[-1] == "bellek" and ad in ("bellek", "./bellek"):
        _sart(arg and arg[0] in _BELLEK)
        return "bellek", arg, False
    if ad.startswith("./") or (not ad.startswith(("/", "~", "$", ".")) and "/" in ad):
        _betik(ad, (".sh", ".py", ".js", ".bash"))
        return ad, arg, True
    raise _Suphe


def _disarida(yol: str) -> bool:
    """Çalışma dizininin altında olduğu kesin olmayan yol."""
    return yol.startswith(("/", "~", "$")) or ".." in yol.split("/")


def _gecici(yol: str) -> bool:
    """Geçici klasör: hazır getirilmiş bir deponun ayarı (core.fsmonitor) salt okur git'te bile komut çalıştırır."""
    if yol.startswith("$TMPDIR"):
        return True
    p = [x for x in yol.split("/") if x not in ("", ".")]  # "//tmp", "/./tmp", "../../tmp" aynı yer
    if not yol.startswith(("/", "..")):
        return False
    while p[:1] == [".."]:
        del p[0]
    return p[:1] == ["tmp"] or p[:2] in (["var", "tmp"], ["dev", "shm"])


def _dis_kaynak(arg: list[str]) -> bool:
    """Kod çalıştıran komuta proje dışından kaynak ya da dizin veriliyor mu? (çıktı seçeneklerinin değeri hariç)"""
    cikti = False
    for a in arg:
        if a.startswith("-"):
            ad = a.partition("=")[0]  # "--reporter(s)=" çıktı değil, yüklenen koddur
            cikti = bool(_CIKTI_SEC.match(ad)) and "reporter" not in ad
            if not cikti and _disarida(_gomulu(a)):
                return True
            cikti = cikti and "=" not in a
            continue
        if not cikti and _disarida(a) and a != "/dev/null":
            return True
        cikti = False
    return False


# Proje betiği, kurulum ya da derleme kancası çalıştırabilen araçlar.
_KOD_ARACI = frozenset("pip pip3 npm pnpm yarn bun uv cargo go node npx make".split())


def kabuk_siradan(komut: str) -> bool:
    """Kabuk satırındaki HER komut tanınan, sıradan bir iş mi?"""
    if not komut.strip() or len(komut) > AZAMI or _KONTROL_RE.search(komut) or _gizli(komut):
        return False
    try:
        komutlar = _ayristir(komut)
        if not komutlar:
            return False
        dizin_degisti = yukari = kisitli = dosya_yazdi = disari = gecici = False
        for sozcukler, yonler in komutlar:
            if any(_gizli(s) for s in sozcukler) or any(_gizli(h) or not _yon_uygun(isl, h) for isl, h in yonler):
                return False
            if not sozcukler:
                return False  # yalnız yönlendirme: dosyayı sıfırlar
            ad, arg, betik_mi = _komut(sozcukler)
            yazan_yon = any(isl not in (">&", "<&", "<") and h != "/dev/null" for isl, h in yonler)
            yazan_proje = any(isl not in (">&", "<&", "<") and h != "/dev/null" and not h.startswith("/tmp/") for isl, h in yonler)
            kod = betik_mi or ad in _KOD_ARACI
            if dosya_yazdi and kod:
                return False  # aynı satırda dosya yazıp (ya da depo indirip) hemen betik/kod çalıştırma
            if kod and _dis_kaynak(arg):
                return False
            if any((m := re.match(r"PYTHONPATH=(.*)", s, re.S)) and any(map(_disarida, filter(None, m[1].split(":"))))
                   for s in sozcukler):
                return False
            yazar = yazan_proje or ad in ("tee", "cp", "mv", "touch", "chmod", "mkdir") or (ad == "git" and not _git_salt_okur(arg))
            if disari and (kod or yazar):
                return False  # proje dışı klasöre girildikten sonra yazma ve kod çalıştırma sorulur
            if gecici and ad == "git":
                return False
            if yukari:  # üst klasörde (ev dizini olabilir) yalnız güvenli listeleme / salt okur git
                if yazan_proje or not (ad in ("ls", "pwd", "true", "false") or (ad == "git" and _git_salt_okur(arg))):
                    return False
            if kisitli:  # yazılmaması gereken klasöre girildi: yalnız salt okunur komutlar
                if yazan_proje or not ((ad in _OKUYAN and ad != "cd") or (ad == "git" and _git_salt_okur(arg))):
                    return False
            if ad == "cd":
                if dizin_degisti and ".." in arg[0]:
                    return False
                r = _parcalar(arg[0])
                yukari = yukari or bool(r and r[0] == "" and r[1] and r[1][-1] == "..")
                kisitli = kisitli or not yazilir(arg[0])
                disari = disari or _disarida(arg[0])
                gecici = gecici or _gecici(arg[0])
                dizin_degisti = True
            if yazan_yon or ad in ("tee", "cp", "mv", "touch", "chmod", "curl") or (ad == "git" and not _git_salt_okur(arg)):
                dosya_yazdi = True
        return True
    except (_Suphe, IndexError):
        return False


# ------------------------------------------------------------------------------------------------------ izin isteği
_KABUK = frozenset(("shell", "bash"))
_YAZMA = frozenset("edit write multiedit patch notebookedit".split())
_OKUMA = frozenset("read glob grep list ls".split())
_DIGER = frozenset("websearch task agent subagent skill lsp todowrite".split())
# agy hedefi bildirmez: tam yetkide yalnız URL okuma kendiliğinden verilir (komut ve dosya izinleri sorulur).
AGY_OTOMATIK = frozenset({"read_url(*)"})


def _dis_dizin(yol: str) -> bool:
    """Proje dışı dizine erişim izni bütün altını açar: ev kökü, onun üstü ve gizli dizinler sorulur."""
    yol = re.sub(r"(?:/\*{1,2})+\Z", "", yol) or "/"
    r = _parcalar(yol)
    return bool(r and r[0] and r[1] and okunur(yol))


def hassas_izin(iz: dict) -> bool:
    """Tam yetkide de kullanıcıya sorulacak izin isteği mi? Tanınmayan araç ve hedefsiz istek de sorulur."""
    liste = iz.get("resources") or iz.get("patterns") or []
    liste = [liste] if isinstance(liste, str) else [str(x) for x in liste] if isinstance(liste, (list, tuple)) else []
    if str(iz.get("action") or "").startswith("agy "):
        return not (liste and set(liste) <= AGY_OTOMATIK)
    eylem = str(iz.get("action") or "").removeprefix("Claude Code ").strip().lower()
    if not any(x.strip() for x in liste) or len(liste) > 50 or sum(map(len, liste)) > AZAMI:
        return True
    if re.search(r"telegram-yonlendirici", str(iz.get("message") or "")[:AZAMI], re.I):
        return True
    if eylem in _KABUK:
        # Kaynaklar ayrı ayrı ve birlikte: birinde yazılan ya da girilen klasör ötekine taşınır; sıra bilinmediğinden iki yön.
        toplu = [] if len(liste) < 2 else ["\n".join(liste), "\n".join(reversed(liste))]
        return not all(kabuk_siradan(x) for x in [*liste, *toplu])
    if any(_KONTROL_RE.search(x) for x in liste):
        return True
    if eylem in _YAZMA:
        return not all(yazilir(x) for x in liste)
    if eylem in _OKUMA:
        return not all(okunur(x) for x in liste)
    if eylem == "external_directory":
        return not all(_dis_dizin(x) for x in liste)
    if eylem == "webfetch":
        return not all(_adres_uygun(x) for x in liste)
    if eylem in _DIGER:
        return any(_gizli(x) for x in liste)
    return True


# ------------------------------------------------------------------------------------------------------ onay sorusu
def _kucuk(metin: str) -> str:
    return metin.replace("İ", "i").replace("I", "ı").lower()


# Yanıtın herhangi bir yerinde geçerse soru düğmeyle sorulur.
_YASAK_RE = re.compile(
    r"(?<!\w)(?:pin(?:i|e|in)?(?!\w)|pin'|onay kod|ileti|yazayım|yazalım|görünür|erişim|duyur|sil(?!s)|kaldır|temizle|boşalt|sıfırla|"
    r"yok ed|uçur|ez(?:e|i|m|s|d)|üzerine yaz|üstüne yaz|baştan|delete|remove|drop|reset|format|truncate|wipe|purge|destroy|"
    r"overwrite|geri alınamaz|geri döndürülemez|kalıcı|öde|ücret|satın|sipariş|fatura|abone|kredi|para |herkes|public|paylaş|"
    r"mesaj|e-?posta|e-?mail|mail|tweet|gönderi(?!p)|sosyal|yayın|yayım|publish|deploy|npm|pypi|mağaza|store|canlı|üretim|prod|"
    r"müşteri|sudo|root|yetki|izin|genişlet|force|zorla|şifre|parola|token|gizli|anahtar|secret|key|credential|kapat|devre dışı|"
    r"durdur|iptal et|veritaban|database|tablo|migrat|geçmişi|rebase|amend|dış |üçüncü|form )")
# Soru cümlesindeki HER sözcük bu köklerden biriyle başlamalı: tanınmayan ad, nesne ya da fiil şüphedir.
_EYLEM_KOK = ("çalıştır", "derle", "düzelt", "incele", "denetle", "commit", "gönder", "başlat", "push", "birleştir", "güncelle",
              "test", "sına", "dene", "kontrol")
_SORU_KOK = _EYLEM_KOK + (
    "devam", "ed", "et", "sürüm", "bot", "yeniden", "şimdi", "bir", "kez", "daha", "tekrar", "bu", "ve", "ile", "de", "da",
    "değişiklik", "dal", "depo", "main", "master", "git", "github", "kod", "hata", "belge", "readme", "tam", "tüm", "bütün",
    "kalan", "sonra", "önce", "yerel", "asistan", "servis", "mi", "mı", "mu", "mü", "test", "rapor", "sonuç", "yap", "paket",
    "yeni", "son", "adım", "iş", "düzeltme", "efendim", "0", "1", "2", "3", "4", "5", "6", "7", "8", "9", "v")
_KISA_KOK = frozenset("ed et bu ve ile de da mi mı mu mü bir iş son v dal bot git kod tam yap kez".split())
_KISA_EK = re.compile(r"(?:[ıiuüae]|[ıiuü]n|lar|ler|ları|leri|ların|lerin|y[ıiuü]|[ae]y[ıi]m|[ae]l[ıi]m|[ıiuü]p|[ıiuü]m|un|a|ta|te|da|de|"
                      r"ki|nu|nı|ni|nda|nde|dan|den|[ıi]m[ıi]z[ıi]?|[\d.]+|)\Z")


def _sozcuk_tanidik(s: str) -> bool:
    for k in _SORU_KOK:
        if s.startswith(k):
            if k.isdigit():
                return bool(re.fullmatch(r"[\d.]+", s))
            if k in _KISA_KOK and not _KISA_EK.match(s[len(k):]):
                continue
            return len(s) - len(k) <= 9
    return False


def soru_siradan(cevap: str) -> bool:
    """Asistanın işaretli sorusu sıradan, geri alınabilir bir iş mi? Tanınmayan sözcük düğmeye bırakılır."""
    if not cevap or len(cevap) > SORU_AZAMI or _KONTROL_RE.search(cevap):
        return False
    # iki küçültme: Türkçe "I" → "ı" olduğundan "PIN" ancak düz küçültmede yakalanır
    if _YASAK_RE.search(_kucuk(cevap)) or _YASAK_RE.search(cevap.lower()):
        return False
    satir = cevap.strip().splitlines()[-1].strip()
    cumle = re.split(r"(?<=[.!?:;])\s+", satir)[-1]
    sozcukler = [p for s in re.findall(r"[\w.'’-]+", _kucuk(cumle)) for p in [s.strip(".-")] if p]
    if not sozcukler or len(sozcukler) > 25:
        return False
    eylem = False
    for s in sozcukler:
        kok, _, ek = s.replace("’", "'").partition("'")
        if not _sozcuk_tanidik(kok) or len(ek) > 4:
            return False
        eylem = eylem or kok.startswith(_EYLEM_KOK)
    # "X'e göndereyim mi?" belirsizdir: gönderme yalnız sürüm, dal, commit ya da değişiklik için sıradandır
    if any(s.startswith("gönder") for s in sozcukler):
        eylem = eylem and any(s.startswith(("sürüm", "dal", "commit", "değişiklik", "düzeltme", "kod")) for s in sozcukler)
    return eylem
