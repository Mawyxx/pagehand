"""One-shot secret handles — memory only, origin/field bound, single use.

Why: a credential must never be echoed through tool arguments, logs, snapshots or
disk. The value arrives from a source port, lives in a zeroizable buffer, and is
destroyed on first use or expiry. Origin binding defeats lookalike hosts.
"""

from __future__ import annotations

from pagehand.application.action import ActionService
from pagehand.application.audit import AuditLog, AuditRecord
from pagehand.application.session import Session, SessionRegistry
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.model import Element
from pagehand.domain.secret import (
    SecretRecord,
    field_allowed,
    origin_allowed,
    origin_of_url,
    secret_ttl,
    validate_fields,
    validate_origins,
    validate_value,
    zeroize,
)
from pagehand.ports.clock import Clock
from pagehand.ports.ids import IdGenerator
from pagehand.ports.secret_source import SecretSource


class SecretService:
    def __init__(
        self,
        source: SecretSource,
        session_registry: SessionRegistry,
        actions: ActionService,
        clock: Clock,
        ids: IdGenerator,
        *,
        audit: AuditLog | None = None,
    ) -> None:
        self._source = source
        self._sessions = session_registry
        self._actions = actions
        self._clock = clock
        self._ids = ids
        self._audit = audit
        self._handles: dict[str, SecretRecord] = {}

    def add(
        self,
        *,
        source: str,
        ref: str,
        allowed_origins: object,
        allowed_fields: object = None,
        ttl_ms: int | None = None,
        label: str = "",
    ) -> dict[str, object]:
        now = self._clock.now_ms()
        self._purge(now)
        origins = validate_origins(allowed_origins)
        fields = validate_fields(allowed_fields)
        ttl = secret_ttl(ttl_ms)
        value = validate_value(self._source.resolve(source=source, ref=ref))
        record = SecretRecord(
            handle=self._ids.secret(),
            label=label[:64],
            origins=origins,
            fields=fields,
            created_ms=now,
            expires_ms=now + ttl,
            value=value,
        )
        self._handles[record.handle] = record
        self._record("add", None, f"source:{source}:ref:{ref}:handle:{record.handle}")
        return record.metadata() | {"ttl_ms": ttl}

    def status(self, handle: str) -> dict[str, object]:
        record = self._live(handle)
        return record.metadata() | {"state": "active"}

    def revoke(self, handle: str) -> dict[str, object]:
        record = self._handles.get(handle)
        if record is None:
            raise self._invalid()
        zeroize(record.value)
        del self._handles[handle]
        self._record("revoke", None, f"handle:{handle}")
        return {"handle": handle, "revoked": True}

    async def fill(
        self,
        handle: str,
        *,
        session_id: str,
        element_id: str,
        field_name: str | None = None,
    ) -> dict[str, object]:
        session = self._sessions.get(session_id)
        record = self._live(handle)
        element = await self._actions.resolve_element(session, element_id)
        resolved_field = self._authorize_fill(record, element, field_name, session)
        value = self._decode(record)
        try:
            payload = await self._actions.act(
                session,
                [{"type": "fill", "element_id": element_id, "value": value}],
                observe="auto",
                secret_handle=record.handle,
            )
        finally:
            zeroize(record.value)
            self._handles.pop(handle, None)
        results = payload.get("results")
        first = results[0] if isinstance(results, list) and results else None
        if not isinstance(first, dict) or first.get("status") != "ok":
            code = first.get("code") if isinstance(first, dict) else None
            raise PageHandError(
                _error_code(code),
                "secret fill was not dispatched",
                details={"handle": handle, "element_id": element_id},
            )
        self._record("fill", session, f"handle:{handle}")
        return {
            "handle": handle,
            "filled": True,
            "element_id": element_id,
            "field": resolved_field or field_name,
            "session_id": session.session_id,
            "result": payload,
        }

    def _authorize_fill(
        self,
        record: SecretRecord,
        element: Element,
        field_name: str | None,
        session: Session,
    ) -> str:
        """Origin + element identity are the only field authority (P3-9)."""
        resolved_field = _field_identity(element)
        origin = origin_of_url(session.page.url)
        if not origin_allowed(record, origin):
            self._record("fill_denied", session, f"origin_mismatch:{record.handle}")
            raise PageHandError(
                ErrorCode.SECRET_ORIGIN_MISMATCH,
                "secret is not bound to the current origin",
                details={"handle": record.handle, "origin": origin},
            )
        if field_name is not None and resolved_field and field_name != resolved_field:
            self._record("fill_denied", session, f"field_mismatch:{record.handle}")
            raise PageHandError(
                ErrorCode.SECRET_HANDLE_INVALID,
                "secret field does not match the resolved element identity",
                details={
                    "handle": record.handle,
                    "requested": field_name,
                    "resolved": resolved_field,
                },
            )
        if not field_allowed(record, resolved_field or None):
            self._record("fill_denied", session, f"field_mismatch:{record.handle}")
            raise PageHandError(
                ErrorCode.SECRET_HANDLE_INVALID,
                "secret is not bound to this field",
                details={
                    "handle": record.handle,
                    "field": resolved_field,
                    "requested": field_name,
                },
            )
        return resolved_field

    def _live(self, handle: str) -> SecretRecord:
        record = self._handles.get(handle)
        if record is None:
            raise self._invalid()
        if record.expired(self._clock.now_ms()):
            zeroize(record.value)
            del self._handles[handle]
            raise self._invalid()
        return record

    def _purge(self, now: int) -> None:
        for handle, record in list(self._handles.items()):
            if record.expired(now):
                zeroize(record.value)
                del self._handles[handle]

    @staticmethod
    def _decode(record: SecretRecord) -> str:
        try:
            return bytes(record.value).decode("utf-8")
        except UnicodeDecodeError as exc:
            raise PageHandError(
                ErrorCode.SECRET_HANDLE_INVALID,
                "secret value is not UTF-8 text",
                details={"handle": record.handle},
            ) from exc

    @staticmethod
    def _invalid() -> PageHandError:
        return PageHandError(
            ErrorCode.SECRET_HANDLE_INVALID,
            "secret handle is unknown, expired or already used",
        )

    def _record(self, action: str, session: Session | None, result: str) -> None:
        if self._audit is None:
            return
        self._audit.record(
            AuditRecord(
                seq=0,
                tool="page_secret",
                action=action,
                session_id=None if session is None else session.session_id,
                element_id=None,
                snapshot_id=None,
                duration_ms=0,
                result=result,
            )
        )


def _error_code(raw: object) -> ErrorCode:
    if isinstance(raw, str):
        try:
            return ErrorCode(raw)
        except ValueError:
            return ErrorCode.INTERNAL_ERROR
    return ErrorCode.INTERNAL_ERROR


def _field_identity(element: Element) -> str:
    """The page-owned field identity, never the caller's claim (P3-9)."""
    return element.bindings.field_name or element.attributes.name or ""
