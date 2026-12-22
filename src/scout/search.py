import asyncio
import hashlib
from dataclasses import dataclass, field, replace
from typing import Any
from uuid import UUID

from sqlalchemy import Text, and_, select, text
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql import bindparam

from scout.embedding import (
    MODEL_NORMALIZATION_ID,
    SUPPORTED_EMBEDDING_MODELS,
    EmbeddingError,
    embedding_model_for,
)
from scout.errors import ApiError
from scout.hybrid import (
    BASE_POOL_LIMIT,
    FUSED_CANDIDATE_LIMIT,
    FUSION_CONFIG,
    HYBRID_RETRIEVAL_MODE,
    LEXICAL_CONFIG,
    LEXICAL_RETRIEVAL_MODE,
    RERANKER_CONFIG,
    RERANKER_NAMES,
    SEARCH_STRATEGIES,
    VECTOR_RETRIEVAL_MODE,
    RankedCandidate,
    candidate_diagnostics,
    copy_diagnostics,
    finalize_candidate,
    rerank_candidates,
    rrf_fuse,
)
from scout.indexing import validate_embedding_vector
from scout.lexical import (
    LEXICAL_NORMALIZATION_REV,
    MAX_LEXICAL_QUERY_TERMS,
)
from scout.lexical import query_terms as lexical_query_terms
from scout.limits import (
    DEFAULT_SEARCH_LIMIT,
    MAX_DISPLAY_HEADING_CHARS,
    MAX_DISPLAY_QUOTE_CHARS,
    MAX_RETRIEVAL_CANDIDATES,
)
from scout.models import (
    Chunk,
    Content,
    IndexGeneration,
    Source,
    SourceVersion,
    VersionIndexState,
)
from scout.vector import vector_literal

KINDS = ("vacancy", "resume", "project", "course", "note")
VECTOR_MODES = ("vector-exact-v1",)


@dataclass(frozen=True, slots=True)
class Passage:
    chunk_id: UUID
    source_id: UUID
    version_id: UUID
    generation_id: UUID
    index_config_id: str
    kind: str
    source_title: str
    revision: int
    position: int
    heading: str | None
    page: int | None
    char_start: int
    char_end: int
    token_count: int
    quote: str
    content_hash: str
    score: float
    rank: int
    page_map: dict[str, Any] = field(default_factory=dict, compare=False, repr=False)
    lexical_spans: dict[str, Any] = field(default_factory=dict, compare=False, repr=False)
    diagnostics: dict[str, Any] = field(default_factory=dict, compare=False, repr=False)


@dataclass(frozen=True, slots=True)
class SearchResult:
    candidates: list[Passage]
    vector_space: dict[str, Any] | None
    coverage: dict[str, Any]
    retrieval_config: dict[str, Any]
    corpus_revision: str
    strategy: str = "vector"
    reranker: str = "none"
    diagnostics: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class SearchComparison:
    vector_space: dict[str, Any] | None
    coverage: dict[str, Any]
    corpus_revision: str
    limit: int
    diagnostics: dict[str, Any]
    strategies: dict[str, SearchResult]


class QueryEmbeddingError(ValueError):
    pass


def display_heading(value: str | None) -> str | None:
    if value is None or len(value) > MAX_DISPLAY_HEADING_CHARS:
        return None
    return value


def display_quote(value: str) -> tuple[str | None, bool]:
    if len(value) > MAX_DISPLAY_QUOTE_CHARS:
        return None, True
    return value, False


def empty_skipped() -> dict[str, int]:
    return {
        "deleted": 0,
        "archived": 0,
        "excluded": 0,
        "no_current_version": 0,
        "unindexed": 0,
        "unsupported_model": 0,
        "incompatible_generation": 0,
        "oversized_passage": 0,
        "authorization_dropped": 0,
    }


def corpus_digest(rows: list[dict[str, Any]]) -> str:
    lines = sorted(
        f"{row['workspace_id']}|{row['source_id']}|{row['version_id']}|"
        f"{row['content_hash']}|{row['generation_id']}|{row['kind']}"
        for row in rows
    )
    joined = "\n".join(lines).encode("utf-8")
    return "sha256:" + hashlib.sha256(joined).hexdigest()


async def validate_filter_sources(
    session: AsyncSession,
    workspace_id: UUID,
    owner_id: UUID,
    source_ids: tuple[UUID, ...] | None,
) -> None:
    if not source_ids:
        return
    rows = (
        await session.execute(
            select(Source.id, Source.deleted_at).where(
                Source.workspace_id == workspace_id,
                Source.owner_id == owner_id,
                Source.id.in_(list(source_ids)),
            )
        )
    ).all()
    found = {row[0]: row[1] for row in rows}
    for source_id in source_ids:
        if source_id not in found:
            raise ApiError(404, "source_not_found", "Resource not found", retryable=False)
        if found[source_id] is not None:
            raise ApiError(404, "source_deleted", "Source has been deleted", retryable=False)


async def load_workspace_scope(
    session: AsyncSession,
    workspace_id: UUID,
    owner_id: UUID,
) -> None:
    from scout.workspaces_service import _require_personal_workspace

    await _require_personal_workspace(session, workspace_id, owner_id, for_update=False)


