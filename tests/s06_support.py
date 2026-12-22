from typing import Any

from fastapi import FastAPI

from tests.s02_support import OWNER_A
from tests.s05_support import indexed_source, s05_app


def s06_app(test_url: str, owner_id: Any = OWNER_A, **kwargs: Any) -> FastAPI:
    return s05_app(test_url, owner_id, **kwargs)


async def search(client: Any, space_id: str, query: str, **body: Any) -> dict[str, Any]:
    payload = {"query": query}
    payload.update(body)
    response = await client.post(f"/api/v1/spaces/{space_id}/search", json=payload)
    assert response.status_code == 200, response.text
    return response.json()


async def compare(client: Any, space_id: str, query: str, **body: Any) -> dict[str, Any]:
    payload = {"query": query}
    payload.update(body)
    response = await client.post(f"/api/v1/spaces/{space_id}/search/compare", json=payload)
    assert response.status_code == 200, response.text
    return response.json()


__all__ = ["compare", "indexed_source", "s06_app", "search"]
