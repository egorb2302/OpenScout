# Scout — Review Guide (S07, S08, S09 and S10)

## 2026-12-27 follow-up

The published baseline `b1509a4` has no completed OpenCode CLI approval. The previous runner stopped at its usage limit. This follow-up uses independent Codex review and recheck of each module against that baseline. It does not create an OpenCode push marker. See [the final review](reviews/S08/final-s07-s08.md) for scope, reproduction cases and verification.

## 2026-12-26 historical review

Independent reviews used the real Codex CLI (`gpt-6.3-astra`, reasoning medium) through the OpenCode flow script. This file gives the reviewer the module boundaries, binding contracts, verification evidence and known limits for both modules in the S07/S08 closeout.

Review ranges for this closeout:

- S07 module review: base `7539354b4b9c5455ba85339d9c97e001c55ca804`, head `f2cbe780b9db2822ab3a8cd0f95c8134da804f3a` (published S07 history; apply fixes as new commits on top of the branch, do not rewrite history).
- S08 module review: base `f2cbe780b9db2822ab3a8cd0f95c8134da804f3a`, head `b7ad592a1eec2b71132ac93145ead31eee78509e`.
- Final integrated review: base `f2cbe780b9db2822ab3a8cd0f95c8134da804f3a`, head `origin/main` candidate (all S08 code plus S07/S08 closeout fixes and documentation).

Closeout review log (2026-12-26):

- S07 comprehensive Codex review of `f2cbe78` (base `7539354`): `.local/opencode/codex-report-f2cbe780b9db.md`, verdict fix first (0 critical / 1 high / 5 medium): F1 private meeting URLs outside the domain list leaked to export; F2 `An` article matched inside `Android` and truncated the role; F3 `not strictly required` not treated as a local override; F4 line-level local override canceled unrelated segment priority in `Python required; RAG optional`; F5 nominal `Design of RAG systems` confirmed practice; F6 override-shape CHECK allowed NULL `applied_override_version`/`effective_priority` under UNKNOWN semantics. Fixes plus regression tests are in `1fbf080`, migration `0012_s07_override_shape`.
- S08 comprehensive Codex review of `b7ad592` (base `f2cbe78`): `.local/opencode/codex-report-b7ad592a1eec.md`, verdict ship (0 critical / 0 high / 5 medium / 2 low): F1 acceptance env did not override a Langfuse-enabled dotenv; F2 `langfuse-project-id` sent the public key instead of the Langfuse project id; F3 `--manual-review-out` could overwrite run artifacts; F4 unanswerable term isolation ignored the 32-term truncation; F5 per-question cost rounding before summing lost sub-micro totals; F6 non-string manual verdict raised `TypeError`; F7 fixed temporary filename broke concurrent atomic writes. Fixes plus regression tests are in `1abc04d`.
- S07 fix-range rechecks (Codex `gpt-6.3-astra` medium, each run through `codex-review.mjs`): `1fbf080`→`8dc1727`→`7299c60`→`a6a359d`→`df0de94`→`31ac787`→`b79d4c5`→`b1a787e`→`ae969e1`→`1b25a7e`→`2da1439`→`b7fb1a6`→`1858069`→`969a8dc` progressively hardened URL/contact/phone redaction, tech slash chains, Android role parsing, local priority segments, nominal action guards, and migration `0012_s07_override_shape`. Final module recheck of `969a8dc` returned **ship** (0 critical / 0 high / 0 medium / 1 low, test assertion strengthened in `9400890`).
- S08 fix-range rechecks: `1abc04d` fixed the seven findings above; `960a69a` fixed docs, ASCII project id validation, artifact/ancestor path conflicts, and offline Langfuse timeout env; `4f503c7` fixed the remaining ancestor-path hole. Final module recheck of `4f503c7` returned **ship** (0 critical / 0 high / 0 medium / 0 low).
- Integrated closeout rechecks: `8cb3886` found schemeless IP/fragment links, `Node.js/Express.js`/`ASP.NET/Core` tech chains, non-numeric Langfuse URL ports and `apply-manual-review` overwriting run/review files — fixed in `f35da68` / `9be75b9`; `d557d80` found IDN/IPv6 schemeless links, tech-list separators, lost live budget on late answer error and unbounded slow Langfuse streams — fixed in `cfbda9f` / `71b0c10`; `721b904` found Unicode IDN schemeless links leaking, `met|not_met` reported on incomplete runs, Langfuse 2xx `partialSuccess.rejectedSpans` ignored, and reused run IDs allowing stale manual verdicts — fixed in `4931b16` with regression tests (claim hashes, `incomplete` refusal target, `langfuse_partial_rejection`, Unicode IDN redaction); `6f201ea` found trailing-dot/combining-mark IDN links and malformed Langfuse 2xx bodies/fields — fixed in `b1586ef` with regression tests (`meet.example.org.` and Devanagari and 2xx `[]`/invalid `partialSuccess` shapes); `c4e0d64` found quoted/bold-wrapped private links, `RecursionError` on deeply nested Langfuse 2xx JSON, and `--manual-review-out` colliding with `--dataset` — fixed in `3b168e0` with export/runner/CLI regression tests and pre-run output-path collision validation. `a7d003a` found `Link=`/dash-prefixed IDN links leaking, non-finite live budget/tariff env accepted (`1e999`), and manual review import trusting stored hashes without recomputing from claim content — fixed in `230c9de` with host-suffix trimming, `allow_inf_nan=False`, canonical hash recomputation from claimed text/status/citations, and regression tests. `d98dcf9` found `_`/`__`-prefixed links leaking, quadratic domain-suffix scanning on long strings, and `splitlines()` breaking JSONL records at U+2028/U+2029 — fixed in `b518e15` with underscore-boundary-aware regex plus one-pass label validation, LF-only JSONL splitting, long-string timing and separator-import regression tests. Final integrated review runs on the exact pushed HEAD.

