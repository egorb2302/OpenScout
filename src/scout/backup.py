import argparse
import hashlib
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import psycopg
from sqlalchemy.engine import make_url

from scout.config import Settings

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
SAFE_STORAGE_PATH = re.compile(r"^originals/([0-9a-f]{32}|[A-Za-z0-9._-]{1,255})$")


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
    parsed = make_url(raw_url)
    if not parsed.drivername.startswith("postgresql"):
        raise BackupError("Only PostgreSQL database URLs are supported")
    env: dict[str, str] = {}
    password = parsed.password
    if password is not None:
        env["PGPASSWORD"] = password
    parts = urlsplit(parsed.render_as_string(hide_password=False))
    netloc = parts.netloc
    if parsed.password is not None and parsed.username is not None:
        user = parsed.username
        host = parsed.host or ""
        if parsed.port is not None:
            host = f"{host}:{parsed.port}"
        netloc = f"{user}@{host}"
    elif parsed.password is not None:
        netloc = netloc.rsplit("@", 1)[-1]
    clean = urlunsplit(("postgresql", netloc, parts.path, parts.query, ""))
    return clean, env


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


def _db_state(database_url: str) -> dict[str, Any]:
    try:
        with (
            psycopg.connect(_database_url(database_url), connect_timeout=15) as connection,
            connection.cursor() as cursor,
        ):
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
            return {"alembic_version": versions[0], "counts": counts}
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
                "SELECT count(*) FROM information_schema.tables WHERE table_schema = 'public'"
            )
            row = cursor.fetchone()
            if row is None or int(row[0]) != 0:
                raise BackupError("Target database schema is not empty")
    except BackupError:
        raise
    except Exception as exc:
        raise BackupError("Cannot inspect target PostgreSQL database") from exc


def _storage_files(storage_dir: Path) -> list[tuple[str, Path]]:
    originals = storage_dir / "originals"
    if not originals.exists():
        return []
    if not originals.is_dir() or originals.is_symlink():
        raise BackupError("Storage originals path is not a directory")
    files: list[tuple[str, Path]] = []
    for path in sorted(originals.rglob("*")):
        if path.is_symlink():
            raise BackupError("Storage backup refuses symlinks")
        if not path.is_file():
            continue
        relative = path.relative_to(storage_dir).as_posix()
        if not SAFE_STORAGE_PATH.match(relative):
            raise BackupError("Storage contains an unsupported object path")
        files.append((relative, path))
    return files


def _write_storage_archive(storage_dir: Path, archive_path: Path) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    files = _storage_files(storage_dir)
    temp_path = archive_path.with_suffix(".zip.tmp")
    try:
        with zipfile.ZipFile(temp_path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            for relative, path in files:
                payload = path.read_bytes()
                info = zipfile.ZipInfo(relative)
                info.compress_type = zipfile.ZIP_DEFLATED
                archive.writestr(info, payload)
                entries.append(
                    {"path": relative, "sha256": _sha256_bytes(payload), "size": len(payload)}
                )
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
        if not SAFE_STORAGE_PATH.match(relative) or relative in expected_paths:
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
    if output.exists() and (not output.is_dir() or any(output.iterdir())):
        raise BackupError("Backup output directory must be empty or absent")
    output.mkdir(parents=True, exist_ok=True, mode=0o700)
    dump_path = output / DATABASE_FILE
    archive_path = output / STORAGE_FILE
    manifest_path = output / MANIFEST_FILE
    created = False
    try:
        state = _db_state(database_url)
        tool = _find_pg_tool("pg_dump", pg_dump)
        clean_url, env = _libpq_url(database_url)
        temp_dump = dump_path.with_suffix(".dump.tmp")
        try:
            _run_pg_tool(
                [
                    tool,
                    "--format=custom",
                    "--no-owner",
                    "--no-privileges",
                    "--lock-wait-timeout=30000",
                    "--file",
                    str(temp_dump),
                    clean_url,
                ],
                env,
                "pg_dump",
            )
            os.replace(temp_dump, dump_path)
        finally:
            if temp_dump.exists():
                temp_dump.unlink(missing_ok=True)
        entries = _write_storage_archive(Path(storage_dir), archive_path)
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
        temp_manifest = manifest_path.with_suffix(".json.tmp")
        temp_manifest.write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        os.replace(temp_manifest, manifest_path)
        if os.name != "nt":
            for path in (dump_path, archive_path, manifest_path):
                path.chmod(0o600)
        created = True
        return manifest
    finally:
        if not created:
            for path in (dump_path, archive_path, manifest_path, output):
                if path.is_dir() and path == output:
                    shutil.rmtree(path, ignore_errors=True)
                else:
                    path.unlink(missing_ok=True)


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
                if info.is_dir() or info.filename not in entry_map:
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
    restored_state = _db_state(target_database_url)
    expected = manifest["database"]
    if restored_state["alembic_version"] != expected["alembic_version"]:
        raise BackupError("Restored alembic version does not match backup")
    if restored_state["counts"] != expected["counts"]:
        raise BackupError("Restored database counts do not match backup")
    _extract_storage(root / STORAGE_FILE, target_storage, manifest["storage"]["entries"])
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
    restore_parser.add_argument("--target-database-url", required=True)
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
            database_url = args.database_url or settings.database_url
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
            result = restore_backup(
                args.input,
                target_database_url=args.target_database_url,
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
