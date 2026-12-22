# Review request for Codex - S07 design recheck 04

Project / module / specification revision: Scout / S07 (Career matrix) / specification 0.1 (`Scout-Spec-v0.1.md`, SHA-256 `B4D7CDE709A45BDE9EC466CF3B1A62070FAB692F3B3FACBAE866775406C868DD`).

Review type: design contract recheck of revision 5 after `reviews/S07/design-recheck-03-review.md` (fix first: 0 critical / 1 high / 2 medium / 0 low: F18, F19, F20).

Revision 5 changes:
- F18: D-102 no longer hard-splits clauses on every `and`/`or`. It keeps coordinating lists in clause and associates action verbs by grammar: (a) verb before first skill operand confirms it and later skills introduced by `with`/`using`/`in`/`on`/Russian prepositions governed by the verb (control resume `automated CSV and SQL reports with Python` confirms Python); second bare coordinated skill after shared verb (`Built Python services and RAG skills`) remains unclassified; (b) relative/purpose/passive syntax after skill (`that validate`, `to load`, `written in`) confirms skill (control project `Python scripts that validate CSV files` confirms Python); (c) passive participle before skill with `in`/`with` (`written in TypeScript`) confirms skill. Added `validate`/`load` to action cues. Tests use raw control profile texts plus prior negatives.
- F19: D-104 override merge: equal `reviewer_value` keeps highest `(version, updated_at, source_id)` and version; differing `reviewer_value` picks winner by `(updated_at, version, source_id)` and writes merged row with `version = max(version)+1`, so `override_outdated` detects divergence and stale PATCH with old expected global version returns 409. Added test.
- F20: D-099/§4.3 direct `extracted_priority` and `priority_conflict` are computed only from valid non-review mentions **outside any OR node**. OR mentions never contribute a direct priority; a skill with both direct preferred mention and `required` OR mention gets direct preferred vote only and alternative group separately. Added mixed test (`required Java or Kotlin` + preferred direct Java -> no required Java vote).

Repository/base: `D:\projwcts\OpenScout`, `main`, base `7539354b4b9c5455ba85339d9c97e001c55ca804`; design-only files `reviews/S07/plan.md` revision 5 and requests; no S07 code/migration/tests yet.

Please recheck closure and return `Verdict: ship` or `Verdict: fix first` with counts. Read-only; no edits, no external providers.
