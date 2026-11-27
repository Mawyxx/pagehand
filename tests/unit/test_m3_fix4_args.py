"""M3-FIX4 — every mutating/read route rejects undocumented arguments (F3-406)."""

from __future__ import annotations

from pathlib import Path

import pytest

from pagehand.composition import App, build_app
from pagehand.config import Config, Toolset
from pagehand.domain.errors import ErrorCode
from pagehand.interfaces.mcp.contract import ToolResult
from tests.fakes.browser import FakeBrowserDriver, FakePage
from tests.fakes.clock import FakeClock, FakeSleeper
from tests.fakes.extractor import FakeExtractor
from tests.fakes.keys import FakeKeyBackend
from tests.fakes.storage import FakeStorageOps


async def _app(tmp_path: Path) -> App:
    clock = FakeClock()
    return await build_app(
        Config(
            real_io=False,
            durable_profiles=True,
            db_path=tmp_path / "pagehand.db",
            persistent_root=tmp_path / "profiles",
            toolset=Toolset.STATE,
        ),
        driver=FakeBrowserDriver(FakePage(url="https://app.test/")),
        extractor=FakeExtractor(),
        clock=clock,
        sleeper=FakeSleeper(clock),
        key_backend=FakeKeyBackend(),
        storage_ops=FakeStorageOps(),
    )


def _code(result: ToolResult) -> ErrorCode:
    assert result.ok is False
    assert result.error is not None
    return ErrorCode(str(result.error["code"]))


@pytest.mark.parametrize(
    ("tool", "args"),
    [
        ("page_wait_for", {"condition": "network_idle", "bogus": 1}),
        ("page_tabs", {"action": "list", "bogus": 1}),
        ("page_meta", {"mode": "health", "bogus": 1}),
        ("page_capabilities", {"bogus": 1}),
        ("page_job", {"action": "list", "bogus": 1}),
        ("page_task", {"action": "list", "bogus": 1}),
        ("page_profile", {"action": "list", "bogus": 1}),
    ],
)
async def test_new_unknown_arguments_are_rejected(
    tmp_path: Path, tool: str, args: dict[str, object]
) -> None:
    app = await _app(tmp_path)
    try:
        opened = await app.tools.dispatch("page_session", {"action": "open", "profile_id": "p1"})
        assert opened.ok is True, opened.error
        assert opened.data is not None
        session_id = str(opened.data["session"]["session_id"])
        payload = dict(args)
        if tool in {"page_wait_for", "page_tabs", "page_job", "page_task"}:
            payload["session_id"] = session_id
        result = await app.tools.dispatch(tool, payload)
        assert _code(result) is ErrorCode.TOOL_ACTION_INVALID
        assert result.error is not None
        assert result.error["details"]["unknown"] == ["bogus"]
    finally:
        await app.close()


async def test_documented_arguments_are_still_accepted(tmp_path: Path) -> None:
    app = await _app(tmp_path)
    try:
        opened = await app.tools.dispatch("page_session", {"action": "open", "profile_id": "p1"})
        assert opened.data is not None
        session_id = str(opened.data["session"]["session_id"])
        calls = [
            ("page_meta", {"mode": "health"}),
            ("page_capabilities", {}),
            ("page_tabs", {"action": "list", "session_id": session_id, "tab_id": "x"}),
            ("page_job", {"action": "list", "session_id": session_id}),
            ("page_task", {"action": "list", "session_id": session_id}),
            ("page_profile", {"action": "list", "limit": 10, "offset": 0}),
        ]
        for tool, args in calls:
            result = await app.tools.dispatch(tool, args)
            assert result.ok is True, (tool, result.error)
    finally:
        await app.close()
