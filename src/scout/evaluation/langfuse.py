import asyncio
import json
from typing import Any
from uuid import UUID

import httpx

from scout.config import Settings
from scout.limits import (
    MAX_EVALUATION_TRACE_EXPORT_BYTES,
    MAX_LANGFUSE_RESPONSE_BYTES,
)

from .errors import EvaluationError
from .traces import TRACE_SCHEMA_REVISION, TraceEvent


def _attribute(key: str, value: Any) -> dict[str, Any] | None:
    if isinstance(value, bool):
        return {"key": key, "value": {"boolValue": value}}
    if isinstance(value, int):
        return {"key": key, "value": {"intValue": str(value)}}
    if isinstance(value, float):
        return {"key": key, "value": {"doubleValue": value}}
    if isinstance(value, str):
        return {"key": key, "value": {"stringValue": value}}
    return None


def _event_attributes(event: TraceEvent) -> list[dict[str, Any]]:
    fields: list[tuple[str, Any]] = [
        ("scout.event", event.event),
        ("scout.sequence", event.sequence),
    ]
    for name in (
        "question_id",
        "stage",
        "strategy",
        "reranker",
        "split",
        "status",
        "error_code",
        "outcome",
    ):
        value = getattr(event, name)
        if value is not None:
            fields.append((f"scout.{name}", value))
    if event.duration_ms is not None:
        fields.append(("scout.duration_ms", event.duration_ms))
    for key, value in event.counts.items():
        fields.append((f"scout.count.{key}", value))
    for key, values in event.ids.items():
        fields.append((f"scout.ids.{key}", ",".join(values)))
    if event.validation_error_codes:
        fields.append(("scout.validation_error_codes", ",".join(event.validation_error_codes)))
    result: list[dict[str, Any]] = []
    for key, value in fields:
        attribute = _attribute(key, value)
        if attribute is not None:
            result.append(attribute)
    return result


def build_otlp_payload(run_id: UUID, events: list[TraceEvent]) -> dict[str, Any]:
    trace_id = run_id.hex
    spans: list[dict[str, Any]] = []
    for event in events:
        span: dict[str, Any] = {
            "traceId": trace_id,
            "spanId": event.span_id,
            "name": f"evaluation.{event.event}",
            "startTimeUnixNano": str(event.start_ns),
            "endTimeUnixNano": str(event.end_ns),
            "attributes": _event_attributes(event),
        }
        if event.parent_span_id is not None:
            span["parentSpanId"] = event.parent_span_id
        spans.append(span)
    return {
        "resourceSpans": [
            {
                "resource": {
                    "attributes": [
                        {"key": "service.name", "value": {"stringValue": "scout-evaluation"}},
                        {
                            "key": "service.version",
                            "value": {"stringValue": "s08-evaluation-v1"},
                        },
                    ]
                },
                "scopeSpans": [
                    {
                        "scope": {
                            "name": "scout.evaluation",
                            "version": TRACE_SCHEMA_REVISION,
                        },
                        "spans": spans,
                    }
                ],
            }
        ]
    }


def disabled_trace_export(event_count: int, *, reason: str = "langfuse_disabled") -> dict[str, Any]:
    return {
        "enabled": False,
        "status": "disabled",
        "reason": reason,
        "events": event_count,
        "http_status": None,
        "error_code": None,
    }


