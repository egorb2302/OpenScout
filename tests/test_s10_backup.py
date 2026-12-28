import json
import secrets
import shutil
from pathlib import Path

import psycopg
import pytest
from sqlalchemy.engine import make_url

import scout.backup as backup_module
from scout.backup import BackupError, _libpq_url, create_backup, restore_backup, verify_backup
from scout.storage import Storage
from tests.s02_support import OWNER_A, create_workspace
from tests.s03_support import run_worker_steps, upload_source_file
from tests.s05_support import ask_question, indexed_source, run_run_steps
from tests.s07_support import s07_app
from tests.support import asgi_client


def _admin_connection_url(test_url: str) -> str:
    parsed = make_url(test_url).set(drivername="postgresql", database="postgres")
    return parsed.render_as_string(hide_password=False)


def _database_url(test_url: str, database: str) -> str:
    parsed = make_url(test_url).set(drivername="postgresql", database=database)
    return parsed.render_as_string(hide_password=False)


def _create_temp_database(test_url: str) -> tuple[str, str]:
    name = f"scout_restore_test_{secrets.token_hex(4)}"
    with psycopg.connect(_admin_connection_url(test_url), autocommit=True) as connection:
        connection.execute(f'CREATE DATABASE "{name}"')
    return name, _database_url(test_url, name)


def _drop_temp_database(test_url: str, name: str) -> None:
    with psycopg.connect(_admin_connection_url(test_url), autocommit=True) as connection:
        connection.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')


