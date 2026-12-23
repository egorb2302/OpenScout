# Scout — Review Guide (S07)

Independent reviews use the real Codex CLI (`gpt-6.3-astra`, reasoning medium) through the OpenCode flow script. This file gives the reviewer the module boundary, binding contracts, verification evidence and known limits.

## Module and Scope

- Project: Scout, local-first research workspace over a bounded source corpus.
- Specification: `Scout-Spec-v0.1.md` revision 0.1, SHA-256 `B4D7CDE709A45BDE9EC466CF3B1A62070FAB692F3B3FACBAE866775406C868DD`.
- Module under review: S07 — career matrix. Base `7539354b4b9c5455ba85339d9c97e001c55ca804` (verified S06; 348 tests, local acceptance 19/19, container 12/12).
- Binding design contract: `reviews/S07/plan.md` revision 8. Design review rounds: `reviews/S07/design-review.md` (fix first 0C/2H/6M), `design-recheck-01-review.md` (fix first 0C/2H/4M), `design-recheck-02-review.md` (fix first 0C/2H/3M), `design-recheck-03-review.md` (fix first 0C/1H/2M), `design-recheck-04-review.md` (fix first 0C/1H/2M), `design-recheck-05-review.md` (fix first 0C/1H/1M), `design-recheck-06-review.md` (**ship**, 0 critical/high, 1 medium advisory F26 applied in rev 8). Decisions D-098–D-105 in `docs/decisions.md`.
- S07 adds LangChain LCEL + Pydantic structured vacancy extraction, versioned skill dictionary with protected boundaries, priorities/levels/OR alternatives/conflicts, per-version filters and exact dedup sample counts, dated idempotent career-report snapshots, SQL matrix counts/shares, independent profile lexical search with conservative classification, optimistic manual overrides with immutable snapshots and reconciliation, Markdown export with contact redaction/full escaping, duplicate-preserving source-delete scrub and migrations `0008_s07_career_matrix` + `0009_s07_hardening` + `0010_s07_hardening` + `0011_s07_rep_consistency`.

## Spec Acceptance Checks (S07)

- S07 implementation: structured extraction through real LangChain LCEL (`RunnableLambda` + `PydanticOutputParser` on pinned `langchain-core==1.9.6`) and strict Pydantic schemas; priorities `required/preferred/ambiguous`, `level`, OR `group_id` alternatives, manual overrides and SQL counts are implemented without external model calls, charges or new services/extensions.
- S07 acceptance: control story A/A-copy/B/C yields N=3, Python 2/3, required RAG 1/3, preferred RAG 1/3, TypeScript 1/3; exact copy does not increase N; excluding B yields N=2 and required RAG 0/2 while the old dated report/export remains stable; course is `learning_only` and never confirms commercial RAG; profile `RAG` stays `not_confirmed`; disputed requirement override saves exact evidence link, ticks `expected_version`, rejects stale/global mismatches and survives new reports with the same content; duplicate non-representative deletion keeps shared group evidence; representative promotion refreshes attributes/provenance/pages and transfers overrides to every surviving report target.
- S07 practice: Russian `learning/S07/index.md` includes a manual check where one vacancy mentions Python twice and explains the denominator; learning stays `pending` until Egor.
- S01–S06 invariants remain in force: exact citations/offsets/quotes, abstention, prompt-injection as data, owner/demo isolation, durable fenced question runs, source-delete scrub/loss markers, privacy of logs/evidence, RRF/lexical contracts.

## In-Scope Paths

- Dictionary/matcher: `src/scout/skills.py` (`scout-skills-v1`, protected boundaries, longest non-overlap, canonical IDs/labels).
- Extraction chain: `src/scout/career_extract.py` (strict Pydantic models, LCEL chain, text-first attributes/provenance, operand-scoped OR parser, per-mention review flags, exact evidence verification, limits).
- Career service: `src/scout/career.py` (report creation/idempotency/workspace lock, per-version filter/dedup/limits, SQL matrix counts/shares, independent profile search/classification, report/list/skill detail, override snapshots/PATCH/reconciliation, export escaping/contact redaction/fixed versions/citation index, two-phase scrub/promotion/repagination/override transfer).
- Schema/migration: `src/scout/models.py` (S07 tables/constraints), `alembic/versions/0008_s07_career_matrix.py` (tables, triggers, loss/repagination/promotion guards, no-delete, downgrade refusal), `alembic/versions/0009_s07_hardening.py` (hardened document promotion guard replacing function/trigger, downgrade restores 0008 guard), `alembic/versions/0010_s07_hardening.py` (promotion requires old representative loss and first surviving version by order; downgrade restores 0009 guard), `alembic/versions/0011_s07_rep_consistency.py` (deferred representative/document consistency triggers; downgrade drops them), `src/scout/contacts.py` shared contact redaction/quote trimming, `src/scout/workspaces_service.py` source-delete hook, `src/scout/limits.py` caps.
- API/deps: `src/scout/api/career_routes.py`, `src/scout/api/schemas.py`, `src/scout/api/main.py`, `pyproject.toml`/`uv.lock` (`langchain-core==1.9.6`).
- Tests/acceptance/docs/learning: `tests/s07_support.py`, `test_s07_extraction.py`, `test_s07_reports.py`, `test_s07_api.py`, `test_s07_scrub.py`, `test_s07_matrix.py`, `test_s07_limits.py`, `test_s07_profile.py`, `test_s07_migration.py`, adapted shared support/HEAD/readiness tests; local acceptance 20/20 (`s07_career_matrix`), isolated container acceptance 13/13 (`container_s07_career_matrix` in `scout_s07_acceptance_<suffix>` ports 8101/55536); `reviews/S07/evidence/`; `README.md`, `REVIEW.md`, `docs/decisions.md`, `docs/progress.md`, Russian `learning/S07/index.md` + `review.md`.

