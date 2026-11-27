"""Route rule parsing — the boundary that turns agent input into a RouteRule.

Unknown keys, non-allowlisted methods/resource types, oversized strings and
type confusion fail closed. This module only parses; ``route_validate`` owns
the invariants and ``route_policy`` owns header/target security.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import replace

from pagehand.domain.network import RESOURCE_TYPES
from pagehand.domain.route import (
    METHODS,
    RouteBounds,
    RouteMatch,
    RouteRule,
    bound_text,
    bound_tokens,
    route_error,
)
from pagehand.domain.route_validate import validate_rule

_RULE_FIELDS = frozenset(
    {
        "id",
        "priority",
        "scope",
        "persist",
        "match",
        "mode",
        "status",
        "headers",
        "body",
        "to",
        "delay_ms",
    }
)
_MATCH_FIELDS = frozenset({"url_glob", "url_regex", "method", "resource_type", "frame_id"})


def _integer(data: Mapping[str, object], key: str, default: int) -> int:
    value = data.get(key)
    if value is None:
        return default
    if type(value) is not int:
        raise route_error(f"{key} must be an integer", param=key)
    return value


def _text_field(data: Mapping[str, object], key: str) -> str | None:
    value = data.get(key)
    if value is None:
        return None
    if not isinstance(value, str):
        raise route_error(f"{key} must be a string", param=key)
    return value


def _header_pairs(value: object) -> tuple[tuple[str, str], ...]:
    if value is None:
        return ()
    if isinstance(value, Mapping):
        items: tuple[object, ...] = tuple(value.items())
    elif isinstance(value, list | tuple):
        items = tuple(value)
    else:
        raise route_error("headers must be an object or a pair list", param="headers")
    pairs: list[tuple[str, str]] = []
    for item in items:
        if not isinstance(item, list | tuple) or len(item) != 2:
            raise route_error("each header must be a name/value pair", param="headers")
        name, header_value = item[0], item[1]
        if not isinstance(name, str) or not isinstance(header_value, str):
            raise route_error("header names and values must be strings", param="headers")
        pairs.append((name, header_value))
    return tuple(pairs)


def _scope_value(raw: object, override: object) -> str:
    if raw is not None and override is not None and raw != override:
        raise route_error("scope is supplied twice with different values", param="scope")
    value = override if override is not None else raw
    if value is None:
        return "tab"
    if not isinstance(value, str):
        raise route_error("scope must be a string", param="scope")
    return value


def _persist_value(raw: object, override: object) -> bool:
    if raw is not None and override is not None and raw != override:
        raise route_error("persist is supplied twice with different values", param="persist")
    value = override if override is not None else raw
    if value is None:
        return False
    if not isinstance(value, bool):
        raise route_error("persist must be a boolean", param="persist")
    return value


def _match_from(raw: object, bounds: RouteBounds) -> RouteMatch:
    if raw is None:
        data: dict[str, object] = {}
    elif isinstance(raw, Mapping):
        data = dict(raw)
    else:
        raise route_error("match must be an object", param="match")
    for key in data:
        if key not in _MATCH_FIELDS:
            raise route_error("unknown match field", param=key)
    return RouteMatch(
        url_glob=bound_text(data.get("url_glob"), "url_glob", bounds.glob_max),
        url_regex=bound_text(data.get("url_regex"), "url_regex", bounds.regex_max),
        methods=bound_tokens(data.get("method"), "method", bounds.methods_max, METHODS, upper=True),
        resource_types=bound_tokens(
            data.get("resource_type"),
            "resource_type",
            bounds.resources_max,
            RESOURCE_TYPES,
            upper=False,
        ),
        frame_id=bound_text(data.get("frame_id"), "frame_id", bounds.frame_id_max),
    )


def build_rule(
    raw: Mapping[str, object],
    *,
    scope: str | None = None,
    persist: bool | None = None,
    bounds: RouteBounds | None = None,
    allowed_origins: Sequence[str] = (),
) -> RouteRule:
    """Parse an agent-supplied rule object; unknown or non-allowlisted keys fail closed."""
    config = bounds or RouteBounds()
    if not isinstance(raw, Mapping):
        raise route_error("rule must be an object", param="rule")
    data = dict(raw)
    for key in data:
        if key not in _RULE_FIELDS:
            raise route_error("unknown rule field", param=key)
    rule = RouteRule(
        id=bound_text(data.get("id"), "id", config.id_max) or "",
        mode=_text_field(data, "mode") or "",
        match=_match_from(data.get("match"), config),
        priority=_integer(data, "priority", 0),
        scope=_scope_value(data.get("scope"), scope),
        persist=_persist_value(data.get("persist"), persist),
        status=_integer(data, "status", 0) if data.get("status") is not None else None,
        headers=_header_pairs(data.get("headers")),
        body=_text_field(data, "body"),
        to=_text_field(data, "to"),
        delay_ms=_integer(data, "delay_ms", 0),
    )
    if rule.mode == "fulfill" and "status" not in data:
        rule = replace(rule, status=200)
    validate_rule(rule, bounds=config, allowed_origins=allowed_origins)
    return rule


__all__ = ["build_rule"]
