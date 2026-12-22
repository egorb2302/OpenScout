from uuid import UUID, uuid4

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import SQLAlchemyError

from scout.models import (
    Chunk,
    ChunkSlice,
    Embedding,
    EmbeddingCache,
    EmbeddingCacheRef,
    IndexGeneration,
    IndexRequest,
    VersionIndexState,
)
from tests.s02_support import OWNER_A, OWNER_B, TEXT_A, app_for, create_workspace, import_source
from tests.s03_support import (
    run_worker_steps,
    upload_source_file,
)
from tests.s04_support import generation_rows, run_generation_steps
from tests.support import asgi_client, fetch_test_scalar

MAIN_URL = "postgresql+asyncpg://scout:scout@127.0.0.1:55432/scout"


async def test_s04_upload_indexes_chunks_vectors_and_reindex_flow(
    test_url: str,
    tmp_path,
) -> None:
    app = app_for(test_url, OWNER_A, storage_dir=tmp_path / "storage")
    ru_text = (
        "# Требования\n\nОпыт оценки RAG и поиска по документам.\n\n"
        "# Проект\n\nPython backend and SQL."
    )
    en_text = "Requirements\n\nExperience evaluating RAG retrieval quality in Python."
    async with asgi_client(app) as client:
        space = await create_workspace(client, "S04 vectors")
        space_id = space["id"]
        ru_upload = await upload_source_file(
            client,
            space_id,
            filename="ru.txt",
            data=ru_text.encode("utf-8"),
            title="RU vacancy",
            idempotency_key="s04-ru",
        )
        en_upload = await upload_source_file(
            client,
            space_id,
            filename="en.txt",
            data=en_text.encode("utf-8"),
            title="EN vacancy",
            idempotency_key="s04-en",
        )
        assert ru_upload.status_code == 202, ru_upload.text
        assert en_upload.status_code == 202, en_upload.text
        ru_source = ru_upload.json()["source_id"]
        en_source = en_upload.json()["source_id"]
        outcomes = await run_worker_steps(app)
        assert outcomes == ["ready", "ready"]
        ru_detail = (await client.get(f"/api/v1/spaces/{space_id}/sources/{ru_source}")).json()
        en_detail = (await client.get(f"/api/v1/spaces/{space_id}/sources/{en_source}")).json()
        assert ru_detail["current_content"] == ru_text
        assert en_detail["current_content"] == en_text

        async with app.state.sessionmaker() as session:
            chunks = list(
                (
                    await session.execute(
                        select(Chunk)
                        .where(Chunk.source_version_id == UUID(ru_detail["current_version_id"]))
                        .order_by(Chunk.position.asc())
                    )
                )
                .scalars()
                .all()
            )
            assert len(chunks) >= 2
            assert chunks[0].heading == "Требования"
            assert chunks[0].page == 1
            assert chunks[0].normalized_text == ru_text[chunks[0].char_start : chunks[0].char_end]
            assert len({chunk.position for chunk in chunks}) == len(chunks)
            slices = list((await session.execute(select(ChunkSlice))).scalars().all())
            assert len(slices) == 2
            embeddings = list((await session.execute(select(Embedding))).scalars().all())
            assert len(embeddings) == sum(1 for chunk in chunks) + len(
                list(
                    (
                        await session.execute(
                            select(Chunk).where(
                                Chunk.source_version_id == UUID(en_detail["current_version_id"])
                            )
                        )
                    )
                    .scalars()
                    .all()
                )
            )
            assert all(len(embedding.vector) == 384 for embedding in embeddings)
            states = list((await session.execute(select(VersionIndexState))).scalars().all())
            assert len(states) == 2
            assert len(list((await session.execute(select(EmbeddingCache))).scalars().all())) > 0
            generations = await generation_rows(app)
            assert len(generations) == 2
            assert all(
                row.stage == "ready" and row.chunk_count == row.embedding_count
                for row in generations
            )

        listed = await client.get(
            f"/api/v1/spaces/{space_id}/sources/{ru_source}/index-generations"
        )
        assert listed.status_code == 200, listed.text
        items = listed.json()["items"]
        assert len(items) == 1
        first_generation = items[0]
        assert first_generation["stage"] == "ready"
        assert first_generation["is_active"] is True
        assert first_generation["dimension"] == 384

        reindex_headers = {"Idempotency-Key": "s04-reindex-1"}
        reindexed = await client.post(
            f"/api/v1/spaces/{space_id}/sources/{ru_source}/reindex",
            json={},
            headers=reindex_headers,
        )
        assert reindexed.status_code == 202, reindexed.text
        assert reindexed.json()["generation_id"] == first_generation["generation_id"]
        assert reindexed.json()["stage"] == "ready"
        replay = await client.post(
            f"/api/v1/spaces/{space_id}/sources/{ru_source}/reindex",
            json={},
            headers=reindex_headers,
        )
        assert replay.status_code == 202
        assert replay.json()["generation_id"] == first_generation["generation_id"]
        conflict = await client.post(
            f"/api/v1/spaces/{space_id}/sources/{ru_source}/reindex",
            json={"dimension": 16},
            headers=reindex_headers,
        )
        assert conflict.status_code == 409
        assert conflict.json()["code"] == "idempotency_conflict"
        assert len(await generation_rows(app)) == 2

        dim16 = await client.post(
            f"/api/v1/spaces/{space_id}/sources/{ru_source}/reindex",
            json={"dimension": 16},
            headers={"Idempotency-Key": "s04-reindex-dim16"},
        )
        assert dim16.status_code == 202, dim16.text
        dim16_id = dim16.json()["generation_id"]
        assert dim16.json()["stage"] == "queued"
        assert dim16_id != first_generation["generation_id"]
        outcomes = await run_generation_steps(app)
        assert outcomes == ["ready"]
        dim16_out = (await client.get(f"/api/v1/index-generations/{dim16_id}")).json()
        assert dim16_out["stage"] == "ready"
        assert dim16_out["dimension"] == 16
        assert dim16_out["is_active"] is False
        reindex_ready_inactive = await client.post(
            f"/api/v1/spaces/{space_id}/sources/{ru_source}/reindex",
            json={"dimension": 16},
            headers={"Idempotency-Key": "s04-reindex-ready-inactive"},
        )
        assert reindex_ready_inactive.status_code == 202
        assert reindex_ready_inactive.json()["generation_id"] == dim16_id
        assert reindex_ready_inactive.json()["is_active"] is False
        still_old = (
            await client.get(f"/api/v1/spaces/{space_id}/sources/{ru_source}/index-generations")
        ).json()["items"]
        assert [item["generation_id"] for item in still_old if item["is_active"]] == [
            first_generation["generation_id"]
        ]
        async with app.state.sessionmaker() as session:
            new_embeddings = list(
                (
                    await session.execute(
                        select(Embedding).where(Embedding.index_generation_id == UUID(dim16_id))
                    )
                )
                .scalars()
                .all()
            )
            assert new_embeddings and all(len(row.vector) == 16 for row in new_embeddings)
        activated = await client.post(
            f"/api/v1/spaces/{space_id}/sources/{ru_source}/index-generations/{dim16_id}/activate"
        )
        assert activated.status_code == 200, activated.text
        assert activated.json()["is_active"] is True
        listed2 = (
            await client.get(f"/api/v1/spaces/{space_id}/sources/{ru_source}/index-generations")
        ).json()["items"]
        assert [item["generation_id"] for item in listed2 if item["is_active"]] == [dim16_id]
        old_active = await client.post(
            f"/api/v1/spaces/{space_id}/sources/{ru_source}/index-generations/"
            f"{first_generation['generation_id']}/activate"
        )
        assert old_active.status_code == 200
        assert old_active.json()["is_active"] is True

        foreign_app = app_for(test_url, OWNER_B, storage_dir=tmp_path / "storage-b")
        async with asgi_client(foreign_app) as foreign_client:
            forbidden = await foreign_client.post(
                f"/api/v1/spaces/{space_id}/sources/{ru_source}/index-generations/"
                f"{dim16_id}/activate"
            )
            assert forbidden.status_code == 404
            assert forbidden.json()["code"] == "workspace_not_found"
            hidden = await foreign_client.get(f"/api/v1/index-generations/{dim16_id}")
            assert hidden.status_code == 404
            assert hidden.json()["code"] == "generation_not_found"

    async with app.state.sessionmaker() as session:
        state = (
            await session.execute(
                select(VersionIndexState).where(
                    VersionIndexState.source_version_id == UUID(ru_detail["current_version_id"])
                )
            )
        ).scalar_one()
        assert str(state.active_generation_id) == first_generation["generation_id"]
    await app.state.engine.dispose()


