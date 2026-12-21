import asyncio
import hashlib
import os
import time
from pathlib import Path
from uuid import UUID

import pytest
from sqlalchemy import select, text

from scout.ingestion import compute_dedup_key
from scout.models import IngestionJob, StorageCleanup
from scout.parsing import ParsingError, parse_input
from scout.storage import Storage
from scout.worker import (
    _fail_claimed_job,
    _run_parse_child,
    claim_next_job,
    cleanup_due_files,
    process_claimed_job,
    process_next_job,
    reap_exhausted_jobs,
    reconcile_orphans,
    run_worker_once,
)
from tests.s02_support import (
    OWNER_A,
    OWNER_B,
    TEXT_A,
    TEXT_B,
    app_for,
    create_workspace,
    import_source,
)
from tests.s03_support import (
    build_corrupt_xform_pdf,
    build_pdf,
    job_row,
    run_worker_steps,
    upload_source_file,
    upload_version_file,
)
from tests.support import (
    asgi_client,
    fetch_test_scalar,
)

MAIN_URL = "postgresql+asyncpg://scout:scout@127.0.0.1:55432/scout"


async def _expire_lease(app, job_id: str) -> None:
    async with app.state.sessionmaker() as session, session.begin():
        await session.execute(
            text(
                "UPDATE ingestion_jobs SET lease_until = clock_timestamp() "
                "- interval '2 seconds' WHERE id = :id"
            ),
            {"id": UUID(job_id)},
        )


async def test_scan_and_corrupted_pdf_fail_without_changing_previous_version(
    test_url: str,
    tmp_path,
) -> None:
    app = app_for(test_url, OWNER_A, storage_dir=tmp_path / "storage")
    async with asgi_client(app) as client:
        space = await create_workspace(client, "Failure preservation")
        space_id = space["id"]
        source = await import_source(client, space_id, title="Ready source", content=TEXT_A)
        scan_job = await upload_version_file(
            client,
            space_id,
            source["id"],
            filename="scan.pdf",
            data=build_pdf(["", ""]),
            idempotency_key="scan-version",
        )
        assert scan_job.status_code == 202
        scan_id = scan_job.json()["job_id"]
        outcomes = await run_worker_steps(app)
        assert outcomes == ["failed"]
        job = (await client.get(f"/api/v1/jobs/{scan_id}")).json()
        assert job["stage"] == "failed"
        assert job["error_code"] == "needs_ocr"
        assert job["reason"] == "PDF has no extractable text; OCR is required"
        assert job["page_count"] == 2
        assert job["retryable"] is False
        assert job["result_version_id"] is None
        detail = (await client.get(f"/api/v1/spaces/{space_id}/sources/{source['id']}")).json()
        assert detail["current_version_id"] == source["current_version_id"]
        assert detail["current_content"] == TEXT_A
        assert detail["versions_total"] == 1

        corrupt_job = await upload_version_file(
            client,
            space_id,
            source["id"],
            filename="corrupt.pdf",
            data=build_corrupt_xform_pdf(),
            idempotency_key="corrupt-version",
        )
        assert corrupt_job.status_code == 202
        corrupt_id = corrupt_job.json()["job_id"]
        outcomes = await run_worker_steps(app)
        assert outcomes == ["failed"]
        corrupt = (await client.get(f"/api/v1/jobs/{corrupt_id}")).json()
        assert corrupt["stage"] == "failed"
        assert corrupt["error_code"] == "invalid_pdf"
        assert corrupt["retryable"] is False
        detail2 = (await client.get(f"/api/v1/spaces/{space_id}/sources/{source['id']}")).json()
        assert detail2["current_version_id"] == source["current_version_id"]
        assert detail2["current_content"] == TEXT_A
        assert detail2["versions_total"] == 1

        job_rows = await _jobs(app)
        terminal_jobs = [row for row in job_rows if row.error_code in {"needs_ocr", "invalid_pdf"}]
        assert len(terminal_jobs) == 2
        assert all(row.original_key is None and row.checkpoint == {} for row in terminal_jobs)
        assert all(
            row.version_title is None and row.original_sha256 is None for row in terminal_jobs
        )
        queue_keys = fetch_test_scalar(
            test_url,
            MAIN_URL,
            "SELECT count(*) FROM storage_cleanup",
        )
        assert queue_keys == 2
        cleanup = await cleanup_due_files(
            app.state.sessionmaker, Storage(app.state.settings.storage_dir)
        )
        assert cleanup["deleted"] == 2
        assert len(list(Storage(app.state.settings.storage_dir).scan_original_keys())) == 0

        first_upload = await upload_source_file(
            client,
            space_id,
            filename="scan-first.pdf",
            data=build_pdf(["", ""]),
            title="Scanned first",
            idempotency_key="scan-first",
        )
        assert first_upload.status_code == 202
        outcomes = await run_worker_steps(app)
        assert outcomes == ["failed"]
        first_detail = (
            await client.get(
                f"/api/v1/spaces/{space_id}/sources/{first_upload.json()['source_id']}"
            )
        ).json()
        assert first_detail["current_version_id"] is None
        assert first_detail["versions_total"] == 0
        assert first_detail["latest_job"]["stage"] == "failed"
        assert first_detail["latest_job"]["error_code"] == "needs_ocr"
        assert first_detail["latest_job"]["page_count"] == 2


async def _jobs(app) -> list[IngestionJob]:
    async with app.state.sessionmaker() as session:
        return list(
            (await session.execute(select(IngestionJob).order_by(IngestionJob.created_at.asc())))
            .scalars()
            .all()
        )


async def test_interrupted_import_replays_from_checkpoint_without_reparse(
    test_url: str,
    tmp_path,
) -> None:
    app = app_for(test_url, OWNER_A, storage_dir=tmp_path / "storage")
    async with asgi_client(app) as client:
        space = await create_workspace(client, "Interrupted import")
        uploaded = await upload_source_file(
            client,
            space["id"],
            filename="replay.pdf",
            data=build_pdf(["Replay page one", "Replay page two"]),
            title="Replay",
            idempotency_key="replay-key",
        )
        assert uploaded.status_code == 202
        job_id = uploaded.json()["job_id"]
        claimed = await claim_next_job(app.state.sessionmaker, 30)
        assert claimed is not None
        assert str(claimed.job_id) == job_id
        assert claimed.attempt == 1
        async with app.state.sessionmaker() as session:
            job = await session.get(IngestionJob, UUID(job_id))
            assert job is not None
            parsed = parse_input("pdf", build_pdf(["Replay page one", "Replay page two"]))
            from scout.worker import _save_checkpoint

            saved = await _save_checkpoint(
                app.state.sessionmaker,
                UUID(job_id),
                claimed.attempt,
                parsed,
                claimed.original_sha256,
            )
            assert saved is True
        await _expire_lease(app, job_id)

        async def fail_if_parsed(job, path):
            raise AssertionError("parser must not run when checkpoint is valid")

        outcome = await process_next_job(
            app.state.sessionmaker,
            Storage(app.state.settings.storage_dir),
            app.state.settings,
            parse_runner=fail_if_parsed,
        )
        assert outcome == "ready"
        job_after = (await client.get(f"/api/v1/jobs/{job_id}")).json()
        assert job_after["stage"] == "ready"
        assert job_after["attempt"] == 2
        detail = (
            await client.get(f"/api/v1/spaces/{space['id']}/sources/{uploaded.json()['source_id']}")
        ).json()
        assert detail["current_version"]["revision"] == 1
        assert detail["current_version"]["page_count"] == 2
        assert "Replay page one" in detail["current_content"]


