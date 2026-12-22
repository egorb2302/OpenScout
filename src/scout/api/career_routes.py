import json
import logging
import time
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Query, Request, Response

from scout.api.jobs_routes import _read_json_body, _validate_model
from scout.api.routes import SessionDep, SettingsDep
from scout.api.schemas import (
    CareerReportListOut,
    CareerReportOut,
    CareerReportRequest,
    RequirementOut,
    RequirementPatchRequest,
    SkillDetailOut,
)
from scout.career import (
    create_career_report,
    get_career_export,
    get_career_report,
    get_skill_detail,
    list_career_reports,
    patch_requirement,
)
from scout.db import consistent_read_transaction
from scout.ingestion import validate_idempotency_key
from scout.limits import MAX_QUERY_OFFSET

logger = logging.getLogger("scout.career")
router = APIRouter(prefix="/api/v1")


def _log(event: str, **fields: Any) -> None:
    logger.info(
        "%s",
        json.dumps({"event": event, **fields}, ensure_ascii=False, separators=(",", ":")),
    )


@router.post(
    "/spaces/{space_id}/career-reports",
    response_model=CareerReportOut,
    status_code=201,
)
async def create_career_report_route(
    space_id: UUID,
    request: Request,
    settings: SettingsDep,
    session: SessionDep,
) -> dict[str, Any]:
    started = time.perf_counter()
    client_key = validate_idempotency_key(request.headers.get("idempotency-key"))
    raw = await _read_json_body(request)
    payload = _validate_model(CareerReportRequest, raw)
    provided_fields = payload.model_dump(exclude_unset=True, mode="json")
    result = await create_career_report(
        session,
        settings,
        workspace_id=space_id,
        owner_id=settings.owner_id,
        client_key=client_key,
        payload=payload,
        provided_fields=provided_fields,
    )
    sample = result.get("sample") or {}
    _log(
        "career_report_created",
        workspace_id=str(space_id),
        report_id=str(result["report_id"]),
        matched_sources=int(sample.get("matched_sources", 0)),
        unique_documents=int(sample.get("matched_unique_documents", 0)),
        valid_unique_vacancies=int(sample.get("valid_unique_vacancies", 0)),
        duration_ms=round((time.perf_counter() - started) * 1000.0, 3),
    )
    return result


@router.get("/spaces/{space_id}/career-reports", response_model=CareerReportListOut)
async def list_career_reports_route(
    space_id: UUID,
    settings: SettingsDep,
    session: SessionDep,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0, le=MAX_QUERY_OFFSET)] = 0,
) -> dict[str, Any]:
    async with consistent_read_transaction(session):
        return await list_career_reports(
            session,
            space_id,
            settings.owner_id,
            limit,
            offset,
        )


@router.get("/reports/{report_id}", response_model=CareerReportOut)
async def get_career_report_route(
    report_id: UUID,
    settings: SettingsDep,
    session: SessionDep,
) -> dict[str, Any]:
    async with consistent_read_transaction(session):
        return await get_career_report(session, report_id, settings.owner_id)


@router.get(
    "/reports/{report_id}/skills/{skill_id}",
    response_model=SkillDetailOut,
)
async def get_skill_detail_route(
    report_id: UUID,
    skill_id: str,
    settings: SettingsDep,
    session: SessionDep,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0, le=MAX_QUERY_OFFSET)] = 0,
) -> dict[str, Any]:
    async with consistent_read_transaction(session):
        return await get_skill_detail(
            session,
            report_id,
            skill_id,
            settings.owner_id,
            limit,
            offset,
        )


@router.get("/reports/{report_id}/export")
async def export_career_report_route(
    report_id: UUID,
    settings: SettingsDep,
    session: SessionDep,
) -> Response:
    started = time.perf_counter()
    async with consistent_read_transaction(session):
        markdown = await get_career_export(session, report_id, settings.owner_id)
    _log(
        "career_report_exported",
        report_id=str(report_id),
        bytes=len(markdown.encode("utf-8")),
        duration_ms=round((time.perf_counter() - started) * 1000.0, 3),
    )
    return Response(content=markdown, media_type="text/markdown")


@router.patch("/requirements/{requirement_id}", response_model=RequirementOut)
async def patch_requirement_route(
    requirement_id: UUID,
    request: Request,
    settings: SettingsDep,
    session: SessionDep,
) -> dict[str, Any]:
    started = time.perf_counter()
    raw = await _read_json_body(request)
    payload = _validate_model(RequirementPatchRequest, raw)
    result = await patch_requirement(
        session,
        requirement_id,
        settings.owner_id,
        payload.reviewer_value,
        payload.expected_version,
        payload.expected_global_version,
    )
    _log(
        "requirement_override_updated",
        requirement_id=str(requirement_id),
        report_id=str(result["report_id"]),
        expected_version=int(result["expected_version"]),
        duration_ms=round((time.perf_counter() - started) * 1000.0, 3),
    )
    return result
