#!/usr/bin/env python3
"""Gölge STT işçisi: ufakzeka-kulak (FastConformer-TDT, sherpa-onnx int8) ile sesi çözer, yalnız kıyas içindir.

Ses baytları stdin'den okunur (diske yazılmaz), ffmpeg ile 16 kHz mono PCM'e çözülür, Silero VAD ile konuşma
parçalarına ayrılır; parçalar `azami_parca_sn`'yi geçmeyecek biçimde birleştirilir/bölünür, sırayla çözülür ve
metinler birleştirilir. Model çağrısı ve kazanç (8) ses-model-kiyas/betikler/olc_isci.py ile aynıdır.

Botun kendisi yalnız stdlib kullandığından bu betik ayrı bir Python ortamıyla (sherpa-onnx + numpy) ve kendi bellek
sınırlı transient systemd biriminde çalışır. Çıktı (stdout, tek JSON satırı):
{"text": "...", "duration": 12.3, "parca": 2, "yukleme_sn": 0.6, "cozum_sn": 0.2, "tepe_rss_mb": 300.1}
"""

from __future__ import annotations

import argparse
import json
import os
import resource
import subprocess
import sys
import time

ORNEK_HIZI = 16000
VARSAYILAN_FFMPEG = "/usr/bin/ffmpeg"
UFAK_KAZANC = 8.0  # ufakzeka model kartı: sherpa girişinde kazanç 8
PAY_SN = 0.25  # konuşma parçasının iki yanına eklenen pay


