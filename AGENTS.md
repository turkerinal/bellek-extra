# bellek-extra — instructions for an LLM

This repository holds optional extra packages for the **bellek** memory engine. Only
`bellek-servis` is installed automatically, by bellek itself on Linux; nothing else here runs on its own.

- `bellek-servis` is pinned in the engine (`bellek/servis_paketi.py`: version, commit, digest). Any change to that folder
  needs a new version here and a new pin in an engine release; until then users keep the pinned version.
- To install package `X`, read `paketler/X/AGENTS.md` and follow it **only with the user's consent**. The user
  must approve the install (and the extension permission dialog) before anything is executed.
- The machine-readable index is `katalog.json`. Each entry has the package folder, version, summaries, trigger
  phrases, requirements and the install file name (`AGENTS.md`).
- When changing anything (a package, `katalog.json`, this file), run the tests:
  `python3 -m unittest discover -s tests -q`, and `node --test` inside every changed package folder.
- Never add personal data: no real names, accounts, e-mail addresses (except `@users.noreply.github.com`),
  absolute home paths or API keys. This repository is public.
- Keep packages self-contained and dependency-free where possible; do not add build steps.
