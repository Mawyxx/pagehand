"""Route rule invariants — one validation owner for parsed and direct rules.

The public names here are re-exported by ``domain.route``. Parsing lives in
``route_parse``; header/target security in ``route_policy``.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.network import RESOURCE_TYPES
from pagehand.domain.route import (
    METHODS,
    MODES,
    SCOPES,
    RouteBounds,
    RouteMatch,
    RouteRule,
    bound_text,
    bound_tokens,
    route_error,
    route_limit,
)
from pagehand.domain.route_policy import validate_headers, validate_target

_RULE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]*$")
_MODE_FIELDS = {
    "allow": frozenset(),
    "block": frozenset(),
    "fulfill": frozenset({"status", "headers", "body"}),
    "redirect": frozenset({"to"}),
    "header": frozenset({"headers"}),
    "delay": frozenset({"delay_ms"}),
}
_MODE_REQUIRED = {
    "redirect": frozenset({"to"}),
    "header": frozenset({"headers"}),
}


def validate_scope(scope: str) -> str:
    if scope not in SCOPES:
        raise PageHandError(
            ErrorCode.ROUTE_SCOPE_INVALID,
            "route scope must be tab, session or profile",
            details={"scope": scope, "allowed": list(SCOPES)},
        )
    return scope


def _validate_scope(scope: str, persist: bool) -> None:
    validate_scope(scope)
    if scope == "profile" and not persist:
        raise PageHandError(
            ErrorCode.ROUTE_SCOPE_INVALID,
            "a profile rule requires explicit persist=true",
            details={"scope": scope, "persist": persist, "persist_required": True},
        )
    if scope != "profile" and persist:
        raise PageHandError(
            ErrorCode.ROUTE_SCOPE_INVALID,
            "only a profile rule may persist",
            details={"scope": scope, "persist": persist, "persist_required": False},
        )


def _validate_identity(rule: RouteRule, config: RouteBounds) -> None:
    if not isinstance(rule.id, str) or not rule.id:
        raise route_error("rule id is required and bounded", param="id")
    if len(rule.id) > config.id_max:
        raise route_limit("id", len(rule.id), config.id_max)
    if _RULE_ID.fullmatch(rule.id) is None:
        raise route_error("rule id contains characters outside the allowlist", param="id")
    if type(rule.priority) is bool or not isinstance(rule.priority, int):
        raise route_error("priority must be an integer", param="priority")
    if not config.priority_min <= rule.priority <= config.priority_max:
        raise route_limit(
            "priority",
            rule.priority,
            config.priority_max,
            min=config.priority_min,
        )


def _validate_match(match: RouteMatch, config: RouteBounds) -> None:
    bound_text(match.url_glob, "url_glob", config.glob_max)
    bound_text(match.url_regex, "url_regex", config.regex_max)
    # ``RouteMatch.__post_init__`` compiled the pattern exactly once; validation
    # only proves the length bound, never recompiles per match.
    bound_tokens(match.methods, "method", config.methods_max, METHODS, upper=True)
    bound_tokens(
        match.resource_types,
        "resource_type",
        config.resources_max,
        RESOURCE_TYPES,
        upper=False,
    )
    bound_text(match.frame_id, "frame_id", config.frame_id_max)


def _validate_presence(rule: RouteRule) -> None:
    present: set[str] = set()
    if rule.status is not None:
        present.add("status")
    if rule.headers:
        present.add("headers")
    if rule.body is not None:
        present.add("body")
    if rule.to is not None:
        present.add("to")
    if rule.delay_ms or rule.mode == "delay":
        present.add("delay_ms")
    extra = present - _MODE_FIELDS[rule.mode]
    if extra:
        raise route_error(
            "field is not valid for this mode", param=sorted(extra)[0], mode=rule.mode
        )
    missing = _MODE_REQUIRED.get(rule.mode, frozenset()) - present
    if missing:
        raise route_error(
            "field is required for this mode", param=sorted(missing)[0], mode=rule.mode
        )
    if rule.mode == "header" and rule.match.url_glob is None and rule.match.url_regex is None:
        raise route_error("header rules must be origin-scoped by a url matcher", param="match")


def _validate_payload(
    rule: RouteRule,
    config: RouteBounds,
    allowed_origins: Sequence[str],
) -> None:
    if rule.status is not None and (type(rule.status) is not int or not 100 <= rule.status <= 599):
        raise route_error("status must be an HTTP code", param="status")
    if rule.headers:
        validate_headers(rule.headers, bounds=config)
    if rule.body is not None:
        size = len(rule.body.encode("utf-8"))
        if size > config.body_max:
            raise route_limit("body", size, config.body_max)
    if type(rule.delay_ms) is bool or not isinstance(rule.delay_ms, int):
        raise route_error("delay_ms must be an integer", param="delay_ms")
    if not 0 <= rule.delay_ms <= config.delay_cap_ms:
        raise route_limit("delay_ms", rule.delay_ms, config.delay_cap_ms)
    if rule.to is not None:
        validate_target(rule.to, bounds=config, allowed_origins=allowed_origins)


def validate_rule(
    rule: RouteRule,
    *,
    bounds: RouteBounds | None = None,
    allowed_origins: Sequence[str] = (),
) -> None:
    """One validation owner for direct construction and parsed input."""
    config = bounds or RouteBounds()
    _validate_identity(rule, config)
    _validate_scope(rule.scope, rule.persist)
    _validate_match(rule.match, config)
    if rule.mode not in MODES:
        raise route_error("mode is not allowlisted", param="mode")
    _validate_presence(rule)
    _validate_payload(rule, config, allowed_origins)


__all__ = ["validate_rule", "validate_scope"]
