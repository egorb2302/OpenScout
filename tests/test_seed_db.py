import asyncio
import json

import pytest
from sqlalchemy.exc import SQLAlchemyError

from scout.corpus.generator import load_corpus
from scout.seed import check_database, main, seed_database
from tests.support import execute_test_sql, execute_test_sql_params, fetch_test_scalar

GOLDEN_DIGEST = "sha256:26c8a37cc0ffb8d0e838cfeb4ad0833559121d0f4308a2556825ca68251433a8"


def _seed(url: str) -> dict:
    return asyncio.run(seed_database(url))


def _check(url: str) -> dict:
    return asyncio.run(check_database(url))


def _set_immutability_trigger(test_url: str, main_url: str, enabled: bool) -> None:
    action = "ENABLE" if enabled else "DISABLE"
    execute_test_sql(
        test_url,
        main_url,
        f"ALTER TABLE demo_documents {action} TRIGGER USER",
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

    assert fetch_test_scalar(test_url, main_url, "SELECT count(*) FROM demo_documents") == 45
    assert (
        fetch_test_scalar(
            test_url, main_url, "SELECT count(DISTINCT source_id) FROM demo_documents"
        )
        == 40
    )
    assert (
        fetch_test_scalar(
            test_url, main_url, "SELECT count(DISTINCT content_hash) FROM demo_documents"
        )
        == 44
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
    assert len(check["missing"]) == 45


def test_seed_rejects_missing_row_without_modifying_table(test_url: str, main_url: str) -> None:
    assert _seed(test_url)["ok"] is True
    _set_immutability_trigger(test_url, main_url, False)
    try:
        execute_test_sql(
            test_url,
            main_url,
            "DELETE FROM demo_documents WHERE slug = 'vacancy-control-a'",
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
    assert len(result["audit"]["missing"]) == 1
    assert fetch_test_scalar(test_url, main_url, "SELECT count(*) FROM demo_documents") == 44


@pytest.mark.parametrize(
    ("sql", "expected_problem"),
    [
        (
            "UPDATE demo_documents SET metadata = metadata || "
            "'{\"scenario\": \"tampered\"}'::jsonb WHERE slug = 'vacancy-control-a'",
            "metadata_mismatch:vacancy-control-a",
        ),
        (
            "UPDATE demo_documents SET content = content || ' tampered' WHERE slug = 'vacancy-001'",
            "content_hash_mismatch:vacancy-001",
        ),
        (
            "UPDATE demo_documents SET title = 'Tampered title' WHERE slug = 'vacancy-001'",
            "title_mismatch:vacancy-001",
        ),
        (
            "UPDATE demo_documents SET corpus_revision = 's01-v2' WHERE slug = 'vacancy-002'",
            "corpus_revision_mismatch:vacancy-002",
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
    assert expected_problem in check["problems"]

    result = _seed(test_url)
    assert result["ok"] is False
    assert result["error"] == "corpus_mismatch"
    assert result["inserted"] == 0
    assert result["updated"] == 0
    assert fetch_test_scalar(test_url, main_url, "SELECT count(*) FROM demo_documents") == 45


def test_seed_detects_not_normalized_content(test_url: str, main_url: str) -> None:
    assert _seed(test_url)["ok"] is True
    _set_immutability_trigger(test_url, main_url, False)
    try:
        execute_test_sql(
            test_url,
            main_url,
            "UPDATE demo_documents SET content = content || '  ' WHERE slug = 'vacancy-control-a'",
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
            "UPDATE demo_documents SET metadata = '{\"score\": 1.5}'::jsonb "
            "WHERE slug = 'vacancy-001'",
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
    assert fetch_test_scalar(test_url, main_url, "SELECT count(*) FROM demo_documents") == 45


def test_metadata_object_constraint_blocks_array(test_url: str, main_url: str) -> None:
    assert _seed(test_url)["ok"] is True
    _set_immutability_trigger(test_url, main_url, False)
    try:
        with pytest.raises(SQLAlchemyError) as exc_info:
            execute_test_sql(
                test_url,
                main_url,
                "UPDATE demo_documents SET metadata = '[]'::jsonb WHERE slug = 'vacancy-control-a'",
            )
        assert "ck_demo_documents_metadata_object" in str(exc_info.value)
    finally:
        _set_immutability_trigger(test_url, main_url, True)


def test_metadata_array_corruption_is_detected(test_url: str, main_url: str) -> None:
    assert _seed(test_url)["ok"] is True
    target = next(doc for doc in load_corpus() if doc.slug == "vacancy-control-a-copy")
    pairs_json = json.dumps([[key, value] for key, value in target.metadata.items()])
    execute_test_sql(
        test_url,
        main_url,
        "ALTER TABLE demo_documents DROP CONSTRAINT ck_demo_documents_metadata_object",
    )
    _set_immutability_trigger(test_url, main_url, False)
    try:
        execute_test_sql_params(
            test_url,
            main_url,
            "UPDATE demo_documents SET metadata = CAST(:meta AS jsonb) WHERE slug = :slug",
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
        execute_test_sql(test_url, main_url, "TRUNCATE TABLE demo_documents")
        execute_test_sql(
            test_url,
            main_url,
            "ALTER TABLE demo_documents ADD CONSTRAINT ck_demo_documents_metadata_object "
            "CHECK (jsonb_typeof(metadata) = 'object')",
        )


def test_seed_detects_unexpected_row(test_url: str, main_url: str) -> None:
    assert _seed(test_url)["ok"] is True
    execute_test_sql(
        test_url,
        main_url,
        "INSERT INTO demo_documents "
        "(id, source_id, slug, kind, revision, title, content, content_hash, metadata, "
        "corpus_revision, synthetic, origin) VALUES "
        "('11111111-1111-5111-8111-111111111111', "
        "'22222222-2222-5222-8222-222222222222', 'vacancy-extra', 'vacancy', 1, "
        "'Extra', 'Extra content', repeat('a', 64), '{}'::jsonb, 's01-v1', true, 'synthetic')",
    )
    check = _check(test_url)
    assert check["ok"] is False
    assert check["unexpected"] == ["11111111-1111-5111-8111-111111111111"]
    result = _seed(test_url)
    assert result["ok"] is False
    assert result["error"] == "corpus_mismatch"
    assert len(result["audit"]["unexpected"]) == 1
    assert fetch_test_scalar(test_url, main_url, "SELECT count(*) FROM demo_documents") == 46


def test_immutability_trigger_blocks_update_and_delete(test_url: str, main_url: str) -> None:
    assert _seed(test_url)["ok"] is True
    with pytest.raises(SQLAlchemyError) as update_exc:
        execute_test_sql(
            test_url,
            main_url,
            "UPDATE demo_documents SET title = 'Changed' WHERE slug = 'vacancy-001'",
        )
    assert "immutable" in str(update_exc.value).lower()
    with pytest.raises(SQLAlchemyError) as delete_exc:
        execute_test_sql(
            test_url,
            main_url,
            "DELETE FROM demo_documents WHERE slug = 'vacancy-001'",
        )
    assert "immutable" in str(delete_exc.value).lower()
    assert _check(test_url)["ok"] is True


def test_atomic_seed_rolls_back_on_mid_seed_failure(test_url: str, main_url: str) -> None:
    execute_test_sql(
        test_url,
        main_url,
        """
        CREATE OR REPLACE FUNCTION test_fail_seed() RETURNS trigger AS $$
        BEGIN
            IF NEW.slug = 'profile-course-rag-intro' THEN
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
        "CREATE TRIGGER trg_test_fail_seed BEFORE INSERT ON demo_documents "
        "FOR EACH ROW EXECUTE FUNCTION test_fail_seed()",
    )
    try:
        result = _seed(test_url)
        assert result["ok"] is False
        assert result["error"] == "seed_failed"
        assert result["inserted"] == 0
        assert fetch_test_scalar(test_url, main_url, "SELECT count(*) FROM demo_documents") == 0
    finally:
        execute_test_sql(
            test_url, main_url, "DROP TRIGGER IF EXISTS trg_test_fail_seed ON demo_documents"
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
    assert fetch_test_scalar(test_url, main_url, "SELECT count(*) FROM demo_documents") == 45
    assert _check(test_url)["ok"] is True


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

    _set_immutability_trigger(test_url, main_url, False)
    try:
        execute_test_sql(
            test_url,
            main_url,
            "UPDATE demo_documents SET title = 'Changed' WHERE slug = 'vacancy-001'",
        )
    finally:
        _set_immutability_trigger(test_url, main_url, True)
    assert main(["--check"]) == 1
    check_failed = json.loads(capsys.readouterr().out)
    assert check_failed["ok"] is False
    assert "title_mismatch:vacancy-001" in check_failed["problems"]

    assert main([]) == 2
    mismatch = json.loads(capsys.readouterr().out)
    assert mismatch["error"] == "corpus_mismatch"
    assert mismatch["ok"] is False
