# Scout — Review Guide (S04)

Independent reviews use the real Codex CLI (`gpt-6.3-astra`, reasoning medium) through the OpenCode flow script. This file gives the reviewer the module boundary, binding contracts, verification evidence and known limits.

## Module and Scope

- Project: Scout, local-first research workspace over a bounded source corpus.
- Specification: `Scout-Spec-v0.1.md` revision 0.1, SHA-256 `B4D7CDE709A45BDE9EC466CF3B1A62070FAB692F3B3FACBAE866775406C868DD`.
- Module under review: S04 — chunking and vectors. Base `bbbf341` (verified S03; 217 tests, local 15/15, container 9/9).
- Binding design contract: `reviews/S04/plan.md` (revision 4, accepted by `reviews/S04/design-recheck-02-review.md` **ship**, 0 critical/high, 4 medium/2 low advisories; revision 5 implementation note reconciles transaction-scoped `pg_advisory_xact_lock` cache coordination with the same lock-through-commit guarantee) and decisions D-063…D-072 in `docs/decisions.md`. Design history: `reviews/S04/design-review.md` (fix first: 0 critical, 5 HIGH, 11 MEDIUM, 1 LOW), `design-recheck-review.md` (fix first: 0 critical, 3 HIGH, 8 MEDIUM, 1 LOW), `design-recheck-02-review.md` (ship). `docs/progress.md` has the full journal.
- S04 adds versioned deterministic chunking (`paragraph-heading-v1`), offline local embeddings (`local-hash-v1`), pgvector vector storage with exact cosine, index generations (one per workspace/version/config) with activation/rollback and stale-snapshot protection, embedding cache with references and fenced coordination, worker integration for chunking/embedding and reindex generations, S04 APIs (`POST /reindex`, list/read/activate), source-delete cache/vector cleanup, `python -m scout.reindex` maintenance CLI, migration `0005_s04_chunks_vectors`, tests/evidence/docs/learning.

## Spec Acceptance Checks

- «Повтор не вызывает модель повторно»: repeated upload text / same-config reindex / retry after persisted cache returns cache hit with `model_input_count == 0` and no new model inputs in worker `embedding_model_call` events or DB counters; same-config reindex of ready generation returns same generation without new rows/model calls; mocked/injected CountingModel proves zero additional calls. Guarantee is for persisted cache results; crash before commit may recompute (documented).
- «Смена размерности готовит отдельное поколение»: `dimension: 16` reindex on a 384-dim active source creates a distinct queued generation with its own config id/dimension; worker publishes ready 16-dim embeddings; old active generation remains active until explicit `activate`; activation switches pointer, rollback reactivates old generation; stale `activate_on_ready` build cannot override explicit activation even after A→B→A (monotonic `activation_revision`).
- «Тест на RU и EN»: RU and EN synthetic texts uploaded through S03 API are chunked with exact offsets/page/heading, embedded locally with dimension 384 at default, cosine-order/model similarity tests cover RU and EN same-vs-unrelated ordering and cross-language limits are not overclaimed; isolated container acceptance repeats RU/EN with duplicate cache check.
- «Написать cosine similarity на трёх векторах, обработать нулевой и сравнить порядок с SQL»: `scout.vector.cosine_similarity` returns `None` for zero-norm; standalone 3D SQL `VALUES`/`::vector(3)` `[a,b,c]` cosine with `CASE` zero → `NULL`; Python and SQL order both `a > b > c` (1.0, ~0.9939, 0.0) with zero excluded/NULL; exercise is in `learning/S04/index.md` as unsolved practice and evidence in `reviews/S04/evidence/s04-vectors.json` and `container-acceptance.json`.

## In-Scope Paths

