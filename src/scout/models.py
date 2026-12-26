from datetime import date, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Float,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    PrimaryKeyConstraint,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from scout.corpus.ids import DEMO_WORKSPACE_ID, LOCAL_OWNER_ID
from scout.vector import Vector

DEMO_WORKSPACE_ID_SQL = str(DEMO_WORKSPACE_ID)


class Base(DeclarativeBase):
    pass


class Workspace(Base):
    __tablename__ = "workspaces"
    __table_args__ = (
        UniqueConstraint("id", "owner_id", name="uq_workspaces_id_owner"),
        CheckConstraint(
            f"((id = '{DEMO_WORKSPACE_ID_SQL}' AND template = 'demo') OR "
            f"(id <> '{DEMO_WORKSPACE_ID_SQL}' AND "
            "template IN ('career_intelligence', 'custom')))",
            name="ck_workspaces_demo_template_binding",
        ),
    )

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    owner_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False, index=True)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    template: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class Content(Base):
    __tablename__ = "contents"
    __table_args__ = (
        CheckConstraint("length(content_hash) = 64", name="ck_contents_hash_len"),
        CheckConstraint(
            "length(normalized_text) BETWEEN 1 AND 300000",
            name="ck_contents_text_len",
        ),
    )

    workspace_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="CASCADE"),
        primary_key=True,
    )
    content_hash: Mapped[str] = mapped_column(Text, primary_key=True)
    normalized_text: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class Source(Base):
    __tablename__ = "sources"
    __table_args__ = (
        UniqueConstraint("workspace_id", "id", name="uq_sources_workspace_id"),
        ForeignKeyConstraint(
            ["workspace_id", "owner_id"],
            ["workspaces.id", "workspaces.owner_id"],
            name="fk_sources_workspace_owner",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "id", "current_version_id"],
            [
                "source_versions.workspace_id",
                "source_versions.source_id",
                "source_versions.id",
            ],
            name="fk_sources_current_version_same_source",
            ondelete="RESTRICT",
            use_alter=True,
        ),
        CheckConstraint(
            "kind IN ('vacancy', 'resume', 'project', 'course', 'note')",
            name="ck_sources_kind",
        ),
        CheckConstraint(
            "deleted_at IS NOT NULL OR title IS NOT NULL",
            name="ck_sources_active_title",
        ),
        Index(
            "uq_sources_workspace_slug",
            "workspace_id",
            "slug",
            unique=True,
            postgresql_where=text("slug IS NOT NULL"),
        ),
        Index("ix_sources_workspace_kind", "workspace_id", "kind"),
        Index("ix_sources_workspace_deleted", "workspace_id", "deleted_at"),
        Index("ix_sources_owner_id", "owner_id"),
    )

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    workspace_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    owner_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    title: Mapped[str | None] = mapped_column(Text, nullable=True)
    source_uri: Mapped[str | None] = mapped_column(Text, nullable=True)
    slug: Mapped[str | None] = mapped_column(Text, nullable=True)
    current_version_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True), nullable=True)
    excluded: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class SourceVersion(Base):
    __tablename__ = "source_versions"
    __table_args__ = (
        UniqueConstraint("source_id", "revision", name="uq_source_versions_source_revision"),
        UniqueConstraint(
            "workspace_id",
            "source_id",
            "id",
            name="uq_source_versions_workspace_source_id",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "source_id"],
            ["sources.workspace_id", "sources.id"],
            name="fk_source_versions_source_same_workspace",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "content_hash"],
            ["contents.workspace_id", "contents.content_hash"],
            name="fk_source_versions_content_same_workspace",
            ondelete="RESTRICT",
        ),
        CheckConstraint("length(content_hash) = 64", name="ck_source_versions_hash_len"),
        CheckConstraint("revision >= 1", name="ck_source_versions_revision"),
        CheckConstraint(
            "jsonb_typeof(metadata) = 'object'",
            name="ck_source_versions_metadata_object",
        ),
        CheckConstraint("origin IN ('synthetic', 'user')", name="ck_source_versions_origin"),
        CheckConstraint(
            "jsonb_typeof(page_map) = 'object'",
            name="ck_source_versions_page_map_object",
        ),
        CheckConstraint("page_count >= 0", name="ck_source_versions_page_count"),
        Index("ix_source_versions_workspace_source", "workspace_id", "source_id"),
        Index("ix_source_versions_workspace_content", "workspace_id", "content_hash"),
        Index(
            "ix_source_versions_original_key",
            "original_key",
            postgresql_where=text("original_key IS NOT NULL"),
        ),
    )

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    workspace_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    source_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    content_hash: Mapped[str] = mapped_column(Text, nullable=False)
    revision: Mapped[int] = mapped_column(Integer, nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    parser_rev: Mapped[str] = mapped_column(Text, nullable=False, default="plain-v1")
    doc_metadata: Mapped[Any] = mapped_column("metadata", JSONB, nullable=False)
    corpus_revision: Mapped[str | None] = mapped_column(Text, nullable=True)
    synthetic: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    origin: Mapped[str] = mapped_column(Text, nullable=False, default="user")
    page_map: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        nullable=False,
        default=lambda: {"schema": "scout-page-map-v1", "page_count": 0, "pages": []},
        server_default=text('\'{"schema":"scout-page-map-v1","page_count": 0,"pages":[]}\'::jsonb'),
    )
    page_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default=text("0"),
    )
    original_key: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class IngestionJob(Base):
    __tablename__ = "ingestion_jobs"
    __table_args__ = (
        UniqueConstraint(
            "owner_id",
            "workspace_id",
            "operation",
            "dedup_key",
            name="uq_ingestion_jobs_idempotency",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "owner_id"],
            ["workspaces.id", "workspaces.owner_id"],
            name="fk_ingestion_jobs_workspace_owner",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "source_id"],
            ["sources.workspace_id", "sources.id"],
            name="fk_ingestion_jobs_source_same_workspace",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "source_id", "base_version_id"],
            [
                "source_versions.workspace_id",
                "source_versions.source_id",
                "source_versions.id",
            ],
            name="fk_ingestion_jobs_base_version_same_source",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "source_id", "result_version_id"],
            [
                "source_versions.workspace_id",
                "source_versions.source_id",
                "source_versions.id",
            ],
            name="fk_ingestion_jobs_result_version_same_source",
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            f"workspace_id <> '{DEMO_WORKSPACE_ID_SQL}'",
            name="ck_ingestion_jobs_personal_only",
        ),
        CheckConstraint(
            "(lease_until IS NOT NULL) = (stage IN ('parsing','chunking','embedding'))",
            name="ck_ingestion_jobs_active_lease",
        ),
        CheckConstraint(
            "stage NOT IN ('parsing','chunking','embedding') OR attempt > 0",
            name="ck_ingestion_jobs_active_attempt",
        ),
        CheckConstraint("claim_epoch >= 0", name="ck_ingestion_jobs_claim_epoch"),
        CheckConstraint(
            "embedding_input_count >= 0",
            name="ck_ingestion_jobs_embedding_input_count",
        ),
        CheckConstraint(
            "jsonb_typeof(index_config) = 'object'",
            name="ck_ingestion_jobs_index_config_object",
        ),
        CheckConstraint(
            "operation IN ('create_source', 'create_version')",
            name="ck_ingestion_jobs_operation",
        ),
        CheckConstraint(
            "input_kind IN ('text', 'upload')",
            name="ck_ingestion_jobs_input_kind",
        ),
        CheckConstraint(
            "file_format IN ('txt', 'md', 'pdf', 'text')",
            name="ck_ingestion_jobs_file_format",
        ),
        CheckConstraint(
            "stage IN ('queued','parsing','chunking','embedding','ready','failed','cancelled')",
            name="ck_ingestion_jobs_stage",
        ),
        CheckConstraint("attempt >= 0", name="ck_ingestion_jobs_attempt_nonnegative"),
        CheckConstraint("attempt <= max_attempts", name="ck_ingestion_jobs_attempt_limit"),
        CheckConstraint("max_attempts >= 1", name="ck_ingestion_jobs_max_attempts"),
        CheckConstraint("length(dedup_key) = 64", name="ck_ingestion_jobs_dedup_key_len"),
        CheckConstraint("length(request_hash) = 64", name="ck_ingestion_jobs_request_hash_len"),
        CheckConstraint(
            "original_sha256 IS NULL OR length(original_sha256) = 64",
            name="ck_ingestion_jobs_original_sha_len",
        ),
        CheckConstraint(
            "original_size IS NULL OR original_size >= 0",
            name="ck_ingestion_jobs_original_size",
        ),
        CheckConstraint(
            "page_count IS NULL OR page_count >= 0",
            name="ck_ingestion_jobs_page_count",
        ),
        CheckConstraint(
            "jsonb_typeof(version_metadata) = 'object'",
            name="ck_ingestion_jobs_version_metadata_object",
        ),
        CheckConstraint(
            "jsonb_typeof(checkpoint) = 'object'",
            name="ck_ingestion_jobs_checkpoint_object",
        ),
        Index("ix_ingestion_jobs_claim", "stage", "lease_until", "created_at", "id"),
        Index("ix_ingestion_jobs_source", "workspace_id", "source_id", "created_at"),
        Index("ix_ingestion_jobs_owner", "owner_id"),
        Index(
            "ix_ingestion_jobs_original_key",
            "original_key",
            postgresql_where=text("original_key IS NOT NULL"),
        ),
    )

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    workspace_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    owner_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    source_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    operation: Mapped[str] = mapped_column(Text, nullable=False)
    dedup_key: Mapped[str] = mapped_column(Text, nullable=False)
    request_hash: Mapped[str] = mapped_column(Text, nullable=False)
    input_kind: Mapped[str] = mapped_column(Text, nullable=False)
    file_format: Mapped[str] = mapped_column(Text, nullable=False)
    original_key: Mapped[str | None] = mapped_column(Text, nullable=True)
    original_sha256: Mapped[str | None] = mapped_column(Text, nullable=True)
    original_size: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    version_title: Mapped[str | None] = mapped_column(Text, nullable=True)
    version_metadata: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        nullable=False,
        default=dict,
        server_default=text("'{}'::jsonb"),
    )
    base_version_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True), nullable=True)
    result_version_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True), nullable=True)
    stage: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        default="queued",
        server_default=text("'queued'"),
    )
    error_code: Mapped[str | None] = mapped_column(Text, nullable=True)
    page_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    attempt: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    max_attempts: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=3,
        server_default=text("3"),
    )
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    lease_renewed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    checkpoint: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        nullable=False,
        default=dict,
        server_default=text("'{}'::jsonb"),
    )
    index_config: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        nullable=False,
        default=dict,
        server_default=text("'{}'::jsonb"),
    )
    claim_epoch: Mapped[int] = mapped_column(
        BigInteger,
        nullable=False,
        default=0,
        server_default=text("0"),
    )
    embedding_input_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default=text("0"),
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ChunkSlice(Base):
    __tablename__ = "chunk_slices"
    __table_args__ = (
        UniqueConstraint(
            "source_version_id",
            "chunker_revision",
            "tokenizer_id",
            "max_tokens",
            "overlap_tokens",
            "normalization",
            name="uq_chunk_slices_version_config",
        ),
        UniqueConstraint(
            "workspace_id",
            "source_id",
            "source_version_id",
            "id",
            name="uq_chunk_slices_ws_source_version_id",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "source_id", "source_version_id"],
            ["source_versions.workspace_id", "source_versions.source_id", "source_versions.id"],
            name="fk_chunk_slices_version_same_source",
            ondelete="CASCADE",
        ),
        CheckConstraint("max_tokens BETWEEN 250 AND 800", name="ck_chunk_slices_max_tokens"),
        CheckConstraint("overlap_tokens BETWEEN 0 AND 60", name="ck_chunk_slices_overlap"),
        CheckConstraint(
            "overlap_tokens < max_tokens",
            name="ck_chunk_slices_overlap_lt_max",
        ),
        CheckConstraint(
            "chunker_revision <> '' AND tokenizer_id <> '' AND normalization <> ''",
            name="ck_chunk_slices_config_text",
        ),
        Index("ix_chunk_slices_version", "workspace_id", "source_version_id"),
    )

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    workspace_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    source_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    source_version_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    chunker_revision: Mapped[str] = mapped_column(Text, nullable=False)
    tokenizer_id: Mapped[str] = mapped_column(Text, nullable=False)
    max_tokens: Mapped[int] = mapped_column(Integer, nullable=False)
    overlap_tokens: Mapped[int] = mapped_column(Integer, nullable=False)
    normalization: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class Chunk(Base):
    __tablename__ = "chunks"
    __table_args__ = (
        UniqueConstraint("chunk_slice_id", "position", name="uq_chunks_slice_position"),
        UniqueConstraint(
            "workspace_id",
            "source_id",
            "source_version_id",
            "chunk_slice_id",
            "id",
            name="uq_chunks_ws_source_version_slice_id",
        ),
        ForeignKeyConstraint(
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
        CheckConstraint("position >= 0", name="ck_chunks_position"),
        CheckConstraint("char_start >= 0", name="ck_chunks_char_start"),
        CheckConstraint("char_end > char_start", name="ck_chunks_char_range"),
        CheckConstraint("token_count > 0", name="ck_chunks_token_count"),
        CheckConstraint("length(normalized_text) > 0", name="ck_chunks_text_nonempty"),
        CheckConstraint("length(content_hash) = 64", name="ck_chunks_hash_len"),
        Index("ix_chunks_version", "workspace_id", "source_version_id"),
        Index("ix_chunks_workspace_content_hash", "workspace_id", "content_hash"),
        Index("ix_chunks_workspace_slice", "workspace_id", "chunk_slice_id"),
    )

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    workspace_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    source_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    source_version_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    chunk_slice_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    heading: Mapped[str | None] = mapped_column(Text, nullable=True)
    page: Mapped[int | None] = mapped_column(Integer, nullable=True)
    char_start: Mapped[int] = mapped_column(Integer, nullable=False)
    char_end: Mapped[int] = mapped_column(Integer, nullable=False)
    token_count: Mapped[int] = mapped_column(Integer, nullable=False)
    normalized_text: Mapped[str] = mapped_column(Text, nullable=False)
    lexical_text: Mapped[str] = mapped_column(
        Text, nullable=False, default="", server_default=text("''")
    )
    lexical_spans: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    content_hash: Mapped[str] = mapped_column(Text, nullable=False)
    parser_rev: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class IndexGeneration(Base):
    __tablename__ = "index_generations"
    __table_args__ = (
        UniqueConstraint(
            "workspace_id",
            "source_version_id",
            "index_config_id",
            name="uq_index_generations_version_config",
        ),
        UniqueConstraint(
            "workspace_id",
            "source_id",
            "source_version_id",
            "id",
            name="uq_index_generations_ws_source_version_id",
        ),
        UniqueConstraint(
            "workspace_id",
            "source_id",
            "source_version_id",
            "chunk_slice_id",
            "id",
            name="uq_index_generations_ws_source_version_slice_id",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "source_id", "source_version_id"],
            ["source_versions.workspace_id", "source_versions.source_id", "source_versions.id"],
            name="fk_index_generations_version_same_source",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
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
        CheckConstraint(
            "stage IN ('queued','chunking','embedding','ready','failed','cancelled')",
            name="ck_index_generations_stage",
        ),
        CheckConstraint(
            "(lease_until IS NOT NULL) = (stage IN ('chunking','embedding') AND attempt > 0)",
            name="ck_index_generations_lease_rule",
        ),
        CheckConstraint(
            "stage <> 'chunking' OR attempt > 0",
            name="ck_index_generations_chunking_attempt",
        ),
        CheckConstraint("attempt >= 0", name="ck_index_generations_attempt_nonnegative"),
        CheckConstraint("attempt <= max_attempts", name="ck_index_generations_attempt_limit"),
        CheckConstraint("max_attempts >= 1", name="ck_index_generations_max_attempts"),
        CheckConstraint("claim_epoch >= 0", name="ck_index_generations_claim_epoch"),
        CheckConstraint("dimension BETWEEN 8 AND 2048", name="ck_index_generations_dimension"),
        CheckConstraint("max_tokens BETWEEN 250 AND 800", name="ck_index_generations_max_tokens"),
        CheckConstraint("overlap_tokens BETWEEN 0 AND 60", name="ck_index_generations_overlap"),
        CheckConstraint(
            "overlap_tokens < max_tokens",
            name="ck_index_generations_overlap_lt_max",
        ),
        CheckConstraint("metric = 'cosine'", name="ck_index_generations_metric"),
        CheckConstraint(
            "embedding_model <> '' AND chunker_revision <> '' AND tokenizer_id <> '' "
            "AND normalization <> ''",
            name="ck_index_generations_config_text",
        ),
        CheckConstraint(
            "jsonb_typeof(checkpoint) = 'object'",
            name="ck_index_generations_checkpoint_object",
        ),
        CheckConstraint("chunk_count >= 0", name="ck_index_generations_chunk_count"),
        CheckConstraint("embedding_count >= 0", name="ck_index_generations_embedding_count"),
        CheckConstraint(
            "model_input_count >= 0",
            name="ck_index_generations_model_input_count",
        ),
        CheckConstraint(
            "stage <> 'ready' OR chunk_slice_id IS NOT NULL",
            name="ck_index_generations_ready_slice",
        ),
        CheckConstraint("length(index_config_id) = 64", name="ck_index_generations_config_id_len"),
        Index("ix_index_generations_claim", "stage", "lease_until", "created_at", "id"),
        Index(
            "ix_index_generations_source_version",
            "workspace_id",
            "source_version_id",
            "created_at",
        ),
        Index("ix_index_generations_owner", "owner_id"),
    )

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    workspace_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    owner_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    source_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    source_version_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    index_config_id: Mapped[str] = mapped_column(Text, nullable=False)
    embedding_model: Mapped[str] = mapped_column(Text, nullable=False)
    dimension: Mapped[int] = mapped_column(Integer, nullable=False)
    metric: Mapped[str] = mapped_column(Text, nullable=False, default="cosine")
    tokenizer_id: Mapped[str] = mapped_column(Text, nullable=False)
    chunker_revision: Mapped[str] = mapped_column(Text, nullable=False)
    max_tokens: Mapped[int] = mapped_column(Integer, nullable=False)
    overlap_tokens: Mapped[int] = mapped_column(Integer, nullable=False)
    normalization: Mapped[str] = mapped_column(Text, nullable=False)
    stage: Mapped[str] = mapped_column(Text, nullable=False, default="queued")
    error_code: Mapped[str | None] = mapped_column(Text, nullable=True)
    attempt: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=3)
    claim_epoch: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    lease_renewed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    checkpoint: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    chunk_slice_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True), nullable=True)
    chunk_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    embedding_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    model_input_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    activate_on_ready: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    expected_active_generation_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True), nullable=True
    )
    expected_activation_revision: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Embedding(Base):
    __tablename__ = "embeddings"
    __table_args__ = (
        UniqueConstraint("index_generation_id", "chunk_id", name="uq_embeddings_generation_chunk"),
        ForeignKeyConstraint(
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
        ForeignKeyConstraint(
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
        Index("ix_embeddings_generation", "index_generation_id"),
        Index("ix_embeddings_chunk", "chunk_id"),
    )

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    workspace_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    source_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    source_version_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    chunk_slice_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    index_generation_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    chunk_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    vector: Mapped[list[float]] = mapped_column(Vector(), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class VersionIndexState(Base):
    __tablename__ = "version_index_state"
    __table_args__ = (
        ForeignKeyConstraint(
            ["workspace_id", "source_id", "source_version_id"],
            ["source_versions.workspace_id", "source_versions.source_id", "source_versions.id"],
            name="fk_version_index_state_version_same_source",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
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
        CheckConstraint("activation_revision >= 1", name="ck_version_index_state_revision"),
    )

    source_version_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    workspace_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    source_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    active_generation_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    activation_revision: Mapped[int] = mapped_column(
        BigInteger, nullable=False, default=1, server_default=text("1")
    )
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class EmbeddingCache(Base):
    __tablename__ = "embedding_cache"
    __table_args__ = (
        UniqueConstraint(
            "workspace_id",
            "embedding_model",
            "dimension",
            "normalization",
            "text_hash",
            name="uq_embedding_cache_key",
        ),
        CheckConstraint("length(text_hash) = 64", name="ck_embedding_cache_hash_len"),
        CheckConstraint("dimension BETWEEN 8 AND 2048", name="ck_embedding_cache_dimension"),
        CheckConstraint(
            "embedding_model <> '' AND normalization <> ''",
            name="ck_embedding_cache_config_text",
        ),
        Index("ix_embedding_cache_workspace", "workspace_id"),
    )

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    workspace_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="CASCADE"),
        nullable=False,
    )
    embedding_model: Mapped[str] = mapped_column(Text, nullable=False)
    dimension: Mapped[int] = mapped_column(Integer, nullable=False)
    normalization: Mapped[str] = mapped_column(Text, nullable=False)
    text_hash: Mapped[str] = mapped_column(Text, nullable=False)
    vector: Mapped[list[float]] = mapped_column(Vector(), nullable=False)
    created_by_job_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("ingestion_jobs.id", ondelete="SET NULL"),
        nullable=True,
    )
    created_by_generation_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("index_generations.id", ondelete="SET NULL"),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    last_used_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class EmbeddingCacheRef(Base):
    __tablename__ = "embedding_cache_refs"
    __table_args__ = (
        CheckConstraint(
            "(job_id IS NOT NULL) <> (generation_id IS NOT NULL)",
            name="ck_embedding_cache_refs_one_owner",
        ),
        Index(
            "uq_embedding_cache_refs_job",
            "cache_id",
            "job_id",
            unique=True,
            postgresql_where=text("job_id IS NOT NULL"),
        ),
        Index(
            "uq_embedding_cache_refs_generation",
            "cache_id",
            "generation_id",
            unique=True,
            postgresql_where=text("generation_id IS NOT NULL"),
        ),
        Index("ix_embedding_cache_refs_job", "job_id"),
        Index("ix_embedding_cache_refs_generation", "generation_id"),
    )

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    cache_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("embedding_cache.id", ondelete="CASCADE"),
        nullable=False,
    )
    job_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("ingestion_jobs.id", ondelete="CASCADE"),
        nullable=True,
    )
    generation_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("index_generations.id", ondelete="CASCADE"),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class IndexRequest(Base):
    __tablename__ = "index_requests"
    __table_args__ = (
        UniqueConstraint(
            "owner_id",
            "workspace_id",
            "operation",
            "dedup_key",
            name="uq_index_requests_idempotency",
        ),
        CheckConstraint("length(dedup_key) = 64", name="ck_index_requests_dedup_key_len"),
        CheckConstraint("length(request_hash) = 64", name="ck_index_requests_request_hash_len"),
        CheckConstraint("operation <> ''", name="ck_index_requests_operation"),
        Index("ix_index_requests_generation", "generation_id"),
    )

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    owner_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    workspace_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    operation: Mapped[str] = mapped_column(Text, nullable=False)
    dedup_key: Mapped[str] = mapped_column(Text, nullable=False)
    request_hash: Mapped[str] = mapped_column(Text, nullable=False)
    generation_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("index_generations.id", ondelete="CASCADE"),
        nullable=False,
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class QuestionRun(Base):
    __tablename__ = "question_runs"
    __table_args__ = (
        UniqueConstraint(
            "owner_id",
            "workspace_id",
            "operation",
            "dedup_key",
            name="uq_question_runs_idempotency",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "owner_id"],
            ["workspaces.id", "workspaces.owner_id"],
            name="fk_question_runs_workspace_owner",
            ondelete="CASCADE",
        ),
        CheckConstraint(
            f"workspace_id <> '{DEMO_WORKSPACE_ID_SQL}'",
            name="ck_question_runs_personal_only",
        ),
        CheckConstraint("operation = 'question'", name="ck_question_runs_operation"),
        CheckConstraint("length(dedup_key) = 64", name="ck_question_runs_dedup_len"),
        CheckConstraint("length(request_hash) = 64", name="ck_question_runs_hash_len"),
        CheckConstraint(
            "live_config_hash IS NULL OR live_config_hash ~ '^[0-9a-f]{64}$'",
            name="ck_question_runs_live_config_hash",
        ),
        CheckConstraint(
            "length(question) BETWEEN 1 AND 2000 AND length(btrim(question)) > 0",
            name="ck_question_runs_question_len",
        ),
        CheckConstraint("jsonb_typeof(filters) = 'object'", name="ck_question_runs_filters_obj"),
        CheckConstraint(
            "jsonb_typeof(retrieval_config) = 'object'",
            name="ck_question_runs_retrieval_obj",
        ),
        CheckConstraint(
            "jsonb_typeof(candidate_ids) = 'array'",
            name="ck_question_runs_candidates_array",
        ),
        CheckConstraint("jsonb_typeof(coverage) = 'object'", name="ck_question_runs_coverage_obj"),
        CheckConstraint(
            "usage IS NULL OR jsonb_typeof(usage) = 'object'",
            name="ck_question_runs_usage_obj",
        ),
        CheckConstraint(
            "jsonb_typeof(missing_evidence) = 'array'",
            name="ck_question_runs_missing_array",
        ),
        CheckConstraint(
            "jsonb_typeof(error_details) = 'array'",
            name="ck_question_runs_error_details_array",
        ),
        CheckConstraint("top_k BETWEEN 1 AND 5", name="ck_question_runs_top_k"),
        CheckConstraint("provider IN ('reference', 'live')", name="ck_question_runs_provider"),
        CheckConstraint(
            "(provider = 'live') = (live_config_hash IS NOT NULL)",
            name="ck_question_runs_live_config_presence",
        ),
        CheckConstraint(
            "model_id <> '' AND length(model_id) <= 200",
            name="ck_question_runs_model_id",
        ),
        CheckConstraint(
            "retrieval_strategy IN ('vector','lexical','hybrid')",
            name="ck_question_runs_retrieval_strategy",
        ),
        CheckConstraint(
            "reranker IN ('none','local-coverage-v1')",
            name="ck_question_runs_reranker",
        ),
        CheckConstraint(
            "status IN ('queued','retrieving','answering','ready','failed')",
            name="ck_question_runs_status",
        ),
        CheckConstraint(
            "outcome IS NULL OR outcome IN ('answered','insufficient_evidence')",
            name="ck_question_runs_outcome",
        ),
        CheckConstraint(
            "(lease_until IS NOT NULL) = (status IN ('retrieving','answering'))",
            name="ck_question_runs_lease_rule",
        ),
        CheckConstraint(
            "status NOT IN ('retrieving','answering') OR attempt > 0",
            name="ck_question_runs_active_attempt",
        ),
        CheckConstraint("attempt >= 0", name="ck_question_runs_attempt"),
        CheckConstraint("max_attempts BETWEEN 1 AND 10", name="ck_question_runs_max_attempts"),
        CheckConstraint("attempt <= max_attempts", name="ck_question_runs_attempt_limit"),
        CheckConstraint("claim_epoch >= 0", name="ck_question_runs_claim_epoch"),
        CheckConstraint(
            "model_call_count BETWEEN 0 AND 2",
            name="ck_question_runs_model_call_count",
        ),
        CheckConstraint(
            "validation_attempts BETWEEN 0 AND 2",
            name="ck_question_runs_validation_attempts",
        ),
        CheckConstraint(
            "status NOT IN ('queued','retrieving','answering') OR "
            "(outcome IS NULL AND completed_at IS NULL AND error_code IS NULL "
            "AND evidence_lost = false)",
            name="ck_question_runs_active_state",
        ),
        CheckConstraint(
            "status <> 'ready' OR (outcome IS NOT NULL AND completed_at IS NOT NULL "
            "AND error_code IS NULL)",
            name="ck_question_runs_ready_state",
        ),
        CheckConstraint(
            "status <> 'failed' OR (error_code IS NOT NULL AND completed_at IS NOT NULL "
            "AND outcome IS NULL AND evidence_lost = false)",
            name="ck_question_runs_failed_state",
        ),
        CheckConstraint(
            "status <> 'queued' OR deadline_at IS NULL",
            name="ck_question_runs_queued_deadline",
        ),
        Index("ix_question_runs_claim", "status", "lease_until", "created_at", "id"),
        Index("ix_question_runs_deadline", "status", "deadline_at"),
        Index("ix_question_runs_workspace", "workspace_id", "created_at"),
        Index("ix_question_runs_owner", "owner_id"),
    )

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    owner_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    workspace_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    operation: Mapped[str] = mapped_column(Text, nullable=False, default="question")
    dedup_key: Mapped[str] = mapped_column(Text, nullable=False)
    request_hash: Mapped[str] = mapped_column(Text, nullable=False)
    question: Mapped[str] = mapped_column(Text, nullable=False)
    filters: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    top_k: Mapped[int] = mapped_column(Integer, nullable=False, default=5)
    provider: Mapped[str] = mapped_column(Text, nullable=False)
    model_id: Mapped[str] = mapped_column(Text, nullable=False)
    live_config_hash: Mapped[str | None] = mapped_column(Text, nullable=True)
    retrieval_strategy: Mapped[str] = mapped_column(
        Text, nullable=False, default="vector", server_default=text("'vector'")
    )
    reranker: Mapped[str] = mapped_column(
        Text, nullable=False, default="none", server_default=text("'none'")
    )
    status: Mapped[str] = mapped_column(Text, nullable=False, default="queued")
    outcome: Mapped[str | None] = mapped_column(Text, nullable=True)
    evidence_lost: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    attempt: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=3)
    claim_epoch: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    lease_renewed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    deadline_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    retrieval_config: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    corpus_revision: Mapped[str | None] = mapped_column(Text, nullable=True)
    candidate_ids: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False, default=list)
    coverage: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    usage: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True), nullable=True)
    missing_evidence: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)
    error_code: Mapped[str | None] = mapped_column(Text, nullable=True)
    error_details: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)
    model_call_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    validation_attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class QuestionRunCall(Base):
    __tablename__ = "question_run_calls"
    __table_args__ = (
        UniqueConstraint("run_id", "call_index", name="uq_question_run_calls_index"),
        UniqueConstraint("run_id", "id", name="uq_question_run_calls_run_id"),
        CheckConstraint("call_index BETWEEN 1 AND 2", name="ck_question_run_calls_index"),
        CheckConstraint(
            "(kind = 'initial' AND call_index = 1) OR (kind = 'repair' AND call_index = 2)",
            name="ck_question_run_calls_kind",
        ),
        CheckConstraint(
            "status IN ('reserved','completed','failed','cancelled','ambiguous')",
            name="ck_question_run_calls_status",
        ),
        CheckConstraint(
            "outcome IS NULL OR outcome IN ('ok','invalid_output','model_timeout',"
            "'model_unavailable','model_rejected','run_timeout','internal_error',"
            "'model_call_ambiguous','model_cost_unknown',"
            "'model_cost_limit_exceeded','not_dispatched')",
            name="ck_question_run_calls_outcome",
        ),
        CheckConstraint(
            "status <> 'reserved' OR (outcome IS NULL AND completed_at IS NULL "
            "AND error_code IS NULL)",
            name="ck_question_run_calls_reserved_state",
        ),
        CheckConstraint(
            "status = 'reserved' OR completed_at IS NOT NULL",
            name="ck_question_run_calls_completed_at",
        ),
        CheckConstraint(
            "status <> 'cancelled' OR (outcome = 'not_dispatched' AND error_code IS NULL "
            "AND input_tokens IS NULL AND output_tokens IS NULL AND cost_estimate IS NULL "
            "AND latency_ms IS NULL)",
            name="ck_question_run_calls_cancelled_state",
        ),
        CheckConstraint(
            "status <> 'completed' OR (outcome IN ('ok','invalid_output',"
            "'model_cost_unknown','model_cost_limit_exceeded') AND completed_at IS NOT NULL)",
            name="ck_question_run_calls_completed_state",
        ),
        CheckConstraint(
            "status <> 'failed' OR (outcome IN ('model_timeout','model_unavailable',"
            "'model_rejected','run_timeout','internal_error') AND error_code IS NOT NULL "
            "AND error_code = outcome AND completed_at IS NOT NULL)",
            name="ck_question_run_calls_failed_state",
        ),
        CheckConstraint(
            "status <> 'ambiguous' OR (outcome = 'model_call_ambiguous' "
            "AND completed_at IS NOT NULL AND input_tokens IS NULL AND output_tokens IS NULL "
            "AND cost_estimate IS NULL)",
            name="ck_question_run_calls_ambiguous_state",
        ),
        CheckConstraint(
            "error_code IS NULL OR length(error_code) <= 64",
            name="ck_question_run_calls_error_code",
        ),
        CheckConstraint(
            "jsonb_typeof(validation_errors) = 'array'",
            name="ck_question_run_calls_errors_array",
        ),
        CheckConstraint(
            "claim_epoch >= 1",
            name="ck_question_run_calls_claim_epoch",
        ),
        CheckConstraint(
            "input_tokens IS NULL OR input_tokens >= 0",
            name="ck_question_run_calls_input_tokens",
        ),
        CheckConstraint(
            "output_tokens IS NULL OR output_tokens >= 0",
            name="ck_question_run_calls_output_tokens",
        ),
        CheckConstraint(
            "cost_estimate IS NULL OR cost_estimate >= 0",
            name="ck_question_run_calls_cost",
        ),
        CheckConstraint(
            "reserved_cost_usd IS NULL OR reserved_cost_usd >= 0",
            name="ck_question_run_calls_reserved_cost",
        ),
        CheckConstraint(
            "latency_ms IS NULL OR latency_ms >= 0",
            name="ck_question_run_calls_latency",
        ),
        Index("ix_question_run_calls_run", "run_id"),
    )

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    run_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("question_runs.id", ondelete="CASCADE"),
        nullable=False,
    )
    call_index: Mapped[int] = mapped_column(Integer, nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    claim_epoch: Mapped[int] = mapped_column(BigInteger, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    outcome: Mapped[str | None] = mapped_column(Text, nullable=True)
    error_code: Mapped[str | None] = mapped_column(Text, nullable=True)
    validation_errors: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)
    input_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    output_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    cost_estimate: Mapped[float | None] = mapped_column(Float, nullable=True)
    reserved_cost_usd: Mapped[float | None] = mapped_column(Float, nullable=True)
    latency_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class RunContextPassage(Base):
    __tablename__ = "run_context_passages"
    __table_args__ = (
        PrimaryKeyConstraint("run_id", "chunk_id", name="pk_run_context_passages"),
        UniqueConstraint("run_id", "selected_position", name="uq_run_context_passages_position"),
        CheckConstraint("selected_position >= 0", name="ck_run_context_passages_position"),
        CheckConstraint("state IN ('proposed','authorized')", name="ck_run_context_passages_state"),
        Index("ix_run_context_passages_source", "source_id"),
        Index("ix_run_context_passages_run", "run_id"),
    )

    run_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("question_runs.id", ondelete="CASCADE"),
        nullable=False,
    )
    chunk_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    source_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    source_version_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    generation_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    selected_position: Mapped[int] = mapped_column(Integer, nullable=False)
    state: Mapped[str] = mapped_column(Text, nullable=False, default="proposed")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class RunClaim(Base):
    __tablename__ = "run_claims"
    __table_args__ = (
        UniqueConstraint("run_id", "position", name="uq_run_claims_position"),
        UniqueConstraint("run_id", "id", name="uq_run_claims_run_id"),
        CheckConstraint("position >= 0", name="ck_run_claims_position"),
        CheckConstraint(
            "status IN ('cited','not_confirmed','evidence_lost')",
            name="ck_run_claims_status",
        ),
        CheckConstraint(
            "(status = 'evidence_lost') = evidence_lost",
            name="ck_run_claims_lost_flag",
        ),
        CheckConstraint(
            "(evidence_lost AND text IS NULL) OR (NOT evidence_lost AND text IS NOT NULL "
            "AND length(text) BETWEEN 1 AND 1000 AND btrim(text) <> '')",
            name="ck_run_claims_text",
        ),
        Index("ix_run_claims_run", "run_id"),
    )

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    run_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("question_runs.id", ondelete="CASCADE"),
        nullable=False,
    )
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    text: Mapped[str | None] = mapped_column(Text, nullable=True)
    evidence_lost: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class RunCitation(Base):
    __tablename__ = "run_citations"
    __table_args__ = (
        UniqueConstraint(
            "run_id",
            "chunk_id",
            "char_start",
            "char_end",
            name="uq_run_citations_span",
        ),
        UniqueConstraint("run_id", "id", name="uq_run_citations_run_id"),
        CheckConstraint("revision >= 1", name="ck_run_citations_revision"),
        CheckConstraint(
            "source_kind IN ('vacancy','resume','project','course','note')",
            name="ck_run_citations_kind",
        ),
        CheckConstraint(
            "evidence_lost OR (quote IS NOT NULL AND length(quote) BETWEEN 1 AND 1000 "
            "AND char_start IS NOT NULL AND char_start >= 0 AND char_end IS NOT NULL "
            "AND char_end > char_start AND content_hash IS NOT NULL "
            "AND content_hash ~ '^[0-9a-f]{64}$' "
            "AND (heading IS NULL OR length(heading) <= 500) "
            "AND (page IS NULL OR page >= 1) AND evidence_lost_at IS NULL)",
            name="ck_run_citations_live_shape",
        ),
        CheckConstraint(
            "NOT evidence_lost OR (quote IS NULL AND char_start IS NULL AND char_end IS NULL "
            "AND content_hash IS NULL AND page IS NULL AND heading IS NULL "
            "AND evidence_lost_at IS NOT NULL)",
            name="ck_run_citations_lost_shape",
        ),
        Index("ix_run_citations_run", "run_id"),
        Index("ix_run_citations_source", "source_id"),
    )

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    run_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("question_runs.id", ondelete="CASCADE"),
        nullable=False,
    )
    chunk_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    source_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    source_version_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    revision: Mapped[int] = mapped_column(Integer, nullable=False)
    source_kind: Mapped[str] = mapped_column(Text, nullable=False)
    quote: Mapped[str | None] = mapped_column(Text, nullable=True)
    char_start: Mapped[int | None] = mapped_column(Integer, nullable=True)
    char_end: Mapped[int | None] = mapped_column(Integer, nullable=True)
    page: Mapped[int | None] = mapped_column(Integer, nullable=True)
    heading: Mapped[str | None] = mapped_column(Text, nullable=True)
    content_hash: Mapped[str | None] = mapped_column(Text, nullable=True)
    evidence_lost: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    evidence_lost_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class RunClaimCitation(Base):
    __tablename__ = "run_claim_citations"
    __table_args__ = (
        PrimaryKeyConstraint("run_id", "claim_id", "citation_id", name="pk_run_claim_citations"),
        ForeignKeyConstraint(
            ["run_id", "claim_id"],
            ["run_claims.run_id", "run_claims.id"],
            name="fk_run_claim_citations_claim",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["run_id", "citation_id"],
            ["run_citations.run_id", "run_citations.id"],
            name="fk_run_claim_citations_citation",
            ondelete="CASCADE",
        ),
        Index("ix_run_claim_citations_citation", "citation_id"),
    )

    run_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    claim_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    citation_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)


