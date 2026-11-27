"""Named error surface for the 16-tool core."""

from __future__ import annotations

from pagehand.composition import build_app
from pagehand.config import Autonomy, Config
from pagehand.domain.errors import ErrorCode
from pagehand.domain.model import Attributes, Element, ElementState
from tests.fakes.browser import FakeBrowserDriver, FakePage
from tests.fakes.clock import FakeClock, FakeSleeper
from tests.fakes.extractor import FakeExtractor


def _element(selector: str | None) -> Element:
    return Element(
        id="el_x",
        ref=1,
        kind="button",
        role="button",
        tag="button",
        name="X",
        text="X",
        state=ElementState(),
        attributes=Attributes(),
        selector=selector,
    )


async def _app(page: FakePage | None = None, autonomy: Autonomy = Autonomy.FULL):
    clock = FakeClock()
    return await build_app(
        Config(real_io=False, autonomy=autonomy),
        driver=FakeBrowserDriver(page or FakePage()),
        extractor=FakeExtractor(),
        clock=clock,
        sleeper=FakeSleeper(clock),
    )


async def _open(app) -> str:
    result = await app.tools.dispatch("page_session", {"action": "open"})
    assert result.data is not None
    return str(result.data["session"]["session_id"])


async def test_element_not_found_and_not_actionable() -> None:
    app = await _app(FakePage(elements=(_element(None),)))
    try:
        session_id = await _open(app)
        missing = await app.tools.dispatch(
            "page_act",
            {"session_id": session_id, "actions": [{"type": "click", "element_id": "el_missing"}]},
        )
        assert missing.data is not None
        assert missing.data["results"][0]["code"] == ErrorCode.ELEMENT_NOT_FOUND.value
        no_selector = await app.tools.dispatch(
            "page_act",
            {"session_id": session_id, "actions": [{"type": "click", "element_id": "el_x"}]},
        )
        assert no_selector.data is not None
        assert no_selector.data["results"][0]["code"] == ErrorCode.ELEMENT_NOT_ACTIONABLE.value
    finally:
        await app.close()


async def test_form_not_bound_and_snapshot_stale() -> None:
    app = await _app(FakePage(elements=(_element("#x"),)))
    try:
        session_id = await _open(app)
        form = await app.tools.dispatch(
            "page_invoke",
            {"session_id": session_id, "element_id": "el_x", "values": {"email": "a"}},
        )
        assert form.error is not None
        assert form.error["code"] == ErrorCode.FORM_NOT_BOUND
        stale = await app.tools.dispatch(
            "page_act",
            {
                "session_id": session_id,
                "actions": [{"type": "click", "ref": 1, "snapshot_id": "snap_old"}],
            },
        )
        assert stale.data is not None
        assert stale.data["results"][0]["code"] == ErrorCode.SNAPSHOT_STALE.value
    finally:
        await app.close()


async def test_task_job_policy_handoff_errors() -> None:
    app = await _app(FakePage(), autonomy=Autonomy.ASSISTED)
    try:
        session_id = await _open(app)
        task = await app.tools.dispatch("page_task", {"action": "status", "task_id": "task_x"})
        assert task.error is not None and task.error["code"] == ErrorCode.TASK_NOT_FOUND
        job = await app.tools.dispatch("page_job", {"action": "status", "job_id": "job_x"})
        assert job.error is not None and job.error["code"] == ErrorCode.JOB_NOT_FOUND
        tabs = await app.tools.dispatch("page_tabs", {"action": "close", "session_id": session_id})
        assert tabs.error is not None and tabs.error["code"] == ErrorCode.POLICY_BLOCKED
        handoff = await app.tools.dispatch(
            "page_handoff", {"action": "request", "session_id": session_id, "wait": False}
        )
        assert handoff.ok is True, handoff.error
        assert handoff.data is not None
        assert handoff.data["state"] == "waiting_human"
        assert str(handoff.data["handoff_id"]).startswith("h_")
        cancelled = await app.tools.dispatch(
            "page_handoff", {"action": "cancel", "handoff_id": handoff.data["handoff_id"]}
        )
        assert cancelled.ok is True
    finally:
        await app.close()
