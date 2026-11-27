"""Real SSE capture through CDP — T-857/T-951/T-954 end to end (ADR 0068).

A loopback fixture serves a finite ``text/event-stream`` that a real browser
consumes with ``EventSource``; the production ``page_ws`` surface must then show
the exact event/id/data frames, close the stream when the response ends, and
still refuse ``send`` on the read-only SSE connection. Skipped unless
``PAGEHAND_BROWSER_SMOKE=1`` (``skipped_steps`` row in ``prime_check.config.yaml``);
the unit half (``test_m4_sse_cdp.py``) runs everywhere and is never faked here.
"""

from __future__ import annotations

import asyncio
import os
import time
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import TypeVar

import pytest

from pagehand.adapters.extractor.js import PlaywrightExtractor
from pagehand.adapters.playwright.driver import PlaywrightDriver
from pagehand.adapters.system.clock import SystemClock
from pagehand.adapters.system.ids import SystemIdGenerator
from pagehand.app import App
from pagehand.composition import build_app
from pagehand.config import Config, Toolset
from pagehand.domain.errors import ErrorCode
from tests.fakes.keys import FakeKeyBackend
from tests.fixtures.server import FixtureServer

T = TypeVar("T")

pytestmark = pytest.mark.skipif(
    os.environ.get("PAGEHAND_BROWSER_SMOKE") != "1",
    reason="set PAGEHAND_BROWSER_SMOKE=1 to run the real SSE capture smoke test",
)

EXPECTED = (
    ("1", "update", '{"n":1}'),
    ("2", "message", "line1\nline2"),
    ("3", "done", "Привет 🌍"),
)


async def _eventually(  # noqa: UP047 - mypy 1.x cannot infer a PEP 695 generic here
    probe: Callable[[], Awaitable[T]], predicate: Callable[[T], bool], *, timeout: float = 20.0
) -> T:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = await probe()
        if predicate(value):
            return value
        await asyncio.sleep(0.05)
    raise AssertionError("SSE condition was not observed before the timeout")


async def _sse(app: App, session_id: str) -> list[dict[str, object]]:
    result = await app.tools.dispatch(
        "page_ws", {"action": "connections", "session_id": session_id, "kind": "sse"}
    )
    if not result.ok or result.data is None:
        return []
    return [dict(row) for row in result.data["connections"]]


async def _frames(app: App, session_id: str, connection_id: str) -> list[dict[str, object]]:
    result = await app.tools.dispatch(
        "page_ws",
        {"action": "frames", "session_id": session_id, "connection_id": connection_id},
    )
    assert result.ok is True, result.error
    assert result.data is not None
    return [dict(row) for row in result.data["frames"]]


async def test_real_sse_events_are_readable_and_close_on_stream_end(tmp_path: Path) -> None:
    with FixtureServer() as server:
        driver = PlaywrightDriver(SystemClock(), SystemIdGenerator())
        app = await build_app(
            Config(
                real_io=True,
                egress_allow_private=True,
                toolset=Toolset.NETWORK,
                artifact_root=tmp_path / "artifacts",
                upload_root=tmp_path / "uploads",
                secret_root=tmp_path / "secrets",
                key_root=tmp_path / "keys",
                db_path=tmp_path / "pagehand.db",
                persistent_root=tmp_path / "profiles",
                state_bundle_root=tmp_path / "state",
            ),
            driver=driver,
            extractor=PlaywrightExtractor(),
            key_backend=FakeKeyBackend(),
        )
        try:
            opened = await app.tools.dispatch(
                "page_session", {"action": "open", "profile_id": "sse-smoke"}
            )
            assert opened.ok is True and opened.data is not None
            session_id = str(opened.data["session"]["session_id"])
            navigated = await app.tools.dispatch(
                "page_nav",
                {
                    "action": "goto",
                    "session_id": session_id,
                    "url": f"{server.base_url}/events-page",
                },
            )
            assert navigated.ok is True, navigated.error

            connections = await _eventually(_sse_call(app, session_id), bool)
            connection_id = str(connections[0]["connection_id"])
            assert connections[0]["kind"] == "sse"

            frames = await _eventually(
                lambda: _frames(app, session_id, connection_id),
                lambda rows: len(rows) >= len(EXPECTED),
            )
            assert [(frame["id"], frame["event"], frame["payload"]) for frame in frames] == list(
                EXPECTED
            )
            assert [frame["wire"] for frame in frames] == ["sse", "sse", "sse"]
            assert [frame["direction"] for frame in frames] == [
                "received",
                "received",
                "received",
            ]
            assert frames[0]["uid"] == f"sse:{connection_id}:1"
            assert frames[1]["bytes"] == len(b"line1\nline2")
            assert frames[2]["payload"] == "Привет 🌍"

            closed = await _eventually(
                _sse_call(app, session_id), lambda rows: bool(rows) and rows[0]["closed"] is True
            )
            assert closed[0]["reason"] == "stream_end"
            assert closed[0]["capture"] == "available"
            assert closed[0]["events"] == len(EXPECTED)

            rejected = await app.tools.dispatch(
                "page_ws",
                {
                    "action": "send",
                    "session_id": session_id,
                    "connection_id": connection_id,
                    "text": "x",
                },
            )
            assert rejected.ok is False
            assert rejected.error is not None
            assert rejected.error["code"] == ErrorCode.TOOL_ACTION_INVALID.value
        finally:
            await app.close()


def _sse_call(app: App, session_id: str) -> Callable[[], Awaitable[list[dict[str, object]]]]:
    async def probe() -> list[dict[str, object]]:
        return await _sse(app, session_id)

    return probe
