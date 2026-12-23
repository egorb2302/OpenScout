import asyncio
from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from scout.config import Settings
from scout.corpus.ids import DEMO_WORKSPACE_ID
from scout.embedding import LocalHashEmbeddingModel
from scout.indexing import build_chunks, ensure_chunk_slice, resolve_index_config
from scout.models import Embedding, IndexGeneration
from scout.reindex import run_reindex
from scout.seed import check_database, seed_database
from tests.s02_support import OWNER_A, TEXT_A, app_for, create_workspace, import_source
from tests.s03_support import upload_source_file
from tests.s04_support import generation_rows, run_generation_steps
from tests.support import (
    asgi_client,
    execute_test_sql,
    fetch_test_scalar,
    run_alembic,
)

HEAD = "0011_s07_rep_consistency"
S03 = "0004_s03_ingestion_jobs"
PREVIOUS = "0003_s02_workspaces_versions"
GOLDEN_DIGEST = "sha256:26c8a37cc0ffb8d0e838cfeb4ad0833559121d0f4308a2556825ca68251433a8"
S04_TABLES = (
    "chunk_slices",
    "chunks",
    "index_generations",
    "embeddings",
    "version_index_state",
    "embedding_cache",
    "embedding_cache_refs",
    "index_requests",
)
S04_TRIGGERS = (
    "trg_chunk_slices_guard",
    "trg_chunks_guard",
    "trg_index_generations_guard",
    "trg_embeddings_guard",
    "trg_version_index_state_guard",
    "trg_embedding_cache_guard",
)


async def test_migration_0005_empty_cycle_schema_and_extension(
    test_url: str,
    main_url: str,
) -> None:
    run_alembic(test_url, "downgrade", "base")
    try:
        run_alembic(test_url, "upgrade", S03)
        assert (
            fetch_test_scalar(
                test_url, main_url, "SELECT to_regclass('public.chunk_slices') IS NOT NULL"
            )
            is False
        )
        run_alembic(test_url, "upgrade", HEAD)
        assert (
            fetch_test_scalar(test_url, main_url, "SELECT version_num FROM alembic_version") == HEAD
        )
        for table in S04_TABLES:
            assert (
                fetch_test_scalar(
                    test_url,
                    main_url,
                    f"SELECT to_regclass('public.{table}') IS NOT NULL",
                )
                is True
            ), table
        assert (
            fetch_test_scalar(
                test_url,
                main_url,
                "SELECT count(*) FROM pg_extension WHERE extname = 'vector'",
            )
            == 1
        )
        assert fetch_test_scalar(
            test_url,
            main_url,
            "SELECT count(*) FROM pg_trigger WHERE tgname IN "
            "('trg_chunk_slices_guard','trg_chunks_guard','trg_index_generations_guard',"
            "'trg_embeddings_guard','trg_version_index_state_guard',"
            "'trg_embedding_cache_guard')",
        ) == len(S04_TRIGGERS)
        assert (
            fetch_test_scalar(
                test_url,
                main_url,
                "SELECT count(*) FROM information_schema.columns "
                "WHERE table_name = 'ingestion_jobs' AND column_name IN "
                "('index_config','claim_epoch','embedding_input_count')",
            )
            == 3
        )
        assert (
            fetch_test_scalar(
                test_url,
                main_url,
                "SELECT count(*) FROM pg_constraint WHERE conname IN "
                "('ck_ingestion_jobs_active_lease','ck_ingestion_jobs_active_attempt')",
            )
            == 2
        )
        run_alembic(test_url, "downgrade", S03)
        assert (
            fetch_test_scalar(test_url, main_url, "SELECT version_num FROM alembic_version") == S03
        )
        for table in S04_TABLES:
            assert (
                fetch_test_scalar(
                    test_url,
                    main_url,
                    f"SELECT to_regclass('public.{table}') IS NOT NULL",
                )
                is False
            ), table
        assert (
            fetch_test_scalar(
                test_url,
                main_url,
                "SELECT count(*) FROM pg_extension WHERE extname = 'vector'",
            )
            == 1
        )
        assert (
            fetch_test_scalar(
                test_url,
                main_url,
                "SELECT count(*) FROM information_schema.columns "
                "WHERE table_name = 'ingestion_jobs' AND column_name IN "
                "('index_config','claim_epoch','embedding_input_count')",
            )
            == 0
        )
        assert (
            fetch_test_scalar(
                test_url,
                main_url,
                "SELECT count(*) FROM pg_constraint WHERE conname IN "
                "('ck_ingestion_jobs_parsing_lease','ck_ingestion_jobs_parsing_attempt')",
            )
            == 2
        )
        run_alembic(test_url, "upgrade", HEAD)
    finally:
        run_alembic(test_url, "upgrade", "head")


