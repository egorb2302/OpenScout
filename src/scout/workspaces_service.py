from datetime import UTC, datetime
from typing import Any, cast
from uuid import UUID, uuid4

from sqlalchemy import (
    ARRAY,
    Text,
    and_,
    any_,
    bindparam,
    case,
    delete,
    distinct,
    func,
    select,
    text,
)
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from scout.api.schemas import (
    DedupGroupOut,
    DedupGroupSourcesOut,
    DedupOut,
    DeleteOut,
    JobOut,
    PaginationOut,
    SourceDetailOut,
    SourceImportTextRequest,
    SourceListOut,
    SourceOut,
    SourcePatchRequest,
    VersionCreateRequest,
    VersionOut,
    WorkspaceCreateRequest,
    WorkspaceDeleteOut,
    WorkspaceListOut,
    WorkspaceOut,
)
from scout.config import Settings
from scout.corpus.generator import DocumentKind
from scout.corpus.ids import DEMO_WORKSPACE_ID
from scout.corpus.text import content_hash as compute_content_hash
from scout.db import consistent_read_transaction
from scout.errors import ApiError
from scout.indexing import (
    IndexConfigError,
    build_chunks,
    cleanup_unreferenced_embedding_cache,
    default_index_config,
    precompute_embeddings_with_session,
    publish_generation_rows,
)
from scout.limits import DEDUP_PREVIEW_LIMIT
from scout.models import (
    CareerReport,
    Content,
    EmbeddingCache,
    EmbeddingCacheRef,
    IndexGeneration,
    IngestionJob,
    QuestionRun,
    Source,
    SourceVersion,
    StorageCleanup,
    Workspace,
)
from scout.parsing import default_page_map


def _now() -> datetime:
    return datetime.now(UTC)


def _workspace_out(workspace: Workspace) -> WorkspaceOut:
    return WorkspaceOut(
        id=workspace.id,
        title=workspace.title,
        template=workspace.template,
        created_at=workspace.created_at,
        updated_at=workspace.updated_at,
    )


def _version_out(version: SourceVersion) -> VersionOut:
    metadata: dict[str, Any] = (
        dict(version.doc_metadata) if isinstance(version.doc_metadata, dict) else {}
    )
    page_map = dict(version.page_map) if isinstance(version.page_map, dict) else {}
    return VersionOut(
        id=version.id,
        source_id=version.source_id,
        revision=version.revision,
        title=version.title,
        content_hash=version.content_hash,
        parser_rev=version.parser_rev,
        metadata=metadata,
        corpus_revision=version.corpus_revision,
        synthetic=version.synthetic,
        origin=version.origin,
        page_count=version.page_count,
        page_map=page_map,
        created_at=version.created_at,
    )


def _source_out(
    source: Source,
    current_version: SourceVersion | None,
    latest_job: JobOut | None = None,
) -> SourceOut:
    kind = cast(DocumentKind, source.kind)
    return SourceOut(
        id=source.id,
        workspace_id=source.workspace_id,
        kind=kind,
        title=source.title,
        source_uri=source.source_uri,
        slug=source.slug,
        excluded=source.excluded,
        archived_at=source.archived_at,
        deleted_at=source.deleted_at,
        current_version_id=source.current_version_id,
        current_version=_version_out(current_version) if current_version is not None else None,
        latest_job=latest_job,
        created_at=source.created_at,
        updated_at=source.updated_at,
    )


async def _source_detail(
    session: AsyncSession,
    source: Source,
    versions_limit: int,
    versions_offset: int,
) -> SourceDetailOut:
    current_version: SourceVersion | None = None
    if source.current_version_id is not None:
        current_version = await session.get(SourceVersion, source.current_version_id)
    current_content: str | None = None
    if current_version is not None and source.deleted_at is None:
        current_content = (
            await session.execute(
                select(Content.normalized_text).where(
                    Content.workspace_id == source.workspace_id,
                    Content.content_hash == current_version.content_hash,
                )
            )
        ).scalar_one_or_none()
    versions_total = int(
        (
            await session.execute(
                select(func.count(SourceVersion.id)).where(
                    SourceVersion.workspace_id == source.workspace_id,
                    SourceVersion.source_id == source.id,
                )
            )
        ).scalar_one()
    )
    version_rows = (
        (
            await session.execute(
                select(SourceVersion)
                .where(
                    SourceVersion.workspace_id == source.workspace_id,
                    SourceVersion.source_id == source.id,
                )
                .order_by(SourceVersion.revision.desc(), SourceVersion.id.desc())
                .limit(versions_limit)
                .offset(versions_offset)
            )
        )
        .scalars()
        .all()
    )
    latest_job_out: JobOut | None = None
    if source.deleted_at is None and source.title is not None:
        from scout.ingestion import job_to_out, latest_job_for_source

        latest_job = await latest_job_for_source(
            session,
            source.workspace_id,
            source.owner_id,
            source.id,
        )
        if latest_job is not None:
            latest_job_out = job_to_out(latest_job, source.deleted_at, source.archived_at)
    base = _source_out(source, current_version, latest_job_out)
    return SourceDetailOut(
        **base.model_dump(),
        current_content=current_content,
        versions=[_version_out(version) for version in version_rows],
        versions_total=versions_total,
    )


