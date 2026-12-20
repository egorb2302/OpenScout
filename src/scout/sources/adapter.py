import asyncio
from dataclasses import dataclass
from typing import Protocol
from uuid import UUID


@dataclass(frozen=True, slots=True)
class PullAck:
    source_id: UUID
    content_hash: str
    unchanged: bool


class SyntheticSourceAdapter(Protocol):
    async def pull(self, source_id: UUID, content_hash: str, delay_ms: int) -> PullAck: ...


class DemoDelayedAdapter:
    async def pull(self, source_id: UUID, content_hash: str, delay_ms: int) -> PullAck:
        if delay_ms > 0:
            await asyncio.sleep(delay_ms / 1000)
        return PullAck(source_id=source_id, content_hash=content_hash, unchanged=True)
