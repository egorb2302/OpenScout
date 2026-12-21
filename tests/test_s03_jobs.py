from scout.corpus.text import normalize_text
from tests.s02_support import OWNER_A, app_for, create_workspace
from tests.s03_support import (
    build_pdf,
    run_worker_steps,
    upload_source_file,
)
from tests.support import asgi_client


async def test_text_paste_job_is_processed_and_published(test_url: str, tmp_path) -> None:
    app = app_for(test_url, OWNER_A, storage_dir=tmp_path / "storage")
    async with asgi_client(app) as client:
        space = await create_workspace(client, "S03 space")
        response = await client.post(
            f"/api/v1/spaces/{space['id']}/sources",
            json={
                "kind": "vacancy",
                "title": "Pasted vacancy",
                "content": "Line one  \r\n\r\nLine two",
                "metadata": {"language": "en"},
            },
            headers={"Idempotency-Key": "paste-key-1"},
        )
        assert response.status_code == 202, response.text
        payload = response.json()
        assert payload["stage"] == "queued"
        assert payload["attempt"] == 0
        job_id = payload["job_id"]
        source_id = payload["source_id"]

        listed_pending = await client.get(f"/api/v1/spaces/{space['id']}/sources")
        listed_item = next(
            item for item in listed_pending.json()["items"] if item["id"] == source_id
        )
        assert listed_item["latest_job"]["job_id"] == job_id
        assert listed_item["latest_job"]["stage"] == "queued"
        pending_source = await client.get(f"/api/v1/spaces/{space['id']}/sources/{source_id}")
        assert pending_source.status_code == 200
        pending = pending_source.json()
        assert pending["current_version_id"] is None
        assert pending["current_content"] is None
        assert pending["latest_job"]["job_id"] == job_id
        assert pending["latest_job"]["stage"] == "queued"
        assert pending["versions_total"] == 0

        outcomes = await run_worker_steps(app)
        assert outcomes == ["ready"]

        job_response = await client.get(f"/api/v1/jobs/{job_id}")
        assert job_response.status_code == 200
        job = job_response.json()
        assert job["stage"] == "ready"
        assert job["attempt"] == 1
        assert job["error_code"] is None
        assert job["page_count"] == 1
        assert job["result_version_id"] is not None
        assert job["reason"] is None
        assert job["retryable"] is False

        detail_response = await client.get(f"/api/v1/spaces/{space['id']}/sources/{source_id}")
        detail = detail_response.json()
        assert detail["current_version_id"] == job["result_version_id"]
        assert detail["current_content"] == normalize_text("Line one  \r\n\r\nLine two")
        assert detail["versions_total"] == 1
        version = detail["current_version"]
        assert version["revision"] == 1
        assert version["parser_rev"] == "plain-v1"
        assert version["page_count"] == 1
        assert version["page_map"]["schema"] == "scout-page-map-v1"
        assert version["page_map"]["pages"][0]["char_end"] == len(detail["current_content"])
        assert version["metadata"] == {"language": "en"}
        assert detail["latest_job"]["stage"] == "ready"

    await app.state.engine.dispose()


async def test_pdf_upload_job_page_map(test_url: str, tmp_path) -> None:
    app = app_for(test_url, OWNER_A, storage_dir=tmp_path / "storage")
    async with asgi_client(app) as client:
        space = await create_workspace(client, "PDF space")
        pdf = build_pdf(["First page line one\nFirst page line two", "Second page"])
        response = await upload_source_file(
            client,
            space["id"],
            filename="secret-file-name.pdf",
            data=pdf,
            title="Pdf vacancy",
            idempotency_key="pdf-key-1",
        )
        assert response.status_code == 202, response.text
        payload = response.json()
        outcomes = await run_worker_steps(app)
        assert outcomes == ["ready"]
        detail_response = await client.get(
            f"/api/v1/spaces/{space['id']}/sources/{payload['source_id']}"
        )
        detail = detail_response.json()
        version = detail["current_version"]
        assert version["parser_rev"] == "pdf-v1"
        assert version["page_count"] == 2
        assert [p["page"] for p in version["page_map"]["pages"]] == [1, 2]
        assert version["page_map"]["pages"][0]["char_start"] == 0
        assert (
            version["page_map"]["pages"][0]["char_end"]
            == version["page_map"]["pages"][1]["char_start"]
        )
        assert version["page_map"]["pages"][1]["char_end"] == len(detail["current_content"])
        assert "First page line one" in detail["current_content"]
        assert "Second page" in detail["current_content"]
        job = (await client.get(f"/api/v1/jobs/{payload['job_id']}")).json()
        assert job["stage"] == "ready"
        assert job["page_count"] == 2
        assert "secret-file-name" not in detail_response.text
        assert "secret-file-name" not in job_response_text(job)

    await app.state.engine.dispose()


def job_response_text(job: dict) -> str:
    return str(job)
