# S08 implementation review request

Repository: `D:\projwcts\OpenScout`; base S07 `f2cbe780b9db2822ab3a8cd0f95c8134da804f3a`; module S08 Evaluation and observability; binding contract `reviews/S08/plan.md` revision 4 (D-129–D-134), specification `Scout-Spec-v0.1.md` lines 70-92, 152-158, 216-218.

Scope of S08 diff:
- `src/scout/evaluation/` package: `eval_dataset.v1.json` fixed `s08-eval-v1` dataset (40 questions: 25 dev/15 held_out, 10 unanswerable, 10 multi-source), dataset validation/current spans/unbounded term isolation; hidden deterministic evaluation workspace `prepare`/audit and read-only snapshot verification; one READ ONLY REPEATABLE READ vector/lexical/hybrid retrieval metrics (`Recall@5`, `MRR`, raw counts/misses/config/latency/mix/coverage fail-closed); production-path reference answer validation/citations/refusals/costs and strict explicit live gate + run-wide budget/timeout/unknown usage; opt-in synthetic-only manual claim review export/import; redacted allowlisted traces + optional disabled-by-default Langfuse OTLP/HTTP export; strict CLI/artifacts/limits.
- Config/limits: `src/scout/config.py` Langfuse URL/key/SecretStr validation; `src/scout/limits.py` S08 caps; `.env.example`/`compose.yaml` optional env passthrough. No migration, HTTP API change, new dependency or production comments.
- Tests: `tests/s08_support.py`, `tests/test_s08_{dataset,metrics,workspace,runner,answers,traces,langfuse,cli}.py`.
- Acceptance: local 20→21 (`s08_evaluation`) and isolated container 13→14 (`container_s08_evaluation`), env scrub and sentinel scans.
- Docs/learning/evidence: README/REVIEW/docs/decisions/progress, Russian `learning/S08/{index,review}.md` (status pending), `reviews/S08/evidence/`.

Review performed by fresh-context DeepSeek subagent (read-only) because Codex CLI is temporarily unavailable; final Codex review of the full S08 range deferred. Findings in `reviews/S08/implementation-review.md`; resolution and recheck in `reviews/S08/implementation-recheck.md`.
