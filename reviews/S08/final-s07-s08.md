# Final S07 and S08 review — 2026-12-27

The reviewed local candidate is the published base `b1509a4` plus the [recorded source and test changes](evidence/final-s07-s08.json). Hashes use LF line endings. The previous OpenCode CLI run stopped before approval. Two independent Codex reviewers checked the modules separately, initially requested fixes and passed the corrected code on recheck. This report records engineering verification only. Learning remains pending.

## S07 — career matrix

- High · `src/scout/contacts.py` — zero-padded decimal and hexadecimal HTML references could hide a user-info delimiter. Decode bounded numeric values before redaction. Tests cover both forms, including 5,000 leading zeroes, and the original embedded quote. A single last-delimiter lookup replaces repeated suffix copies.
- High · `src/scout/career_extract.py` — in “Python or Java. SQL is mandatory.” SQL joined the preceding alternative. Top-level sentence boundaries now separate groups and preserve the original character offsets. Independent probes checked direct votes and two adjacent alternatives.
- Medium · `src/scout/career.py` — reading design documents counted as experience. The bare verb now requires a first-person subject. The recheck caught and resolved an adverb regression. “I often design RAG systems” counts, “I apply design patterns for RAG” does not.

## S08 — evaluation and observability

- High · `src/scout/evaluation/workspace.py` and `src/scout/indexing.py` — random chunk IDs changed rank ties on fresh installations. Evaluation-only IDs now derive from version, index configuration and position. Ordinary indexing and pre-existing snapshots stay unchanged.
- High · `src/scout/evaluation/dataset.py`, `ids.py` and `traces.py` — user-controlled identifiers could expose contacts. Restrict q/s IDs to numeric suffixes, label custom filenames and free-form revisions generically and retain the dataset digest.
- Medium · `src/scout/evaluation/runner.py` — compare the observed ranking strategy and reranker to the request. Reject silent fallback.
- Medium · `src/scout/evaluation/runner.py` — scale the full refusal target to 80% rounded up. Eight of twenty no longer passes. Incomplete runs and zero-denominator runs have separate statuses.
- Medium · `src/scout/evaluation/manual.py` — reject duplicate JSON object keys in both files before applying a human verdict.

## Verification

- Full pytest on a dedicated PostgreSQL test database: 514 passed in 523.070 seconds, no skips. Ruff lint and formatting, mypy and Git whitespace checks passed.
- Final local acceptance: 21/21. Final isolated Compose acceptance: 14/14. Both secret scans passed. The S07 control deduplicated four matches to three vacancies, counted two required Python votes and left learning-only RAG experience unconfirmed.
- The initial local and Docker runs differed on lexical Recall@5 (0.95 and 0.966667). After the ID fix, two fresh local and container pairs agreed on the snapshot digest and all metrics below. The second pair includes the final S07 adverb refinement.

| Strategy | Recall@5 | MRR |
| --- | ---: | ---: |
| Vector | 0.900000 | 0.947778 |
| Lexical | 0.933333 | 0.902778 |
| Hybrid | 0.933333 | 0.941667 |

The synthetic benchmark contains 40 questions, including 10 unanswerable cases. All 10 refusals were correct. All 77 citations matched source text, but only 13 of 77 cited claims had a citation intersecting a labeled reference span. This measures span overlap, not human verification of the claim. Live model calls and external Langfuse delivery were not run.

Local raw evidence is under `.local/final-review-b1509/verified/` (pytest XML, quality output, first corrected pair) and `.local/final-review-b1509/release/` (final pair). The compact JSON record contains portable evidence and candidate hashes.
