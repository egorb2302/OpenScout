Review request for Codex

Project / module / specification revision: Scout / S02 (Isolation and versions) / specification 0.1 (`Scout-Spec-v0.1.md`)

Review type: design contract recheck (revision 3 after recheck-01 FAIL)

Goal and user-visible behavior:
S02 personal workspaces, sources, immutable versions, archive/exclude/delete semantics, exact-content dedup in a workspace, and server-side owner/workspace isolation; S01 demo API/seed/golden digest preserved from the new tables. Revision 3 closes the 1 HIGH + 2 MEDIUM + 3 LOW findings from `reviews/S02/design-recheck-review.md`; implementation has not started.

Repository, branch, base..head, uncommitted changes if any:
- Repository: `D:\projwcts\OpenScout`, branch `main`, base `8a8fedc`.
- S02 implementation not started. Design-only files: `reviews/S02/plan.md` (revision 3), `reviews/S02/design-request.md`, `reviews/S02/design-review.md`, `reviews/S02/design-recheck-request.md`, `reviews/S02/design-recheck-review.md`, `reviews/S02/design-recheck-02-request.md`, updated `docs/decisions.md` (D-026…D-039 + S02 later-module notes).
- Spec: `Scout-Spec-v0.1.md`, SHA-256 `B4D7CDE709A45BDE9EC466CF3B1A62070FAB692F3B3FACBAE866775406C868DD`.

Prior recheck-01 findings and how plan revision 3 resolves each:
1. HIGH `reviews/S02/design-recheck-review.md:9` — demo workspace protection depended on mutable `template`; corrupting it to `custom` would allow the owner to modify demo data through personal API.
   - `workspaces.template` now has a two-way CHECK: `CHECK ((id = DEMO_WORKSPACE_ID AND template = 'demo') OR (id <> DEMO_WORKSPACE_ID AND template IN ('career_intelligence','custom')))`; direct UPDATE demo template to `custom` fails the constraint, and another ID cannot use `template='demo'`.
   - Every personal SQL query additionally requires `id <> DEMO_WORKSPACE_ID` and `template <> 'demo'`; demo lookups use the fixed `DEMO_WORKSPACE_ID` only. Tests update template directly (expect CHECK failure), and drop the constraint in a test DB, corrupt template to `custom`, then assert personal API still refuses (403 `demo_workspace_read_only` / fixed-ID exclusion) and full demo audit reports workspace mismatch. Plan revision 3 §3 workspaces, §4, §8 test 4.
2. MEDIUM `reviews/S02/design-recheck-review.md:11` — user-settable PostgreSQL GUC flags alone did not guarantee version/content deletion only within controlled source cleanup; direct SQL could set the same flags and delete a historical demo version.
   - `source_versions_immutable` DELETE now requires ALL of: `scout.allow_version_delete='on'`; `scout.cleanup_source_id = OLD.source_id::text`; a same-transaction lookup of the owning source/workspace showing source `deleted_at IS NOT NULL`, `current_version_id IS NULL`, workspace `id <> DEMO_WORKSPACE_ID` and `template <> 'demo'`. A direct SQL transaction that sets flags on an active personal source or demo data still fails; only a source already tombstoned in the controlled delete transaction can have versions removed.
   - `contents_immutable` DELETE now requires ALL of: `scout.allow_content_delete='on'`; workspace `id <> DEMO_WORKSPACE_ID` and `template <> 'demo'`; `NOT EXISTS (SELECT 1 FROM source_versions v WHERE v.workspace_id = OLD.workspace_id AND v.content_hash = OLD.content_hash)`. Demo contents and referenced contents cannot be deleted even with flags set directly.
   - Negative tests explicitly set flags and try to delete active personal versions, demo versions, referenced contents and demo contents (all rejected); controlled source delete succeeds; tombstone retains only allowed fields. Plan revision 3 §3 contents/source_versions, §4 delete, §8 test 2.
