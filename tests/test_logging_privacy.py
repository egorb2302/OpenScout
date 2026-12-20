import io
import json
import logging
from collections.abc import Iterator
from contextlib import contextmanager
from uuid import UUID

import httpx

from scout.api.main import create_app
from scout.corpus.generator import load_corpus
from scout.sources.adapter import PullAck
from tests.support import (
    ALEMBIC_SCRIPT_LOCATION,
    HEX_REQUEST_ID,
    UvicornTestServer,
    asgi_client,
    make_settings,
)


@contextmanager
def capture_root_logs() -> Iterator[io.StringIO]:
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setLevel(logging.INFO)
    root = logging.getLogger()
    old_level = root.level
    root.setLevel(logging.INFO)
    root.addHandler(handler)
    httpx_logger = logging.getLogger("httpx")
    old_httpx_level = httpx_logger.level
    httpx_logger.setLevel(logging.WARNING)
    try:
        yield stream
    finally:
        httpx_logger.setLevel(old_httpx_level)
        root.removeHandler(handler)
        root.setLevel(old_level)


def _assert_envelope(response: httpx.Response, expected_code: str) -> dict:
    body = response.json()
    assert body["code"] == expected_code
    assert isinstance(body["message"], str) and body["message"]
    assert isinstance(body["retryable"], bool)
    assert body["request_id"] == response.headers["X-Request-ID"]
    assert HEX_REQUEST_ID.match(body["request_id"])
    return body


def test_logs_and_error_responses_do_not_leak_sentinels(seeded_url: str) -> None:
    sentinels = [
        "SENTINEL_QUERY_KIND_111",
        "SENTINEL_PATH_ID_222",
        "SENTINEL_PULL_PATH_333",
        "SENTINEL_HEADER_ID_444",
        "SENTINEL_BODY_QUESTION_555",
        "SENTINEL_ARRAY_INPUT_666",
        "SENTINEL_BODY_SPACE_777",
        "SENTINEL_ROUTE_888",
        "SENTINEL_QUERY_ROUTE_999",
        "SENTINEL_UNKNOWN_QUESTION_000",
    ]
    responses: list[httpx.Response] = []
    app = create_app(
        settings=make_settings(seeded_url, delay_ms=0),
        alembic_script_location=ALEMBIC_SCRIPT_LOCATION,
    )
    with capture_root_logs() as stream:
        with UvicornTestServer(app) as server:
            with httpx.Client(base_url=server.base_url, timeout=5.0) as client:
                r1 = client.get(
                    "/api/v1/demo/corpus",
                    params={"kind": sentinels[0]},
                )
                assert r1.status_code == 422
                body1 = _assert_envelope(r1, "validation_error")
                assert all(set(d) == {"loc", "type", "msg"} for d in body1["details"])
                responses.append(r1)

                r2 = client.get(f"/api/v1/demo/corpus/{sentinels[1]}")
                assert r2.status_code == 422
                body2 = _assert_envelope(r2, "validation_error")
                assert all(set(d) == {"loc", "type", "msg"} for d in body2["details"])
                responses.append(r2)

                r3 = client.post(f"/api/v1/demo/sources/{sentinels[2]}/pull")
                assert r3.status_code == 422
                _assert_envelope(r3, "validation_error")
                responses.append(r3)

                r4 = client.get(
                    "/api/v1/health/live",
                    headers={"X-Request-ID": sentinels[3]},
                )
                assert r4.status_code == 200
                assert HEX_REQUEST_ID.match(r4.headers["X-Request-ID"])
                assert r4.headers["X-Request-ID"] != sentinels[3]
                responses.append(r4)

                r5 = client.post(
                    "/api/v1/ask",
                    json={"question": sentinels[4], "space_id": None},
                )
                assert r5.status_code == 404
                _assert_envelope(r5, "demo_fixture_not_found")
                responses.append(r5)

                r6 = client.post(
                    "/api/v1/ask",
                    json={
                        "question": sentinels[9],
                        "space_id": sentinels[6],
                    },
                )
                assert r6.status_code == 422
                _assert_envelope(r6, "validation_error")
                responses.append(r6)

                r7 = client.post(
                    "/api/v1/ask",
                    json={"question": [sentinels[5]], "space_id": None},
                )
                assert r7.status_code == 422
                body7 = _assert_envelope(r7, "validation_error")
                assert all(set(d) == {"loc", "type", "msg"} for d in body7["details"])
                responses.append(r7)

                r8 = client.get(
                    f"/api/v1/{sentinels[7]}",
                    params={"probe": sentinels[8]},
                )
                assert r8.status_code == 404
                _assert_envelope(r8, "not_found")
                responses.append(r8)

            for response in responses:
                assert HEX_REQUEST_ID.match(response.headers["X-Request-ID"])
                for sentinel in sentinels:
                    assert sentinel not in response.text
        log_text = stream.getvalue()

    assert log_text.strip()
    assert "http_request" in log_text
    assert "/api/v1/demo/corpus/{version_id}" in log_text
    assert "/api/v1/demo/sources/{source_id}/pull" in log_text
    assert "<unmatched>" in log_text
    assert "Northwind Analytics" not in log_text
    for sentinel in sentinels:
        assert sentinel not in log_text
    assert "HTTP/1.1" not in log_text

    records = []
    for line in log_text.splitlines():
        line = line.strip()
        if line.startswith("{"):
            payload = json.loads(line)
            if payload.get("event") == "http_request":
                records.append(payload)
    assert len(records) >= len(responses)
    allowed_keys = {
        "event",
        "request_id",
        "method",
        "route_template",
        "status",
        "duration_ms",
        "mode",
    }
    for record in records:
        assert set(record) == allowed_keys
        assert HEX_REQUEST_ID.match(record["request_id"])
        assert record["mode"] == "demo"
        assert record["method"] in {"GET", "POST"}
        assert record["route_template"].startswith("/api/v1/") or record["route_template"] == (
            "<unmatched>"
        )
        assert isinstance(record["duration_ms"], (int, float))


class RaisingAdapter:
    async def pull(self, source_id: UUID, content_hash: str, delay_ms: int) -> PullAck:
        raise RuntimeError("SENTINEL_EXCEPTION_SECRET")


async def test_unhandled_error_is_generic_and_content_free(seeded_url: str) -> None:
    sentinel = "SENTINEL_EXCEPTION_SECRET"
    source = next(doc for doc in load_corpus() if doc.kind == "note" and doc.revision == 1)
    app = create_app(
        settings=make_settings(seeded_url, delay_ms=0),
        adapter=RaisingAdapter(),
        alembic_script_location=ALEMBIC_SCRIPT_LOCATION,
    )
    with capture_root_logs() as stream:
        async with asgi_client(app) as client:
            response = await client.post(f"/api/v1/demo/sources/{source.source_id}/pull")
        log_text = stream.getvalue()
    assert response.status_code == 500
    body = response.json()
    assert body == {
        "code": "internal_error",
        "message": "Internal server error",
        "retryable": True,
        "request_id": response.headers["X-Request-ID"],
    }
    assert sentinel not in response.text
    assert sentinel not in log_text
    assert "RuntimeError" in log_text