async def _load_scope_rows(
    session: AsyncSession,
    workspace_id: UUID,
    owner_id: UUID,
    source_ids: tuple[UUID, ...] | None,
    kinds: tuple[str, ...] | None,
) -> list[Any]:
    sv_join = and_(
        SourceVersion.id == Source.current_version_id,
        SourceVersion.workspace_id == Source.workspace_id,
        SourceVersion.source_id == Source.id,
    )
    vis_join = and_(
        VersionIndexState.source_version_id == SourceVersion.id,
        VersionIndexState.workspace_id == Source.workspace_id,
        VersionIndexState.source_id == Source.id,
    )
    gen_join = and_(
        IndexGeneration.id == VersionIndexState.active_generation_id,
        IndexGeneration.workspace_id == Source.workspace_id,
        IndexGeneration.source_id == Source.id,
        IndexGeneration.source_version_id == SourceVersion.id,
    )
    statement = (
        select(
            Source.id.label("source_id"),
            Source.kind,
            Source.deleted_at,
            Source.archived_at,
            Source.excluded,
            Source.current_version_id,
            Source.title.label("source_title"),
            SourceVersion.id.label("version_id"),
            SourceVersion.content_hash,
            SourceVersion.revision,
            SourceVersion.page_map.label("version_page_map"),
            VersionIndexState.active_generation_id,
            IndexGeneration.id.label("generation_id"),
            IndexGeneration.stage.label("generation_stage"),
            IndexGeneration.embedding_model,
            IndexGeneration.dimension,
            IndexGeneration.metric,
            IndexGeneration.normalization,
            IndexGeneration.index_config_id,
            IndexGeneration.workspace_id.label("generation_workspace_id"),
            IndexGeneration.source_id.label("generation_source_id"),
            IndexGeneration.source_version_id.label("generation_version_id"),
            IndexGeneration.chunk_slice_id,
            IndexGeneration.stage,
        )
        .select_from(Source)
        .outerjoin(SourceVersion, sv_join)
        .outerjoin(VersionIndexState, vis_join)
        .outerjoin(IndexGeneration, gen_join)
        .where(
            Source.workspace_id == workspace_id,
            Source.owner_id == owner_id,
        )
        .order_by(Source.id.asc())
    )
    if source_ids is not None:
        statement = statement.where(Source.id.in_(list(source_ids)))
    if kinds is not None:
        statement = statement.where(Source.kind.in_(list(kinds)))
    return list((await session.execute(statement)).all())


def _space_key(row: Any) -> tuple[str, int, str, str]:
    return (
        str(row.embedding_model),
        int(row.dimension),
        str(row.metric),
        str(row.normalization),
    )


def _choose_space(
    groups: dict[tuple[str, int, str, str], list[Any]],
    settings: Any,
) -> tuple[str, int, str, str] | None:
    if not groups:
        return None
    default_space = (
        settings.embedding_model,
        int(settings.embedding_dimension),
        "cosine",
        MODEL_NORMALIZATION_ID,
    )
    if default_space in groups:
        return default_space
    return sorted(
        groups,
        key=lambda key: (-len(groups[key]), -key[1], key[0], key[2], key[3]),
    )[0]


@dataclass(frozen=True, slots=True)
class _SearchContext:
    workspace_id: UUID
    owner_id: UUID
    query: str
    source_ids: tuple[UUID, ...] | None
    kinds: tuple[str, ...] | None
    chosen: tuple[str, int, str, str] | None
    chosen_rows: list[Any]
    vector_space: dict[str, Any] | None
    coverage: dict[str, Any]
    corpus_revision: str
    page_maps: dict[UUID, dict[str, Any]]
    query_terms: list[str]
    query_terms_truncated: bool
    oversized_query_terms: int
    pool_limit: int


def _mode_for_strategy(strategy: str) -> str:
    if strategy == "vector":
        return VECTOR_RETRIEVAL_MODE
    if strategy == "lexical":
        return LEXICAL_RETRIEVAL_MODE
    if strategy == "hybrid":
        return HYBRID_RETRIEVAL_MODE
    raise ValueError("Unsupported search strategy")


