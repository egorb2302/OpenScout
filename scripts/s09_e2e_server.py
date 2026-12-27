import atexit
import contextlib
import os
import re
import secrets
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from sqlalchemy import create_engine, text  # noqa: E402
from sqlalchemy.engine import URL, make_url  # noqa: E402
from sqlalchemy.pool import NullPool  # noqa: E402

from tests.support import run_alembic, sync_database_url  # noqa: E402

HOST = "127.0.0.1"
OFFLINE_LANGFUSE_ENV = {
    "SCOUT_LANGFUSE_ENABLED": "false",
    "SCOUT_LANGFUSE_BASE_URL": "",
    "SCOUT_LANGFUSE_PROJECT_ID": "",
    "SCOUT_LANGFUSE_SECRET_KEY": "",
    "SCOUT_LANGFUSE_TIMEOUT_SECONDS": "5.0",
}


def _build_database_url(template_url: str, database_name: str) -> str:
    parsed = make_url(template_url)
    return URL.create(
        drivername=parsed.drivername,
        username=parsed.username,
        password=parsed.password,
        host=parsed.host,
        port=parsed.port,
        database=database_name,
    ).render_as_string(hide_password=False)


def _create_database(template_url: str) -> tuple[str, str, str]:
    parsed = make_url(template_url)
    if (parsed.host or "") not in {"127.0.0.1", "localhost", "::1"}:
        raise RuntimeError("E2E requires a loopback PostgreSQL host")
    admin_url = _build_database_url(template_url, "postgres")
    database_name = f"scout_e2e_{secrets.token_hex(4)}"
    engine = create_engine(
        sync_database_url(admin_url),
        isolation_level="AUTOCOMMIT",
        poolclass=NullPool,
    )
    try:
        with engine.connect() as connection:
            connection.execute(text(f'CREATE DATABASE "{database_name}"'))
    finally:
        engine.dispose()
    return admin_url, database_name, _build_database_url(template_url, database_name)


def _drop_database(admin_url: str, database_name: str) -> None:
    if not re.fullmatch(r"scout_e2e_[0-9a-f]{8}", database_name):
        raise RuntimeError("Refusing to drop an unexpected database name")
    engine = create_engine(
        sync_database_url(admin_url),
        isolation_level="AUTOCOMMIT",
        poolclass=NullPool,
    )
    try:
        with engine.connect() as connection:
            connection.execute(
                text(
                    "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                    "WHERE datname = :name AND pid <> pg_backend_pid()"
                ),
                {"name": database_name},
            )
            connection.execute(text(f'DROP DATABASE IF EXISTS "{database_name}"'))
    finally:
        engine.dispose()


def _wait_ready(url: str, process: subprocess.Popen[bytes], timeout: float = 60.0) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if process.poll() is not None:
            raise RuntimeError(f"Server exited before ready with code {process.returncode}")
        try:
            with urllib.request.urlopen(url, timeout=2) as response:
                if response.status == 200:
                    return
        except Exception:
            time.sleep(0.25)
    raise RuntimeError("Server did not become ready")


def _stop_process(process: subprocess.Popen[bytes] | None) -> None:
    if process is not None and process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=8)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)


def main() -> int:
    template_url = (
        os.environ.get("SCOUT_E2E_DB_TEMPLATE")
        or os.environ.get("SCOUT_TEST_DATABASE_URL")
        or "postgresql+asyncpg://scout:scout@127.0.0.1:55432/scout_test"
    )
    port = int(os.environ.get("SCOUT_E2E_PORT", "3850"))
    log_dir = PROJECT_ROOT / ".local" / "s09-e2e"
    log_dir.mkdir(parents=True, exist_ok=True)
    storage_dir = Path(tempfile.mkdtemp(prefix="scout_s09_e2e_"))
    admin_url, database_name, database_url = _create_database(template_url)
    worker_handle: Any = None
    api_handle: Any = None
    worker: subprocess.Popen[bytes] | None = None
    api: subprocess.Popen[bytes] | None = None
    cleaned = False

    def cleanup() -> None:
        nonlocal cleaned
        if cleaned:
            return
        cleaned = True
        _stop_process(api)
        _stop_process(worker)
        for handle in (api_handle, worker_handle):
            if handle is not None:
                with contextlib.suppress(Exception):
                    handle.close()
        with contextlib.suppress(Exception):
            _drop_database(admin_url, database_name)
        shutil.rmtree(storage_dir, ignore_errors=True)

    atexit.register(cleanup)

    def handle_signal(signum: int, _frame: Any) -> None:
        cleanup()
        raise SystemExit(0)

    for signal_name in ("SIGINT", "SIGTERM"):
        with_signal = getattr(signal, signal_name, None)
        if with_signal is not None:
            with contextlib.suppress(ValueError, OSError):
                signal.signal(with_signal, handle_signal)

    try:
        run_alembic(database_url, "upgrade", "head")
        env = {
            key: value
            for key, value in os.environ.items()
            if not key.startswith(
                ("SCOUT_LIVE_MODEL", "SCOUT_LANGFUSE", "SCOUT_TRACING", "LANGFUSE_", "OTEL_")
            )
        }
        env.update(OFFLINE_LANGFUSE_ENV)
        env.update(
            {
                "SCOUT_MODE": "demo",
                "SCOUT_DATABASE_URL": database_url,
                "SCOUT_TEST_DATABASE_URL": template_url,
                "SCOUT_STORAGE_DIR": str(storage_dir),
                "SCOUT_WEB_DIST_DIR": str(PROJECT_ROOT / "web" / "dist"),
                "SCOUT_LOG_LEVEL": "INFO",
                "SCOUT_WORKER_POLL_SECONDS": "0.2",
                "SCOUT_JOB_LEASE_SECONDS": "30",
                "SCOUT_DEMO_SOURCE_DELAY_MS": "0",
            }
        )
        worker_log = log_dir / "worker.log"
        worker_err = log_dir / "worker.err.log"
        worker_handle = worker_log.open("wb")
        worker_err_handle = worker_err.open("wb")
        seeded = subprocess.run(
            [sys.executable, "-m", "scout.seed"],
            cwd=str(PROJECT_ROOT),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=120,
            check=False,
        )
        if seeded.returncode != 0:
            raise RuntimeError(f"Demo seed failed: {seeded.stderr[-500:] or seeded.stdout[-500:]}")
        worker = subprocess.Popen(
            [sys.executable, "-m", "scout.worker"],
            cwd=str(PROJECT_ROOT),
            env=env,
            stdout=worker_handle,
            stderr=worker_err_handle,
        )
        api_log = log_dir / "api.log"
        api_err = log_dir / "api.err.log"
        api_handle = api_log.open("wb")
        api_err_handle = api_err.open("wb")
        api = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "uvicorn",
                "scout.api.main:app",
                "--host",
                HOST,
                "--port",
                str(port),
                "--no-access-log",
                "--log-level",
                "info",
            ],
            cwd=str(PROJECT_ROOT),
            env=env,
            stdout=api_handle,
            stderr=api_err_handle,
        )
        base_url = f"http://{HOST}:{port}"
        _wait_ready(f"{base_url}/api/v1/health/ready", api)
        print(f"S09 E2E server ready at {base_url}", flush=True)
        return api.wait()
    finally:
        cleanup()


if __name__ == "__main__":
    raise SystemExit(main())
