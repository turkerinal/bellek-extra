"""Denetim için deterministik keşif: dosyalar, diller, alt sistemler, yüzey ipuçları, riskli çağrılar, alan ekleri.

Bu bir başlangıç haritasıdır, kanıt değildir: ipuçları avcılara başlangıç yolu verir; alan eki seçimi ancak ajan ekin
"Ne zaman" bölümündeki güven sınırını kaynakta bulunca kesinleşir (yoksa birim gerekçeyle `uygulanamaz` yapılır).
"""

import hashlib
import os
import re
import subprocess
from collections import Counter, defaultdict
from pathlib import Path

AZAMI_DOSYA = 30000
AZAMI_OKUMA = 512 * 1024          # dosya başına okunan bayt
AZAMI_TOPLAM = 64 * 1024 * 1024   # toplam okunan bayt
AZAMI_RISKLI = 300

ATLANAN_DIZINLER = {".git", "node_modules", "__pycache__", ".venv", "venv", "dist", "build", ".tox", ".mypy_cache",
                    ".pytest_cache", "target", ".next", ".nuxt", "coverage", ".gradle", ".idea", ".vscode", "vendor"}
TEST_DIZINLERI = {"test", "tests", "__tests__", "spec", "specs", "testdata", "test_data", "fixtures", "docs", "doc",
                  "examples", "example", "ornekler", "belgeler"}
IKI_DUZEY = {"packages", "apps", "services", "libs", "cmd", "crates", "modules", "paketler", "plugins", "internal"}

DILLER = {
    ".py": "python", ".js": "javascript", ".mjs": "javascript", ".cjs": "javascript", ".jsx": "javascript",
    ".ts": "typescript", ".tsx": "typescript", ".go": "go", ".rs": "rust", ".c": "c", ".h": "c", ".cc": "c++",
    ".cpp": "c++", ".cxx": "c++", ".hpp": "c++", ".java": "java", ".kt": "kotlin", ".swift": "swift", ".rb": "ruby",
    ".php": "php", ".cs": "c#", ".scala": "scala", ".sh": "shell", ".bash": "shell", ".lua": "lua", ".vue": "vue",
    ".svelte": "svelte", ".dart": "dart", ".ex": "elixir", ".exs": "elixir", ".zig": "zig", ".m": "objective-c",
}
AYAR_UZANTILARI = {".yml", ".yaml", ".toml", ".json", ".tf", ".hcl", ".ini", ".cfg", ".conf", ".xml", ".gradle",
                   ".properties", ".env", ".service", ".nix"}
OZEL_ADLAR = {"Dockerfile", "Containerfile", "Makefile", "Jenkinsfile", "Procfile", "docker-compose.yml",
              "docker-compose.yaml", "compose.yml", "compose.yaml", "package.json", "pyproject.toml", "setup.py",
              "Cargo.toml", "go.mod", "Gemfile", "pom.xml", "build.gradle", "wrangler.toml", "serverless.yml",
              "Chart.yaml", "PKGBUILD", ".gitlab-ci.yml", "netlify.toml", "vercel.json", "fly.toml"}

