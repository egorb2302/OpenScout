# Review request for Codex - S07 design contract

Project / module / specification revision: Scout / S07 (Career matrix) / specification 0.1 (`Scout-Spec-v0.1.md`, SHA-256 `B4D7CDE709A45BDE9EC466CF3B1A62070FAB692F3B3FACBAE866775406C868DD`).

Review type: design contract (adversarial review before implementation).

Goal and user-visible behavior:
Scout is a personal research workspace over a bounded source corpus. S01-S06 are implemented, reviewed and pushed on `main` at `7539354b4b9c5455ba85339d9c97e001c55ca804` (348 tests, local acceptance 19/19, isolated container acceptance 12/12). S07 must add structured vacancy extraction through LangChain and Pydantic, required/preferred/ambiguous priorities, OR-alternative groups, manual overrides linked to material versions, versioned skill dictionary, dated career-report snapshots with filters/dedup/statistics and SQL aggregates, independent profile evidence matching that never treats a course as commercial practice, and Markdown export. Acceptance must match the A/A-copy/B/C control story (N=3, Python 2/3, required RAG 1/3, preferred RAG 1/3; after excluding B required RAG 0/2 while the old dated report remains), keep course learning separate from commercial practice, and save an evidence link to a disputed field. Practice for Egor: a check where one vacancy mentions Python twice and explain the denominator.

Repository, branch, base..head, uncommitted changes:
- Repository `D:\projwcts\OpenScout`, branch `main`, base `7539354b4b9c5455ba85339d9c97e001c55ca804`. Current S07 work is design-only: `reviews/S07/plan.md` revision 1 and this request; no S07 code, migration or tests yet.
- Specification copy SHA-256 `B4D7CDE709A45BDE9EC466CF3B1A62070FAB692F3B3FACBAE866775406C868DD`.

In-scope planned paths and interfaces (full detail in `reviews/S07/plan.md`):
- New `src/scout/skills.py` for versioned dictionary `scout-skills-v1`, canonical skills/aliases, protected boundaries and match spans.
- New `src/scout/career_extract.py` for strict Pydantic models and LangChain LCEL chain (`RunnableLambda` + `PydanticOutputParser` from pinned `langchain-core==1.9.6`), deterministic attribute/requirement parsing, exact evidence verification, limits.
- New `src/scout/career.py` for report creation, workspace `FOR SHARE` snapshot, dedup/sample counts, SQL matrix aggregates, independent profile lexical search via S06 `search_corpus` and classification, overrides with `expected_version`, Markdown export, and source-delete scrub.
- New migration `alembic/versions/0008_s07_career_matrix.py` and models/tables/triggers/constraints, downgrade guards; hook in `src/scout/workspaces_service.py` source purge; routes/schemas in `src/scout/api/career_routes.py`, `schemas.py`, `main.py`.
- Dependency `langchain-core==1.9.6` pinned in `pyproject.toml`/`uv.lock`; no provider integration, no new service/extension.
- Tests `tests/s07_support.py`, `test_s07_extraction.py`, `test_s07_reports.py`, `test_s07_api.py`, `test_s07_migration.py`, `test_s07_scrub.py`; local acceptance 19->20 (`s07_career_matrix`), container 12->13 (`container_s07_career_matrix`, isolated project `scout_s07_acceptance_<suffix>`, ports 8101/55536); evidence `reviews/S07/evidence/`; README/REVIEW/decisions/progress; Russian `learning/S07/index.md` + `review.md`, learning pending.

Questions for this design review (see `reviews/S07/plan.md` sections 2-8):
1. Is the deterministic LangChain LCEL + `PydanticOutputParser` chain acceptable for the required LangChain + Pydantic structured extraction without live providers/costs? Are schema bounds and parser-failure-to-unrecognized semantics sound?
2. Are priority strictness (`required > preferred > ambiguous`), alternative-only exclusion, conflict records, repeated-mention one-vote rule and exact span/evidence rules correct?
3. Are direction/language/work_mode/date filter semantics, `unspecified` handling, dedup representative choice, before/after dedup sample counts, N definition and report limits honest and complete?
4. Is independent profile lexical search per skill with quota 5/pool 20 sufficient for "two independent searches with own quotas"? Are course/negative/learning_only classification and `not_confirmed` semantics safe from false confirmation?
5. Is override key `(workspace, source, content_hash, skill, dictionary_rev)` with recorded `source_version_id` provenance and optimistic versioning right for "linked to material version and survives rerun with same content"?
6. Are schema/triggers/migration/source-delete scrub/loss rules, locking/order, parameter limits, access checks, export content and privacy of logs/evidence sufficient? Name concrete blockers and fixes before implementation.

Constraints:
- Specification 0.1; synthetic data only; offline defaults; no external model/provider calls or paid charges; no external recipients; no deploy; no new services/extensions; no comments in production code; English technical docs, Russian learning packet; learning status pending until Egor; OpenCode flow active; real Codex CLI reviewer read-only.

Commands run/outcomes so far:
- Read S07 spec lines and S01-S06 plan/decisions/progress/README/REVIEW/tests/acceptance; inspected models, migration 0007, search/rag/lexical/workspaces_service, API schemas/routes and support; verified `langchain-core==1.9.6` PyPI metadata and Context7 docs for `PydanticOutputParser`/LCEL; base `7539354` clean; no S07 code/tests.

Model profile, dataset version, costs, untested paths:
- Demo synthetic corpus `s01-v1` plus synthetic S07 fixtures; no live model/provider calls; S07 implementation untested until build; no paid services.

Read-only review. Do not edit, deploy or contact external recipients. Return findings ordered by severity as `[critical|high|medium|low] file:line - problem - concrete fix`, list remaining risks/missing evidence separately, and end with `Verdict: ship` or `Verdict: fix first` with counts per severity per `D:/Vibecoding/opencode/review.md` format. Challenge this design before implementation; name blockers vs advisories with concrete section references.
