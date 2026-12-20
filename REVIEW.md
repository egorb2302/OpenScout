# Scout — Review Guide (S02)

Independent reviews use the real Codex CLI (`gpt-6.3-astra`, reasoning medium) through the OpenCode flow script. This file gives the reviewer the module boundary, binding contracts, verification evidence and known limits.

## Module and Scope

- Project: Scout, local-first research workspace over a bounded source corpus.
- Specification: `Scout-Spec-v0.1.md` revision 0.1, SHA-256 `B4D7CDE709A45BDE9EC466CF3B1A62070FAB692F3B3FACBAE866775406C868DD`.
- Module under review: S02 — isolation and versions. Base `8a8fedc` (verified S01).
- Binding design contract: `reviews/S02/plan.md` (revision 3 content) and decisions D-026…D-039 in `docs/decisions.md`. Final design review: `reviews/S02/design-recheck-02-review.md` (PASS, no blockers).
- S02 adds `workspaces`, `contents`, `sources`, `source_versions`, migration `0003_s02_workspaces_versions`, server-side owner/workspace isolation, protected read-only demo workspace, immutable versions, archive/exclude/delete with minimized tombstones, exact-content dedup over published current versions, input/body limits, full demo-state audit, S02 tests/evidence and learning packet.

## Spec Acceptance Checks

- "Ссылка на источник B из A отклонена": cross-workspace source references return `403 source_not_in_workspace` on nested endpoints and are also rejected by composite database FKs (`source_versions` source/content same workspace, `sources.current_version_id` same source/workspace, source owner = workspace owner).
- "Повторный импорт точной копии не увеличивает N": repeated imports of normalized-identical text inside one workspace share one `contents` row (`PRIMARY KEY (workspace_id, content_hash)`) while keeping separate source/version rows; `unique_allowed_vacancy_contents` is an S02 dedup proxy, not the S07 statistical N.
- Practice requirement: two concurrent imports and the role of a unique constraint are reproducible with tests and commands in `learning/S02/index.md` (unsolved exercise; solution deliberately not included).

## In-Scope Paths

- Data model/DB: `src/scout/models.py`, `alembic/versions/0003_s02_workspaces_versions.py`, `src/scout/demo_state.py`, `src/scout/seed.py`.
- Service/API: `src/scout/workspaces_service.py`, `src/scout/limits.py`, `src/scout/config.py`, `src/scout/corpus/ids.py`, `src/scout/api/{main,routes,spaces_routes,schemas,middleware}.py`.
- Contracts and behavior: `README.md`, `docs/decisions.md`, `docs/progress.md`, `.env.example`, `compose.yaml`, `compose.dev.yaml`.
- Tests: `tests/support.py`, `tests/s02_support.py`, adapted S01 tests, `tests/test_s02_workspaces.py`, `tests/test_s02_sources.py`, `tests/test_s02_concurrency.py`.
- Acceptance/evidence: `scripts/acceptance_local.py`, `scripts/acceptance_container.py`, `reviews/S02/evidence/` (local summary and JSON artifacts, 153-test JUnit/plain output, quality gates, isolated container acceptance).
- Learning: `learning/S02/index.md`, `learning/S02/review.md` (Russian; engineering and learning statuses tracked separately; learning stays `pending` until Egor).

## Focus Areas

1. **Isolation and demo protection:** owner filtering in SQL for every personal route; client `owner_id` rejected (`extra="forbid"`), owner headers ignored; demo workspace excluded from `/spaces` lists and refused with `403 demo_workspace_read_only` on all personal operations including short delete; fixed-ID exclusion remains effective even if the template CHECK is dropped in a test; demo routes stay scoped to `DEMO_WORKSPACE_ID`.
2. **Schema integrity:** composite FKs (`fk_sources_workspace_owner`, `fk_sources_current_version_same_source`, `fk_source_versions_source_same_workspace`, `fk_source_versions_content_same_workspace`), natural content PK, two-way demo template CHECK, constraints/migration/downgrade/backfill/rollback behavior.
3. **Immutability and deletion:** update always rejected on `contents` and `source_versions`; deletes allowed only by controlled cleanup with `SET LOCAL` flags, personal non-demo workspace, tombstoned source (`deleted_at IS NOT NULL`, `current_version_id IS NULL`), matching cleanup source ID and zero remaining content references; direct SQL with flags set is rejected; purge removes unreferenced content only; tombstone retains only opaque fields.
4. **Concurrency:** workspace row → source row → sorted content rows locking; READ COMMITTED + re-check; `INSERT ... ON CONFLICT DO NOTHING` + verified read (never `DO UPDATE`); concurrent exact-copy imports converge; append/append serializes; only `uq_source_versions_source_revision` maps to `409 revision_conflict`; append/delete, append/archive, delete/delete shared copy, import/delete races end with consistent state.
5. **API contracts/limits/privacy:** status codes and envelopes for success/empty/forbidden (`422` validation without echo, `413 payload_too_large`, `403 source_not_in_workspace` / `demo_workspace_read_only`, `404 source_deleted` / `source_not_found` / `workspace_not_found` / `dedup_group_not_found`, `409 source_archived` / `revision_conflict`); single dedup aggregates over full selection, paginated groups and 50-ID preview truncation, group-sources endpoint; source history `versions_limit`/`versions_offset`; content-free logs and server-generated request IDs.
6. **Evidence accuracy:** README/packet claims match actual test counts, quality-gate outputs, local acceptance summary and isolated container-acceptance evidence. `scripts/acceptance_container.py` must touch only its own Compose project and volume.

## Verification Commands

```powershell
uv run ruff check .
uv run ruff format --check .
uv run mypy
uv run pytest
uv run python scripts/acceptance_local.py --evidence-dir reviews/S02/evidence
uv run python scripts/acceptance_container.py --evidence-dir reviews/S02/evidence
```

Tests require a separate local PostgreSQL test database via `SCOUT_TEST_DATABASE_URL` (guard in `tests/support.py` refuses a database without `_test` suffix or equal to the main database). Container acceptance uses an isolated Compose project `scout_s02_acceptance_<suffix>` on ports 8097/55532 with a temporary volume.

## Known Limits and Out-of-Scope

- Owner isolation is a trusted local MVP: API loopback-bound, no client login, server-side `SCOUT_OWNER_ID`; not safe for public multi-user deployment without authentication.
- No uploads/file parsing/job queue (S03), vectors/indexing (S04), RAG/search (S05/S06), requirement extraction/statistical N (S07), evaluation (S08), UI/export (S09), workspace deletion/backups (S10).
- `POST /api/v1/spaces/{space_id}/sources/import-text` is a temporary synchronous S02 route; `POST /api/v1/spaces/{space_id}/sources` is reserved for S03 `202 {job_id}` with idempotency keys and is not implemented.
- No live model calls, API charges, deploys or external publishing are used.
- Learning status remains `pending`; only Egor marks walkthrough/practice/understood.

## Review Output

Read-only review. Report findings ordered by severity as `[critical|high|medium|low] file:line — problem — concrete fix`, list remaining risks and missing evidence separately, and close with `Verdict: ship` or `Verdict: fix first` with counts per severity. No style nitpicks.
