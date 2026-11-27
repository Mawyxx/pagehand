"""Handoff test doubles — deterministic tokens, timer and console transport."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
from dataclasses import dataclass
from itertools import count
from typing import Any

from pagehand.domain.handoff import HandoffSpec
from pagehand.ports.handoff import ConsoleOpen


class FakeTokenSource:
    def __init__(self, prefix: str = "tok") -> None:
        self._counter = count(1)
        self._prefix = prefix
        self.minted: list[str] = []

    def mint(self) -> str:
        token = f"{self._prefix}_{next(self._counter)}"
        self.minted.append(token)
        return token

    def digest(self, token: str) -> str:
        return hashlib.sha256(token.encode("utf-8")).hexdigest()

    def matches(self, token: str, digest: str) -> bool:
        return hmac.compare_digest(self.digest(token), digest)


@dataclass
class _Job:
    callback: object


class FakeTimer:
    def __init__(self) -> None:
        self.jobs: dict[int, object] = {}
        self.delays: list[int] = []
        self._seq = 0

    def schedule(self, delay_ms: int, callback: object) -> object:
        self._seq += 1
        self.jobs[self._seq] = callback
        self.delays.append(delay_ms)
        return self._seq

    def cancel(self, handle: object) -> None:
        if isinstance(handle, int):
            self.jobs.pop(handle, None)

    def fire(self) -> int:
        pending = list(self.jobs.values())
        self.jobs.clear()
        for callback in pending:
            callback()  # type: ignore[operator]
        return len(pending)

    def pending(self) -> int:
        return len(self.jobs)


class FakeConsole:
    def __init__(self, base_url: str = "http://127.0.0.1:9999/console") -> None:
        self.base_url = base_url
        self.requests: list[HandoffSpec] = []
        self.handoff_tokens: dict[str, str] = {}
        self.resume_tokens: dict[str, str] = {}
        self.closed: list[str] = []
        self._urls: dict[str, str] = {}
        self.opened = asyncio.Event()

    def open(
        self,
        spec: HandoffSpec,
        *,
        handoff_token: str,
        resume_token: str,
    ) -> ConsoleOpen:
        self.requests.append(spec)
        self.handoff_tokens[spec.handoff_id] = handoff_token
        self.resume_tokens[spec.handoff_id] = resume_token
        url = f"{self.base_url}#handoff={spec.handoff_id}&token={handoff_token}"
        self._urls[spec.handoff_id] = url
        self.opened.set()
        return ConsoleOpen(console_url=url, transport=spec.transport)

    async def wait_opened(self) -> None:
        await asyncio.wait_for(self.opened.wait(), timeout=1.0)

    def close(self, handoff_id: str) -> None:
        self.closed.append(handoff_id)

    def resume_token(self, handoff_id: str) -> str:
        return self.resume_tokens[handoff_id]


class FakeCheckpointService:
    """Minimal CheckpointService double with a controllable gate (race tests)."""

    def __init__(self) -> None:
        self.calls = 0
        self.fail: Exception | None = None
        self.gate: asyncio.Event | None = None
        self.started = asyncio.Event()

    async def force(self, session: Any, **kwargs: Any) -> object:
        self.calls += 1
        self.started.set()
        if self.gate is not None:
            await self.gate.wait()
        if self.fail is not None:
            raise self.fail
        from pagehand.domain.checkpoint import Checkpoint

        seq = int(getattr(session, "checkpoint_seq", 0)) + 1
        session.checkpoint_seq = seq
        return Checkpoint(
            seq=seq,
            at_ms=int(kwargs.get("now_ms", 0)),
            last_url=str(getattr(getattr(session, "page", None), "url", "")),
            consistent=bool(kwargs.get("consistent", True)),
        )


class FakeStateService:
    """StateService double that records capture/restore without crypto."""

    async def restore(self, session: object, state: object) -> None:
        del session, state

    def load_checkpoint(self, profile_id: str, *, now_ms: int) -> object | None:
        del profile_id, now_ms
        return None
