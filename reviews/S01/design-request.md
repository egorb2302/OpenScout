Review request for Codex

Project / module / specification revision: Scout / S01 (Scaffold and demo corpus) / specification 0.1 (`Scout-Spec-v0.1.md`)

Review type: design contract

Goal and user-visible behavior:
Scout is a personal research workspace over owner-selected vacancies, resume, projects and notes: requirement comparison, evidence for matches with first-source passages, unconfirmed skills and learning priorities; the same search works over learning materials. The user's main check is to see within five minutes which skills are explicitly required and which personal materials confirm them, with every conclusion traceable to a source fragment and with search answers, corpus statistics and recommendations kept as three distinct result types.

S01 delivers only the runnable scaffold and the demo corpus: Docker Compose (Postgres with pgvector image prepared for S04, migration one-shot service, FastAPI API), separated liveness and readiness, explicit `demo`/`live` configuration (demo default, live explicitly unavailable), deterministic synthetic materials with stable identifiers (30 vacancies including the A / exact copy of A / B / C control story, 5 profile materials including a course-kind RAG introduction and a TypeScript project, 5 notes with two conflicting revisions each), idempotent seed verified by two consecutive runs producing the same corpus digest, an offline demo that answers a pre-recorded fixture without any model or key and clearly marks it simulated, a live-mode 503 `live_unavailable` for the model-backed question entry point, and a synthetic source adapter with a 2-second non-blocking delay used to prove API responsiveness (liveness/readiness/corpus reads stay fast while a delayed pull is in flight).

Repository, branch, base..head, uncommitted changes if any:
Spec-only review. No Git repository exists yet (`D:\projwcts\OpenScout` is empty apart from this review folder and the specification copy); base..head is `spec-only`; no implementation exists. After this review and resolution of material findings, the repository will be initialized and S01 implemented. Later implementation and recheck requests will list the actual commits and file states.

In-scope paths and interfaces (planned, see `reviews/S01/plan.md` for detail):
- `Scout-Spec-v0.1.md` — canonical specification copy, SHA-256 identical to the attached revision.
- `reviews/S01/plan.md` — S01 plan, product summary, S01–S10 outline, data provenance, schema seam, API surface, acceptance checks, risks.
- Planned implementation paths (not yet created): `pyproject.toml`/`uv.lock`, `src/scout/` (config, db, models, migration `0001_s01_scaffold` with demo-only `demo_documents`, corpus generator, seed CLI, FastAPI app and `/api/v1` routes, pre-recorded fixture, synthetic source adapter), `alembic/`, `tests/`, `Dockerfile`, `compose.yaml`, `.env.example`, `README.md`, `docs/decisions.md`, `docs/progress.md`, `reviews/S01/evidence/`, `learning/S01/index.md`, `learning/S01/review.md`.

Questions for this design review:
1. Whole specification: find conflicting, ambiguous or under-specified requirements across product path, architecture, data model, modules S01–S10, review format and learning packet that could cause rework or contradictory contracts between modules. For each conflict, propose a concrete resolution and say whether it blocks S01 or a later module.
2. S01 scope and seams: is the proposed S01 boundary correct, especially the demo-only `demo_documents` table versus introducing workspace/source/source_version in S02, the `/api/v1/demo/*` routes versus future `/spaces/{id}/...` routes, and `/ask` as the mode-aware model entry point? Should anything be moved into or out of S01?
3. Data provenance: is the synthetic 30 vacancies + 5 profile materials + 5 conflicting notes (10 versions) design faithful to the spec? Are provenance fields (`synthetic`, `corpus_revision`, `origin`, `simulated`, `model_usage`) and the fixture/control-story distinction sufficient to prevent presenting pre-recorded or synthetic output as real market data or model output?
4. Duplicate vacancies: does keeping A and its exact copy as two sources with the same normalized content hash (40 sources / 45 versions), while S01 does not compute statistics, set up S02/S07 correctly (N=3, Python 2/3, required RAG 1/3, preferred 1/3, 0/2 after excluding B) without pre-computing those numbers in S01?
5. Evidence boundaries: is distinguishing `resume`, `project`, `course`, `note` kinds in S01 enough to keep coursework out of commercial-experience evidence in S07? Should conflicting notes be excluded from skill evidence? Any risk that the course or notes accidentally count as commercial RAG confirmation?
6. Workspace boundaries and security: S01 has no auth and only a demo corpus. Are loopback-only published ports for API and Postgres, a separate `scout_test` database, content-free logs, no outbound calls and no provider SDK acceptable for S01, and what minimal boundary must already exist now so S02 can add server-side access without redesign?
7. Evaluation leakage and reproducibility: are deterministic UUIDv5 IDs, NFC/LF normalization, SHA-256 content hash, canonical corpus digest excluding timestamps, fixed `corpus_revision = s01-v1`, pinned dependencies/images, and the labelled pre-recorded fixture sound? Does using the spec's control-story expectation as a pre-recorded fixture risk evaluation leakage or later confusion with S07/S08 computed results?
8. Delayed source and async lesson: does the planned single delayed pull endpoint with `asyncio.sleep` (plus concurrent responsiveness test and a real-container 2 s check) correctly separate cooperative async I/O from parallel execution, and what should remain unsolved for Egor's exercise?
9. Acceptance criteria: review the planned acceptance checks in `reviews/S01/plan.md` section 11 and identify missing negative cases or evidence that would make the S01 acceptance claim weak or unverifiable.

