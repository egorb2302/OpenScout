from uuid import uuid4

from scout.corpus.ids import DEMO_WORKSPACE_ID
from scout.embedding import EmbeddingError
from tests.s02_support import OWNER_A, OWNER_B, create_workspace
from tests.s05_support import ask_question, indexed_source, run_run_steps
from tests.s06_support import compare, s06_app, search
from tests.support import asgi_client


async def test_search_defaults_strategies_validation_and_compare(test_url: str, tmp_path) -> None:
    app = s06_app(test_url, OWNER_A, storage_dir=tmp_path / "storage")
    async with asgi_client(app) as client:
        space = await create_workspace(client, "S06 api")
        source = await indexed_source(
            client,
            space["id"],
            kind="vacancy",
            title=".NET role",
            content="Commercial experience with .NET and C# is required.",
        )
        default_result = await search(client, space["id"], ".NET", limit=5)
        assert default_result["strategy"] == "hybrid"
        assert default_result["reranker"] == "none"
        assert default_result["retrieval_config"]["mode"] == "hybrid-rrf-v1"
        assert default_result["diagnostics"]["policy"] == {
            "strategy": "hybrid",
            "reranker": "none",
        }
        assert "query_terms" in default_result["diagnostics"]["lexical"]
        vector = await search(client, space["id"], ".NET", strategy="vector", limit=5)
        assert vector["strategy"] == "vector"
        assert vector["retrieval_config"]["mode"] == "vector-exact-v1"
        assert vector["candidates"][0]["diagnostics"]["hybrid"] is None
        assert vector["candidates"][0]["diagnostics"]["lexical"] is None
        lexical = await search(client, space["id"], ".NET", strategy="lexical", limit=5)
        assert lexical["strategy"] == "lexical"
        assert lexical["retrieval_config"]["mode"] == "lexical-fts-v1"
        assert lexical["diagnostics"]["counts"]["vector"] is None
        assert lexical["candidates"][0]["diagnostics"]["lexical"]["rank"] == 1
        reranked = await search(
            client,
            space["id"],
            ".NET developer",
            strategy="hybrid",
            reranker="local-coverage-v1",
            limit=5,
        )
        assert reranked["diagnostics"]["reranking"]["name"] == "local-coverage-v1"
        assert reranked["candidates"][0]["diagnostics"]["reranker"]["name"] == ("local-coverage-v1")
        comparison = await compare(client, space["id"], ".NET", limit=3)
        assert comparison["limit"] == 3
        assert set(comparison["strategies"]) == {"vector", "lexical", "hybrid"}
        assert comparison["coverage"]["candidate_count"] == len(
            {
                item["chunk_id"]
                for strategy in comparison["strategies"].values()
                for item in strategy["candidates"]
            }
        )
        assert "policy" not in comparison["diagnostics"]
        assert comparison["diagnostics"]["lexical"]["query_terms"]
        assert all(
            "query_terms" not in strategy["candidates"][0]["diagnostics"]
            for strategy in comparison["strategies"].values()
            if strategy["candidates"]
        )
        invalid_bodies = [
            {"query": ".NET", "strategy": "bogus"},
            {"query": ".NET", "strategy": None},
            {"query": ".NET", "reranker": "bogus"},
            {"query": ".NET", "reranker": None},
            {"query": ".NET", "strategy": 1},
            {"query": ".NET", "limit": 0},
            {"query": ".NET", "limit": 21},
            {"query": ".NET", "query_terms": ["x"]},
        ]
        for body in invalid_bodies:
            response = await client.post(f"/api/v1/spaces/{space['id']}/search", json=body)
            assert response.status_code == 422, (body, response.text)
            assert response.json()["code"] == "validation_error"
        invalid_compare = [
            {"query": ".NET", "strategy": "vector"},
            {"query": ".NET", "reranker": "none"},
            {"query": ".NET", "limit": 11},
            {"query": ""},
            {"query": ".NET", "kinds": ["vacancy", "vacancy"]},
        ]
        for body in invalid_compare:
            response = await client.post(f"/api/v1/spaces/{space['id']}/search/compare", json=body)
            assert response.status_code == 422, (body, response.text)
        demo = await client.post(
            f"/api/v1/spaces/{DEMO_WORKSPACE_ID}/search", json={"query": ".NET"}
        )
        assert demo.status_code == 403
        assert demo.json()["code"] == "demo_workspace_read_only"
        assert source["id"]
        foreign_app = s06_app(test_url, OWNER_B, storage_dir=tmp_path / "foreign")
        async with asgi_client(foreign_app) as foreign:
            response = await foreign.post(
                f"/api/v1/spaces/{space['id']}/search/compare", json={"query": ".NET"}
            )
            assert response.status_code == 404
            assert response.json()["code"] == "workspace_not_found"
        await foreign_app.state.engine.dispose()
    await app.state.engine.dispose()


