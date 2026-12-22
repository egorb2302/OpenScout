# Review request for Codex - S07 design recheck 03

Project / module / specification revision: Scout / S07 (Career matrix) / specification 0.1 (`Scout-Spec-v0.1.md`, SHA-256 `B4D7CDE709A45BDE9EC466CF3B1A62070FAB692F3B3FACBAE866775406C868DD`).

Review type: design contract recheck of revision 4 after `reviews/S07/design-recheck-02-review.md` (fix first: 0 critical / 2 high / 3 medium / 0 low: F14, F1 still open, F15-F17).

Revision 4 changes:
- F14: D-099/§4.3 operand-driven parser: operators significant only between recognized operands/grouped operand expressions inside scope; trailing prose `and their answer quality` (control A) and `and answer grounding` (control B) ignored; control A/B raw lines added as tests with expected RAG counts and no review_required.
- F1: D-102 practice confirmation requires an explicit completed/ongoing action verb or passive participle in the same clause as the skill; bare nouns `project`, `project ideas`, `experience`, `experience required`, `skills`, `services`, `scripts`, `pipeline`, `apis`, `production`, `commercial` never confirm. Negative tests for `RAG project ideas`, `RAG experience required`, `Built Python services; RAG skills`, `Built Python services and RAG skills`; positive tests for built/used/written actions and demo profile TypeScript/Python/Project evidence; course/intention/negative/unclassified never confirm.
- F15: PATCH now requires `expected_global_version` separately (`null` if no global row); under workspace/advisory lock it must equal current global override version; new version = `max(global or 1, expected_version)+1`; concurrent clients with `expected_global_version=null` conflict on second; GET exposes `latest_override_version`/`latest_reviewer_value`/`override_outdated` for explicit reconciliation retry with latest global version.
- F16: `career_report_versions` carries `source_created_at`; on representative promotion, reload surviving version `page_map` and recompute `page` for every live requirement evidence row at its `char_start` (null if absent), using local `scout.allow_evidence_repage=on`; trigger permits page-only change under flag and rejects other tampering; test duplicates with different page maps.
- F17: representative ordering everywhere (creation and promotion) unified to `(source_created_at, source_id)` snapshotted in `career_report_versions`; test three duplicates with different created_at/page_map, delete earliest representative, override transfers to second-earliest and new report picks same source.

Repository/base: `D:\projwcts\OpenScout`, `main`, base `7539354b4b9c5455ba85339d9c97e001c55ca804`; design-only files `reviews/S07/plan.md` revision 4 and requests; no S07 code/migration/tests yet.

Please recheck closure and return `Verdict: ship` or `Verdict: fix first` with counts. Read-only; no edits, no external providers.
