import asyncio
import json
from uuid import UUID, uuid4

from sqlalchemy import event, text

from scout.limits import (
    MAX_UPLOAD_FILE_BYTES,
    MAX_VALIDATION_DETAILS,
)
from scout.storage import Storage
from scout.worker import cleanup_due_files
from tests.s02_support import (
    OWNER_A,
    OWNER_B,
    TEXT_A,
    app_for,
    create_workspace,
    import_source,
)
from tests.s03_support import (
    build_pdf,
    run_worker_steps,
    upload_source_file,
    upload_version_file,
)
from tests.support import asgi_client, fetch_test_scalar


async def test_idempotency_replay_conflict_concurrency_and_isolation(
    test_url: str,
    tmp_path,
) -> None:
    storage_dir = tmp_path / "storage"
    app = app_for(test_url, OWNER_A, storage_dir=storage_dir)
    async with asgi_client(app) as client:
        space_a = await create_workspace(client, "Idem A")
        space_b = await create_workspace(client, "Idem B")
        url = f"/api/v1/spaces/{space_a['id']}/sources"
        body = {"kind": "vacancy", "title": "Idem vacancy", "content": "Same body text"}
        headers = {"Idempotency-Key": "idem-key-1"}
        first = await client.post(url, json=body, headers=headers)
        assert first.status_code == 202, first.text
        first_json = first.json()
        replay = await client.post(url, json=body, headers=headers)
        assert replay.status_code == 202
        assert replay.json() == first_json
        assert (
            fetch_test_scalar(
                test_url,
                "postgresql+asyncpg://scout:scout@127.0.0.1:55432/scout",
                "SELECT count(*) FROM ingestion_jobs",
            )
            == 1
        )
        conflict = await client.post(
            url,
            json={**body, "content": "Different body"},
            headers=headers,
        )
        assert conflict.status_code == 409
        assert conflict.json()["code"] == "idempotency_conflict"
        assert conflict.json()["retryable"] is False
        assert len(list(Storage(storage_dir).scan_original_keys())) == 1

        other_space = await client.post(
            f"/api/v1/spaces/{space_b['id']}/sources",
            json=body,
            headers=headers,
        )
        assert other_space.status_code == 202
        assert other_space.json()["job_id"] != first_json["job_id"]
        assert other_space.json()["source_id"] != first_json["source_id"]

        concurrent_body = {
            "kind": "note",
            "title": "Concurrent idempotent",
            "content": "Concurrent same body",
        }
        concurrent_headers = {"Idempotency-Key": "idem-concurrent"}
        responses = await asyncio.gather(
            *(
                client.post(
                    f"/api/v1/spaces/{space_a['id']}/sources",
                    json=concurrent_body,
                    headers=concurrent_headers,
                )
                for _ in range(4)
            )
        )
        assert [response.status_code for response in responses] == [202, 202, 202, 202]
        job_ids = {response.json()["job_id"] for response in responses}
        source_ids = {response.json()["source_id"] for response in responses}
        assert len(job_ids) == 1
        assert len(source_ids) == 1
        assert (
            fetch_test_scalar(
                test_url,
                "postgresql+asyncpg://scout:scout@127.0.0.1:55432/scout",
                f"SELECT count(*) FROM ingestion_jobs WHERE workspace_id = '{space_a['id']}'",
            )
            == 2
        )
        assert len(list(Storage(storage_dir).scan_original_keys())) == 3

        missing_key = await client.post(url, json=body)
        assert missing_key.status_code == 422
        assert missing_key.json()["code"] == "validation_error"
        assert "idem-key" not in missing_key.text
        bad_key = await client.post(
            url,
            json=body,
            headers={"Idempotency-Key": "bad key/with spaces"},
        )
        assert bad_key.status_code == 422
        assert "bad key" not in bad_key.text

    other_app = app_for(test_url, OWNER_B, storage_dir=tmp_path / "storage-b")
    async with asgi_client(other_app) as other_client:
        as_foreign = await other_client.post(
            f"/api/v1/spaces/{space_a['id']}/sources",
            json=body,
            headers={"Idempotency-Key": "other-owner"},
        )
        assert as_foreign.status_code == 404
        assert as_foreign.json()["code"] == "workspace_not_found"
        listing = await other_client.get("/api/v1/spaces")
        assert listing.json()["items"] == []


