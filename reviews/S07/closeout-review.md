# S07 Closeout Review Summary

For the subsequent review of `b1509a4` and the corrected local candidate see [S07 and S08 final review](../S08/final-s07-s08.md). The counts and prior review rounds below are historical.

Independent reviewer: real Codex CLI `gpt-6.3-astra` reasoning medium via `D:/Vibecoding/opencode/scripts/codex-review.mjs` (read-only).

## Module review

- Target: `f2cbe780b9db2822ab3a8cd0f95c8134da804f3a` vs base `7539354b4b9c5455ba85339d9c97e001c55ca804` (full S07 range).
- Raw report: `.local/opencode/codex-report-f2cbe780b9db.md`.
- Verdict: fix first — 0 critical, 1 high, 5 medium.
- Findings fixed in `1fbf080` onward:
  1. The export kept private meeting links outside the known-domain list (e.g. `https://meet.jit.si/PrivateInterviewRoom`).
  2. `An` inside `Android Developer` truncated the extracted role.
  3. A local line `Python is not strictly required` under `Required` counted as required.
  4. The local override on `RAG optional` suppressed the independent `Python required` part of `Python required; RAG optional`.
  5. The nominal phrase `Design of RAG systems` confirmed profile practice.
  6. Migration 0012 was added for the override-shape CHECK (reject NULL applied/effective fields under SQL UNKNOWN semantics) and to repair legacy snapshots during upgrade.

## Fix-range rechecks

Each fix batch was verified by a fresh Codex run through `codex-review.mjs`; all confirmed edge cases were fixed with regression tests. Key rounds:

- `1fbf080` + recheck `8dc1727` / `7299c60`: mailto parameters, schemeless `meet.jit.si` links, tech-slash false positives, segment offsets relative to `content_start`, legacy/lost override-shape repair.
- `a6a359d` / `df0de94` / `31ac787` / `b79d4c5` / `b1a787e` / `ae969e1` / `1b25a7e` / `2da1439` / `b7fb1a6` / `1858069`: linear contact normalization, composite phones split by links, parenthesized/bracketed tech chains (`Node.js/(Python)`, `[Node.js/Python]`), date/version vs phone distinctions, private `ml.net` links, tech chains with `C#`/`REST`/`SQL`.
- Final module recheck of `969a8dc`: `ship` — 0 critical, 0 high, 0 medium, 1 low (test strengthened to assert both repeated dates remain); low addressed in `9400890`.
- Integrated closeout hardening (`f35da68`, `cfbda9f`): added schemeless IPv4/IPv6/IDN and `#`-fragment links, tech-list separators `,`/`;` and pairs `Node.js/Express.js`/`ASP.NET/Core`; regression tests for export redaction and skill extraction. Follow-up integrated review of `721b904` found Unicode IDN schemeless links (`meet.рф/RoomTest`) still leaked; fixed in `4931b16` with regex/parser support and export regression test. Final integrated review of `6f201ea` found trailing-dot DNS and combining-mark IDN links (`meet.example.org.`, `call.example.भारत`) still leaked; fixed in `b1586ef` with host validation and regression tests. Final integrated review of `c4e0d64` found quoted/bold-wrapped links (`«meet.example.org/...»`, `**meet.example.org/...**`) still leaked; fixed in `3b168e0` by requiring host labels to start at word characters (excluding leading punctuation), with export regression tests. Following integrated review of `a7d003a` found `Link=meet.example.org/private-room` and `Join—meet.example.org/private-room` leaking; fixed in `230c9de` by trimming each matched candidate to the valid DNS suffix start before redaction, with both export regression cases. Final integrated review of `d98dcf9` found `_`/`__`-prefixed links leaking and quadratic suffix scanning; fixed in `b518e15` with underscore-boundary regex support and one-pass label validation, plus a 30k-char linear-time test (~0.017 s). Latest micro-fix verified by targeted S07/S08 tests (62 passed) plus ruff/format/mypy; full re-acceptance was not rerun per Egor's instruction.

## Final verification (closeout)

- 470 tests passed in 403.12 s; ruff check, ruff format --check (319 files), mypy (62 source files) exit 0.
- Local acceptance 21/21 (`reviews/S07/evidence/summary.json`, `s07-career-matrix.json`; control report N=3, Python 2/3, RAG required 1/3 preferred 1/3 profile `not_confirmed`; report2 N=2 RAG 0/2; report3 RAG required 1).
- Container acceptance 14/14 (`reviews/S07/evidence/container-acceptance.json`, includes `container_s07_career_matrix`).
- Secret scans clean; S07 engineering marked verified, learning remains pending.
