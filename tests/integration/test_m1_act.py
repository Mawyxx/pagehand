"""T-109…T-112, T-348, T-351…T-354 — act DSL, navigation wait, one-call result."""

from __future__ import annotations

from pathlib import Path

from pagehand.composition import App, build_app
from pagehand.config import Config
from pagehand.domain.model import Attributes, Element, ElementState
from pagehand.ports.browser import PageHandle
from pagehand.ports.extractor import ExtractOptions, RawPage
from tests.fakes.browser import FakeBrowserDriver, FakePage
from tests.fakes.clock import FakeClock, FakeSleeper
from tests.fakes.extractor import FakeExtractor


class CountingExtractor(FakeExtractor):
    def __init__(self) -> None:
        self.calls = 0

    async def extract(self, page: PageHandle, options: ExtractOptions) -> RawPage:
        self.calls += 1
        return await FakeExtractor.extract(self, page, options)


def _element(element_id: str = "el_x", selector: str = "#x") -> Element:
    return Element(
        id=element_id,
        ref=1,
        kind="input",
        role="textbox",
        tag="input",
        name="X",
        text="",
        state=ElementState(),
        attributes=Attributes(name="x"),
        selector=selector,
    )


async def _app(
    page: FakePage, extractor: FakeExtractor | None = None, root: Path | None = None
) -> App:
    clock = FakeClock()
    return await build_app(
        Config(
            real_io=False,
            upload_root=root or Path("runtime/uploads"),
        ),
        driver=FakeBrowserDriver(page),
        extractor=extractor or FakeExtractor(),
        clock=clock,
        sleeper=FakeSleeper(clock),
    )


async def _open(app: App) -> str:
    result = await app.tools.dispatch("page_session", {"action": "open"})
    assert result.data is not None
    return str(result.data["session"]["session_id"])


async def test_full_act_dsl_records_native_calls(tmp_path: Path) -> None:
    page = FakePage(elements=(_element(),))
    upload_root = tmp_path / "uploads"
    upload_root.mkdir()
    (upload_root / "a.pdf").write_text("pdf", encoding="utf-8")
    app = await _app(page, root=upload_root)
    try:
        session_id = await _open(app)
        result = await app.tools.dispatch(
            "page_act",
            {
                "session_id": session_id,
                "actions": [
                    {"type": "select", "element_id": "el_x", "value": "v"},
                    {"type": "check", "element_id": "el_x"},
                    {"type": "uncheck", "element_id": "el_x"},
                    {"type": "hover", "element_id": "el_x"},
                    {"type": "upload", "element_id": "el_x", "file_ref": "a.pdf"},
                    {"type": "press", "key": "Tab"},
                    {"type": "scroll", "delta_y": 120},
                    {"type": "dialog", "value": "accept"},
                ],
            },
        )
        assert result.ok is True
        assert page.actions == [
            "select:#x:v",
            "check:#x",
            "uncheck:#x",
            "hover:#x",
            f"upload:#x:{upload_root / 'a.pdf'}",
            "press:Tab",
            "scroll:120",
            "dialog:accept:",
        ]
    finally:
        await app.close()


async def test_click_and_wait_navigation_is_observed_and_partial() -> None:
    page = FakePage(elements=(_element(),))
    page.click_navigates_to = "https://example.com/next"
    app = await _app(page)
    try:
        session_id = await _open(app)
        result = await app.tools.dispatch(
            "page_act",
            {
                "session_id": session_id,
                "actions": [
                    {"type": "click", "element_id": "el_x", "wait_for": "navigation"},
                    {"type": "fill", "element_id": "el_x", "value": "late"},
                ],
                "stop_on_navigation": True,
            },
        )
        assert result.ok is True
        assert result.data is not None
        assert result.data["partial"] is True
        assert result.data["results"][0]["navigation_observed"] is True
        assert len(result.data["results"]) == 1
        assert "fill:#x:late" not in page.actions
    finally:
        await app.close()