async def test_upload_validation_limits_and_private_filename(
    test_url: str,
    tmp_path,
    caplog,
) -> None:
    main_url = "postgresql+asyncpg://scout:scout@127.0.0.1:55432/scout"
    storage_dir = tmp_path / "storage"
    app = app_for(test_url, OWNER_A, storage_dir=storage_dir)
    async with asgi_client(app) as client:
        space = await create_workspace(client, "Upload validation")
        space_id = space["id"]
        sentinel_filename = "Ivan_Petrov_CV.pdf"
        pdf = build_pdf(["Readable text"])
        ok = await upload_source_file(
            client,
            space_id,
            filename=sentinel_filename,
            data=pdf,
            title="Explicit title",
            idempotency_key="valid-upload",
        )
        assert ok.status_code == 202, ok.text
        job_payload = ok.json()
        assert sentinel_filename not in ok.text
        assert sentinel_filename not in json.dumps(job_payload)
        rows = fetch_test_scalar(
            test_url,
            main_url,
            "SELECT count(*) FROM sources WHERE workspace_id = "
            f"'{space_id}' AND title = 'Ivan_Petrov_CV'",
        )
        assert rows == 0
        assert sentinel_filename not in caplog.text
        outcomes = await run_worker_steps(app)
        assert outcomes == ["ready"]
        detail = await client.get(f"/api/v1/spaces/{space_id}/sources/{job_payload['source_id']}")
        assert detail.status_code == 200
        assert sentinel_filename not in detail.text
        assert detail.json()["title"] == "Explicit title"

        missing_title = await client.post(
            f"/api/v1/spaces/{space_id}/sources",
            data={"kind": "vacancy"},
            files={"file": ("doc.txt", b"text", "text/plain")},
            headers={"Idempotency-Key": "missing-title"},
        )
        assert missing_title.status_code == 422
        assert missing_title.json()["code"] == "validation_error"

        unsupported = await upload_source_file(
            client,
            space_id,
            filename="bad.exe",
            data=b"MZ binary",
            title="Bad file",
            idempotency_key="bad-ext",
        )
        assert unsupported.status_code == 422
        assert unsupported.json()["code"] == "validation_error"

        extra_field = await client.post(
            f"/api/v1/spaces/{space_id}/sources",
            data={"kind": "vacancy", "title": "T", "owner_id": "SENTINEL_OWNER"},
            files={"file": ("doc.txt", b"text", "text/plain")},
            headers={"Idempotency-Key": "extra-field"},
        )
        assert extra_field.status_code == 422
        assert "SENTINEL_OWNER" not in extra_field.text

        too_large_file = await upload_source_file(
            client,
            space_id,
            filename="large.txt",
            data=b"a" * (MAX_UPLOAD_FILE_BYTES + 1),
            title="Large",
            idempotency_key="large-file",
        )
        assert too_large_file.status_code == 413
        assert too_large_file.json()["code"] == "file_too_large"
        assert len(too_large_file.content) < 2000

        huge_multipart = await client.post(
            f"/api/v1/spaces/{space_id}/sources",
            data={"kind": "vacancy", "title": "Huge"},
            files={"file": ("huge.txt", b"a" * (MAX_UPLOAD_FILE_BYTES + 300_000))},
            headers={"Idempotency-Key": "huge-body"},
        )
        assert huge_multipart.status_code == 413
        assert huge_multipart.json()["code"] == "payload_too_large"
        assert len(huge_multipart.content) < 2000

        big_json = await client.post(
            f"/api/v1/spaces/{space_id}/sources",
            content=b'{"kind":"vacancy","title":"T","content":"' + b"a" * 2_000_100 + b'"}',
            headers={
                "Content-Type": "application/json",
                "Idempotency-Key": "json-too-large",
            },
        )
        assert big_json.status_code == 413
        assert big_json.json()["code"] == "payload_too_large"

        source = await import_source(client, space_id, title="Delete target", content=TEXT_A)
        delete_too_large = await client.request(
            "DELETE",
            f"/api/v1/sources/{source['id']}",
            content=b"x" * 2_000_100,
            headers={"Content-Type": "application/octet-stream"},
        )
        assert delete_too_large.status_code == 413
        assert delete_too_large.json()["code"] == "payload_too_large"
        still = await client.get(f"/api/v1/spaces/{space_id}/sources/{source['id']}")
        assert still.status_code == 200
        assert still.json()["deleted_at"] is None

        many_extra = {f"SENTINEL_FIELD_{index}": "x" for index in range(2000)}
        many_extra_response = await client.post(
            "/api/v1/spaces",
            json={"title": "ok", **many_extra},
        )
        assert many_extra_response.status_code == 422
        payload = many_extra_response.json()
        assert payload["code"] == "validation_error"
        assert len(payload["details"]) == MAX_VALIDATION_DETAILS
        assert "SENTINEL_FIELD" not in many_extra_response.text


