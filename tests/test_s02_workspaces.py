import json
from uuid import UUID, uuid4

import pytest
from sqlalchemy.exc import SQLAlchemyError

from scout.corpus.generator import load_corpus
from scout.corpus.ids import DEMO_WORKSPACE_ID
from tests.s02_support import OWNER_A, OWNER_B, TEXT_A, app_for, create_workspace, import_source
from tests.support import (
    asgi_client,
    execute_test_sql,
    execute_test_sql_params,
    fetch_test_scalar,
)

DEMO_ID = str(DEMO_WORKSPACE_ID)


async def test_workspace_create_list_get_random_ids_and_validation(test_url: str) -> None:
    app = app_for(test_url)
    async with asgi_client(app) as client:
        first = await create_workspace(client, "Job search", "career_intelligence")
        second = await create_workspace(client, "Custom research", "custom")
        assert UUID(first["id"]).version == 4
        assert UUID(second["id"]).version == 4
        assert first["id"] != second["id"]
        assert first["title"] == "Job search"
        assert first["template"] == "career_intelligence"
        assert second["template"] == "custom"
        assert first["created_at"].endswith("Z")
        assert first["updated_at"].endswith("Z")
        assert "owner_id" not in first

        listed = await client.get("/api/v1/spaces", params={"limit": 1, "offset": 0})
        assert listed.status_code == 200
        assert listed.json()["pagination"] == {"limit": 1, "offset": 0, "total": 2}
        assert len(listed.json()["items"]) == 1
        page_two = await client.get("/api/v1/spaces", params={"limit": 1, "offset": 1})
        assert len(page_two.json()["items"]) == 1
        assert {listed.json()["items"][0]["id"], page_two.json()["items"][0]["id"]} == {
            first["id"],
            second["id"],
        }

        got = await client.get(f"/api/v1/spaces/{first['id']}")
        assert got.status_code == 200
        assert got.json() == first

        sentinel = "SENTINEL_TITLE_ECHO_123"
        private_key = "SENTINEL_PRIVATE_KEY_NAME_123"
        bad_bodies = [
            {"title": "   "},
            {"title": "x" * 201},
            {"title": "ok", "template": "demo"},
            {"title": "ok", "owner_id": sentinel},
            {"title": "bad\x00title"},
            {"title": "ok", "unexpected": sentinel},
            {private_key: "value", "title": "ok"},
        ]
        for body in bad_bodies:
            response = await client.post("/api/v1/spaces", json=body)
            assert response.status_code == 422, body
            assert response.json()["code"] == "validation_error"
            assert response.json()["request_id"] == response.headers["X-Request-ID"]
            assert sentinel not in response.text
            assert private_key not in response.text
            assert "body" not in response.json()
            assert all("input" not in detail for detail in response.json()["details"])

        bad_limits = [{"limit": "0"}, {"limit": "101"}, {"offset": "-1"}, {"limit": "abc"}]
        for params in bad_limits:
            response = await client.get("/api/v1/spaces", params=params)
            assert response.status_code == 422
            assert response.json()["code"] == "validation_error"

        missing = await client.get(f"/api/v1/spaces/{uuid4()}")
        assert missing.status_code == 404
        assert missing.json()["code"] == "workspace_not_found"

        invalid_uuid = await client.get("/api/v1/spaces/not-a-uuid")
        assert invalid_uuid.status_code == 422
        assert invalid_uuid.json()["code"] == "validation_error"

        wrong_method = await client.put(f"/api/v1/spaces/{first['id']}", json={"title": "x"})
        assert wrong_method.status_code == 405
        assert wrong_method.json()["code"] == "method_not_allowed"


