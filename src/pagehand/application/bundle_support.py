"""Bundle parsing and carrier policy — helpers kept out of the service file."""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING

from pagehand.application.audit import AuditLog, AuditRecord
from pagehand.application.state import LoadedCheckpoint
from pagehand.domain.bundle import split_bundle
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.profile import Profile
from pagehand.domain.state import StorageState
from pagehand.domain.state_payload import parse_state_payload
from pagehand.ports.bundles import BundleStore

if TYPE_CHECKING:
    from pagehand.application.profiles import ProfilesService


def require_carriers(state: StorageState, chosen: list[str], *, explicit: bool) -> None:
    if not explicit:
        return
    if "indexed_db" in chosen and not state.idb.persisted():
        raise PageHandError(
            ErrorCode.IDB_EXPORT_UNSUPPORTED,
            "ephemeral profiles cannot export IndexedDB",
            details={"carrier": state.idb.carrier.value, "reason": state.idb.reason},
        )
    if "caches" in chosen and not state.caches.persisted():
        raise PageHandError(
            ErrorCode.IDB_EXPORT_UNSUPPORTED,
            "ephemeral profiles cannot export CacheStorage",
            details={"carrier": state.caches.carrier.value, "reason": state.caches.reason},
        )


def assert_importable(
    profiles: ProfilesService, profile: Profile, *, allow_persisted: bool
) -> None:
    """One guard for both import routes: a live context wins over the vault."""
    live = profiles.live_session(profile.profile_id)
    if live is not None and not allow_persisted:
        raise PageHandError(
            ErrorCode.PROFILE_BUSY,
            "import targets a live profile; pass allow_persisted=true to write the vault",
            details={
                "profile_id": profile.profile_id,
                "session_id": live.session_id,
                "recoverable": True,
                "hint": "close the session or pass allow_persisted=true",
            },
        )


def payload_object(raw: bytes) -> Mapping[str, object]:
    try:
        loaded = json.loads(raw)
    except (UnicodeDecodeError, ValueError) as exc:
        raise PageHandError(ErrorCode.STATE_CORRUPT, "bundle payload is not JSON") from exc
    if not isinstance(loaded, Mapping):
        raise PageHandError(ErrorCode.STATE_CORRUPT, "bundle payload is not an object")
    return loaded


def state_from_payload(payload: Mapping[str, object]) -> StorageState:
    raw = payload.get("state")
    if not isinstance(raw, Mapping):
        raise PageHandError(ErrorCode.STATE_CORRUPT, "bundle has no state object")
    return parse_state_payload(raw)


def profile_payload(profile: Profile) -> dict[str, object]:
    return {
        "profile_id": profile.profile_id,
        "name": profile.name,
        "created_ms": profile.created_ms,
    }


def checkpoint_metadata(
    incoming: object, loaded: LoadedCheckpoint | None
) -> tuple[str, tuple[str, ...]]:
    last_url = "" if loaded is None else loaded.checkpoint.last_url
    tabs = () if loaded is None else loaded.checkpoint.tabs
    if not isinstance(incoming, Mapping):
        return last_url, tabs
    if "last_url" in incoming:
        url = incoming.get("last_url")
        if not isinstance(url, str) or len(url) > 8_192:
            raise PageHandError(ErrorCode.STATE_CORRUPT, "bundle checkpoint URL is invalid")
        last_url = url
    if "tabs" in incoming:
        tab_list = incoming.get("tabs")
        if not isinstance(tab_list, list) or len(tab_list) > 100:
            raise PageHandError(ErrorCode.STATE_CORRUPT, "bundle checkpoint tabs are invalid")
        if any(not isinstance(item, str) or len(item) > 8_192 for item in tab_list):
            raise PageHandError(ErrorCode.STATE_CORRUPT, "bundle checkpoint tab is invalid")
        tabs = tuple(str(item) for item in tab_list)
    return last_url, tabs


def checkpoint_payload(loaded: LoadedCheckpoint | None) -> dict[str, object]:
    if loaded is None:
        return {"last_url": "", "tabs": [], "consistent": True, "auth_epoch": 0}
    return {
        "last_url": loaded.checkpoint.last_url,
        "tabs": list(loaded.checkpoint.tabs),
        "consistent": loaded.checkpoint.consistent,
        "auth_epoch": loaded.checkpoint.auth_epoch,
    }


def checkpoint_auth_epoch(incoming: object, loaded: LoadedCheckpoint | None) -> int:
    """The epoch the incoming bundle was written under (T-390)."""
    fallback = 0 if loaded is None else loaded.checkpoint.auth_epoch
    if not isinstance(incoming, Mapping) or "auth_epoch" not in incoming:
        return fallback
    value = incoming.get("auth_epoch")
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise PageHandError(ErrorCode.STATE_CORRUPT, "bundle auth epoch is invalid")
    return value


def read_bundle_manifest(store: BundleStore, ref: str) -> dict[str, object]:
    manifest, _salt, _nonce, _ciphertext, _encoded = split_bundle(store.read(ref))
    return manifest.payload()


def audit_bundle(audit: AuditLog | None, action: str, ref: str, kind: str, profile_id: str) -> None:
    if audit is None:
        return
    audit.record(
        AuditRecord(
            seq=0,
            tool="page_profile",
            action=action,
            session_id=None,
            element_id=None,
            snapshot_id=None,
            duration_ms=0,
            result=f"bundle:{kind}:{profile_id}:{Path(ref).name}",
        )
    )
