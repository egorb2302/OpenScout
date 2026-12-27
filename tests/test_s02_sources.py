import json
from uuid import UUID, uuid4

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
from tests.support import asgi_client, execute_test_sql_params, fetch_test_scalar

LONG_SENTINEL = "SENTINEL_SOURCE_SECRET_12345"


async def test_updated_order_and_filtering_before_pagination(test_url: str) -> None:
    async with asgi_client(app_for(test_url, OWNER_A)) as client:
        space = await create_workspace(client, "Ordering")
        url = f"/api/v1/spaces/{space['id']}/sources"
        first = await import_source(client, space["id"], content=TEXT_A)
        second = await import_source(client, space["id"], content=TEXT_B)
        target = f"{url}/{first['id']}"
        assert (await client.patch(target, json={"excluded": True})).status_code == 200
        for order, expected in (("asc", [second, first]), ("desc", [first, second])):
            for offset, source in enumerate(expected):
                result = await client.get(
                    url, params={"updated_order": order, "limit": 1, "offset": offset}
                )
                assert result.json()["items"][0]["id"] == source["id"]
        visible = await client.get(url, params={"hide_excluded": True, "limit": 1})
        assert visible.json()["pagination"]["total"] == 1
        assert visible.json()["items"][0]["id"] == second["id"]
        assert (await client.patch(target, json={"archived": True})).status_code == 200
        archived = await client.get(url, params={"archived_only": True})
        assert [item["id"] for item in archived.json()["items"]] == [first["id"]]


async def test_import_detail_list_filters_and_provenance(test_url: str) -> None:
    app = app_for(test_url, OWNER_A)
    async with asgi_client(app) as client:
        space = await create_workspace(client, "Import space")
        raw_content = "  First line.  \r\n\r\nSecond line.   \r\n"
        source = await import_source(
            client,
            space["id"],
            kind="vacancy",
            title="  Backend role  ",
            content=raw_content,
            source_uri="https://example.invalid/jobs/1",
            metadata={"language": "en", "tags": ["backend"], "score": 2},
        )
        assert UUID(source["id"]).version == 4
        assert UUID(source["current_version"]["id"]).version == 4
        assert source["workspace_id"] == space["id"]
        assert source["kind"] == "vacancy"
        assert source["title"] == "Backend role"
        assert source["source_uri"] == "https://example.invalid/jobs/1"
        assert source["slug"] is None
        assert source["excluded"] is False
        assert source["archived_at"] is None
        assert source["deleted_at"] is None
        assert source["current_version_id"] == source["current_version"]["id"]
        version = source["current_version"]
        assert version["revision"] == 1
        assert version["title"] == "Backend role"
        assert version["content_hash"] == content_hash(normalize_text(raw_content))
        assert version["parser_rev"] == "plain-v1"
        assert version["metadata"] == {"language": "en", "tags": ["backend"], "score": 2}
        assert version["corpus_revision"] is None
        assert version["synthetic"] is False
        assert version["origin"] == "user"
        assert source["current_content"] == "First line.\n\nSecond line."
        assert source["versions_total"] == 1
        assert len(source["versions"]) == 1
        assert source["created_at"].endswith("Z")
        assert source["updated_at"].endswith("Z")
        assert "owner_id" not in source

        resume = await import_source(
            client,
            space["id"],
            kind="resume",
            title="Resume",
            content="Resume text",
        )
        listed = await client.get(f"/api/v1/spaces/{space['id']}/sources")
        assert listed.status_code == 200
        assert listed.json()["pagination"] == {"limit": 50, "offset": 0, "total": 2}
        assert {item["id"] for item in listed.json()["items"]} == {source["id"], resume["id"]}
        vacancy_only = await client.get(
            f"/api/v1/spaces/{space['id']}/sources", params={"kind": "vacancy"}
        )
        assert [item["id"] for item in vacancy_only.json()["items"]] == [source["id"]]
        resume_only = await client.get(
            f"/api/v1/spaces/{space['id']}/sources", params={"kind": "resume"}
        )
        assert [item["id"] for item in resume_only.json()["items"]] == [resume["id"]]
        paged = await client.get(
            f"/api/v1/spaces/{space['id']}/sources", params={"limit": 1, "offset": 1}
        )
        assert paged.json()["pagination"] == {"limit": 1, "offset": 1, "total": 2}
        assert len(paged.json()["items"]) == 1

        detail = await client.get(f"/api/v1/spaces/{space['id']}/sources/{source['id']}")
        assert detail.status_code == 200
        assert detail.json() == source
        missing = await client.get(f"/api/v1/spaces/{space['id']}/sources/{uuid4()}")
        assert missing.status_code == 404
        assert missing.json()["code"] == "source_not_found"


