# Scout — S01 Plan: Scaffold and Demo Corpus (revision 2 after design review)

- Specification: `Scout-Spec-v0.1.md` (revision 0.1, SHA-256 `B4D7CDE709A45BDE9EC466CF3B1A62070FAB692F3B3FACBAE866775406C868DD`, identical to the attached `D:\Users\Dell\Downloads\Scout-Spec-v0.1.md`).
- Scope of this session: S01 only. No live integration, no API charges, no publishing, no deployment.
- Status: revised after independent design review `reviews/S01/design-review-03.md` (verdict FAIL) and design recheck `reviews/S01/design-recheck-review.md` (revision 2 verdict FAIL: 2 HIGH + 3 MEDIUM + 1 LOW, architecture otherwise approved; recheck explicitly says no further full architecture re-review is needed). Every remaining finding is resolved below and mapped in `docs/decisions.md`; implementation proceeds with these tightened contracts.
- Revision history: revision 1 was the pre-review plan; revision 2 incorporated first design findings; revision 3 (this file) adds strict citation coordinate/ownership/revision checks, continuous async responsiveness measurement with blocking negative adapters, server-generated request IDs only, complete negative-check checklist, a genuine two-revision test chain for the `behind` migration state, concurrent-seed handling, and post-Docker Compose checks.

## 1. Product in brief

Scout is a personal research workspace over a limited, owner-selected set of sources. Egor adds vacancies, his resume and project/course descriptions; one run returns a comparison of requirements, evidence of matches with links to exact source passages, a list of unconfirmed skills and a priority for the next learning step. The same search works over learning materials and product research.

- Main check: in five minutes, see which skills the selected vacancies explicitly require and which personal materials confirm them. Every conclusion opens to a first-source fragment.
- Three distinct result types, never conflated: a search answer, corpus statistics, and a recommendation.
- Primary user path: private workspace with a Career Intelligence template (or demo) → import materials with statuses/versions/exclusions → "Requirements" with corpus size before/after dedup → per-skill evidence with manual override preserved per material version → question with two source groups, citations and honest "not confirmed by materials" → Markdown export with date, filters, corpus, limits, citations and open checks → new vacancy revision keeps old reports reproducible.
- MVP limits: one local workplace, several isolated workspaces, TXT/MD, pasted text with source URL as metadata only, text PDF; per-file limits 10 MiB, 100 pages, 300k characters. No auto-apply, no internet-wide crawling, no team permissions, no builder.
- Delivery goal: personal MVP in S01–S09, portfolio case in S10. No commitment to the preliminary 7–12 / 15–22 day forecast until two modules are done.

## 2. Module outline S01–S10

| ID | Name | Depends on | Planned result (from spec) |
|---|---|---|---|
| S01 | Scaffold and demo corpus | — | Compose, health/readiness, demo/live config, synthetic materials with stable IDs. Two seed runs give one corpus; demo works without a model; live is explicitly unavailable; delayed-source async exercise. |
| S02 | Isolation and versions | S01 | Workspace, source, version, migrations, archive, server-side access boundary. Cross-workspace source link rejected; exact duplicate does not increase N (in S02 checked on unique allowed vacancy contents; statistical denominator is S07). |
| S03 | Parsing and background processing | S02 | TXT/MD/PDF upload, vacancy paste, page map, lease/fencing, retry, limits; scan without text flagged; corrupt PDF does not break previous index; interrupted import replayable. |
| S04 | Chunking and vectors | S03 | Versioned chunking, local embedding model, pgvector, index generations; repeat does not re-call the model; dimension change builds a separate generation; RU/EN tests. Held-out split fixed before first retrieval experiment. |
| S05 | Search and RAG | S04 | Corpus search, context assembly, answer template with sources; demo reference model and a vertical live request only with explicit permission/key (otherwise `not_run`); quote visible in source; abstention without evidence; prompt injection stays data. |
| S06 | Hybrid search | S05 | Full-text search, rank fusion (1/(60+rank)), optional reranker, diagnostic candidates; .NET and paraphrase queries; three strategies compared on identical questions and versions. |
| S07 | Career matrix | S05 | LangChain + Pydantic structured extraction, priorities, alternative groups, manual edits, SQL aggregates; A/B/C control group exact match; course is not commercial practice; disputed field keeps citation; explicit commercial-experience category and claim-level citation checks. |
| S08 | Evaluation and observability | S06, S07 | Fixed dataset with 40+ questions (10 unanswerable, 10 multi-material) and 15 held-out fixed earlier; run commands, edited traces, optional Langfuse; Recall@5 with one-time credit per reference span, citation correctness, groundedness by manual check, correct abstentions, latency, cost. |
| S09 | UI and personal trial | S07, S08 | Import-to-citation flow, filters, table, Markdown export, saved versioned report; Playwright covers happy path, empty state, error and retry; reproducible synthetic 10-vacancy check plus optional personal check after Egor's permission. |
| S10 | Delivery and case | S09 | Clean-start run, data deletion, docs, metrics, demo, known limits; unfamiliar tester gets the first report unaided; public demo uses only prepared data. |

