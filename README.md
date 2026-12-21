# Scout — S01–S03: Scaffold, Demo Corpus, Isolation, Versions and Parsing Jobs

Scout is a personal research workspace over a bounded set of sources: vacancies, a resume, projects and notes. S01 delivered the application scaffold and the deterministic synthetic demo corpus. S02 introduced personal workspaces, sources, immutable versions, archive/exclude/delete semantics, exact-content deduplication inside a workspace and server-side ownership/workspace isolation. S03 adds TXT/MD/PDF upload and text paste as durable ingestion jobs with a separate Python worker, lease/retry/checkpoint/fencing, opaque original-file storage, page maps with exact normalized offsets, atomic version publication, idempotency keys and cleanup.

- Specification: [`Scout-Spec-v0.1.md`](Scout-Spec-v0.1.md)
- S02 plan: [`reviews/S02/plan.md`](reviews/S02/plan.md)
- S03 plan: [`reviews/S03/plan.md`](reviews/S03/plan.md)
- Decision log: [`docs/decisions.md`](docs/decisions.md)
- Module statuses: [`docs/progress.md`](docs/progress.md)
- S01 learning packet: [`learning/S01/index.md`](learning/S01/index.md)
- S02 learning packet: [`learning/S02/index.md`](learning/S02/index.md)
- S03 learning packet: [`learning/S03/index.md`](learning/S03/index.md)
- OpenCode review brief: [`REVIEW.md`](REVIEW.md)

## What Works Now

### S01 — scaffold and deterministic demo corpus

- `SCOUT_MODE=demo` (default): synthetic corpus of 30 vacancies, 5 profile materials and 5 notes with two conflicting revisions each (40 sources, 45 versions); works without a model or API keys.
- `SCOUT_MODE=live`: application starts and health/readiness respond; `POST /api/v1/ask` explicitly returns `503 live_unavailable` and `/api/v1/demo/*` returns `409 demo_mode_required`. No live model integration exists.
- `POST /api/v1/ask` in demo mode replays a pre-recorded answer labelled `simulated: true`, `origin: "prerecorded"`, `model_usage: null`; before returning it, the service verifies full demo-corpus integrity and every citation against exact offsets; mismatch returns `409 demo_corpus_unavailable` without an answer.
- `POST /api/v1/demo/sources/{source_id}/pull` simulates a delayed source (`SCOUT_DEMO_SOURCE_DELAY_MS`, 0–10000 ms) using `asyncio.sleep`, pulling the latest revision (revision 2 for notes).
- Separated liveness and readiness: `/api/v1/health/live` never touches the database; `/api/v1/health/ready` checks database connectivity and an exact Alembic head match (`ok`, `missing`, `behind`, `unknown`, `down`).
- Content-free logs (route templates only, server-generated 32-hex `X-Request-ID`, validation errors without input echo, Uvicorn access log disabled).
- Demo golden digest: `sha256:26c8a37cc0ffb8d0e838cfeb4ad0833559121d0f4308a2556825ca68251433a8` (45 versions, 40 sources, 44 unique content hashes).

### S02 — isolation and versions

