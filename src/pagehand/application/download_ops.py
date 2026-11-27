"""Download save — the one pipeline that publishes a completed record.

Why one owner: ``download_save`` is the only operation that writes durable bytes,
and it must never hold the session lock across the engine copy (A14/T-1043). The
sequence is fixed: admit (enabled → record → savable → name → quota) → claim
``saving`` under the lock → ``save_as`` outside it → publish/prove inside it →
state ``saved`` → delete the engine copy. A failed publish returns the record to
``completed`` and removes the temp/final leaf, so a retry is possible and no
half-file survives (T-1022/T-1041/T-1048).
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from pagehand.application.download_audit import DownloadAudit
from pagehand.application.download_session import (
    DownloadTransitions,
    SessionDownloads,
    download_not_found,
    save_refused,
)
from pagehand.application.download_views import SavedDownloadResult
from pagehand.application.secure_file import SecureFileGuard
from pagehand.application.session import Session
from pagehand.domain.download import DownloadPolicy, DownloadRecord
from pagehand.domain.download_name import caller_name_problem, sanitize_download_name
from pagehand.domain.download_state import DownloadEvent, DownloadState, advance
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.secure_file import FileKind
from pagehand.ports.downloads import (
    DownloadStore,
    DownloadTransfer,
    SavedDownload,
)


class DownloadWriter:
    """The single writer of published download bytes."""

    def __init__(
        self,
        *,
        store: DownloadStore,
        guard: SecureFileGuard,
        policy: DownloadPolicy,
        transitions: DownloadTransitions,
        audit: DownloadAudit,
    ) -> None:
        self._store = store
        self._guard = guard
        self._policy = policy
        self._transitions = transitions
        self._audit = audit

    async def save(
        self,
        session: Session,
        state: SessionDownloads,
        download_id: str,
        *,
        name: str | None,
        overwrite: bool,
    ) -> SavedDownloadResult:
        if not self._policy.enabled:
            # Deny before the lookup: no existence oracle while disabled (T-1053).
            raise PageHandError(
                ErrorCode.DOWNLOAD_BLOCKED,
                "downloads are disabled by policy",
                details={"enabled": False},
            )
        record = state.ledger.get(download_id)
        if record is None:
            raise download_not_found(download_id)
        if record.state is DownloadState.SAVED:
            return self._saved_again(session, state, record)
        temp, final_name, transfer = await self._admit(session, state, record, name, overwrite)
        final = Path(temp).parent / final_name
        try:
            await transfer.save_as(temp)
        except Exception as exc:  # the engine owns a copy; the record stays retryable
            self._store.discard(temp)
            self._restore_completed(
                session, record, ErrorCode.DOWNLOAD_FAILED.value, "engine_error"
            )
            raise PageHandError(
                ErrorCode.DOWNLOAD_FAILED,
                "the engine could not write the download body",
                details={"download_id": download_id, "state": record.state.value},
            ) from exc
        saved = await self._publish(session, state, record, temp, final, final_name, overwrite)
        await transfer.delete()  # outside the lock: the engine copy is not critical
        state.engine.pop(download_id, None)
        return SavedDownloadResult(
            download_id=download_id,
            saved=saved,
            mime=record.mime,
            mime_source=record.mime_source,
            already_saved=False,
        )

    async def _admit(
        self,
        session: Session,
        state: SessionDownloads,
        record: DownloadRecord,
        name: str | None,
        overwrite: bool,
    ) -> tuple[str, str, DownloadTransfer]:
        """One critical section: state gate → engine copy → name → quota → claim.

        The gate lives inside the lock, so it is the single atomic decision: a
        second save sees ``saving`` and is refused with the state error, never a
        partial file (T-1042). There is no ``await`` here, so the lock is never
        held across the engine copy (T-1043).
        """
        download_id = record.download_id
        async with state.lock:
            if record.state is not DownloadState.COMPLETED:
                raise save_refused(record)
            transfer = state.engine.get(download_id)
            if transfer is None:
                raise PageHandError(
                    ErrorCode.DOWNLOAD_FAILED,
                    "the download has no live engine copy",
                    details={"download_id": download_id, "state": record.state.value},
                )
            final_name = self._final_name(record, name)
            self._admit_quota(session, state, record)
            temp = self._store.temp_path(state.profile_key, session.session_id, download_id)
            final = Path(temp).parent / final_name
            if overwrite and str(final) in state.ledger.saved_paths(exclude_id=download_id):
                raise PageHandError(
                    ErrorCode.DOWNLOAD_PATH_INVALID,
                    "overwrite would replace another live saved download",
                    details={"reason": "overwrite_refused", "download_id": download_id},
                )
            record.state = advance(record.state, DownloadEvent.CLAIM_SAVE)
        return temp, final_name, transfer

    def _admit_quota(
        self, session: Session, state: SessionDownloads, record: DownloadRecord
    ) -> None:
        """Save admission counts published bytes plus this file (staging is about to go)."""
        usage = self._store.usage(state.profile_key, session.session_id)
        if usage.published_bytes + (record.bytes or 0) > self._policy.quota_bytes:
            raise PageHandError(
                ErrorCode.DOWNLOAD_LIMIT,
                "download quota would be exceeded by this save",
                details={
                    "used_bytes": usage.published_bytes,
                    "bytes": record.bytes or 0,
                    "quota_bytes": self._policy.quota_bytes,
                    "reason": "quota_limit",
                },
            )

    async def _publish(
        self,
        session: Session,
        state: SessionDownloads,
        record: DownloadRecord,
        temp: str,
        final: Path,
        final_name: str,
        overwrite: bool,
    ) -> SavedDownload:
        """Publish + independent prove inside the lock; never return an unproven path."""
        async with state.lock:
            try:
                saved = self._store.publish(
                    temp,
                    state.profile_key,
                    session.session_id,
                    final_name,
                    overwrite=overwrite,
                )
                proven = self._guard.prove(Path(saved.path), FileKind.FILE)
            except BaseException as exc:  # cleanup then re-raise: no half-published leaf
                self._store.discard(temp, str(final))
                code = (
                    exc.code.value
                    if isinstance(exc, PageHandError)
                    else ErrorCode.DOWNLOAD_SAVE_FAILED.value
                )
                self._restore_completed(session, record, code, "save_error")
                raise
            record.state = advance(record.state, DownloadEvent.SAVED)
            record.filename = saved.filename
            record.path = saved.path
            record.bytes = saved.bytes
            record.sha256 = saved.sha256
            record.reason = None
            state.ledger.settle(record)
            self._audit.transition(
                session,
                download_id=record.download_id,
                state=record.state,
                bytes=record.bytes,
                reason=None,
                suggested_filename=record.suggested_filename,
            )
            state.waiters.settle(record)
            return replace(saved, security=proven)

    def _restore_completed(
        self,
        session: Session,
        record: DownloadRecord,
        code: str,
        reason: str,
    ) -> None:
        """A failed publish is not a second completion: audit only, no event."""
        record.state = advance(record.state, DownloadEvent.SAVE_FAILED)
        record.reason = reason
        self._audit.note(
            session.session_id,
            download_id=record.download_id,
            state=record.state,
            bytes=record.bytes,
            reason=reason,
            result=code,
        )

    def _final_name(self, record: DownloadRecord, name: str | None) -> str:
        if name is not None:
            problem = caller_name_problem(name)
            if problem is not None:
                raise PageHandError(
                    ErrorCode.DOWNLOAD_PATH_INVALID,
                    "caller-supplied name is not a safe leaf",
                    details={"reason": problem},
                )
            return name
        return sanitize_download_name(record.suggested_filename, fallback_id=record.download_id)

    def _saved_again(
        self,
        session: Session,
        state: SessionDownloads,
        record: DownloadRecord,
    ) -> SavedDownloadResult:
        """Idempotent save: same facts, no second file and no second audit row."""
        probe = self._store.probe(record.path or "")
        if not record.path or not probe.exists or not probe.regular or probe.symlink:
            self._transitions.move(session, state, record, DownloadEvent.EXPIRE, reason="retention")
            record.path = None
            raise PageHandError(
                ErrorCode.DOWNLOAD_NOT_FOUND,
                "the published file disappeared; the record is expired",
                details={"download_id": record.download_id, "state": DownloadState.EXPIRED.value},
            )
        saved = SavedDownload(
            path=record.path,
            filename=record.filename or "",
            bytes=record.bytes if record.bytes is not None else (probe.bytes or 0),
            sha256=record.sha256 or "",
            security=self._guard.prove(Path(record.path), FileKind.FILE),
        )
        return SavedDownloadResult(
            download_id=record.download_id,
            saved=saved,
            mime=record.mime,
            mime_source=record.mime_source,
            already_saved=True,
        )


__all__ = ["DownloadWriter"]
