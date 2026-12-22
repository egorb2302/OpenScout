from tests.s02_support import OWNER_A, create_workspace
from tests.s05_support import ask_question, indexed_source, run_run_steps, s05_app
from tests.support import asgi_client

RU_VACANCY = (
    "# Requirements\n\n"
    "Commercial experience evaluating RAG pipelines is required. "
    "Python engineering experience is required.\n\n"
    "# Notes\n\n"
    "The team builds search systems for documents."
)
RESUME = (
    "# Experience\n\n"
    "I built a Python backend and a document search project. "
    "I completed an introductory RAG course and worked with TypeScript."
)


async def test_s05_search_and_reference_question_smoke(test_url: str, tmp_path) -> None:
    app = s05_app(test_url, OWNER_A, storage_dir=tmp_path / "storage")
    async with asgi_client(app) as client:
        space = await create_workspace(client, "S05 smoke")
        space_id = space["id"]
        vacancy = await indexed_source(
            client, space_id, kind="vacancy", title="RU vacancy", content=RU_VACANCY
        )
        resume = await indexed_source(
            client, space_id, kind="resume", title="Resume", content=RESUME
        )
        search = await client.post(
            f"/api/v1/spaces/{space_id}/search",
            json={"query": "RAG pipelines evaluation", "limit": 5},
        )
        assert search.status_code == 200, search.text
        body = search.json()
        assert body["vector_space"]["dimension"] == 384
        assert body["candidates"], body
        top = body["candidates"][0]
        assert top["source_id"] in {vacancy["id"], resume["id"]}
        assert top["quote"] in {RU_VACANCY, RESUME} or top["quote"]
        passage = await client.get(
            f"/api/v1/versions/{top['version_id']}/passages/{top['chunk_id']}"
        )
        assert passage.status_code == 200, passage.text
        pbody = passage.json()
        assert pbody["chunk"]["quote"] == top["quote"]
        created = await ask_question(
            client,
            space_id,
            "Where is commercial RAG pipeline evaluation experience required?",
            "s05-smoke-q1",
        )
        assert created.status_code == 202, created.text
        run_id = created.json()["run_id"]
        assert created.json()["status"] == "queued"
        outcomes = await run_run_steps(app)
        assert outcomes == ["ready"], outcomes
        run = await client.get(f"/api/v1/runs/{run_id}")
        assert run.status_code == 200, run.text
        rbody = run.json()
        assert rbody["status"] == "ready"
        assert rbody["outcome"] == "answered", rbody
        assert rbody["claims"] and rbody["citations"]
        for citation in rbody["citations"]:
            assert citation["quote"]
            assert citation["evidence_lost"] is False
            assert citation["char_start"] < citation["char_end"]
    await app.state.engine.dispose()