## 3. S01 scope

### In scope

1. Repository scaffold for a modular monolith: Python package `scout`, FastAPI HTTP API under `/api/v1`, SQLAlchemy 2 async engine with psycopg 3, Alembic migration, Postgres (pgvector image prepared for S04, no vector tables yet), Dockerfile, `compose.yaml` + `compose.dev.yaml`, `.env.example`, README for Windows and Docker Compose, lock files.
2. Configuration with two explicit modes: `SCOUT_MODE=demo` (default) and `SCOUT_MODE=live`. Default mode is demo; no API keys or external calls exist in the repository.
3. Liveness and readiness endpoints, separated: liveness never touches the database; readiness checks database connectivity and that Alembic is exactly at head, with bounded wait time and distinct `missing`/`behind`/`unknown` migration states.
4. Deterministic synthetic demo corpus: 30 synthetic vacancies, 5 profile materials, 5 notes with conflicting revisions; generated from versioned in-repo data with fixed content and deterministic UUIDv5 identifiers.
5. Immutable, atomic, idempotent seed CLI (`python -m scout.seed`, `--check`), full-field canonical corpus digest, row/count summary. Two consecutive runs give the same IDs, content hashes and digest; no updates or duplicates; mismatches are reported without modifying anything.
6. Read-only demo API: corpus summary, document by version ID, pre-recorded question/answer fixture explicitly labelled as simulated/pre-recorded and independent of any model, and a coherent metadata/capability endpoint.
7. Explicit live-mode unavailability: `live` starts and reports readiness, but the model-backed question entry point returns a structured 503 `live_unavailable`; no silent fallback to demo answers and no provider SDK or key is wired. Demo-only synthetic routes are rejected in live mode with a structured 409 `demo_mode_required`.
8. A synthetic source adapter with injectable delay (`SCOUT_DEMO_SOURCE_DELAY_MS`, default 0, bounded 0..10000). One demo endpoint pulls the latest revision of a source through the adapter using `asyncio.sleep`; an in-process pull tracker exposed through `/meta` runtime counters lets tests and reviewers prove that concurrent liveness, readiness and corpus reads finish inside the 2-second delay window and before the pull completes.
9. Error envelope `{code, message, retryable, request_id}` for HTTP errors and validation errors without echoing input values; request ID from validated `X-Request-ID` or generated; UTC timestamps; structured logs with route templates only (no paths, queries, bodies, headers, document contents, secrets or keys); Uvicorn access log disabled; README examples of success, empty and rejected requests.
10. Tests and acceptance evidence: unit, integration against a separate guarded test database, migration safety, readiness fault/recovery, two seed runs, corpus corruption detection, demo without keys, explicit live unavailability, fixture refusal without valid corpus, delayed-source responsiveness on a real single-process Uvicorn server, log privacy. Docker Compose runtime check is attempted; on this machine Docker Desktop cannot start (virtualization support not detected), so Compose runtime verification is recorded as blocked/untested while the same image config is validated statically (`docker compose config`) and the application flow is verified against a local PostgreSQL 18 cluster on loopback port 55432.
11. Review and learning artifacts: design review, design recheck, implementation review, fix recheck, decision log, progress journal, `learning/S01/index.md` and `learning/S01/review.md`.

### Out of scope for S01 (explicit seams)

- Workspaces, ownership, server-side object authorization, archival, full source/version schema (S02). S01 stores the demo corpus in one clearly demo-only table `demo_documents`; S02 introduces `workspace`, `source`, `source_version` and migrates the seed in a separate migration with ID/version/provenance preservation checks.
- Uploads, parsing, page maps, ingestion jobs/leases/fencing (S03); chunking, embeddings, pgvector tables (S04); retrieval, RAG, LangChain (S05); hybrid search, reranker (S06); requirement extraction, overrides, SQL career aggregates (S07); evaluation harness, traces, Langfuse (S08); React/Vite UI, Playwright, Markdown export (S09). No web UI is started in S01 because no S01 acceptance check needs one; React/TypeScript/Vite enters with the first UI scenario.
- Any live provider integration, credentials, crawling, cloud calls, deployment, or publication. "Live" in S01 means an explicit, tested "unavailable" state, not a working model path.

## 4. Stack and pinned versions

Versions were checked on 2026-12-20 against PyPI metadata and the pgvector Docker Hub tags; API patterns were checked against current SQLAlchemy/FastAPI/Alembic docs through Context7.

