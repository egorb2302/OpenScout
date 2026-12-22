import asyncio
import contextlib
import logging
import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import and_, delete, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from scout.config import Settings
from scout.db import consistent_read_transaction
from scout.models import (
    Chunk,
    IndexGeneration,
    QuestionRun,
    QuestionRunCall,
    RunCitation,
    RunClaim,
    RunClaimCitation,
    RunContextPassage,
    Source,
    VersionIndexState,
    Workspace,
)
from scout.rag import (
    LIVE_PROVIDER,
    NO_EVIDENCE_MESSAGE,
    REFERENCE_PROVIDER,
    AnswerModel,
    AnswerModelFactory,
    AnswerRequest,
    BudgetError,
    ModelCallError,
    ProviderResult,
    ValidatedCitation,
    ValidatedDraft,
    build_messages,
    build_request_payload,
    build_retrieval_config,
    build_usage_from_calls,
    compute_live_config_hash,
    default_answer_model_factory,
    measure_provider_request,
    request_fits,
    select_context,
    usage_dict,
    validate_answer_draft,
    validation_attempts_from_calls,
)
from scout.search import Passage, search_corpus

logger = logging.getLogger("scout.worker")

ACTIVE_RUN_STATUSES = ("retrieving", "answering")


@dataclass(slots=True)
class ClaimedRun:
    run_id: UUID
    workspace_id: UUID
    owner_id: UUID
    question: str
    top_k: int
    provider: str
    model_id: str
    live_config_hash: str | None
    filters: dict[str, Any]
    attempt: int
    max_attempts: int
    claim_epoch: int
    deadline_at: datetime
    retrieval_strategy: str = "vector"
    reranker: str = "none"


def _log_event(event: str, **fields: Any) -> None:
    logger.info(
        "%s",
        __import__("json").dumps(
            {"event": event, **fields}, ensure_ascii=False, separators=(",", ":")
        ),
    )


def _remaining_seconds(deadline_at: datetime) -> float:
    return (deadline_at - datetime.now(UTC)).total_seconds()


def _timeout_arg(seconds: float) -> float:
    return max(0.001, seconds)


_CONTROL_WRITE_TIMEOUT_SECONDS = 1.0


def _control_timeout(claimed: ClaimedRun) -> float:
    remaining = _remaining_seconds(claimed.deadline_at)
    if remaining <= 0:
        return _CONTROL_WRITE_TIMEOUT_SECONDS
    return max(0.1, min(remaining, _CONTROL_WRITE_TIMEOUT_SECONDS))


def _filters_for_run(
    filters: dict[str, Any],
) -> tuple[tuple[UUID, ...] | None, tuple[str, ...] | None]:
    raw_source_ids = filters.get("source_ids")
    source_ids = (
        tuple(UUID(str(item)) for item in raw_source_ids)
        if isinstance(raw_source_ids, list) and raw_source_ids
        else None
    )
    raw_kinds = filters.get("kinds")
    kinds = (
        tuple(str(item) for item in raw_kinds)
        if isinstance(raw_kinds, list) and raw_kinds
        else None
    )
    return source_ids, kinds


async def _now(session: AsyncSession) -> datetime:
    value = await session.scalar(select(func.clock_timestamp()))
    assert isinstance(value, datetime)
    return value


async def _calls_for_run(session: AsyncSession, run_id: UUID) -> list[QuestionRunCall]:
    return list(
        (
            await session.execute(
                select(QuestionRunCall)
                .where(QuestionRunCall.run_id == run_id)
                .order_by(QuestionRunCall.call_index.asc())
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        )
        .scalars()
        .all()
    )


async def _fail_expired_run(
    session: AsyncSession,
    run: QuestionRun,
    code: str,
    now: datetime,
    settings: Settings,
) -> None:
    calls = await _calls_for_run(session, run.id)
    run.status = "failed"
    run.error_code = code
    run.error_details = []
    run.outcome = None
    run.evidence_lost = False
    run.completed_at = now
    run.lease_until = None
    run.lease_renewed_at = None
    run.updated_at = now
    run.model_call_count = len(calls)
    run.validation_attempts = validation_attempts_from_calls(calls)
    if calls:
        run.usage = build_usage_from_calls(
            provider=run.provider,
            model_id=run.model_id,
            calls=calls,
            settings=settings,
            outcome=code,
        )
    else:
        run.usage = None


async def _expire_run(
    session: AsyncSession,
    run: QuestionRun,
    now: datetime,
    settings: Settings,
) -> str:
    if run.status not in ACTIVE_RUN_STATUSES:
        return "none"
    calls = await _calls_for_run(session, run.id)
    reserved = [call for call in calls if call.status == "reserved"]
    if reserved:
        for call in reserved:
            call.status = "ambiguous"
            call.outcome = "model_call_ambiguous"
            call.error_code = None
            call.completed_at = now
        await _fail_expired_run(session, run, "model_call_ambiguous", now, settings)
        return "failed"
    if run.deadline_at is not None and run.deadline_at <= now:
        await _fail_expired_run(session, run, "run_timeout", now, settings)
        return "failed"
    if run.attempt >= run.max_attempts:
        await _fail_expired_run(session, run, "attempts_exhausted", now, settings)
        return "failed"
    return "reclaimable"


async def expire_due_question_runs(
    sessionmaker: Any,
    settings: Settings,
    *,
    limit: int = 20,
) -> int:
    failed = 0
    while True:
        async with sessionmaker() as session, session.begin():
            rows = list(
                (
                    await session.execute(
                        select(QuestionRun)
                        .where(
                            QuestionRun.status.in_(ACTIVE_RUN_STATUSES),
                            or_(
                                QuestionRun.lease_until < func.clock_timestamp(),
                                QuestionRun.deadline_at <= func.clock_timestamp(),
                            ),
                        )
                        .order_by(QuestionRun.created_at.asc(), QuestionRun.id.asc())
                        .limit(limit)
                        .with_for_update(skip_locked=True)
                        .execution_options(populate_existing=True)
                    )
                )
                .scalars()
                .all()
            )
            if not rows:
                return failed
            now = await _now(session)
            progressed = 0
            for run in rows:
                outcome = await _expire_run(session, run, now, settings)
                if outcome == "failed":
                    failed += 1
                    progressed += 1
            if progressed == 0:
                return failed


async def claim_next_question_run(
    sessionmaker: Any,
    settings: Settings,
) -> ClaimedRun | None:
    while True:
        async with sessionmaker() as session, session.begin():
            rows = list(
                (
                    await session.execute(
                        select(QuestionRun)
                        .where(
                            or_(
                                QuestionRun.status == "queued",
                                and_(
                                    QuestionRun.status.in_(ACTIVE_RUN_STATUSES),
                                    or_(
                                        QuestionRun.lease_until < func.clock_timestamp(),
                                        QuestionRun.deadline_at <= func.clock_timestamp(),
                                    ),
                                ),
                            )
                        )
                        .order_by(QuestionRun.created_at.asc(), QuestionRun.id.asc())
                        .limit(5)
                        .with_for_update(skip_locked=True)
                        .execution_options(populate_existing=True)
                    )
                )
                .scalars()
                .all()
            )
            if not rows:
                return None
            now = await _now(session)
            progressed = False
            for run in rows:
                if run.status in ACTIVE_RUN_STATUSES:
                    outcome = await _expire_run(session, run, now, settings)
                    if outcome == "failed":
                        progressed = True
                        continue
                    if outcome != "reclaimable":
                        continue
                if run.deadline_at is None:
                    run.deadline_at = now + timedelta(seconds=settings.question_run_timeout_seconds)
                run.attempt += 1
                run.claim_epoch = int(run.claim_epoch) + 1
                run.status = "retrieving"
                run.lease_until = now + timedelta(seconds=settings.job_lease_seconds)
                run.lease_renewed_at = now
                run.updated_at = now
                await session.flush()
                return ClaimedRun(
                    run_id=run.id,
                    workspace_id=run.workspace_id,
                    owner_id=run.owner_id,
                    question=run.question,
                    top_k=run.top_k,
                    provider=run.provider,
                    model_id=run.model_id,
                    live_config_hash=run.live_config_hash,
                    filters=dict(run.filters or {}),
                    attempt=run.attempt,
                    max_attempts=run.max_attempts,
                    claim_epoch=int(run.claim_epoch),
                    deadline_at=run.deadline_at,
                    retrieval_strategy=run.retrieval_strategy,
                    reranker=run.reranker,
                )
            if not progressed:
                return None


async def _heartbeat_run_loop(
    sessionmaker: Any,
    run_id: UUID,
    claim_epoch: int,
    lease_seconds: int,
    stop_event: asyncio.Event,
    lost_event: asyncio.Event,
) -> None:
    interval = max(0.05, lease_seconds / 3.0)
    while not stop_event.is_set():
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=interval)
            return
        except TimeoutError:
            pass
        try:
            async with sessionmaker() as session, session.begin():
                run = (
                    await session.execute(
                        select(QuestionRun)
                        .where(QuestionRun.id == run_id)
                        .with_for_update()
                        .execution_options(populate_existing=True)
                    )
                ).scalar_one_or_none()
                now = await _now(session)
                if (
                    run is None
                    or int(run.claim_epoch) != claim_epoch
                    or run.status not in ACTIVE_RUN_STATUSES
                    or run.lease_until is None
                    or run.lease_until <= now
                ):
                    lost_event.set()
                    return
                run.lease_until = now + timedelta(seconds=lease_seconds)
                run.lease_renewed_at = now
                run.updated_at = now
        except Exception:
            lost_event.set()
            return


