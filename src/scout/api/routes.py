import time
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import JSONResponse
from sqlalchemy import and_, select
from sqlalchemy.ext.asyncio import AsyncSession

from scout import CORPUS_REVISION, SPEC_REVISION
from scout.api.schemas import (
    AskOut,
    AskRequest,
    CorpusCountsOut,
    CorpusListOut,
    CorpusSummaryOut,
    DocumentOut,
    LiveOut,
    MetaOut,
    PaginationOut,
    PullOut,
    ReadyOut,
    RuntimeOut,
)
from scout.config import Settings
from scout.corpus.fixtures import FixtureEntry, find_fixture, validate_fixture
from scout.corpus.generator import CorpusDocument
from scout.corpus.ids import DEMO_WORKSPACE_ID
from scout.db import consistent_read_transaction
from scout.demo_state import DemoAudit, audit_demo_state, load_demo_documents
from scout.errors import ApiError, error_payload
from scout.limits import MAX_QUERY_OFFSET
from scout.models import Source, SourceVersion
from scout.readiness import check_readiness

router = APIRouter(prefix="/api/v1")


def get_settings(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


SettingsDep = Annotated[Settings, Depends(get_settings)]


async def get_session(request: Request) -> AsyncIterator[AsyncSession]:
    async with request.app.state.sessionmaker() as session:
        yield session


SessionDep = Annotated[AsyncSession, Depends(get_session)]


def _require_demo(settings: Settings) -> None:
    if settings.mode != "demo":
        raise ApiError(
            status_code=409,
            code="demo_mode_required",
            message="This endpoint is available only in demo mode.",
            retryable=False,
        )


def _document_out(doc: CorpusDocument) -> DocumentOut:
    return DocumentOut(
        id=doc.id,
        source_id=doc.source_id,
        slug=doc.slug,
        kind=doc.kind,
        revision=doc.revision,
        title=doc.title,
        content=doc.content,
        content_hash=doc.content_hash,
        metadata=dict(doc.metadata) if isinstance(doc.metadata, dict) else {},
        corpus_revision=doc.corpus_revision,
        synthetic=doc.synthetic,
        origin="synthetic",
    )


def _summary_out(audit: DemoAudit) -> CorpusSummaryOut:
    counts = audit.counts.as_dict()
    return CorpusSummaryOut(
        corpus_revision=CORPUS_REVISION,
        seeded=audit.integrity != "empty",
        integrity=audit.integrity,
        counts=CorpusCountsOut(
            total=int(counts["total"]),
            sources=int(counts["sources"]),
            content_hashes=int(counts["content_hashes"]),
            by_kind=dict(counts["by_kind"]),
        ),
        expected_digest=audit.expected_digest,
        actual_digest=audit.actual_digest,
    )


@router.get("/health/live", response_model=LiveOut)
async def health_live(settings: SettingsDep) -> LiveOut:
    return LiveOut(mode=settings.mode)


@router.get("/health/ready", response_model=ReadyOut)
async def health_ready(request: Request, settings: SettingsDep) -> JSONResponse | ReadyOut:
    script_location: Path = request.app.state.alembic_script_location
    result = await check_readiness(request.app.state.engine, script_location)
    if not result.ready:
        payload = error_payload(
            code="not_ready",
            message="Service is not ready",
            retryable=True,
            request_id=request.state.request_id,
            extra={"status": "not_ready", "checks": result.checks},
        )
        return JSONResponse(status_code=503, content=payload)
    return ReadyOut(mode=settings.mode, checks=result.checks)


@router.get("/meta", response_model=MetaOut)
async def meta(request: Request, settings: SettingsDep, session: SessionDep) -> MetaOut:
    async with consistent_read_transaction(session):
        audit = await audit_demo_state(session)
    tracker = request.app.state.tracker
    snapshot = tracker.snapshot()
    return MetaOut(
        mode=settings.mode,
        spec_revision=SPEC_REVISION,
        corpus_revision=CORPUS_REVISION,
        demo_available=settings.mode == "demo",
        live_available=False,
        model_available=False,
        corpus=_summary_out(audit),
        runtime=RuntimeOut(
            active_demo_pulls=snapshot.active_demo_pulls,
            pull_started_count=snapshot.pull_started_count,
        ),
    )


@router.get("/demo/corpus", response_model=CorpusListOut)
async def list_corpus(
    settings: SettingsDep,
    session: SessionDep,
    kind: Annotated[
        Literal["vacancy", "resume", "project", "course", "note"] | None,
        Query(),
    ] = None,
    source_id: Annotated[UUID | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0, le=MAX_QUERY_OFFSET)] = 0,
) -> CorpusListOut:
    _require_demo(settings)
    async with consistent_read_transaction(session):
        docs = await load_demo_documents(session)
        audit = await audit_demo_state(session)
    filtered = [
        doc
        for doc in docs
        if (kind is None or doc.kind == kind) and (source_id is None or doc.source_id == source_id)
    ]
    page = filtered[offset : offset + limit]
    summary = _summary_out(audit)
    return CorpusListOut(
        **summary.model_dump(),
        items=[_document_out(doc) for doc in page],
        pagination=PaginationOut(limit=limit, offset=offset, total=len(filtered)),
    )


