import json
import shutil
import socket
import threading
import time
from pathlib import Path
from uuid import uuid4

import httpx
import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.pool import NullPool

from scout.api.main import create_app
from scout.corpus.generator import load_corpus
from scout.readiness import DEFAULT_ALEMBIC_SCRIPT_LOCATION
from scout.seed import check_database, seed_database
from tests.support import (
    ALEMBIC_SCRIPT_LOCATION,
    LocalTcpProxy,
    asgi_client,
    execute_test_sql,
    execute_test_sql_many,
    fetch_test_scalar,
    make_settings,
    run_alembic,
    sync_database_url,
)

HEAD = "0012_s07_override_shape"
GOLDEN_DIGEST = "sha256:26c8a37cc0ffb8d0e838cfeb4ad0833559121d0f4308a2556825ca68251433a8"


LEGACY_INSERT_SQL = (
    "INSERT INTO demo_documents (id, source_id, slug, kind, revision, title, content, "
    "content_hash, metadata, corpus_revision, synthetic, origin) VALUES "
    "(CAST(:id AS uuid), CAST(:source_id AS uuid), :slug, :kind, :revision, :title, "
    ":content, :content_hash, CAST(:metadata AS jsonb), :corpus_revision, true, 'synthetic')"
)


def _legacy_corpus_params() -> list[dict[str, object]]:
    docs = load_corpus()
    return [
        {
            "id": str(doc.id),
            "source_id": str(doc.source_id),
            "slug": doc.slug,
            "kind": doc.kind,
            "revision": doc.revision,
            "title": doc.title,
            "content": doc.content,
            "content_hash": doc.content_hash,
            "metadata": json.dumps(doc.metadata, ensure_ascii=False),
            "corpus_revision": doc.corpus_revision,
        }
        for doc in docs
    ]


def _insert_legacy_corpus(test_url: str, main_url: str) -> None:
    execute_test_sql_many(
        test_url,
        main_url,
        LEGACY_INSERT_SQL,
        _legacy_corpus_params(),
    )


def _unused_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def test_health_ok_on_migrated_database(test_url: str) -> None:
    app = create_app(settings=make_settings(test_url))
    app.state.alembic_script_location = DEFAULT_ALEMBIC_SCRIPT_LOCATION
    import asyncio

    async def run() -> tuple[httpx.Response, httpx.Response]:
        async with asgi_client(app) as client:
            live = await client.get("/api/v1/health/live")
            ready = await client.get("/api/v1/health/ready")
            return live, ready

    live, ready = asyncio.run(run())
    assert live.status_code == 200
    assert live.json() == {"status": "live", "mode": "demo"}
    assert ready.status_code == 200
    assert ready.json() == {
        "status": "ready",
        "mode": "demo",
        "checks": {"database": "ok", "migrations": "ok"},
    }


@pytest.mark.asyncio
async def test_liveness_stays_up_when_database_is_down(test_url: str) -> None:
    bad_port = _unused_port()
    bad_url = make_url(test_url).set(port=bad_port).render_as_string(hide_password=False)
    app = create_app(settings=make_settings(test_url, database_url=bad_url))
    async with asgi_client(app) as client:
        live = await client.get("/api/v1/health/live")
        assert live.status_code == 200
        assert live.json() == {"status": "live", "mode": "demo"}
        started = time.perf_counter()
        ready = await client.get("/api/v1/health/ready")
        elapsed = time.perf_counter() - started
        assert ready.status_code == 503
        body = ready.json()
        assert body["code"] == "not_ready"
        assert body["message"] == "Service is not ready"
        assert body["retryable"] is True
        assert body["request_id"] == ready.headers["X-Request-ID"]
        assert body["status"] == "not_ready"
        assert body["checks"] == {"database": "down", "migrations": "unknown"}
        assert elapsed < 3.0