async def test_import_validation_limits_body_size_and_echo(
    test_url: str,
    main_url: str,
) -> None:
    app = app_for(test_url, OWNER_A)
    async with asgi_client(app) as client:
        space = await create_workspace(client, "Limits space")
        sentinel = "SENTINEL_VALIDATION_ECHO_999"
        private_key = "SENTINEL_PRIVATE_KEY_NAME_456"
        base_url = f"/api/v1/spaces/{space['id']}/sources/import-text"
        bad_metadata_depth: dict = {"level": 1}
        for _ in range(2, 8):
            bad_metadata_depth = {"child": bad_metadata_depth}
        bad_bodies = [
            {"kind": "unknown", "title": "T", "content": "Body"},
            {"kind": "vacancy", "title": "   ", "content": "Body"},
            {"kind": "vacancy", "title": "T", "content": "   "},
            {"kind": "vacancy", "title": "T" * 501, "content": "Body"},
            {"kind": "vacancy", "title": "T", "content": "x" * 600_001},
            {"kind": "vacancy", "title": "T", "content": "x" * 300_001},
            {"kind": "vacancy", "title": "T", "content": "Body", "source_uri": "   "},
            {"kind": "vacancy", "title": "T", "content": "Body", "source_uri": "u" * 2049},
            {"kind": "vacancy", "title": "T", "content": "Body", "metadata": {"score": 1.5}},
            {"kind": "vacancy", "title": "T", "content": "Body", "metadata": bad_metadata_depth},
            {
                "kind": "vacancy",
                "title": "T",
                "content": "Body",
                "metadata": {"blob": "m" * 16_385},
            },
            {"kind": "vacancy", "title": "T", "content": "bad\x00body"},
            {"kind": "vacancy", "title": f"bad\x00{sentinel}", "content": "Body"},
            {
                "kind": "vacancy",
                "title": "T",
                "content": "Body",
                "owner_id": sentinel,
            },
            {"kind": "vacancy", "title": "T", "content": "Body", "unexpected": sentinel},
            {"kind": "vacancy", "title": "T", "content": "Body", private_key: "x"},
        ]
        for body in bad_bodies:
            response = await client.post(base_url, json=body)
            assert response.status_code == 422, body
            payload = response.json()
            assert payload["code"] == "validation_error"
            assert payload["retryable"] is False
            assert payload["request_id"] == response.headers["X-Request-ID"]
            assert sentinel not in response.text
            assert private_key not in response.text
            assert "input" not in payload
            assert all(set(detail) == {"loc", "type", "msg"} for detail in payload["details"])

        surrogate_body = json.dumps(
            {"kind": "vacancy", "title": "T", "content": "bad \ud800"}
        ).encode("utf-8")
        surrogate_response = await client.post(
            base_url,
            content=surrogate_body,
            headers={"Content-Type": "application/json"},
        )
        assert surrogate_response.status_code == 422
        assert surrogate_response.json()["code"] == "validation_error"

        huge_body = b'{"kind":"vacancy","title":"T","content":"' + b"a" * 2_000_100 + b'"}'
        too_large = await client.post(
            base_url,
            content=huge_body,
            headers={"Content-Type": "application/json"},
        )
        assert too_large.status_code == 413
        payload = too_large.json()
        assert payload["code"] == "payload_too_large"
        assert payload["retryable"] is False
        assert payload["request_id"] == too_large.headers["X-Request-ID"]
        assert len(too_large.content) < 2000

        assert (
            fetch_test_scalar(
                test_url,
                main_url,
                f"SELECT count(*) FROM sources WHERE workspace_id = '{space['id']}'",
            )
            == 0
        )


