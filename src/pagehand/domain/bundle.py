"""Portable bundle format — pure envelope parsing, manifest and state subsetting.

Why: an export is a contract with another machine. The manifest is deliberately
value-free (counts only), the ciphertext is bound to that manifest through AAD,
and a version bump is the only way the format can change. This module owns the
format so the application never re-implements byte offsets.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from dataclasses import dataclass

from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.state import Carrier, CarrierState, OriginStorage, StorageState

BUNDLE_MAGIC = b"PHB1"
BUNDLE_VERSION = 1
BUNDLE_FORMAT = "pagehand-bundle"
BUNDLE_KINDS = frozenset({"profile", "state"})
BUNDLE_INCLUDES = frozenset({"cookies", "local_storage", "indexed_db", "caches"})
SALT_BYTES = 16
MAX_BUNDLE_BYTES = 64 * 1024 * 1024
_HEADER = len(BUNDLE_MAGIC) + 1 + SALT_BYTES + 4


@dataclass(frozen=True, slots=True)
class BundleManifest:
    kind: str
    profile_id: str
    name: str
    created_ms: int
    counts: Mapping[str, int]
    include: tuple[str, ...] = tuple(sorted(BUNDLE_INCLUDES))
    version: int = BUNDLE_VERSION

    def payload(self) -> dict[str, object]:
        return {
            "format": BUNDLE_FORMAT,
            "version": self.version,
            "kind": self.kind,
            "profile_id": self.profile_id,
            "name": self.name,
            "created_ms": self.created_ms,
            "counts": {key: int(self.counts[key]) for key in sorted(self.counts)},
            "include": list(self.include),
        }


def manifest_bytes(manifest: BundleManifest) -> bytes:
    return json.dumps(
        manifest.payload(), sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode("utf-8")


def manifest_aad(encoded: bytes) -> bytes:
    return b"pagehand:bundle:v1:" + encoded


def _corrupt(reason: str) -> PageHandError:
    return PageHandError(
        ErrorCode.STATE_CORRUPT,
        "state bundle is malformed",
        details={"reason": reason},
    )


def _int(raw: Mapping[str, object], key: str) -> int:
    value = raw.get(key)
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise _corrupt(f"{key} must be a non-negative integer")
    return value


def _str(raw: Mapping[str, object], key: str) -> str:
    value = raw.get(key)
    if not isinstance(value, str) or not value:
        raise _corrupt(f"{key} must be a non-empty string")
    return value


def _include(raw: object) -> tuple[str, ...]:
    if raw is None:
        return tuple(sorted(BUNDLE_INCLUDES))
    if not isinstance(raw, list):
        raise _corrupt("include must be a list")
    values = {str(item) for item in raw}
    if not values <= BUNDLE_INCLUDES:
        raise _corrupt(f"include must be a subset of {sorted(BUNDLE_INCLUDES)}")
    return tuple(sorted(values))


def parse_manifest(encoded: bytes) -> BundleManifest:
    try:
        loaded = json.loads(encoded)
    except (UnicodeDecodeError, ValueError) as exc:
        raise _corrupt("manifest is not JSON") from exc
    if not isinstance(loaded, Mapping):
        raise _corrupt("manifest is not an object")
    if loaded.get("format") != BUNDLE_FORMAT:
        raise _corrupt("bundle format marker is missing")
    version = loaded.get("version")
    if version != BUNDLE_VERSION:
        raise PageHandError(
            ErrorCode.STATE_VERSION_UNSUPPORTED,
            "bundle version is not supported",
            details={"version": version, "supported": BUNDLE_VERSION},
        )
    kind = _str(loaded, "kind")
    if kind not in BUNDLE_KINDS:
        raise _corrupt(f"kind must be one of {sorted(BUNDLE_KINDS)}")
    counts_raw = loaded.get("counts")
    if not isinstance(counts_raw, Mapping):
        raise _corrupt("counts must be an object")
    counts: dict[str, int] = {}
    for key in sorted(BUNDLE_INCLUDES):
        counts[key] = _int(counts_raw, key)
    return BundleManifest(
        kind=kind,
        profile_id=_str(loaded, "profile_id"),
        name=_str(loaded, "name"),
        created_ms=_int(loaded, "created_ms"),
        counts=counts,
        include=_include(loaded.get("include")),
    )


def split_bundle(blob: bytes) -> tuple[BundleManifest, bytes, bytes, bytes, bytes]:
    """Return (manifest, salt, nonce, ciphertext, manifest_bytes)."""
    if not isinstance(blob, bytes) or not blob.startswith(BUNDLE_MAGIC):
        raise _corrupt("bundle magic is missing")
    if len(blob) > MAX_BUNDLE_BYTES:
        raise PageHandError(
            ErrorCode.STORAGE_TOO_LARGE,
            "bundle exceeds the size cap",
            details={"bytes": len(blob), "limit": MAX_BUNDLE_BYTES},
        )
    if len(blob) < _HEADER + 1:
        raise _corrupt("bundle header is truncated")
    version = blob[len(BUNDLE_MAGIC)]
    if version != BUNDLE_VERSION:
        raise PageHandError(
            ErrorCode.STATE_VERSION_UNSUPPORTED,
            "bundle version is not supported",
            details={"version": version, "supported": BUNDLE_VERSION},
        )
    offset = len(BUNDLE_MAGIC) + 1
    salt = blob[offset : offset + SALT_BYTES]
    offset += SALT_BYTES
    declared = int.from_bytes(blob[offset : offset + 4], "big")
    offset += 4
    if declared <= 0 or len(blob) < offset + declared + 12 + 1:
        raise _corrupt("bundle body is truncated")
    encoded = blob[offset : offset + declared]
    offset += declared
    nonce = blob[offset : offset + 12]
    ciphertext = blob[offset + 12 :]
    if not ciphertext:
        raise _corrupt("bundle ciphertext is empty")
    return parse_manifest(encoded), salt, nonce, ciphertext, encoded


def compose_bundle(
    manifest: BundleManifest, *, salt: bytes, nonce: bytes, ciphertext: bytes
) -> bytes:
    if len(salt) != SALT_BYTES or len(nonce) != 12 or not ciphertext:
        raise _corrupt("bundle components have invalid lengths")
    encoded = manifest_bytes(manifest)
    return (
        BUNDLE_MAGIC
        + bytes([BUNDLE_VERSION])
        + salt
        + len(encoded).to_bytes(4, "big")
        + encoded
        + nonce
        + ciphertext
    )


def payload_counts(state: StorageState) -> dict[str, int]:
    return {
        "cookies": len(state.cookies),
        "local_storage": sum(len(item.local) for item in state.origins),
        "indexed_db": len(state.idb.names),
        "caches": len(state.caches.names),
    }


def _unsupported(reason: str) -> CarrierState:
    return CarrierState(carrier=Carrier.UNSUPPORTED, reason=reason)


def merge_bundle(disk: StorageState, incoming: StorageState) -> StorageState:
    """Portable merge: union of keys; the bundle wins per key, never deletes."""
    cookies = {cookie.key(): cookie for cookie in disk.cookies}
    for cookie in incoming.cookies:
        cookies[cookie.key()] = cookie
    origins: dict[str, OriginStorage] = {item.origin: item for item in disk.origins}
    for item in incoming.origins:
        existing = origins.get(item.origin)
        merged_local = {} if existing is None else dict(existing.local)
        merged_local.update(item.local)
        origins[item.origin] = OriginStorage(origin=item.origin, local=merged_local, session={})
    idb = incoming.idb if incoming.idb.persisted() else disk.idb
    caches = incoming.caches if incoming.caches.persisted() else disk.caches
    return StorageState(
        cookies=tuple(cookies[key] for key in sorted(cookies)),
        origins=tuple(origins[key] for key in sorted(origins)),
        idb=idb,
        caches=caches,
        truncated_values=disk.truncated_values + incoming.truncated_values,
        oversized_values=disk.oversized_values + incoming.oversized_values,
    )


def state_subset(state: StorageState, include: Iterable[str]) -> StorageState:
    chosen = set(include)
    if not chosen <= BUNDLE_INCLUDES:
        raise PageHandError(
            ErrorCode.TOOL_ACTION_INVALID,
            "include must name cookies, local_storage, indexed_db or caches",
            details={"allowed": sorted(BUNDLE_INCLUDES)},
        )
    cookies = state.cookies if "cookies" in chosen else ()
    origins = state.origins if "local_storage" in chosen else ()
    idb = state.idb if "indexed_db" in chosen else _unsupported("excluded from bundle")
    caches = state.caches if "caches" in chosen else _unsupported("excluded from bundle")
    return StorageState(
        cookies=cookies,
        origins=origins,
        idb=idb,
        caches=caches,
        truncated_values=state.truncated_values,
        oversized_values=state.oversized_values,
    )