3. MEDIUM `reviews/S02/design-recheck-review.md:13` — `/dedup` response unbounded in duplicate_groups and source_ids; repeated exact copies can grow response indefinitely.
   - `/spaces/{space_id}/dedup` now takes `groups_limit` 1..100 default 50 and `groups_offset` ≥0; returns `duplicate_groups_total`, paginated duplicate groups, each group sorted `source_ids` preview capped at 50 with `source_count` and `source_ids_truncated` bool, and pagination metadata. Aggregate counters (`active_sources`, `active_versions`, `unique_allowed_*`, `duplicate_groups_total`) are computed over the full allowed selection, not the page.
   - Separate endpoint `GET /spaces/{space_id}/dedup/groups/{content_hash}/sources?kind=&limit=1..100&offset≥0` returns paginated source IDs for a group over the same allowed active current-version selection; unknown/foreign group → 404 `dedup_group_not_found`.
   - Tests create >50 references to one hash (e.g. 52+ copies), assert preview cap 50, `source_ids_truncated=true`, full `source_count`, group pagination, aggregate counters unchanged by pagination, and separate group-sources pagination returns all IDs. Plan revision 3 §5 dedup/group-sources, §8 test 5.
4. LOW recommendations addressed:
   - `/meta` explicitly returns 200 in both demo and live modes (live shows `demo_available:false`, `live_available:false`, `model_available:false` and corpus audit summary); only `/demo/*` is demo-only; `/ask` demo replay vs live 503. Plan §5 demo routes, §8 test 3.
   - Source detail adds `versions_offset` ≥0 alongside `versions_limit` 1..100 for version history pagination with `versions_total`. Plan §5 detail, §8 test 6.
   - Tombstone retained fields aligned across plan/D-033/D-039/schema/API: `id`, `workspace_id`, `owner_id`, `kind`, `deleted_at`, `excluded=true`, `created_at`, `updated_at` (updated_at = deletion time); `title`, `source_uri`, `slug`, `current_version_id`, `archived_at` cleared; no metadata/content remains. Plan §3 deletion/tombstones, §8 test 2/7, decisions D-039.

Also recorded from recheck-01 missing evidence:
- Transaction isolation: guarantees rely on PostgreSQL READ COMMITTED default; tests assert `SHOW transaction_isolation` = `read committed` and use separate PostgreSQL connections/transactions with final DB-state checks for append/append, append/delete, append/archive, delete/delete shared copy and import/delete races. Plan §4, §8 test 4/6/7.
- Plan §8 now includes the three blocker negative tests and only requires implementation evidence after this point recheck.

Changed design-only paths:
- `reviews/S02/plan.md` (revision 3), `reviews/S02/design-recheck-02-request.md`, `docs/decisions.md` (D-037, D-038, D-039 added; D-036 typo fixed). No code/migration/test changes for S02 exist.

Questions for this point recheck:
1. Confirm the HIGH demo-template CHECK + fixed-ID exclusion combination closes the mutable-template bypass and the corrupted-state test is adequate.
2. Confirm the hardened trigger conditions close direct-SQL deletion with flags set for both source_versions and contents, including demo rows, active personal source, and referenced content.
3. Confirm `/dedup` pagination + 50-ID preview truncation + separate group-sources endpoint + full-selection counters bound the response and keep correctness; confirm `/meta` both-modes wording, `versions_offset`, and tombstone timestamp alignment.
4. State whether implementation may proceed with S02; list any blockers separately from advisory/later-module notes.

Constraints:
- Specification 0.1, synthetic demo data, offline defaults, spec stack, no live model/cost/deploy; no credentials/private data. OpenCode flow active: implementation review before pushing main runs real Codex CLI `gpt-6.3-astra` medium via `scripts/codex-review.mjs` and writes marker; this point recheck is read-only model `gpt-6.3-astra`.

Acceptance criteria to validate:
- Plan revision 3 resolves all blocking findings; remaining issues, if any, are advisory or assigned to later modules.
- Plan §8 includes the new negative tests, separate-connection race assertions with READ COMMITTED, and all previously agreed coverage.

Commands run, actual outcomes, evidence locations:
- Design review `reviews/S02/design-review.md` (FAIL 7 HIGH + 6 MEDIUM), recheck-01 `reviews/S02/design-recheck-review.md` (FAIL 1 HIGH + 2 MEDIUM + 3 LOW; 10/13 closed), logs show `model: gpt-6.3-astra`; no S02 implementation/tests/containers run.
- S01 remains verified at `8a8fedc`/`1c62ec0`; unchanged by S02 design.

Model profile, dataset version, costs, untested paths:
- Demo synthetic `s01-v1`; no live model/paid calls. Untested: all S02 implementation until built.

Read-only review. Do not edit, deploy or contact external recipients.
Return severity, file:line, concrete failure and fix per finding.
List remaining risks and missing evidence separately.
