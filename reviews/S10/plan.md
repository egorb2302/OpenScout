# S10 — Delivery and case — design contract

Module: S10 — Delivery and case.
Baseline: published `90457bd` (S09 complete; base `7909e69` plus S09).
Specification: `Scout-Spec-v0.1.md` revision 0.1 (lines 5, 168–174, 214–221, 243–249).
Review policy: OpenCode flow. The real Codex CLI (`gpt-6.3-astra`, medium) is the independent reviewer through `scripts/codex-review.mjs` for the release range; front pre/post remain Codex gate verdicts. The lead owns the contract, implementation and evidence.

## Binding Spec Quotes

> ### S10 · Поставка и кейс
>
> Зависит от S09.
>
> - [ ] **Реализация.** Проверить запуск с нуля, удаление данных, документацию, метрики, демо и известные ограничения.
> - [ ] **Приёмка.** Незнакомый тестировщик получает первый отчёт без помощи. Демо без секретов, история и отчёт согласованы.
> - [ ] **Практика с Егором.** Воспроизвести ошибку слабого retrieval, показать trace и защитить архитектурный выбор.

Supporting architecture and process quotes:

> - Для каждой таблицы с пользовательскими данными задать владельца, срок хранения и последствия удаления. Резервные копии и кэши учитывать отдельно. В публичный репозиторий, демо, журналы и материалы обучения идут только безопасные примеры. Локальный запуск без внешних API — целевой стартовый бюджет $0 на размещение.
> - Локальная поставка через Compose. Проверки живости и готовности разделены. База и внутренние очереди не выставляются в публичный интернет. Установка с нуля, миграция с предыдущей схемы и повторное заполнение демоданными воспроизводимы. Удаление демоданных не затрагивает личное пространство.
> - Зависимость от S09: S10 closeout records the delivery path, retention and known limits without adding live external provider calls, paid services or public multi-user authentication.

## Decisions

### D-142 — Workspace deletion (API + UI + storage queue)

- Add `DELETE /api/v1/spaces/{space_id}` with `WorkspaceDeleteOut`:
  `{workspace_id, deleted_at, purged_sources, purged_versions, purged_contents, purged_question_runs, purged_career_reports}`.
  Only the server owner's personal workspace can be deleted; `DEMO_WORKSPACE_ID` and any demo-template row return `403 demo_workspace_read_only`; unknown or foreign IDs return `404 workspace_not_found`; a repeated delete returns `404` (the resource is gone).
- Deletion runs in one transaction under the workspace row `FOR UPDATE` lock. For every source row (including existing tombstones), lock the source and purge through the existing source-cleanup boundary: mark deleted, clear current version/title/URI, cancel/clear jobs, queue every original storage key in `storage_cleanup`, delete versions/chunks/embeddings/generations under the existing `allow_version_delete` / `cleanup_source_id` guards, drop unreferenced embedding cache entries and delete unreferenced content under `allow_content_delete`. No source original is deleted synchronously; the worker's `storage_cleanup` path removes opaque files after commit, preserving crash safety.
- Delete workspace question history under `allow_run_history_delete=on` (cascading calls, context passages, claims, citations and links) and career reports under `allow_report_history_delete=on` (cascading documents, versions, requirements, evidence and profile evidence). Delete remaining workspace-scoped rows by cascade (`requirement_overrides`, jobs, caches/refs, index requests, runtime tables). `storage_cleanup` rows deliberately survive workspace deletion so the existing cleanup worker can remove queued opaque files; they contain only opaque object keys, workspace/owner UUIDs and retry metadata.
- No new migration is expected: existing flags/triggers and FKs already express the deletion guards. If verification finds a missing guard, a migration is added only with tests for upgrade/downgrade and no data rewrite.
- UI: each personal workspace row on `/` gets a `Delete` action. It opens the existing dialog pattern with the exact workspace title, states that sources, reports, runs and stored originals are removed (files through the cleanup queue), requires typing the title verbatim in a textarea (multi-line titles with LF/CRLF supported via newline-normalized comparison), and keeps the confirm button disabled until exact match. Escape, backdrop, X and Cancel do not close the dialog while the DELETE request is pending, and stale responses are ignored if the target changed. On success the dialog closes, spaces/meta refresh, and the list stays on a valid page. Delete errors show a human message and keep the dialog open for retry. No destructive action is available on the demo.
- Tests: API/DB tests cover complete table cleanup (sources, versions, contents, jobs, chunks, embeddings, cache, question runs/children, career reports/children, overrides, index requests), queued storage cleanup and worker deletion of files, owner/demo/unknown/foreign/repeated-delete negatives, and isolation of another workspace. UI Playwright covers the typed confirmation, cancel safety, successful deletion and list refresh. Acceptance covers real upload → delete → worker cleanup.

