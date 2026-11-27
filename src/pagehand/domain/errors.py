"""PageHand domain errors — the single owner of error codes and mapping."""

from __future__ import annotations

import asyncio
from enum import StrEnum


class ErrorCode(StrEnum):
    # lifecycle / safety
    BROWSER_UNAVAILABLE = "BROWSER_UNAVAILABLE"
    BROWSER_CRASHED = "BROWSER_CRASHED"
    BROWSER_DEGRADED = "BROWSER_DEGRADED"
    PAGE_NAVIGATION_FAILED = "PAGE_NAVIGATION_FAILED"
    PAGE_SNAPSHOT_FAILED = "PAGE_SNAPSHOT_FAILED"
    SESSION_NOT_FOUND = "SESSION_NOT_FOUND"
    SESSION_EXPIRED = "SESSION_EXPIRED"
    SESSION_BUSY = "SESSION_BUSY"
    PROFILE_NOT_FOUND = "PROFILE_NOT_FOUND"
    PROFILE_BUSY = "PROFILE_BUSY"
    CONFIG_INVALID = "CONFIG_INVALID"
    LIMIT_EXCEEDED = "LIMIT_EXCEEDED"
    POLICY_BLOCKED = "POLICY_BLOCKED"

    # navigation / readiness
    NAVIGATION_IN_PROGRESS = "NAVIGATION_IN_PROGRESS"
    EXECUTION_CONTEXT_DESTROYED = "EXECUTION_CONTEXT_DESTROYED"
    PAGE_NOT_READY = "PAGE_NOT_READY"
    TEXT_UNAVAILABLE = "TEXT_UNAVAILABLE"
    NAVIGATION_TIMEOUT = "NAVIGATION_TIMEOUT"
    NAVIGATION_NOT_OBSERVED = "NAVIGATION_NOT_OBSERVED"
    ACTION_TIMEOUT = "ACTION_TIMEOUT"
    ACTION_OUTCOME_UNKNOWN = "ACTION_OUTCOME_UNKNOWN"
    WAIT_TIMEOUT = "WAIT_TIMEOUT"
    TARGET_MISMATCH = "TARGET_MISMATCH"
    UNSTABLE_PAGE = "UNSTABLE_PAGE"
    CURSOR_INVALID = "CURSOR_INVALID"
    REVISION_EXPIRED = "REVISION_EXPIRED"

    # model / tools
    SNAPSHOT_STALE = "SNAPSHOT_STALE"
    SCHEMA_INVALID = "SCHEMA_INVALID"
    SCHEMA_NOT_FOUND = "SCHEMA_NOT_FOUND"
    EXTRACT_SENSITIVE_BLOCKED = "EXTRACT_SENSITIVE_BLOCKED"
    EXTRACT_LIMIT = "EXTRACT_LIMIT"
    EXTRACT_REGEX_TIMEOUT = "EXTRACT_REGEX_TIMEOUT"
    EXTRACT_ROOT_NOT_FOUND = "EXTRACT_ROOT_NOT_FOUND"
    EXTRACT_TYPE_INVALID = "EXTRACT_TYPE_INVALID"
    EXTRACT_TIMEOUT = "EXTRACT_TIMEOUT"
    ELEMENT_NOT_FOUND = "ELEMENT_NOT_FOUND"
    ELEMENT_AMBIGUOUS = "ELEMENT_AMBIGUOUS"
    ELEMENT_NOT_ACTIONABLE = "ELEMENT_NOT_ACTIONABLE"
    FORM_INVALID = "FORM_INVALID"
    FIELD_UNKNOWN = "FIELD_UNKNOWN"
    FIELD_HIDDEN = "FIELD_HIDDEN"
    FORM_NOT_BOUND = "FORM_NOT_BOUND"
    AUTH_REQUIRED = "AUTH_REQUIRED"
    FRAME_UNAVAILABLE = "FRAME_UNAVAILABLE"
    SHADOW_ROOT_CLOSED = "SHADOW_ROOT_CLOSED"
    RETRY_BUDGET_EXCEEDED = "RETRY_BUDGET_EXCEEDED"
    TASK_NOT_FOUND = "TASK_NOT_FOUND"
    TASK_INVALID = "TASK_INVALID"
    TASK_BUSY = "TASK_BUSY"
    JOB_NOT_FOUND = "JOB_NOT_FOUND"
    JOB_INVALID = "JOB_INVALID"
    IDEMPOTENCY_CONFLICT = "IDEMPOTENCY_CONFLICT"
    ARTIFACT_TOO_LARGE = "ARTIFACT_TOO_LARGE"
    ARTIFACT_WRITE_FAILED = "ARTIFACT_WRITE_FAILED"
    ARTIFACT_READ_FAILED = "ARTIFACT_READ_FAILED"
    ARTIFACT_PERMISSION_UNVERIFIED = "ARTIFACT_PERMISSION_UNVERIFIED"
    HANDOFF_DISABLED = "HANDOFF_DISABLED"
    HANDOFF_UNAVAILABLE = "HANDOFF_UNAVAILABLE"
    TOOL_DISABLED = "TOOL_DISABLED"
    TOOL_ACTION_INVALID = "TOOL_ACTION_INVALID"
    INTERNAL_ERROR = "INTERNAL_ERROR"

    # M3 durable profiles / session delivery
    SESSION_PAUSED = "SESSION_PAUSED"
    SESSION_LEASED = "SESSION_LEASED"
    ORIGIN_NOT_ALLOWED = "ORIGIN_NOT_ALLOWED"
    PROFILE_CONFLICT = "PROFILE_CONFLICT"
    PROFILE_ARCHIVED = "PROFILE_ARCHIVED"

    # M3 state / checkpoint
    STATE_CORRUPT = "STATE_CORRUPT"
    STALE_CHECKPOINT = "STALE_CHECKPOINT"
    CHECKPOINT_FAILED = "CHECKPOINT_FAILED"
    STORAGE_TOO_LARGE = "STORAGE_TOO_LARGE"
    STATE_WRITE_FAILED = "STATE_WRITE_FAILED"
    STATE_VERSION_UNSUPPORTED = "STATE_VERSION_UNSUPPORTED"

    # M3 keys / at-rest crypto
    KEY_MISMATCH = "KEY_MISMATCH"
    KEY_BACKEND_UNAVAILABLE = "KEY_BACKEND_UNAVAILABLE"
    KEYRING_UNAVAILABLE = "KEYRING_UNAVAILABLE"

    # M3 handoff / auth / secrets
    HANDOFF_BUSY = "HANDOFF_BUSY"
    HANDOFF_TIMEOUT = "HANDOFF_TIMEOUT"
    HANDOFF_ABORTED = "HANDOFF_ABORTED"
    HANDOFF_CANCELLED = "HANDOFF_CANCELLED"
    HANDOFF_TOKEN_INVALID = "HANDOFF_TOKEN_INVALID"  # noqa: S105 - error code, not a secret
    HANDOFF_DENIED = "HANDOFF_DENIED"
    HANDOFF_FAILED = "HANDOFF_FAILED"
    HANDOFF_RESULT_EXPIRED = "HANDOFF_RESULT_EXPIRED"
    SECRET_ORIGIN_MISMATCH = "SECRET_ORIGIN_MISMATCH"  # noqa: S105 - error code, not a secret
    SECRET_HANDLE_INVALID = "SECRET_HANDLE_INVALID"  # noqa: S105 - error code, not a secret
    AUTH_STALE = "AUTH_STALE"
    AUTH_CONFLICT = "AUTH_CONFLICT"
    IDB_EXPORT_UNSUPPORTED = "IDB_EXPORT_UNSUPPORTED"

    # M3 persistence schema
    DB_SCHEMA_UNSUPPORTED = "DB_SCHEMA_UNSUPPORTED"

    # M4 network journal / stream lifecycle
    NETWORK_RECORD_NOT_FOUND = "NETWORK_RECORD_NOT_FOUND"
    NETWORK_RECORD_EXPIRED = "NETWORK_RECORD_EXPIRED"
    NETWORK_STREAM_NOT_FOUND = "NETWORK_STREAM_NOT_FOUND"
    NETWORK_STREAM_CLOSED = "NETWORK_STREAM_CLOSED"
    # ADR 0067: the engine has no routed socket handle for this connection, so a
    # frame/close cannot reach the wire. Never downgraded to a local-only write.
    NETWORK_TRANSMIT_UNAVAILABLE = "NETWORK_TRANSMIT_UNAVAILABLE"
    # ADR 0069: the recording lifecycle marker/state machine refused a value.
    RECORDING_STATE_INVALID = "RECORDING_STATE_INVALID"

    # M4 route rules (ADR 0012, NETWORK §3)
    ROUTE_NOT_FOUND = "ROUTE_NOT_FOUND"
    ROUTE_DUPLICATE = "ROUTE_DUPLICATE"
    ROUTE_SCOPE_INVALID = "ROUTE_SCOPE_INVALID"
    ROUTE_HEADER_FORBIDDEN = "ROUTE_HEADER_FORBIDDEN"

    # M4 transport (TRANSPORT §1–§4, ARCH-M4 §13)
    PROXY_UNAVAILABLE = "PROXY_UNAVAILABLE"
    TLS_CLIENT_CERT_INVALID = "TLS_CLIENT_CERT_INVALID"  # noqa: S105 - error code
    HTTP_AUTH_UNSUPPORTED = "HTTP_AUTH_UNSUPPORTED"
    RATE_LIMITED = "RATE_LIMITED"
    ROBOTS_DISALLOWED = "ROBOTS_DISALLOWED"

    # M5 downloads (ADR 0072, API-DOWNLOADS §errors). One variant per failure
    # class; none is retryable — a retry would repeat a browser/filesystem
    # side effect without a claim, which is the amplification A02/A14 forbid.
    DOWNLOAD_BLOCKED = "DOWNLOAD_BLOCKED"
    DOWNLOAD_NOT_FOUND = "DOWNLOAD_NOT_FOUND"
    DOWNLOAD_NOT_READY = "DOWNLOAD_NOT_READY"
    DOWNLOAD_TOO_LARGE = "DOWNLOAD_TOO_LARGE"
    DOWNLOAD_LIMIT = "DOWNLOAD_LIMIT"
    DOWNLOAD_FAILED = "DOWNLOAD_FAILED"
    DOWNLOAD_SAVE_FAILED = "DOWNLOAD_SAVE_FAILED"
    DOWNLOAD_PATH_INVALID = "DOWNLOAD_PATH_INVALID"


