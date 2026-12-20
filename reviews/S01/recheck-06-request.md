Review request for Codex

Project / module / specification revision: Scout / S01 (Scaffold and demo corpus) / specification 0.1 (`Scout-Spec-v0.1.md`)

Review type: recheck (fixes for recheck-05 findings)

Goal and user-visible behavior:
S01 scaffold and deterministic synthetic demo corpus. This recheck covers the 2 LOW findings from `reviews/S01/recheck-05-review.md`: Compose DB-exposure validation now inspects the raw parsed Compose JSON before masking (masking applies only to stored evidence/diagnostics), and the `dev_has_exactly_one_allowed_loopback_binding` diagnostic now uses the shared allowed-binding predicate (host `127.0.0.1`, target `5432`, published `55432`, protocol `tcp`, mode `ingress`) instead of list length alone.

Repository, branch, base..head, uncommitted changes if any:
- Repository: `D:\projwcts\OpenScout`, branch `main`.
- Previous head: `de1bf89`.
- Current fixed head: `1c62ec014c694a914cd8a7efa76823e6cfd20544` (`fix(S01): evaluate compose exposure on raw config before masking`).
- Fix range: `de1bf89..1c62ec0`; full implementation range `5c196c6..1c62ec0`; staged: none; unstaged: none; untracked: none at request time (this request and recheck-06 outputs are review artifacts added after the head).
- Please inspect files directly at `1c62ec0`.

Prior recheck-05 findings and how each was resolved:
1. LOW `scripts/acceptance_local.py:599` — masking URLs before checking `55432` hid `55432` in base config; raw JSON was rejected, masked JSON accepted. Also diagnostic on line 646 only checked length, so a single `0.0.0.0:55432` reported `dev_has_exactly_one_loopback_binding: true`.
   - `run_acceptance` now parses `raw_base_config = json.loads(compose_base["stdout"])` and `raw_dev_config = json.loads(compose_dev["stdout"])`; `_compose_db_exposure_ok(raw_base_config, raw_dev_config)` runs on raw configs; `_mask_json_value` is applied only afterward to produce `base_config`/`dev_config` for saved `compose.json`.
   - Added `_is_allowed_db_binding(port)` as the single allowed-binding predicate (`host_ip 127.0.0.1`, `target 5432`, `published 55432`, `protocol tcp`, `mode ingress` default). `_compose_db_exposure_ok` requires exactly one dev DB port mapping passing this predicate, no base DB ports, and no `55432` anywhere in raw base config.
   - Added `_evaluate_compose_configs(raw_base_config, raw_dev_config) -> (ok, detail)`: evaluates raw configs, computes the diagnostic `dev_has_exactly_one_allowed_loopback_binding` as `len(raw_dev_ports) == 1 and _is_allowed_db_binding(raw_dev_ports[0])`, and derives saved diagnostic port lists from sanitized configs so raw URLs/secrets are never serialized. `run_acceptance` calls this helper for the `compose_no_db_port_in_base_and_loopback_in_dev` check.
   - Regression tests in `tests/test_acceptance_helpers.py`: `test_compose_evaluation_uses_raw_config_before_masking` places `postgresql+asyncpg://scout:raw-secret@db:55432/scout` in raw base API environment, asserts sanitized base JSON no longer contains `55432`, asserts `_evaluate_compose_configs` still returns `ok=False`, detail contains no `raw-secret`, and good raw configs return `ok=True` with allowed-binding diagnostic true, base ports None, dev port host 127.0.0.1; `test_compose_evaluation_diagnostic_rejects_wrong_single_binding` sets single dev binding to `0.0.0.0` and asserts `ok=False` and diagnostic `false` (previously true bug). Existing exposure tests (extra 0.0.0.0:55433, duplicate, wrong fields, base ports) and all previous helper tests remain.

Changed paths in `de1bf89..1c62ec0`:
- `scripts/acceptance_local.py`, `tests/test_acceptance_helpers.py`, `docs/decisions.md` (D-024), regenerated `reviews/S01/evidence/*`, plus recheck-05 artifacts `reviews/S01/recheck-05-request.md`, `recheck-05-review.md`, `recheck-05-review.log`.

Commands run, actual outcomes, evidence locations:
- Quality gates at head: `uv run ruff check .` exit 0; `uv run ruff format --check .` exit 0 (59 files); `uv run mypy` exit 0 (20 source files); `reviews/S01/evidence/quality-gates.txt`.
- `uv run pytest --junitxml reviews/S01/evidence/pytest.xml`: exit 0, `117 passed in 62.52s`; output `reviews/S01/evidence/pytest.txt`, JUnit `pytest.xml` (2 new tests: raw-before-masking full path and wrong single-binding diagnostic).
- Acceptance with long (>90 char) special-character control password encoded in URLs/raw in env, URL query override template, and `--docker-observation "Egor screenshot 2026-12-20: Docker Desktop: Virtualization support not detected"`: exit 0, all 12 local checks passed; `compose_no_db_port_in_base_and_loopback_in_dev` detail: `base_db_ports: null`, `dev_db_ports: [{"host_ip":"127.0.0.1","mode":"ingress","protocol":"tcp","published":"55432","target":5432}]`, `dev_has_exactly_one_allowed_loopback_binding: true`; `secret_leak_check.passed=true`, `secrets_checked=2`, `files_scanned=14`, `leaks=[]`; external scan for full/encoded/prefix/suffix/middle fragments across `reviews/S01/evidence/` returns no matches; local server lists only `scout` and `scout_test`. Delayed-source timeline: 111 active samples, detection 177.778 ms, active span 31.537–2037.043 ms, pull completed 2046.762 ms, max active non-meta probe 12.114 ms, all tightened criteria passed.
- Spec copy SHA-256 unchanged `b4d7cde709a45bde9ec466cf3b1a62070fab692f3b3facbae866775406c868dd`; `uv.lock` SHA-256 unchanged `6ac498abdbaff2b1b1af0a1a260c38bbaaa820ad0c466daf33d612e43a6f5c5d`.
- Docker runtime remains blocked/unverified: Compose static JSON configs exit 0 (sanitized in `compose.json`); container image build/up, healthchecks, container seed, restart with persisted volume, and Linux/Python 3.13/Postgres 17 runtime remain untested known gaps. Learning packet is prepared after this recheck passes.

Acceptance checks to verify in recheck-06:
- Confirm base config containing `55432` only in a raw URL is rejected by `_evaluate_compose_configs` while saved evidence stays masked, and that the single `0.0.0.0:55432` diagnostic now reports false.
- Confirm all previous fixes remain intact and report any remaining findings or verdict; list known gaps (Docker runtime/container build/healthchecks/persisted volume, target Linux/Python 3.13/Postgres 17; learning packet prepared after successful recheck) separately.

Read-only review. Do not edit, deploy or contact external recipients.
Return severity, file:line, concrete failure and fix per finding.
List remaining risks and missing evidence separately.