| Component | Version / image | Notes |
|---|---|---|
| Python | `>=3.12`; container `python:3.13-slim-bookworm@sha256:e7eb637a371cde6969075753238611dfda78dc9eeea4b5790708ebf4f1addee7` | digest is the Docker Hub multi-arch index digest; psycopg 3 and SQLAlchemy async with `postgresql+psycopg://` |
| FastAPI | 0.168.3 | app factory, lifespan, routers under `/api/v1` |
| Pydantic / settings | 2.14.4 / pydantic-settings 2.16.4 | `SCOUT_*` env prefix, `demo` default |
| SQLAlchemy | 2.1.10 (`sqlalchemy[asyncio]`, greenlet 3.5.6) | `create_async_engine`, `async_sessionmaker` |
| asyncpg | 0.32.0 | async driver for app/seed (`postgresql+asyncpg://`); works with default Proactor loop on Windows, while psycopg async requires SelectorEventLoop. Decision D-018. |
| psycopg | 3.3.10 (`psycopg[binary]`) | sync Alembic driver only; `alembic/env.py` converts `postgresql+asyncpg` URLs to `postgresql+psycopg` |
| Alembic | 1.20.1 | sync engine from same URL |
| PostgreSQL | `pgvector/pgvector:1.0.0-pg17@sha256:5b07d56d9dff59b4dcfa6bb385f1870c9c4a2f30389bab4444e8d361e0739061` | pinned index digest from Docker Hub; pgvector available for S04, unused in S01 |
| uv | 0.12.17 | pinned `pip install uv==0.12.17` in Dockerfile; `uv sync --frozen` with committed `uv.lock` |
| uvicorn | 0.58.0 | single process in S01; access log disabled |
| Tests/tools | pytest 9.2.0, pytest-asyncio 1.5.0, httpx 0.29.0, ruff 0.17.8, mypy 2.5.0 | dev dependency group |

Ports: API published on `127.0.0.1:${SCOUT_API_PORT:-8087}:8000`. Base `compose.yaml` does not publish PostgreSQL; `compose.dev.yaml` optionally publishes `127.0.0.1:${SCOUT_DB_PORT:-55432}:5432` only for local host-run tests/CLI (host port 5432 is already occupied on this machine). Loopback binding keeps everything off public interfaces; Compose network is internal.

## 5. Data provenance, corpus design and identifiers

### Provenance rules

- All demo content is synthetic and fictional. Employers, people, projects and courses use invented names; no real emails, phone numbers, URLs to third-party pages or real personal data. The profile is a fictional persona ("Synthetic Candidate") and is marked as synthetic demo data.
- The corpus is versioned as `corpus_revision = "s01-v1"`, defined by versioned generator source in the repository (no randomness, no clock, no environment-dependent input).
- Document provenance fields are explicit and separate from recorded-answer provenance:
  - Documents (API and DB): `synthetic: true`, `corpus_revision: "s01-v1"`, `origin: "synthetic"`, plus structured `metadata` (`language`, `scenario`, scenario roles, evidence types for profile materials).
  - Pre-recorded answer fixture: `synthetic: true`, `simulated: true`, `origin: "prerecorded"`, `model_usage: null`, `fixture_revision: "s01-fixtures-v1"`, `corpus_revision: "s01-v1"`, `outcome`, `answer`, `claims`, `citations`, `missing_evidence`.
- Control-story documents are explicitly tagged in metadata (`scenario: "control_story"`, `role_in_scenario: "A" | "A_copy" | "B" | "C"`); other vacancies use `scenario: "general"`.

### Corpus composition

| Group | Sources | Versions | Notes |
|---|---|---|---|
| Synthetic vacancies | 30 | 30 | Control story: A (required Python, preferred RAG), A_copy (exact same normalized content as A, separate source/version IDs), B (required Python, required RAG), C (required TypeScript). 26 further vacancies with varied roles, skills, priorities, languages (EN and RU), work modes and salary fields. |
| Profile materials | 5 | 5 | 1 resume; 3 projects including a TypeScript project; 1 course material about RAG. Kinds distinguish `resume`, `project`, `course`; metadata carries `evidence_type` (`resume`, `personal_project`, `coursework`) and `commercial: false` for the course. Coursework and notes are never commercial-experience evidence; S05–S07 must also check the specific claim against its citation, because kind alone is insufficient. |
| Conflicting notes | 5 | 10 | Each note has revision 1 and revision 2 with an explicit conflicting statement (target work mode, seniority, salary currency, language preference, location). Notes are context metadata, not proof of skills. |
| **Total** | **40** | **45** | A and A_copy are two sources/versions with the same normalized content hash; exact copies are kept as separate references so S02 can prove dedup keeps the control-group count of 3. |

- Control-story profile facts: the only RAG-related profile material is the `course` kind ("educational introduction to retrieval-augmented generation, no production deployment"); commercial RAG experience has no confirming resume/project/note evidence. The TypeScript project exists as a `project` kind.
- Normalization for stored text and content hash: Unicode NFC, CRLF/CR to LF, strip trailing whitespace per line and surrounding whitespace. `content_hash = sha256(normalized_text.encode("utf-8"))` hex. A_copy is identical to A after normalization and therefore shares A's hash.
- Stable identifiers: a fixed UUID namespace `6f1c7ce2-7f0e-5c1a-9d0e-5c0a7f1c0de1` (constant in code) and `uuid5(namespace, f"scout:demo:v1:{slug}")` for `source_id`, `uuid5(namespace, f"scout:demo:v1:{slug}:v{revision}")` for `version_id` (document PK). Slugs are fixed ASCII keys (`vacancy-control-a`, `vacancy-control-a-copy`, `vacancy-control-b`, `vacancy-control-c`, `vacancy-001`…). No `uuid4`, no sequence, no timestamps in IDs. Deterministic UUIDv5 is an explicit exception limited to synthetic demo corpus; personal objects in later modules use unpredictable random IDs.

