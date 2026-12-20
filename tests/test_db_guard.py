import pytest
from sqlalchemy.engine import make_url

from tests.support import DatabaseGuardError, assert_safe_test_database


def test_guard_rejects_main_database_name(urls: tuple[str, str]) -> None:
    test_url, main_url = urls
    with pytest.raises(DatabaseGuardError, match="matches the main"):
        assert_safe_test_database(main_url, main_url)
    assert make_url(test_url).database != make_url(main_url).database


def test_guard_rejects_non_test_suffix(urls: tuple[str, str]) -> None:
    test_url, main_url = urls
    parsed = make_url(test_url)
    other_url = parsed.set(database="scout_other").render_as_string(hide_password=False)
    with pytest.raises(DatabaseGuardError, match="_test"):
        assert_safe_test_database(other_url, main_url)


def test_guard_rejects_missing_database_name(urls: tuple[str, str]) -> None:
    test_url, main_url = urls
    parsed = make_url(test_url)
    empty_url = parsed.set(database="").render_as_string(hide_password=False)
    with pytest.raises(DatabaseGuardError):
        assert_safe_test_database(empty_url, main_url)


def test_guard_accepts_valid_test_database(urls: tuple[str, str]) -> None:
    test_url, main_url = urls
    actual = assert_safe_test_database(test_url, main_url)
    assert actual == make_url(test_url).database
