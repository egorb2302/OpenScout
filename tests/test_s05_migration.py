from uuid import UUID

import pytest
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from scout.corpus.ids import DEMO_WORKSPACE_ID
from scout.models import QuestionRun
from scout.seed import check_database, seed_database
from tests.s02_support import OWNER_A, create_workspace
from tests.s05_support import ask_question, indexed_source, run_run_steps, s05_app
from tests.support import (
    asgi_client,
    execute_test_sql,
    execute_test_sql_transaction,
    fetch_test_scalar,
    run_alembic,
)

HEAD = "0006_s05_search_rag"
PREVIOUS = "0005_s04_chunks_vectors"
GOLDEN_DIGEST = "sha256:26c8a37cc0ffb8d0e838cfeb4ad0833559121d0f4308a2556825ca68251433a8"
S05_TABLES = (
    "question_runs",
    "question_run_calls",
    "run_context_passages",
    "run_claims",
    "run_citations",
    "run_claim_citations",
)
S05_TRIGGERS = (
    "run_citations_guard",
    "run_claims_guard",
    "question_runs_no_delete",
    "run_claims_no_delete",
    "run_citations_no_delete",
)
CONTENT = "Commercial experience evaluating RAG pipelines is required. Python required."


async def test_migration_0006_empty_cycle_tables_triggers_and_extension(
    test_url: str, main_url: str
) -> None:
    run_alembic(test_url, "downgrade", "base")
    try:
        run_alembic(test_url, "upgrade", PREVIOUS)
        assert (
            fetch_test_scalar(
                test_url, main_url, "SELECT to_regclass('public.question_runs') IS NOT NULL"
            )
            is False
        )
        run_alembic(test_url, "upgrade", HEAD)
        assert (
            fetch_test_scalar(test_url, main_url, "SELECT version_num FROM alembic_version") == HEAD
        )
        for table in S05_TABLES:
            assert (
                fetch_test_scalar(
                    test_url,
                    main_url,
                    f"SELECT to_regclass('public.{table}') IS NOT NULL",
                )
                is True
            ), table
        assert (
            fetch_test_scalar(
                test_url,
                main_url,
                "SELECT count(*) FROM pg_extension WHERE extname = 'vector'",
            )
            == 1
        )
        triggers = set(
            fetch_test_scalar(
                test_url,
                main_url,
                "SELECT string_agg(tgname, ',') FROM pg_trigger WHERE NOT tgisinternal",
            ).split(",")
        )
        for trigger in S05_TRIGGERS:
            assert trigger in triggers, trigger
        assert (
            fetch_test_scalar(
                test_url,
                main_url,
                "SELECT count(*) FROM pg_constraint WHERE conname = 'fk_run_claim_citations_claim'",
            )
            == 1
        )
        run_alembic(test_url, "downgrade", PREVIOUS)
        assert (
            fetch_test_scalar(test_url, main_url, "SELECT version_num FROM alembic_version")
            == PREVIOUS
        )
        for table in S05_TABLES:
            assert (
                fetch_test_scalar(
                    test_url,
                    main_url,
                    f"SELECT to_regclass('public.{table}') IS NOT NULL",
                )
                is False
            ), table
        assert (
            fetch_test_scalar(
                test_url,
                main_url,
                "SELECT count(*) FROM pg_extension WHERE extname = 'vector'",
            )
            == 1
        )
        run_alembic(test_url, "upgrade", "head")
    finally:
        run_alembic(test_url, "upgrade", "head")


async def test_migration_0006_preserves_demo_corpus_and_digest(
    test_url: str, main_url: str
) -> None:
    run_alembic(test_url, "downgrade", "base")
    try:
        run_alembic(test_url, "upgrade", PREVIOUS)
        seeded = await seed_database(test_url)
        assert seeded["inserted"] == 45
        assert (
            fetch_test_scalar(
                test_url,
                main_url,
                f"SELECT count(*) FROM sources WHERE workspace_id = '{DEMO_WORKSPACE_ID}'",
            )
            == 40
        )
        run_alembic(test_url, "upgrade", HEAD)
        assert (
            fetch_test_scalar(test_url, main_url, "SELECT version_num FROM alembic_version") == HEAD
        )
        checked = await check_database(test_url)
        assert checked["ok"] is True
        assert checked["actual_digest"] == GOLDEN_DIGEST
        assert checked["counts"]["total"] == 45
        assert (
            fetch_test_scalar(
                test_url,
                main_url,
                f"SELECT count(*) FROM sources WHERE workspace_id = '{DEMO_WORKSPACE_ID}'",
            )
            == 40
        )
    finally:
        run_alembic(test_url, "upgrade", "head")


def _run_sql(test_url: str, main_url: str, sql: str, params: dict | None = None) -> None:
    if params is None:
        execute_test_sql(test_url, main_url, sql)
    else:
        from tests.support import execute_test_sql_params

        execute_test_sql_params(test_url, main_url, sql, params)


