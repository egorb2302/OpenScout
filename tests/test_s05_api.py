import asyncio
from uuid import UUID, uuid4

from sqlalchemy import select

from scout.corpus.ids import DEMO_WORKSPACE_ID
from scout.models import QuestionRun
from tests.s02_support import OWNER_A, OWNER_B, create_workspace
from tests.s05_support import ask_question, indexed_source, live_settings, run_run_steps, s05_app
from tests.support import asgi_client

VACANCY = "Commercial experience evaluating RAG pipelines is required. Python experience required."


async def test_questions_idempotency_replay_conflict_and_concurrency(
    test_url: str, tmp_path
) -> None:
    app = s05_app(test_url, OWNER_A, storage_dir=tmp_path / "storage")
    async with asgi_client(app) as client:
        space = await create_workspace(client, "S05 idempotency")
        await indexed_source(client, space["id"], kind="vacancy", title="Vacancy", content=VACANCY)
        body = {"question": "Where is commercial RAG evaluation required?"}
        first = await client.post(
            f"/api/v1/spaces/{space['id']}/questions",
            json=body,
            headers={"Idempotency-Key": "question-key-1"},
        )
        assert first.status_code == 202, first.text
        run_id = first.json()["run_id"]
        replay = await client.post(
            f"/api/v1/spaces/{space['id']}/questions",
            json=body,
            headers={"Idempotency-Key": "question-key-1"},
        )
        assert replay.status_code == 202
        assert replay.json()["run_id"] == run_id
        assert replay.json()["status"] == "queued"
        changed = await client.post(
            f"/api/v1/spaces/{space['id']}/questions",
            json={"question": "Where is Python experience required?"},
            headers={"Idempotency-Key": "question-key-1"},
        )
        assert changed.status_code == 409
        assert changed.json()["code"] == "idempotency_conflict"
        assert changed.json()["retryable"] is False
        assert "question-key-1" not in changed.text
        raw_key = "secret-key-should-not-be-stored"
        concurrent_body = {"question": "Where is RAG experience required?"}
        results = await asyncio.gather(
            client.post(
                f"/api/v1/spaces/{space['id']}/questions",
                json=concurrent_body,
                headers={"Idempotency-Key": raw_key},
            ),
            client.post(
                f"/api/v1/spaces/{space['id']}/questions",
                json=concurrent_body,
                headers={"Idempotency-Key": raw_key},
            ),
        )
        assert [resp.status_code for resp in results] == [202, 202]
        assert results[0].json()["run_id"] == results[1].json()["run_id"]
        other_key = await client.post(
            f"/api/v1/spaces/{space['id']}/questions",
            json=concurrent_body,
            headers={"Idempotency-Key": "different-key"},
        )
        assert other_key.status_code == 202
        assert other_key.json()["run_id"] != results[0].json()["run_id"]
        async with app.state.sessionmaker() as session:
            runs = list((await session.execute(select(QuestionRun))).scalars().all())
            assert len(runs) == 3
            assert all(raw_key not in (run.dedup_key or "") for run in runs)
            assert all(len(run.dedup_key) == 64 for run in runs)
            assert any(run.id == UUID(run_id) for run in runs)
        assert await run_run_steps(app, steps=5) == ["ready"] * 3
    await app.state.engine.dispose()


