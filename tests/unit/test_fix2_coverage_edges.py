"""M2-FIX2 job/regex/dispatch branch coverage (critical scope 100%)."""

from __future__ import annotations

import asyncio
from typing import cast

import pytest

from pagehand.application.collect import CollectService
from pagehand.application.dispatch import DispatchLedger
from pagehand.application.job import _int
from pagehand.application.task import TaskService
from pagehand.composition import App, build_app
from pagehand.config import Config
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.regex import SafeRegex
from tests.fakes.browser import FakeBrowserDriver, FakePage
from tests.fakes.clock import FakeClock, FakeSleeper, SeqIdGenerator
from tests.fakes.extractor import FakeExtractor


def _schema() -> dict[str, object]:
    return {
        "kind": "table",
        "root": "table",
        "row": "tr",
        "fields": [{"name": "title", "selector": "td"}],
    }


async def _app() -> App:
    clock = FakeClock()
    return await build_app(
        Config(real_io=False),
        driver=FakeBrowserDriver(FakePage(url="https://example.com/")),
        extractor=FakeExtractor(),
        clock=clock,
        sleeper=FakeSleeper(clock),
    )


async def _open(app: App) -> str:
    opened = await app.tools.dispatch("page_session", {"action": "open"})
    assert opened.data is not None
    return str(opened.data["session"]["session_id"])


class _StubTasks:
    def __init__(self, error: BaseException) -> None:
        self.error = error

    async def foreach(self, *args: object, **kwargs: object) -> object:
        raise self.error


class _StubCollects:
    def __init__(self, error: BaseException) -> None:
        self.error = error

    async def collect(self, *args: object, **kwargs: object) -> object:
        raise self.error


async def test_job_runner_failure_and_terminal_edges() -> None:
    app = await _app()
    try:
        session = app.sessions.get(await _open(app))
        with pytest.raises(PageHandError):
            app.jobs._start_foreach(session.session_id, {"task_id": "t", "items": "x"})
        with pytest.raises(PageHandError) as no_session:
            app.jobs._session("")
        assert no_session.value.code is ErrorCode.TOOL_ACTION_INVALID
        await app.jobs.wait("missing")

        job = app.jobs._store.create("foreach", session.session_id, 1)
        app.jobs._tokens[job.job_id] = asyncio.Event()
        app.jobs._tasks = cast("TaskService", _StubTasks(asyncio.CancelledError()))
        with pytest.raises(asyncio.CancelledError):
            await app.jobs._run_foreach(job.job_id, session, "t", [], None, False, False, None)

        failed = app.jobs._store.create("foreach", session.session_id, 1)
        app.jobs._tokens[failed.job_id] = asyncio.Event()
        app.jobs._tasks = cast(
            "TaskService", _StubTasks(PageHandError(ErrorCode.TASK_INVALID, "x"))
        )
        await app.jobs._run_foreach(failed.job_id, session, "t", [], None, False, False, None)
        assert app.jobs._store.get(failed.job_id, session.session_id).status.value == "failed"

        for error in (
            PageHandError(ErrorCode.SCHEMA_INVALID, "x"),
            RuntimeError("boom"),
            asyncio.CancelledError(),
        ):
            collect_job = app.jobs._store.create("collect", session.session_id, 0)
            app.jobs._tokens[collect_job.job_id] = asyncio.Event()
            app.jobs._collects = cast("CollectService", _StubCollects(error))
            if isinstance(error, asyncio.CancelledError):
                with pytest.raises(asyncio.CancelledError):
                    await app.jobs._run_collect(
                        collect_job.job_id, session, _schema(), None, {}, asyncio.Event()
                    )
            else:
                await app.jobs._run_collect(
                    collect_job.job_id, session, _schema(), None, {}, asyncio.Event()
                )
        no_token = app.jobs._store.create("noop", session.session_id, 0)
        assert app.jobs._cancel(no_token.job_id, session.session_id).status.value == "cancelled"
        running = app.jobs._store.create("noop", session.session_id, 0)
        app.jobs._store.put(running.running(0))
        app.jobs._finish(running.job_id, session.session_id, {"status": "cancelled"})
        assert app.jobs._store.get(running.job_id, session.session_id).status.value == "cancelled"
        app.jobs._finish(running.job_id, session.session_id, {"status": "done"})

        started = app.jobs._start_collect(
            session.session_id,
            {"schema": _schema(), "max_pages": "bad"},
        )
        job_id = str(started["job"]["job_id"]) if isinstance(started["job"], dict) else ""
        await app.jobs.wait(job_id)
        assert app.jobs._store.get(job_id, session.session_id).status.value == "failed"
        with pytest.raises(PageHandError):
            _int({"value": True}, "value")
    finally:
        await app.close()


