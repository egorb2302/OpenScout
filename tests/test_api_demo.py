from importlib import resources
from uuid import UUID, uuid4

import pytest

from scout.api import main as main_module
from scout.api.main import create_app
from scout.corpus.fixtures import FixtureBundle, load_fixture_bundle, parse_fixture_bundle
from scout.corpus.generator import load_corpus
from scout.sources.adapter import PullAck
from tests.support import (
    ALEMBIC_SCRIPT_LOCATION,
    HEX_REQUEST_ID,
    asgi_client,
    execute_test_sql,
    make_settings,
)

GOLDEN_DIGEST = "sha256:26c8a37cc0ffb8d0e838cfeb4ad0833559121d0f4308a2556825ca68251433a8"
RU_QUESTION = "Где от меня требуют опыт оценки RAG и что из моих работ это подтверждает?"
EN_QUESTION = "Where do they require experience evaluating RAG and what in my work confirms it?"


def _app(test_url: str, **kwargs: object):
    return create_app(
        settings=make_settings(test_url),
        alembic_script_location=ALEMBIC_SCRIPT_LOCATION,
        **kwargs,
    )


def _corrupted_bundle(kind: str) -> FixtureBundle:
    bundle = load_fixture_bundle()
    entry = bundle.entries[0].model_copy(deep=True)
    first = entry.citations[0]
    corpus_revision = bundle.corpus_revision
    fixture_revision = bundle.fixture_revision
    if kind == "wrong_source":
        first = first.model_copy(update={"source_id": uuid4()})
    elif kind == "wrong_revision":
        first = first.model_copy(update={"revision": 2})
    elif kind == "wrong_hash":
        first = first.model_copy(update={"content_hash": "0" * 64})
    elif kind == "negative_start":
        first = first.model_copy(update={"char_start": -1})
    elif kind == "end_too_large":
        first = first.model_copy(update={"char_end": 100000})
    elif kind == "zero_length":
        first = first.model_copy(update={"char_start": 292, "char_end": 292})
    elif kind == "reversed_bounds":
        first = first.model_copy(update={"char_start": 440, "char_end": 292})
    elif kind == "empty_quote":
        first = first.model_copy(update={"quote": ""})
    elif kind == "whitespace_quote":
        first = first.model_copy(update={"quote": "   "})
    elif kind == "wrong_quote":
        first = first.model_copy(update={"quote": f"x{first.quote}"})
    elif kind == "unknown_version":
        first = first.model_copy(update={"version_id": uuid4()})
    elif kind == "bundle_revision":
        corpus_revision = "s01-v999"
    elif kind == "wrong_fixture_revision":
        fixture_revision = "s01-fixtures-v999"
    else:
        raise ValueError(kind)
    modified_entry = entry.model_copy(update={"citations": [first, *entry.citations[1:]]})
    return FixtureBundle(
        fixture_revision=fixture_revision,
        corpus_revision=corpus_revision,
        entries=[modified_entry],
    )


async def test_meta_demo_is_coherent(seeded_url: str) -> None:
    app = _app(seeded_url)
    async with asgi_client(app) as client:
        response = await client.get("/api/v1/meta")
        assert response.status_code == 200
        body = response.json()
        assert body["mode"] == "demo"
        assert body["spec_revision"] == "0.1"
        assert body["corpus_revision"] == "s01-v1"
        assert body["demo_available"] is True
        assert body["live_available"] is False
        assert body["model_available"] is False
        assert body["runtime"] == {"active_demo_pulls": 0, "pull_started_count": 0}
        corpus = body["corpus"]
        assert corpus["synthetic"] is True
        assert corpus["origin"] == "synthetic"
        assert corpus["corpus_revision"] == "s01-v1"
        assert corpus["seeded"] is True
        assert corpus["integrity"] == "ok"
        assert corpus["counts"]["total"] == 45
        assert corpus["counts"]["sources"] == 40
        assert corpus["counts"]["content_hashes"] == 44
        assert corpus["counts"]["by_kind"] == {
            "vacancy": 30,
            "resume": 1,
            "project": 3,
            "course": 1,
            "note": 10,
        }
        assert corpus["expected_digest"] == GOLDEN_DIGEST
        assert corpus["actual_digest"] == GOLDEN_DIGEST


