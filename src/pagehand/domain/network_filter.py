"""Network filter model — bounded validation and the single matcher (A42/A39)."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from fnmatch import fnmatchcase

from pagehand.domain.bounds import NetworkBounds
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.network import (
    KINDS,
    MAX_METHOD_CHARS,
    MAX_NAV_CHARS,
    MAX_SEQ,
    RESOURCE_TYPES,
    NetworkRecord,
)
from pagehand.domain.regex import MAX_INPUT, SafeRegex

_BODY_FILTERS = frozenset({"include_body", "body_limit", "body_offset"})
_FILTERS = frozenset(
    {
        "url_glob",
        "url_regex",
        "method",
        "status",
        "kind",
        "resource_type",
        "navigation_id",
        "since_navigation_id",
        "since_seq",
        "until_seq",
        "failed_only",
    }
)


@dataclass(frozen=True, slots=True)
class CompiledFilter:
    url_glob: str | None = None
    regex: SafeRegex | None = None
    methods: frozenset[str] = frozenset()
    statuses: tuple[tuple[int, int], ...] = ()
    kind: str | None = None
    resource_types: frozenset[str] = frozenset()
    navigation_id: str | None = None
    since_seq: int | None = None
    until_seq: int | None = None
    failed_only: bool = False


def _invalid(message: str, **details: object) -> PageHandError:
    return PageHandError(ErrorCode.SCHEMA_INVALID, message, details=details)


def _optional_str(value: object, param: str, max_len: int) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or not value:
        raise _invalid(f"{param} must be a non-empty string", param=param)
    if len(value) > max_len:
        raise PageHandError(
            ErrorCode.LIMIT_EXCEEDED,
            f"{param} is too long",
            details={"param": param, "length": len(value), "max": max_len},
        )
    return value


def _items(value: object, param: str, maximum: int) -> tuple[object, ...]:
    if value is None:
        return ()
    if isinstance(value, str | int) and not isinstance(value, bool):
        items: tuple[object, ...] = (value,)
    elif isinstance(value, list | tuple):
        items = tuple(value)
    else:
        raise _invalid(f"{param} must be a list", param=param)
    if len(items) > maximum:
        raise PageHandError(
            ErrorCode.LIMIT_EXCEEDED,
            f"{param} has too many values",
            details={"param": param, "count": len(items), "max": maximum},
        )
    return items


def _methods(value: object, maximum: int) -> frozenset[str]:
    found: list[str] = []
    for item in _items(value, "method", maximum):
        if not isinstance(item, str) or not item or len(item) > MAX_METHOD_CHARS:
            raise _invalid("method must be a short token", param="method")
        if not item.isalpha():
            raise _invalid("method must contain letters only", param="method")
        found.append(item.upper())
    return frozenset(found)


def _statuses(value: object, maximum: int) -> tuple[tuple[int, int], ...]:
    ranges: list[tuple[int, int]] = []
    for item in _items(value, "status", maximum):
        if isinstance(item, bool):
            raise _invalid("status must be a code or range", param="status")
        if isinstance(item, int):
            if not 100 <= item <= 599:
                raise _invalid("status code is out of range", param="status", value=item)
            ranges.append((item, item))
            continue
        if isinstance(item, str) and len(item) == 3 and item[0] in "12345" and item[1:] == "xx":
            base = int(item[0]) * 100
            ranges.append((base, base + 99))
            continue
        raise _invalid("status must be a code or range like 4xx", param="status", value=item)
    return tuple(ranges)


def _kind(value: object) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or value not in KINDS:
        raise _invalid("kind must be http, ws or sse", param="kind")
    return value


def _resources(value: object, maximum: int) -> frozenset[str]:
    found: list[str] = []
    for item in _items(value, "resource_type", maximum):
        if not isinstance(item, str) or item not in RESOURCE_TYPES:
            raise _invalid("resource_type is not allowlisted", param="resource_type")
        found.append(item)
    return frozenset(found)


def _navigation(data: Mapping[str, object]) -> str | None:
    current = _optional_str(data.get("navigation_id"), "navigation_id", MAX_NAV_CHARS)
    legacy = _optional_str(data.get("since_navigation_id"), "since_navigation_id", MAX_NAV_CHARS)
    if current is not None and legacy is not None and current != legacy:
        raise _invalid("navigation_id and since_navigation_id disagree")
    return current if current is not None else legacy


def _seq(value: object, param: str) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= MAX_SEQ:
        raise _invalid(f"{param} must be a non-negative integer", param=param)
    return value


def _check_keys(data: Mapping[str, object]) -> None:
    for key in data:
        if key in _BODY_FILTERS:
            raise PageHandError(
                ErrorCode.TOOL_ACTION_INVALID,
                "page_net.list never returns bodies; body paging belongs to get",
                details={
                    "tool": "page_net",
                    "action": "list",
                    "param": key,
                    "allowed": sorted(_FILTERS),
                },
            )
        if key not in _FILTERS:
            raise _invalid("unknown network filter", param=key)


def _url_filter(
    data: Mapping[str, object], config: NetworkBounds
) -> tuple[str | None, SafeRegex | None]:
    glob = _optional_str(data.get("url_glob"), "url_glob", config.glob_max)
    pattern = _optional_str(data.get("url_regex"), "url_regex", config.regex_max)
    return glob, SafeRegex(pattern) if pattern is not None else None


def _window(
    data: Mapping[str, object],
) -> tuple[bool, int | None, int | None]:
    failed_only = data.get("failed_only", False)
    if not isinstance(failed_only, bool):
        raise _invalid("failed_only must be a boolean", param="failed_only")
    since = _seq(data.get("since_seq"), "since_seq")
    until = _seq(data.get("until_seq"), "until_seq")
    if since is not None and until is not None and since > until:
        raise _invalid("since_seq is after until_seq")
    return failed_only, since, until


def compile_filter(
    raw: Mapping[str, object] | None,
    *,
    bounds: NetworkBounds | None = None,
) -> CompiledFilter:
    """Boundary validation: every filter is checked before any journal read."""
    config = bounds or NetworkBounds()
    data = dict(raw or {})
    _check_keys(data)
    glob, regex = _url_filter(data, config)
    failed_only, since, until = _window(data)
    maximum = config.filter_values_max
    return CompiledFilter(
        url_glob=glob,
        regex=regex,
        methods=_methods(data.get("method"), maximum),
        statuses=_statuses(data.get("status"), maximum),
        kind=_kind(data.get("kind")),
        resource_types=_resources(data.get("resource_type"), maximum),
        navigation_id=_navigation(data),
        since_seq=since,
        until_seq=until,
        failed_only=failed_only,
    )


def _status_ok(record: NetworkRecord, compiled: CompiledFilter) -> bool:
    if not compiled.statuses:
        return True
    if record.status is None:
        # With an explicit status filter, "no response status" never matches.
        return False
    return any(low <= record.status <= high for low, high in compiled.statuses)


def _identity_ok(record: NetworkRecord, compiled: CompiledFilter) -> bool:
    return (
        (compiled.kind is None or record.kind == compiled.kind)
        and (not compiled.resource_types or record.resource_type in compiled.resource_types)
        and (not compiled.methods or record.method.upper() in compiled.methods)
        and (compiled.navigation_id is None or record.navigation_id == compiled.navigation_id)
    )


def _url_ok(record: NetworkRecord, compiled: CompiledFilter) -> bool:
    if compiled.url_glob is not None and not fnmatchcase(record.url, compiled.url_glob):
        return False
    if compiled.regex is None:
        return True
    if len(record.url) > MAX_INPUT:
        # A journal record can only be longer than the ingest bound if ingest was
        # bypassed; the answer is a network filter error, never a regex timeout.
        raise PageHandError(
            ErrorCode.LIMIT_EXCEEDED,
            "record url exceeds the bounded regex input",
            details={"param": "url", "length": len(record.url), "max": MAX_INPUT},
        )
    return compiled.regex.search(record.url) is not None


def matches_filters(record: NetworkRecord, compiled: CompiledFilter) -> bool:
    """AND across filters, OR inside one list. Filters are allowlisted upstream.

    ``failed_only`` is additive: it admits failed records that either have no
    response status (absence is the failure signal) or match the status range.
    A failed 500 never satisfies ``status=["4xx"]``.
    """
    if not _identity_ok(record, compiled) or not _url_ok(record, compiled):
        return False
    status_ok = _status_ok(record, compiled)
    if not compiled.failed_only:
        return status_ok
    if record.failed and (record.status is None or status_ok):
        return True
    if not compiled.statuses:
        return False
    return status_ok


__all__ = ["CompiledFilter", "compile_filter", "matches_filters"]