async def test_slow_parse_heartbeat_renews_lease_and_succeeds(
    test_url: str,
    tmp_path,
) -> None:
    app = app_for(
        test_url,
        OWNER_A,
        storage_dir=tmp_path / "storage",
        job_lease_seconds=1,
    )
    async with asgi_client(app) as client:
        space = await create_workspace(client, "Heartbeat")
        uploaded = await client.post(
            f"/api/v1/spaces/{space['id']}/sources",
            json={"kind": "vacancy", "title": "Slow", "content": "Slow content here"},
            headers={"Idempotency-Key": "slow-key"},
        )
        assert uploaded.status_code == 202
        job_id = uploaded.json()["job_id"]

        renewed_during_parse = False

        async def slow_parser(job, path):
            nonlocal renewed_during_parse
            await asyncio.sleep(1.4)
            async with app.state.sessionmaker() as session:
                valid = (
                    await session.execute(
                        text(
                            "SELECT lease_until > clock_timestamp() "
                            "FROM ingestion_jobs WHERE id = :id"
                        ),
                        {"id": UUID(job_id)},
                    )
                ).scalar_one()
                renewed_during_parse = bool(valid)
            await asyncio.sleep(0.9)
            return parse_input("text", path.read_bytes())

        outcome = await process_next_job(
            app.state.sessionmaker,
            Storage(app.state.settings.storage_dir),
            app.state.settings,
            parse_runner=slow_parser,
        )
        assert outcome == "ready"
        assert renewed_during_parse is True
        job = (await client.get(f"/api/v1/jobs/{job_id}")).json()
        assert job["stage"] == "ready"
        assert job["attempt"] == 1


async def test_lease_lock_wait_expires_and_stale_attempt_cannot_mutate(
    test_url: str,
    tmp_path,
) -> None:
    app = app_for(
        test_url,
        OWNER_A,
        storage_dir=tmp_path / "storage",
        job_lease_seconds=1,
    )
    async with asgi_client(app) as client:
        space = await create_workspace(client, "Lease wait")
        uploaded = await client.post(
            f"/api/v1/spaces/{space['id']}/sources",
            json={"kind": "vacancy", "title": "Lease", "content": "Lease content"},
            headers={"Idempotency-Key": "lease-key"},
        )
        job_id = uploaded.json()["job_id"]
        claimed = await claim_next_job(app.state.sessionmaker, 1)
        assert claimed is not None

        holder = app.state.sessionmaker()
        transaction = await holder.begin()
        try:
            await holder.execute(
                text("SELECT id FROM ingestion_jobs WHERE id = :id FOR UPDATE"),
                {"id": UUID(job_id)},
            )
            from scout.worker import _lock_job_lease

            async def try_lock():
                async with app.state.sessionmaker() as session, session.begin():
                    return await _lock_job_lease(session, UUID(job_id), claimed.attempt)

            task = asyncio.create_task(try_lock())
            await asyncio.sleep(1.4)
            await transaction.rollback()
            assert await task is None
        finally:
            await holder.close()

    await app.state.engine.dispose()


async def test_stale_attempt_cannot_fail_new_owner_and_expired_attempts_reaped(
    test_url: str,
    tmp_path,
) -> None:
    app = app_for(
        test_url,
        OWNER_A,
        storage_dir=tmp_path / "storage",
        job_lease_seconds=1,
        job_max_attempts=2,
    )
    async with asgi_client(app) as client:
        space = await create_workspace(client, "Attempts")
        first = await client.post(
            f"/api/v1/spaces/{space['id']}/sources",
            json={"kind": "vacancy", "title": "First", "content": "First content"},
            headers={"Idempotency-Key": "attempts-1"},
        )
        second = await client.post(
            f"/api/v1/spaces/{space['id']}/sources",
            json={"kind": "vacancy", "title": "Second", "content": "Second content"},
            headers={"Idempotency-Key": "attempts-2"},
        )
        assert first.status_code == 202 and second.status_code == 202
        first_job = first.json()["job_id"]
        claimed1 = await claim_next_job(app.state.sessionmaker, 1)
        assert claimed1 is not None
        await _expire_lease(app, str(claimed1.job_id))
        claimed2 = await claim_next_job(app.state.sessionmaker, 1)
        assert claimed2 is not None
        assert claimed2.job_id == claimed1.job_id
        assert claimed2.attempt == 2
        stale_outcome = await _fail_claimed_job(
            app.state.sessionmaker,
            claimed1,
            "invalid_pdf",
        )
        assert stale_outcome == "stale"
        await _expire_lease(app, str(claimed1.job_id))
        reaped = await reap_exhausted_jobs(app.state.sessionmaker)
        assert reaped == 1
        job = (await client.get(f"/api/v1/jobs/{first_job}")).json()
        assert job["stage"] == "failed"
        assert job["error_code"] == "attempts_exhausted"
        assert job["attempt"] == 2
        assert job["max_attempts"] == 2
        assert job["retryable"] is False
        row = [item for item in await _jobs(app) if str(item.id) == first_job][0]
        assert row.original_key is None
        assert row.checkpoint == {}
        assert row.version_title is None
        outcomes = await run_worker_steps(app)
        assert outcomes == ["ready"]
        second_job = (await client.get(f"/api/v1/jobs/{second.json()['job_id']}")).json()
        assert second_job["stage"] == "ready"


async def test_version_conflict_after_newer_version_keeps_current(
    test_url: str,
    tmp_path,
) -> None:
    app = app_for(test_url, OWNER_A, storage_dir=tmp_path / "storage")
    async with asgi_client(app) as client:
        space = await create_workspace(client, "Conflict")
        source = await import_source(client, space["id"], title="Source", content=TEXT_A)
        job = await upload_version_file(
            client,
            space["id"],
            source["id"],
            filename="pending.txt",
            data=b"Pending text content",
            idempotency_key="pending-version",
        )
        assert job.status_code == 202
        appended = await client.post(
            f"/api/v1/spaces/{space['id']}/sources/{source['id']}/versions",
            json={"content": TEXT_B, "title": "Newer"},
        )
        assert appended.status_code == 201
        newer_version_id = appended.json()["current_version_id"]
        outcomes = await run_worker_steps(app)
        assert outcomes == ["failed"]
        job_after = (await client.get(f"/api/v1/jobs/{job.json()['job_id']}")).json()
        assert job_after["stage"] == "failed"
        assert job_after["error_code"] == "version_conflict"
        assert job_after["reason"] == "Source changed while the import was processing"
        assert job_after["result_version_id"] is None
        detail = (await client.get(f"/api/v1/spaces/{space['id']}/sources/{source['id']}")).json()
        assert detail["current_version_id"] == newer_version_id
        assert detail["current_content"] == TEXT_B
        assert detail["current_version"]["revision"] == 2
        assert detail["versions_total"] == 2