async def test_question_validation_headers_access_and_archived_source(
    test_url: str, tmp_path
) -> None:
    app = s05_app(test_url, OWNER_A, storage_dir=tmp_path / "storage")
    async with asgi_client(app) as client:
        space = await create_workspace(client, "S05 validation")
        source = await indexed_source(
            client, space["id"], kind="vacancy", title="Vacancy", content=VACANCY
        )
        url = f"/api/v1/spaces/{space['id']}/questions"
        invalid_headers = [
            {},
            {"Idempotency-Key": ""},
            {"Idempotency-Key": "bad key"},
            {"Idempotency-Key": "a" * 129},
        ]
        for headers in invalid_headers:
            response = await client.post(url, json={"question": "Q?"}, headers=headers)
            assert response.status_code == 422, (headers, response.text)
            assert response.json()["code"] == "validation_error"
        for body in (
            {"question": ""},
            {"question": "   "},
            {"question": "x" * 2001},
            {"question": "Q?", "extra": 1},
            {"question": "Q?", "top_k": 0},
            {"question": "Q?", "top_k": 6},
            {"question": "Q?", "top_k": True},
            {"question": "Q?", "top_k": None},
            {"question": "Q?", "source_ids": []},
            {"question": "Q?", "source_ids": [str(uuid4())] * 51},
            {"question": "Q?", "source_ids": [source["id"], source["id"]]},
            {"question": "Q?", "kinds": []},
            {"question": "Q?", "kinds": ["vacancy", "vacancy"]},
            {"question": "Q?", "kinds": ["bad"]},
        ):
            response = await client.post(url, json=body, headers={"Idempotency-Key": "valid"})
            assert response.status_code == 422, (body, response.text)
            assert response.json()["code"] == "validation_error"
        deep = await client.post(
            url,
            content="[" * 2000 + "]" * 2000,
            headers={"Content-Type": "application/json", "Idempotency-Key": "deep"},
        )
        assert deep.status_code == 422
        assert deep.json()["code"] == "validation_error"
        unknown_source = await ask_question(
            client, space["id"], "Q?", "unknown-src", source_ids=[str(uuid4())]
        )
        assert unknown_source.status_code == 404
        assert unknown_source.json()["code"] == "source_not_found"
        deleted_source = await indexed_source(
            client, space["id"], kind="note", title="To delete", content="Deleted notes."
        )
        deleted = await client.delete(
            f"/api/v1/spaces/{space['id']}/sources/{deleted_source['id']}"
        )
        assert deleted.status_code == 200
        deleted_filter = await ask_question(
            client, space["id"], "Q?", "deleted-src", source_ids=[deleted.json()["source_id"]]
        )
        assert deleted_filter.status_code == 404
        assert deleted_filter.json()["code"] == "source_deleted"

        archived = await client.patch(
            f"/api/v1/spaces/{space['id']}/sources/{source['id']}",
            json={"archived": True},
        )
        assert archived.status_code == 200
        archived_created = await ask_question(
            client,
            space["id"],
            "Where is commercial RAG evaluation required?",
            "archived-q",
            source_ids=[source["id"]],
        )
        assert archived_created.status_code == 202, archived_created.text
        assert archived_created.json()["status"] == "queued"
        assert await run_run_steps(app) == ["ready"]
        run_id = archived_created.json()["run_id"]
        archived_run = (await client.get(f"/api/v1/runs/{run_id}")).json()
        assert archived_run["outcome"] == "insufficient_evidence"
        assert archived_run["claims"] == []
        assert archived_run["coverage"]["skipped"]["archived"] == 1
        assert archived_run["coverage"]["matched_sources"] == 1
        assert archived_run["evidence_lost"] is False

        foreign_app = s05_app(test_url, OWNER_B, storage_dir=tmp_path / "storage-b")
        async with asgi_client(foreign_app) as foreign_client:
            foreign_workspace = await foreign_client.post(
                url, json={"question": "Q?"}, headers={"Idempotency-Key": "foreign"}
            )
            assert foreign_workspace.status_code == 404
            assert foreign_workspace.json()["code"] == "workspace_not_found"
            foreign_run = await foreign_client.get(f"/api/v1/runs/{run_id}")
            assert foreign_run.status_code == 404
            assert foreign_run.json()["code"] == "run_not_found"
        unknown_run = await client.get(f"/api/v1/runs/{uuid4()}")
        assert unknown_run.status_code == 404
        assert unknown_run.json()["code"] == "run_not_found"
        demo = await client.post(
            f"/api/v1/spaces/{DEMO_WORKSPACE_ID}/questions",
            json={"question": "Q?"},
            headers={"Idempotency-Key": "demo-key"},
        )
        assert demo.status_code == 403
        assert demo.json()["code"] == "demo_workspace_read_only"
    await app.state.engine.dispose()


async def test_question_replay_before_model_checks_and_live_cost_policy(
    test_url: str, tmp_path
) -> None:
    live_kwargs = live_settings(test_url, "https://model.example.invalid")
    app = s05_app(test_url, OWNER_A, storage_dir=tmp_path / "live", **live_kwargs)
    async with asgi_client(app) as client:
        space = await create_workspace(client, "S05 replay availability")
        await indexed_source(client, space["id"], kind="vacancy", title="Vacancy", content=VACANCY)
        created = await ask_question(
            client, space["id"], "Where is commercial RAG evaluation required?", "live-replay-key"
        )
        assert created.status_code == 202
        run_id = created.json()["run_id"]
        from tests.s05_support import FakeAnswerModel, fake_factory, provider_result

        candidate_run = created.json()
        chunk_id = candidate_run["candidate_ids"]
        assert chunk_id == []
        outcomes = await run_run_steps(
            app,
            answer_model_factory=fake_factory(
                FakeAnswerModel(
                    [
                        provider_result(
                            {
                                "outcome": "insufficient_evidence",
                                "claims": [],
                                "missing_evidence": ["No commercial RAG evidence."],
                            }
                        )
                    ]
                )
            ),
        )
        assert outcomes == ["ready"]
        saved = (await client.get(f"/api/v1/runs/{run_id}")).json()
        assert saved["outcome"] == "insufficient_evidence"

    unconfigured = s05_app(test_url, OWNER_A, storage_dir=tmp_path / "unconfigured", mode="live")
    async with asgi_client(unconfigured) as client:
        replay = await client.post(
            f"/api/v1/spaces/{space['id']}/questions",
            json={"question": "Where is commercial RAG evaluation required?"},
            headers={"Idempotency-Key": "live-replay-key"},
        )
        assert replay.status_code == 202, replay.text
        assert replay.json()["run_id"] == run_id
        assert replay.json()["status"] == "ready"
        stored = await client.get(f"/api/v1/runs/{run_id}")
        assert stored.status_code == 200
        assert stored.json()["outcome"] == "insufficient_evidence"
        new_request = await ask_question(
            client, space["id"], "Where is Python experience required?", "new-live-no-model"
        )
        assert new_request.status_code == 503
        assert new_request.json()["code"] == "model_unavailable"
        assert new_request.json()["retryable"] is True

    incomplete_policy = s05_app(
        test_url,
        OWNER_A,
        storage_dir=tmp_path / "incomplete",
        **{
            **live_kwargs,
            "live_model_max_cost_usd": 1.0,
            "live_model_input_cost_per_mtok": 1.0,
        },
    )
    async with asgi_client(incomplete_policy) as client:
        blocked = await ask_question(
            client, space["id"], "Where is Python required?", "incomplete-policy"
        )
        assert blocked.status_code == 503
        assert blocked.json()["code"] == "model_cost_limit_unverifiable"
        assert blocked.json()["retryable"] is False
    await app.state.engine.dispose()
    await unconfigured.state.engine.dispose()
    await incomplete_policy.state.engine.dispose()
