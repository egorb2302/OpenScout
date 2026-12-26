import hashlib
import json
import re
import time
from contextlib import suppress
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

from scout.limits import MAX_EVALUATION_TRACE_EVENTS

from .errors import EvaluationError

TRACE_SCHEMA_REVISION = "s08-trace-v1"
ALLOWED_EVENTS = frozenset(
    {
        "run_started",
        "retrieval_completed",
        "answer_completed",
        "run_completed",
        "run_failed",
    }
)
ALLOWED_COUNTS = frozenset(
    {
        "returned_count",
        "candidate_count",
        "reference_spans_total",
        "reference_spans_hit_at_5",
        "answerable",
        "selected_passages",
        "claims_count",
        "citations_count",
        "valid_citations_count",
        "model_calls",
        "validation_attempts",
        "errors",
        "incompatible_skipped",
        "space_mix_violation",
        "workspace_mix_violations",
        "questions_total",
    }
)
ALLOWED_ID_KEYS = frozenset(
    {
        "chunk_ids",
        "source_ids",
        "version_ids",
        "generation_ids",
        "span_ids",
    }
)
ALLOWED_STRINGS = {
    "question_id": re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$"),
    "strategy": re.compile(r"^(vector|lexical|hybrid)$"),
    "reranker": re.compile(r"^(none|local-coverage-v1)$"),
    "split": re.compile(r"^[a-z0-9_]{1,32}$"),
    "status": re.compile(r"^[a-z0-9_]{1,32}$"),
    "stage": re.compile(r"^[a-z0-9_]{1,32}$"),
    "error_code": re.compile(r"^[a-z0-9_]{1,64}$"),
    "outcome": re.compile(r"^(answered|insufficient_evidence|failed)$"),
}
ID_VALUE_RE = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)
SPAN_ID_VALUE_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")
ERROR_CODE_RE = re.compile(r"^[a-z0-9_]{1,64}$")


@dataclass(frozen=True, slots=True)
class TraceEvent:
    sequence: int
    event: str
    span_id: str
    parent_span_id: str | None
    ts: str
    start_ns: int
    end_ns: int
    duration_ms: float | None
    question_id: str | None
    stage: str | None
    strategy: str | None
    reranker: str | None
    split: str | None
    status: str
    error_code: str | None
    counts: dict[str, int]
    ids: dict[str, list[str]]
    outcome: str | None
    validation_error_codes: list[str]

    def json_payload(self, run_id: UUID) -> dict[str, Any]:
        return {
            "schema_revision": TRACE_SCHEMA_REVISION,
            "run_id": str(run_id),
            "trace_id": run_id.hex,
            "sequence": self.sequence,
            "span_id": self.span_id,
            "parent_span_id": self.parent_span_id,
            "event": self.event,
            "ts": self.ts,
            "duration_ms": self.duration_ms,
            "question_id": self.question_id,
            "stage": self.stage,
            "strategy": self.strategy,
            "reranker": self.reranker,
            "split": self.split,
            "status": self.status,
            "error_code": self.error_code,
            "counts": self.counts,
            "ids": self.ids,
            "outcome": self.outcome,
            "validation_error_codes": self.validation_error_codes,
        }


def _span_id(trace_id: str, label: str) -> str:
    return hashlib.sha256(f"{trace_id}:{label}".encode()).hexdigest()[:16]


