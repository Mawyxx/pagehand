"""State-toolset MCP registration — split out of the core server file."""

from __future__ import annotations

from typing import Any

from pagehand.composition import App


def _drop_none(arguments: dict[str, object]) -> dict[str, object]:
    return {key: value for key, value in arguments.items() if value is not None}


def state_tools(app: App) -> dict[str, Any]:
    async def page_profile(
        action: str,
        profile_id: str = "",
        profile_name: str = "",
        name: str = "",
        source: str = "",
        source_profile_id: str = "",
        include: list[str] | None = None,
        bundle: str = "",
        path: str = "",
        mode: str = "",
        passphrase_ref: str = "",
        force: bool = False,
        limit: int | None = None,
        offset: int | None = None,
        allow_persisted: bool | None = None,
    ) -> dict[str, Any]:
        result = await app.tools.dispatch(
            "page_profile",
            _drop_none(
                {
                    "action": action,
                    "profile_id": profile_id,
                    "profile_name": profile_name,
                    "name": name,
                    "source": source,
                    "source_profile_id": source_profile_id,
                    "include": include,
                    "bundle": bundle,
                    "path": path,
                    "mode": mode,
                    "passphrase_ref": passphrase_ref,
                    "force": force,
                    "limit": limit,
                    "offset": offset,
                    "allow_persisted": allow_persisted,
                }
            ),
        )
        return result.to_dict()

    async def page_storage(
        action: str,
        session_id: str = "",
        profile_id: str = "",
        profile_name: str = "",
        storage: str = "local",
        origin: str = "",
        key: str = "",
        value: str = "",
        name: str = "",
        db: str = "",
        store: str = "",
        limit: int | None = None,
        cookie: dict[str, object] | None = None,
        cookies: list[dict[str, object]] | None = None,
        include: list[str] | None = None,
        bundle: str = "",
        mode: str = "",
        passphrase_ref: str = "",
        origins: list[str] | None = None,
        carriers: list[str] | None = None,
        live: bool | None = None,
        allow_persisted: bool | None = None,
    ) -> dict[str, Any]:
        result = await app.tools.dispatch(
            "page_storage",
            _drop_none(
                {
                    "action": action,
                    "session_id": session_id,
                    "profile_id": profile_id,
                    "profile_name": profile_name,
                    "storage": storage,
                    "origin": origin,
                    "key": key,
                    "value": value,
                    "name": name,
                    "db": db,
                    "store": store,
                    "limit": limit,
                    "cookie": cookie,
                    "cookies": cookies,
                    "include": include,
                    "bundle": bundle,
                    "mode": mode,
                    "passphrase_ref": passphrase_ref,
                    "origins": origins,
                    "carriers": carriers,
                    "live": live,
                    "allow_persisted": allow_persisted,
                }
            ),
        )
        return result.to_dict()

    async def page_secret(
        action: str,
        handle: str = "",
        source: str = "",
        name: str = "",
        allowed_origins: list[str] | None = None,
        allowed_fields: list[str] | None = None,
        ttl_ms: int | None = None,
        label: str = "",
        session_id: str = "",
        element_id: str = "",
        field: str = "",
    ) -> dict[str, Any]:
        result = await app.tools.dispatch(
            "page_secret",
            _drop_none(
                {
                    "action": action,
                    "handle": handle,
                    "source": source,
                    "name": name,
                    "allowed_origins": allowed_origins,
                    "allowed_fields": allowed_fields,
                    "ttl_ms": ttl_ms,
                    "label": label,
                    "session_id": session_id,
                    "element_id": element_id,
                    "field": field,
                }
            ),
        )
        return result.to_dict()

    return {
        "page_profile": page_profile,
        "page_storage": page_storage,
        "page_secret": page_secret,
    }
