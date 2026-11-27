"""IndexedDB and CacheStorage tools — persistent-only, bounded, carrier honest.

Why: `storage_state` cannot carry these stores. An ephemeral profile must say
`IDB_EXPORT_UNSUPPORTED` instead of returning an empty success, and every read is
bounded so a large database cannot exhaust the context.
"""

from __future__ import annotations

import json

from pagehand.application.session import Session
from pagehand.application.storage_support import (
    StorageTarget,
    page_origin,
    require_origin,
)
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.state import IDB_DEFAULT_RECORDS, IDB_MAX_RECORDS, MAX_VALUE_BYTES
from pagehand.ports.storage import StorageOps

_NAME_MAX = 256


def record_limit(raw: int | None) -> int:
    chosen = IDB_DEFAULT_RECORDS if raw is None else raw
    if isinstance(chosen, bool) or not isinstance(chosen, int) or chosen < 1:
        raise PageHandError(
            ErrorCode.TOOL_ACTION_INVALID,
            "limit must be a positive integer",
            details={"param": "limit", "max": IDB_MAX_RECORDS},
        )
    if chosen > IDB_MAX_RECORDS:
        raise PageHandError(
            ErrorCode.TOOL_ACTION_INVALID,
            "limit exceeds the record cap",
            details={"param": "limit", "max": IDB_MAX_RECORDS},
        )
    return chosen


def require_name(raw: object, *, param: str) -> str:
    if not isinstance(raw, str) or not raw or len(raw) > _NAME_MAX:
        raise PageHandError(
            ErrorCode.TOOL_ACTION_INVALID,
            f"{param} must be 1-{_NAME_MAX} characters",
            details={"param": param},
        )
    return raw


def bounded_value(value: object) -> object:
    try:
        encoded = json.dumps(value, ensure_ascii=False).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise PageHandError(
            ErrorCode.TOOL_ACTION_INVALID,
            "indexedDB value must be JSON-serializable",
            details={"param": "value"},
        ) from exc
    if len(encoded) > MAX_VALUE_BYTES:
        raise PageHandError(
            ErrorCode.STORAGE_TOO_LARGE,
            "indexedDB value exceeds the value cap",
            details={
                "breakdown": {"indexed_db": len(encoded)},
                "stored_bytes": len(encoded),
                "budget_bytes": MAX_VALUE_BYTES,
            },
        )
    return value


class StorageCarriersMixin:
    _ops: StorageOps

    async def idb_list(self, target: StorageTarget, *, origin: str | None) -> dict[str, object]:
        session, requested = _carrier_target(target, origin)
        databases = await self._ops.idb_list(session.page, origin=requested)
        return {
            "origin": requested,
            "databases": list(databases),
            "count": len(databases),
            "carrier": "persistent",
            "live_source": "live",
        }

    async def idb_store_list(
        self, target: StorageTarget, *, origin: str | None, db: str
    ) -> dict[str, object]:
        session, requested = _carrier_target(target, origin)
        name = require_name(db, param="db")
        stores = await self._ops.idb_stores(session.page, origin=requested, db=name)
        return {
            "db": name,
            "stores": list(stores),
            "count": len(stores),
            "carrier": "persistent",
        }

    async def idb_keys(
        self,
        target: StorageTarget,
        *,
        origin: str | None,
        db: str,
        store: str,
        limit: int | None,
    ) -> dict[str, object]:
        session, requested = _carrier_target(target, origin)
        name = require_name(db, param="db")
        table = require_name(store, param="store")
        chosen = record_limit(limit)
        keys = await self._ops.idb_keys(
            session.page, origin=requested, db=name, store=table, limit=chosen
        )
        return {"db": name, "store": table, "keys": list(keys), "limit": chosen}

    async def idb_get(
        self,
        target: StorageTarget,
        *,
        origin: str | None,
        db: str,
        store: str,
        key: str,
    ) -> dict[str, object]:
        session, requested = _carrier_target(target, origin)
        name = require_name(db, param="db")
        table = require_name(store, param="store")
        record_key = require_name(key, param="key")
        value = await self._ops.idb_get(
            session.page, origin=requested, db=name, store=table, key=record_key
        )
        return {
            "db": name,
            "store": table,
            "key": record_key,
            "value": value,
            "found": value is not None,
        }

    async def idb_put(
        self,
        target: StorageTarget,
        *,
        origin: str | None,
        db: str,
        store: str,
        key: str,
        value: object,
    ) -> dict[str, object]:
        session, requested = _carrier_target(target, origin)
        name = require_name(db, param="db")
        table = require_name(store, param="store")
        record_key = require_name(key, param="key")
        await self._ops.idb_put(
            session.page,
            origin=requested,
            db=name,
            store=table,
            key=record_key,
            value=bounded_value(value),
        )
        return {"db": name, "store": table, "key": record_key, "written": True}

    async def idb_delete(
        self,
        target: StorageTarget,
        *,
        origin: str | None,
        db: str,
        store: str,
        key: str,
    ) -> dict[str, object]:
        session, requested = _carrier_target(target, origin)
        name = require_name(db, param="db")
        table = require_name(store, param="store")
        record_key = require_name(key, param="key")
        deleted = await self._ops.idb_delete(
            session.page, origin=requested, db=name, store=table, key=record_key
        )
        return {"db": name, "store": table, "key": record_key, "deleted": deleted}

    async def cache_list(self, target: StorageTarget, *, origin: str | None) -> dict[str, object]:
        session, requested = _carrier_target(target, origin)
        names = await self._ops.cache_list(session.page, origin=requested)
        return {
            "origin": requested,
            "caches": list(names),
            "count": len(names),
            "carrier": "persistent",
        }

    async def cache_keys(
        self,
        target: StorageTarget,
        *,
        origin: str | None,
        name: str,
        limit: int | None,
    ) -> dict[str, object]:
        session, requested = _carrier_target(target, origin)
        cache_name = require_name(name, param="name")
        chosen = record_limit(limit)
        keys = await self._ops.cache_keys(
            session.page, origin=requested, name=cache_name, limit=chosen
        )
        return {"name": cache_name, "keys": list(keys), "limit": chosen}

    async def cache_delete(
        self, target: StorageTarget, *, origin: str | None, name: str
    ) -> dict[str, object]:
        session, requested = _carrier_target(target, origin)
        cache_name = require_name(name, param="name")
        deleted = await self._ops.cache_delete(session.page, origin=requested, name=cache_name)
        return {"name": cache_name, "deleted": deleted}


def _carrier_target(target: StorageTarget, origin: str | None) -> tuple[Session, str]:
    session = target.session
    if session is None:
        raise PageHandError(
            ErrorCode.IDB_EXPORT_UNSUPPORTED,
            "IndexedDB/cache access requires a live session",
            details={"reason": "live_required", "carrier": "unsupported"},
        )
    if session.context_mode != "persistent":
        raise PageHandError(
            ErrorCode.IDB_EXPORT_UNSUPPORTED,
            "ephemeral profiles do not carry IndexedDB or CacheStorage",
            details={"reason": "ephemeral", "carrier": "unsupported"},
        )
    return session, require_origin(origin or page_origin(session))
