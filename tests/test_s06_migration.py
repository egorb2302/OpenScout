import importlib.util
from pathlib import Path

import pytest
import sqlalchemy as sa
from sqlalchemy.exc import SQLAlchemyError

from scout.corpus.ids import DEMO_WORKSPACE_ID
from scout.seed import check_database, seed_database
from tests.s02_support import OWNER_A, create_workspace
from tests.s05_support import indexed_source
from tests.s06_support import s06_app, search
from tests.support import (
    asgi_client,
    execute_test_sql,
    execute_test_sql_transaction,
    fetch_test_scalar,
    run_alembic,
    sync_database_url,
)

_PROJECT_ROOT = Path(__file__).resolve().parents[1]
_SPEC = importlib.util.spec_from_file_location(
    "migration_0007",
    _PROJECT_ROOT / "alembic" / "versions" / "0007_s06_hybrid_search.py",
)
assert _SPEC is not None and _SPEC.loader is not None
migration_0007 = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(migration_0007)

HEAD = "0011_s07_rep_consistency"
PREVIOUS = "0006_s05_search_rag"
GOLDEN_DIGEST = "sha256:26c8a37cc0ffb8d0e838cfeb4ad0833559121d0f4308a2556825ca68251433a8"


class _FakeResult:
    def __init__(self, value):
        self.value = value

    def scalar_one(self):
        return self.value


class _FakeBind:
    def __init__(self, results):
        self.results = list(results)
        self.index = 0

    def execute(self, *args, **kwargs):
        value = self.results[self.index]
        self.index += 1
        return _FakeResult(value)


def test_validate_fts_contract_failure_branch() -> None:
    with pytest.raises(RuntimeError):
        migration_0007.validate_fts_contract(_FakeBind(["LATIN1"]))
    with pytest.raises(RuntimeError):
        migration_0007.validate_fts_contract(_FakeBind(["UTF8", ["wenglish"]]))


def test_migration_fts_contract_real_db(test_url: str, main_url: str) -> None:
    execute_test_sql(
        test_url,
        main_url,
        "SELECT 1",
    )
    engine = sa.create_engine(sync_database_url(test_url), poolclass=sa.pool.NullPool)
    try:
        with engine.connect() as connection:
            migration_0007.validate_fts_contract(connection)
    finally:
        engine.dispose()


async def test_migration_0007_backfill_caps_huge_fts_document(
    test_url: str, main_url: str, tmp_path
) -> None:
    from scout.lexical import MAX_LEXICAL_CHUNK_BYTES

    content = "²".join(f"x_{index:05d}" for index in range(35000))
    assert len(content) < 300000
    run_alembic(test_url, "downgrade", "base")
    try:
        run_alembic(test_url, "upgrade", HEAD)
        app = s06_app(test_url, OWNER_A, storage_dir=tmp_path / "storage")
        async with asgi_client(app) as client:
            space = await create_workspace(client, "S06 huge lexical")
            source = await indexed_source(
                client, space["id"], kind="note", title="Huge lexical", content=content
            )
            assert (
                fetch_test_scalar(
                    test_url,
                    main_url,
                    "SELECT max(octet_length(lexical_text)) FROM chunks",
                )
                <= MAX_LEXICAL_CHUNK_BYTES
            )
        await app.state.engine.dispose()
        run_alembic(test_url, "downgrade", PREVIOUS)
        run_alembic(test_url, "upgrade", HEAD)
        assert (
            fetch_test_scalar(
                test_url,
                main_url,
                "SELECT count(*) FROM pg_indexes WHERE indexname='ix_chunks_fts_simple'",
            )
            == 1
        )
        assert (
            fetch_test_scalar(
                test_url,
                main_url,
                "SELECT max(octet_length(lexical_text)) FROM chunks",
            )
            <= MAX_LEXICAL_CHUNK_BYTES
        )
        app2 = s06_app(test_url, OWNER_A, storage_dir=tmp_path / "storage2")
        async with asgi_client(app2) as client:
            found = await search(
                client,
                space["id"],
                "x_00000",
                strategy="lexical",
                limit=5,
            )
            assert [item["source_id"] for item in found["candidates"]] == [source["id"]]
        await app2.state.engine.dispose()
    finally:
        run_alembic(test_url, "upgrade", "head")


