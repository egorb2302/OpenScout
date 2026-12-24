# S08 design contract recheck — round 2 (plan revision 2)

Reviewer: fresh-context DeepSeek subagent (read-only; Codex temporarily unavailable).
Scope: `reviews/S08/plan.md` revision 2 against spec lines 70-92, 152-158, 216-218, round-1 findings (`design-review.md`) and existing Scout code.
Verdict: **ship** — 0 critical, 0 high, 5 medium advisories, 3 low advisories.

## Confirmation

Prior round-1 findings F1-F16 are addressed in revision 2:

- F1/F2: dedicated eval workspace + `prepare`/`publish_generation_rows` (`plan.md:29,48-51`; code confirms `_require_personal_workspace` passes for non-demo custom workspace and `publish_generation_rows` exists).
- F3/F4/F10: corrected Settings names/properties, demo exit 0 path, run-wide live caps (`plan.md:30`; `config.py:40,109-127`).
- F5/F7/F11/F12: workspace-mix counter, latest-version span validation, fixed corpus revision, observed snapshot fields (`plan.md:28-29,42,51,63`).
- F6: term-isolated refusals + dev-only pilot + held-out freeze (`plan.md:28,43`).
- F8: pinned Langfuse OTLP endpoint/auth/envelope (`plan.md:31`; confirmed against current Langfuse docs).
- F9: opt-in manual-review export/import (`plan.md:30,69`).
- F13/F14: exact per-call/per-citation counting, repair rules, artifact schema/limits/exit codes (`plan.md:30,32`).
- F15/F16: cross-artifact privacy/env-isolation tests (`plan.md:33,70,75-79`).

## Advisories

- [medium] `reviews/S08/plan.md:43` — term isolation via `content_terms` alone does not guarantee `ReferenceAnswerModel` abstention: `content_terms` uses raw lowercased `WORD_RE` tokens and caps at 32, while `query_term_details`/`analyze_text` use canonical `w…`/generic `p…` tokens and match `span.expanded` components. Build the document vocabulary unbounded from `analyze_text(...).expanded` tokens and validate `query_term_details(question)` primary tokens have zero overlap (or additionally assert `reference_draft(question, ())` returns `insufficient_evidence`); use `content_terms` only as diagnostic.
- [medium] `reviews/S08/plan.md:42` — exact corpus digest binding has no storage location: `EvaluationDataset` schema keys with `extra="forbid"` are only `schema_revision`, `dataset_revision`, `corpus_revision`, `questions`, yet the validator compares against a manifest expected digest. Add a `corpus_digest` field to the dataset schema (and record it) or pin an explicit module constant.
- [medium] `reviews/S08/plan.md:30` — `apply-manual-review` must validate `claim_index` and report `total_claims`, but default artifact schema has no per-question claim count/allowlist. Add redacted per-question `claims_count` to the run artifact, validate `(question_id, claim_index)` against it, derive `total_claims`/`reviewed_claims`/status, and keep claim text out of default artifacts.
- [medium] `reviews/S08/plan.md:29` — coverage fail-closed check enumerates only six `skipped` keys, while `empty_skipped()` also has `unsupported_model`, `oversized_passage`, `authorization_dropped` and `select_context` adds `context_budget`. Require every `coverage.skipped` value to be zero (reject unknown skip keys) and assert expected source/chunk/embedding counts (`allowed_sources == searchable_sources == matched_sources == expected current sources`), including answer-phase `oversized_passage`/`context_budget`.
- [medium] `reviews/S08/plan.md:30` — 300 s run-wide duration cap not fully enforceable as written: `LiveChatCompletionsModel` receives `answer_model_timeout_seconds` (up to 120 s), and only before/after-call checks are specified. Clamp each call with `asyncio.timeout(min(answer_model_timeout_seconds, remaining_run_seconds))`, fail `live_time_limit_exceeded`/`model_timeout` before dispatch when remaining time <= 0, and route live candidates through `select_context` with remaining cost and fail closed on `selection_error`/empty selection.
- [low] `reviews/S08/plan.md:32` — `evaluation-run.json` `dataset` schema lists `{dataset_revision, schema_revision, sha256, corpus_revision, corpus_digest, counts, split_counts}` but the `--dataset` rule says record `{basename, sha256}`; no `basename` field or named location. Add `basename` to `dataset` and test absolute paths never appear.
- [low] `reviews/S08/plan.md:29` — prepare idempotence audit lists content/source/version/generation/chunk/lexical state but not embedding rows/dimensions; corpus also has duplicate content (`vacancy-control-a` and `vacancy-control-a-copy`), so inserting contents per document would violate the `(workspace_id, content_hash)` key. Dedupe contents by `content_hash` like `seed.py:85-99` and audit embedding count/dimension/model/metric matching each active ready generation (`chunks == embeddings == generation counts`), failing `evaluation_workspace_inconsistent` on mismatch.
- [low] `reviews/S08/plan.md:29` — observed `retrieval_config` includes per-query `counts` and `lexical_config.query_term_count`, so literal equality against a fixed expected config would fail every query; also `SearchResult.retrieval_config` has no `index_config_id` even though the raw-record field list mentions config id. Define the stable config subset to compare (excluding per-query counts/query term counts) and record/verify `index_config_id` from the snapshot/candidates.

Verdict: ship — 0 critical, 0 high, 5 medium advisories, 3 low advisories.
