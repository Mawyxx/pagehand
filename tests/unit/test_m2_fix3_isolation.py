"""M2-FIX3 — one auth aspect at the trust boundary + session isolation (A41/A65)."""

from __future__ import annotations

from pathlib import Path

import pytest

from pagehand.composition import App, build_app
from pagehand.config import Autonomy, Config
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.model import Attributes, Element, ElementState
from tests.fakes.browser import FakeBrowserDriver, FakePage
from tests.fakes.clock import FakeClock, FakeSleeper
from tests.fakes.extractor import FakeExtractor


def _element(name: str = "Go", index: int = 0) -> Element:
    return Element(
        id=f"el_{index}",
        ref=index + 1,
        kind="button",
        role="button",
        tag="button",
        name=name,
        text=name,
        state=ElementState(),
        attributes=Attributes(),
        selector=f"#el_{index}",
    )


def _challenge_page() -> FakePage:
    return FakePage(
        url="https://example.com/login",
        elements=(_element("CAPTCHA verification"),),
    )


async def _app(tmp_path: Path, page: FakePage, autonomy: Autonomy = Autonomy.FULL) -> App:
    clock = FakeClock()
    return await build_app(
        Config(
            real_io=False,
            autonomy=autonomy,
            artifact_root=tmp_path / "a",
            upload_root=tmp_path / "u",
        ),
        driver=FakeBrowserDriver(page),
        extractor=FakeExtractor(),
        clock=clock,
        sleeper=FakeSleeper(clock),
    )


async def _open(app: App, profile: str = "default") -> str:
    opened = await app.tools.dispatch("page_session", {"action": "open", "profile_id": profile})
    assert opened.data is not None
    return str(opened.data["session"]["session_id"])


async def test_gated_tools_return_auth_required_before_dispatch(tmp_path: Path) -> None:
    app = await _app(tmp_path, _challenge_page())
    try:
        session = await _open(app)
        payloads = {
            "page_act": {
                "session_id": session,
                "actions": [{"type": "click", "element_id": "el_0"}],
            },
            "page_extract": {"session_id": session, "schema": {"kind": "page"}},
            "page_foreach": {"session_id": session, "task_id": "t", "items": []},
            "page_task": {"session_id": session, "action": "list"},
            "page_job": {"session_id": session, "action": "list"},
        }
        for tool, payload in payloads.items():
            result = await app.tools.dispatch(tool, payload)
            assert result.ok is False, tool
            assert result.error is not None, tool
            assert result.error["code"] == ErrorCode.AUTH_REQUIRED, tool
    finally:
        await app.close()


async def test_assisted_mode_bypasses_only_the_gate(tmp_path: Path) -> None:
    app = await _app(tmp_path, _challenge_page(), Autonomy.ASSISTED)
    try:
        session = await _open(app)
        payloads = {
            "page_act": {"session_id": session, "actions": []},
            "page_extract": {"session_id": session, "schema": {"kind": "page"}},
            "page_foreach": {"session_id": session, "task_id": "t", "items": []},
            "page_invoke": {"session_id": session, "element_id": "el_0"},
            "page_task": {"session_id": session, "action": "list"},
            "page_job": {"session_id": session, "action": "list"},
        }
        for tool, payload in payloads.items():
            result = await app.tools.dispatch(tool, payload)
            assert not (result.error and result.error["code"] == ErrorCode.AUTH_REQUIRED), tool
    finally:
        await app.close()


async def test_reconcile_requires_and_matches_the_owning_session(tmp_path: Path) -> None:
    app = await _app(tmp_path, FakePage(url="https://example.com/", elements=(_element(),)))
    try:
        first = await _open(app, "one")
        second = await _open(app, "two")
        claim = app.dispatch.claim("manual:fix3", "digest", session_id=first)
        omitted = await app.tools.dispatch(
            "page_reconcile", {"dispatch_id": claim.record.dispatch_id}
        )
        assert omitted.ok is False
        assert omitted.error is not None
        assert omitted.error["code"] == ErrorCode.TOOL_ACTION_INVALID

        mismatched = await app.tools.dispatch(
            "page_reconcile",
            {"session_id": second, "dispatch_id": claim.record.dispatch_id},
        )
        assert mismatched.ok is True, mismatched.error
        assert mismatched.data is not None
        assert mismatched.data["outcome"] == "unknown"
        assert mismatched.data["evidence"]["reason"] == "dispatch_session_mismatch"
        assert mismatched.data["redispatched"] is False

        owned = await app.tools.dispatch(
            "page_reconcile",
            {"session_id": first, "dispatch_id": claim.record.dispatch_id},
        )
        assert owned.ok is True, owned.error
        assert owned.data is not None
        assert owned.data["evidence"].get("reason") != "dispatch_session_mismatch"
    finally:
        await app.close()


async def test_task_and_job_store_is_purged_on_session_close(tmp_path: Path) -> None:
    app = await _app(tmp_path, FakePage(url="https://example.com/", elements=(_element(),)))
    try:
        session = await _open(app)
        started = await app.tools.dispatch(
            "page_task", {"action": "start", "goal": "g", "session_id": session}
        )
        assert started.data is not None
        task_id = str(started.data["task"]["task_id"])
        job = await app.tools.dispatch(
            "page_job", {"action": "start", "kind": "noop", "session_id": session}
        )
        assert job.data is not None
        job_id = str(job.data["job"]["job_id"])

        closed = await app.tools.dispatch(
            "page_session", {"action": "close", "session_id": session}
        )
        assert closed.ok is True, closed.error

        # The tool boundary reports the closed session as gone, never a live read.
        after_task = await app.tools.dispatch(
            "page_task", {"action": "status", "task_id": task_id, "session_id": session}
        )
        assert after_task.ok is False
        assert after_task.error is not None
        assert after_task.error["code"] == ErrorCode.SESSION_NOT_FOUND
        after_job = await app.tools.dispatch(
            "page_job", {"action": "status", "job_id": job_id, "session_id": session}
        )
        assert after_job.ok is False
        assert after_job.error is not None
        assert after_job.error["code"] == ErrorCode.SESSION_NOT_FOUND

        # Even a direct service call (bypassing the registry) cannot read the record:
        # close purged the stores, not just the session map.
        with pytest.raises(PageHandError) as direct:
            await app.tasks.handle("status", {"task_id": task_id, "session_id": session})
        assert direct.value.code is ErrorCode.TASK_NOT_FOUND
        with pytest.raises(PageHandError) as direct_job:
            await app.jobs.handle("status", {"job_id": job_id, "session_id": session})
        assert direct_job.value.code is ErrorCode.JOB_NOT_FOUND
    finally:
        await app.close()
