Review request for Codex

Project / module / specification revision: Scout / S05 (Search and RAG) / specification 0.1 (`Scout-Spec-v0.1.md`, SHA-256 `B4D7CDE709A45BDE9EC466CF3B1A62070FAB692F3B3FACBAE866775406C868DD`)

Review type: design contract

Goal and user-visible behavior:
Scout is a personal research workspace over a bounded source corpus. S01–S04 are implemented, reviewed and pushed at base `7e2c8c5` (264 tests, local acceptance 16/16, isolated container 10/10): demo corpus/health, owner/workspace isolation, sources/versions/archive/exclude/delete/dedup, TXT/MD/PDF ingestion jobs with worker lease/retry/checkpoint/fencing and opaque storage, deterministic chunking (`paragraph-heading-v1`), offline `local-hash-v1` embeddings in pgvector, index generations/activation/rollback and fenced embedding cache/refs. S05 adds workspace-scoped exact vector search over active ready generations, passage context opening, context assembly with citations and abstention, async question runs with idempotency, a deterministic offline reference/demo answer model, and a live OpenAI-compatible HTTP provider seam (tested only against a local loopback stub; no external calls/keys). Acceptance: a cited phrase is visible at its exact source offsets and passage; a query without evidence returns abstention; a malicious instruction in a note remains plain source text, never a command. Practice: change top-k, find a lost citation, explain when larger context worsens an answer.

Repository, branch, base..head, uncommitted changes if any:
- Repository: `D:\projwcts\OpenScout`, branch `main`, base `7e2c8c5` (S04 verified and pushed to GitHub).
- S05 implementation not started. Design-only files: `reviews/S05/plan.md` (revision 1), `reviews/S05/design-request.md`; no S05 code/migration/tests yet.
- Specification copy SHA-256 `B4D7CDE709A45BDE9EC466CF3B1A62070FAB692F3B3FACBAE866775406C868DD`.

In-scope planned paths and interfaces (full detail in `reviews/S05/plan.md`):
- Migration/models: `alembic/versions/0006_s05_search_rag.py`; `src/scout/models.py` new `QuestionRun`, `RunClaim`, `RunCitation`, `RunClaimCitation`; checks/uniques/idempotency/lease/claim_epoch/evidence-loss constraints and triggers; personal-only CHECK; downgrade refuses when runs exist; HEAD `0006`.
- Search/retrieval/RAG: `src/scout/search.py`/`retrieval.py`, `src/scout/rag.py` or `answer_models.py` (scoped SQL exact cosine over current versions + active ready generations, deterministic vector-space selection with coverage of skipped incompatible/archived/excluded/unindexed sources, corpus_revision digest, context selection/dedupe/budget, reference model, live HTTP provider, prompt template, strict claim/citation validation, one repair attempt, usage contract); APIs `src/scout/api/search_routes.py` or existing routers for `POST /spaces/{id}/search`, `POST /spaces/{id}/questions`, `GET /runs/{id}`, `GET /versions/{id}/passages/{chunk_id}`; schemas in `api/schemas.py`.
- Worker/integration: `src/scout/worker.py` question run claim/heartbeat/retry-fencing/reaper/final save; fair cycle job→generation→run; `src/scout/workspaces_service.py` source-delete scrub of stored run citations/claims with loss markers; `config.py`, `limits.py`, `errors/parsing reasons`; `pyproject.toml`/`uv.lock` move pinned `httpx==0.29.0` to runtime deps; `.env.example`, `compose.yaml` shared app env.
- Tests/evidence/docs/learning: new `tests/test_s05_*.py` + `tests/s05_support.py`; adapt support/truncate/readiness/migration heads; extend `scripts/acceptance_local.py` (16→18 checks) and `scripts/acceptance_container.py` (10→11 checks); evidence `reviews/S05/evidence/`; README/REVIEW/docs decisions D-077…D-085/progress; Russian `learning/S05/index.md` + `review.md`; design/implementation Codex reviews per OpenCode flow; learning status `pending` until Egor.

Questions for this design review (see `reviews/S05/plan.md` §2–§4):
1. Async `question_runs` lifecycle (`queued/retrieving/answering/ready/failed`) with worker lease/claim_epoch/heartbeat/reaper, idempotency replay before mutable/model checks, and final-save lock order workspace FOR SHARE → run FOR UPDATE → citations/claims vs source delete (workspace FOR UPDATE scrub): is this sound and proportionate, or is there a deadlock/stale-worker/partial-save hole?
2. Vector-space selection across mixed active generation dimensions/models (prefer settings default space if any allowed version uses it, else majority/larger dimension; skip incompatible generations with coverage; never compare incompatible vectors) — acceptable and deterministic, or propose a better contract? Is exact cosine SQL scoping (current version, active ready generation, same slice, zero-score exclusion, deterministic tie-break) complete?
3. Reference demo model: deterministic offline extractive model returning sentences as `cited` claims with exact substring quotes and abstaining when no question content term matches; explicit limits (lexical, no neural semantics, citation existence verified but semantic entailment not evaluated). Is this acceptable for «эталонная модель demo» and spec honesty, or is a specific model/library required?
4. Live provider: OpenAI-compatible `/chat/completions` HTTP seam (`httpx`), server-only config/key/timeout/cost tariffs, fixed system prompt + JSON user payload with selected passages only, strict JSON schema validation, exact quote substring + chunk allowlist checks, one bounded repair call then failed `answer_invalid` with error_details, task/usage/cost contract; loopback stub tests only. Any security/injection/privacy/contract gaps?
5. Source deletion scrub of stored citation quotes/offsets/headings and claim texts with `evidence_lost` markers + DB trigger guards; shared identical text in another source does not preserve lost citations of the deleted source. Sufficient for spec line 80 retention, and lock-order safe?
6. Context limits/top_k: search limit 1..20 default 10; questions `top_k` 1..5 default 5; retrieval pool 20; dedupe by `content_hash`; token budget `rag_context_max_tokens` 1800; prompts/reference cap; does this meet spec «до 20 результатов … до 5 неповторяющихся выдержек с учётом бюджета» and practice? Any better parameter contract?
7. API shapes/error matrix, migration/triggers, tests/acceptance/docs/learning scope: what blockers or missing negative cases remain before implementation?

Constraints:
- Specification 0.1, offline defaults, synthetic data only, no live model calls/API charges/deploy/external publishing; live provider verified against local loopback HTTP stub only; learning status pending until Egor; English technical docs/reviews, Russian learning packet; no comments in code.
- OpenCode flow active: this design review runs on real Codex CLI `gpt-6.3-astra` reasoning medium read-only; no edits.

Commands run/outcomes so far:
- Read S05 spec lines 128–134 and supporting rules 55–60, 71–81, 214–221; S04 plan/decisions/reviews and current code (models, indexing, chunking, embedding, vector, worker, workspaces_service purge, API routes/schemas, config/limits, compose/Dockerfile, acceptance scripts, tests support). Base `7e2c8c5` clean; no S05 code/tests run.

Model profile, dataset version, costs, untested paths:
- Demo synthetic corpus `s01-v1`; reference model built-in deterministic offline cost 0; live provider never invoked externally in tests/acceptance (loopback stub only); no keys committed. All S05 paths untested until implementation.

Read-only review. Do not edit, deploy or contact external recipients. Return findings ordered by severity as `[critical|high|medium|low] file:line — problem — concrete fix`, separate remaining risks/missing evidence, and end with `Verdict: ship` or `Verdict: fix first` with counts per severity per `D:/Vibecoding/opencode/review.md` format. Challenge the design before implementation; name blockers vs advisories with concrete section references.