async def test_multipart_part_limit_violations_return_validation_error(
    test_url: str,
    tmp_path,
) -> None:
    app = app_for(test_url, OWNER_A, storage_dir=tmp_path / "storage")
    async with asgi_client(app) as client:
        space = await create_workspace(client, "Multipart limits")
        space_id = space["id"]
        too_many_files = await client.post(
            f"/api/v1/spaces/{space_id}/sources",
            data={"kind": "vacancy", "title": "Too many files"},
            files=[
                ("file", ("one.txt", b"one", "text/plain")),
                ("extra1", ("two.txt", b"two", "text/plain")),
                ("extra2", ("three.txt", b"three", "text/plain")),
            ],
            headers={"Idempotency-Key": "too-many-files"},
        )
        assert too_many_files.status_code == 422
        assert too_many_files.json()["code"] == "validation_error"
        fields = {"kind": "vacancy", "title": "Too many fields"}
        fields.update({f"extra{index}": "x" for index in range(10)})
        too_many_fields = await client.post(
            f"/api/v1/spaces/{space_id}/sources",
            data=fields,
            files={"file": ("doc.txt", b"text", "text/plain")},
            headers={"Idempotency-Key": "too-many-fields"},
        )
        assert too_many_fields.status_code == 422
        assert too_many_fields.json()["code"] == "validation_error"
        assert (
            fetch_test_scalar(
                test_url,
                "postgresql+asyncpg://scout:scout@127.0.0.1:55432/scout",
                "SELECT count(*) FROM ingestion_jobs",
            )
            == 0
        )
    await app.state.engine.dispose()


async def test_truncated_multipart_missing_closing_boundary_rejected(
    test_url: str,
    tmp_path,
) -> None:
    storage_dir = tmp_path / "storage"
    app = app_for(test_url, OWNER_A, storage_dir=storage_dir)
    async with asgi_client(app) as client:
        space = await create_workspace(client, "Truncated multipart")
        boundary = "----scout-truncated-boundary"
        body = (
            f"--{boundary}\r\n"
            'Content-Disposition: form-data; name="kind"\r\n\r\n'
            "vacancy\r\n"
            f"--{boundary}\r\n"
            'Content-Disposition: form-data; name="title"\r\n\r\n'
            "Truncated request\r\n"
            f"--{boundary}\r\n"
            'Content-Disposition: form-data; name="file"; filename="doc.txt"\r\n'
            "Content-Type: text/plain\r\n\r\n"
            "Hello file\r\n"
            f"--{boundary}\r\n"
            'Content-Disposition: form-data; name="metadata"\r\n\r\n'
            '{"partial": true'
        ).encode()
        response = await client.post(
            f"/api/v1/spaces/{space['id']}/sources",
            content=body,
            headers={
                "Content-Type": f"multipart/form-data; boundary={boundary}",
                "Idempotency-Key": "truncated-multipart",
            },
        )
        assert response.status_code == 422
        assert response.json()["code"] == "validation_error"
        assert "Hello file" not in response.text
        fake_boundary_body = (
            f"--{boundary}\r\n"
            'Content-Disposition: form-data; name="kind"\r\n\r\n'
            "vacancy\r\n"
            f"--{boundary}\r\n"
            'Content-Disposition: form-data; name="title"\r\n\r\n'
            "Fake delimiter\r\n"
            f"--{boundary}\r\n"
            'Content-Disposition: form-data; name="file"; filename="doc.txt"\r\n'
            "Content-Type: text/plain\r\n\r\n"
            f"Hello file\n--{boundary}--\n"
            f"\r\n--{boundary}\r\n"
            'Content-Disposition: form-data; name="metadata"\r\n\r\n'
            '{"partial": true'
        ).encode()
        fake_boundary_response = await client.post(
            f"/api/v1/spaces/{space['id']}/sources",
            content=fake_boundary_body,
            headers={
                "Content-Type": f"multipart/form-data; boundary={boundary}",
                "Idempotency-Key": "fake-lf-boundary",
            },
        )
        assert fake_boundary_response.status_code == 422
        assert fake_boundary_response.json()["code"] == "validation_error"
        assert (
            fetch_test_scalar(
                test_url,
                "postgresql+asyncpg://scout:scout@127.0.0.1:55432/scout",
                "SELECT count(*) FROM ingestion_jobs",
            )
            == 0
        )
        assert len(list(Storage(storage_dir).scan_original_keys())) == 0
    await app.state.engine.dispose()


