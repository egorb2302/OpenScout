# Review request for Codex - S07 design recheck 06

Project / module / specification revision: Scout / S07 (Career matrix) / specification 0.1 (`Scout-Spec-v0.1.md`, SHA-256 `B4D7CDE709A45BDE9EC466CF3B1A62070FAB692F3B3FACBAE866775406C868DD`).

Review type: design contract recheck of revision 7 after `reviews/S07/design-recheck-05-review.md` (fix first: 0 critical / 1 high / 1 medium / 0 low: F24, F25).

Revision 7 changes:
- F24: D-104 Phase B migrates overrides to **every surviving representative target** `(source_id, source_version_id, content_hash)` across all reports for that content hash, resolving each target independently (copy if absent; equal value keep highest version; differing value winner by `(updated_at, version, source_id)` with `version = max(version)+1`). Targets deduplicated by override key `(workspace, source, content_hash, skill, dict)` storing deterministic surviving source_version_id. All transfers written before deleted-source override removal/lost-doc scrub. Tests: old report A+B (rep B) + new report A+C (rep C), delete A in both report orders -> both B and C get merged override independently, each stale PATCH gets 409 against its bumped version; plus prior A-only + A+A-copy test.
- F25: D-102 sentence-level intention precedence now includes future/conditional markers (`will`, `would`, `could`, `might`, `may`, `should`, `going to`, `hope to`, `if`, Russian `буду`, `собираюсь`, `хотел бы`, `могу`, `смогу`, `если`) checked before any action verb; test `I will build a RAG pipeline` -> intention, not confirmed.

Repository/base: `D:\projwcts\OpenScout`, `main`, base `7539354b4b9c5455ba85339d9c97e001c55ca804`; design-only files `reviews/S07/plan.md` revision 7 and requests; no S07 code/migration/tests yet.

Please recheck closure and return `Verdict: ship` or `Verdict: fix first` with counts. Read-only; no edits, no external providers.
