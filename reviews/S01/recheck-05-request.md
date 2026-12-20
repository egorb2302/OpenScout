Review request for Codex

Project / module / specification revision: Scout / S01 (Scaffold and demo corpus) / specification 0.1 (`Scout-Spec-v0.1.md`)

Review type: recheck (fixes for recheck-04 findings)

Goal and user-visible behavior:
S01 scaffold and deterministic synthetic demo corpus. This recheck covers the 1 MEDIUM + 1 LOW findings from `reviews/S01/recheck-04-review.md`: Compose exposure validation now requires exactly the one allowed loopback PostgreSQL binding and rejects any additional publication; acceptance cleanup now stops every process independently and guarantees temporary-database drop in an outer `finally` even if a process stop raises.

Repository, branch, base..head, uncommitted changes if any:
- Repository: `D:\projwcts\OpenScout`, branch `main`.
- Previous head: `cd1a1a2`.
- Current fixed head: `de1bf89157e1760fe7e1bd74ed888fbf394d3769` (`fix(S01): resolve recheck-04 findings for exposure check and cleanup ordering`).
- Fix range: `cd1a1a2..de1bf89`; full implementation range `5c196c6..de1bf89`; staged: none; unstaged: none; untracked: none at request time (this request and recheck-05 outputs are review artifacts added after the head).
- Please inspect files directly at `de1bf89`.

Prior recheck-04 findings and how each was resolved:
1. MEDIUM `scripts/acceptance_local.py:574` — `any()` allowed an additional PostgreSQL publication on `0.0.0.0:55433` when the expected loopback binding was also present.
   - Added pure `_compose_db_exposure_ok(base_config, dev_config)`: base config must be an object with `services.db` having no `ports` (missing or `[]`) and must not contain `55432` anywhere; dev config must have `services.db.ports` as a list of exactly one mapping whose `host_ip == "127.0.0.1"`, `target == 5432`, `published == "55432"`, `protocol == "tcp"`, `mode == "ingress"` (default mode ingress if omitted). Any extra binding, duplicate binding, missing binding, wrong host/port/protocol/mode, or base DB ports fail. The acceptance check calls this helper and stores base/dev `db.ports` plus whether the single-binding condition holds.
   - Regression tests in `tests/test_acceptance_helpers.py`: `test_compose_db_exposure_accepts_single_expected_loopback_binding`; `test_compose_db_exposure_rejects_extra_publication_binding` (expected loopback + extra `0.0.0.0:55433` → False, the exact reproduced case); five `test_compose_db_exposure_rejects_wrong_single_binding` cases (`host_ip 0.0.0.0`, `published 55433`, `target 5433`, `protocol udp`, `mode host`); `test_compose_db_exposure_rejects_missing_or_duplicate_or_base_ports` (None/duplicate/base ports/base config containing `55432`).
2. LOW `scripts/acceptance_local.py:958` — exception in `_stop_process()` interrupted cleanup and left the temporary database.
   - Added `_stop_all_processes(processes)`: iterates every `(name, process, handle)` independently, calls `_stop_process` inside `try/except Exception`, records `name:ErrorType` and best-effort closes handle on failure, continues with remaining processes. Added `_cleanup_after_acceptance(processes, admin_url, temp_name)`: calls `_stop_all_processes` inside `try ... finally` where `_drop_acceptance_database(admin_url, temp_name)` runs in `finally`, so temp-DB drop executes even if stopping raises. `run_acceptance` `finally` calls `_cleanup_after_acceptance` with live/delay/demo processes; `stop_errors` is recorded as check `processes_stopped_cleanly` (now check 12; acceptance reports 12 local checks).
   - Regression tests in `tests/test_acceptance_helpers.py`: `test_cleanup_after_acceptance_drops_database_when_stop_raises` (every `_stop_process` raises `OSError`; asserts all three processes attempted, `_drop_acceptance_database` called with admin URL and temp name, errors list contains all three); `test_cleanup_after_acceptance_stops_remaining_processes_after_failure` (first stop raises, remaining two still attempted, drop called, only first error recorded).

