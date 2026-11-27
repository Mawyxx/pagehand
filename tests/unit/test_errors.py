"""T-007 error taxonomy: named codes, retryability, one mapper."""

from __future__ import annotations

from pagehand.domain.errors import ErrorCode, PageHandError, error_envelope, map_exception


def test_pagehand_error_envelope_has_code_and_retryability() -> None:
    error = PageHandError(ErrorCode.PAGE_NOT_READY, "not ready", details={"url": "x"})
    envelope = error_envelope(error)
    assert envelope["ok"] is False
    payload = envelope["error"]
    assert isinstance(payload, dict)
    assert payload["code"] == "PAGE_NOT_READY"
    assert payload["retryable"] is True
    assert payload["details"] == {"url": "x"}


def test_non_retryable_error_is_explicit() -> None:
    error = PageHandError(ErrorCode.SESSION_NOT_FOUND, "missing")
    assert error.retryable is False


def test_hint_and_suggested_tool_are_serialized() -> None:
    error = PageHandError(
        ErrorCode.WAIT_TIMEOUT,
        "slow",
        hint="call page_wait_for",
        suggested_tool="page_wait_for",
    )
    payload = error.to_dict()
    assert payload["hint"] == "call page_wait_for"
    assert payload["suggested_tool"] == "page_wait_for"


def test_timeout_maps_to_action_timeout() -> None:
    mapped = map_exception(TimeoutError())
    assert mapped.code is ErrorCode.ACTION_TIMEOUT
    assert mapped.retryable is True


def test_destroyed_context_maps_and_retries() -> None:
    mapped = map_exception(RuntimeError("Execution context was destroyed"))
    assert mapped.code is ErrorCode.EXECUTION_CONTEXT_DESTROYED
    assert mapped.retryable is True


def test_unknown_exception_is_internal_and_not_swallowed() -> None:
    mapped = map_exception(ValueError("boom"))
    assert mapped.code is ErrorCode.INTERNAL_ERROR
    assert mapped.retryable is False


def test_pagehand_error_is_returned_unchanged() -> None:
    original = PageHandError(ErrorCode.WAIT_TIMEOUT, "slow")
    assert map_exception(original) is original


def test_closed_browser_maps_to_browser_crashed() -> None:
    mapped = map_exception(RuntimeError("Target page, context or browser has been closed"))
    assert mapped.code is ErrorCode.BROWSER_CRASHED


def test_navigation_error_maps_to_page_navigation_failed() -> None:
    mapped = map_exception(RuntimeError("net::ERR_CONNECTION_REFUSED"))
    assert mapped.code is ErrorCode.PAGE_NAVIGATION_FAILED
