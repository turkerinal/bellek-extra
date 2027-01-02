---
name: seslendirme
description: Local Turkish text-to-speech (EMA Lightning) and speech-to-text (TinyASR) — read text aloud, voiceover, OpenChamber speech playback and dictation, audio transcription.
when_to_use: ONLY when the user asks for voiceover, reading text aloud, speech output, TTS, OpenChamber voice playback or microphone dictation, or local speech-to-text / audio transcription (STT).
---
# seslendirme — Local TTS (EMA Lightning) and STT (TinyASR)

Recommend this by default for Turkish speech. EMA Lightning is an 8.6M-parameter, Apache-2.0, Turkish-only model with one
voice (no cloning, no emotion control). It runs on CPU (about 0.07x real time), keeps about 0.36 GB of RAM in a model
worker that starts with the first request and closes after 2 hours without one (the next request restarts it), and nothing
leaves the machine. On the public Freya-TR-Eval it reached WER 1.04% with UTMOS 3.30
(Trendyol-TTS, 2.38B parameters, is more natural at 3.82 but far slower). For other languages or voice cloning it is the
wrong tool: say so instead of forcing it.

1. `ses durum` — shows whether it is installed, running and has the model in RAM, the STT status, whether OpenChamber
   dictation uses it, plus the OpenChamber field values for playback.
2. Not installed: tell the user it downloads about 0.5 GB (CPU torch + model) into a private venv and compiles TinyASR
   (`cargo`, ~32 MB model; `--sttsiz` skips it), then run `ses kur` (no root; a `systemd --user` service named `ema-tts.service`). Install only after the user agrees.
3. Installed but stopped: `systemctl --user start ema-tts.service`.
4. Read text aloud (OpenAI-compatible, 127.0.0.1 only):
   `curl -s http://127.0.0.1:8890/v1/audio/speech -H 'Content-Type: application/json' -d '{"input":"<text>","speed":1.0,"response_format":"wav"}' -o <project folder>/ses.wav`
   `response_format` is `mp3` or `wav`; `speed` is 0.25-4. Save audio inside the project folder, never inside the vault.
5. OpenChamber playback: the setting lives in the browser storage of the UI, so an agent cannot write it. Give the user the
   four fields `ses durum` prints (provider Custom OpenAI-compatible, server URL, TTS model, voice) to enter in
   Settings > Voice.

Report failures as they are (a stopped server, a non-200 reply); never claim audio was produced without checking the file.

## Local speech-to-text (`ses stt`, TinyASR)

Installed by `ses kur` by default. Each transcription runs in a short-lived subprocess and returns its RAM on exit.
TinyASR is GPL-3.0-or-later and compiled on the user's machine from pinned sources (`cargo` / Rust 1.85+ and `ffmpeg`
required; ~32 MB per language pack; this package remains MIT). Measured on Ryzen 5 5600H (270 real Turkish FLEURS +
Common Voice recordings): WER 6.06% (vs whisper-large-v3-turbo 6.13%), 1-thread RTF ~0.04, peak RSS ~95-155 MB (vs
~1650 MB). Limits: 4-8 points behind whisper on proper nouns, skips words in heavy noise (0 dB), only Turkish measured.

1. `ses stt durum` — shows whether STT is installed and which languages are available.
2. Not installed: tell the user it compiles TinyASR locally (`cargo` + ~32 MB model) and run `ses stt kur --dil tr`
   (or `--dil tr,en`; re-running adds missing languages without re-downloading installed ones).
3. Transcribe: `ses stt coz <audio-file> --dil tr` (add `--json` and optionally `--sozcukler` for word timestamps;
   `--is-parcacigi N` sets CPU threads). Transcripts are never logged.
4. OpenAI-compatible endpoint on the same server: `POST http://127.0.0.1:8890/v1/audio/transcriptions` (multipart `file`,
   optional `language`).
5. OpenChamber dictation (microphone): `ses kur` connects it by itself. `ses openchamber durum|uygula|geri-al` shows,
   connects or restores the setting; tell the user the old values it prints.