async def test_source_archived_retry_resumes_checkpoint_and_last_attempt_is_terminal(
    test_url: str,
    tmp_path,
) -> None:
    app = app_for(
        test_url,
        OWNER_A,
        storage_dir=tmp_path / "storage",
        job_max_attempts=2,
    )
    async with asgi_client(app) as client:
        space = await create_workspace(client, "Archived retry")
        source = await import_source(client, space["id"], title="Archived target", content=TEXT_A)
        uploaded = await upload_version_file(
            client,
            space["id"],
            source["id"],
            filename="new.pdf",
            data=build_pdf(["New text"]),
            idempotency_key="archived-retry-key",
        )
        assert uploaded.status_code == 202
        job_id = uploaded.json()["job_id"]
        await client.patch(
            f"/api/v1/spaces/{space['id']}/sources/{source['id']}",
            json={"archived": True},
        )
        outcomes = await run_worker_steps(app)
        assert outcomes == ["failed"]
        failed = (await client.get(f"/api/v1/jobs/{job_id}")).json()
        assert failed["stage"] == "failed"
        assert failed["error_code"] == "source_archived"
        assert failed["attempt"] == 1
        assert failed["retryable"] is False
        row = [
            item
            for item in await _jobs(app)
            if str(item.id) == job_id and item.error_code == "source_archived"
        ][0]
        assert row.checkpoint != {}
        assert row.original_key is not None

        await client.patch(
            f"/api/v1/spaces/{space['id']}/sources/{source['id']}",
            json={"archived": False},
        )
        active_job = (await client.get(f"/api/v1/jobs/{job_id}")).json()
        assert active_job["retryable"] is True
        retry = await client.post(f"/api/v1/jobs/{job_id}/retry")
        assert retry.status_code == 202
        assert retry.json()["stage"] == "queued"
        assert retry.json()["attempt"] == 1

        async def fail_if_parsed(job, path):
            raise AssertionError("checkpoint resume should not parse")

        outcome = await process_next_job(
            app.state.sessionmaker,
            Storage(app.state.settings.storage_dir),
            app.state.settings,
            parse_runner=fail_if_parsed,
        )
        assert outcome == "ready"
        done = (await client.get(f"/api/v1/jobs/{job_id}")).json()
        assert done["stage"] == "ready"
        assert done["attempt"] == 2

        second_source = await import_source(
            client,
            space["id"],
            title="Last attempt target",
            content=TEXT_B,
        )
        second_upload = await upload_version_file(
            client,
            space["id"],
            second_source["id"],
            filename="last.pdf",
            data=build_pdf(["Last attempt text"]),
            idempotency_key="last-attempt-key",
        )
        assert second_upload.status_code == 202
        second_job_id = second_upload.json()["job_id"]
        async with app.state.sessionmaker() as session, session.begin():
            await session.execute(
                text("UPDATE ingestion_jobs SET max_attempts = 1 WHERE id = :id"),
                {"id": UUID(second_job_id)},
            )
        await client.patch(
            f"/api/v1/spaces/{space['id']}/sources/{second_source['id']}",
            json={"archived": True},
        )
        outcomes = await run_worker_steps(app)
        assert outcomes == ["failed"]
        terminal_row = [
            item
            for item in await _jobs(app)
            if str(item.id) == second_job_id and item.error_code == "source_archived"
        ][0]
        assert terminal_row.attempt == 1
        assert terminal_row.checkpoint == {}
        assert terminal_row.original_key is None
        assert terminal_row.version_title is None
        await client.patch(
            f"/api/v1/spaces/{space['id']}/sources/{second_source['id']}",
            json={"archived": False},
        )
        blocked_retry = await client.post(f"/api/v1/jobs/{second_job_id}/retry")
        assert blocked_retry.status_code == 409
        assert blocked_retry.json()["code"] == "job_not_retryable"
        assert blocked_retry.json()["retryable"] is False


async def test_retry_precedence_for_deleted_source_and_foreign_owner(
    test_url: str,
    tmp_path,
) -> None:
    app = app_for(test_url, OWNER_A, storage_dir=tmp_path / "storage")
    async with asgi_client(app) as client:
        space = await create_workspace(client, "Retry precedence")
        source = await import_source(client, space["id"], title="Source", content=TEXT_A)
        uploaded = await upload_version_file(
            client,
            space["id"],
            source["id"],
            filename="bad.pdf",
            data=b"not a pdf",
            idempotency_key="retry-precedence",
        )
        job_id = uploaded.json()["job_id"]
        await run_worker_steps(app)
        failed = (await client.get(f"/api/v1/jobs/{job_id}")).json()
        assert failed["error_code"] == "invalid_pdf"
        retry_non_retryable = await client.post(f"/api/v1/jobs/{job_id}/retry")
        assert retry_non_retryable.status_code == 409
        assert retry_non_retryable.json()["code"] == "job_not_retryable"
        await client.delete(f"/api/v1/sources/{source['id']}")
        deleted_job = await client.get(f"/api/v1/jobs/{job_id}")
        assert deleted_job.json()["stage"] == "cancelled"
        assert deleted_job.json()["error_code"] == "source_deleted"
        deleted_retry = await client.post(f"/api/v1/jobs/{job_id}/retry")
        assert deleted_retry.status_code == 404
        assert deleted_retry.json()["code"] == "source_deleted"

    other = app_for(test_url, OWNER_B, storage_dir=tmp_path / "other")
    async with asgi_client(other) as other_client:
        foreign_get = await other_client.get(f"/api/v1/jobs/{job_id}")
        assert foreign_get.status_code == 404
        assert foreign_get.json()["code"] == "job_not_found"
        foreign_retry = await other_client.post(f"/api/v1/jobs/{job_id}/retry")
        assert foreign_retry.status_code == 404
        assert foreign_retry.json()["code"] == "job_not_found"


