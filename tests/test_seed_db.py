import asyncio
import json
from uuid import uuid4

import pytest
from sqlalchemy.exc import SQLAlchemyError

from scout.corpus.generator import load_corpus
from scout.corpus.ids import DEMO_WORKSPACE_ID, LOCAL_OWNER_ID
from scout.seed import check_database, main, seed_database
from tests.support import execute_test_sql, execute_test_sql_params, fetch_test_scalar

GOLDEN_DIGEST = "sha256:26c8a37cc0ffb8d0e838cfeb4ad0833559121d0f4308a2556825ca68251433a8"
DEMO_ID = str(DEMO_WORKSPACE_ID)
COURSE_VERSION_ID = "1aed8c14-7e6f-5a68-a469-20e740ebcc3a"


def _seed(url: str) -> dict:
    return asyncio.run(seed_database(url))


def _check(url: str) -> dict:
    return asyncio.run(check_database(url))


def _set_immutability_trigger(test_url: str, main_url: str, enabled: bool) -> None:
    action = "ENABLE" if enabled else "DISABLE"
    execute_test_sql(test_url, main_url, f"ALTER TABLE source_versions {action} TRIGGER USER")
    execute_test_sql(test_url, main_url, f"ALTER TABLE contents {action} TRIGGER USER")


def _truncate_all(test_url: str, main_url: str) -> None:
    execute_test_sql(
        test_url,
        main_url,
        "TRUNCATE TABLE source_versions, sources, contents, workspaces CASCADE",
    )


def test_seed_twice_gives_same_corpus(test_url: str, main_url: str) -> None:
    first = _seed(test_url)
    assert first["ok"] is True
    assert first["inserted"] == 45
    assert first["updated"] == 0
    assert first["unchanged"] == 0
    assert first["corpus_digest"] == GOLDEN_DIGEST
    assert first["content_hashes"] == 44
    assert first["counts"]["total"] == 45
    assert first["counts"]["sources"] == 40
    assert first["counts"]["by_kind"]["vacancy"] == 30

    second = _seed(test_url)
    assert second["ok"] is True
    assert second["inserted"] == 0
    assert second["updated"] == 0
    assert second["unchanged"] == 45
    assert second["corpus_digest"] == first["corpus_digest"] == GOLDEN_DIGEST
    assert second["audit"]["integrity"] == "ok"
    assert second["audit"]["missing"] == []
    assert second["audit"]["unexpected"] == []
    assert second["audit"]["problems"] == []

    assert fetch_test_scalar(test_url, main_url, "SELECT count(*) FROM source_versions") == 45
    assert fetch_test_scalar(test_url, main_url, "SELECT count(*) FROM sources") == 40
    assert fetch_test_scalar(test_url, main_url, "SELECT count(*) FROM contents") == 44
    assert fetch_test_scalar(test_url, main_url, "SELECT count(*) FROM workspaces") == 1
    assert fetch_test_scalar(
        test_url,
        main_url,
        f"SELECT owner_id::text FROM workspaces WHERE id = '{DEMO_ID}'",
    ) == str(LOCAL_OWNER_ID)
    assert (
        fetch_test_scalar(
            test_url,
            main_url,
            f"SELECT template FROM workspaces WHERE id = '{DEMO_ID}'",
        )
        == "demo"
    )
    assert (
        fetch_test_scalar(
            test_url,
            main_url,
            "SELECT count(*) FROM sources s WHERE s.id <> s.current_version_id "
            "AND NOT EXISTS (SELECT 1 FROM source_versions v WHERE v.id = s.current_version_id)",
        )
        == 0
    )

    check = _check(test_url)
    assert check["ok"] is True
    assert check["integrity"] == "ok"
    assert check["corpus_digest"] == GOLDEN_DIGEST
    assert check["actual_digest"] == GOLDEN_DIGEST
    assert check["missing"] == []
    assert check["unexpected"] == []
    assert check["problems"] == []


def test_check_reports_empty_corpus(test_url: str) -> None:
    check = _check(test_url)
    assert check["ok"] is False
    assert check["integrity"] == "empty"
    assert check["actual_digest"] is None
    assert check["counts"]["total"] == 0
    assert check["problems"] == []


