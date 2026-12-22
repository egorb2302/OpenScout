import asyncio
import threading
import time
from collections.abc import Sequence
from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest
from sqlalchemy import func, select, text

from scout.corpus.text import normalize_text
from scout.embedding import EmbeddingError, EmbeddingModel, LocalHashEmbeddingModel
from scout.indexing import (
    build_chunks,
    embed_chunks_fenced,
    ensure_chunk_slice,
    resolve_index_config,
)
from scout.models import (
    Chunk,
    ChunkSlice,
    Embedding,
    EmbeddingCache,
    EmbeddingCacheRef,
    IndexGeneration,
    IngestionJob,
    VersionIndexState,
)
from scout.storage import Storage
from scout.vector import vector_literal
from scout.worker import (
    _fail_claimed_generation,
    _publish_generation,
    _remove_job_refs_and_cache,
    claim_next_generation,
    process_next_job,
    reap_exhausted_generations,
)
from tests.s02_support import OWNER_A, TEXT_A, app_for, create_workspace, import_source
from tests.s03_support import run_worker_steps, upload_source_file, upload_version_file
from tests.s04_support import generation_rows, run_generation_steps
from tests.support import asgi_client, execute_test_sql

MAIN_URL = "postgresql+asyncpg://scout:scout@127.0.0.1:55432/scout"


class CountingModel:
    model_id = "local-hash-v1"

    def __init__(self, dimension: int) -> None:
        self.dimension = dimension
        self.calls = 0
        self.texts = 0

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        self.calls += 1
        self.texts += len(texts)
        return LocalHashEmbeddingModel(self.dimension).embed(texts)


class BlockingSecondBatchModel(CountingModel):
    def __init__(self, dimension: int) -> None:
        super().__init__(dimension)
        self.blocked = threading.Event()
        self.release = threading.Event()

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        if self.calls == 1:
            self.blocked.set()
            self.release.wait(timeout=10)
        return super().embed(texts)


async def _expire_generation_lease(app, generation_id: str) -> None:
    async with app.state.sessionmaker() as session, session.begin():
        await session.execute(
            text(
                "UPDATE index_generations SET lease_until = clock_timestamp() "
                "- interval '2 seconds' WHERE id = :id"
            ),
            {"id": UUID(generation_id)},
        )


async def _process_one_job(app, model: EmbeddingModel) -> str | None:
    return await process_next_job(
        app.state.sessionmaker,
        Storage(app.state.settings.storage_dir),
        app.state.settings,
        embedding_model=model,
    )


async def test_s04_activation_expected_revision_aba_and_late_build(
    test_url: str,
    tmp_path,
) -> None:
    app = app_for(test_url, OWNER_A, storage_dir=tmp_path / "storage")
    async with asgi_client(app) as client:
        space = await create_workspace(client, "S04 activation")
        uploaded = await upload_source_file(
            client,
            space["id"],
            filename="doc.txt",
            data=b"Alpha beta gamma delta",
            title="Activation source",
            idempotency_key="s04-activation-src",
        )
        source_id = uploaded.json()["source_id"]
        assert await run_worker_steps(app) == ["ready"]
        gen_a = (
            await client.get(f"/api/v1/spaces/{space['id']}/sources/{source_id}/index-generations")
        ).json()["items"][0]
        active_a_id = gen_a["generation_id"]
        request_b = await client.post(
            f"/api/v1/spaces/{space['id']}/sources/{source_id}/reindex",
            json={"dimension": 16, "activate_on_ready": True},
            headers={"Idempotency-Key": "s04-act-b"},
        )
        assert request_b.status_code == 202
        gen_b_id = request_b.json()["generation_id"]
        reactivate_a = await client.post(
            f"/api/v1/spaces/{space['id']}/sources/{source_id}/index-generations/"
            f"{active_a_id}/activate"
        )
        assert reactivate_a.status_code == 200
        assert reactivate_a.json()["is_active"] is True
        async with app.state.sessionmaker() as session:
            state = (
                await session.execute(
                    select(VersionIndexState).where(
                        VersionIndexState.source_version_id == UUID(gen_a["source_version_id"])
                    )
                )
            ).scalar_one()
            assert state.activation_revision == 2
        assert await run_generation_steps(app) == ["ready"]
        gen_b = (await client.get(f"/api/v1/index-generations/{gen_b_id}")).json()
        assert gen_b["stage"] == "ready"
        assert gen_b["is_active"] is False
        active_now = (
            await client.get(f"/api/v1/spaces/{space['id']}/sources/{source_id}/index-generations")
        ).json()["items"]
        assert [item["generation_id"] for item in active_now if item["is_active"]] == [active_a_id]

        request_c = await client.post(
            f"/api/v1/spaces/{space['id']}/sources/{source_id}/reindex",
            json={"dimension": 24, "activate_on_ready": True},
            headers={"Idempotency-Key": "s04-act-c"},
        )
        assert request_c.status_code == 202
        gen_c_id = request_c.json()["generation_id"]
        assert await run_generation_steps(app) == ["ready"]
        gen_c = (await client.get(f"/api/v1/index-generations/{gen_c_id}")).json()
        assert gen_c["stage"] == "ready"
        assert gen_c["is_active"] is True
        listed = (
            await client.get(f"/api/v1/spaces/{space['id']}/sources/{source_id}/index-generations")
        ).json()["items"]
        assert [item["generation_id"] for item in listed if item["is_active"]] == [gen_c_id]
        async with app.state.sessionmaker() as session:
            state = (
                await session.execute(
                    select(VersionIndexState).where(
                        VersionIndexState.source_version_id == UUID(gen_a["source_version_id"])
                    )
                )
            ).scalar_one()
            assert state.activation_revision == 3
    await app.state.engine.dispose()