- Data model/DB/migration: `src/scout/models.py` (`ChunkSlice`, `Chunk`, `IndexGeneration`, `Embedding`, `VersionIndexState`, `EmbeddingCache`, `EmbeddingCacheRef`, `IndexRequest`, `IngestionJob` additions), `alembic/versions/0005_s04_chunks_vectors.py`.
- Core indexing: `src/scout/chunking.py`, `src/scout/embedding.py`, `src/scout/vector.py`, `src/scout/indexing.py`, `src/scout/reindex.py`.
- Integrations: `src/scout/worker.py` (chunk/embed job stages + generation queue/cache/publication/cleanup), `src/scout/workspaces_service.py` (sync indexing import/append, source delete cache refs/sweep), `src/scout/ingestion.py` (job config snapshot), `src/scout/config.py`, `src/scout/limits.py`.
- API: `src/scout/api/index_routes.py`, `src/scout/api/schemas.py` (`ReindexRequest`, `IndexGenerationOut`, `IndexGenerationListOut`), `src/scout/api/main.py` router wiring.
- Config/deploy: `.env.example`, `compose.yaml` shared app env S04 settings (no new service/image; pinned `pgvector/pgvector:1.0.0-pg17`).
- Tests: `tests/test_s04_chunking.py`, `test_s04_embedding.py`, `test_s04_api.py`, `test_s04_worker.py`, `test_s04_migration.py`, `test_s04_cli.py`, supports `tests/s04_support.py`, adapted `tests/support.py`, `tests/s02_support.py`, `test_s03_migration.py`, `test_readiness.py`.
- Acceptance/evidence/docs: `scripts/acceptance_local.py`, `scripts/acceptance_container.py`, `reviews/S04/evidence/` (local 16/16, isolated container 10/10 in `scout_s04_acceptance_<suffix>`, 264 tests, quality gates, S04 vectors/log privacy evidence, S03 snapshot checks), `README.md`, `docs/decisions.md` (D-063…D-076), `docs/progress.md`, `learning/S04/index.md`, `learning/S04/review.md`, S03 learning snapshot note. Implementation review history: `reviews/S04/implementation-review.md` on `69ba7fc` (fix-first: 0 critical, 2 HIGH + 3 MEDIUM, F1–F5 linear paragraph boundary lookup, generation delete during model call FK, unlocked cache-hit read/cleanup race, CLI stale identity-map source checks, ready-vs-chunk-insert trigger race; fixed in D-073 with regression tests); fix recheck-01 `reviews/S04/recheck-01-review.md` on `6a8ba70` (fix-first: 0 critical, 2 HIGH + 2 MEDIUM, F1–F4 worker/delete workspace lock-order deadlock, cleanup NOT EXISTS pre-lock race, concurrent terminal cleanup orphan, unbounded per-chunk heading metadata; fixed in D-074 with regression tests); fix recheck-02 `reviews/S04/recheck-02-review.md` on `e94b667` (fix-first: 0 critical, 1 HIGH + 1 MEDIUM, F1–F2 cleanup >32k asyncpg id parameter limit, workspace lock `FOR NO KEY UPDATE` instead of `FOR KEY SHARE`; fixed in D-075 with regression tests); fix recheck-03 `reviews/S04/recheck-03-review.md` on `9c5267c` (fix-first: 0 critical, 1 HIGH + 3 MEDIUM + 1 LOW, F1–F5 heading regex quadratic spaces, validator heading/section merge, reused slice metadata comparison, CLI `--all` >32k workspaces, test comments; fixed in D-076 with regression tests). Final commit marker is written by `codex-review.mjs` to `.local/opencode/review-<sha12>.md`.

## Focus Areas