async def test_versions_append_atomicity_pagination_and_archive(
    test_url: str,
    main_url: str,
) -> None:
    app = app_for(test_url, OWNER_A)
    async with asgi_client(app) as client:
        space = await create_workspace(client, "Versions space")
        source = await import_source(
            client,
            space["id"],
            title="Original title",
            content="Version one",
        )
        source_id = source["id"]
        versions_url = f"/api/v1/spaces/{space['id']}/sources/{source_id}/versions"

        appended = await client.post(versions_url, json={"content": "Version two"})
        assert appended.status_code == 201
        detail2 = appended.json()
        assert detail2["current_version"]["revision"] == 2
        assert detail2["current_version"]["title"] == "Original title"
        assert detail2["current_content"] == "Version two"
        assert detail2["versions_total"] == 2
        assert detail2["current_version_id"] == detail2["current_version"]["id"]
        old_version_id = source["current_version_id"]
        assert old_version_id in {v["id"] for v in detail2["versions"]}

        third = await client.post(
            versions_url,
            json={"content": "Version one", "title": "Revision three"},
        )
        assert third.status_code == 201
        detail3 = third.json()
        assert detail3["current_version"]["revision"] == 3
        assert detail3["current_version"]["title"] == "Revision three"
        assert detail3["current_content"] == "Version one"
        assert detail3["versions_total"] == 3
        assert (
            fetch_test_scalar(
                test_url,
                main_url,
                f"SELECT count(*) FROM contents WHERE workspace_id = '{space['id']}'",
            )
            == 2
        )
        assert (
            fetch_test_scalar(
                test_url,
                main_url,
                f"SELECT count(*) FROM source_versions WHERE source_id = '{source_id}'",
            )
            == 3
        )

        paged = await client.get(
            f"/api/v1/spaces/{space['id']}/sources/{source_id}",
            params={"versions_limit": 2, "versions_offset": 1},
        )
        assert paged.status_code == 200
        assert [v["revision"] for v in paged.json()["versions"]] == [2, 1]
        assert paged.json()["versions_total"] == 3
        for params in (
            {"versions_limit": 0},
            {"versions_limit": 101},
            {"versions_offset": -1},
        ):
            bad = await client.get(
                f"/api/v1/spaces/{space['id']}/sources/{source_id}",
                params=params,
            )
            assert bad.status_code == 422

        for bad_payload in (
            {"content": "   "},
            {"content": "x" * 600_001},
            {"content": "Valid", "owner_id": "SENTINEL"},
            {"content": "Valid", "revision": 99},
        ):
            bad_append = await client.post(versions_url, json=bad_payload)
            assert bad_append.status_code == 422
            assert "SENTINEL" not in bad_append.text
        unchanged = await client.get(f"/api/v1/spaces/{space['id']}/sources/{source_id}")
        assert unchanged.json()["current_version"]["revision"] == 3
        assert unchanged.json()["versions_total"] == 3

        patch_url = f"/api/v1/spaces/{space['id']}/sources/{source_id}"
        archived = await client.patch(patch_url, json={"archived": True})
        assert archived.status_code == 200
        assert archived.json()["archived_at"].endswith("Z")
        default_list = await client.get(f"/api/v1/spaces/{space['id']}/sources")
        assert default_list.json()["items"] == []
        archived_list = await client.get(
            f"/api/v1/spaces/{space['id']}/sources",
            params={"include_archived": "true"},
        )
        assert [item["id"] for item in archived_list.json()["items"]] == [source_id]
        arch_append = await client.post(versions_url, json={"content": "Should fail"})
        assert arch_append.status_code == 409
        assert arch_append.json()["code"] == "source_archived"
        assert (
            fetch_test_scalar(
                test_url,
                main_url,
                f"SELECT count(*) FROM source_versions WHERE source_id = '{source_id}'",
            )
            == 3
        )
        restored = await client.patch(patch_url, json={"archived": False})
        assert restored.json()["archived_at"] is None
        fourth = await client.post(versions_url, json={"content": "Version four"})
        assert fourth.status_code == 201
        assert fourth.json()["current_version"]["revision"] == 4

        patched = await client.patch(
            patch_url,
            json={"title": "Renamed", "source_uri": "https://example.invalid/x"},
        )
        assert patched.status_code == 200
        assert patched.json()["title"] == "Renamed"
        assert patched.json()["source_uri"] == "https://example.invalid/x"
        cleared = await client.patch(patch_url, json={"source_uri": None, "excluded": True})
        assert cleared.json()["source_uri"] is None
        assert cleared.json()["excluded"] is True
        for bad_patch in (
            {},
            {"title": None},
            {"excluded": None},
            {"archived": None},
            {"title": "   "},
            {"owner_id": "SENTINEL"},
        ):
            bad_response = await client.patch(patch_url, json=bad_patch)
            assert bad_response.status_code == 422
            assert "SENTINEL" not in bad_response.text