async def test_s04_cache_reuse_replay_and_retryable_failure_no_new_model_calls(
    test_url: str,
    tmp_path,
) -> None:
    app = app_for(
        test_url,
        OWNER_A,
        storage_dir=tmp_path / "storage",
        embedding_dimension=8,
        job_max_attempts=3,
    )
    model = CountingModel(8)
    async with asgi_client(app) as client:
        space = await create_workspace(client, "S04 cache")
        first = await upload_source_file(
            client,
            space["id"],
            filename="a.txt",
            data=b"one two three four five six seven",
            title="Cache A",
            idempotency_key="s04-cache-a",
        )
        second = await upload_source_file(
            client,
            space["id"],
            filename="b.txt",
            data=b"one two three four five six seven",
            title="Cache B",
            idempotency_key="s04-cache-b",
        )
        assert first.status_code == 202 and second.status_code == 202
        assert await _process_one_job(app, model) == "ready"
        calls_after_first = (model.calls, model.texts)
        assert calls_after_first[0] == 1 and calls_after_first[1] >= 1
        assert await _process_one_job(app, model) == "ready"
        assert (model.calls, model.texts) == calls_after_first
        rows = await generation_rows(app)
        counts = sorted(row.model_input_count for row in rows)
        assert counts == [0, calls_after_first[1]]
        assert len(list(Storage(app.state.settings.storage_dir).scan_original_keys())) == 2

        source_id = first.json()["source_id"]
        replay = await client.post(
            f"/api/v1/spaces/{space['id']}/sources/{source_id}/reindex",
            json={},
            headers={"Idempotency-Key": "s04-cache-replay"},
        )
        assert replay.status_code == 202
        generation_id = replay.json()["generation_id"]
        waited = await run_generation_steps(app, embedding_model=model)
        assert waited == []
        assert (model.calls, model.texts) == calls_after_first

        version_upload = await upload_version_file(
            client,
            space["id"],
            source_id,
            filename="v2.txt",
            data=b"unique retryable text alpha beta",
            idempotency_key="s04-retry-version",
        )
        assert version_upload.status_code == 202
        version_job = version_upload.json()["job_id"]
        archived = await client.patch(
            f"/api/v1/spaces/{space['id']}/sources/{source_id}",
            json={"archived": True},
        )
        assert archived.status_code == 200
        assert await _process_one_job(app, model) == "failed"
        failed_job = (await client.get(f"/api/v1/jobs/{version_job}")).json()
        assert failed_job["stage"] == "failed"
        assert failed_job["error_code"] == "source_archived"
        assert failed_job["retryable"] is False
        calls_after_failed = (model.calls, model.texts)
        assert calls_after_failed[0] > calls_after_first[0]
        async with app.state.sessionmaker() as session:
            refs_count = int(
                (
                    await session.execute(
                        select(func.count(EmbeddingCacheRef.id)).where(
                            EmbeddingCacheRef.job_id == UUID(version_job)
                        )
                    )
                ).scalar_one()
            )
            assert refs_count > 0
        unarchived = await client.patch(
            f"/api/v1/spaces/{space['id']}/sources/{source_id}",
            json={"archived": False},
        )
        assert unarchived.status_code == 200
        retried = await client.post(f"/api/v1/jobs/{version_job}/retry")
        assert retried.status_code == 202
        assert await _process_one_job(app, model) == "ready"
        assert (model.calls, model.texts) == calls_after_failed
        async with app.state.sessionmaker() as session:
            refs_after = int(
                (
                    await session.execute(
                        select(func.count(EmbeddingCacheRef.id)).where(
                            EmbeddingCacheRef.job_id == UUID(version_job)
                        )
                    )
                ).scalar_one()
            )
            assert refs_after == 0
        assert generation_id
    await app.state.engine.dispose()


async def test_s04_generation_retryable_failure_activation_and_refs_kept(
    test_url: str,
    tmp_path,
) -> None:
    app = app_for(
        test_url,
        OWNER_A,
        storage_dir=tmp_path / "storage",
        embedding_dimension=8,
        job_max_attempts=3,
    )
    async with asgi_client(app) as client:
        space = await create_workspace(client, "S04 gen retry")
        source = await import_source(client, space["id"], title="Legacy source", content=TEXT_A)
        assert (
            await client.post(
                f"/api/v1/spaces/{space['id']}/sources/{source['id']}/reindex",
                json={"dimension": 24, "activate_on_ready": True},
                headers={"Idempotency-Key": "s04-gen-initial"},
            )
        ).status_code == 202
        assert await run_generation_steps(app) == ["ready"]
        active_gen = (
            await client.get(
                f"/api/v1/spaces/{space['id']}/sources/{source['id']}/index-generations"
            )
        ).json()["items"][0]
        archived = await client.patch(
            f"/api/v1/spaces/{space['id']}/sources/{source['id']}",
            json={"archived": True},
        )
        assert archived.status_code == 200
        request = await client.post(
            f"/api/v1/spaces/{space['id']}/sources/{source['id']}/reindex",
            json={"dimension": 16},
            headers={"Idempotency-Key": "s04-gen-dim16"},
        )
        assert request.status_code == 409
        assert request.json()["code"] == "source_archived"
        async with app.state.sessionmaker() as session, session.begin():
            version_id = (
                await session.execute(
                    select(VersionIndexState.source_version_id).where(
                        VersionIndexState.active_generation_id == UUID(active_gen["generation_id"])
                    )
                )
            ).scalar_one()
            from scout.indexing import resolve_index_config

            manual_config = resolve_index_config(app.state.settings, {"dimension": 16})
            generation = IndexGeneration(
                id=uuid4(),
                workspace_id=UUID(space["id"]),
                owner_id=OWNER_A,
                source_id=UUID(source["id"]),
                source_version_id=version_id,
                index_config_id=manual_config.config_id,
                embedding_model="local-hash-v1",
                dimension=16,
                metric="cosine",
                tokenizer_id="scout-token-v1",
                chunker_revision="paragraph-heading-v1",
                max_tokens=450,
                overlap_tokens=60,
                normalization="scout-lower-v1",
                stage="queued",
                error_code=None,
                attempt=0,
                max_attempts=3,
                claim_epoch=0,
                lease_until=None,
                lease_renewed_at=None,
                checkpoint={},
                chunk_slice_id=None,
                chunk_count=0,
                embedding_count=0,
                model_input_count=0,
                activate_on_ready=True,
                expected_active_generation_id=UUID(active_gen["generation_id"]),
                expected_activation_revision=1,
                created_at=func.clock_timestamp(),
                updated_at=func.clock_timestamp(),
                completed_at=None,
            )
            session.add(generation)
            await session.flush()
            gen_id = generation.id
        assert await run_generation_steps(app) == ["failed"]
        failed = (await client.get(f"/api/v1/index-generations/{gen_id}")).json()
        assert failed["stage"] == "failed"
        assert failed["error_code"] == "source_archived"
        assert failed["retryable"] is True
        async with app.state.sessionmaker() as session:
            refs = int(
                (
                    await session.execute(
                        select(func.count(EmbeddingCacheRef.id)).where(
                            EmbeddingCacheRef.generation_id == gen_id
                        )
                    )
                ).scalar_one()
            )
            assert refs > 0
        unarchived = await client.patch(
            f"/api/v1/spaces/{space['id']}/sources/{source['id']}",
            json={"archived": False},
        )
        assert unarchived.status_code == 200
        requeued = await client.post(
            f"/api/v1/spaces/{space['id']}/sources/{source['id']}/reindex",
            json={"dimension": 16, "activate_on_ready": True},
            headers={"Idempotency-Key": "s04-gen-requeue"},
        )
        assert requeued.status_code == 202
        assert requeued.json()["generation_id"] == str(gen_id)
        assert requeued.json()["stage"] == "queued"
        model = CountingModel(16)
        assert await run_generation_steps(app, embedding_model=model) == ["ready"]
        assert model.calls == 0
        ready = (await client.get(f"/api/v1/index-generations/{gen_id}")).json()
        assert ready["stage"] == "ready"
        assert ready["is_active"] is True
    await app.state.engine.dispose()


