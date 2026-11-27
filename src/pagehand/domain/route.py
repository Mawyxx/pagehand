"""Route rules — value objects, matching, precedence and public rule API.

One owner for ``page_route`` rule semantics (ARCH-M4 §3). Parsing lives in
``domain.route_parse``, invariants in ``domain.route_validate`` and
header/target policy in ``domain.route_policy`` so each module stays inside the
A11 limits; this module re-exports the public validation names for callers that
use ``domain.route.build_rule`` / ``validate_rule`` / ``validate_headers`` /
``validate_target``. Nothing here performs I/O or executes a payload.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from fnmatch import fnmatchcase
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.network import RESOURCE_TYPES
from pagehand.domain.regex import SafeRegex

if TYPE_CHECKING:
    from pagehand.domain.route_parse import build_rule
    from pagehand.domain.route_policy import validate_headers, validate_target
    from pagehand.domain.route_validate import validate_rule, validate_scope

SCOPES = ("tab", "session", "profile")
MODES = ("allow", "block", "fulfill", "redirect", "header", "delay")
# A record names only a rule that actually changed the request; the implicit
# default ``allow`` is never written as an interception (T-853).
INTERCEPTED_MODES = ("block", "fulfill", "redirect", "header", "delay")
METHODS = frozenset({"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"})
FORBIDDEN_HEADERS = frozenset({"authorization", "cookie", "proxy-authorization"})
MAX_URL = 8_000


@dataclass(frozen=True, slots=True)
class RouteBounds:
    """Route limits — data only; checks run at the boundary (A42)."""

    rules_default: int = 100
    rules_cap: int = 500
    regex_max: int = 512
    glob_max: int = 512
    id_max: int = 64
    priority_min: int = -10_000
    priority_max: int = 10_000
    methods_max: int = 16
    resources_max: int = 10
    frame_id_max: int = 256
    header_count_max: int = 100
    header_name_max: int = 256
    header_value_max: int = 8_192
    body_max: int = 262_144
    target_max: int = 8_000
    delay_cap_ms: int = 5_000


@dataclass(frozen=True, slots=True)
class RouteMatch:
    """AND across set fields; OR inside one list; an empty match matches all.

    ``url_regex`` is compiled exactly once when the match object is created; a
    match on every request reuses the compiled pattern (T-841 perf, A48).
    """

    url_glob: str | None = None
    url_regex: str | None = None
    methods: tuple[str, ...] = ()
    resource_types: tuple[str, ...] = ()
    frame_id: str | None = None
    _compiled: SafeRegex | None = field(default=None, init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        if self.url_regex is not None:
            object.__setattr__(self, "_compiled", SafeRegex(self.url_regex))

    @property
    def compiled(self) -> SafeRegex | None:
        """The one compiled pattern for the rule lifetime."""
        return self._compiled

    def to_dict(self) -> dict[str, object]:
        return {
            "url_glob": self.url_glob,
            "url_regex": self.url_regex,
            "method": list(self.methods),
            "resource_type": list(self.resource_types),
            "frame_id": self.frame_id,
        }


@dataclass(frozen=True, slots=True)
class RouteRequest:
    """The browser fact a rule is matched against (no headers or body values)."""

    url: str
    method: str = "GET"
    resource_type: str = "other"
    frame_id: str | None = None


@dataclass(frozen=True, slots=True)
class RouteRule:
    id: str
    mode: str
    match: RouteMatch = RouteMatch()
    priority: int = 0
    scope: str = "tab"
    persist: bool = False
    status: int | None = None
    headers: tuple[tuple[str, str], ...] = ()
    body: str | None = None
    to: str | None = None
    delay_ms: int = 0

    def to_dict(self) -> dict[str, object]:
        return {
            "id": self.id,
            "priority": self.priority,
            "scope": self.scope,
            "persist": self.persist,
            "match": self.match.to_dict(),
            "mode": self.mode,
            "status": self.status,
            "headers": dict(self.headers),
            "body": self.body,
            "to": self.to,
            "delay_ms": self.delay_ms,
        }


@dataclass(frozen=True, slots=True)
class RouteEntry:
    """A rule plus the ownership key the store uses for scope isolation."""

    rule: RouteRule
    session_id: str
    tab_id: str
    profile_id: str

    def applies(self, *, session_id: str, tab_id: str, profile_id: str) -> bool:
        if self.rule.scope == "tab":
            return self.session_id == session_id and self.tab_id == tab_id
        if self.rule.scope == "session":
            return self.session_id == session_id
        return self.profile_id == profile_id


def route_error(message: str, **details: object) -> PageHandError:
    return PageHandError(ErrorCode.SCHEMA_INVALID, message, details=details)


def route_limit(param: str, value: object, maximum: int, **extra: object) -> PageHandError:
    payload: dict[str, object] = {"param": param, "value": value, "max": maximum}
    payload.update(extra)
    return PageHandError(
        ErrorCode.LIMIT_EXCEEDED,
        f"{param} exceeds its bound",
        details=payload,
    )


def bound_text(value: object, param: str, maximum: int) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or not value:
        raise route_error(f"{param} must be a non-empty string", param=param)
    if len(value) > maximum:
        raise route_limit(param, len(value), maximum)
    return value


def bound_tokens(
    value: object,
    param: str,
    maximum: int,
    allowed: Sequence[str] | frozenset[str],
    *,
    upper: bool,
) -> tuple[str, ...]:
    if value is None:
        return ()
    if isinstance(value, str):
        items: tuple[object, ...] = (value,)
    elif isinstance(value, list | tuple):
        items = tuple(value)
    else:
        raise route_error(f"{param} must be a list", param=param)
    if len(items) > maximum:
        raise route_limit(param, len(items), maximum)
    found: list[str] = []
    for item in items:
        if not isinstance(item, str) or not item:
            raise route_error(f"{param} must be a non-empty string list", param=param)
        token = item.upper() if upper else item
        if token not in allowed:
            raise route_error(f"{param} is not allowlisted", param=param, value=item)
        if token not in found:
            found.append(token)
    return tuple(found)


def _request_url(request: RouteRequest) -> str:
    if not isinstance(request.url, str) or not request.url:
        raise route_error("request url must be a non-empty string", param="url")
    if len(request.url) > MAX_URL:
        raise route_limit("url", len(request.url), MAX_URL)
    return request.url


def _url_candidates(url: str) -> tuple[str, ...]:
    parts = urlsplit(url)
    path = parts.path or "/"
    if parts.query:
        return (url, path, f"{path}?{parts.query}")
    return (url, path)


def _url_matches(match: RouteMatch, url: str) -> bool:
    candidates = _url_candidates(url)
    if match.url_glob is not None and not any(
        fnmatchcase(item, match.url_glob) for item in candidates
    ):
        return False
    pattern = match.compiled
    if pattern is None:
        return True
    return any(pattern.search(item) is not None for item in candidates)


def _identity_matches(match: RouteMatch, request: RouteRequest) -> bool:
    if match.methods and request.method.upper() not in match.methods:
        return False
    return not match.resource_types or request.resource_type in match.resource_types


def matches(rule: RouteRule, request: RouteRequest) -> bool:
    """AND across fields, OR inside one list; url matchers try url, path and path?query."""
    url = _request_url(request)
    if not _url_matches(rule.match, url) or not _identity_matches(rule.match, request):
        return False
    return rule.match.frame_id is None or request.frame_id == rule.match.frame_id


def rank(rules: Sequence[RouteRule]) -> tuple[RouteRule, ...]:
    """Higher priority first; Python's stable sort keeps insertion order for ties."""
    return tuple(sorted(rules, key=lambda rule: -rule.priority))


def select(rules: Sequence[RouteRule], request: RouteRequest) -> RouteRule | None:
    """Exactly one winner; ``None`` is the implicit default allow."""
    for rule in rank(rules):
        if matches(rule, request):
            return rule
    return None


_EXPORTS = {
    "build_rule": "route_parse",
    "validate_rule": "route_validate",
    "validate_scope": "route_validate",
    "validate_headers": "route_policy",
    "validate_target": "route_policy",
}


def __getattr__(name: str) -> Any:
    """Lazy re-export; keeps validation modules acyclic while preserving the API."""
    module_name = _EXPORTS.get(name)
    if module_name is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    import importlib

    return getattr(importlib.import_module(f"pagehand.domain.{module_name}"), name)


__all__ = [
    "FORBIDDEN_HEADERS",
    "INTERCEPTED_MODES",
    "MAX_URL",
    "METHODS",
    "MODES",
    "RESOURCE_TYPES",
    "SCOPES",
    "RouteBounds",
    "RouteEntry",
    "RouteMatch",
    "RouteRequest",
    "RouteRule",
    "build_rule",
    "matches",
    "rank",
    "select",
    "validate_headers",
    "validate_rule",
    "validate_scope",
    "validate_target",
]