class CareerReport(Base):
    __tablename__ = "career_reports"
    __table_args__ = (
        UniqueConstraint("id", "workspace_id", name="uq_career_reports_id_workspace"),
        UniqueConstraint(
            "owner_id",
            "workspace_id",
            "operation",
            "dedup_key",
            name="uq_career_reports_idempotency",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "owner_id"],
            ["workspaces.id", "workspaces.owner_id"],
            name="fk_career_reports_workspace_owner",
            ondelete="CASCADE",
        ),
        CheckConstraint(
            f"workspace_id <> '{DEMO_WORKSPACE_ID_SQL}'",
            name="ck_career_reports_personal_only",
        ),
        CheckConstraint("operation = 'career_report'", name="ck_career_reports_operation"),
        CheckConstraint("length(dedup_key) = 64", name="ck_career_reports_dedup_len"),
        CheckConstraint("length(request_hash) = 64", name="ck_career_reports_request_len"),
        CheckConstraint("jsonb_typeof(filters) = 'object'", name="ck_career_reports_filters_obj"),
        CheckConstraint(
            "dictionary_rev <> '' AND extractor_rev <> '' AND schema_rev <> ''",
            name="ck_career_reports_revisions_text",
        ),
        CheckConstraint(
            "jsonb_typeof(profile_search_config) = 'object'",
            name="ck_career_reports_profile_config_obj",
        ),
        CheckConstraint(
            "matched_sources >= 0 AND matched_unique_documents >= 0 "
            "AND duplicates_removed >= 0 AND valid_unique_documents >= 0 "
            "AND unrecognized_unique_documents >= 0",
            name="ck_career_reports_counts",
        ),
        CheckConstraint(
            "NOT evidence_lost OR evidence_lost_at IS NOT NULL",
            name="ck_career_reports_lost_shape",
        ),
        Index("ix_career_reports_workspace_created", "workspace_id", "created_at", "id"),
        Index("ix_career_reports_owner", "owner_id"),
    )

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    workspace_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    owner_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    operation: Mapped[str] = mapped_column(Text, nullable=False, default="career_report")
    dedup_key: Mapped[str] = mapped_column(Text, nullable=False)
    request_hash: Mapped[str] = mapped_column(Text, nullable=False)
    filters: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    dictionary_rev: Mapped[str] = mapped_column(Text, nullable=False)
    extractor_rev: Mapped[str] = mapped_column(Text, nullable=False)
    schema_rev: Mapped[str] = mapped_column(Text, nullable=False)
    profile_search_config: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict
    )
    matched_sources: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    matched_unique_documents: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    duplicates_removed: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    valid_unique_documents: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    unrecognized_unique_documents: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    evidence_lost: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    evidence_lost_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class CareerReportDocument(Base):
    __tablename__ = "career_report_documents"
    __table_args__ = (
        UniqueConstraint(
            "id",
            "report_id",
            "workspace_id",
            name="uq_career_report_documents_id_report_workspace",
        ),
        ForeignKeyConstraint(
            ["report_id", "workspace_id"],
            ["career_reports.id", "career_reports.workspace_id"],
            name="fk_career_report_documents_report",
            ondelete="CASCADE",
        ),
        CheckConstraint(
            "content_hash IS NULL OR content_hash ~ '^[0-9a-f]{64}$'",
            name="ck_career_report_documents_hash",
        ),
        CheckConstraint(
            "extraction_status IN ('validated','unrecognized','evidence_lost')",
            name="ck_career_report_documents_status",
        ),
        CheckConstraint(
            "work_mode IS NULL OR work_mode IN ('remote','hybrid','onsite','unspecified')",
            name="ck_career_report_documents_work_mode",
        ),
        CheckConstraint(
            "language IS NULL OR language IN ('en','ru','unspecified')",
            name="ck_career_report_documents_language",
        ),
        CheckConstraint(
            "role_source IS NULL OR role_source IN ('text','title','metadata','missing')",
            name="ck_career_report_documents_role_source",
        ),
        CheckConstraint(
            "employer_source IS NULL OR employer_source IN ('text','title','metadata','missing')",
            name="ck_career_report_documents_employer_source",
        ),
        CheckConstraint(
            "work_mode_source IS NULL OR work_mode_source IN ('text','title','metadata','missing')",
            name="ck_career_report_documents_work_mode_source",
        ),
        CheckConstraint(
            "language_source IS NULL OR language_source IN ('text','title','metadata','missing')",
            name="ck_career_report_documents_language_source",
        ),
        CheckConstraint(
            "posted_at_source IS NULL OR posted_at_source IN ('text','title','metadata','missing')",
            name="ck_career_report_documents_posted_source",
        ),
        CheckConstraint(
            "salary_source IS NULL OR salary_source IN ('text','title','metadata','missing')",
            name="ck_career_report_documents_salary_source",
        ),
        CheckConstraint(
            "requirement_lines_total >= 0 AND requirement_lines_recognized >= 0 "
            "AND requirement_lines_recognized <= requirement_lines_total",
            name="ck_career_report_documents_line_counts",
        ),
        CheckConstraint(
            "NOT evidence_lost OR evidence_lost_at IS NOT NULL",
            name="ck_career_report_documents_lost_time",
        ),
        Index(
            "uq_career_report_documents_report_hash",
            "report_id",
            "content_hash",
            unique=True,
            postgresql_where=text("content_hash IS NOT NULL"),
        ),
        Index("ix_career_report_documents_workspace", "workspace_id"),
    )

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    report_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    workspace_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    content_hash: Mapped[str | None] = mapped_column(Text, nullable=True)
    representative_source_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    representative_version_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    representative_revision: Mapped[int] = mapped_column(Integer, nullable=False)
    extraction_status: Mapped[str] = mapped_column(Text, nullable=False)
    unrecognized_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    role: Mapped[str | None] = mapped_column(Text, nullable=True)
    employer: Mapped[str | None] = mapped_column(Text, nullable=True)
    work_mode: Mapped[str | None] = mapped_column(Text, nullable=True)
    language: Mapped[str | None] = mapped_column(Text, nullable=True)
    posted_at: Mapped[date | None] = mapped_column(Date, nullable=True)
    salary_min: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    salary_max: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    salary_currency: Mapped[str | None] = mapped_column(Text, nullable=True)
    role_source: Mapped[str | None] = mapped_column(Text, nullable=True)
    employer_source: Mapped[str | None] = mapped_column(Text, nullable=True)
    work_mode_source: Mapped[str | None] = mapped_column(Text, nullable=True)
    language_source: Mapped[str | None] = mapped_column(Text, nullable=True)
    posted_at_source: Mapped[str | None] = mapped_column(Text, nullable=True)
    salary_source: Mapped[str | None] = mapped_column(Text, nullable=True)
    requirement_lines_total: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    requirement_lines_recognized: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    evidence_lost: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    evidence_lost_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class CareerReportVersion(Base):
    __tablename__ = "career_report_versions"
    __table_args__ = (
        UniqueConstraint("report_id", "source_version_id", name="uq_career_report_versions_src"),
        ForeignKeyConstraint(
            ["report_id", "workspace_id"],
            ["career_reports.id", "career_reports.workspace_id"],
            name="fk_career_report_versions_report",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["document_id", "report_id", "workspace_id"],
            [
                "career_report_documents.id",
                "career_report_documents.report_id",
                "career_report_documents.workspace_id",
            ],
            name="fk_career_report_versions_document",
            ondelete="CASCADE",
        ),
        CheckConstraint("revision >= 1", name="ck_career_report_versions_revision"),
        CheckConstraint(
            "content_hash IS NULL OR content_hash ~ '^[0-9a-f]{64}$'",
            name="ck_career_report_versions_hash",
        ),
        CheckConstraint(
            "NOT evidence_lost OR evidence_lost_at IS NOT NULL",
            name="ck_career_report_versions_lost_time",
        ),
        Index(
            "uq_career_report_versions_representative",
            "document_id",
            unique=True,
            postgresql_where=text("representative AND NOT evidence_lost"),
        ),
        Index("ix_career_report_versions_workspace_source", "workspace_id", "source_id"),
        Index("ix_career_report_versions_report", "report_id"),
    )

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    report_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    workspace_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    document_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    source_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    source_version_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    source_created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revision: Mapped[int] = mapped_column(Integer, nullable=False)
    content_hash: Mapped[str | None] = mapped_column(Text, nullable=True)
    representative: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    evidence_lost: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    evidence_lost_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class CareerReportRequirement(Base):
    __tablename__ = "career_report_requirements"
    __table_args__ = (
        UniqueConstraint("document_id", "skill_id", name="uq_career_report_requirements_skill"),
        UniqueConstraint(
            "id",
            "report_id",
            "workspace_id",
            name="uq_career_report_requirements_id_report_workspace",
        ),
        ForeignKeyConstraint(
            ["report_id", "workspace_id"],
            ["career_reports.id", "career_reports.workspace_id"],
            name="fk_career_report_requirements_report",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["document_id", "report_id", "workspace_id"],
            [
                "career_report_documents.id",
                "career_report_documents.report_id",
                "career_report_documents.workspace_id",
            ],
            name="fk_career_report_requirements_document",
            ondelete="CASCADE",
        ),
        CheckConstraint(
            "extracted_priority IS NULL OR extracted_priority IN "
            "('required','preferred','ambiguous')",
            name="ck_career_report_requirements_extracted_priority",
        ),
        CheckConstraint(
            "extracted_level IN ('basic','working','strong','unspecified')",
            name="ck_career_report_requirements_extracted_level",
        ),
        CheckConstraint(
            "reviewer_value IS NULL OR reviewer_value IN ('required','preferred','ambiguous')",
            name="ck_career_report_requirements_reviewer_value",
        ),
        CheckConstraint(
            "effective_priority IS NULL OR effective_priority IN "
            "('required','preferred','ambiguous')",
            name="ck_career_report_requirements_effective_priority",
        ),
        CheckConstraint(
            "(alternative_only AND (extracted_priority IS NULL OR review_required)) "
            "OR (NOT alternative_only AND extracted_priority IS NOT NULL) "
            "OR review_required",
            name="ck_career_report_requirements_alternative_shape",
        ),
        CheckConstraint(
            "(reviewer_value IS NULL AND applied_override_version IS NULL "
            "AND expected_version = 1 AND effective_priority IS NOT DISTINCT FROM "
            "extracted_priority) OR (reviewer_value IS NOT NULL "
            "AND applied_override_version IS NOT NULL AND effective_priority IS NOT NULL "
            "AND applied_override_version = expected_version AND expected_version >= 2 "
            "AND effective_priority = reviewer_value)",
            name="ck_career_report_requirements_override_shape",
        ),
        CheckConstraint(
            "expected_version >= 1",
            name="ck_career_report_requirements_expected_version",
        ),
        CheckConstraint(
            "NOT evidence_lost OR evidence_lost_at IS NOT NULL",
            name="ck_career_report_requirements_lost_time",
        ),
        Index("ix_career_report_requirements_report_skill", "report_id", "skill_id"),
        Index("ix_career_report_requirements_document", "document_id"),
    )

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    report_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    workspace_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    document_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    skill_id: Mapped[str] = mapped_column(Text, nullable=False)
    skill_label: Mapped[str] = mapped_column(Text, nullable=False)
    dictionary_rev: Mapped[str] = mapped_column(Text, nullable=False)
    extracted_priority: Mapped[str | None] = mapped_column(Text, nullable=True)
    extracted_level: Mapped[str] = mapped_column(Text, nullable=False)
    alternative_only: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    priority_conflict: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    review_required: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    reviewer_value: Mapped[str | None] = mapped_column(Text, nullable=True)
    effective_priority: Mapped[str | None] = mapped_column(Text, nullable=True)
    expected_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    applied_override_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    evidence_lost: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    evidence_lost_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class RequirementEvidence(Base):
    __tablename__ = "requirement_evidence"
    __table_args__ = (
        ForeignKeyConstraint(
            ["requirement_id", "report_id", "workspace_id"],
            [
                "career_report_requirements.id",
                "career_report_requirements.report_id",
                "career_report_requirements.workspace_id",
            ],
            name="fk_requirement_evidence_requirement",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["document_id", "report_id", "workspace_id"],
            [
                "career_report_documents.id",
                "career_report_documents.report_id",
                "career_report_documents.workspace_id",
            ],
            name="fk_requirement_evidence_document",
            ondelete="CASCADE",
        ),
        CheckConstraint(
            "priority IN ('required','preferred','ambiguous')",
            name="ck_requirement_evidence_priority",
        ),
        CheckConstraint(
            "level IN ('basic','working','strong','unspecified')",
            name="ck_requirement_evidence_level",
        ),
        CheckConstraint(
            "(group_id IS NULL) = (alternative_index IS NULL)",
            name="ck_requirement_evidence_group_pair",
        ),
        CheckConstraint(
            "NOT evidence_lost OR (quote IS NULL AND char_start IS NULL AND char_end IS NULL "
            "AND match_char_start IS NULL AND match_char_end IS NULL AND page IS NULL "
            "AND heading IS NULL AND content_hash IS NULL AND evidence_lost_at IS NOT NULL)",
            name="ck_requirement_evidence_lost_shape",
        ),
        CheckConstraint(
            "evidence_lost OR (quote IS NOT NULL AND length(quote) BETWEEN 1 AND 1000 "
            "AND char_start IS NOT NULL AND char_start >= 0 AND char_end IS NOT NULL "
            "AND char_end > char_start AND length(quote) = char_end - char_start "
            "AND match_char_start IS NOT NULL AND match_char_end IS NOT NULL "
            "AND match_char_start >= char_start AND match_char_end <= char_end "
            "AND match_char_end > match_char_start "
            "AND content_hash IS NOT NULL AND content_hash ~ '^[0-9a-f]{64}$' "
            "AND (page IS NULL OR page >= 1) "
            "AND (heading IS NULL OR length(heading) <= 500) "
            "AND evidence_lost_at IS NULL)",
            name="ck_requirement_evidence_live_shape",
        ),
        Index("ix_requirement_evidence_requirement", "requirement_id"),
        Index("ix_requirement_evidence_report", "report_id"),
        Index("ix_requirement_evidence_document", "document_id"),
        Index(
            "ix_requirement_evidence_group",
            "group_id",
            postgresql_where=text("group_id IS NOT NULL"),
        ),
    )

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    requirement_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    report_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    workspace_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    document_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    char_start: Mapped[int | None] = mapped_column(Integer, nullable=True)
    char_end: Mapped[int | None] = mapped_column(Integer, nullable=True)
    match_char_start: Mapped[int | None] = mapped_column(Integer, nullable=True)
    match_char_end: Mapped[int | None] = mapped_column(Integer, nullable=True)
    quote: Mapped[str | None] = mapped_column(Text, nullable=True)
    page: Mapped[int | None] = mapped_column(Integer, nullable=True)
    heading: Mapped[str | None] = mapped_column(Text, nullable=True)
    content_hash: Mapped[str | None] = mapped_column(Text, nullable=True)
    priority: Mapped[str] = mapped_column(Text, nullable=False)
    level: Mapped[str] = mapped_column(Text, nullable=False)
    group_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True), nullable=True)
    alternative_index: Mapped[int | None] = mapped_column(Integer, nullable=True)
    review_required: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    evidence_lost: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    evidence_lost_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class RequirementOverride(Base):
    __tablename__ = "requirement_overrides"
    __table_args__ = (
        UniqueConstraint(
            "workspace_id",
            "source_id",
            "content_hash",
            "skill_id",
            "dictionary_rev",
            name="uq_requirement_overrides_key",
        ),
        CheckConstraint(
            "content_hash ~ '^[0-9a-f]{64}$'",
            name="ck_requirement_overrides_hash",
        ),
        CheckConstraint(
            "reviewer_value IN ('required','preferred','ambiguous')",
            name="ck_requirement_overrides_value",
        ),
        CheckConstraint("version >= 2", name="ck_requirement_overrides_version"),
        Index("ix_requirement_overrides_workspace_source", "workspace_id", "source_id"),
    )

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    workspace_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="CASCADE"),
        nullable=False,
    )
    source_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    source_version_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    content_hash: Mapped[str] = mapped_column(Text, nullable=False)
    skill_id: Mapped[str] = mapped_column(Text, nullable=False)
    dictionary_rev: Mapped[str] = mapped_column(Text, nullable=False)
    reviewer_value: Mapped[str] = mapped_column(Text, nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class CareerReportProfileEvidence(Base):
    __tablename__ = "career_report_profile_evidence"
    __table_args__ = (
        ForeignKeyConstraint(
            ["report_id", "workspace_id"],
            ["career_reports.id", "career_reports.workspace_id"],
            name="fk_career_report_profile_evidence_report",
            ondelete="CASCADE",
        ),
        CheckConstraint(
            "source_kind IN ('resume','project','course')",
            name="ck_career_report_profile_evidence_kind",
        ),
        CheckConstraint(
            "classification IN ('resume_experience','project_practice','learning_only',"
            "'negative','intention','unclassified')",
            name="ck_career_report_profile_evidence_classification",
        ),
        CheckConstraint(
            "NOT evidence_lost OR (quote IS NULL AND char_start IS NULL AND char_end IS NULL "
            "AND page IS NULL AND heading IS NULL AND content_hash IS NULL "
            "AND evidence_lost_at IS NOT NULL)",
            name="ck_career_report_profile_evidence_lost_shape",
        ),
        CheckConstraint(
            "evidence_lost OR (quote IS NOT NULL AND length(quote) BETWEEN 1 AND 1000 "
            "AND char_start IS NOT NULL AND char_start >= 0 AND char_end IS NOT NULL "
            "AND char_end > char_start AND length(quote) = char_end - char_start "
            "AND content_hash IS NOT NULL AND content_hash ~ '^[0-9a-f]{64}$' "
            "AND (page IS NULL OR page >= 1) "
            "AND (heading IS NULL OR length(heading) <= 500) "
            "AND evidence_lost_at IS NULL)",
            name="ck_career_report_profile_evidence_live_shape",
        ),
        Index(
            "uq_career_report_profile_evidence_live_span",
            "report_id",
            "skill_id",
            "source_version_id",
            "char_start",
            "char_end",
            unique=True,
            postgresql_where=text("NOT evidence_lost"),
        ),
        Index("ix_career_report_profile_evidence_report_skill", "report_id", "skill_id"),
        Index("ix_career_report_profile_evidence_workspace_source", "workspace_id", "source_id"),
    )

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    report_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    workspace_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    skill_id: Mapped[str] = mapped_column(Text, nullable=False)
    skill_label: Mapped[str] = mapped_column(Text, nullable=False)
    source_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    source_version_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    source_kind: Mapped[str] = mapped_column(Text, nullable=False)
    classification: Mapped[str] = mapped_column(Text, nullable=False)
    char_start: Mapped[int | None] = mapped_column(Integer, nullable=True)
    char_end: Mapped[int | None] = mapped_column(Integer, nullable=True)
    quote: Mapped[str | None] = mapped_column(Text, nullable=True)
    page: Mapped[int | None] = mapped_column(Integer, nullable=True)
    heading: Mapped[str | None] = mapped_column(Text, nullable=True)
    content_hash: Mapped[str | None] = mapped_column(Text, nullable=True)
    evidence_lost: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    evidence_lost_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class StorageCleanup(Base):
    __tablename__ = "storage_cleanup"
    __table_args__ = (
        CheckConstraint("reason <> ''", name="ck_storage_cleanup_reason"),
        CheckConstraint("attempt_count >= 0", name="ck_storage_cleanup_attempt_count"),
        Index("ix_storage_cleanup_due", "next_attempt_at", "object_key"),
    )

    object_key: Mapped[str] = mapped_column(Text, primary_key=True)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    workspace_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True), nullable=True)
    owner_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True), nullable=True)
    attempt_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default=text("0"),
    )
    next_attempt_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    last_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error_type: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


__all__ = [
    "Base",
    "CareerReport",
    "CareerReportDocument",
    "CareerReportProfileEvidence",
    "CareerReportRequirement",
    "CareerReportVersion",
    "Chunk",
    "ChunkSlice",
    "Content",
    "DEMO_WORKSPACE_ID",
    "Embedding",
    "EmbeddingCache",
    "EmbeddingCacheRef",
    "IndexGeneration",
    "IndexRequest",
    "IngestionJob",
    "LOCAL_OWNER_ID",
    "QuestionRun",
    "QuestionRunCall",
    "RequirementEvidence",
    "RequirementOverride",
    "RunCitation",
    "RunClaim",
    "RunClaimCitation",
    "RunContextPassage",
    "Source",
    "SourceVersion",
    "StorageCleanup",
    "VersionIndexState",
    "Workspace",
]
