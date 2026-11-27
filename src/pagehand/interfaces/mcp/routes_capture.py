"""Capture routes — ``page_capture`` and its four download actions.

Why a separate mixin: the capture surface is opt-in
(``PAGEHAND_TOOLSET=capture``) and each action owns a frozen argument set, so a
field that belongs to another action fails closed before any claim (T-1001).
Handlers only validate shape and call the application owner
(``DownloadService``); the projections live in ``application/download_views``
and no adapter, page or jail path is touched here (K1/K2, ADR 0072).
"""

from __future__ import annotations

from collections.abc import Mapping

from pagehand.application.session import Session
from pagehand.domain.download_name import MAX_LEAF_CHARS
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.interfaces.mcp.app_protocol import AppLike
from pagehand.interfaces.mcp.contract import (
    _invalid_action,
    _opt_bool,
    _opt_int,
    _opt_str,
    _reject_unknown,
    _str,
)

_CAPTURE_ACTIONS = ["downloads", "download_save", "download_delete", "download_policy"]
_CAPTURE_ARGS: dict[str, frozenset[str]] = {
    "downloads": frozenset({"action", "session_id", "state", "since_seq", "limit", "cursor"}),
    "download_save": frozenset({"action", "session_id", "download_id", "name", "overwrite"}),
    "download_delete": frozenset({"action", "session_id", "download_id", "all"}),
    "download_policy": frozenset({"action", "session_id"}),
}


def _strict(args: Mapping[str, object]) -> str:
    action = _str(args, "action")
    allowed = _CAPTURE_ARGS.get(action)
    if allowed is None:
        raise _invalid_action("page_capture", action, _CAPTURE_ACTIONS)
    _reject_unknown("page_capture", args, allowed)
    return action


def _caller_name(args: Mapping[str, object]) -> str | None:
    """Optional strict caller leaf; the 180-char schema cap precedes any path work."""
    value = args.get("name")
    if value is None:
        return None
    if not isinstance(value, str):
        raise PageHandError(
            ErrorCode.TOOL_ACTION_INVALID,
            "name must be a string",
            details={"param": "name"},
        )
    if len(value) > MAX_LEAF_CHARS:
        raise PageHandError(
            ErrorCode.SCHEMA_INVALID,
            "name exceeds the leaf limit",
            details={"param": "name", "max_chars": MAX_LEAF_CHARS, "length": len(value)},
        )
    return value or None


def _list_state(args: Mapping[str, object]) -> str | list[str] | tuple[str, ...] | None:
    """Shape-only check; the exact state enum belongs to the service owner (A39)."""
    value = args.get("state")
    if value is None or isinstance(value, str):
        return value
    if isinstance(value, list | tuple):
        return value
    raise PageHandError(
        ErrorCode.SCHEMA_INVALID,
        "state must be a string or a list of strings",
        details={"param": "state", "value": type(value).__name__},
    )


class ToolRoutesCapture:
    _app: AppLike

    async def _capture(self, args: Mapping[str, object]) -> dict[str, object]:
        action = _strict(args)
        session = self._app.sessions.get(_str(args, "session_id"))
        downloads = self._app.downloads
        if action == "downloads":
            return downloads.list(
                session,
                state=_list_state(args),
                since_seq=_opt_int(args, "since_seq"),
                limit=_opt_int(args, "limit"),
                cursor=_opt_str(args, "cursor"),
            )
        if action == "download_save":
            return await downloads.save(
                session,
                _str(args, "download_id"),
                name=_caller_name(args),
                overwrite=_opt_bool(args, "overwrite") is True,
            )
        if action == "download_delete":
            return self._delete_downloads(session, args)
        return downloads.policy(session)

    def _delete_downloads(self, session: Session, args: Mapping[str, object]) -> dict[str, object]:
        download_id = _opt_str(args, "download_id")
        wants_all = _opt_bool(args, "all") is True
        # Exactly one form: both or neither is a contract error, never a guess.
        if wants_all == (download_id is not None):
            raise PageHandError(
                ErrorCode.TOOL_ACTION_INVALID,
                "download_delete needs exactly one of download_id/all=true",
                details={
                    "tool": "page_capture",
                    "param": "download_id",
                    "action": "download_delete",
                    "allowed": ["download_id", "all"],
                },
            )
        return self._app.downloads.delete(session, download_id, all=wants_all)


__all__ = ["_CAPTURE_ACTIONS", "_CAPTURE_ARGS", "ToolRoutesCapture"]
