from uuid import UUID, uuid4

import pytest
from sqlalchemy import select, text

from scout.corpus.ids import DEMO_WORKSPACE_ID
from scout.models import Chunk, Embedding
from scout.vector import cosine_similarity
from tests.s02_support import OWNER_A, OWNER_B, create_workspace
from tests.s04_support import run_generation_steps
from tests.s05_support import indexed_source, s05_app
from tests.support import asgi_client

RU_VACANCY = (
    "# Requirements\n\n"
    "Commercial experience evaluating RAG pipelines is required. "
    "Python engineering experience is required.\n\n"
    "# Team\n\n"
    "The team builds search systems for documents."
)
RESUME = (
    "# Experience\n\n"
    "I built a Python backend and a document search project. "
    "I completed an introductory RAG course and worked with TypeScript."
)


async def test_search_scoped_candidates_passage_and_exact_scores(test_url: str, tmp_path) -> None:
    app = s05_app(test_url, OWNER_A, storage_dir=tmp_path / "storage")
    async with asgi_client(app) as client:
        space = await create_workspace(client, "S05 search")
        vacancy = await indexed_source(
            client, space["id"], kind="vacancy", title="RU vacancy", content=RU_VACANCY
        )
        resume = await indexed_source(
            client, space["id"], kind="resume", title="Resume", content=RESUME
        )
        response = await client.post(
            f"/api/v1/spaces/{space['id']}/search",
            json={
                "query": "commercial RAG pipeline evaluation experience",
                "limit": 10,
                "strategy": "vector",
            },
        )
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["workspace_id"] == space["id"]
        assert body["query"] == "commercial RAG pipeline evaluation experience"
        assert body["vector_space"] == {
            "embedding_model": "local-hash-v1",
            "dimension": 384,
            "metric": "cosine",
            "normalization": "scout-lower-v1",
        }
        assert body["retrieval_config"]["mode"] == "vector-exact-v1"
        assert body["retrieval_config"]["limit"] == 10
        assert body["retrieval_config"]["candidate_limit"] == 20
        coverage = body["coverage"]
        assert coverage["matched_sources"] == 2
        assert coverage["allowed_sources"] == 2
        assert coverage["searchable_sources"] == 2
        assert coverage["candidate_count"] == len(body["candidates"])
        assert coverage["skipped"]["deleted"] == 0
        assert coverage["skipped"]["archived"] == 0
        assert coverage["skipped"]["excluded"] == 0
        revision = body["corpus_revision"]
        assert revision.startswith("sha256:")
        assert coverage["corpus_revision"] == revision
        candidates = body["candidates"]
        assert 1 <= len(candidates) <= 10
        assert [item["rank"] for item in candidates] == list(range(1, len(candidates) + 1))
        scores = [item["score"] for item in candidates]
        assert scores == sorted(scores, reverse=True)
        assert candidates[0]["source_id"] == vacancy["id"]
        assert '"vector":[' not in response.text.lower()
        assert "embedding" not in candidates[0]
        top = candidates[0]
        assert top["quote"] in RU_VACANCY or top["quote"] in RESUME
        assert "Commercial experience evaluating RAG pipelines is required." in top["quote"]
        assert top["quote_omitted"] is False
        assert top["heading"] == "Requirements"
        assert top["page"] is None
        assert top["kind"] == "vacancy"
        assert top["source_title"] == "RU vacancy"
        passage = await client.get(
            f"/api/v1/versions/{top['version_id']}/passages/{top['chunk_id']}"
        )
        assert passage.status_code == 200, passage.text
        pbody = passage.json()
        assert pbody["chunk"]["quote"] == top["quote"]
        assert pbody["chunk"]["char_start"] == top["char_start"]
        assert pbody["chunk"]["char_end"] == top["char_end"]
        assert pbody["chunk"]["content_hash"] == top["content_hash"]
        assert pbody["source_id"] == top["source_id"]
        assert pbody["revision"] == 1
        assert "neighbors" in pbody and set(pbody["neighbors"]) == {"before", "after"}
        wrong_version = await client.get(f"/api/v1/versions/{uuid4()}/passages/{top['chunk_id']}")
        assert wrong_version.status_code == 404
        assert wrong_version.json()["code"] == "passage_not_found"
        wrong_chunk = await client.get(f"/api/v1/versions/{top['version_id']}/passages/{uuid4()}")
        assert wrong_chunk.status_code == 404
        filtered = await client.post(
            f"/api/v1/spaces/{space['id']}/search",
            json={
                "query": "TypeScript document search",
                "source_ids": [resume["id"]],
                "kinds": ["resume"],
                "limit": 3,
            },
        )
        assert filtered.status_code == 200, filtered.text
        fbody = filtered.json()
        assert fbody["filters"] == {
            "source_ids": [resume["id"]],
            "kinds": ["resume"],
        }
        assert len(fbody["candidates"]) <= 3
        assert all(item["source_id"] == resume["id"] for item in fbody["candidates"])
        assert fbody["coverage"]["matched_sources"] == 1
        assert fbody["coverage"]["corpus_revision"] != revision
        async with app.state.sessionmaker() as session:
            chunk = (
                await session.execute(select(Chunk).where(Chunk.id == UUID(top["chunk_id"])))
            ).scalar_one()
            embedding = (
                await session.execute(select(Embedding).where(Embedding.chunk_id == chunk.id))
            ).scalar_one()
            vector = embedding.vector
        stored_chunk_quote = chunk.normalized_text
        assert stored_chunk_quote == top["quote"]
        query_vector = (await _embed_query("commercial RAG pipeline evaluation experience"))[0]
        python_score = cosine_similarity(vector, query_vector)
        assert python_score is not None
        assert python_score == pytest.approx(top["score"], rel=1e-6, abs=1e-6)
    await app.state.engine.dispose()