@pytest.mark.asyncio
async def test_readiness_connection_loss_and_recovery(test_url: str) -> None:
    parsed = make_url(test_url)
    proxy = LocalTcpProxy(str(parsed.host) or "127.0.0.1", int(parsed.port or 5432))
    proxy.start()
    proxied_url = parsed.set(port=proxy.port).render_as_string(hide_password=False)
    app = create_app(settings=make_settings(test_url, database_url=proxied_url))
    try:
        async with asgi_client(app) as client:
            first = await client.get("/api/v1/health/ready")
            assert first.status_code == 200
            assert first.json()["checks"] == {"database": "ok", "migrations": "ok"}

            proxy.stop()
            started = time.perf_counter()
            down = await client.get("/api/v1/health/ready")
            elapsed = time.perf_counter() - started
            assert down.status_code == 503
            assert down.json()["checks"]["database"] == "down"
            assert elapsed < 3.0

            live = await client.get("/api/v1/health/live")
            assert live.status_code == 200

            proxy.start()
            recovered: httpx.Response | None = None
            deadline = time.time() + 5.0
            while time.time() < deadline:
                recovered = await client.get("/api/v1/health/ready")
                if recovered.status_code == 200:
                    break
                await _async_sleep(0.1)
            assert recovered is not None
            assert recovered.status_code == 200
            assert recovered.json()["checks"] == {"database": "ok", "migrations": "ok"}
    finally:
        proxy.stop()


async def _async_sleep(seconds: float) -> None:
    import asyncio

    await asyncio.sleep(seconds)


@pytest.mark.asyncio
async def test_missing_alembic_table_reports_missing_migration(
    test_url: str,
    main_url: str,
) -> None:
    execute_test_sql(
        test_url,
        main_url,
        "ALTER TABLE alembic_version RENAME TO alembic_version_hidden",
    )
    try:
        app = create_app(settings=make_settings(test_url))
        async with asgi_client(app) as client:
            ready = await client.get("/api/v1/health/ready")
            assert ready.status_code == 503
            body = ready.json()
            assert body["code"] == "not_ready"
            assert body["checks"] == {"database": "ok", "migrations": "missing"}
    finally:
        execute_test_sql(
            test_url,
            main_url,
            "ALTER TABLE alembic_version_hidden RENAME TO alembic_version",
        )


@pytest.mark.asyncio
async def test_empty_alembic_version_reports_missing_migration(
    test_url: str,
    main_url: str,
) -> None:
    execute_test_sql(test_url, main_url, "DELETE FROM alembic_version")
    try:
        app = create_app(settings=make_settings(test_url))
        async with asgi_client(app) as client:
            ready = await client.get("/api/v1/health/ready")
            assert ready.status_code == 503
            assert ready.json()["checks"] == {"database": "ok", "migrations": "missing"}
    finally:
        execute_test_sql(
            test_url,
            main_url,
            f"INSERT INTO alembic_version (version_num) VALUES ('{HEAD}')",
        )


@pytest.mark.asyncio
async def test_unknown_migration_version(test_url: str, main_url: str) -> None:
    execute_test_sql(test_url, main_url, "UPDATE alembic_version SET version_num = 'deadbeef'")
    try:
        app = create_app(settings=make_settings(test_url))
        async with asgi_client(app) as client:
            ready = await client.get("/api/v1/health/ready")
            assert ready.status_code == 503
            assert ready.json()["checks"] == {"database": "ok", "migrations": "unknown"}
    finally:
        execute_test_sql(
            test_url,
            main_url,
            f"UPDATE alembic_version SET version_num = '{HEAD}'",
        )


@pytest.mark.asyncio
async def test_abbreviated_revision_is_unknown_not_behind(test_url: str, main_url: str) -> None:
    execute_test_sql(test_url, main_url, "UPDATE alembic_version SET version_num = '0002'")
    try:
        app = create_app(settings=make_settings(test_url))
        async with asgi_client(app) as client:
            ready = await client.get("/api/v1/health/ready")
            assert ready.status_code == 503
            assert ready.json()["checks"] == {"database": "ok", "migrations": "unknown"}
    finally:
        execute_test_sql(
            test_url,
            main_url,
            f"UPDATE alembic_version SET version_num = '{HEAD}'",
        )


