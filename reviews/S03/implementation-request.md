Review request for Codex — S03 implementation

Project / module / specification revision: Scout / S03 (Parsing and background processing) / specification 0.1 (`Scout-Spec-v0.1.md`, SHA-256 `B4D7CDE709A45BDE9EC466CF3B1A62070FAB692F3B3FACBAE866775406C868DD`)

Review type: implementation

Goal and user-visible behavior:
S03 adds TXT/MD/PDF upload and vacancy text paste as durable ingestion jobs with idempotency, opaque original storage outside web-root, isolated PDF parser child, page maps with exact normalized offsets, separate worker with lease/heartbeat/retry/checkpoint/fencing, atomic version publication, durable cleanup queue and orphan reconciliation, migration `0004_s03_ingestion_jobs`, S02 residual fixes, tests/evidence/docs and a Russian learning packet. Binding contract: `reviews/S03/plan.md` (revision 4) and `docs/decisions.md` D-044…D-058; design contract accepted by `reviews/S03/design-recheck-03-review.md` (ship, 0 critical/high).

Repository, branch, base..head, uncommitted changes if any:
- Repository: `D:\projwcts\OpenScout`, branch `main`.
- Base: `13ec4c9` (verified S02).
- Reviewed implementation revision: `a8d13cbe24c72dd6209d56324e55c5c2da2ca851` (`feat(S03): parsing, ingestion jobs, worker, storage and page maps`).
- Diff: `13ec4c9..a8d13cb`. Review artifacts and fix batch are separate from this revision.
- Review was run read-only with `D:/Vibecoding/opencode/scripts/codex-review.mjs --repo D:/projwcts/OpenScout --sha a8d13cbe24c72dd6209d56324e55c5c2da2ca851 --stage site-mocks --base 13ec4c9`; raw report `.local/opencode/codex-report-a8d13cbe24c7.md`, copied to `reviews/S03/implementation-review.md`.

In-scope paths and interfaces:
- Data model/DB: `src/scout/models.py` (`IngestionJob`, `StorageCleanup`, `SourceVersion.page_map/page_count/original_key`), `alembic/versions/0004_s03_ingestion_jobs.py`.
- Storage/parsing: `src/scout/storage.py`, `src/scout/parsing.py`, `src/scout/parse_child.py`.
- Jobs/worker/API: `src/scout/ingestion.py`, `src/scout/worker.py`, `src/scout/api/jobs_routes.py`, `src/scout/api/{main,middleware,schemas,spaces_routes}.py`, `src/scout/workspaces_service.py` (job-aware delete/cleanup and latest_job/page_map), `src/scout/config.py`, `src/scout/limits.py`, `src/scout/errors.py`.
- Config/deploy: `pyproject.toml`, `uv.lock`, `.env.example`, `compose.yaml`, `Dockerfile`.
- Tests/acceptance/evidence: `tests/s03_support.py`, `tests/test_s03_{parser,jobs,api,worker,migration}.py`, adapted `tests/support.py`, `tests/s02_support.py`, `tests/test_readiness.py`, `scripts/acceptance_local.py`, `scripts/acceptance_container.py`, `reviews/S03/evidence/`.
- Documentation/learning: `README.md`, `REVIEW.md`, `docs/decisions.md`, `docs/progress.md`, `learning/S03/index.md`, `learning/S03/review.md`, S02 learning snapshots.

Acceptance checks and negative cases verified in code:
- Scan without text fails `needs_ocr` with physical `page_count` and no publication; corrupted PDF (including corrupt XForm after a readable page) fails `invalid_pdf` without changing the previous current version/content/page map; terminal cleanup enqueues the original.
- Interrupted import after checkpoint and expired lease is reclaimed with incremented attempt and publishes from the validated checkpoint without re-parsing; original size/SHA-256 rechecked before publication; corrupted/missing original fails preserving previous version; stale attempt cannot publish/fail/mutate; heartbeat renews only active lease; attempts exhausted reaped terminally.
- Idempotency key validation/no echo, scoped hashed dedup key, canonical request hash including source_id for append, workspace lock + unique constraint, concurrent replay one job/file, `409 idempotency_conflict`, undefined COMMIT verification by dedup key then separate file ownership check.
- Page map schema `scout-page-map-v1` contiguous half-open code-point partition, empty pages zero-length, PDF separator owned by preceding page; normalized citation boundaries in learning packet with unsolved practice.

Commands run at reviewed revision, actual outcomes, evidence locations:
- Local PostgreSQL 18.6 separate `scout_test` database: 200 tests passed in 244.98 s (`reviews/S03/evidence/pytest.txt`, `pytest.xml` at that revision; regenerated after fixes).
- `uv run ruff check .`, `uv run ruff format --check .` (115 files), `uv run mypy` (31 source files) exit 0 (`reviews/S03/evidence/quality-gates.txt`).
- `uv run python scripts/acceptance_local.py --evidence-dir reviews/S03/evidence` passed 15/15 checks; isolated container acceptance `uv run python scripts/acceptance_container.py --evidence-dir reviews/S03/evidence` passed 9/9 checks in `scout_s03_acceptance_<suffix>` with API+worker and shared storage volume.
- No live model calls, API charges, deploys, external publishing or external recipients; synthetic fixtures only; learning status remains `pending`.

Open questions and previous findings:
- Design history: `design-review.md` FAIL 4H+7M+2L, `design-recheck-review.md` FAIL 3H+3M, `design-recheck-02-review.md` FAIL 1H+2M, `design-recheck-03-review.md` ship (0 critical/high).
- Outcome of this implementation review: fix-first (0 critical, 1 HIGH, 3 MEDIUM, 1 LOW, F1–F5), fixed in D-059; recheck request is `reviews/S03/recheck-01-request.md` and final marker is `.local/opencode/review-<sha12>.md`.

Read-only review. Do not edit, deploy or contact external recipients.
Return severity, file:line, concrete failure and fix per finding.
List remaining risks and missing evidence separately.
