"""Per-call retry budget — one budget for readiness, reads and 429."""

from __future__ import annotations

from dataclasses import dataclass

from pagehand.ports.clock import Clock, Sleeper


@dataclass
class RetryBudget:
    clock: Clock
    max_attempts: int = 4
    deadline_ms: int = 8_000

    def __post_init__(self) -> None:
        self._started_ms = self.clock.monotonic_ms()
        self._attempts = 0
        self._history: list[str] = []

    @property
    def attempts(self) -> int:
        return self._attempts

    @property
    def history(self) -> list[str]:
        return list(self._history)

    def start_attempt(self, label: str) -> None:
        self._attempts += 1
        self._history.append(label)

    def exhausted(self) -> bool:
        return (
            self._attempts >= self.max_attempts
            or self.clock.monotonic_ms() >= self._started_ms + self.deadline_ms
        )

    def remaining_ms(self) -> int:
        return max(0, self._started_ms + self.deadline_ms - self.clock.monotonic_ms())

    def delay_ms(self) -> int:
        return min(50 * int(2 ** max(0, self._attempts - 1)), 200)

    async def sleep(self, sleeper: Sleeper) -> None:
        await sleeper.sleep_ms(self.delay_ms())
