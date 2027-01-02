"""`ses kur | durum | kaldir` (EMA Lightning TTS) ve `ses stt kur | durum | coz | kaldir` (TinyASR STT)."""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone

from . import (PORT, SERVICE, __version__, config_path, data_dir, info, install_steps, load_config, openchamber,
               openchamber_fields, stt, sunucu_kopyala, unit_path, unit_text)

SUNUCU_BEKLEME_SN = 10.0


def _utcnow() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _out(args, data, text: str) -> None:
    print(json.dumps(data, ensure_ascii=False, indent=2) if args.json else text)


def _alanlar(port: int) -> str:
    return "OpenChamber → Ayarlar → Ses → sesli okuma: " + "; ".join(f"{k}: {v}" for k, v in openchamber_fields(port).items())


def _stt_durum_satiri(d: dict) -> str:
    if d.get("error"):
        return f"STT hata: {d['error']}"
    if not d.get("enabled"):
        return "STT kurulu değil (kurmak için: ses stt kur)"
    durum = "hazır" if d.get("ready") else "eksik/bozuk"
    return (f"STT kurulu ({durum}); modeller: {', '.join(d.get('models') or []) or '-'}; "
            f"diller: {', '.join(d.get('languages') or []) or '-'}")


def _dikte_satiri(d: dict, st: dict | None) -> str:
    if st is not None and "stt" not in st:
        return "sunucu eski sürüm, sesten metne ucu yok (yenilemek için: ses kur)"
    if not d["kurulu"]:
        return "OpenChamber ayarı bulunamadı; mikrofonla yazdırma bağlanmadı"
    if d["bagli"]:
        return "OpenChamber'da mikrofonla yazdırma TinyASR'a bağlı"
    return "OpenChamber'da mikrofonla yazdırma TinyASR'a bağlı değil (bağlamak için: ses openchamber uygula)"


def _sunucu_stt(port: int, bekle: float = 0.0) -> dict | None:
    son = time.monotonic() + bekle
    while True:
        st = info(port)
        if st is not None or time.monotonic() >= son:
            return (st or {}).get("stt")
        time.sleep(0.25)


def _openchamber_bagla(port: int, *, zorla: bool, bekle: float = 0.0) -> dict:
    if not openchamber.ayar_yolu().is_file():
        return {"durum": "yok"}
    hazir = _sunucu_stt(port, bekle)
    if not hazir or not hazir.get("ready"):
        neden = "ses sunucusu çalışmıyor ya da eski sürüm" if hazir is None else "sunucuda TinyASR hazır değil"
        return {"durum": "hazir-degil", "neden": neden}
    diller = hazir.get("languages") or []
    return openchamber.uygula(port, "tr" if "tr" in diller or not diller else diller[0], zorla=zorla)


def _openchamber_birak() -> str:
    r = openchamber.geri_al(kalici=False)
    return "" if r["durum"] == "kayit-yok" else openchamber.metin(r, "ses openchamber geri-al")


def openchamber_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="ses openchamber", description="OpenChamber'da mikrofonla yazdırmayı TinyASR'a bağlar")
    ap.add_argument("op", choices=("durum", "uygula", "geri-al"))
    ap.add_argument("--json", action="store_true")
    return ap


def _openchamber_ana(argv: list[str]) -> int:
    args = openchamber_parser().parse_args(argv)
    port = (load_config() or {}).get("port") or PORT
    if args.op == "durum":
        d = openchamber.durum(port)
        _out(args, d, _dikte_satiri(d, None))
        return 0
    if args.op == "uygula":
        r = _openchamber_bagla(port, zorla=True)
        _out(args, r, openchamber.metin(r))
    else:
        r = openchamber.geri_al(kalici=True)
        _out(args, r, openchamber.metin(r, "ses openchamber geri-al"))
    return 1 if r["durum"] in ("bekliyor", "hata", "hazir-degil") else 0


def parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="ses",
        description="yerel seslendirme (EMA Lightning TTS) ve sesten metne (TinyASR STT)",
        epilog="sesten metne (STT): ses stt {kur,durum,coz,kaldir} --help; "
               "OpenChamber: ses openchamber {durum,uygula,geri-al} --help",
    )
    ap.add_argument("--surum", action="version", version=f"ses {__version__}")
    ap.add_argument("op", choices=("kur", "durum", "kaldir"))
    ap.add_argument("--python", help="kur: sanal ortamın Python'u (varsayılan: bu Python; 3.11+)")
    ap.add_argument("--port", type=int, help=f"sunucu portu (varsayılan {PORT}; yalnız 127.0.0.1)")
    ap.add_argument("--servissiz", action="store_true", help="kur: systemd servisi kurma, yalnız ortamı ve ayarı hazırla")
    stt_grp = ap.add_mutually_exclusive_group()
    stt_grp.add_argument("--stt", action="store_true", help="kur: TTS'ten sonra TinyASR'ı da kur (varsayılan)")
    stt_grp.add_argument("--sttsiz", action="store_true", help="kur: yalnız TTS kur")
    ap.add_argument("--openchambersiz", action="store_true", help="kur: OpenChamber'ın mikrofon ayarına dokunma")
    ap.add_argument("--dil", help="kur: kurulacak STT dilleri (virgüllü, varsayılan: tr)")
    ap.add_argument("--json", action="store_true")
    return ap


def stt_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="ses stt", description="isteğe bağlı yerel sesten metne (TinyASR)")
    sub = ap.add_subparsers(dest="stt_op", required=True)

    p_kur = sub.add_parser("kur", help="TinyASR kitaplığını ve dil paketlerini kur")
    p_kur.add_argument("--dil", default="tr", help="kurulacak dil kodları (virgüllü, ör. tr,en; varsayılan: tr)")
    p_kur.add_argument("--json", action="store_true")

    p_durum = sub.add_parser("durum", help="STT kurulum durumunu göster")
    p_durum.add_argument("--json", action="store_true")

    p_kaldir = sub.add_parser("kaldir", help="STT dosyalarını ve ayarını kaldır (TTS'e dokunmaz)")
    p_kaldir.add_argument("--json", action="store_true")

    p_coz = sub.add_parser("coz", help="ses dosyasını metne çevir")
    p_coz.add_argument("dosya", help="çözülecek ses dosyası (ffmpeg'in okuduğu herhangi bir biçim)")
    p_coz.add_argument("--dil", help="dil kodu (ör. tr, en)")
    p_coz.add_argument("--is-parcacigi", type=int, help="CPU iş parçacığı sayısı (varsayılan: min(4, çekirdek))")
    p_coz.add_argument("--sozcukler", action="store_true", help="--json çıktısına sözcük zaman damgalarını ekle")
    p_coz.add_argument("--json", action="store_true")
    return ap


def _stt_ana(argv: list[str]) -> int:
    args = stt_parser().parse_args(argv)
    try:
        motor = stt.stt_motoru()
        if args.stt_op == "kur":
            cfg = motor["kur"](args.dil)
            txt = f"STT kuruldu; modeller: {', '.join(cfg['models'])}; diller: {', '.join(cfg['languages'])}"
            _out(args, cfg, txt)
            return 0
        if args.stt_op == "durum":
            d = motor["durum"]()
            _out(args, d, _stt_durum_satiri(d))
            return 0
        if args.stt_op == "kaldir":
            birakma = _openchamber_birak()
            removed = motor["kaldir"]()
            txt = "kaldırıldı:\n" + "\n".join(removed) if removed else "STT kurulu değil"
            _out(args, {"removed": removed}, "\n".join(x for x in (txt, birakma) if x))
            return 0
        if args.stt_op == "coz":
            sonuc = motor["coz"](
                args.dosya,
                dil=args.dil,
                is_parcacigi=args.is_parcacigi,
                sozcukler=args.sozcukler,
            )
            if args.json:
                print(json.dumps(sonuc, ensure_ascii=False, indent=2))
            else:
                print(sonuc["text"])
            return 0
    except stt.SttHata as exc:
        print(f"ses stt: {exc}", file=sys.stderr)
        return 1
    return 1