async def test_backup_verify_restore_roundtrip_and_tamper_detection(
    test_url: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    storage_dir = tmp_path / "storage"
    app = s07_app(test_url, OWNER_A, storage_dir=storage_dir)
    async with asgi_client(app) as client:
        space = await create_workspace(client, "S10 backup")
        await indexed_source(
            client,
            space["id"],
            kind="vacancy",
            title="Backup vacancy",
            content=(
                "Commercial experience evaluating RAG pipelines is required. "
                "Python engineering experience is required."
            ),
        )
        created = await ask_question(
            client,
            space["id"],
            "Where is commercial RAG evaluation required?",
            "s10-backup-run",
        )
        assert created.status_code == 202
        assert await run_run_steps(app) == ["ready"]
        uploaded = await upload_source_file(
            client,
            space["id"],
            filename="backup.txt",
            data=b"opaque backup original bytes",
            title="Backup upload",
            kind="note",
            idempotency_key="s10-backup-upload",
        )
        assert uploaded.status_code == 202, uploaded.text
        assert "ready" in await run_worker_steps(app)
        storage_files = list(Storage(storage_dir).scan_original_keys())
        assert len(storage_files) == 1
        original_key = storage_files[0][0]
        original_size = len(b"opaque backup original bytes")

    unrelated = storage_dir / "originals" / "private-notes.txt"
    unrelated.write_bytes(b"must not enter backup")

    backup_dir = tmp_path / "backup"
    manifest = create_backup(backup_dir, database_url=test_url, storage_dir=storage_dir)
    assert manifest["schema"] == "scout-backup-v1"
    assert manifest["database"]["counts"]["workspaces"] >= 1
    assert manifest["database"]["counts"]["sources"] >= 1
    assert manifest["database"]["counts"]["question_runs"] >= 1
    assert manifest["storage"]["object_count"] == 1
    assert manifest["storage"]["entries"][0]["path"] == original_key
    assert manifest["storage"]["total_bytes"] == original_size
    manifest_text = (backup_dir / "manifest.json").read_text(encoding="utf-8")
    assert test_url not in manifest_text
    assert "scout:scout" not in manifest_text
    assert "opaque backup original bytes" not in manifest_text
    assert "private-notes" not in manifest_text
    assert str(tmp_path) not in manifest_text
    assert verify_backup(backup_dir) == manifest

    with pytest.raises(BackupError, match="Referenced storage original is missing"):
        create_backup(
            tmp_path / "missing-backup",
            database_url=test_url,
            storage_dir=tmp_path / "nonexistent-storage",
        )
    assert not (tmp_path / "missing-backup").exists()

    clean_url, env = _libpq_url("postgresql://localhost/db?password=dummy")
    assert "password" not in clean_url
    assert "dummy" not in clean_url
    assert env == {"PGPASSWORD": "dummy"}
    clean_url, env = _libpq_url("postgresql://user:secret@localhost/db")
    assert "secret" not in clean_url
    assert env == {"PGPASSWORD": "secret"}
    with pytest.raises(BackupError, match="Conflicting database password parameters"):
        _libpq_url("postgresql://user:one@localhost/db?password=two")
    for secret_param in (
        "sslpassword",
        "oauth_client_secret",
        "another_secret",
        "client_password",
    ):
        with pytest.raises(BackupError, match="must not contain secret query parameters"):
            _libpq_url(f"postgresql://localhost/db?{secret_param}=dummy")

    database_names: list[str] = []
    try:
        database_name, target_url = _create_temp_database(test_url)
        database_names.append(database_name)
        target_storage = tmp_path / "restored-storage"
        restored = restore_backup(
            backup_dir,
            target_database_url=target_url,
            target_storage_dir=target_storage,
        )
        assert restored["alembic_version"] == manifest["database"]["alembic_version"]
        assert restored["counts"] == manifest["database"]["counts"]
        assert restored["storage_objects"] == 1
        restored_file = target_storage / original_key
        assert restored_file.read_bytes() == b"opaque backup original bytes"
        assert sorted(
            path.relative_to(target_storage).as_posix()
            for path in target_storage.rglob("*")
            if path.is_file()
        ) == [original_key]

        with pytest.raises(BackupError, match="Target database schema is not empty"):
            restore_backup(
                backup_dir,
                target_database_url=target_url,
                target_storage_dir=tmp_path / "second-storage",
            )
        db_name2, target_url2 = _create_temp_database(test_url)
        database_names.append(db_name2)
        with pytest.raises(BackupError, match="Target storage directory must be empty"):
            restore_backup(
                backup_dir,
                target_database_url=target_url2,
                target_storage_dir=target_storage,
            )
    finally:
        for name in database_names:
            _drop_temp_database(test_url, name)

    original_path = Storage(storage_dir).path_for(original_key)
    original_path.write_bytes(b"tampered bytes")
    with pytest.raises(BackupError, match="does not match database metadata"):
        create_backup(
            tmp_path / "corrupt-backup",
            database_url=test_url,
            storage_dir=storage_dir,
        )
    assert not (tmp_path / "corrupt-backup").exists()

    real_run_pg_tool = backup_module._run_pg_tool

    def delete_after_dump(command: list[str], env: dict[str, str], label: str) -> None:
        real_run_pg_tool(command, env, label)
        original_path.unlink()

    monkeypatch.setattr(backup_module, "_run_pg_tool", delete_after_dump)
    with pytest.raises(BackupError, match="Referenced storage original is missing"):
        create_backup(
            tmp_path / "race-backup",
            database_url=test_url,
            storage_dir=storage_dir,
        )
    assert not (tmp_path / "race-backup").exists()

    tampered = tmp_path / "tampered"
    shutil.copytree(backup_dir, tampered)
    dump_bytes = bytearray((tampered / "database.dump").read_bytes())
    dump_bytes[0] ^= 0x01
    (tampered / "database.dump").write_bytes(bytes(dump_bytes))
    with pytest.raises(BackupError, match="Database dump hash mismatch"):
        verify_backup(tampered)
    unsafe_manifest = tmp_path / "unsafe"
    shutil.copytree(backup_dir, unsafe_manifest)
    raw = json.loads((unsafe_manifest / "manifest.json").read_text(encoding="utf-8"))
    raw["storage"]["entries"][0]["path"] = "../outside"
    (unsafe_manifest / "manifest.json").write_text(json.dumps(raw), encoding="utf-8")
    with pytest.raises(BackupError, match="Storage entry path is invalid"):
        verify_backup(unsafe_manifest)


def test_backup_cli_reports_static_database_error_without_traceback(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    exit_code = backup_module.main(
        [
            "backup",
            "--output",
            str(tmp_path / "unreachable-backup"),
            "--database-url",
            "postgresql://127.0.0.1:1/scout",
            "--storage-dir",
            str(tmp_path / "storage"),
        ]
    )
    captured = capsys.readouterr()
    assert exit_code == 1
    assert "Cannot read PostgreSQL state" in captured.err
    assert "Traceback" not in captured.err
    assert not (tmp_path / "unreachable-backup").exists()