async def test_migration_0005_preserves_populated_s03_and_demo_cli_reindexes(
    test_url: str,
    main_url: str,
    tmp_path,
) -> None:
    run_alembic(test_url, "downgrade", "base")
    try:
        run_alembic(test_url, "upgrade", S03)
        seeded = await seed_database(test_url)
        assert seeded["ok"] is True and seeded["inserted"] == 45
        run_alembic(test_url, "upgrade", HEAD)
        assert (
            fetch_test_scalar(test_url, main_url, "SELECT version_num FROM alembic_version") == HEAD
        )
        assert fetch_test_scalar(test_url, main_url, "SELECT count(*) FROM source_versions") == 45
        assert fetch_test_scalar(test_url, main_url, "SELECT count(*) FROM workspaces") == 1
        assert (
            fetch_test_scalar(test_url, main_url, "SELECT count(*) FROM version_index_state") == 0
        )
        check = await check_database(test_url)
        assert check["ok"] is True and check["integrity"] == "ok"
        assert check["actual_digest"] == GOLDEN_DIGEST

        settings = Settings(
            database_url=test_url,
            test_database_url=test_url,
            storage_dir=tmp_path / "storage",
            embedding_dimension=8,
            _env_file=None,
        )
        dry = await run_reindex(
            settings,
            all_workspaces=True,
            workspace_id=None,
            source_id=None,
            dimension=8,
            activate=True,
            dry_run=True,
        )
        assert dry["counts"].get("would_queue") == 40
        demo_source_id = fetch_test_scalar(
            test_url,
            main_url,
            f"SELECT id FROM sources WHERE workspace_id = '{DEMO_WORKSPACE_ID}' "
            "ORDER BY id LIMIT 1",
        )
        queued = await run_reindex(
            settings,
            all_workspaces=False,
            workspace_id=DEMO_WORKSPACE_ID,
            source_id=demo_source_id,
            dimension=8,
            activate=True,
            dry_run=False,
        )
        assert queued["counts"] == {"queued": 1}
        reused = await run_reindex(
            settings,
            all_workspaces=False,
            workspace_id=DEMO_WORKSPACE_ID,
            source_id=demo_source_id,
            dimension=8,
            activate=False,
            dry_run=False,
        )
        assert reused["counts"] == {"reuse_building": 1}
        app = app_for(test_url, OWNER_A, storage_dir=tmp_path / "storage", embedding_dimension=8)
        try:
            outcomes = await run_generation_steps(app)
            assert outcomes == ["ready"]
            rows = await generation_rows(app)
            assert len(rows) == 1
            assert rows[0].stage == "ready" and rows[0].source_id == demo_source_id
            assert rows[0].dimension == 8 and rows[0].model_input_count > 0
            state = fetch_test_scalar(
                test_url,
                main_url,
                f"SELECT active_generation_id::text FROM version_index_state "
                f"WHERE source_id = '{demo_source_id}'",
            )
            assert state == str(rows[0].id)
            again = await run_reindex(
                settings,
                all_workspaces=False,
                workspace_id=DEMO_WORKSPACE_ID,
                source_id=demo_source_id,
                dimension=8,
                activate=False,
                dry_run=False,
            )
            assert again["counts"] == {"reuse_ready": 1}
            assert len(await generation_rows(app)) == 1
            check2 = await check_database(test_url)
            assert check2["ok"] is True and check2["actual_digest"] == GOLDEN_DIGEST
        finally:
            await app.state.engine.dispose()
    finally:
        run_alembic(test_url, "upgrade", "head")