def _build_context(
    session: AsyncSession,
    settings: Any,
    workspace_id: UUID,
    owner_id: UUID,
    query: str,
    source_ids: tuple[UUID, ...] | None,
    kinds: tuple[str, ...] | None,
    *,
    pool_limit: int,
    load_scope: bool,
    rows: list[Any] | None = None,
) -> _SearchContext:
    skipped = empty_skipped()
    matched_sources = len(rows or [])
    allowed_sources = 0
    groups: dict[tuple[str, int, str, str], list[Any]] = {}
    for row in rows or []:
        if row.deleted_at is not None:
            skipped["deleted"] += 1
            continue
        if row.archived_at is not None:
            skipped["archived"] += 1
            continue
        if row.excluded:
            skipped["excluded"] += 1
            continue
        allowed_sources += 1
        if row.current_version_id is None or row.version_id is None:
            skipped["no_current_version"] += 1
            continue
        generation_valid = (
            row.active_generation_id is not None
            and row.generation_id is not None
            and row.active_generation_id == row.generation_id
            and row.generation_stage == "ready"
            and row.chunk_slice_id is not None
            and row.generation_workspace_id == workspace_id
            and row.generation_source_id == row.source_id
            and row.generation_version_id == row.version_id
            and row.metric == "cosine"
        )
        if not generation_valid:
            skipped["unindexed"] += 1
            continue
        if (
            row.embedding_model not in SUPPORTED_EMBEDDING_MODELS
            or not isinstance(row.dimension, int)
            or isinstance(row.dimension, bool)
            or not 8 <= row.dimension <= 2048
        ):
            skipped["unsupported_model"] += 1
            continue
        groups.setdefault(_space_key(row), []).append(row)
    chosen = _choose_space(groups, settings)
    chosen_rows: list[Any] = []
    if chosen is not None:
        for key, group in groups.items():
            if key == chosen:
                chosen_rows.extend(group)
            else:
                skipped["incompatible_generation"] += len(group)
    chosen_rows.sort(key=lambda row: str(row.source_id))
    digest_rows = [
        {
            "workspace_id": workspace_id,
            "source_id": row.source_id,
            "version_id": row.version_id,
            "content_hash": row.content_hash,
            "generation_id": row.generation_id,
            "kind": row.kind,
        }
        for row in chosen_rows
    ]
    revision = corpus_digest(digest_rows)
    vector_space = (
        {
            "embedding_model": chosen[0],
            "dimension": chosen[1],
            "metric": chosen[2],
            "normalization": chosen[3],
        }
        if chosen is not None
        else None
    )
    coverage: dict[str, Any] = {
        "matched_sources": matched_sources,
        "allowed_sources": allowed_sources,
        "searchable_sources": len(chosen_rows),
        "candidate_count": 0,
        "selected_passages": 0,
        "context_tokens": 0,
        "skipped": skipped,
        "corpus_revision": revision,
    }
    terms, truncated, oversized = lexical_query_terms(query)
    return _SearchContext(
        workspace_id=workspace_id,
        owner_id=owner_id,
        query=query,
        source_ids=source_ids,
        kinds=kinds,
        chosen=chosen,
        chosen_rows=chosen_rows,
        vector_space=vector_space,
        coverage=coverage,
        corpus_revision=revision,
        page_maps={row.version_id: dict(row.version_page_map or {}) for row in chosen_rows},
        query_terms=terms,
        query_terms_truncated=truncated,
        oversized_query_terms=oversized,
        pool_limit=min(max(pool_limit, 1), MAX_RETRIEVAL_CANDIDATES),
    )


async def _prepare_context(
    session: AsyncSession,
    settings: Any,
    workspace_id: UUID,
    owner_id: UUID,
    query: str,
    source_ids: tuple[UUID, ...] | None,
    kinds: tuple[str, ...] | None,
    *,
    pool_limit: int,
) -> _SearchContext:
    await load_workspace_scope(session, workspace_id, owner_id)
    rows = await _load_scope_rows(session, workspace_id, owner_id, source_ids, kinds)
    return _build_context(
        session,
        settings,
        workspace_id,
        owner_id,
        query,
        source_ids,
        kinds,
        pool_limit=pool_limit,
        load_scope=False,
        rows=rows,
    )


async def _query_vector(
    session: AsyncSession,
    ctx: _SearchContext,
    query_literal: str,
) -> list[Passage]:
    if ctx.chosen is None or not ctx.chosen_rows:
        return []
    passages = await _vector_query(
        session,
        workspace_id=ctx.workspace_id,
        owner_id=ctx.owner_id,
        source_ids=ctx.source_ids,
        kinds=ctx.kinds,
        space=ctx.chosen,
        query_literal=query_literal,
        pool_limit=ctx.pool_limit,
    )
    return [
        replace(passage, page_map=ctx.page_maps.get(passage.version_id, {})) for passage in passages
    ]


async def _query_lexical(session: AsyncSession, ctx: _SearchContext) -> list[Passage]:
    if ctx.chosen is None or not ctx.chosen_rows or not ctx.query_terms:
        return []
    passages = await _lexical_query(
        session,
        workspace_id=ctx.workspace_id,
        owner_id=ctx.owner_id,
        source_ids=ctx.source_ids,
        kinds=ctx.kinds,
        space=ctx.chosen,
        query_terms=ctx.query_terms,
        pool_limit=ctx.pool_limit,
    )
    return [
        replace(passage, page_map=ctx.page_maps.get(passage.version_id, {})) for passage in passages
    ]


async def _embed_query_vector(ctx: _SearchContext) -> str:
    if ctx.chosen is None or not ctx.chosen_rows:
        return ""
    embedding_model = embedding_model_for(ctx.chosen[0], ctx.chosen[1])
    try:
        vectors = await asyncio.to_thread(embedding_model.embed, [ctx.query])
        query_vector = validate_embedding_vector(vectors[0], ctx.chosen[1])
    except (EmbeddingError, ValueError) as exc:
        raise QueryEmbeddingError("Query could not be embedded") from exc
    return vector_literal(query_vector)


def _lexical_diagnostics(ctx: _SearchContext, include_query_terms: bool) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "dictionary": LEXICAL_CONFIG["dictionary"],
        "normalization": LEXICAL_NORMALIZATION_REV,
        "ranking": LEXICAL_CONFIG["ranking"],
        "query_term_count": len(ctx.query_terms),
        "query_terms_truncated": ctx.query_terms_truncated,
        "oversized_query_terms": ctx.oversized_query_terms,
    }
    if include_query_terms:
        payload["query_terms"] = list(ctx.query_terms)
    return payload


