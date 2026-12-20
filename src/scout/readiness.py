import asyncio
from dataclasses import dataclass
from pathlib import Path

from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

READINESS_TIMEOUT_SECONDS = 2.0
DEFAULT_ALEMBIC_SCRIPT_LOCATION = Path(__file__).resolve().parents[2] / "alembic"


@dataclass(frozen=True, slots=True)
class ReadinessResult:
    ready: bool
    checks: dict[str, str]


def _load_script_directory(script_location: Path) -> ScriptDirectory:
    config = Config()
    config.set_main_option("script_location", str(script_location))
    return ScriptDirectory.from_config(config)


def _classify_migration_version(script_location: Path, version: str) -> str:
    try:
        script = _load_script_directory(script_location)
        heads = script.get_heads()
        if len(heads) != 1:
            return "unknown"
        head = heads[0]
        if version == head:
            return "ok"
        known = {item.revision for item in script.iterate_revisions(head, "base")}
        if version in known:
            return "behind"
        return "unknown"
    except Exception:
        return "unknown"


async def _probe(engine: AsyncEngine, script_location: Path) -> ReadinessResult:
    database = "down"
    migrations = "unknown"
    try:
        async with engine.connect() as connection:
            await connection.execute(text("SELECT 1"))
            database = "ok"
            try:
                result = await connection.execute(text("SELECT version_num FROM alembic_version"))
                versions = [str(value) for value in result.scalars().all()]
            except Exception as exc:
                sqlstate = getattr(getattr(exc, "orig", None), "sqlstate", None)
                if sqlstate == "42P01":
                    migrations = "missing"
                    return ReadinessResult(
                        ready=False,
                        checks={"database": "ok", "migrations": "missing"},
                    )
                return ReadinessResult(
                    ready=False,
                    checks={"database": "down", "migrations": "unknown"},
                )
            if len(versions) != 1 or not versions[0]:
                migrations = "missing"
            else:
                migrations = _classify_migration_version(script_location, versions[0])
    except Exception:
        return ReadinessResult(
            ready=False,
            checks={"database": "down", "migrations": "unknown"},
        )
    return ReadinessResult(
        ready=database == "ok" and migrations == "ok",
        checks={"database": database, "migrations": migrations},
    )


async def check_readiness(
    engine: AsyncEngine,
    script_location: Path,
    timeout_seconds: float = READINESS_TIMEOUT_SECONDS,
) -> ReadinessResult:
    try:
        return await asyncio.wait_for(_probe(engine, script_location), timeout_seconds)
    except TimeoutError:
        return ReadinessResult(
            ready=False,
            checks={"database": "down", "migrations": "unknown"},
        )
