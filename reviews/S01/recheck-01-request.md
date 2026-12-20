Review request for Codex

Project / module / specification revision: Scout / S01 (Scaffold and demo corpus) / specification 0.1 (`Scout-Spec-v0.1.md`)

Review type: recheck (fixes for implementation review findings)

Goal and user-visible behavior:
S01 scaffold and deterministic synthetic demo corpus as previously reviewed, with all findings from `reviews/S01/implementation-review.md` fixed: non-object JSONB metadata is detected rather than coerced; float/uncanonicalizable metadata is reported as corpus mismatch without crashing; fixture revision is validated before replay; readiness classifies only exact registered revision strings; pull verifies the acknowledged source ID; the async responsiveness harness checks every request (including `/meta`) and completion-to-completion intervals strictly under 500 ms with a mid-pull blocking negative test; the local acceptance script uses a temporary loopback database and sanitizes/secret-scans evidence. Learning packet is prepared after this recheck passes; only Egor marks learning complete.

Repository, branch, base..head, uncommitted changes if any:
- Repository: `D:\projwcts\OpenScout`, branch `main`.
- Previous reviewed head: `6077fd4`.
- Current fixed head: `4a5c13c3e0e1ce0c71e9f61a7ef18fd236bd94a3` (`fix(S01): resolve implementation review findings`).
- Fix range: `6077fd4..4a5c13c`; staged: none; unstaged: none; untracked: none at request time (this request and recheck outputs are review artifacts added after the head).
- Full implementation range remains `5c196c6..4a5c13c`. Please inspect the files directly at `4a5c13c`.

Prior findings and how each was resolved:
1. HIGH `src/scout/models.py:73` — `dict(row.doc_metadata)` coerced a JSON array of pairs into a matching dict.
   - `models.py`: `doc_metadata` is untyped at ORM level; `document_from_row` only converts to dict when `isinstance(raw_metadata, dict)`, otherwise preserves raw JSON value.
   - `generator.py`: `CorpusDocument.metadata` widened; audit adds `metadata_type_invalid:<slug>` for non-object metadata, and digest comparison fails; canonical JSON itself is unchanged.
   - Migration `0001_s01_scaffold.py` and `models.py`: CHECK `jsonb_typeof(metadata) = 'object'` (`ck_demo_documents_metadata_object`).
   - Regression tests: `tests/test_seed_db.py::test_metadata_object_constraint_blocks_array`, `test_metadata_array_corruption_is_detected` (drops constraint, stores array of original key/value pairs, asserts `metadata_type_invalid`, `metadata_mismatch`, `seed` mismatch without overwrite), plus `tests/test_corpus_unit.py::test_audit_rejects_non_object_and_float_metadata`.
2. HIGH `tests/support.py:484` — `/meta` duration was excluded and gap was measured to next request start; 700 ms blocking inside `/meta` could pass.
   - `tests/support.py::measure_pull_responsiveness`: every sample (including `kind == "meta"`) must have status 200 and `duration_ms < max_probe_ms`; detection and first-sample limits are strict `< 500 ms`; gaps are now completion-to-completion over all active-window samples (ordered by `end_offset_ms`) plus tail to pull completion, all strictly `< 500 ms`.
   - Regression tests: `tests/test_async_responsiveness.py::test_measurement_rejects_blocking_adapters` adds `MidBlockingAdapter` (`await asyncio.sleep(0.6)`, blocking `time.sleep(0.7)`, `await asyncio.sleep(0.7)`) and asserts failure via `probe_slow` or `responsiveness_gap`. Positive real-Uvicorn test and full/partial blocking negative tests still pass.
   - Updated acceptance timeline (`reviews/S01/evidence/delayed-source.json`): detection 42.958 ms, pull client elapsed 2028.201 ms, 124 active samples, max active non-meta probe 8.013 ms, active span 31.992–2005.394 ms, pull completed 2028.201 ms; all tightened criteria pass.
3. HIGH `scripts/acceptance_local.py:98` — `--reset-main` could drop any reachable `scout` database.
   - Removed `--reset-main` and destructive reset code. `_create_acceptance_database` verifies template host is loopback and `host(inet_server_addr())` is loopback or local, then creates a unique temporary `scout_acceptance_<8hex>` database, runs migration/seed/API against it, and drops it in `finally` after terminating only its backends. No connection to or mutation of existing `scout` database. After the run only `scout` and `scout_test` remain on the local server.
4. MEDIUM `src/scout/corpus/generator.py:222` — float in stored JSONB metadata raised `ValueError` while computing digest; seed returned `seed_failed`/500.
   - `audit_corpus` wraps actual digest computation in `try/except (TypeError, ValueError)`, sets `actual_digest: None`, appends `actual_digest_uncomputable`, and marks integrity `mismatch`; seed returns `corpus_mismatch`, `/meta` returns 200 with mismatch and `actual_digest: null`, `/ask` returns 409 without answer.
   - Regression tests: `tests/test_seed_db.py::test_seed_detects_float_metadata_without_crashing`; `tests/test_api_demo.py::test_float_metadata_corruption_returns_409_and_mismatch_meta`; unit test above.
5. MEDIUM `src/scout/corpus/fixtures.py:81` — `validate_fixture` did not check `fixture_revision`.
   - `fixtures.py::validate_fixture` now appends `fixture_revision_mismatch` when `bundle.fixture_revision != FIXTURE_REVISION`; `/ask` returns 409 without answer.
   - Regression tests: `tests/test_corpus_unit.py::test_validate_fixture_rejects_wrong_fixture_revision`; `tests/test_api_demo.py` adds `"wrong_fixture_revision"` to corrupted-fixture 409 matrix (now 13 variants).
