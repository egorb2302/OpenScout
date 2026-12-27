import asyncio
import hashlib
import math
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid5

from sqlalchemy import and_, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from scout.config import Settings
from scout.corpus.generator import CorpusDocument, load_corpus
from scout.indexing import (
    IndexConfig,
    build_chunks,
    default_index_config,
    publish_generation_rows,
    validate_embedding_vector,
)
from scout.lexical import build_chunk_lexical_metadata
from scout.models import (
    Chunk,
    ChunkSlice,
    Content,
    Embedding,
    IndexGeneration,
    Source,
    SourceVersion,
    VersionIndexState,
    Workspace,
)

from .dataset import LoadedDataset
from .errors import EvaluationError
from .ids import (
    EVALUATION_OWNER_ID,
    EVALUATION_TEMPLATE,
    EVALUATION_WORKSPACE_ID,
    EVALUATION_WORKSPACE_TITLE,
    evaluation_source_id,
    evaluation_version_id,
)

PREPARE_LOCK_KEY = 8_085_2024
DEFAULT_PAGE_MAP: dict[str, Any] = {
    "schema": "scout-page-map-v1",
    "page_count": 0,
    "pages": [],
}


@dataclass(frozen=True, slots=True)
class _PreparedDocument:
    document: CorpusDocument
    chunks: list[Any]
    vectors: dict[str, list[float]]
    model_input_count: int


@dataclass(frozen=True, slots=True)
class SnapshotVersion:
    source_id: UUID
    version_id: UUID
    content_hash: str
    generation_id: UUID
    index_config_id: str
    kind: str


@dataclass(frozen=True, slots=True)
class EvaluationSnapshot:
    snapshot_digest: str
    corpus_revision: str
    versions: dict[UUID, SnapshotVersion]
    index_config_id: str
    index_profile: dict[str, Any]


def _now() -> datetime:
    return datetime.now(UTC)


def _latest_documents(documents: list[CorpusDocument]) -> dict[str, CorpusDocument]:
    latest: dict[str, CorpusDocument] = {}
    for doc in documents:
        current = latest.get(doc.slug)
        if current is None or doc.revision > current.revision:
            latest[doc.slug] = doc
    return latest


def _index_profile(config: IndexConfig) -> dict[str, Any]:
    return {
        "index_config_id": config.config_id,
        "embedding_model": config.embedding_model,
        "dimension": config.dimension,
        "metric": config.metric,
        "tokenizer_id": config.tokenizer_id,
        "chunker_revision": config.chunker_revision,
        "max_tokens": config.max_tokens,
        "overlap_tokens": config.overlap_tokens,
        "chunk_normalization": config.chunk_normalization,
        "model_normalization": config.model_normalization,
    }


async def _prepare_documents(
    documents: list[CorpusDocument],
    config: IndexConfig,
) -> list[_PreparedDocument]:
    latest = _latest_documents(documents)
    prepared: list[_PreparedDocument] = []
    for slug in sorted(latest):
        doc = latest[slug]
        chunks = build_chunks(doc.content, DEFAULT_PAGE_MAP, "s01-v1", config)
        texts = sorted({chunk.normalized_text for chunk in chunks})
        raw_vectors = await asyncio.to_thread(config.model.embed, texts)
        if not isinstance(raw_vectors, list) or len(raw_vectors) != len(texts):
            raise EvaluationError("evaluation_workspace_inconsistent")
        vectors_by_text: dict[str, list[float]] = {}
        for content_text, vector in zip(texts, raw_vectors, strict=True):
            vectors_by_text[content_text] = validate_embedding_vector(vector, config.dimension)
        vectors_by_hash = {
            chunk.content_hash: vectors_by_text[chunk.normalized_text] for chunk in chunks
        }
        prepared.append(
            _PreparedDocument(
                document=doc,
                chunks=chunks,
                vectors=vectors_by_hash,
                model_input_count=len(texts),
            )
        )
    return prepared