def test_seed_rejects_missing_row_without_modifying_table(test_url: str, main_url: str) -> None:
    assert _seed(test_url)["ok"] is True
    _set_immutability_trigger(test_url, main_url, False)
    try:
        execute_test_sql(
            test_url,
            main_url,
            "DELETE FROM source_versions WHERE id = (SELECT v.id FROM source_versions v "
            "JOIN sources s ON s.id = v.source_id "
            "WHERE s.slug = 'note-target-role' AND v.revision = 1)",
        )
    finally:
        _set_immutability_trigger(test_url, main_url, True)

    check = _check(test_url)
    assert check["ok"] is False
    assert check["integrity"] == "mismatch"
    assert len(check["missing"]) == 1

    result = _seed(test_url)
    assert result["ok"] is False
    assert result["error"] == "corpus_mismatch"
    assert result["inserted"] == 0
    assert any("missing_version:note-target-role:v1" in p for p in result["audit"]["problems"])
    assert fetch_test_scalar(test_url, main_url, "SELECT count(*) FROM source_versions") == 44


@pytest.mark.parametrize(
    ("sql", "expected_problem"),
    [
        (
            "UPDATE source_versions SET metadata = metadata || "
            '\'{"scenario": "tampered"}\'::jsonb WHERE source_id = '
            "(SELECT id FROM sources WHERE slug = 'vacancy-control-a')",
            "metadata_mismatch:vacancy-control-a",
        ),
        (
            "UPDATE source_versions SET title = 'Tampered title' WHERE source_id = "
            "(SELECT id FROM sources WHERE slug = 'vacancy-001')",
            "version_field_mismatch:vacancy-001:title",
        ),
        (
            "UPDATE source_versions SET corpus_revision = 's01-v2' WHERE source_id = "
            "(SELECT id FROM sources WHERE slug = 'vacancy-002')",
            "version_field_mismatch:vacancy-002:corpus_revision",
        ),
        (
            "UPDATE sources SET title = 'Tampered source title' WHERE slug = 'vacancy-001'",
            "source_field_mismatch:vacancy-001:title",
        ),
        (
            "UPDATE contents SET normalized_text = normalized_text || ' tampered' "
            "WHERE content_hash = (SELECT v.content_hash FROM source_versions v "
            "JOIN sources s ON s.id = v.source_id WHERE s.slug = 'vacancy-001')",
            "content_text_mismatch:",
        ),
    ],
)
def test_seed_detects_corruption(
    test_url: str,
    main_url: str,
    sql: str,
    expected_problem: str,
) -> None:
    assert _seed(test_url)["ok"] is True
    _set_immutability_trigger(test_url, main_url, False)
    try:
        execute_test_sql(test_url, main_url, sql)
    finally:
        _set_immutability_trigger(test_url, main_url, True)

    check = _check(test_url)
    assert check["ok"] is False
    assert check["integrity"] == "mismatch"
    assert any(expected_problem in problem for problem in check["problems"])

    result = _seed(test_url)
    assert result["ok"] is False
    assert result["error"] == "corpus_mismatch"
    assert result["inserted"] == 0
    assert result["updated"] == 0
    assert fetch_test_scalar(test_url, main_url, "SELECT count(*) FROM source_versions") == 45


def test_seed_detects_not_normalized_content(test_url: str, main_url: str) -> None:
    assert _seed(test_url)["ok"] is True
    _set_immutability_trigger(test_url, main_url, False)
    try:
        execute_test_sql(
            test_url,
            main_url,
            "UPDATE contents SET normalized_text = normalized_text || '  ' "
            "WHERE content_hash = (SELECT v.content_hash FROM source_versions v "
            "JOIN sources s ON s.id = v.source_id WHERE s.slug = 'vacancy-control-a')",
        )
    finally:
        _set_immutability_trigger(test_url, main_url, True)
    check = _check(test_url)
    assert check["ok"] is False
    assert "not_normalized:vacancy-control-a" in check["problems"]