async def test_migration_0007_empty_cycle_and_fts_contract(test_url: str, main_url: str) -> None:
    run_alembic(test_url, "downgrade", "base")
    try:
        run_alembic(test_url, "upgrade", PREVIOUS)
        assert (
            fetch_test_scalar(
                test_url,
                main_url,
                "SELECT count(*) FROM information_schema.columns "
                "WHERE table_name='chunks' AND column_name='lexical_text'",
            )
            == 0
        )
        run_alembic(test_url, "upgrade", HEAD)
        assert (
            fetch_test_scalar(test_url, main_url, "SELECT version_num FROM alembic_version") == HEAD
        )
        for index_name in ("ix_chunks_fts_simple", "ix_chunks_workspace_slice"):
            assert (
                fetch_test_scalar(
                    test_url,
                    main_url,
                    f"SELECT count(*) FROM pg_indexes WHERE indexname='{index_name}'",
                )
                == 1
            ), index_name
        assert (
            fetch_test_scalar(
                test_url,
                main_url,
                "SELECT count(*) FROM information_schema.columns "
                "WHERE table_name='chunks' AND column_name IN ('lexical_text','lexical_spans')",
            )
            == 2
        )
        assert (
            fetch_test_scalar(
                test_url,
                main_url,
                "SELECT count(*) FROM information_schema.columns "
                "WHERE table_name='question_runs' "
                "AND column_name IN ('retrieval_strategy','reranker')",
            )
            == 2
        )
        run_alembic(test_url, "downgrade", PREVIOUS)
        assert (
            fetch_test_scalar(test_url, main_url, "SELECT version_num FROM alembic_version")
            == PREVIOUS
        )
        assert (
            fetch_test_scalar(
                test_url,
                main_url,
                "SELECT count(*) FROM information_schema.columns "
                "WHERE table_name='chunks' AND column_name='lexical_text'",
            )
            == 0
        )
        run_alembic(test_url, "upgrade", HEAD)
    finally:
        run_alembic(test_url, "upgrade", "head")


async def test_migration_0007_backfill_preserves_demo_and_search(
    test_url: str, main_url: str, tmp_path
) -> None:
    run_alembic(test_url, "downgrade", "base")
    try:
        run_alembic(test_url, "upgrade", PREVIOUS)
        seeded = await seed_database(test_url)
        assert seeded["inserted"] == 45
        run_alembic(test_url, "upgrade", HEAD)
        app = s06_app(test_url, OWNER_A, storage_dir=tmp_path / "storage")
        async with asgi_client(app) as client:
            space = await create_workspace(client, "S06 migration")
            source = await indexed_source(
                client,
                space["id"],
                kind="vacancy",
                title=".NET role",
                content="Commercial experience with .NET and C# is required.",
            )
        await app.state.engine.dispose()
        run_alembic(test_url, "downgrade", PREVIOUS)
        run_alembic(test_url, "upgrade", HEAD)
        checked = await check_database(test_url)
        assert checked["ok"] is True
        assert checked["actual_digest"] == GOLDEN_DIGEST
        assert (
            fetch_test_scalar(
                test_url,
                main_url,
                f"SELECT count(*) FROM sources WHERE workspace_id = '{DEMO_WORKSPACE_ID}'",
            )
            == 40
        )
        assert (
            fetch_test_scalar(
                test_url,
                main_url,
                "SELECT count(*) FROM chunks WHERE lexical_text LIKE '%tdotnet%' "
                "OR lexical_text LIKE '%tcsharp%'",
            )
            >= 1
        )
        with pytest.raises(SQLAlchemyError):
            execute_test_sql(
                test_url,
                main_url,
                "UPDATE chunks SET lexical_text = 'tampered' "
                "WHERE id = (SELECT id FROM chunks LIMIT 1)",
            )
        app2 = s06_app(test_url, OWNER_A, storage_dir=tmp_path / "storage2")
        async with asgi_client(app2) as client:
            found = await search(
                client,
                space["id"],
                ".NET",
                strategy="lexical",
                limit=10,
            )
            assert any(item["source_id"] == source["id"] for item in found["candidates"])
        await app2.state.engine.dispose()
    finally:
        run_alembic(test_url, "upgrade", "head")


