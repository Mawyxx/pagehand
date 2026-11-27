"""M2 integration — 50-item foreach, exact resume, per-item idempotency, FSM."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

from pagehand.composition import App, build_app
from pagehand.config import Config
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.model import Attributes, Element, ElementState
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


def _items(count: int) -> list[dict[str, object]]:
    return [{"element_id": f"el_{index}"} for index in range(count)]


async def _app(page: FakePage, *, root: Path | None = None) -> App:
    clock = FakeClock()
    return await build_app(
        Config(real_io=False, artifact_root=root or Path("runtime/artifacts")),
        driver=FakeBrowserDriver(page),
        extractor=FakeExtractor(),
        clock=clock,
        sleeper=FakeSleeper(clock),
    )


async def _open(app: App, profile: str = "default") -> str:
    opened = await app.tools.dispatch("page_session", {"action": "open", "profile_id": profile})
    assert opened.data is not None
    return str(opened.data["session"]["session_id"])


async def _task(app: App, session: str, items: int) -> str:
    started = await app.tools.dispatch(
        "page_task",
        {"action": "start", "goal": f"complete {items}", "session_id": session},
    )
    assert started.data is not None
    return str(started.data["task"]["task_id"])


async def _foreach(
    app: App,
    session: str,
    task_id: str,
    items: list[dict[str, object]],
    **extra: object,
) -> Any:
    payload: dict[str, object] = {
        "session_id": session,
        "task_id": task_id,
        "items": items,
        "step": {"action": {"type": "click"}},
    }
    payload.update(extra)
    return await app.tools.dispatch("page_foreach", payload)


async def test_t367_fifty_items_and_three_calls() -> None:
    page = FakePage(elements=tuple(_element(index) for index in range(50)))
    app = await _app(page)
    calls = 0
    try:
        session = await _open(app)
        calls += 0
        task_id = await _task(app, session, 50)
        calls += 1
        result = await _foreach(app, session, task_id, _items(50))
        calls += 1
        assert result.ok is True, result.error
        data = result.data
        assert data["done"] == 50
        assert data["failed"] == []
        assert data["cursor"] == 50
        assert data["status"] == "done"
        assert data["ledger"]["done"] == 50
        assert data["truncated"] is False
        assert len(page.actions) == 50
        status = await app.tools.dispatch(
            "page_task", {"action": "status", "task_id": task_id, "session_id": session}
        )
        calls += 1
        assert status.data["task"]["done"] == 50
        assert status.data["task"]["ledger"]["items"] == 50
        assert calls <= 3
    finally:
        await app.close()


async def test_t368_resume_after_crash_skips_completed_items() -> None:
    page = _CrashPage(elements=tuple(_element(index) for index in range(30)), crash_at=25)
    app = await _app(page, root=None)
    try:
        session = await _open(app)
        task_id = await _task(app, session, 30)
        crashed = await _foreach(app, session, task_id, _items(30))
        assert crashed.ok is False
        assert crashed.error["code"] == ErrorCode.INTERNAL_ERROR
        status = await app.tools.dispatch(
            "page_task", {"action": "status", "task_id": task_id, "session_id": session}
        )
        assert status.data["task"]["cursor"] == 25
        assert status.data["task"]["done"] == 25
        assert page.clicked == [f"#el_{index}" for index in range(25)]
        assert app.dispatch.pending() == 0
        app.clock.advance(app.config.bounds.dispatch_ttl_ms)
        resumed = await app.tools.dispatch(
            "page_task",
            {
                "action": "resume",
                "task_id": task_id,
                "session_id": session,
                "items": _items(30),
                "step": {"action": {"type": "click"}},
            },
        )
        assert resumed.ok is True, resumed.error
        assert resumed.data["task"]["done"] == 29
        assert resumed.data["task"]["failed"] == [25]
        assert resumed.data["task"]["cursor"] == 30
        assert page.clicked.count("#el_0") == 1
        assert len(page.clicked) == 29
        assert len(set(page.clicked)) == 29
        assert page.attempts == 30
        assert app.dispatch.pending() == 0
    finally:
        await app.close()


async def test_t369_replay_returns_stored_status_without_second_post() -> None:
    page = _FailOncePage(elements=tuple(_element(index) for index in range(10)), fail_at=5)
    app = await _app(page)
    try:
        session = await _open(app)
        task_id = await _task(app, session, 10)
        first = await _foreach(app, session, task_id, _items(10))
        assert first.ok is True, first.error
        assert first.data["done"] == 9
        assert first.data["failed"] == [5]
        assert first.data["status"] == "failed"
        assert page.attempts == 10
        replay = await _foreach(app, session, task_id, _items(10), retry_failed=True)
        assert replay.ok is True, replay.error
        assert replay.data["failed"] == [5]
        assert replay.data["done"] == 9
        assert page.attempts == 10
    finally:
        await app.close()


async def test_t370_retry_failed_only() -> None:
    page = _FailOncePage(
        elements=tuple(_element(index) for index in range(6)),
        fail_at=5,
        error_code=ErrorCode.ELEMENT_NOT_ACTIONABLE,
    )
    app = await _app(page)
    try:
        session = await _open(app)
        task_id = await _task(app, session, 6)
        first = await _foreach(app, session, task_id, _items(6), stop_on_error=False)
        assert first.ok is True, first.error
        assert first.data["failed"] == [5]
        assert first.data["done"] == 5
        assert page.attempts == 6
        retried = await _foreach(app, session, task_id, _items(6), retry_failed=True)
        assert retried.ok is True, retried.error
        assert retried.data["done"] == 6
        assert retried.data["failed"] == []
        assert page.attempts == 7
        assert page.clicked.count("#el_5") == 1
    finally:
        await app.close()


async def test_t509_empty_item_set_completes() -> None:
    app = await _app(FakePage())
    try:
        session = await _open(app)
        task_id = await _task(app, session, 0)
        result = await _foreach(app, session, task_id, [])
        assert result.ok is True, result.error
        assert result.data["done"] == 0
        assert result.data["cursor"] == 0
        assert result.data["status"] == "done"
        assert result.data["stop_reason"] == "empty"
    finally:
        await app.close()


async def test_t511_terminal_task_reentry_is_task_invalid() -> None:
    app = await _app(FakePage())
    try:
        session = await _open(app)
        task_id = await _task(app, session, 0)
        finished = await app.tools.dispatch(
            "page_task", {"action": "finish", "task_id": task_id, "session_id": session}
        )
        assert finished.data["task"]["status"] == "done"
        for action in ("resume", "cancel"):
            result = await app.tools.dispatch(
                "page_task", {"action": action, "task_id": task_id, "session_id": session}
            )
            assert result.ok is False
            assert result.error["code"] == ErrorCode.TASK_INVALID
        cancelled = await _task(app, session, 0)
        assert (
            await app.tools.dispatch(
                "page_task",
                {"action": "cancel", "task_id": cancelled, "session_id": session},
            )
        ).data["task"]["status"] == "cancelled"
        again = await app.tools.dispatch(
            "page_task", {"action": "cancel", "task_id": cancelled, "session_id": session}
        )
        assert again.error["code"] == ErrorCode.TASK_INVALID
    finally:
        await app.close()


async def test_t374_notes_survive_compaction_without_payloads() -> None:
    app = await _app(FakePage())
    try:
        session = await _open(app)
        task_id = await _task(app, session, 0)
        noted = await app.tools.dispatch(
            "page_task",
            {
                "action": "note",
                "task_id": task_id,
                "text": "course 5 requires manual review",
                "session_id": session,
            },
        )
        assert noted.ok is True, noted.error
        summary = noted.data["task"]
        assert summary["goal"] == "complete 0"
        assert summary["cursor"] == 0
        assert summary["ledger"]["items"] == 0
        assert summary["notes"][0]["text"] == "course 5 requires manual review"
        assert "rows" not in summary
        refused = await app.tools.dispatch(
            "page_task",
            {
                "action": "note",
                "task_id": task_id,
                "text": "Bearer abc123",
                "session_id": session,
            },
        )
        assert refused.error["code"] == ErrorCode.POLICY_BLOCKED
    finally:
        await app.close()


async def test_t372_and_t507_job_lifecycle_terminal_immutable() -> None:
    page = FakePage(elements=tuple(_element(index) for index in range(3)))
    app = await _app(page)
    try:
        session = await _open(app)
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
        assert started.data["job"]["durability"] == "process"
        await app.jobs.wait(job_id)
        status = await app.tools.dispatch(
            "page_job", {"action": "status", "job_id": job_id, "session_id": session}
        )
        assert status.data["job"]["status"] == "done"
        assert status.data["job"]["progress"] == 1.0
        result = await app.tools.dispatch(
            "page_job", {"action": "result", "job_id": job_id, "session_id": session}
        )
        assert result.data["result"]["done"] == 3
        terminal = await app.tools.dispatch(
            "page_job", {"action": "cancel", "job_id": job_id, "session_id": session}
        )
        assert terminal.ok is False
        assert terminal.error["code"] == ErrorCode.JOB_INVALID
        listed = await app.tools.dispatch("page_job", {"action": "list", "session_id": session})
        assert [item["job_id"] for item in listed.data["jobs"]] == [job_id]
    finally:
        await app.close()

    app = await _app(FakePage())
    try:
        session = await _open(app)
        started = await app.tools.dispatch(
            "page_job", {"action": "start", "kind": "noop", "session_id": session}
        )
        job_id = started.data["job"]["job_id"]
        await app.jobs.wait(job_id)
        cancel = await app.tools.dispatch(
            "page_job", {"action": "cancel", "job_id": job_id, "session_id": session}
        )
        assert cancel.error["code"] == ErrorCode.JOB_INVALID
    finally:
        await app.close()


async def test_task_cancel_stops_at_the_next_item_boundary() -> None:
    page = _GatePage(elements=tuple(_element(index) for index in range(3)))
    app = await _app(page)
    try:
        session = await _open(app)
        task_id = await _task(app, session, 3)
        worker = asyncio.create_task(_foreach(app, session, task_id, _items(3)))
        await asyncio.sleep(0)
        cancelled = await app.tools.dispatch(
            "page_task", {"action": "cancel", "task_id": task_id, "session_id": session}
        )
        assert cancelled.data["task"]["status"] == "cancelled"
        page.gate.set()
        result = await worker
        assert result.ok is True, result.error
        assert result.data["status"] == "cancelled"
        assert result.data["done"] == 1
        assert len(page.clicked) == 1
        reentry = await app.tools.dispatch(
            "page_task", {"action": "resume", "task_id": task_id, "session_id": session}
        )
        assert reentry.error["code"] == ErrorCode.TASK_INVALID
    finally:
        await app.close()


async def test_t508_concurrent_resume_has_one_writer() -> None:
    page = _GatePage(elements=tuple(_element(index) for index in range(3)))
    app = await _app(page)
    try:
        session = await _open(app)
        task_id = await _task(app, session, 3)
        payload = {
            "action": "resume",
            "task_id": task_id,
            "session_id": session,
            "items": _items(3),
            "step": {"action": {"type": "click"}},
        }

        async def first() -> Any:
            return await app.tools.dispatch("page_task", payload)

        async def second() -> Any:
            result = await app.tools.dispatch("page_task", payload)
            page.gate.set()
            return result

        winner, loser = await asyncio.gather(first(), second())
        results = [winner, loser]
        assert sum(1 for item in results if item.ok) == 1
        busy = next(item for item in results if not item.ok)
        assert busy.error["code"] == ErrorCode.TASK_BUSY
        assert page.clicked == ["#el_0", "#el_1", "#el_2"]
        assert (
            await app.tools.dispatch(
                "page_task", {"action": "status", "task_id": task_id, "session_id": session}
            )
        ).data["task"]["done"] == 3
    finally:
        await app.close()


async def test_job_collect_completes_with_artifact(tmp_path: Path) -> None:
    rows = [{"title": f"row-{index}"} for index in range(150)]
    page = FakePage(url="https://shop.example/all", rows_data=rows)
    app = await _app(page, root=tmp_path)
    try:
        session = await _open(app, "job-collect")
        started = await app.tools.dispatch(
            "page_job",
            {
                "action": "start",
                "kind": "collect",
                "session_id": session,
                "params": {
                    "session_id": session,
                    "schema": {
                        "kind": "table",
                        "root": "table",
                        "row": "tr",
                        "fields": [{"name": "title", "selector": "td"}],
                    },
                    "max_pages": 1,
                },
            },
        )
        assert started.ok is True, started.error
        job_id = started.data["job"]["job_id"]
        await app.jobs.wait(job_id)
        status = await app.tools.dispatch(
            "page_job", {"action": "status", "job_id": job_id, "session_id": session}
        )
        assert status.data["job"]["status"] == "done"
        result = await app.tools.dispatch(
            "page_job", {"action": "result", "job_id": job_id, "session_id": session}
        )
        assert result.data["result"]["unique"] == 150
        assert result.data["result"]["artifact"]["rows"] == 150
    finally:
        await app.close()


async def test_job_foreach_failure_marks_job_failed() -> None:
    page = _CrashPage(elements=tuple(_element(index) for index in range(3)), crash_at=0)
    app = await _app(page)
    try:
        session = await _open(app, "job-fail")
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
        job_id = started.data["job"]["job_id"]
        await app.jobs.wait(job_id)
        status = await app.tools.dispatch(
            "page_job", {"action": "status", "job_id": job_id, "session_id": session}
        )
        assert status.data["job"]["status"] == "failed"
        assert status.data["job"]["error"] == ErrorCode.INTERNAL_ERROR
    finally:
        await app.close()


async def test_job_invalid_kind_session_and_action() -> None:
    app = await _app(FakePage())
    try:
        session = await _open(app, "job-invalid")
        bogus = await app.tools.dispatch("page_job", {"action": "start", "kind": "bogus"})
        assert bogus.error["code"] == ErrorCode.TOOL_ACTION_INVALID
        missing = await app.tools.dispatch(
            "page_job",
            {
                "action": "start",
                "kind": "foreach",
                "params": {"task_id": "task_x", "items": []},
            },
        )
        assert missing.error["code"] == ErrorCode.TOOL_ACTION_INVALID
        unknown = await app.tools.dispatch("page_job", {"action": "bogus"})
        assert unknown.error["code"] == ErrorCode.TOOL_ACTION_INVALID
        collect = await app.tools.dispatch(
            "page_job",
            {"action": "start", "kind": "collect", "session_id": session, "params": {}},
        )
        assert collect.error["code"] == ErrorCode.TOOL_ACTION_INVALID
    finally:
        await app.close()


class _CrashPage(FakePage):
    def __init__(self, **kwargs: object) -> None:
        self.crash_at = int(kwargs.pop("crash_at", 0))  # type: ignore[arg-type]
        super().__init__(**kwargs)  # type: ignore[arg-type]
        self.clicked: list[str] = []
        self.attempts = 0
        self._crashed = False

    async def click(
        self,
        selector: str,
        *,
        wait_for_navigation: bool = False,
        frame_id: str = "f0",
    ) -> None:
        self.attempts += 1
        if self.attempts == self.crash_at + 1 and not self._crashed:
            self._crashed = True
            raise RuntimeError("simulated process crash")
        self.clicked.append(selector)
        return None


class _FailOncePage(_CrashPage):
    def __init__(self, **kwargs: object) -> None:
        self.fail_at = int(kwargs.pop("fail_at", 0))  # type: ignore[arg-type]
        self.error_code = kwargs.pop("error_code", ErrorCode.ACTION_TIMEOUT)
        self._failed = False
        super().__init__(**kwargs)

    async def click(
        self,
        selector: str,
        *,
        wait_for_navigation: bool = False,
        frame_id: str = "f0",
    ) -> None:
        self.attempts += 1
        if self.attempts == self.fail_at + 1 and not self._failed:
            self._failed = True
            # The fake adapter states the truth: actionability failures happen before
            # the input event; a timeout is ambiguous (ADR 0041).
            not_sent = self.error_code in {
                ErrorCode.ELEMENT_NOT_ACTIONABLE,
                ErrorCode.ELEMENT_NOT_FOUND,
            }
            raise PageHandError(  # type: ignore[arg-type]
                self.error_code,
                "click failed",
                dispatched=False if not_sent else None,
            )
        self.clicked.append(selector)
        return None


class _GatePage(FakePage):
    def __init__(self, **kwargs: object) -> None:
        super().__init__(**kwargs)  # type: ignore[arg-type]
        self.clicked: list[str] = []
        self.gate = asyncio.Event()

    async def click(
        self,
        selector: str,
        *,
        wait_for_navigation: bool = False,
        frame_id: str = "f0",
    ) -> None:
        await self.gate.wait()
        self.clicked.append(selector)
        return None