async def test_source_delete_cancels_jobs_and_cleanup_queue_removes_files(
    test_url: str,
    tmp_path,
) -> None:
    storage_dir = tmp_path / "storage"
    app = app_for(test_url, OWNER_A, storage_dir=storage_dir)
    async with asgi_client(app) as client:
        space = await create_workspace(client, "Delete cleanup")
        uploaded = await upload_source_file(
            client,
            space["id"],
            filename="keep.pdf",
            data=build_pdf(["Delete cleanup text"]),
            title="Cleanup source",
            idempotency_key="delete-cleanup",
        )
        assert uploaded.status_code == 202
        job_id = uploaded.json()["job_id"]
        source_id = uploaded.json()["source_id"]
        outcomes = await run_worker_steps(app)
        assert outcomes == ["ready"]
        storage = Storage(storage_dir)
        assert len(list(storage.scan_original_keys())) == 1
        deleted = await client.delete(f"/api/v1/spaces/{space['id']}/sources/{source_id}")
        assert deleted.status_code == 200
        assert deleted.json()["purged_versions"] == 1
        assert deleted.json()["purged_contents"] == 1
        assert (
            fetch_test_scalar(
                test_url,
                MAIN_URL,
                "SELECT count(*) FROM storage_cleanup",
            )
            == 1
        )
        job_row = [item for item in await _jobs(app) if str(item.id) == job_id][0]
        assert job_row.stage == "cancelled"
        assert job_row.error_code == "source_deleted"
        assert job_row.original_key is None
        assert job_row.result_version_id is None
        assert job_row.base_version_id is None
        assert job_row.version_title is None
        assert job_row.version_metadata == {}
        assert job_row.checkpoint == {}
        history = await client.get(
            f"/api/v1/spaces/{space['id']}/sources",
            params={"include_deleted": "true"},
        )
        tombstone = next(item for item in history.json()["items"] if item["id"] == source_id)
        assert tombstone["deleted_at"] is not None
        assert tombstone["latest_job"] is None
        assert len(list(storage.scan_original_keys())) == 1
        cleanup = await cleanup_due_files(app.state.sessionmaker, storage)
        assert cleanup["deleted"] == 1
        assert len(list(storage.scan_original_keys())) == 0
        assert fetch_test_scalar(test_url, MAIN_URL, "SELECT count(*) FROM storage_cleanup") == 0


async def test_cleanup_unlink_failure_retries_with_backoff(
    test_url: str,
    tmp_path,
) -> None:
    storage_dir = tmp_path / "storage"
    app = app_for(test_url, OWNER_A, storage_dir=storage_dir)
    storage = Storage(storage_dir)
    key, _, _ = storage.write_original(b"orphan bytes")
    async with app.state.sessionmaker() as session, session.begin():
        await session.execute(
            text(
                "INSERT INTO storage_cleanup (object_key, reason, attempt_count, "
                "next_attempt_at, created_at) VALUES (:key, 'test', 0, "
                "clock_timestamp() - interval '1 second', clock_timestamp())"
            ),
            {"key": key},
        )

    def failing_delete(self, object_key):
        raise OSError("simulated unlink failure")

    original_delete = storage.delete_object
    storage.delete_object = failing_delete.__get__(storage, Storage)  # type: ignore[method-assign]
    result = await cleanup_due_files(app.state.sessionmaker, storage)
    assert result == {"deleted": 0, "skipped": 0, "failed": 1}
    assert storage.path_for(key).exists()
    async with app.state.sessionmaker() as session:
        row = await session.get(StorageCleanup, key)
        assert row is not None
        assert row.attempt_count == 1
        assert row.last_error_type == "OSError"
        await session.execute(
            text(
                "UPDATE storage_cleanup SET next_attempt_at = clock_timestamp() "
                "- interval '1 second' WHERE object_key = :key"
            ),
            {"key": key},
        )
        await session.commit()
    storage.delete_object = original_delete  # type: ignore[method-assign]
    result2 = await cleanup_due_files(app.state.sessionmaker, storage)
    assert result2["deleted"] == 1
    assert not storage.path_for(key).exists()
    await app.state.engine.dispose()


async def test_orphan_and_tmp_reconciliation_with_advisory_lock(
    test_url: str,
    tmp_path,
) -> None:
    storage_dir = tmp_path / "storage"
    app = app_for(test_url, OWNER_A, storage_dir=storage_dir)
    storage = Storage(storage_dir)
    key, _, _ = storage.write_original(b"orphan old file")
    old_time = time.time() - 7200
    os.utime(storage.path_for(key), (old_time, old_time))
    temp_key = "originals/" + ("a" * 32)
    storage.ensure_dirs()
    temp_path = storage.temp_path_for(temp_key)
    temp_path.write_bytes(b"stale temp")
    os.utime(temp_path, (old_time, old_time))

    result = await reconcile_orphans(
        app.state.sessionmaker,
        storage,
        60,
        60,
    )
    assert result == {"enqueued": 1, "removed_temps": 1, "failed_temps": 0}
    assert not temp_path.exists()
    assert storage.path_for(key).exists()
    cleanup = await cleanup_due_files(app.state.sessionmaker, storage)
    assert cleanup["deleted"] == 1
    assert not storage.path_for(key).exists()

    protected_key, _, _ = storage.write_original(b"active file")
    os.utime(storage.path_for(protected_key), (old_time, old_time))
    holder = app.state.sessionmaker()
    transaction = await holder.begin()
    try:
        await holder.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
            {"key": protected_key},
        )
        reconcile_task = asyncio.create_task(
            reconcile_orphans(app.state.sessionmaker, storage, 60, 60)
        )
        await asyncio.sleep(0.3)
        assert not reconcile_task.done()
        await transaction.rollback()
        reconciled = await reconcile_task
        assert reconciled["enqueued"] == 1
        assert storage.path_for(protected_key).exists()
    finally:
        await holder.close()
    await app.state.engine.dispose()


async def test_orphan_reconciliation_processes_large_corpus_in_batches(
    test_url: str,
    tmp_path,
) -> None:
    storage_dir = tmp_path / "storage"
    app = app_for(test_url, OWNER_A, storage_dir=storage_dir)
    storage = Storage(storage_dir)
    storage.ensure_dirs()
    old_time = time.time() - 7200
    original_keys: list[str] = []
    for index in range(55):
        key, _, _ = storage.write_original(f"orphan batch {index}".encode())
        os.utime(storage.path_for(key), (old_time, old_time))
        original_keys.append(key)
    temp_paths = []
    for index in range(45):
        temp_key = f"originals/{0x1000 + index:032x}"
        temp_path = storage.temp_path_for(temp_key)
        temp_path.write_bytes(b"stale temp batch")
        os.utime(temp_path, (old_time, old_time))
        temp_paths.append(temp_path)
    async with app.state.sessionmaker() as session, session.begin():
        await session.execute(
            text(
                "INSERT INTO storage_cleanup (object_key, reason, attempt_count, "
                "next_attempt_at, created_at) VALUES (:key, 'preexisting', 0, "
                "clock_timestamp(), clock_timestamp())"
            ),
            {"key": original_keys[0]},
        )
    result = await reconcile_orphans(
        app.state.sessionmaker,
        storage,
        orphan_grace_seconds=60,
        tmp_grace_seconds=60,
        batch_size=7,
    )
    assert result == {"enqueued": 54, "removed_temps": 45, "failed_temps": 0}
    assert all(not temp_path.exists() for temp_path in temp_paths)
    assert all(storage.path_for(key).exists() for key in original_keys)
    assert (
        fetch_test_scalar(
            test_url,
            MAIN_URL,
            "SELECT count(*) FROM storage_cleanup WHERE reason = 'orphan_reconcile'",
        )
        == 54
    )
    assert fetch_test_scalar(test_url, MAIN_URL, "SELECT count(*) FROM storage_cleanup") == 55
    await app.state.engine.dispose()


