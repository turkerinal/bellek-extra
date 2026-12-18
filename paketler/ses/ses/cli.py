"""`ses kur | durum | kaldir` — EMA Lightning yerel sunucusu (sanal ortam + systemd --user servisi)."""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from datetime import datetime, timezone

from . import (PORT, SERVICE, __version__, config_path, data_dir, info, install_steps, load_config, openchamber_fields,
               server_source, unit_path, unit_text)


def _utcnow() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _out(args, data, text: str) -> None:
    print(json.dumps(data, ensure_ascii=False, indent=2) if args.json else text)


def _alanlar(port: int) -> str:
    return "OpenChamber → Ayarlar → Ses: " + "; ".join(f"{k}: {v}" for k, v in openchamber_fields(port).items())


def parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="ses", description="isteğe bağlı Türkçe seslendirme (EMA Lightning, yerel "
                                                       "OpenAI uyumlu sunucu)")
    ap.add_argument("--surum", action="version", version=f"ses {__version__}")
    ap.add_argument("op", choices=("kur", "durum", "kaldir"))
    ap.add_argument("--python", help="kur: sanal ortamın Python'u (varsayılan: bu Python; 3.11+)")
    ap.add_argument("--port", type=int, help=f"sunucu portu (varsayılan {PORT}; yalnız 127.0.0.1)")
    ap.add_argument("--servissiz", action="store_true", help="kur: systemd servisi kurma, yalnız ortamı ve ayarı hazırla")
    ap.add_argument("--json", action="store_true")
    return ap


def ana(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    cfg = load_config()
    port = args.port or (cfg or {}).get("port") or PORT
    systemctl = shutil.which("systemctl")

    def ctl(*a) -> int:
        return subprocess.run([systemctl, "--user", *a], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode

    if args.op == "durum":
        st = info(port) if cfg else None
        up = st is not None
        loaded = bool((st or {}).get("loaded"))
        d = {"enabled": cfg is not None, "running": up, "model_loaded": loaded, "port": port,
             "config": str(config_path()), "openchamber": openchamber_fields(port)}
        if cfg is None:
            txt = "seslendirme kurulu değil (kurmak için: ses kur)"
        else:
            txt = f"seslendirme kurulu; sunucu {'çalışıyor' if up else 'çalışmıyor'} (http://127.0.0.1:{port}/v1)"
            if up:
                if loaded:
                    left = (st or {}).get("idle_minutes_left")
                    txt += "\nmodel RAM'de" + (f" (boşta kalma süresinden {left} dk kaldı)" if isinstance(left, int) else "")
                else:
                    txt += "\nmodel RAM'de değil; ilk ses isteğinde yüklenir"
            txt += "\n" + _alanlar(port)
        _out(args, d, txt)
        return 0
    if args.op == "kaldir":
        removed = []
        # Servise yalnız bizim birim dosyamız varsa dokunulur: aynı adlı, elle kurulmuş bir servis ya da yalıtılmış
        # (XDG) bir deneme gerçek servisi durdurmamalı.
        managed = bool(systemctl) and unit_path().exists()
        if managed:
            ctl("disable", "--now", SERVICE)
        for pth in (unit_path(), config_path()):
            if pth.exists():
                pth.unlink()
                removed.append(str(pth))
        if data_dir().exists():
            shutil.rmtree(data_dir())
            removed.append(str(data_dir()))
        if managed:
            ctl("daemon-reload")
        _out(args, {"removed": removed}, "kaldırıldı:\n" + "\n".join(removed) if removed else "kurulu değil")
        return 0
    # kur: sanal ortam + torch (CPU) + ema-lightning + sunucu dosyası + ayar + servis. Sistem Python'una paket kurulmaz.
    py = args.python or sys.executable
    venv = data_dir() / "venv"
    vpy = venv / "bin" / "python"
    server = data_dir() / "ses_sunucu.py"
    print("ses: EMA Lightning (Apache-2.0, 8,6M parametre, yalnız Türkçe, tek ses). CPU torch + model ~0,5 GB iner; "
          "sunucu ~0,5 GB RAM tutar.", file=sys.stderr)
    steps = []
    if not vpy.exists():
        steps.append([py, "-m", "venv", str(venv)])
    steps += install_steps(str(vpy))
    for cmd in steps:
        print("ses: " + " ".join(cmd[:5]) + (" …" if len(cmd) > 5 else ""), file=sys.stderr, flush=True)
        if subprocess.run(cmd).returncode != 0:
            print("ses: kurulum adımı başarısız; ayar yazılmadı", file=sys.stderr)
            return 1
    data_dir().mkdir(parents=True, exist_ok=True)
    shutil.copy2(server_source(), server)
    new = {"enabled": True, "python": str(vpy), "server": str(server), "port": port, "installed": _utcnow()}
    config_path().parent.mkdir(parents=True, exist_ok=True)
    config_path().write_text(json.dumps(new, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="")
    manual = f"{vpy} -I {server} --port {port}"
    if args.servissiz or not systemctl:
        txt = f"seslendirme kuruldu; servis kurulmadı. Elle başlatmak için: {manual}"
    else:
        unit_path().parent.mkdir(parents=True, exist_ok=True)
        hata_bildir = (unit_path().parent / "hata-bildir@.service").is_file()
        unit_path().write_text(unit_text(str(vpy), str(server), port, hata_bildir=hata_bildir),
                               encoding="utf-8", newline="")
        ctl("daemon-reload")
        ok = ctl("enable", "--now", SERVICE) == 0 and ctl("restart", SERVICE) == 0
        txt = ("seslendirme kuruldu; servis açıldı (oturum açılışında kendiliğinden başlar)" if ok
               else f"seslendirme kuruldu ama servis başlatılamadı (systemctl --user status {SERVICE}); elle: {manual}")
    txt += "\n" + _alanlar(port)
    _out(args, new, txt)
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(ana())
