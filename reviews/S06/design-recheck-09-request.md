Review request for Codex — design recheck 09

Project / module / specification revision: Scout / S06 (Hybrid search) / specification 0.1 (`Scout-Spec-v0.1.md`, SHA-256 `B4D7CDE709A45BDE9EC466CF3B1A62070FAB692F3B3FACBAE866775406C868DD`).

Review type: design contract recheck of revision 10 after revision 9 review `reviews/S06/design-recheck-08-review.md` (fix-first 0C/0H/1M/2L, R9-F1–R9-F3).

Repository/base: `D:\projwcts\OpenScout`, `main`, base `bf4a6fc`; design-only files `reviews/S06/`; no S06 code/migration/tests yet.

Revision 10 changes (`reviews/S06/plan.md` §10):
- R9-F1 MEDIUM: ordinary word alphabet restricted to Unicode categories `L*`/`Nd`; `No` symbols (`²`,`½`,`①`) and combining marks are separators outside protected tech tokens (`m²`→`wm`, `½`/`①` skipped); `_is_valid_canonical_token` enforces L*/Nd; PostgreSQL round-trip + consumer parity tests added.
- R9-F2 LOW: boundary tests split into ordinary 255/256/257 bytes, generic raw span 199/200/201 bytes, and direct unit tests of component/validator helpers at 255/256/257 final bytes.
- R9-F3 LOW: explicit `str.lower()` (not `casefold()`), test `Straße`→`wstraße`.

Please recheck revision 10 for closure of all findings and any remaining blockers/contradictions; return findings ordered by severity with section fixes and `Verdict: ship` or `Verdict: fix first` with counts. Read-only; no edits, no external providers.