async def test_version_upload_keeps_previous_until_ready_and_snapshots_title(
    test_url: str,
    tmp_path,
) -> None:
    main_url = "postgresql+asyncpg://scout:scout@127.0.0.1:55432/scout"
    app = app_for(test_url, OWNER_A, storage_dir=tmp_path / "storage")
    async with asgi_client(app) as client:
        space = await create_workspace(client, "Version upload")
        space_id = space["id"]
        first = await import_source(client, space_id, title="Original title", content=TEXT_A)
        pdf = build_pdf(["Revision two page one", "Revision two page two"])
        uploaded = await upload_version_file(
            client,
            space_id,
            first["id"],
            filename="revision.pdf",
            data=pdf,
            idempotency_key="version-upload-1",
        )
        assert uploaded.status_code == 202, uploaded.text
        job = uploaded.json()
        assert job["operation"] == "create_version"
        assert job["stage"] == "queued"
        pending = await client.get(f"/api/v1/spaces/{space_id}/sources/{first['id']}")
        assert pending.json()["current_version_id"] == first["current_version_id"]
        assert pending.json()["current_content"] == TEXT_A
        assert pending.json()["versions_total"] == 1
        assert pending.json()["latest_job"]["job_id"] == job["job_id"]

        await client.patch(
            f"/api/v1/spaces/{space_id}/sources/{first['id']}",
            json={"title": "Patched later title"},
        )
        outcomes = await run_worker_steps(app)
        assert outcomes == ["ready"]
        ready = await client.get(f"/api/v1/spaces/{space_id}/sources/{first['id']}")
        detail = ready.json()
        assert detail["versions_total"] == 2
        assert detail["current_version"]["revision"] == 2
        assert detail["current_version"]["title"] == "Original title"
        assert detail["current_version"]["parser_rev"] == "pdf-v1"
        assert detail["current_version"]["page_count"] == 2
        assert detail["title"] == "Patched later title"
        assert "Revision two page one" in detail["current_content"]
        assert detail["latest_job"]["stage"] == "ready"
        assert (
            fetch_test_scalar(
                test_url,
                main_url,
                f"SELECT count(*) FROM source_versions WHERE source_id = '{first['id']}'",
            )
            == 2
        )

    async with asgi_client(app_for(test_url, OWNER_B, storage_dir=tmp_path / "b")) as other:
        forbidden = await upload_version_file(
            other,
            space_id,
            first["id"],
            filename="x.txt",
            data=b"text",
            idempotency_key="foreign-version",
        )
        assert forbidden.status_code == 404
        assert forbidden.json()["code"] == "workspace_not_found"


async def test_upload_version_to_archived_or_deleted_source_rejected(
    test_url: str,
    tmp_path,
) -> None:
    app = app_for(test_url, OWNER_A, storage_dir=tmp_path / "storage")
    async with asgi_client(app) as client:
        space = await create_workspace(client, "Rejected version")
        source = await import_source(client, space["id"], title="Source", content=TEXT_A)
        await client.patch(
            f"/api/v1/spaces/{space['id']}/sources/{source['id']}",
            json={"archived": True},
        )
        archived = await upload_version_file(
            client,
            space["id"],
            source["id"],
            filename="x.txt",
            data=b"text",
            idempotency_key="archived-version",
        )
        assert archived.status_code == 409
        assert archived.json()["code"] == "source_archived"
        await client.delete(f"/api/v1/sources/{source['id']}")
        deleted = await upload_version_file(
            client,
            space["id"],
            source["id"],
            filename="x.txt",
            data=b"text",
            idempotency_key="deleted-version",
        )
        assert deleted.status_code == 404
        assert deleted.json()["code"] == "source_deleted"
        assert len(list(Storage(tmp_path / "storage").scan_original_keys())) == 0