async def test_corpus_list_filters_pagination_and_provenance(seeded_url: str) -> None:
    app = _app(seeded_url)
    async with asgi_client(app) as client:
        response = await client.get("/api/v1/demo/corpus", params={"limit": 100})
        assert response.status_code == 200
        body = response.json()
        assert body["synthetic"] is True
        assert body["origin"] == "synthetic"
        assert body["corpus_revision"] == "s01-v1"
        assert body["seeded"] is True
        assert body["integrity"] == "ok"
        assert len(body["items"]) == 45
        assert body["pagination"] == {"limit": 100, "offset": 0, "total": 45}
        for item in body["items"]:
            assert item["synthetic"] is True
            assert item["origin"] == "synthetic"
            assert item["corpus_revision"] == "s01-v1"
            assert UUID(item["id"])
            assert UUID(item["source_id"])

        by_slug = {item["slug"]: item for item in body["items"]}
        doc_a = by_slug["vacancy-control-a"]
        doc_a_copy = by_slug["vacancy-control-a-copy"]
        assert doc_a["source_id"] != doc_a_copy["source_id"]
        assert doc_a["id"] != doc_a_copy["id"]
        assert doc_a["content"] == doc_a_copy["content"]
        assert doc_a["content_hash"] == doc_a_copy["content_hash"]

        notes = await client.get("/api/v1/demo/corpus", params={"kind": "note", "limit": 100})
        assert notes.status_code == 200
        note_items = notes.json()["items"]
        assert len(note_items) == 10
        assert notes.json()["pagination"]["total"] == 10
        assert all(item["kind"] == "note" for item in note_items)

        course = await client.get("/api/v1/demo/corpus", params={"kind": "course"})
        assert course.status_code == 200
        assert len(course.json()["items"]) == 1
        assert course.json()["items"][0]["metadata"]["evidence_type"] == "coursework"
        assert course.json()["items"][0]["metadata"]["commercial"] is False

        note_source = UUID(note_items[0]["source_id"])
        by_source = await client.get(
            "/api/v1/demo/corpus",
            params={"source_id": str(note_source), "limit": 100},
        )
        assert by_source.status_code == 200
        revisions = by_source.json()["items"]
        assert len(revisions) == 2
        assert sorted(item["revision"] for item in revisions) == [1, 2]
        assert len({item["source_id"] for item in revisions}) == 1
        assert {item["content"] for item in revisions} == {i["content"] for i in revisions}
        assert revisions[0]["content"] != revisions[1]["content"]

        page = await client.get("/api/v1/demo/corpus", params={"limit": 10, "offset": 40})
        assert page.status_code == 200
        page_body = page.json()
        assert len(page_body["items"]) == 5
        assert page_body["pagination"] == {"limit": 10, "offset": 40, "total": 45}

        beyond = await client.get("/api/v1/demo/corpus", params={"limit": 10, "offset": 100})
        assert beyond.status_code == 200
        assert beyond.json()["items"] == []
        assert beyond.json()["pagination"] == {"limit": 10, "offset": 100, "total": 45}


async def test_corpus_detail_and_errors(seeded_url: str) -> None:
    app = _app(seeded_url)
    async with asgi_client(app) as client:
        listing = (await client.get("/api/v1/demo/corpus", params={"kind": "course"})).json()
        item = listing["items"][0]
        detail = await client.get(f"/api/v1/demo/corpus/{item['id']}")
        assert detail.status_code == 200
        assert detail.json() == item

        missing = await client.get(f"/api/v1/demo/corpus/{uuid4()}")
        assert missing.status_code == 404
        envelope = missing.json()
        assert set(envelope) >= {"code", "message", "retryable", "request_id"}
        assert envelope["code"] == "not_found"
        assert envelope["retryable"] is False
        assert envelope["request_id"] == missing.headers["X-Request-ID"]
        assert HEX_REQUEST_ID.match(missing.headers["X-Request-ID"])

        sentinel = "SENTINEL_PATH_VALUE_123"
        invalid = await client.get(f"/api/v1/demo/corpus/{sentinel}")
        assert invalid.status_code == 422
        assert sentinel not in invalid.text
        body = invalid.json()
        assert body["code"] == "validation_error"
        assert body["message"] == "Request validation failed"
        assert body["retryable"] is False
        assert body["request_id"] == invalid.headers["X-Request-ID"]
        assert body["details"]
        assert all("input" not in detail for detail in body["details"])