def _safe_value(key: str, value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    pattern = ALLOWED_STRINGS.get(key)
    if pattern is None or not pattern.fullmatch(value):
        return None
    return value


def _safe_counts(values: dict[str, Any] | None) -> dict[str, int]:
    if not values:
        return {}
    result: dict[str, int] = {}
    for key, value in values.items():
        if key in ALLOWED_COUNTS and type(value) is int and 0 <= value <= 2_147_483_647:
            result[key] = value
    return result


def _safe_ids(values: dict[str, Any] | None) -> dict[str, list[str]]:
    if not values:
        return {}
    result: dict[str, list[str]] = {}
    for key, items in values.items():
        if key not in ALLOWED_ID_KEYS or not isinstance(items, list):
            continue
        cleaned: list[str] = []
        pattern = SPAN_ID_VALUE_RE if key == "span_ids" else ID_VALUE_RE
        for item in items[:100]:
            if isinstance(item, str) and pattern.fullmatch(item):
                cleaned.append(item)
        if cleaned:
            result[key] = cleaned
    return result


class TraceRecorder:
    def __init__(self, run_id: UUID) -> None:
        self.run_id = run_id
        self.trace_id = run_id.hex
        self.root_span_id = _span_id(self.trace_id, "root")
        self.events: list[TraceEvent] = []

    def record(
        self,
        event: str,
        *,
        question_id: str | None = None,
        stage: str | None = None,
        strategy: str | None = None,
        reranker: str | None = None,
        split: str | None = None,
        status: str = "ok",
        error_code: str | None = None,
        duration_ms: float | None = None,
        counts: dict[str, Any] | None = None,
        ids: dict[str, Any] | None = None,
        outcome: str | None = None,
        validation_error_codes: list[str] | None = None,
    ) -> None:
        if event not in ALLOWED_EVENTS:
            raise EvaluationError("evaluation_limit_exceeded")
        if len(self.events) >= MAX_EVALUATION_TRACE_EVENTS:
            raise EvaluationError("evaluation_limit_exceeded")
        sequence = len(self.events) + 1
        end_ns = time.time_ns()
        safe_duration = None
        if duration_ms is not None:
            if duration_ms < 0 or duration_ms > 86_400_000:
                duration_ms = 0.0
            safe_duration = round(float(duration_ms), 3)
        start_ns = end_ns - int((safe_duration or 0.0) * 1_000_000)
        safe_question = _safe_value("question_id", question_id)
        safe_stage = _safe_value("stage", stage)
        safe_strategy = _safe_value("strategy", strategy)
        safe_reranker = _safe_value("reranker", reranker)
        safe_split = _safe_value("split", split)
        safe_status = _safe_value("status", status) or "ok"
        safe_error = _safe_value("error_code", error_code)
        safe_outcome = _safe_value("outcome", outcome)
        codes: list[str] = []
        for code in validation_error_codes or []:
            if isinstance(code, str) and ERROR_CODE_RE.fullmatch(code) and code not in codes:
                codes.append(code)
        if sequence == 1 and event == "run_started":
            span_id = self.root_span_id
            parent_span_id = None
        else:
            span_id = _span_id(self.trace_id, str(sequence))
            parent_span_id = self.root_span_id
        if (
            event in {"run_completed", "run_failed"}
            and self.events
            and self.events[0].event == "run_started"
        ):
            root = self.events[0]
            root_end = max(end_ns, root.start_ns)
            self.events[0] = replace(
                root,
                end_ns=root_end,
                duration_ms=round((root_end - root.start_ns) / 1_000_000.0, 3),
            )
        self.events.append(
            TraceEvent(
                sequence=sequence,
                event=event,
                span_id=span_id,
                parent_span_id=parent_span_id,
                ts=datetime.fromtimestamp(end_ns / 1_000_000_000, tz=UTC)
                .isoformat()
                .replace("+00:00", "Z"),
                start_ns=start_ns,
                end_ns=max(end_ns, start_ns),
                duration_ms=safe_duration,
                question_id=safe_question,
                stage=safe_stage,
                strategy=safe_strategy,
                reranker=safe_reranker,
                split=safe_split,
                status=safe_status,
                error_code=safe_error,
                counts=_safe_counts(counts),
                ids=_safe_ids(ids),
                outcome=safe_outcome,
                validation_error_codes=codes,
            )
        )

    def jsonl_bytes(self) -> bytes:
        lines = [
            json.dumps(
                item.json_payload(self.run_id),
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
                allow_nan=False,
            )
            for item in self.events
        ]
        return ("\n".join(lines) + ("\n" if lines else "")).encode("utf-8")


def atomic_write_bytes(path: Path, payload: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".{path.name}.{uuid4().hex}.tmp")
    try:
        temp.write_bytes(payload)
        for attempt in range(20):
            try:
                temp.replace(path)
                break
            except PermissionError:
                if attempt == 19:
                    raise
                time.sleep(0.005)
    except BaseException:
        with suppress(OSError):
            temp.unlink(missing_ok=True)
        raise
