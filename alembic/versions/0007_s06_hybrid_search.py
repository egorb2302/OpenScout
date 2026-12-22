import json
from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op
from scout.lexical import analyze_text, searchable_heading, tokens_for_spans

revision = "0007_s06_hybrid_search"
down_revision = "0006_s05_search_rag"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None

FTS_CONTROL_DOCUMENT = "wenglish wпривет tcsharp tdotnet"
FTS_CONTROL_EXPECTED_LEXEMES = {"wenglish", "wпривет", "tcsharp", "tdotnet"}
FTS_CONTROL_QUERY_TERMS = ["wenglish", "tcsharp"]
FTS_CONTROL_QUERY_EXPECTED = "'wenglish' | 'tcsharp'"
FTS_CONTROL_NEGATIVE_TERMS = ["wmissing"]


def validate_fts_contract(bind: sa.Connection) -> None:
    encoding = bind.execute(sa.text("SELECT current_setting('server_encoding')")).scalar_one()
    if encoding != "UTF8":
        raise RuntimeError("S06 requires PostgreSQL UTF8 database encoding")
    lexemes = set(
        bind.execute(
            sa.text("SELECT tsvector_to_array(to_tsvector('simple'::regconfig, :doc))"),
            {"doc": FTS_CONTROL_DOCUMENT},
        ).scalar_one()
    )
    if lexemes != FTS_CONTROL_EXPECTED_LEXEMES:
        raise RuntimeError("S06 FTS contract failed for control document")
    query_text = bind.execute(
        sa.text(
            "SELECT to_tsquery('simple'::regconfig, "
            "array_to_string(ARRAY(SELECT unnest(CAST(:terms AS text[]))), ' | '))::text"
        ),
        {"terms": FTS_CONTROL_QUERY_TERMS},
    ).scalar_one()
    if query_text != FTS_CONTROL_QUERY_EXPECTED:
        raise RuntimeError("S06 FTS contract failed for control query")
    positive = bind.execute(
        sa.text(
            "SELECT to_tsvector('simple'::regconfig, :doc) @@ "
            "to_tsquery('simple'::regconfig, "
            "array_to_string(ARRAY(SELECT unnest(CAST(:terms AS text[]))), ' | '))"
        ),
        {"doc": FTS_CONTROL_DOCUMENT, "terms": FTS_CONTROL_QUERY_TERMS},
    ).scalar_one()
    if positive is not True:
        raise RuntimeError("S06 FTS contract failed for positive control query")
    negative = bind.execute(
        sa.text(
            "SELECT to_tsvector('simple'::regconfig, :doc) @@ "
            "to_tsquery('simple'::regconfig, "
            "array_to_string(ARRAY(SELECT unnest(CAST(:terms AS text[]))), ' | '))"
        ),
        {"doc": FTS_CONTROL_DOCUMENT, "terms": FTS_CONTROL_NEGATIVE_TERMS},
    ).scalar_one()
    if negative is not False:
        raise RuntimeError("S06 FTS contract failed for negative control query")


def _backfill_lexical(bind: sa.Connection) -> None:
    versions = list(
        bind.execute(
            sa.text(
                "SELECT DISTINCT c.source_version_id AS version_id, "
                "sv.workspace_id AS workspace_id, sv.content_hash AS content_hash "
                "FROM chunks c "
                "JOIN source_versions sv ON sv.id = c.source_version_id "
                "JOIN contents ct ON ct.workspace_id = sv.workspace_id "
                "AND ct.content_hash = sv.content_hash "
                "ORDER BY c.source_version_id"
            )
        ).mappings()
    )
    for version in versions:
        normalized_text = bind.execute(
            sa.text(
                "SELECT normalized_text FROM contents "
                "WHERE workspace_id = :workspace_id AND content_hash = :content_hash"
            ),
            {
                "workspace_id": version["workspace_id"],
                "content_hash": version["content_hash"],
            },
        ).scalar_one()
        source_spans, _ = analyze_text(str(normalized_text))
        chunk_rows = list(
            bind.execute(
                sa.text(
                    "SELECT id, heading, char_start, char_end FROM chunks "
                    "WHERE source_version_id = :version_id ORDER BY id"
                ),
                {"version_id": version["version_id"]},
            ).mappings()
        )
        for row in chunk_rows:
            heading_text = searchable_heading(row["heading"])
            heading_spans, _ = analyze_text(heading_text) if heading_text else ([], 0)
            char_start = int(row["char_start"])
            char_end = int(row["char_end"])
            body_spans = [
                span for span in source_spans if span.start >= char_start and span.end <= char_end
            ]
            tokens = tokens_for_spans(heading_spans) + tokens_for_spans(body_spans)
            payload = {
                "heading": [span.as_dict() for span in heading_spans],
                "body": [span.as_dict() for span in body_spans],
            }
            bind.execute(
                sa.text(
                    "UPDATE chunks SET lexical_text = :lexical_text, "
                    "lexical_spans = CAST(:lexical_spans AS jsonb) WHERE id = :id"
                ),
                {
                    "id": row["id"],
                    "lexical_text": " ".join(tokens),
                    "lexical_spans": json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
                },
            )
        del source_spans


