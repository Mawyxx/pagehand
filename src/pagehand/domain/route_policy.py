"""Route payload policy — header denylist and redirect target checks.

Owners: ``validate_headers`` (no credential/CRLF injection) and
``validate_target`` (http|https only, no private/metadata egress, origin
allowlist preserved). Pure functions; no I/O and no payload execution.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

from pagehand.domain.egress import EgressTarget, blocked, deny_literal, parse_target
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.route import (
    FORBIDDEN_HEADERS,
    RouteBounds,
    route_error,
    route_limit,
)
from pagehand.domain.secret import normalize_origin

_HEADER_NAME = re.compile(r"^[!#$%&'*+\-.^_`|~0-9A-Za-z]+$")


def _header_name_ok(name: str, config: RouteBounds) -> bool:
    return (
        isinstance(name, str)
        and bool(name)
        and len(name) <= config.header_name_max
        and _HEADER_NAME.fullmatch(name) is not None
    )


def _header_value_ok(value: str, config: RouteBounds) -> bool:
    return (
        isinstance(value, str)
        and len(value) <= config.header_value_max
        and "\r" not in value
        and "\n" not in value
    )


def _validate_header(name: str, value: str, config: RouteBounds) -> None:
    if not _header_name_ok(name, config):
        raise route_error("header name is invalid", param="headers")
    if name.lower() in FORBIDDEN_HEADERS:
        raise PageHandError(
            ErrorCode.ROUTE_HEADER_FORBIDDEN,
            "route rules cannot set credential headers",
            details={"header": name.lower(), "allowed": sorted(FORBIDDEN_HEADERS)},
        )
    if not _header_value_ok(value, config):
        raise route_error("header value is invalid", param="headers")


def validate_headers(
    headers: Sequence[tuple[str, str]],
    *,
    bounds: RouteBounds | None = None,
) -> None:
    config = bounds or RouteBounds()
    if len(headers) > config.header_count_max:
        raise route_limit("headers", len(headers), config.header_count_max)
    for name, value in headers:
        _validate_header(name, value, config)


def safe_header_pairs(
    headers: Sequence[tuple[str, str]],
    *,
    bounds: RouteBounds | None = None,
) -> tuple[tuple[str, str], ...]:
    """Apply-time projection: credential/CRLF headers are dropped, never sent.

    Validation rejects them at ``page_route(add)``; this is defence in depth for
    any rule object that reached the interceptor another way (A02/T-838).
    """
    config = bounds or RouteBounds()
    kept: list[tuple[str, str]] = []
    for name, value in headers:
        if not _header_name_ok(name, config) or not _header_value_ok(value, config):
            continue
        if name.lower() in FORBIDDEN_HEADERS:
            continue
        kept.append((name, value))
    return tuple(kept)


def _bound_target(target: str, config: RouteBounds) -> None:
    if not isinstance(target, str) or not target:
        raise route_error("redirect target must be a non-empty string", param="to")
    if len(target) > config.target_max:
        raise route_limit("to", len(target), config.target_max)


def _validate_relative(target: str) -> None:
    if target.startswith("//") or "\\" in target or any(ord(ch) < 32 for ch in target):
        raise blocked("target_invalid")


def _check_public(parsed: EgressTarget) -> None:
    reason = deny_literal(parsed)
    if reason is not None:
        raise blocked(reason, host=parsed.host)


def _origin_of(parsed: EgressTarget) -> str:
    port = f":{parsed.port}" if parsed.port is not None else ""
    return normalize_origin(f"{parsed.scheme}://{parsed.host}{port}")


def _check_origin(parsed: EgressTarget, allowed_origins: Sequence[str]) -> None:
    if not allowed_origins:
        return
    origin = _origin_of(parsed)
    if origin not in allowed_origins:
        raise PageHandError(
            ErrorCode.ORIGIN_NOT_ALLOWED,
            "redirect target origin is not allowlisted",
            details={"origin": origin, "allowed": list(allowed_origins)},
        )


def validate_target(
    target: str,
    *,
    bounds: RouteBounds | None = None,
    allowed_origins: Sequence[str] = (),
) -> None:
    config = bounds or RouteBounds()
    _bound_target(target, config)
    if target.startswith("/"):
        _validate_relative(target)
        return
    parsed = parse_target(target)
    _check_public(parsed)
    _check_origin(parsed, allowed_origins)


__all__ = ["safe_header_pairs", "validate_headers", "validate_target"]
