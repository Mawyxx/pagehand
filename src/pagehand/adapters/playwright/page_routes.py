"""Route/network binding surface for ``PlaywrightPage`` (composition-only).

Why a mixin: the page handle is already at the A11 file limit, and route binding
is a separate concern from DOM/action methods. The mixin holds no state of its
own; it reads the handle's ``_page``/``_frames``/``_network``/``_routes`` and the
closed flag. Both binds are async because Playwright installs ``context.route``
and ``context.route_web_socket`` with an awaited call (ADR 0067).
"""

from __future__ import annotations

from typing import Any

from pagehand.adapters.playwright.frames import FrameRegistry


class PageRouteMixin:
    _page: Any
    _frames: FrameRegistry
    _network: Any
    _routes: Any
    _closed: bool

    async def bind_network(self, bridge: Any) -> None:
        """Attach the Playwright network bridge to this page (composition only)."""
        if self._network is not None or self._closed:
            return
        self._network = bridge
        await bridge.attach(self._page)

    async def bind_routes(self, bridge: Any) -> None:
        """Attach the context route bridge (composition only; async install)."""
        if self._routes is not None or self._closed:
            return
        self._routes = bridge
        attach = getattr(bridge, "attach", None)
        if callable(attach):
            await attach(self._page)

    def frame_id_of(self, request: Any) -> str | None:
        """Stable ``f0``/``f0.1`` path for a request's frame (route matching)."""
        frame = getattr(request, "frame", None)
        return None if frame is None else self._frames.frame_id(frame)

    def request_id_of(self, request: Any) -> str | None:
        """The network bridge's id for this request; ``None`` without a bridge."""
        ask = getattr(self._network, "request_id", None)
        return None if not callable(ask) else str(ask(request))


__all__ = ["PageRouteMixin"]