async def _embed_query(query: str):
    from scout.embedding import LocalHashEmbeddingModel

    return LocalHashEmbeddingModel(dimension=384).embed([query])


async def test_search_uses_active_generation_and_switches_current_version(
    test_url: str, tmp_path
) -> None:
    app = s05_app(test_url, OWNER_A, storage_dir=tmp_path / "storage")
    async with asgi_client(app) as client:
        space = await create_workspace(client, "S05 versions")
        source = await indexed_source(
            client,
            space["id"],
            kind="vacancy",
            title="Vacancy",
            content="Alpha requirement: Python engineering experience.",
        )
        old_version = source["current_version_id"]
        old_revision = (
            await client.post(
                f"/api/v1/spaces/{space['id']}/search",
                json={"query": "Python engineering", "limit": 5},
            )
        ).json()["corpus_revision"]
        new_version_response = await client.post(
            f"/api/v1/spaces/{space['id']}/sources/{source['id']}/versions",
            json={"content": "Beta requirement: TypeScript frontend experience."},
        )
        assert new_version_response.status_code == 201, new_version_response.text
        new_version = new_version_response.json()["current_version_id"]
        assert new_version != old_version
        beta = await client.post(
            f"/api/v1/spaces/{space['id']}/search",
            json={"query": "TypeScript frontend experience", "limit": 5},
        )
        assert beta.status_code == 200, beta.text
        bbody = beta.json()
        assert bbody["candidates"]
        assert all(item["version_id"] == new_version for item in bbody["candidates"])
        assert all("Beta requirement" in item["quote"] for item in bbody["candidates"])
        assert bbody["corpus_revision"] != old_revision
        baseline_generation = await session_generation_id(app, new_version)
        assert baseline_generation is not None

        reindex = await client.post(
            f"/api/v1/spaces/{space['id']}/sources/{source['id']}/reindex",
            json={"dimension": 16},
            headers={"Idempotency-Key": "s05-dim16"},
        )
        assert reindex.status_code == 202, reindex.text
        generation_id = reindex.json()["generation_id"]
        outcomes = await run_generation_steps(app)
        assert "ready" in outcomes
        assert baseline_generation != UUID(generation_id)
        activate = await client.post(
            f"/api/v1/spaces/{space['id']}/sources/{source['id']}"
            f"/index-generations/{generation_id}/activate"
        )
        assert activate.status_code == 200, activate.text
        assert activate.json()["is_active"] is True
        dim16 = await client.post(
            f"/api/v1/spaces/{space['id']}/search",
            json={"query": "TypeScript frontend experience", "limit": 5},
        )
        assert dim16.status_code == 200, dim16.text
        dbody = dim16.json()
        assert dbody["vector_space"]["dimension"] == 16
        assert dbody["candidates"]
        assert all(item["generation_id"] == generation_id for item in dbody["candidates"])
        assert dbody["coverage"]["skipped"]["incompatible_generation"] == 0
        rollback = await client.post(
            f"/api/v1/spaces/{space['id']}/sources/{source['id']}"
            f"/index-generations/{baseline_generation}/activate"
        )
        assert rollback.status_code == 200, rollback.text
        back = await client.post(
            f"/api/v1/spaces/{space['id']}/search",
            json={"query": "TypeScript frontend experience", "limit": 5},
        )
        assert back.status_code == 200
        assert back.json()["vector_space"]["dimension"] == 384
        assert back.json()["candidates"][0]["generation_id"] == str(baseline_generation)
    await app.state.engine.dispose()


