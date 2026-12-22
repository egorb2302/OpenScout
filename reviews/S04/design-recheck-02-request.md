Review request for Codex

Project / module / specification revision: Scout / S04 (Chunking and vectors) / specification 0.1 (`Scout-Spec-v0.1.md`, SHA-256 `B4D7CDE709A45BDE9EC466CF3B1A62070FAB692F3B3FACBAE866775406C868DD`)

Review type: design contract recheck-02

Goal and user-visible behavior:
S04 adds versioned heading/paragraph chunking, a local offline embedding model, pgvector storage, index generations and reindexing, atomic index readiness with previous-version/previous-index preservation, active-generation switching/rollback, source-deletion cleanup of chunks/vectors/cache, APIs for reindex/generation inspection/activation, tests/evidence/docs and a Russian learning packet. Acceptance: repeated indexing/reindex does not call the embedding model again; dimension change creates a separate generation; RU/EN tests; practice writes cosine similarity for three vectors, handles zero and compares order with SQL. Plan revised to revision 3 after design rechecks (`reviews/S04/design-review.md` fix first 5H/11M/1L; `reviews/S04/design-recheck-review.md` fix first 3H/8M/1L).

Repository, branch, base..head, uncommitted changes if any:
- Repository: `D:\projwcts\OpenScout`, branch `main`, base `bbbf341` (S03 verified/pushed).
- S04 implementation not started; design-only files `reviews/S04/plan.md` (revision 3), earlier review/request/this request; no S04 code/migration/tests yet.
- Spec copy SHA-256 `B4D7CDE709A45BDE9EC466CF3B1A62070FAB692F3B3FACBAE866775406C868DD`.

Resolution of recheck-01 findings in `reviews/S04/plan.md` revision 3 (see §9 second table for full mapping):
- R1/F6 HIGH publication order: `chunk_slice_id` may be assigned while stage=`embedding`; final transaction creates/reuses slice+chunks, assigns generation slice, inserts embeddings, then guarded UPDATE embedding→ready with trigger completeness; direct INSERT ready forbidden; chunks trigger rejects adding chunks to slice referenced by ready generation; sync/new-version staging uses same order (D-063/D-066/D-069).
- R2/F5 HIGH ABA: `version_index_state.activation_revision` monotonic; generation captures expected active id + expected revision; auto-activation requires both match else ready/inactive; explicit activate increments revision; A→B→A test (D-063/D-066/D-069).
- R3/F2 HIGH cancelled jobs refs block cache cleanup: source purge explicitly deletes `embedding_cache_refs` for all `ingestion_jobs` of source including retained S03 cancelled rows and all generations/versions before cache sweep; test delete during embedding after first batch (D-067/D-070).
- R4/F8 MEDIUM lock release before save: session-level `pg_advisory_lock` on cache connection held across compute and same-session/same-transaction cache+refs+counters save/commit; unlock after commit/fence failure; second worker waits/rechecks uses persisted row/ref no model call (D-067).
- R5/F2/F8 MEDIUM deadlock order: unified cache sorted advisory locks → job/generation row; purge/terminal lock workspace→source→jobs→versions and never acquire cache advisory locks while holding job/version locks; barrier concurrent delete-during-compute test (D-067/D-070/D-071).
- R6/F2 MEDIUM NULL unique duplicates: two partial unique indexes `(cache_id, job_id) WHERE job_id IS NOT NULL`, `(cache_id, generation_id) WHERE generation_id IS NOT NULL`, check exactly one non-null; idempotent refs (D-063/D-067).
- R7/F7 MEDIUM direct INSERT ready / chunks into ready slice: direct INSERT ready rejected, ready only checked embedding→ready update, chunks INSERT/UPDATE blocked when slice referenced by ready generation; bypass tests (D-063).
- R8/F3/F4 MEDIUM overlap=0/min step: next start = end - min(overlap, max(0,end-start-1)); overlap=0 -> next start=end (no forced overlap); strict progress on end; min-step claim only full-size windows; zero-overlap and single-token-first-paragraph tests (D-064/§4).
- R9/F12 MEDIUM page-boundary split with overlap=0: page-boundary token context rule shifts end before boundary when safe or forces next overlap ≥1 (≤60) when boundary splits long paragraph; token 450 overlap=0 and cross-page requirement tests (D-064/§4).
- R10/F5 MEDIUM transition table: explicit generation/activation/CLI transition table including legacy first index absent state, existing queued/building intent updates, ready ignores pointer changes, failed requeue resets intent, CLI `--activate` behavior; ABA test (D-069).
- R11/F2 MEDIUM retryable refs: refs/cache retained across retryable failures (source_archived/internal_error attempt<max); removed only ready/terminal/cancel/source delete; terminal predicate unified (D-067/D-070).
- R12/F9 LOW hash wording: single definition request_hash over canonical raw validated body preserving explicit fields + source_id only; resolved config separate; replay before mutable checks/defaults (D-063/D-069).

Questions for recheck:
1. Verify R1–R12 are closed and revision 3 is internally consistent across schema/triggers/publication order/activation table/cache locking/purge/window rules/API wording.
2. Confirm no remaining blocker or contradiction and state whether implementation can start.

Read-only review. Do not edit or deploy.
Return severity, file:line, concrete failure/fix, remaining risks/missing evidence, and final `Verdict: ship` or `Verdict: fix first` with counts per severity per `D:/Vibecoding/opencode/review.md` format.
