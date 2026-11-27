"""T-100…T-108 readiness gate."""

from __future__ import annotations

from dataclasses import replace

import pytest

from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.readiness import (
    NavigationEpoch,
    ReadinessLevel,
    WaitKind,
    WaitPolicy,
    ensure_settled,
    evaluate,
)


def epoch(**overrides: object) -> NavigationEpoch:
    base = NavigationEpoch(
        navigation_id="nav_1",
        url="https://example.com",
        final_url="https://example.com",
        ready_state="complete",
        body_ready=True,
        pending_requests=0,
        last_mutation_ms=0,
        last_network_ms=0,
    )
    return replace(base, **overrides)


def test_missing_body_is_attached_only() -> None:
    state = evaluate(epoch(body_ready=False), WaitPolicy.auto(), now_ms=1000)
    assert state.level is ReadinessLevel.ATTACHED
    assert state.stable is False


def test_settled_requires_loaded_network_quiet_and_dom_quiet() -> None:
    state = evaluate(epoch(), WaitPolicy.auto(), now_ms=1000)
    assert state.level is ReadinessLevel.SETTLED
    assert state.stable is True


def test_loading_page_is_not_settled() -> None:
    state = evaluate(epoch(ready_state="loading"), WaitPolicy.auto(), now_ms=1000)
    assert state.stable is False


def test_pending_requests_block_settle() -> None:
    state = evaluate(epoch(pending_requests=1), WaitPolicy.auto(), now_ms=1000)
    assert state.network_quiet is False
    assert state.stable is False


def test_load_policy_accepts_loaded() -> None:
    state = evaluate(
        epoch(last_mutation_ms=1000),
        WaitPolicy(kind=WaitKind.LOAD),
        now_ms=1000,
    )
    assert state.level is ReadinessLevel.LOADED


def test_write_requires_stable_page() -> None:
    state = evaluate(epoch(ready_state="loading"), WaitPolicy.auto(), now_ms=1000)
    with pytest.raises(PageHandError) as exc:
        ensure_settled(state, write=True)
    assert exc.value.code is ErrorCode.UNSTABLE_PAGE


def test_missing_body_raises_page_not_ready() -> None:
    state = evaluate(epoch(body_ready=False), WaitPolicy.auto(), now_ms=1000)
    with pytest.raises(PageHandError) as exc:
        ensure_settled(state)
    assert exc.value.code is ErrorCode.PAGE_NOT_READY
