"""Playwright route interception — the enforcement edge for ``page_route``.

The bridge maps one Playwright ``route`` + ``Request`` to the decision owned by
``RouteService.select`` and applies exactly one mode: ``allow`` continues,
``block`` aborts, ``fulfill`` answers locally, ``redirect`` answers with a
``Location`` header, ``header`` rewrites request headers, ``delay`` waits then
continues. A route is installed per **context** (never globally) and removed on
close; the context is the browser-context scope ARCH-M4 §5 names.

Security invariants applied here, not only at ``page_route(add)``: credential
headers are dropped by ``domain.route.safe_header_pairs``, a redirect target is
revalidated as http(s)/egress-safe, and the delay is re-capped. The applied rule
is written through ``NetworkIngest`` onto the one record for the request
(``intercepted`` + ``rule_id``); no payload, header value or URL enters a log.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping, Sequence
from typing import Any

from pagehand.adapters.playwright import network_map as net
from pagehand.domain.bounds import NetworkBounds
from pagehand.domain.errors import PageHandError
from pagehand.domain.route import RouteBounds, RouteRequest
from pagehand.domain.route_policy import safe_header_pairs, validate_target
from pagehand.domain.transport import origin_label
from pagehand.ports.clock import Sleeper
from pagehand.ports.network import NetworkIngestPort, NetworkTarget
from pagehand.ports.routes import RouteSelector

ROUTE_PATTERN = "**/*"
_ABORT_REASON = "blockedbyclient"
_REDIRECT_STATUS = 302


class PlaywrightRouteBridge:
    """One context route handler bound to one session's rule set."""

    def __init__(
        self,
        routes: RouteSelector,
        ingest: NetworkIngestPort,
        session: NetworkTarget,
        request_ids: Callable[[Any], str],
        *,
        sleeper: Sleeper,
        frame_id: Callable[[Any], str | None] | None = None,
        bounds: NetworkBounds | None = None,
        route_bounds: RouteBounds | None = None,
        allowed_origins: Sequence[str] = (),
        target_check: Callable[[str, str | None], Awaitable[None]] | None = None,
        on_blocked: Callable[[str, str], None] | None = None,
    ) -> None:
        self._routes = routes
        self._ingest = ingest
        self._session = session
        self._request_ids = request_ids
        self._sleeper = sleeper
        self._frame_id = frame_id
        self._bounds = bounds or NetworkBounds()
        self._route_bounds = route_bounds or RouteBounds()
        self._origins = tuple(allowed_origins)
        self._target_check = target_check
        self._on_blocked = on_blocked
        # One bound method object: ``unroute`` must receive the same handler.
        self._handler = self._dispatch
        self._context: Any = None
        self._closed = False
        self.failures = 0

    # -- lifecycle ---------------------------------------------------------

    async def attach(self, page: Any) -> None:
        """Install the context route once; a page without a context is a no-op."""
        if self._context is not None or self._closed:
            return
        context = getattr(page, "context", None)
        install = getattr(context, "route", None)
        if context is None or not callable(install):
            return
        await install(ROUTE_PATTERN, self._handler)
        self._context = context

    def unbind(self) -> None:
        """Stop applying rules now; the HITL/policy teardown is synchronous."""
        self._closed = True

    async def close(self) -> None:
        """Remove the context route; a teardown failure is counted, not raised."""
        self._closed = True
        context, self._context = self._context, None
        unroute = getattr(context, "unroute", None)
        if not callable(unroute):
            return
        try:
            await unroute(ROUTE_PATTERN, self._handler)
        except Exception:  # the context may already be gone; close follows
            self.failures += 1

    # -- handler -----------------------------------------------------------

    async def _dispatch(self, route: Any) -> None:
        if self._closed:
            await self._safe_abort(route)
            return
        try:
            await self._apply(route)
        except Exception:  # a browser callback never raises (A10 at the edge)
            self.failures += 1
            await self._safe_abort(route)

    async def _apply(self, route: Any) -> None:
        request = getattr(route, "request", None)
        if request is None:
            await route.continue_()
            return
        decision = self._decide(request)
        mode = str(decision.get("mode") or "allow")
        if mode == "allow":
            await route.continue_()
            return
        rule_id = str(decision.get("rule_id") or "")
        if mode == "block":
            await route.abort(_ABORT_REASON)
        elif mode == "fulfill":
            await route.fulfill(
                status=self._status(decision.get("status")),
                headers=self._headers(decision.get("headers")),
                body=self._body(decision.get("body")),
            )
        elif mode == "redirect":
            await self._redirect(route, request, decision)
        elif mode == "header":
            await self._continue_with_headers(route, request, decision)
        elif mode == "delay":
            await self._delay(route, decision)
        else:
            # Unknown mode is the implicit allow, never an unhandled route.
            await route.continue_()
            return
        self._note(request, mode, rule_id)

    def _decide(self, request: Any) -> Mapping[str, object]:
        frame_id = (
            None if self._frame_id is None else self._frame_id(getattr(request, "frame", None))
        )
        identity = RouteRequest(
            url=net.text(getattr(request, "url", "")),
            method=net.text(getattr(request, "method", "GET")) or "GET",
            resource_type=net.resource_type(request),
            frame_id=frame_id,
        )
        return self._routes.select(self._session.session_id, identity, tab_id=self._session.tab_id)

    async def _redirect(self, route: Any, request: Any, decision: Mapping[str, object]) -> None:
        target = str(decision.get("to") or "")
        validate_target(target, bounds=self._route_bounds, allowed_origins=self._origins)
        if self._target_check is not None:
            try:
                # Apply-time revalidation: DNS can change after the rule was
                # stored, so the resolved address set is checked again (T-895).
                await self._target_check(target, net.text(getattr(request, "url", "")))
            except PageHandError as exc:
                self._audit_block(target, exc.code.value)
                raise
        await route.fulfill(
            status=_REDIRECT_STATUS,
            headers={"location": target},
        )

    def _audit_block(self, target: str, code: str) -> None:
        """Value-free audit of a refused redirect: code + bounded origin only."""
        if self._on_blocked is not None:
            self._on_blocked(origin_label(target), code)

    async def _continue_with_headers(
        self, route: Any, request: Any, decision: Mapping[str, object]
    ) -> None:
        raw = decision.get("headers")
        pairs = tuple(raw.items()) if isinstance(raw, Mapping) else ()
        safe = safe_header_pairs(
            tuple((str(name), str(value)) for name, value in pairs),
            bounds=self._route_bounds,
        )
        if not safe:
            # Every requested header was a credential/CRLF value: continue
            # untouched rather than send a partial rewrite (A02).
            await route.continue_()
            return
        await route.continue_(headers=_merge_headers(net.header_pairs(request), safe))

    async def _delay(self, route: Any, decision: Mapping[str, object]) -> None:
        raw = decision.get("delay_ms")
        ms = raw if isinstance(raw, int) and not isinstance(raw, bool) else 0
        ms = max(0, min(ms, self._route_bounds.delay_cap_ms))
        if ms:
            await self._sleeper.sleep_ms(ms)
        await route.continue_()

    def _note(self, request: Any, mode: str, rule_id: str) -> None:
        """Write the applied rule onto the one record; never raise into the page."""
        try:
            request_id = self._request_ids(request)
            self._ingest.request_intercepted(
                self._session,
                net.ingest_request(
                    request,
                    request_id=request_id,
                    tab_id=self._session.tab_id,
                    navigation_id=self._session.navigation_id,
                    bounds=self._bounds,
                ),
                mode=mode,
                rule_id=rule_id,
            )
        except PageHandError:
            self.failures += 1
        except Exception:  # metadata is best-effort at the callback edge
            self.failures += 1

    # -- helpers -----------------------------------------------------------

    def _status(self, value: object) -> int:
        if isinstance(value, int) and not isinstance(value, bool) and 100 <= value <= 599:
            return value
        return 200

    def _headers(self, value: object) -> dict[str, str]:
        pairs = tuple(value.items()) if isinstance(value, Mapping) else ()
        safe = safe_header_pairs(
            tuple((str(name), str(header)) for name, header in pairs),
            bounds=self._route_bounds,
        )
        return dict(safe)

    def _body(self, value: object) -> str | None:
        return value if isinstance(value, str) else None

    async def _safe_abort(self, route: Any) -> None:
        try:
            await route.abort(_ABORT_REASON)
        except Exception:  # the route may already be resolved; the browser owns it
            self.failures += 1


def _merge_headers(
    existing: tuple[tuple[str, str], ...],
    overrides: tuple[tuple[str, str], ...],
) -> dict[str, str]:
    """Case-insensitive replace on the request's own headers; nothing inherited."""
    merged = dict(existing)
    original = {name.lower(): name for name in merged}
    for name, value in overrides:
        key = name.lower()
        previous = original.pop(key, None)
        if previous is not None:
            merged.pop(previous, None)
        merged[name] = value
        original[key] = name
    return merged


__all__ = ["PlaywrightRouteBridge", "ROUTE_PATTERN"]
