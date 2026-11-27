"""M2-FIX4 — cover the MCP process entrypoints (coverage denominator honesty)."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from pagehand.interfaces.mcp import server_runtime


class _Server:
    def __init__(self) -> None:
        self.ran = False

    async def run_stdio_async(self) -> None:
        self.ran = True


class _App:
    def __init__(self) -> None:
        self.closed = False
        self.server = _Server()

    async def close(self) -> None:
        self.closed = True

    def health(self) -> dict[str, object]:
        return {"toolset": "core", "sessions": []}


def _drive(coro: object) -> object:
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)  # type: ignore[arg-type]
    finally:
        loop.close()


@pytest.fixture
def wired(monkeypatch: pytest.MonkeyPatch) -> _App:
    app = _App()
    monkeypatch.setattr(server_runtime, "load_config", lambda: SimpleNamespace())
    monkeypatch.setattr(server_runtime, "build_app", lambda config: _resolved(app))
    monkeypatch.setattr(server_runtime, "build_server", lambda resolved: resolved.server)
    return app


async def _resolved(app: _App) -> _App:
    return app


def test_run_serves_stdio_and_closes(wired: _App, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(server_runtime.asyncio, "run", _drive)
    server_runtime.main()
    assert wired.server.ran is True
    assert wired.closed is True


def test_health_main_prints_health_and_closes(
    wired: _App, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(server_runtime.asyncio, "run", _drive)
    server_runtime.health_main()
    assert wired.closed is True
    assert "toolset" in capsys.readouterr().out