### Corpus canonical digest and integrity

Canonical serialization: UTF-8 JSON via `json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)`. Integers, strings, booleans, lists and objects only; no floats. UUID fields are serialized as canonical lowercase hyphenated strings (`str(uuid.UUID(value))`), and every UUID is parsed/validated before hashing or comparison.

Digest input object:
`{"schema_revision":"s01-digest-v1","corpus_revision":"s01-v1","documents":[...]}`
where documents are sorted by `id` ascending and each contains every semantically significant field: `id`, `source_id`, `slug`, `kind`, `revision`, `title`, `content_hash`, `metadata`, `corpus_revision`, `synthetic`, `origin`. `corpus_digest = "sha256:" + sha256(canonical_json).hexdigest()`.

Integrity audit (`audit_corpus(actual_rows, expected_docs)`), used by `seed --check`, `seed`, `/meta` summary and `/ask` fixture validation:
1. Recompute `normalize_text(stored.content)` and `sha256` for every stored row; compare with stored `content_hash` and require stored content already normalized.
2. Compare expected and actual `id` sets: report `missing` and `unexpected` IDs.
3. For each common ID, compare every field above (content via `content_hash`, plus normalized text equality; title; metadata deep equality; provenance; kind/slug/revision/source_id) and report categories of mismatches.
4. Recompute the canonical digest from stored rows and from expected generator docs; both must equal.
5. Return `{ok, integrity: "ok"|"empty"|"mismatch", counts, sources, expected_digest, actual_digest, problems}`. API responses never include document contents in audit problem details.

### Seed semantics: immutable versions, atomic, idempotent

- Seed runs in one database transaction and takes a transaction-scoped PostgreSQL advisory lock (`pg_advisory_xact_lock` with a fixed seed key) before inspecting rows, so two concurrent first-seed attempts serialize. If the table is empty, all 45 expected rows are inserted in that transaction and committed; any error (including a uniqueness violation from any unforeseen race) is caught, rolled back leaving zero rows, and reported as structured JSON with a non-zero exit code, never an unhandled traceback. The second concurrent attempt then sees the exact expected set and reports `unchanged=45`, `inserted=0`.
- If rows exist, the full expected set is compared against stored rows using the integrity audit. If identical: no writes occur (`inserted: 0, updated: 0, unchanged: 45`, same digest). If anything differs (content, title, metadata, provenance, missing/extra rows, stale corpus revision): the transaction is rolled back and the CLI exits with code 2 and `{ok: false, error: "corpus_mismatch", details: ...}`. Existing rows are never updated or deleted.
- Changed content requires a new version (`revision`, new slug, or new `corpus_revision` with a new seed revision), never rewriting an existing version. A database trigger rejects `UPDATE` and `DELETE` on `demo_documents` rows, enforcing immutability independent of application code; tests disable the trigger only to simulate corruption and detect it.
- CLI output is JSON: `{ok, corpus_revision, counts:{total, sources, by_kind:{...}}, content_hashes, corpus_digest, inserted, updated, unchanged, audit:{...}}`. `--check` performs the audit without writes and exits 0 only when `ok` is true. `--reset` is deliberately not provided in S01.
- Seed idempotency evidence: two consecutive real runs produce identical digests, identical full ID sets, 40 sources, 45 versions, and the second run reports `inserted=0, updated=0, unchanged=45`.

### S01 database schema (demo-only)

One table `demo_documents` in migration `0001_s01_scaffold`:
`id UUID PK` (version ID), `source_id UUID NOT NULL`, `slug TEXT NOT NULL`, `kind TEXT NOT NULL CHECK (vacancy|resume|project|course|note)`, `revision INTEGER NOT NULL CHECK >= 1`, `title TEXT NOT NULL`, `content TEXT NOT NULL`, `content_hash CHAR(64) NOT NULL CHECK length=64`, `metadata JSONB NOT NULL DEFAULT '{}'`, `corpus_revision TEXT NOT NULL`, `synthetic BOOLEAN NOT NULL DEFAULT true CHECK (synthetic)`, `origin TEXT NOT NULL DEFAULT 'synthetic' CHECK (origin='synthetic')`, `UNIQUE (source_id, revision)`, `UNIQUE (slug, revision)`, indexes on `kind` and `source_id`. Trigger function `demo_documents_immutable()` raises on `UPDATE` or `DELETE` row triggers. No timestamps in rows; seed run logs carry UTC observation times. This table is explicitly a scaffold seam: S02 replaces it with workspace/source/source_version tables and migrates the seeded corpus into the demo workspace.

## 6. API surface for S01

All under `/api/v1`; JSON; UTC `Z` timestamps; error envelope `{code, message, retryable, request_id}`; header `X-Request-ID` echoed or generated; request validation errors never echo input values.

