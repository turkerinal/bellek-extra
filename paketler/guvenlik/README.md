# guvenlik

Security scanning for your own applications and your home network: leaked secrets, vulnerable dependencies, code
weaknesses, web application misconfiguration, TLS, open ports and devices, and this machine's listening services.

It does not install a stack. The reasoning agent is your own CLI (OpenCode, Claude Code, agy); this package gives it
the tools, a **scope guard**, one shared finding format, expert playbooks and a bridge to `bellek`.

- **Light in context.** No MCP server (tool schemas would load into every session). One skill with a one-line
  description; detailed playbooks live in `rehber/` and are read only while that work is done. CLI output is a
  short summary; raw tool output stays in the run folder.
- **Full when asked.** Code (SAST, secrets, dependencies, IaC, SBOM), web (built-in header/cookie/CORS/TLS checks,
  testssl, nuclei, ZAP, nikto, sqlmap, gobuster), home network (device discovery, port/service scan, inventory
  diff, management-panel checks) and this machine (lynis, listening services, firewall state).
- **Scope first.** No request leaves for a target that is not in the scope list. Private networks (RFC1918,
  loopback, `.local`, single-label names) are accepted directly; a public host needs an explicit ownership
  declaration (`--genel`). Redirects are not followed out of scope; the resolver's reverse lookups run only when
  the resolver itself is in scope.
- **Levels.** `pasif` reads only, `kesif` scans ports/services with safe templates, `aktif` runs intrusive checks
  (sqlmap, nikto, directory brute force) and needs `--onay` on every run. Home devices: `kesif` at most.
- **No root.** The package never calls `sudo`; for missing tools it prints the official repository install
  command. Root-only scan types (nmap `-sS`/`-O`, `arp-scan`) are replaced by unprivileged equivalents.
- **Standard library only.** A missing external tool becomes "skipped: tool not found", never an error.
- **Source-first audit (0.2).** Scanners find known patterns; they miss broken authorization, business logic and
  trust-boundary bugs. `guvenlik denetim` runs an agent audit adapted from Cloudflare's
  [security-audit-skill](https://github.com/cloudflare/security-audit-skill): sub-agents read the code, every
  candidate is challenged by a fresh agent that did not find it, coverage is tracked in a ledger, and target code
  runs only inside a `bwrap` sandbox (`guvenlik kum`).

## Quick start

Install by following `AGENTS.md` (wrapper in `sablon/`, skill in `sablon/skill/`). Then:

```sh
guvenlik araclar --kur-komutu          # what is installed; official install command for the rest
guvenlik kapsam ekle 192.168.1.0/24 --seviye kesif
guvenlik kod ~/projeler/uygulama       # secrets, dependencies, code
guvenlik web http://127.0.0.1:3000/    # headers, cookies, CORS, TLS
guvenlik ag kesfet && guvenlik ag tara && guvenlik ag fark
guvenlik yerel
guvenlik bulgular --ciddiyet orta+
```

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
guvenlik araclar [--kur-komutu]
guvenlik kapsam liste|ekle|sil
guvenlik kod <dir> [--hizli]
guvenlik web <url> [--seviye pasif|kesif|aktif] [--onay] [--parametre NAME]
guvenlik ag kesfet [--cidr ..] | tara [--host ..] [--derin] | fark
guvenlik yerel
guvenlik kosular | bulgular | goster <id> | isaretle <id> <durum> | rapor
guvenlik duzelt <id> [--devret --ajan opencode|claude|agy]
guvenlik bellege [--esik yuksek] [--kuru]
guvenlik yeniden <run>
guvenlik denetim baslat <dir> [--profil hizli|standart|derin] [--yol P]... [--butce N]
guvenlik denetim durum | birimler | birim | birim-ekle | ata | istem | isle | karar | elestirmen | dogrula | rapor | sema
guvenlik kum [--denetim D --ajan A] [--hedef DIR] [--kopya] [--kanit REL]... [--ro DIR]... [--ortam NAME=VALUE]... -- <cmd>
```

Every command accepts `--json`. Exit codes: `0` ok, `1` error, `2` scope guard refusal / usage error.

## Data

`~/.config/guvenlik/kapsam.json` (0600), runs and state under `~/.local/share/guvenlik/`. `GUVENLIK_EV` moves both
under one root (tests use it). Relative paths in findings are relative to the project root.

## Ethics

Use it only on systems you own or have written permission to test; the scope guard exists for that reason. Prove a
finding, do not exploit it: no data deletion or modification, no account takeover, no denial of service.

## Credits

The audit workflow, attack classes and domain packs are condensed Turkish adaptations of Cloudflare's
security-audit-skill (MIT). See `UCUNCU-TARAF.md`.
