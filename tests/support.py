import asyncio
import json
import re
import socket
import threading
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx
import uvicorn
from alembic.config import Config
from fastapi import FastAPI
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.pool import NullPool

from alembic import command
from scout.config import Settings

PROJECT_ROOT = Path(__file__).resolve().parents[1]
ALEMBIC_INI = PROJECT_ROOT / "alembic.ini"
ALEMBIC_SCRIPT_LOCATION = PROJECT_ROOT / "alembic"
HEX_REQUEST_ID = re.compile(r"^[0-9a-f]{32}$")


class DatabaseGuardError(RuntimeError):
    pass


def sync_database_url(url: str) -> str:
    parsed = make_url(url)
    if parsed.drivername in {"postgresql+asyncpg", "postgresql+psycopg"}:
        return parsed.set(drivername="postgresql+psycopg").render_as_string(hide_password=False)
    return url


def assert_safe_test_database(test_url: str, main_url: str) -> str:
    test_name = make_url(test_url).database or ""
    main_name = make_url(main_url).database or ""
    if not test_name:
        raise DatabaseGuardError("Test database name is missing")
    if test_name == main_name:
        raise DatabaseGuardError("Test database matches the main database")
    if not test_name.endswith("_test"):
        raise DatabaseGuardError("Test database name must end with _test")
    engine = create_engine(sync_database_url(test_url), poolclass=NullPool)
    try:
        with engine.connect() as connection:
            actual = str(connection.execute(text("SELECT current_database()")).scalar_one())
    finally:
        engine.dispose()
    if actual == main_name:
        raise DatabaseGuardError("Connected test database matches the main database")
    if not actual.endswith("_test"):
        raise DatabaseGuardError("Connected database name must end with _test")
    if actual != test_name:
        raise DatabaseGuardError("Connected database does not match the configured test database")
    return actual


def run_alembic(
    database_url: str,
    action: str,
    revision: str,
    script_location: Path | None = None,
) -> None:
    config = Config(str(ALEMBIC_INI))
    config.set_main_option("script_location", str(script_location or ALEMBIC_SCRIPT_LOCATION))
    config.set_main_option("sqlalchemy.url", database_url)
    if action == "upgrade":
        command.upgrade(config, revision)
    elif action == "downgrade":
        command.downgrade(config, revision)
    else:
        raise ValueError(f"Unsupported alembic action: {action}")


def reset_test_schema(test_url: str, main_url: str) -> None:
    assert_safe_test_database(test_url, main_url)
    engine = create_engine(
        sync_database_url(test_url),
        isolation_level="AUTOCOMMIT",
        poolclass=NullPool,
    )
    try:
        with engine.connect() as connection:
            connection.execute(text("DROP SCHEMA public CASCADE"))
            connection.execute(text("CREATE SCHEMA public"))
    finally:
        engine.dispose()
    run_alembic(test_url, "upgrade", "head")


def execute_test_sql(test_url: str, main_url: str, sql: str) -> None:
    assert_safe_test_database(test_url, main_url)
    engine = create_engine(
        sync_database_url(test_url), isolation_level="AUTOCOMMIT", poolclass=NullPool
    )
    try:
        with engine.connect() as connection:
            connection.execute(text(sql))
    finally:
        engine.dispose()


def execute_test_sql_params(
    test_url: str,
    main_url: str,
    sql: str,
    params: dict[str, Any],
) -> None:
    assert_safe_test_database(test_url, main_url)
    engine = create_engine(sync_database_url(test_url), poolclass=NullPool)
    try:
        with engine.begin() as connection:
            connection.execute(text(sql), params)
    finally:
        engine.dispose()


def execute_test_sql_transaction(
    test_url: str,
    main_url: str,
    statements: list[tuple[str, dict[str, Any] | None]],
) -> None:
    assert_safe_test_database(test_url, main_url)
    engine = create_engine(sync_database_url(test_url), poolclass=NullPool)
    try:
        with engine.begin() as connection:
            for sql, params in statements:
                connection.execute(text(sql), params or {})
    finally:
        engine.dispose()


