from uuid import uuid4

import pytest
from sqlalchemy.exc import SQLAlchemyError

from scout.corpus.ids import DEMO_WORKSPACE_ID
from scout.seed import check_database, seed_database
from tests.s02_support import (
    OWNER_A,
    OWNER_B,
    TEXT_A,
    app_for,
    create_workspace,
    import_source,
)
from tests.s03_support import upload_source_file
from tests.support import (
    asgi_client,
    execute_test_sql_params,
    fetch_test_scalar,
    run_alembic,
)

HEAD = "0011_s07_rep_consistency"
S03 = "0004_s03_ingestion_jobs"
PREVIOUS = "0003_s02_workspaces_versions"


def _job_insert_params(
    *,
    job_id: str,
    workspace_id: str,
    owner_id: str,
    source_id: str,
    operation: str = "create_source",
    dedup_key: str | None = None,
    request_hash: str | None = None,
    stage: str = "queued",
    attempt: int = 0,
    max_attempts: int = 3,
    lease_until: str | None = None,
    result_version_id: str | None = None,
    base_version_id: str | None = None,
) -> dict:
    now = "2026-01-01T00:00:00+00:00"
    return {
        "id": job_id,
        "workspace_id": workspace_id,
        "owner_id": owner_id,
        "source_id": source_id,
        "operation": operation,
        "dedup_key": dedup_key or ("a" * 64),
        "request_hash": request_hash or ("b" * 64),
        "input_kind": "text",
        "file_format": "text",
        "version_title": "Title",
        "version_metadata": "{}",
        "base_version_id": base_version_id,
        "result_version_id": result_version_id,
        "stage": stage,
        "attempt": attempt,
        "max_attempts": max_attempts,
        "lease_until": lease_until,
        "checkpoint": "{}",
        "created_at": now,
        "updated_at": now,
    }


JOB_INSERT_SQL = (
    "INSERT INTO ingestion_jobs (id, workspace_id, owner_id, source_id, operation, "
    "dedup_key, request_hash, input_kind, file_format, original_key, original_sha256, "
    "original_size, version_title, version_metadata, base_version_id, result_version_id, "
    "stage, error_code, page_count, attempt, max_attempts, lease_until, lease_renewed_at, "
    "checkpoint, created_at, updated_at, completed_at) VALUES ("
    "CAST(:id AS uuid), CAST(:workspace_id AS uuid), CAST(:owner_id AS uuid), "
    "CAST(:source_id AS uuid), :operation, :dedup_key, :request_hash, :input_kind, "
    ":file_format, NULL, NULL, NULL, :version_title, CAST(:version_metadata AS jsonb), "
    "CAST(:base_version_id AS uuid), CAST(:result_version_id AS uuid), :stage, NULL, NULL, "
    ":attempt, :max_attempts, CAST(:lease_until AS timestamptz), NULL, "
    "CAST(:checkpoint AS jsonb), CAST(:created_at AS timestamptz), "
    "CAST(:updated_at AS timestamptz), NULL)"
)


async def test_migration_0004_empty_cycle_and_schema(test_url: str, main_url: str) -> None:
    run_alembic(test_url, "downgrade", "base")
    try:
        run_alembic(test_url, "upgrade", PREVIOUS)
        assert (
            fetch_test_scalar(
                test_url,
                main_url,
                "SELECT to_regclass('public.ingestion_jobs') IS NOT NULL",
            )
            is False
        )
        run_alembic(test_url, "upgrade", S03)
        assert (
            fetch_test_scalar(test_url, main_url, "SELECT version_num FROM alembic_version") == S03
        )
        assert (
            fetch_test_scalar(
                test_url,
                main_url,
                "SELECT to_regclass('public.ingestion_jobs') IS NOT NULL",
            )
            is True
        )
        assert (
            fetch_test_scalar(
                test_url,
                main_url,
                "SELECT to_regclass('public.storage_cleanup') IS NOT NULL",
            )
            is True
        )
        assert (
            fetch_test_scalar(
                test_url,
                main_url,
                "SELECT count(*) FROM information_schema.columns "
                "WHERE table_name = 'source_versions' AND column_name IN "
                "('page_map', 'page_count', 'original_key')",
            )
            == 3
        )
        assert (
            fetch_test_scalar(
                test_url,
                main_url,
                "SELECT to_regclass('public.ix_ingestion_jobs_claim') IS NOT NULL",
            )
            is True
        )
        assert (
            fetch_test_scalar(
                test_url,
                main_url,
                "SELECT count(*) FROM pg_indexes WHERE schemaname = 'public' "
                "AND indexname IN ('ix_source_versions_original_key', "
                "'ix_ingestion_jobs_original_key') "
                "AND indexdef ILIKE '%WHERE%original_key IS NOT NULL%'",
            )
            == 2
        )
        run_alembic(test_url, "upgrade", HEAD)
        assert (
            fetch_test_scalar(test_url, main_url, "SELECT version_num FROM alembic_version") == HEAD
        )
        assert (
            fetch_test_scalar(
                test_url,
                main_url,
                "SELECT to_regclass('public.chunk_slices') IS NOT NULL",
            )
            is True
        )
        assert (
            fetch_test_scalar(
                test_url,
                main_url,
                "SELECT count(*) FROM pg_extension WHERE extname = 'vector'",
            )
            == 1
        )
        run_alembic(test_url, "downgrade", S03)
        assert (
            fetch_test_scalar(test_url, main_url, "SELECT version_num FROM alembic_version") == S03
        )
        assert (
            fetch_test_scalar(
                test_url,
                main_url,
                "SELECT to_regclass('public.chunk_slices') IS NOT NULL",
            )
            is False
        )
        run_alembic(test_url, "downgrade", PREVIOUS)
        assert (
            fetch_test_scalar(test_url, main_url, "SELECT version_num FROM alembic_version")
            == PREVIOUS
        )
        assert (
            fetch_test_scalar(
                test_url,
                main_url,
                "SELECT to_regclass('public.ingestion_jobs') IS NOT NULL",
            )
            is False
        )
        assert (
            fetch_test_scalar(
                test_url,
                main_url,
                "SELECT count(*) FROM information_schema.columns "
                "WHERE table_name = 'source_versions' AND column_name = 'page_map'",
            )
            == 0
        )
        assert (
            fetch_test_scalar(
                test_url,
                main_url,
                "SELECT count(*) FROM pg_indexes WHERE schemaname = 'public' "
                "AND indexname IN ('ix_source_versions_original_key', "
                "'ix_ingestion_jobs_original_key')",
            )
            == 0
        )
        run_alembic(test_url, "upgrade", "head")
        assert (
            fetch_test_scalar(test_url, main_url, "SELECT version_num FROM alembic_version") == HEAD
        )
    finally:
        run_alembic(test_url, "upgrade", "head")