| Method & path | Purpose | Success | Empty / negative |
|---|---|---|---|
| `GET /health/live` | Liveness; no DB or migration dependency | 200 `{status:"live", mode}` | Always 200 while process serves, including when DB is down |
| `GET /health/ready` | Readiness with bounded wait: DB round-trip + Alembic revision equals head. `migrations:"missing"` when no version row/table, `"behind"` when the stored version is a known ancestor revision in the script history but not head, `"unknown"` when the stored version is not found in history. The `behind` state is genuinely tested with a test-only two-revision Alembic chain (`0001` product migration → synthetic `0002_test_head` in a temp script directory) on the test DB, then restored. | 200 `{status:"ready", mode, checks:{database:"ok", migrations:"ok"}}` | 503 `{code:"not_ready", message:"Service is not ready", retryable:true, request_id, status:"not_ready", checks:{database:"ok"|"down", migrations:"ok"|"missing"|"behind"|"unknown"}}` |
| `GET /meta` | Mode, capabilities, corpus integrity summary, runtime counters | 200 `{mode, spec_revision:"0.1", corpus_revision:"s01-v1", demo_available, live_available:false, model_available:false, corpus:{seeded, integrity, counts, sources, expected_digest, actual_digest}, runtime:{active_demo_pulls, pull_started_count}}` | Works in both modes; in live mode `demo_available:false`; empty DB `seeded:false, integrity:"empty"`; all capabilities consistent with mode |
| `GET /demo/corpus` | List synthetic documents (`kind`, `source_id`, `limit` 1..100 default 50, `offset` >=0) | 200 `{synthetic:true, origin:"synthetic", corpus_revision, integrity, counts, items:[Document], pagination:{limit, offset, total}}` | Unseeded DB: 200 with empty `items` and `seeded:false`/`integrity:"empty"` in summary; live mode 409 `demo_mode_required`; bad filter/bounds 422 `validation_error` |
| `GET /demo/corpus/{version_id}` | One corpus document with provenance, content, metadata | 200 `{id, source_id, slug, kind, revision, title, content, content_hash, metadata, corpus_revision, synthetic:true, origin:"synthetic"}` | 404 `not_found`; invalid UUID 422 `validation_error`; live mode 409 `demo_mode_required` |
| `POST /demo/sources/{source_id}/pull` | Delayed synthetic pull of the latest revision of a source through async adapter | 200 `{synthetic:true, origin:"synthetic", corpus_revision, source_id, version_id, revision, content_hash, delay_ms, elapsed_ms, unchanged:true}` | 404 `not_found`; live mode 409 `demo_mode_required`; invalid UUID 422 `validation_error`; latest revision = max revision for that source, verified on all 5 notes (revision 2) and single-version docs (revision 1) |
| `POST /ask` | Temporary S01 replay of a recorded answer; rejected live entry point for a model-backed answer | demo: 200 `{synthetic:true, simulated:true, origin:"prerecorded", model_usage:null, fixture_revision, corpus_revision, outcome, answer, claims, citations:[{version_id, source_id, quote, char_start, char_end, content_hash}], missing_evidence}` | Empty/partial/mismatched corpus: 409 `demo_corpus_unavailable` with error envelope only and no answer; unseeded corpus likewise; unknown question: 404 `demo_fixture_not_found`; non-null `space_id`: 422 `validation_error`; live mode: 503 `live_unavailable` (even for known fixture questions, never falls back) |

Notes:
- `/ask` is explicitly temporary. Its request is `{question: string, space_id: null}`; non-null `space_id` is rejected. S05 replaces it with `POST /spaces/{id}/questions` → `run_id` and `GET /runs/{id}`; no second permanent interface is promised.
- Demo responses for documents always carry `synthetic: true`, `origin: "synthetic"`, `corpus_revision`; recorded answers always carry the answer-provenance fields above. Tests assert these via explicit Pydantic response models.
- `/meta` capability computation: `demo_available = (mode == "demo")`, `live_available = False`, `model_available = False` in S01. `/meta` returns 200 in both modes; only `/health/*`, `/meta` are available in live mode; `/demo/*` returns 409 `demo_mode_required`, `/ask` returns 503 `live_unavailable`.
- Fixture validation before `/ask` returns: match normalized question to fixture revision `s01-fixtures-v1`; require full corpus integrity audit `ok` (thus all expected rows present, immutable, corpus revision matches fixture). For every citation require ALL of: cited `version_id` exists; `citation.source_id == document.source_id`; `citation.revision == document.revision`; `document.corpus_revision == fixture.corpus_revision`; `citation.content_hash == document.content_hash`; `quote` is non-empty after exact match and not whitespace-only; integer bounds satisfy `0 <= char_start < char_end <= len(document.content)` (explicitly checked before slicing, never relying on Python slice clamping); `document.content[char_start:char_end] == quote` on stored normalized text. Any failure → 409 `demo_corpus_unavailable`, no answer fields. Negative tests corrupt fixture fields one at a time while the corpus stays intact (wrong source_id, revision mismatch, content_hash mismatch, negative start, end > length, start == end, reversed bounds, empty/whitespace quote, wrong slice, unknown version_id) and assert 409 with no answer.
- The primary recorded fixture is the commercial-RAG control question ("Где от меня требуют опыт оценки RAG и что из моих работ это подтверждает?" with an English alias), outcome `insufficient_evidence`: no commercial RAG confirmation in profile materials; the only RAG-related material is the course kind; citations point to exact spans in the course and resume documents with offsets. The fixture is stored separately from production code (`prerecorded_answers.v1.json`) and from any statistical computation; S07 computes statistics from documents, S08 never counts replay as a model run, and the control story plus paraphrases are excluded from held-out evaluation.

