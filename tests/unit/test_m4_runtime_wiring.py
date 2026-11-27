"""M4 runtime wiring — route binding through the composition root.

The binder installs exactly one context route after the network bridge, shares
the network bridge's request id, and is a no-op for a page that cannot host a
route (the fake/unsupported driver). Teardown order is route first, then the
network bridge, then the page.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any

from pagehand.adapters.memory.network import InMemoryNetworkRecorder
from pagehand.adapters.memory.routes import InMemoryRouteStore
from pagehand.adapters.memory.streams import InMemoryStreamStore
from pagehand.adapters.playwright.page_handle import PlaywrightPage
from pagehand.application.network_ingest import NetworkIngest
from pagehand.application.routes import RouteService
from pagehand.application.session import SessionRegistry
from pagehand.composition import App, build_app
from pagehand.composition_network import _wire_routes
from pagehand.config import Config
from pagehand.domain.errors import ErrorCode, PageHandError
from tests.fakes.browser import FakeBrowserDriver, FakePage
from tests.fakes.clock import FakeClock, FakeSleeper, SeqIdGenerator
from tests.fakes.extractor import FakeExtractor


@dataclass
class FakeRequest:
    url: str = "https://app.test/api/cart"
    method: str = "GET"
    resource_type: str = "xhr"
    headers: dict[str, str] = field(default_factory=dict)
    frame: Any = "f0"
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


class RouteContext:
    def __init__(self) -> None:
        self.routes: list[tuple[str, Any]] = []
        self.unroutes: list[tuple[str, Any]] = []

    async def route(self, pattern: str, handler: Any) -> None:
        self.routes.append((pattern, handler))

    async def unroute(self, pattern: str, handler: Any) -> None:
        self.unroutes.append((pattern, handler))


class BindablePage(FakePage):
    """A fake page that can host both bridges, like ``PlaywrightPage``."""

    def __init__(self) -> None:
        super().__init__(url="https://app.test/")
        self.context = RouteContext()
        self.listeners: list[tuple[str, Any]] = []
        self.network_bridge: Any = None
        self.route_bridge: Any = None

    def on(self, event: str, handler: Any) -> None:
        self.listeners.append((event, handler))

    def remove_listener(self, event: str, handler: Any) -> None:
        self.listeners = [item for item in self.listeners if item != (event, handler)]

    async def bind_network(self, bridge: Any) -> None:
        self.network_bridge = bridge
        await bridge.attach(self)

    def request_id_of(self, request: Any) -> str:
        return str(self.network_bridge.request_id(request))

    def frame_id_of(self, request: Any) -> str:
        return str(getattr(request, "frame", "f0"))

    async def bind_routes(self, bridge: Any) -> None:
        self.route_bridge = bridge
        await bridge.attach(self)


async def _app(page: Any) -> tuple[App, FakeBrowserDriver]:
    clock = FakeClock()
    driver = FakeBrowserDriver(page)
    app = await build_app(
        Config(real_io=False),
        driver=driver,
        extractor=FakeExtractor(),
        clock=clock,
        sleeper=FakeSleeper(clock),
    )
    return app, driver


async def test_route_bridge_is_installed_and_enforced_through_composition() -> None:
    page = BindablePage()
    app, _ = await _app(page)
    try:
        opened = await app.tools.dispatch("page_session", {"action": "open"})
        assert opened.data is not None
        session_id = str(opened.data["session"]["session_id"])
        assert page.route_bridge is not None
        assert len(page.context.routes) == 1
        assert page.context.routes[0][0] == "**/*"

        await app.routes.add(
            session_id,
            {"id": "r_cart", "mode": "block", "match": {"url_glob": "*/api/cart"}},
        )
        handler = page.context.routes[0][1]
        route = FakeRoute(FakeRequest())
        await handler(route)
        assert route.calls == [("abort", {"reason": "blockedbyclient"})]

        rows = app.network.list(session_id)["records"]
        assert len(rows) == 1
        assert rows[0]["request_id"] == "req_1"
        assert rows[0]["intercepted"] == "block"
        assert rows[0]["rule_id"] == "r_cart"
    finally:
        await app.close()


class _Sessions:
    def __init__(self) -> None:
        self.binder: Any = None

    def set_route_binder(self, binder: Any) -> None:
        self.binder = binder


async def _ingest() -> NetworkIngest:
    clock = FakeClock()
    sessions = SessionRegistry(FakeBrowserDriver(FakePage()), clock, SeqIdGenerator())
    return NetworkIngest(
        InMemoryNetworkRecorder(clock=clock), sessions, _Events(clock), InMemoryStreamStore()
    )


class _Events:
    def __init__(self, clock: FakeClock) -> None:
        self._clock = clock

    def bind_network_ingest(self, session_id: str) -> None:
        return None

    def bind_network_signal(self, session_id: str) -> None:
        return None

    def release_network(self, session_id: str) -> None:
        return None

    def record_request(self, *args: object, **kwargs: object) -> None:
        return None

    def record_response(self, *args: object, **kwargs: object) -> None:
        return None


async def test_binder_skips_a_page_without_the_route_hooks() -> None:
    sessions = _Sessions()
    routes = RouteService(
        InMemoryRouteStore(),
        SessionRegistry(FakeBrowserDriver(FakePage()), FakeClock(), SeqIdGenerator()),
    )
    _wire_routes(sessions, routes, await _ingest(), FakeSleeper(FakeClock()))  # type: ignore[arg-type]
    assert sessions.binder is not None
    await sessions.binder(SimpleNamespace(page=object()))


async def test_binder_installs_a_bridge_without_a_frame_resolver() -> None:
    sessions = _Sessions()
    registry = SessionRegistry(FakeBrowserDriver(FakePage()), FakeClock(), SeqIdGenerator())
    routes = RouteService(InMemoryRouteStore(), registry)
    _wire_routes(sessions, routes, await _ingest(), FakeSleeper(FakeClock()))  # type: ignore[arg-type]
    context = RouteContext()
    installed: dict[str, Any] = {}

    class Page:
        async def bind_routes(self, bridge: Any) -> None:
            installed["bridge"] = bridge
            await bridge.attach(SimpleNamespace(context=context))

        def request_id_of(self, request: Any) -> str:
            return "req_x"

    await sessions.binder(SimpleNamespace(page=Page()))
    assert len(context.routes) == 1
    assert installed["bridge"]._frame_id is None  # noqa: SLF001


# --------------------------------------------------------------------------- page handle
class _FakeBridge:
    def __init__(self, name: str, sink: list[str]) -> None:
        self.name = name
        self.sink = sink

    async def attach(self, page: object) -> None:
        self.sink.append(f"{self.name}:attach")

    def unbind(self) -> None:
        self.sink.append(f"{self.name}:unbind")

    async def close(self) -> None:
        self.sink.append(f"{self.name}:close")


async def test_page_handle_closes_routes_before_the_network_bridge() -> None:
    order: list[str] = []

    class Native:
        url = "about:blank"

        def on(self, event: str, handler: Any) -> None:
            return None

        async def close(self) -> None:
            order.append("page:close")

    async def fake_attach(page: object) -> None:
        order.append("route:attach")

    class RouteBridge(_FakeBridge):
        async def close(self) -> None:
            self.sink.append("route:close")

    route_bridge = RouteBridge("route", order)
    route_bridge.attach = fake_attach  # type: ignore[method-assign]
    network_bridge = _FakeBridge("network", order)
    page = PlaywrightPage(Native(), FakeClock(), SeqIdGenerator())
    assert page.request_id_of(object()) is None
    assert page.frame_id_of(object()) is None

    await page.bind_routes(route_bridge)
    await page.bind_network(network_bridge)
    await page.bind_routes(_FakeBridge("late", order))  # second bind is a no-op
    await page.close()
    assert order == [
        "route:attach",
        "network:attach",
        "route:unbind",
        "route:close",
        "network:unbind",
        "network:close",
        "page:close",
    ]


async def test_page_handle_route_failure_is_named_at_close() -> None:
    class Native:
        url = "about:blank"

        async def close(self) -> None:
            return None

    class Broken:
        async def attach(self, page: object) -> None:
            return None

        def unbind(self) -> None:
            return None

        async def close(self) -> None:
            raise PageHandError(ErrorCode.BROWSER_CRASHED, "route unroute failed")

    page = PlaywrightPage(Native(), FakeClock(), SeqIdGenerator())
    await page.bind_routes(Broken())
    try:
        await page.close()
    except PageHandError as error:
        assert error.code is ErrorCode.BROWSER_CRASHED
    else:  # pragma: no cover - a named failure must surface
        raise AssertionError("close must surface the mapped route failure")