Constraints:
- Specification 0.1 is the source of truth; the Kickoff constraints also apply: S01 only, synthetic data, offline defaults, stack from the spec (Python/FastAPI/Pydantic/SQLAlchemy/Alembic/PostgreSQL; React/TS/Vite deferred until a UI scenario exists), no live integration, no API charges, no publishing, no deployment, no credentials or private user data in any file.
- Independent reviewer model is selected by CLI as `gpt-6.3-astra`; this is a read-only design review.
- Acceptance criteria to validate: Compose startup works; liveness and readiness are distinct; synthetic IDs are stable; two consecutive seed runs yield the same corpus; offline demo works without keys; live mode is explicitly unavailable (no fallback); API stays responsive while a source is delayed by two seconds; evidence is reproducible and honest about what is untested.

Commands run, actual outcomes, evidence locations:
- Read `Scout-Spec-v0.1.md` in full (249 lines).
- Copied the attached spec to `Scout-Spec-v0.1.md`; SHA-256 of both files equals `B4D7CDE709A45BDE9EC466CF3B1A62070FAB692F3B3FACBAE866775406C868DD`.
- Inspected working directory `D:\projwcts\OpenScout`: empty, not a Git repository; no existing work to preserve.
- Checked local toolchain: git 2.55.0, Docker 29.7.2, Docker Compose v5.5.0, uv 0.12.17, Node 24.20.0, Python 3.14.7; Codex CLI 0.174.0-alpha.17 at `C:\Users\Dell\.codex\.sandbox-bin\codex.exe` with default config model `gpt-6.3-astra`. Host port 5432 is occupied, so planned loopback ports are API 8087 and Postgres 55432 (configurable).
- Checked package versions on PyPI and pgvector Docker Hub tags and SQLAlchemy async psycopg usage in Context7; versions are recorded in `reviews/S01/plan.md` section 4.
- No implementation, tests, seed runs or containers have been run yet.

Model profile, dataset version, costs, untested paths:
- Model profile: demo only; no model provider is wired; pre-recorded fixture replay only. Dataset version: planned `corpus_revision = s01-v1` (synthetic). Costs: $0 planned; no paid calls. Untested paths: everything in implementation until built; live model behavior is intentionally unimplemented in S01.

Open questions and previous findings:
- No previous review findings.
- Decisions I need the reviewer to confirm or correct: (a) S01 demo-only table and scope boundary; (b) pre-recorded control-story fixture wording and labelling to avoid evaluation leakage; (c) `/ask` live-mode 503 versus `/demo/*` live-mode 409 behaviour; (d) loopback-published Postgres port for local tests versus no host port at all; (e) whether `corpus_digest` should include document metadata in addition to IDs/hashes.

Read-only review. Do not edit, deploy or contact external recipients.
Return severity, file:line, concrete failure and fix per finding.
List remaining risks and missing evidence separately.
