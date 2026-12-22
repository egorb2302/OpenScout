import asyncio
import hashlib
import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from scout.api.schemas import (
    JobOut,
    SourceImportTextRequest,
    _validate_source_uri,
    _validate_title,
)
from scout.corpus.ids import DEMO_WORKSPACE_ID
from scout.db import consistent_read_transaction
from scout.errors import ApiError
from scout.limits import MAX_IDEMPOTENCY_KEY_CHARS, MAX_UPLOAD_FILE_BYTES, validate_metadata_value
from scout.models import IngestionJob, Source, Workspace
from scout.parsing import ERROR_REASONS, RETRYABLE_ERROR_CODES
from scout.storage import Storage, StorageError
from scout.workspaces_service import (
    _lock_source_in_workspace,
    _now,
    _require_personal_workspace,
)

OPERATION_CREATE_SOURCE = "create_source"
OPERATION_CREATE_VERSION = "create_version"
VALID_KINDS = frozenset({"vacancy", "resume", "project", "course", "note"})
IDEMPOTENCY_KEY_PATTERN = re.compile(r"^[A-Za-z0-9._:-]+$")
UPLOAD_FORMAT_BY_EXTENSION = {".txt": "txt", ".md": "md", ".pdf": "pdf"}


@dataclass(frozen=True, slots=True)
class UploadInput:
    kind: str
    title: str | None
    source_uri: str | None
    metadata: dict[str, Any]
    file_format: str
    data: bytes


def validation_error(loc: str, error_type: str, message: str) -> ApiError:
    return ApiError(
        422,
        "validation_error",
        "Request validation failed",
        retryable=False,
        details=[{"loc": loc, "type": error_type, "msg": message}],
    )


def validate_idempotency_key(value: str | None) -> str:
    if (
        value is None
        or not value
        or len(value) > MAX_IDEMPOTENCY_KEY_CHARS
        or not IDEMPOTENCY_KEY_PATTERN.fullmatch(value)
    ):
        raise validation_error(
            "header.idempotency-key",
            "string_pattern_mismatch",
            "Invalid Idempotency-Key header",
        )
    return value


def compute_dedup_key(
    owner_id: UUID,
    workspace_id: UUID,
    operation: str,
    client_key: str,
) -> str:
    payload = f"{owner_id}:{workspace_id}:{operation}:{client_key}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _canonical_hash(payload: dict[str, Any]) -> str:
    encoded = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def validate_kind(value: Any) -> str:
    if not isinstance(value, str) or value not in VALID_KINDS:
        raise validation_error(
            "body.kind",
            "literal_error",
            "Input must be one of the allowed values",
        )
    return value


def validate_title_value(value: Any, *, required: bool) -> str | None:
    if value is None:
        if required:
            raise validation_error("body.title", "missing", "Field required")
        return None
    if not isinstance(value, str):
        raise validation_error("body.title", "string_type", "Input must be a string")
    try:
        return _validate_title(value)
    except ValueError as exc:
        raise validation_error("body.title", "value_error", "Invalid value") from exc


def validate_source_uri_value(value: Any) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise validation_error(
            "body.source_uri",
            "string_type",
            "Input must be a string",
        )
    try:
        return _validate_source_uri(value)
    except ValueError as exc:
        raise validation_error("body.source_uri", "value_error", "Invalid value") from exc


def validate_metadata_raw(value: Any) -> dict[str, Any]:
    if value is None:
        return {}
    parsed: Any = value
    if isinstance(value, str):
        stripped = value.strip()
        if not stripped:
            return {}
        try:
            parsed = json.loads(value)
        except (json.JSONDecodeError, RecursionError, ValueError) as exc:
            raise validation_error("body.metadata", "json_invalid", "Invalid value") from exc
    try:
        return validate_metadata_value(parsed)
    except ValueError as exc:
        raise validation_error("body.metadata", "value_error", "Invalid value") from exc


