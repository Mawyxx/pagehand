"""Download delete — explicit single-id and profile-scoped ``all=true`` removal.

Why one owner: delete is the only operation that removes durable bytes, it must
stay idempotent (a second call never unlinks again), and ``all=true`` is scoped to
the *profile* while ids are scoped to the session (AC-DL-06/07). The store does
the filesystem work; this module owns the record transitions, the single bulk
audit row and the waiter settlement, and it works even when the policy is
disabled (cleanup is always allowed).
"""

from __future__ import annotations

from pagehand.application.download_audit import DownloadAudit
from pagehand.application.download_session import (
    FILELESS_NOOP,
    DownloadTransitions,
    SessionDownloads,
    download_not_found,
)
from pagehand.application.download_views import delete_view
from pagehand.application.session import Session
from pagehand.domain.download_state import DownloadEvent, DownloadState, advance
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.ports.downloads import DeletedDownload, DownloadStore


class DownloadDeleter:
    """The single remover of published download bytes."""

    def __init__(
        self,
        *,
        store: DownloadStore,
        transitions: DownloadTransitions,
        audit: DownloadAudit,
    ) -> None:
        self._store = store
        self._transitions = transitions
        self._audit = audit

    def delete(
        self, session: Session, state: SessionDownloads, download_id: str
    ) -> dict[str, object]:
        record = state.ledger.get(download_id)
        if record is None:
            raise download_not_found(download_id)
        if record.state is DownloadState.SAVED:
            if not record.filename:
                raise download_not_found(download_id)
            deleted = self._store.delete(state.profile_key, session.session_id, record.filename)
            self._transitions.move(session, state, record, DownloadEvent.DELETE)
            record.path = None
            return delete_view(download_id, deleted)
        if record.state in FILELESS_NOOP or record.state in {
            DownloadState.DELETED,
            DownloadState.EXPIRED,
        }:
            return delete_view(
                download_id,
                DeletedDownload(deleted=0, bytes_freed=0, already_deleted=True),
            )
        raise PageHandError(
            ErrorCode.DOWNLOAD_NOT_READY,
            "download is not saved yet; there is nothing to delete",
            details={"download_id": download_id, "state": record.state.value},
        )

    def delete_all(self, session: Session, state: SessionDownloads) -> dict[str, object]:
        """One profile-wide removal, one audit row, one event per gone saved record.

        A bounded pass may leave live files behind (``truncated``/``remaining``);
        only a record whose published path is actually gone becomes ``deleted``, so
        a truncated call never fabricates a delete and a stale saved path cannot
        linger in the current ledger. Sibling live sessions of one profile are
        impossible (``PROFILE_BUSY``), so this ledger is the only one that can name
        a saved path under the profile key.
        """
        deleted = self._store.delete_all(state.profile_key)
        moved = 0
        for record in state.ledger.all():
            if record.state is not DownloadState.SAVED:
                continue
            if self._still_published(record.path):
                continue
            record.state = advance(record.state, DownloadEvent.DELETE)
            record.path = None
            record.reason = None
            state.ledger.settle(record)
            self._audit.notify(
                session,
                download_id=record.download_id,
                state=record.state,
                bytes=record.bytes,
                suggested_filename=record.suggested_filename,
            )
            state.waiters.settle(record)
            moved += 1
        if deleted.deleted or deleted.bytes_freed or moved:
            self._audit.note(
                session.session_id,
                download_id="all",
                state=DownloadState.DELETED,
                bytes=deleted.bytes_freed,
                count=deleted.deleted,
            )
        return delete_view(None, deleted)

    def _still_published(self, path: str | None) -> bool:
        """True only for a real regular leaf still inside the jail; no trust in ids."""
        if path is None:
            return False
        probe = self._store.probe(path)
        return probe.exists and probe.regular and not probe.symlink


__all__ = ["DownloadDeleter"]
