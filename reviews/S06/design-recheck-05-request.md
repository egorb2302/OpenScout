Review request for Codex — design recheck 05

Project / module / specification revision: Scout / S06 (Hybrid search) / specification 0.1 (`Scout-Spec-v0.1.md`, SHA-256 `B4D7CDE709A45BDE9EC466CF3B1A62070FAB692F3B3FACBAE866775406C868DD`).

Review type: design contract recheck of revision 6 after revision 5 review `reviews/S06/design-recheck-04-review.md` (fix-first 0C/2H/2M/0L, R5-F1–R5-F4). Previous rounds: F1–F14, R2-F1–R2-F8, R3-F1–R3-F7, R4-F1–R4-F3.

Repository/base: `D:\projwcts\OpenScout`, `main`, base `bf4a6fc`; design-only files `reviews/S06/`; no S06 code/migration/tests yet.

Revision 6 changes (`reviews/S06/plan.md` §6):
- R5-F1 HIGH: v2 start-boundary snapping moves forward to protected span end when span is wholly covered by previous chunk (overlap only decreases, never exceeds overlap_tokens); test max_tokens=450/overlap=60 C# tokens 389–390 with real validate_chunk_slice.
- R5-F2 HIGH: new internal `chunks.lexical_spans JSONB` source-version-aware stored spans are single authoritative source; `lexical_text` derived from them; Passage carries spans to reranker/reference; no re-tokenization of chunk quote/heading; legacy vector candidate partial C fragment has no span -> zero tech coverage and reference cannot cite false wc/C#; tests cover vector candidate + reranker + reference after migration.
- R5-F3 MEDIUM: explicitly any legacy protected token not wholly covered by any chunk (including 850-token default-overlap case with C# at 449–450) is absent from spans and requires v2 reindex; runbook/docs + test scenario.
- R5-F4 MEDIUM: downgrade refuses active v2 ingestion_jobs/index_generations in addition to non-default policy rows, leaves schema intact; runbook drains/completes/cancels active v2 work before downgrade; tests refusal and clean downgrade after completion.

Please recheck revision 6 adversarially for closure of all prior findings and any remaining blockers/contradictions; return findings ordered by severity with section fixes and `Verdict: ship` or `Verdict: fix first` with counts. Read-only; no edits, no external providers.