def _strategy_config(
    ctx: _SearchContext,
    strategy: str,
    reranker: str,
    *,
    limit_value: int,
    counts: dict[str, Any] | None = None,
) -> dict[str, Any]:
    config: dict[str, Any] = {
        "mode": _mode_for_strategy(strategy),
        "strategy": strategy,
        "reranker": reranker,
        "embedding_model": ctx.chosen[0] if ctx.chosen else None,
        "dimension": ctx.chosen[1] if ctx.chosen else None,
        "metric": ctx.chosen[2] if ctx.chosen else None,
        "normalization": ctx.chosen[3] if ctx.chosen else None,
        "limit": limit_value,
        "candidate_limit": ctx.pool_limit,
        "base_pool_limit": ctx.pool_limit,
        "fused_candidate_limit": FUSED_CANDIDATE_LIMIT if strategy == "hybrid" else None,
        "lexical_config": {
            **LEXICAL_CONFIG,
            "query_term_limit": MAX_LEXICAL_QUERY_TERMS,
            "query_term_count": len(ctx.query_terms),
            "query_terms_truncated": ctx.query_terms_truncated,
            "oversized_query_terms": ctx.oversized_query_terms,
        },
        "fusion": FUSION_CONFIG if strategy == "hybrid" else None,
        "reranker_config": RERANKER_CONFIG if reranker != "none" else {"name": "none"},
    }
    if counts is not None:
        config["counts"] = counts
    return config


def _single_counts(
    strategy: str,
    vector_pool: list[Passage],
    lexical_pool: list[Passage],
    fused: list[RankedCandidate],
    final_candidates: list[RankedCandidate],
) -> dict[str, Any]:
    returned = len(final_candidates)
    counts: dict[str, Any] = {"vector": None, "lexical": None, "hybrid": None}
    if strategy == "vector":
        counts["vector"] = {
            "pool_count": len(vector_pool),
            "candidate_count": returned,
            "returned_count": returned,
        }
    elif strategy == "lexical":
        counts["lexical"] = {
            "pool_count": len(lexical_pool),
            "candidate_count": returned,
            "returned_count": returned,
        }
    else:
        counts["vector"] = {
            "pool_count": len(vector_pool),
            "candidate_count": None,
            "returned_count": sum(
                1
                for item in final_candidates
                if isinstance(item.diagnostics.get("vector"), dict)
                and item.diagnostics["vector"].get("rank") is not None
            ),
        }
        counts["lexical"] = {
            "pool_count": len(lexical_pool),
            "candidate_count": None,
            "returned_count": sum(
                1
                for item in final_candidates
                if isinstance(item.diagnostics.get("lexical"), dict)
                and item.diagnostics["lexical"].get("rank") is not None
            ),
        }
        counts["hybrid"] = {
            "pool_count": len(fused),
            "candidate_count": returned,
            "returned_count": returned,
        }
    return counts


def normalize_stored_spans(payload: Any) -> dict[str, Any]:
    if (
        isinstance(payload, dict)
        and isinstance(payload.get("heading"), list)
        and isinstance(payload.get("body"), list)
    ):
        return {"heading": payload["heading"], "body": payload["body"]}
    return {"heading": [], "body": []}


def _ranked_base(passages: list[Passage], name: str) -> list[RankedCandidate]:
    results: list[RankedCandidate] = []
    for index, passage in enumerate(passages, start=1):
        rank = int(passage.rank or index)
        score = float(passage.score)
        diagnostics = candidate_diagnostics()
        diagnostics[name] = {"rank": rank, "score": score}
        results.append(finalize_candidate(passage, score, rank, diagnostics))
    return results


def _finalize_single(
    entries: list[RankedCandidate],
    *,
    limit: int,
) -> list[RankedCandidate]:
    sliced = entries[:limit]
    final: list[RankedCandidate] = []
    for rank, entry in enumerate(sliced, start=1):
        diagnostics = copy_diagnostics(entry.diagnostics)
        diagnostics["final"] = {"rank": rank, "score": float(entry.score)}
        final.append(
            RankedCandidate(
                passage=entry.passage,
                score=float(entry.score),
                rank=rank,
                diagnostics=diagnostics,
            )
        )
    return final


def _materialize(
    ctx: _SearchContext,
    ranked: list[RankedCandidate],
) -> list[Passage]:
    return [
        replace(
            item.passage,
            score=float(item.score),
            rank=int(item.rank),
            diagnostics=item.diagnostics,
        )
        for item in ranked
    ]


