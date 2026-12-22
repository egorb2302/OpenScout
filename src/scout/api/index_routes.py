from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query, Request

from scout.api.jobs_routes import _read_json_body, _validate_model
from scout.api.routes import SessionDep, SettingsDep
from scout.api.schemas import (
    IndexGenerationListOut,
    IndexGenerationOut,
    ReindexRequest,
)
from scout.indexing import (
    activate_generation,
    create_reindex_request,
    get_generation,
    list_generations,
)
from scout.ingestion import validate_idempotency_key
from scout.limits import MAX_QUERY_OFFSET

router = APIRouter(prefix="/api/v1")


@router.post(
    "/spaces/{space_id}/sources/{source_id}/reindex",
    response_model=IndexGenerationOut,
    status_code=202,
)
async def reindex_source_route(
    space_id: UUID,
    source_id: UUID,
    request: Request,
    settings: SettingsDep,
    session: SessionDep,
) -> IndexGenerationOut:
    idempotency_key = validate_idempotency_key(request.headers.get("idempotency-key"))
    raw = await _read_json_body(request)
    payload = _validate_model(ReindexRequest, raw)
    provided_fields = payload.model_dump(exclude_unset=True, mode="python")
    return await create_reindex_request(
        session,
        workspace_id=space_id,
        source_id=source_id,
        owner_id=settings.owner_id,
        client_key=idempotency_key,
        provided_fields=provided_fields,
        settings=settings,
    )


@router.get(
    "/spaces/{space_id}/sources/{source_id}/index-generations",
    response_model=IndexGenerationListOut,
)
async def list_generations_route(
    space_id: UUID,
    source_id: UUID,
    settings: SettingsDep,
    session: SessionDep,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0, le=MAX_QUERY_OFFSET)] = 0,
) -> IndexGenerationListOut:
    return await list_generations(
        session,
        space_id,
        source_id,
        settings.owner_id,
        limit,
        offset,
    )


@router.get("/index-generations/{generation_id}", response_model=IndexGenerationOut)
async def read_generation_route(
    generation_id: UUID,
    settings: SettingsDep,
    session: SessionDep,
) -> IndexGenerationOut:
    return await get_generation(session, generation_id, settings.owner_id)


@router.post(
    "/spaces/{space_id}/sources/{source_id}/index-generations/{generation_id}/activate",
    response_model=IndexGenerationOut,
)
async def activate_generation_route(
    space_id: UUID,
    source_id: UUID,
    generation_id: UUID,
    settings: SettingsDep,
    session: SessionDep,
) -> IndexGenerationOut:
    return await activate_generation(
        session,
        space_id,
        source_id,
        generation_id,
        settings.owner_id,
    )
