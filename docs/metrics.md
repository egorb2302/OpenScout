# Scout delivery metrics

All numbers below are measured on the local synthetic corpus and the seeded demo model. They are diagnostic evidence for the built product, not a labor-market claim, not a live-model benchmark and not a semantic-entailment score. The machine-readable source is `reviews/S10/evidence/delivery-metrics.json`; the underlying run is `reviews/S10/evidence/evaluation-run.json` and `reviews/S08/evidence/`.

## Retrieval quality (40-question fixed synthetic dataset)

Dataset revision `s08-eval-v1`, `s01-v1` corpus, 40 questions: 25 dev / 15 held-out, 30 answerable (19/11), 10 unanswerable (6/4), 10 multi-source (6/4). Same versions and limits for all strategies (`limit=10`, context `top_k=5`, reranker `none`, offline embeddings).

| Strategy | Recall@5 (full) | MRR (full) | p50 latency | p95 latency |
|---|---:|---:|---:|---:|
| Vector | 0.900000 | 0.947778 | 12.488 ms | 24.035 ms |
| Lexical | 0.933333 | 0.902778 | 73.006 ms | 81.966 ms |
| Hybrid | 0.933333 | 0.941667 | 79.075 ms | 93.450 ms |

These are local measurements and latency varies with machine load; the earlier S08 record reported the same Recall@5/MRR values with different latencies. The snapshot digest is recorded in the run artifact because fresh evaluation preparation can change deterministic chunk IDs; it is not a content grade.

## Answers, citations and cost (demo reference model)

| Metric | Value |
|---|---:|
| Questions evaluated | 40 |
| Failed questions | 0 |
| Correct refusals on 10 unanswerable questions | 10/10 (target `>= 8/10`: met) |
| Outcome matches expected | 40/40 |
| Claims | 77 |
| Accepted citations | 77/77 (validity 1.0) |
| Fabricated final citations | 0 |
| Reference-span overlap of claims (diagnostic) | 13/77 (0.168831) |
| Manual semantic support | not reviewed |
| Model cost (reference provider) | $0.00 |
| Trace events (`s08-trace-v1`, redacted) | 162 |

The demo reference model is deterministic and extractive; semantic claim support is explicitly `not_reviewed` and `semantic_entailment` is `not_evaluated`.

## Delivery path measurements (fresh local acceptance DB, 2026-12-28)

Measured by `scripts/acceptance_local.py` check `s10_delivery` on a fresh migrated database and fresh storage:

- First report path (create workspace, three starter sources, one uploaded note, research question with exact citation, Compare report and Markdown export, Runs detail): about **11.4 s** end-to-end in the browser trial.
- Operator backup: about **1.1 s**; restore into a fresh database/storage: about **1.3 s**, with verified row counts and storage hashes.
- Workspace deletion via typed UI confirmation plus cleanup polling: about **4.0 s**; afterwards `workspaces`, `sources`, `source_versions`, `question_runs`, `career_reports`, queued cleanup rows and stored originals are all zero for that workspace.

## Known limits

- Live provider and Langfuse exports are loopback-tested only; no real paid calls, external keys or external telemetry are used or verified.
- Retrieval evaluation is synthetic and small-scale; no ANN index is built because the bounded corpus uses exact cosine plus lexical search.
- The UI has one local owner and no public multi-user authentication; it is not a public internet deployment.
- Backups are operator-managed local copies without a scheduler; deletion does not rewrite historical backups.