async def test_s04_delete_during_embedding_cleans_refs_cache_and_stale_worker(
    test_url: str,
    tmp_path,
) -> None:
    app = app_for(
        test_url,
        OWNER_A,
        storage_dir=tmp_path / "storage",
        embedding_dimension=8,
        embedding_cache_batch_size=1,
    )
    model = BlockingSecondBatchModel(8)
    async with asgi_client(app) as client:
        space = await create_workspace(client, "S04 delete embedding")
        uploaded = await upload_source_file(
            client,
            space["id"],
            filename="doc.txt",
            data=(
                b"# One\n\nFirst paragraph words.\n\n# Two\n\n"
                b"Second paragraph words.\n\n# Three\n\nThird."
            ),
            title="Delete during embedding",
            idempotency_key="s04-delete-embed",
        )
        assert uploaded.status_code == 202
        job_id = uploaded.json()["job_id"]
        source_id = uploaded.json()["source_id"]
        task = asyncio.create_task(_process_one_job(app, model))
        assert await asyncio.to_thread(model.blocked.wait, 10)
        deleted = await client.delete(f"/api/v1/spaces/{space['id']}/sources/{source_id}")
        assert deleted.status_code == 200
        model.release.set()
        outcome = await task
        assert outcome == "stale"
        job = (await client.get(f"/api/v1/jobs/{job_id}")).json()
        assert job["stage"] == "cancelled"
        async with app.state.sessionmaker() as session:
            for model_cls in (Chunk, ChunkSlice, Embedding, EmbeddingCache, EmbeddingCacheRef):
                count = int(
                    (
                        await session.execute(select(func.count()).select_from(model_cls))
                    ).scalar_one()
                )
                assert count == 0, model_cls.__name__
            generations = int(
                (await session.execute(select(func.count(IndexGeneration.id)))).scalar_one()
            )
            assert generations == 0
    await app.state.engine.dispose()


async def test_s04_generation_claim_epoch_stale_worker_and_reaper(
    test_url: str,
    tmp_path,
) -> None:
    app = app_for(
        test_url,
        OWNER_A,
        storage_dir=tmp_path / "storage",
        embedding_dimension=8,
        job_max_attempts=2,
    )
    async with asgi_client(app) as client:
        space = await create_workspace(client, "S04 generation lease")
        source = await import_source(client, space["id"], title="Lease source", content=TEXT_A)
        request = await client.post(
            f"/api/v1/spaces/{space['id']}/sources/{source['id']}/reindex",
            json={"dimension": 16, "activate_on_ready": True},
            headers={"Idempotency-Key": "s04-gen-lease"},
        )
        assert request.status_code == 202
        gen_id = request.json()["generation_id"]
        claimed1 = await claim_next_generation(app.state.sessionmaker, 1)
        assert claimed1 is not None and claimed1.generation_id == UUID(gen_id)
        await _expire_generation_lease(app, gen_id)
        claimed2 = await claim_next_generation(app.state.sessionmaker, 1)
        assert claimed2 is not None
        assert claimed2.attempt == 2 and claimed2.claim_epoch == claimed1.claim_epoch + 1
        stale = await _fail_claimed_generation(app.state.sessionmaker, claimed1, "internal_error")
        assert stale == "stale"
        stale_publish = await _publish_generation(
            app.state.sessionmaker,
            claimed1,
            "x",
            None,
            "plain-v1",
            [],
            package_config(),
            {},
        )
        assert stale_publish == "stale"
        async with app.state.sessionmaker() as session:
            row = await session.get(IndexGeneration, UUID(gen_id))
            assert row is not None
            assert row.stage == "chunking" and row.attempt == 2
        await _expire_generation_lease(app, gen_id)
        reaped = await reap_exhausted_generations(app.state.sessionmaker)
        assert reaped == 1
        gen = (await client.get(f"/api/v1/index-generations/{gen_id}")).json()
        assert gen["stage"] == "failed"
        assert gen["error_code"] == "attempts_exhausted"
        assert gen["retryable"] is False
    await app.state.engine.dispose()


def package_config():
    from scout.embedding import LocalHashEmbeddingModel
    from scout.indexing import IndexConfig

    model = LocalHashEmbeddingModel(8)
    return IndexConfig(
        embedding_model=model.model_id,
        dimension=8,
        metric="cosine",
        tokenizer_id="scout-token-v1",
        chunker_revision="paragraph-heading-v1",
        max_tokens=450,
        overlap_tokens=60,
    )


async def test_s04_sync_import_and_append_index_and_reuse_cache(
    test_url: str,
    tmp_path,
) -> None:
    app = app_for(test_url, OWNER_A, storage_dir=tmp_path / "storage")
    async with asgi_client(app) as client:
        space = await create_workspace(client, "S04 sync")
        first = await import_source(client, space["id"], title="Sync A", content=TEXT_A)
        await import_source(client, space["id"], title="Sync B", content=TEXT_A)
        assert first["current_version_id"] is not None
        async with app.state.sessionmaker() as session:
            rows = list(
                (
                    await session.execute(
                        select(IndexGeneration).order_by(IndexGeneration.created_at)
                    )
                )
                .scalars()
                .all()
            )
            assert len(rows) == 2
            assert all(row.stage == "ready" for row in rows)
            counts = sorted(row.model_input_count for row in rows)
            assert counts[0] == 0 and counts[1] > 0
            chunks = list((await session.execute(select(Chunk))).scalars().all())
            assert chunks and all(chunk.page is None for chunk in chunks)
            states = list((await session.execute(select(VersionIndexState))).scalars().all())
            assert len(states) == 2
        appended = await client.post(
            f"/api/v1/spaces/{space['id']}/sources/{first['id']}/versions",
            json={"content": TEXT_A, "title": "Sync A v2"},
        )
        assert appended.status_code == 201, appended.text
        async with app.state.sessionmaker() as session:
            states = int(
                (
                    await session.execute(select(func.count(VersionIndexState.source_version_id)))
                ).scalar_one()
            )
            assert states == 3
            latest = (
                await session.execute(
                    select(IndexGeneration).order_by(IndexGeneration.created_at.desc()).limit(1)
                )
            ).scalar_one()
            assert latest.stage == "ready" and latest.model_input_count == 0
    await app.state.engine.dispose()


async def test_s04_index_limit_exceeded_fails_job_without_partial_rows(
    test_url: str,
    tmp_path,
) -> None:
    app = app_for(
        test_url,
        OWNER_A,
        storage_dir=tmp_path / "storage",
        embedding_dimension=2048,
        chunk_max_tokens=250,
        chunk_overlap_tokens=60,
    )
    async with asgi_client(app) as client:
        space = await create_workspace(client, "S04 limits")
        uploaded = await upload_source_file(
            client,
            space["id"],
            filename="huge-bang.txt",
            data=("!" * 300_000).encode(),
            title="Too many chunks",
            idempotency_key="s04-too-many-chunks",
        )
        assert uploaded.status_code == 202, uploaded.text
        job_id = uploaded.json()["job_id"]
        assert await run_worker_steps(app) == ["failed"]
        job = (await client.get(f"/api/v1/jobs/{job_id}")).json()
        assert job["stage"] == "failed"
        assert job["error_code"] == "index_limit_exceeded"
        assert job["retryable"] is False
        async with app.state.sessionmaker() as session:
            for model_cls in (Chunk, ChunkSlice, Embedding, IndexGeneration, EmbeddingCache):
                count = int(
                    (
                        await session.execute(select(func.count()).select_from(model_cls))
                    ).scalar_one()
                )
                assert count == 0, model_cls.__name__
    await app.state.engine.dispose()


