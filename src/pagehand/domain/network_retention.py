"""Network retention planning — pure age/cap selection for disk artifacts (A63).

The adapters own the filesystem; this module owns the *decision*: which leaf
files are expired by age, which oldest leaves must go to satisfy a byte cap,
and how many bytes the plan actually removes. A plan never guesses: a caller
with an unreadable file skips it and the retention owner reports the residual.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from pagehand.domain.errors import ErrorCode, PageHandError

DAY_MS = 86_400_000


@dataclass(frozen=True, slots=True)
class FileFact:
    """One leaf as retention sees it: name, exact size and mtime."""

    name: str
    size: int
    modified_ms: int


@dataclass(frozen=True, slots=True)
class PurgePlan:
    """Deterministic removal plan; ``overflow`` is the cap, not the clock."""

    expired: tuple[str, ...]
    overflow: tuple[str, ...]
    removed_bytes: int
    remaining_bytes: int

    @property
    def removed(self) -> int:
        return len(self.expired) + len(self.overflow)

    @property
    def truncated(self) -> bool:
        return bool(self.overflow)


@dataclass(frozen=True, slots=True)
class PurgeReport:
    """What one adapter actually removed; ``truncated`` means a byte cap bit."""

    removed: int
    bytes: int
    truncated: bool = False


def check_retention_ms(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise PageHandError(
            ErrorCode.CONFIG_INVALID,
            "retention must be a non-negative integer of milliseconds",
            details={"param": "retention_ms", "min": 0},
        )
    return value


def check_max_bytes(value: object, *, name: str = "max_bytes") -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise PageHandError(
            ErrorCode.CONFIG_INVALID,
            f"{name} must be a non-negative integer",
            details={"param": name, "min": 0},
        )
    return value


def check_retention_days(value: object, *, cap_days: int) -> int:
    """Days are validated at the owner, never clamped silently (A42)."""
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise PageHandError(
            ErrorCode.CONFIG_INVALID,
            "retention_days must be a non-negative integer",
            details={"param": "retention_days", "min": 0, "max": cap_days},
        )
    if value > cap_days:
        raise PageHandError(
            ErrorCode.LIMIT_EXCEEDED,
            "retention_days exceeds the design cap",
            details={"param": "retention_days", "value": value, "max": cap_days},
        )
    return value


def retention_ms(days: int, *, cap_days: int) -> int:
    return check_retention_days(days, cap_days=cap_days) * DAY_MS


def plan_purge(
    files: Iterable[FileFact],
    *,
    now_ms: int,
    retention_ms: int,
    max_bytes: int | None,
    protect: frozenset[str] = frozenset(),
) -> PurgePlan:
    """Expire by age first, then shed the oldest survivors until the cap holds.

    ``protect`` names leaves that are currently being written; they are never
    removed by a background sweep because the writer still owns their handle.
    Protected bytes still count toward the cap, so the report cannot claim a
    budget it does not keep.
    """
    check_retention_ms(retention_ms)
    check_max_bytes(max_bytes)
    cutoff = now_ms - retention_ms
    facts = list(files)
    protected = [fact for fact in facts if fact.name in protect]
    candidates = [fact for fact in facts if fact.name not in protect]
    expired = tuple(fact.name for fact in candidates if fact.modified_ms <= cutoff)
    survivors = sorted(
        (fact for fact in candidates if fact.modified_ms > cutoff),
        key=lambda fact: (fact.modified_ms, fact.name),
    )
    removed_bytes = sum(fact.size for fact in candidates if fact.modified_ms <= cutoff)
    total = sum(fact.size for fact in survivors) + sum(fact.size for fact in protected)
    overflow: list[str] = []
    index = 0
    while max_bytes is not None and total > max_bytes and index < len(survivors):
        victim = survivors[index]
        overflow.append(victim.name)
        total -= victim.size
        removed_bytes += victim.size
        index += 1
    return PurgePlan(
        expired=expired,
        overflow=tuple(overflow),
        removed_bytes=removed_bytes,
        remaining_bytes=total,
    )


__all__ = [
    "DAY_MS",
    "FileFact",
    "PurgePlan",
    "PurgeReport",
    "check_max_bytes",
    "check_retention_days",
    "check_retention_ms",
    "plan_purge",
    "retention_ms",
]
