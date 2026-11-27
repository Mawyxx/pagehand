"""Recording recovery bounds — the two numeric limits, validated once (ADR 0069).

The recovery window and the reported-id count are untrusted configuration
values: an invalid one is a named ``CONFIG_INVALID`` failure, never a silent
clamp (A42). Owner split out of ``domain/recording.py`` for the 300-line gate
(A11); the names are re-exported there for existing callers.
"""

from __future__ import annotations

from pagehand.domain.errors import ErrorCode, PageHandError


def check_scan_bytes(value: object) -> int:
    """The bounded recovery window; invalid values are named, never clamped."""
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise PageHandError(
            ErrorCode.CONFIG_INVALID,
            "recovery_scan_max_bytes must be a positive integer",
            details={"param": "recovery_scan_max_bytes", "min": 1},
        )
    return value


def check_ids_max(value: object) -> int:
    """The reported-id cap; invalid values are named, never clamped."""
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise PageHandError(
            ErrorCode.CONFIG_INVALID,
            "interrupted_ids_max must be a positive integer",
            details={"param": "interrupted_ids_max", "min": 1},
        )
    return value


__all__ = ["check_ids_max", "check_scan_bytes"]