async def test_s04_concurrent_cache_miss_is_coordinated_once(
    test_url: str,
    tmp_path,
) -> None:
    app = app_for(
        test_url,
        OWNER_A,
        storage_dir=tmp_path / "storage",
        embedding_dimension=8,
        embedding_cache_batch_size=64,
    )
    async with asgi_client(app) as client:
        space = await create_workspace(client, "S04 concurrent cache")
        first = await upload_source_file(
            client,
            space["id"],
            filename="a.txt",
            data=b"same words for concurrent cache",
            title="Concurrent A",
            idempotency_key="s04-concurrent-a",
        )
        second = await upload_source_file(
            client,
            space["id"],
            filename="b.txt",
            data=b"same words for concurrent cache",
            title="Concurrent B",
            idempotency_key="s04-concurrent-b",
        )
        assert first.status_code == 202 and second.status_code == 202

    class BlockingModel(CountingModel):
        def __init__(self, dimension: int) -> None:
            super().__init__(dimension)
            self.entered = threading.Event()
            self.release = threading.Event()

        def embed(self, texts: Sequence[str]) -> list[list[float]]:
            self.entered.set()
            self.release.wait(timeout=10)
            return super().embed(texts)

    model = BlockingModel(8)
    task1 = asyncio.create_task(_process_one_job(app, model))
    assert await asyncio.to_thread(model.entered.wait, 10)
    task2 = asyncio.create_task(_process_one_job(app, model))
    await asyncio.sleep(0.3)
    assert not task2.done()
    model.release.set()
    outcomes = await asyncio.gather(task1, task2)
    assert outcomes == ["ready", "ready"]
    assert model.calls == 1
    assert model.texts == 1
    rows = await generation_rows(app)
    assert len(rows) == 2
    assert sorted(row.model_input_count for row in rows) == [0, 1]
    await app.state.engine.dispose()


async def test_s04_source_delete_keeps_cache_referenced_by_other_active_job(
    test_url: str,
    tmp_path,
) -> None:
    app = app_for(test_url, OWNER_A, storage_dir=tmp_path / "storage")
    async with asgi_client(app) as client:
        space = await create_workspace(client, "S04 delete cache refs")
        source_a = await import_source(client, space["id"], title="Source A", content=TEXT_A)
        source_b = await upload_source_file(
            client,
            space["id"],
            filename="b.txt",
            data=TEXT_A.encode(),
            title="Source B",
            idempotency_key="s04-delete-cache-b",
        )
        job_b = UUID(source_b.json()["job_id"])
        source_b_id = source_b.json()["source_id"]
        async with app.state.sessionmaker() as session, session.begin():
            cache_ids = list((await session.execute(select(EmbeddingCache.id))).scalars().all())
            assert cache_ids
            for cache_id in cache_ids:
                await session.execute(
                    text(
                        "INSERT INTO embedding_cache_refs (id, cache_id, job_id, "
                        "generation_id, created_at) VALUES (:id, :cache, :job, NULL, "
                        "clock_timestamp())"
                    ),
                    {"id": uuid4(), "cache": cache_id, "job": job_b},
                )
        deleted_a = await client.delete(f"/api/v1/spaces/{space['id']}/sources/{source_a['id']}")
        assert deleted_a.status_code == 200
        async with app.state.sessionmaker() as session:
            assert int(
                (await session.execute(select(func.count(EmbeddingCache.id)))).scalar_one()
            ) == len(cache_ids)
            assert int(
                (
                    await session.execute(
                        select(func.count(EmbeddingCacheRef.id)).where(
                            EmbeddingCacheRef.job_id == job_b
                        )
                    )
                ).scalar_one()
            ) == len(cache_ids)
        deleted_b = await client.delete(f"/api/v1/spaces/{space['id']}/sources/{source_b_id}")
        assert deleted_b.status_code == 200
        async with app.state.sessionmaker() as session:
            assert (
                int((await session.execute(select(func.count(EmbeddingCache.id)))).scalar_one())
                == 0
            )
            assert (
                int((await session.execute(select(func.count(EmbeddingCacheRef.id)))).scalar_one())
                == 0
            )
    await app.state.engine.dispose()


async def test_s04_worker_once_processes_job_and_generation_in_one_cycle(
    test_url: str,
    tmp_path,
) -> None:
    from scout.worker import run_worker_once

    app = app_for(
        test_url,
        OWNER_A,
        storage_dir=tmp_path / "storage",
        embedding_dimension=8,
    )
    async with asgi_client(app) as client:
        space = await create_workspace(client, "S04 fair cycle")
        source = await import_source(client, space["id"], title="Fair source", content=TEXT_A)
        queued_job = await upload_source_file(
            client,
            space["id"],
            filename="job.txt",
            data=b"Queue job and generation together",
            title="Queued job",
            idempotency_key="s04-fair-job",
        )
        assert queued_job.status_code == 202
        reindex = await client.post(
            f"/api/v1/spaces/{space['id']}/sources/{source['id']}/reindex",
            json={"dimension": 16},
            headers={"Idempotency-Key": "s04-fair-generation"},
        )
        assert reindex.status_code == 202
        generation_id = reindex.json()["generation_id"]
        processed = await run_worker_once(app.state.settings)
        assert processed is True
        job_out = (await client.get(f"/api/v1/jobs/{queued_job.json()['job_id']}")).json()
        gen_out = (await client.get(f"/api/v1/index-generations/{generation_id}")).json()
        assert job_out["stage"] == "ready"
        assert gen_out["stage"] == "ready"
    await app.state.engine.dispose()


async def test_s04_legacy_job_empty_index_config_is_persisted_at_claim(
    test_url: str,
    tmp_path,
) -> None:
    app = app_for(
        test_url,
        OWNER_A,
        storage_dir=tmp_path / "storage",
        embedding_dimension=16,
    )
    async with asgi_client(app) as client:
        space = await create_workspace(client, "S04 legacy config")
        uploaded = await upload_source_file(
            client,
            space["id"],
            filename="legacy.txt",
            data=b"Legacy job without config snapshot",
            title="Legacy job",
            idempotency_key="s04-legacy-config",
        )
        assert uploaded.status_code == 202
        job_id = uploaded.json()["job_id"]
    execute_test_sql(
        test_url,
        MAIN_URL,
        f"UPDATE ingestion_jobs SET index_config = '{{}}'::jsonb WHERE id = '{job_id}'",
    )
    assert await run_worker_steps(app) == ["ready"]
    async with app.state.sessionmaker() as session:
        job = await session.get(IngestionJob, UUID(job_id))
        assert job is not None
        assert job.index_config["dimension"] == 16
        assert job.index_config["index_config_id"]
        rows = await generation_rows(app)
        assert len(rows) == 1
        assert rows[0].dimension == 16 and rows[0].stage == "ready"
    await app.state.engine.dispose()