def detect_upload_format(filename: str | None) -> str:
    if not filename:
        raise validation_error("body.file", "value_error", "Unsupported file type")
    suffix = Path(filename).suffix.lower()
    resolved = UPLOAD_FORMAT_BY_EXTENSION.get(suffix)
    if resolved is None:
        raise validation_error("body.file", "value_error", "Unsupported file type")
    return resolved


def validate_upload_data(data: bytes) -> None:
    if len(data) > MAX_UPLOAD_FILE_BYTES:
        raise ApiError(413, "file_too_large", "File exceeds the size limit", retryable=False)


def job_to_out(
    job: IngestionJob,
    source_deleted_at: datetime | None,
    source_archived_at: datetime | None,
) -> JobOut:
    retryable = (
        job.stage == "failed"
        and job.error_code in RETRYABLE_ERROR_CODES
        and job.attempt < job.max_attempts
        and source_deleted_at is None
        and source_archived_at is None
    )
    reason = ERROR_REASONS.get(job.error_code) if job.error_code else None
    return JobOut(
        job_id=job.id,
        source_id=job.source_id,
        operation=job.operation,
        stage=job.stage,
        error_code=job.error_code,
        reason=reason,
        retryable=retryable,
        attempt=job.attempt,
        max_attempts=job.max_attempts,
        page_count=job.page_count,
        result_version_id=job.result_version_id,
        lease_until=job.lease_until,
        created_at=job.created_at,
        updated_at=job.updated_at,
        completed_at=job.completed_at,
    )


async def _source_state(
    session: AsyncSession,
    job: IngestionJob,
) -> tuple[datetime | None, datetime | None]:
    row = (
        await session.execute(
            select(Source.deleted_at, Source.archived_at).where(
                Source.id == job.source_id,
                Source.workspace_id == job.workspace_id,
                Source.owner_id == job.owner_id,
            )
        )
    ).one_or_none()
    if row is None:
        return (datetime.now(UTC), None)
    return (row.deleted_at, row.archived_at)


async def _job_out_for_existing(session: AsyncSession, job: IngestionJob) -> JobOut:
    deleted_at, archived_at = await _source_state(session, job)
    return job_to_out(job, deleted_at, archived_at)


async def _find_job_by_key(
    session: AsyncSession,
    owner_id: UUID,
    workspace_id: UUID,
    operation: str,
    dedup_key: str,
) -> IngestionJob | None:
    return (
        await session.execute(
            select(IngestionJob).where(
                IngestionJob.owner_id == owner_id,
                IngestionJob.workspace_id == workspace_id,
                IngestionJob.operation == operation,
                IngestionJob.dedup_key == dedup_key,
            )
        )
    ).scalar_one_or_none()


async def _existing_or_conflict(
    session: AsyncSession,
    existing: IngestionJob,
    request_hash: str,
) -> JobOut:
    if existing.request_hash != request_hash:
        raise ApiError(
            409,
            "idempotency_conflict",
            "Idempotency key was already used with a different request.",
            retryable=False,
        )
    return await _job_out_for_existing(session, existing)


async def _rollback_transaction(
    session: AsyncSession,
    transaction: Any,
) -> bool:
    try:
        if transaction is not None and transaction.is_active:
            await transaction.rollback()
        elif session.in_transaction():
            await session.rollback()
        return True
    except Exception:
        return False


async def _safe_delete_file(storage: Storage, key: str) -> None:
    try:
        await asyncio.to_thread(storage.delete_object, key)
    except Exception:
        return


