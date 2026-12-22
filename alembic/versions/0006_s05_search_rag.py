from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0006_s05_search_rag"
down_revision = "0005_s04_chunks_vectors"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None

DEMO_WORKSPACE_ID_SQL = "270e6512-9585-5ca6-8403-da3ff8cf5ef9"


def upgrade() -> None:
    _create_question_runs()
    _create_run_calls()
    _create_provenance()
    _create_claims_and_citations()
    _create_triggers()


def _create_question_runs() -> None:
    op.create_table(
        "question_runs",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("owner_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("workspace_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("operation", sa.Text(), nullable=False, server_default=sa.text("'question'")),
        sa.Column("dedup_key", sa.Text(), nullable=False),
        sa.Column("request_hash", sa.Text(), nullable=False),
        sa.Column("question", sa.Text(), nullable=False),
        sa.Column("filters", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("top_k", sa.Integer(), nullable=False),
        sa.Column("provider", sa.Text(), nullable=False),
        sa.Column("model_id", sa.Text(), nullable=False),
        sa.Column("live_config_hash", sa.Text(), nullable=True),
        sa.Column("status", sa.Text(), nullable=False, server_default=sa.text("'queued'")),
        sa.Column("outcome", sa.Text(), nullable=True),
        sa.Column("evidence_lost", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("attempt", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("max_attempts", sa.Integer(), nullable=False, server_default=sa.text("3")),
        sa.Column("claim_epoch", sa.BigInteger(), nullable=False, server_default=sa.text("0")),
        sa.Column("lease_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("lease_renewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("deadline_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("retrieval_config", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("corpus_revision", sa.Text(), nullable=True),
        sa.Column("candidate_ids", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("coverage", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("usage", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("missing_evidence", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("error_code", sa.Text(), nullable=True),
        sa.Column("error_details", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("model_call_count", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("validation_attempts", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id", name="pk_question_runs"),
        sa.UniqueConstraint(
            "owner_id",
            "workspace_id",
            "operation",
            "dedup_key",
            name="uq_question_runs_idempotency",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id", "owner_id"],
            ["workspaces.id", "workspaces.owner_id"],
            name="fk_question_runs_workspace_owner",
            ondelete="CASCADE",
        ),
        sa.CheckConstraint(
            f"workspace_id <> '{DEMO_WORKSPACE_ID_SQL}'",
            name="ck_question_runs_personal_only",
        ),
        sa.CheckConstraint("operation = 'question'", name="ck_question_runs_operation"),
        sa.CheckConstraint("length(dedup_key) = 64", name="ck_question_runs_dedup_len"),
        sa.CheckConstraint("length(request_hash) = 64", name="ck_question_runs_hash_len"),
        sa.CheckConstraint(
            "live_config_hash IS NULL OR live_config_hash ~ '^[0-9a-f]{64}$'",
            name="ck_question_runs_live_config_hash",
        ),
        sa.CheckConstraint(
            "length(question) BETWEEN 1 AND 2000 AND length(btrim(question)) > 0",
            name="ck_question_runs_question_len",
        ),
        sa.CheckConstraint("jsonb_typeof(filters) = 'object'", name="ck_question_runs_filters_obj"),
        sa.CheckConstraint(
            "jsonb_typeof(retrieval_config) = 'object'",
            name="ck_question_runs_retrieval_obj",
        ),
        sa.CheckConstraint(
            "jsonb_typeof(candidate_ids) = 'array'",
            name="ck_question_runs_candidates_array",
        ),
        sa.CheckConstraint(
            "jsonb_typeof(coverage) = 'object'", name="ck_question_runs_coverage_obj"
        ),
        sa.CheckConstraint(
            "usage IS NULL OR jsonb_typeof(usage) = 'object'",
            name="ck_question_runs_usage_obj",
        ),
        sa.CheckConstraint(
            "jsonb_typeof(missing_evidence) = 'array'",
            name="ck_question_runs_missing_array",
        ),
        sa.CheckConstraint(
            "jsonb_typeof(error_details) = 'array'",
            name="ck_question_runs_error_details_array",
        ),
        sa.CheckConstraint("top_k BETWEEN 1 AND 5", name="ck_question_runs_top_k"),
        sa.CheckConstraint("provider IN ('reference', 'live')", name="ck_question_runs_provider"),
        sa.CheckConstraint(
            "(provider = 'live') = (live_config_hash IS NOT NULL)",
            name="ck_question_runs_live_config_presence",
        ),
        sa.CheckConstraint(
            "model_id <> '' AND length(model_id) <= 200",
            name="ck_question_runs_model_id",
        ),
        sa.CheckConstraint(
            "status IN ('queued','retrieving','answering','ready','failed')",
            name="ck_question_runs_status",
        ),
        sa.CheckConstraint(
            "outcome IS NULL OR outcome IN ('answered','insufficient_evidence')",
            name="ck_question_runs_outcome",
        ),
        sa.CheckConstraint(
            "(lease_until IS NOT NULL) = (status IN ('retrieving','answering'))",
            name="ck_question_runs_lease_rule",
        ),
        sa.CheckConstraint(
            "status NOT IN ('retrieving','answering') OR attempt > 0",
            name="ck_question_runs_active_attempt",
        ),
        sa.CheckConstraint("attempt >= 0", name="ck_question_runs_attempt"),
        sa.CheckConstraint("max_attempts BETWEEN 1 AND 10", name="ck_question_runs_max_attempts"),
        sa.CheckConstraint("attempt <= max_attempts", name="ck_question_runs_attempt_limit"),
        sa.CheckConstraint("claim_epoch >= 0", name="ck_question_runs_claim_epoch"),
        sa.CheckConstraint(
            "model_call_count BETWEEN 0 AND 2",
            name="ck_question_runs_model_call_count",
        ),
        sa.CheckConstraint(
            "validation_attempts BETWEEN 0 AND 2",
            name="ck_question_runs_validation_attempts",
        ),
        sa.CheckConstraint(
            "status NOT IN ('queued','retrieving','answering') OR "
            "(outcome IS NULL AND completed_at IS NULL AND error_code IS NULL "
            "AND evidence_lost = false)",
            name="ck_question_runs_active_state",
        ),
        sa.CheckConstraint(
            "status <> 'ready' OR (outcome IS NOT NULL AND completed_at IS NOT NULL "
            "AND error_code IS NULL)",
            name="ck_question_runs_ready_state",
        ),
        sa.CheckConstraint(
            "status <> 'failed' OR (error_code IS NOT NULL AND completed_at IS NOT NULL "
            "AND outcome IS NULL AND evidence_lost = false)",
            name="ck_question_runs_failed_state",
        ),
        sa.CheckConstraint(
            "status <> 'queued' OR deadline_at IS NULL",
            name="ck_question_runs_queued_deadline",
        ),
    )
    op.create_index(
        "ix_question_runs_claim",
        "question_runs",
        ["status", "lease_until", "created_at", "id"],
    )
    op.create_index("ix_question_runs_deadline", "question_runs", ["status", "deadline_at"])
    op.create_index("ix_question_runs_workspace", "question_runs", ["workspace_id", "created_at"])
    op.create_index("ix_question_runs_owner", "question_runs", ["owner_id"])


def _create_run_calls() -> None:
    op.create_table(
        "question_run_calls",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("run_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("call_index", sa.Integer(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("claim_epoch", sa.BigInteger(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("outcome", sa.Text(), nullable=True),
        sa.Column("error_code", sa.Text(), nullable=True),
        sa.Column("validation_errors", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("input_tokens", sa.Integer(), nullable=True),
        sa.Column("output_tokens", sa.Integer(), nullable=True),
        sa.Column("cost_estimate", sa.Float(), nullable=True),
        sa.Column("reserved_cost_usd", sa.Float(), nullable=True),
        sa.Column("latency_ms", sa.Float(), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id", name="pk_question_run_calls"),
        sa.ForeignKeyConstraint(
            ["run_id"],
            ["question_runs.id"],
            name="fk_question_run_calls_run",
            ondelete="CASCADE",
        ),
        sa.UniqueConstraint("run_id", "call_index", name="uq_question_run_calls_index"),
        sa.UniqueConstraint("run_id", "id", name="uq_question_run_calls_run_id"),
        sa.CheckConstraint("call_index BETWEEN 1 AND 2", name="ck_question_run_calls_index"),
        sa.CheckConstraint(
            "(kind = 'initial' AND call_index = 1) OR (kind = 'repair' AND call_index = 2)",
            name="ck_question_run_calls_kind",
        ),
        sa.CheckConstraint(
            "status IN ('reserved','completed','failed','cancelled','ambiguous')",
            name="ck_question_run_calls_status",
        ),
        sa.CheckConstraint(
            "outcome IS NULL OR outcome IN ('ok','invalid_output','model_timeout',"
            "'model_unavailable','model_rejected','run_timeout','internal_error',"
            "'model_call_ambiguous','model_cost_unknown',"
            "'model_cost_limit_exceeded','not_dispatched')",
            name="ck_question_run_calls_outcome",
        ),
        sa.CheckConstraint(
            "status <> 'reserved' OR (outcome IS NULL AND completed_at IS NULL "
            "AND error_code IS NULL)",
            name="ck_question_run_calls_reserved_state",
        ),
        sa.CheckConstraint(
            "status = 'reserved' OR completed_at IS NOT NULL",
            name="ck_question_run_calls_completed_at",
        ),
        sa.CheckConstraint(
            "status <> 'cancelled' OR (outcome = 'not_dispatched' AND error_code IS NULL "
            "AND input_tokens IS NULL AND output_tokens IS NULL AND cost_estimate IS NULL "
            "AND latency_ms IS NULL)",
            name="ck_question_run_calls_cancelled_state",
        ),
        sa.CheckConstraint(
            "status <> 'completed' OR (outcome IN ('ok','invalid_output',"
            "'model_cost_unknown','model_cost_limit_exceeded') AND completed_at IS NOT NULL)",
            name="ck_question_run_calls_completed_state",
        ),
        sa.CheckConstraint(
            "status <> 'failed' OR (outcome IN ('model_timeout','model_unavailable',"
            "'model_rejected','run_timeout','internal_error') AND error_code IS NOT NULL "
            "AND error_code = outcome AND completed_at IS NOT NULL)",
            name="ck_question_run_calls_failed_state",
        ),
        sa.CheckConstraint(
            "status <> 'ambiguous' OR (outcome = 'model_call_ambiguous' "
            "AND completed_at IS NOT NULL AND input_tokens IS NULL AND output_tokens IS NULL "
            "AND cost_estimate IS NULL)",
            name="ck_question_run_calls_ambiguous_state",
        ),
        sa.CheckConstraint(
            "error_code IS NULL OR length(error_code) <= 64",
            name="ck_question_run_calls_error_code",
        ),
        sa.CheckConstraint(
            "jsonb_typeof(validation_errors) = 'array'",
            name="ck_question_run_calls_errors_array",
        ),
        sa.CheckConstraint("claim_epoch >= 1", name="ck_question_run_calls_claim_epoch"),
        sa.CheckConstraint(
            "input_tokens IS NULL OR input_tokens >= 0",
            name="ck_question_run_calls_input_tokens",
        ),
        sa.CheckConstraint(
            "output_tokens IS NULL OR output_tokens >= 0",
            name="ck_question_run_calls_output_tokens",
        ),
        sa.CheckConstraint(
            "cost_estimate IS NULL OR cost_estimate >= 0",
            name="ck_question_run_calls_cost",
        ),
        sa.CheckConstraint(
            "reserved_cost_usd IS NULL OR reserved_cost_usd >= 0",
            name="ck_question_run_calls_reserved_cost",
        ),
        sa.CheckConstraint(
            "latency_ms IS NULL OR latency_ms >= 0",
            name="ck_question_run_calls_latency",
        ),
    )
    op.create_index("ix_question_run_calls_run", "question_run_calls", ["run_id"])


def _create_provenance() -> None:
    op.create_table(
        "run_context_passages",
        sa.Column("run_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("chunk_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("source_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("source_version_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("generation_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("selected_position", sa.Integer(), nullable=False),
        sa.Column("state", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("run_id", "chunk_id", name="pk_run_context_passages"),
        sa.ForeignKeyConstraint(
            ["run_id"],
            ["question_runs.id"],
            name="fk_run_context_passages_run",
            ondelete="CASCADE",
        ),
        sa.UniqueConstraint("run_id", "selected_position", name="uq_run_context_passages_position"),
        sa.CheckConstraint("selected_position >= 0", name="ck_run_context_passages_position"),
        sa.CheckConstraint(
            "state IN ('proposed','authorized')", name="ck_run_context_passages_state"
        ),
    )
    op.create_index("ix_run_context_passages_source", "run_context_passages", ["source_id"])
    op.create_index("ix_run_context_passages_run", "run_context_passages", ["run_id"])


def _create_claims_and_citations() -> None:
    op.create_table(
        "run_claims",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("run_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("text", sa.Text(), nullable=True),
        sa.Column("evidence_lost", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_run_claims"),
        sa.ForeignKeyConstraint(
            ["run_id"],
            ["question_runs.id"],
            name="fk_run_claims_run",
            ondelete="CASCADE",
        ),
        sa.UniqueConstraint("run_id", "position", name="uq_run_claims_position"),
        sa.UniqueConstraint("run_id", "id", name="uq_run_claims_run_id"),
        sa.CheckConstraint("position >= 0", name="ck_run_claims_position"),
        sa.CheckConstraint(
            "status IN ('cited','not_confirmed','evidence_lost')",
            name="ck_run_claims_status",
        ),
        sa.CheckConstraint(
            "(status = 'evidence_lost') = evidence_lost",
            name="ck_run_claims_lost_flag",
        ),
        sa.CheckConstraint(
            "(evidence_lost AND text IS NULL) OR (NOT evidence_lost AND text IS NOT NULL "
            "AND length(text) BETWEEN 1 AND 1000 AND btrim(text) <> '')",
            name="ck_run_claims_text",
        ),
    )
    op.create_index("ix_run_claims_run", "run_claims", ["run_id"])

    op.create_table(
        "run_citations",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("run_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("chunk_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("source_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("source_version_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("source_kind", sa.Text(), nullable=False),
        sa.Column("quote", sa.Text(), nullable=True),
        sa.Column("char_start", sa.Integer(), nullable=True),
        sa.Column("char_end", sa.Integer(), nullable=True),
        sa.Column("page", sa.Integer(), nullable=True),
        sa.Column("heading", sa.Text(), nullable=True),
        sa.Column("content_hash", sa.Text(), nullable=True),
        sa.Column("evidence_lost", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("evidence_lost_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_run_citations"),
        sa.ForeignKeyConstraint(
            ["run_id"],
            ["question_runs.id"],
            name="fk_run_citations_run",
            ondelete="CASCADE",
        ),
        sa.UniqueConstraint(
            "run_id", "chunk_id", "char_start", "char_end", name="uq_run_citations_span"
        ),
        sa.UniqueConstraint("run_id", "id", name="uq_run_citations_run_id"),
        sa.CheckConstraint("revision >= 1", name="ck_run_citations_revision"),
        sa.CheckConstraint(
            "source_kind IN ('vacancy','resume','project','course','note')",
            name="ck_run_citations_kind",
        ),
        sa.CheckConstraint(
            "evidence_lost OR (quote IS NOT NULL AND length(quote) BETWEEN 1 AND 1000 "
            "AND char_start IS NOT NULL AND char_start >= 0 AND char_end IS NOT NULL "
            "AND char_end > char_start AND content_hash IS NOT NULL "
            "AND content_hash ~ '^[0-9a-f]{64}$' "
            "AND (heading IS NULL OR length(heading) <= 500) "
            "AND (page IS NULL OR page >= 1) AND evidence_lost_at IS NULL)",
            name="ck_run_citations_live_shape",
        ),
        sa.CheckConstraint(
            "NOT evidence_lost OR (quote IS NULL AND char_start IS NULL AND char_end IS NULL "
            "AND content_hash IS NULL AND page IS NULL AND heading IS NULL "
            "AND evidence_lost_at IS NOT NULL)",
            name="ck_run_citations_lost_shape",
        ),
    )
    op.create_index("ix_run_citations_run", "run_citations", ["run_id"])
    op.create_index("ix_run_citations_source", "run_citations", ["source_id"])

    op.create_table(
        "run_claim_citations",
        sa.Column("run_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("claim_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("citation_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.PrimaryKeyConstraint("run_id", "claim_id", "citation_id", name="pk_run_claim_citations"),
        sa.ForeignKeyConstraint(
            ["run_id", "claim_id"],
            ["run_claims.run_id", "run_claims.id"],
            name="fk_run_claim_citations_claim",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["run_id", "citation_id"],
            ["run_citations.run_id", "run_citations.id"],
            name="fk_run_claim_citations_citation",
            ondelete="CASCADE",
        ),
    )
    op.create_index("ix_run_claim_citations_citation", "run_claim_citations", ["citation_id"])


def _create_triggers() -> None:
    op.execute(
        """
        CREATE OR REPLACE FUNCTION run_citations_guard() RETURNS trigger AS $$
        BEGIN
            IF TG_OP = 'INSERT' THEN
                IF NEW.evidence_lost THEN
                    IF NEW.quote IS NOT NULL OR NEW.char_start IS NOT NULL
                       OR NEW.char_end IS NOT NULL OR NEW.page IS NOT NULL
                       OR NEW.heading IS NOT NULL OR NEW.content_hash IS NOT NULL
                       OR NEW.evidence_lost_at IS NULL THEN
                        RAISE EXCEPTION 'run_citations lost rows must be already scrubbed';
                    END IF;
                ELSE
                    IF NEW.quote IS NULL OR NEW.char_start IS NULL OR NEW.char_end IS NULL
                       OR NEW.char_end <= NEW.char_start OR NEW.content_hash IS NULL
                       OR NEW.evidence_lost_at IS NOT NULL THEN
                        RAISE EXCEPTION 'run_citations live rows must be complete';
                    END IF;
                END IF;
                RETURN NEW;
            END IF;
            IF OLD.evidence_lost THEN
                IF NEW.evidence_lost AND NEW.quote IS NULL AND NEW.char_start IS NULL
                   AND NEW.char_end IS NULL AND NEW.page IS NULL AND NEW.heading IS NULL
                   AND NEW.content_hash IS NULL AND NEW.evidence_lost_at IS NOT NULL
                   AND NEW.id = OLD.id AND NEW.run_id = OLD.run_id
                   AND NEW.chunk_id = OLD.chunk_id AND NEW.source_id = OLD.source_id
                   AND NEW.source_version_id = OLD.source_version_id
                   AND NEW.revision = OLD.revision AND NEW.source_kind = OLD.source_kind THEN
                    RETURN NEW;
                END IF;
                RAISE EXCEPTION 'run_citations lost evidence cannot be restored or altered';
            END IF;
            IF NEW.evidence_lost THEN
                IF NEW.quote IS NULL AND NEW.char_start IS NULL AND NEW.char_end IS NULL
                   AND NEW.page IS NULL AND NEW.heading IS NULL
                   AND NEW.content_hash IS NULL AND NEW.evidence_lost_at IS NOT NULL
                   AND NEW.id = OLD.id AND NEW.run_id = OLD.run_id
                   AND NEW.chunk_id = OLD.chunk_id AND NEW.source_id = OLD.source_id
                   AND NEW.source_version_id = OLD.source_version_id
                   AND NEW.revision = OLD.revision AND NEW.source_kind = OLD.source_kind THEN
                    RETURN NEW;
                END IF;
                RAISE EXCEPTION 'run_citations loss transition must clear excerpt fields';
            END IF;
            IF NEW.evidence_lost = OLD.evidence_lost AND NEW.quote IS NOT DISTINCT FROM OLD.quote
               AND NEW.char_start IS NOT DISTINCT FROM OLD.char_start
               AND NEW.char_end IS NOT DISTINCT FROM OLD.char_end
               AND NEW.page IS NOT DISTINCT FROM OLD.page
               AND NEW.heading IS NOT DISTINCT FROM OLD.heading
               AND NEW.content_hash IS NOT DISTINCT FROM OLD.content_hash
               AND NEW.evidence_lost_at IS NOT DISTINCT FROM OLD.evidence_lost_at
               AND NEW.id = OLD.id AND NEW.run_id = OLD.run_id
               AND NEW.chunk_id = OLD.chunk_id AND NEW.source_id = OLD.source_id
               AND NEW.source_version_id = OLD.source_version_id
               AND NEW.revision = OLD.revision AND NEW.source_kind = OLD.source_kind THEN
                RETURN NEW;
            END IF;
            RAISE EXCEPTION 'run_citations are immutable except evidence loss';
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        """
        CREATE TRIGGER run_citations_guard
        BEFORE INSERT OR UPDATE ON run_citations
        FOR EACH ROW EXECUTE FUNCTION run_citations_guard();
        """
    )
    op.execute(
        """
        CREATE OR REPLACE FUNCTION run_claims_guard() RETURNS trigger AS $$
        BEGIN
            IF TG_OP = 'INSERT' THEN
                IF NEW.evidence_lost THEN
                    IF NEW.status = 'evidence_lost' AND NEW.text IS NULL THEN
                        RETURN NEW;
                    END IF;
                    RAISE EXCEPTION 'run_claims lost rows must be already scrubbed';
                END IF;
                IF NEW.status <> 'evidence_lost' AND NEW.text IS NOT NULL THEN
                    RETURN NEW;
                END IF;
                RAISE EXCEPTION 'run_claims live rows must carry text';
            END IF;
            IF OLD.evidence_lost THEN
                IF NEW.evidence_lost AND NEW.status = 'evidence_lost' AND NEW.text IS NULL
                   AND NEW.id = OLD.id AND NEW.run_id = OLD.run_id
                   AND NEW.position = OLD.position THEN
                    RETURN NEW;
                END IF;
                RAISE EXCEPTION 'run_claims lost text cannot be restored or altered';
            END IF;
            IF NEW.evidence_lost THEN
                IF NEW.status = 'evidence_lost' AND NEW.text IS NULL
                   AND NEW.id = OLD.id AND NEW.run_id = OLD.run_id
                   AND NEW.position = OLD.position THEN
                    RETURN NEW;
                END IF;
                RAISE EXCEPTION 'run_claims loss transition must clear text';
            END IF;
            IF NEW.status = OLD.status AND NEW.text IS NOT DISTINCT FROM OLD.text
               AND NEW.id = OLD.id AND NEW.run_id = OLD.run_id
               AND NEW.position = OLD.position THEN
                RETURN NEW;
            END IF;
            RAISE EXCEPTION 'run_claims are immutable except evidence loss';
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        """
        CREATE TRIGGER run_claims_guard
        BEFORE INSERT OR UPDATE ON run_claims
        FOR EACH ROW EXECUTE FUNCTION run_claims_guard();
        """
    )
    for table_name in ("question_runs", "run_claims", "run_citations"):
        op.execute(
            f"""
            CREATE OR REPLACE FUNCTION {table_name}_no_delete() RETURNS trigger AS $$
            BEGIN
                IF coalesce(current_setting('scout.allow_run_history_delete', true), '')
                   <> 'on' THEN
                    RAISE EXCEPTION '{table_name} can only be deleted by history cleanup';
                END IF;
                RETURN OLD;
            END;
            $$ LANGUAGE plpgsql;
            CREATE TRIGGER {table_name}_no_delete
            BEFORE DELETE ON {table_name}
            FOR EACH ROW EXECUTE FUNCTION {table_name}_no_delete();
            """
        )


def downgrade() -> None:
    op.execute("LOCK TABLE question_runs IN ACCESS EXCLUSIVE MODE")
    row_count = int(
        op.get_bind().execute(sa.text("SELECT count(*) FROM question_runs")).scalar_one()
    )
    if row_count > 0:
        raise RuntimeError("Cannot downgrade S05 while question runs exist")
    for table_name in ("question_runs", "run_claims", "run_citations"):
        op.execute(f"DROP TRIGGER IF EXISTS {table_name}_no_delete ON {table_name}")
        op.execute(f"DROP FUNCTION IF EXISTS {table_name}_no_delete()")
    op.execute("DROP TRIGGER IF EXISTS run_citations_guard ON run_citations")
    op.execute("DROP TRIGGER IF EXISTS run_claims_guard ON run_claims")
    op.execute("DROP FUNCTION IF EXISTS run_citations_guard()")
    op.execute("DROP FUNCTION IF EXISTS run_claims_guard()")
    op.drop_table("run_claim_citations")
    op.drop_table("run_citations")
    op.drop_table("run_claims")
    op.drop_table("run_context_passages")
    op.drop_table("question_run_calls")
    op.drop_table("question_runs")
