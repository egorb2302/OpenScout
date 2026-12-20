import importlib.util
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