async def _verify_creation_outcome(
    sessionmaker: async_sessionmaker[AsyncSession],
    storage: Storage,
    owner_id: UUID,
    workspace_id: UUID,
    operation: str,
    dedup_key: str,
    request_hash: str,
    original_key: str,
) -> tuple[str, JobOut | None]:
    try:
        async with sessionmaker() as verify_session, verify_session.begin():
            await _require_personal_workspace(
                verify_session,
                workspace_id,
                owner_id,
                for_update=True,
            )
            existing = await _find_job_by_key(
                verify_session,
                owner_id,
                workspace_id,
                operation,
                dedup_key,
            )
            if existing is not None:
                if existing.request_hash != request_hash:
                    return ("conflict", None)
                return ("committed", await _job_out_for_existing(verify_session, existing))
            referenced = bool(
                (
                    await verify_session.execute(
                        text(
                            "SELECT EXISTS (SELECT 1 FROM source_versions "
                            "WHERE original_key = :key) OR EXISTS (SELECT 1 FROM ingestion_jobs "
                            "WHERE original_key = :key) OR EXISTS (SELECT 1 FROM storage_cleanup "
                            "WHERE object_key = :key)"
                        ),
                        {"key": original_key},
                    )
                ).scalar_one()
            )
            if referenced:
                return ("unverified", None)
            return ("rolled_back", None)
    except Exception:
        return ("unverified", None)


