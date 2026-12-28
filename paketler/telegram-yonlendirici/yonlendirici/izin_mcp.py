"""Claude Code izin sorusu köprüsü (`--permission-prompt-tool mcp__tyizin__izin`), yalnız standart kütüphane.

Claude Code bir araç için izin gerektiğinde bu MCP aracını çağırır. Sunucu isteği oturum dizinine bekleyen izin
olarak yazar (`izin/<id>.json`), bot onu Telegram'da düğmeyle sorar ve yanıtı `yanit/<id>.json`a yazar; sunucu
yanıtı Claude Code'a döndürür. "Her zaman" seçilen araç adı oturumun `meta.json`ındaki izinli listeye girer ve o
araç bu oturumda bir daha sorulmaz. Yanıt gelmezse (ya da oturum durdurulursa) istek reddedilir.

Kullanım: python -m yonlendirici.izin_mcp <oturum dizini>
"""

from __future__ import annotations

import json
import os
import re
import secrets
import sys
import time
from pathlib import Path

BEKLEME_SN = float(os.environ.get("YONLENDIRICI_IZIN_BEKLEME_SN") or 6 * 3600)
ARAC = {
    "name": "izin",
    "description": "Telegram üzerinden kullanıcıya araç izni sorar (telegram-yonlendirici).",
    "inputSchema": {"type": "object", "properties": {"tool_name": {"type": "string"}, "input": {"type": "object"},
                                                     "tool_use_id": {"type": "string"}},
                    "required": ["tool_name"]},
}


def _ms() -> int:
    return int(time.time() * 1000)


