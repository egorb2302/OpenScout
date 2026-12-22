from typing import Any
from uuid import UUID

from fastapi import FastAPI

from scout.api.main import create_app
from scout.corpus.ids import LOCAL_OWNER_ID
from tests.support import ALEMBIC_SCRIPT_LOCATION, make_settings


def app_for(
    test_url: str,
    owner_id: UUID | None = None,
    *,
    storage_dir: Any = None,
    job_lease_seconds: int | None = None,
    job_max_attempts: int | None = None,
    parse_timeout_seconds: float | None = None,
    embedding_dimension: int | None = None,
    embedding_model: str | None = None,
    chunk_max_tokens: int | None = None,
    chunk_overlap_tokens: int | None = None,
    embedding_cache_batch_size: int | None = None,
) -> FastAPI:
    return create_app(
        settings=make_settings(
            test_url,
            owner_id=owner_id,
            storage_dir=storage_dir,
            job_lease_seconds=job_lease_seconds,
            job_max_attempts=job_max_attempts,
            parse_timeout_seconds=parse_timeout_seconds,
            embedding_dimension=embedding_dimension,
            embedding_model=embedding_model,
            chunk_max_tokens=chunk_max_tokens,
            chunk_overlap_tokens=chunk_overlap_tokens,
            embedding_cache_batch_size=embedding_cache_batch_size,
        ),
        alembic_script_location=ALEMBIC_SCRIPT_LOCATION,
    )


OWNER_A = LOCAL_OWNER_ID
OWNER_B = UUID("1f0e2d3c-4b5a-4968-8776-655443322110")


def main_url_from_env() -> str:
    import os

    return os.environ["SCOUT_DATABASE_URL"]


TEXT_A = (
    "Synthetic vacancy A.\n\nRequirements (required):\n- Python engineering experience.\n\n"
    "Nice to have (preferred):\n- Experience evaluating RAG pipelines."
)
TEXT_B = (
    "Synthetic vacancy B.\n\nRequirements (required):\n- Python engineering experience.\n"
    "- RAG evaluation experience."
)
TEXT_C = "Synthetic vacancy C.\n\nRequirements (required):\n- TypeScript frontend experience."


async def create_workspace(
    client: Any,
    title: str = "Career space",
    template: str = "career_intelligence",
) -> dict[str, Any]:
    response = await client.post("/api/v1/spaces", json={"title": title, "template": template})
    assert response.status_code == 201, response.text
    return response.json()


async def import_source(
    client: Any,
    space_id: str,
    *,
    kind: str = "vacancy",
    title: str = "Synthetic vacancy",
    content: str = TEXT_A,
    source_uri: str | None = None,
    metadata: dict[str, Any] | None = None,
) -> dict[str, Any]:
    body: dict[str, Any] = {"kind": kind, "title": title, "content": content}
    if source_uri is not None:
        body["source_uri"] = source_uri
    if metadata is not None:
        body["metadata"] = metadata
    response = await client.post(f"/api/v1/spaces/{space_id}/sources/import-text", json=body)
    assert response.status_code == 201, response.text
    return response.json()
