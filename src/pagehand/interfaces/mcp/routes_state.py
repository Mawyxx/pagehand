"""State-toolset routes — page_profile, page_storage and page_secret.

Why a separate mixin: the state surface is opt-in (`PAGEHAND_TOOLSET=state`) and
must not enlarge the core transport. Handlers only validate shape and call the
application owner; no adapter or page access happens here.
"""

from __future__ import annotations

from collections.abc import Mapping

from pagehand.application.storage_support import StorageTarget
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.interfaces.mcp.app_protocol import AppLike
from pagehand.interfaces.mcp.contract import (
    _invalid_action,
    _opt_bool,
    _opt_int,
    _opt_str,
    _reject_unknown,
    _str,
)

_STORAGE_ACTIONS = [
    "cookie_set",
    "cookie_list",
    "cookie_delete",
    "cookie_clear",
    "cookie_import",
    "cookie_export",
    "storage_list",
    "storage_get",
    "storage_set",
    "storage_delete",
    "storage_clear",
    "idb_list",
    "idb_store_list",
    "idb_keys",
    "idb_get",
    "idb_put",
    "idb_delete",
    "cache_list",
    "cache_keys",
    "cache_delete",
    "state_export",
    "state_import",
    "state_prune",
]
_SECRET_ACTIONS = ["add", "fill", "status", "revoke"]
_READ_ACTIONS = frozenset(
    {
        "cookie_list",
        "cookie_export",
        "storage_list",
        "storage_get",
        "idb_list",
        "idb_store_list",
        "idb_keys",
        "idb_get",
        "cache_list",
        "cache_keys",
    }
)

_STORAGE_ARGS = frozenset(
    {
        "action",
        "session_id",
        "profile_id",
        "profile_name",
        "storage",
        "kind",
        "origin",
        "key",
        "value",
        "name",
        "domain",
        "path",
        "db",
        "store",
        "limit",
        "cookie",
        "cookies",
        "include",
        "bundle",
        "mode",
        "passphrase_ref",
        "origins",
        "carriers",
        "live",
        "allow_persisted",
    }
)


