import asyncio
import time
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.pool import NullPool

from scout.api.routes import list_corpus
from scout.corpus.generator import load_corpus
from scout.corpus.ids import DEMO_WORKSPACE_ID
from scout.corpus.text import content_hash, normalize_text
from scout.seed import _check_database_session, seed_database
from scout.workspaces_service import (
    get_dedup,
    get_dedup_group_sources,
    get_source_detail,
    list_sources,
)
from tests.s02_support import (
    OWNER_A,
    TEXT_A,
    TEXT_B,
    TEXT_C,
    app_for,
    create_workspace,
    import_source,
)
from tests.support import (
    asgi_client,
    assert_safe_test_database,
    execute_test_sql,
    execute_test_sql_params,
    execute_test_sql_transaction,
    fetch_test_scalar,
    sync_database_url,
)

DEMO_ID = str(DEMO_WORKSPACE_ID)


class _PausingSession:
    def __init__(
        self,
        session: Any,
        pause_after_call: int,
        paused: asyncio.Event,
        release: asyncio.Event,
    ) -> None:
        self._session = session
        self._pause_after_call = pause_after_call
        self._paused = paused
        self._release = release
        self.calls = 0

    def begin(self) -> Any:
        return self._session.begin()

    async def execute(self, *args: Any, **kwargs: Any) -> Any:
        result = await self._session.execute(*args, **kwargs)
        self.calls += 1
        if self.calls == self._pause_after_call:
            self._paused.set()
            await self._release.wait()
        return result

    async def get(self, *args: Any, **kwargs: Any) -> Any:
        return await self._session.get(*args, **kwargs)


async def _wait_for_lock_waiters(
    test_url: str,
    main_url: str,
    expected: int,
    timeout: float = 5.0,
) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        count = fetch_test_scalar(
            test_url,
            main_url,
            "SELECT count(*) FROM pg_stat_activity "
            "WHERE datname = current_database() AND wait_event_type = 'Lock'",
        )
        if int(count) >= expected:
            return
        await asyncio.sleep(0.02)
    raise AssertionError(f"Timed out waiting for {expected} lock waiters")


async def test_transaction_isolation_is_read_committed(test_url: str, main_url: str) -> None:
    isolation = fetch_test_scalar(test_url, main_url, "SHOW transaction_isolation")
    assert isolation == "read committed"


async def test_concurrent_exact_copy_imports_use_one_content_row(
    test_url: str,
    main_url: str,
) -> None:
    app = app_for(test_url, OWNER_A)
    async with asgi_client(app) as client:
        space = await create_workspace(client, "Concurrent imports")
        space_id = space["id"]

        async def do_import(index: int) -> dict:
            response = await client.post(
                f"/api/v1/spaces/{space_id}/sources/import-text",
                json={"kind": "vacancy", "title": f"Copy {index}", "content": TEXT_A},
            )
            assert response.status_code == 201, response.text
            return response.json()

        results = await asyncio.gather(*(do_import(i) for i in range(6)))
        assert len({item["id"] for item in results}) == 6
        assert len({item["current_version"]["id"] for item in results}) == 6
        assert len({item["current_version"]["content_hash"] for item in results}) == 1
        assert (
            fetch_test_scalar(
                test_url,
                main_url,
                f"SELECT count(*) FROM contents WHERE workspace_id = '{space_id}'",
            )
            == 1
        )
        assert (
            fetch_test_scalar(
                test_url,
                main_url,
                f"SELECT count(*) FROM sources WHERE workspace_id = '{space_id}'",
            )
            == 6
        )
        dedup = (await client.get(f"/api/v1/spaces/{space_id}/dedup")).json()
        assert dedup["active_sources"] == 6
        assert dedup["active_versions"] == 6
        assert dedup["unique_allowed_vacancy_contents"] == 1
        assert dedup["duplicate_groups_total"] == 1
        group = dedup["duplicate_groups"][0]
        assert group["source_count"] == 6
        assert set(group["source_ids"]) == {item["id"] for item in results}
        assert group["source_ids_truncated"] is False
        with pytest.raises(SQLAlchemyError) as content_unique_exc:
            execute_test_sql_params(
                test_url,
                main_url,
                "INSERT INTO contents (workspace_id, content_hash, normalized_text) "
                "VALUES (CAST(:workspace_id AS uuid), :content_hash, 'Duplicate content row')",
                {
                    "workspace_id": space_id,
                    "content_hash": results[0]["current_version"]["content_hash"],
                },
            )
        assert "pk_contents" in str(content_unique_exc.value)


