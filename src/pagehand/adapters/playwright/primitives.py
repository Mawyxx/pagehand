"""Small Playwright primitives shared by the adapter (no page logic)."""

from __future__ import annotations

from typing import Any

from pagehand.domain.readiness import WaitKind, WaitPolicy


def wait_until(policy: WaitPolicy) -> str:
    if policy.kind is WaitKind.DOMCONTENTLOADED:
        return "domcontentloaded"
    if policy.kind is WaitKind.LOAD:
        return "load"
    if policy.kind is WaitKind.NETWORKIDLE:
        return "networkidle"
    return "load"


def frame_url(frame: Any) -> str:
    return str(getattr(frame, "url", "") or "")


def frame_name(frame: Any) -> str:
    return str(getattr(frame, "name", "") or "")


def retry_after_header(response: Any) -> str | None:
    """Read the raw ``Retry-After`` value; a missing/non-dict header is ``None``."""
    if response is None:
        return None
    headers = getattr(response, "headers", None)
    if not isinstance(headers, dict):
        return None
    value = headers.get("retry-after")
    if isinstance(value, str) and value.strip():
        return value.strip()[:64]
    if isinstance(value, int) and not isinstance(value, bool):
        return str(value)
    return None