async def test_dedup_current_versions_only_and_filters(
    test_url: str,
    main_url: str,
) -> None:
    app = app_for(test_url, OWNER_A)
    async with asgi_client(app) as client:
        space = await create_workspace(client, "Dedup space")
        space_id = space["id"]
        a = await import_source(client, space_id, title="A", content=TEXT_A)
        b = await import_source(client, space_id, title="B", content=TEXT_B)
        await import_source(client, space_id, title="C", content=TEXT_C)
        a_copy = await import_source(client, space_id, title="A copy", content=TEXT_A)
        dedup_url = f"/api/v1/spaces/{space_id}/dedup"

        first = await client.get(dedup_url)
        assert first.status_code == 200
        body = first.json()
        assert body["workspace_id"] == space_id
        assert body["active_sources"] == 4
        assert body["active_versions"] == 4
        assert body["unique_allowed_content_hashes"] == 3
        assert body["unique_allowed_vacancy_contents"] == 3
        assert body["duplicate_groups_total"] == 1
        hash_a = a["current_version"]["content_hash"]
        assert body["pagination"] == {"limit": 50, "offset": 0, "total": 1}
        group = body["duplicate_groups"][0]
        assert group["kind"] == "vacancy"
        assert group["content_hash"] == hash_a
        assert group["source_count"] == 2
        assert group["source_ids"] == sorted([a["id"], a_copy["id"]])
        assert group["source_ids_truncated"] is False

        a_extra = await import_source(client, space_id, title="A extra", content=TEXT_A)
        second = await client.get(dedup_url)
        assert second.json()["active_sources"] == 5
        assert second.json()["unique_allowed_vacancy_contents"] == 3
        group2 = second.json()["duplicate_groups"][0]
        assert group2["source_count"] == 3
        assert set(group2["source_ids"]) == {a["id"], a_copy["id"], a_extra["id"]}

        append = await client.post(
            f"/api/v1/spaces/{space_id}/sources/{a['id']}/versions",
            json={"content": TEXT_B, "title": "A"},
        )
        assert append.status_code == 201
        after_edit = await client.get(dedup_url)
        body_edit = after_edit.json()
        assert body_edit["active_sources"] == 5
        assert body_edit["active_versions"] == 5
        assert body_edit["unique_allowed_vacancy_contents"] == 3
        assert body_edit["duplicate_groups_total"] == 2
        hash_b = b["current_version"]["content_hash"]
        groups = {(g["kind"], g["content_hash"]): g for g in body_edit["duplicate_groups"]}
        assert set(groups[("vacancy", hash_a)]["source_ids"]) == {a_copy["id"], a_extra["id"]}
        assert a["id"] not in groups[("vacancy", hash_a)]["source_ids"]
        assert set(groups[("vacancy", hash_b)]["source_ids"]) == {a["id"], b["id"]}

        revert = await client.post(
            f"/api/v1/spaces/{space_id}/sources/{a['id']}/versions",
            json={"content": TEXT_A, "title": "A"},
        )
        assert revert.status_code == 201
        after_revert = await client.get(dedup_url)
        body_revert = after_revert.json()
        assert body_revert["unique_allowed_vacancy_contents"] == 3
        assert body_revert["duplicate_groups_total"] == 1
        group_revert = body_revert["duplicate_groups"][0]
        assert group_revert["content_hash"] == hash_a
        assert group_revert["source_count"] == 3
        assert set(group_revert["source_ids"]) == {a["id"], a_copy["id"], a_extra["id"]}
        assert (
            fetch_test_scalar(
                test_url,
                main_url,
                f"SELECT count(*) FROM contents WHERE workspace_id = '{space_id}'",
            )
            == 3
        )

        await client.patch(
            f"/api/v1/spaces/{space_id}/sources/{b['id']}",
            json={"excluded": True},
        )
        excluded = await client.get(dedup_url)
        assert excluded.json()["active_sources"] == 4
        assert excluded.json()["unique_allowed_vacancy_contents"] == 2
        assert excluded.json()["duplicate_groups_total"] == 1
        await client.patch(
            f"/api/v1/spaces/{space_id}/sources/{b['id']}",
            json={"excluded": False},
        )

        await client.patch(
            f"/api/v1/spaces/{space_id}/sources/{a_copy['id']}",
            json={"excluded": True, "archived": True},
        )
        archived = await client.get(dedup_url)
        archived_body = archived.json()
        assert archived_body["active_sources"] == 4
        assert archived_body["unique_allowed_vacancy_contents"] == 3
        archived_group = archived_body["duplicate_groups"][0]
        assert archived_group["source_count"] == 2
        assert set(archived_group["source_ids"]) == {a["id"], a_extra["id"]}
        unarchived = await client.patch(
            f"/api/v1/spaces/{space_id}/sources/{a_copy['id']}",
            json={"archived": False},
        )
        assert unarchived.json()["archived_at"] is None
        assert unarchived.json()["excluded"] is True


