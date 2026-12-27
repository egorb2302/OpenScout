import hashlib
import json
import math
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from typing import Any, Literal
from uuid import UUID, uuid4, uuid5

from sqlalchemy import delete, func, select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from scout.api.schemas import (
    IndexGenerationListOut,
    IndexGenerationOut,
    PaginationOut,
)
from scout.chunking import (
    CHUNK_NORMALIZATION_ID,
    CHUNKER_REVISION,
    SUPPORTED_CHUNKER_REVISIONS,
    TOKENIZER_ID,
    ChunkDraft,
    ChunkingError,
    chunk_text,
    validate_chunk_config,
    validate_chunk_slice,
)
from scout.config import Settings
from scout.corpus.ids import DEMO_WORKSPACE_ID
from scout.embedding import (
    MAX_EMBEDDING_DIMENSION,
    MIN_EMBEDDING_DIMENSION,
    MODEL_NORMALIZATION_ID,
    SUPPORTED_EMBEDDING_MODELS,
    EmbeddingError,
    EmbeddingModel,
    embedding_model_for,
)
from scout.errors import ApiError
from scout.lexical import build_chunk_lexical_metadata
from scout.limits import (
    EMBEDDING_CACHE_BATCH_SIZE,
    MAX_CHUNK_MAX_TOKENS,
    MIN_CHUNK_MAX_TOKENS,
)
from scout.models import (
    Chunk,
    ChunkSlice,
    Embedding,
    EmbeddingCache,
    EmbeddingCacheRef,
    IndexGeneration,
    IndexRequest,
    Source,
    VersionIndexState,
    Workspace,
)
from scout.parsing import ERROR_REASONS, RETRYABLE_ERROR_CODES


def _now() -> datetime:
    return datetime.now(UTC)


REINDEX_OPERATION = "reindex"
INDEX_CONFIG_FIELDS = frozenset(
    {
        "embedding_model",
        "dimension",
        "metric",
        "tokenizer_id",
        "chunker_revision",
        "max_tokens",
        "overlap_tokens",
        "activate_on_ready",
    }
)


class IndexConfigError(ValueError):
    def __init__(self, field: str, message: str) -> None:
        super().__init__(message)
        self.field = field
        self.message = message


