"""Explicit disk -> live reload (docs/STATE.md §4.3).

Why a separate module: the checkpoint service owns persistence and the idle
sweep; this is the one caller-approved reverse direction. It refuses a stale or
missing blob instead of silently keeping live state that the caller believed was
replaced.
"""

from __future__ import annotations

from pagehand.application.session import Session
from pagehand.application.state import StateService
from pagehand.domain.checkpoint import NO_CHECKPOINT_WARNING
from pagehand.domain.errors import ErrorCode, PageHandError


async def reload_state(
    state: StateService | None,
    session: Session,
    *,
    now_ms: int,
    navigate: bool = True,
) -> dict[str, object]:
    if state is None:
        raise PageHandError(
            ErrorCode.CHECKPOINT_FAILED,
            "state persistence is not configured",
            details={"session_id": session.session_id, "reason": "no_state_backend"},
        )
    loaded = state.load_trusted_checkpoint(session.profile_id, now_ms=now_ms)
    if loaded is None:
        raw = state.load_checkpoint(session.profile_id, now_ms=now_ms)
        if raw is not None:
            raise PageHandError(
                ErrorCode.AUTH_STALE,
                "profile state predates the current auth rotation; re-authenticate",
                details={
                    "profile_id": session.profile_id,
                    "blob_epoch": raw.checkpoint.auth_epoch,
                    "reauth_required": True,
                },
            )
        raise PageHandError(
            ErrorCode.CHECKPOINT_FAILED,
            "profile has no checkpoint to reload",
            details={"profile_id": session.profile_id},
        )
    if loaded.checkpoint.seq <= session.checkpoint_seq:
        return {
            "reloaded": False,
            "checkpoint_seq": session.checkpoint_seq,
            "reason": "already_current",
        }
    await state.restore(session, loaded.state, navigate=navigate)
    session.hydrated = True
    session.checkpoint_seq = loaded.checkpoint.seq
    session.last_checkpoint_ms = loaded.checkpoint.at_ms
    session.last_url = loaded.checkpoint.last_url
    session.tabs = loaded.checkpoint.tabs
    return {
        "reloaded": True,
        "checkpoint_seq": loaded.checkpoint.seq,
        "warnings": [NO_CHECKPOINT_WARNING],
    }


__all__ = ["reload_state"]
