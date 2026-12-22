# Review request for Codex - S07 design recheck 01

Project / module / specification revision: Scout / S07 (Career matrix) / specification 0.1 (`Scout-Spec-v0.1.md`, SHA-256 `B4D7CDE709A45BDE9EC466CF3B1A62070FAB692F3B3FACBAE866775406C868DD`).

Review type: design contract recheck after `reviews/S07/design-review.md` (fix first: 0 critical / 2 high / 6 medium / 0 low).

Goal and user-visible behavior:
Scout S07 structured vacancy extraction via LangChain + Pydantic, priorities/levels/alternatives, owned profile evidence (course never commercial practice), dated reproducible career reports with idempotency, manual overrides, SQL aggregates, Markdown export and source-delete scrub. Base `7539354b4b9c5455ba85339d9c97e001c55ca804` (S06 verified).

Revision 2 changes addressing findings:
- F1 high (profile false confirmation): D-102 now requires explicit practice/action/artifact cues; precedence course/learning -> learning_only, negation -> negative, intention -> intention, practice cue -> resume_experience/project_practice, else unclassified; only explicit practice confirms. Tests include `Completed a RAG course` in resume/project, `Interested in RAG`, negation and positive built/implemented cases.
- F2 high (retroactive override JOIN): D-100/D-101/D-103/§3.3/§5.2 now snapshot `reviewer_value`, `effective_priority`, `expected_version`, `applied_override_version` in each report requirement row; matrix SQL uses snapshot, not global override join. PATCH updates only target report snapshot + global template; later PATCH in another report cannot change old report/export (byte-stable export test). New reports copy latest global override.
- F3 medium (contacts in export): D-103/D-104/§5.3 require `redact_contacts` on every rendered text value (emails/phone-like runs -> `[contact omitted]`) with resume contact test.
- F4 medium (duplicate delete destroys group): D-100/D-104/§3.2/§3.3 normalize requirements/evidence to document_id; source delete marks only deleted version row lost; group survives if another non-lost version exists, promoting a surviving representative without rewriting evidence; full scrub only when no version remains. Tests duplicate/representative/both deletion.
- F5 medium (missing level): D-099/D-100/D-103/§3.3/§4/§5 add `level` (`basic|working|strong|unspecified`) extracted from bounded cues, stored on requirement/evidence, returned and exported with evidence.
- F6 medium (whole-line OR split): D-099/§4.3 now parse boolean expression with parentheses > AND > OR; `Python and (Java or Kotlin)` leaves Python direct and groups only Java/Kotlin; malformed/nested multi-OR expressions set `review_required=true`, excluded from counts and listed unresolved; manual override can resolve.
- F7 medium (limits before filter): D-101/§5.1 splits scan limits (`report_scan_limit_exceeded`: 2000 versions / 5,000,000 distinct chars) from post-filter result limits (`report_limit_exceeded`: 500 matched versions / 300 unique docs / 2,000,000 chars / 10,000 mentions) with independent tests.
- F8 medium (idempotency): D-100/D-101/D-103/§6 add required `Idempotency-Key`, persisted operation/dedup_key/request_hash on `career_reports`, advisory lock + replay same key/body -> original report, different body -> 409 idempotency_conflict, lost-response replay test.

Repository/base: `D:\projwcts\OpenScout`, `main`, base `7539354`; design-only files `reviews/S07/plan.md` revision 2, `reviews/S07/design-request.md`, this request; no S07 code/migration/tests yet.

Please recheck closure of F1-F8 and return `Verdict: ship` or `Verdict: fix first` with findings/counts. Read-only; no edits, no external providers.

Commands run: read review round 1 `reviews/S07/design-review.md`; updated plan revision 2; no code/tests yet.