def ana(argv: list[str] | None = None) -> int:
    ham = list(sys.argv[1:] if argv is None else argv)
    if ham and ham[0] == "stt":
        return _stt_ana(ham[1:])
    if ham and ham[0] == "openchamber":
        return _openchamber_ana(ham[1:])

    args = parser().parse_args(ham)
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
        try:
            stt_st = stt.stt_motoru()["durum"]()
        except Exception as exc:
            stt_st = {"enabled": False, "ready": False, "error": str(exc)}
        d["stt"] = stt_st
        txt += "\n" + _stt_durum_satiri(stt_st)
        d["dikte"] = openchamber.durum(port)
        if cfg is not None or d["dikte"]["bagli"]:
            txt += "\n" + _dikte_satiri(d["dikte"], st)
        _out(args, d, txt)
        return 0
    if args.op == "kaldir":
        removed = []
        # Servise yalnız bizim birim dosyamız varsa dokunulur: aynı adlı, elle kurulmuş bir servis ya da yalıtılmış
        # (XDG) bir deneme gerçek servisi durdurmamalı.
        managed = bool(systemctl) and unit_path().exists()
        birakma = _openchamber_birak()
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
        txt = "kaldırıldı:\n" + "\n".join(removed) if removed else "kurulu değil"
        _out(args, {"removed": removed}, "\n".join(x for x in (txt, birakma) if x))
        return 0
    # kur: sanal ortam + torch (CPU) + ema-lightning + sunucu dosyası + ayar + servis. Sistem Python'una paket kurulmaz.
    stt_acik = args.stt or (not args.sttsiz and stt.VARSAYILAN_STT is not None)
    if stt_acik:
        try:
            for uyari in stt.stt_onkosul_denetle():
                print(f"ses: uyarı: STT ön koşulu eksik — {uyari}; TTS yine de kurulacak", file=sys.stderr)
        except Exception as exc:
            print(f"ses: uyarı: STT ön koşulu denetlenemedi — {exc}; TTS yine de kurulacak", file=sys.stderr)
    py = args.python or sys.executable
    venv = data_dir() / "venv"
    vpy = venv / "bin" / "python"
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
    server = sunucu_kopyala()
    new = {"enabled": True, "python": str(vpy), "server": str(server), "port": port, "installed": _utcnow()}
    config_path().parent.mkdir(parents=True, exist_ok=True)
    config_path().write_text(json.dumps(new, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="")
    manual = f"{vpy} -I {server} --port {port}"
    servis_acik = False
    if args.servissiz or not systemctl:
        txt = f"seslendirme kuruldu; servis kurulmadı. Elle başlatmak için: {manual}"
    else:
        unit_path().parent.mkdir(parents=True, exist_ok=True)
        hata_bildir = (unit_path().parent / "hata-bildir@.service").is_file()
        unit_path().write_text(unit_text(str(vpy), str(server), port, hata_bildir=hata_bildir),
                               encoding="utf-8", newline="")
        ctl("daemon-reload")
        ok = ctl("enable", "--now", SERVICE) == 0 and ctl("restart", SERVICE) == 0
        servis_acik = ok
        txt = ("seslendirme kuruldu; servis açıldı (oturum açılışında kendiliğinden başlar)" if ok
               else f"seslendirme kuruldu ama servis başlatılamadı (systemctl --user status {SERVICE}); elle: {manual}")
    txt += "\n" + _alanlar(port)
    if stt_acik:
        try:
            stt_cfg = stt.stt_motoru()["kur"](args.dil or "tr")
        except Exception as exc:
            new = {**new, "stt": {"enabled": False, "error": str(exc)}}
            _out(args, new, txt)
            print(
                f"seslendirme kuruldu ama STT kurulamadı: {exc}; "
                "tekrar: ses stt kur; istemiyorsanız: ses kur --sttsiz",
                file=sys.stderr,
            )
            return 1
        new = {**new, "stt": stt_cfg}
        txt += f"\nSTT kuruldu; modeller: {', '.join(stt_cfg['models'])}"
        if not args.openchambersiz:
            r = _openchamber_bagla(port, zorla=False, bekle=SUNUCU_BEKLEME_SN if servis_acik else 0.0)
            new = {**new, "openchamber": r}
            txt += "\n" + openchamber.metin(r)
    _out(args, new, txt)
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(ana())
