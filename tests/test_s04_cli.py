import json
from uuid import UUID

import pytest
from sqlalchemy import text

from scout import reindex as reindex_module
from scout.indexing import resolve_index_config
from scout.models import Source
from scout.reindex import _queue_one, run_reindex
from tests.s02_support import OWNER_A, TEXT_A, TEXT_B, app_for, create_workspace, import_source
from tests.support import asgi_client, make_settings


def test_reindex_cli_dry_run_and_argument_errors(
    test_url: str,
    tmp_path,
    monkeypatch,
    capsys,
) -> None:
    settings = make_settings(test_url, storage_dir=tmp_path / "storage")
    monkeypatch.setattr(reindex_module, "Settings", lambda: settings)
    code = reindex_module.main(["--all", "--dry-run"])
    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["dry_run"] is True
    assert payload["counts"] == {}
    assert payload["items"] == []
    with pytest.raises(SystemExit):
        reindex_module.main([])
    with pytest.raises(SystemExit):
        reindex_module.main(["--all", "--workspace", "270e6512-9585-5ca6-8403-da3ff8cf5ef9"])


async def test_reindex_queue_uses_fresh_locked_source_state(
    test_url: str,
    tmp_path,
) -> None:
    app = app_for(test_url, OWNER_A, storage_dir=tmp_path / "storage")
    config = resolve_index_config(app.state.settings, {"dimension": 16})
    async with asgi_client(app) as client:
        space = await create_workspace(client, "S04 CLI fresh state")
        archived_source = await import_source(
            client, space["id"], title="CLI archive race", content=TEXT_A
        )
        version_source = await import_source(
            client, space["id"], title="CLI version race", content=TEXT_A
        )
        assert archived_source["current_version_id"] is not None
        async with app.state.sessionmaker() as stale_session:
            stale_archived = await stale_session.get(Source, UUID(archived_source["id"]))
            assert stale_archived is not None and stale_archived.archived_at is None
            patched = await client.patch(
                f"/api/v1/spaces/{space['id']}/sources/{archived_source['id']}",
                json={"archived": True},
            )
            assert patched.status_code == 200, patched.text
            skipped = await _queue_one(
                stale_session,
                stale_archived,
                config,
                activate=False,
                max_attempts=3,
                dry_run=False,
            )
            assert skipped["action"] == "skipped_archived"
            assert stale_archived.archived_at is not None
            await stale_session.rollback()
        async with app.state.sessionmaker() as stale_session:
            stale_version = await stale_session.get(Source, UUID(version_source["id"]))
            assert stale_version is not None
            old_version_id = version_source["current_version_id"]
            assert stale_version.current_version_id == UUID(old_version_id)
            appended = await client.post(
                f"/api/v1/spaces/{space['id']}/sources/{version_source['id']}/versions",
                json={"content": TEXT_B, "title": "CLI version race v2"},
            )
            assert appended.status_code == 201, appended.text
            new_version_id = appended.json()["current_version_id"]
            assert new_version_id != old_version_id
            queued = await _queue_one(
                stale_session,
                stale_version,
                config,
                activate=False,
                max_attempts=3,
                dry_run=False,
            )
            assert queued["action"] == "queued"
            assert queued["source_version_id"] == new_version_id
            assert stale_version.current_version_id == UUID(new_version_id)
            await stale_session.rollback()
    await app.state.engine.dispose()


async def test_reindex_all_handles_more_than_32767_workspaces(
    test_url: str,
    tmp_path,
) -> None:
    app = app_for(test_url, OWNER_A, storage_dir=tmp_path / "storage")
    async with app.state.sessionmaker() as session, session.begin():
        await session.execute(
            text(
                "INSERT INTO workspaces (id, owner_id, title, template, created_at, updated_at) "
                "SELECT gen_random_uuid(), :owner, 'Bulk workspace ' || g, 'custom', "
                "clock_timestamp(), clock_timestamp() FROM generate_series(1, 32768) AS g"
            ),
            {"owner": OWNER_A},
        )
    settings = make_settings(test_url, storage_dir=tmp_path / "storage")
    result = await run_reindex(
        settings,
        all_workspaces=True,
        workspace_id=None,
        source_id=None,
        dimension=16,
        activate=False,
        dry_run=True,
    )
    assert result["counts"] == {}
    assert result["items"] == []
    await app.state.engine.dispose()
