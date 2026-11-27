"""page_extract argument routing — thin boundary, all policy in application."""

from __future__ import annotations

from collections.abc import Mapping

from pagehand.application.extract import ExtractService
from pagehand.application.schemas import SchemaRegistry
from pagehand.application.session import Session, SessionRegistry
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.interfaces.mcp.contract import _opt_str, _str

ALLOWED_ACTIONS = ["run", "save", "get", "list", "delete"]


def _invalid(action: object) -> PageHandError:
    return PageHandError(
        ErrorCode.TOOL_ACTION_INVALID,
        "unknown page_extract action",
        details={"tool": "page_extract", "action": str(action), "allowed": ALLOWED_ACTIONS},
    )


def _name(args: Mapping[str, object]) -> str | None:
    return _opt_str(args, "name") or _opt_str(args, "schema_name")


def _optional_bool(args: Mapping[str, object], key: str) -> bool | None:
    value = args.get(key)
    if value is None:
        return None
    if not isinstance(value, bool):
        raise PageHandError(
            ErrorCode.TOOL_ACTION_INVALID,
            f"{key} must be a boolean",
            details={"param": key},
        )
    return value


def _resolve_action(raw: object) -> tuple[str, dict[str, object] | None]:
    if isinstance(raw, dict):
        return "run", raw
    if raw is None or raw == "":
        return "run", None
    if isinstance(raw, str) and raw in ALLOWED_ACTIONS:
        return raw, None
    raise _invalid(raw)


def _registry_action(
    action: str,
    session: Session,
    schemas: SchemaRegistry,
    name: str | None,
    args: Mapping[str, object],
) -> dict[str, object] | None:
    if action == "list":
        return {"schemas": schemas.list(session)}
    if action == "save":
        schema = args.get("schema")
        if not isinstance(schema, dict):
            raise PageHandError(ErrorCode.SCHEMA_INVALID, "schema object is required to save")
        return schemas.save(session, name, schema).summary()
    if action in ("get", "delete"):
        if name is None:
            raise PageHandError(ErrorCode.SCHEMA_INVALID, "schema name is required")
        if action == "get":
            return schemas.get(session, name).to_dict()
        return {"deleted": schemas.delete(session, name), "name": name}
    return None


async def route_extract(
    sessions: SessionRegistry,
    extracts: ExtractService,
    schemas: SchemaRegistry,
    args: Mapping[str, object],
) -> dict[str, object]:
    action, action_spec = _resolve_action(args.get("action"))
    session = sessions.get(_str(args, "session_id"))
    name = _name(args)
    registry = _registry_action(action, session, schemas, name, args)
    if registry is not None:
        return registry
    schema = args.get("schema")
    spec = action_spec if action_spec is not None else args.get("action_spec")
    if spec is not None and not isinstance(spec, dict):
        raise PageHandError(ErrorCode.TOOL_ACTION_INVALID, "action_spec must be an object")
    return await extracts.extract(
        session,
        schema if isinstance(schema, dict) else None,
        schema_name=None if isinstance(schema, dict) else name,
        action=spec,
        frame_id=_opt_str(args, "frame_id"),
        include_sensitive=_optional_bool(args, "include_sensitive"),
    )