async def test_filter_validation_negative(seeded_url: str) -> None:
    app = _app(seeded_url)
    async with asgi_client(app) as client:
        bad_requests = [
            {"kind": "SECRET_KIND_SENTINEL"},
            {"source_id": "not-a-uuid-SECRET"},
            {"limit": "0"},
            {"limit": "101"},
            {"limit": "abc"},
            {"limit": "-1"},
            {"offset": "-1"},
            {"offset": "abc"},
            {"offset": "2147483648"},
            {"offset": "9223372036854775808"},
        ]
        for params in bad_requests:
            response = await client.get("/api/v1/demo/corpus", params=params)
            assert response.status_code == 422, params
            body = response.json()
            assert body["code"] == "validation_error"
            assert body["retryable"] is False
            assert body["request_id"] == response.headers["X-Request-ID"]
            assert "SECRET" not in response.text
            assert all("input" not in detail for detail in body["details"])
            assert body["details"]
            assert all(set(detail) == {"loc", "type", "msg"} for detail in body["details"])


async def test_unknown_route_and_method_envelopes(seeded_url: str) -> None:
    app = _app(seeded_url)
    async with asgi_client(app) as client:
        unknown = await client.get("/api/v1/no-such-route")
        assert unknown.status_code == 404
        assert unknown.json()["code"] == "not_found"
        assert unknown.json()["request_id"] == unknown.headers["X-Request-ID"]

        wrong_method = await client.post("/api/v1/health/live")
        assert wrong_method.status_code == 405
        body = wrong_method.json()
        assert body["code"] == "method_not_allowed"
        assert body["retryable"] is False
        assert body["request_id"] == wrong_method.headers["X-Request-ID"]


async def test_ask_demo_fixture_success(seeded_url: str) -> None:
    app = _app(seeded_url)
    async with asgi_client(app) as client:
        for question in (RU_QUESTION, EN_QUESTION):
            response = await client.post(
                "/api/v1/ask", json={"question": question, "space_id": None}
            )
            assert response.status_code == 200
            body = response.json()
            assert body["synthetic"] is True
            assert body["simulated"] is True
            assert body["origin"] == "prerecorded"
            assert body["model_usage"] is None
            assert body["fixture_revision"] == "s01-fixtures-v1"
            assert body["corpus_revision"] == "s01-v1"
            assert body["fixture_id"] == "control-commercial-rag-v1"
            assert body["outcome"] == "insufficient_evidence"
            assert body["claims"][0]["status"] == "not_confirmed"
            assert body["missing_evidence"]
            assert len(body["citations"]) == 2
            for citation in body["citations"]:
                detail = await client.get(f"/api/v1/demo/corpus/{citation['version_id']}")
                assert detail.status_code == 200
                doc = detail.json()
                assert citation["source_id"] == doc["source_id"]
                assert citation["revision"] == doc["revision"]
                assert citation["content_hash"] == doc["content_hash"]
                assert citation["quote"].strip()
                assert 0 <= citation["char_start"] < citation["char_end"] <= len(doc["content"])
                assert (
                    doc["content"][citation["char_start"] : citation["char_end"]]
                    == citation["quote"]
                )

        unknown = await client.post("/api/v1/ask", json={"question": "Unknown demo question"})
        assert unknown.status_code == 404
        assert unknown.json()["code"] == "demo_fixture_not_found"
        assert "answer" not in unknown.json()

        blank = await client.post("/api/v1/ask", json={"question": "   "})
        assert blank.status_code == 422
        assert blank.json()["code"] == "validation_error"

        missing = await client.post("/api/v1/ask", json={})
        assert missing.status_code == 422
        assert missing.json()["code"] == "validation_error"

        too_long = await client.post("/api/v1/ask", json={"question": "x" * 2001})
        assert too_long.status_code == 422
        assert too_long.json()["code"] == "validation_error"

        sentinel = "SENTINEL_SPACE_ID_999"
        non_null_space = await client.post(
            "/api/v1/ask",
            json={"question": RU_QUESTION, "space_id": sentinel},
        )
        assert non_null_space.status_code == 422
        assert non_null_space.json()["code"] == "validation_error"
        assert sentinel not in non_null_space.text


