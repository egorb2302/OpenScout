Review request for Codex

Project / module / specification revision: Scout / S01 (Scaffold and demo corpus) / specification 0.1 (`Scout-Spec-v0.1.md`)

Review type: recheck (fixes for recheck-02 findings)

Goal and user-visible behavior:
S01 scaffold and deterministic synthetic demo corpus. This recheck covers the 1 MEDIUM + 1 LOW findings from `reviews/S01/recheck-02-review.md` plus its evidence note about the Docker probe: YAML-key-based config sanitization for URL/password values containing spaces and both quote styles, guaranteed temporary-database cleanup if connection verification raises, and `compose.json` now records the actual `docker info --format` subprocess outcome rather than a hardcoded message.

Repository, branch, base..head, uncommitted changes if any:
- Repository: `D:\projwcts\OpenScout`, branch `main`.
- Previous head: `d918b50`.
- Current fixed head: `712170dff6a7fc10a05a20825887377785e43c0b` (`fix(S01): resolve recheck-02 findings for sanitization and temp DB cleanup`).
- Fix range: `d918b50..712170d`; full implementation range `5c196c6..712170d`; staged: none; unstaged: none; untracked: none at request time (this request and recheck-03 outputs are review artifacts added after the head).
- Please inspect files directly at `712170d`.

Prior recheck-02 findings and how each was resolved:
1. MEDIUM `scripts/acceptance_local.py:177` — URL regex stopped at whitespace or a quote inside a password, leaving password fragments; `secret_leak_check` passed while fragments remained.
   - `_sanitize_config_text` now parses each line as YAML key/value (`KEY: value` or `- KEY=value`) and replaces the entire value with `***` whenever the key matches `SENSITIVE_KEY_PATTERN` (`password`, `secret`, `token`, `api_key`, `*_URL`, `*_URI`), or when a non-image/build value contains `://`; a fallback line with `://` and no key pattern is replaced with `***`. The regex that truncated URLs on whitespace/quotes was removed. Values with spaces, single or double quotes, `@`, `:`, `/`, `?`, `#`, `&` are redacted by key regardless of content. Image digests and numeric published ports remain.
   - Regression tests: `tests/test_acceptance_helpers.py::test_sanitize_config_text_masks_values_with_spaces_and_quotes` covers `SCOUT_DATABASE_URL` with a space and single quote inside a double-quoted YAML value, `SCOUT_TEST_DATABASE_URL` with a space and double quotes inside a single-quoted value, `POSTGRES_PASSWORD` with spaces/quotes, `DB_PASSWORD` with quotes, `OTHER_URL` with spaces, and asserts no fragments/URL scheme remain while image digest and `published: "55432"` are preserved. Existing special-character test remains.
   - Live acceptance was run with a generated control password containing spaces, both quote kinds, `@`, `:`, `/`, `?`, `#`, `&` (encoded in URL passwords, raw in `POSTGRES_PASSWORD` and `SCOUT_ACCEPTANCE_SENTINEL`), plus URL query overrides `dbname=scout&host=evil.example&port=1` in the main URL template. Result: exit 0, 11 checks passed, `secret_leak_check.passed=true`, `secrets_checked=2`, `files_scanned=14`, `leaks=[]`; external `Select-String -SimpleMatch` scan for the raw secret, encoded secret, and fragments `SENTINEL p` / `ss:9f3c` across `reviews/S01/evidence/` returns no matches. `compose.json` shows `SCOUT_DATABASE_URL: ***` and `POSTGRES_PASSWORD: ***`.
2. LOW `scripts/acceptance_local.py:134` — if connecting to the newly created temporary DB raised, the temp database was left on the server.
   - `_create_acceptance_database` sets `created = True` immediately after `CREATE DATABASE`; all post-create work (creating verification engine, connecting, checking `current_database()`, and mismatch handling) is wrapped in `try ... except BaseException: _drop_acceptance_database(admin_url, database_name); raise`. Verification engine is disposed in `finally`; admin engine disposed in `finally`.
   - Regression test: `tests/test_acceptance_helpers.py::test_create_acceptance_database_drops_temp_database_on_verification_error` monkeypatches `create_engine` with fake engines whose connection to the temp DB raises `TimeoutError`; asserts `TimeoutError` propagates, `CREATE DATABASE` and `DROP DATABASE` plus `pg_terminate_backend` statements were executed, and every engine was disposed. Live acceptance cleanup still drops the temp DB (after run, local server lists only `scout` and `scout_test`).
