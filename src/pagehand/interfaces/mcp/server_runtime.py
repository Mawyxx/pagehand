"""MCP process entry points — stdio server, idle sweep and health probe."""

from __future__ import annotations

import asyncio
import contextlib

from pagehand.composition import build_app
from pagehand.config import load_config
from pagehand.interfaces.mcp.server import build_server


async def _sweep_loop(app: object) -> None:
    """Server-owned runtime tick: idle suspend + lifetime expiry, never a thread."""
    config = getattr(app, "config", None)
    interval_ms = int(getattr(config, "sweep_interval_ms", 30_000))
    sweep = getattr(app, "sweep", None)
    if not callable(sweep):
        return
    while True:
        await asyncio.sleep(max(1, interval_ms) / 1_000)
        await sweep()


async def _run() -> None:
    config = load_config()
    app = await build_app(config)
    server = build_server(app)
    sweeper = asyncio.create_task(_sweep_loop(app))
    try:
        await server.run_stdio_async()
    finally:
        sweeper.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await sweeper
        await app.close()


def main() -> None:
    asyncio.run(_run())


def health_main() -> None:
    async def _health() -> None:
        config = load_config()
        app = await build_app(config)
        try:
            print(app.health())
        finally:
            await app.close()

    asyncio.run(_health())
