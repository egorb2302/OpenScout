from pathlib import Path
from typing import Any

from scout.api.main import create_app
from tests.s02_support import OWNER_A
from tests.support import ALEMBIC_SCRIPT_LOCATION, asgi_client, make_settings


def _web_app(test_url: str, dist: Path | None) -> Any:
    settings_kwargs: dict[str, Any] = {
        "storage_dir": Path(".local/scout-storage-test"),
    }
    if dist is not None:
        settings_kwargs["web_dist_dir"] = dist
    return create_app(
        settings=make_settings(test_url, owner_id=OWNER_A, **settings_kwargs),
        alembic_script_location=ALEMBIC_SCRIPT_LOCATION,
    )


def _write_dist(root: Path) -> Path:
    dist = root / "dist"
    assets = dist / "assets"
    assets.mkdir(parents=True)
    (dist / "index.html").write_text(
        "<!doctype html><html><head><title>Scout build</title></head>"
        '<body><div id="root"></div><script src="/assets/app-abc123.js"></script></body></html>',
        encoding="utf-8",
    )
    (assets / "app-abc123.js").write_text("console.log('scout');\n", encoding="utf-8")
    (assets / "style-def456.css").write_text("body{margin:0}\n", encoding="utf-8")
    (root / "secret.txt").write_text("outside-secret-value", encoding="utf-8")
    return dist


async def test_spa_serving_static_headers_and_api_errors(test_url: str, tmp_path: Path) -> None:
    dist = _write_dist(tmp_path)
    app = _web_app(test_url, dist)
    async with asgi_client(app) as client:
        root = await client.get("/")
        assert root.status_code == 200
        assert root.headers["content-type"].startswith("text/html")
        assert root.headers["cache-control"] == "no-store"
        assert "Scout build" in root.text

        route = await client.get("/spaces/11111111-1111-4111-8111-111111111111/materials")
        assert route.status_code == 200
        assert route.headers["cache-control"] == "no-store"
        assert "Scout build" in route.text

        asset = await client.get("/assets/app-abc123.js")
        assert asset.status_code == 200
        assert asset.text.rstrip() == "console.log('scout');"
        assert asset.headers["cache-control"] == "public, max-age=31536000, immutable"
        css = await client.get("/assets/style-def456.css")
        assert css.status_code == 200
        assert css.headers["cache-control"] == "public, max-age=31536000, immutable"

        missing_asset = await client.get("/assets/missing.js")
        assert missing_asset.status_code == 404
        assert missing_asset.json()["code"] == "not_found"
        assert "Scout build" not in missing_asset.text

        unknown_api = await client.get("/api/v1/does-not-exist")
        assert unknown_api.status_code == 404
        assert unknown_api.json()["code"] == "not_found"
        assert "Scout build" not in unknown_api.text

        method_spa = await client.post("/spaces/one/materials", json={})
        assert method_spa.status_code == 405
        assert method_spa.json()["code"] == "method_not_allowed"

        method_api = await client.post("/api/v1/health/live")
        assert method_api.status_code == 405
        assert method_api.json()["code"] == "method_not_allowed"

        live = await client.get("/api/v1/health/live")
        assert live.status_code == 200
        assert live.json()["status"] == "live"
        meta = await client.get("/api/v1/meta")
        assert meta.status_code == 200
        assert meta.json()["mode"] == "demo"
        assert meta.json()["demo_available"] is True

        traversal = await client.get("/%2e%2e/secret.txt")
        assert traversal.status_code == 404
        assert "outside-secret-value" not in traversal.text
        encoded_traversal = await client.get("/assets/..%2f..%2fsecret.txt")
        assert encoded_traversal.status_code == 404
        assert "outside-secret-value" not in encoded_traversal.text
        query = await client.get("/?file=../../secret.txt")
        assert query.status_code == 200
        assert "outside-secret-value" not in query.text
        assert "Scout build" in query.text


async def test_missing_dist_keeps_api_and_returns_json_404(test_url: str, tmp_path: Path) -> None:
    empty = tmp_path / "empty-dist"
    empty.mkdir()
    app = _web_app(test_url, empty)
    async with asgi_client(app) as client:
        root = await client.get("/")
        assert root.status_code == 404
        assert root.json()["code"] == "not_found"
        materials = await client.get("/spaces/one/materials")
        assert materials.status_code == 404
        assert materials.json()["code"] == "not_found"
        live = await client.get("/api/v1/health/live")
        assert live.status_code == 200
        asset = await client.get("/assets/app-abc123.js")
        assert asset.status_code == 404
        assert asset.json()["code"] == "not_found"


async def test_dist_without_assets_directory_still_serves_index(
    test_url: str, tmp_path: Path
) -> None:
    dist = tmp_path / "dist-no-assets"
    dist.mkdir()
    (dist / "index.html").write_text("<!doctype html><title>No assets</title>", encoding="utf-8")
    app = _web_app(test_url, dist)
    async with asgi_client(app) as client:
        root = await client.get("/")
        assert root.status_code == 200
        assert "No assets" in root.text
        missing = await client.get("/assets/app.js")
        assert missing.status_code == 404
        assert missing.json()["code"] == "not_found"
        api = await client.get("/api/v1/meta")
        assert api.status_code == 200
        assert api.json()["corpus"]["synthetic"] is True


async def test_head_and_query_on_spa_route(test_url: str, tmp_path: Path) -> None:
    dist = _write_dist(tmp_path)
    app = _web_app(test_url, dist)
    async with asgi_client(app) as client:
        index = await client.get("/materials?kind=vacancy")
        assert index.status_code == 200
        assert index.headers["cache-control"] == "no-store"
        api_method = await client.put("/api/v1/spaces")
        assert api_method.status_code == 405
        assert api_method.json()["code"] == "method_not_allowed"