Changed paths in `cd1a1a2..de1bf89`:
- `scripts/acceptance_local.py`, `tests/test_acceptance_helpers.py`, `docs/decisions.md` (D-023), regenerated `reviews/S01/evidence/*`, plus recheck-04 artifacts `reviews/S01/recheck-04-request.md`, `recheck-04-review.md`, `recheck-04-review.log`.

Commands run, actual outcomes, evidence locations:
- Quality gates at head: `uv run ruff check .` exit 0; `uv run ruff format --check .` exit 0 (57 files); `uv run mypy` exit 0 (20 source files); `reviews/S01/evidence/quality-gates.txt`.
- `uv run pytest --junitxml reviews/S01/evidence/pytest.xml`: exit 0, `115 passed in 62.11s`; output `reviews/S01/evidence/pytest.txt`, JUnit `pytest.xml` (10 new helper tests: 1 positive exposure, 1 extra-binding, 5 wrong-binding parameter cases, 1 missing/duplicate/base exposure, 2 cleanup tests).
- Acceptance with long (>90 char) special-character control password encoded in URL passwords, raw in `POSTGRES_PASSWORD`/`SCOUT_ACCEPTANCE_SENTINEL`, URL query overrides in template, and `--docker-observation "Egor screenshot 2026-12-20: Docker Desktop: Virtualization support not detected"`: exit 0, all 12 local checks passed including `compose_no_db_port_in_base_and_loopback_in_dev` and `processes_stopped_cleanly`, `secret_leak_check.passed=true`, `secrets_checked=2`, `files_scanned=14`, `leaks=[]`; external scan for full/encoded/20-char prefix/suffix/30-char middle fragments across `reviews/S01/evidence/` returns no matches. Evidence regenerated (`summary.json`, `compose.json`, `migration.json`, `seed-runs.json`, `demo-responses.json`, `delayed-source.json`, `live-mode.json`, `log-privacy.json`, logs). `compose.json` contains sanitized JSON configs with single dev DB binding `{"host_ip":"127.0.0.1","target":5432,"published":"55432","protocol":"tcp","mode":"ingress"}` and no DB ports in base; Docker probe `timed_out: true`; `summary.json` `compose_runtime=daemon_check_did_not_succeed_containers_not_started`, user observation stored separately in `docker_user_observation`.
- Clean delayed-source timeline: 124 active samples, detection 39.100 ms, active span 28.905–2009.900 ms, pull completed 2026.291 ms, max active non-meta probe 8.526 ms, all tightened criteria passed. Local server lists only `scout` and `scout_test`.
- Spec copy SHA-256 unchanged `b4d7cde709a45bde9ec466cf3b1a62070fab692f3b3facbae866775406c868dd`; `uv.lock` SHA-256 unchanged `6ac498abdbaff2b1b1af0a1a260c38bbaaa820ad0c466daf33d612e43a6f5c5d`.
- Docker runtime remains blocked/unverified: Compose static JSON configs exit 0 (sanitized in `compose.json`); container image build/up, healthchecks, container seed, restart with persisted volume, and Linux/Python 3.13/Postgres 17 runtime remain untested known gaps. Learning packet is prepared after this recheck passes.

Acceptance checks to verify in recheck-05:
- Confirm `_compose_db_exposure_ok` rejects extra/duplicate/wrong/base DB publication bindings and accepts only the single loopback dev mapping; reproduce your `0.0.0.0:55433` case against the helper.
- Confirm `_cleanup_after_acceptance` attempts all three stops and drops the temp DB even when `_stop_process` raises, and that all prior safeguards/fixes remain intact (URL masking by JSON key, temp-DB cleanup on dispose/verification error, fixture deferred revision, migration 0002, metadata object/float handling, exact revision classification, async measure, ack.source_id).
- Confirm `summary.json` and `compose.json` fields remain consistent with the actual probe; report remaining findings or verdict separately from known gaps (Docker runtime/container build/healthchecks/persisted volume, target Linux/Python 3.13/Postgres 17; learning packet prepared after successful recheck).

Read-only review. Do not edit, deploy or contact external recipients.
Return severity, file:line, concrete failure and fix per finding.
List remaining risks and missing evidence separately.