async def test_s04_reindex_validation_idempotency_replay_defaults_and_errors(
    test_url: str,
    tmp_path,
) -> None:
    app = app_for(
        test_url,
        OWNER_A,
        storage_dir=tmp_path / "storage",
        embedding_dimension=128,
    )
    async with asgi_client(app) as client:
        space = await create_workspace(client, "S04 validation")
        source = await import_source(client, space["id"], title="Validated", content=TEXT_A)
        url = f"/api/v1/spaces/{space['id']}/sources/{source['id']}/reindex"
        missing_key = await client.post(url, json={})
        assert missing_key.status_code == 422
        assert missing_key.json()["code"] == "validation_error"
        bad_key = await client.post(url, json={}, headers={"Idempotency-Key": "bad key"})
        assert bad_key.status_code == 422
        assert "bad key" not in bad_key.text
        invalid_bodies = [
            {"owner_id": "SENTINEL"},
            {"dimension": None},
            {"dimension": 7},
            {"dimension": 2049},
            {"dimension": "16"},
            {"max_tokens": 249},
            {"max_tokens": 801},
            {"max_tokens": 250, "overlap_tokens": 250},
            {"overlap_tokens": 61},
            {"embedding_model": "other"},
            {"metric": "dot"},
            {"tokenizer_id": "other"},
            {"chunker_revision": "other"},
            {"activate_on_ready": "yes"},
        ]
        for index, body in enumerate(invalid_bodies):
            response = await client.post(
                url,
                json=body,
                headers={"Idempotency-Key": f"s04-invalid-{index}"},
            )
            assert response.status_code == 422, (body, response.text)
            assert response.json()["code"] == "validation_error"
            assert "SENTINEL" not in response.text
        deep = await client.post(
            url,
            content=b"{" * 5000 + b"}" * 5000,
            headers={
                "Content-Type": "application/json",
                "Idempotency-Key": "s04-deep-json",
            },
        )
        assert deep.status_code == 422
        assert deep.json()["code"] == "validation_error"
        ready_out = (
            await client.get(
                f"/api/v1/spaces/{space['id']}/sources/{source['id']}/index-generations"
            )
        ).json()["items"][0]
        assert ready_out["dimension"] == 128
        same_config = await client.post(
            url,
            json={"dimension": 128},
            headers={"Idempotency-Key": "s04-replay-config"},
        )
        assert same_config.status_code == 202
        assert same_config.json()["generation_id"] == ready_out["generation_id"]

        queued = await client.post(
            url,
            json={"dimension": 32},
            headers={"Idempotency-Key": "s04-queued-32"},
        )
        assert queued.status_code == 202
        queued_id = queued.json()["generation_id"]
        non_ready = await client.post(
            f"/api/v1/spaces/{space['id']}/sources/{source['id']}/index-generations/"
            f"{queued_id}/activate"
        )
        assert non_ready.status_code == 409
        assert non_ready.json()["code"] == "generation_not_ready"
        missing_generation = await client.get(f"/api/v1/index-generations/{uuid4()}")
        assert missing_generation.status_code == 404
        assert missing_generation.json()["code"] == "generation_not_found"
        no_version_source = await upload_source_file(
            client,
            space["id"],
            filename="pending.txt",
            data=b"Not processed yet",
            title="Pending source",
            idempotency_key="s04-pending-source",
        )
        pending_source_id = no_version_source.json()["source_id"]
        no_version = await client.post(
            f"/api/v1/spaces/{space['id']}/sources/{pending_source_id}/reindex",
            json={},
            headers={"Idempotency-Key": "s04-no-version"},
        )
        assert no_version.status_code == 409
        assert no_version.json()["code"] == "source_not_ready"

        archived = await client.post(
            url,
            json={"dimension": 48},
            headers={"Idempotency-Key": "s04-archive-intent"},
        )
        assert archived.status_code == 202
        archived_id = archived.json()["generation_id"]
        patched = await client.patch(
            f"/api/v1/spaces/{space['id']}/sources/{source['id']}",
            json={"archived": True},
        )
        assert patched.status_code == 200
        replay_archived = await client.post(
            url,
            json={"dimension": 48},
            headers={"Idempotency-Key": "s04-archive-intent"},
        )
        assert replay_archived.status_code == 202
        assert replay_archived.json()["generation_id"] == archived_id
        rejected_archived = await client.post(
            url,
            json={"dimension": 64},
            headers={"Idempotency-Key": "s04-archive-new"},
        )
        assert rejected_archived.status_code == 409
        assert rejected_archived.json()["code"] == "source_archived"
        listed_page = await client.get(
            f"/api/v1/spaces/{space['id']}/sources/{source['id']}/index-generations",
            params={"limit": 1, "offset": 1},
        )
        assert listed_page.status_code == 200
        page_payload = listed_page.json()
        assert page_payload["pagination"] == {"limit": 1, "offset": 1, "total": 3}
        assert len(page_payload["items"]) == 1

    other_app = app_for(
        test_url,
        OWNER_A,
        storage_dir=tmp_path / "storage-2",
        embedding_dimension=256,
    )
    async with asgi_client(other_app) as client:
        source_id = source["id"]
        space_id = space["id"]
        patched = await client.patch(
            f"/api/v1/spaces/{space_id}/sources/{source_id}",
            json={"archived": False},
        )
        assert patched.status_code == 200
        first = await client.post(
            f"/api/v1/spaces/{space_id}/sources/{source_id}/reindex",
            json={},
            headers={"Idempotency-Key": "s04-settings-change"},
        )
        assert first.status_code == 202
        first_id = first.json()["generation_id"]
        assert first.json()["dimension"] == 256
        second_app = app_for(
            test_url,
            OWNER_A,
            storage_dir=tmp_path / "storage-3",
            embedding_dimension=64,
        )
        async with asgi_client(second_app) as client2:
            replay = await client2.post(
                f"/api/v1/spaces/{space_id}/sources/{source_id}/reindex",
                json={},
                headers={"Idempotency-Key": "s04-settings-change"},
            )
            assert replay.status_code == 202
            assert replay.json()["generation_id"] == first_id
            changed = await client2.post(
                f"/api/v1/spaces/{space_id}/sources/{source_id}/reindex",
                json={"dimension": 64},
                headers={"Idempotency-Key": "s04-settings-change"},
            )
            assert changed.status_code == 409
            assert changed.json()["code"] == "idempotency_conflict"
        foreign_app = app_for(test_url, OWNER_B, storage_dir=tmp_path / "storage-b")
        async with asgi_client(foreign_app) as foreign_client:
            foreign = await foreign_client.post(
                f"/api/v1/spaces/{space_id}/sources/{source_id}/reindex",
                json={},
                headers={"Idempotency-Key": "s04-foreign"},
            )
            assert foreign.status_code == 404
            assert foreign.json()["code"] == "workspace_not_found"
            foreign_list = await foreign_client.get(
                f"/api/v1/spaces/{space_id}/sources/{source_id}/index-generations"
            )
            assert foreign_list.status_code == 404
    await app.state.engine.dispose()


