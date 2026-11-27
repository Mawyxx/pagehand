"""Download composition — the one place the jail, bridge and service are wired.

Why a separate module: `composition.py` stays under the size law and the download
slice has its own startup rules (ARCH-DOWNLOADS §6.1/§9): caps are validated as
`CONFIG_INVALID`, the resolved root is created with verified protection before
any session, the session layout/binder seams receive the `profile_key`-partitioned
adapter, the async close hook releases staging and waiters, and one startup sweep
removes orphan `.part`/staging leaves. Adapters are constructed only here (A35).
"""

from __future__ import annotations

from pathlib import Path

from pagehand.adapters.fs.download_jail import ensure_private_dirs
from pagehand.adapters.fs.downloads import FsDownloadStore
from pagehand.adapters.playwright.download_bridge import DownloadBridge
from pagehand.application.audit import AuditLog
from pagehand.application.download_audit import DownloadAudit
from pagehand.application.downloads import DownloadService
from pagehand.application.events import EventService
from pagehand.application.secure_file import SecureFileGuard
from pagehand.application.session import Session, SessionRegistry
from pagehand.config import (
    DOWNLOAD_MAX_BYTES_CAP,
    DOWNLOAD_MAX_FILES_CAP,
    DOWNLOAD_QUOTA_CAP,
    DOWNLOAD_RETENTION_MAX_MS,
    DOWNLOAD_STAGING_TTL_MAX_MS,
    HOUR_MS,
    Config,
)
from pagehand.domain.download import DownloadPolicy
from pagehand.domain.download_name import profile_key
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.interfaces.mcp.contract import tools_for
from pagehand.ports.clock import Clock
from pagehand.ports.downloads import DownloadScope
from pagehand.ports.ids import IdGenerator
from pagehand.ports.secure_file import SecureFile


def downloads_exposed(config: Config) -> bool:
    """Accept engine downloads only where page_capture is actually exposed."""
    return config.downloads_enabled and "page_capture" in tools_for(config.toolset.value)


def _invalid(field: str, value: object) -> PageHandError:
    """One startup refusal: the field and the rejected value, never a guess."""
    return PageHandError(
        ErrorCode.CONFIG_INVALID,
        "invalid download configuration",
        details={"field": field, "value": value},
    )


def _bounded(field: str, value: int, low: int, high: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise _invalid(field, value)
    return value


def _download_root(value: Path) -> Path:
    """Resolved jail root: non-empty, not a filesystem root and no ``..`` part."""
    text = str(value).strip()
    if not text:
        raise _invalid("download_root", text)
    if ".." in value.parts:
        raise _invalid("download_root", text)
    resolved = value.expanduser().resolve()
    if resolved == Path(resolved.anchor):
        raise _invalid("download_root", text)
    return resolved


def _policy(config: Config, root: Path) -> DownloadPolicy:
    """Validate every cap before constructing the store (A42/A46)."""
    max_bytes = _bounded("download_max_bytes", config.download_max_bytes, 1, DOWNLOAD_MAX_BYTES_CAP)
    max_files = _bounded("download_max_files", config.download_max_files, 1, DOWNLOAD_MAX_FILES_CAP)
    quota = _bounded("download_quota_bytes", config.download_quota_bytes, 1, DOWNLOAD_QUOTA_CAP)
    if quota < max_bytes:
        raise _invalid("download_quota_bytes", quota)
    retention = _bounded(
        "download_retention_ms", config.download_retention_ms, HOUR_MS, DOWNLOAD_RETENTION_MAX_MS
    )
    ttl = _bounded(
        "download_staging_ttl_ms",
        config.download_staging_ttl_ms,
        HOUR_MS,
        DOWNLOAD_STAGING_TTL_MAX_MS,
    )
    return DownloadPolicy(
        enabled=config.downloads_enabled,
        root=str(root),
        max_bytes=max_bytes,
        max_files=max_files,
        quota_bytes=quota,
        retention_ms=retention,
        staging_ttl_ms=ttl,
    )


def _wire_sessions(
    store: FsDownloadStore,
    service: DownloadService,
    sessions: SessionRegistry,
    clock: Clock,
    *,
    bind_enabled: bool,
) -> None:
    """Apply the jail partition key once; the session layer stays adapter-free (K1)."""

    def prepare(profile_id: str, session_id: str, epoch: int) -> str:
        return store.prepare_staging(profile_key(profile_id), session_id, epoch)

    def release(profile_id: str, session_id: str) -> None:
        store.release_staging(profile_key(profile_id), session_id)

    sessions.set_download_layout(prepare, release)

    async def bind(session: Session) -> None:
        attach = getattr(session.page, "bind_downloads", None)
        if not bind_enabled or not callable(attach):
            return
        scope = DownloadScope(
            session_id=session.session_id,
            profile_id=session.profile_id,
            profile_key=profile_key(session.profile_id),
        )
        await attach(DownloadBridge(service, clock, scope))

    sessions.set_download_binder(bind)
    sessions.add_async_close_hook(service.release)
    sessions.add_async_suspend_hook(service.suspend)


def _downloads(
    config: Config,
    sessions: SessionRegistry,
    clock: Clock,
    ids: IdGenerator,
    audit: AuditLog,
    events: EventService,
    *,
    secure: SecureFile,
) -> DownloadService:
    """Construct the jail/service and wire layout, binder, close hook and sweep."""
    root = _download_root(config.download_root)
    policy = _policy(config, root)
    ensure_private_dirs(secure, root, root)
    store = FsDownloadStore(
        root,
        max_bytes=policy.max_bytes,
        max_files=policy.max_files,
        quota_bytes=policy.quota_bytes,
        retention_ms=policy.retention_ms,
        staging_ttl_ms=policy.staging_ttl_ms,
        secure=secure,
    )
    service = DownloadService(
        store=store,
        ids=ids,
        clock=clock,
        guard=SecureFileGuard(secure),
        sessions=sessions,
        policy=policy,
        audit=DownloadAudit(audit, events),
    )
    _wire_sessions(store, service, sessions, clock, bind_enabled=downloads_exposed(config))
    # Startup sweep: an orphan .part or staging epoch never becomes a file.
    store.sweep(clock.now_ms())
    return service


__all__ = ["_downloads", "downloads_exposed"]