@dataclass(frozen=True, slots=True)
class IndexConfig:
    embedding_model: str
    dimension: int
    metric: str
    tokenizer_id: str
    chunker_revision: str
    max_tokens: int
    overlap_tokens: int
    chunk_normalization: str = CHUNK_NORMALIZATION_ID
    model_normalization: str = MODEL_NORMALIZATION_ID

    def canonical_dict(self) -> dict[str, Any]:
        return asdict(self)

    @property
    def config_id(self) -> str:
        encoded = json.dumps(
            self.canonical_dict(),
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
        return hashlib.sha256(encoded).hexdigest()

    @property
    def model(self) -> EmbeddingModel:
        return embedding_model_for(self.embedding_model, self.dimension)


def default_index_config(settings: Settings) -> IndexConfig:
    return resolve_index_config(
        settings,
        {
            "embedding_model": settings.embedding_model,
            "dimension": settings.embedding_dimension,
            "metric": "cosine",
            "tokenizer_id": TOKENIZER_ID,
            "chunker_revision": CHUNKER_REVISION,
            "max_tokens": settings.chunk_max_tokens,
            "overlap_tokens": settings.chunk_overlap_tokens,
        },
    )


def resolve_index_config(
    settings: Settings,
    overrides: dict[str, Any],
    *,
    for_job: bool = False,
) -> IndexConfig:
    values: dict[str, Any] = {
        "embedding_model": settings.embedding_model,
        "dimension": settings.embedding_dimension,
        "metric": "cosine",
        "tokenizer_id": TOKENIZER_ID,
        "chunker_revision": CHUNKER_REVISION,
        "max_tokens": settings.chunk_max_tokens,
        "overlap_tokens": settings.chunk_overlap_tokens,
    }
    for key in overrides:
        if key == "activate_on_ready":
            continue
        if key not in {
            "embedding_model",
            "dimension",
            "metric",
            "tokenizer_id",
            "chunker_revision",
            "max_tokens",
            "overlap_tokens",
        }:
            raise IndexConfigError(key, "Invalid value")
        values[key] = overrides[key]
    embedding_model = values["embedding_model"]
    if not isinstance(embedding_model, str) or embedding_model not in SUPPORTED_EMBEDDING_MODELS:
        raise IndexConfigError("embedding_model", "Unsupported value")
    dimension = values["dimension"]
    if (
        isinstance(dimension, bool)
        or not isinstance(dimension, int)
        or not MIN_EMBEDDING_DIMENSION <= dimension <= MAX_EMBEDDING_DIMENSION
    ):
        raise IndexConfigError("dimension", "Invalid value")
    if values["metric"] != "cosine":
        raise IndexConfigError("metric", "Unsupported value")
    if values["tokenizer_id"] != TOKENIZER_ID:
        raise IndexConfigError("tokenizer_id", "Unsupported value")
    if values["chunker_revision"] not in SUPPORTED_CHUNKER_REVISIONS:
        raise IndexConfigError("chunker_revision", "Unsupported value")
    chunker_revision = str(values["chunker_revision"])
    max_tokens = values["max_tokens"]
    overlap_tokens = values["overlap_tokens"]
    try:
        validate_chunk_config(max_tokens, overlap_tokens)
    except ChunkingError as exc:
        field = (
            "max_tokens"
            if max_tokens not in range(MIN_CHUNK_MAX_TOKENS, MAX_CHUNK_MAX_TOKENS + 1)
            else "overlap_tokens"
        )
        raise IndexConfigError(field, "Invalid value") from exc
    if for_job:
        return IndexConfig(
            embedding_model=embedding_model,
            dimension=dimension,
            metric="cosine",
            tokenizer_id=TOKENIZER_ID,
            chunker_revision=chunker_revision,
            max_tokens=max_tokens,
            overlap_tokens=overlap_tokens,
        )
    return IndexConfig(
        embedding_model=embedding_model,
        dimension=dimension,
        metric="cosine",
        tokenizer_id=TOKENIZER_ID,
        chunker_revision=chunker_revision,
        max_tokens=max_tokens,
        overlap_tokens=overlap_tokens,
    )


def index_config_from_generation(generation: IndexGeneration) -> IndexConfig:
    return IndexConfig(
        embedding_model=generation.embedding_model,
        dimension=generation.dimension,
        metric=generation.metric,
        tokenizer_id=generation.tokenizer_id,
        chunker_revision=generation.chunker_revision,
        max_tokens=generation.max_tokens,
        overlap_tokens=generation.overlap_tokens,
        chunk_normalization=CHUNK_NORMALIZATION_ID,
        model_normalization=generation.normalization,
    )


def config_snapshot_for_job(config: IndexConfig) -> dict[str, Any]:
    payload = config.canonical_dict()
    payload["index_config_id"] = config.config_id
    return payload


def config_from_job_snapshot(snapshot: dict[str, Any], settings: Settings) -> IndexConfig:
    if not snapshot:
        return default_index_config(settings)
    try:
        config = IndexConfig(
            embedding_model=str(snapshot["embedding_model"]),
            dimension=int(snapshot["dimension"]),
            metric=str(snapshot["metric"]),
            tokenizer_id=str(snapshot["tokenizer_id"]),
            chunker_revision=str(snapshot["chunker_revision"]),
            max_tokens=int(snapshot["max_tokens"]),
            overlap_tokens=int(snapshot["overlap_tokens"]),
            chunk_normalization=str(snapshot.get("chunk_normalization", CHUNK_NORMALIZATION_ID)),
            model_normalization=str(snapshot.get("model_normalization", MODEL_NORMALIZATION_ID)),
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise IndexConfigError("index_config", "Invalid stored index config") from exc
    if config.embedding_model not in SUPPORTED_EMBEDDING_MODELS:
        raise IndexConfigError("embedding_model", "Unsupported value")
    if config.metric != "cosine":
        raise IndexConfigError("metric", "Unsupported value")
    resolve_index_config(
        settings,
        {
            "embedding_model": config.embedding_model,
            "dimension": config.dimension,
            "metric": config.metric,
            "tokenizer_id": config.tokenizer_id,
            "chunker_revision": config.chunker_revision,
            "max_tokens": config.max_tokens,
            "overlap_tokens": config.overlap_tokens,
        },
    )
    return config


def build_chunks(
    normalized_text: str,
    page_map: Any,
    parser_rev: str,
    config: IndexConfig,
) -> list[ChunkDraft]:
    try:
        chunks = chunk_text(
            normalized_text,
            page_map,
            max_tokens=config.max_tokens,
            overlap_tokens=config.overlap_tokens,
            parser_rev=parser_rev,
            dimension=config.dimension,
            chunker_revision=config.chunker_revision,
        )
        validate_chunk_slice(
            normalized_text,
            chunks,
            max_tokens=config.max_tokens,
            overlap_tokens=config.overlap_tokens,
            parser_rev=parser_rev,
            dimension=config.dimension,
            page_map=page_map,
        )
        return chunks
    except ChunkingError as exc:
        raise IndexConfigError("index", exc.code) from exc


def validate_embedding_vector(vector: Any, dimension: int) -> list[float]:
    if not isinstance(vector, (list, tuple)) or len(vector) != dimension:
        raise EmbeddingError("Embedding dimension mismatch")
    result: list[float] = []
    norm = 0.0
    for item in vector:
        if isinstance(item, bool) or not isinstance(item, (int, float)):
            raise EmbeddingError("Invalid embedding value")
        number = float(item)
        if not math.isfinite(number):
            raise EmbeddingError("Non-finite embedding value")
        result.append(number)
        norm += number * number
    if norm <= 0.0:
        raise EmbeddingError("Zero embedding vector")
    return result


def compute_reindex_key(owner_id: UUID, workspace_id: UUID, client_key: str) -> str:
    return hashlib.sha256(
        f"{owner_id}:{workspace_id}:{REINDEX_OPERATION}:{client_key}".encode()
    ).hexdigest()


def compute_reindex_request_hash(source_id: UUID, provided_fields: dict[str, Any]) -> str:
    payload = {"source_id": str(source_id), "provided_fields": provided_fields}
    encoded = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _cache_key(
    workspace_id: UUID,
    config: IndexConfig,
    text_hash: str,
) -> str:
    return (
        f"{workspace_id}:{config.embedding_model}:{config.dimension}:"
        f"{config.model_normalization}:{text_hash}"
    )


async def _cache_rows(
    session: AsyncSession,
    workspace_id: UUID,
    config: IndexConfig,
    hashes: list[str],
    *,
    for_update: bool = False,
) -> dict[str, EmbeddingCache]:
    if not hashes:
        return {}
    statement = (
        select(EmbeddingCache)
        .where(
            EmbeddingCache.workspace_id == workspace_id,
            EmbeddingCache.embedding_model == config.embedding_model,
            EmbeddingCache.dimension == config.dimension,
            EmbeddingCache.normalization == config.model_normalization,
            EmbeddingCache.text_hash.in_(hashes),
        )
        .order_by(EmbeddingCache.text_hash.asc())
    )
    if for_update:
        statement = statement.with_for_update()
    rows = (await session.execute(statement)).scalars().all()
    return {row.text_hash: row for row in rows}


async def precompute_embeddings_with_session(
    session: AsyncSession,
    workspace_id: UUID,
    config: IndexConfig,
    chunks: list[ChunkDraft],
    model: EmbeddingModel,
) -> tuple[dict[str, list[float]], int]:
    texts: dict[str, str] = {}
    for chunk in sorted(chunks, key=lambda item: item.content_hash):
        texts.setdefault(chunk.content_hash, chunk.normalized_text)
    hashes = sorted(texts)
    vectors: dict[str, list[float]] = {}
    if session.in_transaction():
        rows = await _cache_rows(session, workspace_id, config, hashes)
    else:
        async with session.begin():
            rows = await _cache_rows(session, workspace_id, config, hashes)
    for text_hash, row in rows.items():
        vectors[text_hash] = validate_embedding_vector(row.vector, config.dimension)
    missing = [text_hash for text_hash in hashes if text_hash not in vectors]
    computed = 0
    if missing:
        raw_vectors = await _embed_texts(model, [texts[hash_] for hash_ in missing], config)
        computed = len(missing)
        for text_hash, vector in zip(missing, raw_vectors, strict=True):
            vectors[text_hash] = vector
    return vectors, computed


async def precompute_embeddings(
    sessionmaker: async_sessionmaker[AsyncSession],
    workspace_id: UUID,
    config: IndexConfig,
    chunks: list[ChunkDraft],
    model: EmbeddingModel,
) -> tuple[dict[str, list[float]], int]:
    async with sessionmaker() as session:
        return await precompute_embeddings_with_session(
            session, workspace_id, config, chunks, model
        )


async def _embed_texts(
    model: EmbeddingModel,
    texts: list[str],
    config: IndexConfig,
) -> list[list[float]]:
    import asyncio

    raw = await asyncio.to_thread(model.embed, texts)
    if not isinstance(raw, list) or len(raw) != len(texts):
        raise EmbeddingError("Embedding model returned wrong batch size")
    return [validate_embedding_vector(vector, config.dimension) for vector in raw]


async def cleanup_unreferenced_embedding_cache(
    session: AsyncSession,
    cache_ids: list[UUID],
) -> None:
    unique_ids = sorted(set(cache_ids), key=str)
    if not unique_ids:
        return
    rows: list[Any] = []
    for start in range(0, len(unique_ids), 500):
        batch_ids = unique_ids[start : start + 500]
        rows.extend(
            (
                await session.execute(
                    select(EmbeddingCache.id, EmbeddingCache.text_hash).where(
                        EmbeddingCache.id.in_(batch_ids)
                    )
                )
            ).all()
        )
    rows.sort(key=lambda row: (row.text_hash, str(row.id)))
    chunk_reference = (
        select(Chunk.id)
        .join(ChunkSlice, ChunkSlice.id == Chunk.chunk_slice_id)
        .where(
            ChunkSlice.workspace_id == EmbeddingCache.workspace_id,
            Chunk.content_hash == EmbeddingCache.text_hash,
        )
        .correlate(EmbeddingCache)
        .exists()
    )
    ref_reference = (
        select(EmbeddingCacheRef.id)
        .where(EmbeddingCacheRef.cache_id == EmbeddingCache.id)
        .correlate(EmbeddingCache)
        .exists()
    )
    for start in range(0, len(rows), 500):
        batch_ids = [row.id for row in rows[start : start + 500]]
        locked_ids = list(
            (
                await session.execute(
                    select(EmbeddingCache.id)
                    .where(EmbeddingCache.id.in_(batch_ids))
                    .order_by(EmbeddingCache.text_hash.asc(), EmbeddingCache.id.asc())
                    .with_for_update()
                )
            )
            .scalars()
            .all()
        )
        if not locked_ids:
            continue
        await session.execute(
            delete(EmbeddingCache).where(
                EmbeddingCache.id.in_(locked_ids),
                ~chunk_reference,
                ~ref_reference,
            )
        )


async def embed_chunks_fenced(
    sessionmaker: async_sessionmaker[AsyncSession],
    *,
    workspace_id: UUID,
    config: IndexConfig,
    chunks: list[ChunkDraft],
    model: EmbeddingModel,
    owner_kind: Literal["job", "generation"],
    owner_id: UUID,
    claim_epoch: int,
    created_at: datetime,
    batch_size: int = EMBEDDING_CACHE_BATCH_SIZE,
) -> tuple[bool, dict[str, list[float]], int]:
    texts: dict[str, str] = {}
    for chunk in sorted(chunks, key=lambda item: item.content_hash):
        texts.setdefault(chunk.content_hash, chunk.normalized_text)
    hashes = sorted(texts)
    vectors: dict[str, list[float]] = {}
    computed_total = 0
    table = "ingestion_jobs" if owner_kind == "job" else "index_generations"
    counter_column = "embedding_input_count" if owner_kind == "job" else "model_input_count"
    for start in range(0, len(hashes), batch_size):
        batch_hashes = hashes[start : start + batch_size]
        async with sessionmaker() as session:
            transaction = await session.begin()
            try:
                for text_hash in batch_hashes:
                    await session.execute(
                        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
                        {"key": "embedding-cache:" + _cache_key(workspace_id, config, text_hash)},
                    )
                cached = await _cache_rows(session, workspace_id, config, batch_hashes)
                for text_hash, row in cached.items():
                    vectors[text_hash] = validate_embedding_vector(row.vector, config.dimension)
                missing = [text_hash for text_hash in batch_hashes if text_hash not in cached]
                computed_vectors: dict[str, list[float]] = {}
                computed_here = 0
                if missing:
                    new_vectors = await _embed_texts(
                        model,
                        [texts[text_hash] for text_hash in missing],
                        config,
                    )
                    computed_here += len(missing)
                    for text_hash, vector in zip(missing, new_vectors, strict=True):
                        computed_vectors[text_hash] = vector
                        vectors[text_hash] = vector
                workspace_id_present = (
                    await session.execute(
                        select(Workspace.id)
                        .where(Workspace.id == workspace_id)
                        .with_for_update(read=True, key_share=True)
                    )
                ).scalar_one_or_none()
                if workspace_id_present is None:
                    await transaction.rollback()
                    return (False, {}, computed_total)
                fresh = (
                    await session.execute(
                        text(
                            f"SELECT claim_epoch, stage, "
                            f"lease_until IS NOT NULL AND lease_until > clock_timestamp() "
                            f"AS lease_valid FROM {table} WHERE id = :id FOR UPDATE"
                        ),
                        {"id": owner_id},
                    )
                ).one_or_none()
                if (
                    fresh is None
                    or int(fresh.claim_epoch) != claim_epoch
                    or str(fresh.stage) != "embedding"
                    or not bool(fresh.lease_valid)
                ):
                    await transaction.rollback()
                    return (False, {}, computed_total)
                locked_rows = await _cache_rows(
                    session,
                    workspace_id,
                    config,
                    batch_hashes,
                    for_update=True,
                )
                missing_now = [
                    text_hash for text_hash in batch_hashes if text_hash not in locked_rows
                ]
                vanished_hits = [
                    text_hash for text_hash in missing_now if text_hash not in computed_vectors
                ]
                if vanished_hits:
                    vanished_vectors = await _embed_texts(
                        model,
                        [texts[text_hash] for text_hash in vanished_hits],
                        config,
                    )
                    computed_here += len(vanished_hits)
                    for text_hash, vector in zip(vanished_hits, vanished_vectors, strict=True):
                        computed_vectors[text_hash] = vector
                        vectors[text_hash] = vector
                if missing_now:
                    rows_to_insert = [
                        {
                            "id": uuid4(),
                            "workspace_id": workspace_id,
                            "embedding_model": config.embedding_model,
                            "dimension": config.dimension,
                            "normalization": config.model_normalization,
                            "text_hash": text_hash,
                            "vector": validate_embedding_vector(
                                computed_vectors[text_hash], config.dimension
                            ),
                            "created_by_job_id": owner_id if owner_kind == "job" else None,
                            "created_by_generation_id": (
                                owner_id if owner_kind == "generation" else None
                            ),
                            "created_at": created_at,
                            "last_used_at": created_at,
                        }
                        for text_hash in missing_now
                    ]
                    for insert_payload in rows_to_insert:
                        await session.execute(
                            pg_insert(EmbeddingCache)
                            .values(**insert_payload)
                            .on_conflict_do_nothing()
                        )
                all_rows = await _cache_rows(
                    session,
                    workspace_id,
                    config,
                    batch_hashes,
                    for_update=True,
                )
                if len(all_rows) != len(batch_hashes):
                    raise EmbeddingError("Embedding cache batch incomplete")
                for text_hash in batch_hashes:
                    vectors[text_hash] = validate_embedding_vector(
                        all_rows[text_hash].vector, config.dimension
                    )
                await session.execute(
                    update(EmbeddingCache)
                    .where(EmbeddingCache.id.in_([row.id for row in all_rows.values()]))
                    .values(last_used_at=created_at)
                )
                for row in all_rows.values():
                    await session.execute(
                        pg_insert(EmbeddingCacheRef)
                        .values(
                            id=uuid4(),
                            cache_id=row.id,
                            job_id=owner_id if owner_kind == "job" else None,
                            generation_id=owner_id if owner_kind == "generation" else None,
                            created_at=created_at,
                        )
                        .on_conflict_do_nothing()
                    )
                updated = await session.execute(
                    text(
                        f"UPDATE {table} SET {counter_column} = {counter_column} + :computed, "
                        f"updated_at = clock_timestamp() WHERE id = :id "
                        f"AND claim_epoch = :epoch AND stage = 'embedding' "
                        f"AND lease_until > clock_timestamp() RETURNING id"
                    ),
                    {
                        "computed": computed_here,
                        "id": owner_id,
                        "epoch": claim_epoch,
                    },
                )
                if updated.scalar_one_or_none() is None:
                    await transaction.rollback()
                    return (False, {}, computed_total)
                await transaction.commit()
                computed_total += computed_here
            except Exception:
                if transaction.is_active:
                    await transaction.rollback()
                raise
    return (True, vectors, computed_total)


async def store_sync_cache(
    session: AsyncSession,
    workspace_id: UUID,
    config: IndexConfig,
    chunks: list[ChunkDraft],
    vectors: dict[str, list[float]],
    generation_id: UUID,
    now: datetime,
) -> None:
    seen: set[str] = set()
    for chunk in chunks:
        if chunk.content_hash in seen:
            continue
        seen.add(chunk.content_hash)
        vector = validate_embedding_vector(vectors[chunk.content_hash], config.dimension)
        await session.execute(
            pg_insert(EmbeddingCache)
            .values(
                id=uuid4(),
                workspace_id=workspace_id,
                embedding_model=config.embedding_model,
                dimension=config.dimension,
                normalization=config.model_normalization,
                text_hash=chunk.content_hash,
                vector=vector,
                created_by_job_id=None,
                created_by_generation_id=generation_id,
                created_at=now,
                last_used_at=now,
            )
            .on_conflict_do_nothing()
        )


async def ensure_chunk_slice(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    source_id: UUID,
    source_version_id: UUID,
    text: str,
    page_map: Any,
    chunks: list[ChunkDraft],
    config: IndexConfig,
    parser_rev: str,
    now: datetime,
    stable_namespace: UUID | None = None,
) -> tuple[ChunkSlice, list[Chunk]]:
    validate_chunk_slice(
        text,
        chunks,
        max_tokens=config.max_tokens,
        overlap_tokens=config.overlap_tokens,
        parser_rev=parser_rev,
        dimension=config.dimension,
        page_map=page_map,
    )
    lexical_metadata = build_chunk_lexical_metadata(text, chunks)
    existing = (
        await session.execute(
            select(ChunkSlice).where(
                ChunkSlice.source_version_id == source_version_id,
                ChunkSlice.chunker_revision == config.chunker_revision,
                ChunkSlice.tokenizer_id == config.tokenizer_id,
                ChunkSlice.max_tokens == config.max_tokens,
                ChunkSlice.overlap_tokens == config.overlap_tokens,
                ChunkSlice.normalization == config.chunk_normalization,
            )
        )
    ).scalar_one_or_none()
    if existing is not None:
        rows = list(
            (
                await session.execute(
                    select(Chunk)
                    .where(Chunk.chunk_slice_id == existing.id)
                    .order_by(Chunk.position.asc())
                )
            )
            .scalars()
            .all()
        )
        if len(rows) != len(chunks):
            raise EmbeddingError("Existing chunk slice is inconsistent")
        for row, draft, metadata in zip(rows, chunks, lexical_metadata, strict=True):
            if (
                row.position != draft.position
                or row.heading != draft.heading
                or row.page != draft.page
                or row.char_start != draft.char_start
                or row.char_end != draft.char_end
                or row.token_count != draft.token_count
                or row.content_hash != draft.content_hash
                or row.normalized_text != draft.normalized_text
                or row.parser_rev != draft.parser_rev
                or row.lexical_text != metadata[0]
                or row.lexical_spans != metadata[1]
            ):
                raise EmbeddingError("Existing chunk slice does not match deterministic chunks")
        return existing, rows
    slice_row = ChunkSlice(
        id=uuid4(),
        workspace_id=workspace_id,
        source_id=source_id,
        source_version_id=source_version_id,
        chunker_revision=config.chunker_revision,
        tokenizer_id=config.tokenizer_id,
        max_tokens=config.max_tokens,
        overlap_tokens=config.overlap_tokens,
        normalization=config.chunk_normalization,
        created_at=now,
    )
    session.add(slice_row)
    await session.flush()
    rows = [
        Chunk(
            id=uuid5(stable_namespace, f"chunk:{draft.position}") if stable_namespace else uuid4(),
            workspace_id=workspace_id,
            source_id=source_id,
            source_version_id=source_version_id,
            chunk_slice_id=slice_row.id,
            position=draft.position,
            heading=draft.heading,
            page=draft.page,
            char_start=draft.char_start,
            char_end=draft.char_end,
            token_count=draft.token_count,
            normalized_text=draft.normalized_text,
            lexical_text=lexical_metadata[index][0],
            lexical_spans=lexical_metadata[index][1],
            content_hash=draft.content_hash,
            parser_rev=draft.parser_rev,
            created_at=now,
        )
        for index, draft in enumerate(chunks)
    ]
    session.add_all(rows)
    await session.flush()
    return slice_row, rows


async def publish_generation_rows(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    owner_id: UUID,
    source_id: UUID,
    source_version_id: UUID,
    text: str,
    page_map: Any,
    parser_rev: str,
    chunks: list[ChunkDraft],
    config: IndexConfig,
    vectors: dict[str, list[float]],
    model_input_count: int,
    now: datetime,
    max_attempts: int = 1,
    persist_sync_cache: bool = False,
    activate: bool = True,
    stable_namespace: UUID | None = None,
) -> IndexGeneration:
    slice_row, chunk_rows = await ensure_chunk_slice(
        session,
        workspace_id=workspace_id,
        source_id=source_id,
        source_version_id=source_version_id,
        text=text,
        page_map=page_map,
        chunks=chunks,
        config=config,
        parser_rev=parser_rev,
        now=now,
        stable_namespace=stable_namespace,
    )
    generation = IndexGeneration(
        id=uuid5(stable_namespace, "generation") if stable_namespace else uuid4(),
        workspace_id=workspace_id,
        owner_id=owner_id,
        source_id=source_id,
        source_version_id=source_version_id,
        index_config_id=config.config_id,
        embedding_model=config.embedding_model,
        dimension=config.dimension,
        metric=config.metric,
        tokenizer_id=config.tokenizer_id,
        chunker_revision=config.chunker_revision,
        max_tokens=config.max_tokens,
        overlap_tokens=config.overlap_tokens,
        normalization=config.model_normalization,
        stage="embedding",
        error_code=None,
        attempt=0,
        max_attempts=max_attempts,
        claim_epoch=0,
        lease_until=None,
        lease_renewed_at=None,
        checkpoint={},
        chunk_slice_id=slice_row.id,
        chunk_count=0,
        embedding_count=0,
        model_input_count=0,
        activate_on_ready=activate,
        expected_active_generation_id=None,
        expected_activation_revision=None,
        created_at=now,
        updated_at=now,
        completed_at=None,
    )
    session.add(generation)
    await session.flush()
    if persist_sync_cache:
        await store_sync_cache(
            session,
            workspace_id,
            config,
            chunks,
            vectors,
            generation.id,
            now,
        )
    embedding_rows: list[Embedding] = []
    for chunk_row in chunk_rows:
        vector = validate_embedding_vector(vectors[chunk_row.content_hash], config.dimension)
        embedding_rows.append(
            Embedding(
                id=uuid4(),
                workspace_id=workspace_id,
                source_id=source_id,
                source_version_id=source_version_id,
                chunk_slice_id=slice_row.id,
                index_generation_id=generation.id,
                chunk_id=chunk_row.id,
                vector=vector,
                created_at=now,
            )
        )
    session.add_all(embedding_rows)
    await session.flush()
    result = await session.execute(
        update(IndexGeneration)
        .where(IndexGeneration.id == generation.id)
        .values(
            stage="ready",
            error_code=None,
            chunk_count=len(chunk_rows),
            embedding_count=len(chunk_rows),
            model_input_count=model_input_count,
            lease_until=None,
            lease_renewed_at=None,
            completed_at=now,
            updated_at=now,
        )
        .execution_options(synchronize_session=False)
    )
    if getattr(result, "rowcount", 0) != 1:
        raise EmbeddingError("Generation ready transition failed")
    await session.flush()
    await session.refresh(generation)
    if activate:
        session.add(
            VersionIndexState(
                source_version_id=source_version_id,
                workspace_id=workspace_id,
                source_id=source_id,
                active_generation_id=generation.id,
                activation_revision=1,
                updated_at=now,
            )
        )
        await session.flush()
    return generation


async def _generation_out(
    session: AsyncSession,
    generation: IndexGeneration,
    *,
    is_active: bool | None = None,
) -> IndexGenerationOut:
    if is_active is None:
        state = await session.get(VersionIndexState, generation.source_version_id)
        is_active = state is not None and state.active_generation_id == generation.id
    retryable = (
        generation.stage == "failed"
        and generation.error_code in RETRYABLE_ERROR_CODES
        and generation.attempt < generation.max_attempts
    )
    reason = ERROR_REASONS.get(generation.error_code) if generation.error_code else None
    return IndexGenerationOut(
        generation_id=generation.id,
        source_id=generation.source_id,
        source_version_id=generation.source_version_id,
        index_config_id=generation.index_config_id,
        embedding_model=generation.embedding_model,
        dimension=generation.dimension,
        metric=generation.metric,
        tokenizer_id=generation.tokenizer_id,
        chunker_revision=generation.chunker_revision,
        max_tokens=generation.max_tokens,
        overlap_tokens=generation.overlap_tokens,
        normalization=generation.normalization,
        stage=generation.stage,
        error_code=generation.error_code,
        reason=reason,
        retryable=retryable,
        attempt=generation.attempt,
        max_attempts=generation.max_attempts,
        chunk_count=generation.chunk_count,
        embedding_count=generation.embedding_count,
        is_active=is_active,
        lease_until=generation.lease_until,
        created_at=generation.created_at,
        updated_at=generation.updated_at,
        completed_at=generation.completed_at,
    )


async def _state_snapshot(
    session: AsyncSession,
    workspace_id: UUID,
    source_version_id: UUID,
) -> tuple[UUID | None, int]:
    state = (
        await session.execute(
            select(VersionIndexState)
            .where(
                VersionIndexState.workspace_id == workspace_id,
                VersionIndexState.source_version_id == source_version_id,
            )
            .with_for_update()
        )
    ).scalar_one_or_none()
    if state is None:
        return (None, 0)
    return (state.active_generation_id, int(state.activation_revision))


async def create_reindex_request(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    source_id: UUID,
    owner_id: UUID,
    client_key: str,
    provided_fields: dict[str, Any],
    settings: Settings,
) -> IndexGenerationOut:
    from scout.workspaces_service import _lock_source_in_workspace, _require_personal_workspace

    dedup_key = compute_reindex_key(owner_id, workspace_id, client_key)
    request_hash = compute_reindex_request_hash(source_id, provided_fields)
    async with session.begin():
        workspace = await _require_personal_workspace(
            session, workspace_id, owner_id, for_update=True
        )
        source = await _lock_source_in_workspace(session, workspace, source_id, owner_id)
        existing_request = (
            await session.execute(
                select(IndexRequest).where(
                    IndexRequest.owner_id == owner_id,
                    IndexRequest.workspace_id == workspace_id,
                    IndexRequest.operation == REINDEX_OPERATION,
                    IndexRequest.dedup_key == dedup_key,
                )
            )
        ).scalar_one_or_none()
        if existing_request is not None:
            if existing_request.request_hash != request_hash:
                raise ApiError(
                    409,
                    "idempotency_conflict",
                    "Idempotency key was already used with a different request.",
                    retryable=False,
                )
            generation = await session.get(IndexGeneration, existing_request.generation_id)
            if generation is None:
                raise ApiError(404, "generation_not_found", "Resource not found", retryable=False)
            return await _generation_out(session, generation)
        if source.deleted_at is not None:
            raise ApiError(404, "source_deleted", "Source has been deleted.", retryable=False)
        if source.archived_at is not None:
            raise ApiError(
                409,
                "source_archived",
                "Archived sources cannot be reindexed.",
                retryable=False,
            )
        if source.current_version_id is None:
            raise ApiError(
                409,
                "source_not_ready",
                "Source has no current version to index.",
                retryable=False,
            )
        for field, value in provided_fields.items():
            if value is None:
                raise ApiError(
                    422,
                    "validation_error",
                    "Request validation failed",
                    retryable=False,
                    details=[
                        {
                            "loc": f"body.{field}",
                            "type": "value_error",
                            "msg": "Invalid value",
                        }
                    ],
                )
        try:
            config = resolve_index_config(settings, provided_fields)
        except IndexConfigError as exc:
            raise ApiError(
                422,
                "validation_error",
                "Request validation failed",
                retryable=False,
                details=[
                    {
                        "loc": f"body.{exc.field}",
                        "type": "value_error",
                        "msg": "Invalid value",
                    }
                ],
            ) from exc
        activate_value = provided_fields.get("activate_on_ready")
        if activate_value is not None and not isinstance(activate_value, bool):
            raise ApiError(
                422,
                "validation_error",
                "Request validation failed",
                retryable=False,
                details=[
                    {
                        "loc": "body.activate_on_ready",
                        "type": "bool_type",
                        "msg": "Input must be a boolean",
                    }
                ],
            )
        config_id = config.config_id
        version_id = source.current_version_id
        generation = (
            await session.execute(
                select(IndexGeneration)
                .where(
                    IndexGeneration.workspace_id == workspace_id,
                    IndexGeneration.source_version_id == version_id,
                    IndexGeneration.index_config_id == config_id,
                )
                .with_for_update()
            )
        ).scalar_one_or_none()
        now = _now()
        if generation is None:
            activate_flag = bool(activate_value) if activate_value is not None else False
            expected_id, expected_revision = (
                await _state_snapshot(session, workspace_id, version_id)
                if activate_flag
                else (None, None)
            )
            generation = IndexGeneration(
                id=uuid4(),
                workspace_id=workspace_id,
                owner_id=owner_id,
                source_id=source_id,
                source_version_id=version_id,
                index_config_id=config_id,
                embedding_model=config.embedding_model,
                dimension=config.dimension,
                metric=config.metric,
                tokenizer_id=config.tokenizer_id,
                chunker_revision=config.chunker_revision,
                max_tokens=config.max_tokens,
                overlap_tokens=config.overlap_tokens,
                normalization=config.model_normalization,
                stage="queued",
                error_code=None,
                attempt=0,
                max_attempts=settings.job_max_attempts,
                claim_epoch=0,
                lease_until=None,
                lease_renewed_at=None,
                checkpoint={},
                chunk_slice_id=None,
                chunk_count=0,
                embedding_count=0,
                model_input_count=0,
                activate_on_ready=activate_flag,
                expected_active_generation_id=expected_id,
                expected_activation_revision=expected_revision,
                created_at=now,
                updated_at=now,
                completed_at=None,
            )
            session.add(generation)
            await session.flush()
        elif generation.stage in {"queued", "chunking", "embedding"}:
            if activate_value is not None:
                generation.activate_on_ready = bool(activate_value)
                if generation.activate_on_ready:
                    expected_id, expected_revision = await _state_snapshot(
                        session, workspace_id, version_id
                    )
                    generation.expected_active_generation_id = expected_id
                    generation.expected_activation_revision = expected_revision
                else:
                    generation.expected_active_generation_id = None
                    generation.expected_activation_revision = None
                generation.updated_at = now
                await session.flush()
        elif generation.stage == "failed":
            generation.stage = "queued"
            generation.attempt = 0
            generation.error_code = None
            generation.lease_until = None
            generation.lease_renewed_at = None
            generation.completed_at = None
            generation.updated_at = now
            activate_flag = bool(activate_value) if activate_value is not None else False
            generation.activate_on_ready = activate_flag
            if activate_flag:
                expected_id, expected_revision = await _state_snapshot(
                    session, workspace_id, version_id
                )
                generation.expected_active_generation_id = expected_id
                generation.expected_activation_revision = expected_revision
            else:
                generation.expected_active_generation_id = None
                generation.expected_activation_revision = None
            await session.flush()
        req = IndexRequest(
            id=uuid4(),
            owner_id=owner_id,
            workspace_id=workspace_id,
            operation=REINDEX_OPERATION,
            dedup_key=dedup_key,
            request_hash=request_hash,
            generation_id=generation.id,
            created_at=now,
        )
        session.add(req)
        await session.flush()
        return await _generation_out(session, generation)


async def list_generations(
    session: AsyncSession,
    workspace_id: UUID,
    source_id: UUID,
    owner_id: UUID,
    limit: int,
    offset: int,
) -> IndexGenerationListOut:
    from scout.db import consistent_read_transaction
    from scout.workspaces_service import _require_personal_workspace

    async with consistent_read_transaction(session):
        workspace = await _require_personal_workspace(session, workspace_id, owner_id)
        source = (
            await session.execute(
                select(Source).where(
                    Source.id == source_id,
                    Source.workspace_id == workspace.id,
                    Source.owner_id == owner_id,
                )
            )
        ).scalar_one_or_none()
        if source is None:
            raise ApiError(404, "source_not_found", "Resource not found", retryable=False)
        if source.deleted_at is not None:
            raise ApiError(404, "source_deleted", "Source has been deleted.", retryable=False)
        total = int(
            (
                await session.execute(
                    select(func.count(IndexGeneration.id)).where(
                        IndexGeneration.workspace_id == workspace.id,
                        IndexGeneration.source_id == source.id,
                    )
                )
            ).scalar_one()
        )
        rows = list(
            (
                await session.execute(
                    select(IndexGeneration)
                    .where(
                        IndexGeneration.workspace_id == workspace.id,
                        IndexGeneration.source_id == source.id,
                    )
                    .order_by(IndexGeneration.created_at.desc(), IndexGeneration.id.asc())
                    .limit(limit)
                    .offset(offset)
                )
            )
            .scalars()
            .all()
        )
        active_states = {
            row.source_version_id: row.active_generation_id
            for row in (
                (
                    await session.execute(
                        select(VersionIndexState).where(
                            VersionIndexState.workspace_id == workspace.id,
                            VersionIndexState.source_id == source.id,
                        )
                    )
                )
                .scalars()
                .all()
            )
        }
        items = [
            await _generation_out(
                session,
                row,
                is_active=active_states.get(row.source_version_id) == row.id,
            )
            for row in rows
        ]
        return IndexGenerationListOut(
            items=items,
            pagination=PaginationOut(limit=limit, offset=offset, total=total),
        )


async def get_generation(
    session: AsyncSession,
    generation_id: UUID,
    owner_id: UUID,
) -> IndexGenerationOut:
    row = (
        await session.execute(select(IndexGeneration).where(IndexGeneration.id == generation_id))
    ).scalar_one_or_none()
    if row is None or row.owner_id != owner_id:
        raise ApiError(404, "generation_not_found", "Resource not found", retryable=False)
    if row.workspace_id == DEMO_WORKSPACE_ID:
        raise ApiError(
            403,
            "demo_workspace_read_only",
            "Demo workspace is read-only",
            retryable=False,
        )
    return await _generation_out(session, row)


async def activate_generation(
    session: AsyncSession,
    workspace_id: UUID,
    source_id: UUID,
    generation_id: UUID,
    owner_id: UUID,
) -> IndexGenerationOut:
    from scout.workspaces_service import _lock_source_in_workspace, _require_personal_workspace

    async with session.begin():
        workspace = await _require_personal_workspace(
            session, workspace_id, owner_id, for_update=True
        )
        source = await _lock_source_in_workspace(session, workspace, source_id, owner_id)
        if source.deleted_at is not None:
            raise ApiError(404, "source_deleted", "Source has been deleted.", retryable=False)
        generation = (
            await session.execute(
                select(IndexGeneration)
                .where(
                    IndexGeneration.id == generation_id,
                    IndexGeneration.workspace_id == workspace.id,
                    IndexGeneration.source_id == source.id,
                )
                .with_for_update()
            )
        ).scalar_one_or_none()
        if generation is None:
            raise ApiError(404, "generation_not_found", "Resource not found", retryable=False)
        if generation.stage != "ready":
            raise ApiError(
                409,
                "generation_not_ready",
                "Index generation is not ready.",
                retryable=False,
            )
        state = (
            await session.execute(
                select(VersionIndexState)
                .where(
                    VersionIndexState.workspace_id == workspace.id,
                    VersionIndexState.source_id == source.id,
                    VersionIndexState.source_version_id == generation.source_version_id,
                )
                .with_for_update()
            )
        ).scalar_one_or_none()
        now = _now()
        if state is None:
            state = VersionIndexState(
                source_version_id=generation.source_version_id,
                workspace_id=workspace.id,
                source_id=source.id,
                active_generation_id=generation.id,
                activation_revision=1,
                updated_at=now,
            )
            session.add(state)
        else:
            state.active_generation_id = generation.id
            state.activation_revision = int(state.activation_revision) + 1
            state.updated_at = now
        await session.flush()
        return await _generation_out(session, generation, is_active=True)


__all__ = [
    "INDEX_CONFIG_FIELDS",
    "IndexConfig",
    "IndexConfigError",
    "REINDEX_OPERATION",
    "activate_generation",
    "build_chunks",
    "cleanup_unreferenced_embedding_cache",
    "compute_reindex_key",
    "compute_reindex_request_hash",
    "config_from_job_snapshot",
    "config_snapshot_for_job",
    "create_reindex_request",
    "default_index_config",
    "embed_chunks_fenced",
    "ensure_chunk_slice",
    "get_generation",
    "index_config_from_generation",
    "list_generations",
    "precompute_embeddings",
    "precompute_embeddings_with_session",
    "publish_generation_rows",
    "resolve_index_config",
    "store_sync_cache",
    "validate_embedding_vector",
]
