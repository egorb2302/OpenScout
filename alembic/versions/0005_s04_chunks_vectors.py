import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op
from scout.vector import Vector

revision = "0005_s04_chunks_vectors"
down_revision = "0004_s03_ingestion_jobs"
branch_labels = None
depends_on = None


def _create_chunk_tables() -> None:
    op.create_table(
        "chunk_slices",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("workspace_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("source_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("source_version_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("chunker_revision", sa.Text(), nullable=False),
        sa.Column("tokenizer_id", sa.Text(), nullable=False),
        sa.Column("max_tokens", sa.Integer(), nullable=False),
        sa.Column("overlap_tokens", sa.Integer(), nullable=False),
        sa.Column("normalization", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_chunk_slices"),
        sa.UniqueConstraint(
            "source_version_id",
            "chunker_revision",
            "tokenizer_id",
            "max_tokens",
            "overlap_tokens",
            "normalization",
            name="uq_chunk_slices_version_config",
        ),
        sa.UniqueConstraint(
            "workspace_id",
            "source_id",
            "source_version_id",
            "id",
            name="uq_chunk_slices_ws_source_version_id",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id", "source_id", "source_version_id"],
            ["source_versions.workspace_id", "source_versions.source_id", "source_versions.id"],
            name="fk_chunk_slices_version_same_source",
            ondelete="CASCADE",
        ),
        sa.CheckConstraint("max_tokens BETWEEN 250 AND 800", name="ck_chunk_slices_max_tokens"),
        sa.CheckConstraint("overlap_tokens BETWEEN 0 AND 60", name="ck_chunk_slices_overlap"),
        sa.CheckConstraint("overlap_tokens < max_tokens", name="ck_chunk_slices_overlap_lt_max"),
        sa.CheckConstraint(
            "chunker_revision <> '' AND tokenizer_id <> '' AND normalization <> ''",
            name="ck_chunk_slices_config_text",
        ),
    )
    op.create_index(
        "ix_chunk_slices_version", "chunk_slices", ["workspace_id", "source_version_id"]
    )

    op.create_table(
        "chunks",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("workspace_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("source_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("source_version_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("chunk_slice_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("heading", sa.Text(), nullable=True),
        sa.Column("page", sa.Integer(), nullable=True),
        sa.Column("char_start", sa.Integer(), nullable=False),
        sa.Column("char_end", sa.Integer(), nullable=False),
        sa.Column("token_count", sa.Integer(), nullable=False),
        sa.Column("normalized_text", sa.Text(), nullable=False),
        sa.Column("content_hash", sa.Text(), nullable=False),
        sa.Column("parser_rev", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_chunks"),
        sa.UniqueConstraint("chunk_slice_id", "position", name="uq_chunks_slice_position"),
        sa.UniqueConstraint(
            "workspace_id",
            "source_id",
            "source_version_id",
            "chunk_slice_id",
            "id",
            name="uq_chunks_ws_source_version_slice_id",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id", "source_id", "source_version_id", "chunk_slice_id"],
            [
                "chunk_slices.workspace_id",
                "chunk_slices.source_id",
                "chunk_slices.source_version_id",
                "chunk_slices.id",
            ],
            name="fk_chunks_slice_same_version",
            ondelete="CASCADE",
        ),
        sa.CheckConstraint("position >= 0", name="ck_chunks_position"),
        sa.CheckConstraint("char_start >= 0", name="ck_chunks_char_start"),
        sa.CheckConstraint("char_end > char_start", name="ck_chunks_char_range"),
        sa.CheckConstraint("token_count > 0", name="ck_chunks_token_count"),
        sa.CheckConstraint("length(normalized_text) > 0", name="ck_chunks_text_nonempty"),
        sa.CheckConstraint("length(content_hash) = 64", name="ck_chunks_hash_len"),
    )
    op.create_index("ix_chunks_version", "chunks", ["workspace_id", "source_version_id"])
    op.create_index("ix_chunks_workspace_content_hash", "chunks", ["workspace_id", "content_hash"])


def _create_generation_tables() -> None:
    op.create_table(
        "index_generations",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("workspace_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("owner_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("source_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("source_version_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("index_config_id", sa.Text(), nullable=False),
        sa.Column("embedding_model", sa.Text(), nullable=False),
        sa.Column("dimension", sa.Integer(), nullable=False),
        sa.Column("metric", sa.Text(), nullable=False),
        sa.Column("tokenizer_id", sa.Text(), nullable=False),
        sa.Column("chunker_revision", sa.Text(), nullable=False),
        sa.Column("max_tokens", sa.Integer(), nullable=False),
        sa.Column("overlap_tokens", sa.Integer(), nullable=False),
        sa.Column("normalization", sa.Text(), nullable=False),
        sa.Column("stage", sa.Text(), nullable=False, server_default=sa.text("'queued'")),
        sa.Column("error_code", sa.Text(), nullable=True),
        sa.Column("attempt", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("max_attempts", sa.Integer(), nullable=False, server_default=sa.text("3")),
        sa.Column("claim_epoch", sa.BigInteger(), nullable=False, server_default=sa.text("0")),
        sa.Column("lease_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("lease_renewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "checkpoint",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column("chunk_slice_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("chunk_count", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("embedding_count", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("model_input_count", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column(
            "activate_on_ready",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
        sa.Column("expected_active_generation_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("expected_activation_revision", sa.BigInteger(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id", name="pk_index_generations"),
        sa.UniqueConstraint(
            "workspace_id",
            "source_version_id",
            "index_config_id",
            name="uq_index_generations_version_config",
        ),
        sa.UniqueConstraint(
            "workspace_id",
            "source_id",
            "source_version_id",
            "id",
            name="uq_index_generations_ws_source_version_id",
        ),
        sa.UniqueConstraint(
            "workspace_id",
            "source_id",
            "source_version_id",
            "chunk_slice_id",
            "id",
            name="uq_index_generations_ws_source_version_slice_id",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id", "source_id", "source_version_id"],
            ["source_versions.workspace_id", "source_versions.source_id", "source_versions.id"],
            name="fk_index_generations_version_same_source",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id", "source_id", "source_version_id", "chunk_slice_id"],
            [
                "chunk_slices.workspace_id",
                "chunk_slices.source_id",
                "chunk_slices.source_version_id",
                "chunk_slices.id",
            ],
            name="fk_index_generations_chunk_slice_same_version",
            ondelete="CASCADE",
        ),
        sa.CheckConstraint(
            "stage IN ('queued','chunking','embedding','ready','failed','cancelled')",
            name="ck_index_generations_stage",
        ),
        sa.CheckConstraint(
            "(lease_until IS NOT NULL) = (stage IN ('chunking','embedding') AND attempt > 0)",
            name="ck_index_generations_lease_rule",
        ),
        sa.CheckConstraint(
            "stage <> 'chunking' OR attempt > 0",
            name="ck_index_generations_chunking_attempt",
        ),
        sa.CheckConstraint("attempt >= 0", name="ck_index_generations_attempt_nonnegative"),
        sa.CheckConstraint("attempt <= max_attempts", name="ck_index_generations_attempt_limit"),
        sa.CheckConstraint("max_attempts >= 1", name="ck_index_generations_max_attempts"),
        sa.CheckConstraint("claim_epoch >= 0", name="ck_index_generations_claim_epoch"),
        sa.CheckConstraint("dimension BETWEEN 8 AND 2048", name="ck_index_generations_dimension"),
        sa.CheckConstraint(
            "max_tokens BETWEEN 250 AND 800", name="ck_index_generations_max_tokens"
        ),
        sa.CheckConstraint("overlap_tokens BETWEEN 0 AND 60", name="ck_index_generations_overlap"),
        sa.CheckConstraint(
            "overlap_tokens < max_tokens", name="ck_index_generations_overlap_lt_max"
        ),
        sa.CheckConstraint("metric = 'cosine'", name="ck_index_generations_metric"),
        sa.CheckConstraint(
            "embedding_model <> '' AND chunker_revision <> '' AND tokenizer_id <> '' "
            "AND normalization <> ''",
            name="ck_index_generations_config_text",
        ),
        sa.CheckConstraint(
            "jsonb_typeof(checkpoint) = 'object'",
            name="ck_index_generations_checkpoint_object",
        ),
        sa.CheckConstraint("chunk_count >= 0", name="ck_index_generations_chunk_count"),
        sa.CheckConstraint("embedding_count >= 0", name="ck_index_generations_embedding_count"),
        sa.CheckConstraint("model_input_count >= 0", name="ck_index_generations_model_input_count"),
        sa.CheckConstraint(
            "stage <> 'ready' OR chunk_slice_id IS NOT NULL",
            name="ck_index_generations_ready_slice",
        ),
        sa.CheckConstraint(
            "length(index_config_id) = 64", name="ck_index_generations_config_id_len"
        ),
    )
    op.create_index(
        "ix_index_generations_claim",
        "index_generations",
        ["stage", "lease_until", "created_at", "id"],
    )
    op.create_index(
        "ix_index_generations_source_version",
        "index_generations",
        ["workspace_id", "source_version_id", "created_at"],
    )
    op.create_index("ix_index_generations_owner", "index_generations", ["owner_id"])

    op.create_table(
        "embeddings",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("workspace_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("source_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("source_version_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("chunk_slice_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("index_generation_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("chunk_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("vector", Vector(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_embeddings"),
        sa.UniqueConstraint(
            "index_generation_id", "chunk_id", name="uq_embeddings_generation_chunk"
        ),
        sa.ForeignKeyConstraint(
            [
                "workspace_id",
                "source_id",
                "source_version_id",
                "chunk_slice_id",
                "index_generation_id",
            ],
            [
                "index_generations.workspace_id",
                "index_generations.source_id",
                "index_generations.source_version_id",
                "index_generations.chunk_slice_id",
                "index_generations.id",
            ],
            name="fk_embeddings_generation_slice",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id", "source_id", "source_version_id", "chunk_slice_id", "chunk_id"],
            [
                "chunks.workspace_id",
                "chunks.source_id",
                "chunks.source_version_id",
                "chunks.chunk_slice_id",
                "chunks.id",
            ],
            name="fk_embeddings_chunk_slice",
            ondelete="CASCADE",
        ),
    )
    op.create_index("ix_embeddings_generation", "embeddings", ["index_generation_id"])
    op.create_index("ix_embeddings_chunk", "embeddings", ["chunk_id"])

    op.create_table(
        "version_index_state",
        sa.Column("source_version_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("workspace_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("source_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("active_generation_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column(
            "activation_revision",
            sa.BigInteger(),
            nullable=False,
            server_default=sa.text("1"),
        ),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("source_version_id", name="pk_version_index_state"),
        sa.ForeignKeyConstraint(
            ["workspace_id", "source_id", "source_version_id"],
            ["source_versions.workspace_id", "source_versions.source_id", "source_versions.id"],
            name="fk_version_index_state_version_same_source",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id", "source_id", "source_version_id", "active_generation_id"],
            [
                "index_generations.workspace_id",
                "index_generations.source_id",
                "index_generations.source_version_id",
                "index_generations.id",
            ],
            name="fk_version_index_state_active_generation",
            ondelete="CASCADE",
        ),
        sa.CheckConstraint("activation_revision >= 1", name="ck_version_index_state_revision"),
    )

    op.create_table(
        "embedding_cache",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("workspace_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("embedding_model", sa.Text(), nullable=False),
        sa.Column("dimension", sa.Integer(), nullable=False),
        sa.Column("normalization", sa.Text(), nullable=False),
        sa.Column("text_hash", sa.Text(), nullable=False),
        sa.Column("vector", Vector(), nullable=False),
        sa.Column("created_by_job_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("created_by_generation_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_embedding_cache"),
        sa.UniqueConstraint(
            "workspace_id",
            "embedding_model",
            "dimension",
            "normalization",
            "text_hash",
            name="uq_embedding_cache_key",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name="fk_embedding_cache_workspace",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_job_id"],
            ["ingestion_jobs.id"],
            name="fk_embedding_cache_job",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_generation_id"],
            ["index_generations.id"],
            name="fk_embedding_cache_generation",
            ondelete="SET NULL",
        ),
        sa.CheckConstraint("length(text_hash) = 64", name="ck_embedding_cache_hash_len"),
        sa.CheckConstraint("dimension BETWEEN 8 AND 2048", name="ck_embedding_cache_dimension"),
        sa.CheckConstraint(
            "embedding_model <> '' AND normalization <> ''",
            name="ck_embedding_cache_config_text",
        ),
    )
    op.create_index("ix_embedding_cache_workspace", "embedding_cache", ["workspace_id"])

    op.create_table(
        "embedding_cache_refs",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("cache_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("job_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("generation_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_embedding_cache_refs"),
        sa.ForeignKeyConstraint(
            ["cache_id"],
            ["embedding_cache.id"],
            name="fk_embedding_cache_refs_cache",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["job_id"],
            ["ingestion_jobs.id"],
            name="fk_embedding_cache_refs_job",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["generation_id"],
            ["index_generations.id"],
            name="fk_embedding_cache_refs_generation",
            ondelete="CASCADE",
        ),
        sa.CheckConstraint(
            "(job_id IS NOT NULL) <> (generation_id IS NOT NULL)",
            name="ck_embedding_cache_refs_one_owner",
        ),
    )
    op.create_index(
        "uq_embedding_cache_refs_job",
        "embedding_cache_refs",
        ["cache_id", "job_id"],
        unique=True,
        postgresql_where=sa.text("job_id IS NOT NULL"),
    )
    op.create_index(
        "uq_embedding_cache_refs_generation",
        "embedding_cache_refs",
        ["cache_id", "generation_id"],
        unique=True,
        postgresql_where=sa.text("generation_id IS NOT NULL"),
    )
    op.create_index("ix_embedding_cache_refs_job", "embedding_cache_refs", ["job_id"])
    op.create_index("ix_embedding_cache_refs_generation", "embedding_cache_refs", ["generation_id"])

    op.create_table(
        "index_requests",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("owner_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("workspace_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("operation", sa.Text(), nullable=False),
        sa.Column("dedup_key", sa.Text(), nullable=False),
        sa.Column("request_hash", sa.Text(), nullable=False),
        sa.Column("generation_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_index_requests"),
        sa.UniqueConstraint(
            "owner_id",
            "workspace_id",
            "operation",
            "dedup_key",
            name="uq_index_requests_idempotency",
        ),
        sa.ForeignKeyConstraint(
            ["generation_id"],
            ["index_generations.id"],
            name="fk_index_requests_generation",
            ondelete="CASCADE",
        ),
        sa.CheckConstraint("length(dedup_key) = 64", name="ck_index_requests_dedup_key_len"),
        sa.CheckConstraint("length(request_hash) = 64", name="ck_index_requests_request_hash_len"),
        sa.CheckConstraint("operation <> ''", name="ck_index_requests_operation"),
    )
    op.create_index("ix_index_requests_generation", "index_requests", ["generation_id"])


def _alter_ingestion_jobs() -> None:
    op.add_column(
        "ingestion_jobs",
        sa.Column(
            "index_config",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
    )
    op.add_column(
        "ingestion_jobs",
        sa.Column("claim_epoch", sa.BigInteger(), nullable=False, server_default=sa.text("0")),
    )
    op.add_column(
        "ingestion_jobs",
        sa.Column(
            "embedding_input_count",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("0"),
        ),
    )
    op.drop_constraint("ck_ingestion_jobs_parsing_lease", "ingestion_jobs", type_="check")
    op.drop_constraint("ck_ingestion_jobs_parsing_attempt", "ingestion_jobs", type_="check")
    op.create_check_constraint(
        "ck_ingestion_jobs_active_lease",
        "ingestion_jobs",
        "(lease_until IS NOT NULL) = (stage IN ('parsing','chunking','embedding'))",
    )
    op.create_check_constraint(
        "ck_ingestion_jobs_active_attempt",
        "ingestion_jobs",
        "stage NOT IN ('parsing','chunking','embedding') OR attempt > 0",
    )
    op.create_check_constraint(
        "ck_ingestion_jobs_claim_epoch", "ingestion_jobs", "claim_epoch >= 0"
    )
    op.create_check_constraint(
        "ck_ingestion_jobs_embedding_input_count",
        "ingestion_jobs",
        "embedding_input_count >= 0",
    )
    op.create_check_constraint(
        "ck_ingestion_jobs_index_config_object",
        "ingestion_jobs",
        "jsonb_typeof(index_config) = 'object'",
    )


def _create_triggers() -> None:
    op.execute(
        """
        CREATE OR REPLACE FUNCTION chunk_slices_guard() RETURNS trigger AS $$
        BEGIN
            IF TG_OP = 'UPDATE' THEN
                RAISE EXCEPTION 'chunk_slices rows are immutable';
            END IF;
            IF coalesce(current_setting('scout.allow_version_delete', true), '') <> 'on'
               OR coalesce(current_setting('scout.cleanup_source_id', true), '')
                  <> OLD.source_id::text THEN
                RAISE EXCEPTION 'chunk_slices can only be deleted by source cleanup';
            END IF;
            RETURN OLD;
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_chunk_slices_guard
        BEFORE UPDATE OR DELETE ON chunk_slices
        FOR EACH ROW EXECUTE FUNCTION chunk_slices_guard();
        """
    )
    op.execute(
        """
        CREATE OR REPLACE FUNCTION chunks_guard() RETURNS trigger AS $$
        BEGIN
            IF TG_OP = 'UPDATE' THEN
                RAISE EXCEPTION 'chunks rows are immutable';
            END IF;
            IF TG_OP = 'INSERT' THEN
                PERFORM 1 FROM chunk_slices WHERE id = NEW.chunk_slice_id FOR UPDATE;
                IF EXISTS (
                    SELECT 1 FROM index_generations g
                    WHERE g.chunk_slice_id = NEW.chunk_slice_id AND g.stage = 'ready'
                ) THEN
                    RAISE EXCEPTION 'chunks cannot be added to a ready slice';
                END IF;
                RETURN NEW;
            END IF;
            IF coalesce(current_setting('scout.allow_version_delete', true), '') <> 'on'
               OR coalesce(current_setting('scout.cleanup_source_id', true), '')
                  <> OLD.source_id::text THEN
                RAISE EXCEPTION 'chunks can only be deleted by source cleanup';
            END IF;
            RETURN OLD;
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_chunks_guard
        BEFORE INSERT OR UPDATE OR DELETE ON chunks
        FOR EACH ROW EXECUTE FUNCTION chunks_guard();
        """
    )
    op.execute(
        """
        CREATE OR REPLACE FUNCTION index_generations_guard() RETURNS trigger AS $$
        DECLARE
            slice_chunks integer;
            generated_embeddings integer;
            covered_chunks integer;
        BEGIN
            IF TG_OP = 'DELETE' THEN
                IF coalesce(current_setting('scout.allow_version_delete', true), '') <> 'on'
                   OR coalesce(current_setting('scout.cleanup_source_id', true), '')
                      <> OLD.source_id::text THEN
                    RAISE EXCEPTION 'index_generations can only be deleted by source cleanup';
                END IF;
                RETURN OLD;
            END IF;
            IF NEW.expected_active_generation_id IS NOT NULL THEN
                IF NOT EXISTS (
                    SELECT 1 FROM index_generations g
                    WHERE g.id = NEW.expected_active_generation_id
                      AND g.workspace_id = NEW.workspace_id
                      AND g.source_id = NEW.source_id
                      AND g.source_version_id = NEW.source_version_id
                ) THEN
                    RAISE EXCEPTION 'expected active generation must belong to same version';
                END IF;
            END IF;
            IF TG_OP = 'INSERT' THEN
                IF NEW.stage = 'ready' THEN
                    RAISE EXCEPTION 'ready generations must be published via transition';
                END IF;
                RETURN NEW;
            END IF;
            IF NEW.workspace_id <> OLD.workspace_id
               OR NEW.owner_id <> OLD.owner_id
               OR NEW.source_id <> OLD.source_id
               OR NEW.source_version_id <> OLD.source_version_id
               OR NEW.index_config_id <> OLD.index_config_id
               OR NEW.embedding_model <> OLD.embedding_model
               OR NEW.dimension <> OLD.dimension
               OR NEW.metric <> OLD.metric
               OR NEW.tokenizer_id <> OLD.tokenizer_id
               OR NEW.chunker_revision <> OLD.chunker_revision
               OR NEW.max_tokens <> OLD.max_tokens
               OR NEW.overlap_tokens <> OLD.overlap_tokens
               OR NEW.normalization <> OLD.normalization THEN
                RAISE EXCEPTION 'index generation identity and config are immutable';
            END IF;
            IF OLD.stage = 'ready' THEN
                RAISE EXCEPTION 'ready index generation is immutable';
            END IF;
            IF NEW.stage = 'ready' THEN
                IF OLD.stage <> 'embedding' THEN
                    RAISE EXCEPTION 'ready generation must come from embedding stage';
                END IF;
                IF NEW.chunk_slice_id IS NULL OR NEW.chunk_count <= 0 THEN
                    RAISE EXCEPTION 'ready generation must reference a non-empty slice';
                END IF;
                PERFORM 1 FROM chunk_slices WHERE id = NEW.chunk_slice_id FOR UPDATE;
                SELECT count(*) INTO slice_chunks
                FROM chunks WHERE chunk_slice_id = NEW.chunk_slice_id;
                SELECT count(*) INTO generated_embeddings
                FROM embeddings WHERE index_generation_id = NEW.id;
                SELECT count(*) INTO covered_chunks
                FROM embeddings e JOIN chunks c ON c.id = e.chunk_id
                WHERE e.index_generation_id = NEW.id
                  AND c.chunk_slice_id = NEW.chunk_slice_id;
                IF slice_chunks <> NEW.chunk_count
                   OR generated_embeddings <> NEW.embedding_count
                   OR covered_chunks <> NEW.chunk_count
                   OR NEW.embedding_count <> NEW.chunk_count THEN
                    RAISE EXCEPTION 'ready generation completeness check failed';
                END IF;
            END IF;
            RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_index_generations_guard
        BEFORE INSERT OR UPDATE OR DELETE ON index_generations
        FOR EACH ROW EXECUTE FUNCTION index_generations_guard();
        """
    )
    op.execute(
        """
        CREATE OR REPLACE FUNCTION embeddings_guard() RETURNS trigger AS $$
        DECLARE
            generation record;
        BEGIN
            IF TG_OP = 'UPDATE' THEN
                RAISE EXCEPTION 'embeddings rows are immutable';
            END IF;
            IF TG_OP = 'DELETE' THEN
                IF coalesce(current_setting('scout.allow_version_delete', true), '') <> 'on'
                   OR coalesce(current_setting('scout.cleanup_source_id', true), '')
                      <> OLD.source_id::text THEN
                    RAISE EXCEPTION 'embeddings can only be deleted by source cleanup';
                END IF;
                RETURN OLD;
            END IF;
            SELECT dimension, chunk_slice_id, stage INTO generation
            FROM index_generations WHERE id = NEW.index_generation_id;
            IF NOT FOUND THEN
                RAISE EXCEPTION 'embedding generation does not exist';
            END IF;
            IF generation.chunk_slice_id IS NULL
               OR generation.chunk_slice_id <> NEW.chunk_slice_id THEN
                RAISE EXCEPTION 'embedding slice does not match generation';
            END IF;
            IF generation.stage NOT IN ('embedding','ready') THEN
                RAISE EXCEPTION 'embeddings can only be inserted for embedding/ready generation';
            END IF;
            IF vector_dims(NEW.vector) <> generation.dimension THEN
                RAISE EXCEPTION 'embedding dimension mismatch';
            END IF;
            IF vector_norm(NEW.vector) <= 0 THEN
                RAISE EXCEPTION 'embedding vector must be nonzero';
            END IF;
            RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_embeddings_guard
        BEFORE INSERT OR UPDATE OR DELETE ON embeddings
        FOR EACH ROW EXECUTE FUNCTION embeddings_guard();
        """
    )
    op.execute(
        """
        CREATE OR REPLACE FUNCTION version_index_state_guard() RETURNS trigger AS $$
        DECLARE
            generation_stage text;
        BEGIN
            IF TG_OP = 'DELETE' THEN
                IF coalesce(current_setting('scout.allow_version_delete', true), '') <> 'on'
                   OR coalesce(current_setting('scout.cleanup_source_id', true), '')
                      <> OLD.source_id::text THEN
                    RAISE EXCEPTION 'version_index_state can only be deleted by source cleanup';
                END IF;
                RETURN OLD;
            END IF;
            IF TG_OP = 'UPDATE' THEN
                IF NEW.workspace_id <> OLD.workspace_id
                   OR NEW.source_id <> OLD.source_id
                   OR NEW.source_version_id <> OLD.source_version_id THEN
                    RAISE EXCEPTION 'version_index_state identity is immutable';
                END IF;
                IF NEW.activation_revision <= OLD.activation_revision THEN
                    RAISE EXCEPTION 'activation_revision must increase';
                END IF;
            END IF;
            SELECT g.stage INTO generation_stage FROM index_generations g
            WHERE g.id = NEW.active_generation_id
              AND g.workspace_id = NEW.workspace_id
              AND g.source_id = NEW.source_id
              AND g.source_version_id = NEW.source_version_id;
            IF NOT FOUND OR generation_stage <> 'ready' THEN
                RAISE EXCEPTION 'active generation must be ready and belong to version';
            END IF;
            RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_version_index_state_guard
        BEFORE INSERT OR UPDATE OR DELETE ON version_index_state
        FOR EACH ROW EXECUTE FUNCTION version_index_state_guard();
        """
    )
    op.execute(
        """
        CREATE OR REPLACE FUNCTION embedding_cache_guard() RETURNS trigger AS $$
        BEGIN
            IF vector_dims(NEW.vector) <> NEW.dimension THEN
                RAISE EXCEPTION 'embedding cache dimension mismatch';
            END IF;
            IF vector_norm(NEW.vector) <= 0 THEN
                RAISE EXCEPTION 'embedding cache vector must be nonzero';
            END IF;
            RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_embedding_cache_guard
        BEFORE INSERT OR UPDATE ON embedding_cache
        FOR EACH ROW EXECUTE FUNCTION embedding_cache_guard();
        """
    )


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    _create_chunk_tables()
    _create_generation_tables()
    _alter_ingestion_jobs()
    _create_triggers()


def downgrade() -> None:
    conn = op.get_bind()
    conn.execute(
        sa.text(
            "LOCK TABLE ingestion_jobs, chunk_slices, chunks, index_generations, embeddings, "
            "version_index_state, embedding_cache, embedding_cache_refs, index_requests "
            "IN ACCESS EXCLUSIVE MODE"
        )
    )
    row_count = 0
    for table in (
        "chunk_slices",
        "chunks",
        "index_generations",
        "embeddings",
        "version_index_state",
        "embedding_cache",
        "embedding_cache_refs",
        "index_requests",
    ):
        row_count += int(conn.execute(sa.text(f"SELECT count(*) FROM {table}")).scalar_one())
    active_jobs = int(
        conn.execute(
            sa.text("SELECT count(*) FROM ingestion_jobs WHERE stage IN ('chunking','embedding')")
        ).scalar_one()
    )
    if row_count or active_jobs:
        raise RuntimeError(
            "Cannot downgrade S04 while chunks, embeddings, generations, cache or "
            "chunking/embedding jobs exist"
        )
    for trigger, table in (
        ("trg_embedding_cache_guard", "embedding_cache"),
        ("trg_version_index_state_guard", "version_index_state"),
        ("trg_embeddings_guard", "embeddings"),
        ("trg_index_generations_guard", "index_generations"),
        ("trg_chunks_guard", "chunks"),
        ("trg_chunk_slices_guard", "chunk_slices"),
    ):
        op.execute(f"DROP TRIGGER IF EXISTS {trigger} ON {table}")
    for function in (
        "embedding_cache_guard",
        "version_index_state_guard",
        "embeddings_guard",
        "index_generations_guard",
        "chunks_guard",
        "chunk_slices_guard",
    ):
        op.execute(f"DROP FUNCTION IF EXISTS {function}()")
    op.drop_index("ix_index_requests_generation", table_name="index_requests")
    op.drop_table("index_requests")
    op.drop_index("ix_embedding_cache_refs_generation", table_name="embedding_cache_refs")
    op.drop_index("ix_embedding_cache_refs_job", table_name="embedding_cache_refs")
    op.drop_index("uq_embedding_cache_refs_generation", table_name="embedding_cache_refs")
    op.drop_index("uq_embedding_cache_refs_job", table_name="embedding_cache_refs")
    op.drop_table("embedding_cache_refs")
    op.drop_index("ix_embedding_cache_workspace", table_name="embedding_cache")
    op.drop_table("embedding_cache")
    op.drop_table("version_index_state")
    op.drop_index("ix_embeddings_chunk", table_name="embeddings")
    op.drop_index("ix_embeddings_generation", table_name="embeddings")
    op.drop_table("embeddings")
    op.drop_index("ix_index_generations_owner", table_name="index_generations")
    op.drop_index("ix_index_generations_source_version", table_name="index_generations")
    op.drop_index("ix_index_generations_claim", table_name="index_generations")
    op.drop_table("index_generations")
    op.drop_index("ix_chunks_workspace_content_hash", table_name="chunks")
    op.drop_index("ix_chunks_version", table_name="chunks")
    op.drop_table("chunks")
    op.drop_index("ix_chunk_slices_version", table_name="chunk_slices")
    op.drop_table("chunk_slices")
    op.drop_constraint("ck_ingestion_jobs_index_config_object", "ingestion_jobs", type_="check")
    op.drop_constraint("ck_ingestion_jobs_embedding_input_count", "ingestion_jobs", type_="check")
    op.drop_constraint("ck_ingestion_jobs_claim_epoch", "ingestion_jobs", type_="check")
    op.drop_constraint("ck_ingestion_jobs_active_attempt", "ingestion_jobs", type_="check")
    op.drop_constraint("ck_ingestion_jobs_active_lease", "ingestion_jobs", type_="check")
    op.create_check_constraint(
        "ck_ingestion_jobs_parsing_lease",
        "ingestion_jobs",
        "(stage = 'parsing') = (lease_until IS NOT NULL)",
    )
    op.create_check_constraint(
        "ck_ingestion_jobs_parsing_attempt",
        "ingestion_jobs",
        "stage <> 'parsing' OR attempt > 0",
    )
    op.drop_column("ingestion_jobs", "embedding_input_count")
    op.drop_column("ingestion_jobs", "claim_epoch")
    op.drop_column("ingestion_jobs", "index_config")