async def search_corpus(
    session: AsyncSession,
    settings: Any,
    workspace_id: UUID,
    owner_id: UUID,
    query: str,
    source_ids: tuple[UUID, ...] | None,
    kinds: tuple[str, ...] | None,
    *,
    limit: int = DEFAULT_SEARCH_LIMIT,
    pool_limit: int = MAX_RETRIEVAL_CANDIDATES,
    requested_limit: int | None = None,
    strategy: str = "hybrid",
    reranker: str = "none",
    include_query_terms: bool = False,
) -> SearchResult:
    if strategy not in SEARCH_STRATEGIES:
        raise ValueError("Unsupported search strategy")
    if reranker not in RERANKER_NAMES:
        raise ValueError("Unsupported reranker")
    ctx = await _prepare_context(
        session,
        settings,
        workspace_id,
        owner_id,
        query,
        source_ids,
        kinds,
        pool_limit=pool_limit,
    )
    vector_pool: list[Passage] = []
    lexical_pool: list[Passage] = []
    fused: list[RankedCandidate] = []
    query_literal = await _embed_query_vector(ctx) if strategy in {"vector", "hybrid"} else ""
    if strategy in {"vector", "hybrid"}:
        vector_pool = await _query_vector(session, ctx, query_literal)
    if strategy in {"lexical", "hybrid"}:
        lexical_pool = await _query_lexical(session, ctx)
    if strategy == "vector":
        base_ranked = _ranked_base(vector_pool, "vector")
    elif strategy == "lexical":
        base_ranked = _ranked_base(lexical_pool, "lexical")
    else:
        fused = rrf_fuse(
            vector_pool,
            lexical_pool,
            base_pool_limit=ctx.pool_limit,
            fused_candidate_limit=FUSED_CANDIDATE_LIMIT,
        )
        base_ranked = fused
    if reranker == "none":
        ranked = rerank_candidates(base_ranked, query, reranker="none")
    else:
        ranked = rerank_candidates(base_ranked, query, reranker=reranker)
    effective_limit = min(limit, FUSED_CANDIDATE_LIMIT) if strategy == "hybrid" else limit
    final_ranked = _finalize_single(ranked, limit=max(1, effective_limit))
    counts = _single_counts(
        strategy,
        vector_pool,
        lexical_pool,
        fused,
        final_ranked,
    )
    config = _strategy_config(
        ctx,
        strategy,
        reranker,
        limit_value=requested_limit if requested_limit is not None else limit,
        counts=counts,
    )
    coverage = dict(ctx.coverage)
    coverage["skipped"] = dict(ctx.coverage["skipped"])
    coverage["candidate_count"] = len(final_ranked)
    diagnostics = {
        "policy": {"strategy": strategy, "reranker": reranker},
        "lexical": _lexical_diagnostics(ctx, include_query_terms),
        "fusion": FUSION_CONFIG if strategy == "hybrid" else None,
        "reranking": {
            "name": reranker,
            "weights": RERANKER_CONFIG["weights"] if reranker != "none" else None,
        },
        "counts": counts,
    }
    return SearchResult(
        candidates=_materialize(ctx, final_ranked),
        vector_space=ctx.vector_space,
        coverage=coverage,
        retrieval_config=config,
        corpus_revision=ctx.corpus_revision,
        strategy=strategy,
        reranker=reranker,
        diagnostics=diagnostics,
    )


async def compare_search_corpus(
    session: AsyncSession,
    settings: Any,
    workspace_id: UUID,
    owner_id: UUID,
    query: str,
    source_ids: tuple[UUID, ...] | None,
    kinds: tuple[str, ...] | None,
    *,
    limit: int = FUSED_CANDIDATE_LIMIT,
    pool_limit: int = BASE_POOL_LIMIT,
    include_query_terms: bool = False,
) -> SearchComparison:
    ctx = await _prepare_context(
        session,
        settings,
        workspace_id,
        owner_id,
        query,
        source_ids,
        kinds,
        pool_limit=pool_limit,
    )
    query_literal = await _embed_query_vector(ctx)
    vector_pool = await _query_vector(session, ctx, query_literal)
    lexical_pool = await _query_lexical(session, ctx)
    fused = rrf_fuse(
        vector_pool,
        lexical_pool,
        base_pool_limit=ctx.pool_limit,
        fused_candidate_limit=FUSED_CANDIDATE_LIMIT,
    )
    vector_rank = {
        passage.chunk_id: (int(passage.rank), float(passage.score)) for passage in vector_pool
    }
    lexical_rank = {
        passage.chunk_id: (int(passage.rank), float(passage.score)) for passage in lexical_pool
    }
    hybrid_rank = {item.passage.chunk_id: (int(item.rank), float(item.score)) for item in fused}
    effective_limit = min(max(limit, 1), FUSED_CANDIDATE_LIMIT)
    strategies: dict[str, SearchResult] = {}
    counts: dict[str, Any] = {}
    for name, pool in (("vector", vector_pool), ("lexical", lexical_pool)):
        selected: list[RankedCandidate] = []
        for index, passage in enumerate(pool[:effective_limit], start=1):
            diagnostics = candidate_diagnostics()
            if passage.chunk_id in vector_rank:
                vrank, vscore = vector_rank[passage.chunk_id]
                diagnostics["vector"] = {"rank": vrank, "score": vscore}
            if passage.chunk_id in lexical_rank:
                lrank, lscore = lexical_rank[passage.chunk_id]
                diagnostics["lexical"] = {"rank": lrank, "score": lscore}
            if passage.chunk_id in hybrid_rank:
                hrank, hscore = hybrid_rank[passage.chunk_id]
                diagnostics["hybrid"] = {"rank": hrank, "score": hscore}
            score = float(passage.score)
            selected.append(finalize_candidate(passage, score, index, diagnostics))
        final = _finalize_single(selected, limit=effective_limit)
        strategy_counts = {
            "pool_count": len(pool),
            "candidate_count": len(final),
            "returned_count": len(final),
        }
        counts[name] = strategy_counts
        coverage = dict(ctx.coverage)
        coverage["skipped"] = dict(ctx.coverage["skipped"])
        coverage["candidate_count"] = len(final)
        strategies[name] = SearchResult(
            candidates=_materialize(ctx, final),
            vector_space=ctx.vector_space,
            coverage=coverage,
            retrieval_config=_strategy_config(
                ctx,
                name,
                "none",
                limit_value=effective_limit,
                counts={name: strategy_counts},
            ),
            corpus_revision=ctx.corpus_revision,
            strategy=name,
            reranker="none",
            diagnostics={"counts": strategy_counts},
        )
    hybrid_selected: list[RankedCandidate] = []
    for index, item in enumerate(fused[:effective_limit], start=1):
        diagnostics = copy_diagnostics(item.diagnostics)
        chunk_id = item.passage.chunk_id
        if chunk_id in vector_rank:
            vrank, vscore = vector_rank[chunk_id]
            diagnostics["vector"] = {"rank": vrank, "score": vscore}
        if chunk_id in lexical_rank:
            lrank, lscore = lexical_rank[chunk_id]
            diagnostics["lexical"] = {"rank": lrank, "score": lscore}
        if chunk_id in hybrid_rank:
            hrank, hscore = hybrid_rank[chunk_id]
            diagnostics["hybrid"] = {"rank": hrank, "score": hscore}
        hybrid_selected.append(
            finalize_candidate(item.passage, float(item.score), index, diagnostics)
        )
    final_hybrid = _finalize_single(hybrid_selected, limit=effective_limit)
    hybrid_counts = {
        "pool_count": len(fused),
        "candidate_count": len(final_hybrid),
        "returned_count": len(final_hybrid),
    }
    counts["hybrid"] = hybrid_counts
    hybrid_coverage = dict(ctx.coverage)
    hybrid_coverage["skipped"] = dict(ctx.coverage["skipped"])
    hybrid_coverage["candidate_count"] = len(final_hybrid)
    strategies["hybrid"] = SearchResult(
        candidates=_materialize(ctx, final_hybrid),
        vector_space=ctx.vector_space,
        coverage=hybrid_coverage,
        retrieval_config=_strategy_config(
            ctx,
            "hybrid",
            "none",
            limit_value=effective_limit,
            counts={"hybrid": hybrid_counts},
        ),
        corpus_revision=ctx.corpus_revision,
        strategy="hybrid",
        reranker="none",
        diagnostics={"counts": hybrid_counts},
    )
    unique_ids = {
        candidate.chunk_id for result in strategies.values() for candidate in result.candidates
    }
    coverage = dict(ctx.coverage)
    coverage["skipped"] = dict(ctx.coverage["skipped"])
    coverage["candidate_count"] = len(unique_ids)
    diagnostics = {
        "lexical": _lexical_diagnostics(ctx, include_query_terms),
        "fusion": FUSION_CONFIG,
        "reranking": {"name": "none", "weights": None},
        "counts": counts,
    }
    return SearchComparison(
        vector_space=ctx.vector_space,
        coverage=coverage,
        corpus_revision=ctx.corpus_revision,
        limit=effective_limit,
        diagnostics=diagnostics,
        strategies=strategies,
    )