async def test_multipart_idempotency_replay_writes_one_original(
    test_url: str,
    tmp_path,
) -> None:
    storage_dir = tmp_path / "storage"
    app = app_for(test_url, OWNER_A, storage_dir=storage_dir)
    async with asgi_client(app) as client:
        space = await create_workspace(client, "Multipart idem")
        data = build_pdf(["Idempotent upload"])
        first = await upload_source_file(
            client,
            space["id"],
            filename="a.pdf",
            data=data,
            title="Idem upload",
            idempotency_key="multipart-idem",
        )
        assert first.status_code == 202
        replay = await upload_source_file(
            client,
            space["id"],
            filename="different-name.pdf",
            data=data,
            title="Idem upload",
            idempotency_key="multipart-idem",
        )
        assert replay.status_code == 202
        assert replay.json()["job_id"] == first.json()["job_id"]
        assert replay.json()["source_id"] == first.json()["source_id"]
        assert len(list(Storage(storage_dir).scan_original_keys())) == 1
        conflict = await upload_source_file(
            client,
            space["id"],
            filename="b.pdf",
            data=build_pdf(["Changed bytes"]),
            title="Idem upload",
            idempotency_key="multipart-idem",
        )
        assert conflict.status_code == 409
        assert conflict.json()["code"] == "idempotency_conflict"
        assert len(list(Storage(storage_dir).scan_original_keys())) == 1


async def test_same_normalized_text_with_different_page_maps_shares_content(
    test_url: str,
    tmp_path,
) -> None:
    main_url = "postgresql+asyncpg://scout:scout@127.0.0.1:55432/scout"
    storage_dir = tmp_path / "storage"
    app = app_for(test_url, OWNER_A, storage_dir=storage_dir)
    async with asgi_client(app) as client:
        space = await create_workspace(client, "Layouts")
        txt = await upload_source_file(
            client,
            space["id"],
            filename="layout.txt",
            data=b"Alpha\r\n\r\nBeta   ",
            title="Text layout",
            idempotency_key="layout-txt",
        )
        pdf = await upload_source_file(
            client,
            space["id"],
            filename="layout.pdf",
            data=build_pdf(["Alpha", "Beta"]),
            title="Pdf layout",
            idempotency_key="layout-pdf",
        )
        assert txt.status_code == 202 and pdf.status_code == 202
        outcomes = await run_worker_steps(app)
        assert outcomes == ["ready", "ready"]
        txt_detail = (
            await client.get(f"/api/v1/spaces/{space['id']}/sources/{txt.json()['source_id']}")
        ).json()
        pdf_detail = (
            await client.get(f"/api/v1/spaces/{space['id']}/sources/{pdf.json()['source_id']}")
        ).json()
        assert txt_detail["current_content"] == "Alpha\n\nBeta"
        assert pdf_detail["current_content"] == "Alpha\n\nBeta"
        assert (
            txt_detail["current_version"]["content_hash"]
            == pdf_detail["current_version"]["content_hash"]
        )
        assert txt_detail["current_version"]["page_count"] == 1
        assert pdf_detail["current_version"]["page_count"] == 2
        assert (
            txt_detail["current_version"]["page_map"] != pdf_detail["current_version"]["page_map"]
        )
        assert (
            fetch_test_scalar(
                test_url,
                main_url,
                f"SELECT count(*) FROM contents WHERE workspace_id = '{space['id']}'",
            )
            == 1
        )
        assert len(list(Storage(storage_dir).scan_original_keys())) == 2
        deleted = await client.delete(
            f"/api/v1/spaces/{space['id']}/sources/{txt.json()['source_id']}"
        )
        assert deleted.status_code == 200
        assert deleted.json()["purged_contents"] == 0
        cleanup = await cleanup_due_files(app.state.sessionmaker, Storage(storage_dir))
        assert cleanup["deleted"] == 1
        assert len(list(Storage(storage_dir).scan_original_keys())) == 1
        still = (
            await client.get(f"/api/v1/spaces/{space['id']}/sources/{pdf.json()['source_id']}")
        ).json()
        assert still["current_content"] == "Alpha\n\nBeta"
        assert still["current_version"]["page_count"] == 2
        assert (
            fetch_test_scalar(
                test_url,
                main_url,
                f"SELECT count(*) FROM contents WHERE workspace_id = '{space['id']}'",
            )
            == 1
        )