async def test_s04_demo_rejected_and_delete_cleans_shared_cache(
    test_url: str,
    seeded_url: str,
    tmp_path,
) -> None:
    demo_app = app_for(seeded_url, OWNER_A, storage_dir=tmp_path / "demo-storage")
    demo_id = "270e6512-9585-5ca6-8403-da3ff8cf5ef9"
    demo_source = fetch_test_scalar(
        seeded_url,
        MAIN_URL,
        f"SELECT id FROM sources WHERE workspace_id = '{demo_id}' LIMIT 1",
    )
    async with asgi_client(demo_app) as client:
        reindex = await client.post(
            f"/api/v1/spaces/{demo_id}/sources/{demo_source}/reindex",
            json={},
            headers={"Idempotency-Key": "s04-demo-reindex"},
        )
        assert reindex.status_code == 403
        assert reindex.json()["code"] == "demo_workspace_read_only"
        listed = await client.get(
            f"/api/v1/spaces/{demo_id}/sources/{demo_source}/index-generations"
        )
        assert listed.status_code == 403
        assert listed.json()["code"] == "demo_workspace_read_only"
        unknown_generation = await client.post(
            f"/api/v1/spaces/{demo_id}/sources/{demo_source}/index-generations/{uuid4()}/activate"
        )
        assert unknown_generation.status_code == 403
        assert unknown_generation.json()["code"] == "demo_workspace_read_only"
    await demo_app.state.engine.dispose()

    app = app_for(test_url, OWNER_A, storage_dir=tmp_path / "storage")
    shared = b"Shared text for cache cleanup"
    async with asgi_client(app) as client:
        space = await create_workspace(client, "S04 delete cleanup")
        space_id = space["id"]
        first = await upload_source_file(
            client,
            space_id,
            filename="a.txt",
            data=shared,
            title="Shared A",
            idempotency_key="s04-shared-a",
        )
        second = await upload_source_file(
            client,
            space_id,
            filename="b.txt",
            data=shared,
            title="Shared B",
            idempotency_key="s04-shared-b",
        )
        first_id = first.json()["source_id"]
        second_id = second.json()["source_id"]
        assert await run_worker_steps(app) == ["ready", "ready"]
        async with app.state.sessionmaker() as session:
            cache_before = int(
                (await session.execute(select(func.count(EmbeddingCache.id)))).scalar_one()
            )
            assert cache_before >= 1
            request = await session.execute(
                text(
                    "SELECT count(*) FROM chunks ch JOIN chunk_slices cs "
                    "ON cs.id = ch.chunk_slice_id WHERE cs.source_id = :s"
                ),
                {"s": UUID(second_id)},
            )
            assert int(request.scalar_one()) > 0

        deleted_a = await client.delete(f"/api/v1/spaces/{space_id}/sources/{first_id}")
        assert deleted_a.status_code == 200
        async with app.state.sessionmaker() as session:
            assert (
                int((await session.execute(select(func.count(EmbeddingCache.id)))).scalar_one())
                >= 1
            )
            second_chunks = int(
                (
                    await session.execute(
                        select(func.count(Chunk.id)).where(Chunk.source_id == UUID(second_id))
                    )
                ).scalar_one()
            )
            assert second_chunks > 0
            first_artifacts = int(
                (
                    await session.execute(
                        text(
                            "SELECT (SELECT count(*) FROM chunk_slices WHERE source_id = :s) + "
                            "(SELECT count(*) FROM index_generations WHERE source_id = :s) + "
                            "(SELECT count(*) FROM version_index_state WHERE source_id = :s)"
                        ),
                        {"s": UUID(first_id)},
                    )
                ).scalar_one()
            )
            assert first_artifacts == 0

        reindex_request = await client.post(
            f"/api/v1/spaces/{space_id}/sources/{second_id}/reindex",
            json={"dimension": 16},
            headers={"Idempotency-Key": "s04-shared-reindex"},
        )
        assert reindex_request.status_code == 202
        deleted_b = await client.delete(f"/api/v1/spaces/{space_id}/sources/{second_id}")
        assert deleted_b.status_code == 200
        async with app.state.sessionmaker() as session:
            for model_cls in (
                Chunk,
                ChunkSlice,
                Embedding,
                EmbeddingCache,
                EmbeddingCacheRef,
                IndexGeneration,
                VersionIndexState,
                IndexRequest,
            ):
                count = int(
                    (
                        await session.execute(select(func.count()).select_from(model_cls))
                    ).scalar_one()
                )
                assert count == 0, model_cls.__name__
        queued_job = await client.get(f"/api/v1/spaces/{space_id}/sources/{second_id}")
        assert queued_job.status_code == 404
    await app.state.engine.dispose()