- **Owner context:** `SCOUT_OWNER_ID` (default fixed `LOCAL_OWNER_ID`) is the only source of object ownership; clients cannot set `owner_id` in bodies (`extra="forbid"` rejects it) and owner headers are ignored. Personal lookups, including 403/404 fallback checks, include `owner_id` in SQL predicates; only the fixed system `DEMO_WORKSPACE_ID` has a separate 403 path. Personal workspaces, sources and versions use unpredictable `uuid4` IDs; deterministic UUIDv5 IDs remain only for the synthetic demo corpus.
- **Workspaces:** `POST/GET /api/v1/spaces`, `GET /api/v1/spaces/{space_id}`; templates `career_intelligence` and `custom`. Personal SQL always filters owner and excludes the fixed `DEMO_WORKSPACE_ID`.
- **Protected demo workspace:** `template='demo'` is bound to the fixed demo ID by a two-way database CHECK; the demo workspace is excluded from `/spaces` lists, every `/spaces/{demo}` operation returns `403 demo_workspace_read_only`, and `DELETE /sources/{id}` returns the same 403 for demo sources. Demo data is reachable only through read-only `/demo/*` routes scoped strictly to `DEMO_WORKSPACE_ID`.
- **Sources:** temporary synchronous text import `POST /api/v1/spaces/{space_id}/sources/import-text` (S03 reserves `POST /api/v1/spaces/{space_id}/sources` for `202 {job_id}` with idempotency keys; S02 does not define that final route). Normalization uses NFC/LF and SHA-256; limits are enforced before/after normalization.
- **Request body middleware:** the pure ASGI middleware enforces the 2 MB body limit, ignores client `X-Request-ID`, returns `413 payload_too_large` without echo, and aborts body replay without invoking the application if the client sends `http.disconnect` during body read (so a truncated upload cannot execute a valid JSON mutation).
- **Versions:** `POST /api/v1/spaces/{space_id}/sources/{source_id}/versions` appends an immutable revision (server assigns `revision = max + 1`) and atomically updates `current_version_id`; `UNIQUE (source_id, revision)` is the database backstop, and only a violation of that exact constraint maps to `409 revision_conflict` (`retryable: true`). Previous versions stay available; `GET` detail exposes bounded `versions_limit`/`versions_offset` history and current normalized content.
- **Archive, exclusion, delete:** `PATCH` supports `title`, `source_uri`, `excluded`, `archived`; archive and exclusion are independent and reversible. `DELETE /api/v1/spaces/{space_id}/sources/{source_id}` and `DELETE /api/v1/sources/{source_id}` immediately mark `deleted_at`, clear the current version, delete the source's versions, and delete contents rows with no remaining references (shared content survives while another reference exists; last reference purges it). The source row remains as a minimal tombstone (`id`, `workspace_id`, `owner_id`, `kind`, `deleted_at`, `excluded=true`, `created_at`, `updated_at`); title, URI, slug, current version and all content/metadata are erased. Repeated delete is idempotent.
- **Exact-content deduplication:** `contents` has natural primary key `(workspace_id, content_hash)` and is shared by multiple source versions (A and its exact copy keep separate source/version IDs and share one content row). Imports use `INSERT ... ON CONFLICT DO NOTHING` followed by a verified read; concurrent exact-copy imports converge to one content row. `GET /api/v1/spaces/{space_id}/dedup` counts only **published current versions** of allowed active sources (`deleted_at`/`archived_at` null, `excluded=false`), groups duplicates by `(kind, content_hash)`, paginates groups (`groups_limit` 1..100 default 50, `groups_offset`), caps preview `source_ids` at 50 (`source_ids_truncated`, full `source_count`), and computes all aggregate counters over the full allowed selection. `GET /api/v1/spaces/{space_id}/dedup/groups/{content_hash}/sources?kind=&limit=&offset=` returns remaining source IDs for a duplicate group. S02 `unique_allowed_vacancy_contents` is a dedup proxy; the S07 statistical N is computed later from validated extraction.
- **Locking and transactions:** PostgreSQL READ COMMITTED; personal mutations lock workspace row → source row → content rows sorted by `content_hash`, re-check state under locks, and use controlled `SET LOCAL` flags only inside source cleanup. Source locks include owner/workspace scope and deny 403/404 without locking foreign rows; the short delete reads only target keys before locking workspace and then refreshes the source row under `FOR UPDATE`. Delete locks only content hash keys in sorted order and removes unreferenced content in one batched correlated `NOT EXISTS` delete using PostgreSQL `= ANY(text[])` (no per-parameter limit for large histories); `source_versions` has index `(workspace_id, content_hash)` for trigger reference checks. Triggers reject arbitrary UPDATE/DELETE on `source_versions` and `contents`; deletion requires a tombstoned personal source for versions and zero remaining references for contents. Read endpoints (`/spaces`, source list, source detail, both dedup endpoints, demo corpus list/meta/ask) run inside a READ ONLY REPEATABLE READ transaction so counts, cards, groups, preview IDs, version history and demo audit come from one snapshot; all query offsets are bounded to 0..2,147,483,647 (`422` beyond).
- **Database integrity:** composite foreign keys enforce source owner = workspace owner, version source/content in the same workspace, and `current_version_id` pointing to a version of the same source in the same workspace. Migration `0003_s02_workspaces_versions` takes `ACCESS EXCLUSIVE` on `demo_documents` before reading/backfilling so a concurrent S01 seed cannot commit between the read and table drop, moves the S01 corpus into `workspaces`/`contents`/`sources`/`source_versions` preserving IDs, revisions, hashes and provenance; downgrade to `0002` refuses when any personal workspace exists and restores the S01 schema for demo-only data.
- **Full demo audit:** `audit_demo_state` compares every workspace/content/source/version row, current pointer, owner and provenance against the expected corpus plus the golden digest; seed, `--check`, `/meta`, `/ask` and demo corpus listing use it, and `--check` plus the read routes run audits inside a READ ONLY REPEATABLE READ snapshot so concurrent seed transitions cannot produce mixed `integrity` results.

### S03 — parsing and background processing

