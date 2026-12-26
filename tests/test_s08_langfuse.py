import json
import time
from uuid import UUID

import pytest

from scout.config import Settings
from scout.evaluation.errors import EvaluationError
from scout.evaluation.langfuse import build_otlp_payload, export_langfuse
from scout.evaluation.runner import run_evaluation
from scout.evaluation.traces import TraceRecorder
from tests.s08_support import RecordingServer, make_eval_settings, prepare_eval_workspace


def _settings(**overrides):
    kwargs = {
        "_env_file": None,
        "database_url": "postgresql+asyncpg://scout:scout@127.0.0.1:55432/scout_test",
    }
    kwargs.update(overrides)
    return Settings(**kwargs)


def test_langfuse_settings_validation_and_secret_handling() -> None:
    settings = _settings(
        langfuse_enabled=True,
        langfuse_base_url="https://cloud.langfuse.com/",
        langfuse_project_id=" lf-project-123 ",
        langfuse_secret_key=" sk-lf-secret ",
        langfuse_timeout_seconds=0.5,
    )
    assert settings.langfuse_base_url == "https://cloud.langfuse.com"
    assert settings.langfuse_project_id == "lf-project-123"
    assert settings.langfuse_secret_text() == "sk-lf-secret"
    assert settings.langfuse_secret_key is not None
    assert "sk-lf-secret" not in repr(settings)
    assert settings.langfuse_configured is True
    assert _settings(langfuse_base_url="").langfuse_base_url is None
    assert _settings(langfuse_project_id="   ").langfuse_project_id is None
    assert _settings(langfuse_secret_key="   ").langfuse_secret_text() is None
    assert _settings(langfuse_enabled=False).langfuse_configured is False
    assert (
        _settings(
            langfuse_base_url="https://cloud.langfuse.com",
            langfuse_secret_key="sk-lf-secret",
        ).langfuse_configured
        is False
    )
    with pytest.raises(ValueError):
        _settings(langfuse_base_url="http://example.com")
    with pytest.raises(ValueError):
        _settings(langfuse_base_url="https://user:pass@example.com")
    with pytest.raises(ValueError):
        _settings(langfuse_base_url="https://example.com?x=1")
    with pytest.raises(ValueError):
        _settings(langfuse_base_url="ftp://example.com")
    with pytest.raises(ValueError):
        _settings(langfuse_project_id="bad\nkey")
    with pytest.raises(ValueError):
        _settings(langfuse_project_id="проект")
    with pytest.raises(ValueError):
        _settings(langfuse_secret_key="bad\x00key")
    with pytest.raises(ValueError):
        _settings(langfuse_secret_key="sk-lf-секрет")
    with pytest.raises(ValueError):
        _settings(langfuse_base_url="http://127.0.0.1:notaport")
    with pytest.raises(ValueError):
        _settings(langfuse_base_url="http://127.0.0.1:99999")
    with pytest.raises(ValueError):
        _settings(live_model_base_url="http://127.0.0.1:notaport")
    with pytest.raises(ValueError):
        _settings(langfuse_timeout_seconds=0.1)
    with pytest.raises(ValueError):
        _settings(langfuse_timeout_seconds=31)


