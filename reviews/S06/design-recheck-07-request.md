Review request for Codex — design recheck 07

Project / module / specification revision: Scout / S06 (Hybrid search) / specification 0.1 (`Scout-Spec-v0.1.md`, SHA-256 `B4D7CDE709A45BDE9EC466CF3B1A62070FAB692F3B3FACBAE866775406C868DD`).

Review type: design contract recheck of revision 8 after revision 7 review `reviews/S06/design-recheck-06-review.md` (fix-first 0C/1H/1M/0L, R7-F1–R7-F2).

Repository/base: `D:\projwcts\OpenScout`, `main`, base `bf4a6fc`; design-only files `reviews/S06/`; no S06 code/migration/tests yet.

Revision 8 changes (`reviews/S06/plan.md` §8):
- R7-F1 HIGH: replaced eligible retry-without-overlap example with `max_tokens=250`, `overlap=60`, `previous_end=250`, window `[190,440)`, span `[250,441)` of 191 ASCII tokens (document >500 tokens); original `[450,851)` 401-token span explicitly the oversized/non-atomic case; D-093 tests updated.
- R7-F2 MEDIUM: split-phrase test no longer requires total absence of citations; requires `phrase_hit=0` for both chunks, no single citation combining tokens across chunks, while individual matching tokens may receive exact local per-chunk citations; D-093/D-088 and R6-F3 resolution updated; reference tests restored explicitly.

Please recheck revision 8 adversarially for closure of all findings and any remaining blockers/contradictions; return findings ordered by severity with section fixes and `Verdict: ship` or `Verdict: fix first` with counts. Read-only; no edits, no external providers.
