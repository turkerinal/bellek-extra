#!/usr/bin/env python3
"""İnce stdlib ölçüm sarmalayıcısı: alt komutu çalıştırır, süre ve RUSAGE_CHILDREN tepe RAM'ini JSON ile döndürür.

Botun kendisi yalnız stdlib kullanır; bu betik transient systemd biriminin içinde çalıştırılarak
alt süreç ağacının en büyük sürecinin tepe RSS değerini (MB) ölçer.
Çıktı (stdout, tek JSON satırı):
{"rc": 0, "stdout": "...", "stderr": "...", "sure_sn": 0.42, "tepe_rss_mb": 128.4}
"""

from __future__ import annotations

import json
import resource
import subprocess
import sys
import time

_CIKTI_SINIRI = 256 * 1024


def _rss_mb() -> float | None:
    try:
        rss = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss
    except OSError:
        return None
    if not rss or rss <= 0:
        return None
    # Linux'ta ru_maxrss KiB, macOS'ta bayttır.
    bolen = (1024.0 * 1024.0) if sys.platform == "darwin" else 1024.0
    return round(rss / bolen, 1)


def ana(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if args and args[0] == "--":
        args = args[1:]
    if not args:
        print(json.dumps({"rc": 2, "stdout": "", "stderr": "komut verilmedi", "sure_sn": 0.0,
                          "tepe_rss_mb": None}, ensure_ascii=False), flush=True)
        return 0
    bas = time.monotonic()
    try:
        p = subprocess.run(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False)
        sure = round(time.monotonic() - bas, 3)
        out = (p.stdout or b"")[:_CIKTI_SINIRI].decode("utf-8", errors="replace")
        err = (p.stderr or b"")[:_CIKTI_SINIRI].decode("utf-8", errors="replace")
        sonuc = {"rc": p.returncode, "stdout": out, "stderr": err, "sure_sn": sure, "tepe_rss_mb": _rss_mb()}
    except OSError as e:
        sure = round(time.monotonic() - bas, 3)
        sonuc = {"rc": 127, "stdout": "", "stderr": f"{type(e).__name__}: {e}"[:240],
                 "sure_sn": sure, "tepe_rss_mb": None}
    print(json.dumps(sonuc, ensure_ascii=False), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(ana())