async def session_generation_id(app, version_id: str):
    from scout.models import VersionIndexState

    async with app.state.sessionmaker() as session:
        state = (
            await session.execute(
                select(VersionIndexState).where(
                    VersionIndexState.source_version_id == UUID(version_id)
                )
            )
        ).scalar_one_or_none()
        return state.active_generation_id if state is not None else None


async def test_search_mixed_dimensions_choose_space_and_skip_incompatible(
    test_url: str, tmp_path
) -> None:
    app = s05_app(test_url, OWNER_A, storage_dir=tmp_path / "storage")
    async with asgi_client(app) as client:
        space = await create_workspace(client, "S05 mixed")
        default_source = await indexed_source(
            client,
            space["id"],
            kind="vacancy",
            title="Default 384",
            content="Python engineering and RAG evaluation experience.",
        )
        other_source = await indexed_source(
            client,
            space["id"],
            kind="resume",
            title="Other 16",
            content="Python backend and RAG course project.",
        )
        reindex = await client.post(
            f"/api/v1/spaces/{space['id']}/sources/{other_source['id']}/reindex",
            json={"dimension": 16},
            headers={"Idempotency-Key": "s05-mixed-dim16"},
        )
        assert reindex.status_code == 202
        generation_id = reindex.json()["generation_id"]
        await run_generation_steps(app)
        activate = await client.post(
            f"/api/v1/spaces/{space['id']}/sources/{other_source['id']}"
            f"/index-generations/{generation_id}/activate"
        )
        assert activate.status_code == 200
        all_search = await client.post(
            f"/api/v1/spaces/{space['id']}/search",
            json={"query": "Python RAG experience", "limit": 20},
        )
        assert all_search.status_code == 200, all_search.text
        abody = all_search.json()
        assert abody["vector_space"]["dimension"] == 384
        assert all(item["source_id"] == default_source["id"] for item in abody["candidates"])
        assert abody["coverage"]["searchable_sources"] == 1
        assert abody["coverage"]["skipped"]["incompatible_generation"] == 1
        only_other = await client.post(
            f"/api/v1/spaces/{space['id']}/search",
            json={
                "query": "Python RAG experience",
                "source_ids": [other_source["id"]],
                "limit": 20,
            },
        )
        assert only_other.status_code == 200, only_other.text
        obody = only_other.json()
        assert obody["vector_space"]["dimension"] == 16
        assert obody["candidates"]
        assert all(item["source_id"] == other_source["id"] for item in obody["candidates"])
        assert obody["coverage"]["skipped"]["incompatible_generation"] == 0
    await app.state.engine.dispose()