async def test_cleanup_embedding_cache_accepts_more_than_32767_ids(
    test_url: str,
    tmp_path,
) -> None:
    from scout.indexing import cleanup_unreferenced_embedding_cache

    app = app_for(
        test_url,
        OWNER_A,
        storage_dir=tmp_path / "storage",
        embedding_dimension=8,
    )
    async with asgi_client(app) as client:
        space = await create_workspace(client, "S04 cache id limit")
    real_ids = [uuid4(), uuid4(), uuid4()]
    async with app.state.sessionmaker() as session, session.begin():
        for index, letter in enumerate(("a", "b", "c")):
            await session.execute(
                text(
                    "INSERT INTO embedding_cache (id, workspace_id, embedding_model, dimension, "
                    "normalization, text_hash, vector, created_by_job_id, "
                    "created_by_generation_id, created_at, last_used_at) VALUES "
                    "(:id, :w, 'local-hash-v1', 8, 'scout-lower-v1', :h, "
                    "CAST('[1,0,0,0,0,0,0,0]' AS vector), NULL, NULL, clock_timestamp(), "
                    "clock_timestamp())"
                ),
                {"id": real_ids[index], "w": UUID(space["id"]), "h": letter * 64},
            )
    cache_ids = real_ids + [uuid4() for _ in range(32_768 - len(real_ids))]
    async with app.state.sessionmaker() as session, session.begin():
        await cleanup_unreferenced_embedding_cache(session, cache_ids)
    async with app.state.sessionmaker() as session:
        assert int((await session.execute(select(func.count(EmbeddingCache.id)))).scalar_one()) == 0
    await app.state.engine.dispose()


