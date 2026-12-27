# S08 Closeout Review Summary

For the subsequent review of `b1509a4` and the corrected local candidate see [S07 and S08 final review](../S08/final-s07-s08.md). The counts and prior review rounds below are historical.

Independent reviewer: real Codex CLI `gpt-6.3-astra` reasoning medium via `D:/Vibecoding/opencode/scripts/codex-review.mjs` (read-only).

## Module review

- Target: `b7ad592a1eec2b71132ac93145ead31eee78509e` vs base `f2cbe780b9db2822ab3a8cd0f95c8134da804f3a` (S08 range).
- Raw report: `.local/opencode/codex-report-b7ad592a1eec.md`.
- Verdict: ship — 0 critical, 0 high, 5 medium, 2 low.
- Findings and fixes in `1abc04d` / `960a69a` / `4f503c7`:
  1. Local/container acceptance now explicitly forces `SCOUT_LANGFUSE_ENABLED=false`, blanks base/project/secret and sets timeout `5.0` over any dotenv, with dotenv regression test.
  2. Langfuse `langfuse-project-id` now sends ASCII-validated `SCOUT_LANGFUSE_PROJECT_ID` (project ID per official OTLP docs); public key config removed; README transition note added.
  3. `--manual-review-out` validates before any run against artifact files, nested paths under artifacts, the output directory, ancestor directories and existing directories; CLI tests cover all cases.
  4. Unanswerable dataset validation checks all query terms and rejects 32-term truncation; boundary test added.
  5. Per-question costs stay unrounded until summary/live totals; sub-micro live cost test added.
  6. Non-string manual review verdicts return `manual_review_invalid` instead of TypeError.
  7. Atomic artifact/manual writes use unique temp files with Windows permission retry; concurrent writer test added.

## Final recheck

- `4f503c7` (base `31ac787`): final Codex verdict **ship** — 0 critical, 0 high, 0 medium, 0 low.
- Integrated closeout hardening (`9be75b9`, `71b0c10`): URL port validation + `InvalidURL` exporter handling; `apply-manual-review` rejects output equal to run/review file; Langfuse overall `asyncio.timeout` bounds slow streams; live answer budget/rows are preserved when a later context-budget skip fails the run. Follow-up integrated review of `721b904` found incomplete runs still reported `met|not_met` refusal targets, Langfuse 2xx `partialSuccess.rejectedSpans > 0` counted as success, and reused run ids allowed stale manual verdicts; fixed in `4931b16` (`incomplete` target status, `langfuse_partial_rejection`/`langfuse_invalid_response`, per-claim `claim_sha256`/`claim_hashes` binding) with regression tests. Final integrated review of `6f201ea` found Langfuse 2xx bodies `[]`/invalid field types still counted as completed; fixed in `b1586ef` with strict response/`partialSuccess` validation and regression tests. Final integrated review of `c4e0d64` found deeply nested Langfuse 2xx JSON raising uncaught `RecursionError` before artifacts were saved and `--manual-review-out` colliding with `--dataset`; fixed in `3b168e0` (`RecursionError` mapped to `langfuse_invalid_response`, artifact/`manual-review-out`/dataset path collision validation before run, regression tests including saved artifacts on deep JSON). Following integrated review of `a7d003a` found non-finite live budget/tariffs accepted (`1e999`) and manual review import trusting stored hashes instead of recomputing from edited claim text/citations; fixed in `230c9de` (`allow_inf_nan=False` + `config_invalid` before calls, canonical hash recomputation from imported content, tamper regression tests). Final integrated review of `d98dcf9` found U+2028/U+2029 inside claim text breaking manual JSONL import; fixed in `b518e15` by splitting review records on LF only with a round-trip separator regression test. Latest micro-fix verified by targeted tests (62 passed) plus ruff/format/mypy; full re-acceptance was not rerun per Egor's instruction.

## Final verification (closeout)

- 470 tests passed in 403.12 s; ruff check, ruff format --check (319 files), mypy (62 source files) exit 0.
- Local acceptance 21/21 (`reviews/S08/evidence/summary.json`, `s08-evaluation.json`, `evaluation-run.json`, `evaluation-report.md`, `traces.jsonl`): dataset 40/25/15/10/10, snapshot `sha256:d80581666b0553e51b7f84ad1e838db7ca2ac92dd7fbd19cc75d67f21901a77a`, vector R@5 0.9/MRR 0.947778, lexical 0.95/0.902778, hybrid 0.933333/0.941667, refusals 10/10 met, 77/77 citations valid, fabricated-final 0, live model `not_run`/`live_model_not_requested` with no `passed` key, 162 redacted trace events, Langfuse disabled; secret scan clean.
- Container acceptance 14/14 (`reviews/S08/evidence/container-acceptance.json`, includes `container_s08_evaluation`; consistency snapshot `sha256:df4b2c5472ddfffcbff87b6586092d13ba431cbc5b7eb788f13f9d74cd7bff3f`, vector 0.9/0.947778, lexical 0.933333/0.927778 and hybrid 0.933333/0.941667 due chunk UUID tie order).
- S08 engineering marked verified; learning remains pending.