async def test_dedup_kinds_normalization_and_workspace_scope(
    test_url: str,
    main_url: str,
) -> None:
    app = app_for(test_url, OWNER_A)
    async with asgi_client(app) as client:
        space1 = await create_workspace(client, "Scope 1")
        space2 = await create_workspace(client, "Scope 2")
        raw_variant = "Café\r\nline  "
        normalized_variant = "Cafe\u0301\nline"
        vacancy = await import_source(
            client,
            space1["id"],
            kind="vacancy",
            title="Variant one",
            content=raw_variant,
        )
        note = await import_source(
            client,
            space1["id"],
            kind="note",
            title="Variant note",
            content=normalized_variant,
        )
        assert vacancy["current_version"]["content_hash"] == note["current_version"]["content_hash"]
        assert vacancy["current_content"] == "Café\nline"
        first_dedup = await client.get(f"/api/v1/spaces/{space1['id']}/dedup")
        assert first_dedup.json()["active_sources"] == 2
        assert first_dedup.json()["unique_allowed_content_hashes"] == 1
        assert first_dedup.json()["unique_allowed_vacancy_contents"] == 1
        assert first_dedup.json()["duplicate_groups_total"] == 0
        assert first_dedup.json()["duplicate_groups"] == []

        vacancy2 = await import_source(
            client,
            space1["id"],
            kind="vacancy",
            title="Variant two",
            content="Café\nline",
        )
        second_dedup = await client.get(f"/api/v1/spaces/{space1['id']}/dedup")
        assert second_dedup.json()["active_sources"] == 3
        assert second_dedup.json()["unique_allowed_content_hashes"] == 1
        assert second_dedup.json()["unique_allowed_vacancy_contents"] == 1
        assert second_dedup.json()["duplicate_groups_total"] == 1
        group = second_dedup.json()["duplicate_groups"][0]
        assert group["kind"] == "vacancy"
        assert group["source_count"] == 2
        assert set(group["source_ids"]) == {vacancy["id"], vacancy2["id"]}

        other_space_vacancy = await import_source(
            client,
            space2["id"],
            kind="vacancy",
            title="Other space",
            content="Café\nline",
        )
        scope2 = await client.get(f"/api/v1/spaces/{space2['id']}/dedup")
        assert scope2.json()["active_sources"] == 1
        assert scope2.json()["unique_allowed_vacancy_contents"] == 1
        assert scope2.json()["duplicate_groups_total"] == 0
        hash_variant = vacancy["current_version"]["content_hash"]
        group_sources = await client.get(
            f"/api/v1/spaces/{space1['id']}/dedup/groups/{hash_variant}/sources",
            params={"kind": "vacancy"},
        )
        assert group_sources.status_code == 200
        assert set(group_sources.json()["items"]) == {vacancy["id"], vacancy2["id"]}
        assert other_space_vacancy["id"] not in group_sources.json()["items"]
        other_group = await client.get(
            f"/api/v1/spaces/{space2['id']}/dedup/groups/{hash_variant}/sources",
            params={"kind": "vacancy"},
        )
        assert other_group.status_code == 404
        assert other_group.json()["code"] == "dedup_group_not_found"
        assert fetch_test_scalar(test_url, main_url, "SELECT count(*) FROM contents") == 2


async def test_dedup_pagination_truncation_and_group_sources(
    test_url: str,
    main_url: str,
) -> None:
    app = app_for(test_url, OWNER_A)
    async with asgi_client(app) as client:
        space = await create_workspace(client, "Bulk space")
        space2 = await create_workspace(client, "Empty space")
        space_id = space["id"]
        bulk_text = "Bulk exact copy content.\n"
        bulk_hash = content_hash(normalize_text(bulk_text))
        bulk_ids = []
        for index in range(52):
            created = await import_source(
                client,
                space_id,
                title=f"Bulk {index}",
                content=bulk_text,
            )
            bulk_ids.append(created["id"])

        second_text = "Second duplicated vacancy.\n"
        second_hash = content_hash(normalize_text(second_text))
        second_b = await import_source(client, space_id, title="Second B", content=second_text)
        await import_source(client, space_id, title="Second C", content=second_text)

        note_text = "Duplicated note content.\n"
        note_hash = content_hash(normalize_text(note_text))
        await import_source(client, space_id, kind="note", title="Note 1", content=note_text)
        await import_source(client, space_id, kind="note", title="Note 2", content=note_text)

        expected_groups = sorted(
            [
                ("note", note_hash),
                ("vacancy", bulk_hash),
                ("vacancy", second_hash),
            ]
        )
        seen = []
        for offset in (0, 1, 2):
            page = await client.get(
                f"/api/v1/spaces/{space_id}/dedup",
                params={"groups_limit": 1, "groups_offset": offset},
            )
            assert page.status_code == 200
            payload = page.json()
            assert payload["active_sources"] == 56
            assert payload["active_versions"] == 56
            assert payload["unique_allowed_content_hashes"] == 3
            assert payload["unique_allowed_vacancy_contents"] == 2
            assert payload["duplicate_groups_total"] == 3
            assert payload["pagination"] == {"limit": 1, "offset": offset, "total": 3}
            assert len(payload["duplicate_groups"]) == 1
            seen.append(
                (
                    payload["duplicate_groups"][0]["kind"],
                    payload["duplicate_groups"][0]["content_hash"],
                )
            )
        assert seen == expected_groups
        beyond = await client.get(
            f"/api/v1/spaces/{space_id}/dedup",
            params={"groups_limit": 1, "groups_offset": 3},
        )
        assert beyond.json()["duplicate_groups"] == []
        assert beyond.json()["duplicate_groups_total"] == 3

        bulk_page = await client.get(
            f"/api/v1/spaces/{space_id}/dedup",
            params={"groups_limit": 100, "groups_offset": 0},
        )
        bulk_body = bulk_page.json()
        bulk_group = next(
            g for g in bulk_body["duplicate_groups"] if g["content_hash"] == bulk_hash
        )
        assert bulk_group["source_count"] == 52
        assert len(bulk_group["source_ids"]) == 50
        assert bulk_group["source_ids"] == sorted(bulk_group["source_ids"])
        assert bulk_group["source_ids_truncated"] is True
        second_group = next(
            g for g in bulk_body["duplicate_groups"] if g["content_hash"] == second_hash
        )
        assert second_group["source_count"] == 2
        assert len(second_group["source_ids"]) == 2
        assert second_group["source_ids_truncated"] is False
        assert second_b["id"] in second_group["source_ids"]
        assert set(bulk_group["source_ids"]).issubset(set(bulk_ids))

        sources_url = f"/api/v1/spaces/{space_id}/dedup/groups/{bulk_hash}/sources"
        first_page = await client.get(sources_url, params={"kind": "vacancy", "limit": 10})
        assert first_page.status_code == 200
        assert first_page.json()["total"] == 52
        assert len(first_page.json()["items"]) == 10
        assert first_page.json()["pagination"] == {"limit": 10, "offset": 0, "total": 52}
        tail_page = await client.get(
            sources_url,
            params={"kind": "vacancy", "limit": 10, "offset": 50},
        )
        assert tail_page.json()["total"] == 52
        assert len(tail_page.json()["items"]) == 2
        all_ids = set(first_page.json()["items"])
        cursor = 10
        while cursor < 52:
            page = await client.get(
                sources_url,
                params={"kind": "vacancy", "limit": 10, "offset": cursor},
            )
            all_ids.update(page.json()["items"])
            cursor += 10
        assert all_ids == set(bulk_ids)

        wrong_kind = await client.get(sources_url, params={"kind": "note"})
        assert wrong_kind.status_code == 404
        assert wrong_kind.json()["code"] == "dedup_group_not_found"
        unknown_hash = await client.get(
            f"/api/v1/spaces/{space_id}/dedup/groups/{uuid4().hex * 2}/sources",
            params={"kind": "vacancy"},
        )
        assert unknown_hash.status_code == 404
        assert unknown_hash.json()["code"] == "dedup_group_not_found"
        bad_hash = await client.get(
            f"/api/v1/spaces/{space_id}/dedup/groups/abc/sources",
            params={"kind": "vacancy"},
        )
        assert bad_hash.status_code == 422
        bad_kind = await client.get(sources_url, params={"kind": "bad"})
        assert bad_kind.status_code == 422
        for params in (
            {"kind": "vacancy", "limit": 0},
            {"kind": "vacancy", "limit": 101},
            {"kind": "vacancy", "offset": -1},
        ):
            invalid = await client.get(sources_url, params=params)
            assert invalid.status_code == 422
        other_workspace = await client.get(
            f"/api/v1/spaces/{space2['id']}/dedup/groups/{bulk_hash}/sources",
            params={"kind": "vacancy"},
        )
        assert other_workspace.status_code == 404
        assert other_workspace.json()["code"] == "dedup_group_not_found"
        assert (
            fetch_test_scalar(
                test_url,
                main_url,
                f"SELECT count(*) FROM source_versions WHERE workspace_id = '{space_id}'",
            )
            == 56
        )