### Closeout verification (2026-12-26)

- Full suite on `b1586ef`: **470 passed** in 403.12 s (`reviews/S07/evidence/pytest.txt`, `reviews/S08/evidence/pytest.txt`); `ruff check .`, `ruff format --check .` (319 files), `mypy` (62 source files) exit 0. Final micro-fixes `b518e15` (underscore-prefixed links, linear contact scanning, LF-only manual JSONL split) were verified by targeted tests (62 passed) plus gates; full re-acceptance was not rerun per Egor's instruction.
- Local acceptance: **21/21** checks with `s08_evaluation` and `s07_career_matrix` in `reviews/S07/evidence/` and `reviews/S08/evidence/`; secret scans clean (`secrets_checked=2`, no leaks).
- Container acceptance: **14/14** checks in isolated `scout_s08_acceptance_<suffix>` project with `container_s08_evaluation` and `container_s07_career_matrix`; generated-password secret check clean (`reviews/S07/evidence/container-acceptance.json`, `reviews/S08/evidence/container-acceptance.json`).
- S08 evaluation evidence (local): dataset 40/25/15/10/10, snapshot `sha256:d80581666b0553e51b7f84ad1e838db7ca2ac92dd7fbd19cc75d67f21901a77a`, vector R@5 0.9/MRR 0.947778, lexical 0.95/0.902778, hybrid 0.933333/0.941667, refusals 10/10 met, 77/77 citations valid, fabricated-final 0, live model `not_run`/`live_model_not_requested` with no `passed` key, 162 redacted trace events, Langfuse disabled. Container snapshot `sha256:df4b2c5472ddfffcbff87b6586092d13ba431cbc5b7eb788f13f9d74cd7bff3f` (vector 0.9/0.947778, lexical 0.933333/0.927778 and hybrid 0.933333/0.941667 due chunk UUID tie order).
- S07/S08 engineering marked verified; learning stays `pending` until Egor completes walkthroughs/practice. Final integrated Codex review is run on the exact candidate HEAD and recorded in `.local/opencode/review-<sha12>.md` by the review script.