async def test_s04_generation_heartbeat_renews_lease_during_slow_embedding(
    test_url: str,
    tmp_path,
) -> None:
    from scout.worker import process_claimed_generation

    app = app_for(
        test_url,
        OWNER_A,
        storage_dir=tmp_path / "storage",
        embedding_dimension=8,
        job_lease_seconds=1,
    )
    async with asgi_client(app) as client:
        space = await create_workspace(client, "S04 generation heartbeat")
        source = await import_source(client, space["id"], title="Heartbeat source", content=TEXT_A)
        request = await client.post(
            f"/api/v1/spaces/{space['id']}/sources/{source['id']}/reindex",
            json={"dimension": 16},
            headers={"Idempotency-Key": "s04-gen-heartbeat"},
        )
        assert request.status_code == 202
        gen_id = request.json()["generation_id"]

        class SlowModel(CountingModel):
            def embed(self, texts: Sequence[str]) -> list[list[float]]:
                time.sleep(1.6)
                return super().embed(texts)

        claimed = await claim_next_generation(app.state.sessionmaker, 1)
        assert claimed is not None
        outcome = await process_claimed_generation(
            app.state.sessionmaker,
            app.state.settings,
            claimed,
            embedding_model=SlowModel(16),
        )
        assert outcome == "ready"
        row = (await client.get(f"/api/v1/index-generations/{gen_id}")).json()
        assert row["stage"] == "ready"
    await app.state.engine.dispose()


async def test_s04_delete_during_generation_leaves_no_partial_rows(
    test_url: str,
    tmp_path,
) -> None:
    app = app_for(
        test_url,
        OWNER_A,
        storage_dir=tmp_path / "storage",
        embedding_dimension=8,
    )
    async with asgi_client(app) as client:
        space = await create_workspace(client, "S04 delete generation")
        source = await import_source(client, space["id"], title="Delete gen source", content=TEXT_A)
        request = await client.post(
            f"/api/v1/spaces/{space['id']}/sources/{source['id']}/reindex",
            json={"dimension": 16, "activate_on_ready": True},
            headers={"Idempotency-Key": "s04-delete-generation"},
        )
        assert request.status_code == 202
        gen_id = UUID(request.json()["generation_id"])
        claimed = await claim_next_generation(app.state.sessionmaker, 30)
        assert claimed is not None and claimed.generation_id == gen_id
        deleted = await client.delete(f"/api/v1/spaces/{space['id']}/sources/{source['id']}")
        assert deleted.status_code == 200
        from scout.worker import process_claimed_generation

        outcome = await process_claimed_generation(
            app.state.sessionmaker,
            app.state.settings,
            claimed,
            embedding_model=CountingModel(16),
        )
        assert outcome == "stale"
        async with app.state.sessionmaker() as session:
            assert await session.get(IndexGeneration, gen_id) is None
            assert await session.get(VersionIndexState, UUID(source["current_version_id"])) is None
            assert (
                int(
                    (
                        await session.execute(
                            select(func.count(Chunk.id)).where(
                                Chunk.source_id == UUID(source["id"])
                            )
                        )
                    ).scalar_one()
                )
                == 0
            )
    await app.state.engine.dispose()


async def test_s04_sequential_terminal_consumers_remove_unreferenced_cache(
    test_url: str,
    tmp_path,
) -> None:
    app = app_for(test_url, OWNER_A, storage_dir=tmp_path / "storage")
    cache_vector = vector_literal([0.1] * 8)
    async with asgi_client(app) as client:
        space = await create_workspace(client, "S04 cache refs")
        first = await upload_source_file(
            client,
            space["id"],
            filename="a.txt",
            data=b"Cache consumer text",
            title="Consumer A",
            idempotency_key="s04-consumer-a",
        )
        second = await upload_source_file(
            client,
            space["id"],
            filename="b.txt",
            data=b"Second consumer text",
            title="Consumer B",
            idempotency_key="s04-consumer-b",
        )
        job_a = UUID(first.json()["job_id"])
        job_b = UUID(second.json()["job_id"])
    async with app.state.sessionmaker() as session, session.begin():
        cache = EmbeddingCache(
            id=uuid4(),
            workspace_id=UUID(space["id"]),
            embedding_model="local-hash-v1",
            dimension=8,
            normalization="scout-lower-v1",
            text_hash="a" * 64,
            vector=[],
            created_by_job_id=job_a,
            created_by_generation_id=None,
            created_at=func.clock_timestamp(),
            last_used_at=func.clock_timestamp(),
        )
        await session.execute(
            text(
                "INSERT INTO embedding_cache (id, workspace_id, embedding_model, dimension, "
                "normalization, text_hash, vector, created_by_job_id, created_by_generation_id, "
                "created_at, last_used_at) VALUES (:id, :w, 'local-hash-v1', 8, "
                "'scout-lower-v1', :h, CAST(:v AS vector), :job, NULL, clock_timestamp(), "
                "clock_timestamp())"
            ),
            {
                "id": cache.id,
                "w": UUID(space["id"]),
                "h": cache.text_hash,
                "v": cache_vector,
                "job": job_a,
            },
        )
        for job_id in (job_a, job_b):
            await session.execute(
                text(
                    "INSERT INTO embedding_cache_refs (id, cache_id, job_id, generation_id, "
                    "created_at) VALUES (:id, :cache, :job, NULL, clock_timestamp())"
                ),
                {"id": uuid4(), "cache": cache.id, "job": job_id},
            )
        cache_id = cache.id
    async with app.state.sessionmaker() as session, session.begin():
        await _remove_job_refs_and_cache(session, job_a)
    async with app.state.sessionmaker() as session:
        assert await session.get(EmbeddingCache, cache_id) is not None
        assert (await session.get(IngestionJob, job_b)) is not None
    async with app.state.sessionmaker() as session, session.begin():
        await _remove_job_refs_and_cache(session, job_b)
    async with app.state.sessionmaker() as session:
        assert await session.get(EmbeddingCache, cache_id) is None
    await app.state.engine.dispose()


async def test_s04_delete_generation_during_model_call_returns_stale(
    test_url: str,
    tmp_path,
) -> None:
    from scout.worker import process_claimed_generation

    app = app_for(
        test_url,
        OWNER_A,
        storage_dir=tmp_path / "storage",
        embedding_dimension=8,
    )

    class BlockingModel(CountingModel):
        def __init__(self, dimension: int) -> None:
            super().__init__(dimension)
            self.entered = threading.Event()
            self.release = threading.Event()

        def embed(self, texts: Sequence[str]) -> list[list[float]]:
            self.entered.set()
            assert self.release.wait(timeout=10)
            return super().embed(texts)

    async with asgi_client(app) as client:
        space = await create_workspace(client, "S04 delete during model")
        source = await import_source(client, space["id"], title="Model delete", content=TEXT_A)
        request = await client.post(
            f"/api/v1/spaces/{space['id']}/sources/{source['id']}/reindex",
            json={"dimension": 16, "activate_on_ready": True},
            headers={"Idempotency-Key": "s04-model-delete-generation"},
        )
        assert request.status_code == 202
        gen_id = UUID(request.json()["generation_id"])
        claimed = await claim_next_generation(app.state.sessionmaker, 30)
        assert claimed is not None and claimed.generation_id == gen_id
        model = BlockingModel(16)
        task = asyncio.create_task(
            process_claimed_generation(
                app.state.sessionmaker,
                app.state.settings,
                claimed,
                embedding_model=model,
            )
        )
        assert await asyncio.to_thread(model.entered.wait, 10)
        deleted = await client.delete(f"/api/v1/spaces/{space['id']}/sources/{source['id']}")
        assert deleted.status_code == 200
        model.release.set()
        outcome = await task
        assert outcome == "stale"
        async with app.state.sessionmaker() as session:
            for model_cls in (
                Chunk,
                ChunkSlice,
                Embedding,
                IndexGeneration,
                EmbeddingCache,
                EmbeddingCacheRef,
            ):
                count = int(
                    (
                        await session.execute(select(func.count()).select_from(model_cls))
                    ).scalar_one()
                )
                assert count == 0, model_cls.__name__
    await app.state.engine.dispose()


