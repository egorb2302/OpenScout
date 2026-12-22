Review request for Codex — design recheck 08

Project / module / specification revision: Scout / S06 (Hybrid search) / specification 0.1 (`Scout-Spec-v0.1.md`, SHA-256 `B4D7CDE709A45BDE9EC466CF3B1A62070FAB692F3B3FACBAE866775406C868DD`).

Review type: design contract recheck of revision 9 after revision 8 review `reviews/S06/design-recheck-07-review.md` (fix-first 0C/0H/1M/1L, R8-F1–R8-F2).

Repository/base: `D:\projwcts\OpenScout`, `main`, base `bf4a6fc`; design-only files `reviews/S06/`; no S06 code/migration/tests yet.

Revision 9 changes (`reviews/S06/plan.md` §9):
- R8-F1 MEDIUM: D-088 ordinary-word canonicalization lowercases + NFC, strips Unicode combining marks (Mn/Mc/Me), requires every final char alnum/no underscore, validates every emitted token with `_is_valid_canonical_token` (prefix + alphanumerics only), tests `İstanbul`/combining/ß/Greek/Cyrillic/emoji Python-vs-PostgreSQL/reranker/reference parity.
- R8-F2 LOW: §7 example fixed to eligible `[250,441)` retry and `[450,851)` labeled oversized.

Please recheck revision 9 for closure of all findings and any remaining blockers; return findings ordered by severity with section fixes and `Verdict: ship` or `Verdict: fix first` with counts. Read-only; no edits, no external providers.