@pytest.mark.parametrize(
    "kind",
    [
        "wrong_source",
        "wrong_revision",
        "wrong_hash",
        "negative_start",
        "end_too_large",
        "zero_length",
        "reversed_bounds",
        "empty_quote",
        "whitespace_quote",
        "wrong_quote",
        "unknown_version",
        "bundle_revision",
        "wrong_fixture_revision",
    ],
)
async def test_ask_corrupted_fixture_returns_409(seeded_url: str, kind: str) -> None:
    corrupted = _corrupted_bundle(kind)
    app = _app(seeded_url, fixtures=corrupted)
    async with asgi_client(app) as client:
        response = await client.post("/api/v1/ask", json={"question": RU_QUESTION})
        assert response.status_code == 409, kind
        body = response.json()
        assert body["code"] == "demo_corpus_unavailable"
        assert (
            body["message"] == "Demo corpus is unavailable or does not match the recorded answer."
        )
        assert body["retryable"] is False
        assert body["request_id"] == response.headers["X-Request-ID"]
        assert "answer" not in body
        assert "citations" not in body
        assert "claims" not in body


def _fixture_text_with_revision(revision: str) -> str:
    raw = (
        resources.files("scout.corpus")
        .joinpath("data")
        .joinpath("prerecorded_answers.v1.json")
        .read_text(encoding="utf-8")
    )
    return raw.replace('"fixture_revision": "s01-fixtures-v1"', f'"fixture_revision": "{revision}"')