@pytest.mark.asyncio
async def test_two_revision_chain_behind_then_ready(
    test_url: str,
    main_url: str,
    tmp_path: Path,
) -> None:
    scripts_dir = tmp_path / "migrations"
    versions_dir = scripts_dir / "versions"
    versions_dir.mkdir(parents=True)
    shutil.copy(ALEMBIC_SCRIPT_LOCATION / "env.py", scripts_dir / "env.py")
    shutil.copy(
        ALEMBIC_SCRIPT_LOCATION / "versions" / "0001_s01_scaffold.py",
        versions_dir / "0001_s01_scaffold.py",
    )
    shutil.copy(
        ALEMBIC_SCRIPT_LOCATION / "versions" / "0002_s01_metadata_object.py",
        versions_dir / "0002_s01_metadata_object.py",
    )
    shutil.copy(
        ALEMBIC_SCRIPT_LOCATION / "versions" / "0003_s02_workspaces_versions.py",
        versions_dir / "0003_s02_workspaces_versions.py",
    )
    shutil.copy(
        ALEMBIC_SCRIPT_LOCATION / "versions" / "0004_s03_ingestion_jobs.py",
        versions_dir / "0004_s03_ingestion_jobs.py",
    )
    shutil.copy(
        ALEMBIC_SCRIPT_LOCATION / "versions" / "0005_s04_chunks_vectors.py",
        versions_dir / "0005_s04_chunks_vectors.py",
    )
    shutil.copy(
        ALEMBIC_SCRIPT_LOCATION / "versions" / "0006_s05_search_rag.py",
        versions_dir / "0006_s05_search_rag.py",
    )
    shutil.copy(
        ALEMBIC_SCRIPT_LOCATION / "versions" / "0007_s06_hybrid_search.py",
        versions_dir / "0007_s06_hybrid_search.py",
    )
    shutil.copy(
        ALEMBIC_SCRIPT_LOCATION / "versions" / "0008_s07_career_matrix.py",
        versions_dir / "0008_s07_career_matrix.py",
    )
    shutil.copy(
        ALEMBIC_SCRIPT_LOCATION / "versions" / "0009_s07_hardening.py",
        versions_dir / "0009_s07_hardening.py",
    )
    shutil.copy(
        ALEMBIC_SCRIPT_LOCATION / "versions" / "0010_s07_hardening.py",
        versions_dir / "0010_s07_hardening.py",
    )
    shutil.copy(
        ALEMBIC_SCRIPT_LOCATION / "versions" / "0011_s07_rep_consistency.py",
        versions_dir / "0011_s07_rep_consistency.py",
    )
    shutil.copy(
        ALEMBIC_SCRIPT_LOCATION / "versions" / "0012_s07_override_shape.py",
        versions_dir / "0012_s07_override_shape.py",
    )
    (versions_dir / "0013_test_head.py").write_text(
        'revision = "0013_test_head"\n'
        'down_revision = "0012_s07_override_shape"\n'
        "branch_labels = None\n"
        "depends_on = None\n\n"
        "def upgrade() -> None:\n"
        "    pass\n\n"
        "def downgrade() -> None:\n"
        "    pass\n",
        encoding="utf-8",
    )
    try:
        app = create_app(
            settings=make_settings(test_url),
            alembic_script_location=scripts_dir,
        )
        async with asgi_client(app) as client:
            behind = await client.get("/api/v1/health/ready")
            assert behind.status_code == 503
            assert behind.json()["checks"] == {"database": "ok", "migrations": "behind"}

            run_alembic(test_url, "upgrade", "head", script_location=scripts_dir)
            assert fetch_test_scalar(
                test_url, main_url, "SELECT version_num FROM alembic_version"
            ) == ("0013_test_head")
            current = await client.get("/api/v1/health/ready")
            assert current.status_code == 200
            assert current.json()["checks"] == {"database": "ok", "migrations": "ok"}

            execute_test_sql(test_url, main_url, "UPDATE alembic_version SET version_num = 'zzzz'")
            unknown = await client.get("/api/v1/health/ready")
            assert unknown.status_code == 503
            assert unknown.json()["checks"] == {"database": "ok", "migrations": "unknown"}
    finally:
        execute_test_sql(
            test_url,
            main_url,
            f"UPDATE alembic_version SET version_num = '{HEAD}'",
        )

    restored_app = create_app(settings=make_settings(test_url))
    async with asgi_client(restored_app) as client:
        restored = await client.get("/api/v1/health/ready")
        assert restored.status_code == 200
        assert restored.json()["checks"] == {"database": "ok", "migrations": "ok"}


