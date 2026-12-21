# Scout — Review Guide (S03)

Independent reviews use the real Codex CLI (`gpt-6.3-astra`, reasoning medium) through the OpenCode flow script. This file gives the reviewer the module boundary, binding contracts, verification evidence and known limits.

## Module and Scope

- Project: Scout, local-first research workspace over a bounded source corpus.
- Specification: `Scout-Spec-v0.1.md` revision 0.1, SHA-256 `B4D7CDE709A45BDE9EC466CF3B1A62070FAB692F3B3FACBAE866775406C868DD`.
- Module under review: S03 — parsing and background processing. Base `13ec4c9` (verified S02).
- Binding design contract: `reviews/S03/plan.md` (revision 4 content) and decisions D-044… in `docs/decisions.md`. Design history: `reviews/S03/design-review.md` (FAIL 4H+7M+2L), `design-recheck-review.md` (FAIL 3H+3M), `design-recheck-02-review.md` (FAIL 1H+2M), `design-recheck-03-review.md` (ship, 0 critical/high; one medium API wording synchronized to §7/§6). `docs/progress.md` has the full journal.
- S03 adds TXT/MD/PDF upload and text paste as durable ingestion jobs on `POST /api/v1/spaces/{space_id}/sources` (JSON or multipart, required `Idempotency-Key`, `202 JobOut`), `GET /jobs/{job_id}`, `POST /jobs/{job_id}/retry`, multipart async version upload while preserving S02 sync JSON append, opaque original storage outside web-root (`SCOUT_STORAGE_DIR`), isolated parser child (`pypdf==7.4.2` + Configuration caps), page maps with exact normalized offsets, separate worker process (`python -m scout.worker [--once]`) with lease/heartbeat/attempt fencing/checkpoint/base-version conflict checks/original integrity, atomic publication, durable cleanup queue + orphan reconciliation, migration `0004_s03_ingestion_jobs`, S02 residual fixes (DELETE body limit, validation details cap) and S03 tests/evidence/learning.

## Spec Acceptance Checks

- "Скан без текста помечен": PDF with all pages empty (no extractable text) fails with `stage="failed"`, `error_code="needs_ocr"`, static reason, physical `page_count` recorded, no version published; a first-import source remains `current_version_id=null`; a new-version job leaves previous current version/content/page map intact.
- "повреждённый PDF не портит предыдущий индекс": corrupted PDF (bad structure or corrupt XForm page after readable page) fails `invalid_pdf`, no partial publication; previous current version/content/version count remain unchanged; terminal cleanup enqueues original file for deletion.
- "Переиграть оборванный импорт": interrupted import after parsed checkpoint and expired lease is reclaimed with incremented attempt and publishes from validated checkpoint without re-parsing (intact original size/SHA-256 verified), exactly one version; stale old attempt cannot publish/fail/mutate new owner; corrupted/missing original after checkpoint fails `original_corrupt`/`original_missing` preserving previous version; lease heartbeat keeps slow parse alive; lock waits beyond lease fail fresh `clock_timestamp()` check; attempts exhausted reaped terminally with cleanup.
- Learning practice: `learning/S03/index.md` reproduces exact citation boundaries after CRLF/NFC normalization and page map lookup, with unsolved exercise; learning status stays `pending` until Egor.

## In-Scope Paths

- Data model/DB: `src/scout/models.py` (`IngestionJob`, `StorageCleanup`, `SourceVersion.page_map/page_count/original_key`), `alembic/versions/0004_s03_ingestion_jobs.py`.
- Storage/parsing: `src/scout/storage.py`, `src/scout/parsing.py`, `src/scout/parse_child.py`.
- Jobs/worker/API: `src/scout/ingestion.py`, `src/scout/worker.py`, `src/scout/api/jobs_routes.py`, `src/scout/api/spaces_routes.py`, `src/scout/api/schemas.py`, `src/scout/api/middleware.py`, `src/scout/api/main.py`, `src/scout/workspaces_service.py` (job-aware delete cleanup, latest_job/page_map serialization), `src/scout/config.py`, `src/scout/limits.py`, `src/scout/errors.py`.
- Config/deploy: `pyproject.toml`, `uv.lock` (pypdf 7.4.2, python-multipart 0.0.37), `.env.example`, `compose.yaml` (worker service, shared `/data/scout` volume), `Dockerfile`.
- Tests: `tests/support.py`, `tests/s02_support.py`, `tests/s03_support.py`, `tests/test_s03_parser.py`, `test_s03_jobs.py`, `test_s03_api.py`, `test_s03_worker.py`, `test_s03_migration.py`, adapted `test_readiness.py`/S02 tests.
- Acceptance/evidence/docs: `scripts/acceptance_local.py`, `scripts/acceptance_container.py`, `reviews/S03/evidence/` (local 15/15, isolated container 9/9, 217 tests, quality gates, S03 jobs/log privacy evidence), `README.md`, `docs/decisions.md` (including D-059/D-060/D-061/D-062 review fixes), `docs/progress.md`, `learning/S03/index.md`, `learning/S03/review.md`, S02 learning snapshot note. Implementation review history: `reviews/S03/implementation-review.md` (fix-first: F1 HIGH bounded orphan reconcile batches, F2 MEDIUM PDF separator length, F3 MEDIUM vanished storage files, F4 MEDIUM latest-job full history, F5 LOW deep JSON recursion; fixed in D-059), `reviews/S03/recheck-01-review.md` (fix-first: F1 HIGH tmp delete error isolation/retry, F2 MEDIUM original read OSError handling, F3 MEDIUM multipart part limit 422, F4 MEDIUM original_key partial indexes + batch reference check, F5 MEDIUM checkpoint format page limits; fixed in D-060), `reviews/S03/recheck-02-review.md` (fix-first: F1 HIGH storage scan OSError isolation, F2 MEDIUM parse_child unreadable original internal_error, F3 MEDIUM truncated multipart closing boundary 422, F4 LOW bool/float page number rejection; fixed in D-061), and `reviews/S03/recheck-03-review.md` (ship: 0 critical/high, 3 medium advisories on multipart on_end/LF fake delimiter and parse child spawn OSError; fixed in D-062); final commit marker in `.local/opencode/review-<sha12>.md`.

