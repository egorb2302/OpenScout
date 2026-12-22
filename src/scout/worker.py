import argparse
import asyncio
import contextlib
import json
import logging
import os
import signal
import sys
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import ARRAY, Text, bindparam, delete, func, select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from scout.chunking import ChunkDraft
from scout.config import Settings
from scout.db import build_engine, build_sessionmaker
from scout.embedding import EmbeddingError, EmbeddingModel
from scout.errors import ApiError
from scout.indexing import (
    IndexConfig,
    IndexConfigError,
    build_chunks,
    cleanup_unreferenced_embedding_cache,
    config_from_job_snapshot,
    default_index_config,
    embed_chunks_fenced,
    ensure_chunk_slice,
    index_config_from_generation,
    publish_generation_rows,
    validate_embedding_vector,
)
from scout.limits import MAX_PARSE_OUTPUT_BYTES
from scout.models import (
    Content,
    Embedding,
    EmbeddingCacheRef,
    IndexGeneration,
    IngestionJob,
    SourceVersion,
    StorageCleanup,
    VersionIndexState,
    Workspace,
)
from scout.parsing import (
    RETRYABLE_ERROR_CODES,
    ParsedDocument,
    ParsingError,
    parse_worker_output,
    parsed_from_checkpoint,
    parsed_to_checkpoint,
)
from scout.rag_worker import process_next_question_run as process_next_question_run_impl
from scout.storage import Storage, StorageError
from scout.workspaces_service import (
    _lock_source_in_workspace,
    _now,
    _require_personal_workspace,
    _upsert_content,
)

logger = logging.getLogger("scout.worker")

ParseRunner = Callable[[IngestionJob, Path], Awaitable[ParsedDocument]]
TMP_DELETE_ATTEMPTS = 2
TMP_DELETE_RETRY_DELAY_SECONDS = 0.1
ACTIVE_JOB_STAGES = ("parsing", "chunking", "embedding")
ACTIVE_GENERATION_STAGES = ("chunking", "embedding")


@dataclass(frozen=True, slots=True)
class ClaimedJob:
    job_id: UUID
    workspace_id: UUID
    owner_id: UUID
    source_id: UUID
    attempt: int
    claim_epoch: int
    max_attempts: int
    file_format: str
    original_key: str
    original_sha256: str
    original_size: int
    version_title: str | None
    version_metadata: dict[str, Any]
    base_version_id: UUID | None


@dataclass(frozen=True, slots=True)
class ClaimedGeneration:
    generation_id: UUID
    workspace_id: UUID
    owner_id: UUID
    source_id: UUID
    source_version_id: UUID
    attempt: int
    claim_epoch: int
    max_attempts: int


class _StaleFence(RuntimeError):
    pass


def _log_event(event: str, **fields: Any) -> None:
    record = {"event": event, **fields}
    logger.info(json.dumps(record, ensure_ascii=False, sort_keys=True))


def _child_env() -> dict[str, str]:
    env: dict[str, str] = {}
    for key, value in os.environ.items():
        if key.upper().startswith("SCOUT_"):
            continue
        if key.upper() in {"PYTHONPATH", "PYTHONIOENCODING", "SYSTEMROOT", "PATH"}:
            env[key] = value
    env["PYTHONIOENCODING"] = "utf-8"
    return env


async def _read_bounded(
    stream: asyncio.StreamReader | None,
    max_bytes: int,
) -> tuple[bytes, bool]:
    if stream is None:
        return (b"", False)
    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = await stream.read(65536)
        if not chunk:
            break
        total += len(chunk)
        if total > max_bytes:
            return (b"", True)
        chunks.append(chunk)
    return (b"".join(chunks), False)


