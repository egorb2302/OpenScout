import pytest
from sqlalchemy.exc import SQLAlchemyError

from scout.corpus.generator import corpus_digest, load_corpus
from scout.seed import check_database, seed_database
from tests.s02_support import OWNER_A, create_workspace, import_source
from tests.s07_support import create_report, s07_app
from tests.support import (
    asgi_client,
    execute_test_sql,
    fetch_test_scalar,
    run_alembic,
)

HEAD = "0012_s07_override_shape"
PREVIOUS = "0007_s06_hybrid_search"
GOLDEN_DIGEST = "sha256:26c8a37cc0ffb8d0e838cfeb4ad0833559121d0f4308a2556825ca68251433a8"
S07_TABLES = (
    "career_reports",
    "career_report_documents",
    "career_report_versions",
    "career_report_requirements",
    "requirement_evidence",
    "requirement_overrides",
    "career_report_profile_evidence",
)
S07_TRIGGERS = (
    "career_reports_guard",
    "career_report_documents_guard",
    "career_report_versions_guard",
    "career_report_requirements_guard",
    "requirement_evidence_guard",
    "career_report_profile_evidence_guard",
    "career_reports_no_delete",
    "career_report_documents_no_delete",
    "career_report_versions_no_delete",
    "career_report_requirements_no_delete",
    "requirement_evidence_no_delete",
    "career_report_profile_evidence_no_delete",
)


def _table_exists(test_url: str, main_url: str, table: str) -> bool:
    return bool(
        fetch_test_scalar(
            test_url,
            main_url,
            f"SELECT to_regclass('public.{table}') IS NOT NULL",
        )
    )


def _trigger_exists(test_url: str, main_url: str, trigger: str, table: str) -> bool:
    return bool(
        fetch_test_scalar(
            test_url,
            main_url,
            "SELECT EXISTS (SELECT 1 FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid "
            f"WHERE t.tgname = '{trigger}' AND c.relname = '{table}')",
        )
    )


async def test_migration_0008_empty_cycle_tables_triggers_and_extension(
    test_url: str, main_url: str
) -> None:
    run_alembic(test_url, "downgrade", "base")
    try:
        run_alembic(test_url, "upgrade", PREVIOUS)
        for table in S07_TABLES:
            assert _table_exists(test_url, main_url, table) is False
        assert (
            fetch_test_scalar(test_url, main_url, "SELECT version_num FROM alembic_version")
            == PREVIOUS
        )
        run_alembic(test_url, "upgrade", HEAD)
        assert (
            fetch_test_scalar(test_url, main_url, "SELECT version_num FROM alembic_version") == HEAD
        )
        for table in S07_TABLES:
            assert _table_exists(test_url, main_url, table) is True
        assert _trigger_exists(test_url, main_url, "career_reports_guard", "career_reports")
        assert _trigger_exists(
            test_url, main_url, "career_report_documents_guard", "career_report_documents"
        )
        assert _trigger_exists(
            test_url, main_url, "career_report_versions_guard", "career_report_versions"
        )
        assert _trigger_exists(
            test_url,
            main_url,
            "career_report_requirements_guard",
            "career_report_requirements",
        )
        assert _trigger_exists(
            test_url, main_url, "requirement_evidence_guard", "requirement_evidence"
        )
        assert _trigger_exists(
            test_url,
            main_url,
            "career_report_profile_evidence_guard",
            "career_report_profile_evidence",
        )
        assert _table_exists(test_url, main_url, "question_runs") is True
        assert (
            fetch_test_scalar(
                test_url,
                main_url,
                "SELECT extname FROM pg_extension WHERE extname = 'vector'",
            )
            == "vector"
        )
        run_alembic(test_url, "downgrade", PREVIOUS)
        for table in S07_TABLES:
            assert _table_exists(test_url, main_url, table) is False
        assert _table_exists(test_url, main_url, "question_runs") is True
        assert (
            fetch_test_scalar(test_url, main_url, "SELECT version_num FROM alembic_version")
            == PREVIOUS
        )
        run_alembic(test_url, "upgrade", "head")
        assert (
            fetch_test_scalar(test_url, main_url, "SELECT version_num FROM alembic_version") == HEAD
        )
    finally:
        run_alembic(test_url, "upgrade", "head")


