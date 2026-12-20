# Scout — Progress Journal

Engineering status and Egor's learning status are tracked separately. Only Egor marks learning understood.

## Module statuses

| Module | Engineering | Learning | Evidence (revision, reviews, learning packet) |
|---|---|---|---|
| S01 · Scaffold and demo corpus | verified | pending | Code revision `1c62ec0`; design `design-review-03.md` + `design-recheck-review.md`; implementation + recheck-01…06 (recheck-06 PASS in `reviews/S01/recheck-06-review.md`); local evidence `reviews/S01/evidence/` (117 tests, 12/12 local checks); container evidence `reviews/S01/evidence/container-acceptance.json` (8/8 checks on Docker Desktop Linux engine, Python 3.13 / PostgreSQL 17 images); packet `learning/S01/index.md`, review `learning/S01/review.md`. |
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
- 2026-12-20: design review attempt 1 blocked (old Codex CLI lacked `codex-code-mode-host.exe`); attempt 2 stuck on open stdin; attempt 3 with Codex CLI 0.179.0-alpha.5.1 and `-m gpt-6.3-astra` returned FAIL with 4 HIGH + 7 MEDIUM + 1 LOW S01 findings (`reviews/S01/design-review-03.md`).
- 2026-12-20: plan rev 2 + decisions D-003…D-017; design recheck FAIL (2 HIGH + 3 MEDIUM + 1 LOW, architecture approved, `reviews/S01/design-recheck-review.md`); findings resolved in plan rev 3, implementation started.
- 2026-12-20: Docker Desktop unavailable on this machine ("Virtualization support not detected"); local verification path: local PostgreSQL 18.6 cluster on 127.0.0.1:55432 + real single-process Uvicorn; Compose validated statically only.
- 2026-12-20: first implementation commit `6077fd4`; 82 tests and 11 local acceptance checks passed. Implementation review FAIL (3 HIGH + 4 MEDIUM + 1 LOW); fixes `4a5c13c` (D-019); recheck-01 FAIL (1 HIGH + 3 MEDIUM); fixes `d918b50` (D-020); recheck-02 FAIL (1 MEDIUM + 1 LOW); fixes `712170d` (D-021); recheck-03 FAIL (1 MEDIUM + 2 LOW); fixes `cd1a1a2` (D-022); recheck-04 FAIL (1 MEDIUM + 1 LOW); fixes `de1bf89` (D-023); recheck-05 FAIL (2 LOW); fixes `1c62ec0` (D-024); recheck-06 **PASS** (`reviews/S01/recheck-06-review.md`), no new findings.
- 2026-12-20: final evidence at `1c62ec0`: `uv run pytest` / JUnit — 117 passed; `ruff check .`, `ruff format --check .`, `mypy` — exit 0; local acceptance — exit 0, 12 checks, secret scan clean (`secrets_checked=2`, `leaks=[]`), temp acceptance DB dropped, local server lists only `scout` and `scout_test`; delayed pull measured with detection 177.8 ms, active span 31.5–2037.0 ms, pull completed 2046.8 ms, max active non-meta probe 12.1 ms. Docker probe timed out (`timed_out: true`); `compose_runtime` derived as `daemon_check_did_not_succeed_containers_not_started`; user observation stored separately.
- 2026-12-20: learning packet `learning/S01/index.md` and `learning/S01/review.md` prepared; engineering `verified`; learning remains `pending` until Egor completes walkthrough and the async I/O vs parallel exercise.
- 2026-12-20: Docker tail closed. After enabling the Windows hypervisor (WSL2/VirtualMachinePlatform), Docker Desktop 29.7.2 (Linux engine, Compose v5.5.0) started successfully. Container acceptance passed **8/8** checks on the pinned images (`python:3.13-slim-bookworm`, `pgvector/pgvector:1.0.0-pg17`): image build and `up -d --build`, migrate completing before API ready, container healthchecks, clean-start empty corpus, two container seed runs with identical golden digest (`inserted=45`, then `inserted=0, updated=0, unchanged=45`), offline demo fixture replay (45 versions, two verified citations), container delayed source with `SCOUT_DEMO_SOURCE_DELAY_MS=2000` (detection 39.968 ms, active span 31.384–2023.888 ms, pull completed 2024.365 ms, pull elapsed 2012.011 ms, max active non-meta probe 14.466 ms), persisted-volume restart keeping 45 versions without reseeding, live mode in container (`503 live_unavailable`, `409 demo_mode_required`, coherent `/meta`), and content-free container logs. Cleanup `docker compose down -v` removed containers and the demo volume. Evidence: `reviews/S01/evidence/container-acceptance.json`. No untested S01 runtime paths remain; next step is S02 (workspace/source/source_version migration from `demo_documents`, server-side isolation, duplicate dedup proof).
