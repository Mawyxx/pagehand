"""Shared, fail-closed schema primitives (no I/O, no defaults hidden)."""

from __future__ import annotations

import re
from typing import Literal, cast, overload

from pagehand.domain.errors import ErrorCode, PageHandError

NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_-]{0,63}$")


def invalid(message: str, **details: object) -> PageHandError:
    return PageHandError(ErrorCode.SCHEMA_INVALID, message, details=details)


def mapping(value: object, label: str) -> dict[str, object]:
    if not isinstance(value, dict):
        raise invalid(f"{label} must be an object")
    return cast("dict[str, object]", value)


def reject_unknown(raw: dict[str, object], allowed: frozenset[str], label: str) -> None:
    unknown = sorted(set(raw) - allowed)
    if unknown:
        raise invalid(f"{label} has unknown keys", keys=unknown, allowed=sorted(allowed))


def text(value: object, label: str, *, limit: int, required: bool = False) -> str | None:
    if value is None or value == "":
        if required:
            raise invalid(f"{label} is required")
        return None
    if not isinstance(value, str):
        raise invalid(f"{label} must be a string")
    if len(value) > limit:
        raise invalid(f"{label} is too long", limit=limit, actual=len(value))
    return value


def selector(value: object, label: str, *, required: bool) -> str | None:
    resolved = text(value, label, limit=512, required=required)
    if resolved is None:
        return None
    lowered = resolved.lower()
    if "javascript:" in lowered or "function(" in lowered or "<script" in lowered:
        raise invalid(f"{label} must be a CSS selector", selector=resolved)
    if resolved.lstrip().startswith("//") or "xpath=" in lowered:
        raise invalid(f"{label} must be CSS, not XPath", selector=resolved)
    return resolved


def boolean(raw: dict[str, object], key: str, default: bool) -> bool:
    value = raw.get(key)
    if value is None:
        return default
    if not isinstance(value, bool):
        raise invalid(f"{key} must be a boolean")
    return value


def enum(value: object, key: str, allowed: tuple[str, ...], default: str) -> str:
    if value is None:
        return default
    if not isinstance(value, str) or value not in allowed:
        raise invalid(f"{key} is not allowed", key=key, allowed=list(allowed))
    return value


@overload
def identifier(value: object, label: str, *, required: Literal[True]) -> str: ...


@overload
def identifier(value: object, label: str, *, required: Literal[False]) -> str | None: ...


def identifier(value: object, label: str, *, required: bool) -> str | None:
    token = text(value, label, limit=64, required=required)
    if token is None:
        return None
    if not NAME.match(token):
        raise invalid(f"{label} must be a snake/kebab identifier", value=token)
    return token


def optional_policy(value: object, allowed: tuple[str, ...]) -> str | None:
    if value is None:
        return None
    return enum(value, "policy", allowed, "error")