3. Evidence note `compose.json:7` (hardcoded virtualization message even at returncode 0) — no longer hardcoded.
   - Added `_probe_docker_daemon()`: runs `docker info --format {{.ServerVersion}}` with a 15-second timeout, records actual `returncode`, `timed_out`, sanitized stdout and sanitized stderr (or timeout values). `container_runtime` is derived: `daemon_reported_version_but_containers_not_started` only when returncode 0 and non-empty stdout; otherwise `daemon_check_did_not_succeed_containers_not_started`. The hardcoded "Virtualization support not detected" string was removed from generated artifacts.
   - In the regenerated `reviews/S01/evidence/compose.json` from the latest run the probe timed out: `{"returncode": null, "timed_out": true, "stdout_sanitized": "", "stderr_sanitized": ""}`, and `container_runtime` is `daemon_check_did_not_succeed_containers_not_started`. Egor's Docker Desktop screenshot ("Virtualization support not detected") remains a separately reported observation, not claimed as generated by this artifact.

Changed paths in `d918b50..712170d`:
- `scripts/acceptance_local.py`, `tests/test_acceptance_helpers.py`, `docs/decisions.md` (D-021), regenerated `reviews/S01/evidence/*`, plus recheck-02 review artifacts `reviews/S01/recheck-02-request.md`, `recheck-02-review.md`, `recheck-02-review.log`.

Commands run, actual outcomes, evidence locations:
- Quality gates at head: `uv run ruff check .` exit 0; `uv run ruff format --check .` exit 0 (53 files); `uv run mypy` exit 0 (20 source files); `reviews/S01/evidence/quality-gates.txt`.
- `uv run pytest --junitxml reviews/S01/evidence/pytest.xml`: exit 0, `103 passed in 62.59s`; output `reviews/S01/evidence/pytest.txt`, JUnit `pytest.xml`; two new tests are the space/quote sanitizer test and temp-DB cleanup-on-verification-error test.
- Acceptance with the special-character control password described above: exit 0, all 11 local checks passed, secret scan clean; evidence files updated (`summary.json`, `compose.json`, `migration.json`, `seed-runs.json`, `demo-responses.json`, `delayed-source.json`, `live-mode.json`, `log-privacy.json`, logs). Updated delayed-source evidence run alone: 123 active samples, detection 100.585 ms, active span 92.698–2069.614 ms, pull completed 2074.750 ms, max active non-meta probe 10.231 ms, all tightened criteria passed. Local server lists only `scout` and `scout_test`.
- Spec copy SHA-256 unchanged `b4d7cde709a45bde9ec466cf3b1a62070fab692f3b3facbae866775406c868dd`; `uv.lock` SHA-256 unchanged `6ac498abdbaff2b1b1af0a1a260c38bbaaa820ad0c466daf33d612e43a6f5c5d`.
- Docker runtime remains blocked/unverified: `docker compose config` for base and dev exits 0 (sanitized outputs in `compose.json`); container image build/up, healthchecks, container seed, restart with persisted volume, and Linux/Python 3.13/Postgres 17 runtime remain untested known gaps. Learning packet is prepared after this recheck passes.

Acceptance checks to verify in recheck-03:
- Confirm sanitizer redacts URL/password values containing spaces and both quote styles by YAML key and leaves non-sensitive fields intact; reproduce the `docker compose config` special-character case you used previously and check no password fragments remain.
- Confirm `_create_acceptance_database` drops the temp DB when verification connection raises, and that name/loopback/URL-override safeguards and all prior fixes remain intact.
- Confirm `compose.json` contains actual probe fields (`returncode`, `timed_out`, sanitized stdout/stderr) and no hardcoded virtualization claim; `container_runtime` derived from probe.
- Known gaps unchanged: Docker runtime/build/healthchecks/persisted volume and target Linux/Python 3.13/Postgres 17 environment; learning packet not yet present (prepared after successful recheck).

Read-only review. Do not edit, deploy or contact external recipients.
Return severity, file:line, concrete failure and fix per finding.
List remaining risks and missing evidence separately.
