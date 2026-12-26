# S08 Closeout Review Summary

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

## Final verification (closeout)

- 466 tests passed in 298.43 s; ruff check, ruff format --check (319 files), mypy (62 source files) exit 0.
- Local acceptance 21/21 (`reviews/S08/evidence/summary.json`, `s08-evaluation.json`, `evaluation-run.json`, `evaluation-report.md`, `traces.jsonl`): dataset 40/25/15/10/10, snapshot `sha256:733a67153b9ce3934b1139067771ac0088cf743fa9fa38717ac7623ca526e8a2`, vector R@5 0.9/MRR 0.947778, lexical 0.983333/0.905556, hybrid 0.933333/0.941667, refusals 10/10 met, 77/77 citations valid, fabricated-final 0, live model `not_run`/`live_model_not_requested` with no `passed` key, 162 redacted trace events, Langfuse disabled; secret scan clean.
- Container acceptance 14/14 (`reviews/S08/evidence/container-acceptance.json`, includes `container_s08_evaluation`; consistency snapshot `sha256:94e8e5970e785f4b10ffdf7f1c6774044763f7e56b6c863e4b5bca5c29f73e4f`, lexical R@5 0.95 due chunk UUID tie order).
- S08 engineering marked verified; learning remains pending.