async def _lexical_query(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    owner_id: UUID,
    source_ids: tuple[UUID, ...] | None,
    kinds: tuple[str, ...] | None,
    space: tuple[str, int, str, str],
    query_terms: list[str],
    pool_limit: int,
) -> list[Passage]:
    if not query_terms:
        return []
    clauses: list[str] = []
    params: dict[str, Any] = {
        "workspace_id": workspace_id,
        "owner_id": owner_id,
        "space_model": space[0],
        "dimension": space[1],
        "space_metric": space[2],
        "space_normalization": space[3],
        "query_terms": list(query_terms),
        "pool_limit": pool_limit,
    }
    if kinds is not None:
        clauses.append("AND s.kind = ANY(:kinds)")
        params["kinds"] = list(kinds)
    if source_ids is not None:
        clauses.append("AND s.id = ANY(:source_ids)")
        params["source_ids"] = list(source_ids)
    sql = f"""
        WITH eligible_slices AS MATERIALIZED (
            SELECT
                g.id AS generation_id,
                g.index_config_id AS index_config_id,
                g.chunk_slice_id AS chunk_slice_id,
                e.chunk_id AS chunk_id,
                s.id AS source_id,
                s.kind AS kind,
                s.title AS source_title,
                sv.id AS version_id,
                sv.revision AS revision
            FROM sources s
            JOIN source_versions sv
              ON sv.id = s.current_version_id
             AND sv.workspace_id = s.workspace_id
             AND sv.source_id = s.id
            JOIN version_index_state vis
              ON vis.workspace_id = s.workspace_id
             AND vis.source_id = s.id
             AND vis.source_version_id = sv.id
            JOIN index_generations g
              ON g.id = vis.active_generation_id
             AND g.workspace_id = s.workspace_id
             AND g.source_id = s.id
             AND g.source_version_id = sv.id
            JOIN embeddings e
              ON e.index_generation_id = g.id
             AND e.workspace_id = s.workspace_id
             AND e.source_id = s.id
             AND e.source_version_id = sv.id
             AND e.chunk_slice_id = g.chunk_slice_id
            WHERE s.workspace_id = :workspace_id
              AND s.owner_id = :owner_id
              AND s.deleted_at IS NULL
              AND s.archived_at IS NULL
              AND s.excluded = false
              AND g.stage = 'ready'
              AND g.metric = :space_metric
              AND g.embedding_model = :space_model
              AND g.dimension = :dimension
              AND g.normalization = :space_normalization
              AND vector_dims(e.vector) = :dimension
              {"".join(clauses)}
        ),
        query AS (
            SELECT to_tsquery(
                'simple'::regconfig,
                array_to_string(CAST(:query_terms AS text[]), ' | ')
            ) AS tsq
        ),
        scored AS MATERIALIZED (
            SELECT
                c.id AS chunk_id,
                c.position AS position,
                c.heading AS heading,
                c.page AS page,
                c.char_start AS char_start,
                c.char_end AS char_end,
                c.token_count AS token_count,
                c.normalized_text AS normalized_text,
                c.content_hash AS content_hash,
                c.lexical_spans AS lexical_spans,
                es.source_id AS source_id,
                es.kind AS kind,
                es.source_title AS source_title,
                es.version_id AS version_id,
                es.revision AS revision,
                es.generation_id AS generation_id,
                es.index_config_id AS index_config_id,
                ts_rank_cd(
                    to_tsvector('simple'::regconfig, c.lexical_text),
                    query.tsq,
                    32
                ) AS score
            FROM eligible_slices es
            JOIN chunks c
              ON c.id = es.chunk_id
             AND c.workspace_id = :workspace_id
             AND c.source_id = es.source_id
             AND c.source_version_id = es.version_id
             AND c.chunk_slice_id = es.chunk_slice_id
            CROSS JOIN query
            WHERE c.lexical_text <> ''
              AND to_tsvector('simple'::regconfig, c.lexical_text) @@ query.tsq
            ORDER BY score DESC, c.id ASC
            LIMIT :pool_limit
        )
        SELECT
            chunk_id, position, heading, page, char_start, char_end, token_count,
            normalized_text, content_hash, lexical_spans, source_id, kind,
            source_title, version_id, revision, generation_id, index_config_id, score
        FROM scored
        ORDER BY score DESC, chunk_id ASC
    """
    statement = text(sql).bindparams(
        bindparam("workspace_id", type_=PG_UUID(as_uuid=True)),
        bindparam("owner_id", type_=PG_UUID(as_uuid=True)),
        bindparam("query_terms", type_=ARRAY(Text())),
    )
    if kinds is not None:
        statement = statement.bindparams(bindparam("kinds", type_=ARRAY(Text())))
    if source_ids is not None:
        statement = statement.bindparams(
            bindparam("source_ids", type_=ARRAY(PG_UUID(as_uuid=True)))
        )
    rows = list((await session.execute(statement, params)).mappings().all())
    passages: list[Passage] = []
    for index, row in enumerate(rows, start=1):
        passages.append(
            Passage(
                chunk_id=row["chunk_id"],
                source_id=row["source_id"],
                version_id=row["version_id"],
                generation_id=row["generation_id"],
                index_config_id=row["index_config_id"],
                kind=row["kind"],
                source_title=row["source_title"],
                revision=int(row["revision"]),
                position=int(row["position"]),
                heading=display_heading(row["heading"]),
                page=row["page"],
                char_start=int(row["char_start"]),
                char_end=int(row["char_end"]),
                token_count=int(row["token_count"]),
                quote=row["normalized_text"],
                content_hash=row["content_hash"],
                score=float(row["score"]),
                rank=index,
                lexical_spans=normalize_stored_spans(row["lexical_spans"]),
            )
        )
    return passages