## S10 — Delivery and case

### Module and Scope (S10)

- Project: Scout, local-first research workspace over a bounded source corpus.
- Specification: `Scout-Spec-v0.1.md` revision 0.1 (S10 lines 168–174; delivery/retention lines 214–221, 243–249).
- Module under review: S10 — delivery and case. Base `90457bd` on `main` (published S09); candidate is the local S10 commits on top of that base.
- Binding design contract: `reviews/S10/plan.md` D-142–D-145.
- S10 adds: `DELETE /api/v1/spaces/{space_id}` with `WorkspaceDeleteOut`, owner/demo/foreign/repeat guards, one-transaction purge of sources/versions/contents/jobs/chunks/embeddings/cache/question history/career reports/overrides and crash-safe `storage_cleanup` queueing; Spaces UI delete dialog with exact title confirmation and cancel/error/retry states; `python -m scout.backup` `backup`/`restore`/`verify` CLI with `scout-backup-v1` manifest (hash/count metadata only, no secrets/content/absolute paths), safe zip extraction and empty-target checks; `docs/data-retention.md`, `docs/metrics.md`, `CASE.md`; fresh-DB clean-room first-report/delete/backup acceptance `s10_delivery` and container `container_s10_delivery`; Russian `learning/S10/`.
- No migration, no new runtime service or dependency, no live/paid calls, no public deployment and no learning signoff.
- Review history: real Codex CLI stage review on `5450797` (`fix-first`, 3 high + 4 medium) -> fix `059c1e3` (`fix-first`, 1 high + 2 medium) -> boundary `58f32b3` (`fix-first`, 1 high) -> fresh stage cycle `f99d6b5` (`fix-first`, 2 high + 4 medium) -> fix boundary `2a9be12` **ship** (0 critical/high, 3 non-blocking medium). All high findings closed; the remaining medium items are recorded as deferred in the project card: child pg tools still inherit `SCOUT_TEST_DATABASE_URL`, SQL `LIKE` wildcard could admit custom `pgxtemp`/`pgxtoast` schemas, and publish `os.replace` can overwrite a same-named foreign file appearing during backup. Prior medium `GEN.unfamiliar-user-acceptance` remains the manual blind trial.

### Spec Acceptance Checks (S10)

- `reviews/S10/plan.md` binds S10 to workspace deletion, verified backup/restore, clean-start first-report acceptance, demo/secret/history/report consistency, metrics, docs/limits and the weak-retrieval trace practice.
- Implementation evidence: `tests/test_s10_workspace_delete.py` (all table cleanup, cleanup worker, isolation/demo/repeat negatives, tombstoned source), `tests/test_s10_backup.py` (snapshot-consistent backup, referenced-original metadata/missing/tamper checks, strict `original_key` pattern, URL credential/secret query rejection, env URL CLI inputs, private `0700`/`0600` staging and foreign-file-preserving cleanup, offline verify, restore into fresh DB/storage, custom-schema non-empty refusal, corruption/path rejection), `web/tests/e2e/s10.spec.ts` (typed confirm/cancel/delete, multiline/CRLF titles, pending DELETE blocks Escape/close and stale responses).
- Acceptance: local `scripts/acceptance_local.py --evidence-dir reviews/S10/evidence` starts a fresh migrated database/storage and runs `s10_delivery`: first report without help (Suggestions → sources → Research citation → Compare export → Runs), backup/verify/restore to fresh target, backup manifest copy, deletion via UI, worker cleanup and zero remaining rows/files, secret scan; isolated `scripts/acceptance_container.py` runs `container_s10_delivery` in the real image.
- Metrics/case: `reviews/S10/evidence/delivery-metrics.json`, `docs/metrics.md`, `CASE.md`; `docs/data-retention.md` is the table/owner/retention/deletion/backup matrix.
- Practice: S10 weak retrieval (`q-036`), trace inspection and architecture defense remain pending for Egor; `learning/S10/` is Russian and status stays `pending`.

### Verification Commands (S10)

