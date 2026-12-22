Review request for Codex — design recheck 03

Project / module / specification revision: Scout / S06 (Hybrid search) / specification 0.1 (`Scout-Spec-v0.1.md`, SHA-256 `B4D7CDE709A45BDE9EC466CF3B1A62070FAB692F3B3FACBAE866775406C868DD`).

Review type: design contract recheck of revision 4 after revision 1 (`reviews/S06/design-review.md`, 0C/2H/10M/2L F1–F14), revision 2 (`reviews/S06/design-recheck-review.md`, 0C/1H/5M/2L R2-F1–R2-F8), revision 3 (`reviews/S06/design-recheck-02-review.md`, 0C/1H/4M/2L R3-F1–R3-F7).

Repository/base: `D:\projwcts\OpenScout`, `main`, base `bf4a6fc`; design-only files in `reviews/S06/`; no S06 code/migration/tests yet.

Revision 4 resolves R3 findings (`reviews/S06/plan.md` §4):
- R3-F1 HIGH: hyphenated protected compounds split recursively (`C#-developer`→`tcsharp`+`wdeveloper`, `.NET-based`→`tdotnet`+`wbased`) while generic `full-stack` stays generic; matrix tests in SQL/reranker/reference.
- R3-F2 MEDIUM: migration FTS control uses separate `control_document`/`control_query`, production OR query constructor, expected lexemes, positive/negative `@@`; fake mismatch failure + real PG migration test.
- R3-F3 MEDIUM: `phrase_hit` matches ordered source spans with per-span alternatives one-to-one; tests `Node.js developer`, `ASP.NET developer`, `full-stack engineer`.
- R3-F4 MEDIUM: stopword filtering before `w` prefix; mixed RU/EN/zero-term fallback tests.
- R3-F5 MEDIUM: 256-byte cap applies to final emitted token including `w` prefix/components; 255/256/257 boundary tests including Cyrillic.
- R3-F6 LOW: D-087 token notation fixed to `t<id>`/`p<hash>`.
- R3-F7 LOW: typed `retrieval_config.counts` in `RetrievalConfigOut`, copied on authorization drop, GET/replay/worker tests.

Please recheck `reviews/S06/plan.md` revision 4 adversarially for closure of all prior findings and any new blockers/contradictions; return findings ordered by severity with section fixes and `Verdict: ship` or `Verdict: fix first` with counts. Read-only; no edits, no external providers.