async def test_migration_0007_downgrade_refusals(test_url: str, main_url: str, tmp_path) -> None:
    def assert_intact() -> None:
        assert (
            fetch_test_scalar(test_url, main_url, "SELECT version_num FROM alembic_version") == HEAD
        )
        assert (
            fetch_test_scalar(
                test_url,
                main_url,
                "SELECT count(*) FROM information_schema.columns "
                "WHERE (table_name='chunks' AND column_name IN ('lexical_text','lexical_spans')) "
                "OR (table_name='question_runs' "
                "AND column_name IN ('retrieval_strategy','reranker'))",
            )
            == 4
        )

    run_alembic(test_url, "downgrade", "base")
    try:
        run_alembic(test_url, "upgrade", HEAD)
        app = s06_app(test_url, OWNER_A, storage_dir=tmp_path / "storage")
        async with asgi_client(app) as client:
            space = await create_workspace(client, "S06 downgrade")
            source = await indexed_source(
                client,
                space["id"],
                kind="vacancy",
                title="A",
                content="Commercial experience with Python required.",
            )
            policies = [
                ("s06-downgrade-hybrid", "hybrid", "none"),
                ("s06-downgrade-lexical", "lexical", "none"),
                ("s06-downgrade-vector-rerank", "vector", "local-coverage-v1"),
            ]
            for key, strategy, reranker in policies:
                question = await client.post(
                    f"/api/v1/spaces/{space['id']}/questions",
                    json={
                        "question": "Where is Python required?",
                        "strategy": strategy,
                        "reranker": reranker,
                    },
                    headers={"Idempotency-Key": key},
                )
                assert question.status_code == 202, question.text
            assert (
                fetch_test_scalar(
                    test_url,
                    main_url,
                    "SELECT count(*) FROM question_runs",
                )
                == 3
            )
            with pytest.raises(RuntimeError):
                run_alembic(test_url, "downgrade", PREVIOUS)
            assert_intact()
            assert fetch_test_scalar(test_url, main_url, "SELECT count(*) FROM question_runs") == 3
            assert (
                fetch_test_scalar(
                    test_url,
                    main_url,
                    "SELECT count(*) FROM question_runs WHERE retrieval_strategy='hybrid' "
                    "AND reranker='none'",
                )
                == 1
            )
            assert (
                fetch_test_scalar(
                    test_url,
                    main_url,
                    "SELECT count(*) FROM question_runs WHERE retrieval_strategy='lexical' "
                    "AND reranker='none'",
                )
                == 1
            )
            assert (
                fetch_test_scalar(
                    test_url,
                    main_url,
                    "SELECT count(*) FROM question_runs WHERE retrieval_strategy='vector' "
                    "AND reranker='local-coverage-v1'",
                )
                == 1
            )
            execute_test_sql_transaction(
                test_url,
                main_url,
                [
                    ("SET LOCAL scout.allow_run_history_delete = 'on'", None),
                    ("DELETE FROM question_runs", None),
                ],
            )
            upload = await client.post(
                f"/api/v1/spaces/{space['id']}/sources",
                data={"kind": "vacancy", "title": "Queued job"},
                files={"file": ("queued.md", b"Queued content", "text/markdown")},
                headers={"Idempotency-Key": "s06-queued-job"},
            )
            assert upload.status_code == 202, upload.text
            queued_source_id = upload.json()["source_id"]
            assert (
                fetch_test_scalar(
                    test_url,
                    main_url,
                    "SELECT count(*) FROM ingestion_jobs WHERE stage IN "
                    "('queued','parsing','chunking','embedding') "
                    "AND index_config->>'chunker_revision' = 'paragraph-heading-v2'",
                )
                == 1
            )
            with pytest.raises(RuntimeError):
                run_alembic(test_url, "downgrade", PREVIOUS)
            assert_intact()
            assert fetch_test_scalar(test_url, main_url, "SELECT count(*) FROM question_runs") == 0
            deleted = await client.delete(
                f"/api/v1/spaces/{space['id']}/sources/{queued_source_id}"
            )
            assert deleted.status_code == 200, deleted.text
            second_space = await create_workspace(client, "S06 downgrade generation")
            second_source = await indexed_source(
                client,
                second_space["id"],
                kind="vacancy",
                title="Generation source",
                content="Commercial experience with Python required.",
            )
            reindex = await client.post(
                f"/api/v1/spaces/{second_space['id']}/sources/{second_source['id']}/reindex",
                json={"dimension": 16},
                headers={"Idempotency-Key": "s06-queued-generation"},
            )
            assert reindex.status_code == 202, reindex.text
            assert (
                fetch_test_scalar(
                    test_url,
                    main_url,
                    "SELECT count(*) FROM index_generations WHERE stage IN "
                    "('queued','chunking','embedding') "
                    "AND chunker_revision = 'paragraph-heading-v2'",
                )
                == 1
            )
            with pytest.raises(RuntimeError):
                run_alembic(test_url, "downgrade", PREVIOUS)
            assert_intact()
            assert (
                fetch_test_scalar(
                    test_url,
                    main_url,
                    "SELECT count(*) FROM ingestion_jobs WHERE stage IN "
                    "('queued','parsing','chunking','embedding') "
                    "AND index_config->>'chunker_revision' = 'paragraph-heading-v2'",
                )
                == 0
            )
            assert fetch_test_scalar(test_url, main_url, "SELECT count(*) FROM question_runs") == 0
            deleted_second = await client.delete(
                f"/api/v1/spaces/{second_space['id']}/sources/{second_source['id']}"
            )
            assert deleted_second.status_code == 200, deleted_second.text
            assert str(source["id"])
        await app.state.engine.dispose()
        run_alembic(test_url, "downgrade", PREVIOUS)
        assert (
            fetch_test_scalar(test_url, main_url, "SELECT version_num FROM alembic_version")
            == PREVIOUS
        )
        run_alembic(test_url, "upgrade", HEAD)
    finally:
        run_alembic(test_url, "upgrade", "head")
