# Scout — Review Guide (S07 and S08)

Independent reviews use the real Codex CLI (`gpt-6.3-astra`, reasoning medium) through the OpenCode flow script. This file gives the reviewer the module boundaries, binding contracts, verification evidence and known limits for both modules in the S07/S08 closeout.

Review ranges for this closeout:

- S07 module review: base `7539354b4b9c5455ba85339d9c97e001c55ca804`, head `f2cbe780b9db2822ab3a8cd0f95c8134da804f3a` (published S07 history; apply fixes as new commits on top of the branch, do not rewrite history).
- S08 module review: base `f2cbe780b9db2822ab3a8cd0f95c8134da804f3a`, head `b7ad592a1eec2b71132ac93145ead31eee78509e`.
- Final integrated review: base `f2cbe780b9db2822ab3a8cd0f95c8134da804f3a`, head `origin/main` candidate (all S08 code plus S07/S08 closeout fixes and documentation).

## S07 — Career Matrix

### Module and Scope (S07)

- Project: Scout, local-first research workspace over a bounded source corpus.
- Specification: `Scout-Spec-v0.1.md` revision 0.1, SHA-256 `B4D7CDE709A45BDE9EC466CF3B1A62070FAB692F3B3FACBAE866775406C868DD`.
- Module under review: S07 — career matrix. Base `7539354b4b9c5455ba85339d9c97e001c55ca804` (verified S06; 348 tests, local acceptance 19/19, container 12/12).
- Binding design contract: `reviews/S07/plan.md` revision 8. Design review rounds: `reviews/S07/design-review.md` (fix first 0C/2H/6M), `design-recheck-01-review.md` (fix first 0C/2H/4M), `design-recheck-02-review.md` (fix first 0C/2H/3M), `design-recheck-03-review.md` (fix first 0C/1H/2M), `design-recheck-04-review.md` (fix first 0C/1H/2M), `design-recheck-05-review.md` (fix first 0C/1H/1M), `design-recheck-06-review.md` (**ship**, 0 critical/high, 1 medium advisory F26 applied in rev 8). Decisions D-098–D-105 in `docs/decisions.md`.
- S07 adds LangChain LCEL + Pydantic structured vacancy extraction, versioned skill dictionary with protected boundaries, priorities/levels/OR alternatives/conflicts, per-version filters and exact dedup sample counts, dated idempotent career-report snapshots, SQL matrix counts/shares, independent profile lexical search with conservative classification, optimistic manual overrides with immutable snapshots and reconciliation, Markdown export with full escaping/contact redaction, duplicate-preserving source-delete scrub and migrations `0008_s07_career_matrix` + `0009_s07_hardening` + `0010_s07_hardening` + `0011_s07_rep_consistency`.
- Review history before this independent Codex review: `reviews/S07/implementation-review.md` and `recheck-01-review.md` through `recheck-22-review.md` (all fresh-context DeepSeek subagent review of the original S07 commit chain; final Codex review was skipped when Egor directed push; see `docs/progress.md` S07 journal for the fixed findings F1–F40 and the subsequent full-range fixes).

### Spec Acceptance Checks (S07)

- S07 implementation: structured extraction through real LangChain LCEL (`RunnableLambda` + `PydanticOutputParser` on pinned `langchain-core==1.9.6`) and strict Pydantic schemas; priorities `required/preferred/ambiguous`, `level`, OR `group_id` alternatives, manual overrides and SQL counts are implemented without external model calls, charges or new services/extensions.
- S07 acceptance: control story A/A-copy/B/C yields N=3, Python 2/3, required RAG 1/3, preferred RAG 1/3, TypeScript 1/3; exact copy does not increase N; excluding B yields N=2 and required RAG 0/2 while the old dated report/export remains stable; course is `learning_only` and never confirms commercial RAG; profile `RAG` stays `not_confirmed`; disputed requirement override saves exact evidence link, ticks `expected_version`, rejects stale/global mismatches and survives new reports with the same content; duplicate non-representative deletion keeps shared group evidence; representative promotion refreshes attributes/provenance/pages and transfers overrides to every surviving report target.
- S07 practice: Russian `learning/S07/index.md` includes a manual check where one vacancy mentions Python twice and explains the denominator; learning stays `pending` until Egor.
- S01–S06 invariants remain in force: exact citations/offsets/quotes, abstention, prompt-injection as data, owner/demo isolation, durable fenced question runs, source-delete scrub/loss markers, privacy of logs/evidence, RRF/lexical contracts.

