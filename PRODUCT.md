# OpenScout product notes

OpenScout is a local-first research workspace over a bounded set of job-search sources: vacancies, a resume, projects, courses and notes. The product's job is to keep every answer tied to an exact stored source line and version, while letting the user compare vacancy requirements against their own materials.

## What the user does

- Keeps separate personal workspaces (and a clearly labelled read-only demo corpus) with import, versions, exclusion, archive, typed-confirm delete and job status.
- Reads materials in a compact three-pane inbox: source list, readable source detail and an evidence view that maps requirements to exact stored quotes and profile excerpts.
- Asks questions over chosen kinds/sources with exact-offset citations, visible failure reasons and retrieval excerpts when an answer model is unavailable.
- Saves dated career reports with filter and source-version snapshots, a sortable matrix, explicit denominators/small-sample warnings, skill drilldown, conflict-safe manual overrides and dated Markdown export.
- Reviews run history with provider/model, simulated label, coverage, latency, cost/tariff state and citation verification.

## Data and honesty

- Demo documents and the fixed evaluation dataset are synthetic; demo answers are pre-recorded and labelled simulated. No live external model, paid API, Langfuse instance or deployment is required or called by default.
- Personal data stays in the local database/storage under the server owner; the browser keeps no documents, questions or answers in local/session storage. The UI has no authentication beyond the single-owner local MVP.
- Source-derived text is rendered as React text with stored exact quotes/offsets; Markdown export is downloaded as a file and never injected into the DOM.
- Cost `null` is shown as a dash with the applicable reason (`Tariff not configured`, `Provider usage not reported`, `Ended without recorded usage` or `Not dispatched`); a zero reference-model cost is shown as `$0.00` with the simulated marker. Live-model behaviour remains explicitly gated.
- S07 rule-based extraction and profile classification are conservative deterministic logic, not semantic entailment; `semantic_entailment` stays `not_evaluated`.

## S10 acceptance state

- S10 adds permanent personal workspace deletion through the API and Spaces UI (exact title confirmation, full DB purge, opaque original files cleared by the worker cleanup queue), verified `python -m scout.backup` backup/restore/verify CLI, `docs/data-retention.md`, `docs/metrics.md`, `CASE.md`, clean-room `s10_delivery` local/container acceptance and `learning/S10/`.
- Verification state: S10 evidence lives under `reviews/S10/evidence/`; local acceptance 23/23 including `s10_delivery`; container acceptance 16/16 including `container_s10_delivery`; the blind human first-report trial is recorded as pending in `reviews/S10/manual-blind-trial.md`; learning remains `pending` until Egor completes the weak-retrieval trace practice.
- Out of scope for S10: public deployment/multi-user auth, paid live provider calls, automatic backup scheduler, ANN index, OCR/PDF tables and learning signoff.

## S09 acceptance state

- Front world: approved Compact Inbox (`a-inbox-compact.png`): three flush panes 219 | 342 | remaining, 53 px top bar, neutral charcoal surfaces, Inter Variable + JetBrains Mono, compact density, no marketing route or fabricated dashboard.
- Routes: `/` Spaces, `/spaces/:spaceId/materials`, `/research`, `/compare`, `/runs`, `/demo`. The populated Materials view (Vector Grove Labs RAG Engineer on Evidence with expanded RAG) is the first-screen reference.
- Verification state: S09 implementation and local/container acceptance evidence live under `reviews/S09/`; front gate and independent finish review live under `.impeccable/review/`; learning stays `pending` until Egor completes the React-to-SQL walkthrough and stale-response exercise.
- Out of scope for S09: S10 delivery/case, deployment, live paid evaluation, real external integrations, multi-user auth and learning signoff.