async def _audit_existing(
    session: AsyncSession,
    documents: list[CorpusDocument],
    prepared: list[_PreparedDocument],
    config: IndexConfig,
) -> bool:
    workspace = (
        await session.execute(select(Workspace).where(Workspace.id == EVALUATION_WORKSPACE_ID))
    ).scalar_one_or_none()
    if workspace is None:
        return False
    if (
        workspace.owner_id != EVALUATION_OWNER_ID
        or workspace.template != EVALUATION_TEMPLATE
        or workspace.title != EVALUATION_WORKSPACE_TITLE
    ):
        raise EvaluationError("evaluation_workspace_inconsistent")
    latest = _latest_documents(documents)
    expected_hashes = {doc.content_hash: doc.content for doc in documents}
    content_rows = (
        await session.execute(
            select(Content.content_hash, Content.normalized_text).where(
                Content.workspace_id == EVALUATION_WORKSPACE_ID
            )
        )
    ).all()
    if {str(row.content_hash): str(row.normalized_text) for row in content_rows} != expected_hashes:
        raise EvaluationError("evaluation_workspace_inconsistent")
    expected_source_ids = {evaluation_source_id(slug) for slug in latest}
    source_rows = (
        (
            await session.execute(
                select(Source).where(Source.workspace_id == EVALUATION_WORKSPACE_ID)
            )
        )
        .scalars()
        .all()
    )
    if {row.id for row in source_rows} != expected_source_ids:
        raise EvaluationError("evaluation_workspace_inconsistent")
    source_by_id = {row.id: row for row in source_rows}
    for slug, doc in latest.items():
        source = source_by_id[evaluation_source_id(slug)]
        if (
            source.owner_id != EVALUATION_OWNER_ID
            or source.slug != slug
            or source.kind != doc.kind
            or source.title != doc.title
            or source.current_version_id != evaluation_version_id(slug, doc.revision)
            or source.deleted_at is not None
            or source.archived_at is not None
            or source.excluded
        ):
            raise EvaluationError("evaluation_workspace_inconsistent")
    version_rows = (
        (
            await session.execute(
                select(SourceVersion).where(SourceVersion.workspace_id == EVALUATION_WORKSPACE_ID)
            )
        )
        .scalars()
        .all()
    )
    expected_versions = {evaluation_version_id(doc.slug, doc.revision): doc for doc in documents}
    if len(version_rows) != len(expected_versions):
        raise EvaluationError("evaluation_workspace_inconsistent")
    version_by_id = {row.id: row for row in version_rows}
    if set(version_by_id) != set(expected_versions):
        raise EvaluationError("evaluation_workspace_inconsistent")
    prepared_by_slug = {item.document.slug: item for item in prepared}
    for version_id, doc in expected_versions.items():
        row = version_by_id[version_id]
        if (
            row.source_id != evaluation_source_id(doc.slug)
            or row.revision != doc.revision
            or row.content_hash != doc.content_hash
            or row.parser_rev != "s01-v1"
            or row.corpus_revision != doc.corpus_revision
            or not row.synthetic
            or row.origin != "synthetic"
        ):
            raise EvaluationError("evaluation_workspace_inconsistent")
    for slug, doc in latest.items():
        source_id = evaluation_source_id(slug)
        version_id = evaluation_version_id(slug, doc.revision)
        state = (
            await session.execute(
                select(VersionIndexState).where(
                    VersionIndexState.workspace_id == EVALUATION_WORKSPACE_ID,
                    VersionIndexState.source_id == source_id,
                    VersionIndexState.source_version_id == version_id,
                )
            )
        ).scalar_one_or_none()
        if state is None:
            raise EvaluationError("evaluation_workspace_inconsistent")
        generation = (
            await session.execute(
                select(IndexGeneration).where(
                    IndexGeneration.id == state.active_generation_id,
                    IndexGeneration.workspace_id == EVALUATION_WORKSPACE_ID,
                    IndexGeneration.source_id == source_id,
                    IndexGeneration.source_version_id == version_id,
                )
            )
        ).scalar_one_or_none()
        if generation is None:
            raise EvaluationError("evaluation_workspace_inconsistent")
        expected_item = prepared_by_slug[slug]
        expected_chunks = len(expected_item.chunks)
        if (
            generation.stage != "ready"
            or generation.index_config_id != config.config_id
            or generation.embedding_model != config.embedding_model
            or generation.dimension != config.dimension
            or generation.metric != config.metric
            or generation.tokenizer_id != config.tokenizer_id
            or generation.chunker_revision != config.chunker_revision
            or generation.max_tokens != config.max_tokens
            or generation.overlap_tokens != config.overlap_tokens
            or generation.normalization != config.model_normalization
            or generation.chunk_slice_id is None
            or generation.chunk_count != expected_chunks
            or generation.embedding_count != expected_chunks
        ):
            raise EvaluationError("evaluation_workspace_inconsistent")
        slice_row = (
            await session.execute(
                select(ChunkSlice).where(
                    ChunkSlice.id == generation.chunk_slice_id,
                    ChunkSlice.workspace_id == EVALUATION_WORKSPACE_ID,
                    ChunkSlice.source_id == source_id,
                    ChunkSlice.source_version_id == version_id,
                )
            )
        ).scalar_one_or_none()
        if (
            slice_row is None
            or slice_row.chunker_revision != config.chunker_revision
            or slice_row.tokenizer_id != config.tokenizer_id
            or slice_row.max_tokens != config.max_tokens
            or slice_row.overlap_tokens != config.overlap_tokens
            or slice_row.normalization != config.chunk_normalization
        ):
            raise EvaluationError("evaluation_workspace_inconsistent")
        lexical_metadata = build_chunk_lexical_metadata(doc.content, expected_item.chunks)
        chunk_rows = list(
            (
                await session.execute(
                    select(Chunk)
                    .where(
                        Chunk.workspace_id == EVALUATION_WORKSPACE_ID,
                        Chunk.source_id == source_id,
                        Chunk.source_version_id == version_id,
                        Chunk.chunk_slice_id == generation.chunk_slice_id,
                    )
                    .order_by(Chunk.position.asc())
                )
            )
            .scalars()
            .all()
        )
        if len(chunk_rows) != expected_chunks:
            raise EvaluationError("evaluation_workspace_inconsistent")
        embedding_rows = list(
            (
                await session.execute(
                    select(Embedding).where(
                        Embedding.workspace_id == EVALUATION_WORKSPACE_ID,
                        Embedding.source_id == source_id,
                        Embedding.source_version_id == version_id,
                        Embedding.index_generation_id == generation.id,
                    )
                )
            )
            .scalars()
            .all()
        )
        if len(embedding_rows) != expected_chunks:
            raise EvaluationError("evaluation_workspace_inconsistent")
        embedding_by_chunk = {row.chunk_id: row for row in embedding_rows}
        if len(embedding_by_chunk) != expected_chunks:
            raise EvaluationError("evaluation_workspace_inconsistent")
        for chunk_row, draft, metadata in zip(
            chunk_rows, expected_item.chunks, lexical_metadata, strict=True
        ):
            if (
                chunk_row.position != draft.position
                or chunk_row.heading != draft.heading
                or chunk_row.page != draft.page
                or chunk_row.char_start != draft.char_start
                or chunk_row.char_end != draft.char_end
                or chunk_row.token_count != draft.token_count
                or chunk_row.content_hash != draft.content_hash
                or chunk_row.normalized_text != draft.normalized_text
                or chunk_row.parser_rev != draft.parser_rev
                or chunk_row.lexical_text != metadata[0]
                or chunk_row.lexical_spans != metadata[1]
            ):
                raise EvaluationError("evaluation_workspace_inconsistent")
            embedding = embedding_by_chunk.get(chunk_row.id)
            expected_vector = expected_item.vectors.get(draft.content_hash)
            if (
                embedding is None
                or embedding.chunk_slice_id != generation.chunk_slice_id
                or expected_vector is None
                or len(embedding.vector) != len(expected_vector)
                or any(
                    not math.isclose(float(actual), float(expected), abs_tol=1e-4)
                    for actual, expected in zip(embedding.vector, expected_vector, strict=True)
                )
            ):
                raise EvaluationError("evaluation_workspace_inconsistent")
    total_chunks = int(
        (
            await session.execute(
                select(func.count(Chunk.id)).where(Chunk.workspace_id == EVALUATION_WORKSPACE_ID)
            )
        ).scalar_one()
    )
    total_embeddings = int(
        (
            await session.execute(
                select(func.count(Embedding.id)).where(
                    Embedding.workspace_id == EVALUATION_WORKSPACE_ID
                )
            )
        ).scalar_one()
    )
    bad_dimensions = int(
        (
            await session.execute(
                select(func.count(Embedding.id)).where(
                    Embedding.workspace_id == EVALUATION_WORKSPACE_ID,
                    func.vector_dims(Embedding.vector) != config.dimension,
                )
            )
        ).scalar_one()
    )
    total_slices = int(
        (
            await session.execute(
                select(func.count(ChunkSlice.id)).where(
                    ChunkSlice.workspace_id == EVALUATION_WORKSPACE_ID
                )
            )
        ).scalar_one()
    )
    expected_total = sum(len(item.chunks) for item in prepared)
    if not (
        total_chunks == total_embeddings == expected_total
        and total_slices == len(prepared)
        and bad_dimensions == 0
    ):
        raise EvaluationError("evaluation_workspace_inconsistent")
    return True