6. MEDIUM `src/scout/readiness.py:35` — Alembic allowed abbreviated identifiers and treated `0001` as `behind`.
   - `_classify_migration_version` now compares stored string to exact head revision and exact `item.revision` values from `script.iterate_revisions(head, "base")`; any unrecognized abbreviation is `unknown`.
   - Regression test: `tests/test_readiness.py::test_abbreviated_revision_is_unknown_not_behind` (stored `0001` → 503 checks migrations `unknown`); genuine two-revision chain `behind` test still passes.
7. MEDIUM `scripts/acceptance_local.py:243` — evidence stored full connection URLs and expanded Compose config with substituted passwords.
   - Script now stores only sanitized endpoint fields (`host`, `port`, `database`; no user/password/URL) and sanitized Compose config (`POSTGRES_PASSWORD: ***`, URL passwords `://user:***@`); summary no longer contains database URLs.
   - `_secret_candidates` + `_scan_evidence_for_secrets` scan all evidence files and the summary payload; `summary.json` includes `secret_leak_check`. Acceptance was run with a control sentinel password in both connection URLs and `POSTGRES_PASSWORD` plus `SCOUT_ACCEPTANCE_SENTINEL`; result: `secrets_checked: 1`, `files_scanned: 14`, `leaks: []`, external scan confirms sentinel absent from `reviews/S01/evidence/`. `compose.json` shows only redacted values.
8. LOW `src/scout/api/routes.py:232` — pull ignored `ack.source_id`.
   - Route now raises `500 internal_error` when `ack.source_id != source_id` (or hash/unchanged mismatch), message "Source pull acknowledgement did not match the requested source.".
   - Regression test: `tests/test_api_demo.py::test_pull_rejects_wrong_source_ack` (adapter returns a random source ID with the correct content hash → 500 envelope).

Changed paths in `6077fd4..4a5c13c`:
- `src/scout/models.py`, `alembic/versions/0001_s01_scaffold.py`, `src/scout/corpus/generator.py`, `src/scout/corpus/fixtures.py`, `src/scout/readiness.py`, `src/scout/api/routes.py`.
- `tests/support.py`, `tests/test_corpus_unit.py`, `tests/test_seed_db.py`, `tests/test_readiness.py`, `tests/test_api_demo.py`, `tests/test_async_responsiveness.py`.
- `scripts/acceptance_local.py`, `README.md`, `docs/decisions.md` (D-019), `reviews/S01/evidence/*` regenerated, plus review artifacts `reviews/S01/implementation-request.md`, `implementation-review.md`, `implementation-review.log`.

Commands run, actual outcomes, evidence locations:
- Quality gates after fixes: `uv run ruff check .` exit 0; `uv run ruff format --check .` exit 0 (47 files); `uv run mypy` exit 0 (20 source files); recorded in `reviews/S01/evidence/quality-gates.txt`.
- `uv run pytest --junitxml reviews/S01/evidence/pytest.xml`: exit 0, `92 passed in 57.97s` (10 new tests: non-object/float metadata, object constraint, array corruption, fixture revision unit + API, abbreviated revision, wrong source ack, mid-pull blocking, float metadata API, plus fixture param); output `reviews/S01/evidence/pytest.txt`, JUnit `pytest.xml`. Tests ran against separate `scout_test` DB on local PostgreSQL 18.6 with test-DB guard.
- Acceptance with control sentinel password: `uv run python scripts/acceptance_local.py --evidence-dir reviews/S01/evidence` (env URLs and `POSTGRES_PASSWORD` used sentinel, `SCOUT_ACCEPTANCE_SENTINEL` set same; local cluster trust auth ignores password value): exit 0, all 11 local checks passed, `secret_leak_check.passed=true`, `secrets_checked=1`, `files_scanned=14`, `leaks=[]`. Evidence: `reviews/S01/evidence/summary.json`, `migration.json`, `compose.json`, `seed-runs.json`, `demo-responses.json`, `delayed-source.json`, `live-mode.json`, `log-privacy.json`, logs. Temporary acceptance database was dropped; local server now lists only `scout` and `scout_test`. External `Select-String` scan for sentinel across `reviews/S01/evidence/` returns no matches.
- Spec copy SHA-256 unchanged `b4d7cde709a45bde9ec466cf3b1a62070fab692f3b3facbae866775406c868dd`; uv.lock SHA-256 unchanged `6ac498abdbaff2b1b1af0a1a260c38bbaaa820ad0c466daf33d612e43a6f5c5d`.
- Docker runtime still blocked/unverified on this machine: Docker Desktop fails to start with "Virtualization support not detected"; `docker compose config` for base and dev exits 0 (sanitized outputs in `compose.json`). Container image build/up, healthchecks, container seed, restart with persisted volume, and Linux/Python 3.13/PostgreSQL 17 runtime remain untested known gaps.

Acceptance checks and negative cases to verify in recheck:
- Confirm each of the 8 prior findings is closed by inspecting the exact code/test above; rerun the specific pure-function reproductions you used previously (metadata array/float, fixture revision, abbreviated `0001`, mid-pull blocking, secret scan).
- Check that new CHECK constraint matches migration/model and does not break seed; that array/float corruption tests restore schema/trigger cleanly for following tests; that acceptance cleanup cannot target arbitrary DB names (regex `scout_acceptance_[0-9a-f]{8}` only) and refuses non-loopback PostgreSQL; that sanitized config contains no unredacted password or URL credential; that tightened measurement cannot false-pass a mid-pull block or false-fail normal async sleep.
- Known gaps unchanged: Docker runtime/build/healthchecks/persisted volume, target Linux/Python 3.13/Postgres 17 environment; learning packet not yet present (prepared after recheck).

Read-only review. Do not edit, deploy or contact external recipients.
Return severity, file:line, concrete failure and fix per finding.
List remaining risks and missing evidence separately.
