# Scout S08 evaluation report

Scope: deterministic synthetic `s01-v1` corpus evaluation; diagnostic evidence only, not a labor-market or production quality claim. Statuses, raw counts and target statuses are authoritative; no binary verdict field is emitted.

- Run id: `aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee`
- Created at: `2026-12-27T19:23:33.161765Z`
- Run status: `completed`
- Errors: `[]`

## Dataset

- Dataset revision: `s08-eval-v1`
- Schema revision: `scout-eval-dataset-v1`
- File basename: `eval_dataset.v1.json`
- SHA-256: `a80fb8aec73e4c75f478304e784460cf00bb0cfe2c48f8135e0b878fa662ddf8`
- Corpus revision/digest: `s01-v1` / `sha256:26c8a37cc0ffb8d0e838cfeb4ad0833559121d0f4308a2556825ca68251433a8`
- Counts: `{"answerable_questions": 30, "dev_questions": 25, "held_out_questions": 15, "multi_source_questions": 10, "questions_total": 40, "single_source_questions": 20, "unanswerable_questions": 10}`
- Split counts: `{"dev": {"answerable_questions": 19, "multi_source_questions": 6, "questions_total": 25, "single_source_questions": 13, "unanswerable_questions": 6}, "held_out": {"answerable_questions": 11, "multi_source_questions": 4, "questions_total": 15, "single_source_questions": 7, "unanswerable_questions": 4}}`

## Corpus snapshot

- Evaluation workspace id: `90ed489d-2689-5675-9f00-25cc3512d10a`
- Snapshot digest: `sha256:009ec7b8e100b365f22159fbfd07519910f39709bf4397c91362c865e11b4dca`
- Index profile: `{"chunk_normalization": "scout-normalize-v1", "chunker_revision": "paragraph-heading-v2", "dimension": 384, "embedding_model": "local-hash-v1", "index_config_id": "9b1333af69ace32d7afa28cdbf2bac8df073b3758d3a3c437b382efb83d8bd41", "max_tokens": 450, "metric": "cosine", "model_normalization": "scout-lower-v1", "overlap_tokens": 60, "tokenizer_id": "scout-token-v1"}`
- Versions: `40`

## Configuration

```json
{
  "answer_model": "demo",
  "answer_strategy": "hybrid",
  "context_top_k": 5,
  "langfuse_export_requested": false,
  "live_model_id": null,
  "live_provider": "live",
  "mode": "demo",
  "prompt_revision": "rag-answer-prompt-v1",
  "rag_schema_revision": "rag-answer-schema-v1",
  "reference_model_id": "demo-extractive-v1",
  "reference_provider": "reference",
  "reranker": "none",
  "retrieval_limit": 10,
  "schema_revision": "s08-evaluation-v1",
  "simulated": true,
  "strategies": [
    "vector",
    "lexical",
    "hybrid"
  ],
  "trace_schema_revision": "s08-trace-v1"
}
```

## Retrieval

### vector

| Split | Questions | Answerable | Reference spans | Hit@5 | Recall@5 | MRR | Errors | p50 ms | p95 ms | Space mix | Workspace mix |
|---|---|---|---|---|---|---|---|---|---|---|---|
| full | 40 | 30 | 40 | 34 | 0.9 | 0.947778 | 0 | 12.88 | 25.36 | 0 | 0 |
| dev | 25 | 19 | 25 | 22 | 0.921053 | 1.0 | 0 | 12.947 | 31.556 | 0 | 0 |
| held_out | 15 | 11 | 15 | 12 | 0.863636 | 0.857576 | 0 | 12.865 | 14.925 | 0 | 0 |

Full-split misses: `q-014`:s2, `q-015`:s1, `q-019`:s2, `q-034`:s2, `q-036`:s1,s2

### lexical

| Split | Questions | Answerable | Reference spans | Hit@5 | Recall@5 | MRR | Errors | p50 ms | p95 ms | Space mix | Workspace mix |
|---|---|---|---|---|---|---|---|---|---|---|---|
| full | 40 | 30 | 40 | 36 | 0.933333 | 0.902778 | 0 | 85.273 | 102.782 | 0 | 0 |
| dev | 25 | 19 | 25 | 23 | 0.947368 | 0.934211 | 0 | 85.012 | 100.356 | 0 | 0 |
| held_out | 15 | 11 | 15 | 13 | 0.909091 | 0.848485 | 0 | 88.925 | 110.527 | 0 | 0 |

Full-split misses: `q-015`:s1, `q-017`:s2, `q-034`:s2, `q-036`:s1

### hybrid

| Split | Questions | Answerable | Reference spans | Hit@5 | Recall@5 | MRR | Errors | p50 ms | p95 ms | Space mix | Workspace mix |
|---|---|---|---|---|---|---|---|---|---|---|---|
| full | 40 | 30 | 40 | 36 | 0.933333 | 0.941667 | 0 | 96.456 | 124.388 | 0 | 0 |
| dev | 25 | 19 | 25 | 23 | 0.947368 | 0.973684 | 0 | 90.338 | 152.734 | 0 | 0 |
| held_out | 15 | 11 | 15 | 13 | 0.909091 | 0.886364 | 0 | 100.208 | 124.388 | 0 | 0 |

Full-split misses: `q-015`:s1, `q-019`:s2, `q-034`:s2, `q-036`:s1

## Answers

### demo_reference

| Split | Questions | Failed | Correct refusals | Refusal rate | Answered answerable | Outcome match | Claims | Attempted citations | Accepted | Rejected | Fabricated final | Citation validity | Reference overlap | p50 ms | p95 ms | Cost USD |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| full | 40 | 0 | 10 | 1.0 | 30 | 40 | 77 | 77 | 77 | 0 | 0 | 1.0 | 0.168831 | 2.031 | 3.109 | 0.0 |
| dev | 25 | 0 | 6 | 1.0 | 19 | 25 | 52 | 52 | 52 | 0 | 0 | 1.0 | 0.192308 | 2.267 | 3.109 | 0.0 |
| held_out | 15 | 0 | 4 | 1.0 | 11 | 15 | 25 | 25 | 25 | 0 | 0 | 1.0 | 0.12 | 1.951 | 3.199 | 0.0 |

Full refusal target: `{"minimum_correct_refusals": 8, "target_status": "met"}`

## Model evaluation

```json
{
  "demo_reference": {
    "failed_questions": 0,
    "model_calls": 40,
    "model_id": "demo-extractive-v1",
    "provider": "reference",
    "questions_evaluated": 40,
    "simulated": true,
    "status": "completed",
    "validation_attempts": 0
  },
  "live_model": {
    "calls_limit": 80,
    "calls_made": 0,
    "configured": false,
    "cost_ceiling_usd": null,
    "cost_known": true,
    "cost_spent_usd": 0.0,
    "deadline_ms": 300000,
    "duration_ms": 0.0,
    "mode": "demo",
    "model_id": null,
    "provider": "live",
    "reason": "live_model_not_requested",
    "requested": false,
    "status": "not_run"
  }
}
```

## Manual claim support

```json
{
  "reviewed_claims": 0,
  "status": "not_reviewed",
  "support_rate": null,
  "total_claims": 77,
  "verdict_source": null
}
```

## Trace export

```json
{
  "enabled": false,
  "error_code": null,
  "events": 162,
  "http_status": null,
  "reason": "langfuse_disabled",
  "status": "disabled"
}
```

