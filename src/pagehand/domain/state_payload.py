"""State payload encoding, parsing, bounds and budget (companion to domain.state).

Why split: the value model/merge owner and the serialized envelope each stay under the
300-line cap; the envelope imports the model types rather than duplicating them.
"""

from __future__ import annotations

import json
import zlib
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace

from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.state import (
    Carrier,
    CarrierState,
    Cookie,
    OriginStorage,
    StorageState,
    _invalid,
    _text_field,
    bound_items,
    bound_names,
    cookie_from_payload,
    cookie_payload,
)

DEFAULT_BUDGET_BYTES = 5 * 1024 * 1024
MAX_BUDGET_BYTES = 64 * 1024 * 1024
_MAGIC = b"PHZ1"


def carrier_payload(state: CarrierState) -> dict[str, object]:
    return {
        "carrier": state.carrier.value,
        "names": list(state.names),
        "reason": state.reason,
        "truncated": state.truncated,
    }


def state_payload(state: StorageState) -> dict[str, object]:
    """Encodable state. `session` is deliberately absent: never persisted."""
    return {
        "cookies": [cookie_payload(cookie) for cookie in state.cookies],
        "origins": [
            {
                "origin": item.origin,
                "local": [[key, value] for key, value in sorted(item.local.items())],
            }
            for item in state.origins
        ],
        "idb": carrier_payload(state.idb),
        "caches": carrier_payload(state.caches),
        "truncated_values": state.truncated_values,
        "oversized_values": state.oversized_values,
    }


def _parse_carrier(raw: object, field_name: str) -> CarrierState:
    if not isinstance(raw, Mapping):
        raise _invalid(field_name, "object required")
    carrier = raw.get("carrier")
    if carrier not in {item.value for item in Carrier}:
        raise _invalid(field_name, "persistent|unsupported required")
    names_raw = raw.get("names", [])
    if not isinstance(names_raw, list):
        raise _invalid(field_name, "names list required")
    names = bound_names(names_raw, kind=field_name) if names_raw else ()
    reason = raw.get("reason", "")
    if not isinstance(reason, str):
        raise _invalid(field_name, "reason string required")
    truncated = raw.get("truncated", False)
    if not isinstance(truncated, bool):
        raise _invalid(field_name, "truncated boolean required")
    return CarrierState(Carrier(str(carrier)), tuple(names), reason, truncated)


def _parse_origins(raw: object) -> tuple[tuple[OriginStorage, ...], int]:
    if not isinstance(raw, list):
        raise _invalid("origins", "list required")
    origins: list[OriginStorage] = []
    oversized = 0
    for item in raw:
        if not isinstance(item, Mapping):
            raise _invalid("origins", "object required")
        origin = _text_field(item, "origin", 2_048)
        entries = item.get("local", [])
        if not isinstance(entries, list):
            raise _invalid("local", "list required")
        pairs: list[tuple[str, str]] = []
        for pair in entries:
            if not isinstance(pair, list) or len(pair) != 2:
                raise _invalid("local", "pair required")
            pairs.append((str(pair[0]), str(pair[1])))
        local, flag = bound_items(pairs, kind="local")
        oversized += flag
        origins.append(OriginStorage(origin=origin, local=local, session={}))
    return tuple(origins), oversized


def parse_state_payload(raw: object) -> StorageState:
    if not isinstance(raw, Mapping):
        raise _invalid("state", "object required")
    cookies_raw = raw.get("cookies", [])
    if not isinstance(cookies_raw, list):
        raise _invalid("cookies", "list required")
    cookies: list[Cookie] = []
    for item in cookies_raw:
        if not isinstance(item, Mapping):
            raise _invalid("cookies", "object required")
        cookies.append(cookie_from_payload(item))
    origins, oversized = _parse_origins(raw.get("origins", []))
    truncated = raw.get("truncated_values", 0)
    if not isinstance(truncated, int) or isinstance(truncated, bool):
        raise _invalid("truncated_values", "integer required")
    return StorageState(
        cookies=tuple(cookies),
        origins=origins,
        idb=_parse_carrier(raw.get("idb") or carrier_payload(CarrierState()), "idb"),
        caches=_parse_carrier(raw.get("caches") or carrier_payload(CarrierState()), "caches"),
        truncated_values=max(0, truncated),
        oversized_values=oversized,
    )


@dataclass(frozen=True, slots=True)
class StateBudget:
    max_bytes: int = DEFAULT_BUDGET_BYTES

    def __post_init__(self) -> None:
        if self.max_bytes <= 0 or self.max_bytes > MAX_BUDGET_BYTES:
            raise PageHandError(
                ErrorCode.TOOL_ACTION_INVALID,
                "state budget is out of range",
                details={"param": "state_budget_bytes", "max": MAX_BUDGET_BYTES},
            )


def state_breakdown(state: StorageState) -> dict[str, int]:
    cookies = sum(
        len(cookie.name) + len(cookie.value) + len(cookie.domain) + len(cookie.path)
        for cookie in state.cookies
    )
    local = sum(
        len(key) + len(value) for origin in state.origins for key, value in origin.local.items()
    )
    return {
        "cookies": cookies,
        "local_storage": local,
        "indexed_db": sum(len(name) for name in state.idb.names),
        "caches": sum(len(name) for name in state.caches.names),
    }


def enforce_budget(
    state: StorageState, budget: StateBudget, *, stored_bytes: int | None = None
) -> dict[str, int]:
    breakdown = state_breakdown(state)
    measured = sum(breakdown.values()) if stored_bytes is None else stored_bytes
    if measured > budget.max_bytes:
        raise PageHandError(
            ErrorCode.STORAGE_TOO_LARGE,
            "profile state exceeds its budget; prune explicitly",
            details={
                "breakdown": breakdown,
                "stored_bytes": measured,
                "budget_bytes": budget.max_bytes,
            },
        )
    return breakdown


def compress_state(raw: bytes) -> bytes:
    return _MAGIC + zlib.compress(raw, 6)


def decompress_state(blob: bytes) -> bytes:
    if not isinstance(blob, bytes | bytearray) or not bytes(blob).startswith(_MAGIC):
        raise PageHandError(ErrorCode.STATE_CORRUPT, "state blob has no compression header")
    try:
        return zlib.decompress(bytes(blob)[len(_MAGIC) :])
    except zlib.error as exc:
        raise PageHandError(ErrorCode.STATE_CORRUPT, "state blob is not valid zlib") from exc


def encode_payload(state: StorageState) -> bytes:
    body = json.dumps(
        state_payload(state), sort_keys=True, separators=(",", ":"), ensure_ascii=False
    )
    return compress_state(body.encode("utf-8"))


def prune_state(
    state: StorageState,
    *,
    origins: Iterable[str] = (),
    carriers: Iterable[str] = (),
) -> StorageState:
    """Explicit prune; nothing disappears unless the caller names it (T-333)."""
    drop_origins = set(origins)
    drop_carriers = set(carriers)
    idb = state.idb
    caches = state.caches
    if "idb" in drop_carriers:
        idb = CarrierState(carrier=Carrier.UNSUPPORTED, reason="pruned explicitly")
    if "caches" in drop_carriers:
        caches = CarrierState(carrier=Carrier.UNSUPPORTED, reason="pruned explicitly")
    kept = tuple(item for item in state.origins if item.origin not in drop_origins)
    if "local_storage" in drop_carriers:
        kept = tuple(replace(item, local={}) for item in kept)
    return replace(state, origins=kept, idb=idb, caches=caches)