async def test_concurrent_version_appends_serialize(test_url: str, main_url: str) -> None:
    app = app_for(test_url, OWNER_A)
    async with asgi_client(app) as client:
        space = await create_workspace(client, "Concurrent appends")
        space_id = space["id"]
        source = await import_source(client, space_id, title="Target", content=TEXT_A)
        source_id = source["id"]

        async def do_append(index: int) -> dict:
            response = await client.post(
                f"/api/v1/spaces/{space_id}/sources/{source_id}/versions",
                json={"content": f"Concurrent revision content {index}", "title": "Target"},
            )
            assert response.status_code == 201, response.text
            return response.json()

        results = await asyncio.gather(*(do_append(i) for i in range(4)))
        revisions = sorted(item["current_version"]["revision"] for item in results)
        assert revisions == [2, 3, 4, 5]
        assert len({item["current_version"]["id"] for item in results}) == 4
        final = (await client.get(f"/api/v1/spaces/{space_id}/sources/{source_id}")).json()
        assert final["versions_total"] == 5
        assert final["current_version"]["revision"] == 5
        winner = next(item for item in results if item["current_version"]["revision"] == 5)
        assert final["current_version_id"] == winner["current_version_id"]
        assert final["current_content"] == winner["current_content"]
        assert final["current_content"].startswith("Concurrent revision content ")
        assert (
            fetch_test_scalar(
                test_url,
                main_url,
                f"SELECT count(*) FROM source_versions WHERE source_id = '{source_id}'",
            )
            == 5
        )
        assert (
            fetch_test_scalar(
                test_url,
                main_url,
                f"SELECT count(*) FROM contents WHERE workspace_id = '{space_id}'",
            )
            == 5
        )


async def test_revision_conflict_mapping_and_direct_unique_constraint(
    test_url: str,
    main_url: str,
) -> None:
    app = app_for(test_url, OWNER_A)
    async with asgi_client(app) as client:
        space = await create_workspace(client, "Conflict space")
        space_id = space["id"]
        source = await import_source(client, space_id, title="Target", content=TEXT_A)
        source_id = source["id"]
        versions_url = f"/api/v1/spaces/{space_id}/sources/{source_id}/versions"
        initial_hash = source["current_version"]["content_hash"]

        with pytest.raises(SQLAlchemyError) as unique_exc:
            execute_test_sql_params(
                test_url,
                main_url,
                "INSERT INTO source_versions (id, workspace_id, source_id, content_hash, "
                "revision, title) VALUES (CAST(:id AS uuid), CAST(:workspace_id AS uuid), "
                "CAST(:source_id AS uuid), :content_hash, 1, 'Duplicate revision')",
                {
                    "id": str(uuid4()),
                    "workspace_id": space_id,
                    "source_id": source_id,
                    "content_hash": initial_hash,
                },
            )
        assert "uq_source_versions_source_revision" in str(unique_exc.value)

        execute_test_sql(
            test_url,
            main_url,
            """
            CREATE OR REPLACE FUNCTION test_revision_conflict() RETURNS trigger AS $$
            BEGIN
                IF NEW.title = 'force-revision-conflict' THEN
                    RAISE unique_violation
                        USING CONSTRAINT = 'uq_source_versions_source_revision';
                END IF;
                IF NEW.title = 'force-other-conflict' THEN
                    RAISE unique_violation USING CONSTRAINT = 'other_constraint_name';
                END IF;
                RETURN NEW;
            END;
            $$ LANGUAGE plpgsql;
            """,
        )
        execute_test_sql(
            test_url,
            main_url,
            "CREATE TRIGGER trg_test_revision_conflict BEFORE INSERT ON source_versions "
            "FOR EACH ROW EXECUTE FUNCTION test_revision_conflict()",
        )
        try:
            conflict = await client.post(
                versions_url,
                json={"content": "Conflicting content", "title": "force-revision-conflict"},
            )
            assert conflict.status_code == 409
            body = conflict.json()
            assert body["code"] == "revision_conflict"
            assert body["retryable"] is True
            assert body["request_id"] == conflict.headers["X-Request-ID"]

            other = await client.post(
                versions_url,
                json={"content": "Other conflict content", "title": "force-other-conflict"},
            )
            assert other.status_code == 500
            other_body = other.json()
            assert other_body["code"] == "internal_error"
            assert other_body["message"] == "Internal server error"
            assert other_body["retryable"] is True
        finally:
            execute_test_sql(
                test_url,
                main_url,
                "DROP TRIGGER IF EXISTS trg_test_revision_conflict ON source_versions",
            )
            execute_test_sql(
                test_url,
                main_url,
                "DROP FUNCTION IF EXISTS test_revision_conflict()",
            )

        unchanged = (await client.get(f"/api/v1/spaces/{space_id}/sources/{source_id}")).json()
        assert unchanged["current_version"]["revision"] == 1
        assert unchanged["current_version_id"] == source["current_version_id"]
        assert unchanged["versions_total"] == 1
        assert (
            fetch_test_scalar(
                test_url,
                main_url,
                f"SELECT count(*) FROM contents WHERE workspace_id = '{space_id}'",
            )
            == 1
        )


