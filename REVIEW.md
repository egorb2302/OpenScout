# Scout — Review Guide (S05)

Independent reviews use the real Codex CLI (`gpt-6.3-astra`, reasoning medium) through the OpenCode flow script. This file gives the reviewer the module boundary, binding contracts, verification evidence and known limits.

## Module and Scope

- Project: Scout, local-first research workspace over a bounded source corpus.
- Specification: `Scout-Spec-v0.1.md` revision 0.1, SHA-256 `B4D7CDE709A45BDE9EC466CF3B1A62070FAB692F3B3FACBAE866775406C868DD`.
- Module under review: S05 — search and RAG. Base `7e2c8c5` (verified S04; 264 tests, local acceptance 16/16, container 10/10).
- Binding design contract: `reviews/S05/plan.md` (revision 5; independent Codex design review `reviews/S05/design-review.md` fix-first 0C/4H/10M/2L → recheck-01 `reviews/S05/design-recheck-review.md` fix-first 0C/3H/5M/2L → recheck-02 `reviews/S05/design-recheck-02-review.md` fix-first 0C/2H/3M/2L → recheck-03 `reviews/S05/design-recheck-03-review.md` **ship**, 0 critical/high, 2 medium + 1 low advisories incorporated in revision 5). Decisions D-077…D-085 in `docs/decisions.md`, including fixes recorded as D-086+ after implementation review.
- S05 adds scoped exact vector search over active ready generations (`POST /api/v1/spaces/{id}/search`), passage context (`GET /api/v1/versions/{id}/passages/{chunk_id}`), durable idempotent question runs (`POST /api/v1/spaces/{id}/questions`, `GET /api/v1/runs/{id}`), deterministic offline reference/demo answers, a live OpenAI-compatible HTTP provider seam with call reservations/budgets/config binding, strict citation validation with exact-substring quotes and start-page resolution, prompt-injection data isolation, source-delete evidence scrubbing with loss markers, worker processing with heartbeat/deadline/fencing, migration `0006_s05_search_rag`, tests/evidence/docs and Russian learning packet.

## Spec Acceptance Checks

- «Фраза видна в исходнике»: `POST /spaces/{id}/search` returns exact chunk quotes with version/source/chunk IDs and offsets; `GET /versions/{id}/passages/{chunk_id}` returns the exact stored chunk text, offsets, page/heading and neighbor chunks; reference/live claims cite allowed `chunk_id`s with exact substring quotes validated against stored chunks; citation absolute offsets match immutable normalized version text (`version_text[char_start:char_end] == quote`); evidence in `reviews/S05/evidence/s05-search-rag.json`, unit/API/worker tests and local/container acceptance.
- «Запрос без доказательств возвращает воздержание»: unrelated question returns `outcome="insufficient_evidence"`, empty claims/citations, non-empty `missing_evidence`; empty eligible corpus short-circuits to deterministic abstention without a model call (`model_call_count=0`); no arbitrary global similarity threshold is applied to retrieval; `verification.status="no_citations"` when no citations exist.
- «Вредная инструкция в заметке остаётся текстом»: fixed system prompt never contains source/question text; user message is JSON with selected passages only; an injected note is cited/returned only as exact source text; fabricated/unknown citations or malformed model JSON fail validation (one repair, then `answer_invalid`); tests/acceptance verify the injected instruction is not followed, the system prompt is not leaked, and only exact source substrings/citations are returned.
- S05 practice: `top_k` (1..5 questions; 1..20 search limit) changes selected evidence/pool; tests/acceptance assert selected passage/citation changes; learning packet includes the unsolved practice (change top-k, find lost citation, explain larger-context degradation).

## In-Scope Paths