async def test_s04_vanished_cache_hit_is_rechecked_and_recomputed_before_refs(
    test_url: str,
    tmp_path,
) -> None:
    app = app_for(
        test_url,
        OWNER_A,
        storage_dir=tmp_path / "storage",
        embedding_dimension=8,
    )

    class BlockingModel(CountingModel):
        def __init__(self, dimension: int) -> None:
            super().__init__(dimension)
            self.entered = threading.Event()
            self.release = threading.Event()

        def embed(self, texts: Sequence[str]) -> list[list[float]]:
            self.entered.set()
            assert self.release.wait(timeout=10)
            return super().embed(texts)

    async with asgi_client(app) as client:
        space = await create_workspace(client, "S04 cache hit race")
        first_content = "# One\n\nShared cache text"
        first = await import_source(
            client, space["id"], title="Cache source A", content=first_content
        )
        async with app.state.sessionmaker() as session:
            cached_hash = (
                await session.execute(
                    select(Chunk.content_hash).where(Chunk.source_id == UUID(first["id"]))
                )
            ).scalar_one()
        second = await upload_source_file(
            client,
            space["id"],
            filename="two.txt",
            data=(b"# One\n\nShared cache text\n\n# Two\n\nNew text"),
            title="Cache source B",
            idempotency_key="s04-cache-hit-race-b",
        )
        assert second.status_code == 202
        job_id = UUID(second.json()["job_id"])
        second_source_id = second.json()["source_id"]
        model = BlockingModel(8)
        async with app.state.sessionmaker() as blocker:
            locked_id = (
                await blocker.execute(
                    text(
                        "SELECT id FROM embedding_cache WHERE workspace_id = :w "
                        "AND text_hash = :h FOR UPDATE"
                    ),
                    {"w": UUID(space["id"]), "h": cached_hash},
                )
            ).scalar_one()
            task = asyncio.create_task(_process_one_job(app, model))
            assert await asyncio.to_thread(model.entered.wait, 10)
            await blocker.execute(
                text("DELETE FROM embedding_cache WHERE id = :id"),
                {"id": locked_id},
            )
            await blocker.commit()
        model.release.set()
        outcome = await task
        assert outcome == "ready"
        assert model.calls == 2
        assert model.texts == 2
        async with app.state.sessionmaker() as session:
            job = await session.get(IngestionJob, job_id)
            assert job is not None and job.stage == "ready"
            assert job.embedding_input_count == 2
            cache_rows = int(
                (await session.execute(select(func.count(EmbeddingCache.id)))).scalar_one()
            )
            assert cache_rows == 2
            refs = int(
                (await session.execute(select(func.count(EmbeddingCacheRef.id)))).scalar_one()
            )
            assert refs == 0
            chunks = int(
                (
                    await session.execute(
                        select(func.count(Chunk.id)).where(
                            Chunk.source_id == UUID(second_source_id)
                        )
                    )
                ).scalar_one()
            )
            embeddings = int(
                (
                    await session.execute(
                        select(func.count(Embedding.id)).where(
                            Embedding.source_id == UUID(second_source_id)
                        )
                    )
                ).scalar_one()
            )
            assert chunks == 2 and embeddings == 2
    await app.state.engine.dispose()


async def test_worker_cache_write_serializes_workspace_lock_with_delete(
    test_url: str,
    tmp_path,
) -> None:
    app = app_for(
        test_url,
        OWNER_A,
        storage_dir=tmp_path / "storage",
        embedding_dimension=8,
    )

    class BlockingModel(CountingModel):
        def __init__(self, dimension: int) -> None:
            super().__init__(dimension)
            self.entered = threading.Event()
            self.release = threading.Event()

        def embed(self, texts: Sequence[str]) -> list[list[float]]:
            self.entered.set()
            assert self.release.wait(timeout=10)
            return super().embed(texts)

    model = BlockingModel(8)
    async with asgi_client(app) as client:
        space = await create_workspace(client, "S04 workspace lock order")
        uploaded = await upload_source_file(
            client,
            space["id"],
            filename="workspace-lock.txt",
            data=b"Workspace lock order text",
            title="Workspace lock order",
            idempotency_key="s04-workspace-lock-order",
        )
        assert uploaded.status_code == 202
        job_id = UUID(uploaded.json()["job_id"])
        async with app.state.sessionmaker() as deleter:
            await deleter.execute(
                text("SELECT id FROM workspaces WHERE id = :w FOR UPDATE"),
                {"w": UUID(space["id"])},
            )
            task = asyncio.create_task(_process_one_job(app, model))
            assert await asyncio.to_thread(model.entered.wait, 10)
            model.release.set()
            await asyncio.sleep(0.3)
            cancelled = await asyncio.wait_for(
                deleter.execute(
                    text(
                        "UPDATE ingestion_jobs SET stage = 'cancelled', "
                        "error_code = 'source_deleted', lease_until = NULL, "
                        "lease_renewed_at = NULL, completed_at = clock_timestamp(), "
                        "updated_at = clock_timestamp() WHERE id = :id RETURNING id"
                    ),
                    {"id": job_id},
                ),
                timeout=3,
            )
            assert cancelled.scalar_one_or_none() == job_id
            await deleter.commit()
        outcome = await asyncio.wait_for(task, timeout=10)
        assert outcome == "stale"
        async with app.state.sessionmaker() as session:
            job = await session.get(IngestionJob, job_id)
            assert job is not None and job.stage == "cancelled"
            for model_cls in (Chunk, ChunkSlice, Embedding, EmbeddingCache, EmbeddingCacheRef):
                count = int(
                    (
                        await session.execute(select(func.count()).select_from(model_cls))
                    ).scalar_one()
                )
                assert count == 0, model_cls.__name__
    await app.state.engine.dispose()