```powershell
uv run ruff check .
uv run ruff format --check .
uv run mypy
uv run pytest
npm --prefix web test
npm --prefix web run build
npm --prefix web run test:e2e
uv run python scripts/acceptance_local.py --evidence-dir reviews/S10/evidence
uv run python scripts/acceptance_container.py --evidence-dir reviews/S10/evidence
uv run python -m scout.backup verify --input <backup-directory>
```

S10 evidence lives under `reviews/S10/evidence/` (`s10-delivery.json`, `delivery-metrics.json`, `backup-manifest.json`, `delivery-ui/` screenshots, `pytest.xml` 529 tests/0 failures/389.50 s, `pytest.txt`, `playwright-report.json` 6/6, `summary.json` 23/23, `container-acceptance.json` 16/16, `front-gate/`, `captures/`, plus full S08/S09 acceptance artifacts for the fresh DB run). Final quality: `ruff check .`, `ruff format --check .`, `mypy`, web unit 23/23 and production build pass; backup URLs are passed through environment variables and verified secret-free in argv (`s10-delivery.json` `backup_argv_clean=true`). Front UI change reuses the approved Compact Inbox direction and the existing front gates; capture/post verdicts are refreshed for the Spaces delete dialog.

### Known Limits and Out-of-Scope (S10)

- Single local owner model with no public authentication; public deployment, multi-user auth and external integrations are out of scope.
- Backups are local operator-managed scripts with no scheduler/retention daemon; a backup made before deletion still contains personal data until the operator rotates it. Restore needs PostgreSQL client tools (`pg_dump`/`pg_restore`) at least at the server major version and fresh empty targets.
- Live provider/Langfuse remain loopback-tested only; no real paid calls or external telemetry were verified. Evaluation remains synthetic diagnostic evidence; `semantic_entailment` stays `not_evaluated`.
- Automated clean-room first-report/delete/backup path passes; independent unfamiliar-human dry run (`reviews/S10/manual-blind-trial.md`) and S10 weak-retrieval/trace practice remain manual items; learning status stays `pending`.

## S09 — Interface and personal trial

### Module and Scope (S09)

- Project: Scout, local-first research workspace over a bounded source corpus.
- Specification: `Scout-Spec-v0.1.md` revision 0.1, SHA-256 `B4D7CDE709A45BDE9EC466CF3B1A62070FAB692F3B3FACBAE866775406C868DD` (S09 lines 160–166 and interface/front rules).
- Module under review: S09 — interface and personal trial. Base `7909e69` on `main`; the candidate under review is the local S09 commit on top of that base (kept local, not pushed).
- Binding design contract: `reviews/S09/plan.md` D-135–D-141; approved Compact Inbox comp `.impeccable/mocks/s09-v3/decision/a-inbox-compact.png`; direction contract and plan under `.impeccable/`.
- S09 adds: React 19 + strict TypeScript + Vite 8 + React Router 8 application under `web/` (plain CSS tokens, self-hosted Inter Variable and JetBrains Mono Variable, no state library or browser persistence of private content); same-origin FastAPI serving of `web/dist` via `SCOUT_WEB_DIST_DIR` (immutable `/assets`, `no-store` index, JSON 404/405 preserved for unknown API and unsupported methods, path traversal rejected; Docker Node 24 build stage); read-only paginated `GET /api/v1/spaces/{space_id}/runs` with owner/workspace scope, repeatable-read snapshot, strict item allowlist and batched verification counts; full screens Spaces, Materials, Research, Compare, Runs and read-only labelled Demo; three synthetic starter sources sent through normal async import; paste/TXT/MD/PDF import with job status/retry, OCR-needed and invalid-PDF handling, versions/exclude/archive/typed-confirm delete tombstone; filtered research with parallel `/search` excerpts, unavailable-model fallback, retry and exact-offset source panel; dated reports, sortable matrix with denominators/small-sample warning, skill detail, conflict-safe optimistic overrides, alternative/conflict panels and dated Markdown export; paginated run history/detail with simulated label, latency, coverage, calls, cost/tariff state and verification; Playwright e2e with real temp database and worker loop plus manual ten-vacancy fixture; local acceptance 21→22 (`s09_ui_trial`) and container acceptance 14→15 (`container_s09_ui_trial`). No S09 migration, no live/paid model call, no deploy.
- Review history: front pre gate PASS via real Codex CLI (`codex-review.mjs --target front-pre`); independent `impeccable-finish-reviewer` round-one findings fixed; front gate recaptured; independent finish verdict pass and real Codex post gate recorded in `.impeccable/review/`.

