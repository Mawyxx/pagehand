"""Real WebSocket transmit/close — T-942/T-945/T-946 end to end (ADR 0067).

A stdlib WebSocket server records the frames and the close it observes. The test
drives the production ``page_ws`` surface against a real Playwright page, so the
assertion is about the wire: the exact bytes reach the server, the close reaches
the server, and a later send is refused. Skipped unless PAGEHAND_BROWSER_SMOKE=1
(``skipped_steps`` row in ``prime_check.config.yaml``); the behaviour is not
faked when the flag is off.
"""

from __future__ import annotations

import asyncio
import base64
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
from tests.fixtures.ws_server import WsFixtureServer

T = TypeVar("T")

pytestmark = pytest.mark.skipif(
    os.environ.get("PAGEHAND_BROWSER_SMOKE") != "1",
    reason="set PAGEHAND_BROWSER_SMOKE=1 to run the real WebSocket smoke test",
)


async def _eventually(  # noqa: UP047 - mypy 1.x cannot infer a PEP 695 generic here
    probe: Callable[[], Awaitable[T]], predicate: Callable[[T], bool], *, timeout: float = 15.0
) -> T:
    """Bounded wait: the wire is asynchronous, a hang is a failure (A12a)."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = await probe()
        if predicate(value):
            return value
        await asyncio.sleep(0.05)
    raise AssertionError("wire condition was not observed before the timeout")


async def _connection_id(app: App, session_id: str) -> str:
    async def probe() -> list[str]:
        result = await app.tools.dispatch(
            "page_ws", {"action": "connections", "session_id": session_id}
        )
        if not result.ok or result.data is None:
            return []
        return [str(row["connection_id"]) for row in result.data["connections"]]

    rows = await _eventually(probe, bool)
    return rows[0]


async def _frames(app: App, session_id: str, connection_id: str) -> list[dict[str, object]]:
    result = await app.tools.dispatch(
        "page_ws",
        {"action": "frames", "session_id": session_id, "connection_id": connection_id},
    )
    assert result.ok is True, result.error
    assert result.data is not None
    return [dict(row) for row in result.data["frames"]]


async def test_real_ws_transmit_and_close_reach_the_server(tmp_path: Path) -> None:
    with WsFixtureServer() as server:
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
                "page_session", {"action": "open", "profile_id": "ws-smoke"}
            )
            assert opened.ok is True and opened.data is not None
            session_id = str(opened.data["session"]["session_id"])
            navigated = await app.tools.dispatch(
                "page_nav", {"action": "goto", "session_id": session_id, "url": server.base_url}
            )
            assert navigated.ok is True, navigated.error

            connection_id = await _connection_id(app, session_id)
            sent = await app.tools.dispatch(
                "page_ws",
                {
                    "action": "send",
                    "session_id": session_id,
                    "connection_id": connection_id,
                    "text": "ping",
                },
            )
            assert sent.ok is True, sent.error
            assert sent.data is not None
            assert sent.data["transmitted"] is True
            assert sent.data["transport"] == "browser_route"
            await _eventually(lambda: _async(b"ping" in server.frames), bool)

            blob = base64.b64encode(b"\x00\x01\xff").decode("ascii")
            binary = await app.tools.dispatch(
                "page_ws",
                {
                    "action": "send",
                    "session_id": session_id,
                    "connection_id": connection_id,
                    "base64": blob,
                    "opcode": "binary",
                },
            )
            assert binary.ok is True, binary.error
            await _eventually(lambda: _async(b"\x00\x01\xff" in server.frames), bool)
            assert server.frames == [b"ping", b"\x00\x01\xff"]

            async def received() -> list[str]:
                rows = await _frames(app, session_id, connection_id)
                return [str(row["payload"]) for row in rows if row["direction"] == "received"]

            await _eventually(received, lambda texts: "server-hi" in texts)

            closed = await app.tools.dispatch(
                "page_ws",
                {
                    "action": "close",
                    "session_id": session_id,
                    "connection_id": connection_id,
                    "code": 1000,
                    "reason": "done",
                },
            )
            assert closed.ok is True, closed.error
            assert closed.data is not None
            assert closed.data["socket_closed"] is True
            await _eventually(lambda: _async(bool(server.closes)), bool)
            assert server.closes[0][0] == 1000

            after = await app.tools.dispatch(
                "page_ws",
                {
                    "action": "send",
                    "session_id": session_id,
                    "connection_id": connection_id,
                    "text": "late",
                },
            )
            assert after.ok is False and after.error is not None
            assert after.error["code"] == ErrorCode.NETWORK_STREAM_CLOSED.value
        finally:
            await app.close()


async def _async(value: bool) -> bool:
    """Await one already-known fact so the probe keeps one signature."""
    await asyncio.sleep(0)
    return value