async def _fail_run_fenced(
    sessionmaker: Any,
    settings: Settings,
    claimed: ClaimedRun,
    code: str,
    *,
    error_details: list[str] | None = None,
    timeout_seconds: float | None = None,
) -> bool:
    async def operation() -> bool:
        async with sessionmaker() as session, session.begin():
            run = (
                await session.execute(
                    select(QuestionRun)
                    .where(QuestionRun.id == claimed.run_id)
                    .with_for_update()
                    .execution_options(populate_existing=True)
                )
            ).scalar_one_or_none()
            now = await _now(session)
            if (
                run is None
                or int(run.claim_epoch) != claimed.claim_epoch
                or run.status not in ACTIVE_RUN_STATUSES
                or run.lease_until is None
                or run.lease_until <= now
            ):
                return False
            calls = await _calls_for_run(session, run.id)
            run.status = "failed"
            run.error_code = code
            run.error_details = list(error_details or [])
            run.outcome = None
            run.evidence_lost = False
            run.completed_at = now
            run.lease_until = None
            run.lease_renewed_at = None
            run.updated_at = now
            run.model_call_count = len(calls)
            run.validation_attempts = validation_attempts_from_calls(calls)
            run.usage = (
                build_usage_from_calls(
                    provider=run.provider,
                    model_id=run.model_id,
                    calls=calls,
                    settings=settings,
                    outcome=code,
                )
                if calls
                else None
            )
            return True

    try:
        if timeout_seconds is None:
            return await operation()
        async with asyncio.timeout(_timeout_arg(timeout_seconds)):
            return await operation()
    except TimeoutError:
        return False