def parcala(segmentler: list[tuple[int, int]], toplam: int, azami_sn: float = 30.0,
            hiz: int = ORNEK_HIZI, pay_sn: float = PAY_SN) -> list[tuple[int, int]]:
    """VAD konuşma aralıklarını (başlangıç, bitiş örnek) çözülecek parçalara çevirir (yalnız stdlib).

    - Her aralığa iki yandan `pay_sn` eklenir, [0, toplam] içine kırpılır.
    - Ardışık aralıklar, birleşik uzunluk `azami_sn`'yi aşmıyorsa (aradaki sessizlik dahil) tek parça olur.
    - `azami_sn`'den uzun aralık eşit uzunlukta, her biri `azami_sn`'yi aşmayan parçalara bölünür.
    Dönen her parça için bitiş - başlangıç <= azami_sn * hiz garantidir.
    """
    azami = int(azami_sn * hiz)
    if azami <= 0 or toplam <= 0:
        return []
    pay = int(pay_sn * hiz)
    payli = []
    for bas, son in sorted(segmentler):
        b, s = max(0, int(bas) - pay), min(toplam, int(son) + pay)
        if s > b:
            payli.append((b, s))
    # örtüşenleri birleştir
    birlesik: list[list[int]] = []
    for b, s in payli:
        if birlesik and b <= birlesik[-1][1]:
            birlesik[-1][1] = max(birlesik[-1][1], s)
        else:
            birlesik.append([b, s])
    # uzunları böl
    kisa: list[tuple[int, int]] = []
    for b, s in birlesik:
        n = -(-(s - b) // azami)  # tavan
        adim = -(-(s - b) // n)
        for i in range(n):
            kisa.append((b + i * adim, min(s, b + (i + 1) * adim)))
    # komşuları sınırı aşmadan topla
    sonuc: list[tuple[int, int]] = []
    for b, s in kisa:
        if sonuc and s - sonuc[-1][0] <= azami:
            sonuc[-1] = (sonuc[-1][0], s)
        else:
            sonuc.append((b, s))
    return sonuc


def pcm_coz(veri: bytes, ffmpeg: str = VARSAYILAN_FFMPEG) -> bytes:
    """ffmpeg ile stdin'den gelen ses baytlarını 16 kHz mono s16le PCM'e çevirir (diske yazmadan)."""
    p = subprocess.run(
        [ffmpeg, "-v", "error", "-i", "pipe:0", "-f", "s16le", "-ac", "1", "-ar", str(ORNEK_HIZI), "pipe:1"],
        input=veri, capture_output=True, check=False,
    )
    if p.returncode != 0:
        err = (p.stderr or b"").decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"ffmpeg çözülemedi (çıkış {p.returncode}): {err[:200]}")
    return p.stdout


def ses_coz(veri: bytes, model_dizini: str, vad_model: str, azami_parca_sn: float = 30.0,
            ffmpeg: str = VARSAYILAN_FFMPEG, is_parcacigi: int = 1) -> dict:
    pcm = pcm_coz(veri, ffmpeg=ffmpeg)
    if len(pcm) % 2:
        pcm = pcm[:-1]
    if len(pcm) < 2:
        return {"text": "", "duration": 0.0, "parca": 0, "yukleme_sn": 0.0, "cozum_sn": 0.0}

    import numpy as np
    import sherpa_onnx

    x = np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768.0
    t = time.perf_counter()
    d = model_dizini
    rec = sherpa_onnx.OfflineRecognizer.from_transducer(
        encoder=os.path.join(d, "encoder.int8.onnx"), decoder=os.path.join(d, "decoder.int8.onnx"),
        joiner=os.path.join(d, "joiner.int8.onnx"), tokens=os.path.join(d, "tokens.txt"),
        num_threads=max(1, is_parcacigi), sample_rate=ORNEK_HIZI, feature_dim=80,
        decoding_method="greedy_search", model_type="nemo_transducer",
    )
    cfg = sherpa_onnx.VadModelConfig()
    cfg.silero_vad.model = vad_model
    cfg.silero_vad.threshold = 0.5
    cfg.silero_vad.min_silence_duration = 0.25
    cfg.silero_vad.min_speech_duration = 0.25
    cfg.silero_vad.max_speech_duration = max(1.0, azami_parca_sn - 2 * PAY_SN)
    cfg.sample_rate = ORNEK_HIZI
    cfg.num_threads = 1
    vad = sherpa_onnx.VoiceActivityDetector(cfg, buffer_size_in_seconds=max(60.0, len(x) / ORNEK_HIZI + 5))
    yukleme_sn = time.perf_counter() - t

    t = time.perf_counter()
    pencere = cfg.silero_vad.window_size
    segmentler = []

    def _topla():
        while not vad.empty():
            seg = vad.front
            segmentler.append((int(seg.start), int(seg.start) + len(seg.samples)))
            vad.pop()

    for i in range(0, len(x), pencere):
        vad.accept_waveform(x[i:i + pencere])
        _topla()
    vad.flush()
    _topla()

    kazanc = np.float32(UFAK_KAZANC)
    metinler = []
    parcalar = parcala(segmentler, len(x), azami_sn=azami_parca_sn)
    for b, s in parcalar:
        st = rec.create_stream()
        st.accept_waveform(ORNEK_HIZI, x[b:s] * kazanc)
        rec.decode_stream(st)
        m = st.result.text.strip()
        if m:
            metinler.append(m)
    cozum_sn = time.perf_counter() - t
    return {
        "text": " ".join(metinler).strip(),
        "duration": round(len(x) / ORNEK_HIZI, 2),
        "parca": len(parcalar),
        "azami_parca_sn": round(max(((s - b) / ORNEK_HIZI for b, s in parcalar), default=0.0), 2),
        "yukleme_sn": round(yukleme_sn, 3),
        "cozum_sn": round(cozum_sn, 3),
    }


def ana(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="stdin'deki sesi ufakzeka-kulak (sherpa-onnx) ile çözer (gölge kıyas).")
    ap.add_argument("--model-dizini", required=True)
    ap.add_argument("--vad-model", required=True)
    ap.add_argument("--azami-parca-sn", type=float, default=30.0)
    ap.add_argument("--ffmpeg", default=VARSAYILAN_FFMPEG)
    ap.add_argument("--is-parcacigi", type=int, default=1)
    args = ap.parse_args(argv)
    try:
        veri = sys.stdin.buffer.read()
        sonuc = ses_coz(veri, args.model_dizini, args.vad_model, azami_parca_sn=args.azami_parca_sn,
                        ffmpeg=args.ffmpeg, is_parcacigi=args.is_parcacigi)
    except Exception as e:  # noqa: BLE001
        print(f"gölge hatası: {type(e).__name__}: {str(e)[:200]}", file=sys.stderr, flush=True)
        return 1
    sonuc["tepe_rss_mb"] = round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024, 1)
    print(json.dumps(sonuc, ensure_ascii=False), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(ana())