async def test_source_list_latest_job_uses_single_latest_row(
    test_url: str,
    tmp_path,
) -> None:
    main_url = "postgresql+asyncpg://scout:scout@127.0.0.1:55432/scout"
    app = app_for(test_url, OWNER_A, storage_dir=tmp_path / "storage")
    async with asgi_client(app) as client:
        space = await create_workspace(client, "Latest job")
        space_id = space["id"]
        source = await import_source(client, space_id, title="Multi revision", content=TEXT_A)
        first = await upload_version_file(
            client,
            space_id,
            source["id"],
            filename="second.txt",
            data=b"Revision two text",
            idempotency_key="latest-job-v2",
            title="Revision two",
        )
        second = await upload_version_file(
            client,
            space_id,
            source["id"],
            filename="third.txt",
            data=b"Revision three text",
            idempotency_key="latest-job-v3",
            title="Revision three",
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
        statements: list[str] = []

        def capture_statement(
            conn: object,
            cursor: object,
            statement: str,
            parameters: object,
            context: object,
            executemany: bool,
        ) -> None:
            statements.append(statement)

        event.listen(app.state.engine.sync_engine, "before_cursor_execute", capture_statement)
        try:
            listed = await client.get(f"/api/v1/spaces/{space_id}/sources")
        finally:
            event.remove(app.state.engine.sync_engine, "before_cursor_execute", capture_statement)
        assert listed.status_code == 200
        items = listed.json()["items"]
        assert len(items) == 1
        assert items[0]["latest_job"]["job_id"] == second_job_id
        assert items[0]["latest_job"]["stage"] == "queued"
        assert any("DISTINCT ON" in statement for statement in statements)
        detail = await client.get(f"/api/v1/spaces/{space_id}/sources/{source['id']}")
        assert detail.json()["latest_job"]["job_id"] == second_job_id
        assert (
            fetch_test_scalar(
                test_url,
                main_url,
                f"SELECT count(*) FROM ingestion_jobs WHERE source_id = '{source['id']}'",
            )
            == 2
        )
    await app.state.engine.dispose()


async def test_deep_json_and_multipart_metadata_return_validation_error(
    test_url: str,
    tmp_path,
) -> None:
    app = app_for(test_url, OWNER_A, storage_dir=tmp_path / "storage")
    async with asgi_client(app) as client:
        space = await create_workspace(client, "Deep JSON")
        space_id = space["id"]
        url = f"/api/v1/spaces/{space_id}/sources"
        deep_array = b"[" * 20_000 + b"]" * 20_000
        deep_json = await client.post(
            url,
            content=deep_array,
            headers={"Content-Type": "application/json", "Idempotency-Key": "deep-array"},
        )
        assert deep_json.status_code == 422
        assert deep_json.json()["code"] == "validation_error"
        deep_metadata = (
            b'{"kind":"vacancy","title":"Deep","content":"Text","metadata":'
            + b'{"a":' * 20_000
            + b"1"
            + b"}" * 20_000
            + b"}"
        )
        deep_body = await client.post(
            url,
            content=deep_metadata,
            headers={"Content-Type": "application/json", "Idempotency-Key": "deep-metadata"},
        )
        assert deep_body.status_code == 422
        assert deep_body.json()["code"] == "validation_error"
        deep_multipart_metadata = '{"a":' * 20_000 + "1" + "}" * 20_000
        multipart = await upload_source_file(
            client,
            space_id,
            filename="doc.txt",
            data=b"Upload text",
            title="Deep multipart",
            idempotency_key="deep-multipart",
            metadata=deep_multipart_metadata,
        )
        assert multipart.status_code == 422
        assert multipart.json()["code"] == "validation_error"
        assert "Deep multipart" not in multipart.text
    await app.state.engine.dispose()


async def test_demo_workspace_refused_for_jobs_and_retry_and_get(
    seeded_url: str,
    tmp_path,
) -> None:
    app = app_for(seeded_url, OWNER_A, storage_dir=tmp_path / "storage")
    async with asgi_client(app) as client:
        demo_id = "270e6512-9585-5ca6-8403-da3ff8cf5ef9"
        response = await client.post(
            f"/api/v1/spaces/{demo_id}/sources",
            json={"kind": "vacancy", "title": "Hack", "content": "Hack"},
            headers={"Idempotency-Key": "demo-key"},
        )
        assert response.status_code == 403
        assert response.json()["code"] == "demo_workspace_read_only"
        missing_job = await client.get(f"/api/v1/jobs/{uuid4()}")
        assert missing_job.status_code == 404
        assert missing_job.json()["code"] == "job_not_found"
        missing_retry = await client.post(f"/api/v1/jobs/{uuid4()}/retry")
        assert missing_retry.status_code == 404
        assert missing_retry.json()["code"] == "job_not_found"