async def test_migration_0008_preserves_demo_corpus_and_digest(
    test_url: str, main_url: str
) -> None:
    run_alembic(test_url, "downgrade", "base")
    try:
        run_alembic(test_url, "upgrade", PREVIOUS)
        seeded = await seed_database(test_url)
        assert seeded["ok"] is True
        assert seeded["inserted"] == 45
        assert seeded["corpus_digest"] == GOLDEN_DIGEST
        run_alembic(test_url, "upgrade", HEAD)
        check = await check_database(test_url)
        assert check["ok"] is True
        assert check["corpus_digest"] == GOLDEN_DIGEST
        assert check["actual_digest"] == GOLDEN_DIGEST
        seeded_again = await seed_database(test_url)
        assert seeded_again["unchanged"] == 45
        assert seeded_again["inserted"] == 0
        run_alembic(test_url, "downgrade", PREVIOUS)
        after_down = await check_database(test_url)
        assert after_down["ok"] is True
        assert after_down["corpus_digest"] == corpus_digest(load_corpus()) == GOLDEN_DIGEST
        run_alembic(test_url, "upgrade", "head")
        final = await check_database(test_url)
        assert final["ok"] is True
        assert final["actual_digest"] == GOLDEN_DIGEST
    finally:
        run_alembic(test_url, "upgrade", "head")


async def test_migration_0009_upgrades_existing_0008_database_and_hardens_trigger(
    test_url: str, main_url: str, tmp_path
) -> None:
    run_alembic(test_url, "downgrade", "base")
    app = None
    try:
        run_alembic(test_url, "upgrade", "0008_s07_career_matrix")
        app = s07_app(test_url, OWNER_A, storage_dir=tmp_path / "storage")
        async with asgi_client(app) as client:
            space = await create_workspace(client, "S07 0009 upgrade")
            await import_source(
                client,
                space["id"],
                kind="vacancy",
                title="Upgrade vacancy",
                content=(
                    "Upgrade Corp is hiring a Backend Engineer for services.\n\n"
                    "Requirements (required):\n- Python engineering experience.\n"
                ),
                metadata={"language": "en"},
            )
            report = await create_report(client, space["id"], "upgrade-0009")
        document_id = fetch_test_scalar(
            test_url,
            main_url,
            "SELECT id::text FROM career_report_documents "
            f"WHERE report_id = '{report['report_id']}' LIMIT 1",
        )
        run_alembic(test_url, "upgrade", HEAD)
        assert (
            fetch_test_scalar(test_url, main_url, "SELECT version_num FROM alembic_version") == HEAD
        )
        with pytest.raises(SQLAlchemyError):
            execute_test_sql(
                test_url,
                main_url,
                "UPDATE career_report_documents SET "
                "representative_revision = representative_revision + 1, role = 'Tampered' "
                f"WHERE id = '{document_id}'",
            )
        run_alembic(test_url, "downgrade", "0008_s07_career_matrix")
        assert (
            fetch_test_scalar(test_url, main_url, "SELECT version_num FROM alembic_version")
            == "0008_s07_career_matrix"
        )
        run_alembic(test_url, "upgrade", HEAD)
        assert (
            fetch_test_scalar(test_url, main_url, "SELECT version_num FROM alembic_version") == HEAD
        )
    finally:
        run_alembic(test_url, "upgrade", HEAD)
    if app is not None:
        await app.state.engine.dispose()


async def test_migration_0010_rejects_invalid_representative_promotion(
    test_url: str, main_url: str, tmp_path
) -> None:
    run_alembic(test_url, "downgrade", "base")
    app = None
    try:
        run_alembic(test_url, "upgrade", HEAD)
        app = s07_app(test_url, OWNER_A, storage_dir=tmp_path / "storage")
        duplicate_content = (
            "Promote Co is hiring a Backend Engineer for services.\n\n"
            "Requirements (required):\n- Python engineering experience.\n"
        )
        async with asgi_client(app) as client:
            space = await create_workspace(client, "S07 0010 trigger")
            await import_source(
                client,
                space["id"],
                kind="vacancy",
                title="Promote A",
                content=duplicate_content,
                metadata={"language": "en"},
            )
            await import_source(
                client,
                space["id"],
                kind="vacancy",
                title="Promote A copy",
                content=duplicate_content,
                metadata={"language": "en"},
            )
            report = await create_report(client, space["id"], "trigger-0010")
        document_id = fetch_test_scalar(
            test_url,
            main_url,
            "SELECT id::text FROM career_report_documents "
            f"WHERE report_id = '{report['report_id']}' LIMIT 1",
        )
        target_source = fetch_test_scalar(
            test_url,
            main_url,
            "SELECT source_id::text FROM career_report_versions "
            f"WHERE document_id = '{document_id}' AND NOT representative AND NOT evidence_lost "
            "LIMIT 1",
        )
        target_version = fetch_test_scalar(
            test_url,
            main_url,
            "SELECT source_version_id::text FROM career_report_versions "
            f"WHERE document_id = '{document_id}' AND NOT representative AND NOT evidence_lost "
            "LIMIT 1",
        )
        target_revision = fetch_test_scalar(
            test_url,
            main_url,
            "SELECT revision::text FROM career_report_versions "
            f"WHERE document_id = '{document_id}' AND NOT representative AND NOT evidence_lost "
            "LIMIT 1",
        )
        with pytest.raises(SQLAlchemyError):
            execute_test_sql(
                test_url,
                main_url,
                "UPDATE career_report_documents SET "
                f"representative_source_id = '{target_source}', "
                f"representative_version_id = '{target_version}', "
                f"representative_revision = {target_revision}, role = 'Tampered' "
                f"WHERE id = '{document_id}'",
            )
        assert (
            fetch_test_scalar(
                test_url,
                main_url,
                f"SELECT role FROM career_report_documents WHERE id = '{document_id}'",
            )
            != "Tampered"
        )
        with pytest.raises(SQLAlchemyError):
            execute_test_sql(
                test_url,
                main_url,
                "UPDATE career_report_versions SET representative = false "
                f"WHERE document_id = '{document_id}' AND representative AND NOT evidence_lost",
            )
    finally:
        run_alembic(test_url, "upgrade", HEAD)
    if app is not None:
        await app.state.engine.dispose()