async def test_reconcile_orphans_isolates_tmp_delete_errors_with_retry(
    test_url: str,
    tmp_path,
    monkeypatch,
) -> None:
    storage_dir = tmp_path / "storage"
    app = app_for(test_url, OWNER_A, storage_dir=storage_dir)
    storage = Storage(storage_dir)
    storage.ensure_dirs()
    old_time = time.time() - 7200
    failing_key = "originals/" + ("d" * 32)
    good_key = "originals/" + ("e" * 32)
    failing_temp = storage.temp_path_for(failing_key)
    failing_temp.write_bytes(b"stuck temp")
    os.utime(failing_temp, (old_time, old_time))
    good_temp = storage.temp_path_for(good_key)
    good_temp.write_bytes(b"removable temp")
    os.utime(good_temp, (old_time, old_time))
    original_delete = Storage.delete_temp_for_key
    calls = {"failing": 0}

    def flaky_delete(self, key):
        if key == failing_key:
            calls["failing"] += 1
            raise PermissionError(key)
        return original_delete(self, key)

    monkeypatch.setattr(Storage, "delete_temp_for_key", flaky_delete)
    result = await reconcile_orphans(app.state.sessionmaker, storage, 60, 60)
    assert result == {"enqueued": 0, "removed_temps": 1, "failed_temps": 1}
    assert calls["failing"] == 2
    assert failing_temp.exists()
    assert not good_temp.exists()
    await app.state.engine.dispose()


async def test_worker_once_processes_job_when_tmp_delete_denied(
    test_url: str,
    tmp_path,
    monkeypatch,
) -> None:
    storage_dir = tmp_path / "storage"
    app = app_for(test_url, OWNER_A, storage_dir=storage_dir)
    storage = Storage(storage_dir)
    async with asgi_client(app) as client:
        space = await create_workspace(client, "Tmp permission")
        uploaded = await upload_source_file(
            client,
            space["id"],
            filename="doc.txt",
            data=b"Queue survives temp cleanup failure",
            title="Temp permission job",
            idempotency_key="tmp-permission-job",
        )
        assert uploaded.status_code == 202, uploaded.text
        job_id = uploaded.json()["job_id"]
        storage.ensure_dirs()
        old_time = time.time() - 7200
        stuck_key = "originals/" + ("f" * 32)
        stuck_temp = storage.temp_path_for(stuck_key)
        stuck_temp.write_bytes(b"denied temp")
        os.utime(stuck_temp, (old_time, old_time))
        original_delete = Storage.delete_temp_for_key

        def denied_delete(self, key):
            if key == stuck_key:
                raise PermissionError(key)
            return original_delete(self, key)

        monkeypatch.setattr(Storage, "delete_temp_for_key", denied_delete)
        processed = await run_worker_once(app.state.settings)
        assert processed is True
        assert stuck_temp.exists()
        job = (await client.get(f"/api/v1/jobs/{job_id}")).json()
        assert job["stage"] == "ready"
        assert job["error_code"] is None


async def test_worker_once_processes_job_when_storage_entry_unreadable(
    test_url: str,
    tmp_path,
    monkeypatch,
) -> None:
    storage_dir = tmp_path / "storage"
    app = app_for(test_url, OWNER_A, storage_dir=storage_dir)
    storage = Storage(storage_dir)
    async with asgi_client(app) as client:
        space = await create_workspace(client, "Unreadable entry")
        uploaded = await upload_source_file(
            client,
            space["id"],
            filename="doc.txt",
            data=b"Queue survives unreadable storage entry",
            title="Unreadable entry job",
            idempotency_key="unreadable-entry-job",
        )
        assert uploaded.status_code == 202, uploaded.text
        job_id = uploaded.json()["job_id"]
        storage.ensure_dirs()
        old_time = time.time() - 7200
        stuck_key = "originals/" + ("9" * 32)
        stuck_temp = storage.temp_path_for(stuck_key)
        stuck_temp.write_bytes(b"unreadable temp")
        os.utime(stuck_temp, (old_time, old_time))
        original_is_file = Path.is_file

        def denied_is_file(self: Path) -> bool:
            if self.name == stuck_temp.name:
                raise PermissionError(str(self))
            return original_is_file(self)

        monkeypatch.setattr(Path, "is_file", denied_is_file)
        processed = await run_worker_once(app.state.settings)
        assert processed is True
        assert stuck_temp.exists()
        job = (await client.get(f"/api/v1/jobs/{job_id}")).json()
        assert job["stage"] == "ready"
        assert job["error_code"] is None


async def test_parse_internal_error_is_retryable_and_retry_publishes(
    test_url: str,
    tmp_path,
    monkeypatch,
) -> None:
    storage_dir = tmp_path / "storage"
    app = app_for(test_url, OWNER_A, storage_dir=storage_dir)
    storage = Storage(storage_dir)
    async with asgi_client(app) as client:
        space = await create_workspace(client, "Retryable parse error")
        uploaded = await upload_source_file(
            client,
            space["id"],
            filename="doc.txt",
            data=b"Retry after controlled parse read error",
            title="Retryable internal error",
            idempotency_key="retryable-parse-error",
        )
        assert uploaded.status_code == 202, uploaded.text
        job_id = uploaded.json()["job_id"]
        source_id = uploaded.json()["source_id"]
        calls = {"count": 0}

        async def flaky_child(path, file_format, timeout_seconds, cancel_event):
            calls["count"] += 1
            if calls["count"] == 1:
                return ("error", ParsingError("internal_error"))
            return await _run_parse_child(path, file_format, timeout_seconds, cancel_event)

        monkeypatch.setattr("scout.worker._run_parse_child", flaky_child)
        outcomes = await run_worker_steps(app)
        assert outcomes == ["failed"]
        failed = (await client.get(f"/api/v1/jobs/{job_id}")).json()
        assert failed["stage"] == "failed"
        assert failed["error_code"] == "internal_error"
        assert failed["retryable"] is True
        assert failed["attempt"] == 1
        row = await job_row(app, job_id)
        assert row is not None and row.original_key is not None
        original_key = row.original_key
        assert storage.path_for(original_key).exists()
        retried = await client.post(f"/api/v1/jobs/{job_id}/retry")
        assert retried.status_code == 202, retried.text
        assert retried.json()["stage"] == "queued"
        outcomes = await run_worker_steps(app)
        assert outcomes == ["ready"]
        ready = (await client.get(f"/api/v1/jobs/{job_id}")).json()
        assert ready["stage"] == "ready"
        assert ready["attempt"] == 2
        assert calls["count"] == 2
        detail = (await client.get(f"/api/v1/spaces/{space['id']}/sources/{source_id}")).json()
        assert detail["current_content"] == "Retry after controlled parse read error"


