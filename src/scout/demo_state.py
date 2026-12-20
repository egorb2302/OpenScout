from dataclasses import dataclass
from typing import Any, Literal, cast
from uuid import UUID

from sqlalchemy import and_, select
from sqlalchemy.ext.asyncio import AsyncSession

from scout.corpus.generator import (
    CorpusCounts,
    CorpusDocument,
    DocumentKind,
    audit_corpus,
    compute_counts,
    corpus_digest,
    load_corpus,
)
from scout.corpus.ids import DEMO_WORKSPACE_ID, DEMO_WORKSPACE_TITLE, LOCAL_OWNER_ID
from scout.models import Content, Source, SourceVersion, Workspace


@dataclass(frozen=True, slots=True)
class DemoAudit:
    ok: bool
    integrity: Literal["ok", "empty", "mismatch"]
    expected_digest: str
    actual_digest: str | None
    counts: CorpusCounts
    problems: list[str]
    missing: list[str]
    unexpected: list[str]


async def load_demo_documents(session: AsyncSession) -> list[CorpusDocument]:
    statement = (
        select(
            SourceVersion.id,
            SourceVersion.source_id,
            Source.slug,
            Source.kind,
            SourceVersion.revision,
            SourceVersion.title,
            Content.normalized_text,
            SourceVersion.content_hash,
            SourceVersion.doc_metadata,
            SourceVersion.corpus_revision,
            SourceVersion.synthetic,
            SourceVersion.origin,
        )
        .select_from(SourceVersion)
        .join(
            Source,
            and_(
                Source.workspace_id == SourceVersion.workspace_id,
                Source.id == SourceVersion.source_id,
            ),
        )
        .join(
            Content,
            and_(
                Content.workspace_id == SourceVersion.workspace_id,
                Content.content_hash == SourceVersion.content_hash,
            ),
        )
        .where(SourceVersion.workspace_id == DEMO_WORKSPACE_ID)
        .order_by(Source.slug, SourceVersion.revision, SourceVersion.id)
    )
    rows = (await session.execute(statement)).all()
    docs: list[CorpusDocument] = []
    for row in rows:
        raw_metadata: Any = row.doc_metadata
        metadata: Any = dict(raw_metadata) if isinstance(raw_metadata, dict) else raw_metadata
        kind = cast(DocumentKind, row.kind)
        docs.append(
            CorpusDocument(
                id=row.id,
                source_id=row.source_id,
                slug=row.slug,
                kind=kind,
                revision=row.revision,
                title=row.title,
                content=row.normalized_text,
                content_hash=row.content_hash,
                metadata=metadata,
                corpus_revision=row.corpus_revision or "",
                synthetic=bool(row.synthetic),
                origin=row.origin,
            )
        )
    return docs


