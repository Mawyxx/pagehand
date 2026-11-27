"""T-122 / T-033 / T-034 — native-first actions, per-frame CDP fallback, frame paths."""

from __future__ import annotations

from typing import Any

import pytest

from pagehand.adapters.playwright.actions import NativeActions
from pagehand.adapters.playwright.cdp import CdpFallback, CdpPool
from pagehand.adapters.playwright.driver import PlaywrightPage
from pagehand.adapters.playwright.frames import FrameRegistry
from pagehand.domain.errors import ErrorCode, PageHandError
from tests.fakes.clock import FakeClock


class FakeIds:
    def __init__(self) -> None:
        self._count = 0

    def navigation(self) -> str:
        self._count += 1
        return f"nav_{self._count}"


class StaticPool:
    """Test double for CdpPool: one fallback for every frame."""

    def __init__(self, fallback: CdpFallback) -> None:
        self._fallback = fallback

    async def get(self, frame_id: str) -> CdpFallback:
        return self._fallback


class FakeLocator:
    def __init__(self, frame: FakeFrame, selector: str) -> None:
        self._frame = frame
        self._selector = selector

    @property
    def first(self) -> FakeLocator:
        return self

    async def click(self) -> None:
        if self._frame.fail_click:
            raise RuntimeError("native click failed")
        self._frame.clicks.append(self._selector)

    async def fill(self, value: str) -> None:
        if self._frame.fail_fill:
            raise RuntimeError("native fill failed")
        self._frame.fills.append((self._selector, value))

    async def select_option(self, value: str) -> None:
        self._frame.selects.append((self._selector, value))

    async def check(self) -> None:
        self._frame.checks.append(self._selector)

    async def uncheck(self) -> None:
        self._frame.checks.append(f"un:{self._selector}")

    async def hover(self) -> None:
        self._frame.hovers.append(self._selector)

    async def set_input_files(self, path: str) -> None:
        self._frame.uploads.append((self._selector, path))


class FakeFrame:
    def __init__(self, url: str = "https://example.com", name: str = "main") -> None:
        self.url = url
        self.name = name
        self.parent_frame: FakeFrame | None = None
        self.child_frames: list[FakeFrame] = []
        self.page: Any = None
        self.clicks: list[str] = []
        self.fills: list[tuple[str, str]] = []
        self.selects: list[tuple[str, str]] = []
        self.checks: list[str] = []
        self.hovers: list[str] = []
        self.uploads: list[tuple[str, str]] = []
        self.fail_click = False
        self.fail_fill = False
        self.raw: dict[str, Any] = {"url": url, "title": "T", "elements": [], "text_blocks": []}

    def locator(self, selector: str) -> FakeLocator:
        return FakeLocator(self, selector)

    async def evaluate(self, script: str, arg: object | None = None) -> object:
        return self.raw

    async def wait_for_selector(self, selector: str, state: str, timeout: int) -> None:
        return None

    async def wait_for_load_state(self, state: str, timeout: int) -> None:
        return None

    def get_by_text(self, text: str, exact: bool = False) -> FakeLocator:
        return FakeLocator(self, text)


class FakeKeyboard:
    def __init__(self) -> None:
        self.keys: list[str] = []

    async def press(self, key: str) -> None:
        self.keys.append(key)


class FakeMouse:
    def __init__(self) -> None:
        self.wheels: list[int] = []

    async def wheel(self, x: int, y: int) -> None:
        self.wheels.append(y)


class FakeContext:
    def __init__(self) -> None:
        self.session: FakeCdpSession | None = None

    async def new_cdp_session(self, page: object) -> FakeCdpSession:
        self.session = FakeCdpSession()
        return self.session


class FakeCdpSession:
    def __init__(self) -> None:
        self.calls: list[str] = []

    async def send(self, method: str, params: dict[str, Any]) -> Any:
        self.calls.append(method)
        if method == "DOM.getDocument":
            return {"root": {"nodeId": 1, "children": []}}
        if method == "DOM.querySelector":
            return {"nodeId": 7}
        if method == "DOM.describeNode":
            return {"node": {"shadowRoots": []}}
        if method == "DOM.getBoxModel":
            return {"model": {"content": [0, 0, 10, 0, 10, 10, 0, 10]}}
        if method == "DOM.resolveNode":
            return {"object": {"objectId": "o"}}
        return {}


