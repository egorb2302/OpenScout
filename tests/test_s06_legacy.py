from tests.s02_support import OWNER_A, create_workspace
from tests.s04_support import run_generation_steps
from tests.s05_support import ask_question, indexed_source, run_run_steps
from tests.s06_support import s06_app, search
from tests.support import asgi_client, fetch_test_scalar, run_alembic

HEAD = "0011_s07_rep_consistency"
PREVIOUS = "0006_s05_search_rag"
SPLIT_CONTENT = " ".join(["x"] * 449 + ["C#"] + ["y"] * 400)


async def _activate_reindex(client, app, space_id: str, source_id: str, body: dict, key: str):
    response = await client.post(
        f"/api/v1/spaces/{space_id}/sources/{source_id}/reindex",
        json=body,
        headers={"Idempotency-Key": key},
    )
    assert response.status_code == 202, response.text
    generation_id = response.json()["generation_id"]
    if response.json()["stage"] != "ready":
        assert await run_generation_steps(app) == ["ready"]
    activate = await client.post(
        f"/api/v1/spaces/{space_id}/sources/{source_id}/index-generations/{generation_id}/activate"
    )
    assert activate.status_code == 200, activate.text
    return generation_id


async def test_legacy_v1_split_protected_token_backfill_and_v2_repair(
    test_url: str, main_url: str, tmp_path
) -> None:
    app = s06_app(test_url, OWNER_A, storage_dir=tmp_path / "storage")
    async with asgi_client(app) as client:
        space = await create_workspace(client, "S06 legacy split")
        source = await indexed_source(
            client, space["id"], kind="vacancy", title="C# split source", content=SPLIT_CONTENT
        )
        v1_generation = await _activate_reindex(
            client,
            app,
            space["id"],
            source["id"],
            {"chunker_revision": "paragraph-heading-v1"},
            "s06-legacy-v1",
        )
        assert v1_generation
        miss = await search(client, space["id"], "C#", strategy="lexical", limit=10)
        assert miss["candidates"] == []
        vector = await search(
            client,
            space["id"],
            "C#",
            strategy="vector",
            reranker="local-coverage-v1",
            limit=10,
        )
        assert vector["candidates"]
        assert all(
            item["diagnostics"]["reranker"]["term_coverage"] == 0.0 for item in vector["candidates"]
        )
        assert all(
            item["diagnostics"]["reranker"]["phrase_hit"] == 0.0 for item in vector["candidates"]
        )
        abstain = await ask_question(
            client, space["id"], "Where is C# required?", "s06-legacy-abstain", strategy="vector"
        )
        assert abstain.status_code == 202, abstain.text
        abstain_id = abstain.json()["run_id"]
        assert await run_run_steps(app) == ["ready"]
        abstain_run = (await client.get(f"/api/v1/runs/{abstain_id}")).json()
        assert abstain_run["outcome"] == "insufficient_evidence", abstain_run
        assert abstain_run["citations"] == []
    await app.state.engine.dispose()

    run_alembic(test_url, "downgrade", PREVIOUS)
    run_alembic(test_url, "upgrade", HEAD)
    assert fetch_test_scalar(test_url, main_url, "SELECT version_num FROM alembic_version") == HEAD
    active_slice_sql = (
        "SELECT g.chunk_slice_id FROM index_generations g "
        "JOIN version_index_state vis ON vis.active_generation_id = g.id "
        f"WHERE g.source_id = '{source['id']}'"
    )
    assert (
        fetch_test_scalar(
            test_url,
            main_url,
            "SELECT count(*) FROM chunks WHERE chunk_slice_id = "
            f"({active_slice_sql}) AND lexical_text LIKE '%tcsharp%'",
        )
        == 0
    )
    assert (
        fetch_test_scalar(
            test_url,
            main_url,
            "SELECT count(*) FROM chunks WHERE chunk_slice_id = "
            f"({active_slice_sql}) AND normalized_text LIKE '%C'",
        )
        >= 1
    )

    app2 = s06_app(test_url, OWNER_A, storage_dir=tmp_path / "storage2")
    async with asgi_client(app2) as client:
        still_miss = await search(client, space["id"], "C#", strategy="lexical", limit=10)
        assert still_miss["candidates"] == []
        await _activate_reindex(
            client,
            app2,
            space["id"],
            source["id"],
            {"chunker_revision": "paragraph-heading-v2"},
            "s06-legacy-v2",
        )
        assert (
            fetch_test_scalar(
                test_url,
                main_url,
                "SELECT count(*) FROM chunks WHERE chunk_slice_id = "
                f"({active_slice_sql}) AND lexical_text LIKE '%tcsharp%'",
            )
            >= 1
        )
        repaired = await search(
            client,
            space["id"],
            "C#",
            strategy="lexical",
            limit=10,
            source_ids=[source["id"]],
        )
        assert [item["source_id"] for item in repaired["candidates"]] == [source["id"]]
        answered = await ask_question(
            client, space["id"], "Where is C# required?", "s06-legacy-repaired"
        )
        assert answered.status_code == 202, answered.text
        answered_id = answered.json()["run_id"]
        assert await run_run_steps(app2) == ["ready"]
        run = (await client.get(f"/api/v1/runs/{answered_id}")).json()
        assert run["outcome"] == "answered", run
        assert run["citations"]
        citation = run["citations"][0]
        assert "C#" in citation["quote"]
        assert citation["quote"] in SPLIT_CONTENT
        passage = await client.get(
            f"/api/v1/versions/{citation['version_id']}/passages/{citation['chunk_id']}"
        )
        assert passage.status_code == 200, passage.text
        chunk = passage.json()["chunk"]
        relative_start = citation["char_start"] - chunk["char_start"]
        relative_end = citation["char_end"] - chunk["char_start"]
        assert chunk["quote"][relative_start:relative_end] == citation["quote"]
    await app2.state.engine.dispose()