def _yaz(yol: Path, veri) -> None:
    yol.parent.mkdir(parents=True, exist_ok=True)
    gecici = yol.with_name(f".{yol.name}.{os.getpid()}.{os.urandom(4).hex()}")
    fd = os.open(gecici, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(json.dumps(veri, ensure_ascii=False))
        os.replace(gecici, yol)
    finally:
        gecici.unlink(missing_ok=True)


def _oku(yol: Path):
    try:
        return json.loads(yol.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def hedefler(arac: str, girdi: dict) -> list[str]:
    g = girdi if isinstance(girdi, dict) else {}
    sonuc = [str(g[k]) for k in ("command", "file_path", "path", "notebook_path", "url", "pattern") if g.get(k)]
    if not sonuc and g:
        sonuc = [json.dumps(g, ensure_ascii=False)[:300]]
    return sonuc


_KABUK_OZEL = re.compile(r"[;&|`$()<>\\\n]")


def her_zaman_anahtari(arac: str, girdi: dict) -> str | None:
    """"Her zaman" kapsamı: Bash'te komut öneki (ilk sözcük + alt komut, ör. `git status`), dosya araçlarında tam
    yol, öteki araçlarda tam hedef. Kabuk zinciri/yönlendirme/alt kabuk içeren komutta kapsam yok (hep sorulur)."""
    hedef = hedefler(arac, girdi)
    if not hedef:
        return None
    if arac == "Bash":
        cmd = hedef[0].strip()
        if not cmd or _KABUK_OZEL.search(cmd):
            return None
        sozcuk = cmd.split()
        onek = sozcuk[:2] if len(sozcuk) > 1 and not sozcuk[1].startswith("-") else sozcuk[:1]
        return "Bash:" + " ".join(onek)
    return f"{arac}:{hedef[0]}"


def _her_zaman_izinli(anahtarlar: list, arac: str, girdi: dict) -> bool:
    hedef = hedefler(arac, girdi)
    if not hedef:
        return False
    if arac == "Bash":
        cmd = hedef[0].strip()
        if _KABUK_OZEL.search(cmd):
            return False
        cmd = " ".join(cmd.split())
        return any(isinstance(a, str) and a.startswith("Bash:") and (cmd == a[5:] or cmd.startswith(a[5:] + " "))
                   for a in anahtarlar)
    return f"{arac}:{hedef[0]}" in anahtarlar


def karar_ver(dizin: Path, arac: str, girdi: dict, uyu=time.sleep, bekleme: float = BEKLEME_SN) -> dict:
    meta = _oku(dizin / "meta.json") or {}
    if _her_zaman_izinli((meta.get("_cli") or {}).get("her_zaman") or [], arac, girdi):
        return {"behavior": "allow", "updatedInput": girdi}
    anahtar = her_zaman_anahtari(arac, girdi)
    kapsam = (f"«Her zaman»: bu oturumda `{anahtar[5:]} …` komutları sorulmaz." if anahtar and arac == "Bash" else
              f"«Her zaman»: bu oturumda yalnız bu hedef için {arac} sorulmaz." if anahtar else
              "«Her zaman» burada yalnız bu kez onaylar (kabuk zinciri/yönlendirme içeriyor).")
    aciklama = str((girdi or {}).get("description") or "").strip()
    iid = f"izn_{time.time_ns():x}{secrets.token_hex(3)}"
    _yaz(dizin / "izin" / f"{iid}.json", {
        "id": iid, "sessionID": meta.get("id"), "action": f"Claude Code {arac}", "patterns": hedefler(arac, girdi),
        "message": (aciklama + "\n" if aciklama else "") + kapsam, "time": {"created": _ms()}})
    bas = time.time()
    while time.time() - bas < bekleme:
        if (dizin / "durdur").exists():
            break
        y = _oku(dizin / "yanit" / f"{iid}.json")
        if isinstance(y, dict) and y.get("decision") in ("once", "always", "reject"):
            if y["decision"] == "reject":
                return {"behavior": "deny", "message": "Kullanıcı bu izni reddetti."}
            if y["decision"] == "always" and anahtar:
                _her_zaman_ekle(dizin, anahtar)
            return {"behavior": "allow", "updatedInput": girdi}
        uyu(1)
    _yaz(dizin / "yanit" / f"{iid}.json", {"decision": "reject", "time": _ms(), "neden": "yanıt yok"})
    return {"behavior": "deny", "message": "İzin isteği yanıtlanmadı (zaman aşımı ya da durduruldu)."}


def _her_zaman_ekle(dizin: Path, arac: str) -> None:
    import fcntl
    kilit = dizin / ".meta.kilit"
    fd = os.open(kilit, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        meta = _oku(dizin / "meta.json")
        if isinstance(meta, dict):
            cli = dict(meta.get("_cli") or {})
            cli["her_zaman"] = sorted(set((cli.get("her_zaman") or []) + [arac]))
            meta["_cli"] = cli
            _yaz(dizin / "meta.json", meta)
    finally:
        fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)


def isle(istek: dict, dizin: Path, uyu=time.sleep) -> dict | None:
    yontem, kimlik = istek.get("method"), istek.get("id")
    if kimlik is None:  # bildirim (notifications/initialized …)
        return None
    if yontem == "initialize":
        surum = (istek.get("params") or {}).get("protocolVersion") or "2024-11-05"
        sonuc = {"protocolVersion": surum, "capabilities": {"tools": {}},
                 "serverInfo": {"name": "tyizin", "version": "1"}}
    elif yontem == "tools/list":
        sonuc = {"tools": [ARAC]}
    elif yontem == "tools/call":
        p = istek.get("params") or {}
        arg = p.get("arguments") or {}
        if p.get("name") != "izin":
            return {"jsonrpc": "2.0", "id": kimlik, "error": {"code": -32602, "message": "bilinmeyen araç"}}
        k = karar_ver(dizin, str(arg.get("tool_name") or "?"), arg.get("input") or {}, uyu)
        sonuc = {"content": [{"type": "text", "text": json.dumps(k, ensure_ascii=False)}]}
    elif yontem == "ping":
        sonuc = {}
    else:
        return {"jsonrpc": "2.0", "id": kimlik, "error": {"code": -32601, "message": f"yöntem yok: {yontem}"}}
    return {"jsonrpc": "2.0", "id": kimlik, "result": sonuc}


def ana(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 1 or not Path(argv[0]).is_dir():
        print("kullanım: python -m yonlendirici.izin_mcp <oturum dizini>", file=sys.stderr)
        return 2
    dizin = Path(argv[0])
    for satir in sys.stdin:
        try:
            istek = json.loads(satir)
        except ValueError:
            continue
        if not isinstance(istek, dict):
            continue
        yanit = isle(istek, dizin)
        if yanit is not None:
            sys.stdout.write(json.dumps(yanit, ensure_ascii=False) + "\n")
            sys.stdout.flush()
    return 0


if __name__ == "__main__":
    sys.exit(ana())
