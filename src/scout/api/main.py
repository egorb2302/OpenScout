import json
import logging
import secrets
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from scout import SPEC_REVISION
from scout.api.routes import router
from scout.config import Settings
from scout.corpus.fixtures import FixtureBundle, load_fixture_bundle
from scout.corpus.generator import load_corpus
from scout.db import build_engine, build_sessionmaker
from scout.errors import ApiError, error_payload
from scout.readiness import DEFAULT_ALEMBIC_SCRIPT_LOCATION
from scout.sources.adapter import DemoDelayedAdapter, SyntheticSourceAdapter
from scout.sources.tracker import PullTracker

logger = logging.getLogger("scout.http")

SAFE_MESSAGES: dict[str, str] = {
    "missing": "Field required",
    "string_type": "Input must be a string",
    "int_parsing": "Input must be an integer",
    "int_type": "Input must be an integer",
    "uuid_parsing": "Input must be a valid UUID",
    "uuid_type": "Input must be a valid UUID",
    "enum": "Input must be one of the allowed values",
    "literal_error": "Input must be one of the allowed values",
    "greater_than_equal": "Input is below the allowed minimum",
    "less_than_equal": "Input is above the allowed maximum",
    "string_too_short": "Input is too short",
    "string_too_long": "Input is too long",
    "none_required": "Input must be null",
    "value_error": "Invalid value",
}
ALLOWED_LOG_METHODS = frozenset({"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"})


def _request_id(request: Request) -> str:
    request_id = getattr(request.state, "request_id", None)
    return str(request_id) if request_id else ""


def _validation_details(exc: RequestValidationError) -> list[dict[str, str]]:
    details: list[dict[str, str]] = []
    for error in exc.errors():
        loc = ".".join(str(part) for part in error.get("loc", ()))
        error_type = str(error.get("type", "value_error"))
        message = SAFE_MESSAGES.get(error_type, "Invalid value")
        details.append({"loc": loc, "type": error_type, "msg": message})
    return details


def configure_logging(level_name: str) -> None:
    level = getattr(logging, level_name.upper(), logging.INFO)
    root = logging.getLogger()
    if not root.handlers:
        logging.basicConfig(level=level, format="%(message)s")
    logging.getLogger("scout").setLevel(level)


def create_app(
    settings: Settings | None = None,
    *,
    adapter: SyntheticSourceAdapter | None = None,
    fixtures: FixtureBundle | None = None,
    alembic_script_location: Path | None = None,
) -> FastAPI:
    resolved_settings = settings if settings is not None else Settings()
    configure_logging(resolved_settings.log_level)
    engine = build_engine(resolved_settings.database_url)
    sessionmaker = build_sessionmaker(engine)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        yield
        await engine.dispose()

    application = FastAPI(
        title="Scout",
        version=SPEC_REVISION,
        lifespan=lifespan,
    )
    application.state.settings = resolved_settings
    application.state.engine = engine
    application.state.sessionmaker = sessionmaker
    application.state.adapter = adapter if adapter is not None else DemoDelayedAdapter()
    application.state.fixtures = fixtures if fixtures is not None else load_fixture_bundle()
    application.state.expected_corpus = load_corpus()
    application.state.tracker = PullTracker()
    application.state.alembic_script_location = (
        alembic_script_location
        if alembic_script_location is not None
        else DEFAULT_ALEMBIC_SCRIPT_LOCATION
    )

    @application.middleware("http")
    async def request_context_middleware(
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        request_id = secrets.token_hex(16)
        request.state.request_id = request_id
        started = time.perf_counter()
        error_type: str | None = None
        try:
            response = await call_next(request)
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
        response.headers["X-Request-ID"] = request_id
        route = request.scope.get("route")
        route_template = str(getattr(route, "path", "<unmatched>"))
        method = request.method.upper()
        logged_method = method if method in ALLOWED_LOG_METHODS else "OTHER"
        record: dict[str, Any] = {
            "event": "http_request",
            "request_id": request_id,
            "method": logged_method,
            "route_template": route_template,
            "status": response.status_code,
            "duration_ms": round((time.perf_counter() - started) * 1000, 3),
            "mode": resolved_settings.mode,
        }
        if error_type is not None:
            record["error_type"] = error_type
        logger.info(json.dumps(record, ensure_ascii=False, sort_keys=True))
        return response

    @application.exception_handler(ApiError)
    async def api_error_handler(request: Request, exc: ApiError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content=error_payload(
                code=exc.code,
                message=exc.message,
                retryable=exc.retryable,
                request_id=_request_id(request),
            ),
        )

    @application.exception_handler(RequestValidationError)
    async def validation_error_handler(
        request: Request,
        exc: RequestValidationError,
    ) -> JSONResponse:
        payload = error_payload(
            code="validation_error",
            message="Request validation failed",
            retryable=False,
            request_id=_request_id(request),
            extra={"details": _validation_details(exc)},
        )
        return JSONResponse(status_code=422, content=payload)

    @application.exception_handler(StarletteHTTPException)
    async def http_exception_handler(
        request: Request,
        exc: StarletteHTTPException,
    ) -> JSONResponse:
        if exc.status_code == 404:
            code, message = "not_found", "Resource not found"
        elif exc.status_code == 405:
            code, message = "method_not_allowed", "Method not allowed"
        else:
            code, message = "http_error", "Request failed"
        return JSONResponse(
            status_code=exc.status_code,
            content=error_payload(
                code=code,
                message=message,
                retryable=False,
                request_id=_request_id(request),
            ),
        )

    application.include_router(router)
    return application


app = create_app()
