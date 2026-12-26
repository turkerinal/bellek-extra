# tarayici

Browser driver for `bellek web` and scheduled web tasks. Optional; Linux only.

- Opens pages through the installed `agent-browser` in a separate Firefox or Chromium profile, never your own.
- The browser runs in its own network namespace. Its only way out is a local filter that allows the sites you listed (or, if you listed none, every public site except finance sites);
  system sockets (name lookup, desktop bus) are hidden from it.
- Keeps the sessions you open yourself in `~/.local/share/bellek/tarayici/`, readable only by your user.
- Decides what a button does from the page, not from what the model says. Unknown buttons count as irreversible, and so
  do fields and choice boxes that submit their form by themselves.
- Optional read-only live frame stream (max 5 fps) for `bellek web izle`: opens only while watched and only when the
  network cage is active; stops within 5 seconds after the last viewer leaves.

The task loop, permissions and approvals stay in the bellek engine. The engine never runs this folder: after your approval it
copies the driver into the vault's protected area, checks it on every start, and asks again before using a newer version.

Install: `./bellek extra kur tarayici`, then `./bellek web surucu ac`. How to use it: bellek's `docs/automation.md`.

Limits: an allowed site can still mislead the model; button detection is rule-based; the lists of banks and public domain
suffixes are incomplete; sites that open their own confirmation box cannot be completed; not tested with real accounts.