class FakePlaywrightPage(FakeFrame):
    def __init__(self) -> None:
        super().__init__(name="")
        self.main_frame = self
        self.frames = [self]
        self.keyboard = FakeKeyboard()
        self.mouse = FakeMouse()
        self.context = FakeContext()
        self.loads = 0

    async def title(self) -> str:
        return "Fake"

    async def goto(self, url: str, wait_until: str, timeout: int) -> None:
        self.url = url

    async def reload(self, wait_until: str, timeout: int) -> None:
        return None

    async def go_back(self, wait_until: str, timeout: int) -> None:
        return None

    async def go_forward(self, wait_until: str, timeout: int) -> None:
        return None

    async def wait_for_load_state(self, state: str, timeout: int) -> None:
        self.loads += 1

    async def wait_for_url(self, pattern: str, timeout: int) -> None:
        return None

    async def wait_for_function(self, script: str, timeout: int) -> None:
        return None

    async def screenshot(self, full_page: bool = False) -> bytes:
        return b"PNG"

    async def close(self) -> None:
        return None

    def on(self, event: str, handler: object) -> None:
        return None


def _actions(page: FakePlaywrightPage, cdp: CdpFallback) -> NativeActions:
    return NativeActions(page, FrameRegistry(page), StaticPool(cdp), FakeClock(), FakeIds())


async def test_native_actions_work_when_evaluate_is_blocked() -> None:
    page = FakePlaywrightPage()
    page.evaluate = _blocked  # type: ignore[method-assign]
    actions = _actions(page, CdpFallback(None))
    await actions.fill("#email", "a@b.c")
    await actions.click("#go")
    assert page.fills == [("#email", "a@b.c")]
    assert page.clicks == ["#go"]


async def _blocked(script: str, arg: object | None = None) -> object:
    raise RuntimeError("EVAL_BLOCKED")


async def test_cdp_fallback_runs_when_native_click_fails() -> None:
    page = FakePlaywrightPage()
    page.fail_click = True
    cdp = CdpFallback(FakeCdpSession())
    await _actions(page, cdp).click("#go")
    assert page.clicks == []


async def test_cdp_fallback_runs_when_native_fill_fails() -> None:
    page = FakePlaywrightPage()
    page.fail_fill = True
    cdp = CdpFallback(FakeCdpSession())
    await _actions(page, cdp).fill("#email", "x")
    assert page.fills == []


async def test_native_failure_without_cdp_is_mapped() -> None:
    page = FakePlaywrightPage()
    page.fail_click = True
    with pytest.raises(PageHandError):
        await _actions(page, CdpFallback(None)).click("#go")


async def test_actions_route_to_child_frame() -> None:
    page = FakePlaywrightPage()
    child = FakeFrame(url="https://example.com/child", name="child")
    child.parent_frame = page
    page.child_frames = [child]
    page.frames = [page, child]
    await _actions(page, CdpFallback(None)).fill("#email", "x", frame_id="f0.1")
    assert child.fills == [("#email", "x")]
    assert page.fills == []


async def test_missing_frame_is_named() -> None:
    page = FakePlaywrightPage()
    with pytest.raises(PageHandError) as exc:
        await _actions(page, CdpFallback(None)).click("#go", frame_id="f0.9")
    assert exc.value.code is ErrorCode.FRAME_UNAVAILABLE


async def test_driver_lists_frames_with_stable_paths() -> None:
    page = FakePlaywrightPage()
    child = FakeFrame(url="https://example.com/child", name="child")
    child.parent_frame = page
    page.child_frames = [child]
    page.frames = [page, child]
    wrapper = PlaywrightPage(page, FakeClock(), FakeIds(), cdp_enabled=False)
    frames = await wrapper.evaluate_frames("() => ({})")
    assert [item.frame_id for item in frames] == ["f0", "f0.1"]
    assert frames[1].parent_id == "f0"
    assert frames[1].url == "https://example.com/child"


async def test_cdp_pool_creates_one_session_per_frame() -> None:
    page = FakePlaywrightPage()
    child = FakeFrame(url="https://example.com/child", name="child")
    child.parent_frame = page
    child.page = page
    page.child_frames = [child]
    page.frames = [page, child]
    pool = CdpPool(FrameRegistry(page), True)
    main = await pool.get("f0")
    nested = await pool.get("f0.1")
    assert main.available is True
    assert nested.available is True
    assert main is not nested
    assert await pool.get("f0") is main


async def test_cdp_pool_is_unavailable_for_unknown_frame() -> None:
    page = FakePlaywrightPage()
    pool = CdpPool(FrameRegistry(page), True)
    assert (await pool.get("f0.9")).available is False