async def test_concurrent_append_delete_and_archive_races(
    test_url: str,
    main_url: str,
) -> None:
    app = app_for(test_url, OWNER_A)
    async with asgi_client(app) as client:
        space = await create_workspace(client, "Race space")
        space_id = space["id"]

        first = await import_source(client, space_id, title="Delete target", content=TEXT_A)
        append_task = client.post(
            f"/api/v1/spaces/{space_id}/sources/{first['id']}/versions",
            json={"content": "Appended during delete race"},
        )
        delete_task = client.delete(f"/api/v1/spaces/{space_id}/sources/{first['id']}")
        append_response, delete_response = await asyncio.gather(append_task, delete_task)
        assert delete_response.status_code == 200
        assert delete_response.json()["already_deleted"] is False
        assert append_response.status_code in {201, 404}
        if append_response.status_code == 404:
            assert append_response.json()["code"] == "source_deleted"
            assert delete_response.json()["purged_versions"] == 1
        else:
            assert delete_response.json()["purged_versions"] == 2
        assert (
            fetch_test_scalar(
                test_url,
                main_url,
                f"SELECT count(*) FROM source_versions WHERE source_id = '{first['id']}'",
            )
            == 0
        )
        assert (
            fetch_test_scalar(
                test_url,
                main_url,
                f"SELECT count(*) FROM contents WHERE workspace_id = '{space_id}'",
            )
            == 0
        )
        state = fetch_test_scalar(
            test_url,
            main_url,
            f"SELECT deleted_at IS NOT NULL AND current_version_id IS NULL "
            f"FROM sources WHERE id = '{first['id']}'",
        )
        assert state is True

        second = await import_source(client, space_id, title="Archive target", content=TEXT_B)
        append_archive = client.post(
            f"/api/v1/spaces/{space_id}/sources/{second['id']}/versions",
            json={"content": "Appended during archive race"},
        )
        archive_task = client.patch(
            f"/api/v1/spaces/{space_id}/sources/{second['id']}",
            json={"archived": True},
        )
        append_response2, archive_response = await asyncio.gather(append_archive, archive_task)
        assert archive_response.status_code == 200
        assert archive_response.json()["archived_at"] is not None
        assert append_response2.status_code in {201, 409}
        if append_response2.status_code == 409:
            assert append_response2.json()["code"] == "source_archived"
            expected_versions = 1
        else:
            expected_versions = 2
        detail = (await client.get(f"/api/v1/spaces/{space_id}/sources/{second['id']}")).json()
        assert detail["versions_total"] == expected_versions
        assert detail["current_version"]["revision"] == expected_versions
        assert detail["archived_at"] is not None

        third = await import_source(client, space_id, title="Deterministic order", content=TEXT_C)
        await client.delete(f"/api/v1/spaces/{space_id}/sources/{third['id']}")
        after_delete = await client.post(
            f"/api/v1/spaces/{space_id}/sources/{third['id']}/versions",
            json={"content": "Too late"},
        )
        assert after_delete.status_code == 404
        assert after_delete.json()["code"] == "source_deleted"
        assert (
            fetch_test_scalar(
                test_url,
                main_url,
                f"SELECT count(*) FROM source_versions WHERE source_id = '{third['id']}'",
            )
            == 0
        )


