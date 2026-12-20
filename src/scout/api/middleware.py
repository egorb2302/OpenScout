import json
import logging
import secrets
import time
from typing import Any

from starlette.datastructures import Headers, MutableHeaders
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from scout.errors import error_payload
from scout.limits import MAX_REQUEST_BODY_BYTES

logger = logging.getLogger("scout.http")

ALLOWED_LOG_METHODS = frozenset({"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"})
BODY_METHODS = frozenset({"POST", "PUT", "PATCH"})


class ScoutRequestMiddleware:
    def __init__(
        self,
        app: ASGIApp,
        *,
        max_body_bytes: int = MAX_REQUEST_BODY_BYTES,
        mode: str = "demo",
    ) -> None:
        self.app = app
        self.max_body_bytes = max_body_bytes
        self.mode = mode

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        request_id = secrets.token_hex(16)
        state = scope.setdefault("state", {})
        state["request_id"] = request_id
        headers = Headers(scope=scope)
        method = str(scope.get("method", "GET")).upper()
        started = time.perf_counter()
        status_code = 500
        error_type: str | None = None

        async def send_wrapper(message: Message) -> None:
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = int(message["status"])
                mutable = MutableHeaders(scope=message)
                mutable["X-Request-ID"] = request_id
            await send(message)

        async def send_too_large() -> None:
            response = JSONResponse(
                status_code=413,
                content=error_payload(
                    code="payload_too_large",
                    message="Request body is too large",
                    retryable=False,
                    request_id=request_id,
                ),
            )
            await response(scope, receive, send_wrapper)

        try:
            too_large = False
            disconnected = False
            body = b""
            if method in BODY_METHODS:
                content_length = headers.get("content-length")
                if content_length is not None:
                    try:
                        if int(content_length) > self.max_body_bytes:
                            too_large = True
                    except ValueError:
                        too_large = False
                if not too_large:
                    chunks: list[bytes] = []
                    total = 0
                    more_body = True
                    while more_body:
                        message = await receive()
                        if message["type"] == "http.disconnect":
                            disconnected = True
                            break
                        if message["type"] != "http.request":
                            break
                        chunk = message.get("body", b"")
                        total += len(chunk)
                        if total > self.max_body_bytes:
                            too_large = True
                            break
                        chunks.append(chunk)
                        more_body = bool(message.get("more_body", False))
                    if not too_large and not disconnected:
                        body = b"".join(chunks)

            if disconnected:
                status_code = 499
            elif too_large:
                await send_too_large()
            elif method in BODY_METHODS:
                sent = False

                async def replay_receive() -> Message:
                    nonlocal sent
                    if not sent:
                        sent = True
                        return {"type": "http.request", "body": body, "more_body": False}
                    return {"type": "http.request", "body": b"", "more_body": False}

                await self.app(scope, replay_receive, send_wrapper)
            else:
                await self.app(scope, receive, send_wrapper)
        except Exception as exc:
            error_type = type(exc).__name__
            response = JSONResponse(
                status_code=500,
                content=error_payload(
                    code="internal_error",
                    message="Internal server error",
                    retryable=True,
                    request_id=request_id,
                ),
            )
            await response(scope, receive, send_wrapper)

        route = scope.get("route")
        route_template = str(getattr(route, "path", "<unmatched>"))
        logged_method = method if method in ALLOWED_LOG_METHODS else "OTHER"
        record: dict[str, Any] = {
            "event": "http_request",
            "request_id": request_id,
            "method": logged_method,
            "route_template": route_template,
            "status": status_code,
            "duration_ms": round((time.perf_counter() - started) * 1000, 3),
            "mode": self.mode,
        }
        if error_type is not None:
            record["error_type"] = error_type
        logger.info(json.dumps(record, ensure_ascii=False, sort_keys=True))