## 7. Delayed source and the async lesson

- Interface: `SyntheticSourceAdapter` protocol with `async def pull(source_id: UUID, content_hash: str, delay_ms: int) -> PullAck`; demo implementation `await asyncio.sleep(delay_ms / 1000)` then returns the same source/content hash acknowledgement. Route looks up the latest revision in a short session and closes it before awaiting the adapter, so no DB connection is held during the delay; it records `delay_ms` from settings and measures elapsed with `time.perf_counter()`.
- Tracker: process-local `PullTracker` with `active_demo_pulls` gauge and `pull_started_count` monotonic counter, incremented immediately before awaiting the adapter and decremented in `finally`. Exposed in `GET /meta` under `runtime`. No content or identifiers in counters.
- Configuration: `SCOUT_DEMO_SOURCE_DELAY_MS` default `0`, ge=0, le=10000. Compose passes it through; acceptance run uses `2000`.
- Deterministic responsiveness proof (automated test and acceptance script), run against a real single-process Uvicorn server (its own event loop, real loopback socket) with an independent sync HTTP client:
  1. Snapshot `pull_started_count` from `/meta`; record client time `t0` immediately before launching the pull request in a background client thread.
  2. Main thread continuously loops (no fixed sleeps) issuing short client-timeout requests: `/meta` plus a rotating probe among `GET /health/live`, `GET /health/ready`, `GET /demo/corpus`. Each request records type, start offset from `t0`, duration, status and observed `active_demo_pulls`. Stop when the pull thread finishes (or a bounded timeout fails the test).
  3. Detection bound: the first `/meta` response that observes `pull_started_count` incremented and `active_demo_pulls == 1` must be received within 500 ms of `t0`. A fully blocking or partially blocking adapter (for example synchronous `time.sleep(1.5)` followed by `await asyncio.sleep(0.5)`) delays that response beyond 500 ms and fails deterministically.
  4. Continuous window checks: every probe/meta request completed while the pull is active must return 200 (probes) with latency < 500 ms; the max gap between consecutive active-window responses must be < 500 ms; each of `/health/live`, `/health/ready`, `/demo/corpus` must have at least one successful active-window probe; active-window coverage must span from detection within 500 ms of `t0` to at least 1500 ms after `t0` (for a 2000 ms delay), and all active probes must complete before the pull response arrives (pull thread still pending at probe completion).
  5. Pull elapsed measured by the independent client must be >= 2000 ms.
  6. Negative harness checks: tests inject a fully blocking adapter (`time.sleep(2)` in `async def`) and a partially blocking adapter (`time.sleep(1.5)` then `await asyncio.sleep(0.5)`) through the app factory and assert the same measurement function reports failure (detection latency >= 500 ms), proving the test discriminates blocking implementations.
  7. Record a timeline: pull_started, detection offset, every request start/end/duration/status, pull_completed. The acceptance script prints this JSON timeline into `reviews/S01/evidence/`.
- Local verification will run this on a real local single-process Uvicorn against local PostgreSQL 18 (Docker Desktop is blocked by missing virtualization support on this machine). Compose equivalent command is documented in `compose.dev.yaml`/README and recorded as untested-in-Compose with reason.
- Learning exercise (unsolved for Egor): compare sequential vs `asyncio.gather` pulls of 3 sources with a 2-second delay, predict wall time, then replace `asyncio.sleep` with blocking `time.sleep` and observe the event loop stall and failing responsiveness check; explain why async is cooperative concurrency, not automatic parallelism. No ready solution is placed in the learning packet.

## 8. Workspace boundaries, security, logging and cost

