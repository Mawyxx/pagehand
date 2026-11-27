"""M4 runtime enforcement — route interception (T-853 and the six modes).

The fake context/route is protocol-faithful: ``context.route``/``unroute`` are
awaited, a handler receives a route whose ``request`` is the same object the
network bridge saw, and ``continue_``/``abort``/``fulfill`` are recorded with
their kwargs. Every mode, precedence, the apply-time header/target denylist and
context-scoped teardown are exercised without a real browser.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any

import pytest

from pagehand.adapters.memory.routes import InMemoryRouteStore
from pagehand.adapters.memory.streams import InMemoryStreamStore
from pagehand.adapters.playwright.route_bridge import PlaywrightRouteBridge
from pagehand.application.audit import AuditLog
from pagehand.application.events import EventService
from pagehand.application.network import NetworkService
from pagehand.application.network_ingest import IngestRequest, NetworkIngest
from pagehand.application.routes import RouteService
from pagehand.application.session import Session, SessionRegistry
from pagehand.domain.bounds import NetworkBounds
from pagehand.domain.errors import ErrorCode, PageHandError
from tests.fakes.browser import FakeBrowserDriver, FakePage
from tests.fakes.clock import FakeClock, FakeSleeper, SeqIdGenerator
from tests.fakes.network import InMemoryNetworkRecorder as FakeRecorder


@dataclass
class FakeRequest:
    url: str
    method: str = "GET"
    resource_type: str = "xhr"
    headers: dict[str, str] = field(default_factory=lambda: {"X-Trace": "1"})
    frame: Any = None
    post_data_buffer: bytes | None = None


@dataclass
class FakeRoute:
    request: FakeRequest
    calls: list[tuple[str, dict[str, object]]] = field(default_factory=list)

    async def continue_(self, **kwargs: object) -> None:
        self.calls.append(("continue", dict(kwargs)))

    async def abort(self, reason: str) -> None:
        self.calls.append(("abort", {"reason": reason}))

    async def fulfill(self, **kwargs: object) -> None:
        self.calls.append(("fulfill", dict(kwargs)))


class FakeContext:
    def __init__(self) -> None:
        self.routes: list[tuple[str, Any]] = []
        self.unroutes: list[tuple[str, Any]] = []
        self.fail_unroute = False

    async def route(self, pattern: str, handler: Any) -> None:
        self.routes.append((pattern, handler))

    async def unroute(self, pattern: str, handler: Any) -> None:
        if self.fail_unroute:
            raise RuntimeError("context already closed")
        self.unroutes.append((pattern, handler))


@dataclass
class Stack:
    session: Session
    sessions: SessionRegistry
    clock: FakeClock
    sleeper: FakeSleeper
    recorder: FakeRecorder
    service: NetworkService
    routes: RouteService
    ingest: NetworkIngest


async def _stack() -> Stack:
    clock = FakeClock()
    sessions = SessionRegistry(FakeBrowserDriver(FakePage()), clock, SeqIdGenerator())
    session = await sessions.open(profile_id="default")
    recorder = FakeRecorder(clock=clock, bounds=NetworkBounds())
    events = EventService(clock)
    ingest = NetworkIngest(recorder, sessions, events, InMemoryStreamStore())
    service = NetworkService(recorder, sessions)
    store = InMemoryRouteStore()
    routes = RouteService(store, sessions, audit=AuditLog())
    return Stack(
        session=session,
        sessions=sessions,
        clock=clock,
        sleeper=FakeSleeper(clock),
        recorder=recorder,
        service=service,
        routes=routes,
        ingest=ingest,
    )


def _bridge(
    stack: Stack,
    *,
    request_ids: Any = None,
    frame_id: Any = None,
) -> PlaywrightRouteBridge:
    counter = {"value": 0}

    def next_id(_request: object) -> str:
        counter["value"] += 1
        return f"req_route_{counter['value']}"

    return PlaywrightRouteBridge(
        stack.routes,
        stack.ingest,
        stack.session,
        request_ids or next_id,
        sleeper=stack.sleeper,
        frame_id=frame_id,
        bounds=NetworkBounds(),
    )


async def _install(bridge: PlaywrightRouteBridge) -> FakeContext:
    context = FakeContext()
    await bridge.attach(SimpleNamespace(context=context))
    return context


async def _hit(context: FakeContext, request: FakeRequest) -> FakeRoute:
    route = FakeRoute(request)
    handler = context.routes[0][1]
    await handler(route)
    return route


def _records(stack: Stack) -> list[dict[str, object]]:
    return list(stack.service.list(stack.session.session_id)["records"])


# --------------------------------------------------------------------------- T-853
async def test_t853_each_mode_names_the_applied_rule() -> None:
    stack = await _stack()
    for rule_id, mode, url in (
        ("r_block", "block", "https://app.test/api/blocked"),
        ("r_fulfill", "fulfill", "https://app.test/api/fulfilled"),
        ("r_header", "header", "https://app.test/api/headed"),
    ):
        payload: dict[str, object] = {
            "id": rule_id,
            "mode": mode,
            "match": {"url_glob": url},
        }
        if mode == "fulfill":
            payload.update({"status": 200, "headers": {"x-rule": rule_id}})
        if mode == "header":
            payload["headers"] = {"x-rule": rule_id}
        await stack.routes.add(stack.session.session_id, payload)
    bridge = _bridge(stack)
    context = await _install(bridge)
    # The page request callback already created the record for the plain URL;
    # the allow path must leave that record untouched (no marker).
    stack.ingest.request_started(
        stack.session,
        IngestRequest(
            request_id="req_plain",
            method="GET",
            url="https://app.test/api/plain",
            resource_type="xhr",
        ),
    )

    await _hit(context, FakeRequest("https://app.test/api/blocked"))
    await _hit(context, FakeRequest("https://app.test/api/fulfilled"))
    await _hit(context, FakeRequest("https://app.test/api/headed"))
    await _hit(context, FakeRequest("https://app.test/api/plain"))

    rows = {row["url"]: row for row in _records(stack)}
    assert rows["https://app.test/api/blocked"]["intercepted"] == "block"
    assert rows["https://app.test/api/blocked"]["rule_id"] == "r_block"
    assert rows["https://app.test/api/fulfilled"]["intercepted"] == "fulfill"
    assert rows["https://app.test/api/fulfilled"]["rule_id"] == "r_fulfill"
    assert rows["https://app.test/api/headed"]["intercepted"] == "header"
    assert rows["https://app.test/api/headed"]["rule_id"] == "r_header"
    assert rows["https://app.test/api/plain"]["intercepted"] is None
    assert rows["https://app.test/api/plain"]["rule_id"] is None


async def test_allow_is_the_implicit_default_and_records_nothing() -> None:
    stack = await _stack()
    await stack.routes.add(
        stack.session.session_id,
        {"id": "r_allow", "mode": "allow", "match": {"url_glob": "*/allowed"}},
    )
    context = await _install(_bridge(stack))
    route = await _hit(context, FakeRequest("https://app.test/allowed"))
    assert route.calls == [("continue", {})]
    assert _records(stack) == []


# --------------------------------------------------------------------------- modes
async def test_block_aborts_with_the_client_reason() -> None:
    stack = await _stack()
    await stack.routes.add(
        stack.session.session_id,
        {"id": "r1", "mode": "block", "match": {"url_glob": "*/ads/*"}},
    )
    context = await _install(_bridge(stack))
    route = await _hit(context, FakeRequest("https://app.test/ads/banner.png"))
    assert route.calls == [("abort", {"reason": "blockedbyclient"})]


async def test_fulfill_uses_declared_status_headers_and_body() -> None:
    stack = await _stack()
    await stack.routes.add(
        stack.session.session_id,
        {
            "id": "r2",
            "mode": "fulfill",
            "match": {"url_glob": "*/api/experiments"},
            "status": 201,
            "headers": {"content-type": "application/json", "x-rule": "r2"},
            "body": '{"variant":"A"}',
        },
    )
    context = await _install(_bridge(stack))
    route = await _hit(context, FakeRequest("https://app.test/api/experiments"))
    assert route.calls[0][0] == "fulfill"
    call = route.calls[0][1]
    assert call["status"] == 201
    assert call["headers"] == {"content-type": "application/json", "x-rule": "r2"}
    assert call["body"] == '{"variant":"A"}'


async def test_redirect_answers_with_a_location_and_never_navigates_itself() -> None:
    stack = await _stack()
    await stack.routes.add(
        stack.session.session_id,
        {"id": "r3", "mode": "redirect", "to": "/next", "match": {"url_glob": "*/old"}},
    )
    context = await _install(_bridge(stack))
    route = await _hit(context, FakeRequest("https://app.test/old"))
    assert route.calls == [("fulfill", {"status": 302, "headers": {"location": "/next"}})]


async def test_redirect_target_is_revalidated_at_apply_time() -> None:
    stack = await _stack()

    class ForgedRoutes:
        def select(
            self, session_id: str, request: object, *, tab_id: str | None = None
        ) -> dict[str, object]:
            return {"mode": "redirect", "rule_id": "r_forged", "to": "file:///etc/passwd"}

    context = FakeContext()
    bridge = PlaywrightRouteBridge(
        ForgedRoutes(),  # type: ignore[arg-type]
        stack.ingest,
        stack.session,
        lambda request: "req_forged",
        sleeper=stack.sleeper,
    )
    await bridge.attach(SimpleNamespace(context=context))
    route = await _hit(context, FakeRequest("https://app.test/old"))
    assert route.calls == [("abort", {"reason": "blockedbyclient"})]
    assert bridge.failures == 1


async def test_header_rule_merges_request_headers_and_applies_the_override() -> None:
    stack = await _stack()
    await stack.routes.add(
        stack.session.session_id,
        {
            "id": "r4",
            "mode": "header",
            "match": {"url_glob": "*/api/*"},
            "headers": {"X-Trace": "rule", "x-extra": "1"},
        },
    )
    context = await _install(_bridge(stack))
    route = await _hit(
        context,
        FakeRequest(
            "https://app.test/api/x",
            headers={"X-Trace": "browser", "Accept": "*/*"},
        ),
    )
    assert route.calls[0][0] == "continue"
    assert route.calls[0][1]["headers"] == {
        "Accept": "*/*",
        "X-Trace": "rule",
        "x-extra": "1",
    }


async def test_header_rule_never_injects_credentials_and_drops_them_at_apply_time() -> None:
    stack = await _stack()

    class ForgedRoutes:
        def select(
            self, session_id: str, request: object, *, tab_id: str | None = None
        ) -> dict[str, object]:
            return {
                "mode": "header",
                "rule_id": "r_forged",
                "headers": {"authorization": "Bearer SECRET", "cookie": "a=1", "x-ok": "1"},
            }

    context = FakeContext()
    bridge = PlaywrightRouteBridge(
        ForgedRoutes(),  # type: ignore[arg-type]
        stack.ingest,
        stack.session,
        lambda request: "req_forged",
        sleeper=stack.sleeper,
    )
    await bridge.attach(SimpleNamespace(context=context))
    route = await _hit(context, FakeRequest("https://app.test/api/x"))
    sent = route.calls[0][1]["headers"]
    assert sent == {"X-Trace": "1", "x-ok": "1"}
    assert all(name.lower() not in {"authorization", "cookie"} for name in sent)


async def test_header_rule_with_only_forbidden_headers_continues_untouched() -> None:
    stack = await _stack()

    class ForgedRoutes:
        def select(
            self, session_id: str, request: object, *, tab_id: str | None = None
        ) -> dict[str, object]:
            return {
                "mode": "header",
                "rule_id": "r_forged",
                "headers": {"authorization": "Bearer SECRET"},
            }

    bridge = PlaywrightRouteBridge(
        ForgedRoutes(),  # type: ignore[arg-type]
        stack.ingest,
        stack.session,
        lambda request: "req_forged",
        sleeper=stack.sleeper,
    )
    context = await _install(bridge)
    route = await _hit(context, FakeRequest("https://app.test/api/x"))
    assert route.calls == [("continue", {})]


async def test_delay_sleeps_then_continues_inside_the_cap() -> None:
    stack = await _stack()
    await stack.routes.add(
        stack.session.session_id,
        {"id": "r5", "mode": "delay", "delay_ms": 700, "match": {"url_glob": "*/slow"}},
    )
    context = await _install(_bridge(stack))
    route = await _hit(context, FakeRequest("https://app.test/slow"))
    assert stack.sleeper.sleeps == [700]
    assert route.calls == [("continue", {})]


# --------------------------------------------------------------------------- policy
async def test_precedence_applies_exactly_one_higher_priority_rule() -> None:
    stack = await _stack()
    await stack.routes.add(
        stack.session.session_id,
        {"id": "r_low", "mode": "allow", "priority": 1, "match": {"url_glob": "*/api/x"}},
    )
    await stack.routes.add(
        stack.session.session_id,
        {"id": "r_high", "mode": "block", "priority": 9, "match": {"url_glob": "*/api/x"}},
    )
    context = await _install(_bridge(stack))
    route = await _hit(context, FakeRequest("https://app.test/api/x"))
    assert route.calls == [("abort", {"reason": "blockedbyclient"})]
    assert _records(stack)[0]["rule_id"] == "r_high"


async def test_frame_scoped_rule_uses_the_registry_frame_path() -> None:
    stack = await _stack()
    await stack.routes.add(
        stack.session.session_id,
        {
            "id": "r_frame",
            "mode": "block",
            "match": {"url_glob": "*/child", "frame_id": "f0.1"},
        },
    )
    bridge = _bridge(stack, frame_id=lambda frame: frame)
    context = await _install(bridge)
    blocked = await _hit(context, FakeRequest("https://app.test/child", frame="f0.1"))
    assert blocked.calls == [("abort", {"reason": "blockedbyclient"})]

    other_frame = await _hit(context, FakeRequest("https://app.test/child", frame="f0.2"))
    assert other_frame.calls == [("continue", {})]


async def test_unknown_mode_falls_back_to_allow() -> None:
    stack = await _stack()

    class ForgedRoutes:
        def select(
            self, session_id: str, request: object, *, tab_id: str | None = None
        ) -> dict[str, object]:
            return {"mode": "teleport", "rule_id": "r_x"}

    bridge = PlaywrightRouteBridge(
        ForgedRoutes(),  # type: ignore[arg-type]
        stack.ingest,
        stack.session,
        lambda request: "req_x",
        sleeper=stack.sleeper,
    )
    context = await _install(bridge)
    route = await _hit(context, FakeRequest("https://app.test/x"))
    assert route.calls == [("continue", {})]


async def test_route_without_a_request_continues() -> None:
    stack = await _stack()
    bridge = _bridge(stack)
    context = await _install(bridge)
    route = FakeRoute(request=None)  # type: ignore[arg-type]
    await context.routes[0][1](route)
    assert route.calls == [("continue", {})]


async def test_note_failure_never_raises_into_the_browser_callback() -> None:
    stack = await _stack()
    await stack.routes.add(
        stack.session.session_id,
        {"id": "r1", "mode": "block", "match": {"url_glob": "*/x"}},
    )

    def broken(_request: object) -> str:
        raise PageHandError(ErrorCode.SCHEMA_INVALID, "no id")

    bridge = _bridge(stack, request_ids=broken)
    context = await _install(bridge)
    route = await _hit(context, FakeRequest("https://app.test/x"))
    assert route.calls == [("abort", {"reason": "blockedbyclient"})]
    assert bridge.failures == 1


# --------------------------------------------------------------------------- teardown
async def test_a_route_that_cannot_be_aborted_only_counts_the_failure() -> None:
    stack = await _stack()

    class ForgedRoutes:
        def select(
            self, session_id: str, request: object, *, tab_id: str | None = None
        ) -> dict[str, object]:
            return {"mode": "redirect", "rule_id": "r_bad", "to": "file:///etc/passwd"}

    class BrokenRoute(FakeRoute):
        async def abort(self, reason: str) -> None:
            raise RuntimeError("route already resolved")

    bridge = PlaywrightRouteBridge(
        ForgedRoutes(),  # type: ignore[arg-type]
        stack.ingest,
        stack.session,
        lambda request: "req_bad",
        sleeper=stack.sleeper,
    )
    context = await _install(bridge)
    route = BrokenRoute(FakeRequest("https://app.test/x"))
    await context.routes[0][1](route)
    assert bridge.failures == 2
    assert route.calls == []


async def test_teardown_unroutes_the_context_and_ignores_late_routes() -> None:
    stack = await _stack()
    await stack.routes.add(
        stack.session.session_id,
        {"id": "r1", "mode": "block", "match": {"url_glob": "*/x"}},
    )
    bridge = _bridge(stack)
    context = await _install(bridge)
    await bridge.attach(SimpleNamespace(context=context))  # second attach is a no-op
    assert len(context.routes) == 1

    bridge.unbind()
    await bridge.close()
    assert context.unroutes == [(context.routes[0][0], context.routes[0][1])]

    late = await _hit(context, FakeRequest("https://app.test/x"))
    assert late.calls == [("abort", {"reason": "blockedbyclient"})]


async def test_teardown_failure_is_counted_not_raised() -> None:
    stack = await _stack()
    context = FakeContext()
    bridge = _bridge(stack)
    await bridge.attach(SimpleNamespace(context=context))
    context.fail_unroute = True
    await bridge.close()
    assert bridge.failures == 1


async def test_attach_without_a_context_is_a_noop() -> None:
    stack = await _stack()
    bridge = _bridge(stack)
    await bridge.attach(object())
    await bridge.close()
    assert bridge.failures == 0


@pytest.mark.parametrize(
    ("status", "expected"),
    [(204, 204), (99, 200), (600, 200), (True, 200), ("200", 200), (None, 200)],
)
async def test_fulfill_status_is_defensively_coerced(status: object, expected: int) -> None:
    stack = await _stack()

    class ForgedRoutes:
        def select(
            self, session_id: str, request: object, *, tab_id: str | None = None
        ) -> dict[str, object]:
            return {"mode": "fulfill", "rule_id": "r_x", "status": status, "body": None}

    bridge = PlaywrightRouteBridge(
        ForgedRoutes(),  # type: ignore[arg-type]
        stack.ingest,
        stack.session,
        lambda request: "req_x",
        sleeper=stack.sleeper,
    )
    context = await _install(bridge)
    route = await _hit(context, FakeRequest("https://app.test/x"))
    assert route.calls[0][1]["status"] == expected
    assert route.calls[0][1]["body"] is None