async def test_s04_sql_cosine_zero_and_database_triggers(
    test_url: str,
    tmp_path,
) -> None:
    from scout.vector import cosine_similarity

    app = app_for(test_url, OWNER_A, storage_dir=tmp_path / "storage")
    async with asgi_client(app) as client:
        space = await create_workspace(client, "S04 SQL")
        source = await import_source(
            client, space["id"], title="Sync indexed", content="Alpha beta gamma"
        )
        listed = await client.get(
            f"/api/v1/spaces/{space['id']}/sources/{source['id']}/index-generations"
        )
        assert listed.status_code == 200
        gen = listed.json()["items"][0]
        assert gen["stage"] == "ready" and gen["is_active"] is True
        version_id = gen["source_version_id"]

    async with app.state.sessionmaker() as session:
        rows = (
            await session.execute(
                text(
                    """
                    SELECT label, score FROM (
                        SELECT 'a' AS label, 1 - (CAST('[1,0,0]' AS vector) <=>
                            CAST('[1,0,0]' AS vector)) AS score
                        UNION ALL
                        SELECT 'b', 1 - (CAST('[0.9,0.1,0]' AS vector) <=>
                            CAST('[1,0,0]' AS vector))
                        UNION ALL
                        SELECT 'c', 1 - (CAST('[0,1,0]' AS vector) <=>
                            CAST('[1,0,0]' AS vector))
                    ) scores ORDER BY score DESC
                    """
                )
            )
        ).all()
        assert [row.label for row in rows] == ["a", "b", "c"]
        assert abs(float(rows[0].score) - 1.0) < 1e-9
        zero = (
            await session.execute(
                text(
                    "SELECT CASE WHEN vector_norm(CAST('[0,0,0]' AS vector)) = 0 THEN NULL "
                    "ELSE 1 - (CAST('[0,0,0]' AS vector) <=> CAST('[1,0,0]' AS vector)) END"
                )
            )
        ).scalar_one()
        assert zero is None
        assert cosine_similarity([1.0, 0.0, 0.0], [0.0, 0.0, 0.0]) is None

        embeddings = list(
            (
                await session.execute(
                    select(Embedding).where(
                        Embedding.index_generation_id == UUID(gen["generation_id"])
                    )
                )
            )
            .scalars()
            .all()
        )
        assert embeddings
        assert list(embeddings[0].vector)
        with pytest.raises(SQLAlchemyError):
            await session.execute(
                text("UPDATE embeddings SET vector = CAST(:v AS vector) WHERE id = :id"),
                {"v": "[1.0]", "id": embeddings[0].id},
            )
        await session.rollback()
        generation = await session.get(IndexGeneration, UUID(gen["generation_id"]))
        assert generation is not None and generation.stage == "ready"
        with pytest.raises(SQLAlchemyError):
            await session.execute(
                text(
                    "INSERT INTO embeddings (id, workspace_id, source_id, source_version_id, "
                    "chunk_slice_id, index_generation_id, chunk_id, vector, created_at) "
                    "VALUES (gen_random_uuid(), :w, :s, :v, :slice, :gen, :chunk, "
                    "CAST('[1.0]' AS vector), clock_timestamp())"
                ),
                {
                    "w": generation.workspace_id,
                    "s": generation.source_id,
                    "v": version_id,
                    "slice": generation.chunk_slice_id,
                    "gen": generation.id,
                    "chunk": embeddings[0].chunk_id,
                },
            )
        await session.rollback()
        generation = await session.get(IndexGeneration, UUID(gen["generation_id"]))
        assert generation is not None
        with pytest.raises(SQLAlchemyError):
            await session.execute(
                text("UPDATE index_generations SET dimension = 16 WHERE id = :id"),
                {"id": generation.id},
            )
        await session.rollback()
    await app.state.engine.dispose()
