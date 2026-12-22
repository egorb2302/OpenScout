Review request for Codex — design recheck 06

Project / module / specification revision: Scout / S06 (Hybrid search) / specification 0.1 (`Scout-Spec-v0.1.md`, SHA-256 `B4D7CDE709A45BDE9EC466CF3B1A62070FAB692F3B3FACBAE866775406C868DD`).

Review type: design contract recheck of revision 7 after revision 6 review `reviews/S06/design-recheck-05-review.md` (fix-first 0C/1H/2M/0L, R6-F1–R6-F3).

Repository/base: `D:\projwcts\OpenScout`, `main`, base `bf4a6fc`; design-only files `reviews/S06/`; no S06 code/migration/tests yet.

Revision 7 changes (`reviews/S06/plan.md` §7):
- R6-F1 HIGH: D-087 span eligibility (≤200 UTF-8 bytes, ≤max_tokens tokens), unified end snapping with mandatory retry-without-overlap when extend/shrink impossible (previous_end 450 / span [450,851) case), explicit >max_tokens/oversized generic-token rule skipped by lexical/reference, tests via `validate_chunk_slice`.
- R6-F2 MEDIUM: D-087 defines joint hard invariants priority, end snapping, page-boundary context preference applied only if compatible, start forward snap, protected-token integrity/overlap limits win; PDF tests at overlap 0/60 with protected names at page boundaries and real validator.
- R6-F3 MEDIUM: D-088/D-090 phrase guarantee limited to individual token integrity; phrase_hit evaluated only within stored heading or body spans of one chunk (never across chunks); negative split-phrase tests expect phrase_hit 0/no citation.

Please recheck revision 7 adversarially for closure of all prior findings and any remaining blockers/contradictions; return findings ordered by severity with section fixes and `Verdict: ship` or `Verdict: fix first` with counts. Read-only; no edits, no external providers.
