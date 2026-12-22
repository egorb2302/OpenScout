import json
from collections.abc import AsyncGenerator
from contextlib import aclosing
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Request, Response
from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel, ValidationError
from starlette.datastructures import FormData, Headers, UploadFile
from starlette.formparsers import MultiPartException, MultiPartParser

from scout.api.routes import SessionDep, SettingsDep
from scout.api.schemas import (
    JobOut,
    SourceDetailOut,
    SourceImportTextRequest,
    VersionCreateRequest,
)
from scout.ingestion import (
    UploadInput,
    create_source_job_from_text,
    create_source_job_from_upload,
    create_version_job_from_upload,
    detect_upload_format,
    get_job,
    retry_job,
    validate_idempotency_key,
    validate_kind,
    validate_metadata_raw,
    validate_source_uri_value,
    validate_title_value,
    validate_upload_data,
    validation_error,
)
from scout.limits import MAX_UPLOAD_FILE_BYTES
from scout.workspaces_service import append_source_version

router = APIRouter(prefix="/api/v1")

SOURCE_FIELDS = frozenset({"kind", "title", "source_uri", "metadata", "file"})
VERSION_FIELDS = frozenset({"title", "metadata", "file"})


def _validate_model(model: type[BaseModel], value: Any) -> Any:
    try:
        return model.model_validate(value)
    except ValidationError as exc:
        errors: list[dict[str, Any]] = []
        for error in exc.errors():
            entry = dict(error)
            loc = tuple(error.get("loc", ()))
            entry["loc"] = ("body", *loc)
            entry.pop("input", None)
            entry.pop("ctx", None)
            errors.append(entry)
        raise RequestValidationError(errors) from exc
    except (RecursionError, ValueError) as exc:
        raise RequestValidationError(
            [{"loc": ("body",), "type": "value_error", "msg": "Invalid value"}]
        ) from exc


def _content_type(request: Request) -> str:
    return request.headers.get("content-type", "").split(";", 1)[0].strip().lower()


async def _read_json_body(request: Request) -> Any:
    body = await request.body()
    try:
        return json.loads(body)
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError, ValueError) as exc:
        raise RequestValidationError(
            [{"loc": ("body",), "type": "json_invalid", "msg": "Invalid JSON"}]
        ) from exc


class _CompleteMultiPartParser(MultiPartParser):
    def __init__(
        self,
        headers: Headers,
        stream: AsyncGenerator[bytes, None],
        *,
        max_files: int | float = 1000,
        max_fields: int | float = 1000,
        max_part_size: int = 1024 * 1024,
    ) -> None:
        super().__init__(
            headers,
            stream,
            max_files=max_files,
            max_fields=max_fields,
            max_part_size=max_part_size,
        )
        self.completed = False

    def on_end(self) -> None:
        self.completed = True

    async def parse(self) -> FormData:
        form = await super().parse()
        if not self.completed:
            for _, value in form.multi_items():
                if isinstance(value, UploadFile):
                    await value.close()
            raise MultiPartException("Incomplete multipart body")
        return form


async def _parse_form(request: Request) -> list[tuple[str, Any]]:
    try:
        async with aclosing(request.stream()) as stream:
            parser = _CompleteMultiPartParser(
                request.headers,
                stream,
                max_files=2,
                max_fields=10,
                max_part_size=MAX_UPLOAD_FILE_BYTES + 1024,
            )
            form = await parser.parse()
    except (MultiPartException, ValueError, RuntimeError) as exc:
        raise validation_error("body", "value_error", "Invalid multipart request") from exc
    items = list(form.multi_items())
    names = [name for name, _ in items]
    if len(names) != len(set(names)):
        raise validation_error("body", "value_error", "Duplicate form field")
    return items


