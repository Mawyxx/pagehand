"""Transport input validation — shared shape checks, proxy and client cert.

All public builders take the raw tool/config mapping and return an immutable DTO.
They never resolve a secret reference and never touch the filesystem: references
stay references, and a cert path is jailed lexically here (the adapter repeats
the check after resolving symlinks). Named errors: ``TOOL_ACTION_INVALID`` for
shape, ``POLICY_BLOCKED`` for PAC/path policy, ``LIMIT_EXCEEDED`` for caps.
Auth/politeness builders live in ``transport_settings`` and share these helpers.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any
from urllib.parse import SplitResult, urlsplit

from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.secret import normalize_origin
from pagehand.domain.transport_bounds import TransportBounds
from pagehand.domain.transport_types import (
    LOOPBACK_BYPASS,
    PROXY_MODES,
    ProxyConfig,
)

_PROXY_FIELDS = frozenset(
    {
        "server",
        "username",
        "password",
        "password_ref",
        "bypass",
        "mode",
        "fallback_direct",
        "pac_url",
    }
)
_DEFAULT_PORTS = {"http": 80, "https": 443, "socks5": 1_080}
# Transport refs are secret-store handles, not env-var names: the locked TDD
# uses ``profile-key`` and ``proxy-pw``; hyphens are part of the handle grammar.
_REF = re.compile(r"^[A-Za-z_][A-Za-z0-9_.:-]{0,63}$")


def invalid(message: str, **details: object) -> PageHandError:
    return PageHandError(ErrorCode.TOOL_ACTION_INVALID, message, details=dict(details))


def blocked(message: str, **details: object) -> PageHandError:
    return PageHandError(ErrorCode.POLICY_BLOCKED, message, details=dict(details))


def _mapping(value: object, param: str) -> Mapping[str, object]:
    if not isinstance(value, Mapping):
        raise invalid(f"{param} must be an object", param=param)
    return value


def _reject_unknown(raw: Mapping[str, object], allowed: frozenset[str], param: str) -> None:
    unknown = sorted(str(key) for key in raw if str(key) not in allowed)
    if unknown:
        raise invalid(
            f"{param} has unknown fields",
            param=param,
            unknown=unknown,
            allowed=sorted(allowed),
        )


def _text(value: object, param: str, *, max_chars: int, optional: bool = False) -> str | None:
    if value is None and optional:
        return None
    if not isinstance(value, str):
        raise invalid(f"{param} must be a string", param=param)
    text = value.strip()
    if not text or len(text) > max_chars or any(ord(ch) < 32 for ch in text):
        raise invalid(f"{param} is empty or out of range", param=param, max=max_chars)
    return text


def _required(value: object, param: str, *, max_chars: int) -> str:
    text = _text(value, param, max_chars=max_chars)
    if text is None:
        raise invalid(f"{param} is required", param=param)
    return text


def _bool(value: object, param: str, default: bool) -> bool:
    if value is None:
        return default
    if not isinstance(value, bool):
        raise invalid(f"{param} must be a boolean", param=param)
    return value


def _check_ref(ref: object, *, param: str, limit: int = 64) -> str:
    if not isinstance(ref, str) or len(ref) > limit or _REF.fullmatch(ref) is None:
        raise invalid("secret reference is invalid", param=param)
    return ref


def _credential(
    raw: Mapping[str, object], *, param: str, bounds: TransportBounds
) -> tuple[str | None, str | None]:
    value = raw.get("password")
    ref = raw.get("password_ref")
    if value is not None:
        if not isinstance(value, str) or not value:
            raise invalid(f"{param} value is empty", param=param)
        if len(value.encode("utf-8")) > bounds.secret_max_bytes:
            raise PageHandError(
                ErrorCode.LIMIT_EXCEEDED,
                f"{param} exceeds the secret cap",
                details={"param": param, "max": bounds.secret_max_bytes},
            )
    if ref is not None:
        _check_ref(ref, param=param)
    if value is not None and ref is not None:
        raise invalid(f"{param} takes a value or a ref, not both", param=param)
    return (None if value is None else str(value)), (None if ref is None else str(ref))


def build_proxy(
    raw: Mapping[str, object],
    *,
    bounds: TransportBounds | None = None,
    pac_allowlist: Sequence[str] = (),
) -> ProxyConfig:
    limits = bounds or TransportBounds()
    entry = _mapping(raw, "proxy")
    _reject_unknown(entry, _PROXY_FIELDS, "proxy")
    server = _required(entry.get("server"), "server", max_chars=limits.server_max)
    scheme, host, port = _server(server)
    mode = _proxy_mode(scheme, entry.get("mode"))
    username, password, password_ref = _proxy_credentials(entry, limits)
    return ProxyConfig(
        server=server,
        host=host,
        port=port,
        mode=mode,
        username=username,
        password=password,
        password_ref=password_ref,
        bypass=_bypass(entry.get("bypass"), bounds=limits),
        fallback_direct=_bool(entry.get("fallback_direct"), "fallback_direct", False),
        pac_url=_pac(entry.get("pac_url"), pac_allowlist),
    )


def _proxy_mode(scheme: str, raw_mode: object) -> str:
    mode = scheme if raw_mode is None else _text(raw_mode, "mode", max_chars=16)
    if mode not in PROXY_MODES or mode != scheme:
        raise invalid(
            "proxy mode must match the server scheme",
            param="mode",
            mode=mode,
            scheme=scheme,
            allowed=list(PROXY_MODES),
        )
    return scheme


def _proxy_credentials(
    entry: Mapping[str, object], limits: TransportBounds
) -> tuple[str | None, str | None, str | None]:
    username = _text(entry.get("username"), "username", max_chars=256, optional=True)
    password, password_ref = _credential(entry, param="password", bounds=limits)
    if username is None and (password is not None or password_ref is not None):
        raise invalid("proxy credentials require a username", param="username")
    if username is not None and password is None and password_ref is None:
        raise invalid("proxy username requires a value or a ref", param="password")
    return username, password, password_ref


def _server(server: str) -> tuple[str, str, int]:
    parts, port = _server_parts(server)
    scheme = _server_scheme(parts)
    _no_userinfo(parts, "server")
    host = _server_host(parts)
    _server_shape(parts)
    return scheme, host, _DEFAULT_PORTS[scheme] if port is None else port


def _server_parts(server: str) -> tuple[SplitResult, int | None]:
    try:
        parts = urlsplit(server)
        return parts, parts.port
    except ValueError as exc:
        raise invalid("proxy server URL is invalid", param="server", reason="port") from exc


def _server_scheme(parts: SplitResult) -> str:
    scheme = parts.scheme.lower()
    if scheme not in PROXY_MODES:
        raise invalid(
            "proxy server scheme must be http, https or socks5",
            param="server",
            allowed=list(PROXY_MODES),
        )
    return scheme


def _server_host(parts: SplitResult) -> str:
    host = (parts.hostname or "").strip().rstrip(".")
    if not host:
        raise invalid("proxy server host is missing", param="server")
    return host.lower()


def _server_shape(parts: SplitResult) -> None:
    if parts.path not in ("", "/") or parts.query or parts.fragment:
        raise invalid("proxy server must be scheme://host[:port]", param="server")


def _no_userinfo(parts: SplitResult, param: str) -> None:
    if "@" in parts.netloc or parts.username is not None or parts.password is not None:
        raise invalid(
            "credentials must use fields, not URL userinfo",
            param=param,
            reason="userinfo_forbidden",
        )


def _bypass(value: object, *, bounds: TransportBounds) -> tuple[str, ...]:
    if value is None:
        user: list[str] = []
    elif isinstance(value, str) or not isinstance(value, Sequence):
        raise invalid("bypass must be a list of strings", param="bypass")
    else:
        user = _bypass_entries(value, bounds)
    merged = tuple(dict.fromkeys((*user, *LOOPBACK_BYPASS)))
    if len(merged) > bounds.bypass_cap:
        raise PageHandError(
            ErrorCode.LIMIT_EXCEEDED,
            "bypass out of range",
            details={"param": "bypass", "value": len(merged), "min": 0, "max": bounds.bypass_cap},
        )
    return merged


def _bypass_entries(value: Sequence[Any], bounds: TransportBounds) -> list[str]:
    user: list[str] = []
    for index, item in enumerate(value):
        entry = _required(item, f"bypass[{index}]", max_chars=bounds.bypass_entry_max)
        if any(ch in entry for ch in ", \t"):
            raise invalid(
                "bypass entries cannot contain separators",
                param="bypass",
                index=index,
            )
        if entry not in user:
            user.append(entry)
    return user


def _pac(value: object, allowlist: Sequence[str]) -> str | None:
    if value is None:
        return None
    target = _required(value, "pac_url", max_chars=2_048)
    parts = _pac_parts(target)
    allowed = {normalize_origin(item) for item in allowlist}
    if normalize_origin(f"{parts.scheme}://{parts.netloc}") not in allowed:
        raise blocked(
            "PAC URL is not in the operator allowlist",
            param="pac_url",
            reason="pac_not_allowlisted",
        )
    return target


def _pac_parts(target: str) -> SplitResult:
    try:
        parts = urlsplit(target)
    except ValueError as exc:
        raise invalid("pac_url is invalid", param="pac_url") from exc
    if parts.scheme.lower() not in {"http", "https"} or not parts.hostname:
        raise invalid("pac_url must be an absolute http(s) URL", param="pac_url")
    _no_userinfo(parts, "pac_url")
    return parts


__all__ = [
    "blocked",
    "build_proxy",
    "invalid",
]
