# Scout — Review Guide (S06)

Independent reviews use the real Codex CLI (`gpt-6.3-astra`, reasoning medium) through the OpenCode flow script. This file gives the reviewer the module boundary, binding contracts, verification evidence and known limits.

## Module and Scope

- Project: Scout, local-first research workspace over a bounded source corpus.
- Specification: `Scout-Spec-v0.1.md` revision 0.1, SHA-256 `B4D7CDE709A45BDE9EC466CF3B1A62070FAB692F3B3FACBAE866775406C868DD`.
- Module under review: S06 — hybrid search. Base `bf4a6fc` (verified S05; 313 tests, local acceptance 18/18, container 11/11).
- Binding design contract: `reviews/S06/plan.md` revision 13 (final independent design recheck `reviews/S06/design-recheck-12-review.md` **ship** 0C/0H/0M/0L; prior rounds in `reviews/S06/`). Decisions D-087–D-093 in `docs/decisions.md`.
- S06 adds deterministic `scout-lexical-v1` tokenizer/spans and PostgreSQL FTS, `paragraph-heading-v2` protected-name-aware chunking, vector/lexical/hybrid strategies, RRF (`k=60`, cap 10), optional local `local-coverage-v1` reranker, `/search/compare` on one snapshot, API vs persisted diagnostics split, stored-policy question runs/worker, stored-span reference model, migration `0007_s06_hybrid_search`, legacy split-token backfill/repair, tests/evidence/docs and Russian learning packet.

## Spec Acceptance Checks (S06)

- S06 implementation: PostgreSQL FTS + rank fusion + optional reranker + diagnostic candidate output are implemented without new external services/dependencies or live model calls.
- S06 acceptance: `.NET` queries (including `ASP.NET` vs plain `net`, `C#` vs `C++` vs `C`, `Node.js` vs `node`) and semantic paraphrase (`documenting retrieve workflow` over `documented retrieval workflows`) are covered; three strategies are compared on the same questions/snapshot via `/search/compare` with independent lists and no substitution (tests and local/container acceptance).
- S06 practice: manual RRF for two ranked lists and search-error investigation in `learning/S06/index.md`; learning stays `pending` until Egor.
- S01–S05 invariants remain in force: exact quotes/offsets/citations, abstention, prompt-injection as data, source-delete scrub, owner/demo isolation, no raw document/question/key secrets in logs, durable idempotent runs with deadline/fencing.

## In-Scope Paths

- Tokenizer/spans: `src/scout/lexical.py` (`scout-lexical-v1`, protected mappings, generic punctuation hash tokens, compounds, query terms, stored spans, `searchable_heading`).
- Chunking: `src/scout/chunking.py` (`paragraph-heading-v2` protected clusters, boundary snapping, retry without overlap, page-boundary compatibility, oversized fallback, `validate_chunk_slice`).
- Fusion/reranker: `src/scout/hybrid.py` (RRF, local coverage/phrase/heading reranker, diagnostics/config helpers).
- Search/compare: `src/scout/search.py` (shared snapshot context, vector/lexical/hybrid SQL, compare, counts/config/diagnostics, stored spans on passages, passage read unchanged).
- RAG/worker: `src/scout/rag.py` (stored-span sentence segmentation/term matching, initial retrieval config, policy output), `src/scout/rag_worker.py` (claimed policy, stored strategy/reranker execution, persisted diagnostics/counts, auth-drop config copy).
- Schema/migration: `src/scout/models.py` (`Chunk.lexical_text/lexical_spans`, `QuestionRun.retrieval_strategy/reranker` and CHECKs); `alembic/versions/0007_s06_hybrid_search.py` (UTF8/FTS contract check, source-version-aware backfill, GIN/btree indexes, policy columns, downgrade refusal guards); `src/scout/indexing.py` (v1/v2 chunker config, lexical metadata on chunk insert/existing slice check).
- API: `src/scout/api/schemas.py`, `src/scout/api/search_routes.py` (`/search` strategy/reranker, `/search/compare`, diagnostics/counts, static logs, strict validation).
- Tests/acceptance/docs/learning: `tests/s06_support.py`, `tests/test_s06_lexical.py`, `test_s06_hybrid.py`, `test_s06_chunking.py`, `test_s06_api.py`, `test_s06_worker.py`, `test_s06_migration.py`, `test_s06_legacy.py`; adapted S03/S04/S05 migration/readiness/HEAD/default-strategy tests; local acceptance 19/19 and isolated container acceptance 12/12 in `reviews/S06/evidence/`; `README.md`, `REVIEW.md`, `docs/decisions.md`, `docs/progress.md`, `learning/S06/index.md`, `learning/S06/review.md`.

## Focus Areas