async def _create_job(
    session: AsyncSession,
    sessionmaker: async_sessionmaker[AsyncSession],
    storage: Storage,
    workspace_id: UUID,
    owner_id: UUID,
    *,
    operation: str,
    client_key: str,
    request_hash: str,
    input_kind: str,
    file_format: str,
    data: bytes,
    kind: str,
    title: str | None,
    source_uri: str | None,
    metadata: dict[str, Any],
    target_source_id: UUID | None,
    max_attempts: int,
    index_config: dict[str, Any] | None = None,
) -> JobOut:
    validate_upload_data(data)
    dedup_key = compute_dedup_key(owner_id, workspace_id, operation, client_key)
    try:
        original_object_id = storage.new_object_id()
        original_key = storage.key_for_object_id(original_object_id)
    except StorageError as exc:
        raise ApiError(500, "internal_error", "Internal server error", retryable=True) from exc
    transaction: Any = None
    file_written = False
    commit_started = False
    try:
        transaction = await session.begin()
        workspace = await _require_personal_workspace(
            session,
            workspace_id,
            owner_id,
            for_update=True,
        )
        existing = await _find_job_by_key(
            session,
            owner_id,
            workspace_id,
            operation,
            dedup_key,
        )
        if existing is not None:
            result = await _existing_or_conflict(session, existing, request_hash)
            await transaction.rollback()
            return result
        source_obj: Source | None = None
        base_version_id: UUID | None = None
        version_title: str | None = title
        if target_source_id is not None:
            source_obj = await _lock_source_in_workspace(
                session,
                workspace,
                target_source_id,
                owner_id,
            )
            if source_obj.deleted_at is not None:
                raise ApiError(404, "source_deleted", "Source has been deleted.", retryable=False)
            if source_obj.archived_at is not None:
                raise ApiError(
                    409,
                    "source_archived",
                    "Archived sources cannot receive new versions.",
                    retryable=False,
                )
            base_version_id = source_obj.current_version_id
            if version_title is None:
                version_title = source_obj.title
            if version_title is None:
                raise ApiError(404, "source_deleted", "Source has been deleted.", retryable=False)
        await session.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
            {"key": original_key},
        )
        key, sha, size = await asyncio.to_thread(
            storage.write_original,
            data,
            original_object_id,
        )
        file_written = True
        now = _now()
        if source_obj is None:
            if version_title is None:
                raise ApiError(422, "validation_error", "Title is required.", retryable=False)
            source_obj = Source(
                id=uuid4(),
                workspace_id=workspace.id,
                owner_id=owner_id,
                kind=kind,
                title=version_title,
                source_uri=source_uri,
                slug=None,
                current_version_id=None,
                excluded=False,
                archived_at=None,
                deleted_at=None,
                created_at=now,
                updated_at=now,
            )
            session.add(source_obj)
            await session.flush()
        job = IngestionJob(
            id=uuid4(),
            workspace_id=workspace.id,
            owner_id=owner_id,
            source_id=source_obj.id,
            operation=operation,
            dedup_key=dedup_key,
            request_hash=request_hash,
            input_kind=input_kind,
            file_format=file_format,
            original_key=key,
            original_sha256=sha,
            original_size=size,
            version_title=version_title,
            version_metadata=metadata,
            base_version_id=base_version_id,
            result_version_id=None,
            stage="queued",
            error_code=None,
            page_count=None,
            attempt=0,
            max_attempts=max_attempts,
            lease_until=None,
            lease_renewed_at=None,
            checkpoint={},
            index_config=index_config or {},
            claim_epoch=0,
            embedding_input_count=0,
            created_at=now,
            updated_at=now,
            completed_at=None,
        )
        session.add(job)
        await session.flush()
        result_out = job_to_out(job, source_obj.deleted_at, source_obj.archived_at)
        commit_started = True
        await transaction.commit()
        return result_out
    except ApiError:
        rolled_back = await _rollback_transaction(session, transaction)
        if file_written and rolled_back:
            await _safe_delete_file(storage, original_key)
        raise
    except IntegrityError:
        rolled_back = await _rollback_transaction(session, transaction)
        if commit_started:
            verify_status, verify_result = await _verify_creation_outcome(
                sessionmaker,
                storage,
                owner_id,
                workspace_id,
                operation,
                dedup_key,
                request_hash,
                original_key,
            )
            if verify_status == "committed" and verify_result is not None:
                return verify_result
            if verify_status in {"rolled_back", "conflict"} and file_written:
                await _safe_delete_file(storage, original_key)
            if verify_status == "conflict":
                raise ApiError(
                    409,
                    "idempotency_conflict",
                    "Idempotency key was already used with a different request.",
                    retryable=False,
                ) from None
            raise
        if file_written and rolled_back:
            await _safe_delete_file(storage, original_key)
        async with sessionmaker() as verify_session:
            existing = await _find_job_by_key(
                verify_session,
                owner_id,
                workspace_id,
                operation,
                dedup_key,
            )
            if existing is not None:
                return await _existing_or_conflict(verify_session, existing, request_hash)
        raise
    except Exception as exc:
        rolled_back = await _rollback_transaction(session, transaction)
        if commit_started:
            verify_status, verify_result = await _verify_creation_outcome(
                sessionmaker,
                storage,
                owner_id,
                workspace_id,
                operation,
                dedup_key,
                request_hash,
                original_key,
            )
            if verify_status == "committed" and verify_result is not None:
                return verify_result
            if verify_status in {"rolled_back", "conflict"} and file_written:
                await _safe_delete_file(storage, original_key)
            if verify_status == "conflict":
                raise ApiError(
                    409,
                    "idempotency_conflict",
                    "Idempotency key was already used with a different request.",
                    retryable=False,
                ) from exc
            raise
        if file_written and rolled_back:
            await _safe_delete_file(storage, original_key)
        raise


async def create_source_job_from_text(
    session: AsyncSession,
    sessionmaker: async_sessionmaker[AsyncSession],
    storage: Storage,
    workspace_id: UUID,
    owner_id: UUID,
    payload: SourceImportTextRequest,
    client_key: str,
    max_attempts: int,
    index_config: dict[str, Any] | None = None,
) -> JobOut:
    validate_idempotency_key(client_key)
    data = payload.content.encode("utf-8")
    request_hash = _canonical_hash(
        {
            "operation": OPERATION_CREATE_SOURCE,
            "kind": payload.kind,
            "title": payload.title,
            "content_sha256": hashlib.sha256(data).hexdigest(),
            "content_length": len(payload.content),
            "source_uri": payload.source_uri,
            "metadata": payload.metadata,
        }
    )
    return await _create_job(
        session,
        sessionmaker,
        storage,
        workspace_id,
        owner_id,
        operation=OPERATION_CREATE_SOURCE,
        client_key=client_key,
        request_hash=request_hash,
        input_kind="text",
        file_format="text",
        data=data,
        kind=payload.kind,
        title=payload.title,
        source_uri=payload.source_uri,
        metadata=payload.metadata,
        target_source_id=None,
        max_attempts=max_attempts,
        index_config=index_config,
    )