async def test_disconnect_during_body_read_skips_mutation(
    test_url: str,
    main_url: str,
) -> None:
    app = app_for(test_url, OWNER_A)
    body = json.dumps({"title": "Disconnected workspace"}).encode("utf-8")
    sent: list[dict[str, object]] = []
    queue: list[dict[str, object]] = [
        {"type": "http.request", "body": body, "more_body": True},
        {"type": "http.disconnect"},
    ]

    async def receive() -> dict[str, object]:
        return queue.pop(0)

    async def send(message: dict[str, object]) -> None:
        sent.append(message)

    scope: dict[str, object] = {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": "2.3"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": "/api/v1/spaces",
        "raw_path": b"/api/v1/spaces",
        "query_string": b"",
        "root_path": "",
        "headers": [
            (b"content-type", b"application/json"),
            (b"content-length", str(len(body)).encode("ascii")),
        ],
        "client": ("127.0.0.1", 50000),
        "server": ("127.0.0.1", 80),
    }
    try:
        await app(scope, receive, send)
    finally:
        await app.state.engine.dispose()
    assert sent == []
    assert (
        fetch_test_scalar(
            test_url,
            main_url,
            "SELECT count(*) FROM workspaces WHERE template <> 'demo'",
        )
        == 0
    )


async def test_owner_isolation_between_app_instances(
    test_url: str,
    main_url: str,
) -> None:
    app_a = app_for(test_url, OWNER_A)
    app_b = app_for(test_url, OWNER_B)
    async with asgi_client(app_a) as client_a:
        space = await create_workspace(client_a, "Owner A space")
        source = await import_source(client_a, space["id"], content=TEXT_A)
        space_id = space["id"]
        source_id = source["id"]

        sentinel = "SENTINEL_OWNER_ID_555"
        rejected = await client_a.post(
            "/api/v1/spaces",
            json={"title": "Owned", "owner_id": sentinel},
        )
        assert rejected.status_code == 422
        assert sentinel not in rejected.text

        with_header = await client_a.post(
            "/api/v1/spaces",
            json={"title": "Header ignored"},
            headers={"X-Owner-Id": str(OWNER_B)},
        )
        assert with_header.status_code == 201
        header_space_id = with_header.json()["id"]
        assert fetch_test_scalar(
            test_url,
            main_url,
            f"SELECT owner_id::text FROM workspaces WHERE id = '{space_id}'",
        ) == str(OWNER_A)
        assert fetch_test_scalar(
            test_url,
            main_url,
            f"SELECT owner_id::text FROM workspaces WHERE id = '{header_space_id}'",
        ) == str(OWNER_A)

    async with asgi_client(app_b) as client_b:
        listed = await client_b.get("/api/v1/spaces")
        assert listed.status_code == 200
        assert listed.json()["items"] == []
        assert listed.json()["pagination"]["total"] == 0

        calls = [
            client_b.get(f"/api/v1/spaces/{space_id}"),
            client_b.get(f"/api/v1/spaces/{space_id}/sources"),
            client_b.get(f"/api/v1/spaces/{space_id}/sources/{source_id}"),
            client_b.post(
                f"/api/v1/spaces/{space_id}/sources/import-text",
                json={"kind": "vacancy", "title": "Leak", "content": "Secret text"},
            ),
            client_b.patch(
                f"/api/v1/spaces/{space_id}/sources/{source_id}",
                json={"title": "Hacked"},
            ),
            client_b.post(
                f"/api/v1/spaces/{space_id}/sources/{source_id}/versions",
                json={"content": "Hacked version"},
            ),
            client_b.delete(f"/api/v1/spaces/{space_id}/sources/{source_id}"),
            client_b.delete(f"/api/v1/sources/{source_id}"),
            client_b.get(f"/api/v1/spaces/{space_id}/dedup"),
        ]
        for call in calls:
            response = await call
            assert response.status_code == 404
            assert response.json()["code"] in {"workspace_not_found", "source_not_found"}

    async with asgi_client(app_a) as client_a2:
        still = await client_a2.get(f"/api/v1/spaces/{space_id}/sources/{source_id}")
        assert still.status_code == 200
        assert still.json()["title"] == "Synthetic vacancy"
        assert still.json()["versions_total"] == 1
        assert fetch_test_scalar(test_url, main_url, "SELECT count(*) FROM source_versions") == 1