### Spec Acceptance Checks (S09)

- Implementation path: Spaces → empty Materials with exactly three training source suggestions → import/retry/ready → filtered Research question → exact citation highlight in source panel → saved Compare report → manual override with stale-version conflict handling → dated Markdown export → Runs history/detail; error/retry, unavailable-model fallback with retrieved excerpts, mobile/burger, reduced motion, console clean and browser storage empty are covered by `web/tests/e2e/s09.spec.ts` and `scripts/s09_ui_trial.mjs`.
- Acceptance: manual ten-vacancy synthetic fixture with independent tally in `reviews/S09/evidence/manual-10-vacancies.md` and machine expectations in `manual-10-vacancies.expected.json`; Playwright asserts visible matrix counts/shares, absence of small-sample warning at N=10, Python conflict, Java/Kotlin alternative group, RAG `not_confirmed` with two course-only rows and Markdown export rows; also validates exact stored citation quote/version/page on the main path.
- Practice: React-to-SQL walkthrough and stale-response exercise remain pending for Egor; `learning/S09/index.md` and `review.md` are in Russian; learning status stays `pending`.

### Verification Commands (S09)

```powershell
uv run ruff check .
uv run ruff format --check .
uv run mypy
uv run pytest
npm --prefix web ci
npm --prefix web run build
npm --prefix web test
npm --prefix web run test:e2e
uv run python scripts/acceptance_local.py --evidence-dir reviews/S09/evidence
uv run python scripts/acceptance_container.py --evidence-dir reviews/S09/evidence
```

S09 evidence lives under `reviews/S09/evidence/` (gate manifest/rules copies, selected captures, hero reproduction and comparison sheets, Playwright report/screenshots, manual ten-vacancy fixture/table/expectations, pytest and quality-gate outputs, local/container acceptance summaries, secret scan). Front gate matrix and production captures are under `.impeccable/review/` (ignored by git).

### Known Limits and Out-of-Scope (S09)

- Single local owner model with no public authentication; loopback-bound server and owner id from server configuration. Deployment, backups, S10 case and external integrations are out of scope.
- Demo mode uses synthetic data and pre-recorded answers; no live model, paid call, external telemetry or deploy is used in tests/acceptance. Personal multi-workspace isolation is enforced server-side.
- S07 extraction/profile classification are conservative deterministic logic; `semantic_entailment` remains `not_evaluated`. Cost `null` is shown as a dash with the applicable reason (`Tariff not configured`, `Provider usage not reported`, `Ended without recorded usage` or `Not dispatched`); zero simulated reference cost is `$0.00` with simulated marker; positive costs below `$0.0001` render as `<$0.0001`.
- Learning status stays `pending` until Egor completes the React-to-SQL walkthrough and stale-response exercise.

## S07 — Career Matrix

### Module and Scope (S07)