def test_seed_detects_float_metadata_without_crashing(test_url: str, main_url: str) -> None:
    assert _seed(test_url)["ok"] is True
    _set_immutability_trigger(test_url, main_url, False)
    try:
        execute_test_sql(
            test_url,
            main_url,
            "UPDATE source_versions SET metadata = '{\"score\": 1.5}'::jsonb "
            "WHERE source_id = (SELECT id FROM sources WHERE slug = 'vacancy-001')",
        )
    finally:
        _set_immutability_trigger(test_url, main_url, True)

    check = _check(test_url)
    assert check["ok"] is False
    assert check["integrity"] == "mismatch"
    assert check["actual_digest"] is None
    assert "actual_digest_uncomputable" in check["problems"]
    assert "metadata_mismatch:vacancy-001" in check["problems"]

    result = _seed(test_url)
    assert result["ok"] is False
    assert result["error"] == "corpus_mismatch"
    assert result["audit"]["actual_digest"] is None
    assert fetch_test_scalar(test_url, main_url, "SELECT count(*) FROM source_versions") == 45


def test_metadata_object_constraint_blocks_array(test_url: str, main_url: str) -> None:
    assert _seed(test_url)["ok"] is True
    _set_immutability_trigger(test_url, main_url, False)
    try:
        with pytest.raises(SQLAlchemyError) as exc_info:
            execute_test_sql(
                test_url,
                main_url,
                "UPDATE source_versions SET metadata = '[]'::jsonb "
                "WHERE source_id = (SELECT id FROM sources WHERE slug = 'vacancy-control-a')",
            )
        assert "ck_source_versions_metadata_object" in str(exc_info.value)
    finally:
        _set_immutability_trigger(test_url, main_url, True)


def test_metadata_array_corruption_is_detected(test_url: str, main_url: str) -> None:
    assert _seed(test_url)["ok"] is True
    target = next(doc for doc in load_corpus() if doc.slug == "vacancy-control-a-copy")
    pairs_json = json.dumps([[key, value] for key, value in target.metadata.items()])
    execute_test_sql(
        test_url,
        main_url,
        "ALTER TABLE source_versions DROP CONSTRAINT ck_source_versions_metadata_object",
    )
    _set_immutability_trigger(test_url, main_url, False)
    try:
        execute_test_sql_params(
            test_url,
            main_url,
            "UPDATE source_versions SET metadata = CAST(:meta AS jsonb) "
            "WHERE source_id = (SELECT id FROM sources WHERE slug = :slug)",
            {"meta": pairs_json, "slug": "vacancy-control-a-copy"},
        )
        _set_immutability_trigger(test_url, main_url, True)
        check = _check(test_url)
        assert check["ok"] is False
        assert check["integrity"] == "mismatch"
        assert "metadata_type_invalid:vacancy-control-a-copy" in check["problems"]
        assert "metadata_mismatch:vacancy-control-a-copy" in check["problems"]
        result = _seed(test_url)
        assert result["ok"] is False
        assert result["error"] == "corpus_mismatch"
        assert result["inserted"] == 0
    finally:
        _set_immutability_trigger(test_url, main_url, True)
        _truncate_all(test_url, main_url)
        execute_test_sql(
            test_url,
            main_url,
            "ALTER TABLE source_versions ADD CONSTRAINT ck_source_versions_metadata_object "
            "CHECK (jsonb_typeof(metadata) = 'object')",
        )


def test_seed_detects_unexpected_content_row(test_url: str, main_url: str) -> None:
    assert _seed(test_url)["ok"] is True
    execute_test_sql(
        test_url,
        main_url,
        f"INSERT INTO contents (workspace_id, content_hash, normalized_text) "
        f"VALUES ('{DEMO_ID}', repeat('b', 64), 'extra content')",
    )
    check = _check(test_url)
    assert check["ok"] is False
    assert check["integrity"] == "mismatch"
    assert any("extra_content:" in problem for problem in check["problems"])
    result = _seed(test_url)
    assert result["ok"] is False
    assert result["error"] == "corpus_mismatch"
    assert result["inserted"] == 0
    assert fetch_test_scalar(test_url, main_url, "SELECT count(*) FROM contents") == 45