async def test_cross_workspace_source_reference_rejected(
    test_url: str,
    main_url: str,
) -> None:
    app = app_for(test_url, OWNER_A)
    async with asgi_client(app) as client:
        space_a = await create_workspace(client, "Space A")
        space_b = await create_workspace(client, "Space B")
        source_b = await import_source(client, space_b["id"], content=TEXT_A)
        source_id = source_b["id"]

        denied_calls = [
            client.get(f"/api/v1/spaces/{space_a['id']}/sources/{source_id}"),
            client.patch(
                f"/api/v1/spaces/{space_a['id']}/sources/{source_id}",
                json={"title": "Changed"},
            ),
            client.post(
                f"/api/v1/spaces/{space_a['id']}/sources/{source_id}/versions",
                json={"content": "Changed content"},
            ),
            client.delete(f"/api/v1/spaces/{space_a['id']}/sources/{source_id}"),
        ]
        for call in denied_calls:
            response = await call
            assert response.status_code == 403
            assert response.json()["code"] == "source_not_in_workspace"
            assert response.json()["retryable"] is False

        listed_a = await client.get(f"/api/v1/spaces/{space_a['id']}/sources")
        assert listed_a.json()["items"] == []
        dedup_a = await client.get(f"/api/v1/spaces/{space_a['id']}/dedup")
        assert dedup_a.json()["active_sources"] == 0
        assert dedup_a.json()["unique_allowed_vacancy_contents"] == 0

        still_b = await client.get(f"/api/v1/spaces/{space_b['id']}/sources/{source_id}")
        assert still_b.status_code == 200
        assert still_b.json()["title"] == "Synthetic vacancy"
        assert still_b.json()["versions_total"] == 1
        assert fetch_test_scalar(test_url, main_url, "SELECT count(*) FROM source_versions") == 1
        assert (
            fetch_test_scalar(
                test_url,
                main_url,
                f"SELECT deleted_at IS NULL FROM sources WHERE id = '{source_id}'",
            )
            is True
        )


async def test_demo_workspace_is_read_only_in_personal_api(
    seeded_url: str,
    main_url: str,
) -> None:
    app = app_for(seeded_url, OWNER_A)
    demo_source = next(doc for doc in load_corpus() if doc.slug == "vacancy-control-a")
    async with asgi_client(app) as client:
        listing = await client.get("/api/v1/spaces")
        assert listing.json()["items"] == []

        sentinel = "SENTINEL_DEMO_BODY_777"
        refused_calls = [
            client.get(f"/api/v1/spaces/{DEMO_ID}"),
            client.get(f"/api/v1/spaces/{DEMO_ID}/sources"),
            client.get(f"/api/v1/spaces/{DEMO_ID}/sources/{demo_source.source_id}"),
            client.post(
                f"/api/v1/spaces/{DEMO_ID}/sources/import-text",
                json={"kind": "vacancy", "title": "Hack", "content": sentinel},
            ),
            client.patch(
                f"/api/v1/spaces/{DEMO_ID}/sources/{demo_source.source_id}",
                json={"title": "Hack"},
            ),
            client.post(
                f"/api/v1/spaces/{DEMO_ID}/sources/{demo_source.source_id}/versions",
                json={"content": sentinel},
            ),
            client.delete(f"/api/v1/spaces/{DEMO_ID}/sources/{demo_source.source_id}"),
            client.delete(f"/api/v1/sources/{demo_source.source_id}"),
            client.get(f"/api/v1/spaces/{DEMO_ID}/dedup"),
        ]
        for call in refused_calls:
            response = await call
            assert response.status_code == 403
            assert response.json()["code"] == "demo_workspace_read_only"
            assert sentinel not in response.text

    from scout.seed import check_database

    check = await check_database(seeded_url)
    assert check["ok"] is True
    assert check["integrity"] == "ok"
    meta = fetch_test_scalar(
        seeded_url,
        main_url,
        f"SELECT count(*) FROM source_versions WHERE workspace_id = '{DEMO_ID}'",
    )
    assert meta == 45


