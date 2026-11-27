"""M2-FIX2 task/collect branch coverage (critical scope 100%)."""

from __future__ import annotations

import asyncio
from typing import cast

import pytest

from pagehand.application.cancel import CancelToken
from pagehand.application.collect import CollectService
from pagehand.application.task import _has_work, _sweep_payload
from pagehand.application.task_store import TaskPlan
from pagehand.application.task_sweep import SweepPlan, TaskRunner
from pagehand.composition import App, build_app
from pagehand.config import Config
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.model import Attributes, Element, ElementState
from pagehand.domain.task import TaskStatus
from tests.fakes.browser import FakeBrowserDriver, FakePage
from tests.fakes.clock import FakeClock, FakeSleeper
from tests.fakes.extractor import FakeExtractor


def _element(index: int) -> Element:
    return Element(
        id=f"el_{index}",
        ref=index + 1,
        kind="button",
        role="button",
        tag="button",
        name=f"Item {index}",
        text=f"Item {index}",
        state=ElementState(),
        attributes=Attributes(),
        selector=f"#el_{index}",
    )


def _schema() -> dict[str, object]:
    return {
        "kind": "table",
        "root": "table",
        "row": "tr",
        "fields": [{"name": "title", "selector": "td"}],
    }


async def _app(page: FakePage | None = None) -> App:
    clock = FakeClock()
    return await build_app(
        Config(real_io=False),
        driver=FakeBrowserDriver(page or FakePage(url="https://example.com/")),
        extractor=FakeExtractor(),
        clock=clock,
        sleeper=FakeSleeper(clock),
    )


async def _open(app: App) -> str:
    opened = await app.tools.dispatch("page_session", {"action": "open"})
    assert opened.data is not None
    return str(opened.data["session"]["session_id"])


async def test_task_error_and_plan_edges() -> None:
    app = await _app()
    try:
        session_id = await _open(app)
        with pytest.raises(PageHandError) as unknown:
            await app.tasks.handle("bogus", {"session_id": session_id})
        assert unknown.value.code is ErrorCode.TOOL_ACTION_INVALID
        with pytest.raises(PageHandError):
            await app.tasks.handle("start", {"session_id": session_id, "goal": "g", "items": "x"})
        with pytest.raises(PageHandError):
            await app.tasks.handle("status", {"session_id": session_id})

        task = app.tasks._store.start("g", session_id, items=5)
        plan = TaskPlan(items=({"element_id": "el_0"},), step=None, template=None)
        app.tasks._store.set_plan(task.task_id, plan)
        assert app.tasks._plan(task, [], None, None) is plan
        marked = task.with_ledger(task.ledger.mark_done(2), 0)
        with pytest.raises(PageHandError) as shrunk:
            app.tasks._with_items(marked, 2)
        assert shrunk.value.code is ErrorCode.TASK_INVALID

        finished = task.with_ledger(task.ledger, 0, status=TaskStatus.DONE)
        assert _has_work(finished, plan) is False
        failed = task.with_ledger(task.ledger.mark_failed(0), 0)
        assert _has_work(failed, plan) is True
        assert (
            _sweep_payload(finished, stop_reason="complete", truncated=False)["status"]
            == TaskStatus.DONE.value
        )

        payload = {
            "session_id": session_id,
            "task_id": task.task_id,
            "items": [{"element_id": "el_0"}],
            "step": {"action": {"type": "click"}},
        }
        with pytest.raises(PageHandError) as no_live:
            await app.tasks.handle("resume", payload)
        assert no_live.value.code is ErrorCode.TASK_INVALID
    finally:
        await app.close()


