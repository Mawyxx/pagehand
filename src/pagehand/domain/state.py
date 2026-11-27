"""Profile state — the single owner of capture bounds, payload shape and merge.

Why: cookies and web storage are the live auth surface. If the merge rule lived
in the adapter it would drift between SQLite and Playwright paths; if bounds were
advisory the state would silently lose keys. This module is pure: no clock, no
I/O, no environment. Session storage is live-only: `storage_state` never carries
it and the payload encoder omits it on purpose (T-214).
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field, replace
from enum import StrEnum

from pagehand.domain.errors import ErrorCode, PageHandError

STATE_VERSION = 1
MAX_KEYS = 2_000
DEFAULT_VALUE_BYTES = 256 * 1024
MAX_VALUE_BYTES = 1_024 * 1024
IDB_DEFAULT_RECORDS = 100
IDB_MAX_RECORDS = 1_000
COOKIE_NAME_MAX = 256
COOKIE_DOMAIN_MAX = 253
COOKIE_PATH_MAX = 1_024
_SAME_SITE = frozenset({"Strict", "Lax", "None"})
UNSUPPORTED_REASON = "storage_state does not carry IndexedDB or CacheStorage"


class Carrier(StrEnum):
    PERSISTENT = "persistent"
    UNSUPPORTED = "unsupported"


def carrier_for_mode(context_mode: str) -> Carrier:
    return Carrier.PERSISTENT if context_mode == "persistent" else Carrier.UNSUPPORTED


def _invalid(field_name: str, reason: str) -> PageHandError:
    return PageHandError(
        ErrorCode.STATE_CORRUPT,
        "profile state record is malformed",
        details={"field": field_name, "reason": reason},
    )


def _too_large(kind: str, count: int, limit: int) -> PageHandError:
    return PageHandError(
        ErrorCode.STORAGE_TOO_LARGE,
        "profile state exceeds the capture bound",
        details={"kind": kind, "count": count, "limit": limit},
    )


def _text_field(raw: Mapping[str, object], name: str, max_bytes: int) -> str:
    value = raw.get(name)
    if not isinstance(value, str) or not value:
        raise _invalid(name, "non-empty string required")
    if len(value.encode("utf-8")) > max_bytes:
        raise _too_large(name, len(value.encode("utf-8")), max_bytes)
    return value


def _int_field(raw: Mapping[str, object], name: str, default: int) -> int:
    value = raw.get(name, default)
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise _invalid(name, "number required")
    return int(value)


def _bool_field(raw: Mapping[str, object], name: str) -> bool:
    value = raw.get(name, False)
    if not isinstance(value, bool):
        raise _invalid(name, "boolean required")
    return value


@dataclass(frozen=True, slots=True)
class Cookie:
    name: str
    value: str
    domain: str
    path: str = "/"
    expires: int = -1
    http_only: bool = False
    secure: bool = False
    same_site: str = "Lax"

    def key(self) -> tuple[str, str, str]:
        return (self.name, self.domain, self.path)


def cookie_from_payload(raw: Mapping[str, object]) -> Cookie:
    name = _text_field(raw, "name", COOKIE_NAME_MAX)
    domain = _text_field(raw, "domain", COOKIE_DOMAIN_MAX)
    path = _text_field(raw, "path", COOKIE_PATH_MAX) if raw.get("path") else "/"
    if not path.startswith("/"):
        raise _invalid("path", "must start with /")
    value = raw.get("value", "")
    if not isinstance(value, str):
        raise _invalid("value", "string required")
    same_site = raw.get("sameSite", "Lax")
    if not isinstance(same_site, str) or same_site not in _SAME_SITE:
        raise _invalid("sameSite", "Strict|Lax|None required")
    return Cookie(
        name=name,
        value=value,
        domain=domain,
        path=path,
        expires=_int_field(raw, "expires", -1),
        http_only=_bool_field(raw, "httpOnly"),
        secure=_bool_field(raw, "secure"),
        same_site=same_site,
    )


def cookie_payload(cookie: Cookie) -> dict[str, object]:
    return {
        "name": cookie.name,
        "value": cookie.value,
        "domain": cookie.domain,
        "path": cookie.path,
        "expires": cookie.expires,
        "httpOnly": cookie.http_only,
        "secure": cookie.secure,
        "sameSite": cookie.same_site,
    }


@dataclass(frozen=True, slots=True)
class OriginStorage:
    origin: str
    local: Mapping[str, str] = field(default_factory=dict)
    session: Mapping[str, str] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class CarrierState:
    carrier: Carrier = Carrier.UNSUPPORTED
    names: tuple[str, ...] = ()
    reason: str = UNSUPPORTED_REASON
    truncated: bool = False

    def persisted(self) -> bool:
        return self.carrier is Carrier.PERSISTENT


@dataclass(frozen=True, slots=True)
class StorageState:
    cookies: tuple[Cookie, ...] = ()
    origins: tuple[OriginStorage, ...] = ()
    idb: CarrierState = field(default_factory=CarrierState)
    caches: CarrierState = field(default_factory=CarrierState)
    truncated_values: int = 0
    oversized_values: int = 0


def bound_value(key: str, value: str) -> tuple[str, int]:
    """Return (value, oversized_flag); over-cap values are never silently cut."""
    if not isinstance(key, str) or not isinstance(value, str):
        raise _invalid("value", "key and value must be strings")
    size = len(value.encode("utf-8"))
    if size > MAX_VALUE_BYTES:
        raise _too_large("value", size, MAX_VALUE_BYTES)
    return value, 1 if size > DEFAULT_VALUE_BYTES else 0


def bound_items(items: Iterable[tuple[str, str]], *, kind: str) -> tuple[dict[str, str], int]:
    result: dict[str, str] = {}
    oversized = 0
    for key, value in items:
        if key not in result and len(result) >= MAX_KEYS:
            raise _too_large(kind, len(result) + 1, MAX_KEYS)
        stored, flag = bound_value(key, value)
        result[key] = stored
        oversized += flag
    return result, oversized


def bound_names(names: Iterable[str], *, kind: str) -> tuple[str, ...]:
    result: list[str] = []
    for name in names:
        if not isinstance(name, str) or not name:
            raise _invalid(kind, "non-empty name required")
        result.append(name)
    if len(result) > IDB_MAX_RECORDS:
        raise _too_large(kind, len(result), IDB_MAX_RECORDS)
    return tuple(result)


def _merge_cookie(disk: Cookie, live: Cookie) -> Cookie:
    """Live wins; a positive expiry is the later of the two (never shortened)."""
    if live.expires <= 0 or disk.expires <= 0:
        expires = live.expires
    else:
        expires = max(live.expires, disk.expires)
    return replace(live, expires=expires)


def _merge_cookies(
    disk: tuple[Cookie, ...],
    live: tuple[Cookie, ...],
    deleted: set[tuple[str, str, str]],
    *,
    live_authoritative: bool = True,
) -> tuple[Cookie, ...]:
    """The live context is authorititative for cookies once it is hydrated.

    Before hydration an empty live snapshot is an omission, not a deletion.
    """
    disk_by_key = {cookie.key(): cookie for cookie in disk}
    merged: dict[tuple[str, str, str], Cookie] = {}
    if not live_authoritative:
        merged.update({key: cookie for key, cookie in disk_by_key.items() if key not in deleted})
    for cookie in live:
        if cookie.key() in deleted:
            continue
        existing = disk_by_key.get(cookie.key())
        merged[cookie.key()] = cookie if existing is None else _merge_cookie(existing, cookie)
    return tuple(merged[key] for key in sorted(merged))


def _merge_origins(
    disk: tuple[OriginStorage, ...], live: tuple[OriginStorage, ...]
) -> tuple[OriginStorage, ...]:
    merged = {item.origin: item for item in disk}
    for item in live:
        merged[item.origin] = item
    return tuple(merged[key] for key in sorted(merged))


def merge_state(
    disk: StorageState,
    live: StorageState,
    *,
    deleted_cookies: Iterable[tuple[str, str, str]] = (),
    live_authoritative: bool = True,
) -> StorageState:
    """Live wins per cookie key/local key; live deletions propagate to disk.

    An origin captured live is authoritative for that origin, so a key absent
    from the live snapshot is a deletion, not an omission. Disk-only origins are
    kept because the session may not have visited them yet.

    `live_authoritative=False` is the pre-hydration open path: the context has
    not been restored from disk yet, so an empty live snapshot must not erase
    persisted cookies. IDB/cache carriers likewise fall back to disk when the
    live carrier is unsupported.
    """
    idb = live.idb if live.idb.persisted() or live_authoritative else disk.idb
    caches = live.caches if live.caches.persisted() or live_authoritative else disk.caches
    return StorageState(
        cookies=_merge_cookies(
            disk.cookies,
            live.cookies,
            set(deleted_cookies),
            live_authoritative=live_authoritative,
        ),
        origins=_merge_origins(disk.origins, live.origins),
        idb=idb,
        caches=caches,
        truncated_values=disk.truncated_values + live.truncated_values,
        oversized_values=disk.oversized_values + live.oversized_values,
    )
