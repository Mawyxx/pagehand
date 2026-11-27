"""CDP network source — the one real SSE event producer (ADR 0068).

``Network.eventSourceMessageReceived`` is the only truthful source of SSE
messages; Playwright exposes no ``EventSource`` message event. This module owns
exactly one CDP session per page target, enables the Network domain and forwards
four events to a sink as plain values:

- ``Network.responseReceived`` (SSE mime only) — the CDP side of the join;
- ``Network.eventSourceMessageReceived`` — one event callback, in arrival order;
- ``Network.loadingFinished`` / ``Network.loadingFailed`` — the close causes.

It keeps no frame, no queue and no payload: the sink (``sse_capture``) owns the
correlation and writes through ``NetworkIngestPort``. A producer that cannot
attach (no CDP, a refused ``Network.enable``) reports a named failure instead of
leaving an empty, unexplained stream. Timestamps are CDP ``MonotonicTime``
seconds; ``StreamClock`` normalizes them once onto the session clock so a frame's
``at_ms`` is comparable with the recorder's.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable, Mapping
from typing import Any, Protocol

from playwright.async_api import Error as PlaywrightError

from pagehand.adapters.playwright import network_map as net
from pagehand.domain.network_ingest_types import is_sse_mime

NETWORK_ENABLE = "Network.enable"
EVENT_SOURCE_MESSAGE = "Network.eventSourceMessageReceived"
EVENT_RESPONSE = "Network.responseReceived"
EVENT_FINISHED = "Network.loadingFinished"
EVENT_FAILED = "Network.loadingFailed"
# The CDPSession itself emits ``close`` when the engine drops it (tab crash,
# target detach): the only real detach signal, distinct from our own teardown.
EVENT_CLOSE = "close"
CDP_EVENTS = (EVENT_SOURCE_MESSAGE, EVENT_RESPONSE, EVENT_FINISHED, EVENT_FAILED)


class CdpEventSink(Protocol):
    """What the source forwards; the sink owns correlation and the store."""

    def on_response(self, request_id: str, url: str, mime: str, at_ms: int) -> None: ...

    def on_message(
        self,
        request_id: str,
        event_name: str | None,
        event_id: str | None,
        data: str,
        at_ms: int,
    ) -> None: ...

    def on_finished(self, request_id: str, at_ms: int) -> None: ...

    def on_failed(self, request_id: str, error: str, at_ms: int) -> None: ...

    def on_detached(self) -> None: ...

    def on_producer_failure(self, reason: str) -> None: ...


def _monotonic_ms() -> int:
    return time.monotonic_ns() // 1_000_000


class StreamClock:
    """One session clock; CDP timestamps are normalized against the first one.

    Anchoring on the first observed CDP timestamp keeps callback order and makes
    ``at_ms`` monotonic on the session clock without reading a second clock.
    """

    def __init__(self, now_ms: Callable[[], int] | None = None) -> None:
        self._now_ms = now_ms or _monotonic_ms
        self._anchor: tuple[float, int] | None = None

    def now(self) -> int:
        return int(self._now_ms())

    def normalize(self, timestamp: object) -> int:
        now = self.now()
        if isinstance(timestamp, bool) or not isinstance(timestamp, int | float):
            return now
        value = float(timestamp)
        if self._anchor is None:
            self._anchor = (value, now)
        base_value, base_ms = self._anchor
        delta = int(round((value - base_value) * 1000))
        return base_ms + max(delta, 0)


class CdpNetworkSource:
    """One CDP session per page target; listeners in, sink out, no buffer."""

    def __init__(self, sink: CdpEventSink, *, clock: StreamClock | None = None) -> None:
        self._sink = sink
        self._clock = clock or StreamClock()
        self._session: Any = None
        self._listeners: list[tuple[str, Callable[..., object]]] = []
        self._tasks: set[asyncio.Task[None]] = set()
        self._closed = False
        self.failed = False
        self.failures = 0

    @property
    def available(self) -> bool:
        return self._session is not None

    async def attach(self, page: Any) -> bool:
        """Create the session and enable Network once; ``False`` is honest."""
        if self._session is not None or self._closed:
            return self.available
        context = getattr(page, "context", None)
        create = getattr(context, "new_cdp_session", None)
        if context is None or not callable(create):
            # The engine has no CDP surface (Firefox/WebKit): no event source.
            return False
        try:
            session = await create(page)
            await session.send(NETWORK_ENABLE, {})
        except PlaywrightError as exc:
            self.note_failure()
            self.failed = True
            self._sink.on_producer_failure(_reason(exc))
            return False
        self._session = session
        handlers = (
            (EVENT_SOURCE_MESSAGE, self._on_message),
            (EVENT_RESPONSE, self._on_response),
            (EVENT_FINISHED, self._on_finished),
            (EVENT_FAILED, self._on_failed),
            (EVENT_CLOSE, self._on_close),
        )
        for event, handler in handlers:
            net.listen(session, event, handler)
            self._listeners.append((event, handler))
        return True

    def note_failure(self) -> None:
        self.failures += 1

    def detach(self) -> None:
        """Drop the listeners and the session now; no store write happens here."""
        if self._closed:
            return
        self._closed = True
        session, self._session = self._session, None
        if session is None:
            return
        self._unlisten(session)
        self._schedule_detach(session)

    async def drain(self) -> None:
        """Await the outstanding ``CDPSession.detach`` (deterministic tests)."""
        while self._tasks:
            await asyncio.gather(*list(self._tasks), return_exceptions=True)

    # -- CDP callbacks (synchronous, like every Playwright emitter) ----------

    def _on_close(self, *_: object) -> None:
        """The engine closed the session: no more events, so the sink must know."""
        if self._closed:
            return
        self._closed = True
        session, self._session = self._session, None
        if session is not None:
            self._unlisten(session)
        self._sink.on_detached()

    def _on_response(self, params: Mapping[str, Any]) -> None:
        if self._closed:
            return
        response = params.get("response")
        if not isinstance(response, Mapping):
            return
        mime = net.text(response.get("mimeType"))
        if not is_sse_mime(mime):
            return
        self._sink.on_response(
            net.text(params.get("requestId")),
            net.text(response.get("url")),
            mime,
            self._clock.normalize(params.get("timestamp")),
        )

    def _on_message(self, params: Mapping[str, Any]) -> None:
        if self._closed:
            return
        data = params.get("data")
        self._sink.on_message(
            net.text(params.get("requestId")),
            _optional(params.get("eventName")),
            _optional(params.get("eventId")),
            data if isinstance(data, str) else net.text(data),
            self._clock.normalize(params.get("timestamp")),
        )

    def _on_finished(self, params: Mapping[str, Any]) -> None:
        if self._closed:
            return
        self._sink.on_finished(
            net.text(params.get("requestId")),
            self._clock.normalize(params.get("timestamp")),
        )

    def _on_failed(self, params: Mapping[str, Any]) -> None:
        if self._closed:
            return
        self._sink.on_failed(
            net.text(params.get("requestId")),
            net.text(params.get("errorText")) or "network_error",
            self._clock.normalize(params.get("timestamp")),
        )

    # -- teardown -----------------------------------------------------------

    def _unlisten(self, session: Any) -> None:
        for event, handler in self._listeners:
            net.drop_listener(session, event, handler)
        self._listeners.clear()

    def _schedule_detach(self, session: Any) -> None:
        detach = getattr(session, "detach", None)
        if not callable(detach):
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        task = loop.create_task(self._detach(session))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _detach(self, session: Any) -> None:
        try:
            await session.detach()
        except PlaywrightError:
            # A session the engine already dropped is gone, not a product fault;
            # it is counted so a systematic failure is still visible.
            self.note_failure()


def _optional(value: object) -> str | None:
    text = net.text(value)
    return text or None


def _reason(error: object) -> str:
    text = net.text(error).strip()
    return text[:120] or "cdp_session_unavailable"


__all__ = [
    "CDP_EVENTS",
    "EVENT_CLOSE",
    "EVENT_FAILED",
    "EVENT_FINISHED",
    "EVENT_RESPONSE",
    "EVENT_SOURCE_MESSAGE",
    "NETWORK_ENABLE",
    "CdpEventSink",
    "CdpNetworkSource",
    "StreamClock",
]
