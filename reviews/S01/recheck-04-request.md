Review request for Codex

Project / module / specification revision: Scout / S01 (Scaffold and demo corpus) / specification 0.1 (`Scout-Spec-v0.1.md`)

Review type: recheck (fixes for recheck-03 findings)

Goal and user-visible behavior:
S01 scaffold and deterministic synthetic demo corpus. This recheck covers the 1 MEDIUM + 2 LOW findings from `reviews/S01/recheck-03-review.md`: Compose evidence now serializes a recursively masked JSON config object so long wrapped passwords cannot leave fragments; temporary-database cleanup now covers exceptions from admin engine dispose, URL building, and verification engine dispose after creation; `summary.json` `compose_runtime` is derived from the actual Docker probe and user observation is stored separately.

Repository, branch, base..head, uncommitted changes if any:
- Repository: `D:\projwcts\OpenScout`, branch `main`.
- Previous head: `712170d`.
- Current fixed head: `cd1a1a20025ff99d2a0dd1e767cc8b44c88761d9` (`fix(S01): resolve recheck-03 findings for compose JSON masking and cleanup`).
- Fix range: `712170d..cd1a1a2`; full implementation range `5c196c6..cd1a1a2`; staged: none; unstaged: none; untracked: none at request time (this request and recheck-04 outputs are review artifacts added after the head).
- Please inspect files directly at `cd1a1a2`.

Prior recheck-03 findings and how each was resolved:
1. MEDIUM `scripts/acceptance_local.py:233` — sanitizing line-based YAML preserved fragments when a long password was wrapped onto a following line by `docker compose config`.
   - Compose config is now invoked as `docker compose -f compose.yaml config --format json` and `docker compose -f compose.yaml -f compose.dev.yaml config --format json`. The JSON is parsed and recursively masked by `_sanitize_config_json` / `_mask_json_value` BEFORE serialization: any object key matching `SENSITIVE_KEY_PATTERN` (`password`, `secret`, `token`, `api_key`, `*_url`, `*_uri`) becomes `***`; any string containing `://` becomes `***`; list-form strings `KEY=value` with sensitive left side become `KEY=***`; non-sensitive fields (image digest, ports, mode, user, database name) are preserved. Only sanitized objects are saved in `compose.json` (`base_config`, `dev_config`); raw YAML/JSON is never written. Static port checks use the parsed sanitized objects (`db.ports` absent in base; `host_ip 127.0.0.1`, `target 5432`, `published 55432` in dev).
   - Regression test: `tests/test_acceptance_helpers.py::test_sanitize_config_json_masks_long_passwords_before_serialization` uses a 90+ character password split into prefix/middle/suffix fragments in `POSTGRES_PASSWORD`, a database URL, and list-form env; asserts no full secret or any 20-char fragment remains in serialized output, sensitive values are `***`/`POSTGRES_PASSWORD=***`, and non-sensitive values (user, image, mode, ports) are preserved.
   - Live acceptance was run with a generated control password longer than 90 characters containing spaces, both quote kinds, `@`, `:`, `/`, `?`, `#`, `&`, plus URL query overrides `dbname=scout&host=evil.example&port=1` in the main template. Result: exit 0, 11 local checks passed, `secret_leak_check.passed=true`, `secrets_checked=2`, `files_scanned=14`, `leaks=[]`; external scan for the full raw secret, URL-encoded secret, first 20 chars, last 20 chars, and a 30-char middle fragment across `reviews/S01/evidence/` returns no matches. `compose.json` shows `db.environment.POSTGRES_PASSWORD="***"`, `api.environment.SCOUT_DATABASE_URL="***"`, `dev_config.services.db.ports=[{"host_ip":"127.0.0.1","target":5432,"published":"55432",...}]`.
2. LOW `scripts/acceptance_local.py:174` — exception in `engine.dispose()` after successful `CREATE DATABASE` left the temporary database.
   - `_create_acceptance_database` now wraps the whole region after engine creation in one outer `try ... except BaseException`: if `created` is true at any failure point — including admin engine `dispose()`, `_build_database_url`, verification engine creation/connect/dispose, or mismatch — it calls `_drop_acceptance_database(admin_url, database_name)` before re-raising. `created` is set immediately after `CREATE DATABASE` executes.
   - Regression tests: existing fake-engine timeout test plus new `test_create_acceptance_database_drops_temp_database_when_admin_dispose_fails` where the first admin engine's `dispose()` raises `RuntimeError("dispose failed")`; asserts the error propagates, `CREATE DATABASE` and `DROP DATABASE` plus `pg_terminate_backend` were executed via the drop engine, and all engines disposed. Live acceptance still drops the temp DB; local server lists only `scout` and `scout_test`.