def test_seed_detects_empty_source_wrong_pointer_and_workspace_corruption(
    test_url: str,
    main_url: str,
) -> None:
    assert _seed(test_url)["ok"] is True
    extra_source_id = str(uuid4())
    execute_test_sql(
        test_url,
        main_url,
        f"INSERT INTO sources (id, workspace_id, owner_id, kind, title) "
        f"VALUES ('{extra_source_id}', '{DEMO_ID}', '{LOCAL_OWNER_ID}', 'note', 'Empty')",
    )
    check_empty_source = _check(test_url)
    assert check_empty_source["ok"] is False
    assert f"extra_source:{extra_source_id}" in check_empty_source["problems"]
    assert f"empty_source:unknown:{extra_source_id}" in check_empty_source["problems"]
    assert _seed(test_url)["error"] == "corpus_mismatch"
    execute_test_sql(test_url, main_url, f"DELETE FROM sources WHERE id = '{extra_source_id}'")

    execute_test_sql(
        test_url,
        main_url,
        "UPDATE sources SET current_version_id = "
        "(SELECT v.id FROM source_versions v WHERE v.workspace_id = sources.workspace_id "
        "AND v.source_id = sources.id AND v.revision = 1) "
        "WHERE slug = 'note-target-role'",
    )
    check_pointer = _check(test_url)
    assert check_pointer["ok"] is False
    assert "source_field_mismatch:note-target-role:current_version_id" in check_pointer["problems"]
    assert _seed(test_url)["error"] == "corpus_mismatch"

    execute_test_sql(
        test_url,
        main_url,
        f"UPDATE workspaces SET title = 'Changed demo' WHERE id = '{DEMO_ID}'",
    )
    check_workspace = _check(test_url)
    assert check_workspace["ok"] is False
    assert "workspace_title_mismatch" in check_workspace["problems"]
    assert _seed(test_url)["error"] == "corpus_mismatch"


def test_workspace_demo_template_binding_constraint(test_url: str, main_url: str) -> None:
    assert _seed(test_url)["ok"] is True
    with pytest.raises(SQLAlchemyError) as exc_info:
        execute_test_sql(
            test_url,
            main_url,
            f"UPDATE workspaces SET template = 'custom' WHERE id = '{DEMO_ID}'",
        )
    assert "ck_workspaces_demo_template_binding" in str(exc_info.value)
    with pytest.raises(SQLAlchemyError) as exc_info_other:
        execute_test_sql(
            test_url,
            main_url,
            f"INSERT INTO workspaces (id, owner_id, title, template) "
            f"VALUES ('{uuid4()}', '{LOCAL_OWNER_ID}', 'Fake demo', 'demo')",
        )
    assert "ck_workspaces_demo_template_binding" in str(exc_info_other.value)


def test_immutability_trigger_blocks_update_and_delete(test_url: str, main_url: str) -> None:
    assert _seed(test_url)["ok"] is True
    with pytest.raises(SQLAlchemyError) as update_exc:
        execute_test_sql(
            test_url,
            main_url,
            "UPDATE source_versions SET title = 'Changed' WHERE source_id = "
            "(SELECT id FROM sources WHERE slug = 'vacancy-001')",
        )
    assert "immutable" in str(update_exc.value).lower()
    with pytest.raises(SQLAlchemyError) as delete_exc:
        execute_test_sql(
            test_url,
            main_url,
            "DELETE FROM source_versions WHERE source_id = "
            "(SELECT id FROM sources WHERE slug = 'vacancy-001')",
        )
    assert "source cleanup" in str(delete_exc.value).lower()
    with pytest.raises(SQLAlchemyError) as content_update_exc:
        execute_test_sql(
            test_url,
            main_url,
            "UPDATE contents SET normalized_text = 'Changed'",
        )
    assert "immutable" in str(content_update_exc.value).lower()
    with pytest.raises(SQLAlchemyError) as content_delete_exc:
        execute_test_sql(test_url, main_url, "DELETE FROM contents")
    assert "cleanup" in str(content_delete_exc.value).lower()
    assert _check(test_url)["ok"] is True