- No user data, no auth, no multi-user claim in S01. Demo data only; live mode has no secrets and no provider code path. Tests use a separate `scout_test` database. A test DB guard connects to the test URL, reads `SELECT current_database()`, and refuses to run migrations, truncation or cleanup if the name equals the main database name from `SCOUT_DATABASE_URL` or does not end with `_test`; the guard runs before every destructive test setup/migration operation and has its own negative tests.
- Base Compose publishes only the API on loopback; PostgreSQL is published only via `compose.dev.yaml` on loopback for local host-run tests/CLI. Containers talk over an internal Compose network.
- No outbound network calls in application code, tests or demo. No API keys in repo, Compose, logs or fixtures. Live mode is structurally unable to spend money in S01.
- Logging privacy: Uvicorn access log is disabled (`--no-access-log` / `access_log=False`). Application middleware logs JSON fields `request_id`, `method`, `route_template` (from `request.scope["route"].path` after routing, or `<unmatched>`), `status`, `duration_ms`, `mode` only; it never logs URL paths with parameters, query strings, headers, bodies, document text or exception messages. S01 always generates a server-side random 32-hex request ID (`secrets.token_hex(16)`) and ignores any incoming `X-Request-ID` value completely (never logged or echoed); response header and error envelopes carry the generated ID. Validation-error handler returns `{loc, type, msg}` without `input`, `ctx` or raw values; HTTP exception and catch-all handlers return static messages, generic 500 `internal_error` without tracebacks or DB details. Tests send sentinel strings in query params, invalid path UUIDs, `X-Request-ID` header, question/body and assert the sentinels are absent from error responses and captured application/uvicorn logs.
- Error envelope for every non-2xx JSON response, including 404/405/422/409/500/503 with codes: `not_found`, `method_not_allowed`, `validation_error`, `demo_mode_required`, `live_unavailable`, `demo_fixture_not_found`, `demo_corpus_unavailable`, `not_ready`, `internal_error`.

## 9. Evaluation leakage and reproducibility

- No evaluation dataset is used for tuning in S01 and no model is called. The pre-recorded answer is a fixed replay fixture derived from the spec's control story and is labelled `synthetic`, `simulated`, `origin:"prerecorded"`, `model_usage:null`.
- Oracle separation: statistical expectations from the spec are kept in documentation/tests, not in the production algorithm; S07 must compute them from documents, and S08 must not count replay as a model run. The control story and its paraphrases are excluded from the held-out evaluation split, which is fixed before any retrieval experiments (recorded as an S04 prerequisite in `docs/decisions.md`).
- The control story is embedded in the corpus with distinct scenario metadata so S07/S08 can test control group A, A_copy, B, C: N=3, required Python 2/3, required RAG 1/3, preferred RAG 1/3, required TypeScript 1/3; after excluding B: N=2, required Python 1/2, required RAG 0/2, preferred RAG 1/2, required TypeScript 1/2; commercial RAG unconfirmed in both cases. S01 does not compute these numbers in code or tables; it only prepares source materials and verifies corpus invariants (A/A_copy equality, 5 conflicting note pairs, no commercial RAG in profile).
- Reproducibility: deterministic corpus generator, stable UUIDv5 IDs, canonical normalization, full-field digest, fixed `uv.lock` used with `uv sync --frozen`, Docker base and database images pinned by digest, uv pinned to 0.12.17, no clock/random input in corpus. Time zone is UTC everywhere; the backend does not read a local time zone.
- Known limitation: synthetic data is not evidence about the real labour market; API and fixtures state provenance; no statistics are presented as market facts.

## 10. Risks and mitigations

| Risk | Mitigation |
|---|---|
| Scope creep into S02/S03/S05 (workspaces, jobs, retrieval) | Explicit out-of-scope list; demo-only table and `/demo/*` routes; `/ask` marked temporary; S02 schema introduced in its own migration. |
| Confusing fixture with computed/model output | Explicit distinct provenance fields for documents vs fixture; tests assert fields; learning note explains; oracle kept out of production code. |
| Seed drift, partial corpus, or accidental overwrite | Generator + UUIDv5 + immutable rows enforced by trigger; single-transaction atomic seed; exact set audit; full-field digest; mismatch rollback; corruption tests for content/metadata/missing/extra rows and mid-seed failure. |
| Live mode accidentally replaying demo answers or calling a model | Single capability check in `/ask` first; live returns 503 before fixture lookup; no provider SDK installed; `/demo/*` 409; `/meta` coherent per mode; tests cover live mode including known fixture question. |
| Blocking call in async route hides responsiveness bug | `asyncio.sleep` in adapter; tracker counters observed through `/meta`; real single-process Uvicorn test asserts requests complete inside active window and before pull completes; acceptance timeline; Egor's exercise introduces blocking variant. |
| Docker Desktop unavailable on this machine (virtualization support not detected) | Do not block on Docker repair; validate Compose statically (`docker compose config`), run the same app/migrations/seed/tests against a local PostgreSQL 18 cluster on port 55432, run real Uvicorn responsiveness check, record Compose container startup/liveness/readiness as blocked/untested with the sanitized error and exact commands to rerun once Docker works. |
| Readiness false positives or hung checks | DB round-trip + Alembic head compare with bounded timeout; states for missing/behind/unknown/down; tests for proxy-induced connection loss and recovery, stale/missing migration, and liveness unaffected. |
| Test accidentally targets main DB | Separate `SCOUT_TEST_DATABASE_URL`, runtime `current_database()` guard with `_test` suffix and main-name refusal before destructive operations, negative tests for guard. |
| Log leakage of queries, paths, inputs | Uvicorn access log off; route-template-only middleware; validated request IDs; sanitized validation errors; sentinel tests over responses and captured logs. |
| Unpinned images or dependency drift | Image digests pinned, uv pinned, `uv.lock` frozen installs. |
| Reviewer disagreement on S01 data model or async demo surface | Design findings resolved and recorded in `docs/decisions.md`; design recheck before implementation; plan updated. |