def execute_test_sql_many(
    test_url: str,
    main_url: str,
    sql: str,
    params: list[dict[str, Any]],
) -> None:
    assert_safe_test_database(test_url, main_url)
    engine = create_engine(sync_database_url(test_url), poolclass=NullPool)
    try:
        with engine.begin() as connection:
            connection.execute(text(sql), params)
    finally:
        engine.dispose()


def fetch_test_scalar(test_url: str, main_url: str, sql: str) -> Any:
    assert_safe_test_database(test_url, main_url)
    engine = create_engine(sync_database_url(test_url), poolclass=NullPool)
    try:
        with engine.connect() as connection:
            return connection.execute(text(sql)).scalar_one()
    finally:
        engine.dispose()


def truncate_corpus(test_url: str, main_url: str) -> None:
    execute_test_sql(
        test_url,
        main_url,
        "TRUNCATE TABLE career_report_profile_evidence, requirement_evidence, "
        "requirement_overrides, career_report_requirements, career_report_versions, "
        "career_report_documents, career_reports, run_claim_citations, run_claims, "
        "run_citations, run_context_passages, "
        "question_run_calls, question_runs, embedding_cache_refs, index_requests, "
        "embedding_cache, embeddings, version_index_state, index_generations, chunks, "
        "chunk_slices, storage_cleanup, ingestion_jobs, source_versions, sources, contents, "
        "workspaces CASCADE",
    )


def make_settings(
    test_url: str,
    *,
    mode: str = "demo",
    delay_ms: int = 0,
    database_url: str | None = None,
    owner_id: Any = None,
    storage_dir: Any = None,
    web_dist_dir: Any = None,
    job_lease_seconds: int | None = None,
    job_max_attempts: int | None = None,
    parse_timeout_seconds: float | None = None,
    storage_orphan_grace_seconds: int | None = None,
    storage_tmp_grace_seconds: int | None = None,
    orphan_reconcile_seconds: int | None = None,
    worker_poll_seconds: float | None = None,
    embedding_model: str | None = None,
    embedding_dimension: int | None = None,
    chunk_max_tokens: int | None = None,
    chunk_overlap_tokens: int | None = None,
    embedding_cache_batch_size: int | None = None,
    question_max_attempts: int | None = None,
    answer_model_timeout_seconds: float | None = None,
    question_run_timeout_seconds: int | None = None,
    rag_context_max_tokens: int | None = None,
    live_model_base_url: str | None = None,
    live_model_api_key: str | None = None,
    live_model_id: str | None = None,
    live_model_max_input_tokens: int | None = None,
    live_model_max_output_tokens: int | None = None,
    live_model_max_cost_usd: float | None = None,
    live_model_chat_overhead_tokens: int | None = None,
    live_model_input_cost_per_mtok: float | None = None,
    live_model_output_cost_per_mtok: float | None = None,
) -> Settings:
    kwargs: dict[str, Any] = {
        "mode": mode,
        "database_url": database_url or test_url,
        "test_database_url": test_url,
        "demo_source_delay_ms": delay_ms,
        "_env_file": None,
    }
    if owner_id is not None:
        kwargs["owner_id"] = owner_id
    if storage_dir is not None:
        kwargs["storage_dir"] = storage_dir
    if web_dist_dir is not None:
        kwargs["web_dist_dir"] = web_dist_dir
    if job_lease_seconds is not None:
        kwargs["job_lease_seconds"] = job_lease_seconds
    if job_max_attempts is not None:
        kwargs["job_max_attempts"] = job_max_attempts
    if parse_timeout_seconds is not None:
        kwargs["parse_timeout_seconds"] = parse_timeout_seconds
    if storage_orphan_grace_seconds is not None:
        kwargs["storage_orphan_grace_seconds"] = storage_orphan_grace_seconds
    if storage_tmp_grace_seconds is not None:
        kwargs["storage_tmp_grace_seconds"] = storage_tmp_grace_seconds
    if orphan_reconcile_seconds is not None:
        kwargs["orphan_reconcile_seconds"] = orphan_reconcile_seconds
    if worker_poll_seconds is not None:
        kwargs["worker_poll_seconds"] = worker_poll_seconds
    if embedding_model is not None:
        kwargs["embedding_model"] = embedding_model
    if embedding_dimension is not None:
        kwargs["embedding_dimension"] = embedding_dimension
    if chunk_max_tokens is not None:
        kwargs["chunk_max_tokens"] = chunk_max_tokens
    if chunk_overlap_tokens is not None:
        kwargs["chunk_overlap_tokens"] = chunk_overlap_tokens
    if embedding_cache_batch_size is not None:
        kwargs["embedding_cache_batch_size"] = embedding_cache_batch_size
    extra = {
        "question_max_attempts": question_max_attempts,
        "answer_model_timeout_seconds": answer_model_timeout_seconds,
        "question_run_timeout_seconds": question_run_timeout_seconds,
        "rag_context_max_tokens": rag_context_max_tokens,
        "live_model_base_url": live_model_base_url,
        "live_model_api_key": live_model_api_key,
        "live_model_id": live_model_id,
        "live_model_max_input_tokens": live_model_max_input_tokens,
        "live_model_max_output_tokens": live_model_max_output_tokens,
        "live_model_max_cost_usd": live_model_max_cost_usd,
        "live_model_chat_overhead_tokens": live_model_chat_overhead_tokens,
        "live_model_input_cost_per_mtok": live_model_input_cost_per_mtok,
        "live_model_output_cost_per_mtok": live_model_output_cost_per_mtok,
    }
    for key, value in extra.items():
        if value is not None:
            kwargs[key] = value
    return Settings(**kwargs)


