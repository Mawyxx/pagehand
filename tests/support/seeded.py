"""Deterministic generated data for the flaky detector (A27) — oracles stay literal.

Every helper here produces *input data* from a seed. None of them decides what is
correct: a test must still assert a literal expectation on top of the generated value.
Replacing a literal assertion with a comparison against this module's own output would
weaken the oracle and is forbidden (A27/A34).
"""

from __future__ import annotations

import os
import random
from datetime import UTC, datetime, timedelta

DEFAULT_SEED = 0
SEED_ENV = "PAGEHAND_FLAKY_SEED"
CLOCK_EPOCH = datetime(2026, 1, 1, tzinfo=UTC)
CLOCK_SPAN_S = 86_400


def seed_from_env(name: str = SEED_ENV) -> int | None:
    """The detector's seed for this process, or ``None`` outside the detector."""
    raw = os.environ.get(name)
    return int(raw) if raw else None


def resolved_seed(seed: int | None = None) -> int:
    """Explicit seed wins; otherwise the detector's seed; otherwise ``DEFAULT_SEED``."""
    if seed is not None:
        return seed
    from_env = seed_from_env()
    return DEFAULT_SEED if from_env is None else from_env


def seeded_payload(seed: int | None = None, count: int = 3) -> dict[str, object]:
    """A reproducible data payload: ``count`` tokens derived from ``seed``."""
    if count < 0:
        raise ValueError("count must be >= 0")
    rng = random.Random(resolved_seed(seed))
    items = [
        {
            "index": index,
            "token": f"tok-{rng.randrange(16**6):06x}",
            "weight": rng.randrange(1, 9),
        }
        for index in range(count)
    ]
    return {"count": count, "items": items}


def seeded_clock(seed: int | None = None) -> datetime:
    """A reproducible UTC instant inside ``[CLOCK_EPOCH, CLOCK_EPOCH + 1 day)``."""
    rng = random.Random(resolved_seed(seed) ^ 0x5EED)
    return CLOCK_EPOCH + timedelta(seconds=rng.randrange(CLOCK_SPAN_S))


def shuffled_order[T](items: list[T], seed: int) -> list[T]:
    """Shuffle ``items`` in place with ``random.Random(seed)``; return the same list."""
    random.Random(seed).shuffle(items)
    return items
