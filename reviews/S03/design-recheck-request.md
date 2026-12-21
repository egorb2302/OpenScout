Review request for Codex

Project / module / specification revision: Scout / S03 (Parsing and background processing) / specification 0.1 (`Scout-Spec-v0.1.md`)

Review type: design contract recheck

Goal and user-visible behavior:
S03 adds TXT/MD/PDF upload and vacancy text paste, durable ingestion jobs with lease/retry/checkpoints and idempotency, opaque original-file storage outside web-root, exact page maps and normalized offsets, atomic publication of new versions without disturbing the previous ready version, a separate Python worker process, cleanup of files/jobs on source delete, and limits/negative cases. Acceptance: scanned PDF with no text marked (`failed`, `needs_ocr`), corrupted PDF version fails without changing previous ready version, interrupted import replayed after lease expiry/retry without duplicate publication. Plan was revised to revision 2 after first design review `reviews/S03/design-review.md` (verdict fix first: 0 critical, 4 HIGH, 7 MEDIUM, 2 LOW).

Repository, branch, base..head, uncommitted changes if any:
- Repository: `D:\projwcts\OpenScout`, branch `main`, base `13ec4c9` (S02 verified and pushed).
- S03 implementation has not started. Design-only files: `reviews/S03/plan.md` (revision 2), `reviews/S03/design-request.md`, `reviews/S03/design-review.md`, this request. No S03 code/migration/tests yet.
- Specification copy `Scout-Spec-v0.1.md` SHA-256 `B4D7CDE709A45BDE9EC466CF3B1A62070FAB692F3B3FACBAE866775406C868DD`.

Resolution of previous findings in `reviews/S03/plan.md` revision 2:
- F18 HIGH stale import overwrites newer version: `ingestion_jobs.base_version_id` snapshot (incl. NULL) checked under workspace→source→job locks before publish; mismatch fails `version_conflict` terminal and keeps current; sync S02 append / NULL first-import races covered.
- F19 HIGH long parse stalls queue: isolated child parsing + independent lease heartbeat task with attempt check; wall timeout `SCOUT_PARSE_TIMEOUT_SECONDS`; finite `max_attempts` with `attempts_exhausted` reaper; DB-now lease check after lock waits; stale worker stops.
- F20 HIGH decompressed resource limit: parser runs in separate `scout.parse_child` subprocess with pypdf `Configuration` caps (declared stream length, zlib/LZW/RunLength/JBIG2/brotli max output, decoding work budget, buffer sizes, stream parse budget), POSIX RLIMIT_AS, parent timeout/output caps, cumulative extracted text budget; terminal `resource_limit`/`parse_timeout`.
- F21 HIGH irreversible cleanup loss: durable `storage_cleanup` queue row `object_key` written in same transaction as source delete/terminal cleanup; worker idempotently deletes files with retry/backoff and confirms; orphan reconciliation with grace period; tests for crash after commit/unlink failure/restart.
- F22 MEDIUM undefined commit: no unconditional delete after commit error; new-session verification by dedup_key/request_hash/original_key keeps file+job on successful commit, deletes/queues on confirmed rollback, leaves for orphan reconciliation if DB unreachable; fault-injection test scenarios.
- F23 MEDIUM checkpoint contract: retained for retryable publication failure (`source_archived`, `internal_error`) and lease interruption, cleared after ready/terminal/cancel/delete/invalid; validation checks schema/parser_rev/original_sha256/content_hash/page_map/page_count.
- F24 MEDIUM corrupted original after checkpoint: size+SHA-256 original verification before publish even with checkpoint; mismatch `original_corrupt` terminal preserves previous version; checkpoint resume test uses instrumented parser.
- F25 MEDIUM citation bounds: half-open `[start,end)` Python Unicode code-point intervals in normalized text; contiguous page-partition ranges, separator ownership preceding page, empty pages zero-length, multi-page quotes start page; raw-to-normalized mapping explicitly limited to normalized text + physical page; validator/tests.
- F26 MEDIUM title privacy: explicit required title for create/upload, never derived from filename; sentinel filename absent DB/API/logs; multipart version append title omitted snapshots source.title under lock.
- F27 MEDIUM stage uniqueness/result link: `result_version_id` + base/result composite FKs cleared before purge; S04 uniqueness `(workspace_id, version_id, stage, index_config_id)` recorded as later decision; dedup_key only HTTP idempotency.
- F28 MEDIUM partial malformed PDFs: `PdfReader(strict=True)`, all pages extracted, any error/partial recovery rejected `invalid_pdf`; partially readable page1/page2 corrupt test.
- F29 LOW lease/attempt CHECK: `(stage='parsing') = (lease_until IS NOT NULL)`, parsing attempt>0, attempt<=max_attempts; claim/reaper rules.
- F30 LOW optional title: snapshot `source.title` under lock at job creation; required version metadata.
- Mandatory reviewer scenarios added to plan section 9 (A→B/stale A/sync append/NULL first import; slow lease/lost heartbeat/exhausted attempts/next job; crash after delete commit/unlink failure/restart cleanup; undefined commit creation/replay; corrupted original/partial readable PDF/resource budget; CRLF/NFC/emoji/empty pages/separator citations; shared contents with different page maps/delete one source; real migration over populated S02/demo digest/downgrade refusal).

Questions for recheck:
1. Verify each F18–F30 is fully and coherently closed in plan sections 3–10; call out any remaining blocker or contradiction.
2. Check new protocol interactions for edge cases: base_version/result FKs and source purge ordering, cleanup queue same-tx semantics and orphan grace, idempotency creation under workspace lock with file write and undefined commit, lease heartbeat vs child timeout vs max_attempts, checkpoint validation + original integrity, strict PDF partial failure/resource limits.
3. Confirm the revised test/acceptance matrix and docs/learning scope; state remaining risks/advisories; say whether implementation can start.

Read-only review. Do not edit, deploy or contact external recipients.
Return severity, concrete failure/fix, remaining risks/missing evidence and verdict per `D:/Vibecoding/opencode/review.md` format.
