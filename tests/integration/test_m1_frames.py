"""T-033 / T-034 / T-035 — frames and shadow DOM through the real extractor."""

from __future__ import annotations

from pagehand.adapters.extractor.js import PlaywrightExtractor
from pagehand.composition import App, build_app
from pagehand.config import Config
from pagehand.ports.browser import FrameRaw
from tests.fakes.browser import FakeBrowserDriver, FakePage
from tests.fakes.clock import FakeClock, FakeSleeper


def _element(element_id: str, path: str) -> dict[str, object]:
    return {
        "tag": "button",
        "id": element_id,
        "name": element_id,
        "text": element_id.title(),
        "path": path,
        "visible": True,
        "in_viewport": True,
        "form_key": None,
    }


def _frames() -> tuple[FrameRaw, ...]:
    return (
        FrameRaw(
            frame_id="f0",
            url="https://example.com/",
            raw={
                "url": "https://example.com/",
                "title": "Example",
                "ready_state": "complete",
                "body": True,
                "elements": [_element("main", "#main")],
                "text_blocks": [{"tag": "h1", "text": "Title", "order": 0}],
                "forms": [],
                "shadow_open": 1,
                "shadow_closed": 0,
            },
        ),
        FrameRaw(
            frame_id="f0.1",
            url="https://example.com/frame",
            parent_id="f0",
            raw={
                "url": "https://example.com/frame",
                "title": "Frame",
                "ready_state": "complete",
                "body": True,
                "elements": [_element("child", "#child")],
                "text_blocks": [{"tag": "p", "text": "Inside", "order": 0}],
                "forms": [],
                "shadow_open": 0,
                "shadow_closed": 0,
            },
        ),
        FrameRaw(
            frame_id="f0.2",
            url="https://other.example/",
            parent_id="f0",
            status="unavailable",
            reason="cross-origin blocked",
        ),
    )


async def _app(page: FakePage) -> App:
    clock = FakeClock()
    return await build_app(
        Config(real_io=False),
        driver=FakeBrowserDriver(page),
        extractor=PlaywrightExtractor(),
        clock=clock,
        sleeper=FakeSleeper(clock),
    )


async def _session(app: App) -> str:
    opened = await app.tools.dispatch("page_session", {"action": "open"})
    assert opened.data is not None
    return str(opened.data["session"]["session_id"])


async def test_snapshot_merges_frames_and_reports_gaps() -> None:
    page = FakePage(frames_raw=_frames(), shadow_closed=1)
    app = await _app(page)
    try:
        session_id = await _session(app)
        read = await app.tools.dispatch("page_read", {"mode": "observe", "session_id": session_id})
        assert read.ok is True, read.error
        assert read.data is not None
        model = read.data["page"]
        by_id = {item["id"]: item for item in model["elements"]}
        assert len(by_id) == 2
        assert [item["ref"] for item in model["elements"]] == [1, 2]
        child = next(item for item in model["elements"] if item["frame_id"] == "f0.1")
        assert child["attributes"]["id"] == "child"
        assert model["counts"] == {
            "elements": 2,
            "text_blocks": 2,
            "frames": 3,
            "shadow_open": 1,
            "shadow_closed": 1,
        }
        warnings = " ".join(model["warnings"])
        assert "FRAME_UNAVAILABLE f0.2" in warnings
        assert "SHADOW_CLOSED 1" in warnings
        statuses = {frame["id"]: frame["status"] for frame in model["frames"]}
        assert statuses == {"f0": "ok", "f0.1": "ok", "f0.2": "unavailable"}
        assert set(page.marked_frames) == {"f0", "f0.1"}
    finally:
        await app.close()


async def test_actions_route_to_the_owning_frame() -> None:
    page = FakePage(frames_raw=_frames())
    app = await _app(page)
    try:
        session_id = await _session(app)
        read = await app.tools.dispatch("page_read", {"mode": "observe", "session_id": session_id})
        assert read.data is not None
        child = next(item for item in read.data["page"]["elements"] if item["frame_id"] == "f0.1")
        result = await app.tools.dispatch(
            "page_act",
            {
                "session_id": session_id,
                "actions": [{"type": "click", "element_id": child["id"]}],
            },
        )
        assert result.ok is True, result.error
        assert "click:#child@f0.1" in page.actions
    finally:
        await app.close()


async def test_extraction_targets_a_named_frame() -> None:
    page = FakePage(frames_raw=_frames(), table_rows=[{"name": "A"}])
    app = await _app(page)
    try:
        session_id = await _session(app)
        result = await app.tools.dispatch(
            "page_extract",
            {
                "session_id": session_id,
                "schema": {
                    "kind": "table",
                    "root": "#rows",
                    "row": "tr",
                    "frame_id": "f0.1",
                    "fields": [{"name": "name", "selector": "td"}],
                },
            },
        )
        assert result.ok is True, result.error
        assert "extract:#rows@f0.1:tr" in page.actions
        assert result.data is not None
        assert [row["values"] for row in result.data["rows"]] == [{"name": "A"}]
    finally:
        await app.close()


async def test_global_ref_routes_to_child_frame() -> None:
    page = FakePage(frames_raw=_frames())
    app = await _app(page)
    try:
        session_id = await _session(app)
        read = await app.tools.dispatch("page_read", {"mode": "observe", "session_id": session_id})
        assert read.data is not None
        child = next(item for item in read.data["page"]["elements"] if item["frame_id"] == "f0.1")
        result = await app.tools.dispatch(
            "page_act",
            {
                "session_id": session_id,
                "actions": [
                    {
                        "type": "click",
                        "ref": child["ref"],
                        "snapshot_id": read.data["page"]["snapshot_id"],
                    }
                ],
            },
        )
        assert result.ok is True, result.error
        assert "click:#child@f0.1" in page.actions
    finally:
        await app.close()


async def test_text_pagination_includes_every_frame() -> None:
    page = FakePage(frames_raw=_frames())
    app = await _app(page)
    try:
        session_id = await _session(app)
        result = await app.tools.dispatch(
            "page_read", {"mode": "text", "session_id": session_id, "max_chars": 1000}
        )
        assert result.ok is True, result.error
        assert result.data is not None
        text = str(result.data["text"])
        assert "Title" in text
        assert "Inside" in text
        assert result.data["truncated"] is False
    finally:
        await app.close()
