"""Download ports — the browser transfer, the lifecycle sink and the jail store.

Why ports: a download is an outbound browser object plus an outbound filesystem
write. The application must own the sequence (observe → complete → save → delete)
and the policy, while the engine and the disk stay replaceable fakes in tests
(K1/A06/A35). Nothing here performs I/O; the DTOs are frozen facts the application
and the adapters exchange.

The store owns the quarantine jail: it is the only writer of published bytes and
its ``publish`` returns a :class:`SavedDownload` whose ``security`` is the *read
back* fact (ADR 0070), never a requested mode. A caller that receives a path from
``publish`` has a verified leaf; a caller that receives an exception has no path.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from pagehand.ports.secure_file import FileSecurity


@dataclass(frozen=True, slots=True)
class DownloadScope:
    """The session/profile partition every download call is scoped to."""

    session_id: str
    profile_id: str
    profile_key: str


@dataclass(frozen=True, slots=True)
class DownloadFacts:
    """Measured completion facts: exact bytes and the staging path to publish from."""

    bytes: int
    staging_path: str


@dataclass(frozen=True, slots=True)
class ObservedDecision:
    """The synchronous observe result: the allocated id and whether to monitor."""

    download_id: str
    monitor: bool


@dataclass(frozen=True, slots=True)
class SavedDownload:
    """One published leaf and the verified facts about it."""

    path: str
    filename: str
    bytes: int
    sha256: str
    security: FileSecurity


@dataclass(frozen=True, slots=True)
class FileProbe:
    """``lstat`` facts for a path; a symlink is named, never followed."""

    exists: bool
    regular: bool
    symlink: bool
    bytes: int | None


@dataclass(frozen=True, slots=True)
class DownloadUsage:
    """Disk-true usage for one profile/session: published and staging are disjoint."""

    published_files: int
    published_bytes: int
    staging_files: int
    staging_bytes: int


@dataclass(frozen=True, slots=True)
class DeletedDownload:
    """Delete result; a missing leaf is idempotent, not an error.

    ``truncated`` is true when the profile-wide pass stopped at the ``max_files``
    bound; ``remaining`` is then the exact count of published leaves left, so a
    second call can finish and the tool never claims a complete pass early.
    """

    deleted: int
    bytes_freed: int
    already_deleted: bool = False
    truncated: bool = False
    remaining: int | None = None


@dataclass(frozen=True, slots=True)
class SweepReport:
    """One bounded maintenance pass; ``truncated`` means more work remains."""

    removed: int
    expired: int
    staging_removed: int
    truncated: bool


class DownloadTransfer(Protocol):
    """One browser download object (Playwright ``Download`` behind the port)."""

    suggested_filename: str
    url: str

    async def path(self) -> str | None: ...

    async def failure(self) -> str | None: ...

    async def save_as(self, path: str) -> None: ...

    async def delete(self) -> None: ...

    async def cancel(self) -> None: ...


class DownloadSink(Protocol):
    """The application sink the bridge calls; observe is sync, the rest is awaited."""

    def on_observed(
        self,
        scope: DownloadScope,
        facts: DownloadFacts,
        transfer: DownloadTransfer,
    ) -> ObservedDecision: ...

    async def on_completed(
        self,
        scope: DownloadScope,
        download_id: str,
        facts: DownloadFacts,
        transfer: DownloadTransfer,
    ) -> None: ...

    async def on_failed(
        self,
        scope: DownloadScope,
        download_id: str,
        reason: str,
        transfer: DownloadTransfer,
    ) -> None: ...

    async def on_aborted(
        self,
        scope: DownloadScope,
        download_id: str,
        transfer: DownloadTransfer,
    ) -> None: ...


class DownloadStore(Protocol):
    """The jail writer: every path is resolved under the store root by the adapter."""

    def prepare_staging(self, profile_key: str, session_id: str, epoch: int) -> str: ...

    def release_staging(self, profile_key: str, session_id: str) -> None: ...

    def temp_path(self, profile_key: str, session_id: str, download_id: str) -> str: ...

    def publish(
        self,
        temp: str,
        profile_key: str,
        session_id: str,
        name: str,
        *,
        overwrite: bool = False,
    ) -> SavedDownload: ...

    def discard(self, *paths: str) -> None: ...

    def probe(self, path: str) -> FileProbe: ...

    def delete(self, profile_key: str, session_id: str, name: str) -> DeletedDownload: ...

    def delete_all(self, profile_key: str) -> DeletedDownload: ...

    def usage(self, profile_key: str, session_id: str) -> DownloadUsage: ...

    def sweep(self, now_ms: int) -> SweepReport: ...


__all__ = [
    "DeletedDownload",
    "DownloadFacts",
    "DownloadScope",
    "DownloadSink",
    "DownloadStore",
    "DownloadTransfer",
    "DownloadUsage",
    "FileProbe",
    "ObservedDecision",
    "SavedDownload",
    "SweepReport",
]
