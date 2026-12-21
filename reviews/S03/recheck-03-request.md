Review request for Codex — S03 fix recheck-03

Project / module / specification revision: Scout / S03 (Parsing and background processing) / specification 0.1 (`Scout-Spec-v0.1.md`, SHA-256 `B4D7CDE709A45BDE9EC466CF3B1A62070FAB692F3B3FACBAE866775406C868DD`)

Review type: implementation fix recheck

Goal and user-visible behavior:
S03 adds TXT/MD/PDF upload and vacancy text paste as durable ingestion jobs with idempotency, opaque original storage outside web-root, isolated PDF parser child, page maps with exact normalized offsets, separate worker with lease/heartbeat/retry/checkpoint/fencing, atomic version publication, durable cleanup queue and orphan reconciliation, migration `0004_s03_ingestion_jobs`, S02 residual fixes, tests/evidence/docs and a Russian learning packet. Binding contract: `reviews/S03/plan.md` (revision 4) and `docs/decisions.md` D-044…D-061; design contract accepted by `reviews/S03/design-recheck-03-review.md` (ship, 0 critical/high).

Repository, branch, base..head, uncommitted changes if any:
- Repository: `D:\projwcts\OpenScout`, branch `main`.
- Base of S03 range: `13ec4c9` (verified S02).
- Previously reviewed fix commit: `f188511549545da4628b62c500912fa0a3f3c787`; report `reviews/S03/recheck-02-review.md` (fix-first: 0 critical, 1 HIGH, 2 MEDIUM, 1 LOW, F1–F4).
- Fix commit: `6ba377b7233158f20e4ce0d0f1b6716b14f9a0d3` (`fix(S03): address fix recheck-02 findings`).
- Head under review: the commit containing this request file (one commit after `6ba377b`, adding only this review request; code/tests/evidence/docs are exactly `6ba377b`). Please inspect files at this head and the diff from `13ec4c9`.
- Working tree contains review artifacts only (`reviews/S03/recheck-03-request.md` and later outputs).

Findings from `reviews/S03/recheck-02-review.md` and fixes to verify:
- **F1 HIGH `src/scout/storage.py:127`** — `PermissionError` while traversing `originals` or `tmp` directories aborted reconciliation before queue processing and repeated after restart. Fix: both `scan_original_keys` and `scan_temp_files` now catch `OSError` around directory `is_dir()`/`iterdir()` (returning empty when the directory cannot be read) and per entry around `is_file()`/`stat()` (skipping that entry), preserving sorted results for readable entries. Tests added: `test_storage_scan_isolates_permission_errors` (entry `PermissionError` skipped for originals and tmp; tmp `iterdir()` `PermissionError` returns empty) and `test_worker_once_processes_job_when_storage_entry_unreadable` (`run_worker_once` processes a queued job to `ready` while an unreadable stale temp remains).
- **F2 MEDIUM `src/scout/parse_child.py:40`** — transient read `OSError` after parent SHA check was mapped to terminal `original_missing`, causing irreversible cleanup and no retry. Fix: `parse_child` maps only `FileNotFoundError` to `original_missing`; any other `OSError` returns `internal_error`, which is retryable in the worker. Tests added: `test_parse_child_unreadable_original_is_internal_error` (subprocess with directory path returns `internal_error`; missing path returns `original_missing`) and `test_parse_internal_error_is_retryable_and_retry_publishes` (first child call returns `internal_error`; job failed retryable with original preserved; `POST /jobs/{id}/retry` 202; second attempt publishes `ready`).
- **F3 MEDIUM `src/scout/api/jobs_routes.py:79`** — multipart parser accepted a body missing the closing boundary and silently dropped a truncated last `metadata` field, allowing job creation. Fix: `_parse_form` reads the cached request body, extracts the boundary from Content-Type (`_multipart_boundary`, supporting quoted boundary), and requires a closing boundary line (`_has_closing_boundary`, line-start `--boundary--` followed by CRLF/LF/EOF or epilogue) before `request.form()`, returning `422 validation_error` for truncated multipart. Test added: `test_truncated_multipart_missing_closing_boundary_rejected` sends complete kind/title/file parts plus a truncated metadata field without closing boundary and asserts 422 `validation_error`, zero jobs and zero stored files.
- **F4 LOW `src/scout/parsing.py:120`** — page map page number accepted `true` and `1.0` equal to index 1. Fix: `validate_page_map` requires `type(page_number) is int` before comparing to index; `test_page_map_validator_rejects_bad_maps` adds `page: true` and `page: 1.0` bad maps.
- Docs/evidence updated: `docs/decisions.md` D-061 and status note, `docs/progress.md`, `README.md`, `REVIEW.md`, `learning/S03/index.md`, `learning/S03/review.md`, `reviews/S03/evidence/` regenerated.

Commands run after fixes, actual outcomes, evidence locations:
- Local PostgreSQL 18.6 separate `scout_test` database: `uv run pytest -q --junitxml=reviews/S03/evidence/pytest.xml` exit 0, **216 tests**, 0 failures/errors/skipped, 91.652 s (`reviews/S03/evidence/pytest.txt`, `pytest.xml`).
- `uv run ruff check .` exit 0, `uv run ruff format --check .` exit 0 (122 files), `uv run mypy` exit 0 (31 source files); `reviews/S03/evidence/quality-gates.txt`.
- `uv run python scripts/acceptance_local.py --evidence-dir reviews/S03/evidence` exit 0, 15/15 checks, secret scan clean; `uv run python scripts/acceptance_container.py --evidence-dir reviews/S03/evidence` exit 0, 9/9 checks in isolated project `scout_s03_acceptance_<suffix>` with ports 8097/55532, temporary db + `scout-files` volumes, API+worker, cleanup only its own project.
- No live model calls, API charges, deploys, external publishing, or external recipients. Synthetic corpus `s01-v1`; costs $0; learning status remains `pending`.

Acceptance checks and negative cases to verify in code:
- All S03 acceptance requirements remain: scan without text `needs_ocr` with `page_count`, corrupt PDF `invalid_pdf` preserving previous current version/content/page map and enqueuing original cleanup; interrupted import checkpoint replay with expired lease and original size/SHA-256 recheck; stale attempt fencing/heartbeat/max-attempts; base-version conflict; atomic publication rollback; idempotent JSON/multipart creation and retry precedence; durable cleanup/orphan reconciliation; migration `0004`/downgrade safety; content-free logs; S02 compatibility.
- Pay special attention to regression risk in the fixes: scanner `OSError` isolation preserves sorted keys and does not swallow non-OS errors; parse child `internal_error` reaches retryable worker path and last-attempt terminal cleanup still applies when `attempt == max_attempts`; multipart boundary parsing covers normal/quoted boundaries and rejects truncated/missing-boundary bodies without breaking valid uploads; page-number type check rejects bool/float while accepting real ints; docs/evidence match actual outcomes and learning stays `pending`.

Read-only review. Do not edit, deploy or contact external recipients.
Return severity, file:line, concrete failure and fix per finding.
List remaining risks and missing evidence separately.