async def test_parse_launch_error_is_retryable_and_next_job_publishes(
    test_url: str,
    tmp_path,
    monkeypatch,
) -> None:
    storage_dir = tmp_path / "storage"
    app = app_for(test_url, OWNER_A, storage_dir=storage_dir)
    async with asgi_client(app) as client:
        space = await create_workspace(client, "Parse launch error")
        first = await upload_source_file(
            client,
            space["id"],
            filename="first.txt",
            data=b"First job child launch fails",
            title="Launch fails",
            idempotency_key="launch-error-first",
        )
        second = await upload_source_file(
            client,
            space["id"],
            filename="second.txt",
            data=b"Second job child launches",
            title="Launch succeeds",
            idempotency_key="launch-error-second",
        )
        assert first.status_code == 202, first.text
        assert second.status_code == 202, second.text
        first_job_id = first.json()["job_id"]
        second_job_id = second.json()["job_id"]
        async with app.state.sessionmaker() as session, session.begin():
            await session.execute(
                text(
                    "UPDATE ingestion_jobs SET created_at = created_at - interval '1 hour' "
                    "WHERE id = :id"
                ),
                {"id": UUID(first_job_id)},
            )
        original_exec = asyncio.create_subprocess_exec
        calls = {"count": 0}

        async def flaky_exec(*args, **kwargs):
            calls["count"] += 1
            if calls["count"] == 1:
                raise OSError("simulated spawn failure")
            return await original_exec(*args, **kwargs)

        monkeypatch.setattr(asyncio, "create_subprocess_exec", flaky_exec)
        outcomes = await run_worker_steps(app)
        assert outcomes == ["failed", "ready"]
        failed = (await client.get(f"/api/v1/jobs/{first_job_id}")).json()
        assert failed["stage"] == "failed"
        assert failed["error_code"] == "internal_error"
        assert failed["retryable"] is True
        ready = (await client.get(f"/api/v1/jobs/{second_job_id}")).json()
        assert ready["stage"] == "ready"
        assert calls["count"] == 2
        detail = (
            await client.get(f"/api/v1/spaces/{space['id']}/sources/{second.json()['source_id']}")
        ).json()
        assert detail["current_content"] == "Second job child launches"


async def test_original_read_os_error_fails_job_without_crashing_queue(
    test_url: str,
    tmp_path,
    monkeypatch,
) -> None:
    storage_dir = tmp_path / "storage"
    app = app_for(
        test_url,
        OWNER_A,
        storage_dir=storage_dir,
        job_max_attempts=1,
    )
    async with asgi_client(app) as client:
        space = await create_workspace(client, "Original read error")
        first = await upload_source_file(
            client,
            space["id"],
            filename="first.txt",
            data=b"First original cannot be read",
            title="Unreadable original",
            idempotency_key="read-error-first",
        )
        second = await upload_source_file(
            client,
            space["id"],
            filename="second.txt",
            data=b"Second original is readable",
            title="Readable original",
            idempotency_key="read-error-second",
        )
        assert first.status_code == 202, first.text
        assert second.status_code == 202, second.text
        first_job_id = first.json()["job_id"]
        second_job_id = second.json()["job_id"]
        async with app.state.sessionmaker() as session, session.begin():
            await session.execute(
                text(
                    "UPDATE ingestion_jobs SET created_at = created_at - interval '1 hour' "
                    "WHERE id = :id"
                ),
                {"id": UUID(first_job_id)},
            )
        first_job = await job_row(app, first_job_id)
        assert first_job is not None and first_job.original_key is not None
        failing_key = first_job.original_key
        original_matches = Storage.original_matches

        def failing_matches(self, key, expected_sha256, expected_size):
            if key == failing_key:
                raise PermissionError(key)
            return original_matches(self, key, expected_sha256, expected_size)

        monkeypatch.setattr(Storage, "original_matches", failing_matches)
        outcomes = await run_worker_steps(app)
        assert outcomes == ["failed", "ready"]
        first_payload = (await client.get(f"/api/v1/jobs/{first_job_id}")).json()
        assert first_payload["stage"] == "failed"
        assert first_payload["error_code"] == "internal_error"
        assert first_payload["retryable"] is False
        second_payload = (await client.get(f"/api/v1/jobs/{second_job_id}")).json()
        assert second_payload["stage"] == "ready"
        second_detail = (
            await client.get(f"/api/v1/spaces/{space['id']}/sources/{second.json()['source_id']}")
        ).json()
        assert second_detail["current_version_id"] is not None
        assert second_detail["current_content"] == "Second original is readable"


async def test_forged_checkpoint_page_map_is_rejected_and_reparsed(
    test_url: str,
    tmp_path,
) -> None:
    storage_dir = tmp_path / "storage"
    app = app_for(test_url, OWNER_A, storage_dir=storage_dir)
    data = b"Single page text"
    async with asgi_client(app) as client:
        space = await create_workspace(client, "Forged checkpoint")
        uploaded = await upload_source_file(
            client,
            space["id"],
            filename="doc.txt",
            data=data,
            title="Forged checkpoint job",
            idempotency_key="forged-checkpoint",
        )
        assert uploaded.status_code == 202, uploaded.text
        job_id = uploaded.json()["job_id"]
        source_id = uploaded.json()["source_id"]
        parsed = parse_input("txt", data)
        split = len(parsed.normalized_text) // 2
        forged_map = {
            "schema": "scout-page-map-v1",
            "page_count": 2,
            "pages": [
                {"page": 1, "char_start": 0, "char_end": split},
                {
                    "page": 2,
                    "char_start": split,
                    "char_end": len(parsed.normalized_text),
                },
            ],
        }
        async with app.state.sessionmaker() as session, session.begin():
            job = await session.get(IngestionJob, UUID(job_id))
            assert job is not None and job.original_sha256 is not None
            job.checkpoint = {
                "schema": "scout-checkpoint-v1",
                "parsed": {
                    "parser_rev": parsed.parser_rev,
                    "original_sha256": job.original_sha256,
                    "content_hash": hashlib.sha256(
                        parsed.normalized_text.encode("utf-8")
                    ).hexdigest(),
                    "normalized_text": parsed.normalized_text,
                    "page_map": forged_map,
                    "page_count": 2,
                },
            }
        outcomes = await run_worker_steps(app)
        assert outcomes == ["ready"]
        job_payload = (await client.get(f"/api/v1/jobs/{job_id}")).json()
        assert job_payload["stage"] == "ready"
        assert job_payload["page_count"] == 1
        detail = (await client.get(f"/api/v1/spaces/{space['id']}/sources/{source_id}")).json()
        version = detail["current_version"]
        assert version["page_count"] == 1
        assert version["page_map"]["page_count"] == 1
        assert len(version["page_map"]["pages"]) == 1
        assert detail["current_content"] == parsed.normalized_text


