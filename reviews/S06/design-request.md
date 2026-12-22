Review request for Codex

Project / module / specification revision: Scout / S06 (Hybrid search) / specification 0.1 (`Scout-Spec-v0.1.md`, SHA-256 `B4D7CDE709A45BDE9EC466CF3B1A62070FAB692F3B3FACBAE866775406C868DD`)

Review type: design contract (adversarial review before implementation)

Goal and user-visible behavior:
Scout is a personal research workspace over a bounded source corpus. S01–S05 are implemented, reviewed and pushed on `main` at `bf4a6fc` (313 tests, local acceptance 18/18, isolated container 11/11). S05 provides owner/workspace-scoped exact pgvector cosine search over active ready generations, passage context, async question runs with strict citation validation, offline reference model, loopback-tested live OpenAI-compatible provider seam, and source-delete loss scrubbing. S06 must add PostgreSQL full-text/lexical search, Reciprocal Rank Fusion (RRF) of vector + lexical lists, optional reranker, and diagnostic candidate output; acceptance requires `.NET` queries and a paraphrase query, plus comparison of three strategies (vector, lexical, hybrid) on the same questions without substituting results. Practice for Egor: compute RRF manually for two ranked lists and investigate a search error.

Repository, branch, base..head, uncommitted changes:
- Repository `D:\projwcts\OpenScout`, branch `main`, base `bf4a6fc` (S05 verified/pushed). Current S06 work is design-only: `reviews/S06/plan.md` (revision 1), `reviews/S06/design-request.md`; no S06 code/migration/tests yet.
- Specification copy SHA-256 `B4D7CDE709A45BDE9EC466CF3B1A62070FAB692F3B3FACBAE866775406C868DD`.

In-scope planned paths and interfaces (full detail in `reviews/S06/plan.md`):
- Migration/models: `alembic/versions/0007_s06_hybrid_search.py` creates expression GIN index `ix_chunks_fts_simple` on `chunks` over `to_tsvector('simple'::regconfig, regexp_replace(coalesce(heading,'') || ' ' || normalized_text, '[^[:alnum:]_]+', ' ', 'g'))`, adds `question_runs.retrieval_strategy` (default `vector`, check vector/lexical/hybrid) and `question_runs.reranker` (default `none`, check none/local-coverage-v1); downgrade refuses if any row has non-default policy, otherwise drops columns/index; HEAD `0007`. No new tables/extensions/services; existing S05 triggers/FKs unchanged; demo digest preserved.
- Shared lexical terms: new `src/scout/lexical.py` for existing stopword/word-token/term extraction shared by `rag.py` and search; `rag.content_terms`/`QUESTION_STOPWORDS` semantics unchanged.
- Retrieval/fusion/reranker/diagnostics: `src/scout/search.py` + new `src/scout/hybrid.py`: lexical SQL using GIN expression and OR-of-bound query terms `to_tsquery` + normalized `ts_rank_cd(...,32)`; vector exact SQL unchanged; RRF `sum(weight/(60+rank))` union/order/tie-break; optional deterministic local-coverage reranker; per-candidate and top-level diagnostics; `search_corpus` supports `strategy`/`reranker` and a single-snapshot three-strategy comparison path.
- API/worker: extend `POST /spaces/{id}/search` (`strategy` hybrid default, `reranker` none default) and `POST /spaces/{id}/questions` (same snapshot fields); add `POST /spaces/{id}/search/compare` returning vector/lexical/hybrid independently with diagnostics on one corpus revision; `src/scout/api/schemas.py`, `search_routes.py`; `rag.py`/`rag_worker.py` load and persist stored strategy/reranker in `question_runs` and pass them to retrieval; `retrieval_config`/`candidate_ids` store diagnostics; S05 context/citation/repair/retention logic unchanged.
- Tests/evidence/docs/learning: `tests/s06_support.py`, `test_s06_lexical.py`, `test_s06_hybrid.py`, `test_s06_api.py`, `test_s06_worker.py`, `test_s06_migration.py`, `test_s06_smoke.py`; adapt S05 defaults/HEAD tests; extend local acceptance 18→19 (`s06_hybrid_search`) and isolated container 11→12 (`container_s06_hybrid_search`, project `scout_s06_acceptance_<suffix>`, ports 8100/55535, temp volumes); evidence `reviews/S06/evidence/`; README/REVIEW/decisions/progress; Russian `learning/S06/index.md` + `review.md`, learning pending until Egor.

Questions for this design review (see `reviews/S06/plan.md` §2–§4):
1. Is the PostgreSQL FTS expression GIN index (`regexp_replace` punctuation normalization + `'simple'` dictionary), its immutability/locale/index-use behavior across upgrades and parameterized OR `to_tsquery` construction safe and bounded? Does `.NET`/`ASP.NET`/`C#`/`Node.js` handling make sense, and what exact bugs/edge cases would you expect?
2. Is the S06 choice to make all strategies share the same chosen compatible active-ready generation corpus (and `corpus_revision`, incompatible generations skipped for lexical too) acceptable, or does it violate the full-text search requirement?
3. Is the default change to `strategy=hybrid`, `reranker=none` for new `/search` and `/questions` calls compatible with legacy S05 rows/queued runs, idempotency hashes, stale saved runs, and worker semantics, given migration defaults `vector`/`none` and the downgrade refusal rule?
4. Are the RRF contract (k=60, equal weights, union of top 20 lists, deterministic ties, exact float score), limit semantics (pool vs response limit), and local reranker formula/tie/zero-coverage fallback deterministic, honest and proportionate? Is an external/model reranker seam required by the spec or should it stay out of scope for offline S06?
5. Does the diagnostics/compare contract satisfy "diagnostic candidate output" and "compare three strategies on the same questions without substituting results" without leaking text/vectors/keys or making payloads unbounded? Any missing failure/empty/seed cases?
6. Any missing tests, migration downgrade edge cases, API compatibility issues, or docs/learning gaps before implementation?

Constraints:
- Specification 0.1; synthetic data only; offline defaults; no external live model/provider/reranker calls, no paid charges, no deploy; no new dependencies; no comments in production code; English technical docs, Russian learning packet; learning status pending until Egor; OpenCode flow active; real Codex CLI reviewer read-only.

Commands run/outcomes so far:
- Read S06 spec lines 136–142 and S05 plan/decisions/README/tests/acceptance; inspected `search.py`, `rag.py`, `rag_worker.py`, `api/schemas.py`, `api/search_routes.py`, `config.py`, `limits.py`, `models.py`, `0006_s05_search_rag.py`, S05/S04 tests and acceptance scripts; tested PostgreSQL 17.12 FTS parser/ranking behavior for `.NET`, `ASP.NET`, `C#`, `C++`, `Node.js`, RU tokens and expression-index immutability in a local dev container. Base `bf4a6fc` clean; no S06 code/tests.

Model profile, dataset version, costs, untested paths:
- Demo synthetic corpus `s01-v1` plus synthetic S06 fixtures; no live model/provider calls in tests or acceptance; all S06 paths untested until implementation; no paid services.

Read-only review. Do not edit, deploy or contact external recipients. Return findings ordered by severity as `[critical|high|medium|low] file:line — problem — concrete fix`, list remaining risks/missing evidence separately, and end with `Verdict: ship` or `Verdict: fix first` with counts per severity per `D:/Vibecoding/opencode/review.md` format. Challenge this design before implementation; name blockers vs advisories with concrete section references.