async def audit_demo_state(session: AsyncSession) -> DemoAudit:
    expected = load_corpus()
    expected_by_id = {doc.id: doc for doc in expected}
    expected_by_source: dict[UUID, list[CorpusDocument]] = {}
    expected_contents: dict[str, str] = {}
    for doc in expected:
        expected_by_source.setdefault(doc.source_id, []).append(doc)
        expected_contents[doc.content_hash] = doc.content
    expected_source_slug = {doc.source_id: doc.slug for doc in expected}

    workspace = await session.get(Workspace, DEMO_WORKSPACE_ID)
    contents = list(
        (await session.execute(select(Content).where(Content.workspace_id == DEMO_WORKSPACE_ID)))
        .scalars()
        .all()
    )
    sources = list(
        (await session.execute(select(Source).where(Source.workspace_id == DEMO_WORKSPACE_ID)))
        .scalars()
        .all()
    )
    versions = list(
        (
            await session.execute(
                select(SourceVersion).where(SourceVersion.workspace_id == DEMO_WORKSPACE_ID)
            )
        )
        .scalars()
        .all()
    )
    has_rows = bool(contents or sources or versions)
    problems: list[str] = []

    if workspace is None:
        if has_rows:
            problems.append("workspace_missing")
    else:
        if workspace.owner_id != LOCAL_OWNER_ID:
            problems.append("workspace_owner_mismatch")
        if workspace.template != "demo":
            problems.append("workspace_template_mismatch")
        if workspace.title != DEMO_WORKSPACE_TITLE:
            problems.append("workspace_title_mismatch")
        if workspace.created_at is None or workspace.updated_at is None:
            problems.append("workspace_timestamp_missing")

    if not has_rows:
        expected_digest = corpus_digest(expected)
        if problems:
            return DemoAudit(
                ok=False,
                integrity="mismatch",
                expected_digest=expected_digest,
                actual_digest=None,
                counts=compute_counts([]),
                problems=problems,
                missing=[],
                unexpected=[],
            )
        return DemoAudit(
            ok=False,
            integrity="empty",
            expected_digest=expected_digest,
            actual_digest=None,
            counts=compute_counts([]),
            problems=[],
            missing=[],
            unexpected=[],
        )

    actual_contents = {row.content_hash: row for row in contents}
    for content_hash, expected_text in expected_contents.items():
        row = actual_contents.get(content_hash)
        if row is None:
            problems.append(f"missing_content:{content_hash}")
            continue
        if row.normalized_text != expected_text:
            problems.append(f"content_text_mismatch:{content_hash}")
        if row.created_at is None:
            problems.append(f"content_timestamp_missing:{content_hash}")
    for content_hash in sorted(set(actual_contents) - set(expected_contents)):
        problems.append(f"extra_content:{content_hash}")

    actual_sources = {row.id: row for row in sources}
    versions_by_source: dict[UUID, list[SourceVersion]] = {}
    for version_row in versions:
        versions_by_source.setdefault(version_row.source_id, []).append(version_row)

    for source_id, docs in expected_by_source.items():
        slug = expected_source_slug[source_id]
        latest = max(docs, key=lambda item: item.revision)
        source = actual_sources.get(source_id)
        if source is None:
            problems.append(f"missing_source:{slug}")
            continue
        expected_fields: dict[str, Any] = {
            "workspace_id": DEMO_WORKSPACE_ID,
            "owner_id": LOCAL_OWNER_ID,
            "kind": latest.kind,
            "title": latest.title,
            "source_uri": None,
            "slug": latest.slug,
            "current_version_id": latest.id,
            "excluded": False,
            "archived_at": None,
            "deleted_at": None,
        }
        for field, expected_value in expected_fields.items():
            if getattr(source, field) != expected_value:
                problems.append(f"source_field_mismatch:{slug}:{field}")
        if source.created_at is None or source.updated_at is None:
            problems.append(f"source_timestamp_missing:{slug}")
        if not versions_by_source.get(source_id):
            problems.append(f"empty_source:{slug}")

    for source_id in sorted(set(actual_sources) - set(expected_by_source), key=str):
        problems.append(f"extra_source:{source_id}")
        if not versions_by_source.get(source_id):
            problems.append(f"empty_source:unknown:{source_id}")

    actual_versions = {row.id: row for row in versions}
    for version_id, expected_doc in expected_by_id.items():
        slug = expected_doc.slug
        version = actual_versions.get(version_id)
        if version is None:
            problems.append(f"missing_version:{slug}:v{expected_doc.revision}")
            continue
        version_expected_fields: dict[str, Any] = {
            "workspace_id": DEMO_WORKSPACE_ID,
            "source_id": expected_doc.source_id,
            "content_hash": expected_doc.content_hash,
            "revision": expected_doc.revision,
            "title": expected_doc.title,
            "parser_rev": "s01-v1",
            "corpus_revision": expected_doc.corpus_revision,
            "synthetic": True,
            "origin": "synthetic",
        }
        for field, expected_value in version_expected_fields.items():
            if getattr(version, field) != expected_value:
                problems.append(f"version_field_mismatch:{slug}:{field}")
        raw_metadata: Any = version.doc_metadata
        if not isinstance(raw_metadata, dict):
            problems.append(f"metadata_type_invalid:{slug}")
        elif raw_metadata != expected_doc.metadata:
            problems.append(f"metadata_mismatch:{slug}")
        if version.created_at is None:
            problems.append(f"version_timestamp_missing:{slug}")

    for version_id in sorted(set(actual_versions) - set(expected_by_id), key=str):
        problems.append(f"extra_version:{version_id}")

    actual_docs = await load_demo_documents(session)
    corpus_audit = audit_corpus(actual_docs, expected)
    for problem in corpus_audit.problems:
        if problem not in problems:
            problems.append(problem)
    missing = sorted(set(corpus_audit.missing))
    unexpected = sorted(set(corpus_audit.unexpected))
    counts = compute_counts(actual_docs)
    if not has_rows and not problems:
        integrity: Literal["ok", "empty", "mismatch"] = "empty"
    elif (
        has_rows
        and not problems
        and not missing
        and not unexpected
        and corpus_audit.ok
        and corpus_audit.actual_digest == corpus_audit.expected_digest
    ):
        integrity = "ok"
    else:
        integrity = "mismatch"
    return DemoAudit(
        ok=integrity == "ok",
        integrity=integrity,
        expected_digest=corpus_audit.expected_digest,
        actual_digest=corpus_audit.actual_digest,
        counts=counts,
        problems=problems,
        missing=missing,
        unexpected=unexpected,
    )
