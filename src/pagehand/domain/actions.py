"""Action DSL validation and batch semantics (pure domain).

Why: every field is validated before a dispatch claim exists. A click followed by
an invalid `wait_for` used to be reported as "not dispatched" (TOOL_ACTION_INVALID
is a pre-dispatch code) while the browser had already clicked; a retry then
duplicated the side effect. Field validation lives in `action_fields`; this module
owns the action shape and batch semantics (M2-FIX5, ADR 0041).
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import cast

from pagehand.domain.action_fields import (
    IDENTIFIER,
    KEY_NAME,
    check_keys,
    int_field,
    invalid,
    post_click_condition,
    str_field,
    values_field,
    wait_condition,
)
from pagehand.domain.bounds import Bounds
from pagehand.domain.errors import ErrorCode, PageHandError


class ActionType(StrEnum):
    CLICK = "click"
    FILL = "fill"
    TYPE = "type"
    PRESS = "press"
    SELECT = "select"
    CHECK = "check"
    UNCHECK = "uncheck"
    HOVER = "hover"
    SCROLL = "scroll"
    UPLOAD = "upload"
    DIALOG = "dialog"
    WAIT = "wait"
    NAVIGATE = "navigate"
    BACK = "back"
    FORWARD = "forward"
    RELOAD = "reload"


_WAIT_AWARE = frozenset({ActionType.CLICK})
_TARGETLESS = frozenset(
    {
        ActionType.PRESS,
        ActionType.SCROLL,
        ActionType.WAIT,
        ActionType.NAVIGATE,
        ActionType.BACK,
        ActionType.FORWARD,
        ActionType.RELOAD,
        ActionType.DIALOG,
    }
)


@dataclass(frozen=True, slots=True)
class ActionSpec:
    type: ActionType
    element_id: str | None = None
    ref: int | None = None
    snapshot_id: str | None = None
    value: str | None = None
    values: tuple[str, ...] = ()
    key: str | None = None
    url: str | None = None
    file_ref: str | None = None
    wait_for: str | None = None
    timeout_ms: int | None = None
    ms: int | None = None
    delta_y: int | None = None


def _wait_for(kind: ActionType, raw: dict[str, object], *, max_ms: int) -> str | None:
    """Allowlist the wait DSL: unsupported values fail before any claim."""
    value = str_field(raw, "wait_for")
    if value is None:
        return None
    text = value.strip()
    if not text:
        raise invalid("wait_for", "must not be empty")
    if kind is ActionType.WAIT:
        return wait_condition(text, max_ms=max_ms)
    if kind not in _WAIT_AWARE:
        raise invalid("wait_for", "is only supported for click and wait actions", type=kind.value)
    if text in {"navigation", "none"}:
        return text
    return post_click_condition(text, max_ms=max_ms)


def parse_action(raw: dict[str, object], *, bounds: Bounds | None = None) -> ActionSpec:
    limits = bounds or Bounds()
    check_keys(raw)
    action_type = raw.get("type")
    if not isinstance(action_type, str):
        raise PageHandError(ErrorCode.TOOL_ACTION_INVALID, "action.type is required")
    try:
        kind = ActionType(action_type)
    except ValueError as exc:
        raise PageHandError(
            ErrorCode.TOOL_ACTION_INVALID,
            "unknown action type",
            details={"type": action_type, "allowed": [item.value for item in ActionType]},
        ) from exc
    element_id = str_field(raw, "element_id", pattern=IDENTIFIER)
    ref = int_field(raw, "ref", low=0, high=limits.max_elements)
    if kind not in _TARGETLESS and element_id is None and ref is None:
        raise PageHandError(
            ErrorCode.TOOL_ACTION_INVALID,
            "action requires element_id or ref",
            details={"type": action_type},
        )
    value = str_field(raw, "value")
    if kind is ActionType.DIALOG and value not in {"accept", "dismiss"}:
        # Allowlist before the dispatch claim: the adapter never decides policy.
        raise invalid(
            "value",
            "must be accept or dismiss for a dialog action",
            allowed=["accept", "dismiss"],
        )
    return ActionSpec(
        type=kind,
        element_id=element_id,
        ref=ref,
        snapshot_id=str_field(raw, "snapshot_id", pattern=IDENTIFIER),
        value=value,
        values=values_field(raw),
        key=str_field(raw, "key", pattern=KEY_NAME),
        url=str_field(raw, "url"),
        file_ref=str_field(raw, "file_ref"),
        wait_for=_wait_for(kind, raw, max_ms=limits.max_timeout_ms),
        timeout_ms=int_field(raw, "timeout_ms", low=1, high=limits.max_timeout_ms),
        ms=int_field(raw, "ms", low=0, high=limits.max_timeout_ms),
        delta_y=int_field(
            raw, "delta_y", low=-limits.max_scroll_delta, high=limits.max_scroll_delta
        ),
    )


def parse_batch(
    actions: object,
    *,
    max_actions: int | None = None,
    bounds: Bounds | None = None,
) -> tuple[ActionSpec, ...]:
    if not isinstance(actions, list) or not actions:
        raise PageHandError(ErrorCode.TOOL_ACTION_INVALID, "actions must be a non-empty array")
    if max_actions is not None and len(actions) > max_actions:
        raise PageHandError(
            ErrorCode.LIMIT_EXCEEDED,
            "action batch exceeds the configured maximum",
            details={"actions": len(actions), "max_actions": max_actions},
        )
    result: list[ActionSpec] = []
    for item in actions:
        if not isinstance(item, dict):
            raise PageHandError(ErrorCode.TOOL_ACTION_INVALID, "action must be an object")
        result.append(parse_action(cast("dict[str, object]", item), bounds=bounds))
    return tuple(result)