### In-Scope Paths (S07)

- Dictionary/matcher: `src/scout/skills.py` (`scout-skills-v1`, protected boundaries, longest non-overlap, canonical IDs/labels).
- Extraction chain: `src/scout/career_extract.py` (strict Pydantic models, LCEL chain, text-first attributes/provenance, operand-scoped OR parser, per-mention review flags, exact evidence verification, limits).
- Career service: `src/scout/career.py` (report creation/idempotency/workspace lock, per-version filter/dedup/limits, SQL matrix counts/shares, independent profile search/classification, report/list/skill detail, override snapshots/PATCH/reconciliation, export escaping/contact redaction/fixed versions/citation index, two-phase scrub/promotion/repagination/override transfer).
- Schema/migration: `src/scout/models.py` (S07 tables/constraints), `alembic/versions/0008_s07_career_matrix.py` (tables, triggers, loss/repagination/promotion guards, no-delete, downgrade refusal), `alembic/versions/0009_s07_hardening.py` (hardened document promotion guard replacing function/trigger, downgrade restores 0008 guard), `alembic/versions/0010_s07_hardening.py` (promotion requires old representative loss and first surviving version by order; downgrade restores 0009 guard), `alembic/versions/0011_s07_rep_consistency.py` (deferred representative/document consistency triggers; downgrade drops them), `src/scout/contacts.py` shared contact redaction/quote trimming, `src/scout/workspaces_service.py` source-delete hook, `src/scout/limits.py` caps.
- API/deps: `src/scout/api/career_routes.py`, `src/scout/api/schemas.py`, `src/scout/api/main.py`, `pyproject.toml`/`uv.lock` (`langchain-core==1.9.6`).
- Tests/acceptance/docs/learning: `tests/s07_support.py`, `test_s07_extraction.py`, `test_s07_reports.py`, `test_s07_api.py`, `test_s07_scrub.py`, `test_s07_matrix.py`, `test_s07_limits.py`, `test_s07_profile.py`, `test_s07_migration.py`, adapted shared support/HEAD/readiness tests; local acceptance 20/20 (`s07_career_matrix`), isolated container acceptance 13/13 (`container_s07_career_matrix` in `scout_s07_acceptance_<suffix>` ports 8101/55536); `reviews/S07/evidence/`; `README.md`, `REVIEW.md`, `docs/decisions.md`, `docs/progress.md`, Russian `learning/S07/index.md` + `review.md`.

### Focus Areas (S07)