async def _run_parse_child(
    path: Path,
    file_format: str,
    timeout_seconds: float,
    cancel_event: asyncio.Event,
) -> tuple[str, ParsedDocument | ParsingError | None]:
    try:
        process = await asyncio.create_subprocess_exec(
            sys.executable,
            "-m",
            "scout.parse_child",
            str(path),
            file_format,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
            env=_child_env(),
        )
    except OSError:
        return ("error", ParsingError("internal_error"))
    reader_task = asyncio.create_task(_read_bounded(process.stdout, MAX_PARSE_OUTPUT_BYTES))
    cancel_task = asyncio.create_task(cancel_event.wait())
    try:
        done, _ = await asyncio.wait(
            {reader_task, cancel_task},
            timeout=timeout_seconds,
            return_when=asyncio.FIRST_COMPLETED,
        )
        if cancel_task in done and cancel_task.result():
            process.kill()
            await process.wait()
            return ("cancelled", None)
        if reader_task not in done:
            process.kill()
            await process.wait()
            return ("error", ParsingError("parse_timeout"))
        payload_bytes, exceeded = reader_task.result()
        if exceeded:
            process.kill()
            await process.wait()
            return ("error", ParsingError("resource_limit"))
        returncode = await process.wait()
        if returncode != 0:
            return ("error", ParsingError("resource_limit"))
        try:
            payload = json.loads(payload_bytes.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return ("error", ParsingError("invalid_pdf"))
        try:
            return ("ok", parse_worker_output(payload))
        except ParsingError as exc:
            return ("error", exc)
    finally:
        cancel_task.cancel()
        if not reader_task.done():
            reader_task.cancel()
        await asyncio.gather(cancel_task, reader_task, return_exceptions=True)


async def _lock_job_lease(
    session: AsyncSession,
    job_id: UUID,
    attempt: int,
    claim_epoch: int | None = None,
    allowed_stages: tuple[str, ...] = ACTIVE_JOB_STAGES,
) -> IngestionJob | None:
    job = (
        await session.execute(
            select(IngestionJob)
            .where(IngestionJob.id == job_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if job is None:
        return None
    fresh = (
        await session.execute(
            text(
                "SELECT attempt, claim_epoch, stage, "
                "lease_until > clock_timestamp() AS lease_valid "
                "FROM ingestion_jobs WHERE id = :id"
            ),
            {"id": job_id},
        )
    ).one()
    if (
        int(fresh.attempt) != attempt
        or int(fresh.attempt) <= 0
        or str(fresh.stage) not in allowed_stages
        or not bool(fresh.lease_valid)
        or (claim_epoch is not None and int(fresh.claim_epoch) != claim_epoch)
    ):
        return None
    return job


async def _lock_generation_lease(
    session: AsyncSession,
    generation_id: UUID,
    attempt: int,
    claim_epoch: int,
    allowed_stages: tuple[str, ...] = ACTIVE_GENERATION_STAGES,
) -> IndexGeneration | None:
    generation = (
        await session.execute(
            select(IndexGeneration)
            .where(IndexGeneration.id == generation_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if generation is None:
        return None
    fresh = (
        await session.execute(
            text(
                "SELECT attempt, claim_epoch, stage, "
                "lease_until > clock_timestamp() AS lease_valid "
                "FROM index_generations WHERE id = :id"
            ),
            {"id": generation_id},
        )
    ).one()
    if (
        int(fresh.attempt) != attempt
        or int(fresh.attempt) <= 0
        or int(fresh.claim_epoch) != claim_epoch
        or str(fresh.stage) not in allowed_stages
        or not bool(fresh.lease_valid)
    ):
        return None
    return generation


async def _cleanup_cache_after_refs(
    session: AsyncSession,
    cache_ids: list[UUID],
) -> None:
    await cleanup_unreferenced_embedding_cache(session, cache_ids)


async def _remove_job_refs_and_cache(session: AsyncSession, job_id: UUID) -> None:
    cache_ids = list(
        (
            await session.execute(
                select(EmbeddingCacheRef.cache_id).where(EmbeddingCacheRef.job_id == job_id)
            )
        )
        .scalars()
        .all()
    )
    await session.execute(delete(EmbeddingCacheRef).where(EmbeddingCacheRef.job_id == job_id))
    await _cleanup_cache_after_refs(session, cache_ids)


async def _remove_generation_refs_and_cache(
    session: AsyncSession,
    generation_id: UUID,
) -> None:
    cache_ids = list(
        (
            await session.execute(
                select(EmbeddingCacheRef.cache_id).where(
                    EmbeddingCacheRef.generation_id == generation_id
                )
            )
        )
        .scalars()
        .all()
    )
    await session.execute(
        delete(EmbeddingCacheRef).where(EmbeddingCacheRef.generation_id == generation_id)
    )
    await _cleanup_cache_after_refs(session, cache_ids)


async def _clear_job_refs_only(session: AsyncSession, job_id: UUID) -> None:
    await session.execute(delete(EmbeddingCacheRef).where(EmbeddingCacheRef.job_id == job_id))


async def _clear_generation_refs_only(
    session: AsyncSession,
    generation_id: UUID,
) -> None:
    await session.execute(
        delete(EmbeddingCacheRef).where(EmbeddingCacheRef.generation_id == generation_id)
    )


async def _set_job_stage(
    sessionmaker: async_sessionmaker[AsyncSession],
    claimed: ClaimedJob,
    from_stage: str,
    to_stage: str,
) -> bool:
    async with sessionmaker() as session, session.begin():
        job = await _lock_job_lease(
            session,
            claimed.job_id,
            claimed.attempt,
            claimed.claim_epoch,
            allowed_stages=(from_stage,),
        )
        if job is None:
            return False
        result = await session.execute(
            text(
                """
                UPDATE ingestion_jobs
                SET stage = :to_stage,
                    updated_at = clock_timestamp()
                WHERE id = :id
                  AND attempt = :attempt
                  AND claim_epoch = :epoch
                  AND stage = :from_stage
                  AND lease_until > clock_timestamp()
                RETURNING id
                """
            ),
            {
                "to_stage": to_stage,
                "id": claimed.job_id,
                "attempt": claimed.attempt,
                "epoch": claimed.claim_epoch,
                "from_stage": from_stage,
            },
        )
        return result.scalar_one_or_none() is not None


async def _set_generation_stage(
    sessionmaker: async_sessionmaker[AsyncSession],
    claimed: ClaimedGeneration,
    from_stage: str,
    to_stage: str,
) -> bool:
    async with sessionmaker() as session, session.begin():
        generation = await _lock_generation_lease(
            session,
            claimed.generation_id,
            claimed.attempt,
            claimed.claim_epoch,
            allowed_stages=(from_stage,),
        )
        if generation is None:
            return False
        result = await session.execute(
            text(
                """
                UPDATE index_generations
                SET stage = :to_stage,
                    updated_at = clock_timestamp()
                WHERE id = :id
                  AND attempt = :attempt
                  AND claim_epoch = :epoch
                  AND stage = :from_stage
                  AND lease_until > clock_timestamp()
                RETURNING id
                """
            ),
            {
                "to_stage": to_stage,
                "id": claimed.generation_id,
                "attempt": claimed.attempt,
                "epoch": claimed.claim_epoch,
                "from_stage": from_stage,
            },
        )
        return result.scalar_one_or_none() is not None


async def _enqueue_cleanup(
    session: AsyncSession,
    object_key: str,
    reason: str,
    workspace_id: UUID | None,
    owner_id: UUID | None,
    now: datetime,
) -> None:
    await session.execute(
        pg_insert(StorageCleanup)
        .values(
            object_key=object_key,
            reason=reason,
            workspace_id=workspace_id,
            owner_id=owner_id,
            attempt_count=0,
            next_attempt_at=now,
            last_attempt_at=None,
            last_error_type=None,
            created_at=now,
        )
        .on_conflict_do_nothing(index_elements=["object_key"])
    )


async def _guarded_fail(
    session: AsyncSession,
    job: IngestionJob,
    attempt: int,
    claim_epoch: int,
    code: str,
    *,
    terminal: bool,
    page_count: int | None,
    require_lease: bool = True,
) -> bool:
    lease_clause = "AND lease_until > clock_timestamp()" if require_lease else ""
    if terminal:
        result = await session.execute(
            text(
                f"""
                UPDATE ingestion_jobs
                SET stage = 'failed',
                    error_code = :code,
                    page_count = COALESCE(:page_count, page_count),
                    lease_until = NULL,
                    lease_renewed_at = NULL,
                    completed_at = clock_timestamp(),
                    updated_at = clock_timestamp(),
                    checkpoint = '{{}}'::jsonb,
                    version_title = NULL,
                    version_metadata = '{{}}'::jsonb,
                    original_sha256 = NULL,
                    original_size = NULL,
                    original_key = NULL
                WHERE id = :id
                  AND attempt = :attempt
                  AND claim_epoch = :claim_epoch
                  AND attempt > 0
                  AND stage IN ('parsing','chunking','embedding')
                  {lease_clause}
                RETURNING id
                """
            ),
            {
                "id": job.id,
                "attempt": attempt,
                "claim_epoch": claim_epoch,
                "code": code,
                "page_count": page_count,
            },
        )
        if result.scalar_one_or_none() is None:
            return False
        if job.original_key is not None:
            await _enqueue_cleanup(
                session,
                job.original_key,
                "job_terminal",
                job.workspace_id,
                job.owner_id,
                _now(),
            )
        await _remove_job_refs_and_cache(session, job.id)
        return True
    result = await session.execute(
        text(
            f"""
            UPDATE ingestion_jobs
            SET stage = 'failed',
                error_code = :code,
                page_count = COALESCE(:page_count, page_count),
                lease_until = NULL,
                lease_renewed_at = NULL,
                completed_at = clock_timestamp(),
                updated_at = clock_timestamp()
            WHERE id = :id
              AND attempt = :attempt
              AND claim_epoch = :claim_epoch
              AND attempt > 0
              AND stage IN ('parsing','chunking','embedding')
              {lease_clause}
            RETURNING id
            """
        ),
        {
            "id": job.id,
            "attempt": attempt,
            "claim_epoch": claim_epoch,
            "code": code,
            "page_count": page_count,
        },
    )
    return result.scalar_one_or_none() is not None


async def _guarded_cancel_deleted(
    session: AsyncSession,
    job: IngestionJob,
    attempt: int,
    claim_epoch: int,
) -> bool:
    original_key = job.original_key
    result = await session.execute(
        text(
            """
            UPDATE ingestion_jobs
            SET stage = 'cancelled',
                error_code = 'source_deleted',
                lease_until = NULL,
                lease_renewed_at = NULL,
                completed_at = clock_timestamp(),
                updated_at = clock_timestamp(),
                checkpoint = '{}'::jsonb,
                base_version_id = NULL,
                result_version_id = NULL,
                version_title = NULL,
                version_metadata = '{}'::jsonb,
                original_sha256 = NULL,
                original_size = NULL,
                original_key = NULL
            WHERE id = :id
              AND attempt = :attempt
              AND claim_epoch = :claim_epoch
              AND attempt > 0
              AND stage IN ('parsing','chunking','embedding')
              AND lease_until > clock_timestamp()
            RETURNING id
            """
        ),
        {"id": job.id, "attempt": attempt, "claim_epoch": claim_epoch},
    )
    if result.scalar_one_or_none() is None:
        return False
    if original_key is not None:
        await _enqueue_cleanup(
            session,
            original_key,
            "source_deleted",
            job.workspace_id,
            job.owner_id,
            _now(),
        )
    await _remove_job_refs_and_cache(session, job.id)
    return True


async def _guarded_generation_fail(
    session: AsyncSession,
    generation: IndexGeneration,
    attempt: int,
    claim_epoch: int,
    code: str,
    *,
    terminal: bool,
    require_lease: bool = True,
) -> bool:
    lease_clause = "AND lease_until > clock_timestamp()" if require_lease else ""
    result = await session.execute(
        text(
            f"""
            UPDATE index_generations
            SET stage = 'failed',
                error_code = :code,
                lease_until = NULL,
                lease_renewed_at = NULL,
                completed_at = clock_timestamp(),
                updated_at = clock_timestamp()
            WHERE id = :id
              AND attempt = :attempt
              AND claim_epoch = :claim_epoch
              AND attempt > 0
              AND stage IN ('chunking','embedding')
              {lease_clause}
            RETURNING id
            """
        ),
        {
            "id": generation.id,
            "attempt": attempt,
            "claim_epoch": claim_epoch,
            "code": code,
        },
    )
    if result.scalar_one_or_none() is None:
        return False
    if terminal:
        await _remove_generation_refs_and_cache(session, generation.id)
    return True


async def reap_exhausted_jobs(
    sessionmaker: async_sessionmaker[AsyncSession],
    now: datetime | None = None,
) -> int:
    reaped = 0
    async with sessionmaker() as session, session.begin():
        rows = (
            (
                await session.execute(
                    select(IngestionJob)
                    .where(
                        IngestionJob.stage.in_(ACTIVE_JOB_STAGES),
                        IngestionJob.lease_until < func.clock_timestamp(),
                        IngestionJob.attempt >= IngestionJob.max_attempts,
                    )
                    .order_by(IngestionJob.lease_until.asc(), IngestionJob.id.asc())
                    .limit(20)
                    .with_for_update(skip_locked=True)
                )
            )
            .scalars()
            .all()
        )
        for job in rows:
            if await _guarded_fail(
                session,
                job,
                job.attempt,
                int(job.claim_epoch),
                "attempts_exhausted",
                terminal=True,
                page_count=job.page_count,
                require_lease=False,
            ):
                reaped += 1
    return reaped


async def reap_exhausted_generations(
    sessionmaker: async_sessionmaker[AsyncSession],
) -> int:
    reaped = 0
    async with sessionmaker() as session, session.begin():
        rows = (
            (
                await session.execute(
                    select(IndexGeneration)
                    .where(
                        IndexGeneration.stage.in_(ACTIVE_GENERATION_STAGES),
                        IndexGeneration.lease_until < func.clock_timestamp(),
                        IndexGeneration.attempt >= IndexGeneration.max_attempts,
                    )
                    .order_by(IndexGeneration.lease_until.asc(), IndexGeneration.id.asc())
                    .limit(20)
                    .with_for_update(skip_locked=True)
                )
            )
            .scalars()
            .all()
        )
        for generation in rows:
            if await _guarded_generation_fail(
                session,
                generation,
                generation.attempt,
                int(generation.claim_epoch),
                "attempts_exhausted",
                terminal=True,
                require_lease=False,
            ):
                reaped += 1
    return reaped


async def claim_next_job(
    sessionmaker: async_sessionmaker[AsyncSession],
    lease_seconds: int,
    settings: Settings | None = None,
) -> ClaimedJob | None:
    async with sessionmaker() as session, session.begin():
        row = (
            await session.execute(
                text(
                    """
                        UPDATE ingestion_jobs
                        SET stage = 'parsing',
                            attempt = attempt + 1,
                            claim_epoch = claim_epoch + 1,
                            lease_until = clock_timestamp() + make_interval(secs => :lease),
                            lease_renewed_at = clock_timestamp(),
                            updated_at = clock_timestamp(),
                            error_code = NULL,
                            completed_at = NULL
                        WHERE id = (
                            SELECT id
                            FROM ingestion_jobs
                            WHERE (stage = 'queued'
                                   OR (stage IN ('parsing','chunking','embedding')
                                       AND lease_until < clock_timestamp()))
                              AND attempt < max_attempts
                            ORDER BY created_at, id
                            FOR UPDATE SKIP LOCKED
                            LIMIT 1
                        )
                        RETURNING id
                        """
                ),
                {"lease": float(lease_seconds)},
            )
        ).first()
        if row is None:
            return None
        job = (
            await session.execute(
                select(IngestionJob)
                .where(IngestionJob.id == row[0])
                .execution_options(populate_existing=True)
            )
        ).scalar_one()
        if not job.index_config:
            resolved_settings = settings if settings is not None else Settings(_env_file=None)
            from scout.indexing import config_snapshot_for_job

            job.index_config = config_snapshot_for_job(default_index_config(resolved_settings))
            await session.flush()
        if job.original_key is None or job.original_sha256 is None or job.original_size is None:
            await _guarded_fail(
                session,
                job,
                job.attempt,
                int(job.claim_epoch),
                "original_missing",
                terminal=True,
                page_count=job.page_count,
            )
            return None
        claimed = ClaimedJob(
            job_id=job.id,
            workspace_id=job.workspace_id,
            owner_id=job.owner_id,
            source_id=job.source_id,
            attempt=job.attempt,
            claim_epoch=int(job.claim_epoch),
            max_attempts=job.max_attempts,
            file_format=job.file_format,
            original_key=job.original_key,
            original_sha256=job.original_sha256,
            original_size=job.original_size,
            version_title=job.version_title,
            version_metadata=dict(job.version_metadata),
            base_version_id=job.base_version_id,
        )
    return claimed


async def claim_next_generation(
    sessionmaker: async_sessionmaker[AsyncSession],
    lease_seconds: int,
) -> ClaimedGeneration | None:
    async with sessionmaker() as session, session.begin():
        row = (
            await session.execute(
                text(
                    """
                        UPDATE index_generations
                        SET stage = 'chunking',
                            attempt = attempt + 1,
                            claim_epoch = claim_epoch + 1,
                            lease_until = clock_timestamp() + make_interval(secs => :lease),
                            lease_renewed_at = clock_timestamp(),
                            updated_at = clock_timestamp(),
                            error_code = NULL,
                            completed_at = NULL
                        WHERE id = (
                            SELECT id
                            FROM index_generations
                            WHERE (stage = 'queued'
                                   OR (stage IN ('chunking','embedding')
                                       AND lease_until < clock_timestamp()))
                              AND attempt < max_attempts
                            ORDER BY created_at, id
                            FOR UPDATE SKIP LOCKED
                            LIMIT 1
                        )
                        RETURNING id
                        """
                ),
                {"lease": float(lease_seconds)},
            )
        ).first()
        if row is None:
            return None
        generation = (
            await session.execute(
                select(IndexGeneration)
                .where(IndexGeneration.id == row[0])
                .execution_options(populate_existing=True)
            )
        ).scalar_one()
        return ClaimedGeneration(
            generation_id=generation.id,
            workspace_id=generation.workspace_id,
            owner_id=generation.owner_id,
            source_id=generation.source_id,
            source_version_id=generation.source_version_id,
            attempt=generation.attempt,
            claim_epoch=int(generation.claim_epoch),
            max_attempts=generation.max_attempts,
        )


async def _heartbeat_loop(
    sessionmaker: async_sessionmaker[AsyncSession],
    job_id: UUID,
    attempt: int,
    claim_epoch: int,
    lease_seconds: int,
    stop_event: asyncio.Event,
    lost_event: asyncio.Event,
) -> None:
    interval = max(0.25, lease_seconds / 3)
    while not stop_event.is_set():
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=interval)
            return
        except TimeoutError:
            pass
        try:
            async with sessionmaker() as session, session.begin():
                job = (
                    await session.execute(
                        select(IngestionJob)
                        .where(IngestionJob.id == job_id)
                        .with_for_update()
                        .execution_options(populate_existing=True)
                    )
                ).scalar_one_or_none()
                if job is None:
                    lost_event.set()
                    return
                valid = await _lock_job_lease(session, job_id, attempt, claim_epoch)
                if valid is None:
                    lost_event.set()
                    return
                result = await session.execute(
                    text(
                        """
                            UPDATE ingestion_jobs
                            SET lease_until = clock_timestamp() + make_interval(secs => :lease),
                                lease_renewed_at = clock_timestamp(),
                                updated_at = clock_timestamp()
                            WHERE id = :id
                              AND attempt = :attempt
                              AND claim_epoch = :epoch
                              AND stage IN ('parsing','chunking','embedding')
                              AND lease_until > clock_timestamp()
                            RETURNING id
                            """
                    ),
                    {
                        "id": job_id,
                        "attempt": attempt,
                        "epoch": claim_epoch,
                        "lease": float(lease_seconds),
                    },
                )
                if result.scalar_one_or_none() is None:
                    lost_event.set()
                    return
        except Exception:
            lost_event.set()
            return


async def _heartbeat_generation_loop(
    sessionmaker: async_sessionmaker[AsyncSession],
    generation_id: UUID,
    attempt: int,
    claim_epoch: int,
    lease_seconds: int,
    stop_event: asyncio.Event,
    lost_event: asyncio.Event,
) -> None:
    interval = max(0.25, lease_seconds / 3)
    while not stop_event.is_set():
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=interval)
            return
        except TimeoutError:
            pass
        try:
            async with sessionmaker() as session, session.begin():
                generation = (
                    await session.execute(
                        select(IndexGeneration)
                        .where(IndexGeneration.id == generation_id)
                        .with_for_update()
                        .execution_options(populate_existing=True)
                    )
                ).scalar_one_or_none()
                if generation is None:
                    lost_event.set()
                    return
                valid = await _lock_generation_lease(session, generation_id, attempt, claim_epoch)
                if valid is None:
                    lost_event.set()
                    return
                result = await session.execute(
                    text(
                        """
                            UPDATE index_generations
                            SET lease_until = clock_timestamp() + make_interval(secs => :lease),
                                lease_renewed_at = clock_timestamp(),
                                updated_at = clock_timestamp()
                            WHERE id = :id
                              AND attempt = :attempt
                              AND claim_epoch = :epoch
                              AND stage IN ('chunking','embedding')
                              AND lease_until > clock_timestamp()
                            RETURNING id
                            """
                    ),
                    {
                        "id": generation_id,
                        "attempt": attempt,
                        "epoch": claim_epoch,
                        "lease": float(lease_seconds),
                    },
                )
                if result.scalar_one_or_none() is None:
                    lost_event.set()
                    return
        except Exception:
            lost_event.set()
            return


async def _save_checkpoint(
    sessionmaker: async_sessionmaker[AsyncSession],
    job_id: UUID,
    attempt: int,
    parsed: ParsedDocument,
    original_sha256: str,
    claim_epoch: int | None = None,
) -> bool:
    checkpoint = parsed_to_checkpoint(parsed, original_sha256)
    async with sessionmaker() as session, session.begin():
        job = await _lock_job_lease(
            session,
            job_id,
            attempt,
            claim_epoch,
            allowed_stages=("parsing",),
        )
        if job is None:
            return False
        epoch_clause = "AND claim_epoch = :claim_epoch" if claim_epoch is not None else ""
        result = await session.execute(
            text(
                f"""
                    UPDATE ingestion_jobs
                    SET checkpoint = CAST(:checkpoint AS jsonb),
                        page_count = :page_count,
                        updated_at = clock_timestamp()
                    WHERE id = :id
                      AND attempt = :attempt
                      {epoch_clause}
                      AND attempt > 0
                      AND stage = 'parsing'
                      AND lease_until > clock_timestamp()
                    RETURNING id
                    """
            ),
            {
                "id": job_id,
                "attempt": attempt,
                "claim_epoch": claim_epoch if claim_epoch is not None else 0,
                "checkpoint": json.dumps(checkpoint, ensure_ascii=False),
                "page_count": parsed.page_count,
            },
        )
        return result.scalar_one_or_none() is not None


async def _fail_claimed_job(
    sessionmaker: async_sessionmaker[AsyncSession],
    claimed: ClaimedJob,
    code: str,
    page_count: int | None = None,
) -> str:
    async with sessionmaker() as session, session.begin():
        job = await _lock_job_lease(
            session,
            claimed.job_id,
            claimed.attempt,
            claimed.claim_epoch,
        )
        if job is None:
            return "stale"
        terminal = code not in RETRYABLE_ERROR_CODES or job.attempt >= job.max_attempts
        saved = await _guarded_fail(
            session,
            job,
            claimed.attempt,
            claimed.claim_epoch,
            code,
            terminal=terminal,
            page_count=page_count if page_count is not None else job.page_count,
        )
        if not saved:
            return "stale"
        return "failed"


async def _fail_claimed_generation(
    sessionmaker: async_sessionmaker[AsyncSession],
    claimed: ClaimedGeneration,
    code: str,
) -> str:
    async with sessionmaker() as session, session.begin():
        generation = await _lock_generation_lease(
            session,
            claimed.generation_id,
            claimed.attempt,
            claimed.claim_epoch,
        )
        if generation is None:
            return "stale"
        terminal = (
            code not in RETRYABLE_ERROR_CODES or generation.attempt >= generation.max_attempts
        )
        saved = await _guarded_generation_fail(
            session,
            generation,
            claimed.attempt,
            claimed.claim_epoch,
            code,
            terminal=terminal,
        )
        if not saved:
            return "stale"
        return "failed"


async def _publish_parsed(
    sessionmaker: async_sessionmaker[AsyncSession],
    storage: Storage,
    claimed: ClaimedJob,
    parsed: ParsedDocument,
    chunks: list[ChunkDraft],
    config: IndexConfig,
    vectors: dict[str, list[float]],
) -> str:
    async with sessionmaker() as session:
        transaction = await session.begin()
        stale = False
        try:
            workspace = await _require_personal_workspace(
                session,
                claimed.workspace_id,
                claimed.owner_id,
                for_update=True,
            )
            source = await _lock_source_in_workspace(
                session,
                workspace,
                claimed.source_id,
                claimed.owner_id,
            )
            job = await _lock_job_lease(
                session,
                claimed.job_id,
                claimed.attempt,
                claimed.claim_epoch,
                allowed_stages=("embedding",),
            )
            if job is None:
                await transaction.rollback()
                return "stale"
            if source.deleted_at is not None:
                cancelled = await _guarded_cancel_deleted(
                    session, job, claimed.attempt, claimed.claim_epoch
                )
                if not cancelled:
                    stale = True
                else:
                    await transaction.commit()
                    return "cancelled"
            elif source.archived_at is not None:
                terminal = job.attempt >= job.max_attempts
                saved = await _guarded_fail(
                    session,
                    job,
                    claimed.attempt,
                    claimed.claim_epoch,
                    "source_archived",
                    terminal=terminal,
                    page_count=job.page_count,
                )
                if not saved:
                    stale = True
                else:
                    await transaction.commit()
                    return "failed"
            elif source.current_version_id != job.base_version_id:
                saved = await _guarded_fail(
                    session,
                    job,
                    claimed.attempt,
                    claimed.claim_epoch,
                    "version_conflict",
                    terminal=True,
                    page_count=job.page_count,
                )
                if not saved:
                    stale = True
                else:
                    await transaction.commit()
                    return "failed"
            elif (
                job.original_key is None or job.original_sha256 is None or job.original_size is None
            ):
                saved = await _guarded_fail(
                    session,
                    job,
                    claimed.attempt,
                    claimed.claim_epoch,
                    "original_missing",
                    terminal=True,
                    page_count=job.page_count,
                )
                if not saved:
                    stale = True
                else:
                    await transaction.commit()
                    return "failed"
            else:
                try:
                    original_state = await asyncio.to_thread(
                        storage.original_matches,
                        job.original_key,
                        job.original_sha256,
                        job.original_size,
                    )
                except (OSError, StorageError):
                    saved = await _guarded_fail(
                        session,
                        job,
                        claimed.attempt,
                        claimed.claim_epoch,
                        "internal_error",
                        terminal=job.attempt >= job.max_attempts,
                        page_count=job.page_count,
                    )
                    if not saved:
                        stale = True
                    else:
                        await transaction.commit()
                        return "failed"
                else:
                    if original_state != "ok":
                        code = (
                            "original_missing"
                            if original_state == "missing"
                            else "original_corrupt"
                        )
                        saved = await _guarded_fail(
                            session,
                            job,
                            claimed.attempt,
                            claimed.claim_epoch,
                            code,
                            terminal=True,
                            page_count=job.page_count,
                        )
                        if not saved:
                            stale = True
                        else:
                            await transaction.commit()
                            return "failed"
                    else:
                        now = _now()
                        await _upsert_content(
                            session,
                            workspace.id,
                            parsed.normalized_text,
                            parsed.content_hash,
                            now,
                        )
                        max_revision = int(
                            (
                                await session.execute(
                                    select(
                                        func.coalesce(func.max(SourceVersion.revision), 0)
                                    ).where(
                                        SourceVersion.workspace_id == workspace.id,
                                        SourceVersion.source_id == source.id,
                                    )
                                )
                            ).scalar_one()
                        )
                        version = SourceVersion(
                            id=uuid4(),
                            workspace_id=workspace.id,
                            source_id=source.id,
                            content_hash=parsed.content_hash,
                            revision=max_revision + 1,
                            title=job.version_title or source.title or "Untitled",
                            parser_rev=parsed.parser_rev,
                            doc_metadata=dict(job.version_metadata),
                            corpus_revision=None,
                            synthetic=False,
                            origin="user",
                            page_map=parsed.page_map,
                            page_count=parsed.page_count,
                            original_key=job.original_key,
                            created_at=now,
                        )
                        session.add(version)
                        await session.flush()
                        await publish_generation_rows(
                            session,
                            workspace_id=workspace.id,
                            owner_id=claimed.owner_id,
                            source_id=source.id,
                            source_version_id=version.id,
                            text=parsed.normalized_text,
                            page_map=parsed.page_map,
                            parser_rev=parsed.parser_rev,
                            chunks=chunks,
                            config=config,
                            vectors=vectors,
                            model_input_count=int(job.embedding_input_count),
                            now=now,
                            max_attempts=job.max_attempts,
                            persist_sync_cache=False,
                            activate=True,
                        )
                        source.current_version_id = version.id
                        source.updated_at = now
                        await session.flush()
                        await _clear_job_refs_only(session, job.id)
                        final_update = await session.execute(
                            text(
                                """
                                UPDATE ingestion_jobs
                                SET stage = 'ready',
                                    error_code = NULL,
                                    page_count = :page_count,
                                    result_version_id = :result_version_id,
                                    lease_until = NULL,
                                    lease_renewed_at = NULL,
                                    checkpoint = '{}'::jsonb,
                                    completed_at = clock_timestamp(),
                                    updated_at = clock_timestamp()
                                WHERE id = :id
                                  AND attempt = :attempt
                                  AND claim_epoch = :claim_epoch
                                  AND attempt > 0
                                  AND stage = 'embedding'
                                  AND lease_until > clock_timestamp()
                                RETURNING id
                                """
                            ),
                            {
                                "id": job.id,
                                "attempt": claimed.attempt,
                                "claim_epoch": claimed.claim_epoch,
                                "page_count": parsed.page_count,
                                "result_version_id": version.id,
                            },
                        )
                        if final_update.scalar_one_or_none() is None:
                            stale = True
                        else:
                            await transaction.commit()
                            return "ready"
            if stale:
                await transaction.rollback()
                return "stale"
            await transaction.rollback()
            return "stale"
        except ApiError:
            await transaction.rollback()
            return "stale"
        except Exception:
            with contextlib.suppress(Exception):
                await transaction.rollback()
            try:
                return await _fail_claimed_job(sessionmaker, claimed, "internal_error")
            except Exception:
                return "stale"


async def process_claimed_job(
    sessionmaker: async_sessionmaker[AsyncSession],
    storage: Storage,
    settings: Settings,
    claimed: ClaimedJob,
    parse_runner: ParseRunner | None = None,
    keep_lease_seconds: int | None = None,
    embedding_model: EmbeddingModel | None = None,
) -> str:
    started = time.perf_counter()
    async with sessionmaker() as session:
        job = await session.get(IngestionJob, claimed.job_id)
        if (
            job is None
            or job.attempt != claimed.attempt
            or int(job.claim_epoch) != claimed.claim_epoch
            or job.stage not in ACTIVE_JOB_STAGES
        ):
            return "stale"
        checkpoint = job.checkpoint
        file_format = job.file_format
        original_key = job.original_key
        original_sha256 = job.original_sha256
        original_size = job.original_size
        index_config_snapshot = dict(job.index_config)
    if original_key is None or original_sha256 is None or original_size is None:
        outcome = await _fail_claimed_job(sessionmaker, claimed, "original_missing")
        _log_event(
            "worker_job",
            job_id=str(claimed.job_id),
            attempt=claimed.attempt,
            stage=outcome,
            duration_ms=round((time.perf_counter() - started) * 1000, 3),
        )
        return outcome
    try:
        state = await asyncio.to_thread(
            storage.original_matches,
            original_key,
            original_sha256,
            original_size,
        )
    except (OSError, StorageError):
        outcome = await _fail_claimed_job(sessionmaker, claimed, "internal_error")
        _log_event(
            "worker_job",
            job_id=str(claimed.job_id),
            attempt=claimed.attempt,
            stage=outcome,
            error_code="internal_error",
            duration_ms=round((time.perf_counter() - started) * 1000, 3),
        )
        return outcome
    if state != "ok":
        code = "original_missing" if state == "missing" else "original_corrupt"
        outcome = await _fail_claimed_job(sessionmaker, claimed, code)
        _log_event(
            "worker_job",
            job_id=str(claimed.job_id),
            attempt=claimed.attempt,
            stage=outcome,
            error_code=code,
            duration_ms=round((time.perf_counter() - started) * 1000, 3),
        )
        return outcome
    try:
        config = config_from_job_snapshot(index_config_snapshot, settings)
    except IndexConfigError:
        outcome = await _fail_claimed_job(sessionmaker, claimed, "internal_error")
        _log_event(
            "worker_job",
            job_id=str(claimed.job_id),
            attempt=claimed.attempt,
            stage=outcome,
            error_code="internal_error",
            duration_ms=round((time.perf_counter() - started) * 1000, 3),
        )
        return outcome
    stop_event = asyncio.Event()
    lost_event = asyncio.Event()
    lease_seconds = (
        keep_lease_seconds if keep_lease_seconds is not None else settings.job_lease_seconds
    )
    heartbeat_task: asyncio.Task[None] | None = asyncio.create_task(
        _heartbeat_loop(
            sessionmaker,
            claimed.job_id,
            claimed.attempt,
            claimed.claim_epoch,
            lease_seconds,
            stop_event,
            lost_event,
        )
    )
    try:
        parsed = parsed_from_checkpoint(checkpoint, file_format, original_sha256)
        if parsed is None:
            if parse_runner is not None:
                try:
                    parsed = await parse_runner(job, storage.path_for(original_key))
                except ParsingError as exc:
                    if lost_event.is_set():
                        return "stale"
                    outcome = await _fail_claimed_job(
                        sessionmaker,
                        claimed,
                        exc.code,
                        exc.page_count,
                    )
                    _log_event(
                        "worker_job",
                        job_id=str(claimed.job_id),
                        attempt=claimed.attempt,
                        stage=outcome,
                        error_code=exc.code,
                        duration_ms=round((time.perf_counter() - started) * 1000, 3),
                    )
                    return outcome
                except Exception:
                    if lost_event.is_set():
                        return "stale"
                    outcome = await _fail_claimed_job(sessionmaker, claimed, "internal_error")
                    return outcome
            else:
                kind, result = await _run_parse_child(
                    storage.path_for(original_key),
                    file_format,
                    settings.parse_timeout_seconds,
                    lost_event,
                )
                if kind == "cancelled" or lost_event.is_set():
                    return "stale"
                if kind == "error":
                    assert isinstance(result, ParsingError)
                    outcome = await _fail_claimed_job(
                        sessionmaker,
                        claimed,
                        result.code,
                        result.page_count,
                    )
                    _log_event(
                        "worker_job",
                        job_id=str(claimed.job_id),
                        attempt=claimed.attempt,
                        stage=outcome,
                        error_code=result.code,
                        duration_ms=round((time.perf_counter() - started) * 1000, 3),
                    )
                    return outcome
                assert isinstance(result, ParsedDocument)
                parsed = result
            if lost_event.is_set():
                return "stale"
            saved = await _save_checkpoint(
                sessionmaker,
                claimed.job_id,
                claimed.attempt,
                parsed,
                original_sha256,
                claimed.claim_epoch,
            )
            if not saved:
                return "stale"
        if lost_event.is_set():
            return "stale"
        if not await _set_job_stage(sessionmaker, claimed, "parsing", "chunking"):
            return "stale"
        try:
            chunks = build_chunks(
                parsed.normalized_text, parsed.page_map, parsed.parser_rev, config
            )
        except IndexConfigError as exc:
            code = exc.message if exc.message == "index_limit_exceeded" else "internal_error"
            outcome = await _fail_claimed_job(sessionmaker, claimed, code)
            _log_event(
                "worker_job",
                job_id=str(claimed.job_id),
                attempt=claimed.attempt,
                stage=outcome,
                error_code=code,
                duration_ms=round((time.perf_counter() - started) * 1000, 3),
            )
            return outcome
        if lost_event.is_set():
            return "stale"
        if not await _set_job_stage(sessionmaker, claimed, "chunking", "embedding"):
            return "stale"
        try:
            fenced, vectors, computed = await embed_chunks_fenced(
                sessionmaker,
                workspace_id=claimed.workspace_id,
                config=config,
                chunks=chunks,
                model=embedding_model or config.model,
                owner_kind="job",
                owner_id=claimed.job_id,
                claim_epoch=claimed.claim_epoch,
                created_at=_now(),
                batch_size=settings.embedding_cache_batch_size,
            )
        except EmbeddingError:
            outcome = await _fail_claimed_job(sessionmaker, claimed, "internal_error")
            _log_event(
                "worker_job",
                job_id=str(claimed.job_id),
                attempt=claimed.attempt,
                stage=outcome,
                error_code="internal_error",
                duration_ms=round((time.perf_counter() - started) * 1000, 3),
            )
            return outcome
        if not fenced or lost_event.is_set():
            return "stale"
        _log_event(
            "embedding_model_call",
            owner_kind="job",
            job_id=str(claimed.job_id),
            count=computed,
            model_id=config.embedding_model,
            dimension=config.dimension,
        )
        stop_event.set()
        if heartbeat_task is not None:
            await heartbeat_task
        heartbeat_task = None
        outcome = await _publish_parsed(
            sessionmaker,
            storage,
            claimed,
            parsed,
            chunks,
            config,
            vectors,
        )
        _log_event(
            "worker_job",
            job_id=str(claimed.job_id),
            attempt=claimed.attempt,
            stage=outcome,
            duration_ms=round((time.perf_counter() - started) * 1000, 3),
        )
        return outcome
    finally:
        stop_event.set()
        if heartbeat_task is not None:
            await heartbeat_task


async def process_claimed_generation(
    sessionmaker: async_sessionmaker[AsyncSession],
    settings: Settings,
    claimed: ClaimedGeneration,
    embedding_model: EmbeddingModel | None = None,
) -> str:
    started = time.perf_counter()
    async with sessionmaker() as session:
        generation = await session.get(IndexGeneration, claimed.generation_id)
        if (
            generation is None
            or generation.attempt != claimed.attempt
            or int(generation.claim_epoch) != claimed.claim_epoch
            or generation.stage not in ACTIVE_GENERATION_STAGES
        ):
            return "stale"
        config = index_config_from_generation(generation)
        version = await session.get(SourceVersion, claimed.source_version_id)
        if version is None:
            return "stale"
        content_row = (
            await session.execute(
                select(Content).where(
                    Content.workspace_id == claimed.workspace_id,
                    Content.content_hash == version.content_hash,
                )
            )
        ).scalar_one_or_none()
        if content_row is None:
            return "stale"
        normalized_text = content_row.normalized_text
        page_map = version.page_map
        parser_rev = version.parser_rev
    stop_event = asyncio.Event()
    lost_event = asyncio.Event()
    heartbeat_task: asyncio.Task[None] | None = asyncio.create_task(
        _heartbeat_generation_loop(
            sessionmaker,
            claimed.generation_id,
            claimed.attempt,
            claimed.claim_epoch,
            settings.job_lease_seconds,
            stop_event,
            lost_event,
        )
    )
    try:
        try:
            chunks = build_chunks(normalized_text, page_map, parser_rev, config)
        except IndexConfigError as exc:
            stop_event.set()
            if heartbeat_task is not None:
                await heartbeat_task
            heartbeat_task = None
            code = exc.message if exc.message == "index_limit_exceeded" else "internal_error"
            outcome = await _fail_claimed_generation(sessionmaker, claimed, code)
            _log_event(
                "index_generation",
                generation_id=str(claimed.generation_id),
                attempt=claimed.attempt,
                stage=outcome,
                error_code=code,
                duration_ms=round((time.perf_counter() - started) * 1000, 3),
            )
            return outcome
        if lost_event.is_set():
            return "stale"
        if not await _set_generation_stage(sessionmaker, claimed, "chunking", "embedding"):
            return "stale"
        try:
            fenced, vectors, computed = await embed_chunks_fenced(
                sessionmaker,
                workspace_id=claimed.workspace_id,
                config=config,
                chunks=chunks,
                model=embedding_model or config.model,
                owner_kind="generation",
                owner_id=claimed.generation_id,
                claim_epoch=claimed.claim_epoch,
                created_at=_now(),
                batch_size=settings.embedding_cache_batch_size,
            )
        except EmbeddingError:
            stop_event.set()
            if heartbeat_task is not None:
                await heartbeat_task
            heartbeat_task = None
            outcome = await _fail_claimed_generation(sessionmaker, claimed, "internal_error")
            _log_event(
                "index_generation",
                generation_id=str(claimed.generation_id),
                attempt=claimed.attempt,
                stage=outcome,
                error_code="internal_error",
                duration_ms=round((time.perf_counter() - started) * 1000, 3),
            )
            return outcome
        if not fenced or lost_event.is_set():
            return "stale"
        _log_event(
            "embedding_model_call",
            owner_kind="generation",
            generation_id=str(claimed.generation_id),
            count=computed,
            model_id=config.embedding_model,
            dimension=config.dimension,
        )
        stop_event.set()
        if heartbeat_task is not None:
            await heartbeat_task
        heartbeat_task = None
        outcome = await _publish_generation(
            sessionmaker,
            claimed,
            normalized_text,
            page_map,
            parser_rev,
            chunks,
            config,
            vectors,
        )
        _log_event(
            "index_generation",
            generation_id=str(claimed.generation_id),
            attempt=claimed.attempt,
            stage=outcome,
            duration_ms=round((time.perf_counter() - started) * 1000, 3),
        )
        return outcome
    finally:
        stop_event.set()
        if heartbeat_task is not None:
            await heartbeat_task


async def _publish_generation(
    sessionmaker: async_sessionmaker[AsyncSession],
    claimed: ClaimedGeneration,
    normalized_text: str,
    page_map: Any,
    parser_rev: str,
    chunks: list[ChunkDraft],
    config: IndexConfig,
    vectors: dict[str, list[float]],
) -> str:
    async with sessionmaker() as session:
        transaction = await session.begin()
        try:
            workspace = (
                await session.execute(
                    select(Workspace)
                    .where(
                        Workspace.id == claimed.workspace_id,
                        Workspace.owner_id == claimed.owner_id,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if workspace is None:
                await transaction.rollback()
                return "stale"
            source = await _lock_source_in_workspace(
                session,
                workspace,
                claimed.source_id,
                claimed.owner_id,
            )
            generation = await _lock_generation_lease(
                session,
                claimed.generation_id,
                claimed.attempt,
                claimed.claim_epoch,
                allowed_stages=("embedding",),
            )
            if generation is None:
                await transaction.rollback()
                return "stale"
            if source.deleted_at is not None:
                await transaction.rollback()
                return "stale"
            if source.archived_at is not None:
                terminal = generation.attempt >= generation.max_attempts
                saved = await _guarded_generation_fail(
                    session,
                    generation,
                    claimed.attempt,
                    claimed.claim_epoch,
                    "source_archived",
                    terminal=terminal,
                )
                if saved:
                    await transaction.commit()
                    return "failed"
                await transaction.rollback()
                return "stale"
            now = _now()
            slice_row, chunk_rows = await ensure_chunk_slice(
                session,
                workspace_id=workspace.id,
                source_id=source.id,
                source_version_id=generation.source_version_id,
                text=normalized_text,
                page_map=page_map,
                chunks=chunks,
                config=config,
                parser_rev=parser_rev,
                now=now,
            )
            assign = await session.execute(
                update(IndexGeneration)
                .where(
                    IndexGeneration.id == generation.id,
                    IndexGeneration.claim_epoch == claimed.claim_epoch,
                    IndexGeneration.stage == "embedding",
                    IndexGeneration.lease_until > func.clock_timestamp(),
                )
                .values(chunk_slice_id=slice_row.id, updated_at=now)
                .execution_options(synchronize_session=False)
            )
            if getattr(assign, "rowcount", 0) != 1:
                await transaction.rollback()
                return "stale"
            await session.flush()
            embeddings = []
            for chunk_row in chunk_rows:
                vector = vectors.get(chunk_row.content_hash)
                if vector is None:
                    raise EmbeddingError("Missing embedding vector")
                embeddings.append(
                    Embedding(
                        id=uuid4(),
                        workspace_id=workspace.id,
                        source_id=source.id,
                        source_version_id=generation.source_version_id,
                        chunk_slice_id=slice_row.id,
                        index_generation_id=generation.id,
                        chunk_id=chunk_row.id,
                        vector=validate_embedding_vector(vector, config.dimension),
                        created_at=now,
                    )
                )
            session.add_all(embeddings)
            await session.flush()
            ready = await session.execute(
                update(IndexGeneration)
                .where(
                    IndexGeneration.id == generation.id,
                    IndexGeneration.claim_epoch == claimed.claim_epoch,
                    IndexGeneration.stage == "embedding",
                    IndexGeneration.lease_until > func.clock_timestamp(),
                )
                .values(
                    stage="ready",
                    error_code=None,
                    chunk_count=len(chunk_rows),
                    embedding_count=len(chunk_rows),
                    lease_until=None,
                    lease_renewed_at=None,
                    completed_at=now,
                    updated_at=now,
                )
                .execution_options(synchronize_session=False)
            )
            if getattr(ready, "rowcount", 0) != 1:
                await transaction.rollback()
                return "stale"
            await session.refresh(generation)
            await _clear_generation_refs_only(session, generation.id)
            if generation.activate_on_ready:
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
                current_id = state.active_generation_id if state is not None else None
                current_revision = int(state.activation_revision) if state is not None else 0
                expected_id = generation.expected_active_generation_id
                expected_revision = generation.expected_activation_revision
                if current_id == expected_id and current_revision == expected_revision:
                    if state is None:
                        session.add(
                            VersionIndexState(
                                source_version_id=generation.source_version_id,
                                workspace_id=workspace.id,
                                source_id=source.id,
                                active_generation_id=generation.id,
                                activation_revision=1,
                                updated_at=now,
                            )
                        )
                    else:
                        state.active_generation_id = generation.id
                        state.activation_revision = int(state.activation_revision) + 1
                        state.updated_at = now
                    await session.flush()
            await transaction.commit()
            return "ready"
        except Exception:
            with contextlib.suppress(Exception):
                await transaction.rollback()
            try:
                return await _fail_claimed_generation(sessionmaker, claimed, "internal_error")
            except Exception:
                return "stale"


async def cleanup_due_files(
    sessionmaker: async_sessionmaker[AsyncSession],
    storage: Storage,
    limit: int = 50,
) -> dict[str, int]:
    deleted = 0
    skipped = 0
    failed = 0
    async with sessionmaker() as session, session.begin():
        rows = (
            (
                await session.execute(
                    select(StorageCleanup)
                    .where(StorageCleanup.next_attempt_at <= func.clock_timestamp())
                    .order_by(StorageCleanup.next_attempt_at.asc(), StorageCleanup.object_key.asc())
                    .limit(limit)
                    .with_for_update(skip_locked=True)
                )
            )
            .scalars()
            .all()
        )
        for row in rows:
            await session.execute(
                text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
                {"key": row.object_key},
            )
            referenced = bool(
                (
                    await session.execute(
                        text(
                            "SELECT EXISTS (SELECT 1 FROM source_versions "
                            "WHERE original_key = :key) OR EXISTS (SELECT 1 FROM ingestion_jobs "
                            "WHERE original_key = :key)"
                        ),
                        {"key": row.object_key},
                    )
                ).scalar_one()
            )
            if referenced:
                await session.delete(row)
                skipped += 1
                continue
            try:
                await asyncio.to_thread(storage.delete_object, row.object_key)
                await session.delete(row)
                deleted += 1
            except Exception as exc:
                now = _now()
                row.attempt_count += 1
                row.last_attempt_at = now
                row.last_error_type = type(exc).__name__
                backoff = min(3600, 5 * (2 ** min(row.attempt_count, 10)))
                row.next_attempt_at = now + timedelta(seconds=backoff)
                failed += 1
    if deleted or skipped or failed:
        _log_event(
            "worker_cleanup",
            deleted=deleted,
            skipped=skipped,
            failed=failed,
        )
    return {"deleted": deleted, "skipped": skipped, "failed": failed}


async def _delete_stale_temp(storage: Storage, key: str) -> bool:
    for attempt in range(TMP_DELETE_ATTEMPTS):
        try:
            return await asyncio.to_thread(storage.delete_temp_for_key, key)
        except (OSError, StorageError) as exc:
            if attempt + 1 >= TMP_DELETE_ATTEMPTS:
                _log_event("worker_tmp_cleanup_failed", error_type=type(exc).__name__)
                return False
            await asyncio.sleep(TMP_DELETE_RETRY_DELAY_SECONDS)
    return False


async def reconcile_orphans(
    sessionmaker: async_sessionmaker[AsyncSession],
    storage: Storage,
    orphan_grace_seconds: int,
    tmp_grace_seconds: int,
    batch_size: int = 20,
) -> dict[str, int]:
    now_ts = time.time()
    originals = await asyncio.to_thread(storage.scan_original_keys)
    temps = await asyncio.to_thread(storage.scan_temp_files)
    enqueued = 0
    removed_temps = 0
    failed_temps = 0
    cutoff_originals = now_ts - orphan_grace_seconds
    cutoff_temps = now_ts - tmp_grace_seconds
    candidates_originals = [key for key, mtime in originals if mtime <= cutoff_originals]
    candidates_temps = [key for key, mtime in temps if mtime <= cutoff_temps]
    for start in range(0, len(candidates_temps), batch_size):
        chunk = candidates_temps[start : start + batch_size]
        async with sessionmaker() as session, session.begin():
            for key in chunk:
                await session.execute(
                    text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
                    {"key": key},
                )
                if await _delete_stale_temp(storage, key):
                    removed_temps += 1
                else:
                    failed_temps += 1
    for start in range(0, len(candidates_originals), batch_size):
        chunk = candidates_originals[start : start + batch_size]
        async with sessionmaker() as session, session.begin():
            for key in chunk:
                await session.execute(
                    text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
                    {"key": key},
                )
            reference_rows = await session.execute(
                text(
                    "SELECT original_key FROM source_versions "
                    "WHERE original_key = ANY(:sv_keys) "
                    "UNION SELECT original_key FROM ingestion_jobs "
                    "WHERE original_key = ANY(:job_keys) "
                    "UNION SELECT object_key FROM storage_cleanup "
                    "WHERE object_key = ANY(:cleanup_keys)"
                ).bindparams(
                    bindparam("sv_keys", chunk, type_=ARRAY(Text)),
                    bindparam("job_keys", chunk, type_=ARRAY(Text)),
                    bindparam("cleanup_keys", chunk, type_=ARRAY(Text)),
                )
            )
            referenced = set(reference_rows.scalars().all())
            for key in chunk:
                if key in referenced:
                    continue
                await _enqueue_cleanup(
                    session,
                    key,
                    "orphan_reconcile",
                    None,
                    None,
                    _now(),
                )
                enqueued += 1
    if enqueued or removed_temps or failed_temps:
        _log_event(
            "worker_reconcile",
            enqueued=enqueued,
            removed_temps=removed_temps,
            failed_temps=failed_temps,
        )
    return {
        "enqueued": enqueued,
        "removed_temps": removed_temps,
        "failed_temps": failed_temps,
    }


async def process_next_job(
    sessionmaker: async_sessionmaker[AsyncSession],
    storage: Storage,
    settings: Settings,
    parse_runner: ParseRunner | None = None,
    keep_lease_seconds: int | None = None,
    embedding_model: EmbeddingModel | None = None,
) -> str | None:
    await reap_exhausted_jobs(sessionmaker)
    claimed = await claim_next_job(
        sessionmaker,
        keep_lease_seconds or settings.job_lease_seconds,
        settings,
    )
    if claimed is None:
        return None
    return await process_claimed_job(
        sessionmaker,
        storage,
        settings,
        claimed,
        parse_runner=parse_runner,
        keep_lease_seconds=keep_lease_seconds,
        embedding_model=embedding_model,
    )


async def process_next_generation(
    sessionmaker: async_sessionmaker[AsyncSession],
    settings: Settings,
    embedding_model: EmbeddingModel | None = None,
) -> str | None:
    await reap_exhausted_generations(sessionmaker)
    claimed = await claim_next_generation(sessionmaker, settings.job_lease_seconds)
    if claimed is None:
        return None
    return await process_claimed_generation(
        sessionmaker,
        settings,
        claimed,
        embedding_model=embedding_model,
    )


async def process_next_question_run(
    sessionmaker: async_sessionmaker[AsyncSession],
    settings: Settings,
    *,
    answer_model_factory: Any = None,
) -> str | None:
    return await process_next_question_run_impl(
        sessionmaker,
        settings,
        answer_model_factory=answer_model_factory,
    )


async def run_worker_once(
    settings: Settings,
    *,
    answer_model_factory: Any = None,
) -> bool:
    storage = Storage(settings.storage_dir)
    engine = build_engine(settings.database_url)
    sessionmaker = build_sessionmaker(engine)
    try:
        await reconcile_orphans(
            sessionmaker,
            storage,
            settings.storage_orphan_grace_seconds,
            settings.storage_tmp_grace_seconds,
        )
        job_outcome = await process_next_job(sessionmaker, storage, settings)
        generation_outcome = await process_next_generation(sessionmaker, settings)
        run_outcome = await process_next_question_run(
            sessionmaker, settings, answer_model_factory=answer_model_factory
        )
        await cleanup_due_files(sessionmaker, storage)
        return job_outcome is not None or generation_outcome is not None or run_outcome is not None
    finally:
        await engine.dispose()


async def run_worker_loop(
    settings: Settings,
    *,
    answer_model_factory: Any = None,
) -> None:
    storage = Storage(settings.storage_dir)
    engine = build_engine(settings.database_url)
    sessionmaker = build_sessionmaker(engine)
    stop_event = asyncio.Event()
    loop = asyncio.get_running_loop()
    for signal_name in ("SIGINT", "SIGTERM"):
        with contextlib.suppress(NotImplementedError, AttributeError, ValueError):
            loop.add_signal_handler(getattr(signal, signal_name), stop_event.set)
    last_reconcile = 0.0
    try:
        while not stop_event.is_set():
            now_ts = time.monotonic()
            if (
                settings.orphan_reconcile_seconds > 0
                and now_ts - last_reconcile >= settings.orphan_reconcile_seconds
            ):
                await reconcile_orphans(
                    sessionmaker,
                    storage,
                    settings.storage_orphan_grace_seconds,
                    settings.storage_tmp_grace_seconds,
                )
                last_reconcile = now_ts
            job_outcome = await process_next_job(sessionmaker, storage, settings)
            generation_outcome = await process_next_generation(sessionmaker, settings)
            run_outcome = await process_next_question_run(
                sessionmaker, settings, answer_model_factory=answer_model_factory
            )
            await cleanup_due_files(sessionmaker, storage)
            if job_outcome is None and generation_outcome is None and run_outcome is None:
                try:
                    await asyncio.wait_for(
                        stop_event.wait(),
                        timeout=settings.worker_poll_seconds,
                    )
                except TimeoutError:
                    continue
    finally:
        await engine.dispose()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m scout.worker")
    parser.add_argument("--once", action="store_true")
    args = parser.parse_args(argv)
    settings = Settings()
    logging.basicConfig(
        level=getattr(logging, settings.log_level.upper(), logging.INFO), format="%(message)s"
    )
    logging.getLogger("scout").setLevel(getattr(logging, settings.log_level.upper(), logging.INFO))
    if args.once:
        asyncio.run(run_worker_once(settings))
    else:
        asyncio.run(run_worker_loop(settings))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
