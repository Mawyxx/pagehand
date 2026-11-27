"""page_profile route — lifecycle and portability through the tool boundary."""

from __future__ import annotations

from collections.abc import Mapping

from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.profile import Profile
from pagehand.interfaces.mcp.app_protocol import AppLike
from pagehand.interfaces.mcp.contract import (
    _invalid_action,
    _opt_bool,
    _opt_int,
    _opt_str,
    _reject_unknown,
    _str,
)
from pagehand.interfaces.mcp.routes_state import _string_list

_PROFILE_ACTIONS = [
    "ensure",
    "get",
    "list",
    "archive",
    "delete",
    "clone",
    "export",
    "import",
    "rotate_key",
    "rotate_auth",
]

_PROFILE_ARGS = frozenset(
    {
        "action",
        "profile_id",
        "profile_name",
        "name",
        "source",
        "source_profile_id",
        "include",
        "bundle",
        "path",
        "mode",
        "passphrase_ref",
        "force",
        "limit",
        "offset",
        "allow_persisted",
    }
)


class ToolRoutesProfile:
    _app: AppLike

    async def _profile(self, args: Mapping[str, object]) -> dict[str, object]:
        _reject_unknown("page_profile", args, _PROFILE_ARGS)
        action = _str(args, "action")
        handler = _PROFILE_ACTIONS.index(action) if action in _PROFILE_ACTIONS else -1
        if handler < 0:
            raise _invalid_action("page_profile", action, _PROFILE_ACTIONS)
        if action == "ensure":
            return {"profile": self._describe(self._app.profiles.ensure(_str(args, "name")))}
        if action == "get":
            profile = self._app.profiles.resolve_existing(
                profile_id=_opt_str(args, "profile_id"),
                profile_name=_opt_str(args, "profile_name") or _opt_str(args, "name"),
            )
            return {"profile": self._describe(profile)}
        if action == "list":
            return self._app.profiles.list_page(
                limit=_opt_int(args, "limit"), offset=_opt_int(args, "offset")
            )
        if action == "archive":
            profile = await self._app.profiles.archive(self._resolve_id(args))
            return {"profile": self._describe(profile)}
        if action == "delete":
            return await self._delete(args)
        if action == "clone":
            return self._clone(args)
        if action == "rotate_key":
            return self._app.profiles.rotate_key(self._resolve_id(args))
        if action == "rotate_auth":
            return self._app.profiles.rotate_auth(self._resolve_id(args))
        if action == "export":
            return self._export(args)
        return await self._import(args)

    async def _delete(self, args: Mapping[str, object]) -> dict[str, object]:
        profile = await self._app.profiles.delete(
            self._resolve_id(args), force=bool(args.get("force", False))
        )
        return {
            "deleted": True,
            "profile_id": profile.profile_id,
            "lifecycle": profile.lifecycle.value,
        }

    def _clone(self, args: Mapping[str, object]) -> dict[str, object]:
        source = (
            _opt_str(args, "source")
            or _opt_str(args, "source_profile_id")
            or _opt_str(args, "profile_id")
        )
        if source is None:
            raise PageHandError(
                ErrorCode.TOOL_ACTION_INVALID,
                "clone requires source profile_id",
                details={"param": "profile_id"},
            )
        source_id = self._app.profiles.resolve_existing(profile_id=source).profile_id
        profile = self._app.profiles.clone(source_id, _str(args, "name"))
        return {"profile": self._describe(profile)}

    def _export(self, args: Mapping[str, object]) -> dict[str, object]:
        profile_id = self._resolve_id(args)
        self._app.profiles.require_persisted_view(profile_id)
        return self._app.bundles.export_profile(
            profile_id,
            include=_string_list(args.get("include"), "include"),
            name=_opt_str(args, "path") or _opt_str(args, "bundle"),
            passphrase_ref=_opt_str(args, "passphrase_ref"),
        )

    async def _import(self, args: Mapping[str, object]) -> dict[str, object]:
        return await self._app.bundles.import_bundle(
            _str(args, "bundle"),
            kind="profile",
            name=_opt_str(args, "name"),
            mode=_opt_str(args, "mode") or "merge",
            passphrase_ref=_opt_str(args, "passphrase_ref"),
            allow_persisted=_opt_bool(args, "allow_persisted") is True,
        )

    def _describe(self, profile: Profile) -> dict[str, object]:
        return self._app.profiles.describe(profile)

    def _resolve_id(self, args: Mapping[str, object]) -> str:
        return self._app.profiles.resolve_existing(
            profile_id=_opt_str(args, "profile_id"),
            profile_name=_opt_str(args, "profile_name") or _opt_str(args, "name"),
        ).profile_id