1. **Lexical contract:** namespaces (`w`/`t`/`p`) and collision safety (literal `tcsharp`/`p...`/`w...` become `w...`); protected mapping/compound precedence (`C#`, `C++`, `F#`, `.NET`, `ASP.NET`, `C#-developer`, `.NET-based`, `C#/full-stack`, `ASP.NET/Node.js`, `full-stack-C#`, `foo|bar`, `foo&bar`); no false `wc`/`wnet` leaks; stopwords before prefixing, 32 cap, oversized term/span/heading bounds; Unicode `lower()` (not casefold), combining mark stripping, `m²`→`wm`, `½`/`①` skipped; query terms bound as `text[]`, empty terms produce empty lexical list without SQL/embedding/fallback.
2. **Chunking integrity:** `paragraph-heading-v2` keeps eligible protected clusters whole across zero/default overlap and page boundaries without violating hard invariants/validator; retry without overlap for eligible long spans; oversized clusters use ordinary boundaries with no partial tokens; `validate_chunk_slice` exact offsets/progress/overlap limits; v1 remains supported.
3. **Migration/backfill/downgrade:** source-version-aware backfill includes only wholly contained spans; no false `wc`/`wnet`/reference match for split legacy `C#` (850-token boundary case) even as vector candidate/reranker/reference; reindex v2 repairs; trigger rejects direct chunk updates; GIN/btree/policy columns/CHECKs exact; downgrade refuses non-default policy rows (vector/lexical/hybrid × reranker) and active v2 ingestion job/generation, leaves schema/data untouched, otherwise drops cleanly; demo digest/vector extension preserved; HEAD `0007_s06_hybrid_search`.
4. **Strategies/fusion/reranker:** shared snapshot/scope/coverage/corpus revision; vector exact S05 compatibility; lexical score/order (`ts_rank_cd(...,32)`, `score DESC, chunk_id ASC`, pool 20); RRF formula/1-based ranks/equal weights/permutation invariance/sort `(-score, chunk_id)` before cap 10/no rank 11–20 promotion; hybrid `/search` cap min(limit,10), explicit vector/lexical up to 20; reranker formula/zero-term fallback/stored-span span-level phrase matching within one chunk/heading or body (`Node.js developer`, `ASP.NET developer`, `full-stack engineer`, `net` vs `internet`, C# vs C++), split phrase negative; query embedding count/atomic static 422; compare independent lists/no substitution/no policy.
5. **API/diagnostics/persistence:** strict request schemas (null/invalid/extra → static 422, compare rejects strategy/reranker), defaults hybrid/none, owner/demo/filter validation, candidate/top diagnostics shape, API owner may see `query_terms` while persisted `question_runs.retrieval_config`/`candidate_ids`, GET, logs/evidence omit `query_terms`/raw queries/quotes; counts per strategy/internal list; retrieval_config counts preserved through auth-drop/replay; idempotency provided-fields policy; legacy vector rows/empty config fallback.
6. **Worker/reference:** stored policy executed; lexical no embedding; hybrid embeds once; persisted numeric diagnostics/ranks/scores/components; reference model uses stored spans (sentence dots inside protected names do not split; exact quotes/offsets; readable display missing terms; no false match for legacy partial fragments); S05 deadline/claim/fencing/source-delete scrub/repair/retention invariants; auth-drop hybrid+reranker retains config/counts.
7. **Evidence/docs/learning:** local acceptance 19/19 (`s06_hybrid_search`: `.NET`/protected names, RRF/reranker/compare, paraphrase vector hit vs lexical miss, question run diagnostics privacy, sanitized explain) and container 12/12 (`container_s06_hybrid_search` in `scout_s06_acceptance_<suffix>` ports 8100/55535, temp volumes, own cleanup, content-free logs) plus 344-test pytest evidence and quality gates; `gin-plan.json` sanitized allowed-fields-only and no raw tsquery/terms/filter; README/REVIEW/decisions/progress accurate; Russian learning packet has theory, data flow, real files/symbols, reproducible trace, manual RRF + search-error practice, 5 interview questions, what-changes-if, trade-offs/limits; learning remains `pending` until Egor.

## Verification Commands

```powershell
uv run ruff check .
uv run ruff format --check .
uv run mypy
uv run pytest
uv run python scripts/acceptance_local.py --evidence-dir reviews/S06/evidence
uv run python scripts/acceptance_container.py --evidence-dir reviews/S06/evidence
```

Tests use a separate local PostgreSQL with pgvector via `SCOUT_TEST_DATABASE_URL`. Local verification used the pinned `pgvector/pgvector:1.0.0-pg17` dev container on `127.0.0.1:55432`. Container acceptance uses isolated Compose project `scout_s06_acceptance_<suffix>` on loopback ports 8100/55535 (or next free) with temporary volumes; cleanup `down -v` only for that project.

## Known Limits and Out-of-Scope

- No ANN/HNSW/IVFFlat index yet; exact cosine only within one compatible active vector space; mixed active spaces are skipped with coverage rather than compared.
- Lexical search uses PostgreSQL `simple` configuration: no stemming/synonyms; protected names are a deterministic mapping (not NER); generic punctuation tokens are hash-canonical; paraphrases rely on the offline `local-hash-v1` vector trigram model, not neural semantics or FTS.
- `local-coverage-v1` is a deterministic local coverage/phrase/heading reranker, not a neural reranker; no external model/reranker calls, no new service or dependency.
- Legacy v1 chunks whose protected token was split by a v1 boundary have no stored span and require `paragraph-heading-v2` reindex; backfill never emits partial fragments.
- No requirement extraction/statistical N (S07), evaluation harness (S08), UI/export (S09), workspace deletion/backups (S10); S01 legacy `/ask` remains prerecorded demo / `503 live_unavailable`.
- Owner isolation remains a trusted local MVP (`SCOUT_OWNER_ID`, loopback, no login); learning status remains `pending` until Egor completes walkthrough/practice.

## Review Output

Read-only review. Report findings ordered by severity as `[critical|high|medium|low] file:line — problem — concrete fix`, list remaining risks and missing evidence separately, and close with `Verdict: ship` or `Verdict: fix first` with counts per severity. No style nitpicks.
