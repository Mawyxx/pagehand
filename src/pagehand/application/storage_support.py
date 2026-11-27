"""Shared validation and state-shaping helpers for the state tools.

Why a separate module: cookies, web storage and carriers share bounds and origin
rules; keeping them in one owner avoids three slightly different validators.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import NoReturn

from pagehand.application.session import Session
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.secret import normalize_origin, origin_of_url
from pagehand.domain.state import (
    Cookie,
    OriginStorage,
    StorageState,
    cookie_from_payload,
)

MAX_ORIGIN_CHARS = 2_048
MAX_COOKIE_IMPORT = 1_000
MAX_KEY_CHARS = 256
LOCAL = "local"
SESSION = "session"
_KINDS = {"local", "local_storage", "session", "session_storage"}


@dataclass(frozen=True, slots=True)
class StorageTarget:
    profile_id: str
    session: Session | None
    live_override: bool = False

    @property
    def live(self) -> bool:
        return self.session is not None


def storage_kind(raw: str) -> str:
    if raw not in _KINDS:
        raise PageHandError(
            ErrorCode.TOOL_ACTION_INVALID,
            "storage kind must be local or session",
            details={"param": "storage", "allowed": ["local", "session"]},
        )
    return SESSION if raw.startswith("session") else LOCAL


def require_origin(raw: str) -> str:
    if not isinstance(raw, str) or not raw or len(raw) > MAX_ORIGIN_CHARS:
        raise PageHandError(
            ErrorCode.TOOL_ACTION_INVALID,
            "origin must be a non-empty string",
            details={"param": "origin", "max": MAX_ORIGIN_CHARS},
        )
    return normalize_origin(raw)


def require_key(key: object) -> str:
    if not isinstance(key, str) or not key or len(key) > MAX_KEY_CHARS:
        raise PageHandError(
            ErrorCode.TOOL_ACTION_INVALID,
            "storage key must be 1-256 characters",
            details={"param": "key", "max": MAX_KEY_CHARS},
        )
    return key


def validate_cookie(raw: object) -> Cookie:
    if not isinstance(raw, Mapping):
        raise PageHandError(
            ErrorCode.TOOL_ACTION_INVALID,
            "cookie must be an object",
            details={"param": "cookie"},
        )
    try:
        return cookie_from_payload(raw)
    except PageHandError as exc:
        if exc.code is ErrorCode.STATE_CORRUPT:
            raise PageHandError(
                ErrorCode.TOOL_ACTION_INVALID,
                "cookie is malformed",
                details={"param": "cookie", "field": exc.details.get("field")},
            ) from exc
        raise


def cookie_input(raw: object) -> list[Cookie]:
    if isinstance(raw, Mapping):
        raw = raw.get("cookies")
    if not isinstance(raw, list) or not raw:
        raise PageHandError(
            ErrorCode.TOOL_ACTION_INVALID,
            "cookies must be a non-empty list or a storage_state object",
            details={"param": "cookies"},
        )
    if len(raw) > MAX_COOKIE_IMPORT:
        raise PageHandError(
            ErrorCode.TOOL_ACTION_INVALID,
            "too many cookies in one import",
            details={"param": "cookies", "max": MAX_COOKIE_IMPORT},
        )
    return [validate_cookie(item) for item in raw]


def with_cookies(state: StorageState, cookies: Iterable[Cookie]) -> StorageState:
    ordered = tuple(sorted(cookies, key=lambda item: item.key()))
    return StorageState(
        cookies=ordered,
        origins=state.origins,
        idb=state.idb,
        caches=state.caches,
        truncated_values=state.truncated_values,
        oversized_values=state.oversized_values,
    )


def origin_local(state: StorageState, origin: str) -> Mapping[str, str]:
    for item in state.origins:
        if item.origin == origin:
            return item.local
    return {}


def with_local(state: StorageState, origin: str, items: Mapping[str, str]) -> StorageState:
    updated: list[OriginStorage] = []
    found = False
    for item in state.origins:
        if item.origin == origin:
            updated.append(OriginStorage(origin=origin, local=dict(items), session={}))
            found = True
        else:
            updated.append(item)
    if not found:
        updated.append(OriginStorage(origin=origin, local=dict(items), session={}))
    return StorageState(
        cookies=state.cookies,
        origins=tuple(sorted(updated, key=lambda entry: entry.origin)),
        idb=state.idb,
        caches=state.caches,
        truncated_values=state.truncated_values,
        oversized_values=state.oversized_values,
    )


def single_origin(state: StorageState) -> str:
    origins = [item.origin for item in state.origins]
    if len(origins) != 1:
        raise PageHandError(
            ErrorCode.TOOL_ACTION_INVALID,
            "origin is required when the profile has zero or multiple origins",
            details={"param": "origin", "origins": origins},
        )
    return origins[0]


def page_origin(session: Session) -> str:
    origin = origin_of_url(session.page.url)
    if not origin:
        raise PageHandError(
            ErrorCode.TOOL_ACTION_INVALID,
            "the live page has no http(s) origin",
            details={"param": "origin"},
        )
    return origin


def items_payload(
    kind: str, origin: str, items: Mapping[str, str], source: str
) -> dict[str, object]:
    return {
        "storage": kind,
        "origin": origin,
        "items": dict(sorted(items.items())),
        "count": len(items),
        "live_source": source,
    }


def no_state() -> NoReturn:
    raise PageHandError(
        ErrorCode.CONFIG_INVALID,
        "state persistence is not configured",
        details={"reason": "no_state_backend"},
    )


def session_only() -> NoReturn:
    raise PageHandError(
        ErrorCode.TOOL_ACTION_INVALID,
        "sessionStorage is live-only and cannot be read or written from disk",
        details={"param": "storage", "reason": "live_only"},
    )