- Project: Scout, local-first research workspace over a bounded source corpus.
- Specification: `Scout-Spec-v0.1.md` revision 0.1, SHA-256 `B4D7CDE709A45BDE9EC466CF3B1A62070FAB692F3B3FACBAE866775406C868DD`.
- Module under review: S07 — career matrix. Base `7539354b4b9c5455ba85339d9c97e001c55ca804` (verified S06; 348 tests, local acceptance 19/19, container 12/12).
- Binding design contract: `reviews/S07/plan.md` revision 8. Design review rounds: `reviews/S07/design-review.md` (fix first 0C/2H/6M), `design-recheck-01-review.md` (fix first 0C/2H/4M), `design-recheck-02-review.md` (fix first 0C/2H/3M), `design-recheck-03-review.md` (fix first 0C/1H/2M), `design-recheck-04-review.md` (fix first 0C/1H/2M), `design-recheck-05-review.md` (fix first 0C/1H/1M), `design-recheck-06-review.md` (**ship**, 0 critical/high, 1 medium advisory F26 applied in rev 8). Decisions D-098–D-105 in `docs/decisions.md`.
- S07 adds LangChain LCEL + Pydantic structured vacancy extraction, versioned skill dictionary with protected boundaries, priorities/levels/OR alternatives/conflicts, per-version filters and exact dedup sample counts, dated idempotent career-report snapshots, SQL matrix counts/shares, independent profile lexical search with conservative classification, optimistic manual overrides with immutable snapshots and reconciliation, Markdown export with full escaping/contact redaction, duplicate-preserving source-delete scrub and migrations `0008_s07_career_matrix` + `0009_s07_hardening` + `0010_s07_hardening` + `0011_s07_rep_consistency` + `0012_s07_override_shape`.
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
- Schema/migration: `src/scout/models.py` (S07 tables/constraints), `alembic/versions/0008_s07_career_matrix.py` (tables, triggers, loss/repagination/promotion guards, no-delete, downgrade refusal), `alembic/versions/0009_s07_hardening.py` (hardened document promotion guard replacing function/trigger, downgrade restores 0008 guard), `alembic/versions/0010_s07_hardening.py` (promotion requires old representative loss and first surviving version by order; downgrade restores 0009 guard), `alembic/versions/0011_s07_rep_consistency.py` (deferred representative/document consistency triggers; downgrade drops them), `alembic/versions/0012_s07_override_shape.py` (non-null override snapshot CHECK + legacy repair; downgrade restores prior CHECK), `src/scout/contacts.py` shared URL/contact/phone redaction/quote trimming, `src/scout/workspaces_service.py` source-delete hook, `src/scout/limits.py` caps.
- API/deps: `src/scout/api/career_routes.py`, `src/scout/api/schemas.py`, `src/scout/api/main.py`, `pyproject.toml`/`uv.lock` (`langchain-core==1.9.6`).
- Tests/acceptance/docs/learning: `tests/s07_support.py`, `test_s07_extraction.py`, `test_s07_reports.py`, `test_s07_api.py`, `test_s07_scrub.py`, `test_s07_matrix.py`, `test_s07_limits.py`, `test_s07_profile.py`, `test_s07_migration.py`, adapted shared support/HEAD/readiness tests; local acceptance 20/20 (`s07_career_matrix`), isolated container acceptance 13/13 (`container_s07_career_matrix` in `scout_s07_acceptance_<suffix>` ports 8101/55536); `reviews/S07/evidence/`; `README.md`, `REVIEW.md`, `docs/decisions.md`, `docs/progress.md`, Russian `learning/S07/index.md` + `review.md`.

### Focus Areas (S07)