async def test_delete_tombstone_purge_and_repeat(test_url: str, main_url: str) -> None:
    app = app_for(test_url, OWNER_A)
    async with asgi_client(app) as client:
        space = await create_workspace(client, "Delete space")
        space_id = space["id"]
        a1 = await import_source(
            client,
            space_id,
            title=LONG_SENTINEL,
            content=TEXT_A,
            source_uri="https://secret.invalid/token-abc",
            metadata={"private": LONG_SENTINEL},
        )
        a2 = await import_source(client, space_id, title="A2", content=TEXT_A)
        b = await import_source(client, space_id, title="B", content=TEXT_B)
        assert (
            fetch_test_scalar(
                test_url,
                main_url,
                f"SELECT count(*) FROM contents WHERE workspace_id = '{space_id}'",
            )
            == 2
        )

        delete_a1 = await client.delete(f"/api/v1/spaces/{space_id}/sources/{a1['id']}")
        assert delete_a1.status_code == 200
        assert delete_a1.json()["source_id"] == a1["id"]
        assert delete_a1.json()["already_deleted"] is False
        assert delete_a1.json()["purged_versions"] == 1
        assert delete_a1.json()["purged_contents"] == 0
        assert delete_a1.json()["deleted_at"].endswith("Z")
        assert LONG_SENTINEL not in delete_a1.text
        assert "token-abc" not in delete_a1.text
        assert (
            fetch_test_scalar(
                test_url,
                main_url,
                f"SELECT count(*) FROM contents WHERE workspace_id = '{space_id}'",
            )
            == 2
        )

        history = await client.get(
            f"/api/v1/spaces/{space_id}/sources",
            params={"include_deleted": "true"},
        )
        assert history.status_code == 200
        assert history.json()["pagination"]["total"] == 3
        tombstones = [item for item in history.json()["items"] if item["deleted_at"] is not None]
        assert len(tombstones) == 1
        tombstone = tombstones[0]
        assert tombstone["id"] == a1["id"]
        assert tombstone["kind"] == "vacancy"
        assert tombstone["title"] is None
        assert tombstone["source_uri"] is None
        assert tombstone["slug"] is None
        assert tombstone["current_version_id"] is None
        assert tombstone["current_version"] is None
        assert tombstone["excluded"] is True
        assert tombstone["archived_at"] is None
        assert tombstone["created_at"].endswith("Z")
        assert tombstone["updated_at"].endswith("Z")
        assert LONG_SENTINEL not in history.text
        assert "token-abc" not in history.text
        assert TEXT_A not in history.text

        default_list = await client.get(f"/api/v1/spaces/{space_id}/sources")
        assert default_list.json()["pagination"]["total"] == 2
        assert a1["id"] not in {item["id"] for item in default_list.json()["items"]}

        detail_deleted = await client.get(f"/api/v1/spaces/{space_id}/sources/{a1['id']}")
        assert detail_deleted.status_code == 404
        assert detail_deleted.json()["code"] == "source_deleted"
        patch_deleted = await client.patch(
            f"/api/v1/spaces/{space_id}/sources/{a1['id']}",
            json={"title": "Revive"},
        )
        assert patch_deleted.status_code == 404
        assert patch_deleted.json()["code"] == "source_deleted"
        version_deleted = await client.post(
            f"/api/v1/spaces/{space_id}/sources/{a1['id']}/versions",
            json={"content": "Revive"},
        )
        assert version_deleted.status_code == 404
        assert version_deleted.json()["code"] == "source_deleted"

        delete_again = await client.delete(f"/api/v1/spaces/{space_id}/sources/{a1['id']}")
        assert delete_again.status_code == 200
        assert delete_again.json()["already_deleted"] is True
        assert delete_again.json()["purged_versions"] == 0
        assert delete_again.json()["purged_contents"] == 0

        delete_a2 = await client.delete(f"/api/v1/sources/{a2['id']}")
        assert delete_a2.status_code == 200
        assert delete_a2.json()["purged_versions"] == 1
        assert delete_a2.json()["purged_contents"] == 1
        assert (
            fetch_test_scalar(
                test_url,
                main_url,
                f"SELECT count(*) FROM contents WHERE workspace_id = '{space_id}'",
            )
            == 1
        )

        delete_b = await client.delete(f"/api/v1/sources/{b['id']}")
        assert delete_b.status_code == 200
        assert delete_b.json()["purged_versions"] == 1
        assert delete_b.json()["purged_contents"] == 1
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
        final_history = await client.get(
            f"/api/v1/spaces/{space_id}/sources",
            params={"include_deleted": "true"},
        )
        assert final_history.json()["pagination"]["total"] == 3
        assert all(item["deleted_at"] is not None for item in final_history.json()["items"])

        archived_source = await import_source(
            client,
            space_id,
            title="Archived source",
            content=TEXT_C,
        )
        await client.patch(
            f"/api/v1/spaces/{space_id}/sources/{archived_source['id']}",
            json={"archived": True},
        )
        delete_archived = await client.delete(f"/api/v1/sources/{archived_source['id']}")
        assert delete_archived.status_code == 200
        assert delete_archived.json()["purged_versions"] == 1
        assert delete_archived.json()["purged_contents"] == 1
        assert (
            fetch_test_scalar(
                test_url,
                main_url,
                f"SELECT count(*) FROM contents WHERE workspace_id = '{space_id}'",
            )
            == 0
        )


