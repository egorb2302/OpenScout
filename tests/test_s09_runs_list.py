import asyncio
import logging
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

from scout.corpus.ids import DEMO_WORKSPACE_ID
from scout.rag import ModelCallError
from tests.s02_support import OWNER_A, OWNER_B, create_workspace
from tests.s05_support import (
    FakeAnswerModel,
    ask_question,
    fake_factory,
    indexed_source,
    run_run_steps,
    s05_app,
)
from tests.support import asgi_client, execute_test_sql_params

VACANCY = "Commercial experience evaluating RAG pipelines is required. Python experience required."
ALLOWED_ITEM_KEYS = {
    "run_id",
    "workspace_id",
    "status",
    "outcome",
    "evidence_lost",
    "error_code",
    "reason",
    "retryable",
    "provider",
    "simulated",
    "model_id",
    "question",
    "filters",
    "top_k",
    "strategy",
    "reranker",
    "corpus_revision",
    "usage",
    "coverage",
    "model_call_count",
    "validation_attempts",
    "verification",
    "created_at",
    "updated_at",
    "completed_at",
}
FORBIDDEN_ITEM_KEYS = {
    "claims",
    "citations",
    "candidate_ids",
    "error_details",
    "calls",
    "retrieval_config",
}


async def test_runs_list_isolation_order_pagination_and_errors(
    test_url: str, main_url: str, tmp_path: Path, caplog: Any
) -> None:
    app = s05_app(test_url, OWNER_A, storage_dir=tmp_path / "storage")
    async with asgi_client(app) as client:
        space = await create_workspace(client, "S09 runs")
        empty_space = await create_workspace(client, "S09 empty")
        source = await indexed_source(
            client, space["id"], kind="vacancy", title="Vacancy", content=VACANCY
        )
        empty_list = await client.get(f"/api/v1/spaces/{empty_space['id']}/runs")
        assert empty_list.status_code == 200
        assert empty_list.json() == {
            "items": [],
            "pagination": {"limit": 50, "offset": 0, "total": 0},
        }

        created: list[dict[str, Any]] = []
        questions = [
            "question-secret-alpha about RAG",
            "question-secret-beta about Python",
            "question-secret-gamma about pipelines",
            "question-secret-delta about experience",
        ]
        for index, question in enumerate(questions):
            response = await ask_question(client, space["id"], question, f"runs-key-{index}")
            assert response.status_code == 202, response.text
            created.append(response.json())
        other_space = await create_workspace(client, "S09 other runs")
        other = await ask_question(client, other_space["id"], "other space question", "other-key")
        assert other.status_code == 202

        timestamps = {
            created[0]["run_id"]: "2026-01-01T00:00:00Z",
            created[1]["run_id"]: "2026-01-03T00:00:00Z",
            created[2]["run_id"]: "2026-01-02T00:00:00Z",
            created[3]["run_id"]: "2026-01-02T00:00:00Z",
        }
        for run_id, stamp in timestamps.items():
            execute_test_sql_params(
                test_url,
                main_url,
                "UPDATE question_runs SET created_at = CAST(:stamp AS timestamptz) WHERE id = :id",
                {"stamp": stamp, "id": UUID(run_id)},
            )

        caplog.set_level(logging.INFO)
        caplog.clear()
        listed = await client.get(f"/api/v1/spaces/{space['id']}/runs")
        assert listed.status_code == 200, listed.text
        body = listed.json()
        assert body["pagination"] == {"limit": 50, "offset": 0, "total": 4}
        ids = [item["run_id"] for item in body["items"]]
        expected_order = [
            created[1]["run_id"],
            max(created[2]["run_id"], created[3]["run_id"]),
            min(created[2]["run_id"], created[3]["run_id"]),
            created[0]["run_id"],
        ]
        assert ids == expected_order
        for item in body["items"]:
            assert set(item.keys()) == ALLOWED_ITEM_KEYS
            assert not (set(item.keys()) & FORBIDDEN_ITEM_KEYS)
            assert item["workspace_id"] == space["id"]
            assert item["simulated"] is True
            assert item["provider"] == "reference"
            assert item["strategy"] in {"vector", "lexical", "hybrid"}
            assert item["reranker"] in {"none", "local-coverage-v1"}
            assert item["status"] in {"queued", "retrieving", "answering", "ready", "failed"}
            assert item["question"].strip()
        assert other.json()["run_id"] not in ids
        assert "question-secret" not in caplog.text
        assert source["id"] not in caplog.text

        page = await client.get(f"/api/v1/spaces/{space['id']}/runs?limit=2&offset=1")
        assert page.status_code == 200
        assert page.json()["pagination"] == {"limit": 2, "offset": 1, "total": 4}
        assert [item["run_id"] for item in page.json()["items"]] == expected_order[1:3]
        last_page = await client.get(f"/api/v1/spaces/{space['id']}/runs?limit=2&offset=3")
        assert [item["run_id"] for item in last_page.json()["items"]] == [expected_order[3]]

        for query in ("limit=0", "limit=101", "offset=-1", "offset=2147483648"):
            bad = await client.get(f"/api/v1/spaces/{space['id']}/runs?{query}")
            assert bad.status_code == 422, query
            assert bad.json()["code"] == "validation_error"

        demo = await client.get(f"/api/v1/spaces/{DEMO_WORKSPACE_ID}/runs")
        assert demo.status_code == 403
        assert demo.json()["code"] == "demo_workspace_read_only"
        assert demo.json()["retryable"] is False
        assert demo.json()["request_id"]

        unknown = await client.get(f"/api/v1/spaces/{uuid4()}/runs")
        assert unknown.status_code == 404
        assert unknown.json()["code"] == "workspace_not_found"

        archived = await client.patch(
            f"/api/v1/spaces/{space['id']}/sources/{source['id']}",
            json={"archived": True},
        )
        assert archived.status_code == 200
        after_archive = await client.get(f"/api/v1/spaces/{space['id']}/runs")
        assert after_archive.status_code == 200
        assert after_archive.json()["pagination"]["total"] == 4

    foreign_app = s05_app(test_url, OWNER_B, storage_dir=tmp_path / "storage-b")
    async with asgi_client(foreign_app) as foreign_client:
        foreign = await foreign_client.get(f"/api/v1/spaces/{space['id']}/runs")
        assert foreign.status_code == 404
        assert foreign.json()["code"] == "workspace_not_found"
        foreign_other = await foreign_client.get(f"/api/v1/spaces/{other_space['id']}/runs")
        assert foreign_other.status_code == 404
        assert foreign_other.json()["code"] == "workspace_not_found"


