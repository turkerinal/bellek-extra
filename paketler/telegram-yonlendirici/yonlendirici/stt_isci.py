#!/usr/bin/env python3
"""Bağımsız konuşmadan metne (STT) işçisi: faster-whisper ile tek ses dosyasını çözer ve çıkar.

Botun kendisi yalnız stdlib kullandığından bu betik ayrı bir Python ortamıyla (ayar: `stt_python`)
ve gerekirse kendi bellek sınırına sahip transient systemd birimiyle çalıştırılır.
Çıktı (stdout): {"text": "...", "duration": 1.23}
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys

VARSAYILAN_MODEL = "mobiuslabsgmbh/faster-whisper-large-v3-turbo"
VARSAYILAN_DIL = "tr"
VARSAYILAN_FFMPEG = "/usr/bin/ffmpeg"
ORNEK_HIZI = 16000


def pcm_coz(dosya: str, ffmpeg: str = VARSAYILAN_FFMPEG) -> bytes:
    """ffmpeg ile ses/video dosyasını 16 kHz mono s16le ham PCM baytlarına çevirir."""
    p = subprocess.run(
        [ffmpeg, "-v", "error", "-i", dosya, "-f", "s16le", "-ac", "1", "-ar", str(ORNEK_HIZI), "-"],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        check=False,
    )
    if p.returncode != 0:
        err = (p.stderr or b"").decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"ffmpeg çözülemedi (çıkış {p.returncode}): {err[:300]}")
    return p.stdout


def ses_coz(dosya: str, model_adi: str = VARSAYILAN_MODEL, dil: str = VARSAYILAN_DIL,
            ffmpeg: str = VARSAYILAN_FFMPEG) -> dict:
    pcm = pcm_coz(dosya, ffmpeg=ffmpeg)
    if len(pcm) < 2:
        return {"text": "", "duration": 0.0}
    if len(pcm) % 2:
        pcm = pcm[:-1]

    import numpy as np
    from faster_whisper import WhisperModel

    ses = np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768.0
    model = WhisperModel(model_adi, device="cpu", compute_type="int8")
    parcalar, bilgi = model.transcribe(ses, language=dil, vad_filter=True, beam_size=5)
    metin = " ".join(s.text.strip() for s in parcalar if getattr(s, "text", None) and s.text.strip()).strip()
    sure = float(getattr(bilgi, "duration", 0.0) or (len(ses) / ORNEK_HIZI))
    return {"text": metin, "duration": round(sure, 2)}


def ana(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Tek ses dosyasını faster-whisper ile metne çevirir.")
    ap.add_argument("dosya", help="Çözülecek ses veya video dosyası")
    ap.add_argument("--model", default=VARSAYILAN_MODEL)
    ap.add_argument("--language", default=VARSAYILAN_DIL)
    ap.add_argument("--ffmpeg", default=VARSAYILAN_FFMPEG)
    args = ap.parse_args(argv)
    try:
        sonuc = ses_coz(args.dosya, model_adi=args.model, dil=args.language, ffmpeg=args.ffmpeg)
    except Exception as e:  # noqa: BLE001
        print(f"stt hatası: {e}", file=sys.stderr, flush=True)
        return 1
    print(json.dumps(sonuc, ensure_ascii=False), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(ana())
