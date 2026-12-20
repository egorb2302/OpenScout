# Scout — Progress Journal

Engineering status and Egor's learning status are tracked separately. Only Egor marks learning understood.

## Module statuses

| Module | Engineering | Learning | Evidence (revision, reviews, learning packet) |
|---|---|---|---|
| S01 · Scaffold and demo corpus | review | pending | Implementation review pending; design: `reviews/S01/design-review-03.md`, `reviews/S01/design-recheck-review.md`; plan `reviews/S01/plan.md` rev 3; learning packet prepared after review fixes |
| S02 · Isolation and versions | planned | pending | — |
| S03 · Parsing and background processing | planned | pending | — |
| S04 · Chunking and vectors | planned | pending | — |
| S05 · Search and RAG | planned | pending | — |
| S06 · Hybrid search | planned | pending | — |
| S07 · Career matrix | planned | pending | — |
| S08 · Evaluation and observability | planned | pending | — |
| S09 · UI and personal trial | planned | pending | — |
| S10 · Delivery and case | planned | pending | — |

## S01 journal

- 2026-12-20: spec copy saved (`Scout-Spec-v0.1.md`, SHA-256 `B4D7CDE7…868DD`); project directory was empty and not a Git repository.
- 2026-12-20: design review attempt 1 blocked (Codex CLI 0.174.0-alpha.17 missing `codex-code-mode-host.exe`); attempt 2 stuck on open stdin; attempt 3 with Codex CLI 0.179.0-alpha.5.1 and `-m gpt-6.3-astra` returned FAIL with 4 HIGH + 7 MEDIUM + 1 LOW S01 findings (`reviews/S01/design-review-03.md`).
- 2026-12-20: plan revised to rev 2, decisions D-003…D-017 recorded; design recheck returned FAIL with 2 HIGH + 3 MEDIUM + 1 LOW, architecture approved (`reviews/S01/design-recheck-review.md`). Findings resolved in plan rev 3 and D-003…D-018; implementation started.
- 2026-12-20: Docker Desktop unavailable on this machine ("Virtualization support not detected"); local verification path chosen: local PostgreSQL 18.6 cluster on 127.0.0.1:55432 + real single-process Uvicorn. Compose files validated statically only.
- 2026-12-20: implementation complete for S01, 82 tests pass, local acceptance script passes 11 checks; evidence under `reviews/S01/evidence/`. Known untested item: Docker Compose container runtime/build/healthchecks/restart-with-volume.
- Pending: implementation review and fix recheck with `gpt-6.3-astra`; learning packet final links; Egor walkthrough and practice (async I/O vs parallel execution with delayed source) remain `pending` until Egor completes them.