@asynccontextmanager
async def asgi_client(app: FastAPI) -> AsyncIterator[httpx.AsyncClient]:
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://scout.test") as client:
        yield client
    await app.state.engine.dispose()


class UvicornTestServer:
    def __init__(self, app: FastAPI, host: str = "127.0.0.1") -> None:
        self.app = app
        self.host = host
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.bind((host, 0))
            self.port = int(sock.getsockname()[1])
        config = uvicorn.Config(
            app,
            host=host,
            port=self.port,
            log_level="warning",
            access_log=False,
            log_config=None,
            lifespan="on",
        )
        self.server = uvicorn.Server(config)
        self.thread = threading.Thread(target=self._run, daemon=True)
        self._error: BaseException | None = None

    @property
    def base_url(self) -> str:
        return f"http://{self.host}:{self.port}"

    def _run(self) -> None:
        try:
            asyncio.run(self.server.serve())
        except BaseException as exc:
            self._error = exc

    def start(self, timeout: float = 10.0) -> "UvicornTestServer":
        self.thread.start()
        deadline = time.time() + timeout
        while time.time() < deadline:
            if self._error is not None:
                raise RuntimeError("Uvicorn test server failed to start") from self._error
            if self.server.started:
                return self
            time.sleep(0.01)
        raise RuntimeError("Uvicorn test server did not start in time")

    def stop(self) -> None:
        self.server.should_exit = True
        self.thread.join(timeout=5.0)

    def __enter__(self) -> "UvicornTestServer":
        return self.start()

    def __exit__(self, *_: object) -> None:
        self.stop()


