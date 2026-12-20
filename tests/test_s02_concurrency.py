import asyncio
from uuid import uuid4

import pytest
from sqlalchemy.exc import SQLAlchemyError

from scout.corpus.generator import load_corpus
from scout.corpus.ids import DEMO_WORKSPACE_ID
from scout.corpus.text import content_hash, normalize_text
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
    execute_test_sql,
    execute_test_sql_params,
    execute_test_sql_transaction,
    fetch_test_scalar,
)

DEMO_ID = str(DEMO_WORKSPACE_ID)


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
