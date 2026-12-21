Review request for Codex

Project / module / specification revision: Scout / S03 (Parsing and background processing) / specification 0.1 (`Scout-Spec-v0.1.md`)

Review type: design contract recheck-03

Goal and user-visible behavior:
S03 adds TXT/MD/PDF upload and vacancy text paste, durable ingestion jobs with lease/retry/checkpoints and idempotency, opaque original-file storage outside web-root, exact page maps and normalized offsets, atomic publication of new versions, a separate Python worker process, cleanup of files/jobs on source delete, and limits/negative cases. Plan revised to revision 4 after design review (4H+7M+2L), recheck-01 (3H+3M; F18/F20/F24/F25/F26/F27/F29/F30 closed), and recheck-02 (1H+2M; F21/F28/F31 closed; F19/F22/F23 partial).

Repository, branch, base..head, uncommitted changes if any:
- Repository: `D:\projwcts\OpenScout`, branch `main`, base `13ec4c9`.
- S03 implementation not started; design-only files `reviews/S03/plan.md` (revision 4), earlier request/review/log artifacts, this request. No S03 code/migration/tests.
- Spec copy SHA-256 `B4D7CDE709A45BDE9EC466CF3B1A62070FAB692F3B3FACBAE866775406C868DD`.

Resolution of recheck-02 findings in `reviews/S03/plan.md` revision 4:
- F19 HIGH: heartbeat, checkpoint save, failure update and publication use two-step protocol: lock job row `SELECT ... FOR UPDATE` first, then separate fresh SQL check `attempt == claimed AND attempt > 0 AND stage='parsing' AND lease_until > clock_timestamp()`; only then mutate; claim/reaper re-check under lock with fresh clock; tests hold job row locked longer than lease before heartbeat, checkpoint, failure and publication and assert no mutation/publication; §6/§9.4.
- F22 MEDIUM: undefined-commit verification after workspace-lock wait queries job by unique `(owner,workspace,operation,dedup_key)` first (never jointly with original_key), compares request_hash; any found job is committed success and returned/kept even if worker terminal-cleaned original_key; missing job after lock still separately checks version/job/cleanup references to our original_key before cleanup; tests include successful commit + worker terminal cleanup before verification, rollback, delayed commit, DB unavailable; §6/§9.5.
- F23 MEDIUM: retry error precedence fixed: access 404 job_not_found → source deleted 404 source_deleted → non-failed/terminal/exhausted 409 job_not_retryable regardless of archive → retryable failed attempt<max with archived source 409 source_archived → 202 queued; tests before/after unarchive for retryable source_archived and last-attempt terminal; §6/§9.5.

Questions for recheck:
1. Verify F19/F22/F23 are closed and plan revision 4 is internally consistent; confirm no remaining blocker or contradiction.
2. Confirm remaining items are implementation-verification checks (Windows memory/rlimit, pinned pypdf Configuration compatibility/version in lock, no PDF content in stderr/logs) and state whether implementation can start.

Read-only review. Do not edit, deploy or contact external recipients.
Return severity, concrete failure/fix, remaining risks/missing evidence and verdict per `D:/Vibecoding/opencode/review.md` format.