async def test_runs_list_matches_detail_usage_verification_and_loss(
    test_url: str, tmp_path: Path
) -> None:
    app = s05_app(test_url, OWNER_A, storage_dir=tmp_path / "storage")
    async with asgi_client(app) as client:
        space = await create_workspace(client, "S09 detail")
        source = await indexed_source(
            client, space["id"], kind="vacancy", title="Vacancy", content=VACANCY
        )
        response = await ask_question(
            client, space["id"], "Where is commercial RAG evaluation required?", "detail-key"
        )
        assert response.status_code == 202
        assert await run_run_steps(app, steps=5) == ["ready"]
        run_id = response.json()["run_id"]
        detail_before = (await client.get(f"/api/v1/runs/{run_id}")).json()
        assert detail_before["status"] == "ready"
        assert detail_before["verification"]["citations_live"] >= 0
        listed = (await client.get(f"/api/v1/spaces/{space['id']}/runs")).json()
        item = listed["items"][0]
        for key in (
            "run_id",
            "workspace_id",
            "status",
            "outcome",
            "evidence_lost",
            "error_code",
            "reason",
            "retryable",
            "provider",
            "simulated",
            "model_id",
            "question",
            "filters",
            "top_k",
            "strategy",
            "reranker",
            "corpus_revision",
            "usage",
            "coverage",
            "model_call_count",
            "validation_attempts",
            "verification",
            "created_at",
            "updated_at",
            "completed_at",
        ):
            assert item[key] == detail_before[key], key
        assert item["usage"]["cost_estimate"] == 0.0
        assert item["usage"]["provider"] == "reference"

        deleted = await client.delete(f"/api/v1/spaces/{space['id']}/sources/{source['id']}")
        assert deleted.status_code == 200
        detail_after = (await client.get(f"/api/v1/runs/{run_id}")).json()
        listed_after = (await client.get(f"/api/v1/spaces/{space['id']}/runs")).json()
        item_after = listed_after["items"][0]
        assert item_after["evidence_lost"] == detail_after["evidence_lost"]
        assert item_after["verification"] == detail_after["verification"]
        assert item_after["verification"]["status"] in {"lost", "no_citations", "partially_lost"}
        assert item_after["verification"]["citations_live"] == 0
        assert item_after["usage"] == detail_after["usage"]


