#!/usr/bin/env python3
"""Kısa ömürlü TinyASR çözüm işçisi (`python -I ses/stt_isci.py`).

Yalnız Python standart kütüphanesi (ctypes, array, subprocess, json) kullanır.
ffmpeg ile sesi 16 kHz mono s16le olarak akışla okur, 1 saniyelik parçalarla TinyASR'a iter ve her itişten sonra
çıkan sözcükleri boşaltır. Transkript hiçbir günlüğe yazılmaz.
"""
from __future__ import annotations

import argparse
import array
import ctypes
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ORNEK_HIZI = 16000
PARCA_BAYT = ORNEK_HIZI * 2  # 1 saniye, s16le mono
BEAM = 4


def metin_birlestir(kelimeler: list[dict]) -> str:
    """TinyASR sözcük listesini `join` ve satır sonu (`\\n`) kuralına uyarak birleştirir."""
    parcalar: list[str] = []
    for k in kelimeler:
        t = k.get("text", "")
        if not t:
            continue
        if parcalar and not k.get("join") and not parcalar[-1].endswith("\n"):
            parcalar.append(" ")
        parcalar.append(t)
    return "".join(parcalar).strip()


def _kutuphane_yukle(lib_yolu: str) -> ctypes.CDLL:
    lib = ctypes.CDLL(lib_yolu)
    lib.tinyasr_load_file.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_char_p, ctypes.c_size_t]
    lib.tinyasr_load_file.restype = ctypes.c_void_p
    lib.tinyasr_set_threads.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
    lib.tinyasr_set_threads.restype = None
    lib.tinyasr_free.argtypes = [ctypes.c_void_p]
    lib.tinyasr_free.restype = None
    lib.tinyasr_file_new.argtypes = [
        ctypes.c_void_p, ctypes.c_char_p, ctypes.c_uint32, ctypes.c_char_p, ctypes.c_size_t,
    ]
    lib.tinyasr_file_new.restype = ctypes.c_void_p
    lib.tinyasr_file_push.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_float), ctypes.c_size_t]
    lib.tinyasr_file_push.restype = None
    lib.tinyasr_file_finish.argtypes = [ctypes.c_void_p]
    lib.tinyasr_file_finish.restype = None
    lib.tinyasr_file_next.argtypes = [ctypes.c_void_p]
    lib.tinyasr_file_next.restype = ctypes.c_char_p
    lib.tinyasr_file_free.argtypes = [ctypes.c_void_p]
    lib.tinyasr_file_free.restype = None
    return lib


def _parca_oku(stream, boyut: int) -> bytes:
    """Borudan tam `boyut` bayta kadar (ya da EOF'a kadar) okur."""
    parcalar = []
    kalan = boyut
    while kalan > 0:
        b = stream.read(kalan)
        if not b:
            break
        parcalar.append(b)
        kalan -= len(b)
    return b"".join(parcalar)


def _bosalt(lib, f_handle, kelimeler: list[dict]) -> None:
    while True:
        p = lib.tinyasr_file_next(f_handle)
        if not p:
            break
        kelimeler.extend(json.loads(p.decode("utf-8")))


def coz_dosya(
    lib_yolu: str,
    model_yolu: str,
    vad_yolu: str,
    dil: str,
    is_parcacigi: int,
    dosya: str,
    *,
    sozcukler: bool = False,
    ffmpeg_yolu: str | None = None,
) -> dict:
    ff = ffmpeg_yolu or shutil.which("ffmpeg")
    if not ff:
        raise RuntimeError("ffmpeg bulunamadı")

    mutlak_ses = str(Path(dosya).resolve())
    lib = _kutuphane_yukle(lib_yolu)
    err = ctypes.create_string_buffer(512)
    models = lib.tinyasr_load_file(model_yolu.encode("utf-8"), vad_yolu.encode("utf-8"), err, len(err))
    if not models:
        mesaj = err.value.decode("utf-8", errors="replace").strip() or "bilinmeyen hata"
        raise RuntimeError(f"model yüklenemedi: {mesaj}")

    lib.tinyasr_set_threads(models, max(1, int(is_parcacigi)))
    f_handle = None
    proc = None
    hata = tempfile.TemporaryFile()  # boru olsaydı çok hata yazan ffmpeg dolunca kilitlenirdi
    kelimeler: list[dict] = []
    toplam_ornek = 0
    olcek = 1.0 / 32768.0
    try:
        f_handle = lib.tinyasr_file_new(models, dil.encode("utf-8"), BEAM, err, len(err))
        if not f_handle:
            mesaj = err.value.decode("utf-8", errors="replace").strip() or "bilinmeyen hata"
            raise RuntimeError(f"çözüm oturumu açılamadı: {mesaj}")

        cmd = [ff, "-nostdin", "-v", "error", "-protocol_whitelist", "file,pipe", "-i", mutlak_ses, "-f", "s16le", "-ac", "1", "-ar", str(ORNEK_HIZI), "-"]
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=hata, stdin=subprocess.DEVNULL)
        artik = b""
        while True:
            ham = _parca_oku(proc.stdout, PARCA_BAYT)
            if not ham:
                break
            if artik:
                ham = artik + ham
                artik = b""
            if len(ham) % 2:
                artik = ham[-1:]
                ham = ham[:-1]
            if not ham:
                continue
            pcm = array.array("h")
            pcm.frombytes(ham)
            if sys.byteorder != "little":
                pcm.byteswap()
            f32 = array.array("f", (x * olcek for x in pcm))
            adet = len(f32)
            toplam_ornek += adet
            c_buf = (ctypes.c_float * adet).from_buffer(f32)
            lib.tinyasr_file_push(f_handle, c_buf, adet)
            _bosalt(lib, f_handle, kelimeler)

        proc.wait()
        hata.seek(max(0, hata.seek(0, 2) - 4096))
        stderr_veri = hata.read().decode("utf-8", errors="replace").strip()
        if proc.returncode != 0:
            ilk = stderr_veri.splitlines()[-1].strip() if stderr_veri else f"çıkış {proc.returncode}"
            raise RuntimeError(f"ffmpeg hatası: {ilk}")

        if toplam_ornek > 0:
            lib.tinyasr_file_finish(f_handle)
            _bosalt(lib, f_handle, kelimeler)
    finally:
        if proc is not None:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
            if proc.stdout:
                proc.stdout.close()
        hata.close()
        if f_handle:
            lib.tinyasr_file_free(f_handle)
        lib.tinyasr_free(models)

    sonuc: dict = {
        "text": metin_birlestir(kelimeler),
        "duration": round(toplam_ornek / float(ORNEK_HIZI), 4),
        "language": dil,
    }
    if sozcukler:
        sonuc["words"] = kelimeler
    return sonuc


def ana(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="TinyASR kısa ömürlü çözüm işçisi")
    ap.add_argument("--lib", required=True)
    ap.add_argument("--model", required=True)
    ap.add_argument("--vad", required=True)
    ap.add_argument("--dil", required=True)
    ap.add_argument("--is-parcacigi", type=int, default=1)
    ap.add_argument("--dosya", required=True)
    ap.add_argument("--sozcukler", action="store_true")
    args = ap.parse_args(argv)
    try:
        sonuc = coz_dosya(
            args.lib,
            args.model,
            args.vad,
            args.dil,
            args.is_parcacigi,
            args.dosya,
            sozcukler=args.sozcukler,
        )
    except Exception as exc:
        print(f"{exc}", file=sys.stderr, flush=True)
        return 1
    print(json.dumps(sonuc, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(ana())
