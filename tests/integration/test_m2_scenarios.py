"""M2 scenario matrix — multi-step flows, not single-call happy paths."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

from pagehand.composition import App, build_app
from pagehand.config import Config
from pagehand.domain.errors import ErrorCode
from pagehand.domain.model import Attributes, Element, ElementState, Navigation
from tests.fakes.browser import FakeBrowserDriver, FakePage
from tests.fakes.clock import FakeClock, FakeSleeper
from tests.fakes.extractor import FakeExtractor

SCENARIOS = {
    "fifty_item_sweep": "done",
    "resume_after_crash": "cursor",
    "collect_then_foreach": "unique",
    "job_cancel_keeps_task_resumable": "paused",
    "artifact_manifest": "artifact",
    "reconcile_after_unknown": "outcome",
}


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


def _items(count: int) -> list[dict[str, object]]:
    return [{"element_id": f"el_{index}"} for index in range(count)]


async def _app(page: FakePage, root: Path) -> App:
    clock = FakeClock()
    return await build_app(
        Config(real_io=False, artifact_root=root),
        driver=FakeBrowserDriver(page),
        extractor=FakeExtractor(),
        clock=clock,
        sleeper=FakeSleeper(clock),
    )


async def _open(app: App, profile: str) -> str:
    opened = await app.tools.dispatch("page_session", {"action": "open", "profile_id": profile})
    assert opened.data is not None
    return str(opened.data["session"]["session_id"])


async def _task(app: App, session: str, count: int) -> str:
    started = await app.tools.dispatch(
        "page_task",
        {"action": "start", "goal": f"sweep {count}", "session_id": session},
    )
    assert started.data is not None
    return str(started.data["task"]["task_id"])


async def _foreach(
    app: App, session: str, task_id: str, items: list[dict[str, object]], **extra: object
) -> Any:
    payload: dict[str, object] = {
        "session_id": session,
        "task_id": task_id,
        "items": items,
        "step": {"action": {"type": "click"}},
    }
    payload.update(extra)
    return await app.tools.dispatch("page_foreach", payload)


async def test_scenario_fifty_item_sweep(tmp_path: Path) -> None:
    page = FakePage(elements=tuple(_element(index) for index in range(50)))
    app = await _app(page, tmp_path)
    try:
        session = await _open(app, "sweep")
        task_id = await _task(app, session, 50)
        result = await _foreach(app, session, task_id, _items(50))
        assert result.ok is True, result.error
        assert result.data["done"] == 50
        assert result.data["failed"] == []
        assert result.data["cursor"] == 50
        assert len(page.actions) == 50
    finally:
        await app.close()


async def test_scenario_resume_after_crash(tmp_path: Path) -> None:
    page = _CrashPage(elements=tuple(_element(index) for index in range(6)), crash_at=2)
    app = await _app(page, tmp_path)
    try:
        session = await _open(app, "crash")
        task_id = await _task(app, session, 6)
        first = await _foreach(app, session, task_id, _items(6))
        assert first.ok is False
        assert first.error["code"] == ErrorCode.INTERNAL_ERROR
        app.clock.advance(app.config.bounds.dispatch_ttl_ms)
        resumed = await app.tools.dispatch(
            "page_task",
            {
                "action": "resume",
                "task_id": task_id,
                "session_id": session,
                "items": _items(6),
                "step": {"action": {"type": "click"}},
            },
        )
        assert resumed.ok is True, resumed.error
        assert resumed.data["task"]["cursor"] == 6
        assert resumed.data["task"]["failed"] == [2]
        assert len(set(page.clicked)) == 5
        assert page.attempts == 6
        assert app.dispatch.pending() == 0
    finally:
        await app.close()


async def test_scenario_collect_then_foreach(tmp_path: Path) -> None:
    page = FakePage(
        url="https://school.example/courses",
        rows_data=[{"title": f"course-{index}"} for index in range(3)],
        elements=tuple(_element(index) for index in range(3)),
    )
    app = await _app(page, tmp_path)
    try:
        session = await _open(app, "collect")
        collected = await app.tools.dispatch(
            "page_collect",
            {
                "session_id": session,
                "schema": {
                    "kind": "table",
                    "root": "table#courses",
                    "row": "tr",
                    "fields": [{"name": "title", "selector": "td"}],
                },
            },
        )
        assert collected.ok is True, collected.error
        assert collected.data["unique"] == 3
        task_id = await _task(app, session, 3)
        swept = await _foreach(app, session, task_id, _items(3))
        assert swept.ok is True, swept.error
        assert swept.data["done"] == 3
    finally:
        await app.close()


async def test_scenario_job_cancel_keeps_task_resumable(tmp_path: Path) -> None:
    page = _GatePage(elements=tuple(_element(index) for index in range(3)))
    app = await _app(page, tmp_path)
    try:
        session = await _open(app, "job")
        task_id = await _task(app, session, 3)
        started = await app.tools.dispatch(
            "page_job",
            {
                "action": "start",
                "kind": "foreach",
                "session_id": session,
                "params": {
                    "session_id": session,
                    "task_id": task_id,
                    "items": _items(3),
                    "step": {"action": {"type": "click"}},
                },
            },
        )
        assert started.ok is True, started.error
        job_id = started.data["job"]["job_id"]
        await asyncio.sleep(0)
        cancelled = await app.tools.dispatch(
            "page_job", {"action": "cancel", "job_id": job_id, "session_id": session}
        )
        assert cancelled.ok is True, cancelled.error
        assert cancelled.data["job"]["status"] == "cancelled"
        page.gate.set()
        await app.jobs.wait(job_id)
        status = await app.tools.dispatch(
            "page_task", {"action": "status", "task_id": task_id, "session_id": session}
        )
        assert status.data["task"]["status"] == "paused"
        resumed = await app.tools.dispatch(
            "page_task",
            {
                "action": "resume",
                "task_id": task_id,
                "session_id": session,
                "items": _items(3),
                "step": {"action": {"type": "click"}},
            },
        )
        assert resumed.ok is True, resumed.error
        assert resumed.data["task"]["done"] == 3
    finally:
        await app.close()


async def test_scenario_artifact_manifest(tmp_path: Path) -> None:
    rows = [{"title": f"row-{index}"} for index in range(300)]
    page = FakePage(url="https://shop.example/all", rows_data=rows)
    app = await _app(page, tmp_path)
    try:
        session = await _open(app, "artifact")
        result = await app.tools.dispatch(
            "page_collect",
            {
                "session_id": session,
                "schema": {
                    "kind": "table",
                    "root": "table",
                    "row": "tr",
                    "fields": [{"name": "title", "selector": "td"}],
                },
                "max_pages": 1,
            },
        )
        assert result.ok is True, result.error
        manifest = result.data["artifact"]
        assert manifest["rows"] == 300
        assert result.data["items"] is None
        assert result.data["context_chars"] <= 4096
    finally:
        await app.close()


async def test_scenario_reconcile_after_unknown(tmp_path: Path) -> None:
    page = _CountPage(url="https://example.com/", elements=(_button(),))
    page.click_failures = 1
    app = await _app(page, tmp_path)
    try:
        session = await _open(app, "reconcile")
        failed = await app.tools.dispatch(
            "page_invoke",
            {"session_id": session, "element_id": "el_go", "observe": "compact"},
        )
        assert failed.ok is False
        assert failed.error["code"] == ErrorCode.ACTION_OUTCOME_UNKNOWN
        dispatch_id = failed.error["details"]["dispatch_id"]
        reconciled = await app.tools.dispatch(
            "page_reconcile", {"session_id": session, "dispatch_id": dispatch_id}
        )
        assert reconciled.data["outcome"] == "unknown"
        assert reconciled.data["redispatched"] is False
        assert page.attempts == 1
    finally:
        await app.close()


def _button() -> Element:
    return Element(
        id="el_go",
        ref=1,
        kind="button",
        role="button",
        tag="button",
        name="Go",
        text="Go",
        state=ElementState(),
        attributes=Attributes(),
        selector="#go",
    )


class _CrashPage(FakePage):
    def __init__(self, **kwargs: object) -> None:
        self.crash_at = int(kwargs.pop("crash_at", 0))  # type: ignore[arg-type]
        super().__init__(**kwargs)  # type: ignore[arg-type]
        self.clicked: list[str] = []
        self.attempts = 0
        self._crashed = False

    async def click(
        self, selector: str, *, wait_for_navigation: bool = False, frame_id: str = "f0"
    ) -> None:
        self.attempts += 1
        if self.attempts == self.crash_at + 1 and not self._crashed:
            self._crashed = True
            raise RuntimeError("simulated process crash")
        self.clicked.append(selector)
        return None


class _GatePage(FakePage):
    def __init__(self, **kwargs: object) -> None:
        super().__init__(**kwargs)  # type: ignore[arg-type]
        self.clicked: list[str] = []
        self.gate = asyncio.Event()

    async def click(
        self, selector: str, *, wait_for_navigation: bool = False, frame_id: str = "f0"
    ) -> None:
        await self.gate.wait()
        self.clicked.append(selector)
        return None


class _CountPage(FakePage):
    def __init__(self, **kwargs: object) -> None:
        super().__init__(**kwargs)  # type: ignore[arg-type]
        self.attempts = 0

    async def click(
        self, selector: str, *, wait_for_navigation: bool = False, frame_id: str = "f0"
    ) -> Navigation | None:
        self.attempts += 1
        return await super().click(
            selector,
            wait_for_navigation=wait_for_navigation,
            frame_id=frame_id,
        )