### D-143 — Operator backup and restore CLI

- New `python -m scout.backup` module (`src/scout/backup.py`) with three commands:
  - `backup --output DIR [--database-url URL] [--storage-dir DIR] [--pg-dump PATH]` — URL may also come from `SCOUT_BACKUP_DATABASE_URL` so orchestrators avoid argv secrets; requires an empty/nonexistent output directory; works in a private `0700` staging directory with `0600` temporary files and publishes only its own three artifacts (foreign files in an existing empty output dir survive failures). Opens one `REPEATABLE READ READ ONLY` database transaction, reads table counts, Alembic version and all referenced `source_versions`/`ingestion_jobs` original keys with `original_sha256`/`original_size` expectations, exports a PostgreSQL snapshot (`pg_export_snapshot()` + `pg_dump --snapshot=... --format=custom --no-owner --no-privileges`, holding the transaction open), archives exactly those referenced `originals/<32-hex>` files (missing/symlink/unreadable or metadata-mismatched originals fail closed; unrelated files are never included) and writes `manifest.json` (schema `scout-backup-v1`) last. Manifest contains only timestamps, counts, `alembic_version`, relative file names, sizes and SHA-256 hashes; no database URL, password, absolute paths, document content or secrets. URL passwords from both userinfo and `?password=` query are removed from child argv and passed via `PGPASSWORD`; conflicting values and any other libpq secret query parameter (`sslpassword`, `oauth_client_secret`, or any query key containing `secret`/`password`) are rejected before starting a child process. Database connection failures map to a static `BackupError` with no traceback.
  - `restore --input DIR [--target-database-url URL] --target-storage-dir DIR [--pg-restore PATH]` — target URL may also come from `SCOUT_BACKUP_TARGET_DATABASE_URL`; verifies the backup manifest and archives (every path must match `ORIGINAL_KEY_PATTERN`) before any write; refuses an existing non-empty target database schema (including objects in custom schemas, relations, routines and types in any non-system schema) or storage directory; restores the database with `pg_restore --no-owner --no-privileges --exit-on-error`; extracts storage safely (regular `originals/<32-hex>` members only, no traversal) to a staging directory and moves it into place; then verifies restored `alembic_version`, table counts, that every original key referenced by restored `source_versions`/`ingestion_jobs` is present in the restored storage, and all storage file hashes. Failure leaves a clear error, never silently overwrites existing data.
  - `verify --input DIR` — validates manifest schema, hashes, sizes, archive member safety and recorded invariants without touching a database or target; exits non-zero on corruption.
- Tool discovery: explicit `--pg-dump` / `--pg-restore`, `SCOUT_PG_DUMP` / `SCOUT_PG_RESTORE`, `PATH`, and common Windows PostgreSQL 16–18 install paths; backup needs `pg_dump`, restore needs `pg_restore`, verify needs no tool. PostgreSQL client tools version must be at least the server major version; docs state the requirement.
- Credentials are passed to child tools through the environment (`PGPASSWORD`), never logged or put in manifest/evidence. Backup/restore output is local operator-managed; there is no scheduler/retention daemon. Docs state backups are point-in-time copies that still contain deleted personal data until the operator rotates/destroys them; workspace/source deletion does not rewrite existing backups.
- Tests: unit tests for manifest validation, zip safety, tamper detection and no-secret manifest; integration test performs `backup` → `verify` → `restore` into a fresh temporary database and storage directory and checks database counts + restored files, plus negative cases (existing target, corrupted hash).

