import importlib.util
import json
from pathlib import Path
from typing import Any
from urllib.parse import quote

import pytest
from sqlalchemy.engine import make_url

from tests.support import PROJECT_ROOT


def _load_acceptance_module() -> Any:
    path: Path = PROJECT_ROOT / "scripts" / "acceptance_local.py"
    spec = importlib.util.spec_from_file_location("acceptance_local_module", path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_offline_langfuse_env_overrides_enabled_dotenv(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from scout.config import Settings

    module = _load_acceptance_module()
    for key in (
        "SCOUT_LANGFUSE_ENABLED",
        "SCOUT_LANGFUSE_BASE_URL",
        "SCOUT_LANGFUSE_PROJECT_ID",
        "SCOUT_LANGFUSE_SECRET_KEY",
    ):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("SCOUT_LANGFUSE_ENABLED", "true")
    monkeypatch.setenv("SCOUT_LANGFUSE_SECRET_KEY", "sk-lf-enabled-in-shell")
    dotenv = tmp_path / "dotenv-langfuse"
    dotenv.write_text(
        "SCOUT_LANGFUSE_ENABLED=true\n"
        "SCOUT_LANGFUSE_BASE_URL=http://127.0.0.1:1\n"
        "SCOUT_LANGFUSE_PROJECT_ID=project-sentinel\n"
        "SCOUT_LANGFUSE_SECRET_KEY=sk-lf-enabled-in-dotenv\n",
        encoding="utf-8",
    )
    raw = Settings(_env_file=dotenv, database_url="postgresql+asyncpg://scout:scout@127.0.0.1:1/x")
    assert raw.langfuse_enabled is True
    assert raw.langfuse_configured is True
    clean = module._clean_base_env()
    assert clean["SCOUT_LANGFUSE_ENABLED"] == "false"
    assert clean["SCOUT_LANGFUSE_BASE_URL"] == ""
    assert clean["SCOUT_LANGFUSE_PROJECT_ID"] == ""
    assert clean["SCOUT_LANGFUSE_SECRET_KEY"] == ""
    assert clean["SCOUT_LANGFUSE_TIMEOUT_SECONDS"] == "5.0"
    dotenv.write_text(
        dotenv.read_text(encoding="utf-8") + "SCOUT_LANGFUSE_TIMEOUT_SECONDS=not-a-number\n",
        encoding="utf-8",
    )
    for key in (
        "SCOUT_LANGFUSE_ENABLED",
        "SCOUT_LANGFUSE_BASE_URL",
        "SCOUT_LANGFUSE_PROJECT_ID",
        "SCOUT_LANGFUSE_SECRET_KEY",
        "SCOUT_LANGFUSE_TIMEOUT_SECONDS",
    ):
        monkeypatch.setenv(key, clean[key])
    settings = Settings(
        _env_file=dotenv, database_url="postgresql+asyncpg://scout:scout@127.0.0.1:1/x"
    )
    assert settings.langfuse_enabled is False
    assert settings.langfuse_base_url is None
    assert settings.langfuse_project_id is None
    assert settings.langfuse_secret_text() is None
    assert settings.langfuse_timeout_seconds == 5.0
    assert settings.langfuse_configured is False

    container_path = PROJECT_ROOT / "scripts" / "acceptance_container.py"
    container_spec = importlib.util.spec_from_file_location(
        "acceptance_container_module", container_path
    )
    assert container_spec is not None and container_spec.loader is not None
    container_module = importlib.util.module_from_spec(container_spec)
    container_spec.loader.exec_module(container_module)
    assert container_module.OFFLINE_LANGFUSE_ENV == {
        "SCOUT_LANGFUSE_ENABLED": "false",
        "SCOUT_LANGFUSE_BASE_URL": "",
        "SCOUT_LANGFUSE_PROJECT_ID": "",
        "SCOUT_LANGFUSE_SECRET_KEY": "",
        "SCOUT_LANGFUSE_TIMEOUT_SECONDS": "5.0",
    }


def test_build_database_url_drops_override_params() -> None:
    module = _load_acceptance_module()
    template = (
        "postgresql+asyncpg://scout:SENTINEL%40SECRET%3A9f3c@127.0.0.1:55432/scout"
        "?dbname=scout&host=evil.example&port=1"
    )
    built = module._build_database_url(template, "scout_acceptance_deadbeef")
    parsed = make_url(built)
    assert parsed.database == "scout_acceptance_deadbeef"
    assert parsed.query == {}
    assert parsed.host == "127.0.0.1"
    assert parsed.port == 55432
    assert parsed.username == "scout"
    assert parsed.password == "SENTINEL@SECRET:9f3c"
    assert parsed.drivername == "postgresql+asyncpg"
    assert "dbname" not in built
    assert "evil.example" not in built


def test_sanitize_config_text_removes_urls_and_special_passwords() -> None:
    module = _load_acceptance_module()
    sentinel = "SENTINEL@SECRET:9f3c/?#&"
    config = "\n".join(
        [
            "environment:",
            "  SCOUT_DATABASE_URL: "
            f"postgresql+asyncpg://scout:{quote(sentinel, safe='')}@db:5432/scout",
            "  SCOUT_TEST_DATABASE_URL: "
            f"postgresql+asyncpg://scout:{sentinel}@db:5432/scout_test?sslmode=disable",
            f"  POSTGRES_PASSWORD: {sentinel}",
            "  DB_PASSWORD: p@ss:word",
            '  image: "pgvector/pgvector:1.0.0-pg17@sha256:abc"',
            "  port: '127.0.0.1:55432'",
        ]
    )
    sanitized = module._sanitize_config_text(config)
    assert sentinel not in sanitized
    assert "SENTINEL" not in sanitized
    assert "p@ss" not in sanitized
    assert "postgresql" not in sanitized
    assert '"pgvector/pgvector:1.0.0-pg17@sha256:abc"' in sanitized
    assert "SCOUT_DATABASE_URL: ***" in sanitized
    assert "POSTGRES_PASSWORD: ***" in sanitized
    assert "DB_PASSWORD: ***" in sanitized


def test_sanitize_config_text_masks_values_with_spaces_and_quotes() -> None:
    module = _load_acceptance_module()
    config = "\n".join(
        [
            "environment:",
            '  SCOUT_DATABASE_URL: "postgresql+asyncpg://scout:p a\'ss@db:5432/scout"',
            "  SCOUT_TEST_DATABASE_URL: 'postgresql+asyncpg://scout:p \"a@ss@db:5432/scout_test'",
            '  POSTGRES_PASSWORD: "p a\'ss @:"',
            "  DB_PASSWORD: 'p a\"ss'",
            "  OTHER_URL: postgresql://user:p a@ss@host/db",
            '  image: "pgvector/pgvector:1.0.0-pg17@sha256:abc"',
            '  published: "55432"',
        ]
    )
    sanitized = module._sanitize_config_text(config)
    assert "p a" not in sanitized
    assert "a@ss" not in sanitized
    assert "a'ss" not in sanitized
    assert 'a"ss' not in sanitized
    assert "postgresql" not in sanitized
    assert "SCOUT_DATABASE_URL: ***" in sanitized
    assert "SCOUT_TEST_DATABASE_URL: ***" in sanitized
    assert "POSTGRES_PASSWORD: ***" in sanitized
    assert "DB_PASSWORD: ***" in sanitized
    assert "OTHER_URL: ***" in sanitized
    assert '"pgvector/pgvector:1.0.0-pg17@sha256:abc"' in sanitized
    assert 'published: "55432"' in sanitized


def test_secret_candidates_include_decoded_and_encoded_url_password(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    module = _load_acceptance_module()
    sentinel = "SENTINEL@SECRET:9f3c"
    monkeypatch.delenv("POSTGRES_PASSWORD", raising=False)
    monkeypatch.setenv("SCOUT_ACCEPTANCE_SENTINEL", sentinel)
    template = f"postgresql+asyncpg://scout:{quote(sentinel, safe='')}@127.0.0.1:55432/scout"
    test_url = "postgresql+asyncpg://scout:scout@127.0.0.1:55432/scout_test"
    candidates = module._secret_candidates(template, test_url)
    assert sentinel in candidates
    assert quote(sentinel, safe="") in candidates
    assert "scout" not in candidates


def test_drop_acceptance_database_rejects_arbitrary_name() -> None:
    module = _load_acceptance_module()
    admin_url = "postgresql+psycopg://scout:scout@127.0.0.1:55432/postgres"
    with pytest.raises(RuntimeError, match="non-acceptance"):
        module._drop_acceptance_database(admin_url, "scout")


def test_create_acceptance_database_rejects_non_loopback_host() -> None:
    module = _load_acceptance_module()
    with pytest.raises(RuntimeError, match="loopback"):
        module._create_acceptance_database("postgresql+asyncpg://scout:scout@db.example:5432/scout")


class _FakeResult:
    def __init__(self, value: Any) -> None:
        self._value = value

    def scalar_one(self) -> Any:
        return self._value


class _FakeConnection:
    def __init__(self, engine: "_FakeEngine") -> None:
        self.engine = engine

    def __enter__(self) -> "_FakeConnection":
        return self

    def __exit__(self, *_: object) -> bool:
        return False

    def execute(self, statement: Any, params: dict[str, Any] | None = None) -> _FakeResult:
        sql = str(statement)
        self.engine.statements.append(sql)
        if "current_database" in sql:
            return _FakeResult(self.engine.current_db)
        if "inet_server_addr" in sql:
            return _FakeResult("127.0.0.1")
        if "SELECT version()" in sql:
            return _FakeResult("PostgreSQL fake")
        return _FakeResult(None)


class _FakeEngine:
    def __init__(self, url: str) -> None:
        self.url = url
        self.database = make_url(url).database
        self.current_db = self.database or ""
        self.statements: list[str] = []
        self.disposed = False
        self.fail_dispose = False

    def connect(self) -> _FakeConnection:
        if self.database and self.database.startswith("scout_acceptance_"):
            raise TimeoutError("simulated connection failure to temporary database")
        return _FakeConnection(self)

    def dispose(self) -> None:
        self.disposed = True
        if self.fail_dispose:
            raise RuntimeError("dispose failed")


def test_create_acceptance_database_drops_temp_database_on_verification_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    module = _load_acceptance_module()
    engines: list[_FakeEngine] = []

    def fake_create_engine(url: str, **_: Any) -> _FakeEngine:
        engine = _FakeEngine(url)
        engines.append(engine)
        return engine

    monkeypatch.setattr(module, "create_engine", fake_create_engine)
    template = "postgresql+asyncpg://scout:scout@127.0.0.1:55432/scout"
    with pytest.raises(TimeoutError, match="simulated connection failure"):
        module._create_acceptance_database(template)
    all_statements = [statement for engine in engines for statement in engine.statements]
    assert any(statement.startswith("CREATE DATABASE") for statement in all_statements)
    assert any(statement.startswith("DROP DATABASE") for statement in all_statements)
    assert any("pg_terminate_backend" in statement for statement in all_statements)
    assert all(engine.disposed for engine in engines)


def test_create_acceptance_database_drops_temp_database_when_admin_dispose_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    module = _load_acceptance_module()
    engines: list[_FakeEngine] = []
    admin_calls = 0

    def fake_create_engine(url: str, **_: Any) -> _FakeEngine:
        nonlocal admin_calls
        engine = _FakeEngine(url)
        if engine.database == "postgres":
            admin_calls += 1
            if admin_calls == 1:
                engine.fail_dispose = True
        engines.append(engine)
        return engine

    monkeypatch.setattr(module, "create_engine", fake_create_engine)
    template = "postgresql+asyncpg://scout:scout@127.0.0.1:55432/scout"
    with pytest.raises(RuntimeError, match="dispose failed"):
        module._create_acceptance_database(template)
    all_statements = [statement for engine in engines for statement in engine.statements]
    assert any(statement.startswith("CREATE DATABASE") for statement in all_statements)
    assert any(statement.startswith("DROP DATABASE") for statement in all_statements)
    assert any("pg_terminate_backend" in statement for statement in all_statements)
    assert all(engine.disposed for engine in engines)


def test_compose_evaluation_uses_raw_config_before_masking() -> None:
    module = _load_acceptance_module()
    base, dev = _good_compose_exposure()
    base["services"]["api"]["environment"] = {
        "SCOUT_DATABASE_URL": "postgresql+asyncpg://scout:raw-secret@db:55432/scout"
    }
    sanitized_base = module._mask_json_value(base)
    assert "55432" not in json.dumps(sanitized_base)
    ok, detail = module._evaluate_compose_configs(base, dev)
    assert ok is False
    assert "raw-secret" not in json.dumps(detail)
    assert detail["dev_has_exactly_one_allowed_loopback_binding"] is True

    good_base, good_dev = _good_compose_exposure()
    ok_good, detail_good = module._evaluate_compose_configs(good_base, good_dev)
    assert ok_good is True
    assert detail_good["dev_has_exactly_one_allowed_loopback_binding"] is True
    assert detail_good["base_db_ports"] is None
    assert detail_good["dev_db_ports"][0]["host_ip"] == "127.0.0.1"


def test_compose_evaluation_diagnostic_rejects_wrong_single_binding() -> None:
    module = _load_acceptance_module()
    base, dev = _good_compose_exposure()
    dev["services"]["db"]["ports"][0]["host_ip"] = "0.0.0.0"
    ok, detail = module._evaluate_compose_configs(base, dev)
    assert ok is False
    assert detail["dev_has_exactly_one_allowed_loopback_binding"] is False


def _good_compose_exposure() -> tuple[dict[str, Any], dict[str, Any]]:
    base = {"services": {"db": {"image": "pgvector/pgvector:1.0.0-pg17"}, "api": {}}}
    dev = {
        "services": {
            "db": {
                "image": "pgvector/pgvector:1.0.0-pg17",
                "ports": [
                    {
                        "host_ip": "127.0.0.1",
                        "target": 5432,
                        "published": "55432",
                        "protocol": "tcp",
                        "mode": "ingress",
                    }
                ],
            },
            "api": {},
        }
    }
    return base, dev


def test_compose_db_exposure_accepts_single_expected_loopback_binding() -> None:
    module = _load_acceptance_module()
    base, dev = _good_compose_exposure()
    assert module._compose_db_exposure_ok(base, dev) is True


def test_compose_db_exposure_rejects_extra_publication_binding() -> None:
    module = _load_acceptance_module()
    base, dev = _good_compose_exposure()
    dev["services"]["db"]["ports"].append(
        {
            "host_ip": "0.0.0.0",
            "target": 5432,
            "published": "55433",
            "protocol": "tcp",
            "mode": "ingress",
        }
    )
    assert module._compose_db_exposure_ok(base, dev) is False


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("host_ip", "0.0.0.0"),
        ("published", "55433"),
        ("target", 5433),
        ("protocol", "udp"),
        ("mode", "host"),
    ],
)
def test_compose_db_exposure_rejects_wrong_single_binding(field: str, value: Any) -> None:
    module = _load_acceptance_module()
    base, dev = _good_compose_exposure()
    dev["services"]["db"]["ports"][0][field] = value
    assert module._compose_db_exposure_ok(base, dev) is False


def test_compose_db_exposure_rejects_missing_or_duplicate_or_base_ports() -> None:
    module = _load_acceptance_module()
    base, dev = _good_compose_exposure()
    dev["services"]["db"]["ports"] = None
    assert module._compose_db_exposure_ok(base, dev) is False

    base, dev = _good_compose_exposure()
    expected_port = dict(dev["services"]["db"]["ports"][0])
    dev["services"]["db"]["ports"].append(dict(expected_port))
    assert module._compose_db_exposure_ok(base, dev) is False

    base, dev = _good_compose_exposure()
    base["services"]["db"]["ports"] = [dict(expected_port)]
    assert module._compose_db_exposure_ok(base, dev) is False

    base, dev = _good_compose_exposure()
    base["services"]["db"]["environment"] = {"URL": "postgresql://db:55432/scout"}
    assert module._compose_db_exposure_ok(base, dev) is False


def test_cleanup_after_acceptance_drops_database_when_stop_raises(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    module = _load_acceptance_module()
    attempted: list[Any] = []
    dropped: list[tuple[str | None, str | None]] = []

    def fake_stop(process: Any, handle: Any) -> None:
        attempted.append(process)
        raise OSError("stop failed")

    def fake_drop(admin_url: str | None, database_name: str | None) -> None:
        dropped.append((admin_url, database_name))

    monkeypatch.setattr(module, "_stop_process", fake_stop)
    monkeypatch.setattr(module, "_drop_acceptance_database", fake_drop)
    errors = module._cleanup_after_acceptance(
        [("live", "p1", None), ("delay", "p2", None), ("demo", "p3", None)],
        "postgresql+psycopg://admin@127.0.0.1:55432/postgres",
        "scout_acceptance_deadbeef",
    )
    assert attempted == ["p1", "p2", "p3"]
    assert dropped == [
        ("postgresql+psycopg://admin@127.0.0.1:55432/postgres", "scout_acceptance_deadbeef")
    ]
    assert errors == ["live:OSError", "delay:OSError", "demo:OSError"]


def test_cleanup_after_acceptance_stops_remaining_processes_after_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    module = _load_acceptance_module()
    attempted: list[Any] = []
    dropped: list[tuple[str | None, str | None]] = []

    def fake_stop(process: Any, handle: Any) -> None:
        attempted.append(process)
        if process == "p1":
            raise OSError("stop failed")

    def fake_drop(admin_url: str | None, database_name: str | None) -> None:
        dropped.append((admin_url, database_name))

    monkeypatch.setattr(module, "_stop_process", fake_stop)
    monkeypatch.setattr(module, "_drop_acceptance_database", fake_drop)
    errors = module._cleanup_after_acceptance(
        [("live", "p1", None), ("delay", "p2", None), ("demo", "p3", None)],
        "postgresql+psycopg://admin@127.0.0.1:55432/postgres",
        "scout_acceptance_deadbeef",
    )
    assert attempted == ["p1", "p2", "p3"]
    assert dropped == [
        ("postgresql+psycopg://admin@127.0.0.1:55432/postgres", "scout_acceptance_deadbeef")
    ]
    assert errors == ["live:OSError"]


def test_sanitize_config_json_masks_long_passwords_before_serialization() -> None:
    module = _load_acceptance_module()
    long_password = "LONG_SECRET_FRAGMENT_" + ("x" * 55) + "_END_FRAGMENT"
    payload = {
        "services": {
            "db": {
                "environment": {
                    "POSTGRES_PASSWORD": long_password,
                    "POSTGRES_USER": "scout",
                },
                "image": "pgvector/pgvector:1.0.0-pg17",
            },
            "api": {
                "environment": {
                    "SCOUT_DATABASE_URL": (
                        f"postgresql+asyncpg://scout:{long_password}@db:5432/scout"
                    ),
                    "SCOUT_MODE": "demo",
                    "ENV_LIST": [f"POSTGRES_PASSWORD={long_password}", "SCOUT_MODE=demo"],
                },
                "ports": [
                    {
                        "host_ip": "127.0.0.1",
                        "target": 8000,
                        "published": "8087",
                    }
                ],
            },
        }
    }
    sanitized = module._sanitize_config_json(json.dumps(payload))
    rendered = json.dumps(sanitized, ensure_ascii=False, indent=2, sort_keys=True)
    assert long_password not in rendered
    assert "LONG_SECRET_FRAGMENT" not in rendered
    assert "x" * 20 not in rendered
    assert "END_FRAGMENT" not in rendered
    assert sanitized["services"]["db"]["environment"]["POSTGRES_PASSWORD"] == "***"
    assert sanitized["services"]["db"]["environment"]["POSTGRES_USER"] == "scout"
    assert sanitized["services"]["db"]["image"] == "pgvector/pgvector:1.0.0-pg17"
    assert sanitized["services"]["api"]["environment"]["SCOUT_DATABASE_URL"] == "***"
    assert sanitized["services"]["api"]["environment"]["SCOUT_MODE"] == "demo"
    assert sanitized["services"]["api"]["environment"]["ENV_LIST"] == [
        "POSTGRES_PASSWORD=***",
        "SCOUT_MODE=demo",
    ]
    assert sanitized["services"]["api"]["ports"] == payload["services"]["api"]["ports"]