## Focus Areas

1. **Parsing/page-map integrity:** TXT/MD strict UTF-8 + normalization; PDF strict `PdfReader` all pages, warning/log capture rejection (XForm partial loss), encrypted/page/content/resource/timeout limits, no OCR/table claims; contiguous half-open Unicode code-point page map with empty pages/separator ownership, validator, and checkpoint `parser_rev`/hash/page_map verification.
2. **Lease/fencing/atomic publication:** claim with `FOR UPDATE SKIP LOCKED`, DB `clock_timestamp()` fresh checks after `FOR UPDATE` lock for heartbeat/checkpoint/failure/publication, heartbeat renewal only while lease valid, max attempts/reaper, base_version conflict vs sync append/first import, stale attempt cannot mutate/publish, previous version unchanged until ready, guarded final update rollback.
3. **Idempotency/request-hash:** required key validation/no echo, owner/workspace/operation-scoped hashed dedup key (never raw key stored/logged), canonical request hash incl. source_id for version append, workspace lock + unique constraint, concurrent replay one job/source/file, `409 idempotency_conflict`, undefined COMMIT verification after re-acquiring workspace lock and lookup by dedup key first + separate file ownership check, orphan cleanup.
4. **Storage/cleanup/retention:** opaque keys/path confinement/temp atomic writes, advisory-lock coordination with orphan/tmp reconciliation and cleanup worker, durable `storage_cleanup` same-transaction enqueue, retry/backoff/unlink failure, failed terminal cleanup, source delete cancels/clears jobs and clears base/result FKs before version purge, tombstone hides latest_job, no filename/content in DB/API/logs.
5. **API/S02 compatibility/limits:** JSON/multipart dispatch, explicit title requirement, file/body limits (2 MB JSON/DELETE, 10 MiB + 128 KiB multipart allowance only on two routes), `413 file_too_large`/`payload_too_large`, details ≤20, source latest_job/version page_count/page_map additive fields, S02 JSON sync append still 201, owner/demo/cross-workspace error precedence, retry precedence (foreign 404 → deleted 404 → job_not_retryable → source_archived → 202).
6. **Migration/evidence/docs:** `0004` upgrade over populated S02/demo preserved, downgrade refusal with jobs/cleanup/original keys and clean restore otherwise, partial `original_key` indexes created/dropped, HEAD/readiness updates; evidence accuracy (counts, paths, container worker/storage volume); README/REVIEW/docs/learning packet accuracy and separate pending learning status; D-059/D-060/D-061/D-062 regressions (bounded orphan batches, PDF separator boundary, vanished file scan, distinct-on latest job, deep JSON/multipart 422, tmp delete PermissionError retry/queue continuation, original read OSError controlled failure, multipart part limits 422, partial indexes/batch reference query, checkpoint format page-limit reparse, storage directory/entry OSError isolation, parse_child unreadable original internal_error/retry, truncated multipart closing boundary and fake LF delimiter 422 via parser `on_end`, child spawn OSError retryable/next job ready, bool/float page number rejection).

## Verification Commands

```powershell
uv run ruff check .
uv run ruff format --check .
uv run mypy
uv run pytest
uv run python scripts/acceptance_local.py --evidence-dir reviews/S03/evidence
uv run python scripts/acceptance_container.py --evidence-dir reviews/S03/evidence
```

Tests require separate local PostgreSQL via `SCOUT_TEST_DATABASE_URL` (guard in `tests/support.py`). Container acceptance uses isolated Compose project `scout_s03_acceptance_<suffix>`, ports 8097/55532, temporary db + `scout-files` volumes, API + worker; cleanup `down -v` only for that project.

## Known Limits and Out-of-Scope

- No OCR/table reconstruction; no raw-byte-to-normalized offset map (contract is normalized text + physical page map).
- No chunking/embeddings/vector index (S04), search/RAG/questions/runs (S05/S06), requirement extraction/statistical N (S07), evaluation (S08), UI/export (S09), workspace deletion/backups (S10).
- Owner isolation is trusted local MVP (`SCOUT_OWNER_ID`, loopback, no client login).
- Job cancel endpoint beyond source-delete cancellation, external URL fetching, live model calls/charges/deploys are out of scope.
- Windows lacks POSIX `RLIMIT_AS` in parser child; parent timeout/output caps, pypdf Configuration limits, process isolation, tests and container Linux verification apply.
- Learning status remains `pending`; only Egor marks walkthrough/practice/understood.

## Review Output

Read-only review. Report findings ordered by severity as `[critical|high|medium|low] file:line — problem — concrete fix`, list remaining risks and missing evidence separately, and close with `Verdict: ship` or `Verdict: fix first` with counts per severity. No style nitpicks.