async def test_purge_source_batch_with_multiple_revisions_and_shared_content(
    test_url: str,
    main_url: str,
) -> None:
    app = app_for(test_url, OWNER_A)
    async with asgi_client(app) as client:
        space = await create_workspace(client, "Batch purge space")
        space_id = space["id"]
        shared = await import_source(client, space_id, title="Shared copy", content=TEXT_B)
        source = await import_source(client, space_id, title="Many revisions", content=TEXT_A)
        versions_url = f"/api/v1/spaces/{space_id}/sources/{source['id']}/versions"
        assert (await client.post(versions_url, json={"content": TEXT_B})).status_code == 201
        third = await client.post(versions_url, json={"content": TEXT_C})
        assert third.status_code == 201
        assert third.json()["versions_total"] == 3
        assert (
            fetch_test_scalar(
                test_url,
                main_url,
                f"SELECT count(*) FROM contents WHERE workspace_id = '{space_id}'",
            )
            == 3
        )

        deleted = await client.delete(f"/api/v1/sources/{source['id']}")
        assert deleted.status_code == 200
        body = deleted.json()
        assert body["already_deleted"] is False
        assert body["purged_versions"] == 3
        assert body["purged_contents"] == 2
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
                f"SELECT count(*) FROM source_versions WHERE source_id = '{source['id']}'",
            )
            == 0
        )
        shared_detail = await client.get(f"/api/v1/spaces/{space_id}/sources/{shared['id']}")
        assert shared_detail.status_code == 200
        assert shared_detail.json()["current_content"] == normalize_text(TEXT_B)
        assert (
            fetch_test_scalar(
                test_url,
                main_url,
                f"SELECT count(*) FROM contents WHERE workspace_id = '{space_id}'",
            )
            == 1
        )


