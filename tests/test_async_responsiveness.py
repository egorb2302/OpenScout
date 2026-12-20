import asyncio
import time
from uuid import UUID

import pytest

from scout.api.main import create_app
from scout.corpus.generator import load_corpus
from scout.sources.adapter import PullAck
from tests.support import (
    ALEMBIC_SCRIPT_LOCATION,
    UvicornTestServer,
    make_settings,
    measure_pull_responsiveness,
)


class FullBlockingAdapter:
    async def pull(self, source_id: UUID, content_hash: str, delay_ms: int) -> PullAck:
        time.sleep(delay_ms / 1000)
        return PullAck(source_id=source_id, content_hash=content_hash, unchanged=True)


class PartialBlockingAdapter:
    async def pull(self, source_id: UUID, content_hash: str, delay_ms: int) -> PullAck:
        time.sleep((delay_ms * 0.75) / 1000)
        await asyncio.sleep((delay_ms * 0.25) / 1000)
        return PullAck(source_id=source_id, content_hash=content_hash, unchanged=True)


class MidBlockingAdapter:
    async def pull(self, source_id: UUID, content_hash: str, delay_ms: int) -> PullAck:
        await asyncio.sleep((delay_ms * 0.3) / 1000)
        time.sleep((delay_ms * 0.35) / 1000)
        await asyncio.sleep((delay_ms * 0.35) / 1000)
        return PullAck(source_id=source_id, content_hash=content_hash, unchanged=True)


def _note_source_id() -> str:
    doc = next(doc for doc in load_corpus() if doc.kind == "note" and doc.revision == 2)
    return str(doc.source_id)


def test_real_uvicorn_stays_responsive_during_delayed_pull(seeded_url: str) -> None:
    app = create_app(
        settings=make_settings(seeded_url, delay_ms=2000),
        alembic_script_location=ALEMBIC_SCRIPT_LOCATION,
    )
    with UvicornTestServer(app) as server:
        measurement = measure_pull_responsiveness(
            server.base_url,
            _note_source_id(),
            expected_delay_ms=2000,
        )
    assert measurement.passed is True, measurement.failure_reasons
    assert measurement.detection_offset_ms is not None
    assert 0 <= measurement.detection_offset_ms < 500
    assert measurement.pull["status"] == 200
    assert measurement.pull["elapsed_ms"] >= 2000
    body = measurement.pull["body"]
    assert body["revision"] == 2
    assert body["delay_ms"] == 2000
    assert body["unchanged"] is True
    assert body["synthetic"] is True
    assert body["origin"] == "synthetic"
    timeline = measurement.timeline
    assert timeline["active_sample_count"] >= 3
    assert timeline["min_active_sample_start_ms"] is not None
    assert timeline["min_active_sample_start_ms"] < 500
    assert timeline["max_active_sample_end_ms"] is not None
    assert timeline["max_active_sample_end_ms"] >= 1500


@pytest.mark.parametrize(
    ("adapter_name", "adapter"),
    [
        ("full_blocking", FullBlockingAdapter()),
        ("partial_blocking", PartialBlockingAdapter()),
        ("mid_blocking", MidBlockingAdapter()),
    ],
)
def test_measurement_rejects_blocking_adapters(
    seeded_url: str,
    adapter_name: str,
    adapter: FullBlockingAdapter | PartialBlockingAdapter | MidBlockingAdapter,
) -> None:
    app = create_app(
        settings=make_settings(seeded_url, delay_ms=2000),
        adapter=adapter,
        alembic_script_location=ALEMBIC_SCRIPT_LOCATION,
    )
    with UvicornTestServer(app) as server:
        measurement = measure_pull_responsiveness(
            server.base_url,
            _note_source_id(),
            expected_delay_ms=2000,
            wait_timeout=5.0,
        )
    assert measurement.passed is False
    assert measurement.failure_reasons
    reasons = " ".join(measurement.failure_reasons)
    if adapter_name == "mid_blocking":
        assert any(token in reasons for token in ("probe_slow", "responsiveness_gap"))
    else:
        assert measurement.detection_offset_ms is None or measurement.detection_offset_ms >= 500
        assert any(
            token in reasons
            for token in (
                "detection_latency",
                "detection_missing",
                "request_failed",
                "measurement_timeout",
            )
        )
