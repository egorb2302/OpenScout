Review request for Codex

Project / module / specification revision: Scout / S05 (Search and RAG) / specification 0.1 (`Scout-Spec-v0.1.md`, SHA-256 `B4D7CDE709A45BDE9EC466CF3B1A62070FAB692F3B3FACBAE866775406C868DD`)

Review type: design contract recheck-03

Goal: close the remaining contradictions from `reviews/S05/design-recheck-02-review.md` (fix first: 0 critical, 2 high, 3 medium, 2 low) in `reviews/S05/plan.md` revision 4 and approve implementation start if no blockers remain.

Repository, branch, base..head, uncommitted changes if any:
- Repository: `D:\projwcts\OpenScout`, branch `main`, base `7e2c8c5` (S04 verified/pushed).
- S05 implementation not started; design-only files `reviews/S05/plan.md` (revision 4), requests/reviews/logs.
- Spec SHA-256 matches.

Resolution of recheck-02 findings in revision 4 (see §7):
- F1 HIGH: unified expiry/ambiguous failure sets `completed_at = clock_timestamp()` and clears only lease (never clears completed_at), satisfying failed CHECK; wording fixed in D-081/D-082; tested on real PostgreSQL.
- F4 HIGH: `question_run_calls` completed outcomes allow `model_cost_unknown` and `model_cost_limit_exceeded`; cost-unknown/over-ceiling after valid provider response records call completed cost outcome while run fails closed with same error code and no claims/citations; both transitions tested on real DB checks/triggers.
- F2 MEDIUM: cancelled/not_dispatched write only while run-row fence is still valid and deadline not expired; if fence lost/lease or deadline expired worker writes NOTHING; unified expiry handler decides with reserved → ambiguous priority; race test cancel vs reaper.
- F20 MEDIUM: malformed usage split: with cost ceiling configured → call completed outcome `model_cost_unknown`, cost null, run failed `model_cost_unknown` (fail closed, no claims); without ceiling → malformed/missing usage in 200 response → `model_rejected` non-retryable no repair; loopback tests both.
- F21 MEDIUM: single `measure_provider_request(messages, settings, remaining_cost)` helper used by context selection and initial/repair reservation; computes full serialized HTTP JSON request payload (model/messages/repair/max_tokens/response_format) bytes + overhead (`live_model_chat_overhead_tokens` when set, else 0 when no ceiling; ceiling requires configured), input_bound, reserved_cost; context selection skips passages until the actual request fits byte/input/cost limits (no boundary failure); repair measured independently; boundary test reduces context.
- F19 LOW: source-delete scrub targets only `status='ready'` runs; failed runs always `evidence_lost=false` (failure save sets false); active authorized runs handled at final save; tests.
- F22 LOW: error code is `model_cost_limit_unverifiable` everywhere.

Questions:
1. Confirm F1, F4, F2, F20, F21, F19, F22 are closed with no new contradiction across schema/triggers/call protocol/SQL/worker/API/tests.
2. Confirm no remaining blocker and state `Verdict: ship` so implementation can start.

Read-only review. Do not edit or deploy. Return findings in `[critical|high|medium|low] file:line — problem — concrete fix` format, remaining risks/missing evidence, and final `Verdict: ship` or `Verdict: fix first` with counts per severity per `D:/Vibecoding/opencode/review.md`.
