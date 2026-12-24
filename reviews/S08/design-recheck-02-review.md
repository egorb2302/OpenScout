# S08 design contract recheck — round 3 (plan revision 3)

Reviewer: fresh-context DeepSeek subagent (read-only; Codex temporarily unavailable).
Scope: `reviews/S08/plan.md` revision 3 delta against round-2 advisories (`design-recheck-01-review.md`), spec lines 70-92, 152-158, 216-218, and relevant Scout code.
Verdict: **fix first** — 0 critical, 0 high, 2 medium, 1 low (plus risks/notes).

## Findings

- [medium] `reviews/S08/plan.md:43` — §3 still mandates the old unanswerable term-isolation check (`content_terms(question)` vs lowercased corpus tokens), directly contradicting D-129 line 28 (`query_term_details(question)` primary tokens vs unbounded `analyze_text(doc.content).expanded` vocabulary) and the validator (`src/scout/evaluation/dataset.py:240-245,271-275`); `content_terms` is word-token/32-capped without canonical prefixes, so the two rules are not equivalent. Replace §3 line 43 with the D-129 rule, keep `content_terms` diagnostic-only, and retain the `reference_draft(question, ())` abstention assertion.
- [medium] `reviews/S08/plan.md:29` — the "stable observed retrieval_config subset" only excludes per-query `counts` and `query_term_count`, but `src/scout/search.py:539-545` also emits per-query `lexical_config.query_terms_truncated` and `lexical_config.oversized_query_terms`; comparing configs across questions will false-fail on any query with >32 terms or an oversized token (allowed by `--dataset` schema). Define the observed config as an explicit stable allowlist or explicitly exclude both fields (and match the test).
- [low] `reviews/S08/plan.md:38` — §3's `EvaluationDataset` field list still omits `corpus_digest` added in D-129; add `corpus_digest` with strict `sha256:<64hex>` validation to the §3 model list.

## Risks / notes

- `reviews/S08/plan.md:30` — live-gate exit wording remains ambiguous for `--answer-model live` in demo mode: the "exit 0 ... (or `demo_mode` for live request in demo mode)" clause conflicts with "Live requested but blocked ... exit 2"; clarify which exit code/run_status applies before CLI tests.
- `reviews/S08/design-recheck-01-review.md` is referenced at `plan.md:3` but was absent under `reviews/S08/`; restored before acceptance packaging.

All round-2 advisories were otherwise addressed (unbounded token vocabulary, dataset `corpus_digest`, coverage all-skip/expected-source counts, live per-call deadline clamp + production `select_context`, per-question `claims_count`, artifact `basename`, prepare dedupe + embedding audit, snapshot `index_config_id`). Resolution applied in revision 4: §3/§4 text aligned with D-129/D-130, dataset §3 field list includes `corpus_digest`, and demo-mode live requests explicitly exit 2 with `run_status="incomplete"` and reason `demo_mode`.
