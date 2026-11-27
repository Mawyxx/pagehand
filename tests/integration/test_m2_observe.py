"""T-350…T-354, T-209 — action observe modes and bounded extraction."""

from __future__ import annotations

from pagehand.composition import App, build_app
from pagehand.config import Config
from pagehand.domain.model import Attributes, Element, ElementState, TextBlock
from pagehand.ports.browser import PageHandle
from pagehand.ports.extractor import ExtractOptions, RawPage
from tests.fakes.browser import FakeBrowserDriver, FakePage
from tests.fakes.clock import FakeClock, FakeSleeper
from tests.fakes.extractor import FakeExtractor


class SpyExtractor(FakeExtractor):
    def __init__(self) -> None:
        self.calls = 0

    async def extract(self, page: PageHandle, options: ExtractOptions) -> RawPage:
        self.calls += 1
        return await FakeExtractor.extract(self, page, options)


def _input(element_id: str = "el_email", selector: str = "#email") -> Element:
    return Element(
        id=element_id,
        ref=1,
        kind="input",
        role="textbox",
        tag="input",
        name="Email",
        text="",
        state=ElementState(),
        attributes=Attributes(name="email", type="email"),
        selector=selector,
    )


def _select(element_id: str = "el_plan", selector: str = "#plan") -> Element:
    return Element(
        id=element_id,
        ref=2,
        kind="select",
        role="combobox",
        tag="select",
        name="Plan",
        text="",
        state=ElementState(),
        attributes=Attributes(name="plan"),
        selector=selector,
    )


def _button(element_id: str = "el_save", selector: str = "#save") -> Element:
    return Element(
        id=element_id,
        ref=3,
        kind="button",
        role="button",
        tag="button",
        name="Save",
        text="Save",
        state=ElementState(),
        attributes=Attributes(),
        selector=selector,
    )


def _page(**kwargs: object) -> FakePage:
    values: dict[str, object] = {
        "elements": (_input(), _select(), _button()),
        "text_blocks": (
            TextBlock(id="tx_h1", kind="heading", tag="h1", text="Account", level=1),
            TextBlock(id="tx_p", kind="paragraph", tag="p", text="Some page text"),
        ),
    }
    values.update(kwargs)
    return FakePage(**values)  # type: ignore[arg-type]


async def _app(page: FakePage, extractor: SpyExtractor) -> App:
    clock = FakeClock()
    return await build_app(
        Config(real_io=False),
        driver=FakeBrowserDriver(page),
        extractor=extractor,
        clock=clock,
        sleeper=FakeSleeper(clock),
    )


async def _open(app: App) -> str:
    opened = await app.tools.dispatch("page_session", {"action": "open"})
    assert opened.data is not None
    return str(opened.data["session"]["session_id"])


async def test_auto_observe_uses_compact_for_a_field_edit() -> None:
    """T-350: a fill does not pay for a full page."""
    extractor = SpyExtractor()
    app = await _app(_page(), extractor)
    try:
        session_id = await _open(app)
        await app.tools.dispatch("page_read", {"mode": "observe", "session_id": session_id})
        baseline = extractor.calls
        result = await app.tools.dispatch(
            "page_act",
            {
                "session_id": session_id,
                "actions": [{"type": "fill", "element_id": "el_email", "value": "a@b.c"}],
                "observe": "auto",
            },
        )
        assert result.ok is True and result.data is not None
        data = result.data
        assert data["observe"] == "compact"
        assert data["page"]["text"]["blocks"] == []
        assert any(item["id"] == "el_email" for item in data["page"]["elements"])
        assert data["page_revision"]
        assert data["context_chars"] <= data["context_budget"] == 4096
        assert extractor.calls == baseline + 1
    finally:
        await app.close()


async def test_batch_returns_one_final_page_and_per_action_results() -> None:
    """T-351: three actions, three results, one page, one extraction."""
    extractor = SpyExtractor()
    app = await _app(_page(), extractor)
    try:
        session_id = await _open(app)
        await app.tools.dispatch("page_read", {"mode": "observe", "session_id": session_id})
        baseline = extractor.calls
        result = await app.tools.dispatch(
            "page_act",
            {
                "session_id": session_id,
                "actions": [
                    {"type": "fill", "element_id": "el_email", "value": "a@b.c"},
                    {"type": "select", "element_id": "el_plan", "value": "pro"},
                    {"type": "click", "element_id": "el_save"},
                ],
            },
        )
        assert result.ok is True and result.data is not None
        data = result.data
        assert [item["index"] for item in data["results"]] == [0, 1, 2]
        assert data["page"] is not None
        assert data["dispatched"] is True
        assert extractor.calls == baseline + 1, "exactly one final extraction per batch"
        assert data["observe"] == "compact"
    finally:
        await app.close()


