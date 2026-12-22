Review request for Codex

Project / module / specification revision: Scout / S05 (Search and RAG) / specification 0.1 (`Scout-Spec-v0.1.md`, SHA-256 `B4D7CDE709A45BDE9EC466CF3B1A62070FAB692F3B3FACBAE866775406C868DD`)

Review type: design contract recheck-02

Goal and user-visible behavior:
S05 adds scoped exact vector search over active ready generations, passage opening, context assembly with exact verified citations and abstention, async idempotent question runs, deterministic offline reference/demo answer model, and a live OpenAI-compatible HTTP seam tested only against local loopback stubs. Plan revised to revision 3 after design review `reviews/S05/design-review.md` (fix first 0C/4H/10M/2L) and design recheck-01 `reviews/S05/design-recheck-review.md` (fix first 0C/3H/5M/2L).

Repository, branch, base..head, uncommitted changes if any:
- Repository: `D:\projwcts\OpenScout`, branch `main`, base `7e2c8c5` (S04 verified/pushed).
- S05 implementation not started; design-only `reviews/S05/plan.md` (revision 3), design requests/reviews/logs.
- Spec SHA-256 matches.

Resolution of recheck-01 findings in revision 3 (full table §6):
- F3 HIGH trigger contradiction: triggers now BEFORE INSERT OR UPDATE; allow INSERT of already-cleared lost rows (claim text NULL/status evidence_lost; citation all excerpt fields NULL + evidence_lost_at set) for deletion-race final saves, reject lost rows carrying excerpt/text, keep no-restore UPDATE guard; real PostgreSQL trigger tests.
- F4 HIGH cost reservation excluded repair/framing: reservation uses actual full call payload (system+user+repair message when present) UTF-8 bytes + operator-declared guaranteed `live_model_chat_overhead_tokens`; ceiling requires base_url/key/model+both tariffs+overhead else `model_cost_limit_unverifiable`; enforce full payload bytes/input bound for initial AND repair; repair boundary test; actual > reserved/ceiling or missing usage under ceiling fails closed (`model_cost_limit_exceeded`/`model_cost_unknown`); loopback only validates local math, real provider billing remains external risk.
- F17 HIGH mode omitted from config hash: `live_config_hash = sha256("live|"+base_url+"|"+model_id+"|"+sha256(api_key))`; every live dispatch requires `settings.mode=="live"` and hash match else `model_config_changed` zero HTTP; test mode switch with unchanged credentials.
- F2 MEDIUM repair reservation/authorization split: unified full lock order workspace FOR SHARE→sources sorted FOR SHARE→run FOR UPDATE→call rows in every reservation/completion/final-save tx; repair reservation checked in same completion tx (no separate post-reservation authorization); refused → no reservation; committed-but-undispatched → `cancelled/not_dispatched` zero cost/no ambiguous reclaim.
- F1 MEDIUM expiry priority: unified claim/reaper expiry handler under run row lock: reserved call → `model_call_ambiguous` regardless attempts/deadline; then deadline → `run_timeout`; then attempts → `attempts_exhausted`; then reclaim. Reaper/claim race test at attempt=max_attempts reserved.
- F12 MEDIUM deadline: `deadline_at` persisted at first claim and never reset; all stages and lock waits wrapped in remaining deadline; expiry run_timeout; tests slow retrieval/reclaim/lock wait.
- F9 MEDIUM missing string bound: full `"No supporting sentence for: ..."` truncated as whole to ≤500; test found term + long missing list.
- F18 MEDIUM envelope vs content: provider maps transport/timeout/HTTP/malformed envelope only; valid envelope string content always goes to service validation (`invalid_json` → one repair); tests both.
- F16 LOW verification: priority `not_available`→`lost` (evidence_lost & live=0)→`partially_lost`→`verified`→`no_citations`; consistent `citations_live`/`citations_lost` names.
- F19 LOW provenance: `state` proposed/authorized; pre-dispatch drops remove proposed rows/count `authorization_dropped`; never-authorized drops → abstain `evidence_lost=false`; evidence_lost only from authorized context/citations; failed runs false.
- Recheck note: score computed in materialized `scored` CTE and filtered by alias in outer SELECT.

Questions for recheck-02:
1. Verify F3, F4, F17 and the recheck-01 F1/F2/F9/F12/F16/F18/F19 clarifications are closed with no new contradiction across schema/triggers/call protocol/SQL/worker/API/tests.
2. Confirm no remaining blocker and state `Verdict: ship` so implementation can start.

Read-only review. Do not edit or deploy. Return `[critical|high|medium|low] file:line — problem — concrete fix`, remaining risks/missing evidence, and final `Verdict: ship` or `Verdict: fix first` with counts per severity per `D:/Vibecoding/opencode/review.md`.