async def _require_personal_workspace(
    session: AsyncSession,
    workspace_id: UUID,
    owner_id: UUID,
    *,
    for_update: bool = False,
) -> Workspace:
    if workspace_id == DEMO_WORKSPACE_ID:
        raise ApiError(
            403,
            "demo_workspace_read_only",
            "The demo workspace is read-only.",
            retryable=False,
        )
    statement = select(Workspace).where(
        Workspace.id == workspace_id,
        Workspace.owner_id == owner_id,
        Workspace.template != "demo",
    )
    if for_update:
        statement = statement.with_for_update()
    workspace = (await session.execute(statement)).scalar_one_or_none()
    if workspace is not None:
        return workspace
    existing = (
        await session.execute(
            select(Workspace.id).where(
                Workspace.id == workspace_id,
                Workspace.owner_id == owner_id,
            )
        )
    ).scalar_one_or_none()
    if existing is None:
        raise ApiError(404, "workspace_not_found", "Resource not found", retryable=False)
    raise ApiError(
        403,
        "demo_workspace_read_only",
        "The demo workspace is read-only.",
        retryable=False,
    )


async def _lock_source_in_workspace(
    session: AsyncSession,
    workspace: Workspace,
    source_id: UUID,
    owner_id: UUID,
) -> Source:
    locked = (
        await session.execute(
            select(Source)
            .where(
                Source.id == source_id,
                Source.workspace_id == workspace.id,
                Source.owner_id == owner_id,
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if locked is not None:
        return locked
    access = (
        await session.execute(
            select(Source.workspace_id).where(
                Source.id == source_id,
                Source.owner_id == owner_id,
            )
        )
    ).scalar_one_or_none()
    if access is None:
        raise ApiError(404, "source_not_found", "Resource not found", retryable=False)
    if access != workspace.id:
        raise ApiError(
            403,
            "source_not_in_workspace",
            "Source does not belong to this workspace.",
            retryable=False,
        )
    raise ApiError(404, "source_not_found", "Resource not found", retryable=False)


async def _upsert_content(
    session: AsyncSession,
    workspace_id: UUID,
    normalized_text: str,
    content_hash: str,
    now: datetime,
) -> None:
    await session.execute(
        pg_insert(cast(Any, Content.__table__))
        .values(
            workspace_id=workspace_id,
            content_hash=content_hash,
            normalized_text=normalized_text,
            created_at=now,
        )
        .on_conflict_do_nothing(index_elements=["workspace_id", "content_hash"])
    )
    existing = (
        await session.execute(
            select(Content).where(
                Content.workspace_id == workspace_id,
                Content.content_hash == content_hash,
            )
        )
    ).scalar_one_or_none()
    if existing is None or existing.normalized_text != normalized_text:
        raise ApiError(
            500,
            "internal_error",
            "Stored content integrity check failed.",
            retryable=True,
        )


def _postgres_constraint_name(exc: BaseException) -> str | None:
    seen: set[int] = set()
    stack: list[BaseException] = [exc]
    while stack:
        current = stack.pop()
        if id(current) in seen:
            continue
        seen.add(id(current))
        diag = getattr(current, "diag", None)
        constraint = getattr(diag, "constraint_name", None) or getattr(
            current, "constraint_name", None
        )
        if constraint:
            return str(constraint)
        for attribute in ("orig", "__cause__", "__context__"):
            nested = getattr(current, attribute, None)
            if isinstance(nested, BaseException):
                stack.append(nested)
    return None


def _is_revision_constraint_conflict(exc: IntegrityError) -> bool:
    return _postgres_constraint_name(exc) == "uq_source_versions_source_revision"


async def create_workspace(
    session: AsyncSession,
    owner_id: UUID,
    payload: WorkspaceCreateRequest,
) -> WorkspaceOut:
    async with session.begin():
        now = _now()
        workspace = Workspace(
            id=uuid4(),
            owner_id=owner_id,
            title=payload.title,
            template=payload.template,
            created_at=now,
            updated_at=now,
        )
        session.add(workspace)
        await session.flush()
        return _workspace_out(workspace)


async def _read_workspace_list(
    session: AsyncSession,
    owner_id: UUID,
    limit: int,
    offset: int,
) -> WorkspaceListOut:
    filters = (
        Workspace.owner_id == owner_id,
        Workspace.id != DEMO_WORKSPACE_ID,
        Workspace.template != "demo",
    )
    total = int(
        (await session.execute(select(func.count(Workspace.id)).where(*filters))).scalar_one()
    )
    rows = (
        (
            await session.execute(
                select(Workspace)
                .where(*filters)
                .order_by(Workspace.created_at.asc(), Workspace.id.asc())
                .limit(limit)
                .offset(offset)
            )
        )
        .scalars()
        .all()
    )
    return WorkspaceListOut(
        items=[_workspace_out(row) for row in rows],
        pagination=PaginationOut(limit=limit, offset=offset, total=total),
    )


async def get_workspace(
    session: AsyncSession,
    workspace_id: UUID,
    owner_id: UUID,
) -> WorkspaceOut:
    workspace = await _require_personal_workspace(session, workspace_id, owner_id)
    return _workspace_out(workspace)


def _sync_index_precompute(
    normalized: str,
    settings: Settings,
) -> tuple[Any, list[Any], dict[str, Any]]:
    config = default_index_config(settings)
    page_map = default_page_map()
    try:
        chunks = build_chunks(normalized, page_map, "plain-v1", config)
    except IndexConfigError as exc:
        raise ApiError(
            422,
            "validation_error",
            "Request validation failed",
            retryable=False,
            details=[{"loc": "body.content", "type": "value_error", "msg": "Invalid value"}],
        ) from exc
    return config, chunks, page_map


async def import_text_source(
    session: AsyncSession,
    workspace_id: UUID,
    owner_id: UUID,
    payload: SourceImportTextRequest,
    settings: Settings,
) -> SourceDetailOut:
    normalized = payload.normalized_content()
    config, chunks, page_map = _sync_index_precompute(normalized, settings)
    vectors, computed = await precompute_embeddings_with_session(
        session, workspace_id, config, chunks, config.model
    )
    async with session.begin():
        workspace = await _require_personal_workspace(
            session, workspace_id, owner_id, for_update=True
        )
        now = _now()
        digest = compute_content_hash(normalized)
        await _upsert_content(session, workspace.id, normalized, digest, now)
        source = Source(
            id=uuid4(),
            workspace_id=workspace.id,
            owner_id=owner_id,
            kind=payload.kind,
            title=payload.title,
            source_uri=payload.source_uri,
            slug=None,
            current_version_id=None,
            excluded=False,
            archived_at=None,
            deleted_at=None,
            created_at=now,
            updated_at=now,
        )
        session.add(source)
        await session.flush()
        version = SourceVersion(
            id=uuid4(),
            workspace_id=workspace.id,
            source_id=source.id,
            content_hash=digest,
            revision=1,
            title=payload.title,
            parser_rev="plain-v1",
            doc_metadata=payload.metadata,
            corpus_revision=None,
            synthetic=False,
            origin="user",
            page_map=page_map,
            created_at=now,
        )
        session.add(version)
        await session.flush()
        await publish_generation_rows(
            session,
            workspace_id=workspace.id,
            owner_id=owner_id,
            source_id=source.id,
            source_version_id=version.id,
            text=normalized,
            page_map=page_map,
            parser_rev="plain-v1",
            chunks=chunks,
            config=config,
            vectors=vectors,
            model_input_count=computed,
            now=now,
            persist_sync_cache=True,
            activate=True,
        )
        source.current_version_id = version.id
        source.updated_at = now
        await session.flush()
        return await _source_detail(session, source, 50, 0)


async def append_source_version(
    session: AsyncSession,
    workspace_id: UUID,
    source_id: UUID,
    owner_id: UUID,
    payload: VersionCreateRequest,
    settings: Settings,
) -> SourceDetailOut:
    normalized = payload.normalized_content()
    config, chunks, page_map = _sync_index_precompute(normalized, settings)
    vectors, computed = await precompute_embeddings_with_session(
        session, workspace_id, config, chunks, config.model
    )
    try:
        async with session.begin():
            workspace = await _require_personal_workspace(
                session, workspace_id, owner_id, for_update=True
            )
            source = await _lock_source_in_workspace(session, workspace, source_id, owner_id)
            if source.deleted_at is not None:
                raise ApiError(404, "source_deleted", "Source has been deleted.", retryable=False)
            if source.archived_at is not None:
                raise ApiError(
                    409,
                    "source_archived",
                    "Archived sources cannot receive new versions.",
                    retryable=False,
                )
            now = _now()
            digest = compute_content_hash(normalized)
            await _upsert_content(session, workspace.id, normalized, digest, now)
            max_revision = int(
                (
                    await session.execute(
                        select(func.coalesce(func.max(SourceVersion.revision), 0)).where(
                            SourceVersion.workspace_id == workspace.id,
                            SourceVersion.source_id == source.id,
                        )
                    )
                ).scalar_one()
            )
            next_revision = max_revision + 1
            title = payload.title if payload.title is not None else source.title
            if title is None:
                raise ApiError(404, "source_deleted", "Source has been deleted.", retryable=False)
            version = SourceVersion(
                id=uuid4(),
                workspace_id=workspace.id,
                source_id=source.id,
                content_hash=digest,
                revision=next_revision,
                title=title,
                parser_rev="plain-v1",
                doc_metadata={},
                corpus_revision=None,
                synthetic=False,
                origin="user",
                page_map=page_map,
                created_at=now,
            )
            session.add(version)
            await session.flush()
            await publish_generation_rows(
                session,
                workspace_id=workspace.id,
                owner_id=owner_id,
                source_id=source.id,
                source_version_id=version.id,
                text=normalized,
                page_map=page_map,
                parser_rev="plain-v1",
                chunks=chunks,
                config=config,
                vectors=vectors,
                model_input_count=computed,
                now=now,
                persist_sync_cache=True,
                activate=True,
            )
            source.current_version_id = version.id
            source.updated_at = now
            await session.flush()
            return await _source_detail(session, source, 50, 0)
    except IntegrityError as exc:
        if _is_revision_constraint_conflict(exc):
            raise ApiError(
                409,
                "revision_conflict",
                "Source revision changed concurrently; retry the request.",
                retryable=True,
            ) from exc
        raise


async def _read_source_list(
    session: AsyncSession,
    workspace_id: UUID,
    owner_id: UUID,
    kind: str | None,
    include_archived: bool,
    include_deleted: bool,
    limit: int,
    offset: int,
    updated_order: str | None = None,
    archived_only: bool = False,
    hide_excluded: bool = False,
) -> SourceListOut:
    workspace = await _require_personal_workspace(session, workspace_id, owner_id)
    filters: list[Any] = [
        Source.workspace_id == workspace.id,
        Source.owner_id == owner_id,
    ]
    if kind is not None:
        filters.append(Source.kind == kind)
    if hide_excluded:
        filters.append(Source.excluded.is_(False))
    if archived_only:
        filters.append(Source.archived_at.is_not(None))
    elif not include_archived:
        filters.append(Source.archived_at.is_(None))
    if not include_deleted:
        filters.append(Source.deleted_at.is_(None))
    total = int((await session.execute(select(func.count(Source.id)).where(*filters))).scalar_one())
    updated = func.coalesce(Source.deleted_at, Source.updated_at)
    ordering = (Source.created_at.desc(), Source.id.asc())
    if updated_order == "asc":
        ordering = (updated.asc(), Source.id.asc())
    elif updated_order == "desc":
        ordering = (updated.desc(), Source.id.desc())
    rows = (
        (
            await session.execute(
                select(Source).where(*filters).order_by(*ordering).limit(limit).offset(offset)
            )
        )
        .scalars()
        .all()
    )
    version_ids = [row.current_version_id for row in rows if row.current_version_id is not None]
    versions_by_id: dict[UUID, SourceVersion] = {}
    if version_ids:
        version_rows = (
            (
                await session.execute(
                    select(SourceVersion).where(
                        SourceVersion.workspace_id == workspace.id,
                        SourceVersion.id.in_(version_ids),
                    )
                )
            )
            .scalars()
            .all()
        )
        versions_by_id = {version.id: version for version in version_rows}
    latest_jobs: dict[UUID, JobOut] = {}
    if rows:
        from scout.ingestion import job_to_out, latest_jobs_for_sources

        job_rows = await latest_jobs_for_sources(
            session,
            workspace.id,
            owner_id,
            [row.id for row in rows],
        )
        for row_id, job_row in job_rows.items():
            row_source = next((row for row in rows if row.id == row_id), None)
            if row_source is not None:
                latest_jobs[row_id] = job_to_out(
                    job_row,
                    row_source.deleted_at,
                    row_source.archived_at,
                )
    items = [
        _source_out(
            row,
            versions_by_id.get(row.current_version_id) if row.current_version_id else None,
            latest_jobs.get(row.id) if row.deleted_at is None else None,
        )
        for row in rows
    ]
    return SourceListOut(
        items=items,
        pagination=PaginationOut(limit=limit, offset=offset, total=total),
    )


async def _read_source_detail(
    session: AsyncSession,
    workspace_id: UUID,
    source_id: UUID,
    owner_id: UUID,
    versions_limit: int,
    versions_offset: int,
) -> SourceDetailOut:
    workspace = await _require_personal_workspace(session, workspace_id, owner_id)
    source = (
        await session.execute(
            select(Source)
            .where(
                Source.id == source_id,
                Source.workspace_id == workspace.id,
                Source.owner_id == owner_id,
            )
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if source is None:
        access = (
            await session.execute(
                select(Source.workspace_id).where(
                    Source.id == source_id,
                    Source.owner_id == owner_id,
                )
            )
        ).scalar_one_or_none()
        if access is None:
            raise ApiError(404, "source_not_found", "Resource not found", retryable=False)
        if access != workspace.id:
            raise ApiError(
                403,
                "source_not_in_workspace",
                "Source does not belong to this workspace.",
                retryable=False,
            )
        raise ApiError(404, "source_not_found", "Resource not found", retryable=False)
    if source.deleted_at is not None:
        raise ApiError(404, "source_deleted", "Source has been deleted.", retryable=False)
    return await _source_detail(session, source, versions_limit, versions_offset)


async def patch_source(
    session: AsyncSession,
    workspace_id: UUID,
    source_id: UUID,
    owner_id: UUID,
    payload: SourcePatchRequest,
) -> SourceDetailOut:
    async with session.begin():
        workspace = await _require_personal_workspace(
            session, workspace_id, owner_id, for_update=True
        )
        source = await _lock_source_in_workspace(session, workspace, source_id, owner_id)
        if source.deleted_at is not None:
            raise ApiError(404, "source_deleted", "Source has been deleted.", retryable=False)
        fields = payload.model_fields_set
        now = _now()
        if "title" in fields and payload.title is not None:
            source.title = payload.title
        if "source_uri" in fields:
            source.source_uri = payload.source_uri
        if "excluded" in fields and payload.excluded is not None:
            source.excluded = payload.excluded
        if "archived" in fields and payload.archived is not None:
            if payload.archived:
                if source.archived_at is None:
                    source.archived_at = now
            else:
                source.archived_at = None
        source.updated_at = now
        await session.flush()
        return await _source_detail(session, source, 50, 0)


async def _purge_source(
    session: AsyncSession,
    workspace: Workspace,
    source: Source,
) -> DeleteOut:
    if source.deleted_at is not None:
        return DeleteOut(
            source_id=source.id,
            deleted_at=source.deleted_at,
            already_deleted=True,
            purged_versions=0,
            purged_contents=0,
        )
    now = _now()
    candidate_hashes = sorted(
        set(
            (
                await session.execute(
                    select(SourceVersion.content_hash).where(
                        SourceVersion.workspace_id == source.workspace_id,
                        SourceVersion.source_id == source.id,
                    )
                )
            )
            .scalars()
            .all()
        )
    )
    source.deleted_at = now
    source.excluded = True
    source.current_version_id = None
    source.archived_at = None
    source.title = None
    source.source_uri = None
    source.slug = None
    source.updated_at = now
    await session.flush()

    job_rows = (
        (
            await session.execute(
                select(IngestionJob)
                .where(
                    IngestionJob.workspace_id == source.workspace_id,
                    IngestionJob.source_id == source.id,
                )
                .order_by(IngestionJob.id.asc())
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        )
        .scalars()
        .all()
    )
    cleanup_keys: set[str] = set()
    for job in job_rows:
        if job.original_key is not None:
            cleanup_keys.add(job.original_key)
        job.stage = "cancelled"
        job.error_code = "source_deleted"
        job.lease_until = None
        job.lease_renewed_at = None
        job.completed_at = now
        job.updated_at = now
        job.checkpoint = {}
        job.base_version_id = None
        job.result_version_id = None
        job.version_title = None
        job.version_metadata = {}
        job.original_sha256 = None
        job.original_size = None
        job.original_key = None
    version_keys = (
        (
            await session.execute(
                select(SourceVersion.original_key).where(
                    SourceVersion.workspace_id == source.workspace_id,
                    SourceVersion.source_id == source.id,
                    SourceVersion.original_key.is_not(None),
                )
            )
        )
        .scalars()
        .all()
    )
    for version_key in version_keys:
        if version_key is not None:
            cleanup_keys.add(version_key)
    await session.flush()
    job_id_subquery = select(IngestionJob.id).where(
        IngestionJob.workspace_id == source.workspace_id,
        IngestionJob.source_id == source.id,
    )
    generation_id_subquery = select(IndexGeneration.id).where(
        IndexGeneration.workspace_id == source.workspace_id,
        IndexGeneration.source_id == source.id,
    )
    await session.execute(
        delete(EmbeddingCacheRef).where(
            (EmbeddingCacheRef.job_id.in_(job_id_subquery))
            | (EmbeddingCacheRef.generation_id.in_(generation_id_subquery))
        )
    )
    for cleanup_key in sorted(cleanup_keys):
        await session.execute(
            pg_insert(StorageCleanup)
            .values(
                object_key=cleanup_key,
                reason="source_deleted",
                workspace_id=source.workspace_id,
                owner_id=source.owner_id,
                attempt_count=0,
                next_attempt_at=now,
                last_attempt_at=None,
                last_error_type=None,
                created_at=now,
            )
            .on_conflict_do_nothing(index_elements=["object_key"])
        )
    await session.execute(
        text("SELECT set_config('scout.cleanup_source_id', :value, true)"),
        {"value": str(source.id)},
    )
    await session.execute(text("SELECT set_config('scout.allow_version_delete', 'on', true)"))
    from scout.career import scrub_career_reports_for_source
    from scout.rag import scrub_runs_for_source

    await scrub_runs_for_source(session, source.workspace_id, source.id, now)
    await scrub_career_reports_for_source(session, source.workspace_id, source.id, now)
    version_delete = await session.execute(
        delete(SourceVersion).where(
            SourceVersion.workspace_id == source.workspace_id,
            SourceVersion.source_id == source.id,
        )
    )
    purged_versions = int(getattr(version_delete, "rowcount", 0) or 0)
    workspace_cache_ids = list(
        (
            await session.execute(
                select(EmbeddingCache.id).where(EmbeddingCache.workspace_id == source.workspace_id)
            )
        )
        .scalars()
        .all()
    )
    await cleanup_unreferenced_embedding_cache(session, workspace_cache_ids)
    await session.execute(text("SELECT set_config('scout.allow_version_delete', 'off', true)"))
    await session.execute(text("SELECT set_config('scout.cleanup_source_id', '', true)"))

    purged_contents = 0
    if candidate_hashes:
        await session.execute(
            select(Content.content_hash)
            .where(
                Content.workspace_id == source.workspace_id,
                Content.content_hash
                == any_(bindparam("candidate_hashes", candidate_hashes, type_=ARRAY(Text))),
            )
            .order_by(Content.content_hash.asc())
            .with_for_update()
        )
        remaining_reference = (
            select(SourceVersion.id)
            .where(
                SourceVersion.workspace_id == Content.workspace_id,
                SourceVersion.content_hash == Content.content_hash,
            )
            .correlate(Content)
            .exists()
        )
        await session.execute(text("SELECT set_config('scout.allow_content_delete', 'on', true)"))
        delete_result = await session.execute(
            delete(Content).where(
                Content.workspace_id == source.workspace_id,
                Content.content_hash
                == any_(
                    bindparam(
                        "candidate_hashes_delete",
                        candidate_hashes,
                        type_=ARRAY(Text),
                    )
                ),
                ~remaining_reference,
            )
        )
        purged_contents = int(getattr(delete_result, "rowcount", 0) or 0)
        await session.execute(text("SELECT set_config('scout.allow_content_delete', 'off', true)"))
    return DeleteOut(
        source_id=source.id,
        deleted_at=now,
        already_deleted=False,
        purged_versions=purged_versions,
        purged_contents=purged_contents,
    )


async def delete_source_in_space(
    session: AsyncSession,
    workspace_id: UUID,
    source_id: UUID,
    owner_id: UUID,
) -> DeleteOut:
    async with session.begin():
        workspace = await _require_personal_workspace(
            session, workspace_id, owner_id, for_update=True
        )
        source = await _lock_source_in_workspace(session, workspace, source_id, owner_id)
        return await _purge_source(session, workspace, source)


async def delete_source_global(
    session: AsyncSession,
    source_id: UUID,
    owner_id: UUID,
) -> DeleteOut:
    async with session.begin():
        target_workspace = (
            await session.execute(
                select(Source.workspace_id).where(
                    Source.id == source_id,
                    Source.owner_id == owner_id,
                )
            )
        ).scalar_one_or_none()
        if target_workspace is None:
            demo_source_exists = (
                await session.execute(
                    select(Source.id).where(
                        Source.id == source_id,
                        Source.workspace_id == DEMO_WORKSPACE_ID,
                    )
                )
            ).scalar_one_or_none()
            if demo_source_exists is not None:
                raise ApiError(
                    403,
                    "demo_workspace_read_only",
                    "The demo workspace is read-only.",
                    retryable=False,
                )
            raise ApiError(404, "source_not_found", "Resource not found", retryable=False)
        if target_workspace == DEMO_WORKSPACE_ID:
            raise ApiError(
                403,
                "demo_workspace_read_only",
                "The demo workspace is read-only.",
                retryable=False,
            )
        workspace = await _require_personal_workspace(
            session, target_workspace, owner_id, for_update=True
        )
        source = await _lock_source_in_workspace(session, workspace, source_id, owner_id)
        return await _purge_source(session, workspace, source)


async def delete_workspace(
    session: AsyncSession,
    workspace_id: UUID,
    owner_id: UUID,
) -> WorkspaceDeleteOut:
    async with session.begin():
        workspace = await _require_personal_workspace(
            session, workspace_id, owner_id, for_update=True
        )
        now = _now()
        sources = list(
            (
                await session.execute(
                    select(Source)
                    .where(Source.workspace_id == workspace.id)
                    .order_by(Source.id.asc())
                    .with_for_update()
                    .execution_options(populate_existing=True)
                )
            )
            .scalars()
            .all()
        )
        purged_versions = 0
        purged_contents = 0
        for source in sources:
            purged = await _purge_source(session, workspace, source)
            purged_versions += purged.purged_versions
            purged_contents += purged.purged_contents
        await session.execute(
            text("SELECT set_config('scout.allow_run_history_delete', 'on', true)")
        )
        run_delete = await session.execute(
            delete(QuestionRun).where(QuestionRun.workspace_id == workspace.id)
        )
        purged_runs = int(getattr(run_delete, "rowcount", 0) or 0)
        await session.execute(
            text("SELECT set_config('scout.allow_run_history_delete', 'off', true)")
        )
        await session.execute(
            text("SELECT set_config('scout.allow_report_history_delete', 'on', true)")
        )
        report_delete = await session.execute(
            delete(CareerReport).where(CareerReport.workspace_id == workspace.id)
        )
        purged_reports = int(getattr(report_delete, "rowcount", 0) or 0)
        await session.execute(
            text("SELECT set_config('scout.allow_report_history_delete', 'off', true)")
        )
        await session.execute(text("SELECT set_config('scout.allow_content_delete', 'on', true)"))
        await session.execute(delete(Workspace).where(Workspace.id == workspace.id))
        await session.execute(text("SELECT set_config('scout.allow_content_delete', 'off', true)"))
        return WorkspaceDeleteOut(
            workspace_id=workspace.id,
            deleted_at=now,
            purged_sources=len(sources),
            purged_versions=purged_versions,
            purged_contents=purged_contents,
            purged_question_runs=purged_runs,
            purged_career_reports=purged_reports,
        )


def _allowed_source_filters(workspace_id: UUID, owner_id: UUID) -> tuple[Any, ...]:
    return (
        Source.workspace_id == workspace_id,
        Source.owner_id == owner_id,
        Source.workspace_id != DEMO_WORKSPACE_ID,
        Source.deleted_at.is_(None),
        Source.archived_at.is_(None),
        Source.excluded.is_(False),
    )


def _current_version_join() -> Any:
    return and_(
        SourceVersion.id == Source.current_version_id,
        SourceVersion.source_id == Source.id,
        SourceVersion.workspace_id == Source.workspace_id,
    )


async def _read_dedup(
    session: AsyncSession,
    workspace_id: UUID,
    owner_id: UUID,
    groups_limit: int,
    groups_offset: int,
) -> DedupOut:
    workspace = await _require_personal_workspace(session, workspace_id, owner_id)
    filters = _allowed_source_filters(workspace.id, owner_id)
    join_condition = _current_version_join()
    aggregate = (
        await session.execute(
            select(
                func.count(Source.id),
                func.count(SourceVersion.id),
                func.count(distinct(SourceVersion.content_hash)),
                func.count(
                    distinct(
                        case(
                            (Source.kind == "vacancy", SourceVersion.content_hash),
                            else_=None,
                        )
                    )
                ),
            )
            .select_from(Source)
            .join(SourceVersion, join_condition)
            .where(*filters)
        )
    ).one()
    grouped_filters = (
        Source.workspace_id == workspace.id,
        Source.owner_id == owner_id,
        Source.workspace_id != DEMO_WORKSPACE_ID,
        Source.deleted_at.is_(None),
        Source.archived_at.is_(None),
        Source.excluded.is_(False),
    )
    grouped_subquery = (
        select(Source.kind, SourceVersion.content_hash)
        .select_from(Source)
        .join(SourceVersion, join_condition)
        .where(*grouped_filters)
        .group_by(Source.kind, SourceVersion.content_hash)
        .having(func.count(Source.id) > 1)
        .subquery()
    )
    total_groups = int(
        (await session.execute(select(func.count()).select_from(grouped_subquery))).scalar_one()
    )
    group_rows = (
        await session.execute(
            select(
                Source.kind,
                SourceVersion.content_hash,
                func.count(Source.id),
            )
            .select_from(Source)
            .join(SourceVersion, join_condition)
            .where(*grouped_filters)
            .group_by(Source.kind, SourceVersion.content_hash)
            .having(func.count(Source.id) > 1)
            .order_by(Source.kind.asc(), SourceVersion.content_hash.asc())
            .limit(groups_limit)
            .offset(groups_offset)
        )
    ).all()
    duplicate_groups: list[DedupGroupOut] = []
    for kind, content_hash_value, source_count in group_rows:
        preview_rows = (
            await session.execute(
                select(Source.id)
                .select_from(Source)
                .join(SourceVersion, join_condition)
                .where(
                    *grouped_filters,
                    Source.kind == kind,
                    SourceVersion.content_hash == content_hash_value,
                )
                .order_by(Source.id.asc())
                .limit(DEDUP_PREVIEW_LIMIT + 1)
            )
        ).all()
        preview_ids = [row[0] for row in preview_rows]
        truncated = len(preview_ids) > DEDUP_PREVIEW_LIMIT
        duplicate_groups.append(
            DedupGroupOut(
                kind=cast(DocumentKind, kind),
                content_hash=str(content_hash_value),
                source_count=int(source_count),
                source_ids=preview_ids[:DEDUP_PREVIEW_LIMIT],
                source_ids_truncated=truncated,
            )
        )
    return DedupOut(
        workspace_id=workspace.id,
        active_sources=int(aggregate[0] or 0),
        active_versions=int(aggregate[1] or 0),
        unique_allowed_content_hashes=int(aggregate[2] or 0),
        unique_allowed_vacancy_contents=int(aggregate[3] or 0),
        duplicate_groups_total=total_groups,
        duplicate_groups=duplicate_groups,
        pagination=PaginationOut(limit=groups_limit, offset=groups_offset, total=total_groups),
    )


async def _read_dedup_group_sources(
    session: AsyncSession,
    workspace_id: UUID,
    owner_id: UUID,
    kind: str,
    content_hash_value: str,
    limit: int,
    offset: int,
) -> DedupGroupSourcesOut:
    workspace = await _require_personal_workspace(session, workspace_id, owner_id)
    filters = _allowed_source_filters(workspace.id, owner_id)
    join_condition = _current_version_join()
    group_filters = (
        *filters,
        Source.kind == kind,
        SourceVersion.content_hash == content_hash_value,
    )
    total = int(
        (
            await session.execute(
                select(func.count(Source.id))
                .select_from(Source)
                .join(SourceVersion, join_condition)
                .where(*group_filters)
            )
        ).scalar_one()
    )
    if total < 2:
        raise ApiError(
            404,
            "dedup_group_not_found",
            "Duplicate group not found.",
            retryable=False,
        )
    rows = (
        await session.execute(
            select(Source.id)
            .select_from(Source)
            .join(SourceVersion, join_condition)
            .where(*group_filters)
            .order_by(Source.id.asc())
            .limit(limit)
            .offset(offset)
        )
    ).all()
    return DedupGroupSourcesOut(
        kind=cast(DocumentKind, kind),
        content_hash=content_hash_value,
        total=total,
        items=[row[0] for row in rows],
        pagination=PaginationOut(limit=limit, offset=offset, total=total),
    )


async def list_workspaces(
    session: AsyncSession,
    owner_id: UUID,
    limit: int,
    offset: int,
) -> WorkspaceListOut:
    async with consistent_read_transaction(session):
        return await _read_workspace_list(session, owner_id, limit, offset)


async def list_sources(
    session: AsyncSession,
    workspace_id: UUID,
    owner_id: UUID,
    kind: str | None,
    include_archived: bool,
    include_deleted: bool,
    limit: int,
    offset: int,
    updated_order: str | None = None,
    archived_only: bool = False,
    hide_excluded: bool = False,
) -> SourceListOut:
    async with consistent_read_transaction(session):
        return await _read_source_list(
            session,
            workspace_id,
            owner_id,
            kind,
            include_archived,
            include_deleted,
            limit,
            offset,
            updated_order,
            archived_only,
            hide_excluded,
        )


async def get_source_detail(
    session: AsyncSession,
    workspace_id: UUID,
    source_id: UUID,
    owner_id: UUID,
    versions_limit: int,
    versions_offset: int,
) -> SourceDetailOut:
    async with consistent_read_transaction(session):
        return await _read_source_detail(
            session,
            workspace_id,
            source_id,
            owner_id,
            versions_limit,
            versions_offset,
        )


async def get_dedup(
    session: AsyncSession,
    workspace_id: UUID,
    owner_id: UUID,
    groups_limit: int,
    groups_offset: int,
) -> DedupOut:
    async with consistent_read_transaction(session):
        return await _read_dedup(
            session,
            workspace_id,
            owner_id,
            groups_limit,
            groups_offset,
        )


async def get_dedup_group_sources(
    session: AsyncSession,
    workspace_id: UUID,
    owner_id: UUID,
    kind: str,
    content_hash_value: str,
    limit: int,
    offset: int,
) -> DedupGroupSourcesOut:
    async with consistent_read_transaction(session):
        return await _read_dedup_group_sources(
            session,
            workspace_id,
            owner_id,
            kind,
            content_hash_value,
            limit,
            offset,
        )
