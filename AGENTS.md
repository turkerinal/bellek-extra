# bellek-extra — instructions for an LLM

This repository holds optional extra packages for the **bellek** memory engine. Only
`bellek-servis` is installed automatically, by bellek itself on Linux; nothing else here runs on its own.

- `bellek-servis` is pinned in the engine (`bellek/servis_paketi.py`: version, commit, digest). Any change to that folder
  needs a new version here and a new pin in an engine release; until then users keep the pinned version.
- To install package `X`, read `paketler/X/AGENTS.md` and follow it **only when the user asked for it**. That request
  is the approval: say what you are doing, but do not ask "shall I install it?" again. Never install a package on your own.
- Still ask at steps that need their own decision: root commands, entering a token, opening remote approval or wider
  permissions, overwriting the user's files, and anything the package's own rules say to ask. The extension permission
  dialog is answered by the user.
- The machine-readable index is `katalog.json`. Each entry has the package folder, version, summaries, trigger
  phrases, requirements and the install file name (`AGENTS.md`).
- When changing anything (a package, `katalog.json`, this file), run the tests:
  `python3 -m unittest discover -s tests -q`, and `node --test` inside every changed package folder.
- Never add personal data: no real names, accounts, e-mail addresses (except `@users.noreply.github.com`),
  absolute home paths or API keys. This repository is public.
- Before a release run the engine's `scripts/yayin_gizlilik.py --depo . --ref <commit>`; it must exit 0. A denylist match that is not
  personal (a public package or provider name, a code identifier) gets its own record in `.gizlilik-incelenen.json`: read the line first,
  then write why it is not personal. When you change a recorded line, review it again. Personal matches are removed, never recorded.
- Keep packages self-contained and dependency-free where possible; do not add build steps.
