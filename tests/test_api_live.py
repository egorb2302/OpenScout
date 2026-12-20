from uuid import uuid4

from scout.api.main import create_app
from tests.support import ALEMBIC_SCRIPT_LOCATION, asgi_client, make_settings

RU_QUESTION = "Где от меня требуют опыт оценки RAG и что из моих работ это подтверждает?"
EN_QUESTION = "Where do they require experience evaluating RAG and what in my work confirms it?"


def _live_app(test_url: str):
    return create_app(
        settings=make_settings(test_url, mode="live"),
        alembic_script_location=ALEMBIC_SCRIPT_LOCATION,
    )


async def test_live_meta_is_coherent(seeded_url: str) -> None:
    app = _live_app(seeded_url)
    async with asgi_client(app) as client:
        response = await client.get("/api/v1/meta")
        assert response.status_code == 200
        body = response.json()
        assert body["mode"] == "live"
        assert body["demo_available"] is False
        assert body["live_available"] is False
        assert body["model_available"] is False
        assert body["spec_revision"] == "0.1"
        assert body["corpus_revision"] == "s01-v1"
        assert body["corpus"]["seeded"] is True
        assert body["corpus"]["integrity"] == "ok"


async def test_live_ask_returns_503_for_every_question(seeded_url: str) -> None:
    app = _live_app(seeded_url)
    async with asgi_client(app) as client:
        for question in (RU_QUESTION, EN_QUESTION, "Unknown question in live mode"):
            response = await client.post(
                "/api/v1/ask", json={"question": question, "space_id": None}
            )
            assert response.status_code == 503
            body = response.json()
            assert body == {
                "code": "live_unavailable",
                "message": "Live model integration is not available in Scout S01.",
                "retryable": False,
                "request_id": response.headers["X-Request-ID"],
            }
            assert "answer" not in body
            assert "citations" not in body
            assert "simulated" not in body


async def test_live_demo_routes_return_409(seeded_url: str) -> None:
    app = _live_app(seeded_url)
    async with asgi_client(app) as client:
        calls = [
            client.get("/api/v1/demo/corpus"),
            client.get(f"/api/v1/demo/corpus/{uuid4()}"),
            client.post(f"/api/v1/demo/sources/{uuid4()}/pull"),
        ]
        for call in calls:
            response = await call
            assert response.status_code == 409
            body = response.json()
            assert body["code"] == "demo_mode_required"
            assert body["message"] == "This endpoint is available only in demo mode."
            assert body["retryable"] is False
            assert body["request_id"] == response.headers["X-Request-ID"]

        assert (await client.get("/api/v1/health/live")).status_code == 200
        assert (await client.get("/api/v1/health/ready")).status_code == 200


async def test_live_ask_still_validates_request_body(seeded_url: str) -> None:
    app = _live_app(seeded_url)
    async with asgi_client(app) as client:
        response = await client.post(
            "/api/v1/ask",
            json={"question": RU_QUESTION, "space_id": "not-null"},
        )
        assert response.status_code == 422
        assert response.json()["code"] == "validation_error"
