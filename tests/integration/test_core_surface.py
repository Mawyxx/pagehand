"""Core 16-tool surface: act/invoke/extract/task/job/tabs/handoff."""

from __future__ import annotations

from pagehand.composition import App, build_app
from pagehand.config import Config
from pagehand.domain.errors import ErrorCode
from pagehand.domain.model import Attributes, Element, ElementState
from tests.fakes.browser import FakeBrowserDriver, FakePage
from tests.fakes.clock import FakeClock, FakeSleeper
from tests.fakes.extractor import FakeExtractor


def _button(selector: str = "#go", href: str | None = None) -> Element:
    return Element(
        id="el_go",
        ref=1,
        kind="button",
        role="button",
        tag="button",
        name="Go",
        text="Go",
        state=ElementState(),
        attributes=Attributes(href=href),
        selector=selector,
    )


async def _open(app: App) -> str:
    result = await app.tools.dispatch("page_session", {"action": "open"})
    assert result.data is not None
    return str(result.data["session"]["session_id"])


async def test_page_act_click_and_fill() -> None:
    page = FakePage(elements=(_button(),))
    clock = FakeClock()
    app = await build_app(
        Config(real_io=False),
        driver=FakeBrowserDriver(page),
        extractor=FakeExtractor(),
        clock=clock,
        sleeper=FakeSleeper(clock),
    )
    try:
        session_id = await _open(app)
        result = await app.tools.dispatch(
            "page_act",
            {
                "session_id": session_id,
                "actions": [
                    {"type": "click", "element_id": "el_go"},
                    {"type": "fill", "element_id": "el_go", "value": "x"},
                ],
            },
        )
        assert result.ok is True
        assert page.actions == ["click:#go", "fill:#go:x"]
    finally:
        await app.close()


async def test_page_act_write_is_not_retried_after_dispatch() -> None:
    page = FakePage(elements=(_button(),))
    page.click_failures = 1
    clock = FakeClock()
    app = await build_app(
        Config(real_io=False),
        driver=FakeBrowserDriver(page),
        extractor=FakeExtractor(),
        clock=clock,
        sleeper=FakeSleeper(clock),
    )
    try:
        session_id = await _open(app)
        result = await app.tools.dispatch(
            "page_act",
            {"session_id": session_id, "actions": [{"type": "click", "element_id": "el_go"}]},
        )
        assert result.ok is True  # batch envelope ok; action failed
        assert result.data is not None
        assert result.data["partial"] is True
        assert page.click_failures == 0
        assert page.actions == []
    finally:
        await app.close()


async def test_page_invoke_link_navigates() -> None:
    page = FakePage(elements=(_button(href="https://example.com/final"),))
    clock = FakeClock()
    app = await build_app(
        Config(real_io=False),
        driver=FakeBrowserDriver(page),
        extractor=FakeExtractor(),
        clock=clock,
        sleeper=FakeSleeper(clock),
    )
    try:
        session_id = await _open(app)
        result = await app.tools.dispatch(
            "page_invoke", {"session_id": session_id, "element_id": "el_go"}
        )
        assert result.ok is True
        assert page.url == "https://example.com/final"
    finally:
        await app.close()


async def test_page_extract_table() -> None:
    page = FakePage(
        elements=(_button(),),
        table_rows=[{"title": "A", "price": "1"}],
    )
    clock = FakeClock()
    app = await build_app(
        Config(real_io=False),
        driver=FakeBrowserDriver(page),
        extractor=FakeExtractor(),
        clock=clock,
        sleeper=FakeSleeper(clock),
    )
    try:
        session_id = await _open(app)
        result = await app.tools.dispatch(
            "page_extract",
            {
                "session_id": session_id,
                "schema": {
                    "kind": "table",
                    "root": "table",
                    "row": "tr",
                    "fields": [{"name": "title", "selector": "td"}],
                },
            },
        )
        assert result.ok is True
        assert result.data is not None
        assert result.data["count"] == 1
        assert result.data["rows"][0]["values"]["title"] == "A"
    finally:
        await app.close()


async def test_task_foreach_collect_job_reconcile_tabs_handoff() -> None:
    page = FakePage(elements=(_button(),), table_rows=[{"title": "A"}])
    clock = FakeClock()
    app = await build_app(
        Config(real_io=False),
        driver=FakeBrowserDriver(page),
        extractor=FakeExtractor(),
        clock=clock,
        sleeper=FakeSleeper(clock),
    )
    try:
        session_id = await _open(app)
        task = await app.tools.dispatch(
            "page_task", {"action": "start", "goal": "loop", "session_id": session_id}
        )
        assert task.data is not None
        task_id = task.data["task"]["task_id"]
        assert (
            await app.tools.dispatch(
                "page_task",
                {"action": "note", "task_id": task_id, "text": "n", "session_id": session_id},
            )
        ).ok
        foreach = await app.tools.dispatch(
            "page_foreach",
            {
                "session_id": session_id,
                "task_id": task_id,
                "items": [{"element_id": "el_go"}],
                "step": {"action": {"type": "click"}},
            },
        )
        assert foreach.ok is True
        assert foreach.data is not None
        assert foreach.data["done"] == 1
        collect = await app.tools.dispatch(
            "page_collect",
            {
                "session_id": session_id,
                "schema": {
                    "kind": "table",
                    "root": "table",
                    "row": "tr",
                    "fields": [{"name": "title", "selector": "td"}],
                },
            },
        )
        assert collect.ok is True
        job = await app.tools.dispatch(
            "page_job", {"action": "start", "kind": "noop", "session_id": session_id}
        )
        assert job.data is not None
        job_id = job.data["job"]["job_id"]
        assert (
            await app.tools.dispatch(
                "page_job", {"action": "status", "job_id": job_id, "session_id": session_id}
            )
        ).ok
        assert (
            await app.tools.dispatch(
                "page_reconcile", {"session_id": session_id, "dispatch_id": "d_absent"}
            )
        ).data["outcome"] == "unknown"
        tabs = await app.tools.dispatch("page_tabs", {"action": "list", "session_id": session_id})
        assert tabs.data is not None and tabs.data["tabs"][0]["active"] is True
        handoff = await app.tools.dispatch(
            "page_handoff", {"action": "request", "session_id": session_id}
        )
        assert handoff.ok is False
        assert handoff.error is not None
        assert handoff.error["code"] == ErrorCode.HANDOFF_DISABLED
    finally:
        await app.close()