async def test_migration_0011_rejects_existing_inconsistent_representative(
    test_url: str, main_url: str, tmp_path
) -> None:
    run_alembic(test_url, "downgrade", "base")
    app = None
    try:
        run_alembic(test_url, "upgrade", "0010_s07_hardening")
        app = s07_app(test_url, OWNER_A, storage_dir=tmp_path / "storage")
        async with asgi_client(app) as client:
            space = await create_workspace(client, "S07 0011 validation")
            await import_source(
                client,
                space["id"],
                kind="vacancy",
                title="Validation vacancy",
                content=(
                    "Validation Co is hiring a Backend Engineer for services.\n\n"
                    "Requirements (required):\n- Python engineering experience.\n"
                ),
                metadata={"language": "en"},
            )
            report = await create_report(client, space["id"], "validation-0011")
        representative_id = fetch_test_scalar(
            test_url,
            main_url,
            "SELECT v.id::text FROM career_report_versions v "
            "JOIN career_report_documents d ON d.id = v.document_id "
            f"WHERE d.report_id = '{report['report_id']}' "
            "AND v.representative AND NOT v.evidence_lost LIMIT 1",
        )
        execute_test_sql(
            test_url,
            main_url,
            "UPDATE career_report_versions SET representative = false "
            f"WHERE id = '{representative_id}'",
        )
        with pytest.raises(SQLAlchemyError):
            run_alembic(test_url, "upgrade", HEAD)
        execute_test_sql(
            test_url,
            main_url,
            "UPDATE career_report_versions SET representative = true "
            f"WHERE id = '{representative_id}'",
        )
        run_alembic(test_url, "upgrade", HEAD)
        assert (
            fetch_test_scalar(test_url, main_url, "SELECT version_num FROM alembic_version") == HEAD
        )
    finally:
        run_alembic(test_url, "upgrade", HEAD)
    if app is not None:
        await app.state.engine.dispose()