1. **Design findings closure F1–F26 (plan rev 8):** F1 clause-local explicit action-verb/passive-participle practice evidence with no bare noun confirmation and guards (`Completed a RAG course`, `Built Python services; RAG skills`, `RAG project ideas`, `RAG experience required`, `Created a list of RAG project ideas`, future `I will build...`, failed attempts) while raw profile positives (`automated CSV and SQL reports with Python`, `Python scripts that validate...`, `TaskFlow ... written in TypeScript`) confirm; F2/F10/F15 requirement snapshots immutable vs later PATCH elsewhere, GET exposes `latest_override_version`/`override_outdated`, explicit reconciliation, `expected_global_version` checked under lock with `max+1`; F3 contact redaction on export; F4/F9/F11/F16/F17/F19 duplicate survival, promotion provenance/page repagination/override transfer, unified `(source_created_at, source_id)` ordering, conflicting merge version bump; F5 `level`; F6/F14/F20 operand-scoped expression parsing with trailing prose ignored, scoped OR, direct priority only from non-OR mentions; F7 scan vs result limits; F8 required `Idempotency-Key` replay/conflict; F12 per-mention `review_required`; F13/F3 export full escaping/redaction; F18 shared-verb object list positives; F21/F24 order-independent two-phase override transfer to every surviving target; F22 meta-object guard; F23 per-version filters before dedup rep selection; F25 intention/future/conditional before verbs; F26 failed/unfinished attempts excluded.
2. **Extraction/dictionary:** protected punctuation names, case-sensitive `Go`, longest non-overlap, no Java/JavaScript or LangChain/LangGraph leaks, exact quote/offsets/match bounds inside <=1000 quote, page/heading references, metadata/title fallback provenance, `unspecified` never absent, salary currency no conversion, Pydantic/LangChain parser failure/limits to unrecognized, no comments in production code.
3. **Report sample/SQL:** per-version metadata divergence with identical text; representative earliest matching version `(source_created_at, source_id)`; before/after dedup counts; one requirement row per document+skill one vote despite duplicate mentions; conflict strictest strictness and evidence links; alternative-only not counted direct; `N=0` empty matrix/null shares; scan limits before extraction and result limits after filter fail closed without partial report; SQL `COUNT(*) FILTER` counts/shares.
4. **Profile/export/privacy:** independent lexical search quota 5/pool 20 over `resume/project/course` only; course always learning_only; negative/intention/unclassified visible but non-confirming; classification per mention; protected email/URL spans in sentence bounds; export escapes all untrusted fields via contact redaction -> `html.escape` -> full Markdown punctuation escaping, no raw HTML/images/links, no note/uri/metadata, lost quotes omitted; all logs ids/counts only; no external network/model/key use.
5. **Overrides/scrub/migration:** PATCH shapes/locking/ownership/lost/conflict semantics, snapshot immutability, new report copy of latest global override, content/dictionary change non-application; source delete two-phase across reports, duplicate survival, representative promotion re-extraction and repagination under `scout.allow_evidence_repage`, override merge/tie rules and removal only after transfers, full loss scrub for docs/requirements/evidence/profile/report; triggers reject tamper/restore/direct delete; downgrade refusal with rows and clean drop preserving S06/vector/demo golden digest; HEAD `0012_s07_override_shape`.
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
- Manual review: default artifacts only redacted `claims_count` + `claim_hashes`; opt-in `--manual-review-out` local synthetic-only JSONL with `claim_sha256`; `apply-manual-review` validates run/dataset hash/question/claim index/`claim_sha256`/duplicates/verdicts and writes marked copy with `status=not_reviewed|partial|reviewed`; no model judge.
- S08 practice: Russian `learning/S08/index.md` + `review.md` include Recall@5/MRR theory, data flow/files, reproducible offline run and evidence trace, four-question manual exercise and disagreement explanation, negative no-live-key scenario, privacy/Langfuse design, trade-offs, five interview questions; learning stays `pending` until Egor.
- S01–S07 invariants remain in force: exact citations/offsets/quotes, abstention, prompt-injection-as-data, owner/demo isolation, durable fenced runs with budgets/cost fail-closed, content-free logs, source-delete scrub/loss markers, no schema/API drift in S08. S08 adds no migration/API/dependency.

### In-Scope Paths (S08)