async def test_undefined_commit_verification_and_terminal_cleaned_job(
    test_url: str,
    tmp_path,
) -> None:
    from scout.api.schemas import SourceImportTextRequest
    from scout.ingestion import (
        OPERATION_CREATE_SOURCE,
        _verify_creation_outcome,
        create_source_job_from_text,
    )

    storage_dir = tmp_path / "storage"
    app = app_for(test_url, OWNER_A, storage_dir=storage_dir)
    storage = Storage(storage_dir)
    async with asgi_client(app) as client:
        space = await create_workspace(client, "Commit verification")
        space_id = space["id"]

        class RaisingTransaction:
            def __init__(self, real_transaction, real_session, mode):
                self.real = real_transaction
                self.real_session = real_session
                self.mode = mode
                self.is_active = True

            async def commit(self):
                if self.mode == "after":
                    await self.real.commit()
                    self.is_active = False
                    raise RuntimeError("lost commit acknowledgement")
                if self.mode == "before":
                    raise RuntimeError("commit failed before send")

            async def rollback(self):
                if self.is_active:
                    await self.real.rollback()
                    self.is_active = False

        class FaultSession:
            def __init__(self, real, mode):
                self.real = real
                self.mode = mode

            async def begin(self):
                real_transaction = await self.real.begin()
                return RaisingTransaction(real_transaction, self.real, self.mode)

            def __getattr__(self, name):
                return getattr(self.real, name)

        payload = SourceImportTextRequest(
            kind="vacancy",
            title="Fault job",
            content="Fault content",
        )
        real_session = app.state.sessionmaker()
        fault_session = FaultSession(real_session, "after")
        result = await create_source_job_from_text(
            fault_session,  # type: ignore[arg-type]
            app.state.sessionmaker,
            storage,
            UUID(space_id),
            OWNER_A,
            payload,
            "fault-after-key",
            3,
        )
        await real_session.close()
        assert result.stage == "queued"
        assert result.job_id is not None
        replay = await client.post(
            f"/api/v1/spaces/{space_id}/sources",
            json={"kind": "vacancy", "title": "Fault job", "content": "Fault content"},
            headers={"Idempotency-Key": "fault-after-key"},
        )
        assert replay.status_code == 202
        assert replay.json()["job_id"] == str(result.job_id)
        assert len(list(storage.scan_original_keys())) == 1

        real_second = app.state.sessionmaker()
        second_payload = SourceImportTextRequest(
            kind="note",
            title="Rollback job",
            content="Rollback content",
        )
        with pytest.raises(RuntimeError):
            await create_source_job_from_text(
                FaultSession(real_second, "before"),  # type: ignore[arg-type]
                app.state.sessionmaker,
                storage,
                UUID(space_id),
                OWNER_A,
                second_payload,
                "fault-before-key",
                3,
            )
        await real_second.close()
        assert (
            fetch_test_scalar(
                test_url,
                MAIN_URL,
                "SELECT count(*) FROM ingestion_jobs WHERE dedup_key = '"
                + compute_dedup_key(OWNER_A, UUID(space_id), "create_source", "fault-before-key")
                + "'",
            )
            == 0
        )
        assert len(list(storage.scan_original_keys())) == 1

        await run_worker_steps(app)
        job_row = (await _jobs(app))[0]
        assert job_row.stage == "ready"
        assert job_row.original_key is not None
        result_after_ready, job_after = await _verify_creation_outcome(
            app.state.sessionmaker,
            storage,
            OWNER_A,
            UUID(space_id),
            OPERATION_CREATE_SOURCE,
            job_row.dedup_key,
            job_row.request_hash,
            job_row.original_key,
        )
        assert result_after_ready == "committed"
        assert job_after is not None
        assert job_after.job_id == job_row.id

        terminal_key, _, _ = storage.write_original(b"terminal orphan")
        result_rollback, job_none = await _verify_creation_outcome(
            app.state.sessionmaker,
            storage,
            OWNER_A,
            UUID(space_id),
            OPERATION_CREATE_SOURCE,
            compute_dedup_key(OWNER_A, UUID(space_id), "create_source", "nonexistent"),
            "0" * 64,
            terminal_key,
        )
        assert result_rollback == "rolled_back"
        assert job_none is None

        conflict_status, conflict_job = await _verify_creation_outcome(
            app.state.sessionmaker,
            storage,
            OWNER_A,
            UUID(space_id),
            OPERATION_CREATE_SOURCE,
            job_row.dedup_key,
            "1" * 64,
            job_row.original_key,
        )
        assert conflict_status == "conflict"
        assert conflict_job is None


async def test_corrupt_or_missing_original_after_checkpoint_preserves_previous_version(
    test_url: str,
    tmp_path,
) -> None:
    storage_dir = tmp_path / "storage"
    app = app_for(test_url, OWNER_A, storage_dir=storage_dir)
    storage = Storage(storage_dir)
    async with asgi_client(app) as client:
        space = await create_workspace(client, "Corrupt original")
        source = await import_source(client, space["id"], title="Source", content=TEXT_A)
        uploaded = await upload_version_file(
            client,
            space["id"],
            source["id"],
            filename="checkpoint.pdf",
            data=build_pdf(["Checkpoint text"]),
            idempotency_key="corrupt-original",
        )
        assert uploaded.status_code == 202
        job_id = uploaded.json()["job_id"]
        claimed = await claim_next_job(app.state.sessionmaker, 30)
        assert claimed is not None
        from scout.worker import _save_checkpoint

        parsed = parse_input("pdf", build_pdf(["Checkpoint text"]))
        saved = await _save_checkpoint(
            app.state.sessionmaker,
            UUID(job_id),
            claimed.attempt,
            parsed,
            claimed.original_sha256,
        )
        assert saved is True
        storage.path_for(claimed.original_key).write_bytes(b"tampered bytes")
        outcome = await process_claimed_job(
            app.state.sessionmaker,
            storage,
            app.state.settings,
            claimed,
        )
        assert outcome == "failed"
        job = (await client.get(f"/api/v1/jobs/{job_id}")).json()
        assert job["error_code"] == "original_corrupt"
        assert job["retryable"] is False
        detail = (await client.get(f"/api/v1/spaces/{space['id']}/sources/{source['id']}")).json()
        assert detail["current_version_id"] == source["current_version_id"]
        assert detail["current_content"] == TEXT_A
        assert detail["versions_total"] == 1
        assert job["result_version_id"] is None
        row = [item for item in await _jobs(app) if str(item.id) == job_id][0]
        assert row.original_key is None
        assert row.checkpoint == {}
        cleanup = await cleanup_due_files(app.state.sessionmaker, storage)
        assert cleanup["deleted"] == 1
        assert len(list(storage.scan_original_keys())) == 0

        missing_upload = await upload_version_file(
            client,
            space["id"],
            source["id"],
            filename="missing.txt",
            data=b"Missing original text",
            idempotency_key="missing-original",
        )
        assert missing_upload.status_code == 202
        missing_job_id = missing_upload.json()["job_id"]
        missing_row = [item for item in await _jobs(app) if str(item.id) == missing_job_id][0]
        assert missing_row.original_key is not None
        storage.delete_object(missing_row.original_key)
        outcomes = await run_worker_steps(app)
        assert outcomes == ["failed"]
        missing_job = (await client.get(f"/api/v1/jobs/{missing_job_id}")).json()
        assert missing_job["error_code"] == "original_missing"
        detail2 = (await client.get(f"/api/v1/spaces/{space['id']}/sources/{source['id']}")).json()
        assert detail2["current_version_id"] == source["current_version_id"]
        assert detail2["versions_total"] == 1


