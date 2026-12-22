from typing import Any
from uuid import UUID

from fastapi import APIRouter, Request

from scout.api.jobs_routes import _read_json_body, _validate_model
from scout.api.routes import SessionDep, SettingsDep
from scout.api.schemas import (
    PassageOut,
    QuestionRequest,
    QuestionRunOut,
    SearchOut,
    SearchRequest,
)
from scout.db import consistent_read_transaction
from scout.errors import ApiError
from scout.ingestion import validate_idempotency_key
from scout.rag import create_question_run, get_question_run
from scout.search import (
    QueryEmbeddingError,
    display_quote,
    get_passage,
    load_workspace_scope,
    search_corpus,
    validate_filter_sources,
)

router = APIRouter(prefix="/api/v1")


@router.post("/spaces/{space_id}/search", response_model=SearchOut)
async def search_route(
    space_id: UUID,
    request: Request,
    settings: SettingsDep,
    session: SessionDep,
) -> SearchOut:
    raw = await _read_json_body(request)
    payload = _validate_model(SearchRequest, raw)
    source_ids = tuple(payload.source_ids) if payload.source_ids is not None else None
    kinds = tuple(payload.kinds) if payload.kinds is not None else None
    query = payload.query.strip()
    try:
        async with consistent_read_transaction(session):
            await load_workspace_scope(session, space_id, settings.owner_id)
            await validate_filter_sources(session, space_id, settings.owner_id, source_ids)
            result = await search_corpus(
                session,
                settings,
                space_id,
                settings.owner_id,
                query,
                source_ids,
                kinds,
                limit=payload.limit,
                pool_limit=20,
                requested_limit=payload.limit,
            )
    except QueryEmbeddingError as exc:
        raise ApiError(
            422,
            "validation_error",
            "Query could not be embedded",
            retryable=False,
        ) from exc
    candidates = []
    for passage in result.candidates[: payload.limit]:
        quote, omitted = display_quote(passage.quote)
        candidates.append(
            {
                "chunk_id": passage.chunk_id,
                "source_id": passage.source_id,
                "version_id": passage.version_id,
                "generation_id": passage.generation_id,
                "index_config_id": passage.index_config_id,
                "kind": passage.kind,
                "source_title": passage.source_title,
                "revision": passage.revision,
                "position": passage.position,
                "heading": passage.heading,
                "page": passage.page,
                "char_start": passage.char_start,
                "char_end": passage.char_end,
                "token_count": passage.token_count,
                "quote": quote,
                "quote_omitted": omitted,
                "content_hash": passage.content_hash,
                "score": passage.score,
                "rank": passage.rank,
            }
        )
    coverage = dict(result.coverage)
    coverage["skipped"] = dict(coverage.get("skipped") or {})
    coverage["candidate_count"] = len(candidates)
    coverage["corpus_revision"] = result.corpus_revision
    return SearchOut(
        workspace_id=space_id,
        query=query,
        filters={
            "source_ids": [str(item) for item in source_ids] if source_ids else None,
            "kinds": list(kinds) if kinds else None,
        },
        vector_space=result.vector_space,
        retrieval_config=result.retrieval_config,
        candidates=candidates,
        coverage=coverage,
        corpus_revision=result.corpus_revision,
    )


@router.post(
    "/spaces/{space_id}/questions",
    response_model=QuestionRunOut,
    status_code=202,
)
async def create_question_route(
    space_id: UUID,
    request: Request,
    settings: SettingsDep,
    session: SessionDep,
) -> dict[str, Any]:
    client_key = validate_idempotency_key(request.headers.get("idempotency-key"))
    raw = await _read_json_body(request)
    payload = _validate_model(QuestionRequest, raw)
    provided_fields = payload.model_dump(exclude_unset=True, mode="python")
    return await create_question_run(
        session,
        settings,
        workspace_id=space_id,
        owner_id=settings.owner_id,
        client_key=client_key,
        provided_fields=provided_fields,
        question_raw=payload.question,
    )


@router.get("/runs/{run_id}", response_model=QuestionRunOut)
async def get_run_route(
    run_id: UUID,
    settings: SettingsDep,
    session: SessionDep,
) -> dict[str, Any]:
    async with consistent_read_transaction(session):
        return await get_question_run(session, run_id, settings.owner_id)


@router.get("/versions/{version_id}/passages/{chunk_id}", response_model=PassageOut)
async def get_passage_route(
    version_id: UUID,
    chunk_id: UUID,
    settings: SettingsDep,
    session: SessionDep,
) -> dict[str, Any]:
    async with consistent_read_transaction(session):
        return await get_passage(session, version_id, chunk_id, settings.owner_id)