### D-144 — Delivery verification, metrics, demo and known limits

- Acceptance extends local from 22 to 23 checks (`s10_delivery`) and isolated container from 15 to 16 (`container_s10_delivery`).
  - Local `s10_delivery` starts a fresh migrated database + fresh storage + production web bundle + API + worker, follows the documented first-report path through the UI (create workspace, add three starter sources, wait ready, ask a question, open exact citation, create Compare report, export Markdown, inspect Runs history), verifies report/export/history consistency and no browser storage; verifies uploaded original exists on disk, runs backup+verify+restore into a fresh second database/storage and checks restored counts/files, then deletes the workspace via the UI typed confirmation and verifies all workspace rows are gone, API returns 404, and the worker cleanup removes the original file; scans demo/repository/evidence for secrets; writes `reviews/S10/evidence/s10-delivery.json`, `s10-ui-trial.json`, backup manifest copy and metrics summary.
  - Container `container_s10_delivery` runs in the isolated Compose project: creates a personal workspace through the real image, adds a starter/text source through the worker, creates a report and run history entry, verifies list/detail consistency, deletes the workspace through the API, verifies 404/list removal and demo 403; existing seed/demo/volume checks stay green.
- Delivery metrics: reuse existing S08 evidence/metrics (`reviews/S08` / fresh `s08-evaluation.json`) with measured Recall@5, MRR, nearest-rank p50/p95 latency, citation validity, refusals target, costs; add measured clean-start/report/delete/backup timings from the S10 acceptance run; write `reviews/S10/evidence/delivery-metrics.json` and `docs/metrics.md`. No new telemetry service, no live paid calls.
- Docs: update `README.md` (S10 status, exact first-report walkthrough, workspace delete, backup/restore, known limits), `REVIEW.md` (S10 scope/acceptance/limits/verification commands), `PRODUCT.md` (S10 acceptance state), `docs/decisions.md` (D-142–D-145), `docs/progress.md` (S10 row and journal), add `docs/data-retention.md` (table/owner/retention/deletion/cache/backup matrix), `docs/metrics.md`, and `CASE.md` (portfolio case study using only measured evidence and explicit limits). Remove stale "workspace deletion/backups deferred to S10" statements where they now conflict; keep live external provider/Langfuse loopback-only and public auth out of scope.
- Demo/secret check: seeded demo stays synthetic and read-only; no secrets in repository, demo fixtures, manifests or evidence; secret scan covers generated password/fake sentinels; history/report/export reflect the same workspace snapshot and dated IDs.

### D-145 — Learning packet S10

- Add Russian `learning/S10/index.md` and `review.md`: delivery/retention/backup theory, data path and files, reproducible clean-start + weak-retrieval trace exercise using the real S08 evaluation artifact/CLI and trace JSONL, negative scenario (weak retrieval or stale evidence), five interview questions, architecture defense notes and unsolved exercise; learning status stays `pending` until Egor.

## Verification Matrix

- Targeted Python tests for workspace deletion and backup/restore; full pytest once before release.
- Ruff check/format, mypy.
- Web unit tests, production build, Playwright E2E (including S10 delete flow).
- Local acceptance 22 → 23 `s10_delivery`.
- Isolated container acceptance 15 → 16 `container_s10_delivery`.
- Front affected-route/final capture for Spaces delete dialog and mobile 320/375; existing direction contract and approved comp unchanged (no redesign).
- Codex stage review of `90457bd..HEAD`, fix batch if findings, `check-review.mjs`, then push to main after marker.

## Out of Scope

- No public multi-user authentication, no public internet deploy, no paid/live external calls, no Langfuse live verification, no ANN index, no OCR/PDF table recognition, no automatic backup scheduler, no update flags/branches.