async def _insert_workspace(
    session: AsyncSession,
    prepared: list[_PreparedDocument],
    documents: list[CorpusDocument],
    config: IndexConfig,
) -> dict[str, Any]:
    now = _now()
    session.add(
        Workspace(
            id=EVALUATION_WORKSPACE_ID,
            owner_id=EVALUATION_OWNER_ID,
            title=EVALUATION_WORKSPACE_TITLE,
            template=EVALUATION_TEMPLATE,
            created_at=now,
            updated_at=now,
        )
    )
    await session.flush()
    contents = {doc.content_hash: doc.content for doc in documents}
    session.add_all(
        [
            Content(
                workspace_id=EVALUATION_WORKSPACE_ID,
                content_hash=hash_value,
                normalized_text=normalized_text,
                created_at=now,
            )
            for hash_value, normalized_text in sorted(contents.items())
        ]
    )
    await session.flush()
    latest = _latest_documents(documents)
    session.add_all(
        [
            Source(
                id=evaluation_source_id(slug),
                workspace_id=EVALUATION_WORKSPACE_ID,
                owner_id=EVALUATION_OWNER_ID,
                kind=latest[slug].kind,
                title=latest[slug].title,
                source_uri=None,
                slug=slug,
                current_version_id=None,
                excluded=False,
                archived_at=None,
                deleted_at=None,
                created_at=now,
                updated_at=now,
            )
            for slug in sorted(latest)
        ]
    )
    await session.flush()
    session.add_all(
        [
            SourceVersion(
                id=evaluation_version_id(doc.slug, doc.revision),
                workspace_id=EVALUATION_WORKSPACE_ID,
                source_id=evaluation_source_id(doc.slug),
                content_hash=doc.content_hash,
                revision=doc.revision,
                title=doc.title,
                parser_rev="s01-v1",
                doc_metadata=dict(doc.metadata),
                corpus_revision=doc.corpus_revision,
                synthetic=True,
                origin="synthetic",
                page_map=dict(DEFAULT_PAGE_MAP),
                page_count=0,
                created_at=now,
            )
            for doc in documents
        ]
    )
    await session.flush()
    for slug, doc in sorted(latest.items()):
        source = await session.get(Source, evaluation_source_id(slug))
        if source is None:
            raise EvaluationError("evaluation_workspace_inconsistent")
        source.current_version_id = evaluation_version_id(slug, doc.revision)
    await session.flush()
    total_chunks = 0
    for item in prepared:
        doc = item.document
        source_id = evaluation_source_id(doc.slug)
        version_id = evaluation_version_id(doc.slug, doc.revision)
        generation = await publish_generation_rows(
            session,
            workspace_id=EVALUATION_WORKSPACE_ID,
            owner_id=EVALUATION_OWNER_ID,
            source_id=source_id,
            source_version_id=version_id,
            text=doc.content,
            page_map=DEFAULT_PAGE_MAP,
            parser_rev="s01-v1",
            chunks=item.chunks,
            config=config,
            vectors=item.vectors,
            model_input_count=item.model_input_count,
            now=now,
            stable_namespace=uuid5(version_id, config.config_id),
            persist_sync_cache=False,
            activate=True,
        )
        total_chunks += generation.chunk_count
    return {
        "action": "created",
        "workspace_id": str(EVALUATION_WORKSPACE_ID),
        "owner_id": str(EVALUATION_OWNER_ID),
        "sources": len(latest),
        "versions": len(documents),
        "chunks": total_chunks,
        "embeddings": total_chunks,
        "index_profile": _index_profile(config),
    }


