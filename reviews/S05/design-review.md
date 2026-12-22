# S05 design contract review — revision 1

**Scope:** `reviews/S05/plan.md`, specification 0.1, existing S01–S04 implementation at `7e2c8c5`. Specification SHA-256 verified. Read-only review, no changes or external calls.

## Findings — blockers

[high] reviews/S05/plan.md:120 — **F1.** D-082 reclaims expired runs by repeating retrieval and generation, while D-079 promises at most two model calls per run. A crash after provider acceptance but before final save allows another worker to repeat both calls, lose usage accounting and incur duplicate charges. The final database fence cannot undo an external request. — Persist fenced call reservations before dispatch, enforce the two-call budget across all epochs, distinguish initial and repair calls, and fail ambiguous interrupted live calls explicitly unless the provider guarantees idempotent replay.

[high] reviews/S05/plan.md:123 — **F2.** D-082 permits a worker to transmit an already deleted or newly excluded source. Deletion can commit after retrieval but before the first HTTP request or between an invalid response and repair. Final-save scrubbing happens after disclosure. — Before each live dispatch, perform a short workspace→run locked authorization transaction checking the fresh lease, selected source eligibility, version identity and call reservation. Invalidate stale context before dispatch. Define the authorization point and document that an already authorized in-flight request cannot be recalled.

[high] reviews/S05/plan.md:38 — **F3.** D-077 scrubs only claims linked to deleted citations. D-079 permits arbitrary model-generated `missing_evidence`, uncited `not_confirmed` statements and claims citing source B while reproducing text from source A. These fields can retain deleted excerpts indefinitely, including when A was selected but never cited. This violates specification line 80. — Persist selected source/version provenance independently of citations. On deletion, conservatively clear potentially affected model-generated free text and mark evidence loss, or restrict these fields to server-generated safe values. Apply the same rule during final save after concurrent deletion.

[high] reviews/S05/plan.md:111 — **F4.** D-081 records cost after inference but defines no enforceable preflight cost ceiling, provider output-token limit or total run deadline. A 128 KiB response limit cannot prevent generation charges. This misses specification line 217, especially on repair and reclaim. — Define finite input/output limits, a per-run time and cost policy, conservative reservations before each call and remaining-budget checks before repair. Fail closed when a configured monetary ceiling cannot be evaluated because tariffs or usage are unknown. Preserve explicit unknown-cost reporting where permitted.

## Findings — advisories

[medium] reviews/S05/plan.md:61 — **F5.** D-078 relies on relational predicates to prevent cross-dimension cosine evaluation. PostgreSQL may evaluate the score filter before the generation join has eliminated incompatible embeddings. The proposed `CASE` protects zero norms only. — Guard the distance operator inside `CASE` with `vector_dims(e.vector) = :dimension` and nonzero norms, or materialize the eligible vector relation first. Test mixed dimensions in the same populated database.

[medium] reviews/S05/plan.md:61 — **F6.** Excluding exactly zero cosine scores while retaining negative scores produces an inconsistent ranking. S04 uses signed hash features (`src/scout/embedding.py:101`), so both values are reachable. An orthogonal candidate can outrank a negative candidate yet disappear from results. — Exclude undefined distances and invalid vectors only. Keep finite zero and negative scores in exact ranking, leaving evidence sufficiency to the answer contract.

[medium] reviews/S05/plan.md:73 — **F7.** The context budget counts chunk tokens only. S04 `TOKEN_RE` treats an arbitrarily long word as one token (`src/scout/chunking.py:27`), while normalized source content can reach 300,000 characters. Headings, question, JSON escaping and repair instructions add further uncounted input. — Bound serialized request bytes and provider input independently of the excerpt budget. Skip oversized passages with coverage reasons or select bounded exact spans with adjusted offsets.

[medium] reviews/S05/plan.md:86 — **F8.** A chunk's page is determined from its starting offset (`src/scout/chunking.py:238`). S04 permits chunks spanning pages, so a quote beginning on the next page can receive the wrong citation page. — Resolve the citation page from the absolute quote start using the immutable version `page_map`. Define the behavior for multi-page quotes and unmapped offsets.

[medium] reviews/S05/plan.md:106 — **F9.** The reference model selects complete sentences without enforcing the 1,000-character claim limit. A valid long sentence or punctuation-free note can deterministically fail validation twice. — Filter or extract bounded exact sentence spans before scoring, preserve source offsets and abstain if no valid span remains. Bound generated missing-evidence strings as well.

[medium] reviews/S05/plan.md:36 — **F10.** Independent foreign keys in `run_claim_citations` permit a claim from one run to reference a citation from another run or workspace. The proposed UPDATE guards do not prevent such inserts. — Add `run_id` to the link table and composite foreign keys to unique `(run_id, id)` keys on both parents. Test rejection of cross-run and cross-workspace links.

[medium] reviews/S05/plan.md:110 — **F11.** The live provider accepts arbitrary plaintext HTTP endpoints carrying the bearer key and personal passages. The contract also leaves redirects, environment proxies and endpoint changes between enqueue and execution unspecified. — Require HTTPS outside explicitly permitted loopback development endpoints, disable redirects and implicit environment proxies, reject URL credentials/query secrets, and bind queued live runs to an approved provider configuration identity. Fail safely on incompatible configuration changes.