1. **Design findings closure F1–F26 (plan rev 8):** F1 clause-local explicit action-verb/passive-participle practice evidence with no bare noun confirmation and guards (`Completed a RAG course`, `Built Python services; RAG skills`, `RAG project ideas`, `RAG experience required`, `Created a list of RAG project ideas`, future `I will build...`, failed attempts) while raw profile positives (`automated CSV and SQL reports with Python`, `Python scripts that validate...`, `TaskFlow ... written in TypeScript`) confirm; F2/F10/F15 requirement snapshots immutable vs later PATCH elsewhere, GET exposes `latest_override_version`/`override_outdated`, explicit reconciliation, `expected_global_version` checked under lock with `max+1`; F3 contact redaction on export; F4/F9/F11/F16/F17/F19 duplicate survival, promotion provenance/page repagination/override transfer, unified `(source_created_at, source_id)` ordering, conflicting merge version bump; F5 `level`; F6/F14/F20 operand-scoped expression parsing with trailing prose ignored, scoped OR, direct priority only from non-OR mentions; F7 scan vs result limits; F8 required `Idempotency-Key` replay/conflict; F12 per-mention `review_required`; F13/F3 export full escaping/redaction; F18 shared-verb object list positives; F21/F24 order-independent two-phase override transfer to every surviving target; F22 meta-object guard; F23 per-version filters before dedup rep selection; F25 intention/future/conditional before verbs; F26 failed/unfinished attempts excluded.
2. **Extraction/dictionary:** protected punctuation names, case-sensitive `Go`, longest non-overlap, no Java/JavaScript or LangChain/LangGraph leaks, exact quote/offsets/match bounds inside <=1000 quote, page/heading references, metadata/title fallback provenance, `unspecified` never absent, salary currency no conversion, Pydantic/LangChain parser failure/limits to unrecognized, no comments in production code.
3. **Report sample/SQL:** per-version metadata divergence with identical text; representative earliest matching version `(source_created_at, source_id)`; before/after dedup counts; one requirement row per document+skill one vote despite duplicate mentions; conflict strictest strictness and evidence links; alternative-only not counted direct; `N=0` empty matrix/null shares; scan limits before extraction and result limits after filter fail closed without partial report; SQL `COUNT(*) FILTER` counts/shares.
4. **Profile/export/privacy:** independent lexical search quota 5/pool 20 over `resume/project/course` only; course always learning_only; negative/intention/unclassified visible but non-confirming; classification per mention; protected email/URL spans in sentence bounds; export escapes all untrusted fields via contact redaction -> `html.escape` -> full Markdown punctuation escaping, no raw HTML/images/links, no note/uri/metadata, lost quotes omitted; all logs ids/counts only; no external network/model/key use.
5. **Overrides/scrub/migration:** PATCH shapes/locking/ownership/lost/conflict semantics, snapshot immutability, new report copy of latest global override, content/dictionary change non-application; source delete two-phase across reports, duplicate survival, representative promotion re-extraction and repagination under `scout.allow_evidence_repage`, override merge/tie rules and removal only after transfers, full loss scrub for docs/requirements/evidence/profile/report; triggers reject tamper/restore/direct delete; downgrade refusal with rows and clean drop preserving S06/vector/demo golden digest; HEAD `0011_s07_rep_consistency`.
6. **Full-module hardening regressions beyond the named F1–F40 cases:** negation/negated heading/priority inheritance, modal/intention/passive/foreign-subject guards, alternatives with `either`/semicolons/nested expressions, contact URL/phone/email redaction across export and clipped quotes, export escaping, representative promotion and immutable override reconciliation, source-delete cleanup of all career/profile/report data, workspace/owner isolation, and regressions affecting S01–S06.
7. **Evidence/docs/learning:** 20/20 local acceptance, 13/13 container acceptance, 403-test pytest evidence, quality gates, secret scan clean, README/REVIEW/decisions/progress accurate, Russian learning packet theory/data flow/files/reproducible trace/Python-twice denominator exercise/negative scenario/5 interview questions, learning `pending`.

### Verification Commands (S07)

```powershell
uv run ruff check .
uv run ruff format --check .
uv run mypy
uv run pytest
uv run python scripts/acceptance_local.py --evidence-dir reviews/S07/evidence
uv run python scripts/acceptance_container.py --evidence-dir reviews/S07/evidence
```

Tests use separate local PostgreSQL with pgvector via `SCOUT_TEST_DATABASE_URL`; local verification uses the pinned `pgvector/pgvector:1.0.0-pg17` dev container on `127.0.0.1:55432`. Local acceptance creates a temporary `scout_acceptance_<hex>` database and temporary storage and drops only that temporary database/storage. Container acceptance uses isolated Compose project `scout_s07_acceptance_<suffix>` on loopback ports 8101/55536 (or next free) with temporary volumes; cleanup `down -v` only for that project.

### Known Limits and Out-of-Scope (S07)

- Extraction is deterministic rule/dictionary parsing, not a live LLM/NER extractor; dictionary `scout-skills-v1` covers curated skills and aliases; unrecognized documents/requirement lines are reported separately. No live structured-extraction provider seam or charges.
- Profile classification is conservative deterministic cue/clause logic, not semantic entailment; `unclassified`/negative/learning rows remain visible but do not confirm. No unified similarity threshold.
- Report caps (scan 2000 versions/5M chars; result 500 versions/300 docs/2M chars/10k mentions) fail closed; no partial/truncated report.
- Career reports are personal-workspace only; fixed demo workspace remains read-only like S05/S06.
- No requirement extraction from PDF tables/OCR beyond existing S03 parsing; no UI (S09), evaluation harness (S08), workspace deletion/backups (S10); learning status remains `pending` until Egor completes walkthrough/practice.

## S08 — Evaluation and Observability

### Module and Scope (S08)

