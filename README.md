# bellek-extra

Optional extra packages for the **bellek** memory engine. **Only `bellek-servis` is installed
automatically** (by bellek 0.133.0+ on Linux, pinned to a version and digest in the engine; turn it off with
`./bellek extra kapat bellek-servis`). Every other package is a small, self-contained tool that an agent installs only
when the user asks for it, by following the package's `AGENTS.md`. That request is the approval; the agent does not ask again.

## Packages

| Package | What it does |
| --- | --- |
| [`openchamber-ayar`](paketler/openchamber-ayar) | Check and enable the optional OpenChamber/OpenCode settings module supplied with bellek. |
| [`evren-kota`](paketler/evren-kota) | Shows EvrenLLM account daily quota on OpenChamber's Settings → Usage page. |
| [`agy-kota`](paketler/agy-kota) | Shows Antigravity CLI (`agy`) quota — Gemini and Claude/GPT pools, 5-hour and weekly — on the Usage page. |
| [`telegram-yonlendirici`](paketler/telegram-yonlendirici) | A personal assistant in one Telegram chat: a persistent assistant session opens OpenCode/OpenChamber work sessions on your behalf or writes to ongoing ones. The bot tracks those jobs, asks permission requests with buttons and brings the assistant's short summary back; plain `"dur"` as a reply to a job's message stops that job directly, and other `"dur"` messages interrupt a running assistant turn and also forward to the assistant with a context note. `/pano` shows the current bellek dashboard without calling a model; `/kademe` shows and changes the light/medium/strong job models. Optionally answers bellek's remote approval requests (a button, plus a 4-digit code for root actions; needs bellek 0.91.0+). Optional local voice messages. Python standard library only; listens to one paired account. |
| [`guvenlik`](paketler/guvenlik) | Security for your own applications and home network: scope-guarded scans on request (secrets, dependencies, code, web headers/TLS, ports, registered devices, this machine), one-time owner-approved grants for active tests, plus a source-first agent audit adapted from Cloudflare's security-audit-skill — coverage ledger, independent validation and a bwrap sandbox. No stack to host; findings go to a fix loop and bellek tasks. |
| [`tarayici`](paketler/tarayici) | Browser for `bellek web` and scheduled tasks (Linux). Uses a separate profile and can use a session you opened. Public sites are available by default except finance sites. Use `--site` to restrict access. The engine asks before enabling the driver. |
| [`bellek-servis`](paketler/bellek-servis) | Installed by bellek itself on Linux: a systemd user timer that checks the vault every 15 minutes, runs safe repairs and takes a verified daily backup. Telegram notifications if the bot is paired; AI diagnosis is off by default. |
| [`ses`](paketler/ses) | Local Turkish text-to-speech with EMA Lightning and speech-to-text with TinyASR (compiled on the user's machine) behind one OpenAI-compatible server on 127.0.0.1, for OpenChamber read-aloud, voiceover and microphone dictation; `ses kur` points OpenChamber's dictation at it. No root, no cloud key. |

The machine-readable index is [`katalog.json`](katalog.json): one entry per package with version, folder, a short
summary in Turkish and English, trigger phrases, requirements and the install file name.

## Getting a package

With bellek:

```sh
bellek extra liste            # list available packages
bellek extra goster <ad>      # show details of one package
bellek extra kur <ad>         # copy the package into your projects folder
```

`bellek extra kur` clones this repository, reads `katalog.json`, copies `paketler/<ad>` into your projects folder
and then the agent reads that package's `AGENTS.md` and follows it. Your request to install is the
approval, so you are not asked a second time. Steps that need their own decision are still asked: root commands, entering a
token, opening remote approval or wider permissions, overwriting your files.

Without bellek: clone this repository and point an LLM (OpenCode, OpenChamber, Claude Code, ...) at
`paketler/<ad>/AGENTS.md` with a request such as "install the extension in this folder for me".

## How to add a package

1. Create a folder under `paketler/` whose name matches `^[a-z0-9][a-z0-9-]*$`.
2. Add an `AGENTS.md` written for an LLM: what the package is, how to check prerequisites, how to install, how to
   test it, and the hard rules (never print or copy credentials, never touch personal data).
3. Add an entry to `katalog.json` with the same schema as the existing ones; keep trigger phrases lowercase,
   Turkish-folded ASCII so bellek can match them.
4. Run the tests: `python3 -m unittest discover -s tests -q`.
5. No personal data: no real names, no e-mail addresses, no absolute home paths, no API keys. The privacy test in
   `tests/test_katalog.py` scans every tracked text file and fails on an absolute user-home path or a foreign
   e-mail address.

## License

MIT — see [LICENSE](LICENSE).