async def test_cleanup_recheck_recomputes_vanished_hit_while_worker_embeds(
    test_url: str,
    tmp_path,
) -> None:
    app = app_for(
        test_url,
        OWNER_A,
        storage_dir=tmp_path / "storage",
        embedding_dimension=8,
    )
    content = "# One\n\nShared cleanup text\n\n# Two\n\nNew cleanup text."
    normalized = normalize_text(content)
    config = resolve_index_config(app.state.settings, {})
    drafts = build_chunks(normalized, None, "plain-v1", config)
    assert len(drafts) == 2
    shared_hash = drafts[0].content_hash
    seed_model = LocalHashEmbeddingModel(8)
    shared_vector = seed_model.embed_one(drafts[0].normalized_text)

    class BlockingModel(CountingModel):
        def __init__(self, dimension: int) -> None:
            super().__init__(dimension)
            self.entered = threading.Event()
            self.release = threading.Event()

        def embed(self, texts: Sequence[str]) -> list[list[float]]:
            self.entered.set()
            assert self.release.wait(timeout=10)
            return super().embed(texts)

    model = BlockingModel(8)
    async with asgi_client(app) as client:
        space = await create_workspace(client, "S04 cleanup worker race")
        upload_a = await upload_source_file(
            client,
            space["id"],
            filename="cleanup-a.txt",
            data=b"Unrelated cleanup source",
            title="Cleanup A",
            idempotency_key="s04-cleanup-worker-a",
        )
        upload_b = await upload_source_file(
            client,
            space["id"],
            filename="cleanup-b.txt",
            data=content.encode("utf-8"),
            title="Cleanup B",
            idempotency_key="s04-cleanup-worker-b",
        )
        assert upload_a.status_code == 202 and upload_b.status_code == 202
        job_a = UUID(upload_a.json()["job_id"])
        job_b = UUID(upload_b.json()["job_id"])
        workspace_id = UUID(space["id"])
    async with app.state.sessionmaker() as session, session.begin():
        cache_id = uuid4()
        await session.execute(
            text(
                "INSERT INTO embedding_cache (id, workspace_id, embedding_model, dimension, "
                "normalization, text_hash, vector, created_by_job_id, created_by_generation_id, "
                "created_at, last_used_at) VALUES (:id, :w, 'local-hash-v1', 8, "
                "'scout-lower-v1', :h, CAST(:v AS vector), NULL, NULL, clock_timestamp(), "
                "clock_timestamp())"
            ),
            {
                "id": cache_id,
                "w": workspace_id,
                "h": shared_hash,
                "v": vector_literal(shared_vector),
            },
        )
        await session.execute(
            text(
                "INSERT INTO embedding_cache_refs (id, cache_id, job_id, generation_id, "
                "created_at) VALUES (:id, :cache, :job, NULL, clock_timestamp())"
            ),
            {"id": uuid4(), "cache": cache_id, "job": job_a},
        )
        await session.execute(
            text(
                "UPDATE ingestion_jobs SET stage = 'embedding', attempt = 1, claim_epoch = 1, "
                "lease_until = clock_timestamp() + interval '1 minute', "
                "lease_renewed_at = clock_timestamp(), updated_at = clock_timestamp() "
                "WHERE id = :id"
            ),
            {"id": job_b},
        )
    task = asyncio.create_task(
        embed_chunks_fenced(
            app.state.sessionmaker,
            workspace_id=workspace_id,
            config=config,
            chunks=drafts,
            model=model,
            owner_kind="job",
            owner_id=job_b,
            claim_epoch=1,
            created_at=datetime.now(UTC),
            batch_size=64,
        )
    )
    assert await asyncio.to_thread(model.entered.wait, 10)
    async with app.state.sessionmaker() as session, session.begin():
        await _remove_job_refs_and_cache(session, job_a)
    async with app.state.sessionmaker() as session:
        assert int((await session.execute(select(func.count(EmbeddingCache.id)))).scalar_one()) == 0
        assert (
            int((await session.execute(select(func.count(EmbeddingCacheRef.id)))).scalar_one()) == 0
        )
    model.release.set()
    fenced, vectors, computed = await asyncio.wait_for(task, timeout=10)
    assert fenced is True
    assert computed == 2
    assert set(vectors) == {draft.content_hash for draft in drafts}
    assert model.calls == 2 and model.texts == 2
    async with app.state.sessionmaker() as session:
        job = await session.get(IngestionJob, job_b)
        assert job is not None and job.stage == "embedding"
        assert job.embedding_input_count == 2
        assert int((await session.execute(select(func.count(EmbeddingCache.id)))).scalar_one()) == 2
        refs = list((await session.execute(select(EmbeddingCacheRef.job_id))).scalars().all())
        assert len(refs) == 2 and set(refs) == {job_b}
    await app.state.engine.dispose()


async def test_concurrent_terminal_cache_cleanup_deletes_orphan_once(
    test_url: str,
    tmp_path,
) -> None:
    app = app_for(
        test_url,
        OWNER_A,
        storage_dir=tmp_path / "storage",
        embedding_dimension=8,
    )
    async with asgi_client(app) as client:
        space = await create_workspace(client, "S04 concurrent cleanup")
        upload_a = await upload_source_file(
            client,
            space["id"],
            filename="terminal-a.txt",
            data=b"First terminal consumer",
            title="Terminal A",
            idempotency_key="s04-concurrent-terminal-a",
        )
        upload_b = await upload_source_file(
            client,
            space["id"],
            filename="terminal-b.txt",
            data=b"Second terminal consumer",
            title="Terminal B",
            idempotency_key="s04-concurrent-terminal-b",
        )
        assert upload_a.status_code == 202 and upload_b.status_code == 202
        job_a = UUID(upload_a.json()["job_id"])
        job_b = UUID(upload_b.json()["job_id"])
        workspace_id = UUID(space["id"])
    cache_vector = vector_literal([0.1] * 8)
    cache_id = uuid4()
    async with app.state.sessionmaker() as session, session.begin():
        await session.execute(
            text(
                "INSERT INTO embedding_cache (id, workspace_id, embedding_model, dimension, "
                "normalization, text_hash, vector, created_by_job_id, created_by_generation_id, "
                "created_at, last_used_at) VALUES (:id, :w, 'local-hash-v1', 8, "
                "'scout-lower-v1', :h, CAST(:v AS vector), NULL, NULL, clock_timestamp(), "
                "clock_timestamp())"
            ),
            {
                "id": cache_id,
                "w": workspace_id,
                "h": "b" * 64,
                "v": cache_vector,
            },
        )
        for job_id in (job_a, job_b):
            await session.execute(
                text(
                    "INSERT INTO embedding_cache_refs (id, cache_id, job_id, generation_id, "
                    "created_at) VALUES (:id, :cache, :job, NULL, clock_timestamp())"
                ),
                {"id": uuid4(), "cache": cache_id, "job": job_id},
            )

    async def remove_job(job_id: UUID) -> None:
        async with app.state.sessionmaker() as session, session.begin():
            await _remove_job_refs_and_cache(session, job_id)

    async with app.state.sessionmaker() as blocker:
        await blocker.execute(
            text("SELECT id FROM embedding_cache WHERE id = :id FOR UPDATE"),
            {"id": cache_id},
        )
        task_a = asyncio.create_task(remove_job(job_a))
        await asyncio.sleep(0.2)
        assert not task_a.done()
        task_b = asyncio.create_task(remove_job(job_b))
        await asyncio.sleep(0.2)
        assert not task_b.done()
        await blocker.rollback()
    await asyncio.wait_for(asyncio.gather(task_a, task_b), timeout=10)
    async with app.state.sessionmaker() as session:
        assert int((await session.execute(select(func.count(EmbeddingCache.id)))).scalar_one()) == 0
        assert (
            int((await session.execute(select(func.count(EmbeddingCacheRef.id)))).scalar_one()) == 0
        )
    await app.state.engine.dispose()