@pytest.mark.asyncio
async def test_upgrade_downgrade_upgrade_cycle(test_url: str, main_url: str) -> None:
    run_alembic(test_url, "downgrade", "base")
    try:
        demo_table = fetch_test_scalar(
            test_url,
            main_url,
            "SELECT to_regclass('public.demo_documents') IS NOT NULL",
        )
        workspaces_table = fetch_test_scalar(
            test_url,
            main_url,
            "SELECT to_regclass('public.workspaces') IS NOT NULL",
        )
        assert demo_table is False
        assert workspaces_table is False
    finally:
        run_alembic(test_url, "upgrade", "head")
    assert (
        fetch_test_scalar(
            test_url,
            main_url,
            "SELECT to_regclass('public.demo_documents') IS NOT NULL",
        )
        is False
    )
    assert (
        fetch_test_scalar(
            test_url,
            main_url,
            "SELECT to_regclass('public.workspaces') IS NOT NULL",
        )
        is True
    )
    assert fetch_test_scalar(test_url, main_url, "SELECT version_num FROM alembic_version") == HEAD
    app = create_app(settings=make_settings(test_url))
    async with asgi_client(app) as client:
        ready = await client.get("/api/v1/health/ready")
        assert ready.status_code == 200


def _metadata_constraint_exists(test_url: str, main_url: str) -> bool:
    return bool(
        fetch_test_scalar(
            test_url,
            main_url,
            "SELECT EXISTS (SELECT 1 FROM pg_constraint "
            "WHERE conname = 'ck_demo_documents_metadata_object' "
            "AND conrelid = 'demo_documents'::regclass)",
        )
    )


@pytest.mark.asyncio
async def test_upgrade_from_0002_legacy_corpus_is_preserved(
    test_url: str,
    main_url: str,
) -> None:
    run_alembic(test_url, "downgrade", "base")
    try:
        run_alembic(test_url, "upgrade", "0002_s01_metadata_object")
        _insert_legacy_corpus(test_url, main_url)
        assert fetch_test_scalar(test_url, main_url, "SELECT count(*) FROM demo_documents") == 45
        run_alembic(test_url, "upgrade", "head")
        assert (
            fetch_test_scalar(test_url, main_url, "SELECT version_num FROM alembic_version") == HEAD
        )
        assert (
            fetch_test_scalar(
                test_url,
                main_url,
                "SELECT to_regclass('public.demo_documents') IS NOT NULL",
            )
            is False
        )
        assert fetch_test_scalar(test_url, main_url, "SELECT count(*) FROM source_versions") == 45
        assert fetch_test_scalar(test_url, main_url, "SELECT count(*) FROM sources") == 40
        assert fetch_test_scalar(test_url, main_url, "SELECT count(*) FROM contents") == 44
        shared_hashes = fetch_test_scalar(
            test_url,
            main_url,
            "SELECT count(DISTINCT v.content_hash) FROM source_versions v "
            "JOIN sources s ON s.id = v.source_id WHERE s.slug IN "
            "('vacancy-control-a', 'vacancy-control-a-copy')",
        )
        assert shared_hashes == 1
        after = await check_database(test_url)
        assert after["ok"] is True
        assert after["integrity"] == "ok"
        assert after["actual_digest"] == GOLDEN_DIGEST
        seed_result = await seed_database(test_url)
        assert seed_result["ok"] is True
        assert seed_result["inserted"] == 0
        assert seed_result["unchanged"] == 45
        app = create_app(settings=make_settings(test_url))
        async with asgi_client(app) as client:
            ready = await client.get("/api/v1/health/ready")
            assert ready.status_code == 200
            assert ready.json()["checks"] == {"database": "ok", "migrations": "ok"}
    finally:
        run_alembic(test_url, "upgrade", "head")


