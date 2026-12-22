Review request for Codex — design recheck

Project / module / specification revision: Scout / S06 (Hybrid search) / specification 0.1 (`Scout-Spec-v0.1.md`, SHA-256 `B4D7CDE709A45BDE9EC466CF3B1A62070FAB692F3B3FACBAE866775406C868DD`).

Review type: design contract recheck of revision 2 after revision 1 review `reviews/S06/design-review.md` (fix first: 0 critical, 2 high, 10 medium, 2 low; F1–F14).

Repository, branch, base:
- `D:\projwcts\OpenScout`, `main`, base `bf4a6fc` (S05 verified/pushed). Design-only files: `reviews/S06/plan.md` revision 2, `reviews/S06/design-request.md`, `reviews/S06/design-review.md`, this request. No S06 code/migration/tests yet.
- Plan revision 2 resolves every F1–F14 as summarized in `reviews/S06/plan.md` §3:
  - F1 HIGH: per-chunk `lexical_text` built by a versioned Python tokenizer (`src/scout/lexical.py`, `scout-lexical-v1`) with protected canonical tokens for C#/C++/C/.NET/ASP.NET/F#/net and generic punctuation/underscore hashing + components; GIN index over `to_tsvector('simple'::regconfig, lexical_text)`; migration backfill; same tokenizer in reranker and reference model with negative cross-match tests.
  - F2 HIGH: explicit base pool 20 per list → RRF union → fused cap 10 before optional reranker → RAG context ≤5; no rank 11–20 promotion; compare limit 1..10; vector/lexical compatibility retained.
  - F3 MEDIUM: 256 UTF-8 byte per-token cap; oversized terms skipped with diagnostics count, mixed/only oversized tests; no >2 KiB lexemes.
  - F4 MEDIUM: no SQL regex/locale normalization; UTF8 DB check in migration; Python canonical token parity tests RU/EN/underscore/emoji; rebuild runbook and lexical revision in retrieval_config.
  - F5 MEDIUM: scope-first `eligible_slices` CTE joined to chunks + FTS predicate; workspace/slice btree plus GIN; `EXPLAIN (ANALYZE, BUFFERS)` evidence on historical corpus.
  - F6 MEDIUM: migration/deployment/downgrade runbook requiring stopped API/all workers, downgrade refusal for non-default policies, tests for legacy queued vector/none rows.
  - F7 MEDIUM: `initial_retrieval_config` stored at run creation and coherent policy fallback for legacy empty config; queued/replay/failed-before-retrieval tests.
  - F8 MEDIUM: authorization-drop path copies immutable fusion/lexical/reranker config and updates only selection fields; test deletion between retrieval/dispatch.
  - F9 MEDIUM: empty terms force 0.0 score/pre-rank order; phrase match on canonical token sequences (net ≠ internet, C# ≠ C++); zero-term test.
  - F10 MEDIUM: per-strategy `pool_count/candidate_count/returned_count` and compare aggregate semantics; null uncomputed signals.
  - F11 MEDIUM: >20-document distractor corpus, target top-5 vector check, actual morphological/synonym miss results recorded.
  - F12 MEDIUM: API diagnostics (`query_terms` only owner `/search`/compare) vs persisted/evidence numeric diagnostics (no terms); single top-level `reranking` key vs candidate `reranker`.
  - F13 LOW: corrected RRF `0.03252247488101534` and rerank all-1 `1.0`; golden test with approx assertions.
  - F14 LOW: compare embedding failure atomic static 422, no partial/substitution; empty corpus 200 empty.

Please recheck `reviews/S06/plan.md` revision 2 adversarially: verify F1–F14 are actually resolved, look for new contradictions/blockers (especially PostgreSQL FTS/index, tokenizer/reference/reranker semantics, migration/worker compatibility, API shapes/counts, compare no-substitution, test/evidence coverage), and return findings ordered by severity with concrete line/section fixes and a `Verdict: ship` or `Verdict: fix first` with counts. Read-only; do not edit or run external providers. No S06 implementation exists yet; S05 results are baseline from repository, not rerun in this review.