# Yüzey ipuçları: ad -> (içerik desenleri, yol desenleri)
YUZEYLER = {
    "http": (r"@app\.(route|get|post|put|delete)|FastAPI\(|flask|django|express\(\)|router\.(get|post|put|delete)"
             r"|http\.HandleFunc|gin\.Default|echo\.New|actix_web|axum::|aiohttp\.web|Starlette|koa|hono|"
             r"@(Get|Post|Put|Delete)Mapping|BaseHTTPRequestHandler|http\.server", r"(routes?|views?|controllers?|api)/"),
    "cli": (r"argparse|click\.command|typer\.|cobra\.Command|clap::|process\.argv|sys\.argv|commander|yargs", r""),
    "kimlik": (r"\bjwt\b|jsonwebtoken|oauth|openid|saml|passport|webauthn|bcrypt|argon2|session\[|set_cookie|"
               r"Set-Cookie|login|authenticate|authorize", r"auth"),
    "dosya-girdi": (r"zipfile|tarfile|unzip|extractall|multipart|upload|open\(.*request|send_file|sendFile|"
                    r"os\.path\.join\(.*request", r"upload"),
    "llm": (r"\bopenai\b|anthropic|langchain|llama_index|llamaindex|ollama|@modelcontextprotocol|\bmcp\b|"
            r"chat\.completions|messages\.create|tool_calls|function_call|embedding", r"(agent|prompt|llm|mcp)"),
    "istemci": (r"innerHTML|outerHTML|document\.write|postMessage|localStorage|sessionStorage|serviceWorker|"
                r"dangerouslySetInnerHTML|v-html|BroadcastChannel|chrome\.runtime|new WebSocket", r""),
    "mesajlasma": (r"grpc|protobuf|kafka|amqp|rabbitmq|\bnats\b|pubsub|celery|sqs|webhook|socket\.io|"
                   r"redis\.(publish|subscribe)|zeromq|zmq", r"\.proto$"),
    "veri": (r"sqlalchemy|prisma|typeorm|sequelize|mongoose|knex|gorm|diesel|tenant|sqlite3|psycopg|"
             r"SELECT .* FROM|INSERT INTO|elasticsearch|meilisearch|export|backup|restore", r"(migrations?|models?)/"),
    "bulut": (r"apiVersion:|kind: (Deployment|Pod|Service|Ingress)|resource \"(aws|google|azurerm)_|"
              r"boto3|google\.cloud|@aws-sdk|wrangler|serverless", r"(Dockerfile|Containerfile|\.tf$|k8s/|helm/|"
              r"Chart\.yaml|wrangler\.toml|serverless\.yml|docker-compose)"),
    "tedarik": (r"postinstall|preinstall|curl .*\| *(sh|bash)|pull_request_target|workflow_run|"
                r"actions/checkout|importlib\.import_module|entry_points|dlopen|plugin", r"(\.github/workflows/|"
                r"\.gitlab-ci\.yml|Jenkinsfile|PKGBUILD|package\.json|pyproject\.toml|setup\.py|Cargo\.toml|go\.mod)"),
    "yerel-ipc": (r"AF_UNIX|unix_socket|UnixListener|dbus|ipcMain|ipcRenderer|contextBridge|tauri::|webview|"
                  r"named pipe|SO_PEERCRED|127\.0\.0\.1|localhost:\d+|systemd", r"(\.service$|\.desktop$)"),
    "yerel-kod": (r"\bunsafe\b|malloc\(|memcpy\(|strcpy\(|sprintf\(|ctypes|cffi|extern \"C\"|#include", r""),
    "kaynak": (r"re\.compile|new RegExp|gzip|zlib|decompress|yaml\.load|xml\.|lxml|ThreadPool|asyncio\.gather|"
               r"rate.?limit|quota|max_size|MAX_", r""),
}

# Yüzey -> alan eki
ALAN_ESLEME = {
    "llm": "alan/yapay-zeka.md", "http": "alan/web-protokol-kimlik.md", "kimlik": "alan/web-protokol-kimlik.md",
    "istemci": "alan/istemci.md", "tedarik": "alan/tedarik-zinciri.md", "bulut": "alan/bulut-dagitim.md",
    "mesajlasma": "alan/protokol-mesajlasma.md", "veri": "alan/veri-yalitimi.md", "yerel-ipc": "alan/masaustu-ipc.md",
    "yerel-kod": "alan/bellek-guvenligi.md",
}
YEREL_KOD_DILLERI = {"c", "c++", "rust", "zig", "objective-c"}