async def test_migration_0008_triggers_downgrade_refusal_and_clean_downgrade(
    test_url: str, main_url: str, tmp_path
) -> None:
    run_alembic(test_url, "downgrade", "base")
    try:
        run_alembic(test_url, "upgrade", HEAD)
        app = s07_app(test_url, OWNER_A, storage_dir=tmp_path / "storage")
        async with asgi_client(app) as client:
            space = await create_workspace(client, "S07 migration")
            await import_source(
                client,
                space["id"],
                kind="vacancy",
                title="Migration vacancy",
                content=(
                    "Migrate Corp is hiring a Backend Engineer for services.\n\n"
                    "Work mode: remote. Posted: 2026-11-01.\n\n"
                    "Requirements (required):\n- Python engineering experience.\n"
                ),
                metadata={"language": "en"},
            )
            report = await create_report(client, space["id"], "migration-1")
        report_id = report["report_id"]
        requirement_id = fetch_test_scalar(
            test_url,
            main_url,
            "SELECT r.id::text FROM career_report_requirements r JOIN career_reports cr "
            f"ON cr.id = r.report_id WHERE cr.id = '{report_id}' LIMIT 1",
        )
        evidence_id = fetch_test_scalar(
            test_url,
            main_url,
            f"SELECT id::text FROM requirement_evidence WHERE requirement_id = '{requirement_id}' "
            "LIMIT 1",
        )
        document_id = fetch_test_scalar(
            test_url,
            main_url,
            f"SELECT document_id::text FROM requirement_evidence WHERE id = '{evidence_id}'",
        )
        with pytest.raises(SQLAlchemyError):
            execute_test_sql(
                test_url,
                main_url,
                f"UPDATE requirement_evidence SET quote = 'tampered' WHERE id = '{evidence_id}'",
            )
        with pytest.raises(SQLAlchemyError):
            execute_test_sql(
                test_url,
                main_url,
                f"UPDATE career_report_documents SET role = 'Tampered' WHERE id = '{document_id}'",
            )
        with pytest.raises(SQLAlchemyError):
            execute_test_sql(
                test_url,
                main_url,
                "UPDATE career_report_documents SET "
                f"representative_revision = representative_revision + 1, role = 'Tampered' "
                f"WHERE id = '{document_id}'",
            )
        with pytest.raises(SQLAlchemyError):
            execute_test_sql(
                test_url,
                main_url,
                "UPDATE career_report_requirements SET skill_id = 'go' "
                f"WHERE id = '{requirement_id}'",
            )
        with pytest.raises(SQLAlchemyError):
            execute_test_sql(test_url, main_url, "DELETE FROM career_reports")
        with pytest.raises(RuntimeError):
            run_alembic(test_url, "downgrade", PREVIOUS)
        assert (
            fetch_test_scalar(test_url, main_url, "SELECT version_num FROM alembic_version") == HEAD
        )
        for table in S07_TABLES:
            assert _table_exists(test_url, main_url, table) is True
        execute_test_sql(
            test_url,
            main_url,
            "TRUNCATE TABLE career_report_profile_evidence, requirement_evidence, "
            "requirement_overrides, career_report_requirements, career_report_versions, "
            "career_report_documents, career_reports CASCADE",
        )
        run_alembic(test_url, "downgrade", PREVIOUS)
        for table in S07_TABLES:
            assert _table_exists(test_url, main_url, table) is False
        assert (
            fetch_test_scalar(test_url, main_url, "SELECT version_num FROM alembic_version")
            == PREVIOUS
        )
        run_alembic(test_url, "upgrade", "head")
        assert (
            fetch_test_scalar(test_url, main_url, "SELECT version_num FROM alembic_version") == HEAD
        )
    finally:
        run_alembic(test_url, "upgrade", "head")
    await app.state.engine.dispose()


async def test_migration_0012_repairs_legacy_null_override_and_enforces_shape(
    test_url: str, main_url: str, tmp_path
) -> None:
    run_alembic(test_url, "downgrade", "base")
    app = None
    try:
        run_alembic(test_url, "upgrade", "0011_s07_rep_consistency")
        app = s07_app(test_url, OWNER_A, storage_dir=tmp_path / "storage")
        async with asgi_client(app) as client:
            space = await create_workspace(client, "S07 0012 override shape")
            await import_source(
                client,
                space["id"],
                kind="vacancy",
                title="Override shape vacancy",
                content=(
                    "Shape Co is hiring a Backend Engineer for services.\n\n"
                    "Requirements (required):\n- Python engineering experience.\n"
                ),
                metadata={"language": "en"},
            )
            report = await create_report(client, space["id"], "shape-0012")
        requirement_id = fetch_test_scalar(
            test_url,
            main_url,
            "SELECT r.id::text FROM career_report_requirements r JOIN career_reports cr "
            f"ON cr.id = r.report_id WHERE cr.id = '{report['report_id']}' LIMIT 1",
        )
        execute_test_sql(
            test_url,
            main_url,
            "UPDATE career_report_requirements SET reviewer_value = 'preferred', "
            "effective_priority = NULL, expected_version = 2, "
            "applied_override_version = NULL, updated_at = clock_timestamp() "
            f"WHERE id = '{requirement_id}'",
        )
        assert (
            fetch_test_scalar(
                test_url,
                main_url,
                "SELECT reviewer_value || ':' || coalesce(effective_priority, 'NULL') || ':' || "
                "expected_version || ':' || coalesce(applied_override_version::text, 'NULL') "
                f"FROM career_report_requirements WHERE id = '{requirement_id}'",
            )
            == "preferred:NULL:2:NULL"
        )
        run_alembic(test_url, "upgrade", HEAD)
        assert (
            fetch_test_scalar(test_url, main_url, "SELECT version_num FROM alembic_version") == HEAD
        )
        assert (
            fetch_test_scalar(
                test_url,
                main_url,
                "SELECT reviewer_value || ':' || effective_priority || ':' || "
                "expected_version || ':' || applied_override_version "
                f"FROM career_report_requirements WHERE id = '{requirement_id}'",
            )
            == "preferred:preferred:2:2"
        )
        with pytest.raises(SQLAlchemyError):
            execute_test_sql(
                test_url,
                main_url,
                "UPDATE career_report_requirements SET reviewer_value = 'ambiguous', "
                "effective_priority = 'ambiguous', expected_version = 3, "
                "applied_override_version = NULL, updated_at = clock_timestamp() "
                f"WHERE id = '{requirement_id}'",
            )
        with pytest.raises(SQLAlchemyError):
            execute_test_sql(
                test_url,
                main_url,
                "UPDATE career_report_requirements SET reviewer_value = 'ambiguous', "
                "effective_priority = NULL, expected_version = 3, "
                "applied_override_version = 3, updated_at = clock_timestamp() "
                f"WHERE id = '{requirement_id}'",
            )
        execute_test_sql(
            test_url,
            main_url,
            "UPDATE career_report_requirements SET reviewer_value = 'ambiguous', "
            "effective_priority = 'ambiguous', expected_version = 3, "
            "applied_override_version = 3, updated_at = clock_timestamp() "
            f"WHERE id = '{requirement_id}'",
        )
        assert (
            fetch_test_scalar(
                test_url,
                main_url,
                "SELECT reviewer_value || ':' || effective_priority || ':' || "
                "expected_version || ':' || applied_override_version "
                f"FROM career_report_requirements WHERE id = '{requirement_id}'",
            )
            == "ambiguous:ambiguous:3:3"
        )
        run_alembic(test_url, "downgrade", "0011_s07_rep_consistency")
        assert (
            fetch_test_scalar(test_url, main_url, "SELECT version_num FROM alembic_version")
            == "0011_s07_rep_consistency"
        )
        run_alembic(test_url, "upgrade", HEAD)
        assert (
            fetch_test_scalar(test_url, main_url, "SELECT version_num FROM alembic_version") == HEAD
        )
    finally:
        run_alembic(test_url, "upgrade", "head")
    if app is not None:
        await app.state.engine.dispose()