async def create_source_job_from_upload(
    session: AsyncSession,
    sessionmaker: async_sessionmaker[AsyncSession],
    storage: Storage,
    workspace_id: UUID,
    owner_id: UUID,
    upload: UploadInput,
    client_key: str,
    max_attempts: int,
    index_config: dict[str, Any] | None = None,
) -> JobOut:
    validate_idempotency_key(client_key)
    if upload.title is None:
        raise validation_error("body.title", "missing", "Field required")
    request_hash = _canonical_hash(
        {
            "operation": OPERATION_CREATE_SOURCE,
            "kind": upload.kind,
            "title": upload.title,
            "source_uri": upload.source_uri,
            "metadata": upload.metadata,
            "file_format": upload.file_format,
            "file_sha256": hashlib.sha256(upload.data).hexdigest(),
            "file_size": len(upload.data),
        }
    )
    return await _create_job(
        session,
        sessionmaker,
        storage,
        workspace_id,
        owner_id,
        operation=OPERATION_CREATE_SOURCE,
        client_key=client_key,
        request_hash=request_hash,
        input_kind="upload",
        file_format=upload.file_format,
        data=upload.data,
        kind=upload.kind,
        title=upload.title,
        source_uri=upload.source_uri,
        metadata=upload.metadata,
        target_source_id=None,
        max_attempts=max_attempts,
        index_config=index_config,
    )


async def create_version_job_from_upload(
    session: AsyncSession,
    sessionmaker: async_sessionmaker[AsyncSession],
    storage: Storage,
    workspace_id: UUID,
    source_id: UUID,
    owner_id: UUID,
    upload: UploadInput,
    client_key: str,
    max_attempts: int,
    index_config: dict[str, Any] | None = None,
) -> JobOut:
    validate_idempotency_key(client_key)
    request_hash = _canonical_hash(
        {
            "operation": OPERATION_CREATE_VERSION,
            "source_id": str(source_id),
            "title": upload.title,
            "metadata": upload.metadata,
            "file_format": upload.file_format,
            "file_sha256": hashlib.sha256(upload.data).hexdigest(),
            "file_size": len(upload.data),
        }
    )
    return await _create_job(
        session,
        sessionmaker,
        storage,
        workspace_id,
        owner_id,
        operation=OPERATION_CREATE_VERSION,
        client_key=client_key,
        request_hash=request_hash,
        input_kind="upload",
        file_format=upload.file_format,
        data=upload.data,
        kind="vacancy",
        title=upload.title,
        source_uri=None,
        metadata=upload.metadata,
        target_source_id=source_id,
        max_attempts=max_attempts,
        index_config=index_config,
    )


async def get_job(
    session: AsyncSession,
    job_id: UUID,
    owner_id: UUID,
) -> JobOut:
    async with consistent_read_transaction(session):
        row = (
            await session.execute(
                select(IngestionJob, Source.deleted_at, Source.archived_at)
                .join(
                    Workspace,
                    (Workspace.id == IngestionJob.workspace_id)
                    & (Workspace.owner_id == IngestionJob.owner_id),
                )
                .join(
                    Source,
                    (Source.workspace_id == IngestionJob.workspace_id)
                    & (Source.id == IngestionJob.source_id)
                    & (Source.owner_id == IngestionJob.owner_id),
                )
                .where(
                    IngestionJob.id == job_id,
                    IngestionJob.owner_id == owner_id,
                    Workspace.owner_id == owner_id,
                    Workspace.id != DEMO_WORKSPACE_ID,
                    Workspace.template != "demo",
                )
            )
        ).one_or_none()
        if row is None:
            raise ApiError(404, "job_not_found", "Resource not found", retryable=False)
        job, deleted_at, archived_at = row
        return job_to_out(job, deleted_at, archived_at)


