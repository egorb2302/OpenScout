from typing import Any
from uuid import UUID

from sqlalchemy import Boolean, CheckConstraint, Integer, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from scout.corpus.generator import CorpusDocument, DocumentKind


class Base(DeclarativeBase):
    pass


class DemoDocument(Base):
    __tablename__ = "demo_documents"
    __table_args__ = (
        UniqueConstraint("source_id", "revision", name="uq_demo_documents_source_revision"),
        UniqueConstraint("slug", "revision", name="uq_demo_documents_slug_revision"),
        CheckConstraint(
            "kind IN ('vacancy', 'resume', 'project', 'course', 'note')",
            name="ck_demo_documents_kind",
        ),
        CheckConstraint("revision >= 1", name="ck_demo_documents_revision"),
        CheckConstraint("length(content_hash) = 64", name="ck_demo_documents_content_hash_len"),
        CheckConstraint(
            "jsonb_typeof(metadata) = 'object'", name="ck_demo_documents_metadata_object"
        ),
        CheckConstraint("synthetic", name="ck_demo_documents_synthetic"),
        CheckConstraint("origin = 'synthetic'", name="ck_demo_documents_origin"),
    )

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    source_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False, index=True)
    slug: Mapped[str] = mapped_column(Text, nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False, index=True)
    revision: Mapped[int] = mapped_column(Integer, nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    content_hash: Mapped[str] = mapped_column(Text, nullable=False)
    doc_metadata: Mapped[Any] = mapped_column("metadata", JSONB, nullable=False)
    corpus_revision: Mapped[str] = mapped_column(Text, nullable=False)
    synthetic: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    origin: Mapped[str] = mapped_column(Text, nullable=False, default="synthetic")

    @classmethod
    def from_corpus_document(cls, doc: CorpusDocument) -> "DemoDocument":
        return cls(
            id=doc.id,
            source_id=doc.source_id,
            slug=doc.slug,
            kind=doc.kind,
            revision=doc.revision,
            title=doc.title,
            content=doc.content,
            content_hash=doc.content_hash,
            doc_metadata=dict(doc.metadata),
            corpus_revision=doc.corpus_revision,
            synthetic=doc.synthetic,
            origin=doc.origin,
        )


def document_from_row(row: DemoDocument) -> CorpusDocument:
    kind: DocumentKind = row.kind  # type: ignore[assignment]
    raw_metadata: Any = row.doc_metadata
    metadata: Any = dict(raw_metadata) if isinstance(raw_metadata, dict) else raw_metadata
    return CorpusDocument(
        id=row.id,
        source_id=row.source_id,
        slug=row.slug,
        kind=kind,
        revision=row.revision,
        title=row.title,
        content=row.content,
        content_hash=row.content_hash,
        metadata=metadata,
        corpus_revision=row.corpus_revision,
        synthetic=row.synthetic,
        origin=row.origin,
    )