async def test_migration_0005_downgrade_refuses_s04_rows_and_active_jobs(
    test_url: str,
    main_url: str,
    tmp_path,
) -> None:
    run_alembic(test_url, "downgrade", "base")
    try:
        run_alembic(test_url, "upgrade", HEAD)
        app = app_for(test_url, OWNER_A, storage_dir=tmp_path / "storage")
        try:
            async with asgi_client(app) as client:
                space = await create_workspace(client, "S04 downgrade")
                source = await import_source(
                    client, space["id"], title="Sync source", content=TEXT_A
                )
                reindex = await client.post(
                    f"/api/v1/spaces/{space['id']}/sources/{source['id']}/reindex",
                    json={"dimension": 16},
                    headers={"Idempotency-Key": "s04-downgrade-queue"},
                )
                assert reindex.status_code == 202
                with pytest.raises(RuntimeError):
                    run_alembic(test_url, "downgrade", S03)
                assert (
                    fetch_test_scalar(test_url, main_url, "SELECT version_num FROM alembic_version")
                    == HEAD
                )
                assert (
                    fetch_test_scalar(test_url, main_url, "SELECT count(*) FROM source_versions")
                    == 1
                )
                assert (
                    fetch_test_scalar(test_url, main_url, "SELECT count(*) FROM chunk_slices") == 1
                )
                assert fetch_test_scalar(test_url, main_url, "SELECT count(*) FROM embeddings") >= 1
                assert (
                    fetch_test_scalar(test_url, main_url, "SELECT count(*) FROM index_requests")
                    == 1
                )
        finally:
            await app.state.engine.dispose()
        execute_test_sql(
            test_url,
            main_url,
            "TRUNCATE TABLE embedding_cache_refs, index_requests, embedding_cache, "
            "embeddings, version_index_state, index_generations, chunks, chunk_slices, "
            "storage_cleanup, ingestion_jobs, source_versions, sources, contents, "
            "workspaces CASCADE",
        )
        app2 = app_for(test_url, OWNER_A, storage_dir=tmp_path / "storage2")
        try:
            async with asgi_client(app2) as client:
                space = await create_workspace(client, "Active stage job")
                uploaded = await upload_source_file(
                    client,
                    space["id"],
                    filename="doc.txt",
                    data=b"Active stage",
                    title="Active stage",
                    idempotency_key="s04-active-stage",
                )
                assert uploaded.status_code == 202
                job_id = uploaded.json()["job_id"]
                execute_test_sql(
                    test_url,
                    main_url,
                    "UPDATE ingestion_jobs SET stage = 'chunking', attempt = 1, "
                    "claim_epoch = 1, lease_renewed_at = clock_timestamp(), "
                    "lease_until = clock_timestamp() + interval '1 minute' "
                    f"WHERE id = '{job_id}'",
                )
                with pytest.raises(RuntimeError):
                    run_alembic(test_url, "downgrade", S03)
                assert (
                    fetch_test_scalar(test_url, main_url, "SELECT version_num FROM alembic_version")
                    == HEAD
                )
        finally:
            await app2.state.engine.dispose()
    finally:
        run_alembic(test_url, "upgrade", "head")


