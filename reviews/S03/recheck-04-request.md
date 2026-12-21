Review request for Codex — S03 fix recheck-04

Project / module / specification revision: Scout / S03 (Parsing and background processing) / specification 0.1 (`Scout-Spec-v0.1.md`, SHA-256 `B4D7CDE709A45BDE9EC466CF3B1A62070FAB692F3B3FACBAE866775406C868DD`)

Review type: implementation fix recheck

Goal and user-visible behavior:
S03 adds TXT/MD/PDF upload and vacancy text paste as durable ingestion jobs with idempotency, opaque original storage outside web-root, isolated PDF parser child, page maps with exact normalized offsets, separate worker with lease/heartbeat/retry/checkpoint/fencing, atomic version publication, durable cleanup queue and orphan reconciliation, migration `0004_s03_ingestion_jobs`, S02 residual fixes, tests/evidence/docs and a Russian learning packet. Binding contract: `reviews/S03/plan.md` (revision 4) and `docs/decisions.md` D-044…D-062; design contract accepted by `reviews/S03/design-recheck-03-review.md` (ship, 0 critical/high).

Repository, branch, base..head, uncommitted changes if any:
- Repository: `D:\projwcts\OpenScout`, branch `main`.
- Base of S03 range: `13ec4c9` (verified S02).
- Previously reviewed fix commit: `e27c7381e8b05c43f673120a567edfec21f8d7f4`; report `reviews/S03/recheck-03-review.md` (verdict ship: 0 critical/high, 3 medium advisories F1–F3).
- Fix commit: `2d6d32379a529ae0f6544e07b30d715d544e04af` (`fix(S03): address fix recheck-03 advisories`).
- Head under review: the commit containing this request file (one commit after `2d6d323`, adding only this review request; code/tests/evidence/docs are exactly `2d6d323`). Please inspect files at this head and the diff from `13ec4c9`.
- Working tree contains review artifacts only (`reviews/S03/recheck-04-request.md` and later outputs).

Findings from `reviews/S03/recheck-03-review.md` and fixes to verify:
- **F1/F2 MEDIUM `src/scout/api/jobs_routes.py:101-102`** — naive raw-body boundary scan accepted a closing delimiter after a lone LF inside file content (allowing a truncated metadata part to be dropped while creating a job), and copied the entire body suffix for every false delimiter (quadratic work on the event loop). Fix: removed raw-body boundary helpers; `_parse_form` now streams `request.stream()` through `aclosing` and `_CompleteMultiPartParser(MultiPartParser)` which overrides `on_end` (sets `completed=True`) and raises `MultiPartException` after `parse()` when the parser did not reach a real final boundary, closing parsed `UploadFile` handles first. Max files/fields/part size are unchanged; incomplete multipart still maps to `422 validation_error`. Test added: `test_truncated_multipart_missing_closing_boundary_rejected` covers both a body missing the closing boundary and a body whose file content contains `\n--boundary--\n` followed by a truncated metadata field, asserting 422 `validation_error`, zero jobs and zero stored originals.
- **F3 MEDIUM `src/scout/worker.py:109`** — `OSError` from launching the parse child terminated the worker and left the job in `parsing` until lease expiry. Fix: `_run_parse_child` catches `OSError` from `asyncio.create_subprocess_exec` and returns `("error", ParsingError("internal_error"))`, which follows the controlled retryable failure path through `_fail_claimed_job`. Test added: `test_parse_launch_error_is_retryable_and_next_job_publishes` makes the first subprocess spawn raise `OSError`, asserts first job failed `internal_error` retryable and the next queued job publishes `ready`.
- Docs/evidence updated: `docs/decisions.md` D-062 and status note, `docs/progress.md`, `README.md`, `REVIEW.md`, `learning/S03/index.md`, `learning/S03/review.md`, `reviews/S03/evidence/` regenerated.

Commands run after fixes, actual outcomes, evidence locations:
- Local PostgreSQL 18.6 separate `scout_test` database: `uv run pytest -q --junitxml=reviews/S03/evidence/pytest.xml` exit 0, **217 tests**, 0 failures/errors/skipped, 93.619 s (`reviews/S03/evidence/pytest.txt`, `pytest.xml`).
- `uv run ruff check .` exit 0, `uv run ruff format --check .` exit 0 (124 files), `uv run mypy` exit 0 (31 source files); `reviews/S03/evidence/quality-gates.txt`.
- `uv run python scripts/acceptance_local.py --evidence-dir reviews/S03/evidence` exit 0, 15/15 checks, secret scan clean; `uv run python scripts/acceptance_container.py --evidence-dir reviews/S03/evidence` exit 0, 9/9 checks in isolated project `scout_s03_acceptance_<suffix>` with ports 8097/55532, temporary db + `scout-files` volumes, API+worker, cleanup only its own project.
- No live model calls, API charges, deploys, external publishing, or external recipients. Synthetic corpus `s01-v1`; costs $0; learning status remains `pending`.

Acceptance checks and negative cases to verify in code:
- All S03 acceptance requirements remain: scan without text `needs_ocr` with `page_count`, corrupt PDF `invalid_pdf` preserving previous current version/content/page map and enqueuing original cleanup; interrupted import checkpoint replay with expired lease and original size/SHA-256 recheck; stale attempt fencing/heartbeat/max-attempts; base-version conflict; atomic publication rollback; idempotent JSON/multipart creation and retry precedence; durable cleanup/orphan reconciliation; migration `0004`/downgrade safety; content-free logs; S02 compatibility.
- Pay special attention to regression risk in the fixes: custom parser preserves Starlette limits and raises `MultiPartException` mapped to 422, closes uploaded handles on incomplete body and accepts all valid multipart bodies; no body suffix copies remain; parse child spawn `OSError` is retryable `internal_error` and does not skip remaining queued jobs; docs/evidence match actual outcomes and learning stays `pending`.

Read-only review. Do not edit, deploy or contact external recipients.
Return severity, file:line, concrete failure and fix per finding.
List remaining risks and missing evidence separately.
