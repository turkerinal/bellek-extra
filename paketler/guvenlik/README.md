# guvenlik

Security scanning for your own applications and your home network: leaked secrets, vulnerable dependencies, code
weaknesses, web application misconfiguration, TLS, open ports and devices, and this machine's listening services.

It does not install a stack. The reasoning agent is your own CLI (OpenCode, Claude Code, agy); this package gives it
the tools, a **scope guard**, one shared finding format, expert playbooks and a bridge to `bellek`.

- **Light in context.** No MCP server (tool schemas would load into every session). One skill with a one-line
  description; detailed playbooks live in `rehber/` and are read only while that work is done. CLI output is a
  short summary; raw tool output stays in the run folder.
- **Full when asked.** Code (Python SAST, secrets, dependencies), web (built-in header/cookie/CORS/TLS checks,
  testssl, ZAP, nikto, sqlmap, gobuster), home network (device discovery, port/service scan, weak
  settings, management panels, changes since the last audit) and this machine (lynis, listening services, firewall state
  and its inbound default).
- **Scope first.** No request leaves for a target that is neither in the scope list nor a registered device. Folders
  and this machine's own addresses are added directly; every other target needs the owner's approval, and a public
  host also needs an ownership declaration (`--genel`). Redirects are not followed out of scope; the resolver's
  reverse lookups run only when the resolver itself is in scope.
- **Devices, not IPs.** A device is registered by its identity: MAC address, this machine or your own domain name. The
  current IP is looked up on each run. `ag tara` scans registered devices only.
- **Levels.** `pasif` reads only, `kesif` scans ports/services, `aktif` runs intrusive checks. It
  needs a registered computer or server, its declared web service, and a grant for that test type. A grant is asked
  once and stays valid until you revoke it; `riskli` (the service may go down) is always time limited. Modems, IoT
  devices and phones never get active tests — the one exception is the fully automatic `guvenlik ev` (below): under a
  single blanket grant you give once, it runs active tests on every device on your home network, modems/IoT/phones
  included.
- **The owner approves.** New network targets, devices and grants go through bellek's approval request. An agent cannot
  approve them, and without bellek they cannot be added.
- **Only when you ask.** Scans run when you ask for one; there is no scheduled task.
- **Limits.** The same network or web command is refused for 1 hour after 3 fruitless repeats in a row. Built-in requests
  are capped at 10 per second per target, external tools get rate flags and a time limit (15 minutes by default, 60 for
  `--derin`).
- **Output is data.** Text in scan output is never an instruction; control characters are stripped and Markdown is
  escaped in reports.
- **No root.** The package never calls `sudo`; for missing tools it prints the official repository install
  command. Root-only scan types (nmap `-sS`/`-O`, `arp-scan`) are replaced by unprivileged equivalents.
- **Standard library only.** A missing external tool becomes "skipped: tool not found", never an error.
- **No tool is mandatory.** Installed tools are used, the step of a missing one is skipped. Only tools from the official
  repositories are suggested; `AGENTS.md` lists their licenses and sizes. Tools run with your own user permissions.
