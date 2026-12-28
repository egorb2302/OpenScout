from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Path, Query

from scout.api.routes import SessionDep, SettingsDep
from scout.api.schemas import (
    DedupGroupSourcesOut,
    DedupOut,
    DeleteOut,
    SourceDetailOut,
    SourceImportTextRequest,
    SourceListOut,
    SourcePatchRequest,
    WorkspaceCreateRequest,
    WorkspaceDeleteOut,
    WorkspaceListOut,
    WorkspaceOut,
)
from scout.limits import MAX_QUERY_OFFSET
from scout.workspaces_service import (
    create_workspace,
    delete_source_global,
    delete_source_in_space,
    delete_workspace,
    get_dedup,
    get_dedup_group_sources,
    get_source_detail,
    get_workspace,
    import_text_source,
    list_sources,
    list_workspaces,
    patch_source,
)

router = APIRouter(prefix="/api/v1")

DocumentKindQuery = Literal["vacancy", "resume", "project", "course", "note"]


@router.post("/spaces", response_model=WorkspaceOut, status_code=201)
async def create_space(
    payload: WorkspaceCreateRequest,
    settings: SettingsDep,
    session: SessionDep,
) -> WorkspaceOut:
    return await create_workspace(session, settings.owner_id, payload)


@router.get("/spaces", response_model=WorkspaceListOut)
async def list_spaces(
    settings: SettingsDep,
    session: SessionDep,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0, le=MAX_QUERY_OFFSET)] = 0,
) -> WorkspaceListOut:
    return await list_workspaces(session, settings.owner_id, limit, offset)


@router.get("/spaces/{space_id}", response_model=WorkspaceOut)
async def read_space(
    space_id: UUID,
    settings: SettingsDep,
    session: SessionDep,
) -> WorkspaceOut:
    return await get_workspace(session, space_id, settings.owner_id)


@router.delete("/spaces/{space_id}", response_model=WorkspaceDeleteOut)
async def delete_space(
    space_id: UUID,
    settings: SettingsDep,
    session: SessionDep,
) -> WorkspaceDeleteOut:
    return await delete_workspace(session, space_id, settings.owner_id)


@router.post(
    "/spaces/{space_id}/sources/import-text",
    response_model=SourceDetailOut,
    status_code=201,
)
async def import_text_source_route(
    space_id: UUID,
    payload: SourceImportTextRequest,
    settings: SettingsDep,
    session: SessionDep,
) -> SourceDetailOut:
    return await import_text_source(session, space_id, settings.owner_id, payload, settings)


@router.get("/spaces/{space_id}/sources", response_model=SourceListOut)
async def list_sources_route(
    space_id: UUID,
    settings: SettingsDep,
    session: SessionDep,
    kind: Annotated[DocumentKindQuery | None, Query()] = None,
    include_archived: Annotated[bool, Query()] = False,
    include_deleted: Annotated[bool, Query()] = False,
    updated_order: Annotated[Literal["asc", "desc"] | None, Query()] = None,
    archived_only: Annotated[bool, Query()] = False,
    hide_excluded: Annotated[bool, Query()] = False,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0, le=MAX_QUERY_OFFSET)] = 0,
) -> SourceListOut:
    return await list_sources(
        session,
        space_id,
        settings.owner_id,
        kind,
        include_archived,
        include_deleted,
        limit,
        offset,
        updated_order,
        archived_only,
        hide_excluded,
    )


@router.get("/spaces/{space_id}/sources/{source_id}", response_model=SourceDetailOut)
async def read_source_route(
    space_id: UUID,
    source_id: UUID,
    settings: SettingsDep,
    session: SessionDep,
    versions_limit: Annotated[int, Query(ge=1, le=100)] = 50,
    versions_offset: Annotated[int, Query(ge=0, le=MAX_QUERY_OFFSET)] = 0,
) -> SourceDetailOut:
    return await get_source_detail(
        session,
        space_id,
        source_id,
        settings.owner_id,
        versions_limit,
        versions_offset,
    )


@router.patch("/spaces/{space_id}/sources/{source_id}", response_model=SourceDetailOut)
async def patch_source_route(
    space_id: UUID,
    source_id: UUID,
    payload: SourcePatchRequest,
    settings: SettingsDep,
    session: SessionDep,
) -> SourceDetailOut:
    return await patch_source(session, space_id, source_id, settings.owner_id, payload)


@router.delete("/spaces/{space_id}/sources/{source_id}", response_model=DeleteOut)
async def delete_source_in_space_route(
    space_id: UUID,
    source_id: UUID,
    settings: SettingsDep,
    session: SessionDep,
) -> DeleteOut:
    return await delete_source_in_space(session, space_id, source_id, settings.owner_id)


@router.delete("/sources/{source_id}", response_model=DeleteOut)
async def delete_source_global_route(
    source_id: UUID,
    settings: SettingsDep,
    session: SessionDep,
) -> DeleteOut:
    return await delete_source_global(session, source_id, settings.owner_id)


@router.get("/spaces/{space_id}/dedup", response_model=DedupOut)
async def dedup_route(
    space_id: UUID,
    settings: SettingsDep,
    session: SessionDep,
    groups_limit: Annotated[int, Query(ge=1, le=100)] = 50,
    groups_offset: Annotated[int, Query(ge=0, le=MAX_QUERY_OFFSET)] = 0,
) -> DedupOut:
    return await get_dedup(
        session,
        space_id,
        settings.owner_id,
        groups_limit,
        groups_offset,
    )


@router.get(
    "/spaces/{space_id}/dedup/groups/{content_hash}/sources",
    response_model=DedupGroupSourcesOut,
)
async def dedup_group_sources_route(
    space_id: UUID,
    content_hash: Annotated[
        str,
        Path(min_length=64, max_length=64, pattern="^[0-9a-f]{64}$"),
    ],
    kind: Annotated[DocumentKindQuery, Query()],
    settings: SettingsDep,
    session: SessionDep,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0, le=MAX_QUERY_OFFSET)] = 0,
) -> DedupGroupSourcesOut:
    return await get_dedup_group_sources(
        session,
        space_id,
        settings.owner_id,
        kind,
        content_hash,
        limit,
        offset,
    )
