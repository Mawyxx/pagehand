"""M5-D0 — download lifecycle FSM and save-error mapping (T-1031).

Frozen lock: design/TDD-LOCK-DOWNLOADS.md section D + ARCH-DOWNLOADS §3.
The expected transition table is written out literally: it is the oracle, not a
mirror of the implementation.
"""

from __future__ import annotations

import pytest

from pagehand.domain.download_state import (
    EVENT_STATES,
    DownloadEvent,
    DownloadState,
    advance,
    is_fileless,
    is_savable,
    is_terminal,
    owns_bytes,
    save_error_for,
)
from pagehand.domain.errors import ErrorCode, PageHandError

# The frozen graph from ARCH-DOWNLOADS §3: 13 state→event edges plus the entry
# edge (record creation → observed, not reachable through `advance`).
EXPECTED_EDGES: dict[tuple[DownloadState, DownloadEvent], DownloadState] = {
    (DownloadState.OBSERVED, DownloadEvent.START): DownloadState.IN_PROGRESS,
    (DownloadState.OBSERVED, DownloadEvent.BLOCK): DownloadState.BLOCKED,
    (DownloadState.OBSERVED, DownloadEvent.ABORT): DownloadState.CANCELED,
    (DownloadState.IN_PROGRESS, DownloadEvent.COMPLETE): DownloadState.COMPLETED,
    (DownloadState.IN_PROGRESS, DownloadEvent.FAIL): DownloadState.FAILED,
    (DownloadState.IN_PROGRESS, DownloadEvent.BLOCK): DownloadState.BLOCKED,
    (DownloadState.IN_PROGRESS, DownloadEvent.ABORT): DownloadState.CANCELED,
    (DownloadState.COMPLETED, DownloadEvent.CLAIM_SAVE): DownloadState.SAVING,
    (DownloadState.COMPLETED, DownloadEvent.DISCARD): DownloadState.DISCARDED,
    (DownloadState.SAVING, DownloadEvent.SAVED): DownloadState.SAVED,
    (DownloadState.SAVING, DownloadEvent.SAVE_FAILED): DownloadState.COMPLETED,
    (DownloadState.SAVED, DownloadEvent.DELETE): DownloadState.DELETED,
    (DownloadState.SAVED, DownloadEvent.EXPIRE): DownloadState.EXPIRED,
}

# The first edge never happens "from" a state: observe creates the record.
ENTRY_EVENT = DownloadEvent.OBSERVE
ENTRY_STATE = DownloadState.OBSERVED


def test_enums_match_the_frozen_vocabulary() -> None:
    assert {state.value for state in DownloadState} == {
        "observed",
        "in_progress",
        "completed",
        "blocked",
        "failed",
        "canceled",
        "saving",
        "saved",
        "deleted",
        "expired",
        "discarded",
    }
    assert {event.value for event in DownloadEvent} == {
        "observe",
        "start",
        "complete",
        "fail",
        "block",
        "abort",
        "claim_save",
        "saved",
        "save_failed",
        "discard",
        "delete",
        "expire",
    }


def test_every_legal_edge_advances_and_every_illegal_pair_is_refused() -> None:
    legal = 0
    illegal = 0
    for state in DownloadState:
        for event in DownloadEvent:
            target = EXPECTED_EDGES.get((state, event))
            if target is not None:
                legal += 1
                assert advance(state, event) is target
                continue
            illegal += 1
            with pytest.raises(PageHandError) as raised:
                advance(state, event)
            error = raised.value
            assert error.code is ErrorCode.DOWNLOAD_NOT_READY
            assert error.details == {"from": state.value, "event": event.value}
            assert error.retryable is False
    assert legal == 13
    assert illegal == len(DownloadState) * len(DownloadEvent) - legal
    # The entry edge creates the record; it is not a state→event transition.
    assert ENTRY_EVENT is DownloadEvent.OBSERVE
    assert ENTRY_STATE is DownloadState.OBSERVED
    assert [edge for edge in EXPECTED_EDGES if edge[1] is ENTRY_EVENT] == []


def test_terminal_reentry_is_refused() -> None:
    reentry = [
        (DownloadState.SAVED, DownloadEvent.CLAIM_SAVE),
        (DownloadState.SAVED, DownloadEvent.SAVED),
        (DownloadState.SAVED, DownloadEvent.SAVE_FAILED),
        (DownloadState.DELETED, DownloadEvent.DELETE),
        (DownloadState.DELETED, DownloadEvent.EXPIRE),
        (DownloadState.EXPIRED, DownloadEvent.EXPIRE),
        (DownloadState.EXPIRED, DownloadEvent.DELETE),
        (DownloadState.DISCARDED, DownloadEvent.DISCARD),
        (DownloadState.DISCARDED, DownloadEvent.DELETE),
        (DownloadState.BLOCKED, DownloadEvent.BLOCK),
        (DownloadState.FAILED, DownloadEvent.FAIL),
        (DownloadState.CANCELED, DownloadEvent.ABORT),
        (DownloadState.SAVING, DownloadEvent.CLAIM_SAVE),
        (DownloadState.OBSERVED, DownloadEvent.OBSERVE),
    ]
    for state, event in reentry:
        with pytest.raises(PageHandError) as raised:
            advance(state, event)
        assert raised.value.code is ErrorCode.DOWNLOAD_NOT_READY
        assert raised.value.details == {"from": state.value, "event": event.value}


