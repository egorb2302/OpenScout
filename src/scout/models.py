from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import (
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
        Index("ix_source_versions_workspace_source", "workspace_id", "source_id"),
        Index("ix_source_versions_workspace_content", "workspace_id", "content_hash"),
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
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


__all__ = [
    "Base",
    "Content",
    "DEMO_WORKSPACE_ID",
    "LOCAL_OWNER_ID",
    "Source",
    "SourceVersion",
    "Workspace",
]