async def test_runs_list_failed_run_and_repeatable_read_snapshot(
    test_url: str, tmp_path: Path, monkeypatch: Any
) -> None:
    app = s05_app(test_url, OWNER_A, storage_dir=tmp_path / "storage")
    async with asgi_client(app) as client:
        space = await create_workspace(client, "S09 failed")
        await indexed_source(client, space["id"], kind="vacancy", title="Vacancy", content=VACANCY)
        created = await ask_question(client, space["id"], "Where is RAG required?", "failed-key")
        assert created.status_code == 202
        outcomes = await run_run_steps(
            app,
            steps=5,
            answer_model_factory=fake_factory(
                FakeAnswerModel([ModelCallError("model_unavailable")])
            ),
        )
        assert outcomes == ["failed"]
        listed = (await client.get(f"/api/v1/spaces/{space['id']}/runs")).json()
        item = listed["items"][0]
        assert item["status"] == "failed"
        assert item["error_code"] == "model_unavailable"
        assert item["reason"] == "The answer model is not available"
        assert item["retryable"] is True
        assert item["outcome"] is None
        assert item["verification"]["status"] == "not_available"
        assert item["completed_at"] is not None

        snapshot_space = await create_workspace(client, "S09 snapshot")
        first_run = await ask_question(
            client, snapshot_space["id"], "first snapshot question", "snap-1"
        )
        assert first_run.status_code == 202
        from scout.workspaces_service import _require_personal_workspace as original_require

        entered = asyncio.Event()
        release = asyncio.Event()

        async def paused_require(
            session: Any, workspace_id: UUID, owner_id: UUID, **kwargs: Any
        ) -> Any:
            result = await original_require(session, workspace_id, owner_id, **kwargs)
            if not entered.is_set():
                entered.set()
                await release.wait()
            return result

        monkeypatch.setattr("scout.workspaces_service._require_personal_workspace", paused_require)
        list_task = asyncio.create_task(client.get(f"/api/v1/spaces/{snapshot_space['id']}/runs"))
        await asyncio.wait_for(entered.wait(), timeout=5)
        async with asgi_client(app) as parallel_client:
            second_run = await parallel_client.post(
                f"/api/v1/spaces/{snapshot_space['id']}/questions",
                json={"question": "second snapshot question"},
                headers={"Idempotency-Key": "snap-2"},
            )
            assert second_run.status_code == 202, second_run.text
        release.set()
        snapshot_response = await list_task
        assert snapshot_response.status_code == 200
        snapshot_body = snapshot_response.json()
        assert snapshot_body["pagination"]["total"] == 1
        assert [item["run_id"] for item in snapshot_body["items"]] == [first_run.json()["run_id"]]

        monkeypatch.setattr(
            "scout.workspaces_service._require_personal_workspace", original_require
        )
        fresh = await client.get(f"/api/v1/spaces/{snapshot_space['id']}/runs")
        assert fresh.json()["pagination"]["total"] == 2
        assert {item["run_id"] for item in fresh.json()["items"]} == {
            first_run.json()["run_id"],
            second_run.json()["run_id"],
        }