_RETRYABLE = {
    ErrorCode.NAVIGATION_IN_PROGRESS,
    ErrorCode.EXECUTION_CONTEXT_DESTROYED,
    ErrorCode.PAGE_NOT_READY,
    ErrorCode.TEXT_UNAVAILABLE,
    ErrorCode.NAVIGATION_TIMEOUT,
    ErrorCode.ACTION_TIMEOUT,
    ErrorCode.WAIT_TIMEOUT,
    ErrorCode.BROWSER_UNAVAILABLE,
    ErrorCode.PAGE_NAVIGATION_FAILED,
    ErrorCode.EXTRACT_TIMEOUT,
    ErrorCode.TASK_BUSY,
    ErrorCode.KEY_BACKEND_UNAVAILABLE,
    ErrorCode.KEYRING_UNAVAILABLE,
    ErrorCode.HANDOFF_BUSY,
    ErrorCode.HANDOFF_TIMEOUT,
    ErrorCode.RATE_LIMITED,
}


class PageHandError(Exception):
    """A named, stable failure. Every expected error is one of these."""

    def __init__(
        self,
        code: ErrorCode,
        message: str,
        *,
        retryable: bool | None = None,
        details: dict[str, object] | None = None,
        hint: str | None = None,
        suggested_tool: str | None = None,
        context: dict[str, object] | None = None,
        dispatched: bool | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        # Explicit adapter statement: False = the side effect was provably not
        # issued; None = unknown. Never inferred from the error code (ADR 0041).
        self.dispatched = dispatched
        self.retryable = code in _RETRYABLE if retryable is None else retryable
        self.details = details or {}
        self.hint = hint
        self.suggested_tool = suggested_tool
        self.context = context or {}

    def to_dict(self) -> dict[str, object]:
        payload: dict[str, object] = {
            "code": self.code.value,
            "message": self.message,
            "retryable": self.retryable,
            "details": self.details,
            "context": self.context,
        }
        if self.hint:
            payload["hint"] = self.hint
        if self.suggested_tool:
            payload["suggested_tool"] = self.suggested_tool
        return payload


def map_exception(
    exc: BaseException,
    *,
    context: dict[str, object] | None = None,
) -> PageHandError:
    """Map a known infrastructure failure to a named error. One owner only."""
    if isinstance(exc, PageHandError):
        return exc
    message = str(exc)
    lowered = message.lower()
    ctx = context or {}
    if isinstance(exc, TimeoutError | asyncio.TimeoutError):
        return PageHandError(
            ErrorCode.ACTION_TIMEOUT,
            message or "operation timed out",
            context=ctx,
        )
    if "execution context was destroyed" in lowered:
        return PageHandError(
            ErrorCode.EXECUTION_CONTEXT_DESTROYED,
            message,
            context=ctx,
        )
    if "target page, context or browser has been closed" in lowered:
        return PageHandError(ErrorCode.BROWSER_CRASHED, message, context=ctx)
    if "net::err" in lowered or "navigation failed" in lowered:
        return PageHandError(ErrorCode.PAGE_NAVIGATION_FAILED, message, context=ctx)
    return PageHandError(ErrorCode.INTERNAL_ERROR, message or "internal error", context=ctx)


def error_envelope(error: PageHandError) -> dict[str, object]:
    return {"ok": False, "error": error.to_dict()}