async def export_langfuse(
    settings: Settings,
    run_id: UUID,
    events: list[TraceEvent],
) -> dict[str, Any]:
    if not settings.langfuse_configured:
        raise EvaluationError("langfuse_config_invalid")
    base_url = settings.langfuse_base_url
    project_id = settings.langfuse_project_id
    secret_key = settings.langfuse_secret_text()
    if not base_url or not project_id or not secret_key:
        raise EvaluationError("langfuse_config_invalid")
    payload = build_otlp_payload(run_id, events)
    encoded = json.dumps(
        payload,
        ensure_ascii=False,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    if len(encoded) > MAX_EVALUATION_TRACE_EXPORT_BYTES:
        return {
            "enabled": True,
            "status": "failed",
            "reason": "trace_export_limit_exceeded",
            "events": len(events),
            "http_status": None,
            "error_code": "evaluation_limit_exceeded",
        }
    headers = {
        "Authorization": f"Bearer {secret_key}",
        "langfuse-project-id": project_id,
        "Content-Type": "application/json",
        "x-langfuse-ingestion-version": "4",
    }
    url = f"{base_url}/api/public/otel/v1/traces"
    status_code: int | None = None
    response_body = bytearray()
    try:
        async with asyncio.timeout(settings.langfuse_timeout_seconds):
            async with (
                httpx.AsyncClient(
                    follow_redirects=False,
                    trust_env=False,
                    timeout=httpx.Timeout(settings.langfuse_timeout_seconds),
                ) as client,
                client.stream("POST", url, content=encoded, headers=headers) as response,
            ):
                status_code = response.status_code
                total = 0
                async for chunk in response.aiter_bytes():
                    total += len(chunk)
                    if total > MAX_LANGFUSE_RESPONSE_BYTES:
                        return {
                            "enabled": True,
                            "status": "failed",
                            "reason": "langfuse_response_too_large",
                            "events": len(events),
                            "http_status": status_code,
                            "error_code": "langfuse_response_too_large",
                        }
                    response_body.extend(chunk)
    except (TimeoutError, httpx.TimeoutException):
        return {
            "enabled": True,
            "status": "failed",
            "reason": "langfuse_timeout",
            "events": len(events),
            "http_status": None,
            "error_code": "langfuse_timeout",
        }
    except (httpx.InvalidURL, httpx.HTTPError):
        return {
            "enabled": True,
            "status": "failed",
            "reason": "langfuse_unavailable",
            "events": len(events),
            "http_status": None,
            "error_code": "langfuse_unavailable",
        }
    if status_code is not None and 200 <= status_code < 300:

        def invalid_response() -> dict[str, Any]:
            return {
                "enabled": True,
                "status": "failed",
                "reason": "langfuse_invalid_response",
                "events": len(events),
                "http_status": status_code,
                "error_code": "langfuse_invalid_response",
            }

        if response_body:
            try:
                decoded = json.loads(response_body.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError, ValueError, RecursionError):
                return invalid_response()
            if not isinstance(decoded, dict):
                return invalid_response()
        else:
            decoded = {}
        rejected = 0
        partial = decoded.get("partialSuccess")
        if partial is not None:
            if not isinstance(partial, dict):
                return invalid_response()
            raw_rejected = partial.get("rejectedSpans", 0)
            if type(raw_rejected) is int:
                rejected = raw_rejected
            elif (
                isinstance(raw_rejected, str)
                and raw_rejected.isascii()
                and raw_rejected.isdigit()
                and len(raw_rejected) <= 20
            ):
                rejected = int(raw_rejected)
            elif raw_rejected is None:
                rejected = 0
            else:
                return invalid_response()
            if rejected < 0 or rejected > 2**63 - 1:
                return invalid_response()
            raw_error = partial.get("errorMessage")
            if raw_error is not None and not isinstance(raw_error, str):
                return invalid_response()
        if rejected > 0:
            return {
                "enabled": True,
                "status": "failed",
                "reason": "langfuse_partial_rejection",
                "events": len(events),
                "http_status": status_code,
                "error_code": "langfuse_partial_rejection",
                "rejected_spans": rejected,
            }
        return {
            "enabled": True,
            "status": "completed",
            "reason": None,
            "events": len(events),
            "http_status": status_code,
            "error_code": None,
        }
    code = (
        "langfuse_rejected"
        if status_code is not None and 400 <= status_code < 500
        else "langfuse_unavailable"
    )
    return {
        "enabled": True,
        "status": "failed",
        "reason": "langfuse_http_error",
        "events": len(events),
        "http_status": status_code,
        "error_code": code,
    }