async def test_demo_workspace_is_protected_for_any_configured_owner(
    seeded_url: str,
) -> None:
    app = app_for(seeded_url, OWNER_B)
    demo_source = next(doc for doc in load_corpus() if doc.slug == "vacancy-control-a")
    sentinel = "SENTINEL_OTHER_OWNER_DEMO_888"
    async with asgi_client(app) as client:
        listing = await client.get("/api/v1/spaces")
        assert listing.status_code == 200
        assert listing.json()["items"] == []
        calls = [
            client.get(f"/api/v1/spaces/{DEMO_ID}"),
            client.get(f"/api/v1/spaces/{DEMO_ID}/sources"),
            client.get(f"/api/v1/spaces/{DEMO_ID}/sources/{demo_source.source_id}"),
            client.post(
                f"/api/v1/spaces/{DEMO_ID}/sources/import-text",
                json={"kind": "vacancy", "title": "Hack", "content": sentinel},
            ),
            client.patch(
                f"/api/v1/spaces/{DEMO_ID}/sources/{demo_source.source_id}",
                json={"title": "Hack"},
            ),
            client.post(
                f"/api/v1/spaces/{DEMO_ID}/sources/{demo_source.source_id}/versions",
                json={"content": sentinel},
            ),
            client.delete(f"/api/v1/spaces/{DEMO_ID}/sources/{demo_source.source_id}"),
            client.delete(f"/api/v1/sources/{demo_source.source_id}"),
            client.get(f"/api/v1/spaces/{DEMO_ID}/dedup"),
        ]
        for call in calls:
            response = await call
            assert response.status_code == 403
            assert response.json()["code"] == "demo_workspace_read_only"
            assert sentinel not in response.text

    from scout.seed import check_database

    check = await check_database(seeded_url)
    assert check["ok"] is True
    assert check["integrity"] == "ok"


async def test_demo_workspace_protection_survives_corrupted_template(
    seeded_url: str,
    main_url: str,
) -> None:
    execute_test_sql(
        seeded_url,
        main_url,
        "ALTER TABLE workspaces DROP CONSTRAINT ck_workspaces_demo_template_binding",
    )
    try:
        execute_test_sql(
            seeded_url,
            main_url,
            f"UPDATE workspaces SET template = 'custom' WHERE id = '{DEMO_ID}'",
        )
        app = app_for(seeded_url, OWNER_A)
        async with asgi_client(app) as client:
            listing = await client.get("/api/v1/spaces")
            assert listing.status_code == 200
            assert listing.json()["items"] == []
            assert listing.json()["pagination"]["total"] == 0
            denied = await client.get(f"/api/v1/spaces/{DEMO_ID}")
            assert denied.status_code == 403
            assert denied.json()["code"] == "demo_workspace_read_only"
            denied_import = await client.post(
                f"/api/v1/spaces/{DEMO_ID}/sources/import-text",
                json={"kind": "vacancy", "title": "Hack", "content": "Hack"},
            )
            assert denied_import.status_code == 403
            meta = await client.get("/api/v1/meta")
            assert meta.status_code == 200
            assert meta.json()["corpus"]["integrity"] == "mismatch"
    finally:
        execute_test_sql(
            seeded_url,
            main_url,
            "TRUNCATE TABLE source_versions, sources, contents, workspaces CASCADE",
        )
        execute_test_sql(
            seeded_url,
            main_url,
            "ALTER TABLE workspaces ADD CONSTRAINT ck_workspaces_demo_template_binding CHECK ("
            f"(id = '{DEMO_ID}' AND template = 'demo') OR "
            f"(id <> '{DEMO_ID}' AND template IN ('career_intelligence', 'custom')))",
        )


