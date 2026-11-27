"""CDP fallback — actions and shadow census when native Playwright locators fail."""

from __future__ import annotations

from typing import Any

from pagehand.adapters.playwright.frames import FrameRegistry
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.ports.browser import ShadowCounts

_KEY_CODES = {
    "Enter": (13, "Enter"),
    "Tab": (9, "Tab"),
    "Escape": (27, "Escape"),
    "Backspace": (8, "Backspace"),
    " ": (32, "Space"),
    "ArrowUp": (38, "ArrowUp"),
    "ArrowDown": (40, "ArrowDown"),
    "ArrowLeft": (37, "ArrowLeft"),
    "ArrowRight": (39, "ArrowRight"),
}


class CdpFallback:
    def __init__(self, session: Any | None) -> None:
        self._session = session

    @property
    def available(self) -> bool:
        return self._session is not None

    @classmethod
    async def create(cls, page: Any, enabled: bool = True) -> CdpFallback:
        if not enabled:
            return cls(None)
        context = getattr(page, "context", None)
        if context is None:
            owner = getattr(page, "page", None)
            context = getattr(owner, "context", None)
        if context is None:
            return cls(None)
        try:
            session = await context.new_cdp_session(page)
        except Exception:
            return cls(None)
        return cls(session)

    async def _send(self, method: str, params: dict[str, Any] | None = None) -> Any:
        if self._session is None:
            raise PageHandError(
                ErrorCode.BROWSER_DEGRADED,
                "CDP fallback is not available for this engine",
            )
        return await self._session.send(method, params or {})

    async def _node_id(self, selector: str) -> int:
        document = await self._send("DOM.getDocument", {"depth": -1, "pierce": True})
        node_id = int(document["root"]["nodeId"])
        parts = [piece.strip() for piece in selector.split(">>")]
        for index, part in enumerate(parts):
            found = await self._send("DOM.querySelector", {"nodeId": node_id, "selector": part})
            node_id = int(found.get("nodeId", 0))
            if node_id == 0:
                raise PageHandError(
                    ErrorCode.ELEMENT_NOT_FOUND,
                    "CDP selector did not resolve",
                    details={"selector": selector, "part": part},
                )
            if index < len(parts) - 1:
                node_id = await self._shadow_root(node_id)
        return node_id

    async def _shadow_root(self, node_id: int) -> int:
        described = await self._send(
            "DOM.describeNode", {"nodeId": node_id, "depth": 0, "pierce": True}
        )
        roots = described.get("node", {}).get("shadowRoots") or []
        return int(roots[0]["nodeId"]) if roots else node_id

    async def _box(self, selector: str) -> tuple[int, int]:
        node_id = await self._node_id(selector)
        model = await self._send("DOM.getBoxModel", {"nodeId": node_id})
        quad = model["model"]["content"]
        x = int(sum(quad[0::2]) / 4)
        y = int(sum(quad[1::2]) / 4)
        return x, y

    async def click(self, selector: str) -> None:
        x, y = await self._box(selector)
        await self._send(
            "Input.dispatchMouseEvent", {"type": "mouseMoved", "x": x, "y": y, "button": "none"}
        )
        await self._send(
            "Input.dispatchMouseEvent",
            {"type": "mousePressed", "x": x, "y": y, "button": "left", "clickCount": 1},
        )
        await self._send(
            "Input.dispatchMouseEvent",
            {"type": "mouseReleased", "x": x, "y": y, "button": "left", "clickCount": 1},
        )

    async def hover(self, selector: str) -> None:
        x, y = await self._box(selector)
        await self._send(
            "Input.dispatchMouseEvent", {"type": "mouseMoved", "x": x, "y": y, "button": "none"}
        )

    async def fill(self, selector: str, value: str) -> None:
        node_id = await self._node_id(selector)
        await self._send("DOM.focus", {"nodeId": node_id})
        await self._select_all()
        if value:
            await self._send("Input.insertText", {"text": value})

    async def _select_all(self) -> None:
        for event in ("keyDown", "keyUp"):
            await self._send(
                "Input.dispatchKeyEvent",
                {"type": event, "key": "a", "code": "KeyA", "modifiers": 2},
            )

    async def press(self, key: str) -> None:
        code, name = _KEY_CODES.get(key, (0, key))
        for event in ("keyDown", "keyUp"):
            await self._send(
                "Input.dispatchKeyEvent",
                {
                    "type": event,
                    "key": key,
                    "code": name,
                    "windowsVirtualKeyCode": code,
                },
            )

    async def scroll(self, delta_y: int) -> None:
        await self._send(
            "Input.dispatchMouseEvent",
            {"type": "mouseWheel", "x": 0, "y": 0, "deltaX": 0, "deltaY": delta_y},
        )

    async def select(self, selector: str, value: str) -> None:
        await self._call(
            selector,
            "function(v) { this.value = v;"
            " this.dispatchEvent(new Event('input', {bubbles: true}));"
            " this.dispatchEvent(new Event('change', {bubbles: true})); }",
            value,
        )

    async def check(self, selector: str, checked: bool) -> None:
        await self._call(
            selector,
            "function(v) { this.checked = v;"
            " this.dispatchEvent(new Event('input', {bubbles: true}));"
            " this.dispatchEvent(new Event('change', {bubbles: true})); }",
            checked,
        )

    async def upload(self, selector: str, path: str) -> None:
        node_id = await self._node_id(selector)
        await self._send("DOM.setFileInputFiles", {"nodeId": node_id, "files": [path]})

    async def dialog(self, action: str, prompt_text: str | None) -> None:
        params: dict[str, Any] = {"accept": action == "accept"}
        if prompt_text is not None:
            params["promptText"] = prompt_text
        await self._send("Page.handleJavaScriptDialog", params)

    async def _call(self, selector: str, function: str, value: object) -> None:
        node_id = await self._node_id(selector)
        resolved = await self._send("DOM.resolveNode", {"nodeId": node_id})
        await self._send(
            "Runtime.callFunctionOn",
            {
                "objectId": resolved["object"]["objectId"],
                "functionDeclaration": function,
                "arguments": [{"value": value}],
                "returnByValue": True,
            },
        )

    async def shadow_counts(self) -> ShadowCounts:
        if self._session is None:
            return ShadowCounts()
        document = await self._send("DOM.getDocument", {"depth": -1, "pierce": True})
        open_count = 0
        closed_count = 0
        stack = [document["root"]]
        while stack:
            node = stack.pop()
            for root in node.get("shadowRoots") or []:
                if root.get("shadowRootType") == "closed":
                    closed_count += 1
                else:
                    open_count += 1
                stack.append(root)
            stack.extend(node.get("children") or [])
        return ShadowCounts(open=open_count, closed=closed_count)


class CdpPool:
    """One lazy CDP session per frame; shadow census aggregates every frame."""

    def __init__(self, frames: FrameRegistry, enabled: bool = True) -> None:
        self._frames = frames
        self._enabled = enabled
        self._cache: dict[str, CdpFallback] = {}

    async def get(self, frame_id: str) -> CdpFallback:
        cached = self._cache.get(frame_id)
        if cached is not None:
            return cached
        target = self._target(frame_id)
        fallback = await CdpFallback.create(target, self._enabled) if target else CdpFallback(None)
        self._cache[frame_id] = fallback
        return fallback

    def _target(self, frame_id: str) -> Any:
        try:
            return self._frames.get(frame_id)
        except PageHandError:
            return None

    async def shadow_counts(self) -> ShadowCounts:
        total = ShadowCounts()
        degraded = False
        for frame_id in list(self._frames.entries()):
            try:
                counts = await (await self.get(frame_id)).shadow_counts()
            except Exception:
                degraded = True
                continue
            total = ShadowCounts(
                open=total.open + counts.open,
                closed=total.closed + counts.closed,
            )
        return ShadowCounts(open=total.open, closed=total.closed, degraded=degraded)
