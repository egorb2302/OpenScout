import json
from uuid import UUID

import pytest

from scout.evaluation.errors import EvaluationError
from scout.evaluation.traces import TraceRecorder, atomic_write_bytes


def test_trace_recorder_redacts_sentinels_and_allowlists() -> None:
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
        duration_ms=1.25,
        counts={
            "returned_count": 2,
            "secret_count": 999,
            "answerable": 1,
            "reference_spans_total": 1,
        },
        ids={
            "chunk_ids": [
                "sk_live_secret0123456789abcdef",
                str(UUID("11111111-1111-4111-8111-111111111111")),
            ],
            "source_ids": ["not-a-uuid", "sk-live-secret-1234567890abcdef"],
            "version_ids": ["11111111111141118111111111111111"],
            "generation_ids": [str(UUID("22222222-2222-4222-8222-222222222222"))],
            "span_ids": ["bad span", "secret@example.com", "s-1"],
            "unknown_ids": ["x"],
        },
        outcome="answered",
        validation_error_codes=["quote_not_exact", "secret-secret", "quote_not_exact"],
    )
    recorder.record(
        "run_completed",
        stage="run",
        status="completed",
        counts={"questions_total": 1, "errors": 0},
    )
    raw = recorder.jsonl_bytes().decode("utf-8")
    lines = [json.loads(line) for line in raw.splitlines()]
    assert len(lines) == 3
    assert lines[0]["event"] == "run_started"
    assert lines[0]["parent_span_id"] is None
    assert lines[0]["span_id"] == recorder.root_span_id
    assert lines[1]["span_id"] != lines[0]["span_id"]
    assert lines[1]["parent_span_id"] == recorder.root_span_id
    assert lines[1]["trace_id"] == run_id.hex
    assert lines[1]["schema_revision"] == "s08-trace-v1"
    assert lines[1]["counts"]["returned_count"] == 2
    assert "secret_count" not in lines[1]["counts"]
    assert lines[1]["counts"]["answerable"] == 1
    assert lines[1]["ids"]["chunk_ids"] == ["11111111-1111-4111-8111-111111111111"]
    assert "source_ids" not in lines[1]["ids"]
    assert "version_ids" not in lines[1]["ids"]
    assert lines[1]["ids"]["generation_ids"] == ["22222222-2222-4222-8222-222222222222"]
    assert lines[1]["ids"]["span_ids"] == ["s-1"]
    assert "unknown_ids" not in lines[1]["ids"]
    assert lines[1]["validation_error_codes"] == ["quote_not_exact"]
    assert "secret" not in raw.lower()
    assert "example.com" not in raw
    assert "Question text" not in raw
    assert "quote" not in lines[1]["ids"]
    for line in lines:
        assert "passed" not in line


def test_trace_recorder_rejects_unknown_event_and_bounds() -> None:
    recorder = TraceRecorder(UUID("12345678-1234-4234-8234-123456789abc"))
    with pytest.raises(EvaluationError) as error:
        recorder.record("raw_prompt", stage="run", status="ok")
    assert error.value.code == "evaluation_limit_exceeded"
    recorder.record("run_started", stage="run", status="started")
    assert len(recorder.events) == 1
    recorder.record("run_completed", stage="secret stage", status="completed")
    assert recorder.events[1].stage is None
    assert recorder.events[1].status == "completed"


def test_trace_event_redacts_unknown_strings_and_bounds_ids() -> None:
    recorder = TraceRecorder(UUID("12345678-1234-4234-8234-123456789abc"))
    long_ids = [str(UUID(int=index + 1)) for index in range(150)]
    long_ids.append("sk_live_secret0123456789abcdef")
    recorder.record(
        "answer_completed",
        question_id="bad question text!",
        stage="answer",
        strategy="bogus",
        split="bad split!",
        status="unsafe status!",
        error_code="unsafe error!",
        outcome="made_up",
        counts={"model_calls": -1, "claims_count": 2**40, "errors": 0},
        ids={"chunk_ids": long_ids},
        validation_error_codes=["ok_code", "bad code"],
    )
    event = recorder.events[0]
    assert event.question_id is None
    assert event.strategy is None
    assert event.split is None
    assert event.status == "ok"
    assert event.error_code is None
    assert event.outcome is None
    assert event.counts == {"errors": 0}
    assert len(event.ids["chunk_ids"]) == 100
    assert event.validation_error_codes == ["ok_code"]


def test_atomic_write_replaces_file(tmp_path) -> None:
    path = tmp_path / "nested" / "artifact.json"
    atomic_write_bytes(path, b"first")
    assert path.read_bytes() == b"first"
    atomic_write_bytes(path, b"second")
    assert path.read_bytes() == b"second"
    assert not (path.parent / f".{path.name}.tmp").exists()