async def _lock_completion_context(
    session: AsyncSession,
    claimed: ClaimedRun,
    *,
    required_status: str = "answering",
) -> tuple[QuestionRun, list[Source], datetime, list[RunContextPassage]] | None:
    workspace = (
        await session.execute(
            select(Workspace)
            .where(
                Workspace.id == claimed.workspace_id,
                Workspace.owner_id == claimed.owner_id,
            )
            .with_for_update(read=True)
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if workspace is None:
        return None
    source_ids = list(
        (
            await session.execute(
                select(RunContextPassage.source_id)
                .where(RunContextPassage.run_id == claimed.run_id)
                .distinct()
                .order_by(RunContextPassage.source_id.asc())
            )
        )
        .scalars()
        .all()
    )
    sources: list[Source] = []
    if source_ids:
        sources = list(
            (
                await session.execute(
                    select(Source)
                    .where(
                        Source.workspace_id == claimed.workspace_id,
                        Source.owner_id == claimed.owner_id,
                        Source.id.in_(source_ids),
                    )
                    .order_by(Source.id.asc())
                    .with_for_update(read=True)
                    .execution_options(populate_existing=True)
                )
            )
            .scalars()
            .all()
        )
    run = (
        await session.execute(
            select(QuestionRun)
            .where(QuestionRun.id == claimed.run_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    now = await _now(session)
    if (
        run is None
        or int(run.claim_epoch) != claimed.claim_epoch
        or run.status != required_status
        or run.lease_until is None
        or run.lease_until <= now
    ):
        return None
    prov = list(
        (
            await session.execute(
                select(RunContextPassage)
                .where(RunContextPassage.run_id == run.id)
                .order_by(RunContextPassage.selected_position.asc())
            )
        )
        .scalars()
        .all()
    )
    return run, sources, now, prov


async def _provenance_eligibility(
    session: AsyncSession,
    run: QuestionRun,
    source_map: dict[UUID, Source],
    state: str,
) -> dict[UUID, tuple[RunContextPassage, bool]]:
    rows = list(
        (
            await session.execute(
                select(RunContextPassage, VersionIndexState, IndexGeneration)
                .outerjoin(
                    VersionIndexState,
                    and_(
                        VersionIndexState.source_version_id == RunContextPassage.source_version_id,
                        VersionIndexState.workspace_id == run.workspace_id,
                        VersionIndexState.source_id == RunContextPassage.source_id,
                    ),
                )
                .outerjoin(
                    IndexGeneration,
                    and_(
                        IndexGeneration.id == VersionIndexState.active_generation_id,
                        IndexGeneration.workspace_id == run.workspace_id,
                        IndexGeneration.source_id == RunContextPassage.source_id,
                        IndexGeneration.source_version_id == RunContextPassage.source_version_id,
                    ),
                )
                .where(
                    RunContextPassage.run_id == run.id,
                    RunContextPassage.state == state,
                )
                .order_by(RunContextPassage.selected_position.asc())
            )
        ).all()
    )
    result: dict[UUID, tuple[RunContextPassage, bool]] = {}
    for prov, vis, generation in rows:
        source = source_map.get(prov.source_id)
        eligible = bool(
            source is not None
            and source.deleted_at is None
            and source.archived_at is None
            and not source.excluded
            and source.current_version_id == prov.source_version_id
            and vis is not None
            and vis.active_generation_id == prov.generation_id
            and generation is not None
            and generation.stage == "ready"
            and generation.workspace_id == run.workspace_id
            and generation.source_id == prov.source_id
            and generation.source_version_id == prov.source_version_id
        )
        result[prov.chunk_id] = (prov, eligible)
    return result


async def _complete_failed_call(
    sessionmaker: Any,
    settings: Settings,
    claimed: ClaimedRun,
    code: str,
    latency_ms: float,
) -> str:
    async def operation() -> str:
        async with sessionmaker() as session, session.begin():
            context = await _lock_completion_context(session, claimed)
            if context is None:
                return "stale"
            run, _, now, _ = context
            calls = await _calls_for_run(session, run.id)
            active_call = next((call for call in calls if call.status == "reserved"), None)
            if active_call is None:
                return "stale"
            active_call.status = "failed"
            active_call.outcome = code
            active_call.error_code = code
            active_call.latency_ms = max(0.0, latency_ms)
            active_call.completed_at = now
            run.status = "failed"
            run.error_code = code
            run.error_details = []
            run.outcome = None
            run.evidence_lost = False
            run.completed_at = now
            run.lease_until = None
            run.lease_renewed_at = None
            run.updated_at = now
            run.model_call_count = len(calls)
            run.validation_attempts = validation_attempts_from_calls(calls)
            run.usage = build_usage_from_calls(
                provider=run.provider,
                model_id=run.model_id,
                calls=calls,
                settings=settings,
                outcome=code,
            )
            return "failed"

    try:
        async with asyncio.timeout(_control_timeout(claimed)):
            return await operation()
    except TimeoutError:
        return "stale"


def _citation_row_payload(citation: ValidatedCitation) -> dict[str, Any]:
    return {
        "chunk_id": citation.chunk_id,
        "source_id": citation.passage.source_id,
        "source_version_id": citation.passage.version_id,
        "revision": citation.passage.revision,
        "source_kind": citation.passage.kind,
        "quote": citation.quote,
        "char_start": citation.char_start,
        "char_end": citation.char_end,
        "page": citation.page,
        "heading": citation.heading,
        "content_hash": citation.content_hash,
        "evidence_lost": False,
        "evidence_lost_at": None,
    }


async def _insert_ready_result(
    session: AsyncSession,
    run: QuestionRun,
    draft: ValidatedDraft,
    claimed: ClaimedRun,
    selected_passages: tuple[Passage, ...],
    now: datetime,
    *,
    loss_detected: bool,
    deleted_source_ids: set[UUID],
    settings: Settings,
    calls: list[QuestionRunCall],
) -> str:
    deleted_chunk_ids: set[UUID] = set()
    passage_by_chunk = {passage.chunk_id: passage for passage in selected_passages}
    cited_chunk_ids = {citation.chunk_id for citation in draft.citations}
    if cited_chunk_ids:
        rows = list(
            (
                await session.execute(
                    select(Chunk).where(
                        Chunk.workspace_id == run.workspace_id,
                        Chunk.id.in_(list(cited_chunk_ids)),
                    )
                )
            )
            .scalars()
            .all()
        )
        db_chunks = {chunk.id: chunk for chunk in rows}
        for chunk_id in cited_chunk_ids:
            passage = passage_by_chunk.get(chunk_id)
            if passage is None:
                deleted_chunk_ids.add(chunk_id)
                continue
            if passage.source_id in deleted_source_ids:
                deleted_chunk_ids.add(chunk_id)
                continue
            chunk = db_chunks.get(chunk_id)
            if (
                chunk is None
                or chunk.source_id != passage.source_id
                or chunk.source_version_id != passage.version_id
                or chunk.normalized_text != passage.quote
                or chunk.content_hash != passage.content_hash
                or chunk.char_start != passage.char_start
                or chunk.char_end != passage.char_end
            ):
                deleted_chunk_ids.add(chunk_id)
    all_free_text_lost = loss_detected or any(
        citation.chunk_id in deleted_chunk_ids for citation in draft.citations
    )
    if loss_detected and not draft.citations:
        all_free_text_lost = True
    citation_ids: dict[tuple[UUID, int, int], UUID] = {}
    citation_rows: list[RunCitation] = []
    for citation in draft.citations:
        if citation.key in citation_ids:
            continue
        citation_id = uuid4()
        citation_ids[citation.key] = citation_id
        lost = citation.chunk_id in deleted_chunk_ids
        if lost:
            row = RunCitation(
                id=citation_id,
                run_id=run.id,
                chunk_id=citation.chunk_id,
                source_id=citation.passage.source_id,
                source_version_id=citation.passage.version_id,
                revision=citation.passage.revision,
                source_kind=citation.passage.kind,
                quote=None,
                char_start=None,
                char_end=None,
                page=None,
                heading=None,
                content_hash=None,
                evidence_lost=True,
                evidence_lost_at=now,
                created_at=now,
            )
        else:
            payload = _citation_row_payload(citation)
            row = RunCitation(
                id=citation_id,
                run_id=run.id,
                source_id=citation.passage.source_id,
                source_version_id=citation.passage.version_id,
                revision=citation.passage.revision,
                source_kind=citation.passage.kind,
                quote=payload["quote"],
                char_start=payload["char_start"],
                char_end=payload["char_end"],
                page=payload["page"],
                heading=payload["heading"],
                content_hash=payload["content_hash"],
                evidence_lost=False,
                evidence_lost_at=None,
                created_at=now,
                chunk_id=citation.chunk_id,
            )
        session.add(row)
        citation_rows.append(row)
    await session.flush()
    claim_id_for_links: list[tuple[UUID, list[UUID]]] = []
    for position, claim in enumerate(draft.claims):
        claim_id = uuid4()
        if all_free_text_lost:
            claim_row = RunClaim(
                id=claim_id,
                run_id=run.id,
                position=position,
                status="evidence_lost",
                text=None,
                evidence_lost=True,
                created_at=now,
            )
            linked_ids: list[UUID] = []
        else:
            claim_row = RunClaim(
                id=claim_id,
                run_id=run.id,
                position=position,
                status=claim.status,
                text=claim.text,
                evidence_lost=False,
                created_at=now,
            )
            linked_ids = []
            for citation in claim.citations:
                linked_citation_id = citation_ids.get(citation.key)
                if linked_citation_id is None and citation.chunk_id in deleted_chunk_ids:
                    continue
                if linked_citation_id is not None:
                    linked_ids.append(linked_citation_id)
        session.add(claim_row)
        claim_id_for_links.append((claim_id, linked_ids))
    await session.flush()
    for claim_id, linked_ids in claim_id_for_links:
        for citation_id in dict.fromkeys(linked_ids):
            session.add(
                RunClaimCitation(
                    run_id=run.id,
                    claim_id=claim_id,
                    citation_id=citation_id,
                )
            )
    run.status = "ready"
    run.outcome = draft.outcome
    run.missing_evidence = [] if all_free_text_lost else list(draft.missing_evidence)
    run.evidence_lost = all_free_text_lost
    run.completed_at = now
    run.lease_until = None
    run.lease_renewed_at = None
    run.updated_at = now
    run.error_code = None
    run.error_details = []
    run.model_call_count = len(calls)
    run.validation_attempts = validation_attempts_from_calls(calls)
    run.usage = build_usage_from_calls(
        provider=run.provider,
        model_id=run.model_id,
        calls=calls,
        settings=settings,
        outcome="ok",
    )
    await session.flush()
    return "ready"


async def _dispatch_and_complete(
    sessionmaker: Any,
    settings: Settings,
    claimed: ClaimedRun,
    provider: AnswerModel,
    call_index: int,
    selected_passages: list[Passage],
    repair_errors: tuple[str, ...],
    first_errors: list[str],
) -> tuple[str, list[str]]:
    remaining = _remaining_seconds(claimed.deadline_at)
    if remaining <= 0:
        return await _timeout_call(sessionmaker, settings, claimed, "run_timeout", 0.0), []
    request = AnswerRequest(
        question=claimed.question,
        passages=tuple(selected_passages),
        repair_errors=repair_errors,
    )
    started = time.perf_counter()
    try:
        timeout_seconds = min(settings.answer_model_timeout_seconds, _timeout_arg(remaining))
        async with asyncio.timeout(_timeout_arg(remaining)):
            result = await provider.generate(request, timeout_seconds)
    except ModelCallError as exc:
        outcome = await _complete_failed_call(
            sessionmaker, settings, claimed, exc.code, exc.latency_ms
        )
        return outcome, []
    except TimeoutError:
        elapsed = round((time.perf_counter() - started) * 1000.0, 3)
        code = "run_timeout" if _remaining_seconds(claimed.deadline_at) <= 0 else "model_timeout"
        outcome = await _complete_failed_call(sessionmaker, settings, claimed, code, elapsed)
        return outcome, []
    except Exception:
        elapsed = round((time.perf_counter() - started) * 1000.0, 3)
        outcome = await _complete_failed_call(
            sessionmaker, settings, claimed, "internal_error", elapsed
        )
        return outcome, []
    draft, validation_errors = validate_answer_draft(result.content, tuple(selected_passages))
    remaining = _remaining_seconds(claimed.deadline_at)
    if remaining <= 0:
        outcome = await _complete_failed_call(
            sessionmaker, settings, claimed, "run_timeout", result.latency_ms
        )
        return outcome, []
    try:
        async with asyncio.timeout(_timeout_arg(remaining)):
            return await _complete_dispatch(
                sessionmaker,
                settings,
                claimed,
                call_index,
                tuple(selected_passages),
                first_errors,
                result,
                draft,
                validation_errors,
            )
    except TimeoutError:
        return "stale", []


async def _complete_dispatch(
    sessionmaker: Any,
    settings: Settings,
    claimed: ClaimedRun,
    call_index: int,
    selected_passages: tuple[Passage, ...],
    first_errors: list[str],
    result: ProviderResult,
    draft: ValidatedDraft | None,
    validation_errors: list[str],
) -> tuple[str, list[str]]:
    async with sessionmaker() as session, session.begin():
        context = await _lock_completion_context(session, claimed)
        if context is None:
            return "stale", []
        run, sources, now, prov = context
        source_map = {source.id: source for source in sources}
        calls = await _calls_for_run(session, run.id)
        active_call = next(
            (call for call in calls if call.call_index == call_index and call.status == "reserved"),
            None,
        )
        if active_call is None:
            return "stale", []
        now = await _now(session)
        if run.deadline_at is None or run.deadline_at <= now:
            active_call.status = "failed"
            active_call.outcome = "run_timeout"
            active_call.error_code = "run_timeout"
            active_call.latency_ms = max(0.0, result.latency_ms)
            active_call.completed_at = now
            run.status = "failed"
            run.error_code = "run_timeout"
            run.error_details = list(first_errors)
            run.outcome = None
            run.evidence_lost = False
            run.completed_at = now
            run.lease_until = None
            run.lease_renewed_at = None
            run.updated_at = now
            run.model_call_count = len(calls)
            run.validation_attempts = validation_attempts_from_calls(calls)
            run.usage = build_usage_from_calls(
                provider=run.provider,
                model_id=run.model_id,
                calls=calls,
                settings=settings,
                outcome="run_timeout",
            )
            return "failed", []
        ceiling = settings.live_model_max_cost_usd if run.provider == LIVE_PROVIDER else None
        usage_state = result.usage_state
        if run.provider == LIVE_PROVIDER and ceiling is not None:
            if usage_state != "valid":
                active_call.status = "completed"
                active_call.outcome = "model_cost_unknown"
                active_call.input_tokens = result.input_tokens
                active_call.output_tokens = result.output_tokens
                active_call.cost_estimate = None
                active_call.latency_ms = result.latency_ms
                active_call.completed_at = now
                run.status = "failed"
                run.error_code = "model_cost_unknown"
                run.error_details = []
                run.outcome = None
                run.evidence_lost = False
                run.completed_at = now
                run.lease_until = None
                run.lease_renewed_at = None
                run.updated_at = now
                run.model_call_count = len(calls)
                run.validation_attempts = validation_attempts_from_calls(calls)
                run.usage = build_usage_from_calls(
                    provider=run.provider,
                    model_id=run.model_id,
                    calls=calls,
                    settings=settings,
                    outcome="model_cost_unknown",
                )
                return "failed", []
            assert result.input_tokens is not None and result.output_tokens is not None
            assert settings.live_model_input_cost_per_mtok is not None
            assert settings.live_model_output_cost_per_mtok is not None
            actual_cost = (
                result.input_tokens * settings.live_model_input_cost_per_mtok / 1_000_000.0
                + result.output_tokens * settings.live_model_output_cost_per_mtok / 1_000_000.0
            )
            if actual_cost > ceiling + 1e-9 or (
                active_call.reserved_cost_usd is not None
                and actual_cost > active_call.reserved_cost_usd + 1e-9
            ):
                active_call.status = "completed"
                active_call.outcome = "model_cost_limit_exceeded"
                active_call.input_tokens = result.input_tokens
                active_call.output_tokens = result.output_tokens
                active_call.cost_estimate = actual_cost
                active_call.latency_ms = result.latency_ms
                active_call.completed_at = now
                run.status = "failed"
                run.error_code = "model_cost_limit_exceeded"
                run.error_details = validation_errors
                run.outcome = None
                run.evidence_lost = False
                run.completed_at = now
                run.lease_until = None
                run.lease_renewed_at = None
                run.updated_at = now
                run.model_call_count = len(calls)
                run.validation_attempts = validation_attempts_from_calls(calls)
                run.usage = build_usage_from_calls(
                    provider=run.provider,
                    model_id=run.model_id,
                    calls=calls,
                    settings=settings,
                    outcome="model_cost_limit_exceeded",
                )
                return "failed", []
            call_cost: float | None = actual_cost
        elif run.provider == LIVE_PROVIDER:
            if usage_state != "valid":
                active_call.status = "failed"
                active_call.outcome = "model_rejected"
                active_call.error_code = "model_rejected"
                active_call.latency_ms = result.latency_ms
                active_call.completed_at = now
                run.status = "failed"
                run.error_code = "model_rejected"
                run.error_details = []
                run.outcome = None
                run.evidence_lost = False
                run.completed_at = now
                run.lease_until = None
                run.lease_renewed_at = None
                run.updated_at = now
                run.model_call_count = len(calls)
                run.validation_attempts = validation_attempts_from_calls(calls)
                run.usage = build_usage_from_calls(
                    provider=run.provider,
                    model_id=run.model_id,
                    calls=calls,
                    settings=settings,
                    outcome="model_rejected",
                )
                return "failed", []
            if (
                settings.live_model_input_cost_per_mtok is not None
                and settings.live_model_output_cost_per_mtok is not None
                and result.input_tokens is not None
                and result.output_tokens is not None
            ):
                call_cost = (
                    result.input_tokens * settings.live_model_input_cost_per_mtok / 1_000_000.0
                    + result.output_tokens * settings.live_model_output_cost_per_mtok / 1_000_000.0
                )
            else:
                call_cost = None
        else:
            call_cost = 0.0
        if draft is None:
            active_call.status = "completed"
            active_call.outcome = "invalid_output"
            active_call.error_code = None
            active_call.validation_errors = list(validation_errors)
            active_call.input_tokens = result.input_tokens
            active_call.output_tokens = result.output_tokens
            active_call.cost_estimate = call_cost
            active_call.latency_ms = result.latency_ms
            active_call.completed_at = now
            run.model_call_count = len(calls)
            run.validation_attempts = validation_attempts_from_calls(calls)
            if call_index == 2:
                run.status = "failed"
                run.error_code = "answer_invalid"
                run.error_details = list(validation_errors)
                run.outcome = None
                run.evidence_lost = False
                run.completed_at = now
                run.lease_until = None
                run.lease_renewed_at = None
                run.updated_at = now
                run.usage = build_usage_from_calls(
                    provider=run.provider,
                    model_id=run.model_id,
                    calls=calls,
                    settings=settings,
                    outcome="invalid_output",
                )
                return "failed", []
            if run.deadline_at is not None and run.deadline_at <= now:
                run.status = "failed"
                run.error_code = "run_timeout"
                run.error_details = list(validation_errors)
                run.outcome = None
                run.evidence_lost = False
                run.completed_at = now
                run.lease_until = None
                run.lease_renewed_at = None
                run.updated_at = now
                run.usage = build_usage_from_calls(
                    provider=run.provider,
                    model_id=run.model_id,
                    calls=calls,
                    settings=settings,
                    outcome="run_timeout",
                )
                return "failed", []
            if run.provider == LIVE_PROVIDER:
                if settings.mode != "live" or (
                    not settings.live_model_configured
                    or compute_live_config_hash(settings) != run.live_config_hash
                ):
                    run.status = "failed"
                    run.error_code = "model_config_changed"
                    run.error_details = list(validation_errors)
                    run.outcome = None
                    run.evidence_lost = False
                    run.completed_at = now
                    run.lease_until = None
                    run.lease_renewed_at = None
                    run.updated_at = now
                    run.usage = build_usage_from_calls(
                        provider=run.provider,
                        model_id=run.model_id,
                        calls=calls,
                        settings=settings,
                        outcome="model_config_changed",
                    )
                    return "failed", []
                eligibility = await _provenance_eligibility(session, run, source_map, "authorized")
                if not eligibility or not all(item[1] for item in eligibility.values()):
                    run.status = "failed"
                    run.error_code = "context_changed"
                    run.error_details = list(validation_errors)
                    run.outcome = None
                    run.evidence_lost = False
                    run.completed_at = now
                    run.lease_until = None
                    run.lease_renewed_at = None
                    run.updated_at = now
                    run.usage = build_usage_from_calls(
                        provider=run.provider,
                        model_id=run.model_id,
                        calls=calls,
                        settings=settings,
                        outcome="context_changed",
                    )
                    return "failed", []
            else:
                eligibility = await _provenance_eligibility(session, run, source_map, "authorized")
                if not eligibility or not all(item[1] for item in eligibility.values()):
                    run.status = "failed"
                    run.error_code = "context_changed"
                    run.error_details = list(validation_errors)
                    run.outcome = None
                    run.evidence_lost = False
                    run.completed_at = now
                    run.lease_until = None
                    run.lease_renewed_at = None
                    run.updated_at = now
                    run.usage = build_usage_from_calls(
                        provider=run.provider,
                        model_id=run.model_id,
                        calls=calls,
                        settings=settings,
                        outcome="context_changed",
                    )
                    return "failed", []
            now = await _now(session)
            if run.deadline_at is None or run.deadline_at <= now:
                run.status = "failed"
                run.error_code = "run_timeout"
                run.error_details = list(validation_errors)
                run.outcome = None
                run.evidence_lost = False
                run.completed_at = now
                run.lease_until = None
                run.lease_renewed_at = None
                run.updated_at = now
                run.model_call_count = len(calls)
                run.validation_attempts = validation_attempts_from_calls(calls)
                run.usage = build_usage_from_calls(
                    provider=run.provider,
                    model_id=run.model_id,
                    calls=calls,
                    settings=settings,
                    outcome="run_timeout",
                )
                return "failed", []
            repair_messages = build_messages(
                claimed.question, tuple(selected_passages), tuple(validation_errors)
            )
            repair_payload = build_request_payload(settings, claimed.model_id, repair_messages)
            remaining_cost: float | None = None
            if run.provider == LIVE_PROVIDER and ceiling is not None:
                spent = sum(float(call.cost_estimate or 0.0) for call in calls)
                if any(call.cost_estimate is None for call in calls):
                    remaining_cost = None
                else:
                    remaining_cost = ceiling - spent
            try:
                repair_budget = measure_provider_request(
                    settings,
                    repair_payload,
                    remaining_cost,
                    provider=run.provider,
                )
            except BudgetError:
                run.status = "failed"
                run.error_code = "model_cost_limit_unverifiable"
                run.error_details = list(validation_errors)
                run.outcome = None
                run.evidence_lost = False
                run.completed_at = now
                run.lease_until = None
                run.lease_renewed_at = None
                run.updated_at = now
                run.usage = build_usage_from_calls(
                    provider=run.provider,
                    model_id=run.model_id,
                    calls=calls,
                    settings=settings,
                    outcome="model_cost_limit_unverifiable",
                )
                return "failed", []
            if remaining_cost is not None and remaining_cost < 0:
                fits = False
            else:
                fits = request_fits(
                    repair_budget,
                    settings,
                    remaining_cost,
                    provider=run.provider,
                )
            if not fits:
                run.status = "failed"
                run.error_code = "model_cost_limit_exceeded"
                run.error_details = list(validation_errors)
                run.outcome = None
                run.evidence_lost = False
                run.completed_at = now
                run.lease_until = None
                run.lease_renewed_at = None
                run.updated_at = now
                run.usage = build_usage_from_calls(
                    provider=run.provider,
                    model_id=run.model_id,
                    calls=calls,
                    settings=settings,
                    outcome="model_cost_limit_exceeded",
                )
                return "failed", []
            repair_call = QuestionRunCall(
                id=uuid4(),
                run_id=run.id,
                call_index=2,
                kind="repair",
                claim_epoch=claimed.claim_epoch,
                status="reserved",
                outcome=None,
                error_code=None,
                validation_errors=[],
                input_tokens=None,
                output_tokens=None,
                cost_estimate=None,
                reserved_cost_usd=repair_budget.reserved_cost_usd,
                latency_ms=None,
                started_at=now,
                completed_at=None,
            )
            session.add(repair_call)
            run.updated_at = now
            run.model_call_count = len(calls) + 1
            return "repair_reserved", list(validation_errors)
        now = await _now(session)
        if run.deadline_at is None or run.deadline_at <= now:
            active_call.status = "failed"
            active_call.outcome = "run_timeout"
            active_call.error_code = "run_timeout"
            active_call.latency_ms = max(0.0, result.latency_ms)
            active_call.completed_at = now
            run.status = "failed"
            run.error_code = "run_timeout"
            run.error_details = list(first_errors)
            run.outcome = None
            run.evidence_lost = False
            run.completed_at = now
            run.lease_until = None
            run.lease_renewed_at = None
            run.updated_at = now
            run.model_call_count = len(calls)
            run.validation_attempts = validation_attempts_from_calls(calls)
            run.usage = build_usage_from_calls(
                provider=run.provider,
                model_id=run.model_id,
                calls=calls,
                settings=settings,
                outcome="run_timeout",
            )
            return "failed", []
        active_call.status = "completed"
        active_call.outcome = "ok"
        active_call.error_code = None
        active_call.validation_errors = []
        active_call.input_tokens = result.input_tokens
        active_call.output_tokens = result.output_tokens
        active_call.cost_estimate = call_cost
        active_call.latency_ms = result.latency_ms
        active_call.completed_at = now
        authorized_prov = [row for row in prov if row.state == "authorized"]
        if not authorized_prov:
            authorized_prov = list(prov)
        deleted_source_ids = {
            prov_row.source_id
            for prov_row in authorized_prov
            if source_map.get(prov_row.source_id) is None
            or source_map[prov_row.source_id].deleted_at is not None
        }
        loss_detected = any(
            source_map.get(prov_row.source_id) is None
            or source_map[prov_row.source_id].deleted_at is not None
            for prov_row in authorized_prov
        )
        outcome = await _insert_ready_result(
            session,
            run,
            draft,
            claimed,
            tuple(selected_passages),
            now,
            loss_detected=loss_detected,
            deleted_source_ids=deleted_source_ids,
            settings=settings,
            calls=calls,
        )
        return outcome, []


async def _complete_without_evidence(
    sessionmaker: Any,
    settings: Settings,
    claimed: ClaimedRun,
) -> str:
    async with sessionmaker() as session, session.begin():
        context = await _lock_completion_context(session, claimed)
        if context is None:
            return "stale"
        run, _, _, _ = context
        now = await _now(session)
        if run.deadline_at is None or run.deadline_at <= now:
            await _fail_expired_run(session, run, "run_timeout", now, settings)
            return "failed"
        zero_cost = (
            0.0
            if run.provider == REFERENCE_PROVIDER
            else (
                None
                if (
                    settings.live_model_input_cost_per_mtok is None
                    or settings.live_model_output_cost_per_mtok is None
                )
                else 0.0
            )
        )
        run.status = "ready"
        run.outcome = "insufficient_evidence"
        run.missing_evidence = [NO_EVIDENCE_MESSAGE]
        run.evidence_lost = False
        run.completed_at = now
        run.lease_until = None
        run.lease_renewed_at = None
        run.updated_at = now
        run.model_call_count = 0
        run.validation_attempts = 0
        run.usage = usage_dict(
            provider=run.provider,
            model_id=run.model_id,
            latency_ms=0.0,
            input_tokens=0,
            output_tokens=0,
            cost_estimate=zero_cost,
            outcome="skipped_no_evidence",
        )
        return "ready"


async def _timeout_call(
    sessionmaker: Any,
    settings: Settings,
    claimed: ClaimedRun,
    code: str,
    latency_ms: float,
) -> str:
    return await _complete_failed_call(sessionmaker, settings, claimed, code, latency_ms)


async def process_claimed_question_run(
    sessionmaker: Any,
    settings: Settings,
    claimed: ClaimedRun,
    *,
    answer_model_factory: AnswerModelFactory | None = None,
) -> str:
    stop_event = asyncio.Event()
    lost_event = asyncio.Event()
    heartbeat = asyncio.create_task(
        _heartbeat_run_loop(
            sessionmaker,
            claimed.run_id,
            claimed.claim_epoch,
            settings.job_lease_seconds,
            stop_event,
            lost_event,
        )
    )
    try:
        remaining = _remaining_seconds(claimed.deadline_at)
        if remaining <= 0:
            return (
                "failed"
                if await _fail_run_fenced(
                    sessionmaker, settings, claimed, "run_timeout", timeout_seconds=1.0
                )
                else "stale"
            )
        source_ids, kinds = _filters_for_run(claimed.filters)
        try:
            async with asyncio.timeout(_timeout_arg(remaining)):
                async with (
                    sessionmaker() as read_session,
                    consistent_read_transaction(read_session),
                ):
                    search_result = await search_corpus(
                        read_session,
                        settings,
                        claimed.workspace_id,
                        claimed.owner_id,
                        claimed.question,
                        source_ids,
                        kinds,
                        limit=20,
                        pool_limit=20,
                        requested_limit=20,
                        strategy=claimed.retrieval_strategy,
                        reranker=claimed.reranker,
                    )
        except TimeoutError:
            return (
                "failed"
                if await _fail_run_fenced(
                    sessionmaker, settings, claimed, "run_timeout", timeout_seconds=1.0
                )
                else "stale"
            )
        except Exception:
            return (
                "failed"
                if await _fail_run_fenced(
                    sessionmaker, settings, claimed, "internal_error", timeout_seconds=1.0
                )
                else "stale"
            )
        if lost_event.is_set():
            return "stale"
        coverage = dict(search_result.coverage)
        coverage["skipped"] = dict(coverage["skipped"])
        coverage["skipped"].setdefault("oversized_passage", 0)
        coverage["skipped"].setdefault("authorization_dropped", 0)
        coverage["skipped"].setdefault("context_budget", 0)
        remaining_cost = (
            settings.live_model_max_cost_usd
            if claimed.provider == LIVE_PROVIDER and settings.live_model_max_cost_usd is not None
            else None
        )
        selected, selected_meta, _, selection_error = select_context(
            settings,
            claimed.question,
            search_result.candidates,
            claimed.top_k,
            model_id=claimed.model_id,
            provider=claimed.provider,
            remaining_cost=remaining_cost,
            skipped=coverage["skipped"],
        )
        if selection_error is not None and not selected:
            return (
                "failed"
                if await _fail_run_fenced(
                    sessionmaker,
                    settings,
                    claimed,
                    selection_error,
                    timeout_seconds=1.0,
                )
                else "stale"
            )
        selected_passages = [item.passage for item in selected]
        selected_ids = {passage.chunk_id for passage in selected_passages}
        coverage["selected_passages"] = selected_meta.get("selected_passages", 0)
        coverage["context_tokens"] = selected_meta.get("context_tokens", 0)
        retrieval_config = build_retrieval_config(search_result.retrieval_config, selected_meta)
        candidate_ids = [
            {
                "chunk_id": str(passage.chunk_id),
                "version_id": str(passage.version_id),
                "source_id": str(passage.source_id),
                "rank": passage.rank,
                "score": passage.score,
                "selected": passage.chunk_id in selected_ids,
                "diagnostics": passage.diagnostics,
            }
            for passage in search_result.candidates
        ]
        async with sessionmaker() as session, session.begin():
            run = (
                await session.execute(
                    select(QuestionRun)
                    .where(QuestionRun.id == claimed.run_id)
                    .with_for_update()
                    .execution_options(populate_existing=True)
                )
            ).scalar_one_or_none()
            now = await _now(session)
            if (
                run is None
                or int(run.claim_epoch) != claimed.claim_epoch
                or run.status != "retrieving"
                or run.lease_until is None
                or run.lease_until <= now
            ):
                return "stale"
            run.status = "answering"
            run.updated_at = now
            run.retrieval_config = retrieval_config
            run.corpus_revision = search_result.corpus_revision
            run.coverage = coverage
            run.candidate_ids = candidate_ids
            await session.execute(
                delete(RunContextPassage).where(RunContextPassage.run_id == run.id)
            )
            for position, passage in enumerate(selected_passages):
                session.add(
                    RunContextPassage(
                        run_id=run.id,
                        chunk_id=passage.chunk_id,
                        source_id=passage.source_id,
                        source_version_id=passage.version_id,
                        generation_id=passage.generation_id,
                        selected_position=position,
                        state="proposed",
                        created_at=now,
                    )
                )
        if lost_event.is_set():
            return "stale"
        if not selected_passages:
            remaining_no_evidence = _remaining_seconds(claimed.deadline_at)
            if remaining_no_evidence <= 0:
                return (
                    "failed"
                    if await _fail_run_fenced(
                        sessionmaker, settings, claimed, "run_timeout", timeout_seconds=1.0
                    )
                    else "stale"
                )
            try:
                async with asyncio.timeout(_timeout_arg(remaining_no_evidence)):
                    return await _complete_without_evidence(sessionmaker, settings, claimed)
            except TimeoutError:
                return "stale"
        factory = answer_model_factory or default_answer_model_factory
        provider = factory(settings, claimed.provider, claimed.model_id)
        current_passages = list(selected_passages)
        remaining_reserve = _remaining_seconds(claimed.deadline_at)
        if remaining_reserve <= 0:
            return (
                "failed"
                if await _fail_run_fenced(
                    sessionmaker, settings, claimed, "run_timeout", timeout_seconds=1.0
                )
                else "stale"
            )
        try:
            async with asyncio.timeout(_timeout_arg(remaining_reserve)):
                reservation = await _reserve_call(
                    sessionmaker,
                    settings,
                    claimed,
                    1,
                    current_passages,
                    coverage,
                    retrieval_config,
                    candidate_ids,
                    (),
                    [],
                )
        except TimeoutError:
            return "stale"
        status = str(reservation["status"])
        if status != "reserved":
            return status
        current_passages = reservation["passages"]
        if lost_event.is_set() or _remaining_seconds(claimed.deadline_at) <= 0:
            try:
                await asyncio.wait_for(
                    _cancel_or_leave_reservation(sessionmaker, settings, claimed, 1, "run_timeout"),
                    timeout=_CONTROL_WRITE_TIMEOUT_SECONDS,
                )
            except TimeoutError:
                return "stale"
            return "stale" if lost_event.is_set() else "failed"
        provider_outcome, errors = await _dispatch_and_complete(
            sessionmaker,
            settings,
            claimed,
            provider,
            1,
            current_passages,
            (),
            [],
        )
        if provider_outcome == "repair_reserved":
            repair_errors = tuple(errors)
            if lost_event.is_set() or _remaining_seconds(claimed.deadline_at) <= 0:
                try:
                    await asyncio.wait_for(
                        _cancel_or_leave_reservation(
                            sessionmaker, settings, claimed, 2, "run_timeout"
                        ),
                        timeout=_CONTROL_WRITE_TIMEOUT_SECONDS,
                    )
                except TimeoutError:
                    return "stale"
                return "stale" if lost_event.is_set() else "failed"
            repair_outcome, _ = await _dispatch_and_complete(
                sessionmaker,
                settings,
                claimed,
                provider,
                2,
                current_passages,
                repair_errors,
                list(errors),
            )
            return repair_outcome
        return provider_outcome
    finally:
        stop_event.set()
        heartbeat.cancel()
        with contextlib.suppress(asyncio.CancelledError, Exception):
            await heartbeat


async def _cancel_or_leave_reservation(
    sessionmaker: Any,
    settings: Settings,
    claimed: ClaimedRun,
    call_index: int,
    code: str,
) -> None:
    async with sessionmaker() as session, session.begin():
        run = (
            await session.execute(
                select(QuestionRun)
                .where(QuestionRun.id == claimed.run_id)
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        ).scalar_one_or_none()
        now = await _now(session)
        if (
            run is None
            or int(run.claim_epoch) != claimed.claim_epoch
            or run.status != "answering"
            or run.lease_until is None
            or run.lease_until <= now
            or run.deadline_at is None
            or run.deadline_at <= now
        ):
            return
        call = (
            await session.execute(
                select(QuestionRunCall)
                .where(
                    QuestionRunCall.run_id == run.id,
                    QuestionRunCall.call_index == call_index,
                )
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        ).scalar_one_or_none()
        if call is None or call.status != "reserved":
            return
        call.status = "cancelled"
        call.outcome = "not_dispatched"
        call.error_code = None
        call.input_tokens = None
        call.output_tokens = None
        call.cost_estimate = None
        call.latency_ms = None
        call.completed_at = now
        calls = await _calls_for_run(session, run.id)
        run.status = "failed"
        run.error_code = code
        run.error_details = []
        run.outcome = None
        run.evidence_lost = False
        run.completed_at = now
        run.lease_until = None
        run.lease_renewed_at = None
        run.updated_at = now
        run.model_call_count = len(calls)
        run.validation_attempts = validation_attempts_from_calls(calls)
        run.usage = build_usage_from_calls(
            provider=run.provider,
            model_id=run.model_id,
            calls=calls,
            settings=settings,
            outcome=code,
        )


async def _reserve_call(
    sessionmaker: Any,
    settings: Settings,
    claimed: ClaimedRun,
    call_index: int,
    selected_passages: list[Passage],
    coverage: dict[str, Any],
    retrieval_config: dict[str, Any],
    candidate_ids: list[dict[str, Any]],
    repair_errors: tuple[str, ...],
    first_errors: list[str],
) -> dict[str, Any]:
    async with sessionmaker() as session, session.begin():
        context = await _lock_completion_context(session, claimed)
        if context is None:
            return {"status": "stale"}
        run, sources, now, prov = context
        source_map = {source.id: source for source in sources}
        calls = await _calls_for_run(session, run.id)
        now = await _now(session)
        if run.deadline_at is None or run.deadline_at <= now:
            run.status = "failed"
            run.error_code = "run_timeout"
            run.error_details = list(first_errors)
            run.outcome = None
            run.evidence_lost = False
            run.completed_at = now
            run.lease_until = None
            run.lease_renewed_at = None
            run.updated_at = now
            run.model_call_count = len(calls)
            run.validation_attempts = validation_attempts_from_calls(calls)
            run.usage = (
                build_usage_from_calls(
                    provider=run.provider,
                    model_id=run.model_id,
                    calls=calls,
                    settings=settings,
                    outcome="run_timeout",
                )
                if calls
                else None
            )
            return {"status": "failed"}
        if call_index == 1:
            if calls:
                return {"status": "stale"}
            eligibility = await _provenance_eligibility(session, run, source_map, "proposed")
            authorized_ids: set[UUID] = set()
            dropped = 0
            for passage in selected_passages:
                item = eligibility.get(passage.chunk_id)
                if item is not None and item[1]:
                    authorized_ids.add(passage.chunk_id)
                else:
                    dropped += 1
            if dropped:
                if authorized_ids:
                    await session.execute(
                        delete(RunContextPassage).where(
                            RunContextPassage.run_id == run.id,
                            RunContextPassage.chunk_id.notin_(list(authorized_ids)),
                        )
                    )
                else:
                    await session.execute(
                        delete(RunContextPassage).where(RunContextPassage.run_id == run.id)
                    )
                coverage["skipped"]["authorization_dropped"] = (
                    coverage["skipped"].get("authorization_dropped", 0) + dropped
                )
                selected_passages = [
                    passage for passage in selected_passages if passage.chunk_id in authorized_ids
                ]
                selected_strings = {str(passage.chunk_id) for passage in selected_passages}
                candidate_ids = [
                    {**item, "selected": item["chunk_id"] in selected_strings}
                    for item in candidate_ids
                ]
                selected_meta = {
                    "selected_passages": len(selected_passages),
                    "context_tokens": sum(passage.token_count for passage in selected_passages),
                    "selected_chunk_ids": [str(p.chunk_id) for p in selected_passages],
                    "context_max_tokens": settings.rag_context_max_tokens,
                    "max_passages": 5,
                    "top_k": claimed.top_k,
                }
                mutable_selection_fields = {
                    "selected_passages",
                    "context_tokens",
                    "selected_chunk_ids",
                    "context_max_tokens",
                    "max_passages",
                    "top_k",
                    "prompt_revision",
                    "schema_revision",
                }
                base_config = {
                    key: value
                    for key, value in retrieval_config.items()
                    if key not in mutable_selection_fields
                }
                retrieval_config = build_retrieval_config(base_config, selected_meta)
                coverage["selected_passages"] = selected_meta["selected_passages"]
                coverage["context_tokens"] = selected_meta["context_tokens"]
                run.coverage = coverage
                run.candidate_ids = candidate_ids
                run.retrieval_config = retrieval_config
            if not selected_passages:
                zero_cost = (
                    0.0
                    if run.provider == REFERENCE_PROVIDER
                    else (
                        None
                        if (
                            settings.live_model_input_cost_per_mtok is None
                            or settings.live_model_output_cost_per_mtok is None
                        )
                        else 0.0
                    )
                )
                run.status = "ready"
                run.outcome = "insufficient_evidence"
                run.missing_evidence = [NO_EVIDENCE_MESSAGE]
                run.evidence_lost = False
                run.completed_at = now
                run.lease_until = None
                run.lease_renewed_at = None
                run.updated_at = now
                run.model_call_count = 0
                run.validation_attempts = 0
                run.usage = usage_dict(
                    provider=run.provider,
                    model_id=run.model_id,
                    latency_ms=0.0,
                    input_tokens=0,
                    output_tokens=0,
                    cost_estimate=zero_cost,
                    outcome="skipped_no_evidence",
                )
                return {"status": "ready"}
            for row in prov:
                if row.chunk_id in authorized_ids and row.state != "authorized":
                    row.state = "authorized"
            await session.flush()
        else:
            return {"status": "stale"}
        if run.provider == LIVE_PROVIDER and (
            settings.mode != "live"
            or not settings.live_model_configured
            or compute_live_config_hash(settings) != run.live_config_hash
        ):
            run.status = "failed"
            run.error_code = "model_config_changed"
            run.error_details = list(first_errors)
            run.outcome = None
            run.evidence_lost = False
            run.completed_at = now
            run.lease_until = None
            run.lease_renewed_at = None
            run.updated_at = now
            run.model_call_count = len(calls)
            run.validation_attempts = validation_attempts_from_calls(calls)
            run.usage = (
                build_usage_from_calls(
                    provider=run.provider,
                    model_id=run.model_id,
                    calls=calls,
                    settings=settings,
                    outcome="model_config_changed",
                )
                if calls
                else None
            )
            return {"status": "failed"}
        now = await _now(session)
        if run.deadline_at is None or run.deadline_at <= now:
            run.status = "failed"
            run.error_code = "run_timeout"
            run.error_details = list(first_errors)
            run.outcome = None
            run.evidence_lost = False
            run.completed_at = now
            run.lease_until = None
            run.lease_renewed_at = None
            run.updated_at = now
            run.model_call_count = len(calls)
            run.validation_attempts = validation_attempts_from_calls(calls)
            run.usage = (
                build_usage_from_calls(
                    provider=run.provider,
                    model_id=run.model_id,
                    calls=calls,
                    settings=settings,
                    outcome="run_timeout",
                )
                if calls
                else None
            )
            return {"status": "failed"}
        messages = build_messages(claimed.question, tuple(selected_passages), repair_errors)
        payload = build_request_payload(settings, claimed.model_id, messages)
        ceiling = settings.live_model_max_cost_usd if run.provider == LIVE_PROVIDER else None
        remaining_cost: float | None = None
        if ceiling is not None:
            if any(call.cost_estimate is None for call in calls):
                run.status = "failed"
                run.error_code = "model_cost_unknown"
                run.error_details = list(first_errors)
                run.outcome = None
                run.evidence_lost = False
                run.completed_at = now
                run.lease_until = None
                run.lease_renewed_at = None
                run.updated_at = now
                run.model_call_count = len(calls)
                run.validation_attempts = validation_attempts_from_calls(calls)
                run.usage = build_usage_from_calls(
                    provider=run.provider,
                    model_id=run.model_id,
                    calls=calls,
                    settings=settings,
                    outcome="model_cost_unknown",
                )
                return {"status": "failed"}
            remaining_cost = ceiling - sum(float(call.cost_estimate or 0.0) for call in calls)
            if remaining_cost < 0:
                remaining_cost = -1.0
        try:
            budget = measure_provider_request(
                settings, payload, remaining_cost, provider=run.provider
            )
        except BudgetError:
            run.status = "failed"
            run.error_code = "model_cost_limit_unverifiable"
            run.error_details = list(first_errors)
            run.outcome = None
            run.evidence_lost = False
            run.completed_at = now
            run.lease_until = None
            run.lease_renewed_at = None
            run.updated_at = now
            run.model_call_count = len(calls)
            run.validation_attempts = validation_attempts_from_calls(calls)
            run.usage = (
                build_usage_from_calls(
                    provider=run.provider,
                    model_id=run.model_id,
                    calls=calls,
                    settings=settings,
                    outcome="model_cost_limit_unverifiable",
                )
                if calls
                else None
            )
            return {"status": "failed"}
        fits = remaining_cost is None or remaining_cost >= 0
        if fits:
            fits = request_fits(budget, settings, remaining_cost, provider=run.provider)
        if not fits:
            run.status = "failed"
            run.error_code = "model_cost_limit_exceeded"
            run.error_details = list(first_errors)
            run.outcome = None
            run.evidence_lost = False
            run.completed_at = now
            run.lease_until = None
            run.lease_renewed_at = None
            run.updated_at = now
            run.model_call_count = len(calls)
            run.validation_attempts = validation_attempts_from_calls(calls)
            run.usage = (
                build_usage_from_calls(
                    provider=run.provider,
                    model_id=run.model_id,
                    calls=calls,
                    settings=settings,
                    outcome="model_cost_limit_exceeded",
                )
                if calls
                else None
            )
            return {"status": "failed"}
        kind = "initial" if call_index == 1 else "repair"
        session.add(
            QuestionRunCall(
                id=uuid4(),
                run_id=run.id,
                call_index=call_index,
                kind=kind,
                claim_epoch=claimed.claim_epoch,
                status="reserved",
                outcome=None,
                error_code=None,
                validation_errors=[],
                input_tokens=None,
                output_tokens=None,
                cost_estimate=None,
                reserved_cost_usd=budget.reserved_cost_usd,
                latency_ms=None,
                started_at=now,
                completed_at=None,
            )
        )
        run.updated_at = now
        return {
            "status": "reserved",
            "passages": selected_passages,
            "coverage": coverage,
            "retrieval_config": retrieval_config,
            "candidate_ids": candidate_ids,
        }


async def process_next_question_run(
    sessionmaker: Any,
    settings: Settings,
    *,
    answer_model_factory: AnswerModelFactory | None = None,
) -> str | None:
    started = time.perf_counter()
    await expire_due_question_runs(sessionmaker, settings)
    claimed = await claim_next_question_run(sessionmaker, settings)
    if claimed is None:
        return None
    outcome = await process_claimed_question_run(
        sessionmaker,
        settings,
        claimed,
        answer_model_factory=answer_model_factory,
    )
    run = None
    claim_count = 0
    citation_count = 0
    async with sessionmaker() as session:
        run = (
            await session.execute(select(QuestionRun).where(QuestionRun.id == claimed.run_id))
        ).scalar_one_or_none()
        if run is not None and run.status == "ready":
            claim_count = int(
                await session.scalar(
                    select(func.count()).select_from(RunClaim).where(RunClaim.run_id == run.id)
                )
                or 0
            )
            citation_count = int(
                await session.scalar(
                    select(func.count())
                    .select_from(RunCitation)
                    .where(RunCitation.run_id == run.id)
                )
                or 0
            )
    if run is not None:
        _log_event(
            "question_run_processed" if run.status == "ready" else "question_run_failed",
            run_id=str(run.id),
            workspace_id=str(run.workspace_id),
            status=run.status,
            outcome=run.outcome,
            error_code=run.error_code,
            model_call_count=run.model_call_count,
            claim_count=claim_count,
            citation_count=citation_count,
            duration_ms=round((time.perf_counter() - started) * 1000.0, 3),
        )
    return outcome
