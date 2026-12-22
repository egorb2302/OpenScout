# Review request for Codex - S07 design recheck 05

Project / module / specification revision: Scout / S07 (Career matrix) / specification 0.1 (`Scout-Spec-v0.1.md`, SHA-256 `B4D7CDE709A45BDE9EC466CF3B1A62070FAB692F3B3FACBAE866775406C868DD`).

Review type: design contract recheck of revision 6 after `reviews/S07/design-recheck-04-review.md` (fix first: 0 critical / 1 high / 2 medium / 0 low: F21, F22, F23).

Revision 6 changes:
- F21: D-104 override transfer is now a global two-phase pass across all reports in the workspace before any scrub/delete. Phase A collects all affected documents/versions and every surviving representative globally; Phase B migrates/merges each override for deleted source+content_hash to deterministic earliest surviving representative across reports (equal value highest version; different value winner by `(updated_at, version, source_id)` with `max(version)+1`). Only after all transfers are written are deleted-source override rows removed and lost docs scrubbed. Test old report A-only + new report A+A-copy in both report orders.
- F22: D-102 action association adds meta-object guard: object phrase between verb and skill or immediately modifying skill naming list/plan/idea(s)/outline/roadmap/checklist/notes/summary/overview/proposal/concept/research/documentation/curriculum (Russian equivalents) blocks confirmation. Test `Created a list of RAG project ideas` not confirming; actual artifact phrases (`RAG project`, `RAG pipeline`, `Python scripts`) pass.
- F23: D-101/§5.1 evaluate filters **per version** using shared text facts + that version's title/metadata fallback; only matching versions count as matched sources before dedup; representative is earliest `(source_created_at, source_id)` among matching versions; only matched versions stored. Test identical texts with differing metadata where earlier non-matching duplicate does not hide later matching duplicate.

Repository/base: `D:\projwcts\OpenScout`, `main`, base `7539354b4b9c5455ba85339d9c97e001c55ca804`; design-only files `reviews/S07/plan.md` revision 6 and requests; no S07 code/migration/tests yet.

Please recheck closure and return `Verdict: ship` or `Verdict: fix first` with counts. Read-only; no edits, no external providers.