async def prepare_evaluation_workspace(
    session: AsyncSession,
    settings: Settings,
) -> dict[str, Any]:
    documents = load_corpus()
    config = default_index_config(settings)
    prepared = await _prepare_documents(documents, config)
    async with session.begin():
        await session.execute(
            text("SELECT pg_advisory_xact_lock(:key)"),
            {"key": PREPARE_LOCK_KEY},
        )
        workspace = await session.get(Workspace, EVALUATION_WORKSPACE_ID)
        if workspace is not None:
            await _audit_existing(session, documents, prepared, config)
            return {
                "action": "unchanged",
                "workspace_id": str(EVALUATION_WORKSPACE_ID),
                "owner_id": str(EVALUATION_OWNER_ID),
                "sources": len(_latest_documents(documents)),
                "versions": len(documents),
                "chunks": sum(len(item.chunks) for item in prepared),
                "embeddings": sum(len(item.chunks) for item in prepared),
                "index_profile": _index_profile(config),
            }
        return await _insert_workspace(session, prepared, documents, config)


async def verify_evaluation_snapshot(
    session: AsyncSession,
    settings: Settings,
    dataset: LoadedDataset,
) -> EvaluationSnapshot:
    config = default_index_config(settings)
    workspace = (
        await session.execute(select(Workspace).where(Workspace.id == EVALUATION_WORKSPACE_ID))
    ).scalar_one_or_none()
    if (
        workspace is None
        or workspace.owner_id != EVALUATION_OWNER_ID
        or workspace.template != EVALUATION_TEMPLATE
    ):
        raise EvaluationError("evaluation_corpus_unavailable")
    documents = load_corpus()
    prepared = await _prepare_documents(documents, config)
    try:
        await _audit_existing(session, documents, prepared, config)
    except EvaluationError:
        raise EvaluationError("evaluation_corpus_unavailable") from None
    rows = (
        await session.execute(
            select(
                Source.id,
                SourceVersion.id,
                SourceVersion.content_hash,
                VersionIndexState.active_generation_id,
                IndexGeneration.index_config_id,
                IndexGeneration.stage,
                IndexGeneration.embedding_model,
                IndexGeneration.dimension,
                IndexGeneration.metric,
                IndexGeneration.tokenizer_id,
                IndexGeneration.chunker_revision,
                IndexGeneration.max_tokens,
                IndexGeneration.overlap_tokens,
                IndexGeneration.normalization,
                Source.kind,
                IndexGeneration.chunk_slice_id,
                IndexGeneration.chunk_count,
                IndexGeneration.embedding_count,
            )
            .select_from(Source)
            .join(
                SourceVersion,
                and_(
                    SourceVersion.workspace_id == Source.workspace_id,
                    SourceVersion.source_id == Source.id,
                    SourceVersion.id == Source.current_version_id,
                ),
            )
            .join(
                VersionIndexState,
                and_(
                    VersionIndexState.workspace_id == EVALUATION_WORKSPACE_ID,
                    VersionIndexState.source_id == Source.id,
                    VersionIndexState.source_version_id == SourceVersion.id,
                ),
            )
            .join(
                IndexGeneration,
                and_(
                    IndexGeneration.workspace_id == EVALUATION_WORKSPACE_ID,
                    IndexGeneration.source_id == Source.id,
                    IndexGeneration.source_version_id == SourceVersion.id,
                    IndexGeneration.id == VersionIndexState.active_generation_id,
                ),
            )
            .where(
                Source.workspace_id == EVALUATION_WORKSPACE_ID,
                Source.owner_id == EVALUATION_OWNER_ID,
                Source.deleted_at.is_(None),
                Source.archived_at.is_(None),
                Source.excluded.is_(False),
            )
        )
    ).all()
    documents = load_corpus()
    latest = _latest_documents(documents)
    if len(rows) != len(latest):
        raise EvaluationError("evaluation_corpus_unavailable")
    expected_versions = {
        evaluation_version_id(doc.slug, doc.revision): doc for doc in latest.values()
    }
    expected_chunks_by_version = {
        version_id: len(build_chunks(doc.content, DEFAULT_PAGE_MAP, "s01-v1", config))
        for version_id, doc in expected_versions.items()
    }
    versions: dict[UUID, SnapshotVersion] = {}
    lines: list[str] = []
    for row in rows:
        version_id = row[1]
        doc = expected_versions.get(version_id)
        expected_chunks = expected_chunks_by_version.get(version_id, 0)
        if (
            doc is None
            or expected_chunks <= 0
            or row[0] != evaluation_source_id(doc.slug)
            or row[2] != doc.content_hash
            or row[5] != "ready"
            or row[4] != config.config_id
            or row[6] != config.embedding_model
            or row[7] != config.dimension
            or row[8] != config.metric
            or row[9] != config.tokenizer_id
            or row[10] != config.chunker_revision
            or row[11] != config.max_tokens
            or row[12] != config.overlap_tokens
            or row[13] != config.model_normalization
            or row[15] is None
            or row[16] != expected_chunks
            or row[17] != expected_chunks
        ):
            raise EvaluationError("evaluation_corpus_unavailable")
        chunk_count = int(
            (
                await session.execute(
                    select(func.count(Chunk.id)).where(
                        Chunk.workspace_id == EVALUATION_WORKSPACE_ID,
                        Chunk.source_id == row[0],
                        Chunk.source_version_id == version_id,
                        Chunk.chunk_slice_id == row[15],
                    )
                )
            ).scalar_one()
        )
        embedding_count = int(
            (
                await session.execute(
                    select(func.count(Embedding.id)).where(
                        Embedding.workspace_id == EVALUATION_WORKSPACE_ID,
                        Embedding.source_id == row[0],
                        Embedding.source_version_id == version_id,
                        Embedding.index_generation_id == row[3],
                    )
                )
            ).scalar_one()
        )
        if chunk_count != expected_chunks or embedding_count != expected_chunks:
            raise EvaluationError("evaluation_corpus_unavailable")
        versions[version_id] = SnapshotVersion(
            source_id=row[0],
            version_id=version_id,
            content_hash=row[2],
            generation_id=row[3],
            index_config_id=row[4],
            kind=row[14],
        )
        lines.append(f"{EVALUATION_WORKSPACE_ID}|{row[0]}|{row[1]}|{row[2]}|{row[3]}|{row[14]}")
    if set(versions) != set(expected_versions):
        raise EvaluationError("evaluation_corpus_unavailable")
    for question in dataset.questions:
        for reference in question.reference_spans:
            snapshot = versions.get(reference.version_id)
            if (
                snapshot is None
                or snapshot.source_id != reference.source_id
                or snapshot.content_hash != reference.content_hash
            ):
                raise EvaluationError("evaluation_corpus_unavailable")
    snapshot_digest = hashlib.sha256("\n".join(sorted(lines)).encode("utf-8")).hexdigest()
    return EvaluationSnapshot(
        snapshot_digest=f"sha256:{snapshot_digest}",
        corpus_revision=dataset.corpus_revision,
        versions=versions,
        index_config_id=config.config_id,
        index_profile=_index_profile(config),
    )