async def test_delete_during_parse_discards_worker_result_and_cleanup_removes_file(
    test_url: str,
    tmp_path,
) -> None:
    storage_dir = tmp_path / "storage"
    app = app_for(test_url, OWNER_A, storage_dir=storage_dir)
    storage = Storage(storage_dir)
    async with asgi_client(app) as client:
        space = await create_workspace(client, "Delete during parse")
        uploaded = await upload_source_file(
            client,
            space["id"],
            filename="race.txt",
            data=b"Race during delete content",
            title="Race source",
            idempotency_key="delete-race",
        )
        assert uploaded.status_code == 202
        source_id = uploaded.json()["source_id"]
        job_id = uploaded.json()["job_id"]
        started = asyncio.Event()
        release = asyncio.Event()

        async def slow_runner(job, path):
            started.set()
            await release.wait()
            return parse_input("text", path.read_bytes())

        worker_task = asyncio.create_task(
            process_next_job(
                app.state.sessionmaker,
                storage,
                app.state.settings,
                parse_runner=slow_runner,
            )
        )
        await asyncio.wait_for(started.wait(), timeout=5)
        deleted = await client.delete(f"/api/v1/spaces/{space['id']}/sources/{source_id}")
        assert deleted.status_code == 200
        release.set()
        outcome = await asyncio.wait_for(worker_task, timeout=10)
        assert outcome == "stale"
        job = (await client.get(f"/api/v1/jobs/{job_id}")).json()
        assert job["stage"] == "cancelled"
        assert job["error_code"] == "source_deleted"
        assert (
            fetch_test_scalar(
                test_url,
                MAIN_URL,
                f"SELECT count(*) FROM source_versions WHERE source_id = '{source_id}'",
            )
            == 0
        )
        assert (
            fetch_test_scalar(
                test_url,
                MAIN_URL,
                "SELECT count(*) FROM storage_cleanup WHERE reason = 'source_deleted'",
            )
            == 1
        )
        cleanup = await cleanup_due_files(app.state.sessionmaker, storage)
        assert cleanup["deleted"] == 1
        assert len(list(storage.scan_original_keys())) == 0


async def test_terminal_failed_original_cleaned_job_still_found_by_dedup_key(
    test_url: str,
    tmp_path,
) -> None:
    from scout.ingestion import (
        OPERATION_CREATE_SOURCE,
        _verify_creation_outcome,
        compute_dedup_key,
    )

    storage_dir = tmp_path / "storage"
    storage = Storage(storage_dir)
    app = app_for(test_url, OWNER_A, storage_dir=storage_dir)
    async with asgi_client(app) as client:
        space = await create_workspace(client, "Dedup verification")
        uploaded = await upload_source_file(
            client,
            space["id"],
            filename="bad.pdf",
            data=b"garbage",
            title="Bad",
            idempotency_key="terminal-dedup",
        )
        job_id = uploaded.json()["job_id"]
        row_before = [item for item in await _jobs(app) if str(item.id) == job_id][0]
        original_key = row_before.original_key
        assert original_key is not None
        await run_worker_steps(app)
        row_after = [item for item in await _jobs(app) if str(item.id) == job_id][0]
        assert row_after.original_key is None
        assert row_after.error_code == "invalid_pdf"
        status, job_out = await _verify_creation_outcome(
            app.state.sessionmaker,
            storage,
            OWNER_A,
            UUID(space["id"]),
            OPERATION_CREATE_SOURCE,
            compute_dedup_key(
                OWNER_A,
                UUID(space["id"]),
                OPERATION_CREATE_SOURCE,
                "terminal-dedup",
            ),
            row_before.request_hash,
            original_key,
        )
        assert status == "committed"
        assert job_out is not None
        assert str(job_out.job_id) == job_id
        assert job_out.error_code == "invalid_pdf"


async def test_parse_child_timeout_returns_parse_timeout(tmp_path) -> None:
    path = tmp_path / "doc.txt"
    path.write_bytes(b"text")
    kind, result = await _run_parse_child(
        path,
        "txt",
        0.00001,
        asyncio.Event(),
    )
    assert kind == "error"
    assert isinstance(result, ParsingError)
    assert result.code == "parse_timeout"


async def test_failed_job_terminal_cleanup_when_worker_cleans_original(
    test_url: str,
    tmp_path,
) -> None:
    storage_dir = tmp_path / "storage"
    app = app_for(test_url, OWNER_A, storage_dir=storage_dir)
    async with asgi_client(app) as client:
        space = await create_workspace(client, "Terminal clean")
        uploaded = await upload_source_file(
            client,
            space["id"],
            filename="bad.pdf",
            data=b"garbage",
            title="Bad",
            idempotency_key="terminal-clean",
        )
        job_id = uploaded.json()["job_id"]
        await run_worker_steps(app)
        job = (await client.get(f"/api/v1/jobs/{job_id}")).json()
        assert job["stage"] == "failed"
        assert job["error_code"] == "invalid_pdf"
        row = [item for item in await _jobs(app) if str(item.id) == job_id][0]
        assert row.original_key is None
        assert row.original_sha256 is None
        assert row.original_size is None
        assert row.version_title is None
        assert row.checkpoint == {}
        cleanup = await cleanup_due_files(
            app.state.sessionmaker,
            Storage(storage_dir),
        )
        assert cleanup["deleted"] == 1
        assert len(list(Storage(storage_dir).scan_original_keys())) == 0