3. LOW `scripts/acceptance_local.py:912` / `summary.json` — hardcoded virtualization cause remained in `compose_runtime`.
   - Removed the hardcoded `blocked_untested_due_to_docker_virtualization_error` string. `compose_runtime_status` is initialized to `not_run` and set from the actual Docker probe result (`daemon_reported_version_but_containers_not_started` only if returncode 0 and non-empty stdout; otherwise `daemon_check_did_not_succeed_containers_not_started`); `summary["compose_runtime"]` stores that derived value. User observation is recorded separately via optional `--docker-observation` into `summary["docker_user_observation"]`.
   - Latest evidence: `compose.json` Docker probe `{"returncode": null, "timed_out": true, "stdout_sanitized": "", "stderr_sanitized": ""}`; `summary.json` `compose_runtime` = `daemon_check_did_not_succeed_containers_not_started`, `docker_user_observation` = `"Egor screenshot 2026-12-20: Docker Desktop: Virtualization support not detected"`, separate from the probe result.

Changed paths in `712170d..cd1a1a2`:
- `scripts/acceptance_local.py`, `tests/test_acceptance_helpers.py`, `docs/decisions.md` (D-022), regenerated `reviews/S01/evidence/*`, plus recheck-03 artifacts `reviews/S01/recheck-03-request.md`, `recheck-03-review.md`, `recheck-03-review.log`.

Commands run, actual outcomes, evidence locations:
- Quality gates at head: `uv run ruff check .` exit 0; `uv run ruff format --check .` exit 0 (55 files); `uv run mypy` exit 0 (20 source files); `reviews/S01/evidence/quality-gates.txt`.
- `uv run pytest --junitxml reviews/S01/evidence/pytest.xml`: exit 0, `105 passed in 62.05s`; output `reviews/S01/evidence/pytest.txt`, JUnit `pytest.xml`; new tests are the long-password JSON sanitizer test and admin-dispose temp-DB cleanup test (previous helper tests still pass).
- Acceptance with long (>90 char) special-character control password and `--docker-observation`: exit 0, all 11 local checks passed, secret scan clean; evidence regenerated. Delayed-source timeline from the clean acceptance run: 124 active samples, detection 39.594 ms, active span 29.806–2026.740 ms, pull completed 2041.157 ms, max active non-meta probe 9.099 ms, all tightened criteria passed. Local server lists only `scout` and `scout_test`.
- Spec copy SHA-256 unchanged `b4d7cde709a45bde9ec466cf3b1a62070fab692f3b3facbae866775406c868dd`; `uv.lock` SHA-256 unchanged `6ac498abdbaff2b1b1af0a1a260c38bbaaa820ad0c466daf33d612e43a6f5c5d`.
- Docker runtime remains blocked/unverified: Compose static JSON configs exit 0 (sanitized in `compose.json`); container image build/up, healthchecks, container seed, restart with persisted volume, and Linux/Python 3.13/Postgres 17 runtime remain untested known gaps. Learning packet is prepared after this recheck passes.

Acceptance checks to verify in recheck-04:
- Confirm `docker compose config --format json` path masks long passwords with spaces/quotes/line-wrapping entirely before serialization; reproduce the 70-char password case and check no fragments in `compose.json`.
- Confirm `_create_acceptance_database` drops the temp DB on admin `dispose()` failure (and any post-create exception), and that earlier safeguards (name regex, loopback check, URL override removal, `current_database()` verification) remain intact.
- Confirm `summary.json` derives `compose_runtime` from the Docker probe and stores user observation separately; no hardcoded virtualization claim in generated artifacts.
- Confirm all prior fixes remain intact and report any remaining findings or verdict; known gaps (Docker runtime/container build/healthchecks/persisted volume, target Linux/Python 3.13/Postgres 17; learning packet prepared after successful recheck) separately.

Read-only review. Do not edit, deploy or contact external recipients.
Return severity, file:line, concrete failure and fix per finding.
List remaining risks and missing evidence separately.
