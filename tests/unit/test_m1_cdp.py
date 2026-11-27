"""T-122 — CDP fallback executes native actions and censuses shadow roots."""

from __future__ import annotations

from typing import Any

import pytest

from pagehand.adapters.playwright.cdp import CdpFallback
from pagehand.domain.errors import ErrorCode, PageHandError


class FakeCdpSession:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.tree: dict[str, Any] = {"root": {"nodeId": 1, "children": []}}

    async def send(self, method: str, params: dict[str, Any]) -> Any:
        self.calls.append((method, params))
        if method == "DOM.getDocument":
            return self.tree
        if method == "DOM.querySelector":
            return {"nodeId": 0 if params["selector"] == "#missing" else 7}
        if method == "DOM.describeNode":
            return {"node": {"shadowRoots": []}}
        if method == "DOM.getBoxModel":
            return {"model": {"content": [10, 20, 30, 20, 30, 40, 10, 40]}}
        if method == "DOM.resolveNode":
            return {"object": {"objectId": "obj-1"}}
        return {}

    def methods(self) -> list[str]:
        return [method for method, _ in self.calls]


@pytest.fixture
def session() -> FakeCdpSession:
    return FakeCdpSession()


async def test_click_dispatches_mouse_events_at_box_center(session: FakeCdpSession) -> None:
    await CdpFallback(session).click("#go")
    assert session.methods()[:3] == ["DOM.getDocument", "DOM.querySelector", "DOM.getBoxModel"]
    mouse = [params for method, params in session.calls if method == "Input.dispatchMouseEvent"]
    assert [item["type"] for item in mouse] == ["mouseMoved", "mousePressed", "mouseReleased"]
    assert mouse[0]["x"] == 20 and mouse[0]["y"] == 30


async def test_fill_focuses_and_inserts_text(session: FakeCdpSession) -> None:
    await CdpFallback(session).fill("#email", "hello")
    methods = session.methods()
    assert "DOM.focus" in methods
    assert "Input.insertText" in methods
    assert session.calls[-1][1] == {"text": "hello"}


async def test_check_uses_node_scoped_function(session: FakeCdpSession) -> None:
    await CdpFallback(session).check("#agree", True)
    call = next(params for method, params in session.calls if method == "Runtime.callFunctionOn")
    assert call["arguments"] == [{"value": True}]
    assert "this.checked" in call["functionDeclaration"]


async def test_select_sets_value_and_fires_events(session: FakeCdpSession) -> None:
    await CdpFallback(session).select("#course", "math")
    call = next(params for method, params in session.calls if method == "Runtime.callFunctionOn")
    assert call["arguments"] == [{"value": "math"}]
    assert "this.value" in call["functionDeclaration"]


async def test_upload_sets_file_input(session: FakeCdpSession) -> None:
    await CdpFallback(session).upload("#file", "C:/tmp/a.pdf")
    params = next(params for method, params in session.calls if method == "DOM.setFileInputFiles")
    assert params["files"] == ["C:/tmp/a.pdf"]


async def test_shadow_counts_reports_closed_and_open(session: FakeCdpSession) -> None:
    session.tree = {
        "root": {
            "nodeId": 1,
            "shadowRoots": [
                {"nodeId": 2, "shadowRootType": "closed", "children": []},
                {"nodeId": 3, "shadowRootType": "open", "children": []},
            ],
            "children": [{"nodeId": 4, "children": []}],
        }
    }
    counts = await CdpFallback(session).shadow_counts()
    assert counts.closed == 1
    assert counts.open == 1


async def test_missing_selector_is_a_named_error(session: FakeCdpSession) -> None:
    with pytest.raises(PageHandError) as exc:
        await CdpFallback(session).click("#missing")
    assert exc.value.code is ErrorCode.ELEMENT_NOT_FOUND


async def test_unavailable_session_is_explicit() -> None:
    fallback = CdpFallback(None)
    assert fallback.available is False
    assert (await fallback.shadow_counts()).closed == 0
    with pytest.raises(PageHandError) as exc:
        await fallback.click("#go")
    assert exc.value.code is ErrorCode.BROWSER_DEGRADED


async def test_creation_falls_back_when_engine_has_no_cdp() -> None:
    class NoCdpContext:
        async def new_cdp_session(self, page: object) -> object:
            raise RuntimeError("CDP not supported")

    class Page:
        context = NoCdpContext()

    fallback = await CdpFallback.create(Page(), True)
    assert fallback.available is False
    disabled = await CdpFallback.create(Page(), False)
    assert disabled.available is False
