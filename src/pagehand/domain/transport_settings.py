"""Transport settings — Basic/NTLM auth, politeness and robots validation.

Split from ``transport_policy`` so each owner stays small. All builders are pure,
share the same named errors and never resolve a reference. ``build_basic_auth``
fails with ``HTTP_AUTH_UNSUPPORTED`` when the engine cannot speak the requested
scheme; it never downgrades to Basic. Politeness caps are checked here (A42).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.secret import normalize_origin
from pagehand.domain.transport_bounds import TransportBounds
from pagehand.domain.transport_policy import (
    _bool,
    _credential,
    _mapping,
    _reject_unknown,
    _required,
    invalid,
)
from pagehand.domain.transport_types import (
    AUTH_SCHEMES,
    BasicAuthConfig,
    PolitenessPolicy,
)

_AUTH_FIELDS = frozenset({"origin", "username", "password", "password_ref", "scheme"})
_POLITENESS_FIELDS = frozenset(
    {
        "per_origin_concurrency",
        "min_delay_ms",
        "jitter_ms",
        "max_retries_429",
        "respect_retry_after",
        "retry_after_cap_ms",
        "total_deadline_ms",
        "respect_robots",
    }
)


def build_basic_auth(
    raw: Mapping[str, object],
    *,
    bounds: TransportBounds | None = None,
    engine_schemes: Sequence[str] = ("basic",),
) -> BasicAuthConfig:
    limits = bounds or TransportBounds()
    entry = _mapping(raw, "basic_auth")
    _reject_unknown(entry, _AUTH_FIELDS, "basic_auth")
    origin = normalize_origin(entry.get("origin"))
    if len(origin) > limits.origin_max:
        raise invalid("origin is too long", param="origin", max=limits.origin_max)
    username = _required(entry.get("username"), "username", max_chars=256)
    scheme = _auth_scheme(entry.get("scheme"))
    supported = {item.lower() for item in engine_schemes}
    if scheme not in supported:
        raise PageHandError(
            ErrorCode.HTTP_AUTH_UNSUPPORTED,
            "the engine does not support this HTTP auth scheme",
            details={"origin": origin, "scheme": scheme, "supported": sorted(supported)},
        )
    password, password_ref = _credential(entry, param="password", bounds=limits)
    if password is None and password_ref is None:
        raise invalid("auth credentials require a value or a ref", param="password")
    return BasicAuthConfig(
        origin=origin,
        username=username,
        scheme=scheme,
        password=password,
        password_ref=password_ref,
    )


def _auth_scheme(raw_scheme: object) -> str:
    scheme = "basic" if raw_scheme is None else _required(raw_scheme, "scheme", max_chars=16)
    scheme = scheme.lower()
    if scheme not in AUTH_SCHEMES:
        raise invalid("auth scheme is not allowlisted", param="scheme", allowed=list(AUTH_SCHEMES))
    return scheme


def build_politeness(
    raw: Mapping[str, object] | None,
    *,
    bounds: TransportBounds | None = None,
    base: PolitenessPolicy | None = None,
) -> PolitenessPolicy:
    limits = bounds or TransportBounds()
    current = base or PolitenessPolicy(
        per_origin_concurrency=limits.concurrency_default,
        min_delay_ms=limits.min_delay_ms,
        jitter_ms=limits.jitter_ms,
        max_retries_429=limits.retries_429_default,
        retry_after_cap_ms=limits.retry_after_cap_ms,
        total_deadline_ms=limits.total_deadline_default_ms,
    )
    if raw is None:
        return current
    entry = _mapping(raw, "politeness")
    _reject_unknown(entry, _POLITENESS_FIELDS, "politeness")
    return PolitenessPolicy(
        per_origin_concurrency=_merge(entry, "per_origin_concurrency", current, limits),
        min_delay_ms=_merge(entry, "min_delay_ms", current, limits),
        jitter_ms=_merge(entry, "jitter_ms", current, limits),
        max_retries_429=_merge(entry, "max_retries_429", current, limits),
        respect_retry_after=_bool(
            entry.get("respect_retry_after"), "respect_retry_after", current.respect_retry_after
        ),
        retry_after_cap_ms=_merge(entry, "retry_after_cap_ms", current, limits),
        total_deadline_ms=_merge(entry, "total_deadline_ms", current, limits),
        respect_robots=_bool(entry.get("respect_robots"), "respect_robots", current.respect_robots),
        disallowed_paths=current.disallowed_paths,
    )


_CHECKS = {
    "per_origin_concurrency": TransportBounds.check_concurrency,
    "min_delay_ms": TransportBounds.check_delay,
    "jitter_ms": TransportBounds.check_jitter,
    "max_retries_429": TransportBounds.check_retries,
    "retry_after_cap_ms": TransportBounds.check_retry_after_cap,
    "total_deadline_ms": TransportBounds.check_deadline,
}


def _merge(
    entry: Mapping[str, object],
    name: str,
    current: PolitenessPolicy,
    limits: TransportBounds,
) -> int:
    raw = entry.get(name)
    if raw is None:
        return int(getattr(current, name))
    return int(_CHECKS[name](limits, raw))


def build_robots_paths(value: object, *, bounds: TransportBounds | None = None) -> tuple[str, ...]:
    limits = bounds or TransportBounds()
    if value is None:
        return ()
    if isinstance(value, str) or not isinstance(value, Sequence):
        raise invalid("robots disallowed paths must be a list", param="disallowed_paths")
    paths: list[str] = []
    for index, item in enumerate(value):
        path = _required(item, f"disallowed_paths[{index}]", max_chars=limits.robots_path_max)
        if not path.startswith("/") or ".." in path:
            raise invalid(
                "a robots path must start with / and stay rooted",
                param="disallowed_paths",
                index=index,
            )
        if path not in paths:
            paths.append(path)
    if len(paths) > limits.robots_paths_cap:
        raise PageHandError(
            ErrorCode.LIMIT_EXCEEDED,
            "disallowed_paths out of range",
            details={
                "param": "disallowed_paths",
                "value": len(paths),
                "min": 0,
                "max": limits.robots_paths_cap,
            },
        )
    return tuple(paths)


__all__ = ["build_basic_auth", "build_politeness", "build_robots_paths"]