def test_otlp_payload_envelope_and_attributes_are_redacted() -> None:
    run_id = UUID("12345678-1234-4234-8234-123456789abc")
    recorder = TraceRecorder(run_id)
    recorder.record("run_started", stage="run", status="started", counts={"questions_total": 1})
    recorder.record(
        "retrieval_completed",
        question_id="q-001",
        stage="retrieval",
        strategy="hybrid",
        reranker="none",
        split="held_out",
        status="ok",
        duration_ms=1.5,
        counts={"returned_count": 1, "answerable": 1},
        ids={"chunk_ids": ["11111111-1111-4111-8111-111111111111"]},
    )
    payload = build_otlp_payload(run_id, recorder.events)
    resource_spans = payload["resourceSpans"]
    assert len(resource_spans) == 1
    resource = resource_spans[0]
    attributes = {item["key"]: item["value"] for item in resource["resource"]["attributes"]}
    assert attributes["service.name"] == {"stringValue": "scout-evaluation"}
    scope_spans = resource["scopeSpans"]
    assert len(scope_spans) == 1
    assert scope_spans[0]["scope"]["name"] == "scout.evaluation"
    assert scope_spans[0]["scope"]["version"] == "s08-trace-v1"
    spans = scope_spans[0]["spans"]
    assert len(spans) == 2
    assert spans[0]["traceId"] == run_id.hex
    assert spans[0]["spanId"] == recorder.root_span_id
    assert "parentSpanId" not in spans[0]
    assert spans[1]["parentSpanId"] == recorder.root_span_id
    assert spans[1]["name"] == "evaluation.retrieval_completed"
    assert isinstance(spans[1]["startTimeUnixNano"], str)
    assert isinstance(spans[1]["endTimeUnixNano"], str)
    assert int(spans[1]["startTimeUnixNano"]) <= int(spans[1]["endTimeUnixNano"])
    attrs = {item["key"]: item["value"] for item in spans[1]["attributes"]}
    assert attrs["scout.event"] == {"stringValue": "retrieval_completed"}
    assert attrs["scout.sequence"] == {"intValue": "2"}
    assert attrs["scout.strategy"] == {"stringValue": "hybrid"}
    assert attrs["scout.count.answerable"] == {"intValue": "1"}
    assert attrs["scout.duration_ms"] == {"doubleValue": 1.5}
    assert "secret" not in json.dumps(payload).lower()


async def test_langfuse_export_loopback_conformance_and_redaction() -> None:
    run_id = UUID("12345678-1234-4234-8234-123456789abc")
    recorder = TraceRecorder(run_id)
    recorder.record("run_started", stage="run", status="started", counts={"questions_total": 1})
    recorder.record("run_completed", stage="run", status="completed", counts={"questions_total": 1})
    secret = "sk-lf-secret-sentinel"
    public = "project-lf-public-sentinel"
    with RecordingServer([{"status": 200, "body": {"partialSuccess": {}}}]) as server:
        settings = _settings(
            langfuse_enabled=True,
            langfuse_base_url=server.base_url,
            langfuse_project_id=public,
            langfuse_secret_key=secret,
        )
        result = await export_langfuse(settings, run_id, recorder.events)
        assert result["enabled"] is True
        assert result["status"] == "completed"
        assert result["http_status"] == 200
        assert result["error_code"] is None
        assert result["events"] == 2
        assert len(server.records) == 1
        record = server.records[0]
        assert record["path"] == "/api/public/otel/v1/traces"
        assert record["headers"]["authorization"] == f"Bearer {secret}"
        assert record["headers"]["langfuse-project-id"] == public
        assert record["headers"]["x-langfuse-ingestion-version"] == "4"
        assert record["headers"]["content-type"] == "application/json"
        body = record["body"]
        assert "resourceSpans" in body
        assert "resourceSpans" in record["raw"].decode("utf-8")
        assert secret not in json.dumps(result)
        assert secret not in json.dumps(body)
        assert public not in json.dumps(result)


async def test_langfuse_export_records_partial_rejection() -> None:
    run_id = UUID("12345678-1234-4234-8234-123456789abc")
    recorder = TraceRecorder(run_id)
    recorder.record("run_started", stage="run", status="started")
    with RecordingServer(
        [
            {
                "status": 200,
                "body": {
                    "partialSuccess": {
                        "rejectedSpans": 2,
                        "errorMessage": "secret-sentinel-error",
                    }
                },
            }
        ]
    ) as server:
        settings = _settings(
            langfuse_enabled=True,
            langfuse_base_url=server.base_url,
            langfuse_project_id="project",
            langfuse_secret_key="sk-lf-secret",
        )
        result = await export_langfuse(settings, run_id, recorder.events)
        assert result["enabled"] is True
        assert result["status"] == "failed"
        assert result["reason"] == "langfuse_partial_rejection"
        assert result["error_code"] == "langfuse_partial_rejection"
        assert result["rejected_spans"] == 2
        assert "secret-sentinel-error" not in json.dumps(result)


