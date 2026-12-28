# Scout — portfolio case

Scout is a local-first research workspace over a bounded personal corpus of vacancies, a resume, projects, courses and notes. The problem is not "chat with your documents": it is proving which requirements appear in selected vacancies, which claims your own materials support, and which skill is worth learning next, with every conclusion traceable to an exact stored source version and character span.

## What the product does

1. Create isolated personal workspaces or open the synthetic read-only demo.
2. Import pasted text, TXT/Markdown/PDF files with durable background jobs, versions, exclusion/archive and deletion.
3. Inspect a compact three-pane Materials inbox with exact evidence quotes and requirement provenance.
4. Ask a question over filtered sources; see exact citations, footnotes, the source panel at the stored offset and an honest fallback when generation is unavailable.
5. Build dated immutable career reports with sample counts before/after deduplication, a sortable requirements matrix, conflict-safe manual overrides and Markdown export.
6. Inspect run history, latency, coverage, call/cost states and citation verification.
7. Delete a personal workspace permanently through typed confirmation; stored originals are cleared asynchronously by the cleanup worker.
8. Back up and restore the full local state with a verified manifest (`python -m scout.backup`).

## Measured evidence (synthetic, offline)

- Fixed evaluation dataset: 40 questions (25 dev / 15 held-out, 10 unanswerable, 10 multi-source) over synthetic `s01-v1` corpus.
- Retrieval: vector Recall@5 0.900000 / MRR 0.947778; lexical 0.933333 / 0.902778; hybrid 0.933333 / 0.941667.
- Demo reference answers: 10/10 correct refusals, 77/77 accepted citations valid, 0 fabricated final citations, 0 failed runs, cost $0.00; semantic claim support remains `not_reviewed`.
- Delivery acceptance: fresh database to first report, workspace deletion with storage cleanup, and backup/restore roundtrip all pass in local acceptance (`reviews/S10/evidence/s10-delivery.json`); isolated Compose acceptance verifies the container delivery flow.
- Secrets: synthetic demo and evidence secret scans pass; no live provider, paid service or external telemetry is called by default.

## Architecture choices and trade-offs

- **Modular monolith + separate worker:** FastAPI, Pydantic, SQLAlchemy, Alembic and PostgreSQL/pgvector on one local machine. Simpler ownership, transactions and exact evidence joins; no microservice or external queue to operate. Background parsing/indexing/RAG work runs in a separate Python worker using Postgres leases, fencing and retryable cleanup.
- **Evidence first, not generation first:** citations are validated against exact source text and version offsets; unsupported claims abstain; a deterministic offline reference model makes the demo runnable without keys. Trade-off: semantic entailment is not judged in offline mode, and live model behavior is loopback-tested only.
- **One owner, local boundary:** server-side `SCOUT_OWNER_ID`, loopback delivery and no public auth keep the MVP small. Trade-off: public multi-user deployment would require a real authentication boundary.
- **Postgres for search and accounting:** exact cosine, lexical `tsvector`, RRF fusion and SQL-verified matrices avoid a second search cluster at this corpus size. Trade-off: no ANN index yet; a much larger corpus would need an indexing strategy.
- **Deletion with crash-safe cleanup:** relational deletion runs in one transaction while opaque original files are queued and removed by the worker. Trade-off: local backups remain point-in-time copies until the operator rotates them.

## Honest limits

- Synthetic corpus and deterministic extraction/profile rules; not a live LLM/NER or semantic-entailment judge.
- No public deployment or multi-user auth; live external provider and Langfuse are disabled by default and only loopback-tested.
- No OCR for scanned PDFs, no PDF table recognition, no automatic backup scheduler, no ANN/HNSW index.
- Personal learning packets (`learning/S10/index.md` and earlier modules) remain `pending` until Egor completes the walkthrough and practice.

## Reproduce

```powershell
Copy-Item .env.example .env
docker compose -f compose.yaml -f compose.dev.yaml up -d --build
docker compose -f compose.yaml -f compose.dev.yaml run --rm api python -m scout.seed
# HTTP API at http://127.0.0.1:8087; follow README "First report without help"
uv run python -m scout.evaluation run --output-dir reviews/S10/evidence/eval --answer-model demo
uv run python scripts/acceptance_local.py --evidence-dir reviews/S10/evidence
```

See `README.md`, `REVIEW.md`, `docs/metrics.md`, `docs/data-retention.md` and `reviews/S10/evidence/` for exact commands and machine-readable results.