async def test_migration_0004_preserves_populated_s02_data(
    test_url: str,
    main_url: str,
) -> None:
    run_alembic(test_url, "downgrade", "base")
    try:
        run_alembic(test_url, "upgrade", "head")
        seeded = await seed_database(test_url)
        assert seeded["ok"] is True
        assert seeded["inserted"] == 45
        app = app_for(test_url, OWNER_A, storage_dir=test_url + "-storage")
        try:
            async with asgi_client(app) as client:
                await create_workspace(client, "S02 data preserved")
        finally:
            await app.state.engine.dispose()
        assert fetch_test_scalar(test_url, main_url, "SELECT count(*) FROM source_versions") == 45
        assert fetch_test_scalar(test_url, main_url, "SELECT count(*) FROM workspaces") == 2
        run_alembic(test_url, "downgrade", S03)
        assert (
            fetch_test_scalar(test_url, main_url, "SELECT version_num FROM alembic_version") == S03
        )
        assert fetch_test_scalar(test_url, main_url, "SELECT count(*) FROM source_versions") == 45
        assert fetch_test_scalar(test_url, main_url, "SELECT count(*) FROM workspaces") == 2
        assert fetch_test_scalar(test_url, main_url, "SELECT count(*) FROM sources") == 40
        run_alembic(test_url, "upgrade", "head")
        check = await check_database(test_url)
        assert check["ok"] is True
        assert check["integrity"] == "ok"
        assert fetch_test_scalar(test_url, main_url, "SELECT count(*) FROM source_versions") == 45
        assert fetch_test_scalar(test_url, main_url, "SELECT count(*) FROM workspaces") == 2
        assert (
            fetch_test_scalar(
                test_url,
                main_url,
                "SELECT count(*) FROM source_versions WHERE page_count = 0",
            )
            == 45
        )
    finally:
        run_alembic(test_url, "upgrade", "head")


async def test_migration_0004_downgrade_refuses_jobs_original_and_cleanup(
    test_url: str,
    main_url: str,
    tmp_path,
) -> None:
    run_alembic(test_url, "downgrade", "base")
    try:
        run_alembic(test_url, "upgrade", "head")
        app = app_for(test_url, OWNER_A, storage_dir=tmp_path / "storage")
        try:
            async with asgi_client(app) as client:
                space = await create_workspace(client, "Downgrade refusal")
                uploaded = await upload_source_file(
                    client,
                    space["id"],
                    filename="doc.txt",
                    data=b"Preserve me",
                    title="Preserve",
                    idempotency_key="downgrade-job",
                )
                assert uploaded.status_code == 202
                job_id = uploaded.json()["job_id"]
                execute_test_sql_params(
                    test_url,
                    main_url,
                    "UPDATE ingestion_jobs SET index_config = "
                    "jsonb_set(index_config, '{chunker_revision}', "
                    "'\"paragraph-heading-v1\"'::jsonb) WHERE id = :id",
                    {"id": job_id},
                )
                run_alembic(test_url, "downgrade", S03)
                assert (
                    fetch_test_scalar(test_url, main_url, "SELECT version_num FROM alembic_version")
                    == S03
                )
                with pytest.raises(RuntimeError):
                    run_alembic(test_url, "downgrade", PREVIOUS)
                assert (
                    fetch_test_scalar(test_url, main_url, "SELECT version_num FROM alembic_version")
                    == S03
                )
                assert (
                    fetch_test_scalar(
                        test_url,
                        main_url,
                        f"SELECT count(*) FROM ingestion_jobs WHERE id = '{job_id}'",
                    )
                    == 1
                )
                assert (
                    fetch_test_scalar(
                        test_url,
                        main_url,
                        "SELECT count(*) FROM information_schema.columns "
                        "WHERE table_name = 'source_versions' AND column_name = 'page_map'",
                    )
                    == 1
                )
        finally:
            await app.state.engine.dispose()
    finally:
        run_alembic(test_url, "upgrade", "head")