- Dataset: `src/scout/evaluation/data/eval_dataset.v1.json`.
- Evaluation package: `src/scout/evaluation/{dataset,ids,workspace,runner,metrics,traces,langfuse,manual,cli,errors,__main__,__init__}.py`.
- Settings/limits: `src/scout/config.py` (Langfuse settings/validation, ASCII `SCOUT_LANGFUSE_PROJECT_ID`, `SecretStr` `SCOUT_LANGFUSE_SECRET_KEY`, `langfuse_configured`), `src/scout/limits.py` (S08 limits), `.env.example`, `compose.yaml` env passthrough.
- Tests/support: `tests/s08_support.py`, `tests/test_s08_dataset.py`, `test_s08_metrics.py`, `test_s08_workspace.py`, `test_s08_runner.py`, `test_s08_answers.py`, `test_s08_traces.py`, `test_s08_langfuse.py`, `test_s08_cli.py`.
- Acceptance: `scripts/acceptance_local.py` (`_run_s08_acceptance`, env scrub incl. `SCOUT_LANGFUSE*`/tracing/live, `s08_evaluation`, sentinel scan) and `scripts/acceptance_container.py` (`container_s08_evaluation` in isolated project `scout_s08_acceptance_<suffix>`).
- Evidence/docs/learning: `reviews/S08/evidence/` (`evaluation-run.json`, `evaluation-report.md`, `traces.jsonl`, `s08-evaluation.json`, `summary.json`, `pytest.txt/xml`, `quality-gates.txt`, `container-acceptance.json`), `README.md`, `REVIEW.md`, `docs/decisions.md`, `docs/progress.md`, Russian `learning/S08/index.md`, `learning/S08/review.md`.

### Focus Areas (S08)

1. **Dataset and held-out integrity:** strict extra-forbid schema, exact v1 counts (40/25/15/10/10, 30 answerable, 20 single-source, 10 multi-source, 6/4 split allocations), latest/current revision spans with exact code-point quotes/offsets and hashes, no old note revision, unique ids/questions, no fixture-question duplication, unanswerable zero primary-token overlap with unbounded `analyze_text(...).expanded` vocabulary + `reference_draft` abstention, missing/invalid/bad-digest/oversized mutations rejected with static `evaluation_dataset_invalid` and no artifact, held-out frozen.
2. **Workspace preparation and snapshot proof:** deterministic hidden workspace IDs/owner/template, `/spaces` invisibility, demo/user untouched, contents deduped by `content_hash`, production chunks/lexical/embedding/active ready generation publication, idempotent `created|unchanged`, inconsistency fails without mutation, no auto-prepare in `run`, failure on unprepared/partial/archived/mixed-profile workspace, one READ ONLY REPEATABLE READ transaction across all strategies/questions, observed `corpus_revision`/vector space/stable config/index config/candidate generation validation, exact 40-source coverage and every skip key zero (unknown/nonzero fails), answer-phase `oversized_passage`/`context_budget` fail-closed, foreign/decoy workspace isolation, same snapshot digest across strategies.
3. **Metrics and answer evaluation:** macro Recall@5/MRR worked four-question example (0.5 / 0.722222), multi-ref partial credit, unanswerable exclusion, touching-edge no hit, alternate chunk windows, raw candidate/counts/misses/config/latency fields, nearest-rank p50/p95 and cost 0; deterministic reference model answerable/refusal/empty-selection paths, repair success/failure/max 2 attempts/model exception not repaired, exact attempted/accepted/rejected/fabricated-final counts, overlap, refusal target met, costs/tokens; live blocked reasons `demo_mode`/`live_model_unconfigured`/`live_cost_policy_unavailable` zero calls exit 2 incomplete; loopback live success job/local-stub only, unknown usage `model_cost_unknown`, call/cost/time limits, timeout, no further calls; no `passed` key anywhere.
4. **Privacy, traces, Langfuse, manual review, CLI:** allowlist event/count/id redaction, bounds/unknown event, atomic writes, config/artifact exact top-level keys, dataset basename/SHA only, no raw question/quote/claim/secret in JSON/report/traces/stdout/stderr/loopback payload/headers, Langfuse URL/key/timeout validation (including whole-response timeout), disabled zero network, config-invalid exit 2, OTLP headers/endpoint/envelope/auth, response cap/partial rejection/invalid response/redirect/rejection status, local authoritative; manual review export opt-in only synthetic, default `total_claims` vs `reviewed`/`partial`/`reviewed`, invalid run/hash/question/index/claim hash/verdict/duplicate rejected; CLI exit codes 0/2/1 and static errors/no traceback, bounds `--limit 5..10`/`--context-top-k 1..5`/UUID4, invalid dataset/config, apply manual invalid.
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