@pytest.mark.asyncio
async def test_upgrade_0002_blocks_concurrent_s01_seed_and_preserves_corpus(
    test_url: str,
    main_url: str,
) -> None:
    run_alembic(test_url, "downgrade", "base")
    try:
        run_alembic(test_url, "upgrade", "0002_s01_metadata_object")
        params = _legacy_corpus_params()
        engine = create_engine(sync_database_url(test_url), poolclass=NullPool)
        writer = engine.connect()
        writer_tx = writer.begin()
        errors: list[BaseException] = []
        try:
            writer.execute(text(LEGACY_INSERT_SQL), params)
            assert fetch_test_scalar(test_url, main_url, "SELECT 1") == 1

            def run_upgrade() -> None:
                try:
                    run_alembic(test_url, "upgrade", "head")
                except BaseException as exc:
                    errors.append(exc)

            thread = threading.Thread(target=run_upgrade, daemon=True)
            thread.start()
            deadline = time.monotonic() + 10.0
            blocked = False
            while time.monotonic() < deadline and thread.is_alive():
                waiters = fetch_test_scalar(
                    test_url,
                    main_url,
                    "SELECT count(*) FROM pg_stat_activity "
                    "WHERE datname = current_database() AND wait_event_type = 'Lock'",
                )
                if int(waiters) >= 1:
                    blocked = True
                    break
                time.sleep(0.05)
            assert blocked, errors
            writer_tx.commit()
        finally:
            if writer_tx.is_active:
                writer_tx.rollback()
            writer.close()
            engine.dispose()
        thread.join(timeout=60)
        assert not thread.is_alive()
        assert errors == []
        assert (
            fetch_test_scalar(test_url, main_url, "SELECT version_num FROM alembic_version") == HEAD
        )
        assert fetch_test_scalar(test_url, main_url, "SELECT count(*) FROM source_versions") == 45
        assert fetch_test_scalar(test_url, main_url, "SELECT count(*) FROM sources") == 40
        assert fetch_test_scalar(test_url, main_url, "SELECT count(*) FROM contents") == 44
        check = await check_database(test_url)
        assert check["ok"] is True
        assert check["integrity"] == "ok"
        assert check["actual_digest"] == GOLDEN_DIGEST
    finally:
        run_alembic(test_url, "upgrade", "head")


@pytest.mark.asyncio
async def test_upgrade_0002_adds_constraint_and_0003_creates_empty_demo_workspace(
    test_url: str,
    main_url: str,
) -> None:
    run_alembic(test_url, "downgrade", "base")
    try:
        run_alembic(test_url, "upgrade", "0001_s01_scaffold")
        assert _metadata_constraint_exists(test_url, main_url) is False
        run_alembic(test_url, "upgrade", "0002_s01_metadata_object")
        assert _metadata_constraint_exists(test_url, main_url) is True
        assert (
            fetch_test_scalar(test_url, main_url, "SELECT version_num FROM alembic_version")
            == "0002_s01_metadata_object"
        )
        run_alembic(test_url, "upgrade", "head")
        assert (
            fetch_test_scalar(test_url, main_url, "SELECT version_num FROM alembic_version") == HEAD
        )
        check = await check_database(test_url)
        assert check["ok"] is False
        assert check["integrity"] == "empty"
        assert fetch_test_scalar(test_url, main_url, "SELECT count(*) FROM workspaces") == 1
    finally:
        run_alembic(test_url, "upgrade", "head")


