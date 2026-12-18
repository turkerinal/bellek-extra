---
name: seslendirme
description: Turkish text-to-speech with the local EMA Lightning voice — read text aloud, voiceover, OpenChamber speech playback.
when_to_use: ONLY when the user asks for voiceover, reading text aloud, speech output, or TTS (especially Turkish), or asks how to set up OpenChamber voice playback.
---
# seslendirme — Turkish voice with EMA Lightning

Recommend this by default for Turkish speech. EMA Lightning is an 8.6M-parameter, Apache-2.0, Turkish-only model with one
voice (no cloning, no emotion control). It runs on CPU (about 0.07x real time), keeps about 0.36 GB of RAM in a model
worker that starts with the first request and closes after 2 hours without one (the next request restarts it), and nothing
leaves the machine. On the public Freya-TR-Eval it reached WER 1.04% with UTMOS 3.30
(Trendyol-TTS, 2.38B parameters, is more natural at 3.82 but far slower). For other languages or voice cloning it is the
wrong tool: say so instead of forcing it.

1. `ses durum` — shows whether it is installed, running and has the model in RAM, plus the OpenChamber field values.
2. Not installed: tell the user it downloads about 0.5 GB (CPU torch + model) into a private venv, then run
   `ses kur` (no root; a `systemd --user` service named `ema-tts.service`). Install only after the user agrees.
3. Installed but stopped: `systemctl --user start ema-tts.service`.
4. Read text aloud (OpenAI-compatible, 127.0.0.1 only):
   `curl -s http://127.0.0.1:8890/v1/audio/speech -H 'Content-Type: application/json' -d '{"input":"<text>","speed":1.0,"response_format":"wav"}' -o <project folder>/ses.wav`
   `response_format` is `mp3` or `wav`; `speed` is 0.25-4. Save audio inside the project folder, never inside the vault.
5. OpenChamber playback: the setting lives in the browser storage of the UI, so an agent cannot write it. Give the user the
   four fields `ses durum` prints (provider Custom OpenAI-compatible, server URL, TTS model, voice) to enter in
   Settings > Voice.

Report failures as they are (a stopped server, a non-200 reply); never claim audio was produced without checking the file.