def test_predicates_are_exact() -> None:
    assert {state for state in DownloadState if owns_bytes(state)} == {
        DownloadState.IN_PROGRESS,
        DownloadState.COMPLETED,
        DownloadState.SAVING,
        DownloadState.SAVED,
    }
    assert {state for state in DownloadState if is_fileless(state)} == {
        DownloadState.BLOCKED,
        DownloadState.FAILED,
        DownloadState.CANCELED,
        DownloadState.DISCARDED,
        DownloadState.DELETED,
        DownloadState.EXPIRED,
    }
    assert {state for state in DownloadState if is_savable(state)} == {
        DownloadState.COMPLETED,
        DownloadState.SAVED,
    }
    # A terminal state has no outgoing edge; derived from the frozen table.
    outgoing = {from_state for from_state, _ in EXPECTED_EDGES}
    assert {state for state in DownloadState if is_terminal(state)} == set(DownloadState) - outgoing
    assert not is_terminal(DownloadState.SAVED)
    assert owns_bytes(DownloadState.SAVED) and not is_fileless(DownloadState.SAVED)
    for state in (
        DownloadState.BLOCKED,
        DownloadState.FAILED,
        DownloadState.CANCELED,
    ):
        assert is_fileless(state)
        assert not owns_bytes(state)
        assert not is_savable(state)


def test_event_states_exact() -> None:
    expected = frozenset(
        {
            DownloadState.COMPLETED,
            DownloadState.SAVED,
            DownloadState.FAILED,
            DownloadState.BLOCKED,
            DownloadState.CANCELED,
            DownloadState.DELETED,
            DownloadState.EXPIRED,
            DownloadState.DISCARDED,
        }
    )
    assert expected == EVENT_STATES
    assert all(isinstance(state, DownloadState) for state in EVENT_STATES)


def test_t_1031_save_error_for_every_state_and_reason() -> None:
    expected: dict[tuple[DownloadState, str], ErrorCode] = {
        (DownloadState.BLOCKED, "size_limit"): ErrorCode.DOWNLOAD_TOO_LARGE,
        (DownloadState.BLOCKED, "file_limit"): ErrorCode.DOWNLOAD_LIMIT,
        (DownloadState.BLOCKED, "quota_limit"): ErrorCode.DOWNLOAD_LIMIT,
        (DownloadState.BLOCKED, "engine_error"): ErrorCode.DOWNLOAD_NOT_READY,
        (DownloadState.FAILED, "engine_error"): ErrorCode.DOWNLOAD_NOT_READY,
        (DownloadState.CANCELED, "page_closed"): ErrorCode.DOWNLOAD_NOT_READY,
        (DownloadState.OBSERVED, "body_pending"): ErrorCode.DOWNLOAD_NOT_READY,
        (DownloadState.IN_PROGRESS, "body_pending"): ErrorCode.DOWNLOAD_NOT_READY,
        (DownloadState.SAVING, "claim_held"): ErrorCode.DOWNLOAD_NOT_READY,
        (DownloadState.DELETED, "gone"): ErrorCode.DOWNLOAD_NOT_FOUND,
        (DownloadState.EXPIRED, "retention"): ErrorCode.DOWNLOAD_NOT_FOUND,
        (DownloadState.DISCARDED, "session_closed"): ErrorCode.DOWNLOAD_NOT_FOUND,
        # Defensive default: the save path gates on is_savable first, so these
        # two are unreachable; the mapping still names a state-gate error.
        (DownloadState.COMPLETED, "not_reached"): ErrorCode.DOWNLOAD_NOT_READY,
        (DownloadState.SAVED, "not_reached"): ErrorCode.DOWNLOAD_NOT_READY,
    }
    for (state, reason), code in expected.items():
        assert save_error_for(state, reason) is code

    allowed = {
        ErrorCode.DOWNLOAD_TOO_LARGE,
        ErrorCode.DOWNLOAD_LIMIT,
        ErrorCode.DOWNLOAD_NOT_FOUND,
        ErrorCode.DOWNLOAD_NOT_READY,
    }
    reasons = ("size_limit", "file_limit", "quota_limit", "engine_error", "")
    for state in DownloadState:
        for reason in reasons:
            assert save_error_for(state, reason) in allowed


def test_download_error_variants_exist_and_never_retry_automatically() -> None:
    expected = {
        "DOWNLOAD_BLOCKED",
        "DOWNLOAD_NOT_FOUND",
        "DOWNLOAD_NOT_READY",
        "DOWNLOAD_TOO_LARGE",
        "DOWNLOAD_LIMIT",
        "DOWNLOAD_FAILED",
        "DOWNLOAD_SAVE_FAILED",
        "DOWNLOAD_PATH_INVALID",
    }
    present = {code.value for code in ErrorCode if code.value.startswith("DOWNLOAD_")}
    assert present == expected
    for value in expected:
        code = ErrorCode(value)
        error = PageHandError(code, "probe")
        assert error.retryable is False, f"{value} must not be retried automatically"
