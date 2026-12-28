# Data retention, deletion and backup policy

Scout is a single-owner local workspace. Every personal row carries `owner_id` and `workspace_id` where applicable; the fixed synthetic demo workspace and hidden evaluation workspace are separate. This policy matches the implemented `DELETE /api/v1/spaces/{space_id}` path, source deletion, cleanup worker and `python -m scout.backup` CLI.

| Data group | Owner scope | Kept while | On source delete | On workspace delete | Backup / cache note |
|---|---|---|---|---|---|
| `workspaces` | `owner_id` | Workspace exists | unchanged | Row deleted in the workspace transaction | Included in backups until operator rotation |
| `sources`, `source_versions`, `contents` | `owner_id` / `workspace_id` | Source active or tombstoned | Source becomes contentless tombstone; versions and unreferenced contents deleted; originals queued | Every source purged, then workspace deleted; all versions/contents gone | Originals are opaque `originals/<32-hex>` files queued in `storage_cleanup`; backups may retain copies |
| `ingestion_jobs` | `owner_id` / `workspace_id` | Job history attached to source | Cancelled, content and original references cleared | Deleted by workspace cascade | No raw file content in job rows |
| `chunk_slices`, `chunks`, `embeddings`, `index_generations`, `version_index_state`, `index_requests` | `workspace_id` | Active generations exist | Deleted under source/version cleanup guards | Deleted with source/workspace cleanup | Embedding cache is workspace-scoped and removed when unreferenced or on workspace delete |
| `embedding_cache`, `embedding_cache_refs` | `workspace_id` | Referenced by jobs/generations | Cleared refs; unreferenced cache sweep | Cache rows deleted with workspace; refs cascade | No raw source text in cache; only vectors and content hash |
| `question_runs`, `question_run_calls`, `run_context_passages`, `run_claims`, `run_citations`, `run_claim_citations` | `owner_id` / `workspace_id` | Workspace exists | Free text and citation quotes scrubbed to loss markers; run rows remain | Deleted under `allow_run_history_delete=on` via workspace delete | Backups may contain old run rows and excerpts until rotation |
| `career_reports`, `career_report_documents`, `career_report_versions`, `career_report_requirements`, `requirement_evidence`, `career_report_profile_evidence` | `owner_id` / `workspace_id` | Workspace exists | Reports marked lost and excerpt text cleared; snapshots remain labelled | Deleted under `allow_report_history_delete=on` via workspace delete | Backups may contain old report snapshots until rotation |
| `requirement_overrides` | `workspace_id` | Workspace exists | Reconciled/removed with report evidence policy | Deleted by workspace cascade | Global to workspace, not to a single report |
| `storage_cleanup` | No FK; carries `workspace_id` / `owner_id` and opaque `object_key` | Until worker deletes file | Row inserted for each original key; removed when file deletion succeeds | Rows survive workspace delete until the worker removes the queued files | No document text or filename; retry metadata only |
| Demo workspace and fixtures | Fixed `DEMO_WORKSPACE_ID` | Repository and seeded demo | Read-only; never deleted by personal APIs | Never affected by personal workspace delete | Synthetic only; public/evidence copies contain no secrets |
| Hidden evaluation workspace | Fixed evaluation owner/workspace IDs | Operator-managed evaluation lifecycle | No personal API access | Not reachable through personal `DELETE /spaces/{id}` | Included if present in a full database backup |
| Application logs | No content fields | Rotated by operator | Route/status/count fields only | No content echoed | Never include document text, questions, filenames, keys or tokens |
| Local verification evidence | Repository/evidence directory | Kept as review history | Not connected to runtime deletion | Not connected to runtime deletion | Secret scan covers generated evidence; no live credentials |

## Deletion semantics

- `DELETE /api/v1/spaces/{space_id}` is personal-only. The demo workspace returns `403 demo_workspace_read_only`; unknown/foreign IDs and repeats return `404 workspace_not_found`.
- The transaction locks the workspace and every source, purges source payloads through the same guarded boundary as source deletion, removes all question/career history, and deletes the workspace and remaining workspace-scoped rows. Original files are removed asynchronously by the worker from `storage_cleanup`, so a crash after commit leaves a retryable cleanup record rather than silent residue.
- `DELETE /api/v1/spaces/{space_id}/sources/{source_id}` remains a reversible-history tombstone operation: content and snippets are removed, while the source tombstone and loss markers remain for audit.

## Backup and restore

`python -m scout.backup backup --output DIR --database-url URL --storage-dir DIR` creates a local point-in-time copy: one repeatable-read snapshot for the PostgreSQL custom dump and the referenced `source_versions`/`ingestion_jobs` original keys, plus `storage.zip` containing exactly those `originals/<32-hex>` files checked against saved `original_sha256`/`original_size` metadata and a hash/count manifest (`scout-backup-v1`). Missing or metadata-mismatched referenced originals fail the backup; unrelated files and arbitrary names never enter the manifest. It never writes database URLs, credentials (URL userinfo, `?password=` or other libpq secret query parameters — `sslpassword`, `oauth_client_secret` and keys containing `secret`/`password` are rejected), content or absolute paths into the manifest; child tools receive the password only through `PGPASSWORD`.

`python -m scout.backup restore --input DIR --target-database-url URL --target-storage-dir DIR` verifies every hash and `ORIGINAL_KEY_PATTERN` path first, refuses a non-empty target database schema or storage directory, restores into a fresh target, and checks restored Alembic revision, table counts, storage hashes and that every original key referenced by the restored database exists in restored storage. `python -m scout.backup verify --input DIR` checks the backup offline.

Backups are local operator-managed copies. There is no scheduler or automatic retention daemon. A backup taken before a delete still contains the old data; rotate and destroy local backups according to the operator's retention policy. Restore only into a fresh local database and empty storage directory, then re-run `python -m scout.backup verify` and the delivery smoke check.