def upgrade() -> None:
    bind = op.get_bind()
    validate_fts_contract(bind)
    op.add_column(
        "chunks",
        sa.Column(
            "lexical_text",
            sa.Text(),
            nullable=False,
            server_default=sa.text("''"),
        ),
    )
    op.add_column(
        "chunks",
        sa.Column(
            "lexical_spans",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
    )
    op.execute("ALTER TABLE chunks DISABLE TRIGGER trg_chunks_guard")
    try:
        _backfill_lexical(bind)
    finally:
        op.execute("ALTER TABLE chunks ENABLE TRIGGER trg_chunks_guard")
    op.execute(
        "CREATE INDEX ix_chunks_fts_simple ON chunks USING gin "
        "(to_tsvector('simple'::regconfig, lexical_text))"
    )
    op.create_index("ix_chunks_workspace_slice", "chunks", ["workspace_id", "chunk_slice_id"])
    op.add_column(
        "question_runs",
        sa.Column(
            "retrieval_strategy",
            sa.Text(),
            nullable=False,
            server_default=sa.text("'vector'"),
        ),
    )
    op.add_column(
        "question_runs",
        sa.Column(
            "reranker",
            sa.Text(),
            nullable=False,
            server_default=sa.text("'none'"),
        ),
    )
    op.create_check_constraint(
        "ck_question_runs_retrieval_strategy",
        "question_runs",
        "retrieval_strategy IN ('vector','lexical','hybrid')",
    )
    op.create_check_constraint(
        "ck_question_runs_reranker",
        "question_runs",
        "reranker IN ('none','local-coverage-v1')",
    )


def downgrade() -> None:
    bind = op.get_bind()
    op.execute(
        "LOCK TABLE question_runs, chunks, ingestion_jobs, index_generations "
        "IN ACCESS EXCLUSIVE MODE"
    )
    if (
        bind.execute(
            sa.text(
                "SELECT 1 FROM question_runs "
                "WHERE retrieval_strategy <> 'vector' OR reranker <> 'none' LIMIT 1"
            )
        ).scalar_one_or_none()
        is not None
    ):
        raise RuntimeError("Cannot downgrade S06 with non-default question policies")
    if (
        bind.execute(
            sa.text(
                "SELECT 1 FROM ingestion_jobs "
                "WHERE stage IN ('queued','parsing','chunking','embedding') "
                "AND index_config->>'chunker_revision' = 'paragraph-heading-v2' LIMIT 1"
            )
        ).scalar_one_or_none()
        is not None
    ):
        raise RuntimeError("Cannot downgrade S06 with active v2 ingestion jobs")
    if (
        bind.execute(
            sa.text(
                "SELECT 1 FROM index_generations "
                "WHERE stage IN ('queued','chunking','embedding') "
                "AND chunker_revision = 'paragraph-heading-v2' LIMIT 1"
            )
        ).scalar_one_or_none()
        is not None
    ):
        raise RuntimeError("Cannot downgrade S06 with active v2 index generations")
    op.drop_constraint("ck_question_runs_reranker", "question_runs", type_="check")
    op.drop_constraint("ck_question_runs_retrieval_strategy", "question_runs", type_="check")
    op.drop_column("question_runs", "reranker")
    op.drop_column("question_runs", "retrieval_strategy")
    op.drop_index("ix_chunks_workspace_slice", table_name="chunks")
    op.drop_index("ix_chunks_fts_simple", table_name="chunks")
    op.drop_column("chunks", "lexical_spans")
    op.drop_column("chunks", "lexical_text")
