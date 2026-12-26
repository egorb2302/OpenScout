import asyncio
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy.ext.asyncio import AsyncSession

from scout.config import Settings
from scout.db import build_engine
from scout.evaluation.dataset import LoadedQuestion, ResolvedReference
from scout.evaluation.workspace import prepare_evaluation_workspace
from scout.rag import AnswerRequest, ProviderResult
from scout.search import Passage


def make_eval_settings(test_url: str, tmp_path: Path, **overrides: Any) -> Settings:
    kwargs: dict[str, Any] = {
        "mode": "demo",
        "database_url": test_url,
        "test_database_url": test_url,
        "storage_dir": tmp_path / "storage",
        "_env_file": None,
    }
    kwargs.update(overrides)
    return Settings(**kwargs)


async def prepare_eval_workspace(settings: Settings) -> dict[str, Any]:
    engine = build_engine(settings.database_url)
    try:
        async with AsyncSession(engine, expire_on_commit=False) as session:
            return await prepare_evaluation_workspace(session, settings)
    finally:
        await engine.dispose()


class ScriptedModel:
    def __init__(
        self,
        outputs: list[Any],
        *,
        delay: float = 0.0,
    ) -> None:
        self.outputs = list(outputs)
        self.requests: list[AnswerRequest] = []
        self.delay = delay

    async def generate(self, request: AnswerRequest, timeout_seconds: float) -> ProviderResult:
        self.requests.append(request)
        if self.delay:
            await asyncio.sleep(self.delay)
        item = self.outputs[min(len(self.requests) - 1, len(self.outputs) - 1)]
        if isinstance(item, BaseException):
            raise item
        if isinstance(item, dict):
            content = json.dumps(item, ensure_ascii=False, separators=(",", ":"))
            return ProviderResult(
                content=content,
                usage_state="valid",
                input_tokens=100,
                output_tokens=20,
                latency_ms=1.0,
            )
        if isinstance(item, ProviderResult):
            return item
        return ProviderResult(
            content=str(item),
            usage_state="valid",
            input_tokens=100,
            output_tokens=20,
            latency_ms=1.0,
        )


def openai_envelope(
    draft: dict[str, Any], *, usage: dict[str, Any] | None = None
) -> dict[str, Any]:
    envelope: dict[str, Any] = {
        "choices": [
            {
                "message": {
                    "content": json.dumps(draft, ensure_ascii=False, separators=(",", ":")),
                }
            }
        ]
    }
    if usage is not None:
        envelope["usage"] = usage
    elif usage is None:
        envelope["usage"] = {"prompt_tokens": 100, "completion_tokens": 20}
    return envelope


class _StubHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"

    def log_message(self, format: str, *args: Any) -> None:
        return

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length)
        try:
            body = json.loads(raw.decode("utf-8"))
        except Exception:
            body = raw.decode("utf-8", errors="replace")
        record = {
            "path": self.path,
            "headers": {key.lower(): value for key, value in self.headers.items()},
            "raw": raw,
            "body": body,
        }
        self.server.records.append(record)
        index = len(self.server.records) - 1
        behavior = self.server.behaviors[min(index, len(self.server.behaviors) - 1)]
        try:
            self._serve(behavior)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
            return

    def _serve(self, behavior: dict[str, Any]) -> None:
        delay = float(behavior.get("delay", 0.0))
        if delay:
            time.sleep(delay)
        status = int(behavior.get("status", 200))
        self.send_response(status)
        headers = dict(behavior.get("headers", {}))
        body = behavior.get("body", {"ok": True})
        if isinstance(body, dict):
            raw_body = json.dumps(body, ensure_ascii=False).encode("utf-8")
        elif isinstance(body, str):
            raw_body = body.encode("utf-8")
        else:
            raw_body = bytes(body)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw_body)))
        for key, value in headers.items():
            self.send_header(key, value)
        self.end_headers()
        if raw_body:
            chunk_size = int(behavior.get("chunk_size", 0))
            chunk_delay = float(behavior.get("chunk_delay", 0.0))
            if chunk_size > 0 and chunk_delay > 0:
                for offset in range(0, len(raw_body), chunk_size):
                    self.wfile.write(raw_body[offset : offset + chunk_size])
                    self.wfile.flush()
                    time.sleep(chunk_delay)
            else:
                self.wfile.write(raw_body)
                self.wfile.flush()


class RecordingServer:
    def __init__(self, behaviors: list[dict[str, Any]] | None = None) -> None:
        self.behaviors = behaviors or [{}]
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), _StubHandler)
        self.httpd.daemon_threads = True
        self.httpd.records = []
        self.httpd.behaviors = self.behaviors
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    @property
    def port(self) -> int:
        return int(self.httpd.server_address[1])

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    @property
    def records(self) -> list[dict[str, Any]]:
        return self.httpd.records

    def __enter__(self) -> "RecordingServer":
        self.thread.start()
        return self

    def __exit__(self, *args: Any) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()


def make_passage(
    *,
    chunk_id: UUID | None = None,
    source_id: UUID | None = None,
    version_id: UUID | None = None,
    generation_id: UUID | None = None,
    index_config_id: str = "cfg-1",
    quote: str = "Python engineering experience is required.",
    char_start: int = 0,
    char_end: int | None = None,
    rank: int = 1,
    score: float = 1.0,
    content_hash: str = "a" * 64,
    kind: str = "vacancy",
) -> Passage:
    end = char_end if char_end is not None else char_start + len(quote)
    return Passage(
        chunk_id=chunk_id or uuid4(),
        source_id=source_id or uuid4(),
        version_id=version_id or uuid4(),
        generation_id=generation_id or uuid4(),
        index_config_id=index_config_id,
        kind=kind,
        source_title="Synthetic title",
        revision=1,
        position=rank - 1,
        heading=None,
        page=None,
        char_start=char_start,
        char_end=end,
        token_count=max(1, len(quote.split())),
        quote=quote,
        content_hash=content_hash,
        score=score,
        rank=rank,
        page_map={"schema": "scout-page-map-v1", "page_count": 0, "pages": []},
        lexical_spans={},
    )


def make_question(
    *,
    question_id: str = "q-test",
    question: str = "Which role requires Python?",
    answerable: bool = True,
    multi_source: bool = False,
    expected_outcome: str = "answered",
    refusal_reason: str | None = None,
    references: tuple[ResolvedReference, ...] = (),
    split: str = "dev",
) -> LoadedQuestion:
    return LoadedQuestion(
        id=question_id,
        question=question,
        language="en",
        split=split,
        answerable=answerable,
        multi_source=multi_source,
        expected_outcome=expected_outcome,
        refusal_reason=refusal_reason,
        reference_spans=references,
    )


def make_reference(
    *,
    span_id: str = "s1",
    source_id: UUID,
    version_id: UUID,
    char_start: int = 0,
    char_end: int = 10,
    quote: str = "0123456789",
) -> ResolvedReference:
    return ResolvedReference(
        span_id=span_id,
        source_slug="vacancy-001",
        revision=1,
        quote=quote,
        char_start=char_start,
        char_end=char_end,
        source_id=source_id,
        version_id=version_id,
        content_hash="a" * 64,
    )
