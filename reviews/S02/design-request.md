Review request for Codex

Project / module / specification revision: Scout / S02 (Isolation and versions) / specification 0.1 (`Scout-Spec-v0.1.md`)

Review type: design contract

Goal and user-visible behavior:
Scout is a personal research workspace over bounded sources (vacancies, resume, projects, notes). S01 delivered the scaffold and deterministic synthetic demo corpus (verified, local and Docker evidence closed). S02 introduces real personal workspaces, sources, immutable versions, archive/exclude/delete semantics, exact-content deduplication within a workspace, and server-side ownership/workspace isolation. A user can create a private workspace, import text sources as revision 1, append new immutable versions, list/read/update/archive/delete sources only inside an owned workspace, see exact duplicate references grouped without auto-merging, and see unique allowed vacancy contents (a dedup proxy for N; the statistical career N remains S07). A request that references a source from another workspace is rejected; importing an exact copy repeatedly never increases the unique content count; two concurrent imports/version writes are governed by database unique constraints.

Repository, branch, base..head, uncommitted changes if any:
- Repository: `D:\projwcts\OpenScout`, branch `main`.
- Base: `8a8fedc` (S01 verified; code revision `1c62ec0`, container acceptance D-025 closed).
- S02 implementation has not started. Uncommitted design-only files: `reviews/S02/plan.md` and `reviews/S02/design-request.md`; no implementation changes exist for S02.
- Specification copy: `Scout-Spec-v0.1.md` at repository root, SHA-256 `B4D7CDE709A45BDE9EC466CF3B1A62070FAB692F3B3FACBAE866775406C868DD`.

In-scope paths and interfaces (planned; see `reviews/S02/plan.md`):
- Schema/migration: `alembic/versions/0003_s02_workspaces_versions.py`; `src/scout/models.py` new `workspaces`, `contents`, `sources`, `source_versions`; preserve/backfill S01 `demo_documents` corpus, then drop the demo-only table; downgrade restores demo-only data and refuses if personal workspaces exist.
- Server-side owner/workspace boundary: `SCOUT_OWNER_ID` setting (default fixed local owner UUID), new `src/scout/access.py` or service module; personal IDs `uuid4`, deterministic UUIDv5 only for synthetic demo objects; SQL-level `owner_id`/`workspace_id` filtering before listing/aggregation; per-object checks on every route.
- API under `/api/v1`: `POST/GET /spaces`, `GET /spaces/{id}`, `POST /spaces/{id}/sources` (synchronous text import in S02), `GET /spaces/{id}/sources` (filters), `GET/PATCH /spaces/{id}/sources/{source_id}`, `POST /spaces/{id}/sources/{source_id}/versions`, `DELETE /spaces/{id}/sources/{source_id}` and `DELETE /sources/{source_id}`, `GET /spaces/{id}/dedup`; all errors use the S01 envelope and server request IDs; validation errors do not echo input; logs stay content-free.
- Demo continuity: S01 `/api/v1/demo/corpus`, `/api/v1/demo/corpus/{version_id}`, `/api/v1/demo/sources/{source_id}/pull`, `/api/v1/ask`, `/api/v1/meta` and `python -m scout.seed` continue to serve/audit the same deterministic demo corpus from the new tables, preserving IDs, revisions, provenance and golden digest `sha256:26c8a37cc0ffb8d0e838cfeb4ad0833559121d0f4308a2556825ca68251433a8`.
- Tests/docs/learning: adapt S01 tests to new schema; add S02 tests; README English update; `docs/decisions.md`, `docs/progress.md`; `learning/S02/index.md` + `review.md`; OpenCode `REVIEW.md` + `scripts/codex-review.mjs` marker for push gate; review artifacts in `reviews/S02/`.

