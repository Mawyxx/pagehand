"""Download lifecycle — the single owner of download states and legal edges (B06).

Why: a download is a byte-owning resource with an irreversible publish step. If
any caller could assign ``state``, a save could run on bytes that are still
arriving, a deleted file could be resurrected, or a blocked download could be
"completed". The graph below is the only place a transition is decided; callers
invoke :func:`advance` and never write the state.

The graph is deliberately unreachable-in-reverse: there is no edge out of a
terminal state, and re-entering a terminal state (``saved + claim_save``,
``deleted + delete``, …) is refused with ``DOWNLOAD_NOT_READY``. Idempotent
*results* (a second save of a ``saved`` record, a second delete of a ``deleted``
record) are the application's concern; the FSM itself never fabricates a second
effect.
"""

from __future__ import annotations

from enum import StrEnum

from pagehand.domain.errors import ErrorCode, PageHandError


class DownloadState(StrEnum):
    OBSERVED = "observed"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    BLOCKED = "blocked"
    FAILED = "failed"
    CANCELED = "canceled"
    SAVING = "saving"
    SAVED = "saved"
    DELETED = "deleted"
    EXPIRED = "expired"
    DISCARDED = "discarded"


class DownloadEvent(StrEnum):
    OBSERVE = "observe"
    START = "start"
    COMPLETE = "complete"
    FAIL = "fail"
    BLOCK = "block"
    ABORT = "abort"
    CLAIM_SAVE = "claim_save"
    SAVED = "saved"
    SAVE_FAILED = "save_failed"
    DISCARD = "discard"
    DELETE = "delete"
    EXPIRE = "expire"


# Exactly 14 legal edges (ARCH-DOWNLOADS §3): 13 state→event edges below plus
# the entry edge ("— observe→observed"), which is record creation, not
# `advance(observed, observe)`. There is no `observed + observe` edge.
_TRANSITIONS: dict[DownloadState, dict[DownloadEvent, DownloadState]] = {
    DownloadState.OBSERVED: {
        DownloadEvent.START: DownloadState.IN_PROGRESS,
        DownloadEvent.BLOCK: DownloadState.BLOCKED,
        DownloadEvent.ABORT: DownloadState.CANCELED,
    },
    DownloadState.IN_PROGRESS: {
        DownloadEvent.COMPLETE: DownloadState.COMPLETED,
        DownloadEvent.FAIL: DownloadState.FAILED,
        DownloadEvent.BLOCK: DownloadState.BLOCKED,
        DownloadEvent.ABORT: DownloadState.CANCELED,
    },
    DownloadState.COMPLETED: {
        DownloadEvent.CLAIM_SAVE: DownloadState.SAVING,
        DownloadEvent.DISCARD: DownloadState.DISCARDED,
    },
    DownloadState.SAVING: {
        DownloadEvent.SAVED: DownloadState.SAVED,
        DownloadEvent.SAVE_FAILED: DownloadState.COMPLETED,
    },
    DownloadState.SAVED: {
        DownloadEvent.DELETE: DownloadState.DELETED,
        DownloadEvent.EXPIRE: DownloadState.EXPIRED,
    },
}

_OWNS_BYTES = frozenset(
    {
        DownloadState.IN_PROGRESS,
        DownloadState.COMPLETED,
        DownloadState.SAVING,
        DownloadState.SAVED,
    }
)
_FILELESS = frozenset(
    {
        DownloadState.BLOCKED,
        DownloadState.FAILED,
        DownloadState.CANCELED,
        DownloadState.DISCARDED,
        DownloadState.DELETED,
        DownloadState.EXPIRED,
    }
)
_SAVABLE = frozenset({DownloadState.COMPLETED, DownloadState.SAVED})

# States that settle a ``wait_for(download)`` waiter: one event per state.
EVENT_STATES: frozenset[DownloadState] = frozenset(
    {
        DownloadState.COMPLETED,
        DownloadState.SAVED,
        DownloadState.FAILED,
        DownloadState.BLOCKED,
        DownloadState.CANCELED,
        DownloadState.DELETED,
        DownloadState.EXPIRED,
        DownloadState.DISCARDED,
    }
)

# Blocked reasons that mean "the cap, not the file" (AC-DL-05).
_SIZE_REASON = "size_limit"
_LIMIT_REASONS = frozenset({"file_limit", "quota_limit"})


def advance(state: DownloadState, event: DownloadEvent) -> DownloadState:
    """Return the next state, or raise one named state-gate error."""
    target = _TRANSITIONS.get(state, {}).get(event)
    if target is None:
        raise PageHandError(
            ErrorCode.DOWNLOAD_NOT_READY,
            "download lifecycle does not allow this transition",
            details={"from": state.value, "event": event.value},
        )
    return target


def is_terminal(state: DownloadState) -> bool:
    """A state with no outgoing edge; no reverse transition is ever synthesized."""
    return not _TRANSITIONS.get(state)


def owns_bytes(state: DownloadState) -> bool:
    """The record is countable against ``max_files``/quota."""
    return state in _OWNS_BYTES


def is_fileless(state: DownloadState) -> bool:
    """The record is kept only in the bounded fileless ring."""
    return state in _FILELESS


def is_savable(state: DownloadState) -> bool:
    """``download_save`` may proceed (a second save is the idempotent branch)."""
    return state in _SAVABLE


def save_error_for(state: DownloadState, reason: str) -> ErrorCode:
    """Map a refused save to its one error class (T-1031).

    ``completed``/``saved`` are savable, so this mapping is never reached for
    them on the save path; the defensive default stays in the state-gate class
    rather than inventing a not-found or size failure.
    """
    normalized = reason.strip().lower()
    if state is DownloadState.BLOCKED:
        if normalized == _SIZE_REASON:
            return ErrorCode.DOWNLOAD_TOO_LARGE
        if normalized in _LIMIT_REASONS:
            return ErrorCode.DOWNLOAD_LIMIT
        return ErrorCode.DOWNLOAD_NOT_READY
    if state in {
        DownloadState.DELETED,
        DownloadState.EXPIRED,
        DownloadState.DISCARDED,
    }:
        return ErrorCode.DOWNLOAD_NOT_FOUND
    return ErrorCode.DOWNLOAD_NOT_READY