async def _vector_query(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    owner_id: UUID,
    source_ids: tuple[UUID, ...] | None,
    kinds: tuple[str, ...] | None,
    space: tuple[str, int, str, str],
    query_literal: str,
    pool_limit: int,
) -> list[Passage]:
    clauses: list[str] = []
    params: dict[str, Any] = {
        "workspace_id": workspace_id,
        "owner_id": owner_id,
        "space_model": space[0],
        "dimension": space[1],
        "space_metric": space[2],
        "space_normalization": space[3],
        "query": query_literal,
        "pool_limit": pool_limit,
    }
    if kinds is not None:
        clauses.append("AND s.kind = ANY(:kinds)")
        params["kinds"] = list(kinds)
    if source_ids is not None:
        clauses.append("AND s.id = ANY(:source_ids)")
        params["source_ids"] = list(source_ids)
    sql = f"""
        WITH eligible AS MATERIALIZED (
            SELECT
                e.vector AS vector,
                c.id AS chunk_id,
                c.position AS position,
                c.heading AS heading,
                c.page AS page,
                c.char_start AS char_start,
                c.char_end AS char_end,
                c.token_count AS token_count,
                c.normalized_text AS normalized_text,
                c.content_hash AS content_hash,
                c.lexical_spans AS lexical_spans,
                s.id AS source_id,
                s.kind AS kind,
                s.title AS source_title,
                sv.id AS version_id,
                sv.revision AS revision,
                g.id AS generation_id,
                g.index_config_id AS index_config_id
            FROM sources s
            JOIN source_versions sv
              ON sv.id = s.current_version_id
             AND sv.workspace_id = s.workspace_id
             AND sv.source_id = s.id
            JOIN version_index_state vis
              ON vis.workspace_id = s.workspace_id
             AND vis.source_id = s.id
             AND vis.source_version_id = sv.id
            JOIN index_generations g
              ON g.id = vis.active_generation_id
             AND g.workspace_id = s.workspace_id
             AND g.source_id = s.id
             AND g.source_version_id = sv.id
            JOIN embeddings e
              ON e.index_generation_id = g.id
             AND e.workspace_id = s.workspace_id
             AND e.source_id = s.id
             AND e.source_version_id = sv.id
             AND e.chunk_slice_id = g.chunk_slice_id
            JOIN chunks c
              ON c.id = e.chunk_id
             AND c.workspace_id = s.workspace_id
             AND c.source_id = s.id
             AND c.source_version_id = sv.id
             AND c.chunk_slice_id = g.chunk_slice_id
            WHERE s.workspace_id = :workspace_id
              AND s.owner_id = :owner_id
              AND s.deleted_at IS NULL
              AND s.archived_at IS NULL
              AND s.excluded = false
              AND g.stage = 'ready'
              AND g.metric = :space_metric
              AND g.embedding_model = :space_model
              AND g.dimension = :dimension
              AND g.normalization = :space_normalization
              AND vector_dims(e.vector) = :dimension
              {"".join(clauses)}
        ),
        scored AS MATERIALIZED (
            SELECT
                eligible.*,
                CASE
                    WHEN vector_dims(eligible.vector) = :dimension
                     AND vector_norm(eligible.vector) > 0
                     AND vector_norm(CAST(:query AS vector)) > 0
                    THEN 1 - (eligible.vector <=> CAST(:query AS vector))
                    ELSE NULL
                END AS score
            FROM eligible
        )
        SELECT
            chunk_id, position, heading, page, char_start, char_end, token_count,
            normalized_text, content_hash, lexical_spans, source_id, kind, source_title, version_id,
            revision, generation_id, index_config_id, score
        FROM scored
        WHERE score IS NOT NULL
        ORDER BY score DESC, chunk_id ASC
        LIMIT :pool_limit
    """
    statement = text(sql).bindparams(
        bindparam("workspace_id", type_=PG_UUID(as_uuid=True)),
        bindparam("owner_id", type_=PG_UUID(as_uuid=True)),
    )
    if kinds is not None:
        statement = statement.bindparams(bindparam("kinds", type_=ARRAY(Text())))
    if source_ids is not None:
        statement = statement.bindparams(
            bindparam("source_ids", type_=ARRAY(PG_UUID(as_uuid=True)))
        )
    rows = list((await session.execute(statement, params)).mappings().all())
    passages: list[Passage] = []
    for index, row in enumerate(rows, start=1):
        passages.append(
            Passage(
                chunk_id=row["chunk_id"],
                source_id=row["source_id"],
                version_id=row["version_id"],
                generation_id=row["generation_id"],
                index_config_id=row["index_config_id"],
                kind=row["kind"],
                source_title=row["source_title"],
                revision=int(row["revision"]),
                position=int(row["position"]),
                heading=display_heading(row["heading"]),
                page=row["page"],
                char_start=int(row["char_start"]),
                char_end=int(row["char_end"]),
                token_count=int(row["token_count"]),
                quote=row["normalized_text"],
                content_hash=row["content_hash"],
                score=float(row["score"]),
                rank=index,
                lexical_spans=normalize_stored_spans(row["lexical_spans"]),
            )
        )
    return passages


