import shutil
import socket
import time
from pathlib import Path

import httpx
import pytest
from sqlalchemy.engine import make_url

from scout.api.main import create_app
from scout.readiness import DEFAULT_ALEMBIC_SCRIPT_LOCATION
from scout.seed import check_database, seed_database
from tests.support import (
    ALEMBIC_SCRIPT_LOCATION,
    LocalTcpProxy,
    asgi_client,
    execute_test_sql,
    fetch_test_scalar,
    make_settings,
    run_alembic,
)

HEAD = "0002_s01_metadata_object"
GOLDEN_DIGEST = "sha256:26c8a37cc0ffb8d0e838cfeb4ad0833559121d0f4308a2556825ca68251433a8"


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
    (versions_dir / "0003_test_head.py").write_text(
        'revision = "0003_test_head"\n'
        'down_revision = "0002_s01_metadata_object"\n'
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
            ) == ("0003_test_head")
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
        exists = fetch_test_scalar(
            test_url,
            main_url,
            "SELECT to_regclass('public.demo_documents') IS NOT NULL",
        )
        assert exists is False
    finally:
        run_alembic(test_url, "upgrade", "head")
    assert (
        fetch_test_scalar(
            test_url,
            main_url,
            "SELECT to_regclass('public.demo_documents') IS NOT NULL",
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
async def test_upgrade_from_0001_schema_preserves_corpus_and_adds_constraint(
    test_url: str,
    main_url: str,
) -> None:
    run_alembic(test_url, "downgrade", "base")
    try:
        run_alembic(test_url, "upgrade", "0001_s01_scaffold")
        assert (
            fetch_test_scalar(test_url, main_url, "SELECT version_num FROM alembic_version")
            == "0001_s01_scaffold"
        )
        assert _metadata_constraint_exists(test_url, main_url) is False

        seed_result = await seed_database(test_url)
        assert seed_result["ok"] is True
        assert seed_result["inserted"] == 45
        before = await check_database(test_url)
        assert before["ok"] is True
        assert before["integrity"] == "ok"

        run_alembic(test_url, "upgrade", "head")
        assert (
            fetch_test_scalar(test_url, main_url, "SELECT version_num FROM alembic_version") == HEAD
        )
        assert _metadata_constraint_exists(test_url, main_url) is True
        assert fetch_test_scalar(test_url, main_url, "SELECT count(*) FROM demo_documents") == 45
        after = await check_database(test_url)
        assert after["ok"] is True
        assert after["integrity"] == "ok"
        assert after["actual_digest"] == GOLDEN_DIGEST

        app = create_app(settings=make_settings(test_url))
        async with asgi_client(app) as client:
            ready = await client.get("/api/v1/health/ready")
            assert ready.status_code == 200
            assert ready.json()["checks"] == {"database": "ok", "migrations": "ok"}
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
        assert _metadata_constraint_exists(test_url, main_url) is True
    finally:
        run_alembic(test_url, "upgrade", "head")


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
