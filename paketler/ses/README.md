# Read aloud and speech-to-text: EMA Lightning and TinyASR for Turkish

> A bellek-extra package, v1.3.0 (until bellek 0.106.0 it was the built-in `bellek ses` command). Türkçe: [README.tr.md](README.tr.md).

OpenChamber can read answers aloud and type what you say into the microphone (Settings → Voice). `ses kur` installs both:
EMA Lightning reads, TinyASR Turkish transcribes. For reading aloud, the recommended method is a locally running
[EMA Lightning](https://huggingface.co/canberkkkkkk/ema-lightning) server; if the user asks for a voiceover, the agent
recommends it too (`seslendirme` skill). No cloud key is needed, and text never leaves the machine.

```bash
ses kur      # downloads ~0.5 GB (CPU torch + model), separate virtual env, no root; systemd --user service (ema-tts.service);
             # then compiles TinyASR Turkish (~32 MB) and points OpenChamber's microphone setting at it
ses durum    # is it installed, is it running, STT status, OpenChamber connection, the 4 fields for reading aloud
ses kaldir   # removes the service, the virtual env and the setting; restores OpenChamber's microphone setting
```

Dictation needs no manual step (see "Dictation in OpenChamber"). For reading aloud, you enter the fields that `kur` prints at the end into OpenChamber → Settings → Voice **by hand** (the playback setting lives in the interface's
browser storage and cannot be written from a file): Provider **Custom (OpenAI compatible)**, Server URL `http://127.0.0.1:8890/v1`,
TTS model `ema-lightning`, Voice `ema`. The server provides the standard `POST /v1/audio/speech` endpoint (mp3/wav, `speed` 0.25–4); other
clients on this machine can use it too. It listens only on `127.0.0.1`.

- **Why this model:** 8.6M parameters, Apache-2.0, a single Turkish voice. Word error rate 1.04% on Freya-TR-Eval (independent
  re-measurement; 0.92% on the model card), naturalness UTMOS 3.30. The equivalent small competitor Antalia-2 Mini (7.6M; WER 1.09%,
  UTMOS 3.18) is slightly faster on CPU, but its measurements come from its owner's own page; no independent measurement was found. A more natural
  voice (Trendyol-TTS, UTMOS 3.82) has 2.38B parameters and runs in real time only on a GPU.
- **Cost (this machine, CPU):** the model runs in a separate worker process and holds ~0.36 GB RAM (main load PyTorch; the
  model file is 34 MB); the always-listening server itself stays at ~25 MB. The worker starts with the first speech request
  and, if no request arrives for 2 hours, is closed so the ~0.36 GB goes back to the system; the next request starts it again,
  answers, and the 2-hour window restarts. The first request after a cold start takes ~3–3.6 s (torch + model load), a warm
  request ~0.3 s for 0.9 s of audio (RTF ~0.07). Nothing uses CPU while idle. `--idle-minutes` changes the window (0 = never
  close). `ses durum` says whether the model is currently in RAM.
- **Limits:** a single voice, no cloning and no emotion, Turkish only (foreign words are read using Turkish spelling rules). Numbers,
  dates and amounts are read through a text normalizer; listen to texts such as banking, health or legal content before publishing them.
  Tell listeners that the generated audio is AI-generated (a responsible-use condition of the model card).
- If there is a manually installed service with the same name (`ema-tts.service`), `kur` overwrites its unit file; `kaldir`
  touches the service only if the unit file this package installed is present.
- **Pronunciation fixes:** the server corrects the text before handing it to EMA's text normalizer (normalizer-tr).
  A small built-in lexicon reads `MB`/`KB`/`TB` aloud and says `GPU`/`CPU`/`GitHub`/`Wi-Fi` the English way
  (ordinals such as `3. kat`, `12. taksiti`, `2. kez` are handled directly by normalizer-tr 0.9.0+; `ses kur` installs
  `normalizer-tr>=0.9.0`). Put your own words in `~/.config/bellek/ses-sozluk.json`:
  `{"kelimeler": {"OpenChamber": "opın çeymbır", "GPU": "GPU"}}`. The file is re-read when it changes, without a
  restart; all-caps abbreviations (`GPU`) match only that spelling, other words match regardless of case; an
  apostrophe suffix is kept (`GPU'yu` → `ci pi yu'yu`); map a word to itself to turn a built-in entry off. A broken
  file never blocks speech; it is only logged.

## Speech-to-text: TinyASR

`ses kur` also installs [TinyASR](https://github.com/dkaraush/tinyasr) and its quantized INT4 model from Hugging Face
(`TelegramMessenger/TinyASR`). No service keeps the model in RAM: each transcription runs in a short-lived subprocess (`python -I`) and returns its RAM as soon as it finishes. Audio never
leaves the machine and transcripts are never written to log files.

```bash
ses stt kur --dil tr                      # compiles TinyASR locally with cargo and downloads tr (~32 MB) + Silero VAD
ses stt kur --dil tr,en                   # adds missing language packs without re-downloading existing ones
ses stt durum                             # installed library, models and languages
ses stt coz kayit.ogg --dil tr            # prints transcript to stdout (supports --is-parcacigi N, --json, --sozcukler)
ses stt kaldir                            # removes STT data and config only (does not touch TTS)
ses kur --sttsiz                          # installs TTS only
ses kur --openchambersiz                  # leaves OpenChamber's microphone setting alone
```

- **Default (v1.3.0):** `ses kur` installs TTS first and then TinyASR Turkish (a single constant in `ses/stt.py`:
  `VARSAYILAN_STT = "tinyasr"`). An STT error (such as a missing `cargo`) leaves TTS intact, does not touch OpenChamber
  and exits with code 1 (`--json` stays valid JSON with the STT error). An installed STT is not downloaded again.
- **Server endpoint:** the same local server (`127.0.0.1:8890`) also offers OpenAI-style `POST /v1/audio/transcriptions`
  (`multipart/form-data`: `file`, optional `language`, `response_format` `json` or `text`; up to 26 MB; any format `ffmpeg`
  reads). One transcription runs at a time and never blocks speech output. The audio stays in a private temporary folder
  only while it is transcribed. The Host/Origin checks and the optional token apply here too.

- **License separation:** TinyASR is licensed under **GPL-3.0-or-later**. Its source code is **not** included in this
  repository; during `ses stt kur` the pinned source files are fetched over HTTPS with SHA-256 verification, compiled
  on the user's machine (`cargo`, Rust 1.85+), and the source and build artifacts are deleted afterwards (only `LICENSE`
  and `LICENSE-EXCEPTION.md` are kept). This package itself remains **MIT**.
- **Paths & isolation:** STT stores its files in `~/.local/share/bellek/ses-stt/` and config in
  `~/.config/bellek/ses-stt.json` (respecting `XDG_DATA_HOME` / `XDG_CONFIG_HOME`). `ses kaldir` does not touch STT,
  and `ses stt kaldir` does not touch TTS.
- **Language priority:** language codes are derived from the 38 model pack filenames. When a language appears in more
  than one pack, a single pinned rule applies: `en → en-ru-uk`, `fa → fa`, `bn → bn`.
- **Measurements (Ryzen 5 5600H, 270 real Turkish recordings from FLEURS + Common Voice):** WER **6.06%** vs
  `whisper-large-v3-turbo` **6.13%**; 1-thread RTF **~0.04**; peak RSS **~95–155 MB** vs **~1650 MB**.
- **Limits:** 4–8 points behind `whisper-large-v3-turbo` on proper nouns; skips words in very noisy audio (0 dB SNR);
  only Turkish has been benchmarked.
- **Prerequisites:** `cargo` / Rust 1.85+ (for compilation) and `ffmpeg` (for decoding audio files).

### Dictation in OpenChamber

If OpenChamber is present, `ses kur` writes its dictation setting: OpenAI-compatible server, address
`http://127.0.0.1:8890/v1`, model `tinyasr`, language `tr`. It prints and keeps the old value of every field it changes.

```bash
ses openchamber durum      # is it connected
ses openchamber uygula     # connect again (also after you changed the setting by hand)
ses openchamber geri-al    # back to the old values; the next `ses kur` does not connect it again
```

- While the app runs the setting goes through its own settings endpoint, otherwise into its settings file. If the endpoint
  asks for a password, the file is still written on OpenChamber 2.8.1 and later (the app picks the change up by itself);
  on older versions the setting waits and the command says what to do.
- `ses kur` leaves a setting you changed afterwards alone. `BELLEK_OPENCHAMBER=0` or bellek's `--no-openchamber` turns
  automatic writing off.
- Only the microphone setting is written; the read-aloud fields live in browser storage and are entered by hand.
