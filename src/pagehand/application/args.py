"""Strict argument helpers for application services (one owner, A39)."""

from __future__ import annotations

from collections.abc import Mapping

from pagehand.domain.errors import ErrorCode, PageHandError


def required_str(args: Mapping[str, object], key: str) -> str:
    value = args.get(key)
    if not isinstance(value, str) or not value:
        raise PageHandError(
            ErrorCode.TOOL_ACTION_INVALID,
            f"missing required string: {key}",
            details={"param": key},
        )
    return value


def optional_str(args: Mapping[str, object], key: str) -> str | None:
    value = args.get(key)
    return value if isinstance(value, str) and value else None


def optional_int(args: Mapping[str, object], key: str) -> int | None:
    value = args.get(key)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise PageHandError(
            ErrorCode.TOOL_ACTION_INVALID,
            f"{key} must be an integer",
            details={"param": key},
        )
    return value
