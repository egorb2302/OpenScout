Review request for Codex

Project / module / specification revision: Scout / S03 (Parsing and background processing) / specification 0.1 (`Scout-Spec-v0.1.md`)

Review type: design contract

Goal and user-visible behavior:
Scout is a personal research workspace over bounded sources (vacancies, resume, projects, notes). S01 delivered the scaffold and deterministic synthetic demo corpus; S02 delivered personal workspaces, sources, immutable versions, archive/exclude/delete with content purge and exact-content deduplication (verified and pushed at base `13ec4c9`; 160 tests, local 12/12, isolated container 8/8; design and implementation reviews closed with only two medium S02 residual findings recorded for the next release). S03 adds TXT/MD/PDF upload and vacancy text paste, durable ingestion jobs with lease/retry/checkpoints and idempotency, opaque original-file storage outside web-root, exact page maps and normalized offsets, atomic publication of new versions without disturbing the previous ready version, a separate Python worker process, cleanup of files/jobs on source delete, and limits/negative cases. Acceptance: a scanned PDF with no text is marked (`failed`, `needs_ocr`), a corrupted PDF version fails without changing the previous ready version/content/index data, and an interrupted import is replayed after lease expiry or retry without duplicate publication.

Repository, branch, base..head, uncommitted changes if any:
- Repository: `D:\projwcts\OpenScout`, branch `main`.
- Base: `13ec4c9` (S02 verified and pushed to public GitHub).
- S03 implementation has not started. Uncommitted design-only files: `reviews/S03/plan.md` and `reviews/S03/design-request.md`; working tree has no S03 code/migration/tests yet.
- Specification copy: `Scout-Spec-v0.1.md` at repository root, SHA-256 `B4D7CDE709A45BDE9EC466CF3B1A62070FAB692F3B3FACBAE866775406C868DD`.

In-scope paths and interfaces (planned; details in `reviews/S03/plan.md`):
- Data model/migration: `alembic/versions/0004_s03_ingestion_jobs.py`; `src/scout/models.py` new `IngestionJob`, `SourceVersion.page_map/page_count/original_key`; preserve S01/S02 data, safe downgrade refusing when jobs/original files exist, readiness HEAD `0004`.
- Parsing/storage: `src/scout/parsing.py` (TXT/MD/PDF via pinned pure-Python `pypdf`, normalization, page map, error codes, no OCR/table claims), `src/scout/storage.py` (opaque `originals/<hex>` under `SCOUT_STORAGE_DIR` outside web-root, path confinement, atomic writes, delete cleanup).
- Jobs/worker/API: `src/scout/worker.py` (`python -m scout.worker [--once]`), `src/scout/ingestion.py` or `jobs_service.py`, `src/scout/api/*`; final `POST /api/v1/spaces/{space_id}/sources` (JSON text paste or multipart TXT/MD/PDF, required `Idempotency-Key`, `202 JobOut {job_id,...}`, source current_version null until ready); `GET /api/v1/jobs/{job_id}`; `POST /api/v1/jobs/{job_id}/retry`; multipart async new-version upload on `POST /api/v1/spaces/{space_id}/sources/{source_id}/versions` while preserving S02 JSON sync 201; `latest_job` on source responses; `page_count`/`page_map` on version outputs; S02 `/sources/import-text` remains compatibility seam.
- Cleanup/retention: source delete cancels/clears jobs, clears checkpoint/title/metadata/original key, purges versions/content as S02, deletes collected original files after commit; S02 residual fixes: DELETE body limit and validation details cap.
- Config/deploy/docs: `SCOUT_STORAGE_DIR`, `SCOUT_JOB_LEASE_SECONDS`, `SCOUT_WORKER_POLL_SECONDS`; compose shared files volume + worker service; Dockerfile storage dir ownership; pinned pypdf/python-multipart dependencies; README/REVIEW English; `docs/decisions.md` D-044+; `docs/progress.md`; `reviews/S03/evidence/`; `learning/S03/index.md` + `review.md` Russian (practice: trace original citation after newline normalization and exact boundaries; learning stays pending until Egor).

