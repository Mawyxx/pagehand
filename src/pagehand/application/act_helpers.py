"""Small input helpers for act execution."""

from __future__ import annotations

from pagehand.domain.actions import ActionSpec
from pagehand.domain.errors import ErrorCode, PageHandError


def required(value: str | None, name: str) -> str:
    if value is None or value == "":
        raise PageHandError(ErrorCode.TOOL_ACTION_INVALID, f"{name} is required")
    return value


def wait_condition(spec: ActionSpec) -> str:
    if spec.wait_for:
        return spec.wait_for
    if spec.value:
        return f"selector={spec.value}"
    if spec.ms is not None:
        return f"ms={spec.ms}"
    raise PageHandError(ErrorCode.TOOL_ACTION_INVALID, "wait condition required")