async def test_question_policy_idempotency_and_persisted_diagnostics(
    test_url: str, tmp_path
) -> None:
    app = s06_app(test_url, OWNER_A, storage_dir=tmp_path / "storage")
    async with asgi_client(app) as client:
        space = await create_workspace(client, "S06 question")
        await indexed_source(
            client,
            space["id"],
            kind="vacancy",
            title=".NET role",
            content="Commercial experience with .NET and C# is required.",
        )
        created = await ask_question(
            client,
            space["id"],
            "Where is .NET experience required?",
            "s06-default",
        )
        assert created.status_code == 202, created.text
        body = created.json()
        assert body["strategy"] == "hybrid"
        assert body["reranker"] == "none"
        assert body["retrieval_config"]["mode"] == "hybrid-rrf-v1"
        assert "query_terms" not in body["retrieval_config"].get("lexical_config", {})
        run_id = body["run_id"]
        replay = await ask_question(
            client,
            space["id"],
            "Where is .NET experience required?",
            "s06-default",
        )
        assert replay.status_code == 202
        assert replay.json()["run_id"] == run_id
        conflict = await ask_question(
            client,
            space["id"],
            "Where is .NET experience required?",
            "s06-default",
            strategy="vector",
        )
        assert conflict.status_code == 409
        assert conflict.json()["code"] == "idempotency_conflict"
        assert await run_run_steps(app) == ["ready"]
        run = (await client.get(f"/api/v1/runs/{run_id}")).json()
        assert run["strategy"] == "hybrid"
        assert run["reranker"] == "none"
        assert run["retrieval_config"]["mode"] == "hybrid-rrf-v1"
        assert run["retrieval_config"]["strategy"] == "hybrid"
        assert run["retrieval_config"]["counts"]
        assert run["candidate_ids"]
        assert all("diagnostics" in item for item in run["candidate_ids"])
        serialized = str(run)
        assert "'query_terms':" not in serialized
        assert run["outcome"] == "answered", run
        lexical = await ask_question(
            client,
            space["id"],
            "Where is .NET experience required?",
            "s06-lexical",
            strategy="lexical",
            reranker="none",
        )
        assert lexical.status_code == 202, lexical.text
        assert lexical.json()["strategy"] == "lexical"
        assert lexical.json()["retrieval_config"]["mode"] == "lexical-fts-v1"
        assert await run_run_steps(app) == ["ready"]
        lexical_run = (await client.get(f"/api/v1/runs/{lexical.json()['run_id']}")).json()
        assert lexical_run["retrieval_config"]["mode"] == "lexical-fts-v1"
        assert lexical_run["citations"]
        invalid = [
            {"question": "x", "strategy": "bogus"},
            {"question": "x", "strategy": None},
            {"question": "x", "reranker": None},
            {"question": "x", "top_k": None},
        ]
        for body_payload in invalid:
            response = await client.post(
                f"/api/v1/spaces/{space['id']}/questions",
                json=body_payload,
                headers={"Idempotency-Key": f"invalid-{uuid4()}"},
            )
            assert response.status_code == 422, (body_payload, response.text)
    await app.state.engine.dispose()


async def test_search_embedding_failure_is_atomic_and_lexical_unaffected(
    test_url: str, tmp_path, monkeypatch
) -> None:
    app = s06_app(test_url, OWNER_A, storage_dir=tmp_path / "storage")
    async with asgi_client(app) as client:
        space = await create_workspace(client, "S06 embed failure")
        await indexed_source(
            client,
            space["id"],
            kind="vacancy",
            title=".NET role",
            content="Commercial experience with .NET and C# required.",
        )
        sentinel = "SENTINEL_EMBED_QUERY"

        class _FailingModel:
            def embed(self, texts):
                raise EmbeddingError("boom")

        monkeypatch.setattr("scout.search.embedding_model_for", lambda model, dim: _FailingModel())
        for payload in (
            {"query": sentinel, "strategy": "vector"},
            {"query": sentinel, "strategy": "hybrid"},
        ):
            response = await client.post(f"/api/v1/spaces/{space['id']}/search", json=payload)
            assert response.status_code == 422
            body = response.json()
            assert body["code"] == "validation_error"
            assert sentinel not in response.text
        compare = await client.post(
            f"/api/v1/spaces/{space['id']}/search/compare",
            json={"query": sentinel},
        )
        assert compare.status_code == 422
        assert compare.json()["code"] == "validation_error"
        assert sentinel not in compare.text
        lexical = await search(client, space["id"], ".NET", strategy="lexical", limit=5)
        assert lexical["candidates"]
    await app.state.engine.dispose()
