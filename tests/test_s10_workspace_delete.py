from pathlib import Path
from typing import Any

from scout.corpus.generator import load_corpus
from scout.corpus.ids import DEMO_WORKSPACE_ID
from scout.storage import Storage
from scout.worker import cleanup_due_files
from tests.s02_support import OWNER_A, OWNER_B, create_workspace, import_source
from tests.s03_support import run_worker_steps, upload_source_file
from tests.s05_support import ask_question, indexed_source, run_run_steps
from tests.s07_support import create_report, patch_requirement, s07_app
from tests.support import asgi_client, fetch_test_scalar

WORKSPACE_TABLES = (
    "sources",
    "source_versions",
    "contents",
    "ingestion_jobs",
    "chunk_slices",
    "chunks",
    "index_generations",
    "embeddings",
    "version_index_state",
    "embedding_cache",
    "question_runs",
    "career_reports",
    "index_requests",
)

RUN_CHILD_TABLES = (
    "question_run_calls",
    "run_context_passages",
    "run_claims",
    "run_citations",
)

CHILD_TABLES = (
    "career_report_documents",
    "career_report_versions",
    "career_report_requirements",
    "requirement_evidence",
    "requirement_overrides",
    "career_report_profile_evidence",
)


def _corpus_doc(slug: str) -> Any:
    return next(doc for doc in load_corpus() if doc.slug == slug)


async def _seed_report(client: Any, space_id: str, key: str) -> dict[str, Any]:
    for slug, kind in (
        ("vacancy-control-a", "vacancy"),
        ("profile-resume", "resume"),
    ):
        doc = _corpus_doc(slug)
        await indexed_source(
            client,
            space_id,
            kind=kind,
            title=doc.title,
            content=doc.content,
        )
    report = await create_report(client, space_id, key)
    detail = await client.get(f"/api/v1/reports/{report['report_id']}/skills/rag?limit=50&offset=0")
    assert detail.status_code == 200, detail.text
    requirement = detail.json()["vacancies"][0]
    patched = await patch_requirement(client, requirement["requirement_id"], "required", 1, None)
    assert patched.status_code == 200, patched.text
    return report