async def test_job_start_finish_and_fail_edges() -> None:
    app = await _app()
    try:
        with pytest.raises(PageHandError) as no_session:
            await app.jobs._start({"kind": "noop"})
        assert no_session.value.code is ErrorCode.TOOL_ACTION_INVALID
        session = app.sessions.get(await _open(app))
        job = app.jobs._store.create("noop", session.session_id, 0)
        app.jobs._store.put(job.running(0))
        app.jobs._finish(job.job_id, session.session_id, {"status": "still-running"})
        assert app.jobs._store.get(job.job_id, session.session_id).status.value == "failed"
        app.jobs._fail(job.job_id, session.session_id, "late")
        assert app.jobs._store.get(job.job_id, session.session_id).status.value == "failed"
        finished = app.jobs._store.create("noop", session.session_id, 0)
        app.jobs._store.put(finished.running(0).finish({}, 1))
        app.jobs._fail(finished.job_id, session.session_id, "late")
        assert app.jobs._store.get(finished.job_id, session.session_id).status.value == "done"
    finally:
        await app.close()


def test_regex_helper_and_finditer_edges() -> None:
    from pagehand.domain.regex import (
        _alternatives_are_disjoint,
        _literal_first,
        _top_level_branches,
    )

    assert _literal_first("") is None
    assert _literal_first("\\") is None
    assert SafeRegex(r"(\.|\d)+").search("..1") == "..1"
    with pytest.raises(PageHandError):
        SafeRegex("([ab]|c)+")
    with pytest.raises(PageHandError):
        SafeRegex("((a)|b)+")
    branches = "|".join(chr(0x3B1 + index) for index in range(65))
    wide = f"({branches})"
    assert _alternatives_are_disjoint(wide, 1, len(wide) - 1) is False
    assert _top_level_branches("(a))", 1, 4) is None
    assert _top_level_branches("((a", 1, 3) is None
    assert SafeRegex("a{2}").search("aa") == "aa"
    assert SafeRegex("z").find_all("aaa") == ()
    assert _alternatives_are_disjoint("(a|\\)", 1, 4) is False
    stacked = "(a|a?)" * 20 + "$"
    with pytest.raises(PageHandError) as timed:
        SafeRegex(stacked).find_all("a" * 8_000)
    assert timed.value.code is ErrorCode.EXTRACT_REGEX_TIMEOUT


def test_dispatch_expire_releases_stale_claims() -> None:
    clock = FakeClock()
    ledger = DispatchLedger(clock, SeqIdGenerator(), ttl_ms=10)
    ledger.claim("k", "d")
    assert ledger.pending() == 1
    clock.advance(10)
    assert ledger.expire() == 1
    assert ledger.pending() == 0


def test_event_dom_merge_keeps_an_integer_count() -> None:
    from pagehand.domain.events import EventKind, EventRing

    ring = EventRing()
    ring.append(EventKind.DOM_MUTATION, {"tag": "a"}, 0)
    ring.append(EventKind.DOM_MUTATION, {"count": 99, "tag": "b"}, 1)
    flushed = ring.flush()
    assert flushed is not None
    assert flushed.payload["count"] == 2
