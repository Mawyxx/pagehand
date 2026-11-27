"""Action field parsers — type, length, allowlist and wait-budget validation.

Why: every DSL field must be rejected before a dispatch claim exists. A click
followed by an invalid `wait_for` used to be reported as "not dispatched" while
the browser had already clicked (M2-FIX5, ADR 0041). This module is pure and is
the single owner of field-shaped validation for `parse_action`.
"""

from __future__ import annotations

import re

from pagehand.domain.errors import ErrorCode, PageHandError

WAIT_CONDITION_LITERALS = frozenset({"network_idle", "mutation"})
WAIT_PREFIXES = ("selector=", "text=", "url=")
READY_TARGETS = frozenset({"load", "interactive", "complete"})
IDENTIFIER = re.compile(r"^[A-Za-z0-9_.:-]+$")
KEY_NAME = re.compile(r"^[A-Za-z0-9+_\- ]+$")
MAX_VALUES = 1_000
# ActionSpec owns exactly these keys. Anything else is rejected before a claim,
# so an unimplemented option can never be silently ignored (A18/A21/A41).
ACTION_KEYS = frozenset(
    {
        "type",
        "element_id",
        "ref",
        "snapshot_id",
        "value",
        "values",
        "key",
        "url",
        "file_ref",
        "wait_for",
        "timeout_ms",
        "ms",
        "delta_y",
    }
)
# Documented design but NOT implemented in M2: reject with the milestone so the
# caller is never promised a left-click that was asked to be a right-click.
RESERVED_KEYS = {
    "button": "reserved for M3",
    "count": "reserved for M3",
    "modifiers": "reserved for M3",
    "delay_ms": "reserved for M3",
    "delta_x": "reserved for M3",
    "to": "reserved for M3",
    "x": "reserved for M3",
    "y": "reserved for M3",
    "prompt_text": "reserved for M3; dialog prompt uses values[0]",
    "secret_ref": "reserved for M3",
    "secret_handle": "reserved for M3",
    "extract": "use page_extract(action=run)",
}
FIELD_LIMITS = {
    "element_id": 128,
    "snapshot_id": 128,
    "value": 100_000,
    "key": 64,
    "url": 8_192,
    "file_ref": 1_024,
    "wait_for": 8_192,
}


def invalid(name: str, reason: str, **details: object) -> PageHandError:
    return PageHandError(
        ErrorCode.TOOL_ACTION_INVALID,
        f"action.{name} {reason}",
        details={"param": name, **details},
    )


def check_keys(raw: dict[str, object]) -> None:
    """Reject reserved/unknown fields before a dispatch claim exists."""
    reserved = sorted(set(raw) & set(RESERVED_KEYS))
    if reserved:
        name = reserved[0]
        raise invalid(name, f"is not implemented in M2 ({RESERVED_KEYS[name]})")
    unknown = sorted(set(raw) - ACTION_KEYS - set(RESERVED_KEYS))
    if unknown:
        raise invalid(unknown[0], "is not a supported action field", allowed=sorted(ACTION_KEYS))


def str_field(
    raw: dict[str, object],
    name: str,
    *,
    pattern: re.Pattern[str] | None = None,
) -> str | None:
    """Type + length + optional allowlist. Absent/null stays absent."""
    if name not in raw or raw[name] is None:
        return None
    value = raw[name]
    if not isinstance(value, str):
        raise invalid(name, "must be a string", type=type(value).__name__)
    limit = FIELD_LIMITS[name]
    if len(value) > limit:
        raise PageHandError(
            ErrorCode.LIMIT_EXCEEDED,
            f"action.{name} is too long",
            details={"param": name, "length": len(value), "max": limit},
        )
    if pattern is not None and value and pattern.match(value) is None:
        raise invalid(name, "has an unsupported value")
    return value


