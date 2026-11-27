"""Synthetic seed-dependent flake — the negative control for the flaky detector (A27).

The file is deliberately not named ``test_*`` so an ordinary run never collects it. Only
``tests/unit/test_flaky_runner.py`` writes a temporary suite that imports this module,
and it pins ``seed_source: fixed`` with ``FLAKY_SEEDS`` inside the pool, so the detector
either catches the flake (mixed outcomes) or the runner test fails honestly.
"""

from __future__ import annotations

import os

from tests.support.seeded import seeded_clock, seeded_payload

FLAKY_SEEDS = frozenset({13})
EXPECTED_COUNT = 3


def probe_would_fail(seed: int) -> bool:
    """Deterministic, seed-dependent outcome: only the pinned seeds must fail."""
    payload = seeded_payload(seed=seed)
    clock = seeded_clock(seed=seed)
    drifted = payload["count"] != EXPECTED_COUNT or clock.tzinfo is None
    return seed in FLAKY_SEEDS or drifted


def probe_message(seed: int) -> str:
    """Failure text that names the seed, the process TZ and the generated payload."""
    payload = seeded_payload(seed=seed)
    tokens = payload["items"]
    first = tokens[0]["token"] if isinstance(tokens, list) and tokens else "none"
    return (
        f"seeded flake: seed={seed} tz={os.environ.get('TZ', '')} "
        f"count={payload['count']} token={first}"
    )