async def test_concurrent_delete_shared_copy_and_import_delete_invariants(
    test_url: str,
    main_url: str,
) -> None:
    app = app_for(test_url, OWNER_A)
    async with asgi_client(app) as client:
        space = await create_workspace(client, "Shared content races")
        space_id = space["id"]
        first = await import_source(client, space_id, title="Shared one", content=TEXT_A)
        second = await import_source(client, space_id, title="Shared two", content=TEXT_A)
        responses = await asyncio.gather(
            client.delete(f"/api/v1/spaces/{space_id}/sources/{first['id']}"),
            client.delete(f"/api/v1/spaces/{space_id}/sources/{second['id']}"),
        )
        assert [response.status_code for response in responses] == [200, 200]
        assert sorted(response.json()["purged_versions"] for response in responses) == [1, 1]
        assert sorted(response.json()["purged_contents"] for response in responses) == [0, 1]
        assert (
            fetch_test_scalar(
                test_url,
                main_url,
                f"SELECT count(*) FROM contents WHERE workspace_id = '{space_id}'",
            )
            == 0
        )
        assert (
            fetch_test_scalar(
                test_url,
                main_url,
                f"SELECT count(*) FROM source_versions WHERE workspace_id = '{space_id}'",
            )
            == 0
        )
        assert (
            fetch_test_scalar(
                test_url,
                main_url,
                f"SELECT count(*) FROM sources WHERE workspace_id = '{space_id}' "
                "AND deleted_at IS NOT NULL",
            )
            == 2
        )

        base = await import_source(client, space_id, title="Base", content=TEXT_B)
        delete_response, import_response = await asyncio.gather(
            client.delete(f"/api/v1/sources/{base['id']}"),
            client.post(
                f"/api/v1/spaces/{space_id}/sources/import-text",
                json={"kind": "vacancy", "title": "Imported during delete", "content": TEXT_B},
            ),
        )
        assert delete_response.status_code == 200
        assert import_response.status_code == 201
        imported = import_response.json()
        assert (
            fetch_test_scalar(
                test_url,
                main_url,
                f"SELECT count(*) FROM sources WHERE workspace_id = '{space_id}' "
                "AND deleted_at IS NULL",
            )
            == 1
        )
        assert (
            fetch_test_scalar(
                test_url,
                main_url,
                f"SELECT count(*) FROM source_versions WHERE workspace_id = '{space_id}'",
            )
            == 1
        )
        assert (
            fetch_test_scalar(
                test_url,
                main_url,
                f"SELECT count(*) FROM contents WHERE workspace_id = '{space_id}'",
            )
            == 1
        )
        orphan_contents = fetch_test_scalar(
            test_url,
            main_url,
            f"SELECT count(*) FROM contents c WHERE c.workspace_id = '{space_id}' "
            "AND NOT EXISTS (SELECT 1 FROM source_versions v "
            "WHERE v.workspace_id = c.workspace_id AND v.content_hash = c.content_hash)",
        )
        assert orphan_contents == 0
        detail = (await client.get(f"/api/v1/spaces/{space_id}/sources/{imported['id']}")).json()
        assert detail["current_content"] == normalize_text(TEXT_B)
        assert detail["current_version"]["content_hash"] == content_hash(normalize_text(TEXT_B))


async def test_short_delete_patch_race_clears_concurrent_private_fields(
    test_url: str,
    main_url: str,
) -> None:
    app = app_for(test_url, OWNER_A)
    async with asgi_client(app) as client:
        space = await create_workspace(client, "Patch delete race")
        space_id = space["id"]
        source = await import_source(client, space_id, title="Race target", content=TEXT_A)
        assert source["source_uri"] is None
        assert_safe_test_database(test_url, main_url)
        holder_engine = create_engine(sync_database_url(test_url), poolclass=NullPool)
        holder = holder_engine.connect()
        holder_tx = holder.begin()
        try:
            holder.execute(
                text("SELECT id FROM sources WHERE id = CAST(:id AS uuid) FOR UPDATE"),
                {"id": source["id"]},
            )
            patch_task = asyncio.create_task(
                client.patch(
                    f"/api/v1/spaces/{space_id}/sources/{source['id']}",
                    json={"source_uri": "https://secret.invalid/token-xyz"},
                )
            )
            await _wait_for_lock_waiters(test_url, main_url, 1)
            delete_task = asyncio.create_task(client.delete(f"/api/v1/sources/{source['id']}"))
            await _wait_for_lock_waiters(test_url, main_url, 2)
            holder_tx.rollback()
            patch_response, delete_response = await asyncio.wait_for(
                asyncio.gather(patch_task, delete_task),
                timeout=10,
            )
        finally:
            if holder_tx.is_active:
                holder_tx.rollback()
            holder.close()
            holder_engine.dispose()
        assert patch_response.status_code == 200
        assert patch_response.json()["source_uri"] == "https://secret.invalid/token-xyz"
        assert delete_response.status_code == 200
        assert delete_response.json()["already_deleted"] is False
        assert "token-xyz" not in delete_response.text
        cleared = fetch_test_scalar(
            test_url,
            main_url,
            "SELECT source_uri IS NULL AND title IS NULL AND slug IS NULL "
            "AND current_version_id IS NULL AND archived_at IS NULL "
            "AND deleted_at IS NOT NULL FROM sources "
            f"WHERE id = '{source['id']}'",
        )
        assert cleared is True


