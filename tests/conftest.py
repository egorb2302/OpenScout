import asyncio
from collections.abc import Iterator

import pytest

from scout.config import Settings
from scout.seed import seed_database
from tests.support import (
    assert_safe_test_database,
    reset_test_schema,
    truncate_corpus,
)


@pytest.fixture(scope="session")
def urls() -> tuple[str, str]:
    settings = Settings()
    test_url = settings.test_database_url
    if not test_url:
        raise RuntimeError("SCOUT_TEST_DATABASE_URL is required for tests")
    return test_url, settings.database_url


@pytest.fixture(scope="session", autouse=True)
def migrated_db(urls: tuple[str, str]) -> Iterator[None]:
    test_url, main_url = urls
    reset_test_schema(test_url, main_url)
    yield


@pytest.fixture(autouse=True)
def clean_corpus(urls: tuple[str, str]) -> Iterator[None]:
    test_url, main_url = urls
    truncate_corpus(test_url, main_url)
    yield


@pytest.fixture
def test_url(urls: tuple[str, str]) -> str:
    return urls[0]


@pytest.fixture
def main_url(urls: tuple[str, str]) -> str:
    return urls[1]


@pytest.fixture
def seeded_url(urls: tuple[str, str]) -> str:
    test_url, main_url = urls
    truncate_corpus(test_url, main_url)
    result = asyncio.run(seed_database(test_url))
    assert result["ok"] is True
    assert result["inserted"] == 45
    assert_safe_test_database(test_url, main_url)
    return test_url