async def test_langfuse_export_rejects_malformed_success_bodies() -> None:
    run_id = UUID("12345678-1234-4234-8234-123456789abc")
    recorder = TraceRecorder(run_id)
    recorder.record("run_started", stage="run", status="started")
    malformed_bodies: list[object] = [
        "[]",
        "[" * 30000 + "]" * 30000,
        {"partialSuccess": []},
        {"partialSuccess": {"rejectedSpans": "bad"}},
        {"partialSuccess": {"rejectedSpans": "²"}},
        {"partialSuccess": {"rejectedSpans": True}},
        {"partialSuccess": {"rejectedSpans": -1}},
        {"partialSuccess": {"rejectedSpans": "9" * 21}},
        {"partialSuccess": {"rejectedSpans": 0, "errorMessage": 5}},
    ]
    for body in malformed_bodies:
        with RecordingServer([{"status": 200, "body": body}]) as server:
            settings = _settings(
                langfuse_enabled=True,
                langfuse_base_url=server.base_url,
                langfuse_project_id="project",
                langfuse_secret_key="sk-lf-secret",
            )
            result = await export_langfuse(settings, run_id, recorder.events)
            assert result["enabled"] is True
            assert result["status"] == "failed"
            assert result["reason"] == "langfuse_invalid_response"
            assert result["error_code"] == "langfuse_invalid_response"
            assert len(server.records) == 1


async def test_langfuse_export_failures_no_retries_and_no_secret_leak() -> None:
    run_id = UUID("12345678-1234-4234-8234-123456789abc")
    recorder = TraceRecorder(run_id)
    recorder.record("run_started", stage="run", status="started")
    secret = "sk-lf-secret-sentinel"
    with RecordingServer(
        [
            {"status": 401, "body": {"error": f"bad key {secret}"}},
        ]
    ) as server:
        settings = _settings(
            langfuse_enabled=True,
            langfuse_base_url=server.base_url,
            langfuse_project_id="pk-public",
            langfuse_secret_key=secret,
        )
        result = await export_langfuse(settings, run_id, recorder.events)
        assert result["status"] == "failed"
        assert result["http_status"] == 401
        assert result["error_code"] == "langfuse_rejected"
        assert secret not in json.dumps(result)
        assert len(server.records) == 1
    with RecordingServer(
        [{"status": 302, "headers": {"Location": "http://127.0.0.1:1/other"}}]
    ) as server:
        settings = _settings(
            langfuse_enabled=True,
            langfuse_base_url=server.base_url,
            langfuse_project_id="pk-public",
            langfuse_secret_key=secret,
        )
        result = await export_langfuse(settings, run_id, recorder.events)
        assert result["status"] == "failed"
        assert result["http_status"] == 302
        assert len(server.records) == 1
    with RecordingServer([{"status": 200, "delay": 1.0, "body": {"ok": True}}]) as server:
        settings = _settings(
            langfuse_enabled=True,
            langfuse_base_url=server.base_url,
            langfuse_project_id="pk-public",
            langfuse_secret_key=secret,
            langfuse_timeout_seconds=0.5,
        )
        result = await export_langfuse(settings, run_id, recorder.events)
        assert result["status"] == "failed"
        assert result["error_code"] == "langfuse_timeout"
        assert secret not in json.dumps(result)
    with pytest.raises(EvaluationError) as error:
        settings = _settings(
            langfuse_enabled=True,
            langfuse_base_url="http://127.0.0.1:1",
            langfuse_project_id="pk",
        )
        await export_langfuse(settings, run_id, recorder.events)
    assert error.value.code == "langfuse_config_invalid"


