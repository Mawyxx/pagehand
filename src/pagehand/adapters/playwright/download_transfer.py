"""``DownloadTransfer`` over one Playwright ``Download`` object.

Why a separate module: the bridge (listener + monitor lifecycle) and this thin
engine wrapper are two concerns, and the bridge file is at the A11 size limit.
Nothing here renames a file, writes the jail or decides policy (K1/A06/A35);
the wrapper only exposes the frozen port plus the two arrival facts the port has
no slot for.
"""

from __future__ import annotations

from typing import Any

_REASON_TOKENS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("canceled", ("cancel", "abort")),
    ("network_error", ("net::", "err_", "connection", "timeout", "socket", "reset", "dns")),
)


def failure_reason(value: str | None) -> str:
    """Map an engine failure text to a bounded reason class; never verbatim."""
    if not value:
        return "no_path"
    lowered = value.strip().lower()[:200]
    for reason, tokens in _REASON_TOKENS:
        if any(token in lowered for token in tokens):
            return reason
    return "engine_error"


class PlaywrightDownload:
    """``DownloadTransfer`` over one Playwright ``Download`` object.

    ``page_url``/``at_ms`` are the arrival facts the frozen port has no slot for;
    the application record needs both (ARCH-DOWNLOADS §7), so they travel on the
    adapter object and are read structurally, never through the port.
    """

    __slots__ = ("_download", "at_ms", "page_url", "suggested_filename", "url")

    def __init__(self, download: Any, *, page_url: str = "", at_ms: int = 0) -> None:
        self._download = download
        # Both engine facts are final once the event fired; read them once so the
        # adapter matches the frozen port's settable attributes.
        self.suggested_filename = str(getattr(download, "suggested_filename", "") or "")
        self.url = str(getattr(download, "url", "") or "")
        self.page_url = page_url
        self.at_ms = at_ms

    async def path(self) -> str | None:
        value = await self._download.path()
        return None if value is None else str(value)

    async def failure(self) -> str | None:
        value = await self._download.failure()
        return None if value is None else str(value)

    async def save_as(self, path: str) -> None:
        await self._download.save_as(path)

    async def delete(self) -> None:
        await self._download.delete()

    async def cancel(self) -> None:
        await self._download.cancel()


__all__ = ["PlaywrightDownload", "failure_reason"]
