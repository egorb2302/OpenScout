from typing import Any

import pytest

from tests.s02_support import OWNER_A, create_workspace, import_source
from tests.s07_support import create_report, s07_app
from tests.support import asgi_client


async def _vacancy(client: Any, space_id: str, index: int) -> dict[str, Any]:
    return await import_source(
        client,
        space_id,
        kind="vacancy",
        title=f"Limit vacancy {index}",
        content=(
            f"Limit Co {index} is hiring a Role{index} Engineer for services.\n\n"
            "Work mode: remote. Posted: 2026-11-01.\n\n"
            "Requirements (required):\n"
            f"- Python engineering experience {index}.\n"
        ),
        metadata={"language": "en"},
    )


async def test_scan_and_result_limits_are_independent(
    test_url: str, tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = s07_app(test_url, OWNER_A, storage_dir=tmp_path / "storage")
    async with asgi_client(app) as client:
        space = await create_workspace(client, "S07 limits")
        for index in range(3):
            await _vacancy(client, space["id"], index)
        url = f"/api/v1/spaces/{space['id']}/career-reports"
        monkeypatch.setattr("scout.career.MAX_CAREER_SCAN_VERSIONS", 2)
        scan = await client.post(
            url,
            json={"direction": "backend"},
            headers={"Idempotency-Key": "limit-scan-1"},
        )
        assert scan.status_code == 422
        assert scan.json()["code"] == "report_scan_limit_exceeded"
        listing = await client.get(f"/api/v1/spaces/{space['id']}/career-reports")
        assert listing.json()["pagination"]["total"] == 0
        monkeypatch.setattr("scout.career.MAX_CAREER_SCAN_VERSIONS", 2000)
        monkeypatch.setattr("scout.career.MAX_CAREER_REPORT_UNIQUE_DOCUMENTS", 2)
        monkeypatch.setattr("scout.career.MAX_CAREER_REPORT_MATCHED_VERSIONS", 5)
        result = await client.post(
            url,
            json={},
            headers={"Idempotency-Key": "limit-result-1"},
        )
        assert result.status_code == 422
        assert result.json()["code"] == "report_limit_exceeded"
        monkeypatch.setattr("scout.career.MAX_CAREER_REPORT_UNIQUE_DOCUMENTS", 1)
        narrow = await client.post(
            url,
            json={"direction": "Role0"},
            headers={"Idempotency-Key": "limit-narrow-1"},
        )
        assert narrow.status_code == 201, narrow.text
        assert narrow.json()["sample"]["valid_unique_vacancies"] == 1
        monkeypatch.setattr("scout.career.MAX_CAREER_REPORT_MATCHED_VERSIONS", 0)
        monkeypatch.setattr("scout.career.MAX_CAREER_REPORT_UNIQUE_DOCUMENTS", 300)
        empty = await client.post(
            url,
            json={"direction": "no-such-direction"},
            headers={"Idempotency-Key": "limit-empty-1"},
        )
        assert empty.status_code == 201, empty.text
        assert empty.json()["sample"]["valid_unique_vacancies"] == 0
    await app.state.engine.dispose()


async def test_no_external_http_calls_during_report_creation(
    test_url: str, tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import scout.rag as rag

    def forbidden(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("external call attempted")

    monkeypatch.setattr(rag.LiveChatCompletionsModel, "generate", forbidden)
    app = s07_app(test_url, OWNER_A, storage_dir=tmp_path / "storage")
    async with asgi_client(app) as client:
        space = await create_workspace(client, "S07 offline")
        await _vacancy(client, space["id"], 0)
        report = await create_report(client, space["id"], "offline-1")
        assert report["sample"]["valid_unique_vacancies"] == 1
    await app.state.engine.dispose()