@pytest.mark.asyncio
async def test_upgrade_0002_idempotent_when_constraint_already_exists(
    test_url: str,
    main_url: str,
) -> None:
    run_alembic(test_url, "downgrade", "base")
    try:
        run_alembic(test_url, "upgrade", "0001_s01_scaffold")
        execute_test_sql(
            test_url,
            main_url,
            "ALTER TABLE demo_documents ADD CONSTRAINT ck_demo_documents_metadata_object "
            "CHECK (jsonb_typeof(metadata) = 'object')",
        )
        run_alembic(test_url, "upgrade", "head")
        assert (
            fetch_test_scalar(test_url, main_url, "SELECT version_num FROM alembic_version") == HEAD
        )
        assert (
            fetch_test_scalar(
                test_url,
                main_url,
                "SELECT to_regclass('public.workspaces') IS NOT NULL",
            )
            is True
        )
    finally:
        run_alembic(test_url, "upgrade", "head")


@pytest.mark.asyncio
async def test_migration_0003_rejects_corrupted_legacy_corpus(
    test_url: str,
    main_url: str,
) -> None:
    run_alembic(test_url, "downgrade", "base")
    try:
        run_alembic(test_url, "upgrade", "0002_s01_metadata_object")
        _insert_legacy_corpus(test_url, main_url)
        execute_test_sql(
            test_url,
            main_url,
            "ALTER TABLE demo_documents DISABLE TRIGGER USER",
        )
        execute_test_sql(
            test_url,
            main_url,
            "UPDATE demo_documents SET content = content || ' tampered' WHERE slug = 'vacancy-001'",
        )
        execute_test_sql(
            test_url,
            main_url,
            "ALTER TABLE demo_documents ENABLE TRIGGER USER",
        )
        with pytest.raises(RuntimeError):
            run_alembic(test_url, "upgrade", "head")
        assert (
            fetch_test_scalar(test_url, main_url, "SELECT version_num FROM alembic_version")
            == "0002_s01_metadata_object"
        )
        assert fetch_test_scalar(test_url, main_url, "SELECT count(*) FROM demo_documents") == 45
        assert (
            fetch_test_scalar(
                test_url,
                main_url,
                "SELECT to_regclass('public.workspaces') IS NOT NULL",
            )
            is False
        )
    finally:
        if fetch_test_scalar(
            test_url,
            main_url,
            "SELECT to_regclass('public.demo_documents') IS NOT NULL",
        ):
            execute_test_sql(test_url, main_url, "TRUNCATE TABLE demo_documents")
        run_alembic(test_url, "upgrade", "head")


@pytest.mark.asyncio
async def test_migration_0003_mid_transfer_failure_rolls_back(
    test_url: str,
    main_url: str,
    tmp_path: Path,
) -> None:
    scripts_dir = tmp_path / "migrations"
    versions_dir = scripts_dir / "versions"
    versions_dir.mkdir(parents=True)
    shutil.copy(ALEMBIC_SCRIPT_LOCATION / "env.py", scripts_dir / "env.py")
    for name in ("0001_s01_scaffold.py", "0002_s01_metadata_object.py"):
        shutil.copy(ALEMBIC_SCRIPT_LOCATION / "versions" / name, versions_dir / name)
    migration_text = (
        ALEMBIC_SCRIPT_LOCATION / "versions" / "0003_s02_workspaces_versions.py"
    ).read_text(encoding="utf-8")
    marker = (
        '    op.execute("DROP TRIGGER IF EXISTS trg_demo_documents_immutable ON demo_documents")'
    )
    assert marker in migration_text
    broken = migration_text.replace(
        marker,
        '    raise RuntimeError("simulated mid-transfer failure")\n' + marker,
        1,
    )
    (versions_dir / "0003_s02_workspaces_versions.py").write_text(broken, encoding="utf-8")
    run_alembic(test_url, "downgrade", "base")
    try:
        run_alembic(test_url, "upgrade", "0002_s01_metadata_object")
        _insert_legacy_corpus(test_url, main_url)
        with pytest.raises(RuntimeError):
            run_alembic(test_url, "upgrade", "head", script_location=scripts_dir)
        assert (
            fetch_test_scalar(test_url, main_url, "SELECT version_num FROM alembic_version")
            == "0002_s01_metadata_object"
        )
        assert fetch_test_scalar(test_url, main_url, "SELECT count(*) FROM demo_documents") == 45
        for table in ("workspaces", "contents", "sources", "source_versions"):
            assert (
                fetch_test_scalar(
                    test_url,
                    main_url,
                    f"SELECT to_regclass('public.{table}') IS NOT NULL",
                )
                is False
            )
    finally:
        run_alembic(test_url, "upgrade", "head")