- **Final async import:** `POST /api/v1/spaces/{space_id}/sources` accepts either `application/json` text paste (`kind`, `title`, `content`, optional `source_uri`/`metadata`) or `multipart/form-data` with an explicit `title`, `kind`, optional `source_uri`/`metadata`, and exactly one `file` (`.txt`/`.md`/`.pdf`), and returns **`202 JobOut {job_id, source_id, stage, ...}`**. `Idempotency-Key` header is required (1..128 chars, `[A-Za-z0-9._:-]+`). Same key + same canonical request hash replays the original job/source without new files; same key + different body returns `409 idempotency_conflict`; scope is owner+workspace+operation; concurrent replay creates one job/source/file. Sources are created immediately with `current_version_id=null` and `latest_job` visible until ready.
- **Final async version upload:** `POST /api/v1/spaces/{source_id}/sources/{source_id}/versions` multipart upload (explicit or omitted title snapshot under source lock) returns `202 JobOut`; S02 JSON sync append still returns `201 SourceDetailOut` for compatibility. The current version remains the previous ready version until publication completes.
- **Jobs:** `GET /api/v1/jobs/{job_id}` returns `{job_id, source_id, operation, stage, error_code, reason, retryable, attempt, max_attempts, page_count, result_version_id, lease_until, created_at, updated_at, completed_at}` with static reasons and no content/title/filename/keys. `POST /api/v1/jobs/{job_id}/retry` retries only retryable `failed` jobs with remaining attempts (precedence: foreign/unknown `404 job_not_found` → deleted source `404 source_deleted` → non-failed/terminal/exhausted `409 job_not_retryable` regardless of archive → archived retryable `409 source_archived` → `202 JobOut queued`). Source delete cancels all jobs, clears checkpoint/file/title/metadata, enqueues original objects for durable cleanup and hides `latest_job` on tombstones.
- **Worker:** separate process `python -m scout.worker` (`--once` supported) claims queued or expired-lease jobs via `FOR UPDATE SKIP LOCKED`, increments `attempt` as fencing token, renews leases with `clock_timestamp()` heartbeat while parsing, enforces `SCOUT_JOB_MAX_ATTEMPTS`, and uses per-job parse isolation in `python -m scout.parse_child` (child env stripped of `SCOUT_*`, pypdf `Configuration` resource caps, POSIX RLIMIT_AS where available, parent wall timeout/output cap, stderr discarded/no content logged). Slow parse beyond lease succeeds via heartbeat; lock wait beyond lease or stale attempt cannot publish/mutate. Expired jobs at max attempts are reaped as terminal `attempts_exhausted` with cleanup. Checkpoint stores validated parsed artifact (parser_rev, original SHA-256, content hash, normalized text, page map); replay after lease expiry with intact original skips re-parsing; last-attempt retryable failures become terminal with checkpoint/original cleanup.
- **Atomic publication and conflicts:** publication locks workspace → source → job → contents sorted, re-checks fencing with fresh `clock_timestamp()`, requires `source.current_version_id == job.base_version_id` (otherwise terminal `version_conflict`, current unchanged), verifies original size/SHA-256 (otherwise `original_corrupt`/`original_missing`), upserts shared `contents`, inserts immutable version with `page_map/page_count/original_key`, updates `current_version_id`, `result_version_id` and marks job `ready`; a failed final guarded update rolls back the whole publication. S02 sync append vs pending job and first import at NULL base are covered by races; previous version/content stays available until ready.
- **Parsers and page maps:** TXT/MD strict UTF-8 (BOM accepted), NFC/LF normalization, single page 1; PDF uses pinned pure-Python `pypdf==7.4.2` with `strict=True`, all physical pages extracted, any pypdf warning/exception/partial recovery rejected as `invalid_pdf` (including corrupted XForm), encrypted PDF `pdf_encrypted`, >100 pages `too_many_pages`, cumulative >300,000 normalized chars `content_too_long`, all-empty page text `needs_ocr` with physical `page_count`, no OCR and no table-structure claims. `page_map` uses schema `scout-page-map-v1` with half-open `[char_start, char_end)` Python Unicode code-point offsets in normalized text partitioning the text contiguously by physical page; empty pages are zero-length; PDF `\n\n` separators belong to the preceding page; multi-page quotes are allowed and cite their start page. Raw-to-normalized mapping is intentionally limited to normalized text + physical page in S03.
- **Storage and cleanup:** originals are opaque `originals/<32-hex>` objects under `SCOUT_STORAGE_DIR` outside web-root (no original filename in DB/API/logs); writes use `tmp/<32-hex>.part` + atomic replace. Creation holds `pg_advisory_xact_lock` on the object key from before write through commit; reconciliation/cleanup take the same lock and re-check references. `storage_cleanup` durable queue is populated in the same transaction as source delete/terminal failure; worker deletes files idempotently with retry/backoff and `last_error_type`; orphan original/tmp cleanup uses grace periods (`SCOUT_STORAGE_ORPHAN_GRACE_SECONDS`, `SCOUT_STORAGE_TMP_GRACE_SECONDS`). Undefined COMMIT outcomes are verified in a new session after re-acquiring the workspace `FOR UPDATE` lock and looking up the job by unique dedup key, with file ownership checked separately; unverifiable cases are left to advisory-locked orphan reconciliation.
- **S02 residual fixes included:** DELETE requests are subject to the 2 MB body limit; multipart POST on the two upload routes gets `SCOUT` upload body allowance (`10 MiB + 128 KiB`); file over 10 MiB gets `413 file_too_large`; multipart requests over 2 files or 10 fields get `422 validation_error`; validation `details` are capped at 20 entries with no input/key/filename echo; `http.disconnect` during body read still skips mutations.
- **Limits/codes:** file ≤10 MiB, ≤100 PDF pages, normalized text ≤300,000 chars, text paste raw ≤600,000 chars; closed error codes include `needs_ocr`, `invalid_pdf`, `pdf_encrypted`, `too_many_pages`, `content_too_long`, `empty_content`, `invalid_text_encoding`, `invalid_text`, `resource_limit`, `parse_timeout`, `original_missing`, `original_corrupt`, `version_conflict`, `source_archived`, `source_deleted`, `internal_error`, `attempts_exhausted`, `file_too_large`.
- **Schema/migration:** migration `0004_s03_ingestion_jobs` adds `ingestion_jobs` (dedup_key/request_hash, original_key/sha/size, version_title/metadata, base_version_id, result_version_id, stage, error_code, page_count, attempt/max_attempts, lease_until/lease_renewed_at, checkpoint, composite FKs to workspace/source/base/result, personal-only CHECK, stage/lease/attempt CHECKs), `storage_cleanup` queue and `source_versions.page_map/page_count/original_key`; downgrade refuses while jobs/cleanup/original keys exist and restores `0003` cleanly otherwise; demo digest and S02 data preserved.

## Verification Status

- Local verification (S03): Windows, Python 3.14.7, PostgreSQL 18.6, real Uvicorn + `python -m scout.worker --once`; `scripts/acceptance_local.py --evidence-dir reviews/S03/evidence` passed **15/15** checks including S03 job/worker page map, scanned PDF `needs_ocr`, corrupted PDF preserving previous version, interrupted checkpoint replay after expired lease, delete/cleanup queue and content-free worker/API logs; evidence in `reviews/S03/evidence/summary.json`, `s03-jobs.json`, `migration.json`, `compose.json`, `seed-runs.json`, `demo-responses.json`, `delayed-source.json`, `live-mode.json`, `log-privacy.json`, `pytest.txt/xml`, `quality-gates.txt` and logs. (S02 snapshot evidence remains in `reviews/S02/evidence/`.)
- Container verification (S03): Docker Desktop 29.7.2 (Linux engine, Compose v5.5.0) on pinned `python:3.13-slim-bookworm` and `pgvector/pgvector:1.0.0-pg17` images; `scripts/acceptance_container.py --evidence-dir reviews/S03/evidence` runs an isolated Compose project (`scout_s03_acceptance_<suffix>`, ports 8097/55532, temporary db + `scout-files` volumes, API + worker) and passed **9/9** checks including `container_s03_worker_publish_scan_corrupt`, persisted-volume restart, delayed source and content-free API/worker logs. Evidence: `reviews/S03/evidence/container-acceptance.json`.
- Test suite: **217 tests** passed in 93.62s (`reviews/S03/evidence/pytest.txt`, `pytest.xml`); `ruff check .`, `ruff format --check .` (124 files) and `mypy` (31 source files) exit 0 (`reviews/S03/evidence/quality-gates.txt`).
- No live model calls, API charges, publishing beyond the repository or external recipients are used.

## Requirements