async def test_collect_cancel_error_and_target_edges() -> None:
    page = FakePage(
        url="https://example.com/table",
        rows_data=[{"title": "A"}],
        elements=(_element(0),),
    )
    app = await _app(page)
    try:
        session = app.sessions.get(await _open(app))
        token = asyncio.Event()
        token.set()
        cancelled = await app.collects.collect(
            session, _schema(), cancel_token=cast(CancelToken, token)
        )
        assert cancelled["stop_reason"] == "cancelled"
        assert cancelled["pages"] == 0

        async def click_error(*args: object, **kwargs: object) -> None:
            raise PageHandError(ErrorCode.NAVIGATION_TIMEOUT, "slow")

        app.actions.click_selector = click_error  # type: ignore[method-assign]
        stopped = await app.collects.collect(session, _schema(), next_spec="a.next", max_pages=2)
        assert stopped["stop_reason"] == "error"
        assert stopped["error"] == ErrorCode.NAVIGATION_TIMEOUT.value
        unsupported = await app.collects.collect(session, _schema(), next_spec={})
        assert unsupported["stop_reason"] == "error"
        assert unsupported["error"] == ErrorCode.TOOL_ACTION_INVALID.value

        from pagehand.application.collect import (
            _columns,
            _dedupe_keys,
            _next_target,
            _row_key,
            _rows,
        )

        assert _rows({"rows": "x"}) == []
        assert _next_target("a.next") == ("a.next", None, "navigation")
        with pytest.raises(PageHandError):
            _next_target(5)
        with pytest.raises(PageHandError):
            _dedupe_keys([""])
        assert _row_key({"values": 1}, ("x",)) is None
        with pytest.raises(PageHandError):
            _row_key({"values": {}}, ("x",))
        assert _columns([]) == []
        assert _columns([{"values": {"title": "A"}}]) == ["title"]

        await app.tools.dispatch("page_read", {"mode": "observe", "session_id": session.session_id})
        element_job = await app.collects.collect(
            session,
            _schema(),
            next_spec={"element_id": "el_0"},
            max_pages=2,
        )
        assert element_job["stop_reason"] == "max_pages"
    finally:
        await app.close()


async def test_task_runner_cancellation_leaves_no_claim() -> None:
    page = FakePage(url="https://example.com/", elements=(_element(0),))
    app = await _app(page)
    try:
        session_id = await _open(app)
        session = app.sessions.get(session_id)
        task = app.tasks._store.start("g", session_id, items=1)

        async def cancelled(*args: object, **kwargs: object) -> None:
            raise asyncio.CancelledError()

        page.click = cancelled  # type: ignore[method-assign]
        runner: TaskRunner = app.tasks._runner
        with pytest.raises(asyncio.CancelledError):
            await runner.run_item(
                session,
                task,
                0,
                {"element_id": "el_0"},
                SweepPlan(
                    items=({"element_id": "el_0"},),
                    step={"action": {"type": "click"}},
                    template=None,
                ),
            )
        assert app.dispatch.pending() == 0
    finally:
        await app.close()


async def test_collect_cancel_mid_page_uses_a_fresh_token() -> None:
    page = FakePage(url="https://example.com/table", rows_data=[{"title": "A"}])
    app = await _app(page)
    try:
        session = app.sessions.get(await _open(app))
        token = asyncio.Event()

        class _CancelAfterExtract:
            async def extract(self, *args: object, **kwargs: object) -> dict[str, object]:
                token.set()
                return {"rows": [{"values": {"title": "A"}}]}

        service = CollectService(_CancelAfterExtract(), app.actions, app.artifacts)
        mid = await service.collect(session, _schema(), next_spec="a.next", cancel_token=token)
        assert mid["stop_reason"] == "cancelled"
        assert mid["pages"] == 1
    finally:
        await app.close()


async def test_task_with_items_grows_without_touching_recorded_indices() -> None:
    app = await _app()
    try:
        session_id = await _open(app)
        task = app.tasks._store.start("g", session_id, items=3)
        grown = app.tasks._with_items(task.with_ledger(task.ledger.mark_done(1), 0), 4)
        assert grown.ledger.items == 4
    finally:
        await app.close()