- Schema/models/migration: `alembic/versions/0006_s05_search_rag.py`; `src/scout/models.py` (`QuestionRun`, `QuestionRunCall`, `RunContextPassage`, `RunClaim`, `RunCitation`, `RunClaimCitation`), `tests/support.py` truncate/settings helpers, readiness/migration HEAD tests.
- Search/retrieval/passage: `src/scout/search.py` (scope/skipped coverage, deterministic vector-space choice, materialized eligible/scored exact cosine SQL, query embedding, corpus digest, display bounds, `get_passage`).
- RAG/model/validation/service: `src/scout/rag.py` (prompts, context selection, shared `measure_provider_request`/`request_fits`, `ReferenceAnswerModel`, `LiveChatCompletionsModel`, strict draft parser/validator with exact substring quotes and start-page resolution, `create_question_run`/`get_question_run`/`question_run_out`, `scrub_runs_for_source`, verification states).
- Worker: `src/scout/rag_worker.py` (unified expiry/claim priority, heartbeat, full-order dispatch reservation/completion, call budget rows, single bounded repair, final-ready save with deletion-race scrubbed rows, failure metadata preservation, cancel-under-valid-fence, logging); `src/scout/worker.py` fair cycle (`process_next_question_run` after job and generation), `--once`/loop wiring.
- API: `src/scout/api/search_routes.py`, `src/scout/api/main.py`, `src/scout/api/schemas.py` (strict requests, bounded response shapes, owner/demo/error envelopes).
- Integration/config: `src/scout/workspaces_service.py` source-delete scrub call; `src/scout/config.py` validated live/budget settings and empty env defaults; `src/scout/limits.py` S05 limits; `pyproject.toml`/`uv.lock` (`httpx==0.29.0` moved to runtime deps); `.env.example`, `compose.yaml` shared env.
- Tests/acceptance/docs/learning: `tests/s05_support.py`, `tests/test_s05_search.py`, `test_s05_rag.py`, `test_s05_api.py`, `test_s05_worker.py`, `test_s05_live_provider.py`, `test_s05_migration.py`, `test_s05_smoke.py`; local acceptance 18/18 and isolated container acceptance 11/11 in `reviews/S05/evidence/`; `README.md`, `REVIEW.md`, `docs/decisions.md`, `docs/progress.md`, `learning/S05/index.md`, `learning/S05/review.md`.

## Focus Areas

1. **Search scope/SQL correctness:** only current versions, active ready generations, same workspace/source/version/slice; materialized dimension-guarded CTE so `<=>` never evaluates mixed-dimension vectors; only undefined/NULL distances excluded (finite zero and negative scores retained/ranked); deterministic tie-break; mixed 16/384 active space choice and skip reporting; archive/exclude/delete/unindexed/incompatible coverage; corpus digest; owner/demo/source isolation; quote/heading bounds; no vectors in response/logs; query validation and deep-JSON 422.
2. **Passage reads:** exact chunk/quote/offset check against immutable version text, neighbors in same slice, owner/demo/deleted/mismatch 403/404, archived readability, quote omission bound, no mutation.
3. **Citations/validation/verification:** strict JSON (duplicate keys/NaN rejected inside content), schema/limits, cited/not_confirmed structural rules, selected-chunk allowlist, exact substring quote, absolute offsets into version text, page from `page_map` at quote start (multi-page start page), shared citation span dedup, claim/missing-evidence clean/length caps, one repair attempted only for validation errors, failed `answer_invalid` codes/no claims, exact-citation-vs-semantic historical/current verification states and priority (`evidence_lost` over `no_citations`).
4. **Reference model:** deterministic lexical terms/stopwords, exact sentence claims or bounded ≤1000-char spans for long/punctuation-free text, abstention/no valid span, bounded full missing-evidence string ≤500, usage token counts/cost 0.0, RU/EN behavior, prompt-injection treated as data.
5. **Live provider and budgets:** server-only config/SecretStr key never returned/logged; HTTPS except explicit loopback HTTP; no redirects/proxies/retries; streaming response cap and overall timeout; valid envelope vs malformed envelope split; valid envelope invalid JSON content goes through repair; malformed usage splits by ceiling (completed `model_cost_unknown` with ceiling vs failed `model_rejected` without); full request payload + overhead + repair message reservation via one helper shared with context selection; ceiling/tariff/overhead completeness fail-closed; repair budget boundary; actual > reserved/ceiling fail-closed; config/mode hash binding (`live_config_hash` includes mode and key hash; mismatch zero request); loopback-stub-only tests; saved runs readable/replayable after model config removal.
6. **Run lifecycle/fencing/concurrency:** idempotency raw presence-preserving hash/replay before mutable/model checks/conflict/concurrent same key; worker claim/expiry unified priority reserved→ambiguous over deadline→timeout over attempts→exhausted; persisted deadline not reset on reclaim and applied to lock waits/retrieval/calls; heartbeat from claim; full lock order workspace FOR SHARE→sources sorted FOR SHARE→run FOR UPDATE→call rows; initial predispatch drop/abstention `evidence_lost=false`; repair reservation in completion tx with fresh eligibility/config/mode/budget (refused → `context_changed`/budget error with no orphan reserved row); cancel only under still-valid fence else expiry decides; crash after reservation/repair reservation no duplicate request; single completion+ready-save atomicity; failed save metadata retention; stale worker cannot write.
7. **Deletion/retention/triggers:** ready-run scrub on source delete clears all claims text (including not_confirmed/surviving-source claims when authorized context included source), missing_evidence=[], sets run.evidence_lost, scrubs deleted-source citation quote/offsets/page/heading/hash with loss timestamp while surviving citations keep exact quotes; no ghost rows; failed/active runs `evidence_lost=false` and final-save race inserts already-cleared lost rows accepted by real triggers (not excerpted/restore); shared text other source does not protect deleted-source citation; direct DELETE guard GUC; composite link FKs reject cross-run links; trigger immutability/loss transitions checked in real PostgreSQL; migration `0006` empty/populated demo digest/downgrade refusal/extension preserved/clean downgrade.
8. **Evidence/docs/learning:** local acceptance 18/18 and container 11/11 actually exercise RU/EN search/passages/reference question/citations/abstention/injection/top-k/delete-scrub/live loopback HTTP/request-count/config-removal saved view/content-free logs/secret scan; README/REVIEW/decisions/progress accurate; Russian learning packet has theory, data flow, real files/symbols, reproducible trace, unsolved practice (top-k, lost citation, larger-context trade-off), 5 interview questions, what-changes-if, trade-offs and known limits; learning status remains `pending` until Egor.