[medium] reviews/S05/plan.md:122 — **F12.** Heartbeats begin only during answering. A slow exact scan or retrieval blocked by database pressure can exhaust the lease repeatedly without reaching that stage. — Start the independent heartbeat immediately after claim, cover retrieval and answering, impose bounded retrieval time, and stop processing promptly when renewal fails.

[medium] reviews/S05/plan.md:125 — **F13.** D-078 rejects explicitly requested deleted sources with `404 source_deleted`, but D-082 expects deletion before retrieval to produce no candidates. A run accepted before deletion has no defined worker outcome for this case. — Separate enqueue-time filter validation from execution-time eligibility. Skip subsequently deleted sources, record coverage/loss, and abstain when no eligible evidence remains.

[medium] reviews/S05/plan.md:124 — **F14.** Failed runs persist only failure fields and usage, losing retrieval configuration, candidate identifiers, coverage and corpus revision. This prevents diagnosing lost evidence or reproducing failed model runs as required by specification lines 78 and 218. — Persist content-free retrieval metadata during the fenced transition to answering, or include it in every subsequent terminal save. Preserve validation outcomes and partial/unknown usage across failures.

[low] reviews/S05/plan.md:37 — **F15.** UPDATE-only triggers cannot enforce the stated prohibition on direct DELETE. The claim that deletion is possible only through a parent cascade is unsupported by the proposed schema. — Implement and test a compatible deletion guard or explicitly document this as a service-level restriction.

[low] reviews/S05/plan.md:96 — **F16.** A single `citations_verified` boolean is ambiguous for queued, failed, abstained and evidence-lost runs. Historical verification can remain true after every supporting excerpt disappears. — Define verification states for unavailable, verified, partially lost and fully lost evidence, keeping historical validation distinct from current availability.

## Design decisions accepted

| Decision | Assessment |
|---|---|
| Async question runs | Appropriate. Keep the worker lifecycle and 202 response contract. |
| Final-save locking | Workspace `FOR SHARE` → run `FOR UPDATE` is compatible with both existing deletion routes at `workspaces_service.py:945` and `:990`. No inherent lock-order cycle identified. |
| Atomic result publication | Sound with one transaction, fresh fence and full rollback on failed guarded update. |
| Idempotency | Correct ordering after ownership verification and before mutable availability checks. |
| Vector-space selection | Acceptable deterministic policy. Document that a small default-compatible subset can take precedence over a larger incompatible corpus. |
| Reference model | Acceptable offline extractive baseline. No specific neural model or orchestration library is required by S05. Preserve explicit simulation and lexical limitations. |
| Live HTTP seam | Suitable for the vertical request once dispatch authorization and budgets are enforced. Loopback integration is sufficient for this stage. |
| Citation validation | Exact substring, immutable version identity and selected-chunk allowlisting are appropriate. Semantic entailment remains separately evaluated. |
| Retrieval parameters | Pool 20, search limit 1–20 and answer passage count 1–5 satisfy S05. Keep retrieval pool and answer selection independently configurable for S06. |
| Migration and downgrade | Four tables and populated-downgrade refusal are proportionate, subject to F10 and F15. |
| Learning scope | Appropriate. Keep learning status `pending` until Egor completes the practice. |

## Remaining risks and missing evidence

Before implementation approval, add the following negative cases to D-085.

- **Crash and billing:** Kill the worker immediately after the stub accepts a request, reclaim the run, and verify actual HTTP request count across epochs, including interrupted repair.
- **Deletion and disclosure:** Delete or exclude a selected source before initial dispatch and between calls. Assert the stub receives no subsequently unauthorized payload.
- **Retention:** Return deleted-source sentinels through `missing_evidence`, `not_confirmed` and a claim citing a different source. Inspect persisted rows and GET responses after deletion.
- **Concurrent publication:** Exercise deletion immediately before final locking, while final save holds workspace share, and immediately after commit. Inject failure between child-row insertion and terminal update.
- **Retrieval:** Exercise mixed dimensions, finite negative and zero similarities, empty eligible corpus, duplicate excerpts, oversized single tokens and long headings.
- **Reference quality:** Include an unsupported question sharing a generic content term with a passage. Measure false answers explicitly. One lexical overlap cannot establish support.
- **Citation accuracy:** Exercise repeated substrings, Unicode offsets, cross-page chunks and historical passages after generation activation or rollback.
- **Provider robustness:** Test slow-drip responses, oversized chunked responses, malformed usage, duplicate JSON keys, redirects, configuration replacement and exhausted repair budgets. Enforce the response cap during reading.
- **Configuration:** Boot Compose with empty optional tariff values and no live credentials. Verify saved results remain readable after provider removal.
- **Acceptance evidence:** Make saved-run retrieval after live configuration removal mandatory in the local acceptance scenario. Record actual stub request counts and loss-marker assertions without retaining payloads.

The specification digest and repository base match the request. S05 remains design-only. No implementation behavior, migration, concurrency test or acceptance result has been verified in this review.

**Verdict: fix first — 0 critical, 4 high, 10 medium, 2 low.**