async def test_runs_schema_triggers_cascade_downgrade_refusal_and_links(
    test_url: str, main_url: str, tmp_path
) -> None:
    app = s05_app(test_url, OWNER_A, storage_dir=tmp_path / "storage")
    async with asgi_client(app) as client:
        space = await create_workspace(client, "S05 migration triggers")
        await indexed_source(client, space["id"], kind="vacancy", title="Vacancy", content=CONTENT)
        created = await ask_question(
            client,
            space["id"],
            "Where is commercial RAG evaluation required?",
            "mig-q1",
            strategy="vector",
        )
        assert created.status_code == 202
        assert await run_run_steps(app) == ["ready"]
        run_id = UUID(created.json()["run_id"])
        created2 = await ask_question(
            client,
            space["id"],
            "Where is commercial RAG evaluation required?",
            "mig-q2",
            strategy="vector",
        )
        assert created2.status_code == 202
        assert await run_run_steps(app) == ["ready"]
        run_id2 = UUID(created2.json()["run_id"])
        run = (await client.get(f"/api/v1/runs/{run_id}")).json()
        citation_id = UUID(run["citations"][0]["citation_id"])
        claim_id = UUID(run["claims"][0]["claim_id"])
        run2 = (await client.get(f"/api/v1/runs/{run_id2}")).json()
        citation2_id = UUID(run2["citations"][0]["citation_id"])
        async with app.state.sessionmaker() as session:
            assert (
                await session.execute(select(QuestionRun).where(QuestionRun.id == run_id))
            ).scalar_one() is not None

        with pytest.raises(SQLAlchemyError):
            _run_sql(
                test_url,
                main_url,
                "UPDATE run_citations SET quote = 'tampered' WHERE id = :id",
                {"id": citation_id},
            )
        with pytest.raises(SQLAlchemyError):
            _run_sql(
                test_url,
                main_url,
                "UPDATE run_claims SET text = 'tampered' WHERE id = :id",
                {"id": claim_id},
            )
        with pytest.raises(SQLAlchemyError):
            _run_sql(
                test_url,
                main_url,
                "DELETE FROM run_citations WHERE id = :id",
                {"id": citation_id},
            )
        with pytest.raises(SQLAlchemyError):
            _run_sql(
                test_url,
                main_url,
                "DELETE FROM run_claims WHERE id = :id",
                {"id": claim_id},
            )
        with pytest.raises(SQLAlchemyError):
            _run_sql(
                test_url,
                main_url,
                "DELETE FROM question_runs WHERE id = :id",
                {"id": run_id},
            )
        with pytest.raises(SQLAlchemyError):
            _run_sql(
                test_url,
                main_url,
                "INSERT INTO run_claim_citations (run_id, claim_id, citation_id) "
                "VALUES (:run_id, :claim_id, :citation_id)",
                {
                    "run_id": run_id,
                    "claim_id": claim_id,
                    "citation_id": citation2_id,
                },
            )
        _run_sql(
            test_url,
            main_url,
            "UPDATE run_claims SET status = 'evidence_lost', evidence_lost = true, "
            "text = NULL WHERE id = :id",
            {"id": claim_id},
        )
        with pytest.raises(SQLAlchemyError):
            _run_sql(
                test_url,
                main_url,
                "UPDATE run_claims SET status = 'cited', evidence_lost = false, "
                "text = 'restored' WHERE id = :id",
                {"id": claim_id},
            )
        _run_sql(
            test_url,
            main_url,
            "UPDATE run_citations SET evidence_lost = true, evidence_lost_at = clock_timestamp(), "
            "quote = NULL, char_start = NULL, char_end = NULL, page = NULL, heading = NULL, "
            "content_hash = NULL WHERE id = :id",
            {"id": citation_id},
        )
        with pytest.raises(SQLAlchemyError):
            _run_sql(
                test_url,
                main_url,
                "UPDATE run_citations SET evidence_lost = false, quote = 'restored', "
                "char_start = 0, char_end = 8, content_hash = repeat('a', 64) WHERE id = :id",
                {"id": citation_id},
            )
        with pytest.raises(SQLAlchemyError):
            _run_sql(
                test_url,
                main_url,
                "INSERT INTO run_citations (id, run_id, chunk_id, source_id, source_version_id, "
                "revision, source_kind, quote, char_start, char_end, content_hash, evidence_lost, "
                "evidence_lost_at, created_at) VALUES (gen_random_uuid(), :run_id, "
                "gen_random_uuid(), gen_random_uuid(), gen_random_uuid(), 1, 'vacancy', "
                "'excerpt', 0, 7, repeat('b', 64), true, clock_timestamp(), clock_timestamp())",
                {"run_id": run_id},
            )
        run_alembic(test_url, "downgrade", HEAD)
        assert (
            fetch_test_scalar(test_url, main_url, "SELECT version_num FROM alembic_version") == HEAD
        )
        with pytest.raises(RuntimeError):
            run_alembic(test_url, "downgrade", PREVIOUS)
        assert (
            fetch_test_scalar(test_url, main_url, "SELECT version_num FROM alembic_version") == HEAD
        )
        execute_test_sql_transaction(
            test_url,
            main_url,
            [
                (
                    "SELECT set_config('scout.allow_run_history_delete', 'on', true)",
                    None,
                ),
                ("DELETE FROM question_runs WHERE id = :id", {"id": str(run_id2)}),
            ],
        )
        assert (
            fetch_test_scalar(
                test_url,
                main_url,
                f"SELECT count(*) FROM question_runs WHERE id = '{run_id2}'",
            )
            == 0
        )
        assert (
            fetch_test_scalar(
                test_url,
                main_url,
                f"SELECT count(*) FROM question_runs WHERE id = '{run_id}'",
            )
            == 1
        )
    await app.state.engine.dispose()
    execute_test_sql(test_url, main_url, "TRUNCATE TABLE question_runs CASCADE")
    run_alembic(test_url, "downgrade", PREVIOUS)
    assert (
        fetch_test_scalar(test_url, main_url, "SELECT version_num FROM alembic_version") == PREVIOUS
    )
    for table in S05_TABLES:
        assert (
            fetch_test_scalar(
                test_url,
                main_url,
                f"SELECT to_regclass('public.{table}') IS NOT NULL",
            )
            is False
        ), table
    run_alembic(test_url, "upgrade", "head")