@router.get("/demo/corpus/{version_id}", response_model=DocumentOut)
async def get_corpus_document(
    version_id: UUID,
    settings: SettingsDep,
    session: SessionDep,
) -> DocumentOut:
    _require_demo(settings)
    docs = await load_demo_documents(session)
    for doc in docs:
        if doc.id == version_id:
            return _document_out(doc)
    raise ApiError(404, "not_found", "Resource not found", retryable=False)


@router.post("/demo/sources/{source_id}/pull", response_model=PullOut)
async def pull_demo_source(
    source_id: UUID,
    request: Request,
    settings: SettingsDep,
) -> PullOut:
    _require_demo(settings)
    sessionmaker = request.app.state.sessionmaker
    async with sessionmaker() as session:
        result = await session.execute(
            select(
                SourceVersion.id,
                SourceVersion.source_id,
                SourceVersion.revision,
                SourceVersion.content_hash,
                SourceVersion.corpus_revision,
            )
            .select_from(SourceVersion)
            .join(
                Source,
                and_(
                    Source.workspace_id == SourceVersion.workspace_id,
                    Source.id == SourceVersion.source_id,
                ),
            )
            .where(
                SourceVersion.workspace_id == DEMO_WORKSPACE_ID,
                SourceVersion.source_id == source_id,
            )
            .order_by(SourceVersion.revision.desc(), SourceVersion.id.desc())
            .limit(1)
        )
        row = result.first()
    if row is None:
        raise ApiError(404, "not_found", "Resource not found", retryable=False)
    delay_ms = settings.demo_source_delay_ms
    tracker = request.app.state.tracker
    adapter = request.app.state.adapter
    tracker.begin()
    started = time.perf_counter()
    try:
        ack = await adapter.pull(
            source_id=source_id,
            content_hash=row.content_hash,
            delay_ms=delay_ms,
        )
    finally:
        tracker.end()
    elapsed_ms = round((time.perf_counter() - started) * 1000, 3)
    if ack.source_id != source_id or ack.content_hash != row.content_hash or not ack.unchanged:
        raise ApiError(
            500,
            "internal_error",
            "Source pull acknowledgement did not match the requested source.",
            retryable=True,
        )
    return PullOut(
        corpus_revision=row.corpus_revision or CORPUS_REVISION,
        source_id=row.source_id,
        version_id=row.id,
        revision=row.revision,
        content_hash=row.content_hash,
        delay_ms=delay_ms,
        elapsed_ms=elapsed_ms,
        unchanged=ack.unchanged,
    )


@router.post("/ask", response_model=AskOut)
async def ask(
    payload: AskRequest,
    request: Request,
    settings: SettingsDep,
) -> AskOut:
    if settings.mode == "live":
        raise ApiError(
            status_code=503,
            code="live_unavailable",
            message="Live model integration is not available in Scout S01.",
            retryable=False,
        )
    bundle = request.app.state.fixtures
    entry: FixtureEntry | None = find_fixture(bundle, payload.question)
    if entry is None:
        raise ApiError(
            status_code=404,
            code="demo_fixture_not_found",
            message="No pre-recorded answer exists for this question in demo mode.",
            retryable=False,
        )
    sessionmaker = request.app.state.sessionmaker
    async with sessionmaker() as session, consistent_read_transaction(session):
        audit = await audit_demo_state(session)
        actual = await load_demo_documents(session) if audit.ok else []
    expected: list[CorpusDocument] = request.app.state.expected_corpus
    problems = [] if audit.ok else ["corpus_audit_failed"]
    if audit.ok:
        problems = validate_fixture(bundle, entry, actual, expected)
    if problems:
        raise ApiError(
            status_code=409,
            code="demo_corpus_unavailable",
            message="Demo corpus is unavailable or does not match the recorded answer.",
            retryable=False,
        )
    return AskOut(
        fixture_revision=bundle.fixture_revision,
        corpus_revision=bundle.corpus_revision,
        fixture_id=entry.id,
        outcome=entry.outcome,
        answer=entry.answer,
        claims=entry.claims,
        citations=entry.citations,
        missing_evidence=entry.missing_evidence,
    )