async def test_migration_0004_constraints_reject_bad_jobs(
    seeded_url: str,
    main_url: str,
) -> None:
    app = app_for(seeded_url, OWNER_A, storage_dir=seeded_url + "-storage")
    try:
        async with asgi_client(app) as client:
            space_a = await create_workspace(client, "DB jobs A")
            space_b = await create_workspace(client, "DB jobs B")
            source_a = await import_source(client, space_a["id"], title="A", content=TEXT_A)
            source_b = await import_source(client, space_b["id"], title="B", content=TEXT_A)
    finally:
        await app.state.engine.dispose()
    demo_source = fetch_test_scalar(
        seeded_url,
        main_url,
        f"SELECT id::text FROM sources WHERE workspace_id = '{DEMO_WORKSPACE_ID}' LIMIT 1",
    )
    demo_params = _job_insert_params(
        job_id=str(uuid4()),
        workspace_id=str(DEMO_WORKSPACE_ID),
        owner_id=str(OWNER_A),
        source_id=demo_source,
    )
    with pytest.raises(SQLAlchemyError) as demo_exc:
        execute_test_sql_params(seeded_url, main_url, JOB_INSERT_SQL, demo_params)
    assert "ck_ingestion_jobs_personal_only" in str(demo_exc.value)

    cross_params = _job_insert_params(
        job_id=str(uuid4()),
        workspace_id=space_a["id"],
        owner_id=str(OWNER_A),
        source_id=source_b["id"],
    )
    with pytest.raises(SQLAlchemyError) as cross_exc:
        execute_test_sql_params(seeded_url, main_url, JOB_INSERT_SQL, cross_params)
    assert "fk_ingestion_jobs_source_same_workspace" in str(cross_exc.value)

    owner_params = _job_insert_params(
        job_id=str(uuid4()),
        workspace_id=space_a["id"],
        owner_id=str(OWNER_B),
        source_id=source_a["id"],
    )
    with pytest.raises(SQLAlchemyError) as owner_exc:
        execute_test_sql_params(seeded_url, main_url, JOB_INSERT_SQL, owner_params)
    assert "fk_ingestion_jobs_workspace_owner" in str(owner_exc.value)

    for bad_params, expected in (
        (
            _job_insert_params(
                job_id=str(uuid4()),
                workspace_id=space_a["id"],
                owner_id=str(OWNER_A),
                source_id=source_a["id"],
                stage="parsing",
                attempt=1,
                lease_until=None,
            ),
            "ck_ingestion_jobs_active_lease",
        ),
        (
            _job_insert_params(
                job_id=str(uuid4()),
                workspace_id=space_a["id"],
                owner_id=str(OWNER_A),
                source_id=source_a["id"],
                stage="parsing",
                attempt=0,
                lease_until="2030-01-01T00:00:00+00:00",
            ),
            "ck_ingestion_jobs_active_attempt",
        ),
        (
            _job_insert_params(
                job_id=str(uuid4()),
                workspace_id=space_a["id"],
                owner_id=str(OWNER_A),
                source_id=source_a["id"],
                attempt=4,
                max_attempts=3,
            ),
            "ck_ingestion_jobs_attempt_limit",
        ),
    ):
        with pytest.raises(SQLAlchemyError) as exc:
            execute_test_sql_params(seeded_url, main_url, JOB_INSERT_SQL, bad_params)
        assert expected in str(exc.value)

    first_params = _job_insert_params(
        job_id=str(uuid4()),
        workspace_id=space_a["id"],
        owner_id=str(OWNER_A),
        source_id=source_a["id"],
        dedup_key="c" * 64,
        request_hash="d" * 64,
    )
    execute_test_sql_params(seeded_url, main_url, JOB_INSERT_SQL, first_params)
    duplicate_params = _job_insert_params(
        job_id=str(uuid4()),
        workspace_id=space_a["id"],
        owner_id=str(OWNER_A),
        source_id=source_a["id"],
        dedup_key="c" * 64,
        request_hash="e" * 64,
    )
    with pytest.raises(SQLAlchemyError) as dup_exc:
        execute_test_sql_params(seeded_url, main_url, JOB_INSERT_SQL, duplicate_params)
    assert "uq_ingestion_jobs_idempotency" in str(dup_exc.value)