async def test_app_starts_with_incompatible_fixture_file_and_replay_returns_409(
    seeded_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    incompatible = parse_fixture_bundle(_fixture_text_with_revision("s01-fixtures-v999"))
    monkeypatch.setattr(main_module, "load_fixture_bundle", lambda: incompatible)
    app = create_app(
        settings=make_settings(seeded_url),
        alembic_script_location=ALEMBIC_SCRIPT_LOCATION,
    )
    async with asgi_client(app) as client:
        assert (await client.get("/api/v1/health/live")).status_code == 200
        ready = await client.get("/api/v1/health/ready")
        assert ready.status_code == 200
        response = await client.post("/api/v1/ask", json={"question": RU_QUESTION})
        assert response.status_code == 409
        body = response.json()
        assert body["code"] == "demo_corpus_unavailable"
        assert body["retryable"] is False
        assert "answer" not in body
        assert "citations" not in body
        assert "claims" not in body


async def test_ask_unseeded_corpus_fails_without_answer(test_url: str) -> None:
    app = _app(test_url)
    async with asgi_client(app) as client:
        response = await client.post("/api/v1/ask", json={"question": RU_QUESTION})
        assert response.status_code == 409
        body = response.json()
        assert body["code"] == "demo_corpus_unavailable"
        assert "answer" not in body
        assert "citations" not in body


async def test_ask_partial_corpus_fails_without_answer(
    seeded_url: str,
    main_url: str,
) -> None:
    execute_test_sql(
        seeded_url,
        main_url,
        "ALTER TABLE source_versions DISABLE TRIGGER USER",
    )
    try:
        execute_test_sql(
            seeded_url,
            main_url,
            "DELETE FROM source_versions WHERE id = (SELECT v.id FROM source_versions v "
            "JOIN sources s ON s.id = v.source_id "
            "WHERE s.slug = 'note-target-role' AND v.revision = 1)",
        )
    finally:
        execute_test_sql(
            seeded_url,
            main_url,
            "ALTER TABLE source_versions ENABLE TRIGGER USER",
        )
    app = _app(seeded_url)
    async with asgi_client(app) as client:
        response = await client.post("/api/v1/ask", json={"question": RU_QUESTION})
        assert response.status_code == 409
        body = response.json()
        assert body["code"] == "demo_corpus_unavailable"
        assert "answer" not in body
        assert "citations" not in body


async def test_pull_selects_latest_revision(seeded_url: str) -> None:
    app = _app(seeded_url)
    async with asgi_client(app) as client:
        listing = (await client.get("/api/v1/demo/corpus", params={"limit": 100})).json()["items"]
        notes = [item for item in listing if item["kind"] == "note"]
        note_sources = {item["source_id"] for item in notes}
        assert len(note_sources) == 5
        for source_id in note_sources:
            response = await client.post(f"/api/v1/demo/sources/{source_id}/pull")
            assert response.status_code == 200
            body = response.json()
            expected = max(
                (item for item in notes if item["source_id"] == source_id),
                key=lambda item: item["revision"],
            )
            assert body["revision"] == 2
            assert body["version_id"] == expected["id"]
            assert body["content_hash"] == expected["content_hash"]
            assert body["source_id"] == source_id
            assert body["synthetic"] is True
            assert body["origin"] == "synthetic"
            assert body["corpus_revision"] == "s01-v1"
            assert body["unchanged"] is True
            assert body["delay_ms"] == 0
            assert body["elapsed_ms"] >= 0

        vacancy = next(item for item in listing if item["slug"] == "vacancy-control-a")
        single = await client.post(f"/api/v1/demo/sources/{vacancy['source_id']}/pull")
        assert single.status_code == 200
        assert single.json()["revision"] == 1
        assert single.json()["version_id"] == vacancy["id"]

        missing = await client.post(f"/api/v1/demo/sources/{uuid4()}/pull")
        assert missing.status_code == 404
        assert missing.json()["code"] == "not_found"

        sentinel = "SENTINEL_PULL_ID"
        invalid = await client.post(f"/api/v1/demo/sources/{sentinel}/pull")
        assert invalid.status_code == 422
        assert sentinel not in invalid.text


class WrongSourceAckAdapter:
    async def pull(self, source_id: UUID, content_hash: str, delay_ms: int) -> PullAck:
        return PullAck(source_id=uuid4(), content_hash=content_hash, unchanged=True)


async def test_pull_rejects_wrong_source_ack(seeded_url: str) -> None:
    source = next(doc for doc in load_corpus() if doc.kind == "note" and doc.revision == 2)
    app = _app(seeded_url, adapter=WrongSourceAckAdapter())
    async with asgi_client(app) as client:
        response = await client.post(f"/api/v1/demo/sources/{source.source_id}/pull")
        assert response.status_code == 500
        body = response.json()
        assert body["code"] == "internal_error"
        assert body["message"] == "Source pull acknowledgement did not match the requested source."
        assert body["retryable"] is True
        assert body["request_id"] == response.headers["X-Request-ID"]


async def test_float_metadata_corruption_returns_409_and_mismatch_meta(
    seeded_url: str,
    main_url: str,
) -> None:
    execute_test_sql(
        seeded_url,
        main_url,
        "ALTER TABLE source_versions DISABLE TRIGGER USER",
    )
    try:
        execute_test_sql(
            seeded_url,
            main_url,
            "UPDATE source_versions SET metadata = '{\"score\": 1.5}'::jsonb "
            "WHERE source_id = (SELECT id FROM sources WHERE slug = 'vacancy-001')",
        )
    finally:
        execute_test_sql(
            seeded_url,
            main_url,
            "ALTER TABLE source_versions ENABLE TRIGGER USER",
        )
    app = _app(seeded_url)
    async with asgi_client(app) as client:
        ask_response = await client.post("/api/v1/ask", json={"question": RU_QUESTION})
        assert ask_response.status_code == 409
        assert ask_response.json()["code"] == "demo_corpus_unavailable"
        assert "answer" not in ask_response.json()

        meta_response = await client.get("/api/v1/meta")
        assert meta_response.status_code == 200
        corpus = meta_response.json()["corpus"]
        assert corpus["integrity"] == "mismatch"
        assert corpus["actual_digest"] is None


async def test_meta_and_empty_corpus_before_seed(test_url: str) -> None:
    app = _app(test_url)
    async with asgi_client(app) as client:
        meta = await client.get("/api/v1/meta")
        assert meta.status_code == 200
        meta_body = meta.json()
        assert meta_body["mode"] == "demo"
        assert meta_body["demo_available"] is True
        assert meta_body["live_available"] is False
        assert meta_body["model_available"] is False
        corpus = meta_body["corpus"]
        assert corpus["seeded"] is False
        assert corpus["integrity"] == "empty"
        assert corpus["counts"]["total"] == 0
        assert corpus["actual_digest"] is None
        assert corpus["expected_digest"] == GOLDEN_DIGEST

        listing = await client.get("/api/v1/demo/corpus")
        assert listing.status_code == 200
        body = listing.json()
        assert body["seeded"] is False
        assert body["integrity"] == "empty"
        assert body["items"] == []
        assert body["pagination"] == {"limit": 50, "offset": 0, "total": 0}

        missing = await client.get(f"/api/v1/demo/corpus/{uuid4()}")
        assert missing.status_code == 404
        assert missing.json()["code"] == "not_found"