class LocalTcpProxy:
    def __init__(self, target_host: str, target_port: int) -> None:
        self.target_host = target_host
        self.target_port = target_port
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind(("127.0.0.1", 0))
            self.port = int(sock.getsockname()[1])
        self._listener: socket.socket | None = None
        self._connections: list[socket.socket] = []
        self._threads: list[threading.Thread] = []
        self._running = False
        self._lock = threading.Lock()

    def start(self) -> None:
        listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        listener.bind(("127.0.0.1", self.port))
        listener.listen(64)
        listener.settimeout(0.2)
        self._listener = listener
        self._running = True
        thread = threading.Thread(target=self._accept_loop, args=(listener,), daemon=True)
        thread.start()
        self._threads.append(thread)

    def _accept_loop(self, listener: socket.socket) -> None:
        while self._running:
            try:
                client_sock, _ = listener.accept()
            except TimeoutError:
                continue
            except OSError:
                break
            try:
                upstream = socket.create_connection(
                    (self.target_host, self.target_port), timeout=2.0
                )
            except OSError:
                client_sock.close()
                continue
            with self._lock:
                self._connections.extend([client_sock, upstream])
            pump = threading.Thread(target=self._pump, args=(client_sock, upstream), daemon=True)
            back = threading.Thread(target=self._pump, args=(upstream, client_sock), daemon=True)
            pump.start()
            back.start()

    @staticmethod
    def _pump(source: socket.socket, target: socket.socket) -> None:
        try:
            while True:
                data = source.recv(65536)
                if not data:
                    break
                target.sendall(data)
        except OSError:
            pass
        finally:
            for sock in (source, target):
                with suppress(OSError):
                    sock.shutdown(socket.SHUT_RDWR)
                with suppress(OSError):
                    sock.close()

    def stop(self) -> None:
        self._running = False
        if self._listener is not None:
            with suppress(OSError):
                self._listener.close()
            self._listener = None
        with self._lock:
            for sock in self._connections:
                with suppress(OSError):
                    sock.shutdown(socket.SHUT_RDWR)
                with suppress(OSError):
                    sock.close()
            self._connections.clear()

    def __enter__(self) -> "LocalTcpProxy":
        self.start()
        return self

    def __exit__(self, *_: object) -> None:
        self.stop()


@dataclass
class PullMeasurement:
    passed: bool
    failure_reasons: list[str]
    detection_offset_ms: float | None
    max_detection_ms: float
    max_probe_ms: float
    min_coverage_offset_ms: float
    pull: dict[str, Any]
    samples: list[dict[str, Any]]
    timeline: dict[str, Any] = field(default_factory=dict)

    def summary(self) -> dict[str, Any]:
        return {
            "passed": self.passed,
            "failure_reasons": self.failure_reasons,
            "detection_offset_ms": self.detection_offset_ms,
            "max_detection_ms": self.max_detection_ms,
            "max_probe_ms": self.max_probe_ms,
            "min_coverage_offset_ms": self.min_coverage_offset_ms,
            "pull": self.pull,
            "timeline": self.timeline,
            "samples": self.samples,
        }


def _safe_json(response: httpx.Response) -> Any:
    try:
        return response.json()
    except ValueError:
        return None