async def test_migration_0005_triggers_reject_immutability_and_incomplete_ready(
    test_url: str,
    main_url: str,
    tmp_path,
) -> None:
    app = app_for(test_url, OWNER_A, storage_dir=tmp_path / "storage")
    try:
        async with asgi_client(app) as client:
            space = await create_workspace(client, "S04 triggers")
            source = await import_source(
                client, space["id"], title="Trigger source", content=TEXT_A
            )
            reindex = await client.post(
                f"/api/v1/spaces/{space['id']}/sources/{source['id']}/reindex",
                json={"dimension": 16},
                headers={"Idempotency-Key": "s04-trigger-queued"},
            )
            assert reindex.status_code == 202
            queued_id = reindex.json()["generation_id"]
            listed = (
                await client.get(
                    f"/api/v1/spaces/{space['id']}/sources/{source['id']}/index-generations"
                )
            ).json()["items"]
        ready = next(item for item in listed if item["stage"] == "ready")
        ready_id = ready["generation_id"]
        version_id = ready["source_version_id"]
        with pytest.raises(SQLAlchemyError):
            execute_test_sql(
                test_url,
                main_url,
                f"UPDATE chunk_slices SET max_tokens = 500 WHERE source_version_id = "
                f"'{version_id}'",
            )
        with pytest.raises(SQLAlchemyError):
            execute_test_sql(
                test_url,
                main_url,
                f"UPDATE chunks SET normalized_text = 'tampered' WHERE source_version_id = "
                f"'{version_id}'",
            )
        with pytest.raises(SQLAlchemyError):
            execute_test_sql(
                test_url,
                main_url,
                f"UPDATE embeddings SET vector = CAST('[0.1]' AS vector) "
                f"WHERE index_generation_id = '{ready_id}'",
            )
        with pytest.raises(SQLAlchemyError):
            execute_test_sql(
                test_url,
                main_url,
                f"DELETE FROM embeddings WHERE index_generation_id = '{ready_id}'",
            )
        with pytest.raises(SQLAlchemyError):
            execute_test_sql(
                test_url,
                main_url,
                f"UPDATE index_generations SET dimension = 24 WHERE id = '{ready_id}'",
            )
        with pytest.raises(SQLAlchemyError):
            execute_test_sql(
                test_url,
                main_url,
                f"DELETE FROM index_generations WHERE id = '{ready_id}'",
            )
        with pytest.raises(SQLAlchemyError):
            execute_test_sql(
                test_url,
                main_url,
                f"INSERT INTO version_index_state (source_version_id, workspace_id, source_id, "
                f"active_generation_id, activation_revision, updated_at) "
                f"SELECT source_version_id, workspace_id, source_id, id, 2, clock_timestamp() "
                f"FROM index_generations WHERE id = '{queued_id}'",
            )
        with pytest.raises(SQLAlchemyError):
            execute_test_sql(
                test_url,
                main_url,
                f"INSERT INTO index_generations SELECT gen_random_uuid(), workspace_id, owner_id, "
                f"source_id, source_version_id, repeat('c', 64), embedding_model, dimension, "
                f"metric, tokenizer_id, chunker_revision, max_tokens, overlap_tokens, "
                f"normalization, 'ready', NULL, 0, 1, 0, NULL, NULL, '{{}}'::jsonb, "
                f"chunk_slice_id, 0, 0, 0, false, NULL, NULL, clock_timestamp(), "
                f"clock_timestamp(), NULL FROM index_generations WHERE id = '{ready_id}'",
            )
        chunk_slice_id = fetch_test_scalar(
            test_url,
            main_url,
            f"SELECT chunk_slice_id::text FROM index_generations WHERE id = '{ready_id}'",
        )
        with pytest.raises(SQLAlchemyError):
            execute_test_sql(
                test_url,
                main_url,
                f"INSERT INTO chunks (id, workspace_id, source_id, source_version_id, "
                f"chunk_slice_id, position, heading, page, char_start, char_end, token_count, "
                f"normalized_text, content_hash, parser_rev, created_at) SELECT gen_random_uuid(), "
                f"workspace_id, source_id, source_version_id, id, 99, NULL, NULL, 0, 1, 1, 'x', "
                f"repeat('d', 64), 'plain-v1', clock_timestamp() FROM chunk_slices "
                f"WHERE id = '{chunk_slice_id}'",
            )
        assert fetch_test_scalar(test_url, main_url, "SELECT count(*) FROM index_generations") == 2
    finally:
        await app.state.engine.dispose()


