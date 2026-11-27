"""Playwright network bridge — the adapter edge into ``NetworkIngest``.

The bridge translates Playwright request/response/failed callbacks into the
frozen ingest DTOs and installs the context WebSocket route (ADR 0067). It owns
no journal, no epoch and no frame buffer: the application ``NetworkIngest``
allocates ``Session.network_seq``, the recorder stores the record and the event
ring reads the same fact.

Playwright's async emitter does not await coroutine listeners, so every handler
is synchronous and schedules a task with a strong reference plus a done callback
that consumes failures; cancellation is never swallowed. The one awaited step is
``attach``: ``context.route_web_socket`` must exist before the page opens a
socket. Bodies obey one policy (``network_map``): read only when the reported
size is inside ``NetworkBounds.body_artifact_max``; a larger body is never read
into memory. Logs/audit are not written here: records are the complete
agent-visible view (ADR 0060).
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from pagehand.adapters.playwright import network_map as net
from pagehand.adapters.playwright.recorder_tasks import TaskScope
from pagehand.adapters.playwright.socket_bridge import RouteWebSocketBridge
from pagehand.adapters.playwright.sse_capture import SseCaptureBridge
from pagehand.domain.bounds import NetworkBounds
from pagehand.domain.errors import PageHandError
from pagehand.domain.network_body import RecordBody
from pagehand.domain.network_ingest_types import IngestResponse, is_sse_mime
from pagehand.ports.ids import IdGenerator
from pagehand.ports.network import NetworkIngestPort, NetworkTarget

# Bounded id cache: a response reuses the request id and a long session must
# not retain every Playwright request object (A42/A14).
_REQUEST_ID_CACHE = 4096


class PlaywrightNetworkBridge:
    """Map Playwright page events into one ``NetworkIngest`` writer."""

    def __init__(
        self,
        ingest: NetworkIngestPort,
        session: NetworkTarget,
        ids: IdGenerator,
        *,
        bounds: NetworkBounds | None = None,
        now_ms: Callable[[], int] | None = None,
    ) -> None:
        self._ingest = ingest
        self._session = session
        self._ids = ids
        self._bounds = bounds or NetworkBounds()
        self._now_ms = now_ms
        self._page: Any = None
        self._page_handlers: list[tuple[str, Callable[..., object]]] = []
        self._request_ids: dict[int, tuple[Any, str]] = {}
        self._scope = TaskScope()
        # ADR 0067: the route bridge is also the session's StreamTransmitter.
        self.sockets = RouteWebSocketBridge(ingest, session)
        # ADR 0068: the one SSE producer; it writes into the same StreamStore.
        self.sse = SseCaptureBridge(ingest, session, now_ms=now_ms, bounds=self._bounds)
        self._closed = False

    # -- lifecycle ---------------------------------------------------------

    async def attach(self, page: Any) -> None:
        """Install the page handlers and the context WebSocket route once."""
        if self._page is not None or self._closed:
            return
        self._page = page
        listeners = [
            ("request", self._on_request),
            ("response", self._on_response),
            ("requestfailed", self._on_request_failed),
        ]
        for event, handler in listeners:
            net.listen(page, event, handler)
            self._page_handlers.append((event, handler))
        # The route install is awaited so a socket created right after attach
        # is already routed (ADR 0067); observing the page socket is the
        # bridge's own fallback when the engine cannot route.
        await self.sockets.attach(page)
        # The CDP domain must be enabled before the page opens its EventSource.
        await self.sse.attach(page)

    def unbind(self) -> None:
        """Synchronous teardown used by a close hook: stop callbacks now."""
        if self._closed:
            return
        self._closed = True
        self._detach()
        self.sockets.shutdown()
        self.sse.shutdown()
        self._scope.cancel()

    async def close(self) -> None:
        """Cancellation-safe teardown; a late callback is ignored, never fatal."""
        if not self._closed:
            self._closed = True
            self._detach()
            self.sockets.shutdown()
            self.sse.shutdown()
        await self._scope.close()
        self._request_ids.clear()

    async def drain(self) -> None:
        """Await pending metadata reads (deterministic tests and orderly close)."""
        await self._scope.drain()

    @property
    def pending(self) -> int:
        return self._scope.pending

    @property
    def failures(self) -> int:
        return self._scope.failures + self.sockets.failures

    @property
    def dropped(self) -> int:
        return self._scope.dropped + self.sockets.dropped

    @property
    def capped(self) -> int:
        return self.sockets.capped

    @property
    def sse_stats(self) -> dict[str, object]:
        """The SSE producer's honest counters (no payload, ids/counts only)."""
        return self.sse.stats()

    def request_id(self, request: Any) -> str:
        """The one id for a Playwright request; the route interceptor shares it."""
        return self._request_id(request)

    # -- page callbacks ----------------------------------------------------

    def _on_request(self, request: Any) -> None:
        if self._closed:
            return
        request_id = self._request_id(request)
        # The gate must exist before enrichment is scheduled: a response emitted
        # in the same tick would otherwise see an inert guard and drop.
        self._scope.begin(request_id)
        if not self._record_request(request, request_id):
            self._scope.settle(request_id)
            return
        self._scope.spawn(self._handle_request_headers(request, request_id))

    def _on_response(self, response: Any) -> None:
        if self._closed:
            return
        request = getattr(response, "request", None)
        if request is None:
            self.sockets.note_drop()
            return
        self._scope.spawn(self._handle_response(response, self._request_id(request)))

    def _on_request_failed(self, request: Any) -> None:
        if self._closed:
            return
        self._scope.spawn(self._handle_failed(request, self._request_id(request)))

    # -- async ingest ------------------------------------------------------

    def _record_request(self, request: Any, request_id: str) -> bool:
        """Create the record and request event now, before the request completes.

        Only synchronous Playwright facts are read here: awaiting
        ``Request.sizes()`` at request start would hide an in-flight or
        long-poll request until it finishes. The body is the buffer Playwright
        already holds, capped at storage.
        """
        try:
            self._ingest.request_started(
                self._session,
                net.ingest_request(
                    request,
                    request_id=request_id,
                    tab_id=self._session.tab_id,
                    navigation_id=self._session.navigation_id,
                    bounds=self._bounds,
                ),
            )
        except PageHandError:
            self._scope.note_failure()
            return False
        return True

    async def _handle_request_headers(self, request: Any, request_id: str) -> None:
        """Enrich the record with ordered duplicate headers; never re-create it."""
        try:
            headers = await net.ordered_headers(request)
            self._ingest.request_headers(self._session, request_id, headers)
        finally:
            self._scope.settle(request_id)

    async def _handle_response(self, response: Any, request_id: str) -> None:
        await self._scope.ready(request_id)
        headers = await net.ordered_headers(response)
        mime = net.mime_type(headers)
        url = net.text(getattr(response, "url", ""))
        request = getattr(response, "request", None)
        if is_sse_mime(mime):
            # A live event stream has no bounded body: register the response
            # first (so the CDP events have a connection to land on) and never
            # buffer it. Event data is read through page_ws (ADR 0068).
            self._ingest.response_received(
                self._session,
                request_id,
                IngestResponse(
                    status=int(getattr(response, "status", 0)),
                    mime_type=mime,
                    final_url=url,
                    headers=headers,
                    body=RecordBody(unavailable_reason="streaming"),
                    timing=net.timing_map(getattr(request, "timing", None)),
                    redirect_chain=net.redirect_chain(request, self._bounds),
                ),
            )
            self.sse.observe_response(
                request_id,
                url,
                mime,
                None if self._now_ms is None else self._now_ms(),
            )
            return
        captured = await net.response_body(response, self._bounds)
        self._ingest.response_received(
            self._session,
            request_id,
            IngestResponse(
                status=int(getattr(response, "status", 0)),
                mime_type=mime,
                final_url=url,
                headers=headers,
                body=captured.body,
                response_bytes=captured.encoded_bytes,
                body_bytes=captured.body_bytes,
                timing=net.timing_map(getattr(request, "timing", None)),
                redirect_chain=net.redirect_chain(request, self._bounds),
            ),
        )

    async def _handle_failed(self, request: Any, request_id: str) -> None:
        await self._scope.ready(request_id)
        failure = getattr(request, "failure", None)
        self._ingest.request_failed(
            self._session, request_id, net.text(failure) or "request failed"
        )

    def _request_id(self, request: Any) -> str:
        key = id(request)
        known = self._request_ids.get(key)
        if known is not None and known[0] is request:
            return known[1]
        value = self._ids.request()
        self._request_ids[key] = (request, value)
        if len(self._request_ids) > _REQUEST_ID_CACHE:
            self._request_ids.pop(next(iter(self._request_ids)))
        return value

    # -- teardown ----------------------------------------------------------

    def _detach(self) -> None:
        if self._page is not None:
            for event, handler in self._page_handlers:
                net.drop_listener(self._page, event, handler)
        self._page_handlers.clear()
        self._page = None


__all__ = ["PlaywrightNetworkBridge"]