- Project: Scout, local-first research workspace over a bounded source corpus.
- Specification: `Scout-Spec-v0.1.md` revision 0.1, SHA-256 `B4D7CDE709A45BDE9EC466CF3B1A62070FAB692F3B3FACBAE866775406C868DD`.
- Module under review: S08 — evaluation and observability. Base S07 pushed on `main` at `f2cbe780b9db2822ab3a8cd0f95c8134da804f3a` (403 tests, local acceptance 20/20, container acceptance 13/13).
- Binding design contract: `reviews/S08/plan.md` revision 4. Design reviews: `reviews/S08/design-review.md` (round 1 fix first: 2 critical, 8 high, 6 medium), `reviews/S08/design-recheck-01-review.md` (round 2 **ship**, 0 critical/high, 5 medium + 3 low advisories applied in rev 3), `reviews/S08/design-recheck-02-review.md` (round 3 fix first doc contradictions/omission applied in rev 4), `reviews/S08/design-recheck-03-review.md` (round 4 **ship**, 0 findings). Decisions D-129–D-134 in `docs/decisions.md`.
- S08 adds: fixed `s08-eval-v1` synthetic dataset (40 questions: 25 dev / 15 held_out, 10 unanswerable, 10 multi-source, exact current-version reference spans), hidden pre-indexed evaluation workspace and explicit `prepare`, READ ONLY REPEATABLE READ one-snapshot vector/lexical/hybrid retrieval metrics (`Recall@5`, `MRR`, raw counts/misses/config/latency/mixing checks), production-path demo reference answer evaluation with citations/refusals/costs and honest target status, strict explicit live-model gate with run-wide cost/call/time budget, opt-in manual claim review export/import, always-on redacted allowlisted JSONL traces and optional disabled-by-default Langfuse OTLP/HTTP export, strict artifact/CLI/limits and privacy tests, local acceptance 20→21 (`s08_evaluation`), isolated container acceptance 13→14 (`container_s08_evaluation`), evidence and Russian learning packet. No database migration, HTTP API endpoint, new service or new dependency was added.
- Review history before this independent Codex review: preliminary fresh-context DeepSeek subagent implementation review `reviews/S08/implementation-review.md` (fix first: 0C/0H/4M/2L) closed in `reviews/S08/implementation-recheck.md` (ship, 0 findings); final Codex review was deferred while the Codex CLI was unavailable.

### Spec Acceptance Checks (S08)

- S08 implementation: fixed evaluation dataset and separate held-out subset are present and validated (`src/scout/evaluation/data/eval_dataset.v1.json`, `dataset.py`); all reference spans point to current/latest corpus revisions with exact quotes/offsets; unanswerable questions are term-isolated against the unbounded corpus token vocabulary and assert `reference_draft(question, ()) == insufficient_evidence`.
- Evaluation workspace: hidden deterministic `EVALUATION_WORKSPACE_ID`/`EVALUATION_OWNER_ID` with `template="custom"`; `prepare` is idempotent and audits expected content/sources/versions/generations/chunks/embeddings/vector dimensions; `run` never prepares, uses one READ ONLY REPEATABLE READ transaction, verifies snapshot digest/config/vector space/candidate generations/coverage/all-zero skips/expected 40 sources, and fails closed on unprepared/mismatched/mixed/foreign state.
- Retrieval and answer metrics: vector/lexical/hybrid run on the same versions and limits; raw per-question counts/misses/config/ids; macro Recall@5 and MRR (reference span overlap by `(source, version, [char_start, char_end))`, touching edges no hit); nearest-rank p50/p95; demo reference answers through production `select_context`/`AnswerRequest`/`validate_answer_draft` with exact citation counting, correct refusals (`full >= 8/10`, reported `met|not_met` after actual run), fabricated-final-zero, latency/cost fields; no `passed` key anywhere; live gate blocked/default/incomplete paths and loopback-tested live path with global call/cost/time budgets, clamped timeout, unknown usage fail-closed.
- Observability/privacy: `traces.jsonl` strictly allowlisted and redacted (no raw question/document/quote/claim/prompt/header/key); run JSON/report dataset block basename only, no absolute path; Langfuse disabled by default (zero network), incomplete config fails `langfuse_config_invalid` with zero calls, enabled loopback conformance verifies `/api/public/otel/v1/traces`, `Authorization: Bearer`, `langfuse-project-id`, `x-langfuse-ingestion-version: 4`, full OTLP envelope, response cap, timeout, no redirects/retries, failure no secret leak.
- Manual review: default artifacts only redacted `claims_count`; opt-in `--manual-review-out` local synthetic-only JSONL; `apply-manual-review` validates run/dataset hash/question/claim index/duplicates/verdicts and writes marked copy with `status=not_reviewed|partial|reviewed`; no model judge.
- S08 practice: Russian `learning/S08/index.md` + `review.md` include Recall@5/MRR theory, data flow/files, reproducible offline run and evidence trace, four-question manual exercise and disagreement explanation, negative no-live-key scenario, privacy/Langfuse design, trade-offs, five interview questions; learning stays `pending` until Egor.
- S01–S07 invariants remain in force: exact citations/offsets/quotes, abstention, prompt-injection-as-data, owner/demo isolation, durable fenced runs with budgets/cost fail-closed, content-free logs, source-delete scrub/loss markers, no schema/API drift in S08. S08 adds no migration/API/dependency.