async def test_ready_transition_serializes_with_concurrent_chunk_insert(
    test_url: str,
    main_url: str,
    tmp_path,
) -> None:
    app = app_for(test_url, OWNER_A, storage_dir=tmp_path / "storage")
    async with asgi_client(app) as client:
        space = await create_workspace(client, "S04 slice lock race")
        source = await import_source(client, space["id"], title="Slice race", content=TEXT_A)
        detail = (await client.get(f"/api/v1/spaces/{space['id']}/sources/{source['id']}")).json()
        version_id = UUID(detail["current_version_id"])
        version = detail["current_version"]
        normalized_text = detail["current_content"]
        parser_rev = version["parser_rev"]
        page_map = version["page_map"]
        config = resolve_index_config(app.state.settings, {"max_tokens": 250})
        drafts = build_chunks(normalized_text, page_map, parser_rev, config)
        model = LocalHashEmbeddingModel(config.dimension)
        now = datetime.now(UTC)
        async with app.state.sessionmaker() as session, session.begin():
            slice_row, chunk_rows = await ensure_chunk_slice(
                session,
                workspace_id=UUID(space["id"]),
                source_id=UUID(source["id"]),
                source_version_id=version_id,
                text=normalized_text,
                page_map=page_map,
                chunks=drafts,
                config=config,
                parser_rev=parser_rev,
                now=now,
            )
            generation = IndexGeneration(
                id=uuid4(),
                workspace_id=UUID(space["id"]),
                owner_id=OWNER_A,
                source_id=UUID(source["id"]),
                source_version_id=version_id,
                index_config_id=config.config_id,
                embedding_model=config.embedding_model,
                dimension=config.dimension,
                metric=config.metric,
                tokenizer_id=config.tokenizer_id,
                chunker_revision=config.chunker_revision,
                max_tokens=config.max_tokens,
                overlap_tokens=config.overlap_tokens,
                normalization=config.model_normalization,
                stage="embedding",
                error_code=None,
                attempt=0,
                max_attempts=1,
                claim_epoch=0,
                lease_until=None,
                lease_renewed_at=None,
                checkpoint={},
                chunk_slice_id=slice_row.id,
                chunk_count=0,
                embedding_count=0,
                model_input_count=0,
                activate_on_ready=False,
                expected_active_generation_id=None,
                expected_activation_revision=None,
                created_at=now,
                updated_at=now,
                completed_at=None,
            )
            session.add(generation)
            await session.flush()
            for chunk_row in chunk_rows:
                session.add(
                    Embedding(
                        id=uuid4(),
                        workspace_id=UUID(space["id"]),
                        source_id=UUID(source["id"]),
                        source_version_id=version_id,
                        chunk_slice_id=slice_row.id,
                        index_generation_id=generation.id,
                        chunk_id=chunk_row.id,
                        vector=model.embed_one(chunk_row.normalized_text),
                        created_at=now,
                    )
                )
            await session.flush()
            generation_id = generation.id
            slice_id = slice_row.id
            chunk_count = len(chunk_rows)
            workspace_id = UUID(space["id"])
            source_id = UUID(source["id"])

        async def ready_update() -> SQLAlchemyError | None:
            try:
                async with app.state.sessionmaker() as session, session.begin():
                    await session.execute(
                        text(
                            "UPDATE index_generations SET stage = 'ready', error_code = NULL, "
                            "chunk_count = :count, embedding_count = :count, lease_until = NULL, "
                            "lease_renewed_at = NULL, completed_at = clock_timestamp(), "
                            "updated_at = clock_timestamp() WHERE id = :id"
                        ),
                        {"count": chunk_count, "id": generation_id},
                    )
            except SQLAlchemyError as exc:
                return exc
            return None

        async with app.state.sessionmaker() as inserter:
            await inserter.execute(
                text(
                    "INSERT INTO chunks (id, workspace_id, source_id, source_version_id, "
                    "chunk_slice_id, position, heading, page, char_start, char_end, token_count, "
                    "normalized_text, content_hash, parser_rev, created_at) VALUES "
                    "(gen_random_uuid(), :w, :s, :v, :slice, :position, NULL, NULL, 0, 1, 1, "
                    "'x', repeat('f', 64), :parser_rev, clock_timestamp())"
                ),
                {
                    "w": workspace_id,
                    "s": source_id,
                    "v": version_id,
                    "slice": slice_id,
                    "position": chunk_count + 5,
                    "parser_rev": parser_rev,
                },
            )
            task = asyncio.create_task(ready_update())
            await asyncio.sleep(0.3)
            await inserter.commit()
            outcome = await task
        assert isinstance(outcome, SQLAlchemyError)
        async with app.state.sessionmaker() as session:
            generation = await session.get(IndexGeneration, generation_id)
            assert generation is not None and generation.stage == "embedding"
        assert fetch_test_scalar(
            test_url,
            main_url,
            f"SELECT count(*) FROM chunks WHERE chunk_slice_id = '{slice_id}'",
        ) == (chunk_count + 1)
    await app.state.engine.dispose()
