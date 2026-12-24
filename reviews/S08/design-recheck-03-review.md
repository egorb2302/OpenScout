# S08 design contract recheck — round 4 (plan revision 4)

Reviewer: fresh-context DeepSeek subagent (read-only; Codex temporarily unavailable).
Scope: `reviews/S08/plan.md` revision 4 delta against `reviews/S08/design-recheck-02-review.md` round-3 findings.

Verdict: **ship** — 0 critical, 0 high, 0 medium, 0 low.

## Confirmed resolutions

- §3 term-isolation text matches D-129: `query_term_details(question)` primary tokens vs unbounded `analyze_text(doc.content).expanded` vocabulary, `content_terms` diagnostic-only, and `reference_draft(question, ()) == insufficient_evidence` asserted.
- D-130 and §4 stable observed config explicitly exclude `counts`, `query_term_count`, `query_terms_truncated`, and `oversized_query_terms`.
- §3 `EvaluationDataset` includes strict `corpus_digest`.
- D-131 live-gate wording is unambiguous: blocked live requests (including `demo_mode` when `settings.mode != "live"`) exit 2 with `run_status="incomplete"` and zero calls; normal default/demo/none runs exit 0 with `live_model.reason="live_model_not_requested"`.
- `reviews/S08/design-recheck-01-review.md` is present.

No new contradictions introduced. Final Codex review of the whole S08 range remains deferred until Codex CLI is available.