Questions for this design review (see `reviews/S03/plan.md` section 10 for full detail):
1. Schema: `ingestion_jobs` fields/constraints (scoped dedup_key hash, request_hash, original storage metadata, version_title/metadata, stage enum incl reserved chunking/embedding, error_code, page_count, attempt fencing, lease, checkpoint, personal-only CHECK, FKs/indexes, no job delete trigger) and `source_versions` additions (`page_map`, `page_count`, `original_key`) — right for spec entity `ingestion_job: stage, lease_until, attempt, error_code, checkpoint, dedup_key`, S02 immutability/demo protection, S04/S05 seams?
2. Storage/retention: opaque external objects, no filename in DB/logs, job/version key references, DB purge then post-commit file delete, failed job keeps file for retry, crash-orphan risk — safe and sufficient for S03 or what must change?
3. Parsing/page map: TXT/MD UTF-8 normalize with existing `normalize_text`; PDF `pypdf` per physical page 1..N, `needs_ocr` as failed/error_code with page_count, `invalid_pdf`, `pdf_encrypted`, `too_many_pages` >100, `content_too_long` >300k; contiguous offset page-map partition including separators/empty pages; parser_rev strings; no OCR/table structure claims — correct for exact citation boundaries and S04/S05?
4. Lease/fencing/checkpoint/publication: claim `FOR UPDATE SKIP LOCKED`, DB-now leases, attempt increment, parse checkpoint conditional update, publication lock order workspace→source→job→contents sorted, re-check attempt/stage/lease, stale worker safety, source_archived failure keeps parsed checkpoint for retry, source delete cancels/clears and cannot race into publish — deadlock-free and complete?
5. Idempotency: required `Idempotency-Key` 1..128 safe chars, owner/workspace/operation-scoped hashed dedup key, canonical request hash, workspace lock + `uq_ingestion_jobs_idempotency`, replay vs 409, file write under lock / cleanup on failure, concurrent replay one job/source/file — any races or spec mismatch?
6. API: JSON/multipart dispatch on final POST /sources, multipart async versions preserving S02 JSON sync append, 202 JobOut/job_id, GET job reason/retryable fields, retry rules (failed only, source archived/deleted), SourceOut.latest_job, VersionOut.page_count/page_map, DELETE body limit/validation details cap — status codes/shapes and S02 compatibility?
7. Tests/acceptance/learning: migration/constraints, parser/storage units, API/idempotency/limits, worker lease/resume/stale-attempt/cancel races, scan/corrupt previous version preservation, delete files/jobs cleanup, S02 160-test regression, updated local/container acceptance evidence in `reviews/S03/evidence/`, Russian learning packet with citation-trace practice/exercise — missing cases or wrong seams for S04+?

Constraints:
- Specification 0.1 and kickoff constraints: synthetic demo data, offline defaults, stack from spec (Python/FastAPI/Pydantic/SQLAlchemy/Alembic/PostgreSQL; add pypdf/python-multipart only for concrete TXT/MD/PDF upload scenario; no new services beyond the separate Python worker from spec), no live model calls/API charges/deploy/external publishing beyond repo; no credentials/private data.
- OpenCode flow is active: implementation review before pushing main uses real Codex CLI `gpt-6.3-astra` reasoning medium read-only via `D:/Vibecoding/opencode/scripts/codex-review.mjs` (marker only from script); this design contract review is requested before implementation with model `gpt-6.3-astra` read-only.
- Project rules: no comments in code; English technical docs; Russian for Egor learning/README user content; Docker available for container acceptance; learning status pending until Egor.

Commands run, actual outcomes, evidence locations:
- Read `Scout-Spec-v0.1.md` S03 requirements/lines 43/55-57/76/80/219, `reviews/S02/plan.md`, `reviews/S02/design-recheck-02-review.md`, `docs/decisions.md` D-026..D-043, `docs/progress.md`, `README.md`, `REVIEW.md`, current S02 source/tests/migration/config/compose/Dockerfile; checked installed Starlette/FastAPI form API signature; checked Context7 docs for pypdf/PdfReader security limits and python-multipart rename/requirements.
- Inspected current repo: branch `main`, HEAD `13ec4c9`, clean before adding `reviews/S03/plan.md` and this request; S02 evidence shows 160 tests passing, local 12/12, container 8/8. No S03 implementation/tests/migrations/containers have been run; no paid calls/deployments.

Model profile, dataset version, costs, untested paths:
- Demo synthetic corpus `s01-v1`; S03 planned tests use synthetic TXT/MD/PDF fixtures generated in tests; no live model/API costs. All S03 implementation paths are untested until built. Planned dependencies (pypdf, python-multipart) pinned after uv resolution and verified in container.

Open questions and previous findings:
- No S03 findings yet. S02 residual findings F16/F17 (DELETE body limit bypass; validation details flooding) are explicitly included in S03 scope/plan section 4 to close in this release; S02 review history is in `reviews/S02/`.
- Reviewer: please challenge schema/idempotency/lease/fencing/page-map/storage/cleanup/API contracts before implementation and state blockers vs advisory items separately, with concrete file/section references for plan changes. Return severity, concrete failure/fix, remaining risks/missing evidence and verdict per `D:/Vibecoding/opencode/review.md` format.

Read-only review. Do not edit, deploy or contact external recipients.
