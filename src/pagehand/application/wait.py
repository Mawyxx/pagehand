"""Server-side waits — no external sleeps."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any, Protocol, cast

from pagehand.application.network_wait import NetworkWait
from pagehand.application.session import Session
from pagehand.domain.bounds import Bounds
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.redact import redact_url
from pagehand.ports.clock import Clock, Sleeper


class DownloadWait(Protocol):
    """The download service seam; ``condition="download"`` delegates here."""

    async def wait(
        self,
        session: Session,
        *,
        download_id: str | None = None,
        download_state: Sequence[str] | str | None = None,
        since_seq: int | None = None,
        timeout_ms: int = 10_000,
    ) -> dict[str, Any]: ...


class WaitService:
    def __init__(
        self,
        clock: Clock,
        sleeper: Sleeper,
        bounds: Bounds | None = None,
        *,
        network: NetworkWait | None = None,
        downloads: DownloadWait | None = None,
    ) -> None:
        self._clock = clock
        self._sleeper = sleeper
        self._bounds = bounds or Bounds()
        self._network = network
        self._downloads = downloads

    def set_downloads(self, downloads: DownloadWait | None) -> None:
        """Wire the download service after the composition root built it."""
        self._downloads = downloads

    async def wait(
        self,
        session: Session,
        condition: str,
        timeout_ms: int = 10_000,
        *,
        filters: Mapping[str, object] | None = None,
        since_seq: int | None = None,
        quiet_ms: int | None = None,
    ) -> dict[str, Any]:
        self._bounds.check_timeout(timeout_ms)
        started = self._clock.monotonic_ms()
        payload: dict[str, Any] = {
            "condition": condition,
            "matched": True,
            "url": redact_url(session.page.url),
            "ready_state": "complete",
        }
        try:
            network = self._network
            if condition == "response":
                if network is None:
                    raise PageHandError(
                        ErrorCode.TOOL_ACTION_INVALID,
                        "response wait requires the network recorder",
                        details={"condition": condition},
                    )
                payload.update(
                    await network.wait_response(
                        session,
                        filters=_response_filters(filters, since_seq),
                        timeout_ms=timeout_ms,
                    )
                )
            elif condition == "network_idle" and network is not None:
                payload.update(
                    await network.wait_idle(
                        session,
                        quiet_ms=self._bounds.quiet_ms if quiet_ms is None else quiet_ms,
                        timeout_ms=timeout_ms,
                    )
                )
            elif condition == "download":
                payload = await self._wait_download(
                    session, filters=filters, since_seq=since_seq, timeout_ms=timeout_ms
                )
            else:
                await self._dispatch(session, condition, timeout_ms)
        except PageHandError as exc:
            if exc.code in {ErrorCode.ACTION_TIMEOUT, ErrorCode.WAIT_TIMEOUT}:
                details: dict[str, object] = dict(exc.details)
                details.setdefault("condition", condition)
                details.setdefault("timeout_ms", timeout_ms)
                if condition != "download":
                    details.setdefault("network_seq", session.network_seq)
                raise PageHandError(
                    ErrorCode.WAIT_TIMEOUT,
                    "wait timeout",
                    details=details,
                ) from exc
            raise
        payload["elapsed_ms"] = self._clock.monotonic_ms() - started
        return payload

    async def _wait_download(
        self,
        session: Session,
        *,
        filters: Mapping[str, object] | None,
        since_seq: int | None,
        timeout_ms: int,
    ) -> dict[str, Any]:
        """Delegate to the download owner; absent service is an invalid action."""
        downloads = self._downloads
        if downloads is None:
            raise PageHandError(
                ErrorCode.TOOL_ACTION_INVALID,
                "download wait requires the downloads service",
                details={"condition": "download"},
            )
        data = dict(filters or {})
        download_id = data.get("download_id")
        floor = since_seq if since_seq is not None else data.get("since_seq")
        return dict(
            await downloads.wait(
                session,
                download_id=download_id if isinstance(download_id, str) else None,
                download_state=cast("Sequence[str] | str | None", data.get("download_state")),
                since_seq=floor if isinstance(floor, int) and not isinstance(floor, bool) else None,
                timeout_ms=timeout_ms,
            )
        )

    async def _dispatch(self, session: Session, condition: str, timeout_ms: int) -> None:
        page = session.page
        if condition.startswith("selector="):
            await page.wait_for_selector(condition.split("=", 1)[1], timeout_ms)
        elif condition.startswith("text="):
            await page.wait_for_text(condition.split("=", 1)[1], timeout_ms)
        elif condition.startswith("url="):
            await page.wait_for_url(condition.split("=", 1)[1], timeout_ms)
        elif condition == "network_idle":
            await page.wait_for_network_idle(self._bounds.quiet_ms, timeout_ms)
        elif condition == "mutation":
            await page.wait_for_mutation(timeout_ms)
        elif condition.startswith("ready="):
            await self._wait_ready(session, condition.split("=", 1)[1], timeout_ms)
        elif condition.startswith("ms="):
            await self._sleeper.sleep_ms(self._ms_wait(condition, timeout_ms))
        else:
            raise PageHandError(
                ErrorCode.TOOL_ACTION_INVALID,
                "unknown wait condition",
                details={"condition": condition},
            )

    def _ms_wait(self, condition: str, timeout_ms: int) -> int:
        raw = condition.split("=", 1)[1]
        try:
            value = int(raw)
        except ValueError as exc:
            raise PageHandError(
                ErrorCode.TOOL_ACTION_INVALID,
                "ms= wait requires an integer",
                details={"condition": condition},
            ) from exc
        cap = min(timeout_ms, self._bounds.max_timeout_ms)
        if value < 0:
            raise PageHandError(
                ErrorCode.TOOL_ACTION_INVALID,
                "ms= wait must be non-negative",
                details={"condition": condition, "ms": value},
            )
        if value > cap:
            raise PageHandError(
                ErrorCode.LIMIT_EXCEEDED,
                "ms= wait exceeds the timeout budget",
                details={"condition": condition, "ms": value, "max_ms": cap},
            )
        return value

    async def _wait_ready(self, session: Session, target: str, timeout_ms: int) -> None:
        deadline = self._clock.monotonic_ms() + timeout_ms
        while self._clock.monotonic_ms() <= deadline:
            raw = cast(
                dict[str, Any],
                await session.page.evaluate("() => ({ready_state: document.readyState})"),
            )
            state = str(raw.get("ready_state", "loading"))
            if target == "load" and state == "complete":
                return
            if target == "complete" and state == "complete":
                return
            if target == "interactive" and state in {"interactive", "complete"}:
                return
            await self._sleeper.sleep_ms(50)
        raise PageHandError(
            ErrorCode.WAIT_TIMEOUT,
            "ready state not reached",
            details={"target": target, "timeout_ms": timeout_ms},
        )


def _response_filters(
    filters: Mapping[str, object] | None,
    since_seq: int | None,
) -> Mapping[str, object]:
    """The one journal filter vocabulary; the cursor is exclusive (T-889)."""
    data: dict[str, object] = dict(filters or {})
    if since_seq is not None:
        data["since_seq"] = since_seq
    return data
