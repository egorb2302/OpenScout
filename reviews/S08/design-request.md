# Review request — S08 design contract (revision 2)

Project / module / specification: Scout / S08 Evaluation and observability / `Scout-Spec-v0.1.md` revision 0.1 (SHA-256 `B4D7CDE709A45BDE9EC466CF3B1A62070FAB692F3B3FACBAE866775406C868DD`), especially lines 84-92, 152-158, 216-218.

Review type: independent design-contract recheck after round 1 fix-first (2 critical, 8 high, 6 medium; `reviews/S08/design-review.md`). Reviewer: fresh-context DeepSeek subagent while Codex CLI is temporarily unavailable.

Repository / branch / base: `D:\projwcts\OpenScout`, branch `main`, base S07 pushed at `f2cbe780b9db2822ab3a8cd0f95c8134da804f3a` (403 tests, local acceptance 20/20, container 13/13). Current S08 work is design-only: `reviews/S08/plan.md` revision 2.

Binding contract summary:
- D-129 fixed 40-question synthetic `s01-v1` dataset (25 dev / 15 held_out, 10 unanswerable term-isolated, 10 multi-source, exact current-version reference spans, frozen held-out).
- D-130 dedicated hidden pre-indexed evaluation workspace (`EVALUATION_OWNER_ID`, `EVALUATION_WORKSPACE_ID`, deterministic source/version IDs), explicit `prepare` command, `run` read-only fail-closed snapshot validation, vector/lexical/hybrid retrieval metrics Recall@5/MRR with raw counts/misses/config/latency/space+workspace mixing.
- D-131 demo reference answer evaluation via production `select_context`/`ReferenceAnswerModel`/`validate_answer_draft`/repair, citation validity/overlap, deterministic refusals target, live-model gate without `passed` key, run-wide live call/time/cost budget, opt-in manual review export/import.
- D-132 redacted allowlisted local traces + optional Langfuse OTLP/HTTP export (Bearer secret, `langfuse-project-id`, `x-langfuse-ingestion-version: 4`, `/api/public/otel/v1/traces`, verified Context7 docs).
- D-133 CLI prepare/validate-dataset/run/apply-manual-review, strict artifact schema/limits/exit codes/atomic writes, no migration/API/new dependency.
- D-134 tests, local acceptance 20->21, container 13->14, evidence, README/REVIEW/decisions/progress, Russian learning packet.

Review focus:
1. Are all round-1 findings F1-F16 resolved without new contradictions?
2. Are hidden evaluation workspace preparation/publish/indexing and read-only run checks feasible against current models/indexing/search/rag APIs?
3. Are dataset/refusal rules, metrics, snapshot/workspace-mixing, live budget, citations/manual review, Langfuse OTLP, artifacts/limits/tests sufficient and safe?
4. Name any blocker/advisory with concrete fix; read-only; no file edits/heavy tests/network/secrets.
Output: `[critical|high|medium|low] reviews/S08/plan.md:line — problem — concrete fix`, risks/missing evidence, final `Verdict: ship` or `Verdict: fix first` with counts.
