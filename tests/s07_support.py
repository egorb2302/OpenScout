from typing import Any

from fastapi import FastAPI

from tests.s02_support import OWNER_A
from tests.s05_support import indexed_source, s05_app


def s07_app(test_url: str, owner_id: Any = OWNER_A, **kwargs: Any) -> FastAPI:
    return s05_app(test_url, owner_id, **kwargs)


async def create_report(
    client: Any,
    space_id: str,
    key: str = "s07-report-1",
    **body: Any,
) -> dict[str, Any]:
    response = await client.post(
        f"/api/v1/spaces/{space_id}/career-reports",
        json=body,
        headers={"Idempotency-Key": key},
    )
    assert response.status_code == 201, response.text
    return response.json()


async def get_report(client: Any, report_id: str) -> dict[str, Any]:
    response = await client.get(f"/api/v1/reports/{report_id}")
    assert response.status_code == 200, response.text
    return response.json()


async def patch_requirement(
    client: Any,
    requirement_id: str,
    reviewer_value: str,
    expected_version: int,
    expected_global_version: int | None,
) -> Any:
    return await client.patch(
        f"/api/v1/requirements/{requirement_id}",
        json={
            "reviewer_value": reviewer_value,
            "expected_version": expected_version,
            "expected_global_version": expected_global_version,
        },
    )


__all__ = ["create_report", "get_report", "indexed_source", "patch_requirement", "s07_app"]
