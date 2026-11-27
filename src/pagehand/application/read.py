"""Read router — one application entry for every `page_read` mode.

Why: mode validation, bounds and projections belong to the application layer;
the tool boundary only resolves the session and delegates (K2/A11).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import asdict

from pagehand.application.ax import AxService
from pagehand.application.delta import DeltaService
from pagehand.application.events import EventService
from pagehand.application.observe import ObservationProjector
from pagehand.application.session import Session
from pagehand.application.snapshot import SnapshotService
from pagehand.domain.bounds import Bounds
from pagehand.domain.context_budget import ContextBudget, measure
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.find import find, parse_query
from pagehand.domain.model import Element, PageModel
from pagehand.domain.outline import build_outline

ALLOWED_MODES = ("observe", "snapshot", "text", "find", "outline", "ax", "events")


class ReadRouter:
    def __init__(
        self,
        snapshots: SnapshotService,
        deltas: DeltaService,
        events: EventService,
        ax: AxService,
        bounds: Bounds | None = None,
        projector: ObservationProjector | None = None,
    ) -> None:
        self._snapshots = snapshots
        self._deltas = deltas
        self._events = events
        self._ax = ax
        self._bounds = bounds or Bounds()
        self._projector = projector or ObservationProjector(self._bounds)

    async def read(self, session: Session, args: Mapping[str, object]) -> dict[str, object]:
        mode = args.get("mode")
        resolved = "observe" if mode in (None, "") else str(mode)
        if resolved == "observe":
            return await self._observe(session, args)
        if resolved == "snapshot":
            return await self._snapshot(session, args)
        if resolved == "text":
            return await self._text(session, args)
        if resolved == "find":
            return await self._find(session, args)
        if resolved == "outline":
            return await self._outline(session, args)
        if resolved == "ax":
            return await self._ax_payload(session, args)
        if resolved == "events":
            return self._events_payload(session, args)
        raise PageHandError(
            ErrorCode.TOOL_ACTION_INVALID,
            "unknown read mode",
            details={"tool": "page_read", "mode": resolved, "allowed": list(ALLOWED_MODES)},
        )

    async def _observe(self, session: Session, args: Mapping[str, object]) -> dict[str, object]:
        page = await self._page(session, args)
        since = _opt_str(args, "since_revision")
        delta = self._deltas.delta(session, since, page) if since is not None else None
        return self._projector.compact(page, delta=delta.to_dict() if delta is not None else None)

    async def _snapshot(self, session: Session, args: Mapping[str, object]) -> dict[str, object]:
        since = _opt_str(args, "since_revision")
        wants_delta = _bool(args, "delta")
        if wants_delta and since is None:
            raise PageHandError(
                ErrorCode.REVISION_EXPIRED,
                "a snapshot delta requires since_revision",
                details={"tool": "page_read", "mode": "snapshot", "param": "since_revision"},
            )
        page = await self._page(session, args)
        if since is None:
            return self._projector.snapshot_page(page, cursor=_opt_str(args, "cursor"))
        delta = self._deltas.delta(session, since, page)
        if not wants_delta:
            payload = self._projector.snapshot_page(page, cursor=_opt_str(args, "cursor"))
            payload["base_revision"] = since
            payload["delta"] = delta.to_dict()
            return payload
        delta_payload: dict[str, object] = {
            "session_id": session.session_id,
            "snapshot_id": page.snapshot_id,
            "page_revision": page.page_revision,
            "base_revision": since,
            "navigation_changed": False,
            "counts": asdict(page.counts),
            "elements": {
                "added": list(delta.added),
                "removed": list(delta.removed),
                "changed": list(delta.changed),
            },
            "text": {
                "added": list(delta.text_added),
                "removed": list(delta.text_removed),
            },
            "delta": delta.to_dict(),
            "cached": page.cached,
            "cache_reason": page.cache_reason,
        }
        delta_payload["context_chars"] = measure(delta_payload)
        delta_payload["context_budget"] = ContextBudget.snapshot(self._bounds).chars
        return delta_payload

    async def _text(self, session: Session, args: Mapping[str, object]) -> dict[str, object]:
        max_chars = _int_or(args, "max_chars", self._bounds.max_text_chars)
        return await self._snapshots.text(
            session, max_chars=max_chars, cursor=_opt_str(args, "cursor")
        )

    async def _find(self, session: Session, args: Mapping[str, object]) -> dict[str, object]:
        raw = args.get("query")
        if not isinstance(raw, str):
            raise PageHandError(
                ErrorCode.TOOL_ACTION_INVALID,
                "find requires a query string",
                details={"tool": "page_read", "mode": "find", "example": "role=button name~Sign"},
            )
        page = await self._snapshots.observe(session)
        query = parse_query(raw, self._bounds)
        matches = find(page.elements, query)
        payload: dict[str, object] = {
            "page_revision": page.page_revision,
            "snapshot_id": page.snapshot_id,
            "query": raw,
            "limit": query.limit,
            "count": len(matches),
            "total_matches": sum(1 for element in page.elements if query.matches(element)),
            "results": [_descriptor(element) for element in matches],
        }
        budget = ContextBudget.observe(self._bounds)
        payload["context_chars"] = measure(payload)
        payload["context_budget"] = budget.chars
        return payload

    async def _outline(self, session: Session, args: Mapping[str, object]) -> dict[str, object]:
        depth = _int_or(args, "max_depth", self._bounds.outline_depth)
        self._bounds.check_range("max_depth", depth, low=1, high=10)
        page = await self._snapshots.observe(session)
        outline = build_outline(page, max_depth=depth, max_nodes=self._bounds.outline_nodes)
        payload = outline.to_dict()
        payload["session_id"] = session.session_id
        payload["snapshot_id"] = page.snapshot_id
        payload["context_chars"] = measure(payload)
        payload["context_budget"] = ContextBudget.snapshot(self._bounds).chars
        return payload

    async def _ax_payload(self, session: Session, args: Mapping[str, object]) -> dict[str, object]:
        last = self._snapshots.last_model_for(session)
        revision = last.page_revision if last is not None else ""
        payload = await self._ax.snapshot(
            session,
            max_nodes=_opt_int(args, "max_nodes"),
            page_revision=revision,
        )
        payload["snapshot_id"] = last.snapshot_id if last is not None else None
        payload["context_chars"] = measure(payload)
        payload["context_budget"] = ContextBudget.snapshot(self._bounds).chars
        return payload

    def _events_payload(self, session: Session, args: Mapping[str, object]) -> dict[str, object]:
        limit = _int_or(args, "limit", self._bounds.event_pull_max)
        payload = self._events.poll(session, _opt_str(args, "cursor"), limit)
        payload["context_chars"] = measure(payload)
        payload["context_budget"] = ContextBudget.snapshot(self._bounds).chars
        return payload

    async def _page(self, session: Session, args: Mapping[str, object]) -> PageModel:
        max_chars = _int_or(args, "max_chars", self._bounds.max_text_chars)
        max_elements = _int_or(args, "max_elements", self._bounds.max_elements)
        self._bounds.check_observe(max_elements, max_chars)
        return await self._snapshots.observe(
            session,
            max_chars=max_chars,
            max_elements=max_elements,
            include_hidden=bool(args.get("include_hidden", False)),
        )


def _descriptor(element: Element) -> dict[str, object]:
    return {
        "id": element.id,
        "ref": element.ref,
        "kind": element.kind,
        "role": element.role,
        "name": (element.name or element.text)[:120],
        "stability": element.stability,
        "frame_id": element.frame_id,
    }


def _opt_int(args: Mapping[str, object], key: str) -> int | None:
    value = args.get(key)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise PageHandError(
            ErrorCode.TOOL_ACTION_INVALID,
            f"{key} must be an integer",
            details={"param": key},
        )
    return value


def _int_or(args: Mapping[str, object], key: str, default: int) -> int:
    value = _opt_int(args, key)
    return default if value is None else value


def _opt_str(args: Mapping[str, object], key: str) -> str | None:
    value = args.get(key)
    return value if isinstance(value, str) and value else None


def _bool(args: Mapping[str, object], key: str) -> bool:
    value = args.get(key)
    if value is None:
        return False
    if not isinstance(value, bool):
        raise PageHandError(
            ErrorCode.TOOL_ACTION_INVALID,
            f"{key} must be a boolean",
            details={"param": key},
        )
    return value