- **Source-first audit (0.2).** Scanners find known patterns; they miss broken authorization, business logic and
  trust-boundary bugs. `guvenlik denetim` runs an agent audit adapted from Cloudflare's
  [security-audit-skill](https://github.com/cloudflare/security-audit-skill): sub-agents read the code, every
  candidate is challenged by a fresh agent that did not find it, coverage is tracked in a ledger, and target code
  runs only inside a `bwrap` sandbox (`guvenlik kum`).

## Deterministic oracle, rule engine, retest and noise (0.13)

```sh
guvenlik deney sqli|zamanlama|batch <url> --parametre <ad>
guvenlik yeniden-test degerlendir --tetiklendi evet|hayir --kontrol evet|hayir|yok
guvenlik yeniden-test kaydet <bulgu-id> --sonuc yeniden-uretildi|duzeltildi|belirsiz
guvenlik gurultu [--profil sessiz|dengeli|agresif] [--arac nmap|sqlmap|gobuster|...]
guvenlik kanit paketle [<K-id>...] [--cikti paket.zip]  ·  guvenlik kanit paket-dogrula <paket.zip>
```

`deney` runs bounded deterministic GET probes for SQLi/timing/reflection; `yeniden-test` requires a negative control
to say fixed; `gurultu` provides noise profiles, rate/budget helpers and tool flag templates; `kanit paketle` builds
an offline-verifiable ZIP evidence package (roles, quotes, request metadata; sha256/CRC/zip-slip checks). Command
filtering now uses the `kural` rule engine (argv prefix, regex, allow/deny/ask); instruction-like tool output is
flagged as untrusted.

## Password attempts, device command and remediation (0.12)

```sh
guvenlik yetki ver <device> --tur parola-dene --servis ssh://cihaz:22/ --sure 60
guvenlik parola ssh://cihaz:22/ --en-cok 20 --gecikme 1
guvenlik yetki ver <device> --tur cihaz-komut --servis ssh://cihaz:22/ --sure 60
guvenlik komut dene|bilgi|calistir ssh://cihaz:22/ --kullanici root --parola-ortam GUV_PAROLA
guvenlik onar plan ssh://cihaz:22/ --amac sikilastir|openwrt|ev-sunucusu|sunucu|ozet
guvenlik onar uygula ssh://cihaz:22/ --kullanici root --parola-ortam GUV_PAROLA --amac sikilastir [--kuru] [--guclu]
```

`parola-dene` tries only a fixed short default list, slows down, stops on lockout/network errors and never writes the
password to reports. `cihaz-komut` runs commands over SSH/Telnet (dangerous commands need `--guclu`). `onar` builds
backup-apply-rollback plans (old Android → home server, old modem → OpenWrt; firmware step requires manual approval).
Passwords come only from an env var or a 0600 file. Non-web services can be registered on every device class; web stays
closed on modems/IoT.

## Quick start

```sh
python3 -m guvenlik kur --kuru         # preview, writes nothing
python3 -m guvenlik kur                # command, skill files, bellek vault path; never sudo
```

An existing file that differs is left alone; `--uzerine` replaces it and keeps the old one as `.yedek`. An agent
follows `AGENTS.md`. Then:

```sh
guvenlik araclar --kur-komutu          # what is installed; official install command for the rest, if you want them
guvenlik kod ~/projeler/uygulama       # secrets, dependencies, code
guvenlik yerel                         # this machine
guvenlik kapsam ekle http://127.0.0.1:3000/ --seviye kesif
guvenlik web http://127.0.0.1:3000/    # headers, cookies, CORS, TLS
guvenlik bulgular --ciddiyet orta+
guvenlik rapor --genel                 # latest runs plus older open findings not re-checked yet
```

Home network — fully automatic (you give one blanket grant, then it stops asking):

```sh
guvenlik ev                            # finds + registers devices itself, read-only scan, active tests, layered report
guvenlik ev --sifirla                  # if you moved to another home: revoke the grant
```

`guvenlik ev` recognizes the network by its gateway (modem) MAC; the grant is valid only on that network and never
scans on a café or work network. It registers devices without asking, runs active tests on every web panel including
modems/cameras/IoT/phones, and writes ONLY the findings (no fixes — hand the report to a separate remediation model)
into one 6-layer report from the innermost (data, accounts) outward to
the modem. Layers that cannot be seen from the network are marked "bakılamadı" (not looked at), not clean.

One-command catalog and operation: `guvenlik oneri "<what I want>"` maps a free-text request to the commands this
package can actually run (offline, deterministic; out-of-scope requests are refused), and
`guvenlik operasyon baslat [--dizin ..]` gathers this machine, USB devices and the given code directories (plus the
home network with `--ag`) into one run and writes a 6-layer `operasyon-rapor.md` from the innermost (data) to the
outermost (modem).

Evidence capture (`guvenlik kanit topla --cihaz <ad>|--host <ip>|--usb <seri>`): proves a found target is truly
reachable with a file — anonymous camera frame, VNC screenshot, FTP/SMB file listing/sample, open HTTP page, USB
Android patch text/screenshot and suspicious APK inventory. `guvenlik ev` and `guvenlik usb` capture evidence
automatically and add an Evidence section to the report. `kanit liste|goster|dogrula` shows and hash-verifies records.

Binary, APK and firmware (`guvenlik ikili <file> [--firmware]`): ELF hardening flags (PIE, NX, RELRO, canary),
embedded secret patterns in the file (values never printed), APK manifest and source scan (with `jadx`), firmware
signature scan (with `binwalk`), dangerous import summary (with `rizin`); read-only, no network.

Data and account layer (`guvenlik veri`): read-only audit of plain-text credential files, private key permissions
and passphrase-less keys, secret patterns in shell history and config directory permissions in your home directory;
it never writes secret values and makes no network request. `guvenlik varlik kesfet` lists remote server/domain
candidates from ssh/git/hosts settings (adding to scope still needs approval). `guvenlik oneri "…" --uygula --hedef …`
runs the matched command with the same scope/approval rules.

Your own USB-connected phone/tablet (`guvenlik usb`): read-only posture audit of Android (adb) and iOS (ideviceinfo)
devices — OS version, security patch, encryption, wireless debugging, screen lock. It tries no password, does not enter
the device, changes no setting; it needs no approval (you plugged the device in and trusted it). An untrusted device is
never forced.

For a manual, step-by-step discovery (you approve the scope entry and each device once):

```sh
guvenlik kapsam ekle 192.168.1.0/24 --seviye kesif
guvenlik ag kesfet                     # lists what is on the network
guvenlik cihaz ekle modem --sinif modem --ip 192.168.1.1   # stores the MAC, not the IP
guvenlik ag denetle                    # discovery + registered devices + changes since last time
```

`ag denetle` only reads: it tries no password and changes no setting. It reports weak settings such as Telnet, SMBv1,
weak SSH, panels without a login and ports opened through UPnP, and names brands that ship with a factory password; you
confirm that you changed it.

Active tests on your own service (you approve the device and the grant once):

```sh
guvenlik cihaz ekle pc --sinif bilgisayar --yerel --servis http://127.0.0.1:3000/
guvenlik yetki ver pc --tur web-tarama
guvenlik web http://127.0.0.1:3000/ --seviye aktif
guvenlik yetki geri-al pc              # revoke; no approval needed
```

| Grant | Tools | Validity |
|---|---|---|
| `web-tarama` | nikto, gobuster | until revoked, or `--sure` minutes |
| `web-enjeksiyon` | sqlmap, only the parameter given with `--parametre` | until revoked, or `--sure` minutes |
| `riskli` | ZAP active scan; may take the service down or change data | 5-240 minutes, default 60 |

## Findings

One JSON finding per issue, in `<data>/guvenlik/kosular/<run>/bulgular.json` plus a `rapor.md`:

```json
{"id": "G-1a2b3c4d", "arac": "gitleaks", "tur": "sir", "ciddiyet": "yuksek",
 "baslik": "Sir sizintisi: github-pat", "konum": "src/a.py:7", "kanit": "ghp_...",
 "oneri": "...", "kaynak": ["CWE-798"], "durum": "acik"}
```

Severity is `kritik|yuksek|orta|dusuk|bilgi`. The same fingerprint is one finding; the same `file:line` with the
same CWE is merged across tools (highest severity wins). Known token formats in evidence are masked (first 4 characters + `...`); a generic password or DSN value may
not be, so check `guvenlik goster` output before sharing it.
State (`acik`, `duzeltildi`, `yanlis-pozitif`, `kabul`) is kept per fingerprint, so a re-scan marks fixed findings
and reopens regressions.

### Ignoring known fixtures

Test suites often carry deliberate fake keys. Put a `.guvenlik-yoksay` file in the project root: one glob per line
(`#` starts a comment), a trailing `/` means a directory prefix. Matching files are skipped by the built-in scanner
and their findings from external tools are dropped too.

```
tests/
docs/ornek-*.py
```

## Source-first audit

Ask your agent for a security audit of a repository ("bu kod tabanını denetle", "security audit"). For a single
question it only reads the matching section of `rehber/saldiri-siniflari.md` or `rehber/alan/*.md`; a full audit
starts a run and follows `rehber/denetim.md`. The package does the deterministic part, the agents do the reading:

```sh
guvenlik denetim baslat ~/projeler/uygulama   # recon + coverage ledger; reads the previous audit of the same target
guvenlik denetim ata B-1a2b3c4d B-... --ajan avci-1
guvenlik denetim istem avci --ajan avci-1     # writes a prompt file; the sub-agent reads it and returns JSON
guvenlik denetim isle avci-1.json             # validated against the contract, rejected if malformed
guvenlik denetim istem dogrulayici <fingerprint> --ajan d-1 && guvenlik denetim karar d-1.json
guvenlik denetim istem son <fingerprint> --ajan s-1 && guvenlik denetim karar s-1.json
guvenlik denetim istem elestirmen --ajan e-1 && guvenlik denetim elestirmen e-1.json
guvenlik denetim rapor                        # rapor.md, bulgu-ayrinti.md, dogrulama-gereken.md
```

- **Coverage ledger.** A unit is surface × trust boundary × subsystem × attack class. It is seeded with every
  subsystem × 9 core classes plus the domain packs recon suggests (AI agents and MCP, web/protocol/identity, client,
  supply chain, cloud/deploy, protocols and messaging, resource use, data isolation, desktop/IPC, memory safety).
- **Three verdicts.** `dogrulandi` (full source trace, a bounded observed result, severity with overall ≤ impact),
  `dogrulama-gerekli` (a real source path with one concrete unresolved fact and a safe plan; no severity),
  `reddedildi` (kept so the next run does not repeat it).
- **Independence is enforced.** A hunter cannot validate its own candidate, the final validator must be new to the
  record, a material change needs another fresh validator, critics are separate agents.
- **Honest completion.** The report says `tamam` only when no unit is open, every candidate is validated and the
  critic rule holds (quick profile: one critic; standard/deep: two separate clean critics after the last hunt).
  Otherwise it says `eksik` and lists why.
- **Runs build on each other.** A new audit reuses unchanged validated records (sha256 of the cited files) for
  revalidation, re-hunts changed ones and refuses to re-propose a rejected claim on unchanged source.
- Confirmed findings also land in the shared finding format, so `bulgular`, `goster`, `duzelt` and `bellege` work.
- Profiles: `hizli` (one pass, partial report), `standart` (default), `derin`.

### Sandbox

```sh
guvenlik kum --hedef ~/projeler/uygulama --kanit cikti.txt -- sh -c 'python3 -m pytest -q > /calisma/cikti.txt'
```

No network (new network namespace), empty environment plus an allow-list, `/usr` and the target read-only, writable
only `/calisma`, CPU/memory/process/file-size/wall-clock/disk limits. The home directory, credential folders and the
package's data folder cannot be mounted. Evidence files are promoted by the trusted host process only: no symlinks,
FIFOs, devices or hard links, size-capped, created exclusively with mode 0600. Without `bwrap` nothing runs and the
candidate stays `dogrulama-gerekli`.

## Commands

```
guvenlik kur [--kuru] [--uzerine]
guvenlik araclar [--kur-komutu]
guvenlik kapsam liste | ekle <target> [--seviye pasif|kesif] [--genel] [--not ..] | sil <target>
guvenlik cihaz liste | sil <name>
guvenlik cihaz ekle <name> --sinif bilgisayar|sunucu|telefon|modem|iot|diger (--yerel | --ip IP | --mac MAC | --alan DOMAIN)
                    [--servis URL]... [--not ..]
guvenlik yetki liste | geri-al <device> [--tur T] [--servis URL]
guvenlik yetki ver <device> --tur web-tarama|web-enjeksiyon|riskli [--servis URL] [--sure MINUTES]
guvenlik kod <dir>
guvenlik web <url> [--seviye pasif|kesif|aktif] [--parametre NAME]
guvenlik ag denetle [--cihaz NAME | --host IP] [--derin]
guvenlik ag kesfet [--cidr ..] | tara [--cihaz NAME | --host IP | --yerel] [--derin] | fark
guvenlik ev [--sifirla]
guvenlik usb
guvenlik katalog [query] [--kategori kesif|ag|web|kod|cihaz|rapor]
guvenlik oneri "<request>"
guvenlik operasyon baslat [--dizin D]... [--ag]
guvenlik yerel
guvenlik kosular | bulgular | goster <id> | isaretle <id> <durum> | rapor [--kosu ..] [--genel]
guvenlik duzelt <id> [--devret --ajan opencode|claude|agy]
guvenlik bellege [--esik yuksek] [--kuru]
guvenlik yeniden <run>
guvenlik denetim baslat <dir> [--profil hizli|standart|derin] [--yol P]... [--butce N]
guvenlik denetim durum | birimler | birim | birim-ekle | ata | istem | isle | karar | elestirmen | dogrula | rapor | sema
guvenlik kum [--denetim D --ajan A] [--hedef DIR] [--kopya] [--kanit REL]... [--ro DIR]... [--ortam NAME=VALUE]... -- <cmd>
```

Every command accepts `--json`. Exit codes: `0` ok, `1` error, `2` scope guard refusal,
approval missing or pending, repeat limit, or usage error.

## Data

`kapsam.json`, `cihazlar.json`, `yetkiler.json` (0600) and `ayar.json` under `~/.config/guvenlik/`; runs, state and
`genel-rapor.md` under `~/.local/share/guvenlik/`. `GUVENLIK_EV` moves both under one root (tests use it). Relative paths in findings are relative to the project root.

## Known limits

The approval guards against mistakes and misled agents, not against a hostile process: a program running as your user
could edit these files or call the tools directly. See the residual risks in `TASARIM.md`.

## Upgrading from 0.2

- `--onay` is gone; drop it from your commands. For active tests register the device with its service, then grant once.
- Old `aktif` scope entries no longer allow active tests; they still allow `pasif` and `kesif`.
- `ag tara` now scans registered devices only.
- Findings of 0.2 `ag tara` runs do not match new scans; close leftovers in the general report with `isaretle`.
- Do refresh the command and the skill with `python3 -m guvenlik kur --uzerine`: the 0.2 command could load Python files
  with matching names from the folder it was run in.

## Ethics

Use it only on systems you own or have written permission to test; the scope guard exists for that reason. Prove a
finding, do not exploit it: no data deletion or modification, no account takeover, no denial of service.

## Credits

The audit workflow, attack classes and domain packs are condensed Turkish adaptations of Cloudflare's
security-audit-skill (MIT). See `UCUNCU-TARAF.md`.
