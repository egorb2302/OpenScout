Review request for Codex — design recheck 04

Project / module / specification revision: Scout / S06 (Hybrid search) / specification 0.1 (`Scout-Spec-v0.1.md`, SHA-256 `B4D7CDE709A45BDE9EC466CF3B1A62070FAB692F3B3FACBAE866775406C868DD`).

Review type: design contract recheck of revision 5 after revision 4 review `reviews/S06/design-recheck-03-review.md` (fix-first 0C/1H/2M/0L, R4-F1–R4-F3). Previous rounds: F1–F14, R2-F1–R2-F8, R3-F1–R3-F7.

Repository/base: `D:\projwcts\OpenScout`, `main`, base `bf4a6fc`; design-only files `reviews/S06/`; no S06 code/migration/tests yet.

Revision 5 changes (`reviews/S06/plan.md` §5):
- R4-F1 HIGH: added `paragraph-heading-v2` chunker revision with protected-span boundary snapping for window start/end (zero/default overlap, strict progress, max_tokens, v1 compatibility). New service inserts use v2; migration backfill is source-version-aware, indexes full tokens only where source span is fully inside chunk, never emits partial `wc`/`wnet` for legacy split chunks; default-overlap chunks become searchable after backfill, legacy v1 zero-overlap split chunks require v2 reindex; tests cover chunker invariants, backfill, SQL/reranker/reference with zero/default overlap and reindex repair.
- R4-F2 MEDIUM: explicit RRF sort `(-rrf_score, chunk_id ASC)` before top-10 truncation; tests permutation invariance and 10/11 tie.
- R4-F3 MEDIUM: deterministic split precedence for mixed compounds: top-level `/|&` split, then hyphen runs around protected names with contiguous generic hyphen runs kept as one generic token; matrix `C#/full-stack`, `C#-full-stack`, `ASP.NET/Node.js`, `full-stack-C#` with primary/expanded assertions.

Please recheck revision 5 adversarially for closure of all prior findings and any remaining blockers/contradictions; return findings ordered by severity with section fixes and `Verdict: ship` or `Verdict: fix first` with counts. Read-only; no edits, no external providers.