async def test_concurrent_short_deletes_return_one_idempotent_result(
    test_url: str,
    main_url: str,
) -> None:
    app = app_for(test_url, OWNER_A)
    async with asgi_client(app) as client:
        space = await create_workspace(client, "Delete delete race")
        space_id = space["id"]
        source = await import_source(client, space_id, title="Delete twice", content=TEXT_A)
        assert_safe_test_database(test_url, main_url)
        holder_engine = create_engine(sync_database_url(test_url), poolclass=NullPool)
        holder = holder_engine.connect()
        holder_tx = holder.begin()
        try:
            holder.execute(
                text("SELECT id FROM workspaces WHERE id = CAST(:id AS uuid) FOR UPDATE"),
                {"id": space_id},
            )
            first_task = asyncio.create_task(client.delete(f"/api/v1/sources/{source['id']}"))
            second_task = asyncio.create_task(client.delete(f"/api/v1/sources/{source['id']}"))
            await _wait_for_lock_waiters(test_url, main_url, 2)
            holder_tx.rollback()
            first_response, second_response = await asyncio.wait_for(
                asyncio.gather(first_task, second_task),
                timeout=10,
            )
        finally:
            if holder_tx.is_active:
                holder_tx.rollback()
            holder.close()
            holder_engine.dispose()
        assert first_response.status_code == 200
        assert second_response.status_code == 200
        bodies = [first_response.json(), second_response.json()]
        assert sorted(body["already_deleted"] for body in bodies) == [False, True]
        assert bodies[0]["deleted_at"] == bodies[1]["deleted_at"]
        real_delete = next(body for body in bodies if not body["already_deleted"])
        repeated_delete = next(body for body in bodies if body["already_deleted"])
        assert real_delete["purged_versions"] == 1
        assert real_delete["purged_contents"] == 1
        assert repeated_delete["purged_versions"] == 0
        assert repeated_delete["purged_contents"] == 0
        assert (
            fetch_test_scalar(
                test_url,
                main_url,
                "SELECT updated_at = deleted_at AND deleted_at IS NOT NULL "
                f"FROM sources WHERE id = '{source['id']}'",
            )
            is True
        )


async def test_nested_source_access_does_not_lock_foreign_workspace_source(
    test_url: str,
    main_url: str,
) -> None:
    app = app_for(test_url, OWNER_A)
    async with asgi_client(app) as client:
        space_a = await create_workspace(client, "Access workspace A")
        space_b = await create_workspace(client, "Access workspace B")
        source_b = await import_source(client, space_b["id"], title="B source", content=TEXT_B)
        assert_safe_test_database(test_url, main_url)
        holder_engine = create_engine(sync_database_url(test_url), poolclass=NullPool)
        holder = holder_engine.connect()
        holder_tx = holder.begin()
        try:
            holder.execute(
                text("SELECT id FROM sources WHERE id = CAST(:id AS uuid) FOR UPDATE"),
                {"id": source_b["id"]},
            )
            patch_response = await asyncio.wait_for(
                client.patch(
                    f"/api/v1/spaces/{space_a['id']}/sources/{source_b['id']}",
                    json={"title": "Should not lock B"},
                ),
                timeout=3,
            )
            detail_response = await asyncio.wait_for(
                client.get(f"/api/v1/spaces/{space_a['id']}/sources/{source_b['id']}"),
                timeout=3,
            )
        finally:
            if holder_tx.is_active:
                holder_tx.rollback()
            holder.close()
            holder_engine.dispose()
        assert patch_response.status_code == 403
        assert patch_response.json()["code"] == "source_not_in_workspace"
        assert detail_response.status_code == 403
        assert detail_response.json()["code"] == "source_not_in_workspace"
        assert (
            fetch_test_scalar(
                test_url,
                main_url,
                f"SELECT title FROM sources WHERE id = '{source_b['id']}'",
            )
            == "B source"
        )


