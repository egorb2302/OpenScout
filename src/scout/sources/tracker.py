from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class PullRuntimeSnapshot:
    active_demo_pulls: int
    pull_started_count: int


class PullTracker:
    def __init__(self) -> None:
        self._active = 0
        self._started = 0

    def begin(self) -> None:
        self._active += 1
        self._started += 1

    def end(self) -> None:
        if self._active > 0:
            self._active -= 1

    def snapshot(self) -> PullRuntimeSnapshot:
        return PullRuntimeSnapshot(
            active_demo_pulls=self._active,
            pull_started_count=self._started,
        )