## 11. Execution order and acceptance checklist

1. Save spec copy (done, hash verified), update plan (this file), record decisions, run design recheck with `gpt-6.3-astra`; resolve material findings.
2. Initialize Git repository after spec-only review; implement scaffold, config, DB, migration, corpus generator, seed, fixtures, API, adapter, tracker.
3. Add Dockerfile, Compose base + dev override, Postgres test-DB init script, `.env.example`, README (Windows + Compose), `docs/decisions.md`, `docs/progress.md`.
4. Run quality gates on host Python 3.14 + local PostgreSQL 18: `uv sync --frozen`, `ruff check`, `ruff format --check`, `mypy`, `pytest` (unit + DB integration with test DB guard), `alembic upgrade head` + downgrade/upgrade smoke.
5. Acceptance evidence under `reviews/S01/evidence/`:
   - Compose config static validation `docker compose config` for base and dev override; record Docker Desktop failure sanitized (virtualization support not detected) and mark container startup/health/seed/live-container checks as untested.
   - Local clean-start equivalent: fresh database, migration to head, readiness 200; missing/behind migration and DB-down/recovery readiness checks; liveness 200 while DB unavailable; API up with empty corpus `/meta` and `/demo/corpus`; seed run 1 and run 2 JSON outputs with equal digest/full ID set/40 sources/45 versions/inserted=0/updated=0/unchanged=45; `seed --check` ok; corruption detection tests; A/A_copy hash equality; five conflicting note pairs; no commercial RAG in profile metadata/text checks.
   - Demo offline: no keys present, `/meta` consistent (`demo_available:true`, `live_available:false`, `model_available:false`), `/ask` returns labelled fixture with verified citations/offsets; unknown question 404; non-null `space_id` 422 without echoing; unseeded/partial corpus `/ask` 409 `demo_corpus_unavailable` without answer.
   - Live mode: start second Uvicorn with `SCOUT_MODE=live`; `/meta` coherent (`demo_available:false`, `live_available:false`); `/ask` known fixture question 503 `live_unavailable`; all `/demo/*` 409 `demo_mode_required`; no fallback; `/health/live` 200 and `/health/ready` 200.
   - Complete negative matrix: missing and non-UUID path IDs 422; invalid/unknown `kind` filter 422; non-UUID `source_id` filter 422; `limit` 0/101/non-int and negative `offset` 422; page beyond total returns 200 empty items with unchanged total; unknown route 404 and wrong method 405 use the error envelope; invalid `SCOUT_MODE` and invalid `SCOUT_DEMO_SOURCE_DELAY_MS` (negative, >10000, non-int) are rejected by settings validation at startup; corrupted full corpus and each corrupted-citation case return 409 `demo_corpus_unavailable` with no answer; test DB guard rejects main DB name and non-`_test` names; concurrent first-seed runs both finish with structured output (one inserts 45, one reports unchanged=45) and no unhandled uniqueness error.
   - Delayed source: real single-process Uvicorn with `SCOUT_DEMO_SOURCE_DELAY_MS=2000`; run `scripts/async_pull_check.py` capturing timeline where detection of active pull is < 500 ms from pull start, probes continuously cover the window through >= 1500 ms with max gap < 500 ms, liveness/readiness/corpus each return 200 in < 500 ms inside the active window and before pull completes, and pull lasts >= 2000 ms; pytest also proves the same measurement fails for fully blocking and partially blocking injected adapters; pull picks revision 2 on notes.
   - Log privacy: captured app/uvicorn logs contain no sentinel from query/path/`X-Request-ID` header/body and no document content; server-generated request IDs only; error envelope fields present on all negative cases.
   - Compose runtime checks blocked on Docker (recorded untested until virtualization works): clean start with empty volume, migrate completes before API ready, healthchecks pass, seed inside container twice, live-mode container, and restart with persisted volume retaining corpus without reseeding; Dockerfile build and digest pull availability.
   - Reproducibility artifacts: command list, exit codes, `uv.lock` hash, image digests, tool versions, actual outputs.
6. Request implementation review with actual base..head, staged/unstaged/untracked paths, tests, outputs, known gaps (fresh request/output filenames, `gpt-6.3-astra`). Fix findings, rerun affected checks, request recheck with prior findings, changed paths and regression evidence.
7. Write `learning/S01/index.md` and `learning/S01/review.md`: short theory, real file/symbol/commit references, data-flow map, reproducible failure, architectural trade-off, five interview questions, one "what changes if…" question, one unsolved exercise (sequential vs parallel pulls and blocking event loop), links to actual review reports and test evidence, exact walkthrough start path for Codex. Keep engineering status (`planned → building → review → fixes → verified`) separate from learning status (`pending → walkthrough → practice → understood`; only Egor marks understood).
8. Russian final summary with actual results, exact blocked/untested items, and proposed S02 entry point.

Acceptance evidence must state what was actually run and what remains untested. No review or lesson is marked complete without evidence.