async def retry_job(
    session: AsyncSession,
    job_id: UUID,
    owner_id: UUID,
) -> JobOut:
    async with session.begin():
        target = (
            await session.execute(
                select(IngestionJob.workspace_id, IngestionJob.source_id).where(
                    IngestionJob.id == job_id,
                    IngestionJob.owner_id == owner_id,
                )
            )
        ).one_or_none()
        if target is None:
            raise ApiError(404, "job_not_found", "Resource not found", retryable=False)
        workspace = await _require_personal_workspace(
            session,
            target.workspace_id,
            owner_id,
            for_update=True,
        )
        source = await _lock_source_in_workspace(
            session,
            workspace,
            target.source_id,
            owner_id,
        )
        job = (
            await session.execute(
                select(IngestionJob)
                .where(
                    IngestionJob.id == job_id,
                    IngestionJob.owner_id == owner_id,
                    IngestionJob.workspace_id == workspace.id,
                    IngestionJob.source_id == source.id,
                )
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        ).scalar_one_or_none()
        if job is None:
            raise ApiError(404, "job_not_found", "Resource not found", retryable=False)
        if source.deleted_at is not None:
            raise ApiError(404, "source_deleted", "Source has been deleted.", retryable=False)
        if (
            job.stage != "failed"
            or job.error_code not in RETRYABLE_ERROR_CODES
            or job.attempt >= job.max_attempts
        ):
            raise ApiError(
                409,
                "job_not_retryable",
                "Job cannot be retried in its current state.",
                retryable=False,
            )
        if source.archived_at is not None:
            raise ApiError(
                409,
                "source_archived",
                "Archived sources cannot receive new versions.",
                retryable=False,
            )
        now = _now()
        job.stage = "queued"
        job.error_code = None
        job.lease_until = None
        job.lease_renewed_at = None
        job.completed_at = None
        job.updated_at = now
        await session.flush()
        return job_to_out(job, source.deleted_at, source.archived_at)


async def latest_jobs_for_sources(
    session: AsyncSession,
    workspace_id: UUID,
    owner_id: UUID,
    source_ids: list[UUID],
) -> dict[UUID, IngestionJob]:
    if not source_ids:
        return {}
    rows = (
        (
            await session.execute(
                select(IngestionJob)
                .ext(distinct_on(IngestionJob.source_id))
                .where(
                    IngestionJob.workspace_id == workspace_id,
                    IngestionJob.owner_id == owner_id,
                    IngestionJob.source_id.in_(source_ids),
                )
                .order_by(
                    IngestionJob.source_id.asc(),
                    IngestionJob.created_at.desc(),
                    IngestionJob.id.desc(),
                )
                .execution_options(populate_existing=True)
            )
        )
        .scalars()
        .all()
    )
    return {job.source_id: job for job in rows}


async def latest_job_for_source(
    session: AsyncSession,
    workspace_id: UUID,
    owner_id: UUID,
    source_id: UUID,
) -> IngestionJob | None:
    jobs = await latest_jobs_for_sources(session, workspace_id, owner_id, [source_id])
    return jobs.get(source_id)


__all__ = [
    "OPERATION_CREATE_SOURCE",
    "OPERATION_CREATE_VERSION",
    "UploadInput",
    "compute_dedup_key",
    "create_source_job_from_text",
    "create_source_job_from_upload",
    "create_version_job_from_upload",
    "detect_upload_format",
    "get_job",
    "job_to_out",
    "latest_job_for_source",
    "latest_jobs_for_sources",
    "retry_job",
    "validate_idempotency_key",
    "validate_kind",
    "validate_metadata_raw",
    "validate_source_uri_value",
    "validate_title_value",
    "validate_upload_data",
    "validation_error",
]