async def test_purge_source_with_large_history_uses_array_any(
    test_url: str,
    main_url: str,
) -> None:
    app = app_for(test_url, OWNER_A)
    async with asgi_client(app) as client:
        space = await create_workspace(client, "Large history space")
        space_id = space["id"]
        source = await import_source(client, space_id, title="Large history", content=TEXT_A)
        assert (
            fetch_test_scalar(
                test_url,
                main_url,
                "SELECT to_regclass('public.ix_source_versions_workspace_content') IS NOT NULL",
            )
            is True
        )
        bulk_count = 33_000
        execute_test_sql_params(
            test_url,
            main_url,
            """
            WITH inserted_contents AS (
                INSERT INTO contents (workspace_id, content_hash, normalized_text, created_at)
                SELECT CAST(:workspace_id AS uuid),
                       md5(g::text) || md5((g + 100000)::text),
                       'Bulk purge content ' || g,
                       now()
                FROM generate_series(1, CAST(:bulk_count AS integer)) AS g
                RETURNING content_hash
            )
            INSERT INTO source_versions (
                id, workspace_id, source_id, content_hash, revision, title, created_at
            )
            SELECT gen_random_uuid(),
                   CAST(:workspace_id AS uuid),
                   CAST(:source_id AS uuid),
                   content_hash,
                   (row_number() OVER (ORDER BY content_hash))::int + 1,
                   'Bulk',
                   now()
            FROM inserted_contents
            """,
            {
                "workspace_id": space_id,
                "source_id": source["id"],
                "bulk_count": bulk_count,
            },
        )
        assert (
            fetch_test_scalar(
                test_url,
                main_url,
                f"SELECT count(*) FROM contents WHERE workspace_id = '{space_id}'",
            )
            == bulk_count + 1
        )
        assert (
            fetch_test_scalar(
                test_url,
                main_url,
                f"SELECT count(*) FROM source_versions WHERE source_id = '{source['id']}'",
            )
            == bulk_count + 1
        )

        deleted = await client.delete(f"/api/v1/sources/{source['id']}")
        assert deleted.status_code == 200
        body = deleted.json()
        assert body["already_deleted"] is False
        assert body["purged_versions"] == bulk_count + 1
        assert body["purged_contents"] == bulk_count + 1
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
                f"SELECT count(*) FROM source_versions WHERE source_id = '{source['id']}'",
            )
            == 0
        )


async def test_oversized_offsets_return_validation_error(test_url: str) -> None:
    app = app_for(test_url, OWNER_A)
    async with asgi_client(app) as client:
        space = await create_workspace(client, "Offset bounds space")
        space_id = space["id"]
        first = await import_source(client, space_id, title="Offset A", content=TEXT_A)
        await import_source(client, space_id, title="Offset A copy", content=TEXT_A)
        content_hash_value = first["current_version"]["content_hash"]
        oversized = 2_147_483_648
        huge = 9_223_372_036_854_775_808
        targets = [
            ("/api/v1/spaces", {"offset": oversized}),
            ("/api/v1/spaces", {"offset": huge}),
            (f"/api/v1/spaces/{space_id}/sources", {"offset": oversized}),
            (f"/api/v1/spaces/{space_id}/sources", {"offset": huge}),
            (
                f"/api/v1/spaces/{space_id}/sources/{first['id']}",
                {"versions_offset": oversized},
            ),
            (
                f"/api/v1/spaces/{space_id}/sources/{first['id']}",
                {"versions_offset": huge},
            ),
            (f"/api/v1/spaces/{space_id}/dedup", {"groups_offset": oversized}),
            (f"/api/v1/spaces/{space_id}/dedup", {"groups_offset": huge}),
            (
                f"/api/v1/spaces/{space_id}/dedup/groups/{content_hash_value}/sources",
                {"kind": "vacancy", "offset": oversized},
            ),
            (
                f"/api/v1/spaces/{space_id}/dedup/groups/{content_hash_value}/sources",
                {"kind": "vacancy", "offset": huge},
            ),
        ]
        for path, params in targets:
            response = await client.get(path, params=params)
            assert response.status_code == 422, (path, params, response.text)
            payload = response.json()
            assert payload["code"] == "validation_error"
            assert payload["retryable"] is False
            assert payload["details"]
        boundary = await client.get("/api/v1/spaces", params={"limit": 1, "offset": 2_147_483_647})
        assert boundary.status_code == 200
        assert boundary.json()["items"] == []
        assert boundary.json()["pagination"] == {
            "limit": 1,
            "offset": 2_147_483_647,
            "total": 1,
        }