async def test_run_evaluation_langfuse_completed_export_loopback(test_url: str, tmp_path) -> None:
    await prepare_eval_workspace(make_eval_settings(test_url, tmp_path))
    secret = "sk-lf-integration-secret"
    public = "project-lf-integration"
    with RecordingServer([{"status": 200, "body": {"partialSuccess": {}}}]) as server:
        settings = make_eval_settings(
            test_url,
            tmp_path,
            langfuse_enabled=True,
            langfuse_base_url=server.base_url,
            langfuse_project_id=public,
            langfuse_secret_key=secret,
        )
        output = tmp_path / "langfuse-completed"
        result = await run_evaluation(
            settings,
            output_dir=output,
            run_id=UUID("aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee"),
            answer_model="demo",
        )
        assert result["exit_code"] == 0
        artifact = result["artifact"]
        assert artifact["trace_export"] == {
            "enabled": True,
            "status": "completed",
            "reason": None,
            "events": 162,
            "http_status": 200,
            "error_code": None,
        }
        assert len(server.records) == 1
        record = server.records[0]
        assert record["path"] == "/api/public/otel/v1/traces"
        assert record["headers"]["authorization"] == f"Bearer {secret}"
        assert record["headers"]["langfuse-project-id"] == public
        assert record["headers"]["x-langfuse-ingestion-version"] == "4"
        assert record["headers"]["content-type"] == "application/json"
        spans = record["body"]["resourceSpans"][0]["scopeSpans"][0]["spans"]
        assert len(spans) == 162
        combined = (
            (output / "evaluation-run.json").read_text(encoding="utf-8")
            + (output / "traces.jsonl").read_text(encoding="utf-8")
            + (output / "evaluation-report.md").read_text(encoding="utf-8")
        )
        assert secret not in combined
        assert public not in combined
        assert "local-stub-key" not in combined


async def test_run_evaluation_langfuse_deep_json_preserves_artifacts(
    test_url: str, tmp_path
) -> None:
    await prepare_eval_workspace(make_eval_settings(test_url, tmp_path))
    with RecordingServer([{"status": 200, "body": "[" * 30000 + "]" * 30000}]) as server:
        settings = make_eval_settings(
            test_url,
            tmp_path,
            langfuse_enabled=True,
            langfuse_base_url=server.base_url,
            langfuse_project_id="project",
            langfuse_secret_key="sk-lf-deep-secret",
        )
        output = tmp_path / "langfuse-deep"
        result = await run_evaluation(
            settings,
            output_dir=output,
            run_id=UUID("cccccccc-dddd-4eee-8fff-aaaaaaaaaaaa"),
            answer_model="demo",
        )
        assert result["exit_code"] == 0
        assert result["artifact"]["trace_export"] == {
            "enabled": True,
            "status": "failed",
            "reason": "langfuse_invalid_response",
            "events": 162,
            "http_status": 200,
            "error_code": "langfuse_invalid_response",
        }
        for name in ("evaluation-run.json", "evaluation-report.md", "traces.jsonl"):
            assert (output / name).is_file()
        saved = json.loads((output / "evaluation-run.json").read_text(encoding="utf-8"))
        assert saved["run_status"] == "completed"
        assert saved["trace_export"]["error_code"] == "langfuse_invalid_response"
        assert len(server.records) == 1


async def test_run_evaluation_langfuse_failed_run_export_loopback(test_url: str, tmp_path) -> None:
    secret = "sk-lf-failed-secret"
    with RecordingServer([{"status": 200, "body": {"partialSuccess": {}}}]) as server:
        settings = make_eval_settings(
            test_url,
            tmp_path,
            langfuse_enabled=True,
            langfuse_base_url=server.base_url,
            langfuse_project_id="pk-lf-failed",
            langfuse_secret_key=secret,
        )
        output = tmp_path / "langfuse-failed"
        result = await run_evaluation(
            settings,
            output_dir=output,
            run_id=UUID("bbbbbbbb-cccc-4ddd-8eee-ffffffffffff"),
            answer_model="demo",
        )
        assert result["exit_code"] == 2
        assert result["run_status"] == "failed"
        assert result["error_code"] == "evaluation_corpus_unavailable"
        artifact = result["artifact"]
        assert artifact["trace_export"] == {
            "enabled": True,
            "status": "completed",
            "reason": None,
            "events": 2,
            "http_status": 200,
            "error_code": None,
        }
        assert len(server.records) == 1
        record = server.records[0]
        assert record["headers"]["authorization"] == f"Bearer {secret}"
        spans = record["body"]["resourceSpans"][0]["scopeSpans"][0]["spans"]
        assert len(spans) == 2
        names = {span["name"] for span in spans}
        assert names == {"evaluation.run_started", "evaluation.run_failed"}
        assert secret not in (output / "evaluation-run.json").read_text(encoding="utf-8")