def measure_pull_responsiveness(
    base_url: str,
    source_id: str,
    expected_delay_ms: int = 2000,
    probe_timeout: float = 1.0,
    pull_timeout: float = 10.0,
    poll_interval: float = 0.02,
    max_detection_ms: float = 500.0,
    max_probe_ms: float = 500.0,
    min_coverage_offset_ms: float | None = None,
    wait_timeout: float = 8.0,
) -> PullMeasurement:
    if min_coverage_offset_ms is None:
        min_coverage_offset_ms = expected_delay_ms * 0.75
    failure_reasons: list[str] = []
    samples: list[dict[str, Any]] = []
    pull_holder: dict[str, Any] = {}
    meta_client = httpx.Client(base_url=base_url, timeout=probe_timeout)
    try:
        initial = meta_client.get("/api/v1/meta")
        initial.raise_for_status()
        started0 = int(initial.json()["runtime"]["pull_started_count"])
    except Exception as exc:
        meta_client.close()
        return PullMeasurement(
            passed=False,
            failure_reasons=[f"initial_meta_failed:{type(exc).__name__}"],
            detection_offset_ms=None,
            max_detection_ms=max_detection_ms,
            max_probe_ms=max_probe_ms,
            min_coverage_offset_ms=min_coverage_offset_ms,
            pull={},
            samples=[],
        )

    t0 = time.perf_counter()

    def pull_worker() -> None:
        try:
            with httpx.Client(base_url=base_url, timeout=pull_timeout) as pull_client:
                start = time.perf_counter()
                response = pull_client.post(f"/api/v1/demo/sources/{source_id}/pull")
                end = time.perf_counter()
                pull_holder.update(
                    {
                        "status": response.status_code,
                        "start_offset_ms": round((start - t0) * 1000, 3),
                        "completed_offset_ms": round((end - t0) * 1000, 3),
                        "elapsed_ms": round((end - start) * 1000, 3),
                        "body": _safe_json(response),
                        "error": None,
                    }
                )
        except Exception as exc:
            end = time.perf_counter()
            pull_holder.update(
                {
                    "status": None,
                    "start_offset_ms": None,
                    "completed_offset_ms": round((end - t0) * 1000, 3),
                    "elapsed_ms": None,
                    "body": None,
                    "error": type(exc).__name__,
                }
            )

    pull_thread = threading.Thread(target=pull_worker, daemon=True)
    pull_thread.start()
    detection_offset_ms: float | None = None
    probe_paths = (
        ("live", "/api/v1/health/live"),
        ("ready", "/api/v1/health/ready"),
        ("corpus", "/api/v1/demo/corpus?limit=1"),
    )
    probe_index = 0
    deadline = t0 + wait_timeout

    def request_sample(kind: str, path: str, active_window: bool) -> dict[str, Any]:
        nonlocal detection_offset_ms
        start = time.perf_counter()
        sample: dict[str, Any] = {
            "kind": kind,
            "path": path,
            "active_window": active_window,
            "start_offset_ms": round((start - t0) * 1000, 3),
        }
        try:
            response = meta_client.get(path)
            end = time.perf_counter()
            sample.update(
                {
                    "end_offset_ms": round((end - t0) * 1000, 3),
                    "duration_ms": round((end - start) * 1000, 3),
                    "status": response.status_code,
                    "error": None,
                }
            )
            payload = _safe_json(response)
            if kind == "meta" and isinstance(payload, dict):
                runtime = payload.get("runtime")
                if isinstance(runtime, dict):
                    started = runtime.get("pull_started_count")
                    active = runtime.get("active_demo_pulls")
                    sample["pull_started_count"] = started
                    sample["active_demo_pulls"] = active
                    if (
                        isinstance(started, int)
                        and started > started0
                        and active == 1
                        and detection_offset_ms is None
                    ):
                        detection_offset_ms = float(sample["end_offset_ms"])
        except Exception as exc:
            end = time.perf_counter()
            sample.update(
                {
                    "end_offset_ms": round((end - t0) * 1000, 3),
                    "duration_ms": round((end - start) * 1000, 3),
                    "status": None,
                    "error": type(exc).__name__,
                }
            )
        return sample

    try:
        while True:
            if not pull_thread.is_alive() and pull_holder:
                break
            if time.perf_counter() > deadline:
                failure_reasons.append("measurement_timeout")
                break
            meta_sample = request_sample("meta", "/api/v1/meta", False)
            active = meta_sample.get("active_demo_pulls") == 1
            if active:
                meta_sample["active_window"] = True
            samples.append(meta_sample)
            if active:
                kind, path = probe_paths[probe_index % len(probe_paths)]
                probe_index += 1
                samples.append(request_sample(kind, path, True))
            time.sleep(poll_interval)
    finally:
        pull_thread.join(timeout=2.0)
        meta_client.close()

    if pull_thread.is_alive():
        failure_reasons.append("pull_did_not_finish")
    if not pull_holder:
        failure_reasons.append("pull_result_missing")
    else:
        if pull_holder.get("status") != 200:
            failure_reasons.append(f"pull_status_invalid:{pull_holder.get('status')}")
        elapsed = pull_holder.get("elapsed_ms")
        if not isinstance(elapsed, (int, float)) or elapsed < expected_delay_ms:
            failure_reasons.append(f"pull_too_fast:{elapsed}")

    if detection_offset_ms is None:
        failure_reasons.append("detection_missing")
    elif detection_offset_ms >= max_detection_ms:
        failure_reasons.append(f"detection_latency:{detection_offset_ms}")

    for sample in samples:
        if sample.get("status") != 200:
            failure_reasons.append(f"request_failed:{sample['kind']}:{sample.get('status')}")
        elif sample["duration_ms"] >= max_probe_ms:
            failure_reasons.append(f"probe_slow:{sample['kind']}:{sample['duration_ms']}")

    pull_completed = pull_holder.get("completed_offset_ms")
    active_samples: list[dict[str, Any]] = []
    if isinstance(pull_completed, (int, float)):
        active_samples = [
            sample
            for sample in samples
            if sample.get("active_window") is True and sample["end_offset_ms"] < pull_completed
        ]
        kinds_seen = {sample["kind"] for sample in active_samples if sample["status"] == 200}
        for required_kind in ("live", "ready", "corpus"):
            if required_kind not in kinds_seen:
                failure_reasons.append(f"missing_active_probe:{required_kind}")
        if not active_samples:
            failure_reasons.append("no_active_window_samples")
        else:
            ordered_by_start = sorted(active_samples, key=lambda item: item["start_offset_ms"])
            if ordered_by_start[0]["start_offset_ms"] >= max_detection_ms:
                failure_reasons.append(
                    f"first_active_sample_late:{ordered_by_start[0]['start_offset_ms']}"
                )
            last_end = max(float(sample["end_offset_ms"]) for sample in ordered_by_start)
            if last_end < min_coverage_offset_ms:
                failure_reasons.append(f"coverage_too_short:{last_end}")
            ordered_by_end = sorted(active_samples, key=lambda item: item["end_offset_ms"])
            max_gap = 0.0
            previous_end = float(ordered_by_end[0]["end_offset_ms"])
            for sample in ordered_by_end[1:]:
                current_end = float(sample["end_offset_ms"])
                gap = current_end - previous_end
                max_gap = max(max_gap, gap)
                previous_end = max(previous_end, current_end)
            tail_gap = float(pull_completed) - previous_end
            max_gap = max(max_gap, tail_gap)
            if max_gap >= max_probe_ms:
                failure_reasons.append(f"responsiveness_gap:{max_gap}")
    else:
        failure_reasons.append("pull_completion_unknown")

    active_meta = [
        sample
        for sample in samples
        if sample["kind"] == "meta" and sample.get("active_demo_pulls") == 1
    ]
    active_probe_durations = [
        float(sample["duration_ms"]) for sample in active_samples if sample["kind"] != "meta"
    ]
    timeline = {
        "pull_start_offset_ms": 0.0,
        "detection_offset_ms": detection_offset_ms,
        "pull_completed_offset_ms": pull_completed,
        "active_sample_count": len(active_samples),
        "active_meta_sample_count": len(active_meta),
        "max_active_probe_duration_ms": max(active_probe_durations)
        if active_probe_durations
        else None,
        "min_active_sample_start_ms": min(
            (float(sample["start_offset_ms"]) for sample in active_samples), default=None
        ),
        "max_active_sample_end_ms": max(
            (float(sample["end_offset_ms"]) for sample in active_samples), default=None
        ),
    }
    return PullMeasurement(
        passed=not failure_reasons,
        failure_reasons=failure_reasons,
        detection_offset_ms=detection_offset_ms,
        max_detection_ms=max_detection_ms,
        max_probe_ms=max_probe_ms,
        min_coverage_offset_ms=min_coverage_offset_ms,
        pull=dict(pull_holder),
        samples=samples,
        timeline=timeline,
    )


def json_dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True)
