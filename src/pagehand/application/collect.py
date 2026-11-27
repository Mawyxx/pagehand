"""Paginated collection — one extract per page, first-wins dedupe, honest stop."""

from __future__ import annotations

import json
from collections.abc import Mapping

from pagehand.application.action import ActionService
from pagehand.application.artifacts import ArtifactService
from pagehand.application.auth import AuthGate
from pagehand.application.cancel import CancelToken, cancelled
from pagehand.application.extract import ExtractService
from pagehand.application.session import Session
from pagehand.domain.actions import parse_action
from pagehand.domain.bounds import Bounds
from pagehand.domain.context_budget import ContextBudget, measure
from pagehand.domain.errors import ErrorCode, PageHandError

_STOP_NO_NEXT = "no_next"
_STOP_MAX_PAGES = "max_pages"
_STOP_MAX_ITEMS = "max_items"
_STOP_ERROR = "error"
_STOP_CANCELLED = "cancelled"
_STOP_AUTH = "auth_required"


class CollectService:
    def __init__(
        self,
        extracts: ExtractService,
        actions: ActionService,
        artifacts: ArtifactService,
        *,
        bounds: Bounds | None = None,
        auth: AuthGate | None = None,
    ) -> None:
        self._extracts = extracts
        self._actions = actions
        self._artifacts = artifacts
        self._bounds = bounds or Bounds()
        self._auth = auth

    async def collect(
        self,
        session: Session,
        schema: dict[str, object] | None = None,
        *,
        schema_name: str | None = None,
        next_spec: object = None,
        max_pages: int | None = None,
        max_items: int | None = None,
        dedupe_by: list[str] | None = None,
        task_id: str | None = None,
        cancel_token: CancelToken | None = None,
    ) -> dict[str, object]:
        pages_limit = self._bounds.collect_pages if max_pages is None else max_pages
        items_limit = self._bounds.collect_items if max_items is None else max_items
        self._bounds.check_collect(pages_limit, items_limit)
        keys = _dedupe_keys(dedupe_by or [])
        seen: set[str] = set()
        rows: list[dict[str, object]] = []
        if cancelled(cancel_token):
            return self._payload(
                rows,
                pages=0,
                duplicates=0,
                stop=_STOP_CANCELLED,
                error=None,
                task_id=task_id,
            )
        pages, duplicates, stop, error = await self._paginate(
            session,
            schema,
            schema_name,
            next_spec,
            pages_limit,
            items_limit,
            keys,
            seen,
            rows,
            cancel_token,
        )
        return self._payload(
            rows,
            pages=pages,
            duplicates=duplicates,
            stop=stop,
            error=error,
            task_id=task_id,
        )

    async def _paginate(
        self,
        session: Session,
        schema: dict[str, object] | None,
        schema_name: str | None,
        next_spec: object,
        pages_limit: int,
        items_limit: int,
        keys: tuple[str, ...],
        seen: set[str],
        rows: list[dict[str, object]],
        cancel_token: CancelToken | None,
    ) -> tuple[int, int, str, str | None]:
        pages = 0
        duplicates = 0
        result = await self._extracts.extract(session, schema, schema_name=schema_name)
        while True:
            pages += 1
            dupes, reached = _accumulate(_rows(result), seen, keys, items_limit, rows)
            duplicates += dupes
            if reached:
                return pages, duplicates, _STOP_MAX_ITEMS, None
            if pages >= pages_limit:
                return pages, duplicates, _STOP_MAX_PAGES, None
            if next_spec is None:
                return pages, duplicates, _STOP_NO_NEXT, None
            if cancelled(cancel_token):
                return pages, duplicates, _STOP_CANCELLED, None
            try:
                clicked = await self._next_page(session, next_spec)
            except PageHandError as exc:
                return pages, duplicates, _STOP_ERROR, exc.code.value
            if not clicked:
                return pages, duplicates, _STOP_NO_NEXT, None
            if cancelled(cancel_token):
                return pages, duplicates, _STOP_CANCELLED, None
            challenge = await self._recheck_auth(session)
            if challenge is not None:
                return pages, duplicates, _STOP_AUTH, challenge
            try:
                result = await self._extracts.extract(session, schema, schema_name=schema_name)
            except PageHandError as exc:
                return pages, duplicates, _STOP_ERROR, exc.code.value

    async def _recheck_auth(self, session: Session) -> str | None:
        """A challenge can appear between pages; never extract or click past it."""
        if self._auth is None:
            return None
        try:
            await self._auth.check(session)
        except PageHandError as exc:
            if exc.code is ErrorCode.AUTH_REQUIRED:
                return exc.code.value
            raise
        return None

    async def _next_page(self, session: Session, spec: object) -> bool:
        selector, element_id, wait_for = _next_target(spec)
        try:
            if selector is not None:
                await self._actions.click_selector(session, selector, wait_for=wait_for)
                return True
            if element_id is not None:
                await self._actions.execute(
                    session,
                    parse_action({"type": "click", "element_id": element_id}, bounds=self._bounds),
                )
                return True
        except PageHandError as exc:
            if exc.code in {ErrorCode.ELEMENT_NOT_FOUND, ErrorCode.ELEMENT_NOT_ACTIONABLE}:
                return False
            raise
        raise PageHandError(ErrorCode.TOOL_ACTION_INVALID, "next requires selector or element_id")

    def _payload(
        self,
        rows: list[dict[str, object]],
        *,
        pages: int,
        duplicates: int,
        stop: str,
        error: str | None,
        task_id: str | None,
    ) -> dict[str, object]:
        budget = ContextBudget.observe(self._bounds).chars
        truncated = stop in {
            _STOP_MAX_PAGES,
            _STOP_MAX_ITEMS,
            _STOP_ERROR,
            _STOP_CANCELLED,
            _STOP_AUTH,
        }
        status = (
            "cancelled"
            if stop == _STOP_CANCELLED
            else "failed"
            if stop in {_STOP_ERROR, _STOP_AUTH}
            else "done"
        )
        payload: dict[str, object] = {
            "status": status,
            "pages": pages,
            "unique": len(rows),
            "duplicates": duplicates,
            "truncated": truncated,
            "stop_reason": stop,
            "error": error,
            "durability": "process",
        }
        inline_ok = (
            len(rows) <= self._bounds.artifact_inline_rows and measure({"items": rows}) <= budget
        )
        if inline_ok:
            payload["items"] = rows
            payload["artifact"] = None
        else:
            name = f"collect-{task_id or 'adhoc'}"
            payload["items"] = None
            payload["artifact"] = self._artifacts.manifest(
                name,
                rows[: self._bounds.collect_items_max],
            )
            payload["summary"] = {
                "unique": len(rows),
                "preview": rows[:3],
                "columns": _columns(rows),
            }
        payload["context_chars"] = measure(payload)
        return payload