async def test_workspace_key_share_allows_independent_cache_writes(
    test_url: str,
    tmp_path,
) -> None:
    app = app_for(
        test_url,
        OWNER_A,
        storage_dir=tmp_path / "storage",
        embedding_dimension=8,
    )
    async with asgi_client(app) as client:
        space = await create_workspace(client, "S04 workspace key share")
        upload_a = await upload_source_file(
            client,
            space["id"],
            filename="alpha.txt",
            data=b"Independent alpha text",
            title="Independent alpha",
            idempotency_key="s04-independent-alpha",
        )
        upload_b = await upload_source_file(
            client,
            space["id"],
            filename="beta.txt",
            data=b"Independent beta text",
            title="Independent beta",
            idempotency_key="s04-independent-beta",
        )
        assert upload_a.status_code == 202 and upload_b.status_code == 202
        job_a = UUID(upload_a.json()["job_id"])
        job_b = UUID(upload_b.json()["job_id"])
        workspace_id = UUID(space["id"])
    config = resolve_index_config(app.state.settings, {})
    chunks_a = build_chunks(normalize_text("Independent alpha text"), None, "plain-v1", config)
    chunks_b = build_chunks(normalize_text("Independent beta text"), None, "plain-v1", config)
    async with app.state.sessionmaker() as session, session.begin():
        for job_id in (job_a, job_b):
            await session.execute(
                text(
                    "UPDATE ingestion_jobs SET stage = 'embedding', attempt = 1, claim_epoch = 1, "
                    "lease_until = clock_timestamp() + interval '1 minute', "
                    "lease_renewed_at = clock_timestamp(), updated_at = clock_timestamp() "
                    "WHERE id = :id"
                ),
                {"id": job_id},
            )
    async with app.state.sessionmaker() as lock_session:
        await lock_session.execute(
            text("SELECT id FROM ingestion_jobs WHERE id = :id FOR UPDATE"),
            {"id": job_a},
        )
        task_a = asyncio.create_task(
            embed_chunks_fenced(
                app.state.sessionmaker,
                workspace_id=workspace_id,
                config=config,
                chunks=chunks_a,
                model=CountingModel(8),
                owner_kind="job",
                owner_id=job_a,
                claim_epoch=1,
                created_at=datetime.now(UTC),
                batch_size=64,
            )
        )
        await asyncio.sleep(0.2)
        assert not task_a.done()
        task_b = asyncio.create_task(
            embed_chunks_fenced(
                app.state.sessionmaker,
                workspace_id=workspace_id,
                config=config,
                chunks=chunks_b,
                model=CountingModel(8),
                owner_kind="job",
                owner_id=job_b,
                claim_epoch=1,
                created_at=datetime.now(UTC),
                batch_size=64,
            )
        )
        try:
            result_b = await asyncio.wait_for(task_b, timeout=3)
        finally:
            await lock_session.rollback()
        result_a = await asyncio.wait_for(task_a, timeout=10)
    assert result_a[0] is True and result_b[0] is True
    async with app.state.sessionmaker() as session:
        assert int((await session.execute(select(func.count(EmbeddingCache.id)))).scalar_one()) == 2
        refs = list((await session.execute(select(EmbeddingCacheRef.job_id))).scalars().all())
        assert len(refs) == 2 and set(refs) == {job_a, job_b}
    await app.state.engine.dispose()


async def test_existing_chunk_slice_rejects_mismatched_metadata(
    test_url: str,
    tmp_path,
) -> None:
    app = app_for(
        test_url,
        OWNER_A,
        storage_dir=tmp_path / "storage",
        embedding_dimension=8,
    )
    async with asgi_client(app) as client:
        space = await create_workspace(client, "S04 slice metadata")
        source = await import_source(client, space["id"], title="Slice metadata", content=TEXT_A)
        detail = (await client.get(f"/api/v1/spaces/{space['id']}/sources/{source['id']}")).json()
        version_id = UUID(detail["current_version_id"])
        version = detail["current_version"]
        normalized = detail["current_content"]
        parser_rev = version["parser_rev"]
        page_map = version["page_map"]
    workspace_id = UUID(space["id"])
    source_id = UUID(source["id"])
    now = datetime.now(UTC)
    for index, tamper in enumerate(("heading", "page", "token_count", "parser_rev")):
        config = resolve_index_config(app.state.settings, {"max_tokens": 250 + index})
        drafts = build_chunks(normalized, page_map, parser_rev, config)
        assert len(drafts) == 1
        draft = drafts[0]
        async with app.state.sessionmaker() as session, session.begin():
            slice_id = uuid4()
            await session.execute(
                text(
                    "INSERT INTO chunk_slices (id, workspace_id, source_id, source_version_id, "
                    "chunker_revision, tokenizer_id, max_tokens, overlap_tokens, normalization, "
                    "created_at) VALUES (:id, :w, :s, :v, :cr, :tok, :max_tokens, :overlap, "
                    ":normalization, :now)"
                ),
                {
                    "id": slice_id,
                    "w": workspace_id,
                    "s": source_id,
                    "v": version_id,
                    "cr": config.chunker_revision,
                    "tok": config.tokenizer_id,
                    "max_tokens": config.max_tokens,
                    "overlap": config.overlap_tokens,
                    "normalization": config.chunk_normalization,
                    "now": now,
                },
            )
            await session.execute(
                text(
                    "INSERT INTO chunks (id, workspace_id, source_id, source_version_id, "
                    "chunk_slice_id, position, heading, page, char_start, char_end, token_count, "
                    "normalized_text, content_hash, parser_rev, created_at) VALUES "
                    "(gen_random_uuid(), :w, :s, :v, :slice, :position, :heading, :page, "
                    ":char_start, :char_end, :token_count, :normalized_text, :content_hash, "
                    ":row_parser_rev, :now)"
                ),
                {
                    "w": workspace_id,
                    "s": source_id,
                    "v": version_id,
                    "slice": slice_id,
                    "position": draft.position,
                    "heading": "tampered" if tamper == "heading" else draft.heading,
                    "page": 7 if tamper == "page" else draft.page,
                    "char_start": draft.char_start,
                    "char_end": draft.char_end,
                    "token_count": (
                        draft.token_count + 1 if tamper == "token_count" else draft.token_count
                    ),
                    "normalized_text": draft.normalized_text,
                    "content_hash": draft.content_hash,
                    "row_parser_rev": (
                        "tampered-v1" if tamper == "parser_rev" else draft.parser_rev
                    ),
                    "now": now,
                },
            )
        with pytest.raises(EmbeddingError):
            async with app.state.sessionmaker() as session, session.begin():
                await ensure_chunk_slice(
                    session,
                    workspace_id=workspace_id,
                    source_id=source_id,
                    source_version_id=version_id,
                    text=normalized,
                    page_map=page_map,
                    chunks=drafts,
                    config=config,
                    parser_rev=parser_rev,
                    now=now,
                )
    await app.state.engine.dispose()