async def test_db_constraints_reject_cross_workspace_and_foreign_links(
    test_url: str,
    main_url: str,
) -> None:
    app = app_for(test_url, OWNER_A)
    async with asgi_client(app) as client:
        space_a = await create_workspace(client, "DB A")
        space_b = await create_workspace(client, "DB B")
        source_a1 = await import_source(client, space_a["id"], content=TEXT_A)
        source_a2 = await import_source(client, space_a["id"], content=TEXT_A + "\nSecond")
        source_b = await import_source(client, space_b["id"], content=TEXT_A + "\nOnly B")

    with pytest.raises(SQLAlchemyError) as same_workspace_exc:
        execute_test_sql_params(
            test_url,
            main_url,
            "UPDATE sources SET current_version_id = CAST(:version_id AS uuid) "
            "WHERE id = CAST(:source_id AS uuid)",
            {"version_id": source_a2["current_version_id"], "source_id": source_a1["id"]},
        )
    assert "fk_sources_current_version_same_source" in str(same_workspace_exc.value)

    with pytest.raises(SQLAlchemyError) as cross_workspace_current_exc:
        execute_test_sql_params(
            test_url,
            main_url,
            "UPDATE sources SET current_version_id = CAST(:version_id AS uuid) "
            "WHERE id = CAST(:source_id AS uuid)",
            {"version_id": source_b["current_version_id"], "source_id": source_a1["id"]},
        )
    assert "fk_sources_current_version_same_source" in str(cross_workspace_current_exc.value)

    with pytest.raises(SQLAlchemyError) as owner_mismatch_exc:
        execute_test_sql_params(
            test_url,
            main_url,
            "INSERT INTO sources (id, workspace_id, owner_id, kind, title) VALUES "
            "(CAST(:id AS uuid), CAST(:workspace_id AS uuid), CAST(:owner_id AS uuid), "
            "'note', 'Foreign owner')",
            {
                "id": str(uuid4()),
                "workspace_id": space_a["id"],
                "owner_id": str(OWNER_B),
            },
        )
    assert "fk_sources_workspace_owner" in str(owner_mismatch_exc.value)

    with pytest.raises(SQLAlchemyError) as content_fk_exc:
        execute_test_sql_params(
            test_url,
            main_url,
            "INSERT INTO source_versions (id, workspace_id, source_id, content_hash, "
            "revision, title) VALUES (CAST(:id AS uuid), CAST(:workspace_id AS uuid), "
            "CAST(:source_id AS uuid), :content_hash, 2, 'Cross content')",
            {
                "id": str(uuid4()),
                "workspace_id": space_a["id"],
                "source_id": source_a1["id"],
                "content_hash": source_b["current_version"]["content_hash"],
            },
        )
    assert "fk_source_versions_content_same_workspace" in str(content_fk_exc.value)

    with pytest.raises(SQLAlchemyError) as source_fk_exc:
        execute_test_sql_params(
            test_url,
            main_url,
            "INSERT INTO source_versions (id, workspace_id, source_id, content_hash, "
            "revision, title) VALUES (CAST(:id AS uuid), CAST(:workspace_id AS uuid), "
            "CAST(:source_id AS uuid), :content_hash, 3, 'Cross source')",
            {
                "id": str(uuid4()),
                "workspace_id": space_a["id"],
                "source_id": source_b["id"],
                "content_hash": source_a1["current_version"]["content_hash"],
            },
        )
    assert "fk_source_versions_source_same_workspace" in str(source_fk_exc.value)

    with pytest.raises(SQLAlchemyError) as owner_update_exc:
        execute_test_sql_params(
            test_url,
            main_url,
            "UPDATE sources SET owner_id = CAST(:owner_id AS uuid) WHERE id = CAST(:id AS uuid)",
            {"owner_id": str(OWNER_B), "id": source_a1["id"]},
        )
    assert "fk_sources_workspace_owner" in str(owner_update_exc.value)

    assert fetch_test_scalar(
        test_url,
        main_url,
        f"SELECT owner_id::text FROM sources WHERE id = '{source_a1['id']}'",
    ) == str(OWNER_A)
    assert (
        fetch_test_scalar(
            test_url,
            main_url,
            f"SELECT current_version_id::text FROM sources WHERE id = '{source_a1['id']}'",
        )
        == source_a1["current_version_id"]
    )
