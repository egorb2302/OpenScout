import argparse
import contextlib
import hashlib
import json
import os
import secrets
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path
from typing import Any

import psycopg
from sqlalchemy.engine import URL, make_url

from scout.config import Settings
from scout.storage import ORIGINAL_KEY_PATTERN, Storage, StorageError

BACKUP_SCHEMA = "scout-backup-v1"
DATABASE_FILE = "database.dump"
STORAGE_FILE = "storage.zip"
MANIFEST_FILE = "manifest.json"
COUNTED_TABLES = (
    "workspaces",
    "sources",
    "source_versions",
    "question_runs",
    "career_reports",
)


class BackupError(RuntimeError):
    pass


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while True:
            chunk = handle.read(1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def _sha256_bytes(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def _database_url(raw_url: str) -> str:
    try:
        parsed = make_url(raw_url)
    except Exception as exc:
        raise BackupError("Invalid database URL") from exc
    if parsed.drivername.startswith("postgresql"):
        parsed = parsed.set(drivername="postgresql")
    return parsed.render_as_string(hide_password=False)


def _libpq_url(raw_url: str) -> tuple[str, dict[str, str]]:
    try:
        parsed = make_url(raw_url)
    except Exception as exc:
        raise BackupError("Invalid database URL") from exc
    if not parsed.drivername.startswith("postgresql"):
        raise BackupError("Only PostgreSQL database URLs are supported")
    query = dict(parsed.query or {})
    for key in query:
        lowered = str(key).lower()
        if lowered == "password":
            continue
        if (
            lowered in {"sslpassword", "oauth_client_secret"}
            or "secret" in lowered
            or "password" in lowered
        ):
            raise BackupError("Database URL must not contain secret query parameters")
    query_password = query.pop("password", None)
    if isinstance(query_password, (list, tuple)):
        if len(query_password) != 1:
            raise BackupError("Conflicting database password parameters")
        query_password = query_password[0]
    if (
        parsed.password is not None
        and query_password is not None
        and str(parsed.password) != str(query_password)
    ):
        raise BackupError("Conflicting database password parameters")
    password = parsed.password if parsed.password is not None else query_password
    env: dict[str, str] = {}
    if password is not None:
        env["PGPASSWORD"] = str(password)
    clean = URL.create(
        drivername="postgresql",
        username=parsed.username,
        password=None,
        host=parsed.host,
        port=parsed.port,
        database=parsed.database,
        query=query,
    )
    return clean.render_as_string(hide_password=False), env


def _find_pg_tool(name: str, explicit: str | None = None) -> str:
    env_name = "SCOUT_" + name.upper().replace("-", "_")
    candidates: list[str] = []
    for value in (explicit, os.environ.get(env_name), shutil.which(name)):
        if value:
            candidates.append(value)
    if os.name == "nt":
        roots = {
            os.environ.get("PROGRAMFILES"),
            os.environ.get("PROGRAMFILES(X86)"),
            "C:/Program Files",
            "D:/Program Files",
        }
        for root in sorted(item for item in roots if item):
            for major in ("18", "17", "16", "15"):
                candidates.append(str(Path(root) / "PostgreSQL" / major / "bin" / f"{name}.exe"))
    for candidate in candidates:
        path = Path(candidate)
        if path.is_file():
            return str(path)
    raise BackupError(
        f"{name} executable not found; set {env_name} or install PostgreSQL client tools"
    )


def _run_pg_tool(command: list[str], env: dict[str, str], label: str) -> None:
    full_env = os.environ.copy()
    for secret_env in (
        "SCOUT_BACKUP_DATABASE_URL",
        "SCOUT_BACKUP_TARGET_DATABASE_URL",
        "SCOUT_DATABASE_URL",
    ):
        full_env.pop(secret_env, None)
    full_env.update(env)
    try:
        result = subprocess.run(
            command,
            env=full_env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=300,
            check=False,
        )
    except OSError as exc:
        raise BackupError(f"{label} could not start") from exc
    except subprocess.TimeoutExpired as exc:
        raise BackupError(f"{label} timed out") from exc
    if result.returncode != 0:
        raise BackupError(f"{label} failed with exit code {result.returncode}")


def _read_db_state(cursor: Any) -> dict[str, Any]:
    cursor.execute("SELECT version_num FROM alembic_version")
    versions = [str(row[0]) for row in cursor.fetchall()]
    if len(versions) != 1:
        raise BackupError("Database must have exactly one alembic version row")
    counts: dict[str, int] = {}
    for table in COUNTED_TABLES:
        cursor.execute(f"SELECT count(*) FROM {table}")
        row = cursor.fetchone()
        if row is None:
            raise BackupError("Cannot count PostgreSQL table")
        counts[table] = int(row[0])
    cursor.execute(
        "SELECT original_key, original_sha256, original_size FROM ingestion_jobs "
        "WHERE original_key IS NOT NULL"
    )
    expectations: dict[str, tuple[str, int] | None] = {}
    for key_value, sha_value, size_value in cursor.fetchall():
        key = str(key_value)
        if not ORIGINAL_KEY_PATTERN.fullmatch(key):
            raise BackupError("Database contains an invalid original storage key")
        if (
            sha_value is None
            or size_value is None
            or len(str(sha_value)) != 64
            or int(size_value) < 0
        ):
            raise BackupError("Database contains incomplete original metadata")
        expected = (str(sha_value), int(size_value))
        previous = expectations.get(key)
        if previous is not None and previous != expected:
            raise BackupError("Database contains conflicting original metadata")
        expectations[key] = expected
    cursor.execute(
        "SELECT DISTINCT original_key FROM source_versions WHERE original_key IS NOT NULL"
    )
    for (key_value,) in cursor.fetchall():
        key = str(key_value)
        if not ORIGINAL_KEY_PATTERN.fullmatch(key):
            raise BackupError("Database contains an invalid original storage key")
        expectations.setdefault(key, None)
    original_files = [
        {"key": key, "sha256": expected[0], "size": expected[1]}
        if expected is not None
        else {"key": key, "sha256": None, "size": None}
        for key, expected in sorted(expectations.items())
    ]
    return {
        "alembic_version": versions[0],
        "counts": counts,
        "original_files": original_files,
    }


def _db_state(database_url: str) -> dict[str, Any]:
    _libpq_url(database_url)
    try:
        with (
            psycopg.connect(_database_url(database_url), connect_timeout=15) as connection,
            connection.cursor() as cursor,
        ):
            return _read_db_state(cursor)
    except BackupError:
        raise
    except Exception as exc:
        raise BackupError("Cannot read PostgreSQL state") from exc


def _empty_database_check(database_url: str) -> None:
    try:
        with (
            psycopg.connect(_database_url(database_url), connect_timeout=15) as connection,
            connection.cursor() as cursor,
        ):
            cursor.execute(
                """
                SELECT
                    (SELECT count(*) FROM pg_namespace n
                     WHERE n.nspname NOT IN ('pg_catalog', 'information_schema', 'public')
                       AND n.nspname NOT LIKE 'pg_toast%'
                       AND n.nspname NOT LIKE 'pg_temp%') +
                    (SELECT count(*) FROM pg_class c
                     JOIN pg_namespace n ON n.oid = c.relnamespace
                     WHERE n.nspname NOT IN ('pg_catalog', 'information_schema')
                       AND n.nspname NOT LIKE 'pg_toast%'
                       AND n.nspname NOT LIKE 'pg_temp%') +
                    (SELECT count(*) FROM pg_proc p
                     JOIN pg_namespace n ON n.oid = p.pronamespace
                     WHERE n.nspname NOT IN ('pg_catalog', 'information_schema')
                       AND n.nspname NOT LIKE 'pg_toast%'
                       AND n.nspname NOT LIKE 'pg_temp%') +
                    (SELECT count(*) FROM pg_type t
                     JOIN pg_namespace n ON n.oid = t.typnamespace
                     WHERE n.nspname NOT IN ('pg_catalog', 'information_schema')
                       AND n.nspname NOT LIKE 'pg_toast%'
                       AND n.nspname NOT LIKE 'pg_temp%')
                """
            )
            row = cursor.fetchone()
            if row is None or int(row[0]) != 0:
                raise BackupError("Target database schema is not empty")
    except BackupError:
        raise
    except Exception as exc:
        raise BackupError("Cannot inspect target PostgreSQL database") from exc


def _create_private_file(path: Path) -> None:
    descriptor = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    os.close(descriptor)
    if os.name != "nt":
        path.chmod(0o600)


def _write_storage_archive(
    storage_dir: Path,
    archive_path: Path,
    original_files: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    storage = Storage(storage_dir)
    temp_path = archive_path.with_suffix(".zip.tmp")
    try:
        _create_private_file(temp_path)
        with zipfile.ZipFile(temp_path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            for item in sorted(original_files, key=lambda value: str(value["key"])):
                key = str(item["key"])
                if not ORIGINAL_KEY_PATTERN.fullmatch(key):
                    raise BackupError("Invalid original storage key")
                try:
                    path = storage.path_for(key)
                except StorageError as exc:
                    raise BackupError("Invalid original storage key") from exc
                if path.is_symlink():
                    raise BackupError("Storage backup refuses symlinks")
                try:
                    payload = path.read_bytes()
                except FileNotFoundError as exc:
                    raise BackupError("Referenced storage original is missing") from exc
                except OSError as exc:
                    raise BackupError("Cannot read storage original") from exc
                actual_sha = _sha256_bytes(payload)
                expected_sha = item.get("sha256")
                expected_size = item.get("size")
                if expected_sha is not None and (
                    actual_sha != expected_sha or len(payload) != expected_size
                ):
                    raise BackupError(
                        "Referenced storage original does not match database metadata"
                    )
                info = zipfile.ZipInfo(key)
                info.compress_type = zipfile.ZIP_DEFLATED
                archive.writestr(info, payload)
                entries.append({"path": key, "sha256": actual_sha, "size": len(payload)})
        if os.name != "nt":
            temp_path.chmod(0o600)
        os.replace(temp_path, archive_path)
    finally:
        if temp_path.exists():
            temp_path.unlink(missing_ok=True)
    return entries


def _read_manifest(input_dir: Path) -> dict[str, Any]:
    manifest_path = input_dir / MANIFEST_FILE
    if not manifest_path.is_file():
        raise BackupError("Backup manifest is missing")
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise BackupError("Backup manifest is invalid JSON") from exc
    if not isinstance(manifest, dict) or manifest.get("schema") != BACKUP_SCHEMA:
        raise BackupError("Unsupported backup manifest schema")
    return manifest


def verify_backup(input_dir: Path) -> dict[str, Any]:
    root = Path(input_dir)
    manifest = _read_manifest(root)
    try:
        created_at = str(manifest["created_at"])
        database = manifest["database"]
        storage = manifest["storage"]
        if not created_at:
            raise KeyError("created_at")
        if database["file"] != DATABASE_FILE or storage["file"] != STORAGE_FILE:
            raise BackupError("Backup manifest file names are invalid")
        if not isinstance(database["alembic_version"], str) or not database["alembic_version"]:
            raise BackupError("Backup manifest alembic version is invalid")
        counts = database["counts"]
        if not isinstance(counts, dict) or set(counts) != set(COUNTED_TABLES):
            raise BackupError("Backup manifest table counts are invalid")
        if any(type(value) is not int or value < 0 for value in counts.values()):
            raise BackupError("Backup manifest table counts are invalid")
        entries = storage["entries"]
        if not isinstance(entries, list):
            raise BackupError("Backup manifest storage entries are invalid")
    except BackupError:
        raise
    except (KeyError, TypeError) as exc:
        raise BackupError("Backup manifest is incomplete") from exc

    database_path = root / DATABASE_FILE
    archive_path = root / STORAGE_FILE
    if not database_path.is_file() or not archive_path.is_file():
        raise BackupError("Backup files are missing")
    if database_path.stat().st_size != database.get("size"):
        raise BackupError("Database dump size mismatch")
    if _sha256_file(database_path) != database.get("sha256"):
        raise BackupError("Database dump hash mismatch")
    if archive_path.stat().st_size != storage.get("size"):
        raise BackupError("Storage archive size mismatch")
    if _sha256_file(archive_path) != storage.get("sha256"):
        raise BackupError("Storage archive hash mismatch")

    expected_paths: set[str] = set()
    total_bytes = 0
    for entry in entries:
        if not isinstance(entry, dict):
            raise BackupError("Storage entry is invalid")
        try:
            relative = str(entry["path"])
            size = entry["size"]
            str(entry["sha256"])
        except KeyError as exc:
            raise BackupError("Storage entry is incomplete") from exc
        if not ORIGINAL_KEY_PATTERN.fullmatch(relative) or relative in expected_paths:
            raise BackupError("Storage entry path is invalid")
        if type(size) is not int or size < 0:
            raise BackupError("Storage entry size is invalid")
        expected_paths.add(relative)
        total_bytes += size
    if storage.get("object_count") != len(entries) or storage.get("total_bytes") != total_bytes:
        raise BackupError("Storage manifest totals are invalid")

    try:
        with zipfile.ZipFile(archive_path, "r") as archive:
            names = archive.namelist()
            if len(names) != len(set(names)) or set(names) != expected_paths:
                raise BackupError("Storage archive members do not match manifest")
            entry_map = {entry["path"]: entry for entry in entries}
            for info in archive.infolist():
                if info.is_dir() or info.filename not in entry_map:
                    raise BackupError("Storage archive member is invalid")
                payload = archive.read(info)
                entry = entry_map[info.filename]
                if len(payload) != entry["size"] or _sha256_bytes(payload) != entry["sha256"]:
                    raise BackupError("Storage archive member hash mismatch")
    except zipfile.BadZipFile as exc:
        raise BackupError("Storage archive is corrupted") from exc
    return manifest


def create_backup(
    output_dir: Path,
    *,
    database_url: str,
    storage_dir: Path,
    pg_dump: str | None = None,
) -> dict[str, Any]:
    output = Path(output_dir)
    output_existed = output.exists()
    if output_existed and (not output.is_dir() or any(output.iterdir())):
        raise BackupError("Backup output directory must be empty or absent")
    if not output_existed:
        output.mkdir(parents=True, exist_ok=True, mode=0o700)
        if os.name != "nt":
            output.chmod(0o700)
    staging = output / f".scout-backup-{secrets.token_hex(6)}"
    staging.mkdir(mode=0o700)
    if os.name != "nt":
        staging.chmod(0o700)
    dump_path = staging / DATABASE_FILE
    archive_path = staging / STORAGE_FILE
    manifest_path = staging / MANIFEST_FILE
    moved: list[Path] = []
    created = False
    try:
        _create_private_file(dump_path)
        _libpq_url(database_url)
        tool = _find_pg_tool("pg_dump", pg_dump)
        clean_url, env = _libpq_url(database_url)
        try:
            with (
                psycopg.connect(
                    _database_url(database_url), connect_timeout=15, autocommit=True
                ) as connection,
                connection.cursor() as cursor,
            ):
                cursor.execute("BEGIN TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
                try:
                    state = _read_db_state(cursor)
                    cursor.execute("SELECT pg_export_snapshot()")
                    snapshot_row = cursor.fetchone()
                    if snapshot_row is None or not snapshot_row[0]:
                        raise BackupError("Cannot export PostgreSQL snapshot")
                    snapshot = str(snapshot_row[0])
                    _run_pg_tool(
                        [
                            tool,
                            "--format=custom",
                            "--no-owner",
                            "--no-privileges",
                            "--lock-wait-timeout=30000",
                            f"--snapshot={snapshot}",
                            "--file",
                            str(dump_path),
                            clean_url,
                        ],
                        env,
                        "pg_dump",
                    )
                    if os.name != "nt":
                        dump_path.chmod(0o600)
                    entries = _write_storage_archive(
                        Path(storage_dir), archive_path, state["original_files"]
                    )
                    cursor.execute("COMMIT")
                except BaseException:
                    with contextlib.suppress(Exception):
                        cursor.execute("ROLLBACK")
                    raise
        except BackupError:
            raise
        except Exception as exc:
            raise BackupError("Cannot read PostgreSQL state") from exc
        database_info = {
            "file": DATABASE_FILE,
            "size": dump_path.stat().st_size,
            "sha256": _sha256_file(dump_path),
            "alembic_version": state["alembic_version"],
            "counts": state["counts"],
        }
        storage_info = {
            "file": STORAGE_FILE,
            "size": archive_path.stat().st_size,
            "sha256": _sha256_file(archive_path),
            "object_count": len(entries),
            "total_bytes": sum(entry["size"] for entry in entries),
            "entries": entries,
        }
        manifest = {
            "schema": BACKUP_SCHEMA,
            "created_at": _utc_now(),
            "database": database_info,
            "storage": storage_info,
        }
        _create_private_file(manifest_path)
        manifest_path.write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        if os.name != "nt":
            manifest_path.chmod(0o600)
        for staged, name in (
            (dump_path, DATABASE_FILE),
            (archive_path, STORAGE_FILE),
            (manifest_path, MANIFEST_FILE),
        ):
            final_path = output / name
            os.replace(staged, final_path)
            moved.append(final_path)
        created = True
        return manifest
    finally:
        shutil.rmtree(staging, ignore_errors=True)
        if not created:
            for path in moved:
                with contextlib.suppress(OSError):
                    path.unlink(missing_ok=True)
            if not output_existed:
                with contextlib.suppress(OSError):
                    output.rmdir()


def _utc_now() -> str:
    from datetime import UTC, datetime

    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


def _validate_empty_storage_target(target: Path) -> None:
    if target.exists() and (not target.is_dir() or any(target.iterdir())):
        raise BackupError("Target storage directory must be empty or absent")


def _extract_storage(archive_path: Path, target: Path, entries: list[dict[str, Any]]) -> None:
    parent = target.parent
    parent.mkdir(parents=True, exist_ok=True)
    staging = parent / f".{target.name}.restore-{secrets.token_hex(4)}"
    staging.mkdir(mode=0o700)
    try:
        entry_map = {entry["path"]: entry for entry in entries}
        with zipfile.ZipFile(archive_path, "r") as archive:
            for info in archive.infolist():
                if (
                    info.is_dir()
                    or info.filename not in entry_map
                    or not ORIGINAL_KEY_PATTERN.fullmatch(info.filename)
                ):
                    raise BackupError("Storage archive member is invalid")
                entry = entry_map[info.filename]
                payload = archive.read(info)
                if len(payload) != entry["size"] or _sha256_bytes(payload) != entry["sha256"]:
                    raise BackupError("Storage archive member hash mismatch")
                relative = Path(info.filename)
                if relative.is_absolute() or ".." in relative.parts:
                    raise BackupError("Storage archive member is unsafe")
                destination = staging / relative
                destination.parent.mkdir(parents=True, exist_ok=True)
                destination.write_bytes(payload)
        for entry in entries:
            restored = staging / entry["path"]
            if not restored.is_file():
                raise BackupError("Restored storage file is missing")
            if _sha256_file(restored) != entry["sha256"]:
                raise BackupError("Restored storage hash mismatch")
        if target.exists():
            target.rmdir()
        os.replace(staging, target)
    finally:
        if staging.exists():
            shutil.rmtree(staging, ignore_errors=True)


def restore_backup(
    input_dir: Path,
    *,
    target_database_url: str,
    target_storage_dir: Path,
    pg_restore: str | None = None,
) -> dict[str, Any]:
    root = Path(input_dir)
    manifest = verify_backup(root)
    target_storage = Path(target_storage_dir)
    _empty_database_check(target_database_url)
    _validate_empty_storage_target(target_storage)
    tool = _find_pg_tool("pg_restore", pg_restore)
    clean_url, env = _libpq_url(target_database_url)
    _run_pg_tool(
        [
            tool,
            "--no-owner",
            "--no-privileges",
            "--single-transaction",
            "--exit-on-error",
            "--dbname",
            clean_url,
            str(root / DATABASE_FILE),
        ],
        env,
        "pg_restore",
    )
    expected = manifest["database"]
    _extract_storage(root / STORAGE_FILE, target_storage, manifest["storage"]["entries"])
    restored_state = _db_state(target_database_url)
    if restored_state["alembic_version"] != expected["alembic_version"]:
        raise BackupError("Restored alembic version does not match backup")
    if restored_state["counts"] != expected["counts"]:
        raise BackupError("Restored database counts do not match backup")
    archived_paths = {entry["path"]: entry for entry in manifest["storage"]["entries"]}
    restored_files = restored_state["original_files"]
    for item in restored_files:
        entry = archived_paths.get(item["key"])
        if entry is None:
            raise BackupError("Restored database references missing storage originals")
        if item["sha256"] is not None and (
            entry["sha256"] != item["sha256"] or entry["size"] != item["size"]
        ):
            raise BackupError("Restored storage does not match database metadata")
    for item in restored_files:
        restored_path = target_storage / item["key"]
        if not restored_path.is_file() or restored_path.is_symlink():
            raise BackupError("Restored database references missing storage originals")
    return {
        "schema": BACKUP_SCHEMA,
        "alembic_version": restored_state["alembic_version"],
        "counts": restored_state["counts"],
        "storage_objects": manifest["storage"]["object_count"],
        "storage_sha256": manifest["storage"]["sha256"],
    }


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m scout.backup")
    subparsers = parser.add_subparsers(dest="command", required=True)

    backup_parser = subparsers.add_parser("backup")
    backup_parser.add_argument("--output", required=True, type=Path)
    backup_parser.add_argument("--database-url")
    backup_parser.add_argument("--storage-dir", type=Path)
    backup_parser.add_argument("--pg-dump")

    restore_parser = subparsers.add_parser("restore")
    restore_parser.add_argument("--input", required=True, type=Path)
    restore_parser.add_argument("--target-database-url")
    restore_parser.add_argument("--target-storage-dir", required=True, type=Path)
    restore_parser.add_argument("--pg-restore")

    verify_parser = subparsers.add_parser("verify")
    verify_parser.add_argument("--input", required=True, type=Path)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "backup":
            settings = Settings()
            database_url = (
                args.database_url
                or os.environ.get("SCOUT_BACKUP_DATABASE_URL")
                or settings.database_url
            )
            storage_dir = args.storage_dir or settings.storage_dir
            manifest = create_backup(
                args.output,
                database_url=database_url,
                storage_dir=storage_dir,
                pg_dump=args.pg_dump,
            )
            print(
                json.dumps(
                    {
                        "ok": True,
                        "schema": manifest["schema"],
                        "alembic_version": manifest["database"]["alembic_version"],
                        "counts": manifest["database"]["counts"],
                        "storage_objects": manifest["storage"]["object_count"],
                    },
                    ensure_ascii=False,
                    sort_keys=True,
                )
            )
            return 0
        if args.command == "restore":
            target_database_url = args.target_database_url or os.environ.get(
                "SCOUT_BACKUP_TARGET_DATABASE_URL"
            )
            if not target_database_url:
                raise BackupError("Target database URL is required")
            result = restore_backup(
                args.input,
                target_database_url=target_database_url,
                target_storage_dir=args.target_storage_dir,
                pg_restore=args.pg_restore,
            )
            print(json.dumps({"ok": True, **result}, ensure_ascii=False, sort_keys=True))
            return 0
        if args.command == "verify":
            manifest = verify_backup(args.input)
            print(
                json.dumps(
                    {
                        "ok": True,
                        "schema": manifest["schema"],
                        "alembic_version": manifest["database"]["alembic_version"],
                        "counts": manifest["database"]["counts"],
                        "storage_objects": manifest["storage"]["object_count"],
                    },
                    ensure_ascii=False,
                    sort_keys=True,
                )
            )
            return 0
    except BackupError as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