async def _parse_upload_fields(
    request: Request,
    allowed_fields: frozenset[str],
    *,
    title_required: bool,
) -> UploadInput:
    items = await _parse_form(request)
    fields: dict[str, Any] = {}
    for name, value in items:
        if name not in allowed_fields:
            raise validation_error("body", "extra_forbidden", "Invalid form field")
        fields[name] = value
    file_part = fields.get("file")
    if not isinstance(file_part, UploadFile):
        raise validation_error("body.file", "missing", "Field required")
    kind_raw = fields.get("kind")
    kind = validate_kind(kind_raw) if "kind" in allowed_fields else "vacancy"
    title = validate_title_value(fields.get("title"), required=title_required)
    source_uri = (
        validate_source_uri_value(fields.get("source_uri"))
        if "source_uri" in allowed_fields
        else None
    )
    metadata = validate_metadata_raw(fields.get("metadata"))
    file_format = detect_upload_format(file_part.filename)
    try:
        data = await file_part.read()
    finally:
        await file_part.close()
    validate_upload_data(data)
    return UploadInput(
        kind=kind,
        title=title,
        source_uri=source_uri,
        metadata=metadata,
        file_format=file_format,
        data=data,
    )


def _storage_and_sessionmaker(request: Request) -> tuple[Any, Any]:
    return request.app.state.storage, request.app.state.sessionmaker


def _index_config_snapshot(settings: SettingsDep) -> dict[str, Any]:
    from scout.indexing import config_snapshot_for_job, default_index_config

    return config_snapshot_for_job(default_index_config(settings))


@router.post("/spaces/{space_id}/sources", response_model=JobOut, status_code=202)
async def create_source_job_route(
    space_id: UUID,
    request: Request,
    settings: SettingsDep,
    session: SessionDep,
) -> JobOut:
    idempotency_key = validate_idempotency_key(request.headers.get("idempotency-key"))
    storage, sessionmaker = _storage_and_sessionmaker(request)
    content_type = _content_type(request)
    if content_type == "application/json":
        raw = await _read_json_body(request)
        payload = _validate_model(SourceImportTextRequest, raw)
        return await create_source_job_from_text(
            session,
            sessionmaker,
            storage,
            space_id,
            settings.owner_id,
            payload,
            idempotency_key,
            settings.job_max_attempts,
            _index_config_snapshot(settings),
        )
    if content_type == "multipart/form-data":
        upload = await _parse_upload_fields(
            request,
            SOURCE_FIELDS,
            title_required=True,
        )
        return await create_source_job_from_upload(
            session,
            sessionmaker,
            storage,
            space_id,
            settings.owner_id,
            upload,
            idempotency_key,
            settings.job_max_attempts,
            _index_config_snapshot(settings),
        )
    raise validation_error("body", "value_error", "Unsupported content type")


@router.post(
    "/spaces/{space_id}/sources/{source_id}/versions",
    response_model=None,
    status_code=201,
)
async def create_version_route(
    space_id: UUID,
    source_id: UUID,
    request: Request,
    response: Response,
    settings: SettingsDep,
    session: SessionDep,
) -> SourceDetailOut | JobOut:
    content_type = _content_type(request)
    if content_type == "application/json":
        raw = await _read_json_body(request)
        payload = _validate_model(VersionCreateRequest, raw)
        result = await append_source_version(
            session,
            space_id,
            source_id,
            settings.owner_id,
            payload,
            settings,
        )
        response.status_code = 201
        return result
    if content_type == "multipart/form-data":
        idempotency_key = validate_idempotency_key(request.headers.get("idempotency-key"))
        upload = await _parse_upload_fields(
            request,
            VERSION_FIELDS,
            title_required=False,
        )
        storage, sessionmaker = _storage_and_sessionmaker(request)
        result_job = await create_version_job_from_upload(
            session,
            sessionmaker,
            storage,
            space_id,
            source_id,
            settings.owner_id,
            upload,
            idempotency_key,
            settings.job_max_attempts,
            _index_config_snapshot(settings),
        )
        response.status_code = 202
        return result_job
    raise validation_error("body", "value_error", "Unsupported content type")


@router.get("/jobs/{job_id}", response_model=JobOut)
async def get_job_route(
    job_id: UUID,
    settings: SettingsDep,
    session: SessionDep,
) -> JobOut:
    return await get_job(session, job_id, settings.owner_id)


@router.post("/jobs/{job_id}/retry", response_model=JobOut, status_code=202)
async def retry_job_route(
    job_id: UUID,
    settings: SettingsDep,
    session: SessionDep,
) -> JobOut:
    return await retry_job(session, job_id, settings.owner_id)


__all__ = ["router"]
