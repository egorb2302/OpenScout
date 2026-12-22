Review request for Codex

Project / module / specification revision: Scout / S05 (Search and RAG) / specification 0.1 (`Scout-Spec-v0.1.md`, SHA-256 `B4D7CDE709A45BDE9EC466CF3B1A62070FAB692F3B3FACBAE866775406C868DD`)

Review type: design contract recheck-01

Goal and user-visible behavior:
S05 adds workspace-scoped exact vector search over active ready generations, passage context opening, context assembly with exact citations and abstention, async question runs with idempotency, a deterministic offline reference/demo answer model, and a live OpenAI-compatible HTTP provider seam tested only against a loopback stub (no external calls/keys). Plan revised to revision 2 after design review `reviews/S05/design-review.md` (fix first: 0 critical, 4 high, 10 medium, 2 low).

Repository, branch, base..head, uncommitted changes if any:
- Repository: `D:\projwcts\OpenScout`, branch `main`, base `7e2c8c5` (S04 verified/pushed).
- S05 implementation not started; design-only files `reviews/S05/plan.md` (revision 2), `reviews/S05/design-request.md`, `reviews/S05/design-review.md`, this request, logs.
- Spec SHA-256 matches.

Resolution of design findings in `reviews/S05/plan.md` revision 2 (see §5 for the complete mapping table):
- F1 HIGH interrupted provider call repeated after reclaim: added `question_run_calls` (call_index 1..2 initial/repair, reserved/completed/failed/ambiguous, claim_epoch, per-call tokens/cost/latency/validation codes); reservation committed before dispatch; valid completion + final save atomic; invalid initial + repair reservation atomic; any `reserved` row on reclaim fails run `model_call_ambiguous` with no further dispatch; DB caps 2 calls; crash tests assert one stub request.
- F2 HIGH unauthorized payload after delete/exclude: before every dispatch authorization+reservation tx locks workspace FOR SHARE → selected source rows sorted FOR SHARE → run FOR UPDATE, fresh fence, rechecks source deleted/archived/excluded, current version, active ready generation; initial drops ineligible passages or abstains; repair aborts `context_changed` with zero request; reservation commit is the authorization point and unavoidable in-flight disclosure is documented; tests count stub requests.
- F3 HIGH deleted excerpts retained in free text: added `run_context_passages` provenance; source delete finds all runs whose selected context included the source and conservatively clears ALL claim texts (all statuses evidence_lost), missing_evidence=[], deleted-source citation quote/offsets/page/heading/hash; surviving-source citation quotes kept; run.evidence_lost=true; final save applies same scrub if deletion wins race; tests include deleted sentinels in missing_evidence/not_confirmed/claims citing another source.
- F4 HIGH budgets/ceilings: added `live_model_max_input_tokens` (UTF-8 byte upper bound), `live_model_max_output_tokens` (`max_tokens` sent), `question_run_timeout_seconds`, `live_model_max_cost_usd`; conservative reservation cost per call stored; remaining-budget checks before repair; fail closed `model_cost_limit_unverifiable`/`model_cost_limit_exceeded`/`model_cost_unknown`/`run_timeout`; unknown cost allowed only without ceiling.
- F5/F6 MEDIUM SQL: materialized eligible CTE filters `vector_dims(e.vector) = :dimension` before outer distance + CASE dimension/norm guards; only NULL/undefined scores excluded, finite zero and negative retained/ranked; mixed 16/384 active generations and zero>negative tests.
- F7 MEDIUM budgets: `MAX_PASSAGE_CHARS=4000` oversized skip/coverage, `RAG_CONTEXT_MAX_CHARS=12000`, heading ≤500, request UTF-8 ≤65536 and live input byte bound, drop-lowest/abstain; search/passage quote display ≤8000 else quote_omitted; tests 300k single token/long heading.
- F8 MEDIUM page: citation page resolved at absolute quote char_start from immutable version page_map; start page for multi-page; cross-page test.
- F9 MEDIUM reference long sentences: sentence spans ≤1000; overlong/punctuation-free extract bounded exact spans around matched terms (≤1000 chars, word boundary, exact offsets); drop invalid/abstain if none; missing_evidence truncated ≤500.
- F10 MEDIUM link FK: `run_claim_citations` includes run_id with composite FKs to `(run_id, id)` uniques on claims/citations; cross-run/cross-workspace insert tests.
- F11 MEDIUM transport/config: HTTPS required except loopback http 127.0.0.1/localhost/[::1]; reject credentials/query/fragment; httpx follow_redirects=False, trust_env=False, no retries, 3xx rejected, streaming response cap during read, timeout; run stores `live_config_hash` (base_url|model_id|sha256(key)); each dispatch requires match else `model_config_changed` zero request.
- F12 MEDIUM heartbeat: starts immediately after claim covering retrieving/answering/final-save; renewal failure sets stop event checked before retrieval/dispatch/save; retrieval timeout + run deadline; tests.
- F13 MEDIUM deletion race: enqueue validates filter ids (deleted 404); execution retrieval skips deleted/archived/excluded with coverage.skipped.deleted and abstains when none; queued-then-deleted run no 404; tests.
- F14 MEDIUM failed run diagnostics: fenced transition to answering persists retrieval_config/corpus_revision/candidate_ids/coverage + provenance before dispatch; failure saves keep these plus call/usage/validation metadata; stale writes nothing; tests.
- F15 LOW DELETE guard: delete triggers on question_runs/run_claims/run_citations reject direct DELETE unless `scout.allow_run_history_delete=on`; tests direct rejected/cascade with GUC.
- F16 LOW verification: computed `not_available`/`no_citations`/`verified`/`partially_lost`/`lost` with counts + semantic_entailment not_evaluated; historical vs current separated.

Questions for recheck:
1. Verify F1–F16 are closed and revision 2 is internally consistent across schema/triggers/call protocol/context/API/worker/locking/deletion/tests (watch for new contradictions or lock-order/race holes).
2. Confirm no remaining blocker and state whether implementation can start.
3. Note any residual advisory that can be implemented safely within revision 2.

Read-only review. Do not edit or deploy. Return `[critical|high|medium|low] file:line — problem — concrete fix`, remaining risks/missing evidence, and final `Verdict: ship` or `Verdict: fix first` with counts per severity per `D:/Vibecoding/opencode/review.md`.