- Windows PowerShell (verified on Windows) or Linux/macOS.
- Python 3.12+ (verified locally on 3.14.7; container uses Python 3.13).
- [uv](https://docs.astral.sh/uv/) 0.12.17 (pinned in `Dockerfile`).
- PostgreSQL 16+ (verified locally on PostgreSQL 18.6; Compose uses `pgvector/pgvector:1.0.0-pg17`).
- Docker Desktop + Compose v2 — optional, for containerized runs.

## Quick Start: Docker Compose

`.env` is not committed; defaults in `compose.yaml` match `.env.example` (local demo credentials `scout/scout` are not secrets). `down -v` deletes the project volume, so do not run it against a project holding personal data; use the isolated acceptance script below for disposable runs.

```powershell
Copy-Item .env.example .env
docker compose -f compose.yaml -f compose.dev.yaml up -d --build
docker compose -f compose.yaml -f compose.dev.yaml ps
```

`migrate` runs `alembic upgrade head` and exits; `api` and `worker` start after migration succeeds. API and worker share the named `scout-files` volume at `/data/scout` (`SCOUT_STORAGE_DIR=/data/scout` inside containers). The API is published only on `127.0.0.1:${SCOUT_API_PORT:-8087}`. `compose.dev.yaml` additionally publishes PostgreSQL on `127.0.0.1:${SCOUT_DB_PORT:-55432}` for local tests and CLI only; base `compose.yaml` does not publish the database port.

Populate the demo corpus (run twice to observe idempotency):

```powershell
docker compose -f compose.yaml -f compose.dev.yaml run --rm api python -m scout.seed
docker compose -f compose.yaml -f compose.dev.yaml run --rm api python -m scout.seed
docker compose -f compose.yaml -f compose.dev.yaml run --rm api python -m scout.seed --check
```

Stop: `docker compose -f compose.yaml -f compose.dev.yaml down` (volumes `scout-db-data` and `scout-files` are kept; `down -v` removes them).

## Quick Start: Local Windows (Without Docker)

1. Prepare PostgreSQL and the `scout` and `scout_test` databases (role `scout`, password `scout`, or custom URLs in `.env`). A local PostgreSQL 18 cluster can be started separately, for example:

```powershell
$bin = "D:\Program Files\PostgreSQL\18\bin"
$base = "$env:TEMP\scout-pg18"
& "$bin\initdb.exe" -D "$base\data" -U scout --auth=trust --encoding=UTF8 --locale=C
& "$bin\pg_ctl.exe" -D "$base\data" -l "$base\postgres.log" -o "-p 55432 -h 127.0.0.1" -w start
& "$bin\psql.exe" -h 127.0.0.1 -p 55432 -U scout -d postgres -c "CREATE DATABASE scout;"
& "$bin\psql.exe" -h 127.0.0.1 -p 55432 -U scout -d postgres -c "CREATE DATABASE scout_test;"
```

2. Install dependencies, apply migrations, seed the corpus and start the API and worker (two terminals or background jobs):

```powershell
Copy-Item .env.example .env
uv sync --frozen
uv run alembic upgrade head
uv run python -m scout.seed
uv run uvicorn scout.api.main:app --host 127.0.0.1 --port 8087 --no-access-log
uv run python -m scout.worker
```

By default `.env` points to `postgresql+asyncpg://scout:scout@127.0.0.1:55432/scout`, test database `scout_test`, and storage `.local/scout-storage` (Docker Compose uses `/data/scout`). For Alembic the same URL is automatically converted to the synchronous `psycopg` driver. `python -m scout.worker --once` processes one available job plus due cleanup/reconciliation and exits.

## API Checks

All routes live under `/api/v1`. Errors use the envelope `{code, message, retryable, request_id}`; `X-Request-ID` carries the same server-generated identifier.

### S01 routes: health, demo corpus, recorded answer, live mode, delayed source

```powershell
curl.exe -s http://127.0.0.1:8087/api/v1/health/live
curl.exe -s http://127.0.0.1:8087/api/v1/health/ready
curl.exe -s http://127.0.0.1:8087/api/v1/meta
curl.exe -s "http://127.0.0.1:8087/api/v1/demo/corpus?kind=note&limit=100"
curl.exe -s -X POST http://127.0.0.1:8087/api/v1/ask -H "Content-Type: application/json" -d '{"question":"Where do they require experience evaluating RAG and what in my work confirms it?","space_id":null}'
```

The fixture also accepts a localized phrasing defined in `src/scout/corpus/data/prerecorded_answers.v1.json`.

- Empty corpus (before seed): `/api/v1/meta` → `corpus.seeded=false`, `corpus.integrity="empty"`; `/api/v1/demo/corpus` → `items: []`, `pagination.total: 0`; `/ask` with a known question → `409 demo_corpus_unavailable` with no answer.
- Unknown question → `404 demo_fixture_not_found`; invalid UUID → `422 validation_error`; invalid filter/bounds → `422 validation_error`; unknown route → `404 not_found`; wrong method → `405 method_not_allowed`.
- Live mode: start with `$env:SCOUT_MODE = "live"` (or `SCOUT_MODE=live` in Compose). `/health/live` and `/health/ready` → `200`; `/meta` → `200` with `mode:"live"`, `demo_available:false`, `live_available:false`, `model_available:false`; `/ask` with any valid question → `503 live_unavailable`; `/demo/*` → `409 demo_mode_required`.
- Delayed source: start with `$env:SCOUT_DEMO_SOURCE_DELAY_MS = "2000"` and run `uv run python scripts/async_pull_check.py --base-url http://127.0.0.1:8087 --compact`; exit code 0 and JSON timeline confirm API stays responsive during the 2-second pull.

### S02 routes: spaces, sources, versions, dedup, archive, delete

Create a personal workspace (201):

```powershell
$space = (curl.exe -s -X POST http://127.0.0.1:8087/api/v1/spaces -H "Content-Type: application/json" -d '{"title":"Job search","template":"career_intelligence"}' | ConvertFrom-Json)
$space.id
```

List workspaces (empty user has `items: []`, `pagination.total: 0`); invalid `limit`/`offset` → `422`; a foreign owner sees none of your workspaces (`404 workspace_not_found` on direct access).

Import a text source (201; temporary S02 route):

```powershell
curl.exe -s -X POST "http://127.0.0.1:8087/api/v1/spaces/$($space.id)/sources/import-text" -H "Content-Type: application/json" -d '{"kind":"vacancy","title":"Backend Engineer","content":"Requirements: Python.","source_uri":"https://example.invalid/job/1","metadata":{"language":"en"}}'
```

- Validation errors (blank content/title, >300,000 normalized chars, >600,000 raw chars, bad metadata/depth/floats/NUL/surrogates, extra `owner_id` field) → `422 validation_error` without echoing input; body over 2,000,000 bytes → `413 payload_too_large`.
- `POST /api/v1/spaces/{space_id}/sources` is now the final S03 async import (JSON paste or multipart TXT/MD/PDF, `Idempotency-Key`, `202 JobOut`); `/sources/import-text` remains a temporary synchronous compatibility seam.
- List sources: `GET /api/v1/spaces/{space_id}/sources?kind=vacancy&include_archived=false&include_deleted=false&limit=50&offset=0`; empty workspace → `items: []`.
- Source detail: `GET /api/v1/spaces/{space_id}/sources/{source_id}?versions_limit=50&versions_offset=0`; a source linked from another workspace of the same owner → `403 source_not_in_workspace`; unknown/foreign owner → `404 source_not_found`; deleted → `404 source_deleted`.
- Append version: `POST /api/v1/spaces/{space_id}/sources/{source_id}/versions` with `{"content":"New text"}` → `201` with the new current version; archived → `409 source_archived`; concurrent unique-constraint conflict → `409 revision_conflict` (`retryable: true`); deleted → `404 source_deleted`.
- Update flags: `PATCH /api/v1/spaces/{space_id}/sources/{source_id}` with any subset of `{"title":"...","source_uri":null,"excluded":true,"archived":true}`; empty body or `owner_id` → `422`.
- Dedup: `GET /api/v1/spaces/{space_id}/dedup?groups_limit=50&groups_offset=0` returns full-selection counters and paginated exact duplicate groups, each with at most 50 sorted preview `source_ids` and `source_ids_truncated`; `GET /api/v1/spaces/{space_id}/dedup/groups/{content_hash}/sources?kind=vacancy&limit=50&offset=0` pages the remaining source IDs; an absent group → `404 dedup_group_not_found`.
- Delete: `DELETE /api/v1/spaces/{space_id}/sources/{source_id}` or `DELETE /api/v1/sources/{source_id}` → `200 {source_id, deleted_at, already_deleted, purged_versions, purged_contents}`; repeated delete returns `already_deleted: true`; history tombstones are visible through `GET /api/v1/spaces/{space_id}/sources?include_deleted=true` with null title/URI/current version and no content/metadata.
- Forbidden examples: any `/api/v1/spaces/{DEMO_WORKSPACE_ID}/...` request or `DELETE /api/v1/sources/{demo_source_id}` → `403 demo_workspace_read_only`; cross-workspace source reference → `403 source_not_in_workspace`; client-supplied `owner_id` in a body → `422 validation_error`; client `X-Owner-Id` header is ignored.

### S03 routes: async jobs, upload, retry, page map, cleanup

Text paste job (`202 JobOut`; `Idempotency-Key` required):

```powershell
$job = (curl.exe -s -X POST "http://127.0.0.1:8087/api/v1/spaces/$($space.id)/sources" -H "Content-Type: application/json" -H "Idempotency-Key: paste-001" -d '{"kind":"vacancy","title":"Backend Engineer","content":"Requirements: Python.","source_uri":"https://example.invalid/job/2","metadata":{"language":"en"}}' | ConvertFrom-Json)
$job.job_id
```

Multipart TXT/MD/PDF upload (explicit `title` required; filename kept out of DB/API/logs; ≤10 MiB):

```powershell
curl.exe -s -X POST "http://127.0.0.1:8087/api/v1/spaces/$($space.id)/sources" -H "Idempotency-Key: upload-001" -F "kind=vacancy" -F "title=Python Resume PDF" -F "file=@C:\temp\resume.pdf"
```

- Replay with the same `Idempotency-Key` and identical validated body/fields/file hash returns the same `job_id`/`source_id` without duplicate source/job/original; changed body with the same key → `409 idempotency_conflict`; missing/invalid key → `422 validation_error` without echo. Concurrent replay creates one job/source/file.
- `GET /api/v1/jobs/{job_id}` returns `stage`, `attempt`, `max_attempts`, `error_code`, static `reason`, `retryable`, `page_count`, `result_version_id`, `lease_until` and timestamps; foreign/unknown → `404 job_not_found`. `POST /api/v1/jobs/{job_id}/retry` follows the precedence above (`202` queued, `404 source_deleted`, `409 source_archived` or `409 job_not_retryable`).
- Multipart new version: `POST /api/v1/spaces/{space_id}/sources/{source_id}/versions` with `Idempotency-Key` and optional `title`/`metadata` + `file` → `202 JobOut`; previous ready version remains current until the job is `ready`. JSON `{"content":"...","title":"..."}` still returns `201 SourceDetailOut`.
- Source responses include additive `latest_job` (null for tombstones/no jobs); version responses include `page_count` and `page_map` (`{"schema":"scout-page-map-v1","page_count":N,"pages":[{"page":1,"char_start":0,"char_end":...}]}`).
- Status examples: queued job → `stage:"queued"`, `attempt:0`; ready → `stage:"ready"`, `page_count` and `result_version_id`; scanned PDF → `stage:"failed"`, `error_code:"needs_ocr"`, `reason:"PDF has no extractable text; OCR is required"`, `page_count` set, no new version and previous version untouched; corrupted PDF version → `stage:"failed"`, `error_code:"invalid_pdf"`, previous version/content unchanged; archived source with parsed checkpoint → `error_code:"source_archived"` retryable while attempts remain, after unarchive retry resumes from checkpoint; published failure on last attempt or expired attempts exhausted → terminal cleanup and `409 job_not_retryable`.
- Limits/errors: file >10 MiB → `413 file_too_large`; multipart request over 10 MiB + 128 KiB or JSON/DELETE over 2 MB → `413 payload_too_large`; unsupported extension/missing explicit upload title/extra form fields → `422 validation_error`; validation `details` capped at 20 entries without input/key/filename echo; PDF >100 pages, encrypted PDF, >300k normalized chars, empty text/invalid encoding etc map to closed job `error_code`s.
- Delete source: cancels/clears its jobs and enqueues referenced original objects in `storage_cleanup` in the same transaction; worker cleanup removes files idempotently (missing file counts success; unlink failure retains queue row with backoff/last_error_type); tombstone `latest_job` is null. Orphan original and stale `tmp/*.part` reconciliation uses advisory locks plus grace periods.
- Forbidden/empty examples: foreign owner upload → `404 workspace_not_found`; cross-workspace nested version upload/read → `404`/`403` per S02 contract; demo workspace upload/delete → `403 demo_workspace_read_only`; empty workspace source list → `items: []`; upload to archived source → `409 source_archived`; deleted source → `404 source_deleted`.

## Environment Variables

| Variable | Default | Purpose |
|---|---|---|
| `SCOUT_MODE` | `demo` | `demo` or `live`; other values are rejected at startup |
| `SCOUT_OWNER_ID` | `b3f0a1c2-4d5e-4f60-8a7b-9c0d1e2f3a4b` | server-side owner UUID for personal workspaces/sources; passed through Compose |
| `SCOUT_DATABASE_URL` | `postgresql+asyncpg://scout:scout@127.0.0.1:55432/scout` | asyncpg URL for the app, seed and Alembic |
| `SCOUT_TEST_DATABASE_URL` | none | separate test database; required for pytest |
| `SCOUT_DEMO_SOURCE_DELAY_MS` | `0` | synthetic pull delay, integer 0–10000 |
| `SCOUT_LOG_LEVEL` | `INFO` | application log level |
| `SCOUT_STORAGE_DIR` | `.local/scout-storage` | opaque original storage root (Compose uses `/data/scout` on shared `scout-files` volume) |
| `SCOUT_JOB_LEASE_SECONDS` | `30` | worker job lease duration (1–3600) |
| `SCOUT_JOB_MAX_ATTEMPTS` | `3` | stored max attempts/fencing limit per job (1–10) |
| `SCOUT_PARSE_TIMEOUT_SECONDS` | `20` | isolated child parser wall timeout (0–120) |
| `SCOUT_WORKER_POLL_SECONDS` | `1.0` | worker idle poll interval (0.05–60) |
| `SCOUT_ORPHAN_RECONCILE_SECONDS` | `300` | periodic orphan reconciliation interval (0–3600; 0 disables periodic) |
| `SCOUT_STORAGE_ORPHAN_GRACE_SECONDS` | `3600` | minimum age before unreferenced original is reconciled |
| `SCOUT_STORAGE_TMP_GRACE_SECONDS` | `3600` | minimum age before stale `tmp/*.part` is deleted |
| `SCOUT_API_PORT` | `8087` | loopback API port in Compose |
| `SCOUT_DB_PORT` | `55432` | loopback PostgreSQL port in `compose.dev.yaml` |
| `POSTGRES_USER` / `POSTGRES_PASSWORD` / `POSTGRES_DB` | `scout` / `scout` / `scout` | local demo Postgres credentials in Compose |

## Tests and Quality Checks

Tests use only `SCOUT_TEST_DATABASE_URL` (a separate database ending with `_test`; matching the main database is forbidden by a guard in `tests/support.py`; the guard runs before migrations, cleanup and TRUNCATE).

```powershell
uv run ruff check .
uv run ruff format --check .
uv run mypy
uv run pytest
```

Local acceptance (creates a temporary `scout_acceptance_<hex>` database and temporary storage directory on a local PostgreSQL server, runs migration, clean start, two seed runs, demo/live API, S03 worker jobs/upload/scan/corrupt/interrupted replay/cleanup/log checks, the delayed source on real Uvicorn, and drops the temporary database/storage; the main database is untouched):

```powershell
uv run python scripts/acceptance_local.py --evidence-dir reviews/S03/evidence
```

Container acceptance (isolated Compose project `scout_s03_acceptance_<suffix>`, ports 8097/55532, temporary `scout-db-data` and `scout-files` volumes, API + worker; `down -v` touches only that project):

```powershell
uv run python scripts/acceptance_container.py --evidence-dir reviews/S03/evidence
```

Secrets check for local acceptance: set a test password in the connection URLs and `POSTGRES_PASSWORD` (a local cluster using `trust` authentication ignores the value) plus `SCOUT_ACCEPTANCE_SENTINEL`; the script scans all artifacts and records the result in `summary.json` → `secret_leak_check`.

What the **217 tests** cover:
- S01: corpus structure, golden digest, stable UUIDv5 IDs, control documents A / A_copy / B / C, profile evidence boundaries, conflicting note revisions, settings validation, test database guard, double seed, corruption/missing/extra/float/non-object metadata detection, atomic rollback, concurrent first seed, old-schema migration upgrade/downgrade/corrupted-corpus/mid-transfer rollback tests, demo API, corrupted citation variants, live 503/409, async delayed-source responsiveness (positive plus full/partial/mid-blocking adapters), logs privacy and generic 500.
- S02: workspace creation/list/pagination/validation, random UUIDv4 IDs, owner isolation between app instances, client `owner_id` rejection and ignored owner headers (unknown body field names are not echoed in validation details), demo workspace read-only protection for any configured owner (including corrupted-template hardening), cross-workspace source rejection, DB composite FK rejections (owner/workspace/source/content/current version), source import/detail/version atomicity/pagination, archive/exclude/delete/tombstone/purge, batched purge of multiple revisions while keeping shared content, large 33,000-version history purge via array `ANY` with `(workspace_id, content_hash)` index, repeat delete, exact-copy dedup with current-version-only counting, kinds/NFC/CRLF/workspace scope, dedup group pagination and 50-ID preview truncation + group-sources paging, concurrent exact-copy imports (one content row), concurrent version appends (distinct revisions), constraint-specific `revision_conflict` mapping, direct unique constraint tests, concurrent append/delete, append/archive, delete/delete shared copy, import/delete, short delete PATCH/DELETE and DELETE/DELETE races, nested foreign-source access non-blocking check, consistent snapshots for dedup/list/detail/demo list under concurrent delete or first seed, aborted `http.disconnect` body read skipping mutations, direct trigger guards with flags set (active personal versions, demo versions, referenced/demo content), `READ COMMITTED` isolation assertion, bounded query offsets, input/body/metadata limits, 413/422 envelopes without echo, and log privacy.
- S03: migration `0004` empty cycle/populated S02 preservation/downgrade refusal/constraint tests; TXT/MD/PDF parsing CRLF/NFC/emoji/page offsets/empty pages/scan `needs_ocr`/encrypted/too-many-pages/too-long/corrupted XForm warning rejection/checkpoint validation; storage opaque keys/path traversal/read-write-delete/tmp cleanup; API JSON paste and multipart TXT/MD/PDF jobs, explicit title requirement and private filename non-echo, idempotency replay/conflict/concurrent/workspace isolation, upload size/body/delete limits and validation details cap, async version upload keeping previous current and title snapshot, archive/delete rejection; worker claim/process publish with page maps, heartbeat past lease, lock-wait expiry, stale attempt fence, attempts exhausted reaper, version conflict after sync append, source archived retry checkpoint resume and last-attempt terminal cleanup, retry precedence for foreign/deleted/archived, delete during parse, corrupt/missing original after checkpoint, terminal-cleaned job verified by dedup key, same normalized text with different page maps sharing content, cleanup queue unlink failure/backoff/restart, orphan and tmp reconciliation with advisory lock, bounded large-corpus batches and pre-existing cleanup row, per-file `PermissionError` retry/isolation and worker-once queue continuation, storage directory/entry `OSError` isolation, parse child unreadable original `internal_error` and retry requeue/publish, truncated multipart missing closing boundary and fake LF delimiter `422` via parser `on_end`, child spawn `OSError` retryable with next job ready, bool/float page number rejection, storage scan skipping concurrently vanished files, original read `OSError` controlled `internal_error` with next queued job publishing, multipart >2 files/10 fields validation `422`, partial `original_key` indexes and batch reference check, checkpoint format page-limit rejection and forged multi-page TXT reparse, PDF normalized-length boundary including page separators, `DISTINCT ON` latest-job selection with multiple jobs per source, deeply nested JSON/multipart metadata validation (`422`, no recursion 500), parse timeout, content-free logs.

## Architecture

```text
src/scout/
  config.py              SCOUT_* settings including SCOUT_OWNER_ID (pydantic-settings)
  db.py                  asyncpg engine and sessionmaker
  models.py              Workspace, Content, Source, SourceVersion, IngestionJob, StorageCleanup models
  limits.py              input/output/upload/parse limits and metadata/text validation helpers
  demo_state.py          load_demo_documents and full four-table audit_demo_state
  workspaces_service.py  owner/workspace checks, locking, import, versions, patch, delete, dedup
  ingestion.py           job creation/idempotency/request hash, job read/retry, latest_job serialization
  storage.py             opaque original objects, atomic writes, path confinement, scan/delete
  parsing.py             TXT/MD/PDF parsers, page-map schema/validator, checkpoints, error reasons
  parse_child.py         isolated parser child process with pypdf caps/output protocol
  worker.py              claim/lease/heartbeat/fencing, checkpoint, atomic publish, cleanup/reconcile CLI
  seed.py                atomic idempotent demo seed and --check against the new schema
  readiness.py           database check + exact Alembic revision check (ScriptDirectory)
  corpus/
    text.py              NFC, line endings, SHA-256
    ids.py               UUIDv5 demo IDs, LOCAL_OWNER_ID, DEMO_WORKSPACE_ID
    generator.py         loading data/*.json, canonical digest, audit
    fixtures.py          pre-recorded answer model and citation validation
    data/                vacancies.json, profile.json, notes.json, prerecorded_answers.v1.json
  sources/
    adapter.py           adapter protocol and DemoDelayedAdapter (asyncio.sleep)
    tracker.py           PullTracker (active_demo_pulls, pull_started_count)
  api/
    main.py              create_app, exception handlers, storage wiring, router wiring
    middleware.py        pure ASGI request-id/logging + body limits + disconnect/upload handling
    routes.py            /api/v1/health/*, /meta, /demo/*, /ask
    spaces_routes.py     /api/v1/spaces, sources, dedup, delete routes
    jobs_routes.py       async source/version import dispatch, /jobs/{id}, /jobs/{id}/retry
    schemas.py           Pydantic request/response schemas with UTC Z serialization
alembic/                 migrations 0001_s01_scaffold, 0002_s01_metadata_object, 0003_s02_workspaces_versions, 0004_s03_ingestion_jobs
tests/                   pytest + harnesses (Uvicorn, TCP proxy, pull measurement, S02/S03 helpers/tests)
scripts/async_pull_check.py      reproducible responsiveness check with a 2 s delay
scripts/acceptance_local.py      local acceptance run with a temporary database/storage and evidence output
scripts/acceptance_container.py  isolated Compose container acceptance with evidence output
docker/postgres/init/    creating scout_test in the Postgres container
compose.yaml             db (pgvector by digest), migrate, api, worker, shared scout-files volume
compose.dev.yaml         loopback publication of the database for local tests
Dockerfile               python:3.13-slim-bookworm by digest, uv 0.12.17, non-root, /data/scout owned by scout
```

### Data model, provenance and retention

- `workspaces`: `id`, `owner_id`, `title`, `template` (`demo` is bound to `DEMO_WORKSPACE_ID` by a CHECK), timestamps.
- `contents`: natural primary key `(workspace_id, content_hash)`, `normalized_text`, `created_at`; shared by multiple source versions, immutable (UPDATE rejected; DELETE only by cleanup with the `scout.allow_content_delete` flag, personal non-demo workspace, and zero remaining references).
- `sources`: `id`, `workspace_id`, `owner_id`, `kind`, `title` (nullable only for tombstones), `source_uri`, `slug`, `current_version_id` (composite FK to a version of the same source and workspace, `ON DELETE RESTRICT`), `excluded`, `archived_at`, `deleted_at`, timestamps.
- `source_versions`: `id`, `workspace_id`, `source_id`, `content_hash`, `revision`, `title`, `parser_rev`, `metadata` (JSONB object), `corpus_revision`, `synthetic`, `origin`, `page_map` (JSONB object, schema `scout-page-map-v1`), `page_count`, `original_key` (nullable opaque storage key), `created_at`; unique `(source_id, revision)`, unique `(workspace_id, source_id, id)`, composite FKs to source/content in same workspace; UPDATE rejected; DELETE only during controlled cleanup of a tombstoned personal source with `SET LOCAL` flags and matching source ID. Page map lives on the version because identical normalized text can have different source page layouts.
- `ingestion_jobs`: `id` (`job_id`), `workspace_id`, `owner_id`, `source_id`, `operation` (`create_source`/`create_version`), `dedup_key` (scoped SHA-256 of client idempotency key), `request_hash`, `input_kind`, `file_format`, `original_key/sha256/size`, `version_title`, `version_metadata`, `base_version_id`, `result_version_id`, `stage` (`queued/parsing/ready/failed/cancelled`, with `chunking/embedding` reserved for S04), `error_code`, `page_count`, `attempt`, `max_attempts`, `lease_until`, `lease_renewed_at`, `checkpoint`, timestamps. Composite FKs enforce personal workspace/owner/source/base/result integrity; `(stage='parsing') = (lease_until IS NOT NULL)`, parsing attempt>0, `attempt <= max_attempts`, personal-only workspace, unique `(owner_id, workspace_id, operation, dedup_key)`.
- `storage_cleanup`: durable object-deletion queue (`object_key` PK opaque, reason, attempt_count, next_attempt_at, last_attempt_at, last_error_type, timestamps); cleanup workers re-check references under advisory lock and retry with backoff.
- Data retention: active workspace fields remain until workspace deletion (deferred to S10) or backups; content remains while referenced and is purged on last reference removal; versions remain while source is active and are purged on source delete; original files stay for ready version/job audit until source delete or terminal non-retryable failure, then are enqueued in `storage_cleanup` and deleted by the worker; tombstones retain only `id`, `workspace_id`, `owner_id`, `kind`, `deleted_at`, `excluded=true`, `created_at`, `updated_at` (updated_at = deletion time) while title/source_uri/slug/current_version_id/archived_at/metadata/content/original fields are cleared; source delete cancels/clears jobs (no title/metadata/checkpoint/file references) and enqueues all source original keys; orphan/tmp reconciliation uses advisory locks + grace periods; future chunks/vectors/caches/reports (S04+) must register their own cleanup hooks; S07–S09 report snapshots must invalidate/annotate citations when a source is deleted even if another copy of the text exists; logs contain no document content/filename/client values; no automated backups exist in S03 (future backups follow the same retention/purge policy).

### Demo corpus and evidence boundaries

- All demo documents are synthetic and fictional; document responses always include `synthetic: true`, `origin: "synthetic"`, `corpus_revision`; `/ask` adds `simulated: true`, `origin: "prerecorded"`, `model_usage: null`, `fixture_revision`.
- The profile contains only an educational RAG course (`kind: "course"`, `evidence_type: "coursework"`, `commercial: false`) and personal projects, including the TypeScript project; commercial RAG evaluation experience is not confirmed.
- Statistical expectations of the control story (N=3, Python 2/3, required RAG 1/3, preferred RAG 1/3; after excluding B, required RAG 0/2) are not computed in production code; S07 computes them from documents and S08 does not count replay as a model run. S02 `unique_allowed_vacancy_contents` is only a dedup proxy.

## Known Limitations and Next Step

- S03 intentionally has no chunking/embeddings/vector index (S04), search/RAG/questions/runs (S05/S06), requirement extraction/statistical career matrix (S07), evaluation traces (S08), React UI/export (S09) or workspace deletion/backups (S10). Stages `chunking`/`embedding` are reserved in the job check constraint but never set in S03; S04 owns stage uniqueness `(workspace_id, version_id, stage, index_config_id)` separately from S03 HTTP idempotency `dedup_key`.
- No OCR: scanned/empty-text PDFs fail with `needs_ocr` and `page_count`, never publish garbage. PDF text is reading-order extraction only; table structure is not recovered and no such claim is made. Raw-to-normalized offset mapping is limited to normalized text + physical page map (no stored raw byte map).
- `POST /api/v1/spaces/{space_id}/sources/import-text` is a temporary synchronous S02 compatibility route; JSON sync version append remains a compatibility seam. The final async routes are `POST /spaces/{space_id}/sources` and multipart `POST /spaces/{space_id}/sources/{source_id}/versions` with `Idempotency-Key`.
- Owner isolation is a trusted local MVP model: API loopback-bound, no client authentication, `SCOUT_OWNER_ID` server-side configuration; public multi-user deployment requires real authentication.
- Windows lacks POSIX `RLIMIT_AS` for the parser child; parent timeout/output caps, pinned pypdf Configuration budgets, process isolation, and container Linux verification apply (memory usage measured in tests/container). Crash-leftover unreferenced files are removed by advisory-locked orphan/tmp reconciliation with grace periods; source delete cleanup is durable via `storage_cleanup` and runs in the worker.
- No live model is wired: S01–S03 structurally cannot spend money on an API.
- Proposed S04 entry point: versioned chunking (headings/paragraphs, ≤450 tokens, ≤60 overlap), pinned local embedding model + pgvector, index generations with `(workspace_id, version_id, stage, index_config_id)` uniqueness, publish index only after readiness, and reuse `original_key`/page maps for citation offsets.
