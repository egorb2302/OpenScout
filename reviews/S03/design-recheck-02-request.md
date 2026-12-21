Review request for Codex

Project / module / specification revision: Scout / S03 (Parsing and background processing) / specification 0.1 (`Scout-Spec-v0.1.md`)

Review type: design contract recheck-02

Goal and user-visible behavior:
S03 adds TXT/MD/PDF upload and vacancy text paste, durable ingestion jobs with lease/retry/checkpoints and idempotency, opaque original-file storage outside web-root, exact page maps and normalized offsets, atomic publication of new versions, a separate Python worker process, cleanup of files/jobs on source delete, and limits/negative cases. Plan revised to revision 3 after design review (`design-review.md`, fix first 4H+7M+2L) and first design recheck (`design-recheck-review.md`, fix first 3H+3M; F18/F20/F24/F25/F26/F27/F29/F30 closed; F19/F21/F28 high and F22/F23 partial, new F31).

Repository, branch, base..head, uncommitted changes if any:
- Repository: `D:\projwcts\OpenScout`, branch `main`, base `13ec4c9` (S02 verified and pushed).
- S03 implementation has not started. Design-only files: `reviews/S03/plan.md` (revision 3), design requests/reviews/logs under `reviews/S03/`, this request. No S03 code/migration/tests yet.
- Specification copy SHA-256 `B4D7CDE709A45BDE9EC466CF3B1A62070FAB692F3B3FACBAE866775406C868DD`.

Resolution of recheck findings in `reviews/S03/plan.md` revision 3:
- F19 HIGH expired lease: all lease/claim/heartbeat/checkpoint/failure/publication predicates use `clock_timestamp()` (not transaction-fixed `now()`); heartbeat requires `lease_until > clock_timestamp()`; publication locks workspace→source→job, then validates `attempt=claimed AND attempt>0 AND stage='parsing' AND lease_until > clock_timestamp()` in SQL before any mutation/branch including source_archived; lock-wait-longer-than-lease, heartbeat-expired, stale-attempt source_archived tests; §6/§9.4.
- F21 HIGH orphan reconciliation deletes active import: creation takes `pg_advisory_xact_lock(hashtextextended(object_key,0))` inside workspace-lock transaction before writing temp/final file and holds through commit; reconciliation, tmp cleanup and cleanup-queue worker take same advisory lock then re-check DB references (versions/jobs) with fresh READ COMMITTED statement before enqueue/delete; grace period second layer; active creation commit/rollback vs reconciliation tests; §4/§9.2.
- F28 HIGH pypdf swallowed XForm errors: pinned exact pypdf version; child captures pypdf logger warnings and `warnings.catch_warnings(record=True)` during open/extraction; ANY pypdf warning/exception/partial recovery → terminal `invalid_pdf` no partial publish; corrupted XForm page-2 fixture; child stderr/diagnostics never forwarded/logged; Configuration compatibility verified; §5/§9.2.
- F22 MEDIUM undefined commit verification: on COMMIT error, new session first re-acquires workspace row `FOR UPDATE` (waits for original creation tx outcome), then separate READ COMMITTED SELECT checks job by dedup_key/request_hash/original_key; keep file/return job on success, remove/queue only after confirmed rollback, leave for advisory-locked orphan reconciliation if DB unreachable; delayed-commit/fault-injection tests; §6/§9.5.
- F23 MEDIUM last-attempt retryable error: retryable `source_archived`/`internal_error` on `attempt >= max_attempts` finalizes terminally (clear checkpoint/title/metadata, enqueue original cleanup, stripe retryable false/retry 409); reaper expired parsing at max_attempts also terminal-cleans; tests; §5/§6/§9.5.
- F31 MEDIUM temp files: temp path `tmp/<32-hex>.part` shares object advisory-lock key; reconciliation scans tmp files older than `SCOUT_STORAGE_TMP_GRACE_SECONDS`, locks and deletes only stale/unreferenced; active-writer/crash-leftover tests; §4/§9.2.
- Mandatory tests added to §9 for all six recheck findings plus previous reviewer scenarios (lock wait > lease, undefined commit sync, reconciliation during active write, XForm partial, last-attempt cleanup, stale temp cleanup).

Questions for recheck:
1. Verify F19/F21/F22/F23/F28/F31 are closed and no revision 3 edit reintroduced a contradiction; check base/result FKs, cleanup queue, advisory locks, clock_timestamp semantics, child diagnostics, idempotency verification.
2. Confirm remaining risks are implementation-verification items (Windows rlimit memory check, pinned pypdf Configuration compatibility, no PDF content in child stderr/worker logs) and state whether implementation can start.

Read-only review. Do not edit, deploy or contact external recipients.
Return severity, concrete failure/fix, remaining risks/missing evidence and verdict per `D:/Vibecoding/opencode/review.md` format.
