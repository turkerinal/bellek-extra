# Üçüncü taraf bildirimleri / Third-party notices

## Cloudflare security-audit-skill

`rehber/denetim.md`, `rehber/denetim-istem.md`, `rehber/saldiri-siniflari.md`, `rehber/alan/*.md` and the audit
workflow in `guvenlik/denetim.py` (coverage ledger, verdicts, independent validation, critic passes) are condensed
Turkish adaptations of <https://github.com/cloudflare/security-audit-skill>. The text was rewritten and shortened;
it is not a verbatim copy. The original is distributed under the following license:

```text
MIT License

Copyright (c) 2025-2026 Cloudflare, Inc.

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

## hackingtool (fikir) / idea

`guvenlik/katalog.py` (technique catalog, deterministic intent matching, refusing out-of-scope requests before any
network call) was inspired by <https://github.com/Z4nzu/hackingtool>. No code was copied; the matching is a plain
keyword/stem matcher over a package-specific catalog. Upstream is MIT licensed:

```text
MIT License — Copyright (c) Z4nzu/hackingtool contributors
Permission is hereby granted, free of charge, to any person obtaining a copy of this software and associated
documentation files (the "Software"), to deal in the Software without restriction.
```

## Decepticon (fikir) / idea

`guvenlik/operasyon.py` (engagement plan file, one operation gathering several targets, layer-by-layer report and
inferred access chain) was inspired by <https://github.com/BitterSecurity/Decepticon>. No code was copied; only the
workflow idea was adapted to this package's scope guard. Upstream is Apache-2.0 licensed.

## ARTEX ve PentAGI (fikir) / idea

`guvenlik/kural.py`, `guvenlik/veri_cerceve.py`, `guvenlik/deney.py`, `guvenlik/yeniden_test.py`,
`guvenlik/gurultu.py`, the evidence roles/package in `kanit.py` and the `poe`/verification fields in `bulgu.py`
were inspired by <https://github.com/Baarai/ARTEX> and <https://github.com/vxcontrol/pentagi>. No code was copied;
the mechanisms were rewritten in Turkish for this package's stdlib-only, scope-guarded CLI (see
`guvenlik-arastirma/rapor-artex.md` and `rapor-pentagi.md` outside the package). ARTEX is AGPL-3.0; PentAGI is
MIT licensed with its own third-party notices.