def int_field(
    raw: dict[str, object],
    name: str,
    *,
    low: int,
    high: int,
) -> int | None:
    """Strict integer input: wrong type is invalid, range is a limit breach."""
    if name not in raw or raw[name] is None:
        return None
    value = raw[name]
    if not isinstance(value, int) or isinstance(value, bool):
        raise PageHandError(
            ErrorCode.TOOL_ACTION_INVALID,
            f"action.{name} must be an integer",
            details={"param": name, "type": type(value).__name__},
        )
    if value < low or value > high:
        raise PageHandError(
            ErrorCode.LIMIT_EXCEEDED,
            f"action.{name} is out of range",
            details={"param": name, "value": value, "min": low, "max": high},
        )
    return value


def values_field(raw: dict[str, object]) -> tuple[str, ...]:
    values = raw.get("values")
    if values is None:
        return ()
    if not isinstance(values, list):
        raise invalid("values", "must be an array")
    if len(values) > MAX_VALUES:
        raise PageHandError(
            ErrorCode.LIMIT_EXCEEDED,
            "action.values has too many entries",
            details={"param": "values", "count": len(values), "max": MAX_VALUES},
        )
    parsed: list[str] = []
    for item in values:
        if not isinstance(item, str):
            raise invalid("values", "must contain only strings", type=type(item).__name__)
        if len(item) > FIELD_LIMITS["value"]:
            raise PageHandError(
                ErrorCode.LIMIT_EXCEEDED,
                "action.values entry is too long",
                details={"param": "values", "length": len(item), "max": FIELD_LIMITS["value"]},
            )
        parsed.append(item)
    return tuple(parsed)


def _ms_condition(text: str, *, max_ms: int) -> None:
    raw = text[3:]
    try:
        value = int(raw)
    except ValueError as exc:
        raise invalid("wait_for", "ms= condition requires an integer") from exc
    if value < 0:
        raise invalid("wait_for", "ms= condition must be non-negative", value=value)
    if value > max_ms:
        raise PageHandError(
            ErrorCode.LIMIT_EXCEEDED,
            "action.wait_for ms= budget exceeds the limit",
            details={"param": "wait_for", "value": value, "max": max_ms},
        )


def _prefix_condition(text: str) -> str | None:
    for prefix in WAIT_PREFIXES:
        if text.startswith(prefix):
            if not text[len(prefix) :]:
                raise invalid("wait_for", f"{prefix} condition is empty")
            return text
    return None


def _ready_condition(text: str) -> str | None:
    if not text.startswith("ready="):
        return None
    if text[6:] not in READY_TARGETS:
        raise invalid("wait_for", "ready= target is unsupported", allowed=sorted(READY_TARGETS))
    return text


def wait_condition(text: str, *, max_ms: int) -> str:
    """A `wait` action accepts only wait-service conditions (no navigation/none)."""
    if text.startswith("ms="):
        _ms_condition(text, max_ms=max_ms)
        return text
    if text in WAIT_CONDITION_LITERALS:
        return text
    prefixed = _prefix_condition(text)
    if prefixed is not None:
        return prefixed
    ready = _ready_condition(text)
    if ready is not None:
        return ready
    raise invalid(
        "wait_for",
        "is not a supported wait condition",
        allowed=["network_idle", "mutation", "selector=", "text=", "url=", "ready=", "ms="],
    )


def post_click_condition(text: str, *, max_ms: int) -> str:
    """A click accepts navigation/none plus the wait-service conditions."""
    if text.startswith("ms="):
        _ms_condition(text, max_ms=max_ms)
        return text
    if text in WAIT_CONDITION_LITERALS:
        return text
    prefixed = _prefix_condition(text)
    if prefixed is not None:
        return prefixed
    ready = _ready_condition(text)
    if ready is not None:
        return ready
    raise invalid(
        "wait_for",
        "is not a supported post-click condition",
        allowed=[
            "navigation",
            "none",
            "network_idle",
            "mutation",
            "selector=",
            "text=",
            "url=",
            "ready=",
            "ms=",
        ],
    )