### In-Scope Paths (S08)

- Dataset: `src/scout/evaluation/data/eval_dataset.v1.json`.
- Evaluation package: `src/scout/evaluation/{dataset,ids,workspace,runner,metrics,traces,langfuse,manual,cli,errors,__main__,__init__}.py`.
- Settings/limits: `src/scout/config.py` (Langfuse settings/validation, `SecretStr`, `langfuse_configured`), `src/scout/limits.py` (S08 limits), `.env.example`, `compose.yaml` env passthrough.
- Tests/support: `tests/s08_support.py`, `tests/test_s08_dataset.py`, `test_s08_metrics.py`, `test_s08_workspace.py`, `test_s08_runner.py`, `test_s08_answers.py`, `test_s08_traces.py`, `test_s08_langfuse.py`, `test_s08_cli.py`.
- Acceptance: `scripts/acceptance_local.py` (`_run_s08_acceptance`, env scrub incl. `SCOUT_LANGFUSE*`/tracing/live, `s08_evaluation`, sentinel scan) and `scripts/acceptance_container.py` (`container_s08_evaluation` in isolated project `scout_s08_acceptance_<suffix>`).
- Evidence/docs/learning: `reviews/S08/evidence/` (`evaluation-run.json`, `evaluation-report.md`, `traces.jsonl`, `s08-evaluation.json`, `summary.json`, `pytest.txt/xml`, `quality-gates.txt`, `container-acceptance.json`), `README.md`, `REVIEW.md`, `docs/decisions.md`, `docs/progress.md`, Russian `learning/S08/index.md`, `learning/S08/review.md`.

### Focus Areas (S08)

