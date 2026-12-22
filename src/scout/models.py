from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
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
    "Source",
    "SourceVersion",
    "StorageCleanup",
    "VersionIndexState",
    "Workspace",
]