def search_result_payload(
    result: SearchResult,
    *,
    limit: int,
    returned_candidates: int | None = None,
) -> dict[str, Any]:
    coverage = dict(result.coverage)
    coverage["skipped"] = dict(coverage["skipped"])
    if returned_candidates is not None:
        coverage["candidate_count"] = returned_candidates
    return {
        "vector_space": result.vector_space,
        "retrieval_config": result.retrieval_config,
        "coverage": coverage,
        "corpus_revision": result.corpus_revision,
        "limit": limit,
    }


async def get_passage(
    session: AsyncSession,
    version_id: UUID,
    chunk_id: UUID,
    owner_id: UUID,
) -> dict[str, Any]:
    version_row = (
        await session.execute(
            select(
                SourceVersion,
                Source,
                Content.normalized_text.label("version_text"),
            )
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
            .where(
                SourceVersion.id == version_id,
                Source.owner_id == owner_id,
                Source.workspace_id == SourceVersion.workspace_id,
            )
        )
    ).first()
    if version_row is None:
        raise ApiError(404, "passage_not_found", "Resource not found", retryable=False)
    version, source, version_text = version_row
    if source.workspace_id == version.workspace_id:
        from scout.corpus.ids import DEMO_WORKSPACE_ID

        if source.workspace_id == DEMO_WORKSPACE_ID:
            raise ApiError(
                403,
                "demo_workspace_read_only",
                "The demo workspace is read-only.",
                retryable=False,
            )
    chunk = (
        await session.execute(
            select(Chunk).where(
                Chunk.id == chunk_id,
                Chunk.workspace_id == source.workspace_id,
                Chunk.source_id == source.id,
                Chunk.source_version_id == version.id,
            )
        )
    ).scalar_one_or_none()
    if chunk is None:
        raise ApiError(404, "passage_not_found", "Resource not found", retryable=False)
    if version_text[chunk.char_start : chunk.char_end] != chunk.normalized_text:
        raise ApiError(500, "internal_error", "Internal processing error", retryable=True)
    neighbors: dict[str, Any] = {"before": None, "after": None}
    neighbor_rows = (
        await session.execute(
            select(Chunk).where(
                Chunk.chunk_slice_id == chunk.chunk_slice_id,
                Chunk.workspace_id == source.workspace_id,
                Chunk.source_id == source.id,
                Chunk.source_version_id == version.id,
                Chunk.position.in_([chunk.position - 1, chunk.position + 1]),
            )
        )
    ).scalars()
    for row in neighbor_rows:
        if row.position == chunk.position - 1:
            neighbors["before"] = _chunk_payload(row)
        elif row.position == chunk.position + 1:
            neighbors["after"] = _chunk_payload(row)
    return {
        "version_id": version.id,
        "source_id": source.id,
        "workspace_id": source.workspace_id,
        "kind": source.kind,
        "source_title": source.title or version.title,
        "revision": version.revision,
        "version_title": version.title,
        "parser_rev": version.parser_rev,
        "content_hash": version.content_hash,
        "chunk": _chunk_payload(chunk),
        "neighbors": neighbors,
    }


def _chunk_payload(chunk: Chunk) -> dict[str, Any]:
    quote, omitted = display_quote(chunk.normalized_text)
    return {
        "chunk_id": chunk.id,
        "position": chunk.position,
        "heading": display_heading(chunk.heading),
        "page": chunk.page,
        "char_start": chunk.char_start,
        "char_end": chunk.char_end,
        "token_count": chunk.token_count,
        "quote": quote,
        "quote_omitted": omitted,
        "content_hash": chunk.content_hash,
    }