# Riskli çağrılar ("bariz şeyler" avcısı ve genel başlangıç noktaları için)
RISKLI = [
    ("kod-yurutme", r"\beval\(|\bexec\(|new Function\(|vm\.runIn|child_process|execSync|spawnSync"),
    ("kabuk", r"shell\s*=\s*True|os\.system\(|os\.popen\(|subprocess\.(call|run|Popen)\([^)]*\+|Runtime\.getRuntime"),
    ("serilestirme", r"pickle\.loads?|marshal\.loads|yaml\.load\((?![^)]*SafeLoader)|ObjectInputStream|"
                     r"unserialize\(|BinaryFormatter"),
    ("sql-birlestirme", r"(execute|query|raw)\(\s*f?[\"'].*(\{|%s|\+|\$\{)"),
    ("dom", r"innerHTML\s*=|outerHTML\s*=|document\.write\(|dangerouslySetInnerHTML|v-html"),
    ("tls-dogrulama-kapali", r"verify\s*=\s*False|InsecureSkipVerify|rejectUnauthorized\s*:\s*false|CERT_NONE"),
    ("zayif-rastgele", r"Math\.random\(|random\.(random|randint|choice)\(.*(token|secret|key|parola|sifre)"),
    ("zayif-ozet", r"\b(md5|sha1)\(.*(pass|parola|sifre|token)"),
    ("cors-joker", r"Access-Control-Allow-Origin[\"']?\s*[:,]\s*[\"']\*|allow_origins\s*=\s*\[\s*[\"']\*"),
    ("hata-ayiklama", r"DEBUG\s*=\s*True|debug\s*=\s*True|app\.run\(.*debug"),
    ("guvenlik-notu", r"(TODO|FIXME|HACK|XXX).{0,40}(auth|yetki|security|guvenlik|güvenlik|validate|dogrula|"
                      r"sanitiz|escape|csrf|permission|izin)"),
    ("arsiv-acma", r"extractall\(|ZipFile\(|tarfile\.open"),
    ("acik-yonlendirme", r"redirect\((request|req)\.|Location.*(request|req)\."),
]