async def test_dedup_uses_consistent_snapshot_under_concurrent_delete(
    test_url: str,
) -> None:
    app = app_for(test_url, OWNER_A)
    async with asgi_client(app) as client:
        space = await create_workspace(client, "Snapshot dedup")
        space_id = space["id"]
        first = await import_source(client, space_id, title="Snapshot A", content=TEXT_A)
        duplicate = await import_source(client, space_id, title="Snapshot A copy", content=TEXT_A)
        paused = asyncio.Event()
        release = asyncio.Event()
        real_session = app.state.sessionmaker()
        wrapper = _PausingSession(real_session, 3, paused, release)

        async def run_dedup() -> Any:
            try:
                return await get_dedup(wrapper, UUID(space_id), OWNER_A, 50, 0)
            finally:
                await real_session.close()

        task = asyncio.create_task(run_dedup())
        try:
            await asyncio.wait_for(paused.wait(), timeout=5)
            deleted = await client.delete(f"/api/v1/sources/{duplicate['id']}")
            assert deleted.status_code == 200
            release.set()
            result = await asyncio.wait_for(task, timeout=5)
        finally:
            release.set()
            if not task.done():
                task.cancel()
        assert result.active_sources == 2
        assert result.active_versions == 2
        assert result.unique_allowed_content_hashes == 1
        assert result.unique_allowed_vacancy_contents == 1
        assert result.duplicate_groups_total == 1
        assert result.pagination.total == 1
        assert len(result.duplicate_groups) == 1
        assert result.duplicate_groups[0].source_count == 2
        assert set(result.duplicate_groups[0].source_ids) == {
            UUID(first["id"]),
            UUID(duplicate["id"]),
        }


async def test_dedup_group_sources_uses_consistent_snapshot_under_concurrent_delete(
    test_url: str,
) -> None:
    app = app_for(test_url, OWNER_A)
    async with asgi_client(app) as client:
        space = await create_workspace(client, "Snapshot group sources")
        space_id = space["id"]
        first = await import_source(client, space_id, title="Group A", content=TEXT_B)
        duplicate = await import_source(client, space_id, title="Group A copy", content=TEXT_B)
        content_hash_value = first["current_version"]["content_hash"]
        paused = asyncio.Event()
        release = asyncio.Event()
        real_session = app.state.sessionmaker()
        wrapper = _PausingSession(real_session, 3, paused, release)

        async def run_group_sources() -> Any:
            try:
                return await get_dedup_group_sources(
                    wrapper,
                    UUID(space_id),
                    OWNER_A,
                    "vacancy",
                    content_hash_value,
                    50,
                    0,
                )
            finally:
                await real_session.close()

        task = asyncio.create_task(run_group_sources())
        try:
            await asyncio.wait_for(paused.wait(), timeout=5)
            deleted = await client.delete(f"/api/v1/sources/{duplicate['id']}")
            assert deleted.status_code == 200
            release.set()
            result = await asyncio.wait_for(task, timeout=5)
        finally:
            release.set()
            if not task.done():
                task.cancel()
        assert result.total == 2
        assert result.pagination.total == 2
        assert set(result.items) == {UUID(first["id"]), UUID(duplicate["id"])}


async def test_source_list_uses_consistent_snapshot_under_concurrent_delete(
    test_url: str,
) -> None:
    app = app_for(test_url, OWNER_A)
    async with asgi_client(app) as client:
        space = await create_workspace(client, "Snapshot source list")
        space_id = space["id"]
        source = await import_source(client, space_id, title="List target", content=TEXT_A)
        paused = asyncio.Event()
        release = asyncio.Event()
        real_session = app.state.sessionmaker()
        wrapper = _PausingSession(real_session, 3, paused, release)

        async def run_list() -> Any:
            try:
                return await list_sources(
                    wrapper,
                    UUID(space_id),
                    OWNER_A,
                    None,
                    False,
                    False,
                    50,
                    0,
                )
            finally:
                await real_session.close()

        task = asyncio.create_task(run_list())
        try:
            await asyncio.wait_for(paused.wait(), timeout=5)
            deleted = await client.delete(f"/api/v1/sources/{source['id']}")
            assert deleted.status_code == 200
            release.set()
            result = await asyncio.wait_for(task, timeout=5)
        finally:
            release.set()
            if not task.done():
                task.cancel()
        assert result.pagination.total == 1
        assert len(result.items) == 1
        assert result.items[0].id == UUID(source["id"])
        assert result.items[0].deleted_at is None
        assert result.items[0].current_version_id == UUID(source["current_version_id"])


