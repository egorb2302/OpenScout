# S08 design contract review — round 1

Reviewer: fresh-context DeepSeek subagent (read-only; Codex temporarily unavailable).
Scope: `reviews/S08/plan.md` revision 1, spec lines 70-92, 152-158, 216-218, existing Scout code.
Verdict: **fix first** — critical 2, high 8, medium 6, low 0.

## Findings

- [critical] `reviews/S08/plan.md:29` — D-130 evaluated `DEMO_WORKSPACE_ID` through `search_corpus`, but `search_corpus` -> `load_workspace_scope` -> `_require_personal_workspace` rejects the demo workspace with `403 demo_workspace_read_only` (`src/scout/search.py:176-183`, `src/scout/workspaces_service.py:202-208`), so evaluation cannot run. Fix: explicit read-only evaluation access path or dedicated evaluation workspace.
- [critical] `reviews/S08/plan.md:29` — `seed_database` inserts only workspace/content/source/version rows and no chunks/indexes; demo indexing is refused (`indexing.py:1301-1305`). Fix: deterministic pre-indexed evaluation workspace or explicit evaluation index preparation; fail closed if any referenced version is not current/indexed.
- [high] `reviews/S08/plan.md:30` — nonexistent `Settings.rag_model_timeout_seconds` (actual `answer_model_timeout_seconds`) and `live_model_configured` used as method instead of property (`config.py:40,109-111`). Fix: correct names and smoke test.
- [high] `reviews/S08/plan.md:30` — live-gate exit 2/incomplete wording made default demo runs exit 2. Fix: exit 2 only when live is explicitly requested and blocked; demo/none exit 0 completed with live `not_run`.
- [high] `reviews/S08/plan.md:29` — `space_mix_violations` counted only vector embedding-space differences and omitted workspace mixing from raw candidates. Fix: add `workspace_mix_violations` and foreign-workspace decoy test.
- [high] `reviews/S08/plan.md:30` — >=8/10 refusal target not credible with `ReferenceAnswerModel` matching any query term; held-out frozen. Fix: pilot on dev only, term-isolated/verified unanswerables, report actual target honestly.
- [high] `reviews/S08/plan.md:28` — reference spans could point to old note revision 1 which is never current/searchable. Fix: require current/latest revision and redefine refusal cases.
- [high] `reviews/S08/plan.md:31` — Langfuse OTLP auth/headers not pinned; verify official docs and loopback fixture.
- [high] `reviews/S08/plan.md:30` — manual claim support impossible with redacted artifacts and no DB history. Fix: explicit opt-in synthetic-only local manual-review export/import; rename automatic metric.
- [high] `reviews/S08/plan.md:30` — live evaluation lacks run-wide call/time/cost limits. Fix: global live budget preflight/accounting with loopback tests.
- [medium] `reviews/S08/plan.md:28` — arbitrary dataset/corpus revisions accepted and no DB snapshot check of reference versions. Fix: require `CORPUS_REVISION == s01-v1`, validate every reference version/content hash in snapshot.
- [medium] `reviews/S08/plan.md:29` — snapshot proof incomplete: per-query observed corpus revision/vector space/config not required to match digest/each other. Fix: record/validate observed fields and fail on mismatch/incompatible skip.
- [medium] `reviews/S08/plan.md:30` — repair/fabrication counting definitions inconsistent. Fix: exact per-call/per-citation counting, repair only validation failures, test mixed/repair cases.
- [medium] `reviews/S08/plan.md:31` — OTLP JSON envelope and bounds underspecified. Fix: complete resource/scope/spans/typed attributes/int64 timestamps, response cap/timeout, key char validation.
- [medium] `reviews/S08/plan.md:32` — artifact top-level fields inconsistent (`errors` missing), `--limit <5` undefined, absolute dataset path leak. Fix: strict artifact schema, limit 5..10, record basename+sha only.
- [medium] `reviews/S08/plan.md:31` — privacy tests only traces; need cross-artifact sentinel scan and env isolation.
- [medium] `reviews/S08/plan.md:33` — configured live path untested; add loopback success/repair/timeout/budget/unknown-cost tests and no `passed` field.

## Risks / missing evidence

- Dataset `eval_dataset.v1.json` does not exist yet; counts and reference spans are plan-only.
- No pilot evidence yet for Recall@5 >=0.8, >=8/10 refusals or fabricated-citation 0 on the synthetic corpus; held-out is frozen, so failures require a new dataset revision rather than tuning.
- Langfuse OTLP headers/endpoint and reference abstention assumptions require fixture tests and doc pinning.

## Resolution

Revision 2 of `reviews/S08/plan.md` addresses all 16 findings: dedicated hidden pre-indexed evaluation workspace with explicit `prepare` and current-version validation; workspace/vector space mix counters; term-isolated deterministic refusals with dev-only pilot; corrected Settings names and live gate/budget; opt-in manual review export/import; verified Langfuse OTLP docs and complete envelope/headers; strict artifact/limits/privacy/test matrices. Recheck pending.
