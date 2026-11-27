"""Network ingest validation — the one boundary owner for untrusted record fields.

Split from ``network.py`` so the record value owner stays small (A11); the
recorder calls ``validate_record`` before a record can enter the ring.
"""

from __future__ import annotations

from collections.abc import Mapping

from pagehand.domain.bounds import NetworkBounds
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.network import (
    KINDS,
    MAX_ID_CHARS,
    MAX_METHOD_CHARS,
    MAX_NAV_CHARS,
    MAX_STATUS,
    MAX_TIMING_KEY_CHARS,
    MIN_STATUS,
    RESOURCE_TYPES,
    NetworkRecord,
)
from pagehand.domain.route import INTERCEPTED_MODES, RouteBounds


def _too_long(param: str, value: int, maximum: int) -> PageHandError:
    return PageHandError(
        ErrorCode.LIMIT_EXCEEDED,
        f"{param} is too long at ingest",
        details={"param": param, "length": value, "max": maximum},
    )


def require_request_id(value: object) -> str:
    """Service-boundary id check; one owner for the 512-character rule."""
    if not isinstance(value, str) or not value or len(value) > MAX_ID_CHARS:
        raise PageHandError(
            ErrorCode.SCHEMA_INVALID,
            "request_id must be a non-empty string of at most 512 characters",
            details={"param": "request_id"},
        )
    return value


def require_interception(mode: object, rule_id: object) -> tuple[str, str]:
    """Validate the interceptor's marker before it can touch a record (T-853)."""
    if mode not in INTERCEPTED_MODES:
        raise PageHandError(
            ErrorCode.SCHEMA_INVALID,
            "intercepted mode is not allowlisted",
            details={"param": "intercepted", "allowed": list(INTERCEPTED_MODES)},
        )
    if not isinstance(rule_id, str) or not rule_id:
        raise PageHandError(
            ErrorCode.SCHEMA_INVALID,
            "rule_id must be a non-empty string",
            details={"param": "rule_id"},
        )
    if len(rule_id) > RouteBounds().id_max:
        raise PageHandError(
            ErrorCode.LIMIT_EXCEEDED,
            "rule_id exceeds its bound",
            details={"param": "rule_id", "length": len(rule_id), "max": RouteBounds().id_max},
        )
    return str(mode), rule_id


def require_stream[T](connection: T | None, connection_id: str) -> T:
    """One owner for the named missing-stream error (frame and close share it)."""
    if connection is None:
        raise PageHandError(
            ErrorCode.NETWORK_STREAM_NOT_FOUND,
            "stream connection not found in this session",
            details={"connection_id": connection_id},
            retryable=False,
        )
    return connection


def require_stream_open(connection_id: str, closed: bool, reason: str | None) -> None:
    """A closed connection is terminal: a late frame is refused, not stored."""
    if closed:
        raise PageHandError(
            ErrorCode.NETWORK_STREAM_CLOSED,
            "stream is closed; the frame was not accepted",
            details={"connection_id": connection_id, "reason": reason},
            retryable=False,
        )


def validate_record(record: NetworkRecord, bounds: NetworkBounds) -> None:
    """Bound every untrusted browser-provided field before it enters the ring."""
    _validate_identity(record, bounds)
    _validate_headers(record, bounds)
    _validate_chain(record, bounds)
    _validate_timing(record.timing, bounds)
    _validate_bodies(record, bounds)


def _validate_identity(record: NetworkRecord, bounds: NetworkBounds) -> None:
    require_request_id(record.request_id)
    if len(record.tab_id) > MAX_ID_CHARS:
        raise PageHandError(
            ErrorCode.SCHEMA_INVALID,
            "tab_id is too long",
            details={"param": "tab_id", "max": MAX_ID_CHARS},
        )
    if len(record.navigation_id) > MAX_NAV_CHARS:
        raise _too_long("navigation_id", len(record.navigation_id), MAX_NAV_CHARS)
    if record.kind not in KINDS:
        raise PageHandError(
            ErrorCode.SCHEMA_INVALID,
            "kind is not allowlisted",
            details={"param": "kind", "value": record.kind, "allowed": list(KINDS)},
        )
    if record.resource_type not in RESOURCE_TYPES:
        raise PageHandError(
            ErrorCode.SCHEMA_INVALID,
            "resource_type is not allowlisted",
            details={"param": "resource_type", "value": record.resource_type},
        )
    _validate_method(record.method)
    _validate_status(record.status)
    if len(record.url) > bounds.record_url_max:
        raise _too_long("url", len(record.url), bounds.record_url_max)
    if len(record.final_url) > bounds.record_url_max:
        raise _too_long("final_url", len(record.final_url), bounds.record_url_max)
    for param, value in (
        ("request_bytes", record.request_bytes),
        ("response_bytes", record.response_bytes),
        ("response_body_bytes", record.response_body_bytes),
        ("frames", record.frames),
    ):
        _validate_counter(param, value)
    _validate_interception(record)