1. **Dataset and held-out integrity:** strict extra-forbid schema, exact v1 counts (40/25/15/10/10, 30 answerable, 20 single-source, 10 multi-source, 6/4 split allocations), latest/current revision spans with exact code-point quotes/offsets and hashes, no old note revision, unique ids/questions, no fixture-question duplication, unanswerable zero primary-token overlap with unbounded `analyze_text(...).expanded` vocabulary + `reference_draft` abstention, missing/invalid/bad-digest/oversized mutations rejected with static `evaluation_dataset_invalid` and no artifact, held-out frozen.
2. **Workspace preparation and snapshot proof:** deterministic hidden workspace IDs/owner/template, `/spaces` invisibility, demo/user untouched, contents deduped by `content_hash`, production chunks/lexical/embedding/active ready generation publication, idempotent `created|unchanged`, inconsistency fails without mutation, no auto-prepare in `run`, failure on unprepared/partial/archived/mixed-profile workspace, one READ ONLY REPEATABLE READ transaction across all strategies/questions, observed `corpus_revision`/vector space/stable config/index config/candidate generation validation, exact 40-source coverage and every skip key zero (unknown/nonzero fails), answer-phase `oversized_passage`/`context_budget` fail-closed, foreign/decoy workspace isolation, same snapshot digest across strategies.
3. **Metrics and answer evaluation:** macro Recall@5/MRR worked four-question example (0.5 / 0.722222), multi-ref partial credit, unanswerable exclusion, touching-edge no hit, alternate chunk windows, raw candidate/counts/misses/config/latency fields, nearest-rank p50/p95 and cost 0; deterministic reference model answerable/refusal/empty-selection paths, repair success/failure/max 2 attempts/model exception not repaired, exact attempted/accepted/rejected/fabricated-final counts, overlap, refusal target met, costs/tokens; live blocked reasons `demo_mode`/`live_model_unconfigured`/`live_cost_policy_unavailable` zero calls exit 2 incomplete; loopback live success job/local-stub only, unknown usage `model_cost_unknown`, call/cost/time limits, timeout, no further calls; no `passed` key anywhere.
4. **Privacy, traces, Langfuse, manual review, CLI:** allowlist event/count/id redaction, bounds/unknown event, atomic writes, config/artifact exact top-level keys, dataset basename/SHA only, no raw question/quote/claim/secret in JSON/report/traces/stdout/stderr/loopback payload/headers, Langfuse URL/key/timeout validation, disabled zero network, config-invalid exit 2, OTLP headers/endpoint/envelope/auth, response cap/timeout/redirect/rejection status, local authoritative; manual review export opt-in only synthetic, default `total_claims` vs `reviewed`/`partial`/`reviewed`, invalid run/hash/question/index/verdict/duplicate rejected; CLI exit codes 0/2/1 and static errors/no traceback, bounds `--limit 5..10`/`--context-top-k 1..5`/UUID4, invalid dataset/config, apply manual invalid.
5. **Consistency of reporting and synthetic/live honesty:** reported evaluation numbers and artifact claims must match actual execution and code paths; synthetic/demo results are never represented as live-model validation; live gate, costs and budgets fail closed; no `passed` key or pre-run pass claims; dataset/held-out handling has no leakage or misleading metric denominator.
6. **Evidence, docs, learning:** full test suite and quality gates, local acceptance 21/21, isolated container acceptance 14/14, secret scan clean incl. fake Langfuse sentinel, README/REVIEW/decisions/progress accurate, Russian learning packet complete and `pending`.

### Verification Commands (S08)

```powershell
uv run ruff check .
uv run ruff format --check .
uv run mypy
uv run pytest
uv run python scripts/acceptance_local.py --evidence-dir reviews/S08/evidence
uv run python scripts/acceptance_container.py --evidence-dir reviews/S08/evidence
```

Tests use separate local PostgreSQL with pgvector via `SCOUT_TEST_DATABASE_URL`; local verification uses pinned `pgvector/pgvector:1.0.0-pg17` dev container on `127.0.0.1:55432`. Local acceptance creates a temporary `scout_acceptance_<hex>` database and temporary storage, runs S01–S08 checks, and drops only that temporary database/storage. Container acceptance uses isolated Compose project `scout_s08_acceptance_<suffix>` on loopback ports 8101/55536 (or next free) with temporary volumes; cleanup `down -v` only for that project. S08 acceptance scrubs `SCOUT_LIVE_MODEL*`, `SCOUT_LANGFUSE*`, `SCOUT_TRACING`, `LANGFUSE_*`, `OTEL_*` from subprocess/container environments; fake Langfuse secret sentinel is included in the evidence secret scan.

### Known Limits and Out-of-Scope (S08)

- Dataset v1 is synthetic `s01-v1` diagnostic evidence (40 questions), not a labor-market or global product-quality claim; held-out is frozen and future corpus changes require a new dataset revision, not tuning. Recall@5/MRR use deterministic reference spans; semantic paraphrase quality is not judged.
- Demo reference model (`demo-extractive-v1`) is deterministic extractive; it exercises citation/refusal/context validation but is not a neural semantic judge. Manual claim support is opt-in/local/synthetic only and requires a human; no model judge.
- Live evaluation requires explicit `--answer-model live`, `SCOUT_MODE=live`, configured key/base URL/model and complete cost ceiling policy; tests cover loopback stub only (no real external provider calls/charges). Langfuse export is disabled by default and only loopback-tested; real external service/key behavior is an external assumption.
- Evaluation workspace is hidden internal infrastructure; no deletion API (S10); `prepare` refuses inconsistent workspace rather than deleting data. No UI (S09), deployment (S10), new DB migration, new HTTP API route, new dependency, ANN index or real external observability verification.

### Review Output (both modules)

Read-only review. Report findings ordered by severity as `[critical|high|medium|low] file:line — problem — concrete fix`, list remaining risks/missing evidence separately, and close with `Verdict: ship` or `Verdict: fix first` with counts per severity. No style nitpicks.