@pytest.mark.asyncio
async def test_migration_0003_downgrade_refuses_personal_and_restores_demo(
    test_url: str,
    main_url: str,
) -> None:
    seed_result = await seed_database(test_url)
    assert seed_result["ok"] is True
    personal_id = str(uuid4())
    execute_test_sql(
        test_url,
        main_url,
        f"INSERT INTO workspaces (id, owner_id, title, template) "
        f"VALUES ('{personal_id}', 'b3f0a1c2-4d5e-4f60-8a7b-9c0d1e2f3a4b', 'Personal', 'custom')",
    )
    with pytest.raises(RuntimeError):
        run_alembic(test_url, "downgrade", "0002_s01_metadata_object")
    assert fetch_test_scalar(test_url, main_url, "SELECT version_num FROM alembic_version") == HEAD
    assert fetch_test_scalar(test_url, main_url, "SELECT count(*) FROM source_versions") == 45
    assert fetch_test_scalar(test_url, main_url, "SELECT count(*) FROM workspaces") == 2
    execute_test_sql(test_url, main_url, f"DELETE FROM workspaces WHERE id = '{personal_id}'")
    run_alembic(test_url, "downgrade", "0002_s01_metadata_object")
    assert (
        fetch_test_scalar(test_url, main_url, "SELECT version_num FROM alembic_version")
        == "0002_s01_metadata_object"
    )
    assert fetch_test_scalar(test_url, main_url, "SELECT count(*) FROM demo_documents") == 45
    assert (
        fetch_test_scalar(
            test_url,
            main_url,
            "SELECT to_regclass('public.workspaces') IS NOT NULL",
        )
        is False
    )
    assert _metadata_constraint_exists(test_url, main_url) is True
    trigger_count = fetch_test_scalar(
        test_url,
        main_url,
        "SELECT count(*) FROM pg_trigger WHERE tgname = 'trg_demo_documents_immutable' "
        "AND tgrelid = 'demo_documents'::regclass AND NOT tgisinternal",
    )
    assert trigger_count == 1
    run_alembic(test_url, "upgrade", "head")
    assert fetch_test_scalar(test_url, main_url, "SELECT version_num FROM alembic_version") == HEAD
    assert fetch_test_scalar(test_url, main_url, "SELECT count(*) FROM source_versions") == 45
    check = await check_database(test_url)
    assert check["ok"] is True
    assert check["actual_digest"] == GOLDEN_DIGEST


@pytest.mark.asyncio
async def test_live_mode_health_works(test_url: str) -> None:
    app = create_app(settings=make_settings(test_url, mode="live"))
    async with asgi_client(app) as client:
        live = await client.get("/api/v1/health/live")
        ready = await client.get("/api/v1/health/ready")
        assert live.status_code == 200
        assert live.json() == {"status": "live", "mode": "live"}
        assert ready.status_code == 200
        assert ready.json()["mode"] == "live"
        assert ready.json()["checks"] == {"database": "ok", "migrations": "ok"}