1. **Chunking correctness and caps:** headings/paragraphs/page-boundary context; strict-progress window with overlap reduction/zero overlap/no duplicate ends/final coverage; exact UTF-8 normalized text slices and half-open code-point offsets; page from `page_map` or null; content hash/parser revision; token limits 250..800/overlap 0..60 `< max_tokens`; 2000 chunks / 2,000,000 values / 300,000 total heading metadata chars caps terminal `index_limit_exceeded` before persistence; deterministic validator rejects tampering.
2. **Embedding model and vector storage:** `local-hash-v1` deterministic signed feature/trigram/fallback/L2 norm/dimension 8..2048; documented lexical-not-neural limit and injectable provider seam; pgvector extension only `IF NOT EXISTS`, unconstrained `vector` + triggers enforcing owner generation dimension/nonzero norm/same slice version; custom SQLAlchemy Vector canonical literals/pgvector ops; Python cosine `None` zero vs SQL NULL/excluded zero.
3. **Schema/triggers/publication invariants:** composite uniques/FKs; immutable slice/chunk/ready generation/embedding rows; no direct INSERT ready; staging `embedding` → assign slice → insert embeddings → guarded UPDATE ready with completeness check; no chunks added to ready slice; active pointer ready-only/monotonic revision; cache dimension/nonzero; controlled delete/cascade; migration empty/populated S03+demo preservation, downgrade refusal for S04 rows and active chunking/embedding jobs, extension preserved, HEAD `0005`/readiness.
4. **Generations and activation semantics:** one row per workspace/version/config; sync S02 import/append and worker uploads publish version+generation atomically; reindex transition table (new/building/ready/failed), idempotent replay before mutable checks/default resolution, idempotency conflict, preserve ready pointer, explicit activate always increments revision (even same target), `activate_on_ready` snapshot + ABA protection, archived activation/rollback vs reindex rejection, demo 403, foreign 404; CLI targeting/queue/reuse/activate/skip/dry-run/demo errors.
5. **Fencing, cache/refs and cleanup:** monotonic `claim_epoch` on jobs/generations, fresh `clock_timestamp()` leases after row locks, heartbeat/reaper/requeue stale-worker prevention; per-batch sorted cache advisory locks + recheck + model compute + `ON CONFLICT DO NOTHING` cache rows + owner-row fence check + refs + counters in one commit; refs persist across retryable failures and parallel deletes, cleaned on ready/terminal/cancel/source delete; source purge deletes refs for all jobs including retained cancelled rows then sweeps unreferenced cache; terminal cleanup checks all affected cache ids; shared-text other sources keep cache; no content/hash/vector/raw key logs.
6. **API/worker/fairness/compatibility:** explicit title/body limits unchanged; JSON/multipart uploads run parsing→chunking→embedding→ready with previous version/active generation intact until commit; sync import/append still 201; `run_worker_once` processes one job then one generation per cycle; reindex list pagination/order/is_active, validation static envelopes/no echo, deep JSON 422, missing/invalid key 422; delete during embedding/generation returns stale/no partial rows; legacy job `{}` config persists at first claim; full S01–S03 regressions.
7. **Evidence/docs/learning:** acceptance scripts actually exercise RU/EN uploads, chunk offsets, cache repeat with zero model input events/counters, dimension-16 generation activation/rollback, 3D SQL/Python order and zero, delete cleanup, content-free logs and secret scan; isolated container uses own project `scout_s04_acceptance_<suffix>`, loopback 8098/55533 and cleans only own volumes; README/REVIEW/docs accurate (including `.env.example`/compose S04 env, local-hash limits, no auto-backfill, persisted-cache guarantee, xact-lock reconciliation); Russian learning packet has theory/data flow/files+symbols/reproducible example/unsolved exercise/5 interview questions/what-changes-if/trade-offs and learning status `pending` until Egor.

## Verification Commands

```powershell
uv run ruff check .
uv run ruff format --check .
uv run mypy
uv run pytest
uv run python scripts/acceptance_local.py --evidence-dir reviews/S04/evidence
uv run python scripts/acceptance_container.py --evidence-dir reviews/S04/evidence
```

Tests require a separate local PostgreSQL with pgvector via `SCOUT_TEST_DATABASE_URL` (guard in `tests/support.py`); local verification used the pinned `pgvector/pgvector:1.0.0-pg17` dev container on `127.0.0.1:55432`. Container acceptance uses isolated Compose project `scout_s04_acceptance_<suffix>`, ports 8098/55533, temporary `scout-db-data` + `scout-files` volumes, API + worker; cleanup `down -v` only for that project.

## Known Limits and Out-of-Scope

- No ANN/HNSW/IVFFlat index; exact cosine only within active generation.
- No search/RAG/questions/citations API (S05), hybrid search (S06), requirement extraction/statistical N (S07), evaluation (S08), UI/export (S09), workspace deletion/backups (S10). No chunks/passages public read API yet (S05).
- `local-hash-v1` is deterministic offline lexical feature hashing, not neural semantics; cross-language semantic equivalence is not claimed; no provider/live model calls.
- No automatic backfill of pre-S04/demo versions (`python -m scout.reindex` only); no cross-workspace cache sharing.
- Cache replay guarantee applies to persisted cache rows; crash before commit may recompute; concurrent sync S02 writers may compute duplicate work before either commits.
- Owner isolation remains trusted local MVP (`SCOUT_OWNER_ID`, loopback, no login); Windows lacks POSIX `RLIMIT_AS` for parser child (container Linux covers).
- Learning status remains `pending`; only Egor marks walkthrough/practice/understood.

## Review Output

Read-only review. Report findings ordered by severity as `[critical|high|medium|low] file:line — problem — concrete fix`, list remaining risks and missing evidence separately, and close with `Verdict: ship` or `Verdict: fix first` with counts per severity. No style nitpicks.
