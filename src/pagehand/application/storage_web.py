"""Web storage tools — localStorage and live-only sessionStorage.

Why a mixin: cookie/persistence ownership stays in `StorageService`; this module
only shapes origin-keyed maps and applies the shared bounds.
"""

from __future__ import annotations

from collections.abc import Callable

from pagehand.application.state import LoadedCheckpoint
from pagehand.application.storage_support import (
    StorageTarget,
    items_payload,
    origin_local,
    page_origin,
    require_key,
    require_origin,
    session_only,
    single_origin,
    storage_kind,
    with_local,
)
from pagehand.domain.checkpoint import Checkpoint
from pagehand.domain.state import StorageState, bound_items, bound_value
from pagehand.ports.clock import Clock
from pagehand.ports.storage import StorageOps


class StorageWebMixin:
    _ops: StorageOps
    _clock: Clock
    _loaded: Callable[[str], LoadedCheckpoint | None]
    persist: Callable[[str, StorageState, LoadedCheckpoint | None], Checkpoint]
    audit_state: Callable[[str, StorageTarget, str], None]

    async def storage_list(
        self, target: StorageTarget, *, kind: str, origin: str | None
    ) -> dict[str, object]:
        chosen = storage_kind(kind)
        session = target.session
        profile_id = target.profile_id
        if chosen == "session" and session is None:
            session_only()
        if session is not None:
            requested = require_origin(origin or page_origin(session))
            raw = await self._ops.storage_items(session.page, kind=chosen, origin=requested)
            items, _flag = bound_items(raw.items(), kind=f"{chosen}_storage")
            return items_payload(chosen, requested, items, "live")
        loaded = self._loaded(profile_id)
        state = StorageState() if loaded is None else loaded.state
        if origin is None:
            origins = [{"origin": item.origin, "items": dict(item.local)} for item in state.origins]
            return {
                "storage": chosen,
                "origins": origins,
                "count": len(origins),
                "live_source": "persisted",
            }
        items, _flag = bound_items(
            origin_local(state, require_origin(origin)).items(), kind=f"{chosen}_storage"
        )
        return items_payload(chosen, origin, items, "persisted")

    async def storage_get(
        self, target: StorageTarget, *, kind: str, origin: str | None, key: str
    ) -> dict[str, object]:
        chosen = storage_kind(kind)
        require_key(key)
        session = target.session
        profile_id = target.profile_id
        if chosen == "session" and session is None:
            session_only()
        if session is not None:
            requested = require_origin(origin or page_origin(session))
            items = await self._ops.storage_items(session.page, kind=chosen, origin=requested)
            value = items.get(key)
            source = "live"
        else:
            loaded = self._loaded(profile_id)
            if loaded is None:
                return {"key": key, "found": False, "value": None, "live_source": "persisted"}
            selected = require_origin(origin or single_origin(loaded.state))
            value = origin_local(loaded.state, selected).get(key)
            source = "persisted"
        if value is not None:
            bound_value(key, value)
        return {"key": key, "found": value is not None, "value": value, "live_source": source}

    async def storage_set(
        self, target: StorageTarget, *, kind: str, origin: str | None, key: str, value: str
    ) -> dict[str, object]:
        chosen = storage_kind(kind)
        require_key(key)
        _stored, oversized = bound_value(key, value)
        session = target.session
        profile_id = target.profile_id
        if chosen == "session" and session is None:
            session_only()
        if session is not None:
            requested = require_origin(origin or page_origin(session))
            await self._ops.storage_set(
                session.page, kind=chosen, origin=requested, key=key, value=value
            )
            self.audit_state("storage_set", target, f"{chosen}:{key}")
            return {"key": key, "oversized": bool(oversized), "live_source": "live"}
        loaded = self._loaded(profile_id)
        state = StorageState() if loaded is None else loaded.state
        selected = require_origin(origin or (single_origin(state) if state.origins else ""))
        local = dict(origin_local(state, selected))
        local[key] = value
        saved = self.persist(profile_id, with_local(state, selected, local), loaded)
        self.audit_state("storage_set", target, f"{chosen}:{key}")
        return {
            "key": key,
            "oversized": bool(oversized),
            "checkpoint_seq": saved.seq,
            "live_source": "persisted",
        }

    async def storage_delete(
        self, target: StorageTarget, *, kind: str, origin: str | None, key: str
    ) -> dict[str, object]:
        chosen = storage_kind(kind)
        require_key(key)
        session = target.session
        profile_id = target.profile_id
        if chosen == "session" and session is None:
            session_only()
        if session is not None:
            requested = require_origin(origin or page_origin(session))
            deleted = await self._ops.storage_delete(
                session.page, kind=chosen, origin=requested, key=key
            )
            self.audit_state("storage_delete", target, f"{chosen}:{key}")
            return {"deleted": deleted, "live_source": "live"}
        loaded = self._loaded(profile_id)
        if loaded is None:
            return {"deleted": False, "live_source": "persisted"}
        selected = require_origin(origin or single_origin(loaded.state))
        local = dict(origin_local(loaded.state, selected))
        deleted = local.pop(key, None) is not None
        saved = self.persist(profile_id, with_local(loaded.state, selected, local), loaded)
        self.audit_state("storage_delete", target, f"{chosen}:{key}")
        return {
            "deleted": deleted,
            "checkpoint_seq": saved.seq,
            "live_source": "persisted",
        }

    async def storage_clear(
        self, target: StorageTarget, *, kind: str, origin: str | None
    ) -> dict[str, object]:
        chosen = storage_kind(kind)
        session = target.session
        profile_id = target.profile_id
        if chosen == "session" and session is None:
            session_only()
        if session is not None:
            requested = require_origin(origin or page_origin(session))
            cleared = await self._ops.storage_clear(session.page, kind=chosen, origin=requested)
            self.audit_state("storage_clear", target, f"{chosen}:all")
            return {"cleared": cleared, "live_source": "live"}
        loaded = self._loaded(profile_id)
        if loaded is None:
            return {"cleared": 0, "live_source": "persisted"}
        selected = require_origin(origin or single_origin(loaded.state))
        cleared = len(origin_local(loaded.state, selected))
        saved = self.persist(profile_id, with_local(loaded.state, selected, {}), loaded)
        self.audit_state("storage_clear", target, f"{chosen}:all")
        return {
            "cleared": cleared,
            "checkpoint_seq": saved.seq,
            "live_source": "persisted",
        }