async def test_source_detail_uses_consistent_snapshot_under_concurrent_delete(
    test_url: str,
) -> None:
    app = app_for(test_url, OWNER_A)
    async with asgi_client(app) as client:
        space = await create_workspace(client, "Snapshot source detail")
        space_id = space["id"]
        source = await import_source(client, space_id, title="Detail target", content=TEXT_A)
        paused = asyncio.Event()
        release = asyncio.Event()
        real_session = app.state.sessionmaker()
        wrapper = _PausingSession(real_session, 3, paused, release)

        async def run_detail() -> Any:
            try:
                return await get_source_detail(
                    wrapper,
                    UUID(space_id),
                    UUID(source["id"]),
                    OWNER_A,
                    50,
                    0,
                )
            finally:
                await real_session.close()

        task = asyncio.create_task(run_detail())
        try:
            await asyncio.wait_for(paused.wait(), timeout=5)
            deleted = await client.delete(f"/api/v1/sources/{source['id']}")
            assert deleted.status_code == 200
            release.set()
            result = await asyncio.wait_for(task, timeout=5)
        finally:
            release.set()
            if not task.done():
                task.cancel()
        assert result.deleted_at is None
        assert result.current_version is not None
        assert result.current_version.id == UUID(source["current_version_id"])
        assert result.current_content == normalize_text(TEXT_A)
        assert result.versions_total == 1
        assert len(result.versions) == 1


async def test_demo_corpus_list_uses_single_snapshot_during_concurrent_first_seed(
    test_url: str,
) -> None:
    app = app_for(test_url, OWNER_A)
    paused = asyncio.Event()
    release = asyncio.Event()
    real_session = app.state.sessionmaker()
    wrapper = _PausingSession(real_session, 2, paused, release)

    async def run_list() -> Any:
        try:
            return await list_corpus(
                app.state.settings,
                wrapper,
                kind=None,
                source_id=None,
                limit=50,
                offset=0,
            )
        finally:
            await real_session.close()

    task = asyncio.create_task(run_list())
    try:
        await asyncio.wait_for(paused.wait(), timeout=5)
        seeded = await seed_database(test_url)
        assert seeded["ok"] is True
        assert seeded["inserted"] == 45
        release.set()
        result = await asyncio.wait_for(task, timeout=5)
    finally:
        release.set()
        if not task.done():
            task.cancel()
        await app.state.engine.dispose()
    assert result.seeded is False
    assert result.integrity == "empty"
    assert result.items == []
    assert result.pagination.total == 0


async def test_seed_check_uses_single_snapshot_during_concurrent_first_seed(
    test_url: str,
) -> None:
    app = app_for(test_url, OWNER_A)
    paused = asyncio.Event()
    release = asyncio.Event()
    real_session = app.state.sessionmaker()
    wrapper = _PausingSession(real_session, 2, paused, release)
    expected = load_corpus()

    async def run_check() -> Any:
        try:
            return await _check_database_session(wrapper, expected)
        finally:
            await real_session.close()

    task = asyncio.create_task(run_check())
    try:
        await asyncio.wait_for(paused.wait(), timeout=5)
        seeded = await seed_database(test_url)
        assert seeded["ok"] is True
        assert seeded["inserted"] == 45
        release.set()
        result = await asyncio.wait_for(task, timeout=5)
    finally:
        release.set()
        if not task.done():
            task.cancel()
        await app.state.engine.dispose()
    assert result["ok"] is False
    assert result["integrity"] == "empty"
    assert result["counts"]["total"] == 0