async def test_export_langfuse_bounds_total_slow_stream_time() -> None:
    run_id = UUID("12345678-1234-4234-8234-123456789abc")
    recorder = TraceRecorder(run_id)
    recorder.record("run_started", stage="run", status="started")
    with RecordingServer(
        [
            {
                "status": 200,
                "body": "x" * 100,
                "chunk_size": 10,
                "chunk_delay": 0.25,
            }
        ]
    ) as server:
        settings = _settings(
            langfuse_enabled=True,
            langfuse_base_url=server.base_url,
            langfuse_project_id="project",
            langfuse_secret_key="sk-lf-secret",
            langfuse_timeout_seconds=0.5,
        )
        started = time.perf_counter()
        result = await export_langfuse(settings, run_id, recorder.events)
        elapsed = time.perf_counter() - started
        assert result["status"] == "failed"
        assert result["error_code"] == "langfuse_timeout"
        assert elapsed < 1.5
        assert len(server.records) == 1


async def test_export_langfuse_rejects_oversized_and_missing_config() -> None:
    run_id = UUID("12345678-1234-4234-8234-123456789abc")
    recorder = TraceRecorder(run_id)
    recorder.record("run_started", stage="run", status="started")
    invalid_url_settings = _settings(
        langfuse_enabled=True,
        langfuse_base_url="http://127.0.0.1:1",
        langfuse_project_id="project",
        langfuse_secret_key="sk-lf",
    )
    invalid_url_settings.langfuse_base_url = "http://127.0.0.1:notaport"
    invalid_url_result = await export_langfuse(invalid_url_settings, run_id, recorder.events)
    assert invalid_url_result["status"] == "failed"
    assert invalid_url_result["reason"] == "langfuse_unavailable"
    assert invalid_url_result["error_code"] == "langfuse_unavailable"
    with RecordingServer([{"status": 200, "body": "x" * 70_000}]) as server:
        settings = _settings(
            langfuse_enabled=True,
            langfuse_base_url=server.base_url,
            langfuse_project_id="pk",
            langfuse_secret_key="sk",
        )
        result = await export_langfuse(settings, run_id, recorder.events)
        assert result["status"] == "failed"
        assert result["error_code"] == "langfuse_response_too_large"
    settings = _settings(langfuse_enabled=True)
    with pytest.raises(EvaluationError) as error:
        await export_langfuse(settings, run_id, recorder.events)
    assert error.value.code == "langfuse_config_invalid"

    many = TraceRecorder(run_id)
    for index in range(4000):
        many.record(
            "retrieval_completed",
            question_id=f"q-{index}",
            stage="retrieval",
            strategy="hybrid",
            split="dev",
            status="ok",
            counts={"returned_count": 10, "answerable": 1},
            ids={"chunk_ids": [f"c{index}-{j}" for j in range(10)]},
        )
    with RecordingServer([{"status": 200}]) as server:
        settings = _settings(
            langfuse_enabled=True,
            langfuse_base_url=server.base_url,
            langfuse_project_id="pk",
            langfuse_secret_key="sk",
        )
        result = await export_langfuse(settings, run_id, many.events)
        assert result["status"] == "failed"
        assert result["error_code"] == "evaluation_limit_exceeded"
        assert server.records == []