def _rows(result: dict[str, object]) -> list[dict[str, object]]:
    value = result.get("rows")
    if not isinstance(value, list):
        return []
    return [row for row in value if isinstance(row, dict)]


def _accumulate(
    page_rows: list[dict[str, object]],
    seen: set[str],
    keys: tuple[str, ...],
    limit: int,
    rows: list[dict[str, object]],
) -> tuple[int, bool]:
    duplicates = 0
    for row in page_rows:
        key = _row_key(row, keys)
        if key is not None and key in seen:
            duplicates += 1
            continue
        if key is not None:
            seen.add(key)
        rows.append(row)
        if len(rows) >= limit:
            return duplicates, True
    return duplicates, False


def _next_target(spec: object) -> tuple[str | None, str | None, str]:
    if isinstance(spec, str):
        return spec, None, "navigation"
    if isinstance(spec, Mapping):
        raw_selector = spec.get("selector")
        raw_element = spec.get("element_id")
        wait = spec.get("wait_for")
        selector = raw_selector if isinstance(raw_selector, str) and raw_selector else None
        element_id = raw_element if isinstance(raw_element, str) and raw_element else None
        wait_for = wait if isinstance(wait, str) and wait else "navigation"
        return selector, element_id, wait_for
    raise PageHandError(ErrorCode.TOOL_ACTION_INVALID, "next must be a string or object")


def _dedupe_keys(names: list[str]) -> tuple[str, ...]:
    if any(not isinstance(name, str) or not name for name in names):
        raise PageHandError(ErrorCode.TOOL_ACTION_INVALID, "dedupe_by must be field names")
    return tuple(names)


def _row_key(row: dict[str, object], names: tuple[str, ...]) -> str | None:
    if not names:
        return None
    values = row.get("values")
    if not isinstance(values, dict):
        return None
    missing = [name for name in names if name not in values]
    if missing:
        raise PageHandError(
            ErrorCode.TOOL_ACTION_INVALID,
            "dedupe_by references an unknown field",
            details={"missing": missing},
        )
    return json.dumps([values[name] for name in names], sort_keys=True, default=str)


def _columns(rows: list[dict[str, object]]) -> list[str]:
    if not rows:
        return []
    values = rows[0].get("values")
    return list(values) if isinstance(values, dict) else []