Questions for this design review:
1. Whole specification conflicts relevant to S02: reconcile entity table fields (`workspace, source` with `owner_id, kind, title, source_uri?, current_version_id, excluded, deleted_at`; `source_version, chunk` with `content_hash, parser_rev, position, page, heading, normalized_text, offsets`; unique position in a version slice) with S02 scope, the API paths `/spaces/{id}/sources` and `DELETE /sources/{id}`, and the import/indexing/version-publication rules. Identify any contradiction that would block S02 or a contract S02 would lock wrongly for S03/S04/S07.
2. Is the proposed content-dedup model (`contents(workspace_id, content_hash)` with natural composite key and normalized text; multiple source versions referencing the same content row; `PRIMARY KEY (workspace_id, content_hash)`) the right way to satisfy "для разных источников одинаковое содержимое может иметь несколько ссылок" and "повторный импорт точной копии не увеличивает N" while making the unique constraint meaningful for concurrent exact-copy imports? Or should dedup be represented differently (e.g., content_hash only on source_versions + unique import key / contents table)? Check A + A_copy demo migration and S07 denominator handoff.
3. Ownership/isolation without public login: S02 is a personal local MVP; server owner is `SCOUT_OWNER_ID` from settings (no client-supplied owner), workspace access filters by owner in SQL, foreign-owner objects return 404, same-owner wrong-workspace nested source reference returns 403 `source_not_in_workspace`, and DB composite FKs enforce source owner = workspace owner and version's source/content belong to the same workspace. Is that a sound S02 server-side access boundary and teachable acceptance for "Ссылка на источник B из A отклонена"? Any missing leak check (e.g., list/dedup/meta/history) or ID predictability issue?
4. Archive vs excluded vs delete concurrency/semantics: `archived_at` hides from active list and dedup reversibly; `excluded` is a calculation filter; DELETE immediately sets `deleted_at`, clears current_version, purges the source's versions, then deletes contents rows with no remaining references (shared content survives while another reference exists), keeps a tombstone row (id/kind/title/deleted_at) visible only via `include_deleted=true`, repeated DELETE idempotent, nested source references from wrong workspace rejected. Does this satisfy the spec's DELETE rule and S01 review note on deletion/derived cleanup (files/vectors/chunks/caches/report excerpts do not exist yet)? What should S02 record for later citation invalidation?
5. Version publication and concurrency: S02 imports synchronously and publishes via `source.current_version_id` in one transaction; append assigns `revision = max+1` without a serializing row lock; `UNIQUE (source_id, revision)` lets one win and the loser returns `409 revision_conflict` retryable; `contents` upsert via `ON CONFLICT`; invalid new version leaves previous current version. Is this an acceptable S02 seam before S03/S04 indexing states and leases? Is the test-only `BEFORE INSERT` sleep trigger for a deterministic concurrent API append test acceptable, with additional DB-level unique/FK tests?
6. Migration safety: `0003` creates new tables, backfills from `demo_documents` (IDs, revisions, hashes, provenance preserved), drops the old table/trigger/function; downgrade recreates S01 `demo_documents` shape and restores demo-only data, refusing if any personal workspace/source exists. Check risks (SQLite no, PostgreSQL only; constraints/trigger ordering; A/A_copy shared content; demo workspace deterministic ID; `LOCAL_OWNER_ID` default; seed mismatch/exit 2/concurrency lock preservation; existing S01 tests and acceptance evidence).
7. S02 vs later modules: does S02 accidentally compute/encode S07 statistics or create a wrong interface for S03 uploads/jobs/idempotency, S04 chunks/embeddings, S07 requirement extraction, S08 evaluation, S09 UI? What must be recorded as later-module notes/decisions instead of implemented now?
8. Acceptance criteria: review S02 acceptance checks in `reviews/S02/plan.md` section 8 — missing negative cases, race conditions, isolation leaks, deletion residue, migration rollback, reproducibility/evidence, or README/learning requirements? Confirm or correct.

Constraints:
- Specification 0.1 and kickoff constraints: synthetic data for demo, offline defaults, stack from spec (Python/FastAPI/Pydantic/SQLAlchemy/Alembic/PostgreSQL; no new services unless a scenario needs them; no live model calls/API charges/publishing/deployment beyond repo work).
- OpenCode flow is active for this session: implementation review before pushing `main` runs the real Codex CLI `gpt-6.3-astra` reasoning `medium` read-only via `D:/Vibecoding/opencode/scripts/codex-review.mjs` and produces `.local/opencode/review-<sha12>.md`; the review marker is written only by that script. This design contract review is requested before S02 implementation, read-only with model `gpt-6.3-astra`.
- No credentials, private user data, or real personal sources are used; Docker is now working (verify container path again for S02 before final acceptance).
- Project rule: no comments in code; context lives in project memory/docs; English technical docs, Russian for Egor's learning/README.

Acceptance criteria to validate:
- S02 plan resolves/reveals all blocking contract issues; each answer gives concrete contract decisions or plan corrections with file/section references.
- Acceptance checklist covers migration preservation/downgrade, seed identity/idempotency, ownership and cross-workspace rejection at API and DB levels, exact copy dedup and repeated import unchanged N proxy, archive/exclude/delete/tombstone/purge, versions atomicity and concurrent version append conflict via unique constraint, concurrent exact-copy import convergence, validation/limits/errors, log privacy, S01 regression + local/Docker acceptance, learning packet and OpenCode review marker/push gate.

Commands run, actual outcomes, evidence locations:
- Read `Scout-Spec-v0.1.md`, `reviews/S01/plan.md`, `reviews/S01/design-review-03.md`, `reviews/S01/design-recheck-review.md`, `reviews/S01/implementation-review.md`, `reviews/S01/recheck-01..06-review.md`, `docs/decisions.md`, `docs/progress.md`, `README.md`, S01 source/tests/evidence.
- Inspected current repository: branch `main`, base `8a8fedc`, clean working tree before adding `reviews/S02/plan.md` and this request; S01 evidence shows 117 tests passing, 12 local checks, 8/8 container checks on Docker Desktop Linux engine; `.local/opencode` not yet created for S02.
- No S02 implementation, tests, migrations or containers have been run yet. No paid calls or deployments.

Model profile, dataset version, costs, untested paths:
- Demo synthetic corpus `corpus_revision = s01-v1`; planned S02 tests use synthetic fixtures; no live model, no API costs. Untested paths: all S02 implementation until built; Docker path for S02 migration/container acceptance planned after implementation.

Open questions and previous findings:
- No S02 review findings yet. S01 findings are closed in history; S02 review notes carried from S01 design review are mapped in `docs/decisions.md` and plan section 1.
- Reviewer: please challenge the plan's data model, owner/workspace boundary, deletion semantics and concurrency rules before implementation, and state blockers vs advisory items separately.

Read-only review. Do not edit, deploy or contact external recipients.
Return severity, file:line, concrete failure and fix per finding.
List remaining risks and missing evidence separately.