def test_atomic_seed_rolls_back_on_mid_seed_failure(test_url: str, main_url: str) -> None:
    execute_test_sql(
        test_url,
        main_url,
        f"""
        CREATE OR REPLACE FUNCTION test_fail_seed() RETURNS trigger AS $$
        BEGIN
            IF NEW.id = '{COURSE_VERSION_ID}'::uuid THEN
                RAISE EXCEPTION 'forced failure';
            END IF;
            RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
        """,
    )
    execute_test_sql(
        test_url,
        main_url,
        "CREATE TRIGGER trg_test_fail_seed BEFORE INSERT ON source_versions "
        "FOR EACH ROW EXECUTE FUNCTION test_fail_seed()",
    )
    try:
        result = _seed(test_url)
        assert result["ok"] is False
        assert result["error"] == "seed_failed"
        assert result["inserted"] == 0
        assert fetch_test_scalar(test_url, main_url, "SELECT count(*) FROM source_versions") == 0
        assert fetch_test_scalar(test_url, main_url, "SELECT count(*) FROM sources") == 0
        assert fetch_test_scalar(test_url, main_url, "SELECT count(*) FROM contents") == 0
        assert fetch_test_scalar(test_url, main_url, "SELECT count(*) FROM workspaces") == 0
    finally:
        execute_test_sql(
            test_url,
            main_url,
            "DROP TRIGGER IF EXISTS trg_test_fail_seed ON source_versions",
        )
        execute_test_sql(test_url, main_url, "DROP FUNCTION IF EXISTS test_fail_seed()")
    recovered = _seed(test_url)
    assert recovered["ok"] is True
    assert recovered["inserted"] == 45


def test_concurrent_first_seed_serializes(test_url: str, main_url: str) -> None:
    async def run_two() -> list[dict]:
        first, second = await asyncio.gather(seed_database(test_url), seed_database(test_url))
        return [first, second]

    results = asyncio.run(run_two())
    assert all(result["ok"] is True for result in results)
    assert sorted(result["inserted"] for result in results) == [0, 45]
    assert sorted(result["unchanged"] for result in results) == [0, 45]
    inserted = next(result for result in results if result["inserted"] == 45)
    replay = next(result for result in results if result["inserted"] == 0)
    assert inserted["corpus_digest"] == replay["corpus_digest"] == GOLDEN_DIGEST
    assert fetch_test_scalar(test_url, main_url, "SELECT count(*) FROM source_versions") == 45
    assert fetch_test_scalar(test_url, main_url, "SELECT count(*) FROM workspaces") == 1
    assert _check(test_url)["ok"] is True


def test_seed_preserves_personal_workspaces(test_url: str, main_url: str) -> None:
    personal_id = str(uuid4())
    execute_test_sql(
        test_url,
        main_url,
        f"INSERT INTO workspaces (id, owner_id, title, template) "
        f"VALUES ('{personal_id}', '{LOCAL_OWNER_ID}', 'Personal', 'custom')",
    )
    result = _seed(test_url)
    assert result["ok"] is True
    assert result["inserted"] == 45
    assert fetch_test_scalar(test_url, main_url, "SELECT count(*) FROM workspaces") == 2
    assert (
        fetch_test_scalar(
            test_url,
            main_url,
            f"SELECT title FROM workspaces WHERE id = '{personal_id}'",
        )
        == "Personal"
    )
    assert fetch_test_scalar(test_url, main_url, "SELECT count(*) FROM source_versions") == 45


def test_seed_cli_exit_codes(
    test_url: str,
    main_url: str,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("SCOUT_DATABASE_URL", test_url)
    monkeypatch.setenv("SCOUT_TEST_DATABASE_URL", test_url)
    monkeypatch.setenv("SCOUT_MODE", "demo")
    monkeypatch.setenv("SCOUT_DEMO_SOURCE_DELAY_MS", "0")

    assert main([]) == 0
    first = json.loads(capsys.readouterr().out)
    assert first["ok"] is True
    assert first["inserted"] == 45

    assert main([]) == 0
    second = json.loads(capsys.readouterr().out)
    assert second["ok"] is True
    assert second["inserted"] == 0
    assert second["unchanged"] == 45

    assert main(["--check"]) == 0
    check = json.loads(capsys.readouterr().out)
    assert check["ok"] is True
    assert check["integrity"] == "ok"

    execute_test_sql(
        test_url,
        main_url,
        "UPDATE sources SET title = 'Changed' WHERE slug = 'vacancy-001'",
    )
    assert main(["--check"]) == 1
    check_failed = json.loads(capsys.readouterr().out)
    assert check_failed["ok"] is False
    assert "source_field_mismatch:vacancy-001:title" in check_failed["problems"]

    assert main([]) == 2
    mismatch = json.loads(capsys.readouterr().out)
    assert mismatch["error"] == "corpus_mismatch"
    assert mismatch["ok"] is False
