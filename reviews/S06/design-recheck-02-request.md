Review request for Codex — design recheck 02

Project / module / specification revision: Scout / S06 (Hybrid search) / specification 0.1 (`Scout-Spec-v0.1.md`, SHA-256 `B4D7CDE709A45BDE9EC466CF3B1A62070FAB692F3B3FACBAE866775406C868DD`).

Review type: design contract recheck of revision 3 after revision 1 (`reviews/S06/design-review.md`, fix-first 0C/2H/10M/2L, F1–F14) and revision 2 (`reviews/S06/design-recheck-review.md`, fix-first 0C/1H/5M/2L, R2-F1–R2-F8).

Repository/base: `D:\projwcts\OpenScout`, `main`, base `bf4a6fc` (S05 verified/pushed); design-only files under `reviews/S06/`; no S06 code/migration/tests yet.

Revision 3 changes (`reviews/S06/plan.md` §3):
- R2-F1 HIGH: `lexical_spans` preserves original offsets and protected-token spans; reference sentence segmentation splits only outside protected spans; short/long sentence matching uses canonical spans; tests for `.NET`/`ASP.NET`/`Node.js` exact citations and C# vs C++ negatives; readable missing labels.
- R2-F2 MEDIUM: token precedence whole protected alias → slash/pipe/ampersand protected compound recursively (no c/net leaks) → generic punctuation hash+components → ordinary word; compound matrix tests.
- R2-F3 MEDIUM: namespaces `w` ordinary, `t<fixed>` protected, `p<hash>` generic; literal collision strings tested across SQL/reranker/reference.
- R2-F4 MEDIUM: migration `validate_fts_contract` checks UTF8 plus actual `to_tsvector`/`to_tsquery` control fixture expected lexemes/self-match and raises on mismatch; fake-connection failure test; rebuild runbook.
- R2-F5 MEDIUM: single `searchable_heading` ≤500 used by lexical index/backfill/reranker/reference, distinct from API `display_heading`; 500/501 tests.
- R2-F6 MEDIUM: sanitized `gin-plan.json` allowlisted plan fields only; no Index Cond/Filter/Output/SQL/terms; evidence sentinel scan.
- R2-F7 LOW: compare no single top-level policy; per-strategy `pool_count/candidate_count/returned_count`, internal-list `candidate_count:null`/`returned_count:k` semantics for single hybrid; tests.
- R2-F8 LOW: only `retrieval_config.lexical_config` everywhere; diagnostics separate `diagnostics.lexical`; naming tests/auth-drop copy.

Please recheck `reviews/S06/plan.md` revision 3 adversarially: verify all prior F1–F14 and R2-F1–R2-F8 are resolved, look for new contradictions or blockers, and return findings ordered by severity with line/section fixes and `Verdict: ship` or `Verdict: fix first` with counts. Read-only; do not edit or run external providers.