async def test_navigation_forces_a_snapshot_projection() -> None:
    page = _page()
    page.click_navigates_to = "https://example.com/after"
    extractor = SpyExtractor()
    app = await _app(page, extractor)
    try:
        session_id = await _open(app)
        await app.tools.dispatch("page_read", {"mode": "observe", "session_id": session_id})
        baseline = extractor.calls
        result = await app.tools.dispatch(
            "page_act",
            {
                "session_id": session_id,
                "actions": [{"type": "click", "element_id": "el_save", "wait_for": "navigation"}],
            },
        )
        assert result.ok is True and result.data is not None
        data = result.data
        assert data["partial"] is True
        assert data["observe"] == "snapshot"
        assert data["navigation"]["to_url"] == "https://example.com/after"
        assert data["page"]["text"]["total_chars"] > 0
        assert data["context_budget"] == 16384
        assert extractor.calls == baseline + 1
    finally:
        await app.close()


async def test_action_timeout_returns_partial_post_state() -> None:
    """T-352: failure never yields a hang or an empty page."""
    page = _page()
    page.click_failures = 1
    extractor = SpyExtractor()
    app = await _app(page, extractor)
    try:
        session_id = await _open(app)
        await app.tools.dispatch("page_read", {"mode": "observe", "session_id": session_id})
        baseline = extractor.calls
        result = await app.tools.dispatch(
            "page_act",
            {
                "session_id": session_id,
                "actions": [{"type": "click", "element_id": "el_save"}],
            },
        )
        assert result.ok is True and result.data is not None
        data = result.data
        assert data["partial"] is True
        assert data["results"][0]["status"] == "error"
        assert data["results"][0]["code"] in {"ACTION_TIMEOUT", "NAVIGATION_IN_PROGRESS"}
        assert data["page"]["ready_state"] == "complete"
        assert data["page_revision"]
        assert extractor.calls == baseline + 1
    finally:
        await app.close()


async def test_observe_none_omits_page_but_keeps_the_envelope() -> None:
    """T-353: explicit opt-out keeps results, navigation and revision."""
    extractor = SpyExtractor()
    app = await _app(_page(), extractor)
    try:
        session_id = await _open(app)
        await app.tools.dispatch("page_read", {"mode": "observe", "session_id": session_id})
        baseline = extractor.calls
        result = await app.tools.dispatch(
            "page_act",
            {
                "session_id": session_id,
                "actions": [{"type": "click", "element_id": "el_save"}],
                "observe": "none",
            },
        )
        assert result.ok is True and result.data is not None
        data = result.data
        assert data["page"] is None
        assert data["results"]
        assert "navigation" in data
        assert data["page_revision"]
        assert data["dispatched"] is True
        assert extractor.calls == baseline + 1
    finally:
        await app.close()


async def test_unknown_observe_mode_is_rejected() -> None:
    app = await _app(_page(), SpyExtractor())
    try:
        session_id = await _open(app)
        result = await app.tools.dispatch(
            "page_act",
            {
                "session_id": session_id,
                "actions": [{"type": "press", "key": "Tab"}],
                "observe": "bogus",
            },
        )
        assert result.ok is False and result.error is not None
        assert result.error["code"] == "TOOL_ACTION_INVALID"
        assert "observe" in result.error["details"]
    finally:
        await app.close()


async def test_page_invoke_observe_modes_and_one_extraction() -> None:
    extractor = SpyExtractor()
    app = await _app(_page(), extractor)
    try:
        session_id = await _open(app)
        await app.tools.dispatch("page_read", {"mode": "observe", "session_id": session_id})
        baseline = extractor.calls
        compact = await app.tools.dispatch(
            "page_invoke",
            {
                "session_id": session_id,
                "element_id": "el_save",
                "observe": "compact",
            },
        )
        assert compact.ok is True and compact.data is not None
        assert compact.data["observe"] == "compact"
        assert compact.data["page"]["snapshot_id"]
        none = await app.tools.dispatch(
            "page_invoke",
            {
                "session_id": session_id,
                "element_id": "el_save",
                "observe": "none",
            },
        )
        assert none.ok is True and none.data is not None
        assert none.data["page"] is None
        assert none.data["page_revision"]
        assert extractor.calls == baseline + 2, "one extraction per invoke"
    finally:
        await app.close()


async def test_watch_idle_does_no_work() -> None:
    """T-209: pulling an idle event stream never extracts or grows the ring."""
    extractor = SpyExtractor()
    app = await _app(_page(), extractor)
    try:
        session_id = await _open(app)
        first = await app.tools.dispatch("page_read", {"mode": "events", "session_id": session_id})
        second = await app.tools.dispatch("page_read", {"mode": "events", "session_id": session_id})
        assert first.ok is True and second.ok is True
        assert extractor.calls == 0, "idle watch must not touch the page"
        assert first.data is not None and second.data is not None
        assert first.data["events"] == []
        assert first.data["latest_seq"] == second.data["latest_seq"]
    finally:
        await app.close()