def _git(hedef: Path, *arg) -> str | None:
    try:
        r = subprocess.run(["git", "-C", str(hedef), *arg], capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return r.stdout if r.returncode == 0 else None


def kaynak_ref(hedef: Path) -> dict:
    ref = _git(hedef, "rev-parse", "HEAD")
    if ref is None:
        return {"git": False, "ref": None, "kirli": None}
    durum = _git(hedef, "status", "--porcelain") or ""
    return {"git": True, "ref": ref.strip(), "kirli": bool(durum.strip()),
            "kirli_dosya_sayisi": len([s for s in durum.splitlines() if s.strip()])}


def dosyalar(hedef: Path, kapsam_yollari: list[str] | None = None) -> list[str]:
    liste: list[str] = []
    cikti = _git(hedef, "ls-files", "-z", "--cached", "--others", "--exclude-standard")
    if cikti is not None:
        for p in cikti.split("\x00"):
            if p and not (set(Path(p).parts) & ATLANAN_DIZINLER) and (hedef / p).is_file():
                liste.append(p)
    else:
        for dizin, altlar, adlar in os.walk(hedef):
            altlar[:] = sorted(a for a in altlar if a not in ATLANAN_DIZINLER)
            for ad in sorted(adlar):
                liste.append(os.path.relpath(os.path.join(dizin, ad), hedef))
                if len(liste) >= AZAMI_DOSYA:
                    break
    if kapsam_yollari:
        onekler = [y.strip("/") for y in kapsam_yollari]
        liste = [p for p in liste if any(p == o or p.startswith(o + "/") for o in onekler)]
    return sorted(liste)[:AZAMI_DOSYA]


def alt_sistem(yol: str) -> str:
    parcalar = Path(yol).parts
    if len(parcalar) <= 1:
        return "."
    if parcalar[0] in IKI_DUZEY and len(parcalar) > 2:
        return f"{parcalar[0]}/{parcalar[1]}"
    return parcalar[0]


def _test_mi(alt: str) -> bool:
    return Path(alt).parts[-1].lower() in TEST_DIZINLERI


def _metin_mi(yol: str) -> bool:
    p = Path(yol)
    return p.suffix.lower() in DILLER or p.suffix.lower() in AYAR_UZANTILARI or p.name in OZEL_ADLAR \
        or ".github/workflows/" in yol


def ozet(hedef: Path, goreli: str) -> str | None:
    p = hedef / goreli
    try:
        if p.is_symlink() or not p.is_file():
            return None
        h = hashlib.sha256()
        with open(p, "rb") as f:
            for blok in iter(lambda: f.read(1 << 16), b""):
                h.update(blok)
        return h.hexdigest()
    except OSError:
        return None


def kesfet(hedef: Path, kapsam_yollari: list[str] | None = None) -> dict:
    hedef = hedef.resolve()
    liste = dosyalar(hedef, kapsam_yollari)
    diller = Counter()
    alt_dosya: dict[str, list[str]] = defaultdict(list)
    for p in liste:
        dil = DILLER.get(Path(p).suffix.lower())
        if dil:
            diller[dil] += 1
        alt_dosya[alt_sistem(p)].append(p)
    yuzey_derle = {ad: (re.compile(ic, re.I) if ic else None, re.compile(yol) if yol else None)
                   for ad, (ic, yol) in YUZEYLER.items()}
    riskli_derle = [(ad, re.compile(d, re.I)) for ad, d in RISKLI]
    yuzey_dosya: dict[str, list[str]] = defaultdict(list)
    yuzey_alt: dict[str, set] = defaultdict(set)
    riskli: list[dict] = []
    okunan = 0
    for p in liste:
        alt = alt_sistem(p)
        for ad, (_, yd) in yuzey_derle.items():
            if yd and yd.search(p):
                yuzey_dosya[ad].append(p)
                yuzey_alt[ad].add(alt)
        if not _metin_mi(p) or okunan >= AZAMI_TOPLAM:
            continue
        try:
            with open(hedef / p, "rb") as f:
                veri = f.read(AZAMI_OKUMA)
        except OSError:
            continue
        okunan += len(veri)
        if b"\x00" in veri[:4096]:
            continue
        metin = veri.decode("utf-8", "replace")
        for ad, (ic, _) in yuzey_derle.items():
            if ic and ic.search(metin):
                if p not in yuzey_dosya[ad]:
                    yuzey_dosya[ad].append(p)
                yuzey_alt[ad].add(alt)
        if Path(p).suffix.lower() in DILLER and len(riskli) < AZAMI_RISKLI and not _test_mi(alt):
            for no, satir in enumerate(metin.splitlines(), 1):
                for ad, d in riskli_derle:
                    if d.search(satir):
                        riskli.append({"tur": ad, "konum": f"{p}:{no}", "satir": satir.strip()[:160]})
                        break
                if len(riskli) >= AZAMI_RISKLI:
                    break
    if diller.keys() & YEREL_KOD_DILLERI:
        for p in liste:
            if DILLER.get(Path(p).suffix.lower()) in YEREL_KOD_DILLERI:
                yuzey_alt["yerel-kod"].add(alt_sistem(p))
                if p not in yuzey_dosya["yerel-kod"]:
                    yuzey_dosya["yerel-kod"].append(p)
    alanlar: dict[str, dict] = {}
    for yz, alan in ALAN_ESLEME.items():
        if yuzey_dosya.get(yz):
            a = alanlar.setdefault(alan, {"alan": alan, "yuzeyler": [], "alt_sistemler": set(), "ornek_yollar": []})
            a["yuzeyler"].append(yz)
            a["alt_sistemler"] |= yuzey_alt[yz]
            for p in yuzey_dosya[yz][:5]:
                if p not in a["ornek_yollar"]:
                    a["ornek_yollar"].append(p)
    # Kaynak tüketimi: paylaşılan servis yüzeyi (http/mesajlaşma) varsa önerilir.
    if yuzey_dosya.get("http") or yuzey_dosya.get("mesajlasma"):
        alt = yuzey_alt["http"] | yuzey_alt["mesajlasma"]
        alanlar["alan/kaynak-tuketimi.md"] = {"alan": "alan/kaynak-tuketimi.md", "yuzeyler": ["http/mesajlasma"],
                                              "alt_sistemler": alt,
                                              "ornek_yollar": (yuzey_dosya.get("kaynak") or [])[:5]}
    alt_sistemler = []
    for alt, ds in sorted(alt_dosya.items()):
        kod = [d for d in ds if Path(d).suffix.lower() in DILLER]
        alt_sistemler.append({"yol": alt, "dosya": len(ds), "kod_dosyasi": len(kod), "test_ya_da_belge": _test_mi(alt)})
    return {
        "hedef": str(hedef), "kaynak": kaynak_ref(hedef), "kapsam_yollari": kapsam_yollari or [],
        "dosya_sayisi": len(liste), "diller": dict(diller.most_common()),
        "alt_sistemler": alt_sistemler,
        "yuzeyler": {ad: {"dosya_sayisi": len(ds), "ornek_yollar": ds[:8], "alt_sistemler": sorted(yuzey_alt[ad])}
                     for ad, ds in sorted(yuzey_dosya.items()) if ds},
        "alan_ekleri": [{**a, "alt_sistemler": sorted(a["alt_sistemler"])} for _, a in sorted(alanlar.items())],
        "riskli_cagrilar": riskli,
        "not": "İpuçları kanıt değildir; alan eki seçimi kaynakta güven sınırı bulunca kesinleşir.",
    }