## Focus Areas

1. **Design findings closure F1–F26 (plan rev 8):** F1 clause-local explicit action-verb/passive-participle practice evidence with no bare noun confirmation and guards (`Completed a RAG course`, `Built Python services; RAG skills`, `RAG project ideas`, `RAG experience required`, `Created a list of RAG project ideas`, future `I will build...`, failed attempts) while raw profile positives (`automated CSV and SQL reports with Python`, `Python scripts that validate...`, `TaskFlow ... written in TypeScript`) confirm; F2/F10/F15 requirement snapshots immutable vs later PATCH elsewhere, GET exposes `latest_override_version`/`override_outdated`, explicit reconciliation, `expected_global_version` checked under lock with `max+1`; F3 contact redaction on export; F4/F9/F11/F16/F17/F19 duplicate survival, promotion provenance/page repagination/override transfer, unified `(source_created_at, source_id)` ordering, conflicting merge version bump; F5 `level`; F6/F14/F20 operand-scoped expression parsing with trailing prose ignored, scoped OR, direct priority only from non-OR mentions; F7 scan vs result limits; F8 required `Idempotency-Key` replay/conflict; F12 per-mention `review_required`; F13/F3 export full escaping/redaction; F18 shared-verb object list positives; F21/F24 order-independent two-phase override transfer to every surviving target; F22 meta-object guard; F23 per-version filters before dedup rep selection; F25 intention/future/conditional before verbs; F26 failed/unfinished attempts excluded.
2. **Extraction/dictionary:** protected punctuation names, case-sensitive `Go`, longest non-overlap, no Java/JavaScript or LangChain/LangGraph leaks, exact quote/offsets/match bounds inside <=1000 quote, page/heading references, metadata/title fallback provenance, `unspecified` never absent, salary currency no conversion, Pydantic/LangChain parser failure/limits to unrecognized, no comments in production code.
3. **Report sample/SQL:** per-version metadata divergence with identical text; representative earliest matching version `(source_created_at, source_id)`; before/after dedup counts; one requirement row per document+skill one vote despite duplicate mentions; conflict strictest strictness and evidence links; alternative-only not counted direct; `N=0` empty matrix/null shares; scan limits before extraction and result limits after filter fail closed without partial report; SQL `COUNT(*) FILTER` counts/shares.
4. **Profile/export/privacy:** independent lexical search quota 5/pool 20 over `resume/project/course` only; course always learning_only; negative/intention/unclassified visible but non-confirming; classification per mention; protected email/URL spans in sentence bounds; export escapes all untrusted fields via contact redaction -> `html.escape` -> full Markdown punctuation escaping, no raw HTML/images/links, no note/uri/metadata, lost quotes omitted; all logs ids/counts only; no external network/model/key use.
5. **Overrides/scrub/migration:** PATCH shapes/locking/ownership/lost/conflict semantics, snapshot immutability, new report copy of latest global override, content/dictionary change non-application; source delete two-phase across reports, duplicate survival, representative promotion re-extraction and repagination under `scout.allow_evidence_repage`, override merge/tie rules and removal only after transfers, full loss scrub for docs/requirements/evidence/profile/report; triggers reject tamper/restore/direct delete; downgrade refusal with rows and clean drop preserving S06/vector/demo golden digest; HEAD `0011_s07_rep_consistency`.
6. **Evidence/docs/learning:** 20/20 local acceptance, 13/13 container acceptance, 403-test pytest evidence, quality gates, secret scan clean, README/REVIEW/decisions/progress accurate, Russian learning packet theory/data flow/files/reproducible trace/Python-twice denominator exercise/negative scenario/5 interview questions, learning `pending`.

## Verification Commands

```powershell
uv run ruff check .
uv run ruff format --check .
uv run mypy
uv run pytest
uv run python scripts/acceptance_local.py --evidence-dir reviews/S07/evidence
uv run python scripts/acceptance_container.py --evidence-dir reviews/S07/evidence
```

Tests use separate local PostgreSQL with pgvector via `SCOUT_TEST_DATABASE_URL`; local verification uses the pinned `pgvector/pgvector:1.0.0-pg17` dev container on `127.0.0.1:55432`. Container acceptance uses isolated Compose project `scout_s07_acceptance_<suffix>` on loopback ports 8101/55536 (or next free) with temporary volumes; cleanup `down -v` only for that project.

## Known Limits and Out-of-Scope

- Extraction is deterministic rule/dictionary parsing, not a live LLM/NER extractor; dictionary `scout-skills-v1` covers curated skills and aliases; unrecognized documents/requirement lines are reported separately. No live structured-extraction provider seam or charges.
- Profile classification is conservative deterministic cue/clause logic, not semantic entailment; `unclassified`/negative/learning rows remain visible but do not confirm. No unified similarity threshold.
- Report caps (scan 2000 versions/5M chars; result 500 versions/300 docs/2M chars/10k mentions) fail closed; no partial/truncated report.
- Career reports are personal-workspace only; fixed demo workspace remains read-only like S05/S06.
- No requirement extraction from PDF tables/OCR beyond existing S03 parsing; no UI (S09), evaluation harness (S08), workspace deletion/backups (S10); learning status remains `pending` until Egor completes walkthrough/practice.

## Review Output

Read-only review. Report findings ordered by severity as `[critical|high|medium|low] file:line — problem — concrete fix`, list remaining risks/missing evidence separately, and close with `Verdict: ship` or `Verdict: fix first` with counts per severity. No style nitpicks.