class ToolRoutesState:
    _app: AppLike

    async def _storage(self, args: Mapping[str, object]) -> dict[str, object]:
        _reject_unknown("page_storage", args, _STORAGE_ARGS)
        action = _str(args, "action")
        storage = self._app.storage
        if action == "state_import":
            return await self._app.bundles.import_bundle(
                _str(args, "bundle"),
                kind="state",
                name=_opt_str(args, "name"),
                mode=_opt_str(args, "mode") or "merge",
                passphrase_ref=_opt_str(args, "passphrase_ref"),
                allow_persisted=_opt_bool(args, "allow_persisted") is True,
            )
        target = storage.target(
            session_id=_opt_str(args, "session_id"),
            profile_id=_opt_str(args, "profile_id"),
            profile_name=_opt_str(args, "profile_name"),
            live=_opt_bool(args, "live"),
            allow_persisted=_opt_bool(args, "allow_persisted") is True,
            write=action not in _READ_ACTIONS,
        )
        kind = _opt_str(args, "storage") or _opt_str(args, "kind") or "local"
        origin = _opt_str(args, "origin")
        if action.startswith("cookie_"):
            return await self._cookies(action, target, args)
        if action in {
            "storage_list",
            "storage_get",
            "storage_set",
            "storage_delete",
            "storage_clear",
        }:
            return await self._web_storage(action, target, kind, origin, args)
        if action.startswith("idb_"):
            return await self._idb(action, target, origin, args)
        if action.startswith("cache_"):
            return await self._cache(action, target, origin, args)
        return await self._storage_bundles(action, target, args)

    async def _cookies(
        self, action: str, target: StorageTarget, args: Mapping[str, object]
    ) -> dict[str, object]:
        storage = self._app.storage
        if action in {"cookie_list", "cookie_export"}:
            return await storage.cookies(target)
        if action == "cookie_set":
            return await storage.cookie_set(target, args.get("cookie") or args)
        if action == "cookie_delete":
            return await storage.cookie_delete(
                target,
                name=_str(args, "name"),
                domain=_opt_str(args, "domain"),
                path=_opt_str(args, "path"),
            )
        if action == "cookie_clear":
            return await storage.cookie_clear(target)
        raw = args.get("cookies")
        return await storage.cookie_import(target, raw if raw is not None else args)

    async def _storage_bundles(
        self, action: str, target: StorageTarget, args: Mapping[str, object]
    ) -> dict[str, object]:
        storage = self._app.storage
        if action == "state_export":
            storage.ensure_persisted_view(target)
            return self._app.bundles.export_state(
                target.profile_id,
                include=_string_list(args.get("include"), "include"),
                name=_opt_str(args, "path") or _opt_str(args, "bundle"),
                passphrase_ref=_opt_str(args, "passphrase_ref"),
            )
        if action == "state_prune":
            return storage.prune(
                target,
                origins=_string_list(args.get("origins"), "origins") or [],
                carriers=_string_list(args.get("carriers"), "carriers") or [],
            )
        raise _invalid_action("page_storage", action, _STORAGE_ACTIONS)

    async def _web_storage(
        self,
        action: str,
        target: StorageTarget,
        kind: str,
        origin: str | None,
        args: Mapping[str, object],
    ) -> dict[str, object]:
        storage = self._app.storage
        if action == "storage_list":
            return await storage.storage_list(target, kind=kind, origin=origin)
        if action == "storage_get":
            return await storage.storage_get(
                target, kind=kind, origin=origin, key=_str(args, "key")
            )
        if action == "storage_set":
            value = args.get("value")
            if not isinstance(value, str):
                raise PageHandError(
                    ErrorCode.TOOL_ACTION_INVALID,
                    "value must be a string",
                    details={"param": "value"},
                )
            return await storage.storage_set(
                target, kind=kind, origin=origin, key=_str(args, "key"), value=value
            )
        if action == "storage_delete":
            return await storage.storage_delete(
                target, kind=kind, origin=origin, key=_str(args, "key")
            )
        return await storage.storage_clear(target, kind=kind, origin=origin)

    async def _idb(
        self, action: str, target: StorageTarget, origin: str | None, args: Mapping[str, object]
    ) -> dict[str, object]:
        storage = self._app.storage
        if action == "idb_list":
            return await storage.idb_list(target, origin=origin)
        if action == "idb_store_list":
            return await storage.idb_store_list(target, origin=origin, db=_str(args, "db"))
        if action == "idb_keys":
            return await storage.idb_keys(
                target,
                origin=origin,
                db=_str(args, "db"),
                store=_str(args, "store"),
                limit=_opt_int(args, "limit"),
            )
        if action == "idb_get":
            return await storage.idb_get(
                target,
                origin=origin,
                db=_str(args, "db"),
                store=_str(args, "store"),
                key=_str(args, "key"),
            )
        if action == "idb_put":
            return await storage.idb_put(
                target,
                origin=origin,
                db=_str(args, "db"),
                store=_str(args, "store"),
                key=_str(args, "key"),
                value=args.get("value"),
            )
        return await storage.idb_delete(
            target,
            origin=origin,
            db=_str(args, "db"),
            store=_str(args, "store"),
            key=_str(args, "key"),
        )

    async def _cache(
        self, action: str, target: StorageTarget, origin: str | None, args: Mapping[str, object]
    ) -> dict[str, object]:
        storage = self._app.storage
        if action == "cache_list":
            return await storage.cache_list(target, origin=origin)
        if action == "cache_keys":
            return await storage.cache_keys(
                target, origin=origin, name=_str(args, "name"), limit=_opt_int(args, "limit")
            )
        return await storage.cache_delete(target, origin=origin, name=_str(args, "name"))

    async def _secret(self, args: Mapping[str, object]) -> dict[str, object]:
        action = _str(args, "action")
        secrets = self._app.secrets
        if action == "add":
            return secrets.add(
                source=_str(args, "source"),
                ref=_str(args, "name"),
                allowed_origins=args.get("allowed_origins"),
                allowed_fields=args.get("allowed_fields"),
                ttl_ms=_opt_int(args, "ttl_ms"),
                label=_opt_str(args, "label") or "",
            )
        if action == "fill":
            return await secrets.fill(
                _str(args, "handle"),
                session_id=_str(args, "session_id"),
                element_id=_str(args, "element_id"),
                field_name=_opt_str(args, "field"),
            )
        if action == "status":
            return secrets.status(_str(args, "handle"))
        if action == "revoke":
            return secrets.revoke(_str(args, "handle"))
        raise _invalid_action("page_secret", action, _SECRET_ACTIONS)


def _string_list(raw: object, param: str) -> list[str] | None:
    if raw is None:
        return None
    if not isinstance(raw, list) or not all(isinstance(item, str) for item in raw):
        raise PageHandError(
            ErrorCode.TOOL_ACTION_INVALID,
            f"{param} must be a list of strings",
            details={"param": param},
        )
    return [str(item) for item in raw]
