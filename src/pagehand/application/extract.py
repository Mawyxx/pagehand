"""Typed extraction pipeline — validate → ready → scope → read → coerce → bound.

Why: extraction is one ordered trust cut. Everything before the single in-page
query pass is schema/readiness, everything after is server-side policy. No page
text ever leaves this service (EXTRACT §4/§10, A34/A42/K6).
"""

from __future__ import annotations

import copy

from pagehand.application.action import ActionService
from pagehand.application.audit import AuditLog, AuditRecord
from pagehand.application.auth import AuthGate
from pagehand.application.cache import ExtractionCache, ExtractionKey
from pagehand.application.extract_index import ExtractionIndex, IndexEntry
from pagehand.application.extract_result import assemble_result, fit_result, verify_cached
from pagehand.application.extract_rows import build_rows
from pagehand.application.navigation import NavigationSupervisor
from pagehand.application.schemas import SchemaRegistry
from pagehand.application.session import Session
from pagehand.application.snapshot import SnapshotService
from pagehand.domain.bounds import Bounds
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.extraction import ExtractSchema, SchemaRecord, parse_schema
from pagehand.ports.browser import FieldQuery, RowsQuery, RowsRaw


class ExtractService:
    def __init__(
        self,
        snapshots: SnapshotService,
        navigation: NavigationSupervisor,
        schemas: SchemaRegistry,
        *,
        actions: ActionService | None = None,
        bounds: Bounds | None = None,
        cache: ExtractionCache | None = None,
        index: ExtractionIndex | None = None,
        audit: AuditLog | None = None,
        auth: AuthGate | None = None,
    ) -> None:
        self._snapshots = snapshots
        self._navigation = navigation
        self._schemas = schemas
        self._actions = actions
        self._bounds = bounds or Bounds()
        self._cache = cache or ExtractionCache()
        self._index = index or ExtractionIndex()
        self._audit = audit
        self._auth = auth

    async def extract(
        self,
        session: Session,
        schema: dict[str, object] | None = None,
        *,
        schema_name: str | None = None,
        action: dict[str, object] | None = None,
        frame_id: str | None = None,
        include_sensitive: bool | None = None,
    ) -> dict[str, object]:
        parsed, record = self._resolve_schema(session, schema, schema_name, include_sensitive)
        action_payload = await self._maybe_action(session, action)
        if action_payload is not None and _stopped_after_dispatch(action_payload):
            # The action dispatched, then the page raised a challenge: the
            # caller gets the partial action truth and dispatch_id, never a
            # bare error, and the challenge page is not extracted (ADR 0041).
            return _blocked_action(action_payload, ErrorCode.AUTH_REQUIRED.value)
        if self._auth is not None:
            # Re-check after the optional action: a click may have raised a
            # challenge, and the challenge page must never be extracted.
            try:
                await self._auth.check(session)
            except PageHandError as exc:
                if (
                    exc.code is ErrorCode.AUTH_REQUIRED
                    and action_payload is not None
                    and action_payload.get("dispatched") is True
                ):
                    return _blocked_action(action_payload, exc.code.value)
                raise
        await self._navigation.ensure_ready(session)
        scope = frame_id or parsed.frame_id
        revision = await self._snapshots.signature_revision(session)
        result = await self._cached_or_read(session, parsed, record, revision, scope)
        self._audit_sensitive(session, parsed)
        if action_payload is None:
            return result
        page = action_payload.get("page")
        return {
            "page": page,
            "action": action_payload.get("action"),
            "results": action_payload.get("results"),
            "extracted": result,
            "page_revision": result["page_revision"],
        }

    async def resolve(self, session: Session, element_id: str) -> IndexEntry:
        revision = await self._snapshots.signature_revision(session)
        return self._index.lookup(element_id, revision=revision)

    def _audit_sensitive(self, session: Session, schema: ExtractSchema) -> None:
        """Sensitive inclusion is a security event: metadata only, never values."""
        if not schema.include_sensitive or self._audit is None:
            return
        self._audit.record(
            AuditRecord(
                seq=0,
                tool="page_extract",
                action="include_sensitive",
                session_id=session.session_id,
                element_id=None,
                snapshot_id=None,
                duration_ms=0,
                result="allowed",
            )
        )

    async def _cached_or_read(
        self,
        session: Session,
        parsed: ExtractSchema,
        record: SchemaRecord | None,
        revision: str,
        scope: str,
    ) -> dict[str, object]:
        key = ExtractionKey(
            session_id=session.session_id,
            tab_id=session.tab_id,
            revision=revision,
            schema_hash=parsed.schema_hash,
            root=parsed.root or "",
            frame_id=scope,
        )
        cached = self._cache.get(key)
        if cached is not None and verify_cached(cached, self._index, revision):
            hit = copy.deepcopy(cached)
            hit["cached"] = True
            return hit
        raw = await self._one_pass(session, parsed, scope)
        if not raw.root_found:
            raise PageHandError(
                ErrorCode.EXTRACT_ROOT_NOT_FOUND,
                "extraction root was not found",
                details={"root": parsed.root, "frame_id": scope, "kind": parsed.kind},
            )
        outcome = build_rows(
            parsed,
            raw,
            revision,
            frame_id=scope,
            base_url=session.page.url,
        )
        self._index.register(outcome.entries)
        result = await assemble_result(session, parsed, record, revision, outcome)
        result = fit_result(result, self._bounds.max_json_bytes)
        self._cache.put(key, copy.deepcopy(result))
        return result

    def _resolve_schema(
        self,
        session: Session,
        schema: dict[str, object] | None,
        schema_name: str | None,
        include_sensitive: bool | None,
    ) -> tuple[ExtractSchema, SchemaRecord | None]:
        if schema_name:
            return self._schemas.resolve(session, schema_name, include_sensitive=include_sensitive)
        if not isinstance(schema, dict):
            raise PageHandError(
                ErrorCode.SCHEMA_INVALID,
                "schema or schema_name is required",
            )
        parsed = parse_schema(schema, include_sensitive=include_sensitive)
        return parsed, None

    async def _maybe_action(
        self,
        session: Session,
        action: dict[str, object] | None,
    ) -> dict[str, object] | None:
        if action is None:
            return None
        if self._actions is None:
            raise PageHandError(ErrorCode.TOOL_ACTION_INVALID, "actions are not wired")
        return await self._actions.act(session, [dict(action)], observe="compact")

    async def _one_pass(
        self,
        session: Session,
        parsed: ExtractSchema,
        scope: str,
    ) -> RowsRaw:
        query = RowsQuery(
            kind=parsed.kind,
            root=parsed.root,
            row=parsed.row,
            fields=tuple(
                FieldQuery(
                    name=field.name,
                    selector=field.selector,
                    column=field.column,
                    source=field.source,
                    attribute=field.attribute,
                )
                for field in parsed.fields
            ),
        )
        retryable = {
            ErrorCode.EXECUTION_CONTEXT_DESTROYED,
            ErrorCode.NAVIGATION_IN_PROGRESS,
        }
        try:
            return await session.page.extract_rows(query, frame_id=scope)
        except TimeoutError as exc:
            raise self._timeout(parsed) from exc
        except PageHandError as exc:
            if exc.code not in retryable:
                raise
            await self._navigation.ensure_ready(session)
            try:
                return await session.page.extract_rows(query, frame_id=scope)
            except TimeoutError as second:
                raise self._timeout(parsed) from second
            except PageHandError as second:
                raise PageHandError(
                    ErrorCode.UNSTABLE_PAGE,
                    "page changed during extraction",
                    details={"root": parsed.root, "frame_id": scope, "cause": second.code.value},
                ) from second

    def _timeout(self, parsed: ExtractSchema) -> PageHandError:
        return PageHandError(
            ErrorCode.EXTRACT_TIMEOUT,
            "in-page extraction timed out",
            details={"root": parsed.root, "kind": parsed.kind},
        )


def _stopped_after_dispatch(payload: dict[str, object]) -> bool:
    return payload.get("dispatched") is True and payload.get("stop_reason") == "auth_required"


def _blocked_action(payload: dict[str, object], blocked: str) -> dict[str, object]:
    """Partial action truth: what was dispatched, its id, and why extraction stopped."""
    return {
        "page": payload.get("page"),
        "action": payload.get("action"),
        "results": payload.get("results"),
        "extracted": None,
        "partial": True,
        "blocked": blocked,
        "stop_reason": payload.get("stop_reason") or "auth_required",
        "page_revision": payload.get("page_revision"),
        "dispatch_id": payload.get("dispatch_id"),
        "dispatched": True,
        "safe_to_retry_action": False,
    }