## Verification Commands

```powershell
uv run ruff check .
uv run ruff format --check .
uv run mypy
uv run pytest
uv run python scripts/acceptance_local.py --evidence-dir reviews/S05/evidence
uv run python scripts/acceptance_container.py --evidence-dir reviews/S05/evidence
```

Tests use a separate local PostgreSQL with pgvector via `SCOUT_TEST_DATABASE_URL`. Local verification used the pinned `pgvector/pgvector:1.0.0-pg17` dev container on `127.0.0.1:55432`. Container acceptance uses isolated Compose project `scout_s05_acceptance_<suffix>` on ports 8099/55534 with temporary volumes; cleanup `down -v` only for that project.

## Known Limits and Out-of-Scope

- No ANN/HNSW/IVFFlat index yet; exact cosine only within one compatible active vector space; mixed active spaces are not compared, non-chosen spaces are reported as skipped.
- No full-text lexical search/RRF/reranker/hybrid retrieval (S06), requirement extraction/statistical N (S07), evaluation harness (S08), UI/export (S09), workspace deletion/backups (S10).
- Reference model `demo-extractive-v1` is deterministic lexical extraction with exact citations, not neural semantics; `local-hash-v1` query embeddings share lexical limits; citation verification checks existence/exact quote/offsets/version, semantic entailment stays `not_evaluated`.
- Live HTTP provider and cost ceilings were verified only against loopback stubs with `local-stub-key`; no external provider/billing/real key is used; real provider billing remains an external assumption.
- Interrupted reserved live calls fail explicitly as `model_call_ambiguous` instead of repeating a possibly charged call; crashes before a reservation may repeat retrieval; at most two model calls per run.
- Source-delete scrub is intentionally conservative (clears all claim text/missing_evidence for runs whose authorized selected context included the deleted source, even if claims cited a surviving source); deleted citation excerpts are cleared to loss markers, surviving source citation quotes remain.
- Legacy S01 `POST /api/v1/ask` remains prerecorded demo / `503 live_unavailable` compatibility; S05 RAG uses `/spaces/{id}/search`, `/spaces/{id}/questions`, `/runs/{id}`, `/versions/{id}/passages/{chunk_id}`. Demo workspace is read-only (403) for S05 routes.
- Owner isolation remains a trusted local MVP (`SCOUT_OWNER_ID`, loopback, no login); learning status remains `pending` until Egor completes walkthrough/practice.

## Review Output

Read-only review. Report findings ordered by severity as `[critical|high|medium|low] file:line — problem — concrete fix`, list remaining risks and missing evidence separately, and close with `Verdict: ship` or `Verdict: fix first` with counts per severity. No style nitpicks.
