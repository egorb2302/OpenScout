Review request for Codex

Project / module / specification revision: Scout / S04 (Chunking and vectors) / specification 0.1 (`Scout-Spec-v0.1.md`, SHA-256 `B4D7CDE709A45BDE9EC466CF3B1A62070FAB692F3B3FACBAE866775406C868DD`)

Review type: design contract recheck

Goal and user-visible behavior:
S04 adds versioned heading/paragraph chunking, a local offline embedding model, pgvector storage, index generations and reindexing, atomic index readiness with previous-version/previous-index preservation, active-generation switching/rollback, source-deletion cleanup of chunks/vectors/cache, APIs for reindex/generation inspection/activation, tests/evidence/docs and a Russian learning packet. Acceptance: repeated indexing/reindex does not call the embedding model again; dimension change creates a separate generation; RU/EN tests; practice writes cosine similarity for three vectors, handles zero and compares order with SQL. Design plan revised to revision 2 after independent design review (`reviews/S04/design-review.md`, fix first: 0 critical, 5 high, 11 medium, 1 low).

Repository, branch, base..head, uncommitted changes if any:
- Repository: `D:\projwcts\OpenScout`, branch `main`, base `bbbf341` (S03 verified/pushed).
- S04 implementation not started; design-only files `reviews/S04/plan.md` (revision 2), earlier review/request/this request; no S04 code/migration/tests yet.
- Spec copy SHA-256 `B4D7CDE709A45BDE9EC466CF3B1A62070FAB692F3B3FACBAE866775406C868DD`.

Resolution of design-review findings in `reviews/S04/plan.md` revision 2 (see §9 table for full mapping):
- F1 HIGH: monotonic `claim_epoch` on `ingestion_jobs` and `index_generations`; claim increments epoch + attempt; all heartbeat/cache/failure/publication/state guards compare claim_epoch + stage + fresh lease; failed generation requeue may reset attempt=0 but never epoch; tests stale worker after reset/requeue (D-063/D-066/D-071).
- F2 HIGH: `embedding_cache_refs` records active job/generation consumers in same fenced batch transaction; cache cleanup only deletes rows with no published chunk AND no refs, synchronized under cache-key advisory locks; source delete keeps parallel job cache; tests (D-063/D-067/D-070).
- F3 HIGH: window loop requires end > previous_end, paragraph boundary after previous_end, overlap reduction to fit short paragraph, fallback max tokens, strict progress/final n; 450+450 regression test (D-064/§4).
- F4 HIGH: max_tokens 250..800 (min step >=190), caps `MAX_CHUNKS_PER_GENERATION=2000`, `MAX_EMBEDDING_VALUES_PER_GENERATION=2_000_000`, terminal `index_limit_exceeded` before persistence; tests 300k punctuation/dimension 2048 controlled (D-063/D-064).
- F5 HIGH: separate build/activation: `activate_on_ready` default false plus `expected_active_generation_id` snapshot; first generation activates at version publication; reindex builds ready inactive unless expected pointer matches; explicit activate wins; late old build stays ready/inactive; tests (D-063/D-066/D-069).
- F6 MEDIUM: explicit composite UNIQUE targets; `index_generations.chunk_slice_id` nullable→assigned atomically on ready; embeddings carry chunk_slice_id with composite FKs to generation+chunk same slice/version; ready trigger validates completeness/counts/coverage; wrong-slice tests (D-063/§3).
- F7 MEDIUM: DB trigger `version_index_state_ready_only` + service ready-only; trigger freezes ready generation fields/counts/config and embeddings UPDATE, direct DELETE rejected while parent exists, cascade from version purge tested (D-063/D-070).
- F8 MEDIUM: dedupe keys per batch, sorted per-full-key advisory locks + cache re-check before model call, fenced save/refs; explicit guarantee only persisted results reused; concurrent same/different key tests (D-067).
- F9 MEDIUM: request_hash canonical raw validated body preserving presence + source_id; resolved config stored separately; replay checked before mutable source/current-version/default resolution; tests `{}` after settings change and explicit old default distinct (D-063/D-069).
- F10 MEDIUM: exact feature weights/encoding/byte order/sign/accumulate/L2; deterministic fallback coordinate from SHA-256(`fallback:`+text) if nonempty norm zero; punctuation fallback; forced collision test (D-065/§5).
- F11 MEDIUM: stored text untouched (S01 NFC only); chunker never renormalizes; model input normalization separately versioned `scout-lower-v1`; exact offset tests (D-064/D-065).
- F12 MEDIUM: blank-line separators coinciding with page_map page boundaries are not paragraph boundaries; continuous requirement across pages; PDF page-boundary near window limit tests; header/page metadata preserved (D-064/§4).
- F13 MEDIUM: sync `/import-text` and JSON append precompute chunks/embeddings/cache lookup outside DB transactions/locks, then recheck source/workspace under write locks and insert version/slice/chunks/generation/embeddings/state atomically; only persisted cache results reused (D-064/D-071).
- F14 MEDIUM: downgrade refuses if any jobs in chunking/embedding; old `{}` config resolved/persisted at first fenced claim before work; `vector` extension never dropped on downgrade, `IF NOT EXISTS` upgrade; tests job-stage downgrade/config persistence/pre-existing extension (D-063/D-066/D-072).
- F15 MEDIUM: worker cycle processes one ingestion job + one generation (fair bounded); continuous-import starvation test (D-066/D-071).
- F16 MEDIUM: DB counters `embedding_input_count`/`model_input_count` incremented only for texts actually sent to model and structured `embedding_model_call` log event; acceptance captures worker log + DB counters before/after replay/retry/dimension; spy tests (D-063/D-066/D-067/D-072).
- F17 LOW: standalone SQL `VALUES` 3D `vector(3)` exercise independent of generation 8..2048; Python zero -> `None`, SQL CASE/WHERE -> `NULL`/excluded; tests/evidence (D-065/D-068/§5–§6/§8).

Reviewer's open-question decisions incorporated: `local-hash-v1` accepted with documented lexical (non-neural) limits/provider seam; generation uniqueness `(workspace, version, index_config_id)` sufficient, no separate indexing_jobs; atomic publication with bounded sync precompute retained; pgvector exact search/unconstrained `vector` + triggers accepted; no auto-backfill, explicit CLI with coverage/demo indexing; API `202 IndexGenerationOut`/read/activate with separated building/activation; archived source activation allowed for rollback; passages deferred to S05.

Questions for recheck:
1. Verify F1–F17 are closed and revision 2 is internally consistent (schema/composite FKs/unique targets/triggers/limits/algorithm/API/cache/CLI/evidence).
2. Confirm no remaining blocker or contradiction; state if implementation can start.

Read-only review. Do not edit or deploy.
Return severity, file:line, concrete failure/fix, remaining risks/missing evidence, and final `Verdict: ship` or `Verdict: fix first` with counts per severity per `D:/Vibecoding/opencode/review.md` format.