async def test_migration_0012_repairs_lost_legacy_override_row(
    test_url: str, main_url: str, tmp_path
) -> None:
    run_alembic(test_url, "downgrade", "base")
    app = None
    try:
        run_alembic(test_url, "upgrade", "0011_s07_rep_consistency")
        app = s07_app(test_url, OWNER_A, storage_dir=tmp_path / "storage")
        async with asgi_client(app) as client:
            space = await create_workspace(client, "S07 0012 lost override shape")
            source = await import_source(
                client,
                space["id"],
                kind="vacancy",
                title="Lost shape vacancy",
                content=(
                    "Lost Co is hiring a Backend Engineer for services.\n\n"
                    "Requirements (required):\n- Python engineering experience.\n"
                ),
                metadata={"language": "en"},
            )
            report = await create_report(client, space["id"], "lost-shape-0012")
        requirement_id = fetch_test_scalar(
            test_url,
            main_url,
            "SELECT r.id::text FROM career_report_requirements r JOIN career_reports cr "
            f"ON cr.id = r.report_id WHERE cr.id = '{report['report_id']}' LIMIT 1",
        )
        execute_test_sql(
            test_url,
            main_url,
            "UPDATE career_report_requirements SET reviewer_value = 'preferred', "
            "effective_priority = NULL, expected_version = 2, "
            "applied_override_version = NULL, updated_at = clock_timestamp() "
            f"WHERE id = '{requirement_id}'",
        )
        async with asgi_client(app) as client:
            deleted = await client.delete(f"/api/v1/sources/{source['id']}")
            assert deleted.status_code == 200, deleted.text
        assert (
            fetch_test_scalar(
                test_url,
                main_url,
                "SELECT evidence_lost FROM career_report_requirements "
                f"WHERE id = '{requirement_id}'",
            )
            is True
        )
        run_alembic(test_url, "upgrade", HEAD)
        assert (
            fetch_test_scalar(
                test_url,
                main_url,
                "SELECT evidence_lost::text || ':' || reviewer_value || ':' || "
                "effective_priority || ':' || expected_version || ':' || "
                "applied_override_version "
                f"FROM career_report_requirements WHERE id = '{requirement_id}'",
            )
            == "true:preferred:preferred:2:2"
        )
        assert (
            fetch_test_scalar(test_url, main_url, "SELECT version_num FROM alembic_version") == HEAD
        )
    finally:
        run_alembic(test_url, "upgrade", "head")
    if app is not None:
        await app.state.engine.dispose()