async def test_sql_cosine_ranking_keeps_zero_and_negative_and_excludes_zero_norm(
    test_url: str,
) -> None:
    app = s05_app(test_url, OWNER_A)
    query = [1.0, 0.0, 0.0]
    vectors = [[1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [-1.0, 0.0, 0.0], [0.0, 0.0, 0.0]]
    async with app.state.sessionmaker() as session:
        rows = list(
            (
                await session.execute(
                    text(
                        """
                        SELECT id, score FROM (
                            SELECT id,
                                   CASE
                                       WHEN vector_dims(vector) = 3
                                        AND vector_norm(vector) > 0
                                        AND vector_norm(CAST(:q AS vector)) > 0
                                       THEN 1 - (vector <=> CAST(:q AS vector))
                                       ELSE NULL
                                   END AS score
                            FROM (VALUES
                                (1, '[1,0,0]'::vector),
                                (2, '[0,1,0]'::vector),
                                (3, '[-1,0,0]'::vector),
                                (4, '[0,0,0]'::vector)
                            ) AS v(id, vector)
                        ) scored
                        WHERE score IS NOT NULL
                        ORDER BY score DESC, id ASC
                        """
                    ),
                    {"q": "[1,0,0]"},
                )
            ).all()
        )
    assert [row[0] for row in rows] == [1, 2, 3]
    assert [row[1] for row in rows] == pytest.approx([1.0, 0.0, -1.0], abs=1e-12)
    python = [cosine_similarity(vector, query) for vector in vectors]
    assert python == pytest.approx([1.0, 0.0, -1.0, None], abs=1e-12)  # type: ignore[arg-type]
    assert python[3] is None
    python_ranked = sorted(
        [(index + 1, score) for index, score in enumerate(python) if score is not None],
        key=lambda item: (-item[1], item[0]),
    )
    assert python_ranked == [(row[0], row[1]) for row in rows]
    await app.state.engine.dispose()


async def test_search_coverage_archived_excluded_deleted_and_filters(
    test_url: str, tmp_path
) -> None:
    app = s05_app(test_url, OWNER_A, storage_dir=tmp_path / "storage")
    async with asgi_client(app) as client:
        space = await create_workspace(client, "S05 coverage")
        active = await indexed_source(
            client, space["id"], kind="vacancy", title="Active", content="Python requirement."
        )
        archived = await indexed_source(
            client, space["id"], kind="vacancy", title="Archived", content="Archived Python."
        )
        excluded = await indexed_source(
            client, space["id"], kind="resume", title="Excluded", content="Excluded Python."
        )
        deleted = await indexed_source(
            client, space["id"], kind="note", title="Deleted", content="Deleted Python."
        )
        for source_id, patch in (
            (archived["id"], {"archived": True}),
            (excluded["id"], {"excluded": True}),
        ):
            patched = await client.patch(
                f"/api/v1/spaces/{space['id']}/sources/{source_id}", json=patch
            )
            assert patched.status_code == 200, patched.text
        deleted_resp = await client.delete(f"/api/v1/spaces/{space['id']}/sources/{deleted['id']}")
        assert deleted_resp.status_code == 200, deleted_resp.text
        search = await client.post(
            f"/api/v1/spaces/{space['id']}/search",
            json={"query": "Python requirement", "limit": 20},
        )
        assert search.status_code == 200, search.text
        body = search.json()
        assert all(item["source_id"] == active["id"] for item in body["candidates"])
        skipped = body["coverage"]["skipped"]
        assert skipped["archived"] == 1
        assert skipped["excluded"] == 1
        assert skipped["deleted"] == 1
        assert body["coverage"]["matched_sources"] == 4
        assert body["coverage"]["allowed_sources"] == 1
        explicit_archived = await client.post(
            f"/api/v1/spaces/{space['id']}/search",
            json={"query": "Python", "source_ids": [archived["id"]]},
        )
        assert explicit_archived.status_code == 200
        assert explicit_archived.json()["candidates"] == []
        assert explicit_archived.json()["coverage"]["skipped"]["archived"] == 1
        deleted_filter = await client.post(
            f"/api/v1/spaces/{space['id']}/search",
            json={"query": "Python", "source_ids": [deleted["id"]]},
        )
        assert deleted_filter.status_code == 404
        assert deleted_filter.json()["code"] == "source_deleted"
        foreign_filter = await client.post(
            f"/api/v1/spaces/{space['id']}/search",
            json={"query": "Python", "source_ids": [str(uuid4())]},
        )
        assert foreign_filter.status_code == 404
        assert foreign_filter.json()["code"] == "source_not_found"
    await app.state.engine.dispose()


async def test_search_owner_isolation_demo_and_validation(test_url: str, tmp_path) -> None:
    app = s05_app(test_url, OWNER_A, storage_dir=tmp_path / "storage")
    async with asgi_client(app) as client:
        space = await create_workspace(client, "S05 owner scope")
        await indexed_source(
            client, space["id"], kind="vacancy", title="Vacancy", content="Python requirement."
        )
        foreign_app = s05_app(test_url, OWNER_B, storage_dir=tmp_path / "storage-b")
        async with asgi_client(foreign_app) as foreign_client:
            foreign_workspace = await foreign_client.post(
                f"/api/v1/spaces/{space['id']}/search",
                json={"query": "Python"},
            )
            assert foreign_workspace.status_code == 404
            assert foreign_workspace.json()["code"] == "workspace_not_found"
            foreign_read = await foreign_client.get(
                f"/api/v1/versions/{uuid4()}/passages/{uuid4()}"
            )
            assert foreign_read.status_code == 404
        demo = await client.post(
            f"/api/v1/spaces/{DEMO_WORKSPACE_ID}/search", json={"query": "Python"}
        )
        assert demo.status_code == 403
        assert demo.json()["code"] == "demo_workspace_read_only"
        invalid_bodies = [
            {"query": ""},
            {"query": "   "},
            {"query": "x" * 2001},
            {"query": "Python", "extra": 1},
            {"query": "Python", "limit": 0},
            {"query": "Python", "limit": 21},
            {"query": "Python", "limit": True},
            {"query": "Python", "source_ids": []},
            {"query": "Python", "source_ids": [str(uuid4()), str(uuid4())] * 26},
            {"query": "Python", "source_ids": [str(uuid4()), str(uuid4())][:1] * 2},
            {"query": "Python", "kinds": []},
            {"query": "Python", "kinds": ["vacancy", "vacancy"]},
            {"query": "Python", "kinds": ["unknown"]},
        ]
        for body in invalid_bodies:
            response = await client.post(f"/api/v1/spaces/{space['id']}/search", json=body)
            assert response.status_code == 422, (body, response.text)
            assert response.json()["code"] == "validation_error"
        deep_body = "[" * 2000 + "]" * 2000
        deep = await client.post(
            f"/api/v1/spaces/{space['id']}/search",
            content=deep_body,
            headers={"Content-Type": "application/json"},
        )
        assert deep.status_code == 422
        assert deep.json()["code"] == "validation_error"
    await app.state.engine.dispose()


async def test_search_pathological_chunk_quote_is_omitted(test_url: str, tmp_path) -> None:
    app = s05_app(test_url, OWNER_A, storage_dir=tmp_path / "storage")
    long_text = "a" * 12000
    async with asgi_client(app) as client:
        space = await create_workspace(client, "S05 long")
        source = await indexed_source(
            client, space["id"], kind="note", title="Long note", content=long_text
        )
        search = await client.post(
            f"/api/v1/spaces/{space['id']}/search",
            json={"query": "a", "limit": 5},
        )
        assert search.status_code == 200, search.text
        body = search.json()
        assert body["candidates"]
        top = body["candidates"][0]
        assert top["quote"] is None
        assert top["quote_omitted"] is True
        assert top["char_start"] == 0
        assert top["char_end"] == len(long_text)
        passage = await client.get(
            f"/api/v1/versions/{top['version_id']}/passages/{top['chunk_id']}"
        )
        assert passage.status_code == 200
        assert passage.json()["chunk"]["quote"] is None
        assert passage.json()["chunk"]["quote_omitted"] is True
        assert source["id"] == top["source_id"]
    await app.state.engine.dispose()