async def test_navigate_back_forward_reload_via_act() -> None:
    page = FakePage(elements=(_element(),))
    app = await _app(page)
    try:
        session_id = await _open(app)
        for action in ("navigate", "back", "forward", "reload"):
            payload = {"type": action}
            if action == "navigate":
                payload["url"] = "https://example.com/a"
            result = await app.tools.dispatch(
                "page_act", {"session_id": session_id, "actions": [payload]}
            )
            assert result.ok is True, action
    finally:
        await app.close()


async def test_click_by_id_and_by_ref_are_equivalent() -> None:
    page = FakePage(elements=(_element(),))
    app = await _app(page)
    try:
        session_id = await _open(app)
        by_id = await app.tools.dispatch(
            "page_act",
            {
                "session_id": session_id,
                "actions": [{"type": "click", "element_id": "el_x"}],
            },
        )
        read = await app.tools.dispatch("page_read", {"mode": "observe", "session_id": session_id})
        assert read.data is not None
        by_ref = await app.tools.dispatch(
            "page_act",
            {
                "session_id": session_id,
                "actions": [
                    {
                        "type": "click",
                        "ref": 1,
                        "snapshot_id": read.data["page"]["snapshot_id"],
                    }
                ],
            },
        )
        assert by_id.ok is True
        assert by_ref.ok is True
        assert page.actions.count("click:#x") == 2
    finally:
        await app.close()


async def test_click_without_navigation_is_explicit() -> None:
    page = FakePage(elements=(_element(),))
    app = await _app(page)
    try:
        session_id = await _open(app)
        result = await app.tools.dispatch(
            "page_act",
            {
                "session_id": session_id,
                "actions": [{"type": "click", "element_id": "el_x"}],
            },
        )
        assert result.ok is True
        assert result.data is not None
        assert result.data["navigation"] is None
        assert "navigation_observed" not in result.data["results"][0]
    finally:
        await app.close()


async def test_stale_ref_is_rejected_explicitly() -> None:
    page = FakePage(elements=(_element(),))
    app = await _app(page)
    try:
        session_id = await _open(app)
        first = await app.tools.dispatch("page_read", {"mode": "observe", "session_id": session_id})
        second = await app.tools.dispatch(
            "page_read", {"mode": "observe", "session_id": session_id}
        )
        assert first.data is not None and second.data is not None
        assert first.data["page"]["snapshot_id"] != second.data["page"]["snapshot_id"]
        result = await app.tools.dispatch(
            "page_act",
            {
                "session_id": session_id,
                "actions": [
                    {
                        "type": "click",
                        "ref": 1,
                        "snapshot_id": first.data["page"]["snapshot_id"],
                    }
                ],
            },
        )
        assert result.ok is True
        assert result.data is not None
        assert result.data["partial"] is True
        assert result.data["results"][0]["status"] == "error"
        assert result.data["results"][0]["code"] == "SNAPSHOT_STALE"
        assert page.actions == []
    finally:
        await app.close()


async def test_batch_returns_final_page_and_per_action_results() -> None:
    page = FakePage(elements=(_element(),))
    app = await _app(page)
    try:
        session_id = await _open(app)
        result = await app.tools.dispatch(
            "page_act",
            {
                "session_id": session_id,
                "actions": [
                    {"type": "fill", "element_id": "el_x", "value": "a"},
                    {"type": "hover", "element_id": "el_x"},
                ],
            },
        )
        assert result.ok is True
        assert result.data is not None
        assert [item["index"] for item in result.data["results"]] == [0, 1]
        assert result.data["page"]["snapshot_id"]
        assert set(result.data["diff"]) == {
            "added",
            "removed",
            "changed",
            "text_added",
            "text_removed",
        }
        assert result.data["errors"] == []
    finally:
        await app.close()


async def test_post_action_extraction_is_single_pass() -> None:
    page = FakePage(elements=(_element(),))
    extractor = CountingExtractor()
    app = await _app(page, extractor)
    try:
        session_id = await _open(app)
        await app.tools.dispatch("page_read", {"mode": "observe", "session_id": session_id})
        baseline = extractor.calls
        result = await app.tools.dispatch(
            "page_act",
            {
                "session_id": session_id,
                "actions": [{"type": "fill", "element_id": "el_x", "value": "a"}],
            },
        )
        assert result.ok is True
        assert extractor.calls == baseline + 1
    finally:
        await app.close()