async def test_delete_workspace_purges_all_data_and_queues_file_cleanup(
    test_url: str,
    main_url: str,
    tmp_path: Path,
) -> None:
    storage_dir = tmp_path / "storage"
    app = s07_app(test_url, OWNER_A, storage_dir=storage_dir)
    async with asgi_client(app) as client:
        space_a = await create_workspace(client, "S10 delete A")
        space_b = await create_workspace(client, "S10 keep B")
        uploaded = await upload_source_file(
            client,
            space_a["id"],
            filename="vacancy.txt",
            data=b"Synthetic vacancy: Python engineering experience required.\n",
            title="Uploaded vacancy",
            kind="vacancy",
            idempotency_key="s10-upload-a",
        )
        assert uploaded.status_code == 202, uploaded.text
        outcomes = await run_worker_steps(app)
        assert "ready" in outcomes
        storage_files = list(Storage(storage_dir).scan_original_keys())
        assert len(storage_files) == 1
        await indexed_source(
            client,
            space_a["id"],
            kind="vacancy",
            title="RAG Vacancy",
            content=(
                "Commercial experience evaluating RAG pipelines is required. "
                "Python engineering experience is required."
            ),
        )
        created_run = await ask_question(
            client,
            space_a["id"],
            "Where is commercial RAG evaluation required?",
            "s10-delete-run",
        )
        assert created_run.status_code == 202, created_run.text
        run_id = created_run.json()["run_id"]
        assert await run_run_steps(app) == ["ready"]
        report = await _seed_report(client, space_a["id"], "s10-delete-report")
        report_id = report["report_id"]
        await import_source(client, space_b["id"], title="Keep vacancy")
        keep_run = await ask_question(
            client,
            space_b["id"],
            "Where is Python required?",
            "s10-keep-run",
        )
        assert keep_run.status_code == 202, keep_run.text
        keep_run_id = keep_run.json()["run_id"]
        assert await run_run_steps(app) == ["ready"]

        foreign_app = s07_app(test_url, OWNER_B, storage_dir=tmp_path / "storage-b")
        async with asgi_client(foreign_app) as foreign_client:
            denied = await foreign_client.delete(f"/api/v1/spaces/{space_a['id']}")
            assert denied.status_code == 404
            assert denied.json()["code"] == "workspace_not_found"
        await foreign_app.state.engine.dispose()

        demo_delete = await client.delete(f"/api/v1/spaces/{DEMO_WORKSPACE_ID}")
        assert demo_delete.status_code == 403
        assert demo_delete.json()["code"] == "demo_workspace_read_only"
        unknown_delete = await client.delete("/api/v1/spaces/00000000-0000-0000-0000-000000000000")
        assert unknown_delete.status_code == 404
        assert unknown_delete.json()["code"] == "workspace_not_found"

        deleted = await client.delete(f"/api/v1/spaces/{space_a['id']}")
        assert deleted.status_code == 200, deleted.text
        payload = deleted.json()
        assert payload["workspace_id"] == space_a["id"]
        assert payload["deleted_at"].endswith("Z")
        assert payload["purged_sources"] >= 4
        assert payload["purged_versions"] >= 4
        assert payload["purged_contents"] >= 4
        assert payload["purged_question_runs"] == 1
        assert payload["purged_career_reports"] == 1

        assert (await client.get(f"/api/v1/spaces/{space_a['id']}")).status_code == 404
        listed = (await client.get("/api/v1/spaces")).json()
        assert [item["id"] for item in listed["items"]] == [space_b["id"]]
        assert (await client.get(f"/api/v1/spaces/{space_a['id']}/runs")).status_code == 404
        assert (await client.get(f"/api/v1/runs/{run_id}")).status_code == 404
        assert (await client.get(f"/api/v1/reports/{report_id}")).status_code == 404
        repeated = await client.delete(f"/api/v1/spaces/{space_a['id']}")
        assert repeated.status_code == 404
        assert repeated.json()["code"] == "workspace_not_found"

        assert (await client.get(f"/api/v1/spaces/{space_b['id']}")).status_code == 200
        kept_run = (await client.get(f"/api/v1/runs/{keep_run_id}")).json()
        assert kept_run["status"] == "ready"
        assert len((await client.get("/api/v1/spaces")).json()["items"]) == 1

        async with app.state.sessionmaker() as session:
            from sqlalchemy import text

            for table in WORKSPACE_TABLES:
                count = int(
                    (
                        await session.execute(
                            text(f"SELECT count(*) FROM {table} WHERE workspace_id = :workspace"),
                            {"workspace": space_a["id"]},
                        )
                    ).scalar_one()
                )
                assert count == 0, table
            for table in CHILD_TABLES:
                count = int(
                    (
                        await session.execute(
                            text(f"SELECT count(*) FROM {table} WHERE workspace_id = :workspace"),
                            {"workspace": space_a["id"]},
                        )
                    ).scalar_one()
                )
                assert count == 0, table
            for table in RUN_CHILD_TABLES:
                count = int(
                    (
                        await session.execute(
                            text(
                                f"SELECT count(*) FROM {table} WHERE run_id IN "
                                "(SELECT id FROM question_runs WHERE workspace_id = :workspace)"
                            ),
                            {"workspace": space_a["id"]},
                        )
                    ).scalar_one()
                )
                assert count == 0, table
            assert (
                int(
                    (
                        await session.execute(
                            text(
                                "SELECT count(*) FROM run_claim_citations WHERE run_id IN "
                                "(SELECT id FROM question_runs WHERE workspace_id = :workspace)"
                            ),
                            {"workspace": space_a["id"]},
                        )
                    ).scalar_one()
                )
                == 0
            )
            assert (
                int(
                    (
                        await session.execute(
                            text(
                                "SELECT count(*) FROM embedding_cache_refs WHERE cache_id IN "
                                "(SELECT id FROM embedding_cache WHERE workspace_id = :workspace)"
                            ),
                            {"workspace": space_a["id"]},
                        )
                    ).scalar_one()
                )
                == 0
            )
            assert (
                int(
                    (
                        await session.execute(
                            text(
                                "SELECT count(*) FROM storage_cleanup "
                                "WHERE workspace_id = :workspace"
                            ),
                            {"workspace": space_a["id"]},
                        )
                    ).scalar_one()
                )
                >= 1
            )
            assert (
                int(
                    (
                        await session.execute(
                            text(
                                "SELECT count(*) FROM question_runs WHERE workspace_id = :workspace"
                            ),
                            {"workspace": space_b["id"]},
                        )
                    ).scalar_one()
                )
                == 1
            )
            assert (
                int(
                    (
                        await session.execute(
                            text("SELECT count(*) FROM sources WHERE workspace_id = :workspace"),
                            {"workspace": space_b["id"]},
                        )
                    ).scalar_one()
                )
                == 1
            )

        cleanup = await cleanup_due_files(app.state.sessionmaker, Storage(storage_dir))
        assert cleanup["deleted"] == 1
        assert list(Storage(storage_dir).scan_original_keys()) == []
        assert (
            fetch_test_scalar(
                test_url,
                main_url,
                f"SELECT count(*) FROM storage_cleanup WHERE workspace_id = '{space_a['id']}'",
            )
            == 0
        )
    await app.state.engine.dispose()


async def test_delete_workspace_with_existing_tombstone_and_trigger_flags(
    test_url: str,
    main_url: str,
    tmp_path: Path,
) -> None:
    storage_dir = tmp_path / "storage"
    app = s07_app(test_url, OWNER_A, storage_dir=storage_dir)
    async with asgi_client(app) as client:
        space = await create_workspace(client, "S10 tombstone delete")
        source = await indexed_source(
            client,
            space["id"],
            kind="vacancy",
            title="Tombstone source",
            content="Python engineering experience is required.",
        )
        deleted_source = await client.delete(f"/api/v1/spaces/{space['id']}/sources/{source['id']}")
        assert deleted_source.status_code == 200
        report = await _seed_report(client, space["id"], "s10-tombstone-report")
        deleted = await client.delete(f"/api/v1/spaces/{space['id']}")
        assert deleted.status_code == 200, deleted.text
        body = deleted.json()
        assert body["purged_sources"] >= 3
        assert body["purged_career_reports"] == 1
        assert (await client.get(f"/api/v1/reports/{report['report_id']}")).status_code == 404
        assert (
            await client.post(
                "/api/v1/spaces",
                json={"title": "after delete", "template": "career_intelligence"},
            )
        ).status_code == 201
    await app.state.engine.dispose()