async def test_trigger_delete_guards_with_flags_set(seeded_url: str, main_url: str) -> None:
    app = app_for(seeded_url, OWNER_A)
    async with asgi_client(app) as client:
        space = await create_workspace(client, "Trigger space")
        space_id = space["id"]
        source = await import_source(client, space_id, title="Personal", content=TEXT_B)
        second_version = await client.post(
            f"/api/v1/spaces/{space_id}/sources/{source['id']}/versions",
            json={"content": "Personal second version"},
        )
        assert second_version.status_code == 201
        detail = second_version.json()
        historical_id = next(
            version["id"] for version in detail["versions"] if version["revision"] == 1
        )
        current_hash = detail["current_version"]["content_hash"]

    with pytest.raises(SQLAlchemyError) as active_version_exc:
        execute_test_sql_transaction(
            seeded_url,
            main_url,
            [
                ("SELECT set_config('scout.allow_version_delete', 'on', true)", None),
                (
                    "SELECT set_config('scout.cleanup_source_id', :source_id, true)",
                    {"source_id": source["id"]},
                ),
                (
                    "DELETE FROM source_versions WHERE id = CAST(:version_id AS uuid)",
                    {"version_id": historical_id},
                ),
            ],
        )
    assert "personal source cleanup" in str(active_version_exc.value).lower()
    assert (
        fetch_test_scalar(
            seeded_url,
            main_url,
            f"SELECT count(*) FROM source_versions WHERE id = '{historical_id}'",
        )
        == 1
    )

    demo_note = next(
        doc for doc in load_corpus() if doc.slug == "note-target-role" and doc.revision == 1
    )
    with pytest.raises(SQLAlchemyError) as demo_version_exc:
        execute_test_sql_transaction(
            seeded_url,
            main_url,
            [
                ("SELECT set_config('scout.allow_version_delete', 'on', true)", None),
                (
                    "SELECT set_config('scout.cleanup_source_id', :source_id, true)",
                    {"source_id": str(demo_note.source_id)},
                ),
                (
                    "DELETE FROM source_versions WHERE id = CAST(:version_id AS uuid)",
                    {"version_id": str(demo_note.id)},
                ),
            ],
        )
    assert "personal source cleanup" in str(demo_version_exc.value).lower()
    assert (
        fetch_test_scalar(
            seeded_url,
            main_url,
            f"SELECT count(*) FROM source_versions WHERE id = '{demo_note.id}'",
        )
        == 1
    )

    demo_content_hash = uuid4().hex + uuid4().hex
    execute_test_sql_params(
        seeded_url,
        main_url,
        "INSERT INTO contents (workspace_id, content_hash, normalized_text) "
        "VALUES (CAST(:workspace_id AS uuid), :content_hash, 'Unreferenced demo content')",
        {"workspace_id": DEMO_ID, "content_hash": demo_content_hash},
    )
    with pytest.raises(SQLAlchemyError) as demo_content_exc:
        execute_test_sql_transaction(
            seeded_url,
            main_url,
            [
                ("SELECT set_config('scout.allow_content_delete', 'on', true)", None),
                (
                    "DELETE FROM contents WHERE workspace_id = CAST(:workspace_id AS uuid) "
                    "AND content_hash = :content_hash",
                    {"workspace_id": DEMO_ID, "content_hash": demo_content_hash},
                ),
            ],
        )
    assert "demo contents cannot be deleted" in str(demo_content_exc.value).lower()
    assert (
        fetch_test_scalar(
            seeded_url,
            main_url,
            f"SELECT count(*) FROM contents WHERE workspace_id = '{DEMO_ID}' "
            f"AND content_hash = '{demo_content_hash}'",
        )
        == 1
    )

    with pytest.raises(SQLAlchemyError) as referenced_content_exc:
        execute_test_sql_transaction(
            seeded_url,
            main_url,
            [
                ("SELECT set_config('scout.allow_content_delete', 'on', true)", None),
                (
                    "DELETE FROM contents WHERE workspace_id = CAST(:workspace_id AS uuid) "
                    "AND content_hash = :content_hash",
                    {"workspace_id": space_id, "content_hash": current_hash},
                ),
            ],
        )
    assert "referenced contents cannot be deleted" in str(referenced_content_exc.value).lower()
    assert (
        fetch_test_scalar(
            seeded_url,
            main_url,
            f"SELECT count(*) FROM contents WHERE workspace_id = '{space_id}' "
            f"AND content_hash = '{current_hash}'",
        )
        == 1
    )

    with pytest.raises(SQLAlchemyError) as mismatch_exc:
        execute_test_sql_transaction(
            seeded_url,
            main_url,
            [
                ("SELECT set_config('scout.allow_version_delete', 'on', true)", None),
                (
                    "SELECT set_config('scout.cleanup_source_id', :source_id, true)",
                    {"source_id": str(uuid4())},
                ),
                (
                    "DELETE FROM source_versions WHERE id = CAST(:version_id AS uuid)",
                    {"version_id": historical_id},
                ),
            ],
        )
    assert "cleanup source does not match" in str(mismatch_exc.value).lower()
    assert (
        fetch_test_scalar(
            seeded_url,
            main_url,
            f"SELECT count(*) FROM source_versions WHERE id = '{historical_id}'",
        )
        == 1
    )

    app2 = app_for(seeded_url, OWNER_A)
    async with asgi_client(app2) as client2:
        controlled_delete = await client2.delete(
            f"/api/v1/spaces/{space_id}/sources/{source['id']}"
        )
    assert controlled_delete.status_code == 200
    assert controlled_delete.json()["purged_versions"] == 2
    assert controlled_delete.json()["purged_contents"] == 2
