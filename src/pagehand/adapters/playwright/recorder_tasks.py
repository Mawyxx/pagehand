"""Task scope for Playwright network callbacks — strong refs, no lost errors.

Playwright's emitter ignores coroutine listeners, so the bridge schedules one
task per async metadata read. This scope is the single owner of those tasks and
of the request-completion futures that keep a response from overtaking its
request record (A14). Cancellation is re-raised by the tasks; the done callback
only consumes exceptions so a browser callback can never leak a warning.
"""

from __future__ import annotations

import asyncio
from typing import Any


class TaskScope:
    def __init__(self) -> None:
        self._tasks: set[asyncio.Task[None]] = set()
        self._pending: dict[str, asyncio.Future[None]] = {}
        self.failures = 0
        self.dropped = 0

    def spawn(self, coroutine: Any) -> None:
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            coroutine.close()
            self.dropped += 1
            return
        task = loop.create_task(coroutine)
        self._tasks.add(task)
        task.add_done_callback(self._done)

    def begin(self, request_id: str) -> None:
        """Open the request gate before the request task is scheduled (A14).

        The future must exist before a response/failure callback can run, or an
        immediate response observes an inert guard and is silently dropped.
        """
        try:
            self.future(request_id)
        except RuntimeError:
            # No running loop: spawn() closes the coroutine and counts a drop.
            return

    def future(self, request_id: str) -> asyncio.Future[None]:
        future = self._pending.get(request_id)
        if future is None or future.done():
            future = asyncio.get_running_loop().create_future()
            self._pending[request_id] = future
        return future

    async def ready(self, request_id: str) -> None:
        """Wait for the request record; a finished or missing future is a no-op."""
        future = self._pending.get(request_id)
        if future is not None and not future.done():
            await future

    def settle(self, request_id: str) -> None:
        """Release a response/failure waiter even when the request ingest failed."""
        future = self._pending.pop(request_id, None)
        if future is not None and not future.done():
            future.set_result(None)

    def note_failure(self) -> None:
        """Count a synchronous callback failure the same way a task failure is."""
        self.failures += 1

    def cancel(self) -> None:
        for task in list(self._tasks):
            task.cancel()

    async def close(self) -> None:
        self.cancel()
        tasks = list(self._tasks)
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._tasks.clear()
        self._pending.clear()

    async def drain(self) -> None:
        while self._tasks:
            await asyncio.gather(*list(self._tasks), return_exceptions=True)

    @property
    def pending(self) -> int:
        return len(self._tasks)

    def _done(self, task: asyncio.Task[None]) -> None:
        self._tasks.discard(task)
        if task.cancelled():
            return
        if task.exception() is not None:
            self.failures += 1


__all__ = ["TaskScope"]
