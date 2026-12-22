import asyncio
import json
from typing import Any
from uuid import UUID

from fastapi import FastAPI

from scout.api.main import create_app
from scout.rag import AnswerRequest, ProviderResult, default_answer_model_factory
from scout.worker import process_next_question_run
from tests.s02_support import OWNER_A, import_source
from tests.support import ALEMBIC_SCRIPT_LOCATION, make_settings


def s05_app(
    test_url: str,
    owner_id: UUID = OWNER_A,
    *,
    storage_dir: Any = None,
    **kwargs: Any,
) -> FastAPI:
    return create_app(
        settings=make_settings(
            test_url,
            owner_id=owner_id,
            storage_dir=storage_dir or __import__("pathlib").Path(".local/scout-storage-test"),
            **kwargs,
        ),
        alembic_script_location=ALEMBIC_SCRIPT_LOCATION,
    )


async def indexed_source(
    client: Any,
    space_id: str,
    *,
    kind: str = "vacancy",
    title: str = "Indexed source",
    content: str,
) -> dict[str, Any]:
    return await import_source(
        client,
        space_id,
        kind=kind,
        title=title,
        content=content,
    )


async def ask_question(
    client: Any,
    space_id: str,
    question: str,
    key: str,
    **extra: Any,
) -> Any:
    body: dict[str, Any] = {"question": question}
    body.update(extra)
    return await client.post(
        f"/api/v1/spaces/{space_id}/questions",
        json=body,
        headers={"Idempotency-Key": key},
    )


async def run_run_steps(
    app: FastAPI,
    *,
    steps: int = 10,
    answer_model_factory: Any = None,
) -> list[str]:
    outcomes: list[str] = []
    for _ in range(steps):
        outcome = await process_next_question_run(
            app.state.sessionmaker,
            app.state.settings,
            answer_model_factory=answer_model_factory,
        )
        if outcome is None:
            break
        outcomes.append(outcome)
    return outcomes


def provider_result(
    draft: dict[str, Any],
    *,
    usage_state: str = "valid",
    input_tokens: int | None = 10,
    output_tokens: int | None = 5,
    latency_ms: float = 1.5,
) -> ProviderResult:
    return ProviderResult(
        content=json.dumps(draft, ensure_ascii=False, separators=(",", ":")),
        usage_state=usage_state,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        latency_ms=latency_ms,
    )


class FakeAnswerModel:
    def __init__(
        self,
        outputs: list[Any],
        *,
        delay: float = 0.0,
        before_return: Any = None,
    ) -> None:
        self.outputs = list(outputs)
        self.requests: list[AnswerRequest] = []
        self.delay = delay
        self.before_return = before_return
        self.started = asyncio.Event()

    async def generate(self, request: AnswerRequest, timeout_seconds: float) -> ProviderResult:
        self.requests.append(request)
        self.started.set()
        if self.before_return is not None:
            result = self.before_return(len(self.requests), request)
            if asyncio.iscoroutine(result):
                await result
        if self.delay:
            await asyncio.sleep(self.delay)
        index = min(len(self.requests) - 1, len(self.outputs) - 1)
        output = self.outputs[index]
        if isinstance(output, BaseException):
            raise output
        if callable(output):
            return output(request)
        return output


def fake_factory(model: Any) -> Any:
    def factory(settings: Any, provider: str, model_id: str) -> Any:
        return model

    return factory


def live_settings(test_url: str, base_url: str, **kwargs: Any) -> dict[str, Any]:
    values: dict[str, Any] = {
        "mode": "live",
        "live_model_base_url": base_url,
        "live_model_api_key": "local-stub-key",
        "live_model_id": "stub-model-1",
    }
    values.update(kwargs)
    return values


__all__ = [
    "FakeAnswerModel",
    "ask_question",
    "default_answer_model_factory",
    "fake_factory",
    "indexed_source",
    "live_settings",
    "provider_result",
    "run_run_steps",
    "s05_app",
]