def _validate_interception(record: NetworkRecord) -> None:
    """A marker written by the interceptor names its applied rule (T-853)."""
    if record.rule_id is not None:
        if not isinstance(record.rule_id, str) or not record.rule_id:
            raise PageHandError(
                ErrorCode.SCHEMA_INVALID,
                "rule_id must be a non-empty string",
                details={"param": "rule_id"},
            )
        if len(record.rule_id) > RouteBounds().id_max:
            raise _too_long("rule_id", len(record.rule_id), RouteBounds().id_max)
        if record.intercepted is None:
            raise PageHandError(
                ErrorCode.SCHEMA_INVALID,
                "rule_id requires an intercepted mode",
                details={"param": "rule_id"},
            )
    if record.intercepted in INTERCEPTED_MODES and record.rule_id is None:
        raise PageHandError(
            ErrorCode.SCHEMA_INVALID,
            "an intercepted record must name its rule",
            details={"param": "rule_id", "intercepted": record.intercepted},
        )


def _validate_headers(record: NetworkRecord, bounds: NetworkBounds) -> None:
    for param, pairs in (
        ("request_header_list", record.request_header_list),
        ("response_header_list", record.response_header_list),
    ):
        if len(pairs) > bounds.header_count_max:
            raise PageHandError(
                ErrorCode.LIMIT_EXCEEDED,
                f"{param} has too many headers",
                details={"param": param, "count": len(pairs), "max": bounds.header_count_max},
            )
        for name, value in pairs:
            if len(name) > bounds.header_name_max:
                raise _too_long(f"{param}.name", len(name), bounds.header_name_max)
            if len(value) > bounds.header_value_max:
                raise _too_long(f"{param}.value", len(value), bounds.header_value_max)


def _validate_chain(record: NetworkRecord, bounds: NetworkBounds) -> None:
    if len(record.redirect_chain) > bounds.redirect_count_max:
        raise PageHandError(
            ErrorCode.LIMIT_EXCEEDED,
            "redirect_chain has too many hops",
            details={
                "param": "redirect_chain",
                "count": len(record.redirect_chain),
                "max": bounds.redirect_count_max,
            },
        )
    for hop in record.redirect_chain:
        if not isinstance(hop, Mapping):
            raise PageHandError(
                ErrorCode.SCHEMA_INVALID,
                "redirect_chain entries must be objects",
                details={"param": "redirect_chain"},
            )


def _validate_method(method: object) -> None:
    if (
        not isinstance(method, str)
        or len(method) > MAX_METHOD_CHARS
        or not method
        or not method.isascii()
        or not method.replace("-", "").replace("_", "").isalnum()
    ):
        raise PageHandError(
            ErrorCode.SCHEMA_INVALID,
            "method must be a short HTTP token",
            details={"param": "method", "max": MAX_METHOD_CHARS},
        )


def _validate_status(status: object) -> None:
    if status is None:
        return
    if isinstance(status, bool) or not isinstance(status, int):
        raise PageHandError(
            ErrorCode.SCHEMA_INVALID,
            "status must be an integer or null",
            details={"param": "status"},
        )
    if not MIN_STATUS <= status <= MAX_STATUS:
        raise PageHandError(
            ErrorCode.LIMIT_EXCEEDED,
            "status is out of range",
            details={"param": "status", "value": status, "min": MIN_STATUS, "max": MAX_STATUS},
        )


def _validate_counter(param: str, value: object) -> None:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise PageHandError(
            ErrorCode.SCHEMA_INVALID,
            f"{param} must be a non-negative integer",
            details={"param": param, "value": value},
        )


def _validate_timing(timing: Mapping[str, object], bounds: NetworkBounds) -> None:
    if len(timing) > bounds.timing_keys_max:
        raise PageHandError(
            ErrorCode.LIMIT_EXCEEDED,
            "timing has too many keys",
            details={"param": "timing", "count": len(timing), "max": bounds.timing_keys_max},
        )
    for name, value in timing.items():
        if not isinstance(name, str) or not name or len(name) > MAX_TIMING_KEY_CHARS:
            raise PageHandError(
                ErrorCode.SCHEMA_INVALID,
                "timing keys must be short strings",
                details={"param": "timing", "max": MAX_TIMING_KEY_CHARS},
            )
        if value is None:
            continue
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise PageHandError(
                ErrorCode.SCHEMA_INVALID,
                "timing values must be non-negative integers or null",
                details={"param": f"timing.{name}", "value": value},
            )


def _validate_bodies(record: NetworkRecord, bounds: NetworkBounds) -> None:
    for param, body in (
        ("request_body", record.request_body),
        ("response_body", record.response_body),
    ):
        if body.captured_bytes < 0 or body.captured_bytes > bounds.body_artifact_max:
            raise PageHandError(
                ErrorCode.LIMIT_EXCEEDED,
                f"{param} captured size is out of range",
                details={
                    "param": f"{param}.captured_bytes",
                    "value": body.captured_bytes,
                    "max": bounds.body_artifact_max,
                },
            )


__all__ = [
    "require_interception",
    "require_request_id",
    "require_stream",
    "require_stream_open",
    "validate_record",
]
