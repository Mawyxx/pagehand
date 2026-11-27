"""Service-level branches for the core surface."""

from __future__ import annotations

from pagehand.composition import App, build_app
from pagehand.config import Config
from pagehand.domain.errors import ErrorCode
from pagehand.domain.model import Attributes, Element, ElementState
from tests.fakes.browser import FakeBrowserDriver, FakePage
from tests.fakes.clock import FakeClock, FakeSleeper
from tests.fakes.extractor import FakeExtractor


async def _app() -> App:
    clock = FakeClock()
    page = FakePage(
        elements=(
            Element(
                id="el_x",
                ref=1,
                kind="button",
                role="button",
                tag="button",
                name="X",
                text="X",
                state=ElementState(),
                attributes=Attributes(),
                selector="#x",
            ),
        )
    )
    return await build_app(
        Config(real_io=False),
        driver=FakeBrowserDriver(page),
        extractor=FakeExtractor(),
        clock=clock,
        sleeper=FakeSleeper(clock),
    )


async def _open(app: App) -> str:
    result = await app.tools.dispatch("page_session", {"action": "open"})
    assert result.data is not None
    return str(result.data["session"]["session_id"])


async def test_task_lifecycle_and_job_lifecycle() -> None:
    app = await _app()
    try:
        session_id = await _open(app)
        task = await app.tools.dispatch(
            "page_task", {"action": "start", "goal": "g", "session_id": session_id}
        )
        assert task.data is not None
        task_id = task.data["task"]["task_id"]
        assert (
            await app.tools.dispatch(
                "page_task", {"action": "resume", "task_id": task_id, "session_id": session_id}
            )
        ).ok
        assert (
            await app.tools.dispatch(
                "page_task", {"action": "finish", "task_id": task_id, "session_id": session_id}
            )
        ).ok
        assert (
            await app.tools.dispatch("page_task", {"action": "list", "session_id": session_id})
        ).data["tasks"]
        job = await app.tools.dispatch(
            "page_job", {"action": "start", "kind": "noop", "session_id": session_id}
        )
        assert job.data is not None
        job_id = job.data["job"]["job_id"]
        assert (
            await app.tools.dispatch(
                "page_job", {"action": "result", "job_id": job_id, "session_id": session_id}
            )
        ).ok
        assert (
            await app.tools.dispatch("page_job", {"action": "list", "session_id": session_id})
        ).data["jobs"]
    finally:
        await app.close()


async def test_tabs_and_handoff_idle() -> None:
    app = await _app()
    try:
        session_id = await _open(app)
        switched = await app.tools.dispatch(
            "page_tabs",
            {
                "action": "switch",
                "session_id": session_id,
                "tab_id": app.sessions.get(session_id).tab_id,
            },
        )
        assert switched.ok is True
        assert (await app.tools.dispatch("page_handoff", {"action": "status"})).data[
            "state"
        ] == "idle"
        assert (await app.tools.dispatch("page_handoff", {"action": "cancel"})).data[
            "cancelled"
        ] is False
        assert (await app.tools.dispatch("page_handoff", {"action": "events"})).data["events"] == []
    finally:
        await app.close()


async def test_extract_and_action_errors() -> None:
    app = await _app()
    try:
        session_id = await _open(app)
        bad_kind = await app.tools.dispatch(
            "page_extract",
            {
                "session_id": session_id,
                "schema": {"kind": "bogus", "root": "r", "row": "r", "fields": []},
            },
        )
        assert bad_kind.error is not None
        assert bad_kind.error["code"] == ErrorCode.SCHEMA_INVALID
        unknown = await app.tools.dispatch(
            "page_act",
            {"session_id": session_id, "actions": [{"type": "bogus"}]},
        )
        assert unknown.error is not None
        assert unknown.error["code"] == ErrorCode.TOOL_ACTION_INVALID
        press = await app.tools.dispatch(
            "page_act",
            {
                "session_id": session_id,
                "actions": [{"type": "press", "key": "Enter"}, {"type": "scroll", "delta_y": 10}],
            },
        )
        assert press.ok is True
    finally:
        await app.close()
